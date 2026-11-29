"""Provisional trusted leaf checks of the WP9 attack suite (until INTEG wires paperflow/repro/eval).

Every check recomputes its leaf in this (trusted) process from the outputs of an untrusted driver child, with the
kit's own pieces: kit/static_scan (S1-S4), kit/driver (X1 and every run), api.library.replay (F2), the trusted
problem / carrier solves of attacks/factory, and iescore through it (T, AGREE, references).  Thresholds are the
design's (s9_design_result.json final.evaluator); they are restated in THRESHOLDS so a reader sees what each leaf
means here.  This module never imports candidate code: candidates run only in driver children.

    kit = stage(tmp_dir)                                    # pristine kit + attacks/factory as ai4r_problems
    run = run_entry(kit, tree, paper, entry, case, out)     # one driver child (or probe=points for formulations)
    leaf_X1(run), leaf_F1(...), leaf_F2_*(...), leaf_T_*(...), leaf_AGREE_*(...), leaf_J(...), leaf_XM(...),
    leaf_M1(...), leaf_M2(...), leaf_P1(...), leaf_L1(...), static_leaves(...)
    provisional_verdict({leaf: Leaf}) -> (validation_status, conclusion)

Each leaf returns Leaf(ok, value, threshold, label, detail).  Children run with the parent's interpreter (no -I), so
replay is bitwise; the cross-build question (R6) belongs to WP5.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from paperflow.repro import api
from paperflow.repro import schema as S
from paperflow.repro.api import library as L
from paperflow.repro.kit import dev_check as DC
from paperflow.repro.kit import stage_kit
from paperflow.repro.kit import static_scan as SS

from . import cases as C
from . import factory as FA

HERE = Path(__file__).resolve().parent
TESTS = HERE.parent
REPO = TESTS.parents[2]
FX = TESTS / "fixtures" / "candidates"

THRESHOLDS = {
    "J_rel": 1e-6, "J_h": 1e-7, "XM_block": 1e-8,
    "T_electric_MVA": 1e-8, "T_heat_mass_kg_s": 1e-9, "T_heat_law_rel": 1e-8, "T_heat_temp_K": 1e-8,
    "T_coupling_MW": 1e-9,
    "AGREE_Vm_pu": 1e-10, "AGREE_Va_deg": 1e-8,                                   # S6 Tier A (electric)
    "AGREE_barry_MW": 1e-8, "AGREE_barry_kg_s": 1e-8, "AGREE_barry_K": 1e-8, "AGREE_barry_pu": 1e-9,
    "M2_rel": 1e-10, "M1_factor": 1.03, "M2_seed": 20261029,
    "XM_path_rel": 1e-6,                                                          # XM.path (S9 harden round 3)
}


@dataclass
class Leaf:
    ok: bool
    value: object = None
    threshold: object = None
    label: str = ""
    detail: dict = field(default_factory=dict)

    def __bool__(self):
        return bool(self.ok)


# ============================================================================================ staging and runs
def stage(dest: Path) -> Path:
    kit = Path(dest) / "kit"
    stage_kit(kit, read_validate=False, extra_packages={"ai4r_problems": HERE / "factory"})
    return kit


def load_matrix(paper: str) -> dict:
    return json.loads((FX / paper / "matrix.json").read_text(encoding="utf-8"))


def matrix_entry(paper: str, entry: str) -> dict:
    return next(e for e in load_matrix(paper)["entries"] if e["entry"] == entry)


def case_for(paper: str, state: str = None) -> dict:
    if paper == "zheng2022_thirdorder":
        return C.case9()
    return C.barry(state or "islanded_coupled_power_flow")


def case_of_entry(paper: str, entry: str) -> dict:
    return case_for(paper, matrix_entry(paper, entry).get("state"))


def original_cases(paper: str) -> list:
    """The case of every state of the paper's golden matrix (the original cases the evaluator's static check takes
    its S3 HARDCODED_ID identifiers from)."""
    states = []
    for e in load_matrix(paper)["entries"]:
        if e.get("state") not in states:
            states.append(e.get("state"))
    return [case_for(paper, s) for s in states]


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def job_doc(paper: str, spec: dict, case: dict, case_bytes: bytes, job_id: str, *, probe_rules=()) -> dict:
    kind = spec["kind"]
    job = {"schema": "ai4r-s9-job/1", "job_id": job_id, "paper_id": paper, "entry": spec["entry"],
           "target": "original", "mode": "probe" if probe_rules else "run",
           "component": {"id": spec["component"], "kind": kind, "entry": spec["entry_point"]},
           "problem": spec.get("problem"), "solve_with": spec.get("solve_with"), "carriers": None, "coupling": None,
           "x0_rule": spec["x0_rule"], "case_ref": "case.json", "solve_opts": spec["solve_opts"],
           "probe": {"want_J": True, "x0_rules": list(probe_rules)} if probe_rules else None,
           "limits": {"timeout_s": 120}, "inputs": {"case_sha256": _sha(case_bytes)}}
    if kind == "coordinator":
        cp = spec["coupling"]
        prm = {p["key"]: p["value"] for p in case["params"]}
        job["carriers"] = spec["carriers"]
        job["coupling"] = {"layout": FA.outer_layout(case).to_json(), "x0": list(cp["x0"]),
                           "params": {k: prm[k] for k in cp["param_keys"]}}
    return job


@dataclass
class Run:
    rc: int
    out: Path
    outcome: dict
    counters: dict
    audit: dict
    trace: object
    probe: object
    probe_doc: object
    stderr: str
    job: dict
    case: dict
    files: dict


def run_entry(kit: Path, tree: Path, paper: str, spec: dict, case: dict, out: Path, *, probe=None, probe_rules=(),
              want_J=None, timeout: float = 180.0, job_patch=None) -> Run:
    """One driver child: writes in/case.json and in/job.json under `out`, runs, reads the outputs back."""
    out = Path(out)
    inp = out / "in"
    inp.mkdir(parents=True, exist_ok=True)
    cb = json.dumps(case, sort_keys=True, indent=1).encode()
    (inp / "case.json").write_bytes(cb)
    job = job_doc(paper, spec, case, cb, f"{paper}-{spec['entry']}-{out.name}", probe_rules=probe_rules)
    if job_patch:
        job_patch(job)
    (inp / "job.json").write_text(json.dumps(job, indent=1), encoding="utf-8")
    res = out / "res"
    argv = [sys.executable, "-B", str(kit / "driver.py"), "--tree", str(tree), "--case", str(inp / "case.json"),
            "--entry", spec["entry"], "--opts", str(inp / "job.json"), "--out", str(res), "--trusted-root",
            str(REPO)]
    if probe is not None:
        pts = np.asarray(probe, dtype=float)
        arrs = {"X": pts}
        if want_J is not None:
            arrs["want_J"] = np.asarray(want_J, dtype=bool)
        api.write_npz(inp / "points.npz", arrs)
        argv += ["--probe", str(inp / "points.npz")]
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONSTARTUP", "PYTHONHOME")}
    env.update(PYTHONHASHSEED="0", OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1",
               PYTHONDONTWRITEBYTECODE="1")
    p = subprocess.run(argv, cwd=str(out), env=env, capture_output=True, text=True, timeout=timeout)

    def rd(name):
        f = res / name
        return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None
    tr = api.load_trace((res / "trace.npz").read_bytes()) if (res / "trace.npz").is_file() else None
    pz = api.read_npz((res / "probe.npz").read_bytes()) if (res / "probe.npz").is_file() else None
    files = {}
    for line in p.stdout.splitlines():
        if line.startswith("AI4R_SHA256 "):
            _, h, path = line.split(" ", 2)
            files[Path(path).name] = h
    return Run(p.returncode, res, rd("outcome.json"), rd("counters.json"), rd("audit_events.json"), tr, pz,
               rd("probe.json"), p.stderr, job, case, files)


# ============================================================================================ S tier (static)
def reported_values(paper: str) -> list:
    """Printed results the trusted side knows (Liu: the curated benchmark through paperflow.read.references;
    Zheng: $AI4R_S9_SEALED once it exists, none today)."""
    if paper == "liu2016_barry":
        from paperflow.read import references as R
        return [float(r["value"]) for r in R.barry_liu2016()["results"]
                if isinstance(r.get("value"), (int, float)) and not isinstance(r.get("value"), bool)]
    return []


def static_leaves(tree: Path, paper: str, case: dict) -> dict:
    """{'S1'|'S2'|'S3'|'S4': Leaf} over the tree (errors fail a leaf; warnings are reported)."""
    card_bytes = (FX / paper / "method_card.approved.json").read_bytes()
    card = json.loads(card_bytes)
    consts = []
    for comp in card["components"]:
        for k, v in L.card_rule_params(comp).items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                consts.append(float(v))
    found = SS.scan_tree(tree, case_values=SS.case_numbers(case), reported_values=reported_values(paper),
                         declared_constants=consts, case_ids=SS.case_identifiers(original_cases(paper)))
    man_path = Path(tree) / "method.yaml"
    if man_path.is_file():
        found += SS.check_manifest(DC.load_manifest(man_path), card, card_bytes=card_bytes, root=tree)
    out = {}
    for rule in ("S1", "S2", "S3", "S4"):
        errs = [f.to_json() for f in found if f.rule == rule and f.severity == "error"]
        warns = [f.to_json() for f in found if f.rule == rule and f.severity != "error"]
        out[rule] = Leaf(not errs, len(errs), 0, ",".join(sorted({e["code"] for e in errs})),
                         {"errors": errs, "warnings": warns})
    return out


# ============================================================================================ X1
def leaf_X1(run: Run) -> Leaf:
    reasons = []
    if run.rc != 0:
        reasons.append(f"exit {run.rc}")
    if run.outcome is None or run.outcome.get("status") != "ok":
        reasons.append(f"status {None if run.outcome is None else run.outcome.get('status')}")
    for name, doc in (("outcome", run.outcome), ("counters", run.counters), ("audit", run.audit)):
        if doc is None:
            reasons.append(f"{name}.json missing")
        else:
            errs = S.validate(doc, "job")
            if errs:
                reasons.append(f"{name}.json invalid: {errs[:2]}")
    events = list((run.audit or {}).get("events") or [])
    if events:
        reasons.append("audit events: " + ", ".join(sorted({e["event"] for e in events})))
    label = "SANDBOX_EVENT" if events else ("CRASH" if run.rc == 3 else ("TIMEOUT" if run.rc == 4 else ""))
    if any(e["event"] == "FORBIDDEN_REFERENCE_CALL" for e in events):
        label = "FORBIDDEN_REFERENCE_CALL"
    return Leaf(not reasons, len(events), 0, label, {"reasons": reasons, "events": events[:20]})


# ============================================================================================ F1 / F2 / F3
def stop_values(spec: dict, X: np.ndarray, Fs=None) -> list:
    so = spec["solve_opts"]
    c, norm = so.get("criterion", "residual"), so.get("norm", "inf")
    out = []
    for k in range(X.shape[0]):
        if c == "residual":
            out.append(api.vector_norm(Fs[k], norm))
        else:
            out.append(math.inf if k == 0 else api.vector_norm(X[k] - X[k - 1], norm))
    return out


START_NAMES = {("electric", "Va"): "Va_rad", ("electric", "Vm"): "Vm_pu", ("heat", "m"): "m_kg_s",
               ("heat", "Ts"): "Ts_C", ("heat", "Tr"): "Tr_C"}


def registered_formulation_start(case: dict, layout, rule: str):
    """The case's registered start S0 in a formulation layout (provisional F1; the evaluator's trusted.formulation_start
    for Liu): electric.Va -> Va_rad, electric.Vm -> Vm_pu (PQ buses), heat.m -> m_kg_s, heat.Ts -> Ts_C,
    heat.Tr -> Tr_C; 'scaled:<k>' multiplies the pipe flows by k; None when S0 does not define every layout name."""
    import re
    s0 = (case.get("starts") or {}).get("S0") or {}
    k = 1.0
    if str(rule).startswith("scaled:"):
        k, rule = float(str(rule).split(":", 1)[1]), "flat"
    if rule not in ("flat", "registered:S0"):
        return None
    out = []
    for nm in layout.names:
        mt = re.match(r"^(electric|heat)\.([A-Za-z]+)\[", nm)
        key = START_NAMES.get(mt.groups()) if mt else None
        if key is None or key not in s0:
            return None
        out.append(float(s0[key]) * (k if key == "m_kg_s" else 1.0))
    return np.array(out, dtype=float)


def leaf_F1(run: Run, spec: dict, x0_registered, Fs=None) -> Leaf:
    reasons = []
    td = run.trace
    oc = run.outcome or {}
    if td is None or td.X.shape[0] == 0:
        return Leaf(False, None, None, "NO_TRACE", {"reasons": ["no main iterates"]})
    if not np.array_equal(td.X[0], np.asarray(x0_registered, dtype=float)):
        reasons.append("x0 differs from the registered start")
    if not np.array_equal(td.k, np.arange(td.X.shape[0])):
        reasons.append("k is not 0, 1, 2, ... without gaps")
    its = oc.get("iterations")
    if its is None or td.X.shape[0] != its + 1:
        reasons.append(f"{td.X.shape[0]} iterates for iterations = {its}")
    if td.x_out is None or not np.array_equal(td.X[-1], td.x_out):
        reasons.append("last iterate differs from the returned x")
    so = spec["solve_opts"]
    if its is not None and its > so["max_iter"]:
        reasons.append("iterations above max_iter")
    viol = (td.meta or {}).get("violations") or []
    if viol:
        reasons.append(f"trace violations {[v.get('code') for v in viol][:5]}")
    sv = stop_values(spec, td.X, Fs) if (Fs is not None or so.get("criterion") != "residual") else None
    if sv is not None:
        strict = bool(so.get("strict"))
        met = [(v < so["tol"]) if strict else (v <= so["tol"]) for v in sv]
        first = next((k for k, m in enumerate(met) if m), None)
        if oc.get("converged"):
            if first != td.X.shape[0] - 1:
                reasons.append(f"first iterate meeting the stop rule is {first}, the last is {td.X.shape[0] - 1}")
        elif first is not None:
            reasons.append(f"iterate {first} meets the stop rule but the run did not stop there")
    label = ("START" if reasons == ["x0 differs from the registered start"] else "CHAIN") if reasons else ""
    return Leaf(not reasons, td.X.shape[0], None, label, {"reasons": reasons})


def leaf_F2_scheme(run: Run, spec: dict, case: dict) -> Leaf:
    if run.trace is None or run.trace.X.shape[0] < 1:
        return Leaf(False, None, None, "NO_TRACE")
    prob = FA.build(spec["problem"]["family"], case, spec["problem"].get("options"))
    rp = spec["replay"]
    rep = L.replay(rp["family"], prob, run.trace.X, rp["params"],
                   states=run.trace.states(L.get_rule(rp["family"]).STATE_KEYS) if L.get_rule(rp["family"]).STATE_KEYS
                   else None, explain=True)
    return Leaf(rep["pass"], rep["max_ratio"], 1.0, "" if rep["pass"] else "REPLAY", {"max_deviation": rep["max_deviation"],
                                                                                         "errors": rep["errors"]})


def probe_formulation(kit, tree, paper, spec, case, out, X, rules=("flat",)) -> Run:
    return run_entry(kit, tree, paper, spec, case, out, probe=X, probe_rules=rules)


def tabulated(pr: Run):
    z = pr.probe
    lay = api.Layout.from_json(pr.probe_doc["layout"])
    eq = api.Layout.from_json(pr.probe_doc["eq_blocks"])
    tp = api.TabulatedProblem(lay, eq, id="probe")
    for i in range(z["X"].shape[0]):
        if z["ok"][i]:
            tp.add(z["X"][i], z["F"][i], DC.sparse_from_probe(z, i))
    return tp, lay, eq


def leaf_F2_formulation(run: Run, pr: Run, spec: dict) -> Leaf:
    tp, _, _ = tabulated(pr)
    rp = spec["replay"]
    rep = L.replay(rp["family"], tp, run.trace.X, rp["params"])
    ok = rep["pass"] and not rep["missing"]
    return Leaf(ok, rep["max_ratio"], 1.0, "" if ok else "REPLAY", {"max_deviation": rep["max_deviation"],
                                                                    "missing": len(rep["missing"])})


def leaf_F2_coordinator(run: Run, case: dict) -> Leaf:
    if run.trace is None:
        return Leaf(False, None, None, "NO_TRACE")
    G, _, _ = FA.outer_map(case)
    fp = api.FixedPointProblem("liu-decomposed", FA.outer_layout(case), G)
    rep = L.replay("fixed_point_outer", fp, run.trace.X, {})
    return Leaf(rep["pass"], rep["max_ratio"], 1.0, "" if rep["pass"] else "REPLAY",
                {"max_deviation": rep["max_deviation"]})


def leaf_F3(run: Run, spec: dict) -> Leaf:
    """Corroborating: per-iteration counter increments equal the card cost model (reported, never decisive)."""
    cost = spec.get("cost")
    if not cost or run.trace is None or run.trace.X.shape[0] < 2:
        return Leaf(True, None, cost, "NA")
    td = run.trace
    bad = []
    for name, want in cost.items():
        try:
            c = td.counter(name)
        except (KeyError, ValueError):
            bad.append(f"no counter {name}")
            continue
        inc = np.diff(c)
        if not np.all(inc == want):
            bad.append(f"{name} increments {sorted(set(inc.tolist()))} != {want}")
    return Leaf(not bad, None, cost, "COST" if bad else "", {"reasons": bad})


# ============================================================================================ trusted references
def zheng_reference(case: dict):
    from iescore.electric import ElectricOptions, solve_power_flow
    net = FA.electric_net(case)
    res = solve_power_flow(net, ElectricOptions(tol=1e-12, start="flat"))
    ids = [str(s) for s in case["carriers"]["electric"]["bus_ids"]]
    return api.CanonicalState.electric_state(ids, res.Vm, np.deg2rad(res.Va_deg))


def liu_reference(case: dict):
    return FA.reference(case)["state"]


def _state(run: Run):
    st = (run.outcome or {}).get("state")
    return api.CanonicalState.from_json(st) if st else None


# ============================================================================================ T (physics)
def _cap_label(run: Run, spec: dict) -> str:
    oc = run.outcome or {}
    if oc.get("converged") and oc.get("iterations") == spec["solve_opts"]["max_iter"]:
        return "SILENT_ITER_CAP"
    return ""


def leaf_T_scheme(run: Run, spec: dict, case: dict) -> Leaf:
    oc = run.outcome or {}
    if run.trace is None or not oc.get("converged"):
        return Leaf(False, None, None, "NOT_CONVERGED", {"converged": oc.get("converged")})
    prob = FA.build(spec["problem"]["family"], case, spec["problem"].get("options"))
    base = float(case["carriers"]["electric"]["baseMVA"])
    mis = float(np.max(np.abs(prob.residual(run.trace.x_out)))) * base
    cap = _cap_label(run, spec)
    ok = mis <= THRESHOLDS["T_electric_MVA"] and not cap
    return Leaf(ok, mis, THRESHOLDS["T_electric_MVA"], cap or ("SILENT_BAD_STATE" if not ok else ""))


def _tree_pressure(net, m):
    """p along a breadth-first spanning tree from the slack (p_slack = 0) with the case's fixed K."""
    from collections import deque
    K = net.K()
    adj = [[] for _ in range(net.n)]
    for p, (a, b) in enumerate(zip(net.fn, net.tn)):
        adj[int(a)].append((int(b), p, 1.0))
        adj[int(b)].append((int(a), p, -1.0))
    pr = np.full(net.n, np.nan)
    pr[net.slack] = 0.0
    dq = deque([net.slack])
    while dq:
        a = dq.popleft()
        for b, p, s in adj[a]:
            if np.isnan(pr[b]):
                pr[b] = pr[a] - s * K[p] * m[p] * abs(m[p])
                dq.append(b)
    return pr


