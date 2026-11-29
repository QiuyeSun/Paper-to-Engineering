"""report: figures, tables and CSVs of a run, plus a one-page summary.md.

Order of preference:
  1. postprocess/scripts/make_legacy_outputs.py (ies134post): MAIN.m figures 1-12, paper Fig. E1/E2
     redraws, Table E1, full-precision CSVs, results_manifest.json;
  2. CSV only via ies134post.exports (if the figure step is missing or fails);
  3. CSV only via the small built-in exporter below (if ies134post is absent).
"""
from __future__ import annotations

import csv
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

from .config import REPO_DIR
from .evaluate import import_sibling, load_run
from . import textio
from .legacy import now, write_json

POSTPROCESS_SCRIPT = REPO_DIR / "postprocess" / "scripts" / "make_legacy_outputs.py"
LABEL_FILES = {"ebus": ("e_text.m", "Ebus_num_text"), "gnode": ("g_text.m", "Gnode_text"),
               "gpipe": ("g_text.m", "gpipe_tex"), "hnode": ("h_text.m", "Hnode_text"),
               "hpipe": ("h_text.m", "Hpipe_text"), "cnode": ("c_text.m", "Cnode_text"),
               "cpipe": ("c_text.m", "Cpipe_text")}


def _labels(demo: Path) -> dict:
    import re
    out = {}
    for key, (fname, var) in LABEL_FILES.items():
        try:
            txt = (demo / fname).read_bytes().decode("utf-8", errors="replace")
            m = re.search(rf"^{re.escape(var)}\s*=\s*\[(.*?)\]", txt, flags=re.S | re.M)
            out[key] = re.findall(r'"([^"]*)"', m.group(1)) if m else []
        except OSError:
            out[key] = []
    return out


def builtin_csv(ws_path: Path, demo: Path, out: Path) -> list:
    """State vectors with global N-labels, full precision (fallback when ies134post is absent)."""
    import scipy.io as sio
    d = sio.loadmat(str(ws_path), squeeze_me=True, struct_as_record=False)
    L = _labels(demo)
    out.mkdir(parents=True, exist_ok=True)
    tables = {
        "electric_bus.csv": ("ebus", ["Vbus_E", "Abus_E"]),
        "gas_node.csv": ("gnode", ["Pnode_G", "load_G", "supply_G"]),
        "gas_pipe.csv": ("gpipe", ["f_pipeG"]),
        "heat_node.csv": ("hnode", ["Ts_H", "Tr_H", "load_H"]),
        "heat_pipe.csv": ("hpipe", ["m_pipeH"]),
        "cold_node.csv": ("cnode", ["Ts_C", "Tr_C", "load_C"]),
        "cold_pipe.csv": ("cpipe", ["m_pipeC"]),
    }
    written = []
    for fname, (lk, cols) in tables.items():
        arrs = [np.asarray(d[c], dtype=float).ravel() for c in cols if c in d]
        if not arrs:
            continue
        n = len(arrs[0])
        lab = L.get(lk, [])
        with open(out / fname, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["idx", "label"] + [c for c in cols if c in d])
            for i in range(n):
                w.writerow([i + 1, lab[i] if i < len(lab) else ""] + [f"{a[i]:.17g}" for a in arrs])
        written.append(out / fname)
    return written


def csv_only(ws: Path, demo: Path, out: Path) -> tuple[str, list]:
    try:
        exports = import_sibling("ies134post.exports", "postprocess")
        from ies134post.workspace import load_workspace
        w = load_workspace(ws, demo)
        files = list(exports.export_network_csvs(w, out / "csv").values())
        t = exports.write_table_e1(w, out / "tables")
        files += [t["table_E1.csv"], t["table_E1.md"], t["table_E1_supplement.csv"]]
        return f"csv-only (ies134post.exports; Table E1 {t['n_match']}/{t['n_rows']})", files
    except Exception as e:  # noqa: BLE001
        files = builtin_csv(ws, demo, out / "csv")
        return f"csv-only (built-in exporter; ies134post unavailable: {e!r})", files


