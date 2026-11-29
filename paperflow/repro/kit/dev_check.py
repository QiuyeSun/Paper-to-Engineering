"""The agent's own check of its component on the original cases (no trusted reference, no sealed data).

    python kit/dev_check.py [--work .] [--json scratch/dev_check.json] [--no-run] [--timeout 120]
                            [--trusted-root DIR]

Reads (relative to --work): methods/<paper_id>/ (the candidate tree), inputs/method_card.approved.json,
inputs/cases/*.json (original cases), inputs/jobs/*.json (ai4r-s9-job/1 documents for the original matrix entries,
written by the harness; job.case_ref names the case file) and kit/ (this directory).

Checks:
  S1-S3  static_scan.scan_tree (tree rules, import/call allow-list, literals vs case inputs and card constants, and
         string literals vs the identifiers of the staged cases, S3 HARDCODED_ID: static_scan.case_identifiers of
         inputs/cases/*.json with the case file names and the jobs' case_ref as state names; kit gap G3)
  S4     method.yaml schema and components = the card's proposed components, card_sha256
  X      each job runs through kit/driver.py (the same driver the evaluator uses) and exits 0 with schema-valid
         outputs and no audit events; the driver children run $AI4R_REPRO_PYTHON, else this interpreter (one
         interpreter per host); coordinator jobs reach the trusted carrier solves through the trusted root staged
         read-only in the kit (<kit>/trusted_root, or --trusted-root)
  L1     no defaulted read: every entry of outcome.json defaulted_params is one failing check
         L1_DEFAULTED:<entry> {key, source, reason 'a read with a default fails the ledger check', message}: a case or
         coupling parameter read with a default the case does not have (case.param(key, d), coupling.param(key, d),
         coupling.params.get(key, d)), a card constant or choice read with a default (opts.constant(name, d),
         opts.choice(name, d), opts.constants.get / opts.choices.get), a coupling unit's params.get(name, d), and
         every question about an absent name (has_param, `in` on opts.constants / choices / coupling.params /
         case.param_keys / a unit's params, a read without a default before its KeyError: S9 harden round 5,
         SEC-3); the evaluator's ledger tier fails on each of them.  No defaulted read: one passing L1_DEFAULTED check
  F1     trace integrity: x0 = the start given, iterates = iterations + 1, last iterate = returned x (bitwise),
         k = 0..K, iterations <= max_iter, no trace violations
  F2     replay of the recorded iterates with the card's rule family and parameters (on the trusted problem when
         the kit ships it, otherwise on the formulation's own F/J through driver probe mode), with the library's
         threshold (api.library.replay: rtol * max(step, floor) plus a 4-ulp round-off allowance); coordinators are
         not replayed here (the outer map G belongs to the evaluator's paper pack)
  J      formulations: analytic J vs central differences of the candidate's own F at x0, the first and the last
         iterate, max |J - J_FD| / max(1, |J_FD|) <= 1e-6 outside the card's declared neglected blocks (label
         JACOBIAN_MISMATCH), and |J| <= rules.J_ZERO (1e-12, the evaluator's J.J_zero) in every entry of each declared
         neglected block (kit gap G1: label NEGLECTED_NONZERO with the block, the largest entry and its row and
         column, the evaluator's eval/xmodel.py j_result rule)
  S5     formulations (S9 harden round 6, K3): after the entry's probe, the evaluator's S5 rule on its probe.json
         (layout, eq_blocks, eq_refs) against the approved card component on the entry's case
         (cardcheck.s5_problems, the function eval/structure.py runs): one failing check S5_STRUCTURE {problems}
         when a card unknown block or equation does not match, else one passing S5_STRUCTURE
Driver runs per job: one run; formulations add one probe round for the replay (more only for points a rejected or
damped step needs) and ONE probe for all FD bases together (3 x (2n + 1) points, F only except at the bases).
Measured on the Mac (claude_maker Python 3.12, numpy 2.4.4; A10): Liu's coupled Barry formulation (n = 110, 663 FD
points) takes about 3.4 s per job and the 8 original Liu jobs (6 formulation runs, 2 coordinator runs over the trusted
carrier solves) 24 s in all (35 s before the FD bases were batched), so the FD points are neither capped nor sampled.
The evaluator applies more (trusted residuals, agreement with a trusted reference, hidden metamorphic cases, the
ledger and published values); none of those are visible here.  Exit code 0 = no errors, 1 = errors, 2 = usage.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __package__:
    from . import cardcheck as CC
    from . import rules as R
    from . import static_scan as SS
else:
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    import cardcheck as CC  # type: ignore
    import rules as R  # type: ignore
    import static_scan as SS  # type: ignore

J_TOL = 1e-6
FD_REL = 1e-7
L1_REASON = "a read with a default fails the ledger check"
TRUSTED_ROOT_DIR = "trusted_root"      # D2: the evaluator's trusted root, staged read-only in the kit (SHA256SUMS)


def child_python() -> str:
    """D1: every S9 role on a host runs one interpreter: $AI4R_REPRO_PYTHON, else this interpreter."""
    return os.environ.get("AI4R_REPRO_PYTHON") or sys.executable


def interpreter() -> dict:
    """{executable, version, numpy, scipy, platform} of this process (D1: every run records its interpreter)."""
    import platform
    out = {"executable": sys.executable, "version": platform.python_version(), "platform": platform.platform()}
    for name in ("numpy", "scipy"):
        try:
            out[name] = __import__(name).__version__
        except ImportError:
            out[name] = None
    return out


def find_trusted_root(explicit=None):
    """The trusted root for the driver's --trusted-root: `explicit`, else <kit>/trusted_root (runner/trusted_kit.py
    KIT_SUBDIR) or the kit directory itself when it holds paperflow/repro/problems (D2), else None (in the repository
    the driver finds the repository itself)."""
    for cand in ([Path(explicit)] if explicit else []) + [HERE / TRUSTED_ROOT_DIR, HERE]:
        if (cand / "paperflow" / "repro" / "problems" / "__init__.py").is_file():
            return cand.resolve()
    if explicit:
        raise FileNotFoundError(f"--trusted-root {explicit}: no paperflow/repro/problems in it")
    return None


def _api():
    if __package__:
        from .. import api
        return api
    import ai4r_method_api as api  # type: ignore
    return api


def _schema():
    if __package__:
        from .. import schema
        return schema
    import ai4r_schema as schema  # type: ignore
    return schema


def _factory():
    for name in ("ai4r_problems", "paperflow.repro.problems"):
        try:
            m = __import__(name, fromlist=["build"])
        except ImportError:
            continue
        if hasattr(m, "build"):
            return m
    return None


def defaulted_reads(entries) -> list:
    """One record {key, source, reason, message} per outcome.json defaulted_params entry (interface I1)."""
    out = []
    for key in sorted({str(k) for k in entries or ()}):
        if key.startswith(("opts.constant:", "opts.choice:")):
            kind, name = key[len("opts."):].split(":", 1)
            plural = "constants" if kind == "constant" else "choices"
            src = f"opts.{kind}"
            how = (f"opts.{kind}({name!r}, default), opts.{plural}.get({name!r}, ...), {name!r} in opts.{plural} or "
                   f"a caught KeyError of opts.{kind}({name!r}) asked for a {kind} the approved card does not give; "
                   f"call opts.{kind}({name!r}) with no default and no guard, and declare it in the card")
        elif key.startswith(("case.carriers.coupling[", "coupling.units[")):
            unit, name = key.rsplit(":", 1)
            src = "coupling unit params"
            how = (f"{unit}.get({name!r}, ...), {name!r} in {unit} or {unit}[{name!r}] asked for a parameter the "
                   "unit does not have; read the ledgered coupling[<id>].* key with case.param(key) or "
                   "coupling.params[key]")
        elif key.startswith("coupling["):
            src = "coupling"
            how = (f"case.param, coupling.param or coupling.params.get({key!r}, default), a membership test or "
                   f"has_param({key!r}), or a caught KeyError asked for a parameter the case does not have; read case "
                   "values only, with no default argument and no guard")
        else:
            src = "case"
            how = (f"case.param({key!r}, default), case.has_param({key!r}), {key!r} in case / case.param_keys, or "
                   f"a caught KeyError of case.param({key!r}) asked for a parameter the case does not have; read case "
                   "values only, with no default argument and no guard")
        out.append({"key": key, "source": src, "reason": L1_REASON, "message": how})
    return out


# ===================================================================================================== yaml
MANIFEST_PREFIX = "manifest:"          # INTEG: staged jobs name the component; method.yaml gives its entry


def load_manifest(path: Path) -> dict:
    """method.yaml with PyYAML when available, else a small block-YAML reader (mappings, '- ' lists, scalars)."""
    text = path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore
        return yaml.safe_load(text)
    except ImportError:
        return mini_yaml(text)


def _scalar(s: str):
    s = s.strip()
    if not s or s in ("~", "null"):
        return None
    if s[0] in "'\"" and s[-1] == s[0]:
        return s[1:-1]
    if s in ("true", "false"):
        return s == "true"
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        return s


def mini_yaml(text: str):
    lines = []
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        line = raw.split(" #")[0].rstrip()
        lines.append((len(line) - len(line.lstrip(" ")), line.strip()))

    def block(i, indent):
        if i >= len(lines):
            return None, i
        if lines[i][1].startswith("- "):
            out = []
            while i < len(lines) and lines[i][0] == indent and lines[i][1].startswith("- "):
                item = lines[i][1][2:]
                if ":" in item and not item.startswith(("'", '"')):
                    k, _, v = item.partition(":")
                    d = {k.strip(): _scalar(v) if v.strip() else None}
                    i += 1
                    if i < len(lines) and lines[i][0] > indent:
                        sub, i = block(i, lines[i][0])
                        if isinstance(sub, dict):
                            d.update(sub)
                    out.append(d)
                else:
                    out.append(_scalar(item))
                    i += 1
            return out, i
        out = {}
        while i < len(lines) and lines[i][0] == indent and not lines[i][1].startswith("- "):
            k, _, v = lines[i][1].partition(":")
            i += 1
            if v.strip():
                out[k.strip()] = _scalar(v)
            elif i < len(lines) and lines[i][0] > indent:
                out[k.strip()], i = block(i, lines[i][0])
            elif i < len(lines) and lines[i][0] == indent and lines[i][1].startswith("- "):
                out[k.strip()], i = block(i, indent)
            else:
                out[k.strip()] = None
        return out, i

    val, _ = block(0, lines[0][0] if lines else 0)
    return val


# ===================================================================================================== running
def run_driver(job_path: Path, case_path: Path, tree: Path, out: Path, entry: str, timeout: float,
               probe: Path = None, trusted_root: Path = None) -> tuple:
    cmd = [child_python(), "-I", "-B", "-X", "pycache_prefix=" + os.path.join(os.sep, "nonexistent-devcheck-"
                                                                             + os.urandom(6).hex()),
           str(HERE / "driver.py"), "--tree", str(tree), "--case", str(case_path), "--entry", entry,
           "--opts", str(job_path), "--out", str(out), "--timeout", str(timeout)]
    if probe is not None:
        cmd += ["--probe", str(probe)]
    if trusted_root is not None:
        cmd += ["--trusted-root", str(trusted_root)]
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "LC_ALL", "SYSTEMROOT", "TMPDIR")}
    env.update({"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1", "PYTHONHASHSEED": "0"})
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 30, env=env)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return R.EXIT_TIMEOUT, "", "timeout"


class ProbeFetcher:
    """F/J of the candidate's formulation at given points, through driver probe mode."""

    def __init__(self, job_path, case_path, tree, scratch: Path, entry, timeout, trusted_root=None):
        self.args = (job_path, case_path, tree, entry, timeout)
        self.trusted_root = trusted_root
        self.scratch = scratch
        self.calls = 0
        self.meta = None

    def __call__(self, points, want_J):
        import numpy as np
        api = _api()
        job_path, case_path, tree, entry, timeout = self.args
        self.calls += 1
        d = self.scratch / f"probe_{self.calls:03d}"
        d.mkdir(parents=True, exist_ok=True)
        pts = d / "points.npz"
        np.savez(pts, X=np.asarray(points, float), want_J=np.asarray(want_J, bool))
        rc, so, se = run_driver(job_path, case_path, tree, d / "out", entry, timeout, probe=pts,
                                trusted_root=self.trusted_root)
        if rc != 0 or not (d / "out" / "probe.npz").is_file():
            raise RuntimeError(f"probe failed (exit {rc}): {se.strip()[-300:]}")
        z = api.read_npz((d / "out" / "probe.npz").read_bytes())
        meta = json.loads((d / "out" / "probe.json").read_text(encoding="utf-8"))
        self.meta = meta
        return z, meta


