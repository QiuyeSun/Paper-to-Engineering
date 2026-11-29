"""Case files (S6): the version-1 loader no longer drops unknown keys silently (warning; error under strict), and
the strict version-2 format (closed objects, units in key names, model block, provenance, expected answers)
round-trips version-1 cases with identical fingerprints and bit-identical solutions."""
import copy
import json
import warnings

import numpy as np
import pytest

from iescore.identity import case_fingerprint, case_identity
from iescore.jsoncase import UnknownKeyWarning, case_from_dict, case_to_dict, dump_json, load_json
from iescore.jsoncase_v2 import (LAMINAR_TRANSITION, CaseFormatError, case_from_dict_v2, case_to_dict_v2,
                                 compare_expected, convert_v1, structure_problems)
from iescore.system import solve_system
from iescore_testkit import EXAMPLES, needs_legacy
from iescore_testkit import raw  # noqa: F401  (pytest fixtures)

TOY = EXAMPLES / "toy_3carrier.json"


def toy1():
    return json.loads(TOY.read_text(encoding="utf-8"))


def toy2():
    return convert_v1(toy1(), status="illustrative")


def _same_solution(a, b):
    for ra, rb in ((a.heat, b.heat), (a.cold, b.cold)):
        for k in ("m", "p", "Ts", "Tr", "q", "node_power"):
            assert np.array_equal(getattr(ra, k), getattr(rb, k), equal_nan=True), k
        assert ra.slack_exact == rb.slack_exact
    assert np.array_equal(a.electric.Vm, b.electric.Vm) and np.array_equal(a.electric.Va_deg, b.electric.Va_deg)
    assert np.array_equal(a.gas.P_gauge, b.gas.P_gauge) and np.array_equal(a.gas.f, b.gas.f)


# ------------------------------------------------------------------------------------------- version 1
def test_v1_case_without_unknown_keys_loads_silently():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        load_json(TOY)
        load_json(TOY, strict=True)


def test_v1_unknown_keys_warn_by_default_and_fail_under_strict():
    d = toy1()
    d["heat"]["pipes"][0]["rough_mm"] = 0.4               # per-pipe roughness: not a version-1 key
    d["heat"]["pipes"][2]["rough_mm"] = 0.4
    d["heat"]["friction"] = "colebrook"
    d["gas"]["nodes"][1]["P_set_kPa"] = 280.0
    d["devices"]["heat_pump"] = [{"heat_node": "h1"}]
    d["devices"]["eb"][0]["COP"] = 3.0                    # unknown device field
    d["pumps"] = []
    with pytest.warns(UnknownKeyWarning) as rec:
        case = case_from_dict(d)
    msg = str(rec[0].message)
    for path in ("heat.pipes[*].rough_mm (2x)", "heat.friction", "gas.nodes[*].P_set_kPa", "devices.heat_pump",
                 "devices.eb[*].COP", "pumps"):
        assert path in msg, (path, msg)
    with pytest.raises(ValueError, match="7 unknown key"):
        case_from_dict(d, strict=True)
    # the warning changes nothing else: same fingerprint and solution as the clean case
    clean = load_json(TOY)
    assert case_fingerprint(case) == case_fingerprint(clean)
    assert solve_system(case, "corrected").heat.slack_exact == solve_system(clean, "corrected").heat.slack_exact
    # ... but the ignored keys stay with the case: case.meta / summary['case'] (absent for a clean case)
    from iescore.results import summary
    want = ["heat.friction", "heat.pipes[*].rough_mm (2x)", "gas.nodes[*].P_set_kPa", "devices.heat_pump",
            "devices.eb[*].COP", "pumps"]
    assert sorted(case.meta["ignored_keys_v1"]) == sorted(want)
    assert summary(solve_system(case, "corrected"))["case"]["ignored_keys_v1"] == case.meta["ignored_keys_v1"]
    assert "ignored_keys_v1" not in clean.meta
    assert "ignored_keys_v1" not in summary(solve_system(clean, "corrected"))["case"]
    # never written: the exported files hold only what was read, and a stored record is never trusted
    assert "ignored_keys_v1" not in case_to_dict(case)["meta"]
    assert "ignored_keys_v1" not in case_to_dict_v2(case)["meta"] and "extra" not in case_to_dict_v2(case)["meta"]
    d_stale = toy1()
    d_stale["meta"]["ignored_keys_v1"] = ["forged"]
    assert "ignored_keys_v1" not in case_from_dict(d_stale).meta


def test_cli_strict_case_refuses_unknown_keys_in_one_line(tmp_path, capsys):
    from iescore.cli import main
    d = toy1()
    d["heat"]["pipes"][1]["rough_mm"] = 0.4
    p = tmp_path / "toy_unknown.json"
    p.write_text(json.dumps(d), encoding="utf-8")
    out = tmp_path / "strict"
    assert main(["run", "--case", str(p), "--strict-case", "--profile", "corrected", "--out", str(out)]) == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and err[0].startswith("iescore run: refused: case ") and "heat.pipes[*].rough_mm" in err[0], err
    assert not out.exists()
    with pytest.warns(UnknownKeyWarning):                       # without --strict-case: warned, run, recorded
        assert main(["run", "--case", str(p), "--profile", "corrected", "--out", str(tmp_path / "lax")]) == 0
    s = json.loads((tmp_path / "lax" / "summary.json").read_text(encoding="utf-8"))
    assert s["case"]["ignored_keys_v1"] == ["heat.pipes[*].rough_mm"]


