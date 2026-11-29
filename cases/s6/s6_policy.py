"""S6 acceptance policy: loading, registration hash, gate verdicts and the cross-file rules JSON Schema cannot express.

The policy lives in cases/s6/policy_v<N>.yaml (structure: cases/s6/policy.schema.json). Every S6 result record cites
`policy_version` and `policy_sha256()` of the file it was judged under (policy rule R1); a changed gate is a new file
with a bumped version (rule R2); cases/s6/policy_v<N>.yaml.sha256 pins each registered file, the same digest is a
literal in cases/tests/test_s6_policy.py, and that test checks with git that a committed policy blob never changes
(rule R11).

Public functions (standard library + PyYAML; no engine imports):
  policy_files()                    registered policy files, oldest first
  policy_sha256(path)               sha256 of the file's bytes with CRLF normalised to LF (also used for sample files)
  load_policy(path=None)            the parsed policy (default: the newest version)
  gate_index(policy)                {gate_id: (case, gate)}
  bound(tol, ref)                   the admissible |engine - reference| of one element under one tolerance entry
  within(tol, value, ref)           one element passes one numeric or exact entry (min_abs entries are refused:
                                    a negative control is a gate-level criterion, use gate_passes)
  gate_passes(tol_map, engine, reference)
                                    the gate-level verdict over all compared elements of all quantities
  tier_c_rule(tol)                  max(half_unit_last_digit, authors_eps) of a Tier C tolerance entry
  cyclomatic(nodes, pipes)          independent loops E - V + C of a pipe network (definitions.independent_loops)
  check_policy(policy)              list of cross-rule violations of one policy (empty = consistent)
  informed_aspects(gate)            what an informed gate chose with the scouting results in view
  check_case_file(doc, case, policy) list of disagreements between a benchmark-case file and its policy entry
  gate_registration(policy, gate_id) everything a gate's registration consists of (rule R13: 'unchanged')
  check_supersession(prev, new)     list of violations of rule R13 between consecutive versions

policy_v3 adds two checks: a run setting may be the round-off floor of a tier setting (floor_of, rule R9: it counts as
its base for the tier lists, so the tiers' registration is unchanged) and a registered sample may be derived from an
earlier one by removal (derived_from and removed, rule R13; a gate whose sample changed with the results in view names
the informed aspect 'sample').

Tolerance entries (policy.schema.json $defs/tolerance): {abs} or {abs, rel_floor} (bound abs * max(rel_floor, |ref|)),
{rel} (bound rel * max(|ref|, 1e-12)), {exact: true} (values or sets compared for equality), {min_abs} (negative
control: the gate passes when max over its elements of |engine - reference| is at least min_abs; one wording
throughout, '>=', 'at least'). A NaN or an infinity, in the engine values or the reference, never passes. Units are
those of the quantity name (definitions.quantities).
"""
from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
POLICY_GLOB = "policy_v*.yaml"
TINY = 1e-12
# quantity name prefix -> carrier (of the case, and of the engine run setting that computes it)
PREFIX_CARRIER = {"heat_": "heat", "cold_": "heat", "gas_": "gas", "el_": "electric"}
PUBLIC_LABELS = {"code_vs_code_public", "vs_published", "vs_exact_resolve"}     # only on public cases
PRIVATE_LABELS = {"same_model_private", "code_vs_code_private"}                 # only on private cases
# "same_model_family" (M2 vs M3, engine vs the legacy Demo) may be used on either
HEAT_CONVENTIONS = ("friction_law", "slack_convention", "slack_power_definition", "load_return", "Ta_C", "cp_J_kgK",
                    "rho_kg_m3")
CONSTANT_CONVENTIONS = ("Ta_C", "cp_J_kgK", "rho_kg_m3")   # may stay in a PRIVATE case file (constants_source)
SLACK_QUANTITY = {"nodal": "heat_slack_nodal_MW", "enthalpy_exact": "heat_slack_enthalpy_exact_MW"}
ANSWER_GATE_KINDS = ("vs_published", "vs_reference_solution")
PUBLIC_SIGNOFF = ("SO-1", "SO-2", "SO-3")        # items that need a non-Gu-group Tier A gate on public data
STRICT_SIGNOFF = ("SO-1", "SO-2", "SO-3", "SO-4")  # items no looser or mixed gate may satisfy, informed or not
MULTILOOP_SIGNOFF = ("SO-2",)                    # items that need >= 2 independent loops
MIN_MULTILOOP = 2
NEG_CONTROL_MARGIN = 10.0                        # min_abs >= 10 x the matching positive Tier A bound
FULL_PRECISION_HALF_UNIT = 1e-6                  # full-double answers: half unit <= 1e-6 authors_eps (negligible)
PROBES = (0.0, 1.0, 1e3)                         # |ref| probes of bound comparisons, in the gate's unit
PIPE_ELEMENT_QUANTITIES = {"heat_m_kg_s", "heat_m_t_h", "cold_m_t_h", "gas_q_kg_s", "gas_f_m3_h"}
FULL_PRECISION_KINDS = ("external_closed_code_output", "reference_solution_polished", "reference_solution_exported")
# rule R9: an engine run setting with this purpose reproduces the iterate at which a reference solution stopped, with
# the same algorithm (a same-algorithm iterate check, not a physically tight solve). It is never a tier setting; a gate
# names it only through run_setting_exception, whose reason says so, on a vs_reference_solution gate that no
# SO-1..SO-4 item names, and with no other engine setting of its carrier.
ITERATE_PURPOSE = "same_algorithm_iterate"
ITERATE_REASON = "same-algorithm iterate check"
# what an informed gate had chosen with the scouting results in view (informed_aspects; absent = all of them). Only a
# gate whose TOLERANCES were so chosen and that is looser or mixed relative to its tier counts as loosened with the
# results in view (signoff_eligible false, no sign-off item). policy_v3 adds 'sample' (rule R13): a registered sample
# chosen with the results in view may only be an earlier sample without the times its deviation rule removes
# (samples.<name>.derived_from and removed; check_policy, check_supersession), so it is not a loosened tolerance
INFORMED_ASPECTS = ("tolerances", "report_only", "run_setting", "sample")
# gate-entry keys that an informed aspect covers: a changed gate that omits the aspect keeps them (check_supersession)
ASPECT_KEYS = {"tolerances": ("tier", "quantities", "elements", "states", "tolerances", "tolerance_rule", "fallback",
                              "tier_rule_exception"),
               "report_only": ("report_only", "signoff_eligible"),
               "sample": ("sample",)}
