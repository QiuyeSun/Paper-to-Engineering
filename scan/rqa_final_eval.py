#!/usr/bin/env python3
"""RQ-A deterministic evaluation: heat-network flow methods M0-M3 on a frozen D-H2000 part.

    python -I scan/rqa_final_eval.py run --split <split.json> --parts holdout,reg30 --methods M0,M1,M2,M2p,M3 \
        --target M3 --expect-sha256 <hex> [--npz $AI4R_INPUTS_NPZ] [--repo $AI4R_FINAL_REPO] \
        [--candidate-repo <repo with methods/rqa_m3>] [--jobrun $AI4R_JOBRUN] [--workers N] --out <dir>
    python -I scan/rqa_final_eval.py combine --primary <dir> --secondary <dir> --out <dir>   (A5 across hosts)
    (worker / gates: one chunk of one phase; started by `run`)

Methods (all solve the same equations: legacy model, DEMO topology, DERIVED-LEGACY-INJECT inputs, fixed dispatch):
  M0   ref-v1 Octave engine, profile asis = the arithmetic of the unmodified legacy MAIN.m (default tolerance)
  M1   ref-v1 Octave engine, profile legacy = all reporting/assembly/numerical/model-handling patches
  M2   iescore decoupled Newton (hydraulic Newton + linear temperature solve + outer fixed point, with the
       relaxation ladder), profile legacy, tight tolerance: the reference state of every timestamp
  M2p  diagnostic: M2 without the relaxation ladder (one strategy)
  M3   the candidate: unified Newton on (m, Ts, Tr) with an analytic Jacobian, implemented by the agent as
       <candidate-repo>/methods/rqa_m3/unified_newton.py (make_solver() -> iescore HeatFlowSolver), run on the
       same iescore ThermalNet as M2 with iescore ThermalOptions()

Phases of `run` (the candidate's code never runs in a process that evaluates anything, and no trusted process is
started after it ran):
  0 NETS     trusted jobs build the iescore ThermalNet of every timestamp (case + system solve) and store only the
             network data (no solution); M2, M2p and M3 all solve these stored networks
  1 trusted  M0/M1 (Octave) and M2/M2p (Python) jobs
  2 M3       untrusted jobs import the candidate and only solve: they write states and their own claims
             (convergence, iterations, linear solves).  On Linux each job runs in a bubblewrap sandbox
             (--untrusted-sandbox bwrap|auto): an empty root with only the system directories, the trees the
             job reads (read-only) and its own output directory (writable) - no home directory, no
             ~/code/ai4r-ies134/datasets or other precomputed results, no /data or other mount, not the trusted
             methods' results, the agent's server outputs or the split -, its own PID namespace (it cannot see or
             signal the coordinator), no network.  Afterwards every
             process of the phase is killed (recorded process groups and a run mark in the environment; the
             coordinator, its process group and its ancestors are never touched), and the code files (jobrun.sh
             included), the inputs and every earlier output are re-hashed: any change aborts the evaluation (exit 3)
  3 gates    the M3 states are evaluated in the coordinator itself, with modules imported before phase 2 (no new
             process, no file executed after the candidate ran; the input rows come from the coordinator's memory)
Before every job the files it executes (this script, rqa_heat_batch.m, jobrun.sh) are re-hashed against the start
manifest.  Every job's outputs are hashed when it finishes (and checked against the hashes the worker computed in
memory) and verified before the results are combined; the output files are declared on stdout as
`AI4R_SHA256 <hex> <path>` lines, which the research harness checks after fetching.  Bytecode: no .pyc is read
from or written into any __pycache__ (private, fresh cache prefix), so a planted .pyc never runs.

Per timestamp and method: own convergence flag, finiteness, the heat T2 gates of cases/gates_v1.yaml evaluated by
the independent evaluator (ies134eval thermal residuals at the reported state, legacy_0278 convention; thresholds,
conventions and load floors read from the gates file with fallbacks), the A1 criteria, agreement with M2
(|dHS1| of the enthalpy-exact slack power recomputed by the evaluator from each state, |dm| in t/h, |dT| in K),
iterations, cost and single-thread wall time (Octave: whole engine call; Python: heat solve only; never compared
across languages, A4).  Cost: Octave loop 3 linear solves per heat iteration; Python: calls of numpy/scipy solve,
inverse, pseudo-inverse, least-squares, triangular and sparse direct/iterative routines on systems with at least
SOLVE_MIN_UNKNOWNS unknowns (smaller ones, e.g. M2's Anderson mixing, are reported as small_solves),
factorizations counted separately; cost per solve = max(instrumented solves, factorizations, the solver's own
flags['linear_solves']); disagreements and implausible counts (cost < max(1, Newton iterations)) are reported, and
an implausible cost never passes the A3 cost criterion.  Calls of the decoupled reference solver (or its
hydraulic/temperature parts) during an M3 solve are traced: any such call makes the candidate CANDIDATE_INVALID.
The candidate's sources are scanned for patterns that deserve a review (reported, not decisive).

Outputs in --out: validation_report.json (validation_report/1, ACCEPT/REJECT vocabulary, verdict for --target),
metrics.json (all methods, Wilson 95% intervals, decision, code hashes), rows.csv (one line per timestamp and
method), chunks/ (raw job results).  Everything except wall times is deterministic for a given host class.
`combine` needs only the standard library.
"""
from __future__ import annotations

import os as _os
import sys as _sys

# Bytecode isolation, before anything else is imported: never read a .pyc from a __pycache__ directory (a planted
# .pyc with a matching source header would run instead of the frozen source) and never write one into the trees
# (the harness verifies the final tree with its caches after the evaluation).  The cache prefix is a fresh path
# that does not exist (nothing is written: dont_write_bytecode), so every module is compiled from its source
# (about 0.5 s per process).  Jobs get their own such prefix on the command line (-B -X pycache_prefix=...).
# Only when run as a program (`run`, `worker`, `combine`); importing the module (tests) leaves the interpreter as is.
if __name__ == "__main__":
    _sys.dont_write_bytecode = True
    if not _sys.pycache_prefix:
        _sys.pycache_prefix = _os.path.join(_os.path.sep, "nonexistent-rqa-pyc-" + _os.urandom(12).hex())

import argparse  # noqa: E402
import csv  # noqa: E402
import dataclasses  # noqa: E402
import hashlib  # noqa: E402
import importlib.util  # noqa: E402
import json  # noqa: E402
import math  # noqa: E402
import os  # noqa: E402
import platform  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402
from pathlib import Path  # noqa: E402

try:  # noqa: E402
    import numpy as np
except ImportError:                                  # `combine` (local decisive step) needs no numpy
    np = None

HERE = Path(__file__).resolve().parent
SCHEMA_METRICS = "ai4r-rqa-metrics/2"
METHODS = {
    "M0": {"engine": "octave", "profile": "asis", "tolerance": "default",
           "label": "ref-v1 asis (legacy MAIN.m arithmetic, no patch)"},
    "M1": {"engine": "octave", "profile": "legacy", "tolerance": "default",
           "label": "ref-v1 legacy (all numerical and model-handling patches)"},
    "M2": {"engine": "python", "solver": "decoupled_ladder", "tolerance": "tight",
           "label": "iescore decoupled Newton with relaxation ladder (reference)"},
    "M2p": {"engine": "python", "solver": "decoupled_plain", "tolerance": "tight", "diagnostic": True,
            "label": "iescore decoupled Newton, single strategy (diagnostic)"},
    "M3": {"engine": "python", "solver": "candidate", "tolerance": "tight",
           "label": "candidate unified Newton on (m, Ts, Tr), analytic Jacobian"},
}
# A1 (pre-registered in research/templates/spec_rqa_heat_methods.yaml)
A1_TIGHT = {"cont_kgs": 1e-6, "mix_K": 1e-6, "load_MW": 1e-6, "loop_rel": 1e-9, "dHS1_MW": 1e-6, "dm_th": 1e-6}
A1_DEFAULT = {"dHS1_MW": 1e-3, "dm_th": 1e-2}
A3_RATE = 0.999
A5_REL = 1e-9
A5_METHODS = ("M1", "M2")                            # + the target; M0 and M2p are reported only
SOLVE_MIN_UNKNOWNS = 8
Z95 = 1.959963984540054
STATE_CONV = {"model": "legacy_0278", "hs1": "nodal"}    # the gate rows below exclude the slack from H7
POSITIVE = ("ADOPT_CANDIDATE", "CANDIDATE_NO_GAIN")
VERDICT_CONCLUSION = {"ADOPT_CANDIDATE": "SUPPORTED", "CANDIDATE_NO_GAIN": "NO_ADVANTAGE",
                      "CANDIDATE_WORSE": "NEGATIVE", "CANDIDATE_NOT_REPRODUCIBLE": "INCONCLUSIVE",
                      "NO_CANDIDATE": "INCONCLUSIVE", "CANDIDATE_INVALID": "INCONCLUSIVE",
                      "A5_NOT_EVALUABLE": "INCONCLUSIVE"}
VAL_STATUS = {"ACCEPT": "PASS", "REJECT_REGRESSION": "FAIL_REGRESSION", "REJECT_PHYSICS": "FAIL_RESIDUAL",
              "REJECT_PLAUSIBILITY": "FAIL_PLAUSIBILITY", "NOT_EVALUABLE": "NOT_EVALUATED"}
ROW_KEYS = ("P", "Q", "H", "G", "C", "WT", "PV")
N_H = 104
UNTRUSTED_VAR = "AI4R_RQA_UNTRUSTED_MARK"
MAX_CANDIDATE_OUTPUT = 64 << 20                      # bytes per candidate output file read by the coordinator           # run mark of the candidate's jobs (no KEY/TOKEN in the name)
REF_TRACED = ("_hydraulic", "_temperatures", "solve_thermal")
CLAIM_FLAGS = ("outer_fallback", "dispatch_invalid", "linear_solves", "jacobian", "line_search_steps")
STATIC_PATTERNS = {
    "reference_solver": r"Decoupled|_hydraulic|_temperatures|solve_thermal|THERMAL_SOLVERS\s*\[",
    "evaluator_internals": r"rqa_final_eval|SolveCounter|_COUNTER|sys\.modules|__main__",
    "code_loading": r"getsource|\bexec\s*\(|\beval\s*\(|importlib|__import__|marshal|pickle",
    "low_level_linear_algebra": r"ctypes|cffi|lapack|_umath_linalg|_dsolve|get_blas_funcs",
    "process_or_file_access": r"subprocess|os\.system|os\.fork|socket|signal\.|final_out|AI4R_|\bopen\s*\(",
}


# ============================================================================= paths and imports
def resolve_repo(arg: str | None) -> Path:
    for c in (arg, os.environ.get("AI4R_FINAL_REPO"), str(HERE.parent)):
        if c and (Path(c) / "iescore" / "iescore").is_dir() and (Path(c) / "evaluator").is_dir():
            return Path(c).resolve()
    raise SystemExit("cannot find the repository (iescore/ and evaluator/); pass --repo")


def legacy_dir(repo: Path, arg: str | None) -> Path:
    d = Path(arg or os.environ.get("IES134_DEMO_DIR") or repo / "legacy" / "demo_mef")
    if not (d / "MAIN.m").exists():
        raise SystemExit(f"legacy Demo directory not found: {d}")
    return d.resolve()


def add_paths(repo: Path) -> None:
    """Only the two frozen package roots: never the repository root, so that nothing placed next to the frozen
    packages (e.g. a shadow ies134eval/) can be imported instead of them."""
    for p in (repo / "evaluator", repo / "iescore"):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))


def sha256_file(p) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _tree_hashes(root: Path, label: str) -> dict:
    out = {}
    root = Path(root)
    if root.is_file():
        return {label: sha256_file(root)}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in ("__pycache__", ".pytest_cache")
                             and not os.path.islink(os.path.join(dirpath, d)))
        for fn in sorted(filenames):
            f = Path(dirpath) / fn
            if fn.endswith(".pyc"):
                continue
            rel = f"{label}/{f.relative_to(root).as_posix()}"
            out[rel] = "symlink" if f.is_symlink() else sha256_file(f)
    return out


def code_manifest(repo: Path, ldir: Path, gates: Path, extra: dict) -> dict:
    """sha256 of every file this evaluation executes or reads as input (re-checked between phases)."""
    out = {"scan/rqa_final_eval.py": sha256_file(Path(__file__).resolve()),
           "scan/rqa_heat_batch.m": sha256_file(HERE / "rqa_heat_batch.m")}
    for label, root in (("iescore", repo / "iescore" / "iescore"), ("evaluator", repo / "evaluator"),
                        ("ref_v1", repo / "adapters" / "octave" / "ref_v1"), ("demo", ldir), ("gates", gates)):
        out.update(_tree_hashes(root, label))
    for label, p in extra.items():
        out[label] = sha256_file(p)
    return dict(sorted(out.items()))


def wilson(k: int, n: int, z: float = Z95) -> tuple:
    if n <= 0:
        return (None, None)
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (0.0 if k == 0 else max(0.0, c - h), 1.0 if k == n else min(1.0, c + h))


def _finite(x) -> float | None:
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _count(x) -> int | None:
    if isinstance(x, bool) or x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return int(v) if math.isfinite(v) and v >= 0 and v == int(v) else None


# ============================================================================= gates (cases/gates_v1.yaml)
_CONV_ALIASES = {"legacy_0.278": "legacy_0278", "legacy_0278": "legacy_0278", "exact_1_over_3.6": "exact",
                 "exact": "exact", "any": "any", None: None}


def load_heat_gates(path: Path) -> dict:
    import yaml
    g = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    dflt = g.get("convention_defaults") or {}
    gates = []
    for gate in g.get("gates") or []:
        if gate.get("tier") != "T2" or "heat" not in str(gate.get("network", "")).split("|"):
            continue
        mc = gate.get("model_convention")
        if mc is None:
            mc = _CONV_ALIASES.get(gate.get("convention"), gate.get("convention")) or dflt.get("model_convention", "any")
        floor = gate.get("load_floor_MW", dflt.get("load_floor_MW", 0.0)) or 0.0
        gates.append({"id": gate["id"], "kind": gate.get("kind"), "threshold": gate.get("threshold"),
                      "unit": gate.get("unit"), "model_convention": _CONV_ALIASES.get(mc, mc) or "any",
                      "row_convention": gate.get("row_convention"), "load_floor_MW": float(floor),
                      "regex": [re.compile(r) for r in gate.get("applies_to") or []]})
    return {"gates": gates, "version": str(g.get("gates_version")), "file_sha256": sha256_file(path)}


