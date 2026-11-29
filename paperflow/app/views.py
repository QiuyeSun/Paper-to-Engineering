"""Page logic of the interface without Streamlit (testable headless): what each page shows, from the job records, the
run directories (read only) and the result packages.  Plots use values from saved result data only.
"""
from __future__ import annotations

import csv
import io
import json
import os
import platform
import shutil
import zipfile
from pathlib import Path
from typing import Iterable, Mapping, Optional

from . import jobqueue as Q
from .paths import Root, read_json

HERE = Path(__file__).resolve().parent
EXAMPLES = HERE / "examples"

STEP_STATE_ZH = {"pending": "等待", "running": "运行中", "passed": "完成", "failed": "失败", "blocked": "受阻",
                 "waiting": "等待人工决定", "skipped": "跳过", "interrupted": "中断"}
JOB_STATE_ZH = {"queued": "排队", "running": "运行中", "failed": "失败", "blocked": "受阻", "waiting": "等待人工决定",
                "interrupted": "中断", "done": "完成", "cancelled": "已取消"}
STATE_ICON = {"pending": "⏳", "running": "▶️", "passed": "✅", "failed": "❌", "blocked": "⛔", "waiting": "✋",
              "skipped": "➖", "interrupted": "⚠️"}
CONCLUSION_ZH = {
    "SUPPORTED": "论文结论得到支持",
    "NO_ADVANTAGE": "无明显优势",
    "NEGATIVE": "结论不成立",
    "INCONCLUSIVE": "证据不足",
    "REPRODUCTION_INCOMPLETE": "复现未完成",
    "DISCREPANCY_DOCUMENTED": "与论文有差异（已记录原因）",
    "METHOD_DEFECT_FOUND": "发现方法缺陷",
    "ASSUMPTION_SENSITIVE": "对未给定参数敏感（换用登记区间的端点，结论会变）",
    "METHOD_NOT_APPLICABLE": "方法不适用",
    "DEGENERATE": "耦合退化（该工况下电热单向耦合，比较没有意义）",
}
VALIDATION_ZH = {"PASS": "通过", "FAIL_REGRESSION": "未通过（与参考解不一致）", "FAIL_RESIDUAL": "未通过（物理残差超限）",
                 "FAIL_PLAUSIBILITY": "未通过（结果不合理）", "INPUT_INVALID": "输入无效", "NOT_EVALUATED": "未评价"}
LEDGER_STATUS_ZH = {"original_extracted": "原文给出", "original_derived": "由原文推导", "figure_curated": "从图读取（整理者）",
                    "figure_confirmed": "从图读取（人工确认）", "filled_source": "其他出处补充",
                    "assumption": "假设（登记区间）", "calibrated": "标定值（按论文结果拟合）", "missing": "缺失"}
TIER_ZH = {"P": "协议", "S": "静态", "X": "执行", "J": "雅可比", "XM": "交叉模型", "T": "可信物理", "AGREE": "与参考解一致",
           "F": "保真重放", "M": "变形（隐藏）", "L": "假设端点", "R": "论文公开结果"}


# ------------------------------------------------------------------------------------------------ platform
def platform_caps(system: Optional[str] = None, which=shutil.which) -> dict:
    """What this host can run (meeting 2026-11-04 §8; design I §5)."""
    s = system or platform.system()
    if s == "Linux":
        ok = which("bwrap") is not None
        return {"os": "Linux", "sandbox": "bwrap" if ok else None, "level": "full" if ok else "view",
                "can_run": ok, "text": ("Linux：完整功能（bwrap 沙箱隔离智能体代码和评价子进程）。" if ok else
                                        "Linux：没有找到 bwrap。请安装 bubblewrap 后再运行复现；现在只能查看结果。")}
    if s == "Darwin":
        ok = which("sandbox-exec") is not None
        return {"os": "macOS", "sandbox": "sandbox-exec" if ok else None, "level": "dev" if ok else "view",
                "can_run": ok, "text": "macOS：开发级沙箱（sandbox-exec）。可以完整跑通流程；正式结论以 Linux bwrap 运行为准。"}
    if s == "Windows":
        return {"os": "Windows", "sandbox": None, "level": "view", "can_run": False,
                "text": ("Windows：没有可用的沙箱，不能在本机运行智能体会话和评价。可以查看结果、下载报告，"
                         "并用“复判”重新判定已存的评价作业（不运行候选代码）。完整功能请用 Linux 或 WSL2。")}
    return {"os": s, "sandbox": None, "level": "view", "can_run": False, "text": f"{s}：只能查看结果。"}


