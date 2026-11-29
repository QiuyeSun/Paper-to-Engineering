"""IES-134 benchmark: build a :class:`MultiEnergyCase` from the legacy Demo data files.

Sources (read-only, never modified): ``legacy/demo_mef/{Edata,Gdata,Hdata,Cdata,EB_GB_TS_EC,WT_PV_ES_P2G}.m`` for
the networks, device tables and the four embedded time rows, and ``*_text.m`` for the global labels
(N1-N134, E1-E111, G1-G103, H1-H104, C1-C8).  Constants are those of MAIN.m (checked by the tests).

Input selection:
  * ``abc=k`` (1..4): the k-th embedded row of every time series, exactly as MAIN.m with ``abc=k``.  Rows are
    2019-02-06 14:00/14:15/14:30/14:45 of the 2025-08-08 workbooks at 3 decimals; Q has no data source
    and cold rows 2-4 do not come from any dataset (case_identity.md sec. 2-3);
  * dataset injection: full-precision workbook rows (``inputs_year.npz`` or arrays) with a declared Q rule
    ('qs': Q = P Qd/Pd of the static Edata table, 'q1': Q = P timeloadQ(1)/timeloadP(1); 0 where the
    reference P is 0, i.e. N108) and WT/PV version v2025 or v2026.  This is the derived entry
    DERIVED-LEGACY-INJECT with the fixed Demo dispatch;
  * topology: DEMO (E107 N79-N131, E108 N21-N132, E109 N20-N133 as received), HYBRID (Demo E107 + Table B1
    E108 N20-N132 / E109 N21-N133), CFG (E107 N22-N131 + Table B1 E108/E109), E107CFG (E107 N22 + Demo
    E108/E109).  E112 (N37-N35, r = x = 2 p.u.) is normally open and is carried as an out-of-service branch.
Identity (iescore.identity, :func:`_assign_base`): the base is chosen from the CONTENT of the input rows, never
from a stored label -- 'legacy/asis/abcK' only for rows equal to the as-received row K, the dataset-injection
base ``derived/legacy-inject/<ts>/<wtpv>/<q>@<digest of the rows>`` for dataset rows, no base
('unregistered/IES134-arrays+<hash>') for bare arrays.  Any other topology or control, and any later edit of
powers, set points, devices, topology or control, makes the case derived at solve time.

The Demo files are located by $IES134_DEMO_DIR, else <repo>/legacy/demo_mef (shared convention) and read in
place; nothing is copied.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional

import numpy as np

from . import identity, mparse
from .pathutil import public_path, repo_path
from .electric import BR_STATUS, F_BUS, GEN_BUS, PD, PG, QD, ElectricNet
from .gas import GasNet
from .system import CCHP, EB, EC, GB, P2G, TS, Control, Devices, MultiEnergyCase
from .thermal import ThermalNet

DEMO_FILES = ["Cdata.m", "EB_GB_TS_EC.m", "Edata.m", "Gdata.m", "Hdata.m", "MAIN.m", "WT_PV_ES_P2G.m",
              "c_text.m", "e_text.m", "g_text.m", "h_text.m"]

# MAIN.m constants [F MAIN.m line]
CONST = {
    "cp": 4.186,                      # 14, 116
    "rho_C": 1000.0, "K_C": 0.5, "alpha_C": 0.3, "Ta": -5.0, "Ts_C": 7.0, "To_C": 12.0,   # 13-28
    "rho_H": 943.0, "K_H": 0.5, "alpha_H": 0.3, "Ts_H": 120.0, "To_H": 70.0,                # 115-133
    "COP_C": 1.2, "eta_H_CCHP": 0.9, "eta_Q": 0.5, "eta_cchp_E": 0.4, "LHV_G": 9.97,       # 416-429
    "eta_P2G": 0.56,                                                                        # 465
    "P_GS": 300.0, "rouG": 0.71465, "uG": 1.5e-5, "K_G": 0.15, "T0": 273.15, "TG": 285.15,  # 478-483
}
# electric boiler capacities (MW electric), IES134 configuration workbook sheet 耦合设备配置 (EB1 N103, EB2 N122);
# used only by the derived DC-EBM controls [F ies134_vsi report sec. 2.6]
EB_CAP_MW = (2.8, 1.4)
ROW_KEYS = ("P", "Q", "H", "G", "C", "WT", "PV")
ROW_WIDTH = {"P": 58, "Q": 58, "H": 52, "G": 50, "C": 4, "WT": 5, "PV": 15}
# branch rows (0-based) and from-bus local indices per topology label; local bus k <= 28 is N k, 55 is N79
TOPOLOGY = {
    "DEMO": {106: 55, 107: 21, 108: 20},
    "HYBRID": {106: 55, 107: 20, 108: 21},
    "CFG": {106: 22, 107: 20, 108: 21},
    "E107CFG": {106: 22, 107: 21, 108: 20},
}
E112 = (35, 34, 2.0, 2.0)    # local N37 -> N35, r, x (normally open)


DEMO_ENV = "IES134_DEMO_DIR"                 # the shared project convention: the only variable honoured by default
DEMO_FALLBACKS_ENV = "IES134_DEMO_FALLBACKS"  # explicit opt-in for other Demo copies (same switch as ies134.config)
OLD_ALIAS_ENV = "AI4R_LEGACY_DIR"             # deprecated alias: honoured only behind the opt-in, after legacy/demo_mef
LEGACY_ENV = (DEMO_ENV,)                      # variables honoured without an opt-in


def demo_fallbacks_enabled() -> bool:
    """$IES134_DEMO_FALLBACKS in 1/true/yes/on (the opt-in of ies134.config.demo_fallbacks_enabled)."""
    return os.environ.get(DEMO_FALLBACKS_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def default_legacy_dir() -> Path:
    """The original Demo directory: $IES134_DEMO_DIR (when set, the only candidate), else <repo>/legacy/demo_mef.

    This is the shared convention of ies134.config and ies134.refv1, so all engines read the same copy.  The older
    alias $AI4R_LEGACY_DIR is deprecated: it is used only with the explicit opt-in IES134_DEMO_FALLBACKS=1 and only
    when legacy/demo_mef is absent (with a DeprecationWarning); without the opt-in it is ignored.
    The files are read in place and never copied.  If legacy/ has been removed (public release without the
    Demo), a FileNotFoundError says so; generic JSON cases do not need it."""
    env = os.environ.get(DEMO_ENV)
    if env:
        if not (Path(env) / "Edata.m").exists():
            raise FileNotFoundError(f"${DEMO_ENV}={env} does not contain the legacy Demo files (Edata.m ...)")
        return Path(env)
    cand = repo_path("legacy", "demo_mef")              # the validated checkout (pathutil.repo_root), never a guess
    if cand is not None and (cand / "Edata.m").exists():
        return cand
    old = os.environ.get(OLD_ALIAS_ENV)
    if old and demo_fallbacks_enabled():
        import warnings
        warnings.warn(f"${OLD_ALIAS_ENV} is deprecated; set {DEMO_ENV} instead (used only because "
                      f"{DEMO_FALLBACKS_ENV}=1)", DeprecationWarning, stacklevel=2)
        if not (Path(old) / "Edata.m").exists():
            raise FileNotFoundError(f"${OLD_ALIAS_ENV}={old} does not contain the legacy Demo files (Edata.m ...)")
        return Path(old)
    hint = (f"; ${OLD_ALIAS_ENV} is ignored without {DEMO_FALLBACKS_ENV}=1 (deprecated alias)" if old else "")
    raise FileNotFoundError("legacy Demo directory not found (legacy/demo_mef is not part of every distribution); "
                            f"set {DEMO_ENV} or pass legacy_dir" + hint)


def legacy_available(legacy_dir=None) -> bool:
    try:
        d = Path(legacy_dir) if legacy_dir else default_legacy_dir()
    except FileNotFoundError:
        return False
    return all((d / f).exists() for f in DEMO_FILES if f != "MAIN.m")


def load_legacy(legacy_dir=None) -> dict:
    """Parse every matrix and label block of the legacy Demo data files."""
    d = Path(legacy_dir) if legacy_dir else default_legacy_dir()
    T = {f: mparse.read_text(d / f) for f in DEMO_FILES if f.endswith(".m") and f != "MAIN.m"}
    pm = mparse.parse_matrix
    raw = {
        "dir": str(d),
        "baseMVA": mparse.parse_scalar(T["Edata.m"], "mpc.baseMVA"),
        "bus": pm(T["Edata.m"], "mpc.bus"), "gen": pm(T["Edata.m"], "mpc.gen"),
        "branch": pm(T["Edata.m"], "mpc.branch"),
        "timeloadP": pm(T["Edata.m"], "mpc.timeloadP"), "timeloadQ": pm(T["Edata.m"], "mpc.timeloadQ"),
        "nodeH": pm(T["Hdata.m"], "nodeH"), "pipeH": pm(T["Hdata.m"], "pipeH"), "time_hload": pm(T["Hdata.m"], "time_hload"),
        "nodeG": pm(T["Gdata.m"], "nodeG"), "pipeG": pm(T["Gdata.m"], "pipeG"), "time_gload": pm(T["Gdata.m"], "time_gload"),
        "nodeC": pm(T["Cdata.m"], "nodeC"), "pipeC": pm(T["Cdata.m"], "pipeC"), "time_cload": pm(T["Cdata.m"], "time_cload"),
        "EB": pm(T["EB_GB_TS_EC.m"], "EB"), "GB": pm(T["EB_GB_TS_EC.m"], "GB"),
        "TS": pm(T["EB_GB_TS_EC.m"], "TS"), "EC": pm(T["EB_GB_TS_EC.m"], "EC"),
        "WT": pm(T["WT_PV_ES_P2G.m"], "WT"), "Time_WT": pm(T["WT_PV_ES_P2G.m"], "Time_WT"),
        "PV": pm(T["WT_PV_ES_P2G.m"], "PV"), "Time_PV": pm(T["WT_PV_ES_P2G.m"], "Time_PV"),
        "ES": pm(T["WT_PV_ES_P2G.m"], "ES"), "P2G": pm(T["WT_PV_ES_P2G.m"], "P2G"),
    }
    lb = mparse.parse_label_block
    raw["labels"] = {
        "ebus": lb(d / "e_text.m", "Ebus_num_text"), "ebranch": lb(d / "e_text.m", "Ebranch_num_text"),
        "gnode": lb(d / "g_text.m", "Gnode_text"), "gpipe": lb(d / "g_text.m", "gpipe_tex"),
        "hnode": lb(d / "h_text.m", "Hnode_text"), "hpipe": lb(d / "h_text.m", "Hpipe_text"),
        "cnode": lb(d / "c_text.m", "Cnode_text"), "cpipe": lb(d / "c_text.m", "Cpipe_text"),
    }
    return raw


# ----------------------------------------------------------------------------------- inputs
ROW_COMPONENT = {"P": "electric.bus", "Q": "electric.bus", "WT": "electric.gen", "PV": "electric.gen", "H": "heat.phi",
                 "C": "cold.phi", "G": "gas.nodes"}
INJECT_FAMILY = "derived/legacy-inject"
UNREGISTERED_ARRAYS = "IES134-arrays"


def _canon_row(a) -> bytes:
    """Canonical bytes of one input row (float64 little endian, -0.0 -> 0.0, one NaN pattern)."""
    a = np.asarray(a, dtype=np.float64).ravel()
    a = np.where(np.isnan(a), np.nan, a) + 0.0
    return np.ascontiguousarray(a).astype("<f8").tobytes()


def rows_digest(inp: dict) -> dict:
    """sha256 (16 hex) per input row.  Stored when the rows are created; later edits of the arrays are then
    reported as ``edited_input_rows`` (information only: the identity is computed from the row content)."""
    import hashlib
    return {k: hashlib.sha256(_canon_row(inp[k])).hexdigest()[:16] for k in ROW_KEYS}


def rows_sha(inp: dict, n: int = 12) -> str:
    """Short content digest of all seven input rows (part of a dataset-injection base identity)."""
    import hashlib
    h = hashlib.sha256()
    for k in ROW_KEYS:
        b = _canon_row(inp[k])
        h.update(f"{k}:{len(b) // 8}:".encode())
        h.update(b)
    return h.hexdigest()[:n]


def _abc_rows(raw: dict, abc: int) -> dict:
    k = int(abc) - 1
    if not 0 <= k < raw["timeloadP"].shape[0]:
        raise ValueError(f"abc must be 1..{raw['timeloadP'].shape[0]}")
    return {"P": raw["timeloadP"][k].copy(), "Q": raw["timeloadQ"][k].copy(), "H": raw["time_hload"][k].copy(),
            "G": raw["time_gload"][k].copy(), "C": raw["time_cload"][k].copy(), "WT": raw["Time_WT"][k].copy(),
            "PV": raw["Time_PV"][k].copy()}


def match_abc_row(raw: dict, inputs: dict) -> Optional[int]:
    """The abc row (1-based) whose as-received rows equal ``inputs`` bit for bit (every row source 'row'), else
    None.  This, not a stored label, decides whether a case can carry a 'legacy/asis/abcK' identity."""
    mine = {k: _canon_row(inputs[k]) for k in ROW_KEYS}
    for j in range(raw["timeloadP"].shape[0]):
        ref = _abc_rows(raw, j + 1)
        if all(mine[k] == _canon_row(ref[k]) for k in ROW_KEYS):
            return j + 1
    return None


def abc_inputs(raw: dict, abc: int = 1, q_source: str = "row", cold_source: str = "row",
               wt_source: str = "row") -> dict:
    """Input rows of MAIN.m with ``abc``; the *_source switches select the static tables instead (derived)."""
    inp = _abc_rows(raw, abc)
    if q_source != "row":
        inp["Q"] = raw["bus"][51:109, QD].copy()
    if cold_source != "row":
        inp["C"] = raw["nodeC"][5:9, 2].copy()
    if wt_source != "row":
        inp["WT"] = raw["WT"][:, 1].copy()
    derived = [s for s, v in (("q_source", q_source), ("cold_source", cold_source), ("wt_source", wt_source)) if v != "row"]
    inp["_meta"] = {"input": f"abc={abc}", "q_rule": "demo_timeloadQ_row" if q_source == "row" else "static_Qd",
                    "cold_rule": "demo_time_cload_row" if cold_source == "row" else "static_Cdata",
                    "wtpv": "demo_row_v2025_3dp" if wt_source == "row" else "demo_static_WT_2dp",
                    "derived_inputs": derived}
    inp["_meta"]["row_digests"] = rows_digest(inp)
    return inp


def q_ratio(raw: dict, rule: str) -> np.ndarray:
    """Q/P ratio per load bus (52..109) for the dataset Q rules (assumption A-Q)."""
    if rule == "qs":
        Pd, Qd = raw["bus"][51:109, PD], raw["bus"][51:109, QD]
    elif rule == "q1":
        Pd, Qd = raw["timeloadP"][0], raw["timeloadQ"][0]
    else:
        raise ValueError("q_rule must be 'qs' or 'q1'")
    return np.where(Pd != 0, Qd / np.where(Pd != 0, Pd, 1.0), 0.0)


def _token(s, default: str) -> str:
    t = re.sub(r"[^A-Za-z0-9_.:-]+", "_", str(s) if s is not None else "").strip("_")
    return t or default


def dataset_inputs(raw: dict, P, H, G, C, WT, PV, q_rule: str = "qs", label: str = "arrays",
                   wtpv: str = "unspecified", timestamp: Optional[str] = None) -> dict:
    """Full-precision dataset rows (one timestamp) -> input dict; Q from the declared rule.

    Family derived/legacy-inject (fixed Demo dispatch).  The base identity is computed by :func:`build_case`
    from the row content: ``derived/legacy-inject/<timestamp or label>/<wtpv>/<q_rule>@<rows_sha>``; the
    timestamp, wtpv and q_rule are descriptive, the 12-hex digest of the rows identifies the operating point
    (a scaled or edited row gets another digest, a Q row that does not follow the declared rule is named
    'q-custom')."""
    P = np.asarray(P, float)
    inp = {"P": P.copy(), "Q": P * q_ratio(raw, q_rule), "H": np.asarray(H, float).copy(),
           "G": np.asarray(G, float).copy(), "C": np.asarray(C, float).copy(), "WT": np.asarray(WT, float).copy(),
           "PV": np.asarray(PV, float).copy()}
    if timestamp is None:
        mt = re.search(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})", label)
        timestamp = f"{mt.group(1)} {mt.group(2)}" if mt else None
    point = timestamp.replace(" ", "T") if timestamp else _token(label, "arrays")
    inp["_meta"] = {"input": label, "q_rule": q_rule, "cold_rule": "workbook_full_precision", "wtpv": wtpv,
                    "derived_inputs": ["DERIVED-LEGACY-INJECT"], "family": INJECT_FAMILY, "point": point}
    inp["_meta"]["row_digests"] = rows_digest(inp)
    return inp


def inject_base_identity(raw: dict, inputs: dict, meta: Optional[dict] = None) -> str:
    """``derived/legacy-inject/<point>/<wtpv>/<q label>@<rows_sha>`` computed from the rows (see dataset_inputs)."""
    meta = meta or {}
    q_rule = str(meta.get("q_rule", "qs"))
    try:
        consistent = _canon_row(inputs["Q"]) == _canon_row(np.asarray(inputs["P"], float) * q_ratio(raw, q_rule))
    except ValueError:
        consistent = False
    q_label = _token(q_rule, "qs") if consistent else "q-custom"
    point = _token(meta.get("point") or meta.get("input"), "arrays")
    return f"{INJECT_FAMILY}/{point}/{_token(meta.get('wtpv'), 'unspecified')}/{q_label}@{rows_sha(inputs)}"


def npz_inputs(raw: dict, npz_path, timestamp: str, wtpv: str = "v2025", q_rule: str = "qs") -> dict:
    """One timestamp of ``inputs_year.npz`` (keys ts, P, H, G, C, WT25, PV25, WT26, PV26)."""
    ts = timestamp.replace("T", " ")[:16]
    v = {"v2025": "25", "2025": "25", "v2026": "26", "2026": "26"}[str(wtpv)]
    with np.load(npz_path) as D:                    # closed again at once (Windows keeps open files locked)
        stamps = [str(x)[:16] for x in D["ts"]]
        try:
            r = stamps.index(ts)
        except ValueError:
            raise KeyError(f"timestamp {timestamp!r} not in {npz_path}") from None
        row = {k: np.array(D[k][r]) for k in ("P", "H", "G", "C", "WT" + v, "PV" + v)}
    return dataset_inputs(raw, row["P"], row["H"], row["G"], row["C"], row["WT" + v], row["PV" + v],
                          q_rule=q_rule, label=f"dataset {ts} (row {r})", wtpv=f"v20{v}", timestamp=ts)


# ----------------------------------------------------------------------------------- case
def build_case(inputs: Optional[dict] = None, abc: int = 1, topology: str = "DEMO", legacy_dir=None,
               raw: Optional[dict] = None, control: Optional[Control] = None, include_e112: bool = True,
               _base: bool = False) -> MultiEnergyCase:
    """Assemble the IES134 multi-energy case (networks + device tables) for one operating point.

    ``case.meta['base_identity']`` / ``['base_fingerprint']`` record the base case; the identity of a solved
    case is computed from its content (:func:`iescore.identity.case_identity`)."""
    raw = raw or load_legacy(legacy_dir)
    inputs = inputs if inputs is not None else abc_inputs(raw, abc)
    for key in ROW_KEYS:
        if np.asarray(inputs[key]).size != ROW_WIDTH[key]:
            raise ValueError(f"input row {key} has {np.asarray(inputs[key]).size} values, expected {ROW_WIDTH[key]}")
    if topology not in TOPOLOGY:
        raise ValueError(f"topology must be one of {sorted(TOPOLOGY)}")
    L = raw["labels"]
    c = CONST
    # electric --------------------------------------------------------------------------
    bus = raw["bus"].copy()
    gen = raw["gen"].copy()
    branch = raw["branch"].copy()
    bus[51:109, PD] = inputs["P"]
    bus[51:109, QD] = inputs["Q"]
    for row, fbus in TOPOLOGY[topology].items():
        branch[row, F_BUS] = fbus
    blabels = list(L["ebranch"])
    if include_e112:
        e = np.zeros((1, branch.shape[1]))
        e[0, :4] = E112
        e[0, BR_STATUS] = 0
        e[0, 11:13] = (-360, 360)
        branch = np.vstack([branch, e])
        blabels.append("E112")
    gen[:, PG] = 0.0
    gen_labels = [""] * gen.shape[0]

    def gen_at(b):
        rows = np.where(gen[:, GEN_BUS].astype(int) == int(b))[0]
        if rows.size != 1:
            raise ValueError(f"expected one generator at bus {b}, found {rows.size}")
        return rows[0]

    unit_rows = []                     # per-device attribution (DI-08): (name, kind, bus, P)
    for j, (b, p) in enumerate(zip(raw["WT"][:, 0], inputs["WT"])):
        gen[gen_at(b), PG] += p
        unit_rows.append((f"WT{j + 1}", "WT", int(b), float(p)))
    for j, (b, p) in enumerate(zip(raw["PV"][:, 0], inputs["PV"])):
        gen[gen_at(b), PG] += p
        unit_rows.append((f"PV{j + 1}", "PV", int(b), float(p)))
    for j, (b, p) in enumerate(raw["ES"][:, :2]):
        gen[gen_at(b), PG] += p
        unit_rows.append((f"ES{j + 1}", "ES", int(b), float(p)))
    names_at = {}
    for name, _kind, b, _p in unit_rows:
        names_at.setdefault(b, []).append(name)
    for r in range(gen.shape[0]):
        b = int(gen[r, GEN_BUS])
        gen_labels[r] = "+".join(names_at.get(b, [])) or ("DS" if r == 0 else "")
    cchp_bus = 111
    gen_labels[gen_at(cchp_bus)] = "CCHP"
    enet = ElectricNet(raw["baseMVA"], bus, gen, branch, bus_labels=list(L["ebus"]), branch_labels=blabels,
                       gen_labels=gen_labels)
    # gas ---------------------------------------------------------------------------------
    nodeG = raw["nodeG"].copy()
    nodeG[48:98, 1] = inputs["G"]
    pipeG = raw["pipeG"]
    gnet = GasNet(load=nodeG[:, 1], supply=nodeG[:, 2], fn=pipeG[:, 1].astype(int) - 1, tn=pipeG[:, 2].astype(int) - 1,
                  L_m=pipeG[:, 3], D_mm=pipeG[:, 4], slack=0, P_slack=c["P_GS"], rho=c["rouG"], nu=c["uG"],
                  rough_mm=c["K_G"], T=c["TG"], T0=c["T0"], node_labels=list(L["gnode"]), pipe_labels=list(L["gpipe"]))
    # heat ---------------------------------------------------------------------------------
    nodeH = raw["nodeH"].copy()
    nodeH[51:103, 2] = inputs["H"]
    cchp_hnode = 103
    supply_H = nodeH[:, 3].copy()
    cchp_heat = float(supply_H[cchp_hnode])
    supply_H[cchp_hnode] = 0.0          # carried by the CCHP device
    phiH = nodeH[:, 2] - supply_H - nodeH[:, 4]
    slackH = int(np.where(nodeH[:, 1] == 1)[0][0])
    phiH[slackH] = 0.0
    pipeH = raw["pipeH"]
    hnet = ThermalNet(fn=pipeH[:, 1].astype(int) - 1, tn=pipeH[:, 2].astype(int) - 1, L_m=pipeH[:, 3], D_mm=pipeH[:, 4],
                      U=pipeH[:, 5], slack=slackH, phi=phiH, Ts_set=c["Ts_H"], To=c["To_H"], Ta=c["Ta"], cp=c["cp"],
                      rho=c["rho_H"], rough_mm=c["K_H"], alpha=c["alpha_H"], mode="heat",
                      node_labels=list(L["hnode"]), pipe_labels=list(L["hpipe"]))
    # cold ---------------------------------------------------------------------------------
    nodeC = raw["nodeC"].copy()
    nodeC[5:9, 2] = inputs["C"]
    phiC = nodeC[:, 2] - nodeC[:, 3]
    slackC = int(np.where(nodeC[:, 1] == 1)[0][0])
    phiC[slackC] = 0.0
    pipeC = raw["pipeC"]
    cnet = ThermalNet(fn=pipeC[:, 1].astype(int) - 1, tn=pipeC[:, 2].astype(int) - 1, L_m=pipeC[:, 3], D_mm=pipeC[:, 4],
                      U=pipeC[:, 5], slack=slackC, phi=phiC, Ts_set=c["Ts_C"], To=c["To_C"], Ta=c["Ta"], cp=c["cp"],
                      rho=c["rho_C"], rough_mm=c["K_C"], alpha=c["alpha_C"], mode="cool",
                      node_labels=list(L["cnode"]), pipe_labels=list(L["cpipe"]))
    # devices (node columns of the device tables, DI-12/13) -------------------------------------
    gas_cchp = 99                        # Gnode 100 = N64
    dev = Devices(
        cchp=[CCHP(gen_row=int(gen_at(cchp_bus)), gas_node=gas_cchp, heat_node=cchp_hnode, heat_MW=cchp_heat,
                   cold_slack=True, COP=c["COP_C"], eta_H=c["eta_H_CCHP"], eta_Q=c["eta_Q"], eta_E=c["eta_cchp_E"],
                   LHV=c["LHV_G"])],
        p2g=[P2G(bus=int(r[0]), gas_node=int(r[1]) - 1, P_MW=float(r[2]), eta=c["eta_P2G"], LHV=c["LHV_G"],
                 name=f"P2G{j + 1}") for j, r in enumerate(raw["P2G"])],
        eb=[EB(heat_node=int(r[0]) - 1, bus=int(r[1]), H_MW=float(r[2]), E_MW=float(r[3]),
               cap_E_MW=EB_CAP_MW[j] if j < len(EB_CAP_MW) else np.inf, name=f"EB{j + 1}") for j, r in enumerate(raw["EB"])],
        gb=[GB(heat_node=int(r[0]) - 1, gas_node=int(r[1]) - 1, H_MW=float(r[2]), G_m3h=float(r[3]), name=f"GB{j + 1}")
            for j, r in enumerate(raw["GB"])],
        ts=[TS(heat_node=int(r[0]) - 1, H_MW=float(r[1]), name=f"TS{j + 1}") for j, r in enumerate(raw["TS"])],
        ec=[EC(cold_node=int(r[0]) - 1, bus=int(r[1]), C_MW=float(r[2]), E_MW=float(r[3]), name=f"EC{j + 1}")
            for j, r in enumerate(raw["EC"])],
    )
    meta = dict(inputs.get("_meta", {}))
    meta.pop("base_identity", None)                  # never taken from a stored label (computed below)
    meta.update({"case": "IES134", "topology": topology, "legacy_dir": public_path(raw["dir"]),
                 "E112": "open (status 0)" if include_e112 else "omitted",
                 "dispatch": "fixed Demo dispatch (CCHP heat 10 MW, HS2 10.001 MW, GS2 2000 m3/h, P2G 3 MW, ES 1/0.5/-3 MW)",
                 "units": [{"name": n, "kind": k, "bus": b, "P_MW": p} for n, k, b, p in unit_rows],
                 "input_rows": {k: np.asarray(inputs[k], float).ravel().tolist() for k in ROW_KEYS}})
    meta["_legacy_dir"] = raw["dir"]                 # absolute path: in memory only, never exported
    case = MultiEnergyCase(name="IES134", electric=enet, gas=gnet, heat=hnet, cold=cnet, devices=dev,
                           control=control or Control(), meta=meta, gen_labels=gen_labels)
    if _base:
        return case
    _assign_base(case, raw, inputs, meta)
    return case


def _claimed_abc(label, nrows: int) -> Optional[int]:
    m = re.fullmatch(r"abc=(\d+)", str(label or ""))
    return int(m.group(1)) if m and 1 <= int(m.group(1)) <= nrows else None


def _assign_base(case: MultiEnergyCase, raw: dict, inputs: dict, meta: dict) -> None:
    """Record the base case of ``case`` from the CONTENT of its input rows (iescore.identity).

    * rows equal to the as-received abc row k (bit for bit, :func:`match_abc_row`): base 'legacy/asis/abck',
      whatever the stored label says (a stale label is kept as ``input_label_stale``);
    * other rows labelled 'abc=k' (static Q/cold/WT tables, edited rows): base 'legacy/asis/abck', rebuilt from
      the legacy files, so the case is derived/legacy/asis/abck+<hash of the changed components>;
    * dataset rows (family derived/legacy-inject): base ``inject_base_identity`` with the rows' own digest;
    * arrays without a family: no base, identity 'unregistered/IES134-arrays+<hash of the whole case>'.
    Topology, E112 and control of the base are always DEMO, open and the Demo control; any difference, and any
    later edit of the case, shows up as a changed component when the identity is computed at solve time."""
    rd = meta.get("row_digests")
    now = rows_digest(inputs)
    edited = [k for k in ROW_KEYS if isinstance(rd, dict) and now[k] != rd.get(k)]
    case.meta["row_digests"] = now
    if edited:                                       # information only; the identity uses the content
        case.meta["edited_input_rows"] = edited
    nrows = raw["timeloadP"].shape[0]
    claimed = _claimed_abc(meta.get("input"), nrows)
    matched = match_abc_row(raw, inputs)
    k = matched if matched is not None else claimed
    if matched is not None:
        case.meta["input_rows_match"] = f"abc row {matched} (as received)"
        if str(meta.get("input", "")) != f"abc={matched}":
            if meta.get("input") is not None:
                case.meta["input_label_stale"] = meta.get("input")
            case.meta["input"] = f"abc={matched}"
    if k is not None:
        base_case = build_case(_abc_rows(raw, k), topology="DEMO", raw=raw, control=Control(), include_e112=True, _base=True)
        identity.set_base(case, f"legacy/asis/abc{k}", base_case)
        return
    if meta.get("family") == INJECT_FAMILY or "DERIVED-LEGACY-INJECT" in (meta.get("derived_inputs") or []):
        base_case = build_case(inputs, topology="DEMO", raw=raw, control=Control(), include_e112=True, _base=True)
        identity.set_base(case, inject_base_identity(raw, inputs, meta), base_case)
        return
    case.meta["unregistered_name"] = UNREGISTERED_ARRAYS


def rebuild_base_fingerprint(base_id: str, meta: dict, raw: Optional[dict] = None):
    """Fingerprint of a registered IES134 base rebuilt from the legacy files (None: cannot be verified here).

    'legacy/asis/abcK': the as-received row K.  'derived/legacy-inject/...@<sha>': the rows stored in
    ``meta['input_rows']`` (written by export-json); rows that do not reproduce the digest or the name give an
    empty fingerprint, i.e. a failed verification."""
    from .identity import case_fingerprint
    m_abc = re.fullmatch(r"legacy/asis/abc(\d+)", base_id or "")
    m_inj = re.fullmatch(re.escape(INJECT_FAMILY) + r"/([^/]+)/([^/]+)/([^/@]+)@([0-9a-f]{12})", base_id or "")
    if not (m_abc or m_inj):
        return None
    if raw is None:
        try:
            raw = load_legacy()
        except (FileNotFoundError, OSError, KeyError, ValueError):
            return None                              # legacy files not distributed with this installation
    if m_abc:
        k = int(m_abc.group(1))
        if not 1 <= k <= raw["timeloadP"].shape[0]:
            return {}
        return case_fingerprint(build_case(_abc_rows(raw, k), topology="DEMO", raw=raw, control=Control(), _base=True))
    rows = meta.get("input_rows")
    if not isinstance(rows, dict):
        return None
    try:
        inputs = {k: np.asarray(rows[k], float) for k in ROW_KEYS}
        for k in ROW_KEYS:
            if inputs[k].size != ROW_WIDTH[k]:
                return {}
    except (KeyError, TypeError, ValueError):
        return {}
    point, wtpv, q_label, _sha = m_inj.groups()
    q_rule = q_label if q_label in ("qs", "q1") else str(meta.get("q_rule", "qs"))
    if inject_base_identity(raw, inputs, {"point": point, "wtpv": wtpv, "q_rule": q_rule}) != base_id:
        return {}
    return case_fingerprint(build_case(inputs, topology="DEMO", raw=raw, control=Control(), _base=True))


def global_labels(case: MultiEnergyCase) -> dict:
    """Global ids per element (N-labels for nodes, E/G/H/C for branches/pipes)."""
    e, g, h, cn = case.electric, case.gas, case.heat, case.cold
    return {"ebus": e.bus_labels, "ebranch": e.branch_labels, "gnode": g.node_labels, "gpipe": g.pipe_labels,
            "hnode": h.node_labels, "hpipe": h.pipe_labels, "cnode": cn.node_labels, "cpipe": cn.pipe_labels}
