"""S7-FIX, format level (writer + validator, no engine): completeness against the declared coverage, failed steps,
provenance cross-checks, canonical values and flags, local ids, slack count, timestamps, the parameter axis, the
history table, atomic overwrite, permissions, read errors and worker-side encoding."""
import gzip
import json
import os
import stat

import pytest

from iesresults_testkit import BRANCHES, DEVICES, NETWORKS, NODES, mini_package, read_csv, rewrite, step_rows

from iesresults import PackageError, PackageWriter, read_package, validate_package
from iesresults.writer import encode_step


def _errors(pkg, kind, **kw):
    rep = validate_package(pkg, **kw)
    return [e for e in rep.errors if e.startswith(f"[{kind}]")], rep


# ------------------------------------------------------------------------------------------- completeness
def test_a_deleted_row_is_caught_without_an_xlsx(tmp_path):
    pkg = tmp_path / "pkg"
    mini_package(pkg)                                                  # no results.xlsx
    rewrite(pkg, "results_nodes.csv", lambda r: [x for x in r if not (x[5] == "N2" and x[7] == "Vm" and x[1] == "0")])
    errs, _ = _errors(pkg, "coverage")
    assert errs and "node|electric|Vm has 1 of 2" in errs[0] and "missing ['N2']" in errs[0]


def test_every_row_of_a_quantity_deleted_is_caught(tmp_path):
    pkg = tmp_path / "pkg"
    mini_package(pkg)
    rewrite(pkg, "results_nodes.csv", lambda r: [x for x in r if x[7] != "Vm"])
    errs, _ = _errors(pkg, "coverage")
    assert any("node|electric|Vm has 0 of 2" in e for e in errs), errs


def test_an_emptied_table_and_a_missing_step_are_caught(tmp_path):
    pkg = tmp_path / "pkg"
    mini_package(pkg)
    rewrite(pkg, "inputs.csv", lambda r: r[:1])
    errs, rep = _errors(pkg, "empty")
    assert errs and "inputs" in errs[0], rep.errors
    pkg2 = tmp_path / "pkg2"
    mini_package(pkg2, steps=3)
    rewrite(pkg2, "results_nodes.csv", lambda r: [x for x in r if x[1] != "1"])
    errs, _ = _errors(pkg2, "coverage")
    assert any("step 1 has no rows" in e for e in errs), errs


def test_coverage_all_means_every_topology_element(tmp_path):
    pkg = tmp_path / "pkg"
    mini_package(pkg)
    cov = read_package(pkg).manifest["coverage"]["tables"]
    assert cov["results_nodes"]["node|electric|Vm"] == "all" and cov["results_nodes"]["node|heat|Ts"] == "all"
    assert cov["inputs"]["node|electric|Pd"] == ["N2"]                 # a partial quantity is listed
    assert cov["system"]["system|electric|DS_P"] == "system"


def test_a_step_that_differs_is_a_declared_gap(tmp_path):
    pkg = tmp_path / "pkg"
    w = PackageWriter(pkg, {"engine": "t", "case_name": "x"})
    w.write_topology({"nodes": NODES, "branches": BRANCHES, "devices": DEVICES, "networks": NETWORKS})
    w.add_step(0, "", step_rows(0))
    s1 = step_rows(1)
    s1["results_nodes"] = [r for r in s1["results_nodes"] if r[2] != "N2"]
    w.add_step(1, "", s1)
    w.close()
    mf = read_package(pkg).manifest
    assert mf["coverage"]["n_gaps"] == 1 and mf["coverage"]["gaps"][0]["key"] == "node|electric|Vm"
    rep = validate_package(pkg)
    assert rep.ok, rep.errors
    assert any("declared gap" in m for m in rep.warnings)


def test_a_failed_step_is_recorded_and_may_hold_any_subset(tmp_path):
    pkg = tmp_path / "pkg"
    w = PackageWriter(pkg, {"engine": "t", "case_name": "x"})
    w.write_topology({"nodes": NODES, "branches": BRANCHES, "devices": DEVICES, "networks": NETWORKS})
    w.add_step(0, "2019-02-06T00:00", step_rows(0))
    w.add_step(1, "2019-02-06T00:15", {"convergence": [("system", "system", "system", "", "converged", "-", 0,
                                                         "derived", "")]}, error="ValueError: singular matrix")
    w.add_step(2, "2019-02-06T00:30", step_rows(2))
    w.close()
    p = read_package(pkg)
    assert p.manifest["time"]["failed_steps"] == [1]
    assert [s["failed"] for s in p.steps()] == [False, True, False]
    assert [r["value"] for r in p.iter_rows("meta") if r["key"] == "error"] == ["ValueError: singular matrix"]
    rep = validate_package(pkg)
    assert rep.ok, rep.errors
    mf = json.loads((pkg / "package.json").read_text(encoding="utf-8"))
    mf["time"]["failed_steps"] = []                                    # the error row says otherwise
    (pkg / "package.json").write_text(json.dumps(mf), encoding="utf-8")
    errs, _ = _errors(pkg, "provenance")
    assert any("failed_steps" in e for e in errs)


