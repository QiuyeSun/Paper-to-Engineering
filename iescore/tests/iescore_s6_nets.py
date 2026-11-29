"""Synthetic heat networks and data locators of the S6 engine-feature tests (a helper module, NOT a conftest.py;
imported as ``from iescore_s6_nets import ...``, like iescore_testkit).

* ``ring`` / ``grid``: small public synthetic networks (no external data).
* ``load_d1``: the Honglin D1 reference (UNLICENSED private data; never embedded in the tests, only read from a
  path that may be absent): ``$IESCORE_D1_DIR``, else ``<repo>/cases/reference/honglin_d1/``.  The tests that need
  it skip ONLY when the data are not provided (no ``$IESCORE_D1_DIR`` and no D1 file in the repository directory,
  e.g. a public-release tree).  Data that are present but do not parse, an incomplete scouting pair, or a
  ``$IESCORE_D1_DIR`` that holds no D1 file raise (the tests error), so the D1 gates can never turn into a
  silent skip.
"""
import json
import os
from pathlib import Path

import numpy as np

from iescore.thermal import ThermalNet

REPO = Path(__file__).resolve().parents[2]
D1_ENV = "IESCORE_D1_DIR"
D1_CASE, D1_SOLUTION, D1_NETWORK = "d1_heat_iescore_case.json", "d1_heat_solution.json", "d1_heat_network.json"
D1_BENCH = "honglin_d1_heat.json"


def ring(**kw):
    """0 slack -> 1; ring 1-2-3-4-1 with loads at 2, 3 (non-leaf) and 5 (leaf of 4) (as test_iescore_thermal)."""
    fn, tn = [0, 1, 2, 3, 1, 4], [1, 2, 3, 4, 4, 5]
    return ThermalNet(fn=fn, tn=tn, L_m=kw.pop("L_m", [300, 500, 400, 600, 700, 200]),
                      D_mm=kw.pop("D_mm", [250, 150, 125, 150, 200, 100]), U=kw.pop("U", [0.12, 0.15, 0.2, 0.15, 0.13, 0.25]),
                      slack=0, phi=kw.pop("phi", [0, 0, 1.2, 0.9, 0, 0.7]), **kw)


def ring_with_dead_end(**kw):
    """``ring`` plus a zero-demand dangling pipe 5 -> 6 (pipe 6), which MH1 prunes (m = 0, p/Ts/Tr undefined)."""
    return ThermalNet(fn=[0, 1, 2, 3, 1, 4, 5], tn=[1, 2, 3, 4, 4, 5, 6], L_m=[300, 500, 400, 600, 700, 200, 100],
                      D_mm=[250, 150, 125, 150, 200, 100, 80], U=[0.12, 0.15, 0.2, 0.15, 0.13, 0.25, 0.3], slack=0,
                      phi=[0, 0, 1.2, 0.9, 0, 0.7, 0.0], **kw)


def grid(n=4, seed=0, source_share=0.45, **kw):
    """n x n meshed grid, slack at corner 0, a fixed-power source at the opposite corner supplying
    ``source_share`` of the load (flows from both ends: several pipes reverse against their data orientation)."""
    rng = np.random.default_rng(seed)
    fn, tn = [], []
    for i in range(n):
        for j in range(n):
            if j + 1 < n:
                fn.append(i * n + j); tn.append(i * n + j + 1)
            if i + 1 < n:
                fn.append(i * n + j); tn.append((i + 1) * n + j)
    m = len(fn)
    phi = rng.uniform(0.2, 1.0, n * n)
    phi[0] = 0.0
    phi[-1] = 0.0
    phi[-1] = -source_share * phi.sum()
    return ThermalNet(fn=fn, tn=tn, L_m=rng.uniform(200.0, 800.0, m), D_mm=rng.choice([100.0, 125.0, 150.0, 200.0, 250.0], m),
                      U=rng.uniform(0.1, 0.25, m), slack=0, phi=phi, **kw)


def load_d1():
    """The Honglin D1 heat network and its polished reference state, or (None, reason).

    Sources, first found wins (``$IESCORE_D1_DIR`` if set, else ``<repo>/cases/reference/honglin_d1/``):
      * the S6 benchmark case ``honglin_d1_heat.json`` (format 'ai4r-s6-benchmark-case' v1: network.heat, model.heat,
        states[0].expected[0] = the polished root);
      * the scouting export pair ``d1_heat_iescore_case.json`` (iescore-case v1 heat block) +
        ``d1_heat_solution.json`` ('polished_root_clamond'), with ``d1_heat_network.json`` for nu when present.
    Returns ({'native': ThermalNet with the case's own (default) friction law, 'nu': m2/s, 'm', 'Ts', 'Tr': reference
    arrays, 'P': reference source power MW, 'source': file name}, None), or (None, reason) when the data are not
    provided.  Raises RuntimeError when they are provided but unusable (see the module docstring)."""
    env = os.environ.get(D1_ENV)
    d = Path(env) if env else REPO / "cases" / "reference" / "honglin_d1"
    bench = d / D1_BENCH
    if bench.is_file():
        try:
            return _d1_from_benchmark(json.loads(bench.read_text(encoding="utf-8"))), None
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            raise RuntimeError(f"{bench.name} is present but is not a usable D1 benchmark ({type(exc).__name__}: {exc}); "
                               "the D1 gates must not skip on present data: fix the file or the reader") from exc
    case, sol = d / D1_CASE, d / D1_SOLUTION
    if case.is_file() and sol.is_file():
        try:
            return _d1_from_scouting(case, sol, d / D1_NETWORK), None
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            raise RuntimeError(f"{d.name}: the D1 scouting export pair is present but not usable "
                               f"({type(exc).__name__}: {exc})") from exc
    if case.is_file() or sol.is_file():
        raise RuntimeError(f"{d.name}: incomplete D1 scouting export pair (need both {D1_CASE} and {D1_SOLUTION})")
    if env:
        raise RuntimeError(f"${D1_ENV}={env} holds no D1 data ({D1_BENCH}, or {D1_CASE} + {D1_SOLUTION}); unset it to "
                           "run without the private D1 reference")
    return None, (f"Honglin D1 reference not available (unlicensed private data; set ${D1_ENV} or place it in "
                  "cases/reference/honglin_d1/)")


