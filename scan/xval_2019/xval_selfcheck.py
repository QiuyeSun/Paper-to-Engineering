"""Self-check of the scan/xval_2019 bookkeeping on synthetic data (no Octave, no engine solve, a few seconds).

usage: python -I xval_selfcheck.py [--keep DIR]
Checks (8), each on made-up arrays in a temporary directory:
  compare     structural disagreements are listed in full (more than the old cut of 50) and all count as outliers;
              xval_summarize excludes exactly those rows, and refuses an old-format file it cannot map completely
  csv         the docs tables written by xval_summarize carry months, never timestamps
  limits      T3-L-GASP is evaluated on the gauge and the absolute basis (gauge + p_offset_kPa); the earlier bit
              positions do not move, the absolute basis is the last bit
  resume      xval_ref_run keeps a finished chunk only with an identical key (inputs, spec, engine files, Demo, rows,
              Octave and MATPOWER versions, ...) and an unchanged chunk file (sha256 in the key), sets aside unkeyed,
              foreign or replaced chunks, and rejects chunk files with another engine sha256, other rows, a cfg_json
              mixture or Octave / MATPOWER versions other than the running ones
  merge       xval_ref_run merge replaces exactly the given rows; refuses other inputs or engines and a patch spec
              that differs from the base spec beyond 'cap' or cannot be established, unless --spec-override (recorded)
  select      xval_branch select writes the probe list (non-MH1 + MH1 with a small active flow) and the donors
  revise      xval_dataset revise on a revision-0 layout: carrier files byte-identical, system.npz changes only in
              limit_bits, manifest revision 1 with build provenance and code sha256, the manifest validates against
              the full schema.json, verify passes, a second revise changes nothing, a tampered file stops it;
              transactional: a refusal in the second profile, a missing --backup-dir or a failing final move leave
              every file as it was; a later revise (here: an old schema.json) describes only what it changed
  build       xval_dataset build on synthetic runs records the sha256 of its own loaded code, of every input it read
              and of schema.json, validates against the full schema, evaluates both T3-L-GASP bases, takes the ref-v1
              spec from run_key and refuses a spec that is only a file path, refuses un-gated or old-format
              --alternate files, and a revise of the fresh build changes nothing (skipped when the Demo data are absent)
Schema validation uses jsonschema (Draft 2020-12) when it is installed, else a built-in validator of the keywords
schema.json uses (type, required, properties, additionalProperties, items, enum, const, pattern, minimum).
Prints one JSON line {check: "ok" | error}; exit status 1 if any check fails.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
for p in (REPO, REPO / "iescore", HERE):
    sys.path.insert(0, str(p))
import xval_common as xc  # noqa: E402

TS_RE = re.compile(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}")
VERSIONS = {"octave_version": "10.3.0", "matpower_version": "8.1"}


def _mini_validate(inst, sch, path="$") -> list:
    """The JSON Schema keywords schema.json uses, for hosts without the jsonschema package."""
    errs = []
    t = sch.get("type")
    if t is not None:
        ok = {"object": lambda v: isinstance(v, dict), "array": lambda v: isinstance(v, list),
              "string": lambda v: isinstance(v, str), "null": lambda v: v is None,
              "boolean": lambda v: isinstance(v, bool),
              "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
              "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)}
        if not any(ok[x](inst) for x in ([t] if isinstance(t, str) else t)):
            return [f"{path}: {type(inst).__name__} is not of type {t}"]
    if "const" in sch and inst != sch["const"]:
        errs.append(f"{path}: not {sch['const']!r}")
    if "enum" in sch and inst not in sch["enum"]:
        errs.append(f"{path}: {inst!r} not in {sch['enum']}")
    if "pattern" in sch and isinstance(inst, str) and not re.search(sch["pattern"], inst):
        errs.append(f"{path}: does not match {sch['pattern']}")
    if "minimum" in sch and isinstance(inst, (int, float)) and inst < sch["minimum"]:
        errs.append(f"{path}: below {sch['minimum']}")
    if isinstance(inst, dict):
        errs += [f"{path}: '{k}' is required" for k in sch.get("required", []) if k not in inst]
        props = sch.get("properties", {})
        for k, v in inst.items():
            if k in props:
                errs += _mini_validate(v, props[k], f"{path}.{k}")
            elif isinstance(sch.get("additionalProperties"), dict):
                errs += _mini_validate(v, sch["additionalProperties"], f"{path}.{k}")
            elif sch.get("additionalProperties") is False:
                errs.append(f"{path}: additional property '{k}'")
    if isinstance(inst, list) and isinstance(sch.get("items"), dict):
        for i, v in enumerate(inst):
            errs += _mini_validate(v, sch["items"], f"{path}[{i}]")
    return errs


def schema_errors(manifest: dict, schema: dict) -> tuple:
    """(validator name, list of errors) of a manifest against schema.json (the full schema, not only 'required')."""
    try:
        import jsonschema
        v = jsonschema.Draft202012Validator(schema)
        return "jsonschema", [f"{list(e.absolute_path)}: {e.message}" for e in v.iter_errors(manifest)]
    except ImportError:
        return "built-in", _mini_validate(manifest, schema)


def assert_valid(manifest: dict, schema: dict, what: str) -> str:
    name, errs = schema_errors(manifest, schema)
    assert not errs, f"{what} does not validate against schema.json ({name}): {errs[:5]}"
    bad = dict(manifest, build=dict(manifest.get("build") or {}, inputs_read_sha256=5))   # the validator must bite
    assert schema_errors(bad, schema)[1], f"schema validation ({name}) accepted a wrong build.inputs_read_sha256"
    return name


def year_ts(n):
    t0 = np.datetime64("2019-01-01T00:00")
    return np.array([str(t0 + np.timedelta64(15 * i, "m")).replace("T", " ")[:16] for i in range(n)])


def fake_states(n, rng):
    A = xc.empty(n)
    for k, v in xc.LAYOUT.items():
        shape = (n, v[2]) if v[1] != "scalar" else (n,)
        A[k] = rng.normal(10.0, 1.0, shape)
    A["status"][:] = 0
    A["valid"][:] = 0
    A["n_pruned"][:] = 0
    A["n_rev_h"][:] = 0
    for k in ("it_h", "it_g", "it_c", "wall_s", "ladder"):
        A[k][:] = 0
    A["h_m"] = np.abs(A["h_m"]) + 1.0
    return A


def quiet(fn, *a, **k):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        r = fn(*a, **k)
    return r, buf.getvalue()


def check_compare(tmp: Path):
    import xval_compare as xcmp
    import xval_summarize as xs
    rng = np.random.default_rng(1)
    n = 400
    ts = year_ts(n)
    A = fake_states(n, rng)
    B = {k: np.array(v, copy=True) for k, v in A.items()}
    B["e_Vm"] = B["e_Vm"] + 1e-14
    flip = np.arange(10, 10 + 73)                      # 73 > the old cut of 50
    B["h_m"][flip, 3] *= -1
    B["valid"][[300, 301]] = 1
    out, per_row = xcmp.compare(A, B, ts, np.full(n, 30.0), mode="tight", top=5)
    hfd = out["structural"]["heat_flow_direction"]
    assert hfd["n_disagree"] == 73 and len(hfd["ts"]) == 73 and hfd["rows"] == flip.tolist(), "direction list truncated"
    assert len(hfd["pipes"]) == 73
    assert out["structural"]["valid"]["rows"] == [300, 301]
    # every structural row is an outlier even though the field differences of the flipped rows are large anyway
    assert out["n_outliers"] >= 75 and len(out["outliers"]) == 5, out["n_outliers"]
    out_all, _ = xcmp.compare(A, B, ts, np.full(n, 30.0), mode="tight", top=0)
    assert len(out_all["outliers"]) == out_all["n_outliers"]
    # structural-only row (no field difference): must be an outlier through the structural list
    B2 = {k: np.array(v, copy=True) for k, v in A.items()}
    B2["valid"][200] = 1
    o2, _ = xcmp.compare(A, B2, ts, np.full(n, 30.0), mode="tight", top=0)
    assert [o["row"] for o in o2["outliers"]] == [200], o2["outliers"]
    cj, cn = tmp / "cmp.json", tmp / "cmp.npz"
    cj.write_text(json.dumps(out, default=str), encoding="utf-8")
    np.savez_compressed(cn, **{k: np.asarray(v, dtype=float if k != "rows" else int) for k, v in per_row.items()})
    txt = xs.table(cj, cn, exclude_structural=True)
    assert "rows on another branch excluded in column 'max*': 73" in txt, txt.splitlines()[1]
    old = dict(out)                                      # old format: no 'rows', only 5 outliers listed
    old["structural"] = {k: {kk: vv for kk, vv in v.items() if kk != "rows"} for k, v in out["structural"].items()}
    cj.write_text(json.dumps(old, default=str), encoding="utf-8")
    try:
        xs.table(cj, cn, exclude_structural=True)
        raise AssertionError("old-format file with unmappable branch rows was accepted")
    except SystemExit:
        pass


def check_csv(tmp: Path):
    """The CSV that xval_summarize writes for docs/dataset names months, never timestamps."""
    import xval_compare as xcmp
    import xval_summarize as xs
    rng = np.random.default_rng(11)
    n = 200
    ts = year_ts(n)
    A = fake_states(n, rng)
    B = {k: np.array(v, copy=True) for k, v in A.items()}
    B["e_Vm"] = B["e_Vm"] + 1e-12 * np.arange(n)[:, None]
    B["h_m"][[5, 150], 2] *= -1
    out, per_row = xcmp.compare(A, B, ts, np.full(n, 30.0), mode="tight", top=5)
    cj, cn = tmp / "cmp.json", tmp / "cmp.npz"
    cj.write_text(json.dumps(out, default=str), encoding="utf-8")
    np.savez_compressed(cn, **{k: np.asarray(v, dtype=float if k != "rows" else int) for k, v in per_row.items()})
    npz = tmp / "inputs_year.npz"
    np.savez(npz, ts=ts, P=np.zeros((n, 1)), H=np.zeros((n, 1)), G=np.zeros((n, 1)), C=np.zeros((n, 1)))
    csv = tmp / "x.csv"
    quiet(xs.main, [str(cj), str(cn), "--exclude-structural", "--npz", str(npz), "--csv", str(csv)])
    body = csv.read_text(encoding="utf-8")
    assert "month_of_max_same_branch" in body.splitlines()[0] and len(body.splitlines()) > 2, body[:200]
    assert not TS_RE.search(body), "timestamp in CSV"
    assert TS_RE.search(cj.read_text(encoding="utf-8")), "test data carry no timestamps (the check would be empty)"


def check_limits():
    import xval_dataset as xd
    lims, _gver, p_off = xd.enforced_limits()
    assert abs(p_off - 101.325) < 1e-12
    n = 6
    S = {k: np.zeros(n) for k in xc.SCALARS}
    S["e_Vm"] = np.ones((n, 3))
    S["g_P"] = np.array([[250.0, 300.0], [250.0, 298.0], [199.0, 300.0], [250.0, 401.0], [250.0, 290.0], [99.0, 280.0]])
    S["WT1_Q"] = np.zeros(n)
    bits, used = xd.limit_bits(S, lims, p_off)
    ids = [(u["id"], u.get("basis")) for u in used]
    assert ids[:7] == [("T3-L-V", None), ("T3-L-GASP", "gauge"), ("T3-L-DS-S", None), ("T3-L-GS1", None),
                       ("T3-L-HS1", None), ("T3-L-CCHP-P", None), ("T3-L-WT1-Q", None)], ids
    assert ids[7] == ("T3-L-GASP", "absolute") and len(ids) == 8, ids
    g, ab = used[1], used[7]
    assert (g["n_below"], g["n_above"]) == (2, 1), g          # 199 and 99 below 200; 401 above 400
    # absolute: +101.325 -> 300 -> 401.3 above, 298 -> 399.3 ok, 401 -> 502.3 above, 290 -> 391.3 ok, 99 -> 200.3 ok
    assert (ab["n_below"], ab["n_above"]) == (0, 3), ab
    assert ab["offset_kPa"] == p_off and g["offset_kPa"] == 0.0
    assert [int(b) >> 7 & 1 for b in bits] == [1, 0, 1, 1, 0, 0]
    assert [int(b) >> 1 & 1 for b in bits] == [0, 0, 1, 1, 0, 1]


def check_resume(tmp: Path):
    import scipy.io as sio
    import xval_ref_run as xr
    inputs = tmp / "year.mat"
    sio.savemat(inputs, {"P": np.ones((4, 2))})
    key = xr.run_key(str(inputs), "corrected", "octave-cli", "/mp", None, None, VERSIONS)
    assert key["spec"] == {"profile": "corrected"} and "ref_v1/ref_v1_engine.m" in "".join(key["engine_code_sha256"])
    assert key["octave_version"] == "10.3.0" and key["matpower_version"] == "8.1"
    k1 = dict(key, rows=[1, 2])
    om = tmp / "chunks" / "c00000.mat"
    om.parent.mkdir()
    eng = xc.sha256_text_lf(REPO / "adapters" / "octave" / "ref_v1" / "ref_v1_engine.m")

    def write_mat(path, rows, engine=eng, cfg='{"a":1}', octv="10.3.0", mpv="8.1", value=1.0):
        sio.savemat(path, {"row": np.array(rows, float).reshape(-1, 1), "engine_sha256": engine, "cfg_json": cfg,
                           "octave_version": octv, "matpower_version": mpv, "h_m": np.full((len(rows), 3), value),
                           "err": np.array([[""] for _ in rows], dtype=object)})

    def finish(path, k, **kw):                       # a chunk as run_chunk leaves it after exit 0
        write_mat(path, k["rows"], **kw)
        xr._write_json_atomic(path.with_suffix(".key.json"), dict(k, chunk_sha256=xc.sha256_file(path)))
    write_mat(om, [1, 2])
    assert xr.chunk_reusable(om, k1) == "stale" and not om.exists() and om.with_suffix(".stale.mat").exists(), "unkeyed kept"
    finish(om, k1)
    assert xr.chunk_reusable(om, k1) == "kept"
    for change in ({"inputs_sha256": "0" * 64}, {"spec": {"profile": "legacy"}}, {"rows": [1, 3]},
                   {"engine_code_sha256": {"adapters/octave/ref_v1/ref_v1_engine.m": "f" * 64}}, {"demo_sha256": {}},
                   {"octave_version": "10.4.0"}, {"matpower_version": "8.2"}):
        finish(om, k1)
        assert xr.chunk_reusable(om, dict(k1, **change)) == "stale", f"chunk kept despite changed {list(change)}"
    # a chunk file replaced after its key was written (same rows, engine and cfg; other values) is not kept
    finish(om, k1)
    write_mat(om, [1, 2], value=2.0)
    assert xr.chunk_reusable(om, k1) == "stale", "replaced chunk content kept"
    # a key file of the old format (no chunk sha256) is not trusted
    write_mat(om, [1, 2])
    xr._write_json_atomic(om.with_suffix(".key.json"), k1)
    assert xr.chunk_reusable(om, k1) == "stale", "key without chunk sha256 kept"
    assert xr.chunk_reusable(tmp / "chunks" / "none.mat", k1) == "missing"
    # merge-time consistency of the chunk files
    a_, b_, c_, d_, e_ = (tmp / "chunks" / f"t{i}.mat" for i in range(5))
    allc = {"a": (a_, [1, 2]), "b": (b_, [3, 4]), "c": (c_, [5, 6]), "d": (d_, [7, 8])}
    for f, r in allc.values():
        write_mat(f, r)
    probs, _ = xr.check_chunks(allc, eng, VERSIONS)
    assert probs == {}, probs
    write_mat(b_, [3, 4], engine="0" * 64)
    write_mat(c_, [5, 9])
    write_mat(d_, [7, 8], cfg='{"a":2}')
    probs, _ = xr.check_chunks(allc, eng, VERSIONS)
    assert set(probs) == {"b", "c", "d"} and "engine" in probs["b"] and "rows" in probs["c"] and "cfg_json" in probs["d"], probs
    # every chunk kept from before an in-place upgrade: no mixture, but not the running versions
    for f, r in allc.values():
        write_mat(f, r, octv="10.2.0", mpv="8.0")
    probs, _ = xr.check_chunks(allc, eng, VERSIONS)
    assert set(probs) == set(allc) and all("running" in v for v in probs.values()), probs
    write_mat(e_, [9, 10], mpv="8.0")
    probs, _ = xr.check_chunks({"e": (e_, [9, 10])}, eng, VERSIONS)
    assert "matpower_version" in probs.get("e", ""), probs


def check_merge(tmp: Path):
    import xval_ref_run as xr
    rng = np.random.default_rng(2)
    base, patch = fake_states(5, rng), fake_states(5, rng)
    base["status"][[1, 3]] = 1
    spec = {"profile": "legacy", "tight": True, "pf_tol": 1e-12}
    meta = {"inputs_sha256": "a" * 64, "octave": {"engine_sha256": ["e" * 64]}, "errors": {"2": "HEAT", "4": "HEAT"},
            "spec": spec, "run_key": {"spec": spec}}
    xc.save_npz(tmp / "base.npz", base, meta)
    pspec = dict(spec, cap={"H": 50000})
    xc.save_npz(tmp / "patch.npz", patch, dict(meta, spec=pspec, run_key={"spec": pspec}, errors={}))
    (tmp / "r.txt").write_text("2\n4\n", encoding="utf-8")

    def merge(patch_file, out, *extra):
        return quiet(xr.main, ["merge", "--base", str(tmp / "base.npz"), "--patch", str(tmp / patch_file), "--rows",
                               str(tmp / "r.txt"), "--out", str(tmp / out), "--why", "cap", *extra])
    merge("patch.npz", "m.npz")
    M, mm = xc.load_npz(tmp / "m.npz")
    assert np.array_equal(M["h_m"][[1, 3]], patch["h_m"][[1, 3]]) and np.array_equal(M["h_m"][[0, 2, 4]], base["h_m"][[0, 2, 4]])
    assert mm["merged"]["rows_replaced_1based"] == [2, 4] and mm["errors"] == {} and (M["status"] == 0).all()
    assert mm["merged"]["spec"] == pspec and mm["merged"]["base_spec"] == spec and mm["merged"]["spec_override"] is None
    refused = {"patch2.npz": dict(meta, inputs_sha256="b" * 64),                       # other inputs
               "patch3.npz": dict(meta, spec=dict(pspec, q_rule="static_ratio"),       # spec differs beyond cap
                                  run_key={"spec": dict(pspec, q_rule="static_ratio")}),
               "patch4.npz": {k: v for k, v in dict(meta, spec="/nowhere/legacy_tight_cap50k.json").items()
                              if k != "run_key"}}                                       # spec only a lost path
    for f, m in refused.items():
        xc.save_npz(tmp / f, patch, m)
        try:
            merge(f, "m2.npz")
            raise AssertionError(f"merge accepted {f}")
        except SystemExit:
            pass
    merge("patch3.npz", "m3.npz", "--spec-override", "q_rule changed on purpose (test)")
    _M, m3 = xc.load_npz(tmp / "m3.npz")
    assert m3["merged"]["spec_override"].startswith("q_rule changed") and "q_rule" in m3["merged"]["spec_check"]
    merge("patch4.npz", "m4.npz", "--spec-override", "spec file lost (test)")
    _M, m4 = xc.load_npz(tmp / "m4.npz")
    assert m4["merged"]["spec"] is None and m4["merged"]["spec_arg"] == "legacy_tight_cap50k.json", m4["merged"]


def check_select(tmp: Path):
    import xval_branch as xb
    n = 10
    ts = year_ts(n)
    np.savez(tmp / "in.npz", ts=ts, P=np.zeros((n, 1)), H=np.zeros((n, 1)), G=np.zeros((n, 1)), C=np.zeros((n, 1)))
    R = fake_states(n, np.random.default_rng(3))
    R["n_pruned"][5:] = 79
    R["h_m"][5:, :] = 0.0
    R["h_m"][5:, 0] = [0.5, 2.0, 0.99, 1.0, 30.0]           # smallest active flow
    xc.save_npz(tmp / "ref.npz", R, {})
    cmpd = {"structural": {"heat_flow_direction": {"n_disagree": 2, "rows": [1, 4], "ts": [ts[1], ts[4]]}}}
    (tmp / "c.json").write_text(json.dumps(cmpd), encoding="utf-8")
    scr = {"records": [{"ts": ts[0], "n_solutions_found": 1}, {"ts": ts[2], "n_solutions_found": 3}]}
    (tmp / "s.json").write_text(json.dumps(scr), encoding="utf-8")
    _r, out = quiet(xb.main, ["select", "--npz", str(tmp / "in.npz"), "--ref", str(tmp / "ref.npz"), "--cmp", str(tmp / "c.json"),
                              "--screen", str(tmp / "s.json"), "--out-dir", str(tmp / "sel")])
    rec = json.loads(out.strip().splitlines()[-1])
    assert rec == {"probe": 7, "probe_non_mh1": 5, "probe_mh1": 2, "donors": 2, "multiple": 1}, rec
    probe = (tmp / "sel" / "probe_ts.txt").read_text(encoding="utf-8").split("\n")
    assert ts[5] in probe and ts[7] in probe and ts[6] not in probe and ts[8] not in probe
    assert (tmp / "sel" / "donors.txt").read_text(encoding="utf-8").split("\n")[:2] == [ts[1], ts[4]]


def make_rev0(ds: Path, n=8):
    """A miniature revision-0 dataset laid out like the v1 build (only what revise reads)."""
    import xval_dataset as xd
    rng = np.random.default_rng(4)
    lims, gver, p_off = xd.enforced_limits()
    man = {"dataset": "ies134_2019_steady_v1", "created": "2026-10-26T09:34:32+00:00", "status": "test",
           "profiles": {}, "flags": {}, "units": {}, "fields": {}}
    for prof in ("corrected", "legacy"):
        pdir = ds / prof
        pdir.mkdir(parents=True)
        Vm = rng.uniform(0.94, 1.0, (n, 111))
        P = rng.uniform(240, 330, (n, 100))
        P[0, 0] = 299.0                                          # absolute 400.3: violates on the absolute basis only
        Qg = rng.normal(0, 1, (n, 26))
        lab_bus = np.array([f"N{i + 1}" for i in range(111)])
        lab_gen = np.array([f"gen{i + 1}@N{b}" for i, b in enumerate([1] + list(range(2, 19)) + [19] + list(range(20, 27)))])
        np.savez_compressed(pdir / "electric.npz", Vm=Vm, Qg=Qg, label_bus=lab_bus, label_gen=lab_gen)
        np.savez_compressed(pdir / "gas.npz", P=P, f=rng.normal(0, 1, (n, 103)))
        np.savez_compressed(pdir / "heat.npz", m=rng.normal(0, 1, (n, 104)))
        np.savez_compressed(pdir / "cold.npz", m=rng.normal(0, 1, (n, 8)))
        sysd = {k: rng.normal(10, 1, n) for k in xc.SCALARS}
        sysd["DS_P"][1] = 70.0                                   # T3-L-DS-S
        S = {k: sysd[k] for k in xc.SCALARS}
        S.update(e_Vm=Vm, g_P=P, WT1_Q=Qg[:, 18])
        bits, used = xd.limit_bits(S, lims, p_off)
        old_used = [{k: v for k, v in u.items() if k not in ("basis", "offset_kPa", "basis_meaning", "n_below", "n_above",
                                                               "observed_min", "observed_max")} for u in used if u.get("basis") != "absolute"]
        sysd.update(ts=year_ts(n), flag=np.zeros(n, np.int8), limit_bits=bits & ((1 << 7) - 1),
                    xval_default_absdiff=np.full((n, 31), np.nan), identity=np.array([f"id{i}" for i in range(n)]))
        np.savez_compressed(pdir / "system.npz", **sysd)
        man["profiles"][prof] = {
            "label": f"test {prof}", "topology": "CFG" if prof == "corrected" else "DEMO",
            "wtpv": "v2026" if prof == "corrected" else "v2025", "n_timestamps": n, "values_engine": {"engine": "iescore"},
            "inputs": {"file": "inputs_year.npz"}, "counts": {"VALID": n}, "files": {},
            "limit_bits": old_used, "gates_version": gver, "code_sha256": {"scan/xval_2019/xval_dataset.py": "0" * 64},
            "crosscheck_files": {"default": {"file": f"cmp_{prof}_default.npz", "rows": n, "meaning": "old"}},
            "crosscheck_engine": {"engine": "ref-v1", "spec": {"profile": prof, "tight": True}},
            "crosscheck_file": {"name": f"ref_{prof}_tight.npz", "merged": {"rows_replaced_1based": [2], "spec": {"cap": {"H": 50000}}}
                                if prof == "legacy" else None},
            "file_sha256": {f.name: xc.sha256_file(f) for f in sorted(pdir.glob("*.npz"))}}
    (ds / "manifest.json").write_text(json.dumps(man, indent=1), encoding="utf-8")
    (ds / "schema.json").write_text("{}", encoding="utf-8")
    return man


def _tree(ds: Path) -> dict:
    return {f.relative_to(ds).as_posix(): f.read_bytes() for f in sorted(ds.rglob("*")) if f.is_file()}


def check_revise(tmp: Path):
    import xval_dataset as xd
    ds = tmp / "ds"
    man0 = make_rev0(ds)
    sha0 = {f"{p}/{n}": s for p, m in man0["profiles"].items() for n, s in m["file_sha256"].items()}
    sys0 = {p: dict(np.load(ds / p / "system.npz")) for p in man0["profiles"]}
    # without --backup-dir a revise that would write is refused, and nothing changes
    t0 = _tree(ds)
    try:
        quiet(xd.main, ["revise", "--dataset", str(ds)])
        raise AssertionError("revise wrote without --backup-dir")
    except SystemExit as e:
        assert "--backup-dir" in str(e), e
    assert _tree(ds) == t0, "files changed by a refused revise"
    quiet(xd.main, ["revise", "--dataset", str(ds), "--backup-dir", str(tmp / "bak")])
    man1 = json.loads((ds / "manifest.json").read_text(encoding="utf-8"))
    assert man1["revision"] == 1 and len(man1["revisions"]) == 2 and man1["revisions"][1]["code_sha256"]
    assert "scan/xval_2019/xval_dataset.py" in man1["revisions"][1]["code_sha256"]
    assert "cases/gates_v1.yaml" in man1["revisions"][1]["code_sha256"]
    assert man1["build"]["code_sha256"] is None and man1["build"]["inputs_read_sha256"] is None
    assert "did not record" in man1["build"]["meaning"]
    what1 = man1["revisions"][1]["what"]
    for frag in ("corrected/system.npz: limit_bits rewritten, bits added 7 (T3-L-GASP, absolute)", "schema.json regenerated",
                 "profiles.*.code_sha256 -> code_sha256_values_run", "build", "schema_sha256"):
        assert frag in what1, (frag, what1)
    assert man1["schema_sha256"] == xc.sha256_file(ds / "schema.json")
    sch = json.loads((ds / "schema.json").read_text(encoding="utf-8"))
    validator = assert_valid(man1, sch, "revised manifest")
    for p, m in man1["profiles"].items():
        assert "code_sha256" not in m and m["code_sha256_values_run"] and "code_sha256_crosscheck_run" in m
        assert [b.get("basis") for b in m["limit_bits"] if b["id"] == "T3-L-GASP"] == ["gauge", "absolute"]
        assert m["limit_bits"][-1]["bit"] == 7 and m["limit_bits"][-1]["n_violating"] >= 1
        assert "NOT a deviation of the stored" in m["crosscheck_files"]["default"]["meaning"]
        for n_, h in m["file_sha256"].items():
            if n_ != "system.npz":
                assert h == sha0[f"{p}/{n_}"], f"{p}/{n_} changed"
        assert m["file_sha256"]["system.npz"] != sha0[f"{p}/system.npz"]
        new = dict(np.load(ds / p / "system.npz"))
        assert sorted(new) == sorted(sys0[p])
        for k in new:
            if k != "limit_bits":
                assert np.array_equal(new[k], sys0[p][k], equal_nan=new[k].dtype.kind == "f"), k
        assert np.array_equal(new["limit_bits"] & 127, sys0[p]["limit_bits"]) and (new["limit_bits"] >> 7 & 1).sum() >= 1
    assert man1["profiles"]["legacy"]["crosscheck_engine"]["note"] and man1["profiles"]["corrected"]["crosscheck_engine"]["note"] is None
    assert (tmp / "bak" / "rev0" / "manifest.json").exists() and (tmp / "bak" / "rev0" / "legacy" / "system.npz").exists()
    assert not [f for f in ds.rglob("*") if ".tmp" in f.name], "temporary files left"
    rc, _ = quiet(xd.main, ["verify", "--dataset", str(ds)])
    assert rc == 0
    before = (ds / "manifest.json").read_bytes()
    sys_sha = {p: xc.sha256_file(ds / p / "system.npz") for p in man1["profiles"]}
    _r, txt = quiet(xd.main, ["revise", "--dataset", str(ds)])                  # idempotent, needs no backup
    man2 = json.loads((ds / "manifest.json").read_text(encoding="utf-8"))
    assert "nothing to revise" in txt and man2["revision"] == 1 and (ds / "manifest.json").read_bytes() == before
    assert all(xc.sha256_file(ds / p / "system.npz") == sys_sha[p] for p in man1["profiles"])
    # a later revise describes only its own changes: an old-code revision 1 (schema with a non-nullable
    # inputs_read_sha256, no schema_sha256) gets revision 2 = schema.json regenerated + schema_sha256 added
    old_sch = json.loads((ds / "schema.json").read_text(encoding="utf-8"))
    old_sch["properties"]["build"]["properties"]["inputs_read_sha256"] = {"type": "object"}
    (ds / "schema.json").write_text(json.dumps(old_sch, indent=1), encoding="utf-8")
    assert schema_errors(man1, old_sch)[1], "old schema accepted the revision-1 manifest"
    m_old = {k: v for k, v in man1.items() if k != "schema_sha256"}
    (ds / "manifest.json").write_text(json.dumps(m_old, indent=1), encoding="utf-8")
    t1 = _tree(ds)
    quiet(xd.main, ["revise", "--dataset", str(ds), "--backup-dir", str(tmp / "bak")])
    man3 = json.loads((ds / "manifest.json").read_text(encoding="utf-8"))
    r2 = man3["revisions"][2]
    assert man3["revision"] == 2 and r2["changed_files"] == {} and r2["manifest_changes"]["added"] == ["schema_sha256"], r2
    assert "schema.json regenerated" in r2["what"] and "T3-L-GASP" not in r2["what"] and "code_sha256_values_run" not in r2["what"], r2["what"]
    assert _tree(tmp / "bak" / "rev1") == {k: v for k, v in t1.items() if k in ("manifest.json", "schema.json")}
    assert all(xc.sha256_file(ds / p / "system.npz") == sys_sha[p] for p in man1["profiles"])
    assert_valid(man3, json.loads((ds / "schema.json").read_text(encoding="utf-8")), "revision-2 manifest")
    # a failing final move (manifest.json) restores every replaced file from the backup
    (ds / "schema.json").write_text(json.dumps(old_sch, indent=1), encoding="utf-8")
    m3_old = {k: v for k, v in man3.items() if k != "schema_sha256"}
    (ds / "manifest.json").write_text(json.dumps(m3_old, indent=1), encoding="utf-8")
    t2 = _tree(ds)
    real_replace = xd.os.replace

    def failing_replace(src, dst):
        if Path(dst).name == "manifest.json":
            raise OSError("simulated failure")
        return real_replace(src, dst)
    xd.os.replace = failing_replace
    try:
        quiet(xd.main, ["revise", "--dataset", str(ds), "--backup-dir", str(tmp / "bak")])
        raise AssertionError("revise did not report the failed move")
    except OSError:
        pass
    finally:
        xd.os.replace = real_replace
    assert _tree(ds) == t2, "files not restored after a failed move"
    # transactional over profiles: the legacy check refuses -> corrected/system.npz and the manifest untouched
    ds2 = tmp / "ds2"
    man = make_rev0(ds2)
    Z = dict(np.load(ds2 / "legacy" / "system.npz"))
    Z["limit_bits"] = Z["limit_bits"] ^ (1 << 3)                       # an earlier bit that recomputation cannot reproduce
    np.savez_compressed(ds2 / "legacy" / "system.npz", **Z)
    man["profiles"]["legacy"]["file_sha256"]["system.npz"] = xc.sha256_file(ds2 / "legacy" / "system.npz")
    (ds2 / "manifest.json").write_text(json.dumps(man, indent=1), encoding="utf-8")
    t3 = _tree(ds2)
    try:
        quiet(xd.main, ["revise", "--dataset", str(ds2), "--backup-dir", str(tmp / "bak2")])
        raise AssertionError("revise accepted unreproducible earlier bits")
    except SystemExit as e:
        assert str(e).startswith("legacy:"), e
    assert _tree(ds2) == t3, "a refusal in the second profile left changed files"
    rc, _ = quiet(xd.main, ["verify", "--dataset", str(ds2)])
    assert rc == 0
    # tamper -> refused
    with open(ds / "corrected" / "gas.npz", "ab") as fh:
        fh.write(b"x")
    try:
        quiet(xd.main, ["revise", "--dataset", str(ds), "--backup-dir", str(tmp / "bak")])
        raise AssertionError("revise accepted a file that does not match the manifest")
    except SystemExit:
        pass
    rc, _ = quiet(xd.main, ["verify", "--dataset", str(ds)])
    assert rc == 1
    return f"ok ({validator} schema validation)"


def check_build(tmp: Path):
    """build on synthetic runs: provenance of the build code and of every input read, both GASP bases, --alternate
    validation, and a revise of a fresh build changes nothing. Needs iescore and the Demo files (labels)."""
    import xval_dataset as xd
    try:
        xd.labels()
    except Exception as exc:                             # Demo data absent (public release): nothing to build
        return f"skipped ({type(exc).__name__})"
    n = 8
    rng = np.random.default_rng(5)
    ts = year_ts(n)
    runs = tmp / "runs"
    runs.mkdir()
    np.savez(runs / "inputs_year.npz", ts=ts, H=np.full((n, 3), 10.0), P=np.zeros((n, 1)), G=np.zeros((n, 1)), C=np.zeros((n, 1)))
    alts = []
    for prof in ("corrected", "legacy"):
        A = fake_states(n, rng)
        A["g_P"] = rng.uniform(250, 320, (n, 100))
        A["e_Vm"] = rng.uniform(0.96, 1.0, (n, 111))
        A["identity"] = np.array([f"derived/legacy-inject/x{i}" for i in range(n)])
        xc.save_npz(runs / f"ies_{prof}_tight.npz", A, {"iescore_version": "test", "code_sha256": {"x": "1" * 64},
                                                         "npz": "inputs_year.npz", "npz_sha256": "2" * 64})
        rname = "ref_legacy_tight_merged.npz" if prof == "legacy" else f"ref_{prof}_tight.npz"
        # spec: the run_key content wins over the recorded argument (here a host path that does not exist)
        xc.save_npz(runs / rname, A, {"code_sha256": {"y": "3" * 64}, "spec": f"/nowhere/{prof}_tight.json",
                                      "run_key": {"spec": {"profile": prof, "tight": True}},
                                      "merged": {"rows_replaced_1based": [2], "spec": {"profile": prof, "tight": True, "cap": {"H": 50000}}}
                                      if prof == "legacy" else None})
        for tag in ("default", "tight_year"):
            np.savez_compressed(runs / f"cmp_{prof}_{tag}.npz", rows=np.arange(n), **{k: np.zeros(n) for k in xc.LAYOUT})
        rec = {"ts": ts[3], "n_solutions_found": 2, "ref_v1_state_is_solution": 1,
               "solutions": [{"HS1_exact_MW": 1.0, "m_H8_H9_t_h": [1.0, -0.01], "found_by": ["cold start"], "T2": {"status": "pass"}},
                             {"HS1_exact_MW": 1.01, "m_H8_H9_t_h": [1.0, 0.1], "found_by": ["warm"], "T2": {"status": "pass"}}]}
        f = tmp / f"branch_multi_gated_{prof}.json"
        f.write_text(json.dumps({"profile": prof, "records": [rec]}), encoding="utf-8")
        alts.append(str(f))
    out = tmp / "ds"
    quiet(xd.main, ["build", "--runs-dir", str(runs), "--npz", str(runs / "inputs_year.npz"), "--out-dir", str(out),
                    "--alternate", *alts])
    man = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    validator = assert_valid(man, json.loads((out / "schema.json").read_text(encoding="utf-8")), "built manifest")
    assert man["schema_sha256"] == xc.sha256_file(out / "schema.json")
    for prof, m in man["profiles"].items():
        assert m["crosscheck_engine"]["spec"] == {"profile": prof, "tight": True}, m["crosscheck_engine"]["spec"]
    assert man["profiles"]["legacy"]["crosscheck_file"]["merged"]["spec"]["cap"] == {"H": 50000}
    assert "/nowhere" not in (out / "manifest.json").read_text(encoding="utf-8")
    code = man["build"]["code_sha256"]
    for k in ("scan/xval_2019/xval_dataset.py", "scan/xval_2019/xval_common.py", "cases/gates_v1.yaml", "iescore/iescore/ies134.py"):
        assert k in code and re.fullmatch(r"[0-9a-f]{64}", code[k]), k
    assert code["scan/xval_2019/xval_dataset.py"] == xc.sha256_text_lf(HERE / "xval_dataset.py")
    rd = man["build"]["inputs_read_sha256"]
    assert {"inputs_npz", "values_corrected", "crosscheck_legacy", "cmp_corrected_default", "alternate_legacy"} <= set(rd)
    assert all(re.fullmatch(r"[0-9a-f]{64}", v) for v in rd.values()), rd
    for prof, m in man["profiles"].items():
        assert m["code_sha256_values_run"] == {"x": "1" * 64} and m["code_sha256_crosscheck_run"] == {"y": "3" * 64}
        assert [b.get("basis") for b in m["limit_bits"] if b["id"] == "T3-L-GASP"] == ["gauge", "absolute"]
        assert m["counts"]["ALTERNATE_SOLUTION"] == 1
    assert man["profiles"]["legacy"]["crosscheck_engine"]["note"] and not man["profiles"]["corrected"]["crosscheck_engine"]["note"]
    rc, _ = quiet(xd.main, ["verify", "--dataset", str(out)])
    assert rc == 0
    before = {f: f.read_bytes() for f in out.rglob("*") if f.is_file()}
    _r, txt = quiet(xd.main, ["revise", "--dataset", str(out)])
    assert "nothing to revise" in txt and all(f.read_bytes() == b for f, b in before.items())
    bad = json.loads(Path(alts[0]).read_text(encoding="utf-8"))
    bad["records"][0]["solutions"][1].pop("T2")
    Path(alts[0]).write_text(json.dumps(bad), encoding="utf-8")
    for alt in (alts[0], str(tmp / "old.json")):
        if alt.endswith("old.json"):
            Path(alt).write_text(json.dumps({"profile": "corrected", "records": [{"ts": ts[0], "two_branches": True}]}),
                                 encoding="utf-8")
        try:
            quiet(xd.main, ["build", "--runs-dir", str(runs), "--npz", str(runs / "inputs_year.npz"), "--out-dir",
                            str(tmp / "ds2"), "--alternate", alt])
            raise AssertionError(f"build accepted {Path(alt).name}")
        except SystemExit:
            pass
    # a ref-v1 state whose spec is only a file path (no run_key) is refused: no host path enters the manifest
    A, ma = xc.load_npz(runs / "ref_corrected_tight.npz")
    xc.save_npz(runs / "ref_corrected_tight.npz", A, {k: v for k, v in ma.items() if k != "run_key"})
    try:
        quiet(xd.main, ["build", "--runs-dir", str(runs), "--npz", str(runs / "inputs_year.npz"), "--out-dir", str(tmp / "ds3")])
        raise AssertionError("build wrote a path-only ref-v1 spec")
    except SystemExit as e:
        assert "file path" in str(e), e
    return f"ok ({validator} schema validation)"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", help="keep the temporary files in this directory")
    a = ap.parse_args(argv)
    xc.single_thread_blas()
    base = Path(tempfile.mkdtemp(prefix="xval_selfcheck_"))
    res = {}
    try:
        for name, fn in (("compare", check_compare), ("csv", check_csv), ("limits", check_limits),
                         ("resume", check_resume), ("merge", check_merge), ("select", check_select),
                         ("revise", check_revise), ("build", check_build)):
            d = base / name
            d.mkdir()
            try:
                r = fn(d) if fn is not check_limits else fn()
                res[name] = r if isinstance(r, str) else "ok"
            except Exception as exc:                      # report every check, then fail
                res[name] = f"{type(exc).__name__}: {exc}"
                traceback.print_exc(file=sys.stderr)
    finally:
        if a.keep:
            shutil.copytree(base, a.keep, dirs_exist_ok=True)
        shutil.rmtree(base, ignore_errors=True)
    print(json.dumps(res))
    return 0 if all(v.startswith("ok") or v.startswith("skipped") for v in res.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
