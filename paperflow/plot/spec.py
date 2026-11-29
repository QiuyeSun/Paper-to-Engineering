"""Deterministic validator of figure specs (schema/figspec.v1.schema.json): structure, NO numeric data, semantics.

A figure spec describes the STYLE of a paper's figure (chart type, axes, series, units, panel layout, text) and must
not carry any of the paper's numbers.  Three layers, all deterministic (standard library only):

1. structure: the JSON schema file, interpreted by a small built-in validator (closed objects, types, enums, patterns,
   lengths).  A JSON number is allowed only where the schema declares an integer (page, rows, cols, panel position,
   step index, series index); a float is never allowed, a bool is not an integer.
2. numbers in text, by field.  DRAWN text (``x-scan: "drawn"``: figure and panel titles, axis labels, tick labels,
   legend labels, annotation text) carries no digit and no numeral except an anchored figure / table / equation /
   section reference with an integer (``Fig. 12(c)``, ``Table 4``, ``Eq. (29)``, ``Sec. 6``) and element references
   (``node 22``, ``Source 1``, ``pipes 6, 24 and 27``, ``N19``, ``vii``) that the binder must find in the package
   topology at render time (:func:`drawn_references`; ``bind.confirm_drawn_text``); unit and chemical symbols (``m3``,
   ``CO2``, ``s-1``) are allowed.  FREE text (``x-scan: true``: caption quote, figure label, notes) is never drawn:
   structural references after any keyword (``Sec. 6.2``, ``33-bus``) and identifiers with at most three digits per
   run are removed there, and any digit that remains is numeric data.  In both, a number, Roman numeral, number word
   or Chinese numeral followed by a unit token (``load 120 %``, ``eighty-one MW``) is numeric data, and so are
   numeral characters that NFKC does not turn into digits (``Ⅷ``, ``❽``, ``½``) and spelled-out decimals /
   percentages (``twelve point six``, ``十二点六``, ``百分之五``); drawn text also refuses bare number words and
   Chinese numerals.  A redacted number in a caption quote is written ``[n]``.
   Identifiers (``x-ident``: figure_id, series_id, package names, paper_id) have at most one digit run of at most four
   digits per underscore-separated part.
3. semantics against the concept mapping: known concepts, carriers (and refused carrier / concept pairs, e.g. a heat
   loss concept on a cold network), selections described by topology ids / roles / kinds only, chart-type rules for
   the axes, unit convertibility through the declared conversions, unique ids, grid positions, shared axes only over
   identical categories / units, grouped and stacked bars over x 'series' only with series.group, increasing step
   indices, and sign transforms of concepts with a sign convention only with explicit labels.

    rep = validate_spec(doc)          # Report(valid, errors, warnings); errors carry a JSON path and a kind
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

from .mapping import AXIS_CONCEPTS, ConceptRefused, MappingError, default_mapping

HERE = Path(__file__).resolve().parent
SCHEMA_FILE = HERE / "schema" / "figspec.v1.schema.json"
SPEC_SCHEMA_ID = "paperflow-figspec/v1"
CHART_TYPES = ("line", "step", "bar", "grouped_bar", "stacked_bar", "scatter", "parity", "heatmap", "box",
               "network_profile", "convergence")
TIME_AXES = ("time", "time_index", "scenario_parameter")
CATEGORY_AXES = ("element", "route_position", "series")

# ----------------------------------------------------------------------------------------------- numbers in text
# Two scanners.  DRAWN text (schema "x-scan": "drawn": figure / panel titles, axis labels, tick labels, legend labels,
# annotation text) is put on the figure by a template; it carries no digit and no numeral except an anchored
# figure / table / equation / section reference ("Fig. 12(c)", "Table 4", "Eq. (29)", "Sec. 6"; integers only) and
# element references ("node 22", "Source 1", "pipes 6, 24 and 27", "N19", "vii"), which the binder confirms against the
# package topology at render time (bind.confirm_drawn_text).  FREE text ("x-scan": true: caption quote, figure label,
# notes) is never drawn; structural references after any keyword are allowed there.  In both, a number (or numeral)
# followed by a unit token is numeric data and is never treated as a reference.
_KW_SEC = r"sec(?:tion)?s?|chapters?|appendix|appendices|eqs?|equations?|tab(?:le)?s?|fig(?:ure)?s?"
_KW_EN = (r"refs?|references?|nodes?|bus(?:es)?|busbars?|pipes?|lines?|branch(?:es)?|sources?|loads?|feeders?|"
          r"units?|generators?|gens?|chps?|cchps?|transformers?|panels?|cases?|scenarios?|routes?|loops?|areas?|"
          r"zones?|stations?|substations?|plants?|wells?|compressors?|turbines?|boilers?|pumps?|consumers?|users?|"
          r"junctions?|terminals?|systems?|networks?|regions?|devices?|curves?|methods?|algorithms?")
_KW_ZH = r"图|表|式|节点|母线|管道|管段|支路|线路|热源|气源|电源|负荷|机组|子图|算例|场景|附录|设备|区域|方法"
# element keywords: the only keywords a DRAWN text may put before an id (the id must exist in the package topology)
_KW_ELEM_EN = (r"nodes?|bus(?:es)?|busbars?|pipes?|lines?|branch(?:es)?|sources?|loads?|feeders?|units?|generators?|"
               r"gens?|chps?|cchps?|transformers?|stations?|substations?|plants?|wells?|compressors?|turbines?|"
               r"boilers?|pumps?|consumers?|users?|junctions?|terminals?|devices?|storages?")
_KW_ELEM_ZH = r"节点|母线|管道|管段|支路|线路|热源|气源|电源|负荷|机组|设备|储能|风机|光伏"
_NUM = r"\d{1,4}[a-z]?"
_SECNUM = r"(?:[A-Z]\.)?[1-9]\d{0,2}(?:\.\d{1,3}){0,3}[a-z]?"       # no section / figure 0: "Fig. 0.81" is a value
_LIST_SEP = r"\s*(?:,|and|or|&|to|-|–|—|/|和|与|、|至|~)\s*"
_REF_SEC = re.compile(
    rf"(?i)\b(?:{_KW_SEC})\.?\s*(?:no\.?\s*)?\(?\s*{_SECNUM}\s*\)?(?:{_LIST_SEP}\(?\s*{_SECNUM}\s*\)?)*")
_REF_EN = re.compile(
    rf"(?i)\b(?:{_KW_EN})\.?\s*(?:no\.?\s*)?\(?\s*{_NUM}\s*\)?(?:{_LIST_SEP}\(?\s*{_NUM}\s*\)?)*(?![\d.,])")
_REF_ZH = re.compile(rf"(?:{_KW_ZH})\s*\(?\s*{_NUM}\s*\)?(?:{_LIST_SEP}\(?\s*{_NUM}\s*\)?)*(?![\d.,])")
_COUNT = re.compile(rf"(?i)(?<![\w.])\d{{1,4}}\s*-?\s*(?:{_KW_EN})\b")      # 33-bus, 32 pipes, 3 CHP units
_IDENT = re.compile(r"[^\W\d][\w]*(?:\^?[-−][1-4](?![\d.,]))?")    # a letter / underscore first; s−1, m^-2 exponents
_DIGITRUN = re.compile(r"\d+")
_NUMWORD = (r"zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|"
            r"sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety")
_SPELLED = re.compile(rf"(?i)\b(?:{_NUMWORD})\b(?:[\s-]+(?:{_NUMWORD}))*\s+(?:point|percent|per\s*cent|hundred|"
                      rf"thousand|million|billion)\b|\b(?:hundred|thousand|million|billion)\b|\bpoint\s+(?:{_NUMWORD})\b")
_BARE_NUMWORD = re.compile(rf"(?i)\b(?:{_NUMWORD}|hundred|thousand|million|billion|dozen)\b")
_ZH_DIGITS = "零〇一二三四五六七八九十百千万亿两壹贰叁肆伍陆柒捌玖拾佰仟廿卅"
_ZH_NUM = re.compile(r"[零〇一二三四五六七八九十百千万亿两]+[点．][零〇一二三四五六七八九]+|百分之|[零〇一二三四五六七八九十]+[百千万亿]")
_ZH_RUN = re.compile(f"[{_ZH_DIGITS}]{{2,}}")
_ZH_ONE = re.compile(f"[{_ZH_DIGITS}]")
# Chinese unit words that begin with a numeral character, replaced before the numeral rules
_ZH_UNIT_WORDS = (("千瓦时", " kWh "), ("万千瓦", " GW "), ("千瓦", " kW "), ("千伏", " kV "), ("千帕", " kPa "),
                  ("千米", " km "), ("千克", " kg "), ("万元", " CNY "), ("百分比", " percentage "))
# unit tokens: multi-letter ones case-insensitive, single letters / symbols case-sensitive
_UNIT_CI = (r"(?i:[kmg]wh|[kmg]w(?:e|th)?|[kmg]?var|[km]va|[kmg]?v|[km]a|hz|mbar|bar[ag]?|[kmg]?pa|degc|degf|deg|"
            r"rad|p\.u\.?|pu|mm|cm|km|kg|nm3|m3|m2|ms|min|hrs?|kj|mj|gj|yuan|usd|eur|rmb|cny|percent|pct)")
_UNIT_CS = r"%|‰|°C|°F|°|K|A|W|J|s|m|h|t|g|元|度|兆瓦|瓦|伏|摄氏度|小时|秒|分钟|米|毫米|公里|帕|兆帕|吨|立方米"
_UNIT = rf"(?:{_UNIT_CI}|{_UNIT_CS})(?![A-Za-z])"
_ROMAN = r"(?:M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})|m{0,3}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})" \
         r"(?:ix|iv|v?i{0,3}))"
_NUM_UNIT = re.compile(
    rf"(?:\d+(?:[.,:]\d+)*|\b(?=[MDCLXVImdclxvi]{{2}}){_ROMAN}\b|(?i:\b(?:{_NUMWORD})(?:[\s-]+(?:{_NUMWORD}))*\b)|"
    rf"[{_ZH_DIGITS}]+)\s*{_UNIT}")
_ROMAN_FULL = re.compile(rf"^{_ROMAN}$")
# DRAWN text: anchored structural references (integers only, optional sub-figure letter) and element references
_DRAWN_SEC = re.compile(
    r"(?i)\b(?:figs?|figures?|tab(?:le)?s?|eqs?|equations?|secs?|sections?)\.?\s*(?:no\.?\s*)?"
    r"\(?\s*[1-9]\d{0,2}\s*\)?(?:\s*\(\s*[a-z]\s*\)|[a-z](?![\w]))?"
    r"(?:\s*(?:and|&|–|—|-)\s*\(?\s*[1-9]\d{0,2}\s*\)?(?:\s*\(\s*[a-z]\s*\)|[a-z](?![\w]))?)*(?![.,]?\d)"
    r"|(?i:\btab(?:le)?s?)\.?\s*(?:[IVX]{1,6})(?![\w])"
    r"|[图表式]\s*\(?\s*[1-9]\d{0,2}\s*\)?(?:\s*\(\s*[a-z]\s*\))?(?![.,]?\d)")
_EID = r"(?:\d{1,4}[a-z]?|[ivx]{1,6}|[IVX]{1,6})(?![A-Za-z0-9])"
_EID_SEP = r"(?:\s*,\s+|\s+(?:and|or|to)\s+|\s*(?:&|–|—|-|和|与|、|至)\s*)"
_DRAWN_ELEM = re.compile(
    rf"(?i:\b({_KW_ELEM_EN}))\.?\s*(?:(?i:no)\.?\s*)?\(?\s*({_EID}(?:{_EID_SEP}{_EID})*)\s*\)?(?![.,]?\d)"
    rf"|({_KW_ELEM_ZH})\s*\(?\s*({_EID}(?:{_EID_SEP}{_EID})*)\s*\)?(?![.,]?\d)")
_EID_ONE = re.compile(r"\d{1,4}[a-z]?|[ivx]{1,6}|[IVX]{1,6}")
# identifiers with digits that are unit or chemical symbols or technology names, allowed in drawn text
KNOWN_SYMBOLS = frozenset({"m2", "m3", "km2", "mm2", "cm2", "cm3", "dm3", "Nm3", "CO2", "CO2e", "H2", "O2", "N2", "CH4",
                           "H2O", "SO2", "NO2", "N2O", "H2S", "P2G", "P2H", "P2X", "P2P", "V2G", "G2V"})
_EXPONENT_SYMBOL = re.compile(r"^[A-Za-z]{1,3}\^?[-−][1-4]$")              # s−1, m^-2, h-1, K-1, N-1


def _numeral_chars(text: str) -> list:
    """Problems from numeral characters that NFKC does not turn into ASCII digits (checked BEFORE normalisation:
    Roman numeral characters U+2160-U+2188 would become letters, dingbat / circled digits and vulgar fractions stay)."""
    probs = []
    for ch in text:
        if ch.isascii():
            continue
        o = ord(ch)
        if 0x2160 <= o <= 0x2188:
            probs.append(f"a Roman numeral character {ch!r}")
            continue
        if 0x3400 <= o <= 0x9FFF or 0xF900 <= o <= 0xFAFF or o >= 0x20000 or ch in _ZH_DIGITS:
            continue                        # CJK ideographs: the explicit Chinese numeral rules below
        if unicodedata.numeric(ch, None) is None:
            continue
        n = unicodedata.normalize("NFKC", ch)
        if n and all(c in "0123456789" for c in n):
            continue                        # fullwidth / super- / subscript / circled digit: the digit rules
        probs.append(f"a numeral character {ch!r}")
    return probs


def _common(text: str, drawn: bool):
    """(NFKC text with Chinese unit words replaced, problems common to both scanners)."""
    probs = _numeral_chars(text)
    s = unicodedata.normalize("NFKC", text)
    for zh, rep in _ZH_UNIT_WORDS:
        s = s.replace(zh, rep)
    m = _NUM_UNIT.search(s)
    if m:
        probs.append(f"a number with a unit {m.group(0).strip()!r}")
    for rx, what in ((_SPELLED, "a spelled-out number"), (_ZH_NUM, "a spelled-out number")):
        m = rx.search(s)
        if m:
            probs.append(f"{what} {m.group(0)!r}")
    if drawn:
        m = _BARE_NUMWORD.search(s)
        if m:
            probs.append(f"a number word {m.group(0)!r}")
        m = _ZH_RUN.search(s)
        if m:
            probs.append(f"a Chinese numeral {m.group(0)!r}")
        for m in _ZH_ONE.finditer(s):           # a lone Chinese numeral (not part of a word such as 一次网 or 三联供)
            i = m.start()
            near = s[i - 1:i] + s[i + 1:i + 2]
            if not any(0x3400 <= ord(c) <= 0x9FFF and c not in _ZH_DIGITS for c in near):
                probs.append(f"a Chinese numeral {m.group(0)!r}")
                break
    return s, probs


def scan_text(text: str) -> list:
    """Numeric data found in a FREE-text field (caption quote, figure label, notes, inventory text); empty = clean.
    Structural references after a keyword (Fig. 12(c), Sec. 6.2, node 22, 33-bus) and identifiers with at most three
    digits per run are allowed; a number followed by a unit token never is."""
    s, probs = _common(text, drawn=False)
    s = _REF_SEC.sub(" ", s)
    s = _REF_EN.sub(" ", s)
    s = _REF_ZH.sub(" ", s)
    s = _COUNT.sub(" ", s)

    def ident(m):
        tok = m.group(0)
        runs = _DIGITRUN.findall(tok)
        if runs and (max(len(r) for r in runs) > 3 or re.fullmatch(r"[xX×]\d+", tok)):
            return tok                      # left in place: its digits are reported below
        return " "
    s = _IDENT.sub(ident, s)
    for m in re.finditer(r"[-+−]?\d[\d.,:'’]*(?:[eE][-+−]?\d+)?%?|\d", s):
        probs.append(f"number {m.group(0)!r}")
        break
    return probs


def _singular(kw: str) -> str:
    k = kw.lower()
    for suf in ("es", "s"):
        if k.endswith(suf) and k[:-len(suf)] in ("bus", "branch", "node", "pipe", "line", "source", "load", "feeder",
                                                  "unit", "generator", "gen", "chp", "cchp", "transformer", "station",
                                                  "substation", "plant", "well", "compressor", "turbine", "boiler",
                                                  "pump", "consumer", "user", "junction", "terminal", "device",
                                                  "storage", "busbar"):
            return k[:-len(suf)]
    return k


def scan_drawn_text(text: str):
    """(problems, references) of a DRAWN text field.  Problems are numeric data.  References are
    [(keyword or None, id)] that the binder must find in the package topology ("Source 1" -> ('source', '1');
    "N19" -> (None, 'N19'); "pipes 6 and 24" -> ('pipe', '6'), ('pipe', '24'))."""
    s, probs = _common(text, drawn=True)
    refs = []
    s = _DRAWN_SEC.sub(" ", s)

    def elem(m):
        kw = m.group(1) or m.group(3)
        ids = m.group(2) or m.group(4)
        for i in _EID_ONE.findall(ids):
            refs.append((_singular(kw), i))
        return " "
    s = _DRAWN_ELEM.sub(elem, s)

    def ident(m):
        tok = m.group(0)
        runs = _DIGITRUN.findall(tok)
        if not runs:
            if re.fullmatch(r"[IVX]{2,8}|[ivx]{2,8}", tok) and _ROMAN_FULL.match(tok):
                refs.append((None, tok))    # "vii", "XII": a Roman numeral is an element id or a number
            return " "
        if max(len(r) for r in runs) > 4 or re.fullmatch(r"[xX×]\d+", tok):
            return tok                      # left in place: its digits are reported below
        if tok in KNOWN_SYMBOLS or _EXPONENT_SYMBOL.match(tok):
            return " "
        refs.append((None, tok))
        return " "
    s = _IDENT.sub(ident, s)
    m = re.search(r"[-+−]?\d[\d.,:'’]*(?:[eE][-+−]?\d+)?%?|\d", s)
    if m:
        probs.append(f"number {m.group(0)!r}")
    return probs, refs


def ident_problem(s: str) -> str | None:
    for part in s.split("_"):
        runs = _DIGITRUN.findall(part)
        if len(runs) > 1 or any(len(r) > 4 for r in runs):
            return f"identifier part {part!r}: at most one digit run of at most 4 digits"
    return None


def reference_confirmed(ref, ids_norm: set) -> bool:
    """A drawn-text reference (keyword or None, id) names an element of the packages: ``ids_norm`` holds every
    topology element id (and each ':' / '+' part of a device id) case-folded, without spaces, '_' and '-'."""
    kw, i = ref
    i_n = i.casefold()
    if kw is None:
        return re.sub(r"[\s_\-]", "", i_n) in ids_norm
    if i_n in ids_norm:
        return True
    if re.fullmatch(r"[a-z]+", kw):
        if (kw + i_n) in ids_norm:
            return True
        for t in ids_norm:                  # N22 for 'node 22', P6 for 'pipe 6', G1 for 'generator 1'
            m = re.fullmatch(r"([a-z]+)(\d+[a-z]?)", t)
            if m and m.group(2) == i_n and kw.startswith(m.group(1)):
                return True
        return False
    return any(re.fullmatch(r"[a-z]{1,2}" + re.escape(i_n), t) for t in ids_norm)     # Chinese keyword: 节点22 -> N22


# ----------------------------------------------------------------------------------------------- report
class SpecError(ValueError):
    """A figure spec is invalid (structure, numeric data, semantics); ``report`` holds every problem."""

    def __init__(self, report: "Report"):
        self.report = report
        lines = [f"{e['path']}: [{e['kind']}] {e['message']}" for e in report.errors[:20]]
        more = f" (+{len(report.errors) - 20} more)" if len(report.errors) > 20 else ""
        super().__init__("invalid figure spec: " + "; ".join(lines) + more)


class Report:
    def __init__(self):
        self.errors, self.warnings = [], []
        self.refs = []            # [(json path, drawn text, [(keyword or None, id)])] to confirm against a topology

    def err(self, path, kind, msg):
        self.errors.append({"path": path, "kind": kind, "message": msg})

    def warn(self, path, msg):
        self.warnings.append({"path": path, "message": msg})

    @property
    def valid(self) -> bool:
        return not self.errors

    def kinds(self) -> set:
        return {e["kind"] for e in self.errors}

    def to_dict(self) -> dict:
        return {"valid": self.valid, "n_errors": len(self.errors), "errors": self.errors, "warnings": self.warnings}


# ----------------------------------------------------------------------------------------------- structure
_SCHEMA = None


def load_schema() -> dict:
    global _SCHEMA
    if _SCHEMA is None:
        _SCHEMA = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    return _SCHEMA


def _resolve(schema, root):
    while "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/$defs/"):
            raise ValueError(f"unsupported $ref {ref}")
        schema = root["$defs"][ref[len("#/$defs/"):]]
    return schema


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _numbers_inside(v) -> bool:
    if _is_number(v):
        return True
    if isinstance(v, dict):
        return any(_numbers_inside(x) for x in v.values())
    if isinstance(v, list):
        return any(_numbers_inside(x) for x in v)
    if isinstance(v, str):
        return bool(re.search(r"\d", unicodedata.normalize("NFKC", v)))
    return False


def _structure(node, schema, root, path, rep):
    schema = _resolve(schema, root)
    if "const" in schema:
        if node != schema["const"] or type(node) is not type(schema["const"]):
            rep.err(path, "numeric_data" if _numbers_inside(node) else "schema", f"must be {schema['const']!r}")
        return
    if "enum" in schema:
        if isinstance(node, bool) or node not in schema["enum"]:
            rep.err(path, "numeric_data" if _numbers_inside(node) else "schema", f"{node!r} is not one of {schema['enum']}")
        return
    t = schema.get("type")
    if t == "integer":
        if isinstance(node, bool) or not isinstance(node, int):
            rep.err(path, "numeric_data" if _numbers_inside(node) else "schema", f"{node!r} is not an integer")
            return
        if "minimum" in schema and node < schema["minimum"] or "maximum" in schema and node > schema["maximum"]:
            rep.err(path, "schema", f"{node} outside [{schema.get('minimum')}, {schema.get('maximum')}]")
        return
    if _is_number(node):
        rep.err(path, "numeric_data", f"a number ({node!r}) where the schema allows none")
        return
    if t == "boolean":
        if not isinstance(node, bool):
            rep.err(path, "numeric_data" if _numbers_inside(node) else "schema", f"{node!r} is not a boolean")
        return
    if t == "string":
        if not isinstance(node, str):
            rep.err(path, "numeric_data" if _numbers_inside(node) else "schema", f"{type(node).__name__} is not a string")
            return
        if len(node) < schema.get("minLength", 0) or len(node) > schema.get("maxLength", 10 ** 9):
            rep.err(path, "schema", f"length {len(node)} outside [{schema.get('minLength', 0)}, {schema.get('maxLength')}]")
        if "pattern" in schema and not re.search(schema["pattern"], node):
            rep.err(path, "numeric_data" if re.search(r"\d", unicodedata.normalize("NFKC", node)) else "schema",
                    f"{node!r} does not match {schema['pattern']}")
        if schema.get("x-scan") == "drawn":
            probs, refs = scan_drawn_text(node)
            for p in probs:
                rep.err(path, "numeric_data", f"{p} in drawn text {node!r} (drawn text carries no numbers; it may name "
                                              "element ids of the packages and Fig. / Table / Eq. / Sec. integers)")
            if refs and not probs:
                rep.refs.append((path, node, refs))
                rep.warn(path, f"drawn text {node!r} names {', '.join((k + ' ' if k else '') + i for k, i in refs)}: "
                               "these must be element ids of the packages (checked at render)")
        elif schema.get("x-scan"):
            for p in scan_text(node):
                rep.err(path, "numeric_data", f"{p} in text {node!r} (figure specs carry no numbers; redact as [n])")
        if schema.get("x-ident"):
            p = ident_problem(node)
            if p:
                rep.err(path, "numeric_data", p)
        return
    if t == "array":
        if not isinstance(node, list):
            rep.err(path, "numeric_data" if _numbers_inside(node) else "schema", "not an array")
            return
        if len(node) < schema.get("minItems", 0) or len(node) > schema.get("maxItems", 10 ** 9):
            rep.err(path, "schema", f"{len(node)} items outside [{schema.get('minItems', 0)}, {schema.get('maxItems')}]")
        for i, x in enumerate(node):
            _structure(x, schema["items"], root, f"{path}[{i}]", rep)
        return
    if t == "object":
        if not isinstance(node, dict):
            rep.err(path, "numeric_data" if _numbers_inside(node) else "schema", "not an object")
            return
        props = schema.get("properties", {})
        for k in schema.get("required", []):
            if k not in node:
                rep.err(path, "schema", f"missing {k!r}")
        if "maxProperties" in schema and len(node) > schema["maxProperties"]:
            rep.err(path, "schema", f"more than {schema['maxProperties']} properties")
        for k, v in node.items():
            sub = f"{path}.{k}"
            if k in props:
                _structure(v, props[k], root, sub, rep)
                continue
            add = schema.get("additionalProperties", True)
            if add is False:
                kind = "numeric_data" if _numbers_inside(v) or re.search(r"\d", k) else "schema"
                rep.err(sub, kind, f"unknown key {k!r} (closed object)")
                continue
            if "propertyNames" in schema and not re.search(schema["propertyNames"]["pattern"], k):
                rep.err(sub, "numeric_data" if re.search(r"\d", unicodedata.normalize("NFKC", k)) else "schema",
                        f"key {k!r} does not match {schema['propertyNames']['pattern']}")
            if isinstance(add, dict):
                _structure(v, add, root, sub, rep)
        return
    raise ValueError(f"schema node without a supported type at {path}: {schema}")


# ----------------------------------------------------------------------------------------------- semantics
def _ctype(fig, panel):
    return panel.get("chart_type") or fig.get("chart_type")


def _semantics(doc, rep, m):
    fids = set()
    for fi, fig in enumerate(doc.get("figures", [])):
        fp = f"$.figures[{fi}]"
        fid = fig.get("figure_id")
        if fid in fids:
            rep.err(f"{fp}.figure_id", "semantic", f"duplicate figure_id {fid!r}")
        fids.add(fid)
        lay = fig.get("layout", {})
        rows, cols = lay.get("rows", 1), lay.get("cols", 1)
        panels = fig.get("panels", [])
        if len(panels) > rows * cols:
            rep.err(f"{fp}.panels", "semantic", f"{len(panels)} panels do not fit a {rows} x {cols} layout")
        pids, cells = set(), set()
        for pi, pan in enumerate(panels):
            pp = f"{fp}.panels[{pi}]"
            pid = pan.get("panel_id")
            if pid is not None:
                if pid in pids:
                    rep.err(f"{pp}.panel_id", "semantic", f"duplicate panel_id {pid!r}")
                pids.add(pid)
            pos = pan.get("position")
            if pos:
                if pos.get("row", 1) > rows or pos.get("col", 1) > cols:
                    rep.err(f"{pp}.position", "semantic", f"position outside the {rows} x {cols} layout")
                cell = (pos.get("row"), pos.get("col"))
                if cell in cells:
                    rep.err(f"{pp}.position", "semantic", f"two panels at {cell}")
                cells.add(cell)
            _panel(fig, pan, pp, rep, m)
        if rep.valid and len(panels) > 1:
            _shared_axes(fig, panels, fp, rep, m)


def _resolved_unit(pan, axis, m):
    """The unit an axis is drawn in: its declared unit, else the one native unit of its series (None if unknown)."""
    ax = pan.get(axis) or {}
    if ax.get("unit"):
        return ax["unit"]
    units = set()
    for s in pan.get("series", []):
        if s.get("axis", "y") != axis or not m.is_quantity(s.get("concept")):
            continue
        try:
            units |= m.units_of(s["concept"], m.pick_carrier(s["concept"], s.get("carrier")))
        except MappingError:
            return None
    return next(iter(units)) if len(units) == 1 else None


def _category_signature(pan, m):
    """What decides the categories of a category x axis: per series the concept's element type, carrier, selection,
    steps and package (element / route_position), or the groups / series labels (series)."""
    xc = (pan.get("x") or {}).get("concept")
    if xc == "series":
        return [s.get("group") or s.get("legend_label") or s.get("concept") for s in pan.get("series", [])]
    sig = []
    for s in pan.get("series", []):
        et = m.concept(s["concept"])["element_type"] if m.is_quantity(s.get("concept")) else None
        sig.append((et, s.get("carrier"), json.dumps(s.get("selection"), sort_keys=True),
                    json.dumps(s.get("steps"), sort_keys=True), s.get("package")))
    return sig


def _shared_axes(fig, panels, fp, rep, m):
    """shared_x only over identical x concepts (and identical categories on a category axis); shared_y only over equal
    y units and scales.  matplotlib shares the tick locator and formatter: different categories would be mislabelled."""
    lay = fig.get("layout", {})
    if lay.get("shared_x"):
        xcs = {(p.get("x") or {}).get("concept") for p in panels}
        kinds = {_ctype(fig, p) in ("bar", "grouped_bar", "stacked_bar", "box", "heatmap") for p in panels}
        scales = {(p.get("x") or {}).get("scale", "linear") for p in panels}
        units = {(p.get("x") or {}).get("unit") for p in panels}
        if len(xcs) != 1:
            rep.err(f"{fp}.layout.shared_x", "semantic", f"shared_x needs one x concept in every panel, got {sorted(map(str, xcs))}")
        elif len(kinds) != 1 or len(scales) != 1 or len(units) != 1:
            rep.err(f"{fp}.layout.shared_x", "semantic", "shared_x needs the same kind of x axis (category or numeric), "
                                                         "scale and unit in every panel")
        else:
            xc = next(iter(xcs))
            if xc in CATEGORY_AXES or next(iter(kinds)):
                sigs = [_category_signature(p, m) for p in panels]
                if any(sg != sigs[0] for sg in sigs[1:]) or any(json.dumps((p.get("x") or {}).get("tick_labels"),
                                                                           sort_keys=True) !=
                                                                json.dumps((panels[0].get("x") or {}).get("tick_labels"),
                                                                           sort_keys=True) for p in panels[1:]):
                    rep.err(f"{fp}.layout.shared_x", "semantic", "shared_x over a category axis needs identical categories "
                                                                 "in every panel (same selection, route, steps, package "
                                                                 "and tick labels): set shared_x false")
    if lay.get("shared_y"):
        if any(_ctype(fig, p) == "heatmap" for p in panels):
            rep.err(f"{fp}.layout.shared_y", "semantic", "a heatmap's y axis lists elements: shared_y is not allowed")
        units = {_resolved_unit(p, "y", m) for p in panels}
        scales = {(p.get("y") or {}).get("scale", "linear") for p in panels}
        if len(units) != 1 or None in units:
            rep.err(f"{fp}.layout.shared_y", "semantic", f"shared_y needs the same y unit in every panel, got "
                                                         f"{sorted(map(str, units))}")
        if len(scales) != 1:
            rep.err(f"{fp}.layout.shared_y", "semantic", "shared_y needs the same y scale in every panel")


def _panel(fig, pan, pp, rep, m):
    ct = _ctype(fig, pan)
    x = pan.get("x", {})
    xc = x.get("concept")
    series = pan.get("series", [])
    if xc is None and ct not in ("parity",):
        rep.err(f"{pp}.x.concept", "semantic", f"chart type {ct}: the x axis needs a concept")
    if xc is not None and xc not in AXIS_CONCEPTS and not m.is_quantity(xc):
        rep.err(f"{pp}.x.concept", "semantic", f"unknown x concept {xc!r} (axis concepts {AXIS_CONCEPTS} or a quantity "
                                               "concept)")
        return
    rules = {
        "line": (TIME_AXES + ("element", "route_position", "iteration"), True),
        "step": (TIME_AXES + ("element", "route_position", "iteration"), True),
        "bar": (TIME_AXES + CATEGORY_AXES, False),
        "grouped_bar": (TIME_AXES + CATEGORY_AXES, False),
        "stacked_bar": (TIME_AXES + CATEGORY_AXES, False),
        "scatter": ((), True),
        "parity": ((), True),
        "heatmap": (TIME_AXES, False),
        "box": (TIME_AXES + ("series",), False),
        "network_profile": (("route_position", "element"), False),
        "convergence": (("iteration",), False),
    }
    axes_ok, quantity_x_ok = rules[ct]
    if xc is not None:
        if xc in AXIS_CONCEPTS and xc not in axes_ok:
            rep.err(f"{pp}.x.concept", "semantic", f"chart type {ct} does not take x concept {xc!r} (allowed: "
                                                   f"{list(axes_ok) + (['<quantity concept>'] if quantity_x_ok else [])})")
        if m.is_quantity(xc) and not quantity_x_ok:
            rep.err(f"{pp}.x.concept", "semantic", f"chart type {ct} needs a category / time / iteration x axis, not the "
                                                   f"quantity {xc!r}")
        if ct in ("scatter",) and not m.is_quantity(xc):
            rep.err(f"{pp}.x.concept", "semantic", "a scatter plot needs a quantity concept on x")
        if x.get("scale") in ("log", "symlog") and xc in CATEGORY_AXES:
            rep.err(f"{pp}.x.scale", "semantic", "a category axis cannot be logarithmic")
        if x.get("tick_labels") and xc not in CATEGORY_AXES:
            rep.err(f"{pp}.x.tick_labels", "semantic", "tick_labels name category ticks (x concept element, "
                                                       "route_position or series)")
    if ct == "parity" and xc is not None and m.is_quantity(xc):
        for si, s in enumerate(series):
            if s.get("concept") != xc:
                rep.err(f"{pp}.series[{si}].concept", "semantic", "a parity plot compares one concept on both axes")
    if ct == "bar" and len(series) != 1:
        rep.err(f"{pp}.series", "semantic", "chart type bar takes one series (grouped_bar / stacked_bar for several)")
    _groups(ct, xc, pan, series, pp, rep, m)
    if ct == "heatmap":
        if len(series) != 1:
            rep.err(f"{pp}.series", "semantic", "a heatmap takes one series")
        if "z" not in pan:
            rep.err(f"{pp}.z", "semantic", "a heatmap needs the color axis z (unit, scale, label)")
    elif "z" in pan:
        rep.err(f"{pp}.z", "semantic", "only a heatmap has a color axis z")
    if ct == "box" and xc in TIME_AXES and len(series) != 1:
        rep.err(f"{pp}.series", "semantic", "a box plot over steps takes one series")
    uses_y2 = any(s.get("axis") == "y2" for s in series)
    if uses_y2 and "y2" not in pan:
        rep.err(f"{pp}.y2", "semantic", "a series is on axis y2, but the panel has no y2 axis")
    if "y2" in pan and not uses_y2:
        rep.err(f"{pp}.y2", "semantic", "the panel declares y2, but no series uses it")
    if uses_y2 and ct not in ("line", "step", "network_profile", "convergence", "bar", "grouped_bar"):
        rep.err(f"{pp}.y2", "semantic", f"chart type {ct} has no secondary axis")
    for ref in pan.get("reference_lines", []):
        if ref == "identity" and ct not in ("parity", "scatter"):
            rep.err(f"{pp}.reference_lines", "semantic", "the identity line belongs to parity / scatter plots")
    routes = set()
    sel_ids = {}
    for si, s in enumerate(series):
        sp = f"{pp}.series[{si}]"
        _series(ct, xc, pan, s, sp, rep, m)
        sel = s.get("selection") or {}
        if "route" in sel:
            routes.add(tuple(sel["route"]))
        sel_ids[si] = set(sel.get("ids") or sel.get("route") or [])
    if xc == "route_position" and len(routes) > 1:
        rep.err(f"{pp}.series", "semantic", "every series of a route_position axis follows the same route")
    for ai, a in enumerate(pan.get("annotations", [])):
        anc = a.get("anchor", {})
        ap = f"{pp}.annotations[{ai}].anchor"
        if ("position" in anc) == ("element" in anc):
            rep.err(ap, "semantic", "an anchor is either a position or an element")
        if "series_index" in anc:
            k = anc["series_index"]
            if k >= len(series):
                rep.err(ap, "semantic", f"series_index {k}: the panel has {len(series)} series")
            elif "element" in anc and sel_ids.get(k) and anc["element"] not in sel_ids[k]:
                rep.err(ap, "semantic", f"element {anc['element']!r} is not in series {k}'s selection")
        elif "element" in anc:
            rep.err(ap, "semantic", "an element anchor names its series (series_index)")
    ticks = (pan.get("x") or {}).get("tick_labels") or {}
    if ticks and xc in ("element", "route_position"):
        known = set().union(*sel_ids.values()) if sel_ids else set()
        if known:
            for k in ticks:
                if k not in known:
                    rep.err(f"{pp}.x.tick_labels.{k}", "semantic", f"{k!r} is not a selected element")
    _units(ct, pan, rep, m, pp)


def _groups(ct, xc, pan, series, pp, rep, m):
    """x 'series' with grouped_bar / stacked_bar: every series names its group (series of one group share a category,
    side by side or stacked); legend labels are unambiguous; tick_labels name groups."""
    grouped = xc == "series" and ct in ("grouped_bar", "stacked_bar")
    for si, s in enumerate(series):
        if "group" in s and not grouped:
            rep.err(f"{pp}.series[{si}].group", "semantic", "series.group belongs to grouped_bar / stacked_bar over x "
                                                           "'series'")
        if grouped and "group" not in s:
            rep.err(f"{pp}.series[{si}].group", "semantic", f"{ct} over x 'series': every series names its group (series "
                                                           "of one group share a category: side by side or stacked)")
    if xc != "series":
        return

    def label(s):
        if s.get("legend_label"):
            return s["legend_label"]
        return m.concept(s["concept"])["label_en"] if m.is_quantity(s.get("concept")) else s.get("concept")
    seen = {}
    for si, s in enumerate(series):
        key = (s.get("group") if grouped else None, label(s))
        if key in seen:
            rep.err(f"{pp}.series[{si}].legend_label", "semantic", f"duplicate label {label(s)!r} on a series axis"
                                                                    + (" within one group" if grouped else ""))
        seen[key] = si
    if grouped:
        style = {}
        for si, s in enumerate(series):
            lab = label(s)
            st = json.dumps(s.get("style") or {}, sort_keys=True)
            if lab in style and style[lab] != st:
                rep.err(f"{pp}.series[{si}].style", "semantic", f"label {lab!r} repeats across groups with another style: "
                                                                "one legend entry must mean one style")
            style.setdefault(lab, st)
        groups = {s.get("group") for s in series}
        for k in ((pan.get("x") or {}).get("tick_labels") or {}):
            if k not in groups:
                rep.err(f"{pp}.x.tick_labels.{k}", "semantic", f"{k!r} is not a group of this panel ({sorted(map(str, groups))})")
    elif (pan.get("x") or {}).get("tick_labels"):
        ids = {s.get("series_id") for s in series} - {None}
        for k in pan["x"]["tick_labels"]:
            if k not in ids:
                rep.err(f"{pp}.x.tick_labels.{k}", "semantic", f"on x 'series' tick_labels name series_ids or groups; "
                                                               f"{k!r} is neither")


def _series(ct, xc, pan, s, sp, rep, m):
    cid = s.get("concept")
    if not m.is_quantity(cid):
        rep.err(f"{sp}.concept", "semantic", f"unknown concept {cid!r} (python -m paperflow.plot list-concepts)")
        return
    c = m.concept(cid)
    try:
        carrier = m.pick_carrier(cid, s.get("carrier"))
    except ConceptRefused as exc:
        rep.err(f"{sp}.carrier", "sign_convention", str(exc))
        return
    except MappingError as exc:
        rep.err(f"{sp}.carrier", "semantic", str(exc))
        return
    kind, et = c["kind"], c["element_type"]
    if kind == "history" and xc != "iteration":
        rep.err(f"{sp}.concept", "semantic", f"{cid} is a per-iteration concept: x must be 'iteration'")
    if xc == "iteration" and kind != "history":
        rep.err(f"{sp}.concept", "semantic", f"x 'iteration' needs a per-iteration concept, not {cid!r}")
    if "history" in s and kind != "history":
        rep.err(f"{sp}.history", "semantic", "history.stage applies to per-iteration concepts only")
    sel = s.get("selection")
    if et == "system":
        if sel and (set(sel) - {"element_type"} or sel.get("element_type", "system") != "system"):
            rep.err(f"{sp}.selection", "semantic", f"{cid} is a system quantity: no element selection")
    else:
        if not sel:
            rep.err(f"{sp}.selection", "semantic", f"{cid} is a {et} quantity: the series needs a selection (ids, all, "
                                                   "route, role or kind)")
        else:
            modes = [k for k in ("ids", "all", "route", "role", "kind") if k in sel]
            if len(modes) != 1:
                rep.err(f"{sp}.selection", "semantic", f"exactly one of ids / all / route / role / kind, got {modes}")
            if sel.get("element_type", et) != et:
                rep.err(f"{sp}.selection.element_type", "semantic", f"{cid} is a {et} quantity")
            for k in ("ids", "route"):
                if k == "ids" and k in sel and len(set(sel[k])) != len(sel[k]):
                    rep.err(f"{sp}.selection.{k}", "semantic", "duplicate ids")
            if "route" in sel and (et not in ("node", "branch") or carrier not in ("heat", "cold", "gas", "electric")):
                rep.err(f"{sp}.selection.route", "semantic", "a route selects nodes / branches of a network")
            if "role" in sel and et != "node":
                rep.err(f"{sp}.selection.role", "semantic", "role selects nodes (electric PQ / PV / REF, else slack / node)")
            if xc == "route_position" and "route" not in sel:
                rep.err(f"{sp}.selection", "semantic", "x route_position needs a route selection")
    sign = (s.get("transform") or {}).get("sign")
    if sign == "along_route" and not (sel and "route" in sel and et == "branch"):
        rep.err(f"{sp}.transform.sign", "semantic", "along_route needs a branch concept with a route selection")
    if sign in ("negated", "magnitude") and (c.get("sign") or c.get("refused")):
        axis = "z" if ct == "heatmap" else s.get("axis", "y")
        if not s.get("legend_label") or not (pan.get(axis) or {}).get("label"):
            rep.err(f"{sp}.transform.sign", "sign_convention",
                    f"{cid} has a declared sign convention ({c.get('sign') or 'refused on ' + ', '.join(c['refused'])}): "
                    f"transform {sign!r} needs an explicit legend_label and {axis} axis label that say what is drawn")
    if s.get("reduce", "none") != "none" and et == "system":
        rep.err(f"{sp}.reduce", "semantic", "a system quantity has one element: nothing to reduce")
    if ct == "parity" and "reference_package" not in s:
        rep.err(f"{sp}.reference_package", "semantic", "a parity series names the package of its x values")
    if ct != "parity" and "reference_package" in s:
        rep.err(f"{sp}.reference_package", "semantic", "reference_package belongs to parity plots")
    st = s.get("steps") or {}
    if "which" in st and "time_index" in st:
        rep.err(f"{sp}.steps", "semantic", "steps: which or time_index, not both")
    if "time_index" in st and len(set(st["time_index"])) != len(st["time_index"]):
        rep.err(f"{sp}.steps.time_index", "semantic", "duplicate step index")
    elif "time_index" in st and list(st["time_index"]) != sorted(st["time_index"]):
        rep.err(f"{sp}.steps.time_index", "semantic", "step indices must be strictly increasing (they are positions on "
                                                      "a time axis and the order of bars)")


def _units(ct, pan, rep, m, pp):
    for axis in ("y", "y2", "z", "x"):
        ax = pan.get(axis)
        if ax is None:
            continue
        if axis == "x" and not m.is_quantity(ax.get("concept")) and ct != "parity":
            if "unit" in ax and ax.get("concept") != "scenario_parameter":
                rep.err(f"{pp}.x.unit", "semantic", f"x concept {ax.get('concept')!r} has no unit")
            continue
        members = []
        if axis == "x":
            xc = ax.get("concept")
            if xc is not None and m.is_quantity(xc):
                for s in pan.get("series", []):
                    members.append((xc, s.get("carrier")))
            elif ct == "parity":
                members = [(s.get("concept"), s.get("carrier")) for s in pan.get("series", [])]
        elif axis == "z":
            members = [(s.get("concept"), s.get("carrier")) for s in pan.get("series", [])[:1]]
        else:
            members = [(s.get("concept"), s.get("carrier")) for s in pan.get("series", [])
                       if s.get("axis", "y") == axis]
        units = []
        for cid, carrier in members:
            if not m.is_quantity(cid):
                continue
            try:
                units.append(m.units_of(cid, carrier))
            except MappingError:
                continue
        if not units:
            continue
        target = ax.get("unit")
        if target is None:
            first = {u for us in units for u in us}
            if len(first) != 1:
                rep.err(f"{pp}.{axis}.unit", "semantic", f"series of this axis come in units {sorted(first)}: name the "
                                                         "axis unit")
            continue
        for us in units:
            for u in us:
                if not m.convertible(u, target):
                    rep.err(f"{pp}.{axis}.unit", "semantic", f"no declared conversion {u!r} -> {target!r}")


# ----------------------------------------------------------------------------------------------- entry points
def load_spec(path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def validate_spec(doc, mapping=None) -> Report:
    """Validate a figure spec document (dict); deterministic, no I/O besides the schema and mapping files."""
    rep = Report()
    if not isinstance(doc, dict):
        rep.err("$", "schema", "a figure spec is a JSON object")
        return rep
    _structure(doc, load_schema(), load_schema(), "$", rep)
    if not rep.valid:                   # semantics only on a structurally valid spec
        return rep
    _semantics(doc, rep, mapping or default_mapping())
    return rep


def require_valid(doc, mapping=None) -> Report:
    rep = validate_spec(doc, mapping)
    if not rep.valid:
        raise SpecError(rep)
    return rep


def drawn_references(fig: dict) -> list:
    """[(json path, drawn text, [(keyword or None, id)])] of one figure: the element references of its drawn text that
    must be element ids of the packages it is drawn from (bind.confirm_drawn_text)."""
    rep = Report()
    root = load_schema()
    _structure(fig, root["$defs"]["figure"], root, "$", rep)
    return rep.refs


def figure(doc: dict, figure_id: str) -> dict:
    for f in doc["figures"]:
        if f["figure_id"] == figure_id:
            return f
    raise KeyError(f"figure {figure_id!r} not in the spec ({[f['figure_id'] for f in doc['figures']]})")
