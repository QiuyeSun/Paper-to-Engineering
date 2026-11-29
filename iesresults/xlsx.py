"""results.xlsx: the package tables as worksheets, written with the standard library only (zipfile + XML).

The locked server environments need no extra package.  The workbook is a minimal Office Open XML spreadsheet
(inline strings, one style for the header row) that Excel, LibreOffice and openpyxl open.  Byte-reproducible: fixed
zip timestamps, no document properties with dates.

Size limit: Excel holds 1,048,576 rows per sheet (header included).  A long table with more rows than ``max_rows``
(default :data:`iesresults.spec.XLSX_DEFAULT_MAX_ROWS`) is split over several sheets ``<table>_1``, ``<table>_2``, ...
(at most ``max_parts``, default :data:`iesresults.spec.XLSX_DEFAULT_MAX_PARTS`); a table larger than that is written as
a declared subset (the rows of the first time step) or, if even that does not fit, left out.  package.json
``xlsx.sheets`` records rows, sheet names and subset per table and ``xlsx.complete`` whether every table is complete.
With the defaults (300,000 rows x 4 sheets) a series stays complete in Excel up to 1,200,000 rows per table, e.g.
about 600 steps (6 days at 15 min) of an IES134 CFG package (results_branches: 1,980 rows per step).  The CSV files are always complete and are the canonical data;
Excel displays 15 significant digits of a number, the CSV holds the full precision.
"""
from __future__ import annotations

import itertools
import json
import re
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from .reader import read_package
from .spec import STEP_TABLES, TABLE_ORDER, TABLES, XLSX_DEFAULT_MAX_PARTS, XLSX_DEFAULT_MAX_ROWS, XLSX_MAX_ROWS

NUMERIC_COLUMNS = {"time_index", "value", "number", "is_slack", "base_kV", "Vmax_pu", "Vmin_pu", "Gs_MW", "Bs_Mvar",
                   "in_service", "length_m", "diameter_mm", "roughness_mm", "U_W_m2K", "K_fixed_Pa_s2_kg2", "r_pu",
                   "x_pu", "b_pu", "rate_a_MVA", "rate_ref_MVA", "tap_ratio", "shift_deg", "from_local_id", "to_local_id",
                   "node_local_id", "stage", "iteration"}
_NUM_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
_BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")
_ZDATE = (1980, 1, 1, 0, 0, 0)

CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>
{sheets}</Types>"""
ROOT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>"""
STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>
<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>
<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>"""


def col_letter(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _cell(ref: str, text: str, numeric: bool, style: int = 0) -> str:
    st = f' s="{style}"' if style else ""
    if numeric and _NUM_RE.match(text):
        return f'<c r="{ref}"{st}><v>{text}</v></c>'
    if text == "":
        return ""
    t = escape(_BAD_XML.sub("�", text))
    sp = ' xml:space="preserve"' if text != text.strip() else ""
    return f'<c r="{ref}"{st} t="inlineStr"><is><t{sp}>{t}</t></is></c>'


class XlsxWriter:
    """Minimal streaming workbook writer: add_sheet(name, header, rows_iterable) then close()."""

    def __init__(self, path):
        self.path = Path(path)
        self.zf = zipfile.ZipFile(self.path, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True)
        self.sheets = []

    def _info(self, name):
        zi = zipfile.ZipInfo(name, date_time=_ZDATE)
        zi.compress_type = zipfile.ZIP_DEFLATED
        zi.external_attr = 0o644 << 16
        return zi

    def add_sheet(self, name: str, header: list, rows, numeric_cols=()) -> int:
        if len(name) > 31 or re.search(r"[\[\]:*?/\\]", name):
            raise ValueError(f"invalid sheet name {name!r}")
        idx = len(self.sheets) + 1
        numeric = [h in numeric_cols for h in header]
        n = 0
        with self.zf.open(self._info(f"xl/worksheets/sheet{idx}.xml"), "w", force_zip64=True) as fh:
            fh.write(b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                     b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                     b'<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" '
                     b'state="frozen"/></sheetView></sheetViews><sheetData>')
            letters = [col_letter(j) for j in range(len(header))]
            fh.write(('<row r="1">' + "".join(_cell(f"{letters[j]}1", str(h), False, 1) for j, h in enumerate(header))
                      + "</row>").encode("utf-8"))
            buf = []
            for rec in rows:
                n += 1
                r = n + 1
                if r > XLSX_MAX_ROWS + 1:
                    raise ValueError(f"sheet {name}: more than {XLSX_MAX_ROWS} data rows")
                buf.append(f'<row r="{r}">' + "".join(_cell(f"{letters[j]}{r}", rec[j] if j < len(rec) else "", numeric[j])
                                                      for j in range(len(header))) + "</row>")
                if len(buf) >= 2000:
                    fh.write("".join(buf).encode("utf-8"))
                    buf = []
            if buf:
                fh.write("".join(buf).encode("utf-8"))
            fh.write(b"</sheetData></worksheet>")
        self.sheets.append(name)
        return n

    def close(self):
        ct = "".join(f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" ContentType="application/'
                     f'vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>\n' for i in range(len(self.sheets)))
        wb = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<workbook xmlns="http://schemas.openxmlformats.org/'
              'spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
              '<sheets>' + "".join(f'<sheet name="{escape(s)}" sheetId="{i + 1}" r:id="rId{i + 1}"/>'
                                   for i, s in enumerate(self.sheets)) + "</sheets></workbook>")
        rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/'
                'package/2006/relationships">' + "".join(
                    f'<Relationship Id="rId{i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                    f'worksheet" Target="worksheets/sheet{i + 1}.xml"/>' for i in range(len(self.sheets)))
                + f'<Relationship Id="rId{len(self.sheets) + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                  'relationships/styles" Target="styles.xml"/></Relationships>')
        for name, data in (("[Content_Types].xml", CONTENT_TYPES.format(sheets=ct)), ("_rels/.rels", ROOT_RELS),
                           ("xl/workbook.xml", wb), ("xl/_rels/workbook.xml.rels", rels), ("xl/styles.xml", STYLES)):
            self.zf.writestr(self._info(name), data.encode("utf-8"))
        self.zf.close()


def sheet_names(path) -> list:
    """Sheet names of an xlsx file (stdlib; for the validator)."""
    with zipfile.ZipFile(path) as zf:
        wb = zf.read("xl/workbook.xml").decode("utf-8")
    return [re.sub("&amp;", "&", m) for m in re.findall(r'<sheet name="([^"]*)"', wb)]


def sheet_row_counts(path) -> dict:
    """{sheet name: data rows (header excluded)} by counting <row> elements (stdlib, streaming)."""
    names = sheet_names(path)
    out = {}
    with zipfile.ZipFile(path) as zf:
        for i, name in enumerate(names):
            n, tail = 0, b""
            with zf.open(f"xl/worksheets/sheet{i + 1}.xml") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    data = tail + chunk
                    n += data.count(b"<row ")
                    tail = data[-4:]             # 4 bytes cannot hold a whole '<row ' (no double count)
            out[name] = max(n - 1, 0)
    return out


def package_to_xlsx(pkg_dir, max_rows: int = XLSX_DEFAULT_MAX_ROWS, max_parts: int = XLSX_DEFAULT_MAX_PARTS) -> dict:
    """Write <pkg>/results.xlsx from the package's CSV tables and record it in package.json; returns the xlsx entry.

    A table with at most ``max_rows`` rows is one sheet; a larger table is split over ``<table>_1``, ``<table>_2``,
    ... (at most ``max_parts`` sheets of ``max_rows`` rows); a table larger than that holds only its first time step
    (or is left out if even that does not fit).  package.json xlsx.sheets declares rows, sheet names and subset."""
    from .writer import sha256_file, write_manifest
    pkg = read_package(pkg_dir)
    max_rows = max(1, min(int(max_rows), XLSX_MAX_ROWS))
    max_parts = max(1, int(max_parts))
    tables = pkg.manifest["tables"]
    plan, notes = {}, []
    first = (pkg.manifest.get("time") or {}).get("first") or {}
    t0 = str(first.get("time_index", 0))
    for t in TABLE_ORDER:
        n = tables[t]["rows"]
        if n <= max_rows:
            plan[t] = ("all", n, [t])
        elif n <= max_rows * max_parts:
            k = -(-n // max_rows)
            plan[t] = ("split", n, [f"{t}_{i + 1}" for i in range(k)])
        elif t in STEP_TABLES:
            n0 = sum(1 for r in pkg.iter_rows(t, typed=False) if r["time_index"] == t0)
            plan[t] = ("first_step", n0, [t]) if n0 <= max_rows else ("omitted", 0, [t])
        else:
            plan[t] = ("omitted", 0, [t])
    path = Path(pkg_dir) / "results.xlsx"
    tmp = path.with_suffix(".xlsx.part")
    xw = XlsxWriter(tmp)
    readme = [["IES-Results v1", pkg.manifest.get("schema_version", "")], ["run_id", pkg.run_id],
              ["说明 (zh)", "本工作簿是结果包的表格视图；完整、全精度数据以同目录 CSV 为准（Excel 只显示 15 位有效数字）。"
                          "超过单表行数上限的长表分成多个工作表（表名_1、表名_2 ...），按行顺序拼接即为完整表。"],
              ["note (en)", "This workbook is a view of the result package; the CSV files next to it are the complete, "
                            "full-precision data (Excel displays 15 significant digits).  A long table larger than one "
                            "sheet is split over <table>_1, <table>_2, ... (concatenate them in order)."],
              ["sheet", "rows / subset"]]
    for t in TABLE_ORDER:
        mode, n, names = plan[t]
        readme.append([t, f"{n} rows" + {"all": "", "split": f" (split over sheets {', '.join(names)}; complete)",
                                         "first_step": f" (subset: time_index={t0} only; complete table in CSV)",
                                         "omitted": " (omitted: too many rows; see CSV)"}[mode]])
    xw.add_sheet("README", ["item", "value"], readme)
    sheets = {}
    for t in TABLE_ORDER:
        mode, n, names = plan[t]
        cols = TABLES[t]["columns"]
        if mode == "omitted":
            written = xw.add_sheet(t, cols, iter(()), NUMERIC_COLUMNS)
        elif mode == "first_step":
            written = xw.add_sheet(t, cols, ([r[c] for c in cols] for r in pkg.iter_rows(t, typed=False)
                                             if r["time_index"] == t0), NUMERIC_COLUMNS)
        elif mode == "all":
            written = xw.add_sheet(t, cols, ([r[c] for c in cols] for r in pkg.iter_rows(t, typed=False)), NUMERIC_COLUMNS)
        else:
            it = ([r[c] for c in cols] for r in pkg.iter_rows(t, typed=False))
            written = 0
            for name in names:
                written += xw.add_sheet(name, cols, itertools.islice(it, max_rows), NUMERIC_COLUMNS)
        info = {"rows": written, "subset": None if mode in ("all", "split") else
                (f"time_index={t0}" if mode == "first_step" else "omitted")}
        if mode == "split":
            info["sheets"] = names
        sheets[t] = info
        if mode not in ("all", "split"):
            notes.append(t)
    xw.close()
    tmp.replace(path)
    entry = {"path": "results.xlsx", "sha256": sha256_file(path), "bytes": path.stat().st_size,
             "complete": not notes, "max_rows_per_sheet": max_rows, "max_sheets_per_table": max_parts,
             "sheets": sheets,
             "numbers": "numeric cells hold the CSV text as the cell value; Excel displays 15 significant digits"}
    mf = dict(pkg.manifest)
    mf["xlsx"] = entry
    write_manifest(pkg_dir, mf)
    return entry


def _sheet_rows(zf, index: int):
    """Rows of worksheet ``index`` (1-based) as lists of cell texts, streaming (stdlib iterparse)."""
    import xml.etree.ElementTree as ET
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with zf.open(f"xl/worksheets/sheet{index}.xml") as fh:
        for _ev, el in ET.iterparse(fh, events=("end",)):
            if el.tag == ns + "row":
                cells = {}
                for c in el.findall(ns + "c"):
                    ref = c.get("r", "")
                    col = re.match(r"[A-Z]+", ref).group(0) if ref else ""
                    v = c.find(ns + "v")
                    if v is not None:
                        txt = v.text or ""
                    else:
                        t = c.find(f"{ns}is/{ns}t")
                        txt = (t.text or "") if t is not None else ""
                    cells[col] = txt
                width = max((_col_index(k) for k in cells), default=-1) + 1
                yield [cells.get(col_letter(j), "") for j in range(width)]
                el.clear()


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def compare_with_csv(pkg_dir, manifest=None, limit: int = 25) -> list:
    """Messages for every results.xlsx cell that differs from the CSV text (validate --deep-xlsx)."""
    pkg = read_package(pkg_dir)
    mf = manifest or pkg.manifest
    x = mf.get("xlsx") or {}
    from .validate import xlsx_sheet_plan
    plan = xlsx_sheet_plan(x)
    out = []
    names = sheet_names(Path(pkg_dir) / x.get("path", "results.xlsx"))
    with zipfile.ZipFile(Path(pkg_dir) / x.get("path", "results.xlsx")) as zf:
        by_table = {}
        for t, name in plan:
            by_table.setdefault(t, []).append(name)
        for t, sheet_list in by_table.items():
            info = (x.get("sheets") or {}).get(t) or {}
            cols = TABLES[t]["columns"]
            sub = info.get("subset")
            if sub == "omitted":
                continue
            t0 = sub.split("=", 1)[1] if sub and sub.startswith("time_index=") else None
            want = ([r[c] for c in cols] for r in pkg.iter_rows(t, typed=False) if t0 is None or r["time_index"] == t0)

            def got_rows():
                for name in sheet_list:
                    it = _sheet_rows(zf, names.index(name) + 1)
                    header = next(it, None)
                    if header != cols:
                        out.append(f"sheet {name}: header {header} != {cols}")
                    yield from it
            for k, (w, g) in enumerate(itertools.zip_longest(want, got_rows())):
                g = (g or []) + [""] * (len(cols) - len(g or []))
                if w is None or g[:len(cols)] != w:
                    out.append(f"table {t} row {k + 1}: workbook {g[:len(cols)]} != CSV {w}")
                    if len(out) >= limit:
                        return out
    return out


def describe(entry) -> str:
    return json.dumps(entry, ensure_ascii=False)
