"""Liu 2016 figures drawn from OUR Barry Island results (iesresults.adapters.barry_liu2016): the drawable figures
render and check; the dispatch figure and the integrated-method convergence figure need results we do not have and
raise MissingQuantity.  Skips when the CC BY case file is absent (public-release tree)."""
import copy

import pytest

pytest.importorskip("matplotlib")

from paperflow_plot_testkit import BARRY_CASE, EXAMPLE_SPEC, load_example

from paperflow.plot.bind import PackageAccess, bind_figure
from paperflow.plot.errors import MissingQuantity
from paperflow.plot.render import check, render
from paperflow.plot.spec import validate_spec

pytestmark = pytest.mark.skipif(not BARRY_CASE.is_file(), reason="Barry Island case file absent (public-release tree)")


@pytest.fixture(scope="module")
def barry(tmp_path_factory):
    from iesresults.adapters.barry_liu2016 import export_state
    d = tmp_path_factory.mktemp("barry")
    return {s: export_state(s, d / s).parent for s in ("islanded_coupled_power_flow", "ipsa_electric_only")}


def test_drawable_liu_figures_render_and_check(barry, tmp_path):
    out = render(EXAMPLE_SPEC, {"main": barry["islanded_coupled_power_flow"]}, tmp_path / "figs",
                 figure_ids=["fig12a", "fig12c", "fig12d"])
    assert [r["figure_id"] for r in out] == ["fig12a", "fig12c", "fig12d"]
    for r in out:
        rep = check(r["provenance"])
        assert rep.ok, rep.to_dict()


def test_fig12a_draws_the_package_values(barry):
    from iesresults import read_package
    fig = next(f for f in load_example()["figures"] if f["figure_id"] == "fig12a")
    pk = barry["islanded_coupled_power_flow"]
    panels, b = bind_figure(fig, {"main": PackageAccess("main", pk)})
    pkg = read_package(pk)
    heat, el = panels[0].series
    assert heat.tracks[0].y == [pkg.rows("results_devices", quantity="H", element_id=s)[0]["value"]
                                for s in ("Source1", "Source2", "Source3")]
    assert el.tracks[0].y == [pkg.rows("results_devices", quantity="E", element_id=s)[0]["value"]
                              for s in ("Source1", "Source2", "Source3")]
    assert {q["table"] for q in b.queries} == {"results_devices"}


def test_figures_we_cannot_draw_raise(barry, tmp_path):
    for fid in ("fig12b", "fig13"):
        with pytest.raises(MissingQuantity):
            render(EXAMPLE_SPEC, {"main": barry["islanded_coupled_power_flow"]}, tmp_path / fid, figure_ids=[fid])
        assert not (tmp_path / fid).exists() or not any((tmp_path / fid).iterdir())
    with pytest.raises(MissingQuantity):           # the electric-only state has no heat output
        render(EXAMPLE_SPEC, {"main": barry["ipsa_electric_only"]}, tmp_path / "e", figure_ids=["fig12a"])


def test_decomposed_convergence_from_our_coupling_loop(barry, tmp_path):
    doc = load_example()
    fig = copy.deepcopy(next(f for f in doc["figures"] if f["figure_id"] == "fig13"))
    fig["panels"][0]["series"] = fig["panels"][0]["series"][:1]            # our decomposed loop only
    fig["figure_id"] = "fig13_decomposed"
    d = {"schema": doc["schema"], "paper": doc["paper"], "figures": [fig]}
    assert validate_spec(d).valid
    out = render(d, {"main": barry["islanded_coupled_power_flow"]}, tmp_path / "c")
    assert check(out[0]["provenance"]).ok
    panels, _b = bind_figure(fig, {"main": PackageAccess("main", barry["islanded_coupled_power_flow"])})
    tr = panels[0].series[0].tracks[0]
    assert tr.x[0] == 2 and tr.x == list(range(2, 2 + len(tr.x))) and tr.y[-1] <= 1e-9
