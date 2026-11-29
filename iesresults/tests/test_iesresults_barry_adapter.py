"""Barry Island (Liu et al. 2016) solved by iescore -> IES-Results packages (iesresults.adapters.barry_liu2016).

The case file is CC BY 4.0 data removable for a public release: every test skips when it is absent."""
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

CASE = REPO / "cases" / "benchmarks" / "barry_liu2016" / "barry_liu2016_paper.json"
pytestmark = pytest.mark.skipif(not CASE.is_file(), reason="Barry Island case file absent (public-release tree)")


@pytest.fixture(scope="module")
def pkgs(tmp_path_factory):
    from iesresults.adapters.barry_liu2016 import STATES, export_state
    d = tmp_path_factory.mktemp("barry")
    return {s: export_state(s, d / s).parent for s in STATES}


@pytest.fixture(scope="module")
def doc():
    return json.loads(CASE.read_text(encoding="utf-8"))


def _val(pkg, table, q, **kw):
    rows = pkg.rows(table, quantity=q, **kw)
    assert len(rows) == 1, (table, q, kw, rows)
    return rows[0]


def _expected(doc, state_id, gate):
    st = next(s for s in doc["states"] if s["state_id"] == state_id)
    return next(e for e in st["expected"] if gate in e["gate_ids"])


def test_packages_validate(pkgs):
    from iesresults import validate_package
    for s, p in pkgs.items():
        rep = validate_package(p)
        assert rep.ok, (s, rep.errors[:5])


def test_coupled_state_coupling_and_history(pkgs, doc):
    from iesresults import read_package
    pkg = read_package(pkgs["islanded_coupled_power_flow"])
    assert _val(pkg, "convergence", "converged", carrier="system")["value"] == 1.0
    mis = _val(pkg, "convergence", "coupling_mismatch", carrier="system")["value"]
    assert 0 <= mis <= 1e-8
    n = int(_val(pkg, "convergence", "outer_iterations", carrier="system")["value"])
    hist = pkg.rows("convergence_history", carrier="system", quantity="coupling_mismatch")
    assert [r["iteration"] for r in hist] == list(range(n + 1)) and n >= 3
    assert [r["flag"] for r in hist[:2]] == ["not_applicable", "not_applicable"]
    assert all(r["flag"] == "" and r["value"] >= 0 for r in hist[2:])
    assert hist[-1]["value"] <= 1e-9
    units = {u["unit"]: u for u in doc["model"]["coupling"]["units"]}
    E = {s: _val(pkg, "results_devices", "E", element_id=s)["value"] for s in units}
    H = {s: _val(pkg, "results_devices", "H", element_id=s)["value"] for s in units}
    s1, s2, s3 = units["Source1"], units["Source2"], units["Source3"]
    assert abs(H["Source1"] - s1["heat_to_power_ratio_cm_dimless"] * E["Source1"]) <= 1e-8
    assert abs(E["Source2"] - (s2["P_con_MW"] - H["Source2"] / s2["Z_ratio_dimless"])) <= 1e-8
    assert H["Source3"] == s3["heat_to_power_ratio_cm_dimless"] * E["Source3"]
    assert _val(pkg, "system", "HS1", carrier="heat")["value"] == H["Source2"]
    assert _val(pkg, "system", "DS_P", carrier="electric")["value"] == E["Source1"]
    assert _val(pkg, "system", "HS2", carrier="heat")["value"] == 0.0        # the unit injections are coupling ports
    for node, unit in (("31", "Source1"), ("32", "Source3")):
        assert _val(pkg, "inputs", "phi", carrier="heat", element_id=node)["value"] == 0.0
        r = _val(pkg, "results_nodes", "phi", carrier="heat", element_id=node)
        assert r["source"] == "derived" and abs(r["value"] + H[unit]) <= 1e-12
    assert not pkg.rows("inputs", quantity="Pg", element_id="vii:Source2")
    assert _val(pkg, "results_devices", "Pg", element_id="vii:Source2")["source"] == "derived"
    assert pkg.manifest["history"]["captured"] is True


