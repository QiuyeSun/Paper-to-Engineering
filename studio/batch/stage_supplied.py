"""Turn the curated reproduction assets (literature_pack/reproduction_assets_*/paper_index.json) into
src/supplied/ folders for batch papers, with MANIFEST.json and a per-file tier policy:

  case_data, benchmark_dependency, mixed_supplement   visible from the blind tier (prep may still hide result
                                                      tables, and files holding >= 2 target values are withheld)
  reference_results                                   withheld until tier B (target-visible)
  author_code                                         withheld until tier C (supplemented conditions)
  mixed_code_data / author_input_code archives        unpacked; code files and result-looking paths are
                                                      withheld (code -> C, results -> B); input data stay visible

Archives are unpacked with the Studio upload limits (studio/web/uploads.py); PDFs get a pdftotext copy (.txt)
next to them so agents and the leak check can read them.  Nothing is executed.  AI4R_SUPPLIED_MAX_MB raises the
unpacked-size limit (default 200 MB) for one large public dataset.
Usage: python3 -I stage_supplied.py ASSET_DIR OUT_DIR KEY [KEY ...]     -> OUT_DIR/<KEY>/supplied/
"""
import json, os, re, shutil, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "web"))
import uploads  # noqa: E402

CODE_EXT = {".py", ".jl", ".ipynb", ".mo", ".java", ".cpp", ".c", ".h", ".r", ".gms", ".mod", ".run", ".sh", ".bat",
            ".js", ".ts", ".f90", ".f", ".cs", ".toml", ".cfg", ".mos", ".fmu", ".slx", ".mdl", ".p"}
RESULT_RE = re.compile(r"(^|[/_\-. ])(results?|outputs?|solutions?|sol|solved|out)([/_\-. ]|$)", re.I)
ROLE_TIER = {"reference_results": "B", "author_code": "C"}
LIMITS = dict(uploads.LIMITS, max_unpacked_mb=int(os.environ.get("AI4R_SUPPLIED_MAX_MB", 200)), max_member_mb=150,
              max_members=int(os.environ.get("AI4R_SUPPLIED_MAX_MEMBERS", uploads.LIMITS["max_members"])))


NUM_ROW = re.compile(r"^[\s\[\]{};,]*[-+]?(\d|\.\d)[\deE.+\-\s,;\t\[\]{}]*(%.*)?$")
CTRL = re.compile(r"^\s*(for|while|if|elseif|switch|try|parfor)\b|\b(fsolve|fmincon|linprog|quadprog|sdpvar|optimize|"
                  r"cplex|gurobi|runpf|runopf|ipopt|fprintf|disp|plot|figure)\s*\(", re.I)


def m_is_data(p: Path) -> bool:
    """MATLAB .m counts as data when it is a table: most code lines are numeric matrix rows, and there is no control
    flow or solver call (MATPOWER-style case files, load/wind profiles).  Everything else is author code."""
    try:
        lines = p.read_text(errors="ignore").splitlines()
    except Exception:
        return False
    code = [l for l in lines if l.strip() and not l.strip().startswith("%")]
    if not code:
        return False
    if any(CTRL.search(l) for l in code):
        return False
    num = sum(1 for l in code if NUM_ROW.match(l))
    return num >= 0.6 * len(code)


def classify(rel: str, f: Path):
    """tier at which a member of a mixed archive becomes visible: None (blind), 'B' or 'C'."""
    ext = f.suffix.lower()
    if ext == ".m":
        return None if m_is_data(f) else "C"
    if ext in CODE_EXT:
        return "C"
    if RESULT_RE.search(rel):
        return "B"
    return None


def pdf_text(pdf: Path):
    try:
        subprocess.run(["pdftotext", "-layout", str(pdf), str(pdf.with_suffix(".txt"))], check=True,
                       capture_output=True, timeout=300)
        return pdf.with_suffix(".txt").name
    except Exception:
        return None


