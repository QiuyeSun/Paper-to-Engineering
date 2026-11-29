"""heat_failures: clean-room heat solve (ai4r-ies134/evaluator, ies134eval.thermal) on one workspace, with
iteration counters, timing, residuals at the solution and comparison against legacy-variant states.

usage: python -I hf_heat_solve.py <legacy_ws.mat> <out.json> [--mh none|prune] [--cmp NAME=<hf_heat.json>]...

Solver = ThermalNet.solve of the evaluator, unchanged numerics: an outer fixed-point (Picard) iteration on
temperatures; inside it a full Newton solve of the hydraulics (continuity + loop pressure, loop formulation)
and a direct linear solve of the supply/return temperature equations for the current flows. It is a
DECOUPLED method, not a unified Newton. The subclass below copies hydraulic_solve verbatim only to count its
Newton steps and record whether it hit its silent 50-step cap; ThermalNet.solve is called unmodified
(tol 1e-12, maxit 200, as in run_eval.eval_thermal).
Two conventions are solved: 'exact' (t/h -> kg/s = 1/3.6) and 'c0278' (legacy 0.278 factor in the pipe
temperature exponent, exp_mass_scale = 0.278*3.6), the latter being the same equations as MAIN.m.

--mh prune (MODEL-HANDLING variant MH1, given powers untouched): every source-free sub-network with zero
total demand that hangs on the slack side by a bridge pipe carries exactly zero flow (continuity; loops
inside it have no driving injection). It is removed before the solve and re-inserted with m = 0 and
temperatures undefined (NaN: stagnant water; the m -> 0+ limit of the pipe law is T -> Ta, carrying no
enthalpy). The remaining equations are exactly those of the full model.
"""
import argparse
import json
import math
import os
import sys
import time
from collections import deque

import numpy as np

sys.path.insert(0, os.path.expanduser("~/code/ai4r-ies134/evaluator"))
from ies134eval import legacy_io as io  # noqa: E402
from ies134eval.thermal import ThermalNet  # noqa: E402

TH = 3.6  # kg/s -> t/h


class CountingNet(ThermalNet):
    """ThermalNet with counters; hydraulic_solve is the evaluator's code plus counters (same arithmetic)."""

    def hydraulic_solve(self, q, m0=None, tol=1e-12, maxit=50):
        A = self.incidence()
        nons = np.array([i for i in range(self.n) if i != self.slack])
        Ar = A[nons]
        qr = q[nons]
        B = self.cycle_basis()
        st = self.__dict__.setdefault("_hstats", {"calls": 0, "newton_steps": 0, "cap_hits": 0, "last_fb": None, "last_fl": None})
        st["calls"] += 1
        if B.shape[0] == 0:
            return np.linalg.solve(Ar, qr)
        K = self.Khyd()
        if m0 is None:
            m = np.linalg.lstsq(Ar, qr, rcond=None)[0]
        else:
            m = m0.copy()
        conv = False
        for _ in range(maxit):
            F = np.r_[Ar @ m - qr, B @ (K * m * np.abs(m))]
            scale = max(1.0, np.max(np.abs(qr)))
            fb = np.max(np.abs(F[: len(nons)]))
            fl = np.max(np.abs(F[len(nons):]) / np.maximum(np.abs(B) @ (K * m * m), 1e-300))
            st["last_fb"], st["last_fl"] = float(fb), float(fl)
            if fb < tol * scale and fl < tol:
                conv = True
                break
            J = np.vstack([Ar, B @ np.diag(2.0 * K * np.abs(m))])
            m = m + np.linalg.solve(J, -F)
            st["newton_steps"] += 1
        if not conv:
            st["cap_hits"] += 1
        return m


def fl(x):
    x = float(x)
    return None if math.isnan(x) else (("inf" if x > 0 else "-inf") if math.isinf(x) else x)


def zero_flow_set(net):
    """Pipes/nodes of source-free, zero-demand sub-networks attached through a bridge (MH1)."""
    n, mm = net.n, net.m
    active = np.zeros(n, bool)
    active[net.slack] = True
    active[np.asarray(net.src_nodes, int)] = True
    lp = np.asarray(net.load_P, float)
    active[np.asarray(net.load_nodes, int)[lp != 0]] = True
    adj = [[] for _ in range(n)]
    for k in range(mm):
        adj[net.fn[k]].append((net.tn[k], k))
        adj[net.tn[k]].append((net.fn[k], k))
    rm_nodes, rm_pipes = set(), set()
    for k in range(mm):
        seen = np.zeros(n, bool)
        seen[net.slack] = True
        dq = deque([net.slack])
        while dq:
            u = dq.popleft()
            for v, e in adj[u]:
                if e != k and not seen[v]:
                    seen[v] = True
                    dq.append(v)
        side = np.where(~seen)[0]
        if side.size and not active[side].any():
            rm_pipes.add(k)
            rm_nodes.update(int(i) for i in side)
    for kk in range(mm):
        if net.fn[kk] in rm_nodes or net.tn[kk] in rm_nodes:
            rm_pipes.add(kk)
    return sorted(rm_nodes), sorted(rm_pipes)


