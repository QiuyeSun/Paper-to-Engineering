"""Loaders for the standard test-system library (see README.md in this folder).

    import sys; sys.path.insert(0, "stdcases")      # path of this folder inside your workspace
    import stdcases as sc
    sc.list_cases()                                 # ids, names, carriers
    mpc = sc.load_matpower("case33bw")              # dict: baseMVA, bus, gen, branch, gencost (numpy arrays)
    net = sc.to_pandapower("case69")                # pandapower net (pandapower.converter.from_ppc)
    f = sc.load_feeder("ieee37")                    # lines, spot loads, configurations (Z, B matrices), ...
    g = sc.load_belgian()                           # nodes, supplies, pipes (pandas DataFrames)
    G = sc.load_gaslib("GasLib-11")                 # nodes, arcs, nominations from the GasLib XML
    b = sc.load_barry()                             # Barry Island heat + electric inputs (dict)
"""
from __future__ import annotations

import csv
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def list_cases(carrier: str | None = None):
    idx = json.loads((ROOT / "INDEX.json").read_text())["systems"]
    return [{k: e.get(k) for k in ("id", "name", "carrier", "kind", "path")} for e in idx
            if carrier is None or carrier in e.get("carrier", "")]


# ---------------------------------------------------------------- MATPOWER
def load_matpower(name: str) -> dict:
    """Parse a MATPOWER case file (electric/matpower/<name>.m) into numpy arrays (MATPOWER column order, 1-based bus ids)."""
    import numpy as np
    p = ROOT / "electric" / "matpower" / (name if name.endswith(".m") else name + ".m")
    txt = p.read_text(errors="ignore")
    out: dict = {"name": p.stem}
    m = re.search(r"mpc\.baseMVA\s*=\s*([\d.eE+-]+)", txt)
    out["baseMVA"] = float(m.group(1)) if m else 100.0
    m = re.search(r"mpc\.version\s*=\s*'(\d+)'", txt)
    out["version"] = m.group(1) if m else "2"
    for key in ("bus", "gen", "branch", "gencost", "areas", "dcline"):
        m = re.search(r"mpc\." + key + r"\s*=\s*\[(.*?)\];", txt, re.S)
        if not m:
            continue
        rows = []
        for line in m.group(1).splitlines():
            line = line.split("%")[0].strip().rstrip(";").strip()
            if line:
                rows.append([float(v) for v in line.replace(",", " ").replace("\t", " ").split()])
        if rows:
            w = max(len(r) for r in rows)
            out[key] = np.array([r + [np.nan] * (w - len(r)) for r in rows])
    m = re.search(r"mpc\.bus_name\s*=\s*\{(.*?)\};", txt, re.S)
    if m:
        out["bus_name"] = re.findall(r"'([^']*)'", m.group(1))
    _apply_m_conversions(txt, out, p.name)
    return out


def _apply_m_conversions(txt: str, mpc: dict, fname: str):
    """Apply the unit conversions some MATPOWER distribution cases do in MATLAB after the data blocks
    (loads kW -> MW, branch ohm -> p.u., constant power factor). Unknown statements raise instead of being ignored."""
    import numpy as np
    body = re.sub(r"mpc\.\w+\s*=\s*[\[{].*?[\]}];", "", txt, flags=re.S)  # drop the data blocks
    v = {}
    for raw in body.splitlines():
        ln = raw.split("%")[0].strip()
        if not ln or ln.startswith("function") or "idx_" in ln or re.match(r"^(\[|[A-Z_0-9, ]+(\.\.\.)?$|VA,|MU_|PG|QC|RAMP|ANGMIN|TAP|BR_STATUS|PC1)", ln):
            continue
        if re.match(r"mpc\.(version|baseMVA)\s*=", ln):
            continue
        if re.match(r"^pf\s*=", ln):
            v["pf"] = float(re.findall(r"[\d.]+", ln.split("=")[1])[0])
        elif re.match(r"^Vbase\s*=\s*mpc\.bus\(1,\s*BASE_KV\)\s*\*\s*1e3", ln):
            v["Vbase"] = mpc["bus"][0, 9] * 1e3
        elif re.match(r"^Sbase\s*=\s*mpc\.baseMVA\s*\*\s*1e6", ln):
            v["Sbase"] = mpc["baseMVA"] * 1e6
        elif re.match(r"^mpc\.bus\(:,\s*\[PD,\s*QD\]\)\s*=\s*mpc\.bus\(:,\s*\[PD,\s*QD\]\)\s*/\s*1e3", ln):
            mpc["bus"][:, 2:4] /= 1e3
        elif re.match(r"^mpc\.branch\(:,\s*\[BR_R\s+BR_X\]\)\s*=\s*mpc\.branch\(:,\s*\[BR_R\s+BR_X\]\)\s*/\s*\(Vbase\^2\s*/\s*Sbase\)", ln):
            mpc["branch"][:, 2:4] /= v["Vbase"] ** 2 / v["Sbase"]
        elif re.match(r"^mpc\.bus\(:,\s*QD\)\s*=\s*mpc\.bus\(:,\s*PD\)\s*\*\s*sin\(acos\(pf\)\)", ln):
            mpc["bus"][:, 3] = mpc["bus"][:, 2] * np.sin(np.arccos(v["pf"]))
        elif re.match(r"^mpc\.bus\(:,\s*PD\)\s*=\s*mpc\.bus\(:,\s*PD\)\s*\*\s*pf", ln):
            mpc["bus"][:, 2] = mpc["bus"][:, 2] * v["pf"]
        elif re.match(r"^(mpc\.|\w+\s*=)", ln):
            raise NotImplementedError(f"{fname}: MATLAB statement not handled by load_matpower: {ln!r}; "
                                      "use pandapower.networks.<case>() if it exists, or apply it by hand")


