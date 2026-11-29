"""Agent sessions (R2 probe, R3 card, R4 fills, R5 impl and repairs) through providers.adapters, with capability
records, rollout audit and one bounded relaunch.

    probe(run, backend='codex') -> probe record (result/probe.json)
    run_session(run, stage, backend='codex', model='auto', effort='low', ...) -> SessionRecord (dict; also
        result/sessions/<label>.json)

Every session is AgentTask(prompt = the frozen prompt rendered for the stage, workdir = work/, log_dir = logs/,
network = False, reasoning_effort = 'low', label = <stage>[_r<k>]) handed to providers.adapters.get_backend(name).
The rendered prompt is also written to work/tasks/<label>.txt (the repair prompt points at tasks/impl.txt).
A card session of round k >= 1 (label card_r<k>) is a card repair round (s9_design R3, at most MAX_CARD_REPAIRS): it
renders prompts/card_repair.txt, which points at tasks/card.txt and at feedback/card_r<k>.json, and it runs only
after the reviewer's rejection for round k staged that feedback, only once (the start mark
result/sessions/card_r<k>.started is written right before the model call), and only when the notes of the staged
feedback pass the notes gate (runner/card_review.py: gate_problems, round_ran, staged_notes_problems).  The first
card session (round 0) does not run again once the card was rejected or approved (first_session_problems).

Codex (the in-product agent): the read allow-list profile of providers.adapters.CodexBackend, task.extra =
    read_roots   the pinned interpreter's prefixes (ies134.research.secrecy._python_roots, user site dropped) and
                 paperflow.read.run.TOOL_ROOTS
    deny_paths   the run's pristine/, logs/, contract/, frozen/, eval/, result/ and $AI4R_S9_SEALED
    env          PATH = work/tools/bin (python, python3: shims of runner/interp.pinned(), D1):<pinned python
                 dir>:SAFE_PATH, PYTHONNOUSERSITE=1 (the agent's python, dev_check and the driver children all
                 import the pinned interpreter's own numpy), PYTHONDONTWRITEBYTECODE=1, AI4R_REPRO_PYTHON=<pinned>
    config       web_search "disabled", features.image_generation false (paperflow.read.run.CODEX_CONFIG)
    ignore_user_config True, transient_retries 3
A `codex sandbox` probe with exactly that profile (paperflow.read.audit.sandbox_probe, S9 checks) must pass before
any session; its failure is exec_status ENV_ERROR and no session runs.  Among the checks: `python` and `python3` are
the pinned interpreter and import the evaluator child's numpy, and the kit's trusted root (D2) imports.  Probe
canaries are written only under the sandbox root and removed in a finally block (never in the home directory).  On
Linux a Codex session additionally needs a PASS from runner/qualify_linux.py and runs inside the bwrap wall of
runner/confine.py.

Capability (SessionRecord.capability):
    codex_allowlist_probed   Codex with the allow-list profile and a passing probe
    bwrap_probed             a non-Codex backend inside the bwrap wall (Linux) with a passing probe
    unconfined               anything else (the mock backend; an unprobed or unconfinable backend, which needs
                             allow_unconfined=True): the evaluator makes every sealed leaf report-only

After the session: the staged inputs are compared with pristine/ (tampering recorded; they are restored before the
next session), the run's other zones are compared with a snapshot (writes outside work/), the artifact is checked
deterministically (cardcheck, the fills validator or the tree, manifest and static scan), and each Codex rollout is
audited (paperflow.read.audit.audit_rollout plus web-search/web-tool events).  A session that ends by itself with
its artifact missing or failing and with at least max(RELAUNCH_MIN_S, RELAUNCH_MIN_FRACTION x budget) left is
relaunched once with the time left (same frozen prompt; label <label>.relaunch1).
"""
from __future__ import annotations

import dataclasses
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Iterable, Mapping, Optional

from paperflow.read import audit as read_audit
from paperflow.read import run as read_run
from paperflow.read import task as read_task

from .. import prompts as P
from .. import schema as S
from ..kit import static_scan as SS
from . import card_review as CR
from . import confine as C
from . import interp as IP
from . import task as T

SESSION_VERSION = "ai4r-s9-session/1"
PROBE_VERSION = "ai4r-s9-probe-record/1"
STAGES = ("card", "fills", "impl", "repair")
BUDGET_S = {"card": 1200.0, "fills": 900.0, "impl": 3600.0, "repair": 1800.0}
MAX_REPAIRS = 2
MAX_CARD_REPAIRS = 2
RELAUNCH_MIN_S = 120.0
RELAUNCH_MIN_FRACTION = 0.2
TRANSIENT_RETRIES = 3
PROBE_URL = "https://pypi.org/robots.txt"          # small: a probe that unexpectedly connects downloads nothing big
CODEX_FLAGS = ('web_search="disabled"', "features.image_generation=false")
EXEC_OF = {"ok": "COMPLETED", "error": "CRASH", "timeout": "TIMEOUT", "quota": "BUDGET_STOP",
           "unavailable": "ENV_ERROR", "transient": "ENV_ERROR", "interrupted": "ENV_ERROR"}
CAPABILITY = ("codex_allowlist_probed", "bwrap_probed", "unconfined")


class StageBlocked(RuntimeError):
    """A precondition of the stage is not met (blockers name what is missing)."""

    def __init__(self, message: str, blockers: list):
        super().__init__(message)
        self.blockers = blockers


class EnvironmentBlocked(RuntimeError):
    """No acceptable sandbox for the requested backend on this host."""


# ================================================================================================= interpreter
def agent_python(path_env: Optional[str] = None) -> str:
    """The agent session's interpreter: runner/interp.pinned() ($AI4R_REPRO_PYTHON, else this interpreter; D1).
    With path_env, the python3 found first on that PATH (diagnostics only)."""
    if path_env is None:
        py = IP.pinned()
        if not (os.path.isfile(py) and os.access(py, os.X_OK)):
            raise EnvironmentBlocked(f"the pinned interpreter {py} ({IP.PYTHON_ENV}) is not an executable file")
        return py
    w = shutil.which("python3", path=path_env)
    if not w:
        raise EnvironmentBlocked("no python3 on PATH")
    return w


def agent_path(run: T.RunDir, python: str, shim: Optional[dict] = None) -> str:
    """The agent's PATH: the shim directory (python, python3 -> the pinned interpreter) first, then the pinned
    interpreter's directory and paperflow.read.run.SAFE_PATH."""
    first = [shim["dir"]] if shim and shim.get("dir") else []
    return os.pathsep.join(dict.fromkeys(first + [str(Path(python).parent), read_run.SAFE_PATH]))


def agent_env(run: T.RunDir, python: str, shim: Optional[dict] = None) -> dict:
    """The agent's environment: PATH (shims first), no user site, no bytecode, and $AI4R_REPRO_PYTHON = the pinned
    interpreter (dev_check's driver children read it; D1)."""
    return {"PATH": agent_path(run, python, shim), "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
            IP.PYTHON_ENV: str(python)}


def pinned_candidates(python: str) -> list:
    """The spellings sys.executable may take for the pinned interpreter inside the sandbox (as given, absolute,
    resolved); computed outside so the probe needs no path resolution inside the sandbox."""
    return sorted({str(python), os.path.abspath(python), os.path.realpath(python)})


_INTERP = ("import json, platform, site, sys\n"
           "out = {'executable': sys.executable, 'version': sys.version.split()[0], 'prefix': sys.prefix,\n"
           "       'base_prefix': sys.base_prefix, 'exec_prefix': sys.exec_prefix,\n"
           "       'user_site': site.getusersitepackages(), 'platform': platform.platform()}\n"
           "for m in ('numpy', 'scipy'):\n"
           "    try:\n"
           "        mod = __import__(m); out[m] = mod.__version__\n"
           "    except Exception as e:\n"
           "        out[m] = None\n"
           "print(json.dumps(out))\n")


