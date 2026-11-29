"""Card review rounds (s9_design R3): a reviewer's rejection of the method card, the feedback that the card repair
session reads, and the gate of that session.

    approve --what card --reviewer R --decision reject --notes F [--date D]     (cli.py) writes
        work/feedback/card_r<k>.json     what card repair session k reads (staged by task.stage_card_feedback:
                                         pristine copy, gated): card_feedback()
        contract/card_review_r<k>.json   the rejection record (trusted zone, after the feedback was staged):
                                         rejection_record()
    session --stage card --round k       renders prompts/card_repair.txt; runner.run.preconditions() adds
                                         gate_problems(run, k)

k counts from 1 to runner.run.MAX_CARD_REPAIRS: rejection k opens card repair round k, and a further rejection is
refused by the CLI.  The approval (contract/card_review.json) is unchanged by all of this.

At most MAX_CARD_REPAIRS card repair sessions (s9_design R3).  Each round runs once: round_ran() is the one rule, for
the feedback sha256 of rejection k: the start mark result/sessions/card_r<k>.started, which run_session writes right
before the model call and closes with the exec_status, is open (a session killed mid-run) or closed with an
exec_status other than ENV_ERROR; or the session record result/sessions/card_r<k>.json has an exec_status other than
ENV_ERROR.  gate_problems() refuses a round that ran, and the CLI refuses rejection k + 1 until round k ran.  The first card session (round 0) never runs again once the card
was rejected or approved (first_session_problems): it would read every staged feedback/card_r*.json and the rejected
card, and it would rewrite tasks/card.txt, which the repair rounds point at.

Leak safety (CONF-4 for the card).  The findings are the errors of kit/cardcheck.check_card, run by the harness on the
pristine inputs with the registered policy and the sealed printed results (runner.run.check_artifact(detail=True)).
By construction only REPORTED_VALUE (and the warning REPORTED_LOW_ENTROPY; warnings are never staged) carries a
printed result: its message is replaced by REPORTED_MESSAGE, the path stays.  Every other message and path can echo
text of the card (a quote, a tag, a reference, a rule parameter value, an id, a count formula) or of the registered
policy (a component id, kind, role, rule family, or the value of an anchored rule constant, which is a paper input):
each number token in them that reproduces a sealed value (the sealed gate's own match, task._token_matches: equal, or
the value rounded to the token's digits; at least task.MIN_SEALED_DIGITS significant digits; inputs not exempt) is
replaced by PRINTED and each benchmark marker by REDACTED.  Shorter numbers stay: they are the agent's own card text,
policy inputs, pages and counts, and replacing one would itself tell the agent that it equals a printed result.  The
reviewer's notes are never rewritten: the leak, sealed
and solved gates of the staging refuse feedback whose notes hold a benchmark name, a printed result or a sealed value
(the rejection is then not recorded), and the same gates scan work/ (feedback/ included) again before every session.
Those shared gates skip numbers of fewer than task.MIN_SEALED_DIGITS significant digits (an iteration count) and know
no reference code, so the notes have a gate of their own (notes_problems; the CLI runs it before staging, run_session
again on the staged feedback before every card repair session): no number token that equals a non-input sealed value
whatever its digits, or rounds it to at least NOTES_MIN_DIGITS digits (a number right after an equation, page,
section, figure, table or reference word is a reference, not a value), and no line of the reference implementation
(papers/<paper_id>/*.py, the golden candidate tree tests/fixtures/candidates/<paper_id>/tree and its
method_card.approved.json: every code line of at least MIN_CODE_CHARS non-space characters, comments, docstrings and
prose fields left out).
"""
from __future__ import annotations

import io
import json
import math
import re
import tokenize
from pathlib import Path
from typing import Iterable, Mapping, Optional

from ..kit import rules as R
from . import task as T

