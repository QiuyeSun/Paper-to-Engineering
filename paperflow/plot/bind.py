"""Bind a figure spec to IES-Results packages: every value a template draws is read here, through
:mod:`iesresults.reader`, and nowhere else.

For each series the binder resolves the concept through the mapping (carrier, alternatives, declared unit
conversion, sign convention), selects elements by topology ids / route / role / kind and steps by index, reads the
rows, and records every query (package, table, carrier, element type, quantity, unit, elements, steps, rows).  Each
table file it reads is first checked against its sha256 in package.json.  Anything the figure needs and the package
lacks raises :class:`MissingQuantity` before a single line is drawn; values flagged undefined (stagnant, pruned,
not_converged, ...) raise as well unless the caller allows flagged values (then they are gaps, recorded).  Values
flagged ``not_applicable`` (e.g. a residual at iteration 0) are skipped and recorded.  Every row read is checked at
row level: a blank or non-finite value needs a flag, a flagged value must be non-finite, and the row's unit must be the
dictionary's (else :class:`PackageProblem`, never a silent gap).  The element references of the figure's drawn text
("Source 1", "N19") must be element ids of the packages (:func:`confirm_drawn_text`); shared axes must have identical
categories / units.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
from datetime import datetime
from pathlib import Path, PurePosixPath

from iesresults.reader import PackageReadError, read_package

from .errors import BindingError, MissingQuantity, PackageProblem
from .mapping import AXIS_CONCEPTS, default_mapping
from .spec import TIME_AXES, drawn_references, reference_confirmed

TOPO_TABLES = ("nodes", "branches", "devices")
DIGEST_VERSION = 1          # version of the canonical form of the plotted data (BoundPanel.canon); bump on any change


class UnconfirmedText(BindingError):
    """Drawn text names an element (``Source 1``, ``N19``, ``pipe 500``) that is not in the packages' topology: a
    figure's text may name element ids, never carry numbers."""


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ----------------------------------------------------------------------------------------------- package access
class PackageAccess:
    """Read access to one package with hash checks, row indexes and a record of every table file read."""

    def __init__(self, name: str, path):
        self.name, self.path = name, Path(path)
        try:
            self.pkg = read_package(self.path)
        except PackageReadError as exc:
            raise PackageProblem(f"package {name!r}: {exc}") from None
        self.package_json_sha256 = sha256_file(self.path / "package.json")
        self.manifest = self.pkg.manifest
        self.files = {f["path"]: f for f in self.manifest.get("files", [])}
        self.tables_read = {}
        self._rows, self._index = {}, {}
        self._dict = None
        self._steps = None

    @property
    def run_id(self) -> str:
        return self.pkg.run_id

    def _verify(self, table: str):
        if table in self.tables_read:
            return
        entries = [f for f in self.manifest.get("files", []) if f.get("table") == table]
        rec = []
        for f in entries:
            fp = self.path / Path(*f["path"].split("/"))
            if not fp.is_file():
                raise PackageProblem(f"package {self.name!r}: {f['path']} is missing")
            h = sha256_file(fp)
            if h != f.get("sha256"):
                raise PackageProblem(f"package {self.name!r}: {f['path']} differs from its sha256 in package.json "
                                     "(file changed after packaging)")
            rec.append({"path": f["path"], "sha256": h, "bytes": fp.stat().st_size, "rows": int(f.get("rows", 0))})
        self.tables_read[table] = rec

    def rows(self, table: str) -> list:
        if table not in self._rows:
            self._verify(table)
            try:
                self._rows[table] = list(self.pkg.iter_rows(table))
            except (OSError, ValueError, KeyError) as exc:
                raise PackageProblem(f"package {self.name!r}: table {table} unreadable ({exc})") from None
        return self._rows[table]

    def index(self, table: str) -> dict:
        """{(carrier, element_type, quantity): [rows]} (history: element_type 'system')."""
        if table not in self._index:
            ix = {}
            for r in self.rows(table):
                ix.setdefault((r["carrier"], r.get("element_type", "system"), r["quantity"]), []).append(r)
            self._index[table] = ix
        return self._index[table]

    def _dictionary(self) -> dict:
        if self._dict is None:
            self._dict = {(r["table"], r["element_type"], r["carrier"], r["quantity"]):
                          (r["unit"], r.get("description_en") or "") for r in self.rows("dictionary")}
        return self._dict

    def dictionary_unit(self, table, et, carrier, quantity):
        ent = self._dictionary().get((table, et, carrier, quantity))
        return None if ent is None else ent[0]

    def dictionary_text(self, table, et, carrier, quantity):
        """The package's own English description of a quantity (dictionary table), None when not recorded."""
        ent = self._dictionary().get((table, et, carrier, quantity))
        return None if ent is None else ent[1]

    def term_meaning_ok(self, term: dict, et: str, carrier: str) -> bool:
        """A mapping term that names an adapter is a quantity of that adapter's own dictionary: it applies to this
        package only when the package's dictionary describes the quantity with the term's phrase (two adapters may
        give one quantity name different meanings, e.g. coupling_mismatch of barry-liu2016 and of s9-repro).  A core
        catalog term (no adapter) always applies."""
        if "adapter" not in term:
            return True
        text = self.dictionary_text(term["table"], et, carrier, term["quantity"])
        return text is not None and term["phrase"].lower() in text.lower()

    def holds_term(self, term: dict, et: str, carrier: str) -> bool:
        """The package records the term's quantity in the term's unit, with the term's meaning (term_meaning_ok)."""
        return (self.dictionary_unit(term["table"], et, carrier, term["quantity"]) == term["unit"]
                and self.term_meaning_ok(term, et, carrier))

    def steps(self) -> list:
        if self._steps is None:
            self.rows("meta")
            self._steps = self.pkg.steps()
        return self._steps

    def topology(self, table: str) -> list:
        return self.rows(table)

    def axis(self):
        return self.pkg.axis()

    def element_ids(self) -> set:
        """Every topology element id, and each ':' / '+' part of an id, case-folded without spaces, '_' and '-'."""
        out = set()
        for t in TOPO_TABLES:
            for r in self.topology(t):
                eid = r.get("element_id") or ""
                for part in [eid] + re.split(r"[:+]", eid):
                    if part:
                        out.add(re.sub(r"[\s_\-]", "", part.casefold()))
        return out

    def record(self, base_dir=None) -> dict:
        """The package's record in a sidecar.  ``path`` is POSIX and relative to ``base_dir`` (the sidecar's directory)
        when given and possible ('path_base': 'sidecar_dir'), else absolute."""
        path, base = Path(os.path.abspath(self.path)), "absolute"
        if base_dir is not None:
            try:
                path, base = PurePosixPath(Path(os.path.relpath(path, os.path.abspath(base_dir))).as_posix()), "sidecar_dir"
            except ValueError:            # another drive (Windows)
                pass
        return {"path": path.as_posix(), "path_base": base, "package_json_sha256": self.package_json_sha256,
                "run_id": self.run_id,
                "schema_version": self.manifest.get("schema_version"), "adapter": (self.manifest.get("adapter") or
                                                                                   {}).get("name"),
                "tables_read": {t: self.tables_read[t] for t in sorted(self.tables_read)}}