def sparse_from_probe(z, i):
    import scipy.sparse as sp
    neq, n = (int(v) for v in z["J_shape"])
    a, b = int(z["J_offsets"][i]), int(z["J_offsets"][i + 1])
    return sp.csc_matrix((z["J_data"][a:b], z["J_indices"][a:b], z["J_indptr"][i]), shape=(neq, n))


def replay_with_probes(api, family, params, X, states, fetch, layout, eq_blocks=None, max_rounds=14):
    """F2 replay of X on the candidate's own F/J, fetched through driver probe rounds (TabulatedProblem).  With
    eq_blocks None the row layout is taken from the first probe's probe.json."""
    import numpy as np
    tab = None if eq_blocks is None else api.TabulatedProblem(layout, eq_blocks)
    pending = [np.array(x) for x in X]
    rep = None
    for _ in range(max_rounds):
        if pending:
            z, meta = fetch(np.array(pending), np.ones(len(pending), bool))
            if tab is None:
                tab = api.TabulatedProblem(layout, api.Layout.from_json(meta["eq_blocks"]))
            for i in range(len(pending)):
                if z["ok"][i]:
                    tab.add(z["X"][i], z["F"][i], sparse_from_probe(z, i))
        rep = api.library.replay(family, tab, X, params, states=states)
        if not rep["missing"]:
            return rep
        seen, pending = set(), []
        for m in rep["missing"]:
            k = api.TabulatedProblem.key(m["x"])
            if k not in seen:
                seen.add(k)
                pending.append(np.array(m["x"]))
    return rep


