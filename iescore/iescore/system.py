"""Multi-energy case container and the coupled solve (cold -> heat -> CCHP -> electricity -> P2G -> gas).

Coupling chain of the IES134 Demo control (MAIN.m:7-551), generalised to device tables:
  1. cold network: loads minus EC cooling; the CCHP unit supplies the cold slack, C = slack cooling;
  2. heat network: loads minus EB/TS/GB heat at their nodes, fixed sources (HS2) and the CCHP heat set
     point at the CCHP node; the slack (HS1) closes the balance;
  3. CCHP algebra: Q_C = C/COP, Q_H = H/eta_H, Q_W = Q_C + Q_H, Q_T = Q_W/eta_Q, E = eta_E Q_T,
     G = 1000 Q_T / LHV  (COP 1.2, eta_H 0.9, eta_Q 0.5, eta_E 0.4, LHV 9.97 kWh/m3);
  4. electricity: CCHP E at its generator, EB/EC electric inputs and the P2G input as bus loads;
  5. P2G: G = 1000 eta P / LHV (eta 0.56) at its gas node;
  6. gas: loads plus CCHP and GB gas, supplies plus P2G gas; GS1 (slack) closes the balance.
Under the Demo control the chain is acyclic and one pass is exact (DI-28).  Control modes that feed a
network state back into a set point are solved with an outer fixed-point loop (``dc_ebm_local``).
"""
from __future__ import annotations

import copy
import time
from dataclasses import dataclass, field
from typing import List, Optional

import numpy as np

from .electric import PD, PG, ElectricNet, ElectricOptions, ElectricResult, solve_power_flow
from .gas import GasNet, GasOptions, GasResult, solve_gas
from .profiles import Profile, ProfileRequirementError, get_profile, profile_conflicts
from .identity import case_identity
from .thermal import ThermalNet, ThermalOptions, ThermalResult, solve_thermal

__all__ = ["CCHP", "P2G", "EB", "GB", "TS", "EC", "Devices", "Control", "MultiEnergyCase", "SolveOptions",
           "SystemResult", "solve_system", "cchp_algebra"]


# ----------------------------------------------------------------------------------- devices
@dataclass
class CCHP:
    gen_row: int                      # row of the electric generator table
    gas_node: int                     # 0-based gas node index
    heat_node: Optional[int] = None   # 0-based heat node index (fixed heat output injected here)
    heat_MW: float = 0.0              # heat-led set point
    cold_slack: bool = True           # the unit supplies the cold network slack
    cold_MW: float = 0.0              # used when cold_slack is False
    COP: float = 1.2
    eta_H: float = 0.9
    eta_Q: float = 0.5
    eta_E: float = 0.4
    LHV: float = 9.97                 # kWh/m3
    name: str = "CCHP"


@dataclass
class P2G:
    bus: int                          # MATPOWER bus number
    gas_node: int
    P_MW: float
    eta: float = 0.56
    LHV: float = 9.97
    name: str = "P2G"


@dataclass
class EB:
    heat_node: int
    bus: int
    H_MW: float = 0.0
    E_MW: float = 0.0
    eta: float = 0.95                 # used only by the DC-EBM control modes
    cap_E_MW: float = np.inf
    name: str = "EB"


@dataclass
class GB:
    heat_node: int
    gas_node: int
    H_MW: float = 0.0
    G_m3h: float = 0.0
    name: str = "GB"


@dataclass
class TS:
    heat_node: int
    H_MW: float = 0.0                 # discharge +, charge -
    name: str = "TS"


@dataclass
class EC:
    cold_node: int
    bus: int
    C_MW: float = 0.0
    E_MW: float = 0.0
    name: str = "EC"


@dataclass
class Devices:
    cchp: List[CCHP] = field(default_factory=list)
    p2g: List[P2G] = field(default_factory=list)
    eb: List[EB] = field(default_factory=list)
    gb: List[GB] = field(default_factory=list)
    ts: List[TS] = field(default_factory=list)
    ec: List[EC] = field(default_factory=list)


@dataclass
class Control:
    """Control mode.  'demo' is the IES134 Demo control; the others are labelled derived controls.

    dc_ebm        electric boilers supply the marginal heat at the HS1 station: P_EB = max(HS1 - base, 0)/eta,
                  split by EB capacity (ies134_vsi report sec. 2.6); the heat solve is unchanged (one pass)
    dc_ebm_cap    as dc_ebm with each EB capped at its electric capacity
    dc_ebm_local  EB heat injected at the EB heat nodes, EB output chosen so that HS1 stays at ``hs1_base``
                  (capped); this feeds the heat state back into the set point -> outer loop
    """
    mode: str = "demo"
    hs1_base: Optional[float] = None  # MW
    max_outer: int = 50
    tol_MW: float = 1e-9