def check_row(pk, table: str, r: dict, unit: str):
    """Row-level checks of a value row before it is bound (iesresults validate's value rules): a blank / non-finite
    value needs a flag, a flag names the reason of a non-finite value, and the row's unit is the dictionary's."""
    v, flag = r["value"], r.get("flag", "")
    where = (f"package {pk.name!r}: {table} {r.get('carrier')} {r.get('quantity')} of {r.get('element_id', 'system')!r} "
             f"at step {r.get('time_index')}" + (f" (stage {r['stage']}, iteration {r['iteration']})" if "iteration" in r
                                                  else ""))
    if not math.isfinite(v) and not flag:
        raise PackageProblem(f"{where}: the value is blank or not a finite number and carries no flag (invalid row; "
                             "python -m iesresults validate)")
    if math.isfinite(v) and flag:
        raise PackageProblem(f"{where}: finite value with the flag {flag!r} (a flag names the reason of a non-finite "
                             "value; invalid row)")
    if r.get("unit") != unit:
        raise PackageProblem(f"{where}: unit {r.get('unit')!r} in the row, {unit!r} in the dictionary")


# ----------------------------------------------------------------------------------------------- bound data
class Track:
    """One drawn line / bar group: x values, y values, the (element, step) behind each point."""

    def __init__(self, key=None):
        self.key = key
        self.x, self.y, self.elements, self.steps = [], [], [], []

    def add(self, x, y, element, step):
        self.x.append(x)
        self.y.append(y)
        self.elements.append(element)
        self.steps.append(step)

    def canon(self) -> dict:
        return {"key": self.key, "x": [_canon_value(v) for v in self.x], "y": [_canon_value(v) for v in self.y],
                "elements": self.elements, "steps": self.steps}


def _canon_value(v):
    """Text form of a plotted value for the data digest: repr of a float (exact), ISO text of a datetime."""
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, datetime):
        return v.isoformat()
    return v


class BoundSeries:
    def __init__(self, spec, concept, carrier, unit, label, axis):
        self.spec, self.concept, self.carrier, self.unit, self.label, self.axis = spec, concept, carrier, unit, label, axis
        self.tracks = []
        self.skipped = []          # [(element, step, flag)] skipped (not_applicable) or gaps (allowed flags)
        self.categories = None     # category ids (category axes)

    def canon(self) -> dict:
        return {"concept": self.concept, "carrier": self.carrier, "unit": self.unit, "axis": self.axis,
                "categories": None if self.categories is None else [_canon_value(c) for c in self.categories],
                "tracks": [t.canon() for t in self.tracks],
                "skipped": [list(s) for s in self.skipped]}


class BoundPanel:
    def __init__(self, spec, chart_type):
        self.spec, self.chart_type = spec, chart_type
        self.series = []
        self.x_kind = None          # 'category' | 'numeric' | 'datetime'
        self.categories = None      # [(position, label id)]
        self.x_unit = None
        self.x_label_default = None
        self.y_units = {}

    def canon(self) -> dict:
        return {"chart_type": self.chart_type, "x_kind": self.x_kind,
                "categories": None if self.categories is None else [[_canon_value(p), _canon_value(c)]
                                                                     for p, c in self.categories],
                "x_unit": self.x_unit, "y_units": self.y_units, "series": [s.canon() for s in self.series]}


