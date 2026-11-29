# AI4R-IES134 environment

Two profiles, each its own conda env. Never install one profile's packages into the other's env.

| profile | env name | contents | use |
|---|---|---|---|
| `core` | `ai4r-ies-core` | GNU Octave 10.3, MATPOWER 8.1 (PyPI wheel `matpower==8.1.0.2.3.0`, ships the MATLAB/Octave sources), Python 3.11, numpy 2.4.6, **conda scipy 1.17.1**, pandas 2.3.3, openpyxl, matplotlib, pyyaml, pytest, **pandapower 3.5.6** | **canonical**: the legacy `Demo/多能流计算/MAIN.m`, `ies134`, `ies134eval`, `ies134post` |
| `pp` | `ai4r-ies-pp` | the same Octave/MATPOWER/Python stack, plus **pandapipes 0.16.0**, which pins **pandapower 3.3.3**; with conda scipy 1.16.3, conda pandas 2.3.3, packaging 25.0 and shapely | generic-engine and open-source cross-check work only |

The default profile is `core`: `bash env/setup_env.sh create` builds `ai4r-ies-core`. The pre-profile shared env
`ai4r-ies` drifted on both servers on 2026-10-25 at 07:44 EDT and is left as it is (section 5); it is reachable only
with `AI4R_ENV_NAME=ai4r-ies`. Use `ai4r-ies-core`.

The Octave stack is optional for the pure-Python parts: `iescore` (the cross-platform engine) needs only
`pip install numpy scipy` (or `pip install ./iescore`), and the registry/gates validator only `pyyaml`. Octave +
MATPOWER are needed for `run-legacy` (the unmodified Demo) and `run-ref` (ref-v1).

| file | purpose |
|---|---|
| `environment.yml` | core spec, loose (python 3.11, octave 10.3, rest unpinned; pip: matpower 8.1.0.2.3.0, pandapower) |
| `environment-pp.yml` | pp spec (scipy=1.16, pandas=2.3, packaging=25 and shapely from conda; pip: matpower, pandapower==3.3.3, pandapipes==0.16.0) |
| `setup_env.sh` | modes: create / lock / bundle / offline / pack / unpack / register / check / **verify**; profile switch `core\|pp`; mirror selection |
| `locks/linux-64.explicit.txt`, `locks/requirements-pip.lock.txt` | core: exact conda builds (229, md5, official URLs) and pip packages (18) |
| `locks/linux-64-pp.explicit.txt`, `locks/requirements-pp.lock.txt` | pp: exact conda builds (233) and pip packages (16), locked from gpu-host `ai4r-ies-pp` |

Lock hashes (`ies134.envinfo.lock_hash`). An env built exactly from the locks has this `env_hash`:
- core: `fbe7a584ad15…`
- pp: `53d2fd947a0f…`

The pp lock differs from the core lock as follows.
- conda: scipy 1.16.3 (core 1.17.1), packaging 25.0 (core 26.3), and added pandas 2.3.3, pytz, shapely 2.2.0, geos.
- pip: pandapower 3.3.3 (core 3.5.6), deepdiff 8.6.2, pandera 0.26.1, and added pandapipes 0.16.0. Dropped: cachebox, and the pip pandas/pytz.

Tested on 2026-10-25 on gpu-host (Ubuntu 22.04, 32 cores, conda 24.11.3) and compute-host (Ubuntu 22.04,
16 cores, conda 26.5). Results and timings:
- `design_claude_2026-10-25/experiments/env_cli/report.md`;
- the profile split: `design_claude_2026-10-25/experiments/env_split/`.

## 1. Linux / macOS, online (mainland mirror)

