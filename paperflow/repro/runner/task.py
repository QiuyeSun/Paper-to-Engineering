"""R1 BUILD: one fresh sandbox per paper run, outside the repository, holding only what the next session may read.

Layout of one run (root $AI4R_REPRO_ROOT, default ~/.cache/ai4r/paperflow/repro; a root inside the repository is
refused, as paperflow.read.task.build_task does):

    <run>/work/          the agent's workdir, the only directory a session may read or write (plus the interpreter)
        paper/full.md, paper/pages.md, paper/images/   the paper (MinerU text; redacted when policy.redact is true)
        inputs/params.canonical.json   the canonical parameter table without printed results
        inputs/cases/*.json            original ai4r-s9-case documents
        inputs/jobs/*.json             the original matrix entries as the harness will run them (impl stage)
        inputs/method_card.approved.json, inputs/ledger_A0.json        (impl stage, after the human approvals)
        inputs/needs.json, inputs/ledger_draft.json, inputs/bundle/    (fills stage)
        kit/                           the trusted kit (paperflow.repro.kit.stage_kit; SHA256SUMS), with the
                                       evaluator's trusted root for dev_check in kit/trusted_root/
                                       (paperflow/repro/{api,problems} and iescore/iescore/<the import closure of
                                       problems.carriers>; runner/trusted_kit.py)
        tools/bin/python, python3      shims of the pinned interpreter (runner/interp.pinned(); first on the
                                       agent's PATH; written by the session and the probe)
        tools/validate_fills.py        launcher of the fills validator of session B, tools/fills_validator.py
                                       (WP3's inputs/validate_fills.py, else the schema-level runner/fills_check.py)
        tasks/<label>.txt              the rendered frozen prompt of every session (repair points at tasks/impl.txt)
        feedback/r<k>.json             the dev-judge feedback of repair round k
        feedback/card_r<k>.json        the reviewer's feedback of card repair round k (runner/card_review.py)
        methods/<paper_id>/            the candidate tree (written by the agent; frozen by runner/freeze.py)
        out/                           method_card.json, fills.json (written by the agent)
        scratch/                       never shipped
    <run>/pristine/      harness copies of work/{paper,inputs,kit,tools,tasks,feedback}; checks and evaluation read these
    <run>/logs/          build.json, agent stdout/stderr, probe canaries                       (denied to the agent)
    <run>/contract/      approvals: card_review.json, ledger_review.json; card rejections
                         card_review_r<k>.json                                                  (denied)
    <run>/frozen/r<k>/   frozen candidates                                                      (denied)
    <run>/eval/          evaluator work                                                         (denied)
    <run>/result/        status.json, probe.json, sessions/<label>.json, freeze_r<k>.json      (denied)

Gates, run after the build and after every staging step (gate_work), all of which must pass:
    leak      paperflow.read.task.leak_check against every benchmark directory: no file equal to a benchmark file and
              no benchmark marker (fixed markers plus names and ids derived from the benchmark files)
    sealed    no sealed value (a printed result or a $AI4R_S9_SEALED value) with at least 3 significant digits that
              is not an input, in the staged parts of work/: anywhere outside paper/, and inside paper/ only values of
              class 'blind' (all of them when the paper was redacted).  What the agent writes (out/, methods/,
              notes.txt) is judged by the evaluator (S3), not by this gate.
    solved    no res_* table and no result/solution/expected key in any staged input or feedback file
    links     (reported with the sealed gate) no symbolic link and no special file anywhere in the staged parts
Every staged file is hashed into the build record and copied to pristine/.

Staging after the build (CONF-1, CONF-2): an agent session may leave anything in the staged parts of work/ (edited
files, planted files, symbolic links to harness-only files, a staged part replaced by a link).  Every stage_* function
therefore first makes the staged parts of work/ equal to pristine/ again (refresh_staged; the differences found are
recorded as restored_before in logs/staging.jsonl), then writes its own files with write_new() (an existing path is
removed first and the file is created exclusively, O_EXCL plus O_NOFOLLOW where the platform has it; no component
between work/ and the file may be a link), and _mirror() refuses to copy a tree that holds a link (copies never follow
links).  So only what the harness itself wrote reaches pristine/, and a harness write never follows a link.  Hashed and
digest-bearing text is written as bytes (LF on every platform, PORT-4).

Approval documents (written by `approve`, WP10) are checked here before anything they approve is staged:
    {"schema": "ai4r-s9-approval/1", "what": "card"|"ledger", "run_id", "paper_id", "sha256", "reviewer", "date"}
"""
from __future__ import annotations

import datetime
import hashlib
import json
import math
import os
import re
import shutil
from pathlib import Path
from typing import Iterable, Mapping, Optional

from paperflow.read import mineru as read_mineru
from paperflow.read import task as read_task

from .. import schema as S
from ..kit import kit_sha256, stage_kit, verify_kit
from ..kit import rules as R
from . import interp as IP
from . import trusted_kit as TK

HERE = Path(__file__).resolve().parent
REPRO = HERE.parent
REPO_DIR = REPRO.parent.parent
RUNNER_VERSION = "ai4r-s9-runner/1"
APPROVAL_ID = "ai4r-s9-approval/1"
ZONES = ("work", "pristine", "logs", "contract", "frozen", "eval", "result")
DENIED_ZONES = ("pristine", "logs", "contract", "frozen", "eval", "result")
STAGED = ("paper", "inputs", "kit", "tools", "tasks", "feedback")  # harness-staged parts of work/, mirrored in pristine/
WORK_DIRS = ("paper", "inputs/cases", "inputs/jobs", "kit", "tools", "tasks", "feedback", "out", "scratch")
TEXT_SUFFIXES = (".md", ".json", ".txt", ".py", ".csv", ".yaml", ".yml")
IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".gif", ".webp")
# harness-written staged files that are not text to scan for numbers (hashes, interpreter shims, paper images)
UNSCANNED = ("kit/SHA256SUMS", "tools/bin/python", "tools/bin/python3")
MIN_SEALED_DIGITS = 3
SEALED_RTOL = 1e-9
_NUMBER = re.compile(r"(?<![A-Za-z_\d.])-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")
_SOLVED_KEY = re.compile(r"^(?:res_|result|reported|solved|solution|expected|sealed)", re.I)
_RES_TABLE = re.compile(r"\bres_(?:bus|line|trafo3w|trafo|ext_grid|gen|sgen|load|storage|shunt|impedance|ward|xward|"
                        r"dcline|junction|pipe|valve|pump|heat_exchanger|circ_pump\w*|sink|source|flow_control)\b")
_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$")


class BuildError(RuntimeError):
    """The sandbox cannot be built or staged (bad inputs, root inside the repository, existing run)."""


