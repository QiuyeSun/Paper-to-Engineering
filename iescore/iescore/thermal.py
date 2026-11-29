"""District heating / cooling network: hydraulic-thermal steady state (Liu et al., Applied Energy 162, 2016).

Model (per network; flows m in kg/s, signed in the data orientation of each pipe; temperatures in deg C;
theta = T - Ta):
  continuity        sum_in m - sum_out m = q_i                      (every non-slack node; q_i = withdrawal)
  pipe law          p_from - p_to = K_k m_k |m_k|,  K = (1 + alpha) 8 lambda L / (pi^2 rho D^5),
                    lambda = 0.11 (k/D)^0.25  (rough-pipe Altshul limit, as the legacy Demo; the default
                    ``friction='shifrinson'``).  Opt-in laws (``ThermalNet.friction``): 'colebrook' and
                    'swamee_jain' (Darcy lambda(Re, k/D), Re = 4|m|/(rho pi D nu), laminar/transition rule
                    and Re floor of :mod:`iescore.friction`; K = (1 + alpha) 8 lambda(Re) L / (pi^2 rho D^5),
                    i.e. (1 + alpha) multiplies K exactly as for the default law) and 'fixed_K' (K given per
                    pipe in ``K_fixed``, Pa/(kg/s)^2, used as given: alpha is NOT applied).  The flow-dependent
                    laws are solved by an outer Picard loop on K around any registered solver
                    (:func:`solve_thermal`)
  temperature drop  theta_end = theta_start exp(-U pi D L / (cp |m| c)), c = 1 (exact) or 3.6*0.278
                    (the legacy t/h -> kg/s factor 0.278, DI-23)
  supply mixing     (sum_in |m| + inj_i) theta_i = sum_in |m| theta_end + inj_i theta_set
                    inj_i = -q_i > 0 at a fixed-power source (its own water enters at Ts_set), 0 elsewhere
  return mixing     the same on the reversed flows; a load node either fixes Tr = To ('fixed', legacy) or
                    mixes its own outlet water at To with the return inflows ('mix')
  loads             phi_i = s cp q_i (Ts_i - To)          (s = +1 heating, -1 cooling)
  sources           phi_i = s cp (-q_i) (Ts_set - Tr_i)   the source heats the return water it takes in to
                    Ts_set and injects it at its node
  slack             holds Ts_set at its node and closes the mass balance; its power is reported both by
                    the nodal formula (legacy definition, sign-restored, HF8) and enthalpy-exact (DI-11).
                    ``slack_mode`` decides the supply temperature of a slack that RECEIVES supply water:
                    'pin' (default, legacy Demo): Ts = Ts_set at the slack node whatever flows in (the slack
                    reheats the inflowing supply water); 'mix' (SolUtil / TESPy convention): the slack's own
                    injection inj = max(sum_out |m| - sum_in |m|, 0) at Ts_set mixes with the supply inflows,
                    (win + inj) Ts = sum_in |m| fai Ts_up + inj Ts_set, like a source at a pass-through node.
                    Without supply inflow both modes give Ts = Ts_set.

Node roles follow the sign of the net demand phi = load - supply - device output: phi > 0 load, phi < 0
fixed-power source, phi = 0 junction.  A source without supply inflow (every source of IES134) holds
Ts_set at its node (DI-14 fix).  A source that also receives supply water (a pass-through node, possible in
generic JSON cases or with derived dispatch) is a mixing node with its injection at Ts_set: the node
temperature is the mixed temperature, energy is conserved, and the flag ``source_with_supply_inflow``
lists such nodes.  Zero-flow parts of the network (source-free bridges with zero demand) are removed before
solving (model handling MH1) and reported with m = 0 and undefined temperatures (NaN).

Solver ("decoupled Newton", M2 family): a Newton solve of the hydraulic equations (m, p) for given
withdrawals q, a direct sparse solve of the supply and return temperature equations for the resulting
flows, and an outer fixed-point loop on q(Ts, Tr) (Anderson-accelerated).  Flow reversal needs no special
handling: the hydraulic unknowns are signed and the temperature equations use the flow direction of the
current iterate.  If the outer loop fails, :func:`solve_thermal` retries with a relaxation ladder; every
result records explicitly whether the ladder was used and at which level (``ThermalResult.ladder``).

Extension point for a unified Newton (M3): see :class:`HeatFlowSolver` (interface specification),
:func:`register_solver`, :func:`thermal_residuals` (the complete equation set), :class:`StateLayout`
(unknown vector), :func:`assemble_result` (builds a conforming :class:`ThermalResult` from a state) and
:func:`check_result` (conformance check).
"""
from __future__ import annotations

import dataclasses
import time
from dataclasses import dataclass, field
from typing import Dict, Optional, Protocol, runtime_checkable

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

from .friction import FLOW_LAWS, LAWS, darcy, reynolds
from .topology import incidence, zero_flow_prune

LEGACY_MASS_FACTOR = 3.6 * 0.278     # (t/h * 0.278) / (kg/s)
SLACK_MODES = ("pin", "mix")

# Relaxation ladder of the decoupled outer loop: level 0 is the requested (anderson, relax) pair; levels
# 1..3 are tried in this order when the previous level failed (cold start every time).
LADDER = ((4, 0.5), (0, 0.5), (0, 0.25))


