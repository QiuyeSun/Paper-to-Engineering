"""Steady isothermal gas network: nodal balance + squared-pressure pipe law, solved by Newton on (f, P^2).

Equations (flows f in m3/h at standard state, pressures in kPa):
  node balance   sum_in f - sum_out f = load_i - supply_i                     (every non-slack node)
  pipe law       P_from^2 - P_to^2 = K_k(f) f |f|,  K = 1.27e10 lambda rho (L/1000) / d^5 (T/T0) Z
                 with d in mm, L in m (GB 50028-2006 medium-pressure form; the constant is isothermal
                 Darcy-Weisbach in these units).  P is the pressure used in the law (see ``pressure_basis``).
Friction factor:
  'altshul'   lambda = 0.11 (k/d + 68/Re)^0.25 with v = f / (3600 pi d^2/4)
  'weymouth'  lambda = 0.009407 / D[m]^(1/3)   (flow independent)
Reynolds-number convention (the model profiles differ here):
  'legacy'    Re = rho v d / nu   as written in the legacy Demo (MAIN.m:527, DI-20)
  'kinematic' Re = v d / nu       nu = kinematic viscosity at standard state (corrected)
Pressure basis:
  'gauge_as_absolute'  the slack value (300 kPa) is used directly in the P^2 law (legacy, DI-21)
  'absolute'           P_abs = P_gauge + P_atm in the law; results are reported as gauge and absolute

Unknowns are the pipe flows and the squared pressures of the non-slack nodes.  A zero-flow pipe is
handled exactly: its law derivative vanishes, which is admissible for tree pipes (continuity fixes the
flow); loop pipes keep a small derivative floor so the Newton matrix stays regular.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

GB50028_C = 1.27e10
WEYMOUTH_C = 0.009407


@dataclass
class GasNet:
    load: np.ndarray                 # m3/h per node (fixed demands, incl. coupling loads)
    supply: np.ndarray               # m3/h per node (fixed supplies; the slack entry is ignored)
    fn: np.ndarray                   # 0-based from node per pipe
    tn: np.ndarray
    L_m: np.ndarray
    D_mm: np.ndarray
    slack: int = 0
    P_slack: float = 300.0           # kPa, as given (gauge unless pressure_basis says otherwise)
    rho: float = 0.71465             # kg/m3 at standard state
    nu: float = 1.5e-5               # m2/s
    rough_mm: float = 0.15
    T: float = 285.15
    T0: float = 273.15
    Z: float = 1.0
    friction: str = "altshul"        # 'altshul' | 'weymouth'
    re_convention: str = "legacy"    # 'legacy' | 'kinematic'
    pressure_basis: str = "gauge_as_absolute"   # | 'absolute'
    P_atm: float = 101.325
    node_labels: list = field(default_factory=list)
    pipe_labels: list = field(default_factory=list)

    def __post_init__(self):
        self.load = np.asarray(self.load, float).copy()
        self.supply = np.asarray(self.supply, float).copy()
        self.fn = np.asarray(self.fn, int).copy()
        self.tn = np.asarray(self.tn, int).copy()
        self.L_m = np.asarray(self.L_m, float).copy()
        self.D_mm = np.asarray(self.D_mm, float).copy()
        if self.friction not in ("altshul", "weymouth"):
            raise ValueError(f"unknown friction law {self.friction!r}")
        if self.re_convention not in ("legacy", "kinematic"):
            raise ValueError(f"unknown Reynolds convention {self.re_convention!r}")
        if self.pressure_basis not in ("gauge_as_absolute", "absolute"):
            raise ValueError(f"unknown pressure basis {self.pressure_basis!r}")

    @property
    def n(self) -> int:
        return self.load.size

    @property
    def m(self) -> int:
        return self.fn.size

    @property
    def p_offset(self) -> float:
        """Added to a gauge pressure to obtain the pressure used in the law."""
        return self.P_atm if self.pressure_basis == "absolute" else 0.0

    def incidence(self) -> sp.csr_matrix:
        """A[i,k] = +1 if pipe k ends at node i, -1 if it starts there (inflow positive for f > 0)."""
        k = np.arange(self.m)
        return sp.csr_matrix((np.r_[np.ones(self.m), -np.ones(self.m)], (np.r_[self.tn, self.fn], np.r_[k, k])),
                             shape=(self.n, self.m))

    # -- friction ---------------------------------------------------------------------------
    def coef(self) -> np.ndarray:
        """C_k such that K_k = C_k * lambda_k."""
        return GB50028_C * self.rho * (self.L_m / 1000.0) / self.D_mm ** 5 * (self.T / self.T0) * self.Z

    def re_per_flow(self) -> np.ndarray:
        """Re / |f| per pipe (|f| in m3/h)."""
        D = self.D_mm / 1000.0
        v_per_f = 1.0 / (3600.0 * np.pi * D ** 2 / 4.0)
        c = v_per_f * D / self.nu
        return c * self.rho if self.re_convention == "legacy" else c

    def reynolds(self, f) -> np.ndarray:
        return self.re_per_flow() * np.abs(f)

    def lam(self, f) -> np.ndarray:
        f = np.asarray(f, float)
        if self.friction == "weymouth":
            return WEYMOUTH_C / (self.D_mm / 1000.0) ** (1.0 / 3.0) * np.ones_like(f)
        a = self.rough_mm / self.D_mm
        b = 68.0 / self.re_per_flow()
        with np.errstate(divide="ignore"):
            return 0.11 * (a + b / np.abs(f)) ** 0.25

    def K(self, f) -> np.ndarray:
        return self.coef() * self.lam(f)

    def law_flow_term(self, f):
        """Return g(f) = K(f) f|f| and dg/df (kPa^2, kPa^2 per m3/h); exact zero at f = 0."""
        f = np.asarray(f, float)
        C = self.coef()
        af = np.abs(f)
        if self.friction == "weymouth":
            lam = WEYMOUTH_C / (self.D_mm / 1000.0) ** (1.0 / 3.0)
            return C * lam * f * af, 2.0 * C * lam * af
        a = self.rough_mm / self.D_mm
        b = 68.0 / self.re_per_flow()
        g = np.zeros_like(f)
        dg = np.zeros_like(f)
        nz = af > 0
        s = a[nz] + b[nz] / af[nz]
        g[nz] = 0.11 * C[nz] * s ** 0.25 * f[nz] * af[nz]
        dg[nz] = 0.11 * C[nz] * (2.0 * af[nz] * s ** 0.25 - 0.25 * b[nz] * s ** -0.75)
        return g, dg


@dataclass
class GasOptions:
    tol_flow: float = 1e-9           # m3/h, node balance
    tol_law_rel: float = 1e-13       # relative to P_slack^2
    max_it: int = 60
    f_init: float = 100.0            # m3/h, flow scale of the linear initial guess
    dg_floor_rel: float = 1e-9       # derivative floor for loop pipes, relative to the median derivative


@dataclass
class GasResult:
    converged: bool
    iterations: int
    f: np.ndarray                    # m3/h, signed in data orientation
    P_gauge: np.ndarray              # kPa
    P_law: np.ndarray                # kPa, the pressure used in the law (absolute or gauge-as-absolute)
    slack_supply: float              # m3/h (GS1)
    lam: np.ndarray
    K: np.ndarray
    Re: np.ndarray
    max_balance: float
    max_law_kpa2: float
    wall_s: float
    message: str = ""


def _residual(net: GasNet, A_ns, ns, f, pi_full, rhs):
    g, dg = net.law_flow_term(f)
    cont = A_ns @ f - rhs
    law = pi_full[net.fn] - pi_full[net.tn] - g
    return cont, law, dg


def solve_gas(net: GasNet, opts: GasOptions | None = None, f0: np.ndarray | None = None) -> GasResult:
    opts = opts or GasOptions()
    t0 = time.perf_counter()
    n, m = net.n, net.m
    ns = np.array([i for i in range(n) if i != net.slack], dtype=int)
    pos = -np.ones(n, dtype=int)
    pos[ns] = np.arange(ns.size)
    A = net.incidence()
    A_ns = A[ns]
    rhs = (net.load - net.supply)[ns]
    pi_s = (net.P_slack + net.p_offset) ** 2
    scale_f = max(1.0, float(np.abs(net.load).sum() + np.abs(net.supply).sum()))
    # pressure columns: law_k = pi_fn - pi_tn - g;  d/dpi at non-slack ends
    k = np.arange(m)
    rows, cols, vals = [], [], []
    for ends, sgn in ((net.fn, 1.0), (net.tn, -1.0)):
        msk = pos[ends] >= 0
        rows.append(k[msk]); cols.append(pos[ends][msk]); vals.append(np.full(msk.sum(), sgn))
    Bpi = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(m, ns.size))

    def pi_full_of(pi_ns):
        p = np.empty(n)
        p[net.slack] = pi_s
        p[ns] = pi_ns
        return p

    # initial guess: linear law  pi_f - pi_t = K(f_init) f_init * f  (directions from a linear network flow)
    if f0 is None:
        Klin = net.K(np.full(m, opts.f_init)) * opts.f_init
        J0 = sp.bmat([[A_ns, None], [-sp.diags(Klin), Bpi]], format="csc")
        b0 = np.r_[rhs, -(np.where(net.fn == net.slack, pi_s, 0.0) - np.where(net.tn == net.slack, pi_s, 0.0))]
        x = spla.spsolve(J0, b0)
        f = x[:m]
        pi_ns = x[m:]
    else:
        f = np.asarray(f0, float).copy()
        pi_ns = np.full(ns.size, pi_s)
        # consistent pressures for the given flows are found by the first Newton step
    converged, it, msg = False, 0, ""
    cont, law, dg = _residual(net, A_ns, ns, f, pi_full_of(pi_ns), rhs)

    def norm(c, l):
        return max(np.max(np.abs(c)) / scale_f if c.size else 0.0, np.max(np.abs(l)) / pi_s if l.size else 0.0)

    nrm = norm(cont, law)
    for it in range(1, opts.max_it + 1):
        if np.max(np.abs(cont), initial=0.0) <= opts.tol_flow and np.max(np.abs(law), initial=0.0) <= opts.tol_law_rel * pi_s:
            converged = True
            it -= 1
            break
        floor = opts.dg_floor_rel * max(np.median(np.abs(dg[dg > 0])) if np.any(dg > 0) else 1.0, 1e-300)
        dgr = np.maximum(dg, floor)
        J = sp.bmat([[A_ns, None], [-sp.diags(dgr), Bpi]], format="csc")
        try:
            dx = spla.spsolve(J, -np.r_[cont, law])
        except Exception as exc:  # singular matrix
            msg = f"linear solve failed: {exc}"
            break
        if not np.all(np.isfinite(dx)):
            msg = "non-finite Newton step"
            break
        step = 1.0
        for _ls in range(30):
            f_t = f + step * dx[:m]
            pi_t = pi_ns + step * dx[m:]
            c_t, l_t, dg_t = _residual(net, A_ns, ns, f_t, pi_full_of(pi_t), rhs)
            n_t = norm(c_t, l_t)
            if np.isfinite(n_t) and (n_t <= (1 - 1e-4 * step) * nrm or n_t < 1e-14):
                break
            step *= 0.5
        f, pi_ns, cont, law, dg, nrm = f_t, pi_t, c_t, l_t, dg_t, n_t
    else:
        if np.max(np.abs(cont), initial=0.0) <= opts.tol_flow and np.max(np.abs(law), initial=0.0) <= opts.tol_law_rel * pi_s:
            converged = True
        else:
            msg = msg or f"gas Newton reached {opts.max_it} iterations"
    pi = pi_full_of(pi_ns)
    if np.any(pi < 0):
        converged = False
        msg = (msg + "; " if msg else "") + "negative squared pressure (infeasible pressure drop)"
    P_law = np.sqrt(np.maximum(pi, 0.0))
    Af = A @ f
    slack_supply = float(net.load[net.slack] - Af[net.slack])
    return GasResult(converged=bool(converged), iterations=int(it), f=f, P_gauge=P_law - net.p_offset, P_law=P_law,
                     slack_supply=slack_supply, lam=net.lam(f), K=net.K(f), Re=net.reynolds(f),
                     max_balance=float(np.max(np.abs(cont), initial=0.0)),
                     max_law_kpa2=float(np.max(np.abs(law), initial=0.0)), wall_s=time.perf_counter() - t0,
                     message=msg)
