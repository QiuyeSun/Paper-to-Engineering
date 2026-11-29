"""Validator of IES-Results v1 packages: ``python -m iesresults validate DIR`` (exit 0 valid, 1 invalid).

Checks (streaming, so a sharded year-long package is checked in bounded memory):
  * package.json: schema id and version (1.1 or a later 1.x), required keys, JSON Schema (when ``jsonschema`` is
    importable), an empty step table only with a declared reason;
  * files: every listed file exists and reads, sha256 / bytes / row counts match, paths are relative and Windows-safe,
    the table file lists agree, no unlisted CSV files; a file that cannot be read (truncated gzip, bad encoding) is a
    '[read]' error, never a traceback;
  * provenance: package.json run.* equals the meta.csv run.* rows; package.json time.* (n_steps, time_index,
    timestamps, first / last, failed steps, the parameter axis) equals the meta.csv 'step' and 'error' rows;
  * tables: exact header columns, run_id of every row equals the package's run_id;
  * topology: unique (carrier, element_id) of nodes and branches, one local_id per device, branch ends and device
    ports refer to existing nodes of their carrier, exactly one slack node per gas / heat / cold network;
  * time axis: time_index strictly increasing in meta.csv and non-decreasing in every table, timestamps ISO 8601 and
    unique (non-chronological order is a warning), a scenario package has a finite axis value per step;
  * long tables: allowed carrier / element_type / source / flag codes, value in the canonical text of the writer
    (shortest repr), NaN or inf only with a flag and a flag only on a non-finite value (and only a flag that applies
    to the element: zero_flow on branches, pruned / stagnant on heat and cold elements), referential integrity
    (element_id and local_id of every row match the topology), unique (time_index, carrier, element_type, element_id,
    quantity) per table;
  * completeness: every step that is not a declared failed step has exactly the elements package.json 'coverage'
    declares for every (table, element_type, carrier, quantity) ('all' = every topology element of that carrier);
    a deviation is an error unless the writer declared it as a gap (then a warning);
  * convergence_history: codes, integer stage / iteration, uniqueness, units;
  * dictionary: one row per (table, element_type, carrier, quantity) present, with the unit used in the data and every
    source kind that occurs; a quantity of the v1 catalog keeps its catalog unit;
  * results.xlsx (when declared): hash, sheet names, row counts as declared (``deep_xlsx``: every cell equals the CSV).
"""
from __future__ import annotations

import csv
import gzip
import json
import math
import re
import zlib
from collections import defaultdict
from pathlib import Path

from .reader import open_text
from .spec import (CARRIERS, DEVICE_RECORDS, DIRECTIONS, HISTORY_TABLE, LONG_TABLES, MIN_MINOR, NETWORK_CARRIERS,
                   SCHEMA_ID, SOURCES, STEP_TABLES, SUPPORTED_MAJOR, SYSTEM_ELEMENT, TABLE_ORDER, TABLES, TIME_KINDS,
                   VALUE_FLAGS, WINDOWS_RESERVED)

SCHEMA_FILE = Path(__file__).resolve().parent / "schema" / "ies_results_package.v1.schema.json"
_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})?)?$")
_NAME_RE = re.compile(r"^[a-z0-9_][a-z0-9_.-]*$")
_INT_RE = re.compile(r"^-?\d+$")
MAX_REPORTED = 25
READ_ERRORS = (OSError, EOFError, zlib.error, UnicodeDecodeError, csv.Error, gzip.BadGzipFile, ValueError)


class Report:
    def __init__(self):
        self.errors, self.warnings = [], []
        self._count = defaultdict(int)
        self._wcount = defaultdict(int)
        self.stats = {}

    def err(self, kind: str, msg: str):
        self._count[kind] += 1
        if self._count[kind] <= MAX_REPORTED:
            self.errors.append(f"[{kind}] {msg}")
        elif self._count[kind] == MAX_REPORTED + 1:
            self.errors.append(f"[{kind}] ... further errors of this kind not listed")

    def warn(self, msg: str, kind: str = "warning"):
        self._wcount[kind] += 1
        if self._wcount[kind] <= MAX_REPORTED:
            self.warnings.append(msg)
        elif self._wcount[kind] == MAX_REPORTED + 1:
            self.warnings.append(f"[{kind}] ... further warnings of this kind not listed")

    @property
    def ok(self) -> bool:
        return not self.errors

    def n_errors(self) -> int:
        return sum(self._count.values())

    def to_dict(self) -> dict:
        return {"valid": self.ok, "n_errors": self.n_errors(), "errors": self.errors, "warnings": self.warnings,
                "stats": self.stats}


