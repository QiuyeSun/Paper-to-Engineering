<!-- Saved verbatim by the parent session from the subagent's structured return. -->

# ENV_SPLIT report (critic FC-05 + C-08), 2026-10-25

## 0. Verdict

- **Core env.** Both servers now have a canonical core env, `ai4r-ies-core`, built from the core lock.
  - Its env_hash is fbe7a584ad15… on both, equal to the lock hash [R].
  - The 07:44 EDT drift of the shared `ai4r-ies` env is confirmed on both servers. `ai4r-ies` was not modified.
- **pp env.** A separate `ai4r-ies-pp` env holds pandapipes 0.16.0 + pandapower 3.3.3, with scipy 1.16.3 from conda, not the pip wheel.
  - It is built from a new pp lock on both servers. Its env_hash is 53d2fd947a0f… on both, equal to the lock hash [R].
- **Reproduction in core.**
  - evaluator, compute-host, default threads: all 13 CSV tables are byte-identical to the evaluator report's tables.
  - legacy run on compute-host: bitwise equal to R1 (47/47 key numbers, 235/235 workspace leaves).
  - legacy run on gpu-host: PASS, 27/47 bitwise. This is the known CPU class; its leaves are identical to env_cli's gpu-host runs [R].
- **Earlier reports.** No conclusion of an earlier report changes.
  - All reruns most exposed to the env are identical in the clean envs: evaluator, paper2019_case1 and oss_ies with pandapipes [R].
  - Legacy Octave results cannot be affected: the drift did not touch Octave, libopenblas or numpy [R/F].

Evidence classes: [F] file:line, [R] our run (dir), [S] inference, [U] user, [P] paper, [W] web.
Server run dirs: `compute-host:~/code/ai4r-ies134/runs/env_split/` (37 MB) and `gpu-host:~/code/ai4r-ies134/runs/env_split/` (3.8 MB).
- Both contain repo/ (code snapshot; the .pth of both new envs points here), logs/, freeze/, runs/, tools/, scripts.
- Local copy: `design_claude_2026-10-25/experiments/env_split/` (4.2 MB): logs/, freeze/, runs/, scripts/.

## 1. Drift: confirmed and quantified [R]

**When.** dist-info mtimes of scipy-1.16.3, pandapower-3.3.3 and pandapipes-0.16.0 in `<conda>/envs/ai4r-ies`:
- compute-host: 07:44:24–27 EDT;
- gpu-host: 19:44:10–13 CST.

That is the same instant, 11:44:10–27Z. **Both** servers drifted, not only compute-host as env_cli K4 and critic C-08 say.

**What changed.** `setup_env.sh verify core` against the shared env, logs at `runs/<host>/ai4r-ies/verify_vs_core.log`:
- conda: −scipy-1.17.1 and −packaging-26.3 (replaced by pip);
- pypi: pandapower 3.5.6→3.3.3, deepdiff 9.1.0→8.6.2, pandera 0.35.0→0.26.1; +scipy 1.16.3 (wheel), +packaging 25.0, +pandapipes 0.16.0, +shapely 2.2.0;
- gpu-host only: −cachebox 5.2.3.

**Not drift.** These differ from the lock but predate the drift:
- networkx comes from conda instead of pip on both hosts;
- the compute-host shared env has `_x86_64-microarch-level-4` (from a solve on compute-host) where the lock has level-3.

