"""S6 benchmark data: cases/benchmarks/** (public, third-party licences) and cases/reference/honglin_d1/** (PRIVATE).

Every *.json there is an "ai4r-s6-benchmark-case" (cases/s6/benchmark_case.schema.json) and must validate with both
schema engines of cases/validate_cases.py; the schema must reject unknown keys and inconsistent licences. Provenance:
every file names its sources with sha256 (Git-LFS objects with their oid), and the converter hash it records equals
cases/s6/tools/build_s6_benchmarks.py (rebuild the files when the converter changes). Licensing: every file of these
directories is covered by a RELEASE_LICENSING.yaml item whose decision and removability match the file's licence
block, and no unlicensed (non-public) file lies outside a removable item with decision remove. Data integrity: the
stored answers satisfy the equations they were published with (load return and source equations, node continuity,
the inferred sound speed, the D1 slack power against the file's own exported totals), so a conversion error cannot
pass silently. The converter pins every input it reads (PINNED_INPUTS), and each file records those pinned hashes.
No number of the private D1 data is written here: the D1 checks compare the private file with its own values.

A public release deletes these directories (RELEASE_LICENSING.yaml): the tests then skip, and the D1 tests always
skip when cases/reference/honglin_d1/ is absent.
"""
import copy
import hashlib
import importlib.util
import json
import math
import re
from pathlib import Path

import pytest

import validate_cases as vc

REPO = Path(__file__).resolve().parents[2]
SCHEMA = json.loads((REPO / "cases" / "s6" / "benchmark_case.schema.json").read_text(encoding="utf-8"))
CONVERTER = REPO / "cases" / "s6" / "tools" / "build_s6_benchmarks.py"
BENCH = REPO / "cases" / "benchmarks"
D1_DIR = REPO / "cases" / "reference" / "honglin_d1"
SKIP_BENCH = "cases/benchmarks/ not present (removed for a public release, RELEASE_LICENSING.yaml)"
SKIP_D1 = "cases/reference/honglin_d1/ not present (private Honglin data, removed for a public release)"
try:
    import jsonschema  # noqa: F401
    ENGINES = ["builtin", "jsonschema"]
except ImportError:
    ENGINES = ["builtin"]


def _json_files(d: Path) -> list:
    """The S6 benchmark-case files; other curated JSON under cases/benchmarks/ (another format, e.g. the paperflow
    reference in cases/benchmarks/zhu2021_pcmp/) is tested by its own package."""
    if not d.is_dir():
        return []
    return sorted(f for f in d.rglob("*.json")
                  if json.loads(f.read_text(encoding="utf-8")).get("format") == "ai4r-s6-benchmark-case")


PUBLIC_FILES, D1_FILES = _json_files(BENCH), _json_files(D1_DIR)
ALL_FILES = PUBLIC_FILES + D1_FILES


def _params(files: list, reason: str) -> list:
    if not files:
        return [pytest.param(None, marks=pytest.mark.skip(reason=reason), id="absent")]
    return [pytest.param(f, id=f.relative_to(REPO).as_posix()) for f in files]


def _load(f: Path) -> dict:
    return json.loads(f.read_text(encoding="utf-8"))


def _doc(case_id: str):
    for f in ALL_FILES:
        d = _load(f)
        if d["case_id"] == case_id:
            return d
    return None


def _need(case_id: str) -> dict:
    d = _doc(case_id)
    if d is None:
        pytest.skip(f"{case_id} not present ({SKIP_D1 if case_id.startswith('honglin') else SKIP_BENCH})")
    return d


# ----------------------------------------------------------------------------- schema
@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("path", _params(PUBLIC_FILES, SKIP_BENCH) + _params(D1_FILES, SKIP_D1))
def test_case_file_validates(path, engine):
    assert vc.validate(_load(path), SCHEMA, engine) == []


