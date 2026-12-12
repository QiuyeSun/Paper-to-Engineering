#!/usr/bin/env python3
"""Build the download packages of the v2 site (下载复现资料 per paper, 下载案例资料 per featured case).

    python3 tools/build_packages.py --papers WWQCZZ8S,JTZTDV3I_kimi [--ies134-data] [--out DIR]
    python3 tools/build_packages.py --all-papers --all-cases
    python3 tools/build_packages.py --cases case_heat_ring,case_h2_gas

Package store (read by the server route /files/<KEY>/package.zip and /files/_cases/<CASE_ID>/package.zip and by
export_snapshot.py):  <out>/papers/<KEY>.zip + <KEY>.json,  <out>/cases/<CASE_ID>.zip + <CASE_ID>.json
Meta json: {key|case, bytes, sha256, built, files, ies134_data, omitted [{path, reason}], source, round}.

Papers: the code only lives on the compute servers (the local mirror batch_runs/papers/<KEY>/ has no code), so the
stdlib-only packer package_core.py is piped over ssh into the server's ai4r-batch Python; it writes the zip under
~/ai4r-packages-20261127/ on that server (nothing else is written there), the zip is copied back with scp, its
sha256 checked and every entry re-scanned locally before it enters the store.  The best round comes from the local
status.json (cross-checked on the server).  --host-map auto: the hint in batch_runs/hosts.json first, then every
known host; the first that has papers/<KEY>/rounds/<best> wins.

Cases: built locally from batch_runs/solve/<job>/ (the case json's "job"), plus the case's verification simulation
from cases/engineering_sims/<case_id>/ under sim/ when the repository has one; dependency versions are asked from the
compute-host ai4r-batch environment (one ssh call; without it requirements.txt lists names only).

Contents and exclusion rules: package_core.py.  --ies134-data adds the IES134 data (case, conditions, reference, the
scenarios and baseline data the paper uses, its modified IES134 cases); the user approved its redistribution on
2026-11-27 with the credit in NOTICE (孙秋野等, 电力系统自动化 2026, DOI 10.7500/AEPS20250627005).  The README of a
paper also reports the blind-copy leak flags of its record (status.json blind_leaks) with their review status from
studio/batch/leak_reviewed.json.  Nothing is committed or pushed; existing run records are only read.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

FILE = Path(__file__).resolve()
HERE = FILE.parent
WEB = HERE.parent
REPO = WEB.parent.parent
sys.path.insert(0, str(HERE))
import package_core as pc  # noqa: E402

DEFAULT_BATCH = FILE.parents[4] / "batch_runs"
REMOTE_SCRATCH = "ai4r-packages-20261127"   # relative to the remote home; the only place written remotely
HOSTS = {
    "compute-host": {"python": "/home/user/miniforge3/envs/ai4r-batch/bin/python", "papers": "ai4r-batch/papers",
              "stdcases": "ai4r-batch/kit/stdcases", "sealed": "ai4r-batch-sealed/{key}/src_supplied"},
    "gpu-host": {"python": "/home/user/anaconda3/envs/ai4r-batch/bin/python", "papers": "ai4r-batch/papers",
                 "stdcases": "ai4r-batch/kit/stdcases", "sealed": "ai4r-batch-sealed/{key}/src_supplied"},
}
HOST_ALIAS = {"ef": "compute-host", "compute-host": "compute-host", "gpu-host": "gpu-host", "gpu-host": "gpu-host"}
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20"]
FINAL_OK = ("reproduced", "partial")


def log(msg):
    print(msg, flush=True)


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def iso_fix(s):
    return s[:-2] + ":" + s[-2:] if re.search(r"[+-]\d{4}$", s) else s


# ---- local facts ---------------------------------------------------------------------------------------------
def config_secrets():
    """String values of credential-like keys in studio/web/config.json (kept in memory only, never printed)."""
    out = []

    def rec(o, k=""):
        if isinstance(o, dict):
            for kk, v in o.items():
                rec(v, kk)
        elif isinstance(o, list):
            for v in o:
                rec(v, k)
        elif isinstance(o, str) and len(o) >= 12 and re.search(r"(?i)key|token|secret|passw", k):
            if not o.startswith(("http", "/", "~")) and " " not in o:
                out.append(o)
    rec(pc.jload(WEB / "config.json", {}) or {})
    return tuple(out)


def final_state(st):
    try:
        sys.path.insert(0, str(REPO))
        from studio.web.server import Store
        return Store.final_state(st)
    except Exception:
        bv = (st.get("best") or {}).get("verdict")
        return bv if bv in ("reproduced", "partial", "failed") else st.get("state")


def paper_meta(batch: Path, key: str):
    m = pc.jload(batch / "papers" / key / "src" / "meta.json", {}) or {}
    if not m:
        m = (pc.jload(batch / "papers" / key / "summary.json", {}) or {}).get("meta") or {}
    fill = (pc.jload(batch / "curation_v2" / "meta_fill.json", {}) or {}).get(key) or {}
    m = dict(m)
    for f in ("authors", "year", "venue", "doi", "title"):
        if not m.get(f) and fill.get(f):
            m[f] = fill[f]
    return {k: m.get(k) for k in ("key", "title", "year", "doi", "venue", "authors", "label", "variant_of",
                                  "agent_model", "agent_label")}


def withdrawn(batch: Path):
    """Papers withdrawn by their publisher: no package."""
    return pc.jload(Path(batch) / "curation_v2" / "withdrawn.json", {}) or {}


def all_paper_keys(batch: Path):
    keys, gone = [], withdrawn(batch)
    for d in sorted((batch / "papers").iterdir()):
        if not d.is_dir() or d.name in gone or d.name.startswith("up_"):   # visitor uploads are not library papers
            continue
        st = pc.jload(d / "status.json", {}) or {}
        if st and final_state(st) in FINAL_OK:
            keys.append(d.name)
    return keys


# ---- remote --------------------------------------------------------------------------------------------------
def ssh(host, cmd, input_=None, timeout=900):
    return subprocess.run(SSH + [host, cmd], input=input_, capture_output=True, text=True, timeout=timeout)


def probe_hosts(pairs, hints):
    """pairs [(key, tag)] -> {key: host}: a host that has papers/<key>/rounds/<tag>/; the hosts.json hint wins when
    several have it."""
    has = {}
    for host, cfg in HOSTS.items():
        script = "\n".join(f'test -d "$HOME/{cfg["papers"]}/{k}/rounds/{t}" && echo "HAS {k}"' for k, t in pairs) + "\ntrue\n"
        try:
            r = ssh(host, "bash -s", script, timeout=120)
        except Exception as e:
            log(f"[hosts] {host} unreachable: {type(e).__name__}")
            continue
        for ln in r.stdout.splitlines():
            if ln.startswith("HAS "):
                has.setdefault(ln.split()[1], []).append(host)
    found = {}
    for k, _ in pairs:
        hs = has.get(k) or []
        hint = HOST_ALIAS.get(str(hints.get(k) or ""))
        if hs:
            found[k] = hint if hint in hs else hs[0]
    return found


def remote_versions(mods, host="compute-host"):
    """{module: (dist, version)} resolved in the server's ai4r-batch environment."""
    if not mods:
        return {}
    src = (Path(pc.__file__).read_text(encoding="utf-8") + "\nimport json as _j\n"
           f"print('VERS ' + _j.dumps(resolve_versions({sorted(mods)!r})))\n")
    try:
        r = ssh(host, f"{HOSTS[host]['python']} -I -B -", src, timeout=120)
        line = next(ln for ln in r.stdout.splitlines() if ln.startswith("VERS "))
        return {k: tuple(v) for k, v in json.loads(line[5:]).items()}
    except Exception as e:
        log(f"[versions] remote lookup failed ({type(e).__name__}); requirements list names only")
        return {m: (pc.DIST_ALIAS.get(m, m), None) for m in mods}


