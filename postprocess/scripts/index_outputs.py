#!/usr/bin/env python3
"""Add an index of every output file (sha256, bytes) and pointers to the comparison / determinism
results and the server-side run directories to OUT/results_manifest.json (run last)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from ies134post.textio import write_text  # noqa: E402
from ies134post.workspace import sha256_file  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--server-dirs", default="")
    a = ap.parse_args()
    out = Path(a.out)
    mpath = out / "results_manifest.json"
    m = json.loads(mpath.read_text(encoding="utf-8"))
    idx = []
    for p in sorted(out.rglob("*")):
        if p.is_file() and p.name not in ("results_manifest.json", ".DS_Store"):
            idx.append({"path": str(p.relative_to(out)), "sha256": sha256_file(p), "bytes": p.stat().st_size})
    m["output_index"] = idx
    m["output_total_bytes"] = sum(e["bytes"] for e in idx)
    det = out / "determinism" / "determinism_summary.json"
    if det.exists():
        d = json.loads(det.read_text(encoding="utf-8"))
        m["determinism"] = {"summary_file": "determinism/determinism_summary.json", "n_runs": d["n_runs"],
                            "groups": d["groups"], "n_vars_compared": d["bitwise"]["n_vars_compared"],
                            "n_vars_identical_all_runs": d["bitwise"]["n_vars_identical_all_runs"]}
    cmpi = out / "comparison" / "comparison_info.json"
    if cmpi.exists():
        c = json.loads(cmpi.read_text(encoding="utf-8"))
        m["paper_comparison"] = {"info_file": "comparison/comparison_info.json", "pdf_sha256": c["pdf_sha256"],
                                 "workspaces": c["workspaces"]}
    if a.server_dirs:
        m["server_run_dirs"] = [s for s in a.server_dirs.split(";") if s]
    write_text(mpath, json.dumps(m, indent=1, ensure_ascii=False, default=str) + "\n")
    print(len(idx), m["output_total_bytes"])


if __name__ == "__main__":
    main()