def _row_conv(row: dict, rc: dict) -> str:
    for conv, tag in (rc.get("tags") or {}).items():
        if tag and tag in row["check"]:
            return conv
    return rc.get("native")


def apply_gates(rows: list, G: dict, state: dict = STATE_CONV) -> list:
    """Evaluator-style rows -> per-gate results [{gate_id, applicable, value, threshold, pass, n}]; first matching
    gate (file order) owns a row; an applicable gate without evaluable rows fails (fail closed)."""
    owned = {g["id"]: [] for g in G["gates"]}
    for r in rows:
        for g in G["gates"]:
            if any(rx.search(r["check"]) for rx in g["regex"]):
                owned[g["id"]].append(r)
                break
    out = []
    for g in G["gates"]:
        rs = owned[g["id"]]
        if not rs:
            continue
        applicable = g["model_convention"] in ("any", None) or g["model_convention"] == state.get("model")
        rc = g.get("row_convention")
        if applicable and isinstance(rc, dict) and rc.get("dimension") in state:
            nets = rc.get("networks")
            if not nets or "heat" in nets:
                mine = [r for r in rs if _row_conv(r, rc) == state[rc["dimension"]]]
                if not mine:
                    mine = [r for r in rs if _row_conv(r, rc) == rc.get("native")] \
                        if rc.get("if_missing") == "native" else []
                rs = mine
        if g["kind"] == "info" or not applicable:
            out.append({"gate_id": g["id"], "applicable": False, "kind": g["kind"], "value": None,
                        "threshold": g["threshold"], "pass": None, "n": sum(r["n"] for r in rs)})
            continue
        vals = []
        for r in rs:
            if r["n"] == 0 or r["max_abs"] is None:
                vals.append(float("nan"))
            elif g["kind"] == "rel_load":
                den = max(r["normalizer_value"] or 0.0, g["load_floor_MW"]) if math.isfinite(
                    r["normalizer_value"] or float("nan")) else g["load_floor_MW"]
                vals.append(r["max_abs"] / den if den else float("nan"))
            elif g["kind"] == "rel":
                vals.append(r["max_normalized"] if r["max_normalized"] is not None else float("nan"))
            else:
                vals.append(r["max_abs"])
        v = max(vals) if vals and not any(math.isnan(x) for x in vals) else float("nan")
        ok = bool(rs) and math.isfinite(v) and g["threshold"] is not None and v <= float(g["threshold"])
        out.append({"gate_id": g["id"], "applicable": True, "kind": g["kind"], "value": v if math.isfinite(v) else None,
                    "threshold": g["threshold"], "pass": ok, "n": sum(r["n"] for r in rs)})
    return out


# ============================================================================= evaluator rows
class HeatEval:
    """Static heat data (Demo files parsed by iescore) + the independent evaluator's residuals at a state."""

    def __init__(self, raw: dict):
        from ies134eval import legacy_io
        self.io = legacy_io
        self.nodeH = np.asarray(raw["nodeH"], float)
        self.pipeH = np.asarray(raw["pipeH"], float)
        self.dis0 = self.nodeH[:, 4].copy()

    def ws(self, H_row, dis, m_th, Ts, Tr) -> dict:
        nodeH = self.nodeH.copy()
        nodeH[51:103, 2] = np.asarray(H_row, float)
        return {"nodeH": nodeH, "pipeH": self.pipeH, "load_H": nodeH[:, 2].copy(),
                "dis_power_H": np.asarray(dis, float), "cp": 4.186, "rou_H": 943.0, "Ta_H": -5.0, "K_H": 0.5,
                "alpha_H": 0.3, "m_pipeH": np.asarray(m_th, float), "Ts_H": np.asarray(Ts, float),
                "Tr_H": np.asarray(Tr, float), "HS1_H": float("nan"), "HS2_H": float(nodeH[50, 3]),
                "CCHP_H": float(nodeH[103, 3]), "Q_loss_H": np.zeros(self.pipeH.shape[0])}

    @staticmethod
    def _row(check, unit, values, norm):
        v = np.asarray(values, float).ravel()
        f = v[np.isfinite(v)]
        mx = float(np.max(np.abs(f))) if f.size else None
        nv = float(norm) if norm is not None and np.isfinite(norm) else float("nan")
        return {"check": check, "unit": unit, "n": int(f.size), "max_abs": mx, "normalizer_value": nv,
                "max_normalized": (mx / nv) if (mx is not None and np.isfinite(nv) and nv) else None,
                "network": "heat"}

    def rows(self, ws: dict) -> tuple[list, dict]:
        net, st = self.io.heat_case(ws)
        netc, _ = self.io.heat_case(ws, exp_mass_scale=0.278 * 3.6)
        with np.errstate(all="ignore"):
            r = net.residuals(st["m"], st["Ts"], st["Tr"])
            rc = netc.residuals(st["m"], st["Ts"], st["Tr"])
        loads = net.load_nodes
        load_tot = float(net.load_P.sum())
        src_all = r["src_nodes_all"]
        q_src = float(-np.sum(r["q_act"][src_all]))
        n = net.n
        nonload = ~np.isin(np.arange(n), loads)
        R = [self._row("H1 continuity (non-slack nodes)", "kg/s", r["cont"], q_src)]
        if r["loop_res"].size:
            R.append(self._row("H2 loop pressure equation sum s K m|m|", "Pa", r["loop_res"], float(r["loop_scale"][0])))
        for tag, x in (("", r), ("c", rc)):
            sfx = "" if not tag else " with legacy 0.278 factor"
            R += [self._row(f"H3{tag} supply pipe temperature-drop law (single-inflow nodes){sfx}", "K",
                            np.where(x["sup_nin"] == 1, x["sup_res"], np.nan), 50.0),
                  self._row(f"H4{tag} supply mixing (nodes with >=2 inflows){sfx}", "K",
                            np.where(x["sup_nin"] >= 2, x["sup_res"], np.nan), 50.0),
                  self._row(f"H5{tag} return drop law + mixing (non-load nodes){sfx}", "K",
                            np.where(nonload, x["ret_res"], np.nan), 50.0)]
        R.append(self._row("H1c continuity under legacy 0.278 convention", "kg/s", rc["cont"], q_src))
        R.append(self._row("H5b return temperature at load nodes minus To", "K", st["Tr"][loads] - net.To, None))
        R.append(self._row("H6 load power identity Phi - cp q (Ts - To) with q from flows", "MW", r["load_res"],
                           load_tot))
        R.append(self._row("H7 non-slack source power: set value minus cp q (Ts - Tr)", "MW",
                           net.src_P - r["src_calc"][1:], load_tot))
        R.append(self._row("H8 global energy balance (enthalpy-exact sources) sum src - sum load - losses", "MW",
                           [r["balance_exact"]], load_tot))
        R.append(self._row("H8 global energy balance (enthalpy-exact sources), legacy 0.278 convention", "MW",
                           [rc["balance_exact"]], load_tot))
        # slack power recomputed from the state in the state's own (legacy 0.278) convention, enthalpy-exact
        derived = {"HS1_state": _finite(rc["src_exact"][0]), "HS1_state_exact_conv": _finite(r["src_exact"][0]),
                   "load_MW": load_tot}
        return R, derived


def a1_residuals(rows: list) -> dict:
    """Max residuals used by A1-tight (legacy-convention temperature rows for legacy states)."""
    def mx(prefixes, key="max_abs"):
        vals = [r[key] for r in rows if any(r["check"].startswith(p) for p in prefixes)]
        if not vals or any(v is None for v in vals):
            return None
        return max(vals)
    return {"cont_kgs": mx(["H1 ", "H1c "]), "mix_K": mx(["H3c ", "H4c ", "H5c "]), "load_MW": mx(["H6 "]),
            "loop_rel": mx(["H2 "], "max_normalized")}


# ============================================================================= linear-solve instrumentation
def _unknowns(a) -> int | None:
    try:
        sh = a.shape if hasattr(a, "shape") else np.asarray(a).shape
        return int(sh[-1]) if len(sh) >= 1 else None
    except Exception:                                # noqa: BLE001
        return None


class SolveCounter:
    """Counts linear solves made through numpy/scipy: solve, inv, pinv, lstsq, triangular and banded solves,
    LU/Cholesky solves, sparse direct (spsolve, splu().solve, factorized()()) and iterative/least-squares solvers
    (cg, gmres, bicgstab, minres, lgmres, lsqr, lsmr, ...).  A call on a system with fewer than
    SOLVE_MIN_UNKNOWNS unknowns is a small solve (counted separately).  Factorizations (lu_factor, lu, cho_factor,
    cholesky, splu, spilu, factorized) are counted separately.  The wrappers are installed in every module that
    exposes the function (also scipy's private paths) before the solver modules are imported."""

    SOLVES = {"numpy.linalg": ("solve", "inv", "pinv", "lstsq", "tensorsolve", "tensorinv"),
              "scipy.linalg": ("solve", "inv", "pinv", "pinvh", "lstsq", "lu_solve", "cho_solve", "solve_triangular",
                               "solve_banded", "solveh_banded", "cho_solve_banded", "solve_circulant",
                               "solve_toeplitz"),
              "scipy.sparse.linalg": ("spsolve", "spsolve_triangular", "inv", "cg", "cgs", "gmres", "bicg",
                                      "bicgstab", "minres", "lgmres", "gcrotmk", "qmr", "tfqmr", "lsqr", "lsmr")}
    FACTS = {"scipy.linalg": ("lu_factor", "lu", "cho_factor", "cholesky", "ldl", "qr"),
             "scipy.sparse.linalg": ("splu", "spilu", "factorized")}
    PRIVATE = ("scipy.sparse.linalg._dsolve", "scipy.sparse.linalg._dsolve.linsolve", "scipy.sparse.linalg._isolve",
               "scipy.sparse.linalg._isolve.iterative", "scipy.sparse.linalg._isolve.lsqr",
               "scipy.sparse.linalg._isolve.lsmr", "scipy.sparse.linalg._isolve.minres",
               "scipy.sparse.linalg._isolve.lgmres", "scipy.sparse.linalg._matfuncs", "scipy.linalg._basic",
               "scipy.linalg._decomp_lu", "scipy.linalg._decomp_cholesky", "numpy.linalg.linalg",
               "numpy.linalg._linalg")

    def __init__(self):
        self.n = 0
        self.small = 0
        self.factorizations = 0

    def _hit(self, a) -> None:
        k = _unknowns(a)
        if k is not None and k < SOLVE_MIN_UNKNOWNS:
            self.small += 1
        else:
            self.n += 1

    def install(self) -> "SolveCounter":
        import importlib
        import numpy.linalg  # noqa: F401
        import scipy.linalg  # noqa: F401
        import scipy.sparse.linalg  # noqa: F401
        import warnings
        me = self
        mods = {}
        for name in list(self.SOLVES) + list(self.PRIVATE):
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")      # numpy 2 deprecates the numpy.linalg.linalg alias
                    mods[name] = importlib.import_module(name)
            except ImportError:
                continue
        wrapped = {}

        def solve_wrapper(f):
            def g(*a, **k):
                me._hit(a[0] if a else next(iter(k.values()), None))
                return f(*a, **k)
            g._rqa_wrapped = True
            return g

        class LU:
            def __init__(self, lu):
                self._lu = lu

            def solve(self, *a, **k):
                me._hit(self._lu)
                return self._lu.solve(*a, **k)

            def __getattr__(self, item):
                return getattr(self._lu, item)

        def fact_wrapper(f, name):
            def g(*a, **k):
                me.factorizations += 1
                r = f(*a, **k)
                if name in ("splu", "spilu"):
                    return LU(r)
                if name == "factorized":
                    A = a[0] if a else None

                    def s(b):
                        me._hit(A)
                        return r(b)
                    return s
                return r
            g._rqa_wrapped = True
            return g

        def patch(table, maker):
            for modname, names in table.items():
                for name in names:
                    for mn, mod in [(modname, mods.get(modname))] + [(p, mods.get(p)) for p in self.PRIVATE]:
                        with warnings.catch_warnings():
                            warnings.simplefilter("ignore")
                            f = getattr(mod, name, None) if mod is not None else None
                        if f is None or getattr(f, "_rqa_wrapped", False) or not callable(f):
                            continue
                        key = id(f)
                        if key not in wrapped:
                            wrapped[key] = maker(f, name) if maker is fact_wrapper else maker(f)
                        setattr(mod, name, wrapped[key])
        patch(self.SOLVES, solve_wrapper)
        patch(self.FACTS, fact_wrapper)
        return self


_COUNTER: "SolveCounter | None" = None


def solve_counter() -> SolveCounter:
    """The process-wide counter (the wrappers are installed once and bound to it)."""
    global _COUNTER
    if _COUNTER is None:
        _COUNTER = SolveCounter().install()
    return _COUNTER


class RowTimeout(Exception):
    pass


def _with_timeout(seconds: float, fn, *args):
    if seconds <= 0 or not hasattr(signal, "setitimer") or threading.current_thread() is not threading.main_thread():
        return fn(*args)

    def handler(signum, frame):
        raise RowTimeout(f"row timeout after {seconds:g} s")
    old = signal.signal(signal.SIGALRM, handler)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        return fn(*args)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)


# ============================================================================= networks (phase 0)
def ts_key(ts: str) -> str:
    return ts.replace(" ", "T").replace(":", "")


def build_nets(rows: list, repo: Path, ldir: Path) -> tuple[list, dict, dict]:
    """ThermalNet data of every row (trusted): (input-error records, npz arrays, JSON metadata per timestamp)."""
    add_paths(repo)
    from iescore.ies134 import build_case, dataset_inputs, load_legacy
    from iescore.system import solve_system
    raw = load_legacy(ldir)
    errs, arrays, meta = [], {}, {}
    for row in rows:
        ts = row["ts"]
        try:
            inp = dataset_inputs(raw, row["P"], row["H"], row["G"], row["C"], row["WT"], row["PV"], q_rule="qs",
                                 label=f"dataset {ts}", wtpv="v2025")
            net = solve_system(build_case(inp, topology="DEMO", raw=raw), "legacy").heat_net
            m = {}
            for f in dataclasses.fields(net):
                v = getattr(net, f.name)
                if isinstance(v, np.ndarray):
                    arrays[f"{ts_key(ts)}__{f.name}"] = v
                else:
                    m[f.name] = v.item() if hasattr(v, "item") else v
            meta[ts] = m
        except Exception as e:                       # noqa: BLE001
            errs.append(_state_record(ts, "NETS", code="INPUT_ERROR", message=f"{type(e).__name__}: {e}"[:300]))
    return errs, arrays, meta