# ------------------------------------------------------------------------------------------------ papers
def registered_papers(repo: Path) -> list:
    out = []
    for pol in sorted((Path(repo) / "paperflow" / "repro" / "papers").glob("*/policy.yaml")):
        txt = pol.read_text(encoding="utf-8")
        ver = next((ln.split(":", 1)[1].strip() for ln in txt.splitlines() if ln.startswith("policy_version:")), "?")
        blind = any(ln.startswith("blind_pack:") for ln in txt.splitlines())
        ex = read_json(EXAMPLES / pol.parent.name / "paper.json", {}) or {}
        out.append({"paper_id": pol.parent.name, "policy_version": ver, "blind": blind,
                    "title": ex.get("title") or pol.parent.name, "citation": ex.get("citation"),
                    "licence": ex.get("licence"), "run_type": "盲复现（遮蔽目标结果）" if blind else "看过论文结果的复现"})
    return out


def library_papers(lit: Optional[Path]) -> list:
    """Papers of a literature pack with a MinerU output (papers/<id>/mineru4 or mineru)."""
    if lit is None or not (Path(lit) / "papers").is_dir():
        return []
    out = []
    for d in sorted((Path(lit) / "papers").iterdir()):
        if not d.is_dir():
            continue
        mineru = "mineru4" if (d / "mineru4" / "content_list.json").is_file() else \
            ("mineru" if (d / "mineru" / "full.md").is_file() else None)
        if mineru is None:
            continue
        meta = read_json(d / "meta.json", {}) or {}
        out.append({"id": d.name, "dir": str(d), "mineru": mineru, "pdf": (d / "paper.pdf").is_file(),
                    "title": meta.get("title") or d.name, "year": meta.get("year")})
    return out


def uploads(root: Root) -> list:
    out = []
    for d in sorted(root.uploads.iterdir(), reverse=True) if root.uploads.is_dir() else []:
        m = read_json(d / "meta.json")
        if m:
            m["dir"] = str(d)
            out.append(m)
    return out