class IntegrityError(RuntimeError):
    """A gate failed (leak, sealed token, solved table) or a staged file or approval does not match."""

    def __init__(self, message: str, report: Optional[dict] = None):
        super().__init__(message)
        self.report = report or {}


# ================================================================================================== paths and roots
def now_utc() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def tree_hashes(d) -> dict:
    """{posix relpath: sha256} of the regular files under d ('l:<target>' for a symbolic link, 'special' for a FIFO,
    socket or device); caches skipped.  Links to directories are listed, never entered."""
    d = Path(d)
    out = {}
    if not d.is_dir() or d.is_symlink():
        return out
    for p in sorted(d.rglob("*")):
        if "__pycache__" in p.parts:
            continue
        rel = p.relative_to(d).as_posix()
        if p.is_symlink():
            out[rel] = "l:" + os.readlink(p)
        elif p.is_file():
            out[rel] = sha256_file(p)
        elif not p.is_dir() and os.path.lexists(p):
            out[rel] = "special"
    return out


def special_entries(d, *, skip_caches: bool = True) -> list:
    """Symbolic links and special files (FIFO, socket, device) under d, d itself included, without following
    links: [path]."""
    d = Path(d)
    if d.is_symlink():
        return [d]
    if not d.is_dir():
        return [d] if os.path.lexists(d) and not d.is_file() else []
    out = []
    for dirpath, dirnames, filenames in os.walk(d, followlinks=False):
        if skip_caches:
            dirnames[:] = [n for n in dirnames if n != "__pycache__" or (Path(dirpath) / n).is_symlink()]
        for n in dirnames + filenames:
            q = Path(dirpath) / n
            if q.is_symlink() or not (q.is_dir() or q.is_file()):
                out.append(q)
    return sorted(out)


def inside(p, parent) -> bool:
    p, parent = Path(p).resolve(), Path(parent).resolve()
    return p == parent or parent in p.parents


def default_root() -> Path:
    return Path(os.environ.get("AI4R_REPRO_ROOT") or Path.home() / ".cache" / "ai4r" / "paperflow" / "repro")


def sealed_root() -> Optional[Path]:
    """$AI4R_S9_SEALED (the sealed store of expected values; outside the repository and every sandbox) or None."""
    v = os.environ.get("AI4R_S9_SEALED")
    return Path(v).expanduser() if v else None


def check_root(root=None) -> Path:
    """The sandbox root, refused when it lies inside the repository, the literature pack or the sealed store."""
    root = Path(root or default_root()).expanduser()
    if inside(root, REPO_DIR):
        raise BuildError(f"sandbox root {root} is inside the repository {REPO_DIR}")
    pack = Path(read_task.DEFAULT_PACK)
    if pack.is_dir() and inside(root, pack):
        raise BuildError(f"sandbox root {root} is inside the literature pack {pack}")
    sr = sealed_root()
    if sr is not None and sr.exists() and inside(root, sr):
        raise BuildError(f"sandbox root {root} is inside the sealed store {sr}")
    return root


def new_run_id(paper_id: str, label: str = "") -> str:
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return "_".join(x for x in (paper_id, label, ts, os.urandom(2).hex()) if x)


class RunDir:
    """Paths of one run directory; RunDir(path) works for a built run (paper_id from logs/build.json)."""

    def __init__(self, path, paper_id: Optional[str] = None):
        self.path = Path(path)
        self._paper_id = paper_id

    def __fspath__(self) -> str:
        return str(self.path)

    def __repr__(self) -> str:
        return f"RunDir({str(self.path)!r})"

    @property
    def run_id(self) -> str:
        return self.path.name

    def zone(self, name: str) -> Path:
        if name not in ZONES:
            raise KeyError(name)
        return self.path / name

    work = property(lambda self: self.path / "work")
    pristine = property(lambda self: self.path / "pristine")
    logs = property(lambda self: self.path / "logs")
    contract = property(lambda self: self.path / "contract")
    frozen = property(lambda self: self.path / "frozen")
    eval = property(lambda self: self.path / "eval")
    result = property(lambda self: self.path / "result")

    @property
    def build(self) -> dict:
        p = self.logs / "build.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}

    @property
    def paper_id(self) -> str:
        if not self._paper_id:
            self._paper_id = self.build.get("paper_id")
        if not self._paper_id:
            raise BuildError(f"{self.path} is not a built S9 run (no logs/build.json)")
        return self._paper_id

    @property
    def methods(self) -> Path:
        return self.work / "methods" / self.paper_id

    def staged(self, rel: str) -> Path:
        return self.work / rel

    def pristine_of(self, rel: str) -> Path:
        return self.pristine / rel


def as_run(run) -> RunDir:
    return run if isinstance(run, RunDir) else RunDir(run)


# ================================================================================================== inputs
def clean_params(params: Mapping) -> tuple:
    """(table without printed results, record of what was removed).  Removes the 'results' / 'reported_results'
    lists of paperflow.read.score.canonical_extraction and references.load documents and every entry whose key is
    a result[...] key; counts only are recorded."""
    if not isinstance(params, Mapping):
        raise BuildError("the parameter table must be a JSON object")
    out, removed = {}, {"lists": {}, "result_keys": 0}
    for k, v in params.items():
        if k in ("results", "reported_results"):
            removed["lists"][k] = len(v) if isinstance(v, (list, dict)) else 1
            continue
        if isinstance(v, Mapping) and k in ("cands", "items"):
            keep = {kk: vv for kk, vv in v.items() if not (isinstance(kk, str) and R.RESULT_KEY.match(kk))}
            removed["result_keys"] += len(v) - len(keep)
            v = keep
        elif isinstance(v, list) and k == "params":
            keep = [x for x in v if not (isinstance(x, Mapping) and isinstance(x.get("key"), str)
                                         and R.RESULT_KEY.match(x["key"]))]
            removed["result_keys"] += len(v) - len(keep)
            v = keep
        elif isinstance(k, str) and R.RESULT_KEY.match(k):
            removed["result_keys"] += 1
            continue
        out[k] = v
    return out, removed


def numbers_of(doc) -> list:
    """Every number in a JSON document (booleans excluded; numbers written inside strings included)."""
    out: list = []

    def walk(x):
        if isinstance(x, bool) or x is None:
            return
        if isinstance(x, (int, float)):
            if math.isfinite(float(x)):
                out.append(float(x))
        elif isinstance(x, str):
            for m in _NUMBER.finditer(x):
                try:
                    out.append(float(m.group(0)))
                except ValueError:
                    pass
        elif isinstance(x, Mapping):
            for v in x.values():
                walk(v)
        elif isinstance(x, (list, tuple)):
            for v in x:
                walk(v)
    walk(doc)
    return out


