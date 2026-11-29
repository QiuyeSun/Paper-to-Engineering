"""Streaming writer of an IES-Results v1 package (stdlib only).

Usage::

    w = PackageWriter(out_dir, run={"engine": "iescore", "engine_version": "0.4.0", "case_name": "IES134", ...})
    w.write_topology({"nodes": [...], "branches": [...], "devices": [...], "networks": [...]})
    w.add_meta("profile", "corrected")
    w.add_step(0, "2019-02-06T14:00", {"inputs": [...], "results_nodes": [...], ...})
    w.close(xlsx=True)

A long row passed to :meth:`PackageWriter.add_step` is a tuple
``(carrier, element_type, element_id, local_id, quantity, unit, value, source, flag)``; the writer adds run_id,
time_index and timestamp.  A ``convergence_history`` row is ``(carrier, stage, iteration, quantity, unit, value,
flag)``.  Topology rows are dicts keyed by the table's columns (run_id is added).  Values are written with
:func:`fmt_value` (shortest round-trip repr of the binary64 value, 'nan' / 'inf' / '-inf').

Steps are checked and formatted by :func:`encode_step`, a pure function of plain data: a worker process can encode its
step and the main process only appends the text (:meth:`PackageWriter.add_encoded`), so a long parallel series is not
limited by one formatting process.  A step is never split across two shards.

A failed step (``error=``) is recorded with its message (meta 'error', package.json time.failed_steps) and may hold any
subset of the rows; every other step must have the same elements per (table, element_type, carrier, quantity) as the
first good step (package.json 'coverage'; a deviation is recorded there as a gap and reported by the validator).
"""
from __future__ import annotations

import csv
import datetime as _dt
import gzip
import hashlib
import io
import json
import math
import os
import shutil
import tempfile
import uuid
from pathlib import Path

from . import __version__
from .dictionary import lookup, topology_column_rows
from .spec import (CARRIERS, CSV_ENCODING, CSV_NEWLINE, DEFAULT_SHARD_ROWS, DEVICE_RECORDS, FLOAT_FORMAT,
                   HISTORY_TABLE, LONG_TABLES, SCHEMA_ID, SCHEMA_NAME, SCHEMA_VERSION, SOURCES, STEP_TABLES,
                   SYSTEM_ELEMENT, TABLE_ORDER, TABLES, TOPOLOGY_TABLES, VALUE_FLAGS, XLSX_DEFAULT_MAX_PARTS,
                   XLSX_DEFAULT_MAX_ROWS, XLSX_MAX_ROWS)

UNFILTERED_TABLES = ("system", "convergence", HISTORY_TABLE)   # a declared quantity subset never drops these
VOLATILE_RUN_KEYS = {"created_utc", "command", "host", "label", "environment"}   # not part of the run key / run_id
MAX_GAPS_LISTED = 2000
GZIP_LEVEL = 6


class PackageError(ValueError):
    """A row or a call the writer refuses (the message names the table, the row and the rule)."""


def fmt_value(v) -> str:
    """Text of one value: integers as integers, floats as the shortest repr that reads back to the same binary64
    value, booleans as 1 / 0, None / NaN as 'nan', infinities as 'inf' / '-inf'.  numpy scalars are accepted."""
    if v is None:
        return "nan"
    if isinstance(v, str):
        return v
    tn = type(v).__name__
    if isinstance(v, bool) or tn in ("bool_", "bool"):          # numpy 1: bool_, numpy 2: bool
        return "1" if bool(v) else "0"
    if isinstance(v, int) or tn.startswith(("int", "uint")):
        return str(int(v))
    f = float(v)
    if math.isnan(f):
        return "nan"
    if math.isinf(f):
        return "inf" if f > 0 else "-inf"
    return repr(f)


def fmt_cell(v) -> str:
    """Text of a topology / meta cell: '' for None, fmt_value for numbers, str otherwise."""
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    return fmt_value(v)


def is_finite_text(s: str) -> bool:
    try:
        return math.isfinite(float(s))
    except ValueError:
        return False


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run_id_of(run_key: dict) -> str:
    """Deterministic run id: 'r-' + 12 hex of the sha256 of the canonical JSON of ``run_key``."""
    blob = json.dumps(run_key, sort_keys=True, ensure_ascii=False, default=str, separators=(",", ":"))
    return "r-" + hashlib.sha256(blob.encode("utf-8")).hexdigest()[:12]


