"""Series of iescore solves -> one IES-Results v1 package (time_index 0..n-1).

  export_series        generic: any iterable of solved states (dicts, see :func:`export_series`)
  export_abc_series    IES134 abc rows (1..4 = 2019-02-06 14:00 / 14:15 / 14:30 / 14:45, the four embedded Demo rows)
  export_npz_series    rows or timestamps of the year-long dataset inputs_year.npz (e.g. one day, or the registered
                       60-timestamp season sample cases/s6/season_sample_v1.txt), built exactly as
                       ``iescore.sweep`` builds them (its _init / _load_npz / case recipe), optionally in parallel
  export_ramp          a parameter ramp (time.kind 'scenario'): one base case, named inputs scaled by lambda per step
                       (electric loads at constant power factor, heat / cold loads, gas loads), e.g. the load ramps of
                       a static-voltage-stability or convergence study

Every step is one row of the dataset or of the ramp; ``time_index`` is 0..n-1 in every adapter and the dataset row is in
meta 'dataset_row' (join packages on ``timestamp``, not on ``time_index``).  The topology must be the same at every step
(checked by digest).  A step whose build or solve raises is recorded (meta 'error', package.json time.failed_steps,
convergence 'system converged = 0'), never dropped.

Parallel series (``workers > 1``): each worker solves its rows and formats them (writer.encode_step); the main process
only appends the text, and at most a bounded window of steps (2 x workers chunks) is in flight, so the main process's
memory does not grow with the length of the series.  For a full year pass ``quantities`` (a declared subset) and
``compress=True`` (gzip shards); README.md gives the size and time estimates.
"""
from __future__ import annotations

import collections
import time

from ..spec import IES134_ABC_TIMESTAMPS, SYSTEM_ELEMENT
from .iescore_result import ADAPTER_INFO, build_topology, run_info, step_rows, topology_digest

# iescore/iescore/ies134.py module docstring: abc rows k = 2019-02-06 14:00 / 14:15 / 14:30 / 14:45 of the 2025-08-08
# workbooks (3 decimals; Q has no data source, cold rows 2-4 do not come from any dataset)
ABC_TIMESTAMPS = IES134_ABC_TIMESTAMPS
SERIES_ADAPTER = dict(ADAPTER_INFO, name="iescore-series")
RAMP_ADAPTER = dict(ADAPTER_INFO, name="iescore-ramp")
RAMP_TARGETS = {
    "electric": "electric bus loads Pd and Qd (constant power factor)",
    "heat": "heat loads (positive phi of the case; fixed sources unchanged)",
    "cold": "cold loads (positive phi of the case)",
    "gas": "gas node loads",
}
_W = {}                                   # worker-side options of export_npz_series


class SeriesError(ValueError):
    pass


def _failed_rows(exc_text, wall):
    rows = {"convergence": [("system", "system", SYSTEM_ELEMENT, "", "converged", "-", 0, "derived", ""),
                            ("system", "system", SYSTEM_ELEMENT, "", "wall_time_s", "s", float(wall), "derived", "")]}
    return rows, exc_text


def _solve(case, profile, opts, history: bool):
    from iescore.system import solve_system
    if not history:
        return solve_system(case, profile, opts), None, None
    from ..history import solve_with_history
    return solve_with_history(solve_system, case, profile, opts)


def _history_info(infos: list) -> dict | None:
    infos = [i for i in infos if i]
    if not infos:
        return None
    out = dict(infos[0])
    out["carriers"] = sorted({c for i in infos for c in i.get("carriers", [])})
    out["inexact_replays"] = sum(i.get("inexact_replays", 0) for i in infos)
    out.pop("stages", None)
    out["stages_per_step"] = "see convergence_history (stage numbers restart at 1 in every step)"
    return out