FEEDBACK_SCHEMA = "ai4r-s9-card-feedback/1"
REJECTION_SCHEMA = "ai4r-s9-card-rejection/1"
PRINTED = "[printed value removed]"
REDACTED = "[redacted]"
REPORTED_CODES = frozenset({"REPORTED_VALUE", "REPORTED_LOW_ENTROPY"})
REPORTED_MESSAGE = "a number here equals a printed result: remove it (a printed result is never written in the card)"
MAX_NOTES_CHARS = 20000
MAX_FINDINGS = 200
MAX_MESSAGE_CHARS = 600
CARD_TASK_FILE = "tasks/card.txt"
_REJECTION_FILE = re.compile(r"^card_review_r([1-9][0-9]{0,3})\.json$")
_CODE = re.compile(r"^[A-Z][A-Z0-9_]{0,39}$")
# a number anywhere in a message, also right after a letter or an underscore (an id such as comp_0.8099); the sealed
# gate's own pattern (task._NUMBER) skips those, the scrub does not
_ANY_NUMBER = re.compile(r"(?<![\d.])-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")
STARTED_SUFFIX = ".started"         # result/sessions/card_r<k>.started (not *.json: run.session_records skips it)

# ---- the notes gate (notes_problems)
NOTES_MIN_DIGITS = 2                # a printed value rounded to at least this many significant digits is refused
MIN_CODE_CHARS = 25                 # a reference line counts when it keeps at least this many non-space characters
REPO_PACKAGE = Path(__file__).resolve().parents[1]           # paperflow/repro
PAPERS_DIR = REPO_PACKAGE / "papers"
GOLDEN_DIR = REPO_PACKAGE / "tests" / "fixtures" / "candidates"
_PAPER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")
_REF_TEXT_SUFFIXES = frozenset({".py", ".yaml", ".yml", ".json", ".txt", ".toml", ".cfg"})
# a number in the notes: as task._NUMBER, but also right after an underscore (x_17); not inside a word (IES134)
_NOTES_NUMBER = re.compile(r"(?<![A-Za-z\d.])-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")
_THOUSANDS = re.compile(r"(?<=\d)[,   ](?=\d{3}(?!\d))")
_REF_NUM = r"[A-Z]?\d+(?:\.\d+)*[a-z]?"
# a reference: Eq. (17), Eqs. (16)-(17), Eqs. 29-31, Sec. 5.3, §5.3, Fig. 13a, Table 2, p. 4, pp. 3-4, Ref. [17].
# Only the numbers right after the word, a dash range or a run of parenthesised equation numbers are references: in
# "Eq. (12) and 17 iterations" the 17 is checked.
_REF_SPAN = re.compile(
    r"(?<![A-Za-z])(?:(?:eqs?|eqns?|equations?|pages?|sections?|secs?|figures?|figs?|tables?|refs?|references?|"
    r"appendix|appendices|algorithms?|algs?|chapters?|theorems?|lemmas?|propositions?)\.?|(?:p|pp|ch|tab|app)\.|§)\s*"
    rf"(?:\(\s*{_REF_NUM}\s*\)(?:\s*(?:,|;|and|or|to|-|–|—)?\s*\(\s*{_REF_NUM}\s*\))*"
    r"|\[\s*\d+(?:\s*[,–-]\s*\d+)*\s*\]"
    rf"|{_REF_NUM}(?:[-–—]{_REF_NUM})?)", re.I)
# JSON / YAML fields whose value is prose (paper quotes, notes): a reviewer who quotes the paper is not pasting code
PROSE_KEYS = frozenset({"quote", "quotes", "note", "notes", "text", "description", "title", "caption", "summary",
                        "comment", "comments", "statement", "rationale", "why", "reason", "label", "name"})
_KEY_LINE = re.compile(r'^\s*(?:-\s+)?"?([A-Za-z_][\w.\-]*)"?\s*:\s*\S')


# ============================================================================================ names
def feedback_rel(round_k: int) -> str:
    """work-relative path of the feedback of card repair round k."""
    return f"feedback/card_r{int(round_k)}.json"