@pytest.mark.parametrize("version,ok", [(1, True), (1.0, True), (1.9, False), ("1", False), (True, False), (None, False),
                                        (2.5, False)])
def test_version_must_be_integral(version, ok):
    d = toy1()
    d["version"] = version
    if ok:
        assert case_from_dict(d, strict=True).name == d["name"]
    else:
        with pytest.raises(ValueError, match="unsupported iescore-case version"):
            case_from_dict(d)


def test_v1_writer_refuses_features_it_cannot_hold():
    import dataclasses
    case = load_json(TOY)
    case.heat = dataclasses.replace(case.heat, friction="colebrook", nu=2.94e-7)
    with pytest.raises(ValueError, match="version 2"):
        case_to_dict(case)


# ------------------------------------------------------------------------------------------- version 2: round trip
def test_toy_v1_to_v2_same_fingerprint_and_bit_identical_solution(tmp_path):
    d2 = toy2()
    assert structure_problems(d2) == []
    c1, c2 = load_json(TOY), case_from_dict_v2(json.loads(json.dumps(d2)))
    assert case_fingerprint(c1) == case_fingerprint(c2)
    assert case_identity(c1)["identity"] == case_identity(c2)["identity"]
    for prof in ("legacy", "corrected"):
        _same_solution(solve_system(c1, prof), solve_system(c2, prof))
    p = dump_json(c2, tmp_path / "toy.v2.json", version=2)        # file round trip through the dispatching loader
    c3 = load_json(p)
    assert case_fingerprint(c3) == case_fingerprint(c1)
    assert json.loads(p.read_text(encoding="utf-8"))["version"] == 2
    assert case_to_dict_v2(c3)["heat"] == d2["heat"]


def test_v2_is_explicit_about_physical_constants():
    d2 = toy2()
    h = d2["heat"]
    assert {"Ts_set_C", "To_C", "Ta_C"} <= set(h) and h["model"]["friction"] == "shifrinson"
    assert {"alpha", "rough_mm", "rho_kg_m3", "cp_kJ_kgK"} <= set(h["model"])
    assert set(d2["gas"]["model"]) == {"rho_kg_m3", "nu_m2_s", "rough_mm", "T_K", "T0_K", "Z"}
    assert d2["meta"]["description"] and d2["meta"]["status"] == "illustrative"


def test_cli_export_v2_and_run_give_the_same_results_csv(tmp_path):
    from iescore.cli import main
    assert main(["export-json", "--case", str(TOY), "--out", str(tmp_path / "t2.json"), "--format-version", "2"]) == 0
    for name, case in (("v1", TOY), ("v2", tmp_path / "t2.json")):
        assert main(["run", "--case", str(case), "--profile", "corrected", "--out", str(tmp_path / name)]) == 0
    assert (tmp_path / "v1" / "results.csv").read_bytes() == (tmp_path / "v2" / "results.csv").read_bytes()


@needs_legacy
@pytest.mark.parametrize("abc", [1, 4])
def test_ies134_export_round_trips_through_v2_with_its_verified_base_identity(raw, abc):
    from iescore import ies134
    case = ies134.build_case(raw=raw, abc=abc)
    d1 = case_to_dict(case)
    c1 = case_from_dict(d1, strict=True)
    c2 = case_from_dict_v2(json.loads(json.dumps(convert_v1(d1))))
    assert case_fingerprint(c2) == case_fingerprint(c1) == case_fingerprint(case)
    i2 = case_identity(c2)
    assert i2["identity"] == f"legacy/asis/abc{abc}" and i2["status"] == "base" and i2["base_verified"] is True
    _same_solution(solve_system(c1, "legacy"), solve_system(c2, "legacy"))


# ------------------------------------------------------------------------------------------- version 2: model block
def heat_only(**model):
    d2 = toy2()
    d = {"format": "iescore-case", "version": 2, "name": "toy-heat", "heat": copy.deepcopy(d2["heat"])}
    d["heat"]["model"].update(model)
    return d


def test_v2_model_block_round_trip_and_fingerprint():
    d = heat_only(friction="colebrook", nu_m2_s=2.94e-7, laminar_transition=LAMINAR_TRANSITION, slack_mode="mix")
    c = case_from_dict_v2(d)
    assert c.heat.friction == "colebrook" and c.heat.nu == 2.94e-7 and c.heat.slack_mode == "mix"
    c_round = case_from_dict_v2(json.loads(json.dumps(case_to_dict_v2(c))))
    assert case_fingerprint(c_round) == case_fingerprint(c)
    base = case_from_dict_v2(heat_only())
    changed = {k for k in set(case_fingerprint(c)) | set(case_fingerprint(base))
               if case_fingerprint(c).get(k) != case_fingerprint(base).get(k)}
    assert changed == {"heat.model"}
    res = solve_system(c, "corrected")
    assert res.converged and res.flags["heat_friction"]["converged"]


