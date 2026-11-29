"""Task builder: a fresh sandbox for one paper, outside the repository, holding only the paper and the task.

Layout of one run (default root ~/.cache/ai4r/paperflow/runs, or $AI4R_PAPERFLOW_ROOT):

    <run>/work/              the agent's workdir (the only directory it may read or write besides tool installs)
        TASK.md              task text (paperflow/read/task_text.md with the paper's citation)
        paper/full.md        MinerU markdown, verbatim
        paper/pages.md       paginated rendering of MinerU's content_list.json (mineru.render_pages)
        paper/images/        MinerU images, when the MinerU output has them
        schema/              paper_params.v1.schema.json, units.v1.json
        tools/validate.py    the deterministic validator (same file as paperflow/read/validate.py)
        out/                 where the agent writes paper_params.json
    <run>/paper/             pristine copy of full.md / pages.md: the harness validates against this, not work/
    <run>/logs/              agent stdout/stderr, sandbox manifest (denied to the agent)
    <run>/result/            extraction copy, validation, score, audit, run record (denied to the agent)

The curated benchmark data (cases/benchmarks/**) never enters work/: the builder refuses a root inside the
repository and checks, after building, that no file in work/ equals any file under cases/benchmarks/ and that no
text file contains a benchmark marker (the fixed markers plus markers derived from every benchmark file: its
distinctive file and directory names and its case, format, trap and gate ids).

The task text is frozen: task_text.sha256 pins task_text.md, and build_task refuses to build when they differ.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from . import mineru

HERE = Path(__file__).resolve().parent
REPO_DIR = HERE.parent.parent
SCHEMA_DIR = HERE / "schema"
TASK_TEXT = HERE / "task_text.md"
TASK_TEXT_SHA = HERE / "task_text.sha256"
# the frozen checker and scorer: code.sha256 pins validate.py, score.py and references.py (a run record says whether
# they were the frozen ones); a change needs a new freeze (and the runs scored before it are re-scored)
CODE_SHA = HERE / "code.sha256"
FROZEN_CODE = {"validator": "validate.py", "scorer": "score.py", "references": "references.py"}
DEFAULT_PACK = Path(os.environ.get("AI4R_LITERATURE_PACK") or REPO_DIR.parent / "literature_pack")
PUBLIC_MANIFEST = HERE.parent / "literature" / "manifest_public.json"
BENCHMARK_DIR = REPO_DIR / "cases" / "benchmarks"
# strings that occur in the curated benchmark files and the harness, never in a paper
BENCHMARK_MARKERS = ("ai4r-s6-benchmark-case", "barry_liu2016_paper", "cases/benchmarks", "lambda_W_mK",
                     "heat_to_power_ratio_cm_dimless", "BARRY-C-", "BARRY-A-", "BARRY-R-", "s6_xval",
                     "policy_v1", "policy_v2", "data_traps")
TASK_BUILDER_VERSION = "paperflow-read-task/2"
_MARKER_KEYS = ("case_id", "format", "trap_id", "gate_ids", "reference")


def default_root() -> Path:
    return Path(os.environ.get("AI4R_PAPERFLOW_ROOT") or Path.home() / ".cache" / "ai4r" / "paperflow" / "runs")


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def tree_hashes(d: Path) -> dict:
    d = Path(d)
    return {p.relative_to(d).as_posix(): sha256(p) for p in sorted(d.rglob("*")) if p.is_file() and not p.is_symlink()}


def _inside(p: Path, parent: Path) -> bool:
    p, parent = Path(p).resolve(), Path(parent).resolve()
    return p == parent or parent in p.parents


def paper_meta(short_id: str | None, manifest: Path = PUBLIC_MANIFEST) -> dict:
    """Public bibliographic record (no Zotero keys, no paths) from manifest_public.json, or {}."""
    if not short_id or not Path(manifest).is_file():
        return {}
    d = json.loads(Path(manifest).read_text(encoding="utf-8"))
    for p in d.get("papers") or d.get("items") or []:
        if p.get("short_id") == short_id:
            keep = ("short_id", "citation", "title", "authors", "year", "venue", "volume", "issue", "pages", "doi")
            return {k: p.get(k) for k in keep if k in p}
    return {}


def resolve_mineru(short_id: str | None = None, mineru_dir=None, mineru_zip=None, pack: Path = DEFAULT_PACK,
                   scratch: Path | None = None) -> Path:
    """The MinerU folder of a paper: explicit dir, a cache zip (unpacked into scratch) or the literature pack."""
    if mineru_dir:
        return Path(mineru_dir)
    if mineru_zip:
        dest = Path(scratch or tempfile.mkdtemp(prefix="paperflow_mineru_"))
        return mineru.unpack_zip(Path(mineru_zip), dest)
    if short_id:
        d = Path(pack) / "papers" / short_id / "mineru"
        if (d / "full.md").is_file():
            return d
        raise FileNotFoundError(f"literature pack has no MinerU output for {short_id} ({d})")
    raise ValueError("give short_id, mineru_dir or mineru_zip")


def citation_of(meta: dict) -> str:
    if meta.get("citation"):
        return str(meta["citation"])
    au = meta.get("authors") or []
    au = ", ".join(au[:4]) + (" et al." if len(au) > 4 else "")
    bits = [au, f"\"{meta.get('title', '')}\"", meta.get("venue"), meta.get("volume"), f"({meta.get('year')})"
            if meta.get("year") else None, meta.get("pages"), f"doi:{meta['doi']}" if meta.get("doi") else None]
    return ", ".join(str(b) for b in bits if b) or "(see paper/full.md)"


def frozen_task_sha() -> str | None:
    return TASK_TEXT_SHA.read_text(encoding="utf-8").split()[0] if TASK_TEXT_SHA.is_file() else None


def check_frozen() -> str:
    """sha256 of task_text.md; RuntimeError if it differs from the frozen task_text.sha256."""
    now, frozen = sha256(TASK_TEXT), frozen_task_sha()
    if frozen != now:
        raise RuntimeError(f"task_text.md (sha256 {now}) differs from the frozen task_text.sha256 ({frozen}): the "
                           "task text is frozen; a change needs a new freeze and a new pilot")
    return now


def frozen_code() -> dict:
    """{validator|scorer|references: sha256} from code.sha256 (empty when absent)."""
    if not CODE_SHA.is_file():
        return {}
    by_name = {}
    for line in CODE_SHA.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) == 2:
            by_name[parts[1]] = parts[0]
    return {k: by_name.get(f) for k, f in FROZEN_CODE.items() if by_name.get(f)}


def code_frozen(code: dict | None = None) -> bool:
    """True when validate.py, score.py and references.py are the files pinned in code.sha256."""
    code = code or code_hashes()
    fz = frozen_code()
    return bool(fz) and all(code.get(f"{k}_sha256") == fz.get(k) for k in FROZEN_CODE)


def code_hashes() -> dict:
    """sha256 of the files that define a run's task, checks and scores (recorded in every run record)."""
    files = {"task_text": TASK_TEXT, "validator": HERE / "validate.py", "scorer": HERE / "score.py",
             "references": HERE / "references.py", "mineru_renderer": HERE / "mineru.py",
             "schema": SCHEMA_DIR / "paper_params.v1.schema.json", "units": SCHEMA_DIR / "units.v1.json"}
    out = {f"{k}_sha256": sha256(v) for k, v in files.items() if v.is_file()}
    out["task_text_frozen_sha256"] = frozen_task_sha()
    out.update({f"{k}_frozen_sha256": v for k, v in frozen_code().items()})
    out["mineru_render_version"] = mineru.RENDER_VERSION
    return out