```bash
cd ai4r-ies134
AI4R_MIRROR=tuna AI4R_USE_LOCK=1 bash env/setup_env.sh create core   # env "ai4r-ies-core" from the lock (86 s compute-host, 25 s gpu-host warm cache)
conda activate ai4r-ies-core                                          # optional: ies134 sets OCTAVE_HOME itself (section 5)
python -m ies134 doctor                                               # includes "env matches a lock (env/locks)"
AI4R_MIRROR=tuna bash env/setup_env.sh create pp                      # env "ai4r-ies-pp" (solve; 82 s on gpu-host)
bash env/setup_env.sh verify core                                     # diff ai4r-ies-core against the core locks; exit 1 on drift
AI4R_ENV_NAME=ai4r-ies bash env/setup_env.sh verify core              # e.g. show how the old shared env drifted
```
The profile is the second argument or `AI4R_PROFILE`; with none given it is `core` (env `ai4r-ies-core`; before
2026-10-25 round 1 an unprofiled call built the env `ai4r-ies` from the core files). `AI4R_WITH_PANDAPIPES=1` is an
alias for profile `pp`. It used to
pip-install pandapipes into the core env, which is how `ai4r-ies` drifted. An explicit `core` together with
it is refused. `AI4R_ENV_NAME` / `AI4R_ENV_PREFIX` override the env name or prefix. Offline bundles and conda-pack
tarballs get a `-pp` suffix for the pp profile.

`AI4R_MIRROR` sets the conda-forge channel and the PyPI index together:

| name | conda-forge | PyPI | probe from gpu-host, 2026-10-25 |
|---|---|---|---|
| `tuna` | mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge | pypi.tuna.tsinghua.edu.cn/simple | ok / ok |
| `ustc` | mirrors.ustc.edu.cn/anaconda/cloud/conda-forge | mirrors.ustc.edu.cn/pypi/simple | ok / ok |
| `bfsu` | mirrors.bfsu.edu.cn/anaconda/cloud/conda-forge | mirrors.bfsu.edu.cn/pypi/web/simple | ok / ok |
| `nju` | mirror.nju.edu.cn/anaconda/cloud/conda-forge | mirror.nju.edu.cn/pypi/web/simple | ok / ok (probe only) |
| `sjtu` | mirror.sjtu.edu.cn/anaconda/cloud/conda-forge | mirror.sjtu.edu.cn/pypi/web/simple | ok / ok (probe only) |
| `aliyun` | mirrors.aliyun.com/anaconda/cloud/conda-forge | mirrors.aliyun.com/pypi/simple | **404** / ok |
| `tencent` | (none) | mirrors.cloud.tencent.com/pypi/simple | - / ok (5.5 s) |
| `official` | conda.anaconda.org/conda-forge | pypi.org/simple | ok (slower) / ok |

- `AI4R_MIRROR=auto` probes and tries `tuna ustc bfsu nju sjtu official` in order; a comma list
  (`AI4R_MIRROR=aliyun,ustc`) is probed and tried in the given order. A failed probe or a failed
  `conda create` moves on to the next mirror; every attempt is logged in `env/setup_env.log`.
- `AI4R_CONDA_MIRROR` / `AI4R_PYPI_MIRROR` override one side only (a name above or a full URL).
- The script passes the channel URL explicitly (`--override-channels -c <url>`); it never edits
  `~/.condarc` or `pip.conf`.
- Other knobs: `AI4R_ENV_NAME`, `AI4R_ENV_PREFIX` (install at a path), `AI4R_PKGS_DIR` (private
  package cache, used for the fresh-download tests), `AI4R_PIP_NO_CACHE=1`, `AI4R_PROFILE=core|pp`
  (`AI4R_WITH_PANDAPIPES=1` = profile pp).

conda-forge has Octave 10.3.0 for linux-64, linux-aarch64, osx-64 and osx-arm64, **not for win-64**.

## 2. Exact reproduction (lock files)

```bash
AI4R_MIRROR=bfsu AI4R_USE_LOCK=1 bash env/setup_env.sh create core   # explicit install, no solver (~73 s)
AI4R_MIRROR=tuna AI4R_USE_LOCK=1 bash env/setup_env.sh create pp     # the same for the pp profile
```

The lock records the official conda-forge URLs, and the script rewrites them to the chosen mirror. After
`conda create --file <lock>` it installs the profile's pip lock with `--no-deps`. Regenerate the locks of a
tested env with `AI4R_ENV_PREFIX=<env> bash env/setup_env.sh lock [core|pp]`.