def stage(asset_dir: Path, paper: dict, out: Path):
    sup = out / "supplied"
    if sup.exists():
        shutil.rmtree(sup)
    sup.mkdir(parents=True)
    files, withhold = [], []
    for a in paper.get("assets", []):
        src = asset_dir / a["path"]
        if not src.is_file():
            continue
        role = a.get("role") or "case_data"
        rdir = sup / role
        rdir.mkdir(exist_ok=True)
        name = uploads.safe_name(a.get("filename") or src.name)
        entry = {"name": name, "role": role, "source": a.get("source"), "sha256": a.get("sha256"), "size": src.stat().st_size}
        if uploads.suffix(name) in uploads.ARCHIVE_SUFFIXES:
            dest = rdir / re.sub(r"(\.tar)?\.[A-Za-z0-9]+$", "", name)
            try:
                members, skipped = uploads.extract_archive(src.read_bytes(), name, dest, uploads._Budget(LIMITS))
            except uploads.UploadError as e:
                entry["error"] = str(e)
                files.append(entry)
                continue
            entry.update(path=dest.relative_to(sup).as_posix(), members=len(members), skipped=len(skipped))
            for f in sorted(p for p in dest.rglob("*") if p.is_file()):
                rel = f.relative_to(sup).as_posix()
                if f.suffix.lower() == ".pdf":
                    pdf_text(f)
                t = ROLE_TIER.get(role) or (classify(rel, f) if role in ("mixed_code_data", "author_input_code") else None)
                if t:
                    withhold.append({"path": rel, "from_tier": t, "why": f"{role}: {'author code' if t == 'C' else 'results'}"})
            for f in sorted(p for p in dest.rglob("*.txt") if p.with_suffix(".pdf").exists()):
                rel = f.relative_to(sup).as_posix()
                tier = next((w["from_tier"] for w in withhold if w["path"] == f.with_suffix(".pdf").relative_to(sup).as_posix()), None)
                if tier:
                    withhold.append({"path": rel, "from_tier": tier, "why": f"{role}: text of withheld PDF"})
        else:
            dst = uploads.uniq(rdir, name)
            shutil.copy2(src, dst)
            rel = dst.relative_to(sup).as_posix()
            entry["path"] = rel
            if dst.suffix.lower() == ".pdf":
                entry["text"] = pdf_text(dst)
            t = ROLE_TIER.get(role) or (classify(rel, dst) if role in ("mixed_code_data", "author_input_code") else None)
            if t:
                withhold.append({"path": rel, "from_tier": t, "why": f"{role}"})
                if entry.get("text"):
                    withhold.append({"path": dst.with_suffix(".txt").relative_to(sup).as_posix(), "from_tier": t, "why": f"{role}: text"})
        files.append(entry)
    man = {"source": "literature_pack/" + asset_dir.name + "/paper_index.json", "paper": paper.get("paper"),
           "notes": paper.get("notes"), "blind_input_policy": paper.get("blind_input_policy"),
           "files": files, "withhold": withhold,
           "roles_zh": {"case_data": "算例输入", "benchmark_dependency": "依赖的公开基准", "mixed_supplement": "补充材料（可能含结果，prep 核对）",
                        "reference_results": "论文结果/参考解（B 层起提供）", "author_code": "作者代码（C 层起提供）",
                        "mixed_code_data": "作者代码与数据混合包（代码 C 层起，数据盲复现即可用）",
                        "author_input_code": "作者输入脚本（代码 C 层起，数据文件可用）"}}
    (sup / "MANIFEST.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    n = sum(1 for p in sup.rglob("*") if p.is_file()) - 1
    return n, len(withhold)


def main():
    asset_dir, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    keys = sys.argv[3:]
    idx = json.loads((asset_dir / "paper_index.json").read_text(encoding="utf-8"))
    by = {p.get("zotero_key"): p for p in idx["papers"] if p.get("zotero_key")}
    for k in keys:
        if k not in by or not by[k].get("assets"):
            print(k, "no assets"); continue
        n, w = stage(asset_dir, by[k], out / k)
        print(k, by[k]["paper"], f"{n} files, {w} withheld until a later tier")


if __name__ == "__main__":
    main()