def fd_check(api, fetch, x, layout, eq_blocks, neglected) -> dict:
    return fd_check_bases(api, fetch, [x], layout, eq_blocks, neglected)[0]


def fd_check_bases(api, fetch, bases, layout, eq_blocks, neglected) -> list:
    """FD Jacobian checks at several base points through ONE probe: per base x (n unknowns) the points x, x + h_j e_j,
    x - h_j e_j (j = 0..n-1, h_j = FD_REL max(1, |x_j|)), J requested at x only.  Deterministic; one result per base."""
    import numpy as np
    pts, want, offs = [], [], []
    for x in bases:
        x = np.asarray(x, float)
        n = x.size
        h = FD_REL * np.maximum(1.0, np.abs(x))
        offs.append((len(pts), h))
        pts.append(x)
        want.append(True)
        for j in range(n):
            e = np.zeros(n)
            e[j] = h[j]
            pts += [x + e, x - e]
            want += [False, False]
    z, _ = fetch(np.array(pts), np.array(want, bool))
    return [_fd_result(api, z, o, h, layout, eq_blocks, neglected) for o, h in offs]


def neglected_nonzero(J, layout, eq_blocks, neglected) -> dict:
    """G1: the largest |J| inside the card's declared neglected blocks (rows = equation block, cols = unknown block),
    as eval/xmodel.py j_result measures it ('neglected_max_abs'): {max_abs, threshold, block {rows, cols}, row, col}
    (block, row and col of the largest entry; None when no declared block has an entry).  A block name the layout does
    not have excuses nothing and is skipped, as in the evaluator."""
    import numpy as np
    J = np.asarray(J, dtype=float)
    out = {"max_abs": 0.0, "threshold": R.J_ZERO, "block": None, "row": None, "col": None}
    for rows, cols in neglected:
        try:
            rs, cs = eq_blocks.slice(rows), layout.slice(cols)
        except Exception:                               # noqa: BLE001 - an unknown block name never excuses entries
            continue
        blk = np.abs(J[rs, cs])
        if not blk.size:
            continue
        a, b = np.unravel_index(int(np.argmax(blk)), blk.shape)
        v = float(blk[a, b])
        if out["block"] is None or v > out["max_abs"]:
            out.update(max_abs=v, block={"rows": rows, "cols": cols},
                       row=eq_blocks.names[rs.start + a], col=layout.names[cs.start + b])
    return out