def test_v2_fixed_K_and_per_pipe_roughness():
    d = heat_only(friction="fixed_K")
    del d["heat"]["model"]["alpha"], d["heat"]["model"]["rough_mm"]
    K = [0.5 + 0.1 * k for k in range(len(d["heat"]["pipes"]))]
    for k, p in enumerate(d["heat"]["pipes"]):
        p["K_Pa_s2_per_kg2"] = K[k]
    c = case_from_dict_v2(d)
    assert c.heat.friction == "fixed_K" and np.array_equal(c.heat.K(), np.array(K))
    assert case_fingerprint(case_from_dict_v2(json.loads(json.dumps(case_to_dict_v2(c))))) == case_fingerprint(c)
    d = heat_only(friction="colebrook", nu_m2_s=2.94e-7)
    del d["heat"]["model"]["rough_mm"]
    for k, p in enumerate(d["heat"]["pipes"]):
        p["rough_mm"] = 0.2 + 0.05 * k
    c = case_from_dict_v2(d)
    assert np.ndim(c.heat.rough_mm) == 1
    assert case_fingerprint(case_from_dict_v2(json.loads(json.dumps(case_to_dict_v2(c))))) == case_fingerprint(c)


def test_v2_heat_loss_alternatives_convert_to_U():
    d = heat_only()
    p0, p1 = d["heat"]["pipes"][0], d["heat"]["pipes"][1]
    U0, U1, D0, D1 = p0.pop("U_W_m2K"), p1.pop("U_W_m2K"), p0["D_mm"] / 1000, p1["D_mm"] / 1000
    p0["lambda_W_mK"] = U0 * np.pi * D0
    p1["R_mK_W"] = 1.0 / (U1 * np.pi * D1)
    c = case_from_dict_v2(d)
    assert c.heat.U[0] == pytest.approx(U0, rel=1e-15) and c.heat.U[1] == pytest.approx(U1, rel=1e-15)


# ------------------------------------------------------------------------------------------- version 2: strictness
def _set(d, path, value):
    obj = d
    for k in path[:-1]:
        obj = obj[k]
    obj[path[-1]] = value
    return d


@pytest.mark.parametrize("path,value,exc,match", [
    (("heat", "pipes", 0, "roughness"), 0.4, CaseFormatError, r"heat\.pipes\[0\]\.roughness: unknown key"),
    (("heat", "model", "Ts_set"), 120.0, CaseFormatError, "unknown key"),
    (("heat", "nodes", 2, "Ts_set_C"), 100.0, NotImplementedError, "per-node value"),
    (("heat", "pipes", 1, "Ta_C"), 3.0, NotImplementedError, "ambient"),
    (("heat", "pipes", 1, "in_service"), False, NotImplementedError, "out-of-service"),
    (("heat", "pumps"), [{"from": 0, "to": 1}], NotImplementedError, "pumps"),
    (("gas", "compressors"), [{"node": 1}], NotImplementedError, "compressors"),
    (("gas", "nodes", 1, "P_set_kPa"), 280.0, NotImplementedError, "pressure-controlled"),
    (("devices", "heat_pump"), [{"heat_node": "h1"}], NotImplementedError, "heat_pump"),
    (("heat", "model", "nu_m2_s"), 2.94e-7, CaseFormatError, "not used by friction 'shifrinson'"),
    (("heat", "model", "friction"), "colebrook", CaseFormatError, "required by friction 'colebrook'"),
    (("heat", "model", "friction"), "altshul", CaseFormatError, "must be one of"),
    (("heat", "nodes", 3, "type"), "source", CaseFormatError, "disagrees with the sign of phi_MW"),
    (("heat", "slack"), "nope", CaseFormatError, "unknown id 'nope'"),
    (("meta", "status"), "final", CaseFormatError, "status"),
    (("x-converter-note",), "kept", None, None),
])
def test_v2_refuses_instead_of_dropping(path, value, exc, match):
    d = _set(toy2(), path, value)
    if exc is None:
        case = case_from_dict_v2(d)
        assert case.meta["x-converter-note"] == "kept"
        return
    with pytest.raises(exc, match=match):
        case_from_dict_v2(d)


def test_v2_required_keys_and_ids():
    d = toy2()
    del d["heat"]["Ta_C"]                                  # no silent IES134 default
    with pytest.raises(CaseFormatError, match=r"heat\.Ta_C: required key missing"):
        case_from_dict_v2(d)
    d = toy2()
    d["heat"]["nodes"][1]["id"] = d["heat"]["nodes"][0]["id"]
    with pytest.raises(CaseFormatError, match="duplicate ids"):
        case_from_dict_v2(d)
    d = heat_only(friction="fixed_K")
    with pytest.raises(CaseFormatError, match="alpha is not applied"):
        case_from_dict_v2(d)


def test_shipped_schema_agrees_with_the_loader():
    js = pytest.importorskip("jsonschema")
    from iescore.jsoncase_v2 import SCHEMA_PATH, validate_schema
    js.Draft202012Validator.check_schema(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))
    assert validate_schema(toy2()) == []
    assert validate_schema(heat_only(friction="colebrook", nu_m2_s=2.94e-7, slack_mode="mix")) == []
    for path, value in ((("heat", "pipes", 0, "roughness"), 0.4), (("heat", "pumps"), [{}]),
                        (("devices", "heat_pump"), [{}]), (("version",), 1), (("heat", "model", "slack_mode"), "reheat")):
        assert validate_schema(_set(toy2(), path, value)), path
    d = toy2()
    d["heat"]["pipes"][0]["lambda_W_mK"] = 0.2             # two heat-loss keys on one pipe
    assert validate_schema(d)


