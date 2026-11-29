"""Reader of IES-Results v1 packages (stdlib only; pandas optional for :meth:`Package.frame`).

    pkg = read_package("runs/abc1_pkg")
    v = pkg.require("results_nodes", "Vm", carrier="electric")          # rows; MissingQuantity if none
    xs = [r["element_id"] for r in v]; ys = [r["value"] for r in v]

CSV files are read with encoding 'utf-8-sig', so files written with or without a byte-order mark both read cleanly;
gzip shards are read transparently.  Long-table rows come back as dicts with ``time_index`` (int) and ``value``
(float, NaN for 'nan'); every other cell stays text.
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import math
from pathlib import Path

from .spec import HISTORY_TABLE, STEP_TABLES, SCHEMA_ID, SUPPORTED_MAJOR, TABLES

TOPOLOGY_NUMERIC = {"number", "is_slack", "base_kV", "Vmax_pu", "Vmin_pu", "Gs_MW", "Bs_Mvar", "in_service", "length_m",
                    "diameter_mm", "roughness_mm", "U_W_m2K", "K_fixed_Pa_s2_kg2", "r_pu", "x_pu", "b_pu", "rate_a_MVA",
                    "tap_ratio", "shift_deg", "value", "rate_ref_MVA"}


class PackageReadError(ValueError):
    """The directory is not a readable IES-Results package."""


class MissingQuantity(LookupError):
    """A quantity a caller requires is not in the package (plotting scripts must fail loudly, never guess)."""


def open_text(path: Path):
    """Text handle of a package CSV (plain or .gz), BOM-tolerant."""
    if str(path).endswith(".gz"):
        return io.TextIOWrapper(gzip.open(path, "rb"), encoding="utf-8-sig", newline="")
    return open(path, "r", encoding="utf-8-sig", newline="")


def to_float(s: str) -> float:
    try:
        return float(s)
    except (TypeError, ValueError):
        return math.nan


class Package:
    def __init__(self, path):
        self.path = Path(path)
        mf = self.path / "package.json"
        if not mf.is_file():
            raise PackageReadError(f"{self.path}: no package.json (not an IES-Results package)")
        try:
            self.manifest = json.loads(mf.read_text(encoding="utf-8-sig"))
        except ValueError as exc:
            raise PackageReadError(f"{mf}: not valid JSON ({exc})") from None
        sid = self.manifest.get("schema")
        ver = str(self.manifest.get("schema_version", ""))
        if sid != SCHEMA_ID or not ver.split(".")[0].isdigit() or int(ver.split(".")[0]) != SUPPORTED_MAJOR:
            raise PackageReadError(f"{mf}: schema {sid!r} version {ver!r} is not {SCHEMA_ID} {SUPPORTED_MAJOR}.x")
        self._cache = {}

    # ------------------------------------------------------------------ manifest
    @property
    def run(self) -> dict:
        return self.manifest.get("run", {})

    @property
    def run_id(self) -> str:
        return self.run.get("run_id", "")

    @property
    def n_steps(self) -> int:
        return int(self.manifest.get("time", {}).get("n_steps", 0))

    def files(self, table: str) -> list:
        t = self.manifest.get("tables", {}).get(table)
        if t is None:
            raise PackageReadError(f"table {table!r} not listed in package.json")
        return [self.path / Path(*p.split("/")) for p in t["files"]]

    # ------------------------------------------------------------------ rows
    def iter_rows(self, table: str, typed: bool = True):
        long = table in STEP_TABLES
        for f in self.files(table):
            with open_text(f) as fh:
                rd = csv.reader(fh)
                header = next(rd, None)
                if header is None:
                    continue
                for rec in rd:
                    row = dict(zip(header, rec))
                    if typed:
                        if long:
                            row["time_index"] = int(row["time_index"])
                            row["value"] = to_float(row["value"])
                            if table == HISTORY_TABLE:
                                row["stage"] = int(row["stage"])
                                row["iteration"] = int(row["iteration"])
                        elif table in ("nodes", "branches", "devices", "networks"):
                            for k in TOPOLOGY_NUMERIC & row.keys():
                                if row[k] != "":
                                    row[k] = to_float(row[k])
                    yield row

    def rows(self, table: str, **match) -> list:
        """All rows of ``table`` whose columns equal the given values (e.g. carrier='heat', quantity='Ts')."""
        out = []
        for r in self.iter_rows(table):
            if all(r.get(k) == v for k, v in match.items()):
                out.append(r)
        return out

    def require(self, table: str, quantity: str, **match) -> list:
        """Rows of ``quantity`` in ``table`` (filtered by ``match``); raises :class:`MissingQuantity` when there is none,
        naming what the package holds instead."""
        rows = self.rows(table, quantity=quantity, **match)
        if not rows:
            have = sorted({(r.get("carrier", ""), r.get("quantity", "")) for r in self.iter_rows(table)})
            subset = self.manifest.get("subset")
            hint = f"; the package declares a quantity subset {subset['quantities']}" if subset else ""
            raise MissingQuantity(f"{self.path.name}: no {quantity!r} rows in {table} matching {match}{hint}; "
                                  f"present (carrier, quantity): {have[:40]}{' ...' if len(have) > 40 else ''}")
        return rows

    def topology(self, table: str) -> list:
        if table not in ("nodes", "branches", "devices", "networks"):
            raise ValueError(f"{table} is not a topology table")
        return list(self.iter_rows(table))

    def dictionary(self) -> dict:
        """{(table, element_type, carrier, quantity): row}."""
        return {(r["table"], r["element_type"], r["carrier"], r["quantity"]): r for r in self.iter_rows("dictionary")}

    def meta(self) -> dict:
        """Run-level meta (rows without time_index) as {key: value}."""
        return {r["key"]: r["value"] for r in self.iter_rows("meta") if r["time_index"] == ""}

    def steps(self) -> list:
        """[{'time_index', 'timestamp', 'axis_value' (None without a parameter axis), 'failed'}] in step order."""
        failed = set((self.manifest.get("time") or {}).get("failed_steps") or [])
        axis = (self.manifest.get("time") or {}).get("axis")
        out = []
        for r in self.iter_rows("meta"):
            if r["key"] == "step":
                ti = int(r["time_index"])
                out.append({"time_index": ti, "timestamp": r["timestamp"],
                            "axis_value": to_float(r["value"]) if axis else None, "failed": ti in failed})
        return out

    def axis(self) -> dict | None:
        """The parameter axis of a scenario package ({'name', 'unit', 'description', ...}) or None."""
        return (self.manifest.get("time") or {}).get("axis")

    def frame(self, table: str):
        """pandas DataFrame of a table (needs pandas); 'value' and 'time_index' numeric for long tables."""
        import pandas as pd
        parts = []
        for f in self.files(table):
            comp = "gzip" if str(f).endswith(".gz") else None
            parts.append(pd.read_csv(f, encoding="utf-8-sig", compression=comp, dtype=str, keep_default_na=False))
        df = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=TABLES[table]["columns"])
        if table in STEP_TABLES:
            df["time_index"] = df["time_index"].astype(int)
            df["value"] = pd.to_numeric(df["value"], errors="coerce")
        return df


def read_package(path) -> Package:
    return Package(path)