def leak_reviews(key: str):
    """{target id: audit note} of the blind-leak flags an audit found to be coincidences (studio/batch)."""
    d = pc.jload(REPO / "studio" / "batch" / "leak_reviewed.json", {}) or {}
    v = d.get(key) if isinstance(d, dict) else None
    return {str(k): str(n) for k, n in v.items()} if isinstance(v, dict) else {}


def build_paper_remote(batch: Path, out: Path, key: str, host: str, ies134_data: bool, secrets, license_text: str):
    st = pc.jload(batch / "papers" / key / "status.json", {}) or {}
    best = st.get("best") or {}
    meta = paper_meta(batch, key)
    hc = HOSTS[host]
    cfg = {"key": key, "paper_dir": f"{hc['papers']}/{key}", "stdcases_dir": hc["stdcases"],
           "sealed_dir": hc["sealed"].format(key=key), "out_zip": f"{REMOTE_SCRATCH}/{key}.zip",
           "best": {k: best.get(k) for k in ("tag", "tier", "verdict", "score", "n_ok", "n")},
           "final": final_state(st), "ies_applicable": st.get("ies_applicable"), "ies_state": st.get("ies_state"),
           "meta": meta,
           "variant_zh": meta.get("agent_label") if meta.get("variant_of") else None,
           "ies134_data": ies134_data, "license_text": license_text,
           "blind_leaks": [x for x in st.get("blind_leaks") or [] if isinstance(x, dict)],
           "leak_reviewed": leak_reviews(key),
           "env_label": "计算服务器 ai4r-batch 环境"}
    b64 = base64.b64encode(json.dumps(cfg, ensure_ascii=False).encode("utf-8")).decode("ascii")
    script = Path(pc.__file__).read_text(encoding="utf-8") + f"\n\nremote_main({b64!r})\n"
    t0 = time.time()
    r = ssh(host, f"mkdir -p \"$HOME/{REMOTE_SCRATCH}\" && {hc['python']} -I -B -", script, timeout=1800)
    line = next((ln for ln in r.stdout.splitlines() if ln.startswith("PKGRESULT ")), None)
    if r.returncode or not line:
        tail = "\n".join((r.stderr or "").splitlines()[-8:])
        raise RuntimeError(f"remote packer failed on {host} (rc {r.returncode}): {pc.scrub_text(tail)[0]}")
    res = json.loads(line[len("PKGRESULT "):])
    if res.get("problems"):
        raise RuntimeError(f"remote verification problems: {res['problems'][:5]}")
    dest_dir = out / "papers"
    dest_dir.mkdir(parents=True, exist_ok=True)
    part = dest_dir / f"{key}.zip.part"
    cp = subprocess.run(["scp", "-q", "-o", "BatchMode=yes", f"{host}:{REMOTE_SCRATCH}/{key}.zip", str(part)],
                        capture_output=True, text=True, timeout=900)
    if cp.returncode:
        raise RuntimeError(f"scp failed: {cp.stderr.strip()[:300]}")
    sha = pc.sha256_file(part)
    if sha != res["sha256"]:
        part.unlink()
        raise RuntimeError(f"sha256 mismatch after copy ({sha} != {res['sha256']})")
    probs = pc.verify_zip(part, f"{key}_repro", secrets=secrets)
    if probs:
        part.unlink()
        raise RuntimeError(f"local verification failed: {probs[:5]}")
    os.replace(part, dest_dir / f"{key}.zip")
    meta_out = {"key": key, "bytes": res["bytes"], "sha256": sha, "built": iso_fix(now_iso()), "files": res["files"],
                "ies134_data": bool(res.get("ies134_data")), "omitted": res["omitted"], "source": pc.SOURCE_LABEL,
                "round": res.get("round")}
    (dest_dir / f"{key}.json").write_text(json.dumps(meta_out, ensure_ascii=False, indent=1), encoding="utf-8")
    res["wall_s"] = round(time.time() - t0, 1)
    res["host"] = host
    return res


