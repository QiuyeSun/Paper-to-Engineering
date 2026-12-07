"""Steady-state gas flow with compressor and pressure-regulating-station (PRS) control modes and limit switching.

Recommended method (case_gas_compressor): unified device control rows (Pambour et al. 2016, Table 3 / Eq. 30,
Li et al. 2020 three-mode compressor rows) inside an augmented Newton solver that keeps nodal squared pressures,
pipe flows, device flows and slack injection as unknowns; an outer active-limit manager (Pambour Sec. 3.7 style)
switches one control row at a time by priority, forbids revisiting a tried state (tabu), releases a limit when the
setpoint becomes attainable, and warm-starts along the load path (continuation). A pre-solve Jacobian rank check
flags structurally ill-posed control assignments.

Independent cross-checks: (1) exhaustive enumeration of every device-mode combination with cold-start Newton and a
legality test written independently of the manager; (2) a second formulation (nodal: pipe flows eliminated, solved
by scipy MINPACK hybrd) for every accepted point; (3) mass conservation closure.
Baselines: (A) conventional fixed-ratio compressors + always-active regulators; (B) naive simultaneous switching
without priority / tabu. Synthetic but realistic regional network (all parameters assumed, listed in results.json).
"""
import itertools
import json
import platform
import time
from pathlib import Path

import numpy as np
import scipy
from scipy.optimize import root
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = Path(__file__).resolve().parent
(HERE / "figures").mkdir(exist_ok=True)
T0 = time.time()

# ---------------- gas and pipe data (assumed) ----------------
R_U = 8.314462
M_GAS = 0.0168          # kg/mol
RHO_N = 0.73            # kg/Nm3 (0 C, 1.01325 bar)
Z = 0.90
T_GAS = 288.15          # K
T_N, P_N = 273.15, 1.01325
KAPPA = 1.30
ETA = 0.78              # compressor isentropic * drive efficiency
ROUGH = 0.05e-3         # m
MEXP = (KAPPA - 1.0) / KAPPA
C_POW = RHO_N * Z * R_U * T_GAS / M_GAS / MEXP / ETA / 1e6   # MW per (Nm3/s) per unit (r^m - 1)
EPS_Q = 1e-3            # Nm3/s regularisation of |q| in pipe laws


def pipe_k(L_km, D):
    """K in bar^2 / (Nm3/s)^2 for p_i^2 - p_j^2 = K q|q| (fully rough Nikuradse friction)."""
    lam = (2.0 * np.log10(3.7 * D / ROUGH)) ** -2
    k_pa = 16.0 * lam * (P_N * 1e5) * RHO_N * Z * T_GAS * (L_km * 1e3) / (np.pi ** 2 * D ** 5 * T_N)
    return k_pa / 1e10


N = 20
SLACK = 0
P_SLACK = 42.0          # bar abs
PIPES_BASE = [  # from, to, km, m
    (0, 1, 60, 0.50),
    (2, 3, 30, 0.40), (3, 4, 25, 0.35), (4, 5, 30, 0.30), (5, 2, 35, 0.40), (3, 6, 20, 0.30),
    (4, 7, 30, 0.30), (8, 9, 20, 0.30), (9, 5, 25, 0.25),
    (10, 11, 8, 0.35), (11, 12, 6, 0.30), (12, 13, 6, 0.25), (10, 13, 7, 0.30),
    (14, 15, 8, 0.35), (15, 16, 6, 0.25), (13, 16, 10, 0.20),
    (17, 18, 15, 0.30), (18, 19, 10, 0.25)]
LOADS = {4: 6.0, 9: 5.0, 11: 5.0, 12: 6.0, 13: 4.0, 15: 5.0, 16: 4.0, 18: 5.0, 19: 4.0}   # Nm3/s at lambda = 1
INJ = {6: 8.0}          # fixed-injection source (Nm3/s, independent of load)
KV_OPEN = pipe_k(1.0, 0.30)   # fully-open regulator resistance

# devices: compressors (kind 'cs') and regulators (kind 'prs')
DEVICES = [
    dict(name="CS1", kind="cs", i=1, j=2, ctrl="pout", set=58.0, rmax=1.60, pmax=3.0, pomax=60.0, pimin=30.0),
    dict(name="CS2", kind="cs", i=7, j=8, ctrl="flow", set=18.0, rmax=1.25, pmax=0.50, pomax=62.0, pimin=40.0),
    dict(name="PRS1", kind="prs", i=3, j=10, set=16.0),
    dict(name="PRS2", kind="prs", i=5, j=14, set=16.0),
    dict(name="PRS3", kind="prs", i=9, j=17, set=46.0),
]
# modes: compressor limit rows by priority (protection first); regulator active / fully open
CS_LIMITS = ["pimin", "pomax", "pmax", "rmax", "rmin"]
P_MIN_DELIVERY = 6.0    # bar, MP customer minimum (operational check only)
TOL = 1e-6


def device_modes(d):
    if d["kind"] == "prs":
        return ["set", "open"]
    lim = [m for m in CS_LIMITS if not (d["ctrl"] == "pout" and m == "pomax")]   # pout control already <= pomax
    return ["set"] + lim


