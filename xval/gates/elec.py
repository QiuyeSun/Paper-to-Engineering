"""S6a electric gates of the policy in force, cases/s6/policy_v<N>.yaml (run agent ELEC): compute functions for
xval.run_gate.

Gates (13): MP9-A-{MATPOWER,PANDAPOWER,INDEP} (matpower/case9), MP118-A-{...} (matpower/case118),
WGU-PS118-A-{...} (wgu101/PS118), BARRY-A-EL-{MATPOWER,PANDAPOWER,INDEP} and BARRY-C-EL-IPSA (barry_liu2016/paper,
state ipsa_electric_only).

One shared conversion per case (rule R8; gate text of BARRY-A-EL-MATPOWER: "one shared conversion, recorded with its
sha256"): the case data become MATPOWER case-format-2 arrays (bus 13 columns, gen 21, branch 13) by the stdlib/numpy
readers below (rule R7: no engine import, the neutral case JSON or the MATPOWER .m file as shipped). The same arrays
go to every code: the engine (iescore.electric.solve_power_flow at iescore_electric_tight), MATPOWER 8.1 runpf in GNU
Octave 10.3 (matpower_runpf), pandapower runpp (pandapower) and ANDES PFlow (independent_nr, a separate conda env,
run by xval/drivers/elec_andes_worker.py). Each external code reports the arrays it loaded, and the run stops with an
error unless they equal the shared arrays bit for bit.

Round-off floors (decision D3, policy_v3): when the policy in force registers iescore_electric_tight_floor (and
external_tight_floor) for a gate, the engine runs at ElectricOptions(tol=tol_eff, max_it=30) and every external code
stops at, and is checked against, tol_eff = max(1e-12, 10 eps S_el), S_el = max_i sum_j |Y_ij| of the case's Ybus in
p.u. (xval.floor: its own numpy makeYbus on the shared arrays, no engine code, case data only; the harness recomputes
it): MATPOWER pf.tol = tol_eff, pandapower tolerance_mva = tol_eff (pandapower compares it with the infinity norm of its
per-unit mismatch on sn_mva = baseMVA), ANDES PFlow.tol = tol_eff. Without them (a gate the policy in force does
not move to the floors; every gate under policy_v2) nothing changes.

Work logs (decision D7): the Octave and ANDES worker output is handed to the harness (Result.logs) before the work
directory is deleted, and attached to the exception (xval.attach_logs) when the external code fails; the ANDES env
identity is in the record (codes.andes.env).

Compared quantities (definitions.quantities): el_Vm_pu and el_Va_deg on every bus, el_slack_P_MW of the in-service
generator(s) at the REF bus, el_PV_Q_Mvar of every in-service generator at a PV bus (bus type 2 of the shared
arrays); elements labelled '<state>:bus<n>' and '<state>:gen<row>@bus<n>'. Verdicts only by the harness
(s6_policy.gate_passes); nothing here compares an engine value with a reference value.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
AREA = "electric"
STATE_CASE9 = "base"
STATE_CASE118 = "base"
STATE_PS118 = "ps118_base"
STATE_BARRY = "ipsa_electric_only"
CASE9_FILE = "iescore/iescore/examples/case9_electric.json"
PS118_FILE = "cases/benchmarks/wgu101/wgu101_ps118.json"
BARRY_FILE = "cases/benchmarks/barry_liu2016/barry_liu2016_paper.json"
CASE118_SHA256 = "bc2e6f22b4b9e776572885ee4b50e4f4ab2ee0c5577e9126e86d906f14c4b5f7"   # policy_v2 matpower/case118
ENGINE_TOL, ENGINE_MAX_IT = 1e-12, 30            # iescore_electric_tight: ElectricOptions(tol=1e-12), max_it 30
MATPOWER_PF_TOL = 1e-12                          # matpower_runpf: mpoption('pf.tol', 1e-12)
PANDAPOWER_TOL_MVA = 1e-12                       # pandapower: tolerance_mva = 1e-12 MVA
# xval 1.3.1: the generator powers pandapower reports (res_gen, res_ext_grid p_mw / q_mvar) must be the ones of its own
# internal solution (S6a-2c ELEC verifier: pandapower 3.5.6 reports a generator's Q rounded to float32 when its Q limits
# are NaN). The bound is absolute, PP_POWER_ABS + PP_POWER_ULPS * eps * max(1, |S|) MW / Mvar, so that it stays at
# least 50x below the tolerances it protects up to |S| = 1e4 MVA: el_PV_Q_Mvar and el_slack_P_MW {abs: 1e-08} on every
# pandapower gate of policy_v3 (a bound relative to |S| let a reporting error of 4.7e-8 Mvar pass at |S| = 86 MVA,
# S6a-2c FIX). At the registered settings the true reporting error is <= 1.4e-13 Mvar and 0 MW for the slack
# (REV-CORRECT, compute-host). A PV generator's P is compared with its set point (pandapower does not change it), its internal
# P with the set point within tolerance_mva * baseMVA (the solver's own bus mismatch).
PP_POWER_ABS = 1e-10
PP_POWER_ULPS = 16
INDEP_TOL = 1e-12                                # independent_nr: converged to <= 1e-12 p.u. mismatch
INDEP_PYTHON_ENV = "XVAL_ELEC_INDEP_PYTHON"      # python of the ANDES env (default ~/miniforge3/envs/ai4r-ies-indep)
WORK_ENV = "XVAL_ELEC_WORK"                      # scratch directory for external-code files (outside the snapshot)
VM, VA = 7, 8
GEN_BUS, PG, QG, GEN_STATUS = 0, 1, 2, 7
BUS_I, BUS_TYPE = 0, 1

GATES = {
    "MP9-A-MATPOWER": ("case9", "matpower"), "MP9-A-PANDAPOWER": ("case9", "pandapower"),
    "MP9-A-INDEP": ("case9", "indep"),
    "MP118-A-MATPOWER": ("case118", "matpower"), "MP118-A-PANDAPOWER": ("case118", "pandapower"),
    "MP118-A-INDEP": ("case118", "indep"),
    "WGU-PS118-A-MATPOWER": ("ps118", "matpower"), "WGU-PS118-A-PANDAPOWER": ("ps118", "pandapower"),
    "WGU-PS118-A-INDEP": ("ps118", "indep"),
    "BARRY-A-EL-MATPOWER": ("barry", "matpower"), "BARRY-A-EL-PANDAPOWER": ("barry", "pandapower"),
    "BARRY-A-EL-INDEP": ("barry", "indep"),
    "BARRY-C-EL-IPSA": ("barry", "published"),
}
SIDE_SETTING = {"matpower": "matpower_runpf", "pandapower": "pandapower", "indep": "independent_nr"}


# =============================================================================== shared conversion (stdlib + numpy)
def _sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _pad(a, ncol: int) -> np.ndarray:
    a = np.array(a, dtype=float, ndmin=2)
    if a.shape[1] >= ncol:
        return a[:, :ncol].copy()
    return np.hstack([a, np.zeros((a.shape[0], ncol - a.shape[1]))])


def _mpc(base_mva, bus, gen, branch, *, state, bus_names=None, origin, sources) -> dict:
    bus, gen, branch = _pad(bus, 13), _pad(gen, 21), _pad(branch, 13)
    nums = [int(b) for b in bus[:, BUS_I]]
    if len(set(nums)) != len(nums):
        raise ValueError("duplicate bus numbers")
    names = list(bus_names) if bus_names else [str(n) for n in nums]
    return {"baseMVA": float(base_mva), "bus": bus, "gen": gen, "branch": branch, "state": state,
            "bus_names": names, "origin": origin, "sources": sources}


def parse_matpower_m(path) -> dict:
    """Stdlib reader of a MATPOWER case-format-2 .m file: mpc.baseMVA, mpc.bus, mpc.gen, mpc.branch (numbers only)."""
    txt = Path(path).read_text(encoding="utf-8")
    m = re.search(r"^\s*mpc\.baseMVA\s*=\s*([^;%]+);", txt, re.M)
    if m is None:
        raise ValueError(f"{path}: no mpc.baseMVA")
    out = {"baseMVA": float(m.group(1))}
    for name in ("bus", "gen", "branch"):
        m = re.search(r"^\s*mpc\.%s\s*=\s*\[(.*?)\];" % name, txt, re.M | re.S)
        if m is None:
            raise ValueError(f"{path}: no mpc.{name}")
        rows = []
        for line in m.group(1).split("\n"):
            line = line.split("%", 1)[0]
            for part in line.split(";"):
                toks = part.replace(",", " ").split()
                if toks:
                    rows.append([float(t) for t in toks])
        if len({len(r) for r in rows}) != 1:
            raise ValueError(f"{path}: ragged mpc.{name}")
        out[name] = np.array(rows, dtype=float)
    return out


def matpower_root() -> Path:
    """MATPOWER of the pip package 'matpower' in the running env (ai4r-ies-core)."""
    import importlib.util
    spec = importlib.util.find_spec("matpower")
    if spec is None or not spec.origin:
        raise FileNotFoundError("python package 'matpower' (MATPOWER 8.1 sources) not found in this env")
    return Path(spec.origin).resolve().parent


def load_case9() -> dict:
    p = REPO / CASE9_FILE
    d = json.loads(p.read_text(encoding="utf-8"))["electric"]
    return _mpc(d["baseMVA"], d["bus"], d["gen"], d["branch"], state=STATE_CASE9,
                origin=f"{CASE9_FILE} (iescore-case v1 JSON of MATPOWER 8.1 data/case9.m; sha256 {_sha256_file(p)}), "
                       "arrays as stored (gen 21 columns, branch 13), by xval/gates/elec.py load_case9 (stdlib)",
                sources={"case9_json": {"path": str(p), "sha256": _sha256_file(p)}})


def load_case118() -> dict:
    p = matpower_root() / "data" / "case118.m"
    sha = _sha256_file(p)
    if sha != CASE118_SHA256:
        raise ValueError(f"{p}: sha256 {sha} is not the registered {CASE118_SHA256} (policy_v2 matpower/case118)")
    d = parse_matpower_m(p)
    return _mpc(d["baseMVA"], d["bus"], d["gen"], d["branch"], state=STATE_CASE118,
                origin=f"MATPOWER 8.1 data/case118.m (pip matpower, sha256 {sha}) read by xval/gates/elec.py "
                       "parse_matpower_m (stdlib; mpc.baseMVA, bus, gen, branch as shipped)",
                sources={"case118_m": {"path": str(p), "sha256": sha}})


def load_ps118() -> dict:
    p = REPO / PS118_FILE
    doc = json.loads(p.read_text(encoding="utf-8"))
    e = doc["network"]["electric"]
    if e.get("format") != "matpower_v2":
        raise ValueError(f"{PS118_FILE}: network.electric.format {e.get('format')!r}")
    states = [s["state_id"] for s in doc["states"]]
    if states != [STATE_PS118]:
        raise ValueError(f"{PS118_FILE}: states {states}")
    return _mpc(e["base_MVA"], e["bus_matpower"], e["gen_matpower"], e["branch_matpower"], state=STATE_PS118,
                origin=f"{PS118_FILE} network.electric bus_matpower / gen_matpower / branch_matpower (sha256 "
                       f"{_sha256_file(p)}), gen padded with zeros to 21 columns (MATPOWER columns 11-21, unused by "
                       "a power flow), by xval/gates/elec.py load_ps118 (stdlib)",
                sources={"ps118_json": {"path": str(p), "sha256": _sha256_file(p)}})


def barry_answer(doc=None) -> float:
    """The published slack power of BARRY-C-EL-IPSA (case file answer set, Fig. 12(a) 0.8118 MWe)."""
    doc = doc or json.loads((REPO / BARRY_FILE).read_text(encoding="utf-8"))
    st = next(s for s in doc["states"] if s["state_id"] == STATE_BARRY)
    ans = [a for a in st["expected"] if "BARRY-C-EL-IPSA" in a["gate_ids"]]
    if len(ans) != 1 or len(ans[0]["electric_sources"]) != 1:
        raise ValueError("BARRY-C-EL-IPSA: expected one answer set with one electric source")
    slack = doc["network"]["electric"]["slack_bus"]
    src = ans[0]["electric_sources"][0]
    if src["bus"] != slack:
        raise ValueError(f"BARRY-C-EL-IPSA answer at bus {src['bus']}, slack bus {slack}")
    return float(src["P_MW"])


def load_barry() -> dict:
    """The IPSA electric-only state of barry_liu2016/paper as MATPOWER arrays (one shared conversion).

    Buses i..ix -> 1..9 (network.electric.buses order); ix REF (the slack_bus), buses with a voltage set point PV;
    lines r, x = cable ohm/km * length / Z_base with Z_base = base_kV^2 / base_MVA, no charging; the 33/11.5 kV
    transformer z = z_pct/100 * base_MVA / S_MVA with X/R, r = z / sqrt(1 + (X/R)^2), x = (X/R) r, no off-nominal ratio
    (ratio 0, case data trap barry-transformer-tap); loads P at their power factor (Q = P tan(acos pf), 0 at pf 1);
    generators at ix (slack, |V| = set point), vii and viii (P of the state's electric_fixed_P, |V| = set point); Q
    limits not enforced (no limits in the case: +-9999 Mvar); every bus at the network's base_kV."""
    p = REPO / BARRY_FILE
    doc = json.loads(p.read_text(encoding="utf-8"))
    e = doc["network"]["electric"]
    if e.get("format") != "physical_lines":
        raise ValueError(f"{BARRY_FILE}: network.electric.format {e.get('format')!r}")
    st = next(s for s in doc["states"] if s["state_id"] == STATE_BARRY)
    names = list(e["buses"])
    num = {n: i + 1 for i, n in enumerate(names)}
    base_mva, base_kv = float(e["base_MVA"]), float(e["base_kV"])
    zb = base_kv ** 2 / base_mva
    vset = {v["bus"]: float(v["Vm_pu"]) for v in e["voltage_setpoints"]}
    slack = e["slack_bus"]
    if slack not in vset:
        raise ValueError("slack bus without a voltage set point")
    pd = {n: 0.0 for n in names}
    qd = {n: 0.0 for n in names}
    for ld in e["loads"]:
        pf = float(ld["power_factor_dimless"])
        pd[ld["bus"]] += float(ld["P_MW"])
        qd[ld["bus"]] += 0.0 if pf == 1.0 else float(ld["P_MW"]) * math.tan(math.acos(pf))
    bus = []
    for n in names:
        typ = 3 if n == slack else (2 if n in vset else 1)
        bus.append([num[n], typ, pd[n], qd[n], 0.0, 0.0, 1, vset.get(n, 1.0), 0.0, base_kv, 1, 1.1, 0.9])
    fixed = {f["bus"]: float(f["P_MW"]) for f in st["boundary"]["electric_fixed_P"]}
    if set(fixed) != set(vset) - {slack}:
        raise ValueError(f"fixed generator powers at {sorted(fixed)}, voltage-controlled buses {sorted(vset)}")
    gen = []
    for n in [slack] + [b for b in names if b in fixed]:
        gen.append([num[n], fixed.get(n, 0.0), 0.0, 9999.0, -9999.0, vset[n], base_mva, 1, 9999.0, 0.0])
    branch = []
    r_km, x_km = float(e["cable_r_ohm_km"]), float(e["cable_x_ohm_km"])
    for ln in e["lines"]:
        km = float(ln["length_m"]) / 1000.0
        branch.append([num[ln["from_bus"]], num[ln["to_bus"]], r_km * km / zb, x_km * km / zb, 0.0, 0, 0, 0, 0.0,
                       0.0, 1, -360, 360])
    consts = {c["name"]: c for c in doc["constants"]}
    for tr in e["transformers"]:
        z = float(tr["z_pct"]) / 100.0 * base_mva / float(tr["S_MVA"])
        xr = float(tr["X_over_R_dimless"])
        if "transformer_z_pu" in consts and not math.isclose(z, float(consts["transformer_z_pu"]["value"]),
                                                             rel_tol=1e-12):
            raise ValueError(f"transformer z {z} differs from the case constant transformer_z_pu")
        r = z / math.sqrt(1.0 + xr * xr)
        branch.append([num[tr["from_bus"]], num[tr["to_bus"]], r, xr * r, 0.0, 0, 0, 0, 0.0, 0.0, 1, -360, 360])
    return _mpc(base_mva, bus, gen, branch, state=STATE_BARRY, bus_names=names,
                origin=f"{BARRY_FILE} (sha256 {_sha256_file(p)}) network.electric (physical lines, Sec. 6.1.1) and "
                       f"state {STATE_BARRY} (electric_fixed_P) converted to MATPOWER arrays by xval/gates/elec.py "
                       "load_barry (stdlib + numpy): cable ohm/km x length / (base_kV^2/base_MVA), transformer "
                       "z_pct/100 x base_MVA/S_MVA with X/R (case constant transformer_z_pu), ratio 0, loads at their "
                       "power factor, Q limits not enforced",
                sources={"barry_json": {"path": str(p), "sha256": _sha256_file(p)}})


LOADERS = {"case9": load_case9, "case118": load_case118, "ps118": load_ps118, "barry": load_barry}


def mpc_digest(mpc) -> str:
    """sha256 of the shared arrays: float64 little-endian bytes of [baseMVA], bus, gen, branch (C order)."""
    h = hashlib.sha256()
    for a in (np.array([mpc["baseMVA"]]), mpc["bus"], mpc["gen"], mpc["branch"]):
        h.update(np.ascontiguousarray(np.asarray(a, dtype="<f8")).tobytes())
    return h.hexdigest()


def shared_inputs(mpc) -> dict:
    out = {"mpc_arrays": {"sha256": mpc_digest(mpc),
                          "origin": mpc["origin"] + "; sha256 basis: float64 little-endian C-order bytes of "
                                                    "[baseMVA], bus (13 col), gen (21 col), branch (13 col)"},
           "mpc_bus": {"array": mpc["bus"], "origin": "bus array of mpc_arrays (13 columns)"},
           "mpc_gen": {"array": mpc["gen"], "origin": "gen array of mpc_arrays (21 columns)"},
           "mpc_branch": {"array": mpc["branch"], "origin": "branch array of mpc_arrays (13 columns)"}}
    for name, s in mpc["sources"].items():
        out[name] = {"path": s["path"], "origin": f"source file of the shared conversion (sha256 {s['sha256']})"}
    return out


def mpc_json(mpc) -> dict:
    return {"baseMVA": mpc["baseMVA"], "bus": mpc["bus"].tolist(), "gen": mpc["gen"].tolist(),
            "branch": mpc["branch"].tolist(), "state": mpc["state"], "bus_names": mpc["bus_names"]}


def write_mpc_m(mpc, path: Path, func: str) -> None:
    """MATPOWER case file with every number printed '%.17g' (round-trips each double exactly)."""
    def mat(a):
        return "\n".join("\t" + "\t".join("%.17g" % v for v in row) + ";" for row in np.asarray(a, dtype=float))
    path.write_text(f"function mpc = {func}\n%% S6 xval shared conversion (xval/gates/elec.py)\nmpc.version = '2';\n"
                    f"mpc.baseMVA = {mpc['baseMVA']:.17g};\nmpc.bus = [\n{mat(mpc['bus'])}\n];\n"
                    f"mpc.gen = [\n{mat(mpc['gen'])}\n];\nmpc.branch = [\n{mat(mpc['branch'])}\n];\n", encoding="utf-8")


# =============================================================================== quantities
def element_sets(mpc) -> dict:
    """Bus rows, slack generator rows (in service at a REF bus) and PV generator rows (in service at a PV bus)."""
    bus, gen = mpc["bus"], mpc["gen"]
    btype = {int(b[BUS_I]): int(b[BUS_TYPE]) for b in bus}
    on = [i for i in range(gen.shape[0]) if gen[i, GEN_STATUS] > 0]
    slack = [i for i in on if btype[int(gen[i, GEN_BUS])] == 3]
    pv = [i for i in on if btype[int(gen[i, GEN_BUS])] == 2]
    if len(slack) != 1:
        raise ValueError(f"{len(slack)} in-service generators at REF buses; the gate's slack quantity needs one")
    return {"slack": slack, "pv": pv}


def labels(mpc) -> dict:
    st, names = mpc["state"], mpc["bus_names"]
    nums = [int(b) for b in mpc["bus"][:, BUS_I]]
    name_of = dict(zip(nums, names))
    tag = {n: (f"bus{n}" if name_of[n] == str(n) else f"bus_{name_of[n]}") for n in nums}
    bl = [f"{st}:{tag[n]}" for n in nums]
    sets = element_sets(mpc)
    gl = {i: f"{st}:gen{i + 1}@{tag[int(mpc['gen'][i, GEN_BUS])]}" for i in sets["slack"] + sets["pv"]}
    return {"el_Vm_pu": bl, "el_Va_deg": bl, "el_slack_P_MW": [gl[i] for i in sets["slack"]],
            "el_PV_Q_Mvar": [gl[i] for i in sets["pv"]]}


def quantities(mpc, sol) -> dict:
    """{quantity: list} from a solution {'Vm': per bus, 'Va_deg': per bus, 'Pg': per gen row, 'Qg': per gen row}, all in
    the shared arrays' bus and generator order."""
    sets = element_sets(mpc)
    nb, ng = mpc["bus"].shape[0], mpc["gen"].shape[0]
    vm, va = np.asarray(sol["Vm"], float), np.asarray(sol["Va_deg"], float)
    pg, qg = np.asarray(sol["Pg"], float), np.asarray(sol["Qg"], float)
    if vm.shape != (nb,) or va.shape != (nb,) or pg.shape != (ng,) or qg.shape != (ng,):
        raise ValueError(f"solution shapes Vm {vm.shape} Va {va.shape} Pg {pg.shape} Qg {qg.shape} for {nb} buses, "
                         f"{ng} generators")
    return {"el_Vm_pu": vm.tolist(), "el_Va_deg": va.tolist(), "el_slack_P_MW": [float(pg[i]) for i in sets["slack"]],
            "el_PV_Q_Mvar": [float(qg[i]) for i in sets["pv"]]}


# =============================================================================== engine side
def electric_floor(mpc) -> dict:
    """{S_el, c, eps, tol_eff, S_basis, baseMVA} of the shared arrays (decision D3; case data only)."""
    from xval import floor as fl
    return fl.electric_floor(mpc["baseMVA"], mpc["bus"], mpc["gen"], mpc["branch"])


def floor_mode(gate_id) -> tuple:
    """(engine floor, external floor): whether the policy in force registers iescore_electric_tight_floor /
    external_tight_floor for the gate."""
    import xval
    rs = list(xval.default().policy_file().index[gate_id][1].get("run_settings") or [])
    return "iescore_electric_tight_floor" in rs, "external_tight_floor" in rs


def engine_solve(mpc, floor=None) -> tuple:
    """iescore electric at iescore_electric_tight: solve_power_flow with ElectricOptions(tol=1e-12), other fields
    default (no Q limits, start 'case', max_it 30); with `floor` (electric_floor) at iescore_electric_tight_floor:
    ElectricOptions(tol=tol_eff, max_it=30)."""
    from iescore.electric import ElectricNet, ElectricOptions, solve_power_flow
    opts = ElectricOptions(tol=ENGINE_TOL) if floor is None else ElectricOptions(tol=floor["tol_eff"],
                                                                                 max_it=ENGINE_MAX_IT)
    if opts.max_it != ENGINE_MAX_IT or opts.enforce_q_lims or opts.start != "case":
        raise RuntimeError(f"ElectricOptions defaults changed: {opts}")
    net = ElectricNet(mpc["baseMVA"], mpc["bus"], mpc["gen"], mpc["branch"])
    res = solve_power_flow(net, opts)
    sol = {"Vm": res.Vm, "Va_deg": res.Va_deg, "Pg": res.gen[:, PG], "Qg": res.gen[:, QG]}
    setting = {"tol": opts.tol, "max_it": opts.max_it, "enforce_q_lims": opts.enforce_q_lims, "start": opts.start,
               "converged": bool(res.converged), "iterations": int(res.iterations),
               "achieved_mismatch_pu": float(res.max_mismatch_pu), "promoted_slack": bool(res.promoted_slack),
               "ref_buses": list(res.ref_buses), "call": "iescore.electric.solve_power_flow(ElectricNet(shared "
                                                         "arrays), ElectricOptions(tol=1e-12))"}
    if floor is not None:
        setting.update({k: floor[k] for k in ("S_el", "c", "eps", "tol_eff", "S_basis", "baseMVA")})
        setting["call"] = ("iescore.electric.solve_power_flow(ElectricNet(shared arrays), ElectricOptions(tol=tol_eff, "
                           "max_it=30))")
    if res.qlim_switched:
        raise RuntimeError("Q-limit switching happened with enforce_q_lims False")
    return sol, setting


# =============================================================================== external codes
def _workdir(tag: str) -> Path:
    base = os.environ.get(WORK_ENV) or tempfile.gettempdir()
    Path(base).mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=f"xval_elec_{tag}_", dir=base))


