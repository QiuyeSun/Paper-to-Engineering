"""SolUtil 0.1.0 + Solverz 0.11.1 side of the S6 heat gates (policy run settings 'solutil_polish' and
'solutil_shipped'; Gu-group lineage): SolUtil.DhsFlow (Liu et al. 2016 model), unmodified package files.

Run with the external env's interpreter (ai4r-ies-xval on gpu-host, its bin/ on PATH for IPOPT):
    <xval-python> -I heat_ext_solutil.py <spec.json> <out.json>
spec "mode":
  'workbook'  SolUtil's own Barry Island workbook as its regression test runs it (SolUtil/energyflow/test/
              test_dhs_flow/BarryIsland.xlsx, sha256 checked against "workbook_sha256"): DhsFlow(xlsx),
              phi *= load_fac, run() (= 'shipped'), then the Solverz Newton polish of SolUtil's own full model
              from the shipped state to ite_tol (= 'polished'); SolUtil's own K (its load_hs);
  'xcase'     a neutral xcase ({"case_file", "state_id", "K_mode", "K_override", "rho"} or {"xcase_file"}) written to
              a SolUtil workbook: K replaced by the xcase K after SolUtil's own parser ran ("override_K": true, the
              default) or SolUtil's own K at the workbook's 'Massflow' column ("override_K": false, its own law,
              "m_init" kg/s on every pipe); "pin_slack": true replaces ONLY the slack supply-temperature equation of
              SolUtil's models by Ts_slack = Tsource (the iescore / legacy 'pin' convention; SolUtil itself mixes the
              slack injection with arriving supply water), in the temperature model that run() iterates and in the
              full model that is polished, so 'shipped' is run() with the pin adapter and 'polished' its Newton
              polish. Heat powers and attenuations are rescaled to SolUtil's hard-coded Cp = 4182 J/(kg K)
              (phi * 4182 / cp, lambda = decay 4182 / (L mass_factor)) so that mass flows and temperatures are those
              of the xcase; slack powers are scaled back.
Standard library + numpy + SolUtil/Solverz/pandas/openpyxl (rule R7: never engine code).

Round-off floor of SolUtil's residual (run setting external_tight_floor, decision D3): term_scales() returns, at the
polished state, S_h = max over the rows of SolUtil's full model of the sum of the absolute values of that row's terms,
in SolUtil's own units (kg/s, m of head, kg K/s, K, MW), with tol_eff = max(1e-12, 10 eps S_h). The terms are the
summands of each equation exactly as SolUtil writes it (SolUtil/energyflow/dhs_flow.py mdl_dhs: continuity, the loop
pressure sum, the supply / return mixing rows lhs*T - rhs with lhs and rhs sums, the pipe-end rows, the heat-power rows;
the pin adapter's slack row Ts - Tsource), with the products of a sum distributed over its summands and the step
factors heaviside and Sign evaluated at the state; their signed sum is checked against SolUtil's own F row.
"""
from __future__ import annotations

import os
import sys
import time
import traceback

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import heat_ext_common as hc  # noqa: E402

CP_SOLUTIL = 4182.0
SOLUTIL_RHO, SOLUTIL_G = 958.4, 10.0          # SolUtil/sysparser/dhs_function.py load_hs


