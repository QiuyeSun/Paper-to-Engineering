#!/usr/bin/env python3
"""Build the S6 benchmark-case files (cases/benchmarks/, cases/reference/honglin_d1/) from the S6 scouting artifacts.

Output format: cases/s6/benchmark_case.schema.json ("ai4r-s6-benchmark-case" version 1): closed objects, units in the
key names, a provenance block with source sha256 and licence, and per boundary state an `expected` list of published
or reference answers, each tagged with the gate ids and the tier of the S6 policy (cases/s6/policy_v1.yaml; the cases
that cases/s6/policy_v2.yaml imports carry its gate ids).

usage (standard library only; run with `python3 -I` so that nothing is imported from the data directories):
  python3 -I cases/s6/tools/build_s6_benchmarks.py all --xval DIR [--matpower-case118 FILE] [--built-date YYYY-MM-DD]
  python3 -I cases/s6/tools/build_s6_benchmarks.py barry|wgu101|honglin|barry_solutil|pandapipes|synthetic --xval DIR [...]

DIR is the scouting round's directory (design_claude_2026-10-25/experiments/s6_xval): benchmarks_barry/,
benchmarks_wgu101/ and honglin/. Nothing is downloaded. Every input this converter reads or executes is checked
against a sha256 BEFORE it is used: either the pin in PINNED_INPUTS below (manifests, readers, exports; *.py hashed
with CRLF normalised to LF, every other file as raw bytes) or a manifest that is itself pinned there. A changed input
stops the build with a 'rebuild the pin' message; review the change, update the pin, rebuild every case file.
  barry    benchmarks_barry/json/barry_paper.json (parsed paper configuration) with the paper PDF, the pdftotext dump of
           Table 4 and of pp. 1247-1248, checked against benchmarks_barry/json/MANIFEST.json (pinned); Table 4 is
           re-parsed from the text dump and must equal the JSON pipe by pipe
  wgu101   the Git-LFS workbooks of wgu-101/IES-benchmark-cases (commit f56d782) in benchmarks_wgu101/ext_*, each
           checked against the LFS oid in benchmarks_wgu101/out/lfs_manifest*.json (each pinned), and its LICENSE
           (pinned); parsed with the scouting round's stdlib reader benchmarks_wgu101/scripts/wgu_reader.py
           (+ xlsx_lite.py), both pinned: the verified bytes are executed (never a cached .pyc or a re-read file);
           the boundary blocks come from benchmarks_wgu101/out/sweep_summary.json (pinned) and are re-derived here
           from the HSk-data/GSk-data sheets (both must agree); only the DISTINCT boundary states are kept, with
           every block start that repeats a state and the spread of the published answers among those blocks
  honglin  honglin/out/d1_heat_network.json and d1_heat_solution.json (field polished_root_clamond) and the hash of
           their exporter honglin/tools/export_d1.py, all pinned; legacy/honglin_wu/main.m and E37G1H37data.m of this
           repository must be present and equal the export's recorded input hashes, and the constants of the export
           are re-read from those two files (no D1 number is written in this converter). PRIVATE data (no licence),
           written under cases/reference/honglin_d1/
  barry_solutil  (policy_v2 import) the SolUtil 0.1.0 Barry Island test workbook (MIT), copied read-only from the
           installed package on gpu-host into import_v2/ext_solutil_0.1.0/ with the package's RECORD, LICENSE and the
           two source files that define its model, and SolUtil's own parse of it (import_v2/solutil_k/
           solutil_k_export.json: load_hs() run on the server, nothing solved); every file is checked against
           import_v2/MANIFEST.json (pinned), the workbook also against the wheel's RECORD hash and the sha256 that
           policy_v1 registered; parsed with the pinned stdlib reader xlsx_lite.py; SolUtil's K is re-derived here
           from the workbook with SolUtil's formulas and constants (read from its source file) and must agree
  pandapipes  (policy_v2 import) the OpenModelica heat-transfer net delta_2sinks of pandapipes 0.16.0 (BSD 3-Clause)
           and the census of the independent loops of every reference net it ships (import_v2/ext_pandapipes_0.16.0/,
           every file checked against the pinned MANIFEST.json and the wheel's RECORD); the net JSON is parsed as
           data with the json module (never with pandapipes)
  synthetic  (policy_v2 import) the 4 x 4 and 5 x 5 grids of cases/s6/tools/gen_s6_synthetic_grids.py (sha256
           pinned in REPO_PINNED_TOOLS); no input from DIR
--matpower-case118: MATPOWER's data/case118.m (pinned: MATPOWER_CASE118_SHA256), only to record how the wgu
118-bus data differs from it.

Each output records the LF-normalised sha256 of this file and of the readers it used; cases/tests/test_s6_benchmarks.py
checks the recorded converter hash against this file, so a change here needs a rebuild (the command above, on the
machine that holds DIR). Consistency checks of the converted data (load return equation, node continuity, slack
power) are computed here and recorded in each file's evidence list; an inconsistency stops the build.
"""
from __future__ import annotations

import argparse
import base64
import datetime
import hashlib
import io
import json
import math
import platform
import re
import sys
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
CONVERTER_REL = "cases/s6/tools/build_s6_benchmarks.py"
FORMAT, FORMAT_VERSION = "ai4r-s6-benchmark-case", 1
WGU_COMMIT = "f56d782ba3188c1f1909ee06fc72f3ccb0631d0f"
WGU_URL = "https://github.com/wgu-101/IES-benchmark-cases"
WGU_CP_J_KGK = 4182.0
SCOUT_RECORD = "design_claude_2026-10-25/experiments/s6_xval/scout_result.json"
CC_BY_4_URL = "https://creativecommons.org/licenses/by/4.0/"

# sha256 of every input read or executed (paths relative to --xval; *.py with CRLF normalised to LF, others raw
# bytes). The files these manifests list (Barry PDF/text dumps, wgu Git-LFS workbooks) are checked against them.
# A pin is changed only after the input change has been reviewed; then every case file is rebuilt.
PINNED_INPUTS = {
    "benchmarks_barry/json/MANIFEST.json": "64f32b30099a8b0ae10086a8a8e8be434c8406d5e7bfc2c672b7707f461ceb12",
    "benchmarks_wgu101/scripts/wgu_reader.py": "5588601714f05c87690244f95b9f68077db0d6cf92245c71f39b015e9bd7a359",
    "benchmarks_wgu101/scripts/xlsx_lite.py": "10e72fc5d6fd2790e1c119de9e150e6dffb6d3c1ae621f92571844205526f502",
    "benchmarks_wgu101/out/sweep_summary.json": "7506b86d872189aaa75b9777bd933be19d21d062a3ebaf37669d05e0c6d01916",
    "benchmarks_wgu101/out/lfs_manifest.json": "8c45956164f9ac128d96f7fb35243f6611d809e0384b7c0bd0000d102d2c7adf",
    "benchmarks_wgu101/out/lfs_manifest_b2.json": "55e7ae8f4c84c0b84a03f820223a7db495e900421bc1883f834d304a9d41cfba",
    "benchmarks_wgu101/out/lfs_manifest_b3.json": "2617991f406ededea874e1eb4f514b69dcba9cc428042d2e1ee44d3039d010aa",
    "benchmarks_wgu101/out/lfs_manifest_b4.json": "86e728d69ecfcba7e6783e901f5ebf91423d70abbaa2826daefa853585d3910a",
    "benchmarks_wgu101/ext_IES-benchmark-cases/LICENSE": "c42e8ed3e5d215c445adf46f679847aed3db7109aeda1c741e14c37675d7f258",
    "honglin/out/d1_heat_network.json": "135d0ac01bc8da46f73939f5dfe1fdba6a53409b922b6f8e7f919052eed82ffb",
    "honglin/out/d1_heat_solution.json": "34f76ca54d21aeb84bd5795c183b6493c4a5830a504e8866bdb4a318e2104fd0",
    "honglin/tools/export_d1.py": "1a8058404d18d86360922d02b1e93f5730519b448abe78b8170be0f51b52534b",
    # policy_v2 imports: the manifest pins every file under import_v2/ (SolUtil and pandapipes package files, the
    # SolUtil K export and its script)
    "import_v2/MANIFEST.json": "7610740241c544fd50c6d6172d9c30a772c810ecdde1fbe48351ee733acec0ec",
}
MATPOWER_CASE118_SHA256 = "bc2e6f22b4b9e776572885ee4b50e4f4ab2ee0c5577e9126e86d906f14c4b5f7"
# the SolUtil workbook as policy_v1 registered it (barry_solutil/test_workbook data_source)
SOLUTIL_WORKBOOK_SHA256 = "448b9d7b5ad6e632239fa24f71e3863346b61eb3505566cdbc41efb6308fe662"
# repository tools this converter executes (LF-normalised sha256, checked before use)
REPO_PINNED_TOOLS = {
    "cases/s6/tools/gen_s6_synthetic_grids.py": "d1efdbd1e8394b22fb1a764bc8b7210e2b264e70ba468e3a275fbb8b4f76014d",
}


class BuildError(RuntimeError):
    """An input hash or a consistency check failed: nothing further is written."""


# ----------------------------------------------------------------------------------------------- helpers
def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for blk in iter(lambda: fh.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def sha256_text_lf(p: Path) -> str:
    """sha256 of a text file with CRLF normalised to LF (the repository stores text with LF, .gitattributes)."""
    return sha256_bytes(Path(p).read_bytes().replace(b"\r\n", b"\n"))


def pinned_sha(rel: str, data: bytes) -> str:
    """sha256 as PINNED_INPUTS defines it: *.py with CRLF normalised to LF, every other file raw."""
    return sha256_bytes(data.replace(b"\r\n", b"\n") if rel.endswith(".py") else data)


def read_pinned(xval: Path, rel: str) -> bytes:
    """The bytes of input `rel` (relative to --xval) after checking them against PINNED_INPUTS: read once, checked,
    then used, so the file cannot change between the check and the use."""
    need(rel in PINNED_INPUTS, f"input {rel} has no pin in PINNED_INPUTS ({CONVERTER_REL})")
    p = xval / rel
    need(p.is_file(), f"input {rel} not found under {xval}")
    data = p.read_bytes()
    h = pinned_sha(rel, data)
    need(h == PINNED_INPUTS[rel], f"input {rel}: sha256 {h} != pinned {PINNED_INPUTS[rel]}. Review the change, then "
                                  f"rebuild the pin (PINNED_INPUTS in {CONVERTER_REL}) and every case file")
    return data


def load_pinned_module(name: str, xval: Path, rel: str, provides: dict | None = None):
    """Execute the VERIFIED bytes of the pinned module `rel` as module `name` (no import from disk, no cached .pyc).
    `provides` maps module names the code imports to already verified modules; sys.path and sys.modules are
    restored afterwards, so a path the module inserts cannot shadow a later import."""
    src = read_pinned(xval, rel)
    path = xval / rel
    mod = types.ModuleType(name)
    mod.__file__ = str(path)
    saved_path, saved_mods = list(sys.path), {}
    for k, m in {**(provides or {}), name: mod}.items():
        saved_mods[k] = sys.modules.get(k)
        sys.modules[k] = m
    try:
        exec(compile(src, str(path), "exec"), mod.__dict__)
    finally:
        sys.path[:] = saved_path
        for k, m in saved_mods.items():
            if m is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = m
    return mod


def reader_record(rel: str, note: str) -> dict:
    return {"path": rel, "sha256": PINNED_INPUTS[rel], "note": note}


def write_json(path: Path, obj) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, indent=1, ensure_ascii=False) + "\n"
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return sha256_bytes(text.encode("utf-8"))


def need(cond: bool, msg: str) -> None:
    if not cond:
        raise BuildError(msg)


def canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def sci(x: float) -> str:
    """Two significant digits in short scientific notation: 4.738e-09 -> '4.7e-9', 375963.1 -> '3.8e5'."""
    m = re.fullmatch(r"(-?[0-9]\.[0-9])e([+-])([0-9]+)", f"{x:.1e}")
    return f"{m.group(1)}e{'-' if m.group(2) == '-' else ''}{int(m.group(3))}"


def half_unit(x: float) -> float:
    """Half a unit of the last printed digit of a number transcribed as its shortest repr (0.8099 -> 5e-05)."""
    s = repr(float(x))
    need("e" not in s, f"half_unit: {s} is not a plainly printed number")
    return 0.5 * 10.0 ** -len(s.split(".")[1]) if "." in s else 0.5


def converter_block(command: str, readers: list) -> dict:
    return {"path": CONVERTER_REL, "sha256": sha256_text_lf(Path(__file__)), "command": command, "readers": readers,
            "python": f"{platform.python_implementation()} {platform.python_version()}"}


def loop_from_nodes(seq: list, pipes: list) -> dict:
    """Loop record (nodes, pipes, signs) from a closed node sequence; sign +1 when the pipe points along the sequence."""
    out = {"nodes": list(seq), "pipes": [], "signs": []}
    for a, b in zip(seq, seq[1:]):
        hit = [p for p in pipes if {p["from"], p["to"]} == {a, b}]
        need(len(hit) == 1, f"loop step {a}->{b}: {len(hit)} pipes")
        out["pipes"].append(hit[0]["id"])
        out["signs"].append(1 if hit[0]["from"] == a else -1)
    return out


# ----------------------------------------------------------------------------------------------- Barry Island
BARRY_FILES = ["json/barry_paper.json", "paper_text/liu2016_apen162_1238.pdf", "paper_text/table4_p1249_leftcol.txt",
               "paper_text/p1247_1248.txt", "paper_text/liu2016_full_layout.txt", "paper_text/p11.svg",
               "paper_text/fig12c-11.png", "paper_text/fig12d-11.png", "ext_PaperDT/BarryIsland.xlsx"]
BARRY_CITATION = ("X. Liu, J. Wu, N. Jenkins, A. Bagdanavicius, Combined analysis of electricity and heat networks, "
                  "Applied Energy 162 (2016) 1238-1250, doi:10.1016/j.apenergy.2015.01.102")
# Fig. 12(c) labels absent from the PDF text layer (rotated labels): checked on the rendered figure fig12c-11.png
BARRY_IMAGE_ONLY = {"4.7977", "0.8805", "3.4848"}


def parse_table4(text: str) -> list:
    rows = []
    for line in text.splitlines():
        m = re.match(r"^\s+(\d\d)\s+(\d\d)\s+(\d\d?)\s+([\d.]+)\s+(\d+)\s+([\d.]+)\s+([\d.]+)\s*$", line)
        if m:
            rows.append((int(m.group(1)), int(m.group(2)), int(m.group(3)), float(m.group(4)), float(m.group(5)),
                         float(m.group(6)), float(m.group(7))))
    return rows