def rejection_name(round_k: int) -> str:
    return f"card_review_r{int(round_k)}.json"


def rejection_path(run, round_k: int) -> Path:
    return T.as_run(run).contract / rejection_name(round_k)


def rejection_rounds(run) -> list:
    """The rounds k of the rejection records in contract/ (card_review_r<k>.json), sorted."""
    d = T.as_run(run).contract
    if not d.is_dir():
        return []
    out = []
    for p in d.iterdir():
        m = _REJECTION_FILE.match(p.name)
        if m:
            out.append(int(m.group(1)))
    return sorted(out)


# ============================================================================================ scrub
def sealed_values(sealed: Iterable) -> list:
    """The sealed values a staged file must not reproduce: task.sealed_entries rows of a class other than 'input'
    with at least task.MIN_SEALED_DIGITS significant digits (the rows the sealed gate scans for)."""
    out = []
    for e in sealed or ():
        if not isinstance(e, Mapping) or e.get("class") == "input":
            continue
        v = e.get("value")
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        if T.value_digits(float(v)) >= T.MIN_SEALED_DIGITS:
            out.append(float(v))
    return out


def scrub_text(text, values: Iterable = (), markers: Iterable = ()) -> tuple:
    """(text, n): `text` with every number token that reproduces one of `values` (task._token_matches with rounding)
    replaced by PRINTED and every benchmark marker by REDACTED; n counts the replacements."""
    s = "" if text is None else str(text)
    vals = [float(v) for v in values]
    n = 0

    def repl(m):
        nonlocal n
        tok = m.group(0)
        sig = R.significant_digits(tok)
        if sig < T.MIN_SEALED_DIGITS:
            return tok
        try:
            tv = float(tok)
        except ValueError:
            return tok
        for v in vals:
            if T._token_matches(tv, sig, v, T.value_digits(v)):
                n += 1
                return PRINTED
        return tok
    if vals:
        s = _ANY_NUMBER.sub(repl, s)
    for mk in markers:
        if mk and mk in s:
            n += s.count(mk)
            s = s.replace(mk, REDACTED)
    return s, n


def safe_findings(errors: Iterable, sealed: Iterable = (), markers: Iterable = ()) -> tuple:
    """(findings, n_scrubbed): the harness check's errors as [{code, path, message}] for the agent (at most
    MAX_FINDINGS, messages at most MAX_MESSAGE_CHARS): REPORTED_* messages replaced by REPORTED_MESSAGE, then every
    path and message scrubbed (scrub_text)."""
    vals = sealed_values(sealed)
    marks = [m for m in markers if m]
    out, n = [], 0
    for e in list(errors or ())[:MAX_FINDINGS]:
        e = e if isinstance(e, Mapping) else {"message": str(e)}
        code = str(e.get("code") or "FINDING")
        if not _CODE.match(code):
            code, n = "FINDING", n + 1
        msg = str(e.get("message") or "")
        if code in REPORTED_CODES:
            msg, n = REPORTED_MESSAGE, n + 1
        path, k1 = scrub_text(e.get("path") or "$", vals, marks)
        msg, k2 = scrub_text(msg, vals, marks)
        n += k1 + k2
        out.append({"code": code, "path": path[:200], "message": msg[:MAX_MESSAGE_CHARS]})
    return out, n


def read_notes(path) -> str:
    """The reviewer's notes: a UTF-8 text file, CRLF read as LF, not empty, at most MAX_NOTES_CHARS characters.
    ValueError otherwise (the CLI reports it as a usage error)."""
    p = Path(path)
    if not p.is_file():
        raise ValueError(f"--notes {path}: not a file")
    try:
        text = p.read_bytes().decode("utf-8")
    except UnicodeDecodeError as e:
        raise ValueError(f"--notes {path}: not UTF-8 text ({e})")
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    if not text.strip():
        raise ValueError(f"--notes {path}: empty (a rejection says why)")
    if len(text) > MAX_NOTES_CHARS:
        raise ValueError(f"--notes {path}: {len(text)} characters (at most {MAX_NOTES_CHARS})")
    return text + "\n"