def _equal_inputs(mpc, got: dict) -> dict:
    """Bitwise comparison of the arrays an external code loaded with the shared arrays (raises when they differ)."""
    out = {}
    for k in ("bus", "gen", "branch"):
        a = np.asarray(mpc[k], float)
        b = np.asarray(got[k], float)
        n = min(a.shape[1], b.shape[1]) if b.ndim == 2 else 0
        need = {"bus": 13, "gen": 10, "branch": 11}[k]
        ok = b.ndim == 2 and b.shape[0] == a.shape[0] and n >= need and np.array_equal(a[:, :n], b[:, :n])
        out[k] = {"equal": bool(ok), "columns_compared": int(n)}
        if not ok:
            raise RuntimeError(f"the {k} array loaded by the external code differs from the shared conversion")
    if float(got["baseMVA"]) != float(mpc["baseMVA"]):
        raise RuntimeError("baseMVA loaded by the external code differs from the shared conversion")
    out["baseMVA"] = {"equal": True}
    return out


OCTAVE_SCRIPT = r"""
1;
warning('off', 'all');
R = getenv('MATPOWER_ROOT');
addpath(R); install_matpower(1, 0, 0, 1); rmpath(R);
define_constants;
casefile = getenv('XVAL_CASEFILE');
outfile = getenv('XVAL_OUTFILE');
shipped = getenv('XVAL_SHIPPED');
mpc = loadcase(casefile);
pftol = str2double(getenv('XVAL_PF_TOL'));
mpopt = mpoption('pf.alg', 'NR', 'pf.tol', pftol, 'pf.enforce_q_lims', 0, 'verbose', 0, 'out.all', 0);
[results, success] = runpf(mpc, mpopt);
r = ext2int(results);
[ref, pv, pq] = bustypes(r.bus, r.gen);
Ybus = makeYbus(r.baseMVA, r.bus, r.branch);
V = r.bus(:, VM) .* exp(1j * pi / 180 * r.bus(:, VA));
Sbus = makeSbus(r.baseMVA, r.bus, r.gen);
mis = V .* conj(Ybus * V) - Sbus;
F = [real(mis([pv; pq])); imag(mis(pq))];
fid = fopen(outfile, 'w');
fprintf(fid, 'success %d\n', success);
fprintf(fid, 'iterations %d\n', results.iterations);
fprintf(fid, 'normF %.17g\n', norm(F, Inf));
fprintf(fid, 'pf_tol %.17g\n', mpopt.pf.tol);
fprintf(fid, 'pf_enforce_q_lims %d\n', mpopt.pf.enforce_q_lims);
fprintf(fid, 'pf_alg %s\n', mpopt.pf.alg);
fprintf(fid, 'pf_nr_max_it %d\n', mpopt.pf.nr.max_it);
fprintf(fid, 'mpver %s\n', mpver);
fprintf(fid, 'octave %s\n', OCTAVE_VERSION);
fprintf(fid, 'baseMVA_in %.17g\n', mpc.baseMVA);
if ~isempty(shipped)
  s = loadcase(shipped);
  fprintf(fid, 'shipped_equal %d\n', isequal(s.baseMVA, mpc.baseMVA) && isequal(size(s.bus), size(mpc.bus)) ...
          && isequal(s.bus, mpc.bus) && isequal(size(s.gen), size(mpc.gen)) && isequal(s.gen, mpc.gen) ...
          && isequal(size(s.branch, 1), size(mpc.branch, 1)) && isequal(s.branch(:, 1:13), mpc.branch(:, 1:13)));
end
names = {'bus_in', 'gen_in', 'branch_in', 'bus_out', 'gen_out'};
mats = {mpc.bus, mpc.gen, mpc.branch, results.bus, results.gen};
for k = 1:numel(names)
  M = mats{k};
  fprintf(fid, 'matrix %s %d %d\n', names{k}, size(M, 1), size(M, 2));
  fprintf(fid, '%.17g\n', M');
end
fclose(fid);
"""