**Transient checksum error.** On 2026-10-25 a lock install on gpu-host from TUNA failed once with
`ChecksumMismatchError` on `ca-certificates-2026.10.23` (got md5 38dd73aa…, lock 3fd02989…). One minute
later TUNA, USTC, BFSU and the official channel all served the locked md5, and the retry passed. The lock
md5 caught a bad download. Retry, or give a mirror list (`AI4R_MIRROR=tuna,ustc,official`).

**pandas.** pandapower 3.5.6 pins `pandas<=2.3.3`. In core, pip therefore replaces the conda pandas 3.1.0
with the 2.3.3 wheel.

**pandapipes.** pandapipes 0.16 pins pandapower==3.3.3, and pandapower 3.3.3 requires scipy<1.17, pandas~=2.3
and packaging~=25.0.
- In the core env, pip resolves this by pulling the PyPI scipy 1.16.3 wheel (with its own OpenBLAS) over the
  conda scipy 1.17.1. That is what happened to the shared `ai4r-ies` env (section 5).
- The pp profile takes scipy/pandas/packaging from conda at versions that already satisfy these pins.
  pip then replaces no conda package there: doctor reports "scipy build: installed by conda".

## 3. Offline machines

Two routes, both tested on gpu-host:

**Bundle** (package files + wheels + locks; works with any conda >= 4.6 on the target):
```bash
# on a connected machine with the env built (packages already in AI4R_PKGS_DIR are hard-linked)
AI4R_MIRROR=tuna AI4R_ENV_PREFIX=<env> AI4R_BUNDLE=/path/bundle-linux-64 bash env/setup_env.sh bundle
# copy /path/bundle-linux-64 (about 0.5-1 GB) to the target, then
AI4R_BUNDLE=/path/bundle-linux-64 bash env/setup_env.sh offline     # conda --offline + pip --no-index
```

**conda-pack** (one relocatable tarball; the target needs no conda at all):
```bash
AI4R_ENV_PREFIX=<env> AI4R_PACK_FILE=ai4r-ies-linux-64.tar.gz bash env/setup_env.sh pack
# target:
AI4R_ENV_PREFIX=/opt/ai4r-ies AI4R_PACK_FILE=ai4r-ies-linux-64.tar.gz bash env/setup_env.sh unpack
```
`pack` installs conda-pack into a throw-away `--target` directory, so the env itself is not changed,
and uses `--ignore-missing-files` because pip replaced files of conda packages (pandas).

Both routes are platform-specific (linux-64 bundle/tarball for linux-64 targets only).

## 4. Windows (documented, not tested)

conda-forge has no Windows Octave, so Octave and Python are installed separately:

1. Octave 10.3.0: `octave-10.3.0-w64-installer.exe` from
   `https://mirrors.tuna.tsinghua.edu.cn/gnu/octave/windows/` (also on USTC, Aliyun and ftp.gnu.org;
   all list 10.3.0 as of 2026-10-25). Default path:
   `C:\Program Files\GNU Octave\Octave-10.3.0\mingw64\bin\octave-cli.exe`.
2. Python 3.11: Miniforge (`https://mirrors.tuna.tsinghua.edu.cn/github-release/conda-forge/miniforge/`)
   or python.org, then in a terminal
   ```powershell
   conda create -n ai4r-ies-core --override-channels -c https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge python=3.11 numpy scipy pandas openpyxl matplotlib pyyaml pytest pip
   conda activate ai4r-ies-core
   pip install -i https://pypi.tuna.tsinghua.edu.cn/simple matpower==8.1.0.2.3.0 pandapower==3.5.6
   # pp profile: a second env (ai4r-ies-pp) with scipy=1.16 pandas=2.3 packaging=25 shapely from conda, then
   # pip install matpower==8.1.0.2.3.0 pandapower==3.3.3 pandapipes==0.16.0
   ```
3. Point the CLI at Octave and register the repo for this shell:
   ```powershell
   $env:IES134_OCTAVE = "C:\Program Files\GNU Octave\Octave-10.3.0\mingw64\bin\octave-cli.exe"
   $env:PYTHONPATH = "D:\work\ai4r-ies134;D:\work\ai4r-ies134\evaluator;D:\work\ai4r-ies134\postprocess"
   $env:IES134_DEMO_DIR = "D:\work\Demo\多能流计算"
   python -m ies134 doctor
   ```