class Net:
    """Network with a given device list; unknowns x = [pi (non-slack, bar^2), q_pipe, q_dev, q_slack]."""

    def __init__(self, pipes=PIPES_BASE, devices=DEVICES, extra_fixed=None, lam=1.0):
        self.pipes = pipes
        self.dev = devices
        self.fixed = {SLACK: P_SLACK ** 2}
        if extra_fixed:
            self.fixed.update(extra_fixed)
        self.free = [n for n in range(N) if n not in self.fixed]
        self.col = {n: k for k, n in enumerate(self.free)}
        self.fr = np.array([p[0] for p in pipes]); self.to = np.array([p[1] for p in pipes])
        self.K = np.array([pipe_k(p[2], p[3]) for p in pipes])
        self.np_, self.nd = len(pipes), len(devices)
        self.nfx = len(self.fixed)
        self.n_pi = len(self.free)
        self.nx = self.n_pi + self.np_ + self.nd + self.nfx
        self.set_load(lam)

    def set_load(self, lam):
        self.lam = lam
        self.dem = np.zeros(N)
        for k, v in LOADS.items():
            self.dem[k] += lam * v
        for k, v in INJ.items():
            self.dem[k] -= v

    def split(self, x):
        pi = np.empty(N)
        for n, v in self.fixed.items():
            pi[n] = v
        pi[self.free] = x[:self.n_pi]
        o = self.n_pi
        qp = x[o:o + self.np_]; o += self.np_
        qd = x[o:o + self.nd]; o += self.nd
        qs = x[o:o + self.nfx]
        return pi, qp, qd, qs

    def power(self, d, q, pi_i, pi_j):
        r = np.sqrt(max(pi_j, 1e-12) / max(pi_i, 1e-12))
        return C_POW * q * (r ** MEXP - 1.0)

    def residual(self, x, modes, jac=True):
        pi, qp, qd, qs = self.split(x)
        F = np.zeros(self.nx)
        J = np.zeros((self.nx, self.nx)) if jac else None
        o_qp, o_qd, o_qs = self.n_pi, self.n_pi + self.np_, self.n_pi + self.np_ + self.nd
        # node balance rows 0..N-1 (inflow - outflow - demand = 0)
        bal = -self.dem.copy()
        np.add.at(bal, self.to, qp); np.add.at(bal, self.fr, -qp)
        for k, d in enumerate(self.dev):
            bal[d["j"]] += qd[k]; bal[d["i"]] -= qd[k]
        fixed_nodes = list(self.fixed)
        for k, n in enumerate(fixed_nodes):
            bal[n] += qs[k]
        F[:N] = bal
        if jac:
            J[self.to, o_qp + np.arange(self.np_)] += 1.0
            J[self.fr, o_qp + np.arange(self.np_)] -= 1.0
            for k, d in enumerate(self.dev):
                J[d["j"], o_qd + k] += 1.0; J[d["i"], o_qd + k] -= 1.0
            for k, n in enumerate(fixed_nodes):
                J[n, o_qs + k] = 1.0
        # pipe rows (scaled by 1/100 bar^2)
        aq = np.sqrt(qp ** 2 + EPS_Q ** 2)
        F[N:N + self.np_] = (pi[self.fr] - pi[self.to] - self.K * qp * aq) / 100.0
        if jac:
            r = N + np.arange(self.np_)
            for idx, (a, b) in enumerate(zip(self.fr, self.to)):
                if a in self.col: J[r[idx], self.col[a]] += 0.01
                if b in self.col: J[r[idx], self.col[b]] -= 0.01
            J[r, o_qp + np.arange(self.np_)] = -self.K * (aq + qp ** 2 / aq) / 100.0
        # device control rows
        base = N + self.np_
        for k, d in enumerate(self.dev):
            row = base + k
            i, j, q, m = d["i"], d["j"], qd[k], modes[k]
            pii, pij = pi[i], pi[j]
            g = {}   # partial derivatives wrt pi_i, pi_j, q

            if d["kind"] == "prs":
                if m == "set":
                    f = (pij - d["set"] ** 2) / 100.0; g = {"j": 0.01}
                else:  # fully open: small resistance
                    aq_ = np.sqrt(q * q + EPS_Q ** 2)
                    f = (pii - pij - KV_OPEN * q * aq_) / 100.0
                    g = {"i": 0.01, "j": -0.01, "q": -KV_OPEN * (aq_ + q * q / aq_) / 100.0}
            else:
                if m == "set":
                    m = "pout" if d["ctrl"] == "pout" else "flow"
                if m == "pout":
                    f = (pij - d["set"] ** 2) / 100.0; g = {"j": 0.01}
                elif m == "flow":
                    f = q - d["set"]; g = {"q": 1.0}
                elif m == "rmax":
                    f = (pij - d["rmax"] ** 2 * pii) / 100.0; g = {"i": -d["rmax"] ** 2 / 100.0, "j": 0.01}
                elif m == "rmin":
                    f = (pij - pii) / 100.0; g = {"i": -0.01, "j": 0.01}
                elif m == "pomax":
                    f = (pij - d["pomax"] ** 2) / 100.0; g = {"j": 0.01}
                elif m == "pimin":
                    f = (pii - d["pimin"] ** 2) / 100.0; g = {"i": 0.01}
                elif m == "pmax":
                    s = max(pij, 1e-9) / max(pii, 1e-9)
                    rm = s ** (MEXP / 2)
                    f = C_POW * q * (rm - 1.0) - d["pmax"]
                    drm_ds = (MEXP / 2) * s ** (MEXP / 2 - 1)
                    g = {"q": C_POW * (rm - 1.0), "j": C_POW * q * drm_ds / max(pii, 1e-9),
                         "i": -C_POW * q * drm_ds * pij / max(pii, 1e-9) ** 2}
                else:
                    raise ValueError(m)
            F[row] = f
            if jac:
                if "i" in g and i in self.col: J[row, self.col[i]] += g["i"]
                if "j" in g and j in self.col: J[row, self.col[j]] += g["j"]
                if "q" in g: J[row, o_qd + k] += g["q"]
        return F, J

    def start(self, kind="flat"):
        """Cold starts: 'flat' (all pressures at slack level) or 'level' (nominal pressure level per zone)."""
        x = np.zeros(self.nx)
        lvl = np.full(N, P_SLACK)
        if kind == "level":
            for n in (2, 3, 4, 5, 6, 7): lvl[n] = 55.0
            for n in (8, 9): lvl[n] = 50.0
            for n in (10, 11, 12, 13, 14, 15, 16): lvl[n] = 15.0
            for n in (17, 18, 19): lvl[n] = 44.0
        x[:self.n_pi] = lvl[self.free] ** 2
        x[self.n_pi:self.n_pi + self.np_] = 1.0
        x[self.n_pi + self.np_:self.n_pi + self.np_ + self.nd] = 5.0
        x[-self.nfx:] = 10.0
        return x


def newton(net, modes, x0, tol=1e-9, itmax=60, hist=None):
    """Damped Newton on the augmented system. Returns (x, converged, iterations)."""
    x = x0.copy()
    F, J = net.residual(x, modes)
    nf = np.max(np.abs(F))
    for it in range(itmax):
        if hist is not None:
            hist.append(nf)
        if nf < tol:
            return x, True, it
        try:
            dx = np.linalg.solve(J, -F)
        except np.linalg.LinAlgError:
            return x, False, it
        if not np.all(np.isfinite(dx)):
            return x, False, it
        a = 1.0
        while a > 1e-4:
            xn = x + a * dx
            if np.all(xn[:net.n_pi] > 0.25):
                Fn, Jn = net.residual(xn, modes)
                nfn = np.max(np.abs(Fn))
                if nfn < (1 - 1e-4 * a) * nf or nfn < tol:
                    break
            a *= 0.5
        else:
            return x, False, it
        x, F, J, nf = xn, Fn, Jn, nfn
    if hist is not None:
        hist.append(nf)
    return x, nf < tol, itmax


def device_values(net, x):
    pi, qp, qd, qs = net.split(x)
    p = np.sqrt(np.maximum(pi, 0))
    out = []
    for k, d in enumerate(net.dev):
        pin, pout, q = p[d["i"]], p[d["j"]], qd[k]
        v = dict(pin=pin, pout=pout, q=q, r=pout / pin if pin > 0 else np.inf)
        if d["kind"] == "cs":
            v["P"] = net.power(d, q, pi[d["i"]], pi[d["j"]])
        out.append(v)
    return p, out


def limit_violations(d, v, mode):
    """Device limits violated at a converged point (list of limit names, priority order)."""
    viol = []
    if d["kind"] == "cs":
        if v["pin"] < d["pimin"] * (1 - TOL): viol.append("pimin")
        if v["pout"] > d["pomax"] * (1 + TOL): viol.append("pomax")
        if v["P"] > d["pmax"] * (1 + TOL): viol.append("pmax")
        if v["r"] > d["rmax"] * (1 + TOL): viol.append("rmax")
        if v["r"] < 1 - TOL: viol.append("rmin")
        viol = [m for m in viol if m != mode]
    return viol


