"""WP3: inputs.  The gold Barry case reproduces the Barry adapter's networks exactly; the chained case keeps every S8
hole (figure holes close only through a human-confirmed figure sheet); the ledger rules, the fills validator's
refusals, the retrieval bundle (order, determinism, guards), sources.yaml, MATPOWER and iescore conversions and the
seeded metamorphic cases.  Pure and fast: no network, no Codex; the IES134 test skips without legacy/.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from paperflow.repro.inputs import case as C
from paperflow.repro.inputs import figure_sheet as FS
from paperflow.repro.inputs import ledger as LG
from paperflow.repro.inputs import records as RC
from paperflow.repro.inputs import search as SR
from paperflow.repro.inputs import validate_fills as VF

FX = Path(__file__).resolve().parent / "fixtures" / "inputs"
REPO = Path(__file__).resolve().parents[3]
R3_FIXTURE = FX / "liu2016" / "pilotH_r3.paper_params.json"         # CC BY 4.0 (removable for a public release)
BARRY_FILE = REPO / "cases" / "benchmarks" / "barry_liu2016" / "barry_liu2016_paper.json"
R3_REAL = Path.home() / ".cache/ai4r/paperflow/runs/liu2016_barry_pilotH_r3_20261029T171520Z_f04d/result/paper_params.json"
R3_REAL_SHA256 = "77e2987835b0dc8a246d73071d57b08e2904b1a4ac4d48152513e3d1441848c2"
# K vector of the S6 run setting frozen_K_barry (D-DEMO probe_barry_reference.json Q2; float64 little endian)
BARRY_K_SHA256 = "8be798eb4d395aa55db6ff57544405c55e525e474ecd74c67702207d4839b64d"
DEV = "claude-dev"
needs_barry = pytest.mark.skipif(not BARRY_FILE.is_file(), reason="cases/benchmarks/barry_liu2016 removed "
                                 "(public release layout)")
needs_r3 = pytest.mark.skipif(not R3_FIXTURE.is_file(), reason="the CC BY Liu S8 fixture removed (public release)")
FROZEN_K_FILE = C.FROZEN_DIR / "liu2016_barry_K.json"                 # CC BY 4.0 (removable for a public release)
needs_frozen_K = pytest.mark.skipif(not FROZEN_K_FILE.is_file(), reason="paperflow/repro/inputs/frozen removed "
                                    "(public release layout)")
needs_case9 = pytest.mark.skipif(not (REPO / "iescore/iescore/examples/case9_electric.json").is_file(),
                                 reason="MATPOWER case9 data removed (public release layout)")


def _public_tree() -> bool:
    import yaml
    try:
        m = yaml.safe_load((REPO / "RELEASE_LICENSING.yaml").read_text(encoding="utf-8")) or {}
    except OSError:
        return True
    return m.get("release_tree") == "public" or os.environ.get("AI4R_PUBLIC_RELEASE") == "1"


@pytest.fixture(scope="module")
def gold():
    return C.gold("liu2016_barry")


@pytest.fixture(scope="module")
def adapter():
    from iesresults.adapters import barry_liu2016 as B
    return B, B.load_case()


# ===================================================================================================== gold
@needs_barry
def test_gold_ledger_statuses_and_figure_curated(gold):
    from paperflow.read import references as R
    ref = R.barry_liu2016()
    led = gold["ledger"]
    assert LG.check(led) == []
    idx = LG.by_key(led)
    assert set(ref["items"]) <= set(idx)                          # all 279 curated items have an entry
    assert len(ref["items"]) == 279
    fig = sorted(k for k, it in ref["items"].items() if it["availability"] == "figure")
    assert len(fig) == 32 and sorted(gold["info"]["figure_curated"]) == fig
    bsha = hashlib.sha256(Path(R.BARRY).read_bytes()).hexdigest()
    for k in fig:
        e = idx[k]
        assert e["status"] == "figure_curated" and e["provenance"] == {"benchmark_sha256": bsha, "key": k}
    for k, it in ref["items"].items():
        if it["availability"] in ("table", "text", "equation"):
            assert idx[k]["status"] == "original_extracted" and idx[k]["value"] == it["value"]
    ta = idx["heat.ambient_temperature"]
    assert ta["status"] == "calibrated" and ta["calibration_target"] == "BARRY-C-SLACK" and ta["range"] == [9.0, 11.0]
    assert idx["heat.friction_model"]["status"] == "missing" and idx["heat.friction_model"]["value"] is None
    ks = [e for e in led["entries"] if e["key"].endswith(".resistance_coefficient")]
    assert len(ks) == 32 and all(e["status"] == "assumption" and e["class"] == "global_physical" and
                                 e["range"][0] <= e["value"] <= e["range"][1] for e in ks)
    # no reported result ever enters the ledger
    assert not any(e["key"].startswith("result[") for e in led["entries"])
    ap = LG.approve(led, DEV, "2026-10-29")
    assert LG.verify_approval(ap) is None and LG.check(ap) == []
    tampered = copy.deepcopy(ap)
    tampered["entries"][0]["value"] = 0.0
    assert LG.verify_approval(tampered) == "entries changed after approval"


@needs_barry
def test_gold_reproduces_the_barry_adapter_networks(gold, adapter):
    B, doc = adapter
    from iescore.electric import make_sbus, make_ybus
    from paperflow.repro.problems import netdoc as N
    cases = gold["cases"]
    assert sorted(cases) == ["ipsa_electric_only", "islanded_coupled_power_flow", "sincal_heat_only"]
    # electric: Ybus, Sbus, loads and every power-flow column bitwise (limit columns are 'no limit' either way)
    for st, fixed in (("ipsa_electric_only", {"vii": 0.5, "viii": 0.3}),
                      ("islanded_coupled_power_flow", {"vii": 0.0, "viii": 0.3})):
        en, ea = N.electric_net(cases[st]["carriers"]["electric"]), B.electric_net(doc, fixed)
        assert np.array_equal(make_ybus(en)[0].toarray(), make_ybus(ea)[0].toarray())
        assert np.array_equal(en.bus[:, :11], ea.bus[:, :11]) and np.array_equal(en.branch, ea.branch)
        assert np.array_equal(en.gen[:, [0, 1, 2, 5, 6, 7]], ea.gen[:, [0, 1, 2, 5, 6, 7]])
        assert np.array_equal(make_sbus(en, en.gen, en.bus), make_sbus(ea, ea.gen, ea.bus))
    assert cases["islanded_coupled_power_flow"]["carriers"]["electric"]["x-pg_set_by_coupling"] == ["source2"]
    # heat: the frozen-K network of the SINCAL state and the coupled state's base network, field by field
    res, _ = B.solve_state(doc, "sincal_heat_only", friction="colebrook")
    K_host = np.asarray(res.heat_net.K_at(res.heat.m), float)
    fk = gold["info"]["frozen_K"]
    assert fk["sha256"] == BARRY_K_SHA256 and fk["source"] == "pinned"     # the registered bytes, on every host
    assert fk["host_sha256"] == C.K_sha256(K_host)                       # this host: our K == the adapter's K
    assert fk["host_max_rel_dev"] <= 1e-12                                # hosts differ by an ulp at most
    K = np.asarray([e["value"] for e in gold["ledger"]["entries"] if e["key"].endswith(".resistance_coefficient")])
    assert C.K_sha256(K) == BARRY_K_SHA256
    for st, inj in (("sincal_heat_only", {31: 1.0553, 32: 0.3797}), ("islanded_coupled_power_flow", {})):
        hn = N.thermal_net(cases[st]["carriers"]["heat"], "heat")
        ha = B.heat_net(doc, inj, "colebrook").with_fixed_K(K)
        for f in ("fn", "tn", "L_m", "D_mm", "U", "phi", "K_fixed"):
            assert np.array_equal(getattr(hn, f), getattr(ha, f)), f
        for f in ("slack", "Ts_set", "To", "Ta", "cp", "mode", "mass_factor", "load_return", "sink_slack_Tr",
                  "friction", "slack_mode", "node_labels", "pipe_labels"):
            assert getattr(hn, f) == getattr(ha, f), f
    # coupling parameters
    u = {x["id"]: x for x in cases["islanded_coupled_power_flow"]["carriers"]["coupling"]}
    units = B._units(doc)
    assert u["source1"]["params"]["heat_to_power_ratio"] == units["electric_slack"]["heat_to_power_ratio_cm_dimless"]
    assert u["source2"]["params"]["z_ratio"] == units["heat_slack"]["Z_ratio_dimless"]
    assert u["source2"]["params"]["p_condensing_MW"] == units["heat_slack"]["P_con_MW"]
    assert u["source3"]["params"]["heat_to_power_ratio"] == units["fixed"]["heat_to_power_ratio_cm_dimless"]
    assert u["source3"]["params"]["p_electric_MW"] == units["fixed"]["P_fixed_MW"]
    roles = {"source1": ("electric_slack", "9", "31"), "source2": ("heat_slack", "7", "1"),
             "source3": ("non_slack", "8", "32")}
    assert {k: (v["role"], v["bus"], v["heat_node"]) for k, v in u.items()} == roles


@needs_barry
def test_gold_cases_are_clean_traced_and_deterministic(gold, tmp_path):
    led = gold["ledger"]
    again = C.gold("liu2016_barry")
    for st, doc in gold["cases"].items():
        assert C.check_case(doc, led) == [] and C.find_forbidden(doc) == []
        assert C.case_sha256(doc) == C.case_sha256(again["cases"][st])
        sha = C.write_case(doc, tmp_path / f"{st}.json")
        assert sha == hashlib.sha256((tmp_path / f"{st}.json").read_bytes()).hexdigest()
        ids = {p["ledger_id"] for p in doc["params"]}
        assert ids <= {e["ledger_id"] for e in led["entries"]}
    assert LG.sha256(led) == LG.sha256(again["ledger"])
    # the boundary inputs of the validation states are the printed Fig. 12(a) values, as inputs (never evidence)
    idx = LG.by_key(led)
    assert idx["operating_point[sincal_heat_only].source1_heat_output"]["value"] == 1.0553
    assert idx["operating_point[ipsa_electric_only].source2_p_electric"]["status"] == "original_extracted"


# ===================================================================================================== chained
def _s8_holes(build):
    return build["info"]["s8_holes"]


@needs_r3
def test_chained_pilotH_r3_keeps_26_holes_and_12_figure_holes():
    b = C.chained(R3_FIXTURE)
    led = b["ledger"]
    assert LG.check(led) == []
    assert len(_s8_holes(b)) == 26
    figure = [e["key"] for e in led["entries"] if LG.is_figure_hole(e)]
    # the design counted 16 'figure' where-kinds over all 30 S8 missing params; 4 of them are reported results
    assert len(figure) == 12 and sorted(figure) == sorted(b["info"]["figure_holes"])
    assert all(LG.by_key(led)[k]["status"] == "missing" for k in figure)
    assert not b["cases"] and set(b["incomplete"]) == {"sincal_heat_only", "ipsa_electric_only",
                                                       "islanded_coupled_power_flow"}
    assert "coupling[source3].heat_node" in b["incomplete"]["sincal_heat_only"]
    assert "electric.bus_inventory" in b["incomplete"]["ipsa_electric_only"]
    assert all("s8_path" in e["provenance"] for e in led["entries"] if e["status"].startswith("original"))
    assert not any(e["key"].startswith("result[") for e in led["entries"])


@needs_r3
def test_chained_real_pilotH_r3_matches_the_fixture():
    if not R3_REAL.is_file():
        pytest.skip("the pilotH r3 run directory is not on this machine")
    assert hashlib.sha256(R3_REAL.read_bytes()).hexdigest() == R3_REAL_SHA256
    real, fx = C.chained(R3_REAL), C.chained(R3_FIXTURE)
    assert _s8_holes(real) == _s8_holes(fx) and len(_s8_holes(real)) == 26
    strip = lambda led: [(e["key"], e["value"], e["status"]) for e in led["entries"]]   # noqa: E731
    assert strip(real["ledger"]) == strip(fx["ledger"])


@needs_r3
def test_s8_candidate_never_counts_as_original():
    d = json.loads(R3_FIXTURE.read_text(encoding="utf-8"))
    d["networks"]["heat"]["global_parameters"]["supply_temperature"]["status"] = "candidate"
    recs, info = RC.chained_records(d)
    rec = next(r for r in recs if r["key"] == "heat.supply_temperature")
    assert rec["status"] == "missing" and rec["value"] is None and info["candidates"] == ["heat.supply_temperature"]


def _figure_sheet(confirmer=DEV):
    """A sheet closing the 12 figure holes of pilotH r3 with the curators' readings (test fixture, dev reviewer)."""
    from paperflow.read import references as R
    ref, doc = R.barry_liu2016(), json.loads(Path(R.BARRY).read_text(encoding="utf-8"))
    bus = {b: R._bus(b) for b in doc["network"]["electric"]["buses"]}
    loads = [{"key": k, "value": it["value"], "unit": it["unit"]} for k, it in ref["items"].items()
             if k.startswith("heat.node[")]
    lines = []
    for ln in doc["network"]["electric"]["lines"]:
        a, b = sorted([bus[ln["from_bus"]], bus[ln["to_bus"]]], key=int)
        lines += [{"key": f"electric.line[{a}-{b}].length", "value": ln["length_m"], "unit": "m"},
                  {"key": f"electric.line[{a}-{b}].from_bus", "value": bus[ln["from_bus"]], "unit": None},
                  {"key": f"electric.line[{a}-{b}].to_bus", "value": bus[ln["to_bus"]], "unit": None}]
    t = doc["network"]["electric"]["transformers"][0]
    grid = lines + [{"key": "electric.bus_inventory", "value": [bus[b] for b in doc["network"]["electric"]["buses"]],
                     "unit": None},
                    {"key": "electric.transformer[source1transformer].from_bus", "value": bus[t["from_bus"]],
                     "unit": None},
                    {"key": "electric.transformer[source1transformer].to_bus", "value": bus[t["to_bus"]], "unit": None}]
    ports = [{"key": f"coupling[{s}].bus", "value": ref["items"][f"coupling[{s}].bus"]["value"], "unit": None}
             for s in ("source1", "source2", "source3")]
    heat_ports = [{"key": f"coupling[{s}].heat_node", "value": ref["items"][f"coupling[{s}].heat_node"]["value"],
                   "unit": None} for s in ("source2", "source3")]
    return {"schema": FS.SCHEMA_ID, "paper_id": "liu2016_barry", "confirmer": confirmer, "date": "2026-10-29",
            "method": "printed_label",
            "figures": [{"figure": "Fig. 10", "page": 10, "items": loads + heat_ports},
                        {"figure": "Fig. 11", "page": 10, "items": grid + ports}],
            "covers": {"heat.nodal_heat_loads": ["heat.node[*].heat_load"],
                       "heat.source_node_assignment": ["coupling[*].heat_node"],
                       "electric.line_lengths": ["electric.line[*].length"],
                       "electric.line_topology": ["electric.line[*].from_bus", "electric.line[*].to_bus"]}}


