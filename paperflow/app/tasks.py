"""Helper tasks of the interface's jobs: `python -m paperflow.app.tasks <task> ... --out-json F`, run by the worker in
the repository checkout (they import the pipeline's own modules).  Each task writes F = {"ok", "skipped", "message",
"ctx": {...context for later steps}, "details": {...}} and exits 0 (ok or skipped), 1 (failed) or 3 (blocked: a
person has to supply something).

    stage_paper  --source JSON                 copy an upload or a literature-pack paper into the job (zip: safe unpack)
    mineru       [--pdf P] [--have D] --dest D [--cmd C]   MinerU on a PDF; skipped when a MinerU output was given
    blindpack    --paper ID --mineru-dir D --dest D        the registered blind pack (runner/blindpack) when the policy
                                                           registers one; skipped otherwise
    read         --mineru-dir D --root R --backend B --model M [--paper ID] [--effort E] [--mock-fixture F]
                                                           paperflow.read: one extraction session, validation, score
    chained      --paper ID --paper-params F --dest D [--figure-sheet S]   the original cases from the extraction
                                                           (cli.chained_inputs): blocked while any state lacks inputs
    mock_card    --run-dir R --paper ID --dest F           the mock agent's script: the registered golden card
    mock_impl    --run-dir R --paper ID --dest F           the mock agent's script: the registered golden code tree
    plot         --run-dir R --paper ID --dest D           figures from the run's result packages only
    bundle       --run-dir R --job-out D --dest D          download zips and a plain-Chinese summary
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MAX_UNZIP = 400 * 1024 * 1024
EXIT_OK, EXIT_FAIL, EXIT_BLOCKED = 0, 1, 3


class TaskError(RuntimeError):
    def __init__(self, msg, code=EXIT_FAIL, details=None):
        super().__init__(msg)
        self.code, self.details = code, details or {}


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _jtext(doc) -> str:
    return json.dumps(doc, indent=1, ensure_ascii=False) + "\n"


# ============================================================================================ paper
def safe_unzip(zp: Path, dest: Path) -> None:
    with zipfile.ZipFile(zp) as z:
        total = 0
        for m in z.infolist():
            name = m.filename
            if name.startswith(("/", "\\")) or ".." in Path(name).parts or ":" in name:
                raise TaskError(f"压缩包中有不安全的路径：{name}")
            total += m.file_size
            if total > MAX_UNZIP:
                raise TaskError("压缩包解压后超过 400 MB")
        z.extractall(dest)


def find_mineru(d: Path):
    """The folder of a MinerU output under d: content_list.json (MinerU 4) preferred, else full.md / markdown.md."""
    for pat in ("content_list.json", "full.md", "markdown.md"):
        hits = sorted(p for p in d.rglob(pat) if "__MACOSX" not in p.parts)
        if hits:
            return hits[0].parent
    return None


def registered_match(content_list: Path) -> list:
    """Registered papers whose blind spec was written for exactly this content_list.json (sha256)."""
    out = []
    sha = sha256_file(content_list)
    for spec in sorted((REPO / "paperflow" / "repro" / "papers").glob("*/blind_spec.json")):
        try:
            want = (json.loads(spec.read_text(encoding="utf-8")).get("source") or {}).get("content_list_sha256")
        except ValueError:
            continue
        if want == sha:
            out.append(spec.parent.name)
    return out


def t_stage_paper(a) -> dict:
    src = json.loads(a.source)
    dest = Path(a.out_json).parent / "paper"
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    d = Path(src.get("dir") or "")
    if not d.is_dir():
        raise TaskError(f"找不到论文文件夹：{d}")
    pdf = None
    copied = []
    if src.get("kind") == "library":                  # literature pack paper: papers/<id>/{paper.pdf, mineru4, mineru}
        for sub in ("mineru4", "mineru"):
            if (d / sub).is_dir():
                shutil.copytree(d / sub, dest / sub)
                copied.append(sub)
                break
        if (d / "paper.pdf").is_file():
            shutil.copyfile(d / "paper.pdf", dest / "paper.pdf")
            pdf = dest / "paper.pdf"
    else:
        for f in sorted(d.iterdir()):
            if f.name == "meta.json" or f.name.startswith("."):
                continue
            if f.suffix.lower() == ".zip":
                safe_unzip(f, dest / f.stem)
                copied.append(f.name)
            elif f.suffix.lower() == ".pdf":
                shutil.copyfile(f, dest / f.name)
                pdf = dest / f.name
                copied.append(f.name)
            elif f.is_file():
                shutil.copyfile(f, dest / f.name)
                copied.append(f.name)
    md = find_mineru(dest)
    ctx = {"paper_dir": str(dest)}
    details = {"files": copied}
    if md is not None:
        ctx["mineru_dir"] = str(md)
        if (md / "content_list.json").is_file():
            details["content_list_sha256"] = sha256_file(md / "content_list.json")
            details["registered_match"] = registered_match(md / "content_list.json")
    if pdf is not None:
        ctx["pdf"] = str(pdf)
        details["pdf_sha256"] = sha256_file(pdf)
    if md is None and pdf is None:
        raise TaskError("没有找到 PDF 或 MinerU 解析结果（content_list.json / full.md）", details=details)
    msg = ("已有 MinerU 解析结果" if md is not None else "只有 PDF，需要 MinerU 解析") + \
        (f"；与已登记论文 {', '.join(details['registered_match'])} 的解析版本一致" if details.get("registered_match") else "")
    return {"ok": True, "message": msg, "ctx": ctx, "details": details}


def t_mineru(a) -> dict:
    if a.have:
        return {"ok": True, "skipped": True, "message": f"已有 MinerU 解析结果，跳过：{a.have}", "ctx": {}}
    if not a.pdf:
        raise TaskError("没有 PDF")
    exe = a.cmd or shutil.which("mineru")
    if not exe:
        raise TaskError("本机没有 MinerU（找不到 mineru 命令）。可以：1）上传 MinerU 解析结果（含 content_list.json 的 zip）"
                        "重新开始；2）在“设置”里填写 MinerU 命令后从此步重试（服务器 gpu-host 已装 MinerU）。",
                        code=EXIT_BLOCKED)
    out = Path(a.dest)
    out.mkdir(parents=True, exist_ok=True)
    p = subprocess.run([exe, "-p", a.pdf, "-o", str(out)], capture_output=True, text=True)
    sys.stdout.write(p.stdout[-4000:])
    sys.stderr.write(p.stderr[-4000:])
    if p.returncode != 0:
        raise TaskError(f"MinerU 退出码 {p.returncode}：{p.stderr.strip()[-400:]}")
    md = find_mineru(out)
    if md is None:
        raise TaskError("MinerU 运行结束，但没有找到 content_list.json / full.md")
    return {"ok": True, "message": f"MinerU 解析完成：{md}", "ctx": {"mineru_dir": str(md)}}


def policy(pid: str) -> dict:
    import yaml
    p = REPO / "paperflow" / "repro" / "papers" / pid / "policy.yaml"
    if not p.is_file():
        raise TaskError(f"论文 {pid} 没有已登记的论文包（{p}）")
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def t_blindpack(a) -> dict:
    pol = policy(a.paper)
    b = pol.get("blind_pack")
    if not (isinstance(b, dict) and b.get("spec")):
        return {"ok": True, "skipped": True, "message": "该论文的登记规则不要求遮蔽包（看过结果的运行）", "ctx": {}}
    from paperflow.repro.runner import blindpack as BP
    spec = BP.load_spec(REPO / "paperflow" / "repro" / "papers" / a.paper / b["spec"])
    import importlib
    tr = importlib.import_module(f"paperflow.repro.papers.{a.paper}.trusted")
    sealed = [r["value"] for r in tr.sealed_values()["results"] if isinstance(r.get("value"), (int, float))] \
        if hasattr(tr, "sealed_values") else []
    out = Path(a.dest) / f"{a.paper}_blind"
    if out.exists():
        shutil.rmtree(out)
    try:
        man = BP.build(Path(a.mineru_dir), spec, out, sealed=sealed)
    except BP.BlindError as e:
        raise TaskError(f"无法按登记的遮蔽清单生成遮蔽包：{e}。上传的 MinerU 解析版本必须与登记时一致"
                        f"（content_list.json sha256 {(spec.get('source') or {}).get('content_list_sha256', '')[:12]}…）")
    rs = man.get("residual_scan") or {}
    if rs.get("sealed_value_hits_unaccepted"):
        raise TaskError("遮蔽包里仍有未登记的结果数值，拒绝使用", details={"residual_scan": rs})
    return {"ok": True, "message": f"遮蔽包已生成：{man.get('counts')}", "ctx": {"blind_dir": str(out)},
            "details": {"counts": man.get("counts"), "exposures": [e.get("token") for e in man.get("exposures") or []],
                        "images_withheld": len(man.get("images_withheld") or [])}}


# ============================================================================================ extraction
def t_read(a) -> dict:
    from paperflow.read import run as RR
    from paperflow.read import task as RT
    build = RT.build_task(a.paper, mineru_dir=a.mineru_dir, root=a.root, label="ui")
    script = None
    if a.backend == "mock":
        if not a.mock_fixture:
            raise TaskError("模拟智能体没有登记的提取样例（只有 Liu 2016 有）")
        text = (REPO / a.mock_fixture).read_text(encoding="utf-8")
        script = [{"write": "out/paper_params.json", "text": text}, {"usage": {"input_tokens": 0, "output_tokens": 0}}]
    rec = RR.run_extraction(build, a.backend, a.model, a.effort, timeout_s=float(a.timeout), mock_script=script,
                            probe=(a.backend == "codex"))
    res = Path(build["result"])
    pp = res / "paper_params.json"
    if not pp.is_file():
        raise TaskError(f"智能体没有写出 paper_params.json（状态 {rec.get('status')}）", details={"record": str(res)})
    doc = json.loads(pp.read_text(encoding="utf-8"))
    from . import views as V
    missing = V.extraction_missing(doc)
    details = {"read_run": build["run_dir"], "validation": rec.get("validation"), "missing": missing,
               "status": rec.get("status"), "usage": rec.get("usage")}
    try:
        from paperflow.repro import cli as RC
        if a.paper in RC.GOLD_REFERENCES:
            from paperflow.read import score as SC
            sc = SC.score(doc, RC.gold_reference(a.paper))
            (res / "score.json").write_text(_jtext(sc), encoding="utf-8")
            details["score"] = {k: sc.get(k) for k in ("gate", "summary", "recall", "precision", "n_items")
                                if k in sc}
    except Exception as e:  # noqa: BLE001 - the score is informative only
        details["score_error"] = f"{type(e).__name__}: {e}"[:300]
    v = rec.get("validation") or {}
    msg = (f"参数表已写出：校验 {v.get('n_errors', '?')} 个错误、{v.get('n_warnings', '?')} 个警告，"
           f"{v.get('n_missing', len(missing))} 项缺失")
    return {"ok": True, "message": msg, "ctx": {"paper_params": str(pp), "read_run": build["run_dir"]},
            "details": details}


def t_chained(a) -> dict:
    """Assemble the original cases from the extraction exactly as `build --inputs s8:` does (paperflow.repro.cli
    .chained_inputs: the S8 table, the registered A0 start entries, an optional person-confirmed figure sheet), without
    building a run: the missing items of each original state are listed, and the task is blocked while any state is
    incomplete.  (The CLI's chained build is not used directly: on 2026-11-07 it fails while writing
    params.canonical.json, whose result rows carry Python sets; reported, not changed on this branch.)"""
    from paperflow.repro import cli as RC
    from paperflow.repro.inputs import figure_sheet as FS
    from paperflow.repro.inputs import ledger as LG
    pp = json.loads(Path(a.paper_params).read_text(encoding="utf-8"))
    sheet = json.loads(Path(a.figure_sheet).read_text(encoding="utf-8")) if a.figure_sheet else None
    if sheet is not None:
        errs = FS.check(sheet)
        if errs:
            raise TaskError(f"图读数表没有通过检查：{errs[:5]}", code=EXIT_BLOCKED, details={"sheet_errors": errs})
    try:
        b, blockers = RC.chained_inputs(a.paper, pp, RC.pack_of(a.paper), figure_sheet=sheet,
                                        sheet_path=a.figure_sheet, allow_dev=False)
    except FS.SheetError as e:
        raise TaskError(f"图读数表被拒绝：{e}", code=EXIT_BLOCKED)
    dest = Path(a.dest)
    dest.mkdir(parents=True, exist_ok=True)
    led = dict(b["ledger"], approved=None)
    (dest / "ledger_draft.json").write_text(_jtext(led), encoding="utf-8")
    info = b.get("info") or {}
    pol = policy(a.paper)
    originals = [s["id"] for s in pol.get("states") or [] if s.get("kind") == "original"]
    states = [{"工况": st, "可以组装": st in (b.get("cases") or {}), "缺少": "; ".join(map(str, (b.get("incomplete") or {})
                                                                                   .get(st, [])))[:1500]}
              for st in originals]
    details = {"ledger_draft": str(dest / "ledger_draft.json"), "states": states,
               "ledger_check": LG.check(led), "s8_holes": info.get("s8_holes"), "figure_holes": info.get("figure_holes"),
               "figure_holes_open": info.get("figure_holes_open"), "holes": info.get("holes"),
               "n_results_ignored": info.get("n_results_ignored"), "a0_registered": info.get("a0_registered"),
               "blockers": blockers, "figure_sheet": a.figure_sheet}
    inc = b.get("incomplete") or {}
    if inc or blockers:
        raise TaskError(f"按提取结果，{len(inc)}/{len(originals)} 个原算例工况缺少输入"
                        f"（参数缺失 {len(info.get('holes') or [])} 项，其中需从图上读取 "
                        f"{len(info.get('figure_holes_open') or [])} 项）：平台不用默认值补，等待处理",
                        code=EXIT_BLOCKED, details=details)
    return {"ok": True, "message": "所有原算例工况都可以由提取结果组装", "ctx": {}, "details": details}


# ============================================================================================ mock agent
def golden_dir(pid: str) -> Path:
    from .plans import GOLDEN
    if pid not in GOLDEN:
        raise TaskError(f"模拟智能体没有 {pid} 的金标准样例")
    return REPO / "paperflow" / "repro" / "tests" / "fixtures" / "candidates" / GOLDEN[pid]


def t_mock_card(a) -> dict:
    rd = Path(a.run_dir)
    bj = json.loads((rd / "logs" / "build.json").read_text(encoding="utf-8"))
    card = json.loads((golden_dir(a.paper) / "method_card.approved.json").read_text(encoding="utf-8"))
    card["inputs"] = {"markdown_sha256": bj["markdown_sha256"], "params_sha256": bj["params_sha256"]}
    text = json.dumps(card, indent=1, ensure_ascii=False) + "\n"
    script = [{"write": "out/method_card.json", "text": text}, {"say": "mock: registered golden card replayed"},
              {"usage": {"input_tokens": 0, "output_tokens": 0}}]
    Path(a.dest).parent.mkdir(parents=True, exist_ok=True)
    Path(a.dest).write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "message": f"模拟方法卡脚本：{golden_dir(a.paper).name}", "ctx": {}}


def t_mock_impl(a) -> dict:
    rd = Path(a.run_dir)
    approved = rd / "work" / "inputs" / "method_card.approved.json"
    card_p = approved if approved.is_file() else rd / "work" / "out" / "method_card.json"
    csha = hashlib.sha256(card_p.read_bytes()).hexdigest()
    tree = golden_dir(a.paper) / "tree"
    files = []
    for q in sorted(tree.rglob("*")):
        if q.is_file() and "__pycache__" not in q.parts:
            t = q.read_text(encoding="utf-8")
            if q.name == "method.yaml":
                t = "\n".join(("card_sha256: " + csha) if ln.startswith("card_sha256:") else ln
                              for ln in t.splitlines()) + "\n"
            files.append({"write": f"methods/{a.paper}/{q.relative_to(tree).as_posix()}", "text": t})
    script = files + [{"say": "mock: registered golden code tree replayed"},
                      {"usage": {"input_tokens": 0, "output_tokens": 0}}]
    Path(a.dest).parent.mkdir(parents=True, exist_ok=True)
    Path(a.dest).write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "message": f"模拟代码脚本：{len(files)} 个文件（{tree.parent.name}）", "ctx": {}}


# ============================================================================================ figures
def read_long_csv(p: Path) -> list:
    import csv
    with open(p, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def convergence_figure(pkg: Path, out: Path) -> dict:
    """Residual per iteration of one package (convergence_history.csv only), log scale, with a provenance sidecar."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    rows = read_long_csv(pkg / "convergence_history.csv")
    series = {}
    for r in rows:
        try:
            v = float(r["value"])
        except (TypeError, ValueError):
            continue
        k = f"{r['carrier']}:{r['quantity']} [{r['unit']}]" + (f" stage {r['stage']}" if r.get("stage") not in
                                                              (None, "", "1") else "")
        series.setdefault(k, []).append((int(float(r["iteration"])), abs(v)))
    fig, ax = plt.subplots(figsize=(6.4, 3.8), dpi=150)
    for k, pts in sorted(series.items()):
        pts.sort()
        ys = [max(y, 1e-16) for _, y in pts]
        ax.semilogy([x for x, _ in pts], ys, marker="o", ms=3, lw=1, label=k)
    ax.set_xlabel("iteration")
    ax.set_ylabel("|residual|")
    ax.set_title(f"convergence history: {pkg.name}")
    ax.grid(True, which="both", alpha=0.3)
    ax.legend(fontsize=6, loc="best")
    fig.tight_layout()
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out.with_suffix(".png"))
    fig.savefig(out.with_suffix(".pdf"))
    plt.close(fig)
    prov = {"figure": out.name, "drawn_from": {"package": pkg.name, "file": "convergence_history.csv",
                                               "sha256": sha256_file(pkg / "convergence_history.csv"),
                                               "package_json_sha256": sha256_file(pkg / "package.json")},
            "series": sorted(series), "note": "values from the result package only (no paper numbers)"}
    out.with_suffix(".provenance.json").write_text(_jtext(prov), encoding="utf-8")
    return {"figure": out.with_suffix(".png").name, "series": len(series)}