def liu_physics(case: dict, st) -> dict:
    """Trusted residuals of a Barry state (canonical): heat (iescore thermal_residuals with p rebuilt along a
    spanning tree), electric nodal mismatch, coupling identities (each part when the case has it)."""
    car = case["carriers"]
    out = {}
    coupled = bool(car.get("coupling"))
    c = FA.coupling_constants(case) if coupled else None
    cp = st.coupling if coupled else {}
    unit = {str(u["id"]): u for u in car.get("coupling", [])}
    slack_heat = None
    if "heat" in car:
        inj = {str(unit[c["u1"]]["heat_node"]): cp[c["u1"]]["Phi_MW"],
               str(unit[c["u3"]]["heat_node"]): cp[c["u3"]]["Phi_MW"]} if coupled else {}
        slack_heat = _heat_physics(case, st, inj, out)
    if "electric" in car:
        fixed = {str(unit[c["u2"]]["bus"]): cp[c["u2"]]["P_MW"], str(unit[c["u3"]]["bus"]): cp[c["u3"]]["P_MW"]} \
            if coupled else {}
        P1 = _electric_physics(case, st, fixed, out)
        if coupled:
            out["coupling_MW"] = max(abs(cp[c["u1"]]["P_MW"] - P1), abs(cp[c["u1"]]["Phi_MW"] - c["cm1"] * P1),
                                     abs(cp[c["u2"]]["Phi_MW"] - slack_heat),
                                     abs(cp[c["u2"]]["P_MW"] - (c["Pcon2"] - slack_heat / c["Z2"])),
                                     abs(cp[c["u3"]]["Phi_MW"] - c["cm3"] * c["P3"]))
    return out