# ---- cases ---------------------------------------------------------------------------------------------------
def newest_points(repo: Path):
    files = sorted((repo / "studio" / "solve" / "curation").glob("problem_points_*.json"))
    return (pc.jload(files[-1], {}) or {}) if files else {}


def newest_titles(repo: Path):
    """Standardised case titles (研究对象/场景：计算方法), the same file the web API uses."""
    files = sorted((repo / "studio" / "solve" / "curation").glob("case_titles_*.json"))
    return (pc.jload(files[-1], {}) or {}) if files else {}


def build_case_local(batch: Path, out: Path, cid: str, points_all: dict, secrets, license_text: str, vers_cache):
    case = pc.jload(batch / "solver" / "cases" / f"{cid}.json")
    if not isinstance(case, dict) or not case.get("job"):
        raise RuntimeError(f"case {cid}: no case json or no job")
    title = newest_titles(Path(__file__).resolve().parents[3]).get(cid)
    if title:
        case = dict(case, title=title)
    job = batch / "solve" / case["job"]
    if not job.is_dir():
        raise RuntimeError(f"case {cid}: solve job {case['job']} not found locally")
    pts = points_all.get(cid) or points_all.get(re.sub(r"_(kimi|ds)$", "", cid)) or {}
    stage = {}
    for d in (job / "work" / "stage").glob("*") if (job / "work" / "stage").is_dir() else []:
        stage[d.name] = paper_meta(batch, d.name)

    def vfn(mods):
        missing = [m for m in mods if m not in vers_cache]
        if missing:
            vers_cache.update(remote_versions(missing))
        return {m: vers_cache.get(m, (pc.DIST_ALIAS.get(m, m), None)) for m in mods}
    dest_dir = out / "cases"
    dest_dir.mkdir(parents=True, exist_ok=True)
    part = dest_dir / f"{cid}.zip.part"
    sim_dir = REPO / "cases" / "engineering_sims" / cid   # 仿真验证 (sim/ in the package), when the case has one
    res = pc.build_case(case, job, pts, part, license_text, versions_fn=vfn, stage_meta=stage, secrets=secrets,
                        sim_dir=sim_dir if sim_dir.is_dir() else None)
    if res["problems"]:
        part.unlink()
        raise RuntimeError(f"verification failed: {res['problems'][:5]}")
    os.replace(part, dest_dir / f"{cid}.zip")
    meta_out = {"case": cid, "bytes": res["bytes"], "sha256": res["sha256"], "built": iso_fix(now_iso()),
                "files": res["files"], "ies134_data": bool(res.get("ies134_data")), "omitted": res["omitted"],
                "source": pc.SOURCE_LABEL_CASE, "sim": res.get("sim_status")}
    (dest_dir / f"{cid}.json").write_text(json.dumps(meta_out, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--papers", help="comma-separated paper keys (variants such as JTZTDV3I_kimi allowed)")
    g.add_argument("--all-papers", action="store_true", help="every paper whose final verdict is reproduced/partial")
    g2 = ap.add_mutually_exclusive_group()
    g2.add_argument("--cases", help="comma-separated case ids")
    g2.add_argument("--all-cases", action="store_true", help="the featured cases (solver/cases/featured.json)")
    ap.add_argument("--ies134-data", action="store_true",
                    help="include the IES134 data in the paper packages (approved 2026-11-27; NOTICE carries the credit)")
    ap.add_argument("--out", default=str(DEFAULT_BATCH / "packages"))
    ap.add_argument("--batch-root", default=str(DEFAULT_BATCH))
    ap.add_argument("--host-map", default="auto", help="auto, or KEY=host,KEY=host")
    ap.add_argument("--report", help="write the build report (json) to this path")
    a = ap.parse_args(argv)
    batch, out = Path(a.batch_root), Path(a.out)
    license_text = (REPO / "LICENSE").read_text(encoding="utf-8")
    secrets = config_secrets()
    report = {"built": iso_fix(now_iso()), "papers": [], "cases": [], "errors": []}

    keys = [k.strip() for k in a.papers.split(",") if k.strip() and k.strip() not in withdrawn(batch)] if a.papers else (all_paper_keys(batch) if a.all_papers else [])
    if keys:
        bad = [k for k in keys if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,80}", k) or ".." in k]
        if bad:
            sys.exit(f"bad keys: {bad}")
        pairs = []
        for k in keys:
            st = pc.jload(batch / "papers" / k / "status.json", {}) or {}
            tag = (st.get("best") or {}).get("tag")
            if not tag:
                report["errors"].append({"key": k, "error": "no best round in the local status.json"})
                continue
            if final_state(st) not in FINAL_OK:
                report["errors"].append({"key": k, "error": f"final verdict {final_state(st)}"})
                continue
            pairs.append((k, tag))
        if a.host_map == "auto":
            hints = pc.jload(batch / "hosts.json", {}) or {}
            hmap = probe_hosts(pairs, hints)
        else:
            hmap = {kv.split("=")[0]: HOST_ALIAS.get(kv.split("=")[1], kv.split("=")[1]) for kv in a.host_map.split(",")}
        for k, tag in pairs:
            host = hmap.get(k)
            if host not in HOSTS:
                report["errors"].append({"key": k, "error": f"round {tag} not found on any host"})
                log(f"[paper] {k}: round {tag} not found on any host")
                continue
            try:
                res = build_paper_remote(batch, out, k, host, a.ies134_data, secrets, license_text)
            except Exception as e:
                report["errors"].append({"key": k, "error": str(e)[:500]})
                log(f"[paper] {k}: FAILED {e}")
                continue
            report["papers"].append({x: res.get(x) for x in ("key", "host", "round", "bytes", "uncompressed", "files",
                                                             "sha256", "omitted", "scrubbed", "notes",
                                                             "requirements", "requirements_dropped", "ies134_data",
                                                             "wall_s")})
            log(f"[paper] {k}: {res['bytes'] / 1048576:.2f} MB zip ({res['uncompressed'] / 1048576:.1f} MB), "
                f"{res['files']} files, {len(res['omitted'])} omitted, round {res['round']}, {host}")

    cids = [c.strip() for c in a.cases.split(",") if c.strip()] if a.cases else (
        pc.jload(batch / "solver" / "cases" / "featured.json", []) if a.all_cases else [])
    if cids:
        pts = newest_points(REPO)
        vcache = {}
        for cid in cids:
            if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,80}", cid):
                report["errors"].append({"case": cid, "error": "bad id"})
                continue
            try:
                res = build_case_local(batch, out, cid, pts, secrets, license_text, vcache)
            except Exception as e:
                report["errors"].append({"case": cid, "error": str(e)[:500]})
                log(f"[case] {cid}: FAILED {e}")
                continue
            report["cases"].append({x: res.get(x) for x in ("case", "bytes", "uncompressed", "files", "sha256",
                                                            "omitted", "scrubbed", "n_code", "n_figures", "staged",
                                                            "attachments", "digitised", "requirements_dropped",
                                                            "n_sim", "sim_status")})
            log(f"[case] {cid}: {res['bytes'] / 1048576:.2f} MB zip, {res['files']} files "
                f"({res['n_figures']} figures, {res['n_code']} code, {res['n_sim']} sim), {len(res['omitted'])} omitted")
    if a.report:
        Path(a.report).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    if report["errors"]:
        log(f"[done] {len(report['errors'])} error(s): " + json.dumps(report["errors"], ensure_ascii=False)[:2000])
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