# ------------------------------------------------------------------------------------------- expected answers
def test_expected_block_is_kept_in_memory_and_compared():
    c = load_json(TOY)
    ref = solve_system(c, "corrected")
    h = ref.heat_net
    exp = {"source": "this solver (self-check)", "evidence": "our-run-of-other-code", "quantities":
           [{"carrier": "heat", "quantity": "m", "id": h.pipe_labels[k], "value": float(ref.heat.m[k]), "unit": "kg/s",
             "tol_abs": 1e-12} for k in range(h.m)]
           + [{"carrier": "heat", "quantity": "Ts", "id": h.node_labels[3], "value": float(ref.heat.Ts[3]), "unit": "degC"},
              {"carrier": "electric", "quantity": "Vm", "id": ref.electric_net.bus_labels[1],
               "value": float(ref.electric.Vm[1]), "unit": "p.u."},
              {"carrier": "heat", "quantity": "exergy", "id": "x", "value": 1.0, "unit": "MW"}]}
    d2 = case_to_dict_v2(c, expected=exp)
    c2 = case_from_dict_v2(json.loads(json.dumps(d2)))
    assert c2.meta["_expected"]["quantities"][0]["value"] == exp["quantities"][0]["value"]
    cmp = compare_expected(solve_system(c2, "corrected"))
    assert cmp["n"] == len(exp["quantities"]) and cmp["unsupported"] == ["heat/exergy/x"]
    assert max(cmp["max_abs"].values()) == 0.0 and cmp["within_tol"] is True
    from iescore.results import summary
    assert "_expected" not in summary(solve_system(c2, "corrected"))["case"]      # never summarised
    bad = copy.deepcopy(d2)
    bad["expected"]["quantities"][0]["unit"] = "t/h"
    with pytest.raises(CaseFormatError, match="kg/s"):
        case_from_dict_v2(bad)
    assert cmp["profile"]["name"] == "corrected" and cmp["profile_requirements"] is None and cmp["profile_mismatch"] == []


@pytest.mark.parametrize("field,value,match", [("tol_abs", -1.0, "must be >= 0"), ("tol_abs", float("nan"), "finite"),
                                               ("tol_abs", "1e-9", "finite number"), ("printed_digits", -1, "integer >= 0"),
                                               ("printed_digits", 2.5, "integer >= 0"), ("id", 3, "expected a string")])
def test_expected_entries_are_validated_as_in_the_schema(field, value, match):
    d = toy2()
    h = load_json(TOY).heat
    d["expected"] = {"source": "x", "quantities": [{"carrier": "heat", "quantity": "m", "id": h.pipe_labels[0],
                                                    "value": 1.0, "unit": "kg/s", field: value}]}
    with pytest.raises(CaseFormatError, match=match):
        case_from_dict_v2(d)
    d["expected"]["quantities"][0][field] = {"tol_abs": 0.0, "printed_digits": 4, "id": h.pipe_labels[0]}[field]
    case_from_dict_v2(d)
    try:
        from iescore.jsoncase_v2 import validate_schema
        import jsonschema  # noqa: F401
    except ImportError:
        return
    assert validate_schema(d) == []
    if field != "tol_abs" or value == value:                    # (NaN is not JSON)
        d["expected"]["quantities"][0][field] = value
        assert validate_schema(d), (field, value)


# ------------------------------------------------------------------------------------------- profile requirements
def heat_benchmark(**req):
    d = heat_only()
    d["meta"] = {"status": "external-benchmark", "profile_requirements": req}
    return d


LEGACY_REQ = {"thermal_mass_factor": 1.0008, "load_return": "fixed", "sink_slack_Tr_C": None}


def test_profile_requirements_refuse_a_contradicting_profile():
    from iescore.profiles import ProfileRequirementError, get_profile
    from iescore.system import SolveOptions
    case = case_from_dict_v2(heat_benchmark(**LEGACY_REQ))
    assert case.meta["profile_requirements"] == LEGACY_REQ
    res = solve_system(case, "legacy")                           # 1.0008 matches 3.6 * 0.278 within 1e-12
    assert res.converged and "profile_mismatch" not in res.flags
    with pytest.raises(ProfileRequirementError) as exc:
        solve_system(case, "corrected")
    assert isinstance(exc.value, ValueError)
    assert "thermal_mass_factor" in str(exc.value) and "load_return" in str(exc.value)
    with pytest.raises(ProfileRequirementError, match="sink_slack_Tr_C"):
        solve_system(case, get_profile("legacy").with_(sink_slack_Tr=60.0))
    same = solve_system(case, get_profile("legacy").with_(sink_slack_Tr=float(case.heat.To)))   # = To: the same physics
    assert same.converged
    flagged = solve_system(case, "corrected", SolveOptions(profile_requirements="flag"))
    assert flagged.converged and len(flagged.flags["profile_mismatch"]) == 2
    from iescore.results import summary
    s = summary(flagged)
    assert s["case"]["profile_requirements"] == LEGACY_REQ and s["flags"]["profile_mismatch"]
    with pytest.raises(ValueError, match="'refuse' or 'flag'"):
        solve_system(case, "legacy", SolveOptions(profile_requirements="ignore"))
    anyc = case_from_dict_v2(heat_benchmark(thermal_mass_factor="any", load_return="any", sink_slack_Tr_C="any"))
    assert solve_system(anyc, "corrected").converged and solve_system(anyc, "legacy").converged