def _d1_from_benchmark(doc):
    if doc.get("format") != "ai4r-s6-benchmark-case" or int(doc.get("format_version", 0)) != 1:
        raise ValueError(f"format {doc.get('format')!r} v{doc.get('format_version')!r}")
    h, mdl = doc["network"]["heat"], doc["model"]["heat"]
    nid = {n["id"]: i for i, n in enumerate(h["nodes"])}
    pid = {p["id"]: k for k, p in enumerate(h["pipes"])}
    D = np.array([p["D_mm"] for p in h["pipes"]], float)
    rough = sorted({float(p["rough_mm"]) for p in h["pipes"]})
    net = ThermalNet(fn=[nid[p["from"]] for p in h["pipes"]], tn=[nid[p["to"]] for p in h["pipes"]],
                     L_m=[p["L_m"] for p in h["pipes"]], D_mm=D,
                     U=np.array([p["lambda_W_mK"] for p in h["pipes"]], float) / (np.pi * D / 1000.0),
                     slack=nid[mdl["slack_node"]], phi=[float(n.get("load_MW", 0.0)) for n in h["nodes"]],
                     Ts_set=float(mdl["Ts_supply_C"]), To=float(mdl["To_load_C"]), Ta=float(mdl["Ta_C"]),
                     cp=float(mdl["cp_J_kgK"]) / 1000.0, rho=float(mdl["rho_kg_m3"]),
                     rough_mm=rough[0] if len(rough) == 1 else np.array([p["rough_mm"] for p in h["pipes"]], float),
                     alpha=float(mdl["local_loss_alpha_dimless"]), mode="heat", load_return="fixed",
                     node_labels=[n["label"] for n in h["nodes"]], pipe_labels=[p["label"] for p in h["pipes"]])
    exp = doc["states"][0]["expected"][0]
    m = np.full(net.m, np.nan)
    for q in exp["pipe_flows"]:
        m[pid[q["pipe"]]] = q["m_kg_s"]
    Ts, Tr = np.full(net.n, np.nan), np.full(net.n, np.nan)
    for q in exp["node_temperatures"]:
        Ts[nid[q["node"]]], Tr[nid[q["node"]]] = q["Ts_C"], q["Tr_C"]
    if not (np.all(np.isfinite(m)) and np.all(np.isfinite(Ts)) and np.all(np.isfinite(Tr))):
        raise ValueError("incomplete reference state")
    return {"native": net, "nu": float(mdl["nu_m2_s"]), "m": m, "Ts": Ts, "Tr": Tr,
            "P": float(exp["heat_sources"][0]["injection_MW"]), "source": D1_BENCH}


def _d1_from_scouting(case_path, sol_path, net_path):
    import warnings
    from iescore.jsoncase import UnknownKeyWarning, load_json
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UnknownKeyWarning)      # its per-pipe extras (K_Pa_frozen, darcy_f_at_solution)
        native = load_json(case_path).heat
    sol = json.loads(sol_path.read_text(encoding="utf-8"))
    ref = sol["polished_root_clamond"]
    m = np.asarray(ref["m_kg_s"], float)
    if net_path.is_file():
        nu = float(json.loads(net_path.read_text(encoding="utf-8"))["constants"]["nu_m2_s"])
    else:                               # recovered from the solution's per-pipe Re: nu = 4 |m| / (rho pi D Re)
        Re = np.asarray(sol["per_pipe"]["Re"], float)
        nus = 4.0 * np.abs(np.asarray(sol["m_kg_s"], float)) / (native.rho * np.pi * native.D_mm / 1000.0 * Re)
        if np.ptp(nus) > 1e-12 * np.median(nus):
            raise ValueError("per-pipe Re of the D1 solution imply different viscosities")
        nu = float(np.median(nus))
    return {"native": native, "nu": nu, "m": m, "Ts": np.asarray(ref["Ts_C"], float), "Tr": np.asarray(ref["Tr_C"], float),
            "P": float(sol["totals"]["source_power_MW"]), "source": sol_path.name}