@needs_barry
@needs_r3
def test_figure_sheet_closes_figure_holes_only_when_confirmed_by_a_person():
    sheet = _figure_sheet()
    assert [c.split(":")[0] for c in FS.check(sheet)] == ["DEV_CONFIRMER"]          # dev reviewer: fixtures only
    with pytest.raises(FS.SheetError) as e:
        C.chained(R3_FIXTURE, figure_sheet=sheet)
    assert e.value.code == "DEV_CONFIRMER"
    assert FS.check(_figure_sheet("codex"))[0].startswith("AGENT_CONFIRMER")
    bad = copy.deepcopy(sheet)
    bad["method"] = "digitised"
    assert FS.check(bad, allow_dev=True)[0].startswith("SCHEMA")
    b = C.chained(R3_FIXTURE, figure_sheet=sheet, allow_dev=True)
    led = b["ledger"]
    assert LG.check(led) == [] and b["info"]["figure_holes_open"] == []
    idx = LG.by_key(led)
    assert idx["heat.node[3].heat_load"]["status"] == "figure_confirmed"
    assert idx["heat.node[3].heat_load"]["provenance"]["confirmer"] == DEV
    for coarse in ("heat.nodal_heat_loads", "electric.line_lengths", "electric.line_topology"):
        assert coarse not in idx
    # S8 put Source 1 at heat node 1 (data trap barry-slack-labels): the heat state is refused, not mis-built
    assert any(m.startswith("INJECTION_AT_SLACK") for m in b["incomplete"]["sincal_heat_only"])
    over = copy.deepcopy(sheet)
    over["figures"][0]["items"].append({"key": "heat.supply_temperature", "value": 71.0, "unit": "°C"})
    with pytest.raises(FS.SheetError) as e:
        C.chained(R3_FIXTURE, figure_sheet=over, allow_dev=True)
    assert e.value.code == "SHEET_OVERRIDES"