# ------------------------------------------------------------------------------------------- provenance and codes
def test_package_json_must_match_meta(tmp_path):
    pkg = tmp_path / "pkg"
    mini_package(pkg)
    mf = json.loads((pkg / "package.json").read_text(encoding="utf-8"))
    mf["run"]["case_name"] = "other"
    mf["time"]["timestamps"][0] = "2020-01-01T00:00"
    (pkg / "package.json").write_text(json.dumps(mf), encoding="utf-8")
    errs, _ = _errors(pkg, "provenance")
    assert any("run.case_name" in e for e in errs) and any("time.timestamps" in e for e in errs)


@pytest.mark.parametrize("edit,kind", [
    (lambda x: x[:9] + ["1_000"] + x[10:], "value"),                         # not the writer's canonical text
    (lambda x: x[:9] + [" 0.99 "] + x[10:], "value"),
    (lambda x: x[:9] + [x[9], x[10], "pruned"], "flag"),                     # a flag on a finite value
    (lambda x: x[:6] + ["7"] + x[7:], "integrity"),                          # local_id does not match the topology
])
def test_value_text_flags_and_local_ids(tmp_path, edit, kind):
    pkg = tmp_path / "pkg"
    mini_package(pkg)
    rewrite(pkg, "results_nodes.csv",
            lambda r: [edit(x) if (x[5] == "N2" and x[7] == "Vm" and x[1] == "1") else x for x in r])
    errs, rep = _errors(pkg, kind)
    assert errs, rep.errors


def test_one_slack_per_network(tmp_path):
    pkg = tmp_path / "pkg"
    mini_package(pkg)
    rewrite(pkg, "nodes.csv", lambda r: [x[:6] + ["slack", "1"] + x[8:] if x[1] == "heat" and x[2] == "N8" else x for x in r])
    errs, _ = _errors(pkg, "topology")
    assert any("2 slack nodes" in e for e in errs)


def test_timestamps_are_unique(tmp_path):
    w = PackageWriter(tmp_path / "a", {"engine": "t", "case_name": "x"})
    w.add_step(0, "2019-02-06T00:15", {})
    with pytest.raises(PackageError, match="already used"):
        w.add_step(1, "2019-02-06T00:15", {})
    w.abort()
    pkg = tmp_path / "pkg"
    mini_package(pkg, steps=2)
    for rel in ("meta.csv", "results_nodes.csv", "inputs.csv", "results_branches.csv", "results_devices.csv", "system.csv",
                "convergence.csv"):
        rewrite(pkg, rel, lambda r: [x[:2] + ["2019-02-06T14:00"] + x[3:] if x[1] == "1" else x for x in r])
    mf = json.loads((pkg / "package.json").read_text(encoding="utf-8"))
    mf["time"]["timestamps"][1] = mf["time"]["last"]["timestamp"] = "2019-02-06T14:00"
    (pkg / "package.json").write_text(json.dumps(mf), encoding="utf-8")
    errs, rep = _errors(pkg, "timestamp")
    assert any("duplicate timestamps" in e for e in errs), rep.errors


