# ies134 — command-line entry

One entry, `python -m ies134`, ties the existing pieces together. It does not change any of them:

| command | what it runs | writes into the run directory |
|---|---|---|
| `doctor` | checks Python deps, Octave (+ m-file path), MATPOWER `runpf(case9)` in Octave, legacy file hashes, runner, sibling packages, writable dirs, scipy build, BLAS thread env | `--json` file (optional) |
| `run-legacy --abc N --out DIR` | `adapters/octave/run_legacy_demo.m` on a scratch copy of the 11 legacy files, own `TMPDIR`, hard timeout (process group killed) | `run.json`, `legacy_ws.mat`, `octave.log`, `octave.err.log`, `key_numbers.json`, `reference_check.json`, `scratch_demo/`, `runner/` |
| `evaluate --run DIR` | `ies134eval.run_eval.main([...])` (evaluator/), in-process | `eval/` (residual CSVs, `summary.json`), `run.json` step |
| `report --run DIR` | `postprocess/scripts/make_legacy_outputs.py` (ies134post); falls back to CSV only | `report/` (figures, Table E1, CSVs, manifest), `summary.md` |
| `all --out DIR` | doctor → run-legacy → evaluate → report, stops at the first failure | all of the above |

Delegating commands pass every argument after the command name to another entry point and return its exit code
(`python -m ies134 <command> --help` shows the delegate's own help). A delegate that is not installed prints one line
and exits with code 2; the case file is not loaded for these commands.

| command | delegates to | needs |
|---|---|---|
| `run-ref ...` | `ies134.refv1.main(argv)`: Octave reference engine ref-v1 (`info`, `patches`, `run`, `batch`, `census`) | GNU Octave + MATPOWER |
| `iescore ...` | `iescore.cli.main(argv)`: pure-Python engine (`run`, `compare`, `sweep`, `export-json`, `info`); uses the installed package, else `iescore/` in the repository | numpy, scipy |
| `research ...` | `ies134.research.cli.main(argv)`: 240-minute research harness (`init`, `preflight`, `run`, `finalize`, `status`); Linux and macOS hosts only (native Windows: one-line refusal, exit code 2; use WSL2) | the agent backend (Codex, Claude Code, ...) |
| `registry [...]` | `cases/validate_cases.py` `main(argv)`: registry, gates, run records, validation reports; the first positional token is the command wherever it stands (`--check-paths validate` works), `validate` = `all`, no command (no argument or options only) = `all`; `--out` JSON is UTF-8; a missing item of `RELEASE_LICENSING.yaml` is an error except in a public tree (`release_tree: public`, `AI4R_PUBLIC_RELEASE=1` or `--public-release`) | pyyaml |

```bash
cd ai4r-ies134                      # or any dir, once env/setup_env.sh has registered the repo (.pth)
python -m ies134 doctor
python -m ies134 run-legacy --abc 1 --out runs/abc1
python -m ies134 evaluate --run runs/abc1
python -m ies134 report --run runs/abc1
python -m ies134 registry build-report runs/abc1 --out runs/abc1/validation_report.json
python -m pytest ies134/tests cases/tests -q    # Octave tests skip when Octave/MATPOWER are absent
```

## Case file

`cases/legacy_abc1.yaml` (moved from `ies134/cases/`, which now holds only a pointer; an explicit old path is
redirected) holds the case id, `abc`, where to find the legacy Demo (`$IES134_DEMO_DIR` when set, as the only
candidate; else the repository's `legacy/demo_mef`; the copies under `legacy.demo_dir_fallbacks`, `../Demo/多能流计算`
and `~/code/ai4r-ies134/legacy/demo_mef`, only with `IES134_DEMO_FALLBACKS=1` or `--demo-fallbacks`), the sha256 of
the 11 legacy files, the runner path, the Octave executable/flags/timeout/threads, the MATPOWER root
(empty → `python -c "import matpower"`), and the reference key numbers (R1) with the tolerance.
Use `--case other.yaml` for another case.

## Labels and evidence

- `run.json → case.label` is `LEGACY` only if all 11 legacy files hash to the registry. Otherwise
  `run-legacy` refuses unless `--allow-derived` is given, and then labels the run `DERIVED`.
- `--abc N` with N ≠ 1 makes the runner replace MAIN.m line 5 `abc=1;` (the legacy dataset row
  selector); `run.json → legacy_files.main_text_changes_by_runner` lists every textual change
  (always: `clear all` disabled, cut at `%% plot and bar`).
- Every number in `run.json`/`summary.md` is a same-implementation run [R], not independent truth.
  `evaluate` gives clean-room residuals of that state; see `evaluator_report.md` for its limits.

## Reference check

`reference_check.json` compares `key_numbers.json` (18 scalars, 19 derived ranges/totals, 10 state
vectors: V, θ, gas P and f, heat m/Ts/Tr, cold m/Ts/Tr) with `cases/reference/R1_abc1_key_numbers.json`
(the three-tier report of `registry build-report` applies the same rule as gate T1-NUM):
scalars `|a−b| ≤ 1e-9·max(1,|ref|)`, vectors normwise `max|a−b| ≤ 1e-9·max(1,max|ref|)`, iteration
counts and the runpf flag exactly. It also reports how many quantities are bitwise equal. On compute-host
(the R1 host) all 47 are bitwise equal. On gpu-host, 27/47 are, and the largest difference is 3.6e-9 m3/h
in gas pipe 87 (flow 2.4e-5 m3/h; normwise 1e-12), which is CPU-dependent OpenBLAS rounding.

## Threads

`run-legacy` passes the inherited BLAS threading to Octave (R1 used the library default; `--threads
N` sets OMP/OPENBLAS/MKL_NUM_THREADS and changes the last bits). `evaluate`, `report` and `all` set
these variables to 1 for the Python side unless they are already set, and never pass that default to
Octave.

## Portability

Linux is tested (compute-host, gpu-host). macOS should work (conda-forge has Octave for osx-64/arm64) but is
untested. On Windows the timeout uses `taskkill /T` (untested); set `IES134_OCTAVE` to `octave-cli.exe`.
For MATLAB set `octave.executable: matlab`, `args: []`, `eval_flag: -batch`, and see `env/README.md`
§6 for the three runner changes MATLAB needs (untested).