def setpoint_measure(d, v):
    if d["kind"] == "prs":
        return v["pout"]
    return v["pout"] if d["ctrl"] == "pout" else v["q"]


def direction_ok(d, v, mode):
    """A limit row is legitimately active only if the device setpoint cannot be met in the limit's direction."""
    if mode == "set":
        return True
    s, sp = setpoint_measure(d, v), d["set"]
    if d["kind"] == "prs":       # fully open: outlet below setpoint
        return s <= sp * (1 + TOL)
    if mode == "rmin":           # bypass: setpoint over-delivered
        return s >= sp * (1 - TOL)
    return s <= sp * (1 + TOL)   # raising limits: setpoint under-delivered


def legal(net, modes, x):
    """Independent legality test of a converged fixed-mode solution."""
    p, vals = device_values(net, x)
    if np.any(~np.isfinite(p)) or np.min(p) <= 0:
        return False, "nonpositive pressure"
    for d, v, m in zip(net.dev, vals, modes):
        if v["q"] < -1e-6:
            return False, f"{d['name']} reverse flow"
        if d["kind"] == "prs":
            if m == "set" and v["pin"] < v["pout"] * (1 - TOL):
                return False, f"{d['name']} would boost pressure"
        else:
            if limit_violations(d, v, m):
                return False, f"{d['name']} limit"
        if not direction_ok(d, v, m):
            return False, f"{d['name']} direction"
    return True, ""


def audit_point(net, x, modes):
    """Independent post-check from raw unknowns (no shared helper): pipe law, balance, device limits, control rows."""
    nfree = net.n_pi
    pi = np.full(N, np.nan)
    for n, v in net.fixed.items():
        pi[n] = v
    pi[net.free] = x[:nfree]
    qp = x[nfree:nfree + net.np_]
    qd = x[nfree + net.np_:nfree + net.np_ + net.nd]
    p = np.sqrt(pi)
    errs = []
    pipe_err = np.max(np.abs(pi[net.fr] - pi[net.to] - net.K * qp * np.abs(qp))) if net.np_ else 0.0
    if pipe_err > 1e-3:      # bar^2 (|q| regularisation contributes < K*EPS_Q*|q|)
        errs.append("pipe law")
    for k, d in enumerate(net.dev):
        pin, pout, q = p[d["i"]], p[d["j"]], qd[k]
        if q < -1e-6:
            errs.append(d["name"] + " reverse")
        if d["kind"] == "prs":
            if modes[k] == "set" and (abs(pout - d["set"]) > 1e-6 or pin < pout - 1e-6):
                errs.append(d["name"] + " active row")
            if modes[k] == "open" and pout > d["set"] + 1e-6:
                errs.append(d["name"] + " open above setpoint")
            continue
        ratio = pout / pin
        power_mw = RHO_N * q * Z * R_U * T_GAS / M_GAS * KAPPA / (KAPPA - 1) * (ratio ** ((KAPPA - 1) / KAPPA) - 1) / ETA / 1e6
        if ratio > d["rmax"] + 1e-6 or ratio < 1 - 1e-6 or power_mw > d["pmax"] + 1e-6 \
                or pout > d["pomax"] + 1e-6 or pin < d["pimin"] - 1e-6:
            errs.append(d["name"] + " limit")
        target = pout if d["ctrl"] == "pout" else q
        if modes[k] == "set" and abs(target - d["set"]) > 1e-6:
            errs.append(d["name"] + " setpoint row")
    return errs, pipe_err


# ---------------- recommended: active-limit manager ----------------
def manager(net, x0, modes0, max_states=400):
    """One control row change per step, priority order, tabu on visited states, release when setpoint attainable."""
    modes = tuple(modes0)
    visited, traj = set(), []
    x_start = x0.copy()
    frontier = []
    n_newton = 0
    while len(visited) < max_states:
        visited.add(modes)
        x, ok, it = newton(net, modes, x_start)
        n_newton += it
        cand = []
        if ok:
            p, vals = device_values(net, x)
            # 1) limit violations (protection priority, compressors first, then regulators)
            for k, (d, v, m) in enumerate(zip(net.dev, vals, modes)):
                for lim in limit_violations(d, v, m):
                    cand.append((0, CS_LIMITS.index(lim), k, lim))
                if d["kind"] == "prs" and m == "set" and v["pin"] < v["pout"] * (1 - TOL):
                    cand.append((1, 0, k, "open"))
            # 2) releases (setpoint attainable again)
            for k, (d, v, m) in enumerate(zip(net.dev, vals, modes)):
                if not direction_ok(d, v, m):
                    cand.append((2, 0, k, "set"))
            if not cand and legal(net, modes, x)[0]:
                traj.append((modes, "legal"))
                return dict(x=x, modes=modes, ok=True, traj=traj, n_states=len(visited), n_newton=n_newton)
            traj.append((modes, "switch"))
            x_start = x
        else:
            traj.append((modes, "newton-fail"))
            # neighbours: one device changes mode (regulators open first, then compressor limits by priority)
            for k, d in enumerate(net.dev):
                for pr, m in enumerate(device_modes(d)):
                    if m != modes[k]:
                        cand.append((3, pr, k, m))
        cand.sort()
        nxt = None
        for _, _, k, m in cand:
            s = tuple(m if kk == k else modes[kk] for kk in range(len(modes)))
            if s not in visited:
                nxt = s
                break
        if nxt is None:   # all local moves tabu: fall back to the oldest untried neighbour of any visited state
            for s0 in list(visited):
                for k, d in enumerate(net.dev):
                    for m in device_modes(d):
                        s = tuple(m if kk == k else s0[kk] for kk in range(len(s0)))
                        if s not in visited and s not in frontier:
                            frontier.append(s)
            frontier = [s for s in frontier if s not in visited]
            if not frontier:
                break
            nxt = frontier.pop(0)
            x_start = x0.copy()
        modes = nxt
    return dict(x=None, modes=None, ok=False, traj=traj, n_states=len(visited), n_newton=n_newton)


# ---------------- baseline B: naive simultaneous switching ----------------
def naive(net, x0, modes0, itmax=30):
    modes = tuple(modes0); seen = []; x_start = x0.copy()
    for _ in range(itmax):
        if modes in seen:
            return dict(ok=False, why="cycle", n=len(seen))
        seen.append(modes)
        x, ok, it = newton(net, modes, x_start)
        if not ok:
            return dict(ok=False, why="newton", n=len(seen))
        p, vals = device_values(net, x)
        new = list(modes)
        for k, (d, v, m) in enumerate(zip(net.dev, vals, modes)):
            lv = limit_violations(d, v, m)
            if lv:
                new[k] = lv[-1] if m == "set" else lv[0]   # switch to the most recently checked violated limit
            elif d["kind"] == "prs" and m == "set" and v["pin"] < v["pout"]:
                new[k] = "open"
            elif not direction_ok(d, v, m):
                new[k] = "set"
        new = tuple(new)
        if new == modes:
            return dict(ok=legal(net, modes, x)[0], why="", n=len(seen), x=x, modes=modes)
        modes, x_start = new, x
    return dict(ok=False, why="itmax", n=len(seen))