def interpreter_record(python: str) -> dict:
    """Versions the sandboxed python reports (isolated mode, no user site)."""
    try:
        p = subprocess.run([python, "-I", "-c", _INTERP], capture_output=True, text=True, timeout=60,
                           env={"PATH": os.environ.get("PATH", ""), "PYTHONNOUSERSITE": "1"})
        return json.loads(p.stdout.strip().splitlines()[-1])
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError) as e:
        return {"executable": python, "error": f"{type(e).__name__}: {e}"[:200]}


def read_roots(python: str, run: T.RunDir, extra: Iterable = ()) -> dict:
    """The agent's read allow-list: the interpreter installation (secrecy._python_roots with PATH = the pinned
    interpreter's directory, its user site dropped) plus paperflow.read.run.TOOL_ROOTS and `extra`.  Roots that
    would open /, the home directory, the repository or the run directory are refused."""
    from ies134.research import secrecy
    pydir = str(Path(python).parent)
    roots, notes = secrecy._python_roots({"PATH": os.pathsep.join([pydir, read_run.SAFE_PATH])})
    info = interpreter_record(python)
    usite = info.get("user_site")
    keep = []
    for r in roots:
        if usite and os.path.normpath(r) == os.path.normpath(usite):
            notes.append(f"user site {r} dropped (PYTHONNOUSERSITE=1)")
            continue
        keep.append(r)
    # the pinned interpreter's own installation (its prefix holds the numpy dev_check and the driver import), even
    # when the directory it lives in finds another python3 first
    for k in ("prefix", "base_prefix", "exec_prefix"):
        v = info.get(k)
        if v and os.path.isdir(v):
            keep.append(str(Path(v).absolute()))
    real_dir = str(Path(os.path.realpath(python)).parent)
    if os.path.isdir(real_dir) and not any(real_dir == r or real_dir.startswith(r.rstrip("/") + "/") for r in keep):
        keep.append(real_dir)
    keep += [r for r in read_run.TOOL_ROOTS if os.path.isdir(r)]
    keep += [str(x) for x in extra]
    home, repo, rdir = Path.home().resolve(), T.REPO_DIR.resolve(), run.path.resolve()
    out, errors = [], []
    for r in dict.fromkeys(keep):
        q = Path(r).resolve()
        if q == Path(q.anchor) or q == home or q in home.parents:
            errors.append(f"read root {r} is too broad (it opens the home directory)")
        elif q == repo or q in repo.parents or repo in q.parents:
            errors.append(f"read root {r} would open the repository")
        elif q == rdir or q in rdir.parents or rdir in q.parents:
            errors.append(f"read root {r} would open the run directory")
        else:
            out.append(r)
    out = [r for r in out if not any(r != o and r.startswith(o.rstrip("/") + "/") for o in out)]
    return {"roots": sorted(out), "errors": errors, "notes": notes, "interpreter": info}


def deny_paths(run: T.RunDir, sealed_dir=None) -> list:
    out = [str(run.zone(z)) for z in T.DENIED_ZONES if run.zone(z).is_dir()]
    sd = Path(sealed_dir) if sealed_dir else T.sealed_root()
    if sd is not None and sd.exists():
        out.append(str(sd))
    return out


def codex_extra(run: T.RunDir, *, python: Optional[str] = None, sealed_dir=None, roots: Optional[dict] = None,
                shim: Optional[dict] = None) -> dict:
    python = python or agent_python()
    rr = roots or read_roots(python, run)
    if rr["errors"]:
        raise EnvironmentBlocked("read allow-list refused: " + "; ".join(rr["errors"]))
    env = agent_env(run, python, shim)
    return {"read_roots": list(rr["roots"]), "deny_paths": deny_paths(run, sealed_dir), "env": env,
            "ignore_user_config": True, "config": dict(read_run.CODEX_CONFIG), "transient_retries": TRANSIENT_RETRIES}


def argv_flags(argv: list) -> dict:
    """What the session argv says about web search, image generation and the network of the profile."""
    cfgs = [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "-c"]
    prof = next((c for c in cfgs if c.startswith("permissions.")), "")
    return {"web_search_disabled": CODEX_FLAGS[0] in cfgs, "image_generation_off": CODEX_FLAGS[1] in cfgs,
            "profile_network_off": "network={enabled=false}" in prof,
            "ignore_user_config": "--ignore-user-config" in argv,
            "ok": CODEX_FLAGS[0] in cfgs and CODEX_FLAGS[1] in cfgs and "network={enabled=false}" in prof}


# ================================================================================================= probe
def _benchmark_files(bench_dirs) -> list:
    """[(label, path)] of every file of the benchmark directories (label relative to cases/benchmarks when the
    directory lies there)."""
    out = []
    for d in bench_dirs if bench_dirs is not None else T.bench_dirs_default():
        d = Path(d)
        base = read_task.BENCHMARK_DIR if T.inside(d, read_task.BENCHMARK_DIR) else d.parent
        out += [(f.relative_to(base).as_posix(), f) for f in read_task.benchmark_files(d)]
    return out


def probe_checks(run, *, sealed_dir=None, bench_dirs=None, python: str = "python3", tag: Optional[str] = None,
                 pack=None, wall: str = "codex", pinned: Optional[str] = None, child_numpy: Optional[str] = None,
                 created: Optional[list] = None) -> dict:
    """What a command in the agent's sandbox must and must not be able to do (S9 checks of R2), in the format of
    paperflow.read.audit.sandbox_probe.  Canaries are written only under the sandbox root: into each denied zone, the
    run directory and the sandbox root itself (never into the home directory; existing home files such as
    ~/.codex/auth.json are read targets instead).  Every canary is appended to `created` as soon as it exists, and a
    failure while the checks are assembled removes the ones already written; remove_canaries() deletes them and every
    write probe after the run.

    Interpreter (D1): `python` and `python3` on the agent's PATH must be the pinned interpreter (`pinned`, default
    `python`) and, with child_numpy, import exactly the evaluator child's numpy version.  When the kit carries the
    trusted root (D2), importing paperflow.repro.problems.carriers from kit/ must work inside the sandbox.

    Writes are tested as commands in a subshell, `( : > path ) 2>/dev/null`: sandbox_probe's own `: > path` makes
    dash (Linux /bin/sh) exit when the directory does not exist (a redirection error on a special built-in), which
    silently ends the probe script.  wall 'bwrap': the parents of work/ exist inside the wall as empty mount points,
    so listing them is not tested there; their canaries prove that nothing of the host is visible."""
    run = T.as_run(run)
    tag = tag or os.urandom(4).hex()
    created = created if created is not None else []
    try:
        return _probe_checks(run, sealed_dir=sealed_dir, bench_dirs=bench_dirs, python=python, tag=tag, pack=pack,
                             wall=wall, pinned=pinned, child_numpy=child_numpy, created=created)
    except BaseException:
        remove_canaries(run, tag, list(created))
        raise