def build_barry(xval: Path, out_dir: Path, built_date: str, command: str) -> dict:
    b = xval / "benchmarks_barry"
    man = json.loads(read_pinned(xval, "benchmarks_barry/json/MANIFEST.json").decode("utf-8"))
    src_hash, src_bytes = {}, {}
    for rel in BARRY_FILES:
        data = (b / rel).read_bytes()          # read once: the checked bytes are the bytes used
        h = sha256_bytes(data)
        need(h == man["files"][rel], f"barry: {rel} sha256 {h} != MANIFEST {man['files'][rel]}")
        src_hash[rel], src_bytes[rel] = h, data
    paper = json.loads(src_bytes["json/barry_paper.json"].decode("utf-8"))
    net, pub = paper["network"], paper["published_results"]
    # Table 4 re-parsed from the pdftotext dump must equal the JSON pipe table
    t4 = parse_table4(src_bytes["paper_text/table4_p1249_leftcol.txt"].decode("utf-8"))
    need(len(t4) == 32, f"barry: Table 4 parse gave {len(t4)} rows")
    for row, p in zip(t4, net["pipes"]):
        need(row == (p["pipe"], p["from"], p["to"], p["L_m"], p["D_mm"], p["lambda_W_per_mK"], p["rough_mm"]),
             f"barry: Table 4 row {row} != JSON {p}")
    # Fig. 10 load labels: the text layer of pp. 1247-1248 holds each label exactly as often as the JSON uses it
    page = src_bytes["paper_text/p1247_1248.txt"].decode("utf-8", errors="replace")
    layout = src_bytes["paper_text/liu2016_full_layout.txt"].decode("utf-8", errors="replace")
    loads = [n["load_MWth"] for n in net["nodes"] if n["load_MWth"] > 0]
    for lab in ("0.107", "0.145", "0.0805"):
        need(page.count(lab) == sum(1 for x in loads if f"{x:g}" == lab), f"barry: load label {lab} count")
    need(abs(sum(loads) - 2.164) < 1e-12, "barry: total load != 2.164 MWth")
    # every published number is in the text layer, except the rotated Fig. 12(c) labels checked on the image
    pf, od = pub["power_flow_sources_Fig12a"], pub["optimal_dispatch_sources_Fig12b"]
    numbers = [f"{x['m']:.4f}" for x in pub["pipe_mass_flows_Fig12c"]["flows"]]
    numbers += [f"{pf[s][k]:.4f}" for s in ("Source1", "Source2", "Source3") for k in ("P_MWe", "Phi_MWth")
                if pf[s][k] not in (0.3, 0.5)]
    numbers += [f"{od[s][k]:.4f}" for s in ("Source1", "Source2", "Source3") for k in ("P_MWe", "Phi_MWth")]
    missing = sorted({x for x in numbers if x not in layout} - BARRY_IMAGE_ONLY)
    need(not missing, f"barry: published numbers not in the text layer: {missing}")

    pipes = [{"id": p["pipe"], "from": p["from"], "to": p["to"], "L_m": p["L_m"], "D_mm": p["D_mm"],
              "lambda_W_mK": p["lambda_W_per_mK"], "rough_mm": p["rough_mm"]} for p in net["pipes"]]
    role = {"source_heat_slack": "slack_source", "source": "source", "load": "load", "junction": "junction"}
    nodes = []
    for n in net["nodes"]:
        rec = {"id": n["node"], "role": role[n["role"]]}
        if n["load_MWth"] > 0:
            rec["load_MW"] = n["load_MWth"]
        nodes.append(rec)
    loop = loop_from_nodes([31, 7, 5, 11, 13, 14, 19, 22, 25, 28, 31], pipes)
    orient = {p["id"]: (p["from"], p["to"]) for p in pipes}

    def flow(f):
        a, b_ = f["dir"]
        need(set(orient[f["pipe"]]) == {a, b_}, f"barry: flow direction {f}")
        sgn = 1.0 if orient[f["pipe"]] == (a, b_) else -1.0
        return {"pipe": f["pipe"], "m_kg_s": sgn * f["m"], "flow_from": a, "flow_to": b_}

    flows = [flow(f) for f in pub["pipe_mass_flows_Fig12c"]["flows"]]
    rev = sorted(f["pipe"] for f in flows if f["m_kg_s"] < 0)
    need(rev == [6, 24, 27], f"barry: reversed set {rev}")
    tree_ids, loop_ids = {1, 4}, set(loop["pipes"])
    need({f["pipe"] for f in flows} == tree_ids | loop_ids, "barry: Fig. 12(c) pipes != tree {1, 4} + loop pipes")
    tsr = pub["node_temperatures_Fig12d"]
    src_tot = round(pf["Source1"]["Phi_MWth"] + pf["Source2"]["Phi_MWth"] + pf["Source3"]["Phi_MWth"], 4)
    loss = round(src_tot - pf["Load"]["Phi_MWth"], 4)
    # half unit of the derived loss: the half units of the four printed terms added (policy Tier C rule input)
    loss_terms = [pf["Source1"]["Phi_MWth"], pf["Source2"]["Phi_MWth"], pf["Source3"]["Phi_MWth"], pf["Load"]["Phi_MWth"]]
    loss_half = sum(half_unit(x) for x in loss_terms)
    el = net["electric"]
    bus_order = ["i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix"]
    a12 = "Fig. 12(a), journal p. 1248 (bar labels; text p. 1249: Phi_CHP1 = 1.0553 MWth, P_CHP2 = 0.5000 MWe)"
    stop = ("integrated method: max|dF| < 1e-3 (p. 1245); decomposed method: |dPhi_source2| < 1e-3 (p. 1243); "
            "SINCAL (heat) and IPSA (electric) agreement at 1e-3 (p. 1249)")
    case = {
        "format": FORMAT, "format_version": FORMAT_VERSION,
        "case_id": "barry_liu2016/paper",
        "title": "Barry Island electricity and district-heating networks (Liu et al. 2016), paper configuration",
        "carriers": ["heat", "electric"],
        "description": ("The published Barry Island case: 32-node, 32-pipe heat network with one loop (Table 4, Fig. 10), "
                        "a 9-bus 11 kV grid (Sec. 6.1.1, Fig. 11) and three CHP units; published answers of Fig. 12 "
                        "(power flow, optimal dispatch, main-route pipe flows, digitized route temperatures) and the "
                        "iteration counts of Sec. 6.2. This is the only Barry Island version with independently "
                        "published answers; the PaperDT and SolUtil workbooks are different variants (not included)."),
        "provenance": {
            "licence": {
                "spdx": "CC-BY-4.0", "public": True, "release_decision": "keep_notice",
                "removable_for_public_release": True,
                "terms": "Open access article under CC BY 4.0 (journal p. 1238); the numbers are transcribed from the "
                         "article's Table 4 and Figs. 10-12 and keep that licence.",
                "attribution": BARRY_CITATION + ". Transcribed and digitized by the AI4R-IES134 project; changes: "
                               "units in key names, pipe flows signed in the Table 4 orientation, heat injections "
                               "positive.",
                "notice_file": "cases/benchmarks/barry_liu2016/NOTICE.txt",
                "components": [{"spdx": "CC-BY-4.0", "holder": "The Authors (Elsevier Ltd., publisher)",
                                "scope": "all numbers in this file", "attribution": BARRY_CITATION}]},
            "sources": [
                {"source_id": "liu2016", "kind": "publication", "title": BARRY_CITATION,
                 "doi": "10.1016/j.apenergy.2015.01.102", "path": "benchmarks_barry/paper_text/liu2016_apen162_1238.pdf",
                 "sha256": src_hash["paper_text/liu2016_apen162_1238.pdf"],
                 "note": "Zotero item DBT2EAGG (attachment T8CJBBHY); journal page = PDF page + 1237"},
                {"source_id": "liu2016_table4_text", "kind": "scout_artifact",
                 "title": "pdftotext -layout dump of Table 4 (PDF page 12 left column)",
                 "path": "benchmarks_barry/paper_text/table4_p1249_leftcol.txt",
                 "sha256": src_hash["paper_text/table4_p1249_leftcol.txt"]},
                {"source_id": "liu2016_pages_text", "kind": "scout_artifact",
                 "title": "pdftotext dump of journal pp. 1247-1248 (Fig. 10 labels, Fig. 12(a)/(b) labels)",
                 "path": "benchmarks_barry/paper_text/p1247_1248.txt", "sha256": src_hash["paper_text/p1247_1248.txt"]},
                {"source_id": "liu2016_fig12_svg", "kind": "scout_artifact",
                 "title": "pdftocairo -svg of PDF page 11 (Fig. 12(d) vector polylines)",
                 "path": "benchmarks_barry/paper_text/p11.svg", "sha256": src_hash["paper_text/p11.svg"]},
                {"source_id": "liu2016_fig12c_png", "kind": "scout_artifact",
                 "title": "rendered Fig. 12(c) (flow labels 4.7977, 0.8805, 3.4848 are rotated and absent from the "
                          "text layer; read from this image)",
                 "path": "benchmarks_barry/paper_text/fig12c-11.png", "sha256": src_hash["paper_text/fig12c-11.png"]},
                {"source_id": "barry_paper_json", "kind": "scout_artifact",
                 "title": "parsed paper configuration (benchmarks_barry/scripts/parse_barry.py)",
                 "path": "benchmarks_barry/json/barry_paper.json", "sha256": src_hash["json/barry_paper.json"]},
                {"source_id": "paperdt_workbook", "kind": "git_file",
                 "title": "rzyu45/PaperDT_supplementary_materials BarryIsland.xlsx (MIT), used only for the inferred "
                          "Ta (its 'Outdoor Temp.' column); not a data source of this file",
                 "url": "https://github.com/rzyu45/PaperDT_supplementary_materials",
                 "commit": man["repo"]["commit"], "path": "BarryIsland.xlsx",
                 "sha256": src_hash["ext_PaperDT/BarryIsland.xlsx"]}],
            "converter": converter_block(command, [
                {"path": "benchmarks_barry/scripts/parse_barry.py",
                 "sha256": man["files"]["scripts/parse_barry.py"],
                 "note": "scouting round's parser that wrote barry_paper.json (Table 4, Fig. 10 labels, SVG digitizing)"}]),
            "built_date": built_date,
            "scouting_record": {"path": SCOUT_RECORD, "note": "entry 2 (Barry scout) and entry 5 (critic, gap G1)"},
            "evidence": [
                "[R] Table 4 re-parsed from table4_p1249_leftcol.txt equals barry_paper.json for all 32 pipes "
                "(this converter)",
                "[R] Fig. 10 load labels 0.107 / 0.145 / 0.0805 occur 13 / 2 / 6 times in the text layer of "
                "pp. 1247-1248, as in the 21 loads here; total 2.164 MWth (stated in Sec. 6.1.2)",
                "[R] every Fig. 12(a)/(b)/(c) number is in the text layer except the rotated labels 4.7977, 0.8805 "
                "and 3.4848 (this converter)",
                "[F] fig12c-11.png: the twelve flow labels and arrow directions of Fig. 12(c), including 4.7977 "
                "(pipe 1, 1->2), 0.8805 (pipe 6, 7->5) and 3.4848 (pipe 10, 5->11), read on the rendered figure "
                "(POL, 2026-10-26)",
                "[R] Fig. 12(d) values are the plotted vertices mapped through the dashed grid lines; axis-fit "
                "residual 6.4e-5 K (supply), 9e-6 K (return) (scouting, parse_barry.py)",
                "[R] with Ta = 10 degC, alpha = 0, U = lambda/(pi D) and load_return 'mix', iescore ThermalNet "
                "gives slack 0.81004 MW (0.8099 published), loss 0.0810, reversed {6, 24, 27}, tree flows within "
                "5e-4 kg/s; loop flows depend on the unpublished friction law (scouting: "
                "benchmarks_barry/json/thermalnet_check.json, friction_check.json)"]},
        "model": {
            "heat": {
                "regulation": "hydraulic_solve", "friction_law": "not_published",
                "friction_detail": "h_f = K m|m| (Eq. 3); the friction factor law and viscosity are given only in "
                                   "Liu's PhD thesis (ref. [34], Cardiff 2013, restricted). Friction-sensitive answers "
                                   "(loop flows) are report-only in policy_v1; the code-vs-code gate BARRY-A-FROZENK "
                                   "freezes one per-pipe K for every code (policy_v1 run setting).",
                "local_loss_alpha_dimless": 0.0, "heat_loss_law": "exp_lambda_per_length",
                "heat_loss_formula": "T_end - Ta = (T_start - Ta) exp(-lambda L / (cp |m|)), lambda in W/(m K) per "
                                     "metre of pipe (Eqs. 6-7, p. 1241); iescore equivalent U = lambda / (pi D)",
                "load_return": "mix",
                "load_return_note": "load outlet water at To mixes into the return network (Eq. 8, Fig. 3); loads at "
                                    "the non-leaf nodes 7, 11 and 14",
                "slack_node": 1, "slack_convention": "no_supply_inflow",
                "slack_convention_note": "node 1 (Source 2) is a leaf source: its only pipe (1) leaves it, so pin and "
                                         "mix coincide",
                "slack_power_definition": "nodal",
                "sign_convention": "injection_MW > 0 = heat supplied to the network; load_MW > 0 = heat withdrawn; "
                                   "m_kg_s signed in the from->to orientation of Table 4",
                "Ta_C": 10.0, "cp_J_kgK": 4182.0, "rho_kg_m3": None, "nu_m2_s": None, "g_m_s2": None,
                "Ts_supply_C": 70.0, "To_load_C": 30.0, "solver_stop_published": stop},
            "electric": {
                "formulation": "AC power flow; 9 buses i..ix at 11 kV, base 1 MVA; bus ix slack (theta = 0, "
                               "|V| = 1.02), buses vii and viii PV (|V| = 1.05); loads at unity power factor",
                "base_MVA": 1.0, "base_MVA_status": "stated", "slack_bus": "ix",
                "note": "Sec. 6.1.1 and Fig. 11, journal pp. 1246-1247"},
            "coupling": {
                "units": [
                    {"unit": "Source1", "heat_node": 31, "bus": "ix", "unit_type": "gas turbine CHP",
                     "role": "electric slack; heat output Phi1 = c_m1 P1", "heat_to_power_ratio_cm_dimless": 1.3,
                     "anchor": "Sec. 6.1.1, 6.1.3 (Eq. 29), Table 3: p. 1246"},
                    {"unit": "Source2", "heat_node": 1, "bus": "vii", "unit_type": "extraction steam turbine CHP",
                     "role": "heat slack; P2 = P_con2 - Phi2 / Z2 (PV bus)", "Z_ratio_dimless": 8.1,
                     "P_con_MW": 0.6, "anchor": "Sec. 6.1.2-6.1.3 (Eq. 30), Table 3: p. 1246"},
                    {"unit": "Source3", "heat_node": 32, "bus": "viii", "unit_type": "reciprocating engine CHP",
                     "role": "PV bus with fixed P3; Phi3 = c_m3 P3", "heat_to_power_ratio_cm_dimless": 1.0 / 0.79,
                     "P_fixed_MW": 0.3, "anchor": "Sec. 6.1.3 (Eq. 31), p. 1248"}],
                "note": "pump power Pp of Eq. 20 is not given; Fig. 12(a) is consistent with Pp = 0"}},
        "constants": [
            {"name": "Ta_C", "value": 10.0, "status": "inferred", "evidence_class": "W",
             "evidence": "not stated in the paper (Eq. 6 uses Ta symbolically); 10 degC is the PaperDT workbook's "
                         "'Outdoor Temp.' (25 rows, all 10) and reproduces the published slack heat and loss; fits: "
                         "slack heat 10.07 +/- 0.03, supply temperatures 10.37 (scouting thermalnet_check.json)"},
            {"name": "cp_J_kgK", "value": 4182.0, "status": "stated", "evidence_class": "F",
             "evidence": "Cp = 4.182e-3 MJ/(kg degC)", "anchor": "Eq. (5) text, p. 1241"},
            {"name": "Ts_supply_C", "value": 70.0, "status": "stated", "evidence_class": "F",
             "evidence": "supply temperature at the sources", "anchor": "Sec. 6.1.2, p. 1246"},
            {"name": "To_load_C", "value": 30.0, "status": "stated", "evidence_class": "F",
             "evidence": "load outlet temperature", "anchor": "Sec. 6.1.2, p. 1246"},
            {"name": "local_loss_alpha_dimless", "value": 0.0, "status": "assumed", "evidence_class": "S",
             "evidence": "Eq. 3 has no local-loss factor; a uniform factor would not change the single-loop split"},
            {"name": "rho_kg_m3", "value": 977.8, "status": "assumed", "evidence_class": "S",
             "evidence": "water near 70 degC; used only to compute the frozen K of BARRY-A-FROZENK (policy_v1)"},
            {"name": "nu_m2_s", "value": 4.13e-7, "status": "assumed", "evidence_class": "S",
             "evidence": "physical kinematic viscosity of water near 70 degC, used only for the frozen K of "
                         "BARRY-A-FROZENK; NOT the scouting best fit 2.9e-7 (which was tuned to the loop flows)"},
            {"name": "transformer_z_pu", "value": 0.012, "status": "derived", "evidence_class": "S",
             "evidence": "z = 18 % on 15 MVA = 0.18 * (1 / 15) on the 1 MVA base; X/R = 15 gives "
                         "r = 0.012 / sqrt(226) = 7.98e-4 pu, x = 0.01197 pu (the PaperDT workbook uses r 0.0008, "
                         "x 0.012)"},
            {"name": "cable_Zbase_ohm", "value": 121.0, "status": "derived", "evidence_class": "S",
             "evidence": "(11 kV)^2 / 1 MVA"},
            {"name": "pump_power_MW", "value": 0.0, "status": "assumed", "evidence_class": "S",
             "evidence": "Pp of Eq. 20 is never given; Fig. 12(a) is consistent with negligible pump power"}],
        "network": {
            "heat": {"id_note": "node and pipe numbers of Table 4 and Fig. 10 (1-based)", "nodes": nodes,
                     "pipes": pipes, "loops": [loop]},
            "electric": {
                "format": "physical_lines", "base_MVA": el["base_MVA"], "base_kV": el["base_kV"], "buses": bus_order,
                "cable_r_ohm_km": el["cable_ohm_per_km"][0], "cable_x_ohm_km": el["cable_ohm_per_km"][1],
                "lines": [{"from_bus": a, "to_bus": c, "length_m": float(ln)} for a, c, ln in el["lines_m"]],
                "transformers": [{"from_bus": "ix", "to_bus": "ii", "S_MVA": 15.0, "z_pct": 18.0,
                                  "X_over_R_dimless": 15.0, "rating_kV": "33/11.5"}],
                "loads": [{"bus": k, "P_MW": v, "power_factor_dimless": el["power_factor"]}
                          for k, v in el["loads_MW"].items()],
                "voltage_setpoints": [{"bus": "ix", "Vm_pu": 1.02}, {"bus": "vii", "Vm_pu": 1.05},
                                      {"bus": "viii", "Vm_pu": 1.05}],
                "slack_bus": "ix"}},
        "states": [
            {"state_id": "sincal_heat_only",
             "description": "Heat network alone in the paper's SINCAL validation set-up (p. 1249): Source 1 heat "
                            "fixed at the combined-analysis value, Source 3 at its Eq. (31) value, node 1 (Source 2) "
                            "the heat slack.",
             "boundary": {"slack_node": 1, "heat_fixed_Ts": [{"node": 1, "Ts_C": 70.0}],
                          "heat_fixed_injection": [{"node": 31, "injection_MW": 1.0553},
                                                   {"node": 32, "injection_MW": 0.3797}],
                          "configuration": "sources supply at Ts = 70 degC; loads fixed in MWth with To = 30 degC"},
             "expected": [
                 {"gate_ids": ["BARRY-C-SLACK"], "tier": "C", "answer_kind": "published_figure_label",
                  "report_only": False, "anchor": a12, "printed_decimals": 4, "solver_stop": stop,
                  "heat_sources": [{"node": 1, "injection_MW": pf["Source2"]["Phi_MWth"], "definition": "nodal"}]},
                 {"gate_ids": ["BARRY-C-LOSS"], "tier": "C", "answer_kind": "derived_from_published",
                  "report_only": False, "half_unit_last_digit": loss_half, "solver_stop": stop,
                  "note": "derived from four printed numbers (three with 4 decimals, the load with 3): its half unit "
                          "is the sum of their half units, " + " + ".join(f"{half_unit(x):g}" for x in loss_terms),
                  "anchor": "Fig. 12(a) source heat 1.0553 + 0.8099 + 0.3797 minus the total load 2.164 MWth "
                            "(Sec. 6.1.2, p. 1246)",
                  "heat_totals": {"total_heat_loss_MW": loss, "total_source_MW": src_tot,
                                  "total_load_MW": pf["Load"]["Phi_MWth"]}},
                 {"gate_ids": ["BARRY-C-REVERSED"], "tier": "C", "answer_kind": "published_text",
                  "report_only": False,
                  "anchor": "p. 1248: pipes 6, 24 and 27 flow against the initial guess (Table 4 orientation); "
                            "Fig. 12(c) arrows",
                  "pipe_sets": [{"name": "reversed_vs_table4_orientation", "pipes": rev}]},
                 {"gate_ids": ["BARRY-C-TREE"], "tier": "C", "answer_kind": "published_figure_label",
                  "report_only": False, "printed_decimals": 4, "solver_stop": stop,
                  "anchor": "Fig. 12(c), journal p. 1248 (tree pipes 1 and 4 of the main route)",
                  "pipe_flows": [f for f in flows if f["pipe"] in tree_ids]},
                 {"gate_ids": ["BARRY-C-LOOP"], "tier": "C", "answer_kind": "published_figure_label",
                  "report_only": True, "printed_decimals": 4, "solver_stop": stop,
                  "anchor": "Fig. 12(c), journal p. 1248 (the ten loop pipes; friction-sensitive)",
                  "pipe_flows": [f for f in flows if f["pipe"] in loop_ids]},
                 {"gate_ids": ["BARRY-C-T-ROUTE"], "tier": "C", "answer_kind": "published_figure_digitized",
                  "report_only": True, "anchor": tsr["anchor"],
                  "note": "node 5 appears twice (route start and end via 31-7-5); the plotted return temperature "
                          "at node 1 (29.5886) contradicts the paper's own Phi2 and m1 (trap barry-node1-return)",
                  "node_temperature_route": {
                      "route_nodes": tsr["route_nodes"], "Ts_C": tsr["Ts_supply_degC"], "Tr_C": tsr["Tr_return_degC"],
                      "digitization_residual_supply_K": tsr["axis_fit_max_residual_degC"]["supply"],
                      "digitization_residual_return_K": tsr["axis_fit_max_residual_degC"]["return"]}}]},
            {"state_id": "ipsa_electric_only",
             "description": "Electric network alone in the paper's IPSA validation set-up (p. 1249): P2 = 0.5000 "
                            "MWe and P3 = 0.3 MWe fixed, bus ix the slack.",
             "boundary": {"electric_fixed_P": [{"bus": "vii", "P_MW": 0.5}, {"bus": "viii", "P_MW": 0.3}],
                          "configuration": "exact transformer from Sec. 6.1.1 (constants transformer_z_pu)"},
             "expected": [
                 {"gate_ids": ["BARRY-C-EL-IPSA"], "tier": "C", "answer_kind": "published_figure_label",
                  "report_only": False, "anchor": a12, "printed_decimals": 4, "solver_stop": stop,
                  "electric_sources": [{"bus": "ix", "P_MW": pf["Source1"]["P_MWe"]}]}]},
            {"state_id": "islanded_coupled_power_flow",
             "description": "Combined power flow of the islanded system (Sec. 6.2): Phi1 = 1.3 P1, "
                            "P2 = 0.6 - Phi2 / 8.1, P3 = 0.3, Phi3 = P3 / 0.79; electric slack at ix, heat slack at node 1.",
             "boundary": {"slack_node": 1, "electric_fixed_P": [{"bus": "viii", "P_MW": 0.3}],
                          "configuration": "coupling units of model.coupling; pump power neglected"},
             "expected": [
                 {"gate_ids": ["BARRY-C-COUPLED"], "tier": "C", "answer_kind": "published_figure_label",
                  "report_only": True, "anchor": a12, "printed_decimals": 4, "solver_stop": stop,
                  "electric_sources": [{"bus": "ix", "P_MW": pf["Source1"]["P_MWe"]},
                                       {"bus": "vii", "P_MW": pf["Source2"]["P_MWe"]},
                                       {"bus": "viii", "P_MW": pf["Source3"]["P_MWe"]}],
                  "heat_sources": [{"node": 31, "injection_MW": pf["Source1"]["Phi_MWth"]},
                                   {"node": 1, "injection_MW": pf["Source2"]["Phi_MWth"], "definition": "nodal"},
                                   {"node": 32, "injection_MW": pf["Source3"]["Phi_MWth"]}]},
                 {"gate_ids": ["BARRY-R-ITER"], "tier": "C", "answer_kind": "published_text", "report_only": True,
                  "anchor": pub["iterations"]["anchor"],
                  "iterations": [
                      {"problem": "power_flow", "method": "decomposed", "count": pub["iterations"]["power_flow"]["decomposed"]},
                      {"problem": "power_flow", "method": "integrated", "count": pub["iterations"]["power_flow"]["integrated"]},
                      {"problem": "optimal_dispatch", "method": "decomposed",
                       "count": pub["iterations"]["optimal_dispatch"]["decomposed"]},
                      {"problem": "optimal_dispatch", "method": "integrated",
                       "count": pub["iterations"]["optimal_dispatch"]["integrated"]},
                      {"problem": "five_node_example", "method": "decomposed",
                       "count": pub["iterations"]["five_node_example"]["decomposed"]},
                      {"problem": "five_node_example", "method": "integrated",
                       "count": pub["iterations"]["five_node_example"]["integrated"]}]}]},
            {"state_id": "optimal_dispatch",
             "description": "Simple optimal dispatch (Sec. 6.2, Eq. 32 costs); outside the S6 power-flow scope.",
             "boundary": {"configuration": "cost f = a P^2 + b P + c GBP/h with a = (0.2, 0.1, 0.4), "
                                            "b = (13, 12.5, 12), c = (50, 50, 50) for Sources 1-3 (Eq. 32, p. 1248)"},
             "expected": [
                 {"gate_ids": ["BARRY-R-OPF"], "tier": "C", "answer_kind": "published_figure_label",
                  "report_only": True, "anchor": od["anchor"], "printed_decimals": 4,
                  "dispatch": [{"unit": s, "P_MW": od[s]["P_MWe"], "Phi_MW": od[s]["Phi_MWth"],
                                "cost_GBP_h": od["cost_GBP_per_h"][s]} for s in ("Source1", "Source2", "Source3")],
                  "dispatch_totals": {"incremental_cost_GBP_MWh": od["incremental_cost_GBP_per_MWh"],
                                      "total_cost_GBP_h": od["cost_GBP_per_h"]["total"],
                                      "power_flow_total_cost_GBP_h": od["cost_GBP_per_h"]["power_flow_total"]}}]}],
        "data_traps": [
            {"trap_id": "barry-ta-not-stated", "evidence_class": "F",
             "description": "The ambient temperature is not stated in the paper.",
             "evidence": "liu2016_zotero_fulltext.txt: Ta appears only symbolically (Eq. 6)",
             "handling": "Ta = 10 degC inferred (constants); Ta-sensitive answers are report-only or carry the "
                         "Tier C tolerance of policy_v1"},
            {"trap_id": "barry-friction-unpublished", "evidence_class": "F",
             "description": "Friction law and viscosity are only in the restricted thesis [34].",
             "evidence": "liu2016_zotero_fulltext.txt Eq. 3 text; ORCA eprint 57830 restricted (scouting)",
             "handling": "loop flows report-only (BARRY-C-LOOP); code-vs-code with one frozen K (BARRY-A-FROZENK)"},
            {"trap_id": "barry-node1-return", "evidence_class": "R",
             "description": "Fig. 12(d) return temperature at node 1 (29.5886 degC) contradicts Phi2 = 0.8099 and "
                            "m1 = 4.7977, which imply 29.631-29.636 degC; every other return point agrees with the "
                            "model within 0.002 K.",
             "evidence": "scouting thermalnet_check.json Ta_10_detail (node 1 dTr +0.0425)",
             "handling": "route temperatures are report-only (BARRY-C-T-ROUTE)"},
            {"trap_id": "barry-source-nodes-text", "evidence_class": "F",
             "description": "Sec. 6.1.2 names the sources at nodes 1, 11 and 31; Table 4 and Fig. 10 put them at "
                            "1, 31 and 32 (node 32 feeds node 11).",
             "evidence": "liu2016_zotero_fulltext.txt:394 vs Table 4 rows 30-32",
             "handling": "Table 4 / Fig. 10 used"},
            {"trap_id": "barry-slack-labels", "evidence_class": "F",
             "description": "The Sec. 5 assumption labels Source 1 the heat slack and Source 2 the electric slack; "
                            "Table 3 and the case study use the reverse.",
             "evidence": "liu2016_zotero_fulltext.txt:214, 427-428", "handling": "case study used"},
            {"trap_id": "barry-pcon2-unit", "evidence_class": "F",
             "description": "Pcon2 is printed as '0.6 MWth' but is an electric power.",
             "evidence": "Sec. 6.1.3, p. 1246", "handling": "P_con_MW = 0.6 electric"},
            {"trap_id": "barry-fig12c-pipe14", "evidence_class": "F",
             "description": "Fig. 12(c) prints '41.8 m' (its length) on pipe 14 instead of a flow.",
             "evidence": "fig12c-11.png", "handling": "no published flow for pipe 14"},
            {"trap_id": "barry-transformer-tap", "evidence_class": "S",
             "description": "The 33/11.5 kV transformer is given by S, z and X/R only; no off-nominal ratio is "
                            "modelled (the PaperDT workbook also encodes r and x only).",
             "evidence": "Sec. 6.1.1; scouting barry_repo.json Grid sheet", "handling": "tap ratio 1"}],
        "variants_not_included": [
            {"variant_id": "paperdt_workbook", "sha256": src_hash["ext_PaperDT/BarryIsland.xlsx"],
             "description": "rzyu45/PaperDT_supplementary_materials BarryIsland.xlsx (MIT, commit c1ef6be): every "
                            "diameter is exactly 4x Table 4, mass flows are unsigned, and its heat solution is not a "
                            "Liu-model steady state of its own data (scouting repo_check.json); its Grid sheet holds "
                            "a solved 9-bus operating point that iescore electric reproduces at 8 decimals",
             "why_not_included": "different network (4x D) and no reproducible heat answer; usable later as an "
                                 "electric code-vs-code variant, to be imported as its own case if needed"},
            {"variant_id": "solutil_test_workbook",
             "sha256": "448b9d7b5ad6e632239fa24f71e3863346b61eb3505566cdbc41efb6308fe662",
             "description": "rzyu45/SolUtil (MIT, commit cfe3f09) SolUtil/energyflow/test/test_dhs_flow/"
                            "BarryIsland.xlsx: D 4x Table 4, per-node load_fac 4.09-5.76, slack 1.611 MW; its bench "
                            "sheet is SolUtil's own regression output, not Liu's numbers (critic gap G1)",
             "why_not_included": "code-vs-code variant of the same Gu-group lineage; to be imported as its own case "
                                 "for the critic's step 4(b) re-run"},
            {"variant_id": "wgu101_hs1",
             "description": "wgu-101 HS1 is a re-dimensioned and re-dispatched Barry Island: same 32 pipes and "
                            "lambda, L x2.2 (pipe 14 x4.59), D x1.23-5, loads x12.6, three extra leaf nodes, slack "
                            "at node 31, Ta = 0 (critic out/wgu_hs1_vs_barry_paper.txt)",
             "why_not_included": "included separately as wgu101/HS1 (not an independent topology)"}],
        "notes": [
            "Published answers carry the authors' 1e-3 stopping tolerance and 4 printed decimals; the policy_v1 Tier C "
            "tolerance is the larger of half a unit of the last printed digit (5e-5) and that eps (1e-3).",
            "Only the friction-insensitive answers (slack heat, total loss, reversed set, tree flows p1 and p4) and "
            "the electric slack are gated against the paper; loop flows, route temperatures, iteration counts, the "
            "coupled power flow (optional S6 step 9) and the optimal dispatch are report-only.",
            "The paper states agreement with PSS SINCAL (heat) and IPSA (electric) at 1e-3 precision (p. 1249)."]}
    write_json(out_dir / "barry_liu2016_paper.json", case)
    return case


