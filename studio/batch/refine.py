"""Figure refinement: rebuild a reproduced paper's result figures one to one, from simulation.

    python refine.py --root ~/p2e-refine run [--keys K1,K2 | --queue queue.txt] [--workers 12] [--max-rounds 4]
    python refine.py --root ~/p2e-refine status

The numeric verdict of a paper (blind / target-visible / supplemented rounds, orchestrator.py) is not touched here.
Each round: an agent improves simulation and drawing with the original figures in view -> code/run.py is rerun in a
clean folder that holds only code/ (no paper, no images) and must give the same numbers -> an independent agent session
compares every pair and traces each plotted series to a computation -> its defects are the next round's feedback.
A figure that passed is frozen (kept in best/) and is never lost by a later round.

Layout  ROOT/papers/<key>/{paper/, prev/, tools/, code/, figures/, figure_map.json, NOTES.md, check/, rerun.json,
        judge.json, FEEDBACK.md, logs/r<n>/, best/, refine_status.json}
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROMPTS = HERE / "prompts"
HOME = Path.home()
CODEX = os.environ.get("REFINE_CODEX") or str(HOME / ".local/bin/codex")
PY = os.environ.get("REFINE_PYTHON") or sys.executable
MODEL = os.environ.get("REFINE_MODEL", "gpt-6.3-astra")
EFFORTS = os.environ.get("REFINE_EFFORTS", "medium,medium,high,xhigh").split(",")
JUDGE_EFFORT = os.environ.get("REFINE_JUDGE_EFFORT", "medium")
SANDBOX = os.environ.get("REFINE_SANDBOX", "workspace-write")  # "landbox": confinement by landbox.py (no namespaces)
PROXY_PORT = os.environ.get("REFINE_PROXY_PORT", "20171")
THREADS = int(os.environ.get("REFINE_THREADS", "6"))
MAX_FIGS = int(os.environ.get("REFINE_MAX_FIGS", "8"))
MINUTES = [int(x) for x in os.environ.get("REFINE_MINUTES", "80,60,60,60").split(",")]
RERUN_S = int(os.environ.get("REFINE_RERUN_S", 30 * 60))
LIMIT_ERR = re.compile(r"usage limit|rate limit reached|quota exceeded|too many requests|\b429\b", re.I)
NET_ERR = re.compile(r"waiting for network|error sending request|stream disconnected|Connection (?:reset|refused)|"
                     r"failed to connect|dns error|tls handshake|timed out waiting for", re.I)
_lock, _stop = threading.Lock(), threading.Event()


def now():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def log(m):
    with _lock:
        print(f"[{now()}] {m}", flush=True)


def jload(p, default=None):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return default


def jdump(p, o):
    p = Path(p)
    t = p.with_suffix(p.suffix + ".tmp")
    t.write_text(json.dumps(o, ensure_ascii=False, indent=1))
    t.replace(p)


def kill(p):
    for s in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(os.getpgid(p.pid), s)
        except (OSError, ProcessLookupError):
            return
        time.sleep(4)


def confined(rw, ro=(), port="9"):
    """landbox.py prefix; port 9 (nothing listens there) means no network."""
    pre = [sys.executable, str(HERE / "landbox.py")]
    for d in (*rw, "/dev", "/proc"):
        pre += ["--rw", str(d)]
    for d in ("/usr", "/bin", "/lib", "/lib64", "/etc", "/sys", "/run/systemd/resolve", "/opt", "/var/cache/fontconfig", HOME / ".bashrc",
              HOME / "miniforge3", HOME / "anaconda3", HOME / "gurobi.lic", Path(PY).parent.parent, *ro):
        pre += ["--ro", str(d)]
    return [*pre, "--port", port, "--"]


def codex(cwd: Path, prompt: str, logdir: Path, effort: str, timeout_s: int, images=()):
    """One Codex session; waits and repeats while the service is unreachable or the account limit is reached."""
    logdir.mkdir(parents=True, exist_ok=True)
    (logdir / "prompt.md").write_text(prompt)
    wait = 120
    while True:
        box = SANDBOX == "landbox"
        cmd = [CODEX, "exec", "--skip-git-repo-check", "-C", str(cwd), "-s", "danger-full-access" if box else SANDBOX, "-m", MODEL, "-c",
               f'model_reasoning_effort="{effort}"', "-c", 'shell_environment_policy.exclude=["*proxy*","*PROXY*"]',
               "--json", "-o", str(logdir / "last_message.txt")]
        if box:  # writes: this paper's folder, its own tmp, Codex state; reads: system, Python, Codex - nothing else in $HOME
            tmp = cwd / ".tmp"
            tmp.mkdir(exist_ok=True)
            cmd = [*confined((cwd, HOME / ".codex"), (HOME / ".local",), PROXY_PORT), *cmd]
        for im in images:
            cmd += ["-i", str(im)]
        cmd += ["--", prompt]
        env = dict(os.environ, PATH=f"{HOME}/.local/bin:{Path(PY).parent}:" + os.environ.get("PATH", ""), MPLBACKEND="Agg")
        for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMBA_NUM_THREADS"):
            env[k] = "2"
        if box:
            env.update(TMPDIR=str(tmp), MPLCONFIGDIR=str(tmp / "mpl"), XDG_CACHE_HOME=str(tmp / "cache"), NUMBA_CACHE_DIR=str(tmp / "numba"))
        t0, timed_out = time.time(), False
        with open(logdir / "codex.jsonl", "wb") as out, open(logdir / "codex.stderr", "wb") as err:
            p = subprocess.Popen(cmd, stdout=out, stderr=err, stdin=subprocess.DEVNULL, env=env, start_new_session=True)
            while p.poll() is None:
                if time.time() - t0 > timeout_s or _stop.is_set():
                    timed_out = True
                    kill(p)
                    break
                time.sleep(3)
        wall = round(time.time() - t0, 1)
        tail = "".join((logdir / f).read_text(errors="ignore")[-5000:] for f in ("codex.jsonl", "codex.stderr"))
        tok = 0
        for m in re.finditer(r'"usage":\{"input_tokens":(\d+).*?"output_tokens":(\d+)', (logdir / "codex.jsonl").read_text(errors="ignore")):
            tok += int(m[1]) + int(m[2])
        r = {"rc": p.returncode, "timed_out": timed_out, "wall_s": wall, "tokens": tok, "effort": effort}
        failed = p.returncode not in (0, None) and not timed_out
        if failed and not _stop.is_set() and (LIMIT_ERR.search(tail) or NET_ERR.search(tail)):
            why = "account limit" if LIMIT_ERR.search(tail) else "network"
            log(f"{cwd.name}: {why}; retry in {wait}s")
            for _ in range(wait // 5):
                if _stop.is_set():
                    break
                time.sleep(5)
            wait = min(wait * 2, 1800)
            continue
        return r


SBS = '''"""side-by-side check image: python tools/sbs.py ORIGINAL REPRODUCTION [OUT]"""
import sys
from pathlib import Path
from PIL import Image
a, b = (Image.open(p).convert("RGB") for p in sys.argv[1:3])
out = Path(sys.argv[3]) if len(sys.argv) > 3 else Path("check") / (Path(sys.argv[2]).stem + "_sbs.png")
out.parent.mkdir(exist_ok=True)
ra, rb = a.width / a.height, b.width / b.height
H = 900
a2, b2 = a.resize((round(H * ra), H), Image.LANCZOS), b.resize((round(H * rb), H), Image.LANCZOS)
c = Image.new("RGB", (a2.width + b2.width + 40, H), (120, 120, 120))
c.paste(a2, (0, 0)); c.paste(b2, (a2.width + 40, 0)); c.save(out)
print(f"{out}  aspect original {ra:.3f}  reproduction {rb:.3f}  ratio {rb / ra:.3f} (target 1.00 +- 0.03)")
'''


class P:
    def __init__(self, root, key):
        self.key, self.d = key, Path(root) / "papers" / key
        self.st = jload(self.d / "refine_status.json", {}) or {}

    def save(self, **kw):
        self.st.update(kw, updated=now())
        jdump(self.d / "refine_status.json", self.st)


def fig_list(p: P):
    fm = jload(p.d / "figure_map.json", {}) or {}
    ok, bad = [], []
    for f in fm.get("figures") or []:
        why = []
        if not isinstance(f, dict) or not re.fullmatch(r"[A-Za-z0-9_\-]{2,40}", str(f.get("id"))):
            bad.append((str(f)[:60], "bad id")); continue
        o = p.d / "paper/images" / Path(str(f.get("orig"))).name
        r, c = p.d / str(f.get("repro")), p.d / str(f.get("data"))
        if not o.is_file(): why.append("original crop not found: " + str(f.get("orig")))
        if not r.is_file(): why.append("missing " + str(f.get("repro")))
        if not c.is_file(): why.append("missing " + str(f.get("data")))
        (bad.append((f["id"], "; ".join(why))) if why else ok.append(f))
    seen = {}
    for f in ok:
        seen.setdefault(Path(f["orig"]).name, []).append(f["id"])
    for o, ids in seen.items():
        if len(ids) > 1: bad.append((",".join(ids), f"{o} is mapped to more than one reproduced figure"))
    return ok, bad, fm


def numbers(path):
    out = []
    try:
        with open(path, newline="") as fh:
            for row in csv.reader(fh):
                for x in row:
                    try: out.append(float(x))
                    except ValueError: pass
    except OSError:
        pass
    return out


def rerun(p: P, figs):
    """Run code/run.py where only code/ exists; compare every figure's CSV with the delivered one."""
    c = p.d / ".clean"
    shutil.rmtree(c, ignore_errors=True)
    c.mkdir()
    res = {"ok": False, "figures": {}}
    leaks = []
    for f in (p.d / "code").rglob("*.py"):
        t = f.read_text(errors="ignore")
        for m in re.finditer(r"(page_\d+_(?:chart|image|table)_\d+|paper/images|prev/|/home/\w+/[\w\-./]*)", t):
            leaks.append(f"{f.name}: {m[1]}")
    res["path_hits"] = leaks[:10]
    if not (p.d / "code/run.py").is_file():
        res["error"] = "code/run.py not found"
        jdump(p.d / "rerun.json", res); return res
    shutil.copytree(p.d / "code", c / "code", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (c / "figures").mkdir()
    env = dict(os.environ, MPLBACKEND="Agg", OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="2", MKL_NUM_THREADS="2")
    t0 = time.time()
    with open(c / "log.txt", "wb") as lg:
        pre = []
        if SANDBOX == "landbox":
            (c / ".tmp").mkdir()
            env.update(TMPDIR=str(c / ".tmp"), MPLCONFIGDIR=str(c / ".tmp/mpl"), XDG_CACHE_HOME=str(c / ".tmp/cache"), NUMBA_CACHE_DIR=str(c / ".tmp/numba"))
            pre = confined((c,))
        q = subprocess.Popen([*pre, PY, "code/run.py"], cwd=c, stdout=lg, stderr=subprocess.STDOUT, env=env, start_new_session=True)
        try: rc = q.wait(RERUN_S)
        except subprocess.TimeoutExpired:
            kill(q); rc = "timeout"
    res.update(rc=rc, wall_s=round(time.time() - t0, 1))
    if rc != 0:
        res["error"] = (c / "log.txt").read_text(errors="ignore")[-1500:]
    allok = rc == 0
    for f in figs:
        a, b = numbers(p.d / f["data"]), numbers(c / f["data"])
        timing = any((s or {}).get("source") == "measured_time" for s in f.get("series") or [] if isinstance(s, dict))
        if not (c / f["repro"]).is_file() or not b: v = "not regenerated"
        elif timing: v = "ok"  # wall-clock values differ between runs
        elif len(a) != len(b): v = f"different number of values ({len(a)} vs {len(b)})"
        else:
            sc = max((abs(x) for x in a if math.isfinite(x)), default=1) or 1
            e = max((abs(x - y) for x, y in zip(a, b) if math.isfinite(x) and math.isfinite(y)), default=0) / sc
            v = "ok" if e < 1e-3 else f"values differ by {e:.1%} of full scale"
        res["figures"][f["id"]] = v
        allok &= v == "ok"
    res["ok"] = bool(allok)
    jdump(p.d / "rerun.json", res)
    shutil.rmtree(c, ignore_errors=True)
    return res


def freeze(p: P, figs, judge, rnd):
    """Keep each figure's best accepted or highest-scored version in best/ (PNG, CSV, map entry, code of that round)."""
    b = p.d / "best"
    (b / "figures").mkdir(parents=True, exist_ok=True)
    bm = jload(b / "best.json", {}) or {}
    J = {j.get("id"): j for j in (judge or {}).get("figures") or [] if isinstance(j, dict)}
    used = False
    for f in figs:
        j = J.get(f["id"])
        if not j: continue
        dims = [float(j.get(k) or 0) for k in ("layout", "axes", "series", "style", "data")]
        good = bool(min(dims) >= 8 and j.get("provenance_ok") and j.get("clean"))
        rank = [int(good), int(bool(j.get("provenance_ok"))), min(dims), sum(dims)]
        key = Path(f["orig"]).name
        if key in bm and bm[key]["rank"] >= rank: continue
        for s in (f["repro"], f["data"]):
            shutil.copy2(p.d / s, b / "figures" / Path(s).name)
        bm[key] = {"rank": rank, "pass": good, "round": rnd, "map": f, "judge": j}
        used = True
    if used:
        shutil.rmtree(b / f"code_r{rnd}", ignore_errors=True)
        shutil.copytree(p.d / "code", b / f"code_r{rnd}", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        shutil.copy2(p.d / "NOTES.md", b / f"NOTES_r{rnd}.md") if (p.d / "NOTES.md").is_file() else None
    jdump(b / "best.json", bm)
    return bm


def feedback(p: P, bad, rr, judge, bm, rnd):
    L = [f"# Feedback after round {rnd}", ""]
    if bad: L += ["## Files", *[f"- {a}: {b}" for a, b in bad], ""]
    if not rr.get("ok"):
        L += ["## Clean rerun of code/run.py (no paper folder available)", f"- rc={rr.get('rc')} {rr.get('error') or ''}",
              *[f"- {k}: {v}" for k, v in (rr.get("figures") or {}).items() if v != "ok"], *[f"- path found in code: {x}" for x in rr.get("path_hits") or []], ""]
    passed = [v["map"]["id"] for v in bm.values() if v["pass"]]
    L += ["## Accepted figures (keep them exactly as they are; their code must keep producing the same output)", "- " + (", ".join(passed) or "none"), "", "## Open defects"]
    for j in (judge or {}).get("figures") or []:
        if j.get("id") in passed: continue
        L.append(f"- {j.get('id')}: layout {j.get('layout')}, axes {j.get('axes')}, series {j.get('series')}, style {j.get('style')}, data {j.get('data')}, provenance {'ok' if j.get('provenance_ok') else 'FAILED'}")
        L += [f"    - {x}" for x in j.get("defects") or []]
    ms = (judge or {}).get("missing") or []
    if ms: L += ["", "## Original charts worth adding", *[f"- {x}" for x in ms]]
    (p.d / "FEEDBACK.md").write_text("\n".join(L) + "\n")


def deferred(p: P):
    """Original result charts left out only because of the per-run figure limit."""
    fm = jload(p.d / "figure_map.json", {}) or {}
    have = {Path(str(f.get("orig"))).name for f in fm.get("figures") or [] if isinstance(f, dict)}
    return [x for x in fm.get("not_reproduced") or [] if isinstance(x, dict) and x.get("kind") == "deferred" and Path(str(x.get("orig"))).name not in have]


def one(root, key, max_rounds, extend=0):
    p = P(root, key)
    if extend and p.st.get("state") == "done":
        n = len(deferred(p))
        if not n or not p.st.get("n_pass"):
            p.save(extended=True); return
        with open(p.d / "FEEDBACK.md", "a") as fh:
            fh.write(f"\n## Add the remaining original charts\n{n} result charts are listed as deferred in figure_map.json. Add up to {MAX_FIGS} of them now "
                     "with the same standard, keep every accepted figure and its code output unchanged, and update not_reproduced.\n")
        max_rounds = int(p.st.get("round") or 0) + extend
        p.save(state="running", extended=True)
    elif extend:  # interrupted extension: continue
        max_rounds = int(p.st.get("round") or 0) + 1
    (p.d / "tools").mkdir(exist_ok=True)
    (p.d / "tools/sbs.py").write_text(SBS)
    r0 = int(p.st.get("round") or 0)
    for rnd in range(r0 + 1, max_rounds + 1):
        if _stop.is_set(): return
        step = rnd - r0 if extend else rnd  # an extension starts again at the lowest setting
        eff, mins = EFFORTS[min(step, len(EFFORTS)) - 1], MINUTES[min(step, len(MINUTES)) - 1]
        p.save(state="running", stage=f"r{rnd} build", effort=eff)
        log(f"{key}: round {rnd} ({eff})")
        fb = "" if rnd == 1 else ("- `FEEDBACK.md`: an independent reviewer's findings on the current state of this folder. Fix every open defect; "
                                  "leave accepted figures untouched. Your earlier work is already in `code/`, `figures/`, `figure_map.json`.")
        pr = (PROMPTS / "refine.md").read_text().format(python=PY, feedback_line=fb, max_figs=MAX_FIGS, threads=THREADS, minutes=mins)
        r = codex(p.d, pr, p.d / f"logs/r{rnd}", eff, mins * 60 + 900)
        if _stop.is_set(): return
        figs, bad, _ = fig_list(p)
        p.save(stage=f"r{rnd} rerun")
        rr = rerun(p, figs)
        shutil.rmtree(p.d / "check", ignore_errors=True)
        for f in figs:
            subprocess.run([PY, "tools/sbs.py", f"paper/images/{Path(f['orig']).name}", f["repro"], f"check/{f['id']}_sbs.png"], cwd=p.d, capture_output=True)
        judge = None
        if figs:
            p.save(stage=f"r{rnd} review")
            (p.d / "judge.json").unlink(missing_ok=True)
            old = (jload(p.d / "best/best.json", {}) or {})
            same = {}  # accepted earlier and still the same numbers: no second review
            for f in figs:
                v = old.get(Path(f["orig"]).name)
                if v and v["pass"] and v["map"]["id"] == f["id"] and (p.d / "best/figures" / Path(f["data"]).name).is_file() \
                        and numbers(p.d / "best/figures" / Path(f["data"]).name) == numbers(p.d / f["data"]):
                    same[f["id"]] = v["judge"]
            todo = [f for f in figs if f["id"] not in same][:16]
            judge = {"figures": []}
            if todo:
                ask = (PROMPTS / "refine_judge.md").read_text().format() + "\nReview only these figures: " + ", ".join(f["id"] for f in todo) + ".\n"
                codex(p.d, ask, p.d / f"logs/r{rnd}_judge", JUDGE_EFFORT, 1800, [s for s in (p.d / f"check/{f['id']}_sbs.png" for f in todo) if s.is_file()])
                if _stop.is_set(): return
                judge = jload(p.d / "judge.json") or {"figures": []}
                judge["figures"] = [j for j in judge.get("figures") or [] if isinstance(j, dict) and j.get("id") not in same]
            judge["figures"] += [dict(j, id=i) for i, j in same.items()]
            for j in (judge or {}).get("figures") or []:  # a figure the clean rerun did not regenerate is never accepted
                if (rr.get("figures") or {}).get(j.get("id")) != "ok":
                    j["provenance_ok"], j["pass"] = False, False
                    j.setdefault("defects", []).insert(0, "clean rerun: " + str((rr.get("figures") or {}).get(j.get("id"))))
        bm = freeze(p, figs, judge, rnd)
        feedback(p, bad, rr, judge, bm, rnd)
        np_, n = sum(v["pass"] for v in bm.values()), len(bm)
        h = (p.st.get("history") or []) + [{"round": rnd, "build": r, "n": len(figs), "pass": np_, "best_n": n, "rerun_ok": rr.get("ok"), "t": now()}]
        p.save(round=rnd, history=h, n=n, n_pass=np_)
        log(f"{key}: round {rnd} done, {np_}/{n} figures accepted")
        if n and np_ == n and not bad and not (extend and deferred(p)): break
        # a paper whose remaining figures stopped improving for two rounds is left as it is
        if len(h) >= 3 and h[-1]["pass"] == h[-2]["pass"] == h[-3]["pass"] and np_: break
    p.save(state="done", stage=None)


def env_check(p: P):
    """What the environment check really looks at: interpreter, imported packages, syntax, input files."""
    import ast
    mods, syntax, files = set(), [], []
    for f in sorted((p.d / "code").rglob("*.py")):
        try:
            t = ast.parse(f.read_text())
        except SyntaxError as e:
            syntax.append(f"{f.name}: {e}"); continue
        for n in ast.walk(t):
            if isinstance(n, ast.Import): mods |= {a.name.split(".")[0] for a in n.names}
            elif isinstance(n, ast.ImportFrom) and n.module and not n.level: mods.add(n.module.split(".")[0])
    local = {f.stem for f in (p.d / "code").rglob("*.py")} | {d.name for d in (p.d / "code").rglob("*") if d.is_dir()}
    ext = sorted(m for m in mods if m not in local and m not in sys.stdlib_module_names)
    names = {"cv2": "opencv-python-headless", "skimage": "scikit-image", "sklearn": "scikit-learn", "yaml": "PyYAML", "PIL": "pillow"}
    q = subprocess.run([PY, "-c", "import json,sys,platform,importlib.metadata as m\nr={}\nfor x in sys.argv[1:]:\n"
                        "  a,b=x.split('=')\n  try: r[a]=m.version(b)\n  except Exception: r[a]=None\n"
                        "print(json.dumps({'python':platform.python_version(),'os':platform.platform(),'packages':r}))",
                        *[f"{m}={names.get(m, m)}" for m in ext]], capture_output=True, text=True)
    e = json.loads(q.stdout or "{}")
    for f in sorted((p.d / "code").rglob("*")):
        if f.suffix.lower() in (".json", ".csv", ".npz", ".npy", ".mat", ".txt", ".yaml", ".xlsx"):
            ok = f.stat().st_size > 0 and (f.suffix != ".json" or jload(f) is not None)
            files.append({"file": f.relative_to(p.d / "code").as_posix(), "bytes": f.stat().st_size, "ok": ok})
    e.update(syntax_errors=syntax, n_files=len(list((p.d / "code").rglob("*.py"))), data_files=files,
             missing=[k for k, v in (e.get("packages") or {}).items() if v is None], checked=now())
    jdump(p.d / "env.json", e)
    return e


def evaluate(root, key):
    """Agent-process record and four-level evaluation (analysis.json, checks.json) for a refined paper."""
    p = P(root, key)
    if p.st.get("state") != "done" or not p.st.get("n_pass"): return
    ok, why = False, "first run"
    for t in range(3):
        e = env_check(p)
        ask = (PROMPTS / "refine_eval.md").read_text().format(python=PY) + (f"\nThe previous attempt was rejected: {why}. Fix it.\n" if t else "")
        codex(p.d, ask, p.d / f"logs/eval{t + 1}", "medium", 2700)
        if _stop.is_set(): return
        a, c = jload(p.d / "analysis.json"), jload(p.d / "checks.json")
        why = "analysis.json or checks.json is missing or not valid JSON"
        if not isinstance(a, dict) or not isinstance(c, dict): continue
        lv = {l.get("id"): [x for x in l.get("checks") or [] if isinstance(x, dict)] for l in (a.get("evaluation") or {}).get("levels") or [] if isinstance(l, dict)}
        why = "every level 1-4 needs at least two checks"
        if any(len(lv.get(i, [])) < 2 for i in (1, 2, 3, 4)): continue
        k = p.d / ".clean"
        shutil.rmtree(k, ignore_errors=True); k.mkdir(); (k / "figures").mkdir(); (k / ".tmp").mkdir()
        shutil.copytree(p.d / "code", k / "code", ignore=shutil.ignore_patterns("__pycache__"))
        env = {x: v for x, v in os.environ.items() if not any(s in x.upper() for s in ("KEY", "TOKEN", "SECRET", "PASSWORD"))}
        env.update(MPLBACKEND="Agg", TMPDIR=str(k / ".tmp"), MPLCONFIGDIR=str(k / ".tmp/mpl"), NUMBA_CACHE_DIR=str(k / ".tmp/nb"))
        pre = confined((k,)) if SANDBOX == "landbox" else []
        try: q = subprocess.run([*pre, PY, "code/checks.py"], cwd=k, env=env, capture_output=True, text=True, timeout=1200)
        except subprocess.TimeoutExpired: why = "code/checks.py took more than 20 minutes"; continue
        c2 = jload(k / "checks.json")
        shutil.rmtree(k, ignore_errors=True)
        why = "code/checks.py failed in a clean folder: " + (q.stderr or "")[-600:]
        if not isinstance(c2, dict) or not c2 or q.returncode: continue
        why = "every check of levels 3 and 4 needs a check_id whose entry in checks.json has a finite number as value"
        if any(not isinstance((c2.get(x.get("check_id")) or {}).get("value"), (int, float)) for i in (3, 4) for x in lv[i]): continue
        diff = [i for i, v in c.items() if bool((c2.get(i) or {}).get("pass")) != bool((v or {}).get("pass"))]
        ids = {x.get("check_id") for i in (3, 4) for x in lv[i]} - {None}
        wrong = [x.get("check_id") for i in (3, 4) for x in lv[i] if x.get("check_id") in c2 and bool(x.get("pass")) != bool(c2[x["check_id"]].get("pass"))]
        why = f"checks differ in a clean run: {diff}; pass flag in analysis.json differs from checks.json: {wrong}; unknown ids: {sorted(map(str, ids - set(c2)))}"
        if diff or wrong or ids - set(c2): continue
        ok = True
        break
    p.save(eval="done" if ok else "failed", eval_note=None if ok else why)
    log(f"{key}: evaluation {'done' if ok else 'failed: ' + why[:200]}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True)
    ap.add_argument("cmd", choices=["run", "extend", "evaluate", "status"])
    ap.add_argument("--keys"); ap.add_argument("--queue"); ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--max-rounds", type=int, default=4); ap.add_argument("--watch", action="store_true")
    ap.add_argument("--extend-rounds", type=int, default=3)
    ap.add_argument("--retry-eval", action="store_true", help="evaluate: also papers whose last evaluation failed")
    a = ap.parse_args()
    root = Path(a.root).expanduser()
    if a.cmd == "status":
        for f in sorted((root / "papers").glob("*/refine_status.json")):
            s = jload(f, {})
            print(f.parent.name, s.get("state"), s.get("stage"), f"round={s.get('round')}", f"{s.get('n_pass')}/{s.get('n')}", sep="\t")
        return
    signal.signal(signal.SIGTERM, lambda *_: _stop.set())
    signal.signal(signal.SIGINT, lambda *_: _stop.set())
    claimed = set()

    def pending():
        ks = a.keys.split(",") if a.keys else [l.split()[0] for l in Path(a.queue).expanduser().read_text().splitlines() if l.strip() and l[0] != "#"]
        ks = [k for k in ks if k not in claimed and (root / "papers" / k / "paper").is_dir()]
        if a.cmd == "extend": return [k for k in ks if ((s := P(root, k).st).get("state") == "done") != bool(s.get("extended"))]
        if a.cmd == "evaluate": return [k for k in ks if (s := P(root, k).st).get("state") == "done" and s.get("extended")
                                             and (not s.get("eval") or a.retry_eval and s["eval"] == "failed")]
        return [k for k in ks if P(root, k).st.get("state") != "done" and not P(root, k).st.get("extended")]

    def worker():
        while not _stop.is_set():
            with _lock:
                q = pending()
                k = q[0] if q else None
                if k: claimed.add(k)
            if not k:
                if a.watch and not _stop.is_set(): time.sleep(20); continue
                return
            try:
                if a.cmd == "evaluate": evaluate(root, k)
                else: one(root, k, a.max_rounds, a.extend_rounds if a.cmd == "extend" else 0)
            except Exception:
                log(f"{k}: ERROR\n{traceback.format_exc()}")
                P(root, k).save(**({"eval": "failed"} if a.cmd == "evaluate" else {"state": "error"}))  # an evaluation fault leaves the accepted figures as they are
    ts = [threading.Thread(target=worker, daemon=True) for _ in range(a.workers)]
    [t.start() for t in ts]
    while any(t.is_alive() for t in ts): time.sleep(1)


if __name__ == "__main__":
    main()