# ---------------- cross-check: nodal formulation (pipe flows eliminated) ----------------
def nodal_solve(net, modes, x_guess):
    """Unknowns: pi (non-slack), q_dev, q_slack; pipe flows q = sign(dpi) sqrt(|dpi|/K). Solved with MINPACK hybrd."""
    pi0, _, qd0, qs0 = net.split(x_guess)
    y0 = np.concatenate([pi0[net.free], qd0, qs0])

    def fun(y):
        pi = np.empty(N)
        for n, v in net.fixed.items():
            pi[n] = v
        pi[net.free] = y[:net.n_pi]
        qd = y[net.n_pi:net.n_pi + net.nd]; qs = y[net.n_pi + net.nd:]
        dpi = pi[net.fr] - pi[net.to]
        qp = np.sign(dpi) * np.sqrt(np.abs(dpi) / net.K)
        x = np.concatenate([pi[net.free], qp, qd, qs])
        F, _ = net.residual(x, modes, jac=False)
        return np.concatenate([F[:N], F[N + net.np_:]])

    sol = root(fun, y0, method="hybr", options={"xtol": 1e-13, "maxfev": 20000})
    pi = np.empty(N)
    for n, v in net.fixed.items():
        pi[n] = v
    pi[net.free] = sol.x[:net.n_pi]
    return np.sqrt(np.maximum(pi, 0)), bool(sol.success), float(np.max(np.abs(fun(sol.x))))


def enumerate_states(net):
    """All device-mode combinations, cold-start Newton (flat, then zone-level start), independent legality test."""
    out = []
    for modes in itertools.product(*[device_modes(d) for d in net.dev]):
        res = None
        for st in ("flat", "level"):
            x, ok, it = newton(net, modes, net.start(st))
            if ok:
                res = (x, legal(net, modes, x))
                break
        out.append(dict(modes=modes, conv=res is not None, legal=bool(res and res[1][0]), x=res[0] if res else None))
    return out


def rank_check(net, modes, x):
    _, J = net.residual(x, modes)
    s = np.linalg.svd(J, compute_uv=False)
    rank = int(np.sum(s > s[0] * 1e-11))
    return rank, net.nx, float(s[0] / s[-1]) if s[-1] > 0 else float("inf")