def render_task(meta: dict, has_images: bool) -> str:
    txt = TASK_TEXT.read_text(encoding="utf-8")
    images = ("- `paper/images/`: the MinerU images of figures and tables (values read from them are candidates)."
              if has_images else "- No figure images are available (MinerU output without images).")
    return txt.format(citation=citation_of(meta), images_line=images)


def new_run_id(short_id: str | None, label: str = "") -> str:
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return "_".join(x for x in (short_id or "paper", label, ts, os.urandom(2).hex()) if x)


def benchmark_files(bench: Path = BENCHMARK_DIR) -> list:
    """Every file under cases/benchmarks/ (no fixed list)."""
    return [p for p in sorted(Path(bench).rglob("*")) if p.is_file()] if Path(bench).is_dir() else []


def benchmark_hashes(bench: Path = BENCHMARK_DIR) -> dict:
    return {sha256(p): p.relative_to(bench).as_posix() for p in benchmark_files(bench)}


def _distinctive(s: str) -> bool:
    return (len(s) >= 6 and (bool(re.search(r"[_\d]", s)) or s.count("-") >= 2) and bool(re.search(r"[A-Za-z]", s))
            and not re.search(r"\s", s))


def benchmark_markers(bench: Path = BENCHMARK_DIR) -> list:
    """The fixed markers plus, from every benchmark file, its distinctive directory and file names (with an
    underscore or a digit: 'barry_liu2016', 'wgu101_gs1', not 'synthetic') and the ids its JSON declares."""
    out = list(BENCHMARK_MARKERS)
    for p in benchmark_files(bench):
        for name in {p.stem, p.parent.name}:
            if _distinctive(name) and name not in out and p.parent != Path(bench):
                out.append(name)
        if p.suffix == ".json" and p.stat().st_size < 5_000_000:
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
            for v in _json_ids(d):
                if _distinctive(v) and v not in out:
                    out.append(v)
    return out