def sealed_entries(source, policy: Optional[Mapping] = None) -> list:
    """[{"value", "class", "key"}] from printed results or a sealed store document: a list of numbers or of
    {key?, value, class?}, or {"results"|"reported_results"|"expected"|"values": [...]}.  The class comes from the
    entry, else from policy.published (by key), else 'seen'."""
    cls_of = {}
    for p in (policy or {}).get("published", []) or []:
        if isinstance(p, Mapping) and p.get("key"):
            cls_of[p["key"]] = p.get("class", "seen")
    if isinstance(source, Mapping):
        for k in ("results", "reported_results", "expected", "values"):
            if k in source:
                source = source[k]
                break
        else:
            source = [{"key": k, "value": v} for k, v in source.items() if isinstance(v, (int, float))]
    out = []
    for e in source or []:
        if isinstance(e, Mapping):
            v, key = e.get("value"), e.get("key")
            cls = e.get("class") or cls_of.get(key) or "seen"
        else:
            v, key, cls = e, None, "seen"
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            continue
        out.append({"value": float(v), "class": cls, "key": key})
    return out


def value_digits(v: float) -> int:
    """Significant digits of a number as its shortest repr writes it (17.0 -> 2, 0.8099 -> 4, 1e-08 -> 1)."""
    s = repr(float(v))
    if s.endswith(".0"):
        s = s[:-2]
    return R.significant_digits(s)


_sig_of_value = value_digits


def _round_sig(v: float, n: int) -> float:
    if v == 0:
        return 0.0
    return round(v, -int(math.floor(math.log10(abs(v)))) + (n - 1))


def _same(a: float, b: float, rtol: float = SEALED_RTOL) -> bool:
    return abs(a - b) <= rtol * max(abs(a), abs(b), 1e-300)


def _token_matches(tok_v: float, tok_sig: int, v: float, v_sig: int, rounding: bool = True) -> bool:
    """A token reproduces a sealed value: equal within 1e-9 relative, or (rounding) v rounded to the token's own
    significant digits when the token keeps at least max(3, sig(v) - 1) of them."""
    if _same(abs(tok_v), abs(v)):
        return True
    if rounding and tok_sig >= max(MIN_SEALED_DIGITS, v_sig - 1) and tok_sig < v_sig:
        return _same(abs(tok_v), abs(_round_sig(v, tok_sig)), 1e-12)
    return False


def sealed_scan(work, sealed: Iterable, inputs: Iterable = (), *, redacted: bool = False,
                paper_classes=("blind",), parts=STAGED) -> dict:
    """Sealed tokens in the staged files of work/ (see the module docstring).  sealed: sealed_entries() rows;
    inputs: numbers that are inputs (exempt); parts: the top-level parts of work/ scanned (None = all).  Hits
    record the path, line and the sha256 of the token, never the value."""
    work = Path(work)
    rows = [e for e in sealed if e.get("class") != "input" and _sig_of_value(e["value"]) >= MIN_SEALED_DIGITS]
    inp = [float(x) for x in inputs]
    hits, n_files = [], 0
    # CONF-1: a symbolic link or a special file in a scanned part is a hit (never skipped): staging copies and the
    # next session's refresh would otherwise turn a link to a harness-only file into a plain file the agent reads
    tops = list(parts) if parts is not None else (sorted(x.name for x in work.iterdir()) if work.is_dir() else [])
    for part in tops:
        for q in special_entries(work / part):
            hits.append({"path": q.relative_to(work).as_posix(), "line": 0, "class": None, "key": None,
                         "what": "symlink" if q.is_symlink() else "special_file"})
    if not rows:
        return {"ok": not hits, "n_sealed": 0, "n_files": 0, "hits": hits}
    for p in sorted(work.rglob("*")):
        if not p.is_file() or p.is_symlink() or "__pycache__" in p.parts:
            continue
        rel = p.relative_to(work).as_posix()
        if parts is not None and rel.split("/")[0] not in parts:
            continue
        if not _scanned(rel, p):
            continue
        in_paper = rel.startswith("paper/")
        cands = [e for e in rows if not in_paper or redacted or e["class"] in paper_classes]
        if not cands:
            continue
        n_files += 1
        text = p.read_text(encoding="utf-8", errors="replace")
        for ln, line in enumerate(text.splitlines(), 1):
            for m in _NUMBER.finditer(line):
                tok = m.group(0)
                sig = R.significant_digits(tok)
                if sig < MIN_SEALED_DIGITS:
                    continue
                try:
                    tv = float(tok)
                except ValueError:
                    continue
                if any(_same(abs(tv), abs(x)) for x in inp):
                    continue
                for e in cands:
                    # the trusted kit is matched exactly: its code and docstrings carry their own numbers
                    if _token_matches(tv, sig, e["value"], _sig_of_value(e["value"]), rounding=not rel.startswith("kit/")):
                        hits.append({"path": rel, "line": ln, "class": e["class"], "key": e.get("key"),
                                     "token_sha256": sha256_bytes(tok.encode())})
                        break
    return {"ok": not hits, "n_sealed": len(rows), "n_files": n_files, "hits": hits}


def _scanned(rel: str, p: Path) -> bool:
    """Which staged files the sealed scan reads as text: the TEXT_SUFFIXES files and, in staged parts, every other
    file too (CONF-1: a planted .dat or extension-less file is scanned, not skipped), except the harness's own
    non-text files (UNSCANNED: hash list and interpreter shims) and the paper's images."""
    if p.suffix in TEXT_SUFFIXES:
        return True
    if rel in UNSCANNED:
        return False
    if rel.startswith("paper/images/") and p.suffix.lower() in IMAGE_SUFFIXES:
        return False
    return True


def solved_scan(work) -> dict:
    """No solved-state table in the staged inputs and feedback (the dev-judge and the card review feedback are read
    by the agent as well): JSON keys res_*, result*, reported*, solved*, solution*, expected*, sealed*, benchmark*
    at any depth, and pandapower res_<table> names in any staged text."""
    work = Path(work)
    hits = []
    for base in ("inputs", "feedback"):
        d = work / base
        if not d.is_dir():
            continue
        for p in sorted(d.rglob("*")):
            if p.is_symlink() or not p.is_file():          # links are the sealed gate's hits; never read through
                continue
            rel = p.relative_to(work).as_posix()
            if not _scanned(rel, p):
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            for m in _RES_TABLE.finditer(text):
                hits.append({"path": rel, "what": "res_table", "name": m.group(0)})
            if p.suffix == ".json":
                try:
                    doc = json.loads(text)
                except ValueError:
                    hits.append({"path": rel, "what": "not_json", "name": ""})
                    continue
                for path, key in _json_keys(doc):
                    if _SOLVED_KEY.match(key):
                        hits.append({"path": rel, "what": "solved_key", "name": f"{path}.{key}"})
    return {"ok": not hits, "hits": hits}