def export_series(steps, out_dir, *, run: dict, opts=None, xlsx: bool = False, quantities=None,
                  overwrite: bool = False, run_key: dict | None = None, extra_meta=None, axis: dict | None = None,
                  adapter: dict | None = None, branch_overlay=None, vsi: bool = False, history: bool = False,
                  **writer_kw):
    """``steps`` yields dicts {'ti', 'ts', 'res' (SystemResult, or None for a failed step), 'error' (text of a failed
    step), 'wall_build_s', 'history' (rows), 'hinfo', 'axis_value'}.  Returns the path of package.json; an error leaves
    no package behind."""
    from ..writer import PackageWriter
    w = None
    digest = None
    pending_fail = []
    infos = []
    adapter = adapter or SERIES_ADAPTER
    try:
        for st in steps:
            ti, ts, res = st["ti"], st.get("ts", ""), st.get("res")
            if res is None:                              # a failed step: recorded, never dropped
                rows, err = _failed_rows(st.get("error") or "failed", st.get("wall_build_s") or 0.0)
                if w is None:
                    pending_fail.append((ti, ts, rows, err, st.get("axis_value")))
                else:
                    w.add_step(ti, ts, rows, error=err, axis_value=st.get("axis_value"))
                continue
            topo, ids, tmeta = build_topology(res, branch_overlay)
            if w is None:
                digest = topology_digest(topo)
                info = dict(run_info(res, opts, run.get("label"), adapter=adapter["name"]), **run)
                info.pop("case_identity", None)          # per step (meta 'case_identity')
                if branch_overlay is not None:
                    info["branch_overlay"] = {"source": branch_overlay["source"], "sha256": branch_overlay["sha256"]}
                w = PackageWriter(out_dir, info, overwrite=overwrite, quantities=quantities, adapter=adapter,
                                  run_key=run_key, axis=axis, history={"captured": True} if history else None,
                                  **writer_kw)
                w.write_topology(topo)
                for k, v in tmeta:
                    w.add_meta(k, v)
                for k, v in (extra_meta or {}).items():
                    w.add_meta(k, v)
                for fti, fts, rows, err, fax in pending_fail:
                    w.add_step(fti, fts, rows, error=err, axis_value=fax)
            elif topology_digest(topo) != digest:
                raise SeriesError(f"time_index {ti}: the topology differs from the first step (one package holds one "
                                  "topology; export the steps separately)")
            rows, meta = step_rows(res, ids, opts, st.get("wall_build_s"), history=st.get("history"), vsi=vsi)
            w.add_step(ti, ts, rows, axis_value=st.get("axis_value"))
            infos.append(st.get("hinfo"))
            for k, v in meta:
                w.add_meta(k, v, ti, ts)
            for k, v in (st.get("meta") or []):
                w.add_meta(k, v, ti, ts)
        if w is None:
            raise SeriesError("no step solved: nothing to write"
                              + (f" ({len(pending_fail)} failed)" if pending_fail else ""))
        if history:
            w.history_info = _history_info(infos) or {"captured": True}
        if getattr(steps, "summary", None):
            for k, v in steps.summary().items():
                w.add_meta(k, v)
        return w.close(xlsx=xlsx)
    except BaseException:
        if w is not None and not w._closed:
            w.abort()
        raise


def export_abc_series(out_dir, abcs=(1, 2, 3, 4), *, profile="legacy", topology="DEMO", control=None, legacy_dir=None,
                      opts=None, label=None, history: bool = False, **kw):
    """The embedded Demo rows as a short time series (timestamps of :data:`ABC_TIMESTAMPS`)."""
    from iescore import ies134
    from iescore.system import Control
    raw = ies134.load_legacy(legacy_dir)
    abcs = [int(k) for k in abcs]
    if len(set(abcs)) != len(abcs):
        raise SeriesError(f"abc rows {abcs}: a row appears twice (one step per timestamp)")

    def gen():
        for ti, k in enumerate(abcs):
            t0 = time.perf_counter()
            case = ies134.build_case(ies134.abc_inputs(raw, k), topology=topology, raw=raw, control=control or Control())
            t1 = time.perf_counter()
            res, hrows, hinfo = _solve(case, profile, opts, history)
            yield {"ti": ti, "ts": ABC_TIMESTAMPS.get(k, ""), "res": res, "wall_build_s": t1 - t0, "history": hrows,
                   "hinfo": hinfo, "meta": [("abc", k)]}

    prof = profile if isinstance(profile, str) else profile.name
    key = {"engine": "iescore", "series": "abc", "abcs": abcs, "profile": str(profile), "topology": topology,
           "control": None if control is None else vars(control), "opts": None if opts is None else repr(opts),
           "history": bool(history), "vsi": bool(kw.get("vsi")),
           "overlay": (kw.get("branch_overlay") or {}).get("sha256")}
    run = {"label": label or f"abc {','.join(map(str, abcs))} {prof} {topology}", "series": "abc",
           "inputs": f"embedded Demo rows abc={abcs}",
           "timestamp_source": "iescore/iescore/ies134.py docstring: abc rows are 2019-02-06 14:00/14:15/14:30/14:45"}
    return export_series(gen(), out_dir, run=run, opts=opts, run_key=key, history=history, **kw)