@dataclass
class ThermalNet:
    fn: np.ndarray
    tn: np.ndarray
    L_m: np.ndarray
    D_mm: np.ndarray
    U: np.ndarray                     # W/(m2 K), per pipe surface area
    slack: int
    phi: np.ndarray                   # MW per node, net demand (load - fixed supply - device output)
    Ts_set: float = 120.0             # supply temperature held at the slack and injected by sources
    To: float = 70.0                  # load outlet temperature
    Ta: float = -5.0
    cp: float = 4.186                 # kJ/(kg K)
    rho: float = 943.0
    rough_mm: float = 0.5
    alpha: float = 0.3
    mode: str = "heat"                # 'heat' | 'cool'
    mass_factor: float = 1.0          # 1.0 exact, LEGACY_MASS_FACTOR for the legacy 0.278 convention
    load_return: str = "fixed"        # 'fixed' (Tr = To at load nodes) | 'mix'
    sink_slack_Tr: Optional[float] = None   # return temperature of a slack without return inflow (None: To)
    node_labels: list = field(default_factory=list)
    pipe_labels: list = field(default_factory=list)
    # Opt-in model fields (S6).  Their defaults reproduce the model above exactly (same code path, same bits).
    friction: str = "shifrinson"      # 'shifrinson' | 'colebrook' | 'swamee_jain' | 'fixed_K' (see K, K_at)
    nu: Optional[float] = None        # m2/s, kinematic viscosity for Re; required by 'colebrook' / 'swamee_jain'
    K_fixed: Optional[np.ndarray] = None    # Pa/(kg/s)^2 per pipe, complete resistance ('fixed_K' only)
    slack_mode: str = "pin"           # 'pin' (legacy: Ts = Ts_set at the slack) | 'mix' (see the module docstring)

    def __post_init__(self):
        for name in ("fn", "tn"):
            setattr(self, name, np.asarray(getattr(self, name), int).copy())
        for name in ("L_m", "D_mm", "U", "phi"):
            setattr(self, name, np.asarray(getattr(self, name), float).copy())
        if self.mode not in ("heat", "cool"):
            raise ValueError("mode must be 'heat' or 'cool'")
        # one network value each (checked, never converted: the given objects are kept as they are)
        for name in ("Ts_set", "To", "Ta") + (("sink_slack_Tr",) if self.sink_slack_Tr is not None else ()):
            if np.ndim(getattr(self, name)) != 0:
                raise ValueError(f"ThermalNet.{name} must be a scalar (deg C), got shape {np.shape(getattr(self, name))}: "
                                 "per-node / per-source / per-pipe temperatures are not implemented (S6b)")
        if self.load_return not in ("fixed", "mix"):
            raise ValueError("load_return must be 'fixed' or 'mix'")
        if self.friction not in LAWS:
            raise ValueError(f"friction must be one of {LAWS}, not {self.friction!r}")
        if self.friction in FLOW_LAWS:
            nu = float(self.nu) if self.nu is not None else float("nan")
            if not (np.isfinite(nu) and nu > 0):
                raise ValueError(f"friction {self.friction!r} needs the kinematic viscosity nu > 0 (m2/s), got {self.nu!r}")
            self.nu = nu
        if self.friction == "fixed_K":
            K = np.asarray(self.K_fixed if self.K_fixed is not None else np.nan, float)
            if K.shape != (self.fn.size,) or not np.all(np.isfinite(K)) or np.any(K < 0):
                raise ValueError(f"friction 'fixed_K' needs K_fixed: one finite K >= 0 (Pa/(kg/s)^2) per pipe "
                                 f"({self.fn.size}), got shape {K.shape}")
            self.K_fixed = K.copy()
        elif self.K_fixed is not None:
            raise ValueError("K_fixed is used only with friction='fixed_K'")
        if self.slack_mode not in SLACK_MODES:
            raise ValueError(f"slack_mode must be one of {SLACK_MODES}, not {self.slack_mode!r}")

    @property
    def flow_dependent_friction(self) -> bool:
        """True for the Reynolds-dependent laws (K depends on the flows; solved by the Picard loop)."""
        return self.friction in FLOW_LAWS

    def with_fixed_K(self, K) -> "ThermalNet":
        """A copy with ``friction='fixed_K'`` and the given complete pipe resistances (the inner network of one
        Picard iteration); every other field is unchanged."""
        return dataclasses.replace(self, friction="fixed_K", K_fixed=np.asarray(K, float), nu=None)

    @property
    def n(self) -> int:
        return self.phi.size

    @property
    def m(self) -> int:
        return self.fn.size

    @property
    def s(self) -> float:
        return 1.0 if self.mode == "heat" else -1.0

    def roles(self) -> np.ndarray:
        """0 junction, 1 load, 2 source, 3 slack."""
        r = np.where(self.phi > 0, 1, np.where(self.phi < 0, 2, 0))
        r[self.slack] = 3
        return r

    def lam(self) -> np.ndarray:
        """Darcy factor of the default law 'shifrinson' (independent of the flow)."""
        return 0.11 * (self.rough_mm / self.D_mm) ** 0.25

    def K(self) -> np.ndarray:
        """Pa per (kg/s)^2 of a flow-independent law: 'shifrinson' (default, (1 + alpha) 8 lambda L/(pi^2 rho D^5))
        or 'fixed_K' (a copy of ``K_fixed``, alpha not applied).  Raises ValueError for a Reynolds-dependent law,
        whose K depends on the flows: use :meth:`K_at`, or :func:`solve_thermal` (outer Picard loop)."""
        if self.friction == "fixed_K":
            return self.K_fixed.copy()
        if self.friction != "shifrinson":
            raise ValueError(f"friction {self.friction!r} depends on the flows: K is K_at(m); solve the network with "
                             "solve_thermal, whose outer Picard loop hands the solvers a fixed-K network")
        D = self.D_mm / 1000.0
        return (1.0 + self.alpha) * 8.0 * self.lam() * self.L_m / (np.pi ** 2 * self.rho * D ** 5)

    def reynolds(self, m) -> np.ndarray:
        """Re = 4 |m| / (rho pi D nu) per pipe for flows m (kg/s); needs ``nu``."""
        if self.nu is None:
            raise ValueError("the Reynolds number needs the kinematic viscosity nu (m2/s)")
        return reynolds(m, self.D_mm / 1000.0, self.rho, float(self.nu))

    def darcy_at(self, m) -> np.ndarray:
        """Darcy factor per pipe at flows m (kg/s): lambda(Re, k/D) of a Re-dependent law (laminar/transition rule
        and Re floor of :mod:`iescore.friction`), the constant :meth:`lam` for 'shifrinson'; NaN for 'fixed_K'."""
        if self.friction in FLOW_LAWS:
            return darcy(self.reynolds(m), np.asarray(self.rough_mm, float) / self.D_mm, self.friction)
        if self.friction == "shifrinson":
            return np.broadcast_to(self.lam(), (self.fn.size,)).astype(float)
        return np.full(self.fn.size, np.nan)

    def K_at(self, m) -> np.ndarray:
        """Pa per (kg/s)^2 per pipe at flows m (kg/s).  Reynolds-dependent laws:
        K = (1 + alpha) 8 lambda(Re(m), k/D) L / (pi^2 rho D^5); the flow-independent laws return :meth:`K`
        (the same array, whatever m)."""
        if self.friction not in FLOW_LAWS:
            return self.K()
        D = self.D_mm / 1000.0
        return (1.0 + self.alpha) * 8.0 * self.darcy_at(m) * self.L_m / (np.pi ** 2 * self.rho * D ** 5)

    def decay(self) -> np.ndarray:
        """U pi D L / cp  in kg/s: Fai = exp(-decay / (|m| c))."""
        return self.U * np.pi * (self.D_mm / 1000.0) * self.L_m / (self.cp * 1000.0)

    def fai(self, m) -> np.ndarray:
        am = np.abs(np.asarray(m, float))
        out = np.zeros_like(am)
        nz = am > 0
        out[nz] = np.exp(-self.decay()[nz] / (am[nz] * self.mass_factor))
        return out


@dataclass
class ThermalOptions:
    tol_q: float = 1e-11              # kg/s, change of the node withdrawals between outer iterations
    tol_T: float = 1e-10              # K
    max_outer: int = 400
    tol_hyd_mass: float = 1e-12       # kg/s
    tol_hyd_law_rel: float = 1e-13
    max_newton: int = 50
    m_init: float = 10.0              # kg/s, flow scale of the linear initial guess
    dg_floor_rel: float = 1e-9
    anderson: int = 4                 # depth of Anderson acceleration of the outer loop (0 = plain fixed point)
    relax: float = 1.0                # relaxation of the outer update q <- q + relax (g(q) - q)
    stall_outer: int = 40             # stop a strategy when |dq| has not halved for this many outer iterations
    # outer Picard loop of the Reynolds-dependent friction laws (solve_thermal; unused by the default law)
    friction_tol: float = 1e-13       # law-scale change of K: max |dK| m^2 / max(K m^2) over the active pipes
    friction_max_iter: int = 100


def no_ladder(solver: str, applicable: bool, enabled: bool, res: "ThermalResult") -> dict:
    """Ladder record of a result that was produced by a single attempt."""
    return {"solver": solver, "applicable": bool(applicable), "enabled": bool(enabled), "used": False, "level": 0,
            "strategy": "requested", "n_attempts": 1, "outer_iterations_total": int(res.outer_iterations),
            "attempts": [_attempt_record(0, None, None, res)]}


def _attempt_record(level, anderson, relax, res) -> dict:
    return {"level": level, "anderson": anderson, "relax": relax, "converged": bool(res.converged),
            "outer_iterations": int(res.outer_iterations), "newton_iterations": int(res.newton_iterations),
            "message": res.message}


@dataclass
class ThermalResult:
    converged: bool
    outer_iterations: int
    newton_iterations: int
    m: np.ndarray                     # kg/s, data orientation; pruned pipes 0
    p: np.ndarray                     # Pa relative to the slack node; NaN for pruned nodes
    Ts: np.ndarray                    # deg C, NaN where undefined (stagnant / pruned)
    Tr: np.ndarray
    q: np.ndarray                     # kg/s node withdrawals (slack: -injection)
    fai: np.ndarray
    Ts_end: np.ndarray                # supply water temperature arriving at the downstream end of each pipe
    Tr_end: np.ndarray                # return water temperature arriving at the downstream (return) end
    heat_loss_sup: np.ndarray         # MW from water to ambient, supply pipe
    heat_loss_ret: np.ndarray
    node_power: np.ndarray            # MW delivered/consumed per node by the nodal identities
    slack_nodal: float                # MW, nodal formula (legacy definition, sign restored)
    slack_exact: float                # MW, enthalpy-exact
    slack_outlet_T: float             # deg C, outlet temperature the slack station must produce
    node_active: np.ndarray
    pipe_active: np.ndarray
    stagnant: np.ndarray              # active nodes without through-flow (temperature undefined)
    roles: np.ndarray
    sink_slack: bool
    flags: dict
    wall_s: float
    message: str = ""
    solver: str = "decoupled"
    # Fallback / relaxation-ladder record, always present (never inferred from iteration counts):
    #   applicable  the solver has a ladder (only 'decoupled');  enabled  ladder allowed by the options
    #   used        a level other than 0 produced this result, or every level failed
    #   level       0 = requested strategy, k = LADDER[k-1], None = every level failed
    #   strategy    'requested' or 'anderson=<d>, relax=<r>';  attempts  one record per attempt, in order
    ladder: dict = field(default_factory=dict)
    # Reynolds-dependent friction only (empty for the default law): per-pipe arrays at the returned state,
    # 'K_used' (Pa/(kg/s)^2, the resistances the state was solved with), 'K_at_state' (K_at(m)), 'Re', 'darcy_f'
    friction_state: dict = field(default_factory=dict)

    @property
    def m_th(self) -> np.ndarray:
        return self.m * 3.6


