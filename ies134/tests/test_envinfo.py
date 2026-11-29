"""env_hash(): content hash of a conda prefix that equals lock_hash() of matching lock files."""
import json
import os

import pytest

from ies134 import envinfo


def _fake_prefix(root, scipy_ver="1.17.1", extra_pip=None):
    site = root / "lib" / "python3.11" / "site-packages"
    site.mkdir(parents=True)
    meta = root / "conda-meta"
    meta.mkdir()
    # conda-owned python package (its dist-info is listed in the conda record)
    di = f"scipy-{scipy_ver}.dist-info"
    (site / di).mkdir()
    (site / di / "METADATA").write_text(f"Metadata-Version: 2.1\nName: scipy\nVersion: {scipy_ver}\n", encoding="utf-8")
    (meta / f"scipy-{scipy_ver}-py311_0.json").write_text(json.dumps({
        "fn": f"scipy-{scipy_ver}-py311_0.conda", "md5": "aa11",
        "files": [f"lib/python3.11/site-packages/{di}/METADATA"]}), encoding="utf-8")
    (meta / "libfoo-1.0-h0_0.json").write_text(json.dumps({"fn": "libfoo-1.0-h0_0.conda", "md5": "bb22",
                                                          "files": ["lib/libfoo.so"]}), encoding="utf-8")
    # pip-installed dists (no conda record owns them); name is normalised (Pydantic_Core -> pydantic-core)
    for name, ver in [("Pydantic_Core", "2.50.1")] + (extra_pip or []):
        d = site / f"{name}-{ver}.dist-info"
        d.mkdir()
        (d / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {ver}\n", encoding="utf-8")
    return root


def _locks(tmp_path, scipy_ver="1.17.1"):
    cl = tmp_path / "lock.explicit.txt"
    cl.write_text("# platform: linux-64\n@EXPLICIT\n"
                  f"https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge/linux-64/scipy-{scipy_ver}-py311_0.conda#aa11\n"
                  "https://conda.anaconda.org/conda-forge/linux-64/libfoo-1.0-h0_0.conda#bb22\n", encoding="utf-8")
    pl = tmp_path / "pip.lock.txt"
    pl.write_text("pydantic-core==2.50.1\n", encoding="utf-8")
    return cl, pl


def test_env_hash_equals_lock_hash(tmp_path):
    prefix = _fake_prefix(tmp_path / "env")
    conda, pypi = envinfo.env_lines(prefix)
    assert sorted(conda) == ["libfoo-1.0-h0_0.conda#bb22", "scipy-1.17.1-py311_0.conda#aa11"]
    assert pypi == ["pydantic-core==2.50.1"]  # conda-owned scipy dist-info is not counted as pypi
    h = envinfo.env_hash(prefix)
    cl, pl = _locks(tmp_path)
    assert h["sha256"] == envinfo.lock_hash(cl, pl)["sha256"]  # mirror URL does not matter
    assert (h["n_conda"], h["n_pypi"]) == (2, 1)


def test_env_hash_detects_drift(tmp_path):
    cl, pl = _locks(tmp_path)
    ref = envinfo.lock_hash(cl, pl)["sha256"]
    drift_pip = _fake_prefix(tmp_path / "a", extra_pip=[("pandapipes", "0.16.0")])
    drift_conda = _fake_prefix(tmp_path / "b", scipy_ver="1.16.3")
    assert envinfo.env_hash(drift_pip)["sha256"] != ref
    assert envinfo.env_hash(drift_conda)["sha256"] != ref


def test_fingerprint_of_running_env():
    fp = envinfo.env_fingerprint()
    assert "error" not in fp, fp
    assert len(fp["sha256"]) == 64 and fp["n_pypi"] >= 0
    assert set(fp["lock_sha256"]) <= set(envinfo.LOCK_PROFILES)
    want = os.environ.get("IES134_EXPECT_LOCK")  # set on a server env built from the locks
    if want:
        assert fp["matches_lock"] == want, fp


@pytest.mark.parametrize("prof", sorted(envinfo.LOCK_PROFILES))
def test_repo_locks_parse(prof):
    c, p = envinfo.LOCK_PROFILES[prof]
    cl = envinfo.LOCK_DIR / c.format(plat="linux-64")
    if not cl.exists():
        pytest.skip(f"{cl.name} absent")
    h = envinfo.lock_hash(cl, envinfo.LOCK_DIR / p)
    assert h["n_conda"] > 100 and h["n_pypi"] > 5