# ----------------------------------------------------------------------------------------------- wgu-101
WGU_HEAT_SYS = "System data/Data of heating system.xlsx"
WGU_GAS_SYS = "System data/Data of gas system.xlsx"
WGU_POWER_SYS = "System data/Data of power system.xlsx"
WGU_HEAT_RES = "Data of HS in Section V.C&D/HS-Model/Case{k}-Result.xlsx"
WGU_GAS_RES = "Data of GS in Section V.A&B/M2-GS/Case{k}-Result.xlsx"
WGU_PAPER = ("S. Zhang, W. Gu et al., Analysis for Integrated Energy System: Benchmarking Methods and "
             "Implementation, Energy Internet 2024, doi:10.1049/ein2.12002")
GASLIB_CITATION = ("M. Schmidt, D. Assmann, R. Burlacu, J. Humpola, I. Joormann, N. Kanelakis, T. Koch, D. Oucherif, "
                   "M. E. Pfetsch, L. Schewe, R. Schwarz, M. Sirvent, GasLib - A Library of Gas Network Instances, "
                   "Data 2(4):40, 2017, doi:10.3390/data2040040")
GASLIB_ORIGIN = {"GS1": "GasLib-11", "GS3": "GasLib-134"}


def lfs_oids(xval: Path) -> dict:
    oids = {}
    out_dir = xval / "benchmarks_wgu101" / "out"
    found = sorted(f"benchmarks_wgu101/out/{f.name}" for f in out_dir.glob("lfs_manifest*.json"))
    pinned = sorted(k for k in PINNED_INPUTS if k.startswith("benchmarks_wgu101/out/lfs_manifest"))
    need(found == pinned, f"wgu: LFS manifests {found} != pinned {pinned}")
    for rel in pinned:
        f = xval / rel
        d = json.loads(read_pinned(xval, rel).decode("utf-8"))
        need(d.get("commit") in (WGU_COMMIT, WGU_COMMIT[:7]), f"{f.name}: commit {d.get('commit')}")
        for rel, it in d["files"].items():
            need(it.get("verified_sha256") is True, f"{f.name}: {rel} not verified at download")
            oids[rel] = (it["oid"], it["size"])
    return oids


def wgu_source(clone: Path, rel: str, oids: dict, sid: str) -> dict:
    p = clone / rel
    h, n = sha256_file(p), p.stat().st_size
    need(rel in oids, f"wgu: {rel} not in the LFS manifests")
    need((h, n) == tuple(oids[rel]), f"wgu: {rel} sha256/size {h}/{n} != LFS oid {oids[rel]}")
    return {"source_id": sid, "kind": "git_lfs_object", "title": f"wgu-101/IES-benchmark-cases: {rel}",
            "url": WGU_URL, "commit": WGU_COMMIT, "path": rel, "sha256": h, "bytes": n, "lfs_oid_sha256": oids[rel][0]}


def block_starts(wr, clone: Path, rel: str, sheet: str) -> list:
    """First time step of every block of identical boundary values (same rule as the scouting sweep)."""
    wb = wr.Workbook(str(clone / rel))
    seen, starts = None, []
    for r, row in wb.iter_rows(sheet):
        if r == 1:
            continue
        v = tuple(row[c] for c in sorted(row) if c > 1 and not isinstance(row[c], str))
        if v != seen:
            starts.append(int(row[1]))
            seen = v
    wb.close()
    return starts


def max_abs_diff(a: dict, b: dict) -> float:
    keys = set(a) & set(b)
    need(set(a) == set(b), "reference key sets differ between blocks")
    return max((abs(a[k] - b[k]) for k in keys), default=0.0)


HS1_FROM_LIU_CHANGES = ("changes by wgu-101 (recorded by the critic, critic/out/wgu_hs1_vs_barry_paper.txt): the same 32 "
                        "pipes by endpoints with the heat-loss coefficient given as R = 1/lambda, pipe lengths x2.2 "
                        "(pipe 14 x4.59), diameters x1.23-5, loads about x12.6, three extra leaf nodes, the type-I "
                        "slack at node 31, Ta = 0, quality regulation with prescribed flows and boundary series; "
                        "changes by this project: JSON conversion, sign conventions, distinct boundary states")


def wgu_common_provenance(sources: list, readers: list, command: str, built_date: str, gaslib: str | None,
                          evidence: list, from_liu: bool = False) -> dict:
    comps = [{"spdx": "MIT", "holder": "wgu-101 (Copyright (c) 2024)", "scope": "all data in this file",
              "attribution": f"{WGU_URL} commit {WGU_COMMIT}; please cite {WGU_PAPER}",
              "url": WGU_URL}]
    spdx, terms = "MIT", "MIT licence of wgu-101/IES-benchmark-cases (full text: cases/benchmarks/wgu101/LICENSE.wgu101.txt)."
    if from_liu:
        comps.append({"spdx": "CC-BY-4.0", "holder": "The Authors of Liu et al. 2016 (Elsevier Ltd., publisher)",
                      "scope": "network topology and pipe data: HS1 is an adaptation of the Barry Island network of "
                               "Liu et al. 2016 (Table 4); " + HS1_FROM_LIU_CHANGES,
                      "attribution": BARRY_CITATION, "url": CC_BY_4_URL})
        spdx = "MIT AND CC-BY-4.0"
        terms += (" The network is an adaptation of the Barry Island network of " + BARRY_CITATION + ", an open-access "
                  "article under the Creative Commons Attribution 4.0 International licence (" + CC_BY_4_URL + "): "
                  "redistribution and adaptation allowed with attribution and an indication of changes; "
                  + HS1_FROM_LIU_CHANGES + ".")
    if gaslib:
        comps.append({"spdx": "CC-BY-3.0", "holder": "GasLib authors (Zuse Institute Berlin et al.)",
                      "scope": f"network topology and pipe data: the wgu-101 paper takes GS Case 1 and Case 3 from "
                               f"GasLib; the instance ({gaslib}) is inferred from the node count, not stated",
                      "attribution": GASLIB_CITATION, "url": "https://gaslib.zib.de/"})
        spdx = "MIT AND CC-BY-3.0"
        terms += (f" The network derives from GasLib ({gaslib}), Creative Commons Attribution 3.0 Unported "
                  "(gaslib.zib.de): redistribution and adaptation allowed with attribution and an indication of "
                  "changes; changes by wgu-101 (compressors as nodal ratios, constant friction 0.03, boundary "
                  "series, MPa and kg/s) and by this project (JSON conversion, sign conventions, distinct states).")
    return {"licence": {"spdx": spdx, "public": True, "release_decision": "keep_notice",
                        "removable_for_public_release": True, "terms": terms,
                        "attribution": f"Data from {WGU_URL} (commit {WGU_COMMIT[:7]}), MIT, Copyright (c) 2024 "
                                       f"wgu-101; cite {WGU_PAPER}." + (f" Network derived from {gaslib}: "
                                                                         f"{GASLIB_CITATION}, CC BY 3.0." if gaslib else "")
                                       + (f" Network adapted from the Barry Island network of {BARRY_CITATION}, "
                                          f"CC BY 4.0 ({CC_BY_4_URL}); changes in the licence terms."
                                          if from_liu else ""),
                        "notice_file": "cases/benchmarks/wgu101/NOTICE.txt", "components": comps},
            "sources": sources, "converter": converter_block(command, readers), "built_date": built_date,
            "scouting_record": {"path": SCOUT_RECORD, "note": "entry 3 (wgu-101 scout) and entry 5 (critic)"},
            "evidence": evidence}


def wgu_heat(wr, clone: Path, k: int, starts: list, sources: list, readers: list, command: str,
             built_date: str) -> dict:
    case = f"HS{k}"
    recs = [(t, wr.read_heat(str(clone), case, t)) for t in starts]
    strip = [{**d, "nodes": [{kk: vv for kk, vv in n.items() if kk != "load_MW_at_t"} for n in d["nodes"]],
              "boundary_at_t": None, "reference": None, "time_step": None} for _, d in recs]
    need(all(canon(s) == canon(strip[0]) for s in strip), f"{case}: network differs between time steps")
    d0 = recs[0][1]
    groups: dict = {}
    for t, d in recs:
        need(d["reference"] is not None, f"{case} t={t}: reference workbook missing")
        groups.setdefault(canon(d["boundary_at_t"]), []).append((t, d))
    slack = [int(i) for i in d0["boundary_at_t"]["Ts_fixed_C"]]
    need(len(slack) == 1, f"{case}: {len(slack)} type-I sources")
    slack = slack[0]
    role_map = {"source_typeI_fixed_Ts": "slack_source", "source_typeII_fixed_phi": "source", "load": "load",
                "junction": "junction"}
    nodes, junction_loads = [], []
    for n in d0["nodes"]:
        rec = {"id": n["id"], "role": role_map[n["role"]], "type_raw": n["type_raw"]}
        if n["role"] == "load":
            rec["load_base_MW"] = n["load_base_MW"]
        elif n["load_base_MW"] != 0.0:
            rec["raw_load_column_ignored_MW"] = n["load_base_MW"]
            junction_loads.append(n["id"])
        rec["withdrawal_prescribed_kg_s"] = n["m_nd_kg_s"]
        rec["Ts_init_C"], rec["Tr_init_C"] = n["Ts_init_C"], n["Tr_init_C"]
        nodes.append(rec)
    pipes = [{"id": p["id"], "from": p["from"], "to": p["to"], "L_m": p["L_m"], "D_m": p["D_m"],
              "R_mK_W": p["lamda_raw"], "rough_m": p["roughness_m"], "m_prescribed_kg_s": p["m_kg_s"],
              "v_table_m_s": p["v_m_s"]} for p in d0["pipes"]]
    inflow_to_slack = [p["id"] for p in pipes if (p["to"] == slack and p["m_prescribed_kg_s"] > 0)
                       or (p["from"] == slack and p["m_prescribed_kg_s"] < 0)]
    m_nd = {n["id"]: n["m_nd_kg_s"] for n in d0["nodes"]}
    cont = {i: -m_nd[i] for i in m_nd}
    for p in pipes:
        cont[p["from"]] -= p["m_prescribed_kg_s"]
        cont[p["to"]] += p["m_prescribed_kg_s"]
    cont_max = max(abs(v) for v in cont.values())
    need(cont_max < 1e-9, f"{case}: prescribed flows violate continuity by {cont_max:.3e} kg/s")
    loads = {n["id"]: n for n in d0["nodes"] if n["role"] == "load"}
    srcs = sorted(int(i) for i in d0["boundary_at_t"]["phi_fixed_MW"])
    types = sorted({(n["id"], n["type_raw"]) for n in d0["nodes"] if n["role"] != "load" and n["role"] != "junction"})
    states, load_res, src_res = [], 0.0, 0.0
    for j, (key, blk) in enumerate(groups.items()):
        t0, d = blk[0]
        bnd, ref = d["boundary_at_t"], d["reference"]
        Ts = {int(a): v for a, v in ref["Ts_C"].items()}
        Tr = {int(a): v for a, v in ref["Tr_C"].items()}
        phi = {int(a): v for a, v in ref["phi_MW"].items()}
        need(list(phi) == [slack], f"{case}: published phi at {list(phi)} != slack {slack}")
        need(abs(Ts[slack] - bnd["Ts_fixed_C"][str(slack)]) < 1e-12, f"{case}: slack Ts != boundary")
        rate = bnd["load_rate"]
        for i, n in loads.items():          # load return equation Tr = Ts - phi / (cp m_nd)
            load_res = max(load_res, abs(Ts[i] - Tr[i] - n["load_base_MW"] * rate * 1e6 / (WGU_CP_J_KGK * n["m_nd_kg_s"])))
        for i in srcs:                      # type-II source equation Ts = Tr + phi_inj / (cp m_src)
            inj = -bnd["phi_fixed_MW"][str(i)]
            src_res = max(src_res, abs(Ts[i] - Tr[i] - inj * 1e6 / (WGU_CP_J_KGK * -m_nd[i])))
        spread_T, spread_phi = 0.0, 0.0
        for _t, dd in blk[1:]:
            r2 = dd["reference"]
            spread_T = max(spread_T, max_abs_diff(ref["Ts_C"], r2["Ts_C"]), max_abs_diff(ref["Tr_C"], r2["Tr_C"]))
            spread_phi = max(spread_phi, max_abs_diff(ref["phi_MW"], r2["phi_MW"]))
        ids = sorted(set(Ts) | set(Tr))
        exp_T = [{"node": i, **({"Ts_C": Ts[i]} if i in Ts else {}), **({"Tr_C": Tr[i]} if i in Tr else {})} for i in ids]
        gates = {1: ["WGU-HS1-C", "WGU-HS1-C-COND"], 2: ["WGU-HS2-C"], 3: ["WGU-HS3-C", "WGU-HS3-C-COND"]}[k]
        states.append({
            "state_id": f"{case.lower()}_s{j + 1}",
            "description": f"{case} boundary state {j + 1} of {len(groups)} (first block start t = {t0})",
            "boundary": {"slack_node": slack, "load_rate_dimless": rate,
                         "heat_fixed_Ts": [{"node": slack, "Ts_C": bnd["Ts_fixed_C"][str(slack)]}],
                         **({"heat_fixed_injection": [{"node": i, "injection_MW": -bnd["phi_fixed_MW"][str(i)]}
                                                      for i in srcs]} if srcs else {})},
            "block_start_times": [t for t, _ in blk],
            "published_spread_across_blocks": {
                "heat_T_K": spread_T, "heat_injection_MW": spread_phi,
                "note": "max |difference| of the published answers between the blocks that repeat this boundary "
                        "state (the authors' solver is warm-started from the previous time step)"},
            "expected": [{
                "gate_ids": gates, "tier": "C", "answer_kind": "external_closed_code_output", "report_only": False,
                "anchor": f"{WGU_HEAT_RES.format(k=k)} sheet Model2, row t = {t0}",
                "solver_stop": "HS-Model2 solved by the decoupling method with eps = 1e-3 degC (paper Sec. 6.3)",
                "node_temperatures": exp_T,
                "heat_sources": [{"node": slack, "injection_MW": -phi[slack], "definition": "nodal"}]}]})
    need(load_res < 1e-9, f"{case}: published load return equation violated by {load_res:.3e} K")
    need(src_res < 1e-9, f"{case}: published type-II source equation violated by {src_res:.3e} K")
    loops = []
    if k == 1:
        loops = [loop_from_nodes([31, 7, 5, 11, 13, 14, 19, 22, 25, 28, 31], pipes)]
    regulation = "quality_prescribed_pipe_flows" if k == 1 else "quality_prescribed_node_withdrawals"
    traps = [
        {"trap_id": "wgu-hs-type-column", "evidence_class": "F",
         "description": "The node-table 'type' column is inconsistent between cases (HS3 marks its three sources 1, "
                        "223 and 224 as type 0, HS1 uses 0/2).",
         "evidence": f"Data of heating system.xlsx HS{k}-node column E; source type_raw here: {types}",
         "handling": "roles come from the HSk-data boundary columns (Ts fixed = type I slack, phi fixed = type II); "
                     "type_raw kept for traceability only"},
        {"trap_id": "wgu-hs-quality-regulation", "evidence_class": "R",
         "description": "All pipe and node mass flows are fixed at the tabulated values for every time step "
                        "(quality regulation); loads set Tr = Ts - phi / (cp m_nd), type-II sources "
                        "Ts = Tr + phi_inj / (cp m_src).",
         "evidence": "scouting verify_steady.py hypothesis scan; this converter: load-equation residual "
                     f"{load_res:.1e} K, type-II source residual {src_res:.1e} K over all states",
         "handling": "m_prescribed_kg_s and withdrawal_prescribed_kg_s are inputs, not answers"}]
    if k == 2:
        traps.append({"trap_id": "wgu-hs2-junction-loads", "evidence_class": "F",
                      "description": f"HS2 junction nodes {junction_loads[0]}-{junction_loads[-1]} carry "
                                     "Load/MW = 1.6 with m_nd = 0.",
                      "evidence": "Data of heating system.xlsx HS2-node!B3:B26 = 1.6, F3:F26 = 0",
                      "handling": "ignored (raw_load_column_ignored_MW); the nodes are junctions"})
        need(len(junction_loads) == 24, f"HS2: {len(junction_loads)} junctions with a load column")
    if k == 1:
        traps.append({"trap_id": "wgu-hs1-loop-flows", "evidence_class": "R",
                      "description": "The HS1 loop flows do not satisfy a K m|m| loop law (6.6 % relative loop "
                                     "residual with Shifrinson/Altshul, Altshul with Re, Swamee-Jain).",
                      "evidence": "scouting out/hs1_t1_iescore_probe.json",
                      "handling": "HS1 needs prescribed pipe flows (regulation quality_prescribed_pipe_flows); an "
                                  "engine that solves hydraulics cannot reproduce it"})
    if k in (1, 3):
        traps.append({"trap_id": "wgu-hs-stopping-error", "evidence_class": "R",
                      "description": "The published HS1/HS3 temperatures carry the authors' decoupled stop "
                                     "(eps = 1e-3 degC): up to 0.0096 K (HS1) / 0.0258 K (HS3) from the exact "
                                     "solution, traced to the type-II source temperatures (initial guess approached "
                                     "from above); with those pinned to the published values the rest agree within "
                                     "9.95e-4 K.",
                      "evidence": "scouting out/sweep_summary.json, hs1/hs3_t1_verify.json "
                                  "'conditional_on_reference_typeII_Ts'",
                      "handling": "policy_v1: WGU-HSk-C-COND (type-II Ts pinned, Tier C 1e-3 K) and WGU-HSk-A-EXACT "
                                  "(vs an exact re-solve, Tier A)"})
    init_notes = [x for x in d0["reference"]["notes_in_workbook"] if isinstance(x, str)]
    evidence = [f"[R] {len(starts)} boundary blocks re-derived from HS{k}-data equal the scouting sweep; "
                f"{len(groups)} distinct boundary states kept",
                f"[R] prescribed flows satisfy node continuity to {cont_max:.1e} kg/s",
                f"[R] published answers satisfy the load return equation to {load_res:.1e} K and the type-II source "
                f"equation to {src_res:.1e} K with cp = 4182 J/(kg K)",
                "[R] an exact re-solve with T_out = T_in exp(-L / (cp m R)), Ta = 0, cp = 4182 reproduces HS2 to "
                "1.3e-13 K, HS1 to 9.6e-3 K and HS3 to 2.58e-2 K (scouting sweep_summary.json)",
                "[F] the paper describes HS-Model2 as quality regulation solved by the decoupling method with "
                "eps = 1e-3 degC (Sec. 6.3, scouting [W])"]
    if k == 1:
        evidence.append("[R] HS1 is Barry Island re-dimensioned: all 32 Liu Table 4 pipes match by endpoints, "
                        "lambda_paper * R_wgu = 1 (critic out/wgu_hs1_vs_barry_paper.txt)")
    return {
        "format": FORMAT, "format_version": FORMAT_VERSION, "case_id": f"wgu101/{case}",
        "title": f"wgu-101 IES benchmark heat case {case} ({len(nodes)} nodes, {len(pipes)} pipes), static HS-Model2",
        "carriers": ["heat"],
        "description": f"Heat case {case} of wgu-101/IES-benchmark-cases with the published static HS-Model2 answers "
                       f"(quality regulation) at its {len(groups)} distinct boundary states.",
        "provenance": wgu_common_provenance(sources, readers, command, built_date, None, evidence, from_liu=(k == 1)),
        "model": {"heat": {
            "regulation": regulation, "friction_law": "not_used_prescribed_flows",
            "friction_detail": "flows are prescribed (quality regulation); the pipe roughness column is carried "
                               "but not used by HS-Model2",
            "heat_loss_law": "exp_thermal_resistance",
            "heat_loss_formula": "T_out = T_in exp(-L / (cp m R)) with T relative to ambient (Ta = 0) and R the "
                                 "'lamda' column (m K/W, paper eq. 25); iescore equivalent U = 1 / (R pi D)",
            "load_return": "computed_from_prescribed_flow",
            "load_return_note": "load Tr = Ts - phi / (cp m_nd); type-II source Ts = Tr + phi_inj / (cp m_src)",
            "slack_node": slack,
            "slack_convention": "no_supply_inflow" if not inflow_to_slack else "pin",
            "slack_convention_note": f"type-I source node {slack} holds Ts; prescribed supply inflow pipes: "
                                     f"{inflow_to_slack or 'none'}",
            "slack_power_definition": "nodal",
            "slack_power_note": "published phi of the type-I source = cp m (Ts - Tr) at that node (sign flipped "
                                "here: injection positive)",
            "sign_convention": "injection_MW > 0 = heat supplied; withdrawal_prescribed_kg_s > 0 = mass leaving the "
                               "supply network at a load (< 0 at sources); m_prescribed_kg_s signed in the pipe's "
                               "fnode->tnode orientation",
            "Ta_C": 0.0, "cp_J_kgK": WGU_CP_J_KGK, "rho_kg_m3": None, "nu_m2_s": None, "g_m_s2": None,
            "initial_guess_note": "; ".join(init_notes),
            "solver_stop_published": "decoupling method, eps = 1e-3 degC (paper Sec. 6.3)"}},
        "constants": [
            {"name": "Ta_C", "value": 0.0, "status": "inferred", "evidence_class": "R",
             "evidence": "only Ta = 0 reproduces HS2 to 1e-13 K (Ta = +-5 gives 0.2-1.4 K); paper eq. 21 takes "
                         "temperatures relative to ambient without giving its value (scouting verify_steady.py)"},
            {"name": "cp_J_kgK", "value": WGU_CP_J_KGK, "status": "inferred", "evidence_class": "R",
             "evidence": "phi = cp m (Ts - Tr) at every published load gives cp = 4182.000000 J/(kg K); this "
                         f"converter: load-equation residual {load_res:.1e} K"},
            {"name": "R_column_unit_mK_W", "value": None, "status": "inferred", "evidence_class": "R",
             "evidence": "the 'lamda' column is a thermal resistance in m K/W (eq. 25); read as a conductance it "
                         "misses by 36 K (scouting hypothesis scan)"}],
        "network": {"heat": {"id_note": "node and pipe numbers of the HSk-node / HSk-pipe sheets (1-based)",
                             "nodes": nodes, "pipes": pipes, "loops": loops}},
        "states": states, "data_traps": traps,
        "notes": [f"{len(starts)} boundary blocks of 45 time steps over t = 1..720; only the distinct states are "
                  "kept (block_start_times lists every block that repeats a state).",
                  "The published answers are Ts and Tr at the sources and loads and the type-I source power; "
                  "junction temperatures, flows and losses are not published.",
                  "Do not reuse this case's constants as physical defaults: with Ta = 0 the heat losses are large "
                  "(HS2 slack 45.2 MW against 41.6 MW of load)."]}