def write_xlsx(xc: dict, path: str, loops: list, m_init: float = 1.0) -> dict:
    import pandas as pd
    s = 1.0 if xc["mode"] == "heat" else -1.0
    tcode = {"source": 0, "junction": 1, "load": 2, "slack": 3}
    cpr = CP_SOLUTIL / (1000.0 * xc["cp_kJ"])
    node_rows = []
    for nd in xc["nodes"]:
        r = nd["role"]
        phi = s * nd["phi_MW"] * cpr if r == "load" else (-s * nd["phi_MW"] * cpr if r == "source" else 0.0)
        node_rows.append({"idx": nd["idx"], "type": tcode[r], "phi (MW)": phi, "Ts": xc["Ts_set_C"], "Tr": xc["To_C"],
                          "Hset": 0.0, "delta": 0.0})
    pipe_rows = []
    for p in xc["pipes"]:
        lam = p["decay_kgs"] * CP_SOLUTIL / (p["L_m"] * xc["mass_factor"]) if p["L_m"] > 0 else 0.0
        pipe_rows.append({"idx": p["idx"], "fnode": p["f"], "tnode": p["t"], "L (m)": p["L_m"], "D (mm)": p["D_mm"],
                          "lambda (W/mK)": lam, "Massflow (kg/s)": m_init, "delta": 0.0})
    with pd.ExcelWriter(path, engine="openpyxl") as w:
        pd.DataFrame([{"Ta": xc["Ta_C"], "Tsource": xc["Ts_set_C"], "Tload": xc["To_C"]}]).to_excel(
            w, sheet_name="setting", index=False)
        pd.DataFrame(pipe_rows).to_excel(w, sheet_name="pipe", index=False)
        pd.DataFrame(node_rows).to_excel(w, sheet_name="node", index=False)
        if loops:
            vec = np.zeros(len(xc["pipes"]))
            for k, sg in zip(loops[0]["pipes"], loops[0]["signs"]):
                vec[k] = sg
            pd.DataFrame({"idx": [p["idx"] for p in xc["pipes"]], "loop1": vec}).to_excel(w, sheet_name="loop",
                                                                                         index=False)
    return {"phi_scale": cpr, "s": s}


def residual_families(dhs, y, F) -> dict:
    """max |F| of SolUtil's full model per equation family at state y (rows named through the symbolic model that
    DhsFlow built, same construction order): continuity (kg/s), loop pressure (m of head), supply / return mixing
    (kg K/s as SolUtil writes them, and divided by their flow weight, i.e. in K), pipe-end temperatures (K), heat
    powers (MW). Informational: SolUtil's own residual is max |F| over all rows (Solverz nr_method's measure)."""
    import SolUtil.energyflow.dhs_flow as dfm
    hcd = dhs.hc
    try:
        heat, _ = dfm.mdl_dhs(hcd)
        names = []
        for name, eq in heat.EQNs.items():
            names += [name] * int(getattr(eq, "eqn_size", 1) or 1)
    except Exception as e:  # noqa: BLE001
        return {"error": repr(e)}
    F = np.asarray(F, float)
    if len(names) != F.size:
        return {"error": f"{len(names)} named rows for {F.size} residuals"}
    m = np.asarray(y["m"], float)
    mn = np.asarray(y["min"], float)
    G = hcd["G"]
    src = set(np.ravel(hcd["s_node"]).tolist() + np.ravel(hcd["slack_node"]).tolist())
    lds = set(np.ravel(hcd["l_node"]).tolist())
    fam = {}
    for i, nm in enumerate(names):
        kind = nm.rsplit("_", 1)[0] if nm[-1].isdigit() else nm
        v = abs(F[i])
        fam[kind] = max(fam.get(kind, 0.0), v)
        if kind in ("Ts", "Tr"):
            node = int(nm.rsplit("_", 1)[1])
            w = 0.0
            if kind == "Ts":
                w += abs(mn[node]) if node in src else 0.0
                w += sum(abs(m[e[2]["idx"]]) for e in G.in_edges(node, data=True) if m[e[2]["idx"]] > 0)
                w += sum(abs(m[e[2]["idx"]]) for e in G.out_edges(node, data=True) if m[e[2]["idx"]] <= 0)
            else:
                w += abs(mn[node]) if node in lds else 0.0
                w += sum(abs(m[e[2]["idx"]]) for e in G.out_edges(node, data=True) if m[e[2]["idx"]] > 0)
                w += sum(abs(m[e[2]["idx"]]) for e in G.in_edges(node, data=True) if m[e[2]["idx"]] <= 0)
            key = f"{kind}_per_flow_K"
            fam[key] = max(fam.get(key, 0.0), v / w if w > 0 else v)
    worst = int(np.argmax(np.abs(F)))
    fam["worst_row"] = names[worst]
    return fam


