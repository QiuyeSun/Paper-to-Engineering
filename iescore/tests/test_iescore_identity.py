"""Case identity is derived from the case content (review finding: 'legacy/asis/abcN' survived changed powers).

Rule: never change a GIVEN power, set point, control mode, topology or data row and keep the same case
identity.  Any difference from the base case gives 'derived/<base>+<hash of the changed components>'.
"""
import json

import numpy as np
import pytest
from iescore_testkit import EXAMPLES, needs_legacy

from iescore import ies134
from iescore.identity import case_fingerprint, case_identity
from iescore.jsoncase import case_from_dict, case_to_dict, dump_json, load_json
from iescore.system import Control, solve_system
from iescore_testkit import raw  # noqa: F401  (pytest fixtures)

pytestmark = needs_legacy


def ident(case):
    return case_identity(case)["identity"]


def test_as_received_abc_rows_keep_their_identity(raw):
    for k in (1, 2, 3, 4):
        c = ies134.build_case(raw=raw, abc=k)
        i = case_identity(c)
        assert i["identity"] == f"legacy/asis/abc{k}" and i["status"] == "base" and i["base_verified"] is True
        assert solve_system(c, "legacy").identity["identity"] == f"legacy/asis/abc{k}"


@pytest.mark.parametrize("edit,component", [
    (lambda c: c.heat.phi.__setitem__(60, c.heat.phi[60] + 5.0), "heat.phi"),
    (lambda c: c.cold.phi.__setitem__(6, c.cold.phi[6] * 1.01), "cold.phi"),
    (lambda c: c.electric.bus.__setitem__((60, 2), c.electric.bus[60, 2] + 0.1), "electric.bus"),
    (lambda c: c.electric.gen.__setitem__((5, 1), c.electric.gen[5, 1] + 0.5), "electric.gen"),
    (lambda c: c.gas.load.__setitem__(60, c.gas.load[60] + 1.0), "gas.nodes"),
    (lambda c: setattr(c.devices.eb[0], "H_MW", 0.5), "devices.eb"),
    (lambda c: setattr(c.devices.cchp[0], "heat_MW", 9.0), "devices.cchp"),
    (lambda c: setattr(c.devices.p2g[0], "P_MW", 2.0), "devices.p2g"),
    (lambda c: setattr(c.devices.ts[0], "H_MW", -0.2), "devices.ts"),
    (lambda c: setattr(c, "control", Control(mode="dc_ebm_local", hs1_base=18.0)), "control"),
    (lambda c: c.electric.branch.__setitem__((111, 10), 1), "electric.branch"),      # close E112
])
def test_any_changed_given_input_makes_the_case_derived(raw, edit, component):
    c = ies134.build_case(raw=raw, abc=1)
    edit(c)
    i = case_identity(c)
    assert i["status"] == "derived" and component in i["changes"]
    assert i["identity"].startswith("derived/legacy/asis/abc1+") and len(i["identity"].split("+")[1]) == 12


def test_topology_static_tables_and_controls_are_derived(raw):
    assert case_identity(ies134.build_case(raw=raw, abc=1, topology="CFG"))["changes"] == ["electric.branch"]
    q = ies134.build_case(ies134.abc_inputs(raw, 1, q_source="static"), raw=raw)
    assert case_identity(q)["changes"] == ["electric.bus"]
    w = ies134.build_case(ies134.abc_inputs(raw, 1, wt_source="static"), raw=raw)
    assert case_identity(w)["changes"] == ["electric.gen"]
    base = solve_system(ies134.build_case(raw=raw, abc=1), "legacy").heat.slack_exact
    for mode in ("dc_ebm", "dc_ebm_cap", "dc_ebm_local"):
        r = solve_system(ies134.build_case(raw=raw, abc=1, control=Control(mode=mode, hs1_base=base - 1.0)), "legacy")
        assert r.identity["status"] == "derived" and r.identity["changes"] == ["control"]
        assert r.identity["identity"].startswith("derived/legacy/asis/abc1+")


def test_same_change_gives_same_identity_and_different_changes_differ(raw):
    a, b, c = (ies134.build_case(raw=raw, abc=1) for _ in range(3))
    a.heat.phi[60] += 1.0
    b.heat.phi[60] += 1.0
    c.heat.phi[60] += 2.0
    assert ident(a) == ident(b) != ident(c)


def test_api_edit_after_build_is_seen_at_solve_time(raw):
    c = ies134.build_case(raw=raw, abc=1)
    r1 = solve_system(c, "legacy")
    c.devices.gb[0].H_MW, c.devices.gb[0].G_m3h = 0.1, 11.145
    r2 = solve_system(c, "legacy")
    assert r1.identity["identity"] == "legacy/asis/abc1" and r2.identity["status"] == "derived"
    assert r2.identity["changes"] == ["devices.gb"]