def summary_md(rec: dict, run_dir: Path) -> str:
    c, kn = rec["case"], rec.get("key_numbers", {})
    env = rec["environment"]
    lines = [f"# {c['case_id']} ({c['label']})", "",
             f"- status: run-legacy **{rec['status']}** (exit {rec.get('exit_code')}), "
             f"process {rec.get('timing', {}).get('process_wall_s')} s, "
             f"MAIN.m section {rec.get('timing', {}).get('legacy_wall_s')} s",
             f"- evidence: {rec['evidence_class']}",
             f"- host {env['host']} ({env.get('cpu')}), {env.get('octave_version')}, MATPOWER {env.get('matpower_root')}, "
             f"Python {env['python']}, threads env {env['threads_env']}",
             f"- legacy files: {'all 11 match the registry' if rec['legacy_files']['source']['all_match'] else 'DIFFER'}; "
             f"runner sha256 {rec['legacy_files']['runner']['sha256'][:12]}...", ""]
    if kn:
        lines += ["## Key numbers (legacy outputs, [R])", "", "| quantity | value |", "|---|---|"]
        for k, v in kn.items():
            lines.append(f"| {k} | {v:.12g} |" if isinstance(v, float) else f"| {k} | {v} |")
        lines.append("")
    rc = rec.get("reference_check")
    if rc:
        lines += [f"Reference check vs `{Path(rc['reference']).name}`: **{'PASS' if rc['pass'] else 'FAIL'}**, "
                  f"{rc['n_bitwise_equal']}/{rc['n_checked']} quantities bitwise equal, max |diff| {rc['max_abs_diff']:.3g}, "
                  f"max normwise rel {rc['max_normwise_rel_diff']:.3g} (rule: {rc['rule']}).", ""]
    ev = rec.get("steps", {}).get("evaluate")
    if ev:
        lines += [f"## Residuals (ies134eval {ev.get('evaluator_version')}, {ev.get('status')}, {ev.get('wall_s')} s)", "",
                  "| network | check | max abs | unit |", "|---|---|---|---|"]
        for h in ev.get("headline", []):
            lines.append(f"| {h['network']} | {h['check']} | {h['max_abs']:.3e} | {h['unit']} |")
        lines += ["", "Full table: `eval/residual_summary.csv`; caveats in evaluator_report.md.", ""]
    rp = rec.get("steps", {}).get("report")
    if rp:
        lines += [f"## Outputs ({rp['mode']})", ""] + [f"- `{f}`" for f in rp.get("files", [])[:60]] + [""]
    return "\n".join(lines)


def report(run_dir, english: bool | None = None, csv_only_flag: bool = False, timeout: float = 900) -> int:
    run_dir = Path(run_dir).resolve()
    rec = load_run(run_dir)
    ws = run_dir / rec["outputs"]["workspace"]
    demo = run_dir / "scratch_demo"
    if not ws.exists():
        print(f"no workspace {ws}")
        return 2
    out = run_dir / "report"
    out.mkdir(exist_ok=True)
    if english is None:
        english = bool(rec["case"]["case_data"].get("report", {}).get("english_labels", False))
    t0 = time.monotonic()
    step = {"started": now(), "out": "report"}
    mode, files = None, []
    if POSTPROCESS_SCRIPT.exists() and not csv_only_flag:
        cmd = [sys.executable, str(POSTPROCESS_SCRIPT), "--ws", str(ws), "--demo", str(demo), "--out", str(out),
               "--run-id", rec["case"]["case_id"]] + (["--english"] if english else [])
        step["argv"] = cmd
        with open(out / "postprocess.log", "w", encoding="utf-8") as log:
            try:
                r = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=timeout)
                ok = r.returncode == 0
                step["postprocess_exit"] = r.returncode
            except subprocess.TimeoutExpired:
                ok = False
                step["postprocess_exit"] = "timeout"
        if ok:
            mode = "postprocess (ies134post make_legacy_outputs.py)"
            man = out / "results_manifest.json"
            if man.exists():
                m = json.loads(man.read_text(encoding="utf-8"))
                files = [f["path"] for f in m.get("files", [])]
                step["table_E1_matches"] = m.get("table_E1_matches")
    if mode is None:
        mode, paths = csv_only(ws, demo, out)
        files = [str(Path(p).relative_to(out)) for p in paths]
    step.update({"status": "ok" if files else "failed", "mode": mode, "files": [f"report/{f}" for f in files],
                 "wall_s": round(time.monotonic() - t0, 3), "finished": now()})
    rec.setdefault("steps", {})["report"] = step
    write_json(run_dir / "run.json", rec)
    textio.write_text(run_dir / "summary.md", summary_md(rec, run_dir))
    print(f"report: {step['status']} [{mode}] {len(files)} files ({step['wall_s']} s) -> {out}; summary.md written")
    return 0 if files else 1
