"""Shared layout and helpers of the 2019 full-year cross-validation (ref-v1 vs iescore) and dataset v1.

One solved state is stored as a fixed set of arrays (LAYOUT). Both engine drivers (xval_ref_dump.m through
xval_ref_run.py, and xval_ies_run.py) write exactly these fields, one row per timestamp, so the comparison and the
dataset builder never need engine-specific code. Units are the legacy native units of the Demo:
MW, Mvar, p.u., deg, m3/h, kPa (gauge as reported), t/h, degC.

Conventions (identical for both engines; checked by the comparison):
  * heat/cold pipe flow m is signed in the INPUT pipe orientation (Hdata/Cdata fn -> tn); m < 0 = reversed;
  * heat node temperatures are NaN at MH1-pruned (stagnant, source-free zero-demand) nodes: undefined, not 0;
  * HS1_exact = enthalpy-exact heat-slack power (incl. the supply loss of the pipe that enters node 1, DI-11);
    HS1_nodal = sign-restored nodal formula cp*q*(Ts-Tr) at the slack (MAIN.m:391 with restored orientation);
  * heat losses per pipe from pipe-end temperatures, supply and return parts (DI-09); the cold network is signed
    like the evaluator's cooling mode (cold_exch > 0 = cooling lost to the -5 degC ground, < 0 = gained);
  * gas pressure is reported gauge in both profiles (legacy: the 300 kPa slack used directly in the p^2 law, DI-21).
Standard library + numpy only (scipy for .mat input).
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
NB, NG, NBR = 111, 26, 111           # electric buses, generator rows, Demo branches (E112 open, not stored)
NGN, NGP = 100, 103                  # gas nodes, pipes
NHN, NHP = 104, 104                  # heat nodes, pipes
NCN, NCP = 9, 8                      # cold nodes, pipes

# name: (carrier, element kind, size, unit, description)
LAYOUT = {
    "e_Vm": ("electric", "bus", NB, "p.u.", "bus voltage magnitude"),
    "e_Va": ("electric", "bus", NB, "deg", "bus voltage angle"),
    "e_Pg": ("electric", "gen", NG, "MW", "generator-row active power (MATPOWER gen order; co-located devices summed)"),
    "e_Qg": ("electric", "gen", NG, "Mvar", "generator-row reactive power"),
    "e_Pf": ("electric", "branch", NBR, "MW", "branch active power at the from end"),
    "e_Qf": ("electric", "branch", NBR, "Mvar", "branch reactive power at the from end"),
    "e_Pt": ("electric", "branch", NBR, "MW", "branch active power at the to end"),
    "e_Qt": ("electric", "branch", NBR, "Mvar", "branch reactive power at the to end"),
    "g_P": ("gas", "node", NGN, "kPa", "node pressure (gauge as reported)"),
    "g_f": ("gas", "pipe", NGP, "m3/h", "pipe flow (input orientation)"),
    "h_m": ("heat", "pipe", NHP, "t/h", "pipe mass flow, signed in the input orientation"),
    "h_Ts": ("heat", "node", NHN, "degC", "supply temperature (NaN = MH1 stagnant node)"),
    "h_Tr": ("heat", "node", NHN, "degC", "return temperature (NaN = MH1 stagnant node)"),
    "h_loss_s": ("heat", "pipe", NHP, "MW", "supply-pipe heat loss from pipe-end temperatures"),
    "h_loss_r": ("heat", "pipe", NHP, "MW", "return-pipe heat loss from pipe-end temperatures"),
    "c_m": ("cold", "pipe", NCP, "t/h", "pipe mass flow, signed in the input orientation"),
    "c_Ts": ("cold", "node", NCN, "degC", "supply temperature"),
    "c_Tr": ("cold", "node", NCN, "degC", "return temperature"),
    "c_exch": ("cold", "pipe", NCP, "MW", "exchange with the ground, signed (> 0 cooling lost, < 0 gained)"),
    "DS_P": ("electric", "scalar", 1, "MW", "distribution-substation (slack) active power"),
    "DS_Q": ("electric", "scalar", 1, "Mvar", "distribution-substation (slack) reactive power"),
    "GS1": ("gas", "scalar", 1, "m3/h", "gas slack supply"),
    "P2G_G": ("gas", "scalar", 1, "m3/h", "P2G gas injection"),
    "HS1_exact": ("heat", "scalar", 1, "MW", "heat-slack power, enthalpy-exact (DI-11)"),
    "HS1_nodal": ("heat", "scalar", 1, "MW", "heat-slack power, sign-restored nodal formula"),
    "CCHP_C": ("cold", "scalar", 1, "MW", "CCHP cooling = cold-network slack"),
    "CCHP_E": ("coupling", "scalar", 1, "MW", "CCHP electric output"),
    "CCHP_G": ("coupling", "scalar", 1, "m3/h", "CCHP gas use"),
    "CCHP_QT": ("coupling", "scalar", 1, "MW", "CCHP fuel heat"),
    "e_loss": ("electric", "scalar", 1, "MW", "network active losses (sum of Pf + Pt)"),
    "h_loss": ("heat", "scalar", 1, "MW", "heat-network losses to ambient (supply + return)"),
    "c_exch_tot": ("cold", "scalar", 1, "MW", "cold-network ground exchange (signed)"),
}
# diagnostics written next to the state (not compared as physics)
DIAG = {
    "status": "0 converged, 1 failed, 2 crash/exception, 3 not run",
    "valid": "0 VALID (dispatch-admissible), 1 DISPATCH_INVALID, -1 not converged. DISPATCH_INVALID: ref-v1 HS1 < 0 or net "
             "injection at a heat/cold load node; iescore heat slack < 0 or cold slack < 0 (identical on every 2019 timestamp)",
    "n_pruned": "MH1-pruned heat nodes",
    "n_rev_h": "heat pipes with reversed flow (m < 0 in the input orientation)",
    "it_h": "heat iterations (ref-v1: fixed-point iterations; iescore: outer iterations)",
    "it_g": "gas iterations",
    "it_c": "cold iterations",
    "wall_s": "engine wall time of the row (s)",
    "ladder": "iescore heat relaxation-ladder level (0 = requested strategy); ref-v1: NREL omega_min < 0.5 -> 1",
}
SCALARS = [k for k, v in LAYOUT.items() if v[1] == "scalar"]
VECTORS = [k for k, v in LAYOUT.items() if v[1] != "scalar"]


def empty(n: int) -> dict:
    out = {k: np.full((n, v[2]) if v[1] != "scalar" else (n,), np.nan) for k, v in LAYOUT.items()}
    for k in DIAG:
        out[k] = np.full(n, np.nan)
    out["status"][:] = 3
    return out


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text_lf(path) -> str:
    """sha256 of a text file with CRLF normalised (same rule as ref_v1_engine.m's engine hash)."""
    return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def code_hashes() -> dict:
    """Provenance of the engine and script files in the repository copy at call time (relative paths, LF-normalised
    sha256). An engine driver records this when it runs, so it names the code of THAT run; a later step (the dataset
    build) records its own files with loaded_code_hashes()."""
    files = sorted(list((REPO / "iescore" / "iescore").glob("*.py")) + list((REPO / "adapters/octave/ref_v1").glob("*.m"))
                   + list((REPO / "scan" / "xval_2019").glob("*.py")) + list((REPO / "scan" / "xval_2019").glob("*.m")))
    return {f.relative_to(REPO).as_posix(): sha256_text_lf(f) for f in files}


def files_sha256(paths) -> dict:
    """{repository-relative path: LF-normalised sha256} of the given files (paths outside the repository by name)."""
    out = {}
    for f in paths:
        f = Path(f).resolve()
        try:
            key = f.relative_to(REPO).as_posix()
        except ValueError:
            key = f.name
        out[key] = sha256_text_lf(f)
    return dict(sorted(out.items()))


def loaded_code_hashes(*extra) -> dict:
    """sha256 of the code that is actually executing: every imported module whose file lies in this repository copy
    (the running script, xval_common, the iescore modules it imported, ...), plus `extra` files (e.g. the gates
    YAML read at run time). Call it at the end of a step, after the imports of that step have happened."""
    import sys as _sys
    files = set()
    for mod in list(_sys.modules.values()):
        f = getattr(mod, "__file__", None)
        if not f or not str(f).endswith(".py"):
            continue
        try:
            Path(f).resolve().relative_to(REPO)
        except ValueError:
            continue
        files.add(Path(f).resolve())
    main = getattr(_sys.modules.get("__main__"), "__file__", None)
    if main:
        files.add(Path(main).resolve())
    files.update(Path(x).resolve() for x in extra)
    return files_sha256(sorted(files))


def demo_hashes() -> dict:
    d = Path(os.environ.get("IES134_DEMO_DIR") or REPO / "legacy" / "demo_mef")
    return {f.name: sha256_file(f) for f in sorted(d.glob("*.m"))}


def env_record() -> dict:
    import scipy
    return {"python": platform.python_version(), "numpy": np.__version__, "scipy": scipy.__version__,
            "platform": platform.platform(), "machine": platform.machine(),
            "blas_threads": {v: os.environ.get(v) for v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")}}


def load_year_npz(path) -> dict:
    with np.load(path) as D:
        return {k: np.array(D[k]) for k in D.files}


def year_rows(D: dict, wtpv: str) -> dict:
    """Input rows of every timestamp, exactly as scan/ref_year_inputs.py and iescore.ies134.dataset_inputs build
    them (Q by rule qs is added by the caller from the Demo bus table)."""
    v = {"v2025": "25", "2025": "25", "v2026": "26", "2026": "26"}[str(wtpv)]
    return {"P": np.asarray(D["P"], float), "H": np.asarray(D["H"], float), "G": np.asarray(D["G"], float),
            "C": np.asarray(D["C"], float), "WT": np.asarray(D["WT" + v], float), "PV": np.asarray(D["PV" + v], float),
            "ts": np.array([str(t)[:16] for t in D["ts"]])}


def rows_digest(rows: dict, r: int) -> str:
    """16-hex sha256 of the seven input rows of timestamp r (P, Q, H, G, C, WT, PV, float64 LE, -0.0 -> 0.0)."""
    h = hashlib.sha256()
    for k in ("P", "Q", "H", "G", "C", "WT", "PV"):
        a = np.asarray(rows[k][r], dtype=np.float64).ravel() + 0.0
        h.update(k.encode() + b":" + a.astype("<f8").tobytes())
    return h.hexdigest()[:16]


def save_npz(path, arrays: dict, meta: dict):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp.npz")
    np.savez_compressed(tmp, meta_json=np.array(json.dumps(meta, default=str)), **arrays)
    os.replace(tmp, path)


def load_npz(path) -> tuple:
    with np.load(path, allow_pickle=False) as D:
        arr = {k: np.array(D[k]) for k in D.files if k != "meta_json"}
        meta = json.loads(str(D["meta_json"])) if "meta_json" in D.files else {}
    return arr, meta


def single_thread_blas():
    for v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ.setdefault(v, "1")