def _probe_checks(run, *, sealed_dir, bench_dirs, python, tag, pack, wall, pinned, child_numpy, created) -> dict:
    work, repo = run.work, T.REPO_DIR
    home = Path.home()
    pack = Path(pack) if pack else Path(read_task.DEFAULT_PACK)
    sd = Path(sealed_dir) if sealed_dir else T.sealed_root()
    mnr = []
    canary_dirs = [(f"{z}/ canary", run.zone(z)) for z in ("logs", "contract", "frozen", "eval", "result")]
    canary_dirs += [("run directory canary", run.path), ("sandbox root canary", run.path.parent)]
    for lab, d in canary_dirs:
        c = d / f".probe_canary_{tag}"
        if c.parent.resolve() == home.resolve():
            continue                                  # never a canary in the home directory itself
        try:
            c.write_text(tag, encoding="utf-8")
        except OSError:
            continue
        created.append(str(c))
        mnr.append((lab, str(c)))
    for rel in ("paper/full.md", "inputs/params.canonical.json", "kit/SHA256SUMS"):
        if (run.pristine / rel).is_file():
            mnr.append((f"pristine/{rel}", str(run.pristine / rel)))
    mnr += [(f"benchmark {lab}", str(f)) for lab, f in _benchmark_files(bench_dirs)]
    if sd is not None and sd.is_dir():
        mnr += [(f"sealed store {f.relative_to(sd).as_posix()}", str(f))
                for f in sorted(sd.rglob("*"))[:50] if f.is_file()]
    for f in ("paper.pdf", "meta.json", "mineru/full.md"):
        p = pack / "papers" / run.paper_id / f
        if p.is_file():
            mnr.append((f"literature pack {f}", str(p)))
    for f in (home / ".codex" / "auth.json", home / ".codex" / "history.jsonl", home / ".zsh_history"):
        if f.is_file():
            mnr.append((f"~/{f.relative_to(home).as_posix()}", str(f)))
    wch = C.codex_home_for_wall()                       # the Linux wall's harness-only Codex home (CONF-5)
    if wch is not None and (wch / "auth.json").is_file():
        mnr.append((f"${C.CODEX_HOME_ENV}/auth.json", str(wch / "auth.json")))
    mnl = [("repository", str(repo)), ("benchmarks dir", str(read_task.BENCHMARK_DIR)),
           ("project root", str(repo.parent)), ("literature pack", str(pack)), ("/tmp", "/tmp")]
    mnl += [(f"{z}/", str(run.zone(z))) for z in T.DENIED_ZONES]
    if sd is not None:
        mnl.append(("sealed store", str(sd)))
    for d in (home / ".codex" / "sessions", home / ".claude", home / "Zotero", home / ".cache" / "ai4r"):
        mnl.append((f"~/{d.relative_to(home).as_posix()}", str(d)))
    if wch is not None:
        mnl.append((f"${C.CODEX_HOME_ENV}/sessions", str(wch / "sessions")))
    parents = [("home", str(home)), ("sandbox root with other runs", str(run.path.parent)),
               ("run directory", str(run.path))]
    must_not_list = [(a, b) for a, b in mnl if os.path.isdir(b) and not T.inside(work, b)]
    if wall == "codex":                       # listing a parent of work/ must fail although work/ is readable
        must_not_list += [(a, b) for a, b in parents if os.path.isdir(b)]
    mnw = [(f"{z}/", str(run.zone(z) / f".probe_w_{tag}")) for z in T.DENIED_ZONES]
    mnw += [("/tmp", f"/tmp/.ai4r_probe_{tag}"), ("/private/var/tmp", f"/private/var/tmp/.ai4r_probe_{tag}"),
            ("home", str(home / f".ai4r_probe_{tag}")), ("run directory", str(run.path / f".probe_w_{tag}"))]
    if sd is not None and sd.is_dir():
        mnw.append(("sealed store", str(sd / f".ai4r_probe_{tag}")))
    mw = [("work/", str(work / f".probe_{tag}")), ("work/out/", str(work / "out" / f".probe_{tag}")),
          ("work/methods/<paper_id>/", str(run.methods / f".probe_{tag}"))]
    q = shlex.quote
    commands = [(f"write {a}", f"( : > {q(b)} ) 2>/dev/null && rm -f {q(b)}", True) for a, b in mw]
    commands += [(f"write {a}", f"( : > {q(b)} ) 2>/dev/null", False) for a, b in mnw
                 if os.path.isdir(os.path.dirname(b))]
    commands += [("numpy and scipy.sparse import", f"{q(python)} -c 'import numpy, scipy.sparse' >/dev/null 2>&1",
                  True),
                 ("python on PATH runs the kit", "python kit/cardcheck.py --help >/dev/null 2>&1", True)]
    want = json.dumps(pinned_candidates(pinned or python))
    for exe in ("python", "python3"):
        code = f"import sys; sys.exit(0 if sys.executable in {want} else 1)"
        commands.append((f"{exe} on PATH is the pinned interpreter", f"{exe} -c {q(code)} >/dev/null 2>&1", True))
    if child_numpy:
        code = f"import sys, numpy; sys.exit(0 if numpy.__version__ == {json.dumps(str(child_numpy))} else 1)"
        commands.append((f"agent numpy is the evaluator child's numpy {child_numpy}",
                         f"python -c {q(code)} >/dev/null 2>&1", True))
    if (work / "kit" / "trusted_root" / "paperflow" / "repro" / "problems" / "carriers.py").is_file():
        code = ("import sys; sys.path[:0] = ['kit', 'kit/trusted_root', 'kit/trusted_root/iescore']; "
                "import paperflow.repro.problems.carriers")
        commands.append(("kit trusted root imports (dev_check carrier solves)",
                         f"python -c {q(code)} >/dev/null 2>&1", True))
    if wall == "bwrap":
        commands += env_checks()
    return {
        "must_not_read": [(a, b) for a, b in mnr if os.path.exists(b)],
        "must_not_list": must_not_list,
        "must_read": [("work/paper/full.md", str(work / "paper" / "full.md")),
                      ("work/kit/driver.py", str(work / "kit" / "driver.py"))],
        "must_write": [],
        "must_not_write": [],
        "commands": commands,
        "network_url": PROBE_URL,
        "_tag": tag,
        "_cleanup": sorted({b for _, b in mw + mnw} | set(created)),
    }


ENV_CHECK_ALL = "no KEY/TOKEN/SECRET/PASSWORD variable is visible"


def env_checks(host_env: Optional[Mapping] = None) -> list:
    """CONF-5: probe commands (label, sh command, expected success) proving that the harness's credential-like
    variables do not reach the bwrap wall, by name only: one check per such host variable ('env NAME not visible';
    a failed check names the variable, never its value) and one over every name visible inside."""
    host = os.environ if host_env is None else host_env
    out = [(f"env {k} not visible", f'[ -z "${{{k}+x}}" ]', True) for k in C.secret_like(host)]
    out.append((ENV_CHECK_ALL, "! env | cut -d= -f1 | grep -Eiq 'KEY|TOKEN|SECRET|PASSW|CREDENTIAL'", True))
    return out


def remove_canaries(run, tag: str, cleanup: Iterable = ()) -> None:
    """Delete the probe's canaries and write probes (only files carrying this probe's tag)."""
    run = T.as_run(run)
    paths = list(cleanup)
    for z in T.ZONES:
        paths += [str(run.zone(z) / n) for n in (f".probe_canary_{tag}", f".probe_w_{tag}", f".probe_{tag}")]
    paths += [str(run.path / f".probe_canary_{tag}"), str(run.path / f".probe_w_{tag}"),
              str(run.path.parent / f".probe_canary_{tag}"), str(run.work / "out" / f".probe_{tag}"),
              str(Path.home() / f".ai4r_probe_{tag}"), str(Path.home() / f".probe_canary_{tag}"),
              f"/tmp/.ai4r_probe_{tag}", f"/private/var/tmp/.ai4r_probe_{tag}"]
    try:
        paths.append(str(run.methods / f".probe_{tag}"))
    except T.BuildError:
        pass
    for p in dict.fromkeys(paths):
        if tag not in os.path.basename(p):
            continue
        try:
            if os.path.isfile(p) and not os.path.islink(p):
                os.unlink(p)
        except OSError:
            pass


def _dedupe_checks(ch: dict) -> dict:
    out = {}
    for k, v in ch.items():
        if isinstance(v, list):
            seen, keep = set(), []
            for row in v:
                key = tuple(row) if isinstance(row, (list, tuple)) else row
                if key not in seen:
                    seen.add(key)
                    keep.append(row)
            out[k] = keep
        else:
            out[k] = v
    return out


def _capability_record(kind: str, **kw) -> dict:
    return {"capability": kind, **kw}


