"""S6 (report-only): candidate functions that transcribe a function of the staged trusted root (CONF-3 remainder).

    corpus = trusted_corpus(kit_dir)                       {relpath: source} of the trusted modules the dev kit stages
    matches = find_matches(tree, corpus, min_statements)   [{candidate, trusted, run, ...}], one per flagged function
    chk = s6_check(tree, kit_dir, min_statements=...)      the REPORT check (never binding, never blocking)

D2 stages the evaluator's trusted root read-only in the agent's kit (kit/trusted_root: the iescore modules in the import
closure of paperflow.repro.problems.carriers, iescore.system as a data-class stub, and paperflow/repro/problems), so an
agent can read iescore's residual code next to its own work.  The import blocker stops candidate code from importing
it; this leaf reports code that was copied instead.  Every function (methods and nested functions included) of the
candidate tree and of the corpus is reduced to its statement sequence in pre-order (a compound statement contributes
its header, its bodies follow one level deeper; docstrings and `pass` are dropped).  Each statement is normalised:
identifiers (names, arguments, attributes, keywords, function and class names, imported names) and literals (by type)
are abstracted, while node types, operators and the nesting are kept.  A candidate function is flagged when it shares
a contiguous run of at least `min_statements` normalised statements (policy threshold S.copy_min_statements, default
8) with one trusted function.  The corpus is the evaluated kit's trusted_root when it has one (what the agent saw,
pinned by kit_sha256), else the files runner/trusted_kit.kit_files() would stage from this repository.  The check
records the best match in its value and every match in its detail; it never changes a status (effect NONE), and
feedback.json drops it (an oracle for evading it would help no one).
"""
from __future__ import annotations

import ast
import hashlib
from pathlib import Path
from typing import Mapping, Optional

from . import rules as RU

CORPUS_PREFIXES = ("trusted_root/iescore/", "trusted_root/paperflow/repro/problems/")
IDENT_FIELDS = ("id", "arg", "attr", "name", "asname", "module")
SKIP_FIELDS = ("ctx", "type_comment", "kind", "lineno", "col_offset", "end_lineno", "end_col_offset", "level")
BODY_FIELDS = ("body", "orelse", "finalbody", "handlers")
DEFAULT_MIN_STATEMENTS = 8


# ============================================================================================ normalisation
def _lit(v) -> str:
    if v is None or isinstance(v, bool):
        return "c:bool" if isinstance(v, bool) else "c:None"
    if isinstance(v, (int, float, complex)):
        return "c:num"
    if isinstance(v, (str, bytes)):
        return "c:str"
    return "c:" + type(v).__name__


def norm(node) -> str:
    """Compact text of an expression / statement header with identifiers and literals abstracted (version-stable: no
    ast.dump, no positions, no expression contexts)."""
    if isinstance(node, ast.AST):
        if isinstance(node, ast.Constant):
            return _lit(node.value)
        parts = []
        for f, v in ast.iter_fields(node):
            if f in SKIP_FIELDS or f in BODY_FIELDS:
                continue
            if f in IDENT_FIELDS:
                parts.append("_" if v is not None else "-")
                continue
            parts.append(norm(v))
        return f"{type(node).__name__}({','.join(parts)})"
    if isinstance(node, list):
        return "[" + ",".join(norm(x) for x in node) + "]"
    if node is None:
        return "-"
    return "?"


def _trivial(st) -> bool:
    return isinstance(st, ast.Pass) or (isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant)
                                        and isinstance(st.value.value, str))


def statements(fn) -> list:
    """Pre-order normalised statements of a function body: '<depth>:<header>' per statement, bodies one deeper."""
    out = []

    def walk(body, depth):
        for st in body:
            if _trivial(st):
                continue
            out.append(f"{depth}:{norm(st)}")
            for f in BODY_FIELDS:
                sub = getattr(st, f, None)
                if not sub:
                    continue
                if f == "handlers":
                    for h in sub:
                        out.append(f"{depth + 1}:{norm(h)}")
                        walk(h.body, depth + 2)
                else:
                    walk(sub, depth + 1)
    walk(fn.body, 0)
    return out


