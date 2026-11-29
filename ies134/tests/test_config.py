import json

import pytest

from ies134 import keynumbers
from ies134.config import check_legacy_files, expand, load_case


def _need_r1(case):
    """The R1 snapshot (legacy Demo output) may be removed for a public release (RELEASE_LICENSING.yaml)."""
    if case.reference_json is None or not case.reference_json.exists():
        pytest.skip("R1 key-number snapshot cases/reference/R1_abc1_key_numbers.json not present (public release)")


def test_case_loads(case):
    assert case.case_id == "IES134-LEGACY-DEMO-abc1"
    assert case.abc == 1
    assert len(case.legacy_sha256) == 11
    assert case.runner is not None and case.runner.name == "run_legacy_demo.m"
    assert case.reference_json is not None
    _need_r1(case)
    assert case.reference_json.exists()


def test_expand(monkeypatch):
    monkeypatch.setenv("IES134_T", "/x")
    monkeypatch.delenv("IES134_U", raising=False)
    assert expand("${IES134_T}/y") == "/x/y"
    assert expand("${IES134_U:-dflt}") == "dflt"
    assert expand("${IES134_U}") == ""


def test_legacy_hashes_match_registry(case):
    if case.demo_dir is None:
        pytest.skip("legacy demo dir not found")
    chk = check_legacy_files(case)
    assert chk["all_match"], chk


def test_reference_compare_rule(case):
    _need_r1(case)
    ref = keynumbers.load(case.reference_json)
    assert keynumbers.compare(ref, ref)["pass"]
    bad = json.loads(json.dumps(ref))
    bad["vectors"]["Pnode_G"][5] += 1e-6          # beyond 1e-9*max(1,|300|)
    assert not keynumbers.compare(bad, ref)["pass"]
    ok = json.loads(json.dumps(ref))
    ok["vectors"]["f_pipeG"][86] += 3.6e-9          # gpu-host vs R1 (compute-host): pipe 87 carries 2.4e-5 m3/h
    assert keynumbers.compare(ok, ref)["pass"]
    it = json.loads(json.dumps(ref))
    it["scalars"]["Iter_G"] += 1
    assert not keynumbers.compare(it, ref)["pass"]


def test_default_case_path_resolution():
    assert load_case("cases/legacy_abc1.yaml").case_id == "IES134-LEGACY-DEMO-abc1"


def test_case_files_live_in_repo_cases_dir(case):
    from ies134 import config
    assert config.DEFAULT_CASE == config.CASES_DIR / "legacy_abc1.yaml"
    assert case.path == (config.CASES_DIR / "legacy_abc1.yaml").resolve()
    assert case.reference_json == (config.CASES_DIR / "reference" / "R1_abc1_key_numbers.json").resolve()


def test_old_case_paths_still_resolve(tmp_path, monkeypatch):
    from ies134 import config
    new = config.CASES_DIR / "legacy_abc1.yaml"
    # explicit old-layout paths (relative, and absolute into another checkout) are redirected to cases/
    assert config.find_case_file("ies134/cases/legacy_abc1.yaml") == new
    old_ckout = tmp_path / "ckout"
    (old_ckout / "cases").mkdir(parents=True)
    (old_ckout / "cases" / "legacy_abc1.yaml").write_text("case_id: X\n", encoding="utf-8")
    assert config.find_case_file(old_ckout / "ies134" / "cases" / "legacy_abc1.yaml") == \
        old_ckout / "cases" / "legacy_abc1.yaml"
    assert load_case("ies134/cases/legacy_abc1.yaml").case_id == "IES134-LEGACY-DEMO-abc1"
    # an older checkout without cases/legacy_abc1.yaml keeps using ies134/cases/legacy_abc1.yaml
    monkeypatch.setattr(config, "CASES_DIR", tmp_path / "missing")
    monkeypatch.setattr(config, "OLD_CASES_DIR", old_ckout / "cases")
    assert config._default_case() == old_ckout / "cases" / "legacy_abc1.yaml"


def test_demo_dir_resolution_env_then_repo_legacy_fallbacks_opt_in(tmp_path, monkeypatch):
    """Shared convention: $IES134_DEMO_DIR (strict: a wrong value is not replaced by another copy), else
    legacy/demo_mef; legacy.demo_dir_fallbacks only with IES134_DEMO_FALLBACKS=1 / demo_fallbacks=True."""
    from ies134 import config
    fb = tmp_path / "fallback_demo"
    fb.mkdir()
    leg = {"demo_dir": ["${IES134_DEMO_DIR}", str(tmp_path / "no_repo_copy")], "demo_dir_fallbacks": [str(fb)]}
    monkeypatch.delenv("IES134_DEMO_DIR", raising=False)
    monkeypatch.delenv("IES134_DEMO_FALLBACKS", raising=False)
    d, tried, src = config.resolve_demo_dir(leg)
    assert d is None and tried == [str(tmp_path / "no_repo_copy")] and src == "not found"
    assert config.resolve_demo_dir(leg, fallbacks=True)[0] == fb.resolve()
    monkeypatch.setenv("IES134_DEMO_FALLBACKS", "1")
    d, tried, src = config.resolve_demo_dir(leg)
    assert d == fb.resolve() and "opt-in" in src and len(tried) == 2
    env_dir = tmp_path / "env_demo"
    monkeypatch.setenv("IES134_DEMO_DIR", str(env_dir))
    d, tried, src = config.resolve_demo_dir(leg)              # set but missing: no fall-through, even with opt-in
    assert d is None and tried == [str(env_dir)] and src == "$IES134_DEMO_DIR"
    env_dir.mkdir()
    assert config.resolve_demo_dir(leg)[0] == env_dir.resolve()


def test_default_case_lists_only_the_shared_convention_by_default():
    """cases/legacy_abc1.yaml: demo_dir = $IES134_DEMO_DIR then legacy/demo_mef; anything else is an opt-in fallback."""
    import yaml
    from ies134 import config
    leg = yaml.safe_load(config.DEFAULT_CASE.read_text(encoding="utf-8"))["legacy"]
    assert leg["demo_dir"] == ["${IES134_DEMO_DIR}", "legacy/demo_mef"]
    assert all("legacy/demo_mef" != c for c in leg.get("demo_dir_fallbacks", []))