def t_plot(a) -> dict:
    rd, dest = Path(a.run_dir), Path(a.dest)
    pk_root = rd / "result" / "packages"
    pkgs = sorted(p.parent for p in pk_root.glob("*/package.json"))
    if not pkgs:
        raise TaskError("运行目录里没有结果包（先完成导出）")
    dest.mkdir(parents=True, exist_ok=True)
    drawn, notdrawn = [], []
    for pkg in pkgs:
        if (pkg / "convergence_history.csv").is_file():
            try:
                drawn.append(convergence_figure(pkg, dest / f"convergence_{pkg.name}"))
            except ImportError as e:
                notdrawn.append({"figure": f"convergence_{pkg.name}", "reason": f"matplotlib 不可用：{e}"})
    spec = REPO / "paperflow" / "plot" / "examples" / a.paper / f"{a.paper}.figspec.json"
    main = pk_root / "main" if (pk_root / "main" / "package.json").is_file() else pk_root / "integrated"
    pkg_args = ["--package", f"main={main}"]
    if main.name != "integrated" and (pk_root / "integrated" / "package.json").is_file():
        pkg_args += ["--package", f"integrated={pk_root / 'integrated'}"]
    if spec.is_file() and (main / "package.json").is_file():
        figs = [f.get("figure_id") for f in json.loads(spec.read_text(encoding="utf-8")).get("figures") or []]
        for fid in figs:
            p = subprocess.run([sys.executable, "-B", "-m", "paperflow.plot", "render", str(spec), *pkg_args,
                                "--out", str(dest / "paper_style"), "--figure", fid,
                                "--formats", "png,pdf"], cwd=str(REPO), capture_output=True, text=True)
            if p.returncode == 0:
                drawn.append({"figure": f"paper_style/{fid}.png", "spec": spec.name})
            else:
                why = {3: "结果包缺少该图需要的量（MissingQuantity，未作图）", 4: "结果包有问题", 5: "作图错误",
                       2: "图形规格或绑定无效"}.get(p.returncode, f"退出码 {p.returncode}")
                notdrawn.append({"figure": fid, "reason": why, "detail": (p.stderr or p.stdout).strip()[-300:]})
    return {"ok": True, "message": f"已作 {len(drawn)} 张图，{len(notdrawn)} 张未作（原因见明细）", "ctx": {"figures": str(dest)},
            "details": {"drawn": drawn, "not_drawn": notdrawn}}