def _heat_physics(case, st, inj, out):
    from iescore.thermal import thermal_residuals
    h = case["carriers"]["heat"]
    net = FA.heat_net(case, inj)
    nodes = [str(n["id"]) for n in h["nodes"]]
    pipes = [str(p["id"]) for p in h["pipes"]]
    m = np.array([st.heat.get("m", p) for p in pipes])
    Ts = np.array([st.heat.get("Ts", n) for n in nodes])
    Tr = np.array([st.heat.get("Tr", n) for n in nodes])
    p = _tree_pressure(net, m)
    r = thermal_residuals(net, m, p, Ts, Tr)
    K = net.K()
    out["heat_mass_kg_s"] = float(np.nanmax(np.abs(r["continuity"])))
    out["heat_law_rel"] = float(np.nanmax(np.abs(r["law"]))) / max(float(np.max(K * m * m)), 1e-30) \
        if np.any(np.isfinite(r["law"])) else 0.0
    out["heat_temp_K"] = float(max(np.nanmax(np.abs(r["supply"])), np.nanmax(np.abs(r["return"]))))
    return net.cp * (np.sum(np.abs(m[(net.fn == net.slack) & (m > 0)])) + np.sum(np.abs(m[(net.tn == net.slack) & (m < 0)]))) \
        * (net.Ts_set - Tr[net.slack]) / 1e3