def test_a_truncated_shard_is_a_read_error_not_a_crash(tmp_path):
    pkg = tmp_path / "pkg"
    mini_package(pkg, steps=40, compress=True)
    rel = [f["path"] for f in read_package(pkg).manifest["files"] if f["table"] == "results_nodes"][0]
    data = (pkg / rel).read_bytes()
    (pkg / rel).write_bytes(data[: len(data) // 2])
    mf = json.loads((pkg / "package.json").read_text(encoding="utf-8"))
    from iesresults.writer import sha256_file
    for f in mf["files"]:
        if f["path"] == rel:
            f["sha256"], f["bytes"] = sha256_file(pkg / rel), (pkg / rel).stat().st_size
    (pkg / "package.json").write_text(json.dumps(mf), encoding="utf-8")
    errs, rep = _errors(pkg, "read")
    assert errs and ("EOFError" in errs[0] or "BadGzipFile" in errs[0]), rep.errors


def test_the_pre_release_layout_is_refused_with_its_reason(tmp_path):
    pkg = tmp_path / "pkg"
    mini_package(pkg)
    mf = json.loads((pkg / "package.json").read_text(encoding="utf-8"))
    mf["schema_version"] = "1.0"
    (pkg / "package.json").write_text(json.dumps(mf), encoding="utf-8")
    errs, _ = _errors(pkg, "manifest")
    assert errs and "pre-release layout" in errs[0]


# ------------------------------------------------------------------------------------------- axis, history, run id
def test_a_parameter_axis(tmp_path):
    pkg = tmp_path / "ramp"
    w = PackageWriter(pkg, {"engine": "t", "case_name": "x"}, axis={"name": "lambda", "unit": "-", "description": "load"})
    w.write_topology({"nodes": NODES, "branches": BRANCHES, "devices": DEVICES, "networks": NETWORKS})
    for k, lam in enumerate((1.0, 1.25, 1.5)):
        w.add_step(k, "2019-02-06T14:00", step_rows(k), axis_value=lam)      # one timestamp, three parameter values
    with pytest.raises(PackageError, match="axis_value"):
        w.add_step(3, "", step_rows(3))
    w.close()
    p = read_package(pkg)
    assert p.manifest["time"]["kind"] == "scenario" and p.axis()["values"] == [1.0, 1.25, 1.5]
    assert [s["axis_value"] for s in p.steps()] == [1.0, 1.25, 1.5]
    rep = validate_package(pkg)
    assert rep.ok, rep.errors
    rewrite(pkg, "meta.csv", lambda r: [x[:4] + ["abc"] if x[3] == "step" and x[1] == "2" else x for x in r])
    errs, _ = _errors(pkg, "axis")
    assert errs


def test_the_history_table(tmp_path):
    pkg = tmp_path / "pkg"
    w = PackageWriter(pkg, {"engine": "t", "case_name": "x"}, history={"captured": True, "method": "test"})
    w.write_topology({"nodes": NODES, "branches": BRANCHES, "devices": DEVICES, "networks": NETWORKS})
    s = step_rows(0)
    s["convergence_history"] = [("electric", 1, 0, "mismatch_inf", "p.u.", 0.2, ""),
                                ("electric", 1, 1, "mismatch_inf", "p.u.", 1e-3, ""),
                                ("electric", 1, 1, "dV_inf", "p.u.", 0.05, ""),
                                ("heat", 1, 1, "dq_inf", "kg/s", float("inf"), "nonfinite")]
    w.add_step(0, "", s)
    with pytest.raises(PackageError, match="duplicate"):
        w.add_step(1, "", {"convergence_history": [("gas", 1, 0, "df_inf", "m3/h", 1.0, "")] * 2})
    w.close()
    p = read_package(pkg)
    rows = list(p.iter_rows("convergence_history"))
    assert [(r["stage"], r["iteration"]) for r in rows][:2] == [(1, 0), (1, 1)]
    assert p.manifest["history"]["captured"] and p.manifest["history"]["rows"] == 4
    assert validate_package(pkg).ok
    rewrite(pkg, "convergence_history.csv", lambda r: r + [r[2]])
    errs, _ = _errors(pkg, "duplicate")
    assert errs
    # without a capture the table is empty and says why
    mini_package(tmp_path / "plain")
    t = read_package(tmp_path / "plain").manifest["tables"]["convergence_history"]
    assert t["rows"] == 0 and "not requested" in t["empty_reason"]


def test_the_environment_is_recorded_but_not_part_of_the_run_id(tmp_path):
    a = PackageWriter(tmp_path / "a", {"engine": "t", "case_name": "x"}, workers=3, record_host=True)
    b = PackageWriter(tmp_path / "b", {"engine": "t", "case_name": "x"}, environment={"platform": "elsewhere"})
    assert a.run_id == b.run_id
    a.close()
    b.close()
    env = read_package(tmp_path / "a").run["environment"]
    assert env["workers"] == 3 and env["python"] and "host" in env and "blas_threads" in env
    meta = {r["key"]: r["value"] for r in read_package(tmp_path / "a").iter_rows("meta")}
    assert json.loads(meta["run.environment"]) == env
    assert validate_package(tmp_path / "a").ok


def test_worker_side_encoding_gives_the_same_bytes(tmp_path):
    mini_package(tmp_path / "a", steps=3)
    w = PackageWriter(tmp_path / "b", {"engine": "test", "engine_version": "0", "case_name": "mini", "adapter": "testkit"})
    assert w.run_id == read_package(tmp_path / "a").run_id
    w.write_topology({"nodes": NODES, "branches": BRANCHES, "devices": DEVICES, "networks": NETWORKS})
    w.add_meta("note", "说明：合成测试包")
    for k in range(3):
        w.add_encoded(encode_step(w.run_id, k, f"2019-02-06T14:{15 * k:02d}", step_rows(k), with_ids=k == 0))
    w.close()
    for t in ("inputs", "results_nodes", "results_branches", "results_devices", "system", "convergence"):
        assert (tmp_path / "a" / f"{t}.csv").read_bytes() == (tmp_path / "b" / f"{t}.csv").read_bytes(), t


# ------------------------------------------------------------------------------------------- publishing
def test_overwrite_is_atomic_when_the_old_package_cannot_be_moved(tmp_path, monkeypatch, capsys):
    pkg = tmp_path / "pkg"
    mini_package(pkg, steps=2)
    before = {p.name: p.read_bytes() for p in pkg.iterdir()}
    real = os.replace

    def locked(src, dst):                                    # e.g. results.xlsx open in Excel on Windows
        if str(src) == str(pkg):
            raise PermissionError(13, "The process cannot access the file because it is being used", str(src))
        return real(src, dst)
    monkeypatch.setattr(os, "replace", locked)
    with pytest.raises(PackageError, match="old package could not be moved aside"):
        mini_package(pkg, steps=1, overwrite=True)
    assert {p.name: p.read_bytes() for p in pkg.iterdir()} == before          # the old package is intact
    assert sorted(p.name for p in tmp_path.iterdir()) == ["pkg"]            # no partial / backup directory left
    assert validate_package(pkg).ok


def test_overwrite_restores_the_old_package_when_the_new_one_cannot_be_moved_in(tmp_path, monkeypatch):
    pkg = tmp_path / "pkg"
    mini_package(pkg, steps=2)
    real = os.replace

    def fail_new(src, dst):
        if ".partial-" in str(src):
            raise OSError(28, "No space left on device")
        return real(src, dst)
    monkeypatch.setattr(os, "replace", fail_new)
    with pytest.raises(PackageError, match="cannot move the new package"):
        mini_package(pkg, steps=1, overwrite=True)
    monkeypatch.setattr(os, "replace", real)
    assert read_package(pkg).n_steps == 2 and validate_package(pkg).ok
    assert sorted(p.name for p in tmp_path.iterdir()) == ["pkg"]


def test_cli_reports_a_locked_package_in_one_line(tmp_path, monkeypatch, capsys):
    from iesresults import xlsx
    from iesresults.cli import main
    pkg = tmp_path / "pkg"
    mini_package(pkg)

    def locked(self, path):
        raise PermissionError(13, "Permission denied", str(path))
    monkeypatch.setattr(xlsx.XlsxWriter, "__init__", locked)
    assert main(["to-xlsx", str(pkg)]) == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and "refused" in err[0] and "PermissionError" in err[0]


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
def test_a_package_directory_gets_the_umask_permissions(tmp_path):
    pkg = tmp_path / "pkg"
    mini_package(pkg)
    mask = os.umask(0)
    os.umask(mask)
    assert stat.S_IMODE(pkg.stat().st_mode) == 0o777 & ~mask


def test_a_step_never_spans_two_shards(tmp_path):
    pkg = tmp_path / "pkg"
    mini_package(pkg, steps=5, shard_rows=7)                           # 5 results_nodes rows per step
    p = read_package(pkg)
    for f in p.manifest["files"]:
        if f["table"] == "results_nodes":
            with gzip.open(pkg / f["path"], "rt", encoding="utf-8-sig") if f["path"].endswith(".gz") else \
                    open(pkg / f["path"], encoding="utf-8-sig") as fh:
                rows = fh.read().splitlines()[1:]
            assert len(rows) == 5, f["path"]
    assert validate_package(pkg).ok
    assert read_csv(pkg / p.manifest["tables"]["results_nodes"]["files"][0])[0][0] == "run_id"


def test_a_flag_must_apply_to_the_element_and_catalog_units_are_fixed(tmp_path):
    pkg = tmp_path / "pkg"
    mini_package(pkg)
    rewrite(pkg, "results_nodes.csv",                                  # zero_flow is a pipe flag, not a node flag
            lambda r: [x[:9] + ["nan", x[10], "zero_flow"] if (x[5] == "N1" and x[7] == "Vm" and x[1] == "0") else x
                       for x in r])
    errs, _ = _errors(pkg, "flag")
    assert any("does not apply" in e for e in errs)
    pkg2 = tmp_path / "pkg2"
    mini_package(pkg2)                                                 # Vm in kV in the data AND the dictionary
    rewrite(pkg2, "results_nodes.csv", lambda r: [x[:8] + ["kV"] + x[9:] if x[7] == "Vm" else x for x in r])
    rewrite(pkg2, "dictionary.csv", lambda r: [x[:4] + ["kV"] + x[5:] if x[3] == "Vm" else x for x in r])
    errs, _ = _errors(pkg2, "unit")
    assert any("the v1 catalog unit is 'p.u.'" in e for e in errs)