def _read_octave_out(path: Path) -> dict:
    lines = path.read_text(encoding="utf-8").splitlines()
    out, i = {"matrices": {}}, 0
    while i < len(lines):
        parts = lines[i].split(" ", 1)
        if parts[0] == "matrix":
            name, r, c = parts[1].split()
            r, c = int(r), int(c)
            vals = [float(x) for x in lines[i + 1:i + 1 + r * c]]
            out["matrices"][name] = np.array(vals, dtype=float).reshape(r, c)
            i += 1 + r * c
            continue
        out[parts[0]] = parts[1] if len(parts) > 1 else ""
        i += 1
    return out


def matpower_solve(mpc, shipped_case: str | None = None, pf_tol: float = MATPOWER_PF_TOL) -> tuple:
    """MATPOWER 8.1 runpf in GNU Octave (matpower_runpf: mpoption('pf.tol', 1e-12), NR, no Q limits; pf_tol = tol_eff
    under external_tight_floor) on the shared arrays written as a case file; returns (solution, setting values, code
    info, checks, work logs)."""
    root = matpower_root()
    octave = shutil.which("octave-cli") or shutil.which("octave")
    if octave is None:
        raise FileNotFoundError("octave-cli not found")
    wd = _workdir("matpower")
    func = "xval_elec_case"
    write_mpc_m(mpc, wd / f"{func}.m", func)
    (wd / "xval_elec_runpf.m").write_text(OCTAVE_SCRIPT, encoding="utf-8")
    out = wd / "runpf_out.txt"
    env = dict(os.environ, MATPOWER_ROOT=str(root), XVAL_CASEFILE=str(wd / f"{func}.m"), XVAL_OUTFILE=str(out),
               XVAL_SHIPPED=str(root / "data" / shipped_case) if shipped_case else "", XVAL_PF_TOL=repr(float(pf_tol)))
    p = subprocess.run([octave, "--no-gui", "--norc", "--quiet", "--no-window-system", "xval_elec_runpf.m"], cwd=wd,
                       env=env, capture_output=True, timeout=1800)
    logs = [{"name": "matpower_octave_output.txt", "data": p.stdout + b"\n--- stderr ---\n" + p.stderr}]
    if p.returncode != 0 or not out.is_file():
        raise _failed(RuntimeError(f"octave failed ({p.returncode}): {p.stderr.decode('utf-8', 'replace')[-1500:]}"),
                      logs)
    logs.append({"name": "matpower_runpf_out.txt", "data": out.read_bytes()})
    try:
        return _matpower_result(mpc, shipped_case, pf_tol, root, wd, out, logs)
    except Exception as e:
        _failed(e, logs)
        raise


