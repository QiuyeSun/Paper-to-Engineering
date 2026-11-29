"""IES-Results v1 format: writer / reader round trip, encoding, validator, xlsx, shards (stdlib + the writer only; no
engine, no data files)."""
import json
import math
import random
import struct
import zipfile

import pytest

from iesresults_testkit import mini_package, read_csv, rewrite, write_csv, refresh

from iesresults import MissingQuantity, PackageError, PackageWriter, fmt_value, read_package, validate_package
from iesresults.spec import LONG_COLUMNS, TABLE_ORDER, TABLES
from iesresults.validate import _safe_relpath


def _bits(x: float) -> bytes:
    return struct.pack("<d", x)


def test_fmt_value_is_an_exact_round_trip():
    rng = random.Random(7)
    vals = [0.1, 1 / 3, -0.0, 5e-324, 2.2250738585072014e-308, 1.7976931348623157e308, 123456789.123456789,
            19.524943492186264] + [rng.uniform(-1e6, 1e6) * 10 ** rng.randint(-12, 12) for _ in range(2000)]
    for v in vals:
        assert _bits(float(fmt_value(v))) == _bits(v), v
    np = pytest.importorskip("numpy")
    assert fmt_value(np.float64(0.1)) == "0.1" and fmt_value(np.int64(3)) == "3" and fmt_value(np.bool_(True)) == "1"
    assert [fmt_value(x) for x in (float("nan"), float("inf"), -float("inf"), None, True, 7)] == \
        ["nan", "inf", "-inf", "nan", "1", "7"]


def test_round_trip_values_and_require(tmp_path):
    pkg_dir = tmp_path / "pkg"
    mini_package(pkg_dir)
    rep = validate_package(pkg_dir)
    assert rep.ok, rep.errors
    pkg = read_package(pkg_dir)
    assert pkg.n_steps == 2 and pkg.run_id.startswith("r-")
    vm = pkg.require("results_nodes", "Vm", carrier="electric", time_index=1)
    assert {r["element_id"]: r["value"] for r in vm} == {"N1": 1.0, "N2": 0.99}
    ts = {r["element_id"]: (r["value"], r["flag"]) for r in pkg.require("results_nodes", "Ts", time_index=1)}
    assert ts["N7"][0] == 118.25 + 1e-13 and math.isnan(ts["N8"][0]) and ts["N8"][1] == "stagnant"
    m = pkg.require("results_branches", "m", carrier="heat")[0]["value"]
    assert m == 0.0 and math.copysign(1.0, m) == -1.0                  # -0.0 kept
    assert {r["key"] for r in pkg.iter_rows("meta")} >= {"run.engine", "step", "note"}
    with pytest.raises(MissingQuantity, match="no 'Va' rows"):
        pkg.require("results_nodes", "Va")
    d = pkg.dictionary()
    assert d[("results_nodes", "node", "electric", "Vm")]["unit"] == "p.u."
    assert d[("results_nodes", "node", "heat", "Ts")]["description_zh"]
    assert d[("inputs", "device", "heat", "H_set")]["source_kind"] == "input"
    cap = [r for r in pkg.topology("devices") if r["quantity"] == "cap_E"][0]
    assert math.isinf(cap["value"]) and cap["flag"] == "unbounded"


def test_every_csv_is_utf8_bom_crlf_and_the_reader_accepts_both(tmp_path):
    pkg_dir = tmp_path / "pkg"
    mini_package(pkg_dir)
    for t in TABLE_ORDER:
        raw = (pkg_dir / f"{t}.csv").read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf"), t
        body = raw[3:]
        assert body.count(b"\r\n") == body.count(b"\n") > 0, t
        assert read_csv(pkg_dir / f"{t}.csv")[0] == TABLES[t]["columns"]
    assert "合成测试包".encode("utf-8") in (pkg_dir / "meta.csv").read_bytes()
    assert "母线电压幅值".encode("utf-8") in (pkg_dir / "dictionary.csv").read_bytes()
    # a file saved again without the BOM (e.g. by another tool) still reads, and still validates once re-hashed
    rows = read_csv(pkg_dir / "results_nodes.csv")
    write_csv(pkg_dir / "results_nodes.csv", rows, bom=False)
    refresh(pkg_dir, "results_nodes.csv")
    assert validate_package(pkg_dir).ok
    assert read_package(pkg_dir).rows("results_nodes", quantity="Vm")[0]["run_id"].startswith("r-")


