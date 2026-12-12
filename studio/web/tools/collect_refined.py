#!/usr/bin/env python3
"""Bring the refined figures (studio/batch/refine.py) from the compute servers into the local batch root.

    python3 studio/web/tools/collect_refined.py --batch-root batch_runs --hosts compute-host,gpu-host [--keys A,B] [--no-pull] [--packages]

For every paper with accepted figures it writes batch_runs/papers/<KEY>/refined/:
  figures/<id>.png|.csv   accepted figures only, exactly one per original chart
  code/**                 the code that computes them (entry run.py; checks.py recomputes the evaluation values)
  analysis.json, checks.json, env.json   agent process record and four-level evaluation
  refined.json            the display list: one entry per original chart
and copies the paired original charts to papers/<KEY>/orig/.  --packages adds refined/ to the paper's download package.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import package_core as pc  # noqa: E402
sys.path.insert(0, str(HERE.parents[2]))
from studio.solve import mathml as mml  # noqa: E402
from studio.batch import audit_sources as audit  # noqa: E402

DIMS = ("layout", "axes", "series", "style", "data")
CODE_OK = {".py", ".c", ".cpp", ".h", ".hpp", ".m", ".jl", ".json", ".csv", ".npz", ".npy", ".txt", ".yaml", ".yml", ".mat", ".md"}
LABEL = re.compile(r"(\d+)\s*\(?([a-z])?\)?", re.I)


def jload(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def jdump(p, o):
    audit.publish(Path(p), json.dumps(o, ensure_ascii=False, indent=1))  # complete file, then rename: the server may be reading


def text(v):
    return v.strip() if isinstance(v, str) else "；".join(text(x) for x in v if x) if isinstance(v, list) else str(v) if v else None


def order(label):
    m = LABEL.search(str(label or ""))
    return (int(m.group(1)), (m.group(2) or "").lower()) if m else (999, str(label))


def mathml(a):
    """Add MathML next to every LaTeX string of analysis.json (shown without a script on the page)."""
    if a.get("knowledge"):
        a["knowledge"] = mml.add([k for k in a["knowledge"] if isinstance(k, dict)])
    return a


def numbers(p):
    out = []
    with open(p, encoding="utf-8", errors="replace") as f:
        for x in re.split(r"[,\n]", f.read()):
            try:
                out.append(float(x))
            except ValueError:
                pass
    return out




def same_data(a, b):
    """The numbers the final code writes for a chart equal those of the accepted chart."""
    if not a.is_file() or not b.is_file():
        return False
    x, y = numbers(a), numbers(b)
    top = max([abs(v) for v in y if math.isfinite(v)] + [1e-12])
    return len(x) == len(y) and all(p == q or abs(p - q) <= 1e-3 * top or (p != p and q != q) for p, q in zip(x, y))


def pull(host, raw: Path, keys):
    raw.mkdir(parents=True, exist_ok=True)
    inc = [f"--include=/{k}/***" for k in keys] + ["--exclude=/*"] if keys else []
    cmd = ["rsync", "-a", "--no-links", "--delete", "--prune-empty-dirs", "--exclude=.clean/", "--exclude=.tmp/", "--exclude=__pycache__/", "--exclude=/*/logs/",
           "--exclude=/*/prev/", "--exclude=/*/paper/paper.md", "--exclude=/*/check/", "--exclude=/*/tools/", *inc,
           f"{host}:p2e-refine/papers/", str(raw) + "/"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode not in (0, 24):  # 24: a file vanished while a run was writing
        sys.exit(f"rsync from {host} failed: {r.stderr[-400:]}")


def turn(p: Path, deg):
    """Turn a chart that the paper prints sideways on a landscape page (curation_v2/crops.json: {"rotate": -90})."""
    from PIL import Image
    with Image.open(p) as im:
        im.load()
        im.rotate(deg, expand=True).save(p, **({"quality": 95} if p.suffix.lower() in (".jpg", ".jpeg") else {}))


def size(p: Path):
    """[width, height]: the page reserves the space of a chart before it has loaded."""
    from PIL import Image
    with Image.open(p) as im:
        return list(im.size)


def copy_crop(src: Path, dst: Path, box=None):
    """Copy an original chart; cut the slivers of neighbouring text (at most 10 px, separated by a blank gap) that the
    PDF parser left at an edge.  box [left, top, right, bottom] overrides this for one chart (curation_v2/crops.json)."""
    try:
        import numpy as np
        from PIL import Image
        with Image.open(src) as im:
            dark = np.array(im.convert("L")) < 170
            h, w = dark.shape
            cut = {}
            for side, ink in (("t", dark.any(1)), ("b", dark.any(1)[::-1]), ("l", dark.any(0)), ("r", dark.any(0)[::-1])):
                n = len(ink)
                i = int(np.argmax(ink)) if ink.any() else n
                e = i
                while e < n and ink[e]:
                    e += 1
                g = e
                while g < n and not ink[g]:
                    g += 1
                cut[side] = (e + g) // 2 if i <= 1 and e <= 10 and e < 0.035 * n and g - e >= 5 and g < n else 0
            box = box or ((cut["l"], cut["t"], w - cut["r"], h - cut["b"]) if any(cut.values()) else None)
            if box:
                return im.crop(tuple(box)).save(dst, **({"quality": 95} if dst.suffix.lower() in (".jpg", ".jpeg") else {}))
    except (ImportError, OSError, ValueError):
        pass
    shutil.copy2(src, dst)


def restamp(dst: Path):
    """Keep an earlier collection (paper still being extended, or its new version not audited yet), without the charts that
    the source audit has rejected since.  Returns True when something was taken away."""
    f = dst / "refined/refined.json"
    r = jload(f)
    if not isinstance(r, dict):
        return False
    au = jload(dst.parents[1] / f"curation_v2/provenance/{dst.name}.json", {}) or {}
    bad = {c.get("id") for c in au.get("charts") or [] if isinstance(c, dict) and not audit.shown(c)}
    keep = [p for p in r.get("pairs") or [] if p.get("audit") and p.get("id") not in bad]
    gone = [p for p in r.get("pairs") or [] if p not in keep]
    if not gone:
        return False
    if not keep:
        shutil.rmtree(dst / "refined")
        print(f"{dst.name}: withdrawn", file=sys.stderr)
        return True
    jdump(f, dict(r, pairs=keep, n=len(keep)))
    for p in gone:
        g = dst / "refined/figures" / Path(str(p.get("repro"))).name
        g.unlink(missing_ok=True)
        g.with_suffix(".csv").unlink(missing_ok=True)
    return True


def collect(src: Path, dst: Path):
    """One paper: best/ (accepted figures, frozen by the runner) -> refined/.  Returns the number of pairs, 0 when an
    earlier collection lost charts (its package must be written again), None when nothing changed."""
    def changed(x):
        return 0 if x else None
    if any(p.is_symlink() for p in src.rglob("*")):
        print(f"{src.name}: left out, the folder holds a symbolic link", file=sys.stderr)
        return None
    st = jload(src / "refine_status.json", {}) or {}
    best = {o: v for o, v in (jload(src / "best/best.json", {}) or {}).items() if v.get("pass")}
    if st.get("state") != "done" or not best:
        return changed(restamp(dst))
    out = dst / "refined.new"
    shutil.rmtree(out, ignore_errors=True)
    (out / "figures").mkdir(parents=True)
    (dst / "orig").mkdir(exist_ok=True)
    crops = jload(dst.parents[1] / "curation_v2/crops.json", {}) or {}
    seen = audit.verdicts(dst.parents[1] / f"curation_v2/provenance/{dst.name}.json", src)
    pairs, origs = [], []
    for orig, v in best.items():
        m, j = v["map"], v["judge"]
        au = seen.get(m["id"]) or {}
        if not audit.shown(au):
            print(f"{src.name} {m['id']}: left out, source audit: {au.get('verdict') or 'none yet'} ({au.get('free') or 0} tuned numbers)", file=sys.stderr)
            continue
        png = src / "best/figures" / Path(m["repro"]).name
        o = src / "paper/images" / Path(orig).name
        if not png.is_file() or not o.is_file():
            continue
        rule = (crops.get(dst.name) or {}).get(o.name)
        if rule is False:  # the original is a torn-off piece of a larger drawing: nothing to compare with
            continue
        shutil.copy2(png, out / "figures" / png.name)
        csv = src / "best/figures" / Path(str(m.get("data"))).name
        if not same_data(src / "figures" / csv.name, csv):  # accepted in an earlier round, and the final code no longer gives it
            print(f"{src.name} {m['id']}: left out, the final code gives other numbers", file=sys.stderr)
            (out / "figures" / png.name).unlink()
            continue
        if csv.is_file():
            shutil.copy2(csv, out / "figures" / csv.name)
        tmp = out / f"orig_{len(origs)}{o.suffix}"
        copy_crop(o, tmp, rule if isinstance(rule, list) else None)
        if isinstance(rule, dict) and rule.get("rotate"):
            turn(tmp, rule["rotate"])
            turn(out / "figures" / png.name, rule["rotate"])
        origs.append((tmp, dst / "orig" / o.name))
        sc = [j[d] for d in DIMS if isinstance(j.get(d), (int, float))]
        pairs.append({"id": m["id"], "repro": f"refined/figures/{png.name}", "orig": f"orig/{o.name}", "orig_label": m.get("orig_label"),
                      "title_zh": text(m.get("title_zh")), "caption_zh": text(m.get("caption_zh")), "note_zh": text(m.get("deviation_zh")), "why_zh": text(j.get("why_zh")),
                      "score": round(sum(sc) / len(sc), 1) if sc else None, "low": min(sc) if sc else None, "round": v.get("round"),
                      "audit": au["verdict"], "size": size(out / "figures" / png.name), "orig_size": size(tmp),
                      "series": [{k: s.get(k) for k in ("name", "source", "how")} for s in m.get("series") or [] if isinstance(s, dict)]})
    if not pairs:  # no chart left after the source audit: an earlier collection is withdrawn as well
        shutil.rmtree(out, ignore_errors=True)
        if any(v["map"]["id"] not in seen for v in best.values()):
            return changed(restamp(dst))
        if (dst / "refined").is_dir():
            shutil.rmtree(dst / "refined")
            print(f"{src.name}: withdrawn", file=sys.stderr)
            return 0
        return None
    pairs.sort(key=lambda p: order(p["orig_label"]))
    for f in sorted((src / "code").rglob("*")):
        rel = f.relative_to(src / "code")
        if f.is_file() and f.suffix.lower() in CODE_OK and "__pycache__" not in rel.parts and f.stat().st_size < 5_000_000:
            (out / "code" / rel).parent.mkdir(parents=True, exist_ok=True)
            if f.suffix.lower() in (".npz", ".npy", ".mat"):
                shutil.copy2(f, out / "code" / rel)
            else:
                (out / "code" / rel).write_text(pc.scrub_text(f.read_text(encoding="utf-8", errors="replace"))[0], encoding="utf-8")
    done = st.get("eval") == "done"
    for n in ("analysis.json", "checks.json", "env.json"):
        if done and (src / n).is_file():
            (out / n).write_text(pc.scrub_text((src / n).read_text(encoding="utf-8"))[0], encoding="utf-8")
    if (src / "NOTES.md").is_file():  # input sources, calibrated and assumed parameters, remaining differences
        t = pc.scrub_text((src / "NOTES.md").read_text(encoding="utf-8", errors="replace"))[0]
        (out / "NOTES.md").write_text(re.sub(r"(?m)^## Calibrated / assumed parameters.*$", "## 标定与假设参数", t), encoding="utf-8")
    if (out / "analysis.json").is_file():
        jdump(out / "analysis.json", mathml(jload(out / "analysis.json", {})))
    jdump(out / "refined.json", {"key": dst.name, "updated": st.get("updated"), "rounds": st.get("round"), "n": len(pairs), "evaluated": done, "pairs": pairs})
    for tmp, o in origs:
        tmp.replace(o)
    cur, old = dst / "refined", dst / "refined.old"
    shutil.rmtree(old, ignore_errors=True)
    if cur.is_dir():
        cur.rename(old)
    out.rename(cur)
    shutil.rmtree(old, ignore_errors=True)
    return len(pairs)


MAX_CSV = 2 * 1024 * 1024   # larger plotted data are written again by the code

README = """# 逐图复现代码

