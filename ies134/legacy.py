"""run-legacy: run the unmodified legacy Demo MAIN.m in Octave through run_legacy_demo.m.

Each run gets its own scratch copy of the legacy files, its own TMPDIR and a hard
timeout (the whole Octave process group is killed).  run.json records the case, the
environment, sha256 of every legacy file (source and scratch copy) and of the runner,
the exact command, exit status and timing.
"""
from __future__ import annotations

import datetime as dt
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

from . import __version__, envinfo, keynumbers, textio
from .config import Case, check_legacy_files, sha256_file

MAIN_DEFAULT_ABC = 1  # MAIN.m line 5: `abc=1;`
RUNNER_TEXT_CHANGES = ["line 3 `clear all` commented out (state is reset by the fresh Octave process)",
                       "source cut at '%% plot and bar' (Octave lacks yyaxis; figures are redrawn by `report`)"]


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def octave_str(s) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def write_json(path: Path, obj) -> None:
    """run.json: UTF-8, LF, written atomically (same bytes on Linux and Windows)."""
    textio.write_json(path, obj, atomic=True, default=str)


def kill_tree(proc: subprocess.Popen):
    """Terminate the Octave process and its children; returns the exit code (or None)."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        try:
            return proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            return None
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
            return proc.wait(timeout=10)
        except (subprocess.TimeoutExpired, ProcessLookupError):
            continue
    return None


def run_legacy(case: Case, out: Path, abc: int | None = None, timeout: float | None = None,
               threads: int | None = None, force: bool = False, allow_derived: bool = False) -> int:
    out = Path(out).resolve()
    if (out / "run.json").exists() and not force:
        print(f"refusing to overwrite {out}/run.json (use --force)")
        return 2
    abc = case.abc if abc is None else int(abc)
    timeout = case.timeout_s if timeout is None else float(timeout)
    threads = case.threads if threads is None else threads
    if case.demo_dir is None:
        print("legacy demo dir not found; tried:\n  " + "\n  ".join(case.demo_dir_tried)
              + "\n(set IES134_DEMO_DIR; the case file's other copies need IES134_DEMO_FALLBACKS=1 or --demo-fallbacks)")
        return 2
    if case.runner is None:
        print("Octave runner not found (legacy.runner in the case file)")
        return 2

    src = check_legacy_files(case)
    label = "LEGACY" if src["all_match"] else "DERIVED"
    if label == "DERIVED" and not allow_derived:
        print(f"legacy files differ from the case registry: mismatch={src['mismatch']} missing={src['missing']}\n"
              "this would be a DERIVED case; rerun with --allow-derived to run it under that label")
        return 3

    out.mkdir(parents=True, exist_ok=True)
    scratch = out / "scratch_demo"
    if scratch.exists():
        shutil.rmtree(scratch)
    scratch.mkdir()
    for name in case.legacy_sha256:
        if (case.demo_dir / name).exists():
            shutil.copy2(case.demo_dir / name, scratch / name)
    scr = check_legacy_files(case, scratch)
    runner_dir = out / "runner"
    runner_dir.mkdir(exist_ok=True)
    runner = runner_dir / case.runner.name
    shutil.copy2(case.runner, runner)
    tmpdir = out / "tmp"
    tmpdir.mkdir(exist_ok=True)
    ws = out / "legacy_ws.mat"
    # --force: outputs of an earlier run in this directory would no longer match the new workspace
    for stale in [ws, out / "key_numbers.json", out / "reference_check.json", out / "summary.md",
                  *out.glob("legacy_fig*.png")]:
        if stale.exists():
            stale.unlink()
    for stale_dir in (out / "eval", out / "report"):
        shutil.rmtree(stale_dir, ignore_errors=True)

    mp_root, mp_src = envinfo.matpower_root(case.matpower_root)
    env = dict(os.environ, TMPDIR=str(tmpdir), **envinfo.octave_env(case.octave_exe))
    for v in env.pop("IES134_INJECTED_THREAD_VARS", "").split(","):
        env.pop(v, None)  # 1-thread default of evaluate/report is not passed to Octave
    if mp_root:
        env["MATPOWER_ROOT"] = str(mp_root)
    if threads:
        for v in envinfo.THREAD_VARS:
            env[v] = str(threads)
    abc_arg = "[]" if abc == MAIN_DEFAULT_ABC else str(abc)  # [] = R1 code path, MAIN.m text untouched
    code = (f"addpath({octave_str(runner_dir)}); "
            f"run_legacy_demo({octave_str(scratch)}, {octave_str(ws)}, {abc_arg});")
    exe = envinfo.find_octave(case.octave_exe) or case.octave_exe
    cmd = [exe, *case.octave_args, case.eval_flag, code]
    text_changes = list(RUNNER_TEXT_CHANGES)
    if abc != MAIN_DEFAULT_ABC:
        text_changes.append(f"line 5 `abc=1;` replaced by `abc={abc};` (dataset row selector of the legacy code)")

    rec = {
        "tool": {"name": "ies134", "version": __version__, "command": "run-legacy"},
        "case": {"case_id": case.case_id if abc == case.abc else f"{case.case_id.rsplit('abc', 1)[0]}abc{abc}",
                 "label": label, "abc": abc, "case_file": str(case.path), "case_file_sha256": case.sha256,
                 "case_data": case.data},
        "evidence_class": "[R] same-implementation run of the legacy Demo (not independent truth)"
        if label == "LEGACY" else "[R] DERIVED case (legacy files differ from the registry)",
        "legacy_files": {"source": src, "scratch_copy": scr,
                         "runner": {"source": str(case.runner), "sha256": sha256_file(runner)},
                         "main_text_changes_by_runner": text_changes},
        "environment": envinfo.capture(case.octave_exe) | {
            "matpower_root": str(mp_root) if mp_root else None, "matpower_root_source": mp_src,
            "TMPDIR": str(tmpdir), "threads_set_by_cli": threads,
            "threads_env_octave": {v: env.get(v) for v in envinfo.THREAD_VARS}},
        "command": {"argv": cmd, "cwd": str(out), "timeout_s": timeout},
        "outputs": {"workspace": ws.name, "stdout": "octave.log", "stderr": "octave.err.log",
                    "key_numbers": "key_numbers.json"},
        "started": now(),
    }
    write_json(out / "run.json", rec | {"status": "running"})

    t0 = time.monotonic()
    status, rc = "ok", None
    with open(out / "octave.log", "wb") as fo, open(out / "octave.err.log", "wb") as fe:
        if os.name == "nt":  # untested: Windows has no process groups/killpg; taskkill /T kills the tree
            proc = subprocess.Popen(cmd, cwd=out, env=env, stdout=fo, stderr=fe,
                                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        else:
            proc = subprocess.Popen(cmd, cwd=out, env=env, stdout=fo, stderr=fe, start_new_session=True)
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            status = "timeout"
            rc = kill_tree(proc)
    wall = time.monotonic() - t0
    if status == "ok" and (rc != 0 or not ws.exists()):
        status = "failed"
    rec.update({"finished": now(), "status": status, "exit_code": rc,
                "timing": {"process_wall_s": round(wall, 3)}})

    if ws.exists():
        rec["outputs"]["workspace_sha256"] = sha256_file(ws)
        try:
            kn = keynumbers.extract(ws)
            write_json(out / "key_numbers.json", kn)
            rec["timing"]["legacy_wall_s"] = kn.get("legacy_wall_s")
            rec["key_numbers"] = kn["scalars"] | kn["derived"]
            if case.reference_json and case.reference_json.exists():
                ref = keynumbers.load(case.reference_json)
                if int(ref.get("abc", -1)) == abc:
                    cmpres = keynumbers.compare(kn, ref, case.rtol)
                    write_json(out / "reference_check.json", cmpres)
                    rec["reference_check"] = {k: v for k, v in cmpres.items() if k != "rows"} | {
                        "reference": str(case.reference_json), "file": "reference_check.json"}
        except Exception as e:  # noqa: BLE001
            rec["key_numbers_error"] = repr(e)
            if status == "ok":
                status = rec["status"] = "failed"
    figs = sorted(p.name for p in out.glob("legacy_fig*.png"))
    if figs:
        rec["outputs"]["octave_figures"] = figs
    leftovers = [str(p.relative_to(tmpdir)) for p in tmpdir.rglob("*")]
    rec["tmpdir_leftovers"] = leftovers[:20]
    shutil.rmtree(tmpdir, ignore_errors=True)
    rec["steps"] = {"run-legacy": {"status": status, "finished": rec["finished"]}}
    write_json(out / "run.json", rec)

    rc_txt = f"exit={rc}"
    ref_txt = ""
    if "reference_check" in rec:
        r = rec["reference_check"]
        ref_txt = f"; vs reference: {'PASS' if r['pass'] else 'FAIL'} (max|diff| {r['max_abs_diff']:.3g}, " \
                  f"{r['n_bitwise_equal']}/{r['n_checked']} bitwise equal)"
    print(f"run-legacy {label} abc={abc}: {status} ({rc_txt}, {wall:.1f} s){ref_txt} -> {out}")
    return 0 if status == "ok" else (124 if status == "timeout" else 1)