# ------------------------------------------------------------------------------------------- parameter ramps
def scale_case(case, lam: float, targets, buses=None):
    """Scale the named inputs of an iescore case in place by ``lam`` (see :data:`RAMP_TARGETS`); ``buses``: electric bus
    numbers to scale (default: all)."""
    import numpy as np
    from iescore.electric import BUS_I, PD, QD
    for t in targets:
        if t not in RAMP_TARGETS:
            raise SeriesError(f"ramp target {t!r} not in {sorted(RAMP_TARGETS)}")
        if t == "electric":
            if case.electric is None:
                raise SeriesError("ramp target 'electric': the case has no electric network")
            bus = case.electric.bus
            sel = np.ones(bus.shape[0], bool) if not buses else np.isin(bus[:, BUS_I].astype(int), list(buses))
            if buses and not np.any(sel):
                raise SeriesError(f"ramp buses {list(buses)[:5]}: none is a bus of the case")
            bus[sel, PD] *= lam
            bus[sel, QD] *= lam
        elif t in ("heat", "cold"):
            net = case.heat if t == "heat" else case.cold
            if net is None:
                raise SeriesError(f"ramp target {t!r}: the case has no {t} network")
            net.phi = np.where(net.phi > 0, net.phi * lam, net.phi)
        else:
            if case.gas is None:
                raise SeriesError("ramp target 'gas': the case has no gas network")
            case.gas.load = case.gas.load * lam
    return case


def parse_ramp(spec: str):
    """'electric,heat=1:2:0.25' or 'electric=1,1.5,2' -> (targets, values)."""
    if "=" not in spec:
        raise SeriesError(f"--ramp {spec!r}: expected TARGETS=VALUES, e.g. electric=1:2:0.25 or electric,heat=1,1.5,2")
    tg, vals = spec.split("=", 1)
    targets = [t.strip() for t in tg.split(",") if t.strip()]
    if ":" in vals:
        parts = [float(x) for x in vals.split(":")]
        if len(parts) != 3 or parts[2] <= 0 or parts[1] < parts[0]:
            raise SeriesError(f"--ramp values {vals!r}: expected start:stop:step with step > 0 and stop >= start")
        n = int(round((parts[1] - parts[0]) / parts[2]))
        values = [round(parts[0] + k * parts[2], 12) for k in range(n + 1)]
    else:
        values = [float(x) for x in vals.split(",") if x.strip()]
    if not targets or not values:
        raise SeriesError(f"--ramp {spec!r}: no targets or no values")
    return targets, values