def reduced(net, rm_nodes, rm_pipes):
    keep_n = np.array([i for i in range(net.n) if i not in set(rm_nodes)])
    keep_p = np.array([k for k in range(net.m) if k not in set(rm_pipes)])
    newidx = -np.ones(net.n, int)
    newidx[keep_n] = np.arange(keep_n.size)
    ln = np.asarray(net.load_nodes, int)
    lmask = newidx[ln] >= 0
    r = CountingNet(
        n=keep_n.size, fn=newidx[net.fn[keep_p]], tn=newidx[net.tn[keep_p]], L_m=net.L_m[keep_p], D_mm=net.D_mm[keep_p],
        U=net.U[keep_p], slack=int(newidx[net.slack]), src_nodes=newidx[np.asarray(net.src_nodes, int)],
        src_P=np.asarray(net.src_P), Ts_src={int(newidx[i]): T for i, T in net.Ts_src.items()},
        load_nodes=newidx[ln[lmask]], load_P=np.asarray(net.load_P)[lmask], To=net.To, cp=net.cp, rho=net.rho, Ta=net.Ta,
        rough_mm=net.rough_mm, alpha_local=net.alpha_local, mode=net.mode, exp_mass_scale=net.exp_mass_scale)
    return r, keep_n, keep_p


def as_counting(net):
    d = {k: getattr(net, k) for k in ("n", "fn", "tn", "L_m", "D_mm", "U", "slack", "src_nodes", "src_P", "Ts_src", "load_nodes",
                                      "load_P", "To", "cp", "rho", "Ta", "rough_mm", "alpha_local", "mode", "exp_mass_scale")}
    return CountingNet(**d)


def resid_summary(net, m, Ts, Tr):
    r = net.residuals(m, Ts, Tr)
    srcset = set(net.Ts_src.keys())
    sup = np.array([r["sup_res"][i] for i in range(net.n) if i not in srcset and r["sup_nin"][i] > 0])
    ret = np.array([r["ret_res"][i] for i in range(net.n) if i not in set(int(x) for x in net.load_nodes)])
    loopr = (np.abs(r["loop_res"]) / np.maximum(r["loop_scale"], 1e-300)) if r["loop_res"].size else np.zeros(0)
    mx = lambda a: fl(np.nanmax(np.abs(a))) if np.size(a) and np.isfinite(a).any() else (None if np.size(a) == 0 else "nan")
    return {"cont_kgs": mx(r["cont"]), "loop_rel": mx(loopr), "supply_mix_K": mx(sup), "return_mix_K": mx(ret),
            "load_power_MW": mx(r["load_res"]), "HS1_nodal": fl(r["src_calc"][0]), "HS1_exact": fl(r["src_exact"][0]),
            "balance_exact_MW": fl(r["balance_exact"]), "loss_MW": fl(r["loss_sup"].sum() + r["loss_ret"].sum())}


def solve_one(ws, conv, mh):
    net0, _ = io.heat_case(ws, exp_mass_scale=(0.278 * 3.6 if conv == "c0278" else 1.0))
    net = as_counting(net0)
    out = {"convention": conv, "mh": mh}
    keep_n, keep_p = np.arange(net.n), np.arange(net.m)
    if mh == "prune":
        rn, rp = zero_flow_set(net)
        out["pruned_nodes"] = [int(i + 1) for i in rn]
        out["pruned_pipes"] = [int(k + 1) for k in rp]
        if rn:
            net, keep_n, keep_p = reduced(net, rn, rp)
    t0 = time.perf_counter()
    try:
        with np.errstate(all="ignore"):
            sol = net.solve(tol=1e-12, maxit=200)
        ok_fin = bool(np.all(np.isfinite(sol["m"])) and np.all(np.isfinite(sol["Ts"])) and np.all(np.isfinite(sol["Tr"])))
        out["wall_s"] = time.perf_counter() - t0
        hs = net.__dict__.get("_hstats", {})
        out.update(status=("converged" if (sol["converged"] and ok_fin and hs.get("cap_hits", 0) == 0) else "not_converged"),
                   outer_converged=bool(sol["converged"]), finite=ok_fin, outer_iterations=sol["iterations"],
                   final_dT=fl(sol["hist"][-1]), hydraulic=hs)
        if ok_fin:
            out["residuals"] = resid_summary(net, sol["m"], sol["Ts"], sol["Tr"])
        N0, M0 = net0.n, net0.m
        mf = np.zeros(M0); mf[keep_p] = sol["m"] * TH
        Tsf = np.full(N0, np.nan); Tsf[keep_n] = sol["Ts"]
        Trf = np.full(N0, np.nan); Trf[keep_n] = sol["Tr"]
        out["m_th"] = [fl(x) for x in mf]
        out["Ts"] = [fl(x) for x in Tsf]
        out["Tr"] = [fl(x) for x in Trf]
        if ok_fin:
            out["Ts_min"] = fl(np.nanmin(Tsf)); out["Tr_min"] = fl(np.nanmin(Trf)); out["Tr_max"] = fl(np.nanmax(Trf))
            out["HS1"] = out["residuals"]["HS1_nodal"]
            out["n_reversed"] = int(np.sum(mf < 0))
            out["reversed_pipes"] = [int(k + 1) for k in np.where(mf < 0)[0]]
    except Exception as e:  # singular matrix etc.
        out.update(status="failed", error=f"{type(e).__name__}: {str(e)[:120]}", wall_s=time.perf_counter() - t0,
                   hydraulic=net.__dict__.get("_hstats", {}))
    return out, net0