def _failed(exc, logs):
    """The exception with the work logs written so far attached for the harness (decision D7)."""
    import xval
    return xval.attach_logs(exc, logs)


def _matpower_result(mpc, shipped_case, pf_tol, root, wd, out, logs) -> tuple:
    o = _read_octave_out(out)
    M = o["matrices"]
    checks = {"inputs": _equal_inputs(mpc, {"bus": M["bus_in"], "gen": M["gen_in"], "branch": M["branch_in"],
                                             "baseMVA": o["baseMVA_in"]})}
    if shipped_case:
        checks["shipped_case_equal"] = {"case": f"MATPOWER data/{shipped_case}", "equal": o.get("shipped_equal") == "1"}
        if o.get("shipped_equal") != "1":
            raise RuntimeError(f"MATPOWER's own data/{shipped_case} differs from the shared arrays")
    bo, go = M["bus_out"], M["gen_out"]
    if not np.array_equal(bo[:, BUS_I], mpc["bus"][:, BUS_I]) or not np.array_equal(go[:, GEN_BUS],
                                                                                    mpc["gen"][:, GEN_BUS]):
        raise RuntimeError("runpf results are not in the input bus / generator order")
    if o["success"] != "1":
        raise RuntimeError(f"MATPOWER runpf did not converge (success {o['success']}, normF {o['normF']})")
    sol = {"Vm": bo[:, VM], "Va_deg": bo[:, VA], "Pg": go[:, PG], "Qg": go[:, QG]}
    setting = {"pf.tol": float(o["pf_tol"]), "pf.alg": o["pf_alg"], "pf.enforce_q_lims": int(o["pf_enforce_q_lims"]),
               "pf.nr.max_it": int(o["pf_nr_max_it"]), "success": int(o["success"]),
               "iterations": int(o["iterations"]), "achieved_mismatch_pu": float(o["normF"]),
               "call": f"runpf(loadcase(<shared arrays as case file, %.17g>), mpoption('pf.alg','NR','pf.tol',"
                       f"{float(pf_tol)!r},'pf.enforce_q_lims',0))"}
    code = {"version": o["mpver"], "octave": o["octave"], "root": str(root),
            "pip_matpower": _dist_version("matpower"), "executable": sys.executable,
            "note": "Octave and MATPOWER run from this interpreter's env (ai4r-ies-core)"}
    shutil.rmtree(wd, ignore_errors=True)
    return sol, setting, code, checks, logs