# rule R9 (policy_v3): a run setting with floor_of: <base> is its base setting with the stopping tolerance raised to the
# double-precision floor of the case (iescore_electric_tight_floor of iescore_electric_tight, external_tight_floor of
# external_tight). It counts as its base wherever a tier lists the base, so adding it changes no tier's registration;
# it has its base's lineage and carrier, the base is not itself a floor or a same-algorithm iterate setting, and a gate
# never names a floor and its base together
FLOOR_KEY = "floor_of"
# the settings a floor may be of, and the formula its registered text must state (S6a-2c review: a later version cannot
# register a floor of another setting, or another formula, without a checker change, R11)
FLOOR_BASES = ("iescore_electric_tight", "external_tight")
FLOOR_FRAGMENTS = ("tol_eff = max(1e-12, c * eps * S", "c = 10", "eps = 2.220446049250313e-16")
# rule R13 (policy_v3): every time a derived sample removes names its legacy-side source (the sha256 of the census file
# or legacy run output that decides it), never an engine-vs-reference result
REMOVED_SOURCE_RE = r"\b[0-9a-f]{64}\b"


def policy_files(directory: Path = HERE) -> list:
    """Registered policy files policy_v<N>.yaml, ordered by N."""
    files = [p for p in Path(directory).glob(POLICY_GLOB) if re.fullmatch(r"policy_v\d+\.yaml", p.name)]
    return sorted(files, key=lambda p: int(re.search(r"\d+", p.name).group(0)))


def policy_sha256(path: Path) -> str:
    """sha256 of the file with CRLF normalised to LF (the repository stores text with LF, .gitattributes)."""
    return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def load_policy(path: Path | None = None) -> dict:
    p = Path(path) if path is not None else policy_files()[-1]
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def gate_index(policy: dict) -> dict:
    return {g["gate_id"]: (c, g) for c in policy.get("cases", []) for g in c.get("gates", [])}


def bound(tol: dict, ref: float) -> float:
    if "abs" in tol:
        return tol["abs"] * (max(tol["rel_floor"], abs(ref)) if "rel_floor" in tol else 1.0)
    if "rel" in tol:
        return tol["rel"] * max(abs(ref), TINY)
    raise ValueError(f"tolerance entry {tol} has no numeric bound")


def _number(x, what: str) -> float:
    """float(x) for a numeric element (Python, numpy or any type with __float__); a non-numeric one raises."""
    try:
        return float(x)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{what}: {x!r} is not a number") from exc


def within(tol: dict, value, ref) -> bool:
    """One element under one entry. A min_abs entry is refused (ValueError): a negative control is decided on the
    maximum over all elements (gate_passes), and applying it element by element would fail a correct engine.
    Numeric entries convert both values with float(); a NaN or an infinity on either side fails."""
    if "min_abs" in tol:
        raise ValueError("min_abs is a gate-level criterion (max over the elements); use gate_passes()")
    if tol.get("exact"):
        return value == ref
    v, r = _number(value, "engine value"), _number(ref, "reference value")
    if not (math.isfinite(v) and math.isfinite(r)):
        return False
    return abs(v - r) <= bound(tol, r)


def _elements(x, what: str) -> list:
    """The elements of a scalar or a sequence (list, tuple, numpy array, ...), each converted with float()."""
    if isinstance(x, (str, bytes)):
        raise ValueError(f"{what}: {x!r} is not a number or a sequence of numbers")
    try:
        items = list(x)                         # numpy arrays and other sequences, without importing numpy
    except TypeError:
        items = [x]
    return [_number(v, what) for v in items]


def gate_passes(tol_map: dict, engine: dict, reference: dict) -> bool:
    """Gate-level verdict. tol_map: the gate's tolerances {quantity: entry}; engine and reference: {quantity: value
    or sequence of element values}, aligned element by element. abs/rel entries: EVERY element within its bound;
    exact: the values (lists or sets) equal; min_abs (negative control): max over the elements of |engine - ref| is
    at least min_abs. All quantities must pass. Every numeric element is converted with float(); a NaN or an
    infinity anywhere, engine or reference, fails the gate (a diverged or overflowed run never passes a negative
    control). Mismatched keys or lengths, and non-numeric elements, raise."""
    if set(tol_map) != set(engine) or set(tol_map) != set(reference):
        raise ValueError(f"quantities differ: tolerances {sorted(tol_map)}, engine {sorted(engine)}, "
                         f"reference {sorted(reference)}")
    for q, tol in tol_map.items():
        if tol.get("exact"):
            e, r = engine[q], reference[q]
            if (set(e) if isinstance(e, (set, frozenset)) else e) != (set(r) if isinstance(r, (set, frozenset)) else r):
                return False
            continue
        e, r = _elements(engine[q], f"{q} engine"), _elements(reference[q], f"{q} reference")
        if not e or len(e) != len(r):
            raise ValueError(f"{q}: {len(e)} engine values for {len(r)} reference values")
        if not all(math.isfinite(x) for x in e + r):
            return False
        d = [abs(a - b) for a, b in zip(e, r)]
        if "min_abs" in tol:
            if not max(d) >= tol["min_abs"]:
                return False
        elif not all(di <= bound(tol, b) for di, b in zip(d, r)):
            return False
    return True