def run_key_of(run: dict) -> dict:
    return {k: v for k, v in run.items() if k not in VOLATILE_RUN_KEYS}


def cov_key(et: str, carrier: str, quantity: str) -> str:
    return f"{et}|{carrier}|{quantity}"


def _ids_digest(ids) -> tuple:
    s = sorted(ids)
    return len(s), hashlib.sha1("\x1f".join(s).encode("utf-8")).hexdigest()[:16]


def subset_spec(quantities):
    """(names for every table, {(table, name)}) of a declared quantity subset, or None."""
    if not quantities:
        return None
    qs = sorted(set(quantities))
    return (frozenset(q for q in qs if ":" not in q), frozenset(tuple(q.split(":", 1)) for q in qs if ":" in q))


def _keep(spec, table, quantity) -> bool:
    if spec is None or table in UNFILTERED_TABLES:
        return True
    return quantity in spec[0] or (table, quantity) in spec[1]


def encode_step(run_id: str, time_index: int, timestamp: str, step: dict, *, subset=None, with_ids: bool = False) -> dict:
    """Check and format the rows of one step (pure; safe in a worker process).

    Returns {'ti', 'ts', 'tables': {table: (csv text, rows)}, 'seen': {(table, element_type, carrier, quantity):
    (unit, sources)}, 'cov': {table: {coverage key: (n elements, digest)}}, 'ids': {table: {coverage key: [element
    ids]}} or None}.  Raises :class:`PackageError` for a row that breaks a rule (codes, flags, units within the step,
    a duplicate (element_type, carrier, element_id, quantity) in one table)."""
    ti = int(time_index)
    ts = timestamp or ""
    tables, seen, cov, ids_out = {}, {}, {}, {}
    for table, rows in step.items():
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator=CSV_NEWLINE)
        n = 0
        dup = set()
        if table == HISTORY_TABLE:
            for r in rows:
                if len(r) != 7:
                    raise PackageError(f"{table}: a history row has 7 fields (carrier, stage, iteration, quantity, unit, "
                                       f"value, flag), got {r!r}")
                carrier, stage, it, q, unit, value, flag = r
                if carrier not in CARRIERS:
                    raise PackageError(f"{table}: carrier {carrier!r} not in {CARRIERS}: {r!r}")
                stage, it = int(stage), int(it)
                if stage < 0 or it < 0:
                    raise PackageError(f"{table}: stage and iteration are >= 0: {r!r}")
                k = (carrier, stage, it, q)
                if k in dup:
                    raise PackageError(f"{table}: duplicate (carrier, stage, iteration, quantity) {k} at time_index {ti}")
                dup.add(k)
                txt = fmt_value(value)
                flag = _check_flag(table, txt, flag, r)
                _seen(seen, (table, "system", carrier, q), unit, "derived")
                w.writerow([run_id, ti, ts, carrier, stage, it, q, unit, txt, flag])
                n += 1
            tables[table] = (buf.getvalue(), n)
            continue
        if table not in LONG_TABLES:
            raise PackageError(f"{table} is not a long table ({LONG_TABLES + [HISTORY_TABLE]})")
        allowed_et = TABLES[table]["element_types"]
        tab_ids = {}
        for r in rows:
            if len(r) != 9:
                raise PackageError(f"{table}: a long row has 9 fields (carrier, element_type, element_id, local_id, "
                                   f"quantity, unit, value, source, flag), got {r!r}")
            carrier, et, eid, lid, q, unit, value, source, flag = r
            if not _keep(subset, table, q):
                continue
            if carrier not in CARRIERS:
                raise PackageError(f"{table}: carrier {carrier!r} not in {CARRIERS}: {r!r}")
            if et not in allowed_et:
                raise PackageError(f"{table}: element_type {et!r} not allowed here ({allowed_et}): {r!r}")
            if et == "system" and eid != SYSTEM_ELEMENT:
                raise PackageError(f"{table}: element_type 'system' needs element_id {SYSTEM_ELEMENT!r}: {r!r}")
            if source not in SOURCES:
                raise PackageError(f"{table}: source {source!r} not in {SOURCES}: {r!r}")
            k = (et, carrier, eid, q)
            if k in dup:
                raise PackageError(f"{table}: duplicate (element_type, carrier, element_id, quantity) {k} at time_index {ti}")
            dup.add(k)
            txt = fmt_value(value)
            flag = _check_flag(table, txt, flag, r)
            _seen(seen, (table, et, carrier, q), unit, source)
            tab_ids.setdefault(cov_key(et, carrier, q), []).append(str(eid))
            w.writerow([run_id, ti, ts, carrier, et, eid, "" if lid is None else str(lid), q, unit, txt, source, flag])
            n += 1
        tables[table] = (buf.getvalue(), n)
        cov[table] = {k: _ids_digest(v) for k, v in tab_ids.items()}
        if with_ids:
            ids_out[table] = tab_ids
    return {"ti": ti, "ts": ts, "tables": tables, "seen": {k: (u, tuple(sorted(s))) for k, (u, s) in seen.items()},
            "cov": cov, "ids": ids_out if with_ids else None}