C_FLOOR, EPS, TOL_MIN = 10.0, 2.220446049250313e-16, 1e-12


def row_ratio_diag(F, S, nnz, names) -> dict:
    """Diagnostic of term_scales only (not S_h, tol_eff or the reconstruction check): the largest |F_r| / (eps S_r) over
    the rows with at least two non-zero terms, and its row. A row with a single term has S_r = |F_r|, so its ratio is
    1/eps = 2^52 whatever its size and says nothing about round-off (xval 1.3.1, S6a-2c heat verifier); None when no
    row has two terms."""
    F, S, nnz = np.asarray(F, float), np.asarray(S, float), np.asarray(nnz, int)
    multi = nnz >= 2
    out = {"max_row_F_over_eps_S": None, "row_of_max_F_over_eps_S": None,
           "max_row_F_over_eps_S_rows": "rows with >= 2 non-zero terms", "n_rows_multi_term": int(np.sum(multi))}
    if np.any(multi):
        ratio = np.where(multi, np.abs(F) / np.maximum(S, np.finfo(float).tiny), -np.inf)
        k = int(np.argmax(ratio))
        out["max_row_F_over_eps_S"], out["row_of_max_F_over_eps_S"] = float(ratio[k] / EPS), names[k]
    return out


def term_scales(dhs, y, F, pin_slacks=()) -> dict:
    """S_h of SolUtil's full model at state y (see the module docstring): per row the sum of |term|, the row family's
    maximum, the worst row, and the check that the signed terms rebuild SolUtil's F row (max |sum - F| / (eps S))."""
    import SolUtil.energyflow.dhs_flow as dfm
    hcd = dhs.hc
    try:
        heat, _ = dfm.mdl_dhs(hcd)
        names = []
        for name, eq in heat.EQNs.items():
            names += [name] * int(getattr(eq, "eqn_size", 1) or 1)
    except Exception as e:  # noqa: BLE001
        return {"error": repr(e)}
    F = np.asarray(F, float)
    if len(names) != F.size:
        return {"error": f"{len(names)} named rows for {F.size} residuals"}
    G = hcd["G"]
    Ta = float(np.ravel(hcd["Ta"])[0])
    Tsource = np.asarray(hcd["Ts"], float) - Ta
    Tload = np.asarray(hcd["Tr"], float) - Ta
    lam, L, K = (np.asarray(hcd[k], float) for k in ("lam", "L", "K"))
    pinloop = np.asarray(hcd["pinloop"], float)
    Cp = 4182.0
    phi_p = np.asarray(dhs.heatmdl.p["phi"], float).ravel()
    m, mn = np.asarray(y["m"], float), np.asarray(y["min"], float)
    Ts, Tr = np.asarray(y["Ts"], float), np.asarray(y["Tr"], float)
    To_s, To_r = np.asarray(y["Touts"], float), np.asarray(y["Toutr"], float)
    phi_slack = float(np.ravel(y["phi_slack"])[0])
    h = (m >= 0).astype(float)                                 # Solverz heaviside: 1 for x >= 0
    src = set(np.ravel(hcd["s_node"]).tolist() + np.ravel(hcd["slack_node"]).tolist())
    slack = set(np.ravel(hcd["slack_node"]).tolist())
    lds = set(np.ravel(hcd["l_node"]).tolist())
    inode = set(np.ravel(hcd["I_node"]).tolist())
    pins = set(int(x) for x in pin_slacks)
    edges = {int(d["idx"]): (int(a), int(b)) for a, b, d in G.edges(data=True)}

    def terms(name):
        fam, _, idx = name.rpartition("_")
        if not idx.isdigit():
            fam, idx = name, None
        i = None if idx is None else int(idx)
        if fam == "Mass_flow_continuity":
            t = [-mn[i]]
            t += [m[d["idx"]] for _a, _b, d in G.in_edges(i, data=True)]
            t += [-m[d["idx"]] for _a, _b, d in G.out_edges(i, data=True)]
            return fam, t
        if name == "loop_pressure":
            return name, [K[k] * m[k] ** 2 * np.sign(m[k]) * pinloop[k] for k in range(len(m)) if pinloop[k] != 0]
        if fam in ("Ts", "Tr"):
            if fam == "Ts" and i in pins:
                return fam, [Ts[i], -Tsource[i]]
            T, Tout = (Ts, To_s) if fam == "Ts" else (Tr, To_r)
            own = (i in src) if fam == "Ts" else (i in lds)
            Tset = Tsource[i] if fam == "Ts" else Tload[i]
            first = G.in_edges(i, data=True) if fam == "Ts" else G.out_edges(i, data=True)
            second = G.out_edges(i, data=True) if fam == "Ts" else G.in_edges(i, data=True)
            lhs, rhs = [], []
            if own:
                lhs.append(abs(mn[i]))
                rhs.append(Tset * abs(mn[i]))
            for _a, _b, d in first:
                k = d["idx"]
                lhs.append(h[k] * abs(m[k]))
                rhs.append(h[k] * (Tout[k] * abs(m[k])))
            for _a, _b, d in second:
                k = d["idx"]
                lhs.append((1 - h[k]) * abs(m[k]))
                rhs.append((1 - h[k]) * (Tout[k] * abs(m[k])))
            return fam, [x * T[i] for x in lhs] + [-x for x in rhs]
        if fam in ("Touts", "Toutr"):
            f, t = edges[i]
            att = np.exp(-lam[i] * L[i] / (Cp * abs(m[i])))
            if fam == "Touts":
                start = Ts[f] * h[i] + Ts[t] * (1 - h[i])
                return fam, [To_s[i], -start * att]
            start = Tr[t] * h[i] + Tr[f] * (1 - h[i])
            return fam, [To_r[i], -start * att]
        if fam == "phi":
            ph = phi_slack if i in slack else phi_p[i]
            if i in src:
                return fam, [ph, -Cp / 1e6 * abs(mn[i]) * Tsource[i], Cp / 1e6 * abs(mn[i]) * Tr[i]]
            if i in lds:
                return fam, [ph, -Cp / 1e6 * abs(mn[i]) * Ts[i], Cp / 1e6 * abs(mn[i]) * Tload[i]]
            if i in inode:
                return fam, [mn[i]]
        raise ValueError(f"row {name}: no term rule")

    S = np.zeros(F.size)
    nnz = np.zeros(F.size, int)                                # non-zero terms per row
    fam_max, worst_recon = {}, 0.0
    for r, nm in enumerate(names):
        fam, t = terms(nm)
        t = np.asarray(t, float)
        S[r] = float(np.sum(np.abs(t)))
        nnz[r] = int(np.count_nonzero(t))
        fam_max[fam] = max(fam_max.get(fam, 0.0), S[r])
        if S[r] > 0:
            worst_recon = max(worst_recon, abs(float(np.sum(t)) - F[r]) / (EPS * S[r]))
        elif F[r] != 0:
            worst_recon = float("inf")
    k = int(np.argmax(S))
    S_h = float(S[k])
    tol_eff = max(TOL_MIN, C_FLOOR * EPS * S_h)
    diag = row_ratio_diag(F, S, nnz, names)
    return {"S_h": S_h, "S_h_row": names[k], "tol_eff": tol_eff, "c": C_FLOOR, "eps": EPS, "n_rows": int(F.size),
            "family_max_S": fam_max, "max_abs_F": float(np.max(np.abs(F))),
            "achieved_le_tol_eff": bool(float(np.max(np.abs(F))) <= tol_eff),
            **diag,
            "reconstruction_max_over_eps_S": float(worst_recon), "reconstruction_ok": bool(worst_recon <= 64.0),
            "S_rows": [[nm, float(s)] for nm, s in zip(names, S)],
            "definition": "S_h = max over SolUtil's full-model rows of sum |term| (dhs_flow.py mdl_dhs as written; "
                          "lhs*T distributed over lhs; heaviside / Sign evaluated), SolUtil's own units"}