def _dist_version(name):
    import importlib.metadata as md
    try:
        return md.version(name)
    except md.PackageNotFoundError:
        return None


def pandapower_residual(net):
    """pandapower's own power mismatch (infinity norm, p.u. on sn_mva) at its returned solution, from its internal
    ppci (Ybus, Sbus, V, pv, pq), or None when the internals are not available."""
    try:
        ppci = net._ppc
        internal = ppci.get("internal") or {}
        V, Sb, Y = np.asarray(internal["V"]), np.asarray(internal["Sbus"]), internal["Ybus"]
        pv, pq = np.asarray(internal["pv"], int), np.asarray(internal["pq"], int)
        mis = V * np.conj(Y @ V) - Sb
        pvpq = np.r_[pv, pq]
        F = np.r_[mis[pvpq].real, mis[pq].imag]
        return float(np.max(np.abs(F))) if F.size else 0.0
    except Exception:  # noqa: BLE001 - optional diagnostics of a third-party object
        return None


def power_bound(S, abs_bound: float = PP_POWER_ABS) -> float:
    """The reporting bound of one element (MW for P, Mvar for Q): abs_bound plus PP_POWER_ULPS ulp of max(1, |S|)."""
    return float(abs_bound) + PP_POWER_ULPS * np.finfo(float).eps * max(1.0, abs(S))