# ============================================================================================ bundle
def zip_dir(src: Path, zp: Path, arc_prefix: str = "") -> int:
    n = 0
    zp.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(src.rglob("*")):
            if f.is_file():
                z.write(f, arc_prefix + f.relative_to(src).as_posix())
                n += 1
    return n


def t_bundle(a) -> dict:
    from . import views as V
    rd, out, dest = Path(a.run_dir), Path(a.job_out), Path(a.dest)
    dest.mkdir(parents=True, exist_ok=True)
    made = {}
    if (rd / "result" / "packages").is_dir():
        made["packages.zip"] = zip_dir(rd / "result" / "packages", dest / "packages.zip", "packages/")
    if (out / "figures").is_dir():
        made["figures.zip"] = zip_dir(out / "figures", dest / "figures.zip", "figures/")
    rep = rd / "result" / "report.json"
    summary = V.summary_markdown(rd)
    (dest / "summary_zh.md").write_text(summary, encoding="utf-8")
    with zipfile.ZipFile(dest / "report_bundle.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("summary_zh.md", summary)
        for rel in ("result/report.json", "result/verdict.json", "result/ies134/verdict.json", "result/selected.json",
                    "result/status_history.jsonl", "result/g4_decision.json", "contract/ledger_A0.approved.json",
                    "logs/build.json", "result/packages/index.json"):
            if (rd / rel).is_file():
                z.write(rd / rel, rel)
        for rel in ("figures",):
            if (out / rel).is_dir():
                for f in sorted((out / rel).rglob("*")):
                    if f.is_file():
                        z.write(f, f"{rel}/{f.relative_to(out / rel).as_posix()}")
    made["report_bundle.zip"] = 1
    if rep.is_file():
        shutil.copyfile(rep, dest / "report.json")
    return {"ok": True, "message": f"下载文件已生成：{', '.join(sorted(made))}", "ctx": {"downloads": str(dest)},
            "details": made}


TASKS = {"stage_paper": t_stage_paper, "mineru": t_mineru, "blindpack": t_blindpack, "read": t_read,
         "chained": t_chained,
         "mock_card": t_mock_card, "mock_impl": t_mock_impl, "plot": t_plot, "bundle": t_bundle}


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m paperflow.app.tasks")
    ap.add_argument("task", choices=sorted(TASKS))
    for opt in ("--source", "--pdf", "--have", "--dest", "--cmd", "--paper", "--mineru-dir", "--root", "--backend",
                "--model", "--effort", "--mock-fixture", "--run-dir", "--job-out", "--paper-params",
                "--figure-sheet"):
        ap.add_argument(opt, default=None)
    ap.add_argument("--timeout", default="1800")
    ap.add_argument("--out-json", required=True)
    return ap


def main(argv=None) -> int:
    a = parser().parse_args(argv)
    try:
        res = TASKS[a.task](a)
        code = EXIT_OK
    except TaskError as e:
        res, code = {"ok": False, "message": str(e), "details": e.details}, e.code
    except Exception as e:  # noqa: BLE001 - every failure is reported in the step record
        import traceback
        traceback.print_exc()
        res, code = {"ok": False, "message": f"{type(e).__name__}: {e}"[:1500]}, EXIT_FAIL
    res.setdefault("skipped", False)
    res.setdefault("ctx", {})
    Path(a.out_json).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out_json).write_text(_jtext(res), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False)[:4000])
    return code


if __name__ == "__main__":
    raise SystemExit(main())
