"""ref-v1 static checks (no Octave): licence boundary, patch register, configs, portability and provenance text."""
import hashlib
import json
import re

import pytest

from refv1_testutil import ENG, ROOT

from ies134 import refv1

DEMO_NAMES = set(refv1.DEMO_FILES) | {"MAIN.m"}


def test_no_legacy_copies_in_the_engine_tree():
    """The engine reads legacy/demo_mef directly; no Demo file (by name or by content) lives under ref_v1/."""
    assert not (ENG / "data").exists()
    legacy_sha = set(refv1.DEMO_FILES.values())
    for p in ENG.rglob("*"):
        if p.is_file():
            assert p.name not in DEMO_NAMES, p
            assert hashlib.sha256(p.read_bytes()).hexdigest() not in legacy_sha, p


def test_default_data_dir_is_legacy_demo_mef():
    cfg = (ENG / "ref_v1_config.m").read_text(encoding="utf-8")
    assert "getenv('IES134_DEMO_DIR')" in cfg and "'legacy', 'demo_mef'" in cfg
    assert refv1.LEGACY_DEMO_DIR == ROOT / "legacy" / "demo_mef"


def test_registered_demo_hashes_match_manifest():
    man = ROOT / "legacy" / "MANIFEST.yaml"
    if not man.exists():
        pytest.skip("legacy/ removed (public release without legacy material)")
    import yaml
    files = {f["path"].split("/")[-1]: f["sha256"] for f in yaml.safe_load(man.read_text(encoding="utf-8"))["files"]
             if f["path"].startswith("legacy/demo_mef/")}
    for name, sha in refv1.DEMO_FILES.items():
        assert files[name] == sha, name


def test_gitattributes_pins_lf_for_hashed_sources():
    txt = (ENG / ".gitattributes").read_text(encoding="utf-8")
    for pat in ("*.m", "*.json", "*.txt", "*.py"):
        assert re.search(rf"^{re.escape(pat)}\s+text eol=lf", txt, flags=re.M), pat
    assert "data/MANIFEST.txt" not in txt
    eng = (ENG / "ref_v1_engine.m").read_text(encoding="utf-8")
    assert "strrep(txt, sprintf('\\r\\n'), sprintf('\\n'))" in eng        # CRLF-insensitive engine_sha256


def test_patch_table_classes_patches_txt_and_engine_switches():
    T = refv1.patch_table()
    ids = [t["id"] for t in T]
    assert len(ids) == len(set(ids)) == 25
    assert {t["class"] for t in T} <= set(refv1.CLASSES)
    doc = (ENG / "PATCHES.txt").read_text(encoding="utf-8")
    eng = (ENG / "ref_v1_engine.m").read_text(encoding="utf-8")
    for t in T:
        assert re.search(rf"^{t['id']}\s+{t['class']}\b", doc, flags=re.M), f"{t['id']} missing from PATCHES.txt"
        assert f"P.{t['id']}" in eng, f"{t['id']} is not switched in the engine"
    import validate_cases as vc                 # the registry cross-check reads the same table
    assert vc.load_patch_table() == {t["id"]: t["class"] for t in T}


def test_patches_txt_line_index_is_current():
    """The generated 'switched at lines' index of PATCHES.txt matches the engine."""
    eng = (ENG / "ref_v1_engine.m").read_text(encoding="utf-8").splitlines()
    doc = (ENG / "PATCHES.txt").read_text(encoding="utf-8")
    for t in refv1.patch_table():
        lines = [i + 1 for i, s in enumerate(eng) if re.search(rf"\bP\.{t['id']}\b", s)]
        m = re.search(rf"^  {t['id']}\s+{t['class']}\s+switched at ref_v1_engine\.m lines ([0-9, ]+)$", doc, flags=re.M)
        assert m, t["id"]
        assert [int(x) for x in m.group(1).split(",")] == lines, t["id"]


def test_evidence_pointers_are_public():
    """No private server paths or out-of-repo directories in the shipped text (review finding 12)."""
    for name in ("PATCHES.txt", "README.txt"):
        txt = (ENG / name).read_text(encoding="utf-8")
        for bad in ("gpu-host:", "compute-host:", "~/code/", "design_claude_2026-10-25", "/home/"):
            assert bad not in txt, (name, bad)
    assert "MATLAB-compatible" not in (ENG / "README.txt").read_text(encoding="utf-8")


def test_configs_parse_and_use_known_keys():
    m = re.search(r"known = \{(.*?)\};", (ENG / "ref_v1_cfg_from_spec.m").read_text(encoding="utf-8"), flags=re.S)
    octave_keys = re.findall(r"'(\w+)'", m.group(1))
    assert tuple(octave_keys) == refv1.SPEC_KEYS
    files = sorted((ENG / "configs").glob("*.json"))
    assert len(files) >= 13
    for p in files:
        d = json.loads(p.read_text(encoding="utf-8"))
        assert set(d) <= set(refv1.SPEC_KEYS), p
        refv1.load_spec(str(p))


def test_no_shell_calls_in_octave_sources():
    """The engine and its entry points make no shell calls (Windows portability)."""
    for p in ENG.glob("*.m"):
        src = "\n".join(l.split("%")[0] for l in p.read_text(encoding="utf-8").splitlines())
        for bad in ("system(", "unix(", "dos(", "shell_cmd("):
            assert bad not in src, (p.name, bad)


def test_summary_columns_cover_the_census_and_classifier():
    txt = (ENG / "ref_v1_summary.m").read_text(encoding="utf-8")
    names = re.findall(r"'(\w+)'", re.search(r"NAMES = \{(.*?)\};", txt, flags=re.S).group(1))
    need = {"status_free": ["heat_T_oob", "cold_T_oob", "heat_bal_resid", "hs1_negative", "V_lim", "V_min", "V_max",
                            "gasP_min", "gasP_max", "DS_P", "DS_Q", "GS1_G", "HS1_H", "CCHP_E", "WT1bus_Q", "Iter_H",
                            "HS1_H_main_formula", "n_pruned_nodes", "wall_s"]}
    missing = [n for n in need["status_free"] if n not in names and n != "wall_s"]
    assert not missing and len(names) == len(set(names))
    assert {"n_rev_C", "cold_net_injection", "legacy_subst", "omega_min", "dT_last_H"} <= set(names)