# ============================================================================================ notes gate
def _notes_numbers_text(notes) -> str:
    """The notes as the number check reads them: a Unicode minus as '-', thousands separators dropped (1,234)."""
    s = "" if notes is None else str(notes)
    return _THOUSANDS.sub("", s.replace("−", "-"))


def _notes_value_hit(tok_v: float, tok_sig: int, v: float) -> bool:
    """A number of the notes reproduces a sealed value: equal (task._same, sign ignored), or v rounded to the token's
    own significant digits when the token keeps at least NOTES_MIN_DIGITS of them and fewer than v has (978 for
    977.8123, 0.81 for 0.8099; the shared sealed gate wants at least max(3, digits(v) - 1) of them)."""
    if T._same(abs(tok_v), abs(v)):
        return True
    if NOTES_MIN_DIGITS <= tok_sig < T.value_digits(v):
        return T._same(abs(tok_v), abs(T._round_sig(v, tok_sig)), 1e-12)
    return False


def printed_in_notes(notes, sealed: Iterable = ()) -> list:
    """[(line, column, class, key)] of the number tokens of the notes that reproduce a sealed value of a class other
    than 'input', whatever its significant digits (an iteration count too; a sealed zero aside).  A number right after
    an equation, page, section, figure, table or reference word (_REF_SPAN) is a reference and is not checked."""
    rows = []
    for e in sealed or ():
        if not isinstance(e, Mapping) or e.get("class") == "input":
            continue
        v = e.get("value")
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)) or float(v) == 0.0:
            continue
        rows.append((float(v), e.get("class"), e.get("key")))
    hits = []
    if not rows:
        return hits
    for ln, line in enumerate(_notes_numbers_text(notes).split("\n"), 1):
        refs = [m.span() for m in _REF_SPAN.finditer(line)]
        for m in _NOTES_NUMBER.finditer(line):
            if any(a <= m.start() < b for a, b in refs):
                continue
            tok = m.group(0)
            try:
                tv = float(tok)
            except ValueError:
                continue
            sig = R.significant_digits(tok)
            for v, cls, key in rows:
                if _notes_value_hit(tv, sig, v):
                    hits.append((ln, m.start() + 1, cls, key))
                    break
    return hits


def reference_files(paper_id) -> list:
    """The reference implementation of a paper, which the notes must not repeat: papers/<paper_id>/*.py (the trusted
    reference), the text files of the golden candidate tree tests/fixtures/candidates/<paper_id>/tree and its
    method_card.approved.json (whichever exist)."""
    pid = str(paper_id or "")
    if not _PAPER_ID.match(pid) or ".." in pid:
        return []
    out = []
    pack = PAPERS_DIR / pid
    if pack.is_dir():
        out += sorted(p for p in pack.glob("*.py") if p.is_file())
    tree = GOLDEN_DIR / pid / "tree"
    if tree.is_dir():
        out += sorted(p for p in tree.rglob("*") if p.is_file() and "__pycache__" not in p.parts
                      and p.suffix in _REF_TEXT_SUFFIXES)
    card = GOLDEN_DIR / pid / "method_card.approved.json"
    if card.is_file():
        out.append(card)
    return out


def _norm(line: str) -> str:
    return re.sub(r"\s+", "", line).rstrip(",")