def export_ramp(build, out_dir, values, targets, *, profile="corrected", opts=None, buses=None, timestamp: str = "",
                axis_name: str = "lambda", base_label: str = "", label=None, history: bool = False,
                run_key_extra: dict | None = None, **kw):
    """One package along a parameter axis: for every lambda of ``values`` a fresh case from ``build()`` is scaled
    (:func:`scale_case`) and solved.  time.kind = 'scenario' with axis ``axis_name`` (unit '-'); a step whose solve
    raises is a failed step; a step that does not converge keeps its rows with their flags."""
    values = [float(v) for v in values]
    if len(set(values)) != len(values):
        raise SeriesError(f"ramp values {values}: a value appears twice")
    desc = (f"scale factor of {', '.join(RAMP_TARGETS[t] for t in targets)}"
            + (f" at buses {list(buses)}" if buses else "") + (f"; base {base_label}" if base_label else ""))
    conv = {}

    class Gen:
        def __iter__(self):
            for ti, lam in enumerate(values):
                t0 = time.perf_counter()
                try:
                    case = scale_case(build(), lam, targets, buses)
                    t1 = time.perf_counter()
                    res, hrows, hinfo = _solve(case, profile, opts, history)
                except Exception as exc:  # recorded, never silent
                    if isinstance(exc, SeriesError) or type(exc).__name__ == "ProfileRequirementError":
                        raise                         # a refusal of the request, not a failed point of the ramp
                    conv[lam] = False
                    yield {"ti": ti, "ts": timestamp, "res": None, "error": f"{type(exc).__name__}: {exc}",
                           "wall_build_s": time.perf_counter() - t0, "axis_value": lam}
                    continue
                conv[lam] = bool(res.converged)
                yield {"ti": ti, "ts": timestamp, "res": res, "wall_build_s": t1 - t0, "history": hrows,
                       "hinfo": hinfo, "axis_value": lam}

        def summary(self):
            ok = [v for v in values if conv.get(v)]
            bad = [v for v in values if v in conv and not conv[v]]
            return {"ramp.last_converged_value": max(ok) if ok else None,
                    "ramp.first_not_converged_value": min(bad) if bad else None}

    prof = profile if isinstance(profile, str) else profile.name
    key = {"engine": "iescore", "series": "ramp", "targets": list(targets), "values": values,
           "buses": list(buses) if buses else None, "profile": str(profile), "base": base_label, "timestamp": timestamp,
           "opts": None if opts is None else repr(opts), "history": bool(history), "vsi": bool(kw.get("vsi")),
           "overlay": (kw.get("branch_overlay") or {}).get("sha256"), **(run_key_extra or {})}
    run = {"label": label or f"ramp {','.join(targets)} {values[0]}..{values[-1]} {prof} {base_label}".strip(),
           "series": "ramp", "inputs": desc}
    meta = {"ramp.targets": ",".join(targets), "ramp.buses": ",".join(map(str, buses)) if buses else "",
            "ramp.base": base_label}
    return export_series(Gen(), out_dir, run=run, opts=opts, run_key=key, history=history, adapter=RAMP_ADAPTER,
                         axis={"name": axis_name, "unit": "-", "description": desc}, extra_meta=meta, **kw)


# ------------------------------------------------------------------------------------------- inputs_year.npz
def read_timestamps_file(path) -> list:
    """Timestamps of a list file ('YYYY-MM-DD HH:MM' or ISO first column; '#' comments), e.g. season_sample_v1.txt."""
    out = []
    with open(path, "r", encoding="utf-8-sig") as fh:
        for line in fh:
            s = line.split("#", 1)[0].strip()
            if s:
                out.append(s.split("\t")[0].strip().replace("T", " ")[:16])
    return out


def _init_worker(sweep_args, extra):
    from iescore import sweep
    sweep._init(*sweep_args)
    _W.clear()
    _W.update(extra)


def _npz_task(task):
    return [_npz_row(t) for t in task]


