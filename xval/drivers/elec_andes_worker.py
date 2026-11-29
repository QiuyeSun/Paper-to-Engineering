"""ANDES power flow on shared MATPOWER arrays (run setting independent_nr of the policy in force,
cases/s6/policy_v<N>.yaml).

    <python of the ANDES env> -I xval/drivers/elec_andes_worker.py <in.json> <out.json> <workdir> <tol>

Standard library + numpy + andes only (rule R7: no engine import; the arrays are the shared conversion written by
xval/gates/elec.py). The devices are added through ANDES's System.add with the arguments of andes.io.matpower
mpc2system, except that every device that has a power rating gets Sn = baseMVA: mpc2system leaves Line, PV, Slack
and Shunt at their default Sn = 100 MVA while it sets the system base to baseMVA, which rescales their per-unit data
when baseMVA != 100 (barry_liu2016/paper has a 1 MVA base). Branch tap and shift follow MATPOWER (ratio 0 means 1).
PQ loads stay constant power (PQ.pq2z = 0), no PV or slack limits (PV.pv2pq = 0, Slack.av2pv = 0), PFlow.tol = tol.
ANDES's Line equations use the series admittance u / ((r + 1e-8) + 1j (x + 1e-8)) (andes/models/line/line.py,
Line.yhk.v_str); the worker reads that constant from the equation string and passes r - 1e-8 and x - 1e-8, so that
ANDES solves the declared branch model (the compensation and its rounding error are reported).

ANDES reports |F(x)| = max |f|, |g| at each iterate and stops when it is below tol (andes/routines/pflow.py
nr_solve); the last value, at the returned solution, is the achieved mismatch in p.u. of the system base. The worker
also evaluates MATPOWER's mismatch F (P at PV and PQ buses, Q at PQ buses) at ANDES's solution with numpy from the
shared arrays, as a cross-check of the residual. Nothing is compared with the engine here.
"""
import json
import math
import re
import sys
from pathlib import Path

import numpy as np


def ybus(base, bus, branch):
    nb = bus.shape[0]
    idx = {int(b): i for i, b in enumerate(bus[:, 0])}
    Y = np.zeros((nb, nb), dtype=complex)
    for br in branch:
        if br[10] <= 0:
            continue
        f, t = idx[int(br[0])], idx[int(br[1])]
        ys = 1.0 / complex(br[2], br[3])
        tap = (br[8] if br[8] != 0 else 1.0) * np.exp(1j * np.deg2rad(br[9]))
        ytt = ys + 1j * br[4] / 2.0
        Y[f, f] += ytt / (tap * np.conj(tap))
        Y[f, t] += -ys / np.conj(tap)
        Y[t, f] += -ys / tap
        Y[t, t] += ytt
    Y[np.arange(nb), np.arange(nb)] += (bus[:, 4] + 1j * bus[:, 5]) / base
    return Y


def matpower_F(base, bus, gen, branch, vm, va_deg, pg, qg):
    """MATPOWER newtonpf mismatch at a solution (P at PV/PQ buses, Q at PQ buses), p.u. of baseMVA."""
    idx = {int(b): i for i, b in enumerate(bus[:, 0])}
    V = vm * np.exp(1j * np.deg2rad(va_deg))
    S = -(bus[:, 2] + 1j * bus[:, 3])
    ngen = np.zeros(bus.shape[0], dtype=int)
    for k, g in enumerate(gen):
        if g[7] > 0:
            S[idx[int(g[0])]] += pg[k] + 1j * qg[k]
            ngen[idx[int(g[0])]] += 1
    mis = V * np.conj(ybus(base, bus, branch) @ V) - S / base
    typ = bus[:, 1].astype(int)
    pv = (typ == 2) & (ngen > 0)
    pq = (typ == 1) | ((typ != 3) & (typ != 4) & (ngen == 0))
    return float(np.max(np.abs(np.r_[mis[pv | pq].real, mis[pq].imag])))


