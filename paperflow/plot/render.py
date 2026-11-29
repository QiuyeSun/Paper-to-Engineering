"""Render figure specs from IES-Results packages, write the provenance sidecar, and re-check a figure.

    from paperflow.plot import render, check
    out = render("liu2016.figspec.json", {"main": "runs/barry_coupled"}, "figs/")      # -> [result per figure]
    rep = check("figs/fig12a.provenance.json")                                          # -> CheckReport

Rendering is all-or-nothing per call: every selected figure is bound (all values read and checked) before anything is
drawn, every destination is checked before anything is moved, and files are written to a private temporary directory
and moved into place (with roll-back on failure) only when every figure and its sidecar are complete.  The sidecar
``<figure_id>.provenance.json`` records the embedded figure spec and its sha256, the spec file's sha256, each
package's path (POSIX, relative to the sidecar's directory), package.json sha256, run_id and the sha256 of every table
file read, the exact queries, the mapping and units versions with their sha256, a versioned digest of the plotted
data, render notes (moved legends, series that coincide), the output files' sha256, the code version
(paperflow.plot version, sha256 of its source files except the agent harness extract.py, git commit if available) and
the environment (python, matplotlib, numpy, CJK fallback font file and sha256).

``check`` reports PASS (everything verified), PARTIAL (nothing failed, but something could not be verified: the image
when the byte re-render is skipped and no tolerant comparison decides, or the data digest after a code change) or
FAIL.  package.json is informational when the run_id and every table file read match (a regenerated package differs
only in volatile fields such as created_utc and wall times).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import shutil
import subprocess
import tempfile
import warnings
from pathlib import Path, PurePosixPath

from . import __version__
from .bind import DIGEST_VERSION, PackageAccess, bind_figure, data_digest, sha256_file
from .errors import PackageProblem, RenderError
from .mapping import default_mapping
from .spec import load_spec, require_valid, validate_spec

PROVENANCE_SCHEMA = "paperflow-plot-provenance/v1"
FORMATS = ("pdf", "png", "svg")
HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CODE_EXCLUDE = {"extract.py"}            # the agent harness draws nothing: its edits do not change a figure
# tolerant PNG comparison (re-render in another code / matplotlib version): each axes area of the re-render is
# resampled onto the recorded axes area (a layout that moved or scaled an axes slightly does not count), both are
# blurred (box of 2 BLUR + 1 pixels, so that 1-2 pixel shifts of thin lines do not count), and the largest mean grey
# difference over BLOCK x BLOCK pixel blocks is compared: at most TOL_PASS, the image shows the re-bound data; above
# TOL_FAIL, it does not; between, not verified.  Calibrated on Mac (matplotlib 3.9.4) vs compute-host (3.10.9) renders of the
# nine example figures (same data: at most 0.056) and on eight renders of changed data (one marker, bar segment or
# series missing, a series from another step, signs not along the route: at least 0.22).  A small change of one value
# can stay below TOL_PASS: the table hashes and the data digest verify the values, this check verifies the image.
BLOCK, BLUR, TOL_PASS, TOL_FAIL = 16, 4, 0.10, 0.20


def _box_blur(img, r: int):
    import numpy as np
    k = 2 * r + 1
    c = np.pad(np.pad(img, r, mode="edge").cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    return (c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]) / (k * k)


class RenderNote(UserWarning):
    """A note on a rendered figure (a moved legend, series that coincide); also recorded in the sidecar."""


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def code_record() -> dict:
    """paperflow.plot version, sha256 over its source files (everything except tests/, examples/, caches and the agent
    harness extract.py) and the git commit of the checkout when git is available."""
    h = hashlib.sha256()
    files = sorted(p for p in HERE.rglob("*") if p.is_file() and p.suffix in (".py", ".json")
                   and not {"tests", "examples", "__pycache__"} & set(p.relative_to(HERE).parts)
                   and p.name not in CODE_EXCLUDE)
    for p in files:
        h.update(p.relative_to(HERE).as_posix().encode("utf-8") + b"\0" + p.read_bytes() + b"\0")
    rec = {"name": "paperflow.plot", "version": __version__, "source_sha256": h.hexdigest(), "n_files": len(files)}
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")         # read-only: never refresh the index
    try:
        out = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10,
                             env=env)
        if out.returncode == 0:
            rec["git_commit"] = out.stdout.strip()
            st = subprocess.run(["git", "-C", str(REPO), "status", "--porcelain", "--", "paperflow/plot"],
                                capture_output=True, text=True, timeout=20, env=env)
            rec["git_plot_dirty"] = bool(st.stdout.strip()) if st.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        pass
    return rec


def environment_record(cjk=None) -> dict:
    import matplotlib
    import numpy
    cjk = cjk if isinstance(cjk, dict) or cjk is None else {"name": cjk}
    return {"python": platform.python_version(), "matplotlib": matplotlib.__version__, "numpy": numpy.__version__,
            "platform": platform.platform(terse=True), "font": "DejaVu Sans (bundled with matplotlib)",
            "cjk_fallback_font": (cjk or {}).get("name"), "cjk_font_file": (cjk or {}).get("file"),
            "cjk_font_sha256": (cjk or {}).get("sha256")}


def _texts(fig: dict) -> list:
    out = [fig.get("title")]
    for p in fig["panels"]:
        out.append(p.get("title"))
        for ax in ("x", "y", "y2", "z"):
            a = p.get(ax) or {}
            out.append(a.get("label"))
            out += list((a.get("tick_labels") or {}).values())
        out += [s.get("legend_label") for s in p["series"]]
        out += [a.get("text") for a in p.get("annotations", [])]
    return [t for t in out if t]


def _cjk_font(fig: dict, name=None):
    """None when the figure's text has no CJK character; else the covering font record; RenderError when none."""
    from .style import cjk_chars, find_cjk_font, needs_cjk
    texts = _texts(fig)
    if not needs_cjk(texts):
        return None
    f = find_cjk_font(texts, name=name)
    if f is None:
        raise RenderError(f"figure {fig['figure_id']!r}: its text has CJK characters {''.join(cjk_chars(texts))[:20]!r} "
                          "and no installed font covers them" + (f" (font {name!r} recorded)" if name else "") +
                          " (install e.g. Noto Sans CJK SC); nothing is drawn with missing glyphs")
    return f