@runtime_checkable
class HeatFlowSolver(Protocol):
    """Interface of a heat/cold network solver (the extension point for M3, the unified Newton).

    Contract (``solve(net, opts, warm) -> ThermalResult``):

    Inputs
      net    :class:`ThermalNet`, read-only (never modify it).  ``net.phi`` is the net demand in MW per
             node (load > 0, fixed source < 0, slack entry ignored); ``net.mode`` 'heat' | 'cool' sets
             s = +1 | -1; ``net.mass_factor`` (1.0 or LEGACY_MASS_FACTOR), ``net.load_return``
             ('fixed' | 'mix') and ``net.sink_slack_Tr`` are the profile conventions and must be honoured;
             ``net.slack_mode`` ('pin' | 'mix') must be honoured or refused with ValueError.  The pipe
             resistances are ``net.K()``: :func:`solve_thermal` hands a solver only flow-independent laws
             ('shifrinson' or 'fixed_K'); a Reynolds-dependent law is resolved by its outer Picard loop.
      opts   :class:`ThermalOptions`.  A solver may ignore fields it has no use for (anderson, relax,
             stall_outer are decoupled-only) but should honour the tolerances it can.
      warm   None or a dict with full-size arrays 'm' (kg/s), 'p' (Pa), 'Ts', 'Tr' (deg C) of a previous
             solution of a related network (entries may be NaN where undefined).

    Unknowns and equations (exactly those of :func:`thermal_residuals`, on the active network)
      * active network = MH1: ``node_active, pipe_active = active_network(net)``; pruned nodes have
        m = 0 on their pipes and NaN p/Ts/Tr.  Use :func:`active_network` (or reproduce it exactly).
      * unknowns: m on active pipes (n_p), p on active non-slack nodes (n_a - 1; p[slack] = 0),
        Ts and Tr on active nodes (2 n_a): :class:`StateLayout` packs/unpacks them.
      * equations: continuity at active non-slack nodes with q = q(Ts, Tr) from the load/source identities
        (n_a - 1), pipe law on active pipes (n_p), one supply equation and one return equation per active
        node (2 n_a): pins (Ts = Ts_set at the slack; Tr = Tr_sink at a sink slack; Tr = To at loads under
        'fixed') or mixing (with source injection at Ts_set, load outlet water under 'mix').
        :func:`residual_vector` stacks them in the order of :class:`StateLayout`.
      * stagnancy is a property of the FLOWS: an active non-slack node whose active pipes all carry m = 0
        (:func:`flow_stagnant`) is stagnant; only there may Ts/Tr be undefined (report NaN, list the node in
        ``res.stagnant``) and its temperature equations are excluded.  Every other active node, and the slack,
        must have finite Ts and Tr; NaN never makes a node stagnant.

    Output
      A full-size :class:`ThermalResult`.  Build it with :func:`assemble_result` from (m, p, Ts, Tr) so
      that derived quantities (q, slack powers, losses, pipe-end temperatures, flags) are computed exactly
      as for the decoupled solver (its default ``stagnant`` mask is :func:`flow_stagnant`); set
      ``converged`` only if :func:`check_result` passes at the solver's tolerances -- it checks continuity at
      every active non-slack node, the law on every active pipe, both temperature equations at every node
      with through-flow and at the slack (NaN = failure), finite m/p/slack power and a consistent
      ``stagnant`` mask; fill ``ladder`` with :func:`no_ladder` (or a richer record of the solver's own
      globalisation attempts: same keys).  Raise ``ValueError`` for an ill-posed network (demand not
      connected to the slack), never return a silently wrong state.  :func:`solve_thermal` re-checks every
      result that claims convergence with :func:`state_problems` and marks a defective one not converged
      (``flags['nonconforming_state']``), so a diverged state can never be reported as converged.

    Registration: ``register_solver(MySolver())`` under the unique ``name``; select it with
    ``SolveOptions(thermal_solver=name)`` or ``solve_thermal(net, opts, solver=name)``.  The relaxation
    ladder of :func:`solve_thermal` applies only to 'decoupled'.
    """

    name: str

    def solve(self, net: ThermalNet, opts: ThermalOptions, warm: Optional[dict] = None) -> ThermalResult:
        ...


# ----------------------------------------------------------------------------------- pieces
def _withdrawals(net: ThermalNet, roles, th_s, th_r):
    """q_i (kg/s) from the current temperatures (theta = T - Ta)."""
    s = net.s
    th_set = net.Ts_set - net.Ta
    th_o = net.To - net.Ta
    q = np.zeros(net.n)
    ld = roles == 1
    sc = roles == 2
    with np.errstate(divide="ignore", invalid="ignore"):
        q[ld] = net.phi[ld] * 1e3 / (net.cp * s * (th_s[ld] - th_o))
        q[sc] = net.phi[sc] * 1e3 / (net.cp * s * (th_set - th_r[sc]))
    return q


def active_network(net: ThermalNet):
    """MH1: (node_active, pipe_active) boolean arrays.  Raises ValueError if a node with demand is not
    connected to the slack."""
    roles = net.roles()
    dem = np.where(roles == 3, 0.0, net.phi)
    node_active, pipe_active, iso = zero_flow_prune(net.n, net.fn, net.tn, net.slack, dem)
    if iso:
        raise ValueError(f"nodes with demand are not connected to the slack: {iso}")
    return node_active, pipe_active


def _hydraulic(net, nodes, pipes, slack_pos, q_act, K, opts, warm_m=None, warm_p=None):
    """Newton on (m, p) for the active subnetwork.

    Returns (m, p_ns, p_full, iterations, ok, msg): flows on the active pipes, pressures of the active
    non-slack nodes, pressures of all active nodes (slack 0), Newton iterations, success flag, message."""
    na, ma = nodes.size, pipes.size
    loc = -np.ones(net.n, dtype=int)
    loc[nodes] = np.arange(na)
    fa, ta = loc[net.fn[pipes]], loc[net.tn[pipes]]
    A = incidence(na, fa, ta)
    ns = np.array([i for i in range(na) if i != slack_pos], dtype=int)
    pos = -np.ones(na, dtype=int)
    pos[ns] = np.arange(ns.size)
    A_ns = A[ns]
    rhs = q_act[ns]
    k = np.arange(ma)
    rows, cols, vals = [], [], []
    for ends, sgn in ((fa, 1.0), (ta, -1.0)):
        msk = pos[ends] >= 0
        rows.append(k[msk]); cols.append(pos[ends][msk]); vals.append(np.full(msk.sum(), sgn))
    Bp = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(ma, ns.size))
    scale_m = max(1.0, float(np.abs(q_act).sum()))
    if warm_m is None:
        Klin = K * opts.m_init
        J0 = sp.bmat([[A_ns, None], [-sp.diags(Klin), Bp]], format="csc")
        x = spla.spsolve(J0, np.r_[rhs, np.zeros(ma)])
        m, p = x[:ma], x[ma:]
    else:
        m, p = warm_m.copy(), warm_p.copy()

    def resid(m, p):
        cont = A_ns @ m - rhs
        law = Bp @ p - K * m * np.abs(m)
        return cont, law

    cont, law = resid(m, p)
    law_scale = max(float(np.max(K * m * m, initial=0.0)), 1e-30)

    def norm(c, l):
        return max(np.max(np.abs(c), initial=0.0) / scale_m, np.max(np.abs(l), initial=0.0) / law_scale)

    nrm = norm(cont, law)
    it, ok, msg = 0, False, ""
    for it in range(0, opts.max_newton + 1):
        law_scale = max(float(np.max(K * m * m, initial=0.0)), 1e-30)
        if (np.max(np.abs(cont), initial=0.0) <= opts.tol_hyd_mass * scale_m
                and np.max(np.abs(law), initial=0.0) <= opts.tol_hyd_law_rel * law_scale):
            ok = True
            break
        if it == opts.max_newton:
            msg = f"hydraulic Newton reached {opts.max_newton} iterations"
            break
        dg = 2.0 * K * np.abs(m)
        floor = opts.dg_floor_rel * max(float(np.median(dg[dg > 0])) if np.any(dg > 0) else 1.0, 1e-300)
        J = sp.bmat([[A_ns, None], [-sp.diags(np.maximum(dg, floor)), Bp]], format="csc")
        dx = spla.spsolve(J, -np.r_[cont, law])
        if not np.all(np.isfinite(dx)):
            msg = "non-finite hydraulic Newton step"
            break
        nrm = norm(cont, law)
        step = 1.0
        for _ls in range(30):
            m_t, p_t = m + step * dx[:ma], p + step * dx[ma:]
            c_t, l_t = resid(m_t, p_t)
            if norm(c_t, l_t) <= (1 - 1e-4 * step) * nrm or step < 1e-6:
                break
            step *= 0.5
        m, p, cont, law = m_t, p_t, c_t, l_t
    p_full = np.zeros(na)
    p_full[ns] = p
    return m, p, p_full, it, ok, msg