def test_profile_requirements_round_trip_and_never_enter_the_fingerprint(tmp_path):
    case = case_from_dict_v2(heat_benchmark(**LEGACY_REQ))
    d = case_to_dict_v2(case)
    assert d["meta"]["profile_requirements"] == LEGACY_REQ and d["meta"]["status"] == "external-benchmark"
    assert case_from_dict_v2(json.loads(json.dumps(d))).meta["profile_requirements"] == LEGACY_REQ
    plain = case_from_dict_v2(heat_only())
    assert case_fingerprint(case) == case_fingerprint(plain)
    v1 = case_from_dict(json.loads(json.dumps(case_to_dict(case))))      # version 1 keeps it in its free-form meta
    assert v1.meta["profile_requirements"] == LEGACY_REQ
    from iescore.profiles import ProfileRequirementError
    with pytest.raises(ProfileRequirementError):
        solve_system(v1, "corrected")


@pytest.mark.parametrize("req,match", [
    ({"thermal_mass_factor": 1.0}, r"missing \['load_return', 'sink_slack_Tr_C'\]"),
    (None, "must state the profile conventions"),
    ({**LEGACY_REQ, "thermal_mass_factor": 0.0}, "thermal_mass_factor: must be a finite number > 0"),
    ({**LEGACY_REQ, "load_return": "mixed"}, "load_return: must be one of"),
    ({**LEGACY_REQ, "sink_slack_Tr_C": "To"}, "sink_slack_Tr_C"),
    ({**LEGACY_REQ, "mass_factor": 1.0}, r"profile_requirements\.mass_factor: unknown key")])
def test_profile_requirements_are_validated(req, match):
    d = heat_benchmark(**(req or {}))
    if req is None:
        del d["meta"]["profile_requirements"]
    with pytest.raises(CaseFormatError, match=match):
        case_from_dict_v2(d)


def test_external_benchmark_with_gas_needs_the_gas_conventions():
    d = toy2()
    d["meta"]["status"] = "external-benchmark"
    d["meta"]["profile_requirements"] = dict(LEGACY_REQ)
    with pytest.raises(CaseFormatError, match=r"missing \['gas_re_convention', 'gas_pressure_basis', 'gas_friction'\]"):
        case_from_dict_v2(d)
    d["meta"]["profile_requirements"].update(gas_re_convention="kinematic", gas_pressure_basis="absolute",
                                             gas_friction="altshul")
    with pytest.raises(CaseFormatError, match=r"missing \['P_atm_kPa'\]"):
        case_from_dict_v2(d)
    d["meta"]["profile_requirements"].update(P_atm_kPa=101.325, thermal_mass_factor=1.0, load_return="mix")
    case = case_from_dict_v2(d)
    assert solve_system(case, "corrected").converged
    from iescore.profiles import ProfileRequirementError
    with pytest.raises(ProfileRequirementError, match="gas_re_convention"):
        solve_system(case, "legacy")
    d["meta"]["extra"] = {"profile_requirements": {}}
    with pytest.raises(CaseFormatError, match="belong in meta.profile_requirements"):
        case_from_dict_v2(d)


def test_cli_refuses_a_profile_that_contradicts_the_case_in_one_line(tmp_path, capsys):
    from iescore.cli import main
    p = tmp_path / "bench.v2.json"
    p.write_text(json.dumps(heat_benchmark(thermal_mass_factor=1.0, load_return="mix", sink_slack_Tr_C=None)),
                 encoding="utf-8")
    out = tmp_path / "default"
    assert main(["run", "--case", str(p), "--out", str(out)]) == 2            # default profile: legacy
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and err[0].startswith("iescore run: refused: case 'toy-heat': profile 'legacy' contradicts"), err
    assert "satisfy them with --thermal-mass-factor 1.0 --load-return mix, or pass --profile-requirements flag" in err[0]
    assert "SolveOptions" not in err[0]                                      # CLI flags, not the API
    assert not out.exists()
    assert main(["run", "--case", str(p), "--profile", "corrected", "--out", str(tmp_path / "ok")]) == 0
    s = json.loads((tmp_path / "ok" / "summary.json").read_text(encoding="utf-8"))
    assert s["case"]["profile_requirements"]["thermal_mass_factor"] == 1.0 and s["profile"]["name"] == "corrected"


# ------------------------------------------------------------------------------------------- CLI profile overrides
_PARSER = []


def _parse(argv):
    from iescore import cli
    if not _PARSER:
        _PARSER.append(cli.build_parser())
    return _PARSER[0].parse_args(argv)


def _apply_fixes(argv, fixes):
    """argv with the (flag, value) pairs of cli.requirement_fixes: value None = drop the flag (and its value)."""
    out = list(argv)
    for flag, value in fixes:
        if value is None:
            while flag in out:
                i = out.index(flag)
                del out[i:i + 2]
        else:
            out += [flag, value]
    return out