def test_pandas_reads_the_tables(tmp_path):
    pd = pytest.importorskip("pandas")
    pkg_dir = tmp_path / "pkg"
    mini_package(pkg_dir)
    df = pd.read_csv(pkg_dir / "results_nodes.csv", encoding="utf-8-sig")
    assert list(df.columns) == LONG_COLUMNS
    f = read_package(pkg_dir).frame("results_nodes")
    assert f["value"].dtype.kind == "f" and int(f["time_index"].max()) == 1


def test_package_files_have_windows_safe_relative_paths(tmp_path):
    pkg_dir = tmp_path / "pkg"
    mini_package(pkg_dir, compress=True, shard_rows=3)
    mf = json.loads((pkg_dir / "package.json").read_text(encoding="utf-8"))
    for f in mf["files"]:
        assert _safe_relpath(f["path"]) is None, f["path"]
        assert f["path"].isascii() and f["path"] == f["path"].lower() and len(f["path"]) < 80
    for bad in ("CON.csv", "a/../b.csv", "C:/x.csv", "a\\b.csv", "/abs.csv", "x/aux.csv", "Upper.csv", "t./x.csv"):
        assert _safe_relpath(bad), bad
    assert (pkg_dir / "package.json").read_bytes().count(b"\r\n") == 0          # LF everywhere