@pytest.mark.parametrize("engine", ENGINES)
def test_schema_rejects_bad_case_files(engine):
    if not ALL_FILES:
        pytest.skip(SKIP_BENCH)
    good = _load(min(ALL_FILES, key=lambda f: f.stat().st_size))
    assert vc.validate(good, SCHEMA, engine) == []

    def bad(mutate):
        d = copy.deepcopy(good)
        mutate(d)
        return vc.validate(d, SCHEMA, engine)

    assert bad(lambda d: d.update(extra_key=1))                                          # closed top level
    assert bad(lambda d: d["provenance"]["licence"].pop("spdx"))                         # licence required
    assert bad(lambda d: d["provenance"]["sources"][0].update(sha256="abc"))             # sha256 format
    assert bad(lambda d: d["provenance"].update(sources=[]))                             # at least one source
    assert bad(lambda d: d["provenance"]["licence"].update(public=not d["provenance"]["licence"]["public"]))
    assert bad(lambda d: d["states"][0].update(expected=[{"gate_ids": ["X1"], "tier": "D", "answer_kind":
                                                          "published_table", "report_only": False, "anchor": "a",
                                                          "pipe_flows": [{"pipe": 1, "m_kg_s": 1.0}]}]))
    net = next(iter(good["network"]))
    first = good["network"][net]
    if isinstance(first, dict) and "pipes" in first:
        assert bad(lambda d: d["network"][net]["pipes"][0].update(L=1.0))                # unit-less key refused
    assert bad(lambda d: d["constants"].append({"name": "Ta", "value": 0.0, "status": "stated",
                                                 "evidence_class": "F", "evidence": "x"}))  # constant without unit
    assert bad(lambda d: d.update(format_version=True))                                  # bool is not 1
    assert bad(lambda d: d["provenance"]["licence"].update(public=0))                    # 0 is not false


@pytest.mark.parametrize("engine", ENGINES)
def test_schema_types_loop_signs(engine):
    """Both engines refuse true for +1 in a loop's signs (the built-in engine compares enums with ==)."""
    looped = [f for f in ALL_FILES if _load(f)["network"].get("heat", {}).get("loops")]
    if not looped:
        pytest.skip(SKIP_BENCH)
    d = _load(looped[0])
    assert vc.validate(d, SCHEMA, engine) == []
    d["network"]["heat"]["loops"][0]["signs"][0] = True
    assert vc.validate(d, SCHEMA, engine)


# ----------------------------------------------------------------------------- provenance
def _sha_lf(p: Path) -> str:
    return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


@pytest.mark.parametrize("path", _params(PUBLIC_FILES, SKIP_BENCH) + _params(D1_FILES, SKIP_D1))
def test_provenance_hashes_present(path):
    prov = _load(path)["provenance"]
    hashed = [s for s in prov["sources"] if "sha256" in s]
    assert hashed, "no source carries a sha256"
    for s in prov["sources"]:
        if s["kind"] in ("git_lfs_object", "git_file", "publication", "program", "program_output", "scout_artifact",
                         "package_data"):
            assert len(s.get("sha256", "")) == 64, s["source_id"]
        if s["kind"] == "git_lfs_object":
            assert s["sha256"] == s["lfs_oid_sha256"] and s["bytes"] > 0 and len(s["commit"]) == 40
    conv = prov["converter"]
    assert all(len(r["sha256"]) == 64 for r in conv["readers"])
    if CONVERTER.exists():
        assert conv["sha256"] == _sha_lf(CONVERTER), (
            f"{path.name} was built by another version of {conv['path']}: rebuild with `{conv['command']}`")
    assert all(e[:4] in ("[F] ", "[R] ", "[S] ", "[W] ") for e in prov["evidence"])