图形按论文原图的子图划分、坐标轴和图例绘制，曲线与柱形的数值全部由 `code/` 中的程序计算得到，`figures/` 中每张图附同名 CSV 数据（超过 2 MB 的不随包附带，运行代码即可生成）。

    pip install -r requirements.txt
    python code/run.py        # 重新计算并生成全部图
    python code/checks.py     # 重新计算四级评价中的数值（如有）

| 图 | 内容 | 与原图的差异 |
|---|---|---|
"""


def package(store: Path, dst: Path, key: str):
    """Put refined/ into the paper's existing download package (manifest rebuilt, every entry scanned again)."""
    z0, root = store / f"{key}.zip", f"{key}_repro"
    if not z0.is_file():
        return "no package"
    ref = dst / "refined"
    info = jload(ref / "refined.json", {}) or {}
    files = {}
    with zipfile.ZipFile(z0) as z:
        for i in z.infolist():
            rel = i.filename[len(root) + 1:]
            if not i.is_dir() and not rel.startswith("refined/") and rel != "MANIFEST.sha256":
                files[rel] = z.read(i)
    for f in sorted(ref.rglob("*")):
        if any(x.startswith(".") for x in f.relative_to(ref).parts):   # caches of a run
            continue
        if f.is_file() and f.name not in ("refined.json",) and not (f.suffix == ".csv" and f.parent.name == "figures" and f.stat().st_size > MAX_CSV):
            files["refined/" + f.relative_to(ref).as_posix()] = f.read_bytes()
    if not info.get("pairs"):
        return write_package(store, key, files, 0)
    env = jload(ref / "env.json", {}) or {}
    pk = env.get("packages") or {}
    if not pk:
        mods = set()
        for r, b in files.items():
            if r.startswith("refined/code/") and r.endswith(".py"):
                mods |= set(re.findall(r"^\s*(?:import|from)\s+(numpy|scipy|pandas|matplotlib|networkx|numba|pandapower)\b", b.decode("utf-8"), re.M))
        pk = dict.fromkeys(sorted(mods | {"numpy", "matplotlib"}))
    files["refined/requirements.txt"] = "".join(f"{k}=={v}\n" if v else f"{k}\n" for k, v in sorted(pk.items())).encode()
    md = README + "".join(f"| {p['orig_label']} | {p['title_zh'] or ''} | {(p['note_zh'] or '无').replace('|', '/')} |\n" for p in info.get("pairs") or [])
    files["refined/README.md"] = md.encode()
    return write_package(store, key, files, len(info["pairs"]))