def _rel_posix(path, base) -> str:
    """``path`` relative to ``base`` as a POSIX path (absolute when on another drive)."""
    a = os.path.abspath(path)
    try:
        return Path(os.path.relpath(a, os.path.abspath(base))).as_posix()
    except ValueError:
        return Path(a).as_posix()


def _open_packages(packages) -> dict:
    if isinstance(packages, (str, os.PathLike)):
        packages = {"main": packages}
    acc = {}
    for name, path in packages.items():
        acc[name] = PackageAccess(name, path)
    return acc


def _coincident(panels) -> list:
    """Notes on series of one panel and axis whose drawn values are identical (a line hides the other)."""
    notes = []
    for i, bp in enumerate(panels):
        for a in range(len(bp.series)):
            for b in range(a + 1, len(bp.series)):
                sa, sb = bp.series[a], bp.series[b]
                if sa.axis != sb.axis:
                    continue
                ya = [v for t in sa.tracks for v in t.y]
                yb = [v for t in sb.tracks for v in t.y]
                xa = [v for t in sa.tracks for v in t.x] if sa.spec.get("group") is None else None
                xb = [v for t in sb.tracks for v in t.x] if sb.spec.get("group") is None else None
                if ya and ya == yb and xa == xb and all(isinstance(v, float) and math.isfinite(v) for v in ya):
                    notes.append(f"panel {i}: series {sa.label!r} and {sb.label!r} have identical values (one line "
                                 "hides the other; bars show no difference)")
    return notes


