"""doctor: check that this machine can run the chain (Octave, MATPOWER, Python deps, dirs)."""
from __future__ import annotations

import importlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import envinfo, textio
from .config import REPO_DIR, Case, check_legacy_files
from .legacy import octave_str

REQUIRED_PY = ["numpy", "scipy", "yaml"]
OPTIONAL_PY = ["pandas", "openpyxl", "matplotlib", "pytest", "pandapower"]


class Checks:
    def __init__(self):
        self.rows = []

    def add(self, name, ok, detail="", required=True):
        status = "OK" if ok else ("FAIL" if required else "WARN")
        self.rows.append({"check": name, "status": status, "required": required, "detail": str(detail)})
        return ok

    @property
    def failed(self):
        return [r for r in self.rows if r["status"] == "FAIL"]


def _writable(d: Path) -> tuple[bool, str]:
    try:
        d.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=d, prefix=".ies134_doctor_"):
            pass
        free = shutil.disk_usage(d).free / 2**30
        return True, f"{d} (free {free:.1f} GiB)"
    except OSError as e:
        return False, f"{d}: {e}"


def run_checks(case: Case | None, case_error: str | None = None, quick: bool = False,
               out_root: Path | None = None) -> Checks:
    C = Checks()
    v = sys.version_info
    C.add("python >= 3.9", v >= (3, 9), f"{sys.version.split()[0]} at {sys.executable}"
          + ("" if v[:2] == (3, 11) else " (3.11 is the tested version)"))
    for m in REQUIRED_PY + OPTIONAL_PY:
        try:
            mod = importlib.import_module(m)
            C.add(f"python: {m}", True, getattr(mod, "__version__", "?"), required=m in REQUIRED_PY)
        except Exception as e:  # noqa: BLE001
            C.add(f"python: {m}", False, repr(e), required=m in REQUIRED_PY)
    if case is None:
        C.add("case file", False, case_error or "not loaded")
        return C
    C.add("case file", True, f"{case.path} ({case.case_id})")

    mp_root, src = envinfo.matpower_root(case.matpower_root)
    mp_ok = bool(mp_root) and (mp_root / "lib" / "runpf.m").exists()
    C.add("MATPOWER sources", mp_ok, f"{mp_root} [{src}]")

    exe = envinfo.find_octave(case.octave_exe)
    ver = envinfo.octave_version(case.octave_exe) if exe else None
    C.add("octave executable", bool(exe), f"{exe or case.octave_exe + ' not on PATH'}; {ver or ''}")
    if exe and ver and "10." not in ver:
        C.add("octave version", False, f"{ver}; runs so far used 10.3.0", required=False)

    if exe and mp_ok and not quick:
        # runner path + data/ (case9 lives there; the legacy run itself builds its own case struct)
        addp = ", ".join(octave_str(p) for p in envinfo.matpower_addpath(mp_root) + [mp_root / "data"])
        code = ("printf('IES134_MFILES which=%d\\n', exist('which')); "
                f"addpath({addp}); set(0,'DefaultFigureVisible','off'); v = mpver('all'); "
                "mpopt = mpoption('verbose', 0, 'out.all', 0); r = runpf(loadcase('case9'), mpopt); "
                "printf('IES134_DOCTOR matpower=%s success=%d\\n', v.Version, r.success);")
        added = envinfo.octave_env(case.octave_exe)
        t0 = time.monotonic()
        try:
            env = dict(os.environ, TMPDIR=tempfile.gettempdir(), **added)
            p = subprocess.run([exe, *case.octave_args, case.eval_flag, code], capture_output=True, text=True,
                               timeout=180, env=env, encoding="utf-8", errors="replace")
            mf = next((ln for ln in p.stdout.splitlines() if ln.startswith("IES134_MFILES")), "")
            C.add("octave finds its m-files", "which=2" in mf,
                  f"{mf}; OCTAVE_HOME {'set by ies134 to ' + added['OCTAVE_HOME'] if added else 'from environment'}")
            line = next((ln for ln in p.stdout.splitlines() if ln.startswith("IES134_DOCTOR")), "")
            C.add("octave runs MATPOWER runpf(case9)", "success=1" in line,
                  f"{line or p.stderr.strip()[-300:]} ({time.monotonic() - t0:.1f} s)")
        except subprocess.TimeoutExpired:
            C.add("octave runs MATPOWER runpf(case9)", False, "timeout 180 s")

    if case.demo_dir is None:
        C.add("legacy demo dir", False, "not found; tried " + "; ".join(case.demo_dir_tried)
              + " (set IES134_DEMO_DIR; other copies listed in the case file only with IES134_DEMO_FALLBACKS=1;"
              " the Demo files are not part of the public release)")
    else:
        chk = check_legacy_files(case)
        n = len(case.legacy_sha256)
        C.add("legacy demo dir", True, f"{case.demo_dir} ({case.demo_dir_source})")
        C.add(f"legacy files sha256 ({n} registered)", chk["all_match"],
              "all match" if chk["all_match"] else f"mismatch {chk['mismatch']} missing {chk['missing']} "
              "(a run would be DERIVED)")
        if chk["unregistered_files"]:
            C.add("unregistered files in demo dir", False, chk["unregistered_files"], required=False)
    C.add("octave runner", bool(case.runner), str(case.runner))

    for mod, sub in (("ies134eval", "evaluator"), ("ies134post", "postprocess")):
        try:
            importlib.import_module(mod)
            C.add(f"package {mod}", True, "importable", required=False)
        except ImportError:
            p = REPO_DIR / sub
            C.add(f"package {mod}", p.is_dir(), f"found at {p}" if p.is_dir() else "absent (report falls back to CSV)",
                  required=False)

    ok, d = _writable(Path(out_root) if out_root else Path.cwd())
    C.add("output dir writable", ok, d)
    ok, d = _writable(Path(tempfile.gettempdir()))
    C.add("TMPDIR writable", ok, d)
    try:
        import importlib.metadata as md
        inst = (md.distribution("scipy").read_text("INSTALLER") or "?").strip()
        C.add("scipy build", inst != "pip", f"installed by {inst}" + (
            " (PyPI wheel with bundled scipy-openblas, e.g. pulled in by pandapipes/pandapower pins); "
            "evaluate/report pin BLAS to 1 thread" if inst == "pip" else ""), required=False)
    except Exception:  # noqa: BLE001
        pass
    fp = envinfo.env_fingerprint()
    C.add("env matches a lock (env/locks)", bool(fp.get("matches_lock")),
          f"profile {fp['matches_lock']}; env_hash {fp['sha256'][:12]}" if fp.get("matches_lock") else
          f"env_hash {fp.get('sha256', '?')[:12]} ({fp.get('n_conda')} conda, {fp.get('n_pypi')} pypi) matches none of "
          f"{ {p: h[:12] for p, h in fp.get('lock_sha256', {}).items()} }; see `env/setup_env.sh verify`",
          required=False)
    thr = {k: os.environ[k] for k in envinfo.THREAD_VARS if os.environ.get(k)}
    C.add("BLAS thread env", True, thr or "inherit (library default, as in R1)", required=False)
    return C


def doctor(case: Case | None, case_error: str | None = None, quick: bool = False, json_out=None,
           out_root=None) -> int:
    C = run_checks(case, case_error, quick, out_root)
    w = max(len(r["check"]) for r in C.rows)
    for r in C.rows:
        print(f"[{r['status']:4s}] {r['check']:<{w}}  {r['detail']}")
    print(f"doctor: {'OK' if not C.failed else 'FAILED (' + str(len(C.failed)) + ' required checks)'}")
    if json_out:
        textio.write_json(json_out, {"checks": C.rows, "environment": envinfo.capture(
            case.octave_exe if case else None), "ok": not C.failed})
    return 0 if not C.failed else 1