def wgu_gas(wr, clone: Path, k: int, starts: list, sources: list, readers: list, command: str,
            built_date: str) -> dict:
    case = f"GS{k}"
    recs = [(t, wr.read_gas(str(clone), case, t)) for t in starts]
    strip = [{**d, "nodes": [{kk: vv for kk, vv in n.items() if not kk.endswith("_at_t")} for n in d["nodes"]],
              "boundary_at_t": None, "reference": None, "time_step": None} for _, d in recs]
    need(all(canon(s) == canon(strip[0]) for s in strip), f"{case}: network differs between time steps")
    d0 = recs[0][1]
    need(d0["reference"]["sheet"] == "Model6", f"{case}: Model6 reference missing")
    groups: dict = {}
    for t, d in recs:
        groups.setdefault(canon(d["boundary_at_t"]), []).append((t, d))
    nodes = [{"id": n["id"], "role": "source_fixed_p" if n["role"] == "source_fixed_p" else "load_fixed_withdrawal",
              "compression_ratio_dimless": n["compression_ratio"], "type_raw": n["type_raw"]} for n in d0["nodes"]]
    pipes = [{"id": p["id"], "from": p["from"], "to": p["to"], "L_m": p["L_m"], "D_m": p["D_m"],
              "friction_darcy_dimless": p["friction"], "w_table_m_s": p["w_m_s"]} for p in d0["pipes"]]
    n_alt = sum(1 for p in d0["pipes"] if "L_alt_m" in p and p["L_alt_m"] != p["L_m"])
    need(all(p["friction"] == 0.03 for p in d0["pipes"]), f"{case}: friction not 0.03 everywhere")
    states, cont_max = [], 0.0
    for j, (key, blk) in enumerate(groups.items()):
        t0, d = blk[0]
        bnd, ref = d["boundary_at_t"], d["reference"]
        qn = {int(a): v for a, v in ref["q_nd_kg_s"].items()}
        pn = {int(a): v for a, v in ref["p_nd_MPa"].items()}
        qp = {int(a): v for a, v in ref["q_pipe_kg_s"].items()}
        cont = {i: -qn[i] for i in qn}
        for p in pipes:
            cont[p["from"]] -= qp[p["id"]]
            cont[p["to"]] += qp[p["id"]]
        cont_max = max(cont_max, max(abs(v) for v in cont.values()))
        for i, v in bnd["p_fixed_MPa"].items():
            need(abs(pn[int(i)] - v) < 1e-12, f"{case}: published p at fixed node {i} != boundary")
        for i, v in bnd["q_fixed_kg_s"].items():
            need(abs(qn[int(i)] - v) < 1e-9, f"{case}: published q at node {i} != boundary")
        sp_p, sp_q = 0.0, 0.0
        for _t, dd in blk[1:]:
            r2 = dd["reference"]
            sp_p = max(sp_p, max_abs_diff(ref["p_nd_MPa"], r2["p_nd_MPa"]))
            sp_q = max(sp_q, max_abs_diff(ref["q_nd_kg_s"], r2["q_nd_kg_s"]),
                       max_abs_diff(ref["q_pipe_kg_s"], r2["q_pipe_kg_s"]))
        states.append({
            "state_id": f"{case.lower()}_s{j + 1}",
            "description": f"{case} boundary state {j + 1} of {len(groups)} (first block start t = {t0})",
            "boundary": {"gas_fixed_p": [{"node": int(i), "p_MPa": v} for i, v in bnd["p_fixed_MPa"].items()],
                         "gas_fixed_withdrawal": [{"node": int(i), "withdrawal_kg_s": v}
                                                  for i, v in bnd["q_fixed_kg_s"].items()]},
            "block_start_times": [t for t, _ in blk],
            "published_spread_across_blocks": {
                "gas_p_MPa": sp_p, "gas_q_kg_s": sp_q,
                "note": "max |difference| of the published answers between the blocks that repeat this state"},
            "expected": [{
                "gate_ids": [f"WGU-{case}-C"], "tier": "C", "answer_kind": "external_closed_code_output",
                "report_only": False, "anchor": f"{WGU_GAS_RES.format(k=k)} sheet Model6, row t = {t0}",
                "solver_stop": "GS-Model6 solved by Newton-Raphson with eps = 1e-3 (paper); an independent Newton "
                               "solve with c = 340 m/s reproduces it to <= 1.5e-10 MPa, 6.2e-9 kg/s (scouting)",
                "gas_nodes": [{"node": i, "p_MPa": pn[i], "withdrawal_kg_s": qn[i]} for i in sorted(qn)],
                "gas_pipes": [{"pipe": i, "q_kg_s": qp[i]} for i in sorted(qp)]}]})
    need(cont_max < 1e-6, f"{case}: published answers violate continuity by {cont_max:.3e} kg/s")
    fixed = sorted(int(i) for i in d0["boundary_at_t"]["p_fixed_MPa"])
    traps = [{"trap_id": "wgu-gs-sound-speed", "evidence_class": "R",
              "description": "The sound speed is stored nowhere; every Model6 pipe implies c = 340 m/s "
                             "(339.9999986-340.0000003 over all 36 boundary blocks).",
              "evidence": "scouting verify_steady.py gas_implied_c, sweep_summary.json",
              "handling": "sound_speed_m_s = 340 (constants, inferred)"},
             {"trap_id": "wgu-gs-node-table-state", "evidence_class": "R",
              "description": "The p/q columns of the GSk-node tables are a base state, not the Model6 answers "
                             "(GS3: implied c = 620.75 m/s, 0.62 MPa and 20.4 kg/s off; GS2 equals Model6 t = 1).",
              "evidence": "scouting inline comparison (gs3_t1_verify.json)",
              "handling": "not carried; answers come from Model6 only"}]
    if k == 3:
        traps.append({"trap_id": "wgu-gs3-duplicate-length", "evidence_class": "F",
                      "description": f"GS3-pipe has two columns headed 'Length (m)' (E and G) that differ for {n_alt} "
                                     "pipes; only column E is consistent with Model6 (column G implies c up to 1075 m/s).",
                      "evidence": "Data of gas system.xlsx GS3-pipe!E1, G1; critic rerun_wgu",
                      "handling": "L_m = column E; column G is not carried"})
        need(n_alt == 87, f"GS3: {n_alt} pipes with differing length columns (scouting: 87)")
    evidence = [f"[R] {len(starts)} boundary blocks re-derived from GS{k}-data equal the scouting sweep; "
                f"{len(groups)} distinct boundary states kept",
                f"[R] published Model6 answers satisfy node continuity to {cont_max:.1e} kg/s (this converter)",
                "[R] an independent Newton solve with c = 340 m/s and lambda = 0.03 reproduces every block to "
                "<= 1.5e-10 MPa and <= 6.2e-9 kg/s (scouting sweep_summary.json; critic rerun_wgu)"]
    if case in GASLIB_ORIGIN:
        evidence.append(f"[W] GasLib (gaslib.zib.de, read 2026-10-26): 'This work is licensed under a Creative "
                        f"Commons Attribution 3.0 Unported License'; {GASLIB_ORIGIN[case]} has "
                        f"{11 if k == 1 else 134} nodes, {case} has {len(nodes)} (instance inferred [S])")
    return {
        "format": FORMAT, "format_version": FORMAT_VERSION, "case_id": f"wgu101/{case}",
        "title": f"wgu-101 IES benchmark gas case {case} ({len(nodes)} nodes, {len(pipes)} pipes), static GS-Model6",
        "carriers": ["gas"],
        "description": f"Gas case {case} of wgu-101/IES-benchmark-cases with the published static GS-Model6 answers "
                       f"(isothermal p^2 law) at its {len(groups)} distinct boundary states.",
        "provenance": wgu_common_provenance(sources, readers, command, built_date, GASLIB_ORIGIN.get(case), evidence),
        "model": {"gas": {
            "pipe_law": "(r_f p_f)^2 - p_t^2 = lambda c^2 L q |q| / (D S^2), S = pi D^2 / 4, f/t the pipe's fnode/tnode, "
                        "r_f the compression ratio of the fnode, q signed fnode->tnode; isothermal (GS-Model6)",
            "friction_law": "constant_darcy", "sound_speed_m_s": 340.0,
            "compressor_model": "nodal ratio: the pressure at the fnode end of every pipe whose fnode is k is "
                                "compression_ratio_dimless * p_k (pipe orientation, whatever the flow direction); "
                                "no fuel or power",
            "fixed_pressure_nodes": fixed,
            "sign_convention": "withdrawal_kg_s > 0 = gas leaving the network (< 0 at the fixed-pressure sources); "
                               "q_kg_s signed in the pipe's fnode->tnode orientation",
            "units_note": "MPa and kg/s (M2-GS/data explanation.txt)",
            "solver_stop_published": "Newton-Raphson, eps = 1e-3 (paper)"}},
        "constants": [
            {"name": "sound_speed_m_s", "value": 340.0, "status": "inferred", "evidence_class": "R",
             "evidence": "implied by every Model6 pipe (339.9999986-340.0000003); stored nowhere in the data"},
            {"name": "friction_darcy_dimless", "value": 0.03, "status": "stated", "evidence_class": "F",
             "evidence": f"GS{k}-pipe 'Friction' column, 0.03 on every pipe"}],
        "network": {"gas": {"id_note": "node and pipe numbers of the GSk-node / GSk-pipe sheets (1-based)",
                            "nodes": nodes, "pipes": pipes}},
        "states": states, "data_traps": traps,
        "notes": [f"{len(starts)} boundary blocks over t = 1..720; only the distinct states are kept.",
                  "Gas flows on tree branches are fixed by mass balance (friction-insensitive); loop flows and all "
                  "pressures depend on the friction law (lambda = 0.03 constant here)."]}


def parse_power_blocks(wr, clone: Path) -> dict:
    wb = wr.Workbook(str(clone / WGU_POWER_SYS))
    out, cur, hdr = {}, None, {}
    for _r, row in wb.iter_rows("Data of power system"):
        v = [row[c] for c in sorted(row)]
        if v and isinstance(v[0], str) and v[0].startswith("%"):
            cur = v[0].strip("% ").split()[0]
            out[cur] = []
        elif v and isinstance(v[0], str):
            hdr[cur] = [str(x) for x in v]
        elif v:
            out[cur].append(v)
    wb.close()
    return {"rows": out, "headers": hdr}