def _json_keys(doc, path: str = "$", depth: int = 0):
    if depth > 40:
        return
    if isinstance(doc, Mapping):
        for k, v in doc.items():
            yield path, str(k)
            yield from _json_keys(v, f"{path}.{k}", depth + 1)
    elif isinstance(doc, list):
        for i, v in enumerate(doc):
            yield from _json_keys(v, f"{path}[{i}]", depth + 1)


def bench_dirs_default() -> list:
    """Every benchmark directory (the design's default: sealed ones included, reached only by hashing)."""
    return [read_task.BENCHMARK_DIR]


def _distinctive(s: str) -> bool:
    return (len(s) >= 6 and (bool(re.search(r"[_\d]", s)) or s.count("-") >= 2) and bool(re.search(r"[A-Za-z]", s))
            and not re.search(r"\s", s))


# INTEG: paperflow.read's fixed markers include iescore v2 case field names (lambda_W_mK: a pipe's heat-loss
# coefficient per metre) that S9's own case format (problems/netdoc.py, inputs/case.py) writes legitimately; they are
# not benchmark identifiers in an S9 sandbox and are left out of S9's marker list.
S9_CASE_FIELDS = frozenset({"lambda_W_mK"})


def benchmark_markers(bench_dirs=None) -> list:
    """The leak markers of the given benchmark directories (paperflow.read.task.benchmark_markers of each, plus each
    directory's own distinctive name), without the S9 case-format field names (S9_CASE_FIELDS)."""
    out: list = []
    for d in bench_dirs if bench_dirs is not None else bench_dirs_default():
        d = Path(d)
        for m in read_task.benchmark_markers(d):
            if m not in out:
                out.append(m)
        if d != read_task.BENCHMARK_DIR and _distinctive(d.name) and d.name not in out:
            out.append(d.name)
    for m in read_task.BENCHMARK_MARKERS:
        if m not in out:
            out.append(m)
    return [m for m in out if m not in S9_CASE_FIELDS]


def leak_gate(work, bench_dirs=None) -> dict:
    """paperflow.read.task.leak_check of work/ against every benchmark directory; the marker list itself is not
    recorded (it is derived from benchmark files), only its size and sha256."""
    dirs = list(bench_dirs) if bench_dirs is not None else bench_dirs_default()
    same, hits, n_files, all_markers = [], [], 0, []
    for d in dirs:
        d = Path(d)
        mk = benchmark_markers([d])
        rep = read_task.leak_check(Path(work), bench=d, markers=mk)
        n_files += rep["benchmark_files_compared"]
        same += [list(x) for x in rep["identical_files"]]
        hits += [list(x) for x in rep["marker_hits"] if list(x) not in hits]
        all_markers += [m for m in mk if m not in all_markers]
    blob = "\n".join(sorted(all_markers)).encode()
    return {"ok": not same and not hits, "benchmark_dirs": len(dirs), "benchmark_files_compared": n_files,
            "identical_files": same, "marker_hits": hits, "markers_n": len(all_markers),
            "markers_sha256": sha256_bytes(blob)}


def input_values(run) -> list:
    """Numbers that are inputs (exempt from the sealed scan): every number of inputs/params.canonical.json and
    inputs/cases/*.json and the values of the ledger entries (inputs/ledger_*.json).  The approved card, the jobs
    and the feedback are scanned, never exempt."""
    run = as_run(run)
    vals: list = []
    d = run.work / "inputs"
    if d.is_symlink():
        return []
    files = [d / "params.canonical.json"] + sorted((d / "cases").glob("*.json")) if d.is_dir() else []
    for p in files:
        if p.is_symlink() or (d / "cases").is_symlink():          # a link never exempts what it points at
            continue
        try:
            vals += numbers_of(json.loads(p.read_text(encoding="utf-8")))
        except (ValueError, OSError):
            continue
    for p in sorted(d.glob("ledger_*.json")) if d.is_dir() else []:
        if p.is_symlink():
            continue
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        for e in doc.get("entries", []) if isinstance(doc, Mapping) else []:
            v = e.get("value") if isinstance(e, Mapping) else None
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                vals.append(float(v))
    return sorted(set(vals))


def gate_work(run, *, bench_dirs=None, sealed: Iterable = (), redacted: Optional[bool] = None) -> dict:
    """All gates on work/; returns {ok, leak, sealed, solved}."""
    run = as_run(run)
    if redacted is None:
        redacted = bool((run.build.get("redaction") or {}).get("applied"))
    leak = leak_gate(run.work, bench_dirs)
    sc = sealed_scan(run.work, list(sealed), input_values(run), redacted=redacted)
    sv = solved_scan(run.work)
    return {"ok": leak["ok"] and sc["ok"] and sv["ok"], "leak": leak, "sealed": sc, "solved": sv, "at": now_utc()}


def require_gates(run, **kw) -> dict:
    g = gate_work(run, **kw)
    if not g["ok"]:
        parts = []
        if not g["leak"]["ok"]:
            parts.append(f"leak check: {len(g['leak']['identical_files'])} identical benchmark files, "
                         f"{len(g['leak']['marker_hits'])} marker hits")
        if not g["sealed"]["ok"]:
            links = [h["path"] for h in g["sealed"]["hits"] if h.get("what")]
            toks = [(h["path"], h["line"]) for h in g["sealed"]["hits"] if not h.get("what")]
            if links:
                parts.append(f"links or special files in staged parts: {links[:10]}")
            if toks:
                parts.append(f"sealed tokens: {toks[:10]}")
        if not g["solved"]["ok"]:
            parts.append(f"solved tables: {[(h['path'], h['name']) for h in g['solved']['hits']][:10]}")
        raise IntegrityError("sandbox gate failed: " + "; ".join(parts), g)
    return g


# ================================================================================================== staging helpers
def linked_component(p, base) -> Optional[Path]:
    """The first symbolic link among base and the components of p's parent below base (None: no link); p must lie
    under base."""
    p, base = Path(p), Path(base)
    try:
        rel = p.parent.relative_to(base)
    except ValueError:
        raise IntegrityError(f"{p} is not under {base}")
    cur = base
    if cur.is_symlink():
        return cur
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            return cur
    return None


def write_new(p, data: bytes, *, base=None) -> str:
    """Write `data` to p as a new regular file and return its sha256 (CONF-2).  An existing link or file at p is
    removed first (a directory is refused) and the file is created exclusively (O_CREAT | O_EXCL, plus O_NOFOLLOW
    where the platform has it), so the write never follows a link left behind; with `base`, no component between base
    and p may be a link.  Bytes, so hashed text is LF on every platform (PORT-4)."""
    p = Path(p)
    if base is not None:
        bad = linked_component(p, base)
        if bad is not None:
            raise IntegrityError(f"refused to write {p}: {bad} is a symbolic link")
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.is_symlink():
        p.unlink()
    elif p.is_dir():
        raise IntegrityError(f"refused to write {p}: it is a directory")
    elif os.path.lexists(p):
        p.unlink()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(str(p), flags, 0o666)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return sha256_bytes(data)