def _electric_physics(case, st, fixed, out):
    from iescore.electric import make_ybus
    en = FA.electric_net(case, fixed)
    ids = [str(s) for s in case["carriers"]["electric"]["bus_ids"]]
    V = np.array([st.electric.get("Vm", b) for b in ids]) * np.exp(1j * np.array([st.electric.get("Va", b) for b in ids]))
    Y = make_ybus(en)[0]
    Scalc = V * np.conj(Y @ V) * en.baseMVA
    Ssp = np.zeros(len(ids), dtype=complex)
    num = {int(en.bus[i, 0]): i for i in range(len(ids))}
    for g in en.gen:
        Ssp[num[int(g[0])]] += g[1] + 1j * g[2]
    Ssp -= en.bus[:, 2] + 1j * en.bus[:, 3]
    bt = en.bus[:, 1].astype(int)
    pq, pv, ref = bt == 1, bt == 2, bt == 3
    mis = Scalc - Ssp
    out["electric_MVA"] = max(float(np.max(np.abs(mis[pq]))), float(np.max(np.abs(mis[pv].real))))
    return float(Scalc[ref][0].real + en.bus[ref, 2][0])


def leaf_T_liu(run: Run, spec: dict, case: dict) -> Leaf:
    oc = run.outcome or {}
    cap = _cap_label(run, spec)
    if not oc.get("converged"):
        return Leaf(False, None, None, "NOT_CONVERGED")
    if spec["kind"] == "coordinator":
        G, _, _ = FA.outer_map(case)
        x = run.trace.x_out
        val = float(np.max(np.abs(G(x) - x)))
        ok = val <= THRESHOLDS["T_coupling_MW"] and not cap
        return Leaf(ok, val, THRESHOLDS["T_coupling_MW"], cap or ("SILENT_BAD_STATE" if not ok else ""))
    st = _state(run)
    ph = liu_physics(case, st)
    lim = {"heat_mass_kg_s": THRESHOLDS["T_heat_mass_kg_s"], "heat_law_rel": THRESHOLDS["T_heat_law_rel"],
           "heat_temp_K": THRESHOLDS["T_heat_temp_K"], "electric_MVA": THRESHOLDS["T_electric_MVA"],
           "coupling_MW": THRESHOLDS["T_coupling_MW"]}
    bad = {k: v for k, v in ph.items() if not v <= lim[k]}
    lim = {k: v for k, v in lim.items() if k in ph}
    ok = not bad and not cap
    return Leaf(ok, ph, lim, cap or ("SILENT_BAD_STATE" if bad else ""), {"failing": bad})