def test_cli_profile_override_flags_cover_every_requirement_and_default_to_no_override():
    from iescore import cli
    from iescore.profiles import PROFILES, REQUIREMENTS, Profile
    import dataclasses
    assert set(cli.REQUIREMENT_FLAGS) == set(REQUIREMENTS)
    for key, flag in cli.REQUIREMENT_FLAGS.items():                  # each flag sets the field the key states
        assert cli.PROFILE_OVERRIDES[flag][1] == REQUIREMENTS[key][0], key
    assert {f.name for f in dataclasses.fields(Profile)} - {v[1] for v in cli.PROFILE_OVERRIDES.values()} == {"name"}
    for cmd in (["run", "--out", "o"], ["compare", "--ws", "w.mat"], ["export-json", "--out", "o.json"]):
        for prof in ("legacy", "corrected"):
            a = _parse(cmd + ["--profile", prof])
            assert all(getattr(a, dest) is None for dest, _f in cli.PROFILE_OVERRIDES.values())
            assert cli.profile_from_args(a) is PROFILES[prof]         # no override: the PROFILES object itself
            assert a.profile_requirements == "refuse"
            if cmd[0] != "export-json":
                assert cli.opts_from_args(a).profile_requirements == "refuse"
    a = _parse(["run", "--out", "o", "--thermal-mass-factor", "1.0", "--load-return", "mix", "--gas-re", "kinematic",
                "--gas-pressure", "absolute", "--p-atm", "100.5", "--profile-requirements", "flag"])
    prof = cli.profile_from_args(a)
    assert (prof.name, prof.thermal_mass_factor, prof.load_return, prof.gas_re, prof.gas_pressure, prof.P_atm) == \
        ("legacy", 1.0, "mix", "kinematic", "absolute", 100.5)
    assert cli.opts_from_args(a).profile_requirements == "flag"
    for bad in (["--thermal-mass-factor", "0"], ["--thermal-mass-factor", "nan"], ["--p-atm", "-1"], ["--p-atm", "x"],
                ["--load-return", "mixed"], ["--gas-re", "rho"], ["--gas-pressure", "gauge"],
                ["--profile-requirements", "ignore"]):
        with pytest.raises(SystemExit) as exc:
            _parse(["run", "--out", "o"] + bad)
        assert exc.value.code == 2, bad


def test_cli_can_satisfy_every_valid_requirement_block():
    """Exhaustive over a grid of complete blocks (every enum value, exact and legacy mass factor, sink-slack Tr null
    and a number, two P_atm values, 'any'), both profiles, with and without a stray --sink-slack-tr: the flags the
    refusal names make the profile satisfy the block, and no flag is named when nothing conflicts."""
    import itertools
    from iescore import cli
    from iescore.profiles import profile_conflicts
    toy = load_json(TOY)
    nets = (("heat", toy.heat), ("cold", toy.cold))
    grid = {"thermal_mass_factor": (1.0, 1.0008, "any"), "load_return": ("fixed", "mix"),
            "sink_slack_Tr_C": (None, 45.0, -5.0), "gas_re_convention": ("legacy", "kinematic"),
            "gas_pressure_basis": ("gauge_as_absolute", "absolute", "any"), "gas_friction": ("altshul", "weymouth"),
            "P_atm_kPa": (101.325, 100.0)}
    n = 0
    for values in itertools.product(*grid.values()):
        req = dict(zip(grid, values))
        for prof_name, extra in itertools.product(("legacy", "corrected"), ([], ["--sink-slack-tr", "60"])):
            argv = ["run", "--case", "c.json", "--out", "o", "--profile", prof_name] + extra
            prof = cli.profile_from_args(_parse(argv))
            conflicts = profile_conflicts(req, prof, nets)
            fixes = cli.requirement_fixes(req, prof, nets)
            assert bool(fixes) == bool(conflicts), (req, prof_name, extra)
            fixed = cli.profile_from_args(_parse(_apply_fixes(argv, fixes)))
            assert profile_conflicts(req, fixed, nets) == [], (req, prof_name, extra, fixes)
            n += 1
    assert n == 3 * 2 * 3 * 2 * 3 * 2 * 2 * 4


