ref-v1: corrected Octave reference engine for IES-134 (derived from the legacy Demo MAIN.m)
==========================================================================================

What it is
  The legacy multi-energy-flow Demo (legacy/demo_mef, never edited) refactored into a function-callable engine
  with a configuration struct. Every change to MAIN.m is a registered patch (PATCHES.txt) in one of five classes:
  reporting, assembly, numerical, model_handling, model. Runs in GNU Octave >= 7 (tested with 10.3) with MATPOWER
  8.1 on Linux; the Python driver is written for Linux, macOS and Windows (Windows not yet run, see "Platforms").
  Octave only: the engine uses Octave functions (hash, fflush, jsondecode); MATLAB is not supported.

Data
  The engine reads the original Demo data files read-only: $IES134_DEMO_DIR if set, else <repository>/legacy/demo_mef
  (legacy material, not covered by the repository licence; see legacy/README.md and legacy/MANIFEST.yaml). There are
  no copies in this directory. Without the Demo files every entry point stops with a message naming
  IES134_DEMO_DIR; nothing is read from anywhere else.

Files
  ref_v1_engine.m        S = ref_v1_engine(cfg): cold -> heat -> CCHP -> electric -> P2G -> gas, returns the
                         workspace under the legacy variable names + ref_flags (guards, status, validity)
                         + ref_meta (configuration record, engine_sha256 of this file with LF line endings)
  ref_v1_config.m        cfg = ref_v1_config(profile, ...): profiles 'asis' | 'legacy' | 'corrected', row
                         overrides (rows.P/Q/H/G/C/WT/PV), device set points (dev.EB/GB/TS/EC), tolerances, caps,
                         per-patch switches; unknown field names are errors
  ref_v1_patches.m       patch table {ID, class, summary} (PATCHES.txt has rationale and evidence)
  ref_v1_cfg_from_spec.m profile name, JSON file, JSON text or struct -> cfg (unknown keys are errors)
  run_ref_v1.m           one run, saves the workspace (mirrors adapters/octave/run_legacy_demo.m)
  ref_v1_jobs.m          many jobs in one Octave process for the Python driver (one JSON line per job)
  ref_v1_batch.m         many dataset rows of an inputs .mat in one process (year census, one CSV line per row)
  ref_v1_summary.m       census columns of one result (shared by ref_v1_batch and ref_v1_jobs)
  ref_v1_setup.m, ref_v1_save.m, ref_v1_dehex.m, ref_v1_jsonline.m   path set-up, saving, exact float transport
  configs/*.json         configurations used by the acceptance runs and the census
  tests/                 pytest: static, driver, gate/census tests anywhere; Octave tests marked `octave`;
                         tests/fixtures/ holds six dataset rows (see its README.txt for their licence status)

Profiles
  asis       no patch: bitwise equal to the original MAIN.m (abc = 1..4), about 40x faster
  legacy     legacy model (Demo topology, 0.278, gas Re with rho, P_GS used directly) with reporting, assembly,
             numerical and model_handling fixes; same fixed point as MAIN.m where MAIN.m converges
  corrected  + model fixes (Re = v d/nu, absolute pressure in the p^2 law with 300 kPa gauge, exact 1/3.6, CFG
             topology E107 N22 / E108 N20 / E109 N21, Q = P*Qd/Pd for injected dataset rows, zero-power sources as
             junctions). This is a different case: label results "ref-v1/corrected".

Use (any platform; Python 3.9+ standard library, Octave, MATPOWER)
  python -m ies134.refv1 info                                   # Octave, MATPOWER, Demo data hashes, patches
  python -m ies134.refv1 run --profile corrected --abc 1 --out ws.mat --json result.json
  python -m ies134.refv1 run --config adapters/octave/ref_v1/configs/legacy_tight.json --rows inputs.json
  python -m ies134.refv1 batch jobs.json --out results.jsonl    # one Octave process, per-job timeout, restart
  python -m ies134.refv1 census year.mat --config legacy --out-dir DIR --n-rows 35040 --parallel 12
  python -m ies134 run-ref ...                                  # the same commands through the main CLI
  Library: ies134.refv1.run_ref(profile, rows=..., dev=..., out_mat=...), run_batch(jobs), run_census(...).
  Every result carries case_label: "ref-v1/<profile> demo abc<k>" or "DERIVED ..." with the reasons (injected
  rows, device set points, patch/tolerance overrides, Demo files that differ from legacy/MANIFEST.yaml).

Use (Octave)
  setenv('MATPOWER_ROOT', '<pip matpower>/matpower');   % python -c "import matpower;print(matpower.path_matpower)"
  addpath('adapters/octave/ref_v1');
  run_ref_v1('', '/abs/out/ref_ws.mat', 1, 'legacy');                   % Demo row abc = 1
  run_ref_v1('', '/abs/out/ref_ws.mat', 1, 'adapters/octave/ref_v1/configs/corrected.json');
  ref_v1_setup(); cfg = ref_v1_config('corrected', 'rows', struct('H', h_row, 'P', p_row), 'tight', true);
  S = ref_v1_engine(cfg);  S.ref_flags.status, S.ref_flags.validity, S.HS1_H
  Rows passed as JSON numbers go through Octave's jsondecode, which is not correctly rounded; the Python driver
  sends them as exact IEEE-754 bytes instead (bitwise equal to rows read from a .mat file).

Server tooling (Linux only: GNU bash, flock, coreutils timeout)
  scan/ref_run_one.sh, ref_launch.sh, ref_acceptance.sh, ref_batch_one.sh, ref_batch_launch.sh, ref_gate_launch.sh
  Every Octave or evaluator job holds one shared host-wide slot (scan/ref_slot.sh): directory
  ${AI4R_SLOT_DIR:-/tmp/ai4r_slots_$USER}, files slot_1..slot_N, N = ${AI4R_MAX_JOBS:-3/4 of the cores}
  (24 on gpu-host, 12 on compute-host). ies134.refv1 uses the same files, so bash and Python jobs share one limit.
  scan/ref_gate.py                 evaluator T2 gates; thresholds and conventions from cases/gates_v1.yaml
  scan/ref_classify.py             census classes and enforced T3 limits (shared by ref_summarize / ref_census)
  scan/ref_patch_index.py          regenerates the line index of PATCHES.txt

Status and flags (ref_flags)
  status = CONVERGED | FAILED (fail_reasons: COLD/HEAT/GAS_NOT_CONVERGED, NONFINITE_*, MATPOWER_FAIL,
  COLD_REVERSED_FLOW); validity = VALID | DISPATCH_INVALID | DERIVED_INPUT.
  VALID means solved and dispatch-admissible (HS1 >= 0, no net injection at a heat or cold load node). It is NOT a
  check of the operating limits: the census splits it into OK and OK_WITH_LIMIT_VIOLATIONS (enforced T3 limits of
  cases/gates_v1.yaml). DISPATCH_INVALID states (HS1 < 0: the slack absorbs the fixed CCHP 10 MW + HS2 10.001 MW
  surplus) solve the equations but are not admissible operating points under the fixed Demo dispatch; they are
  flags, not failures. DERIVED_INPUT: the legacy DI-15/16 substitution changed a given power (patch M1516 off).
  MH1 stagnant heat nodes have Ts_H/Tr_H = NaN (undefined) and m = 0 on their pipes (heat_pruned_nodes/_pipes).

Platforms
  Linux (Octave 10.3, MATPOWER 8.1): engine, driver and tests run on compute-host and gpu-host. The driver has no POSIX
  dependency (process groups via CREATE_NEW_PROCESS_GROUP + taskkill on Windows; slots via msvcrt when enabled), but
  it has not been run on Windows; a windows-latest CI job running `python -m pytest adapters/octave/ref_v1/tests`
  with the official Octave installer and `pip install matpower` is the open verification step.

Limits of what this shows
  Agreement between ref-v1 and MAIN.m, or between ref-v1 and the evaluator, is agreement of implementations of the
  same equations, not independent physical truth. The evaluator gates (cases/gates_v1.yaml) are applied in the model
  convention each state was solved with (scan/ref_gate.py lists the rows it supplies for that).