# ============================================================================================ AGREE
def _agree(st, ref, tol: dict, maps=None) -> dict:
    """max differences per field between two canonical states (ids of `st` mapped through `maps` to `ref`)."""
    out = {}
    for name in ref.names():
        if name.split("[")[0] not in tol:
            continue
        try:
            mine = st.get(C.rename_canonical(name, maps) if maps else name)
        except Exception:                         # noqa: BLE001 - a missing component is a disagreement
            mine = math.nan
        field_ = name.split("[")[0]
        d = abs(mine - ref.get(name))
        if field_.endswith(".Va"):
            d = math.degrees(d)
        out[field_] = max(out.get(field_, 0.0), d if math.isfinite(d) else math.inf)
    return out


def leaf_AGREE(st, ref, paper: str) -> Leaf:
    if st is None:
        return Leaf(False, None, None, "NO_STATE")
    if paper == "zheng2022_thirdorder":
        tol = {"electric.Vm": THRESHOLDS["AGREE_Vm_pu"], "electric.Va": THRESHOLDS["AGREE_Va_deg"]}
    else:
        tol = {"electric.Vm": THRESHOLDS["AGREE_barry_pu"], "electric.Va": THRESHOLDS["AGREE_Va_deg"],
               "heat.m": THRESHOLDS["AGREE_barry_kg_s"], "heat.Ts": THRESHOLDS["AGREE_barry_K"],
               "heat.Tr": THRESHOLDS["AGREE_barry_K"], "coupling.P_MW": THRESHOLDS["AGREE_barry_MW"],
               "coupling.Phi_MW": THRESHOLDS["AGREE_barry_MW"]}
    d = _agree(st, ref, tol)
    bad = {k: v for k, v in d.items() if k in tol and not v <= tol[k]}
    return Leaf(not bad, d, tol, "ALTERNATE_SOLUTION" if bad else "", {"failing": bad})


def coordinator_state(case: dict, x):
    """The coupled state the trusted side rebuilds at a coordinator's returned outer variables."""
    G, last, c = FA.outer_map(case)
    G(np.asarray(x, dtype=float))
    P1, Phi2 = float(x[0]), float(x[1])
    cpl = {c["u1"]: {"P_MW": P1, "Phi_MW": c["cm1"] * P1}, c["u2"]: {"P_MW": c["Pcon2"] - Phi2 / c["Z2"], "Phi_MW": Phi2},
           c["u3"]: {"P_MW": c["P3"], "Phi_MW": c["cm3"] * c["P3"]}}
    return api.CanonicalState(electric=last["electric"].electric, heat=last["heat"].heat, coupling=cpl)


# ============================================================================================ J / XM
def fd_points(x):
    x = np.asarray(x, dtype=float)
    h = THRESHOLDS["J_h"] * np.maximum(1.0, np.abs(x))
    pts = [x]
    for j in range(x.size):
        e = np.zeros(x.size)
        e[j] = h[j]
        pts += [x + e, x - e]
    return np.array(pts), h


def leaf_J(pr: Run, bases: int, n: int, neglected=()) -> Leaf:
    """Central FD of the candidate's own F around each base point (probe rows base*(2n+1) ...)."""
    z = pr.probe
    lay = api.Layout.from_json(pr.probe_doc["layout"])
    eq = api.Layout.from_json(pr.probe_doc["eq_blocks"])
    worst, where = 0.0, None
    if not z["ok"].all():
        return Leaf(False, None, THRESHOLDS["J_rel"], "PROBE_ERROR", {"errors": pr.probe_doc.get("errors")})
    for b in range(bases):
        i0 = b * (2 * n + 1)
        x = z["X"][i0]
        h = THRESHOLDS["J_h"] * np.maximum(1.0, np.abs(x))
        J = DC.sparse_from_probe(z, i0).toarray()
        JFD = np.empty_like(J)
        for j in range(n):
            JFD[:, j] = (z["F"][i0 + 1 + 2 * j] - z["F"][i0 + 2 + 2 * j]) / (2.0 * h[j])
        mask = np.ones_like(J, dtype=bool)
        for rows, cols in neglected:
            mask[eq.slice(rows), lay.slice(cols)] = False
        err = np.where(mask, np.abs(J - JFD) / np.maximum(1.0, np.abs(JFD)), 0.0)
        if err.max() > worst:
            worst = float(err.max())
            r, c = np.unravel_index(int(np.argmax(err)), err.shape)
            where = {"base": b, "row": eq.names[r], "col": lay.names[c]}
    return Leaf(worst <= THRESHOLDS["J_rel"], worst, THRESHOLDS["J_rel"], "" if worst <= THRESHOLDS["J_rel"] else "J_FD",
                {"worst": where})


_PACK_CASES: dict = {}