def _fd_result(api, z, o, h, layout, eq_blocks, neglected) -> dict:
    import numpy as np
    n = h.size
    if not z["ok"][o:o + 2 * n + 1].all():
        return {"ok": False, "message": "F failed at some differencing points"}
    J = sparse_from_probe(z, o).toarray()
    F = z["F"]
    JFD = np.empty_like(J)
    for j in range(n):
        JFD[:, j] = (F[o + 1 + 2 * j] - F[o + 2 + 2 * j]) / (2.0 * h[j])
    mask = np.ones_like(J, dtype=bool)
    for rows, cols in neglected:
        try:
            mask[eq_blocks.slice(rows), layout.slice(cols)] = False
        except api.LayoutError:
            pass
    err = np.abs(J - JFD) / np.maximum(1.0, np.abs(JFD))
    err = np.where(mask, err, 0.0)
    worst = float(err.max()) if err.size else 0.0
    i, j = np.unravel_index(int(np.argmax(err)), err.shape) if err.size else (0, 0)
    zero = neglected_nonzero(J, layout, eq_blocks, neglected)
    nonzero = zero["max_abs"] > R.J_ZERO
    res = {"ok": worst <= J_TOL and not nonzero}         # label and message first: dev_check prints 400 characters
    if nonzero:
        blk = zero["block"]
        res["label"] = "NEGLECTED_NONZERO"
        res["message"] = (f"J is not zero in the declared neglected block rows {blk['rows']} x cols {blk['cols']}: "
                          f"largest |J| = {zero['max_abs']:.3g} at ({zero['row']}, {zero['col']}) > {R.J_ZERO:g}; "
                          "the approved card declares the whole block neglected, so every entry of it must be zero "
                          "(the evaluator's J fails NEGLECTED_NONZERO)")
    elif worst > J_TOL:
        res["label"] = "JACOBIAN_MISMATCH"
    res.update({"max_rel_error": worst, "threshold": J_TOL,
                "worst": {"row": eq_blocks.names[i] if err.size else None,
                          "col": layout.names[j] if err.size else None},
                "neglected_max_abs": zero["max_abs"], "neglected_threshold": R.J_ZERO})
    if nonzero:
        res["neglected"] = zero
    return res