def _temperatures(net, nodes, pipes, slack_pos, roles_a, m, q_a, fai):
    """Solve supply and return temperatures (theta = T - Ta) on the active subnetwork for flows m.

    Returns (theta_s, theta_r, sink_slack, stagnant, source_mixing) on the active nodes."""
    na = nodes.size
    loc = -np.ones(net.n, dtype=int)
    loc[nodes] = np.arange(na)
    fa, ta = loc[net.fn[pipes]], loc[net.tn[pipes]]
    w = np.abs(m)
    up = np.where(m >= 0, fa, ta)       # supply-network upstream node
    dn = np.where(m >= 0, ta, fa)
    th_set = net.Ts_set - net.Ta
    th_o = net.To - net.Ta
    win = np.bincount(dn, weights=w, minlength=na)
    is_src = roles_a == 2
    # supply: pinned at th_set at the slack and at sources without supply inflow; a source with supply
    # inflow mixes its injection (-q at th_set) with the inflows; every other node mixes its inflows
    if net.slack_mode == "mix":
        # slack_mode 'mix': a slack with supply inflow mixes its own injection max(out - in, 0) at th_set
        slack_mix = np.zeros(na, dtype=bool)
        slack_mix[slack_pos] = win[slack_pos] > 0
        wout = np.bincount(up, weights=w, minlength=na)
        src_mix = is_src & (win > 0)
        inj = np.where(src_mix, np.maximum(-q_a, 0.0), 0.0) + np.where(slack_mix, np.maximum(wout - win, 0.0), 0.0)
        fixed_s = ((roles_a == 3) & ~slack_mix) | (is_src & ~src_mix)
    else:
        src_mix = is_src & (win > 0)
        inj = np.where(src_mix, np.maximum(-q_a, 0.0), 0.0)
        fixed_s = (roles_a == 3) | (is_src & ~src_mix)
    stag_s = (~fixed_s) & (win + inj <= 0)
    diag = np.where(fixed_s | stag_s, 1.0, win + inj)
    use = (~fixed_s[dn]) & (w > 0)
    Ms = sp.csr_matrix((np.r_[diag, -(w * fai)[use]], (np.r_[np.arange(na), dn[use]], np.r_[np.arange(na), up[use]])),
                       shape=(na, na))
    bs = np.where(fixed_s, th_set, inj * th_set)
    th_s = spla.spsolve(Ms.tocsc(), bs)
    th_s[stag_s] = np.nan
    # return: inflow at the supply-upstream node from the supply-downstream node
    rin = np.bincount(up, weights=w, minlength=na)
    is_load = roles_a == 1
    if net.load_return == "fixed":
        fixed_r = is_load.copy()
        qload = np.zeros(na)
    else:
        fixed_r = np.zeros(na, dtype=bool)
        qload = np.where(is_load, np.maximum(q_a, 0.0), 0.0)
    sink = (roles_a == 3) & (rin <= 0)
    fixed_r |= sink
    stag_r = (~fixed_r) & (rin + qload <= 0)
    diag_r = np.where(fixed_r | stag_r, 1.0, rin + qload)
    use_r = (~fixed_r[up]) & (w > 0)
    Mr = sp.csr_matrix((np.r_[diag_r, -(w * fai)[use_r]], (np.r_[np.arange(na), up[use_r]], np.r_[np.arange(na), dn[use_r]])),
                       shape=(na, na))
    sink_T = (net.To if net.sink_slack_Tr is None else net.sink_slack_Tr) - net.Ta
    br = np.where(fixed_r, np.where(sink, sink_T, th_o), qload * th_o)
    th_r = spla.spsolve(Mr.tocsc(), br)
    th_r[stag_r] = np.nan
    return th_s, th_r, bool(sink[slack_pos]), stag_s | stag_r, src_mix


def thermal_residuals(net: ThermalNet, m, p, Ts, Tr, node_active=None, pipe_active=None) -> Dict[str, np.ndarray]:
    """The complete equation set at a given state (full-size arrays, data orientation, deg C, Pa, kg/s).

    Keys (NaN marks an entry with no equation: slack continuity, inactive or stagnant elements):
      'continuity'  kg/s, active non-slack nodes:  (A m)_i - q_i(Ts, Tr)
      'law'         Pa, active pipes:  p_from - p_to - K m |m|  with K = net.K_at(m) (= net.K() for the
                    flow-independent laws; the exact Re-dependent K at the state's flows otherwise)
      'supply'      K, one equation per active node, by ``supply_kind``:
                      'pin'  slack:  Ts - Ts_set  (slack_mode 'pin', or 'mix' without supply inflow)
                      'mix'  (win + inj) Ts = sum_in |m| fai Ts_up + inj Ts_set  written as Ts - weighted mean
                             (inj = max(-q, 0) at sources, else 0; at a source without inflow this is Ts - Ts_set;
                             at a slack with supply inflow under slack_mode 'mix', inj = max(sum_out |m| - win, 0))
      'return'      K, one equation per active node, by ``return_kind``:
                      'pin_sink'  slack without return inflow:  Tr - Tr_sink  (net.sink_slack_Tr or To)
                      'pin_To'    load node under load_return 'fixed':  Tr - To
                      'mix'       (rin + ql) Tr = sum_ret |m| fai Tr_dn + ql To  (ql = max(q, 0) at loads under
                                  'mix', else 0), written as Tr - weighted mean
      'supply_kind', 'return_kind'  object arrays with the equation kind per node ('inactive', 'stagnant')
      'supply_mix', 'return_mix'    the 'mix' entries only (backward compatible views)
      'q'           kg/s, withdrawals q(Ts, Tr) of the load and source identities (slack 0)
    Temperatures are compared in theta = T - Ta; the result is in K either way.  A converged decoupled
    solution satisfies every finite entry to round-off; a unified Newton (M3) drives the stacked vector
    (:func:`residual_vector`) to zero.
    """
    m = np.asarray(m, float); p = np.asarray(p, float); Ts = np.asarray(Ts, float); Tr = np.asarray(Tr, float)
    n = net.n
    node_active = np.ones(n, bool) if node_active is None else np.asarray(node_active, bool)
    pipe_active = np.ones(net.m, bool) if pipe_active is None else np.asarray(pipe_active, bool)
    roles = net.roles()
    th_s, th_r = Ts - net.Ta, Tr - net.Ta
    th_set, th_o = net.Ts_set - net.Ta, net.To - net.Ta
    q = _withdrawals(net, roles, th_s, th_r)
    q[roles == 3] = 0.0
    A = incidence(n, net.fn, net.tn)
    mm = np.where(pipe_active, m, 0.0)
    cont = A @ mm - q
    cont[net.slack] = np.nan
    cont[~node_active] = np.nan
    with np.errstate(invalid="ignore"):
        law = (p[net.fn] - p[net.tn]) - net.K_at(mm) * mm * np.abs(mm)
    law[~pipe_active] = np.nan
    fai = net.fai(mm)
    w = np.abs(mm)
    up = np.where(mm >= 0, net.fn, net.tn)
    dn = np.where(mm >= 0, net.tn, net.fn)
    win = np.bincount(dn, weights=w, minlength=n)
    acc = np.bincount(dn, weights=w * fai * np.nan_to_num(th_s[up]), minlength=n)
    inj = np.where(roles == 2, np.maximum(np.nan_to_num(-q), 0.0), 0.0)
    slack_mix = net.slack_mode == "mix" and bool(win[net.slack] > 0)
    if slack_mix:
        inj[net.slack] = max(float(np.sum(w[up == net.slack])) - float(win[net.slack]), 0.0)
    tot_s = win + inj
    with np.errstate(invalid="ignore", divide="ignore"):
        sup = np.where(tot_s > 0, th_s - (acc + inj * th_set) / np.where(tot_s > 0, tot_s, 1.0), np.nan)
    skind = np.where(tot_s > 0, "mix", "stagnant").astype(object)
    if not slack_mix:
        sup[roles == 3] = th_s[roles == 3] - th_set
        skind[roles == 3] = "pin"
    rin = np.bincount(up, weights=w, minlength=n)
    accr = np.bincount(up, weights=w * fai * np.nan_to_num(th_r[dn]), minlength=n)
    if net.load_return == "mix":
        ql = np.where(roles == 1, np.maximum(np.nan_to_num(q), 0.0), 0.0)
    else:
        ql = np.zeros(n)
    tot_r = rin + ql
    with np.errstate(invalid="ignore", divide="ignore"):
        ret = np.where(tot_r > 0, th_r - (accr + ql * th_o) / np.where(tot_r > 0, tot_r, 1.0), np.nan)
    rkind = np.where(tot_r > 0, "mix", "stagnant").astype(object)
    if net.load_return == "fixed":
        ld = roles == 1
        ret[ld] = th_r[ld] - th_o
        rkind[ld] = "pin_To"
    sink = (roles == 3) & (rin <= 0)
    sink_T = (net.To if net.sink_slack_Tr is None else net.sink_slack_Tr) - net.Ta
    ret[sink] = th_r[sink] - sink_T
    rkind[sink] = "pin_sink"
    for arr, kind in ((sup, skind), (ret, rkind)):
        arr[~node_active] = np.nan
        kind[~node_active] = "inactive"
    sup_mix = np.where(skind == "mix", sup, np.nan)
    ret_mix = np.where(rkind == "mix", ret, np.nan)
    return {"continuity": cont, "law": law, "supply": sup, "return": ret, "supply_kind": skind,
            "return_kind": rkind, "supply_mix": sup_mix, "return_mix": ret_mix, "q": q}


@dataclass
class StateLayout:
    """Unknown vector of the active network: x = [m (active pipes), p (active non-slack nodes),
    Ts (active nodes), Tr (active nodes)], in kg/s, Pa, deg C.  ``residual_vector`` returns the equations in
    the matching order [continuity (active non-slack nodes), law (active pipes), supply (active nodes),
    return (active nodes)], so the Jacobian is square (n_p + 3 n_a - 1)."""
    node_active: np.ndarray
    pipe_active: np.ndarray
    slack: int

    @classmethod
    def of(cls, net: ThermalNet, node_active=None, pipe_active=None) -> "StateLayout":
        if node_active is None or pipe_active is None:
            node_active, pipe_active = active_network(net)
        return cls(np.asarray(node_active, bool), np.asarray(pipe_active, bool), int(net.slack))

    @property
    def nodes(self) -> np.ndarray:
        return np.where(self.node_active)[0]

    @property
    def pipes(self) -> np.ndarray:
        return np.where(self.pipe_active)[0]

    @property
    def p_nodes(self) -> np.ndarray:
        return np.array([i for i in self.nodes if i != self.slack], dtype=int)

    @property
    def size(self) -> int:
        return self.pipes.size + self.p_nodes.size + 2 * self.nodes.size

    def pack(self, m, p, Ts, Tr) -> np.ndarray:
        return np.r_[np.asarray(m, float)[self.pipes], np.asarray(p, float)[self.p_nodes],
                     np.asarray(Ts, float)[self.nodes], np.asarray(Tr, float)[self.nodes]]

    def unpack(self, x, net: ThermalNet):
        """Full-size (m, p, Ts, Tr); inactive entries m = 0, p/Ts/Tr = NaN; p[slack] = 0."""
        x = np.asarray(x, float)
        a, b, c = self.pipes.size, self.p_nodes.size, self.nodes.size
        m = np.zeros(net.m); m[self.pipes] = x[:a]
        p = np.full(net.n, np.nan); p[self.nodes] = 0.0; p[self.p_nodes] = x[a:a + b]
        Ts = np.full(net.n, np.nan); Ts[self.nodes] = x[a + b:a + b + c]
        Tr = np.full(net.n, np.nan); Tr[self.nodes] = x[a + b + c:]
        return m, p, Ts, Tr