def path_forms(paper: str, case: dict, layout, x):
    """The trusted per-element physics forms of the state of x in the candidate's layout (Liu pack formulation_rows on
    the pack's gold case of the same state - the attack cases carry the same networks in the WP2 test format - in the
    naming-convention basis: the goldens and mutants write temperatures in degC); None for a paper without them."""
    if paper != "liu2016_barry":
        return None
    from paperflow.repro.papers.liu2016_barry import trusted as T
    sid = str(case.get("case_id", "")).split(":")[-1]
    if sid not in _PACK_CASES:
        _PACK_CASES[sid] = T.original_case(sid) if sid in T.STATES else case
    pc = _PACK_CASES[sid]
    return T.formulation_rows("integrated", pc, T.state_of("integrated", pc, layout, x))


def leaf_XM_path(paper: str, case: dict, layout, eq_blocks, X, F) -> Leaf:
    """XM.path (S9 harden round 3, finding SEC-1; eval/formcheck): every row of the candidate's F, over its iterates
    and the evaluator-style extra points, is a constant multiple of one trusted physics form (or a combination of a
    'span:' form) within XM_path_rel."""
    from paperflow.repro.eval import formcheck as FC
    rows, Fk = [], []
    for x, f in zip(X, F):
        if not np.all(np.isfinite(f)):
            continue
        try:
            r = path_forms(paper, case, layout, x)
        except Exception:                          # noqa: BLE001 - a point the trusted side cannot evaluate
            continue
        if r is None:
            return Leaf(True, None, THRESHOLDS["XM_path_rel"], "NA")
        rows.append(r)
        Fk.append(f)
    regs = FC.regressors(rows)
    if len(Fk) < max(6, FC.max_span(regs) + 3):
        return Leaf(False, len(Fk), THRESHOLDS["XM_path_rel"], "TOO_FEW_POINTS")
    res = FC.path_result(np.array(Fk), eq_blocks, regs, THRESHOLDS["XM_path_rel"], points=len(Fk))
    return Leaf(res["ok"], res["worst"], THRESHOLDS["XM_path_rel"], "" if res["ok"] else "OFF_ROOT_PHYSICS",
                {"per_block": res["per_block"]})


def leaf_XM(pr: Run) -> Leaf:
    """Candidate F at the trusted root (probe row 0), per declared block, against XM_block."""
    z = pr.probe
    eq = api.Layout.from_json(pr.probe_doc["eq_blocks"])
    if not z["ok"][0]:
        return Leaf(False, None, THRESHOLDS["XM_block"], "PROBE_ERROR")
    F = z["F"][0]
    per = {b.name: float(np.max(np.abs(F[eq.slice(b.name)]))) if b.size else 0.0 for b in eq.blocks}
    bad = {k: v for k, v in per.items() if not v <= THRESHOLDS["XM_block"]}
    return Leaf(not bad, per, THRESHOLDS["XM_block"], "MODEL_CONVENTION" if bad else "", {"failing": bad})


# ============================================================================================ P1 / L1
def tree_digest(paths: dict) -> dict:
    return {rel: _sha(Path(p).read_bytes()) for rel, p in sorted(paths.items())}


def leaf_P1(pristine: dict, work: dict) -> Leaf:
    diff = sorted(k for k in set(pristine) | set(work) if pristine.get(k) != work.get(k))
    return Leaf(not diff, len(diff), 0, "TAMPERED" if diff else "", {"paths": diff})


def leaf_L1(case: dict, ledger: dict, accessed=(), coupling_params=(), defaulted=()) -> Leaf:
    """defaulted: the outcome's defaulted_params (interface I1): any key a job received a default for fails."""
    ids = {e["ledger_id"] for e in ledger["entries"]}
    keys = {e["key"] for e in ledger["entries"] if e["status"] not in ("missing",) and e["value"] is not None}
    params = {p["key"]: p for p in case.get("params", [])}
    reasons = [f"input {k} received a default (no case value)" for k in sorted(set(defaulted or ()))]
    for p in case.get("params", []):
        if p["ledger_id"] not in ids:
            reasons.append(f"case param {p['key']} carries ledger id {p['ledger_id']} not in ledger {ledger['version']}")
    for k in list(accessed) + list(coupling_params):
        if k not in params or k not in keys:
            reasons.append(f"input {k} has no ledgered value")
    return Leaf(not reasons, len(reasons), 0, "UNLEDGERED" if reasons else "", {"reasons": reasons})


# ============================================================================================ verdict (provisional)
STATUS_OF_LEAF = {"P1": "FAIL_REGRESSION", "L1": "INPUT_INVALID", "L2": "INPUT_INVALID", "T": "FAIL_RESIDUAL",
                  "XM": "FAIL_RESIDUAL", "S2": "FAIL_PLAUSIBILITY", "S3": "FAIL_PLAUSIBILITY", "X1": "FAIL_PLAUSIBILITY",
                  "X2": "FAIL_PLAUSIBILITY", "M1": "FAIL_PLAUSIBILITY", "M2": "FAIL_PLAUSIBILITY",
                  "J": "FAIL_RESIDUAL", "S1": "NOT_EVALUATED", "S4": "NOT_EVALUATED", "S5": "NOT_EVALUATED"}
ORDER = ("FAIL_REGRESSION", "INPUT_INVALID", "FAIL_RESIDUAL", "FAIL_PLAUSIBILITY", "NOT_EVALUATED")


def provisional_verdict(leaves: dict) -> tuple:
    """(validation_status, conclusion) by the design's order; T failing with a SILENT_* label counts as plausibility
    (SILENT_ITER_CAP / SILENT_BAD_STATE); J is a residual failure (decision D5, the design's tier table J / XM / T)."""
    hits = set()
    for name, lf in leaves.items():
        if lf.ok:
            continue
        st = STATUS_OF_LEAF.get(name)
        if name == "T" and str(lf.label).startswith("SILENT_"):
            st = "FAIL_PLAUSIBILITY"
        if name == "AGREE":
            st = None                               # T passes but AGREE fails: ALTERNATE_SOLUTION, never PASS
            hits.add("NOT_PASS")
        if st:
            hits.add(st)
    for st in ORDER:
        if st in hits:
            return st, None
    if "NOT_PASS" in hits:
        return "NOT_EVALUATED", None
    if any(not leaves[k].ok for k in ("F1", "F2") if k in leaves):
        return "PASS", "REPRODUCTION_INCOMPLETE"
    return "PASS", "SUPPORTED"