def check_job(job_path: Path, ctx: dict) -> dict:
    api = _api()
    S = _schema()
    job = json.loads(job_path.read_text(encoding="utf-8"))
    entry = job.get("entry", job_path.stem)
    rec = {"entry": entry, "job": job_path.name, "checks": [], "ok": True}
    t0 = time.perf_counter()
    try:
        return _check_job(job, job_path, rec, ctx, api, S)
    finally:
        rec["wall_s"] = round(time.perf_counter() - t0, 3)


def _check_job(job: dict, job_path: Path, rec: dict, ctx: dict, api, S) -> dict:
    import numpy as np
    entry = rec["entry"]

    def chk(cid, ok, **kw):
        rec["checks"].append({"id": cid, "ok": bool(ok), **kw})
        if not ok:
            rec["ok"] = False

    comp_entry = str((job.get("component") or {}).get("entry", ""))
    if comp_entry.startswith(MANIFEST_PREFIX):
        # a staged job names its component; the entry point is the one this tree's method.yaml declares
        cid = comp_entry[len(MANIFEST_PREFIX):]
        found = [c.get("entry") for c in (ctx.get("manifest") or {}).get("components", []) if c.get("id") == cid]
        if len(found) != 1 or not found[0]:
            chk("JOB_ENTRY", False, message=f"method.yaml declares no entry for component {cid!r}")
            return rec
        job["component"]["entry"] = found[0]
        src_dir = job_path.parent
        job_path = ctx["scratch"] / f"{entry}.job.json"
        job_path.write_text(json.dumps(job, indent=1), encoding="utf-8")
        xv = job.get("x0_vector")
        if isinstance(xv, str) and "/" not in xv and "\\" not in xv and (src_dir / xv).is_file():
            (ctx["scratch"] / xv).write_bytes((src_dir / xv).read_bytes())   # the driver reads it next to the job

    errs = S.validate(job, "job")
    if errs:
        chk("JOB_SCHEMA", False, message="; ".join(errs[:3]))
        return rec
    case_path = ctx["cases_dir"] / (job.get("case_ref") or "")
    if not job.get("case_ref") or not case_path.is_file():
        chk("JOB_CASE", False, message=f"case_ref {job.get('case_ref')!r} not found in inputs/cases")
        return rec
    out = ctx["scratch"] / entry
    rc, so, se = run_driver(job_path, case_path, ctx["tree"], out, entry, ctx["timeout"],
                            trusted_root=ctx.get("trusted_root"))
    chk("X1_EXIT", rc == 0, exit_code=rc, stderr=se.strip()[-500:] if rc else "")
    if not (out / "outcome.json").is_file():
        return rec
    outcome = json.loads((out / "outcome.json").read_text(encoding="utf-8"))
    rec["interpreter"] = outcome.get("interpreter")
    for name in ("outcome.json", "counters.json", "audit_events.json"):
        doc = json.loads((out / name).read_text(encoding="utf-8"))
        e = S.validate(doc, "job")
        chk(f"X1_SCHEMA:{name}", not e, message="; ".join(e[:2]))
    audit = json.loads((out / "audit_events.json").read_text(encoding="utf-8"))
    chk("X1_AUDIT", not audit["events"], events=audit["events"][:10])
    reads = defaulted_reads(outcome.get("defaulted_params"))
    for r in reads:                       # interface I1: one failing check per defaulted read, with key and reason
        chk(f"L1_DEFAULTED:{r['key']}", False, **r)
    if not reads:
        chk("L1_DEFAULTED", True)
    if outcome.get("error"):
        chk("X1_COMPONENT", False, error=outcome["error"], stdout_tail=outcome.get("stdout_tail", "")[-800:])
        return rec
    td = api.load_trace((out / "trace.npz").read_bytes())
    X = td.X
    it = outcome.get("iterations")
    f1 = []
    if td.x0 is None or X.shape[0] == 0 or not np.array_equal(X[0], td.x0):
        f1.append("the first iterate is not the start the harness gave (call trace.iterate(0, x0) first)")
    if it is None or X.shape[0] != it + 1:
        f1.append(f"{X.shape[0]} iterates recorded for {it} iterations (need iterations + 1)")
    if td.x_out is None or X.shape[0] == 0 or not np.array_equal(X[-1], td.x_out):
        f1.append("the last iterate is not the returned Outcome.x (bitwise)")
    if not np.array_equal(td.k, np.arange(X.shape[0])):
        f1.append("iterate indices are not 0, 1, 2, ...")
    if it is not None and it > job["solve_opts"]["max_iter"]:
        f1.append("more iterations than max_iter")
    if td.meta.get("violations"):
        f1.append(f"trace violations: {td.meta['violations'][:3]}")
    chk("F1_INTEGRITY", not f1, problems=f1, converged=outcome.get("converged"), iterations=it,
        stop_reason=outcome.get("stop_reason"))
    comp = ctx["card_components"].get(job["component"]["id"], {})
    kind = job["component"]["kind"]
    family, params = None, {}
    if kind == "iteration_scheme" and comp.get("rule_family") not in (None, "none"):
        family = comp["rule_family"]
    elif kind == "formulation" and job.get("solve_with") and "library" in job["solve_with"]:
        family = job["solve_with"]["library"]
        params = dict(job["solve_with"].get("params") or {})
    if kind == "coordinator":
        chk("F2_REPLAY", True, skipped="coordinator: the outer map G of the replay belongs to the evaluator's paper "
                                       "pack; X1 and F1 above ran on the trusted carrier solves")
    fetch = None
    if kind == "formulation" and X.shape[0] > 0:
        fetch = ProbeFetcher(job_path, case_path, ctx["tree"], ctx["scratch"] / f"{entry}_probe", entry,
                             ctx["timeout"], trusted_root=ctx.get("trusted_root"))
    if family:
        rule = api.library.RULES[family]
        if not params:
            so_ = job["solve_opts"]
            params = {k: so_["constants"][k] for k in rule.PARAMS if k in so_["constants"]}
            params.update({k: so_["choices"][k] for k in rule.PARAMS if k in so_["choices"] and k not in params})
        states = td.states(rule.STATE_KEYS)
        try:
            if kind == "iteration_scheme":
                fac = _factory()
                prob, rep = None, None
                if fac is None:
                    chk("F2_REPLAY", True, skipped="the trusted problem is not shipped in this kit")
                else:
                    try:
                        prob = fac.build(job["problem"]["family"], json.loads(case_path.read_text(encoding="utf-8")),
                                         job["problem"].get("options") or {})
                    except (KeyError, NotImplementedError) as e:      # a parent-side family without a trusted root
                        chk("F2_REPLAY", True, skipped=f"the trusted problem is not available here: {e}"[:300])
                if prob is not None:
                    rep = api.library.replay(family, prob, X, params, states=states)
            else:
                layout = api.Layout.from_json(td.meta["layout"])
                rep = replay_with_probes(api, family, params, X, states, fetch, layout)
                eqb = api.Layout.from_json(fetch.meta["eq_blocks"])
                neglected = [(nb["rows"], nb["cols"]) for nb in (comp.get("jacobian") or {}).get("neglected_blocks", [])]
                bases = [X[0]] + ([X[1]] if X.shape[0] > 2 else []) + ([X[-1]] if X.shape[0] > 1 else [])
                for b, r in zip(("x0", "first", "last"), fd_check_bases(api, fetch, bases, layout, eqb, neglected)):
                    chk(f"J_FD:{b}", r["ok"], **{k: v for k, v in r.items() if k != "ok"})
            if rep is not None:
                bad = [r for r in rep["rows"] if not r["pass"]][:5]
                chk("F2_REPLAY", rep["pass"], family=family, max_deviation=rep["max_deviation"],
                    max_ratio=rep["max_ratio"], failing=[{"k": r["k"], "deviation": r["deviation"],
                                                          "threshold": r["threshold"]} for r in bad],
                    errors=rep["errors"][:3], missing=len(rep["missing"]))
        except Exception as e:                          # noqa: BLE001 - feedback, not a crash
            chk("F2_REPLAY", False, message=f"{type(e).__name__}: {e}"[:400])
    if fetch is not None:
        s5_preview(chk, fetch, X, comp, case_path)
    return rec