def data_digest(panels: list) -> str:
    txt = json.dumps([p.canon() for p in panels], sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(txt.encode("ascii")).hexdigest()


# ----------------------------------------------------------------------------------------------- binder
class Binder:
    def __init__(self, accesses: dict, mapping=None, allow_flagged: bool = False):
        self.acc = accesses
        self.m = mapping or default_mapping()
        self.allow_flagged = bool(allow_flagged)
        self.queries = []

    # -------------------------------------------------------------- helpers
    def package(self, name):
        name = name or "main"
        if name not in self.acc:
            raise MissingQuantity(f"the figure needs package {name!r}, which was not given (render --package "
                                  f"{name}=DIR); given: {sorted(self.acc)}")
        return self.acc[name]

    def _steps(self, pk, steps_spec, default):
        steps = pk.steps()
        good = [s for s in steps if not s["failed"]]
        st = steps_spec or {}
        if "time_index" in st:
            by = {s["time_index"]: s for s in steps}
            out = []
            for ti in st["time_index"]:
                if ti not in by:
                    raise MissingQuantity(f"package {pk.name!r} has no step {ti} (steps 0..{len(steps) - 1})")
                if by[ti]["failed"]:
                    raise MissingQuantity(f"package {pk.name!r}: step {ti} is a failed step (no results)")
                out.append(by[ti])
            return out
        which = st.get("which", default)
        if not good:
            raise MissingQuantity(f"package {pk.name!r} has no good step")
        if which == "all":
            if len(good) != len(steps):
                bad = [s["time_index"] for s in steps if s["failed"]]
                raise MissingQuantity(f"package {pk.name!r}: steps {bad[:10]} failed; select steps explicitly")
            return good
        if which == "first":
            return [good[0]]
        if which == "last":
            return [good[-1]]
        if len(steps) != 1:
            raise BindingError(f"package {pk.name!r} has {len(steps)} steps: the series must choose (steps.which "
                               "first / last / all, or steps.time_index)")
        return good

    def _topology_ids(self, pk, et, carrier):
        if et == "node":
            return [r["element_id"] for r in pk.topology("nodes") if r["carrier"] == carrier]
        if et == "branch":
            return [r["element_id"] for r in pk.topology("branches") if r["carrier"] == carrier]
        if et == "device":
            seen, out = set(), []
            for r in pk.topology("devices"):
                if r["element_id"] not in seen:
                    seen.add(r["element_id"])
                    out.append(r["element_id"])
            return out
        return ["system"]

    def _elements(self, pk, et, carrier, sel):
        """(ordered element ids, route info or None)."""
        if et == "system":
            return ["system"], None
        sel = sel or {}
        known = self._topology_ids(pk, et, carrier)
        kset = set(known)
        if "ids" in sel:
            missing = [i for i in sel["ids"] if i not in kset]
            if missing:
                raise MissingQuantity(f"package {pk.name!r} has no {carrier} {et} {missing[:10]} (topology ids: "
                                      f"{known[:12]}{' ...' if len(known) > 12 else ''})")
            return list(sel["ids"]), None
        if sel.get("all"):
            if not known:
                raise MissingQuantity(f"package {pk.name!r} has no {carrier} {et} (selection 'all')")
            return known, None
        if "role" in sel:
            if et != "node":
                raise BindingError("role selects nodes")
            ids = [r["element_id"] for r in pk.topology("nodes") if r["carrier"] == carrier and r["role"] == sel["role"]]
            if not ids:
                raise MissingQuantity(f"package {pk.name!r}: no {carrier} node with role {sel['role']!r}")
            return ids, None
        if "kind" in sel:
            table = {"node": "nodes", "branch": "branches", "device": "devices"}[et]
            ids, seen = [], set()
            for r in pk.topology(table):
                if table != "devices" and r["carrier"] != carrier:
                    continue
                if r["kind"] == sel["kind"] and r["element_id"] not in seen:
                    seen.add(r["element_id"])
                    ids.append(r["element_id"])
            if not ids:
                raise MissingQuantity(f"package {pk.name!r}: no {et} of kind {sel['kind']!r}")
            return ids, None
        if "route" in sel:
            nodes = {r["element_id"] for r in pk.topology("nodes") if r["carrier"] == carrier}
            missing = [n for n in sel["route"] if n not in nodes]
            if missing:
                raise MissingQuantity(f"package {pk.name!r}: route nodes {missing[:10]} are not {carrier} nodes")
            if et == "node":
                return list(sel["route"]), {"nodes": list(sel["route"])}
            pairs = {}
            for r in pk.topology("branches"):
                if r["carrier"] != carrier:
                    continue
                pairs.setdefault(frozenset((r["from_element_id"], r["to_element_id"])), []).append(r)
            br, orient = [], []
            for a, b in zip(sel["route"][:-1], sel["route"][1:]):
                cand = pairs.get(frozenset((a, b)), [])
                if len(cand) != 1:
                    raise MissingQuantity(f"package {pk.name!r}: route step {a}->{b} matches {len(cand)} {carrier} "
                                          "branches (exactly one needed)")
                o = 1 if (cand[0]["from_element_id"], cand[0]["to_element_id"]) == (a, b) else -1
                eid = cand[0]["element_id"]
                if eid in br and orient[br.index(eid)] != o:
                    raise BindingError(f"route runs through branch {eid!r} in both directions: split the route")
                br.append(eid)
                orient.append(o)
            return br, {"nodes": list(sel["route"]), "orientation": orient}
        raise BindingError(f"selection {sel} selects nothing")

    # -------------------------------------------------------------- values
    def fetch(self, pk, cid, carrier, elements, steps):
        """{(element, time_index): (value, flag)} in the unit of the chosen alternative, plus that unit per element
        and the alternative index per element.  Raises MissingQuantity naming what is absent."""
        c = self.m.concept(cid)
        et = c["element_type"]
        alts = self.m.alternatives(cid, carrier)
        uniq = list(dict.fromkeys(elements))
        tis = [s["time_index"] for s in steps]
        if not uniq or not tis:
            raise MissingQuantity(f"package {pk.name!r}: concept {cid!r} ({carrier}) selects no element or no step")
        per_element = c["resolve"] == "per_element"
        got = {}
        unit_of, alt_of, diff_of = {}, {}, {}
        missing_msgs = []
        remaining = set(uniq)
        for ai, alt in enumerate(alts):
            if not remaining:
                break
            terms_vals = []
            ok_elems = set(remaining)
            for ti_, t in enumerate(alt["terms"]):
                table, q, unit = t["table"], t["quantity"], t["unit"]
                et_row = et
                du = pk.dictionary_unit(table, et_row, carrier, q)
                if du is None:
                    missing_msgs.append(f"{table}:{carrier}:{q} not in the package")
                    ok_elems = set()
                    break
                if not pk.term_meaning_ok(t, et_row, carrier):
                    missing_msgs.append(f"{table}:{carrier}:{q} has another meaning in this package (the term of "
                                        f"adapter {t['adapter']!r} needs {t['phrase']!r} in its dictionary text)")
                    ok_elems = set()
                    break
                if du != unit:
                    raise PackageProblem(f"package {pk.name!r}: {table} {carrier} {q} is in {du!r}; the mapping expects "
                                         f"{unit!r}")
                rows = pk.index(table).get((carrier, et_row, q), [])
                want_ti = set(tis)
                vals = {}
                for r in rows:
                    if r["time_index"] in want_ti and r["element_id"] in remaining:
                        check_row(pk, table, r, unit)
                        vals[(r["element_id"], r["time_index"])] = (r["value"], r["flag"])
                have = {e for e in remaining if all((e, ti) in vals for ti in tis)}
                ok_elems &= have
                n_rows = sum(1 for k in vals if k[0] in remaining)
                self.queries.append({"package": pk.name, "table": table, "carrier": carrier, "element_type": et_row,
                                     "quantity": q, "unit": unit, "elements": "system" if et == "system" else
                                     sorted(remaining), "time_index": tis, "rows": n_rows, "concept": cid,
                                     "alternative": ai, "term": ti_})
                terms_vals.append(vals)
                if not have:
                    lack = sorted(remaining - have)
                    missing_msgs.append(f"{table}:{carrier}:{q} lacks {lack[:8]}{' ...' if len(lack) > 8 else ''}")
            if not ok_elems:
                continue
            if not per_element and ok_elems != remaining:
                lack = sorted(remaining - ok_elems)
                missing_msgs.append(f"alternative {ai} lacks {lack[:8]}")
                continue
            for e in ok_elems:
                for ti in tis:
                    parts = [tv[(e, ti)] for tv in terms_vals]
                    flag = next((f for v, f in parts if f), "")
                    if flag:
                        v = float("nan")
                    else:
                        v = alt["sign"] * math.fsum(v for v, _f in parts) if alt["combine"] == "sum" else \
                            alt["sign"] * parts[0][0]
                    got[(e, ti)] = (v, flag)
                unit_of[e] = alt["terms"][0]["unit"]
                diff_of[e] = bool(alt["terms"][0].get("difference"))
                alt_of[e] = ai
            remaining -= ok_elems
        if remaining:
            lack = sorted(remaining)
            raise MissingQuantity(f"package {pk.name!r} lacks concept {cid!r} ({carrier}) for "
                                  f"{lack[:10]}{' ...' if len(lack) > 10 else ''} at steps {tis[:5]}: "
                                  + "; ".join(dict.fromkeys(missing_msgs)))
        self._diff_of = diff_of
        return got, unit_of, alt_of

    def _convert(self, v, frm, to, difference=False):
        f, o = self.m.conversion(frm, to, difference)
        return v * f + o

    def _flag_policy(self, bs, e, ti, flag, history=False):
        """True: keep the point as a gap (NaN); False: skip it.  Raises MissingQuantity for an undefined value.
        A per-iteration value flagged not_applicable (e.g. a residual at iteration 0, the starting point) is skipped."""
        if history and flag == "not_applicable":
            bs.skipped.append((e, ti, flag, "skipped"))
            return False
        if self.allow_flagged:
            bs.skipped.append((e, ti, flag, "gap"))
            return True
        raise MissingQuantity(f"{bs.concept} ({bs.carrier}) of {e!r} at step {ti} is undefined (flag {flag!r}); the "
                              "figure would be partial (render --allow-flagged draws it as a gap)")

    def series_values(self, s, axis_unit, default_steps):
        """(BoundSeries, element order, route info, {(element, ti): value in axis unit}, steps, package access)."""
        cid = s["concept"]
        carrier = self.m.pick_carrier(cid, s.get("carrier"))
        c = self.m.concept(cid)
        pk = self.package(s.get("package"))
        steps = self._steps(pk, s.get("steps"), default_steps)
        elements, route = self._elements(pk, c["element_type"], carrier, s.get("selection"))
        got, unit_of, _alt = self.fetch(pk, cid, carrier, elements, steps)
        diff_of = self._diff_of
        unit = axis_unit or self.m.native_unit(cid, carrier)
        sign = (s.get("transform") or {}).get("sign", "as_stored")
        label = s.get("legend_label") or (c["label_en"] + (f" ({sign})" if sign in ("negated", "magnitude") else ""))
        bs = BoundSeries(s, cid, carrier, unit, label, s.get("axis", "y"))
        orient = {}
        if route and "orientation" in route:
            orient = {e: o for e, o in zip(elements, route["orientation"])}
        vals = {}
        for (e, ti), (v, flag) in got.items():
            if flag:
                vals[(e, ti)] = (float("nan"), flag)
                continue
            v = self._convert(v, unit_of[e], unit, diff_of.get(e, False))
            if sign == "negated":
                v = -v
            elif sign == "magnitude":
                v = abs(v)
            elif sign == "along_route":
                v = v * orient.get(e, 1)
            vals[(e, ti)] = (v, "")
        return bs, elements, route, vals, steps, pk

    def reduce(self, s, elements, vals, steps):
        op = s.get("reduce", "none")
        if op == "none":
            return elements, vals
        out = {}
        for st in steps:
            ti = st["time_index"]
            xs = [vals[(e, ti)][0] for e in dict.fromkeys(elements)]
            if any(math.isnan(x) for x in xs):
                out[("reduce:" + op, ti)] = (float("nan"), "nonfinite")
                continue
            r = {"sum": math.fsum(xs), "min": min(xs), "max": max(xs), "mean": math.fsum(xs) / len(xs)}[op]
            out[("reduce:" + op, ti)] = (r, "")
        return ["reduce:" + op], out

    # -------------------------------------------------------------- history
    def _history_alternative(self, pk, cid, carrier, steps) -> tuple:
        """(alternative index, alternative, its term, its rows) of a per-iteration concept: the first alternative
        ('first_complete' over the selected steps) whose quantity the package records with the term's meaning
        (PackageAccess.term_meaning_ok) and with iterations at every selected step.  Raises MissingQuantity naming
        what each alternative lacks, PackageProblem when the package records a quantity in another unit."""
        alts = self.m.alternatives(cid, carrier)
        tis = [st["time_index"] for st in steps]
        lacks = []
        for ai, alt in enumerate(alts):
            t = alt["terms"][0]
            du = pk.dictionary_unit(t["table"], "system", carrier, t["quantity"])
            if du is None:
                lacks.append(f"{t['quantity']!r} not recorded")
                continue
            if not pk.term_meaning_ok(t, "system", carrier):
                lacks.append(f"{t['quantity']!r} has another meaning here (the term of adapter {t['adapter']!r} needs "
                             f"{t['phrase']!r})")
                continue
            if du != t["unit"]:
                raise PackageProblem(f"package {pk.name!r}: convergence_history {carrier} {t['quantity']} is in "
                                     f"{du!r}; the mapping expects {t['unit']!r}")
            rows = pk.index(t["table"]).get((carrier, "system", t["quantity"]), [])
            have = {r["time_index"] for r in rows}
            gone = [ti for ti in tis if ti not in have]
            if gone:
                lacks.append(f"{t['quantity']!r} has no iterations at steps {gone[:5]}")
                continue
            return ai, alt, t, rows
        hist = (pk.manifest.get("history") or {})
        why = (pk.manifest.get("tables", {}).get("convergence_history") or {}).get("empty_reason")
        raise MissingQuantity(f"package {pk.name!r} has no per-iteration {cid!r} ({carrier}) in convergence_history "
                              f"(history captured: {hist.get('captured')}; {why or '; '.join(lacks)})")

    def history_series(self, s, axis_unit):
        cid = s["concept"]
        carrier = self.m.pick_carrier(cid, s.get("carrier"))
        c = self.m.concept(cid)
        pk = self.package(s.get("package"))
        steps = self._steps(pk, s.get("steps"), "only")
        ai, alt, t, rows = self._history_alternative(pk, cid, carrier, steps)
        diff = bool(t.get("difference"))
        unit = axis_unit or t["unit"]
        bs = BoundSeries(s, cid, carrier, unit, s.get("legend_label") or c["label_en"], s.get("axis", "y"))
        stage_mode = (s.get("history") or {}).get("stage", "concat")
        for st in steps:
            ti = st["time_index"]
            rs = sorted((r for r in rows if r["time_index"] == ti), key=lambda r: (r["stage"], r["iteration"]))
            for r in rs:
                check_row(pk, "convergence_history", r, t["unit"])
            self.queries.append({"package": pk.name, "table": "convergence_history", "carrier": carrier,
                                 "element_type": "system", "quantity": t["quantity"], "unit": t["unit"],
                                 "elements": "system", "time_index": [ti], "rows": len(rs), "concept": cid,
                                 "alternative": ai, "term": 0, "stage": stage_mode})
            if not rs:
                raise MissingQuantity(f"package {pk.name!r}: no {t['quantity']!r} ({carrier}) iterations at step {ti}")
            stages = sorted({r["stage"] for r in rs})
            if stage_mode == "first":
                rs = [r for r in rs if r["stage"] == stages[0]]
            elif stage_mode == "last":
                rs = [r for r in rs if r["stage"] == stages[-1]]
            tr = Track(key=None if len(steps) == 1 else f"step {ti}")
            for k, r in enumerate(rs):
                x = r["iteration"] if stage_mode != "concat" else k
                if r["flag"]:
                    if not self._flag_policy(bs, f"stage{r['stage']}:it{r['iteration']}", ti, r["flag"], history=True):
                        continue
                    tr.add(x, float("nan"), "system", ti)
                    continue
                tr.add(x, self._convert(r["value"], t["unit"], unit, diff), "system", ti)
            if alt["sign"] == -1:
                tr.y = [-v for v in tr.y]
            if not tr.x:
                raise MissingQuantity(f"package {pk.name!r}: every {t['quantity']!r} iteration at step {ti} is undefined")
            bs.tracks.append(tr)
        return bs

    # -------------------------------------------------------------- x values of steps
    def step_x(self, pk, steps, xc, x_unit):
        if xc == "time_index":
            return {s["time_index"]: s["time_index"] for s in steps}, "numeric", None
        if xc == "time":
            out = {}
            for s in steps:
                if not s["timestamp"]:
                    raise MissingQuantity(f"package {pk.name!r}: step {s['time_index']} has no timestamp (use x "
                                          "time_index)")
                try:
                    out[s["time_index"]] = datetime.fromisoformat(s["timestamp"].replace("Z", "+00:00"))
                except ValueError:
                    raise PackageProblem(f"package {pk.name!r}: timestamp {s['timestamp']!r} is not ISO 8601") from None
            return out, "datetime", None
        if xc == "scenario_parameter":
            ax = pk.axis()
            if not ax:
                raise MissingQuantity(f"package {pk.name!r} has no parameter axis (time.kind 'scenario')")
            unit = ax.get("unit", "-")
            to = x_unit or unit
            if unit not in self.m.units:
                if to != unit:
                    raise PackageProblem(f"package {pk.name!r}: axis unit {unit!r} has no declared conversion")
                return {s["time_index"]: s["axis_value"] for s in steps}, "numeric", unit
            return {s["time_index"]: self._convert(s["axis_value"], unit, to) for s in steps}, "numeric", to
        raise BindingError(f"x concept {xc!r} is not a step axis")


# ----------------------------------------------------------------------------------------------- panels
def bind_panel(binder: Binder, fig: dict, pan: dict) -> BoundPanel:
    m = binder.m
    ct = pan.get("chart_type") or fig["chart_type"]
    bp = BoundPanel(pan, ct)
    x = pan.get("x", {})
    xc = x.get("concept")
    series = pan["series"]
    y_unit = (pan.get("y") or {}).get("unit")
    y2_unit = (pan.get("y2") or {}).get("unit")
    z_unit = (pan.get("z") or {}).get("unit")

    def axis_unit(s):
        if ct == "heatmap":
            return z_unit
        return y2_unit if s.get("axis") == "y2" else y_unit

    def default_steps():
        return "all" if (xc in TIME_AXES) else "only"

    # ---------------------------------------------------------------- per-iteration
    if xc == "iteration":
        bp.x_kind = "numeric"
        bp.x_label_default = "Iteration"
        for s in series:
            bs = binder.history_series(s, axis_unit(s))
            bp.series.append(bs)
        _units(bp)
        return bp
    # ---------------------------------------------------------------- parity
    if ct == "parity":
        bp.x_kind = "numeric"
        for s in series:
            bs, elements, _r, vals, steps, pk = binder.series_values(s, y_unit, "only")
            ref = dict(s, package=s["reference_package"])
            rbs, relements, _r2, rvals, rsteps, rpk = binder.series_values(ref, x.get("unit") or y_unit, "only")
            _kind, ykey, rkey = _join_keys(pk, steps, rpk, rsteps)
            tr = Track()
            rmap = {}
            for (e, ti), v in rvals.items():
                k = (e, rkey[ti])
                if k in rmap:
                    raise BindingError(f"parity: reference package {rpk.name!r} has two values for {k}")
                rmap[k] = v
            for e in dict.fromkeys(elements):
                for st in steps:
                    k = (e, ykey[st["time_index"]])
                    if k not in rmap:
                        raise MissingQuantity(f"parity: reference package {rpk.name!r} lacks {e!r} at step "
                                              f"{st['time_index']}")
                    yv, yf = vals[(e, st["time_index"])]
                    xv, xf = rmap[k]
                    if yf or xf:
                        if not binder._flag_policy(bs, e, st["time_index"], yf or xf):
                            continue
                        tr.add(float("nan"), float("nan"), e, st["time_index"])
                        continue
                    tr.add(xv, yv, e, st["time_index"])
            bs.tracks.append(tr)
            bp.series.append(bs)
        bp.x_unit = x.get("unit") or (bp.series[0].unit if bp.series else None)
        _units(bp)
        return bp
    # ---------------------------------------------------------------- quantity on x (scatter, line vs quantity)
    if m.is_quantity(xc):
        bp.x_kind = "numeric"
        for s in series:
            bs, elements, _r, vals, steps, pk = binder.series_values(s, axis_unit(s), "all")
            xs_spec = dict(s, concept=xc, transform=None, axis="y")
            xs_spec.pop("transform", None)
            xbs, xel, _r2, xvals, xsteps, _pk = binder.series_values(xs_spec, x.get("unit"), "all")
            bp.x_unit = xbs.unit
            x_is_system = m.concept(xc)["element_type"] == "system"
            per_element = ct != "scatter"
            tracks = {}
            for e in dict.fromkeys(elements):
                for st in steps:
                    ti = st["time_index"]
                    xk = ("system", ti) if x_is_system else (e, ti)
                    if xk not in xvals:
                        raise MissingQuantity(f"x concept {xc!r} lacks {xk}")
                    yv, yf = vals[(e, ti)]
                    xv, xf = xvals[xk]
                    tr = tracks.setdefault(e if per_element else None, Track(e if per_element and len(elements) > 1
                                                                             else None))
                    if yf or xf:
                        if binder._flag_policy(bs, e, ti, yf or xf):
                            tr.add(float("nan"), float("nan"), e, ti)
                        continue
                    tr.add(xv, yv, e, ti)
            bs.tracks = list(tracks.values())
            bp.series.append(bs)
        _units(bp)
        return bp
    # ---------------------------------------------------------------- time-like x
    if xc in TIME_AXES:
        for s in series:
            bs, elements, _r, vals, steps, pk = binder.series_values(s, axis_unit(s), default_steps())
            elements, vals = binder.reduce(s, elements, vals, steps)
            xmap, kind, xu = binder.step_x(pk, steps, xc, x.get("unit"))
            bp.x_kind = kind if ct not in ("bar", "grouped_bar", "stacked_bar", "box", "heatmap") else "category"
            bp.x_unit = xu
            uniq = list(dict.fromkeys(elements))
            if ct == "box":
                tr = Track()
                for st in steps:
                    ti = st["time_index"]
                    for e in uniq:
                        v, f = vals[(e, ti)]
                        if f and not binder._flag_policy(bs, e, ti, f):
                            continue
                        tr.add(xmap[ti], v, e, ti)
                bs.tracks.append(tr)
            else:
                if ct in ("bar", "grouped_bar", "stacked_bar") and len(uniq) != 1:
                    raise BindingError(f"a {ct} over steps draws one value per step: select one element or reduce "
                                       f"(series {bs.label!r} selects {len(uniq)})")
                for e in uniq:
                    tr = Track(None if len(uniq) == 1 else e)
                    for st in steps:
                        ti = st["time_index"]
                        v, f = vals[(e, ti)]
                        if f and not binder._flag_policy(bs, e, ti, f):
                            continue
                        tr.add(xmap[ti], v, e, ti)
                    bs.tracks.append(tr)
            bs.categories = [xmap[st["time_index"]] for st in steps] if bp.x_kind == "category" else None
            bp.series.append(bs)
        if bp.x_kind == "category":
            cats = bp.series[0].categories
            for bs in bp.series[1:]:
                if bs.categories != cats:
                    raise MissingQuantity("series of a category axis over steps cover different steps")
            bp.categories = [(i, _cat_label(c)) for i, c in enumerate(cats)]
        _units(bp)
        return bp
    # ---------------------------------------------------------------- category x: element / route / series
    if xc == "series":
        bp.x_kind = "category"
        cats = []
        groups = []                      # grouped / stacked bars: series of one group share a category
        for i, s in enumerate(series):
            bs, elements, _r, vals, steps, pk = binder.series_values(s, axis_unit(s), "only")
            elements, vals = binder.reduce(s, elements, vals, steps)
            g = s.get("group")
            if g is not None:
                if g not in groups:
                    groups.append(g)
                    cats.append((len(groups) - 1, g))
                pos = groups.index(g)
            else:
                pos = i
                cats.append((i, bs.label))
            tr = Track()
            for e in dict.fromkeys(elements):
                for st in steps:
                    ti = st["time_index"]
                    v, f = vals[(e, ti)]
                    if f and not binder._flag_policy(bs, e, ti, f):
                        continue
                    tr.add(pos, v, e, ti)
            if ct != "box" and len(tr.y) != 1:
                raise BindingError(f"a bar per series needs one value; series {bs.label!r} has {len(tr.y)} (reduce, or "
                                   "select one element and one step)")
            bs.tracks.append(tr)
            bp.series.append(bs)
        bp.categories = cats
        _units(bp)
        return bp
    if xc in ("element", "route_position"):
        bp.x_kind = "category"
        node_pos, branch_pos = None, None
        order = None
        for s in series:
            bs, elements, route, vals, steps, pk = binder.series_values(s, axis_unit(s), "only")
            if len(steps) != 1:
                raise BindingError(f"x {xc!r} draws one step: series {bs.label!r} selects {len(steps)} steps "
                                   "(steps.which first / last or one time_index)")
            et = m.concept(s["concept"])["element_type"]
            if xc == "route_position":
                nodes = route["nodes"]
                if et == "node":
                    positions = [float(k) for k in range(len(nodes))]
                    node_pos = list(zip(positions, nodes))
                else:
                    positions = [k + 0.5 for k in range(len(nodes) - 1)]
                    branch_pos = list(zip(positions, elements))
            else:
                if order is None:
                    order = list(elements)
                elif list(elements) != order:
                    if set(elements) != set(order):
                        raise MissingQuantity(f"series {bs.label!r} covers elements {elements[:6]}, the first series "
                                              f"{order[:6]}: a category axis needs the same elements")
                positions = [float(order.index(e)) for e in elements]
            tr = Track()
            ti = steps[0]["time_index"]
            for pos, e in zip(positions, elements):
                v, f = vals[(e, ti)]
                if f and not binder._flag_policy(bs, e, ti, f):
                    continue
                tr.add(pos, v, e, ti)
            bs.tracks.append(tr)
            bs.categories = list(elements)
            bp.series.append(bs)
        if xc == "route_position":
            bp.categories = node_pos if node_pos is not None else branch_pos
        else:
            bp.categories = [(float(i), e) for i, e in enumerate(order)]
        _units(bp)
        return bp
    raise BindingError(f"x concept {xc!r} with chart type {ct}")


def _cat_label(c):
    if isinstance(c, datetime):
        return c.isoformat()
    if isinstance(c, float):
        return repr(c)
    return str(c)


def _join_keys(pk, steps, rpk, rsteps):
    """(kind, {time_index: key} of the y steps, {time_index: key} of the reference steps) for a parity plot.  Join on
    the timestamp when every selected step of both packages has one and they are unique within each package; else on
    the parameter value when both are parameter ramps over the same axis (name and unit); else on time_index.  A key
    that repeats within one package raises BindingError (it would pair the wrong steps)."""
    def ts_unique(st):
        ts = [s["timestamp"] for s in st]
        return all(ts) and len(set(ts)) == len(ts)
    if ts_unique(steps) and ts_unique(rsteps):
        kind, f = "timestamp", (lambda s: s["timestamp"])
    else:
        ax, rax = pk.axis(), rpk.axis()
        if ax and rax:
            if (ax.get("name"), ax.get("unit")) != (rax.get("name"), rax.get("unit")):
                raise BindingError(f"parity: packages {pk.name!r} and {rpk.name!r} ramp different parameters "
                                   f"({ax.get('name')} [{ax.get('unit')}] vs {rax.get('name')} [{rax.get('unit')}])")
            kind, f = "axis_value", (lambda s: s["axis_value"])
        elif ax or rax:
            raise BindingError(f"parity: one of {pk.name!r} / {rpk.name!r} is a parameter ramp and the other is not, "
                               "and their timestamps do not identify the steps")
        else:
            kind, f = "time_index", (lambda s: s["time_index"])
    out = []
    for name, st in ((pk.name, steps), (rpk.name, rsteps)):
        keys = [f(s) for s in st]
        if len(set(keys)) != len(keys):
            raise BindingError(f"parity: package {name!r} has repeated {kind} values among the selected steps; the "
                               "steps cannot be paired")
        out.append({s["time_index"]: f(s) for s in st})
    return kind, out[0], out[1]


def _units(bp: BoundPanel):
    for bs in bp.series:
        bp.y_units.setdefault(bs.axis, bs.unit)


def bind_figure(fig: dict, accesses: dict, mapping=None, allow_flagged: bool = False):
    """([BoundPanel], Binder) of one figure; raises MissingQuantity / BindingError / PackageProblem before drawing."""
    b = Binder(accesses, mapping, allow_flagged)
    for pk in accesses.values():               # the topology and step tables are part of every figure's inputs
        pk.steps()
    panels = [bind_panel(b, fig, pan) for pan in fig["panels"]]
    for i, bp in enumerate(panels):                 # never an empty panel or an empty series
        if not bp.series:
            raise MissingQuantity(f"panel {i}: nothing to draw")
        for bs in bp.series:
            if not any(t.y for t in bs.tracks) or all(math.isnan(v) for t in bs.tracks for v in t.y):
                raise MissingQuantity(f"panel {i}: series {bs.label!r} ({bs.concept}) has no defined value to draw")
    for pk in accesses.values():
        for t in ("nodes", "branches", "devices", "dictionary"):
            pk.rows(t)
    check_shared_axes(fig, panels)
    confirm_drawn_text(fig, accesses)
    return panels, b


def check_shared_axes(fig: dict, panels: list):
    """layout.shared_x / shared_y over bound panels: identical categories (a shared tick locator and formatter would
    put one panel's labels under another panel's values) and identical axis units."""
    lay = fig.get("layout") or {}
    if len(panels) < 2:
        return
    if lay.get("shared_x"):
        kinds = {bp.x_kind for bp in panels}
        if len(kinds) != 1:
            raise BindingError(f"shared_x over panels with different kinds of x axis {sorted(map(str, kinds))}")
        if panels[0].x_kind == "category":
            cats = [[(_canon_value(p), _canon_value(c)) for p, c in (bp.categories or [])] for bp in panels]
            if any(c != cats[0] for c in cats[1:]):
                raise BindingError("shared_x: the panels' categories differ (a shared axis would label one panel's "
                                   "values with another panel's elements); set layout.shared_x false")
        if len({bp.x_unit for bp in panels}) != 1:
            raise BindingError("shared_x: the panels' x units differ")
    if lay.get("shared_y"):
        units = {bp.y_units.get("y") for bp in panels}
        if len(units) != 1:
            raise BindingError(f"shared_y: the panels' y units differ {sorted(map(str, units))}")


def confirm_drawn_text(fig: dict, accesses: dict):
    """Every element reference of the figure's drawn text ("Source 1", "pipes 6 and 24", "N19", "vii") must be an
    element id of the packages; otherwise the text may carry a number (``pipe 500``, ``P810``): UnconfirmedText."""
    refs = drawn_references(fig)
    if not refs:
        return
    ids = set()
    for pk in accesses.values():
        ids |= pk.element_ids()
    for path, text, rr in refs:
        bad = [(k, i) for k, i in rr if not reference_confirmed((k, i), ids)]
        if bad:
            names = ", ".join((k + " " if k else "") + i for k, i in bad)
            raise UnconfirmedText(f"{path}: drawn text {text!r} names {names}, which is not an element of the packages "
                                  f"{sorted(accesses)}: figure text may name element ids, never carry numbers")


def axis_concepts() -> tuple:
    return AXIS_CONCEPTS