# ===================================================================================================== ledger rules
def _toy_ledger():
    recs = [{"key": "heat.pipe[1].length", "value": 120.0, "unit": "m", "status": "original_extracted",
             "provenance": {"s8_path": "networks.heat.tables.pipes.rows[0].fields.length"}},
            {"key": "heat.ambient_temperature", "value": None, "unit": "°C", "status": "missing",
             "provenance": {"where_to_find": "thesis: Ref. [2]"}},
            {"key": "heat.pipe[2].diameter", "value": None, "unit": "mm", "status": "missing",
             "provenance": {"where_to_find": "figure: Fig. 3"}},
            {"key": "solver.max_iterations", "value": None, "unit": None, "status": "missing",
             "provenance": {"rationale": "not stated in the paper"}},
            {"key": "heat.density", "value": None, "unit": "kg/m3", "status": "missing",
             "provenance": {"where_to_find": "reference: Ref. [1]"}},
            {"key": "electric.line[1-2].length", "value": None, "unit": "m", "status": "missing",
             "provenance": {"where_to_find": "author: data on request"}}]
    return LG.build("toy2026", "chained", recs)


def test_ledger_status_and_class_rules():
    led = _toy_ledger()
    assert LG.classify("heat.ambient_temperature") == "global_physical"
    assert LG.classify("solver.max_iterations") == "algorithmic"
    assert LG.classify("electric.line[1-2].length") == "case_data"
    bad = [
        ({"key": "electric.line[1-2].length", "value": 0.2, "unit": "km", "status": "assumption",
          "provenance": {"rationale": "a guess at the length"}, "range": [0.1, 0.3]}, "CASE_DATA_ASSUMED"),
        ({"key": "solver.max_iterations", "value": 30, "unit": None, "status": "assumption",
          "provenance": {"rationale": "a typical iteration cap"}}, "SCHEMA"),
        ({"key": "heat.density", "value": 970.0, "unit": "kg/m3", "status": "missing",
          "provenance": {"rationale": "unknown"}}, "SCHEMA"),
        ({"key": "result[x].heat.pipe[1].mass_flow", "value": 1.0, "unit": "kg/s", "status": "original_extracted",
          "provenance": {"s8_path": "reported_results[0].value"}}, "SCHEMA"),
        ({"key": "heat.density", "value": 1100.0, "unit": "kg/m3", "status": "assumption",
          "provenance": {"rationale": "water at some temperature"}, "range": [950.0, 1000.0]}, "RANGE"),
    ]
    for rec, code in bad:
        with pytest.raises(LG.LedgerError) as e:
            LG.build("toy2026", "gold", [rec])
        assert code in e.value.codes, (rec["key"], e.value)
    with pytest.raises(LG.LedgerError) as e:
        LG.build("toy2026", "gold", [led["entries"][0], dict(led["entries"][0])])
    assert e.value.code == "DUPLICATE_KEY"
    needs = LG.needs(led)
    assert [n["key"] for n in needs if n["figure_only"]] == ["heat.pipe[2].diameter"]


# ===================================================================================================== bundle + fills
def _toy_sources(tmp_path, extra=None):
    """A sources.yaml in a temporary repo root: one registered open source (items JSON) and S6-style constants."""
    root = tmp_path / "repo"
    (root / "data").mkdir(parents=True)
    items = {"items": {"heat.pipe[1].roughness": {"value": 0.5, "unit": "mm"},
                       "solver.max_iterations": {"value": 40, "unit": None}}}
    (root / "data" / "open_items.json").write_text(json.dumps(items), encoding="utf-8")
    pol = {"cases": [{"case_id": "toy/paper", "file": "data/toy.json",
                      "inferred_constants": [{"name": "Ta_C", "value": 8.0, "evidence": "[S] soil temperature"}]}]}
    import yaml
    (root / "data" / "policy.yaml").write_text(yaml.safe_dump(pol), encoding="utf-8")
    sha = lambda p: hashlib.sha256((root / p).read_bytes()).hexdigest()   # noqa: E731
    srcs = [{"source_id": "open:toy_items", "kind": "open_repo", "status": "registered", "papers": ["toy2026"],
             "path": "data/open_items.json", "sha256": sha("data/open_items.json"), "licence": "CC0-1.0"},
            {"source_id": "s6:toy_constants", "kind": "inferred_constants", "status": "registered",
             "papers": ["toy2026"], "path": "data/policy.yaml", "sha256": sha("data/policy.yaml"),
             "licence": "Apache-2.0", "case_map": {"toy2026": ["toy/paper"]},
             "keys": {"Ta_C": {"key": "heat.ambient_temperature", "unit": "°C"}}}] + list(extra or [])
    doc = {"schema": "ai4r-s9-sources/1", "excluded_paths": ["cases/benchmarks/zhu2021_pcmp"], "sources": srcs}
    p = tmp_path / "sources.yaml"
    p.write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")
    return p, root


