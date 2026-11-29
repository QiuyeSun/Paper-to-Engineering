"""Build class-specific IES134 baselines with Codex (meeting 2026-11-19, task 2).  Runs on the compute host.

    python studio/batch/baseline_build.py --root ~/ai4r-batch --spec ~/ai4r-batch/baselines/spec.json --phase scenarios
    python studio/batch/baseline_build.py --root ~/ai4r-batch --spec ~/ai4r-batch/baselines/spec.json --phase build \
        [--ids power_flow.distribution,...] [--workers 4]

scenarios  one Codex run builds kit/ies134/scenarios/ (docs/design/IES134_baseline_scenarios.md) and
           ies134kit.load_scenario(); on success they are copied into ROOT/kit/ies134/ (old ies134kit.py kept as
           ies134kit_pre_scenarios.py).
build      per baseline id: ROOT/baselines/<id>/ gets a copy of ROOT/kit, the scenario spec, and ref/<key>/{paper.md,
           code/} staged under ROOT/baselines/_staged/<key>/; Codex (prompts/baseline_build.md) writes out/; when
           out/baseline.py and out/validation.json exist, out/ is copied to ROOT/kit/ies134/baselines/<id>/.
State per run: ROOT/baselines/<id>/run.json (and _scenarios/run.json).
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import orchestrator as O  # noqa: E402


def rmtree_rw(p: Path):
    """rmtree that also removes read-only files (the IES134 kit is copied read-only)."""
    import os
    import stat

    def onerr(func, path, _exc):
        os.chmod(os.path.dirname(path), stat.S_IRWXU)
        os.chmod(path, stat.S_IRWXU)
        func(path)
    shutil.rmtree(p, onerror=onerr)


def fmt_refs(refs):
    out = []
    for r in refs:
        loc = f" — local key {r['local']}" if r.get("local") else " — no full text available locally"
        out.append(f"- [{r.get('role')}] {r.get('authors')}, \"{r.get('title')}\", {r.get('venue')}, {r.get('year')}, "
                   f"doi:{r.get('doi')}{loc}")
    return "\n".join(out)


def copy_kit(root: Path, wd: Path):
    if (wd / "kit").exists():
        rmtree_rw(wd / "kit")
    shutil.copytree(root / "kit", wd / "kit", ignore=shutil.ignore_patterns("__pycache__", "baselines"))


def phase_scenarios(root: Path, spec: dict, effort: str, timeout_s: int):
    wd = root / "baselines" / "_scenarios"
    wd.mkdir(parents=True, exist_ok=True)
    copy_kit(root, wd)
    shutil.copy2(root / "docs" / "design" / "IES134_baseline_scenarios.md", wd / "SCENARIOS.md")
    prompt = (HERE / "prompts" / "baseline_scenarios.md").read_text().replace("{PYTHON}", sys.version.split()[0])
    rec = {"phase": "scenarios", "started": O.now()}
    r = O.codex_once(wd, prompt, wd / "log", effort, timeout_s)
    rec["codex"] = r
    sc = wd / "kit" / "ies134" / "scenarios"
    ok = r.get("rc") == 0 and not r.get("timed_out") and sc.is_dir() and all((sc / i / "scenario.json").is_file() for i in spec["scenarios"])
    rec["ok"] = ok
    if ok:
        dst = root / "kit" / "ies134"
        if not (dst / "ies134kit_pre_scenarios.py").exists():
            shutil.copy2(dst / "ies134kit.py", dst / "ies134kit_pre_scenarios.py")
        if (dst / "scenarios").exists():
            shutil.rmtree(dst / "scenarios")
        shutil.copytree(sc, dst / "scenarios")
        shutil.copy2(wd / "kit" / "ies134" / "ies134kit.py", dst / "ies134kit.py")
    rec["finished"] = O.now()
    (wd / "run.json").write_text(json.dumps(rec, indent=1, ensure_ascii=False))
    print(json.dumps({"scenarios": ok, "wall_s": r.get("wall_s")}), flush=True)
    return ok


def smoke(root: Path, dst: Path, b: dict):
    """Import the published package from another directory and load one cached reference."""
    import subprocess
    sc = next((s for s in b["scenarios"] if " " not in s), None)
    code = (f"import sys; sys.path.insert(0, {str(dst)!r}); import baseline, reference; "
            + (f"reference.reference({sc!r}, cached=True)" if sc else "pass"))
    try:
        p = subprocess.run([sys.executable, "-c", code], cwd=str(root), capture_output=True, text=True, timeout=900)
        return {"ok": p.returncode == 0, "stderr": p.stderr[-1500:]}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "stderr": repr(e)}


def portable_one(root: Path, b: dict, effort: str, timeout_s: int):
    """Codex pass that makes an already validated out/ portable, then republish (atomic) and smoke-test."""
    bid = b["id"]
    wd = root / "baselines" / bid
    smoke_rec = json.loads((root / "kit" / "ies134" / "baselines" / "SMOKE.json").read_text()).get(bid, {})
    err = (smoke_rec.get("kit", {}).get("err") or "")[-1200:]
    pub = root / "kit" / "ies134" / "baselines" / bid
    for py in pub.glob("*.py"):  # carry the path shim back into out/
        if (wd / "out" / py.name).is_file():
            shutil.copy2(py, wd / "out" / py.name)
    prompt = (HERE / "prompts" / "baseline_portable.md").read_text().replace("{BID}", bid).replace("{ERROR}", err).replace("{PYTHON}", sys.version.split()[0])
    r = O.codex_once(wd, prompt, wd / "log_portable", effort, timeout_s)
    rec = {"id": bid, "portable_codex": r}
    if r.get("rc") == 0 and not r.get("timed_out") and (wd / "out" / "baseline.py").is_file():
        base = root / "kit" / "ies134" / "baselines"
        tmp, bak = base / (bid + ".new"), base / (bid + ".prev")
        for p in (tmp, bak):
            if p.exists():
                rmtree_rw(p)
        shutil.copytree(wd / "out", tmp, ignore=shutil.ignore_patterns("__pycache__"))
        pub.rename(bak)
        tmp.rename(pub)
        rec["published"] = True
    (wd / "portable_run.json").write_text(json.dumps(rec, indent=1, ensure_ascii=False, default=str))
    print(json.dumps({"id": bid, "rc": r.get("rc"), "published": rec.get("published", False)}), flush=True)
    return rec


def build_one(root: Path, b: dict, effort: str, timeout_s: int):
    bid = b["id"]
    wd = root / "baselines" / bid
    wd.mkdir(parents=True, exist_ok=True)
    rec = {"id": bid, "started": O.now()}
    copy_kit(root, wd)
    shutil.copy2(root / "docs" / "design" / "IES134_baseline_scenarios.md", wd / "SCENARIOS.md")
    if (wd / "ref").exists():
        shutil.rmtree(wd / "ref")
    for r in b.get("refs") or []:
        k = r.get("local")
        st = root / "baselines" / "_staged" / str(k)
        if k and st.is_dir():
            shutil.copytree(st, wd / "ref" / k)
    if (wd / "out").exists():  # never let an earlier attempt's out/ satisfy the completeness check
        prev = wd / "out_prev"
        if prev.exists():
            rmtree_rw(prev)
        (wd / "out").rename(prev)
    (wd / "out").mkdir()
    prompt = (HERE / "prompts" / "baseline_build.md").read_text()
    for k, v in {"{CLASS_ZH}": b["class_zh"], "{BID}": bid, "{BASELINE_ZH}": b["baseline_zh"], "{REFS}": fmt_refs(b.get("refs") or []),
                 "{WHY_ZH}": b.get("why_zh", ""), "{SCENARIOS}": ", ".join(b["scenarios"]), "{ACCREF}": b.get("accuracy_reference_zh") or "see SCENARIOS.md",
                 "{MINUTES}": str(timeout_s // 60 - 10), "{PYTHON}": sys.version.split()[0]}.items():
        prompt = prompt.replace(k, v)
    r = O.codex_once(wd, prompt, wd / "log", effort, timeout_s)
    rec["codex"] = r
    ok = (not r.get("timed_out")) and r.get("rc") == 0 and (wd / "out" / "baseline.py").is_file() \
        and (wd / "out" / "validation.json").is_file()
    rec["ok"] = ok
    if ok:
        base = root / "kit" / "ies134" / "baselines"
        base.mkdir(parents=True, exist_ok=True)
        dst, tmp, bak = base / bid, base / (bid + ".new"), base / (bid + ".prev")
        if tmp.exists():
            rmtree_rw(tmp)
        shutil.copytree(wd / "out", tmp, ignore=shutil.ignore_patterns("__pycache__"))
        if bak.exists():
            rmtree_rw(bak)
        if dst.exists():
            dst.rename(bak)
        tmp.rename(dst)
        rec["smoke"] = smoke(root, dst, b)
        rec["ok"] = rec["smoke"]["ok"]
    rec["finished"] = O.now()
    (wd / "run.json").write_text(json.dumps(rec, indent=1, ensure_ascii=False))
    print(json.dumps({"id": bid, "ok": ok, "wall_s": r.get("wall_s"), "rc": r.get("rc")}), flush=True)
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--spec", required=True)
    ap.add_argument("--phase", choices=["scenarios", "build", "portable"], required=True)
    ap.add_argument("--ids", default="")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--effort", default="high")
    ap.add_argument("--timeout-min", type=int, default=120)
    a = ap.parse_args()
    root = Path(a.root).expanduser()
    spec = json.loads(Path(a.spec).expanduser().read_text())
    if a.phase == "scenarios":
        sys.exit(0 if phase_scenarios(root, spec, a.effort, a.timeout_min * 60) else 1)
    builds = [b for b in spec["builds"] if not a.ids or b["id"] in a.ids.split(",")]
    if a.phase == "portable":
        with ThreadPoolExecutor(a.workers) as ex:
            list(ex.map(lambda b: portable_one(root, b, a.effort, a.timeout_min * 60), builds))
        return
    with ThreadPoolExecutor(a.workers) as ex:
        list(ex.map(lambda b: build_one(root, b, a.effort, a.timeout_min * 60), builds))


if __name__ == "__main__":
    main()