Windows caveats (static review, [S]): `setup_env.sh` is bash-only, so use the commands above. On Windows the
CLI kills a timed-out run with `taskkill /T /F` instead of a process group (the code path exists but is
untested). Use an ASCII run directory, because the scratch copy of the legacy files is written under
`--out` and Octave's handling of non-ASCII paths on Windows depends on the code page. The OpenBLAS in
the Octave installer may give last-bit differences from the Linux reference, so compare with the
normwise 1e-9 rule, not bitwise.

## 5. Things the environment must get right (found while testing)

- **OCTAVE_HOME.** conda-forge Octave finds its own m-files (`which`, `inputParser`, ...) through
  `OCTAVE_HOME`, which only `conda activate` sets (`etc/conda/activate.d/octave_activate.sh`).
  `<env>/bin/octave` run without activation has only the builtins, and MATPOWER's `mpoption` fails
  with "'which' undefined". `ies134` sets `OCTAVE_HOME=<prefix>` for an Octave that lives in a conda
  prefix. It also prefers the Octave next to the running Python, so `<env>/bin/python -m ies134 ...`
  works without activation. `doctor` checks this ("octave finds its m-files").
- **BLAS threads.** Results of the legacy run depend on the BLAS threading: on the same host, the
  default and 1-thread OpenBLAS runs differ by up to 4.3e-9 m3/h in gas pipe flows. R1 used the
  default, and `run-legacy` inherits it unless `--threads` is given. `evaluate`/`report` default to
  1 thread (`OPENBLAS/OMP/MKL_NUM_THREADS=1`, unless already set). With the pip scipy wheel on a
  loaded 16-core host, the multi-threaded default made `evaluate` take 82 s instead of 1.8 s.
- **Shared env drift, resolved by the profile split.** On 2026-10-25 at 07:44 EDT (11:44Z), `pip install pandapipes`
  went into the shared `ai4r-ies` env on **both** servers. The dist-info mtimes are 07:44:24-27 EDT on compute-host and
  19:44:10-13 CST on gpu-host. Effects:
  - pandapower 3.5.6 → 3.3.3;
  - conda scipy 1.17.1 → PyPI scipy 1.16.3, which brings its own scipy-openblas;
  - pandapipes 0.16.0 added.

  Octave, libopenblas and numpy were not touched. `ai4r-ies` is left as it is: other reports ran in it.
  The canonical env is now `ai4r-ies-core`, built from the core lock on both servers. Its `env_hash` is
  `fbe7a584ad15…` on both, equal to the core lock hash. Drift checks:
  - `env/setup_env.sh verify` lists every package that differs from the locks;
  - `doctor` warns "env matches a lock" and "scipy build";
  - every run.json records `environment.env_hash`: sha256, the counts, and `matches_lock` = core | pp | null.

  The hash covers each conda record as `<file>#<md5>` and each non-conda Python dist as `name==version`,
  so it does not depend on the mirror.

## 6. MATLAB (documented, not tested)

The runner `adapters/octave/run_legacy_demo.m` uses three Octave-only constructs. A MATLAB copy would need:
1. `save('-v7', file, ...)` → `save(file, ..., '-v7')` (three calls; the reordered form also works
   in Octave);
2. `legacy_env.octave = OCTAVE_VERSION` → `if exist('OCTAVE_VERSION','builtin'), ... else
   legacy_env.matlab = version; end`;
3. the cut at `'%% plot and bar'` is only needed because Octave lacks `yyaxis`; MATLAB can run the
   plotting block (keep the cut for identical numerics and headless runs).
`regexprep` with `(?m)`, `fileread`, `eval` of the script, `findall`/`print` and `who` are
MATLAB-compatible. In the case YAML set `octave.executable: matlab`, `octave.args: []`,
`octave.eval_flag: -batch`. `doctor` would then report the Octave-specific checks as failed.
MATPOWER 8.1 supports MATLAB R2016b+ (use `MATPOWER_ROOT` or `pip install matpower` for the sources).
MATLAB results are a different implementation of the same code: label them as such and compare with
the normwise rule.