def s5_preview(chk, fetch, X, comp, case_path) -> None:
    """S5_STRUCTURE (K3): the evaluator's S5 rule on the entry's probe.json (the replay's probe, else one probe of the
    first iterate) against the approved card component on the entry's case."""
    import numpy as np
    if not comp:
        chk("S5_STRUCTURE", True, skipped="no approved card component for this entry")
        return
    try:
        meta = fetch.meta
        if meta is None:
            _, meta = fetch(np.asarray(X[:1], float), np.zeros(1, bool))
        probs = CC.s5_problems(comp, meta, json.loads(case_path.read_text(encoding="utf-8")))
    except Exception as e:                              # noqa: BLE001 - feedback, not a crash
        chk("S5_STRUCTURE", False, message=f"{type(e).__name__}: {e}"[:400])
        return
    chk("S5_STRUCTURE", not probs, problems=probs[:20],
        message=("the formulation's layout / residual blocks do not match the approved card (the evaluator's S5 fails "
                 "the same way)") if probs else "")


# ===================================================================================================== main
def job_states(jobs_dir: Path) -> list:
    """The state names the staged jobs use: each inputs/jobs/*.json case_ref without .json (S3 HARDCODED_ID)."""
    out = []
    for jp in sorted(jobs_dir.glob("*.json")) if jobs_dir.is_dir() else []:
        try:
            ref = json.loads(jp.read_text(encoding="utf-8")).get("case_ref")
        except (ValueError, AttributeError):
            continue
        if isinstance(ref, str) and ref:
            out.append(ref[:-5] if ref.endswith(".json") else ref)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="dev_check.py", description="check your component before you finish")
    ap.add_argument("--work", default=".")
    ap.add_argument("--json", default=None)
    ap.add_argument("--no-run", action="store_true", help="static checks only")
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--trusted-root", default=None, help="trusted root for coordinator jobs (default <kit>/trusted_root)")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    work = Path(a.work).resolve()
    S = _schema()
    card_path = work / "inputs" / "method_card.approved.json"
    card = json.loads(card_path.read_text(encoding="utf-8")) if card_path.is_file() else None
    methods = work / "methods"
    paper_id = card["paper_id"] if card else None
    if paper_id is None and methods.is_dir():
        dirs = [p for p in methods.iterdir() if p.is_dir()]
        paper_id = dirs[0].name if len(dirs) == 1 else None
    if paper_id is None:
        print("dev_check: cannot tell the paper id (no approved card and not exactly one methods/<id>)",
              file=sys.stderr)
        return 2
    tree = methods / paper_id
    cases_dir = work / "inputs" / "cases"
    case_vals, case_docs, state_names = [], [], []
    for f in sorted(cases_dir.glob("*.json")) if cases_dir.is_dir() else []:
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if isinstance(doc, dict):
            case_vals += SS.case_numbers(doc)
            case_docs.append(doc)
            state_names.append(f.stem)
    state_names += job_states(work / "inputs" / "jobs")
    declared = []
    L = _api().library
    for c in (card or {}).get("components", []):
        for v in c.get("rule_params", {}).values():
            try:
                declared.append(L.number(v["value"]))
            except Exception:                           # noqa: BLE001
                pass
    findings = SS.scan_tree(tree, case_values=case_vals, declared_constants=declared,
                            case_ids=SS.case_identifiers(case_docs, state_names=state_names))
    if (tree / "method.yaml").is_file():
        try:
            man = load_manifest(tree / "method.yaml")
            errs = S.validate(man, "method_manifest")
            for e in errs:
                findings.append(SS.Finding("S4", "MANIFEST_SCHEMA", "method.yaml", 0, "error", e))
            if card and not errs:
                findings += SS.check_manifest(man, card, card_bytes=card_path.read_bytes(), root=tree)
        except Exception as e:                          # noqa: BLE001
            findings.append(SS.Finding("S4", "MANIFEST_SCHEMA", "method.yaml", 0, "error", f"unreadable: {e}"))
    report = {"schema": "ai4r-s9-devcheck/1", "paper_id": paper_id, "findings": [f.to_json() for f in findings],
              "jobs": [], "interpreter": {"dev_check": interpreter(), "children": child_python()}}
    if not a.no_run:
        jobs_dir = work / "inputs" / "jobs"
        man_doc = None
        if (tree / "method.yaml").is_file():
            try:
                man_doc = load_manifest(tree / "method.yaml")
            except Exception:                           # noqa: BLE001 - reported above as MANIFEST_SCHEMA
                man_doc = None
        try:
            troot = find_trusted_root(a.trusted_root)
        except FileNotFoundError as e:
            print(f"dev_check: {e}", file=sys.stderr)
            return 2
        if troot is not None and str(troot) not in sys.path:
            sys.path.append(str(troot))     # F2 on parent-side problems: the staged ports delegate to the trusted root
        ctx = {"tree": tree, "cases_dir": cases_dir, "timeout": a.timeout,
               "scratch": work / "scratch" / "dev_check", "manifest": man_doc, "trusted_root": troot,
               "card_components": {c["id"]: c for c in (card or {}).get("components", [])}}
        ctx["scratch"].mkdir(parents=True, exist_ok=True)
        for jp in sorted(jobs_dir.glob("*.json")) if jobs_dir.is_dir() else []:
            report["jobs"].append(check_job(jp, ctx))
        if not report["jobs"]:
            report["note"] = "no inputs/jobs/*.json staged: execution checks skipped"
    n_err = sum(1 for f in findings if f.severity == "error") + sum(1 for j in report["jobs"] if not j["ok"])
    report["errors"] = n_err
    report["ok"] = n_err == 0
    if a.json:
        Path(a.json).parent.mkdir(parents=True, exist_ok=True)
        Path(a.json).write_text(json.dumps(report, indent=1, default=str) + "\n", encoding="utf-8")
    for f in findings:
        print(f"{'E' if f.severity == 'error' else 'W'} {f.rule} {f.code:<22} {f.path}:{f.line}: {f.message}")
    for j in report["jobs"]:
        for c in j["checks"]:
            if not c["ok"]:
                print(f"E job {j['entry']}: {c['id']}: " + json.dumps({k: v for k, v in c.items()
                                                                     if k not in ('id', 'ok')}, default=str)[:400])
        print(f"{'ok ' if j['ok'] else 'ERR'} job {j['entry']}")
    print(f"dev_check: {n_err} error(s)")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