def save_upload(root: Root, files: Iterable, uploader: str = "") -> dict:
    """files: (name, bytes) pairs from the uploader widget; stored under uploads/<id>/ with meta.json."""
    import hashlib
    from .paths import new_id, now_utc, write_json
    uid = new_id("u")
    d = root.uploads / uid
    d.mkdir(parents=True)
    meta = {"id": uid, "uploaded": now_utc(), "uploader": uploader, "files": []}
    for name, data in files:
        safe = Path(str(name)).name.replace("..", "_")
        if not safe or Path(safe).suffix.lower() not in (".pdf", ".zip", ".json", ".md"):
            raise ValueError(f"不支持的文件类型：{name}（只收 PDF、MinerU 解析结果 zip、content_list.json、full.md）")
        (d / safe).write_bytes(data)
        meta["files"].append({"name": safe, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    write_json(d / "meta.json", meta)
    return meta


# ------------------------------------------------------------------------------------------------ jobs
def timeline(root: Root, job: Mapping) -> list:
    rows = []
    cur = Q.current_index(job)
    for i, s in enumerate(job.get("steps") or []):
        atts = [a for a in s.get("attempts") or [] if "started" in a]
        last = atts[-1] if atts else {}
        rows.append({
            "i": i, "name": s["name"], "label": s["label"], "kind": s["kind"], "state": s["state"],
            "state_zh": STEP_STATE_ZH.get(s["state"], s["state"]), "icon": STATE_ICON.get(s["state"], ""),
            "current": i == cur, "attempts": len(atts), "rc": last.get("rc"), "started": last.get("started"),
            "ended": last.get("ended"), "wall_s": last.get("wall_s"), "message": s.get("message") or "",
            "blockers": s.get("blockers") or [], "out": last.get("out"), "err": last.get("err"),
            "argv": " ".join(_redact_argv(last.get("argv") or [])), "decision": s.get("decision"),
            "can_retry": s["state"] in ("failed", "blocked", "interrupted") and s["kind"] != "human",
            "result": s.get("result"), "run_status": s.get("run_status")})
    return rows


def _redact_argv(argv) -> list:
    return [a if not any(t in a.upper() for t in ("API_KEY", "TOKEN=")) else "[redacted]" for a in argv]


def job_run_dir(root: Root, job: Mapping) -> Optional[Path]:
    run = (job.get("ctx") or {}).get("run")
    if not run:
        return None
    p = root.runs / run
    return p if p.is_dir() else None


def failure_text(row: Mapping) -> str:
    """Why a step failed or is blocked, in one paragraph (message, blockers, last log lines)."""
    bits = [row.get("message") or ""]
    for b in row.get("blockers") or []:
        bits.append(f"[{b.get('kind')}] {b.get('id')}: {b.get('message')}" + (f"（恢复命令：{b['command']}）"
                                                                            if b.get("command") else ""))
    return "\n".join(x for x in bits if x)


# ------------------------------------------------------------------------------------------------ extraction
def ledger_view(run_dir: Path) -> dict:
    """The input ledger the reviewer approves (contract/ledger_draft.json, or the approved copy): counts by status
    and every entry that is not plainly from the paper (missing, assumption, calibrated, figure)."""
    rd = Path(run_dir)
    led = read_json(rd / "contract" / "ledger_A0.approved.json") or read_json(rd / "contract" / "ledger_draft.json")
    return ledger_summary(led)


def ledger_summary(led: Optional[Mapping]) -> dict:
    if not led:
        return {"present": False}
    counts, notable = {}, []
    for e in led.get("entries") or []:
        st = e.get("status")
        counts[st] = counts.get(st, 0) + 1
        if st not in ("original_extracted", "original_derived"):
            prov = e.get("provenance") or {}
            notable.append({"编号": e.get("ledger_id"), "参数": e.get("key"), "状态": LEDGER_STATUS_ZH.get(st, st),
                            "取值": e.get("value"), "单位": e.get("unit"), "区间": e.get("range"),
                            "影响": ", ".join(e.get("affects") or []) or "",
                            "依据/在哪里找": prov.get("rationale") or prov.get("where_to_find") or e.get("note") or "",
                            "_status": st})
    order = {"missing": 0, "calibrated": 1, "assumption": 2, "figure_curated": 3, "figure_confirmed": 4,
             "filled_source": 5}
    notable.sort(key=lambda r: (order.get(r["_status"], 9), str(r["参数"])))
    ap = led.get("approved") or {}
    return {"present": True, "mode": led.get("mode"), "version": led.get("version"), "counts": counts,
            "counts_zh": {LEDGER_STATUS_ZH.get(k, k): v for k, v in sorted(counts.items())}, "notable": notable,
            "approved": {k: ap.get(k) for k in ("reviewer", "date", "sha256") if ap.get(k)} or None,
            "n_entries": len(led.get("entries") or [])}


def extraction_missing(doc) -> list:
    """The parameters an extraction (paper_params.json, a dict or a path) marks missing: what, where it might be found,
    why."""
    if not isinstance(doc, Mapping):
        doc = read_json(Path(doc), {}) or {}
    out = []
    for m in doc.get("missing") or []:
        wh = m.get("where_to_find")
        if isinstance(wh, list):
            wh = "; ".join(f"{w.get('kind')}: {w.get('locator')}" if isinstance(w, Mapping) else str(w) for w in wh)
        elif isinstance(wh, Mapping):
            wh = f"{wh.get('kind')}: {wh.get('locator')}"
        out.append({"key": m.get("parameter") or m.get("key") or m.get("name"), "where": wh,
                    "why": m.get("description") or m.get("why") or m.get("note")})
    return out


def build_info(run_dir: Path) -> dict:
    bj = read_json(Path(run_dir) / "logs" / "build.json", {}) or {}
    info = bj.get("inputs_info") or {}
    return {"mode": bj.get("inputs_mode") or info.get("mode"), "run_type": info.get("run_type"),
            "blind": info.get("blind"), "held_states": info.get("held_states"), "cases": bj.get("cases"),
            "a0_registered": info.get("a0_registered")}


def missing_from_status(st: Optional[Mapping]) -> list:
    """The build's 'incomplete_<state>' blockers: which original state cannot be assembled and which items it lacks."""
    out = []
    for b in (st or {}).get("blockers") or []:
        if str(b.get("id", "")).startswith("incomplete_"):
            state = b["id"][len("incomplete_"):]
            msg = b.get("message", "")
            items = msg.split(":", 1)[1].strip() if ":" in msg else msg
            out.append({"工况": state, "类型": {"figure_sheet": "需要图读数表（人工从图上读数并确认）",
                                               "source_request": "需要补充出处"}.get(b.get("kind"), b.get("kind")),
                        "缺少": items})
    return out


def card_view(run_dir: Path) -> dict:
    rd = Path(run_dir)
    p = rd / "work" / "out" / "method_card.json"
    card = read_json(p)
    if not card:
        return {"present": False}
    comps = []
    for c in card.get("components") or []:
        comps.append({"组件": c.get("id"), "角色": c.get("role"), "方程数": len(c.get("equations") or []),
                      "方程": ", ".join(f"{e.get('id')}（式{e.get('tag')}）" for e in c.get("equations") or []),
                      "原文锚点": "; ".join(f"p.{a.get('page')} “{a.get('quote')}”" for a in (c.get("anchors") or [])[:2])})
    claims = [{"编号": c.get("id"), "类型": c.get("kind"), "陈述": c.get("statement"),
               "工况": ", ".join(c.get("states") or [])} for c in card.get("claims") or []]
    review = None
    for s in sorted((rd / "result" / "sessions").glob("card*.json")) if (rd / "result" / "sessions").is_dir() else []:
        r = read_json(s) or {}
        review = {"label": r.get("label"), "artifact": r.get("artifact")}
    return {"present": True, "components": comps, "claims": claims,
            "declared_choices": card.get("declared_choices"), "matrix": card.get("experiment_matrix"),
            "check": review}


# ------------------------------------------------------------------------------------------------ results
def list_runs(root: Root) -> list:
    """Runs of this root plus the configured read-only run directories (never written)."""
    out = []
    srcs = [(root.runs, False)] + [(Path(p).expanduser(), True) for p in root.settings().get("readonly_runs") or []]
    for base, ro in srcs:
        if not base.is_dir():
            continue
        cands = [base] if (base / "logs" / "build.json").is_file() else sorted(base.iterdir())
        for d in cands:
            if d.is_dir() and (d / "logs" / "build.json").is_file():
                st = read_json(d / "result" / "status.json", {}) or {}
                out.append({"run_id": d.name, "dir": str(d), "readonly": ro, "stage": st.get("stage"),
                            "state": st.get("state"), "report": (d / "result" / "report.json").is_file(),
                            "updated": st.get("updated")})
    return out


def verdict_of(run_dir: Path, target: str = "original") -> Optional[dict]:
    rd = Path(run_dir)
    if target == "original":
        return read_json(rd / "result" / "verdict.json") or _latest_round_verdict(rd)
    return read_json(rd / "result" / "ies134" / "verdict.json")


def _latest_round_verdict(rd: Path) -> Optional[dict]:
    ev = sorted((rd / "eval").glob("r[0-9]*/verdict.json"), key=lambda p: int(p.parent.name[1:].split("-")[0])
                if p.parent.name[1:].split("-")[0].isdigit() else -1) if (rd / "eval").is_dir() else []
    ev = [p for p in ev if "-" not in p.parent.name]
    return read_json(ev[-1]) if ev else None


def verdict_summary(v: Optional[Mapping]) -> dict:
    if not v:
        return {"present": False}
    checks = v.get("checks") or []
    by = {}
    for c in checks:
        k = (c.get("tier"), c.get("status"))
        by[k] = by.get(k, 0) + 1
    tiers = sorted({t for t, _ in by})
    table = [{"层级": f"{t} {TIER_ZH.get(t, '')}", **{s: by.get((t, s), 0) for s in ("PASS", "FAIL", "NA", "REPORT")}}
             for t in tiers]
    fails = [{"检查": c.get("id"), "层级": c.get("tier"), "约束": "是" if c.get("binding") else "否",
              "工况": c.get("state") or "", "条目": c.get("entry") or "", "标签": c.get("label") or "",
              "值": c.get("value"), "阈值": c.get("threshold"),
              "说明": json.dumps(c.get("evidence"), ensure_ascii=False, default=str)[:300] if c.get("evidence") else ""}
             for c in checks if c.get("status") == "FAIL"]
    return {"present": True, "exec_status": v.get("exec_status"), "validation_status": v.get("validation_status"),
            "validation_zh": VALIDATION_ZH.get(v.get("validation_status"), v.get("validation_status")),
            "conclusion": v.get("conclusion"),
            "conclusion_zh": CONCLUSION_ZH.get(v.get("conclusion"), v.get("conclusion")) if v.get("conclusion")
            else "未下结论（检查未通过时不下结论）",
            "qualifier": v.get("qualifier"), "reasons": v.get("reasons"), "tiers": table, "fails": fails,
            "n_checks": len(checks)}


def packages(run_dir: Path) -> list:
    base = Path(run_dir) / "result" / "packages"
    idx = read_json(base / "index.json", {}) or {}
    rows = []
    for p in idx.get("packages") or []:
        rows.append({"name": p.get("name"), "target": p.get("target"), "entry": p.get("entry"),
                     "valid": p.get("valid"), "refused": p.get("refused"),
                     "dir": str(base / p["name"]) if (base / str(p.get("name")) / "package.json").is_file() else None})
    if not rows:
        for d in sorted(base.glob("*/package.json")):
            rows.append({"name": d.parent.name, "dir": str(d.parent), "valid": None})
    return rows


def read_csv_rows(p: Path) -> list:
    with open(p, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def convergence_series(pkg_dir: Path) -> dict:
    """{series name: [(iteration, |value|), ...]} from convergence_history.csv (the package's own data)."""
    p = Path(pkg_dir) / "convergence_history.csv"
    if not p.is_file():
        return {}
    out = {}
    for r in read_csv_rows(p):
        try:
            v, it = abs(float(r["value"])), int(float(r["iteration"]))
        except (TypeError, ValueError, KeyError):
            continue
        stage = r.get("stage")
        k = f"{r.get('carrier')}:{r.get('quantity')} [{r.get('unit')}]" + (f" 阶段{stage}" if stage not in
                                                                           (None, "", "1") else "")
        out.setdefault(k, []).append((it, v))
    for k in out:
        out[k].sort()
    return out


def node_quantities(pkg_dir: Path) -> dict:
    """{(carrier, quantity, unit): [(element_id, value), ...]} from results_nodes.csv."""
    p = Path(pkg_dir) / "results_nodes.csv"
    if not p.is_file():
        return {}
    out = {}
    for r in read_csv_rows(p):
        try:
            v = float(r["value"])
        except (TypeError, ValueError, KeyError):
            continue
        out.setdefault((r.get("carrier"), r.get("quantity"), r.get("unit")), []).append((r.get("element_id"), v))
    return out


def package_zip_bytes(pkg_dirs: Iterable[Path]) -> bytes:
    """An in-memory zip of result packages (for read-only runs: nothing is written)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for d in pkg_dirs:
            d = Path(d)
            for f in sorted(d.rglob("*")):
                if f.is_file():
                    z.write(f, f"packages/{d.name}/{f.relative_to(d).as_posix()}")
    return buf.getvalue()


def ies134_states(run_dir: Path) -> list:
    """Per-state rows of the IES134 verdict (states the transfer evaluated and the ones it did not)."""
    v = verdict_of(run_dir, "ies134")
    if not v:
        return []
    rows = {}
    for c in v.get("checks") or []:
        st = c.get("state")
        if not st:
            continue
        r = rows.setdefault(st, {"工况": st, "PASS": 0, "FAIL": 0, "NA": 0, "REPORT": 0})
        r[c.get("status", "NA")] = r.get(c.get("status", "NA"), 0) + 1
    return sorted(rows.values(), key=lambda r: r["工况"])


def comparison_rows(runs: Iterable[Mapping]) -> list:
    """The cross-run table: one row per run with a report or a verdict."""
    out = []
    for r in runs:
        rd = Path(r["dir"])
        rep = read_json(rd / "result" / "report.json") or {}
        t = rep.get("targets") or {}
        o = t.get("original") or verdict_summary(verdict_of(rd))
        i = t.get("ies134") or verdict_summary(verdict_of(rd, "ies134"))
        bi = build_info(rd)
        out.append({"运行": r["run_id"], "论文": rep.get("paper_id") or (read_json(rd / "logs" / "build.json", {})
                                                                      or {}).get("paper_id"),
                    "类型": run_type_zh(bi),
                    "原算例": f"{o.get('validation_status') or '-'} / {o.get('conclusion') or '-'}",
                    "IES134": f"{i.get('validation_status') or '-'} / {i.get('conclusion') or '-'}" if i else "-",
                    "只读": "是" if r.get("readonly") else "否", "阶段": f"{r.get('stage')} {r.get('state')}"})
    return out


def run_type_zh(bi: Mapping) -> str:
    if bi.get("blind") or str(bi.get("run_type") or "").startswith("blind"):
        return "盲复现"
    return {"gold": "看过结果（已登记输入）", "chained": "看过结果（提取输入）"}.get(bi.get("mode"), bi.get("mode") or "-")


def summary_markdown(run_dir: Path) -> str:
    """A short plain-Chinese summary of one run from its saved records (report.json and verdicts)."""
    rd = Path(run_dir)
    rep = read_json(rd / "result" / "report.json") or {}
    bi = build_info(rd)
    o = verdict_summary(verdict_of(rd))
    i = verdict_summary(verdict_of(rd, "ies134"))
    lines = [f"# 运行 {rd.name} 简明结论", ""]
    lines.append(f"- 论文包：{rep.get('paper_id') or (read_json(rd / 'logs' / 'build.json', {}) or {}).get('paper_id')}")
    lines.append(f"- 运行类型：{run_type_zh(bi)}（{bi.get('run_type') or bi.get('mode') or '未记录'}）")
    sess = [s for s in (rep.get('sessions') or [])] if isinstance(rep.get("sessions"), list) else []
    if any((s or {}).get("backend") == "mock" for s in sess if isinstance(s, dict)) or "mock" in json.dumps(
            rep.get("sessions") or {}):
        lines.append("- 注意：本次使用模拟智能体（回放已登记的金标准输出），检查和评价是真实执行的，但不是一次复现。")
    lines += ["", "## 原算例", ""]
    if o.get("present"):
        lines.append(f"- 检查：{o['validation_zh']}（{o['validation_status']}）；结论：{o['conclusion_zh']}（{o['conclusion']}）")
        for r in o.get("reasons") or []:
            lines.append(f"  - 依据：{r}")
    else:
        lines.append("- 尚无评价结果")
    lines += ["", "## IES134", ""]
    if i.get("present"):
        lines.append(f"- 检查：{i['validation_zh']}（{i['validation_status']}）；结论：{i['conclusion_zh']}（{i['conclusion']}）")
    else:
        lines.append("- 尚未迁移到 IES134")
    if rep.get("statements"):
        lines += ["", "## 报告原文要点（report.json statements）", ""]
        lines += [f"- {s}" for s in rep["statements"]]
    g4 = rep.get("g4_decision") or read_json(rd / "result" / "g4_decision.json")
    if g4:
        lines += ["", f"人工决定 G4：{g4.get('decision')}（{g4.get('reviewer')}，{g4.get('date')}）"]
    lines += ["", "图中的数值全部来自本次运行的结果包；论文印刷数值只出现在“对照论文公开结果”的表格中。", ""]
    return "\n".join(lines)


# ------------------------------------------------------------------------------------------------ questions
def questions(paper_id: str) -> list:
    return (read_json(EXAMPLES / paper_id / "questions.json", {}) or {}).get("questions") or []


def question_decisions(root: Root, paper_id: str) -> dict:
    p = root.decisions / f"questions_{paper_id}.jsonl"
    out = {}
    if p.is_file():
        for ln in p.read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(ln)
            except ValueError:
                continue
            out.setdefault(d.get("qid"), []).append(d)
    return out


def model_channels(repo: Path) -> list:
    """Vendors of providers/providers.yaml with their key variables (names only)."""
    p = Path(repo) / "providers" / "providers.yaml"
    try:
        import yaml
        doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return []
    out = []
    for name, v in (doc.get("providers") or {}).items():
        out.append({"provider": name, "display": v.get("display") or name, "key_env": list(v.get("key_env") or []),
                    "models": sorted((v.get("models") or {}).keys())})
    return out


def secret_hint(name: str) -> str:
    return "已设置（环境变量）" if os.environ.get(name) else ""