def tier_c_rule(tol: dict) -> float:
    return max(tol["half_unit_last_digit"], tol["authors_eps"])


def cyclomatic(nodes: list, pipes: list) -> int:
    """Independent loops E - V + C of a pipe network given as node records {id} and pipe records {from, to}."""
    parent = {n["id"]: n["id"] for n in nodes}

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    for p in pipes:
        a, b = find(p["from"]), find(p["to"])
        if a != b:
            parent[a] = b
    components = len({find(n) for n in parent})
    return len(pipes) - len(nodes) + components


# a gate quantity in other units than the tier table: (tier quantity, factor gate unit per tier unit)
UNIT_ALIASES = {"heat_m_t_h": ("heat_m_kg_s", 3.6), "cold_m_t_h": ("heat_m_kg_s", 3.6), "gas_P_kPa": ("gas_p_MPa", 1e3)}


def tier_default(tiers: dict, tier: str, q: str):
    """(tier tolerance entry, unit factor) for quantity q, or (None, None) when the tier table has no entry."""
    table = tiers[tier].get("tolerances", {})
    if q in table:
        return table[q], 1.0
    alias, factor = UNIT_ALIASES.get(q, (None, None))
    return (table[alias], factor) if alias in table else (None, None)


def _compare(gate_tol: dict, default_tol: dict, factor: float = 1.0) -> str:
    """'equal', 'stricter', 'looser' or 'mixed' for two numeric tolerance entries, probed at |ref| = 0, 1, 1e3 in the
    gate's unit (the default entry is converted with `factor` gate units per tier unit)."""
    a = [bound(gate_tol, r) for r in PROBES]
    b = [factor * bound(default_tol, r / factor) for r in PROBES]
    if a == b:
        return "equal"
    if all(x <= y for x, y in zip(a, b)):
        return "stricter"
    if all(x >= y for x, y in zip(a, b)):
        return "looser"
    return "mixed"


def _carrier(q: str):
    return next((c for p, c in PREFIX_CARRIER.items() if q.startswith(p)), None)


def _positive_bound(case: dict, tiers: dict, q: str) -> float | None:
    """Largest Tier A bound for quantity q over the case's positive (not negative-control) gates, at the probes;
    the Tier A table entry when no gate of the case gates q."""
    bounds = [bound(g["tolerances"][q], r) for g in case["gates"]
              if g["kind"] != "negative_control" and g["tier"] == "A" and q in g.get("tolerances", {})
              and "min_abs" not in g["tolerances"][q] and not g["tolerances"][q].get("exact") for r in PROBES]
    if bounds:
        return max(bounds)
    default, factor = tier_default(tiers, "A", q)
    return None if default is None else max(factor * bound(default, r / factor) for r in PROBES)


def _strict_gates(policy: dict) -> dict:
    """{gate_id: [items]} of the gates named by a STRICT_SIGNOFF item (SO-1..SO-4)."""
    out = {}
    for item in policy["signoff"]["items"]:
        if item["id"] in STRICT_SIGNOFF:
            for gid in item.get("any_of", []) + item.get("all_of", []):
                out.setdefault(gid, []).append(item["id"])
    return out


def informed_aspects(g: dict) -> set:
    """What an informed gate had chosen with the scouting results in view (empty for a gate not informed)."""
    if not g.get("informed_by_scouting"):
        return set()
    return set(g.get("informed_aspects") or INFORMED_ASPECTS)


