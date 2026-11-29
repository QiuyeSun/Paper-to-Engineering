"""Read Demo (多能流计算) .m data matrices and inject row 1 of the time-series matrices into a scratch copy.

Derived entry "legacy engine + injected inputs" (label: DERIVED-LEGACY-INJECT):
  * MAIN.m is copied byte-for-byte (sha256 checked) and never edited;
  * in the five data files only the text of row 1 of the seven time-series matrices is replaced:
      Edata.m          mpc.timeloadP  (4x58)  -> row 1 := P(t)  at buses 52..109 (N76..N133)
      Edata.m          mpc.timeloadQ  (4x58)  -> row 1 := Q(t)  (declared Q rule, no data source)
      Hdata.m          time_hload     (4x52)  -> row 1 := heat load(t)
      Gdata.m          time_gload     (4x50)  -> row 1 := gas load(t)
      Cdata.m          time_cload     (4x4)   -> row 1 := cold load(t)  (N84, N131, N132, N133)
      WT_PV_ES_P2G.m   Time_WT        (4x5)   -> row 1 := WT1..WT5(t)
      WT_PV_ES_P2G.m   Time_PV        (4x15)  -> row 1 := PV1..PV15(t)
  * MAIN.m keeps abc=1, so these rows are what the unmodified code reads (MAIN.m:18,123,435-438,485).
  * Everything else (static tables, device set points ES/P2G/EB/GB/TS/EC, CCHP heat 10 MW,
    HS2 10.001 MW, GS2 2000 m3/h, topology, constants) stays exactly as in the Demo (fixed dispatch).
Numbers are written with Python repr (shortest round-trip), so the double read by Octave equals the double
held in Python.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil

# (file, matrix name as written in the file, number of columns)
TS_MATS = {
    "P": ("Edata.m", "mpc.timeloadP", 58),
    "Q": ("Edata.m", "mpc.timeloadQ", 58),
    "H": ("Hdata.m", "time_hload", 52),
    "G": ("Gdata.m", "time_gload", 50),
    "C": ("Cdata.m", "time_cload", 4),
    "WT": ("WT_PV_ES_P2G.m", "Time_WT", 5),
    "PV": ("WT_PV_ES_P2G.m", "Time_PV", 15),
}
DEMO_FILES = ["Cdata.m", "EB_GB_TS_EC.m", "Edata.m", "Gdata.m", "Hdata.m", "MAIN.m", "WT_PV_ES_P2G.m",
              "c_text.m", "e_text.m", "g_text.m", "h_text.m"]

# column -> IES node mapping (case_identity.md §4, verified there by exact matching at 2019-02-06 14:00)
E_NODES = [f"N{n}" for n in range(76, 134)]
H_NODES = [n for n in E_NODES if n not in ("N82", "N83", "N119", "N131", "N132", "N133")]
G_NODES = [n for n in E_NODES if n not in ("N82", "N83", "N104", "N119", "N122", "N131", "N132", "N133")]
C_NODES = ["N84", "N131", "N132", "N133"]
WT_COLS = [f"WT{i}" for i in range(1, 6)]
PV_COLS = [f"PV{i}" for i in range(1, 16)]


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        h.update(fh.read())
    return h.hexdigest()


def _read(path):
    with open(path, "rb") as fh:
        return fh.read().decode("utf-8", errors="surrogateescape")


def _write(path, text):
    with open(path, "wb") as fh:
        fh.write(text.encode("utf-8", errors="surrogateescape"))


def _find_matrix(text, name):
    """Return (start of '[' + 1, end index of closing ']') of `name=[ ... ]`."""
    m = re.search(rf"(?m)^\s*{re.escape(name)}\s*=\s*\[", text)
    if not m:
        raise KeyError(name)
    s = m.end()
    e = text.find("]", s)
    return s, e


def parse_matrix(text, name):
    s, e = _find_matrix(text, name)
    body = text[s:e]
    rows = []
    for line in body.replace("\r", "").split("\n"):
        line = line.split("%")[0]
        for part in line.split(";"):
            vals = part.replace(",", " ").split()
            if vals:
                rows.append([float(v) for v in vals])
    return rows


def read_demo_matrix(demo_dir, key):
    f, name, ncol = TS_MATS[key]
    rows = parse_matrix(_read(os.path.join(demo_dir, f)), name)
    assert all(len(r) == ncol for r in rows), (key, [len(r) for r in rows])
    return rows


def read_static_bus(demo_dir):
    """Static mpc.bus rows of Edata.m (bus_i type Pd Qd ...)."""
    rows = parse_matrix(_read(os.path.join(demo_dir, "Edata.m")), "mpc.bus")
    return rows


def _replace_row1(text, name, values, ncol):
    """Replace the numbers of row 1 (the remainder of the line that holds `name=[`)."""
    s, e = _find_matrix(text, name)
    eol = text.find("\n", s)
    if eol < 0 or eol > e:
        raise ValueError(f"{name}: row 1 not terminated by a newline before ']'")
    line = text[s:eol]
    cr = "\r" if line.endswith("\r") else ""
    old = line[:-1] if cr else line
    # Row 1 must be exactly the numbers on this line (no ';' and no comment), else refuse.
    if ";" in old or "%" in old:
        raise ValueError(f"{name}: unexpected ';' or '%' in row-1 line")
    oldvals = old.split()
    if len(oldvals) != ncol:
        raise ValueError(f"{name}: row-1 line has {len(oldvals)} values, expected {ncol}")
    if len(values) != ncol:
        raise ValueError(f"{name}: got {len(values)} values, expected {ncol}")
    new = "\t".join(repr(float(v)) for v in values) + " " + cr
    return text[:s] + new + text[eol:], old


def build_entry(legacy_dir, out_dir, rows: dict):
    """Create a scratch copy of the Demo in out_dir with row 1 of each time-series matrix replaced.

    rows: dict key->sequence of floats for keys in TS_MATS (all seven are required).
    Returns a manifest dict (sha256 of all files, replaced lines).
    """
    missing = set(TS_MATS) - set(rows)
    if missing:
        raise ValueError(f"missing rows {missing}")
    if os.path.exists(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)
    for f in DEMO_FILES:
        shutil.copy2(os.path.join(legacy_dir, f), os.path.join(out_dir, f))
    texts = {}
    replaced = {}
    for key, (f, name, ncol) in TS_MATS.items():
        p = os.path.join(out_dir, f)
        t = texts.get(f, _read(p))
        t, old = _replace_row1(t, name, list(rows[key]), ncol)
        texts[f] = t
        replaced[key] = dict(file=f, matrix=name, old_row1=old.split())
    for f, t in texts.items():
        _write(os.path.join(out_dir, f), t)
    # verification: parse back and compare exactly; untouched rows and files unchanged
    for key, (f, name, ncol) in TS_MATS.items():
        new_rows = parse_matrix(texts[f], name)
        old_rows = parse_matrix(_read(os.path.join(legacy_dir, f)), name)
        assert new_rows[0] == [float(v) for v in rows[key]], key
        assert new_rows[1:] == old_rows[1:], key
    for f in DEMO_FILES:
        if f not in texts:
            assert sha256(os.path.join(out_dir, f)) == sha256(os.path.join(legacy_dir, f)), f
    # line-level check: only the row-1 lines differ
    for f in texts:
        a = _read(os.path.join(legacy_dir, f)).split("\n")
        b = texts[f].split("\n")
        assert len(a) == len(b), f
        diff_lines = [i + 1 for i, (x, y) in enumerate(zip(a, b)) if x != y]
        names = [name for k, (ff, name, _) in TS_MATS.items() if ff == f]
        assert len(diff_lines) <= len(names), (f, diff_lines)
        for i in diff_lines:
            assert any(re.match(rf"^\s*{re.escape(n)}\s*=\s*\[", b[i - 1]) for n in names), (f, i)
    return dict(
        label="DERIVED-LEGACY-INJECT (legacy engine + injected inputs; not the legacy case)",
        sha256={f: sha256(os.path.join(out_dir, f)) for f in DEMO_FILES},
        main_sha256_equals_legacy=sha256(os.path.join(out_dir, "MAIN.m")) == sha256(os.path.join(legacy_dir, "MAIN.m")),
        replaced=replaced,
    )