def _py_code_lines(text: str) -> list:
    """[(lineno, line)] of the code lines of Python source: lines on which a NAME or NUMBER token starts (docstrings,
    string-only continuation lines and comment lines are not code), each cut at its comment."""
    lines = text.split("\n")              # the rows tokenize counts (splitlines also splits at \f,  , ...)
    code, cut = set(), {}
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type in (tokenize.NAME, tokenize.NUMBER):
                code.add(tok.start[0])
            elif tok.type == tokenize.COMMENT:
                cut[tok.start[0]] = tok.start[1]
    except (tokenize.TokenError, SyntaxError, ValueError):
        code = {i for i, x in enumerate(lines, 1) if x.strip() and not x.lstrip().startswith(("#", '"', "'"))}
        cut = {}
    return [(i, lines[i - 1][:cut[i]] if i in cut else lines[i - 1]) for i in sorted(code) if 0 < i <= len(lines)]


def _data_lines(text: str) -> list:
    """[(lineno, line)] of the `key: value` lines of a JSON, YAML or other text file whose key is not a prose field
    (PROSE_KEYS: a paper quote in the golden card is not code)."""
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        m = _KEY_LINE.match(line)
        if m and m.group(1).lower() not in PROSE_KEYS:
            out.append((i, line))
    return out


def reference_lines(files: Iterable = ()) -> list:
    """[(path, lineno, normalised line)]: the code lines (.py) or key lines (other files) of the reference files that
    keep at least MIN_CODE_CHARS characters once whitespace is removed."""
    out = []
    for p in files or ():
        p = Path(p)
        try:
            text = p.read_bytes().decode("utf-8", errors="replace")
        except OSError:
            continue
        for i, line in (_py_code_lines(text) if p.suffix == ".py" else _data_lines(text)):
            n = _norm(line)
            if len(n) >= MIN_CODE_CHARS:
                out.append((p, i, n))
    return out


def _shown(p) -> str:
    try:
        return Path(p).resolve().relative_to(REPO_PACKAGE.parents[1]).as_posix()
    except ValueError:
        return Path(p).name


def code_in_notes(notes, files: Iterable = ()) -> list:
    """[(notes line, reference file, reference line)]: the notes lines that hold a whole reference line (whitespace
    ignored, so re-indented or numbered pastes count)."""
    refs = reference_lines(files)
    if not refs:
        return []
    lines = [_norm(x) for x in ("" if notes is None else str(notes)).split("\n")]
    blob = "\n".join(lines)
    hits, seen = [], set()
    for p, i, n in refs:
        if n not in blob:
            continue
        for ln, x in enumerate(lines, 1):
            if n in x and ln not in seen:
                seen.add(ln)
                hits.append((ln, _shown(p), i))
                break
    return sorted(hits)


def notes_problems(notes, *, sealed: Iterable = (), paper_id=None, reference: Optional[Iterable] = None) -> list:
    """The notes gate ([] = the notes may reach the agent): each number that reproduces a printed result
    (printed_in_notes) and each line of the reference implementation (code_in_notes over reference_files(paper_id),
    or over `reference`).  The messages name the notes line, never the value."""
    out = []
    for ln, col, cls, key in printed_in_notes(notes, sealed):
        out.append(f"notes line {ln}, column {col}: a number equals a printed result ({cls}"
                   f"{', ' + str(key) if key else ''})")
    files = reference_files(paper_id) if reference is None else list(reference)
    for ln, path, i in code_in_notes(notes, files):
        out.append(f"notes line {ln} repeats line {i} of {path} (reference implementation)")
    return out