def _npz_row(arg):
    """Worker: solve one dataset row with the globals iescore.sweep._init set and encode its step; plain data out."""
    from iescore import ies134, sweep
    from iescore.system import Control, SolveOptions
    from ..writer import encode_step
    ti, r, want_topo = arg
    D, raw, cfg = sweep._G["D"], sweep._G["raw"], sweep._G["cfg"]
    v = "25" if cfg["wtpv"] in ("v2025", "2025") else "26"
    ts = str(D["ts"][r])[:16]
    tsi = ts.replace(" ", "T")
    t0 = time.perf_counter()
    try:
        inp = ies134.dataset_inputs(raw, D["P"][r], D["H"][r], D["G"][r], D["C"][r], D["WT" + v][r], D["PV" + v][r],
                                    q_rule=cfg["q_rule"], label=f"dataset {ts}", wtpv=f"v20{v}", timestamp=ts)
        ctrl = Control(**cfg["control"]) if cfg["control"] else Control()
        case = ies134.build_case(inp, topology=cfg["topology"], raw=raw, control=ctrl)
        t1 = time.perf_counter()
        opts = SolveOptions(thermal_fallback=cfg["thermal_fallback"], thermal_solver=cfg["thermal_solver"])
        res, hrows, hinfo = _solve(case, cfg["profile"], opts, _W.get("history", False))
        topo, ids, tmeta = build_topology(res, _W.get("overlay"))
        rows, meta = step_rows(res, ids, opts, t1 - t0, history=hrows, vsi=_W.get("vsi", False))
        enc = encode_step(_W["run_id"], ti, tsi, rows, subset=_W.get("subset"), with_ids=want_topo)
        return {"row": r, "ti": ti, "ts": tsi, "enc": enc, "meta": meta, "digest": topology_digest(topo),
                "topo": (topo, tmeta, run_info(res, opts)) if want_topo else None, "error": None, "hinfo": hinfo}
    except Exception as exc:  # recorded, never silent
        rows, err = _failed_rows(f"{type(exc).__name__}: {exc}", time.perf_counter() - t0)
        enc = encode_step(_W["run_id"], ti, tsi, rows, subset=_W.get("subset"))
        return {"row": r, "ti": ti, "ts": tsi, "enc": enc, "meta": [], "digest": None, "topo": None, "error": err,
                "hinfo": None}


def _bounded(pool, func, tasks, window: int):
    """pool.apply_async over ``tasks`` with at most ``window`` tasks in flight; yields results in order."""
    pending = collections.deque()
    it = iter(tasks)
    for t in it:
        pending.append(pool.apply_async(func, (t,)))
        if len(pending) >= window:
            break
    while pending:
        res = pending.popleft().get()
        nxt = next(it, None)
        if nxt is not None:
            pending.append(pool.apply_async(func, (nxt,)))
        yield res