def _check_run_settings(tag: str, g: dict, settings: dict, tiers: dict, strict: dict | None = None) -> list:
    """Rule R9: an engine setting for every compared carrier, engine settings from the tier's list, and a declared
    run_setting_exception only on a Tier B gate that no SO-1..SO-4 item names (strict: _strict_gates), or, for a run
    setting whose purpose is a same-algorithm iterate (ITERATE_PURPOSE), on a vs_reference_solution gate of any tier
    that no SO-1..SO-4 item names, the reason declaring it, and no other engine setting of that carrier."""
    errs = []
    names = g.get("run_settings", [])
    for s in names:
        if s not in settings:
            errs.append(f"{tag}: run setting {s} not defined")
    known = [s for s in names if s in settings]
    engine = [s for s in known if settings[s]["lineage"] == "engine"]
    if g["kind"] != "consistency":
        need = {_carrier(q) for q in g["quantities"]} - {None}
        have = {settings[s].get("carrier") for s in engine}
        for c in sorted(need - have):
            errs.append(f"{tag}: no engine run setting for carrier {c} (rule R9: every gate that runs the engine names "
                        "its setting before the run)")
    exc = g.get("run_setting_exception")
    allowed = set(tiers[g["tier"]].get("run_settings", []))
    allowed |= {s for s in known if settings[s].get(FLOOR_KEY) in allowed}       # a floor counts as its base (R9)
    for s in known:
        base = settings[s].get(FLOOR_KEY)
        if base is not None and base in names:
            errs.append(f"{tag}: names both {base} and its floor {s} (rule R9: one stopping rule per setting)")
    if exc is not None:
        rs = settings.get(exc["setting"]) or {}
        if rs.get("purpose") == ITERATE_PURPOSE:
            if g["kind"] != "vs_reference_solution":
                errs.append(f"{tag}: the same-algorithm iterate setting {exc['setting']} only on a "
                            f"vs_reference_solution gate (rule R9); this gate is {g['kind']}")
            if ITERATE_REASON not in exc["reason"]:
                errs.append(f"{tag}: run_setting_exception for {exc['setting']} must declare a '{ITERATE_REASON}' "
                            "in its reason, not a physically tight check (rule R9)")
            same_carrier = [s for s in engine
                            if s != exc["setting"] and settings[s].get("carrier") == rs.get("carrier")]
            if same_carrier:
                errs.append(f"{tag}: the same-algorithm iterate setting {exc['setting']} and {same_carrier} both set "
                            f"carrier {rs.get('carrier')} (rule R9)")
        elif g["tier"] != "B":
            errs.append(f"{tag}: run_setting_exception only on Tier B gates (rule R9); this gate is Tier {g['tier']}")
        named = (strict or {}).get(g["gate_id"])
        if named:
            errs.append(f"{tag}: run_setting_exception on a gate named by {', '.join(named)}: a sign-off gate of "
                        "SO-1..SO-4 runs the engine at its tier's settings (rule R9)")
        if exc["setting"] not in names:
            errs.append(f"{tag}: run_setting_exception names {exc['setting']}, which is not in run_settings")
        elif exc["setting"] in allowed:
            errs.append(f"{tag}: run_setting_exception names {exc['setting']}, which Tier {g['tier']} allows anyway")
    for s in engine:
        if s not in allowed and not (exc is not None and exc["setting"] == s):
            errs.append(f"{tag}: engine run setting {s} is not a Tier {g['tier']} setting "
                        f"({sorted(allowed)}); declare run_setting_exception or use a tier setting (rule R9)")
    return errs


