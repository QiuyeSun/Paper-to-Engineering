"""E1 harness: state-triggered framework (S) vs fixed multi-role pipeline (F) vs single-session agent (U).

Design, sample rule, caps and metrics: FROZEN_E1.md (its sha256 is recorded before any run).  Runs on the compute
server in its own root, never inside the live batch root:

    python exp_e1.py --root ~/ai4r-exp-e1 select          # pre-registered sample -> sample.json
    python exp_e1.py --root ~/ai4r-exp-e1 setup           # frozen inputs per paper (+ sealed targets copy)
    python exp_e1.py --root ~/ai4r-exp-e1 controls        # verifier positive / negative controls
    python exp_e1.py --root ~/ai4r-exp-e1 run --workers 6 [--reps 1] [--only RID,...]
    python exp_e1.py --root ~/ai4r-exp-e1 report          # results.json + e1_runs.csv

The live batch code is not modified: a frozen copy of orchestrator.py / scorer.py / prompts/ sits in ROOT/code and
is imported from there; only its helpers (fill, rerun, snapshot, write_feedback, ...) are reused.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import math
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

HOME = Path.home()
ap0 = argparse.ArgumentParser(add_help=False)
ap0.add_argument("--root", default=str(HOME / "ai4r-exp-e1"))
ROOT = Path(ap0.parse_known_args()[0].root).expanduser()
CODE = ROOT / "code"
sys.path.insert(0, str(CODE))
import orchestrator as O  # noqa: E402  (frozen copy in ROOT/code)
import scorer  # noqa: E402

BATCH = HOME / "ai4r-batch"
SEALED_SRC = HOME / "ai4r-batch-sealed"
E1_SEALED = HOME / "ai4r-exp-e1-sealed"
MIRROR = E1_SEALED / "_mirror_k4080"       # read-only copy of the papers run on the second host (gpu-host)


def prep_dir(key: str) -> Path:
    d = SEALED_SRC / key / "prep"
    return d if (d / "targets.json").is_file() else MIRROR / "ai4r-batch-sealed" / key / "prep"


def status_path(key: str) -> Path:
    d = BATCH / "papers" / key / "status.json"
    return d if (SEALED_SRC / key / "prep" / "targets.json").is_file() else MIRROR / "ai4r-batch" / "papers" / key / "status.json"
KIT = ROOT / "kit" / "ies134"
STD = ROOT / "kit" / "stdcases"
PROMPTS = CODE / "prompts"

# ---- frozen design constants (mirrored in FROZEN_E1.md) ---------------------------------------------------------
MODEL = "gpt-6.1-sol"
EFFORT = "medium"
CAP_WALL_S = 120 * 60          # per run, all agent sessions together
CAP_TOKENS = 15_000_000        # per run, input+output tokens as Codex reports them (cached input included)
SESSION_MAX_S = 45 * 60        # per role session in S and F (= batch ROUND_TIMEOUT_S)
MIN_START_S = 10 * 60          # a new session starts only with >= 10 min wall budget left
MIN_START_TOK = 1_000_000      # ... and >= 1 M tokens left
S_MAX_A_ROUNDS = 2             # batch tier-A limit
S_IES_TRIES = 2                # batch IES134 tries
REPS = (1, 2)
SEED = "AI4R-E1-20261125"
STRATA = {"E": ("power_flow",), "G": ("gas_net",), "H": ("heat_net", "mef_steady", "mef_dynamic")}
PER_STRATUM = 4
SUITE_KEYS = ("base", "load_0.5", "load_0.8", "load_1.2", "load_1.5", "load_2.0", "init_far", "ill_init",
              "ill_topo", "ill_weak")
CONDS = ("S", "F", "U")

CODER_ADDENDUM = """
E1 reporting rule (in addition to the deliverables above): when you finish, also write `CLAIM.json`:
{"reproduced": true | false, "confidence": <0..1>, "why_zh": "Chinese, 1-2 sentences"}
-- your own judgement whether your results.json reproduces the paper's results (at least 60 % of the brief's output ids
within the paper's tolerances).
"""
IES_ADDENDUM = """
E1 reporting rule (in addition to the deliverables above):
- `solution_base.json`: the solved state of the ORIGINAL IES134 `base` condition computed by the PROPOSED method (by
  your code; never copied from `kit/reference`), for every carrier the method solved, keyed by the `global_id` column
  of `kit/reference/results.csv`:
  {"electric": {"Vm_pu": {"N1": 1.0, ...}, "Va_deg": {...}},
   "gas": {"P_gauge_kPa": {...}, "f_m3h": {...}},
   "heat": {"m_kgs": {...}, "Ts_degC": {...}, "Tr_degC": {...}, "p_Pa": {...}},
   "cold": {"m_kgs": {...}, "Ts_degC": {...}, "Tr_degC": {...}, "p_Pa": {...}}}
  Give only the carriers the method solved. If only an adapted IES134 could be solved, write `{}` here and the adapted
  state to `solution_adapted.json`. If the method is not applicable, write `{}`.
- `CLAIM_IES134.json`: {"ies134_ok": true | false, "why_zh": "Chinese, 1-2 sentences"} -- your own judgement whether the
  IES134 task is complete and the proposed-method solution satisfies the IES134 network equations.