def _bundle(tmp_path, needs=None):
    sp, root = _toy_sources(tmp_path)
    led = _toy_ledger()
    needs = needs if needs is not None else LG.needs(led)
    idx = SR.build_bundle("toy2026", needs, tmp_path / "inputs", pack=SR.Pack(FX / "pack"),
                          sources=SR.load_sources(sp), repo=root)
    return led, idx, sp, root


def test_bundle_search_order_guards_and_determinism(tmp_path):
    led, idx, sp, root = _bundle(tmp_path / "a")
    tiers = {s["source_id"]: (s["tier"], s["weak"]) for s in idx["sources"]}
    assert tiers["pack:toy2026"] == (1, False)                  # the paper's own appendix
    assert tiers["pack:cited2020"] == (2, False)                # cited by DOI in the reference list
    assert tiers["pack:other2019"] == (3, True)                 # other pack paper, weak
    assert "pack:agent2025" not in tiers                        # AI-method papers are not IES sources
    assert tiers["s6:toy_constants"] == (5, False)
    order = [s["tier"] for s in idx["sources"]]
    assert order == sorted(order)
    need = {n["key"]: n for n in idx["needs"]}
    assert [h["tier"] for h in need["heat.ambient_temperature"]["hits"]][0] == 1
    assert {h["source_id"] for h in need["heat.density"]["hits"]} >= {"pack:cited2020", "pack:other2019"}
    assert "heat.pipe[2].diameter" not in need                 # figure-only holes wait for a figure sheet
    assert idx["direct_fills"] == [{"key": "solver.max_iterations", "value": 40, "unit": None,
                                    "snapshot_id": "open:toy_items", "path": "data/open_items.json",
                                    "sha256": hashlib.sha256((root / "data/open_items.json").read_bytes()).hexdigest(),
                                    "locator": "items.solver.max_iterations"}]
    assert [r["key"] for r in idx["recall_misses"]] == ["heat.ambient_temperature"]
    assert any(r.get("key") == "electric.line[1-2].length" for r in idx["source_requests"])
    f1 = (tmp_path / "a" / "inputs" / "bundle" / "index.json").read_bytes()
    _bundle(tmp_path / "b")
    assert f1 == (tmp_path / "b" / "inputs" / "bundle" / "index.json").read_bytes()
    files = sorted(p.name for p in (tmp_path / "a" / "inputs" / "bundle").iterdir())
    for n in files:
        assert (tmp_path / "a/inputs/bundle" / n).read_bytes() == (tmp_path / "b/inputs/bundle" / n).read_bytes()
    first = (tmp_path / "a/inputs/bundle" / files[0]).read_text(encoding="utf-8")
    assert first.startswith("source_id: pack:toy2026") and "<!-- page 3 -->" in first
    # the open-source fill enters the ledger with open_repo provenance
    led2 = LG.apply_open_repo(led, idx["direct_fills"])
    e = LG.by_key(led2)["solver.max_iterations"]
    assert e["status"] == "filled_source" and e["provenance"]["snapshot_id"] == "open:toy_items"


def test_bundle_refuses_result_tables_sealed_paths_and_changed_sources(tmp_path):
    sp, root = _toy_sources(tmp_path)
    (root / "data" / "open_items.json").write_text(json.dumps({"items": {}, "res_bus": [[1, 1.0, 0.0]]}),
                                                   encoding="utf-8")
    import yaml
    d = yaml.safe_load(sp.read_text(encoding="utf-8"))
    d["sources"][0]["sha256"] = hashlib.sha256((root / "data/open_items.json").read_bytes()).hexdigest()
    sp.write_text(yaml.safe_dump(d, allow_unicode=True), encoding="utf-8")
    with pytest.raises(SR.BundleError) as e:
        SR.build_bundle("toy2026", LG.needs(_toy_ledger()), tmp_path / "x", pack=SR.Pack(FX / "pack"),
                        sources=SR.load_sources(sp), repo=root)
    assert e.value.code == "RESULT_TABLE"
    d["sources"][0]["sha256"] = "0" * 64
    sp.write_text(yaml.safe_dump(d, allow_unicode=True), encoding="utf-8")
    with pytest.raises(SR.BundleError) as e:
        SR.build_bundle("toy2026", LG.needs(_toy_ledger()), tmp_path / "y", pack=SR.Pack(FX / "pack"),
                        sources=SR.load_sources(sp), repo=root)
    assert e.value.code == "SOURCE_SHA"
    d["sources"].append({"source_id": "sealed", "kind": "open_repo", "status": "registered", "papers": ["toy2026"],
                         "path": "cases/benchmarks/zhu2021_pcmp/anything.json", "sha256": "0" * 64,
                         "licence": "none"})
    sp.write_text(yaml.safe_dump(d, allow_unicode=True), encoding="utf-8")
    with pytest.raises(SR.BundleError) as e:                     # refused from the path string; never opened
        SR.load_sources(sp)
    assert e.value.code == "EXCLUDED_SOURCE"
    with pytest.raises(SR.BundleError):
        SR.assert_stageable({"heat": {"expected": {"m": [1.0]}}}, "x")


def _good_and_bad_fills(idx):
    nid = {n["key"]: n["need_id"] for n in idx["needs"]}
    good = [{"need_id": nid["heat.density"], "decision": "filled_source", "value": 975, "unit": "kg/m3",
             "source": {"source_id": "pack:cited2020", "page": 2, "locator": "Sec. 2",
                        "quote": "the density of water is 975 kg/m3"}, "rationale": "printed", "range": None},
            {"need_id": nid["heat.ambient_temperature"], "decision": "assumption", "value": 8.0, "unit": "°C",
             "source": None, "rationale": "soil temperature of the appendix, registered as an assumption",
             "range": [6.0, 10.0]},
            {"need_id": nid["solver.max_iterations"], "decision": "missing", "value": None, "unit": None,
             "source": None, "rationale": "", "range": None},
            {"need_id": nid["electric.line[1-2].length"], "decision": "missing", "value": None, "unit": None,
             "source": None, "rationale": "", "range": None}]
    d = good[0]
    bad = {
        "QUOTE_NOT_FOUND": dict(d, source=dict(d["source"], quote="the density of water is 1000 kg/m3")),
        "QUOTE_PAGE": dict(d, source=dict(d["source"], page=3)),
        "NUMBER_NOT_IN_QUOTE": dict(d, value=977.8),
        "UNKNOWN_SOURCE": dict(d, source=dict(d["source"], source_id="pack:nowhere")),
        "CASE_DATA_ASSUMPTION": {"need_id": nid["electric.line[1-2].length"], "decision": "assumption",
                                 "value": 250.0, "unit": "m", "source": None,
                                 "rationale": "a typical length for such cables", "range": [200.0, 300.0]},
        "ASSUMPTION_NO_RANGE": dict(good[1], range=None),
    }
    return good, bad