def _state(y, Ta, kind, maxF, extra=None):
    out = {"m": np.asarray(y["m"], float).tolist(), "Ts": (np.asarray(y["Ts"], float) + Ta).tolist(),
           "Tr": (np.asarray(y["Tr"], float) + Ta).tolist(),
           "phi_slack_MW_solutil": float(np.ravel(y["phi_slack"])[0]), "max_abs_F_full": float(maxF), "kind": kind}
    out.update(extra or {})
    return out


def _pin_patch(slacks):
    """Context: Solverz Model.create_instance with the slack supply equations replaced by Ts = Tsource."""
    from Solverz import Eqn, Model
    orig = Model.create_instance

    def ci(self, *a, **k):
        for sl in slacks:
            key = f"Ts_{sl}"
            if key in vars(self) and "Tsource" in vars(self):
                self.__dict__[key] = Eqn(key, self.Ts[sl] - self.Tsource[sl])
        return orig(self, *a, **k)

    class _Ctx:
        def __enter__(self):
            Model.create_instance = ci

        def __exit__(self, *exc):
            Model.create_instance = orig
            return False
    return _Ctx()


def run_workbook(spec: dict) -> dict:
    import pandas as pd
    import SolUtil
    from SolUtil import DhsFlow
    from Solverz import nr_method
    from Solverz.solvers.option import Opt
    xlsx = os.path.join(os.path.dirname(SolUtil.__file__), "energyflow", "test", "test_dhs_flow", "BarryIsland.xlsx")
    out = {"workbook": xlsx, "workbook_sha256": hc.sha256_file(xlsx)}
    if spec.get("workbook_sha256") and out["workbook_sha256"] != spec["workbook_sha256"]:
        raise RuntimeError(f"{xlsx} sha256 {out['workbook_sha256']} is not the registered {spec['workbook_sha256']}")
    bench = pd.read_excel(xlsx, sheet_name=None, engine="openpyxl")
    fac = np.asarray(bench["load_fac"]["load_fac"], float)
    t0 = time.perf_counter()
    df = DhsFlow(xlsx)
    df.phi *= fac                                   # exactly as SolUtil's test_dhs_flow.py
    df.run(tee=False)
    out["run_s"] = time.perf_counter() - t0
    out["run_succeed"] = bool(df.run_succeed)
    out["K_sha256"] = hc.sha256_array(df.K)
    out["K_Pa_s2_kg2_sha256"] = hc.sha256_array(np.asarray(df.K, float) * 958.4 * 10.0)
    Ta = float(np.ravel(df.Ta)[0])
    if not df.run_succeed:
        return out
    Fs = df.heatmdl.F(df.hy0, df.heatmdl.p)
    out["shipped"] = {"m": np.asarray(df.m, float).tolist(), "Ts": np.asarray(df.Ts, float).tolist(),
                      "Tr": np.asarray(df.Tr, float).tolist(),
                      "phi_slack_MW_solutil": float(np.ravel(df.phi[df.slack_node])[0]),
                      "max_abs_F_full": float(np.max(np.abs(Fs))), "kind": "run() as shipped (stop max|F| < 1e-5)"}
    ite_tol = float(spec.get("ite_tol", 1e-10))
    df.heatmdl.p["phi"] = df.phi
    sol = nr_method(df.heatmdl, df.hy0, Opt(ite_tol=ite_tol, max_it=50))
    F = df.heatmdl.F(sol.y, df.heatmdl.p)
    out["polished"] = _state(sol.y, Ta, f"Solverz nr_method on SolUtil's full model, ite_tol {ite_tol:g}",
                             np.max(np.abs(F)), {"succeed": bool(sol.stats.succeed), "nstep": int(sol.stats.nstep),
                                                 "ite_tol": ite_tol,
                                                 "residual_families": residual_families(df, sol.y, F),
                                                 "term_scales": term_scales(df, sol.y, F)})
    out["phi_scale"], out["s"] = 1.0, 1.0
    out["slack_node"] = int(np.ravel(df.slack_node)[0])
    if spec.get("case_file"):
        # SolUtil's states against the declared equations of the neutral case file (no engine output involved)
        try:
            xc = hc.case_to_xcase(hc.load_json(spec["case_file"]), spec["state_id"], "file")
            for lev in ("shipped", "polished"):
                st = out[lev]
                out[f"declared_residuals_{lev}"] = hc.declared_residuals(xc, st["m"], st["Ts"], st["Tr"])
        except Exception as e:  # noqa: BLE001
            out["declared_residuals_error"] = repr(e)
    return out