@dataclass
class MultiEnergyCase:
    name: str
    electric: Optional[ElectricNet] = None
    gas: Optional[GasNet] = None
    heat: Optional[ThermalNet] = None     # phi without device injections
    cold: Optional[ThermalNet] = None
    devices: Devices = field(default_factory=Devices)
    control: Control = field(default_factory=Control)
    meta: dict = field(default_factory=dict)
    gen_labels: list = field(default_factory=list)

    def copy(self) -> "MultiEnergyCase":
        return copy.deepcopy(self)


@dataclass
class SolveOptions:
    electric: ElectricOptions = field(default_factory=ElectricOptions)
    gas: GasOptions = field(default_factory=GasOptions)
    thermal: ThermalOptions = field(default_factory=ThermalOptions)
    thermal_solver: str = "decoupled"  # or an optional solver loaded on first use ('unified' = RQ-A M3, iescore.solvers)
    thermal_fallback: bool = True     # relaxation ladder of the decoupled heat/cold outer loop (False: plain M2)
    # a profile that contradicts case.meta['profile_requirements']: 'refuse' (ProfileRequirementError, a ValueError)
    # or 'flag' (solve anyway; flags['profile_mismatch'] lists the conflicts).  Cases without the block: no effect.
    profile_requirements: str = "refuse"


@dataclass
class SystemResult:
    case: MultiEnergyCase
    profile: Profile
    electric: Optional[ElectricResult]
    gas: Optional[GasResult]
    heat: Optional[ThermalResult]
    cold: Optional[ThermalResult]
    electric_net: Optional[ElectricNet]   # networks as solved (with coupling injections)
    gas_net: Optional[GasNet]
    heat_net: Optional[ThermalNet]
    cold_net: Optional[ThermalNet]
    coupling: dict
    flags: dict
    timing: dict
    converged: bool
    outer_iterations: int = 1
    identity: dict = field(default_factory=dict)          # iescore.identity.case_identity at solve time
    thermal_fallback: dict = field(default_factory=dict)  # per carrier: was the relaxation ladder used, level


def cchp_algebra(unit: CCHP, H: float, C: float) -> dict:
    QC = C / unit.COP
    QH = H / unit.eta_H
    QW = QC + QH
    QT = QW / unit.eta_Q
    E = QT * unit.eta_E
    G = QT * 1000.0 / unit.LHV
    return {"C": C, "H": H, "QC": QC, "QH": QH, "QW": QW, "QT": QT, "E": E, "G": G}


# ----------------------------------------------------------------------------------- solve
def _thermal_with_profile(net: ThermalNet, prof: Profile) -> ThermalNet:
    out = copy.deepcopy(net)
    out.mass_factor = prof.thermal_mass_factor
    out.load_return = prof.load_return
    out.sink_slack_Tr = prof.sink_slack_Tr
    return out


def _gas_with_profile(net: GasNet, prof: Profile) -> GasNet:
    out = copy.deepcopy(net)
    out.re_convention = prof.gas_re
    out.pressure_basis = prof.gas_pressure
    out.friction = prof.gas_friction
    out.P_atm = prof.P_atm
    return out