def write_package(store: Path, key: str, files: dict, n: int):
    z0, root = store / f"{key}.zip", f"{key}_repro"
    files = {r: b for r, b in files.items() if not pc.entry_excluded(r) or r in ("LICENSE", "NOTICE")}
    files.pop("MANIFEST.sha256", None)
    note = "\n\n## 逐图复现\n"
    if "README.md" in files:   # the first page of the package leads to the charts shown on the site
        text = files["README.md"].decode("utf-8").split(note)[0]
        if n:
            text = text.rstrip("\n") + note + f"\n网站论文页展示的 {n} 张复现图及其代码在 `refined/`，运行方法见 `refined/README.md`。\n"
        files["README.md"] = text.encode("utf-8")
    files["MANIFEST.sha256"] = pc.manifest_text(files).encode("utf-8")
    part = store / f"{key}.zip.part"
    pc.write_zip(part, root, files)
    bad = pc.verify_zip(part, root)
    if bad:
        part.unlink()
        return f"rejected: {bad[:3]}"
    part.replace(z0)
    meta = jload(store / f"{key}.json", {}) or {}
    meta.update(bytes=z0.stat().st_size, sha256=pc.sha256_file(z0), files=len(files), refined=n)
    jdump(store / f"{key}.json", meta)
    return "ok"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--batch-root", required=True)
    ap.add_argument("--hosts", default="compute-host,gpu-host")
    ap.add_argument("--keys")
    ap.add_argument("--raw", required=True, help="scratch folder for the pulled server folders")
    ap.add_argument("--no-pull", action="store_true")
    ap.add_argument("--packages", action="store_true")
    a = ap.parse_args()
    root, keys = Path(a.batch_root), a.keys.split(",") if a.keys else None
    out = jload(root / "curation_v2/excluded.json") or {}  # e.g. a paper withdrawn by its publisher
    for h in a.hosts.split(","):
        raw = Path(a.raw) / h
        if not a.no_pull:
            pull(h, raw, keys)
        for src in sorted(raw.iterdir()):
            if keys and src.name not in keys or src.name in out:
                continue
            dst = root / "papers" / src.name
            k = collect(src, dst) if dst.is_dir() else None
            if a.packages or k == 0:  # a package must not keep a chart that was taken away
                if k is not None or (jload(root / f"packages/papers/{src.name}.json") or {}).get("refined"):
                    r = package(root / "packages/papers", dst, src.name)
                    if r != "ok":
                        print(f"{src.name}: package {r}")
    # counted from disk: a paper that is being improved keeps its earlier charts
    kept = [d for d in (jload(f) for f in sorted((root / "papers").glob("*/refined/refined.json"))) if isinstance(d, dict)]
    shown = [(d, [p for p in d.get("pairs") or [] if p.get("audit") in ("simulation", "calibrated")]) for d in kept]
    shown = [x for x in shown if x[1]]
    n, figs, ev = len(shown), sum(len(x[1]) for x in shown), sum(bool(x[0].get("evaluated")) for x in shown)
    print(f"{n} papers, {figs} figure pairs shown, {ev} with the evaluation record")


if __name__ == "__main__":
    main()