def functions(source: str, rel: str) -> list:
    """[(qualified name, [statements])] of every function in a module (methods as Class.method, nested functions as
    outer.inner); a module that does not parse gives []."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    out = []

    def visit(node, prefix):
        for ch in ast.iter_child_nodes(node):
            if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)):
                q = f"{prefix}{ch.name}"
                out.append((q, statements(ch)))
                visit(ch, q + ".")
            elif isinstance(ch, ast.ClassDef):
                visit(ch, f"{prefix}{ch.name}.")
            else:
                visit(ch, prefix)
    visit(tree, "")
    return out


# ============================================================================================ corpus and matching
def trusted_corpus(kit_dir=None, repo=None) -> tuple:
    """({relpath: source text}, origin) of the trusted modules the dev kit stages: the kit's own trusted_root when it
    has one ('kit:trusted_root'), else runner/trusted_kit.kit_files() of the repository ('repository:trusted_kit')."""
    kd = Path(kit_dir) if kit_dir is not None else None
    out = {}
    if kd is not None and (kd / "trusted_root").is_dir():
        for p in sorted((kd / "trusted_root").rglob("*.py")):
            rel = p.relative_to(kd).as_posix()
            if "__pycache__" not in p.parts and rel.startswith(CORPUS_PREFIXES) and p.is_file() \
                    and not p.is_symlink():
                out[rel] = p.read_bytes().decode("utf-8", "replace")
        if out:
            return out, "kit:trusted_root"
    from ..runner import trusted_kit as TK
    files = TK.kit_files(Path(repo) if repo is not None else TK.REPO)
    for rel, src in sorted(files.items()):
        if not rel.endswith(".py") or not rel.startswith(CORPUS_PREFIXES):
            continue
        data = bytes(src) if isinstance(src, (bytes, bytearray)) else Path(src).read_bytes()
        out[rel] = data.decode("utf-8", "replace")
    return out, "repository:trusted_kit"


def _longest_run(a: list, b: list) -> tuple:
    """(length, start in a, start in b) of the longest common contiguous run of two statement lists."""
    best, ia, ib = 0, 0, 0
    prev = [0] * (len(b) + 1)
    for i in range(1, len(a) + 1):
        cur = [0] * (len(b) + 1)
        ai = a[i - 1]
        for j in range(1, len(b) + 1):
            if ai == b[j - 1]:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best, ia, ib = cur[j], i - cur[j], j - cur[j]
        prev = cur
    return best, ia, ib


def _windows(seq: list, k: int) -> set:
    return {hashlib.sha256("\n".join(seq[i:i + k]).encode("utf-8")).hexdigest() for i in range(len(seq) - k + 1)}


def find_matches(tree, corpus: Mapping, min_statements: int = DEFAULT_MIN_STATEMENTS) -> list:
    """Flagged candidate functions, sorted by run length (longest first) then name: [{candidate, trusted, run,
    candidate_statements, trusted_statements}] with 'file:qualified name' references; one record per candidate
    function (its best trusted match)."""
    k = max(1, int(min_statements))
    index: dict = {}
    trusted = []
    for rel, src in sorted(corpus.items()):
        for q, sts in functions(src, rel):
            if len(sts) < k:
                continue
            ref = (f"{rel[len('trusted_root/'):] if rel.startswith('trusted_root/') else rel}:{q}", sts)
            trusted.append(ref)
            for h in _windows(sts, k):
                index.setdefault(h, []).append(len(trusted) - 1)
    out = []
    tree = Path(tree)
    for p in sorted(tree.rglob("*.py")):
        if "__pycache__" in p.parts or p.is_symlink() or not p.is_file():
            continue
        rel = p.relative_to(tree).as_posix()
        for q, sts in functions(p.read_bytes().decode("utf-8", "replace"), rel):
            if len(sts) < k:
                continue
            hits = sorted({t for h in _windows(sts, k) for t in index.get(h, ())})
            best = None
            for t in hits:
                ref, tsts = trusted[t]
                run, _, _ = _longest_run(sts, tsts)
                if run >= k and (best is None or run > best["run"] or (run == best["run"] and ref < best["trusted"])):
                    best = {"candidate": f"{rel}:{q}", "trusted": ref, "run": run, "candidate_statements": len(sts),
                            "trusted_statements": len(tsts)}
            if best is not None:
                out.append(best)
    return sorted(out, key=lambda m: (-m["run"], m["candidate"]))


def s6_check(tree, kit_dir=None, *, min_statements: int = DEFAULT_MIN_STATEMENTS, corpus: Optional[Mapping] = None
             ) -> dict:
    """The S6 REPORT check: value = the best match 'candidate ~ trusted (n statements)' (+ how many more) or 0, label
    TRUSTED_CODE_MATCH when anything matched; detail = every match, the corpus origin and size.  Never binding."""
    try:
        origin = "given"
        if corpus is None:
            corpus, origin = trusted_corpus(kit_dir)
        matches = find_matches(tree, corpus, min_statements)
    except Exception as ex_:  # noqa: BLE001 - a scan that cannot run is reported, never a failure
        return RU.check("S6", "S", "REPORT", binding=False, value=0, threshold=int(min_statements),
                        label="NOT_SCANNED", detail={"error": f"{type(ex_).__name__}: {str(ex_)[:200]}"})
    det = {"matches": matches[:50], "corpus": origin, "corpus_files": len(corpus),
           "min_statements": int(min_statements)}
    if not matches:
        return RU.check("S6", "S", "REPORT", binding=False, value=0, threshold=int(min_statements), detail=det)
    m = matches[0]
    more = f" (+{len(matches) - 1} more)" if len(matches) > 1 else ""
    val = f"{m['candidate']} ~ {m['trusted']} ({m['run']} statements){more}"
    return RU.check("S6", "S", "REPORT", binding=False, value=val[:200], threshold=int(min_statements),
                    label="TRUSTED_CODE_MATCH", detail=det)


__all__ = ["DEFAULT_MIN_STATEMENTS", "norm", "statements", "functions", "trusted_corpus", "find_matches", "s6_check"]