def solve_system(case: MultiEnergyCase, profile="legacy", opts: Optional[SolveOptions] = None,
                 warm: Optional[dict] = None) -> SystemResult:
    """Solve the coupled steady state of ``case`` under ``profile``.  ``warm`` may hold previous thermal
    states ({'heat': {...}, 'cold': {...}}) to start the thermal loops from.

    A case that states the profile conventions of its answers (``case.meta['profile_requirements']``, see
    :func:`iescore.profiles.requirement_problems`) is refused with :class:`iescore.profiles.ProfileRequirementError`
    (a ValueError naming every conflict) when ``profile`` contradicts them, unless
    ``opts.profile_requirements == 'flag'``: then it is solved and ``flags['profile_mismatch']`` lists the conflicts."""
    prof = get_profile(profile)
    opts = opts or SolveOptions()
    timing, flags, coupling = {}, {}, {}
    req = (case.meta or {}).get("profile_requirements")
    if req:
        if opts.profile_requirements not in ("refuse", "flag"):
            raise ValueError(f"SolveOptions.profile_requirements must be 'refuse' or 'flag', not {opts.profile_requirements!r}")
        conflicts = profile_conflicts(req, prof, (("heat", case.heat), ("cold", case.cold)))
        if conflicts and opts.profile_requirements == "refuse":
            raise ProfileRequirementError(
                f"case {case.name!r}: profile {prof.name!r} contradicts meta.profile_requirements: " + "; ".join(conflicts)
                + " (choose a profile that satisfies them, or SolveOptions(profile_requirements='flag'))")
        if conflicts:
            flags["profile_mismatch"] = conflicts
    ident = case_identity(case)
    ctrl = case.control
    dev = case.devices
    t_all = time.perf_counter()
    warm = warm or {}
    if ctrl.mode not in ("demo", "dc_ebm", "dc_ebm_cap", "dc_ebm_local"):
        raise ValueError(f"unknown control mode {ctrl.mode!r}")
    if ctrl.mode != "demo":
        if ctrl.hs1_base is None:
            raise ValueError(f"control {ctrl.mode} needs hs1_base (MW)")
        if not dev.eb:
            raise ValueError(f"control {ctrl.mode} needs electric boilers in the device table")
        flags["derived_control"] = f"{ctrl.mode} (labelled derived case, not the Demo control)"

    # 1) cold -------------------------------------------------------------------------------
    rc = cold_net = None
    C_cchp = 0.0
    if case.cold is not None:
        cold_net = _thermal_with_profile(case.cold, prof)
        for d in dev.ec:
            cold_net.phi[d.cold_node] -= d.C_MW
        t = time.perf_counter()
        rc = solve_thermal(cold_net, opts.thermal, opts.thermal_solver, warm.get("cold"), fallback=opts.thermal_fallback)
        timing["cold_s"] = time.perf_counter() - t
        C_cchp = rc.slack_exact
    # 2) heat (outer loop only for dc_ebm_local) --------------------------------------------
    rh = heat_net = None
    eb_heat_local = np.zeros(len(dev.eb))
    eb_elec = np.array([d.E_MW for d in dev.eb], float)
    outer = 1
    heat_ladders = []
    control_converged = True
    saturated = False
    if case.heat is not None:
        base_heat = _thermal_with_profile(case.heat, prof)
        t = time.perf_counter()
        hwarm = warm.get("heat")
        total_cap = sum(min(d.cap_E_MW, 1e300) * d.eta for d in dev.eb) if ctrl.mode == "dc_ebm_local" else 0.0
        for outer in range(1, (ctrl.max_outer if ctrl.mode == "dc_ebm_local" else 1) + 1):
            heat_net = copy.deepcopy(base_heat)
            for d in dev.eb:
                heat_net.phi[d.heat_node] -= d.H_MW
            for k, d in enumerate(dev.eb):
                heat_net.phi[d.heat_node] -= eb_heat_local[k]
            for d in dev.ts:
                heat_net.phi[d.heat_node] -= d.H_MW
            for d in dev.gb:
                heat_net.phi[d.heat_node] -= d.H_MW
            for u in dev.cchp:
                if u.heat_node is not None:
                    heat_net.phi[u.heat_node] -= u.heat_MW
            rh = solve_thermal(heat_net, opts.thermal, opts.thermal_solver, hwarm, fallback=opts.thermal_fallback)
            heat_ladders.append(rh.ladder)
            hwarm = {"m": rh.m, "p": rh.p, "Ts": rh.Ts, "Tr": rh.Tr}
            if ctrl.mode != "dc_ebm_local":
                break
            if not rh.converged:
                control_converged = False
                flags["outer_loop"] = f"dc_ebm_local: heat solve failed in outer iteration {outer}"
                break
            # EB heat needed so that the slack stays at hs1_base, split by capacity, capped
            need = float(np.sum(eb_heat_local) + rh.slack_exact - ctrl.hs1_base)
            saturated = need > total_cap
            new_total = min(max(need, 0.0), total_cap)
            caps = np.array([d.cap_E_MW * d.eta for d in dev.eb], float)
            new = _split_capped(new_total, caps)
            change = float(np.max(np.abs(new - eb_heat_local)))
            eb_heat_local = new
            if change <= ctrl.tol_MW:
                break
        else:
            control_converged = False
            flags["outer_loop"] = f"dc_ebm_local outer loop reached {ctrl.max_outer} iterations"
        timing["heat_s"] = time.perf_counter() - t
    # control-mode electric inputs of the electric boilers
    if ctrl.mode in ("dc_ebm", "dc_ebm_cap") and rh is not None:
        dH = max(rh.slack_exact - ctrl.hs1_base, 0.0)
        caps = np.array([d.cap_E_MW if ctrl.mode == "dc_ebm_cap" else np.inf for d in dev.eb], float)
        share = _split_capped(1.0, np.array([d.cap_E_MW for d in dev.eb], float))    # capacity shares (2:1)
        pe = np.array([dH / d.eta for d in dev.eb]) * share                          # uncapped EB electric input
        used = np.minimum(pe, caps)
        eta = np.array([d.eta for d in dev.eb])
        eb_elec = used + np.array([d.E_MW for d in dev.eb])
        coupling["dc_ebm"] = {"dHS1_MW": dH, "P_EB_uncapped_MW": float(pe.sum()), "P_EB_MW": eb_elec.tolist(),
                              "saturated": bool(np.any(pe > caps)),
                              "HS1_boiler_MW": rh.slack_exact - float(used @ eta)}   # boiler share of the slack heat
    elif ctrl.mode == "dc_ebm_local":
        eb_elec = np.array([d.E_MW for d in dev.eb]) + np.array([h / d.eta for h, d in zip(eb_heat_local, dev.eb)])
        hs1 = rh.slack_exact if rh else None
        coupling["dc_ebm_local"] = {"EB_heat_MW": eb_heat_local.tolist(), "P_EB_MW": eb_elec.tolist(),
                                    "outer_iterations": outer, "converged": bool(control_converged),
                                    "saturated": bool(saturated), "HS1_MW": hs1,
                                    "HS1_minus_base_MW": (hs1 - ctrl.hs1_base) if hs1 is not None else None}
        if saturated:
            flags["control_saturated"] = ("dc_ebm_local: EB capacity exhausted, HS1 stays above hs1_base by "
                                          f"{hs1 - ctrl.hs1_base:.6g} MW")
    # 3) CCHP algebra -----------------------------------------------------------------------
    cchp_out = []
    for u in dev.cchp:
        C = C_cchp if u.cold_slack else u.cold_MW
        cchp_out.append(cchp_algebra(u, u.heat_MW, C))
    coupling["cchp"] = cchp_out
    # 4) electricity ------------------------------------------------------------------------
    re = enet = None
    if case.electric is not None:
        enet = case.electric.copy()
        idx = enet.bus_index()
        for u, c in zip(dev.cchp, cchp_out):
            enet.gen[u.gen_row, PG] = c["E"]
        for d, pe in zip(dev.eb, eb_elec):
            enet.bus[idx[d.bus], PD] += pe
        for d in dev.ec:
            enet.bus[idx[d.bus], PD] += d.E_MW
        for d in dev.p2g:
            enet.bus[idx[d.bus], PD] += d.P_MW
        t = time.perf_counter()
        re = solve_power_flow(enet, opts.electric)
        timing["electric_s"] = time.perf_counter() - t
    # 5) P2G --------------------------------------------------------------------------------
    p2g_out = [{"P_MW": d.P_MW, "G_m3h": d.P_MW * 1000.0 * d.eta / d.LHV} for d in dev.p2g]
    coupling["p2g"] = p2g_out
    # 6) gas --------------------------------------------------------------------------------
    rg = gnet = None
    if case.gas is not None:
        gnet = _gas_with_profile(case.gas, prof)
        for u, c in zip(dev.cchp, cchp_out):
            gnet.load[u.gas_node] += c["G"]
        for d in dev.gb:
            gnet.load[d.gas_node] += d.G_m3h
        for d, o in zip(dev.p2g, p2g_out):
            gnet.supply[d.gas_node] += o["G_m3h"]
        t = time.perf_counter()
        rg = solve_gas(gnet, opts.gas)
        timing["gas_s"] = time.perf_counter() - t
    timing["total_s"] = time.perf_counter() - t_all
    conv = {k: (r.converged if r is not None else None) for k, r in
            (("electric", re), ("gas", rg), ("heat", rh), ("cold", rc))}
    if ctrl.mode == "dc_ebm_local":
        conv["control"] = bool(control_converged)
    flags["converged"] = conv
    fallback = {}
    for name, r, lads in (("cold", rc, [rc.ladder] if rc is not None else []), ("heat", rh, heat_ladders)):
        if r is None:
            continue
        fallback[name] = _fallback_record(lads)
    if any(v.get("used") for v in fallback.values()):
        flags["thermal_fallback_used"] = {k: v["level"] for k, v in fallback.items() if v.get("used")}
    for name, r in (("heat", rh), ("cold", rc)):
        if r is not None:
            for key in ("dispatch_invalid", "load_supply_below_outlet", "outer_fallback", "fixed_return_at_nonleaf_load",
                        "source_with_supply_inflow", "friction", "slack_supply_inflow"):   # the last two: opt-in models only
                if key in r.flags:
                    flags[f"{name}_{key}"] = r.flags[key]
            if r.flags.get("pruned_nodes"):
                flags[f"{name}_MH1_pruned_nodes"] = len(r.flags["pruned_nodes"])
            if r.sink_slack:
                flags[f"{name}_sink_slack"] = True
    if re is not None and re.ref_qlim_violation:
        flags["electric_ref_q_limit_violation"] = re.ref_qlim_violation
    ok = all(v for v in conv.values() if v is not None)
    return SystemResult(case=case, profile=prof, electric=re, gas=rg, heat=rh, cold=rc, electric_net=enet,
                        gas_net=gnet, heat_net=heat_net, cold_net=cold_net, coupling=coupling, flags=flags,
                        timing=timing, converged=bool(ok), outer_iterations=int(outer), identity=ident,
                        thermal_fallback=fallback)