def reported_power_deviation(V, Ybus, base_mva, pd, qd, elements, abs_bound: float = PP_POWER_ABS,
                             tol_mw: float | None = None) -> dict:
    """Compare reported generator powers with a power-flow solution's own state (pure numpy).

    V (complex, per bus), Ybus (complex, numpy or scipy sparse, bus shunts Gs + j Bs included as in MATPOWER /
    pandapower), base_mva, pd / qd (MW / Mvar of the loads at each bus); elements [(kind, index, bus row, P reported,
    Q reported[, P set point])], at most one per bus. The element's internal power is S = V_b conj((Ybus V)_b) *
    base_mva + Pd_b + j Qd_b (the bus's whole injection plus its load: the generation at the bus).
      - Q of every element and P of an element without a set point (the slack, an ext_grid): |reported - internal|
        <= power_bound(S) (absolute, PP_POWER_ABS + PP_POWER_ULPS ulp of |S|);
      - P of an element with a set point (a PV generator, whose P the solver does not change): |reported - set point|
        <= power_bound(S); its internal P differs from the set point by the solver's own bus P mismatch, which is
        recorded (dev_p_internal_MW) and, when tol_mw (tolerance_mva * baseMVA, MW) is given, must be <= tol_mw +
        power_bound(S) (a solution pandapower accepts as converged always meets it).
    Returns {ok, n_checked, max_abs_dev, max_ratio, worst, rows, bound}; ratio = deviation / its bound."""
    V = np.asarray(V, complex)
    I = Ybus @ V
    Sb = V * np.conj(np.asarray(I).ravel()) * float(base_mva)
    pd, qd = np.asarray(pd, float), np.asarray(qd, float)
    rows, seen = [], set()
    max_dev, max_ratio, worst = 0.0, 0.0, None
    for el in elements:
        kind, idx, b, p_rep, q_rep = el[:5]
        p_set = el[5] if len(el) > 5 else None
        b = int(b)
        if b in seen:
            raise RuntimeError(f"two generating elements at internal bus {b}: the reported powers cannot be checked")
        seen.add(b)
        S = complex(Sb[b].real + pd[b], Sb[b].imag + qd[b])
        bound = power_bound(S, abs_bound)
        dq = abs(float(q_rep) - S.imag)
        row = {"element": f"{kind}{idx}", "bus_row": b, "p_reported_MW": float(p_rep), "q_reported_Mvar": float(q_rep),
               "p_internal_MW": S.real, "q_internal_Mvar": S.imag, "dev_q_Mvar": dq, "bound": bound}
        if p_set is None:
            dp = abs(float(p_rep) - S.real)
            row.update(p_compared_with="internal", dev_p_MW=dp)
            ratio = max(dp, dq) / bound
        else:
            dp = abs(float(p_rep) - float(p_set))
            dpi = abs(S.real - float(p_set))
            row.update(p_compared_with="set point", p_set_MW=float(p_set), dev_p_MW=dp, dev_p_internal_MW=dpi)
            ratio = max(dp, dq) / bound
            if tol_mw is not None:
                row["p_internal_bound_MW"] = float(tol_mw) + bound
                ratio = max(ratio, dpi / row["p_internal_bound_MW"])
        row["ratio"] = ratio
        rows.append(row)
        if not math.isfinite(ratio) or ratio > max_ratio or worst is None:
            max_ratio = ratio if math.isfinite(ratio) else math.inf
            worst = row["element"]
        max_dev = max(max_dev, dp, dq) if math.isfinite(dp) and math.isfinite(dq) else math.inf
    return {"ok": bool(rows) and math.isfinite(max_ratio) and max_ratio <= 1.0, "n_checked": len(rows),
            "max_abs_dev": max_dev, "max_ratio": max_ratio, "worst": worst, "rows": rows,
            "bound": f"|reported - internal| (Q of every element, P of the slack) and |reported - set point| (P of a "
                     f"PV generator) <= {float(abs_bound):g} + {PP_POWER_ULPS} eps max(1, |S_internal|) in MW / Mvar, "
                     "S_internal = V conj(Ybus V) * baseMVA + Pd + j Qd at the element's bus (pandapower's own "
                     "internal arrays); a PV generator's internal P within tolerance_mva * baseMVA of its set point"
                     + ("" if tol_mw is None else f" ({float(tol_mw):g} MW)")}


def _cell(tab, idx, col, default):
    """tab.at[idx, col] of a pandapower element table, or default when the table has no such column."""
    try:
        v = tab.at[idx, col]
    except (KeyError, IndexError):
        return default
    return default if v is None or (isinstance(v, float) and math.isnan(v)) else v


def pandapower_power_check(net, abs_bound: float = PP_POWER_ABS, tol_mva: float | None = None) -> dict:
    """reported_power_deviation of every ext_grid and gen of a solved pandapower net against pandapower's own internal
    solution (net._ppc['internal']: V, Ybus, bus PD / QD in MW / Mvar, baseMVA; the bus lookup net._pd2ppc_lookups):
    the generator Q and slack P that pandapower reports must be the ones its state gives, and a gen's reported P its
    set point p_mw * scaling (pandapower's PG; xval 1.3.1). tol_mva: the runpp tolerance (p.u. on baseMVA), for the
    bound of a gen's internal P mismatch."""
    it = net._ppc["internal"]
    bus = np.asarray(it["bus"], float)
    n = bus.shape[0]
    if [int(x) for x in bus[:, BUS_I]] != list(range(n)):
        raise RuntimeError("pandapower's internal bus numbering is not consecutive: the reported powers cannot be "
                           "mapped to its internal state")
    look = np.asarray(net._pd2ppc_lookups["bus"])
    base = float(it["baseMVA"])
    els = []
    for kind, tab, res in (("ext_grid", net.ext_grid, net.res_ext_grid), ("gen", net.gen, net.res_gen)):
        for idx in tab.index:
            if not bool(tab.at[idx, "in_service"]):
                continue
            b = int(look[int(tab.at[idx, "bus"])])
            if not 0 <= b < n:
                raise RuntimeError(f"{kind} {idx}: bus {tab.at[idx, 'bus']} has no internal bus")
            el = (kind, int(idx), b, float(res.at[idx, "p_mw"]), float(res.at[idx, "q_mvar"]))
            if kind == "gen" and not bool(_cell(tab, idx, "slack", False)):    # a slack gen's P is computed
                el += (float(tab.at[idx, "p_mw"]) * float(_cell(tab, idx, "scaling", 1.0)),)
            els.append(el)
    tol_mw = None if tol_mva is None else float(tol_mva) * base
    out = reported_power_deviation(it["V"], it["Ybus"], base, bus[:, 2], bus[:, 3], els, abs_bound, tol_mw)
    out["source"] = ("pandapower net._ppc['internal'] V, Ybus, bus PD/QD, baseMVA; res_ext_grid / res_gen p_mw, q_mvar; "
                     "gen p_mw * scaling")
    return out


