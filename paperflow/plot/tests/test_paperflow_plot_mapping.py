"""Concept mapping: consistent with the iesresults dictionary (units, meaning, sign), declared unit conversions only,
cold-network sign conventions."""
import json
import math
import shutil

import pytest

from paperflow.plot.mapping import (ADAPTER_DICTIONARIES, CONCEPTS_FILE, UNITS_FILE, ConceptRefused, Mapping,
                                    MappingError, check_against_dictionary)


def test_mapping_matches_the_iesresults_dictionary():
    assert check_against_dictionary() == []


def test_mapping_version_and_record():
    m = Mapping()
    rec = m.record()
    assert rec["version"] == m.doc["version"] and len(rec["sha256"]) == 64 and len(rec["units_sha256"]) == 64
    assert len(m.concepts) >= 60


def test_broken_mapping_is_detected(tmp_path):
    doc = json.loads(CONCEPTS_FILE.read_text(encoding="utf-8"))
    t = doc["concepts"]["supply_temperature"]["carriers"]["heat"]["alternatives"][0]["terms"][0]
    t["unit"] = "kg/s"                                     # a unit the dictionary does not use
    doc["concepts"]["voltage_magnitude"]["carriers"]["electric"]["alternatives"][0]["terms"][0]["phrase"] = "pressure"
    p = tmp_path / "concepts.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    probs = check_against_dictionary(Mapping(p, UNITS_FILE))
    assert any("supply_temperature" in x and "unit" in x for x in probs)
    assert any("voltage_magnitude" in x and "phrase" in x for x in probs)
    doc["concepts"]["voltage_magnitude"]["carriers"]["electric"]["alternatives"][0]["terms"][0]["unit"] = "volts"
    p.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(MappingError):
        Mapping(p, UNITS_FILE)


def test_unit_conversions_are_declared_and_exact():
    m = Mapping()
    assert m.conversion("t/h", "kg/s") == (1 / 3.6, 0.0)
    assert m.conversion("degC", "K") == (1.0, 273.15)
    assert m.conversion("MW", "MW") == (1.0, 0.0)
    with pytest.raises(MappingError):
        m.conversion("MW", "degC")
    with pytest.raises(MappingError):
        m.conversion("kg/s", "m3/h")                       # no undeclared conversion, however plausible
    units = json.loads(UNITS_FILE.read_text(encoding="utf-8"))
    for c in units["conversions"]:
        back = m.conv.get((c["to"], c["from"]))
        if back:
            v = 12.5
            assert math.isclose((v * c["factor"] + c["offset"]) * back[0] + back[1], v, rel_tol=1e-15, abs_tol=1e-12)
    for (a, b), (f, o) in m.conv.items():
        assert a in m.units and b in m.units and math.isfinite(f) and math.isfinite(o)


def test_cold_sign_conventions():
    m = Mapping()
    for cid in ("pipe_heat_loss", "pipe_heat_loss_supply", "network_heat_loss", "heat_slack_power"):
        with pytest.raises(ConceptRefused):
            m.pick_carrier(cid, "cold")
    for cid in ("pipe_cooling_loss", "network_cooling_loss", "cold_slack_power"):
        with pytest.raises(ConceptRefused):
            m.pick_carrier(cid, "heat")
    alt = m.alternatives("pipe_cooling_loss", "cold")[0]
    assert alt["combine"] == "sum" and alt["sign"] == -1
    assert {t["quantity"] for t in alt["terms"]} == {"heat_loss_supply", "heat_loss_return"}
    heat = m.alternatives("pipe_heat_loss", "heat")[0]
    assert heat["sign"] == 1
    sys_cold = m.alternatives("network_cooling_loss", "cold")[0]["terms"][0]
    assert sys_cold["quantity"] == "cooling_loss_total"
    assert "-(loss_ambient_supply + loss_ambient_return)" in sys_cold["phrase"]


def test_adapter_terms_name_their_dictionary():
    m = Mapping()
    adapters = {t.get("adapter") for c in m.concepts.values() for e in c["carriers"].values()
                for a in e["alternatives"] for t in a["terms"]} - {None}
    assert adapters == {"barry-liu2016", "s9-repro"} and adapters <= set(ADAPTER_DICTIONARIES)


def test_listing_covers_every_concept_carrier():
    m = Mapping()
    rows = m.listing()
    assert {(r["concept"], r["carrier"]) for r in rows} == {(c, k) for c, v in m.concepts.items() for k in v["carriers"]}


def test_mapping_files_are_copied_consistently(tmp_path):
    c, u = tmp_path / "c.json", tmp_path / "u.json"
    shutil.copy(CONCEPTS_FILE, c)
    shutil.copy(UNITS_FILE, u)
    assert Mapping(c, u).record()["sha256"] == Mapping().record()["sha256"]