def _check_flag(table, txt, flag, r) -> str:
    flag = flag or ""
    if flag and flag not in VALUE_FLAGS:
        raise PackageError(f"{table}: unknown flag {flag!r}: {r!r}")
    finite = is_finite_text(txt)
    if not finite and not flag:
        raise PackageError(f"{table}: non-finite value without a flag: {r!r}")
    if finite and flag:
        raise PackageError(f"{table}: a finite value carries the flag {flag!r} (a flag names the reason of a "
                           f"non-finite value): {r!r}")
    return flag


def _seen(seen, k, unit, source):
    s = seen.get(k)
    if s is None:
        seen[k] = (unit, {source})
    else:
        if s[0] != unit:
            raise PackageError(f"{k[0]}: quantity {k[3]!r} ({k[1]}, {k[2]}) written with units {s[0]!r} and {unit!r}")
        s[1].add(source)


class _Sink:
    """One table written as a single CSV or as shards ``<table>/part-NNNNN.csv[.gz]`` (whole steps per shard)."""

    def __init__(self, root: Path, table: str, columns: list, shard_rows, compress: bool):
        self.root, self.table, self.columns = root, table, list(columns)
        self.shard_rows = shard_rows
        self.compress = compress
        self.parts = []                      # [(relative path, rows)]
        self.rows = 0
        self._fh = None
        self._raw = None
        self._part_rows = 0
        self.sharded = compress
        self._open(self._next_path())

    def _next_path(self) -> str:
        if not self.sharded:
            return f"{self.table}.csv"
        return f"{self.table}/part-{len(self.parts):05d}.csv" + (".gz" if self.compress else "")

    def _open(self, rel: str):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if rel.endswith(".gz"):
            raw = open(p, "wb")
            gz = gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=GZIP_LEVEL)  # reproducible
            self._raw = raw
            self._fh = io.TextIOWrapper(gz, encoding=CSV_ENCODING, newline="")
        else:
            self._raw = None
            self._fh = open(p, "w", encoding=CSV_ENCODING, newline="")
        buf = io.StringIO()
        csv.writer(buf, lineterminator=CSV_NEWLINE).writerow(self.columns)
        self._fh.write(buf.getvalue())
        self._rel = rel
        self._part_rows = 0

    def _close_part(self):
        self._fh.close()
        if self._raw is not None:
            self._raw.close()
        self.parts.append((self._rel, self._part_rows))

    def write_block(self, text: str, n: int):
        """Append the rows of one step (``n`` rows already formatted as CSV text)."""
        if n == 0:
            return
        if self.shard_rows and self._part_rows > 0 and self._part_rows + n > self.shard_rows:
            self._close_part()
            if not self.sharded:             # first overflow: the single file becomes part 0
                self.sharded = True
                old = self.parts.pop()
                new = f"{self.table}/part-00000.csv"
                (self.root / new).parent.mkdir(parents=True, exist_ok=True)
                os.replace(self.root / old[0], self.root / new)
                self.parts.append((new, old[1]))
            self._open(self._next_path())
        self._fh.write(text)
        self._part_rows += n
        self.rows += n

    def close(self):
        if self._fh is not None:
            self._close_part()
            self._fh = None