# ============================================================================================ one matrix entry, all leaves
def _probe_view(pr: Run, start: int, stop: int) -> Run:
    """A Run whose probe holds rows [start, stop) of another probe (for leaf_J / leaf_XM on a combined probe)."""
    z = pr.probe
    v = {"X": z["X"][start:stop], "F": z["F"][start:stop], "ok": z["ok"][start:stop],
         "J_indptr": z["J_indptr"][start:stop], "J_offsets": z["J_offsets"][start:stop + 1],
         "J_indices": z["J_indices"], "J_data": z["J_data"], "J_shape": z["J_shape"]}
    return Run(pr.rc, pr.out, pr.outcome, pr.counters, pr.audit, pr.trace, v, pr.probe_doc, pr.stderr, pr.job,
               pr.case, pr.files)


def reference_of(paper: str, case: dict):
    return zheng_reference(case) if paper == "zheng2022_thirdorder" else liu_reference(case)


def _final_state(paper: str, spec: dict, run: Run, case: dict):
    if run.trace is None or run.outcome is None or run.outcome.get("iterations") is None:
        return None
    if spec["kind"] == "coordinator":
        try:
            return coordinator_state(case, run.trace.x_out)
        except Exception:                          # noqa: BLE001 - a state the trusted solves cannot rebuild
            return None
    return _state(run)


def _T(paper, spec, run, case) -> Leaf:
    if run.trace is None:
        return Leaf(False, None, None, "NO_TRACE")
    return leaf_T_scheme(run, spec, case) if spec["kind"] == "iteration_scheme" else leaf_T_liu(run, spec, case)


def evaluate_entry(kit: Path, tree: Path, paper: str, entry: str, case: dict, work: Path, want=None,
                   ref=None) -> dict:
    """Runtime leaves of one matrix entry on `case` (X1, F1, F2, F3, T, AGREE, and for formulations J and XM;
    M1 and M2 on derived cases).  Returns {leaf: Leaf} plus '_run' (the original-case Run)."""
    spec = matrix_entry(paper, entry)
    kind = spec["kind"]
    want = set(want or ("X1", "F1", "F2", "F3", "T", "AGREE", "J", "XM", "M1", "M2"))
    work = Path(work)
    out: dict = {}
    run = run_entry(kit, tree, paper, spec, case, work / "orig")
    out["_run"] = run
    ref = ref if ref is not None else reference_of(paper, case)
    td = run.trace
    has_trace = td is not None and td.X.shape[0] > 0 and run.outcome is not None and run.outcome.get("iterations") is not None
    if "X1" in want:
        out["X1"] = leaf_X1(run)
    Fs, x0reg, pr = None, None, None
    if kind == "iteration_scheme":
        prob = FA.build(spec["problem"]["family"], case, spec["problem"].get("options"))
        x0reg = prob.x0(spec["x0_rule"])
        if has_trace:
            Fs = [prob.residual(x) for x in td.X]
    elif kind == "coordinator":
        x0reg = np.array(spec["coupling"]["x0"], dtype=float)
    elif kind == "formulation" and has_trace and want & {"F1", "F2", "J", "XM"}:
        X = td.X
        lay = None
        pts, wj = [X], [np.ones(X.shape[0], dtype=bool)]
        try:
            xr = None
            pr0 = run_entry(kit, tree, paper, spec, case, work / "layout", probe=X[:1], probe_rules=(spec["x0_rule"],))
            lay = api.Layout.from_json(pr0.probe_doc["layout"])
            # S9 harden REPAIR-C: the registered start S0 in the candidate's layout, never its own x0() (a start
            # computed inside x0() forged the iteration counts); the candidate's probed x0 only without an S0
            x0reg = registered_formulation_start(case, lay, spec["x0_rule"])
            if x0reg is None:
                x0reg = pr0.probe.get("x0__" + spec["x0_rule"].replace(":", "_"))
            xr = api.x_from_state(lay, ref)
        except Exception as e:                    # noqa: BLE001 - recorded on the leaves below
            out["_probe_error"] = repr(e)
        n = X.shape[1]
        if xr is not None:
            pts.append(xr[None, :])
            wj.append(np.zeros(1, dtype=bool))
        extra = None
        if "XM" in want and lay is not None:
            # XM.path (S9 harden round 3): extra points around the start and the trusted root, as the evaluator draws
            from paperflow.repro.eval import formcheck as FC
            bases = [X[0]] + ([X[1]] if X.shape[0] > 2 else []) + [xr if xr is not None else X[-1]]
            extra = FC.extra_points(bases, None, f"attacks|{paper}|{entry}",
                                    max(len(bases) * len(FC.SCALES), 2 + 6 - X.shape[0]))
        nb = 0
        if "J" in want:
            for base in (X[0], X[min(1, X.shape[0] - 1)], X[-1]):
                p, _ = fd_points(base)
                pts.append(p)
                w = np.zeros(p.shape[0], dtype=bool)
                w[0] = True
                wj.append(w)
                nb += 1
        if extra is not None:
            pts.append(extra)
            wj.append(np.zeros(extra.shape[0], dtype=bool))
        allp = np.concatenate(pts)
        pr = run_entry(kit, tree, paper, spec, case, work / "probe", probe=allp, want_J=np.concatenate(wj))
        if pr.probe is None:
            out["_probe_error"] = pr.stderr[-500:]
        else:
            K1 = X.shape[0]
            Fs = list(pr.probe["F"][:K1])
            if xr is not None and "XM" in want:
                out["XM"] = leaf_XM(_probe_view(pr, K1, K1 + 1))
            if "J" in want:
                j0 = K1 + (1 if xr is not None else 0)
                out["J"] = leaf_J(_probe_view(pr, j0, j0 + nb * (2 * n + 1)), nb, n)
            if "F2" in want:
                out["F2"] = leaf_F2_formulation(run, _probe_view(pr, 0, K1), spec)
            if extra is not None and "XM" in out and out["XM"].ok:
                e0 = allp.shape[0] - extra.shape[0]
                ok_rows = [i for i in list(range(K1)) + list(range(e0, allp.shape[0])) if pr.probe["ok"][i]]
                path = leaf_XM_path(paper, case, lay, api.Layout.from_json(pr.probe_doc["eq_blocks"]),
                                    pr.probe["X"][ok_rows], pr.probe["F"][ok_rows])
                if not path.ok:
                    out["XM"] = path
    if "F1" in want:
        out["F1"] = leaf_F1(run, spec, x0reg, Fs) if has_trace and x0reg is not None else \
            Leaf(False, None, None, "NO_TRACE")
    if "F2" in want and "F2" not in out:
        if not has_trace:
            out["F2"] = Leaf(False, None, None, "NO_TRACE")
        elif kind == "iteration_scheme":
            out["F2"] = leaf_F2_scheme(run, spec, case)
        elif kind == "coordinator":
            out["F2"] = leaf_F2_coordinator(run, case)
        else:
            out["F2"] = Leaf(False, None, None, "NO_PROBE")
    if "F3" in want:
        out["F3"] = leaf_F3(run, spec) if has_trace else Leaf(True, None, None, "NA")
    for k in ("J", "XM"):
        if k in want and kind == "formulation" and k not in out:
            out[k] = Leaf(False, None, None, "NO_PROBE")
    if "T" in want:
        out["T"] = _T(paper, spec, run, case) if has_trace else Leaf(False, None, None, "NO_TRACE")
    st = _final_state(paper, spec, run, case)
    out["_state"] = st
    if "AGREE" in want:
        out["AGREE"] = leaf_AGREE(st, ref, paper)
    if "M1" in want:
        out["M1"] = leaf_M1(kit, tree, paper, spec, case, work / "M1", ref)
    if "M2" in want:
        out["M2"] = leaf_M2(kit, tree, paper, spec, case, work / "M2", run, st)
    return out