def _safe_relpath(p: str) -> str | None:
    """None if ``p`` is a safe relative package path, else the reason."""
    if not p or p.startswith(("/", "\\")) or "\\" in p or re.match(r"^[A-Za-z]:", p):
        return "not a relative forward-slash path"
    for part in p.split("/"):
        if part in ("", ".", ".."):
            return "empty, '.' or '..' component"
        if not _NAME_RE.match(part) or part.endswith((".", " ")):
            return f"component {part!r} is not lower-case ASCII [a-z0-9_.-]"
        if part.split(".")[0] in WINDOWS_RESERVED:
            return f"component {part!r} is a reserved Windows name"
    return None


def canonical_value(s: str) -> bool:
    """True if ``s`` is the text the writer produces for a value (fmt_value: shortest repr of a float, a plain integer,
    'nan' / 'inf' / '-inf')."""
    if s in ("nan", "inf", "-inf"):
        return True
    if _INT_RE.match(s):
        return str(int(s)) == s
    try:
        return repr(float(s)) == s
    except ValueError:
        return False


def _float(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _meta_text(v) -> str:
    from .writer import meta_text
    return meta_text(v)


def validate_package(path, check_hashes: bool = True, deep: bool = True, deep_xlsx: bool = False) -> Report:
    rep = Report()
    root = Path(path)
    mfp = root / "package.json"
    if not mfp.is_file():
        rep.err("manifest", f"{root}: no package.json")
        return rep
    try:
        mf = json.loads(mfp.read_text(encoding="utf-8-sig"))
    except (ValueError, OSError) as exc:
        rep.err("manifest", f"package.json is not valid JSON: {exc}")
        return rep
    if not isinstance(mf, dict) or mf.get("schema") != SCHEMA_ID:
        rep.err("manifest", f"schema {mf.get('schema') if isinstance(mf, dict) else None!r} is not {SCHEMA_ID!r}")
        return rep
    ver = str(mf.get("schema_version", ""))
    if not re.match(r"^\d+\.\d+$", ver) or int(ver.split(".")[0]) != SUPPORTED_MAJOR:
        rep.err("manifest", f"schema_version {ver!r} is not {SUPPORTED_MAJOR}.x")
        return rep
    if int(ver.split(".")[1]) < MIN_MINOR:
        rep.err("manifest", f"schema_version {ver} is the pre-release layout (no coverage declaration, no "
                            f"convergence_history, no rate_ref_MVA): re-export the package with this iesresults "
                            f"(writes {SUPPORTED_MAJOR}.{MIN_MINOR})")
        return rep
    for k in ("run", "time", "tables", "files", "encoding", "coverage"):
        if k not in mf:
            rep.err("manifest", f"package.json lacks {k!r}")
    if rep.errors:
        return rep
    run_id = mf["run"].get("run_id")
    if not run_id:
        rep.err("manifest", "run.run_id missing")
    _json_schema(mf, rep)
    # ------------------------------------------------------------------ files
    listed = {}
    for f in mf["files"]:
        p = f.get("path", "")
        why = _safe_relpath(p)
        if why:
            rep.err("files", f"{p!r}: {why}")
            continue
        if p in listed:
            rep.err("files", f"{p}: listed twice")
        listed[p] = f
        fp = root / Path(*p.split("/"))
        if not fp.is_file():
            rep.err("files", f"{p}: missing")
            continue
        if fp.stat().st_size != f.get("bytes"):
            rep.err("files", f"{p}: {fp.stat().st_size} bytes, package.json says {f.get('bytes')}")
        if check_hashes:
            from .writer import sha256_file
            if sha256_file(fp) != f.get("sha256"):
                rep.err("hash", f"{p}: sha256 differs from package.json (file changed after packaging)")
    for t in TABLE_ORDER:
        tinfo = mf["tables"].get(t)
        if tinfo is None:
            rep.err("tables", f"table {t} not declared")
            continue
        if tinfo.get("columns") != TABLES[t]["columns"]:
            rep.err("tables", f"{t}: declared columns differ from the v1 specification")
        mine = [f["path"] for f in mf["files"] if f.get("table") == t]
        if mine != tinfo.get("files"):
            rep.err("tables", f"{t}: file list differs between 'tables' and 'files'")
        if sum(int(f.get("rows", 0)) for f in mf["files"] if f.get("table") == t) != tinfo.get("rows"):
            rep.err("tables", f"{t}: row count differs between 'tables' and 'files'")
        if t in STEP_TABLES and tinfo.get("rows") == 0 and not tinfo.get("empty_reason"):
            rep.err("empty", f"{t}: empty table without a declared reason (tables.{t}.empty_reason)")
    known = set(listed) | {"package.json"}
    if mf.get("xlsx"):
        known.add(mf["xlsx"].get("path", "results.xlsx"))
    for fp in root.rglob("*"):
        if fp.is_file():
            rel = fp.relative_to(root).as_posix()
            if rel not in known and (rel.endswith((".csv", ".csv.gz", ".xlsx"))):
                rep.err("files", f"{rel}: not listed in package.json")
    if rep.errors or not deep:
        return rep
    _content(root, mf, run_id, rep, deep_xlsx)
    return rep


def _content(root, mf, run_id, rep, deep_xlsx):
    rows_seen = {}

    def table_rows(t):
        """Yield rows (dicts) of table t; checks header, run_id and the per-file row counts; read errors -> [read]."""
        cols = TABLES[t]["columns"]
        for f in [x for x in mf["files"] if x.get("table") == t]:
            n = 0
            try:
                with open_text(root / Path(*f["path"].split("/"))) as fh:
                    rd = csv.reader(fh)
                    header = next(rd, None)
                    if header != cols:
                        rep.err("header", f"{f['path']}: header {header} != {cols}")
                        return
                    for rec in rd:
                        n += 1
                        if len(rec) != len(cols):
                            rep.err("row", f"{f['path']} row {n}: {len(rec)} fields, expected {len(cols)}")
                            continue
                        r = dict(zip(cols, rec))
                        if "run_id" in r and r["run_id"] != run_id:
                            rep.err("run_id", f"{f['path']} row {n}: run_id {r['run_id']!r} != {run_id!r}")
                        yield r
            except READ_ERRORS as exc:
                rep.err("read", f"{f['path']}: cannot be read after {n} rows ({type(exc).__name__}: {exc})")
                rows_seen[f["path"]] = n
                continue
            if n != f.get("rows"):
                rep.err("rows", f"{f['path']}: {n} data rows, package.json says {f.get('rows')}")
            rows_seen[f["path"]] = n

    time = mf["time"]
    axis = time.get("axis")
    kind = time.get("kind")
    if kind not in TIME_KINDS:
        rep.err("time", f"package.json time.kind {kind!r} not in {TIME_KINDS}")
    if (kind == "scenario") != bool(axis):
        rep.err("time", "time.kind 'scenario' and time.axis go together (a parameter axis needs both)")
    # meta: the time axis and the run record
    steps, axis_vals, errors_at, meta_run = {}, {}, set(), {}
    last = None
    for r in table_rows("meta"):
        if r["time_index"] == "" and r["key"].startswith("run."):
            meta_run[r["key"][4:]] = r["value"]
        if r["key"] == "error":
            try:
                errors_at.add(int(r["time_index"]))
            except ValueError:
                rep.err("meta", f"error row with time_index {r['time_index']!r}")
        if r["key"] != "step":
            continue
        try:
            ti = int(r["time_index"])
        except ValueError:
            rep.err("meta", f"step row with time_index {r['time_index']!r}")
            continue
        if ti < 0:
            rep.err("meta", f"step time_index {ti} < 0")
        if last is not None and ti <= last:
            rep.err("meta", f"step time_index {ti} after {last}: not strictly increasing")
        last = ti
        if r["timestamp"] and not _TS_RE.match(r["timestamp"]):
            rep.err("timestamp", f"step {ti}: timestamp {r['timestamp']!r} is not ISO 8601")
        steps[ti] = r["timestamp"]
        if axis:
            v = _float(r["value"])
            if v is None or not math.isfinite(v) or not canonical_value(r["value"]):
                rep.err("axis", f"step {ti}: axis value {r['value']!r} is not a finite number in canonical text")
            axis_vals[ti] = v
        elif r["value"] != "":
            rep.err("axis", f"step {ti}: a step row carries a value {r['value']!r} but the package has no axis")
    _check_time_manifest(time, steps, axis_vals, errors_at, axis, rep)
    _check_run_record(mf["run"], meta_run, rep)
    failed = set(time.get("failed_steps") or [])
    # dictionary (a quantity of the v1 catalog keeps its catalog unit: units are never converted)
    from .dictionary import lookup
    dic = {}
    for r in table_rows("dictionary"):
        k = (r["table"], r["element_type"], r["carrier"], r["quantity"])
        if k in dic:
            rep.err("dictionary", f"duplicate entry {k}")
        if not r["unit"] or not r["description_zh"] or not r["description_en"]:
            rep.err("dictionary", f"{k}: unit and both descriptions are required")
        ent = lookup(r["element_type"], r["carrier"], r["quantity"], table=r["table"])
        if ent is not None and ent[0] != r["unit"]:
            rep.err("unit", f"{k}: dictionary.csv unit {r['unit']!r}, the v1 catalog unit is {ent[0]!r} (units are never "
                            "converted)")
        dic[k] = r
    used = set()
    # topology
    node_lid, branch_lid, dev_lid = {}, {}, {}
    topo_sets = {"node": defaultdict(set), "branch": defaultdict(set)}
    slacks = defaultdict(int)
    for r in table_rows("nodes"):
        k = (r["carrier"], r["element_id"])
        if r["carrier"] not in NETWORK_CARRIERS:
            rep.err("topology", f"nodes: carrier {r['carrier']!r}")
        if k in node_lid:
            rep.err("topology", f"nodes: duplicate {k}")
        node_lid[k] = r["local_id"]
        topo_sets["node"][r["carrier"]].add(r["element_id"])
        if r["is_slack"] == "1":
            slacks[r["carrier"]] += 1
    for c in topo_sets["node"]:
        if c != "electric" and slacks[c] != 1:
            rep.err("topology", f"nodes: the {c} network has {slacks[c]} slack nodes (exactly one expected)")
    for r in table_rows("branches"):
        k = (r["carrier"], r["element_id"])
        if k in branch_lid:
            rep.err("topology", f"branches: duplicate {k}")
        branch_lid[k] = r["local_id"]
        topo_sets["branch"][r["carrier"]].add(r["element_id"])
        for end in ("from_element_id", "to_element_id"):
            if (r["carrier"], r[end]) not in node_lid:
                rep.err("integrity", f"branch {k}: {end} {r[end]!r} is not a {r['carrier']} node")
    for r in table_rows("devices"):
        prev = dev_lid.setdefault(r["element_id"], r["local_id"])
        if prev != r["local_id"]:
            rep.err("topology", f"device {r['element_id']}: local_id {r['local_id']!r} and {prev!r} in devices.csv")
        if r["record"] not in DEVICE_RECORDS:
            rep.err("topology", f"device {r['element_id']}: record {r['record']!r}")
        elif r["record"] == "port":
            if (r["carrier"], r["node_element_id"]) not in node_lid:
                rep.err("integrity", f"device {r['element_id']}: port node {r['node_element_id']!r} is not a "
                                     f"{r['carrier']} node")
            elif r["node_local_id"] and node_lid[(r["carrier"], r["node_element_id"])] != r["node_local_id"]:
                rep.err("integrity", f"device {r['element_id']}: port node_local_id {r['node_local_id']!r} != the node's "
                                     f"local_id {node_lid[(r['carrier'], r['node_element_id'])]!r}")
            if r["direction"] not in DIRECTIONS:
                rep.err("topology", f"device {r['element_id']}: direction {r['direction']!r}")
        else:
            _check_value(rep, "devices", r, f"device {r['element_id']} parameter {r['quantity']}")
            k = ("devices", "device", r["carrier"], r["quantity"])
            _check_dict(rep, dic, k, r["unit"], "input", used)
    for r in table_rows("networks"):
        if r["carrier"] not in NETWORK_CARRIERS:
            rep.err("topology", f"networks: carrier {r['carrier']!r}")
        _check_value(rep, "networks", r, f"network {r['carrier']} {r['quantity']}")
        _check_dict(rep, dic, ("networks", "network", r["carrier"], r["quantity"]), r["unit"], r["source"], used)
    rep.stats["topology"] = {"nodes": len(node_lid), "branches": len(branch_lid), "devices": len(dev_lid)}
    # long tables
    cov = mf.get("coverage") or {}
    cov_tables = cov.get("tables") or {}
    gaps = {(g.get("time_index"), g.get("table"), g.get("key")) for g in (cov.get("gaps") or [])}
    if cov.get("n_gaps"):
        rep.warn(f"the writer recorded {cov['n_gaps']} coverage gaps (steps whose elements differ from the first good "
                 "step); see package.json coverage.gaps", "gaps")

    def expected(t, k):
        d = cov_tables.get(t, {}).get(k)
        if d is None:
            return None
        if d == "system":
            return {SYSTEM_ELEMENT}
        if d == "all":
            et, carrier, _q = k.split("|", 2)
            return topo_sets.get(et, {}).get(carrier, set())
        return set(d)

    qcount = {}
    for t in LONG_TABLES:
        allowed = TABLES[t]["element_types"]
        cur_ti, seen_keys, prev_ti = None, set(), None
        cur_cov = defaultdict(set)
        steps_with_rows = set()
        n = 0
        qs = set()

        def flush(ti, got):
            if ti is None or ti in failed or ti not in steps:
                return
            for k in set(cov_tables.get(t, {})) | set(got):
                exp = expected(t, k)
                have = got.get(k, set())
                if exp is not None and have == exp:
                    continue
                if (ti, t, k) in gaps:
                    rep.warn(f"[coverage] {t} step {ti}: {k} differs from the declared coverage (declared gap)", "coverage")
                    continue
                if exp is None:
                    rep.err("coverage", f"{t} step {ti}: {k} has rows but is not in package.json coverage")
                else:
                    miss, extra = sorted(exp - have), sorted(have - exp)
                    rep.err("coverage", f"{t} step {ti}: {k} has {len(have)} of {len(exp)} declared elements"
                                        + (f"; missing {miss[:5]}" if miss else "") + (f"; extra {extra[:5]}" if extra else ""))

        for r in table_rows(t):
            n += 1
            try:
                ti = int(r["time_index"])
            except ValueError:
                rep.err("time", f"{t} row {n}: time_index {r['time_index']!r}")
                continue
            if ti not in steps:
                rep.err("time", f"{t} row {n}: time_index {ti} not declared in meta.csv")
            elif r["timestamp"] != steps[ti]:
                rep.err("timestamp", f"{t} row {n}: timestamp {r['timestamp']!r} != {steps[ti]!r} of step {ti}")
            if prev_ti is not None and ti < prev_ti:
                rep.err("order", f"{t} row {n}: time_index {ti} after {prev_ti} (rows must be ordered by time)")
            prev_ti = ti
            if ti != cur_ti:
                flush(cur_ti, cur_cov)
                cur_ti, seen_keys, cur_cov = ti, set(), defaultdict(set)
                steps_with_rows.add(ti)
            c, et, eid, q = r["carrier"], r["element_type"], r["element_id"], r["quantity"]
            if c not in CARRIERS:
                rep.err("code", f"{t} row {n}: carrier {c!r}")
            if et not in allowed:
                rep.err("code", f"{t} row {n}: element_type {et!r} not allowed in {t} ({allowed})")
            if r["source"] not in SOURCES:
                rep.err("code", f"{t} row {n}: source {r['source']!r}")
            if not q:
                rep.err("code", f"{t} row {n}: empty quantity")
            key = (et, c, eid, q)
            if key in seen_keys:
                rep.err("duplicate", f"{t}: duplicate {key} at time_index {ti}")
            seen_keys.add(key)
            cur_cov[f"{et}|{c}|{q}"].add(eid)
            # referential integrity (element id and local id)
            lid = r["local_id"]
            if et == "node":
                if (c, eid) not in node_lid:
                    rep.err("integrity", f"{t} row {n}: node ({c}, {eid!r}) not in nodes.csv")
                elif lid != node_lid[(c, eid)]:
                    rep.err("integrity", f"{t} row {n}: node ({c}, {eid!r}) local_id {lid!r} != {node_lid[(c, eid)]!r}")
            elif et == "branch":
                if (c, eid) not in branch_lid:
                    rep.err("integrity", f"{t} row {n}: branch ({c}, {eid!r}) not in branches.csv")
                elif lid != branch_lid[(c, eid)]:
                    rep.err("integrity", f"{t} row {n}: branch ({c}, {eid!r}) local_id {lid!r} != "
                                         f"{branch_lid[(c, eid)]!r}")
            elif et == "device":
                if eid not in dev_lid:
                    rep.err("integrity", f"{t} row {n}: device {eid!r} not in devices.csv")
                elif lid != dev_lid[eid]:
                    rep.err("integrity", f"{t} row {n}: device {eid!r} local_id {lid!r} != {dev_lid[eid]!r}")
            elif et == "system":
                if eid != SYSTEM_ELEMENT:
                    rep.err("integrity", f"{t} row {n}: system rows need element_id {SYSTEM_ELEMENT!r}, got {eid!r}")
                if lid != "":
                    rep.err("integrity", f"{t} row {n}: system rows have an empty local_id, got {lid!r}")
            _check_value(rep, t, r, f"{t} row {n} ({c} {eid} {q})")
            fl = r["flag"]
            if (fl == "zero_flow" and et != "branch") or (fl in ("pruned", "stagnant") and c not in ("heat", "cold")) \
                    or fl == "unbounded":
                rep.err("flag", f"{t} row {n} ({c} {et} {eid} {q}): flag {fl!r} does not apply here (zero_flow: branches; "
                                "pruned / stagnant: heat and cold elements; unbounded: topology ratings)")
            k = (t, et, c, q)
            qs.add(k)
            _check_dict(rep, dic, k, r["unit"], r["source"], used)
        flush(cur_ti, cur_cov)
        if cov_tables.get(t):
            for ti in steps:
                if ti not in failed and ti not in steps_with_rows:
                    rep.err("coverage", f"{t}: step {ti} has no rows (declared coverage: {len(cov_tables[t])} quantities)")
        qcount[t] = {"rows": n, "quantities": len(qs)}
    qcount[HISTORY_TABLE] = _check_history(table_rows, steps, dic, used, rep)
    for t in cov_tables:
        if t not in LONG_TABLES:
            rep.err("coverage", f"coverage declares table {t!r}, which is not a long table")
    rep.stats["tables"] = qcount
    for k in dic:
        if k not in used and k[2] != "*" and k[0] in STEP_TABLES + ["devices", "networks"]:
            rep.warn(f"dictionary entry {k} is not used by any row", "dictionary")
    _check_xlsx(root, mf, rep, deep_xlsx)


def _check_time_manifest(time, steps, axis_vals, errors_at, axis, rep):
    n = len(steps)
    if n != int(time.get("n_steps", -1)):
        rep.err("meta", f"{n} step rows in meta.csv, package.json time.n_steps = {time.get('n_steps')}")
    tis = list(steps)
    if "time_index" in time and time["time_index"] != tis:
        rep.err("provenance", "package.json time.time_index differs from the step rows of meta.csv")
    if "timestamps" in time and time["timestamps"] != [steps[t] for t in tis]:
        rep.err("provenance", "package.json time.timestamps differ from the step rows of meta.csv")
    for end, ti in (("first", tis[0] if tis else None), ("last", tis[-1] if tis else None)):
        d = time.get(end)
        if ti is None:
            if d:
                rep.err("provenance", f"package.json time.{end} given but there is no step")
            continue
        if not isinstance(d, dict) or d.get("time_index") != ti or d.get("timestamp") != steps[ti]:
            rep.err("provenance", f"package.json time.{end} {d} differs from meta.csv (step {ti}, {steps[ti]!r})")
        elif axis and d.get("axis_value") != axis_vals.get(ti):
            rep.err("provenance", f"package.json time.{end}.axis_value differs from meta.csv")
    fs = time.get("failed_steps")
    if fs is None:
        rep.err("provenance", "package.json time.failed_steps missing")
    elif sorted(fs) != sorted(errors_at):
        rep.err("provenance", f"package.json time.failed_steps {fs[:10]} differ from the meta 'error' rows "
                              f"{sorted(errors_at)[:10]}")
    for ti in errors_at:
        if ti not in steps:
            rep.err("meta", f"meta 'error' row at time_index {ti}, which is not a step")
    if axis:
        if not axis.get("name"):
            rep.err("axis", "time.axis has no name")
        if "values" in axis and axis["values"] != [axis_vals.get(t) for t in tis]:
            rep.err("provenance", "package.json time.axis.values differ from the step rows of meta.csv")
    else:
        stamps = [steps[t] for t in tis if steps[t]]
        if len(stamps) != len(set(stamps)):
            dup = sorted({s for s in stamps if stamps.count(s) > 1})
            rep.err("timestamp", f"duplicate timestamps {dup[:5]} (one step per timestamp; a sweep at one timestamp "
                                 "needs a parameter axis)")
        if stamps != sorted(stamps):
            rep.warn("timestamps are not in chronological order", "timestamp")


def _check_run_record(run, meta_run, rep):
    for k, v in run.items():
        if k not in meta_run:
            rep.err("provenance", f"package.json run.{k} has no meta.csv row run.{k}")
        elif _meta_text(v) != meta_run[k]:
            rep.err("provenance", f"package.json run.{k} differs from meta.csv run.{k}")
    for k in meta_run:
        if k not in run:
            rep.err("provenance", f"meta.csv run.{k} is not in package.json run")


def _check_history(table_rows, steps, dic, used, rep) -> dict:
    t = HISTORY_TABLE
    n, prev_ti, seen, cur_ti, qs = 0, None, set(), None, set()
    for r in table_rows(t):
        n += 1
        try:
            ti = int(r["time_index"])
        except ValueError:
            rep.err("time", f"{t} row {n}: time_index {r['time_index']!r}")
            continue
        if ti not in steps:
            rep.err("time", f"{t} row {n}: time_index {ti} not declared in meta.csv")
        elif r["timestamp"] != steps[ti]:
            rep.err("timestamp", f"{t} row {n}: timestamp {r['timestamp']!r} != {steps[ti]!r} of step {ti}")
        if prev_ti is not None and ti < prev_ti:
            rep.err("order", f"{t} row {n}: time_index {ti} after {prev_ti}")
        prev_ti = ti
        if ti != cur_ti:
            cur_ti, seen = ti, set()
        if r["carrier"] not in CARRIERS:
            rep.err("code", f"{t} row {n}: carrier {r['carrier']!r}")
        for col in ("stage", "iteration"):
            if not _INT_RE.match(r[col]) or int(r[col]) < 0 or str(int(r[col])) != r[col]:
                rep.err("code", f"{t} row {n}: {col} {r[col]!r} is not an integer >= 0")
        key = (r["carrier"], r["stage"], r["iteration"], r["quantity"])
        if key in seen:
            rep.err("duplicate", f"{t}: duplicate {key} at time_index {ti}")
        seen.add(key)
        _check_value(rep, t, r, f"{t} row {n} ({r['carrier']} stage {r['stage']} it {r['iteration']} {r['quantity']})")
        k = (t, "system", r["carrier"], r["quantity"])
        qs.add(k)
        _check_dict(rep, dic, k, r["unit"], "derived", used)
    return {"rows": n, "quantities": len(qs)}


def _check_value(rep, table, r, where):
    txt = r["value"]
    v = _float(txt)
    flag = r.get("flag", "")
    if v is None:
        rep.err("value", f"{where}: value {txt!r} is not a number")
        return
    if not canonical_value(txt):
        rep.err("value", f"{where}: value text {txt!r} is not the writer's canonical form ({repr(v)!r})")
    if flag and flag not in VALUE_FLAGS:
        rep.err("flag", f"{where}: unknown flag {flag!r}")
    if not math.isfinite(v) and not flag:
        rep.err("nan", f"{where}: non-finite value {txt!r} without a flag")
    if math.isfinite(v) and flag:
        rep.err("flag", f"{where}: finite value {txt!r} carries the flag {flag!r} (a flag names the reason of a "
                        "non-finite value)")


def _check_dict(rep, dic, k, unit, source, used):
    used.add(k)
    d = dic.get(k)
    if d is None:
        rep.err("dictionary", f"no dictionary entry for {k}")
        return
    if d["unit"] != unit:
        rep.err("unit", f"{k}: unit {unit!r} in the data, {d['unit']!r} in dictionary.csv")
    if source not in d["source_kind"].split("|"):
        rep.err("dictionary", f"{k}: source {source!r} not in the dictionary's source_kind {d['source_kind']!r}")


def _json_schema(mf, rep):
    try:
        import jsonschema
    except ImportError:
        rep.stats["json_schema"] = "skipped (jsonschema not installed)"
        return
    schema = json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))
    errs = sorted(jsonschema.Draft202012Validator(schema).iter_errors(mf), key=lambda e: list(e.path)) \
        if hasattr(jsonschema, "Draft202012Validator") else \
        sorted(jsonschema.Draft7Validator(schema).iter_errors(mf), key=lambda e: list(e.path))
    for e in errs:
        rep.err("json_schema", f"package.json {'/'.join(str(x) for x in e.path)}: {e.message}")
    rep.stats["json_schema"] = "checked"