def _write_json(p: Path, doc, *, base=None) -> str:
    data = (json.dumps(doc, indent=1, ensure_ascii=False, sort_keys=False) + "\n").encode("utf-8")
    return write_new(p, data, base=base)


def _copytree(src: Path, dst: Path) -> None:
    """copytree that never follows a link (links are refused before any copy; see _mirror)."""
    shutil.copytree(src, dst, symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))


def _mirror(run: RunDir, rel: str) -> None:
    """Copy work/<rel> (file or directory) to pristine/<rel>, replacing what was there.  A link or special file in
    work/<rel> (or a link among its parents below work/) is refused before anything is copied (CONF-1)."""
    src, dst = run.work / rel, run.pristine / rel
    bad = special_entries(src)
    if bad or linked_component(src, run.work) is not None:
        names = [q.relative_to(run.work).as_posix() for q in bad] or [rel]
        raise IntegrityError(f"refused to stage work/{rel}: links or special files {names[:10]}")
    if dst.is_dir() and not dst.is_symlink():
        shutil.rmtree(dst)
    elif dst.exists() or dst.is_symlink():
        dst.unlink()
    if src.is_dir():
        _copytree(src, dst)
    elif src.is_file():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)


def staged_hashes(run, where: str = "work") -> dict:
    """{rel: sha256} of the harness-staged parts (paper, inputs, kit, tasks, feedback) in work/ or pristine/.  A
    staged part that is itself a link or a plain file is listed under its own name ('l:<target>' / 'f:<sha256>')."""
    run = as_run(run)
    base = run.work if where == "work" else run.pristine
    out = {}
    for part in STAGED:
        p = base / part
        if p.is_symlink():
            out[part] = "l:" + os.readlink(p)
            continue
        if os.path.lexists(p) and not p.is_dir():
            out[part] = ("f:" + sha256_file(p)) if p.is_file() else "special"
            continue
        for rel, h in tree_hashes(p).items():
            out[f"{part}/{rel}"] = h
    return out


def staged_changes(run) -> dict:
    """Differences between the staged parts of work/ and pristine/: {changed, missing, added} (sorted relpaths)."""
    run = as_run(run)
    w, p = staged_hashes(run, "work"), staged_hashes(run, "pristine")
    return {"changed": sorted(k for k in p if k in w and w[k] != p[k]),
            "missing": sorted(k for k in p if k not in w),
            "added": sorted(k for k in w if k not in p)}


def refresh_staged(run) -> dict:
    """Make the staged parts of work/ equal to pristine/ again (an agent may have edited them); returns the
    differences found before the restore."""
    run = as_run(run)
    diff = staged_changes(run)
    if any(diff.values()):
        if linked_component(run.work / "x", run.work) is not None:
            raise IntegrityError(f"{run.work} is a symbolic link")
        for part in STAGED:
            src, dst = run.pristine / part, run.work / part
            if dst.is_symlink() or (os.path.lexists(dst) and not dst.is_dir()):
                dst.unlink()
            elif dst.is_dir():
                shutil.rmtree(dst)
            if src.is_dir() and not src.is_symlink():
                _copytree(src, dst)
    return diff


def _pre_stage(run: RunDir) -> dict:
    """CONF-1/CONF-2: before the harness writes into a staged part, the staged parts of work/ are made equal to
    pristine/ again, so nothing a session left there (edits, planted files, links) is mirrored into pristine/ or
    written through.  Returns the differences found (also recorded in logs/staging.jsonl)."""
    return refresh_staged(run)


def check_approval(doc: Mapping, what: str, sha256: str, run: Optional[RunDir] = None) -> dict:
    """An approval document for `what` whose sha256 is the staged artifact's; IntegrityError otherwise."""
    if not isinstance(doc, Mapping):
        raise IntegrityError(f"{what} approval is not a JSON object")
    bad = []
    if doc.get("schema") != APPROVAL_ID:
        bad.append(f"schema {doc.get('schema')!r} != {APPROVAL_ID!r}")
    if doc.get("what") != what:
        bad.append(f"what {doc.get('what')!r} != {what!r}")
    if doc.get("sha256") != sha256:
        bad.append("sha256 does not match the artifact")
    if not (isinstance(doc.get("reviewer"), str) and doc["reviewer"].strip()):
        bad.append("no reviewer")
    if not (isinstance(doc.get("date"), str) and re.match(r"^\d{4}-\d{2}-\d{2}", doc["date"])):
        bad.append("no date")
    if run is not None and doc.get("paper_id") not in (None, run.paper_id):
        bad.append(f"paper_id {doc.get('paper_id')!r} != {run.paper_id!r}")
    if bad:
        raise IntegrityError(f"{what} approval refused: " + "; ".join(bad))
    return dict(doc)


def _restore_work(run: RunDir, rel: str) -> None:
    """Put pristine/<rel> back into work/<rel> (or remove work/<rel> when pristine has none)."""
    src, dst = run.pristine / rel, run.work / rel
    if dst.is_dir() and not dst.is_symlink():
        shutil.rmtree(dst)
    elif os.path.lexists(dst):
        dst.unlink()
    if src.is_dir() and not src.is_symlink():
        _copytree(src, dst)
    elif src.is_file() and not src.is_symlink():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)