def test_csv_bytes_and_run_id_are_deterministic(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    mini_package(a)
    mini_package(b)
    for t in TABLE_ORDER:
        assert (a / f"{t}.csv").read_bytes() == (b / f"{t}.csv").read_bytes(), t
    assert read_package(a).run_id == read_package(b).run_id


def test_shards_and_gzip(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    mini_package(a, steps=4, compress=True, shard_rows=4)
    mini_package(b, steps=4, compress=True, shard_rows=4)
    mf = json.loads((a / "package.json").read_text(encoding="utf-8"))
    parts = [f["path"] for f in mf["files"] if f["table"] == "results_nodes"]
    # 5 rows per step > 4 rows per shard: one whole step per shard (a step never spans two shards)
    assert len(parts) == 4 and all(p.startswith("results_nodes/part-") and p.endswith(".csv.gz") for p in parts)
    assert [f["rows"] for f in mf["files"] if f["table"] == "results_nodes"] == [5, 5, 5, 5]
    assert all((a / p).read_bytes() == (b / p).read_bytes() for p in parts)           # reproducible gzip (mtime 0)
    assert validate_package(a).ok
    assert len(read_package(a).rows("results_nodes", quantity="Vm")) == 8
    c = tmp_path / "c"                                  # an uncompressed table that outgrows shard_rows is split
    mini_package(c, steps=3, shard_rows=7)
    mf = json.loads((c / "package.json").read_text(encoding="utf-8"))
    assert [f["path"] for f in mf["files"] if f["table"] == "results_nodes"] == \
        ["results_nodes/part-00000.csv", "results_nodes/part-00001.csv", "results_nodes/part-00002.csv"]
    assert validate_package(c).ok


# ------------------------------------------------------------------------------------------- validator
def _drop_dictionary_row(rows):
    return [r for r in rows if not (r[0] == "results_nodes" and r[3] == "Vm")]


def _swap_unit(rows):
    return [r[:8] + ["kV"] + r[9:] if r[7] == "Vm" else r for r in rows]


def _unknown_element(rows):
    return [r[:5] + ["N99"] + r[6:] if r[5] == "N2" and r[7] == "Vm" else r for r in rows]


def _nan_without_flag(rows):
    return [r[:9] + ["nan", r[10], ""] if r[7] == "Vm" and r[5] == "N1" else r for r in rows]


def _duplicate(rows):
    return rows[:2] + [rows[1]] + rows[2:]


def _run_id(rows):
    return [rows[0]] + [["r-000000000000"] + r[1:] for r in rows[1:2]] + rows[2:]


def _reverse_time(rows):
    return [rows[0]] + sorted(rows[1:], key=lambda r: -int(r[1]))


def _bad_timestamp(rows):
    return [rows[0]] + [r[:2] + ["2019-02-06T15:00"] + r[3:] for r in rows[1:]]


def _bad_carrier(rows):
    return [r[:3] + ["steam"] + r[4:] if r[7] == "Vm" else r for r in rows]


@pytest.mark.parametrize("rel,transform,kind", [
    ("dictionary.csv", _drop_dictionary_row, "dictionary"),
    ("results_nodes.csv", _swap_unit, "unit"),
    ("results_nodes.csv", _unknown_element, "integrity"),
    ("results_nodes.csv", _nan_without_flag, "nan"),
    ("results_nodes.csv", _duplicate, "duplicate"),
    ("results_nodes.csv", _run_id, "run_id"),
    ("results_nodes.csv", _reverse_time, "order"),
    ("results_nodes.csv", _bad_timestamp, "timestamp"),
    ("results_nodes.csv", _bad_carrier, "code"),
    ("branches.csv", lambda rows: [r[:6] + ["N5"] + r[7:] if r[2] == "H2" else r for r in rows], "integrity"),
    ("devices.csv", lambda rows: [r[:6] + ["N3"] + r[7:] if r[5] == "heat" else r for r in rows], "integrity"),
])
def test_validator_catches_a_broken_package(tmp_path, rel, transform, kind):
    pkg_dir = tmp_path / "pkg"
    mini_package(pkg_dir)
    rewrite(pkg_dir, rel, transform)
    rep = validate_package(pkg_dir)
    assert not rep.ok
    assert any(e.startswith(f"[{kind}]") for e in rep.errors), rep.errors


def test_validator_catches_file_level_damage(tmp_path):
    pkg_dir = tmp_path / "pkg"
    mini_package(pkg_dir)
    p = pkg_dir / "results_nodes.csv"
    data = p.read_bytes().replace(b",0.99,", b",0.98,")              # same size, other content
    p.write_bytes(data)
    rep = validate_package(pkg_dir)
    assert any(e.startswith("[hash]") for e in rep.errors), rep.errors
    assert validate_package(pkg_dir, check_hashes=False).ok             # the rows themselves are still well formed
    mini_package(tmp_path / "q")
    (tmp_path / "q" / "extra.csv").write_text("a\n", encoding="utf-8")
    assert any("not listed" in e for e in validate_package(tmp_path / "q").errors)
    mini_package(tmp_path / "r")
    (tmp_path / "r" / "system.csv").unlink()
    assert any("system.csv: missing" in e for e in validate_package(tmp_path / "r").errors)
    mini_package(tmp_path / "s")
    mf = json.loads((tmp_path / "s" / "package.json").read_text(encoding="utf-8"))
    mf["schema_version"] = "2.0"
    (tmp_path / "s" / "package.json").write_text(json.dumps(mf), encoding="utf-8")
    assert not validate_package(tmp_path / "s").ok


def test_writer_refuses_bad_rows_and_foreign_directories(tmp_path):
    opened = []

    def w(name, **kw):
        opened.append(PackageWriter(tmp_path / name, {"engine": "t", "case_name": "x"}, **kw))
        return opened[-1]
    x = w("a")
    with pytest.raises(PackageError, match="without a flag"):
        x.add_step(0, "", {"results_nodes": [("electric", "node", "N1", 1, "Vm", "p.u.", float("nan"), "solved", "")]})
    x = w("b")
    with pytest.raises(PackageError, match="carrier"):
        x.add_step(0, "", {"results_nodes": [("steam", "node", "N1", 1, "Vm", "p.u.", 1.0, "solved", "")]})
    x = w("c")
    with pytest.raises(PackageError, match="element_type"):
        x.add_step(0, "", {"results_nodes": [("electric", "branch", "E1", 1, "Pf", "MW", 1.0, "derived", "")]})
    x = w("d")
    x.add_step(0, "", {"results_nodes": [("electric", "node", "N1", 1, "Vm", "p.u.", 1.0, "solved", "")]})
    with pytest.raises(PackageError, match="strictly increasing"):
        x.add_step(0, "", {})
    with pytest.raises(PackageError, match="units"):
        x.add_step(1, "", {"results_nodes": [("electric", "node", "N1", 1, "Vm", "kV", 10.0, "solved", "")]})
    x = w("e")
    x.add_step(0, "", {"results_nodes": [("electric", "node", "N1", 1, "no_such_quantity", "-", 1.0, "solved", "")]})
    with pytest.raises(PackageError, match="no catalog entry"):
        x.close()
    (tmp_path / "foreign").mkdir()
    (tmp_path / "foreign" / "keep.txt").write_text("x", encoding="utf-8")
    with pytest.raises(PackageError, match="not empty"):
        w("foreign")
    with pytest.raises(PackageError, match="holds no package.json"):
        w("foreign", overwrite=True)
    assert (tmp_path / "foreign" / "keep.txt").exists()
    mini_package(tmp_path / "pkg")
    mini_package(tmp_path / "pkg", overwrite=True, steps=1)            # a package may be replaced
    assert read_package(tmp_path / "pkg").n_steps == 1
    assert sum(1 for p in tmp_path.iterdir() if p.name.startswith(".")) == 4   # writers a-d: never closed
    for x in opened:
        if not x._closed:
            x.abort()
    leftovers = sorted(p.name for p in tmp_path.iterdir() if p.name.startswith("."))
    assert leftovers == [], leftovers                                   # abort / a failed close remove them
    with pytest.raises(RuntimeError):
        with PackageWriter(tmp_path / "boom", {"engine": "t", "case_name": "x"}) as x:
            x.add_step(0, "", {"results_nodes": [("electric", "node", "N1", 1, "Vm", "p.u.", 1.0, "solved", "")]})
            raise RuntimeError("adapter failed")
    assert not (tmp_path / "boom").exists() and not any(p.name.startswith(".boom") for p in tmp_path.iterdir())


def test_json_schema_of_the_manifest(tmp_path):
    jsonschema = pytest.importorskip("jsonschema")
    from iesresults.validate import SCHEMA_FILE
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    mini_package(tmp_path / "pkg")
    mf = json.loads((tmp_path / "pkg" / "package.json").read_text(encoding="utf-8"))
    cls = getattr(jsonschema, "Draft202012Validator", jsonschema.Draft7Validator)
    assert list(cls(schema).iter_errors(mf)) == []
    mf["files"][0]["sha256"] = "xyz"
    assert list(cls(schema).iter_errors(mf))


# ------------------------------------------------------------------------------------------- xlsx
def test_xlsx_written_with_the_stdlib_opens_and_is_declared(tmp_path):
    from iesresults.xlsx import package_to_xlsx, sheet_names, sheet_row_counts
    pkg_dir = tmp_path / "pkg"
    mini_package(pkg_dir)
    e = package_to_xlsx(pkg_dir)
    x = pkg_dir / "results.xlsx"
    assert e["complete"] and zipfile.is_zipfile(x)
    assert sheet_names(x) == ["README"] + TABLE_ORDER
    pkg = read_package(pkg_dir)
    counts = sheet_row_counts(x)
    assert all(counts[t] == pkg.manifest["tables"][t]["rows"] for t in TABLE_ORDER)
    assert validate_package(pkg_dir).ok
    first = x.read_bytes()
    package_to_xlsx(pkg_dir)
    assert x.read_bytes() == first                                    # byte-reproducible
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.load_workbook(x, read_only=True)
    rows = list(wb["results_nodes"].iter_rows(values_only=True))
    assert list(rows[0]) == LONG_COLUMNS
    vm = [r for r in rows[1:] if r[7] == "Vm" and r[1] == 1 and r[5] == "N2"][0]
    assert vm[9] == 0.99 and isinstance(vm[9], float)
    ts = [r for r in rows[1:] if r[7] == "Ts" and r[5] == "N8"][0]
    assert ts[9] == "nan" and ts[11] == "stagnant"
    d = list(wb["dictionary"].iter_rows(values_only=True))
    assert any(r[6] == "母线电压幅值" for r in d)


def test_xlsx_splits_a_large_table_and_declares_a_subset_beyond_the_sheet_limit(tmp_path):
    from iesresults.xlsx import package_to_xlsx, sheet_names, sheet_row_counts
    pkg_dir = tmp_path / "pkg"
    mini_package(pkg_dir, steps=3)
    e = package_to_xlsx(pkg_dir, max_rows=8, max_parts=10)            # 15 rows -> two sheets, still complete
    assert e["complete"]
    assert e["sheets"]["results_nodes"] == {"rows": 15, "subset": None, "sheets": ["results_nodes_1", "results_nodes_2"]}
    counts = sheet_row_counts(pkg_dir / "results.xlsx")
    assert counts["results_nodes_1"] == 8 and counts["results_nodes_2"] == 7
    assert "results_nodes_2" in sheet_names(pkg_dir / "results.xlsx")
    rep = validate_package(pkg_dir, deep_xlsx=True)
    assert rep.ok, rep.errors
    e = package_to_xlsx(pkg_dir, max_rows=8, max_parts=1)             # one sheet per table: first step only
    assert not e["complete"]
    assert e["sheets"]["results_nodes"] == {"rows": 5, "subset": "time_index=0"}
    assert e["sheets"]["nodes"]["subset"] is None
    assert sheet_row_counts(pkg_dir / "results.xlsx")["results_nodes"] == 5
    rep = validate_package(pkg_dir, deep_xlsx=True)
    assert rep.ok, rep.errors
    mf = json.loads((pkg_dir / "package.json").read_text(encoding="utf-8"))
    mf["xlsx"]["sheets"]["results_nodes"]["rows"] = 15
    (pkg_dir / "package.json").write_text(json.dumps(mf), encoding="utf-8")
    assert any(e.startswith("[xlsx]") for e in validate_package(pkg_dir).errors)