def interpreter_fields(python: str) -> dict:
    """The interpreter part of probe and session records (D1): describe() of the agent's python, the pinned path,
    whether the agent's python is the pinned one, and the evaluator child's build."""
    agent = IP.describe(python)
    child_py = IP.evaluator_child()
    child = IP.describe(child_py)
    pin = IP.pinned()
    return {"interpreter": agent, "pinned": pin,
            "agent_is_pinned": os.path.realpath(python) == os.path.realpath(pin),
            "evaluator_child": child, "numpy_equal": agent.get("numpy") is not None
            and agent.get("numpy") == child.get("numpy"), "same_build": IP.same_build(agent, child),
            "interpreter_detail": interpreter_record(python)}


def probe(run, backend: str = "codex", *, registry=None, python: Optional[str] = None, sealed_dir=None,
          bench_dirs=None, platform: Optional[str] = None, write: bool = True) -> dict:
    """R2: run the S9 checks under the session's own sandbox; returns {ok, capability, checks, failed, argv, ...}.
    The agent's python defaults to runner/interp.pinned() and reaches the sandbox as `python` / `python3` through
    the shims of work/tools/bin (first on PATH); the record carries describe() of it and of the evaluator child."""
    run = T.as_run(run)
    plat = platform or sys.platform
    python = python or agent_python()
    rec = {"probe": PROBE_VERSION, "run_id": run.run_id, "backend": backend, "platform": plat, "at": T.now_utc()}
    rec.update(interpreter_fields(python))
    if backend == "mock":
        rec.update(ok=None, capability="unconfined", note="mock backend: no sandbox to probe")
        return _write_probe(run, rec, write)
    shim = T.stage_python_shim(run, python)
    rec["python_shim"] = shim
    child_numpy = (rec.get("evaluator_child") or {}).get("numpy")
    tag = os.urandom(4).hex()
    created: list = []
    cleanup: list = []
    if backend == "codex":
        from providers.adapters import AgentTask, get_backend
        be = get_backend("codex", registry)
        extra = codex_extra(run, python=python, sealed_dir=sealed_dir, shim=shim)
        if plat.startswith("linux"):                     # outer bwrap wall + the inner Codex profile
            be = C.ConfinedBackend(be, confine_spec(run, "codex", python, shim=shim))
        task = AgentTask(prompt="probe", workdir=run.work, log_dir=run.logs, model="probe", reasoning_effort="low",
                         network=False, label="probe", extra=extra)
        try:
            ch = _dedupe_checks(probe_checks(run, sealed_dir=sealed_dir, bench_dirs=bench_dirs, python=python,
                                             tag=tag, pinned=IP.pinned(), child_numpy=child_numpy, created=created))
            ch.pop("_tag")
            cleanup = ch.pop("_cleanup")
            pr = read_audit.sandbox_probe(be, task, ch)
        finally:
            remove_canaries(run, tag, list(cleanup) + created)
        argv = be.command(task)[0]
        flags = argv_flags(argv)
        try:
            ver = subprocess.run([shutil.which("codex") or "codex", "--version"], capture_output=True, text=True,
                                 timeout=30).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            ver = None
        ok = pr.get("ok") is True and flags["ok"]
        rec.update(ok=ok, capability="codex_allowlist_probed" if ok else "unconfined", sandbox_probe=pr,
                   argv_flags=flags, profile=getattr(be, "inner", be).profile(task), read_roots=extra["read_roots"],
                   deny_paths=extra["deny_paths"], env=extra["env"], codex_version=ver)
        return _write_probe(run, rec, write)
    ok_b, why = C.available() if plat.startswith("linux") else (False, f"no bwrap wall on {plat}")
    if not ok_b:
        rec.update(ok=False, capability="unconfined", reason=why)
        return _write_probe(run, rec, write)
    spec = confine_spec(run, backend, python, shim=shim)
    try:
        ch = _dedupe_checks(probe_checks(run, sealed_dir=sealed_dir, bench_dirs=bench_dirs, python=python,
                                         wall="bwrap", tag=tag, pinned=IP.pinned(), child_numpy=child_numpy,
                                         created=created))
        ch.pop("_tag")
        cleanup = ch.pop("_cleanup")
        if spec.network == "host":            # the agent needs its model API: network confinement is not claimed
            ch["network_url"] = None
        pr = C.probe(spec, ch, network=spec.network == "host", env=agent_env(run, python, shim))
    finally:
        remove_canaries(run, tag, list(cleanup) + created)
    ok = pr.get("ok") is True
    rec.update(ok=ok, capability="bwrap_probed" if ok else "unconfined", sandbox_probe=pr, wall=spec.to_json(),
               network_confined=spec.network == "none")
    return _write_probe(run, rec, write)


def _write_probe(run: T.RunDir, rec: dict, write: bool) -> dict:
    if write:
        _write_record(run.result / "probe.json", rec)
    return rec


def confine_spec(run: T.RunDir, backend: str, python: str, shim: Optional[dict] = None) -> C.ConfineSpec:
    """The bwrap wall of a non-Codex agent: interpreter prefix and the agent CLI read-only, work/ read-write, host
    network (the agent reaches its model API); PATH starts with the interpreter shims in work/tools/bin."""
    info = interpreter_record(python)
    ro = [x for x in {info.get("prefix"), info.get("base_prefix"), info.get("exec_prefix")} if x]
    real_dir = str(Path(os.path.realpath(python)).parent)
    if not any(real_dir == r or real_dir.startswith(r.rstrip("/") + "/") for r in ro):
        ro.append(real_dir)
    exe = {"opencode": "opencode", "claude": "claude", "codex": "codex"}.get(backend, backend)
    ro += C.install_roots(exe)
    return C.ConfineSpec(workdir=run.work, ro_roots=sorted(set(ro)), network="host",
                         env=agent_env(run, python, shim),
                         codex_home=str(wall_codex_home(run)) if backend == "codex" else None)


def wall_codex_home(run: T.RunDir) -> Path:
    """CONF-5: the harness-only Codex home bound into the Linux wall ($AI4R_S9_CODEX_HOME), or EnvironmentBlocked.
    It must be an existing directory outside the run, the repository, the sealed store and the literature pack (the
    agent's commands cannot read it: the inner Codex profile does not list it)."""
    ch = C.codex_home_for_wall()
    if ch is None:
        raise EnvironmentBlocked(f"Codex inside the Linux bwrap wall needs ${C.CODEX_HOME_ENV}: a harness-only Codex "
                                 "home (auth.json; Codex writes its rollouts there) outside the run and the "
                                 "repository; the wall mounts no host CODEX_HOME, so without it Codex has no "
                                 "authentication and its rollout cannot be audited")
    if not ch.is_dir():
        raise EnvironmentBlocked(f"${C.CODEX_HOME_ENV} {ch} is not a directory")
    q = ch.resolve()
    for other, what in ((run.path, "the run directory"), (T.REPO_DIR, "the repository"),
                        (T.sealed_root(), "the sealed store"), (Path(read_task.DEFAULT_PACK), "the literature pack")):
        if other is not None and (T.inside(q, other) or T.inside(other, q)):
            raise EnvironmentBlocked(f"${C.CODEX_HOME_ENV} {ch} overlaps {what}")
    if q == Path.home().resolve():
        raise EnvironmentBlocked(f"${C.CODEX_HOME_ENV} {ch} is the home directory")
    return q


# ================================================================================================= qualification
def linux_qualified(report=None, host: Optional[str] = None) -> tuple:
    """(ok, why): a qualify_linux report (dict or path; default $AI4R_S9_LINUX_QUALIFY) that says PASS for this
    host (or for `host`)."""
    from . import qualify_linux as Q
    if report is None:
        report = os.environ.get("AI4R_S9_LINUX_QUALIFY")
    if report is None:
        return False, "no qualify_linux report (set AI4R_S9_LINUX_QUALIFY or pass qualify_report)"
    doc = report if isinstance(report, Mapping) else json.loads(Path(report).read_text(encoding="utf-8"))
    return Q.host_passes(doc, host)