def residual_vector(net: ThermalNet, x, layout: StateLayout) -> np.ndarray:
    """Stacked residuals of :func:`thermal_residuals` in the order of ``layout`` (stagnant entries 0)."""
    m, p, Ts, Tr = layout.unpack(x, net)
    R = thermal_residuals(net, m, p, Ts, Tr, layout.node_active, layout.pipe_active)
    F = np.r_[R["continuity"][layout.p_nodes], R["law"][layout.pipes], R["supply"][layout.nodes],
              R["return"][layout.nodes]]
    return np.nan_to_num(F, nan=0.0)


def through_flow(net: ThermalNet, m, pipe_active=None) -> np.ndarray:
    """Per node: sum of |m| (kg/s) over the active pipes at the node (NaN if such a flow is NaN)."""
    m = np.asarray(m, float)
    pa = np.ones(net.m, bool) if pipe_active is None else np.asarray(pipe_active, bool)
    w = np.where(pa, np.abs(m), 0.0)
    return np.bincount(net.fn, weights=w, minlength=net.n) + np.bincount(net.tn, weights=w, minlength=net.n)


def flow_stagnant(net: ThermalNet, m, node_active, pipe_active, tol_flow: float = 0.0) -> np.ndarray:
    """Active non-slack nodes without through-flow (sum |m| of their active pipes <= ``tol_flow``).  Derived from
    the flows only, never from NaN temperatures; these are the only nodes whose temperatures may be undefined."""
    st = np.asarray(node_active, bool) & (through_flow(net, m, pipe_active) <= tol_flow)
    st[int(net.slack)] = False
    return st


def state_problems(net: ThermalNet, res: "ThermalResult", tol_flow: float = 0.0) -> list:
    """Structural defects that no converged state may have, whatever the tolerances: non-finite m on active
    pipes or p at active nodes, an undefined (NaN/inf) Ts or Tr at an active node with through-flow (or at the
    slack), a non-finite slack power, a node reported stagnant although it has through-flow.  Empty list = none.
    :func:`solve_thermal` rejects a 'converged' result of any solver that has one of them."""
    na, pa = np.asarray(res.node_active, bool), np.asarray(res.pipe_active, bool)
    out = []
    bad_m = np.where(pa & ~np.isfinite(res.m))[0]
    if bad_m.size:
        out.append(f"non-finite m on active pipes {bad_m[:10].tolist()}")
    bad_p = np.where(na & ~np.isfinite(res.p))[0]
    if bad_p.size:
        out.append(f"non-finite p at active nodes {bad_p[:10].tolist()}")
    st = flow_stagnant(net, res.m, na, pa, tol_flow)
    defined = na & ~st
    for name, T in (("Ts", res.Ts), ("Tr", res.Tr)):
        bad = np.where(defined & ~np.isfinite(np.asarray(T, float)))[0]
        if bad.size:
            out.append(f"{name} undefined at {bad.size} active node(s) with through-flow, e.g. {bad[:10].tolist()}")
    if not (np.isfinite(res.slack_exact) and np.isfinite(res.slack_nodal)):
        out.append(f"non-finite slack power (exact {res.slack_exact}, nodal {res.slack_nodal})")
    wrong = np.where(np.asarray(res.stagnant, bool) & ~st)[0]
    if wrong.size:
        out.append(f"nodes reported stagnant although they have through-flow: {wrong[:10].tolist()}")
    return out


def check_result(net: ThermalNet, res: "ThermalResult", tol_mass: float = 1e-8, tol_law_rel: float = 1e-8,
                 tol_T: float = 1e-8, tol_flow: float = 0.0) -> dict:
    """Conformance check of any solver's result against :func:`thermal_residuals` (the M3 acceptance test).

    Every equation of the active network is checked; a NaN or infinite residual counts as infinitely large:
      'continuity'  kg/s, at EVERY active non-slack node;
      'law_rel'     on every active pipe, relative to max K m^2;
      'supply', 'return'  K, at every active node with through-flow and at the slack.  Stagnancy is derived
                    from the flows (:func:`flow_stagnant`, sum |m| <= ``tol_flow``), not from NaN temperatures,
                    so a state with undefined temperatures at nodes that carry flow fails;
      'problems'    :func:`state_problems` (non-finite m/p on active elements, non-finite slack power, nodes
                    reported stagnant with through-flow); must be empty;
      'inactive_flow_zero', 'inactive_T_nan'  MH1-pruned elements carry m = 0 and NaN temperatures.
    'ok' is True only if every group is within its tolerance and every structural check holds."""
    shapes_ok = (res.m.shape == (net.m,) and res.p.shape == (net.n,) and res.Ts.shape == (net.n,)
                 and res.Tr.shape == (net.n,) and res.node_active.shape == (net.n,) and res.pipe_active.shape == (net.m,)
                 and np.asarray(res.stagnant).shape == (net.n,))
    if not shapes_ok:
        return {"ok": False, "shapes_ok": False}
    na, pa = np.asarray(res.node_active, bool), np.asarray(res.pipe_active, bool)
    st = flow_stagnant(net, res.m, na, pa, tol_flow)
    with np.errstate(invalid="ignore", over="ignore"):
        R = thermal_residuals(net, res.m, res.p, res.Ts, res.Tr, na, pa)
        mm = np.where(pa, res.m, 0.0)
        km2 = np.abs(net.K_at(mm) * mm ** 2)
    scale = max(float(np.max(np.where(np.isfinite(km2), km2, 0.0), initial=0.0)), 1e-30)
    non_slack = np.arange(net.n) != int(net.slack)

    def worst(a, mask):
        a = np.asarray(a, float)[np.asarray(mask, bool)]
        if a.size == 0:
            return 0.0
        return float(np.max(np.where(np.isfinite(a), np.abs(a), np.inf)))

    defined = na & ~st
    out = {"shapes_ok": True, "continuity": worst(R["continuity"], na & non_slack),
           "law_rel": worst(R["law"], pa) / scale,
           "supply": worst(R["supply"], defined), "return": worst(R["return"], defined),
           "n_flow_stagnant": int(st.sum()),
           "inactive_flow_zero": bool(np.all(res.m[~pa] == 0)),
           "inactive_T_nan": bool(np.all(np.isnan(res.Ts[~na])) and np.all(np.isnan(res.Tr[~na]))),
           "problems": state_problems(net, res, tol_flow)}
    out["ok"] = bool(out["continuity"] <= tol_mass and out["law_rel"] <= tol_law_rel and out["supply"] <= tol_T
                     and out["return"] <= tol_T and out["inactive_flow_zero"] and out["inactive_T_nan"]
                     and not out["problems"])
    return out