def to_pandapower(name: str, f_hz: float = 50.0):
    """MATPOWER case -> pandapower net (via pandapower.converter.from_ppc; check bus/branch counts after converting)."""
    try:
        from pandapower.converter.pypower import from_ppc
    except ImportError:  # older pandapower
        from pandapower.converter import from_ppc
    mpc = load_matpower(name)
    ppc = {k: (mpc[k].copy() if hasattr(mpc[k], "copy") else mpc[k]) for k in ("baseMVA", "bus", "gen", "branch") if k in mpc}
    # some MATPOWER cases (case14, case30, case57, case118, ...) have BASE_KV = 0; pandapower needs a voltage level.
    # Any common value keeps the per-unit model unchanged (pandapower.networks.<case>() uses PYPOWER's levels instead).
    kv = ppc["bus"][:, 9]
    kv[kv <= 0] = 100.0
    # RATE_A = 0 means "unlimited" in MATPOWER; a large rating avoids a pandapower 3.3 from_ppc indexing error on
    # branches between different voltage levels (does not change the power flow)
    ra = ppc["branch"][:, 5]
    ra[ra <= 0] = 9900.0
    ppc["version"] = mpc["version"]
    if "gencost" in mpc:
        ppc["gencost"] = mpc["gencost"]
    return from_ppc(ppc, f_hz=f_hz, validate_conversion=False)