def xlsx_sheet_plan(x: dict) -> list:
    """[(table, sheet name)] in workbook order as package.json xlsx.sheets declares it (README first)."""
    out = []
    for t in TABLE_ORDER:
        info = (x.get("sheets") or {}).get(t) or {}
        for name in info.get("sheets") or [t]:
            out.append((t, name))
    return out


def _check_xlsx(root, mf, rep, deep_xlsx=False):
    x = mf.get("xlsx")
    if not x:
        return
    p = root / x.get("path", "results.xlsx")
    if not p.is_file():
        rep.err("xlsx", f"{x.get('path')}: declared but missing")
        return
    from .writer import sha256_file
    if sha256_file(p) != x.get("sha256"):
        rep.err("xlsx", "results.xlsx: sha256 differs from package.json")
    from .xlsx import sheet_names, sheet_row_counts
    try:
        names = sheet_names(p)
        counts = sheet_row_counts(p)
    except Exception as exc:  # noqa: BLE001 - any read failure is a validation error
        rep.err("xlsx", f"results.xlsx does not open as a workbook: {type(exc).__name__}: {exc}")
        return
    plan = xlsx_sheet_plan(x)
    want = ["README"] + [name for _t, name in plan]
    if names != want:
        rep.err("xlsx", f"sheets {names} != {want}")
    complete = True
    for t, info in (x.get("sheets") or {}).items():
        sheet_list = info.get("sheets") or [t]
        got = sum(counts.get(s, 0) for s in sheet_list)
        if got != info.get("rows"):
            rep.err("xlsx", f"sheet(s) {sheet_list}: {got} rows, package.json says {info.get('rows')}")
        if info.get("subset"):
            complete = False
        elif info.get("rows") != mf["tables"][t]["rows"]:
            rep.err("xlsx", f"sheet {t}: declared complete but has {info.get('rows')} of {mf['tables'][t]['rows']} rows")
    if bool(x.get("complete")) != complete:
        rep.err("xlsx", f"xlsx.complete = {x.get('complete')} but the sheets say {complete}")
    if deep_xlsx and not rep.errors:
        from .xlsx import compare_with_csv
        for msg in compare_with_csv(root, mf):
            rep.err("xlsx", msg)