def assemble_result(net: ThermalNet, m, p, Ts, Tr, node_active, pipe_active, *, converged: bool,
                    outer_iterations: int = 0, newton_iterations: int = 0, message: str = "", wall_s: float = 0.0,
                    flags: Optional[dict] = None, solver: str = "decoupled", stagnant=None,
                    ladder: Optional[dict] = None, q=None, stagnant_tol: float = 0.0) -> ThermalResult:
    """Build a full :class:`ThermalResult` from a state (full-size arrays): withdrawals, slack powers,
    losses, pipe-end temperatures and flags, exactly as the decoupled solver does.  ``stagnant`` defaults to
    the active non-slack nodes without through-flow (:func:`flow_stagnant` with ``stagnant_tol``; derived
    from the flows, never from NaN temperatures); ``q`` (withdrawals of the non-slack nodes) defaults to
    q(Ts, Tr) of the load and source identities.  ``converged`` is taken as given: set it from
    :func:`check_result` (``solve_thermal`` additionally rejects states with :func:`state_problems`)."""
    roles = net.roles()
    m = np.where(pipe_active, np.asarray(m, float), 0.0)
    p = np.where(node_active, np.asarray(p, float), np.nan)
    Ts = np.where(node_active, np.asarray(Ts, float), np.nan)
    Tr = np.where(node_active, np.asarray(Tr, float), np.nan)
    if stagnant is None:
        stagnant = flow_stagnant(net, m, node_active, pipe_active, stagnant_tol)
    stagnant = np.asarray(stagnant, bool)
    if q is None:
        q = _withdrawals(net, roles, Ts - net.Ta, Tr - net.Ta)
    q_full = np.where(node_active, np.asarray(q, float), 0.0)
    A = incidence(net.n, net.fn, net.tn)
    q_full[net.slack] = (A @ m)[net.slack]          # = -(net injection of the slack)
    w = np.abs(m)
    up = np.where(m >= 0, net.fn, net.tn)
    rin_slack = float(np.sum(w[(up == net.slack) & (w > 0)]))
    sink = bool(rin_slack <= 0)
    fl = {"pruned_nodes": [int(i) for i in np.where(~node_active)[0]],
          "pruned_pipes": [int(k) for k in np.where(~pipe_active)[0]]}
    fl.update(flags or {})
    post = _post(net, roles, m, Ts, Tr, q_full, node_active, pipe_active, stagnant, sink)
    fl.update(post.pop("flags"))
    fl["reversed_pipes"] = [int(k) for k in np.where(m < 0)[0]]
    fl["stagnant_nodes"] = [int(i) for i in np.where(stagnant)[0]]
    res = ThermalResult(converged=bool(converged), outer_iterations=int(outer_iterations),
                        newton_iterations=int(newton_iterations), m=m, p=p, Ts=Ts, Tr=Tr, q=q_full,
                        node_active=np.asarray(node_active, bool), pipe_active=np.asarray(pipe_active, bool),
                        stagnant=stagnant, roles=roles, sink_slack=sink, flags=fl, wall_s=float(wall_s),
                        message=message, solver=solver, **post)
    res.ladder = ladder if ladder is not None else no_ladder(solver, solver == "decoupled", False, res)
    return res


# ----------------------------------------------------------------------------------- solver
class DecoupledNewtonSolver:
    """Hydraulic Newton + linear temperature solve + outer fixed point on the withdrawals (M2 family)."""

    name = "decoupled"

    def solve(self, net: ThermalNet, opts: Optional[ThermalOptions] = None, warm: Optional[dict] = None) -> ThermalResult:
        opts = opts or ThermalOptions()
        t0 = time.perf_counter()
        n, mpipes = net.n, net.m
        roles = net.roles()
        node_active, pipe_active = active_network(net)
        nodes = np.where(node_active)[0]
        pipes = np.where(pipe_active)[0]
        loc = -np.ones(n, dtype=int)
        loc[nodes] = np.arange(nodes.size)
        slack_pos = int(loc[net.slack])
        roles_a = roles[nodes]
        K = net.K()[pipes]
        th_set, th_o = net.Ts_set - net.Ta, net.To - net.Ta
        th_s = np.full(n, th_set)
        th_r = np.full(n, th_o)
        if warm and "Ts" in warm:
            th_s = np.where(np.isfinite(warm["Ts"]), warm["Ts"] - net.Ta, th_set)
            th_r = np.where(np.isfinite(warm["Tr"]), warm["Tr"] - net.Ta, th_o)
        q = _withdrawals(net, roles, th_s, th_r)
        m_a = p_a = None
        if warm and "m" in warm and "p" in warm and np.all(np.isfinite(np.asarray(warm["p"])[nodes])):
            m_a = np.asarray(warm["m"], float)[pipes]
            p_w = np.asarray(warm["p"], float)[nodes] - np.asarray(warm["p"], float)[net.slack]
            p_a = np.delete(p_w, slack_pos)
        newton_total, converged, msg = 0, False, ""
        hist_q, hist_g = [], []
        prev_fnorm = np.inf
        best_fnorm, best_it = np.inf, 0
        p_full = None
        stag = np.zeros(nodes.size, dtype=bool)
        src_mix = np.zeros(nodes.size, dtype=bool)
        outer = 0
        for outer in range(1, opts.max_outer + 1):
            q_a = q[nodes].copy()
            q_a[slack_pos] = 0.0
            if not np.all(np.isfinite(q_a)):
                msg = "non-finite withdrawals (supply temperature at a load reached To?)"
                break
            m_a, p_ns, p_full, it, ok, hmsg = _hydraulic(net, nodes, pipes, slack_pos, q_a, K, opts, m_a, p_a)
            p_a = p_ns
            newton_total += it
            if not ok:
                msg = hmsg
                break
            fai = _fai_sub(net, pipes, m_a)
            ts_a, tr_a, _sink, stag, src_mix = _temperatures(net, nodes, pipes, slack_pos, roles_a, m_a, q_a, fai)
            th_s_new = np.full(n, np.nan); th_s_new[nodes] = ts_a
            th_r_new = np.full(n, np.nan); th_r_new[nodes] = tr_a
            q_new = _withdrawals(net, roles, th_s_new, th_r_new)
            q_new[~node_active] = 0.0
            dq = np.nan_to_num(q_new - q, nan=np.inf)
            dq[net.slack] = 0.0
            dT = max(np.nanmax(np.abs(th_s_new - th_s), initial=0.0), np.nanmax(np.abs(th_r_new - th_r), initial=0.0))
            th_s, th_r = th_s_new, th_r_new
            if np.max(np.abs(dq)) <= opts.tol_q and dT <= opts.tol_T:
                q = q_new
                converged = True
                break
            fnorm = float(np.max(np.abs(dq)))
            g_q = q + opts.relax * (q_new - q)          # relaxed fixed-point map
            g_q[~node_active] = 0.0
            if opts.anderson > 0 and fnorm <= 2.0 * prev_fnorm:
                q = _anderson(hist_q, hist_g, q, g_q, opts.anderson)
            else:
                hist_q.clear(); hist_g.clear()          # restart: plain (relaxed) fixed-point step
                q = g_q
            if fnorm < 0.5 * best_fnorm:
                best_fnorm, best_it = fnorm, outer
            elif outer - best_it > opts.stall_outer:
                msg = f"outer loop stalled ({opts.stall_outer} iterations without halving |dq| = {fnorm:.2e} kg/s)"
                break
            prev_fnorm = min(prev_fnorm, fnorm) if np.isfinite(prev_fnorm) else fnorm
        else:
            msg = msg or f"outer loop reached {opts.max_outer} iterations"
        m = np.zeros(mpipes)
        if m_a is not None:
            m[pipes] = m_a
        p = np.full(n, np.nan)
        if p_full is not None:
            p[nodes] = p_full
        stagnant = np.zeros(n, dtype=bool)
        stagnant[nodes[stag]] = True
        flags = {}
        if np.any(src_mix):
            flags["source_with_supply_inflow"] = [int(i) for i in nodes[src_mix]]
        return assemble_result(net, m, p, th_s + net.Ta, th_r + net.Ta, node_active, pipe_active,
                               converged=converged, outer_iterations=outer, newton_iterations=newton_total,
                               message=msg, wall_s=time.perf_counter() - t0, flags=flags, solver=self.name,
                               stagnant=stagnant, q=q)


def _fai_sub(net, pipes, m_a):
    am = np.abs(m_a)
    out = np.zeros_like(am)
    nz = am > 0
    out[nz] = np.exp(-net.decay()[pipes][nz] / (am[nz] * net.mass_factor))
    return out


def _anderson(hq, hg, x, gx, depth):
    """Type-II Anderson mixing on the fixed-point map x -> g(x) (safeguarded)."""
    f = gx - x
    hq.append(x.copy()); hg.append(f.copy())
    if len(hq) > depth + 1:
        hq.pop(0); hg.pop(0)
    if len(hq) < 2:
        return gx
    dX = np.array([hq[i + 1] - hq[i] for i in range(len(hq) - 1)]).T
    dF = np.array([hg[i + 1] - hg[i] for i in range(len(hg) - 1)]).T
    try:
        gamma, *_ = np.linalg.lstsq(dF, f, rcond=None)
    except np.linalg.LinAlgError:
        return gx
    xn = gx - (dX + dF) @ gamma
    return xn if np.all(np.isfinite(xn)) else gx