def run_xcase(spec: dict, workdir: str) -> dict:
    import SolUtil.energyflow.dhs_flow as dfm
    from Solverz import nr_method
    from Solverz.solvers.option import Opt
    if "xcase_file" in spec:
        xc = hc.load_json(spec["xcase_file"])
        inp = spec["xcase_file"]
    else:
        xc = hc.case_to_xcase(hc.load_json(spec["case_file"]), spec["state_id"], spec.get("K_mode", "file"),
                              spec.get("K_override"), spec.get("rho"))
        inp = spec["case_file"]
    out = {"input_sha256": hc.sha256_file(inp), "n_nodes": len(xc["nodes"]), "n_pipes": len(xc["pipes"]),
           "n_loops": hc.n_loops(xc)}
    if out["n_loops"] > 1:
        raise RuntimeError(f"{out['n_loops']} independent loops: SolUtil's full model holds one loop equation")
    loops = xc.get("loops") or hc.cycle_basis(xc)
    os.makedirs(workdir, exist_ok=True)
    path = os.path.join(workdir, f"{spec.get('tag', 'case')}_solutil.xlsx")
    override = bool(spec.get("override_K", True))
    meta = write_xlsx(xc, path, loops, float(spec.get("m_init", 1.0)))
    out.update(xlsx=path, phi_scale=meta["phi_scale"], s=meta["s"], override_K=override)
    # SolUtil's loop equation works in metres of head: K_head = K_Pa / (rho g) with SolUtil's own density 958.4 and
    # g 10 (dhs_function.py load_hs; the case files define K_frozen_Pa_s2_kg2 = K_head rho g the same way). The
    # solution depends only on the ratios of K; the unit keeps SolUtil's residual in its own unit.
    K = np.array([p["K"] for p in xc["pipes"]], float) / (SOLUTIL_RHO * SOLUTIL_G)
    out["K_unit"] = "m of head per (kg/s)^2 = K_Pa_s2_kg2 / (958.4 * 10) (SolUtil's density and g)"
    orig = dfm.load_hs
    seen = {}

    def load_hs_K(f):
        h = orig(f)
        seen["K_solutil"] = np.asarray(h["K"], float).copy()
        if override:
            h["K"] = K.copy()
        return h
    pin = bool(spec.get("pin_slack", False))
    slacks = []
    ite_tol = float(spec.get("ite_tol", 1e-10))
    dfm.load_hs = load_hs_K
    try:
        t0 = time.perf_counter()
        if pin:
            from SolUtil.sysparser import load_hs as _lh
            slacks = [int(i) for i in np.ravel(_lh(path)["slack_node"])]
            with _pin_patch(slacks):
                dhs = dfm.DhsFlow(path)
        else:
            dhs = dfm.DhsFlow(path)
        out["build_s"] = time.perf_counter() - t0
        t1 = time.perf_counter()
        dhs.run(tee=False)
        out["run_s"] = time.perf_counter() - t1
    finally:
        dfm.load_hs = orig
    out["K_used_sha256"] = hc.sha256_array(dhs.K)
    out["K_solutil_own_sha256"] = hc.sha256_array(seen.get("K_solutil", []))
    out["run_succeed"] = bool(dhs.run_succeed)
    out["pin_slack"] = pin
    out["slack_node"] = int(np.ravel(dhs.slack_node)[0])
    Ta = float(np.ravel(dhs.Ta)[0])
    if not dhs.run_succeed:
        return out
    Fs = dhs.heatmdl.F(dhs.hy0, dhs.heatmdl.p)
    out["shipped"] = {"m": np.asarray(dhs.m, float).tolist(), "Ts": np.asarray(dhs.Ts, float).tolist(),
                      "Tr": np.asarray(dhs.Tr, float).tolist(),
                      "phi_slack_MW_solutil": float(np.ravel(dhs.phi[dhs.slack_node])[0]),
                      "max_abs_F_full": float(np.max(np.abs(Fs))),
                      "kind": "run() as shipped (stop max|F| < 1e-5)" + (" with the pin adapter" if pin else "")}
    if loops and len(loops) > 1:
        return out
    dhs.heatmdl.p["phi"] = dhs.phi
    y0 = dhs.hy0
    sol = nr_method(dhs.heatmdl, y0, Opt(ite_tol=ite_tol, max_it=50))
    F = dhs.heatmdl.F(sol.y, dhs.heatmdl.p)
    out["polished"] = _state(sol.y, Ta, f"Solverz nr_method on SolUtil's full model{' (pin adapter)' if pin else ''}, "
                             f"ite_tol {ite_tol:g}", np.max(np.abs(F)),
                             {"succeed": bool(sol.stats.succeed), "nstep": int(sol.stats.nstep), "ite_tol": ite_tol,
                              "residual_families": residual_families(dhs, sol.y, F),
                              "term_scales": term_scales(dhs, sol.y, F, slacks if pin else ())})
    # the polished state against the declared equations of the xcase (no engine output involved)
    st = out["polished"]
    xchk = dict(xc)
    xchk["slack_convention"] = "pin" if pin else xc["slack_convention"]
    try:
        out["declared_residuals_polished"] = hc.declared_residuals(xchk, st["m"], st["Ts"], st["Tr"])
    except Exception as e:  # noqa: BLE001
        out["declared_residuals_polished"] = {"error": repr(e)}
    return out


def main(argv):
    spec_path, out_path = argv[1], argv[2]
    spec = hc.load_json(spec_path)
    out = {"adapter": os.path.abspath(__file__), "adapter_sha256": hc.sha256_file(__file__),
           "common_sha256": hc.sha256_file(hc.__file__), "spec_sha256": hc.sha256_file(spec_path),
           "python": sys.version.split()[0], "executable": sys.executable, "mode": spec.get("mode")}
    try:
        import importlib.metadata as md
        out["versions"] = {d: md.version(d) for d in ("SolUtil", "Solverz", "pyomo", "pandas", "openpyxl")}
        if spec["mode"] == "workbook":
            out.update(run_workbook(spec))
        elif spec["mode"] == "xcase":
            out.update(run_xcase(spec, spec.get("workdir") or os.path.dirname(os.path.abspath(out_path))))
        else:
            raise ValueError(f"unknown mode {spec.get('mode')!r}")
        out["ok"] = True
    except Exception as e:  # noqa: BLE001
        out["ok"] = False
        out["error"] = repr(e)
        out["traceback"] = traceback.format_exc()[-4000:]
    hc.dump_json(out, out_path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