def compare(ev, leg, net0):
    """max |difference| between an evaluator solution and a legacy-variant state (hf_heat.json)."""
    if ev.get("status") != "converged" or not leg.get("finite"):
        return None
    m_e = np.array([np.nan if v is None else v for v in ev["m_th"]], float)
    m_l = np.array([np.nan if not isinstance(v, (int, float)) else v for v in leg["m_pipeH"]], float)
    Ts_e = np.array([np.nan if v is None else v for v in ev["Ts"]], float)
    Tr_e = np.array([np.nan if v is None else v for v in ev["Tr"]], float)
    Ts_l = np.array([np.nan if not isinstance(v, (int, float)) else v for v in leg["Ts_H"]], float)
    Tr_l = np.array([np.nan if not isinstance(v, (int, float)) else v for v in leg["Tr_H"]], float)
    act = np.isfinite(Ts_e)
    # nodes whose every incident pipe is stagnant in the evaluator solution are excluded (T undefined)
    inc = np.zeros(net0.n)
    for k in range(net0.m):
        if abs(m_e[k]) >= 1e-3:
            inc[net0.fn[k]] += 1; inc[net0.tn[k]] += 1
    act &= inc > 0
    d = {"max_dm_th": fl(np.nanmax(np.abs(m_e - m_l))), "max_dTs_K": fl(np.nanmax(np.abs(Ts_e - Ts_l)[act])),
         "max_dTr_K": fl(np.nanmax(np.abs(Tr_e - Tr_l)[act])),
         "dHS1_legacy_formula_MW": fl(leg["HS1_H"] - ev["HS1"]) if isinstance(leg.get("HS1_H"), (int, float)) else None,
         "dHS1_restored_MW": fl(leg["HS1_restored"] - ev["HS1"]) if isinstance(leg.get("HS1_restored"), (int, float)) else None,
         "sign_agree": bool(np.all(np.sign(np.round(m_e, 6)) == np.sign(np.round(m_l, 6))))}
    return d


def legacy_residuals(ws, leg):
    """Evaluator residuals (0.278 convention = MAIN.m equations) of a legacy-variant final state."""
    if not leg.get("finite"):
        return None
    net, _ = io.heat_case(ws, exp_mass_scale=0.278 * 3.6)
    m = np.array(leg["m_pipeH"], float) * io.TH_TO_KGS
    with np.errstate(all="ignore"):
        return resid_summary(net, m, np.array(leg["Ts_H"], float), np.array(leg["Tr_H"], float))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ws")
    ap.add_argument("out")
    ap.add_argument("--mh", default="none", choices=["none", "prune"])
    ap.add_argument("--cmp", action="append", default=[])
    ap.add_argument("--keep-vectors", action="store_true")
    a = ap.parse_args()
    ws = io.load_ws(a.ws)
    res = {"ws": a.ws, "numpy": np.__version__}
    try:
        import scipy
        res["scipy"] = scipy.__version__
    except Exception:
        pass
    nets = {}
    for conv in ("exact", "c0278"):
        o, net0 = solve_one(ws, conv, a.mh)
        res[conv] = o
        nets[conv] = net0
    res["cmp"] = {}
    for c in a.cmp:
        name, p = c.split("=", 1)
        if not os.path.exists(p):
            res["cmp"][name] = {"missing": p}
            continue
        leg = json.load(open(p, encoding="utf-8"))
        res["cmp"][name] = {"legacy_class": leg.get("primary_class"), "legacy_converged": leg.get("converged"),
                            "legacy_Iter_H": leg.get("Iter_H"), "legacy_finite": leg.get("finite"),
                            "vs_c0278": compare(res["c0278"], leg, nets["c0278"]),
                            "legacy_state_residuals_c0278": legacy_residuals(ws, leg)}
    if not a.keep_vectors:
        for conv in ("exact", "c0278"):
            for k in ("m_th", "Ts", "Tr"):
                res[conv].pop(k, None)
    json.dump(res, open(a.out, "w", encoding="utf-8"), indent=0)
    e, c = res["exact"], res["c0278"]
    print(os.path.basename(os.path.dirname(a.ws)), a.mh, e.get("status"), e.get("outer_iterations"), e.get("HS1"),
          c.get("status"), c.get("HS1"), {k: (v.get("vs_c0278") or {}).get("max_dm_th") for k, v in res["cmp"].items() if isinstance(v, dict)})


if __name__ == "__main__":
    main()