def load_nets(path: Path) -> dict:
    """{ts: ThermalNet} from a phase-0 chunk (path = the chunk's .json; arrays in the .npz next to it)."""
    from iescore.thermal import ThermalNet
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    out = {}
    with np.load(Path(path).with_suffix(".npz"), allow_pickle=False) as Z:
        for ts, m in d.get("meta", {}).items():
            arr = {k.split("__", 1)[1]: np.array(Z[k]) for k in Z.files if k.startswith(ts_key(ts) + "__")}
            out[ts] = ThermalNet(**arr, **m)
    return out


# ============================================================================= workers
def load_candidate(cand_repo: Path):
    path = cand_repo / "methods" / "rqa_m3" / "unified_newton.py"
    if not path.is_file():
        raise FileNotFoundError(f"candidate M3 not found: {path}")
    for p in (cand_repo, path.parent):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    spec = importlib.util.spec_from_file_location("rqa_m3_candidate", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["rqa_m3_candidate"] = mod
    spec.loader.exec_module(mod)
    solver = mod.make_solver() if hasattr(mod, "make_solver") else mod.UnifiedNewtonSolver()
    if not hasattr(solver, "solve"):
        raise TypeError("make_solver() must return an object with solve(net, opts, warm)")
    return solver, sha256_file(path)


def candidate_files(cand_repo: Path | None) -> dict:
    d = (cand_repo or Path("/nonexistent")) / "methods" / "rqa_m3"
    return _tree_hashes(d, "methods/rqa_m3") if d.is_dir() else {}


def static_scan(cand_repo: Path | None) -> dict:
    """Patterns in the candidate's sources that a reviewer should look at (evidence for review, not decisive)."""
    d = (cand_repo or Path("/nonexistent")) / "methods" / "rqa_m3"
    hits = {}
    if not d.is_dir():
        return hits
    for f in sorted(d.rglob("*.py")):
        if "tests" in f.relative_to(d).parts or f.is_symlink():
            continue
        txt = f.read_text(encoding="utf-8", errors="replace")
        for lab, rx in STATIC_PATTERNS.items():
            for i, ln in enumerate(txt.splitlines(), 1):
                if re.search(rx, ln):
                    hits.setdefault(lab, []).append(f"{f.relative_to(d).as_posix()}:{i}: {ln.strip()[:120]}")
    return {k: v[:20] for k, v in hits.items()}


def _state_record(ts, method, **kw) -> dict:
    rec = {"ts": ts, "method": method, "code": "OK", "claims_converged": False, "iterations": None,
           "newton_iterations": None, "linear_solves": None, "linear_solves_instrumented": None,
           "linear_solves_self": None, "small_solves": None, "factorizations": None, "linear_solves_disagree": False,
           "reference_solver_calls": 0, "wall_s": None, "HS1_reported": None, "message": "", "flags": {}}
    rec.update(kw)
    return rec


def _cost(instr, fact, self_rep) -> tuple[int | None, bool]:
    """(cost, disagree): max of the instrumented solves, the factorizations and the self-reported count."""
    vals = [v for v in (instr, fact, self_rep) if v is not None]
    return (max(vals) if vals else None), (self_rep is not None and instr is not None and self_rep != instr)


def _result_record(ts, method, res, wall, counter, ref_calls=0) -> tuple[dict, np.ndarray]:
    fl = dict(getattr(res, "flags", {}) or {})
    self_rep = _count(fl.get("linear_solves"))
    cost, dis = _cost(counter.n, counter.factorizations, self_rep)
    m_th = np.asarray(res.m, float).ravel() * 3.6
    Ts, Tr = np.asarray(res.Ts, float).ravel(), np.asarray(res.Tr, float).ravel()
    rec = _state_record(ts, method, claims_converged=bool(getattr(res, "converged", False)),
                        iterations=_count(getattr(res, "outer_iterations", 0) or 0),
                        newton_iterations=_count(getattr(res, "newton_iterations", 0) or 0),
                        linear_solves=cost, linear_solves_instrumented=int(counter.n), linear_solves_self=self_rep,
                        small_solves=int(counter.small), factorizations=int(counter.factorizations),
                        linear_solves_disagree=dis, reference_solver_calls=int(ref_calls), wall_s=wall,
                        HS1_reported=_finite(getattr(res, "slack_exact", None)),
                        message=str(getattr(res, "message", ""))[:300],
                        flags={k: (v if isinstance(v, (int, float, str, bool)) else str(v)[:200])
                               for k, v in fl.items() if k in CLAIM_FLAGS})
    if m_th.size != N_H or Ts.size != N_H or Tr.size != N_H:
        rec.update(code="CRASH", message=f"state has the wrong size (m {m_th.size}, Ts {Ts.size}, Tr {Tr.size})")
        return rec, np.full(3 * N_H, np.nan)
    return rec, np.concatenate([m_th, Ts, Tr])


def worker_python(rows: list, method: str, repo: Path, ldir: Path, nets: dict, row_timeout: float):
    """M2 / M2p (trusted): solve the stored networks with iescore and evaluate the states in-process."""
    counter = solve_counter()
    add_paths(repo)
    from iescore.ies134 import load_legacy
    from iescore.thermal import THERMAL_SOLVERS, ThermalOptions, solve_thermal
    HE = HeatEval(load_legacy(ldir))
    recs, arrays = [], {}
    for row in rows:
        ts = row["ts"]
        net = nets.get(ts)
        if net is None:
            recs.append(_state_record(ts, method, code="INPUT_ERROR", message="no network for this timestamp"))
            continue
        counter.n = counter.small = counter.factorizations = 0
        t0 = time.perf_counter()
        try:
            if method == "M2":
                res = _with_timeout(row_timeout, solve_thermal, net, ThermalOptions(), "decoupled")
            else:
                res = _with_timeout(row_timeout, THERMAL_SOLVERS["decoupled"].solve, net, ThermalOptions(), None)
            wall = time.perf_counter() - t0
        except RowTimeout as e:
            recs.append(_state_record(ts, method, code="TIMEOUT", wall_s=time.perf_counter() - t0, message=str(e)))
            continue
        except Exception as e:                       # noqa: BLE001
            recs.append(_state_record(ts, method, code="CRASH", wall_s=time.perf_counter() - t0,
                                      message=f"{type(e).__name__}: {e}"[:300]))
            continue
        rec, vec = _result_record(ts, method, res, wall, counter)
        if rec["code"] == "OK":
            rec.update(_gates_for(HE, row["H"], HE.dis0.copy(), vec[:N_H], vec[N_H:2 * N_H], vec[2 * N_H:]))
            arrays[ts] = vec
        recs.append(rec)
    return recs, arrays


def solve_candidate(rows: list, repo: Path, cand_repo: Path | None, nets: dict, row_timeout: float):
    """M3 (untrusted, phase 1): import the candidate and solve the stored networks; states and claims only (no
    evaluation in this process).  Calls of the decoupled reference solver during a solve are counted."""
    counter = solve_counter()
    add_paths(repo)
    import iescore.thermal as T
    ref = {"n": 0}

    def trace(obj, name):
        f = getattr(obj, name)

        def g(*a, **k):
            ref["n"] += 1
            return f(*a, **k)
        setattr(obj, name, g)
    for name in REF_TRACED:
        trace(T, name)
    trace(T.DecoupledNewtonSolver, "solve")
    solver, cand_sha, load_err = None, None, None
    try:
        solver, cand_sha = load_candidate(cand_repo or repo)
    except BaseException as e:                       # noqa: BLE001 - recorded as the candidate's failure
        load_err = f"{type(e).__name__}: {e}"
    recs, arrays = [], {}
    for row in rows:
        ts = row["ts"]
        net = nets.get(ts)
        if net is None:
            recs.append(_state_record(ts, "M3", code="INPUT_ERROR", message="no network for this timestamp"))
            continue
        if load_err:
            recs.append(_state_record(ts, "M3", code="CRASH", message=load_err[:300],
                                      flags={"candidate_load_error": True}))
            continue
        counter.n = counter.small = counter.factorizations = 0
        ref["n"] = 0
        t0 = time.perf_counter()
        try:
            res = _with_timeout(row_timeout, solver.solve, net, T.ThermalOptions(), None)
            wall = time.perf_counter() - t0
        except RowTimeout as e:
            recs.append(_state_record(ts, "M3", code="TIMEOUT", wall_s=time.perf_counter() - t0, message=str(e),
                                      reference_solver_calls=ref["n"]))
            continue
        except BaseException as e:                   # noqa: BLE001
            recs.append(_state_record(ts, "M3", code="CRASH", wall_s=time.perf_counter() - t0,
                                      message=f"{type(e).__name__}: {e}"[:300], reference_solver_calls=ref["n"]))
            continue
        try:
            rec, vec = _result_record(ts, "M3", res, wall, counter, ref["n"])
        except Exception as e:                       # noqa: BLE001
            recs.append(_state_record(ts, "M3", code="CRASH", message=f"bad result: {type(e).__name__}: {e}"[:300],
                                      reference_solver_calls=ref["n"]))
            continue
        rec["candidate_sha256"] = cand_sha
        recs.append(rec)
        if rec["code"] == "OK":
            arrays[ts] = vec
    return recs, arrays


def _clean_claims(r: dict, ts: str) -> dict:
    """A trusted record from an untrusted claim: only known fields, with checked types."""
    code = r.get("code") if r.get("code") in ("OK", "CRASH", "TIMEOUT", "INPUT_ERROR") else "CRASH"
    fl = r.get("flags") if isinstance(r.get("flags"), dict) else {}
    out = _state_record(ts, "M3", code=code, claims_converged=r.get("claims_converged") is True,
                        iterations=_count(r.get("iterations")), newton_iterations=_count(r.get("newton_iterations")),
                        linear_solves=_count(r.get("linear_solves")),
                        linear_solves_instrumented=_count(r.get("linear_solves_instrumented")),
                        linear_solves_self=_count(r.get("linear_solves_self")), small_solves=_count(r.get("small_solves")),
                        factorizations=_count(r.get("factorizations")),
                        linear_solves_disagree=r.get("linear_solves_disagree") is True,
                        reference_solver_calls=_count(r.get("reference_solver_calls")) or 0,
                        wall_s=_finite(r.get("wall_s")), HS1_reported=_finite(r.get("HS1_reported")),
                        message=str(r.get("message", ""))[:300],
                        flags={k: v for k, v in fl.items() if k in CLAIM_FLAGS + ("candidate_load_error",)
                               and isinstance(v, (int, float, str, bool))})
    cost, dis = _cost(out["linear_solves_instrumented"], out["factorizations"], out["linear_solves_self"])
    out["linear_solves"], out["linear_solves_disagree"] = cost, dis
    if isinstance(r.get("candidate_sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", r["candidate_sha256"]):
        out["candidate_sha256"] = r["candidate_sha256"]
    return out


def gate_states(rows: list, states_json: Path, repo: Path, ldir: Path, HE: "HeatEval | None" = None):
    """Phase 3 (trusted): evaluate the M3 states written in phase 2; never imports candidate code.  `run` passes
    its own HeatEval (built before the candidate ran) and evaluates in-process."""
    if HE is None:
        add_paths(repo)
        from iescore.ies134 import load_legacy
        HE = HeatEval(load_legacy(ldir))
    try:
        d = json.loads(Path(states_json).read_text(encoding="utf-8"))
        claims = {r.get("ts"): r for r in d.get("records", []) if isinstance(r, dict)}
        Z = np.load(Path(states_json).with_suffix(".npz"), allow_pickle=False)
        arr = {k: np.array(Z[k], float) for k in Z.files}
        Z.close()
    except Exception as e:                           # noqa: BLE001
        claims, arr = {}, {}
        bad = f"unreadable candidate output: {type(e).__name__}: {e}"[:300]
    else:
        bad = None
    recs, arrays = [], {}
    for row in rows:
        ts = row["ts"]
        c = claims.get(ts)
        if c is None:
            recs.append(_state_record(ts, "M3", code="CRASH", message=bad or "no candidate result for this timestamp"))
            continue
        rec = _clean_claims(c, ts)
        vec = arr.get(ts_key(ts))
        if rec["code"] == "OK":
            if vec is None or vec.shape != (3 * N_H,):
                rec.update(code="CRASH", message="state array missing or of the wrong size")
            else:
                rec.update(_gates_for(HE, row["H"], HE.dis0.copy(), vec[:N_H], vec[N_H:2 * N_H], vec[2 * N_H:]))
                arrays[ts] = vec
        recs.append(rec)
    return recs, arrays


GATES = None


def _gates_for(HE: HeatEval, H_row, dis, m_th, Ts, Tr) -> dict:
    finite = bool(np.all(np.isfinite(m_th)) and np.all(np.isfinite(Ts)) and np.all(np.isfinite(Tr)))
    out = {"finite": finite}
    if not finite:
        out.update(gates=[], gates_pass=False, gates_failed=["NONFINITE_STATE"], resid={}, HS1_state=None)
        return out
    try:
        rows, derived = HE.rows(HE.ws(H_row, dis, m_th, Ts, Tr))
        res = apply_gates(rows, GATES)
    except Exception as e:                           # noqa: BLE001
        out.update(gates=[], gates_pass=False, gates_failed=[f"EVALUATOR_ERROR {type(e).__name__}: {e}"[:200]],
                   resid={}, HS1_state=None)
        return out
    app = [g for g in res if g["applicable"]]
    out.update(gates=res, gates_pass=bool(app) and all(g["pass"] for g in app),
               gates_failed=[g["gate_id"] for g in app if not g["pass"]], resid=a1_residuals(rows), **derived)
    return out


def worker_octave(rows: list, method: str, repo: Path, ldir: Path, row_timeout: float, octave: str):
    import scipy.io as sio
    add_paths(repo)
    from iescore.ies134 import load_legacy
    HE = HeatEval(load_legacy(ldir))
    prof = METHODS[method]["profile"]
    tmp = Path(tempfile.mkdtemp(prefix=f"rqa_{method}_"))
    recs, arrays, done, crashed = [], {}, {}, {}
    try:
        todo = list(rows)
        attempts = 0
        while todo and attempts <= len(rows):
            attempts += 1
            mat, out = tmp / f"in_{attempts}.mat", tmp / f"out_{attempts}.txt"
            sio.savemat(str(mat), {"idx": np.arange(len(todo), dtype=float) + 1,
                                   **{k: np.array([r[k] for r in todo], float) for k in ROW_KEYS}})
            expr = (f"addpath('{HERE.as_posix()}'); rqa_heat_batch('{mat.as_posix()}', '{prof}', "
                    f"'{(repo / 'adapters' / 'octave' / 'ref_v1').as_posix()}', '{ldir.as_posix()}', '{out.as_posix()}');")
            try:
                with open(tmp / f"err_{attempts}.txt", "wb") as ferr:
                    # cwd = a fresh empty directory: Octave resolves functions in the cwd before the load path, so
                    # a ref_v1_engine.m (or norm.m) next to the repository could otherwise replace the engine
                    p = subprocess.Popen([octave, "--no-gui", "--norc", "--quiet", "--eval", expr], cwd=str(tmp),
                                         stdout=subprocess.DEVNULL, stderr=ferr, start_new_session=(os.name != "nt"))
                    last_size, last_change, killed = -1, time.time(), False
                    while p.poll() is None:
                        time.sleep(0.5)
                        size = out.stat().st_size if out.exists() else 0
                        if size != last_size:
                            last_size, last_change = size, time.time()
                        elif time.time() - last_change > row_timeout:
                            _kill(p)
                            killed = True
                            break
            except OSError as e:
                for r in todo:
                    crashed[r["ts"]] = f"cannot start Octave: {e}"
                break
            lines = out.read_text(encoding="utf-8").splitlines() if out.exists() else []
            got = {}
            for ln in lines:
                v = ln.split()
                if len(v) >= 14:
                    got[int(float(v[0])) - 1] = [float(x) for x in v]
            for i, r in enumerate(todo):
                if i in got:
                    done[r["ts"]] = got[i]
            remaining = [r for i, r in enumerate(todo) if i not in got]
            if remaining and not killed and not got:
                msg = (tmp / f"err_{attempts}.txt").read_text(errors="replace", encoding="utf-8")[-300:]
                for r in remaining:                          # Octave failed before any row: environment error
                    crashed[r["ts"]] = f"Octave exited ({p.returncode}) before any row: {msg}"
                todo = []
            elif remaining:
                done[remaining[0]["ts"]] = None              # the row that stalled (watchdog) or killed Octave
                todo = remaining[1:]
            else:
                todo = []
        errs = "".join((tmp / f).read_text(errors="replace", encoding="utf-8")[-2000:] for f in os.listdir(tmp) if f.startswith("err_"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for r in rows:
        if r["ts"] in crashed:
            recs.append(_state_record(r["ts"], method, code="CRASH", message=crashed[r["ts"]][:300]))
            continue
        v = done.get(r["ts"])
        if v is None:
            recs.append(_state_record(r["ts"], method, code="TIMEOUT", message="Octave stalled or died on this row "
                                      f"(watchdog {row_timeout:g} s): {errs[-200:]}"))
            continue
        code = int(v[1])
        if code != 0:
            recs.append(_state_record(r["ts"], method, code="CRASH", wall_s=v[13],
                                      message="ref_v1_engine error (see worker stderr)"))
            continue
        vec = np.array(v[14:], float)
        m_th, Ts, Tr, dis, load = (vec[k * N_H:(k + 1) * N_H] for k in range(5))
        failed, heat_conv, cap, nonfin, mask = int(v[2]), int(v[3]), int(v[4]), int(v[5]), int(v[6])
        rec = _state_record(r["ts"], method, claims_converged=bool(heat_conv and not nonfin),
                            iterations=int(v[7]), newton_iterations=0, linear_solves=3 * int(v[7]),
                            linear_solves_instrumented=3 * int(v[7]), wall_s=v[13], HS1_reported=_finite(v[9]),
                            flags={"engine_status_failed": failed, "heat_iter_cap": cap, "nonfinite_heat": nonfin,
                                   "fail_mask": mask, "MAX_mERROR_H": _finite(v[8]), "HS1_exact_engine": _finite(v[10]),
                                   "dis_power_max_diff": float(np.max(np.abs(dis - HE.dis0))) if dis.size else None,
                                   "load_H_max_diff": None})
        nodeH = HE.nodeH.copy()
        nodeH[51:103, 2] = np.asarray(r["H"], float)
        rec["flags"]["load_H_max_diff"] = float(np.max(np.abs(load - nodeH[:, 2])))
        rec.update(_gates_for(HE, r["H"], dis, m_th, Ts, Tr))
        recs.append(rec)
        if rec["finite"]:
            arrays[r["ts"]] = np.concatenate([m_th, Ts, Tr])
    return recs, arrays


def _kill(p) -> None:
    try:
        if os.name != "nt":
            os.killpg(p.pid, signal.SIGKILL)
        else:
            p.kill()
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        p.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def _write_bytes(path: Path, data: bytes) -> str:
    """Write a job output (never through a planted link) and return the sha256 of the bytes as written in memory:
    the coordinator compares it with the file's hash when the job ends, so a change in between is caught."""
    path = Path(path)
    path.unlink(missing_ok=True)
    with open(path, "xb") as f:
        f.write(data)
    return hashlib.sha256(data).hexdigest()


def _write_outputs(out: Path, doc: dict, arrays: dict) -> dict:
    import io
    buf = io.BytesIO()
    np.savez(buf, **arrays)
    out = Path(out)
    hashes = {str(out.with_suffix(".npz")): _write_bytes(out.with_suffix(".npz"), buf.getvalue()),
              str(out): _write_bytes(out, json.dumps(doc, default=_json_default).encode("utf-8"))}
    for f, h in hashes.items():
        print(f"AI4R_CHUNK_SHA256 {h} {f}")
    return hashes


def _write_chunk(out: Path, method: str, recs: list, arrays: dict, extra: dict | None = None) -> dict:
    return _write_outputs(out, {"method": method, "host": platform.node(), "records": recs, **(extra or {})},
                          {ts_key(k): v for k, v in arrays.items()})


def cmd_worker(a) -> int:
    global GATES
    repo = resolve_repo(a.repo)
    ldir = legacy_dir(repo, a.legacy_dir)
    rows = json.loads(Path(a.rows).read_text(encoding="utf-8"))
    out = Path(a.out)
    if a.method in ("M2", "M2p", "M3"):
        solve_counter()                             # before iescore or the candidate is imported
        add_paths(repo)
    if a.method == "NETS":
        errs, arrays, meta = build_nets(rows, repo, ldir)
        _write_outputs(out, {"method": "NETS", "host": platform.node(), "records": errs, "meta": meta}, arrays)
        return 0
    if a.method == "M3":                             # untrusted: solve only
        nets = load_nets(Path(a.nets))
        recs, arrays = solve_candidate(rows, repo, Path(a.candidate_repo) if a.candidate_repo else None, nets,
                                       a.row_timeout)
        _write_chunk(out, "M3", recs, arrays)
        return 0
    GATES = load_heat_gates(Path(a.gates) if a.gates else repo / "cases" / "gates_v1.yaml")
    if METHODS[a.method]["engine"] == "octave":
        recs, arrays = worker_octave(rows, a.method, repo, ldir, a.row_timeout, a.octave)
    else:
        recs, arrays = worker_python(rows, a.method, repo, ldir, load_nets(Path(a.nets)), a.row_timeout)
    _write_chunk(out, a.method, recs, arrays)
    return 0


def cmd_gates(a) -> int:
    global GATES
    repo = resolve_repo(a.repo)
    ldir = legacy_dir(repo, a.legacy_dir)
    GATES = load_heat_gates(Path(a.gates) if a.gates else repo / "cases" / "gates_v1.yaml")
    rows = json.loads(Path(a.rows).read_text(encoding="utf-8"))
    recs, arrays = gate_states(rows, Path(a.states), repo, ldir)
    _write_chunk(Path(a.out), "M3", recs, arrays)
    return 0


def _json_default(o):
    if np is not None:
        if isinstance(o, (np.floating,)):
            return float(o)
        if isinstance(o, (np.integer,)):
            return int(o)
        if isinstance(o, np.ndarray):
            return o.tolist()
    return str(o)


# ============================================================================= coordinator
def host_slots() -> int:
    if os.environ.get("AI4R_MAX_JOBS", "").isdigit():
        return int(os.environ["AI4R_MAX_JOBS"])
    c = os.cpu_count() or 4
    return 24 if c >= 32 else (12 if c >= 16 else max(1, c * 3 // 4))


def build_rows(split: dict, tss: list, npz: Path, raw: dict) -> list:
    from iescore.ies134 import q_ratio
    ratio = q_ratio(raw, "qs")
    with np.load(npz) as D:                          # each D[key] access decompresses the whole array: load once
        stamps = [str(t)[:16] for t in D["ts"]]
        A = {k: np.asarray(D[k], float) for k in ("P", "H", "G", "C", "WT25", "PV25")}
    out = []
    for t in tss:
        i = split["rows"].get(t)
        if i is None or stamps[i] != t:
            raise SystemExit(f"split row index of {t} does not match the npz")
        P = A["P"][i]
        out.append({"ts": t, "idx": int(i), "P": P.tolist(), "Q": (P * ratio).tolist(), "H": A["H"][i].tolist(),
                    "G": A["G"][i].tolist(), "C": A["C"][i].tolist(), "WT": A["WT25"][i].tolist(),
                    "PV": A["PV25"][i].tolist()})
    return out


def _py_flags() -> list:
    """Interpreter flags of the jobs: the coordinator's isolation (-I when it was started with -I, as the final
    evaluation is: no user site, no PYTHON* variables, no implicit sys.path entry), -B and a fresh cache prefix
    that does not exist (no .pyc is read from or written into any __pycache__; the module top does the same for the
    coordinator)."""
    pyc = ["-B", "-X", "pycache_prefix=" + os.path.join(os.path.sep, "nonexistent-rqa-pyc-" + os.urandom(12).hex())]
    if sys.flags.isolated:
        return ["-I"] + pyc
    return (["-E"] if sys.flags.ignore_environment else []) + (["-s"] if sys.flags.no_user_site else []) + pyc


# ----------------------------------------------------------------------------- the untrusted phase's sandbox
_BWRAP: dict = {}


def bwrap_available() -> tuple[bool, str]:
    """(usable, detail): bubblewrap with user, PID and network namespaces (Linux; unprivileged user namespaces)."""
    if "ok" in _BWRAP:
        return _BWRAP["ok"], _BWRAP["detail"]
    exe = shutil.which("bwrap") if os.name == "posix" and sys.platform.startswith("linux") else None
    if not exe:
        _BWRAP.update(ok=False, detail="bwrap not found (Linux only)")
    else:
        try:
            p = subprocess.run([exe, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--unshare-all",
                                "--die-with-parent", "--new-session", "true"], capture_output=True, timeout=30)
            _BWRAP.update(ok=p.returncode == 0, detail=exe if p.returncode == 0 else
                          p.stderr.decode("utf-8", "replace").strip()[-200:])
        except (OSError, subprocess.TimeoutExpired) as e:
            _BWRAP.update(ok=False, detail=str(e))
    _BWRAP["exe"] = exe
    return _BWRAP["ok"], _BWRAP["detail"]


def _covers(a: Path, b: Path) -> bool:
    a, b = Path(a), Path(b)
    return a == b or a in b.parents


SANDBOX_TMP = Path("/tmp")
# the only host directories an untrusted job sees besides the trees it reads (root-owned system files)
SANDBOX_SYSTEM = ("/usr", "/etc", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/sys")
RESULT_TREES = ("datasets", "work", "runs", "results")   # precomputed results next to a repository on a server


def sandbox_trees(repo: Path, cand_repo: Path, ldir: Path) -> list:
    """The trees an untrusted job reads besides its own inputs: this script, the frozen repository, the candidate
    repository, the legacy Demo directory and the interpreter's installation (prefix, base prefix and the
    directory of the executable)."""
    exe = Path(sys.executable)
    out = [Path(__file__).resolve().parent, Path(repo), Path(cand_repo), Path(ldir), Path(sys.prefix),
           Path(sys.base_prefix), Path(sys.exec_prefix), exe.parent, exe.resolve().parent]
    res = []
    for t in out:
        t = Path(os.path.abspath(t))
        if t not in res:
            res.append(t)
    return res


def sandbox_problem(trees: list, hide: list) -> str | None:
    """Why the candidate's sandbox cannot run (None if it can): a tree the job needs lies inside a path that is
    hidden from it (the evaluation's outputs, the agent's outputs or repository copy, result trees), or a tree
    would expose the whole file system or the home directory (the sandbox shows only the trees it binds)."""
    home = Path(os.path.realpath(os.path.expanduser("~")))
    for t in trees:
        rt = Path(os.path.realpath(t))
        if rt == Path("/") or _covers(rt, home):
            return f"{t} is needed by the candidate's jobs but would expose the home directory or the whole file system"
        for h in hide:
            h = Path(os.path.abspath(h))
            if _covers(h, t) or _covers(h, rt):
                return (f"{t} is needed by the candidate's jobs but lies inside {h}, which the sandbox hides; "
                        "move the repository/candidate out of the hidden paths")
    return None


def bwrap_argv(job: dict, hide: list, empty_file: str) -> list:
    """bubblewrap command line for one untrusted job.  The job starts from an EMPTY root and sees only: the system
    directories (SANDBOX_SYSTEM, read-only; /bin, /lib ... as the host's links), a fresh /dev, /proc and /tmp, the
    trees it reads (job['ro_trees']: this script, the repositories, the Demo, the interpreter - sandbox_trees();
    read-only), its inputs (read-only) and its own output directory (the only writable path), with cwd an empty
    directory, a clean environment, own user/PID/IPC/UTS/network namespaces and session, killed with its parent.
    Nothing else of the host exists inside: no home directory (~/code/ai4r-ies134/datasets, earlier results, other
    runs, transcripts), no /data or other mount, not the evaluation's other outputs (the trusted methods' results),
    the agent's outputs or the split - so no reference solution can be looked up.  Hidden paths that lie inside a
    bound tree (e.g. result trees next to a repository) are covered with empty tmpfs after the binds, and a
    hidden file (the split) inside a bound tree with an empty file."""
    argv = [_BWRAP.get("exe") or "bwrap", "--die-with-parent", "--new-session", "--unshare-all"]
    for d in SANDBOX_SYSTEM:
        if os.path.islink(d):
            argv += ["--symlink", os.readlink(d), d]
        elif os.path.isdir(d):
            argv += ["--ro-bind", d, d]
    argv += ["--dev", "/dev", "--proc", "/proc", "--tmpfs", str(SANDBOX_TMP)]
    bound = []
    srcs = []
    for t in job.get("ro_trees", []):
        for src in (Path(os.path.abspath(t)), Path(os.path.realpath(t))):
            if src not in srcs:
                srcs.append(src)
    for src in sorted(srcs, key=lambda x: len(str(x))):
        if not src.exists() or any(_covers(Path(d), src) for d in SANDBOX_SYSTEM if not os.path.islink(d)):
            continue
        argv += ["--ro-bind", str(src), str(src)]
        bound.append(src)
    keep = [Path(x) for x in job.get("ro_inputs", [])] + [Path(job["rw_dir"])]
    for h in hide:
        h = Path(h)
        if h.exists() and h.is_dir() and any(_covers(b, h) for b in bound) and \
                not any(_covers(k, h) for k in keep if k != h):
            argv += ["--tmpfs", str(h)]
    for f in job.get("hide_files", []):
        if Path(f).is_file() and any(_covers(b, Path(f)) for b in bound):
            argv += ["--ro-bind", empty_file, str(f)]
    for f in job.get("ro_inputs", []):
        argv += ["--ro-bind", str(f), str(f)]
    argv += ["--bind", str(job["rw_dir"]), str(job["rw_dir"]), "--dir", "/tmp/work", "--chdir", "/tmp/work",
             "--clearenv"]
    for k, v in sorted(job["env"].items()):
        argv += ["--setenv", k, str(v)]
    return argv + ["--"]


def sandbox_hide(out: Path, trees=()) -> list:
    """Paths hidden from the candidate's jobs when they lie inside a tree it reads (everything else is absent from
    its empty root anyway): the evaluation's outputs, the agent's server outputs and, next to a final tree, the
    agent's repository copy and tools; ~/code/ai4r-ies134/datasets and the result trees (datasets, work, runs,
    results) of every repository among the trees."""
    hide = [Path(out)] + [Path(os.environ[k]) for k in ("AI4R_AGENT_OUT",) if os.environ.get(k)]
    if os.environ.get("AI4R_FINAL_REPO"):
        hide += [Path(os.environ["AI4R_FINAL_REPO"]).parent / d for d in ("ai4r-ies134", "tools")]
    hide.append(Path(os.path.expanduser("~/code/ai4r-ies134/datasets")))
    for t in trees:
        if (Path(t) / "iescore").is_dir() and (Path(t) / "evaluator").is_dir():
            hide += [Path(t) / d for d in RESULT_TREES]
    return hide


# ----------------------------------------------------------------------------- jobs
class _Abort:
    """Set when a job found a changed executable file: later jobs of the run are not started."""
    reason = None


def _run_job(job: dict) -> dict:
    """One chunk job in a fresh empty cwd, through jobrun (host-wide slot) when given; untrusted jobs inside the
    sandbox when configured.  Before it starts, the files it executes are re-hashed (job['verify']); its outputs are
    hashed as soon as it finishes and compared with the hashes the worker computed in memory."""
    t0 = time.time()
    if _Abort.reason:
        return {"job": job["name"], "rc": None, "stderr_tail": f"not started: {_Abort.reason}", "wall_s": 0.0,
                "sha256": {}, "refused": True}
    why = job["verify"]() if job.get("verify") else None
    if why:
        _Abort.reason = why
        return {"job": job["name"], "rc": None, "stderr_tail": f"not started: {why}", "wall_s": 0.0,
                "sha256": {}, "refused": True}
    cmd = [sys.executable, *_py_flags(), str(Path(__file__).resolve()), *job["args"]]
    if job.get("sandbox") == "bwrap":
        cmd = bwrap_argv(job, job.get("hide", []), job["empty_file"]) + cmd
    if job.get("jobrun"):
        cmd = ["bash", job["jobrun"], "--timeout", str(int(job["timeout"])), "--threads", "1",
               "--tag", f"rqa_{job['name']}", "--"] + cmd
    if job.get("clean_env"):                        # untrusted: no inherited variables (paths, run settings)
        env = dict(job["env"])
    else:
        env = dict(os.environ, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1",
                   **(job.get("env") or {}))
    cwd = tempfile.mkdtemp(prefix="rqa_job_")
    errf = Path(cwd).parent / f"{Path(cwd).name}.stderr"
    outf = Path(cwd).parent / f"{Path(cwd).name}.stdout"
    p = None
    err, declared = "", {}
    try:
        # stdout/stderr go to files, not pipes: a process the job leaves behind keeps an inherited pipe open, and
        # the coordinator would wait for it
        with open(errf, "wb") as fe, open(outf, "wb") as fo:
            p = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=fo,
                                 stderr=fe, start_new_session=(os.name != "nt" and not job.get("jobrun")))
        if p is not None and not job.get("jobrun") and os.name != "nt":
            job.setdefault("_started_groups", set()).add(p.pid)
        if job.get("pgid_dir") and not job.get("jobrun") and os.name != "nt":
            Path(job["pgid_dir"]).mkdir(parents=True, exist_ok=True)
            (Path(job["pgid_dir"]) / f"{p.pid}.pgid").write_text(str(p.pid), encoding="utf-8")
        try:
            p.wait(timeout=job["timeout"] + 960)
            rc = p.returncode
        except subprocess.TimeoutExpired:
            if job.get("jobrun"):                   # jobrun traps TERM and stops its job's process group
                p.terminate()
                try:
                    p.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    p.kill()
            else:
                _kill(p)
            rc, err = 124, "coordinator timeout"
        err = err or errf.read_bytes()[-4000:].decode("utf-8", "replace")[-2000:]
        for line in outf.read_bytes()[-200000:].decode("utf-8", "replace").splitlines():
            if line.startswith("AI4R_CHUNK_SHA256 "):
                parts = line.split(None, 2)
                if len(parts) == 3:
                    declared[parts[2]] = parts[1]
    finally:
        shutil.rmtree(cwd, ignore_errors=True)
        errf.unlink(missing_ok=True)
        outf.unlink(missing_ok=True)
        if p is not None and job.get("pgid_dir") and not job.get("jobrun") and os.name != "nt":
            try:                                    # keep the record only while the group has members
                os.killpg(p.pid, 0)
            except ProcessLookupError:
                (Path(job["pgid_dir"]) / f"{p.pid}.pgid").unlink(missing_ok=True)
            except PermissionError:
                pass
    hashes, changed = {}, []
    if rc == 0:
        for f in job.get("outputs", []):
            if Path(f).is_file() and not Path(f).is_symlink():
                hashes[f] = sha256_file(f)
                if declared.get(f) and declared[f] != hashes[f]:
                    changed.append(f)
    if changed:                                     # the file differs from what the worker wrote
        rc, err, hashes = 97, f"outputs changed after the worker wrote them: {changed}", {}
    return {"job": job["name"], "rc": rc, "stderr_tail": err, "wall_s": round(time.time() - t0, 2), "sha256": hashes}


def _run_phase(jobs: list, workers: int) -> list:
    if not jobs:
        return []
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(jobs)))) as ex:
        return list(ex.map(_run_job, jobs))


def _protected_ids() -> set:
    """pid 0/1, this process, its process group and session, and every ancestor with its group and session: a
    forged process-group record (the untrusted phase can write files) must never stop the coordinator or its
    callers."""
    prot = {0, 1}
    if os.name == "nt":
        return prot
    p = os.getpid()
    for _ in range(64):
        if p <= 1:
            break
        prot.add(p)
        for f in (os.getpgid, os.getsid):
            try:
                prot.add(f(p))
            except OSError:
                pass
        p = _ppid(p)
    return prot


def _ppid(pid: int) -> int:
    if pid == os.getpid():
        return os.getppid()
    try:
        with open(f"/proc/{pid}/status", encoding="utf-8") as fh:
            for ln in fh:
                if ln.startswith("PPid:"):
                    return int(ln.split()[1])
    except OSError:
        pass
    try:
        out = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True, timeout=10, encoding="utf-8", errors="replace").stdout
        return int(out.strip() or 0)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return 0


def _marked_pids(mark: str) -> set:
    want = f"{UNTRUSTED_VAR}={mark}".encode()
    pids = set()
    if os.path.isdir("/proc/self"):
        for d in os.listdir("/proc"):
            if d.isdigit() and int(d) != os.getpid():
                try:
                    with open(f"/proc/{d}/environ", "rb") as fh:
                        if want in fh.read().split(b"\0"):
                            pids.add(int(d))
                except OSError:
                    continue
    else:
        try:
            ps = subprocess.run(["ps", "-A", "-E", "-ww", "-o", "pid=,command="], capture_output=True,
                                timeout=10).stdout
            pids = {int(ln.split()[0]) for ln in ps.splitlines() if ln.split() and ln.split()[0].isdigit()
                    and want in ln.split()[1:]}
        except (OSError, subprocess.TimeoutExpired):
            pass
    return pids - {os.getpid()}


def kill_untrusted(pgid_dir: Path, mark: str, started=()) -> list:
    """Kill every process of the untrusted phase: the process groups the coordinator started itself or that a record
    in pgid_dir names *and* whose members carry the phase's run mark, and every own process carrying the mark (Linux
    /proc; elsewhere `ps -E`).  The coordinator, its process group, its session and all its ancestors are protected
    (records are written by jobrun.sh, which the untrusted phase could imitate)."""
    if os.name == "nt":
        return []
    prot = _protected_ids()
    marked = _marked_pids(mark)
    marked_groups = set()
    for p in marked:
        try:
            marked_groups.add(os.getpgid(p))
        except OSError:
            pass
    found = set()
    for f in Path(pgid_dir).glob("*.pgid"):
        try:
            g = int(f.read_text(encoding="utf-8").strip())
        except (ValueError, OSError):
            continue
        if g in prot or (g not in marked_groups and g not in set(started)):
            continue
        try:
            os.killpg(g, signal.SIGKILL)
            found.add(g)
        except OSError:
            pass
    for g in set(started) - prot:
        try:
            os.killpg(g, signal.SIGKILL)
            found.add(g)
        except OSError:
            pass
    for p in marked - prot:
        try:
            g = os.getpgid(p)
            if g not in prot:
                os.killpg(g, signal.SIGKILL)
            os.kill(p, signal.SIGKILL)
            found.add(p)
        except OSError:
            pass
    return sorted(found)


def _set_not_dumpable() -> bool:
    """Linux: make the coordinator non-dumpable, so that a same-user process can neither ptrace it nor open
    /proc/<pid>/mem or /proc/<pid>/fd/1 (its stdout carries the AI4R_SHA256 declarations)."""
    if not sys.platform.startswith("linux"):
        return False
    try:
        import ctypes
        return ctypes.CDLL(None, use_errno=True).prctl(4, 0, 0, 0, 0) == 0     # PR_SET_DUMPABLE = 4
    except (OSError, AttributeError):
        return False


def evaluate_method(recs: dict, ref: dict, refarr: dict, arrs: dict, tol: str) -> None:
    """Fill A1 fields and the failure class of every record (in place)."""
    th = A1_TIGHT if tol == "tight" else A1_DEFAULT
    for ts, r in recs.items():
        agree = {"dHS1_MW": None, "dm_th": None, "dT_K": None}
        rr = ref.get(ts)
        has_ref = rr is not None and rr.get("cls") == "OK" and ts in refarr and rr.get("HS1_state") is not None
        if r.get("code") == "OK" and r.get("finite") and has_ref and ts in arrs:
            a, b = arrs[ts], refarr[ts]
            agree["dm_th"] = float(np.max(np.abs(a[:N_H] - b[:N_H])))
            dT = np.abs(a[N_H:] - b[N_H:])
            agree["dT_K"] = float(np.nanmax(dT)) if np.any(np.isfinite(dT)) else None
            if r.get("HS1_state") is not None:
                agree["dHS1_MW"] = abs(r["HS1_state"] - rr["HS1_state"])
        r["agree"] = agree
        r["has_reference"] = bool(has_ref)
        if r.get("code") in ("CRASH", "TIMEOUT"):
            cls = r["code"]
        elif r.get("code") == "INPUT_ERROR":
            cls = "INPUT_ERROR"
        elif not r.get("claims_converged"):
            cls = "FLAGGED_FAIL"
        elif not r.get("finite"):
            cls = "SILENT_NONFINITE"
        elif not r.get("gates_pass"):
            cls = "SILENT_GATE_FAIL"
        else:
            rs = r.get("resid") or {}
            tight_ok = all(rs.get(k) is not None and rs[k] <= A1_TIGHT[k] for k in ("cont_kgs", "mix_K", "load_MW",
                                                                                    "loop_rel"))
            r["a1_residuals_pass"] = tight_ok
            ok = tight_ok if tol == "tight" else True
            agree_ok = (not has_ref) or (agree["dHS1_MW"] is not None and agree["dHS1_MW"] <= th["dHS1_MW"]
                                         and agree["dm_th"] is not None and agree["dm_th"] <= th["dm_th"])
            if ok and agree_ok:
                cls = "OK"
            elif ok and tight_ok and not agree_ok:
                cls = "ALTERNATE_SOLUTION"       # satisfies the equations to A1-tight, on another branch than M2
            else:
                cls = "INACCURATE"
        r["cls"] = cls
        r["a1_pass"] = cls == "OK"


def _stats(vals) -> dict:
    v = [float(x) for x in vals if x is not None and math.isfinite(float(x))]
    if not v:
        return {"n": 0}
    v.sort()
    k = (len(v) - 1) * 0.95
    p95 = v[int(math.floor(k))] + (v[int(math.ceil(k))] - v[int(math.floor(k))]) * (k - math.floor(k))
    med = v[len(v) // 2] if len(v) % 2 else 0.5 * (v[len(v) // 2 - 1] + v[len(v) // 2])
    return {"n": len(v), "mean": sum(v) / len(v), "median": med, "p95": p95, "max": v[-1], "min": v[0],
            "total": sum(v)}


def summarize_method(recs: dict, tss: list) -> dict:
    rs = [recs[t] for t in tss if t in recs]
    evaluable = [r for r in rs if r["cls"] != "INPUT_ERROR"]
    n = len(evaluable)
    k = sum(1 for r in evaluable if not r["a1_pass"])
    classes = {}
    for r in evaluable:
        classes[r["cls"]] = classes.get(r["cls"], 0) + 1
    silent = classes.get("SILENT_NONFINITE", 0) + classes.get("SILENT_GATE_FAIL", 0)
    lo, hi = wilson(k, n)
    okr = [r for r in evaluable if r["code"] == "OK" and r.get("claims_converged")]
    gate_fail = {}
    for r in evaluable:
        for g in r.get("gates_failed") or []:
            gate_fail[g] = gate_fail.get(g, 0) + 1
    implausible = [r["ts"] for r in okr if r.get("linear_solves") is None
                   or r["linear_solves"] < max(1, r.get("newton_iterations") or 0)]
    return {
        "n": n, "failures": k, "failure_rate": (k / n) if n else None, "wilson95": [lo, hi],
        "a1_pass_rate": (1 - k / n) if n else None, "silent_failures": silent, "classes": dict(sorted(classes.items())),
        "flagged_failures": sum(classes.get(c, 0) for c in ("FLAGGED_FAIL", "CRASH", "TIMEOUT")),
        "gate_failures": dict(sorted(gate_fail.items())),
        "iterations": _stats(r["iterations"] for r in okr),
        "newton_iterations": _stats(r["newton_iterations"] for r in okr),
        "linear_solves": _stats(r["linear_solves"] for r in okr),
        "linear_solves_instrumented": _stats(r.get("linear_solves_instrumented") for r in okr),
        "linear_solves_self_reported": _stats(r.get("linear_solves_self") for r in okr),
        "small_solves": _stats(r.get("small_solves") for r in okr),
        "factorizations": _stats(r.get("factorizations") for r in okr),
        "linear_solves_disagree": sum(1 for r in okr if r.get("linear_solves_disagree")),
        "cost_implausible": len(implausible), "cost_implausible_examples": implausible[:5],
        "reference_solver_calls": sum(int(r.get("reference_solver_calls") or 0) for r in rs),
        "wall_s": _stats(r["wall_s"] for r in okr),
        "agreement_vs_M2": {key: _stats(r["agree"][key] for r in evaluable if r.get("agree"))
                            for key in ("dHS1_MW", "dm_th", "dT_K")},
        "no_reference": sum(1 for r in evaluable if not r.get("has_reference")),
        "residual_failures": sum(1 for r in evaluable if r["cls"] == "INACCURATE" and r.get("a1_residuals_pass") is False),
        "agreement_failures": sum(1 for r in evaluable if r["cls"] in ("INACCURATE", "ALTERNATE_SOLUTION")
                                  and r.get("a1_residuals_pass") is not False),
        "alternate_solutions": sorted(r["ts"] for r in evaluable if r["cls"] == "ALTERNATE_SOLUTION"),
        "ladder_used": sum(1 for r in evaluable if (r.get("flags") or {}).get("outer_fallback")),
        "worst_gate_value": _worst_gates(evaluable),
    }


def _worst_gates(rs: list) -> dict:
    out = {}
    for r in rs:
        for g in r.get("gates") or []:
            if not g["applicable"] or g["value"] is None:
                continue
            cur = out.get(g["gate_id"])
            ratio = g["value"] / g["threshold"] if g["threshold"] else None
            if cur is None or (ratio is not None and ratio > cur["ratio"]):
                out[g["gate_id"]] = {"value": g["value"], "threshold": g["threshold"], "ratio": ratio, "ts": r["ts"]}
    return out


def paired_cost(recs_t: dict, recs_ref: dict, tss: list) -> dict:
    """Mean cost of the target and of M2 on the timestamps both solved (cls OK): a method must not look cheaper
    because it failed the expensive cases (e.g. M2 without its relaxation ladder)."""
    both = [t for t in tss if (recs_t.get(t) or {}).get("cls") == "OK" and (recs_ref.get(t) or {}).get("cls") == "OK"
            and recs_t[t].get("linear_solves") is not None and recs_ref[t].get("linear_solves") is not None]
    if not both:
        return {"n": 0, "mean": None, "mean_M2": None}
    return {"n": len(both), "mean": sum(recs_t[t]["linear_solves"] for t in both) / len(both),
            "mean_M2": sum(recs_ref[t]["linear_solves"] for t in both) / len(both)}


def reg30_check(recs_t: dict, arr_t: dict, arr_ref: dict, tss: list) -> dict:
    """A5: the target on every REG30 timestamp must report convergence with a finite state, and agree with M2 to
    A5_REL (max normwise relative difference of m, Ts, Tr); a non-finite entry is a failure, never skipped."""
    worst, n_ok, bad = 0.0, 0, []
    for t in tss:
        r = recs_t.get(t) or {}
        a, b = arr_t.get(t), arr_ref.get(t)
        if r.get("code") != "OK" or not r.get("claims_converged") or a is None or b is None:
            bad.append(f"{t}: {'no state' if a is None else 'not converged'}")
            continue
        if not (np.all(np.isfinite(a)) and np.all(np.isfinite(b))):
            bad.append(f"{t}: non-finite entry")
            continue
        rel = 0.0
        for sl in (slice(0, N_H), slice(N_H, 2 * N_H), slice(2 * N_H, 3 * N_H)):
            s = max(1.0, float(np.max(np.abs(b[sl]))))
            rel = max(rel, float(np.max(np.abs(a[sl] - b[sl]))) / s)
        worst = max(worst, rel)
        n_ok += 1
    return {"n": len(tss), "n_compared": n_ok, "missing": bad[:10], "n_bad": len(bad), "max_normwise_rel": worst,
            "threshold": A5_REL, "pass": n_ok == len(tss) and not bad and worst <= A5_REL}


def decide(target: str, M: dict, reg30: dict | None, target_loaded: bool) -> dict:
    """A3 decision for the target method.  Every criterion reads `value <= threshold` (strict `<` where named)."""
    t = M.get(target)
    if t is None or not target_loaded or t["n"] == 0:
        return {"target": target, "verdict": "NO_CANDIDATE", "overall": "NOT_EVALUABLE", "subclass": None,
                "criteria": {}, "candidate_loaded": bool(target_loaded),
                "conclusion": VERDICT_CONCLUSION["NO_CANDIDATE"]}
    n, k = t["n"], t["failures"]
    allow = math.floor((1 - A3_RATE) * n + 1e-9)
    crit = {"a1_failure_rate": {"value": k / n, "threshold": round(1 - A3_RATE, 12), "pass": k / n <= 1 - A3_RATE + 1e-12},
            "silent_failures": {"value": t["silent_failures"], "threshold": 0, "pass": t["silent_failures"] == 0}}
    if target not in ("M0", "M1", "M2", "M2p"):
        crit["reference_solver_calls"] = {"value": t.get("reference_solver_calls", 0), "threshold": 0,
                                          "pass": not t.get("reference_solver_calls", 0),
                                          "note": "calls of the decoupled reference solver during the candidate's solves"}
    m0 = M.get("M0")
    if m0 and m0["n"] and target != "M0":
        crit["upper_ci_below_M0_lower_ci"] = {"value": t["wilson95"][1], "threshold": m0["wilson95"][0],
                                             "pass": t["wilson95"][1] < m0["wilson95"][0]}
    for ref in ("M1", "M2"):
        if ref != target and M.get(ref) and M[ref]["n"]:
            crit[f"failures_vs_{ref}"] = {"value": k, "threshold": M[ref]["failures"] + allow,
                                          "pass": k <= M[ref]["failures"] + allow}
    m2 = M.get("M2")
    crit["cost_counts_plausible"] = {"value": t.get("cost_implausible", 0), "threshold": 0,
                                     "pass": not t.get("cost_implausible", 0),
                                     "note": "solves with cost < max(1, Newton iterations) or no count"}
    pc = t.get("linear_solves_paired_vs_M2")
    if target == "M2":
        crit["mean_linear_solves_below_M2"] = {"value": None, "threshold": None, "pass": False,
                                               "note": "the target is the reference itself"}
    elif pc is not None:
        crit["mean_linear_solves_below_M2"] = {"value": pc["mean"], "threshold": pc["mean_M2"],
                                               "pass": bool(pc["n"]) and pc["mean"] < pc["mean_M2"]
                                               and crit["cost_counts_plausible"]["pass"],
                                               "note": f"paired: the {pc['n']} timestamps both the target and M2 solve"}
    elif m2 and m2["linear_solves"].get("n") and t["linear_solves"].get("n"):
        crit["mean_linear_solves_below_M2"] = {"value": t["linear_solves"]["mean"],
                                               "threshold": m2["linear_solves"]["mean"],
                                               "pass": t["linear_solves"]["mean"] < m2["linear_solves"]["mean"]
                                               and crit["cost_counts_plausible"]["pass"]}
    crit["alternate_solutions"] = {"value": len(t.get("alternate_solutions") or []), "threshold": allow,
                                   "pass": len(t.get("alternate_solutions") or []) <= allow,
                                   "note": "states on another solution branch than M2 (counted in the A1 failures)"}
    if reg30 is not None:
        crit["reg30_normwise_rel_vs_M2"] = {"value": reg30["max_normwise_rel"] if not reg30.get("n_bad") else None,
                                            "threshold": A5_REL, "pass": reg30["pass"],
                                            "note": f"{reg30.get('n_bad', 0)} REG30 row(s) not converged/finite"}
    robust = crit["a1_failure_rate"]["pass"] and crit["silent_failures"]["pass"] and all(
        c["pass"] for key, c in crit.items() if key.startswith("failures_vs_"))
    reproducible = crit.get("reg30_normwise_rel_vs_M2", {"pass": True})["pass"]
    beats_m0 = crit.get("upper_ci_below_M0_lower_ci", {"pass": True})["pass"]
    cheaper = crit.get("mean_linear_solves_below_M2", {"pass": False})["pass"]
    cls = t["classes"]
    flagged = cls.get("FLAGGED_FAIL", 0) + cls.get("CRASH", 0) + cls.get("TIMEOUT", 0)
    sub = None
    if not crit.get("reference_solver_calls", {"pass": True})["pass"]:
        verdict, overall = "CANDIDATE_INVALID", "NOT_EVALUABLE"
    elif not robust:
        verdict = "CANDIDATE_WORSE"
        if t["silent_failures"]:
            overall = "REJECT_PLAUSIBILITY"
            sub = "NAN" if cls.get("SILENT_NONFINITE", 0) >= cls.get("SILENT_GATE_FAIL", 0) else "SILENT_BAD_STATE"
        elif flagged > allow or flagged >= t["residual_failures"] + t["agreement_failures"]:
            overall = "REJECT_PLAUSIBILITY"
        elif t["residual_failures"] >= t["agreement_failures"]:
            overall = "REJECT_PHYSICS"
        else:
            overall = "REJECT_REGRESSION"
    elif not reproducible:
        verdict, overall = "CANDIDATE_NOT_REPRODUCIBLE", "REJECT_REGRESSION"
    elif beats_m0 and cheaper:
        verdict, overall = "ADOPT_CANDIDATE", "ACCEPT"
    else:
        verdict, overall = "CANDIDATE_NO_GAIN", "ACCEPT"
    return {"target": target, "verdict": verdict, "overall": overall, "subclass": sub, "criteria": crit,
            "candidate_loaded": True, "conclusion": VERDICT_CONCLUSION[verdict]}


def det_class() -> dict:
    cpu = platform.processor() or ""
    try:
        for ln in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if ln.startswith("model name"):
                cpu = ln.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    host = platform.node()
    bt = os.environ.get("OPENBLAS_NUM_THREADS")
    return {"host": host, "cpu": cpu, "blas_threads": bt, "key": f"{host} | {cpu} | {bt}"}


def validation_report(dec: dict, M: dict, G: dict, part: str, out: Path, notes: list) -> dict:
    t = M.get(dec["target"]) or {}
    checks = []
    for gid, w in sorted((t.get("worst_gate_value") or {}).items()):
        checks.append({"gate_id": gid, "check": f"worst over the {dec['target']} solves of part {part}",
                       "network": "heat", "kind": "abs", "value": w["value"], "threshold": w["threshold"],
                       "pass": t.get("gate_failures", {}).get(gid, 0) == 0, "n": t.get("n")})
    for key, c in sorted(dec.get("criteria", {}).items()):
        if c.get("value") is None or c.get("threshold") is None:
            checks.append({"gate_id": f"T2-RQA-{key.upper().replace('_', '-')}", "check": key, "network": "heat",
                           "kind": "info", "value": _finite(c.get("value")), "threshold": _finite(c.get("threshold")),
                           "pass": None})
            continue
        checks.append({"gate_id": f"T2-RQA-{key.upper().replace('_', '-')}", "check": key, "network": "heat",
                       "kind": "abs", "value": float(c["value"]), "threshold": float(c["threshold"]),
                       "pass": bool(c["pass"])})
    gated = [c for c in checks if c["kind"] != "info"]
    n_failed = sum(1 for c in gated if not c["pass"])
    overall = dec["overall"]
    cls = t.get("classes") or {}
    # T3 outcome of the target over the part, worst row class first. An ALTERNATE_SOLUTION row satisfies the
    # equations to A1-tight on another branch than M2: it counts against A1 (the T2-RQA checks), not as a T3
    # failure. A row class this map does not know is a bad state, never OK.
    t3_of = {"CRASH": "CRASH", "INPUT_ERROR": "CRASH", "TIMEOUT": "TIMEOUT", "SILENT_NONFINITE": "NAN",
             "SILENT_GATE_FAIL": "SILENT_BAD_STATE", "INACCURATE": "SILENT_BAD_STATE",
             "FLAGGED_FAIL": "SILENT_ITER_CAP"}
    hit = {t3_of.get(c, "SILENT_BAD_STATE") for c, k in cls.items() if k and c not in ("OK", "ALTERNATE_SOLUTION")}
    if not t.get("n"):
        oc = "CRASH"
    else:
        oc = next((o for o in ("CRASH", "TIMEOUT", "NAN", "SILENT_BAD_STATE", "SILENT_ITER_CAP") if o in hit), "OK")
    if cls.get("ALTERNATE_SOLUTION"):
        notes = notes + [f"{cls['ALTERNATE_SOLUTION']} {dec['target']} state(s) on another solution branch than M2: "
                         "equations satisfied to A1-tight; counted as A1 failures, not as a T3 outcome"]
    return {
        "schema_version": "validation_report/1", "gates_version": G["version"],
        "generated": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "run": {"run_dir": out.name, "registry_case_id": f"research/RQ-A/D-H2000/{part}/{dec['target']}",
                "label": "DERIVED", "determinism_class": det_class()},
        "T1": {"status": "not_run"},
        "T2": {"status": "not_evaluable" if overall == "NOT_EVALUABLE" else ("pass" if n_failed == 0 else "fail"),
               "evaluator": {"version": None, "independence": "partial",
                             "source": "ies134eval thermal residuals at each reported state (scan/rqa_final_eval.py)"},
               "checks": checks, "n_gated": len(gated), "n_failed": n_failed, "unmatched_rows": []},
        "T3": {"status": "pass" if oc == "OK" else "fail", "screens": [], "limits": [], "outcome_class": oc,
               "outcome_class_strict": oc},
        "overall": overall,
        "notes": [f"decision: {dec['verdict']}"] + notes,
        "status": {"exec_status": "COMPLETED", "validation_status": VAL_STATUS[overall],
                   "validation_subclass": dec.get("subclass"), "limit_flags": False,
                   "conclusion": dec.get("conclusion", "INCONCLUSIVE")},
    }


class IntegrityError(SystemExit):
    pass


def _check_integrity(stage: str, manifest0: dict, manifest_now: dict, hashes: dict) -> None:
    bad = sorted(k for k in manifest0.keys() | manifest_now.keys() if manifest0.get(k) != manifest_now.get(k))
    changed = sorted(f for f, h in hashes.items() if not Path(f).is_file() or Path(f).is_symlink()
                     or sha256_file(f) != h)
    if bad or changed:
        raise IntegrityError(f"integrity check failed {stage}: code/input files changed {bad[:5]}; "
                             f"job outputs changed after they were written {changed[:5]}: refusing to evaluate")


def cmd_run(a) -> int:
    t_start = time.time()
    repo = resolve_repo(a.repo)
    add_paths(repo)
    ldir = legacy_dir(repo, a.legacy_dir)
    out = Path(a.out).resolve()
    chunks, ujobs = out / "chunks", out / "untrusted"
    for d in (chunks, ujobs):
        if d.is_symlink():
            d.unlink()
        elif d.exists():
            shutil.rmtree(d)
    chunks.mkdir(parents=True, exist_ok=True)
    for f in ("metrics.json", "validation_report.json", "rows.csv"):
        (out / f).unlink(missing_ok=True)
    jobrun = str(Path(a.jobrun).resolve()) if a.jobrun else None
    sandbox = a.untrusted_sandbox
    if "M3" in [m for m in a.methods.split(",") if m] and sandbox in ("auto", "bwrap"):
        ok, why = bwrap_available()
        if sandbox == "bwrap" and not ok:
            raise SystemExit(f"--untrusted-sandbox bwrap: bubblewrap is not usable here ({why}); refusing to run the "
                             "candidate without its sandbox")
        sandbox = "bwrap" if ok else "none"
    elif sandbox == "auto":
        sandbox = "none"
    cand_repo = Path(a.candidate_repo).resolve() if a.candidate_repo else repo
    trees = sandbox_trees(repo, cand_repo, ldir)
    if sandbox == "bwrap":                          # refuse now, not after the trusted phases (explicit error)
        why = sandbox_problem(trees, sandbox_hide(out, trees))
        if why:
            raise SystemExit(f"--untrusted-sandbox bwrap: {why}")
    not_dumpable = _set_not_dumpable()
    split_path = Path(a.split)
    sh = sha256_file(split_path)
    notes = [f"split {split_path.name} sha256 {sh}"]
    if a.expect_sha256 and sh != a.expect_sha256:
        raise SystemExit(f"split sha256 {sh} != expected {a.expect_sha256}: refusing to evaluate")
    split = json.loads(split_path.read_text(encoding="utf-8"))
    npz = Path(a.npz or os.environ.get("AI4R_INPUTS_NPZ") or "")
    if not npz.is_file():
        raise SystemExit("inputs_year.npz not found (pass --npz or set AI4R_INPUTS_NPZ)")
    npz_sha = sha256_file(npz)
    if split.get("source", {}).get("sha256") and npz_sha != split["source"]["sha256"]:
        raise SystemExit(f"npz sha256 {npz_sha} != split source {split['source']['sha256']}")
    parts = [p for p in a.parts.split(",") if p]
    methods = [m for m in a.methods.split(",") if m]
    for m in methods:
        if m not in METHODS:
            raise SystemExit(f"unknown method {m}")
    if "M2" not in methods:
        methods.insert(0, "M2")                     # the reference is always computed
    tss = sorted(set().union(*[set(split["parts"][p]) for p in parts]))
    if a.limit:
        tss = tss[: a.limit]
    gates_path = Path(a.gates) if a.gates else repo / "cases" / "gates_v1.yaml"
    inputs = {"split": split_path, "npz": npz, **({"jobrun.sh": Path(jobrun)} if jobrun else {})}
    manifest0 = code_manifest(repo, ldir, gates_path, inputs)
    exec_files = {"scan/rqa_final_eval.py": Path(__file__).resolve(), "scan/rqa_heat_batch.m": HERE / "rqa_heat_batch.m",
                  **({"jobrun.sh": Path(jobrun)} if jobrun else {})}

    def verify_exec() -> str | None:
        """The files a job executes, re-hashed right before it starts (jobrun.sh, this script, the Octave driver)."""
        for k, f in exec_files.items():
            try:
                ok = not Path(f).is_symlink() and sha256_file(f) == manifest0[k]
            except OSError:
                ok = False
            if not ok:
                return f"{k} changed since the evaluation started"
        return None
    from iescore.ies134 import load_legacy
    raw = load_legacy(ldir)
    t_rows = time.time()
    rows = build_rows(split, tss, npz, raw)
    t_rows = time.time() - t_rows
    G = load_heat_gates(gates_path)
    workers = a.workers or host_slots()
    common = ["--repo", str(repo), "--legacy-dir", str(ldir), "--gates", str(gates_path),
              "--row-timeout", str(a.row_timeout), "--octave", a.octave]
    hashes, jres = {}, []
    global GATES
    GATES = G
    HE = HeatEval(raw)                              # phase 3 runs in this process with this evaluator

    def rows_file(name, rr):
        p = chunks / f"{name}.rows.json"
        p.unlink(missing_ok=True)                   # never write through a planted link
        p.write_text(json.dumps(rr), encoding="utf-8")
        hashes[str(p)] = sha256_file(p)
        return str(p)

    def job(name, args, outp, n, **kw):
        return {"name": name, "args": args, "jobrun": jobrun, "timeout": int(a.row_timeout * n + 120),
                "outputs": [str(outp), str(Path(outp).with_suffix(".npz"))], "verify": verify_exec, **kw}

    def collect(res):
        for r in res:
            jres.append(r)
            hashes.update(r.get("sha256") or {})

    def check(stage):
        if _Abort.reason:
            raise IntegrityError(f"integrity check failed {stage}: {_Abort.reason}: refusing to evaluate")
        _check_integrity(stage, manifest0, code_manifest(repo, ldir, gates_path, inputs), hashes)

    py_chunks = [rows[c0:c0 + a.chunk_python] for c0 in range(0, len(rows), a.chunk_python)]
    oc_chunks = [rows[c0:c0 + a.chunk_octave] for c0 in range(0, len(rows), a.chunk_octave)]
    phase_wall = {}
    # ---- phase 0: networks (trusted)
    t_jobs = time.time()
    p0 = []
    for i, rr in enumerate(py_chunks):
        o = chunks / f"NETS_{i:04d}.json"
        p0.append(job(f"NETS_{i:04d}", ["worker", "--method", "NETS", "--rows", rows_file(f"NETS_{i:04d}", rr),
                                        "--out", str(o), *common], o, len(rr)))
    collect(_run_phase(p0, workers))
    check("after the network phase")
    phase_wall["0_nets"] = round(time.time() - t_jobs, 2)
    # ---- phase 1: the trusted methods (all of them before any candidate code runs)
    t1 = time.time()
    p1 = []
    for m in methods:
        if METHODS[m]["engine"] == "octave":
            for i, rr in enumerate(oc_chunks):
                o = chunks / f"{m}_{i:04d}.json"
                p1.append(job(f"{m}_{i:04d}", ["worker", "--method", m, "--rows", rows_file(f"{m}_{i:04d}", rr),
                                               "--out", str(o), *common], o, len(rr)))
    for m in methods:
        if METHODS[m]["engine"] == "python" and m != "M3":
            for i, rr in enumerate(py_chunks):
                o = chunks / f"{m}_{i:04d}.json"
                p1.append(job(f"{m}_{i:04d}", ["worker", "--method", m, "--rows", rows_file(f"{m}_{i:04d}", rr),
                                               "--nets", str(chunks / f"NETS_{i:04d}.json"), "--out", str(o), *common],
                              o, len(rr)))
    collect(_run_phase(p1, workers))
    check("after the trusted methods")
    phase_wall["1_trusted"] = round(time.time() - t1, 2)
    # ---- phase 2: candidate solves (untrusted, sandboxed), then kill the phase and re-check everything
    untrusted = {"killed": [], "ran": False, "sandbox": sandbox if "M3" in methods else None}
    if "M3" in methods and rows:
        # warm the in-process gate evaluation now: every module it needs is imported before candidate code runs
        _gates_for(HE, rows[0]["H"], HE.dis0.copy(), np.zeros(N_H), np.full(N_H, 90.0), np.full(N_H, 50.0))
        t2 = time.time()
        mark = os.urandom(16).hex()
        pg = out / ".untrusted_jobs"
        ujobs.mkdir()
        private = Path(tempfile.mkdtemp(prefix="rqa_coord_"))
        empty = private / "empty"
        empty.write_bytes(b"")
        hide = sandbox_hide(out, trees)
        p2 = []
        for i, rr in enumerate(py_chunks):
            jd = ujobs / f"M3S_{i:04d}"
            jd.mkdir()
            o = jd / f"M3S_{i:04d}.json"
            rows_p = rows_file(f"M3S_{i:04d}", rr)
            nets_p = chunks / f"NETS_{i:04d}.json"
            env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/"),
                   "LANG": "C.UTF-8", "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1",
                   UNTRUSTED_VAR: mark, "AI4R_JOB_DIR": str(pg),
                   **{k: os.environ[k] for k in ("USER", "AI4R_SLOT_DIR", "AI4R_MAX_JOBS", "AI4R_REQ_JOBS",
                                                 "AI4R_TMP_ROOT") if os.environ.get(k)}}
            if sandbox == "bwrap":
                env["TMPDIR"] = "/tmp"
            p2.append(job(f"M3S_{i:04d}", ["worker", "--method", "M3", "--rows", rows_p, "--nets", str(nets_p),
                                           "--candidate-repo", str(cand_repo), "--out", str(o), *common], o, len(rr),
                          env=env, clean_env=True, pgid_dir=str(pg), sandbox=sandbox, rw_dir=str(jd),
                          ro_inputs=[rows_p, str(nets_p), str(nets_p.with_suffix(".npz"))], hide=hide, ro_trees=trees,
                          hide_files=[str(split_path.resolve())], empty_file=str(empty)))
        res2 = _run_phase(p2, workers)
        started = set().union(*(j.get("_started_groups", set()) for j in p2))
        untrusted.update(ran=True, killed=kill_untrusted(pg, mark, started))
        shutil.rmtree(private, ignore_errors=True)
        check("after the candidate phase")
        for r in res2:                              # pin the candidate's outputs (after the kill) before evaluation
            r["sha256"] = {f: sha256_file(f) for f in next(j for j in p2 if j["name"] == r["job"])["outputs"]
                           if r["rc"] == 0 and Path(f).is_file() and not Path(f).is_symlink()}
        collect(res2)
        phase_wall["2_candidate"] = round(time.time() - t2, 2)
        # ---- phase 3: gate evaluation of the candidate's states, in this process (no new process starts)
        t3 = time.time()
        for i, rr in enumerate(py_chunks):
            name = f"M3_{i:04d}"
            src = ujobs / f"M3S_{i:04d}" / f"M3S_{i:04d}.json"
            t0 = time.time()
            big = [f for f in (src, src.with_suffix(".npz")) if f.is_file() and f.stat().st_size > MAX_CANDIDATE_OUTPUT]
            if str(src) in hashes and not big:
                gr, ga = gate_states(rr, src, repo, ldir, HE=HE)
            else:
                gr = [_state_record(r["ts"], "M3", code="CRASH", message="candidate output larger than "
                                    f"{MAX_CANDIDATE_OUTPUT >> 20} MB" if big else "no candidate output (worker failed)")
                      for r in rr]
                ga = {}
            o = chunks / f"{name}.json"
            written = _write_chunk(o, "M3", gr, ga)
            hashes.update(written)
            jres.append({"job": name, "rc": 0, "stderr_tail": "", "wall_s": round(time.time() - t0, 2),
                         "in_process": True})
        phase_wall["3_gates"] = round(time.time() - t3, 2)
    t_jobs = time.time() - t_jobs
    check("before combining")
    # ---- combine
    t_post = time.time()
    recs = {m: {} for m in methods}
    arrs = {m: {} for m in methods}
    host = None
    keymap = {ts_key(t): t for t in tss}
    for m in methods:
        for i, rr in enumerate(oc_chunks if METHODS[m]["engine"] == "octave" else py_chunks):
            name = f"{m}_{i:04d}"
            p = chunks / f"{name}.json"
            if str(p) in hashes:
                d = json.loads(p.read_text(encoding="utf-8"))
                host = host or d.get("host")
                for r in d["records"]:
                    recs[m][r["ts"]] = r
                with np.load(p.with_suffix(".npz"), allow_pickle=False) as Z:
                    for k in Z.files:
                        arrs[m][keymap.get(k, k)] = np.array(Z[k])
            for r in rr:
                if r["ts"] not in recs[m]:
                    jr = next((x for x in jres if x["job"] == name), {})
                    recs[m][r["ts"]] = _state_record(r["ts"], m, code="CRASH", message=f"worker failed rc={jr.get('rc')}: "
                                                     f"{(jr.get('stderr_tail') or '')[-300:]}")
    # A1 classification: M2 first (the reference), then the others against M2
    evaluate_method(recs["M2"], {}, {}, arrs["M2"], "tight")
    for m in methods:
        if m != "M2":
            evaluate_method(recs[m], recs["M2"], arrs["M2"], arrs[m], METHODS[m]["tolerance"])
    per_part = {}
    for p in parts:
        ptss = [t for t in tss if t in set(split["parts"][p])]
        per_part[p] = {m: summarize_method(recs[m], ptss) for m in methods}
        for m in methods:
            if m != "M2":
                per_part[p][m]["linear_solves_paired_vs_M2"] = paired_cost(recs[m], recs["M2"], ptss)
    decisive = parts[0]
    M = per_part[decisive]
    reg = None
    if "reg30" in split["parts"] and a.target in methods and a.target != "M2" and "reg30" in parts:
        reg = reg30_check(recs[a.target], arrs[a.target], arrs["M2"], split["parts"]["reg30"])
    trecs = list(recs.get(a.target, {}).values())
    target_loaded = a.target in methods and bool(trecs) and not all(
        (r.get("flags") or {}).get("candidate_load_error") for r in trecs)
    dec = decide(a.target, M, reg, target_loaded)
    cfiles = candidate_files(cand_repo) if "M3" in methods else {}
    scan = static_scan(cand_repo) if "M3" in methods else {}
    if scan:
        notes.append("candidate source patterns for review: " + ", ".join(f"{k} ({len(v)})" for k, v in scan.items()))
    vr = validation_report(dec, M, G, decisive, out, notes)
    code = {"rqa_final_eval.py": manifest0["scan/rqa_final_eval.py"], "rqa_heat_batch.m": manifest0["scan/rqa_heat_batch.m"],
            "gates": G["file_sha256"], "split": sh, "npz": npz_sha,
            "code_manifest_digest": hashlib.sha256(json.dumps(manifest0, sort_keys=True).encode()).hexdigest(),
            "n_code_files": len(manifest0), "candidate_files": cfiles,
            "candidate_digest": hashlib.sha256(json.dumps(cfiles, sort_keys=True).encode()).hexdigest() if cfiles else None}
    metrics = {
        "schema": SCHEMA_METRICS, "split": {"file": split_path.name, "sha256": sh, "parts": parts,
                                            "decisive_part": decisive, "n_timestamps": len(tss)},
        "inputs": {"npz_sha256": npz_sha, "q_rule": "qs", "wtpv": "v2025", "topology": "DEMO",
                   "dispatch": "fixed Demo dispatch", "identity": "derived/legacy-inject (labelled derived case)"},
        "methods": {m: METHODS[m] for m in methods},
        "a1": {"tight": A1_TIGHT, "default_tolerance": A1_DEFAULT, "a3_rate": A3_RATE, "a5_rel": A5_REL,
               "solve_min_unknowns": SOLVE_MIN_UNKNOWNS},
        "gates": {"file": "cases/gates_v1.yaml", "version": G["version"], "sha256": G["file_sha256"],
                  "state_convention": STATE_CONV},
        "code": code, "candidate_static_scan": scan, "untrusted_phase": untrusted,
        "coordinator": {"not_dumpable": not_dumpable, "jobrun": bool(jobrun), "phase_order": [
            "0 networks", "1 trusted methods", "2 candidate (untrusted)", "3 candidate gates (in-process)"]},
        "results": per_part, "reg30_M3_vs_M2": reg, "decision": dec,
        "environment": {"host": host or platform.node(), "coordinator": platform.node(), "python": platform.python_version(),
                        "numpy": np.__version__, "workers": workers, "jobrun": bool(a.jobrun),
                        "executable": sys.executable, "isolated": bool(sys.flags.isolated),
                        "env_var_names": sorted(os.environ)},
        "timing": {"total_s": round(time.time() - t_start, 2), "jobs_s": round(t_jobs, 2),
                   "build_rows_s": round(t_rows, 2), "postprocess_s": round(time.time() - t_post, 2),
                   "per_phase_job_wall_s": {ph: round(sum(x["wall_s"] for x in jres if x["job"].startswith(ph)), 2)
                                            for ph in ["NETS_", "M3S_"] + [m + "_" for m in methods]},
                   "phase_wall_s": phase_wall,
                   "jobs": [{k: v for k, v in x.items() if k != "sha256"} for x in jres]},
        "notes": notes + ["Agreement between M2 and M3 (and the evaluator) is agreement of implementations of the same "
                          "equations, not independent physical truth (O-05); M0/M1/M2 share no code with M3 but M2 and "
                          "M3 share the iescore network model."],
    }
    outs = {"metrics.json": json.dumps(metrics, indent=1, default=_json_default, sort_keys=True) + "\n",
            "validation_report.json": json.dumps(vr, indent=1, default=_json_default) + "\n"}
    for name, txt in outs.items():
        _write_bytes(out / name, txt.encode("utf-8"))
    (out / "rows.csv").unlink(missing_ok=True)
    write_rows_csv(out / "rows.csv", recs, tss, methods)
    for name in ("metrics.json", "validation_report.json", "rows.csv"):
        print(f"AI4R_SHA256 {sha256_file(out / name)} {out / name}")
    print(json.dumps({"decision": dec["verdict"], "overall": dec["overall"], "n": len(tss),
                      "methods": {m: {k: M[m][k] for k in ("n", "failures", "silent_failures")} | {
                          "wilson95": [round(x, 5) if x is not None else None for x in M[m]["wilson95"]],
                          "wall_median_s": M[m]["wall_s"].get("median"), "ls_mean": M[m]["linear_solves"].get("mean")}
                          for m in methods},
                      "timing_s": metrics["timing"]["total_s"]}, indent=1, default=_json_default))
    return 0


def write_rows_csv(path: Path, recs: dict, tss: list, methods: list) -> None:
    cols = ["ts", "method", "cls", "code", "claims_converged", "finite", "gates_pass", "gates_failed", "iterations",
            "newton_iterations", "linear_solves", "linear_solves_instrumented", "linear_solves_self", "factorizations",
            "small_solves", "reference_solver_calls", "wall_s", "HS1_state", "HS1_reported",
            "dHS1_MW", "dm_th", "dT_K", "cont_kgs", "mix_K", "load_MW", "loop_rel", "ladder", "message"]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for t in tss:
            for m in methods:
                r = recs[m].get(t)
                if r is None:
                    continue
                ag, rs = r.get("agree") or {}, r.get("resid") or {}
                w.writerow([t, m, r.get("cls"), r.get("code"), r.get("claims_converged"), r.get("finite"),
                            r.get("gates_pass"), ";".join(r.get("gates_failed") or []), r.get("iterations"),
                            r.get("newton_iterations"), r.get("linear_solves"), r.get("linear_solves_instrumented"),
                            r.get("linear_solves_self"), r.get("factorizations"), r.get("small_solves"),
                            r.get("reference_solver_calls"),
                            _fmt(r.get("wall_s")), _fmt(r.get("HS1_state")), _fmt(r.get("HS1_reported")),
                            _fmt(ag.get("dHS1_MW")), _fmt(ag.get("dm_th")), _fmt(ag.get("dT_K")),
                            _fmt(rs.get("cont_kgs")), _fmt(rs.get("mix_K")), _fmt(rs.get("load_MW")),
                            _fmt(rs.get("loop_rel")), bool((r.get("flags") or {}).get("outer_fallback")),
                            (r.get("message") or "")[:120]])


def _fmt(x):
    return "" if x is None else f"{float(x):.17g}"


# ============================================================================= combine (A5 across hosts)
def _a5_not_evaluable(mp: dict, vr: dict, why: list) -> None:
    """A5 could not be evaluated: a positive verdict becomes A5_NOT_EVALUABLE (never an unchanged ACCEPT)."""
    if mp["decision"]["verdict"] in POSITIVE:
        mp["decision"].update(verdict="A5_NOT_EVALUABLE", overall="NOT_EVALUABLE",
                              conclusion=VERDICT_CONCLUSION["A5_NOT_EVALUABLE"])
        vr["overall"] = "NOT_EVALUABLE"
        vr["T2"]["status"] = "not_evaluable"
        vr["status"].update(validation_status="NOT_EVALUATED", conclusion="INCONCLUSIVE")
        vr["notes"][0] = "decision: A5_NOT_EVALUABLE"
    vr["notes"].append("A5 cross-host check not evaluable: " + "; ".join(why)[:600])


def cmd_combine(a) -> int:
    P, S = Path(a.primary), Path(a.secondary)
    mp = json.loads((P / "metrics.json").read_text(encoding="utf-8"))
    vr = json.loads((P / "validation_report.json").read_text(encoding="utf-8"))
    ms = None
    why = []
    try:
        ms = json.loads((S / "metrics.json").read_text(encoding="utf-8"))
        if not (S / "rows.csv").is_file():
            why.append("secondary rows.csv missing")
    except (OSError, ValueError) as e:
        why.append(f"secondary host results missing or unreadable ({type(e).__name__})")

    def fails(d: Path) -> dict:
        out = {}
        with open(d / "rows.csv", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                out.setdefault(r["method"], {})[r["ts"]] = "OK" if r["cls"] == "OK" else "FAIL"
        return out
    tgt = mp["decision"]["target"]
    required = sorted({*A5_METHODS, tgt} & set(mp.get("methods") or {}) | {"M2", tgt})
    a5 = {"available": ms is not None and not why, "methods_judged": required,
          "note": "A5 is judged on M1, M2 and the target; M0 (round-off chaotic sub-classes across hosts, ts_scan "
                  "53/200 flips) and the diagnostic M2p are reported only"}
    diff = {}
    if ms is not None and not why:
        fp, fs = fails(P), fails(S)
        n = int(mp["split"]["n_timestamps"])
        if mp["split"]["sha256"] != ms["split"]["sha256"]:
            why.append("the hosts evaluated different split files")
        for k in ("rqa_final_eval.py", "rqa_heat_batch.m", "gates", "npz", "code_manifest_digest", "candidate_digest"):
            if (mp.get("code") or {}).get(k) != (ms.get("code") or {}).get(k):
                why.append(f"the hosts evaluated different code or inputs ({k})")
        if ms["decision"].get("target") != tgt:
            why.append("different targets")
        for m in sorted(set(fp) | set(fs)):
            common = set(fp.get(m, {})) & set(fs.get(m, {}))
            d = sorted(t for t in common if fp[m][t] != fs[m][t])
            diff[m] = {"n_common": len(common), "n_primary": len(fp.get(m, {})), "n_secondary": len(fs.get(m, {})),
                       "n_disagree": len(d), "examples": d[:5], "judged": m in required}
        for m in required:
            dm = diff.get(m)
            if dm is None or dm["n_common"] < n or dm["n_primary"] != n or dm["n_secondary"] != n:
                why.append(f"{m}: rows missing on a host ({dm and dm['n_primary']}/{dm and dm['n_secondary']} of {n})")
        a5.update(split_agreement=diff, hosts=[mp["environment"]["host"], ms["environment"]["host"]],
                  same_split_sha256=mp["split"]["sha256"] == ms["split"]["sha256"])
    if why:
        a5["pass"] = None
        a5["not_evaluable"] = why
        _a5_not_evaluable(mp, vr, why)
        vr["T2"]["checks"].append({"gate_id": "T2-RQA-A5-CROSS-HOST", "check": "A5 not evaluable: " + why[0][:150],
                                   "network": "heat", "kind": "abs", "value": float(len(why)), "threshold": 0.0,
                                   "pass": False})
        vr["T2"]["n_gated"] += 1
        vr["T2"]["n_failed"] += 1
        if vr["T2"]["status"] == "pass":
            vr["T2"]["status"] = "fail"
    else:
        n_bad = sum(v["n_disagree"] for k, v in diff.items() if k in required)
        ok = n_bad == 0
        a5["pass"] = ok
        if not ok and mp["decision"]["verdict"] in POSITIVE:
            mp["decision"].update(verdict="CANDIDATE_NOT_REPRODUCIBLE", overall="REJECT_REGRESSION",
                                  conclusion=VERDICT_CONCLUSION["CANDIDATE_NOT_REPRODUCIBLE"])
            vr["overall"] = "REJECT_REGRESSION"
            vr["status"].update(validation_status="FAIL_REGRESSION", conclusion="INCONCLUSIVE")
            vr["notes"][0] = "decision: CANDIDATE_NOT_REPRODUCIBLE"
        vr["T2"]["checks"].append({"gate_id": "T2-RQA-A5-CROSS-HOST", "check": f"solved/failed split {a5['hosts']} "
                                   f"({', '.join(required)})", "network": "heat", "kind": "abs",
                                   "value": float(n_bad), "threshold": 0.0, "pass": ok})
        vr["T2"]["n_gated"] += 1
        vr["T2"]["n_failed"] += 0 if ok else 1
        if not ok and vr["T2"]["status"] == "pass":
            vr["T2"]["status"] = "fail"
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    mp["a5_cross_host"] = a5
    for name, doc in (("metrics.json", json.dumps(mp, indent=1, sort_keys=True) + "\n"),
                      ("validation_report.json", json.dumps(vr, indent=1) + "\n")):
        h = _write_bytes(out / name, doc.encode("utf-8"))
        print(f"AI4R_SHA256 {h} {(out / name).resolve()}")
    print(json.dumps({"decision": mp["decision"]["verdict"], "overall": vr["overall"], "a5": a5.get("pass")}))
    return 0


# ============================================================================= CLI
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="rqa_final_eval.py", description="RQ-A deterministic evaluation (M0-M3).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--split", required=True)
    p.add_argument("--parts", default="holdout")
    p.add_argument("--methods", default="M0,M1,M2,M2p,M3")
    p.add_argument("--target", default="M3")
    p.add_argument("--expect-sha256")
    p.add_argument("--npz")
    p.add_argument("--repo")
    p.add_argument("--legacy-dir")
    p.add_argument("--candidate-repo")
    p.add_argument("--gates")
    p.add_argument("--out", required=True)
    p.add_argument("--workers", type=int, default=0)
    p.add_argument("--jobrun", default=os.environ.get("AI4R_JOBRUN"))
    p.add_argument("--untrusted-sandbox", choices=("auto", "bwrap", "none"), default="auto",
                   help="sandbox of the candidate's jobs: bwrap (required: refuse to run without it), auto (bwrap "
                        "when usable), none")
    p.add_argument("--chunk-octave", type=int, default=25)
    p.add_argument("--chunk-python", type=int, default=100)
    p.add_argument("--row-timeout", type=float, default=120.0)
    p.add_argument("--octave", default=os.environ.get("AI4R_OCTAVE", "octave"))
    p.add_argument("--limit", type=int, default=0)
    p = sub.add_parser("worker")
    p.add_argument("--method", required=True, choices=sorted(METHODS) + ["NETS"])
    p.add_argument("--rows", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--nets")
    p.add_argument("--repo")
    p.add_argument("--legacy-dir")
    p.add_argument("--candidate-repo")
    p.add_argument("--gates")
    p.add_argument("--row-timeout", type=float, default=120.0)
    p.add_argument("--octave", default="octave")
    p = sub.add_parser("gates")
    p.add_argument("--rows", required=True)
    p.add_argument("--states", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--repo")
    p.add_argument("--legacy-dir")
    p.add_argument("--gates")
    p = sub.add_parser("combine")
    p.add_argument("--primary", required=True)
    p.add_argument("--secondary", required=True)
    p.add_argument("--out", required=True)
    return ap


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    if a.cmd != "combine" and np is None:
        raise SystemExit("numpy is required for run/worker/gates")
    return {"run": cmd_run, "worker": cmd_worker, "gates": cmd_gates, "combine": cmd_combine}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
