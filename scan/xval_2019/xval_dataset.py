"""Build the corrected annual dataset ies134_2019_steady_v1 (and the legacy-profile companion) from the cross-validated
full-year runs, plus the small summary tables and figures of docs/dataset/.

usage: python -I xval_dataset.py build --runs-dir OUT --npz inputs_year.npz --out-dir datasets/ies134_2019_steady_v1
                                       --alternate branch_multi_gated_legacy.json branch_multi_gated_corrected.json
       python -I xval_dataset.py revise --dataset datasets/ies134_2019_steady_v1 --backup-dir DIR
                                       [--evidence-dir datasets/ies134_2019_steady_v1_xval] [--what TEXT]
       python -I xval_dataset.py verify --dataset datasets/ies134_2019_steady_v1
       python -I xval_dataset.py report --dataset datasets/ies134_2019_steady_v1 --docs docs/dataset [--tables-only]
                                       [--figures fig1 ... fig5]
build: per profile P in (corrected, legacy) reads OUT/ies_P_tight.npz (values: iescore 0.3.0 with xval_ies_run.py
  --tight, i.e. electric 1e-12 p.u., gas 1e-11 m3/h, heat/cold 1e-13 kg/s and 1e-12 K), OUT/ref_P_tight.npz (ref-v1
  tight; ref_legacy_tight_merged.npz for the legacy profile, see its meta 'merged') and OUT/cmp_P_{default,tight_year}.npz
  (per-row deviations written by xval_compare.py --per-row), and writes P/{electric,gas,heat,cold,system}.npz
  (compressed; pyarrow is not installed in the project envs, so no Parquet), schema.json and manifest.json (which
  records the sha256 of schema.json). Every timestamp carries its per-field deviation from ref-v1 at default and at
  tight tolerance. --alternate takes the xval_branch.py --gate outputs (every solution needs its evaluator T2 status).
  Provenance: the manifest records the sha256 of the code that ran the build (every repository module it loaded, and
  cases/gates_v1.yaml), separately from the code records of the engine runs (code_sha256_values_run,
  code_sha256_crosscheck_run), and the sha256 of every input file it read. The ref-v1 specs go into the manifest as
  content (the run meta's run_key.spec, else the inlined JSON); a spec that is only a file path is refused.
revise: bring an existing build to the current layout without touching the values: recompute the derived limit bits
  from its own arrays (every earlier bit must come out identical), update the manifest records and regenerate
  schema.json. All checks of all profiles run before anything is written; the replaced files are first copied to
  --backup-dir (required whenever revise writes) and verified; the new files are then moved in with os.replace,
  manifest.json last, and the backup is restored if a step fails. The per-carrier files are never rewritten; system.npz
  only if limit_bits change (every other array is checked equal). The revisions[] entry describes the changes it
  detected (files, bits, manifest keys added / removed / renamed / changed, schema.json), plus --what if given.
verify: sha256 of every file against manifest.json (schema.json too when the manifest records schema_sha256).
report: docs/dataset tables (extremes by month, never by timestamp) and figures; fig5 shows the dispatch class per
  quarter-hour and ALTERNATE_SOLUTION as monthly counts only (no per-timestamp positions in the repository).
Flags (system.npz 'flag'): 0 VALID, 1 DISPATCH_INVALID (the heat or cold slack absorbs power: the fixed Demo dispatch
  exceeds the demand; the equations are solved, the operating point is not admissible), 2 ALTERNATE_SOLUTION (two or
  three solutions of the same equations were found by scan/xval_2019/xval_branch.py; the stored state is solution 1,
  iescore's cold-start state; the others are listed in manifest.json). A timestamp without the flag is not proven unique.
  Precedence ALTERNATE_SOLUTION > DISPATCH_INVALID > VALID; the separate booleans are kept too. limit_bits: enforced T3
  limits of cases/gates_v1.yaml (enforcement: enforce) that the state violates (bit order in manifest.json). T3-L-GASP
  is evaluated on both pressure bases, as gates_v1 asks (DI-21 unresolved): the stored gauge value (bit 1) and the
  absolute value = gauge + p_offset_kPa 101.325 (last bit).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
for p in (REPO / "iescore", HERE):
    sys.path.insert(0, str(p))
import xval_common as xc  # noqa: E402

PROFILES = {"corrected": {"topology": "CFG", "wtpv": "v2026", "q_rule": "qs", "label": "derived/legacy-inject 2019, "
                          "iescore/corrected (Re = v d/nu, absolute pressure in the p^2 law, exact 1/3.6, load outlet water "
                          "mixed into the return network), CFG topology (E107 N22-N131, E108 N20-N132, E109 N21-N133), "
                          "WT/PV v2026, Q = P Qd/Pd"},
            "legacy": {"topology": "DEMO", "wtpv": "v2025", "q_rule": "qs", "label": "derived/legacy-inject 2019, "
                       "iescore/legacy (the equations MAIN.m solves: Re x rho, 300 kPa used directly in the p^2 law, 0.278, "
                       "Tr = To at loads), DEMO topology, WT/PV v2025, Q = P Qd/Pd"}}
FLAGS = {0: "VALID", 1: "DISPATCH_INVALID", 2: "ALTERNATE_SOLUTION"}
HOST_NOTE = "Linux x86_64 compute server of the project (host name not recorded)"


REF_PROFILES = ("asis", "legacy", "corrected")


def spec_content(spec, where: str):
    """A ref-v1 spec as content for the manifest: a dict stays, JSON text is parsed, a profile name becomes
    {"profile": name}, an existing JSON file is inlined. Anything else is a file path that cannot be inlined, and a
    path never goes into the manifest (it would be a host path such as /home/<user>/...): refused."""
    if spec is None or isinstance(spec, dict):
        return spec
    s = str(spec)
    if s.lstrip().startswith("{"):
        return json.loads(s)
    if s in REF_PROFILES:
        return {"profile": s}
    if s.endswith(".json") and Path(s).is_file():
        return json.loads(Path(s).read_text(encoding="utf-8"))
    raise SystemExit(f"{where}: the ref-v1 spec is recorded only as the file path {Path(s).name!r}, which cannot be "
                     "inlined from here; a path is not written into the manifest. Run ref-v1 with the current "
                     "xval_ref_run.py (its meta holds the spec content) or build from where the spec file exists")


def run_spec(meta: dict, where: str):
    """The spec of a ref-v1 run: the validated content in the meta's run_key (current xval_ref_run.py), else the
    recorded spec as content."""
    rk = (meta.get("run_key") or {}).get("spec")
    return rk if isinstance(rk, dict) else spec_content(meta.get("spec"), where)


CARRIER_FILES = ("electric", "gas", "heat", "cold")


def labels():
    from iescore import ies134
    raw = ies134.load_legacy()
    L = raw["labels"]
    gen_bus = raw["gen"][:, 0].astype(int)
    return {"electric": {"bus": list(L["ebus"])[:xc.NB], "branch": list(L["ebranch"])[:xc.NBR],
                         "gen": [f"gen{i + 1}@{L['ebus'][b - 1]}" for i, b in enumerate(gen_bus)]},
            "gas": {"node": list(L["gnode"]), "pipe": list(L["gpipe"])},
            "heat": {"node": list(L["hnode"]), "pipe": list(L["hpipe"])},
            "cold": {"node": list(L["cnode"]), "pipe": list(L["cpipe"])}}, raw


GATES = REPO / "cases" / "gates_v1.yaml"


def enforced_limits():
    """Enforced T3 limits of cases/gates_v1.yaml, its version, and the gauge-to-absolute pressure offset (kPa)."""
    import yaml
    doc = yaml.safe_load(GATES.read_text(encoding="utf-8"))
    lims = [g for g in doc["gates"] if g.get("tier") == "T3" and g.get("kind") == "limit" and g.get("enforcement") == "enforce"]
    p_off = float(doc["model_conventions"]["exact"]["gas_law"]["p_offset_kPa"])
    return lims, doc.get("gates_version"), p_off


# bases on which a limit is evaluated: the first gets the limit's position in the YAML order, further bases are
# appended after all limits (so bit positions of an earlier build never move)
BASES = {"T3-L-GASP": [("gauge", 0.0, "stored node pressure (reported gauge in both profiles; in the legacy profile this "
                                      "number entered the p^2 law as if absolute, DI-21)"),
                       ("absolute", None, "stored node pressure + p_offset_kPa (cases/gates_v1.yaml model_conventions."
                                          "exact.gas_law), i.e. the gauge value read as gauge")]}


def limit_quantities(S: dict) -> dict:
    """Per timestamp (low side, high side) of the quantity each enforced T3 limit bounds (None = side not used)."""
    return {"T3-L-V": (np.nanmin(S["e_Vm"], axis=1), np.nanmax(S["e_Vm"], axis=1)),
            "T3-L-GASP": (np.nanmin(S["g_P"], axis=1), np.nanmax(S["g_P"], axis=1)),
            "T3-L-DS-S": (None, np.hypot(S["DS_P"], S["DS_Q"])), "T3-L-GS1": (None, S["GS1"]),
            "T3-L-HS1": (None, S["HS1_exact"]), "T3-L-CCHP-P": (None, S["CCHP_E"]),
            "T3-L-WT1-Q": (S["WT1_Q"], S["WT1_Q"])}


def limit_bits(S: dict, lims: list, p_off: float) -> tuple:
    """Bitmask of violated enforced T3 limits (only the quantities this dataset holds) and the bit table."""
    q = limit_quantities(S)
    n = len(S["DS_P"])
    bits = np.zeros(n, np.int64)
    first, extra = [], []
    for g in lims:
        if g["id"] not in q:
            continue
        bases = BASES.get(g["id"], [(None, 0.0, None)])
        first.append((g, *bases[0]))
        extra += [(g, *b) for b in bases[1:]]
    used = []
    for k, (g, basis, off, desc) in enumerate(first + extra):
        off = p_off if off is None else off
        lo, hi = g["bounds"]
        vlo, vhi = q[g["id"]]
        vlo = None if vlo is None else vlo + off
        vhi = vhi + off
        below = np.zeros(n, bool) if (lo is None or vlo is None) else vlo < float(lo) - 1e-9
        above = np.zeros(n, bool) if not isinstance(hi, (int, float)) else vhi > float(hi) + 1e-9
        bad = below | above
        bits[bad] |= (1 << k)
        rec = {"bit": k, "id": g["id"], "quantity": g["quantity"], "bounds": g["bounds"], "unit": g.get("unit"),
               "n_violating": int(bad.sum()), "n_below": int(below.sum()), "n_above": int(above.sum()),
               "observed_min": float(np.nanmin(vhi if vlo is None else vlo)), "observed_max": float(np.nanmax(vhi))}
        if basis is not None:
            rec.update(basis=basis, offset_kPa=off, basis_meaning=desc)
        used.append(rec)
    return bits, used


def wt1_q(qg: np.ndarray, gen_index: int) -> np.ndarray:
    return qg[:, gen_index]


def build_inputs_sha(files: dict) -> dict:
    return {k: (xc.sha256_file(v) if v and Path(v).exists() else None) for k, v in files.items()}


def crosscheck_meanings(dev: dict) -> dict:
    """What the two deviation matrices compare (they are not both deviations of the stored values)."""
    txt = {"default": "per timestamp and field: max over elements of |iescore default - ref-v1 default| (native units); "
                      "both engines at their default tolerances, i.e. NOT a deviation of the stored (tight) values",
           "tight_year": "per timestamp and field: max over elements of |iescore tight - ref-v1 tight| (native units); "
                         "iescore tight = the stored values"}
    for tag, d in dev.items():
        d["meaning"] = txt.get(tag, d.get("meaning"))
    return dev


def merged_note(merged) -> str | None:
    if not isinstance(merged, dict):
        return None
    return (f"{len(merged.get('rows_replaced_1based', []))} rows of the cross-check come from a rerun with the spec in "
            "'merged' (heat iteration cap raised): the tight ref-v1 configuration (cap.H 1000) stops before convergence "
            "there under NREL omega 1/16. Their xval_tight_year_absdiff compares iescore with that rerun. A ref-v1 "
            "configuration limit (octave track), not a difference of the equations.")


def build(a):
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    D = xc.load_year_npz(a.npz)
    ts = np.array([str(t)[:16] for t in D["ts"]])
    lab, raw = labels()
    lims, gver, p_off = enforced_limits()
    alt, alt_detail = {}, {}
    read = {"inputs_npz": a.npz}
    for f in a.alternate or []:                      # xval_branch.py --gate outputs (multiple-solution search)
        b = json.loads(Path(f).read_text(encoding="utf-8"))
        if b.get("profile") not in PROFILES or not all("n_solutions_found" in x for x in b.get("records", [])):
            raise SystemExit(f"{f}: not an xval_branch.py search output (records with n_solutions_found); the first "
                             "two-branch test files (branch_<profile>.json) have another format")
        recs = [x for x in b["records"] if x["n_solutions_found"] >= 2]
        ungated = sum(1 for x in recs for s_ in x["solutions"] if not (s_.get("T2") or {}).get("status"))
        if ungated:
            raise SystemExit(f"{f}: {ungated} solutions without an evaluator T2 status; rerun xval_branch.py with --gate "
                             "on the multiple-solution timestamps (xval_branch.py select --screen writes them)")
        read[f"alternate_{b['profile']}"] = f
        alt.setdefault(b["profile"], [])
        alt[b["profile"]] += [x["ts"] for x in recs if x["ts"] not in alt[b["profile"]]]
        for x in recs:
            alt_detail.setdefault(b["profile"], {})[x["ts"]] = {
                "n_solutions_found": x["n_solutions_found"], "stored": "solution 1 (iescore cold start)",
                "ref_v1_state_is_solution": x["ref_v1_state_is_solution"],
                "solutions": [{"HS1_exact_MW": s_["HS1_exact_MW"], "m_H8_H9_t_h": s_["m_H8_H9_t_h"],
                               "found_by": s_["found_by"][0], "T2": (s_.get("T2") or {}).get("status")} for s_ in x["solutions"]]}
    gen_bus = raw["gen"][:, 0].astype(int)
    manifest = {"dataset": "ies134_2019_steady_v1", "created": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                "status": "internal; IES-134 data terms unresolved -- do not publish", "profiles": {}}
    for prof, spec in PROFILES.items():
        A, ma = xc.load_npz(Path(a.runs_dir) / f"ies_{prof}_tight.npz")
        rname = "ref_legacy_tight_merged.npz" if prof == "legacy" else f"ref_{prof}_tight.npz"
        R, mr = xc.load_npz(Path(a.runs_dir) / rname)
        read[f"values_{prof}"] = Path(a.runs_dir) / f"ies_{prof}_tight.npz"
        read[f"crosscheck_{prof}"] = Path(a.runs_dir) / rname
        cross_spec = run_spec(mr, rname)
        if isinstance(mr.get("merged"), dict):           # the patch spec as content (merge records it so)
            mr["merged"]["spec"] = spec_content(mr["merged"].get("spec"), f"{rname} (merged rows)")
        pdir = out / prof
        pdir.mkdir(exist_ok=True)
        files = {}
        for car in CARRIER_FILES:
            arrs = {k[2:]: A[k].astype(np.float64) for k, v in xc.LAYOUT.items() if v[0] == car and v[1] != "scalar"}
            for kind, names in lab[car].items():
                arrs[f"label_{kind}"] = np.array(names)
            np.savez_compressed(pdir / f"{car}.npz", **arrs)
            files[f"{car}.npz"] = sorted(arrs)
        # system scalars, flags, cross-check
        S = {k: A[k] for k in xc.LAYOUT}
        S["WT1_Q"] = wt1_q(A["e_Qg"], int(np.where(gen_bus == 19)[0][0]))
        conv = A["status"] == 0
        inv = (A["valid"] == 1) & conv
        alt_rows = np.zeros(len(ts), bool)
        for t in alt.get(prof, []):
            alt_rows[ts == t] = True
        flag = np.where(alt_rows, 2, np.where(inv, 1, 0)).astype(np.int8)
        flag[~conv] = -1
        bits, used = limit_bits(S, lims, p_off)
        sysd = {"ts": ts, "flag": flag, "dispatch_invalid": inv, "alternate_solution": alt_rows, "converged": conv,
                "mh1_pruned_nodes": A["n_pruned"].astype(np.int16), "heat_reversed_pipes": A["n_rev_h"].astype(np.int16),
                "limit_bits": bits, "heat_load_MW": np.asarray(D["H"], float).sum(axis=1),
                "identity": A.get("identity", np.array([""] * len(ts)))}
        for k in xc.SCALARS:
            sysd[k] = A[k].astype(np.float64)
        dev = {}
        for tag in ("default", "tight_year"):
            p = Path(a.runs_dir) / f"cmp_{prof}_{tag}.npz"
            if not p.exists():
                continue
            read[f"cmp_{prof}_{tag}"] = p
            with np.load(p) as C:
                rows = C["rows"]
                m = np.full((len(ts), len(xc.LAYOUT)), np.nan)
                m[rows, :] = np.column_stack([C[k] for k in xc.LAYOUT])
                sysd[f"xval_{tag}_absdiff"] = m
                sysd["xval_fields"] = np.array(list(xc.LAYOUT))
                dev[tag] = {"file": p.name, "rows": int(len(rows))}
        crosscheck_meanings(dev)
        np.savez_compressed(pdir / "system.npz", **sysd)
        files["system.npz"] = sorted(sysd)
        man = {"label": spec["label"], "topology": spec["topology"], "wtpv": spec["wtpv"], "q_rule": spec["q_rule"],
               "n_timestamps": int(len(ts)), "first": str(ts[0]), "last": str(ts[-1]), "step_min": 15,
               "values_engine": {"engine": "iescore", "version": ma.get("iescore_version"), "options": ma.get("options"),
                                 "host": HOST_NOTE, "env": ma.get("env")},
               "crosscheck_engine": {"engine": "ref-v1 (Octave, derived from legacy MAIN.m)", "spec": cross_spec,
                                     "engine_sha256": (mr.get("octave") or {}).get("engine_sha256"),
                                     "octave": (mr.get("octave") or {}).get("octave_version"),
                                     "matpower": (mr.get("octave") or {}).get("matpower_version"), "host": HOST_NOTE,
                                     "note": merged_note(mr.get("merged"))},
               "crosscheck_files": dev,
               "inputs": {"file": ma.get("npz"), "sha256": ma.get("npz_sha256"), "wtpv": spec["wtpv"],
                          "q_rule": "Q = P * Qd/Pd of the static Edata bus table (0 where Pd = 0)",
                          "ref_inputs_mat": mr.get("inputs"), "ref_inputs_mat_sha256": mr.get("inputs_sha256")},
               "demo_sha256": ma.get("demo_sha256"), "code_sha256_values_run": ma.get("code_sha256"),
               "code_sha256_crosscheck_run": mr.get("code_sha256"),
               "counts": {"converged": int(conv.sum()), "VALID": int(np.sum(flag == 0)), "DISPATCH_INVALID": int(np.sum(flag == 1)),
                          "ALTERNATE_SOLUTION": int(np.sum(flag == 2)), "dispatch_invalid_total": int(inv.sum()),
                          "mh1": int(np.sum(A["n_pruned"] > 0))},
               "alternate_solution_timestamps": [str(t) for t in ts[alt_rows]],
               "alternate_solution_details": alt_detail.get(prof, {}),
               "values_file": {"name": f"ies_{prof}_tight.npz", "label": ma.get("label")},
               "crosscheck_file": {"name": rname, "label": mr.get("label"), "merged": mr.get("merged")},
               "limit_bits": used, "gates_version": gver, "p_offset_kPa": p_off, "files": files}
        man["file_sha256"] = {f.name: xc.sha256_file(f) for f in sorted(pdir.glob("*.npz"))}
        manifest["profiles"][prof] = man
    manifest["revision"] = 0
    manifest["build"] = {"code_sha256": xc.loaded_code_hashes(GATES), "inputs_read_sha256": build_inputs_sha(
        {k: str(v) for k, v in read.items()}), "inputs_read_names": {k: Path(v).name for k, v in read.items()},
        "meaning": "code_sha256: every repository module this build loaded (and cases/gates_v1.yaml), LF-normalised; "
                   "the engine runs keep their own records (profiles.*.code_sha256_values_run / _crosscheck_run)"}
    manifest["flags"] = {str(k): v for k, v in FLAGS.items()} | {"-1": "not converged (none in v1)"}
    manifest["units"] = {k: v[3] for k, v in xc.LAYOUT.items()}
    manifest["fields"] = {k: {"carrier": v[0], "element": v[1], "size": v[2], "unit": v[3], "description": v[4]}
                          for k, v in xc.LAYOUT.items()}
    stxt = schema_text()
    manifest["schema_sha256"] = sha256_bytes(stxt)
    write_atomic(out / "schema.json", stxt)
    write_atomic(out / "manifest.json", manifest_text(manifest))
    print(json.dumps({p: m["counts"] for p, m in manifest["profiles"].items()}))


def sha256_bytes(text: str) -> str:
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_atomic(path: Path, text: str) -> None:
    """Write UTF-8 bytes (no newline translation, so the sha256 is the same on Linux and Windows) through a temporary
    file in the same directory and os.replace."""
    tmp = Path(str(path) + ".tmp")
    tmp.write_bytes(text.encode("utf-8"))
    os.replace(tmp, path)


def manifest_text(man: dict) -> str:
    return json.dumps(man, indent=1, default=str)


def schema_text() -> str:
    return json.dumps(schema(), indent=1)


def schema() -> dict:
    """JSON Schema (draft 2020-12) of manifest.json plus the array layout of the .npz files (x-arrays)."""
    arrays = {}
    for k, (car, kind, size, unit, desc) in xc.LAYOUT.items():
        f = "system.npz" if kind == "scalar" else f"{car}.npz"
        arrays[f"{f}:{k if kind == 'scalar' else k[2:]}"] = {"dtype": "float64", "shape": ["n_timestamps"] if kind == "scalar"
                                                             else ["n_timestamps", size], "unit": unit, "element": kind,
                                                             "description": desc}
    for k, d in {"ts": ("<U16", "timestamp YYYY-MM-DD HH:MM (local, 15-min steps of 2019)"),
                 "flag": ("int8", "0 VALID, 1 DISPATCH_INVALID, 2 ALTERNATE_SOLUTION, -1 not converged"),
                 "dispatch_invalid": ("bool", "heat or cold slack absorbs power"),
                 "alternate_solution": ("bool", "two or more solutions of the same equations found (xval_branch.py); "
                                        "the stored state is solution 1"),
                 "converged": ("bool", "engine converged"), "mh1_pruned_nodes": ("int16", "MH1-pruned heat nodes"),
                 "heat_reversed_pipes": ("int16", "heat pipes with m < 0"),
                 "limit_bits": ("int64", "violated enforced T3 limits; bit k = profiles.<p>.limit_bits[k] of manifest.json "
                                "(T3-L-GASP twice: bit 1 gauge basis, last bit absolute basis)"),
                 "heat_load_MW": ("float64", "total heat load of the input row"),
                 "identity": ("<U", "iescore case identity derived/legacy-inject/<ts>/<wtpv>/qs@<digest>[+<topology hash>]"),
                 "xval_fields": ("<U", "field names of the xval_* columns (xval_common.LAYOUT order)"),
                 "xval_default_absdiff": ("float64", "[n_timestamps, n_fields] max over elements of |iescore default - "
                                          "ref-v1 default|: both engines at default tolerance (not the stored values)"),
                 "xval_tight_year_absdiff": ("float64", "[n_timestamps, n_fields] max over elements of |iescore tight (the "
                                             "stored values) - ref-v1 tight| (when present)")}.items():
        arrays[f"system.npz:{k}"] = {"dtype": d[0], "description": d[1]}
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": "ies134_2019_steady_v1/manifest",
            "title": "IES-134 2019 steady-state dataset v1 manifest", "type": "object",
            "required": ["dataset", "created", "status", "profiles", "flags", "units", "fields", "revision", "build"],
            "properties": {
                "dataset": {"const": "ies134_2019_steady_v1"}, "created": {"type": "string"}, "status": {"type": "string"},
                "flags": {"type": "object"}, "units": {"type": "object"}, "fields": {"type": "object"},
                "revision": {"type": "integer", "minimum": 0}, "revised": {"type": "string"},
                "schema_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                "build": {"type": "object", "required": ["code_sha256"], "properties": {
                    # null: revision 0 of v1 did not record them (revise writes null with an explanation)
                    "code_sha256": {"type": ["object", "null"], "additionalProperties": {"type": "string", "pattern": SHA}},
                    "inputs_read_sha256": {"type": ["object", "null"], "additionalProperties": {"type": ["string", "null"]}},
                    "inputs_read_names": {"type": "object"}, "meaning": {"type": "string"}}},
                "revisions": {"type": "array", "items": {"type": "object", "required": ["revision", "date", "what"],
                                                         "properties": {"revision": {"type": "integer", "minimum": 0},
                                                                        "what": {"type": "string"}}}},
                "profiles": {"type": "object", "additionalProperties": {
                    "type": "object",
                    "required": ["label", "topology", "wtpv", "n_timestamps", "values_engine", "crosscheck_engine", "inputs",
                                 "counts", "files", "file_sha256"],
                    "properties": {"topology": {"enum": ["CFG", "DEMO"]}, "wtpv": {"enum": ["v2025", "v2026"]},
                                   "n_timestamps": {"type": "integer", "minimum": 1}, "counts": {"type": "object"},
                                   # ref-v1 specs are content, never a file path
                                   "crosscheck_engine": {"type": "object", "properties": {"spec": {"type": ["object", "null"]}}},
                                   "crosscheck_file": {"type": "object", "properties": {"merged": {
                                       "type": ["object", "null"], "properties": {"spec": {"type": ["object", "null"]}}}}},
                                   "limit_bits": {"type": "array", "items": {"type": "object", "required": [
                                       "bit", "id", "bounds", "n_violating"], "properties": {
                                       "basis": {"enum": ["gauge", "absolute"]}}}},
                                   "file_sha256": {"type": "object", "additionalProperties": {"type": "string", "pattern": SHA}}}}}},
            "x-arrays": arrays}


SHA = "^[0-9a-f]{64}$"


# --------------------------------------------------------------------------------------------- revise / verify
def verify_files(ds: Path, man: dict) -> list:
    """Files whose sha256 differs from manifest.json (per profile; schema.json when the manifest records its sha256),
    as 'file: why'."""
    bad = []
    for prof, m in man["profiles"].items():
        for name, want in m["file_sha256"].items():
            f = ds / prof / name
            if not f.exists():
                bad.append(f"{prof}/{name}: missing")
            elif xc.sha256_file(f) != want:
                bad.append(f"{prof}/{name}: sha256 differs from manifest.json")
    if man.get("schema_sha256"):
        f = ds / "schema.json"
        if not f.exists():
            bad.append("schema.json: missing")
        elif xc.sha256_file(f) != man["schema_sha256"]:
            bad.append("schema.json: sha256 differs from manifest.json schema_sha256")
    return bad


def _ref_meta(path):
    """meta record of a state collection (only the meta member of the npz is read)."""
    with np.load(path, allow_pickle=False) as D:
        return json.loads(str(D["meta_json"])) if "meta_json" in D.files else {}


IDENT = __import__("re").compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _diff(old, new, path=""):
    """(added, removed, changed) key paths between two manifests. Dicts whose keys are all plain identifiers are
    compared key by key; anything else as a whole: a list, or a dict keyed by file names or timestamps (so no file
    name with a dot and no timestamp ever appears in a path)."""
    added, removed, changed = [], [], []
    if isinstance(old, dict) and isinstance(new, dict) and all(IDENT.match(str(k)) for k in list(old) + list(new)):
        for k in sorted(set(old) | set(new), key=str):
            q = f"{path}.{k}" if path else str(k)
            if k not in old:
                added.append(q)
            elif k not in new:
                removed.append(q)
            else:
                a, r, c = _diff(old[k], new[k], q)
                added += a
                removed += r
                changed += c
    elif json.dumps(old, sort_keys=True, default=str) != json.dumps(new, sort_keys=True, default=str):
        changed.append(path)
    return added, removed, changed


def _get(d, path):
    for k in path.split("."):
        d = d[k]
    return d


def manifest_changes(old: dict, new: dict, profiles) -> dict:
    """Key paths added / removed / renamed / changed by a revision (bookkeeping keys revision, revised, revisions
    left out). A removed and an added key with the same parent and the same value count as a rename. Paths that
    occur for every profile are written once as profiles.*.<key>."""
    skip = ("revision", "revised", "revisions")
    o = {k: v for k, v in old.items() if k not in skip}
    n = {k: v for k, v in new.items() if k not in skip}
    added, removed, changed = _diff(o, n)
    renamed = []
    for r in list(removed):
        for a in list(added):
            if r.rsplit(".", 1)[0] == a.rsplit(".", 1)[0] and \
                    json.dumps(_get(o, r), sort_keys=True, default=str) == json.dumps(_get(n, a), sort_keys=True, default=str):
                renamed.append(f"{r} -> {a.rsplit('.', 1)[-1]}")
                removed.remove(r)
                added.remove(a)
                break
    profiles = list(profiles)

    def fold(paths):
        out, seen = [], set()
        for q in paths:
            parts = q.split(".")
            if len(parts) > 2 and parts[0] == "profiles" and parts[1] in profiles:
                tail = ".".join(parts[2:])
                hits = [p_ for p_ in profiles if ".".join(["profiles", p_, tail]) in paths]
                key = ("profiles.*." + tail) if len(hits) == len(profiles) else q
            else:
                key = q
            if key not in seen:
                seen.add(key)
                out.append(key)
        return out
    return {"added": fold(added), "removed": fold(removed), "renamed": fold(renamed), "changed": fold(changed)}


def describe(file_changes: dict, mchg: dict, schema_change, what=None) -> str:
    """The revisions[].what text, built from the detected changes."""
    parts = []
    for f, c in sorted(file_changes.items()):
        parts.append(f"{f}: {c['array']} rewritten, bits added " + ", ".join(c["added_bits_described"]) if c["added_bits"]
                     else f"{f}: {c['array']} rewritten")
    if schema_change:
        parts.append(f"schema.json regenerated ({schema_change[0][:12]} -> {schema_change[1][:12]})")
    for kind in ("renamed", "added", "removed", "changed"):
        if mchg.get(kind):
            parts.append(f"manifest {kind}: " + ", ".join(mchg[kind]))
    txt = "; ".join(parts) + ". Values unchanged (carrier files byte-identical; system.npz arrays other than " \
                             "limit_bits identical)."
    return f"{what.strip()} [detected: {txt}]" if what else txt


def revise(a):
    """Bring an existing v1 build to the current layout (see the module docstring); transactional over all profiles."""
    import copy
    import shutil
    ds = Path(a.dataset)
    man = json.loads((ds / "manifest.json").read_text(encoding="utf-8"))
    bad = verify_files(ds, man)
    if bad:
        raise SystemExit("dataset does not match its manifest; not revised: " + "; ".join(bad))
    lims, gver, p_off = enforced_limits()
    prev_rev = int(man.get("revision", 0))
    old_man = copy.deepcopy(man)
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    # ---- phase 1: every check of every profile, in memory; nothing is written before all of them pass
    new_sys, file_changes, unchanged = {}, {}, []
    for prof, m in man["profiles"].items():
        pdir = ds / prof
        with np.load(pdir / "system.npz", allow_pickle=False) as Z:
            sysd = {k: np.array(Z[k]) for k in Z.files}
        with np.load(pdir / "electric.npz", allow_pickle=False) as E, np.load(pdir / "gas.npz", allow_pickle=False) as G:
            S = {k: sysd[k] for k in xc.SCALARS}
            S["e_Vm"], S["g_P"] = np.array(E["Vm"]), np.array(G["P"])
            lab_bus, lab_gen, qg = [str(x) for x in E["label_bus"]], [str(x) for x in E["label_gen"]], np.array(E["Qg"])
        gi = [i for i, g in enumerate(lab_gen) if g.endswith("@" + lab_bus[18])]   # bus 19 (WT1 + ES7), first row
        S["WT1_Q"] = wt1_q(qg, gi[0])
        bits, used = limit_bits(S, lims, p_off)
        old = sysd["limit_bits"].astype(np.int64)
        kept_bits = {b["bit"] for b in m["limit_bits"]}
        mask = sum(1 << k for k in kept_bits)
        if not np.array_equal(bits & mask, old & mask):   # recomputation must reproduce every earlier bit exactly
            raise SystemExit(f"{prof}: recomputed limit bits differ from the stored ones on the earlier bits; nothing revised")
        for b_old, b_new in zip(m["limit_bits"], used):
            if (b_old["id"], b_old.get("basis", "gauge" if b_old["id"] == "T3-L-GASP" else None)) != (b_new["id"], b_new.get("basis")) \
                    or b_old["n_violating"] != b_new["n_violating"]:
                raise SystemExit(f"{prof}: bit {b_old['bit']} ({b_old['id']}) does not match its recomputation; nothing revised")
        if not np.array_equal(bits, old):
            new_sys[prof] = (sysd, bits)
            added = [b for b in used if b["bit"] not in kept_bits]
            file_changes[f"{prof}/system.npz"] = {
                "array": "limit_bits", "added_bits": [b["bit"] for b in added],
                "added_bits_described": [f"{b['bit']} ({b['id']}{', ' + b['basis'] if b.get('basis') else ''})" for b in added],
                "sha256_before": m["file_sha256"]["system.npz"]}
        m["limit_bits"] = used
        m["gates_version"] = gver
        m["p_offset_kPa"] = p_off
        unchanged += [f"{prof}/{n}" for n in sorted(m["file_sha256"]) if n != "system.npz"]
        if "code_sha256" in m:                       # rev 0 kept the record of the iescore values run under this name
            m["code_sha256_values_run"] = m.pop("code_sha256")
        if a.evidence_dir:
            rf = Path(a.evidence_dir) / "states" / m["crosscheck_file"]["name"]
            if rf.exists():
                m["code_sha256_crosscheck_run"] = _ref_meta(rf).get("code_sha256")
        m.setdefault("code_sha256_crosscheck_run", None)
        crosscheck_meanings(m.get("crosscheck_files", {}))
        m["crosscheck_engine"]["note"] = merged_note((m.get("crosscheck_file") or {}).get("merged"))
    if prev_rev == 0 and "build" not in man:
        man["build"] = {"code_sha256": None, "inputs_read_sha256": None,
                        "meaning": "revision 0 (the original build) did not record the sha256 of its own scripts; "
                                   "profiles.*.code_sha256_values_run (formerly 'code_sha256') is the record of the iescore "
                                   "values run, which predates the build script. Each later revision records the code "
                                   "that produced it in revisions[].code_sha256."}
    stxt = schema_text()
    schema_old = xc.sha256_file(ds / "schema.json") if (ds / "schema.json").exists() else None
    schema_new = sha256_bytes(stxt)
    schema_change = (schema_old or "none", schema_new) if schema_old != schema_new else None
    man["schema_sha256"] = schema_new
    mchg = manifest_changes(old_man, man, man["profiles"])
    if not file_changes and not schema_change and not any(mchg.values()):
        print(json.dumps({"revision": prev_rev, "changed": [], "note": "nothing to revise"}))
        return
    if not a.backup_dir:
        raise SystemExit("revise would rewrite " + ", ".join(sorted(file_changes) + ["manifest.json"] + (["schema.json"] if schema_change else []))
                         + "; give --backup-dir (the replaced files are copied there first); nothing revised")
    # ---- phase 2: temporary files next to the targets, checked; backup of every file to be replaced, verified
    tmps = {}                                         # target relative path -> tmp path

    def drop_tmps():
        for t in tmps.values():
            Path(t).unlink(missing_ok=True)
    try:
        for prof, (sysd, bits) in new_sys.items():
            tmp = ds / prof / "system.tmp.npz"
            np.savez_compressed(tmp, **dict(sysd, limit_bits=bits))
            tmps[f"{prof}/system.npz"] = tmp
            with np.load(tmp, allow_pickle=False) as Z:   # every array except limit_bits must be unchanged
                same = sorted(Z.files) == sorted(sysd) and np.array_equal(Z["limit_bits"], bits) and all(
                    k == "limit_bits" or (Z[k].dtype == sysd[k].dtype and np.array_equal(Z[k], sysd[k], equal_nan=Z[k].dtype.kind == "f"))
                    for k in sysd)
            if not same:
                raise SystemExit(f"{prof}: rewritten system.npz differs beyond limit_bits; nothing revised")
            man["profiles"][prof]["file_sha256"]["system.npz"] = xc.sha256_file(tmp)
        bdir = Path(a.backup_dir) / f"rev{prev_rev}"
        backup = ["manifest.json", "schema.json"] + sorted(tmps)
        for f in backup:
            src, dst = ds / f, bdir / f
            if not src.exists():
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            if not dst.exists():
                shutil.copy2(src, dst)
            if xc.sha256_file(dst) != xc.sha256_file(src):
                raise SystemExit(f"backup {dst} differs from the current {f} (another revision {prev_rev}?); nothing revised")
        revs = man.setdefault("revisions", [{"revision": 0, "date": man.get("created"), "what": "xval_dataset.py build",
                                              "code_sha256": (man.get("build") or {}).get("code_sha256")}])
        evidence = {}
        if a.evidence_dir:
            ev = Path(a.evidence_dir)
            for prof, m in man["profiles"].items():
                for f in [ev / "states" / m["crosscheck_file"]["name"]] + [ev / "compare" / d["file"] for d in m["crosscheck_files"].values()] \
                        + [ev / "branch" / f"branch_multi_gated_{prof}.json"]:
                    if f.exists():
                        evidence[f"{f.parent.name}/{f.name}"] = xc.sha256_file(f)
        entry = {"revision": prev_rev + 1, "date": now, "what": describe(file_changes, mchg, schema_change, a.what),
                 "changed_files": {k: {kk: vv for kk, vv in v.items() if kk != "added_bits_described"} for k, v in file_changes.items()},
                 "manifest_changes": mchg, "unchanged_files_verified": unchanged, "gates_version": gver,
                 "code_sha256": xc.loaded_code_hashes(GATES)}
        if schema_change:
            entry["schema_sha256_before"] = schema_change[0]
        if evidence:
            entry["evidence_sha256"] = evidence
            entry["evidence_meaning"] = "sha256 of the cross-check evidence files present at revision time, for provenance"
        revs.append(entry)
        man["revision"] = prev_rev + 1
        man["revised"] = now
        tmps["schema.json"] = ds / "schema.json.tmp"
        tmps["schema.json"].write_bytes(stxt.encode("utf-8"))
        tmps["manifest.json"] = ds / "manifest.json.tmp"
        tmps["manifest.json"].write_bytes(manifest_text(man).encode("utf-8"))
    except BaseException:
        drop_tmps()
        raise
    # ---- phase 3: move everything in, manifest.json last; on any failure restore the backup
    order = [k for k in tmps if k not in ("schema.json", "manifest.json")] + ["schema.json", "manifest.json"]
    done = []
    try:
        for k in order:
            os.replace(tmps[k], ds / k)
            done.append(k)
        after = verify_files(ds, man)
        if after:
            raise SystemExit("post-revision verification failed: " + "; ".join(after))
    except BaseException:
        for k in done:
            if (bdir / k).exists():
                t = Path(str(ds / k) + ".restore")
                shutil.copy2(bdir / k, t)
                os.replace(t, ds / k)
        drop_tmps()
        if verify_files(ds, old_man):
            print(f"revise failed AND the restore from {bdir} does not verify; restore by hand", file=sys.stderr)
        raise
    print(json.dumps({"revision": man["revision"], "changed": sorted(file_changes) + (["schema.json"] if schema_change else []),
                      "unchanged_verified": len(unchanged), "manifest_changes": mchg,
                      "limit_bits": {p: [(b["id"], b.get("basis"), b["n_violating"]) for b in m["limit_bits"]]
                                     for p, m in man["profiles"].items()}}))


def verify(a):
    ds = Path(a.dataset)
    man = json.loads((ds / "manifest.json").read_text(encoding="utf-8"))
    bad = verify_files(ds, man)
    out = {"files": sum(len(m["file_sha256"]) for m in man["profiles"].values()), "bad": bad,
           "manifest.json": xc.sha256_file(ds / "manifest.json"), "schema.json": xc.sha256_file(ds / "schema.json"),
           "revision": man.get("revision", 0)}
    print(json.dumps(out))
    return 1 if bad else 0


# --------------------------------------------------------------------------------------------- report
def report(a):
    """docs/dataset tables (and figures unless --tables-only; --figures picks some). Repository tables and figures carry
    no per-timestamp position of a flagged state (RQ-A holdout hygiene): extremes are located by month, and fig5 counts
    ALTERNATE_SOLUTION per month."""
    ds, docs = Path(a.dataset), Path(a.docs)
    (docs / "figures").mkdir(parents=True, exist_ok=True)
    (docs / "tables").mkdir(parents=True, exist_ok=True)
    man = json.loads((ds / "manifest.json").read_text(encoding="utf-8"))
    S = {p: dict(np.load(ds / p / "system.npz", allow_pickle=False)) for p in PROFILES}
    for p in PROFILES:
        with np.load(ds / p / "electric.npz") as E, np.load(ds / p / "gas.npz") as G, np.load(ds / p / "heat.npz") as H:
            S[p]["V_min"] = np.nanmin(E["Vm"], axis=1)
            S[p]["P_gas_min"] = np.nanmin(G["P"], axis=1)
            S[p]["P_gas_max"] = np.nanmax(G["P"], axis=1)
            S[p]["Ts_min"] = np.nanmin(H["Ts"], axis=1)
    ts = S["corrected"]["ts"]
    month = np.array([t[5:7] for t in ts])
    day = np.array([dt.date(int(t[:4]), int(t[5:7]), int(t[8:10])).timetuple().tm_yday for t in ts])
    qh = np.array([int(t[11:13]) * 4 + int(t[14:16]) // 15 for t in ts])
    # monthly table
    cols = ["DS_P", "DS_Q", "HS1_exact", "GS1", "CCHP_C", "CCHP_E", "e_loss", "h_loss", "V_min", "P_gas_min", "P_gas_max"]
    with open(docs / "tables" / "monthly_summary.csv", "w", encoding="utf-8", newline="") as fh:
        fh.write("profile,month,n,n_valid,n_dispatch_invalid,n_alternate," + ",".join(f"{c}_min,{c}_mean,{c}_max" for c in cols) + "\n")
        for p in PROFILES:
            for m in sorted(set(month)):
                k = month == m
                f = S[p]["flag"][k]
                vals = []
                for c in cols:
                    v = S[p][c][k]
                    vals += [f"{np.nanmin(v):.6g}", f"{np.nanmean(v):.6g}", f"{np.nanmax(v):.6g}"]
                fh.write(f"{p},{m},{k.sum()},{np.sum(f == 0)},{np.sum(f == 1)},{np.sum(f == 2)}," + ",".join(vals) + "\n")
    with open(docs / "tables" / "annual_summary.csv", "w", encoding="utf-8", newline="") as fh:
        fh.write("profile,quantity,unit,min,p01,median,p99,max,month_of_min,month_of_max\n")
        units = {**{k: v[3] for k, v in xc.LAYOUT.items()}, "V_min": "p.u.", "P_gas_min": "kPa", "P_gas_max": "kPa", "Ts_min": "degC"}
        for p in PROFILES:
            for c in cols + ["Ts_min", "HS1_nodal", "P2G_G", "CCHP_G", "c_exch_tot"]:
                v = S[p][c]
                fh.write(f"{p},{c},{units.get(c, '')},{np.nanmin(v):.6g},{np.nanpercentile(v, 1):.6g},{np.nanmedian(v):.6g},"
                         f"{np.nanpercentile(v, 99):.6g},{np.nanmax(v):.6g},{ts[np.nanargmin(v)][:7]},{ts[np.nanargmax(v)][:7]}\n")
    with open(docs / "tables" / "limits_summary.csv", "w", encoding="utf-8", newline="") as fh:
        fh.write("profile,bit,limit,basis,bounds_low,bounds_high,unit,n_violating,n_below,n_above,observed_min,observed_max\n")
        for p in PROFILES:
            for b in man["profiles"][p]["limit_bits"]:
                lo, hi = b["bounds"]
                fh.write(f"{p},{b['bit']},{b['id']},{b.get('basis') or ''},{'' if lo is None else lo},{'' if hi is None else hi},"
                         f"{b.get('unit') or ''},{b['n_violating']},{b.get('n_below', '')},{b.get('n_above', '')},"
                         f"{b.get('observed_min', float('nan')):.6g},{b.get('observed_max', float('nan')):.6g}\n")
    if a.tables_only:
        print("tables written to", docs / "tables")
        return
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    # figures: daily min / mean / max bands
    days = np.arange(1, day.max() + 1)

    def band(v):
        lo = np.array([np.nanmin(v[day == d]) for d in days])
        mean = np.array([np.nanmean(v[day == d]) for d in days])
        hi = np.array([np.nanmax(v[day == d]) for d in days])
        return lo, mean, hi
    col = {"corrected": "#1f5f8b", "legacy": "#c0612b"}
    plt.rcParams.update({"font.size": 8, "axes.spines.top": False, "axes.spines.right": False})

    want = set(a.figures or ["fig1", "fig2", "fig3", "fig4", "fig5"])
    if "fig1" in want:
        fig1(plt, S, days, band, col, docs)
    if "fig2" in want:
        fig2(plt, S, days, band, col, docs, man)
    if "fig3" in want:
        fig3(plt, S, days, band, col, docs)
    if "fig4" in want:
        fig4(plt, S, days, band, col, docs)
    if "fig5" in want:
        fig5(plt, S, day, qh, month, days, docs)
    print("report written to", docs, sorted(want))


def fig1(plt, S, days, band, col, docs):
    fig, axs = plt.subplots(4, 1, figsize=(7.2, 6.4), sharex=True)
    for ax, (c, u, title) in zip(axs, [("DS_P", "MW", "distribution substation P (DS)"), ("HS1_exact", "MW", "heat slack HS1 (enthalpy-exact)"),
                                       ("GS1", "m3/h", "gas slack GS1"), ("CCHP_C", "MW", "CCHP cooling (cold slack)")]):
        lo, mean, hi = band(S["corrected"][c])
        ax.fill_between(days, lo, hi, color=col["corrected"], alpha=0.25, lw=0)
        ax.plot(days, mean, color=col["corrected"], lw=0.8)
        ax.set_ylabel(u)
        ax.set_title(title, loc="left", fontsize=8)
    axs[-1].set_xlabel("day of 2019")
    fig.suptitle("Annual slack powers, corrected profile (daily min-max band and mean)", fontsize=9)
    fig.tight_layout()
    fig.savefig(docs / "figures" / "fig1_slack_powers.png", dpi=130)
    plt.close(fig)


def fig2(plt, S, days, band, col, docs, man):
    fig, ax = plt.subplots(figsize=(7.2, 2.6))
    for p in PROFILES:
        lo, _m, _h = band(S[p]["V_min"])
        ax.plot(days, lo, color=col[p], lw=0.8, label=f"{p} ({man['profiles'][p]['topology']})")
    lim = [g for g in man["profiles"]["corrected"]["limit_bits"] if g["id"] == "T3-L-V"]
    if lim:
        ax.axhline(lim[0]["bounds"][0], color="0.4", lw=0.6, ls="--", label="T3-L-V lower limit")
    ax.set_xlabel("day of 2019"); ax.set_ylabel("p.u.")
    ax.set_title("Daily minimum bus voltage", loc="left", fontsize=8)
    ax.legend(frameon=False, fontsize=7)
    fig.tight_layout(); fig.savefig(docs / "figures" / "fig2_min_voltage.png", dpi=130); plt.close(fig)


def fig3(plt, S, days, band, col, docs):
    fig, ax = plt.subplots(figsize=(7.2, 2.6))
    for p in PROFILES:
        lo, _m, _h = band(S[p]["P_gas_min"])
        _l, _m2, hi = band(S[p]["P_gas_max"])
        ax.plot(days, hi, color=col[p], lw=0.8, label=f"{p}: highest node (daily max)")
        ax.plot(days, lo, color=col[p], lw=0.8, ls="--", label=f"{p}: lowest node (daily min)")
    ax.set_xlabel("day of 2019"); ax.set_ylabel("kPa (gauge as reported)")
    ax.set_title("Gas node pressure range", loc="left", fontsize=8)
    ax.legend(frameon=False, fontsize=7, ncol=2, loc="lower center")
    fig.tight_layout(); fig.savefig(docs / "figures" / "fig3_gas_pressure_range.png", dpi=130); plt.close(fig)


def fig4(plt, S, days, band, col, docs):
    fig, (ax, ax2) = plt.subplots(2, 1, figsize=(7.2, 3.4), sharex=True, gridspec_kw={"height_ratios": [2, 1]})
    for p in PROFILES:
        _l, mean, _h = band(S[p]["h_loss"])
        ax.plot(days, mean, color=col[p], lw=0.8, label=p)
    _l, dmean, _h = band((S["corrected"]["h_loss"] - S["legacy"]["h_loss"]) * 1e3)
    ax2.plot(days, dmean, color="0.3", lw=0.8)
    ax2.axhline(0, color="0.6", lw=0.5)
    ax.set_ylabel("MW"); ax2.set_ylabel("kW"); ax2.set_xlabel("day of 2019")
    ax.set_title("Heat-network losses to ambient (daily mean, supply + return)", loc="left", fontsize=8)
    ax2.set_title("corrected minus legacy (same inputs except WT/PV version and topology; 1/3.6 vs 0.278)", loc="left", fontsize=7)
    ax.legend(frameon=False, fontsize=7)
    fig.tight_layout(); fig.savefig(docs / "figures" / "fig4_heat_losses.png", dpi=130); plt.close(fig)


def fig5(plt, S, day, qh, month, days, docs):
    """Dispatch class per quarter-hour (VALID / DISPATCH_INVALID, from the dispatch_invalid boolean, so the map does not
    mark the ALTERNATE_SOLUTION states) and ALTERNATE_SOLUTION as monthly counts: no per-timestamp position of a
    flagged state is drawn (the repository tables are month-only for the same reason)."""
    from matplotlib.colors import ListedColormap
    from matplotlib.patches import Patch
    fig = plt.figure(figsize=(7.2, 4.6))
    gs = fig.add_gridspec(2, 2, height_ratios=[1.5, 1.0])
    cmap = ListedColormap(["#d9d9d9", "#2b8a3e", "#f08c00"])
    ax0 = None
    for j, p in enumerate(PROFILES):
        ax = fig.add_subplot(gs[0, j], sharey=ax0)
        ax0 = ax0 or ax
        grid = np.full((96, days.size), -1.0)
        conv = S[p]["converged"].astype(bool)
        grid[qh, day - 1] = np.where(conv, S[p]["dispatch_invalid"].astype(float), -1.0)
        ax.imshow(grid, aspect="auto", origin="lower", cmap=cmap, vmin=-1.5, vmax=1.5, interpolation="nearest",
                  extent=[0.5, days.size + 0.5, 0, 24])
        ax.set_title(f"{p}: dispatch class", loc="left", fontsize=8)
        ax.set_xlabel("day of 2019")
    ax0.set_ylabel("hour")
    ax = fig.add_subplot(gs[1, :])
    months = sorted(set(month))
    x = np.arange(len(months))
    w = 0.38
    for j, p in enumerate(PROFILES):
        n = [int(np.sum((month == m) & (S[p]["flag"] == 2))) for m in months]
        ax.bar(x + (j - 0.5) * w, n, width=w, color=["#1f5f8b", "#c0612b"][j], label=p)
    ax.set_xticks(x)
    ax.set_xticklabels(months)
    ax.set_xlabel("month of 2019")
    ax.set_ylabel("states")
    ax.set_title("ALTERNATE_SOLUTION states per month (counts only)", loc="left", fontsize=8)
    ax.legend(frameon=False, fontsize=7)
    fig.legend(handles=[Patch(color=cmap(1), label="VALID"), Patch(color=cmap(2), label="DISPATCH_INVALID")],
               loc="upper right", ncol=2, frameon=False, fontsize=7)
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    fig.savefig(docs / "figures" / "fig5_flag_map.png", dpi=130)
    plt.close(fig)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("kind", choices=["build", "revise", "verify", "report"])
    ap.add_argument("--runs-dir")
    ap.add_argument("--npz")
    ap.add_argument("--out-dir")
    ap.add_argument("--alternate", nargs="*")
    ap.add_argument("--dataset")
    ap.add_argument("--docs")
    ap.add_argument("--tables-only", action="store_true", help="report: write the CSV tables, leave the figures")
    ap.add_argument("--figures", nargs="+", choices=["fig1", "fig2", "fig3", "fig4", "fig5"],
                    help="report: write only these figures (default all)")
    ap.add_argument("--backup-dir", help="revise: copy the replaced files (manifest, schema, system.npz) to DIR/rev<N> "
                                         "first; required whenever revise writes")
    ap.add_argument("--what", help="revise: text put before the detected changes in revisions[].what")
    ap.add_argument("--evidence-dir", help="revise: cross-validation evidence (states/, compare/, branch/) for provenance")
    a = ap.parse_args(argv)
    need = {"build": ("runs_dir", "npz", "out_dir"), "revise": ("dataset",), "verify": ("dataset",), "report": ("dataset", "docs")}
    miss = [k for k in need[a.kind] if not getattr(a, k)]
    if miss:
        ap.error(f"{a.kind} needs " + ", ".join("--" + k.replace("_", "-") for k in miss))
    return {"build": build, "revise": revise, "verify": verify, "report": report}[a.kind](a) or 0


if __name__ == "__main__":
    sys.exit(main())