def test_json_round_trip_keeps_or_derives(raw, tmp_path):
    c = ies134.build_case(raw=raw, abc=2)
    p = dump_json(c, tmp_path / "abc2.json")
    back = load_json(p)
    i = case_identity(back)
    assert i["identity"] == "legacy/asis/abc2" and i["base_verified"] is True        # rebuilt from legacy files
    d = json.loads(p.read_text(encoding="utf-8"))
    d["heat"]["nodes"][60]["phi_MW"] += 5.0
    edited = case_from_dict(d)
    assert case_identity(edited)["changes"] == ["heat.phi"]
    r = solve_system(edited, "legacy")
    from iescore.results import summary
    s = summary(r)
    assert s["case"]["identity"].startswith("derived/legacy/asis/abc2+") and s["result_label"].startswith("derived/")


def test_tampered_stored_base_fingerprint_is_not_trusted(raw):
    c = ies134.build_case(raw=raw, abc=1)
    c.heat.phi[60] += 5.0
    d = case_to_dict(c)
    d["meta"]["base_fingerprint"] = case_fingerprint(c)          # pretend the edited case is the base
    d["meta"]["identity"] = "legacy/asis/abc1"                    # stale label in the file
    i = case_identity(case_from_dict(d))
    assert i["status"] == "derived" and i["base_verified"] is False and "heat.phi" in i["base_fingerprint_mismatch"]


def test_dataset_and_generic_cases(raw):
    a = ies134.abc_inputs(raw, 1)
    inp = ies134.dataset_inputs(raw, a["P"], a["H"], a["G"], a["C"], a["WT"], a["PV"], label="dataset 2019-02-06 14:00",
                                wtpv="v2025")
    c = ies134.build_case(inp, raw=raw)
    i = case_identity(c)
    assert i["status"] == "base" and i["identity"] == f"derived/legacy-inject/2019-02-06T14:00/v2025/qs@{ies134.rows_sha(inp)}"
    t = ies134.build_case(inp, raw=raw, topology="CFG")
    assert ident(t).startswith(i["identity"] + "+") and case_identity(t)["changes"] == ["electric.branch"]
    toy = load_json(EXAMPLES / "toy_3carrier.json")
    i = case_identity(toy)
    assert i["status"] == "no_base" and i["identity"].startswith("unregistered/")


def test_fingerprint_ignores_labels_names_and_profile(raw):
    c = ies134.build_case(raw=raw, abc=1)
    fp = case_fingerprint(c)
    c.heat.node_labels = ["x"] * c.heat.n
    c.devices.eb[0].name = "renamed"
    c.heat.mass_factor = 1.0008                       # profile conventions are set at solve time, not case data
    assert case_fingerprint(c) == fp
    c.heat.phi[0] = 123.0                             # the slack entry of phi is ignored by the model
    assert case_fingerprint(c) == fp
    assert np.all(np.isfinite(c.heat.phi))


def test_rows_edited_after_creation_make_the_case_derived(raw):
    a = ies134.abc_inputs(raw, 1)
    a["H"] = a["H"].copy()
    a["H"][3] += 0.1
    i = case_identity(ies134.build_case(a, raw=raw))
    assert i["status"] == "derived" and i["changes"] == ["heat.phi"]
    d = ies134.abc_inputs(raw, 2)
    inp = ies134.dataset_inputs(raw, d["P"], d["H"], d["G"], d["C"], d["WT"], d["PV"], label="dataset 2019-02-06 14:15")
    orig = ident(ies134.build_case(inp, raw=raw))
    inp["G"] = inp["G"] * 1.01
    c = ies134.build_case(inp, raw=raw)
    assert c.meta["edited_input_rows"] == ["G"]                       # information; the identity uses the content
    assert ident(c) != orig and ident(c).startswith("derived/legacy-inject/2019-02-06T14:15/unspecified/qs@")


# --------------------------------------------------------------- second review: content, not stored labels
def test_identity_comes_from_the_row_content_not_from_the_label(raw):
    # (a) rows edited after abc_inputs(), digests removed: still derived
    a = ies134.abc_inputs(raw, 1)
    del a["_meta"]["row_digests"]
    a["H"] = a["H"] * 1.1
    i = case_identity(ies134.build_case(a, raw=raw))
    assert i["status"] == "derived" and i["identity"].startswith("derived/legacy/asis/abc1+") and i["changes"] == ["heat.phi"]
    # (b) abc3 rows under a stale 'abc=1' label: the content is abc row 3
    b = ies134.abc_inputs(raw, 3)
    b["_meta"] = {"input": "abc=1"}
    cb = ies134.build_case(b, raw=raw)
    assert ident(cb) == "legacy/asis/abc3" and cb.meta["input"] == "abc=3" and cb.meta["input_label_stale"] == "abc=1"
    b["H"] = b["H"] + 0.01                                            # matches no row: derived of the claimed base
    assert ident(ies134.build_case(b, raw=raw)).startswith("derived/legacy/asis/abc1+")
    # (d) bare arrays: their content decides (abc row 2 -> its identity; anything else -> unregistered)
    r2 = {k: v for k, v in ies134.abc_inputs(raw, 2).items() if k != "_meta"}
    assert ident(ies134.build_case(r2, raw=raw)) == "legacy/asis/abc2"
    r2["P"] = r2["P"] * 0.9
    i = case_identity(ies134.build_case(r2, raw=raw))
    assert i["status"] == "no_base" and i["identity"].startswith("unregistered/IES134-arrays+")
    r2b = dict(r2, P=r2["P"] * 1.01)
    assert ident(ies134.build_case(r2b, raw=raw)) != i["identity"]