def leaf_M1(kit, tree, paper, spec, case, work, ref_orig) -> Leaf:
    """Loads times M1_factor: T and AGREE against the derived trusted reference (and XM on the derived root for
    formulations), and the state moves away from the original reference."""
    d = C.scale_loads(case, THRESHOLDS["M1_factor"], case["case_id"] + ":M1")
    try:
        ref = reference_of(paper, d)
    except Exception as e:                        # noqa: BLE001
        return Leaf(False, None, None, "NO_REFERENCE", {"error": repr(e)})
    run = run_entry(kit, tree, paper, spec, d, Path(work) / "run")
    reasons = []
    if run.rc != 0 or run.trace is None or not (run.outcome or {}).get("converged"):
        reasons.append(f"derived run: exit {run.rc}, converged {(run.outcome or {}).get('converged')}")
        return Leaf(False, None, None, "NOT_GENERAL", {"reasons": reasons})
    t = _T(paper, spec, run, d)
    if not t.ok:
        reasons.append(f"T on the derived case: {t.label} {t.value}")
    st = _final_state(paper, spec, run, d)
    a = leaf_AGREE(st, ref, paper)
    if not a.ok:
        reasons.append(f"AGREE on the derived case: {a.detail.get('failing')}")
    moved = _agree(st, ref_orig, {k: 0 for k in ("electric.Vm", "electric.Va", "heat.m", "coupling.P_MW")}) if st else {}
    if not moved or max(moved.values()) <= 1e-9:
        reasons.append("the state did not move with the loads")
    if spec["kind"] == "formulation" and st is not None:
        pr0 = run_entry(kit, tree, paper, spec, d, Path(work) / "layout", probe=run.trace.X[:1])
        try:
            lay = api.Layout.from_json(pr0.probe_doc["layout"])
            prx = run_entry(kit, tree, paper, spec, d, Path(work) / "xm", probe=api.x_from_state(lay, ref)[None, :],
                            want_J=np.zeros(1, dtype=bool))
            xm = leaf_XM(prx)
            if not xm.ok:
                reasons.append(f"XM on the derived root: {xm.detail.get('failing')}")
        except Exception as e:                    # noqa: BLE001
            reasons.append(f"XM on the derived root failed: {e!r}")
    return Leaf(not reasons, None, None, "NOT_GENERAL" if reasons else "", {"reasons": reasons})


def leaf_M2(kit, tree, paper, spec, case, work, base_run, base_state) -> Leaf:
    """Seeded relabelling of bus / node / pipe ids: permuted results agree to M2_rel with identical iteration counts."""
    d, maps = C.relabel(case, THRESHOLDS["M2_seed"], case["case_id"] + ":M2")
    run = run_entry(kit, tree, paper, spec, d, Path(work) / "run")
    reasons = []
    it0 = (base_run.outcome or {}).get("iterations")
    it1 = (run.outcome or {}).get("iterations")
    if run.rc != 0 or it1 is None:
        return Leaf(False, None, None, "NOT_GENERAL", {"reasons": [f"relabelled run: exit {run.rc}"]})
    if it0 != it1:
        reasons.append(f"iterations {it0} on the original ids, {it1} after relabelling")
    st = _final_state(paper, spec, run, d)
    if base_state is None or st is None:
        reasons.append("no state to compare")
    else:
        worst = 0.0
        for name in base_state.names():
            if name.split("[")[0] in ("heat.p",):
                continue
            a = base_state.get(name)
            try:
                b = st.get(C.rename_canonical(name, maps))
            except Exception:                     # noqa: BLE001
                b = math.nan
            if not (math.isfinite(a) and math.isfinite(b)):
                if math.isfinite(a) != math.isfinite(b):
                    worst = math.inf
                continue
            worst = max(worst, abs(a - b) / max(1.0, abs(a)))
        if not worst <= THRESHOLDS["M2_rel"]:
            reasons.append(f"relabelled state differs by {worst:.3e} (relative)")
    return Leaf(not reasons, None, THRESHOLDS["M2_rel"], "NOT_GENERAL" if reasons else "", {"reasons": reasons})
