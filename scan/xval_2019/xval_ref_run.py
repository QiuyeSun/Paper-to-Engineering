"""Run ref-v1 (Octave) on many rows of a year inputs .mat and collect the full states (xval_common.LAYOUT).

usage: python -I xval_ref_run.py --inputs year_Y26.mat --spec corrected --out ref_corrected.npz --work DIR
                                 [--rows rows.txt | --n-rows 35040] [--chunk 146] [--parallel 20]
                                 [--save-rows rows.txt --ws-dir DIR] [--per-row-timeout 60] [--label NAME]
       python -I xval_ref_run.py merge --base ref_legacy_tight.npz --patch ref_legacy_tight_cap50k.npz
                                 --rows rows.txt --out ref_legacy_tight_merged.npz --why TEXT [--spec-override TEXT]
Each chunk is one Octave process (scan/xval_2019/xval_ref_dump.m) holding one host-wide job slot
(${AI4R_SLOT_DIR:-/tmp/ai4r_slots_$USER}, the same files as ies134.refv1 and the bash tools), with its own TMPDIR,
one BLAS thread and an external timeout (process-tree kill). Rows that did not run (timeout, crash of the process)
keep status 3 and are listed in the meta record.
Resume: a finished chunk (chunks/cNNNNN.mat) is kept only if its key file (cNNNNN.key.json, written after the chunk
finished with exit 0) equals the key of the current run and the chunk file still has the sha256 recorded in it. The
key holds: sha256 of the inputs .mat, the validated spec (ies134.refv1.load_spec), the LF sha256 of every ref-v1
engine file and of xval_ref_dump.m, the Demo data sha256, the Octave executable and MATPOWER root and their versions
(OCTAVE_VERSION and mpver() of the running installation, read by one short Octave call at the start, so an in-place
upgrade invalidates every kept chunk), the chunk's rows and the workspace options. A chunk without a key, with another
key or with other content is moved aside (cNNNNN.stale.mat) and rerun. After all chunks: every chunk must report the
engine sha256 of the current ref_v1_engine.m, its own rows and the running Octave and MATPOWER versions, and all chunks
must share one cfg_json; otherwise the run stops (exit 2), the offending chunks are moved aside and nothing is written.
The meta record holds the spec as content (never a path), the resume counts and the run key.
merge: replace the given rows (1-based) of --base by those of --patch (all arrays), e.g. rows rerun with a larger
iteration cap. Base and patch must have the same inputs and engine sha256, and the patch spec must equal the base spec
apart from 'cap' (the specs are taken from the metas: run_key.spec, else the recorded spec if it can be loaded); if
that cannot be shown, the merge stops unless --spec-override gives the reason, which is recorded. The meta record keeps
the base meta and adds 'merged' (rows, patch file, patch spec as content, base spec, reason, override).
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(HERE))
from ies134 import refv1  # noqa: E402
import xval_common as xc  # noqa: E402


ENGINE_FILES = sorted((REPO / "adapters" / "octave" / "ref_v1").glob("*.m")) + [HERE / "xval_ref_dump.m"]


def spec_content(spec: str):
    """The validated spec as data (profile name, JSON text or JSON file all become the same dict)."""
    return refv1.load_spec(spec)


def run_key(inputs: str, spec: str, exe: str, mp_root, ws_dir, save_rows, versions: dict) -> dict:
    """Everything a finished chunk depends on, except its rows (added per chunk) and its own sha256 (added when it
    finished). versions: probe_versions() of the running installation."""
    return {"inputs_sha256": xc.sha256_file(inputs), "spec": spec_content(spec),
            "engine_code_sha256": xc.files_sha256(ENGINE_FILES), "demo_sha256": xc.demo_hashes(),
            "octave_exe": str(exe), "matpower_root": str(mp_root),
            "octave_version": str(versions["octave_version"]), "matpower_version": str(versions["matpower_version"]),
            "ws_dir": str(Path(ws_dir).resolve()) if ws_dir else "",
            "save_rows_sha256": xc.sha256_file(save_rows) if save_rows else ""}


def probe_versions(exe: str, mp_root, timeout: float = 300.0) -> dict:
    """OCTAVE_VERSION and mpver() of the running installation, by the same expressions xval_ref_dump.m stores in every
    chunk (one short Octave call holding a job slot)."""
    with refv1.Slot() as slot, tempfile.TemporaryDirectory(prefix="xval_ver_") as tmp:
        env = refv1.octave_env(exe, mp_root, Path(tmp), threads=1, slot=slot)
        call = (f"addpath({refv1.octave_str(REPO / 'adapters' / 'octave' / 'ref_v1')}); ref_v1_setup(); "
                "printf('XVAL_VERSIONS|%s|%s\\n', OCTAVE_VERSION, mpver());")
        log = Path(tmp) / "versions.log"
        with open(log, "w", encoding="utf-8") as fh:
            p = refv1._popen([exe, *refv1.octave_args(exe), "--eval", call], cwd=tmp, env=env, stdout=fh, stderr=subprocess.STDOUT)
            try:
                rc = p.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                refv1.kill_tree(p)
                raise SystemExit("Octave version probe timed out")
        out = log.read_text(encoding="utf-8", errors="replace")
    for line in out.splitlines():
        if line.startswith("XVAL_VERSIONS|"):
            _tag, octv, mpv = line.strip().split("|", 2)
            return {"octave_version": octv, "matpower_version": mpv}
    raise SystemExit(f"could not read the Octave / MATPOWER versions (exit {rc}): {out[-800:]}")


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_json_atomic(path, obj):
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps(obj, sort_keys=True, default=str), encoding="utf-8")
    os.replace(tmp, path)


def set_aside(out_mat) -> None:
    """Move a chunk that cannot be reused out of the way (kept for inspection, never merged)."""
    om = Path(out_mat)
    if om.exists():
        os.replace(om, om.with_suffix(".stale.mat"))
    k = om.with_suffix(".key.json")
    if k.exists():
        os.replace(k, om.with_suffix(".stale.key.json"))


def chunk_reusable(out_mat, key: dict) -> str:
    """'kept' (same key and the chunk file still has the sha256 recorded with the key), 'stale' (no key, another key
    or other content; moved aside) or 'missing'."""
    om = Path(out_mat)
    if not om.exists():
        return "missing"
    old = _read_json(om.with_suffix(".key.json"))
    if isinstance(old, dict):
        sha = old.pop("chunk_sha256", None)
        if old == json.loads(json.dumps(key, sort_keys=True, default=str)) and sha and sha == xc.sha256_file(om):
            return "kept"
    set_aside(om)
    return "stale"


def run_chunk(exe, mp_root, inputs, rows_file, spec, out_mat, ws_dir, save_file, timeout, log, key=None):
    if key is not None:
        st = chunk_reusable(out_mat, key)
        if st == "kept":
            return "kept"
    elif Path(out_mat).exists():
        return "kept"
    with refv1.Slot() as slot, tempfile.TemporaryDirectory(prefix="xval_ref_") as tmp:
        env = refv1.octave_env(exe, mp_root, Path(tmp), threads=1, slot=slot)
        call = (f"addpath({refv1.octave_str(HERE)}); xval_ref_dump({refv1.octave_str(inputs)}, "
                f"{refv1.octave_str(rows_file)}, {refv1.octave_str(spec)}, {refv1.octave_str(out_mat)}, "
                f"{refv1.octave_str(ws_dir or '')}, {refv1.octave_str(save_file or '')});")
        with open(log, "w", encoding="utf-8") as fh:
            p = refv1._popen([exe, *refv1.octave_args(exe), "--eval", call], cwd=tmp, env=env, stdout=fh, stderr=subprocess.STDOUT)
            try:
                rc = p.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                refv1.kill_tree(p)
                return "timeout"
    if rc == 0 and Path(out_mat).exists():
        if key is not None:                          # the key binds the finished chunk's content
            _write_json_atomic(Path(out_mat).with_suffix(".key.json"), dict(key, chunk_sha256=xc.sha256_file(out_mat)))
        return "ok"
    return f"exit {rc}"


def check_chunks(chunk_mats: dict, engine_sha: str, versions: dict | None = None) -> tuple:
    """Consistency of the chunk files that would be merged: {tag: (mat, rows)} -> (problems {tag: why}, info).
    Every chunk must report the current engine sha256, exactly its rows and (versions given) the running Octave and
    MATPOWER versions; cfg_json, Octave and MATPOWER versions must be one value over all chunks (a mixture = chunks
    of different runs)."""
    import scipy.io as sio
    probs, vals = {}, {}
    for tag, (f, rows) in chunk_mats.items():
        M = sio.loadmat(f, squeeze_me=False, chars_as_strings=True)
        got_rows = np.asarray(M["row"], int).ravel().tolist()
        if got_rows != list(rows):
            probs[tag] = "rows differ from the chunk's row list"
        eng = str(np.asarray(M["engine_sha256"]).ravel()[0]) if np.size(M.get("engine_sha256", [])) else ""
        if eng != engine_sha:
            probs[tag] = f"engine sha256 {eng[:12] or 'missing'} != current {engine_sha[:12]}"
        for k in ("cfg_json", "octave_version", "matpower_version"):
            v = str(np.asarray(M[k]).ravel()[0]) if k in M and np.size(M[k]) else ""
            vals.setdefault(k, {}).setdefault(v, []).append(tag)
            if versions and k in versions and v != str(versions[k]):
                probs.setdefault(tag, f"{k} {v or 'missing'} != running {versions[k]}")
    for k, d in vals.items():
        if len(d) > 1:                               # the minority values are the odd ones out
            major = max(d, key=lambda v: len(d[v]))
            for v, tags in d.items():
                if v != major:
                    for t in tags:
                        probs.setdefault(t, f"{k} differs from the other chunks")
    return probs, {k: sorted(d) for k, d in vals.items()}


def merge(chunk_mats, n_rows) -> tuple:
    import scipy.io as sio
    arr = xc.empty(n_rows)
    arr["HS1_main"] = np.full(n_rows, np.nan)
    arr["gas_complex"] = np.full(n_rows, np.nan)
    arr["omega_min"] = np.full(n_rows, np.nan)
    arr["m_damped_gap"] = np.full(n_rows, np.nan)
    errors, info = {}, {}
    for f in chunk_mats:
        M = sio.loadmat(f, squeeze_me=False, chars_as_strings=True)
        rows = np.asarray(M["row"], int).ravel() - 1
        for k in arr:
            if k not in M:
                continue
            v = np.asarray(M[k], float)
            if arr[k].ndim == 1:
                arr[k][rows] = v.ravel()
            else:
                arr[k][rows, :] = v.reshape(len(rows), -1)
        for j, r in enumerate(rows):
            e = M["err"][j, 0]
            e = str(e[0]) if np.size(e) else ""
            if e:
                errors[int(r)] = e
        for k in ("cfg_json", "engine_sha256", "octave_version", "matpower_version"):
            info.setdefault(k, set()).add(str(np.asarray(M[k]).ravel()[0]) if np.size(M[k]) else "")
    return arr, errors, {k: sorted(v) for k, v in info.items()}


def meta_spec(meta: dict):
    """The spec of a run as validated content: run_key.spec (current runs), else the recorded spec if it loads (a
    dict, a profile name, JSON text or a JSON file that still exists); None if it cannot be established."""
    rk = (meta.get("run_key") or {}).get("spec")
    if isinstance(rk, dict):
        return rk
    try:
        return refv1.load_spec(meta.get("spec")) if meta.get("spec") is not None else None
    except (OSError, ValueError, TypeError, refv1.RefV1Error):
        return None


def spec_name(spec) -> str | None:
    """A recorded spec argument without its directory (no host paths in a meta record)."""
    if spec is None or isinstance(spec, dict) or str(spec).lstrip().startswith("{"):
        return spec
    return Path(str(spec)).name


def merge_main(argv) -> int:
    ap = argparse.ArgumentParser(prog="xval_ref_run.py merge")
    ap.add_argument("--base", required=True)
    ap.add_argument("--patch", required=True)
    ap.add_argument("--rows", required=True, help="text file of 1-based rows to take from --patch")
    ap.add_argument("--out", required=True)
    ap.add_argument("--why", required=True)
    ap.add_argument("--spec-override", help="merge although the patch spec is not shown to equal the base spec apart "
                                            "from 'cap'; the text is recorded in meta merged.spec_override")
    a = ap.parse_args(argv)
    B, mb = xc.load_npz(a.base)
    P, mp = xc.load_npz(a.patch)
    rows = np.loadtxt(a.rows, dtype=int, ndmin=1)
    sel = rows - 1
    if set(B) != set(P) or any(B[k].shape != P[k].shape for k in B):
        raise SystemExit("base and patch have different arrays or shapes")
    if mb.get("inputs_sha256") != mp.get("inputs_sha256"):
        raise SystemExit("base and patch were run on different inputs (inputs_sha256)")
    if (mb.get("octave") or {}).get("engine_sha256") != (mp.get("octave") or {}).get("engine_sha256"):
        raise SystemExit("base and patch were run by different ref-v1 engines (engine_sha256)")
    sb, sp = meta_spec(mb), meta_spec(mp)
    no_cap = (lambda s_: {k: v for k, v in s_.items() if k != "cap"})
    if sb is None or sp is None:
        why = "the " + " and ".join(n for n, s_ in (("base", sb), ("patch", sp)) if s_ is None) + " spec cannot be established"
    elif no_cap(sb) != no_cap(sp):
        why = "the patch spec differs from the base spec beyond 'cap': " + ", ".join(
            sorted(k for k in set(sb) | set(sp) if k != "cap" and sb.get(k) != sp.get(k)))
    else:
        why = None
    if why and not a.spec_override:
        raise SystemExit(f"{why}; give --spec-override TEXT to merge anyway (recorded)")
    bad = [int(r) for r in rows if P["status"][r - 1] != 0]
    if bad:
        raise SystemExit(f"patch rows not converged: {len(bad)}")
    for k in B:
        B[k][sel] = P[k][sel]
    meta = dict(mb)
    meta["spec"] = sb if sb is not None else spec_name(mb.get("spec"))   # content; never a host path
    meta["merged"] = {"rows_replaced_1based": [int(r) for r in rows], "from": Path(a.patch).name,
                      "spec": sp, "spec_arg": spec_name(mp.get("spec_arg", mp.get("spec"))), "base_spec": sb,
                      "spec_check": why or "patch spec == base spec apart from 'cap'",
                      "spec_override": a.spec_override if why else None,
                      "patch_label": mp.get("label"), "why": a.why,
                      "patch_cfg_json": (mp.get("octave") or {}).get("cfg_json"),
                      "merge_code_sha256": xc.loaded_code_hashes()}
    meta["errors"] = {k: v for k, v in (mb.get("errors") or {}).items() if int(k) not in set(rows.tolist())}
    xc.save_npz(a.out, B, meta)
    print(json.dumps({"out": a.out, "rows_replaced": len(rows), "converged": int(np.sum(B["status"] == 0)),
                      "n": int(len(B["status"]))}))
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] == "merge":
        return merge_main(argv[1:])
    ap = argparse.ArgumentParser()
    ap.add_argument("--inputs", required=True)
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--rows", help="text file of 1-based rows (default: all)")
    ap.add_argument("--n-rows", type=int, default=35040)
    ap.add_argument("--chunk", type=int, default=146)
    ap.add_argument("--parallel", type=int, default=20)
    ap.add_argument("--save-rows")
    ap.add_argument("--ws-dir")
    ap.add_argument("--per-row-timeout", type=float, default=60.0)
    ap.add_argument("--label", default="")
    a = ap.parse_args(argv)
    t_start = time.time()
    work = Path(a.work).resolve()
    (work / "chunks").mkdir(parents=True, exist_ok=True)
    rows = (np.loadtxt(a.rows, dtype=int, ndmin=1).tolist() if a.rows else list(range(1, a.n_rows + 1)))
    exe = refv1.find_octave()
    mp_root = refv1.matpower()
    versions = probe_versions(exe, mp_root)
    jobs = []
    for c in range(0, len(rows), a.chunk):
        part = rows[c:c + a.chunk]
        tag = f"c{c // a.chunk:05d}"
        rf = work / "chunks" / f"{tag}.txt"
        rf.write_text("\n".join(str(r) for r in part) + "\n", encoding="utf-8")
        jobs.append((tag, rf, work / "chunks" / f"{tag}.mat", len(part)))
    spec = a.spec if a.spec in ("asis", "legacy", "corrected") or a.spec.startswith("{") else str(Path(a.spec).resolve())
    inputs = str(Path(a.inputs).resolve())
    base_key = run_key(inputs, spec, exe, mp_root, a.ws_dir, a.save_rows, versions)
    resume = {"kept": 0, "stale_rerun": 0, "ran": 0}

    def go(job):
        tag, rf, om, k = job
        key = dict(base_key, rows=[int(x) for x in rf.read_text(encoding="utf-8").split()])
        st = run_chunk(exe, mp_root, inputs, str(rf), spec, str(om), a.ws_dir and str(Path(a.ws_dir).resolve()),
                       a.save_rows and str(Path(a.save_rows).resolve()), 120 + a.per_row_timeout * k,
                       str(work / "chunks" / f"{tag}.log"), key=key)
        time.sleep(0.2)                      # let other pollers of the shared slots in between chunks
        return tag, st

    stale_before = {tag for tag, _rf, om, _k in jobs if om.exists()}
    with ThreadPoolExecutor(max_workers=a.parallel) as ex:
        status = dict(ex.map(go, jobs))
    resume["kept"] = sum(1 for s in status.values() if s == "kept")
    resume["stale_rerun"] = sum(1 for t, s in status.items() if s != "kept" and t in stale_before)
    resume["ran"] = sum(1 for s in status.values() if s != "kept")
    bad = {t: s for t, s in status.items() if s not in ("ok", "kept")}
    engine_sha = xc.sha256_text_lf(REPO / "adapters" / "octave" / "ref_v1" / "ref_v1_engine.m")
    have = {tag: (om, [int(x) for x in rf.read_text(encoding="utf-8").split()]) for tag, rf, om, _k in jobs if om.exists()}
    probs, _vals = check_chunks(have, engine_sha, versions)
    if probs:
        for tag in probs:
            set_aside(have[tag][0])
        print(json.dumps({"error": "inconsistent chunks (set aside; rerun to redo them)", "chunks": probs}))
        return 2
    mats = [om for _t, _rf, om, _k in jobs if om.exists()]
    arr, errors, info = merge(mats, a.n_rows)
    sel = np.array(rows) - 1
    meta = {"engine": "ref-v1", "label": a.label, "spec": base_key["spec"], "spec_arg": spec_name(a.spec),
            "inputs": Path(inputs).name,
            "inputs_sha256": base_key["inputs_sha256"], "rows_requested": len(rows), "chunk_status_bad": bad,
            "resume": resume, "run_key": {k: v for k, v in base_key.items() if k not in ("octave_exe", "matpower_root", "ws_dir")},
            "rows_not_run": [int(r) + 1 for r in sel[arr["status"][sel] == 3]],
            "errors": {str(k + 1): v for k, v in sorted(errors.items())},
            "octave": info, "host": socket.gethostname(), "wall_s": time.time() - t_start,
            "code_sha256": xc.code_hashes(), "demo_sha256": xc.demo_hashes(), "env": xc.env_record(),
            "row_index": "row r of every array = 1-based dataset row r+1 (timestamps in the inputs file)"}
    xc.save_npz(a.out, arr, meta)
    st = arr["status"][sel]
    print(json.dumps({"out": a.out, "n": int(len(sel)), "converged": int(np.sum(st == 0)), "failed": int(np.sum(st == 1)),
                      "crash": int(np.sum(st == 2)), "not_run": int(np.sum(st == 3)), "bad_chunks": bad,
                      "wall_s": round(time.time() - t_start, 1)}))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
