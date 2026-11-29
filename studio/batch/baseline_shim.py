"""Make published baseline packages find ies134kit on their own, then smoke-test them.  Runs on the compute host.

    python studio/batch/baseline_shim.py --root ~/ai4r-batch [--ids a,b]

Every top-level .py of kit/ies134/baselines/<id>/ gets a short header that walks up from the file to the first
directory holding ies134kit.py (the kit itself, or <paper>/ies134/kit) and puts it on sys.path.  Then each package is
imported from a different working directory and one cached reference is loaded; also from a copy laid out like a
paper's ies134/kit.  Results: kit/ies134/baselines/SMOKE.json.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MARK = "# ai4r-kitpath-shim"
SHIM = f'''{MARK}
import sys as _ai4r_sys, pathlib as _ai4r_pl
for _ai4r_d in _ai4r_pl.Path(__file__).resolve().parents:
    if (_ai4r_d / "ies134kit.py").is_file():
        if str(_ai4r_d) not in _ai4r_sys.path:
            _ai4r_sys.path.insert(0, str(_ai4r_d))
        break
if str(_ai4r_pl.Path(__file__).resolve().parent) not in _ai4r_sys.path:
    _ai4r_sys.path.insert(0, str(_ai4r_pl.Path(__file__).resolve().parent))
'''


def add_shim(py: Path):
    s = py.read_text()
    if MARK in s:
        return False
    lines = s.splitlines(keepends=True)
    i = 0
    if lines and lines[0].startswith("#!"):
        i = 1
    # keep a module docstring and `from __future__` imports first
    body = "".join(lines[i:])
    head = "".join(lines[:i])
    import ast
    try:
        tree = ast.parse(s)
    except SyntaxError:
        return False
    insert_line = 0
    for node in tree.body:
        if isinstance(node, ast.Expr) and isinstance(getattr(node, "value", None), ast.Constant) and isinstance(node.value.value, str) and insert_line == 0:
            insert_line = node.end_lineno
        elif isinstance(node, ast.ImportFrom) and node.module == "__future__":
            insert_line = node.end_lineno
        else:
            break
    all_lines = s.splitlines(keepends=True)
    new = "".join(all_lines[:insert_line]) + ("\n" if insert_line and not all_lines[insert_line - 1].endswith("\n") else "") + SHIM + "".join(all_lines[insert_line:])
    py.write_text(new)
    return True


def first_scenario(pkg: Path):
    v = {}
    try:
        v = json.loads((pkg / "validation.json").read_text())
    except Exception:
        pass
    for k in ("scenarios", "scenario_ids"):
        if isinstance(v.get(k), list) and v[k]:
            return v[k][0]
    caches = sorted((pkg / "cache").glob("*")) if (pkg / "cache").is_dir() else []
    for c in caches:
        for sid in ("D1_gas_step", "D2_heat_step", "D3_coupled_step", "P1_uncertain", "L1_loadability", "I1_islanded", "S1_measure", "base"):
            if sid in c.name:
                return sid
    return None


def smoke(pkg: Path, cwd: Path, sid):
    code = ("import sys; sys.path.insert(0, %r); import baseline, reference; " % str(pkg)
            + (f"r = reference.reference({sid!r}, cached=True); print(type(r).__name__)" if sid else "print('import-only')"))
    p = subprocess.run([sys.executable, "-c", code], cwd=str(cwd), capture_output=True, text=True, timeout=1200)
    return {"ok": p.returncode == 0, "scenario": sid, "out": p.stdout[-200:], "err": p.stderr[-1200:]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--ids", default="")
    a = ap.parse_args()
    root = Path(a.root).expanduser()
    base = root / "kit" / "ies134" / "baselines"
    res = {}
    for pkg in sorted(p for p in base.iterdir() if p.is_dir() and not p.name.endswith((".new", ".prev"))):
        if a.ids and pkg.name not in a.ids.split(","):
            continue
        shimmed = [py.name for py in pkg.glob("*.py") if add_shim(py)]
        sid = first_scenario(pkg)
        r1 = smoke(pkg, Path(tempfile.gettempdir()), sid)
        # a paper-like layout: <tmp>/ies134/kit/{ies134kit.py,...,baselines/<id>}
        with tempfile.TemporaryDirectory() as td:
            kit = Path(td) / "ies134" / "kit"
            shutil.copytree(root / "kit" / "ies134", kit, ignore=shutil.ignore_patterns("__pycache__", "baselines"), symlinks=True)
            shutil.copytree(pkg, kit / "baselines" / pkg.name, ignore=shutil.ignore_patterns("__pycache__"), symlinks=True)
            r2 = smoke(kit / "baselines" / pkg.name, Path(td) / "ies134", sid)
        res[pkg.name] = {"shimmed": shimmed, "kit": r1, "paper_layout": r2}
        print(pkg.name, r1["ok"], r2["ok"], (r1["err"] or r2["err"]).strip().splitlines()[-1:] if not (r1["ok"] and r2["ok"]) else "", flush=True)
    (base / "SMOKE.json").write_text(json.dumps(res, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