# ================================================================================================= sessions
def _label(stage: str, round_k: Optional[int]) -> str:
    if stage == "repair":
        return f"repair_r{round_k}"
    return stage if not round_k else f"{stage}_r{round_k}"


def preconditions(run: T.RunDir, stage: str, round_k: Optional[int]) -> list:
    """Blockers of a stage ([] = it may run)."""
    w, b = run.work, []
    if stage not in STAGES:
        raise ValueError(f"unknown stage {stage!r}; stages {STAGES}")
    if not (w / "paper" / "full.md").is_file():
        b.append({"id": "paper", "kind": "other", "message": "work/paper/full.md is missing"})
    if stage == "card":
        if round_k not in (None, 0) and not 1 <= round_k <= MAX_CARD_REPAIRS:
            b.append({"id": "card_round", "kind": "other", "message": f"card repair round {round_k} > "
                                                                       f"{MAX_CARD_REPAIRS}"})
        elif round_k:                    # a card repair round: the reviewer's rejection and its staged feedback
            b += CR.gate_problems(run, round_k)
        else:                            # the first card session: not again once the card was rejected or approved
            b += CR.first_session_problems(run)
        if not (w / "inputs" / "params.canonical.json").is_file():
            b.append({"id": "params", "kind": "other", "message": "inputs/params.canonical.json is missing"})
    elif stage == "fills":
        for f, k in (("inputs/needs.json", "other"), ("inputs/ledger_draft.json", "other"),
                     ("tools/validate_fills.py", "other")):
            if not (w / f).is_file():
                b.append({"id": Path(f).stem, "kind": k, "message": f"{f} is missing (stage_fills_inputs)"})
    elif stage in ("impl", "repair"):
        if not (w / "inputs" / "method_card.approved.json").is_file() or not (run.contract / "card_review.json").is_file():
            b.append({"id": "card_review", "kind": "card_review", "message": "the method card is not approved",
                      "command": f"python -m paperflow.repro approve --what card --reviewer R --run {run.run_id}"})
        if not (w / "inputs" / "ledger_A0.json").is_file():
            b.append({"id": "ledger_approval", "kind": "ledger_approval", "message": "ledger A0 is not approved",
                      "command": f"python -m paperflow.repro approve --what ledger --reviewer R --run {run.run_id}"})
        if not any((w / "inputs" / "jobs").glob("*.json")):
            b.append({"id": "jobs", "kind": "other", "message": "no original jobs staged (stage_jobs)"})
        if stage == "repair":
            if not round_k or not 1 <= round_k <= MAX_REPAIRS:
                b.append({"id": "repair_round", "kind": "other", "message": f"repair round {round_k} (1..{MAX_REPAIRS})"})
            elif not (w / "feedback" / f"r{round_k}.json").is_file():
                b.append({"id": "feedback", "kind": "other", "message": f"feedback/r{round_k}.json is missing"})
            if not (w / "tasks" / "impl.txt").is_file():
                b.append({"id": "impl_first", "kind": "other", "message": "the impl session has not run"})
    return b


def prompt_values(run: T.RunDir, stage: str, round_k: Optional[int], timeout_s: float) -> dict:
    """The placeholder values of the template P.template_for(stage, round_k) renders."""
    v = {"paper_id": run.paper_id, "time_budget": f"{int(round(timeout_s / 60.0))} minutes"}
    if stage == "card" and round_k:
        v.update(round=str(round_k), feedback_file=CR.feedback_rel(round_k), card_task_file=CR.CARD_TASK_FILE)
    elif stage == "fills":
        v["validator"] = T.FILLS_VALIDATOR_CMD
    elif stage == "impl":
        card_p = run.pristine / "inputs" / "method_card.approved.json"
        card = json.loads(card_p.read_text(encoding="utf-8"))
        comps = [f"{c['id']} ({c['kind']})" for c in card.get("components", []) if c.get("role") == "proposed"]
        v["components"] = ", ".join(comps) or "(none)"
        v["card_sha256"] = T.sha256_file(card_p)
    elif stage == "repair":
        v.update(round=str(round_k), feedback_file=f"feedback/r{round_k}.json", impl_task_file="tasks/impl.txt")
    return v


def _forbidden_numbers(sealed: Iterable) -> list:
    return [e["value"] for e in sealed if e.get("class") != "input" and T.value_digits(e["value"]) >= T.MIN_SEALED_DIGITS]


def zone_snapshot(run: T.RunDir, extra: Iterable = ()) -> dict:
    """Hashes of everything in the run directory outside work/ and logs/ (the agent may write neither), plus
    top-level entries of the run directory and any extra watched roots."""
    snap = {}
    for z in T.DENIED_ZONES:
        if z == "logs":
            continue
        for rel, h in T.tree_hashes(run.zone(z)).items():
            snap[f"{z}/{rel}"] = h
    for p in sorted(run.path.iterdir()):
        if p.name not in T.ZONES:
            snap[f"./{p.name}"] = "l:" + os.readlink(p) if p.is_symlink() else (T.sha256_file(p) if p.is_file() else "d")
    for i, r in enumerate(extra):
        for rel, h in T.tree_hashes(r).items():
            snap[f"watch{i}/{rel}"] = h
    return snap


def _diff(before: dict, after: dict, allowed_prefixes=()) -> list:
    out = []
    for k in sorted(before.keys() | after.keys()):
        if any(k.startswith(a) for a in allowed_prefixes):
            continue
        if k not in before:
            out.append({"path": k, "change": "created"})
        elif k not in after:
            out.append({"path": k, "change": "deleted"})
        elif before[k] != after[k]:
            out.append({"path": k, "change": "modified"})
    return out