def _fallback_record(ladders: list) -> dict:
    """Explicit ladder record of one carrier, aggregated over ALL its heat/cold solves (one under the Demo
    control, several under dc_ebm_local):

      used / level                 the ladder was used in any solve / highest level used (None: some solve
                                   failed at every level)
      first_attempt_converged      the requested strategy converged in EVERY solve (any failure counts)
      n_first_attempt_failed       number of solves whose requested strategy failed
      first_attempt_outer_iterations  outer iterations of the requested strategy, summed over the solves
      first_attempt_message        message of the first failed requested attempt (else of the last solve)
      n_solves, n_solves_with_ladder, n_attempts, outer_iterations_total, last_solve_level
    A Reynolds-dependent friction law is solved by a Picard loop of inner solves (iescore.thermal.solve_thermal); its
    record aggregates them ('picard_inner'), and the first_attempt_* fields then count the requested attempt of EVERY
    inner solve (the attempts tagged picard_attempt 0)."""
    if not ladders:
        return {}
    last = ladders[-1]
    firsts = []
    for lad in ladders:
        att = lad.get("attempts") or [{}]
        if "picard_inner" in lad:
            firsts.extend(a for a in att if a.get("picard_attempt") == 0)
        else:
            firsts.append(att[0])
    failed_first = [f for f in firsts if not f.get("converged")]
    levels = [lad.get("level") for lad in ladders]
    any_failed = any(x is None for x in levels)
    mx = max((x for x in levels if x is not None), default=0)
    top = next((lad for lad in ladders if lad.get("level") is None), None) if any_failed else \
        next(lad for lad in ladders if (lad.get("level") or 0) == mx)
    return {"applicable": bool(last.get("applicable")), "enabled": bool(last.get("enabled")),
            "used": any(bool(lad.get("used")) for lad in ladders), "level": None if any_failed else mx,
            "strategy": top.get("strategy"),
            "n_attempts": sum(int(lad.get("n_attempts", 1)) for lad in ladders),
            "outer_iterations_total": sum(int(lad.get("outer_iterations_total", 0)) for lad in ladders),
            "first_attempt_converged": not failed_first,
            "n_first_attempt_failed": len(failed_first),
            "first_attempt_outer_iterations": sum(int(f.get("outer_iterations") or 0) for f in firsts),
            "first_attempt_message": (failed_first[0] if failed_first else firsts[-1]).get("message", ""),
            "n_solves": len(ladders), "n_solves_with_ladder": sum(1 for lad in ladders if lad.get("used")),
            "max_level": mx, "any_level_failed": any_failed, "last_solve_level": last.get("level")}


def _split_capped(total: float, caps: np.ndarray) -> np.ndarray:
    """Split ``total`` in proportion to ``caps`` (finite) or equally, without exceeding any cap."""
    caps = np.asarray(caps, float)
    if np.all(np.isfinite(caps)) and caps.sum() > 0:
        return np.minimum(total * caps / caps.sum(), caps)
    return np.full(caps.size, total / max(caps.size, 1))