def _draw_bytes(fig_spec, panels, mapping, formats, tmp: Path, stem: str, cjk_font):
    """Draw and save; returns ({fmt: path}, notes, axes boxes of the PNG in figure fraction or None).  A collapsed
    layout or a glyph no font has raises RenderError."""
    from .style import house_style, save
    from .templates import draw_figure
    out = {}
    boxes = None
    name = cjk_font.get("name") if isinstance(cjk_font, dict) else cjk_font
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with house_style(name):
            f = draw_figure(fig_spec, panels, mapping)
            for fmt in formats:
                p = tmp / f"{stem}.{fmt}"
                save(f, p, fmt)
                out[fmt] = p
                if fmt == "png":              # the axes areas of the PNG (figure fraction), for tolerant checks
                    boxes = [[round(v, 5) for v in a.get_position().extents] for a in f.axes if a.axison]
    for w in caught:
        msg = str(w.message)
        if "collapsed to zero" in msg or "constrained_layout not applied" in msg:
            raise RenderError(f"figure {fig_spec['figure_id']!r}: the layout collapsed ({msg.strip()}); the panels do "
                              "not fit: use fewer columns per row or a larger layout.size")
        if "missing from font" in msg:
            raise RenderError(f"figure {fig_spec['figure_id']!r}: {msg.strip()} (nothing is drawn with missing glyphs)")
    return out, list(getattr(f, "_paperflow_notes", [])), boxes


def _publish(tmp: Path, out_dir: Path, names: list, overwrite: bool):
    """Move the finished files into out_dir: every destination is checked first, files that are replaced are kept
    until the end, and any failure rolls back what was moved (no partial publication)."""
    for n in names:
        d = out_dir / n
        if d.exists() or d.is_symlink():
            if not overwrite:
                raise FileExistsError(f"{d} exists (overwrite=False); nothing was written")
            if d.is_dir():
                raise IsADirectoryError(f"{d} is a directory; nothing was written")
            if os.name == "nt":             # a file another program holds open cannot be replaced on Windows
                try:
                    open(d, "r+b").close()
                except OSError as exc:
                    raise PermissionError(f"{d} cannot be replaced ({exc}); nothing was written") from None
    backup = tmp / ".replaced"
    backup.mkdir()
    done = []
    try:
        for n in names:
            d = out_dir / n
            had = d.exists() or d.is_symlink()
            if had:
                os.replace(d, backup / n)
            try:
                os.replace(tmp / n, d)
            except OSError:
                if had:
                    try:
                        os.replace(backup / n, d)
                    except OSError:         # keep the replaced file next to its place rather than losing it
                        shutil.copy2(backup / n, out_dir / f"{n}.orig")
                raise
            done.append((n, had))
    except OSError:
        for n, had in reversed(done):
            try:
                os.remove(out_dir / n)
                if had:
                    os.replace(backup / n, out_dir / n)
            except OSError:
                pass
        raise


