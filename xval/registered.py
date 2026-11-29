"""What the harness reads out of the registered texts of the policy: concrete run-setting values, the comparison
entries and element exceptions a gate's registered entry names, and the registered states of cases without a case
file.

Every entry below quotes the fragments of the registered text it comes from, and it is applied only when every
fragment occurs (compared case-insensitively, whitespace collapsed) in that text of the policy file in force or cited;
otherwise nothing is checked and the record says so. Nothing here sets a tolerance: an extra entry's bound is read
from the table the gate names, and only when that table has the sha256 its case pins.

SETTING_CHECKS (rule R9): a gate runs the engine (and the external code) at its registered run settings. The settings
are texts (run_settings.<name>.what); SETTING_CHECKS turns the parts of those texts that name numbers into checks of
the concrete values a run reports. A run whose reported value differs, or that does not report a checked value, is
not a run at the registered settings: the harness logs it as a partial execution (rule R13), never as a complete run.

GATE_EXTRAS: a gate's registered entry can name comparison entries beyond its tolerance map. IES134-LEG-TIGHT does
(compared: "The full table test_tolerances.tight of cases/reference/iescore_legacy_abc1-4.json applies ... its gen_Pg,
gen_Qg, CCHP_C, CCHP_E, CCHP_G and GS1_G entries at the table's values", and one element exception, the gas pipes of
the zero-demand leaves G78 and G87 at the table's f_pipeG_zero_demand_leaves). The tolerance of an extra entry is
{abs: <table value>}, judged by s6_policy.gate_passes like every other entry; the element exception's members are the
table's zero_demand_gas_leaves, and a run must label the elements of both parts of gas_f_m3_h so that the harness can
check that exactly those pipes, and no other, are gated at the looser bound.

CASE_STATES: the registered states of a gate whose case has no case file (or a file without a state list), so that a
complete run can be checked to cover them (rule R3). A sample gate uses its registered sample file instead.

Round-off floors (decision D3, policy_v3): iescore_electric_tight_floor and external_tight_floor are checked only when
the policy in force registers them for the gate; their checks are REQUIRED (a setting of FLOOR_SETTINGS whose
registered text lacks the fragments below is not checkable, so the run is partial, never complete). Their reported
tol_eff must equal max(1e-12, c * eps * S) recomputed by the harness (xval.floor), the achieved residual must not
exceed it and the solve must report converged True. Under external_tight_floor the stopping tolerance of each external
code's own setting is checked against the floor instead of its fixed 1e-12 (FLOOR_OVERRIDES: MATPOWER pf.tol = tol_eff,
pandapower tolerance_mva = tol_eff, which pandapower compares with the infinity norm of its per-unit mismatch on
sn_mva = baseMVA, independent_nr mismatch <= tol_eff), as the setting's text says. The scale S is checked too: an S_el
must equal the harness's own recompute from the run's shared case arrays (xval.floor.s_el_from_shared, to 4 ulp) and,
for a case in CASE_S_EL whose value the setting's registered text names, that registered value (within its relative
tolerance); an S_h entry must carry its per-row table S_rows, S must be its maximum, and reconstruction_ok (the signed
terms rebuild the code's rows) must be True.

Engine convergence (decision D2): an engine run setting (lineage engine) whose reported values say the solve did not
converge (converged False, or any False in a list / dict of per-state flags) makes the execution partial, as an
external code that misses external_tight does (xval.harness._check_settings).
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from .floor import EPS as FLOOR_EPS
from .floor import floor_ok


def norm(text) -> str:
    """Case-folded text with whitespace collapsed (fragment matching)."""
    return re.sub(r"\s+", " ", str(text or "")).strip().casefold()


def has_all(text, fragments) -> bool:
    t = norm(text)
    return all(norm(f) in t for f in fragments)


# setting -> {"fragments": [...registered text...], "checks": {key: (op, value)}}; op "==", "<=", ">=" or "present"
SETTING_CHECKS = {
    "iescore_M2_tight": {
        "fragments": ["ThermalOptions(tol_hyd_mass=1e-15, tol_q=1e-14, tol_T=1e-13, max_outer=2000, stall_outer=400)"],
        "checks": {"tol_hyd_mass": ("==", 1e-15), "tol_q": ("==", 1e-14), "tol_T": ("==", 1e-13),
                   "max_outer": ("==", 2000), "stall_outer": ("==", 400)}},
    "iescore_M2_default": {
        "fragments": ["default ThermalOptions (tol_q 1e-11 kg/s, tol_T 1e-10 K, tol_hyd_mass 1e-12 kg/s)"],
        "checks": {"tol_q": ("==", 1e-11), "tol_T": ("==", 1e-10), "tol_hyd_mass": ("==", 1e-12)}},
    "iescore_M3": {
        "fragments": ["sha256 ad601c16a09fd18e6d1f1a19a8832a578e9da138bb9b96146d75d0f5c3210cf3"],
        "checks": {"unified_newton_sha256": ("==", "ad601c16a09fd18e6d1f1a19a8832a578e9da138bb9b96146d75d0f5c3210cf3")}},
    "iescore_gas_tight": {
        "fragments": ["GasOptions(tol_flow=1e-11, tol_law_rel=1e-14, max_it=200)"],
        "checks": {"tol_flow": ("==", 1e-11), "tol_law_rel": ("==", 1e-14), "max_it": ("==", 200)}},
    "iescore_electric_tight": {
        "fragments": ["ElectricOptions(tol=1e-12)", "max_it 30"],
        "checks": {"tol": ("==", 1e-12), "max_it": ("==", 30)}},
    "iescore_electric_matpower_iterate": {
        "fragments": ["ElectricOptions() at its defaults (tol 1e-10", "max_it 30"],
        "checks": {"tol": ("==", 1e-10), "max_it": ("==", 30)}},
    "external_tight": {
        "fragments": ["converged to <= 1e-12 in its own residual", "the achieved residual is recorded"],
        "checks": {"achieved_residual": ("<=", 1e-12)}},
    "tespy": {
        "fragments": ["min_iter >= 12", "scaled residual <= 1e-14"],
        "checks": {"min_iter": (">=", 12), "scaled_residual": ("<=", 1e-14)}},
    "solutil_polish": {
        "fragments": ["Newton polish to ite_tol 1e-10"],
        "checks": {"ite_tol": ("==", 1e-10)}},
    "solutil_gasflow": {
        "fragments": ["Newton to <= 1e-12 (external_tight)"],
        "checks": {"achieved_residual": ("<=", 1e-12)}},
    "matpower_runpf": {
        "fragments": ["mpoption('pf.tol', 1e-12)"],
        "checks": {"pf.tol": ("==", 1e-12)}},
    "pandapower": {
        "fragments": ["tolerance_mva = 1e-12 MVA"],
        "checks": {"tolerance_mva": ("==", 1e-12)}},
    "independent_nr": {
        "fragments": ["converged to <= 1e-12 p.u. mismatch"],
        "checks": {"achieved_mismatch_pu": ("<=", 1e-12)}},
    "frozen_K_barry": {
        "fragments": ["sha256 of the K vector in the record"],
        "checks": {"K_sha256": ("present", None)}},
    "frozen_K_pandapipes": {
        "fragments": ["the K vector's sha256 and origin in the record"],
        "checks": {"K_sha256": ("present", None), "K_origin": ("present", None)}},
    # ---- decision D3 (policy_v3): round-off floors; the fragments are quoted from the decision text, and the POLICY
    # ---- agent registers them verbatim in run_settings.<name>.what (otherwise every run of the gate is partial)
    "iescore_electric_tight_floor": {
        "required": True,
        "fragments": ["ElectricOptions(tol=tol_eff, max_it=30)", "tol_eff = max(1e-12, c * eps * S_el)", "c = 10",
                      "eps = 2.220446049250313e-16", "S_el = max_i sum_j |Y_ij|"],
        "checks": {"tol": ("eq_key", "tol_eff"), "max_it": ("==", 30), "c": ("==", 10.0), "eps": ("==", FLOOR_EPS),
                   "S_el": ("finite_positive", None), "tol_eff": ("floor_rule", "S_el"), "converged": ("true", None),
                   "achieved_mismatch_pu": ("le_key", "tol_eff")}},
    "external_tight_floor": {
        "required": True, "per_code": True,
        "fragments": ["tol_eff = max(1e-12, c * eps * S)", "c = 10", "MATPOWER pf.tol = tol_eff",
                      "pandapower tolerance_mva = tol_eff, which pandapower compares with the infinity norm of its "
                      "per-unit mismatch", "independent_nr mismatch <= tol_eff",
                      "S_h = the largest, over the code's own residual equations, of the sum of the absolute values "
                      "of that equation's terms"],
        "checks": {"S": ("finite_positive", None), "S_kind": ("in", ("S_el", "S_h")), "c": ("==", 10.0),
                   "eps": ("==", FLOOR_EPS), "tol_eff": ("floor_rule", "S"), "achieved_residual": ("le_key", "tol_eff"),
                   "converged": ("true", None)}},
}
FLOOR_SETTINGS = ("iescore_electric_tight_floor", "external_tight_floor")
# under external_tight_floor: external setting -> (its code's entry name in external_tight_floor, {key: (op, value)})
# with value an expression of that entry ("tol_eff"); "~=" is equality to 4 ulp. pandapower's tolerance_mva is compared
# by pandapower with the infinity norm of its per-unit mismatch on sn_mva = baseMVA (pandapower/pypower/newtonpf.py), so
# its floor is tol_eff itself (decision D3 wrote tol_eff * baseMVA, the same number on the 1 MVA Barry case)
FLOOR_OVERRIDES = {
    "matpower_runpf": ("matpower", {"pf.tol": ("~=", "tol_eff")}),
    "pandapower": ("pandapower", {"tolerance_mva": ("~=", "tol_eff")}),
    "independent_nr": ("independent_nr", {"achieved_mismatch_pu": ("<=", "tol_eff")}),
}

# registered case values of S_el (policy_v3, decision D3): checked when the floor setting's registered text holds the
# fragments; the harness recomputes S_el from the run's shared arrays in any case
CASE_S_EL = {
    "barry_liu2016/paper": {"setting": "iescore_electric_tight_floor",
                            "fragments": ["barry_liu2016/paper S_el = 1.4920104227228761e4 p.u. within 1e-12 relative"],
                            "S_el": 1.4920104227228761e4, "rel": 1e-12},
}

GATE_EXTRAS = {
    "IES134-LEG-TIGHT": {
        "table_file": "cases/reference/iescore_legacy_abc1-4.json",
        "table_path": ("test_tolerances", "tight"),
        "table_pin_re": r"iescore_legacy_abc1-4\.json \(sha256 ([0-9a-f]{64})\)",   # in the case's data_source
        "entries": {"table:gen_Pg": "gen_Pg", "table:gen_Qg": "gen_Qg", "table:CCHP_C": "CCHP_C",
                    "table:CCHP_E": "CCHP_E", "table:CCHP_G": "CCHP_G", "table:GS1_G": "GS1_G"},
        "entries_fragments": ["the full table test_tolerances.tight of cases/reference/iescore_legacy_abc1-4.json "
                              "applies",
                              "its gen_Pg, gen_Qg, CCHP_C, CCHP_E, CCHP_G and GS1_G entries at the table's values"],
        # sub-quantity key -> (policy quantity it splits, table key of its bound, table path of its members)
        "subsets": {"gas_f_m3_h@zero_demand_leaves": ("gas_f_m3_h", "f_pipeG_zero_demand_leaves",
                                                      ("test_tolerances", "zero_demand_gas_leaves"))},
        "subsets_fragments": ["gas_f_m3_h is gated at 1e-7 m3/h on every gas pipe except the pipes of the two "
                              "zero-demand leaves G78 and G87 (test_tolerances.zero_demand_gas_leaves)",
                              "gated at the table's f_pipeG_zero_demand_leaves 1e-6 m3/h",
                              "no other element has an exception"],
    },
}

# registered states of cases without a state list (rule R3: a complete run covers the registered states).
#   "states": a literal list, or {"file": path, "sha256_re": regex on the policy text that pins it} (one state per
#             non-comment line, first tab-separated field);
#   "where":  "case" (the case entry's text) or "gate" (the gate's compared text) holds the fragments.
CASE_STATES = {
    "ies134/legacy": {"where": "case", "fragments": ["abc 1-4: cases/reference/iescore_legacy_abc1-4.json"],
                      "states": ["abc1", "abc2", "abc3", "abc4"],
                      "basis": "case data_source 'abc 1-4' (cases/reference/iescore_legacy_abc1-4.json)"},
    "ies134/abc1_4": {"where": "case", "fragments": ["at abc = 1..4, profiles legacy and corrected"],
                      "states": [f"{p}/abc{k}" for p in ("legacy", "corrected") for k in (1, 2, 3, 4)],
                      "basis": "case data_source 'at abc = 1..4, profiles legacy and corrected'"},
    "matpower/case9": {"where": "case", "fragments": ["MATPOWER 8.1 data/case9.m"], "states": ["base"],
                       "basis": "one power-flow state (MATPOWER data/case9.m as shipped)"},
    "matpower/case118": {"where": "case", "fragments": ["MATPOWER 8.1 data/case118.m"], "states": ["base"],
                         "basis": "one power-flow state (MATPOWER data/case118.m as shipped)"},
}
GATE_STATES = {
    "IES134-M3-REG30": {"where": "gate", "fragments": ["on REG30 (research/rqa/reg30_timestamps.txt)"],
                        "states": {"file": "research/rqa/reg30_timestamps.txt",
                                   "sha256_re": r"research/rqa/reg30_timestamps\.txt, sha256 ([0-9a-f]{64})"},
                        "basis": "REG30 (research/rqa/reg30_timestamps.txt, pinned in samples.season60.composition)"},
}


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _ok(op, got, want, values) -> bool:
    if op == "present":
        return got not in ("", [], {})
    if op == "true":
        return got is True or (type(got).__name__ == "bool_" and bool(got))
    if op == "in":
        return got in want
    if op == "floor_rule":
        return floor_ok(values, want)[0]
    if op in ("eq_key", "le_key"):
        g, w = _num(got), _num(values.get(want))
        return (g is not None and w is not None and math.isfinite(g) and math.isfinite(w)
                and (g == w if op == "eq_key" else g <= w))
    if isinstance(want, str):
        return str(got) == want
    g = _num(got)
    if g is None or not math.isfinite(g):
        return False
    if op == "finite_positive":
        return g > 0
    if op == "~=":
        return abs(g - want) <= 4 * FLOOR_EPS * abs(want)
    return g == want if op == "==" else (g <= want if op == "<=" else g >= want)


def _check_values(name, checks, values, label="") -> tuple:
    problems, checked = [], {}
    for key, (op, want) in checks.items():
        if key not in values or values[key] is None:
            problems.append(f"run setting {name}{label}: {key} not reported (registered: {op} {want})")
            checked[key] = "not reported"
            continue
        got = values[key]
        ok = _ok(op, got, want, values)
        if op == "floor_rule":
            checked[key] = ("ok: " if ok else "differs: ") + floor_ok(values, want)[1]
        else:
            checked[key] = "ok" if ok else f"differs: {got!r} vs registered {op} {want!r}"
        if not ok:
            problems.append(f"run setting {name}{label}: {key} = {got!r}, registered {op} {want!r}"
                            + (f" ({floor_ok(values, want)[1]})" if op == "floor_rule" else ""))
    return problems, checked


def s_h_checks(ent: dict, label: str = "") -> list:
    """Problems of an S_h floor entry (decision D3): the per-row table S_rows must be reported, S must be its maximum,
    and reconstruction_ok (the signed terms rebuild the code's rows) must be True."""
    rows = ent.get("S_rows")
    vals = []
    if isinstance(rows, dict):
        rows = list(rows.values())
    for r in rows if isinstance(rows, (list, tuple)) else []:
        v = _num(r[1] if isinstance(r, (list, tuple)) and len(r) == 2 else r)
        vals.append(v)
    out = []
    if not vals or any(v is None or not math.isfinite(v) or v < 0 for v in vals):
        out.append(f"run setting external_tight_floor{label}: S_h needs its per-row table S_rows (finite, >= 0)")
    elif _num(ent.get("S")) != max(vals):
        out.append(f"run setting external_tight_floor{label}: S {ent.get('S')!r} is not the maximum of S_rows "
                   f"({max(vals)!r})")
    if ent.get("reconstruction_ok") is not True:
        out.append(f"run setting external_tight_floor{label}: reconstruction_ok is {ent.get('reconstruction_ok')!r} "
                   "(the signed terms must rebuild the code's rows)")
    return out


def check_setting_values(name: str, what: str, values: dict, overrides: dict | None = None) -> tuple:
    """(applied: bool, problems: [str], checked: {key: verdict}) for the concrete values a run reports for one
    registered setting. applied is False when the setting has no entry or a fragment is absent from `what`.
    overrides {key: (op, value)} replace the setting's own check of those keys (external_tight_floor, FLOOR_OVERRIDES).
    A per-code setting (external_tight_floor) is checked on each entry of values['codes'] (or on the flat values when
    a single code reports)."""
    spec = SETTING_CHECKS.get(name)
    if spec is None or not has_all(what, spec["fragments"]):
        return False, [], {}
    checks = dict(spec["checks"])
    checks.update(overrides or {})
    if spec.get("per_code"):
        codes = values.get("codes") if isinstance(values.get("codes"), dict) else None
        entries = codes if codes else {str(values.get("code") or "code"): values}
        problems, checked = [], {}
        if not entries:
            return True, [f"run setting {name}: no code entry reported"], {"codes": "not reported"}
        for code, ent in entries.items():
            if not isinstance(ent, dict):
                problems.append(f"run setting {name} [{code}]: entry is not a mapping")
                continue
            p, c = _check_values(name, checks, ent, f" [{code}]")
            if ent.get("S_kind") == "S_h":
                sp = s_h_checks(ent, f" [{code}]")
                c["S_rows"] = "ok" if not sp else "; ".join(sp)
                p += sp
            problems += p
            checked[code] = c
        return True, problems, checked
    problems, checked = _check_values(name, checks, values)
    return True, problems, checked


def floor_entry(values: dict, code: str):
    """The external_tight_floor entry of one code (values['codes'][code], or the flat values naming that code)."""
    if not isinstance(values, dict):
        return None
    codes = values.get("codes")
    if isinstance(codes, dict):
        return codes.get(code)
    return values if values.get("code") == code else None


def floor_overrides(name: str, ext_values: dict) -> tuple:
    """({key: (op, number)}, problem or None): the checks that replace an external setting's fixed stopping tolerance
    under external_tight_floor (FLOOR_OVERRIDES), evaluated from that code's floor entry."""
    if name not in FLOOR_OVERRIDES:
        return {}, None
    code, keys = FLOOR_OVERRIDES[name]
    ent = floor_entry(ext_values, code)
    if ent is None:
        return {k: (op, math.nan) for k, (op, _e) in keys.items()}, \
            f"run setting external_tight_floor reports no entry for code {code!r} (needed to check {name})"
    out = {}
    for key, (op, expr) in keys.items():
        te = _num(ent.get("tol_eff"))
        if expr != "tol_eff":
            raise ValueError(f"FLOOR_OVERRIDES: unknown expression {expr!r}")
        out[key] = (op, math.nan if te is None else te)
    return out, None


def _gate_text(gate: dict) -> str:
    text = " ".join(str(gate.get(k, "")) for k in ("compared", "note"))
    return text + " " + " ".join(str(t.get("note", "")) for t in (gate.get("tolerances") or {}).values()
                                 if isinstance(t, dict))


def extra_keys(gate: dict) -> dict:
    """{key: quantity it splits or None} of the extra entries the gate's registered text names (no file is read)."""
    spec = GATE_EXTRAS.get(gate["gate_id"])
    if spec is None:
        return {}
    text = _gate_text(gate)
    out = {}
    if has_all(text, spec["entries_fragments"]):
        out.update({k: None for k in spec["entries"]})
    if has_all(text, spec["subsets_fragments"]):
        out.update({k: v[0] for k, v in spec["subsets"].items()})
    return out


def _table(spec: dict, case: dict, repo: Path, sha256_file) -> dict:
    m = re.search(spec["table_pin_re"], str(case.get("data_source", "")))
    path = Path(repo) / spec["table_file"]
    if m is None:
        raise ValueError(f"the case entry pins no sha256 for {spec['table_file']}")
    if not path.exists():
        raise ValueError(f"{spec['table_file']} is missing")
    raw, lf = sha256_file(path), sha256_file(path, lf=True)
    if m.group(1) not in (raw, lf):
        raise ValueError(f"{spec['table_file']} sha256 {raw} is not the pinned {m.group(1)}")
    return json.loads(path.read_text(encoding="utf-8"))


def _dig(table, path):
    for k in path:
        table = table[k]
    return table


def gate_extras(gate: dict, case: dict, repo: Path, sha256_file) -> dict:
    """{key: {"tolerance": {...}, "source": text, "splits": quantity or None, "members": [labels] or None}} of the
    extra entries the gate's registered text names (empty for a gate without extras). Raises ValueError when the gate
    names extras but the table is missing or does not carry the sha256 its case pins (the reference would not be the
    registered one)."""
    keys = extra_keys(gate)
    if not keys:
        return {}
    spec = GATE_EXTRAS[gate["gate_id"]]
    try:
        doc = _table(spec, case, repo, sha256_file)
    except ValueError as e:
        raise ValueError(f"{gate['gate_id']}: {e}") from e
    table = _dig(doc, spec["table_path"])
    where = f"{spec['table_file']} {'.'.join(spec['table_path'])}"
    out = {}
    for key, splits in keys.items():
        if splits is None:
            tk = spec["entries"][key]
            out[key] = {"tolerance": {"abs": float(table[tk])}, "source": f"{where}.{tk}", "splits": None,
                        "members": None}
        else:
            q, tk, mpath = spec["subsets"][key]
            out[key] = {"tolerance": {"abs": float(table[tk])}, "source": f"{where}.{tk}", "splits": q,
                        "members": [str(x) for x in _dig(doc, mpath)],
                        "members_source": f"{spec['table_file']} {'.'.join(mpath)}"}
    return out


def check_subset_members(extras: dict, engine_keys, labels: dict) -> tuple:
    """(partial reasons, invalid reasons) for the element exceptions among `extras` that a run returned: both parts
    of the split quantity must be returned and labelled, the exception's elements must be exactly its registered
    members (each label naming one of them, every member present) and the rest must name none of them."""
    partial, invalid = [], []
    for key, x in extras.items():
        q = x.get("splits")
        if q is None or (key not in engine_keys and q not in engine_keys):
            continue
        if key not in engine_keys or q not in engine_keys:
            partial.append(f"{q}: the element exception {key} and the rest of {q} must be returned together")
            continue
        members = set(x["members"])
        lk, lq = labels.get(key), labels.get(q)
        if lk is None or lq is None:
            partial.append(f"{q}: element labels of {key} and {q} not given, so the harness cannot check that only "
                           f"the registered members {sorted(members)} are gated at the exception's bound")
            continue
        named = {str(lab) for lab in lk}
        stray = sorted(lab for lab in named if not any(m == lab or re.search(rf"\b{re.escape(m)}\b", lab)
                                                       for m in members))
        covered = {m for m in members if any(m == lab or re.search(rf"\b{re.escape(m)}\b", lab) for lab in named)}
        leaked = sorted({str(lab) for lab in lq
                         if any(m == str(lab) or re.search(rf"\b{re.escape(m)}\b", str(lab)) for m in members)})
        if stray:
            invalid.append(f"{key}: elements {stray[:10]} are not registered members {sorted(members)} "
                           f"({x.get('members_source')}): no other element has an exception")
        if covered != members:
            invalid.append(f"{key}: registered members {sorted(members - covered)} missing from the exception")
        if leaked:
            invalid.append(f"{q}: elements {leaked[:10]} of the exception's members gated at the stricter bound "
                           f"instead of under {key}")
    return partial, invalid


def _read_state_file(path: Path) -> list:
    return [ln.split("\t")[0].strip() for ln in path.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")]


def registered_states(policy: dict, case: dict, gate: dict, repo: Path, sha256_lf) -> tuple:
    """(states or None, basis or reason) for a gate whose case has no state list, from CASE_STATES / GATE_STATES.
    None when no entry applies (fragments absent): the declared states are then recorded unverified. Raises
    ValueError when an entry applies but its pinned state file is missing or differs."""
    spec = GATE_STATES.get(gate["gate_id"]) or CASE_STATES.get(case["case_id"])
    if spec is None:
        return None, None
    text = gate.get("compared", "") if spec["where"] == "gate" else \
        " ".join(str(case.get(k, "")) for k in ("data_source", "conventions"))
    if not has_all(text, spec["fragments"]):
        return None, f"registered state list not applied: fragments {spec['fragments']} absent"
    st = spec["states"]
    if isinstance(st, list):
        return list(st), spec["basis"]
    blob = json.dumps(policy, default=str)
    m = re.search(st["sha256_re"], blob)
    path = Path(repo) / st["file"]
    if m is None:
        raise ValueError(f"the policy pins no sha256 for {st['file']}")
    if not path.is_file() or sha256_lf(path) != m.group(1):
        raise ValueError(f"{st['file']} is missing or not the registered file (sha256 {m.group(1)})")
    return _read_state_file(path), spec["basis"]
