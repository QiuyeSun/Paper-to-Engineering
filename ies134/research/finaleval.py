"""Deterministic final evaluation (165-200 min slot): the harness, not the agent, runs the spec's commands.

It runs only on the frozen candidate.  Before any step the harness (cli._push_final_trees) builds a final tree
from the candidate freeze: final_repo = the frozen paths (verified against the init hashes) plus the declared edit
zone `frozen.final_tree_extra` (verified against the freeze), nothing else of the candidate, and final_protocol =
contract/protocol (final-evaluation scripts, split files, tools/jobrun.sh).  It is pushed to <root>/final_repo and
<root>/final_protocol on every server a step uses and verified file by file; a tree that could not be verified
gets no final evaluation (step status `refused`).  Local steps use the same local build of the tree.

Each step of spec.final_eval runs either locally (`where: local`, cwd = report/final_eval/<name>/, environment
AI4R_RUN_DIR / AI4R_CANDIDATE / AI4R_STEP_DIR / AI4R_PROTOCOL_DIR / AI4R_FINAL_REPO / AI4R_FINAL_EVAL_DIR; an argv
list, or a string run without a shell when it has no shell syntax: $VAR expanded in Python, python/python3 =
this interpreter, so it works on Windows) or on a server through servers.run(final=True): conda env, cwd
<root>/final_repo, AI4R_RUN_OUT=<root>/final_out, AI4R_PROTOCOL_DIR, AI4R_FINAL_REPO, AI4R_JOBRUN, AI4R_AGENT_OUT
(the agent's outputs, data only); the step runs through final_protocol/tools/jobrun.sh (slot, timeout) unless
`jobrun: false` (a coordinator that starts its own jobrun jobs), with the ssh timeout capped at the time left
before the hard stop.  Python in final steps gets PYTHONSAFEPATH=1, PYTHONNOUSERSITE=1, PYTHONPATH=final tree.

Consecutive steps with the same `parallel` value run at the same time (e.g. the same evaluation on two servers);
all other steps run in order.  After a group, the group's leftover server jobs are stopped (servers.kill_jobs
final=True), then each step's outputs are collected: the listed `fetch` paths (relative to the server's run root)
are copied into report/final_eval/<name>/ (a fetch error fails the step); lines `AI4R_SHA256 <hex> <path>` on a
step's stdout declare its outputs' hashes, and a collected file that differs fails the step (`verify_outputs:
true` also requires the declaration for the validation and metrics reports).  A step may name a
`validation_report` (validation_report/1) and a `metrics_report` (JSON with decision.verdict); declared but
missing or unreadable, they fail the step.  They count only when the step succeeded: a failed, timed-out or
refused step never yields a verdict.  The decisive step is the one marked `decisive: true`, else the last step
that names a validation_report.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import servers
from .spec import server_config


def summarize_validation(vr: dict) -> dict:
    """Headline of a validation_report/1 document (cases/schema/validation_report.schema.json)."""
    t2 = vr.get("T2") or {}
    worst = None
    for c in t2.get("checks", []):
        v, thr = c.get("value"), c.get("threshold")
        if c.get("kind") == "info" or c.get("pass") is None or v is None or not thr:
            continue
        ratio = abs(float(v)) / float(thr)
        if math.isfinite(ratio) and (worst is None or ratio > worst["ratio"]):
            worst = {"gate_id": c.get("gate_id"), "check": c.get("check"), "value": v, "threshold": thr,
                     "ratio": round(ratio, 6)}
    t3 = vr.get("T3") or {}
    return {"overall": vr.get("overall"), "T1": (vr.get("T1") or {}).get("status"),
            "T2": {"status": t2.get("status"), "n_gated": t2.get("n_gated"), "n_failed": t2.get("n_failed"),
                   "worst_margin": worst, "unmatched_rows": len(t2.get("unmatched_rows") or [])},
            "T3": {"outcome_class": t3.get("outcome_class"), "outcome_class_strict": t3.get("outcome_class_strict")},
            "decision": vr.get("decision") or ((vr.get("status") or {}).get("decision")),
            "status_block": vr.get("status"), "gates_version": vr.get("gates_version")}


_SHELL_CHARS = set("|&;<>()`\n*?[]{}")
_VAR = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")
_DECLARED = re.compile(r"^AI4R_SHA256 ([0-9a-f]{64}) (.+)$", re.M)


def _expand(word: str, env: dict) -> str:
    return _VAR.sub(lambda m: env.get(m.group(1) or m.group(2), m.group(0)), word)


def local_argv(cmd, env: dict):
    """argv for a local step, without a shell where possible (Windows has no POSIX shell): a list is taken as argv,
    a string is split with POSIX rules; $VAR / ${VAR} are expanded from the step environment in Python and a leading
    python / python3 becomes this interpreter (sys.executable).  A string with shell syntax (pipes, redirections,
    &&, globs, $(...)) returns None: it then runs through the POSIX shell, and is refused on Windows."""
    if isinstance(cmd, (list, tuple)):
        words = [str(x) for x in cmd]
    else:
        txt = str(cmd)
        if (_SHELL_CHARS & set(txt.replace("${", "").replace("}", ""))) or "$(" in txt:
            return None
        try:
            words = shlex.split(txt, posix=True)
        except ValueError:
            return None
    words = [_expand(w, env) for w in words]
    if words and words[0] in ("python", "python3", "py"):
        words[0] = sys.executable
    return words


def _on_windows() -> bool:
    return os.name == "nt"


def _run_local(cmd, cwd: Path, env: dict, timeout: float) -> tuple[int | None, bytes, bytes, str]:
    argv = local_argv(cmd, env)
    if argv is None and _on_windows():
        return 2, b"", (b"local final-eval step uses shell syntax, which is not available on Windows: "
                        b"give the command as an argv list"), "failed"
    try:
        if argv is None:
            p = subprocess.run(["bash", "-c", str(cmd)] if shutil.which("bash") else str(cmd),
                               shell=not shutil.which("bash"), cwd=str(cwd), env=env, capture_output=True,
                               timeout=timeout)
        else:
            p = subprocess.run(argv, cwd=str(cwd), env=env, capture_output=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr, "ok" if p.returncode == 0 else "failed"
    except subprocess.TimeoutExpired as e:
        return None, e.stdout or b"", e.stderr or b"", "timeout"
    except OSError as e:
        return None, b"", f"cannot start the step: {e}".encode(), "failed"


def _decisive_index(steps_spec: list) -> int | None:
    marked = [i for i, s in enumerate(steps_spec) if s.get("decisive")]
    if marked:
        return marked[-1]
    named = [i for i, s in enumerate(steps_spec) if s.get("validation_report")]
    return named[-1] if named else None


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _exec_step(spec: dict, run_dir: Path, out: Path, st: dict, deadline: float, trees: dict,
               candidate_repo: str) -> dict:
    """Run one step's command (no fetch: outputs are collected after the step's group, see _post_step)."""
    sd = out / st["name"]
    sd.mkdir(parents=True, exist_ok=True)
    remaining = deadline - time.time()
    timeout = max(1.0, min(float(st.get("timeout_s", 600)), remaining - 30.0))
    where = st.get("where", "local")
    rec = {"name": st["name"], "where": where, "command": st["command"], "timeout_s": round(timeout, 1)}
    t0 = time.monotonic()
    so = se = b""
    rc = None
    stage = trees.get("_stage") or {}
    if remaining < 60:
        status = "budget"
        rec["error"] = f"only {remaining:.0f} s left before the hard stop"
    elif where == "local":
        if trees and not stage.get("ok"):
            status = "refused"
            rec["error"] = "the local final tree is not the verified frozen candidate: " + \
                str(stage.get("reason", "not built"))
        else:
            repo = stage.get("final_repo") or str(run_dir / "candidate" / candidate_repo)
            proto = stage.get("final_protocol") or str(run_dir / "contract" / "protocol")
            pyc = tempfile.mkdtemp(prefix="ai4r_pyc_")     # bytecode outside the final tree (never read from it)
            env = dict(os.environ, AI4R_RUN_DIR=str(run_dir), AI4R_CANDIDATE=str(run_dir / "candidate"),
                       AI4R_STEP_DIR=str(sd), AI4R_PROTOCOL_DIR=proto, AI4R_FINAL_REPO=repo,
                       AI4R_FINAL_EVAL_DIR=str(out), PYTHONNOUSERSITE="1", PYTHONSAFEPATH="1",
                       PYTHONPATH=repo, PYTHONPYCACHEPREFIX=pyc)
            try:
                rc, so, se, status = _run_local(st["command"], sd, env, timeout)
            finally:
                shutil.rmtree(pyc, ignore_errors=True)
    elif not (trees.get(where) or {}).get("ok"):
        status = "refused"
        rec["error"] = "final tree on the server is not the verified frozen candidate: " + \
            str((trees.get(where) or {}).get("reason", "not pushed"))
    else:
        srv = server_config(spec, where)
        wait = max(0.0, min(servers.SLOT_WAIT_S, remaining / 4.0))
        p = servers.run(srv, st["command"], timeout, str(st.get("threads", "1")), bool(st.get("jobrun", True)),
                        f"final_{st['name']}", wait_s=wait, ssh_timeout=remaining - 15.0, final=True)
        rc, so, se = p.returncode, p.stdout, p.stderr
        status = "timeout" if rc == 124 else ("ok" if rc == 0 else "failed")
    rec.update({"exit_code": rc, "status": status, "wall_s": round(time.monotonic() - t0, 3)})
    (sd / "stdout.txt").write_bytes(so or b"")
    (sd / "stderr.txt").write_bytes(se or b"")
    decl, conflicts = {}, []
    for m in _DECLARED.finditer((so or b"").decode("utf-8", "replace")):
        path, h = m.group(2).strip(), m.group(1)
        if path in decl and decl[path] != h:
            conflicts.append(path)
        decl[path] = h
    rec["declared_sha256"] = decl
    if conflicts:
        # a second, different declaration for the same output: something else wrote into the step's stdout (e.g.
        # a leftover process of the candidate through /proc/<pid>/fd/1) - never trust either line
        rec["declaration_conflicts"] = sorted(set(conflicts))
    return rec


def _declared_for(rec: dict, rel: str, sd: Path, local: bool) -> str | None:
    """The declared sha256 of an output: server steps declare absolute server paths (<root>/final_out/...), matched
    by the run-root-relative fetch path; local steps declare local paths, matched after resolving."""
    for path, h in (rec.get("declared_sha256") or {}).items():
        if local:
            try:
                if Path(path).resolve() == (sd / rel).resolve():
                    return h
            except OSError:
                continue
        elif path == rel or path.endswith("/" + rel):
            return h
    return None


def _fail(rec: dict, why: str) -> None:
    if rec["status"] == "ok":
        rec["status"] = "failed"
    rec.setdefault("post_errors", []).append(why[:400])


def _post_step(spec: dict, run_dir: Path, out: Path, st: dict, rec: dict) -> dict:
    """Collect a step's outputs after its group finished and the group's leftover server jobs were stopped:
    fetch (a fetch error fails the step), declared output hashes (`AI4R_SHA256 <hex> <path>` lines on stdout;
    a fetched or local file that differs from its declaration fails the step), then the validation and metrics
    reports, which count only for a successful step and whose absence, when declared, fails the step."""
    sd = out / st["name"]
    where = st.get("where", "local")
    if rec.get("declaration_conflicts"):
        _fail(rec, f"conflicting AI4R_SHA256 declarations for {rec['declaration_conflicts'][:3]}")
    if rec["status"] == "ok" and where != "local" and st.get("fetch"):
        srv = server_config(spec, where)
        try:
            rec["fetched"] = servers.fetch(srv, st["fetch"], sd)
        except (RuntimeError, ValueError, OSError) as e:
            rec["fetch_error"] = str(e)[:300]
            _fail(rec, f"fetch failed: {e}")
    if rec["status"] == "ok":
        checked = {}
        names = list(st.get("fetch") or []) if where != "local" else []
        names += [st[k] for k in ("validation_report", "metrics_report") if st.get(k) and st[k] not in names]
        for rel in names:
            f = sd / rel
            want = _declared_for(rec, rel, sd, where == "local")
            if want is None:
                if st.get("verify_outputs") and rel in (st.get("validation_report"), st.get("metrics_report")):
                    _fail(rec, f"{rel}: no AI4R_SHA256 declaration on the step's stdout (verify_outputs)")
                continue
            if not f.is_file():
                _fail(rec, f"{rel}: declared but not collected")
                continue
            got = _sha256(f)
            checked[rel] = got == want
            if got != want:
                _fail(rec, f"{rel}: sha256 {got[:12]} differs from the step's declaration {want[:12]} "
                           "(changed after the step reported it)")
        rec["declared_checked"] = checked
    if st.get("validation_report"):
        vp = sd / st["validation_report"]
        rec["validation_report"] = vp.relative_to(run_dir).as_posix()
        if rec["status"] != "ok":
            rec["validation_error"] = f"step status {rec['status']}: its validation report is not used"
        elif vp.exists():
            try:
                rec["validation"] = summarize_validation(json.loads(vp.read_text(encoding="utf-8")))
            except ValueError as e:
                rec["validation_error"] = f"unreadable: {e}"
                _fail(rec, f"validation report unreadable: {e}")
                rec.pop("validation", None)
        else:
            rec["validation_error"] = "validation report not produced"
            _fail(rec, "declared validation report not produced")
    if st.get("metrics_report") and rec["status"] == "ok":
        mp = sd / st["metrics_report"]
        try:
            m = json.loads(mp.read_text(encoding="utf-8"))
            verdict = (m.get("decision") or {}).get("verdict") if isinstance(m.get("decision"), dict) \
                else m.get("decision")
            rec["decision"] = verdict
            if rec.get("validation") is not None:
                rec["validation"]["decision"] = verdict
        except (OSError, ValueError) as e:
            rec["metrics_error"] = str(e)[:300]
            _fail(rec, f"declared metrics report missing or unreadable: {e}")
            rec.pop("validation", None)
    if rec["status"] != "ok":
        rec.pop("validation", None)
        rec.pop("decision", None)
    return rec


def run_final_eval(spec: dict, run_dir: Path, deadline: float, trees: dict | None = None,
                   candidate_repo: str = "ai4r-ies134") -> dict:
    """deadline: epoch seconds of the hard stop.  trees: {server: {"ok": bool, ...}, "_stage": {...}} from the
    final-tree build and push (cli._push_final_trees)."""
    from concurrent.futures import ThreadPoolExecutor
    run_dir = Path(run_dir).resolve()
    out = run_dir / "report" / "final_eval"
    trees = trees or {}
    steps_spec = list(spec.get("final_eval") or [])
    dec = _decisive_index(steps_spec)
    groups, i = [], 0
    while i < len(steps_spec):
        g = [i]
        key = steps_spec[i].get("parallel")
        while key is not None and i + 1 < len(steps_spec) and steps_spec[i + 1].get("parallel") == key:
            i += 1
            g.append(i)
        groups.append(g)
        i += 1
    recs, leftovers = {}, {}
    for g in groups:
        if len(g) == 1:
            recs[g[0]] = _exec_step(spec, run_dir, out, steps_spec[g[0]], deadline, trees, candidate_repo)
        else:
            with ThreadPoolExecutor(max_workers=len(g)) as ex:
                futs = {j: ex.submit(_exec_step, spec, run_dir, out, steps_spec[j], deadline, trees, candidate_repo)
                        for j in g}
                for j, f in futs.items():
                    recs[j] = f.result()
        # stop whatever the group's server steps left running before their outputs are collected
        for name in sorted({steps_spec[j].get("where", "local") for j in g} - {"local"}):
            if (trees.get(name) or {}).get("ok"):
                k = servers.kill_jobs(server_config(spec, name), final=True)
                leftovers.setdefault(name, []).append({x: k.get(x) for x in ("ok", "terminated", "swept", "killed")})
        for j in g:
            recs[j] = _post_step(spec, run_dir, out, steps_spec[j], recs[j])
    steps = []
    for j in range(len(steps_spec)):
        recs[j]["decisive"] = j == dec
        steps.append(recs[j])
    validation = recs[dec].get("validation") if dec is not None else None
    if not steps:
        overall = "no_steps"
    elif all(s["status"] == "ok" for s in steps):
        overall = "ok"
    else:
        order = ("refused", "budget", "timeout", "failed")
        overall = next(o for o in order if any(s["status"] == o for s in steps))
    return {"steps": steps, "validation": validation, "status": overall, "leftover_jobs": leftovers,
            "decisive_step": steps_spec[dec]["name"] if dec is not None else None}