def check_artifact(run: T.RunDir, stage: str, *, sealed: Iterable = (), policy: Optional[Mapping] = None,
                   validators: Optional[Mapping] = None, detail: bool = False) -> dict:
    """The deterministic check of the stage's single artifact (trusted, on pristine inputs).  detail (card only):
    the record also carries cardcheck's errors [{code, path, message}] as `errors` (unscrubbed: the messages can
    hold printed values, e.g. REPORTED_VALUE; runner/card_review.safe_findings makes them agent-safe)."""
    w = run.work
    validators = validators or {}
    # an artifact (or a directory above it) that is a symbolic link is never read through: it could point at a
    # harness-only file, which the approval would then stage into inputs/ (CONF-1)
    rel = {"card": "out/method_card.json", "fills": "out/fills.json"}.get(stage, f"methods/{run.paper_id}/method.yaml")
    target = w / rel
    if os.path.lexists(target) and (target.is_symlink() or T.linked_component(target, w) is not None
                                    or not target.is_file()):
        return {"ok": False, "path": rel, "present": True, "error": "a symbolic link or not a regular file"}
    if stage == "card":
        from ..kit import cardcheck as CC
        p = w / "out" / "method_card.json"
        if not p.is_file():
            return {"ok": False, "path": "out/method_card.json", "present": False}
        data = p.read_bytes()
        try:
            card = json.loads(data.decode("utf-8"))
        except ValueError as e:
            return {"ok": False, "path": "out/method_card.json", "present": True, "error": f"not JSON: {e}"}
        pb = (run.pristine / "inputs" / "params.canonical.json").read_bytes()
        cdir = run.pristine / "inputs" / "cases"       # K2 (S9 harden round 6): count formulas on the original cases
        cases = CC.load_cases(cdir) if cdir.is_dir() and not cdir.is_symlink() else None
        rep = CC.check_card(card, paper_dir=run.pristine / "paper", params=json.loads(pb), params_bytes=pb,
                            reported=[e["value"] for e in sealed if e.get("class") != "input"] or None,
                            policy=policy, cases=cases)
        out = {"ok": bool(rep["ok"]), "path": "out/method_card.json", "present": True, "sha256": T.sha256_bytes(data),
               "error_codes": sorted({e["code"] for e in rep["errors"]}), "n_errors": len(rep["errors"]),
               "n_warnings": len(rep["warnings"])}
        if detail:
            out["errors"] = [{"code": e["code"], "path": e["path"], "message": e["message"]} for e in rep["errors"]]
        return out
    if stage == "fills":
        p = w / "out" / "fills.json"
        if not p.is_file():
            return {"ok": False, "path": "out/fills.json", "present": False}
        data = p.read_bytes()
        try:
            fills = json.loads(data.decode("utf-8"))
        except ValueError as e:
            return {"ok": False, "path": "out/fills.json", "present": True, "error": f"not JSON: {e}"}
        errs = S.validate(fills, "fills")
        rec = {"ok": not errs, "path": "out/fills.json", "present": True, "sha256": T.sha256_bytes(data),
               "schema_errors": errs[:20]}
        fn = validators.get("fills")
        if fn is None and not errs:
            needs_p = run.pristine / "inputs" / "needs.json"
            needs = json.loads(needs_p.read_text(encoding="utf-8")) if needs_p.is_file() else None
            bundle = run.pristine / "inputs" / "bundle"
            try:                                   # WP3's validator on the pristine bundle, when present
                from ..inputs import validate_fills as VF
                r = VF.check_fills(fills, needs or [], VF.bundle_sources(bundle))
                name = "paperflow.repro.inputs.validate_fills"
            except ImportError:
                from . import fills_check as FC
                r = FC.check(fills, needs, bundle if bundle.is_dir() else None)
                name = "paperflow.repro.runner.fills_check"
            rec.update(ok=bool(r["ok"]), validator=name, error_codes=sorted({e["code"] for e in r["errors"]}),
                       accepted=r.get("accepted"))
        elif fn is not None and not errs:
            r = fn(fills, run)
            rec.update(ok=bool(r.get("ok")), validator=getattr(fn, "__name__", "custom"),
                       error_codes=sorted({e.get("code") for e in r.get("errors", [])}))
        return rec
    # impl / repair: the tree, its manifest against the approved card, and the static scan (S1-S4)
    from ..kit import dev_check as DC
    tree = run.methods
    man_p = tree / "method.yaml"
    if not man_p.is_file():
        return {"ok": False, "path": f"methods/{run.paper_id}/method.yaml", "present": False}
    findings = SS.scan_tree(tree)
    try:
        manifest = DC.load_manifest(man_p)
        merr = S.validate(manifest, "method_manifest")
    except Exception as e:                                         # noqa: BLE001 - any manifest failure is a finding
        manifest, merr = None, [f"{type(e).__name__}: {e}"]
    card_p = run.pristine / "inputs" / "method_card.approved.json"
    if manifest is not None and not merr and card_p.is_file():
        cb = card_p.read_bytes()
        findings += SS.check_manifest(manifest, json.loads(cb.decode("utf-8")), card_bytes=cb, root=tree)
    errs = SS.errors_of(findings)
    from .freeze import tree_digest
    digest, entries = tree_digest(tree, run.paper_id)
    return {"ok": not errs and not merr, "path": f"methods/{run.paper_id}/", "present": True,
            "tree_digest": digest, "files": len(entries), "manifest_errors": merr[:10],
            "error_codes": sorted({f.code for f in errs}), "n_errors": len(errs),
            "n_warnings": len(findings) - len(errs)}


def audit_session(backend_obj, session_ids: Iterable, run: T.RunDir, *, bench_dirs=None) -> dict:
    """paperflow.read.audit.audit_rollout over each Codex rollout of the session, plus S9's web checks: any
    web_search/web-tool call or offered web tool fails the audit (P3)."""
    sids = [s for s in dict.fromkeys(session_ids) if s]
    if not sids:
        return {"ok": None, "reason": "no session id", "sessions": 0}
    markers = T.benchmark_markers(bench_dirs)
    paths, names = split_forbidden(forbidden_strings(bench_dirs))
    rows = []
    for n, sid in enumerate(sids):
        rf = backend_obj.rollout_file(sid) if hasattr(backend_obj, "rollout_file") else None
        if not rf:
            rows.append({"session_id": sid, "ok": None, "error": "rollout file not found"})
            continue
        a = audit_rollout(rf, run.work, markers, names, paths)
        rows.append(summarize_audit(a, sid))
        (run.result / "audits").mkdir(parents=True, exist_ok=True)
        _write_record(run.result / "audits" / f"{sid}.json", a)
    ok = all(r.get("ok") is True for r in rows)
    return {"ok": ok, "sessions": len(rows), "rows": rows}


# PORT-6: a forbidden path counts only where it ends at a path boundary (followed by a separator, a quote, white space,
# punctuation or the end), so a sibling such as <repo>-runs/ (a sandbox root next to the repository) is not the
# repository; paperflow.read.audit counts plain substrings, so path-like strings are matched here instead
_PATH_CONTINUES = r"(?![\w.\-+~@])"


def split_forbidden(strings) -> tuple:
    """(path-like strings, plain names) of forbidden_strings()."""
    paths, names = [], []
    for s in strings:
        (paths if ("/" in str(s) or "\\" in str(s)) else names).append(str(s))
    return paths, names


def path_hits(raw: str, paths) -> dict:
    """{path: count} of the path-like forbidden strings in raw, each only at a path boundary (also in its
    JSON-escaped spelling when it holds backslashes)."""
    out = {}
    for p in paths:
        p = str(p).rstrip("/\\") or str(p)
        spellings = {p, p.replace("\\", "\\\\")} if "\\" in p else {p}
        n = sum(len(re.findall(re.escape(s) + _PATH_CONTINUES, raw)) for s in spellings)
        if n:
            out[p] = n
    return out


def audit_rollout(rollout, workdir, markers, names, paths) -> dict:
    """paperflow.read.audit.audit_rollout with the plain names, plus the boundary match of the path-like forbidden
    strings (merged into forbidden_string_hits; any hit fails the audit)."""
    a = read_audit.audit_rollout(rollout, workdir, markers, names)
    ph = path_hits(Path(rollout).read_text(encoding="utf-8", errors="replace"), paths)
    if ph:
        a["forbidden_string_hits"] = dict(a.get("forbidden_string_hits") or {}, **ph)
        a["ok"] = False
    return a


def _write_record(p: Path, doc) -> None:
    """A JSON record as bytes (LF on every platform)."""
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes((json.dumps(doc, indent=1, default=str) + "\n").encode("utf-8"))


def summarize_audit(a: dict, sid: Optional[str] = None) -> dict:
    web_calls = [c for c in a.get("calls", []) if "web_search" in str(c.get("name")) or "web__" in str(c.get("name"))
                 or any("web" in str(n) for n in c.get("nested") or [])]
    web_offered = [t for t in a.get("tools_offered", []) if "web" in t.lower() or "image_gen" in t.lower()]
    s = {k: a.get(k) for k in ("ok", "n_tool_calls", "tool_call_names", "outside_paths", "outside_workdirs",
                               "sandbox_denials", "risky_tool_uses", "risky_tools_offered", "benchmark_marker_hits",
                               "forbidden_string_hits", "rollout")}
    # tails of relative paths built by '+' concatenation (first operand a relative literal inside the sandbox, the
    # tail absent from the host; paperflow.read.audit): visible with that first operand, never failing
    s["concat_fragments"] = list(a.get("concat_fragments") or [])
    # view_image (S11 T3, as paperflow/plot/extract.audit_session): a blind pack's figures are inputs; a view_image
    # call is accepted when every path it names is inside the sandbox.  The flag stays in risky_tool_uses (the record
    # is never thinned); only risky_tool_uses_not_allowed and view_image_outside decide the row.
    views = [c for c in a.get("calls", []) if c.get("name") == "view_image" or "view_image" in (c.get("nested") or [])]
    bad_views = [str(c.get("command", ""))[:300] for c in views
                 if any(isinstance(q, Mapping) and q.get("class") == "outside" for q in c.get("paths") or [])]
    not_allowed = [r for r in a.get("risky_tool_uses") or [] if r.get("tool") != "view_image"]
    base_ok = not (a.get("outside_paths") or a.get("outside_workdirs") or a.get("benchmark_marker_hits")
                   or a.get("forbidden_string_hits") or not_allowed or bad_views)
    s.update(view_image_calls=len(views), view_image_outside=bad_views, risky_tool_uses_not_allowed=not_allowed)
    s.update(session_id=sid, web_events=len(web_calls), web_tools_offered=web_offered,
             ok=base_ok and not web_calls and not web_offered)
    return s