def render(spec, packages, out_dir, *, figure_ids=None, formats=FORMATS, allow_flagged: bool = False, mapping=None,
           prefix: str = "", spec_path=None, overwrite: bool = True) -> list:
    """Render the selected figures of a spec (dict or path) from packages ({name: dir} or one dir = 'main').
    Returns [{'figure_id', 'files': {fmt: path}, 'provenance': path, 'data_digest', 'notes'}]."""
    if isinstance(spec, (str, os.PathLike)):
        spec_path = Path(spec)
        doc = load_spec(spec_path)
    else:
        doc = spec
    m = mapping or default_mapping()
    require_valid(doc, m)
    formats = tuple(formats)
    bad = [f for f in formats if f not in FORMATS]
    if bad or not formats:
        raise ValueError(f"formats {list(formats)}: choose from {FORMATS}")
    figs = doc["figures"] if not figure_ids else [f for f in doc["figures"] if f["figure_id"] in set(figure_ids)]
    if figure_ids and len(figs) != len(set(figure_ids)):
        known = [f["figure_id"] for f in doc["figures"]]
        raise ValueError(f"figures {sorted(set(figure_ids) - {f['figure_id'] for f in figs})} not in the spec {known}")
    acc = _open_packages(packages)
    # 1) bind every figure (all values read and checked) before drawing anything
    bound = []
    for fig in figs:
        panels, binder = bind_figure(fig, acc, m, allow_flagged)
        bound.append((fig, panels, binder))
    # 2) every destination is checked before anything is drawn or moved
    out_dir = Path(out_dir)
    names = []
    for fig, _p, _b in bound:
        stem = f"{prefix}{fig['figure_id']}"
        names += [f"{stem}.{fmt}" for fmt in formats] + [f"{stem}.provenance.json"]
    if not overwrite:
        exist = [n for n in names if (out_dir / n).exists()]
        if exist:
            raise FileExistsError(f"{out_dir / exist[0]} exists (overwrite=False); nothing was written")
    # 3) draw into a private directory, then publish
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".plot.partial-", dir=out_dir))
    results = []
    try:
        spec_file = None
        if spec_path is not None:
            spec_file = {"path": _rel_posix(spec_path, out_dir), "path_base": "sidecar_dir",
                         "sha256": sha256_file(Path(spec_path))}
        code = code_record()
        for fig, panels, binder in bound:
            stem = f"{prefix}{fig['figure_id']}"
            cjk = _cjk_font(fig)
            files, notes, boxes = _draw_bytes(fig, panels, m, formats, tmp, stem, cjk)
            notes = notes + _coincident(panels)
            used = {q["package"] for q in binder.queries}
            prov = {
                "schema": PROVENANCE_SCHEMA,
                "figure_id": fig["figure_id"],
                "paper": doc.get("paper"),
                "spec": fig,
                "spec_sha256": sha256_text(canonical(fig)),
                "spec_file": spec_file,
                "packages": {n: acc[n].record(out_dir) for n in sorted(acc) if n in used or len(acc) == 1},
                "mapping": m.record(),
                "queries": binder.queries,
                "data_digest": data_digest(panels),
                "data_digest_version": DIGEST_VERSION,
                "data": {"n_panels": len(panels), "n_series": sum(len(p.series) for p in panels),
                         "n_points": sum(len(t.y) for p in panels for s in p.series for t in s.tracks),
                         "skipped": [{"panel": i, "series": j, "element": e, "time_index": ti, "flag": f, "action": a}
                                     for i, p in enumerate(panels) for j, s in enumerate(p.series)
                                     for (e, ti, f, a) in s.skipped]},
                "notes": notes,
                "render": {"formats": list(formats), "allow_flagged": bool(allow_flagged), "prefix": prefix,
                           "dpi_png": 300, "png_axes_boxes": boxes},
                "outputs": {fmt: {"file": p.name, "sha256": sha256_file(p), "bytes": p.stat().st_size}
                            for fmt, p in files.items()},
                "code": code,
                "environment": environment_record(cjk),
            }
            pp = tmp / f"{stem}.provenance.json"
            pp.write_text(json.dumps(prov, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
            results.append({"figure_id": fig["figure_id"], "files": files, "provenance": pp,
                            "data_digest": prov["data_digest"], "notes": notes})
        _publish(tmp, out_dir, names, overwrite)
        final = [{"figure_id": r["figure_id"], "files": {f: out_dir / p.name for f, p in r["files"].items()},
                  "provenance": out_dir / r["provenance"].name, "data_digest": r["data_digest"], "notes": r["notes"]}
                 for r in results]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for r in final:
        for n in r["notes"]:
            warnings.warn(f"{r['figure_id']}: {n}", RenderNote, stacklevel=2)
    return final


# ----------------------------------------------------------------------------------------------- check
class CheckReport:
    """Checks of one figure: (name, ok, detail) with ok True (verified), False (failed) or None (not verifiable).
    ``status``: FAIL if a check failed, PARTIAL if one could not be verified, else PASS.  ``ok``: nothing failed."""

    def __init__(self, path):
        self.path = str(path)
        self.checks = []          # (name, ok, detail)

    def add(self, name, ok, detail=""):
        self.checks.append((name, None if ok is None else bool(ok), detail))

    @property
    def ok(self) -> bool:
        return all(ok is not False for _n, ok, _d in self.checks)

    @property
    def status(self) -> str:
        if not self.ok:
            return "FAIL"
        return "PARTIAL" if any(ok is None for _n, ok, _d in self.checks) else "PASS"

    def to_dict(self) -> dict:
        return {"provenance": self.path, "ok": self.ok, "status": self.status,
                "checks": [{"check": n, "ok": ok, "detail": d} for n, ok, d in self.checks]}


def _package_dir(pp: Path, rec: dict) -> Path:
    """A recorded package path: absolute, relative to the sidecar's directory ('path_base' 'sidecar_dir'), or (older
    sidecars) relative to the directory rendering ran in, tried before the sidecar's directory."""
    p = rec["path"]
    if Path(p).is_absolute() or PurePosixPath(p).is_absolute():
        return Path(p)
    rel = Path(*PurePosixPath(p).parts)
    if rec.get("path_base") == "sidecar_dir":
        return pp.parent / rel
    return rel if (rel / "package.json").is_file() else pp.parent / rel


def _png_difference(a: Path, b: Path, boxes_a=None, boxes_b=None):
    """Largest mean grey difference over BLOCK x BLOCK pixel blocks between two blurred PNGs: per axes area when both
    carry the same number of axes boxes (b's area resampled onto a's), else over the whole images (same size only).
    None when they cannot be compared."""
    import numpy as np
    from matplotlib.image import imread
    x, y = imread(str(a))[..., :3].mean(axis=-1), imread(str(b))[..., :3].mean(axis=-1)

    def crop(img, box):
        h, w = img.shape
        x0, y0, x1, y1 = box
        r0, r1 = int(round((1 - y1) * h)), int(round((1 - y0) * h))
        c0, c1 = int(round(x0 * w)), int(round(x1 * w))
        return img[max(0, r0):min(h, r1), max(0, c0):min(w, c1)]

    if boxes_a and boxes_b and len(boxes_a) == len(boxes_b):
        pairs = [(crop(x, ba), crop(y, bb)) for ba, bb in zip(boxes_a, boxes_b)]
    elif x.shape == y.shape:
        pairs = [(x, y)]
    else:
        return None
    worst = 0.0
    for p, q in pairs:
        if p.shape[0] < BLOCK or p.shape[1] < BLOCK or q.size == 0:
            return None
        ri = np.minimum((np.arange(p.shape[0]) * q.shape[0] / p.shape[0]).astype(int), q.shape[0] - 1)
        ci = np.minimum((np.arange(p.shape[1]) * q.shape[1] / p.shape[1]).astype(int), q.shape[1] - 1)
        q = q[np.ix_(ri, ci)]                 # nearest-neighbour resampling onto p's grid
        p, q = _box_blur(p.astype(float), BLUR), _box_blur(q.astype(float), BLUR)
        h, w = (p.shape[0] // BLOCK) * BLOCK, (p.shape[1] // BLOCK) * BLOCK
        d = np.abs(p[:h, :w] - q[:h, :w])
        worst = max(worst, float(d.reshape(h // BLOCK, BLOCK, w // BLOCK, BLOCK).mean(axis=(1, 3)).max()))
    return worst


def check(provenance_path, packages=None, rerender=None, mapping=None) -> CheckReport:
    """Re-verify a rendered figure against its packages: the embedded spec and its sha256, every table file sha256 and
    run_id (package.json informational when those match), the mapping version, the plotted data (re-bound from the
    packages; the digest is compared when the code and digest version are the recorded ones), the output files' sha256,
    and the image: a byte-identical re-render when the code, matplotlib and CJK font are the recorded ones (or
    ``rerender`` is True), else a tolerant PNG comparison with a re-render; ``rerender`` False skips the image check.
    ``packages`` overrides the recorded package paths ({name: dir})."""
    pp = Path(provenance_path)
    rep = CheckReport(pp)
    prov = json.loads(pp.read_text(encoding="utf-8"))
    if prov.get("schema") != PROVENANCE_SCHEMA:
        rep.add("schema", False, f"{prov.get('schema')!r} is not {PROVENANCE_SCHEMA}")
        return rep
    fig = prov["spec"]
    rep.add("spec_sha256", sha256_text(canonical(fig)) == prov["spec_sha256"], "embedded figure spec vs its sha256")
    m = mapping or default_mapping()
    doc = {"schema": "paperflow-figspec/v1", "paper": prov.get("paper") or {"paper_id": "unknown"}, "figures": [fig]}
    vr = validate_spec(doc, m)
    rep.add("spec_valid", vr.valid, "; ".join(e["message"] for e in vr.errors[:3]))
    mrec = m.record()
    same_mapping = all(mrec[k] == prov["mapping"].get(k) for k in ("version", "sha256", "units_version", "units_sha256"))
    rep.add("mapping", True if same_mapping else None,
            f"recorded {prov['mapping'].get('version')} / {prov['mapping'].get('sha256', '')[:12]}, current "
            f"{mrec['version']} / {mrec['sha256'][:12]}" + ("" if same_mapping else ": the mapping changed since "
                                                             "rendering; the re-bound queries and data decide"))
    acc = {}
    for n, rec in prov["packages"].items():
        p = Path((packages or {})[n]) if n in (packages or {}) else _package_dir(pp, rec)
        if not (p / "package.json").is_file():
            rep.add(f"package:{n}", False, f"{p}: no package.json")
            continue
        tables_ok = True
        for t, files in rec["tables_read"].items():
            for f in files:
                fp = p / Path(*f["path"].split("/"))
                ok = fp.is_file() and sha256_file(fp) == f["sha256"]
                tables_ok &= ok
                rep.add(f"package:{n}:{f['path']}", ok, "" if ok else "missing or changed")
        try:
            acc[n] = PackageAccess(n, p)
        except PackageProblem as exc:
            rep.add(f"package:{n}", False, str(exc))
            continue
        run_ok = acc[n].run_id == rec["run_id"]
        rep.add(f"package:{n}:run_id", run_ok, f"{acc[n].run_id} vs {rec['run_id']}")
        h = sha256_file(p / "package.json")
        if h == rec["package_json_sha256"]:
            rep.add(f"package:{n}:package.json", True, f"{p}")
        else:
            rep.add(f"package:{n}:package.json", run_ok and tables_ok,
                    f"{p}: package.json differs from the record; informational because the run_id and every table "
                    "file read match (volatile fields such as created_utc and wall times)" if run_ok and tables_ok
                    else f"{p}: package.json differs and the run_id or a table file differs too")
    if not rep.ok or not vr.valid:
        return rep
    try:
        panels, binder = bind_figure(fig, acc, m, prov["render"].get("allow_flagged", False))
    except Exception as exc:          # noqa: BLE001  (reported as a failed check)
        rep.add("rebind", False, f"{type(exc).__name__}: {exc}")
        return rep
    code = code_record()
    same_code = code["source_sha256"] == prov["code"]["source_sha256"]
    same_digest_form = prov.get("data_digest_version", 1) == DIGEST_VERSION
    changed = (f"the code changed since rendering (source {prov['code']['source_sha256'][:12]} -> "
               f"{code['source_sha256'][:12]}, digest version {prov.get('data_digest_version', 1)} -> {DIGEST_VERSION}): "
               "the binding or the canonical form may differ; the table files read were verified; re-render to refresh")
    q_ok = canonical(binder.queries) == canonical(prov["queries"])
    rep.add("queries", True if q_ok else (False if same_code else None),
            "re-bound queries vs the recorded ones" if q_ok or same_code else f"queries differ, but {changed}")
    d_ok = data_digest(panels) == prov["data_digest"]
    rep.add("data_digest", True if d_ok else (False if same_code and same_digest_form else None),
            "re-bound plotted data vs the recorded digest" if d_ok or (same_code and same_digest_form)
            else f"digest differs, but {changed}")
    for fmt, o in prov["outputs"].items():
        fp = pp.parent / o["file"]
        ok = fp.is_file() and sha256_file(fp) == o["sha256"]
        rep.add(f"output:{o['file']}", ok, "" if ok else "missing or changed since rendering")
    _check_image(rep, pp, prov, fig, panels, m, code, rerender)
    return rep


def _check_image(rep, pp, prov, fig, panels, m, code, rerender):
    import matplotlib
    env_rec = prov.get("environment", {})
    font_name = env_rec.get("cjk_fallback_font")
    font = None
    font_same = True
    if font_name:
        try:
            font = _cjk_font(fig, name=font_name)
        except RenderError:
            font = None
        font_same = bool(font) and (env_rec.get("cjk_font_sha256") in (None, font["sha256"]))
    diffs = []
    if code["source_sha256"] != prov["code"]["source_sha256"]:
        diffs.append("the code source differs")
    if matplotlib.__version__ != env_rec.get("matplotlib"):
        diffs.append(f"matplotlib {matplotlib.__version__} vs {env_rec.get('matplotlib')}")
    if not font_same:
        diffs.append(f"the CJK font {font_name!r} differs or is absent")
    if rerender is False:
        rep.add("rerender", None, "skipped (--no-rerender): the image was not verified (data and hashes were checked)")
        return
    tmp = Path(tempfile.mkdtemp(prefix=".plot.check-"))
    stem = f"{prov['render'].get('prefix', '')}{fig['figure_id']}"
    try:
        if rerender is True or not diffs:
            try:
                files, _n, _b = _draw_bytes(fig, panels, m, tuple(prov["outputs"]), tmp, stem, font or font_name)
            except RenderError as exc:
                rep.add("rerender", False, f"re-render failed: {exc}")
                return
            for fmt, p in files.items():
                rep.add(f"rerender:{fmt}", sha256_file(p) == prov["outputs"][fmt]["sha256"],
                        "byte-identical re-render" if not diffs else "byte re-render although " + "; ".join(diffs)
                        + " (bytes may differ)")
            return
        why = "; ".join(diffs)
        if "png" not in prov["outputs"]:
            rep.add("rerender", None, f"byte re-render skipped ({why}) and no PNG output for a tolerant comparison: "
                                      "the image was not verified")
            return
        try:
            files, _n, boxes = _draw_bytes(fig, panels, m, ("png",), tmp, stem, font or font_name)
        except RenderError as exc:
            rep.add("rerender:png~", None, f"byte re-render skipped ({why}); the tolerant re-render failed ({exc})")
            return
        d = _png_difference(pp.parent / prov["outputs"]["png"]["file"], files["png"],
                            (prov.get("render") or {}).get("png_axes_boxes"), boxes)
        what = f"tolerant comparison of the axes areas ({why}): largest {BLOCK}-pixel block difference"
        if d is None:
            rep.add("rerender:png~", None, f"byte re-render skipped ({why}); the PNGs cannot be compared (size or axes "
                                           "differ): the image was not verified")
        elif d <= TOL_PASS:
            rep.add("rerender:png~", True, f"{what} {d:.3f} (<= {TOL_PASS})")
        elif d > TOL_FAIL:
            rep.add("rerender:png~", False, f"{what} {d:.3f} (> {TOL_FAIL}): the image does not show the re-bound data")
        else:
            rep.add("rerender:png~", None, f"{what} {d:.3f}, between {TOL_PASS} and {TOL_FAIL}: the image was not "
                                           "verified")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
