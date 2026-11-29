"""Build the standard-test-system library handed to the batch agents (kit/stdcases).

    python3 -I studio/batch/build_stdcases.py --dl <downloads_claude_20261117_stdcases> \
        --dl16 <downloads_claude_20261116> --barry cases/benchmarks/barry_liu2016/barry_liu2016_paper.json \
        --out BATCH_ROOT/kit/stdcases --withheld BATCH_ROOT/kit/stdcases_withheld

Only INPUT data goes into the library. Published solutions that ship with some sources (the power-flow results of the
IEEE PES feeder documents, the solved pressures/flows of the Belgian network, the Barry Island results) go to
--withheld, which is never deployed to the compute hosts: a paper whose target is the base-case solution of a standard
system must not find it in the kit. Needs only the standard library and xlrd (for the IEEE .xls files).
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent

MATPOWER_TRANSMISSION = ["case4gs", "case5", "case6ww", "case9", "case14", "case24_ieee_rts", "case30", "case_ieee30",
                         "case39", "case57", "case89pegase", "case118", "case145", "case300", "case1354pegase",
                         "case2383wp", "case_RTS_GMLC"]
MATPOWER_DISTRIBUTION = ["case4_dist", "case10ba", "case12da", "case15da", "case15nbr", "case16am", "case16ci",
                         "case17me", "case18", "case18nbr", "case22", "case28da", "case33bw", "case33mg", "case34sa",
                         "case38si", "case51ga", "case51he", "case69", "case70da", "case74ds", "case85", "case94pi",
                         "case118zh", "case136ma", "case141"]
FEEDERS = {"ieee13": "feeder13.zip", "ieee34": "feeder34.zip", "ieee37": "feeder37.zip", "ieee123": "feeder123.zip"}
IEEE_PES_URL = "https://cmte.ieee.org/pes-testfeeders/wp-content/uploads/sites/167/2017/08/"
GASLIB = {"GasLib-11": "GasLib-11-v1-20211130.zip", "GasLib-24": "GasLib-24-v1-20211130.zip",
          "GasLib-40": "GasLib-40-v1-20211130.zip", "GasLib-134": "GasLib-134-v2-20211129.zip",
          "GasLib-135": "GasLib-135-v1-20211130.zip"}
# large instances: network/compressor files unpacked, the thousands of nomination files stay in the original zip
GASLIB_ZIPPED = {"GasLib-582": "GasLib-582-v2-20211129.zip", "GasLib-4197": "GasLib-4197-v1-20220119.zip"}


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def xls_to_csv(xls: Path, out_dir: Path) -> list[Path]:
    import xlrd
    book = xlrd.open_workbook(str(xls))
    outs = []
    for sh in book.sheets():
        if sh.nrows == 0:
            continue
        name = slug(xls.stem) + ("" if sh.name == "Sheet1" else "_" + slug(sh.name)) + ".csv"
        p = out_dir / name
        with open(p, "w", newline="") as f:
            w = csv.writer(f)
            for r in range(sh.nrows):
                row = []
                for v in sh.row_values(r):
                    if isinstance(v, float) and v.is_integer():
                        v = int(v)
                    row.append(str(v).strip() if isinstance(v, str) else v)
                w.writerow(row)
        outs.append(p)
    return outs


def doc_text(doc: Path) -> str:
    """.doc -> text with macOS textutil."""
    tmp = doc.with_suffix(".txt")
    subprocess.run(["textutil", "-convert", "txt", "-output", str(tmp), str(doc)], check=True)
    t = tmp.read_text(errors="ignore")
    tmp.unlink()
    return t


def build_feeders(dl: Path, out: Path, withheld: Path, entries: list):
    common = out / "electric" / "ieee_feeders" / "common"
    common.mkdir(parents=True, exist_ok=True)
    tmp = out.parent / ".stdcases_tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    with zipfile.ZipFile(dl / "ieee_pes" / "common.zip") as z:
        z.extractall(tmp / "common")
    for x in sorted((tmp / "common").rglob("*.xls")):
        xls_to_csv(x, common)
    entries.append(dict(id="ieee_feeders/common", carrier="electric", kind="distribution feeder data",
                        name="IEEE PES distribution test feeders: overhead conductor and cable data (used by the line-configuration tables)",
                        path="electric/ieee_feeders/common", source_url=IEEE_PES_URL + "common.zip",
                        licence="IEEE PES Distribution System Analysis Subcommittee test feeders, distributed freely for research by the IEEE PES Test Feeder Working Group (no formal licence text)",
                        source_sha256=sha256(dl / "ieee_pes" / "common.zip")))
    for fid, zname in FEEDERS.items():
        d = out / "electric" / "ieee_feeders" / fid
        d.mkdir(parents=True, exist_ok=True)
        src = tmp / fid
        with zipfile.ZipFile(dl / "ieee_pes" / zname) as z:
            z.extractall(src)
        for x in sorted(src.rglob("*.xls")):
            xls_to_csv(x, d)
        docs = sorted(src.rglob("*.doc"))
        note = ""
        if docs:
            t = doc_text(docs[0])
            m = re.search(r"Power[- ]Flow Results", t)
            first_cfg = re.search(r"Configuration\s+\d+", t)
            head = t[first_cfg.start() if first_cfg else 0: m.start() if m else len(t)]
            head = re.sub(r"\n{3,}", "\n\n", head).strip() + "\n"
            (d / "impedance_matrices.txt").write_text(
                f"{fid.upper()} line-configuration phase impedance (ohm/mile) and shunt susceptance (micro-S/mile) matrices,\n"
                "upper triangle, row-wise: Z row 1 = Zaa(R X) Zab(R X) Zac(R X); row 2 = Zbb Zbc; row 3 = Zcc.\n"
                "Extracted from the IEEE PES test-feeder document (only the data part; the published power-flow\n"
                "results of the document are NOT included in this kit).\n\n" + head)
            if m:
                withheld.joinpath("ieee_feeders").mkdir(parents=True, exist_ok=True)
                (withheld / "ieee_feeders" / f"{fid}_published_power_flow.txt").write_text(t[m.start():])
            note = "impedance_matrices.txt holds the configuration matrices of the IEEE document; "
        for f in sorted(src.rglob("*.tcw")) + sorted(src.rglob("*.TCW")):
            shutil.copy2(f, d / f.name)  # WindMil model file of the original package (input model, binary)
        entries.append(dict(id=f"ieee_feeders/{fid}", carrier="electric", kind="unbalanced three-phase distribution feeder",
                            name=f"IEEE {fid[4:]} Node Test Feeder (IEEE PES DSAS)", path=f"electric/ieee_feeders/{fid}",
                            source_url=IEEE_PES_URL + zname,
                            licence="IEEE PES Distribution System Analysis Subcommittee test feeder, distributed freely for research (no formal licence text); cite W. H. Kersting, 'Radial distribution test feeders', IEEE PES Winter Meeting 2001 / IEEE Trans. Power Syst. 6(3) 1991",
                            source_sha256=sha256(dl / "ieee_pes" / zname),
                            note=note + "CSV files are raw dumps of the original .xls sheets (title and header rows as in the original; lengths in ft, loads in kW/kVAr per phase, load model codes Y-PQ/D-PQ/Y-I/D-I/Y-Z/D-Z)."))
    shutil.rmtree(tmp, ignore_errors=True)


def build_matpower(dl: Path, out: Path, entries: list):
    src = dl / "matpower_8.1_data"
    d = out / "electric" / "matpower"
    d.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src / "LICENSE.MATPOWER", d / "LICENSE.MATPOWER")
    for group, names in (("transmission", MATPOWER_TRANSMISSION), ("distribution", MATPOWER_DISTRIBUTION)):
        for n in names:
            f = src / f"{n}.m"
            if not f.exists():
                continue
            shutil.copy2(f, d / f.name)
            entries.append(dict(id=f"matpower/{n}", carrier="electric", kind=f"MATPOWER case ({group})",
                                name=matpower_title(f), path=f"electric/matpower/{n}.m",
                                source_url=f"https://github.com/MATPOWER/matpower/blob/8.1/data/{n}.m (matpower-pip 8.1.0.2.3.0)",
                                licence="BSD-3-Clause (MATPOWER, LICENSE.MATPOWER); individual cases cite their original sources in the file header"))


def matpower_title(f: Path) -> str:
    for line in f.read_text(errors="ignore").splitlines()[:12]:
        s = line.strip("% ").strip()
        if s and not s.lower().startswith("function"):
            return s[:160]
    return f.stem


def build_belgian(dl16: Path, out: Path, withheld: Path, entries: list):
    z = zipfile.ZipFile(dl16 / "github" / "SamChevalier__Natural-Gas-Simulations-TCNS.zip")
    m = z.read("Natural-Gas-Simulations-TCNS-master/Belgian_Sys_Data.m").decode()
    d = out / "gas" / "belgian20"
    d.mkdir(parents=True, exist_ok=True)

    def block(name):
        b = re.search(r"ngc\." + name + r"\s*=\s*\[(.*?)\];", m, re.S).group(1)
        rows = []
        for line in b.splitlines():
            s = line.strip()
            if not s:
                continue
            commented = s.startswith("...")
            s = s.lstrip(".").strip().rstrip(";").strip()
            if not s or not re.match(r"^-?[\d.]", s):
                continue
            rows.append((commented, [float(v) for v in s.split()]))
        return rows

    nodes = block("node")
    with open(d / "nodes.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["node", "type", "demand_1e6m3_per_day", "p_max_bar", "p_min_bar"])
        for _, r in nodes:
            w.writerow([int(r[0]), int(r[1]), r[2], r[3], r[4]])
    srcs = block("source")
    with open(d / "supplies.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["node", "supply_max_1e6m3_per_day", "supply_min_1e6m3_per_day"])
        for _, r in srcs:
            w.writerow([int(r[0]), r[3], r[4]])
    pipes = block("pipeline")
    with open(d / "pipes.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["pipe", "from", "to", "C2", "diameter_m", "length_km", "parallel_pipe"])
        for i, (commented, r) in enumerate(pipes, 1):
            w.writerow([i, int(r[0]), int(r[1]), r[2], r[5], r[6], int(commented)])
    # the solved state of the source (pressures, supplies, flows) is a published solution -> withheld
    wd = withheld / "belgian20"
    wd.mkdir(parents=True, exist_ok=True)
    (wd / "Belgian_Sys_Data.m").write_text(m)
    (d / "README.md").write_text(BELGIAN_README)
    entries.append(dict(id="gas/belgian20", carrier="gas", kind="gas transmission network (steady state)",
                        name="Belgian 20-node high-calorific gas network (De Wolf & Smeers 2000)", path="gas/belgian20",
                        source_url="https://github.com/SamChevalier/Natural-Gas-Simulations-TCNS/blob/master/Belgian_Sys_Data.m (transcription of D. De Wolf, Y. Smeers, Management Science 46(11) 1454-1465, 2000)",
                        licence="numeric data of a published article (facts, no creative text); the transcribing repository states no licence. Cite De Wolf & Smeers (2000).",
                        source_sha256=hashlib.sha256(m.encode()).hexdigest(),
                        note="inputs only; the solved pressures and flows of the source file are not included"))


BELGIAN_README = """# Belgian 20-node gas network (De Wolf & Smeers 2000)

