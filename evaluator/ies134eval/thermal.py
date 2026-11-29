"""District heating / cooling networks: hydraulic-thermal steady model.

Formulation: X. Liu, J. Wu, N. Jenkins, A. Bagdanavicius, "Combined analysis
of electricity and heat networks", Applied Energy 162 (2016) 1238-1250,
doi:10.1016/j.apenergy.2015.01.102 (eqs. for continuity, loop pressure, heat
power, temperature drop and mixing), which is the model class named by the
IES-134 system paper (sec. 2.1, PDF p.4: "节点混合方程与管道热损耗方程", ref. [28]).

Equations (mass flow m in kg/s, temperatures in deg C, powers in MW)
  continuity      A m = q            q_i > 0 : water withdrawn from the supply
                                      network at node i (load), q_i < 0 : injected
  loop pressure   sum_loop s_k K_k m_k |m_k| = 0
                  K_k = (1+alpha) * 8 lambda_k L_k / (pi^2 rho D_k^5)  [Pa/(kg/s)^2]
                  (Darcy-Weisbach; alpha = equivalent local-loss allowance)
                  lambda_k = 0.11 (k/D)^0.25 (Shifrinson, rough turbulent flow)
  load power      Phi_i = s cp q_i (Ts_i - To) / 1000
  source power    Phi_j = s cp (-q_j) (Ts_j - Tr_j) / 1000
                  s = +1 for heating, -1 for cooling; cp in kJ/(kg K)
  temperature     T_end = Ta + (T_start - Ta) exp(-U pi D L / (cp*1000 |m|))
  drop            U = overall heat-transfer coefficient per pipe surface area,
                  W/(m^2 K) (unit printed in system paper Tables B3/B4, PDF p.21-24)
  mixing          T_node * sum(m_out) = sum(m_in * T_in)   (supply and return)
Boundary conditions: supply temperature fixed at every source node; outlet
(return-side) temperature To fixed at every load node; one slack source
balances mass (and therefore power).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from collections import deque

import numpy as np


@dataclass
class ThermalNet:
    n: int
    fn: np.ndarray
    tn: np.ndarray
    L_m: np.ndarray
    D_mm: np.ndarray
    U: np.ndarray
    slack: int
    src_nodes: np.ndarray          # non-slack sources with fixed power
    src_P: np.ndarray              # MW (positive = energy delivered to network)
    Ts_src: dict                   # node -> fixed supply temperature (incl. slack)
    load_nodes: np.ndarray
    load_P: np.ndarray             # MW (positive = demand)
    To: float
    cp: float = 4.186              # kJ/(kg K)
    rho: float = 943.0
    Ta: float = -5.0
    rough_mm: float = 0.5
    alpha_local: float = 0.3
    mode: str = "heat"
    exp_mass_scale: float = 1.0    # 1.0008 reproduces a 0.278 (vs 1/3.6) t/h->kg/s factor

    # ------------------------------------------------------------------ basics
    @property
    def m(self) -> int:
        return len(self.fn)

    @property
    def sgn(self) -> float:
        return 1.0 if self.mode == "heat" else -1.0

    def incidence(self) -> np.ndarray:
        A = np.zeros((self.n, self.m))
        A[self.tn, np.arange(self.m)] += 1.0
        A[self.fn, np.arange(self.m)] -= 1.0
        return A

    def lam(self) -> np.ndarray:
        return 0.11 * (self.rough_mm / self.D_mm) ** 0.25

    def Khyd(self) -> np.ndarray:
        D = self.D_mm / 1000.0
        return (1.0 + self.alpha_local) * 8.0 * self.lam() * self.L_m / (np.pi ** 2 * self.rho * D ** 5)

    def phi(self, m) -> np.ndarray:
        am = np.maximum(np.abs(m), 1e-300) * self.exp_mass_scale
        return np.exp(-self.U * np.pi * (self.D_mm / 1000.0) * self.L_m / (self.cp * 1000.0 * am))

    def directions(self, m):
        up = np.where(m >= 0, self.fn, self.tn)
        dn = np.where(m >= 0, self.tn, self.fn)
        return up, dn, np.abs(m)

    # ------------------------------------------------------------ topology
    def cycle_basis(self):
        """Fundamental cycles as signed pipe vectors (+1 when traversed fn->tn)."""
        adj = [[] for _ in range(self.n)]
        for k in range(self.m):
            adj[self.fn[k]].append((self.tn[k], k))
            adj[self.tn[k]].append((self.fn[k], k))
        parent = [-1] * self.n
        pedge = [-1] * self.n
        depth = [-1] * self.n
        tree = set()
        root = self.slack
        depth[root] = 0
        dq = deque([root])
        while dq:
            u = dq.popleft()
            for v, k in adj[u]:
                if depth[v] < 0:
                    depth[v] = depth[u] + 1
                    parent[v] = u
                    pedge[v] = k
                    tree.add(k)
                    dq.append(v)
        if min(depth) < 0:
            raise ValueError("thermal network is not connected")
        cycles = []
        for k in range(self.m):
            if k in tree:
                continue
            s = np.zeros(self.m)
            s[k] = 1.0  # traverse chord fn -> tn
            # path in tree from tn back to fn closes the loop
            a, b = int(self.tn[k]), int(self.fn[k])
            pa, pb = [], []
            while depth[a] > depth[b]:
                pa.append(a); a = parent[a]
            while depth[b] > depth[a]:
                pb.append(b); b = parent[b]
            while a != b:
                pa.append(a); a = parent[a]
                pb.append(b); b = parent[b]
            # walk from tn up to LCA: traverse edge (node -> parent)
            for node in pa:
                e = pedge[node]
                s[e] += 1.0 if self.fn[e] == node else -1.0
            # walk from LCA down to fn: traverse edge (parent -> node)
            for node in pb:
                e = pedge[node]
                s[e] += 1.0 if self.tn[e] == node else -1.0
            cycles.append(s)
        return np.array(cycles).reshape(len(cycles), self.m)

    # ------------------------------------------------------- equation parts
    def required_injection(self, Ts, Tr):
        """q per node from loads / fixed sources (slack = nan)."""
        q = np.zeros(self.n)
        c = self.sgn * self.cp
        q[self.load_nodes] = self.load_P * 1000.0 / (c * (Ts[self.load_nodes] - self.To))
        q[self.src_nodes] = -self.src_P * 1000.0 / (c * (Ts[self.src_nodes] - Tr[self.src_nodes]))
        q[self.slack] = np.nan
        return q

    def end_temps(self, m, Ts, Tr):
        up, dn, am = self.directions(m)
        ph = self.phi(m)
        Tse = self.Ta + (Ts[up] - self.Ta) * ph       # supply water arriving at dn
        Tre = self.Ta + (Tr[dn] - self.Ta) * ph       # return water arriving at up
        return up, dn, am, ph, Tse, Tre

    # -------------------------------------------------------------- residuals
    def residuals(self, m, Ts, Tr):
        A = self.incidence()
        q_act = A @ m
        q_req = self.required_injection(Ts, Tr)
        nons = np.array([i for i in range(self.n) if i != self.slack])
        cont = np.full(self.n, np.nan)
        cont[nons] = q_act[nons] - q_req[nons]
        # loops
        B = self.cycle_basis()
        K = self.Khyd()
        dp = K * m * np.abs(m)
        loop_res = B @ dp if B.size else np.zeros(0)
        loop_scale = np.abs(B) @ np.abs(dp) if B.size else np.zeros(0)
        up, dn, am, ph, Tse, Tre = self.end_temps(m, Ts, Tr)
        srcset = set(self.Ts_src.keys())
        loadset = set(int(x) for x in self.load_nodes)
        sup_res = np.full(self.n, np.nan)
        sup_nin = np.zeros(self.n, dtype=int)
        ret_res = np.full(self.n, np.nan)
        ret_nin = np.zeros(self.n, dtype=int)
        for i in range(self.n):
            kin = np.where(dn == i)[0]
            sup_nin[i] = len(kin)
            if i not in srcset and len(kin):
                sup_res[i] = Ts[i] - np.sum(am[kin] * Tse[kin]) / np.sum(am[kin])
            rin = np.where(up == i)[0]
            ret_nin[i] = len(rin)
            ql = max(q_act[i], 0.0) if i in loadset else 0.0
            den = np.sum(am[rin]) + ql
            if den > 0:
                ret_res[i] = Tr[i] - (np.sum(am[rin] * Tre[rin]) + ql * self.To) / den
        c = self.sgn * self.cp / 1000.0
        load_calc = c * q_act[self.load_nodes] * (Ts[self.load_nodes] - self.To)
        load_res = self.load_P - load_calc
        src_all = np.r_[self.slack, self.src_nodes].astype(int)
        src_calc = c * (-q_act[src_all]) * (Ts[src_all] - Tr[src_all])
        # exact enthalpy-based source power (accounts for pipe inflow into a source node)
        src_exact = np.zeros(len(src_all))
        src_outlet_T = np.zeros(len(src_all))
        for j, i in enumerate(src_all):
            kout = np.where(up == i)[0]
            kin = np.where(dn == i)[0]
            qinj = -q_act[i]
            H_out = np.sum(am[kout]) * Ts[i]
            H_in = np.sum(am[kin] * Tse[kin])
            src_outlet_T[j] = (H_out - H_in) / qinj if qinj != 0 else np.nan
            src_exact[j] = self.sgn * self.cp * (H_out - H_in - qinj * Tr[i]) / 1000.0
        loss_sup = self.sgn * self.cp * am * (Ts[up] - Tse) / 1000.0
        loss_ret = self.sgn * self.cp * am * (Tr[dn] - Tre) / 1000.0
        balance_exact = src_exact.sum() - self.load_P.sum() - loss_sup.sum() - loss_ret.sum()
        balance_nodal = src_calc.sum() - self.load_P.sum() - loss_sup.sum() - loss_ret.sum()
        return {
            "q_act": q_act, "q_req": q_req, "cont": cont,
            "loop_res": loop_res, "loop_scale": loop_scale, "cycles": B,
            "sup_res": sup_res, "sup_nin": sup_nin, "ret_res": ret_res, "ret_nin": ret_nin,
            "load_calc": load_calc, "load_res": load_res,
            "src_nodes_all": src_all, "src_calc": src_calc, "src_exact": src_exact,
            "src_outlet_T": src_outlet_T,
            "loss_sup": loss_sup, "loss_ret": loss_ret,
            "balance_exact": balance_exact, "balance_nodal": balance_nodal,
            "up": up, "dn": dn, "phi": ph, "Tse": Tse, "Tre": Tre, "dp": dp,
        }

    # ----------------------------------------------------------------- solve
    def hydraulic_solve(self, q, m0=None, tol=1e-12, maxit=50):
        A = self.incidence()
        nons = np.array([i for i in range(self.n) if i != self.slack])
        Ar = A[nons]
        qr = q[nons]
        B = self.cycle_basis()
        if B.shape[0] == 0:
            return np.linalg.solve(Ar, qr)
        K = self.Khyd()
        if m0 is None:
            m = np.linalg.lstsq(Ar, qr, rcond=None)[0]
        else:
            m = m0.copy()
        for _ in range(maxit):
            F = np.r_[Ar @ m - qr, B @ (K * m * np.abs(m))]
            scale = max(1.0, np.max(np.abs(qr)))
            fb = np.max(np.abs(F[: len(nons)]))
            fl = np.max(np.abs(F[len(nons):]) / np.maximum(np.abs(B) @ (K * m * m), 1e-300))
            if fb < tol * scale and fl < tol:
                break
            J = np.vstack([Ar, B @ np.diag(2.0 * K * np.abs(m))])
            m = m + np.linalg.solve(J, -F)
        return m

    def thermal_solve(self, m):
        up, dn, am = self.directions(m)
        ph = self.phi(m)
        A = self.incidence()
        q_act = A @ m
        n = self.n
        Ms = np.zeros((n, n)); bs = np.zeros(n)
        Mr = np.zeros((n, n)); br = np.zeros(n)
        loadset = set(int(x) for x in self.load_nodes)
        for i in range(n):
            if i in self.Ts_src:
                Ms[i, i] = 1.0; bs[i] = self.Ts_src[i]
            else:
                kin = np.where(dn == i)[0]
                if len(kin) == 0:
                    Ms[i, i] = 1.0; bs[i] = self.Ta
                else:
                    Ms[i, i] += np.sum(am[kin])
                    np.add.at(Ms[i], up[kin], -am[kin] * ph[kin])
                    bs[i] = self.Ta * np.sum(am[kin] * (1.0 - ph[kin]))
            rin = np.where(up == i)[0]
            ql = max(q_act[i], 0.0) if i in loadset else 0.0
            den = np.sum(am[rin]) + ql
            if den <= 0:
                Mr[i, i] = 1.0; br[i] = self.To
            else:
                Mr[i, i] += den
                np.add.at(Mr[i], dn[rin], -am[rin] * ph[rin])
                br[i] = self.Ta * np.sum(am[rin] * (1.0 - ph[rin])) + ql * self.To
        return np.linalg.solve(Ms, bs), np.linalg.solve(Mr, br)

    def solve(self, tol=1e-11, maxit=200):
        Tnom = np.mean(list(self.Ts_src.values()))
        Ts = np.full(self.n, Tnom)
        for i, T in self.Ts_src.items():
            Ts[i] = T
        Tr = np.full(self.n, self.To)
        m = None
        hist = []
        for it in range(maxit):
            q = self.required_injection(Ts, Tr)
            nons = [i for i in range(self.n) if i != self.slack]
            q[self.slack] = -np.sum(q[nons])
            m = self.hydraulic_solve(q, m0=m)
            Ts_n, Tr_n = self.thermal_solve(m)
            d = max(np.max(np.abs(Ts_n - Ts)), np.max(np.abs(Tr_n - Tr)))
            Ts, Tr = Ts_n, Tr_n
            hist.append(d)
            if d < tol:
                break
        # final consistent hydraulic pass with converged temperatures
        q = self.required_injection(Ts, Tr)
        nons = [i for i in range(self.n) if i != self.slack]
        q[self.slack] = -np.sum(q[nons])
        m = self.hydraulic_solve(q, m0=m)
        Ts, Tr = self.thermal_solve(m)
        return {"m": m, "Ts": Ts, "Tr": Tr, "iterations": len(hist), "hist": hist,
                "converged": hist[-1] < tol}