class PackageWriter:
    """Write one IES-Results v1 package.

    run              run description (engine, engine_version, case_name, case_identity, profile, adapter, label, ...);
                     ``run_id`` is computed from ``run_key`` (default: ``run`` without volatile keys) unless given
    overwrite        replace an existing package directory (only one that holds a package.json, never another dir);
                     the old package is moved aside first and restored if the new one cannot be put in place
    shard_rows       rows per shard of a long table (None: never shard); a table that outgrows it is split between
                     steps
    compress         write every long table as gzip shards
    quantities       declared subset: quantity names ('Vm') or 'table:quantity' kept in inputs and results_*;
                     system, convergence and convergence_history are always complete; None = everything
    extra_dictionary {(element_type, carrier, quantity) or (table, element_type, carrier, quantity): (unit, zh, en)}
                     for adapter-specific quantities
    adapter          {'name', 'fills', 'not_filled', 'empty_tables': {table: reason}, 'notes'}
    axis             a parameter axis {'name', 'unit', 'description'}: time.kind 'scenario', every step needs an
                     axis_value (the meta 'step' row's value)
    history          {'captured', 'method', 'carriers', ...}: the per-iteration capture record (package.json 'history')
    environment      the run environment record (default: :func:`iesresults.env.environment_record`)
    """

    def __init__(self, out_dir, run: dict, *, overwrite: bool = False, shard_rows=DEFAULT_SHARD_ROWS,
                 compress: bool = False, quantities=None, extra_dictionary: dict | None = None,
                 adapter: dict | None = None, run_key: dict | None = None, axis: dict | None = None,
                 history: dict | None = None, environment: dict | None = None, workers=None,
                 record_host: bool = False):
        # The package is written into a private new sibling directory and published at close(): a failed export
        # leaves no half-written package behind (abort() or a 'with' block removes the private directory).
        self.final = Path(out_dir)
        self.overwrite = bool(overwrite)
        self._check_target()
        self.final.parent.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix=f".{self.final.name}.partial-", dir=self.final.parent))
        self.run = dict(run)
        key = run_key if run_key is not None else run_key_of(self.run)
        self.run.setdefault("run_id", run_id_of(key))
        self.run_id = self.run["run_id"]
        if "environment" not in self.run:
            if environment is None:
                from .env import environment_record
                environment = environment_record(workers=workers, host=record_host)
            self.run["environment"] = environment
        self.shard_rows = shard_rows
        self.compress = compress
        self.subset = sorted(set(quantities)) if quantities else None
        self.subset_spec = subset_spec(quantities)
        self.extra = dict(extra_dictionary or {})
        self.adapter = dict(adapter or {})
        self.axis = dict(axis) if axis else None
        if self.axis is not None and not self.axis.get("name"):
            raise PackageError("axis needs a name")
        self.history_info = dict(history) if history else None
        self.publish_note = None             # set when an old package could not be removed after a replace
        self._sinks = {}
        self._seen = {}                      # (table, element_type, carrier, quantity) -> [unit, set(sources)]
        self._steps = []                     # [(time_index, timestamp, axis text, failed)]
        self._ts_seen = set()
        self._topology_written = False
        self._topo_sets = {"node": {}, "branch": {}}
        self._n_devices = 0
        self._closed = False
        self._meta_rows = []                 # run-level meta rows (small)
        self._cov_ref = None                 # {table: {key: (n, digest)}} of the first good step
        self._cov_ids = None                 # {table: {key: [ids]}}
        self._gaps, self._n_gaps = [], 0
        self._step_meta_path = self.root / ".step_meta.tmp"
        self._step_meta_fh = open(self._step_meta_path, "w", encoding="utf-8", newline="")
        self._step_meta_w = csv.writer(self._step_meta_fh, lineterminator=CSV_NEWLINE)
        for t in STEP_TABLES:
            self._sinks[t] = _Sink(self.root, t, TABLES[t]["columns"], shard_rows, compress)

    def _check_target(self):
        f = self.final
        if f.exists():
            if not f.is_dir():
                raise PackageError(f"{f} exists and is not a directory")
            if any(f.iterdir()):
                if not self.overwrite:
                    raise PackageError(f"{f} is not empty (pass overwrite=True / --overwrite to replace a package)")
                if not (f / "package.json").is_file():
                    raise PackageError(f"{f} is not empty and holds no package.json: refusing to overwrite it")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if not self._closed:
            self.abort()
        return False

    def abort(self):
        """Discard the package being written (removes only this writer's private directory)."""
        for s in self._sinks.values():
            try:
                s.close()
            except (OSError, ValueError):
                pass
        try:
            self._step_meta_fh.close()
        except (OSError, ValueError):
            pass
        self._closed = True
        if self.root.name.startswith(f".{self.final.name}.partial-") and self.root.is_dir():
            shutil.rmtree(self.root, ignore_errors=True)

    def _publish(self):
        """Move the finished package to its final directory.  Replacing a package is done by moving the old directory
        aside first: if that fails (e.g. a file of it is open in Excel on Windows) the old package stays intact and the
        new one is discarded; if the new one cannot be moved in, the old one is moved back."""
        self._check_target()
        backup = None
        if self.final.exists():
            if any(self.final.iterdir()):
                backup = self.final.parent / f".{self.final.name}.old-{uuid.uuid4().hex[:8]}"
                try:
                    os.replace(self.final, backup)
                except OSError as exc:
                    raise PackageError(f"cannot replace {self.final}: the old package could not be moved aside "
                                       f"({type(exc).__name__}: {exc}); it is unchanged and nothing was written") from None
            else:
                self.final.rmdir()
        try:
            os.replace(self.root, self.final)
        except OSError as exc:
            if backup is not None:
                os.replace(backup, self.final)
            raise PackageError(f"cannot move the new package into {self.final} ({type(exc).__name__}: {exc}); "
                               "the old package (if any) is unchanged") from None
        self.root = self.final
        if backup is not None:
            shutil.rmtree(backup, ignore_errors=True)
            if backup.exists():
                self.publish_note = (f"the replaced package was moved to {backup} but could not be deleted (a file of it "
                                     "is in use or protected); delete it when it is free")
        _apply_umask(self.final)

    # ------------------------------------------------------------------ meta and topology
    def add_meta(self, key: str, value, time_index=None, timestamp: str = ""):
        row = [self.run_id, "" if time_index is None else str(int(time_index)), timestamp or "", str(key),
               fmt_cell(value)]
        if time_index is None:
            self._meta_rows.append(row)
        else:
            self._step_meta_w.writerow(row)

    def write_topology(self, topo: dict):
        """Write nodes / branches / devices / networks (each a list of dicts keyed by the table's columns)."""
        if self._topology_written:
            raise PackageError("topology already written")
        self._topo_rows = {}
        for t in TOPOLOGY_TABLES:
            cols = TABLES[t]["columns"]
            rows = topo.get(t, [])
            path = self.root / f"{t}.csv"
            with open(path, "w", encoding=CSV_ENCODING, newline="") as fh:
                w = csv.writer(fh, lineterminator=CSV_NEWLINE)
                w.writerow(cols)
                for r in rows:
                    unknown = set(r) - set(cols)
                    if unknown:
                        raise PackageError(f"{t}: unknown columns {sorted(unknown)}")
                    r = dict(r, run_id=self.run_id)
                    self._check_topology_row(t, r)
                    w.writerow([fmt_cell(r.get(c)) for c in cols])
                    if t == "nodes":
                        self._topo_sets["node"].setdefault(r["carrier"], set()).add(str(r["element_id"]))
                    elif t == "branches":
                        self._topo_sets["branch"].setdefault(r["carrier"], set()).add(str(r["element_id"]))
                    elif t == "devices":
                        self._n_devices += 1
            self._topo_rows[t] = len(rows)
        self._topology_written = True

    def _check_topology_row(self, t, r):
        if t == "devices":
            if r.get("record") not in DEVICE_RECORDS:
                raise PackageError(f"devices: record must be one of {DEVICE_RECORDS}: {r}")
            if r["record"] == "parameter":
                if not r.get("carrier") or not r.get("quantity"):
                    raise PackageError(f"devices: a parameter row needs carrier and quantity: {r}")
                self._note("devices", "device", r["carrier"], r["quantity"], r.get("unit", ""), "input")
                _check_flag("devices", fmt_value(r.get("value")), r.get("flag", ""), r)
        elif t == "networks":
            self._note("networks", "network", r["carrier"], r["quantity"], r.get("unit", ""), r.get("source", "input"))
            _check_flag("networks", fmt_value(r.get("value")), r.get("flag", ""), r)

    def _note(self, table, et, carrier, quantity, unit, source):
        k = (table, et, carrier, quantity)
        s = self._seen.get(k)
        if s is None:
            self._seen[k] = [unit, {source}]
        else:
            if s[0] != unit:
                raise PackageError(f"{table}: quantity {quantity!r} ({et}, {carrier}) written with units {s[0]!r} and {unit!r}")
            s[1].add(source)

    # ------------------------------------------------------------------ time steps
    def add_step(self, time_index: int, timestamp: str, step: dict, *, error: str | None = None, axis_value=None):
        """Append the rows of one step (time_index strictly increasing).  ``error``: the step failed (its message is
        recorded; it may hold any subset of the rows).  ``axis_value``: the parameter value of the step (packages with
        an axis)."""
        if self._closed:
            raise PackageError("writer is closed")
        enc = encode_step(self.run_id, time_index, timestamp, step, subset=self.subset_spec,
                          with_ids=self._cov_ref is None and error is None)
        self.add_encoded(enc, error=error, axis_value=axis_value)

    def add_encoded(self, enc: dict, *, error: str | None = None, axis_value=None):
        """Append a step encoded by :func:`encode_step` (e.g. in a worker process) with this writer's run_id."""
        if self._closed:
            raise PackageError("writer is closed")
        ti, ts = enc["ti"], enc["ts"]
        if self._steps and ti <= self._steps[-1][0]:
            raise PackageError(f"time_index {ti} after {self._steps[-1][0]}: steps must be strictly increasing")
        if ti < 0:
            raise PackageError(f"time_index {ti} < 0")
        if self.axis is not None:
            if axis_value is None or not is_finite_text(fmt_value(axis_value)):
                raise PackageError(f"time_index {ti}: a package with the axis {self.axis['name']!r} needs a finite "
                                   f"axis_value per step, got {axis_value!r}")
            axis_txt = fmt_value(float(axis_value))
        else:
            if axis_value is not None:
                raise PackageError("axis_value given but the writer has no axis")
            axis_txt = ""
            if ts:
                if ts in self._ts_seen:
                    raise PackageError(f"time_index {ti}: timestamp {ts!r} already used by another step (one step per "
                                       "timestamp; a parameter sweep at one timestamp needs an axis)")
                self._ts_seen.add(ts)
        for k, (unit, sources) in enc["seen"].items():
            for src in sources:
                self._note(k[0], k[1], k[2], k[3], unit, src)
        for table, (text, n) in enc["tables"].items():
            if table not in self._sinks:
                raise PackageError(f"{table} is not a step table")
            self._sinks[table].write_block(text, n)
        failed = error is not None
        self._steps.append((ti, ts, axis_txt, failed))
        if failed:
            self.add_meta("error", " ".join(str(error).split()) or "failed", ti, ts)
        else:
            self._track_coverage(enc)

    def _track_coverage(self, enc):
        cov = enc["cov"]
        if self._cov_ref is None:
            if enc.get("ids") is None:
                raise PackageError("the first good step must be encoded with with_ids=True (coverage reference)")
            self._cov_ref = {t: dict(v) for t, v in cov.items()}
            self._cov_ids = enc["ids"]
            return
        for t in set(self._cov_ref) | set(cov):
            ref, got = self._cov_ref.get(t, {}), cov.get(t, {})
            for k in set(ref) | set(got):
                if ref.get(k) != got.get(k):
                    self._n_gaps += 1
                    if len(self._gaps) < MAX_GAPS_LISTED:
                        self._gaps.append({"time_index": enc["ti"], "table": t, "key": k,
                                           "rows": got.get(k, (0, ""))[0], "expected": ref.get(k, (0, ""))[0]})

    # ------------------------------------------------------------------ dictionary and manifest
    def _dictionary_rows(self) -> list:
        rows, missing, wrong = [], [], []
        order = {t: i for i, t in enumerate(TABLE_ORDER)}
        for (table, et, carrier, q), (unit, sources) in sorted(self._seen.items(),
                                                               key=lambda kv: (order[kv[0][0]],) + kv[0][1:]):
            ent = lookup(et, carrier, q, self.extra, table=table)
            if ent is None:
                missing.append(f"{table}:{et}:{carrier}:{q}")
                continue
            if ent[0] != unit:
                wrong.append(f"{table}:{et}:{carrier}:{q} written in {unit!r}, dictionary unit {ent[0]!r}")
                continue
            kinds = "|".join(s for s in SOURCES if s in sources)
            rows.append([table, et, carrier, q, unit, kinds, ent[1], ent[2]])
        if missing or wrong:
            raise PackageError("dictionary: " + "; ".join(
                ([f"no catalog entry for {', '.join(missing)}"] if missing else []) + wrong))
        rows += [list(r) for r in topology_column_rows()]
        return rows

    def close(self, xlsx: bool = False, xlsx_max_rows: int = XLSX_DEFAULT_MAX_ROWS,
              xlsx_max_parts: int = XLSX_DEFAULT_MAX_PARTS) -> Path:
        """Finish every table, write dictionary.csv, meta.csv, package.json (and results.xlsx); return package.json."""
        if self._closed:
            raise PackageError("writer already closed")
        try:
            return self._close(xlsx, xlsx_max_rows, xlsx_max_parts)
        except BaseException:
            self.abort()
            raise

    def _close(self, xlsx, xlsx_max_rows, xlsx_max_parts) -> Path:
        if not self._topology_written:
            self.write_topology({})
        for s in self._sinks.values():
            s.close()
        self._step_meta_fh.close()
        dict_rows = self._dictionary_rows()
        with open(self.root / "dictionary.csv", "w", encoding=CSV_ENCODING, newline="") as fh:
            w = csv.writer(fh, lineterminator=CSV_NEWLINE)
            w.writerow(TABLES["dictionary"]["columns"])
            w.writerows(dict_rows)
        self.created_utc = self.run.pop("created_utc", None) or \
            _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")      # package.json only (meta.csv stays
        #                                                                             byte-reproducible on one machine)
        steps = [[self.run_id, str(ti), ts, "step", ax] for ti, ts, ax, _f in self._steps]
        n_step_meta = 0
        with open(self.root / "meta.csv", "w", encoding=CSV_ENCODING, newline="") as fh:
            w = csv.writer(fh, lineterminator=CSV_NEWLINE)
            w.writerow(TABLES["meta"]["columns"])
            run_rows = [[self.run_id, "", "", f"run.{k}", meta_text(v)] for k, v in sorted(self.run.items())]
            w.writerows(run_rows + steps + self._meta_rows)
            with open(self._step_meta_path, "r", encoding="utf-8", newline="") as src:
                for line in src:
                    if line.strip():
                        fh.write(line)
                        n_step_meta += 1
        self._step_meta_path.unlink()
        counts = {"meta": len(run_rows) + len(steps) + len(self._meta_rows) + n_step_meta, "dictionary": len(dict_rows)}
        counts.update(getattr(self, "_topo_rows", {}))
        files = []
        for t in TABLE_ORDER:
            if t in self._sinks:
                for rel, n in self._sinks[t].parts:
                    files.append(self._entry(t, rel, n))
            else:
                files.append(self._entry(t, f"{t}.csv", counts.get(t, 0)))
        self.manifest = self._manifest(files)
        self._write_manifest()
        if xlsx:
            from .xlsx import package_to_xlsx
            package_to_xlsx(self.root, max_rows=xlsx_max_rows, max_parts=xlsx_max_parts)
        self._publish()
        self._closed = True
        return self.root / "package.json"

    def _entry(self, table, rel, rows) -> dict:
        p = self.root / rel
        return {"table": table, "path": rel, "rows": int(rows), "bytes": p.stat().st_size, "sha256": sha256_file(p),
                "compression": "gzip" if rel.endswith(".gz") else None}

    def _empty_reason(self, t):
        reasons = self.adapter.get("empty_tables") or {}
        if t in reasons:
            return reasons[t]
        if t == HISTORY_TABLE:
            if self.history_info and self.history_info.get("captured"):
                return "per-iteration history requested but no solver call recorded an iteration"
            return "per-iteration history not requested (iesresults export --history)"
        if self.subset is not None and t in ("inputs", "results_nodes", "results_branches", "results_devices"):
            return f"declared quantity subset {self.subset}"
        if t == "results_devices" and self._n_devices == 0:
            return "the case has no devices"
        if not self._steps:
            return "no step"
        if all(f for _ti, _ts, _ax, f in self._steps):
            return "every step failed"
        return None

    def _coverage(self) -> dict:
        tables = {}
        for t, keys in (self._cov_ids or {}).items():
            out = {}
            for k, ids in keys.items():
                et, carrier, _q = k.split("|", 2)
                if et == "system":
                    out[k] = "system"
                elif et in ("node", "branch") and set(ids) == self._topo_sets[et].get(carrier, set()) and \
                        len(ids) == len(set(ids)):
                    out[k] = "all"
                else:
                    out[k] = list(ids)
            tables[t] = out
        return {"basis": "the elements of each (element_type, carrier, quantity) at the first good step; every good "
                         "step has exactly these ('all' = every topology element of that carrier and element type)",
                "tables": tables, "gaps": self._gaps, "n_gaps": self._n_gaps}

    def _manifest(self, files) -> dict:
        tables = {}
        for t in TABLE_ORDER:
            fs = [f for f in files if f["table"] == t]
            info = {"kind": TABLES[t]["kind"], "rows": sum(f["rows"] for f in fs), "files": [f["path"] for f in fs],
                    "columns": TABLES[t]["columns"]}
            if t in STEP_TABLES and info["rows"] == 0:
                reason = self._empty_reason(t)
                if reason is None:
                    raise PackageError(f"table {t} is empty and the adapter declares no reason (adapter['empty_tables'])")
                info["empty_reason"] = reason
            tables[t] = info
        n = len(self._steps)
        kind = "scenario" if self.axis is not None else ("single" if n <= 1 else "series")

        def point(s):
            d = {"time_index": s[0], "timestamp": s[1]}
            if self.axis is not None:
                d["axis_value"] = float(s[2])
            return d
        time = {"kind": kind, "n_steps": n, "first": point(self._steps[0]) if n else None,
                "last": point(self._steps[-1]) if n else None, "steps_in": "meta.csv (key 'step')",
                "failed_steps": [s[0] for s in self._steps if s[3]]}
        if n <= 10000:
            time["time_index"] = [s[0] for s in self._steps]
            time["timestamps"] = [s[1] for s in self._steps]
        if self.axis is not None:
            ax = {"name": self.axis["name"], "unit": self.axis.get("unit", "-"),
                  "description": self.axis.get("description", ""), "steps_in": "meta.csv 'step' rows, column value"}
            if n <= 10000:
                ax["values"] = [float(s[2]) for s in self._steps]
            time["axis"] = ax
        history = dict(self.history_info) if self.history_info else {"captured": False}
        history["rows"] = sum(f["rows"] for f in files if f["table"] == HISTORY_TABLE)
        return {"schema": SCHEMA_ID, "schema_name": SCHEMA_NAME, "schema_version": SCHEMA_VERSION,
                "generator": {"name": "iesresults", "version": __version__}, "created_utc": self.created_utc,
                "run": dict(self.run), "time": time,
                "encoding": {"csv": CSV_ENCODING, "newline": "CRLF", "float_format": FLOAT_FORMAT,
                             "missing_value": "nan with a non-empty 'flag' column",
                             "note": "UTF-8 with BOM: Excel on Windows shows the Chinese text; read in Python with "
                                     "encoding='utf-8-sig' (accepts files with and without the BOM)"},
                "limits": {"xlsx_max_rows_per_sheet": XLSX_MAX_ROWS, "shard_rows": self.shard_rows,
                           "compressed_shards": bool(self.compress)},
                "subset": None if self.subset is None else {
                    "quantities": self.subset, "applies_to": ["inputs", "results_nodes", "results_branches",
                                                              "results_devices"],
                    "complete_tables": list(UNFILTERED_TABLES)},
                "adapter": self.adapter, "coverage": self._coverage(), "history": history,
                "tables": tables, "files": files, "xlsx": None}

    def _write_manifest(self):
        write_manifest(self.root, self.manifest)


def meta_text(v) -> str:
    """meta.csv text of a run field (dicts / lists as canonical JSON)."""
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False, sort_keys=True)
    return fmt_cell(v)


def _apply_umask(path: Path):
    """Give the published package directory the permissions of a normal new directory (mkdtemp creates it 0700, so
    other users of a shared server could not read it)."""
    if os.name != "posix":
        return
    try:
        mask = os.umask(0)
        os.umask(mask)
        os.chmod(path, 0o777 & ~mask)
    except OSError:
        pass


def write_manifest(root, manifest: dict) -> Path:
    """package.json as UTF-8 with LF line ends on every platform."""
    p = Path(root) / "package.json"
    p.write_bytes((json.dumps(manifest, indent=1, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8"))
    return p