Inputs only (the solved operating point of the source file is not part of the kit).

- `nodes.csv`: node, type (1 = demand/junction, 2 = node with a supply; see supplies.csv), demand in 10^6 m^3/day
  (standard conditions), pressure bounds in bar.
- `supplies.csv`: supply bounds in 10^6 m^3/day at the six supply nodes (1, 2, 5, 8, 13, 14).
- `pipes.csv`: 24 pipe rows. `parallel_pipe = 1` marks the second pipe of a parallel pair (1-2 and 2-3 are doubled
  identically; 8-9, 9-10 and 10-11 each have an extra 0.3955 m pipe). The transcribing source comments these five
  rows out (it merges or drops them); decide explicitly how the paper treats parallel pipes.
  Steady-state law of the source: flow_ij = sign(p_i^2 - p_j^2) * sqrt(C2 * |p_i^2 - p_j^2|), flow in 10^6 m^3/day,
  pressures in bar (checked on the source's own solved state). Diameter in m, length in km.
- Compressor stations are not in these tables (papers model them differently: take the paper's own compressor
  data). Papers that modify the network (extra nodes, loops, time series) need their own data.
"""


def build_gaslib(dl16: Path, out: Path, entries: list):
    d0 = out / "gas" / "gaslib"
    for gid, zname in GASLIB.items():
        zp = dl16 / "gaslib" / zname
        if not zp.exists():
            continue
        d = d0 / gid
        d.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zp) as z:
            z.extractall(d)
        entries.append(dict(id=f"gaslib/{gid}", carrier="gas", kind="gas network (GasLib XML: .net topology, .scn nominations, .cs compressor stations)",
                            name=f"{gid} (GasLib)", path=f"gas/gaslib/{gid}", source_url=f"https://gaslib.zib.de/download/testData/{zname}",
                            licence="CC BY 3.0 (stated in every file); cite Schmidt et al., GasLib - A Library of Gas Network Instances, Data 2(4):40, 2017",
                            source_sha256=sha256(zp)))
    for gid, zname in GASLIB_ZIPPED.items():
        zp = dl16 / "gaslib" / zname
        if not zp.exists():
            continue
        d = d0 / gid
        d.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zp) as z:
            n_scn = 0
            for m in z.namelist():
                if m.endswith(".scn"):
                    n_scn += 1
                elif not m.endswith("/"):
                    (d / Path(m).name).write_bytes(z.read(m))
        shutil.copy2(zp, d / "nominations.zip")
        entries.append(dict(id=f"gaslib/{gid}", carrier="gas", kind="gas network (GasLib XML: .net, .cs, .cdf; nominations in nominations.zip)",
                            name=f"{gid} (GasLib)", path=f"gas/gaslib/{gid}", source_url=f"https://gaslib.zib.de/download/testData/{zname}",
                            licence="CC BY 3.0 (stated in every file); cite Schmidt et al., GasLib - A Library of Gas Network Instances, Data 2(4):40, 2017",
                            source_sha256=sha256(zp), note=f"{n_scn} nomination (.scn) files kept inside nominations.zip (the original download); load_gaslib(gid, scenario=name) reads one"))
    # GasModels.jl conversions (already parsed, MATLAB-like) of GasLib-40 and GasLib-135
    zp = dl16 / "github" / "lanl-ansi__GasModels.jl.zip"
    with zipfile.ZipFile(zp) as z:
        dd = d0 / "gasmodels_matgas"
        dd.mkdir(parents=True, exist_ok=True)
        for n in ("gaslib-40-E.m", "gaslib-135-F.m", "gaslib-582-G.m"):
            (dd / n).write_bytes(z.read(f"GasModels.jl-master/examples/data/matgas/{n}"))
        (dd / "LICENSE.GasModels.md").write_bytes(z.read("GasModels.jl-master/LICENSE.md"))
    entries.append(dict(id="gaslib/gasmodels_matgas", carrier="gas", kind="gas network (GasModels.jl matgas format)",
                        name="GasLib-40/135/582 converted to the GasModels.jl 'matgas' format", path="gas/gaslib/gasmodels_matgas",
                        source_url="https://github.com/lanl-ansi/GasModels.jl/tree/master/examples/data/matgas",
                        licence="BSD-3-Clause-style LANL licence (LICENSE.GasModels.md); data derived from GasLib (CC BY 3.0)",
                        source_sha256=sha256(zp)))


def build_barry(barry: Path, out: Path, entries: list):
    src = json.loads(barry.read_text())
    d = out / "heat" / "barry_island"
    d.mkdir(parents=True, exist_ok=True)
    modes = {s["state_id"]: s for s in src.get("states", [])}
    keep = {
        "title": "Barry Island electricity and district-heating networks (Liu et al. 2016): INPUT data only",
        "source": "X. Liu, J. Wu, N. Jenkins, A. Bagdanavicius, Combined analysis of electricity and heat networks, Applied Energy 162 (2016) 1238-1250, doi:10.1016/j.apenergy.2015.01.102 (CC BY 4.0)",
        "carriers": src.get("carriers"),
        "description": "32-node, 32-pipe district heating network with one loop (Table 4 pipe data, Fig. 10 loads), a 9-bus 11 kV "
                       "grid (Sec. 6.1.1, Fig. 11) and three CHP units (Sec. 6.1.3). Node/pipe numbers as in Table 4 (1-based).",
        "model": src.get("model"),
        "constants": [{k: c.get(k) for k in ("name", "value", "status")} for c in src.get("constants", [])],
        "network": src.get("network"),
        "operating_modes": [
            {"mode": "islanded_coupled_power_flow", "description": modes.get("islanded_coupled_power_flow", {}).get("description"),
             "boundary": modes.get("islanded_coupled_power_flow", {}).get("boundary")},
            {"mode": "optimal_dispatch", "description": "cost coefficients of the simple dispatch example",
             "boundary": modes.get("optimal_dispatch", {}).get("boundary")}],
        "note": "Published results (Fig. 12 values, Table 4 flows, temperatures, iteration counts) are NOT included. "
                "Constants with status 'inferred'/'assumed' are not stated in the article (Ta = 10 degC is inferred).",
    }
    txt = json.dumps(keep, ensure_ascii=False, indent=1)
    # leak check: no published answer with >= 4 significant digits may appear
    answers = set()

    def walk(x):
        if isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
        elif isinstance(x, float) and len(re.sub(r"\D", "", f"{x:g}").strip("0")) >= 4:
            answers.add(f"{x:g}")
    for s in src.get("states", []):
        walk(s.get("expected"))
        walk((s.get("boundary") or {}).get("heat_fixed_injection"))
    leaked = sorted(v for v in answers if re.search(r"(?<![\d.])" + re.escape(v) + r"(?!\d)", txt))
    assert not leaked, leaked
    (d / "barry_island_inputs.json").write_text(txt)
    notice = barry.parent / "NOTICE.txt"
    if notice.exists():
        shutil.copy2(notice, d / "NOTICE.txt")
    entries.append(dict(id="heat/barry_island", carrier="heat+electric", kind="district heating network + 11 kV grid",
                        name="Barry Island 32-node heat network and 9-bus electric network (Liu et al. 2016)", path="heat/barry_island",
                        source_url="https://doi.org/10.1016/j.apenergy.2015.01.102 (Table 4, Fig. 10, Sec. 6.1; transcribed by AI4R-IES134, cases/benchmarks/barry_liu2016)",
                        licence="CC BY 4.0 (open-access article); attribution in NOTICE.txt",
                        note="inputs only (pipe data, loads, grid data, coupling units); published results withheld"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dl", required=True)
    ap.add_argument("--dl16", required=True)
    ap.add_argument("--barry", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--withheld", required=True)
    a = ap.parse_args()
    dl, dl16, out, wh = Path(a.dl), Path(a.dl16), Path(a.out), Path(a.withheld)
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    wh.mkdir(parents=True, exist_ok=True)
    entries: list = []
    build_matpower(dl, out, entries)
    build_feeders(dl, out, wh, entries)
    build_belgian(dl16, out, wh, entries)
    build_gaslib(dl16, out, entries)
    build_barry(Path(a.barry), out, entries)
    shutil.copy2(HERE / "stdcases" / "stdcases.py", out / "stdcases.py")
    shutil.copy2(HERE / "stdcases" / "README.md", out / "README.md")
    # checksums of every file in the library
    files = sorted(p for p in out.rglob("*") if p.is_file() and p.name not in ("SHA256SUMS", "INDEX.json"))
    for e in entries:
        base = out / e["path"]
        fs = [base] if base.is_file() else sorted(p for p in base.rglob("*") if p.is_file())
        e["files"] = {str(p.relative_to(out)): sha256(p) for p in fs}
    (out / "INDEX.json").write_text(json.dumps({"built": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                                                "n_systems": len(entries), "systems": entries}, ensure_ascii=False, indent=1))
    with open(out / "SHA256SUMS", "w") as f:
        for p in files + [out / "INDEX.json"]:
            f.write(f"{sha256(p)}  {p.relative_to(out)}\n")
    print(f"{len(entries)} systems, {len(files)} files -> {out}")


if __name__ == "__main__":
    main()