def test_validate_fills_six_distinct_refusals(tmp_path):
    led, idx, sp, root = _bundle(tmp_path)
    sources = VF.bundle_sources(tmp_path / "inputs" / "bundle")
    good, bad = _good_and_bad_fills(idx)
    rep = VF.check_fills(good, idx["needs"], sources)
    assert rep["ok"], rep["errors"]
    assert rep["accepted"] == sorted([good[0]["need_id"], good[1]["need_id"]])
    assert rep["normaliser"] == "paperflow.read.validate"
    codes = {}
    for want, fill in bad.items():
        fills = [fill if f["need_id"] == fill["need_id"] else f for f in good]
        if fill["need_id"] not in {f["need_id"] for f in good}:
            fills.append(fill)
        r = VF.check_fills(fills, idx["needs"], sources)
        got = {e["code"] for e in r["errors"]} - {"SCHEMA"}
        assert want in got, (want, r["errors"])
        assert fill["need_id"] not in r["accepted"]
        codes[want] = got
    assert len({frozenset(v) for v in codes.values()}) == 6       # six distinct refusals
    # a derived value passes only as arithmetic on printed numbers
    ta = {"need_id": good[1]["need_id"], "decision": "filled_source", "value": 281.15, "unit": "K",
          "source": {"source_id": "pack:toy2026", "page": 3, "locator": "Appendix A",
                     "quote": "the ambient temperature of the soil is taken as 8 degC"},
          "rationale": "derived: 8 + 273.15", "range": None}
    assert VF.check_fills([good[0], ta] + good[2:], idx["needs"], sources)["ok"]
    ta_bad = dict(ta, rationale="derived: 8 + 274")
    assert "EXPRESSION_INVALID" in {e["code"] for e in VF.check_fills([good[0], ta_bad] + good[2:], idx["needs"],
                                                                       sources)["errors"]}
    ta_unit = dict(ta, unit="kg/m3")
    assert "UNIT_INVALID" in {e["code"] for e in VF.check_fills([good[0], ta_unit] + good[2:], idx["needs"],
                                                                 sources)["errors"]}
    ta_fig = dict(ta, source=dict(ta["source"], locator="Fig. 3"))
    assert "FIGURE_VALUE" in {e["code"] for e in VF.check_fills([good[0], ta_fig] + good[2:], idx["needs"],
                                                                 sources)["errors"]}
    # trusted side: the same fills against the pristine pack (origin sha256 checked)
    origin = VF.trusted_origin_checker(FX / "pack", sp, root)
    assert VF.check_fills(good, idx["needs"], sources, trusted_origin=origin)["ok"]
    # accepted fills enter the ledger; a case-data assumption never does
    led2 = LG.apply_fills(led, good, rep["accepted"])
    assert LG.by_key(led2)["heat.density"]["status"] == "filled_source"
    assert LG.by_key(led2)["heat.ambient_temperature"]["status"] == "assumption"
    with pytest.raises(LG.LedgerError) as e:
        LG.apply_fills(led, [bad["CASE_DATA_ASSUMPTION"]])
    assert "CASE_DATA_ASSUMED" in e.value.codes