octave 10.3.0, libopenblas 0.3.34, numpy 2.4.6 and python 3.11.17 are unchanged (freeze/*__ai4r-ies.explicit-md5.txt).

**Root cause.** pandapipes 0.16.0 pins pandapower==3.3.3. pandapower 3.3.3 requires scipy<1.17, pandas~=2.3 and packaging~=25.0 [R, METADATA Requires-Dist in the compute-host env].

## 2. Envs built (TUNA mirror, setup_env.sh with the new profile switch) [R logs/<host>/setup_env_*.log]

| host | env | method | time | env_hash | matches lock | verify vs own lock |
|---|---|---|---|---|---|---|
| compute-host | ai4r-ies-core | lock | 86 s (conda 72 + pip 14) | fbe7a584ad15 | core | identical (229 conda / 18 pypi) |
| gpu-host | ai4r-ies-core | lock | attempt 1 failed (ChecksumMismatch, see §7); retry 25 s | fbe7a584ad15 | core | identical |
| gpu-host | ai4r-ies-pp | solve of environment-pp.yml, then `lock pp` | 82 s | 53d2fd947a0f | pp (this env is the source of the lock) | identical (233 / 16) |
| compute-host | ai4r-ies-pp | solve 396 s, then removed; rebuilt from the pp lock | 18 s | 53d2fd947a0f | pp | identical |

**Solves are host-dependent [R].** The first compute-host pp solve picked `_x86_64-microarch-level-4-3_x86_64_v4` (i7-11700K) where gpu-host picked level-3.
- That marker package was the only difference, so the two hashes differed (e4ed50eb05a3 vs 53d2fd947a0f).
- The solved env's lists are kept in freeze/compute-host__ai4r-ies-pp.SOLVED-removed.*.
- Lock installs give the same env on both hosts (the level-3 marker installs on both). Use locks, not solves, for canonical envs.

**pp lock vs core lock.**
- conda: scipy 1.16.3 (core 1.17.1), packaging 25.0 (26.3), and added pandas 2.3.3, pytz, shapely 2.2.0, geos.
- pip: pandapower 3.3.3, deepdiff 8.6.2, pandera 0.26.1 and pandapipes 0.16.0 differ or are added; cachebox and the pip pandas/pytz are dropped.
- doctor says "scipy build: installed by conda" in pp: pip replaced no conda package.

**Freeze files.** `freeze/<host>__<env>.{explicit-md5.txt, pip-freeze.txt, conda-list.txt, env_hash.json}` cover every env used: core, pp and the shared ai4r-ies on both hosts.

## 3. Validation in ai4r-ies-core [R runs/<host>/ai4r-ies-core/]

| check | compute-host | gpu-host |
|---|---|---|
| evaluator pytest | 19 passed | 19 passed |
| run_eval on R1 ws, default threads, vs evaluator/tables | **13/13 CSV byte-identical**; summary.json differs only in wall_s | 52/93 summary rows identical, 41 within 1e-9·max(1,\|ref\|), max \|Δ\| 7.3e-12 (H2 loop) |
| run_eval, OPENBLAS=1 | 78/93 identical, 15 within rule, max 2.1e-12 | same class as default |
| `python -m ies134 doctor` | OK, incl. "env matches a lock: core" | OK |
| `run-legacy --abc 1`, default threads | PASS, **47/47 bitwise**, 14.4 s | PASS, 27/47 bitwise, max 3.56e-9 (gas pipe 87), 14.6 s |
| all workspace leaves (scan/verify_r1.py) | **235/235 bitwise = R1**; only the runner's ctx_file string is new | vs R1: 156/235; vs env_cli gpu-host fresh_tuna and lock_bfsu runs: 235/235 numeric leaves identical |
| run.json `environment.env_hash` | sha256 fbe7a584…, matches_lock "core" | same |
| ies134 pytest | 18 passed | 18 passed |
| postprocess pytest | 18 passed, 6 skipped | 18 passed, 6 skipped |

Notes on these results:
- **[S] Threads of the original evaluator run.** The original ran with default threads: only the default-thread rerun is byte-identical.
- **Cause of the gpu-host differences.** They are a host (CPU kernel) effect, not an env effect: on gpu-host, core, pp and drifted ai4r-ies give numerically identical summaries (93/93, §4).
- **Inputs.** The inputs on gpu-host are copies with the same sha256 (R1 c6d363f4…, tight 3384fbc2…).
- **Final snapshot.** It also contains a new ies134/papertarget.py from another agent. On it: core pytest (`IES134_EXPECT_LOCK=core`) 34 passed, 2 skipped on both hosts; pp (ies134 + evaluator tests, `IES134_EXPECT_LOCK=pp`) 53 passed, 2 skipped on both.

## 4. Same evaluator in the pp env and the drifted shared env [R]

| host / env | default threads vs reference | OPENBLAS=1 |
|---|---|---|
| compute-host ai4r-ies-pp | 93/93 numerically identical (only the "pandapower 3.3.3" note text differs) | 78/93 identical, rest ≤2.1e-12 (same as core) |
| compute-host ai4r-ies (drifted) | 89/93; 4 E5 pandapower rows differ by ≤9.8e-13 | 74/93, rest ≤2.1e-12 |
| gpu-host pp and drifted, each vs gpu-host core | 93/93 numerically identical | 93/93 |

- [S] pandapower 3.3.3 and 3.5.6 give the same E5 numbers here. The small compute-host differences in the drifted env come from the pip scipy wheel (scipy-openblas/SuperLU), consistent with env_cli K4.
- Wall time of run_eval with default threads on gpu-host was 39–41 s in pp and drifted (load average 25–30 from other agents), against 0.9–1.2 s with 1 thread. evaluate/report already default to 1 thread.

## 5. Code changes (ROOT/ai4r-ies134)

**`ies134/envinfo.py`** (sha256 07e43868…):
- new functions at :29–131: `env_lines`, `env_hash`, `lock_hash`, `lock_hashes`, `conda_platform`, `env_fingerprint`;
- the hash covers sorted lines `conda <fn>#<md5>` from conda-meta and `pypi name==version` for Python dists not owned by a conda record. It does not depend on the mirror, needs no conda call, and equals lock_hash() of matching locks;
- `capture()` adds `env_hash` (sha256, counts, prefix, matches_lock, lock_sha256, basis), so every run.json and doctor --json records it;
- pandapipes added to PY_PACKAGES.

**`ies134/doctor.py`** (693f7715…):
- new non-required check "env matches a lock (env/locks)" at :131–136;
- the BLAS-thread row reads os.environ directly, so capture() is not computed twice.

**`ies134/tests/test_envinfo.py`** (new, 5 tests):
- synthetic prefix: env hash equals lock hash, and drift is detected on the pip side and the conda side;
- fingerprint of the running env (`IES134_EXPECT_LOCK` asserts the profile);
- repo locks parse.
- Local run: 6 passed, 2 skipped; servers: see §3.

**`env/setup_env.sh`** (a9ddb8ac…):
- profile is the second argument or `AI4R_PROFILE` (:48–67): none = old behaviour (core files, env "ai4r-ies"); `core` = ai4r-ies-core; `pp` = environment-pp.yml, locks/<plat>-pp.explicit.txt, locks/requirements-pp.lock.txt, env ai4r-ies-pp, `-pp` bundle and tarball names;
- `AI4R_WITH_PANDAPIPES=1` now selects pp and is refused together with an explicit core (:56–59). The pip-pandapipes-into-core path was removed;
- new mode `verify` (:326–) diffs conda file#md5 and pypi name==version against the profile's locks (exit 1 on drift) and prints env_fingerprint;
- `lock`, `bundle`, `offline`, `pack`, `unpack`, `check` and `register` work per profile;
- help prints the whole header;
- profile resolution and refusals tested locally [R]; `create`, `lock`, `verify` and `check` used on both servers [R].

**`env/environment-pp.yml`** (new, 2c39cf3a…): conda scipy=1.16, pandas=2.3, packaging=25, shapely; pip matpower, pandapower==3.3.3, pandapipes==0.16.0.

**`env/locks/linux-64-pp.explicit.txt`** (5864554a…, 233 packages) and **`env/locks/requirements-pp.lock.txt`** (6210fb1f…, 16): new.

**`env/README.md`** (e0de612d…): profile table, lock hashes, pp-vs-core lock diff, commands, transient checksum note, §5 drift rewritten as resolved.

## 6. Which earlier reports ran on which env state

Drift instant: 11:44:10–27Z. Run windows come from server file mtimes (first–last, UTC) [R]. "pre" = old shared state (pandapower 3.5.6, conda scipy 1.17.1); "post" = drifted.

| report | host / env | window (Z) | state | Python dependence on the drifted packages | conclusion changes? |
|---|---|---|---|---|---|
| R1 RUN_NOTE | compute-host ai4r-ies | 10:47 | pre | Octave only | no; core rerun 235/235 bitwise [R] |
| case_identity | compute-host ai4r-ies | 10:53–11:06 | pre | Octave; pandas/openpyxl parse (pandas 2.3.3 unchanged) | no [S] |
| honglin_audit | compute-host ai4r-ies | 10:57–11:10 | pre (records scipy 1.17.1, pandapower 3.5.6 [F honglin_audit.md:7]) | pandapower E2 check | no; pandapower–MATPOWER agreement unchanged in 3.3.3 (§4) [R] |
| pro_audit | compute-host ai4r-ies | 10:58–11:00 | pre | Octave diag variants | no [S] |
| demo_static_audit / demo_audit runs | compute-host ai4r-ies | 11:02–11:15 | pre | Octave | no [S] |
| demo_audit_verification | Mac, workspaces read with scipy.io | – | n/a | reads .mat only | no [S] |
| paper2019 spec, E1 runs | compute-host ai4r-ies | 11:05–11:14 | pre (scipy 1.17.1 [F paper2019_reproduction_spec.md:416]) | – | no [S] |
| evaluator | compute-host ai4r-ies | 11:08–11:15 | pre (pandapower 3.5.6, scipy 1.17.1 [F evaluator_report.md:4]) | scipy, pandapower | no; core rerun byte-identical (§3) [R] |
| legacy_outputs (P1–P4, determinism) | compute-host 11:18–12:20; gpu-host 11:20–11:49 | straddles | Octave, plus postprocess (scipy.io only [F postprocess imports]) | no; Octave untouched, postprocess pytest green in core [R/S] |
| ies134_vsi | gpu-host ai4r-ies | 11:18–12:29 | straddles | Octave jobs; Python uses numpy (unchanged) and scipy.io only [F methods/ies134_vsi] | no [S] |
| paper2019_case1 | compute-host ai4r-ies | 10:52–12:21 | post (records scipy 1.16.3 [F report.md:400]) | brentq, fsolve | no: run_all+analyze in core (scipy 1.17.1) give analysis.json byte-identical (33a879fc…); 389,505 JSON leaves identical except 28 'started'/'wall_s'; fig CSVs, s7_blocks and mp_states identical [R runs/compute-host/p2019_recheck] |
| oss_ies survey | gpu-host ai4r-ies | 11:54–12:19 | post; it needed pandapipes (pp role) | pandapipes, pandapower 3.3.3, pip scipy | no: in ai4r-ies-pp, ies134_scale_check.json 20/20 leaves identical; dbg_heat (loop re-enabled) and dbg_heat2 outcomes identical (hydraulics 0.003179 t/h; all 6 dbg_heat thermal configurations and all 4 dbg_heat2 tol_T/max_iter settings FAIL; slack-only feed ok −5…120 °C; 3 reversed pipes) [R runs/gpu-host/oss_recheck]. Its recommendation to keep pandapipes in `ai4r-ies` [F oss_ies_survey.md:288,298] is superseded by the split |
| ts_scan | compute-host 12:06–13:26; gpu-host 12:11–13:26 | post | Octave; scipy.io / sparse.issparse only | no; V0 bitwise = R1 after the drift [F ts_scan/report.md:48] |
| env_cli | gpu-host fresh/lock prefixes (separate); compute-host lock_tuna (separate); compute-host shared-env chain + pytest | mixed; compute-host shared chain post (doctor logs show scipy 1.16.3, pandapower 3.3.3 [F env_cli/logs/compute-host/chain_efts_1_doctor.log:4,10]) | evaluate | no; K4 confirmed, K2 reproduced in core |
| critic | compute-host | 13:45 | post (env inspection) | – | C-08 confirmed; extended to gpu-host |
| paper_target (in progress, other agent) | both, `conda activate ai4r-ies` [F paper_target/scripts/run_p2_checks.sh:15] | 13:59–14:01 | post | Octave only | not affected [S]; should move to ai4r-ies-core |

## 7. Risks and open items

- **Disk.** compute-host /home has 19 GB free (93% used; it was 25 GB before this task). The two new envs are 2.6 + 2.7 GB apparent size, partly hard-linked to the package cache. gpu-host has 261 GB free. Nothing was deleted except my own solved compute-host pp env, replaced by the lock build.
- **Repo path in the .pth.** Both new envs register `~/code/ai4r-ies134/runs/env_split/repo` through their .pth. Re-point with `AI4R_ENV_NAME=ai4r-ies-core bash <repo>/env/setup_env.sh register` when a canonical server repo exists.
- **Shared env left drifted.** The shared `ai4r-ies` env is left drifted, because paper_target and others still activate it. Decide whether to rebuild it from the core lock or retire it. Octave results from it remain valid; Python results from it carry the pip-scipy round-off class (≤1e-12 in the evaluator).
- **Transient checksum error.** On gpu-host at 22:03 CST, a TUNA download of ca-certificates-2026.10.23 gave md5 38dd73aa… against the lock's 3fd02989…. One minute later TUNA, USTC, BFSU and official all served 3fd02989…. The lock md5 caught it; a retry or a mirror list fixes it.
- **Solving.** Solves pick a host-specific microarch marker. Canonical envs must come from locks; the pp lock was taken on gpu-host (level-3 marker, installs on both hosts).
- **Snapshot.** The validation snapshot did not yet have ies134/papertarget.py (another agent's, added locally during this task). The final snapshot with it passes pytest (§3).
- **Untested.** osx and win locks for pp are not made.

## 8. Reproduce

```bash
cd ai4r-ies134
AI4R_CONDA=conda AI4R_MIRROR=tuna AI4R_USE_LOCK=1 bash env/setup_env.sh create core
AI4R_CONDA=conda AI4R_MIRROR=tuna AI4R_USE_LOCK=1 bash env/setup_env.sh create pp
bash env/setup_env.sh verify core ; bash env/setup_env.sh verify pp
bash experiments/env_split/scripts/validate_env.sh ai4r-ies-core full   # server-side helper; see scripts/
python experiments/env_split/scripts/diff_residual_summary.py <ref.csv> <new.csv>
```


## Key findings (structured)

- **ES-1** ([R]) Canonical core env ai4r-ies-core built from the core lock on both servers; identical content hash on both, equal to the lock hash. — evidence: env_hash fbe7a584ad15 on compute-host and gpu-host; setup_env.sh verify core: identical (229 conda / 18 pypi); experiments/env_split/freeze/*__ai4r-ies-core.*; logs/<host>/setup_env_*.log — impact: Lock-exact core env on both hosts. Every run.json now records environment.env_hash with matches_lock=core.
- **ES-2** ([R]) Separate pp env ai4r-ies-pp (pandapipes 0.16.0, pandapower 3.3.3, conda scipy 1.16.3, conda pandas 2.3.3, packaging 25) with new lock files. Both servers are lock-exact. pip replaces no conda package. — evidence: env_hash 53d2fd947a0f on both hosts = lock_hash(linux-64-pp.explicit.txt, requirements-pp.lock.txt); doctor 'scipy build: installed by conda'; ROOT/ai4r-ies134/env/{environment-pp.yml, locks/linux-64-pp.explicit.txt, locks/requirements-pp.lock.txt} — impact: pandapipes work no longer mutates the core env; resolves the critic C-08 lock conflict.
- **ES-3** ([R]) The core env reproduces the pre-drift evaluator exactly. On compute-host with default threads all 13 evaluator CSV tables are byte-identical to evaluator/tables, and summary.json differs only in wall_s. — evidence: experiments/env_split/runs/compute-host/ai4r-ies-core/eval_thrdefault vs experiments/evaluator/tables; with OPENBLAS=1: 78/93 summary rows identical, rest <=2.1e-12; gpu-host: 52/93 identical, 41 within 1e-9 rule (host CPU effect, identical across envs on gpu-host) — impact: Evaluator conclusions stand. The original evaluator run used default BLAS threads [S].
- **ES-4** ([R]) run-legacy --abc 1 in core: compute-host PASS 47/47 bitwise, and all 235 workspace leaves are bitwise equal to R1. gpu-host PASS with 27/47 bitwise (max 3.56e-9), and its 235/235 numeric leaves are identical to env_cli's gpu-host fresh_tuna/lock_bfsu runs. — evidence: runs/compute-host/ai4r-ies-core/legacy_abc1/{run.json,reference_check.json,verify_r1_leaves.json}; runs/gpu-host/ai4r-ies-core/legacy_abc1/verify_vs_envcli_fresh_tuna.json — impact: The regression gate holds in the canonical env. Bitwise equality is per host and thread setting, as before.
- **ES-5** ([R]) The 07:44 EDT drift hit BOTH servers at the same instant (11:44:10-27Z), not only compute-host. Changes: scipy wheel 1.16.3 replaced conda 1.17.1, pandapower 3.5.6 to 3.3.3, deepdiff and pandera downgraded, packaging 25 and shapely added; on gpu-host cachebox was removed. Octave, libopenblas and numpy were untouched. — evidence: dist-info mtimes compute-host 07:44:24-27 EDT, gpu-host 19:44:10-13 CST; runs/<host>/ai4r-ies/verify_vs_core.log; freeze/*__ai4r-ies.* — impact: Corrects env_cli K4 and critic C-08, which name compute-host only. Legacy Octave numerics are unaffected by construction.
- **ES-6** ([R]/[F]/[S]) No conclusion of an earlier report changes. Pre-drift: R1, case_identity, honglin, pro_audit, demo_audit, paper2019 E1, evaluator. Straddling: legacy_outputs, ies134_vsi. Post-drift: paper2019_case1, oss_ies, ts_scan, env_cli shared-env chain, critic, paper_target. — evidence: paper2019_case1 rerun in core: analysis.json byte-identical (33a879fc), 389,505 JSON leaves identical except 28 timing fields. oss_ies rerun in ai4r-ies-pp: scale_check JSON 20/20 identical and all heat-thermal FAIL/OK outcomes identical. Evaluator in pp: 93/93 numerically identical; in drifted env: 4 E5 rows differ by <=9.8e-13. — impact: No report needs to be redone. oss_ies' advice to keep pandapipes in ai4r-ies is superseded by the split.
- **ES-7** ([F]/[R]) Added env_hash/lock_hash/env_fingerprint to ies134/envinfo.py (stored in run.json and doctor JSON), a non-required doctor check 'env matches a lock', a setup_env.sh profile switch (core|pp) and a verify mode. No-profile behaviour is unchanged. AI4R_WITH_PANDAPIPES=1 now selects pp. — evidence: ies134/envinfo.py:29-131,217+; ies134/doctor.py:131-136; ies134/tests/test_envinfo.py (5 tests); env/setup_env.sh:48-67,326-; pytest in core 34 passed/2 skipped and in pp 53 passed/2 skipped on both hosts; local 6 passed/2 skipped — impact: Drift becomes detectable automatically per run and per env.
- **ES-8** ([R]) Conda solves are host-dependent: compute-host picked an x86_64-microarch-level-4 marker, gpu-host level-3. Lock installs give identical envs on both hosts. — evidence: freeze/compute-host__ai4r-ies-pp.SOLVED-removed.explicit-md5.txt vs the pp lock (only difference is the marker package); solved hash e4ed50eb05a3 vs lock 53d2fd947a0f — impact: Canonical envs must be built with AI4R_USE_LOCK=1.

## Risks / open questions

- compute-host /home is at 93% (19 GB free, down from 25 GB). Its pkgs cache and the two new envs (2.6 + 2.7 GB apparent size, partly hard-linked) are the main consumers. Cleanup needs user OK (FC-11).
- The shared 'ai4r-ies' env is still drifted on both servers and is still activated by others, e.g. paper_target/scripts/run_p2_checks.sh:15. Decision needed: rebuild it from the core lock, retire it, or keep it. Python results from it carry pip-scipy round-off of 1e-12 or less.
- Both new envs' .pth files point at ~/code/ai4r-ies134/runs/env_split/repo, a code snapshot. Re-register with 'setup_env.sh register core|pp' once a canonical server repo exists.
- Transient ChecksumMismatch from TUNA on gpu-host, on ca-certificates-2026.10.23. A retry fixed it; mirror lists such as AI4R_MIRROR=tuna,ustc,official give automatic fallback.
- pp locks exist for linux-64 only; osx/win are untested.
- The validation snapshot predates another agent's new ies134/papertarget.py. The final snapshot that includes it passes pytest, but that file was not reviewed here.
- ies134_vsi, case_identity, legacy_outputs and ts_scan were judged unaffected by static import analysis plus the untouched Octave/numpy, not by rerun. Only evaluator, paper2019_case1, oss_ies and the legacy run were rerun.