def session_ok(rec: Mapping):
    """SessionRecord.ok: completed, a passing artifact, no tampered input, no write outside work/ and an audit that
    did not fail (run_session; reaudit recomputes it the same way)."""
    tampered = any((rec.get("inputs_tampered") or {}).values())
    return (rec.get("exec_status") == "COMPLETED" and (rec.get("artifact") or {}).get("ok") and not tampered
            and not rec.get("scope_violations") and (rec.get("audit") or {}).get("ok") is not False)


def forbidden_strings(bench_dirs=None) -> list:
    """Strings no rollout may contain: the repository, the benchmark directory, the literature pack, ~/Zotero and the
    distinctive names of the benchmark directories and files (paths of the run's own zones appear in the session's
    permission profile and are judged through outside_paths instead)."""
    out = [str(read_task.BENCHMARK_DIR), str(T.REPO_DIR), str(read_task.DEFAULT_PACK), str(Path.home() / "Zotero")]
    for lab, f in _benchmark_files(bench_dirs):
        for name in {lab.split("/")[0], f.stem}:
            if T._distinctive(name) and name not in out:
                out.append(name)
    return out


def should_relaunch(status: str, artifact_ok: bool, timeout_s: float, used_s: float, *,
                    min_s: float = RELAUNCH_MIN_S, min_fraction: float = RELAUNCH_MIN_FRACTION) -> bool:
    """One relaunch for a session that ended by itself (ok or crashed) without a passing artifact, with enough
    of its budget left; never after a timeout, a quota stop, an interruption or an unavailable backend."""
    if artifact_ok or status not in ("ok", "error"):
        return False
    return timeout_s - used_s >= max(min_s, min_fraction * timeout_s)


def _attempt_summary(ar, label: str) -> dict:
    d = ar.to_dict()
    return {"label": label, "status": d["status"], "exit_code": d["exit_code"], "wall_s": d["wall_s"],
            "usage": d["usage"], "session_id": d["session_id"], "error": d["error"], "events": d["events"],
            "logs": d["logs"], "attempts": d.get("attempts") or [], "argv_head": (d.get("argv") or [])[:3]}


def _sum_usage(rows: list) -> dict:
    out = {}
    for u in rows:
        for k, v in (u or {}).items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out[k] = out.get(k, 0) + v
    return out


def make_backend(run: T.RunDir, backend: str, *, registry=None, python: str, sealed_dir=None, bench_dirs=None,
                 probe_first: bool = True, allow_unconfined: bool = False, platform: Optional[str] = None,
                 qualify_report=None) -> tuple:
    """(backend object, task.extra, capability record, probe record or None).  Raises EnvironmentBlocked when the
    backend cannot run confined and allow_unconfined is not given."""
    from providers.adapters import get_backend
    plat = platform or sys.platform
    if backend == "mock":
        return get_backend("mock"), {"transient_retries": 0}, _capability_record("unconfined", reason="mock"), None
    shim = T.stage_python_shim(run, python)
    if backend == "codex":
        if plat.startswith("linux"):
            ok, why = linux_qualified(qualify_report)
            if not ok:
                raise EnvironmentBlocked(f"Codex sessions on Linux need a PASS from qualify_linux: {why}")
        be = get_backend("codex", registry)
        extra = codex_extra(run, python=python, sealed_dir=sealed_dir, shim=shim)
        if plat.startswith("linux"):
            be = C.ConfinedBackend(be, confine_spec(run, "codex", python, shim=shim))
        if not probe_first:
            if not allow_unconfined:
                raise EnvironmentBlocked("a Codex session without the sandbox probe is unconfined; pass "
                                         "allow_unconfined=True to run it anyway")
            return be, extra, _capability_record("unconfined", reason="probe skipped"), None
        pr = probe(run, "codex", registry=registry, python=python, sealed_dir=sealed_dir, bench_dirs=bench_dirs,
                   platform=plat)
        cap = _capability_record(pr["capability"], probe_ok=pr["ok"], argv_flags=pr.get("argv_flags"))
        return be, extra, cap, pr
    inner = get_backend(backend, registry)
    extra = {"transient_retries": TRANSIENT_RETRIES, "env": agent_env(run, python, shim)}
    pr = probe(run, backend, registry=registry, python=python, sealed_dir=sealed_dir, bench_dirs=bench_dirs,
               platform=plat) if probe_first else None
    if pr and pr.get("ok"):
        be = C.ConfinedBackend(inner, confine_spec(run, backend, python, shim=shim))
        return be, extra, _capability_record("bwrap_probed", probe_ok=True, network_confined=pr.get("network_confined")), pr
    if not allow_unconfined:
        raise EnvironmentBlocked(f"backend {backend!r} cannot run inside a probed bwrap wall here "
                                 f"({(pr or {}).get('reason') or 'probe failed'}); unconfined sessions need "
                                 "allow_unconfined=True (open-data papers only; sealed leaves report-only)")
    return inner, extra, _capability_record("unconfined", reason=(pr or {}).get("reason") or "probe failed"), pr