# ---------------------------------------------------------------- IEEE PES feeders
def _rows(p: Path):
    with open(p, newline="") as f:
        return list(csv.reader(f))


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def feeder_configs(fid: str) -> dict:
    """{config_id: {"Z_ohm_per_mile": n x n complex, "B_uS_per_mile": n x n}} from impedance_matrices.txt.
    Matrices are printed upper-triangular in the IEEE document; they are returned symmetric. n = number of phases
    printed (3 for most configurations; single/two-phase configurations of the 13/123 feeders are printed as 3 x 3
    with zero rows/columns for the missing phases)."""
    import numpy as np
    t = (ROOT / "electric" / "ieee_feeders" / fid / "impedance_matrices.txt").read_text()
    parts = re.split(r"Configuration\s+(\d+)\s*:?", t)
    out = {}
    for i in range(1, len(parts), 2):
        cid, body = int(parts[i]), parts[i + 1]
        zb = re.split(r"B in micro", body)
        zrows = [[float(x) for x in re.findall(r"-?\d+\.\d+", ln)] for ln in zb[0].splitlines()]
        zrows = [r for r in zrows if r]
        brows = [[float(x) for x in re.findall(r"-?\d+\.\d+", ln)] for ln in (zb[1].splitlines() if len(zb) > 1 else [])]
        brows = [r for r in brows if r]
        n = len(zrows[0]) // 2 if zrows else 0
        if n == 0:
            continue
        Z = np.zeros((n, n), dtype=complex)
        B = np.zeros((n, n))
        for r, row in enumerate(zrows[:n]):
            vals = [complex(row[2 * k], row[2 * k + 1]) for k in range(len(row) // 2)]
            for k, v in enumerate(vals):
                Z[r, r + k] = Z[r + k, r] = v
        for r, row in enumerate(brows[:n]):
            for k, v in enumerate(row):
                if r + k < n:
                    B[r, r + k] = B[r + k, r] = v
        out[cid] = {"Z_ohm_per_mile": Z, "B_uS_per_mile": B}
    return out


def load_feeder(fid: str) -> dict:
    """All tables of an IEEE feeder (ieee13 / ieee34 / ieee37 / ieee123).
    Returns {"tables": {csv_stem: raw rows}, "lines": [(node_a, node_b, length_ft, config)], "spot_loads": [...],
    "configs": feeder_configs(fid)}. Raw tables keep the original title/header rows; check units in the headers."""
    d = ROOT / "electric" / "ieee_feeders" / fid
    tables = {p.stem: _rows(p) for p in sorted(d.glob("*.csv"))}
    lines = []
    for stem, rows in tables.items():
        if "line" in stem and "config" not in stem:
            for r in rows:
                if len(r) >= 4 and _num(r[0]) is not None and _num(r[2]) is not None:
                    lines.append((r[0], r[1], float(r[2]), r[3]))
    spot = []
    for stem, rows in tables.items():
        if "spot" in stem:
            for r in rows:
                if r and _num(r[0]) is not None:
                    spot.append({"node": r[0], "model": r[1], "kw_kvar_by_phase": [_num(x) for x in r[2:8]]})
    return {"tables": tables, "lines": lines, "spot_loads": spot, "configs": feeder_configs(fid)}


# ---------------------------------------------------------------- gas
def load_belgian():
    import pandas as pd
    d = ROOT / "gas" / "belgian20"
    return {k: pd.read_csv(d / f"{k}.csv") for k in ("nodes", "supplies", "pipes")}


def _strip(tag):
    return tag.split("}", 1)[-1]


def _attrs(el):
    out = dict(el.attrib)
    for ch in el:
        tag = _strip(ch.tag)
        if "value" in ch.attrib:
            out[tag] = ch.attrib["value"]
            if "unit" in ch.attrib:
                out[tag + "_unit"] = ch.attrib["unit"]
    return out


def load_gaslib(gid: str, scenario: str | None = None):
    """GasLib instance: {"nodes": DataFrame, "arcs": DataFrame, "nominations": DataFrame | None, "files": [...]}.
    gid e.g. 'GasLib-11', 'GasLib-40', 'GasLib-134', 'GasLib-582'; scenario = a .scn file name (default: the first;
    for GasLib-582/-4197 the names inside nominations.zip, list them with gaslib_scenarios(gid))."""
    import pandas as pd
    d = ROOT / "gas" / "gaslib" / gid
    net = next(d.rglob("*.net"))
    root = ET.parse(net).getroot()
    nodes, arcs = [], []
    for sec in root:
        s = _strip(sec.tag)
        if s not in ("nodes", "connections"):  # skip the <information> header
            continue
        for el in sec:
            a = _attrs(el)
            a["element"] = _strip(el.tag)  # node: source/sink/innode; arc: pipe/compressorStation/valve/...
            a.setdefault("type", a["element"])
            (nodes if s == "nodes" else arcs).append(a)
    scns = sorted(d.rglob("*.scn"))
    nom = None
    root_scn = None
    if scns:
        f = next((p for p in scns if scenario and p.name == scenario), scns[0])
        root_scn = ET.parse(f).getroot()
    elif (d / "nominations.zip").exists():  # GasLib-582 / -4197: nominations stay zipped
        import zipfile
        with zipfile.ZipFile(d / "nominations.zip") as z:
            names = sorted(n for n in z.namelist() if n.endswith(".scn"))
            pick = next((n for n in names if scenario and (n == scenario or n.endswith("/" + scenario))), names[0])
            root_scn = ET.fromstring(z.read(pick))
    if root_scn is not None:
        rows = []
        for el in root_scn.iter():
            if _strip(el.tag) == "node":
                a = dict(el.attrib)
                for ch in el:
                    a[_strip(ch.tag) + "_" + ch.attrib.get("bound", "")] = ch.attrib.get("value")
                    a[_strip(ch.tag) + "_unit"] = ch.attrib.get("unit")
                rows.append(a)
        nom = pd.DataFrame(rows)
    return {"nodes": pd.DataFrame(nodes), "arcs": pd.DataFrame(arcs), "nominations": nom,
            "files": [str(p.relative_to(ROOT)) for p in sorted(d.rglob("*")) if p.is_file()]}


def gaslib_scenarios(gid: str) -> list:
    d = ROOT / "gas" / "gaslib" / gid
    names = [p.name for p in sorted(d.rglob("*.scn"))]
    if not names and (d / "nominations.zip").exists():
        import zipfile
        with zipfile.ZipFile(d / "nominations.zip") as z:
            names = sorted(n for n in z.namelist() if n.endswith(".scn"))
    return names


# ---------------------------------------------------------------- heat
def load_barry() -> dict:
    return json.loads((ROOT / "heat" / "barry_island" / "barry_island_inputs.json").read_text())