def _json_ids(d, depth: int = 0):
    if depth > 6:
        return
    if isinstance(d, dict):
        for k, v in d.items():
            if k in _MARKER_KEYS:
                for x in (v if isinstance(v, list) else [v]):
                    if isinstance(x, str):
                        yield x
            elif isinstance(v, (dict, list)):
                yield from _json_ids(v, depth + 1)
    elif isinstance(d, list):
        for v in d[:2000]:
            yield from _json_ids(v, depth + 1)


def leak_check(work: Path, bench: Path = BENCHMARK_DIR, markers=None) -> dict:
    """No file equal to any file under cases/benchmarks/ and no benchmark marker in the sandbox."""
    markers = benchmark_markers(bench) if markers is None else markers
    bh = benchmark_hashes(bench)
    same, hits = [], []
    for p in sorted(Path(work).rglob("*")):
        if not p.is_file():
            continue
        h = sha256(p)
        if h in bh:
            same.append((p.relative_to(work).as_posix(), bh[h]))
        if p.suffix in (".md", ".json", ".txt", ".py", ".csv"):
            t = p.read_text(encoding="utf-8", errors="replace")
            for m in markers:
                if m in t:
                    hits.append((p.relative_to(work).as_posix(), m))
    return {"ok": not same and not hits, "benchmark_files_compared": len(bh), "identical_files": same,
            "marker_hits": hits, "markers": list(markers)}


def build_task(short_id: str | None = None, *, mineru_dir=None, mineru_zip=None, root=None, run_id: str | None = None,
               label: str = "", meta: dict | None = None, pack: Path = DEFAULT_PACK) -> dict:
    """Create <root>/<run_id>/{work,paper,logs,result}; returns the build record (also in logs/build.json)."""
    root = Path(root or default_root()).expanduser()
    if _inside(root, REPO_DIR):
        raise ValueError(f"sandbox root {root} is inside the repository {REPO_DIR}")
    task_sha = check_frozen()
    rid = run_id or new_run_id(short_id, label)
    run = root / rid
    if run.exists():
        raise FileExistsError(f"{run} exists: a task sandbox is always fresh")
    work, pristine, logs, result = run / "work", run / "paper", run / "logs", run / "result"
    for d in (work / "out", work / "schema", work / "tools", pristine, logs, result):
        d.mkdir(parents=True)
    src = resolve_mineru(short_id, mineru_dir, mineru_zip, pack, scratch=logs / "mineru_unpacked")
    made = mineru.write_paper_files(src, work / "paper")
    for f in ("full.md", "pages.md"):
        if (work / "paper" / f).is_file():
            shutil.copyfile(work / "paper" / f, pristine / f)
    if (logs / "mineru_unpacked").exists():
        shutil.rmtree(logs / "mineru_unpacked")
    for f in ("paper_params.v1.schema.json", "units.v1.json"):
        shutil.copyfile(SCHEMA_DIR / f, work / "schema" / f)
    shutil.copyfile(HERE / "validate.py", work / "tools" / "validate.py")
    m = meta if meta is not None else paper_meta(short_id)
    (work / "TASK.md").write_text(render_task(m, "images/" in made), encoding="utf-8")
    leak = leak_check(work)
    if not leak["ok"]:
        raise RuntimeError(f"sandbox leak check failed: {leak}")
    rec = {"builder": TASK_BUILDER_VERSION, "run_id": rid, "run_dir": str(run), "work": str(work),
           "paper_pristine": str(pristine), "logs": str(logs), "result": str(result), "short_id": short_id,
           "paper_meta": m, "paper_files": made, "mineru_source": _describe_source(src),
           "sandbox_files": tree_hashes(work), "pristine_files": tree_hashes(pristine), "leak_check": leak,
           "task_text_sha256": task_sha, "code": code_hashes(),
           "created_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
    (logs / "build.json").write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")
    return rec


def _describe_source(src: Path) -> str:
    """Where the MinerU text came from, without home-directory details."""
    s = str(Path(src).resolve())
    home = str(Path.home())
    return "~" + s[len(home):] if s.startswith(home) else s


def task_prompt() -> str:
    return ("You are working in an isolated directory that holds one paper and a task. Read TASK.md in the current "
            "directory and follow it exactly: write out/paper_params.json and check it with "
            "`python3 tools/validate.py out/paper_params.json --paper-dir paper` until it prints OK. Use only the "
            "files in this directory.")