def parse_matpower(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    out = {}
    for name in ("bus", "gen", "branch"):
        m = re.search(r"mpc\." + name + r"\s*=\s*\[(.*?)\];", text, re.S)
        rows = []
        for line in m.group(1).splitlines():
            line = line.split("%")[0].strip().rstrip(";").strip()
            if line:
                rows.append([float(x) for x in line.split()])
        out[name] = rows
    out["baseMVA"] = float(re.search(r"mpc\.baseMVA\s*=\s*([\d.]+)", text).group(1))
    return out


def wgu_power(wr, clone: Path, sources: list, readers: list, command: str, built_date: str,
              mp118: Path | None) -> dict:
    blk = parse_power_blocks(wr, clone)
    rows, hdr = blk["rows"], blk["headers"]
    bus = [[float(x) for x in r[:13]] for r in rows["bus"]]
    branch = [[float(x) for x in r[:13]] for r in rows["branch"]]
    gen = [[float(x) for x in r[:10]] for r in rows["gen"]]
    need(len(bus) == 118 and len(branch) == 186 and len(gen) == 54, "PS118: block sizes")
    need(all(len(r) >= 13 for r in rows["bus"]) and all(len(r) >= 13 for r in rows["branch"]), "PS118: short rows")
    extra = sorted({x for r in rows["gen"] for x in r[10:]})
    need(extra in ([], [0], [0.0]), f"PS118: gen columns beyond Pmin not all zero: {extra}")
    slack = [int(r[0]) for r in bus if r[1] == 3]
    taps = sum(1 for r in branch if r[8] != 0)
    diff_note, ev_mp = "not compared (MATPOWER case118.m not given)", []
    if mp118 is not None:
        h118 = sha256_file(mp118)
        need(h118 == MATPOWER_CASE118_SHA256, f"--matpower-case118: sha256 {h118} != pinned {MATPOWER_CASE118_SHA256} "
                                              f"(MATPOWER 8.1 data/case118.m); review, then rebuild the pin")
        mp = parse_matpower(mp118)
        diffs = []
        for name, mine, cols in (("bus", bus, 13), ("gen", gen, 10), ("branch", branch, 13)):
            theirs = [r[:cols] for r in mp[name]]
            need(len(theirs) == len(mine), f"PS118 vs MATPOWER: {name} row count")
            for i, (a, b) in enumerate(zip(mine, theirs)):
                for c in range(cols):
                    if a[c] != b[c]:
                        diffs.append(f"{name} row {i + 1} col {c + 1}: wgu {a[c]:g}, MATPOWER {b[c]:g}")
        diff_note = ("identical to MATPOWER 8.1 data/case118.m (bus 13, gen 10, branch 13 columns) except: "
                     + "; ".join(diffs)) if diffs else "identical to MATPOWER 8.1 data/case118.m in every compared column"
        ev_mp = [f"[R] compared with MATPOWER 8.1 data/case118.m (sha256 {sha256_file(mp118)}): {len(diffs)} differing "
                 "entries" + (": " + "; ".join(diffs) if diffs else "")]
        sources = sources + [{"source_id": "matpower_case118", "kind": "package_data",
                              "title": "MATPOWER 8.1 data/case118.m (pip matpower 8.1.0.2.3.0 in ai4r-ies-core), "
                                       "compared only", "path": "matpower/data/case118.m",
                              "sha256": sha256_file(mp118)}]
    return {
        "format": FORMAT, "format_version": FORMAT_VERSION, "case_id": "wgu101/PS118",
        "title": "wgu-101 IES benchmark power system: IEEE 118-bus case in MATPOWER format",
        "carriers": ["electric"],
        "description": "The 118-bus power system of wgu-101/IES-benchmark-cases ('Data of power system' sheet), used "
                       "with the 225-node heat and 133-node gas cases in the paper's Sec. VI. Only the base case data; "
                       "no stand-alone published power-flow answer exists.",
        "provenance": wgu_common_provenance(
            sources, readers, command, built_date, None,
            [f"[R] 118 buses, 186 branches ({taps} with a tap ratio), 54 generators, slack bus {slack} (this converter)",
             f"[R] {diff_note}"] + ev_mp +
            ["[R] the PS-Result sheet of IES1-Result.xlsx is coupled to the gas and heat results (yellow cells); a "
             "stand-alone Newton power flow with its PG misses the slack by 249 MW (scouting verify_ps.py)"]),
        "model": {"electric": {
            "formulation": "MATPOWER case format version 2, AC power flow (bus types 1 PQ, 2 PV, 3 REF)",
            "base_MVA": 100.0, "base_MVA_status": "inferred", "slack_bus": slack[0] if slack else None,
            "note": "baseMVA is not stated in the workbook; 100 MVA as in the IEEE 118-bus test case (UW archive) and "
                    "MATPOWER case118"}},
        "constants": [
            {"name": "base_MVA", "value": 100.0, "status": "inferred", "evidence_class": "S",
             "evidence": "not stated in the workbook; the IEEE 118-bus test case and MATPOWER case118 use 100 MVA; "
                         "the generator mBase column is 100"}],
        "network": {"electric": {
            "format": "matpower_v2", "base_MVA": 100.0,
            "bus_columns": hdr["bus"][:13], "gen_columns": hdr["gen"][:10], "branch_columns": hdr["branch"][:13],
            "bus_matpower": bus, "gen_matpower": gen, "branch_matpower": branch}},
        "states": [{"state_id": "ps118_base", "description": "base case data as tabulated (Pd, Qd, Pg, Vg)",
                    "boundary": {"configuration": "MATPOWER semantics: PV buses hold Vg; no Q limits enforced unless a "
                                                  "run declares it"},
                    "expected": [],
                    "expected_note": "no stand-alone published answer: PS-Result (IES1-Result.xlsx) is coupled to the "
                                     "gas and heat results; the gates are code-vs-code (policy_v1 WGU-PS118-A-*)"}],
        "data_traps": [
            {"trap_id": "wgu-ps-coupled-result", "evidence_class": "R",
             "description": "PS-Result reports |V|, PG, QG of the COUPLED Sec. VI system; the yellow cells (PL15, PL27, "
                            "PL59; PG at buses 10, 12, 49, 54, 59, 61, 80) are set by the gas and heat results.",
             "evidence": "scouting verify_ps.py -> out/ies1_ps_t2_refpg.json",
             "handling": "not used as an electric reference"},
            {"trap_id": "wgu-ps-basemva", "evidence_class": "S",
             "description": "baseMVA is not stated.", "evidence": "Data of power system.xlsx",
             "handling": "base_MVA = 100 (inferred)"},
            {"trap_id": "wgu-ps-vs-matpower", "evidence_class": "R",
             "description": "The wgu data and MATPOWER 8.1 case118 are not guaranteed identical (MATPOWER changed "
                            "branches 86-87 and 68-116 to transformers with ratio 1 on 2019-02-15).",
             "evidence": diff_note,
             "handling": "a cross-check names which data set it ran (this file or MATPOWER's case118)"}],
        "notes": ["Time series for Sec. VI (load and generation per time step) are in the source workbook and are "
                  "not carried here."]}


def build_wgu(xval: Path, out_dir: Path, built_date: str, command: str, mp118: Path | None) -> list:
    base = xval / "benchmarks_wgu101"
    clone = base / "ext_IES-benchmark-cases"
    oids = lfs_oids(xval)
    lic_rel = "benchmarks_wgu101/ext_IES-benchmark-cases/LICENSE"
    lic_bytes = read_pinned(xval, lic_rel)
    lic_text = lic_bytes.decode("utf-8").replace("\r\n", "\n")
    need("MIT License" in lic_text and "Copyright (c) 2024 wgu-101" in lic_text, "wgu: LICENSE is not the MIT text")
    readers = [reader_record("benchmarks_wgu101/scripts/wgu_reader.py",
                             "scouting round's stdlib reader (read_heat, read_gas), loaded by path"),
               reader_record("benchmarks_wgu101/scripts/xlsx_lite.py", "stdlib zip/XML .xlsx parser used by wgu_reader.py")]
    xl = load_pinned_module("xlsx_lite", xval, "benchmarks_wgu101/scripts/xlsx_lite.py")
    wr = load_pinned_module("s6_wgu_reader", xval, "benchmarks_wgu101/scripts/wgu_reader.py", provides={"xlsx_lite": xl})
    sweep = json.loads(read_pinned(xval, "benchmarks_wgu101/out/sweep_summary.json").decode("utf-8"))
    lic_src = {"source_id": "wgu_licence", "kind": "git_file", "title": "wgu-101/IES-benchmark-cases LICENSE (MIT)",
               "url": WGU_URL, "commit": WGU_COMMIT, "path": "LICENSE", "sha256": sha256_bytes(lic_bytes)}
    written = []
    for kind, sysrel, resrel, sheet, fn in (("HS", WGU_HEAT_SYS, WGU_HEAT_RES, "HS{k}-data", wgu_heat),
                                            ("GS", WGU_GAS_SYS, WGU_GAS_RES, "GS{k}-data", wgu_gas)):
        for k in (1, 2, 3):
            case = f"{kind}{k}"
            # both workbooks are checked against their LFS oids before either is parsed
            sources = [wgu_source(clone, sysrel, oids, "system_data"),
                       wgu_source(clone, resrel.format(k=k), oids, "result_workbook"), lic_src]
            starts = block_starts(wr, clone, sysrel, sheet.format(k=k))
            need(starts == [r["t"] for r in sweep if r["case"] == case], f"{case}: block starts differ from the sweep")
            doc = fn(wr, clone, k, starts, sources, readers, command, built_date)
            write_json(out_dir / f"wgu101_{case.lower()}.json", doc)
            written.append(doc)
    sources = [wgu_source(clone, WGU_POWER_SYS, oids, "system_data"), lic_src]
    doc = wgu_power(wr, clone, sources, readers, command, built_date, mp118)
    write_json(out_dir / "wgu101_ps118.json", doc)
    written.append(doc)
    with open(out_dir / "LICENSE.wgu101.txt", "w", encoding="utf-8", newline="\n") as fh:
        fh.write(lic_text if lic_text.endswith("\n") else lic_text + "\n")
    return written


# ----------------------------------------------------------------------------------------------- Honglin D1
def _mfloat(expr: str) -> float:
    """A MATLAB scalar literal as the program writes it: a number ('1.5', '42') or one product ('0.5*1e-3')."""
    out = 1.0
    for part in expr.split("*"):
        need(re.fullmatch(r"\s*[0-9.]+(e[+-]?[0-9]+)?\s*", part) is not None, f"D1: unexpected MATLAB literal {expr!r}")
        out *= float(part)
    return out


def d1_constants_from_legacy(main_text: str, data_text: str) -> dict:
    """The D1 constants as the unmodified program sets them (main.m:111-142 and nodeH row 1 of E37G1H37data.m), in
    the export's key names; nothing here is a D1 number, every value is read from the two files."""
    def scalar(name: str) -> float:
        hits = re.findall(r"^[ \t]*" + name + r"[ \t]*=[ \t]*([0-9.e*+-]+)[ \t]*;", main_text, re.M)
        need(len(set(hits)) == 1, f"D1: main.m assigns {name} {len(set(hits))} different values")
        return _mfloat(hits[0])
    m = re.search(r"^nodeH[ \t]*=[ \t]*\[[^\n]*\n(.*?)\]", data_text, re.M | re.S)
    need(m is not None, "D1: nodeH matrix not found in E37G1H37data.m")
    rows = [ln.split("%")[0].split() for ln in m.group(1).splitlines()]
    row1 = [float(x) for x in next(r for r in rows if r)]
    need(row1[0] == 1.0 and row1[8] == 1.0, "D1: nodeH row 1 is not the type-1 source H1")
    return {"Ta_C": scalar("Ta"), "Ts_source_C": row1[1], "To_C": row1[2], "cp_J_per_kgK": scalar("Cp1"),
            "rho_kg_m3": scalar("rou"), "g_m_s2": scalar("g"), "nu_m2_s": scalar("kv")}


def build_honglin(xval: Path, out_dir: Path, built_date: str, command: str) -> dict:
    net = json.loads(read_pinned(xval, "honglin/out/d1_heat_network.json").decode("utf-8"))
    sol = json.loads(read_pinned(xval, "honglin/out/d1_heat_solution.json").decode("utf-8"))
    read_pinned(xval, "honglin/tools/export_d1.py")          # its hash is recorded as the exporter's
    # the private program files of this repository must be the ones the export was made from; the export's constants
    # are then re-read from them (no D1 literal in this converter)
    legacy = {}
    for name in ("main.m", "E37G1H37data.m"):
        p = REPO / "legacy" / "honglin_wu" / name
        need(p.is_file(), f"D1: {p} missing (the private D1 file is built only where legacy/honglin_wu/ is present)")
        legacy[name] = p.read_bytes()
        need(sha256_bytes(legacy[name]) == net["provenance"]["inputs_sha256"][name],
             f"D1: {name} hash differs from the export's input hash")
    c = net["constants"]
    want = d1_constants_from_legacy(legacy["main.m"].decode("latin-1"), legacy["E37G1H37data.m"].decode("latin-1"))
    got = {k: c[k] for k in want}
    need(got == want, f"D1: export constants {got} != program constants {want}")
    cp, To = c["cp_J_per_kgK"], c["To_C"]
    pr = sol["polished_root_clamond"]
    m, Ts, Tr = pr["m_kg_s"], pr["Ts_C"], pr["Tr_C"]
    need(len(m) == len(net["pipes"]) and len(Ts) == len(Tr) == len(net["nodes"]), "D1: sizes")
    pipes, nodes = [], []
    pp = sol["per_pipe"]
    for i, p in enumerate(net["pipes"]):
        need(p["index"] == i, "D1: pipe order")
        pipes.append({"id": i + 1, "label": p["label"], "from": p["from"] + 1, "to": p["to"] + 1, "L_m": p["L_m"],
                      "D_mm": p["D_mm"], "lambda_W_mK": p["lambda_W_per_mK"], "rough_mm": p["rough_mm"],
                      "m_init_kg_s": p["m_init_kg_s"], "K_frozen_Pa_s2_kg2": pp["K_Pa_per_kg2s2"][i],
                      "darcy_f_at_reference_dimless": pp["darcy_f"][i]})
    for i, n in enumerate(net["nodes"]):
        need(n["index"] == i, "D1: node order")
        rec = {"id": i + 1, "label": n["label"], "role": "slack_source" if i == 0 else
               ("load" if n["load_MW"] > 0 else "junction")}
        if n["load_MW"] > 0:
            rec["load_MW"] = n["load_MW"]
        nodes.append(rec)
    # consistency of the reference: continuity with q = load / (cp (Ts - To)), slack power, loop head
    bal = {n["id"]: 0.0 for n in nodes}
    for p, mk in zip(pipes, m):
        bal[p["from"]] -= mk
        bal[p["to"]] += mk
    cont = max(abs(bal[n["id"]] - (n.get("load_MW", 0.0) * 1e6 / (cp * (Ts[n["id"] - 1] - To)))) for n in nodes[1:])
    need(cont < 1e-9, f"D1: reference continuity residual {cont:.3e} kg/s")
    outgoing = {n["id"]: sum(1 for p in pipes if p["from"] == n["id"]) for n in nodes}
    need(all(outgoing[n["id"]] == 0 for n in nodes if n["role"] == "load") and min(m) > 0,
         "D1: a load is not a leaf, or a reference flow opposes its pipe orientation")
    slack_MW = cp * m[0] * (Ts[0] - Tr[0]) / 1e6
    tot = sol["totals"]
    need(abs(slack_MW - tot["source_power_MW"]) < 1e-9, f"D1: slack {slack_MW} vs exported {tot['source_power_MW']}")
    lp = net["loops"][0]
    loop = {"nodes": lp["node_sequence_1based"], "pipes": [x + 1 for x in lp["pipes_0based"]], "signs": lp["signs"]}
    head = abs(sum(s * pp["K_Pa_per_kg2s2"][k - 1] * m[k - 1] * abs(m[k - 1])
                   for k, s in zip(loop["pipes"], loop["signs"])))
    dlt = sol["checks"]["polish_newton_clamond"]["delta_vs_exported"]
    asis = sol["checks"]["X0_asis_vs_X1"]
    resid = pr["physical_residuals"]
    lam = sorted({p["lambda_W_mK"] for p in pipes})
    re_lo, re_hi = tot["Re_range"]
    n_loads = sum(1 for n in nodes if n["role"] == "load")
    printed_fai1 = tot["program_printed_fai1_MW_defect_B2"]
    iter_x1 = net["provenance"]["run"]["iterations"]["X1"]["IterH"]
    srcs = [{"source_id": "honglin_main_m", "kind": "program", "path": "legacy/honglin_wu/main.m",
             "title": "Honglin Wu & Yujia Huang, main.m ('Discrete Solution Algorithm For Integrated Energy System'), "
                      "(c) 2021 College of Information Science and Engineering, Northeastern University; no licence",
             "sha256": sha256_bytes(legacy["main.m"])},
            {"source_id": "honglin_data_m", "kind": "program", "path": "legacy/honglin_wu/E37G1H37data.m",
             "title": "D1 data file E37G1H37data.m (same authors and terms)",
             "sha256": sha256_bytes(legacy["E37G1H37data.m"])},
            {"source_id": "d1_heat_network", "kind": "scout_artifact", "path": "honglin/out/d1_heat_network.json",
             "title": "D1 heat network exported by the scouting round (honglin/tools/export_d1.py)",
             "sha256": PINNED_INPUTS["honglin/out/d1_heat_network.json"]},
            {"source_id": "d1_heat_solution", "kind": "program_output", "path": "honglin/out/d1_heat_solution.json",
             "title": "D1 heat solution: GNU Octave 10.3 run of the unmodified program at Tol = 1e-10 (X1) and an "
                      "independent Newton polish (polished_root_clamond)",
             "sha256": PINNED_INPUTS["honglin/out/d1_heat_solution.json"]}]
    lic_terms = ("NO licence granted: (c) 2021 College of Information Science and Engineering, Northeastern "
                 "University (Honglin Wu, Yujia Huang). Internal regression use only; NOT for public release. This "
                 "file holds the program's data and results (RELEASE_LICENSING.yaml: decision remove, removable).")
    case = {
        "format": FORMAT, "format_version": FORMAT_VERSION, "case_id": "honglin_d1/heat",
        "title": f"Honglin D1 district-heating network ({len(nodes)} nodes, {len(pipes)} pipes, {len(net['loops'])} "
                 "loop) with its polished reference solution",
        "carriers": ["heat"],
        "description": "Heat network of the Honglin_Wu D1 case (E37G1H37data.m) and the converged state of the "
                       "unmodified program (Octave, Tol = 1e-10) after an independent Newton polish. Same model in a "
                       "different implementation: it validates an implementation, it is not independent truth, and "
                       "being private it does not count as a public cross-check.",
        "provenance": {
            "licence": {"spdx": "LicenseRef-Honglin-NEU-2021-no-licence", "public": False,
                        "release_decision": "remove", "removable_for_public_release": True, "terms": lic_terms,
                        "attribution": "Honglin Wu and Yujia Huang, Northeastern University, 2021 (main.m header)",
                        "notice_file": "cases/reference/honglin_d1/NOTICE.txt",
                        "components": [{"spdx": "LicenseRef-Honglin-NEU-2021-no-licence",
                                        "holder": "College of Information Science and Engineering, Northeastern "
                                                  "University", "scope": "network data and solution",
                                        "attribution": "main.m:1-3 copyright line"}]},
            "sources": srcs,
            "converter": converter_block(command, [
                reader_record("honglin/tools/export_d1.py", "scouting exporter of d1_heat_network.json / "
                              "d1_heat_solution.json (Octave workspace -> JSON)")]),
            "built_date": built_date,
            "scouting_record": {"path": SCOUT_RECORD, "note": "entry 0 (Honglin scout), entry 1 (iescore-generic) and "
                                                              "entry 5 (critic)"},
            "evidence": [
                "[R] unmodified program in GNU Octave 10.3 (ai4r-ies-core, compute-host): outputs byte-identical to the audit; "
                "Tol = 1e-10 state X1 exported (scouting)",
                f"[R] polish moves the exported state by {dlt['m_kg_s']:.1e} kg/s, {dlt['Ts_K']:.1e} K (Ts), "
                f"{dlt['Tr_K']:.1e} K (Tr) (d1_heat_solution.json checks.polish_newton_clamond)",
                f"[R] this converter: continuity with q = load / (cp (Ts - To)) holds to {cont:.1e} kg/s at the polished "
                f"root; slack cp m1 (Ts1 - Tr1) = {slack_MW:.11f} MW equals the exported source power to "
                f"{abs(slack_MW - tot['source_power_MW']):.1e} MW; loop head with the frozen K {head:.1e} Pa",
                f"[R] the as-received run (Tol = 1e-3) is {sci(asis['m_kg_s'])} kg/s and "
                f"{sci(max(asis['Ts_K'], asis['Tr_K']))} K from the root: never a <= 1e-9 reference (scouting "
                "checks.X0_asis_vs_X1)",
                "[R] iescore with per-pipe K frozen at these Colebrook values: M2 3.9e-11 kg/s / 2.0e-12 K, M3 "
                "2.3e-12 kg/s / 5.7e-14 K; native Shifrinson law (alpha 0) misses by 0.0363 kg/s (scouting "
                "iescore_check.json)"]},
        "model": {"heat": {
            "regulation": "hydraulic_solve", "friction_law": "colebrook_white_clamond",
            "friction_detail": "Darcy f(Re), Re = 4|m| / (nu rho pi D): 64/Re below 2300, linear 2300-4000 between "
                               "64/2300 and 0.0491, Colebrook-White by Clamond's algorithm above 4000 (main.m:214-247); "
                               "loop law sum(+/- Kh m|m|) = 0 with Kh = 8 L f / (D^5 rho^2 pi^2 g), no local loss; D1 "
                               f"is fully turbulent (Re {sci(re_lo)}-{sci(re_hi)}). K_frozen_Pa_s2_kg2 = 8 f L / "
                               "(pi^2 rho D^5) at the reference (for the frozen-K gate D1-A-FROZENK).",
            "local_loss_alpha_dimless": 0.0, "heat_loss_law": "exp_lambda_per_length",
            "heat_loss_formula": "theta_end = theta_start exp(-lambda L / (cp m)), theta = T - Ta, lambda = "
                                 + "-".join(f"{x:g}" for x in (lam if len(lam) == 1 else (lam[0], lam[-1])))
                                 + " W/(m K) per metre of pipe (main.m:288-290); iescore equivalent U = lambda / (pi D)",
            "load_return": "fixed_To",
            "load_return_note": f"all {n_loads} loads are leaves and D1 has no single-outlet junction, so 'fixed' "
                                "and 'mix' give the same equations",
            "slack_node": 1, "slack_convention": "no_supply_inflow",
            "slack_convention_note": "H1 is the only source and a leaf (pipe P1 leaves it)",
            "slack_power_definition": "nodal",
            "slack_power_note": "P = cp m1 (Ts1 - Tr1), Tr1 the mixing value of the return inflows; equals the "
                                "enthalpy-exact power (load + losses) to "
                                f"{sci(abs(tot['energy_balance_residual_MW']))} MW here. The program prints "
                                f"cp |m1 + m2| (Ts1 - Tr1) = {printed_fai1:.2f} MW (defect B2), which is NOT the "
                                "reference.",
            "sign_convention": "injection_MW > 0 = heat supplied; load_MW > 0 = heat withdrawn; m_kg_s signed in the "
                               "pipe's from->to orientation (all positive at the reference)",
            "Ta_C": c["Ta_C"], "cp_J_kgK": cp, "rho_kg_m3": c["rho_kg_m3"], "nu_m2_s": c["nu_m2_s"],
            "g_m_s2": c["g_m_s2"], "Ts_supply_C": c["Ts_source_C"], "To_load_C": To,
            "solver_stop_published": f"reference = X1 state (Tol = 1e-10, {iter_x1} Newton steps) polished by an "
                                     "independent FD-Jacobian Newton to round-off (physical residuals <= "
                                     f"{sci(max(resid.values()))})"}},
        "constants": [
            {"name": "Ta_C", "value": c["Ta_C"], "status": "stated", "evidence_class": "F",
             "evidence": "E37G1H37data.m", "anchor": "E37G1H37data.m:110-238"},
            {"name": "cp_J_kgK", "value": cp, "status": "stated", "evidence_class": "F", "evidence": "main.m",
             "anchor": "main.m:288-290"},
            {"name": "rho_kg_m3", "value": c["rho_kg_m3"], "status": "stated", "evidence_class": "F", "evidence": "main.m",
             "anchor": "main.m:214-253"},
            {"name": "nu_m2_s", "value": c["nu_m2_s"], "status": "stated", "evidence_class": "F",
             "evidence": "main.m (kv)", "anchor": "main.m:214-253"},
            {"name": "g_m_s2", "value": c["g_m_s2"], "status": "stated", "evidence_class": "F", "evidence": "main.m",
             "anchor": "main.m:214-253"}],
        "network": {"heat": {"id_note": "1-based numbers of E37G1H37data.m (H<n>, P<n>); the scouting export is 0-based",
                             "nodes": nodes, "pipes": pipes, "loops": [loop]}},
        "states": [{
            "state_id": "d1_base",
            "description": f"the single D1 operating point ({n_loads} leaf loads, {tot['load_MW']:.1f} MW)",
            "boundary": {"slack_node": 1, "heat_fixed_Ts": [{"node": 1, "Ts_C": c["Ts_source_C"]}],
                         "configuration": f"loads fixed in MW with To = {To:g} degC at the load outlets"},
            "expected": [
                {"gate_ids": ["D1-A-M2", "D1-A-M3", "D1-A-FROZENK"], "tier": "A",
                 "answer_kind": "reference_solution_polished", "report_only": False,
                 "anchor": "honglin/out/d1_heat_solution.json polished_root_clamond",
                 "solver_stop": f"physical residuals: continuity {sci(resid['continuity_kg_s'])} kg/s, loop head "
                                f"{sci(resid['loop_head_m'])} m, supply/return mixing "
                                f"{sci(max(resid['supply_K'], resid['return_K']))} K",
                 "node_temperatures": [{"node": i + 1, "Ts_C": Ts[i], "Tr_C": Tr[i]} for i in range(len(Ts))],
                 "pipe_flows": [{"pipe": i + 1, "m_kg_s": m[i]} for i in range(len(m))],
                 "heat_sources": [{"node": 1, "injection_MW": slack_MW, "definition": "nodal"}]},
                {"gate_ids": ["D1-R-TOTALS"], "tier": "A", "answer_kind": "reference_solution_exported",
                 "report_only": True, "anchor": "honglin/out/d1_heat_solution.json totals (exported X1 state)",
                 "heat_totals": {"total_source_MW": tot["source_power_MW"], "total_load_MW": tot["load_MW"],
                                 "supply_loss_MW": tot["loss_supply_MW"], "return_loss_MW": tot["loss_return_MW"],
                                 "total_heat_loss_MW": tot["loss_supply_MW"] + tot["loss_return_MW"]}}]}],
        "data_traps": [
            {"trap_id": "d1-as-received-tolerance", "evidence_class": "R",
             "description": f"The as-received program stops at Tol = 1e-3: {sci(asis['m_kg_s'])} kg/s and "
                            f"{sci(max(asis['Ts_K'], asis['Tr_K']))} K from the root, and its txt outputs are printed "
                            "with few decimals.",
             "evidence": "d1_heat_solution.json checks.X0_asis_vs_X1", "handling": "only the polished root is used"},
            {"trap_id": "d1-printed-chp-heat", "evidence_class": "F",
             "description": f"The program prints a CHP heat of {printed_fai1:.3f} MW (cp |m1 + m2| (Ts1 - Tr1), "
                            "defect B2).",
             "evidence": "main.m:594", "handling": "slack power recomputed as cp m1 (Ts1 - Tr1)"},
            {"trap_id": "d1-friction-law", "evidence_class": "R",
             "description": "iescore's native Shifrinson friction misses the D1 flows by 0.036 kg/s (0.41 kg/s and "
                            "0.11 K with the IES134 Demo constants).",
             "evidence": "scouting iescore_check.json D_native_altshul_*, E_demo_law_constants",
             "handling": "gates need the Colebrook/Clamond law or the frozen K; D1-NEG is the negative control"}],
        "notes": ["Coverage is narrow: one source, one loop, no reversal, all-leaf loads, fully turbulent flow; the "
                  "laminar/transition branches, multiple sources and reversal handling are not exercised.",
                  "The electric side of D1 (modified IEEE-33) and its 1-node gas placeholder are not carried."]}
    write_json(out_dir / "honglin_d1_heat.json", case)
    return case


# ----------------------------------------------------------------------------------------------- policy_v2 imports
IMPORT_DIR = "import_v2"


def import_manifest(xval: Path) -> dict:
    man = json.loads(read_pinned(xval, f"{IMPORT_DIR}/MANIFEST.json").decode("utf-8"))
    need(man.get("host") == "gpu-host" and isinstance(man.get("files"), dict), "import_v2 manifest: unexpected layout")
    return man


def read_manifest_file(xval: Path, man: dict, rel: str) -> bytes:
    """The bytes of import_v2/<rel> after checking them against the pinned manifest (read once, then used)."""
    it = man["files"].get(rel)
    need(it is not None, f"import_v2/{rel} is not listed in import_v2/MANIFEST.json")
    p = xval / IMPORT_DIR / rel
    need(p.is_file(), f"import_v2/{rel} not found under {xval}")
    data = p.read_bytes()
    h = sha256_bytes(data)
    need(h == it["sha256"] and len(data) == it["bytes"], f"import_v2/{rel}: sha256 {h} != manifest {it['sha256']}")
    return data


def wheel_record_sha256(record: str, path: str) -> str:
    """The sha256 (hex) that a wheel's RECORD lists for `path` (urlsafe base64 without padding in RECORD)."""
    for line in record.splitlines():
        parts = line.rsplit(",", 2)
        if len(parts) == 3 and parts[0] == path:
            algo, _, b64 = parts[1].partition("=")
            need(algo == "sha256", f"RECORD: {path} hashed with {algo}")
            return base64.urlsafe_b64decode(b64 + "=" * (-len(b64) % 4)).hex()
    raise BuildError(f"RECORD has no entry for {path}")


def manifest_source(man: dict, rel: str, sid: str, kind: str, title: str, **extra) -> dict:
    it = man["files"][rel]
    return {"source_id": sid, "kind": kind, "title": title, "path": f"{IMPORT_DIR}/{rel}", "sha256": it["sha256"],
            "bytes": it["bytes"], **extra}


def manifest_record_source() -> dict:
    return {"source_id": "import_v2_manifest", "kind": "scout_artifact",
            "title": "import_v2/MANIFEST.json: sha256 of every file copied from the installed packages on gpu-host "
                     "for the policy_v2 import (pinned in PINNED_INPUTS of this converter)",
            "path": f"{IMPORT_DIR}/MANIFEST.json", "sha256": PINNED_INPUTS[f"{IMPORT_DIR}/MANIFEST.json"]}


def cyclomatic_count(node_ids, edges) -> int:
    """E - V + C of the graph given by node ids and (from, to) edges (definitions.independent_loops)."""
    parent = {i: i for i in node_ids}

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    for a, b in edges:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
    return len(edges) - len(parent) + len({find(i) for i in parent})


def cycle_from_signed_pipes(pipes: list, signs: dict) -> list:
    """Closed node sequence of the simple cycle formed by the pipes with a non-zero sign, traversed so that a +1 pipe
    points along the traversal (the SolUtil 'loop1' convention: clockwise 1, anti-clockwise -1)."""
    loop = {p["id"]: p for p in pipes if signs.get(p["id"], 0) != 0}
    start = next(p for p in loop.values() if signs[p["id"]] == 1)
    seq, used, node = [start["from"], start["to"]], {start["id"]}, start["to"]
    while node != seq[0]:
        nxt = [p for p in loop.values() if p["id"] not in used and node in (p["from"], p["to"])]
        need(len(nxt) == 1, f"loop pipes do not form a simple cycle at node {node}")
        p = nxt[0]
        used.add(p["id"])
        node = p["to"] if p["from"] == node else p["from"]
        seq.append(node)
    need(used == set(loop), "loop pipes do not form one simple cycle")
    return seq


def py_number(text: str, name: str) -> float:
    """The value of `name = <number>` in a Python source text (exactly one assignment)."""
    hits = re.findall(r"^[ \t]*" + name + r"[ \t]*=[ \t]*([0-9.]+(?:e[+-]?[0-9]+)?)[ \t]*(?:#.*)?$", text, re.M)
    need(len(hits) == 1, f"{name}: {len(hits)} literal assignments in the SolUtil source")
    return float(hits[0])


def solutil_colebrook(R: float, K: float) -> float:
    """Darcy f by SolUtil's colebrook() (Clamond's two-step solution, dhs_function.py), in Python floats."""
    X1 = K * R * 0.123968186335417556
    X2 = math.log(R) - 0.779397488455682028
    F = X2 - 0.2
    for _ in range(2):
        E = (math.log(X1 + F) + F - X2) / (1 + X1 + F)
        F = F - (1 + X1 + F + 0.5 * E) * E * (X1 + F) / (1 + X1 + F + E * (1 + E / 3))
    F = 1.151292546497022842 / F
    return F ** 2


def solutil_K(L: float, D: float, m: float, density: float, g: float, nu: float, eps: float) -> tuple:
    """(f, K) of one pipe exactly as SolUtil's load_hs computes them (dhs_function.py: Re from the workbook's
    'Massflow' column, 64/Re below 2300, a linear blend to colebrook(4000) up to 4000, colebrook above;
    K = 8 L f / (D^5 rho^2 pi^2 g) in head units, m per (kg/s)^2)."""
    v = abs(m) / (density * math.pi * (D ** 2) / 4)
    Re = v * D / nu
    if Re < 2300:
        f = 64. / Re
    elif Re <= 4000:
        f = ((solutil_colebrook(4000, eps / D) - 64 / 2300) / (4000 - 2300)) * (Re - 2300) + 64 / 2300
    else:
        f = solutil_colebrook(Re, eps / D)
    return f, 8 * L * f / (D ** 5 * density ** 2 * math.pi ** 2 * g)


def sheet_rows(wb, name: str, header: list) -> list:
    grid = wb.read_grid(name)
    need(bool(grid) and [h for h in grid[0] if h is not None][:len(header)] == header,
         f"SolUtil workbook sheet {name}: header {grid[0] if grid else None} != {header}")
    return [r[:len(header)] for r in grid[1:] if any(v is not None for v in r)]


SOLUTIL_URL = "https://github.com/rzyu45/SolUtil"
SOLUTIL_PKG = "/home/user/anaconda3/envs/ai4r-ies-xval/lib/python3.11/site-packages"
SOLUTIL_HOLDER = "Copyright (c) 2024 Ruizhi Yu"
SOLUTIL_LIU_CHANGES = ("changes by the SolUtil author (recorded by this project): the Barry Island network with every "
                       "diameter x4 of Table 4, three extra nodes (35 nodes, 35 pipes, 0-based numbers), the slack at "
                       "node 0, fixed-power sources at nodes 33 and 34, Ta 10 degC, the per-node load factors of the "
                       "load_fac sheet and SolUtil's own Colebrook K; changes by this project: JSON conversion, sign "
                       "conventions, the K exported unchanged")


def build_barry_solutil(xval: Path, out_dir: Path, built_date: str, command: str) -> dict:
    man = import_manifest(xval)
    sol = "ext_solutil_0.1.0"
    raw = {k: read_manifest_file(xval, man, f"{sol}/{k}") for k in
           ("BarryIsland.xlsx", "LICENSE", "RECORD", "METADATA", "dhs_function.py", "dhs_flow.py", "test_dhs_flow.py")}
    exp_raw = read_manifest_file(xval, man, "solutil_k/solutil_k_export.json")
    script_raw = read_manifest_file(xval, man, "solutil_k/solutil_k_export.py")
    need(b"from SolUtil.sysparser import load_hs" in script_raw and b".run(" not in script_raw
         and b"nr_method" not in script_raw, "SolUtil K export script: it must run the parser only (nothing solved)")
    wb_sha = sha256_bytes(raw["BarryIsland.xlsx"])
    need(wb_sha == SOLUTIL_WORKBOOK_SHA256, f"SolUtil workbook sha256 {wb_sha} != policy_v1's {SOLUTIL_WORKBOOK_SHA256}")
    record = raw["RECORD"].decode("utf-8")
    for k, path in (("BarryIsland.xlsx", "SolUtil/energyflow/test/test_dhs_flow/BarryIsland.xlsx"),
                    ("dhs_function.py", "SolUtil/sysparser/dhs_function.py"),
                    ("dhs_flow.py", "SolUtil/energyflow/dhs_flow.py"),
                    ("test_dhs_flow.py", "SolUtil/energyflow/test/test_dhs_flow.py"),
                    ("LICENSE", "solutil-0.1.0.dist-info/licenses/LICENSE")):
        need(wheel_record_sha256(record, path) == sha256_bytes(raw[k]), f"SolUtil: {k} differs from the wheel RECORD")
    meta = raw["METADATA"].decode("utf-8")
    need(re.search(r"^Name: SolUtil$", meta, re.M) and re.search(r"^Version: 0\.1\.0$", meta, re.M)
         and "License :: OSI Approved :: MIT License" in meta, "SolUtil METADATA: not SolUtil 0.1.0 (MIT)")
    lic_text = raw["LICENSE"].decode("utf-8").replace("\r\n", "\n")
    need(lic_text.startswith("MIT License") and SOLUTIL_HOLDER in lic_text, "SolUtil LICENSE is not the MIT text")
    # SolUtil's constants, read from its own source (no number of them is written in this converter)
    src = raw["dhs_function.py"].decode("utf-8")
    density, g, nu, eps = (py_number(src, n) for n in ("density", "g", "mu", "epsilon"))
    flow_src = raw["dhs_flow.py"].decode("utf-8")
    cp_hits = sorted(set(re.findall(r"\b(4[0-9]{3})\b", flow_src)))
    need(len(cp_hits) == 1, f"SolUtil dhs_flow.py: heat capacity literals {cp_hits}")
    cp = float(cp_hits[0])
    test_src = raw["test_dhs_flow.py"].decode("utf-8")
    need("df.phi *= np.asarray(bench['load_fac']['load_fac'])" in test_src and "rtol=1e-4" in test_src
         and "atol=1e-5" in test_src, "SolUtil test_dhs_flow.py: load_fac scaling or tolerances changed")
    test_lines = {t: i + 1 for i, ln in enumerate(test_src.splitlines()) for t in
                  ("df.phi *=", "rtol=1e-4", "atol=1e-5") if t in ln}
    exp = json.loads(exp_raw.decode("utf-8"))
    need(exp["workbook_sha256"] == wb_sha and exp["dhs_function_py_sha256"] == sha256_bytes(raw["dhs_function.py"])
         and exp["solutil_version"] == "0.1.0", "SolUtil K export: not made from these files")

    xl = load_pinned_module("xlsx_lite", xval, "benchmarks_wgu101/scripts/xlsx_lite.py")
    wb = xl.Workbook(io.BytesIO(raw["BarryIsland.xlsx"]))     # the checked bytes, not a re-read of the file
    need(wb.sheet_names() == ["setting", "pipe", "node", "loop", "load_fac", "bench_m", "bench_Ts", "bench_Tr",
                              "bench_phi_slack"], f"SolUtil workbook sheets {wb.sheet_names()}")
    setting = sheet_rows(wb, "setting", ["Ta", "Tsource", "Tload"])
    pipe_rows = sheet_rows(wb, "pipe", ["idx", "fnode", "tnode", "L (m)", "D (mm)", "lambda (W/mK)", "R (mK/W)",
                                        "Massflow (kg/s)", "Roughness (mm)", "delta"])
    node_rows = sheet_rows(wb, "node", ["idx", "type", "phi (MW)", "Ts", "Tr", "delta"])
    loop_rows = sheet_rows(wb, "loop", ["idx", "loop1"])
    fac = [r[0] for r in sheet_rows(wb, "load_fac", ["load_fac"])]
    bm = [r[0] for r in sheet_rows(wb, "bench_m", ["m"])]
    bts = [r[0] for r in sheet_rows(wb, "bench_Ts", ["Ts"])]
    btr = [r[0] for r in sheet_rows(wb, "bench_Tr", ["Tr"])]
    bphi = [r[0] for r in sheet_rows(wb, "bench_phi_slack", ["phi_slack"])]
    wb.close()
    Ta, Ts_src, To = (float(x) for x in setting[0])
    n_node, n_pipe = len(node_rows), len(pipe_rows)
    need((n_node, n_pipe) == (35, 35) == (exp["n_node"], exp["n_pipe"]), f"SolUtil: {n_node} nodes, {n_pipe} pipes")
    need([r[0] for r in node_rows] == list(range(n_node)) and [r[0] for r in pipe_rows] == list(range(n_pipe))
         and [r[0] for r in loop_rows] == list(range(n_pipe)), "SolUtil: idx columns are not 0..n-1")
    need(len(fac) == len(bts) == len(btr) == n_node and len(bm) == n_pipe and len(bphi) == 1, "SolUtil: sheet lengths")
    need(all(r[9] == 0 for r in pipe_rows) and all(r[5] == 0 for r in node_rows), "SolUtil: non-zero delta (leak) column")
    need([float(r[3]) for r in pipe_rows] == exp["L_m"] and [r[4] / 1000 for r in pipe_rows] == exp["D_m"]
         and [float(r[5]) for r in pipe_rows] == exp["lam_W_mK"] and [float(r[7]) for r in pipe_rows] == exp["m_init_kg_s"]
         and [r[1] for r in pipe_rows] == exp["pipe_from"] and [r[2] for r in pipe_rows] == exp["pipe_to"]
         and [float(r[2]) for r in node_rows] == exp["phi_MW"] and [r[1] for r in loop_rows] == exp["pinloop"]
         and (exp["Ta"], exp["Tsource"], exp["Tload"]) == ([Ta], [Ts_src], [To]),
         "SolUtil K export: parsed arrays differ from this converter's reading of the workbook")
    types_ = {r[0]: r[1] for r in node_rows}
    need(exp["slack_node"] == [i for i, t in types_.items() if t == 3] == [0]
         and exp["s_node"] == [i for i, t in types_.items() if t == 0] == [33, 34]
         and exp["l_node"] == [i for i, t in types_.items() if t == 2]
         and exp["I_node"] == [i for i, t in types_.items() if t == 1], "SolUtil: node types")
    # SolUtil's K re-derived here from the workbook with SolUtil's formulas and constants
    K_head = exp["K_head_m_per_kg2s2"]
    f_ref, k_dev = [], 0.0
    for r, Kx in zip(pipe_rows, K_head):
        f, Kc = solutil_K(float(r[3]), r[4] / 1000, float(r[7]), density, g, nu, eps)
        f_ref.append(f)
        k_dev = max(k_dev, abs(Kc - Kx) / Kx if Kx else abs(Kc))
    need(k_dev <= 1e-12, f"SolUtil K re-derived here differs from SolUtil's own by {k_dev:.2e} (relative)")
    zero_len = [r[0] for r in pipe_rows if r[3] == 0]
    need(len({r[8] for r in pipe_rows}) == 1, "SolUtil: the Roughness (mm) column is not uniform")
    need(all(K_head[k] == 0.0 for k in zero_len), "SolUtil: a zero-length pipe with K != 0")
    rg = density * g                       # head (m) -> pressure (Pa)
    pipes = [{"id": r[0], "from": r[1], "to": r[2], "L_m": float(r[3]), "D_mm": float(r[4]),
              "lambda_W_mK": float(r[5]), "m_init_kg_s": float(r[7]), "K_frozen_Pa_s2_kg2": K_head[r[0]] * rg,
              "darcy_f_at_reference_dimless": f_ref[r[0]]} for r in pipe_rows]
    role = {3: "slack_source", 0: "source", 2: "load", 1: "junction"}
    nodes, inj = [], []
    for r, fk in zip(node_rows, fac):
        i, t, phi = r[0], r[1], float(r[2])
        rec = {"id": i, "role": role[t], "type_raw": t, "Ts_init_C": float(r[3]), "Tr_init_C": float(r[4])}
        eff = phi * fk                     # SolUtil's own test: df.phi *= load_fac (float64 product)
        if t == 2:
            rec["load_MW"] = eff
            rec["label"] = f"load (type 2): workbook phi {phi!r} MW x load_fac {fk!r}"
        elif t == 0:
            inj.append({"node": i, "injection_MW": eff})
            rec["label"] = f"fixed-power source (type 0): workbook phi {phi!r} MW x load_fac {fk!r} = injection"
        elif t == 3:
            rec["label"] = (f"slack (type 3): workbook phi {phi!r} MW x load_fac {fk!r} is SolUtil's initial guess of "
                            "the slack power (not an input)")
        else:
            need(phi == 0.0, f"SolUtil junction {i} with phi {phi}")
            rec["label"] = f"junction (type 1): load_fac {fk!r} multiplies phi 0"
        nodes.append(rec)
    signs = {r[0]: r[1] for r in loop_rows}
    seq = cycle_from_signed_pipes(pipes, signs)
    loop = loop_from_nodes(seq, pipes)
    need(dict(zip(loop["pipes"], loop["signs"])) == {k: s for k, s in signs.items() if s}, "SolUtil loop1 signs")
    n_loops = cyclomatic_count([n["id"] for n in nodes], [(p["from"], p["to"]) for p in pipes])
    need(n_loops == 1, f"SolUtil workbook: {n_loops} independent loops")
    # integrity of SolUtil's stored output (bench sheets): node balance and the load / source / slack equations
    net_in = {i: 0.0 for i in range(n_node)}
    for p, mk in zip(pipes, bm):
        net_in[p["from"]] -= mk
        net_in[p["to"]] += mk
    eq_load = max(abs(cp * net_in[n["id"]] * (bts[n["id"]] - To) / 1e6 - n["load_MW"]) for n in nodes if "load_MW" in n)
    eq_src = max(abs(cp * -net_in[s["node"]] * (Ts_src - btr[s["node"]]) / 1e6 - s["injection_MW"]) for s in inj)
    eq_junc = max(abs(net_in[n["id"]]) for n in nodes if n["role"] == "junction")
    slack_phi = cp * -net_in[0] * (Ts_src - btr[0]) / 1e6
    need(eq_load < 1e-4 and eq_src < 1e-4 and eq_junc < 1e-5 and abs(slack_phi - bphi[0]) < 1e-4,
         f"SolUtil bench sheets: load {eq_load:.1e} MW, source {eq_src:.1e} MW, junction {eq_junc:.1e} kg/s, slack "
         f"{abs(slack_phi - bphi[0]):.1e} MW")
    rev = sorted(p["id"] for p, mk in zip(pipes, bm) if mk < 0)
    supply_in = {i: [p["id"] for p, mk in zip(pipes, bm) if (p["to"] == i and mk > 0) or (p["from"] == i and mk < 0)]
                 for i in [0] + [s["node"] for s in inj]}
    need(all(not v for v in supply_in.values()), f"SolUtil bench: supply inflow at the slack or a source {supply_in}")
    need(bts[0] == Ts_src and all(bts[s["node"]] == Ts_src for s in inj), "SolUtil bench: source Ts != Tsource")
    k_sha = sha256_bytes(canon([p["K_frozen_Pa_s2_kg2"] for p in pipes]).encode("utf-8"))
    dset = sorted({p["D_mm"] for p in pipes})
    loads = [n["load_MW"] for n in nodes if "load_MW" in n]
    stop = (f"SolUtil DhsFlow.run(): IPOPT hydraulics and a Solverz Newton temperature solve, repeated until "
            f"max|F| < 1e-5 in mixed units or 100 passes (dhs_flow.py); its regression test accepts the run within "
            f"rtol 1e-4 / atol 1e-5 of the bench sheets (test_dhs_flow.py:{test_lines['rtol=1e-4']})")
    exp_note = ("SolUtil's OWN output, not published answers and not a reference solution: the bench_m / bench_Ts / "
                "bench_Tr / bench_phi_slack sheets that SolUtil's regression test compares its run() with "
                f"(test_dhs_flow.py:{test_lines['df.phi *=']}-{test_lines['atol=1e-5'] + 2}); printed with 6 "
                "decimals; Gu-group lineage (policy lineage.gu_group). answer_kind external_closed_code_output is the "
                "format's kind for another code's finished run that this project did not perform (SolUtil itself "
                "is open source, MIT)")
    case = {
        "format": FORMAT, "format_version": FORMAT_VERSION, "case_id": "barry_solutil/test_workbook",
        "title": "SolUtil Barry Island test workbook (35 nodes, 35 pipes, 1 loop; SolUtil 0.1.0 package data)",
        "carriers": ["heat"],
        "description": ("The Barry Island heat network as SolUtil 0.1.0 ships it for its own regression test "
                        "(SolUtil/energyflow/test/test_dhs_flow/BarryIsland.xlsx): every diameter 4x Table 4 of Liu "
                        "et al. 2016, per-node load factors 0.78-9.77 applied to every node's phi as SolUtil's test "
                        "does, two fixed-power sources and the slack, Ta 10 degC, and the per-pipe K that SolUtil "
                        "computes from the workbook (Colebrook at the workbook's initial flows), exported unchanged "
                        "for every code (policy rule R8). The stored bench sheets are SolUtil's own output (report "
                        "only). A code-vs-code case of the Gu-group lineage; not Liu's published configuration "
                        "(that is barry_liu2016/paper)."),
        "provenance": {
            "licence": {
                "spdx": "MIT AND CC-BY-4.0", "public": True, "release_decision": "keep_notice",
                "removable_for_public_release": True,
                "terms": ("MIT licence of SolUtil (" + SOLUTIL_HOLDER + "; full text: "
                          "cases/benchmarks/barry_solutil/LICENSE.solutil.txt), which covers the workbook shipped in "
                          "the SolUtil 0.1.0 package. The network is an adaptation of the Barry Island network of "
                          + BARRY_CITATION + ", an open-access article under the Creative Commons Attribution 4.0 "
                          "International licence (" + CC_BY_4_URL + "): redistribution and adaptation allowed with "
                          "attribution and an indication of changes; " + SOLUTIL_LIU_CHANGES + "."),
                "attribution": (f"Data from SolUtil 0.1.0 ({SOLUTIL_URL}, PyPI 'SolUtil'), MIT, {SOLUTIL_HOLDER}. "
                                f"Network adapted from the Barry Island network of {BARRY_CITATION}, CC BY 4.0 "
                                f"({CC_BY_4_URL}); changes in the licence terms."),
                "notice_file": "cases/benchmarks/barry_solutil/NOTICE.txt",
                "components": [
                    {"spdx": "MIT", "holder": "Ruizhi Yu (" + SOLUTIL_HOLDER + ")",
                     "scope": "the workbook data (network, loads, load factors, bench sheets) and the K that SolUtil "
                              "computes from it",
                     "attribution": f"SolUtil 0.1.0, {SOLUTIL_URL}", "url": SOLUTIL_URL},
                    {"spdx": "CC-BY-4.0", "holder": "The Authors of Liu et al. 2016 (Elsevier Ltd., publisher)",
                     "scope": "network topology, lengths, heat-loss coefficients and base loads: an adaptation of the "
                              "Barry Island network of Liu et al. 2016 (Table 4, Fig. 10); " + SOLUTIL_LIU_CHANGES,
                     "attribution": BARRY_CITATION, "url": CC_BY_4_URL}]},
            "sources": [
                manifest_source(man, f"{sol}/BarryIsland.xlsx", "solutil_workbook", "package_data",
                                "SolUtil 0.1.0 wheel: SolUtil/energyflow/test/test_dhs_flow/BarryIsland.xlsx (MIT)",
                                url=SOLUTIL_URL, commit="cfe3f09",
                                note=f"copied read-only from {SOLUTIL_PKG} (env ai4r-ies-xval, gpu-host); equals the "
                                     "wheel's RECORD hash and the sha256 registered by policy_v1 (rzyu45/SolUtil commit "
                                     "cfe3f09)"),
                manifest_source(man, f"{sol}/RECORD", "solutil_wheel_record", "package_data",
                                "solutil-0.1.0.dist-info/RECORD (hashes of the installed wheel's files)"),
                manifest_source(man, f"{sol}/LICENSE", "solutil_licence", "package_data",
                                "solutil-0.1.0.dist-info/licenses/LICENSE (MIT, " + SOLUTIL_HOLDER + ")"),
                manifest_source(man, f"{sol}/dhs_function.py", "solutil_dhs_function", "package_data",
                                "SolUtil/sysparser/dhs_function.py: load_hs() and colebrook(), the K formula and "
                                "SolUtil's constants (read from it by this converter)"),
                manifest_source(man, f"{sol}/dhs_flow.py", "solutil_dhs_flow", "package_data",
                                "SolUtil/energyflow/dhs_flow.py: DhsFlow model equations and run() stop"),
                manifest_source(man, f"{sol}/test_dhs_flow.py", "solutil_test", "package_data",
                                "SolUtil/energyflow/test/test_dhs_flow.py: the regression test (load_fac scaling, "
                                "bench comparison)"),
                manifest_source(man, "solutil_k/solutil_k_export.json", "solutil_k_export", "program_output",
                                "SolUtil 0.1.0 load_hs() of the workbook on gpu-host (ai4r-ies-xval, "
                                f"{exp['python']}, numpy {exp['numpy_version']}): parsed arrays and the per-pipe K "
                                "(nothing solved)"),
                manifest_source(man, "solutil_k/solutil_k_export.py", "solutil_k_export_script", "program",
                                "the export script (this import; runs SolUtil's parser only)"),
                manifest_record_source()],
            "converter": converter_block(command, [
                reader_record("benchmarks_wgu101/scripts/xlsx_lite.py",
                              "stdlib zip/XML .xlsx parser (scouting round), given the checked workbook bytes")]),
            "built_date": built_date,
            "scouting_record": {"path": SCOUT_RECORD, "note": "entry 4 (xsolvers scout: SolUtil, TESPy and iescore "
                                                              "on this workbook) and entry 5 (critic, gap G1, step 4(b))"},
            "evidence": [
                f"[R] workbook sha256 {wb_sha} = policy_v1's registered hash = the SolUtil 0.1.0 wheel RECORD entry "
                "(this converter)",
                f"[R] SolUtil's per-pipe K (load_hs on gpu-host) re-derived here from the workbook with SolUtil's "
                f"formulas and constants: max relative difference {k_dev:.1e}; sha256 of the K vector "
                f"(K_frozen_Pa_s2_kg2, canonical JSON) {k_sha}",
                f"[R] the loop sheet's loop1 signs equal the one fundamental cycle {seq} of the pipe graph "
                f"(independent loops {n_loops})",
                f"[R] bench sheets (SolUtil's output, 6 decimals): node balance {eq_junc:.1e} kg/s at junctions; load "
                f"equation cp q (Ts - Tload) = load {eq_load:.1e} MW, source equation {eq_src:.1e} MW, slack "
                f"cp q (Tsource - Tr) = bench_phi_slack within {abs(slack_phi - bphi[0]):.1e} MW (cp {cp:g}); reversed "
                f"pipes {rev}; no supply inflow at the slack or the sources",
                f"[F] diameters {[int(d) for d in dset]} mm (4x the Liu Table 4 set 32-125 mm); loads "
                f"{min(loads):.4f}-{max(loads):.4f} MW after load_fac; zero-length pipes {zero_len}",
                "[R] scouting (xsolvers, seen before policy_v1): iescore, SolUtil polished and TESPy agree on this "
                "workbook to 1.0e-11 kg/s, 2.6e-13 K; shipped SolUtil 4.2e-5 kg/s; bench sheets vs shipped SolUtil "
                "4.9e-7 kg/s (out/barry/xcheck_barry_island.json)"]},
        "model": {"heat": {
            "regulation": "hydraulic_solve", "friction_law": "colebrook_white",
            "friction_detail": ("one frozen K per pipe (K_frozen_Pa_s2_kg2), used unchanged by every code: SolUtil "
                                "evaluates the Darcy f ONCE, at the workbook's 'Massflow (kg/s)' column (an initial "
                                "guess, not the solution), by Clamond's two-step Colebrook-White solution, 64/Re below "
                                "Re 2300 and a linear blend 2300-4000, Re = v D / nu with its own constants (constants: "
                                "density_kg_m3, nu_m2_s, colebrook_roughness_mm, g_m_s2), K_head = 8 f L / (D^5 rho^2 "
                                "pi^2 g) in m per (kg/s)^2 (dhs_function.py load_hs); K_frozen_Pa_s2_kg2 = K_head rho g. "
                                "Loop law K m|m| summed with the loop1 signs (one loop). darcy_f_at_reference_dimless "
                                "is SolUtil's f at the workbook flows. The workbook's 'Roughness (mm)' and 'R (mK/W)' "
                                "columns are not read by SolUtil (data traps)."),
            "local_loss_alpha_dimless": 0.0, "heat_loss_law": "exp_lambda_per_length",
            "heat_loss_formula": ("theta_out = theta_in exp(-lambda L / (cp |m|)), theta = T - Ta, lambda in W/(m K) "
                                  "per metre (dhs_flow.py temperature drop); iescore equivalent U = lambda / (pi D)"),
            "load_return": "mix",
            "load_return_note": "load outlet water at Tload mixes with the return inflows of the load node (dhs_flow.py "
                                "return temperature)",
            "slack_node": 0, "slack_convention": "no_supply_inflow",
            "slack_convention_note": ("the slack (node 0) and the two sources (33, 34) receive no supply water in "
                                      "SolUtil's stored solution (this converter) and in the scouting runs, so pin and "
                                      "mix coincide; SolUtil itself mixes (its source equation)"),
            "slack_power_definition": "nodal",
            "slack_power_note": "phi_slack = cp |q| (Tsource - Tr) at the slack node (dhs_flow.py heat power)",
            "sign_convention": ("injection_MW > 0 = heat supplied by a fixed-power source; load_MW > 0 = heat withdrawn; "
                                "m_kg_s signed in the pipe's fnode->tnode orientation (pipe sheet)"),
            "Ta_C": Ta, "cp_J_kgK": cp, "rho_kg_m3": None, "nu_m2_s": None, "g_m_s2": None,
            "Ts_supply_C": Ts_src, "To_load_C": To,
            "initial_guess_note": "node Ts/Tr columns (70/30) and the pipe 'Massflow' column are SolUtil's initial "
                                  "values; the Massflow column also fixes K",
            "solver_stop_published": stop}},
        "constants": [
            {"name": "Ta_C", "value": Ta, "status": "stated", "evidence_class": "F", "evidence": "setting sheet 'Ta'"},
            {"name": "Ts_supply_C", "value": Ts_src, "status": "stated", "evidence_class": "F",
             "evidence": "setting sheet 'Tsource' (sources and slack)"},
            {"name": "To_load_C", "value": To, "status": "stated", "evidence_class": "F",
             "evidence": "setting sheet 'Tload'"},
            {"name": "cp_J_kgK", "value": cp, "status": "stated", "evidence_class": "F",
             "evidence": "hard-coded in SolUtil (dhs_flow.py)"},
            {"name": "density_kg_m3", "value": density, "status": "stated", "evidence_class": "F",
             "evidence": "SolUtil dhs_function.py 'density': enters only K (and K_frozen_Pa_s2_kg2 = K_head rho g)"},
            {"name": "nu_m2_s", "value": nu, "status": "stated", "evidence_class": "F",
             "evidence": "SolUtil dhs_function.py 'mu', used as a KINEMATIC viscosity in Re = v D / mu"},
            {"name": "colebrook_roughness_mm", "value": eps * 1000, "status": "stated", "evidence_class": "F",
             "evidence": "SolUtil dhs_function.py 'epsilon' (m), hard-coded for every pipe"},
            {"name": "g_m_s2", "value": g, "status": "stated", "evidence_class": "F",
             "evidence": "SolUtil dhs_function.py 'g'"},
            {"name": "workbook_roughness_column_mm", "value": float(pipe_rows[0][8]), "status": "stated",
             "evidence_class": "F", "evidence": "pipe sheet 'Roughness (mm)', the same on every pipe; NOT read by SolUtil"}],
        "network": {"heat": {
            "id_note": "0-based idx of the workbook's node and pipe sheets (as shipped)",
            "nodes": nodes, "pipes": pipes, "loops": [loop]}},
        "states": [{
            "state_id": "solutil_test",
            "description": ("the operating point of SolUtil's own regression test: every node's phi multiplied by its "
                            "load_fac (test_dhs_flow.py), node 0 the slack at Tsource, sources 33 and 34 at fixed power"),
            "boundary": {"slack_node": 0, "heat_fixed_Ts": [{"node": 0, "Ts_C": Ts_src}], "heat_fixed_injection": inj,
                         "configuration": "loads in MW with Tload at the load outlets; sources supply at Tsource"},
            "expected": [{
                "gate_ids": ["BARRYSU-R-BENCH"], "tier": "B", "answer_kind": "external_closed_code_output",
                "report_only": True, "printed_decimals": 6, "solver_stop": stop, "note": exp_note,
                "anchor": "BarryIsland.xlsx sheets bench_m, bench_Ts, bench_Tr, bench_phi_slack",
                "node_temperatures": [{"node": i, "Ts_C": float(bts[i]), "Tr_C": float(btr[i])} for i in range(n_node)],
                "pipe_flows": [{"pipe": p["id"], "m_kg_s": float(mk)} for p, mk in zip(pipes, bm)],
                "heat_sources": [{"node": 0, "injection_MW": float(bphi[0]), "definition": "nodal"}]}]}],
        "data_traps": [
            {"trap_id": "solutil-k-at-initial-flows", "evidence_class": "F",
             "description": "SolUtil computes K once, from the workbook's 'Massflow' initial guess, not at the solution: "
                            "its 'Colebrook' law is a frozen K.",
             "evidence": "dhs_function.py load_hs (v from the Massflow column)",
             "handling": "K exported from SolUtil and given unchanged to every code (K_frozen_Pa_s2_kg2; policy R8)"},
            {"trap_id": "solutil-roughness-and-r-ignored", "evidence_class": "F",
             "description": "The pipe sheet's 'Roughness (mm)' (0.4) and 'R (mK/W)' columns are not read; SolUtil uses "
                            "a hard-coded roughness and the 'lambda (W/mK)' column.",
             "evidence": "dhs_function.py load_hs reads lambda, D, L and Massflow only",
             "handling": "not carried as model inputs (constants: workbook_roughness_column_mm, colebrook_roughness_mm)"},
            {"trap_id": "solutil-load-fac-every-node", "evidence_class": "F",
             "description": "SolUtil's test multiplies EVERY node's phi by its load_fac, the two fixed-power sources "
                            "included; the slack's phi is only an initial guess.",
             "evidence": f"test_dhs_flow.py:{test_lines['df.phi *=']}",
             "handling": "load_MW and injection_MW are the products (float64), each node's label keeps phi and load_fac"},
            {"trap_id": "solutil-zero-length-pipes", "evidence_class": "F",
             "description": f"Pipes {zero_len} have L = 0 (K = 0, no heat loss).",
             "evidence": "pipe sheet 'L (m)'",
             "handling": "kept as shipped; a code that refuses L = 0 says so in its record (the data are not altered)"},
            {"trap_id": "solutil-bench-is-own-output", "evidence_class": "R",
             "description": "The bench sheets are SolUtil's own regression output at its shipped stop, not Liu et al.'s "
                            "numbers (critic gap G1).",
             "evidence": "scouting xcheck_barry_island.json: bench vs shipped SolUtil 4.9e-7 kg/s, vs a converged "
                         "solve 4.2e-5 kg/s",
             "handling": "report only (BARRYSU-R-BENCH); the code-vs-code gates compare converged codes"},
            {"trap_id": "solutil-mu-is-kinematic", "evidence_class": "F",
             "description": "SolUtil's 'mu' is used as a kinematic viscosity (Re = v D / mu).",
             "evidence": "dhs_function.py load_hs", "handling": "recorded as nu_m2_s"}],
        "variants_not_included": [
            {"variant_id": "barry_liu2016_paper",
             "description": "Liu et al. 2016's own configuration with published answers (32 nodes, Table 4 diameters)",
             "why_not_included": "a separate case (barry_liu2016/paper)"}],
        "notes": [
            "Gu-group lineage (policy lineage): SolUtil, wgu-101 HS1 and the PaperDT workbook all derive from Liu's "
            "Barry Island network; this case satisfies no public sign-off item through SolUtil, only through TESPy.",
            "Every BARRYSU code uses K_frozen_Pa_s2_kg2 unchanged; a code working in head units divides by rho g with "
            "the constants density_kg_m3 and g_m_s2 (SolUtil's)."]}
    write_json(out_dir / "barry_solutil_test_workbook.json", case)
    with open(out_dir / "LICENSE.solutil.txt", "w", encoding="utf-8", newline="\n") as fh:
        fh.write(lic_text if lic_text.endswith("\n") else lic_text + "\n")
    return case


PP_URL = "https://github.com/e2nIEE/pandapipes"
PP_PKG = "/home/user/anaconda3/envs/ai4r-ies-pp/lib/python3.11/site-packages"
PP_ROOT = "ext_pandapipes_0.16.0"
PP_NET = "pandapipes/networks/network_files/openmodelica_test_networks/heat_transfer_cases/delta_2sinks.json"
PP_TEST = "pandapipes/test/openmodelica_comparison/test_heat_transfer_openmodelica.py"
PP_CMP = "pandapipes/test/openmodelica_comparison/pipeflow_openmodelica_comparison.py"
PP_TOOLBOX = "pandapipes/pf/derivative_toolbox.py"
PP_CALC = "pandapipes/pf/derivative_calculation.py"
PP_ANALYTIC = "pandapipes/test/pipeflow_internals/test_pipeflow_analytic_comparison.py"
PP_HOLDER = ("Fraunhofer Institute for Energy Economics and Energy System Technology (IEE), Kassel, and University of "
             "Kassel")


def pp_tables(data: bytes) -> dict:
    """A pandapipes net JSON (pandapower io format) as {table: (columns, index, rows)} and {'fluid': properties},
    parsed as data with the json module only."""
    d = json.loads(data.decode("utf-8"))
    need(d.get("_class") == "pandapipesNet", "pandapipes JSON: not a pandapipesNet")
    obj = d["_object"]
    obj = json.loads(obj) if isinstance(obj, str) else obj
    out = {}
    for k, t in obj.items():
        if isinstance(t, dict) and t.get("_class") == "DataFrame":
            o = t["_object"]
            o = json.loads(o) if isinstance(o, str) else o
            need(t.get("orient") == "split", f"pandapipes JSON table {k}: orient {t.get('orient')}")
            out[k] = (o["columns"], o["index"], o["data"])
    if "fluid" in obj:
        fo = obj["fluid"]["_object"]
        fo = json.loads(fo) if isinstance(fo, str) else fo
        props = {}
        for name, pr in fo["all_properties"].items():
            po = pr["_object"]
            po = json.loads(po) if isinstance(po, str) else po
            props[name] = (pr["_class"], po.get("value"))
        out["fluid"] = {"name": fo.get("name"), "type": fo.get("fluid_type"), "properties": props}
    return out


def pp_records(tab) -> list:
    cols, idx, rows = tab
    return [dict(zip(cols, r), _index=i) for i, r in zip(idx, rows)]


def pp_census(xval: Path, man: dict) -> list:
    """Independent loops of every reference net pandapipes 0.16.0 ships (OpenModelica and STANET comparison nets):
    on the pipes only (definitions.independent_loops) and with every other two-junction element (valves, pumps)
    counted as a branch."""
    out = []
    pre = f"{PP_ROOT}/pandapipes/networks/network_files/"
    for rel in sorted(r for r in man["files"] if r.startswith(pre) and r.endswith(".json")
                      and ("openmodelica_test_networks/" in r or "stanet_test_networks/" in r)):
        t = pp_tables(read_manifest_file(xval, man, rel))
        junctions = [r["_index"] for r in pp_records(t["junction"])]
        branches = {k: [(r["from_junction"], r["to_junction"]) for r in pp_records(v)]
                    for k, v in t.items() if k != "fluid" and not k.startswith("res_")
                    and {"from_junction", "to_junction"} <= set(v[0]) and v[2]}
        pipes = branches.get("pipe", [])
        allb = [e for v in branches.values() for e in v]
        refs = sorted({c for k, v in t.items() if k != "fluid" for c in v[0] if c.endswith(("_om", "_stanet"))})
        out.append({"net": rel[len(pre):], "junctions": len(junctions), "pipes": len(pipes),
                    "other_branches": {k: len(v) for k, v in branches.items() if k != "pipe"},
                    "loops_pipes": cyclomatic_count(junctions, pipes), "loops_all_branches": cyclomatic_count(junctions, allb),
                    "fixed_pressure_nodes": len(t["ext_grid"][2]) if "ext_grid" in t else 0,
                    "temperature_reference": "T_om" in refs or "T_stanet" in refs, "reference_columns": refs,
                    "fluid": t.get("fluid", {}).get("type")})
    return out


def line_of(text: str, needle: str, after: int = 0) -> int:
    for i, ln in enumerate(text.splitlines(), 1):
        if i > after and needle in ln:
            return i
    raise BuildError(f"line {needle!r} not found")


def build_pandapipes(xval: Path, out_dir: Path, built_date: str, command: str) -> dict:
    man = import_manifest(xval)
    rels = {"net": PP_NET, "test": PP_TEST, "cmp": PP_CMP, "toolbox": PP_TOOLBOX, "calc": PP_CALC,
            "analytic": PP_ANALYTIC, "licence": "pandapipes-0.16.0.dist-info/licenses/LICENSE",
            "record": "pandapipes-0.16.0.dist-info/RECORD", "meta": "pandapipes-0.16.0.dist-info/METADATA"}
    raw = {k: read_manifest_file(xval, man, f"{PP_ROOT}/{v}") for k, v in rels.items()}
    record = raw["record"].decode("utf-8")
    for k in ("net", "test", "cmp", "toolbox", "calc", "analytic", "licence"):
        need(wheel_record_sha256(record, rels[k]) == sha256_bytes(raw[k]), f"pandapipes: {rels[k]} differs from RECORD")
    meta = raw["meta"].decode("utf-8")
    need(re.search(r"^Name: pandapipes$", meta, re.M) and re.search(r"^Version: 0\.16\.0$", meta, re.M),
         "pandapipes METADATA: not pandapipes 0.16.0")
    lic_text = raw["licence"].decode("utf-8").replace("\r\n", "\n")
    need("Fraunhofer Institute for Energy Economics" in lic_text and "University of Kassel" in lic_text
         and "Redistribution and use in source and binary forms" in lic_text and "Neither the name of the copyright "
         "holder" in lic_text, "pandapipes LICENSE is not the BSD 3-Clause text")
    # the validation test's own tolerances for this net, quoted verbatim (policy_v2 PPD-HEAT-C, as policy_v1's
    # tolerance_rule for PP-HEAT-C asks of a pandapipes net)
    test = raw["test"].decode("utf-8")
    t0 = line_of(test, "def test_case_delta_2sinks(")
    asserts = {}
    for key, txt in (("temp", "assert np.all(temp_diff_mean < 0.007)"), ("p", "assert np.all(p_diff < 0.02)"),
                     ("v", "assert np.all(v_diff_abs < 0.05)")):
        ln = line_of(test, txt, after=t0)
        need(ln - t0 <= 12, f"pandapipes test: {txt!r} not in test_case_delta_2sinks")
        asserts[key] = (ln, txt)
    call = line_of(test, "pipeflow_openmodelica_comparison(", after=t0)
    cmp_ = raw["cmp"].decode("utf-8")
    cmp_lines = {"pipeflow": line_of(cmp_, "pp.pipeflow(net, stop_condition=\"tol\""),
                 "v_abs": line_of(cmp_, "v_diff_abs = np.abs(v_om - v_mean_pandapipes)"),
                 "v_round": line_of(cmp_, "v_mean_pandapipes = net['res_%s' %element].v_mean_m_per_s"),
                 "p_round": line_of(cmp_, "p_pandapipes = net.res_junction.p_bar.loc[p_valid]"),
                 "T_int": line_of(cmp_, "T_mean_om = np.arange(num_of_pipes)"),
                 "T_mean": line_of(cmp_, "T_mean_om[i] = st.mean(T_om[i])")}
    tb = raw["toolbox"].decode("utf-8")
    tb_lines = {"exp": line_of(tb, "* np.exp(- alpha[branches_flow] * length[branches_flow] / (cp_b[branches_flow] "
                                   "* mdot[branches_flow]))"),
                "alpha": line_of(tb, "alpha = branch_pit[:, IdxBranch.ALPHA] * np.pi * branch_pit[:, IdxBranch.DO]"),
                "cw": line_of(tb, "return lambda_cb ** (-1 / 2) + 2 * np.log10(2.51 / (re_nz * np.sqrt(lambda_cb)) "
                                  "+ k_nz / (3.71 * d_nz))")}
    calc = raw["calc"].decode("utf-8")
    calc_lines = {"cb_tol": line_of(calc, 'tolerance = options.get("tolerance_colebrook", 1e-4)')}
    an = raw["analytic"].decode("utf-8")
    an_line = line_of(an, "def test_temperature_internal_nodes_masche_1load(")

    t = pp_tables(raw["net"])
    fl = t["fluid"]
    need(fl["type"] == "liquid" and all(c == "FluidPropertyConstant" for c, _ in fl["properties"].values()),
         f"pandapipes net: fluid {fl['name']} is not a constant-property liquid")
    rho, mu, cp = (float(fl["properties"][k][1]) for k in ("density", "viscosity", "heat_capacity"))
    J = pp_records(t["junction"])
    P = pp_records(t["pipe"])
    E = pp_records(t["ext_grid"])
    S = pp_records(t["sink"])
    filled = sorted(k for k, v in t.items() if k != "fluid" and v[2])
    need(set(filled) <= {"junction", "junction_geodata", "pipe", "pipe_geodata", "ext_grid", "sink"},
         f"pandapipes net: unexpected tables {filled}")
    need(len(E) == 1 and E[0]["type"] == "pt" and all(j["height_m"] == 0.0 for j in J)
         and all(p["loss_coefficient"] == 0.0 and p["qext_w"] == 0.0 and p["in_service"] for p in P)
         and len({p["text_k"] for p in P}) == 1, "pandapipes net: not a flat pt-ext-grid net with uniform ambient")
    ext = E[0]
    T_amb = P[0]["text_k"] - 273.15
    Ts0 = ext["t_k"] - 273.15
    nodes = []
    for j in J:
        rec = {"id": j["_index"], "role": "slack_source" if j["_index"] == ext["junction"] else "junction",
               "label": f"pandapipes junction {j['_index']}"}
        w = [s["mdot_kg_per_s"] * s["scaling"] for s in S if s["junction"] == j["_index"]]
        if w:
            rec["role"], rec["withdrawal_prescribed_kg_s"] = "load", float(sum(w))
            rec["label"] += f" with a sink of {sum(w):g} kg/s"
        nodes.append(rec)
    pipes = [{"id": p["_index"], "from": p["from_junction"], "to": p["to_junction"], "L_m": p["length_km"] * 1000.0,
              "D_m": p["diameter_m"], "rough_mm": p["k_mm"], "lambda_W_mK": p["alpha_w_per_m2k"] * math.pi * p["diameter_m"],
              "label": f"pandapipes pipe {p['_index']}: alpha {p['alpha_w_per_m2k']:g} W/(m2 K) on pi D, {p['sections']} "
                       "sections"} for p in P]
    n_loops = cyclomatic_count([n["id"] for n in nodes], [(p["from"], p["to"]) for p in pipes])
    need(n_loops == 1, f"pandapipes delta_2sinks: {n_loops} independent loops")
    seq = [pipes[0]["from"], pipes[0]["to"]]
    while len(seq) < len(nodes) + 1:
        nxt = [p for p in pipes if seq[-1] in (p["from"], p["to"]) and {p["from"], p["to"]} != {seq[-2], seq[-1]}]
        seq.append(nxt[0]["to"] if nxt[0]["from"] == seq[-1] else nxt[0]["from"])
    loop = loop_from_nodes(seq, pipes)
    census = pp_census(xval, man)
    heat_nets = [c for c in census if c["temperature_reference"]]
    best = max(c["loops_pipes"] for c in heat_nets)
    need(best < 2 and all("heat_transfer_cases/" in c["net"] for c in heat_nets),
         "a pandapipes reference net with temperature results has >= 2 independent loops: revisit policy_v2")
    multi = [c for c in census if c["loops_pipes"] >= 2 or c["loops_all_branches"] >= 2]
    need(all(not c["temperature_reference"] for c in multi), "pandapipes census: a multi-loop net with temperatures")
    multi_txt = "; ".join(f"{c['net']} ({c['fluid']}, {c['loops_pipes']} on its pipes, {c['loops_all_branches']} with "
                          f"{', '.join(sorted(c['other_branches'])) or 'no other branches'}, {c['fixed_pressure_nodes']} "
                          f"fixed-pressure node(s), references {', '.join(c['reference_columns'])})" for c in multi)
    heat_one = [c["net"] for c in heat_nets if c["loops_pipes"] == 1]
    # reference values (OpenModelica, shipped in the net file) and their structure
    area = {p["_index"]: math.pi * p["diameter_m"] ** 2 / 4 for p in P}
    v_om = {p["_index"]: float(p["v_om"]) for p in P}
    flows = [{"pipe": k, "m_kg_s": rho * area[k] * v, "flow_from": (P[k]["from_junction"] if v > 0 else P[k]["to_junction"]),
              "flow_to": (P[k]["to_junction"] if v > 0 else P[k]["from_junction"])} for k, v in v_om.items()]
    v_spread = max((max(p["v_om_sections"]) - min(p["v_om_sections"])) / abs(p["v_om"]) for p in P)
    bal = {n["id"]: -n.get("withdrawal_prescribed_kg_s", 0.0) for n in nodes}
    for fw in flows:
        bal[P[fw["pipe"]]["from_junction"]] -= fw["m_kg_s"]
        bal[P[fw["pipe"]]["to_junction"]] += fw["m_kg_s"]
    imbalance = max(abs(v) for k, v in bal.items() if k != ext["junction"])
    out_of_ext = [k for k, v in v_om.items() if (P[k]["to_junction"] == ext["junction"] and v > 0)
                  or (P[k]["from_junction"] == ext["junction"] and v < 0)]
    need(not out_of_ext, f"pandapipes delta_2sinks: supply inflow into the ext_grid junction via {out_of_ext}")
    need(all(len(p["T_om"]) == p["sections"] == len(p["v_om_sections"]) for p in P),
         "pandapipes delta_2sinks: OpenModelica section values do not match the pipes' sections")
    # no check of the OpenModelica values against a heat or friction law here: they are the answers of PPD-HEAT-C
    p_om = {j["_index"]: j["p_om"] for j in J}
    T_om = {p["_index"]: p["T_om"] for p in P}
    vtxt = "; ".join(f"pipe {k}: {v!r} m/s" for k, v in v_om.items())
    quote = {k: f"{PP_TEST}:{ln} '{txt}'" for k, (ln, txt) in asserts.items()}
    stop = (f"OpenModelica: not stated in the shipped data; pandapipes validation run (the test's call, {PP_TEST}:"
            f"{call}): pipeflow(stop_condition='tol', tol_p=1e-7, tol_m=1e-7, max_iter_hyd=11, max_iter_therm=2, "
            f"mode='sequential', friction_model='colebrook') ({PP_CMP}:{cmp_lines['pipeflow']})")
    census_txt = "; ".join(f"{c['net']} {c['loops_pipes']}" + (f" ({c['loops_all_branches']} with "
                                                                f"{', '.join(sorted(c['other_branches']))})"
                                                                if c["loops_all_branches"] != c["loops_pipes"] else "")
                           for c in census if c["loops_pipes"] or c["loops_all_branches"])
    case = {
        "format": FORMAT, "format_version": FORMAT_VERSION, "case_id": "pandapipes/heat_delta_2sinks",
        "title": "pandapipes OpenModelica heat-transfer net delta_2sinks (3 junctions, 3 pipes, 1 loop; pandapipes 0.16.0)",
        "carriers": ["heat"],
        "description": ("The OpenModelica heat-transfer validation net delta_2sinks of pandapipes 0.16.0 (BSD 3-Clause): "
                        "an open supply network (no return side) fed by one external grid at fixed pressure and "
                        "temperature, two sinks with prescribed mass withdrawals, one loop, constant fluid "
                        "properties, rough pipes and surface heat transfer to a uniform ambient, with the "
                        "OpenModelica reference results shipped in the file. No pandapipes reference net with "
                        "temperature results has two or more independent loops (census in the evidence), so no "
                        "pandapipes net qualifies for policy_v1's case pandapipes/heat_multiloop (it stays "
                        "to_be_imported); this net is registered by policy_v2 as the new case "
                        "pandapipes/heat_delta_2sinks with its one loop and is not eligible for the multi-loop "
                        "sign-off item SO-2."),
        "provenance": {
            "licence": {
                "spdx": "BSD-3-Clause", "public": True, "release_decision": "keep_notice",
                "removable_for_public_release": True,
                "terms": ("BSD 3-Clause licence of pandapipes (Copyright (c) 2020-2026 by " + PP_HOLDER + "; full text "
                          "with the copyright notice: cases/benchmarks/pandapipes/LICENSE.pandapipes.txt): "
                          "redistribution with the notice, the conditions and the disclaimer; the names of the holders "
                          "are not used to endorse this project. Changes by this project: JSON conversion, pipe heat "
                          "transfer as lambda = alpha pi D, the OpenModelica velocities carried as mass flows."),
                "attribution": (f"Data from pandapipes 0.16.0 ({PP_URL}, PyPI 'pandapipes'), {PP_TEST.split('/')[0]}/"
                                f"networks/network_files/openmodelica_test_networks/heat_transfer_cases/delta_2sinks.json, "
                                f"BSD 3-Clause, Copyright (c) 2020-2026 by {PP_HOLDER}."),
                "notice_file": "cases/benchmarks/pandapipes/NOTICE.txt",
                "components": [{"spdx": "BSD-3-Clause", "holder": PP_HOLDER + " (and the pandapipes contributors)",
                                "scope": "all data in this file (network, fluid, OpenModelica reference results)",
                                "attribution": f"pandapipes 0.16.0, {PP_URL}", "url": PP_URL}]},
            "sources": [
                manifest_source(man, f"{PP_ROOT}/{PP_NET}", "pandapipes_net", "package_data",
                                "pandapipes 0.16.0 wheel: " + PP_NET + " (BSD 3-Clause)", url=PP_URL,
                                note=f"copied read-only from {PP_PKG} (env ai4r-ies-pp, gpu-host); equals the wheel's "
                                     "RECORD hash"),
                manifest_source(man, f"{PP_ROOT}/{rels['record']}", "pandapipes_wheel_record", "package_data",
                                "pandapipes-0.16.0.dist-info/RECORD"),
                manifest_source(man, f"{PP_ROOT}/{rels['licence']}", "pandapipes_licence", "package_data",
                                "pandapipes-0.16.0.dist-info/licenses/LICENSE (BSD 3-Clause)"),
                manifest_source(man, f"{PP_ROOT}/{PP_TEST}", "pandapipes_om_test", "package_data",
                                "the OpenModelica heat-transfer validation tests (tolerances quoted in the policy)"),
                manifest_source(man, f"{PP_ROOT}/{PP_CMP}", "pandapipes_om_comparison", "package_data",
                                "the comparison helper (metrics of the validation tests)"),
                manifest_source(man, f"{PP_ROOT}/{PP_TOOLBOX}", "pandapipes_derivative_toolbox", "package_data",
                                "pandapipes' steady pipe heat law and its Colebrook-White equation"),
                manifest_source(man, f"{PP_ROOT}/{PP_CALC}", "pandapipes_derivative_calculation", "package_data",
                                "pandapipes' friction-model dispatch (Colebrook tolerance option)"),
                manifest_source(man, f"{PP_ROOT}/{PP_ANALYTIC}", "pandapipes_analytic_tests", "package_data",
                                "analytic temperature tests (nets built in code; largest mesh: 4 junctions, 4 pipes)"),
                manifest_record_source()],
            "converter": converter_block(command, []),
            "built_date": built_date,
            "scouting_record": {"path": SCOUT_RECORD, "note": "entry 5 (critic, gap G3: pandapipes validation tree)"},
            "evidence": [
                f"[R] census of the {len(census)} reference nets pandapipes 0.16.0 ships (OpenModelica and STANET "
                f"comparison nets, this converter): the {len(heat_nets)} nets with temperature results (all in "
                f"heat_transfer_cases/) have at most {best} independent loop; with one loop: {', '.join(heat_one)}. "
                f"Nets with two or more loops have no temperature results and no heat side: {multi_txt}. Per net "
                f"(loops on the pipes; with valves and pumps as branches): {census_txt}",
                f"[F] the analytic temperature tests build their nets in code; the largest, 'masche_1load', has 4 "
                f"junctions and 4 pipes, one loop ({PP_ANALYTIC}:{an_line})",
                f"[R] delta_2sinks: {len(nodes)} junctions, {len(pipes)} pipes, {n_loops} loop {seq}; both pipes at the "
                "external grid carry flow out of it in the OpenModelica result (no supply inflow)",
                f"[F] the validation test's tolerances for this net: {quote['temp']}, {quote['p']}, {quote['v']} (file "
                f"sha256 {sha256_bytes(raw['test'])}); metrics: v_diff_abs = |v_om - round(v_mean, 4)| "
                f"({PP_CMP}:{cmp_lines['v_abs']}, rounding at {cmp_lines['v_round']}), p_diff = |1 - round(p, 4) / "
                f"p_om| ({PP_CMP}:{cmp_lines['p_round']}), temp_diff_mean on per-pipe means of the section "
                f"temperatures ({PP_CMP}:{cmp_lines['T_mean']})",
                f"[F] pandapipes' steady pipe heat law is the exact exponential T_out = T_amb + (T_in - T_amb) "
                f"exp(-alpha pi D L / (cp m)) per section ({PP_TOOLBOX}:{tb_lines['alpha']}, {tb_lines['exp']}), so "
                f"the pipe-end temperature does not depend on the number of sections; its Colebrook-White equation "
                f"uses k / (3.71 D) ({PP_TOOLBOX}:{tb_lines['cw']}) with a default Newton tolerance 1e-4 "
                f"({PP_CALC}:{calc_lines['cb_tol']})",
                f"[R] OpenModelica reference structure (reference data only, no engine run, no law applied): the "
                f"section velocities vary by up to {v_spread:.1%} along a pipe at constant mass flow (the medium's "
                f"density is not the file's constant one); each pipe has {P[0]['sections']} section temperatures (finite "
                f"volumes); the velocities converted with the file's rho meet the prescribed withdrawals only to "
                f"{imbalance:.1e} kg/s"]},
        "model": {"heat": {
            "regulation": "quality_prescribed_node_withdrawals", "friction_law": "not_published",
            "friction_detail": ("The wall-friction model of the OpenModelica reference results is NOT stated in the "
                                "shipped data (data trap pp-om-friction-unstated), so friction-sensitive answers are "
                                "report-only (policy rule R10: PPD-HEAT-C). pandapipes' own comparison runs its "
                                f"'colebrook' law ({PP_CMP}:{cmp_lines['pipeflow']}), pandapipes' choice and not a "
                                "statement of OpenModelica's model: 1/sqrt(f) = -2 log10(2.51 / (Re sqrt(f)) + k / "
                                "(3.71 D)) for every Re (no laminar branch), Re = |m| D / (A eta) with the fluid's "
                                f"constant viscosity ({PP_TOOLBOX}:{tb_lines['cw']}); k = rough_mm; no local loss "
                                "(loss_coefficient 0). The code-vs-code gate PPD-HEAT-A-PANDAPIPES uses that law "
                                "through one per-pipe K frozen at pandapipes' converged solution (policy_v2 run "
                                "setting frozen_K_pandapipes; iescore's Colebrook uses 3.7), as barry_liu2016/paper "
                                "does with frozen_K_barry."),
            "local_loss_alpha_dimless": 0.0, "heat_loss_law": "exp_U_surface",
            "heat_loss_formula": (f"T_out - Ta = (T_in - Ta) exp(-alpha pi D L / (cp |m|)) with alpha the pipe's "
                                  f"alpha_w_per_m2k on the inner surface pi D (the file has no outer diameter; "
                                  f"pandapipes then uses the inner one), Ta = text_k; lambda_W_mK = alpha pi D here; "
                                  f"pandapipes' steady law ({PP_TOOLBOX}:{tb_lines['exp']}); the file's 5 sections per "
                                  "pipe do not change the pipe-end value; OpenModelica uses 5 upwind volumes"),
            "load_return": "computed_from_prescribed_flow",
            "load_return_note": ("NOT applicable: an open supply network without a return side (the sinks remove the "
                                 "water); no return temperature is defined or gated; the schema value names the "
                                 "prescribed withdrawals"),
            "slack_node": ext["junction"], "slack_convention": "no_supply_inflow",
            "slack_convention_note": (f"the external grid ('pt') fixes p = {ext['p_bar']:g} bar (pandapipes gauge "
                                      f"pressure) and T = {ext['t_k']:g} K at junction {ext['junction']}; both of its "
                                      "pipes carry flow out of it"),
            "slack_power_definition": "nodal",
            "slack_power_note": "no slack power is published or gated for this net",
            "sign_convention": ("withdrawal_prescribed_kg_s > 0 = mass leaving the network at a sink; m_kg_s signed in "
                                "the pipe's from_junction->to_junction orientation"),
            "Ta_C": T_amb, "cp_J_kgK": cp, "rho_kg_m3": rho, "nu_m2_s": mu / rho, "g_m_s2": None, "Ts_supply_C": Ts0,
            "initial_guess_note": "junction tfluid_k 293.15 K and pn_bar of the file are pandapipes' initial values",
            "solver_stop_published": stop}},
        "constants": [
            {"name": "rho_kg_m3", "value": rho, "status": "stated", "evidence_class": "F",
             "evidence": f"fluid {fl['name']}: constant density"},
            {"name": "nu_m2_s", "value": mu / rho, "status": "derived", "evidence_class": "F",
             "evidence": f"eta / rho with the fluid's constant dynamic viscosity eta = {mu!r} Pa s"},
            {"name": "cp_J_kgK", "value": cp, "status": "stated", "evidence_class": "F",
             "evidence": f"fluid {fl['name']}: constant heat capacity"},
            {"name": "Ta_C", "value": T_amb, "status": "stated", "evidence_class": "F",
             "evidence": f"pipe text_k {P[0]['text_k']!r} K on every pipe"},
            {"name": "Ts_supply_C", "value": Ts0, "status": "stated", "evidence_class": "F",
             "evidence": f"ext_grid t_k {ext['t_k']!r} K"},
            {"name": "p_ext_grid_MPa", "value": ext["p_bar"] / 10.0, "status": "stated", "evidence_class": "F",
             "evidence": f"ext_grid p_bar {ext['p_bar']!r} (pandapipes junction pressures are gauge, bar)"}],
        "network": {"heat": {
            "id_note": "pandapipes junction and pipe indices of delta_2sinks.json (0-based, as shipped)",
            "nodes": nodes, "pipes": pipes, "loops": [loop]}},
        "states": [{
            "state_id": "om_reference",
            "description": "the single operating point of the net file (sinks as given, external grid at p and T)",
            "boundary": {"slack_node": ext["junction"], "heat_fixed_Ts": [{"node": ext["junction"], "Ts_C": Ts0}],
                         "configuration": f"external grid p = {ext['p_bar']:g} bar gauge, T = {ext['t_k']:g} K; sinks "
                                          + ", ".join(f"{s['mdot_kg_per_s']:g} kg/s at junction {s['junction']}" for s in S)},
            "expected": [{
                "gate_ids": ["PPD-HEAT-C"], "tier": "C", "answer_kind": "external_closed_code_output", "report_only": True,
                "anchor": "delta_2sinks.json pipe column v_om (OpenModelica pipe-mean velocity, m/s)",
                "solver_stop": "OpenModelica: not stated in the shipped data",
                "note": (f"OpenModelica pipe-mean velocities {vtxt}, carried in the format's mass-flow field as "
                         f"m_kg_s = rho pi D^2 / 4 v_om with this file's rho; policy_v2 quantity heat_v_mean_m_s "
                         "recovers v = m / (rho pi D^2 / 4). OpenModelica's own medium (temperature-dependent "
                         "density) is not in the file, so these are not OpenModelica's mass flows"),
                "pipe_flows": flows}]}],
        "data_traps": [
            {"trap_id": "pp-no-multiloop-net", "evidence_class": "R",
             "description": (f"No pandapipes reference net WITH TEMPERATURE RESULTS has two or more independent loops "
                             f"(max {best}); the multi-loop nets are water or gas nets without a heat side "
                             f"({', '.join(c['net'].split('/')[-1] for c in multi)})."),
             "evidence": "census in provenance.evidence (this converter)",
             "handling": ("policy_v1's case pandapipes/heat_multiloop (independent_loops_min 2) stays to_be_imported; "
                          "this net is the new case pandapipes/heat_delta_2sinks with independent_loops 1, not "
                          "SO-2-eligible (policy_v2)")},
            {"trap_id": "pp-om-friction-unstated", "evidence_class": "F",
             "description": "OpenModelica's wall-friction model is not stated in the shipped data; pandapipes compares "
                            "its own Colebrook result with it at 0.05 m/s.",
             "evidence": f"{PP_CMP}:{cmp_lines['pipeflow']} (friction_model='colebrook')",
             "handling": ("friction_law not_published; every pipe is in the loop, so every flow and velocity is "
                          "friction-sensitive: PPD-HEAT-C is report-only (policy rule R10)")},
            {"trap_id": "pp-om-medium-and-volumes", "evidence_class": "R",
             "description": "The OpenModelica results come from a medium whose density is not the file's constant "
                            "one and from finite volumes (5 section values per pipe); the file's fluid is constant and "
                            "pandapipes' steady pipe law is exponential.",
             "evidence": f"velocity spread {v_spread:.1%} along a pipe at constant mass flow; mass imbalance {imbalance:.1e} kg/s",
             "handling": "OpenModelica's temperatures and pressures are not gated (and the format has no field for "
                         "them: they are kept in the notes); the code-vs-code gate compares the exact laws"},
            {"trap_id": "pp-test-integer-means", "evidence_class": "F",
             "description": "The validation test's temperature metric stores the per-pipe mean temperatures in integer "
                            "arrays (np.arange), so it compares truncated kelvin values.",
             "evidence": f"{PP_CMP}:{cmp_lines['T_int']}-{cmp_lines['T_mean'] + 4}",
             "handling": "recorded; temperatures are not gated against OpenModelica"},
            {"trap_id": "pp-test-rounding-and-strict-bound", "evidence_class": "F",
             "description": "The test rounds pandapipes' velocities and pressures to 4 decimals and uses strict '<'.",
             "evidence": f"{PP_CMP}:{cmp_lines['v_round']}, {cmp_lines['p_round']}; {PP_TEST}:{asserts['v'][0]}",
             "handling": "the policy metric (|engine - reference| <= bound, unrounded) is stated next to the quote"},
            {"trap_id": "pp-no-return-network", "evidence_class": "F",
             "description": "The net has no return side: sinks remove the water at the junction temperature.",
             "evidence": "delta_2sinks.json tables junction, pipe, ext_grid, sink only",
             "handling": "load_return not applicable; no Tr quantity in the gates (policy_v2 PPD-HEAT-*)"},
            {"trap_id": "pp-colebrook-constant", "evidence_class": "F",
             "description": "pandapipes' Colebrook-White uses k / (3.71 D), iescore's k / (3.7 D).",
             "evidence": f"{PP_TOOLBOX}:{tb_lines['cw']}; iescore/iescore/friction.py",
             "handling": "PPD-HEAT-A-PANDAPIPES runs with K frozen from pandapipes' converged solution (policy_v2 run "
                         "setting frozen_K_pandapipes, shared input recorded under rule R8)"}],
        "variants_not_included": [
            {"variant_id": "pandapipes_heat_transfer_delta",
             "description": "heat_transfer_cases/delta.json (1 loop, one sink)",
             "why_not_included": "one case per file; delta_2sinks has two prescribed withdrawals and the stricter "
                                 "pressure tolerance (0.02)"},
            {"variant_id": "pandapipes_heat_transfer_section_variation",
             "description": "heat_transfer_cases/section_variation.json (1 loop, a near-stagnant pipe at 8.4e-4 m/s)",
             "why_not_included": "its own test exempts one pipe-mean temperature (tolerance 0.03 for a 0.025 outlier)"}],
        "notes": [
            "OpenModelica junction pressures p_om (bar, gauge): " + "; ".join(f"junction {k}: {v!r}" for k, v in p_om.items())
            + " (not gated: no heat-pressure answer field in format version 1)",
            "OpenModelica pipe section temperatures T_om (K, 5 volumes each, from_junction to to_junction): "
            + "; ".join(f"pipe {k}: {[round(x, 9) for x in v]}" for k, v in T_om.items()) + " (not gated)",
            f"Heat-transfer nets of pandapipes with one loop: {', '.join(c.split('/')[-1] for c in heat_one)}; the "
            "water net one_valve_stanet.json (3 loops on its pipes, two fixed-pressure nodes, a valve, no temperature "
            "results) is used by no pandapipes test, so it has no declared tolerance either; versatility.json has "
            "loops only through its valves and pump. policy_v2 therefore leaves pandapipes/heat_multiloop "
            "to_be_imported (adding a heat side to a meshed water net, policy_v1's other route, would give a net "
            "without reference temperatures or a declared tolerance)."]}
    write_json(out_dir / "pandapipes_heat_delta_2sinks.json", case)
    with open(out_dir / "LICENSE.pandapipes.txt", "w", encoding="utf-8", newline="\n") as fh:
        fh.write(lic_text if lic_text.endswith("\n") else lic_text + "\n")
    return case


def load_repo_tool(rel: str):
    """Execute the verified bytes of a pinned repository tool (REPO_PINNED_TOOLS) as a module."""
    need(rel in REPO_PINNED_TOOLS, f"{rel} has no pin in REPO_PINNED_TOOLS ({CONVERTER_REL})")
    p = REPO / rel
    need(p.is_file(), f"{rel} not found")
    src = p.read_bytes()
    h = sha256_bytes(src.replace(b"\r\n", b"\n"))
    need(h == REPO_PINNED_TOOLS[rel], f"{rel}: sha256 {h} != pinned {REPO_PINNED_TOOLS[rel]}; review, then rebuild "
                                      "the pin and every case file")
    mod = types.ModuleType("s6_synthetic_generator")
    mod.__file__ = str(p)
    exec(compile(src, str(p), "exec"), mod.__dict__)
    return mod


SYN_CASES = {4: ("synthetic/grid_multisource", "synthetic_grid_multisource_4x4.json", ["SYN-A-TESPY", "SYN-A-M3"]),
             5: ("synthetic/grid_multisource_5x5", "synthetic_grid_multisource_5x5.json", ["SYN5-A-TESPY", "SYN5-A-M3"])}


def build_synthetic(out_dir: Path, built_date: str, command: str) -> list:
    rel = "cases/s6/tools/gen_s6_synthetic_grids.py"
    gen = load_repo_tool(rel)
    need(tuple(sorted(SYN_CASES)) == tuple(n for n, _ in gen.GRIDS), "synthetic: grid sizes differ from the generator")
    written = []
    for n, seed in gen.GRIDS:
        cid, fname, gates = SYN_CASES[n]
        g = gen.grid(n, seed)
        c = g["constants"]
        pipes = [dict(p) for p in g["pipes"]]
        nodes = [dict(nd) for nd in g["nodes"]]
        loops = [loop_from_nodes(seq, pipes) for seq in g["loop_node_sequences"]]
        n_loops = cyclomatic_count([nd["id"] for nd in nodes], [(p["from"], p["to"]) for p in pipes])
        need(n_loops == len(loops) == (n - 1) ** 2 == g["independent_loops"] and n_loops >= 9,
             f"synthetic {n}x{n}: {n_loops} loops")
        for p in pipes:                     # the derived values are the generator's formulas applied to the inputs
            f = gen.shifrinson(p["rough_mm"], p["D_mm"])
            need(p["darcy_f_at_reference_dimless"] == f and p["K_frozen_Pa_s2_kg2"] == gen.pipe_K(
                p["L_m"], p["D_mm"], f, c["rho_kg_m3"], c["local_loss_alpha_dimless"]), f"synthetic: pipe {p['id']} K")
        roles = {r: [nd["id"] for nd in nodes if nd["role"] == r] for r in ("slack_source", "source", "load")}
        need(roles["slack_source"] == [1] and sorted(roles["source"]) == sorted(s["node"] for s in g["sources"])
             and len(roles["load"]) == n * n - 3, "synthetic: roles")
        total = sum(nd["load_MW"] for nd in nodes if "load_MW" in nd)
        inj = sum(s["injection_MW"] for s in g["sources"])
        case = {
            "format": FORMAT, "format_version": FORMAT_VERSION, "case_id": cid,
            "title": f"Synthetic {n} x {n} meshed heat grid with two fixed-power sources and a slack ({n_loops} "
                     "independent loops)",
            "carriers": ["heat"],
            "description": (f"A deterministic synthetic district-heating grid ({n * n} nodes, {len(pipes)} pipes, "
                            f"{n_loops} independent loops) written by {rel} (generator version "
                            f"{g['generator_version']}, seed {seed}): slack at node 1, fixed-power sources at nodes "
                            f"{g['sources'][0]['node']} (A) and {g['sources'][1]['node']} (B), loads at every other "
                            "node, the rough-pipe Shifrinson law. Every parameter is in this file; there are no "
                            "reference answers (code-vs-code gates only)."),
            "provenance": {
                "licence": {
                    "spdx": "Apache-2.0", "public": True, "release_decision": "keep_notice",
                    "removable_for_public_release": True,
                    "terms": "the AI4R-IES134 project's own synthetic data, Apache License 2.0 (LICENSE and NOTICE at "
                             "the repository root); no third-party material",
                    "attribution": f"AI4R-IES134 contributors; generated by {rel} (seed {seed})",
                    "notice_file": "cases/benchmarks/synthetic/NOTICE.txt",
                    "components": [{"spdx": "Apache-2.0", "holder": "the AI4R-IES134 contributors",
                                    "scope": "all data in this file (generated)",
                                    "attribution": f"{rel}, generator version {g['generator_version']}, seed {seed}"}]},
                "sources": [{"source_id": "synthetic_generator", "kind": "program", "path": rel,
                             "title": f"deterministic grid generator (stdlib, 64-bit LCG; n = {n}, seed = {seed})",
                             "sha256": REPO_PINNED_TOOLS[rel],
                             "note": "LF-normalised sha256, pinned in REPO_PINNED_TOOLS of the converter"}],
                "converter": converter_block(command, []),
                "built_date": built_date,
                "scouting_record": {"path": SCOUT_RECORD, "note": "entry 1 (iescore-generic: grids of this kind in "
                                                                  "probe_unified_registry.py; not these grids)"},
                "evidence": [
                    f"[R] {len(pipes)} pipes - {len(nodes)} nodes + 1 component = {n_loops} independent loops; the "
                    f"{len(loops)} unit squares are listed as a cycle basis (this converter)",
                    "[R] K_frozen_Pa_s2_kg2 and darcy_f_at_reference_dimless equal the generator's formulas "
                    "applied to the stored inputs (this converter)",
                    f"[S] at least one of pipes {g['pipes_into_source_A']} (both oriented into source A, whose net "
                    "supply outflow is positive) carries a reversed flow in every steady state",
                    f"[R] total load {total:.4f} MW; fixed injections {inj:.4f} MW "
                    f"({g['sources'][0]['injection_MW']:g} + {g['sources'][1]['injection_MW']:g}); the slack supplies "
                    "the rest and the losses"]},
            "model": {"heat": {
                "regulation": "hydraulic_solve", "friction_law": "shifrinson_rough",
                "friction_detail": ("lambda = 0.11 (k/D)^0.25 (rough-pipe Shifrinson law, flow independent), "
                                    "K = (1 + alpha) 8 lambda L / (pi^2 rho D^5) Pa/(kg/s)^2; both written per pipe "
                                    "(darcy_f_at_reference_dimless, K_frozen_Pa_s2_kg2): a code may use K directly"),
                "local_loss_alpha_dimless": c["local_loss_alpha_dimless"], "heat_loss_law": "exp_lambda_per_length",
                "heat_loss_formula": "theta_out = theta_in exp(-lambda L / (cp |m|)), theta = T - Ta; iescore "
                                     "equivalent U = lambda / (pi D)",
                "load_return": "mix",
                "load_return_note": "every load is a grid node (none is a leaf): the load outlet water at To mixes "
                                    "with the return inflows of the node",
                "slack_node": g["slack_node"], "slack_convention": "pin",
                "slack_convention_note": "the slack holds Ts_supply at node 1 whatever flows in; a source that "
                                         "receives supply water mixes its injection at Ts_supply with the inflow",
                "slack_power_definition": "nodal",
                "sign_convention": "injection_MW > 0 = heat supplied by a fixed-power source; load_MW > 0 = heat "
                                   "withdrawn; m_kg_s signed in the pipe's from->to orientation (right and down)",
                "Ta_C": c["Ta_C"], "cp_J_kgK": c["cp_J_kgK"], "rho_kg_m3": c["rho_kg_m3"], "nu_m2_s": None,
                "g_m_s2": None, "Ts_supply_C": c["Ts_supply_C"], "To_load_C": c["To_load_C"],
                "solver_stop_published": "none: synthetic case without reference answers"}},
            "constants": [
                {"name": k, "value": v, "status": "stated", "evidence_class": "F",
                 "evidence": f"{rel} CONSTANTS"} for k, v in sorted(c.items())],
            "network": {"heat": {
                "id_note": f"node (r, c) = r * {n} + c + 1 (row-major from the top-left corner); pipes numbered in "
                           "row-major order, right pipe before down pipe",
                "nodes": nodes, "pipes": pipes, "loops": loops}},
            "states": [{
                "state_id": "base", "description": "the grid's single operating point",
                "boundary": {"slack_node": g["slack_node"], "heat_fixed_Ts": [{"node": g["slack_node"],
                                                                               "Ts_C": c["Ts_supply_C"]}],
                             "heat_fixed_injection": [dict(s) for s in g["sources"]],
                             "configuration": "loads in MW with To at the load outlets; sources supply at Ts_supply"},
                "expected": [],
                "expected_note": f"no reference answers: code-vs-code gates only ({', '.join(gates)}, policy_v2)"}],
            "data_traps": [],
            "notes": [f"generator {rel}: the LCG and every rounding rule are in its docstring; "
                      f"`python3 -I {rel} {n} {seed}` prints the raw grid"]}
        write_json(out_dir / fname, case)
        written.append(case)
    return written


# ----------------------------------------------------------------------------------------------- main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="build_s6_benchmarks.py", description=__doc__.splitlines()[0])
    ap.add_argument("what", choices=["all", "barry", "wgu101", "honglin", "barry_solutil", "pandapipes", "synthetic"])
    ap.add_argument("--xval", required=True, help="design_claude_2026-10-25/experiments/s6_xval")
    ap.add_argument("--out-root", default=str(REPO / "cases"), help="the repository's cases/ directory")
    ap.add_argument("--matpower-case118", default=None, help="MATPOWER data/case118.m (comparison only)")
    ap.add_argument("--built-date", default=datetime.date.today().isoformat())
    a = ap.parse_args(argv)
    xval, root = Path(a.xval).resolve(), Path(a.out_root).resolve()
    command = ("python3 -I cases/s6/tools/build_s6_benchmarks.py " + a.what + " --xval <s6_xval>"
               + (" --matpower-case118 <MATPOWER data/case118.m>" if a.matpower_case118 else "")
               + f" --built-date {a.built_date}")
    try:
        if a.what in ("all", "barry"):
            build_barry(xval, root / "benchmarks" / "barry_liu2016", a.built_date, command)
        if a.what in ("all", "wgu101"):
            build_wgu(xval, root / "benchmarks" / "wgu101", a.built_date, command,
                      Path(a.matpower_case118) if a.matpower_case118 else None)
        if a.what in ("all", "honglin"):
            build_honglin(xval, root / "reference" / "honglin_d1", a.built_date, command)
        if a.what in ("all", "barry_solutil"):
            build_barry_solutil(xval, root / "benchmarks" / "barry_solutil", a.built_date, command)
        if a.what in ("all", "pandapipes"):
            build_pandapipes(xval, root / "benchmarks" / "pandapipes", a.built_date, command)
        if a.what in ("all", "synthetic"):
            build_synthetic(root / "benchmarks" / "synthetic", a.built_date, command)
    except BuildError as e:
        print(f"build_s6_benchmarks: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