def staged_notes_problems(run, round_k: int, sealed: Iterable = (), reference: Optional[Iterable] = None) -> list:
    """The notes gate on the staged feedback of card repair round k (work/feedback/card_r<k>.json), which
    run_session checks again before every card repair session: a value sealed after the rejection is caught too."""
    run = T.as_run(run)
    rel = feedback_rel(round_k)
    try:
        doc = json.loads((run.work / rel).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [f"work/{rel} cannot be read ({type(e).__name__})"]
    notes = doc.get("notes") if isinstance(doc, Mapping) else None
    return notes_problems(notes if isinstance(notes, str) else "", sealed=sealed, paper_id=run.paper_id,
                          reference=reference)


# ============================================================================================ documents
def card_feedback(errors: Iterable, notes: str, *, round_k: int, paper_id: str, card_sha256: str,
                  sealed: Iterable = (), markers: Iterable = ()) -> tuple:
    """(feedback document, n_scrubbed) of card repair round k: the scrubbed findings and the reviewer's notes as
    given (the staging gates refuse notes that hold printed results, sealed values or benchmark names)."""
    errors = list(errors or ())
    findings, n = safe_findings(errors, sealed, markers)
    doc = {"schema": FEEDBACK_SCHEMA, "paper_id": paper_id, "round": int(round_k), "card_sha256": card_sha256,
           "findings": findings, "n_findings": len(errors), "notes": str(notes),
           "note": "findings: the errors the trusted check reports on the rejected card (code, path in the card, "
                   "message; printed values are never shown); notes: the reviewer's notes"}
    return doc, n


def rejection_record(run, *, round_k: int, card_sha256: str, reviewer: str, date: str, cardcheck_ok: bool,
                     error_codes: Iterable, findings: list, n_findings: int, notes: str,
                     feedback_sha256: str) -> dict:
    """contract/card_review_r<k>.json: the reviewer's rejection that opens card repair round k."""
    run = T.as_run(run)
    return {"schema": REJECTION_SCHEMA, "what": "card", "decision": "reject", "run_id": run.run_id,
            "paper_id": run.paper_id, "round": int(round_k), "sha256": card_sha256, "reviewer": reviewer,
            "date": date, "cardcheck": {"ok": bool(cardcheck_ok), "error_codes": sorted(set(error_codes))},
            "findings": list(findings), "n_findings": int(n_findings), "notes": notes,
            "notes_sha256": T.sha256_bytes(notes.encode("utf-8")),
            "feedback": {"path": f"work/{feedback_rel(round_k)}", "sha256": feedback_sha256}}


def read_rejection(run, round_k: int) -> tuple:
    """(record or None, problems): contract/card_review_r<k>.json checked as a rejection of this run's card for
    round k (schema, what, decision, round, paper_id, reviewer, date, feedback sha256)."""
    run = T.as_run(run)
    p = rejection_path(run, round_k)
    if not p.is_file() or p.is_symlink():
        return None, [f"contract/{p.name} is missing"]
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, [f"contract/{p.name} is not JSON ({type(e).__name__})"]
    if not isinstance(doc, Mapping):
        return None, [f"contract/{p.name} is not a JSON object"]
    bad = []
    for k, want in (("schema", REJECTION_SCHEMA), ("what", "card"), ("decision", "reject"), ("round", int(round_k)),
                    ("paper_id", run.paper_id)):
        if doc.get(k) != want:
            bad.append(f"{k} {doc.get(k)!r} != {want!r}")
    if not (isinstance(doc.get("reviewer"), str) and doc["reviewer"].strip()):
        bad.append("no reviewer")
    if not (isinstance(doc.get("date"), str) and re.match(r"^\d{4}-\d{2}-\d{2}", doc["date"])):
        bad.append("no date")
    fsha = (doc.get("feedback") or {}).get("sha256") if isinstance(doc.get("feedback"), Mapping) else None
    if not (isinstance(fsha, str) and re.match(r"^[0-9a-f]{64}$", fsha)):
        bad.append("no feedback sha256")
    if bad:
        return None, [f"contract/{p.name}: " + "; ".join(bad)]
    return dict(doc), []


# ============================================================================================ rounds run
def _json_object(p: Path) -> Optional[dict]:
    """A regular file (no link) holding a JSON object, else None."""
    if not p.is_file() or p.is_symlink():
        return None
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return dict(doc) if isinstance(doc, Mapping) else None


def session_path(run, round_k: int) -> Path:
    return T.as_run(run).result / "sessions" / f"card_r{int(round_k)}.json"


def started_path(run, round_k: int) -> Path:
    """result/sessions/card_r<k>.started: written by run_session right before the model call of card repair round k,
    closed with the exec_status when the session ends (a session killed mid-run leaves it open)."""
    return T.as_run(run).result / "sessions" / f"card_r{int(round_k)}{STARTED_SUFFIX}"


def mark_started(run, round_k: int, *, feedback_sha256: str, label: str, started_utc: str,
                 exec_status: Optional[str] = None, finished_utc: Optional[str] = None) -> str:
    """Write (exec_status None: open) or close the start mark of card repair round k; returns its run-relative path."""
    run = T.as_run(run)
    p = started_path(run, round_k)
    p.parent.mkdir(parents=True, exist_ok=True)
    doc = {"schema": "ai4r-s9-card-round-start/1", "run_id": run.run_id, "label": label, "round": int(round_k),
           "feedback_sha256": feedback_sha256, "started_utc": started_utc, "exec_status": exec_status,
           "finished_utc": finished_utc}
    p.write_bytes((json.dumps(doc, indent=1, sort_keys=True) + "\n").encode("utf-8"))
    return p.relative_to(run.path).as_posix()


def round_ran(run, round_k: int) -> bool:
    """Card repair round k has run (it counts against MAX_CARD_REPAIRS and does not run again): the reviewer's
    rejection for round k is valid, and for its feedback sha256 either the start mark is open or closed with an
    exec_status other than ENV_ERROR (the model call was made; a session killed mid-run leaves the mark open), or the
    session record result/sessions/card_r<k>.json has an exec_status other than ENV_ERROR.  A session that ended in
    ENV_ERROR (no model call, or an interrupted or unavailable backend) does not count; a record or mark of another
    feedback (an older rejection) does not count either."""
    run = T.as_run(run)
    rec, _ = read_rejection(run, round_k)
    if rec is None:
        return False
    want = rec["feedback"]["sha256"]
    mark = _json_object(started_path(run, round_k))
    if mark is not None and mark.get("feedback_sha256") == want and mark.get("exec_status") != "ENV_ERROR":
        return True
    s = _json_object(session_path(run, round_k))
    rep = s.get("card_repair") if s is not None else None
    return (isinstance(rep, Mapping) and rep.get("feedback_sha256") == want
            and s.get("exec_status") not in (None, "ENV_ERROR"))


# ============================================================================================ gate
def first_session_problems(run) -> list:
    """Blockers of the first card session (round 0) once the card was reviewed.  After a rejection (a rejection record,
    or card feedback staged in pristine/) it would read every feedback/card_r*.json and the rejected card, rewrite
    tasks/card.txt, and could be rerun without limit: the next session is card repair round k, or the review.  After
    the approval the card is settled."""
    run = T.as_run(run)
    out = []
    done = rejection_rounds(run)
    fb = run.pristine / "feedback"
    staged = sorted(p.name for p in fb.glob("card_r*.json")) if fb.is_dir() else []
    if done or staged:
        k = max(done) if done else None
        if k is not None and not round_ran(run, k):
            nxt, cmd = (f"run card repair round {k}",
                        f"python -m paperflow.repro session --stage card --round {k} --run {run.run_id}")
        else:
            nxt, cmd = ("review the card: approve it, or reject it again",
                        f"python -m paperflow.repro approve --what card --reviewer R --run {run.run_id}")
        what = ", ".join(f"contract/{rejection_name(r)}" for r in done) or "feedback " + ", ".join(staged)
        out.append({"id": "card_rejected", "kind": "card_review",
                    "message": f"the card was rejected ({what}): the first card session does not run again (it "
                               f"would read the reviewer's feedback and rewrite {CARD_TASK_FILE}); {nxt}",
                    "command": cmd})
    if (run.contract / "card_review.json").exists():
        out.append({"id": "card_approved", "kind": "other",
                    "message": "the method card is already approved (contract/card_review.json): no card session "
                               "after the approval"})
    return out


def gate_problems(run, round_k: int) -> list:
    """Blockers (runner.run.preconditions format) of card repair session k: a rejection record for round k and the
    feedback it staged (pristine/feedback/card_r<k>.json, which refresh_staged restores into work/ before the
    session, with the sha256 the record names); round k has not run yet (round_ran: one session per round); no later
    rejection (that round is superseded), no approved card, and the first card session ran (tasks/card.txt, which the
    repair prompt points at)."""
    run = T.as_run(run)
    k = int(round_k)
    out = []
    reject_cmd = (f"python -m paperflow.repro approve --what card --reviewer R --decision reject --notes NOTES "
                  f"--run {run.run_id}")
    rec, probs = read_rejection(run, k)
    if rec is None:
        out.append({"id": "card_rejection", "kind": "card_review",
                    "message": f"card repair round {k} needs the reviewer's rejection for round {k}: "
                               + "; ".join(probs), "command": reject_cmd})
    elif round_ran(run, k):
        out.append({"id": "card_round_done", "kind": "card_review",
                    "message": f"card repair round {k} has run (result/sessions/card_r{k}.json or its start mark "
                               f"card_r{k}{STARTED_SUFFIX}): one session per card repair round (s9_design R3); "
                               "review the card: approve it, or reject it again while rounds remain",
                    "command": f"python -m paperflow.repro approve --what card --reviewer R --run {run.run_id}"})
    rel = feedback_rel(k)
    fp = run.pristine / rel
    if not fp.is_file() or fp.is_symlink() or T.linked_component(fp, run.pristine) is not None:
        out.append({"id": "card_feedback", "kind": "card_review",
                    "message": f"work/{rel} (the reviewer's feedback for card repair round {k}) was never staged",
                    "command": reject_cmd})
    elif rec is not None and T.sha256_file(fp) != rec["feedback"]["sha256"]:
        out.append({"id": "card_feedback", "kind": "integrity",
                    "message": f"pristine/{rel} is not the feedback the rejection of round {k} staged (sha256)"})
    if rejection_path(run, k + 1).exists():
        out.append({"id": "card_round", "kind": "other",
                    "message": f"card repair round {k} is superseded: the card was rejected again "
                               f"({rejection_name(k + 1)}); run round {k + 1}"})
    if (run.contract / "card_review.json").exists():
        out.append({"id": "card_approved", "kind": "other",
                    "message": "the method card is already approved (contract/card_review.json): no card repair "
                               "round after the approval"})
    if not (run.pristine / CARD_TASK_FILE).is_file():
        out.append({"id": "card_first", "kind": "other",
                    "message": f"the card session has not run ({CARD_TASK_FILE}, which the card repair task "
                               "points at, is missing)"})
    return out


def rejected_sha256(run, round_k: int) -> Optional[str]:
    """The sha256 of the card rejected for round k (None without a valid record)."""
    rec, _ = read_rejection(run, round_k)
    return rec.get("sha256") if rec else None


__all__ = ["FEEDBACK_SCHEMA", "REJECTION_SCHEMA", "PRINTED", "REDACTED", "REPORTED_CODES", "REPORTED_MESSAGE",
           "MAX_NOTES_CHARS", "CARD_TASK_FILE", "STARTED_SUFFIX", "NOTES_MIN_DIGITS", "MIN_CODE_CHARS", "PROSE_KEYS",
           "feedback_rel", "rejection_name", "rejection_path", "rejection_rounds", "sealed_values", "scrub_text",
           "safe_findings", "read_notes", "printed_in_notes", "reference_files", "reference_lines", "code_in_notes",
           "notes_problems", "staged_notes_problems", "card_feedback", "rejection_record", "read_rejection",
           "session_path", "started_path", "mark_started", "round_ran", "first_session_problems", "gate_problems",
           "rejected_sha256"]