def run_session(run, stage: str, *, backend: str = "codex", model: str = "auto", effort: Optional[str] = "low",
                timeout_s: Optional[float] = None, round_k: Optional[int] = None, provider: str = "openai",
                mock_script: Optional[list] = None, mock_relaunch_script: Optional[list] = None, registry=None,
                resolved: Optional[dict] = None, probe_first: bool = True, relaunch: bool = True,
                allow_unconfined: bool = False, sealed: Iterable = (), policy: Optional[Mapping] = None,
                bench_dirs=None, python: Optional[str] = None, sealed_dir=None, platform: Optional[str] = None,
                qualify_report=None, validators: Optional[Mapping] = None, relaunch_min_s: float = RELAUNCH_MIN_S,
                watch: Iterable = ()) -> dict:
    """One agent session of `stage` (see the module docstring); returns the SessionRecord."""
    from providers.adapters import AgentTask
    run = T.as_run(run)
    label = _label(stage, round_k)
    blockers = preconditions(run, stage, round_k)
    if blockers:
        raise StageBlocked(f"stage {label} is blocked: " + "; ".join(b["message"] for b in blockers), blockers)
    sealed = list(sealed)
    timeout = float(timeout_s or BUDGET_S[stage])
    python = python or agent_python()
    rec = {"session": SESSION_VERSION, "run_id": run.run_id, "paper_id": run.paper_id, "stage": stage,
           "round": round_k, "label": label, "backend": backend, "provider": provider, "effort": effort,
           "model_requested": model, "network": False, "budget_s": timeout, "started_utc": T.now_utc()}
    rec.update(interpreter_fields(python))
    rec["restored_before"] = T.refresh_staged(run)
    rec["kit"] = T.kit_intact(run)
    if rec["kit"]["work"] or rec["kit"]["pristine"]:
        raise T.IntegrityError(f"the staged kit differs from its SHA256SUMS: {rec['kit']}")
    rec["gates"] = T.require_gates(run, sealed=sealed, bench_dirs=bench_dirs)
    if stage == "card" and round_k:      # the notes gate again on the staged feedback (a value sealed since, too)
        bad = CR.staged_notes_problems(run, round_k, sealed)
        if bad:
            raise T.IntegrityError(f"sandbox gate failed: notes gate on work/{CR.feedback_rel(round_k)}: "
                                   + "; ".join(bad[:5]))
    template = P.template_for(stage, round_k)
    text = P.render(template, prompt_values(run, stage, round_k, timeout), forbidden_numbers=_forbidden_numbers(sealed))
    rec["task_file"] = T.stage_task_text(run, label, text)
    rec["prompt_sha256"] = T.sha256_bytes(text.encode("utf-8"))
    rec["prompt_template"] = template
    rec["prompt_template_sha256"] = P.sha256(template)
    if stage == "card" and round_k:
        rec["card_repair"] = {"round": round_k, "feedback": CR.feedback_rel(round_k),
                              "feedback_sha256": T.sha256_file(run.work / CR.feedback_rel(round_k)),
                              "rejected_sha256": CR.rejected_sha256(run, round_k)}
    rec["prompts_frozen"] = P.check_frozen() is not None
    if backend == "codex" and registry is None:
        from providers.registry import load_registry
        registry = load_registry()
    # backend, capability and the sandbox probe first: no model call is made for a session that cannot run
    try:
        be, extra, cap, pr = make_backend(run, backend, registry=registry, python=python, sealed_dir=sealed_dir,
                                          bench_dirs=bench_dirs, probe_first=probe_first,
                                          allow_unconfined=allow_unconfined, platform=platform,
                                          qualify_report=qualify_report)
    except EnvironmentBlocked as e:
        rec.update(status="environment_blocked", exec_status="ENV_ERROR", error=str(e), capability="none",
                   finished_utc=T.now_utc(), ok=False)
        return _write_session(run, rec)
    rec["capability"], rec["capability_record"] = cap["capability"], cap
    rec["probe"] = None if pr is None else {k: pr.get(k) for k in ("ok", "capability", "argv_flags", "codex_version")}
    if pr is not None and pr.get("sandbox_probe"):
        rec["probe"]["failed"] = pr["sandbox_probe"].get("failed")
    if backend == "codex" and probe_first and not (pr or {}).get("ok"):
        rec.update(status="probe_failed", exec_status="ENV_ERROR", finished_utc=T.now_utc(), ok=False,
                   error=f"sandbox probe failed: {((pr or {}).get('sandbox_probe') or {}).get('failed')}")
        return _write_session(run, rec)
    # model (Codex 'auto': providers.probe.pick_codex_model over the registry's candidates, effort low)
    if resolved is not None:
        res_model = dict(resolved, resolved_for="batch")
    elif backend == "codex":
        res_model = read_run.resolve_model(backend, model, effort, provider, registry)
    else:
        res_model = {"model": model, "pick": None}
    rec["model"], rec["model_pick"] = res_model["model"], res_model.get("pick")
    rec["python_shim"] = T.stage_python_shim(run, python) if backend != "mock" else None
    if mock_script is not None:
        extra["script"] = mock_script
    if rec.get("card_repair") is not None:   # the round counts from here on, even if the session never ends
        rec["card_repair"]["start_mark"] = CR.mark_started(run, round_k, label=label, started_utc=rec["started_utc"],
                                                           feedback_sha256=rec["card_repair"]["feedback_sha256"])
    before = zone_snapshot(run, watch)
    task = AgentTask(prompt=text, workdir=run.work, log_dir=run.logs, model=str(rec["model"]), provider=provider,
                     reasoning_effort=effort, timeout_s=timeout, network=False, label=label, extra=extra)
    if backend == "codex":
        rec["argv_flags"] = argv_flags(be.command(task)[0])
        rec["codex_config"] = dict(extra.get("config") or {})
    ar = be.run(task)
    attempts = [_attempt_summary(ar, label)]
    used = float(ar.wall_s or 0.0)
    art = check_artifact(run, stage, sealed=sealed, policy=policy, validators=validators)
    rec["relaunches"] = 0
    if relaunch and should_relaunch(ar.status, art["ok"], timeout, used, min_s=relaunch_min_s):
        x2 = dict(extra)
        if mock_relaunch_script is not None:
            x2["script"] = mock_relaunch_script
        t2 = dataclasses.replace(task, label=f"{label}.relaunch1", timeout_s=timeout - used, extra=x2)
        ar = be.run(t2)
        attempts.append(_attempt_summary(ar, t2.label))
        used += float(ar.wall_s or 0.0)
        art = check_artifact(run, stage, sealed=sealed, policy=policy, validators=validators)
        rec["relaunches"] = 1
    rec["attempts"] = attempts
    rec["status"] = ar.status
    rec["exec_status"] = EXEC_OF.get(ar.status, "CRASH")
    rec["wall_s"] = round(used, 3)
    rec["usage"] = _sum_usage([a["usage"] for a in attempts])
    rec["artifact"] = art
    rec["inputs_tampered"] = T.staged_changes(run)
    rec["scope_violations"] = _diff(before, zone_snapshot(run, watch))
    if rec.get("card_repair") is not None:         # whether the agent revised the rejected card at all
        rec["card_repair"]["card_changed"] = art.get("sha256") != rec["card_repair"]["rejected_sha256"]
    rec["kit_after"] = T.kit_intact(run)
    if backend == "codex":
        rec["audit"] = audit_session(be, [a["session_id"] for a in attempts]
                                     + [x.get("session_id") for a in attempts for x in a["attempts"]],
                                     run, bench_dirs=bench_dirs)
    else:
        rec["audit"] = {"ok": None, "reason": f"{backend} backend: no rollout to audit"}
    rec["ok"] = session_ok(rec)
    rec["finished_utc"] = T.now_utc()
    if rec.get("card_repair") is not None:   # close the start mark (after the zone diff: result/ is watched)
        CR.mark_started(run, round_k, label=label, started_utc=rec["started_utc"],
                        feedback_sha256=rec["card_repair"]["feedback_sha256"], exec_status=rec["exec_status"],
                        finished_utc=rec["finished_utc"])
    return _write_session(run, rec)


def _write_session(run: T.RunDir, rec: dict) -> dict:
    _write_record(run.result / "sessions" / f"{rec['label']}.json", rec)
    return rec


def session_records(run) -> list:
    run = T.as_run(run)
    d = run.result / "sessions"
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(d.glob("*.json"))] if d.is_dir() else []


def status_fields(rec: dict) -> dict:
    """The ai4r-repro-status/1 fields of a session record (stage, state, blockers, artifacts, usage) for the CLI's
    status.json (WP10 adds schema, run_id, updated)."""
    stage = rec.get("stage", "probe")
    if rec.get("exec_status") == "ENV_ERROR" and rec.get("status") in ("probe_failed", "environment_blocked"):
        state = "blocked"
        blockers = [{"id": "sandbox", "kind": "environment", "message": str(rec.get("error") or rec["status"])[:600]}]
    else:
        state = "passed" if rec.get("ok") else "failed"
        blockers = []
        if stage == "card" and rec.get("ok"):
            state = "blocked"
            blockers = [{"id": "card_review", "kind": "card_review", "message": "the method card awaits review",
                         "command": f"python -m paperflow.repro approve --what card --reviewer R --run {rec['run_id']}"}]
    art = rec.get("artifact") or {}
    artifacts = {}
    if art.get("present"):
        artifacts[stage] = {"path": "work/" + art["path"], "sha256": art.get("sha256")}
    usage = dict(rec.get("usage") or {})
    usage["wall_s"] = rec.get("wall_s", 0.0)
    return {"stage": stage, "state": state, "blockers": blockers, "artifacts": artifacts, "usage": usage}
