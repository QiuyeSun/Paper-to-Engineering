scan/xval_2019: full-year cross-validation of ref-v1 (Octave) and iescore (Python), and dataset ies134_2019_steady_v1
=====================================================================================================================
Server tools (Linux; Python 3.9+, numpy, scipy, PyYAML; Octave + MATPOWER for ref-v1; env ai4r-ies-pp for xval_pp.py).
Every job holds host-wide job slots (${AI4R_SLOT_DIR:-/tmp/ai4r_slots_$USER}, the shared convention), runs one BLAS
thread per process and its own TMPDIR. Run them with python -I from any directory; they locate the repository
themselves. The engines read the Demo files from $IES134_DEMO_DIR, else <repository>/legacy/demo_mef.
Data card, results and the exact reproduction commands: docs/dataset/README.md (section 9).

xval_common.py     the state layout shared by both drivers (31 fields: electric, gas, heat, cold, slacks, losses),
                   conventions, provenance helpers (code_hashes of a run, loaded_code_hashes of the code actually
                   executing, Demo / input sha256), npz I/O
xval_ref_dump.m    Octave: run ref_v1_engine on rows of a year inputs .mat and keep the full state of every row
xval_ref_run.py    driver of xval_ref_dump.m: chunks, one Octave process per chunk and slot, external timeout, merge
                   into one npz (spec = ref-v1 profile name or JSON, e.g. tight + pf_tol 1e-12; the meta records
                   it as content). Resume keeps a finished chunk only if its key (inputs sha256, validated spec,
                   engine file sha256, Demo sha256, Octave/MATPOWER location and running versions, rows, workspace
                   options) matches the current run and the chunk file still has the sha256 stored with the key; it
                   refuses chunk files with another engine sha256, other rows, a cfg_json mixture or Octave /
                   MATPOWER versions other than the running ones.
                   `merge` replaces rows of one state file by those of a rerun (e.g. a raised iteration cap); the
                   patch spec must equal the base spec apart from 'cap' (else --spec-override, recorded).
xval_ies_run.py    iescore on rows of inputs_year.npz (exactly the rows of `iescore sweep`), --tight
xval_compare.py    field-by-field comparison of two state collections: max / percentiles of |A-B| and normwise
                   relative differences per field and class (heating / MH1 / surplus), structural agreement
                   (validity, MH1 pruning, heat-flow direction; listed in full, with rows), outliers; --per-row npz
xval_summarize.py  text / CSV tables of a comparison (rows on another solution branch can be excluded); the CSV for
                   docs/dataset names the month of each maximum, never a timestamp
xval_sample.py     stratified samples: 600 timestamps for the tight check (all hard cases first), 453 for the gates
xval_gates.py      evaluator T2 gates (cases/gates_v1.yaml) on ref-v1 workspaces and on iescore states
xval_branch.py     multiple-solution search: iescore from its cold start, warm-started from the ref-v1 state and from
                   the ref-v1 states of donor timestamps; distinct residual-checked solutions, optional T2 gates.
                   `select` writes the probe list, the donors and (from a screen) the multiple-solution timestamps.
xval_pp.py         third-party checks: pandapower electric (every timestamp, template net updated per timestamp) and
                   pandapipes demo-law gas + heat hydraulics (sampled timestamps)
xval_dataset.py    build the dataset (per profile electric/gas/heat/cold/system npz, manifest.json, schema.json),
                   revise an existing build (derived limit bits, manifest and schema.json only; values untouched;
                   all checks before any write, --backup-dir required when it writes, restore on failure; the
                   revisions[] entry describes the detected changes), verify the sha256 of every file, and write the
                   docs/dataset tables and figures (month-only; fig5 counts ALTERNATE_SOLUTION per month)
xval_selfcheck.py  synthetic checks of the bookkeeping above (no Octave, no solve; a few seconds), 8 checks: compare
                   (full structural lists), csv (months only), limits (both T3-L-GASP bases), resume (keys, chunk
                   sha256, versions), merge (spec check), select, revise (transactional, full schema validation),
                   build (provenance, spec content, full schema validation)

Order of a full run (about 45 minutes on gpu-host with 20-24 slots): scan/ref_year_inputs.py (Y25, Y26) ->
xval_ref_run.py and xval_ies_run.py (default and tight, both profiles; ref-v1 legacy tight: rerun the rows that hit
the heat cap with a larger cap.H and `xval_ref_run.py merge`) -> xval_compare.py (default and tight_year, --per-row)
-> xval_sample.py -> xval_gates.py -> xval_pp.py -> xval_branch.py select, screen, select --screen, --gate on the
multiple-solution timestamps -> xval_dataset.py build (--alternate branch_multi_gated_*.json) / verify / report.
No test files live here (the root pytest configuration lists the test directories; cases/tests/test_repo_layout.py
rejects test directories outside them). xval_selfcheck.py covers the logic that needs no engine; the engine paths
were exercised by the runs recorded in design_claude_2026-10-25/experiments/xval_dataset/ and final_xval/.