def test_single_carrier_states(pkgs, doc):
    from iesresults import read_package
    heat = read_package(pkgs["sincal_heat_only"])
    st = next(s for s in doc["states"] if s["state_id"] == "sincal_heat_only")
    inj = {i["node"]: i["injection_MW"] for i in st["boundary"]["heat_fixed_injection"]}
    assert _val(heat, "system", "HS2", carrier="heat")["value"] == pytest.approx(sum(inj.values()), abs=1e-12)
    assert _val(heat, "results_devices", "H", element_id="Source1")["value"] == inj[31]
    assert not heat.rows("results_devices", quantity="E")
    assert "convergence_history" in heat.manifest["tables"] and heat.manifest["tables"]["convergence_history"]["rows"] == 0
    el = read_package(pkgs["ipsa_electric_only"])
    br = {r["element_id"]: r for r in el.topology("branches")}
    assert br["T1"]["kind"] == "transformer" and br["E1"]["kind"] == "line" and len(br) == 8
    assert all(r["Vmax_pu"] == "" for r in el.topology("nodes"))
    assert not [r for r in el.topology("devices") if r["quantity"] in ("Pmax", "Pmin", "Qmax", "Qmin", "mBase")]
    assert not el.rows("system", quantity="n_V_below_min")
    assert [r["element_id"] for r in el.topology("nodes")] == doc["network"]["electric"]["buses"]


def test_our_solve_agrees_with_the_published_answers_at_the_papers_precision(pkgs, doc):
    """An integrity check of the adapter's conversion (impedances, coupling), not a figure input: the published values
    are read from the case file and compared at the paper's stated 1e-3 agreement (p. 1249)."""
    from iesresults import read_package
    heat = read_package(pkgs["sincal_heat_only"])
    exp = _expected(doc, "sincal_heat_only", "BARRY-C-SLACK")["heat_sources"][0]["injection_MW"]
    assert abs(_val(heat, "system", "HS1", carrier="heat")["value"] - exp) <= 1e-3
    loss = _expected(doc, "sincal_heat_only", "BARRY-C-LOSS")["heat_totals"]["total_heat_loss_MW"]
    assert abs(_val(heat, "system", "loss_ambient_total", carrier="heat")["value"] - loss) <= 1e-3
    el = read_package(pkgs["ipsa_electric_only"])
    exp = _expected(doc, "ipsa_electric_only", "BARRY-C-EL-IPSA")["electric_sources"][0]["P_MW"]
    assert abs(_val(el, "system", "DS_P", carrier="electric")["value"] - exp) <= 1e-3
    co = read_package(pkgs["islanded_coupled_power_flow"])
    e = _expected(doc, "islanded_coupled_power_flow", "BARRY-C-COUPLED")
    assert abs(_val(co, "system", "DS_P", carrier="electric")["value"] - e["electric_sources"][0]["P_MW"]) <= 1e-3
    hs = {h["node"]: h["injection_MW"] for h in e["heat_sources"]}
    assert abs(_val(co, "system", "HS1", carrier="heat")["value"] - hs[1]) <= 1e-3


def test_friction_is_declared_and_part_of_the_run(tmp_path):
    from iesresults import read_package
    from iesresults.adapters.barry_liu2016 import export_state
    a = read_package(export_state("sincal_heat_only", tmp_path / "a").parent)
    b = read_package(export_state("sincal_heat_only", tmp_path / "b").parent)
    c = read_package(export_state("sincal_heat_only", tmp_path / "c", friction="shifrinson").parent)
    fr = a.run["barry"]["friction"]
    assert fr["law"] == "colebrook" and fr["published"] is False and fr["nu_status"] == "assumed"
    assert a.run_id == b.run_id != c.run_id
    assert json.loads(a.meta()["barry.friction"])["law"] == "colebrook"
    assert read_package(tmp_path / "c").run["barry"]["friction"]["law"] == "shifrinson"


def test_refusals(tmp_path):
    from iesresults.adapters.barry_liu2016 import BarryError, export_state, main
    with pytest.raises(NotImplementedError):
        export_state("optimal_dispatch", tmp_path / "x")
    with pytest.raises(BarryError):
        export_state("sincal_heat_only", tmp_path / "y", friction="altshul")
    assert not (tmp_path / "x").exists() and not (tmp_path / "y").exists()
    assert main(["--state", "optimal_dispatch", "--out", str(tmp_path / "z")]) == 2
    assert main(["--state", "ipsa_electric_only", "--out", str(tmp_path / "w")]) == 0