@pytest.mark.parametrize("path", _params(PUBLIC_FILES, SKIP_BENCH) + _params(D1_FILES, SKIP_D1))
def test_licence_notice_and_attribution(path):
    lic = _load(path)["provenance"]["licence"]
    assert (REPO / lic["notice_file"]).is_file(), lic["notice_file"]
    assert lic["notice_file"].rsplit("/", 1)[0] == path.parent.relative_to(REPO).as_posix()
    spdx = set(lic["spdx"].split(" AND "))
    assert {c["spdx"] for c in lic["components"]} == spdx
    if "MIT" in spdx:
        # the MIT text with each MIT holder's copyright line lies next to the file (LICENSE.<source>.txt)
        texts = [f.read_text(encoding="utf-8") for f in sorted(path.parent.glob("LICENSE.*.txt"))]
        for c in (c for c in lic["components"] if c["spdx"] == "MIT"):
            line = re.search(r"Copyright \(c\) [0-9]{4} [A-Za-z0-9][\w.-]*(?: [A-Z][\w.-]*)*",
                             " ".join((c["holder"], c["attribution"], lic["attribution"])))
            assert line and any("MIT License" in t and line.group(0) in t for t in texts), c["holder"]
        if _load(path)["case_id"].startswith("wgu101/"):
            text = (path.parent / "LICENSE.wgu101.txt").read_text(encoding="utf-8")
            assert "MIT License" in text and "Copyright (c) 2024 wgu-101" in text
            assert "f56d782" in lic["attribution"] and "doi:10.1049/ein2.12002" in lic["attribution"]
    if "CC-BY-3.0" in spdx:
        assert "GasLib" in lic["attribution"] and "doi:10.3390/data2040040" in lic["attribution"]
    if "CC-BY-4.0" in spdx:
        assert "doi:10.1016/j.apenergy.2015.01.102" in lic["attribution"]
        cc = [c for c in lic["components"] if c["spdx"] == "CC-BY-4.0"]
        assert cc and all("doi:10.1016/j.apenergy.2015.01.102" in c["attribution"] for c in cc)
        notice = (REPO / lic["notice_file"]).read_text(encoding="utf-8")
        assert "https://creativecommons.org/licenses/by/4.0/" in notice and "Liu" in notice   # licence URI
    if _load(path)["case_id"] == "wgu101/HS1":
        # HS1 adapts Liu et al. 2016's Barry Island network (CC BY 4.0): attribution, licence URI and the changes
        assert lic["spdx"] == "MIT AND CC-BY-4.0"
        cc = next(c for c in lic["components"] if c["spdx"] == "CC-BY-4.0")
        assert cc["url"] == "https://creativecommons.org/licenses/by/4.0/" and "changes" in cc["scope"]
        assert "x2.2" in lic["terms"] and "Ta = 0" in lic["terms"]
    if not lic["public"]:
        assert lic["spdx"].startswith("LicenseRef-") and lic["release_decision"] == "remove"
        assert "NOT for public release" in lic["terms"]


def _manifest_items(rel: str) -> list:
    return [it for it in vc.load_release_manifest().get("items", [])
            if rel == it["path"].rstrip("/") or (it["path"].endswith("/") and rel.startswith(it["path"]))]