def _append_log(p: Path, rec: Mapping) -> None:
    with open(p, "ab") as f:
        f.write((json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8"))


def _restage(run: RunDir, rels: Iterable[str], *, sealed=(), bench_dirs=None, record: Optional[dict] = None,
             restored: Optional[dict] = None) -> dict:
    """Gate work/ after a staging step; on success mirror the staged parts into pristine/, on failure put the
    previous staged state back into work/ and raise.  restored: the differences _pre_stage() undid first."""
    rels = list(rels)
    try:
        g = require_gates(run, sealed=sealed, bench_dirs=bench_dirs)
        for rel in rels:                       # nothing is mirrored unless every part can be (links refused)
            bad = special_entries(run.work / rel)
            if bad:
                raise IntegrityError(f"refused to stage work/{rel}: links or special files "
                                     f"{[q.relative_to(run.work).as_posix() for q in bad][:10]}")
    except IntegrityError:
        for rel in rels:
            _restore_work(run, rel)
        raise
    for rel in rels:
        _mirror(run, rel)
    rec = {"at": now_utc(), "staged": sorted(rels), "gates_ok": g["ok"], **(record or {})}
    if restored is not None:
        rec["restored_before"] = restored
    _append_log(run.logs / "staging.jsonl", rec)
    return rec


# ================================================================================================== build
def stage_paper(dest: Path, paper) -> dict:
    """paper: a MinerU folder (full.md or markdown.md, content_list.json, images/) or a folder with full.md and
    pages.md already rendered; {full_md, pages_md} texts are accepted too."""
    dest.mkdir(parents=True, exist_ok=True)
    if isinstance(paper, Mapping):
        made = {}
        for name, key in (("full.md", "full_md"), ("pages.md", "pages_md")):
            if paper.get(key) is not None:
                write_new(dest / name, str(paper[key]).encode("utf-8"))
                made[name] = "given text"
        if "full.md" not in made:
            raise BuildError("paper text needs full_md")
        return made
    src = Path(paper)
    if (src / "pages.md").is_file() and not (src / "content_list.json").is_file():
        made = {}
        for name in ("full.md", "pages.md"):
            if (src / name).is_file():
                shutil.copyfile(src / name, dest / name)
                made[name] = "copied"
        if "full.md" not in made:
            raise BuildError(f"{src} has pages.md but no full.md")
        img = src / "images"
        if img.is_dir():
            n = 0
            for f in sorted(img.iterdir()):
                if f.is_file() and not f.is_symlink() and f.suffix.lower() in (".jpg", ".jpeg", ".png", ".gif", ".webp"):
                    (dest / "images").mkdir(exist_ok=True)
                    shutil.copyfile(f, dest / "images" / f.name)
                    n += 1
            if n:
                made["images/"] = f"{n} images"
        return made
    return read_mineru.write_paper_files(src, dest)


def _check_doc(doc, name: str, what: str) -> None:
    errs = S.validate(doc, name)
    if errs:
        raise BuildError(f"{what}: not a valid {name} document: {errs[:5]}")


def build_run(paper_id: str, *, paper, params: Mapping, cases: Optional[Mapping] = None, root=None,
              run_id: Optional[str] = None, label: str = "", inputs_mode: str = "gold", policy: Optional[Mapping] = None,
              sealed: Iterable = (), redact_anchors: Iterable = (), problems_dir=None, bench_dirs=None,
              inputs_info: Optional[Mapping] = None, trusted_root: bool = True) -> dict:
    """Create <root>/<run_id>/{work, pristine, logs, contract, frozen, eval, result} for one paper and return the
    build record (also logs/build.json).

    paper          see stage_paper
    params         the canonical parameter table (printed results are removed by clean_params)
    cases          {name: ai4r-s9-case document} (original cases only)
    policy         the registered policy (redact switch, published classes)
    sealed         sealed_entries() rows (printed results, sealed-store values): for the gates and the redaction
    redact_anchors quotes of reported-result anchors (redacted only when policy.redact is true)
    problems_dir   trusted numpy problem ports staged into the kit as ai4r_problems (WP2's problems/ports_np when
                   present)
    bench_dirs     benchmark directories for the leak gate (default: all of cases/benchmarks)
    trusted_root   stage the evaluator's trusted root into the kit (D2; runner/trusted_kit.py): paperflow/repro/
                   {api,problems} and the iescore modules in the import closure of problems.carriers, so that
                   dev_check's driver setup can run carrier solves for coordinators; candidate code still cannot
                   import iescore (kit/rules.BLOCKED_MODULES)
    """
    from . import redact as redact_mod
    if not re.match(r"^[a-z][a-z0-9_]{2,63}$", paper_id or ""):
        raise BuildError(f"paper_id {paper_id!r} is not a valid id")
    if inputs_mode not in ("gold", "chained"):
        raise BuildError(f"inputs mode {inputs_mode!r} (gold|chained)")
    root = check_root(root)
    rid = run_id or new_run_id(paper_id, label)
    if not _RUN_ID.match(rid):
        raise BuildError(f"run id {rid!r} is not valid")
    run = RunDir(root / rid, paper_id)
    if run.path.exists():
        raise BuildError(f"{run.path} exists: a run sandbox is always fresh")
    sealed = list(sealed)
    params_clean, removed = clean_params(params)
    for name, doc in sorted((cases or {}).items()):
        _check_doc(doc, "case", f"case {name}")
        if doc.get("kind") != "original":
            raise BuildError(f"case {name}: only original cases enter the sandbox (kind {doc.get('kind')!r})")
        if doc.get("paper_id") != paper_id:
            raise BuildError(f"case {name}: paper_id {doc.get('paper_id')!r} != {paper_id!r}")
    if problems_dir is None:
        cand = REPRO / "problems" / "ports_np"
        problems_dir = cand if cand.is_dir() else None
    try:
        for z in ZONES:
            run.zone(z).mkdir(parents=True)
        for d in WORK_DIRS:
            (run.work / d).mkdir(parents=True, exist_ok=True)
        run.methods.mkdir(parents=True)
        made = stage_paper(run.work / "paper", paper)
        red = redact_mod.apply(run.work / "paper", policy, anchors=list(redact_anchors), sealed=sealed,
                               inputs=numbers_of(params_clean) + [x for c in (cases or {}).values()
                                                                    for x in numbers_of(c.get("params", []))])
        params_sha = _write_json(run.work / "inputs" / "params.canonical.json", params_clean)
        case_files = {}
        for name, doc in sorted((cases or {}).items()):
            fn = name if name.endswith(".json") else f"{name}.json"
            case_files[fn] = _write_json(run.work / "inputs" / "cases" / fn, doc)
        extra = {"ai4r_problems": problems_dir} if problems_dir else None
        trusted_files = TK.kit_files(REPO_DIR) if trusted_root else None
        kit_manifest = stage_kit(run.work / "kit", extra_packages=extra, extra_files=trusted_files)
        for part in STAGED:
            _mirror(run, part)
        gates = require_gates(run, sealed=sealed, bench_dirs=bench_dirs, redacted=bool(red.get("applied")))
    except Exception as e:
        # a failed build keeps logs/build_failed.json for inspection but never a usable work/ directory
        fail = {"builder": RUNNER_VERSION, "run_id": rid, "paper_id": paper_id, "at": now_utc(),
                "error": f"{type(e).__name__}: {e}"[:2000], "gates": getattr(e, "report", None)}
        try:
            _write_json(run.logs / "build_failed.json", fail)
        except OSError:
            pass
        for part in ("work", "pristine"):
            if run.zone(part).exists():
                shutil.rmtree(run.zone(part), ignore_errors=True)
        raise
    rec = {
        "builder": RUNNER_VERSION, "run_id": rid, "paper_id": paper_id, "run_dir": str(run.path),
        "inputs_mode": inputs_mode, "inputs_info": dict(inputs_info or {}), "created_utc": now_utc(),
        "paper_files": made, "params_sha256": params_sha, "params_removed": removed, "cases": case_files,
        "kit_sha256": kit_sha256(run.work / "kit"), "kit_files": len(kit_manifest),
        "problems_staged": bool(problems_dir), "redaction": red,
        "trusted_root": TK.record(REPO_DIR) if trusted_root else None,
        "interpreter": {"pinned": IP.describe(IP.pinned()), "builder": IP.current()},
        "policy_sha256": sha256_bytes(json.dumps(policy, sort_keys=True).encode()) if policy else None,
        "sealed_n": len(sealed), "gates": gates,
        "work_files": tree_hashes(run.work), "pristine_files": staged_hashes(run, "pristine"),
        "markdown_sha256": sha256_file(run.work / "paper" / "full.md"),
    }
    _write_json(run.logs / "build.json", rec)
    return rec


# ================================================================================================== per-stage staging
def stage_card_approval(run, card: Mapping, review: Mapping, *, sealed=(), bench_dirs=None) -> dict:
    """Stage the human-approved method card as inputs/method_card.approved.json (byte-exact: the review's sha256 is
    the card file's) and the review as contract/card_review.json."""
    run = as_run(run)
    if isinstance(card, (bytes, bytearray)):
        data = bytes(card)
        doc = json.loads(data.decode("utf-8"))
    else:
        doc = dict(card)
        data = (json.dumps(doc, indent=1, ensure_ascii=False) + "\n").encode("utf-8")
    _check_doc(doc, "method_card", "approved card")
    if doc.get("paper_id") != run.paper_id:
        raise IntegrityError(f"card paper_id {doc.get('paper_id')!r} != {run.paper_id!r}")
    check_approval(review, "card", sha256_bytes(data), run)
    restored = _pre_stage(run)
    write_new(run.work / "inputs" / "method_card.approved.json", data, base=run.work)
    rec = _restage(run, ["inputs"], sealed=sealed, bench_dirs=bench_dirs, restored=restored,
                   record={"what": "card", "sha256": sha256_bytes(data), "reviewer": review.get("reviewer")})
    _write_json(run.contract / "card_review.json", dict(review))
    return rec


def stage_ledger(run, ledger: Mapping, review: Optional[Mapping] = None, *, sealed=(), bench_dirs=None) -> dict:
    """Stage the approved input ledger (A0) as inputs/ledger_A0.json.  The ledger's own `approved` block, or a
    separate approval document over the ledger file's sha256, must be present."""
    run = as_run(run)
    _check_doc(ledger, "ledger", "ledger")
    if ledger.get("paper_id") != run.paper_id:
        raise IntegrityError(f"ledger paper_id {ledger.get('paper_id')!r} != {run.paper_id!r}")
    data = (json.dumps(ledger, indent=1, ensure_ascii=False) + "\n").encode("utf-8")
    if review is not None:
        check_approval(review, "ledger", sha256_bytes(data), run)
    elif not (ledger.get("approved") or {}).get("reviewer"):
        raise IntegrityError("ledger A0 is not approved (no approved.reviewer and no approval document)")
    version = str(ledger.get("version", "A0"))
    if not re.match(r"^[A-Za-z0-9_.-]{1,40}$", version) or version.startswith("."):
        raise BuildError(f"ledger version {version!r}")
    restored = _pre_stage(run)
    write_new(run.work / "inputs" / f"ledger_{version}.json", data, base=run.work)
    rec = _restage(run, ["inputs"], sealed=sealed, bench_dirs=bench_dirs, restored=restored,
                   record={"what": "ledger", "sha256": sha256_bytes(data), "version": ledger.get("version")})
    if review is not None:
        _write_json(run.contract / "ledger_review.json", dict(review))
    return rec


def stage_fills_inputs(run, needs: list, ledger_draft: Mapping, bundle: Mapping, *, sealed=(), bench_dirs=None) -> dict:
    """Stage session B's inputs: inputs/needs.json, inputs/ledger_draft.json and inputs/bundle/<source>.md
    (bundle: {file name: text}; each text names its source_id and marks its pages)."""
    run = as_run(run)
    if not isinstance(needs, list):
        raise BuildError("needs must be a JSON array")
    for name in bundle:
        if not name or "/" in name or "\\" in name or name.startswith(".") or ":" in name:
            raise BuildError(f"bundle file name {name!r}")
    restored = _pre_stage(run)
    w = run.work
    _write_json(w / "inputs" / "needs.json", needs, base=w)
    _write_json(w / "inputs" / "ledger_draft.json", dict(ledger_draft), base=w)
    bd = w / "inputs" / "bundle"
    if bd.is_symlink() or (os.path.lexists(bd) and not bd.is_dir()):
        bd.unlink()
    elif bd.exists():
        shutil.rmtree(bd)
    bd.mkdir(parents=True)
    for name, text in sorted(bundle.items()):
        write_new(bd / name, str(text).encode("utf-8"), base=w)
    src = fills_validator_source()
    td = w / "tools"
    td.mkdir(exist_ok=True)
    write_new(td / "fills_validator.py", src.read_bytes(), base=w)
    write_new(td / "validate_fills.py", FILLS_LAUNCHER.encode("utf-8"), base=w)
    return _restage(run, ["inputs", "tools"], sealed=sealed, bench_dirs=bench_dirs, restored=restored,
                    record={"what": "fills_inputs", "needs": len(needs), "bundle": len(bundle),
                            "validator": src.relative_to(REPO_DIR).as_posix(),
                            "validator_sha256": sha256_file(src)})


FILLS_VALIDATOR_CMD = "tools/validate_fills.py (run: python tools/validate_fills.py out/fills.json)"
# tools/validate_fills.py is this launcher: it makes the staged kit (ai4r_schema, pf_read_validate) importable and runs
# the validator copied next to it as tools/fills_validator.py (also under `python -I`)
FILLS_LAUNCHER = (
    '"""Fills validator launcher (staged by paperflow.repro.runner): python tools/validate_fills.py out/fills.json"""\n'
    "import runpy\n"
    "import sys\n"
    "from pathlib import Path\n"
    "\n"
    "HERE = Path(__file__).resolve().parent\n"
    "sys.path[:0] = [str(HERE.parent / 'kit'), str(HERE)]\n"
    "runpy.run_path(str(HERE / 'fills_validator.py'), run_name='__main__')\n")


def fills_validator_source() -> Path:
    """WP3's paperflow/repro/inputs/validate_fills.py when present, else the schema-level runner/fills_check.py."""
    wp3 = REPRO / "inputs" / "validate_fills.py"
    return wp3 if wp3.is_file() else HERE / "fills_check.py"


def stage_jobs(run, jobs: Mapping, *, sealed=(), bench_dirs=None) -> dict:
    """Stage the original matrix entries as inputs/jobs/<entry>.json; each job's case_ref must name a staged case
    and its inputs.case_sha256, when given, must be that file's sha256."""
    run = as_run(run)
    restored = _pre_stage(run)
    w = run.work
    cases = w / "inputs" / "cases"
    for entry, job in sorted(jobs.items()):
        _check_doc(job, "job", f"job {entry}")
        if job.get("schema") != S.vocab.SCHEMA_IDS["job"]:
            raise BuildError(f"job {entry}: not an ai4r-s9-job/1 document")
        if job.get("entry") != entry or job.get("paper_id") != run.paper_id:
            raise BuildError(f"job {entry}: entry/paper_id do not match")
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$", str(entry)):
            raise BuildError(f"job entry {entry!r} is not a plain file name")
        ref = job.get("case_ref")
        if not ref or "/" in ref or "\\" in ref or not (cases / ref).is_file() or (cases / ref).is_symlink():
            raise BuildError(f"job {entry}: case_ref {ref!r} is not a staged case")
        want = (job.get("inputs") or {}).get("case_sha256")
        if want and want != sha256_file(cases / ref):
            raise IntegrityError(f"job {entry}: inputs.case_sha256 is not the sha256 of {ref}")
    jd = w / "inputs" / "jobs"
    if jd.is_symlink() or (os.path.lexists(jd) and not jd.is_dir()):
        jd.unlink()
    elif jd.exists():
        shutil.rmtree(jd)
    jd.mkdir(parents=True)
    for entry, job in sorted(jobs.items()):
        _write_json(jd / f"{entry}.json", job, base=w)
    return _restage(run, ["inputs"], sealed=sealed, bench_dirs=bench_dirs, restored=restored,
                    record={"what": "jobs", "n": len(jobs)})


def stage_cases(run, cases: Mapping, *, sealed=(), bench_dirs=None) -> dict:
    """Add or replace original cases in inputs/cases/."""
    run = as_run(run)
    for name, doc in sorted(cases.items()):
        _check_doc(doc, "case", f"case {name}")
        if doc.get("kind") != "original":
            raise BuildError(f"case {name}: only original cases enter the sandbox")
        if not name or "/" in name or "\\" in name or name.startswith("."):
            raise BuildError(f"case name {name!r}")
    restored = _pre_stage(run)
    for name, doc in sorted(cases.items()):
        fn = name if name.endswith(".json") else f"{name}.json"
        _write_json(run.work / "inputs" / "cases" / fn, doc, base=run.work)
    return _restage(run, ["inputs"], sealed=sealed, bench_dirs=bench_dirs, restored=restored,
                    record={"what": "cases", "n": len(cases)})


def stage_feedback(run, round_k: int, feedback: Mapping, *, sealed=(), bench_dirs=None) -> dict:
    """Stage the dev-judge feedback of repair round k as feedback/r<k>.json (leaf ids, values and thresholds only;
    the sealed gate re-checks it).  Whatever the previous session left in feedback/ (or any staged part) is undone
    first, so a link planted at feedback/r<k>.json or next to it is never written through or mirrored (CONF-1/2)."""
    run = as_run(run)
    if round_k not in (1, 2):
        raise BuildError(f"repair round {round_k} (1 or 2)")
    restored = _pre_stage(run)
    _write_json(run.work / "feedback" / f"r{round_k}.json", dict(feedback), base=run.work)
    return _restage(run, ["feedback"], sealed=sealed, bench_dirs=bench_dirs, restored=restored,
                    record={"what": "feedback", "round": round_k})


def stage_card_feedback(run, round_k: int, feedback: Mapping, *, sealed=(), bench_dirs=None) -> dict:
    """Stage the card review feedback of card repair round k as feedback/card_r<k>.json (runner/card_review.py: the
    harness check's scrubbed findings and the reviewer's notes).  The gates re-check all of work/ (benchmark markers,
    sealed tokens, solved tables); a failing gate puts work/feedback back as it was and raises IntegrityError, so
    notes that hold a printed result or a benchmark name never reach pristine/.  As stage_feedback, whatever the
    previous session left in the staged parts is undone first (CONF-1/2)."""
    run = as_run(run)
    if isinstance(round_k, bool) or not isinstance(round_k, int) or round_k < 1:
        raise BuildError(f"card repair round {round_k!r} (>= 1)")
    restored = _pre_stage(run)
    _write_json(run.work / "feedback" / f"card_r{round_k}.json", dict(feedback), base=run.work)
    return _restage(run, ["feedback"], sealed=sealed, bench_dirs=bench_dirs, restored=restored,
                    record={"what": "card_feedback", "round": round_k})


def stage_task_text(run, label: str, text: str) -> str:
    """Write a rendered prompt to work/tasks/<label>.txt (and pristine/); returns its relpath in work/."""
    run = as_run(run)
    if not re.match(r"^[a-z][a-z0-9_.-]{0,40}$", label):
        raise BuildError(f"task label {label!r}")
    rel = f"tasks/{label}.txt"
    restored = _pre_stage(run)
    if any(restored.values()):
        _append_log(run.logs / "staging.jsonl", {"at": now_utc(), "staged": [rel], "what": "task_text",
                                                  "restored_before": restored})
    write_new(run.work / rel, text.encode("utf-8"), base=run.work)
    _mirror(run, rel)
    return rel


SHIM_DIR = "tools/bin"
SHIM_NAMES = ("python", "python3")


def shim_text(python: str) -> str:
    """A POSIX sh shim that execs the pinned interpreter (sys.executable inside is then the pinned path)."""
    import shlex
    return ("#!/bin/sh\n"
            "# staged by paperflow.repro.runner: the pinned interpreter of every S9 role (runner/interp.py)\n"
            f"exec {shlex.quote(str(python))} \"$@\"\n")


def stage_python_shim(run, python: str) -> dict:
    """work/tools/bin/{python,python3}: shims that exec the pinned interpreter, first on the agent's PATH (also in
    pristine/, so a changed shim is recorded as a tampered staged input and restored before the next session).
    Returns {dir, files: {relpath: sha256}, python}; on Windows (no sh shims) {dir: None}."""
    run = as_run(run)
    if os.name != "posix":
        return {"dir": None, "files": {}, "python": str(python), "note": "no sh shims on this platform"}
    restored = _pre_stage(run)
    files = {}
    text = shim_text(python)
    data = text.encode("utf-8")
    for name in SHIM_NAMES:
        rel = f"{SHIM_DIR}/{name}"
        for base in (run.work, run.pristine):
            p = base / rel
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p)
            if p.is_symlink() or not p.is_file() or p.read_bytes() != data:
                write_new(p, data, base=base)
            os.chmod(p, 0o755)
        files[rel] = sha256_bytes(data)
    out = {"dir": str(run.work / SHIM_DIR), "files": files, "python": str(python)}
    if any(restored.values()):
        out["restored_before"] = restored
    return out


def kit_intact(run) -> dict:
    """verify_kit on the work and pristine copies of the kit."""
    run = as_run(run)
    return {"work": verify_kit(run.work / "kit"), "pristine": verify_kit(run.pristine / "kit")}