def _post(net, roles, m, Ts, Tr, q, node_active, pipe_active, stagnant, sink):
    """Derived quantities: pipe-end temperatures, losses, node powers and slack power."""
    s, cp = net.s, net.cp
    fai = net.fai(m)
    w = np.abs(m)
    up = np.where(m >= 0, net.fn, net.tn)
    dn = np.where(m >= 0, net.tn, net.fn)
    th_s, th_r = Ts - net.Ta, Tr - net.Ta
    with np.errstate(invalid="ignore"):
        Ts_end = np.where(w > 0, net.Ta + th_s[up] * fai, np.nan)
        Tr_end = np.where(w > 0, net.Ta + th_r[dn] * fai, np.nan)
        loss_sup = np.where(w > 0, cp * w * th_s[up] * (1.0 - fai) / 1e3, 0.0)
        loss_ret = np.where(w > 0, cp * w * th_r[dn] * (1.0 - fai) / 1e3, 0.0)
    th_set, th_o = net.Ts_set - net.Ta, net.To - net.Ta
    node_power = np.zeros(net.n)
    ld, sc = roles == 1, roles == 2
    node_power[ld] = s * cp * q[ld] * (th_s[ld] - th_o) / 1e3
    node_power[sc] = s * cp * (-q[sc]) * (th_set - th_r[sc]) / 1e3
    k_s = net.slack
    inj = -q[k_s]
    slack_nodal = s * cp * inj * (th_set - th_r[k_s]) / 1e3
    out_s = (up == k_s) & (w > 0)
    in_s = (dn == k_s) & (w > 0)
    flags = {}
    if net.slack_mode == "mix" and np.any(in_s):
        # slack_mode 'mix' with supply inflow: the outflows leave at the MIXED slack temperature; then
        # slack_exact = s cp inj (th_set - th_r) = slack_nodal and the heater outlet is Ts_set (inj > 0)
        sup_out = np.sum(w[out_s]) * th_s[k_s]
        flags["slack_supply_inflow"] = {"slack_mode": "mix", "node": int(k_s), "inflow_kg_s": float(np.sum(w[in_s])),
                                        "Ts_slack_C": float(Ts[k_s])}
    else:
        sup_out = np.sum(w[out_s]) * th_set
    sup_in = np.sum(w[in_s] * fai[in_s] * th_s[up[in_s]])
    slack_exact = s * cp * (sup_out - sup_in - inj * th_r[k_s]) / 1e3
    heater = inj
    outlet = np.nan
    if heater > 0:
        outlet = net.Ta + (sup_out - sup_in) / heater
    node_power[k_s] = slack_exact
    if net.mode == "heat" and slack_exact < 0:
        flags["dispatch_invalid"] = "slack absorbs heat (HS1 < 0): fixed dispatch exceeds demand"
    if net.mode == "cool" and slack_exact < 0:
        flags["dispatch_invalid"] = "cold slack absorbs cooling (< 0)"
    if net.load_return == "fixed":
        rin = np.bincount(up, weights=w, minlength=net.n)
        nonleaf = np.where((roles == 1) & (rin > 0))[0]
        if nonleaf.size:
            flags["fixed_return_at_nonleaf_load"] = [int(i) for i in nonleaf]
    with np.errstate(invalid="ignore"):
        bad_T = (net.s * (Ts - net.To) <= 0) & (roles == 1)
    if np.any(bad_T & node_active & ~stagnant):
        flags["load_supply_below_outlet"] = [int(i) for i in np.where(bad_T & node_active & ~stagnant)[0]]
    return dict(fai=fai, Ts_end=Ts_end, Tr_end=Tr_end, heat_loss_sup=loss_sup, heat_loss_ret=loss_ret,
                node_power=node_power, slack_nodal=float(slack_nodal), slack_exact=float(slack_exact),
                slack_outlet_T=float(outlet), flags=flags)


THERMAL_SOLVERS: Dict[str, HeatFlowSolver] = {"decoupled": DecoupledNewtonSolver()}


def _reject_nonconforming(net: ThermalNet, res: ThermalResult) -> ThermalResult:
    """A result that claims convergence but has a structural defect (:func:`state_problems`: NaN temperature at
    a node with through-flow, non-finite flows/pressures/slack power, ...) is marked not converged."""
    if res.converged:
        probs = state_problems(net, res)
        if probs:
            res.converged = False
            res.flags["nonconforming_state"] = probs
            res.message = ((res.message + "; ") if res.message else "") + "state rejected: " + "; ".join(probs)
            att = (res.ladder or {}).get("attempts") or []
            if att:                                  # a solver's own record must not keep claiming success
                att[-1]["converged"] = False
                att[-1]["message"] = res.message
    return res


def _ensure_solver(solver: str) -> None:
    """Make ``solver`` available: registered already, or an optional solver of :mod:`iescore.solvers` that is
    loaded (hash-verified) and registered now, on first use; anything else is a KeyError."""
    if solver in THERMAL_SOLVERS:
        return
    from . import solvers as optional
    if solver in optional.OPTIONAL:
        register_solver(optional.load(solver))
        return
    raise KeyError(f"unknown thermal solver {solver!r}; registered: {sorted(THERMAL_SOLVERS)}; "
                   f"optional (loaded on first use): {sorted(optional.OPTIONAL)}")


def solve_thermal(net: ThermalNet, opts: Optional[ThermalOptions] = None, solver: str = "decoupled",
                  warm: Optional[dict] = None, fallback: bool = True) -> ThermalResult:
    """Solve one heat/cold network with a registered solver.

    ``solver`` is a registered name ('decoupled', the default and reference) or an optional solver of
    :mod:`iescore.solvers` ('unified', the RQ-A M3), which is loaded and registered on first use; importing
    iescore never registers it.

    For the 'decoupled' solver a failed outer loop is retried with the relaxation ladder :data:`LADDER`
    (cold starts) unless ``fallback`` is False.  ``res.ladder`` always states whether the ladder was used and
    at which level; ``res.flags['outer_fallback']`` repeats it in words when it was used.  For every solver a
    result that claims convergence with a structural defect (:func:`state_problems`) is marked not converged
    (``flags['nonconforming_state']``).

    Reynolds-dependent friction (``net.friction`` 'colebrook' | 'swamee_jain'): a solver-agnostic outer Picard
    loop.  Iteration k solves the network with fixed resistances K_k (``net.with_fixed_K(K_k)``, the full solve
    above, ladder included) and sets K_{k+1} = net.K_at(m_k).  Stop test, in the law scale of
    :func:`check_result` (0/0-safe: a zero-length pipe has K = 0 under every law, a pipe without flow weighs
    nothing):  max_k |K_{k+1,k} - K_{k,k}| m_k^2 / max_k(K_{k+1,k} m_k^2) <= ``opts.friction_tol`` (1e-13) over
    the active pipes (the denominator floored at 1e-30), i.e. the returned state satisfies the exact law
    p_from - p_to = K(Re(m)) m|m| to that accuracy relative to the largest pipe pressure drop.  The max relative
    change of K over the active pipes with K > 0 is recorded too (informational: it is large on pipes with
    almost no flow, whose law residual is negligible).  K_1 comes from the warm flows if given (entries of
    pipes outside the active network may be NaN, as in the HeatFlowSolver protocol: they are masked to 0), else
    from |m| = ``opts.m_init`` on every pipe.  Each inner solve is warm-started from the previous one.  At most
    ``opts.friction_max_iter`` (100) iterations; a loop that does not reach the tolerance, or an inner solve
    that fails, gives ``converged`` False with the reason in ``message`` -- never silently.  The record is
    ``res.flags['friction']`` (law, converged, iterations, last K changes, inner ladder use) and
    ``res.ladder['friction_picard']``.  ``res.ladder`` aggregates the ladder records of ALL Picard iterations
    (used = in any iteration, level = the highest level, None if an iteration failed at every level;
    ``n_attempts`` / ``outer_iterations_total`` summed; ``attempts`` concatenated, each tagged with
    'picard_iteration' and 'picard_attempt'; ``picard_inner`` one summary per iteration), and
    ``res.flags['outer_fallback']`` names every Picard iteration whose inner solve used the ladder, so
    SystemResult.thermal_fallback, the CLI line and the sweep census see a ladder use in any iteration;
    ``outer_iterations``, ``newton_iterations`` and ``wall_s`` are totals over the Picard iterations;
    ``res.friction_state`` holds the per-pipe K, Re and Darcy factor at the returned state.  The default law
    never enters this loop."""
    _ensure_solver(solver)
    opts = opts or ThermalOptions()
    if net.flow_dependent_friction:
        return _solve_friction_picard(net, opts, solver, warm, fallback)
    return _solve_fixed_law(net, opts, solver, warm, fallback)