def check_policy(policy: dict) -> list:
    """Cross-rules of one policy file; returns human-readable violations."""
    errs = []
    quantities = set(policy["definitions"]["quantities"])
    settings = policy["run_settings"]
    tiers = policy["tiers"]
    stages = set(policy.get("stages") or {})
    samples = policy.get("samples") or {}
    for name, rs in settings.items():
        if rs.get("lineage") == "engine" and rs.get("carrier") not in ("heat", "gas", "electric"):
            errs.append(f"run setting {name}: an engine setting names its carrier")
        if rs.get("purpose") == ITERATE_PURPOSE and rs.get("lineage") != "engine":
            errs.append(f"run setting {name}: a same-algorithm iterate setting is an engine setting (rule R9)")
        if FLOOR_KEY in rs:                                    # rule R9 (policy_v3): a floor of a tier setting
            base = settings.get(rs[FLOOR_KEY])
            if base is None:
                errs.append(f"run setting {name}: {FLOOR_KEY} names {rs[FLOOR_KEY]}, which is not defined")
            else:
                if rs[FLOOR_KEY] not in FLOOR_BASES:
                    errs.append(f"run setting {name}: {FLOOR_KEY} {rs[FLOOR_KEY]} is not one of {list(FLOOR_BASES)} "
                                "(rule R9: the round-off floors are those of the electric tight setting and of "
                                "external_tight)")
                missing = [f for f in FLOOR_FRAGMENTS if f not in str(rs.get("what", ""))]
                if missing:
                    errs.append(f"run setting {name}: a floor's text states the formula; missing {missing} (rule R9)")
                if FLOOR_KEY in base or base.get("purpose") == ITERATE_PURPOSE or rs.get("purpose") == ITERATE_PURPOSE:
                    errs.append(f"run setting {name}: a floor is of a plain setting (its base {rs[FLOOR_KEY]} is a "
                                "floor or a same-algorithm iterate setting, or it is one itself; rule R9)")
                if (base.get("lineage"), base.get("carrier")) != (rs.get("lineage"), rs.get("carrier")):
                    errs.append(f"run setting {name}: a floor has its base's lineage and carrier ({rs[FLOOR_KEY]}: "
                                f"{base.get('lineage')}/{base.get('carrier')}; rule R9)")
    for name, smp in samples.items():                          # rule R13 (policy_v3): a sample derived by removal
        if "derived_from" not in smp and "removed" not in smp:
            continue
        base = samples.get(smp.get("derived_from"))
        removed = [r.get("state") if isinstance(r, dict) else r for r in smp.get("removed") or []]
        if base is None:
            errs.append(f"samples.{name}: derived_from {smp.get('derived_from')} is not a registered sample")
        elif not removed or len(set(removed)) != len(removed) or smp["count"] != base["count"] - len(removed) or \
                smp["report_only"] != base["report_only"]:
            errs.append(f"samples.{name}: a derived sample is its base {smp['derived_from']} without the distinct "
                        f"times it lists under removed (count {smp['count']} = {base['count']} - {len(removed)}?), "
                        "with the same report_only (rule R13)")
        for r in smp.get("removed") or []:
            src = r.get("source") if isinstance(r, dict) else None
            if not isinstance(src, str) or not re.search(REMOVED_SOURCE_RE, src) or not r.get("reason"):
                errs.append(f"samples.{name}: removed time {r.get('state') if isinstance(r, dict) else r} names no "
                            "reason and legacy-side source (the sha256 of the census file or legacy run output that "
                            "decides it; rule R13)")
    for t, tier in tiers.items():
        for s in tier.get("run_settings", []):
            if s not in settings:
                errs.append(f"tiers.{t}: run setting {s} not defined")
            elif settings[s].get("purpose") == ITERATE_PURPOSE:
                errs.append(f"tiers.{t}: {s} is a same-algorithm iterate setting, never a tier setting (rule R9)")
    strict = _strict_gates(policy)
    # rule R13: version 1 supersedes nothing; a later version names what it supersedes and its changed gates
    major = int(str(policy["policy_version"]).split(".")[0])
    sup = policy.get("supersedes")
    if major == 1 and sup is not None:
        errs.append("policy_version 1 supersedes nothing: supersedes must be null")
    if major > 1 and (not isinstance(sup, dict) or "changed_gates" not in sup):
        errs.append(f"policy_version {policy['policy_version']}: supersedes must name the superseded version, its "
                    "sha256, the reason and changed_gates (rule R13)")
    seen_cases, seen_gates = set(), set()
    informed = set()
    for case in policy["cases"]:
        cid = case["case_id"]
        if cid in seen_cases:
            errs.append(f"{cid}: duplicate case_id")
        seen_cases.add(cid)
        conv = case["conventions"]
        to_import = case["data_status"] == "to_be_imported"
        if case["data_status"] == "in_repo" and not str(case["file"]).startswith(
                ("cases/benchmarks/", "cases/reference/honglin_d1/")):
            errs.append(f"{cid}: in_repo case file must be under cases/benchmarks/ or cases/reference/honglin_d1/")
        if conv.get("constants_source") == "case_file" and (case["public"] or case["data_status"] != "in_repo"):
            errs.append(f"{cid}: constants_source case_file only for a private case whose file is in the repository")
        if "heat" in case["carriers"]:
            need = HEAT_CONVENTIONS if not to_import else ("friction_law",)
            if conv.get("constants_source") == "case_file":
                need = tuple(k for k in need if k not in CONSTANT_CONVENTIONS)
            missing = [k for k in need if k not in conv]
            if missing:
                errs.append(f"{cid}: heat case conventions miss {missing}")
        if "gas" in case["carriers"] and "friction_law" not in conv:
            errs.append(f"{cid}: gas case conventions miss friction_law")
        if case["public"] != case["counts_for_public_crosscheck"]:
            errs.append(f"{cid}: counts_for_public_crosscheck must equal public")
        # independent loops (definitions.independent_loops)
        pipe_net = bool({"heat", "gas"} & set(case["carriers"]))
        loops = case.get("independent_loops")
        if loops is None:
            if pipe_net and not to_import:
                errs.append(f"{cid}: independent_loops is null; only an electric-only or a to_be_imported case may "
                            "leave it open")
            if pipe_net and to_import and "independent_loops_min" not in case:
                errs.append(f"{cid}: a to_be_imported case with open independent_loops states independent_loops_min")
        elif not pipe_net:
            errs.append(f"{cid}: an electric-only case has no pipe network: independent_loops must be null")
        if "independent_loops_min" in case and loops is not None:
            errs.append(f"{cid}: independent_loops_min only with independent_loops null")
        # friction-sensitive quantities (rule R10)
        fsq = {e["quantity"]: e["elements"] for e in case.get("friction_sensitive_quantities", [])}
        if conv.get("friction_law") == "not_published" and not fsq:
            errs.append(f"{cid}: friction law not published: friction_sensitive_quantities must list what it decides")
        for q in fsq:
            if q not in quantities:
                errs.append(f"{cid}: friction_sensitive_quantities names unknown quantity {q}")
        for g in case["gates"]:
            gid = g["gate_id"]
            tag = f"{cid} {gid}"
            if gid in seen_gates:
                errs.append(f"{gid}: duplicate gate_id")
            seen_gates.add(gid)
            if g.get("stage") not in stages:
                errs.append(f"{tag}: stage {g.get('stage')} is not one of the policy's stages {sorted(stages)}")
            if g["informed_by_scouting"]:
                informed.add(gid)
                if not g.get("scouting_seen"):
                    errs.append(f"{tag}: informed by scouting, but scouting_seen does not say what was seen")
            if "informed_aspects" in g:
                asp = g["informed_aspects"]
                if not g["informed_by_scouting"]:
                    errs.append(f"{tag}: informed_aspects only on a gate informed by scouting")
                if not asp or len(set(asp)) != len(asp) or not set(asp) <= set(INFORMED_ASPECTS):
                    errs.append(f"{tag}: informed_aspects must list distinct entries of {list(INFORMED_ASPECTS)}")
            unknown = [q for q in g["quantities"] if q not in quantities]
            if unknown:
                errs.append(f"{tag}: quantities not in definitions.quantities: {unknown}")
            for q in g["quantities"]:
                carrier = _carrier(q)
                if carrier and carrier not in case["carriers"]:
                    errs.append(f"{tag}: quantity {q} needs carrier {carrier}")
            if (g["label"] in PUBLIC_LABELS and not case["public"]) or (g["label"] in PRIVATE_LABELS and case["public"]):
                errs.append(f"{tag}: label {g['label']} does not match public = {case['public']}")
            errs += _check_run_settings(tag, g, settings, tiers, strict)
            if "tolerance_rule" in g and not to_import:
                errs.append(f"{tag}: tolerance_rule (numbers fixed at import) only for to_be_imported cases")
            if "sample" in g:
                smp = samples.get(g["sample"])
                if smp is None:
                    errs.append(f"{tag}: sample {g['sample']} is not registered under samples")
                elif smp["report_only"] != g["report_only"]:
                    errs.append(f"{tag}: report_only {g['report_only']} but sample {g['sample']} is registered "
                                f"report_only {smp['report_only']}")
            el = g.get("elements", "all")
            if el != "all" and not set(g["quantities"]) <= PIPE_ELEMENT_QUANTITIES:
                errs.append(f"{tag}: elements {el} applies to pipe quantities only")
            if (conv.get("friction_law") == "not_published" and not g["report_only"] and g["kind"] == "vs_published"):
                for q in g["quantities"]:
                    if fsq.get(q) == "all" or (fsq.get(q) == "loop_pipes" and el != "non_loop_pipes"):
                        errs.append(f"{tag}: {q} is friction-sensitive ({fsq[q]}) and the friction law is not "
                                    "published: report-only or (loop_pipes) elements non_loop_pipes (rule R10)")
            slack_q = [q for q in g["quantities"] if q in SLACK_QUANTITY.values()]
            declared = SLACK_QUANTITY.get(conv.get("slack_power_definition"))
            if len(slack_q) == 1 and declared and slack_q[0] != declared:
                errs.append(f"{tag}: slack quantity {slack_q[0]} but the case declares {declared}")
            exc_dir = (g.get("tier_rule_exception") or {}).get("direction")
            if "tolerances" in informed_aspects(g) and exc_dir in ("looser", "mixed") and \
                    g.get("signoff_eligible") is not False:
                errs.append(f"{tag}: loosened with the scouting results in view: signoff_eligible must be false")
            if "tolerances" not in g:
                continue
            tol = g["tolerances"]
            if set(tol) != set(g["quantities"]):
                errs.append(f"{tag}: tolerance keys {sorted(tol)} != quantities {sorted(g['quantities'])}")
            if g["kind"] == "negative_control":
                if not all("min_abs" in t for t in tol.values()):
                    errs.append(f"{tag}: a negative control needs min_abs entries")
                for q, t in tol.items():
                    if "min_abs" not in t:
                        continue
                    pos = _positive_bound(case, tiers, q)
                    if pos is None:
                        errs.append(f"{tag}: no positive Tier A bound for {q} to set the negative control against")
                    elif t["min_abs"] < NEG_CONTROL_MARGIN * pos:
                        errs.append(f"{tag}: min_abs {t['min_abs']:g} for {q} is below {NEG_CONTROL_MARGIN:g} x the "
                                    f"matching positive Tier A bound {pos:g}: the control would not separate a wrong "
                                    "law from a correct one")
                continue
            if any("min_abs" in t for t in tol.values()):
                errs.append(f"{tag}: min_abs only in negative controls")
            found = set()
            for q, t in tol.items():
                if t.get("exact"):
                    continue
                if g["tier"] in ("A", "B"):
                    default, factor = tier_default(tiers, g["tier"], q)
                    if default is None:
                        continue
                    found.add(_compare(t, default, factor))
                else:
                    if "half_unit_last_digit" not in t or "authors_eps" not in t:
                        errs.append(f"{tag}: Tier C entry {q} needs half_unit_last_digit and authors_eps")
                        continue
                    if t["half_unit_last_digit"] > t["authors_eps"] and "note" not in t:
                        errs.append(f"{tag}: Tier C entry {q}: a half unit above the authors' eps decides the rule; "
                                    "say why in a note (check_case_file ties it to the answer set's precision)")
                    rule = tier_c_rule(t)
                    found.add("equal" if t["abs"] == rule else ("stricter" if t["abs"] < rule else "looser"))
            found.discard("equal")
            actual = ("mixed" if "mixed" in found or len(found) > 1 else found.pop()) if found else None
            if actual != exc_dir:
                errs.append(f"{tag}: tolerances are {actual or 'equal to the tier rule'} relative to the Tier "
                            f"{g['tier']} rule, tier_rule_exception says {exc_dir}")
    disclosed = set(policy["scouting_disclosure"]["informed_gates"])
    if disclosed != informed:
        errs.append(f"scouting_disclosure.informed_gates differs from the gates flagged informed_by_scouting: "
                    f"only listed {sorted(disclosed - informed)}, only flagged {sorted(informed - disclosed)}")
    index = gate_index(policy)
    for item in policy["signoff"]["items"]:
        so = item["id"]
        for gid in item.get("any_of", []) + item.get("all_of", []):
            if gid not in index:
                errs.append(f"{so}: unknown gate {gid}")
                continue
            case, g = index[gid]
            exc_dir = (g.get("tier_rule_exception") or {}).get("direction")
            if g["report_only"]:
                errs.append(f"{so}: report-only gate {gid} cannot satisfy a sign-off item")
            if g.get("signoff_eligible") is False:
                errs.append(f"{so}: {gid} has signoff_eligible false and cannot satisfy a sign-off item")
            if so in PUBLIC_SIGNOFF and (g["tier"] != "A" or g["label"] != "code_vs_code_public" or not case["public"]):
                errs.append(f"{so}: {gid} must be a Tier A code-vs-code gate on public data")
            if so in PUBLIC_SIGNOFF:
                lin = {settings[s]["lineage"] for s in g.get("run_settings", []) if s in settings}
                if "external_gu_group" in lin or "external_independent" not in lin:
                    errs.append(f"{so}: {gid} must compare against a non-Gu-group code (run settings of lineage "
                                f"external_independent, none external_gu_group); it has {sorted(lin)}")
            if so in STRICT_SIGNOFF and exc_dir in ("looser", "mixed"):
                errs.append(f"{so}: {gid} is {exc_dir} than its tier rule and cannot satisfy {so}")
            if so in MULTILOOP_SIGNOFF:
                n = case.get("independent_loops")
                n = case.get("independent_loops_min") if n is None and case["data_status"] == "to_be_imported" else n
                if n is None or n < MIN_MULTILOOP:
                    errs.append(f"{so}: {gid} is on {case['case_id']} with {n} independent loop(s); {so} needs "
                                f">= {MIN_MULTILOOP}")
            if "tolerances" in informed_aspects(g) and exc_dir in ("looser", "mixed"):
                errs.append(f"{so}: {gid} was loosened with the scouting results in view and cannot satisfy "
                            "a sign-off item")
    return errs