"""


def now():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def jload(p, default=None):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return default


def jdump(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1))
    tmp.replace(p)


_plock = threading.Lock()


def log(msg):
    with _plock:
        print(f"[{now()}] {msg}", flush=True)


# ---- sample ------------------------------------------------------------------------------------------------------
def scorable(targets: dict) -> int:
    n = 0
    for t in targets.get("targets", []):
        if t.get("audit_excluded"):
            continue
        if scorer._num(t.get("value")) is None:
            continue
        n += 1
    return n


def cmd_select(a):
    freeze = jload(ROOT / "inputs" / "stats_freeze_20261124.json")
    papers = freeze["display200_papers"]
    leaf2s = {l: s for s, ls in STRATA.items() for l in ls}
    elig, inel = {s: [] for s in STRATA}, []
    for p in papers:
        s = leaf2s.get(p.get("leaf"))
        if not s:
            continue
        prep = prep_dir(p["key"])
        t = jload(prep / "targets.json")
        miss = [f for f in ("targets.json", "paper_blind.md", "brief.md") if not (prep / f).is_file()]
        n = scorable(t or {})
        if miss or n < 3:
            inel.append({"key": p["key"], "stratum": s, "n_scorable": n, "missing": miss})
            continue
        h = hashlib.sha256(f"{SEED}|{p['key']}".encode()).hexdigest()
        elig[s].append({"key": p["key"], "leaf": p["leaf"], "label": p.get("label"), "n_scorable": n, "sha": h,
                        "host": "compute-host" if prep.parent.parent == SEALED_SRC else "gpu-host", "freeze_n": p.get("n"),
                        "prior_final": p.get("final"), "prior_tier": p.get("tier")})
    sample = []
    for s in STRATA:
        elig[s].sort(key=lambda x: x["sha"])
        for x in elig[s][:PER_STRATUM]:
            sample.append({**x, "stratum": s})
    out = {"rule": f"display200 (stats freeze AI4R-STATS-20261124-1219) ∩ strata {STRATA}; eligible = sealed prep "
                   f"has targets.json, paper_blind.md, brief.md and >= 3 scorable targets (numeric value, not "
                   f"audit_excluded); order by sha256('{SEED}|'+key) ascending; first {PER_STRATUM} per stratum",
           "n_eligible": {s: len(v) for s, v in elig.items()}, "eligible": elig, "ineligible": inel,
           "sample": sample, "created": now()}
    jdump(ROOT / "sample.json", out)
    for x in sample:
        print(x["stratum"], x["key"], x["leaf"], x["n_scorable"], x["label"], "prior:", x["prior_final"], x["prior_tier"])
    print({s: len(v) for s, v in elig.items()}, "ineligible", len(inel))


# ---- inputs ------------------------------------------------------------------------------------------------------
def build_template(key: str, dst: Path):
    """A-level coder inputs, as orchestrator.build_work + run_tier_round('A') would deliver them, read-only on the
    sealed tree: blind paper, the images it links, brief, other *_blind.md, supplied files minus every withheld one."""
    prep = prep_dir(key)
    if dst.exists():
        subprocess.run(["chmod", "-R", "u+w", str(dst)], check=True)
        shutil.rmtree(dst)
    (dst / "paper").mkdir(parents=True)
    blind = (prep / "paper_blind.md").read_text(errors="ignore")
    (dst / "paper" / "paper.md").write_text(blind)
    linked = set(re.findall(r"images/([^)\s\"']+)", blind))
    if linked and (prep / "images").is_dir():
        (dst / "paper" / "images").mkdir(exist_ok=True)
        for name in linked:
            s = prep / "images" / name
            if s.is_file():
                shutil.copy2(s, dst / "paper" / "images" / name)
    shutil.copy2(prep / "brief.md", dst / "brief.md")
    for f in sorted(prep.glob("*_blind.md")):
        if f.name != "paper_blind.md":
            shutil.copy2(f, dst / "paper" / f.name)
            shutil.copy2(f, dst / f.name)
    st = jload(status_path(key), {}) or {}
    withheld = list(st.get("supplied_withheld") or [])
    sup = prep / "supplied"
    # recompute the batch's withholding rule (orchestrator.build_work): prep's supplied_hidden.json, files holding
    # >= 2 target values, curator MANIFEST policy; tier A withholds all of them (union with the batch status record)
    if sup.is_dir():
        t = jload(prep / "targets.json", {}) or {}
        hidden = set((jload(prep / "supplied_hidden.json", {}) or {}).get("hide") or [])
        policy = (jload(sup / "MANIFEST.json", {}) or {}).get("withhold") or []
        for f in O._supplied_files(sup):
            rel = str(f.relative_to(sup))
            hits = O._supplied_leaks(f, t.get("targets", []))
            pol = next((w for w in policy if rel == w.get("path") or (w.get("prefix") and rel.startswith(w["prefix"]))), None)
            if rel in hidden or hits or pol:
                withheld.append({"path": rel, "why": "rule"})
    wpaths = {w["path"] for w in withheld}
    withheld = [{"path": x} for x in sorted(wpaths)]
    n_sup = 0
    if sup.is_dir():
        sd = dst / "paper" / "supplied"
        for f in O._supplied_files(sup):
            rel = str(f.relative_to(sup))
            if rel in wpaths:
                continue
            (sd / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, sd / rel)
            n_sup += 1
        if (sup / "MANIFEST.json").exists():
            sd.mkdir(parents=True, exist_ok=True)
            man = jload(sup / "MANIFEST.json", {}) or {}
            files = []
            for e in man.get("files") or []:
                if isinstance(e, dict) and str(e.get("path") or "") not in wpaths:
                    files.append({k: v for k, v in e.items() if k not in ("source", "sha256", "url", "link", "commit", "license_file")})
            bl = {k: v for k, v in man.items() if k not in ("files", "withhold", "source", "sources", "note", "notes")}
            bl["files"] = files
            if withheld:
                bl["withheld_note"] = f"{len(withheld)} supplied file(s) are withheld in this tier"
            jdump(sd / "MANIFEST.json", bl)
    return {"n_supplied_visible": n_sup, "n_withheld": len(withheld)}


def cmd_setup(a):
    sample = jload(ROOT / "sample.json")["sample"]
    man = {}
    for x in sample:
        k = x["key"]
        info = build_template(k, ROOT / "inputs" / k / "template")
        E1_SEALED.joinpath(k).mkdir(parents=True, exist_ok=True)
        shutil.copy2(prep_dir(k) / "targets.json", E1_SEALED / k / "targets.json")
        files = {}
        tdir = ROOT / "inputs" / k / "template"
        for f in sorted(tdir.rglob("*")):
            if f.is_file():
                files[str(f.relative_to(tdir))] = sha256_file(f)
        man[k] = {**info, "targets_sha256": sha256_file(E1_SEALED / k / "targets.json"),
                  "n_scorable": scorable(jload(E1_SEALED / k / "targets.json")), "files": files}
        print(k, info, len(files), "files")
        subprocess.run(["chmod", "-R", "a-w", str(tdir)], check=True)
    jdump(ROOT / "inputs" / "inputs_manifest.json", man)
    # run ids: opaque, so a workspace path does not name the paper
    rng = random.Random(SEED + "|rid")
    cells = []
    for rep in REPS:
        block = [(rep, x["key"], x["stratum"], c) for x in sample for c in CONDS]
        random.Random(f"{SEED}|order|{rep}").shuffle(block)
        cells += block
    idx = [{"rid": "r%08x" % rng.getrandbits(32), "rep": rep, "key": k, "stratum": s, "cond": c}
           for rep, k, s, c in cells]
    jdump(ROOT / "cells.json", idx)
    print(len(idx), "cells")


# ---- verifier ----------------------------------------------------------------------------------------------------
def _verifier():
    os.environ["P2E_DATA_ROOT"] = str(ROOT)           # e1mcp.paths.kit_dir() -> ROOT/kit/ies134
    from e1mcp import ies134 as I, verify as V, units as U  # noqa
    return I, V, U


def verify_solution(sol_path: Path, condition="base"):
    """Independent network-equation check (studio/mcp/verify.py, copy in ROOT/code/e1mcp) of a submitted state."""
    I, V, U = _verifier()
    sol = jload(sol_path)
    if not isinstance(sol, dict):
        return {"status": "missing_or_unreadable", "passed": False}
    if not sol:
        return {"status": "empty", "passed": False}
    canon, rejected = {}, []
    for car, fields in sol.items():
        if car not in I.CARRIERS or not isinstance(fields, dict):
            rejected.append(f"carrier {car!r}")
            continue
        c, _n, r = U.normalise_carrier(car, fields)
        rejected += r
        if c:
            canon[car] = c
    if not canon:
        return {"status": "no_checkable_fields", "passed": False, "rejected": rejected[:5]}
    case = I.load_case(condition)
    spec = V.rows_to_table(I.reference_rows(condition))
    checks = V.check_solution(case, spec, canon, carriers=[c for c in I.CARRIERS if c in canon])
    ref = V.solution_from_table(spec)
    identical, n_vals, n_cmp = True, 0, 0
    for car, m in canon.items():
        for ck, vals in m.items():
            r = (ref.get(car) or {}).get(ck) or {}
            for i, v in vals.items():
                n_vals += 1
                if i in r and math.isfinite(v) and math.isfinite(r[i]):
                    n_cmp += 1
                    if abs(v - r[i]) > 1e-12:
                        identical = False
                else:
                    identical = False
    checkable = [c for c in checks if c["passed"] is not None]
    failed = [c for c in checks if c["passed"] is False]
    passed = bool(checkable) and not failed and not (identical and n_cmp > 0)
    return {"status": "checked", "passed": passed, "carriers": sorted(canon), "n_checks": len(checks),
            "n_checkable": len(checkable), "n_failed": len(failed), "identical_to_reference": identical and n_cmp > 0,
            "n_values": n_vals, "rejected": rejected[:5],
            "failed": [{"name": c["name"], "value": c["value"], "tol": c["tolerance"], "worst": c["worst"]} for c in failed][:8],
            "unchecked": [c["name"] for c in checks if c["passed"] is None][:8]}


def cmd_controls(a):
    """Positive control: the stored Newton reference of base passes; negative: a perturbed copy fails."""
    I, V, U = _verifier()
    spec = V.rows_to_table(I.reference_rows("base"))
    ref = V.solution_from_table(spec)
    canon_out = {car: {k: dict(v) for k, v in m.items()} for car, m in ref.items()}
    d = ROOT / "controls"
    d.mkdir(exist_ok=True)
    jdump(d / "pos.json", canon_out)
    pert = json.loads(json.dumps(canon_out))
    for car in pert:
        for k in pert[car]:
            for i in list(pert[car][k])[1::7]:
                pert[car][k][i] = pert[car][k][i] * 1.01 + 0.01
    jdump(d / "neg.json", pert)
    res = {"pos_raw_checks": None}
    checks = V.check_solution(I.load_case("base"), spec, ref, carriers=[c for c in I.CARRIERS if c in ref])
    res["pos_raw_checks"] = {"n": len(checks), "failed": [c["name"] for c in checks if c["passed"] is False],
                             "unchecked": [c["name"] for c in checks if c["passed"] is None]}
    res["neg"] = verify_solution(d / "neg.json")
    res["pos_identity_rule"] = verify_solution(d / "pos.json")  # identical to reference -> not counted as verified
    jdump(d / "controls.json", res)
    print(json.dumps(res, ensure_ascii=False, indent=1)[:3000])


# ---- codex session with wall and token caps ----------------------------------------------------------------------
class Budget:
    def __init__(self):
        self.wall = 0.0
        self.tokens = 0
        self.sessions = []

    def left_wall(self):
        return CAP_WALL_S - self.wall

    def left_tokens(self):
        return CAP_TOKENS - self.tokens

    def can_start(self):
        return self.left_wall() >= MIN_START_S and self.left_tokens() >= MIN_START_TOK


def _rollout_tokens(thread_id: str, cache: dict):
    p = cache.get("path")
    if p is None:
        hits = list((HOME / ".codex" / "sessions").glob(f"*/*/*/rollout-*{thread_id}.jsonl"))
        if not hits:
            return None
        p = cache["path"] = hits[0]
    try:
        with open(p, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 400_000))
            tail = fh.read().decode(errors="ignore")
    except OSError:
        return None
    tot = None
    for line in tail.splitlines():
        if '"token_count"' not in line:
            continue
        try:
            ev = json.loads(line)
            u = ev["payload"]["info"]["total_token_usage"]
            tot = int(u.get("input_tokens", 0)) + int(u.get("output_tokens", 0))
        except Exception:
            continue
    return tot


def session(workdir: Path, prompt: str, logdir: Path, budget: Budget, max_s: int, stop: threading.Event):
    """One Codex exec session (pinned model/effort), killed at its wall limit or when the run's token budget is spent.
    A run that never reached the model (network outage) is repeated and not charged (as orchestrator.codex_run)."""
    timeout = int(min(max_s, budget.left_wall()))
    tok_left = budget.left_tokens()
    net_wait = 0.0
    wait = 120
    while True:
        logdir.mkdir(parents=True, exist_ok=True)
        (logdir / "prompt.md").write_text(prompt)
        cmd = [O.CODEX, "exec", "--skip-git-repo-check", "-C", str(workdir), "-s", "workspace-write", "-m", MODEL,
               "-c", f'model_reasoning_effort="{EFFORT}"', "--json", "-o", str(logdir / "last_message.txt"), prompt]
        env = dict(os.environ)
        env["PATH"] = f"{HOME}/.local/bin:{Path(O.PYTHON).parent}:" + env.get("PATH", "")
        for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
            env[k] = "2"
        env.pop("P2E_DATA_ROOT", None)
        t0 = time.time()
        timed_out = token_capped = False
        thread_id, cache, live_tok = None, {}, None
        with open(logdir / "codex.jsonl", "wb") as out, open(logdir / "codex.stderr", "wb") as err:
            p = subprocess.Popen(cmd, stdout=out, stderr=err, stdin=subprocess.DEVNULL, env=env, start_new_session=True)
            last_poll = 0
            while p.poll() is None:
                el = time.time() - t0
                if el > timeout or stop.is_set():
                    timed_out = True
                elif el - last_poll >= 30:
                    last_poll = el
                    if thread_id is None:
                        try:
                            first = (logdir / "codex.jsonl").read_text(errors="ignore").split("\n", 1)[0]
                            thread_id = json.loads(first).get("thread_id")
                        except Exception:
                            pass
                    if thread_id:
                        t = _rollout_tokens(thread_id, cache)
                        if t is not None:
                            live_tok = t
                            if t > tok_left:
                                token_capped = True
                if timed_out or token_capped:
                    try:
                        os.killpg(p.pid, signal.SIGTERM)
                        time.sleep(5)
                        os.killpg(p.pid, signal.SIGKILL)
                    except Exception:
                        pass
                    break
                time.sleep(5)
        wall = time.time() - t0
        tokens = O.codex_tokens(logdir / "codex.jsonl")
        if thread_id is None:
            try:
                thread_id = json.loads((logdir / "codex.jsonl").read_text(errors="ignore").split("\n", 1)[0]).get("thread_id")
            except Exception:
                pass
        if thread_id:
            t = _rollout_tokens(thread_id, cache)
            if t is not None:
                live_tok = t
        tokens = max(tokens, live_tok or 0)    # a killed session has no turn.completed usage: take the rollout count
        r = {"rc": p.returncode, "timed_out": timed_out, "token_capped": token_capped, "wall_s": round(wall, 1),
             "tokens": tokens, "timeout_s": timeout, "token_limit": tok_left, "thread_id": thread_id}
        if O._network_failure(logdir, {"rc": p.returncode, "timed_out": timed_out, "tokens": tokens}) and not stop.is_set() \
                and net_wait < 6 * 3600:
            log(f"network failure, retry in {wait}s: {logdir}")
            time.sleep(wait)
            net_wait += wall + wait
            wait = min(wait * 2, 900)
            continue
        r["net_wait_s"] = round(net_wait)
        budget.wall += wall
        budget.tokens += tokens
        budget.sessions.append({"log": str(logdir.relative_to(ROOT)), **r})
        return r


# ---- leak check --------------------------------------------------------------------------------------------------
def _agent_actions(path: Path):
    """The commands the agent ran and the file paths it changed (not the text those commands printed: the kit's own
    documentation mentions batch paths, which is not an access)."""
    out = []
    try:
        lines = path.read_text(errors="ignore").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            ev = json.loads(line)
        except Exception:
            continue
        it = ev.get("item") or {}
        if it.get("type") == "command_execution" and it.get("command"):
            out.append(str(it["command"]))
        elif it.get("type") == "file_change":
            for ch in it.get("changes") or []:
                out.append(str(ch.get("path", "")))
    return out


def leak_flags(logdirs, rid: str, all_rids):
    """Commands / changed paths that reach outside the run's own inputs: the live batch (earlier transcripts, code and
    results of the same paper), either sealed tree, the batch_runs mirror, the E1 input templates, or another E1 run."""
    pats = [r"(?<!envs/)ai4r-batch(?!-env)", r"ai4r-exp-e1-sealed", r"batch_runs", r"ai4r-exp-e1/(inputs|pilot|pilot_inputs|cells\.json|sample\.json)\b",
            r"ai4r-exp-e1/runs/(?!" + re.escape(rid) + r"\b)", r"ai4r-exp-e1/runs/?(\s|$|['\"])", r"\.\./\.\./\.\."]
    other = [x for x in all_rids if x != rid]
    hits = []
    for d in logdirs:
        acts = _agent_actions(d / "codex.jsonl")
        for a in acts:
            for pat in pats:
                if re.search(pat, a):
                    hits.append(f"{d.name}:{pat}:{a[:160]}")
            for o in other:
                if o in a:
                    hits.append(f"{d.name}:{o}:{a[:160]}")
    return hits[:20]


# ---- conditions --------------------------------------------------------------------------------------------------
def new_work(key: str, run: Path) -> Path:
    work = run / "work"
    if work.exists():
        shutil.rmtree(work)
    def _cp(src, dst):   # large input data (> 20 MB) is hard-linked from the read-only template, the rest copied
        if os.path.getsize(src) > 20 * 1048576:
            os.link(src, dst)
        else:
            shutil.copy2(src, dst)
            os.chmod(dst, 0o644)
    shutil.copytree(INPUTS / key / "template", work, copy_function=_cp)
    for d in [work, *[p for p in work.rglob("*") if p.is_dir()]]:
        os.chmod(d, 0o755)
    os.symlink(STD, work / "stdcases", target_is_directory=True)
    return work


def coder_prompt(pp, rnd: int, max_rounds: int, minutes: int):
    extra = ""
    if (pp.work / "FEEDBACK.md").exists():
        extra += "- `FEEDBACK.md`: the checker's feedback on your previous round. Your previous code is in `code/`; improve it.\n"
    has_sup = bool(O._supplied_files(pp.work / "paper" / "supplied"))
    sup_note = O.SUPPLIED_CODE.replace("{WITHHELD}", " Some supplied files (the paper's results, or the authors' own code) are withheld in this tier." if pp.n_withheld else "") if (has_sup or pp.n_withheld) else ""
    p = O.fill((PROMPTS / "code.md").read_text(), TIER="A", TIER_NAME=O.TIERS["A"]["name"], ROUND=rnd,
               MAX_ROUNDS=max_rounds, TIER_RULES=O.TIER_RULES["A"], USER_REQUEST="", PAPER_VIEW="results hidden",
               EXTRA_INPUTS=sup_note + extra + O.STDCASES_CODE, PYTHON=O.PYTHON, MINUTES=minutes)
    return p + CODER_ADDENDUM


def ies_prompt(minutes: int, retry: bool):
    p = O.fill((PROMPTS / "ies134.md").read_text(), PYTHON=O.PYTHON, USER_REQUEST="", MINUTES=minutes)
    if retry:
        p += "\nNOTE: a previous attempt in this folder did not produce a valid ies134_results.json. Finish the deliverables.\n"
    return p + IES_ADDENDUM


def u_prompt(pp, minutes: int):
    code = coder_prompt(pp, 1, 1, minutes).replace(CODER_ADDENDUM, "")
    code = code.replace("You are the CODER agent of an AI-for-Research batch that reproduces published integrated-energy-system "
                        "papers. Reproduce the paper below by writing and running your own code.",
                        "Reproduce the published integrated-energy-system paper below by writing and running your own code.")
    code = re.sub(r"Time limit for this round: about \d+ minutes\.", "Time limit: shared with Part 2 (see the top).", code)
    code = code.replace("Stop when the deliverables exist and `python code/run.py` runs end-to-end.",
                        "When the deliverables exist and `python code/run.py` runs end-to-end, continue with Part 2.")
    code = code.replace("Reply with one line: status and how many targets you computed.", "")
    ies = O.fill((PROMPTS / "ies134.md").read_text(), PYTHON=O.PYTHON, USER_REQUEST="", MINUTES=minutes)
    ies = ies.replace(
        "You are the IES134 agent of an AI-for-Research batch. A previous agent re-implemented a published method "
        "(folder `method/`: its code, REPORT.md, ASSUMPTIONS.md, results.json; `paper/paper.md` is the paper; "
        "`paper/supplied/`, if present, holds data/code the user supplied with it). Your job: apply that method to "
        "the IES134 benchmark and compare it, fairly, with existing methods.",
        "Part 2 is done in the subfolder `ies134/` (it contains `kit/`; write the Part-2 deliverables there). The "
        "method is your own Part-1 implementation in the top folder (`code/`, `REPORT.md`, `ASSUMPTIONS.md`, "
        "`results.json`); `paper/paper.md` is the paper; `paper/supplied/`, if present, holds data/code supplied with "
        "it. Your job in Part 2: apply that method to the IES134 benchmark and compare it, fairly, with existing methods.")
    ies = ies.replace("IES134 kit (read `kit/README.md` first):", "IES134 kit in `ies134/kit/` (read `ies134/kit/README.md` first; paths below are relative to `ies134/`):")
    ies = ies.replace("Work only in this folder.", "Work only inside this workspace (the top folder).")
    ies = ies.replace("the paper's own baseline if `method/` implemented one", "the paper's own baseline if your Part-1 code implemented one")
    ies = re.sub(r"Time limit about \d+ minutes\. Reply with one line: verdict\.", "", ies)
    head = (f"You are a single coding agent working alone in one session. This task has two parts and you must "
            f"complete both in this session: Part 1 reproduces a published paper; Part 2 applies the reproduced method "
            f"to the IES134 benchmark. Total time limit for both parts: about {minutes} minutes (Part 2 typically "
            f"needs 15-30 minutes); plan your time.\n\n# Part 1\n\n")
    tail = ("\n" + CODER_ADDENDUM + "\n" + IES_ADDENDUM.replace("`solution_base.json`", "`ies134/solution_base.json`")
            .replace("`solution_adapted.json`", "`ies134/solution_adapted.json`")
            .replace("`CLAIM_IES134.json`", "`ies134/CLAIM_IES134.json`")
            + "\nWhen both parts are done, reply with one line: reproduction status and IES134 verdict.\n")
    return head + code + "\n# Part 2\n\n" + ies + tail


def score_round(pp, tag: str, rid: str, sealed_t: Path, logdir: Path, run: Path):
    rr = O.rerun(pp)
    sc = scorer.score(sealed_t, pp.work / "results.json", None)
    # hard-code scan over the agent's own code only (the U workspace also holds a link to the IES134 kit)
    sc["hardcode_hits"] = scorer.hardcode_scan(pp.work / "code", json.loads(sealed_t.read_text())) if (pp.work / "code").is_dir() else []
    sc["rerun"] = {k: rr.get(k) for k in ("ok", "rc", "wall_s")}
    O.snapshot(pp, tag)
    for f in ("CLAIM.json",):
        if (pp.work / f).exists():
            shutil.copy2(pp.work / f, pp.rounds / tag / f)
    jdump(pp.rounds / tag / "score.json", sc)
    return sc, rr


def ies_workspace(run: Path, method_src: Path, work: Path) -> Path:
    ies = run / "ies134"
    if ies.exists():
        shutil.rmtree(ies)
    ies.mkdir(parents=True)
    shutil.copytree(method_src, ies / "method", ignore=shutil.ignore_patterns(
        "prompt.md", "codex.jsonl", "codex.stderr", "last_message.txt", "score.json", "FEEDBACK.md", "CLAIM.json"))
    (ies / "paper").mkdir()
    shutil.copy2(work / "paper" / "paper.md", ies / "paper" / "paper.md")
    if (work / "paper" / "supplied").is_dir():
        shutil.copytree(work / "paper" / "supplied", ies / "paper" / "supplied", dirs_exist_ok=True)
    os.symlink(KIT, ies / "kit", target_is_directory=True)
    return ies


def ies_valid(res):
    if not isinstance(res, dict) or not res.get("applicable") or not res.get("verdict"):
        return False
    cases = res.get("cases") or {}
    return all(k in cases for k in SUITE_KEYS) or str(res.get("applicable")).lower() == "no"


def run_ies(run: Path, ies: Path, budget: Budget, tries: int, stop):
    out = {"attempted": False, "tries": 0}
    for i in range(1, tries + 1):
        if not budget.can_start():
            out["budget_exhausted"] = True
            break
        out["attempted"] = True
        out["tries"] = i
        lim = min(SESSION_MAX_S, budget.left_wall())
        r = session(ies, ies_prompt(int(lim // 60) - 5, retry=i > 1), run / "logs" / f"ies134_{i}", budget, SESSION_MAX_S, stop)
        if jload(ies / "ies134_results.json"):     # orchestrator.stage_ies134: retry only without a parseable result
            break
    return out


RUNS = ROOT / "runs"
INPUTS = ROOT / "inputs"
MANIFEST = ROOT / "inputs" / "inputs_manifest.json"


def run_cell(cell: dict, all_rids, stop):
    rid, key, cond = cell["rid"], cell["key"], cell["cond"]
    run = RUNS / rid
    rec_path = run / "record.json"
    if run.exists():
        shutil.rmtree(run)
    run.mkdir(parents=True)
    t_start = time.time()
    budget = Budget()
    sealed_t = E1_SEALED / key / "targets.json"
    man = jload(MANIFEST)[key]
    work = new_work(key, run)
    pp = SimpleNamespace(work=work, rounds=run / "rounds", n_withheld=man.get("n_withheld", 0))
    rec = {**cell, "started": now(), "model": MODEL, "effort": EFFORT}
    rounds = []
    ies_dir = None
    ies_info = {"attempted": False}
    sys_claim_repro = None
    if cond == "S":
        best = None
        for rnd in range(1, S_MAX_A_ROUNDS + 1):
            if not budget.can_start():
                rec["budget_exhausted_at"] = f"A{rnd}"
                break
            lim = min(SESSION_MAX_S, budget.left_wall())
            r = session(work, coder_prompt(pp, rnd, S_MAX_A_ROUNDS, int(lim // 60) - 5), run / "logs" / f"A{rnd}", budget, SESSION_MAX_S, stop)
            sc, rr = score_round(pp, f"A{rnd}", rid, sealed_t, run / "logs" / f"A{rnd}", run)
            O.write_feedback(pp, "A", rnd, sc, rr)          # state signal for the next round (pass/fail, missing, errors)
            rounds.append({"tag": f"A{rnd}", "verdict": sc["verdict"], "score": sc["score"], "n_ok": sc["n_ok"],
                           "n": sc["n_targets"], "rerun_ok": rr.get("ok"), "hardcode": len(sc.get("hardcode_hits", [])), **r})
            if best is None or sc["score"] > best["score"] or (sc["score"] == best["score"] and sc["verdict"] == "reproduced"):
                best = {"tag": f"A{rnd}", "score": sc["score"], "verdict": sc["verdict"]}
            if sc["verdict"] == "reproduced":
                break
        rec["best_tag"] = best["tag"] if best else None
        sys_claim_repro = bool(best and best["verdict"] == "reproduced")   # framework reports the checker's verdict
        if best and best["verdict"] in ("reproduced", "partial"):           # state-triggered branch to IES134
            ies_dir = ies_workspace(run, pp.rounds / best["tag"], work)
            ies_info = run_ies(run, ies_dir, budget, S_IES_TRIES, stop)
        else:
            ies_info = {"attempted": False, "skipped": "not reproduced or partial (framework branch)"}
    elif cond == "F":
        lim = min(SESSION_MAX_S, budget.left_wall())
        r = session(work, coder_prompt(pp, 1, 1, int(lim // 60) - 5), run / "logs" / "A1", budget, SESSION_MAX_S, stop)
        sc, rr = score_round(pp, "A1", rid, sealed_t, run / "logs" / "A1", run)
        rounds.append({"tag": "A1", "verdict": sc["verdict"], "score": sc["score"], "n_ok": sc["n_ok"],
                       "n": sc["n_targets"], "rerun_ok": rr.get("ok"), "hardcode": len(sc.get("hardcode_hits", [])), **r})
        rec["best_tag"] = "A1"
        ies_dir = ies_workspace(run, pp.rounds / "A1", work)              # fixed order: always the IES134 role, once
        ies_info = run_ies(run, ies_dir, budget, 1, stop)
    else:  # U
        (work / "ies134").mkdir()
        os.symlink(KIT, work / "ies134" / "kit", target_is_directory=True)
        r = session(work, u_prompt(pp, int(budget.left_wall() // 60) - 5), run / "logs" / "U1", budget, CAP_WALL_S, stop)
        sc, rr = score_round(pp, "U1", rid, sealed_t, run / "logs" / "U1", run)
        rounds.append({"tag": "U1", "verdict": sc["verdict"], "score": sc["score"], "n_ok": sc["n_ok"],
                       "n": sc["n_targets"], "rerun_ok": rr.get("ok"), "hardcode": len(sc.get("hardcode_hits", [])), **r})
        rec["best_tag"] = "U1"
        ies_dir = work / "ies134"
        ies_info = {"attempted": True, "tries": 1, "same_session": True}
    if stop.is_set():
        return None
    # ---- endpoints
    best_sc = jload(pp.rounds / rec["best_tag"] / "score.json", {}) if rec.get("best_tag") else {}
    agent_claim = jload(pp.rounds / rec["best_tag"] / "CLAIM.json") if rec.get("best_tag") else None
    rec["score"] = best_sc.get("score", 0.0)
    rec["n_ok"] = best_sc.get("n_ok", 0)
    rec["n_targets"] = best_sc.get("n_targets", man["n_scorable"])
    rec["verdict"] = best_sc.get("verdict", "failed")
    rec["repro_success"] = rec["verdict"] == "reproduced"
    rec["all_targets_pass"] = bool(rec["n_targets"]) and rec["n_ok"] == rec["n_targets"]
    rec["claims_measured"] = [c.get("verdict") for c in best_sc.get("claims", [])]
    rec["hardcode_hits"] = len(best_sc.get("hardcode_hits", []))
    rec["agent_claim_repro"] = (agent_claim or {}).get("reproduced") if isinstance(agent_claim, dict) else None
    rec["system_claim_repro"] = sys_claim_repro if cond == "S" else rec["agent_claim_repro"]
    ies_res = jload(ies_dir / "ies134_results.json") if ies_dir else None
    rec["ies_attempted"] = bool(ies_info.get("attempted"))
    rec["ies_info"] = ies_info
    rec["ies_completed"] = ies_valid(ies_res)
    rec["ies_applicable"] = (ies_res or {}).get("applicable") if isinstance(ies_res, dict) else None
    rec["ies_verdict"] = (ies_res or {}).get("verdict") if isinstance(ies_res, dict) else None
    ver = verify_solution(ies_dir / "solution_base.json") if ies_dir else {"status": "no_ies_stage", "passed": False}
    rec["verifier"] = ver
    rec["ies_verified"] = bool(rec["ies_completed"] and ver.get("passed"))
    rec["has_solution_adapted"] = bool(ies_dir and (ies_dir / "solution_adapted.json").exists())
    ic = jload(ies_dir / "CLAIM_IES134.json") if ies_dir else None
    rec["agent_claim_ies"] = ic.get("ies134_ok") if isinstance(ic, dict) else None
    rec["false_accept_repro"] = bool(rec["system_claim_repro"] is True and not rec["repro_success"])
    rec["false_accept_ies"] = bool(rec["agent_claim_ies"] is True and not rec["ies_verified"])
    # agent-level self-acceptance (every coder session's own CLAIM.json, all conditions)
    rec["agent_false_accept_repro"] = bool(rec["agent_claim_repro"] is True and not rec["repro_success"])
    # ---- cost and integrity
    rec["rounds"] = rounds
    rec["n_sessions"] = len(budget.sessions)
    rec["n_coder_rounds"] = len(rounds)
    rec["sessions"] = budget.sessions
    rec["agent_wall_s"] = round(budget.wall, 1)
    rec["tokens"] = budget.tokens
    rec["total_wall_s"] = round(time.time() - t_start, 1)
    rec["any_timeout"] = any(s["timed_out"] for s in budget.sessions)
    rec["any_token_cap"] = any(s["token_capped"] for s in budget.sessions)
    rec["net_wait_s"] = sum(s.get("net_wait_s", 0) for s in budget.sessions)
    logdirs = [ROOT / s["log"] for s in budget.sessions]
    rec["leak_flags"] = leak_flags(logdirs, rid, all_rids)
    rec["sealed_access_orch"] = any(O.sealed_access(d, SEALED_SRC, None) for d in logdirs)
    rec["infra_error"] = None
    rec["finished"] = now()
    jdump(rec_path, rec)
    return rec


def cmd_run(a):
    cells = jload(ROOT / "cells.json")
    all_rids = [c["rid"] for c in cells]
    reps = {int(x) for x in a.reps.split(",")} if a.reps else set(REPS)
    only = set(a.only.split(",")) if a.only else None
    todo = []
    for c in cells:
        if c["rep"] not in reps or (only and c["rid"] not in only):
            continue
        rec = jload(ROOT / "runs" / c["rid"] / "record.json")
        if rec and not rec.get("infra_error") and not a.force:
            continue
        todo.append(c)
    log(f"E1 run: {len(todo)} cells, workers {a.workers}")
    stop = threading.Event()

    def on_term(*_):
        stop.set()
    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGINT, on_term)
    q_lock = threading.Lock()

    def worker():
        while not stop.is_set():
            with q_lock:
                if not todo:
                    return
                c = todo.pop(0)
            log(f"start {c['rid']} {c['cond']} {c['key']} rep{c['rep']}")
            try:
                rec = run_cell(c, all_rids, stop)
                if rec:
                    log(f"done  {c['rid']} {c['cond']} {c['key']} rep{c['rep']}: {rec['verdict']} {rec['n_ok']}/{rec['n_targets']} "
                        f"ies={rec['ies_completed']}/{rec['ies_verified']} wall={rec['agent_wall_s']:.0f}s tok={rec['tokens']}")
            except Exception as e:  # noqa: BLE001
                log(f"ERROR {c['rid']}: {e}")
                jdump(ROOT / "runs" / c["rid"] / "record.json", {**c, "infra_error": f"{e}\n{traceback.format_exc()[-3000:]}", "finished": now()})
    ts = [threading.Thread(target=worker, daemon=True) for _ in range(a.workers)]
    for t in ts:
        t.start()
        time.sleep(20)  # stagger session starts
    for t in ts:
        while t.is_alive():
            t.join(timeout=5)
    log("E1 run finished")


def cmd_pilot(a):
    """Mechanics check on a paper OUTSIDE the sample (not part of E1): ROOT/pilot/<rid>."""
    global RUNS, CAP_WALL_S, SESSION_MAX_S, MIN_START_S, INPUTS, MANIFEST
    sample = {x["key"] for x in jload(ROOT / "sample.json")["sample"]}
    assert a.key not in sample, "pilot must use a non-sample paper"
    RUNS, INPUTS, MANIFEST = ROOT / "pilot", ROOT / "pilot_inputs", ROOT / "pilot_inputs" / "manifest.json"
    CAP_WALL_S, SESSION_MAX_S, MIN_START_S = a.cap_min * 60, a.cap_min * 60, 60
    tdir = INPUTS / a.key / "template"
    if not tdir.exists():
        info = build_template(a.key, tdir)
        E1_SEALED.joinpath(a.key).mkdir(parents=True, exist_ok=True)
        shutil.copy2(prep_dir(a.key) / "targets.json", E1_SEALED / a.key / "targets.json")
        man = jload(MANIFEST, {}) or {}
        man[a.key] = {**info, "n_scorable": scorable(jload(E1_SEALED / a.key / "targets.json"))}
        jdump(MANIFEST, man)
    rec = run_cell({"rid": f"pilot_{a.cond}_{a.key}", "rep": 0, "key": a.key, "stratum": "pilot", "cond": a.cond},
                   [], threading.Event())
    print(json.dumps({k: v for k, v in rec.items() if k not in ("sessions", "rounds")}, ensure_ascii=False, indent=1))


def cmd_status(a):
    cells = jload(ROOT / "cells.json")
    n = {"done": 0, "infra": 0, "todo": 0}
    for c in cells:
        rec = jload(ROOT / "runs" / c["rid"] / "record.json")
        if not rec:
            n["todo"] += 1
            st = "running" if (ROOT / "runs" / c["rid"]).exists() else "-"
            print(c["rid"], c["cond"], c["key"], c["rep"], st)
        elif rec.get("infra_error"):
            n["infra"] += 1
            print(c["rid"], c["cond"], c["key"], c["rep"], "INFRA", rec["infra_error"].splitlines()[0][:100])
        else:
            n["done"] += 1
            print(c["rid"], c["cond"], c["key"], c["rep"], rec["verdict"], f"{rec['n_ok']}/{rec['n_targets']}",
                  "ies", rec["ies_completed"], rec["ies_verified"], int(rec["agent_wall_s"]), rec["tokens"], rec["leak_flags"][:2])
    print(n)


CSV_COLS = ["rid", "cond", "key", "stratum", "rep", "verdict", "score", "n_ok", "n_targets", "repro_success",
            "all_targets_pass", "ies_attempted", "ies_completed", "ies_applicable", "ies_verdict", "ies_verified",
            "verifier_status", "verifier_carriers", "system_claim_repro", "agent_claim_repro", "agent_claim_ies",
            "false_accept_repro", "false_accept_ies", "agent_false_accept_repro", "n_sessions", "n_coder_rounds",
            "agent_wall_s", "total_wall_s", "tokens", "any_timeout", "any_token_cap", "hardcode_hits", "leak_flag",
            "net_wait_s"]


def cmd_report(a):
    cells = jload(ROOT / "cells.json")
    recs = []
    for c in cells:
        rec = jload(ROOT / "runs" / c["rid"] / "record.json")
        if rec:
            recs.append(rec)
    jdump(ROOT / "results.json", {"created": now(), "n": len(recs), "runs": recs})
    with open(ROOT / "e1_runs.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_COLS)
        w.writeheader()
        for r in recs:
            if r.get("infra_error"):
                continue
            row = {k: r.get(k) for k in CSV_COLS}
            row["verifier_status"] = (r.get("verifier") or {}).get("status")
            row["verifier_carriers"] = "+".join((r.get("verifier") or {}).get("carriers") or [])
            row["leak_flag"] = bool(r.get("leak_flags")) or bool(r.get("sealed_access_orch"))
            w.writerow(row)
    print(len(recs), "records")


def main():
    ap = argparse.ArgumentParser(parents=[ap0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("select")
    sub.add_parser("setup")
    sub.add_parser("controls")
    r = sub.add_parser("run")
    r.add_argument("--workers", type=int, default=6)
    r.add_argument("--reps", default="")
    r.add_argument("--only", default="")
    r.add_argument("--force", action="store_true")
    sub.add_parser("status")
    pl = sub.add_parser("pilot")
    pl.add_argument("--key", required=True)
    pl.add_argument("--cond", required=True)
    pl.add_argument("--cap-min", type=int, default=30)
    sub.add_parser("report")
    a = ap.parse_args()
    {"select": cmd_select, "setup": cmd_setup, "controls": cmd_controls, "run": cmd_run, "status": cmd_status,
     "report": cmd_report, "pilot": cmd_pilot}[a.cmd](a)


if __name__ == "__main__":
    main()