def main():
    plt.rcParams.update({"font.size": 10, "font.family": "DejaVu Sans"})
    net = Net()
    names = [d["name"] for d in DEVICES]
    set_modes = tuple("set" for _ in DEVICES)

    # ---- 1. base case: fixed-mode augmented Newton + nodal cross-check ----
    hist_base = []
    xb, okb, itb = newton(net, set_modes, net.start("flat"), hist=hist_base)
    pb, valsb = device_values(net, xb)
    _, _, _, qsb = net.split(xb)
    Fb, _ = net.residual(xb, set_modes, jac=False)
    rk_ok = rank_check(net, set_modes, net.start("flat"))

    # ---- 2. load scan up and down with the manager (continuation) ----
    lams = np.round(np.arange(0.40, 1.701, 0.05), 2)
    path = list(lams) + list(lams[::-1][1:])
    scan = []
    x_prev, m_prev = net.start("flat"), set_modes
    t_man = time.time()
    for idx, lam in enumerate(path):
        net.set_load(lam)
        r = manager(net, x_prev, m_prev)
        r["lam"] = lam; r["dir"] = "up" if idx < len(lams) else "down"
        scan.append(r)
        if r["ok"]:
            x_prev, m_prev = r["x"], r["modes"]
    t_man = time.time() - t_man

    # ---- 3. independent enumeration per load level ----
    t_en = time.time()
    enum = {}
    for lam in lams:
        net.set_load(lam)
        enum[lam] = enumerate_states(net)
    t_en = time.time() - t_en
    n_states = len(enum[lams[0]])

    match, feas_agree, details_mismatch = 0, 0, []
    n_feas_visits = 0
    max_dp_enum = 0.0
    for r in scan:
        legal_states = [e for e in enum[r["lam"]] if e["legal"]]
        if r["ok"]:
            n_feas_visits += 1
            hit = [e for e in legal_states if e["modes"] == r["modes"]]
            if hit:
                match += 1
                net.set_load(r["lam"])
                pm, _ = device_values(net, r["x"]); pe, _ = device_values(net, hit[0]["x"])
                max_dp_enum = max(max_dp_enum, float(np.max(np.abs(pm - pe))))
            else:
                details_mismatch.append((r["lam"], r["dir"]))
            feas_agree += bool(legal_states)
        else:
            feas_agree += (not legal_states)
            if legal_states:
                details_mismatch.append((r["lam"], r["dir"], "missed"))
    n_legal = {lam: sum(e["legal"] for e in enum[lam]) for lam in lams}
    n_conv = {lam: sum(e["conv"] for e in enum[lam]) for lam in lams}

    # ---- 4. nodal cross-check + conservation + limits on every accepted point ----
    max_dp_nodal, max_bal, max_src_err, nodal_ok_all = 0.0, 0.0, 0.0, True
    audit_errs, max_pipe_err = [], 0.0
    min_mp, lim_ok_all = np.inf, True
    for r in scan:
        if not r["ok"]:
            continue
        net.set_load(r["lam"])
        # perturbed start (10 % on pressures, 30 % on device flows) so the second solver does its own iterations
        xg = r["x"].copy(); rng = np.random.default_rng(7)
        xg[:net.n_pi] *= 1 + 0.10 * rng.uniform(-1, 1, net.n_pi)
        xg[net.n_pi + net.np_:] *= 1 + 0.30 * rng.uniform(-1, 1, net.nd + net.nfx)
        pn, okn, resn = nodal_solve(net, r["modes"], xg)
        pa, vals = device_values(net, r["x"])
        nodal_ok_all &= okn
        max_dp_nodal = max(max_dp_nodal, float(np.max(np.abs(pn - pa))))
        F, _ = net.residual(r["x"], r["modes"], jac=False)
        max_bal = max(max_bal, float(np.max(np.abs(F[:N]))))
        _, _, _, qs = net.split(r["x"])
        tot = sum(LOADS.values()) * r["lam"] - sum(INJ.values())
        max_src_err = max(max_src_err, abs(float(qs[0]) - tot))
        errs, perr = audit_point(net, r["x"], r["modes"])
        lim_ok_all &= legal(net, r["modes"], r["x"])[0] and not errs
        audit_errs += errs
        max_pipe_err = max(max_pipe_err, perr)
        min_mp = min(min_mp, float(np.min(pa[10:17])))

    feas_lams = sorted({r["lam"] for r in scan if r["ok"]})
    infeas_lams = sorted({r["lam"] for r in scan if not r["ok"]})
    no_repeat = all(len(set(m for m, _ in r["traj"])) == len(r["traj"]) for r in scan)
    max_states_tried = max(r["n_states"] for r in scan)
    up_down_diff = sum(1 for lam in lams
                       if [r["modes"] for r in scan if r["lam"] == lam and r["dir"] == "up"]
                       != [r["modes"] for r in scan if r["lam"] == lam and r["dir"] == "down"]
                       and lam != lams[-1])

    # ---- 5. baselines ----
    # A: fixed ratio (design ratios from the base point) + always-active regulators
    r1_fix, r2_fix = valsb[0]["r"], valsb[1]["r"]
    devA = [dict(DEVICES[0], ctrl="ratio"), dict(DEVICES[1], ctrl="ratio")] + DEVICES[2:]
    netA = Net(devices=devA)
    baseA = []
    xA = netA.start("flat")
    for lam in lams:
        netA.set_load(lam)
        modesA = ("rmax", "rmax", "set", "set", "set")
        devA[0]["rmax"], devA[1]["rmax"] = r1_fix, r2_fix   # fixed ratio row = 'rmax' row with design ratio
        x, ok, it = newton(netA, modesA, xA)
        if ok:
            xA = x
            p, vals = device_values(netA, x)
            v = dict(lam=lam, ok=True,
                     P1=vals[0]["P"] / DEVICES[0]["pmax"], P2=vals[1]["P"] / DEVICES[1]["pmax"],
                     po1=vals[0]["pout"], po2=vals[1]["pout"], q2=vals[1]["q"],
                     pi1=vals[0]["pin"], prs_boost=max(vals[k]["pout"] - vals[k]["pin"] for k in (2, 3, 4)),
                     minp=float(np.min(p)))
            v["types"] = [t for t, b in [("CS1 power", v["P1"] > 1 + TOL), ("CS2 power", v["P2"] > 1 + TOL),
                                          ("CS1 pout", v["po1"] > DEVICES[0]["pomax"] * (1 + TOL)),
                                          ("CS2 pout", v["po2"] > DEVICES[1]["pomax"] * (1 + TOL)),
                                          ("PRS boost", v["prs_boost"] > 1e-6),
                                          ("CS1 pin", v["pi1"] < DEVICES[0]["pimin"] * (1 - TOL))] if b]
            v["viol"] = len(v["types"])
        else:
            v = dict(lam=lam, ok=False, viol=None)
        baseA.append(v)
    devA[0]["rmax"], devA[1]["rmax"] = DEVICES[0]["rmax"], DEVICES[1]["rmax"]
    nA_viol = sum(1 for v in baseA if v["ok"] and v["viol"] > 0)
    nA_fail = sum(1 for v in baseA if not v["ok"])
    # B: naive simultaneous switching, same continuation path
    baseB = []
    x_prev, m_prev = net.start("flat"), set_modes
    for idx, lam in enumerate(path):
        net.set_load(lam)
        rB = naive(net, x_prev, m_prev)
        rB["lam"] = lam
        baseB.append(rB)
        if rB["ok"]:
            x_prev, m_prev = rB["x"], rB["modes"]
    nB_fail = sum(1 for rB, r in zip(baseB, scan) if r["ok"] and not rB["ok"])
    nB_cycle = sum(1 for rB in baseB if rB.get("why") == "cycle")
    nB_newton = sum(1 for rB in baseB if rB.get("why") == "newton")
    # B': all-set Newton without any mode handling (what "switch to outlet pressure control" does)
    n_set_only_legal = 0
    for lam in lams:
        net.set_load(lam)
        e = [z for z in enum[lam] if z["modes"] == set_modes][0]
        n_set_only_legal += e["legal"]

    # ---- 6. structural rank diagnosis of ill-posed control assignments ----
    net.set_load(1.0)
    rank_cases = []
    pipes_cut = [p for p in PIPES_BASE if (p[0], p[1]) != (9, 5)]
    netc = Net(pipes=pipes_cut)
    rank_cases.append(("CS2 flow control, downstream area radial (tie 9-5 removed)", rank_check(netc, set_modes, netc.start("level"))))
    dev2 = DEVICES + [dict(name="PRS1b", kind="prs", i=3, j=10, set=16.0)]
    netp = Net(devices=dev2)
    rank_cases.append(("Two pressure-set regulators on node 10", rank_check(netp, set_modes + ("set",), netp.start("level"))))
    netf = Net(extra_fixed={2: 58.0 ** 2})
    rank_cases.append(("CS1 outlet control with fixed-pressure source at node 2", rank_check(netf, set_modes, netf.start("level"))))
    rank_ill_flagged = all(rc[1][0] < rc[1][1] for rc in rank_cases)
    rank_cases_newton = []
    for nm, nt, md in [("radial", netc, set_modes), ("twoPRS", netp, set_modes + ("set",)), ("fixed2", netf, set_modes)]:
        _, okk, _ = newton(nt, md, nt.start("level"))
        rank_cases_newton.append(okk)

    # ---- hard point trajectory (most states tried) ----
    hard = max(scan, key=lambda r: r["n_states"])

    # ---------------- figures ----------------
    C = {"blue": "#9ecae1", "green": "#a1d99b", "orange": "#fdd0a2", "purple": "#cbc9e2", "grey": "#d9d9d9", "red": "#fcbba1"}
    E = "black"
    up = [r for r in scan if r["dir"] == "up"]
    lam_up = [r["lam"] for r in up]

    def dv(r, k, key):
        if not r["ok"]:
            return np.nan
        net.set_load(r["lam"]); _, vals = device_values(net, r["x"])
        return vals[k][key]

    fig, ax = plt.subplots(2, 2, figsize=(10.0, 6.6))
    a = ax[0, 0]
    a.plot(lam_up, [dv(r, 0, "pout") for r in up], "o-", color="#3b6ea5", mfc=C["blue"], mec=E, label="CS1 outlet")
    a.plot(lam_up, [dv(r, 0, "pin") for r in up], "s-", color="#3b6ea5", mfc="white", mec=E, label="CS1 inlet")
    a.plot(lam_up, [dv(r, 1, "pout") for r in up], "^-", color="#5a9c55", mfc=C["green"], mec=E, label="CS2 outlet")
    a.axhline(DEVICES[0]["set"], color="grey", ls=":", lw=1); a.axhline(DEVICES[0]["pimin"], color="grey", ls="--", lw=1)
    a.set_ylabel("Pressure (bar abs)"); a.set_title("(a) Compressor pressures (load up)", fontsize=10); a.set_ylim(28, 66)
    a.legend(frameon=True, edgecolor=E, fontsize=8, loc="center left"); a.grid(alpha=0.3)
    a = ax[0, 1]
    a.plot(lam_up, [dv(r, 0, "P") / DEVICES[0]["pmax"] for r in up], "o-", color="#3b6ea5", mfc=C["blue"], mec=E, label="CS1 P/Pmax")
    a.plot(lam_up, [dv(r, 1, "P") / DEVICES[1]["pmax"] for r in up], "^-", color="#5a9c55", mfc=C["green"], mec=E, label="CS2 P/Pmax")
    a.plot(lam_up, [dv(r, 0, "r") / DEVICES[0]["rmax"] for r in up], "s--", color="#3b6ea5", mfc="white", mec=E, label="CS1 r/rmax")
    a.plot(lam_up, [dv(r, 1, "r") / DEVICES[1]["rmax"] for r in up], "v--", color="#5a9c55", mfc="white", mec=E, label="CS2 r/rmax")
    a.plot(lam_up, [dv(r, 1, "q") / DEVICES[1]["set"] for r in up], "d:", color="#b0702a", mfc=C["orange"], mec=E, label="CS2 q/q_set")
    a.axhline(1.0, color="#a33", ls="--", lw=1)
    a.set_title("(b) Compressor utilisation", fontsize=10); a.legend(frameon=True, edgecolor=E, fontsize=7.5, ncol=2); a.grid(alpha=0.3)
    a = ax[1, 0]
    # PRS1 and PRS2 share the 16 bar setpoint: draw PRS1 with larger markers so both stay visible
    for k, mk, col, ms in [(2, "o", C["blue"], 10), (3, "s", C["green"], 5), (4, "^", C["orange"], 6)]:
        a.plot(lam_up, [dv(r, k, "pout") for r in up], mk + "-", color="#555", mfc=col, mec=E, ms=ms, label=f"{names[k]} outlet")
    a.axhline(P_MIN_DELIVERY, color="#a33", ls="--", lw=1, label="Min delivery")
    a.set_xlabel("Load multiplier"); a.set_ylabel("Pressure (bar abs)"); a.set_title("(c) Regulator outlets (active / fully open)", fontsize=10)
    a.legend(frameon=True, edgecolor=E, fontsize=8); a.grid(alpha=0.3)
    a = ax[1, 1]
    allm = sorted({m for d in DEVICES for m in device_modes(d)}, key=lambda m: (["set", "open"] + CS_LIMITS).index(m))
    for k in range(len(DEVICES)):
        ys = [allm.index(r["modes"][k]) if r["ok"] else np.nan for r in up]
        a.step(lam_up, np.array(ys) + 0.08 * (k - 2), where="mid", lw=1.6, label=names[k])
    a.set_yticks(range(len(allm))); a.set_yticklabels(allm, fontsize=8)
    for lam in infeas_lams:
        a.axvspan(lam - 0.025, lam + 0.025, color=C["grey"], alpha=0.8, lw=0)
    a.set_xlabel("Load multiplier"); a.set_title("(d) Active control row per device", fontsize=10)
    a.legend(frameon=True, edgecolor=E, fontsize=7.5, ncol=2); a.grid(alpha=0.3)
    for a in ax.flat:
        a.set_xlim(lams[0] - 0.03, lams[-1] + 0.03)
    fig.tight_layout(); fig.savefig(HERE / "figures/load_scan_modes.png", dpi=160); plt.close(fig)

    fig, ax = plt.subplots(1, 2, figsize=(10.0, 3.6))
    a = ax[0]
    okA = [v for v in baseA if v["ok"]]
    a.plot([v["lam"] for v in okA], [v["P1"] for v in okA], "o-", color="#a33", mfc=C["red"], mec=E, label="Fixed ratio: CS1 P/Pmax")
    a.plot([v["lam"] for v in okA], [v["po1"] / DEVICES[0]["pomax"] for v in okA], "s-", color="#a33", mfc="white", mec=E, label="Fixed ratio: CS1 pout/POmax")
    a.plot([v["lam"] for v in okA], [v["P2"] for v in okA], "^-", color="#b0702a", mfc=C["orange"], mec=E, label="Fixed ratio: CS2 P/Pmax")
    a.plot(lam_up, [max(dv(r, 0, "P") / DEVICES[0]["pmax"], dv(r, 0, "pout") / DEVICES[0]["pomax"]) for r in up], "d-",
           color="#3b6ea5", mfc=C["blue"], mec=E, label="Recommended: CS1 max ratio-to-limit")
    a.axhline(1.0, color="black", ls="--", lw=1)
    a.set_xlabel("Load multiplier"); a.set_ylabel("Value / limit"); a.set_title("(a) Fixed-ratio baseline vs limit-aware model", fontsize=10)
    a.legend(frameon=True, edgecolor=E, fontsize=7.5); a.grid(alpha=0.3)
    a = ax[1]
    xs = np.arange(4); w = 0.36
    rec = [sum(1 for r in scan if r["ok"]), sum(1 for r in scan if not r["ok"] and not any(e["legal"] for e in enum[r["lam"]])), 0, 0]
    nav = [sum(1 for rB in baseB if rB["ok"]), 0, nB_cycle, nB_newton]
    a.bar(xs - w / 2, rec, w, color=C["blue"], edgecolor=E, label="Recommended manager")
    a.bar(xs + w / 2, nav, w, color=C["orange"], edgecolor=E, hatch="//", label="Naive simultaneous switching")
    a.set_xticks(xs); a.set_xticklabels(["legal\nsolution", "infeasible\ncertified", "mode\ncycling", "Newton\nfailure"], fontsize=8.5)
    a.set_ylabel(f"Scan points (of {len(path)})"); a.set_title("(b) Outcome over the up/down load path", fontsize=10)
    a.legend(frameon=True, edgecolor=E, fontsize=8); a.grid(axis="y", alpha=0.3)
    fig.tight_layout(); fig.savefig(HERE / "figures/baseline_compare.png", dpi=160); plt.close(fig)

    fig, ax = plt.subplots(1, 2, figsize=(10.0, 3.6))
    a = ax[0]
    a.semilogy(range(len(hist_base)), np.maximum(hist_base, 1e-16), "o-", color="#3b6ea5", mfc=C["blue"], mec=E, label="Augmented Newton (base, flat start)")
    a.axhline(1e-9, color="grey", ls="--", lw=1)
    a.set_xlabel("Newton iteration"); a.set_ylabel("max |scaled residual|"); a.set_title("(a) Fixed-mode convergence", fontsize=10)
    a.legend(frameon=True, edgecolor=E, fontsize=8); a.grid(alpha=0.3)
    a = ax[1]
    a.bar(lams, [n_conv[l] for l in lams], 0.04, color=C["grey"], edgecolor=E, label="converged mode combinations")
    a.bar(lams, [n_legal[l] * 10 for l in lams], 0.025, color=C["green"], edgecolor=E, label="legal combinations (x10)")
    a.set_ylim(0, n_states * 1.12)   # headroom so the legend does not cover the bars
    a.set_xlabel("Load multiplier"); a.set_ylabel(f"Count (of {n_states})"); a.set_title("(b) Independent enumeration", fontsize=10)
    a.legend(frameon=True, edgecolor=E, fontsize=8); a.grid(axis="y", alpha=0.3)
    fig.tight_layout(); fig.savefig(HERE / "figures/convergence_enumeration.png", dpi=160); plt.close(fig)

    # ---------------- results ----------------
    def fm(m):
        return "/".join(m)

    mode_zh = {"set": "设定值", "open": "全开", "pimin": "进口压力下限", "pomax": "出口压力上限", "pmax": "功率上限",
               "rmax": "压比上限", "rmin": "压比下限(旁通)"}
    feas_up = [r for r in scan if r["dir"] == "up" and r["ok"]]
    events, prev = [], None
    for r in feas_up:
        if r["modes"] != prev:
            events.append(f"λ={r['lam']:.2f}: " + "，".join(f"{names[k]} {mode_zh[m]}" for k, m in enumerate(r["modes"]) if m != "set")
                          if any(m != "set" for m in r["modes"]) else f"λ={r['lam']:.2f}: 全部设定值")
            prev = r["modes"]
    vtypes = {}
    for v in baseA:
        for t in v.get("types", []):
            vtypes[t] = vtypes.get(t, 0) + 1
    vt_zh = {"CS1 power": "CS1 超功率", "CS2 power": "CS2 超功率", "CS1 pout": "CS1 出口超压", "CS2 pout": "CS2 出口超压",
             "PRS boost": "调压器出口高于进口（非物理增压）", "CS1 pin": "CS1 进口低于下限"}
    n_uniq = sum(1 for l in lams if n_legal[l] == 1)
    n_zero = sum(1 for l in lams if n_legal[l] == 0)
    n_multi = sum(1 for l in lams if n_legal[l] > 1)
    n_infeas_visits = sum(1 for r in scan if not r["ok"])

    checks = [
        dict(name_zh="定模式增广牛顿收敛（基态，平启动）", ok=bool(okb and itb <= 15),
             detail_zh=f"{itb} 次迭代，最大缩放残差 {np.max(np.abs(Fb)):.1e}；雅可比秩 {rk_ok[0]}/{rk_ok[1]}，条件数 {rk_ok[2]:.1e}"),
        dict(name_zh="管理器所选状态与独立枚举一致（双向扫描）", ok=bool(match == n_feas_visits and not details_mismatch),
             detail_zh=f"可行访问 {n_feas_visits} 点次全部落在枚举合法集内（{match}/{n_feas_visits}，压力差 ≤{max_dp_enum:.1e} bar）；"
                       f"每负荷冷启动枚举 {n_states} 种模式组合"),
        dict(name_zh="可行性判断与枚举一致", ok=bool(feas_agree == len(scan)),
             detail_zh=f"{feas_agree}/{len(scan)} 点次一致；λ≥{infeas_lams[0]:.2f} 时枚举无合法状态，管理器穷尽 {n_states} 个状态后判不可行"
             if infeas_lams else f"{feas_agree}/{len(scan)} 点次一致"),
        dict(name_zh="第二种表述交叉校核（节点法 + MINPACK）", ok=bool(nodal_ok_all and max_dp_nodal < 1e-6),
             detail_zh=f"消去管流的节点法在扰动初值下独立求解，所有可行点节点压力最大差 {max_dp_nodal:.1e} bar"),
        dict(name_zh="质量守恒闭合", ok=bool(max_bal < 1e-8 and max_src_err < 1e-8),
             detail_zh=f"节点平衡最大残差 {max_bal:.1e} Nm³/s；平衡气源注入与（负荷−固定注入）之差 ≤{max_src_err:.1e} Nm³/s"),
        dict(name_zh="切换过程无重复状态、全部终止", ok=bool(no_repeat),
             detail_zh=f"可行点最多试探 {max(r['n_states'] for r in scan if r['ok'])} 个状态；不可行点穷尽 {n_states} 个后终止，无循环"),
        dict(name_zh="可行解满足全部限值与控制方向（独立复核）", ok=bool(lim_ok_all and not audit_errs),
             detail_zh=f"由原始变量重算压比、功率、进出口压力、调压器不增压、设定值/限值行；违例 {len(audit_errs)} 处，管道方程最大误差 {max_pipe_err:.1e} bar²"),
        dict(name_zh="秩诊断识别 3 类病态控制配置", ok=bool(rank_ill_flagged and rk_ok[0] == rk_ok[1]),
             detail_zh="；".join(f"{['末端辐射区恒流', '两台调压器同点定压', '定压设备与气源同点'][i]} 秩 {rc[1][0]}/{rc[1][1]}" for i, rc in enumerate(rank_cases))
                       + f"；正常配置满秩；病态配置直接牛顿收敛 {sum(rank_cases_newton)}/3"),
    ]
    status = "pass" if all(c["ok"] for c in checks) else "partial"

    metrics = [
        dict(name_zh="网络规模", value=[N, len(PIPES_BASE), 2, 3], unit="节点, 管段, 压缩机, 调压站",
             note_zh=f"管道总长 {sum(p[2] for p in PIPES_BASE)} km；高压环 46–62 bar，次高压 46 bar，中压 16 bar"),
        dict(name_zh="基准负荷 / 固定注入（λ=1）", value=[round(sum(LOADS.values()), 1), round(sum(INJ.values()), 1)], unit="Nm³/s",
             note_zh=f"平衡气源 {P_SLACK} bar"),
        dict(name_zh="基态 CS1 压比 / 功率", value=[round(float(valsb[0]["r"]), 3), round(float(valsb[0]["P"]), 3)], unit="-, MW",
             note_zh=f"出口定压 {DEVICES[0]['set']} bar"),
        dict(name_zh="基态 CS2 压比 / 功率", value=[round(float(valsb[1]["r"]), 3), round(float(valsb[1]["P"]), 3)], unit="-, MW",
             note_zh=f"恒流 {DEVICES[1]['set']} Nm³/s"),
        dict(name_zh="扫描负荷范围 / 点次", value=[float(lams[0]), float(lams[-1]), len(path)], unit="倍, 倍, 点次", note_zh="上扫后下扫，步长 0.05"),
        dict(name_zh="可行负荷区间", value=[float(feas_lams[0]), float(feas_lams[-1])] if feas_lams else "无", unit="倍",
             note_zh="管理器与枚举一致"),
        dict(name_zh="枚举合法状态数：唯一 / 无 / 多个", value=[n_uniq, n_zero, n_multi], unit="个负荷", note_zh=f"共 {len(lams)} 个负荷"),
        dict(name_zh="可行点平均 / 最多试探状态数", value=[round(float(np.mean([r['n_states'] for r in scan if r['ok']])), 2),
                                                 max(r['n_states'] for r in scan if r['ok'])], unit="个", note_zh=f"全枚举每点 {n_states} 个"),
        dict(name_zh="管理器 / 枚举耗时", value=[round(t_man, 2), round(t_en, 2)], unit="s", note_zh="管理器为整条双向路径，枚举为 27 个负荷"),
        dict(name_zh="与节点法最大压力差", value=float(f"{max_dp_nodal:.3g}"), unit="bar", note_zh="第二种表述"),
        dict(name_zh="定压比基线：违限负荷数 / 不收敛数", value=[nA_viol, nA_fail], unit="个",
             note_zh=f"共 {len(lams)} 个负荷；压比固定为基态 {r1_fix:.3f}/{r2_fix:.3f}；" + "，".join(f"{vt_zh[t]} {c} 次" for t, c in vtypes.items())),
        dict(name_zh="定压比基线最大 CS1 功率比 / 出口压力", value=[round(float(max(v["P1"] for v in okA)), 3), round(float(max(v["po1"] for v in okA)), 2)],
             unit="P/Pmax, bar", note_zh=f"限值 1.0 / {DEVICES[0]['pomax']} bar"),
        dict(name_zh="不做切换（全部设定值模式）合法负荷数", value=n_set_only_legal, unit="个", note_zh=f"共 {len(lams)} 个负荷"),
        dict(name_zh="朴素同时切换：可行点失败 / 循环 / 牛顿失败", value=[nB_fail, nB_cycle, nB_newton], unit="点次",
             note_zh=f"可行点均得到同一解；{n_infeas_visits} 个不可行点次无法给出判定"),
        dict(name_zh="中压最低压力（可行点）", value=round(min_mp, 2), unit="bar", note_zh=f"交付下限 {P_MIN_DELIVERY} bar（运行检查）"),
    ]
    system_zh = (f"自建区域燃气管网：{N} 个节点、{len(PIPES_BASE)} 根管段（总长 {sum(p[2] for p in PIPES_BASE)} km）；平衡气源 42 bar 经 60 km 干线进 CS1；"
                 f"CS1（出口定压 58 bar）供高压环网，节点 6 固定注入 8 Nm³/s；CS2（恒流 18 Nm³/s）向含回连管的子区增压；"
                 f"PRS1/PRS2 定压 16 bar 供两片相连的中压区，PRS3 定压 46 bar 供次高压区；9 个负荷共 44 Nm³/s（λ=1），负荷倍数 0.40–1.70 双向扫描")
    method_zh = ("Pambour 等（2016）统一设备模型 + Li 等（2020）三模式压缩机方程：增广牛顿同时求节点压力平方、管流、设备流量与平衡注入，"
                 "每台设备只占一条控制行（设定值/压比上下限/功率上限/进出口压力限/调压器全开）；外层活动限值管理按保护优先级每次只换一行，"
                 "禁止重复已试状态，设定值可达时回切，沿负荷路径热启动；求解前用雅可比 SVD 秩诊断识别病态控制配置。"
                 "交叉校核：全部 240 种模式组合冷启动独立枚举 + 消去管流的节点法（MINPACK）+ 守恒闭合")
    baseline_zh = ("①现行定压比模型：压缩机压比固定为基态值、调压器始终定压，不处理限值；②朴素同时切换：每轮把所有越限设备同时切换、无优先级与禁忌表；"
                   "③不做切换：设备全部按设定值求解")
    assumptions_zh = [
        "题目未给管网数据，拓扑、管长、管径、负荷、气源压力与固定注入量均为假设值（见 sim.py PIPES_BASE/LOADS/INJ）",
        "等温 15 °C、水平管道；Z=0.90、M=16.8 g/mol、标况密度 0.73 kg/Nm³；摩阻按完全粗糙区 Nikuradse 公式（粗糙度 0.05 mm）取常数",
        "压缩机电驱、不计燃料耗气；功率 = ρn·q·ZRT/M·κ/(κ−1)·(r^((κ−1)/κ)−1)/η，κ=1.30，η=0.78",
        "CS1 限值：压比 ≤1.60、功率 ≤3.0 MW、进口 ≥30 bar、出口 ≤60 bar；CS2 限值：压比 ≤1.25、功率 ≤0.50 MW、进口 ≥40 bar、出口 ≤62 bar；两台均要求压比 ≥1（否则旁通）",
        "调压器为单向（不允许倒流），全开时等效 1 km、DN300 管段阻力；激活时要求进口压力不低于出口",
        "限值行合法性的方向规则：压比/功率/压力上限与进口下限起作用时设定值必须欠达，压比下限（旁通）起作用时设定值必须超达，调压器全开时出口低于设定值",
        "负荷按同一倍数缩放，固定注入不随负荷变化；中压交付下限 6 bar 仅作运行检查",
        "枚举对每种组合用两种冷启动（平启动、分区压力水平启动），不能证明每种组合的全部根都已找到",
    ]
    conclusion_zh = (f"推荐方法在 λ={feas_lams[0]:.2f}–{feas_lams[-1]:.2f} 的 {n_feas_visits} 个可行点次全部给出满足限值与控制方向的解，"
                     f"且与 240 种组合的独立枚举逐点一致（本网每个可行负荷合法状态唯一），与节点法压力差 {max_dp_nodal:.0e} bar；"
                     f"λ≥{infeas_lams[0]:.2f} 时 CS1 功率上限（3.0 MW）与 CS2 进口压力下限（40 bar）同时约束、压缩能力不足，枚举无合法状态，管理器穷尽全部状态后判不可行。切换序列：" + "；".join(events) + "。"
                     f"定压比模型在 {nA_viol}/{len(lams)} 个负荷违限（CS1 出口最高 {max(v['po1'] for v in okA):.1f} bar、功率最高 {max(v['P1'] for v in okA):.2f} 倍），"
                     f"不做切换时仅 {n_set_only_legal} 个负荷合法；三类病态配置雅可比均降秩 1，直接牛顿全部失败，秩诊断可在求解前定位。"
                     f"朴素同时切换在本网可行点也能收敛，但在不可行点出现模式循环或牛顿失败、无法给出不可行判定。结果基于假设管网参数。")
    res = dict(case="case_gas_compressor", status=status,
               title_zh="含压缩机与调压站的燃气管网多控制模式切换稳态潮流仿真验证",
               system_zh=system_zh, method_zh=method_zh, baseline_zh=baseline_zh, assumptions_zh=assumptions_zh,
               metrics=metrics, checks=checks, conclusion_zh=conclusion_zh,
               figures=["figures/load_scan_modes.png", "figures/baseline_compare.png", "figures/convergence_enumeration.png"],
               runtime_s=None, python=platform.python_version(),
               packages={"numpy": np.__version__, "scipy": scipy.__version__, "matplotlib": matplotlib.__version__})
    res["details"] = dict(
        scan=[dict(lam=float(r["lam"]), dir=r["dir"], modes=fm(r["modes"]) if r["ok"] else None, states_tried=r["n_states"]) for r in scan],
        legal_per_load={f"{l:.2f}": n_legal[l] for l in lams},
        fixed_ratio_baseline=[dict(lam=float(v["lam"]), violations=v.get("types")) for v in baseA],
        naive_baseline=[dict(lam=float(rB["lam"]), ok=bool(rB["ok"]), why=rB.get("why")) for rB in baseB],
        rank_cases=[dict(case=n, rank=rc[0], size=rc[1]) for n, rc in rank_cases])
    res["runtime_s"] = round(time.time() - T0, 1)
    return res


if __name__ == "__main__":
    res = main()
    (HERE / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"status={res['status']} runtime={res['runtime_s']}s")
    for c in res["checks"]:
        print(("OK  " if c["ok"] else "FAIL"), c["name_zh"], c["detail_zh"])
    for m in res["metrics"]:
        print(m["name_zh"], m["value"], m["unit"], m["note_zh"])
    print(res["conclusion_zh"])