def export_npz_series(npz, out_dir, *, rows=None, timestamps=None, profile="legacy", topology="DEMO", wtpv="v2025",
                      q_rule="qs", control=None, legacy_dir=None, thermal_fallback: bool = True,
                      thermal_solver: str = "decoupled", workers: int = 1, label=None, xlsx: bool = False,
                      quantities=None, overwrite: bool = False, chunksize: int = 4, history: bool = False,
                      vsi: bool = False, branch_overlay=None, window: int | None = None, record_host: bool = False,
                      **writer_kw):
    """Rows (0-based indexes) or timestamps ('YYYY-MM-DD HH:MM') of ``npz`` as one package; ``control`` is the dict of
    iescore.sweep (e.g. {'mode': 'dc_ebm', 'hs1_base': 19.5}).  Returns the path of package.json."""
    from iescore import sweep
    from ..writer import PackageWriter, run_id_of, sha256_file, subset_spec
    sweep._single_thread_blas()
    D = sweep._load_npz(npz)
    stamps = [str(x)[:16] for x in D["ts"]]
    del D
    if timestamps is not None:
        index = {s: i for i, s in enumerate(stamps)}
        missing = [t for t in timestamps if t.replace("T", " ")[:16] not in index]
        if missing:
            raise SeriesError(f"{len(missing)} timestamps not in {npz}: {missing[:5]}")
        rows = [index[t.replace("T", " ")[:16]] for t in timestamps]
    rows = list(range(len(stamps))) if rows is None else [int(r) for r in rows]
    if not rows:
        raise SeriesError("no rows selected")
    bad = [r for r in rows if not 0 <= r < len(stamps)]
    if bad:
        raise SeriesError(f"rows {bad[:5]} outside 0..{len(stamps) - 1} of {npz}")
    if len(set(rows)) != len(rows):
        dup = sorted({stamps[r] for r in rows if rows.count(r) > 1})
        raise SeriesError(f"a row / timestamp appears twice ({dup[:5]}): one step per timestamp")
    args = (str(npz), legacy_dir, profile, topology, wtpv, q_rule, control or {}, thermal_fallback, thermal_solver)
    npz_sha = sha256_file(npz)
    key = {"engine": "iescore", "series": "npz", "npz_sha256": npz_sha, "rows": rows, "profile": profile,
           "topology": topology, "wtpv": wtpv, "q_rule": q_rule, "control": control or {"mode": "demo"},
           "thermal_fallback": bool(thermal_fallback), "thermal_solver": thermal_solver}
    if history or vsi or branch_overlay is not None:          # opt-in extras change the content: part of the key
        key.update(history=bool(history), vsi=bool(vsi), overlay=(branch_overlay or {}).get("sha256"))
    run_id = run_id_of(key)
    extra = {"run_id": run_id, "subset": subset_spec(quantities), "history": bool(history), "vsi": bool(vsi),
             "overlay": branch_overlay}
    work = [(ti, r, ti == 0) for ti, r in enumerate(rows)]
    pool = None
    if workers <= 1:
        sweep._init(*args)
        _W.clear()
        _W.update(extra)
        results = (out for w_ in work for out in [_npz_row(w_)])
        workers = 1
    else:
        import multiprocessing as mp
        pool = mp.get_context("spawn").Pool(workers, initializer=_init_worker, initargs=(args, extra))
        tasks = [work[i:i + chunksize] for i in range(0, len(work), chunksize)]
        results = (out for chunk in _bounded(pool, _npz_task, tasks, window or 2 * workers) for out in chunk)
    ok = False
    w = None
    infos = []
    try:
        digest = None
        for out in results:
            ti, ts = out["ti"], out["ts"]
            if w is None:
                if out["topo"] is None:
                    raise SeriesError(f"the first step (row {out['row']}, {out['ts']}) failed: {out['error']}; choose "
                                      "another first row")
                topo, tmeta, info = out["topo"]
                digest = out["digest"]
                info.update({"label": label or f"npz {len(rows)} steps {profile} {topology}", "series": "npz",
                             "inputs": f"inputs_year.npz rows ({len(rows)}), wtpv {wtpv}, q_rule {q_rule}",
                             "npz_sha256": npz_sha, "adapter": SERIES_ADAPTER["name"]})
                info.pop("case_identity", None)
                if branch_overlay is not None:
                    info["branch_overlay"] = {"source": branch_overlay["source"], "sha256": branch_overlay["sha256"]}
                w = PackageWriter(out_dir, info, overwrite=overwrite, quantities=quantities, adapter=SERIES_ADAPTER,
                                  run_key=key, history={"captured": True} if history else None, workers=workers,
                                  record_host=record_host, **writer_kw)
                if w.run_id != run_id:
                    raise SeriesError(f"run_id {w.run_id} of the writer differs from {run_id} of the workers")
                w.write_topology(topo)
                for k, v in tmeta:
                    w.add_meta(k, v)
                w.add_meta("dataset_rows", ",".join(map(str, rows)) if len(rows) <= 2000 else f"{len(rows)} rows")
            elif out["digest"] is not None and out["digest"] != digest:
                raise SeriesError(f"row {out['row']}: topology differs from the first step")
            w.add_encoded(out["enc"], error=out["error"])
            infos.append(out["hinfo"])
            w.add_meta("dataset_row", out["row"], ti, ts)
            for k, v in out["meta"]:
                w.add_meta(k, v, ti, ts)
        if history:
            w.history_info = _history_info(infos) or {"captured": True}
        ok = True
    finally:
        if pool is not None:
            if ok:
                pool.close()
            else:
                pool.terminate()
            pool.join()
        if not ok and w is not None:
            w.abort()                                    # an error leaves no package behind
    return w.close(xlsx=xlsx)
