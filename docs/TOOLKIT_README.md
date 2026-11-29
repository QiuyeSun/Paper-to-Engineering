# AI4R-IES134

<!-- CI badge: renders for signed-in collaborators while the repository is private, for everyone once it is public -->
[![CI](https://github.com/QiuyeSun/Paper-to-Engineering/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/QiuyeSun/Paper-to-Engineering/actions/workflows/ci.yml)

An AI-for-Research toolkit for integrated energy systems (electricity–gas–heat–cold), built around the **IES-134** benchmark system. It turns a paper into parameters, simulations and paper-format results; reproduces published methods on their original cases; and validates them on IES134. Everything runs on open-source software (Python, and optionally GNU Octave with MATPOWER) on Linux or Windows. MATLAB is not required. The one exception is the research harness (`python -m ies134 research`), which runs on Linux and macOS hosts only (on Windows: WSL2).

面向综合能源系统（电—气—热—冷）的 AI 科研工具链，以 IES-134 标准系统为验证平台。全部依赖开源软件，Linux / Windows 均可运行，不需要 MATLAB（研究编排器 `python -m ies134 research` 仅支持 Linux / macOS 主机，Windows 上请用 WSL2）。纯 Python 引擎 `iescore` 只需 `pip`；Octave 仅在复现原 Demo（`run-legacy`）和 Octave 参考引擎（`run-ref`）时需要。

## Status (2026-10-26, final release round)

Every number below is a same-implementation or same-model-family result unless it says otherwise; agreement between such runs is regression evidence, not independent truth.

| Component | State |
|---|---|
| Legacy IES134 Demo (`legacy/demo_mef`) | Runs unmodified in Octave 10.3 + MATPOWER 8.1 and reproduces the paper's printed voltage, gas-pressure and heat ranges. The paper case itself is a derived input set (P2): 29 of 31 printed values equal, plus 1 equal after truncation. Full-year census of the legacy arithmetic (ref-v1 profile `asis`, bitwise MAIN.m, all on one host): 477 of 14,381 heating-season timestamps fail (3.32 %); the failure classes of borderline states change with the host at round-off level (479 on mixed hosts). |
| Octave reference engine ref-v1 (`adapters/octave/ref_v1/`, `python -m ies134 run-ref`) | MAIN.m as a function with 25 switchable patches in 5 classes (reporting, assembly, numerical, model handling, model). Profile `asis` is bitwise equal to MAIN.m. Profiles `legacy` and `corrected` converge on all 35,040 timestamps of 2019 without a fallback solver, and pass the evaluator gates on the sampled states. |
| Pure-Python engine iescore 0.4.0.dev0 (`iescore/`, `python -m ies134 iescore`) | numpy + scipy only. S6a adds opt-in features with unchanged defaults (bitwise identical outputs to 0.3.0): Colebrook / Swamee–Jain / fixed-K friction through a Picard loop, slack_mode pin|mix, the RQ-A solver M3 as `--thermal-solver unified`, and strict JSON cases (version 2 with profile requirements). Its legacy profile reproduces the Octave fixed point at tight tolerance (heat flow ≤ 4.8e-10 t/h, V ≤ 1.2e-14 p.u.). It converges on all 35,040 timestamps in the legacy and corrected profiles (about 40 ms per solve) and also reads a generic JSON case format. Ships its own `LICENSE`/`NOTICE` as a standalone wheel; an installed copy finds the repository only through `$AI4R_REPO`. Reads the Demo by the shared rule (`$IES134_DEMO_DIR`, else `legacy/demo_mef`; the deprecated `$AI4R_LEGACY_DIR` only with `IES134_DEMO_FALLBACKS=1`). Windows: in the CI matrix (see the CI row). |
| Independent residual evaluator (`evaluator/`) | Clean-room electric, gas, heat, cold and coupling residuals. Includes a pandapower cross-check and a decoupled Newton heat solver. |
| Case registry and gates (`cases/`, `python -m ies134 registry`) | Registry v2.1.4 with 50 case cards (the engine families ref-v1 and iescore carry their verification results), 3 JSON schemas, and 46 three-tier gates. Gates v1.1.0 are convention-aware: each state is judged in the convention it was solved with (legacy 0.278 or exact; gas law Re = v d/ν at absolute pressure for the corrected model). Low-load global balances have a 1 MW load floor. |
| Research harness (`ies134/research/`, `providers/`, `python -m ies134 research`) | 240-minute bounded research runs with a protocol zone, a candidate zone, contract hashes and a deterministic final evaluation. Clients: Codex/OpenAI, Claude, Kimi, GLM, DeepSeek, Qwen. A real Codex dry run (gpt-6.1-sol, low effort) finished COMPLETED / PASS / SUPPORTED. First study, RQ-A (`research/rqa_20261026b`, 31 min wall, 26 min agent): the agent wrote a unified Newton heat solver (M3, `methods/rqa_m3/`). On the pre-registered 1,000-state holdout, the decision rule adopted it (COMPLETED / PASS / SUPPORTED): 999 states solved, 1 on another solution branch (exactly the 0.1% allowance), 0 silent failures, and 6.2 linear solves per state against 30.7 for M2, at the same wall time. A copy of the holdout file had been pushed to this private repository before the run (commit `b02b217`). The audit (`report/operator_notes.md`) found no route from the agent to it. Split v2 is now revealed and retired, and preflight refuses any revealed or once-committed split. Hosts: Linux and macOS only. Its security model needs POSIX ctime (the leak scan keeps files changed since the secret existed; on Windows `st_ctime` is the creation time), `bash`, `ssh`, `flock` and the POSIX agent sandboxes, so on native Windows `python -m ies134 research` refuses with a one-line message (use WSL2 or a Linux/macOS host) and exit code 2, and its tests skip. The engines, the evaluator, the registry and the providers registry are not affected. |
| CLI (`python -m ies134`) | `doctor`, `run-legacy`, `evaluate`, `report`, `all`. Delegating commands: `run-ref`, `iescore`, `research`, `registry`. Missing input data give a one-line message and exit code 2, never a traceback. Text is read and written as UTF-8 in the CLI, registry, evaluator, `postprocess`, `iescore` and ref-v1 code. The outputs of the `ies134` commands, the registry and `postprocess` are byte-identical on Linux and Windows: LF line ends, and CSV rows end in CRLF on every platform (Python's `csv` default). `iescore` and `run-ref` write their JSON and text outputs with the platform's line ends (CRLF on Windows). Explicit encodings are still missing in the research harness (`ies134/research`, `providers`, `scan/rqa_final_eval.py`) and in the frozen `methods/vsi2019` scripts, which write ASCII-only JSON. |
| CI and release checks (`.github/workflows/ci.yml`) | GitHub Actions, Python 3.11: the pure-Python suite on ubuntu and windows (`-m "not slow and not server"`; macOS only on a manual dispatch and never blocking, because GitHub's hosted macOS arm64 runners did not pick up jobs on 2026-10-26), plus on ubuntu the server tests that need only Linux tools (`-m "server and not slow"`; the ones that need the servers' data or setup skip); an ubuntu job with GNU Octave 10.3 from conda-forge (micromamba, cached; the servers' version) and MATPOWER (pip) for the Octave tests; the public-release simulation. The markers follow the tests' own skip guards: a guard that names the servers gives `server`, one that names GNU Octave gives `octave` (`cases/tests/conftest.py`, checked by `cases/tests/test_ci_selection.py`). Windows status: CI-tested since 2026-10-26 (first green `windows-latest` run: 523 passed, 157 skipped; ubuntu and macOS 643 passed, 38 skipped). The research harness tests skip on Windows (the harness supports Linux and macOS hosts only; its refusal is tested there), and so do the tests that need POSIX signals, process groups, `flock` or a POSIX `bash`: `bash` there may be the WSL launcher, not Git Bash. A collection run with the POSIX-only names removed collects every test without an error. Locally the whole suite is green on macOS (Python 3.9; 638 passed, 50 skipped) and on compute-host with Octave 10.3 (Python 3.11; 665 passed, 18 skipped). |
| Licence boundary (`RELEASE_LICENSING.yaml`, `NOTICE`) | One manifest lists every item that is not this project's Apache-2.0 code, with its terms, the release decision and what changes when it is removed. Every research record directory and `docs/dataset/` must have an item; a test enforces this. All 16 items except `ref_v1_engine.m` are removable. `python cases/public_release_sim.py` deletes the removable items in a copy, marks the copy `release_tree: public` and runs the suite: 0 failures, 0 errors, skips only. In this private repository a missing item is a registry error. |
| Paper-format outputs (`postprocess/`) | Redraws Fig. E1/E2 and Table E1; exports full-precision CSVs. |
| Dataset scan (`scan/`) | Injects any timestamp of the 2019 year-long data into the legacy or ref-v1 engine. |
| 2019 static-voltage-stability method (`methods/vsi2019/`) | Unified J, J_r, J_R and SVD on IEEE 9-NGS6-DHS7 (Mendeley data, CC BY-NC); frozen in `methods/vsi2019/BENCHMARK.txt`. |
| IES134 applicability (`methods/ies134_vsi/`) | DEGENERATE under the legacy control; CPF and derived controls. |
| Unified Newton heat solver M3 (`methods/rqa_m3/`) | Written by the agent in study RQ-A and adopted by the pre-registered rule. It solves one sparse system on (m, p, Ts, Tr) with an analytic Jacobian. It needs about 5 times fewer linear solves than M2 at the same wall time. iescore keeps M2 as its default (see the README there). |

Design, review and evidence are in `docs/`: start with `docs/design/00_总览与下一步.md` and `docs/design/C_整体执行设计.md`.

## Quick start

### Python only (Linux, macOS or Windows; no Octave)

`iescore`, the registry validator and the research harness need only Python ≥ 3.9 and pip (the research harness: on Linux or macOS). Run the commands from the repository root. The IES-134 cases read the Demo data in `$IES134_DEMO_DIR`, else `legacy/demo_mef`:

```bash
python -m pip install numpy scipy pyyaml pytest
python -m ies134 iescore run --case ies134 --abc 1 --profile corrected --topology CFG --out runs/abc1_corrected
python -m ies134 iescore run --case ies134 --abc 1 --profile legacy --topology DEMO --out runs/abc1_legacy
python -m ies134 registry                              # registry + gates + run records (= registry all)
python -m pytest -q
```

With only these four packages the whole suite runs green: the tests that need an optional package or data skip with the reason (Octave; `matplotlib` for `postprocess/tests`; `openpyxl` and the Mendeley data for `methods/vsi2019/tests`; `pandapower`, `pandas`, `jsonschema` for cross-checks). Measured on macOS, Python 3.9 (2026-10-26, release round 2): 484 passed, 125 skipped. To run those tests too: `python -m pip install -r .github/ci-requirements.txt` (the CI set).

On Windows use the same commands in PowerShell or `cmd` (use `py` instead of `python` if that is how Python is installed); only `python -m ies134 research` is not available on native Windows (use WSL2). `iescore` can also be installed as a package: `pip install ./iescore` (a standalone copy uses `$AI4R_REPO` to find `cases/gates_v1.yaml` and the shared gate engine of a checkout; without it, the embedded gate mirror).

### Full stack on Linux (Octave + MATPOWER)

```bash
bash env/setup_env.sh create                 # default profile core -> conda env ai4r-ies-core; AI4R_MIRROR=tuna|ustc|bfsu|... for mirrors
conda activate ai4r-ies-core
python -m ies134 doctor
python -m ies134 all --abc 1 --out /abs/path/to/run_dir            # unmodified Demo: run, evaluate, report
python -m ies134 run-ref run --profile corrected --abc 1 --out /abs/path/ref_abc1.mat --json /abs/path/ref_abc1.json
python -m ies134 registry build-report /abs/path/to/run_dir --out /abs/path/to/run_dir/validation_report.json
python -m pytest -q
```

### Full stack on Windows

Install GNU Octave (official installer) and Python 3.11, then:

```powershell
py -m pip install matpower==8.1.0.2.3.0 pandapower numpy scipy pandas openpyxl matplotlib pyyaml pytest
$env:IES134_OCTAVE = "octave-cli.exe"          # if octave is not on PATH, give the full path
py -m ies134 doctor
py -m ies134 run-ref run --profile corrected --abc 1 --out ref_abc1.mat --json ref_abc1.json
```

The pure-Python suite runs on `windows-latest` in CI (job `python`); the Octave path on Windows (official installer, `IES134_OCTAVE`) is written to be portable (stdlib-only driver, `taskkill` process-tree kill, `msvcrt` slot locks) but is not CI-tested. See `env/README.md`.

### Commands

| Command | Runs |
|---|---|
| `python -m ies134 run-legacy --abc N --out DIR` | the unmodified Demo in Octave (label LEGACY only when all 11 files hash to the registry) |
| `python -m ies134 evaluate --run DIR` / `report --run DIR` / `all` | evaluator residuals; paper-format figures and CSVs; the whole chain |
| `python -m ies134 run-ref {info,patches,run,batch,census} ...` | Octave reference engine ref-v1 (`ies134.refv1`); profiles `asis`, `legacy`, `corrected` |
| `python -m ies134 iescore {run,compare,sweep,export-json,info} ...` | pure-Python engine (`iescore.cli`); profiles `legacy`, `corrected` |
| `python -m ies134 research {init,preflight,run,finalize,status} ...` | 240-minute research harness (`ies134.research.cli`); Linux and macOS hosts only, refuses on native Windows (use WSL2) |
| `python -m ies134 registry [registry|gates|runs|derive-provenance|build-report|all] ...` | case registry, gates, run records and validation reports (`cases/validate_cases.py`); no command (e.g. `registry --check-paths`) = `all`; JSON reports are written as UTF-8 |
| `python -m paperflow.plot {validate-spec,render,check,list-concepts} ...` | step 4: figures in a paper's STYLE from IES-Results packages only (figspec v1 without numbers, concept mapping checked against the iesresults dictionary, PDF/PNG/SVG with byte-stable output and provenance sidecars; MissingQuantity exit 3; `check` exits 0 PASS / 1 FAIL / 6 PARTIAL) |
| `python -m paperflow.plot.extract {index,run,check,render,rerender} ...` | step 4a: Codex writes figure specs (style only) from a paper's figure images and captions in a sandbox; checked against the paper and the target packages; drawn only from IES-Results packages |
| `python -m paperflow.repro {build,probe,session,approve,freeze,evaluate,select,reveal,transfer,export,report,status,clean} --run ID`; `python -m paperflow.repro compare A B` | step 2 (S9): Codex reimplements only a paper's own method component against a frozen method card and input ledger; candidate code runs confined (bwrap on Linux, sandbox-exec on macOS) and is judged by a frozen two-phase evaluator (iteration replay, Jacobian, metamorphic, ledger and claim checks) before the paper's printed values are revealed; runs under `$AI4R_REPRO_ROOT` (default `~/.cache/ai4r/paperflow/repro`); exit codes 0/2/3/4/5; candidate children use `$AI4R_REPRO_PYTHON` (default this interpreter); `clean` removes a run dir under the root (never outside it or inside the repository); `compare` checks two verdicts of one frozen candidate for cross-host consistency (statuses and digests identical, states and residual rows within 1e-9 relative, diagnostic ratios only warned; exit 0 consistent, 1 not, 2 usage); `python -m paperflow.repro.runner.qualify_linux --host H` checks a Linux host for Codex sessions |
| `python -m ies134 results {export,validate,info,to-xlsx,from-sweep,from-legacy,from-ramp-table,vsi} ...` | IES-Results v1.1 result packages (`iesresults.cli`): one package per run, topology / inputs / results in separate CSV tables (UTF-8 with BOM) plus optional results.xlsx; opt-in `--history` (per-iteration residuals), `--ramp` (parameter axis), `--vsi`, `--branch-ratings`; `iescore run/sweep --results-package` writes one too |

Each delegating command passes its arguments to the named entry point (`python -m ies134 <command> --help`). If a delegate is not installed, the command prints a one-line message and exits with code 2.

### Data locations

- Legacy Demo: `$IES134_DEMO_DIR` (when set, the only candidate), else `legacy/demo_mef` (read-only; nothing copies it elsewhere). The server scripts follow the same rule (`scan/run_one.sh`, `scan/hf_run_variant.sh`, `scan/eval_sample.sh`, `scan/ref_*.sh`, `scan/summarize_one.py`, `methods/ies134_vsi/run_jobs.sh`); they find the repository from their own location, not from `~/code`. Other copies listed in a case file (`legacy.demo_dir_fallbacks`, e.g. `../Demo/多能流计算`) are tried only with `IES134_DEMO_FALLBACKS=1` or `--demo-fallbacks`; every copy is hash-checked (LEGACY only when all 11 files match).
- Mendeley 9-6-7 / 24-20-14 data (CC BY-NC 3.0, doi:10.17632/rs6gw95g9y.1): `$AI4R_MENDELEY_DIR`, else `data/external/mendeley_rs6gw95g9y_v1`. If neither exists, the code skips or gives a clear error.
- Gates file: `cases/gates_v1.yaml`; the engine adapters accept another file through `$AI4R_GATES_FILE`.
- Design evidence tree (registry paths without `repo:`): `$AI4R_ROOT`, else the directory above the repository; when it is absent, `--check-paths` reports those paths as not checked.
- IES-134 workbooks and large run outputs: outside git, on the compute servers under `AI4R_DATA` and `runs/`.
- Server jobs share host-wide slots: `${AI4R_SLOT_DIR:-/tmp/ai4r_slots_$USER}/slot_1..N` (flock). N follows one `AI4R_MAX_JOBS` rule: unset or empty gives the `jobrun.sh` default on the online CPUs (`getconf _NPROCESSORS_ONLN`: 24 on gpu-host, 12 on compute-host, else 3/4); a positive decimal integer gives that number; anything else gives 12. `scan/ref_slot.sh` and `ies134.refv1` implement it identically; `iescore.slots` and `jobrun.sh` still differ for `0` (and `iescore.slots` for blanks), see the release report. A process is inside a slot when it has the token `AI4R_SLOT_HELD=<n>`/`AI4R_SLOT_LEVEL=<k>` (exported by `scan/ref_slot.sh` and `ies134.refv1`) or an inherited lock descriptor on `slot_<n>` (`jobrun.sh` keeps its slot's flock on fd 9 and exports no token; the descriptor counts as level 1 and wins over a token naming another slot). One child per level may reuse the slot: it claims `slot_<n>.nested`, or `slot_<n>.nested<k>` for k > 1, and passes level k+1 on. Further parallel launches under the same slot take slots of their own, and a stale token outside 1..N is dropped, so nested jobs neither double-book nor bypass the limit (`cases/tests/test_slot_convention.py`).

## Layout

```
adapters/octave/   legacy runner (unmodified MAIN.m) and the ref-v1 reference engine (ref_v1/)
ies134/            CLI and orchestration; ies134/research: research harness; ies134/refv1: ref-v1 driver
iescore/           pure-Python multi-energy-flow engine (pip only)
evaluator/         independent residual evaluator (ies134eval)
postprocess/       paper-format figures/tables and exports (ies134post)
cases/             case registry, schemas, gates, validator, reference snapshots, public_release_sim.py
providers/         model-provider registry and agent backends (Codex, Claude Code, opencode, HTTP)
iesresults/        IES-Results v1.1 result packages: writer, reader, validator, stdlib xlsx, adapters, per-iteration history, example figures
paperflow/         paper pipeline: read/ (step 1: MinerU text -> parameter table with provenance), repro/ (step 2: method cards, input ledger, confined candidate runs, frozen evaluator, Liu 2016 pack and golden candidates, attack suite, export to IES-Results), plot/ (step 4: figure-spec schema and validator, concept mapping, templates, render / check, agent-written specs, Liu 2016 and Zhu 2021 examples), literature/ (public manifest of the private literature pack)
research/          research-run templates and run directories
scan/              dataset injection and batch runs
methods/           paper methods (vsi2019, ies134_vsi)
env/               environment files, locks, mainland-mirror setup (default profile core); env/mineru: MinerU 4.1.1 on a GPU server, one PDF or a whole directory in one process (batch mode; env/mineru/README.md)
legacy/            byte-identical original sources (not covered by the licence; removable)
data/external/     small third-party datasets with their licences (removable)
docs/              design (A–E), evidence reports (docs/evidence/experiments mirrors the design tree's reports)
.github/           CI workflow (ci.yml) and its package list (ci-requirements.txt)
RELEASE_LICENSING.yaml  the licence boundary: non-Apache items, release decision, effect of removal
```

## Licence

The project's own code is licensed under Apache-2.0 (`LICENSE`; `iescore/` ships its own copy for standalone wheels). Third-party and legacy material keeps its own terms. The single list is `RELEASE_LICENSING.yaml`: every item that is not plainly this project's code, with its terms, the decision for the public release (`remove`, `undecided`, `keep_notice`), `removable_for_public_release` and what changes when it is removed. `NOTICE` names the same items.

- Removed from a public release: `legacy/` (Demo and Honglin sources, no licence granted) and `data/external/mendeley_rs6gw95g9y_v1/` (CC BY-NC 3.0).
- Licence undecided (user decision before the public release, registry `user_questions.E-Q5`): the IES-134 dataset rows in `adapters/octave/ref_v1/tests/fixtures/`, the legacy-output snapshots `cases/reference/iescore_legacy_abc1-4.json` and `R1_abc1_key_numbers.json`, the Table B1 transcriptions (`scan/table_b1_ratings.csv`, `methods/ies134_vsi/ies134_branch_ratings_tableB1.csv`), the dry-run records `research/dryrun_*`, the RQ-A study records `research/rqa_20261026/` and `research/rqa_20261026b/`, the M3 DEV input networks `methods/rqa_m3/tests/dev_networks.json`, the dataset card `docs/dataset/` (results derived from the IES-134 2019 data, marked internal), and `adapters/octave/ref_v1/ref_v1_engine.m` (derived from the legacy `MAIN.m`; the only item that is not removable without removing the ref-v1 engine).
- Shipped under its own terms: `iescore/iescore/examples/case9_electric.json` (MATPOWER case data, `NOTICE-case9.txt`).

Every removable item can be deleted without breaking the code: the tests that need it skip and the commands that need it stop with a clear message. `python cases/public_release_sim.py` checks this on a copy of the git tree (also a CI job; opt-in test: `AI4R_LAYOUT_TEST=1`). Measured on 2026-10-26 (final release round): 476 passed, 212 skipped, 0 failed, 0 errors on macOS, and 480 passed, 203 skipped on compute-host. `cases/tests/test_repo_layout.py` checks the manifest, `NOTICE`, the coverage rule and the skip guards on every run. The copy carries `release_tree: public`. Only there, or with `AI4R_PUBLIC_RELEASE=1` or `registry --public-release`, is a removed item a warning. In this private repository a missing item, or a missing `repo:` path inside one, is an error, so an accidental deletion fails `registry`. `python cases/public_release_sim.py --tree-only --workdir DIR` builds the public tree without running the tests. The simulation never deletes data it did not create: each run works in a new directory `ai4r_public_release_<random>` (in the system temp directory or inside `--workdir DIR`) that carries a marker file, and only such a marked directory is removed. `--workdir` must be new, empty, or used by the tool before; a non-empty foreign directory or one inside the repository is refused (exit code 2).