def main():
    inp, outp, workdir, tol = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), float(sys.argv[4])
    d = json.loads(inp.read_text(encoding="utf-8"))
    base = float(d["baseMVA"])
    bus, gen, branch = (np.array(d[k], dtype=float) for k in ("bus", "gen", "branch"))

    import andes
    from andes.system import System
    opts = ["PQ.pq2z=0", "PV.pv2pq=0", "Slack.av2pv=0", f"PFlow.tol={tol!r}", "PFlow.max_iter=50"]
    ss = System(default_config=True, no_output=True, config_option=opts)
    ss.config.mva = base
    # ANDES regularises the series admittance of every Line in its power-flow equations: yhk = u / ((r + eps) +
    # 1j (x + eps)) with eps = 1e-8 p.u. (andes/models/line/line.py, Line.yhk.v_str), while the declared law (MATPOWER
    # case format, the engine, runpf) has 1 / (r + 1j x). The worker passes r - eps and x - eps so that ANDES's
    # effective series impedance is the declared one (to rounding); eps is read from ANDES's own equation string.
    m = re.fullmatch(r"\s*u\s*/\s*\(\s*\(\s*r\s*\+\s*([0-9.eE+-]+)\s*\)\s*\+\s*1j\s*\*\s*\(\s*x\s*\+\s*([0-9.eE+-]+)\s*"
                     r"\)\s*\)\s*", str(ss.Line.yhk.v_str))
    if m is None:
        raise RuntimeError(f"unexpected ANDES Line.yhk equation {ss.Line.yhk.v_str!r}: the compensation does not apply")
    eps_r, eps_x = float(m.group(1)), float(m.group(2))
    if np.any(branch[:, 3] - eps_x == 0.0):
        raise RuntimeError("a branch reactance equals ANDES's regularisation constant")
    sw = set(int(b[0]) for b in bus if int(b[1]) == 3)
    for b in bus:
        idx, vn = int(b[0]), (b[9] if b[9] != 0 else 110.0)
        ss.add("Bus", dict(idx=idx, name=f"Bus {idx}", Vn=vn, v0=b[7], a0=math.radians(b[8]), vmax=b[11],
                           vmin=b[12], area=b[6], zone=b[10]))
        if b[2] != 0 or b[3] != 0:
            ss.add("PQ", dict(bus=idx, name=f"PQ {idx}", Vn=vn, p0=b[2] / base, q0=b[3] / base))
        if b[4] != 0 or b[5] != 0:
            ss.add("Shunt", dict(bus=idx, name=f"Shunt {idx}", Vn=vn, Sn=base, g=b[4] / base, b=b[5] / base))
    vn_of = {int(b[0]): (b[9] if b[9] != 0 else 110.0) for b in bus}
    a0_of = {int(b[0]): math.radians(b[8]) for b in bus}
    gen_ids = []
    for k, g in enumerate(gen):
        bi = int(g[0])
        kw = dict(idx=k + 1, bus=bi, busr=bi, u=int(g[7]), Sn=base, Vn=vn_of[bi], v0=g[5], p0=g[1] / base,
                  q0=g[2] / base, pmax=g[8] / base, pmin=g[9] / base, qmax=g[3] / base, qmin=g[4] / base)
        if bi in sw:
            ss.add("Slack", dict(kw, name=f"Slack {bi}", a0=a0_of[bi]))
        else:
            ss.add("PV", dict(kw, name=f"PV {bi}"))
        gen_ids.append(k + 1)
    for br in branch:
        f, t = int(br[0]), int(br[1])
        trans = not (br[8] == 0.0 and br[9] == 0.0) and not (br[8] == 1.0 and br[9] == 0.0)
        ss.add("Line", dict(u=int(br[10]), name=f"Line {f}-{t}", Vn1=vn_of[f], Vn2=vn_of[t], bus1=f, bus2=t, Sn=base,
                            r=br[2] - eps_r, x=br[3] - eps_x, b=br[4], trans=int(trans),
                            tap=(br[8] if br[8] != 0 else 1.0),
                            phi=math.radians(br[9]), rate_a=br[5], rate_b=br[6], rate_c=br[7]))
    ss.setup()
    ok = ss.PFlow.run()

    nb, ng = bus.shape[0], gen.shape[0]
    bus_uid = {int(i): u for u, i in enumerate(ss.Bus.idx.v)}
    order = [bus_uid[int(b)] for b in bus[:, 0]]
    vm = np.asarray(ss.Bus.v.v, float)[order]
    va = np.degrees(np.asarray(ss.Bus.a.v, float))[order]
    pg = np.array(gen[:, 1], dtype=float)
    qg = np.full(ng, float("nan"))
    for mdl, has_p in ((ss.Slack, True), (ss.PV, False)):
        for j, gid in enumerate(mdl.idx.v):
            k = gen_ids.index(gid)
            qg[k] = float(mdl.q.v[j]) * base
            if has_p:
                pg[k] = float(mdl.p.v[j]) * base
    # what ANDES holds after setup, against the shared arrays (exact equality; the driver refuses a run otherwise)
    def vals(p):
        return np.asarray(p.v, dtype=float)

    def eq(a, b):
        return bool(np.array_equal(np.asarray(a, dtype=float), np.asarray(b, dtype=float)))
    on_br = branch
    checks = {"system_mva": float(ss.config.mva) == base,
              "bus_order": [int(i) for i in ss.Bus.idx.v] == [int(b) for b in bus[:, 0]],
              "bus_v0": eq(vals(ss.Bus.v0), bus[:, 7]), "bus_a0": eq(vals(ss.Bus.a0), np.radians(bus[:, 8])),
              "line_r": eq(vals(ss.Line.r), on_br[:, 2] - eps_r), "line_x": eq(vals(ss.Line.x), on_br[:, 3] - eps_x),
              "line_b": eq(vals(ss.Line.b), on_br[:, 4]),
              "line_tap": eq(vals(ss.Line.tap), np.where(on_br[:, 8] != 0, on_br[:, 8], 1.0)),
              "line_phi": eq(vals(ss.Line.phi), np.radians(on_br[:, 9])),
              "line_u": eq(vals(ss.Line.u), on_br[:, 10]),
              "line_ends": [int(x) for x in ss.Line.bus1.v] == [int(x) for x in on_br[:, 0]]
              and [int(x) for x in ss.Line.bus2.v] == [int(x) for x in on_br[:, 1]]}
    pq_rows = [b for b in bus if b[2] != 0 or b[3] != 0]
    checks["pq_p0_q0"] = (eq(vals(ss.PQ.p0), [b[2] / base for b in pq_rows])
                          and eq(vals(ss.PQ.q0), [b[3] / base for b in pq_rows]))
    sh_rows = [b for b in bus if b[4] != 0 or b[5] != 0]
    checks["shunt_g_b"] = (ss.Shunt.n == len(sh_rows) and (not sh_rows or (
        eq(vals(ss.Shunt.g), [b[4] / base for b in sh_rows]) and eq(vals(ss.Shunt.b), [b[5] / base for b in sh_rows]))))
    for mdl, name in ((ss.Slack, "slack"), (ss.PV, "pv")):
        rows = [gen_ids.index(g) for g in mdl.idx.v]
        checks[f"{name}_v0_p0"] = (eq(vals(mdl.v0), gen[rows, 5]) and eq(vals(mdl.p0), gen[rows, 1] / base)
                                   and [int(x) for x in mdl.bus.v] == [int(x) for x in gen[rows, 0]])
    coeff = {m.class_name: {c: bool(np.all(np.asarray(m.coeffs[c], dtype=float) == 1.0))
                            for c in ("z", "y", "power") if c in m.coeffs}
             for m in (ss.Line, ss.PV, ss.Slack, ss.Shunt, ss.PQ) if m.n}
    checks["pu_coefficients_one"] = all(v for c in coeff.values() for v in c.values())
    mis = [float(x) for x in ss.PFlow.mis]
    out = {
        "converged": bool(ok and ss.PFlow.converged), "message": "" if ok else "PFlow did not converge",
        "Vm": vm.tolist(), "Va_deg": va.tolist(), "Pg": pg.tolist(), "Qg": qg.tolist(),
        "setting": {"code": "ANDES PFlow (Newton-Raphson, andes/routines/pflow.py)",
                    "achieved_mismatch_pu": mis[-1], "tol": float(ss.PFlow.config.tol),
                    "max_iter": int(ss.PFlow.config.max_iter), "iterations": int(ss.PFlow.niter),
                    "mismatch_history_pu": mis, "mismatch_definition": "max |f|, |g| of ANDES's DAE at the "
                    "returned solution, p.u. of the system base (bus P and Q balances, PV/slack set points)",
                    "matpower_F_at_solution_pu": matpower_F(base, bus, gen, branch, vm, va, pg, qg),
                    "PQ.pq2z": int(ss.PQ.config.pq2z), "PV.pv2pq": int(ss.PV.config.pv2pq),
                    "Slack.av2pv": int(ss.Slack.config.av2pv), "system_mva": float(ss.config.mva),
                    "device_Sn": "baseMVA for Line, PV, Slack, Shunt", "pu_coefficients": coeff,
                    "line_regularisation": {
                        "andes_equation": str(ss.Line.yhk.v_str), "eps_r_pu": eps_r, "eps_x_pu": eps_x,
                        "compensation": "Line r = r - eps_r, x = x - eps_x, so ANDES's (r + eps) + 1j (x + eps) is the "
                                        "declared r + 1j x",
                        "effective_r_max_abs_err": float(np.max(np.abs((vals(ss.Line.r) + eps_r) - branch[:, 2]))),
                        "effective_x_max_abs_err": float(np.max(np.abs((vals(ss.Line.x) + eps_x) - branch[:, 3])))},
                    "linesearch": ss.PFlow.config.as_dict().get("linesearch"),
                    "method": ss.PFlow.config.as_dict().get("method")},
        "code": {"name": "andes", "version": andes.__version__, "lineage": "independent of MATPOWER (policy lineage)",
                 "python": sys.version.split()[0], "numpy": np.__version__},
        "counts": {"Bus": ss.Bus.n, "PQ": ss.PQ.n, "PV": ss.PV.n, "Slack": ss.Slack.n, "Shunt": ss.Shunt.n,
                   "Line": ss.Line.n},
        "input_checks": {k: bool(v) for k, v in checks.items()},
    }
    outp.write_text(json.dumps(out), encoding="utf-8")


if __name__ == "__main__":
    main()