def _solve_friction_picard(net: ThermalNet, opts: ThermalOptions, solver: str, warm: Optional[dict],
                           fallback: bool) -> ThermalResult:
    """Outer Picard loop on K(Re(m)) around :func:`_solve_fixed_law` (see :func:`solve_thermal`)."""
    from .friction import RE_FLOOR, RE_LAMINAR, RE_TURBULENT
    t0 = time.perf_counter()
    _node_active, act = active_network(net)
    m0 = None
    inner_warm = warm
    if warm and "m" in warm:
        wm = np.asarray(warm["m"], float)
        if wm.shape == (net.m,):
            # protocol: warm entries may be NaN where undefined (pipes outside the active network): masked to 0, so
            # that neither K_1 nor the inner solver's warm start sees them (the active entries are kept as given)
            wm = np.where(act, wm, 0.0)
            inner_warm = {**warm, "m": wm}
            if np.all(np.isfinite(wm)) and np.any(wm != 0):
                m0 = wm
    if m0 is None:
        m0 = np.full(net.m, float(opts.m_init))
    K = net.K_at(m0)
    max_iter = max(1, int(opts.friction_max_iter))
    hist, hist_rel, ladder_used, per_it, inner = [], [], [], [], []
    newton_total = outer_total = 0
    ok, msg, res, K_used = False, "", None, K
    for it in range(1, max_iter + 1):
        K_used = K
        res = _solve_fixed_law(net.with_fixed_K(K), opts, solver, inner_warm, fallback)
        newton_total += int(res.newton_iterations)
        outer_total += int(res.outer_iterations)
        per_it.append([int(res.outer_iterations), int(res.newton_iterations)])
        inner.append((it, dict(res.ladder or {}), res.flags.get("outer_fallback")))
        if (res.ladder or {}).get("used"):
            ladder_used.append(it)
        if not res.converged:
            msg = f"friction Picard iteration {it}: the inner {solver!r} solve failed" + (f" ({res.message})" if res.message else "")
            break
        K = net.K_at(res.m)
        change, rel = _picard_change(K, K_used, res.m, act)
        hist.append(change)
        hist_rel.append(rel)
        inner_warm = {"m": res.m, "p": res.p, "Ts": res.Ts, "Tr": res.Tr}
        if change <= opts.friction_tol:
            ok = True
            break
    else:
        msg = (f"friction Picard loop did not converge: law-scale K change {hist[-1]:.3e} > {opts.friction_tol:g} "
               f"after {max_iter} iterations")
    rec = {"law": net.friction, "nu_m2_s": net.nu, "alpha_multiplies_K": True, "converged": bool(ok),
           "iterations": len(per_it), "tol_law_scale_K": float(opts.friction_tol), "max_iter": max_iter,
           "stop_test": "max |K_new - K_used| m^2 / max(K_new m^2) over the active pipes <= tol_law_scale_K",
           "K_change_last": hist[-1] if hist else None, "K_change_tail": hist[-5:],
           "K_rel_change_last": hist_rel[-1] if hist_rel else None, "inner_solver": solver,
           "inner_ladder_used_in_iterations": ladder_used, "inner_iterations_outer_newton": per_it[-5:],
           "laminar_transition": f"64/Re for Re <= {RE_LAMINAR:g}, linear in Re to the turbulent law at "
                                 f"{RE_TURBULENT:g}, Re floor {RE_FLOOR:g}"}
    if not ok:
        rec["message"] = msg
    res.flags["friction"] = rec
    res.friction_state = {"K_used": np.asarray(K_used, float), "K_at_state": net.K_at(res.m),
                          "Re": net.reynolds(res.m), "darcy_f": net.darcy_at(res.m)}
    res.ladder = _picard_ladder(inner)
    res.ladder["friction_picard"] = {"iterations": len(per_it), "converged": bool(ok), "K_change_last": rec["K_change_last"],
                                     "ladder_used_in_iterations": ladder_used}
    fb = [(i, m) for i, _l, m in inner if m]
    if fb:                                       # every iteration's ladder use, in words (decoupled ladder only)
        res.flags["outer_fallback"] = (f"friction Picard: inner ladder used in iteration(s) {[i for i, _m in fb]}: "
                                       + "; ".join(f"iteration {i}: {m}" for i, m in fb))
    res.outer_iterations, res.newton_iterations = outer_total, newton_total
    res.wall_s = time.perf_counter() - t0
    if not ok:                                   # msg carries the inner message when the inner solve failed
        res.converged = False
        res.message = msg
    return res


def _picard_change(K_new, K_used, m, act):
    """(law-scale change, max relative change) of the pipe resistances between two Picard iterations.

    law scale:  max_k |K_new,k - K_used,k| m_k^2 / max_k(K_new,k m_k^2) over the active pipes (denominator floored at
    1e-30, as in :func:`check_result`); a zero-length pipe (K = 0 under every law) or a pipe without flow contributes
    0, never 0/0.  relative:  max |K_new/K_used - 1| over the active pipes with K_used > 0 (0 if there are none).
    A non-finite entry makes the change infinite."""
    act = np.asarray(act, bool)
    mm = np.where(act, np.asarray(m, float), 0.0)[act]
    kn, ku = np.asarray(K_new, float)[act], np.asarray(K_used, float)[act]
    with np.errstate(invalid="ignore", over="ignore", divide="ignore"):
        d = np.abs(kn - ku) * mm * mm
        scale = max(float(np.max(kn * mm * mm, initial=0.0)), 1e-30)
        pos = ku > 0
        rel_all = np.abs(kn[pos] / ku[pos] - 1.0)
    if not (np.all(np.isfinite(d)) and np.isfinite(scale)):
        return float("inf"), float("inf")
    rel = float(np.max(rel_all, initial=0.0)) if np.all(np.isfinite(rel_all)) else float("inf")
    return float(np.max(d, initial=0.0)) / scale, rel


def _picard_ladder(inner: list) -> dict:
    """One ladder record for a Picard solve from the inner records [(iteration, ladder, outer_fallback msg), ...]
    (see :func:`solve_thermal`): the keys of the last inner record, with used / level / strategy / n_attempts /
    outer_iterations_total / attempts aggregated over every iteration and 'picard_inner' per iteration."""
    if not inner:
        return {}
    out = dict(inner[-1][1])
    levels = [lad.get("level", 0) for _i, lad, _m in inner]
    failed = any(x is None for x in levels)
    mx = max((x for x in levels if x is not None), default=0)
    used = [i for i, lad, _m in inner if lad.get("used")]
    attempts = []
    for i, lad, _m in inner:
        for j, a in enumerate(lad.get("attempts") or []):
            attempts.append({**a, "picard_iteration": i, "picard_attempt": j})
    top = (next(lad for _i, lad, _m in inner if lad.get("level", 0) is None) if failed
           else next(lad for _i, lad, _m in inner if (lad.get("level") or 0) == mx))
    out.update(used=bool(used), level=None if failed else mx, strategy=top.get("strategy", out.get("strategy")),
               n_attempts=sum(int(lad.get("n_attempts", 1)) for _i, lad, _m in inner),
               outer_iterations_total=sum(int(lad.get("outer_iterations_total", 0)) for _i, lad, _m in inner),
               attempts=attempts,
               picard_inner=[{"iteration": i, "used": bool(lad.get("used")), "level": lad.get("level", 0),
                              "strategy": lad.get("strategy"), "n_attempts": int(lad.get("n_attempts", 1))}
                             for i, lad, _m in inner])
    return out


def _solve_fixed_law(net: ThermalNet, opts: ThermalOptions, solver: str, warm: Optional[dict],
                     fallback: bool) -> ThermalResult:
    """One solve of a network with flow-independent pipe resistances (the pre-S6 body of solve_thermal)."""
    res = _reject_nonconforming(net, THERMAL_SOLVERS[solver].solve(net, opts, warm))
    applicable = solver == "decoupled"
    first = _attempt_record(0, opts.anderson, opts.relax, res) if applicable else None
    if not applicable:
        if not res.ladder:
            res.ladder = no_ladder(solver, False, False, res)
        return res
    attempts = [first]
    rec = {"solver": solver, "applicable": True, "enabled": bool(fallback), "used": False, "level": 0,
           "strategy": "requested", "n_attempts": 1, "outer_iterations_total": int(res.outer_iterations),
           "attempts": attempts}
    if res.converged or not fallback:
        res.ladder = rec
        return res
    # Robustness ladder for the outer loop (cold starts).  A period-2 oscillation of q appears when a pipe
    # carries a small reversed flow whose temperature drop exp(-c/|m|) is very sensitive to |m|; relaxing
    # the update removes it (e.g. 2019-03-29 00:15, H12 at -0.04 kg/s).
    tried = [f"anderson={opts.anderson},relax={opts.relax}: {res.message}"]
    for level, (depth, relax) in enumerate(LADDER, start=1):
        if (depth, relax) == (opts.anderson, opts.relax):
            continue
        alt = _reject_nonconforming(net, THERMAL_SOLVERS[solver].solve(net, dataclasses.replace(opts, anderson=depth, relax=relax), None))
        attempts.append(_attempt_record(level, depth, relax, alt))
        rec["n_attempts"] = len(attempts)
        rec["outer_iterations_total"] += int(alt.outer_iterations)
        if alt.converged:
            alt.flags["outer_fallback"] = f"level {level} (anderson={depth}, relax={relax}) after: " + "; ".join(tried)
            rec.update(used=True, level=level, strategy=f"anderson={depth}, relax={relax}")
            alt.ladder = rec
            return alt
        tried.append(f"anderson={depth},relax={relax}: {alt.message}")
    res.flags["outer_fallback"] = "all levels failed: " + "; ".join(tried)
    rec.update(used=True, level=None, strategy="none converged")
    res.ladder = rec
    return res


def register_solver(solver: HeatFlowSolver, replace: bool = False) -> None:
    """Register an alternative heat-flow solver (e.g. the unified Newton M3) under ``solver.name``.

    ``replace`` must be True to overwrite an existing name ('decoupled' can never be replaced)."""
    name = getattr(solver, "name", None)
    if not isinstance(name, str) or not name:
        raise ValueError("a heat-flow solver needs a non-empty str attribute 'name'")
    if not callable(getattr(solver, "solve", None)):
        raise TypeError("a heat-flow solver needs a method solve(net, opts, warm) -> ThermalResult")
    if name == "decoupled" and solver is not THERMAL_SOLVERS.get("decoupled"):
        raise ValueError("the reference solver 'decoupled' cannot be replaced")
    if name in THERMAL_SOLVERS and not replace and THERMAL_SOLVERS[name] is not solver:
        raise ValueError(f"a heat-flow solver named {name!r} is already registered (pass replace=True)")
    THERMAL_SOLVERS[name] = solver


def unregister_solver(name: str) -> None:
    """Remove a registered solver (not 'decoupled')."""
    if name == "decoupled":
        raise ValueError("the reference solver 'decoupled' cannot be removed")
    THERMAL_SOLVERS.pop(name, None)