def test_scaled_dataset_points_get_distinct_identities(raw):
    """(c) a load-scaling study around one dataset point: every scaled point has its own identity."""
    a = ies134.abc_inputs(raw, 1)
    ids = set()
    for f in (1.0, 1.05, 1.1, 1.2):
        inp = ies134.dataset_inputs(raw, a["P"] * f, a["H"], a["G"], a["C"], a["WT"], a["PV"],
                                    timestamp="2019-03-29 00:15", wtpv="v2025")
        x = ident(ies134.build_case(inp, raw=raw))
        assert x.startswith("derived/legacy-inject/2019-03-29T00:15/v2025/qs@")
        ids.add(x)
    assert len(ids) == 4
    inp = ies134.dataset_inputs(raw, a["P"], a["H"], a["G"], a["C"], a["WT"], a["PV"], timestamp="2019-03-29 00:15",
                                wtpv="v2025")
    inp["Q"] = inp["Q"] * 1.5                                         # Q no longer follows the declared rule
    assert "/v2025/q-custom@" in ident(ies134.build_case(inp, raw=raw))


def test_dataset_case_json_round_trip_is_verified_from_its_rows(raw, tmp_path):
    a = ies134.abc_inputs(raw, 3)
    inp = ies134.dataset_inputs(raw, a["P"], a["H"], a["G"], a["C"], a["WT"], a["PV"], timestamp="2019-02-06 14:30",
                                wtpv="v2025")
    c = ies134.build_case(inp, raw=raw)
    p = dump_json(c, tmp_path / "ds.json")
    back = load_json(p)
    i = case_identity(back)
    assert i["identity"] == ident(c) and i["status"] == "base" and i["base_verified"] is True
    d = json.loads(p.read_text(encoding="utf-8"))
    d["heat"]["nodes"][60]["phi_MW"] += 1.0                           # edit content AND the stored fingerprint
    d["meta"]["base_fingerprint"] = case_fingerprint(case_from_dict(d))
    i = case_identity(case_from_dict(d))
    assert i["status"] == "derived" and i["base_verified"] is False and "heat.phi" in i["changes"]
    d = json.loads(p.read_text(encoding="utf-8"))
    d["meta"]["input_rows"]["H"][0] += 1.0                            # stored rows no longer give the digest
    i = case_identity(case_from_dict(d))
    assert i["status"] == "derived" and i["base_verified"] is False


def test_unverifiable_base_is_marked(raw, tmp_path, monkeypatch):
    """Without the legacy files a stored base cannot be rebuilt: base_verified None and '(unverified)'."""
    from iescore.results import summary
    p = dump_json(ies134.build_case(raw=raw, abc=1), tmp_path / "abc1.json")
    case = load_json(p)
    res = solve_system(case, "legacy")

    def gone(*_a, **_k):
        raise FileNotFoundError("legacy/ removed")
    monkeypatch.setattr(ies134, "load_legacy", gone)
    i = case_identity(case)
    assert i["base_verified"] is None and i["identity"] == "legacy/asis/abc1" and i["label"] == "legacy/asis/abc1 (unverified)"
    res.identity = i
    s = summary(res)
    assert s["result_label"].startswith("legacy/asis/abc1 (unverified) |") and s["case"]["identity_verified"] is None


def test_exports_hold_no_absolute_paths(raw, tmp_path):
    from iescore.results import summary
    c = ies134.build_case(raw=raw, abc=1)
    p = dump_json(c, tmp_path / "abc1.json")
    text = p.read_text(encoding="utf-8")
    assert raw["dir"] not in text and str(tmp_path) not in text
    meta = json.loads(text)["meta"]
    assert not any(k.startswith("_") for k in meta) and not str(meta["legacy_dir"]).startswith("/")
    back = load_json(p)
    s = json.dumps(summary(solve_system(back, "legacy")), default=str)
    assert raw["dir"] not in s and str(tmp_path) not in s
    assert back.meta["source_json"] == "<external>/abc1.json"