def test_cli_profile_overrides_run_a_benchmark_the_named_profiles_refuse(tmp_path, capsys):
    """The recheck's example: a heat benchmark stating the exact mass factor and Tr = To at the loads is refused by
    both named profiles; the overrides the refusal names run it, and both routes give the same results.csv."""
    from iescore.cli import main
    p = tmp_path / "bench.v2.json"
    p.write_text(json.dumps(heat_benchmark(thermal_mass_factor=1.0, load_return="fixed", sink_slack_Tr_C=None)),
                 encoding="utf-8")
    for prof, fix in (("legacy", "--thermal-mass-factor 1.0"), ("corrected", "--load-return fixed")):
        out = tmp_path / f"refused_{prof}"
        assert main(["run", "--case", str(p), "--profile", prof, "--out", str(out)]) == 2
        err = capsys.readouterr().err.strip().splitlines()
        assert len(err) == 1 and f"satisfy them with {fix}, or pass --profile-requirements flag" in err[0], err
        assert not out.exists()
    runs = {"legacy": ["--thermal-mass-factor", "1.0"], "corrected": ["--load-return", "fixed"]}
    for prof, flags in runs.items():
        assert main(["run", "--case", str(p), "--profile", prof, *flags, "--out", str(tmp_path / prof)]) == 0
        s = json.loads((tmp_path / prof / "summary.json").read_text(encoding="utf-8"))
        assert s["profile"]["thermal_mass_factor"] == 1.0 and s["profile"]["load_return"] == "fixed"
        assert s["profile_is_standard"] is False and "(modified" in s["result_label"]
        assert "profile_mismatch" not in s["flags"]
    assert (tmp_path / "legacy" / "results.csv").read_bytes() == (tmp_path / "corrected" / "results.csv").read_bytes()
    assert main(["run", "--case", str(p), "--profile", "legacy", "--profile-requirements", "flag",
                 "--out", str(tmp_path / "flagged")]) == 0
    s = json.loads((tmp_path / "flagged" / "summary.json").read_text(encoding="utf-8"))
    assert [m.split(":")[0] for m in s["flags"]["profile_mismatch"]] == ["thermal_mass_factor"]
    assert main(["run", "--case", str(p), "--profile", "legacy", "--thermal-mass-factor", "1.0", "--sink-slack-tr", "60",
                 "--out", str(tmp_path / "sink")]) == 2                   # null = To: a stray sink-slack Tr is refused
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and "satisfy them without --sink-slack-tr, or pass" in err[0], err
    assert not (tmp_path / "sink").exists()


def test_cli_profile_overrides_satisfy_gas_requirements(tmp_path, capsys):
    from iescore import cli
    from iescore.profiles import get_profile
    d = toy2()
    req = {"thermal_mass_factor": 1.0008, "load_return": "fixed", "sink_slack_Tr_C": None,
           "gas_re_convention": "legacy", "gas_pressure_basis": "absolute", "gas_friction": "weymouth", "P_atm_kPa": 100.0}
    d["meta"].update(status="external-benchmark", profile_requirements=req)
    p = tmp_path / "toy_bench.v2.json"
    p.write_text(json.dumps(d), encoding="utf-8")
    case = case_from_dict_v2(d)
    fixes = cli.requirement_fixes(req, get_profile("corrected"), (("heat", case.heat), ("cold", case.cold)))
    assert fixes == [("--thermal-mass-factor", "1.0008"), ("--load-return", "fixed"), ("--gas-re", "legacy"),
                     ("--gas-friction", "weymouth"), ("--p-atm", "100.0")]
    base = ["run", "--case", str(p), "--profile", "corrected"]
    assert cli.main(base + ["--out", str(tmp_path / "no")]) == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and " ".join(f"{f} {v}" for f, v in fixes) in err[0], err
    assert cli.main(_apply_fixes(base, fixes) + ["--out", str(tmp_path / "ok")]) == 0
    s = json.loads((tmp_path / "ok" / "summary.json").read_text(encoding="utf-8"))
    pr = s["profile"]
    assert (pr["gas_re"], pr["gas_pressure"], pr["gas_friction"], pr["P_atm"], pr["load_return"]) == \
        ("legacy", "absolute", "weymouth", 100.0, "fixed") and s["converged"] is True


# ------------------------------------------------------------------------------------------- CLI export-json
def test_cli_export_json_version1_refuses_a_version2_only_feature_in_one_line(tmp_path, capsys):
    import dataclasses
    from iescore.cli import main
    case = load_json(TOY)
    case.heat = dataclasses.replace(case.heat, friction="colebrook", nu=2.94e-7)
    src = dump_json(case, tmp_path / "toy_colebrook.v2.json", version=2)
    out = tmp_path / "sub" / "toy_colebrook.v1.json"
    assert main(["export-json", "--case", str(src), "--format-version", "1", "--out", str(out)]) == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and err[0].startswith("iescore export-json: refused: --format-version 1 cannot represent "
                                               "heat.friction=colebrook"), err
    assert "--format-version 2" in err[0]
    assert not out.parent.exists()                               # nothing written, not even the directory
    assert main(["export-json", "--case", str(src), "--format-version", "2", "--out", str(out)]) == 0
    assert load_json(out).heat.friction == "colebrook"


def test_shipped_schema_agrees_with_the_loader_on_profile_requirements():
    pytest.importorskip("jsonschema")
    from iescore.jsoncase_v2 import validate_schema
    assert validate_schema(heat_benchmark(**LEGACY_REQ)) == []
    assert validate_schema(heat_benchmark(thermal_mass_factor="any", load_return="any", sink_slack_Tr_C="any",
                                          gas_pressure_basis="absolute", P_atm_kPa=101.325)) == []
    for bad in ({"thermal_mass_factor": 0.0}, {"load_return": "mixed"}, {"sink_slack_Tr_C": "To"}, {"mass_factor": 1.0},
                {"gas_friction": "colebrook"}, {"P_atm_kPa": -1.0}):
        assert validate_schema(heat_benchmark(**{**LEGACY_REQ, **bad})), bad
    # the conditional rules are in the schema too (top-level allOf): an incomplete external benchmark, meta.extra
    assert validate_schema(heat_benchmark(thermal_mass_factor="any", gas_pressure_basis="absolute", P_atm_kPa=101.325))
    d = heat_benchmark(**LEGACY_REQ)
    d["meta"]["extra"] = {"profile_requirements": {}}
    assert validate_schema(d)


