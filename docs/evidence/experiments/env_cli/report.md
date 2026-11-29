<!-- Saved verbatim by the parent session from the subagent's structured return (subagents could not write .md files). -->

ENV_CLI REPORT (2026-10-25). The environment and the command-line entry both work. A fresh conda environment built on gpu-host through a mainland mirror runs the unmodified legacy Demo. The single entry 'python -m ies134' runs doctor, run-legacy, evaluate, report, and 'all' for the whole chain. The full chain ran end to end on compute-host. pytest passes 13/13 in all three server environments tested.

Hosts: gpu-host (i9-14900KF, 32 threads, conda 24.11.3); compute-host (i7-11700K, 16 threads, miniforge conda 26.5). Server run dir on both is ~/code/ai4r-ies134/runs/env_cli/, containing repo/ (code snapshot), envs/, runs/ and logs/.

DELIVERABLES (only files inside my assigned dirs were written):
- ROOT/ai4r-ies134/env/environment.yml
  - conda-forge: python=3.11, octave=10.3, numpy, scipy, pandas, openpyxl, matplotlib, pyyaml, pytest, pip.
  - pip: matpower==8.1.0.2.3.0, pandapower.
- ROOT/ai4r-ies134/env/setup_env.sh (bash, 312 lines). Modes:
  - create, probe, lock, bundle, offline, pack, unpack, register, check.
  - AI4R_MIRROR selects official, tuna, ustc, bfsu, nju, sjtu or aliyun; tencent is available for PyPI only. 'auto' or a comma list probes each mirror and falls back to the next.
  - The mirror URL is passed with --override-channels. ~/.condarc and pip.conf are never edited.
  - Optional switches: AI4R_USE_LOCK (exact builds), AI4R_PKGS_DIR (private cache), AI4R_ENV_PREFIX.
  - Writes a .pth so the repo, evaluator/ and postprocess/ import from any directory.
- ROOT/ai4r-ies134/env/locks/: linux-64.explicit.txt (229 conda packages with md5) and requirements-pip.lock.txt (18 packages).
- ROOT/ai4r-ies134/env/README.md: mirrors, locks, offline routes, Windows and MATLAB paths, pitfalls found.
- ROOT/ai4r-ies134/ies134/: cli, config, envinfo, legacy, keynumbers, evaluate, report, doctor (about 1,000 lines including tests).
- cases/legacy_abc1.yaml, which holds:
  - the paths, with first-existing-wins lookup for $IES134_DEMO_DIR, ../Demo/多能流计算 and ~/code/ai4r-ies134/legacy/demo_mef;
  - the sha256 of the 11 legacy files;
  - the Octave flags (--no-gui --norc, eval_flag), timeout 900 s and threads (null means inherit);
  - MATPOWER root (empty means taken from the pip package);
  - the reference and tolerance.
- cases/reference/R1_abc1_key_numbers.json: 18 scalars, 19 derived values and 10 state vectors extracted from R1 legacy_ws.mat (sha256 c6d363f4…).
- tests/ (13 tests, 7 marked 'octave') and README.md.

MIRROR PROBE from gpu-host [R, curl]:

| Mirror | conda-forge repodata | PyPI |
|---|---|---|
| official | 200, 1.84 s | 200, 1.16 s |
| TUNA | 200, 0.17 s | 200, 0.09 s |
| USTC | 200, 0.16 s | 200, 0.19 s |
| BFSU | 200, 0.26 s | 200, 0.16 s |
| NJU | 200, 0.17 s | 200, 0.22 s |
| SJTU | 200, 0.29 s | 200, 0.26 s |
| Aliyun | 404 | 200, 0.37 s |
| Tencent | n/a | 200, 5.55 s |

FRESH BUILDS (empty private cache, pip --no-cache-dir) [R, logs/gpu-host/setup_env_k4080.log, logs/compute-host/setup_env_efts.log]:

| Host / route | conda | pip | total |
|---|---|---|---|
| gpu-host, TUNA solve | 77 s | 18 s | 95 s |
| gpu-host, list 'aliyun,ustc' (Aliyun probe failed and was skipped, then USTC) | 87 s | 27 s | 130 s |
| gpu-host, BFSU + lock (no solve) | 55 s | 18 s | 73 s |
| gpu-host, official | 78 s | 29 s | 108 s |
| compute-host, TUNA + lock | 63 s | 18 s | 81 s |

- Each environment is 2.6 GB.
- All builds have the same octave 10.3.0 pl5321hd0fbda6_4, numpy 2.4.6, libopenblas 0.3.34 and scipy 1.17.1 (conda).
- pandapower 3.5.6 pins pandas<=2.3.3, so pip replaces conda's pandas 3.1.0.