def pandapower_solve(mpc, tol_mva: float = PANDAPOWER_TOL_MVA) -> tuple:
    """pandapower runpp (pandapower: tolerance_mva = 1e-12 MVA, i.e. the infinity norm of its p.u. mismatch < 1e-12
    on sn_mva = baseMVA, pandapower/pypower/newtonpf.py: tolerance_mva is compared with the per-unit mismatch, so the
    floor of external_tight_floor is tolerance_mva = tol_eff) on the shared arrays through pandapower's from_ppc; NR,
    no Q limits, voltage angles on, transformers in the pi model (MATPOWER's branch model)."""
    import pandapower as pp
    try:
        from pandapower.converter import from_ppc
    except ImportError:
        from pandapower.converter.pypower import from_ppc
    nb = mpc["bus"].shape[0]
    nums = [int(b) for b in mpc["bus"][:, BUS_I]]
    remap = {n: i + 1 for i, n in enumerate(nums)}
    ppc = {"version": "2", "baseMVA": float(mpc["baseMVA"]), "bus": mpc["bus"].copy(), "gen": mpc["gen"].copy(),
           "branch": mpc["branch"].copy()}
    ppc["bus"][:, BUS_I] = np.arange(1, nb + 1)
    ppc["gen"][:, GEN_BUS] = [remap[int(b)] for b in ppc["gen"][:, GEN_BUS]]
    ppc["branch"][:, 0] = [remap[int(b)] for b in ppc["branch"][:, 0]]
    ppc["branch"][:, 1] = [remap[int(b)] for b in ppc["branch"][:, 1]]
    net = from_ppc(ppc, f_hz=50, validate_conversion=False)
    kw = dict(algorithm="nr", calculate_voltage_angles=True, init="dc", tolerance_mva=float(tol_mva),
              max_iteration=50, enforce_q_lims=False, trafo_model="pi", voltage_depend_loads=False)
    pp.runpp(net, **kw)
    if not net.converged:
        raise RuntimeError("pandapower runpp did not converge")
    by_number = set(net.bus.index.tolist()) == set(range(1, nb + 1))
    order = list(range(1, nb + 1)) if by_number else list(range(nb))
    row_of = (lambda b: int(b) - 1) if by_number else (lambda b: int(b))
    vm = net.res_bus.loc[order, "vm_pu"].to_numpy(float)
    va = net.res_bus.loc[order, "va_degree"].to_numpy(float)
    ng = mpc["gen"].shape[0]
    pg, qg = np.full(ng, np.nan), np.full(ng, np.nan)
    gen_row_at = {}
    for i in range(ng):
        if mpc["gen"][i, GEN_STATUS] > 0:
            b = remap[int(mpc["gen"][i, GEN_BUS])] - 1
            if b in gen_row_at:
                raise RuntimeError("two in-service generators at one bus: pandapower mapping not unique")
            gen_row_at[b] = i
    for idx, g in net.ext_grid.iterrows():
        i = gen_row_at[row_of(g.bus)]
        pg[i] = float(net.res_ext_grid.at[idx, "p_mw"])
        qg[i] = float(net.res_ext_grid.at[idx, "q_mvar"])
    for idx, g in net.gen.iterrows():
        i = gen_row_at[row_of(g.bus)]
        pg[i] = float(net.res_gen.at[idx, "p_mw"])
        qg[i] = float(net.res_gen.at[idx, "q_mvar"])
    sets = element_sets(mpc)
    missing = [i for i in sets["slack"] + sets["pv"] if not (math.isfinite(pg[i]) and math.isfinite(qg[i]))]
    if missing:
        raise RuntimeError(f"pandapower has no result for generator rows {missing}")
    sol = {"Vm": vm, "Va_deg": va, "Pg": pg, "Qg": qg}
    ppci = getattr(net, "_ppc", None) or {}
    setting = {"tolerance_mva": kw["tolerance_mva"], "algorithm": kw["algorithm"], "init": kw["init"],
               "max_iteration": kw["max_iteration"], "enforce_q_lims": kw["enforce_q_lims"],
               "trafo_model": kw["trafo_model"], "calculate_voltage_angles": True, "voltage_depend_loads": False,
               "converged": bool(net.converged), "iterations": int(ppci.get("iterations", -1)),
               "sn_mva": float(net.sn_mva), "n_ext_grid": len(net.ext_grid), "n_gen": len(net.gen),
               "n_sgen": len(net.sgen), "n_line": len(net.line), "n_trafo": len(net.trafo),
               "achieved_mismatch_pu": pandapower_residual(net),
               "call": f"from_ppc(shared arrays, f_hz=50); runpp(algorithm='nr', tolerance_mva={float(tol_mva)!r}, "
                       "trafo_model='pi', enforce_q_lims=False, calculate_voltage_angles=True, init='dc', "
                       "max_iteration=50)"}
    if len(net.sgen):
        raise RuntimeError("from_ppc created static generators: a generator sits at a PQ bus")
    chk = pandapower_power_check(net, tol_mva=float(tol_mva))   # xval 1.3.1: reported P / Q are its own state
    setting["reported_power_check"] = {k: chk[k] for k in ("ok", "n_checked", "max_abs_dev", "max_ratio", "worst",
                                                            "bound")}
    if not chk["ok"]:
        log = {"name": "pandapower_power_check.txt", "data": json.dumps(chk, indent=1, default=str)}
        raise _failed(RuntimeError(f"pandapower's reported generator powers differ from its own internal solution: "
                                   f"max ratio {chk['max_ratio']:.3g} of the bound at {chk['worst']} ({chk['bound']})"),
                      [log])
    code = {"version": pp.__version__, "executable": sys.executable}
    return sol, setting, code, {}, []


def indep_python() -> str:
    p = os.environ.get(INDEP_PYTHON_ENV) or str(Path.home() / "miniforge3" / "envs" / "ai4r-ies-indep" / "bin" /
                                                "python")
    if not Path(p).is_file():
        raise FileNotFoundError(f"python of the independent-NR env not found: {p} (set {INDEP_PYTHON_ENV})")
    return p