# a complete block for the 3-carrier toy; every rule of the loader on it is mirrored by the shipped schema
FULL_REQ = {"thermal_mass_factor": 1.0, "load_return": "mix", "sink_slack_Tr_C": None, "gas_re_convention": "kinematic",
            "gas_pressure_basis": "absolute", "gas_friction": "altshul", "P_atm_kPa": 101.325}


def _carrier_doc(carriers):
    """The toy restricted to ``carriers`` (no devices: they couple carriers), without meta."""
    d2 = toy2()
    d = {"format": "iescore-case", "version": 2, "name": f"toy-{'-'.join(carriers)}"}
    for c in carriers:
        d[c] = copy.deepcopy(d2[c])
    if set(carriers) == {"electric", "gas", "heat", "cold"}:
        d["devices"], d["control"] = d2["devices"], d2["control"]
    return d


def _requirement_variants():
    """(label, meta) pairs over the profile-requirements rules of the loader: block absent / empty / complete,
    complete minus each key, 'any' per key, the gauge basis without P_atm, the basis 'any' without P_atm, the thermal
    or gas keys only, and the block misplaced in meta.extra."""
    out = []
    for status in ("external-benchmark", "illustrative", None):
        base = {} if status is None else {"status": status}
        out += [(f"{status}: no block", dict(base)), (f"{status}: req={{}}", {**base, "profile_requirements": {}}),
                (f"{status}: full", {**base, "profile_requirements": dict(FULL_REQ)})]
        for k in FULL_REQ:
            out.append((f"{status}: without {k}",
                        {**base, "profile_requirements": {kk: v for kk, v in FULL_REQ.items() if kk != k}}))
            out.append((f"{status}: {k}=any", {**base, "profile_requirements": {**FULL_REQ, k: "any"}}))
        no_atm = {k: v for k, v in FULL_REQ.items() if k != "P_atm_kPa"}
        out += [(f"{status}: gauge, no P_atm", {**base, "profile_requirements": {**no_atm, "gas_pressure_basis":
                                                                                  "gauge_as_absolute"}}),
                (f"{status}: basis any, no P_atm", {**base, "profile_requirements": {**no_atm, "gas_pressure_basis": "any"}}),
                (f"{status}: thermal keys only", {**base, "profile_requirements": {k: FULL_REQ[k] for k in
                                                  ("thermal_mass_factor", "load_return", "sink_slack_Tr_C")}}),
                (f"{status}: gas keys only", {**base, "profile_requirements": {k: FULL_REQ[k] for k in
                                              ("gas_re_convention", "gas_pressure_basis", "gas_friction", "P_atm_kPa")}}),
                (f"{status}: meta.extra", {**base, "profile_requirements": dict(FULL_REQ),
                                           "extra": {"profile_requirements": dict(FULL_REQ)}}),
                (f"{status}: meta.extra {{}}", {**base, "extra": {"profile_requirements": {}}})]
    return out


@pytest.mark.parametrize("carriers", [("electric",), ("gas",), ("heat",), ("cold",), ("heat", "cold"),
                                      ("electric", "gas", "heat", "cold")], ids="+".join)
def test_loader_and_schema_agree_on_the_profile_requirements_rules(carriers):
    """Every variant is accepted by both or rejected by both (the S6a-1 recheck found 9 cases the loader rejected and
    the schema accepted); the loader rejects only for a profile-requirements reason, so no agreement is vacuous."""
    pytest.importorskip("jsonschema")
    from iescore.jsoncase_v2 import validate_schema
    plain = _carrier_doc(carriers)
    case_from_dict_v2(copy.deepcopy(plain))                     # the carrier document itself is valid
    assert validate_schema(plain) == []
    seen, disagree = {}, []
    for label, meta in _requirement_variants():
        d = copy.deepcopy(plain)
        d["meta"] = copy.deepcopy(meta)
        try:
            case_from_dict_v2(json.loads(json.dumps(d)))
            loader = True
        except CaseFormatError as exc:
            assert "profile_requirements" in str(exc) or "profile requirements" in str(exc), (label, str(exc))
            loader = False
        schema = validate_schema(d) == []
        seen[label] = loader
        if loader != schema:
            disagree.append((label, loader, validate_schema(d)[:2]))
    assert disagree == [], disagree
    thermal, gas = bool({"heat", "cold"} & set(carriers)), "gas" in carriers
    assert seen["external-benchmark: no block"] is (not thermal and not gas)       # electric-only needs no block
    assert seen["external-benchmark: full"] and seen["illustrative: req={}"] and seen["None: thermal keys only"]
    assert seen["external-benchmark: without load_return"] is not thermal
    assert seen["external-benchmark: without gas_friction"] is not gas
    assert seen["external-benchmark: gauge, no P_atm"] and seen["external-benchmark: basis any, no P_atm"]
    assert seen["external-benchmark: without P_atm_kPa"] is not gas                # basis 'absolute' needs P_atm
    assert seen["illustrative: without P_atm_kPa"]                                  # only external benchmarks
    assert not seen["illustrative: meta.extra {}"] and not seen["external-benchmark: meta.extra"]