OFFLINE ROUTES on gpu-host [R]:
- bundle: 606 MB. Sequential download took 531 s; 6 parallel downloads took 95 s, with identical files and md5; hard-linking from the fresh-build cache took 9 s.
- offline install (conda --offline from file:// explicit, pip --no-index): 25 s, doctor OK.
- conda-pack: 48 s, 821 MB tarball.
- unpack: the first attempt failed because conda-unpack's shebang is '/usr/bin/env python'. After fixing that, unpack takes 14 s and doctor is OK.
- The bundle and tarball are on gpu-host under ~/code/ai4r-ies134/runs/env_cli/offline/.

LEGACY DEMO abc=1 THROUGH EVERY ENVIRONMENT [R]:
- gpu-host (fresh_tuna, fresh_ustc, lock_bfsu, fresh_official, offline, unpacked, plus the 'all' command):
  - Every run is labelled LEGACY and passes the reference check.
  - All seven runs are bitwise identical to each other (47/47 quantities). They are also bitwise identical to the earlier determinism run k4080_1 made in the old shared env.
  - Against R1, 27 of 47 quantities are bitwise equal. The largest difference is 3.556e-9 m3/h in gas pipe 87, whose R1 flow is 2.4e-5 m3/h. That is 1.0e-12 normwise, far inside the legacy stopping tolerance of 1e-3 m3/h, and it is the known CPU-dependent OpenBLAS class.
  - Iteration counts 18/19/23 and runpf (3 iterations, success) are identical.
- compute-host: both the lock_tuna environment and the shared ai4r-ies environment are bitwise equal to R1 (47/47).
- Wall times (gpu-host 14–25 s, compute-host 35–39 s) are inflated by other agents' load (load average 15–28). On an idle compute-host R1 took 14.2 s.

CLI DETAILS:
- run-legacy:
  - Checks the 11 legacy hashes against the registry. On a mismatch it refuses, or runs labelled DERIVED with --allow-derived.
  - Makes a scratch copy of the legacy files and a copy of the runner, and uses a private TMPDIR.
  - Sets MATPOWER_ROOT from the pip package and OCTAVE_HOME for conda Octave.
  - Runs 'octave --no-gui --norc --eval addpath(runner); run_legacy_demo(scratch, ws, abc)'. For abc=1 the argument is [], which is the same code path as R1.
  - Kills the whole process group on timeout and exits 124. This was tested.
- run.json records: the case data with sha256; the hashes of the 11 legacy files in both the source and the scratch copy; the runner hash; every runner text change (clear all disabled, cut at '%% plot and bar', and abc=N when N≠1); host, CPU and package versions; Octave version and the OCTAVE_HOME it added; the BLAS thread variables Octave saw; the exact argv; status, exit code, process wall time and legacy_wall_s; key numbers; the reference check; and per-step status.
- Reference rule: scalars |a-b| <= 1e-9*max(1,|ref|); vectors normwise max|a-b| <= 1e-9*max(1,max|ref|); iteration counts and the runpf flag must match exactly. The bitwise-equal count is reported separately.
- evaluate calls ies134eval.run_eval.main([--ws, --labels scratch_demo, --out eval]) in-process.
- report calls postprocess/scripts/make_legacy_outputs.py. It falls back to ies134post.exports CSV only, and then to a built-in CSV exporter.
- doctor checks Python deps, MATPOWER sources, the Octave executable, Octave's m-file path, runpf(case9) inside Octave, the legacy hashes, the runner, the sibling packages, writable dirs with free space, the scipy installer and the BLAS thread variables.

PYTEST (13 tests):

| Environment | Result | Wall |
|---|---|---|
| gpu-host fresh_tuna, not activated | 13 passed | 30 s |
| compute-host shared ai4r-ies | 13 passed | 58 s |
| compute-host lock_tuna, not activated | 13 passed | 60 s |
| macOS local | 6 passed, 7 skipped (no Octave) | — |

FULL CHAIN ON EF-TS, final code (logs/compute-host/chain_efts_[1-4]*.log; run dir runs/efts_chain_abc1):

| Step | Wall | Notes |
|---|---|---|
| doctor | 2.2 s | OK; warns that scipy came from pip |
| run-legacy | 39.0 s | load 26; 47/47 bitwise equal to R1; V 0.976247–1.0 p.u.; gas 275.616–319.803 kPa; Ts 117.395 °C; Tr 69.063 °C; heat 38.58 MW; cold 7.979 MW; Pd 51.857 MW; Qd 18.140 Mvar; gas load 6093.28 m3/h |
| evaluate | 1.9 s | E1 3.46e-9 MW, G1 8.24e-4 m3/h, H1 1.65e-3 kg/s, coupling <=1.5e-5 |
| report | 9.3 s | 46 files, Table E1 38/38; English labels because compute-host has no CJK font |

- The residual table has 88 rows in common with evaluator_R1. 77 match exactly as printed. The other 11 differ only in the evaluator's own solver comparisons (E4/E5 at 1e-9 to 1e-15; H10/H11 at <=1e-10 relative), which reflects the scipy and pandapower drift.
- 5 rows need --tight-ws, which the chain does not create.
- The same chain via 'all' in the fresh gpu-host environment took 32 s.

GAPS:
- Windows and MATLAB are documented but untested. conda-forge has no win-64 Octave; Octave 10.3.0 Windows installers are on the TUNA, USTC and Aliyun GNU mirrors. The runner has 3 Octave-only constructs: the save('-v7',...) argument order, OCTAVE_VERSION, and the optional cut.
- macOS is untested.
- The locks are linux-64 only.
- ies134 is not pip-installable: there is no root pyproject, which would sit outside my assigned dirs. The .pth file or PYTHONPATH is used instead.
- report depends on another agent's postprocess code, which is hashed in code_snapshot_used.sha256.
- Bitwise equality holds only per host and per BLAS-thread setting.
- All timings were taken under load.
- Server disk used: about 24 GB on gpu-host and 2.6 GB on compute-host (envs/lock_tuna). Nothing was deleted; a cleanup command is in the risks list.
- Nothing was pushed to GitHub.

## Key findings (structured)

- **K1** ([R]) A fresh environment built from a mainland mirror works. The TUNA build on gpu-host took 95 s with an empty cache (conda 77 s, pip 18 s). The Aliyun conda-forge path returns 404, so 'aliyun,ustc' skipped Aliyun after the probe and built from USTC in 130 s. BFSU with the lock took 73 s, the official channel 108 s, and TUNA with the lock on compute-host 81 s. — evidence: gpu-host:~/code/ai4r-ies134/runs/env_cli/logs/setup_env_k4080.log, fresh_tuna.log, k4080_envtests.log; compute-host logs/setup_env_efts.log; copies in experiments/env_cli/logs/ — impact: A new machine in mainland China gets the full Octave+MATPOWER+Python stack in under about 2 minutes, with automatic fallback when a mirror fails.
- **K2** ([R]) The legacy Demo runs through every new environment and reproduces R1. The 7 gpu-host runs (TUNA, USTC, BFSU-lock, official, offline bundle, conda-pack, 'all') are bitwise identical to each other. Against R1 they match 27 of 47 quantities bitwise, with max 3.556e-9 m3/h in gas pipe 87 (R1 flow 2.4e-5 m3/h; 1e-12 normwise); iteration counts are equal. Both compute-host environments (lock_tuna and the shared one) match R1 47/47 bitwise. — evidence: experiments/env_cli/runs/gpu-host/*/reference_check.json, logs/gpu-host/xcmp_k4080.txt, runs/efts_lock_tuna_abc1, runs/efts_chain_abc1/reference_check.json; matches outputs/determinism/class_diffs_key_results.csv (gpu-host class) — impact: The environment is validated. The remaining gpu-host difference is CPU-dependent OpenBLAS rounding, so bitwise equality can be claimed only per host and BLAS-thread setting.
- **K3** ([R]/[F]) conda-forge Octave run without 'conda activate' cannot find its own m-files (exist('which')=0). MATPOWER's mpoption then fails with "'which' undefined". The fix is OCTAVE_HOME=<prefix>, which only the activate.d script sets. ies134 now sets it automatically and prefers the Octave next to the running Python. doctor checks for this. — evidence: gpu-host fresh_tuna debug run; <env>/etc/conda/activate.d/octave_activate.sh; ies134/envinfo.py:57-87; doctor check 'octave finds its m-files' — impact: Without this, any non-activated use (cron, subprocess, the env python called directly) fails silently in MATPOWER. Earlier scripts worked only because they activated the env.
- **K4** ([R] (cause [S])) The shared ai4r-ies env on compute-host has drifted. scipy is now the PyPI wheel 1.16.3 (bundled scipy-openblas) instead of conda 1.17.1, and pandapower is 3.3.3 instead of the 3.5.6 the evaluator report recorded; pandapipes 0.16 is present. With the default multi-threaded BLAS at load 20, evaluate took 82 s instead of 1.85 s. The CLI now defaults evaluate/report to 1 BLAS thread and never passes that to Octave. — evidence: logs/compute-host/attempt1_before_blas_fix/chain_efts_3_evaluate.log (83.4 s); 1-thread rerun 1.85 s; --no-pandapower 82.5 s; scipy.show_config; pip show; ies134/cli.py:15-23, legacy.py env build; gpu-host 'all' run threads_env_octave unset and bitwise equal — impact: Use the lock or the clean compute-host envs/lock_tuna env (bitwise R1) for further work. Evaluator solver-comparison rows differ from evaluator_R1 only at round-off (77/88 rows identical; residuals of the reported state identical).
- **K5** ([R]/[F]) The CLI chain works end to end on compute-host: doctor 2.2 s, run-legacy 39 s at load 26, evaluate 1.9 s, report 9.3 s (46 files, Table E1 38/38). run.json records the environment, the sha256 of the 11 legacy files (source and scratch copy), the runner hash, the runner's text changes, argv, exit status and timing. A hash mismatch is refused, or runs labelled DERIVED with --allow-derived. — evidence: experiments/env_cli/logs/compute-host/chain_efts_[1-4]*.log; runs/efts_chain_abc1/{run.json,summary.md,eval/,report/} — impact: The first implementation tasks can start from 'python -m ies134 all --abc 1 --out DIR', with provenance recorded automatically.
- **K6** ([R]) pytest smoke tests pass 13/13 on gpu-host fresh_tuna (30 s), compute-host shared env (58 s) and compute-host lock_tuna (60 s). The tests cover doctor, run-legacy abc=1 reproducing R1 key numbers to 1e-9 (normwise for vectors, exact iteration counts), evaluate, report, and the timeout kill (exit 124). — evidence: logs/gpu-host/pytest_k4080_fresh_tuna_final.log, logs/compute-host/pytest_efts_ai4r-ies_final.log, logs/compute-host/pytest_efts_lock_tuna_final.log — impact: There is a regression gate for later changes to the runner or environment.
- **K7** ([R]) Offline routes work. The bundle is 606 MB: 531 s sequential, 95 s with 6 parallel downloads, 9 s hard-linked from the cache. Offline install takes 25 s. conda-pack gives an 821 MB tarball in 48 s and unpacks in 14 s, after fixing the '/usr/bin/env python' shebang of conda-unpack. Every route gives the same package set and bitwise-identical legacy results. — evidence: logs/gpu-host/k4080_envtests.log, k4080_envtests2.log, condalist_*.txt, piplist_*.txt; artifacts at gpu-host:~/code/ai4r-ies134/runs/env_cli/offline/ — impact: Machines on the client side without internet can be provisioned from a single tarball or bundle (linux-64 only).
- **K8** ([R] (conda search, curl listings) / [S] (MATLAB review)) conda-forge has no win-64 Octave; osx-64, osx-arm64 and linux-aarch64 have 10.3.0. The Octave 10.3.0 Windows installer is on the TUNA, USTC and Aliyun GNU mirrors and on ftp.gnu.org. The Windows and MATLAB paths are documented, not tested; the runner needs 3 changes for MATLAB. — evidence: ai4r-ies134/env/README.md §4 and §6 — impact: Windows users need the Octave installer plus pip, with IES134_OCTAVE set. A MATLAB run would be a different implementation and must be labelled as such.

## Risks / open questions

- report.md could not be written to experiments/env_cli/ because the harness blocks report files from subagents. The parent may want to save the summary text there.
- Windows, MATLAB and macOS paths are untested. The Windows timeout uses taskkill /T, a code path that has never run. MATLAB needs runner changes in adapters/octave/run_legacy_demo.m, which is outside my code dirs, so I documented them but did not make them.
- Locks are linux-64 only. environment.yml is otherwise unpinned, so a future solve may pick a newer OpenBLAS and change the last bits. Use AI4R_USE_LOCK=1.
- ies134 has no pyproject.toml, because the repo root is outside my assigned dirs. Importability relies on the .pth that setup_env.sh writes, on PYTHONPATH, or on running from ai4r-ies134/.
- The shared ai4r-ies env on compute-host was mutated by other agents (pip scipy, pandapower 3.3.3, pandapipes). Decide whether to rebuild it from the lock or move work to compute-host:~/code/ai4r-ies134/runs/env_cli/envs/lock_tuna.
- Server disk used by this task: about 24 GB on gpu-host and 2.6 GB on compute-host. Nothing was deleted. Suggested cleanup on gpu-host (keeps envs/fresh_tuna, the bundle and the tarball): cd ~/code/ai4r-ies134/runs/env_cli && rm -rf pkgs_* offline/bundle_par offline/bundle_cache envs/{fresh_ustc,fresh_official,lock_bfsu,offline,unpacked}
- Transient DNS failures came through the Tailscale resolver (100.100.100.100) during conda and curl downloads; retries recovered them. Long unattended installs should keep the retry settings.
- The macOS openrsync used for syncing silently skipped files twice (once with --delete, once for two changed files). The final server repos were verified by sha256. Others copying code with openrsync should verify too.
- Stray directories ROOT/ai4r-ies134/compute-hostode and gpu-host-tsode exist and are not from this task. Left untouched.
- Timings were measured under heavy load from other agents (load average 15–28). Treat them as upper bounds; idle R1 is about 14 s on compute-host and 10.4 s on gpu-host.