def indep_solve(mpc, tol: float = INDEP_TOL) -> tuple:
    """ANDES PFlow (independent_nr; ANDES does not derive from MATPOWER, policy lineage) in its own env, through
    xval/drivers/elec_andes_worker.py (stdlib + numpy + andes, run with python -I); PFlow.tol = tol (tol_eff under
    external_tight_floor)."""
    py = indep_python()
    wd = _workdir("andes")
    inp, outp = wd / "in.json", wd / "out.json"
    inp.write_text(json.dumps(mpc_json(mpc)), encoding="utf-8")
    worker = REPO / "xval" / "drivers" / "elec_andes_worker.py"
    p = subprocess.run([py, "-I", str(worker), str(inp), str(outp), str(wd), repr(float(tol))], cwd=wd,
                       capture_output=True, timeout=1800)
    logs = [{"name": "andes_worker_output.txt", "data": p.stdout + b"\n--- stderr ---\n" + p.stderr}]
    for f in sorted(wd.glob("*.log")) + sorted(wd.glob("*.txt")):
        logs.append({"name": f"andes_{f.name}", "data": f.read_bytes()})
    if p.returncode != 0 or not outp.is_file():
        raise _failed(RuntimeError(f"ANDES worker failed ({p.returncode}): "
                                   f"{p.stderr.decode('utf-8', 'replace')[-2500:]}"), logs)
    o = json.loads(outp.read_text(encoding="utf-8"))
    bad = sorted(k for k, v in o["input_checks"].items() if not v)
    if bad:
        raise _failed(RuntimeError(f"ANDES does not hold the shared arrays: checks {bad} failed"), logs)
    checks = {"inputs": o["input_checks"]}
    if not o["converged"]:
        raise _failed(RuntimeError(f"ANDES PFlow did not converge: {o.get('message')}"), logs)
    sol = {"Vm": o["Vm"], "Va_deg": o["Va_deg"], "Pg": o["Pg"], "Qg": o["Qg"]}
    setting = dict(o["setting"])
    code = dict(o["code"])
    code["worker_sha256"] = _sha256_file(worker)
    code["python"] = py
    code["env"] = _env_identity(py)
    checks["andes_model_counts"] = o.get("counts")
    code["executable"] = py
    shutil.rmtree(wd, ignore_errors=True)
    return sol, setting, code, checks, logs


def _env_identity(py: str) -> dict:
    pre = Path(py).resolve().parent.parent
    out = {"prefix": str(pre), "name": pre.name}
    try:
        fr = subprocess.run([py, "-I", "-m", "pip", "freeze", "--all"], capture_output=True, timeout=300).stdout
        out["pip_freeze_sha256"] = hashlib.sha256(fr).hexdigest()
        out["pip_freeze_lines"] = len([x for x in fr.decode().splitlines() if x.strip()])
    except (OSError, subprocess.SubprocessError) as e:
        out["pip_freeze_error"] = repr(e)
    conda = shutil.which("conda") or os.environ.get("CONDA_EXE")
    if conda and (pre / "conda-meta").is_dir():
        try:
            ex = subprocess.run([conda, "list", "--explicit", "-p", str(pre)], capture_output=True, timeout=300).stdout
            out["conda_list_explicit_sha256"] = hashlib.sha256(ex).hexdigest()
        except (OSError, subprocess.SubprocessError) as e:
            out["conda_list_error"] = repr(e)
    return out


SOLVERS = {"matpower": matpower_solve, "pandapower": pandapower_solve, "indep": indep_solve}
SHIPPED = {"case9": "case9.m", "case118": "case118.m"}


# =============================================================================== compute functions
def compute_fn(gate_id: str):
    """The no-argument compute function of one gate for xval.run_gate."""
    case, side = GATES[gate_id]

    def compute():
        import xval
        mpc = LOADERS[case]()
        eng_floor, ext_floor = floor_mode(gate_id)
        fl = electric_floor(mpc) if (eng_floor or ext_floor) else None
        sol_e, set_e = engine_solve(mpc, fl if eng_floor else None)
        settings = {"iescore_electric_tight_floor" if eng_floor else "iescore_electric_tight": set_e}
        logs = []
        codes, extra = {}, {"case": case, "side": side, "n_bus": int(mpc["bus"].shape[0]),
                            "n_gen": int(mpc["gen"].shape[0]), "n_branch": int(mpc["branch"].shape[0]),
                            "mpc_sha256": mpc_digest(mpc)}
        if fl is not None:
            extra["floor"] = {k: fl[k] for k in ("S_el", "c", "eps", "tol_eff", "S_basis", "baseMVA")}
        eng = quantities(mpc, sol_e)
        lab = labels(mpc)
        if side == "published":
            ans = barry_answer()
            ref = {"el_slack_P_MW": [ans]}
            eng = {"el_slack_P_MW": eng["el_slack_P_MW"]}
            lab = {"el_slack_P_MW": lab["el_slack_P_MW"]}
            extra["answer"] = {"file": BARRY_FILE, "anchor": "Fig. 12(a) bar label, electric_sources bus ix"}
        else:
            if side == "matpower":
                sol_r, set_r, code_r, checks, lg = matpower_solve(mpc, SHIPPED.get(case),
                                                                  pf_tol=fl["tol_eff"] if ext_floor else MATPOWER_PF_TOL)
                codes["matpower"] = code_r
                achieved, conv = set_r.get("achieved_mismatch_pu"), set_r.get("success") == 1
            elif side == "pandapower":
                sol_r, set_r, code_r, checks, lg = pandapower_solve(
                    mpc, tol_mva=fl["tol_eff"] if ext_floor else PANDAPOWER_TOL_MVA)   # its p.u. mismatch (D3)
                codes["pandapower"] = code_r
                achieved, conv = set_r.get("achieved_mismatch_pu"), set_r.get("converged")
            else:
                sol_r, set_r, code_r, checks, lg = indep_solve(mpc, tol=fl["tol_eff"] if ext_floor else INDEP_TOL)
                codes["andes"] = code_r
                achieved, conv = set_r.get("achieved_mismatch_pu"), True       # indep_solve raises when not converged
            logs += lg
            settings[SIDE_SETTING[side]] = set_r
            if ext_floor:
                from xval import floor as flm
                code_name = {"matpower": "matpower", "pandapower": "pandapower", "indep": "independent_nr"}[side]
                settings["external_tight_floor"] = {"codes": {code_name: flm.external_entry(
                    code_name, fl["S_el"], "S_el", achieved, conv, baseMVA=fl["baseMVA"],
                    measure="the code's own power mismatch (infinity norm, p.u. on the case base) at its solution")}}
            extra["input_checks"] = checks
            ref = quantities(mpc, sol_r)
        return xval.Result(engine=eng, reference=ref, states=[mpc["state"]], settings=settings, codes=codes,
                           shared_inputs=shared_inputs(mpc), elements=lab, extra=extra, logs=logs,
                           notes=f"ELEC: {gate_id} on the shared MATPOWER arrays of {case} (xval/gates/elec.py)")

    compute.__qualname__ = f"elec.compute[{gate_id}]"
    return compute