# case-entry keys that belong to a gate's registration (rule R13); the gate list itself is compared gate by gate
CASE_REGISTRATION_KEYS = ("case_id", "file", "data_status", "data_source", "public", "counts_for_public_crosscheck",
                          "label", "carriers", "independent_loops", "independent_loops_min", "conventions",
                          "inferred_constants", "friction_insensitive", "friction_sensitive",
                          "friction_sensitive_quantities")


def gate_registration(policy: dict, gate_id: str) -> dict:
    """Everything a gate's registration consists of (rule R13): its whole entry, the definitions of its run
    settings, of its sample and of its tier, and its case entry without the case's gate list. Two versions carry a
    gate unchanged exactly when this is equal in both."""
    case, g = gate_index(policy)[gate_id]
    settings = policy.get("run_settings") or {}
    samples = policy.get("samples") or {}
    return {"gate": g,
            "run_settings": {s: settings.get(s) for s in g.get("run_settings", [])},
            "sample": samples.get(g["sample"]) if "sample" in g else None,
            "tier": (policy.get("tiers") or {}).get(g["tier"]),
            "case": {k: case.get(k) for k in CASE_REGISTRATION_KEYS}}


def check_supersession(prev: dict, new: dict) -> list:
    """Rule R13 between consecutive versions: new.supersedes names prev's version, and supersedes.changed_gates lists
    exactly the gates of prev that new changes or drops (an unchanged gate keeps its execution history, so listing it
    would start a new record and could erase a failure; a new gate is not a change). The sha256 of the superseded
    file is checked by cases/tests/test_s6_policy.py, which has the file."""
    errs = []
    sup = new.get("supersedes")
    if not isinstance(sup, dict):
        return [f"policy_version {new['policy_version']}: supersedes is missing (rules R2, R13)"]
    if sup.get("policy_version") != prev["policy_version"]:
        errs.append(f"supersedes.policy_version {sup.get('policy_version')} != the superseded file's "
                    f"{prev['policy_version']}")
    listed = {}
    for c in sup.get("changed_gates", []):
        if c["gate_id"] in listed:
            errs.append(f"supersedes.changed_gates lists {c['gate_id']} twice")
        listed[c["gate_id"]] = c
    before, after = gate_index(prev), gate_index(new)
    for gid in before:
        if gid not in after:
            if gid not in listed:
                errs.append(f"{gid}: dropped in policy_version {new['policy_version']} but not listed in "
                            "supersedes.changed_gates with its reason (rule R13)")
        elif gate_registration(prev, gid) != gate_registration(new, gid):
            if gid not in listed:
                errs.append(f"{gid}: changed in policy_version {new['policy_version']} but not listed in "
                            "supersedes.changed_gates (rule R13)")
            g_old, g_new = before[gid][1], after[gid][1]
            for aspect, keys in ASPECT_KEYS.items():
                if g_new.get("informed_by_scouting") and aspect not in informed_aspects(g_new):
                    moved = [k for k in keys if g_old.get(k) != g_new.get(k)]
                    if moved:
                        errs.append(f"{gid}: informed_aspects omits {aspect}, but {moved} changed from policy_version "
                                    f"{prev['policy_version']} with the scouting results in view (rule R13)")
            # rule R13 (policy_v3): a sample changed with the results in view only drops the times of the earlier
            # sample that the new sample lists under removed (derived_from the earlier one; check_policy counts them)
            if g_new.get("informed_by_scouting") and "sample" in informed_aspects(g_new) and \
                    g_old.get("sample") != g_new.get("sample") and g_new.get("sample") is not None:
                new_samples, old_samples = new.get("samples") or {}, prev.get("samples") or {}
                smp = new_samples.get(g_new["sample"]) or {}
                if g_old.get("sample") is None or smp.get("derived_from") != g_old["sample"] or \
                        new_samples.get(g_old["sample"]) != old_samples.get(g_old["sample"]):
                    errs.append(f"{gid}: its sample changed with the results in view, so the new sample "
                                f"{g_new['sample']} must be derived_from its earlier sample {g_old.get('sample')}, "
                                "registered unchanged, by removal only (rule R13)")
        elif gid in listed:
            errs.append(f"{gid}: listed in supersedes.changed_gates but carried unchanged: an unchanged gate keeps "
                        "its execution history (rule R13), so it cannot be re-registered to start a new record")
    for gid in sorted(set(listed) - set(before)):
        errs.append(f"{gid}: listed in supersedes.changed_gates but not a gate of policy_version "
                    f"{prev['policy_version']} (a new gate is not a change)")
    return errs