def test_validate_fills_runs_staged_in_a_sandbox_layout(tmp_path):
    """tools/validate_fills.py next to a staged kit/ (ai4r_schema, pf_read_validate): python -I, no repo import."""
    led, idx, sp, root = _bundle(tmp_path)
    from paperflow.repro import kit
    work = tmp_path / "work"
    kit.stage_kit(work / "kit")
    (work / "tools").mkdir()
    shutil.copyfile(Path(VF.__file__), work / "tools" / "validate_fills.py")
    (work / "out").mkdir()
    good, bad = _good_and_bad_fills(idx)
    (work / "out" / "fills.json").write_text(json.dumps(good), encoding="utf-8")
    shutil.copytree(tmp_path / "inputs", work / "inputs")
    cmd = [sys.executable, "-I", "-B", "tools/validate_fills.py", "out/fills.json", "--needs", "inputs/needs.json",
           "--bundle", "inputs/bundle", "--json", "out/report.json"]
    r = subprocess.run(cmd, cwd=work, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    rep = json.loads((work / "out" / "report.json").read_text(encoding="utf-8"))
    assert rep["normaliser"] == "pf_read_validate" and rep["ok"]
    (work / "out" / "fills.json").write_text(json.dumps([bad["QUOTE_NOT_FOUND"]] + good[1:]), encoding="utf-8")
    r = subprocess.run(cmd, cwd=work, capture_output=True, text=True, timeout=60)
    assert r.returncode == 1 and "QUOTE_NOT_FOUND" in r.stdout


# ===================================================================================================== sources.yaml
def test_sources_yaml_registers_matpower_with_licence_and_never_the_sealed_benchmark():
    d = SR.load_sources()
    assert d["excluded_paths"] == ["cases/benchmarks/zhu2021_pcmp"]
    by = {s["source_id"]: s for s in d["sources"]}
    for sid in ("matpower81:case24_ieee_rts", "matpower81:case300"):
        s = by[sid]
        assert s["status"] == "pending_user_ok" and s["licence"] and len(s["sha256"]) == 64
        assert "not covered by the BSD license" in s["licence_note"] or "outside the BSD licence" in s["licence_note"]
        assert s["path"].startswith("paperflow/repro/vendor/matpower81/")
    for s in d["sources"]:
        assert "zhu2021_pcmp" not in str(s.get("path") or "")
        if s["status"] != "registered":
            continue
        targets = [REPO / s["path"]] if s.get("sha256") else [REPO / s["path"] / n for n in s.get("files") or {}]
        if not all(t.is_file() for t in targets):
            assert _public_tree(), f"{s['source_id']}: a registered file is missing from the private tree"
            continue                                          # removed for a public release
        if s.get("sha256"):
            assert SR.verify_registered(s) == s["sha256"]
        for name, sha in (s.get("files") or {}).items():
            assert hashlib.sha256((REPO / s["path"] / name).read_bytes()).hexdigest() == sha


# ===================================================================================================== MATPOWER / iescore
def _case9_m(tmp_path) -> Path:
    """A MATPOWER v2 .m file written from iescore's case9 JSON example (no MATPOWER file is copied)."""
    d = json.loads((REPO / "iescore/iescore/examples/case9_electric.json").read_text(encoding="utf-8"))["electric"]

    def mat(name, rows):
        fmt = lambda v: str(int(v)) if float(v).is_integer() else repr(float(v))   # noqa: E731
        return f"mpc.{name} = [\n" + "\n".join("\t" + "\t".join(fmt(v) for v in r) + ";" for r in rows) + "\n];\n"

    p = tmp_path / "case9t.m"
    p.write_text("function mpc = case9t\nmpc.version = '2';\nmpc.baseMVA = 100;\n" + mat("bus", d["bus"]) +
                 mat("gen", d["gen"]) + mat("branch", d["branch"]), encoding="utf-8")
    return p


@needs_case9
def test_from_matpower_m(tmp_path):
    from iescore.electric import make_ybus
    from iescore.jsoncase import load_json
    from paperflow.repro.problems import netdoc as N
    b = C.from_matpower_m(_case9_m(tmp_path), case_id="zheng2022_thirdorder:case9t", paper_id="zheng2022_thirdorder",
                          snapshot_id="test:case9t")
    doc, led = b["cases"]["zheng2022_thirdorder:case9t"], b["ledger"]
    assert C.check_case(doc, led) == [] and LG.counts(led) == {"filled_source": 4}
    assert all(e["provenance"]["sha256"] == b["info"]["file_sha256"] for e in led["entries"])
    en = N.electric_net(doc["carriers"]["electric"])
    ref = load_json(REPO / "iescore/iescore/examples/case9_electric.json").electric
    assert np.array_equal(make_ybus(en)[0].toarray(), make_ybus(ref)[0].toarray())
    assert C.electric_matrices_match(doc, led) == []
    t = copy.deepcopy(doc)
    t["carriers"]["electric"]["branch"][0][2] += 1e-6
    assert C.electric_matrices_match(t, led) != []


def test_from_iescore_ies134_round_trip():
    from iescore import ies134
    if not ies134.legacy_available():
        pytest.skip("legacy Demo files absent (public release layout)")
    import dataclasses
    from iescore.electric import make_ybus
    from iescore.profiles import get_profile
    from iescore.system import _gas_with_profile, _thermal_with_profile
    mc = ies134.build_case(abc=1)
    b = C.from_iescore(mc, case_id="ies134:abc1")
    doc = b["cases"]["ies134:abc1"]
    assert C.check_case(doc, b["ledger"]) == [] and set(doc["carriers"]) == {"electric", "heat", "cold", "gas",
                                                                              "coupling"}
    back, prof = C.to_iescore(doc), get_profile("corrected")
    assert np.array_equal(make_ybus(back.electric)[0].toarray(), make_ybus(mc.electric)[0].toarray())
    for key in ("heat", "cold"):
        a, r = getattr(back, key), _thermal_with_profile(getattr(mc, key), prof)
        for f in ("fn", "tn", "L_m", "D_mm", "U", "phi"):
            assert np.array_equal(getattr(a, f), getattr(r, f)), (key, f)
        assert np.array_equal(a.K(), r.K()) and a.load_return == r.load_return
    g, gr = back.gas, _gas_with_profile(mc.gas, prof)
    for f in ("load", "supply", "fn", "tn", "L_m", "D_mm"):
        assert np.array_equal(getattr(g, f), getattr(gr, f))
    assert (g.friction, g.re_convention, g.pressure_basis) == (gr.friction, gr.re_convention, gr.pressure_basis)
    for k in ("cchp", "p2g", "eb", "gb", "ts", "ec"):
        assert [dataclasses.asdict(x) for x in getattr(back.devices, k)] == \
            [dataclasses.asdict(x) for x in getattr(mc.devices, k)]


# ===================================================================================================== metamorphic
PLAN = [{"id": "M1", "kind": "load_scale", "params": {"delta": [0.01, 0.05]}, "binding": True},
        {"id": "M2", "kind": "relabel", "params": {}, "binding": True},
        {"id": "M3", "kind": "start_perturbation", "params": {}, "binding": True},
        {"id": "M4", "kind": "unit_invariance", "params": {"base_scales": [10.0, 100.0]}, "binding": True}]
SEEDS = {"M1": 1101, "M2": 2202, "M3": 3303, "M4": 4404}


@needs_barry
def test_derived_cases_are_seeded_deterministic_and_committed(gold):
    from iescore.electric import make_ybus
    from paperflow.repro.problems import netdoc as N
    sha = C.seeds_sha256(SEEDS)
    el = gold["cases"]["ipsa_electric_only"]
    outs = C.derive_all(el, PLAN, SEEDS, sha)
    again = C.derive_all(el, PLAN, SEEDS, sha)
    assert [m["case_sha256"] for _, m in outs] == [m["case_sha256"] for _, m in again]
    other = C.derive_all(el, PLAN, dict(SEEDS, M1=9), C.seeds_sha256(dict(SEEDS, M1=9)))
    assert other[0][1]["case_sha256"] != outs[0][1]["case_sha256"]
    with pytest.raises(C.CaseError) as e:
        C.derive_all(el, PLAN, dict(SEEDS, M1=9), sha)
    assert e.value.code == "SEED_SHA"
    for dc, meta in outs:
        assert C.check_case(dc) == [] and dc["kind"] == "derived" and dc["derived_from"] == el["case_id"]
    (m1, i1), (m2, i2), (m3, i3), (m4, i4) = outs
    f = i1["factor"]
    assert 0.01 <= abs(f - 1.0) <= 0.05
    e0 = N.electric_net(el["carriers"]["electric"])
    assert np.array_equal(N.electric_net(m1["carriers"]["electric"]).bus[:, 2], e0.bus[:, 2] * f)
    # M2: the same network under new ids and row order
    ids0, ids1 = el["carriers"]["electric"]["bus_ids"], m2["carriers"]["electric"]["bus_ids"]
    mp = i2["id_maps"]["electric.bus"]
    perm = [ids1.index(mp[b]) for b in ids0]
    Y0, Y2 = make_ybus(e0)[0].toarray(), make_ybus(N.electric_net(m2["carriers"]["electric"]))[0].toarray()
    assert np.array_equal(Y0, Y2[np.ix_(perm, perm)]) and ids1 != ids0
    assert {p["key"] for p in m2["params"]} != {p["key"] for p in el["params"]}
    # M3: a perturbed start over canonical names
    s0 = m3["starts"]["S0"]
    assert s0["rule"] == "perturbed" and all(k.startswith(("electric.Vm[", "electric.Va[")) for k in
                                             list(s0["multiplicative"]) + list(s0["additive"]))
    # M4: the per-unit system changes, the physics does not
    s = i4["base_scale"]
    Y4 = make_ybus(N.electric_net(m4["carriers"]["electric"]))[0].toarray()
    assert np.allclose(Y4 * s, Y0, rtol=1e-13, atol=0)
    # M1 and M2 on the coupled Barry state (heat + electric + coupling)
    cp = gold["cases"]["islanded_coupled_power_flow"]
    for dc, meta in C.derive_all(cp, PLAN[:3], SEEDS, sha):
        assert C.check_case(dc) == []
        if meta["kind"] == "relabel":
            nm = meta["id_maps"]["heat.node"]
            slack = cp["carriers"]["heat"]["slack"]
            assert dc["carriers"]["heat"]["slack"] == nm[slack]
            u = {x["id"]: x for x in dc["carriers"]["coupling"]}
            assert u["source2"]["heat_node"] == nm["1"]
            N.thermal_net(dc["carriers"]["heat"], "heat")       # still a valid network


@needs_barry
def test_case_with_a_result_table_is_refused(gold, tmp_path):
    doc = copy.deepcopy(gold["cases"]["sincal_heat_only"])
    doc["carriers"]["heat"]["res_pipe"] = [[1.0, 2.0]]
    errs = C.check_case(doc)
    assert any(e.startswith("FORBIDDEN_NAME") for e in errs) and any(e.startswith("SCHEMA") for e in errs)
    with pytest.raises(C.CaseError):
        C.write_case(doc, tmp_path / "bad.json")
    doc2 = copy.deepcopy(gold["cases"]["sincal_heat_only"])
    doc2["params"][0]["value"] = 999.0
    assert any(e.startswith("PARAM_LEDGER") for e in C.check_case(doc2, gold["ledger"]))


@needs_case9
def test_derived_cases_of_a_matpower_case(tmp_path):
    """M1, M2 and M4 on a MATPOWER-built case (runs without the Barry data)."""
    from iescore.electric import make_ybus
    from paperflow.repro.problems import netdoc as N
    b = C.from_matpower_m(_case9_m(tmp_path), case_id="zheng2022_thirdorder:case9t", paper_id="zheng2022_thirdorder")
    doc = b["cases"]["zheng2022_thirdorder:case9t"]
    plan = [PLAN[0], PLAN[1], PLAN[3]]
    seeds = {k: SEEDS[k] for k in ("M1", "M2", "M4")}
    outs = C.derive_all(doc, plan, seeds, C.seeds_sha256(seeds))
    assert [m["case_sha256"] for _, m in outs] == [m["case_sha256"] for _, m in
                                                   C.derive_all(doc, plan, seeds, C.seeds_sha256(seeds))]
    (m1, i1), (m2, i2), (m4, i4) = outs
    e0 = N.electric_net(doc["carriers"]["electric"])
    assert np.array_equal(N.electric_net(m1["carriers"]["electric"]).bus[:, 3], e0.bus[:, 3] * i1["factor"])
    mp = i2["id_maps"]["electric.bus"]
    ids0, ids1 = doc["carriers"]["electric"]["bus_ids"], m2["carriers"]["electric"]["bus_ids"]
    perm = [ids1.index(mp[x]) for x in ids0]
    e2 = N.electric_net(m2["carriers"]["electric"])
    assert np.array_equal(make_ybus(e0)[0].toarray(), make_ybus(e2)[0].toarray()[np.ix_(perm, perm)])
    assert [int(r[0]) for r in m2["carriers"]["electric"]["bus"]] == [int(x) for x in ids1]   # numbers follow ids
    Y4 = make_ybus(N.electric_net(m4["carriers"]["electric"]))[0].toarray()
    assert np.allclose(Y4 * i4["base_scale"], make_ybus(e0)[0].toarray(), rtol=1e-13, atol=0)


@needs_frozen_K
def test_registered_frozen_K_is_hash_checked(tmp_path, monkeypatch):
    pin = C.pinned_K("liu2016_barry")
    assert pin["sha256"] == BARRY_K_SHA256 and len(pin["K_Pa_s2_per_kg2"]) == 32
    d = json.loads(FROZEN_K_FILE.read_text(encoding="utf-8"))
    d["K_Pa_s2_per_kg2"][0] *= 1.0 + 1e-15
    (tmp_path / "liu2016_barry_K.json").write_text(json.dumps(d), encoding="utf-8")
    monkeypatch.setattr(C, "FROZEN_DIR", tmp_path)
    with pytest.raises(C.CaseError) as e:
        C.pinned_K("liu2016_barry")
    assert e.value.code == "FROZEN_K_SHA"


def test_frozen_inputs_ship_with_notice_and_release_item(tmp_path, monkeypatch):
    """REL-5: the registered K under inputs/frozen/ is computed from Liu et al. 2016's Table 4 (CC BY 4.0, as the
    golden's frozen_K.json): the directory carries a NOTICE.txt naming every data file, RELEASE_LICENSING.yaml lists
    it as a removable keep_notice item with that notice, and the root NOTICE names it.  Without the directory
    pinned_K returns None (the gold mode then freezes K on the host)."""
    import yaml
    monkeypatch.setattr(C, "FROZEN_DIR", tmp_path / "absent")
    assert C.pinned_K("liu2016_barry") is None
    monkeypatch.undo()
    data = sorted(C.FROZEN_DIR.glob("*.json")) if C.FROZEN_DIR.is_dir() else []
    if not data:
        assert _public_tree(), "inputs/frozen/ holds no registered vector in a private tree"
        return
    rel = C.FROZEN_DIR.relative_to(REPO).as_posix() + "/"
    notice = (C.FROZEN_DIR / "NOTICE.txt").read_text(encoding="utf-8")
    assert "CC BY 4.0" in notice and "doi:10.1016/j.apenergy.2015.01.102" in notice
    assert "not covered by the project's Apache-2.0 licence" in notice
    for p in data:
        assert p.name in notice, p.name
    items = {it["path"]: it for it in
             yaml.safe_load((REPO / "RELEASE_LICENSING.yaml").read_text(encoding="utf-8"))["items"]}
    assert rel in items, f"RELEASE_LICENSING.yaml has no item for {rel}"
    it = items[rel]
    assert it["decision"] == "keep_notice" and it["removable_for_public_release"] is True
    assert it["notice"] == rel + "NOTICE.txt" and it["when_removed"]
    assert rel.rstrip("/") in (REPO / "NOTICE").read_text(encoding="utf-8")


# ===================================================================================================== FIX-A: I4, A9
def test_ledger_registers_categorical_assumptions():
    """A8 / interface I4: an assumption's range may be its categorical alternatives (>= 2 distinct strings, the
    value one of them); numeric ranges stay [lo, hi]; a calibrated value keeps a numeric range."""
    assert LG.CATEGORICAL_RANGE is True
    rec = {"key": "heat.friction_model", "value": "colebrook", "unit": None, "status": "assumption",
           "provenance": {"rationale": "the paper names no friction law"}, "range": ["colebrook", "shifrinson"]}
    led = LG.build("toy2026", "gold", [rec])
    e = led["entries"][0]
    assert LG.check(led) == [] and e["range"] == ["colebrook", "shifrinson"] and e["class"] == "global_physical"
    assert LG.range_corners(e["range"]) == ["colebrook", "shifrinson"] and LG.range_corners([1, 2]) == [1.0, 2.0]
    assert LG.is_categorical_range(["a", "b"]) and not LG.is_categorical_range(["a"]) and \
        not LG.is_categorical_range(["a", "a"]) and not LG.is_categorical_range([1.0, 2.0])
    with pytest.raises(LG.LedgerError):
        LG.range_corners(["a"])
    bad = [(dict(rec, value="swamee_jain"), "RANGE"),
           (dict(rec, range=["colebrook"]), "SCHEMA"),
           (dict(rec, range=["colebrook", 2.0]), "SCHEMA"),
           (dict(rec, key="heat.ambient_temperature", value="warm", status="calibrated",
                 calibration_target="BARRY-C-SLACK", range=["warm", "cold"]), "SCHEMA")]
    for r, code in bad:
        with pytest.raises(LG.LedgerError) as ex:
            LG.build("toy2026", "gold", [r])
        assert code in ex.value.codes, (r, ex.value)
    probs = LG.entry_problems(dict(e, status="calibrated", calibration_target="X"))
    assert any(p.startswith("RANGE:") and "numeric" in p for p in probs)


def test_validate_fills_accepts_categorical_assumptions_and_the_K_unit(tmp_path):
    """A8: a categorical assumption fill is accepted (and enters the ledger), a value outside its alternatives is
    RANGE_INVALID.  A9: a filled_source K in 'Pa s2/kg2' passes the S9 unit check (units.v1 + units_s9.json); a
    unit of another dimension is UNIT_INVALID."""
    led, idx, sp, root = _bundle(tmp_path)
    sources = VF.bundle_sources(tmp_path / "inputs" / "bundle")
    good, _ = _good_and_bad_fills(idx)
    nid = {n["key"]: n["need_id"] for n in idx["needs"]}
    cat = {"need_id": nid["solver.max_iterations"], "decision": "assumption", "value": "until_converged",
           "unit": None, "source": None, "rationale": "the paper states no iteration cap; both readings are run",
           "range": ["until_converged", "paper_cap"]}
    fills = [f if f["need_id"] != cat["need_id"] else cat for f in good]
    rep = VF.check_fills(fills, idx["needs"], sources)
    assert rep["ok"], rep["errors"]
    assert cat["need_id"] in rep["accepted"]
    led2 = LG.apply_fills(led, fills, rep["accepted"])
    e = LG.by_key(led2)["solver.max_iterations"]
    assert e["status"] == "assumption" and e["range"] == ["until_converged", "paper_cap"] and LG.check(led2) == []
    off = [f if f["need_id"] != cat["need_id"] else dict(cat, value="forever") for f in good]
    r = VF.check_fills(off, idx["needs"], sources)
    assert "RANGE_INVALID" in {x["code"] for x in r["errors"]} and cat["need_id"] not in r["accepted"]
    # the pipe resistance K: a unit only the S9 table knows
    need = {"need_id": "L0901", "key": "heat.pipe[3].resistance_coefficient", "unit": "Pa s2/kg2",
            "class": "global_physical", "where_to_find": [], "figure_only": False}
    src = {"open:k": {"text": "", "pages": {1: "the fixed resistance of pipe 3 is K = 52.4 Pa s2/kg2"},
                      "file": None, "meta": {}}}
    fill = {"need_id": "L0901", "decision": "filled_source", "value": 52.4, "unit": "Pa s2/kg2",
            "source": {"source_id": "open:k", "page": 1, "locator": "Table 2",
                       "quote": "the fixed resistance of pipe 3 is K = 52.4 Pa s2/kg2"},
            "rationale": "printed", "range": None}
    r = VF.check_fills([fill], [need], src)
    assert r["ok"] and r["accepted"] == ["L0901"], r["errors"]
    for unit in ("Pa", "bogus"):
        r = VF.check_fills([dict(fill, unit=unit)], [need], src)
        assert [x["code"] for x in r["errors"]] == ["UNIT_INVALID"], (unit, r["errors"])
    assert C.Values(led).convert(52.4, "Pa s2/kg2", "Pa s^2/kg^2") == 52.4


@needs_barry
def test_gold_K_entries_pass_the_s9_unit_check(gold):
    """A9: the 32 frozen K entries of the gold Liu ledger ('Pa s2/kg2', pipe_resistance) pass the S9 unit check
    that validate_fills and the case builder use."""
    from paperflow.repro import schema as S
    U = S.s9_units()
    K = [e for e in gold["ledger"]["entries"] if e["key"].endswith(".resistance_coefficient")]
    assert len(K) == 32 and {e["unit"] for e in K} == {"Pa s2/kg2"}
    assert all(U.canon(e["unit"]) == "Pa s2/kg2" and U.dim(e["unit"]) == "pipe_resistance" for e in K)
    assert C.Values(gold["ledger"]).units().canon("Pa s2/kg2") == "Pa s2/kg2"


def test_staged_validate_fills_knows_the_K_unit(tmp_path):
    """A9 in the sandbox layout: tools/validate_fills.py next to a staged kit (ai4r_schema with units_s9.json,
    pf_read_validate + units.v1.json) accepts a K in 'Pa s2/kg2' under python -I and refuses a wrong dimension."""
    from paperflow.repro import kit
    from paperflow.repro import schema as S
    work = tmp_path / "work"
    m = kit.stage_kit(work / "kit")
    # REL-4: kit.stage_kit stages units_s9.json itself and SHA256SUMS lists it (no copy fallback in the test)
    staged = work / "kit" / "ai4r_schema" / "units_s9.json"
    assert "ai4r_schema/units_s9.json" in m and staged.is_file()
    assert staged.read_bytes() == (S.HERE / "units_s9.json").read_bytes()
    sums = (work / "kit" / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    assert f"{hashlib.sha256(staged.read_bytes()).hexdigest()}  ai4r_schema/units_s9.json" in sums
    assert kit.verify_kit(work / "kit") == []
    (work / "tools").mkdir()
    shutil.copyfile(Path(VF.__file__), work / "tools" / "validate_fills.py")
    (work / "inputs" / "bundle").mkdir(parents=True)
    (work / "inputs" / "bundle" / "01_open_k.md").write_text(
        "source_id: open:k\n<!-- page 1 -->\nthe fixed resistance of pipe 3 is K = 52.4 Pa s2/kg2\n", encoding="utf-8")
    need = {"need_id": "L0901", "key": "heat.pipe[3].resistance_coefficient", "unit": "Pa s2/kg2",
            "class": "global_physical", "where_to_find": [], "figure_only": False}
    (work / "inputs" / "needs.json").write_text(json.dumps([need]), encoding="utf-8")
    fill = {"need_id": "L0901", "decision": "filled_source", "value": 52.4, "unit": "Pa s2/kg2",
            "source": {"source_id": "open:k", "page": 1, "locator": "Table 2",
                       "quote": "the fixed resistance of pipe 3 is K = 52.4 Pa s2/kg2"},
            "rationale": "printed", "range": None}
    (work / "out").mkdir()
    cmd = [sys.executable, "-I", "-B", "tools/validate_fills.py", "out/fills.json", "--needs", "inputs/needs.json",
           "--bundle", "inputs/bundle", "--json", "out/report.json"]
    for unit, rc_want in (("Pa s2/kg2", 0), ("Pa", 1)):
        (work / "out" / "fills.json").write_text(json.dumps([dict(fill, unit=unit)]), encoding="utf-8")
        r = subprocess.run(cmd, cwd=work, capture_output=True, text=True, timeout=60)
        rep = json.loads((work / "out" / "report.json").read_text(encoding="utf-8"))
        assert r.returncode == rc_want and rep["normaliser"] == "pf_read_validate", (unit, r.stdout + r.stderr)
        assert [e["code"] for e in rep["errors"]] == ([] if rc_want == 0 else ["UNIT_INVALID"])