def test_no_unlicensed_file_outside_a_removable_path():
    """Every file under cases/benchmarks/ and cases/reference/honglin_d1/ is third-party or private material, so
    RELEASE_LICENSING.yaml (the single list of non-Apache material) must cover it; its decision and removability
    must match the file's licence block; a non-public file must sit in a removable item with decision remove."""
    dirs = [d for d in (BENCH, D1_DIR) if d.is_dir()]
    if not dirs:
        pytest.skip(SKIP_BENCH)
    problems = []
    for d in dirs:
        for f in sorted(p for p in d.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
            rel = f.relative_to(REPO).as_posix()
            licences = ([_load(f)["provenance"]["licence"]] if f.suffix == ".json" else
                        [_load(j)["provenance"]["licence"] for j in sorted(f.parent.glob("*.json"))])
            items = _manifest_items(rel)
            if not items:
                problems.append(f"{rel}: not covered by any RELEASE_LICENSING.yaml item")
                continue
            for lic in licences:
                for it in items:
                    if it["decision"] != lic["release_decision"] or \
                            it["removable_for_public_release"] is not lic["removable_for_public_release"]:
                        problems.append(f"{rel}: manifest item {it['id']} ({it['decision']}, removable "
                                        f"{it['removable_for_public_release']}) != file licence "
                                        f"({lic['release_decision']}, removable {lic['removable_for_public_release']})")
                    if not lic["public"] and not (it["decision"] == "remove" and it["removable_for_public_release"]):
                        problems.append(f"{rel}: unlicensed file outside a removable 'remove' item ({it['id']})")
                    if it.get("notice") and it["notice"] != lic["notice_file"]:
                        problems.append(f"{rel}: manifest notice {it['notice']} != {lic['notice_file']}")
    assert problems == [], "\n".join(problems)


def test_private_reference_lives_only_under_its_removable_path():
    for f in PUBLIC_FILES:
        assert _load(f)["provenance"]["licence"]["public"] is True, f"{f}: non-public data under cases/benchmarks/"
    for f in D1_FILES:
        assert _load(f)["provenance"]["licence"]["public"] is False


def _converter_module():
    spec = importlib.util.spec_from_file_location("ai4r_s6_builder", CONVERTER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("path", _params(PUBLIC_FILES, SKIP_BENCH) + _params(D1_FILES, SKIP_D1))
def test_recorded_inputs_are_the_converters_pins(path):
    """Every reader and exporter a file records, and every scouting input it lists, carries the sha256 the
    converter pins (PINNED_INPUTS), so a file cannot have been built from an unchecked input."""
    if not CONVERTER.exists():
        pytest.skip("converter not present")
    pins = _converter_module().PINNED_INPUTS
    assert pins and all(re.fullmatch(r"[0-9a-f]{64}", v) for v in pins.values())
    prov = _load(path)["provenance"]
    for r in prov["converter"]["readers"]:
        if r["path"] in pins:
            assert r["sha256"] == pins[r["path"]], r["path"]
        else:
            assert r["path"].startswith("benchmarks_barry/"), f"{r['path']}: reader without a pin"
    for s in prov["sources"]:
        if s.get("path") in pins:
            assert s["sha256"] == pins[s["path"]], s["path"]


# ----------------------------------------------------------------------------- D1 (private; skips when absent)
@pytest.mark.skipif(not D1_FILES, reason=SKIP_D1)
def test_d1_reference_is_a_consistent_root():
    d = _need("honglin_d1/heat")
    mh, net = d["model"]["heat"], d["network"]["heat"]
    cp, To = mh["cp_J_kgK"], mh["To_load_C"]
    exp = d["states"][0]["expected"][0]
    assert exp["gate_ids"] == ["D1-A-M2", "D1-A-M3", "D1-A-FROZENK"] and exp["tier"] == "A"
    m = {f["pipe"]: f["m_kg_s"] for f in exp["pipe_flows"]}
    Ts = {t["node"]: t["Ts_C"] for t in exp["node_temperatures"]}
    Tr = {t["node"]: t["Tr_C"] for t in exp["node_temperatures"]}
    assert len(m) == len(net["pipes"]) == 58 and len(Ts) == len(net["nodes"]) == 58
    bal = {n["id"]: 0.0 for n in net["nodes"]}
    for p in net["pipes"]:
        bal[p["from"]] -= m[p["id"]]
        bal[p["to"]] += m[p["id"]]
    for n in net["nodes"]:
        if n["role"] == "slack_source":
            continue
        q = n.get("load_MW", 0.0) * 1e6 / (cp * (Ts[n["id"]] - To))
        assert abs(bal[n["id"]] - q) <= 1e-9, n
        if n["role"] == "load":
            assert Tr[n["id"]] == To
    slack = exp["heat_sources"][0]
    assert abs(slack["injection_MW"] - cp * m[1] * (Ts[1] - Tr[1]) / 1e6) <= 1e-9
    totals = next(a for a in d["states"][0]["expected"] if a["gate_ids"] == ["D1-R-TOTALS"])["heat_totals"]
    assert abs(slack["injection_MW"] - totals["total_source_MW"]) <= 1e-9      # the exported source power
    assert abs(totals["total_source_MW"] - totals["total_load_MW"] - totals["total_heat_loss_MW"]) <= 1e-9
    loop = net["loops"][0]
    K = {p["id"]: p["K_frozen_Pa_s2_kg2"] for p in net["pipes"]}
    head = sum(s * K[k] * m[k] * abs(m[k]) for k, s in zip(loop["pipes"], loop["signs"]))
    assert abs(head) <= 1e-6, head
    assert d["provenance"]["licence"]["public"] is False


# ----------------------------------------------------------------------------- wgu-101 (public)
STATE_COUNTS = {"wgu101/HS1": (5, 16), "wgu101/HS2": (11, 13), "wgu101/HS3": (4, 8),
                "wgu101/GS1": (3, 12), "wgu101/GS2": (3, 12), "wgu101/GS3": (3, 12)}


@pytest.mark.parametrize("case_id", sorted(STATE_COUNTS))
def test_wgu_distinct_states(case_id):
    d = _need(case_id)
    n_states, n_blocks = STATE_COUNTS[case_id]
    assert len(d["states"]) == n_states
    starts = [t for s in d["states"] for t in s["block_start_times"]]
    assert len(starts) == len(set(starts)) == n_blocks and 1 in starts
    keys = [json.dumps(s["boundary"], sort_keys=True) for s in d["states"]]
    assert len(set(keys)) == len(keys), "boundary states must be distinct"


@pytest.mark.parametrize("case_id", ["wgu101/HS1", "wgu101/HS2", "wgu101/HS3"])
def test_wgu_heat_answers_satisfy_their_equations(case_id):
    d = _need(case_id)
    mh, net = d["model"]["heat"], d["network"]["heat"]
    cp = mh["cp_J_kgK"]
    nodes = {n["id"]: n for n in net["nodes"]}
    bal = {i: -n["withdrawal_prescribed_kg_s"] for i, n in nodes.items()}
    for p in net["pipes"]:
        bal[p["from"]] -= p["m_prescribed_kg_s"]
        bal[p["to"]] += p["m_prescribed_kg_s"]
    assert max(abs(v) for v in bal.values()) <= 1e-9
    assert [n["id"] for n in net["nodes"] if n["role"] == "slack_source"] == [mh["slack_node"]]
    for s in d["states"]:
        b, exp = s["boundary"], s["expected"][0]
        T = {t["node"]: t for t in exp["node_temperatures"]}
        rate = b["load_rate_dimless"]
        assert T[mh["slack_node"]]["Ts_C"] == b["heat_fixed_Ts"][0]["Ts_C"]
        for i, n in nodes.items():
            if n["role"] == "load":
                dT = n["load_base_MW"] * rate * 1e6 / (cp * n["withdrawal_prescribed_kg_s"])
                assert abs(T[i]["Ts_C"] - T[i]["Tr_C"] - dT) <= 1e-9, (s["state_id"], i)
        for inj in b.get("heat_fixed_injection", []):
            i = inj["node"]
            dT = inj["injection_MW"] * 1e6 / (cp * -nodes[i]["withdrawal_prescribed_kg_s"])
            assert abs(T[i]["Ts_C"] - T[i]["Tr_C"] - dT) <= 1e-9, (s["state_id"], i)
        assert exp["heat_sources"][0]["injection_MW"] > 0


@pytest.mark.parametrize("case_id", ["wgu101/GS1", "wgu101/GS2", "wgu101/GS3"])
def test_wgu_gas_answers_imply_the_declared_law(case_id):
    """Continuity, fixed pressures, and the inferred sound speed: every pipe with |q| > 1 kg/s implies c = 340 m/s
    under (r_f p_f)^2 - p_t^2 = lambda c^2 L q|q| / (D S^2), r_f the compression ratio of the pipe's fnode."""
    d = _need(case_id)
    mg, net = d["model"]["gas"], d["network"]["gas"]
    ratio = {n["id"]: n["compression_ratio_dimless"] for n in net["nodes"]}
    for s in d["states"]:
        exp = s["expected"][0]
        p = {g["node"]: g["p_MPa"] * 1e6 for g in exp["gas_nodes"]}
        w = {g["node"]: g["withdrawal_kg_s"] for g in exp["gas_nodes"]}
        q = {g["pipe"]: g["q_kg_s"] for g in exp["gas_pipes"]}
        bal = {i: -w[i] for i in w}
        for pp in net["pipes"]:
            bal[pp["from"]] -= q[pp["id"]]
            bal[pp["to"]] += q[pp["id"]]
        assert max(abs(v) for v in bal.values()) <= 1e-6
        for fp in s["boundary"]["gas_fixed_p"]:
            assert abs(p[fp["node"]] - fp["p_MPa"] * 1e6) <= 1e-6
        for pp in net["pipes"]:
            qq = q[pp["id"]]
            if abs(qq) <= 1.0:
                continue
            p_in = ratio[pp["from"]] * p[pp["from"]]
            area = math.pi * pp["D_m"] ** 2 / 4.0
            c2 = (p_in ** 2 - p[pp["to"]] ** 2) * pp["D_m"] * area ** 2 / (
                pp["friction_darcy_dimless"] * pp["L_m"] * qq * abs(qq))
            assert abs(math.sqrt(c2) - mg["sound_speed_m_s"]) <= 1e-3, (s["state_id"], pp["id"], math.sqrt(c2))


def test_wgu_power_system_shape():
    d = _need("wgu101/PS118")
    e = d["network"]["electric"]
    assert (len(e["bus_matpower"]), len(e["branch_matpower"]), len(e["gen_matpower"])) == (118, 186, 54)
    assert all(len(r) == 13 for r in e["bus_matpower"]) and all(len(r) == 13 for r in e["branch_matpower"])
    assert all(len(r) == 10 for r in e["gen_matpower"])
    assert [int(r[0]) for r in e["bus_matpower"] if r[1] == 3] == [69] == [d["model"]["electric"]["slack_bus"]]
    assert d["states"][0]["expected"] == [] and "coupled" in d["states"][0]["expected_note"]


# ----------------------------------------------------------------------------- Barry Island (public)
def test_barry_paper_configuration():
    d = _need("barry_liu2016/paper")
    net = d["network"]["heat"]
    assert len(net["nodes"]) == len(net["pipes"]) == 32
    loads = [n["load_MW"] for n in net["nodes"] if n["role"] == "load"]
    assert len(loads) == 21 and abs(sum(loads) - 2.164) <= 1e-12
    assert sorted({p["D_mm"] for p in net["pipes"]}) == [32.0, 40.0, 50.0, 65.0, 80.0, 100.0, 125.0]
    pipes = {p["id"]: p for p in net["pipes"]}
    loop = net["loops"][0]
    for k, s, a, b in zip(loop["pipes"], loop["signs"], loop["nodes"], loop["nodes"][1:]):
        assert (pipes[k]["from"], pipes[k]["to"]) == ((a, b) if s == 1 else (b, a))
    st = {s["state_id"]: s for s in d["states"]}["sincal_heat_only"]
    ans = {a["gate_ids"][0]: a for a in st["expected"]}
    flows = ans["BARRY-C-TREE"]["pipe_flows"] + ans["BARRY-C-LOOP"]["pipe_flows"]
    assert len(flows) == 12
    rev = sorted(f["pipe"] for f in flows if f["m_kg_s"] < 0)
    assert rev == ans["BARRY-C-REVERSED"]["pipe_sets"][0]["pipes"] == [6, 24, 27]
    for f in flows:
        p = pipes[f["pipe"]]
        assert (f["flow_from"], f["flow_to"]) == ((p["from"], p["to"]) if f["m_kg_s"] > 0 else (p["to"], p["from"]))
    tot = ans["BARRY-C-LOSS"]["heat_totals"]
    assert abs(tot["total_source_MW"] - tot["total_load_MW"] - tot["total_heat_loss_MW"]) <= 1e-12
    assert ans["BARRY-C-SLACK"]["heat_sources"][0] == {"node": 1, "injection_MW": 0.8099, "definition": "nodal"}
    route = ans["BARRY-C-T-ROUTE"]["node_temperature_route"]
    assert len(route["route_nodes"]) == len(route["Ts_C"]) == len(route["Tr_C"]) == 13
    assert ans["BARRY-C-LOOP"]["report_only"] and ans["BARRY-C-T-ROUTE"]["report_only"]
    ta = {c["name"]: c for c in d["constants"]}["Ta_C"]
    assert ta["value"] == d["model"]["heat"]["Ta_C"] == 10.0 and ta["status"] == "inferred"
