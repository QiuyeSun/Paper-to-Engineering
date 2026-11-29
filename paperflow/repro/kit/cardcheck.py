"""Deterministic checker of a method card (ai4r-method-card/1); run by the agent in session A and by the harness.

    python kit/cardcheck.py out/method_card.json [--paper paper/] [--params inputs/params.canonical.json]
        [--ledger inputs/ledger_draft.json] [--cases inputs/cases] [--json report.json]
    trusted side only: [--reported reported.json] [--policy policy.json]

Checks (E error, W warning):
  E SCHEMA            the JSON schema (ai4r_schema / paperflow.repro.schema)
  E INPUT_SHA         inputs.params_sha256 / markdown_sha256 = sha256 of params.canonical.json / paper/full.md
  E TAG_MISSING       every cited tag n (anchors, equations) occurs as \\tag{n} in paper/pages.md
  E TAG_PAGE          ... on the cited page (<!-- page N --> markers)
  E QUOTE_NOT_FOUND   every quote (<= 160 chars) is in the paper (paperflow.read.validate normaliser)
  E QUOTE_PAGE        ... on the cited page
  E REF_UNRESOLVED    stop.tol_ref and declared_choices[].ledger_ref resolve to a canonical key of the parameter table
                      or the ledger, a ledger id, or a declared choice ('choice:<id>' or the id)
  E RULE_PARAM        rule_params names and values fit the registered rule family (api.library); a required
                      parameter is anchored or declared as a choice (id '<param>' or '<component>.<param>')
  E DUPLICATE_ID / UNKNOWN_REFERENCE / JACOBIAN_BLOCK   ids unique, cross references exist, neglected Jacobian
                      blocks name equation blocks (rows) and unknown blocks (cols)
  E REPORTED_VALUE    (with --reported) no number in the card equals a printed result (W for low-entropy values)
  E POLICY_MISMATCH   (with --policy) components, kinds, roles, rule families and anchored constants equal the
                      registered policy
  E COUNT_NEGATIVE    (with --cases, default inputs/cases/*.json when that directory exists; S9 harden round 6, K2)
                      every unknowns[].count_formula gives >= 0 on every original case that has the block's carrier;
                      the absent-carrier rule of S5 applies: a formula naming only counts of carriers the case does not
                      have (Liu's 'n_bus - 1' on the heat-only SINCAL state) is that carrier's block and is not
                      checked; a case without coupling units has no coupling carrier (S9 harden round 7, FP-6: a
                      coordinator's 'n_coupling - 2' or 'n_coupling_chp_extraction' outer unknowns are not checked on
                      Liu's SINCAL and IPSA states, where no coordinator runs)
  E COUNT_FORMULA     ... and it is an integer count expression over the case's counts (S5 cannot evaluate it
                      otherwise); n_coupling_<kind> is 0 on a case without units of that kind
  W COUNT_LITERAL     (kit gap G2; always, with or without --cases) a count formula holds an integer literal >= 2, a
                      sub-expression of literals only that is (1 + 1), or a constant offset (its value with every count
                      0) of magnitude >= 2 ('n_bus - 1 - 1'): such a number may encode an element count of the given
                      case (both Codex Liu cards wrote 'n_heat_node - 3', 3 being Barry's heat sources) and then fails
                      S5 on transfer cases with other counts.  A warning, not an error: 'n_bus - 1' (Liu Table 1), '1'
                      and 'n_bus - n_ref' do not warn, and 'n_coupling - 2' warns although its 2 can be a constant of
                      the method (the two slack units, electric and heat, of every coupled Liu case): the checker cannot
                      tell a method constant from a case count, the author confirms it in notes and the reviewer
                      decides
S5 (the formulation's unknowns and residual blocks against the card) is computed here too, so that the evaluator
(eval/structure.py) and kit/dev_check.py run one function: s5_problems(card_component, probe_doc, case_doc).
Exit code 0 = no errors, 1 = errors, 2 = usage.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import operator
import re
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __package__:
    from . import rules as R
else:
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    import rules as R  # type: ignore

_PAGE = re.compile(r"<!--\s*page\s+(\d+)\s*-->")
_NUMBER = re.compile(r"(?<![A-Za-z_\d.])-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")
_REFS = re.compile(r"\\tag\s*\{[^{}]*\}|\[\s*\d+(?:\s*[,;\-]\s*\d+)*\s*\]|"
                   r"\b(?:fig(?:ure)?s?|tables?|eqs?|equations?|sec(?:tion)?s?|refs?|pages?|p)\.?\s*\(?\s*\d+[a-z]?\)?",
                   re.I)


# ===================================================================================================== imports
def schema_module():
    if __package__:
        from .. import schema as S
        return S
    import ai4r_schema as S  # type: ignore
    return S


def library_module():
    if __package__:
        from ..api import library as L
        return L
    import ai4r_method_api.library as L  # type: ignore
    return L


def normaliser():
    """(module with Corpus, name): paperflow.read.validate, the staged copy, or None (fallback)."""
    try:
        from paperflow.read import validate as V  # type: ignore
        return V, "paperflow.read.validate"
    except ImportError:
        pass
    try:
        import pf_read_validate as V  # type: ignore
        return V, "pf_read_validate"
    except ImportError:
        return None, "fallback"


# ===================================================================================================== paper
class _FallbackCorpus:
    def __init__(self, texts, pages):
        self.n = [self.norm(t) for t in texts if t]
        self.pages = {k: self.norm(t) for k, t in pages.items()}

    @staticmethod
    def norm(s):
        s = unicodedata.normalize("NFKC", str(s))
        return re.sub(r"\s+", " ", s).strip().casefold()

    def match(self, quote):
        q = self.norm(quote)
        return "exact" if q and any(q in t for t in self.n) else None

    def pages_of(self, quote):
        q = self.norm(quote)
        return sorted(k for k, t in self.pages.items() if q and q in t)


class Paper:
    def __init__(self, paper_dir):
        d = Path(paper_dir)
        self.full = (d / "full.md").read_text(encoding="utf-8") if (d / "full.md").is_file() else ""
        self.pages_text = (d / "pages.md").read_text(encoding="utf-8") if (d / "pages.md").is_file() else ""
        if not self.full and not self.pages_text:
            raise FileNotFoundError(f"no full.md or pages.md in {d}")
        self.pages = {}
        cur, buf = None, []
        for line in self.pages_text.splitlines():
            m = _PAGE.search(line)
            if m:
                if cur is not None:
                    self.pages[cur] = "\n".join(buf)
                cur, buf = int(m.group(1)), []
                continue
            buf.append(line)
        if cur is not None:
            self.pages[cur] = "\n".join(buf)
        V, self.normaliser = normaliser()
        if V is not None:
            self.corpus = V.Corpus([self.full, self.pages_text], self.pages, {})
        else:
            self.corpus = _FallbackCorpus([self.full, self.pages_text], self.pages)
        md = self.full.encode("utf-8") if self.full else self.pages_text.encode("utf-8")
        self.markdown_sha256 = hashlib.sha256(md).hexdigest()

    @staticmethod
    def _tag_rx(tag: str):
        return re.compile(r"\\tag\s*\{\s*" + re.escape(str(tag)) + r"\s*\}")

    def tag_pages(self, tag: str) -> list:
        rx = self._tag_rx(tag)
        return sorted(p for p, t in self.pages.items() if rx.search(t))

    def has_tag(self, tag: str) -> bool:
        rx = self._tag_rx(tag)
        return bool(rx.search(self.pages_text) or rx.search(self.full))

    def tags(self) -> list:
        return sorted(set(re.findall(r"\\tag\s*\{\s*([^{}\s]+)\s*\}", self.pages_text or self.full)))


# ===================================================================================================== helpers
def param_keys(doc) -> set:
    """Canonical keys of a parameter table (canonical_extraction {'cands': ...}, {'items': ...}, {'params': [...]})."""
    if not isinstance(doc, dict):
        return set()
    for k in ("cands", "items"):
        if isinstance(doc.get(k), dict):
            return set(doc[k])
    if isinstance(doc.get("params"), list):
        return {p.get("key") for p in doc["params"] if isinstance(p, dict)}
    return {k for k in doc if isinstance(k, str) and R.INPUT_KEY.match(k)}


def reported_numbers(doc) -> list:
    """Numbers of printed results from a list, {'results': [...]} (paperflow.read.references) or
    {'reported_results': [...]}."""
    vals = []
    if isinstance(doc, dict):
        doc = doc.get("results", doc.get("reported_results", []))
    for r in doc or []:
        v = r.get("value") if isinstance(r, dict) else r
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            vals.append(float(v))
    return vals


def _low_entropy(v: float, text: str = None) -> bool:
    a = abs(v)
    sig = R.significant_digits(text if text else repr(v))
    return (float(a).is_integer() and a < 100) or sig <= 2


def card_numbers(card) -> list:
    """(path, value, text) for every number in the card: numeric values and numbers inside strings (anchor pages,
    tags and references to equations, figures, tables, sections and citations excluded)."""
    out = []

    def walk(x, path):
        if isinstance(x, bool) or x is None:
            return
        if isinstance(x, (int, float)):
            if not path.endswith((".page", ".tag")):
                out.append((path, float(x), repr(x)))
        elif isinstance(x, str):
            if path.endswith((".tag", ".tol_ref", ".ledger_ref", ".id", ".x0_rule", ".values_ref", ".compare_to")) \
                    or ".inputs." in path:
                return
            for m in _NUMBER.finditer(_REFS.sub(" ", x)):
                try:
                    out.append((path, float(m.group(0)), m.group(0)))
                except ValueError:
                    pass
        elif isinstance(x, dict):
            for k, v in x.items():
                walk(v, f"{path}.{k}")
        elif isinstance(x, list):
            for i, v in enumerate(x):
                walk(v, f"{path}[{i}]")
    walk(card, "$")
    return out


# ===================================================================================================== counts (S5)
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.FloorDiv: operator.floordiv}


def count_context(case: dict) -> dict:
    """Integer counts a card's unknowns[].count_formula may use: n_bus, n_pq, n_pv, n_ref, n_gen, n_branch;
    n_<carrier>_<list key without s> for heat/cold/gas lists (n_heat_node, n_heat_pipe, ...); n_coupling and
    n_coupling_<kind> (eval_count: 0 for a kind the case has no unit of)."""
    ctx = {}
    car = case.get("carriers") or {}
    el = car.get("electric")
    if el:
        bus = el.get("bus") or []
        types = [int(round(b[1])) for b in bus if len(b) > 1]
        ctx.update({"n_bus": len(bus), "n_pq": types.count(1), "n_pv": types.count(2), "n_ref": types.count(3),
                    "n_gen": len(el.get("gen") or []), "n_branch": len(el.get("branch") or [])})
    for c in ("heat", "cold", "gas"):
        net = car.get(c)
        if not net:
            continue
        for k, v in net.items():
            if isinstance(v, list):
                ctx[f"n_{c}_{k[:-1] if k.endswith('s') else k}"] = len(v)
    units = car.get("coupling") or []
    ctx["n_coupling"] = len(units)
    for u in units:
        key = f"n_coupling_{re.sub(r'[^a-z0-9_]', '_', str(u.get('kind', '')).lower())}"
        ctx[key] = ctx.get(key, 0) + 1
    return ctx


def eval_count(formula: str, ctx: dict) -> int:
    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, int) and not isinstance(n.value, bool):
            return n.value
        if isinstance(n, ast.Name):
            if n.id not in ctx:
                if _COUPLING_KIND.match(n.id) and "n_coupling" in ctx:
                    return 0                     # FP-6: a case without units of that kind has none of them
                raise KeyError(f"unknown count {n.id!r}; known: {sorted(ctx)}")
            return int(ctx[n.id])
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
            return -ev(n.operand)
        raise ValueError(f"not an integer count expression: {formula!r}")
    return int(ev(ast.parse(formula, mode="eval")))


ELECTRIC_COUNTS = ("n_bus", "n_pq", "n_pv", "n_ref", "n_gen", "n_branch")
_COUPLING_KIND = re.compile(r"^n_coupling_[a-z0-9_]+$")
CARRIER_LISTS = {"heat": ("node", "pipe"), "cold": ("node", "pipe"), "gas": ("node", "pipe", "compressor", "source")}


def count_context_with_absent(case_doc) -> tuple:
    """(ctx, absent): count_context plus zero counts for the carriers the case does not have (INTEG: a card describes
    the whole method, while a registered state may hold one carrier only, e.g. Liu's heat-only SINCAL and
    electric-only IPSA states; the blocks of an absent carrier have zero components and may be left out).  A case
    without coupling units lists 'coupling' as absent (S9 harden round 7, FP-6): n_coupling and every
    n_coupling_<kind> are its counts."""
    ctx = dict(count_context(case_doc))
    car = case_doc.get("carriers") or {}
    absent = [] if car.get("coupling") else ["coupling"]
    if not car.get("electric"):
        absent.append("electric")
        for k in ELECTRIC_COUNTS:
            ctx.setdefault(k, 0)
    for c, lists in CARRIER_LISTS.items():
        if not car.get(c):
            absent.append(c)
            for k in lists:
                ctx.setdefault(f"n_{c}_{k}", 0)
    return ctx, absent


def absent_count_keys(absent) -> set:
    """The count names count_context_with_absent sets to zero for the absent carriers (for 'coupling': n_coupling;
    names_of_absent also takes every n_coupling_<kind> then)."""
    out = set()
    for c in absent:
        if c == "electric":
            out |= set(ELECTRIC_COUNTS)
        if c == "coupling":
            out.add("n_coupling")
        for k in CARRIER_LISTS.get(c, ()):
            out.add(f"n_{c}_{k}")
    return out


def formula_names(formula) -> set:
    return set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", str(formula)))


def names_of_absent(names, absent) -> bool:
    """True when every name is a count of a carrier the case does not have (S5's absent-carrier rule)."""
    gone = absent_count_keys(absent)
    return bool(names) and all(n in gone or ("coupling" in absent and _COUPLING_KIND.match(n)) for n in names)


def of_absent_carrier(formula, absent) -> bool:
    """True when a count formula names only counts of carriers the case does not have (S5's absent-carrier rule, S9
    harden round 5 FP-3): the block belongs to a carrier this case does not have."""
    return names_of_absent(formula_names(formula), absent)


def count_formula_problems(card, cases) -> list:
    """K2 (S9 harden round 6): [(code, path, message)] for every unknowns[].count_formula that gives a negative count
    (COUNT_NEGATIVE) or cannot be evaluated (COUNT_FORMULA) on an original case that has the block's carrier.  `cases`
    is {name: ai4r-s9-case document} or a list of documents.  S9 harden round 7 (FP-6): the coupling units are a
    carrier of their own (count_context_with_absent lists 'coupling' as absent on a case without units, so a count
    naming only n_coupling / n_coupling_<kind> is that carrier's block there), and n_coupling_<kind> is 0 on a case
    without units of that kind (eval_count)."""
    items = sorted(cases.items()) if isinstance(cases, dict) else [(str(i), c) for i, c in enumerate(cases or ())]
    out = []
    for name, case in items:
        if not isinstance(case, dict):
            continue
        ctx, absent = count_context_with_absent(case)
        cid = case.get("case_id") or name
        for i, comp in enumerate(card.get("components") or []):
            for j, u in enumerate(comp.get("unknowns") or []):
                f = u.get("count_formula")
                path = f"$.components[{i}].unknowns[{j}].count_formula"
                if of_absent_carrier(f, absent):
                    continue                       # the block of a carrier this case does not have
                try:
                    v = eval_count(str(f), ctx)
                except Exception as e:             # noqa: BLE001 - reported as a card error
                    out.append(("COUNT_FORMULA", path, f"{comp.get('id')}.{u.get('block')}: {f!r} cannot be evaluated "
                                                       f"on case {cid}: {e}"[:400]))
                    continue
                if v < 0:
                    out.append(("COUNT_NEGATIVE", path, f"{comp.get('id')}.{u.get('block')}: {f!r} gives {v} on case "
                                                        f"{cid}, which has the block's carrier"))
    return out


COUNT_LITERAL_MIN = 2


def count_literals(formula) -> list:
    """Kit gap G2: the numbers of a count formula that cannot be a structural constant, as written: every integer
    literal >= COUNT_LITERAL_MIN in absolute value, every sub-expression of literals only whose value is (1 + 1), and
    the formula's constant offset (its value with every count 0) when that is (n_bus - 1 - 1); [] for a formula
    without such a number or one that does not parse (COUNT_FORMULA reports that).  'n_bus - 1' (all buses but the
    slack, Liu Table 1), '1' and 'n_bus - n_ref' give []; 'n_heat_node - 3' gives ['3']."""
    text = str(formula)
    try:
        tree = ast.parse(text, mode="eval")
    except (SyntaxError, ValueError):
        return []
    out = []

    def is_int(n):
        return isinstance(n, ast.Constant) and isinstance(n.value, int) and not isinstance(n.value, bool)

    def value(n):
        """The value of a sub-expression of integer literals only, else None."""
        if is_int(n):
            return n.value
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
            v = value(n.operand)
            return None if v is None else -v
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            a, b = value(n.left), value(n.right)
            if a is None or b is None:
                return None
            try:
                return _OPS[type(n.op)](a, b)
            except ZeroDivisionError:
                return None
        return None

    def walk(n):
        v = value(n)
        if v is not None and (abs(v) >= COUNT_LITERAL_MIN or
                              any(is_int(c) and abs(c.value) >= COUNT_LITERAL_MIN for c in ast.walk(n))):
            seg = ast.get_source_segment(text, n)
            out.append(seg.strip() if seg else repr(v))
            return
        for c in ast.iter_child_nodes(n):
            walk(c)
    walk(tree.body)
    if not out:
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        try:
            offset = eval_count(text, {k: 0 for k in names}) if names else None
        except Exception:                               # noqa: BLE001 - a division by a zero count: no offset
            offset = None
        if offset is not None and abs(offset) >= COUNT_LITERAL_MIN:
            out.append(f"the constant offset {offset}")
    return out


def count_literal_problems(card) -> list:
    """G2: [(code 'COUNT_LITERAL', path, message)] for every unknowns[].count_formula with a number count_literals
    finds (a cardcheck warning, never an error: a constant of the method itself, such as the two slack units every
    coupled case of a method has, is honest and stays allowed)."""
    out = []
    for i, comp in enumerate(card.get("components") or []):
        for j, u in enumerate(comp.get("unknowns") or []):
            f = u.get("count_formula")
            lits = count_literals(f)
            if lits:
                out.append(("COUNT_LITERAL", f"$.components[{i}].unknowns[{j}].count_formula",
                            f"{comp.get('id')}.{u.get('block')}: {f!r} holds {', '.join(lits)}: a number that encodes "
                            "an element count of the given case (for example its number of heat sources) fails on "
                            "transfer cases with other counts (S5 counts the block on each case); counts must follow "
                            "from the case counts (n_heat_node, n_bus, n_coupling_<kind>, ...).  Keep the number only "
                            "if it is a constant of the method itself and say so in notes"))
    return out


def s5_problems(card_component, probe_doc, case_doc) -> list:
    """S5 (the evaluator's eval/structure.s5_check and kit/dev_check): the formulation's unknowns and residual blocks
    (probe.json layout, eq_blocks, eq_refs) against one approved card component on one original case.

    Rules: every card unknown block exists in the layout with exactly eval_count(count_formula) components and the
    layout has no other block; every card equation maps to exactly one residual block (eq_refs[block] = equation id,
    the block named by the card equation) and every residual block maps to a card equation.  On a state without one
    of the card's carriers (Liu's heat-only SINCAL, electric-only IPSA), a block whose count formula names only counts
    of the absent carriers is that carrier's block: it may be left out, or present with zero components, whatever its
    formula gives there (S9 harden round 5, FP-3: Liu Table 1 counts such as 'n_bus - 1', all busbars but the slack,
    give -1 on SINCAL); any block whose formula gives <= 0 on such a state may be left out as well."""
    probs = []
    layout = {b["name"]: int(b["size"]) for b in (probe_doc.get("layout") or {}).get("blocks", [])}
    eqb = {b["name"]: int(b["size"]) for b in (probe_doc.get("eq_blocks") or {}).get("blocks", [])}
    refs = dict(probe_doc.get("eq_refs") or {})
    ctx, absent = count_context_with_absent(case_doc)
    card_blocks = []
    zero_blocks = 0
    for u in card_component.get("unknowns") or []:
        card_blocks.append(u["block"])
        try:
            want = eval_count(u["count_formula"], ctx)
        except Exception as e:  # noqa: BLE001
            probs.append(f"unknown block {u['block']}: count formula {u['count_formula']!r} not evaluable ({e})")
            continue
        of_absent = names_of_absent(formula_names(u["count_formula"]), absent)   # FP-3: an absent carrier's block
        if of_absent:
            want = 0
        excused = bool(absent) and (of_absent or want <= 0)
        if u["block"] not in layout or (excused and layout[u["block"]] == 0):
            if excused:
                zero_blocks += 1                 # the block of a carrier this case does not have (absent or empty)
                continue
            probs.append(f"unknown block {u['block']} missing from the layout")
        elif layout[u["block"]] != want:
            probs.append(f"unknown block {u['block']}: {layout[u['block']]} components, card formula gives {want}")
    for b in layout:
        if card_blocks and b not in card_blocks:
            probs.append(f"layout block {b} is not a card unknown block")
    eqs = card_component.get("equations") or []
    ids = [e["id"] for e in eqs]
    for e in eqs:
        mapped = [blk for blk, eid in refs.items() if eid == e["id"]]
        if not mapped and zero_blocks and e.get("block") not in eqb:
            continue                             # an equation of the absent carrier: no residual block on this case
        if len(mapped) != 1:
            probs.append(f"card equation {e['id']} maps to {len(mapped)} residual blocks")
        elif e.get("block") and mapped[0] != e["block"]:
            probs.append(f"card equation {e['id']} is block {e['block']} in the card, {mapped[0]} in eq_refs")
    for blk in eqb:
        if eqs and refs.get(blk) not in ids:
            probs.append(f"residual block {blk} maps to no card equation")
    for blk in refs:
        if blk not in eqb:
            probs.append(f"eq_refs names block {blk}, which is not a residual block")
    return probs


# ===================================================================================================== the check
def check_card(card, *, paper_dir=None, params=None, params_bytes=None, ledger=None, reported=None,
               policy=None, cases=None) -> dict:
    errors, warnings = [], []

    def E(code, path, msg):
        errors.append({"code": code, "path": path, "message": msg})

    def W(code, path, msg):
        warnings.append({"code": code, "path": path, "message": msg})

    S = schema_module()
    for e in S.validate(card, "method_card"):
        E("SCHEMA", e.split(":", 1)[0], e.split(": ", 1)[-1])
    if errors:
        return _report(card, errors, warnings, None)
    paper = Paper(paper_dir) if paper_dir else None
    norm_name = paper.normaliser if paper else None
    if paper is None:
        W("PAPER_UNCHECKED", "$", "no --paper: tags and quotes were not checked")
    # -------------------------------------------------------------- inputs
    if params_bytes is not None and card["inputs"]["params_sha256"] != hashlib.sha256(params_bytes).hexdigest():
        E("INPUT_SHA", "$.inputs.params_sha256", "not the sha256 of the parameter table given")
    if paper is not None and card["inputs"]["markdown_sha256"] != paper.markdown_sha256:
        E("INPUT_SHA", "$.inputs.markdown_sha256", "not the sha256 of paper/full.md")
    # -------------------------------------------------------------- anchors
    anchors = []
    for i, c in enumerate(card["components"]):
        base = f"$.components[{i}]"
        anchors += [(f"{base}.anchors[{j}]", a) for j, a in enumerate(c["anchors"])]
        anchors += [(f"{base}.rule_params.{k}.anchor", v["anchor"]) for k, v in c["rule_params"].items()]
        for j, nb in enumerate((c.get("jacobian") or {}).get("neglected_blocks", [])):
            anchors.append((f"{base}.jacobian.neglected_blocks[{j}].anchor", nb["anchor"]))
    for i, cl in enumerate(card["claims"]):
        if cl.get("anchor"):
            anchors.append((f"$.claims[{i}].anchor", cl["anchor"]))
    tags = [(f"$.components[{i}].equations[{j}].tag", eq["tag"], None)
            for i, c in enumerate(card["components"]) for j, eq in enumerate(c["equations"])]
    tags += [(p + ".tag", a["tag"], a["page"]) for p, a in anchors if a.get("tag")]
    if paper is not None:
        for path, tag, page in tags:
            if not paper.has_tag(tag):
                E("TAG_MISSING", path, f"\\tag{{{tag}}} does not occur in pages.md")
            elif page is not None and paper.pages and page not in paper.tag_pages(tag):
                E("TAG_PAGE", path, f"\\tag{{{tag}}} is on page(s) {paper.tag_pages(tag)}, not {page}")
        for path, a in anchors:
            if not paper.corpus.match(a["quote"]):
                E("QUOTE_NOT_FOUND", path + ".quote", f"quote not found in the paper: {a['quote'][:60]!r}")
            elif paper.pages and a["page"] not in paper.corpus.pages_of(a["quote"]):
                E("QUOTE_PAGE", path + ".quote", f"quote is on page(s) {paper.corpus.pages_of(a['quote'])}, "
                                                 f"not {a['page']}")
    # -------------------------------------------------------------- ids and references
    comp_ids = [c["id"] for c in card["components"]]
    _dups(comp_ids, "$.components", E)
    _dups([m["id"] for m in card["experiment_matrix"]], "$.experiment_matrix", E)
    _dups([c["id"] for c in card["claims"]], "$.claims", E)
    _dups([d["id"] for d in card["declared_choices"]], "$.declared_choices", E)
    for i, c in enumerate(card["components"]):
        _dups([eq["id"] for eq in c["equations"]], f"$.components[{i}].equations", E)
        eq_blocks = {eq["block"] for eq in c["equations"]}
        un_blocks = {u["block"] for u in c["unknowns"]}
        for j, nb in enumerate((c.get("jacobian") or {}).get("neglected_blocks", [])):
            if nb["rows"] not in eq_blocks or nb["cols"] not in un_blocks:
                E("JACOBIAN_BLOCK", f"$.components[{i}].jacobian.neglected_blocks[{j}]",
                  f"rows must be an equation block {sorted(eq_blocks)}, cols an unknown block {sorted(un_blocks)}")
        for j, u in enumerate(c["uses"]):
            if not (u in comp_ids or u.startswith(("library:", "carrier:"))):
                E("UNKNOWN_REFERENCE", f"$.components[{i}].uses[{j}]", f"{u!r} is not a component of the card")
    for i, m in enumerate(card["experiment_matrix"]):
        for c in m["components"]:
            if c not in comp_ids:
                E("UNKNOWN_REFERENCE", f"$.experiment_matrix[{i}].components", f"unknown component {c!r}")
    for i, cl in enumerate(card["claims"]):
        for c in cl["components"]:
            if c not in comp_ids:
                E("UNKNOWN_REFERENCE", f"$.claims[{i}].components", f"unknown component {c!r}")
        ct = cl["compare_to"]
        if not ct.startswith("reported:") and ct not in comp_ids:
            E("UNKNOWN_REFERENCE", f"$.claims[{i}].compare_to", f"{ct!r} is neither a component nor reported:<id>")
    # -------------------------------------------------------------- parameter references
    keys = param_keys(params) if params is not None else set()
    led_keys, led_ids = set(), set()
    if isinstance(ledger, dict):
        for e in ledger.get("entries", []):
            led_keys.add(e.get("key"))
            led_ids.add(e.get("ledger_id"))
    choice_ids = {d["id"] for d in card["declared_choices"]}
    checked = params is not None or ledger is not None

    def resolve(ref: str, path: str):
        if ref.startswith("choice:") and ref[7:] in choice_ids or ref in choice_ids:
            return
        if ref in led_ids:
            return
        if R.RESULT_KEY.match(ref):
            E("REF_UNRESOLVED", path, f"{ref!r} is a reported-result key, not an input")
            return
        if R.INPUT_KEY.match(ref):
            if not checked:
                W("REF_UNCHECKED", path, f"{ref!r}: no parameter table or ledger given")
            elif ref not in keys and ref not in led_keys:
                E("REF_UNRESOLVED", path, f"{ref!r} is not in the parameter table or the ledger")
            return
        E("REF_UNRESOLVED", path, f"{ref!r} is not a canonical key, a ledger id or a declared choice")

    for i, c in enumerate(card["components"]):
        resolve(c["stop"]["tol_ref"], f"$.components[{i}].stop.tol_ref")
    for i, d in enumerate(card["declared_choices"]):
        if d.get("ledger_ref"):
            resolve(d["ledger_ref"], f"$.declared_choices[{i}].ledger_ref")
    # -------------------------------------------------------------- rule parameters
    L = library_module()
    for i, c in enumerate(card["components"]):
        fam = c["rule_family"]
        if fam == "none":
            if c["rule_params"]:
                E("RULE_PARAM", f"$.components[{i}].rule_params", "rule family none takes no parameters")
            continue
        rule = L.RULES[fam]
        given = {k: v["value"] for k, v in c["rule_params"].items()}
        unknown = sorted(set(given) - set(rule.PARAMS))
        if unknown:
            E("RULE_PARAM", f"$.components[{i}].rule_params", f"{fam}: unknown parameters {unknown}")
            continue
        declared = {d["id"].split(".")[-1] for d in card["declared_choices"]
                    if d.get("component") in (None, c["id"]) and (d["id"].count(".") == 0 or
                                                                  d["id"].startswith(c["id"] + "."))}
        trial = dict(given)
        for name, spec in rule.PARAMS.items():
            if name not in trial and spec.required and name in declared:
                trial[name] = _placeholder(spec)
        try:
            rule().check_params(trial)
        except Exception as e:                          # noqa: BLE001 - reported as a card error
            E("RULE_PARAM", f"$.components[{i}].rule_params", str(e))
    # -------------------------------------------------------------- reported values
    if reported is not None:
        rep = reported_numbers(reported)
        for path, v, text in card_numbers(card):
            hit = [r for r in rep if abs(abs(v) - abs(r)) <= 1e-9 * max(abs(r), 1e-300)]
            if not hit or R.is_structural(v):
                continue
            if _low_entropy(v, text):
                W("REPORTED_LOW_ENTROPY", path, f"{text} equals a low-entropy printed result")
            else:
                E("REPORTED_VALUE", path, f"{text} equals a printed result (never put results in the card)")
    # -------------------------------------------------------------- unknown counts on the original cases (K2)
    if cases:
        for code, path, msg in count_formula_problems(card, cases):
            E(code, path, msg)
    # -------------------------------------------------------------- numbers inside the count formulas (kit gap G2)
    for code, path, msg in count_literal_problems(card):
        W(code, path, msg)
    # -------------------------------------------------------------- policy
    if policy is not None:
        _policy_compare(card, policy, E)
    rep = _report(card, errors, warnings, norm_name)
    if paper is not None:
        rep["paper_tags"] = len(paper.tags())
    return rep


def _placeholder(spec):
    if spec.kind == "bool":
        return False
    if spec.kind == "enum":
        return spec.choices[0]
    return 0.5


def _dups(ids, path, E):
    seen = set()
    for x in ids:
        if x in seen:
            E("DUPLICATE_ID", path, f"id {x!r} is used twice")
        seen.add(x)


def _same_value(a, b) -> bool:
    L = library_module()
    try:
        fa, fb = L.number(a), L.number(b)
        return abs(fa - fb) <= 1e-12 * max(1.0, abs(fb))
    except Exception:                                   # noqa: BLE001
        return str(a) == str(b)


def _policy_compare(card, policy, E):
    pc = policy.get("components") or {}
    cc = {c["id"]: c for c in card["components"]}
    for cid in sorted(set(pc) | set(cc)):
        if cid not in cc:
            E("POLICY_MISMATCH", "$.components", f"policy component {cid!r} is missing from the card")
            continue
        if cid not in pc:
            E("POLICY_MISMATCH", "$.components", f"card component {cid!r} is not registered in the policy")
            continue
        p, c = pc[cid], cc[cid]
        for f in ("kind", "role", "rule_family"):
            if p.get(f) != c.get(f):
                E("POLICY_MISMATCH", f"$.components.{cid}.{f}", f"card {c.get(f)!r} != policy {p.get(f)!r}")
        for name, pv in (p.get("rule_params") or {}).items():
            cv = c["rule_params"].get(name)
            if cv is None:
                E("POLICY_MISMATCH", f"$.components.{cid}.rule_params.{name}", "registered constant missing")
            elif not _same_value(cv["value"], pv.get("value")):
                E("POLICY_MISMATCH", f"$.components.{cid}.rule_params.{name}",
                  f"card {cv['value']!r} != policy {pv.get('value')!r}")


def _report(card, errors, warnings, norm_name) -> dict:
    blob = json.dumps(card, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return {"schema": "ai4r-s9-cardcheck/1", "ok": not errors, "errors": errors, "warnings": warnings,
            "normaliser": norm_name, "card_canonical_sha256": hashlib.sha256(blob).hexdigest()}


def _load(path):
    if path is None:
        return None
    text = Path(path).read_text(encoding="utf-8")
    if str(path).endswith((".yaml", ".yml")):
        import yaml  # trusted side only
        return yaml.safe_load(text)
    return json.loads(text)


def load_cases(directory) -> dict:
    """{file name: case document} of the *.json files in a directory (original ai4r-s9-case documents)."""
    d = Path(directory)
    if not d.is_dir():
        raise OSError(f"{d} is not a directory")
    return {p.name: json.loads(p.read_text(encoding="utf-8")) for p in sorted(d.glob("*.json")) if p.is_file()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="cardcheck.py", description="check a method card")
    ap.add_argument("card")
    ap.add_argument("--paper", default=None, help="directory with full.md and pages.md (default ./paper if present)")
    ap.add_argument("--params", default=None, help="params.canonical.json (no reported results)")
    ap.add_argument("--ledger", default=None)
    ap.add_argument("--reported", default=None, help="trusted side: printed results (list or {'results': [...]})")
    ap.add_argument("--policy", default=None, help="trusted side: the registered policy (json or yaml)")
    ap.add_argument("--cases", default=None, help="directory of the original cases (*.json; default inputs/cases "
                                                  "if present): every unknown count formula is evaluated on each")
    ap.add_argument("--json", default=None, help="write the report here")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    try:
        card_bytes = Path(a.card).read_bytes()
        card = json.loads(card_bytes.decode("utf-8"))
    except (OSError, ValueError) as e:
        print(f"cardcheck: cannot read {a.card}: {e}", file=sys.stderr)
        return 2
    paper = a.paper or ("paper" if Path("paper").is_dir() else None)
    params_bytes = Path(a.params).read_bytes() if a.params else None
    cases_dir = a.cases or (str(Path("inputs") / "cases") if (Path("inputs") / "cases").is_dir() else None)
    try:
        cases = load_cases(cases_dir) if cases_dir else None
    except (OSError, ValueError) as e:
        print(f"cardcheck: cannot read the cases in {cases_dir}: {e}", file=sys.stderr)
        return 2
    rep = check_card(card, paper_dir=paper, params=json.loads(params_bytes) if params_bytes else None,
                     params_bytes=params_bytes, ledger=_load(a.ledger), reported=_load(a.reported),
                     policy=_load(a.policy), cases=cases)
    rep["card_sha256"] = hashlib.sha256(card_bytes).hexdigest()
    if a.json:
        Path(a.json).write_text(json.dumps(rep, indent=1) + "\n", encoding="utf-8")
    for e in rep["errors"]:
        print(f"E {e['code']:<18} {e['path']}: {e['message']}")
    for w in rep["warnings"]:
        print(f"W {w['code']:<18} {w['path']}: {w['message']}")
    print(f"cardcheck: {len(rep['errors'])} error(s), {len(rep['warnings'])} warning(s)")
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