def _answer_half_unit(answer: dict, q: str):
    """(kind, value) of the half unit an answer set implies for quantity q: ('stated', x) from its own
    half_unit_last_digit or printed_decimals, ('digitized', x) from a digitized route, ('full', None) for a full
    double-precision output, ('missing', None) when a published answer states no precision."""
    if "half_unit_last_digit" in answer:
        return "stated", answer["half_unit_last_digit"]
    if "printed_decimals" in answer:
        return "stated", 0.5 * 10.0 ** -answer["printed_decimals"]
    route = answer.get("node_temperature_route")
    if route is not None:
        key = {"heat_Ts_K": "digitization_residual_supply_K", "heat_Tr_K": "digitization_residual_return_K"}.get(q)
        return ("digitized", route[key]) if key else ("missing", None)
    if answer["answer_kind"] in FULL_PRECISION_KINDS:
        return "full", None
    return "missing", None


def check_case_file(doc: dict, case: dict, policy: dict) -> list:
    """Disagreements between a benchmark-case JSON (benchmark_case.schema.json) and its policy case entry."""
    errs = []
    cid = case["case_id"]
    if doc.get("case_id") != cid:
        errs.append(f"{case['file']}: case_id {doc.get('case_id')} != policy {cid}")
    if sorted(doc["carriers"]) != sorted(case["carriers"]):
        errs.append(f"{cid}: carriers {doc['carriers']} != policy {case['carriers']}")
    if doc["provenance"]["licence"]["public"] != case["public"]:
        errs.append(f"{cid}: licence.public != policy public")
    conv = case["conventions"]
    for carrier in ("heat", "gas"):
        model = doc["model"].get(carrier)
        if model is None:
            continue
        for k in ("friction_law", "slack_convention", "slack_power_definition", "load_return", "regulation", "Ta_C",
                  "cp_J_kgK", "rho_kg_m3"):
            if k in conv and k in model and conv[k] != model[k]:
                errs.append(f"{cid}: convention {k} = {conv[k]!r} in the policy, {model[k]!r} in the file")
            if k in conv and k not in model and carrier == "heat":
                errs.append(f"{cid}: convention {k} missing from model.heat")
        if carrier == "heat" and conv.get("constants_source") == "case_file":
            for k in CONSTANT_CONVENTIONS:
                if model.get(k) is None:
                    errs.append(f"{cid}: constants_source case_file but model.heat.{k} is not given")
    # independent loops of the pipe network (definitions.independent_loops)
    loop_pipes = set()
    for carrier in ("heat", "gas"):
        net = doc["network"].get(carrier)
        if net is None:
            continue
        n = cyclomatic(net["nodes"], net["pipes"])
        if case.get("independent_loops") != n:
            errs.append(f"{cid}: independent_loops {case.get('independent_loops')} in the policy, {n} in the "
                        f"{carrier} network of the file")
        if carrier == "heat":
            if len(net.get("loops", [])) != n:
                errs.append(f"{cid}: the file lists {len(net.get('loops', []))} loop(s), its heat network has {n}")
            loop_pipes = {p for lp in net.get("loops", []) for p in lp["pipes"]}
        break
    consts = {c["name"]: c for c in doc["constants"]}
    for ic in case["inferred_constants"]:
        c = consts.get(ic["name"])
        if c is None:
            errs.append(f"{cid}: inferred constant {ic['name']} not in the file's constants")
        elif c["value"] != ic["value"] or c["status"] == "stated":
            errs.append(f"{cid}: inferred constant {ic['name']} = {ic['value']} vs file {c['value']} ({c['status']})")
    gates = {g["gate_id"]: g for g in case["gates"]}
    states = {s["state_id"] for s in doc["states"]}
    answered, answers = set(), {}
    for s in doc["states"]:
        for a in s["expected"]:
            for gid in a["gate_ids"]:
                g = gates.get(gid)
                if g is None:
                    errs.append(f"{cid} {s['state_id']}: gate {gid} is not a gate of this case in the policy")
                    continue
                answered.add(gid)
                answers.setdefault(gid, []).append(a)
                if g["tier"] != a["tier"] or g["report_only"] != a["report_only"]:
                    errs.append(f"{cid} {gid}: tier/report_only {a['tier']}/{a['report_only']} in the file, "
                                f"{g['tier']}/{g['report_only']} in the policy")
                if g["states"] != "all" and s["state_id"] not in g["states"]:
                    errs.append(f"{cid} {gid}: answer in state {s['state_id']} outside the gate's states")
                el = g.get("elements", "all")
                pipes = {f["pipe"] for f in a.get("pipe_flows", [])}
                if el == "non_loop_pipes" and pipes & loop_pipes:
                    errs.append(f"{cid} {gid}: elements non_loop_pipes, but the answer holds loop pipes "
                                f"{sorted(pipes & loop_pipes)}")
                if el == "loop_pipes" and pipes - loop_pipes:
                    errs.append(f"{cid} {gid}: elements loop_pipes, but the answer holds pipes {sorted(pipes - loop_pipes)} "
                                "outside the loops")
    for gid, g in gates.items():
        if g["states"] != "all":
            for st in g["states"]:
                if st not in states:
                    errs.append(f"{cid} {gid}: state {st} not in the file")
        if g["kind"] in ANSWER_GATE_KINDS and "tolerances" in g and gid not in answered:
            errs.append(f"{cid} {gid}: no expected answer set in the file")
        if g["tier"] != "C" or "tolerances" not in g:
            continue
        # Tier C rule input: the half unit follows the answer set's printed precision (tiers.C.rule)
        for q, t in g["tolerances"].items():
            if t.get("exact") or "half_unit_last_digit" not in t:
                continue
            for a in answers.get(gid, []):
                kind, val = _answer_half_unit(a, q)
                h = t["half_unit_last_digit"]
                if kind == "missing":
                    errs.append(f"{cid} {gid}: the answer set states no precision for {q} (printed_decimals, "
                                "half_unit_last_digit or a digitization residual)")
                elif kind == "full":
                    if h > FULL_PRECISION_HALF_UNIT * t["authors_eps"]:
                        errs.append(f"{cid} {gid}: {q} is printed at full double precision, so its half unit is "
                                    f"negligible; the policy's {h:g} is not (<= {FULL_PRECISION_HALF_UNIT:g} authors_eps)")
                elif not math.isclose(h, val, rel_tol=1e-9, abs_tol=0.0):
                    errs.append(f"{cid} {gid}: half_unit_last_digit {h:g} for {q} in the policy, {val:g} from the "
                                f"answer set ({kind})")
    return errs
