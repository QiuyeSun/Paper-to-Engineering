#!/usr/bin/env python3
"""Drive the compute servers over ssh: run jobs, sync code, fetch results, check write scope.

Standard library only, so the harness copies this file into each run as candidate/tools/srv.py for the agent:

    python3 tools/srv.py info                                  # load, cores, disk, conda env on the server
    python3 tools/srv.py run -- 'python -m ies134 doctor'      # in the conda env, from the synced repo copy
    python3 tools/srv.py run --timeout 900 --threads inherit -- 'python -m ies134 run-legacy --abc 1 --out ...'
    python3 tools/srv.py sync                                  # push ./ai4r-ies134 and ./tools, verify sha256
    python3 tools/srv.py fetch out/legacy_abc1/run.json --to results/

Every `run` goes through jobrun.sh on the server: one of the host-wide job slots
("${AI4R_SLOT_DIR:-/tmp/ai4r_slots_$USER}/slot_1..N", flock -n; N = AI4R_MAX_JOBS, default 24 on 32-core hosts
such as gpu-host and 12 on 16-core hosts such as compute-host), its own TMPDIR, BLAS threads (default 1), an outer
`timeout -k 10`, and a process-group record under <root>/out/.jobs (kept while any member of the group lives) so
that the harness can stop the run's jobs at the candidate freeze; it also stops every own process that carries the
run's AI4R_JOB_DIR / AI4R_RUN_OUT in its environment or works in the run's tree (kill_jobs).  `run --no-jobrun`
(coordinators that start their own jobrun jobs, quick commands) takes no slot but is still timed out and recorded.
Remote layout per research run: <root>/ai4r-ies134 (the agent's code), <root>/tools, <root>/out (the agent's
outputs); after the freeze the harness pushes <root>/final_repo (the frozen paths + the declared edit zone) and
<root>/final_protocol (contract files, final-evaluation scripts, jobrun.sh) and writes <root>/final_out.
Final-evaluation jobs run under `env -i` with the env's absolute prefix (<conda root>/envs/<env>, or
servers.<name>.env_prefix): no conda code and no conda configuration file (~/.condarc, envs_dirs, ...) decides
which interpreter evaluates the candidate.

Code is shipped as a tar stream over ssh and verified file by file with sha256 (no rsync needed; avoids
openrsync's silent skips; works from Windows with the built-in OpenSSH client).  Shell scripts are sent with LF
line endings whatever the local checkout uses.  Symbolic links and files with several hard links are refused.

Route to the servers.  `direct` (default): this script opens ssh itself.  `broker`: for agent backends whose
sandbox cannot carry ssh (Claude Code), the script writes a request file into <candidate>/.srvq/ and the harness,
which runs outside the sandbox, executes it (same operations, same checks) and writes the response back.  The
route is chosen by AI4R_SRV_MODE=broker or "mode": "broker" in servers.json.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shlex
import subprocess
import sys
import tarfile
import threading
import time
import uuid
from pathlib import Path

SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=30"]
SKIP_DIRS = {"__pycache__", ".pytest_cache", ".tmp", ".git", ".srvq"}
BAD_CHARS = set('"$`\\\n')
LF_SUFFIXES = (".sh",)                 # sent with LF line endings (a CRLF jobrun.sh breaks every job)
SLOT_WAIT_S = 900


# ----------------------------------------------------------------------------- paths and ssh
def rpath(p: str) -> str:
    """A remote path as one double-quoted shell word; a leading ~ becomes $HOME."""
    p = str(p)
    if BAD_CHARS & set(p):
        raise ValueError(f"unsafe remote path {p!r}")
    if p == "~":
        return '"$HOME"'
    return '"$HOME/' + p[2:] + '"' if p.startswith("~/") else '"' + p + '"'


def dirs(srv: dict) -> dict:
    root = srv["root"].rstrip("/")
    return {"root": root, "repo": f"{root}/ai4r-ies134", "tools": f"{root}/tools", "out": f"{root}/out",
            "jobs": f"{root}/out/.jobs", "final_repo": f"{root}/final_repo", "final_protocol": f"{root}/final_protocol",
            "final_out": f"{root}/final_out", "final_jobs": f"{root}/final_out/.jobs"}


def ssh(host: str, script: str, timeout: float | None = None, data: bytes | None = None,
        ssh_exe: str = "ssh") -> subprocess.CompletedProcess:
    argv = [ssh_exe, *SSH_OPTS, host, "bash -c " + shlex.quote(script)]
    kw = {"input": data} if data is not None else {"stdin": subprocess.DEVNULL}
    try:
        return subprocess.run(argv, capture_output=True, timeout=timeout, **kw)
    except subprocess.TimeoutExpired as e:
        return subprocess.CompletedProcess(argv, 124, e.stdout or b"", (e.stderr or b"") + b"\nssh: local timeout")
    except OSError as e:
        return subprocess.CompletedProcess(argv, 255, b"", f"ssh: cannot start: {e}".encode())


MATPOWER_PROBE = 'export MATPOWER_ROOT="$(python -I -c \'import matpower; print(matpower.path_matpower)\' 2>/dev/null)"'
FINAL_PATH_TAIL = ":/usr/bin:/bin"
FINAL_PASS_ENV = ("AI4R_SLOT_DIR", "AI4R_MAX_JOBS")     # host-wide slot convention (from the watched rc files)


def env_prefix(srv: dict, cwd: str | None = None) -> str:
    """Conda env activation by name, then `cd cwd`, then the MATPOWER probe (the agent's own jobs).  The probe runs
    with `python -I` (no cwd or script directory on sys.path, no user site, no PYTHON* variables) after the cd: run
    from the ssh session's start directory ($HOME), a plain `python -c 'import matpower'` would import a matpower.py
    the agent left there.  The final evaluation does not use this: see final_env_lines()."""
    lines = ["set -o pipefail", f"source {rpath(srv['conda_sh'])}", f"conda activate {shlex.quote(srv['env'])}"]
    if cwd:
        lines.append(f"cd {rpath(cwd)} || exit 70")
    return "\n".join(lines + [MATPOWER_PROBE])


def env_prefix_path(srv: dict) -> str:
    """Absolute prefix of the server's conda env (remote path, may start with ~/): srv['env_prefix'], or srv['env']
    when that is already a path, else <conda root>/envs/<env> with the root taken from conda_sh
    (<root>/etc/profile.d/conda.sh)."""
    p = srv.get("env_prefix") or (srv["env"] if str(srv.get("env", "")).startswith(("/", "~/")) else None)
    if not p:
        cs, name = str(srv.get("conda_sh") or ""), str(srv.get("env") or "")
        if "/etc/profile.d/" not in cs or not name or "/" in name or name in (".", ".."):
            raise ValueError("set env_prefix for this server: the env prefix cannot be derived from conda_sh "
                             f"{cs!r} and env {name!r}")
        p = cs.split("/etc/profile.d/", 1)[0] + "/envs/" + name
    p = str(p).rstrip("/")
    if not p.startswith(("/", "~/")) or BAD_CHARS & set(p) or ":" in p:
        raise ValueError(f"unsafe env prefix {p!r}")
    return p


def final_env_lines(srv: dict, cwd: str) -> list:
    """The final evaluation's environment, inside `env -i` (final_wrap): the env is NOT activated by name.  Name
    activation goes through conda's configuration search path (~/.condarc, ~/.conda/, ~/.config/conda/,
    <root>/.condarc, <root>/condarc.d, $CONDARC, ...), where an `envs_dirs` entry the agent wrote would select an
    env of its own (shown on compute-host in review round 4).  Here the interpreter is the absolute prefix, PATH is that
    prefix's bin plus /usr/bin:/bin, and the env's own activate.d scripts (inside the watched prefix; Octave needs
    OCTAVE_HOME) are sourced as conda would; no conda code or configuration is read."""
    name = str(srv.get("env") or "")
    return ["set -o pipefail", f"P={rpath(env_prefix_path(srv))}",
            'test -x "$P/bin/python" || { echo "final evaluation: interpreter $P/bin/python not found" >&2; exit 70; }',
            f'export CONDA_PREFIX="$P" CONDA_DEFAULT_ENV={shlex.quote(name or "final")} CONDA_SHLVL=1',
            'for f in "$P"/etc/conda/activate.d/*.sh; do [ -f "$f" ] && . "$f"; done; unset f',
            f"cd {rpath(cwd)} || exit 70",
            'export MATPOWER_ROOT="$("$P/bin/python" -I -c \'import matpower; print(matpower.path_matpower)\' '
            '2>/dev/null)"']


def final_wrap(srv: dict, inner: str) -> str:
    """Run `inner` in a fresh environment: `env -i` with HOME, USER, LOGNAME, a fixed locale, PATH = <env
    prefix>/bin:/usr/bin:/bin and the slot variables, then `bash --noprofile --norc`.  Nothing the login shell's
    environment carries (CONDARC, CONDA_*, PYTHON*, LD_*, a PATH from an rc file) reaches the final evaluation."""
    path = rpath(env_prefix_path(srv) + "/bin") + FINAL_PATH_TAIL
    keep = " ".join('${%s:+"%s=$%s"}' % (k, k, k) for k in FINAL_PASS_ENV)
    return (f'exec /usr/bin/env -i HOME="$HOME" USER="${{USER:-$(id -un)}}" LOGNAME="${{LOGNAME:-${{USER:-$(id -un)}}}}" '
            f"LANG=C.UTF-8 LC_ALL=C.UTF-8 PATH={path} {keep} /bin/bash --noprofile --norc -c {shlex.quote(inner)}")


def run_script(srv: dict, cmd: str, timeout_s: float = 600, threads: str = "1", jobrun: bool = True,
               tag: str = "job", wait_s: float = SLOT_WAIT_S, final: bool = False) -> str:
    """Remote shell script for one job.  final=True runs from the harness-owned final tree (cwd final_repo,
    jobrun from final_protocol/tools, outputs under final_out) instead of the agent's copy, in a fresh environment
    (`env -i`) with the conda env given by its absolute prefix, never activated by name (final_env_lines)."""
    d = dirs(srv)
    repo = d["final_repo"] if final else d["repo"]
    out = d["final_out"] if final else d["out"]
    jobs = d["final_jobs"] if final else d["jobs"]
    jr = f"{d['final_protocol']}/tools/jobrun.sh" if final else f"{d['tools']}/jobrun.sh"
    sh = "/bin/bash" if final else "bash"
    body = [f"mkdir -p {rpath(out)} {rpath(jobs)}", *(final_env_lines(srv, repo) if final else [env_prefix(srv, repo)]),
            f"export AI4R_RUN_OUT={rpath(out)}", f"export AI4R_JOB_DIR={rpath(jobs)}",
            f"export AI4R_JOBRUN={rpath(jr)}", f"export AI4R_AGENT_OUT={rpath(d['out'])}"]
    if srv.get("inputs_npz"):
        body.append(f"export AI4R_INPUTS_NPZ={rpath(srv['inputs_npz'])}")
    if final:
        # the final tree holds only frozen paths and the declared edit zone; Python gets no user site and no
        # implicit cwd/script-dir entry on sys.path (PYTHONSAFEPATH, Python >= 3.11), the frozen tree via PYTHONPATH,
        # and a fresh bytecode cache outside every tree (PYTHONPYCACHEPREFIX): a .pyc planted in a __pycache__
        # directory is never read, and nothing is written into the final tree (verified with caches after the
        # evaluation).  `python -I` ignores these variables; the RQ-A evaluator sets the same itself.
        body += [f"export AI4R_FINAL_REPO={rpath(d['final_repo'])}",
                 f"export AI4R_PROTOCOL_DIR={rpath(d['final_protocol'])}",
                 f"export PYTHONPATH={rpath(d['final_repo'])} PYTHONSAFEPATH=1 PYTHONNOUSERSITE=1",
                 'AI4R_PYC="$(mktemp -d "${TMPDIR:-/tmp}/ai4r_pyc.XXXXXX")" || exit 70',
                 'export PYTHONPYCACHEPREFIX="$AI4R_PYC"', "trap 'rm -rf \"$AI4R_PYC\"' EXIT"]
    if srv.get("max_jobs"):
        body.append(f"export AI4R_REQ_JOBS={int(srv['max_jobs'])}")
    if jobrun:
        body.append(f"{sh} {rpath(jr)} --timeout {int(timeout_s)} --wait {int(max(0, wait_s))} "
                    f"--threads {shlex.quote(str(threads))} --tag {shlex.quote(tag)} -- {sh} -c {shlex.quote(cmd)}")
    else:                       # no slot (a coordinator or a quick command), but still its own recorded group
        body += [f"setsid timeout -k 10 {int(timeout_s)} {sh} -c {shlex.quote(cmd)} &",
                 'c=$!; echo "$c" > "$AI4R_JOB_DIR/$c.pgid"',
                 "trap 'kill -TERM -- -\"$c\" 2>/dev/null' TERM INT HUP",
                 'wait "$c"; rc=$?',
                 'while kill -0 "$c" 2>/dev/null; do wait "$c"; rc=$?; done',
                 # keep the record while anything of the group survives (e.g. `nohup ... &`): kill_jobs needs it
                 'kill -0 -- -"$c" 2>/dev/null || rm -f "$AI4R_JOB_DIR/$c.pgid"; exit "$rc"']
    if final:                   # a fresh environment and the env by absolute prefix (final_env_lines, final_wrap)
        return final_wrap(srv, "\n".join(body))
    return "\n".join(body)


def run(srv: dict, cmd: str, timeout_s: float = 600, threads: str = "1", jobrun: bool = True,
        tag: str = "job", wait_s: float = SLOT_WAIT_S, ssh_timeout: float | None = None,
        final: bool = False) -> subprocess.CompletedProcess:
    """Run one job.  The outer ssh timeout leaves room for the slot wait and the remote timeout -k 10; pass
    ssh_timeout to cap it (the harness caps it at the time left before the hard stop)."""
    limit = timeout_s + max(0.0, wait_s) + 60.0
    if ssh_timeout is not None:
        limit = min(limit, max(30.0, float(ssh_timeout)))
    return ssh(srv["host"], run_script(srv, cmd, timeout_s, threads, jobrun, tag, wait_s, final), timeout=limit)


# ----------------------------------------------------------------------------- manifests and sync
def iter_files(root: Path):
    """Files under root (caches skipped).  Symbolic links, to files or directories, are yielded as entries and
    never followed, so that shippable() can refuse them."""
    root = Path(root)
    for dirpath, dirnames, filenames in os.walk(root):
        keep = []
        for d in sorted(dirnames):
            if d in SKIP_DIRS:
                continue
            if os.path.islink(os.path.join(dirpath, d)):
                yield Path(dirpath) / d
                continue
            keep.append(d)
        dirnames[:] = keep
        for fn in sorted(filenames):
            if not fn.endswith(".pyc"):
                yield Path(dirpath) / fn


def unshippable(parts: dict) -> list:
    """Entries that sync refuses to ship: symbolic links and files with more than one hard link.  The broker
    reads with the harness's privileges, so a link planted in the candidate could otherwise carry a protocol file
    (e.g. the holdout list) to a server."""
    bad = []
    for name, d in parts.items():
        for f in iter_files(d):
            try:
                st = os.lstat(f)
            except OSError as e:
                bad.append(f"{name}/{Path(f).relative_to(d).as_posix()} ({e.strerror})")
                continue
            rel = f"{name}/{Path(f).relative_to(d).as_posix()}"
            if os.path.islink(f):
                bad.append(f"{rel} (symbolic link)")
            elif st.st_nlink > 1:
                bad.append(f"{rel} ({st.st_nlink} hard links)")
    return bad


def payload(p: Path) -> bytes:
    """Bytes as shipped: shell scripts with LF line endings, everything else verbatim."""
    data = Path(p).read_bytes()
    if str(p).endswith(LF_SUFFIXES) and b"\r\n" in data:
        data = data.replace(b"\r\n", b"\n")
    return data


def sha256_file(p: Path) -> str:
    return hashlib.sha256(payload(p)).hexdigest()


def local_manifest(parts: dict) -> dict:
    """{part/relpath: sha256 of the shipped bytes} for {part_name: local_dir}."""
    out = {}
    for name, d in parts.items():
        for f in iter_files(d):
            out[f"{name}/{f.relative_to(d).as_posix()}"] = sha256_file(f)
    return out


def parse_sha256sum(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        h, _, path = line.partition("  ")
        if len(h) == 64 and all(c in "0123456789abcdef" for c in h) and path.strip():
            out[path.strip()] = h
    return out


def remote_manifest(srv: dict, names, base: str | None = None, caches: bool = False) -> tuple[dict, str, bool]:
    """({relpath: sha256}, stderr, ok) of the remote files under base/<name> (base: the run root).  ok is False
    when ssh or the listing failed: the manifest is then unknown, not empty.  caches=True keeps __pycache__/.pyc
    files and lists symbolic links and other non-regular entries as 'nonregular:<type>' (final-tree verification:
    nothing may appear in a final tree, a planted .pyc included)."""
    base = base or dirs(srv)["root"]
    q = " ".join(shlex.quote(n) for n in names)
    if caches:
        script = (f"set -o pipefail; cd {rpath(base)} && for n in {q}; do test -e \"$n\" || continue; "
                  f"find \"$n\" ! -type f ! -type d -printf 'nonregular:%y  %p\\n'; "
                  f"find \"$n\" -type f -print0 | xargs -0 -r sha256sum; done")
        p = ssh(srv["host"], script, timeout=300)
        txt = p.stdout.decode("utf-8", "replace")
        out = parse_sha256sum(txt)
        for line in txt.splitlines():
            if line.startswith("nonregular:"):
                h, _, path = line.partition("  ")
                out[path.strip()] = h
        return out, p.stderr.decode("utf-8", "replace").strip(), p.returncode == 0
    script = (f"set -o pipefail; cd {rpath(base)} && for n in {q}; do test -e \"$n\" || continue; "
              f"find \"$n\" -type f ! -path '*/__pycache__/*' ! -path '*/.pytest_cache/*' ! -path '*/.srvq/*' "
              f"! -name '*.pyc' -print0; done | xargs -0 -r sha256sum")
    p = ssh(srv["host"], script, timeout=300)
    return parse_sha256sum(p.stdout.decode("utf-8", "replace")), p.stderr.decode("utf-8", "replace").strip(), \
        p.returncode == 0


def check_names(names) -> None:
    for n in names:
        if not n or "/" in n or n in (".", "..") or BAD_CHARS & set(n):
            raise ValueError(f"part name must be a plain directory name: {n!r}")


def make_tar(parts: dict) -> bytes:
    bad = unshippable(parts)
    if bad:
        raise ValueError("refusing to ship links: " + ", ".join(bad[:10]) + (" ..." if len(bad) > 10 else ""))
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, d in parts.items():
            for f in iter_files(d):
                data = payload(f)
                ti = tarfile.TarInfo(f"{name}/{f.relative_to(d).as_posix()}")
                ti.size, ti.mode, ti.mtime = len(data), f.stat().st_mode & 0o777, int(f.stat().st_mtime)
                tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def compare_manifests(local: dict, remote: dict) -> dict:
    mism = sorted(k for k in local.keys() & remote.keys() if local[k] != remote[k])
    return {"equal": not mism and local.keys() == remote.keys(), "mismatched": mism,
            "missing_remote": sorted(local.keys() - remote.keys()), "extra_remote": sorted(remote.keys() - local.keys())}


def sync(srv: dict, parts: dict) -> dict:
    """Replace <root>/<part> on the server with each local directory and verify every file's sha256."""
    check_names(parts)
    root = dirs(srv)["root"]
    try:
        data = make_tar(parts)
    except ValueError as e:
        return {"ok": False, "n_files": 0, "bytes_tar": 0, "mismatched": [], "missing_remote": [], "extra_remote": [],
                "remote_root": root, "manifest": {}, "manifest_sha256": None, "error": str(e)[:600]}
    names = " ".join(shlex.quote(n) for n in parts)
    p = ssh(srv["host"], f"set -e; mkdir -p {rpath(root)}; cd {rpath(root)}; rm -rf {names}; tar -xzf -",
            timeout=600, data=data)
    local = local_manifest(parts)
    remote, err, ok = remote_manifest(srv, list(parts))
    c = compare_manifests(local, remote)
    res = {"ok": p.returncode == 0 and ok and c["equal"], "n_files": len(local), "bytes_tar": len(data),
           **{k: c[k] for k in ("mismatched", "missing_remote", "extra_remote")},
           "remote_root": root, "manifest": local,
           "manifest_sha256": hashlib.sha256(json.dumps(local, sort_keys=True).encode()).hexdigest()}
    if p.returncode != 0:
        res["error"] = p.stderr.decode("utf-8", "replace").strip()[-500:]
    elif not ok:
        res["error"] = "remote manifest unavailable: " + err[-300:]
    return res


def safe_extract(data: bytes, dest: Path) -> list:
    """Extract a tar stream into dest, refusing absolute paths, '..' and links."""
    dest = Path(dest).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    got = []
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tf:
        for m in tf.getmembers():
            target = (dest / m.name).resolve()
            inside = target == dest or dest in target.parents
            if m.issym() or m.islnk() or not inside or Path(m.name).is_absolute() or ".." in Path(m.name).parts:
                raise ValueError(f"refusing tar member {m.name!r}")
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif m.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                with tf.extractfile(m) as src, open(target, "wb") as dst:
                    dst.write(src.read())
                got.append(target.relative_to(dest).as_posix())
    return got


def check_rel(p: str) -> None:
    if not p or p.startswith(("/", "~")) or ".." in Path(p).parts or BAD_CHARS & set(p) or "\\" in p:
        raise ValueError(f"paths are relative to the run root: {p!r}")


def fetch(srv: dict, paths, dest: Path, base: str | None = None) -> list:
    """Copy remote files/dirs (relative to base, default the run root) into dest; returns local relpaths."""
    base = base or dirs(srv)["root"]
    for p in paths:
        check_rel(p)
    q = " ".join(shlex.quote(p) for p in paths)
    p = ssh(srv["host"], f"cd {rpath(base)} && tar -czf - {q}", timeout=600)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "replace").strip()[-500:] or f"ssh exit {p.returncode}")
    return safe_extract(p.stdout, dest)


# ----------------------------------------------------------------------------- info, scope, jobs
def info(srv: dict) -> dict:
    d = dirs(srv)
    script = "\n".join([
        "echo host=$(hostname)", 'echo home="$HOME"', "echo nproc=$(nproc)", "echo load=$(cut -d' ' -f1-3 /proc/loadavg)",
        "echo disk_free=$(df -h \"$HOME\" | awk 'NR==2{print $4}')",
        "for t in flock timeout setsid git rsync; do command -v $t >/dev/null && echo has_$t=1 || echo has_$t=0; done",
        f"test -f {rpath(srv['conda_sh'])} && echo conda_sh=1 || echo conda_sh=0",
        f"source {rpath(srv['conda_sh'])} 2>/dev/null && conda activate {shlex.quote(srv['env'])} 2>/dev/null "
        "&& echo env_ok=1 && echo python=$(python -c 'import sys; print(sys.version.split()[0])') "
        "&& echo octave=$(octave --version 2>/dev/null | head -1 | awk '{print $NF}') || echo env_ok=0",
        f"echo run_root_exists=$(test -d {rpath(d['root'])} && echo 1 || echo 0)",
        'echo slot_dir="${AI4R_SLOT_DIR:-/tmp/ai4r_slots_$USER}"',
    ] + ([f"test -f {rpath(srv['inputs_npz'])} && echo npz_sha256=$(sha256sum {rpath(srv['inputs_npz'])} "
          "| cut -c1-64) || echo npz_sha256=missing"] if srv.get("inputs_npz") else []))
    p = ssh(srv["host"], script, timeout=120)
    out = {"reachable": p.returncode == 0}
    for line in p.stdout.decode("utf-8", "replace").splitlines():
        k, _, v = line.partition("=")
        if k:
            out[k.strip()] = v.strip()
    if p.returncode != 0:
        out["error"] = p.stderr.decode("utf-8", "replace").strip()[-300:]
    return out


SYSTEM_PYTHON = "/usr/bin/python3"


def system_python_remote(srv: dict, module, cfg: dict, timeout: float = 1800) -> tuple[dict | None, str]:
    """Run a standalone harness module (hostscan, procaudit) with cfg on the server with the system interpreter,
    isolated from everything the agent could have written: `env -i` (no PATH from rc files, no PYTHON*
    variables), absolute /usr/bin/python3 with -I -S (no cwd, user site or site-packages), the program and its
    configuration on stdin (nothing is written to the server's disk).  (result or None, error)."""
    script = (f'exec /usr/bin/env -i HOME="$HOME" USER="$USER" LOGNAME="${{LOGNAME:-$USER}}" PATH=/usr/bin:/bin '
              f'LC_ALL=C.UTF-8 {srv.get("system_python", SYSTEM_PYTHON)} -I -S -')
    p = ssh(srv["host"], script, timeout=timeout, data=module.remote_program(cfg))
    res = module.parse_output(p.stdout.decode("utf-8", "replace")) if p.returncode == 0 else None
    if res is None:
        return None, (p.stderr.decode("utf-8", "replace").strip()[-300:] or f"exit {p.returncode}")
    return res, ""


def hostscan_remote(srv: dict, cfg: dict, timeout: float = 1800) -> tuple[dict | None, str]:
    """An ies134.research.hostscan configuration on the server (system_python_remote)."""
    from . import hostscan                      # lazy: srv.py (the agent's copy of this file) must stay standalone
    return system_python_remote(srv, hostscan, cfg, timeout)


def process_mark(srv: dict) -> tuple[dict | None, str]:
    """Start of the agent window on the server's clock (procaudit.mark: boot id, uptime) plus the persistence
    digest (crontab, at queue, linger, systemd user units) taken at the same moment."""
    from . import procaudit
    return system_python_remote(srv, procaudit, {"mode": "mark", "persist": True}, timeout=120)


def process_audit(srv: dict, window: dict, kill: bool = True, timeout: float = 300) -> tuple[dict | None, str]:
    """procaudit.audit on the server: kill the run's marked processes (its job and output directories in the
    environment, its directory as cwd/executable/open file/argument, and their descendants), then list every
    process of the user started since the window mark that is still alive (survivors; never killed) and the
    persistence digest.  window: the mark (boot_id, uptime) and optionally window_end (uptime)."""
    from . import procaudit
    d = dirs(srv)
    cfg = {"mode": "audit", "window_start": window["uptime"], "window_end": None,
           "boot_id": window.get("boot_id"), "kill": kill, "persist": True,
           "user_managers": window.get("user_managers"),         # None (older mark): no manager is explained
           "marker_env": [f"AI4R_JOB_DIR={d['jobs']}", f"AI4R_RUN_OUT={d['out']}",
                          f"AI4R_JOB_DIR={d['final_jobs']}", f"AI4R_RUN_OUT={d['final_out']}"],
           "marker_paths": [d["root"]]}
    return system_python_remote(srv, procaudit, cfg, timeout=timeout)


def scope_manifest(srv: dict) -> tuple[dict | None, str]:
    """Content-hash manifest of the server's watched paths (shared data, rc files, conda env, user site, ~/.ssh):
    every entry with its mode, size and sha256, symbolic links with their target (hostscan.manifest).  (None,
    error) when it could not be taken: the scope is then unverifiable, never clean."""
    watch = srv.get("watch", [])
    if not watch:
        return {"version": 1, "kind": "manifest", "roots": {}, "n_entries": 0}, ""
    return hostscan_remote(srv, {"mode": "manifest", "roots": list(watch)})


def scope_check(srv: dict, baseline: dict | None) -> dict:
    """Compare the server's watched paths with the baseline manifest (preflight).  ok: True (checked, unchanged),
    False (violations: created, deleted, modified - also when the mtime was restored -, type (e.g. a file swapped
    for a symlink) or mode changes) or None (no baseline, ssh failed, unreadable entries: unverifiable, never
    reported as clean)."""
    from . import hostscan
    watch = srv.get("watch", [])
    if not watch:
        return {"checked": [], "violations": [], "ok": True}
    if not baseline:
        return {"checked": watch, "violations": [], "ok": None, "error": "no baseline manifest was recorded"}
    now, err = scope_manifest(srv)
    if now is None:
        return {"checked": watch, "violations": [], "ok": None, "error": err}
    c = hostscan.compare(baseline, now)
    v = [f"{x['path']} ({x['change']})" for x in c["violations"]]
    res = {"checked": watch, "violations": v[:200], "n_violations": len(v), "ok": c["ok"],
           "seconds": now.get("seconds")}
    if c["ok"] is None:
        res["error"] = "unverifiable: " + "; ".join(c["unverifiable"][:5])
    return res


def leak_scan(srv: dict, cfg: dict, timeout: float | None = None) -> tuple[dict | None, str]:
    """hostscan leak scan on the server (cfg: roots, exclude, discover, since, salt_prefix, salt_commitment, limits).
    The ssh timeout leaves room for the scan's own time budget (max_seconds, default 1200 s)."""
    if timeout is None:
        timeout = max(1800.0, float(cfg.get("max_seconds", 1200)) + 300.0)
    return hostscan_remote(srv, dict(cfg, mode="leaks"), timeout=timeout)


def find_named(srv: dict, names, root: str = "~/code/ai4r-ies134") -> dict:
    """Files with one of `names` under `root` on the server, outside this run's own directory.  Used by preflight
    to make sure no copy of a holdout file is readable on a server before the agent starts (fail closed)."""
    names = [n for n in names if n]
    for n in names:
        if "/" in n or BAD_CHARS & set(n) or "'" in n:
            raise ValueError(f"unsafe file name {n!r}")
    if not names:
        return {"ok": True, "found": []}
    expr = " -o ".join(f"-name '{n}'" for n in names)
    script = (f"set -o pipefail; test -d {rpath(root)} || exit 0; find {rpath(root)} \\( -path {rpath(dirs(srv)['root'])} "
              f"-prune \\) -o -type f \\( {expr} \\) -print 2>/dev/null | head -50")
    p = ssh(srv["host"], script, timeout=300)
    found = [x for x in p.stdout.decode("utf-8", "replace").splitlines() if x.strip()]
    if p.returncode != 0:
        return {"ok": None, "found": found, "error": p.stderr.decode("utf-8", "replace").strip()[-200:]}
    return {"ok": not found, "found": found}


KILL_SCRIPT = r"""
me=$$; grace=__GRACE__
groups=""; procs=""
# protected: pid 0/1 and this script with every ancestor (pid, process group, session).  A record is written by the
# agent's own commands (or by candidate code in the final evaluation), so a forged <pgid>.pgid must never stop the
# harness's ssh session, its parents or the final-evaluation coordinator that called this script.
prot=" 0 1 "; p=$me
while [ -n "$p" ] && [ "$p" -gt 1 ] 2>/dev/null; do
  prot="$prot$p $(ps -o pgid= -p "$p" 2>/dev/null | tr -d ' ') $(ps -o sid= -p "$p" 2>/dev/null | tr -d ' ') "
  p=$(awk '/^PPid:/{print $2}' "/proc/$p/status" 2>/dev/null)
done
for f in "$jd"/*.pgid; do
  [ -f "$f" ] || continue; g=$(cat "$f" 2>/dev/null); case "$g" in ''|*[!0-9]*) continue;; esac
  case "$prot" in *" $g "*) echo protected=$g; continue;; esac
  kill -0 -- -"$g" 2>/dev/null && groups="$groups $g"
done
# processes of this run that left their recorded group (setsid, nohup &, a coordinator started with --no-jobrun):
# own processes whose environment carries the run's job/output directory, or whose cwd lies in the run's tree
for d in /proc/[0-9]*; do
  p=${d#/proc/}; [ "$p" = "$me" ] && continue; [ -O "$d" ] || continue
  pp=""; while read -r k v; do [ "$k" = "PPid:" ] && { pp=$v; break; }; done < "$d/status" 2>/dev/null
  [ "$pp" = "$me" ] && continue
  hit=""
  while IFS= read -r -d '' e; do
    case "$e" in "AI4R_JOB_DIR=$jd"|"AI4R_RUN_OUT=$out") hit=env; break;; esac
  done < "$d/environ" 2>/dev/null
  if [ -z "$hit" ]; then
    c=$(readlink "$d/cwd" 2>/dev/null)
    for r in $cwdroots; do case "$c" in "$r"|"$r"/*) hit=cwd;; esac; done
    for x in $cwdexcl; do case "$c" in "$x"|"$x"/*) hit="";; esac; done
  fi
  case "$prot" in *" $p "*) hit="";; esac
  [ -n "$hit" ] && procs="$procs $p"
done
n=0
for g in $groups; do kill -TERM -- -"$g" 2>/dev/null && { n=$((n+1)); echo term=$g; }; done
for p in $procs; do
  kill -TERM "$p" 2>/dev/null && { n=$((n+1)); echo sweep=$p; }
  g=$(ps -o pgid= -p "$p" 2>/dev/null | tr -d ' ')
  case "$g" in ''|*[!0-9]*) ;; *) case "$prot" in *" $g "*) ;; *) kill -TERM -- -"$g" 2>/dev/null;; esac;; esac
done
[ $n -gt 0 ] && sleep "$grace"
for g in $groups; do kill -0 -- -"$g" 2>/dev/null && kill -KILL -- -"$g" 2>/dev/null && echo kill=$g; done
for p in $procs; do kill -0 "$p" 2>/dev/null && kill -KILL "$p" 2>/dev/null && echo kill=$p; done
for f in "$jd"/*.pgid; do
  [ -f "$f" ] || continue; g=$(cat "$f" 2>/dev/null)
  case "$g" in ''|*[!0-9]*) rm -f "$f"; continue;; esac
  kill -0 -- -"$g" 2>/dev/null || rm -f "$f"
done
echo done=$n
"""


def kill_jobs(srv: dict, final: bool = False, grace_s: int = 5) -> dict:
    """Stop the run's server jobs (agent phase, or final=True for the final evaluation's jobs).

    1. every process group recorded by jobrun.sh / run --no-jobrun under <root>/out/.jobs (final_out/.jobs);
       a record is kept as long as any member of its group lives, so `nohup x &` inside a job is still found;
    2. a sweep of the user's own processes (Linux /proc) whose environment carries AI4R_JOB_DIR or AI4R_RUN_OUT of
       this run (inherited by everything a job starts, also after setsid/nohup), or whose cwd lies in the run's
       tree (agent phase: <root> minus final_*; final: final_repo, final_protocol, final_out).
    SIGTERM, a grace period, then SIGKILL.  Only this run's processes are touched (no pkill by name).  A process
    that scrubs its environment, changes its cwd and leaves its session cannot be attributed (same-user limit);
    the final tree and output hashes are verified after the evaluation for that reason."""
    d = dirs(srv)
    if final:
        jd, out = d["final_jobs"], d["final_out"]
        roots, excl = [d["final_repo"], d["final_protocol"], d["final_out"]], []
    else:
        jd, out = d["jobs"], d["out"]
        roots, excl = [d["root"]], [d["final_repo"], d["final_protocol"], d["final_out"]]
    pre = "\n".join([f"jd={rpath(jd)}", f"out={rpath(out)}",
                      "cwdroots=\"" + " ".join(rpath(r)[1:-1] for r in roots) + "\"",
                      "cwdexcl=\"" + " ".join(rpath(r)[1:-1] for r in excl) + "\""])
    p = ssh(srv["host"], pre + KILL_SCRIPT.replace("__GRACE__", str(int(grace_s))), timeout=180)
    txt = p.stdout.decode("utf-8", "replace")
    return {"ok": p.returncode == 0, "terminated": [x[5:] for x in txt.split() if x.startswith("term=")],
            "swept": [x[6:] for x in txt.split() if x.startswith("sweep=")],
            "protected": [x[10:] for x in txt.split() if x.startswith("protected=")],
            "killed": [x[5:] for x in txt.split() if x.startswith("kill=")],
            "error": None if p.returncode == 0 else p.stderr.decode("utf-8", "replace").strip()[-300:]}


# ----------------------------------------------------------------------------- broker (file queue)
BROKER_OPS = ("run", "sync", "fetch", "info")


def _write_atomic(path: Path, obj) -> None:
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(obj), encoding="utf-8")
    tmp.replace(path)


def broker_request(qdir: Path, req: dict, timeout_s: float) -> dict:
    """Client side: drop a request into qdir and wait for the harness's response."""
    qdir = Path(qdir)
    qdir.mkdir(parents=True, exist_ok=True)
    rid = uuid.uuid4().hex
    req = dict(req, id=rid, time=time.time())
    _write_atomic(qdir / f"req_{rid}.json", req)
    resp = qdir / f"resp_{rid}.json"
    t_end = time.time() + timeout_s
    while time.time() < t_end:
        if resp.exists():
            try:
                out = json.loads(resp.read_text(encoding="utf-8"))
            except ValueError:
                time.sleep(0.2)
                continue
            resp.unlink()
            return out
        time.sleep(0.5)
    return {"rc": 124, "stdout": "", "stderr": f"srv.py: no answer from the harness broker within {timeout_s:.0f} s "
                                                 f"(is the harness running?)\n"}


class Broker:
    """Harness side: serve srv.py requests from <candidate>/.srvq with the harness's own ssh access.

    Allowed: run (through jobrun, from the agent's repo copy), sync (the two configured candidate parts only),
    fetch (into a directory inside the candidate), info.  Each request is validated; responses are written
    atomically.  Requests run in a small thread pool so that parallel srv.py calls work.
    """

    def __init__(self, qdir: Path, candidate: Path, cfg: dict, workers: int = 8, log=None):
        self.qdir, self.candidate, self.cfg = Path(qdir), Path(candidate).resolve(), cfg
        self.qdir.mkdir(parents=True, exist_ok=True)
        self.stop_evt = threading.Event()
        self.lock = threading.Lock()
        self.active = 0
        self.n_served = 0
        self.workers = max(1, int(workers))
        self.log = log or (lambda **kw: None)
        self.thread = threading.Thread(target=self._loop, name="srv-broker", daemon=True)

    def start(self) -> "Broker":
        self.thread.start()
        return self

    def stop(self, drain_s: float = 5.0) -> None:
        self.stop_evt.set()
        self.thread.join(timeout=drain_s + 5)
        for f in self.qdir.glob("req_*.json"):          # unanswered requests after the deadline
            rid = f.stem[4:]
            _write_atomic(self.qdir / f"resp_{rid}.json", {"rc": 75, "stdout": "",
                                                           "stderr": "srv.py: the run reached its freeze mark\n"})
            f.unlink(missing_ok=True)

    def _loop(self) -> None:
        while not self.stop_evt.is_set():
            for f in sorted(self.qdir.glob("req_*.json")):
                if self.active >= self.workers:
                    break
                work = f.with_suffix(".work")
                try:
                    f.replace(work)
                except OSError:
                    continue
                with self.lock:
                    self.active += 1
                threading.Thread(target=self._serve, args=(work,), daemon=True).start()
            time.sleep(0.3)

    def _serve(self, work: Path) -> None:
        rid = work.stem[4:]
        req = {}
        try:
            req = json.loads(work.read_text(encoding="utf-8"))
            out = self.handle(req)
        except Exception as e:                        # noqa: BLE001 - the agent gets the error text
            out = {"rc": 2, "stdout": "", "stderr": f"srv.py broker: {type(e).__name__}: {e}\n"}
        finally:
            work.unlink(missing_ok=True)
            with self.lock:
                self.active -= 1
                self.n_served += 1
        _write_atomic(self.qdir / f"resp_{rid}.json", out)
        a = req.get("args") or {}
        self.log(op=req.get("op"), server=req.get("server"), rc=out.get("rc"),
                 command=str(a.get("command", ""))[:2000] or None, paths=a.get("paths"), to=a.get("to"))

    def _inside(self, p: str) -> Path:
        target = (self.candidate / p).resolve() if not Path(p).is_absolute() else Path(p).resolve()
        if target != self.candidate and self.candidate not in target.parents:
            raise ValueError(f"path outside the candidate directory: {p}")
        return target

    def handle(self, req: dict) -> dict:
        op = req.get("op")
        if op not in BROKER_OPS:
            raise ValueError(f"operation {op!r} not allowed (allowed: {', '.join(BROKER_OPS)})")
        srv = pick(self.cfg, req.get("server"))
        a = req.get("args") or {}
        if op == "run":
            r = run(srv, str(a.get("command", "")), float(a.get("timeout", 600)), str(a.get("threads", "1")),
                    not a.get("no_jobrun", False), str(a.get("tag", "agent")))
            return {"op": op, "rc": r.returncode, "stdout": r.stdout.decode("utf-8", "replace"),
                    "stderr": r.stderr.decode("utf-8", "replace")}
        if op == "sync":
            base = Path(self.cfg.get("_dir") or self.candidate / "tools")
            parts = {k: str(self._inside(str((base / v).resolve()))) for k, v in self.cfg["local_parts"].items()}
            res = sync(srv, parts)
            body = {k: v for k, v in res.items() if k not in ("manifest_sha256", "manifest")}
            return {"op": op, "rc": 0 if res["ok"] else 1, "stdout": json.dumps(body, indent=1) + "\n", "stderr": ""}
        if op == "fetch":
            dest = self._inside(str(a.get("to", ".")))
            got = fetch(srv, list(a.get("paths") or []), dest)
            return {"op": op, "rc": 0, "stdout": "".join(f + "\n" for f in got), "stderr": ""}
        return {"op": op, "rc": 0, "stdout": json.dumps(info(srv), indent=1) + "\n", "stderr": ""}


# ----------------------------------------------------------------------------- CLI (for the agent)
def load_config(path: Path) -> dict:
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    cfg["_dir"] = str(Path(path).resolve().parent)
    return cfg


def pick(cfg: dict, name: str | None) -> dict:
    name = name or cfg.get("default")
    if name not in cfg["servers"]:
        raise SystemExit(f"unknown server {name!r} (configured: {', '.join(cfg['servers'])})")
    return cfg["servers"][name]


def _emit(out: dict) -> int:
    sys.stdout.write(out.get("stdout", ""))
    sys.stderr.write(out.get("stderr", ""))
    return int(out.get("rc", 1))


def main(argv=None) -> int:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(prog="srv.py", description="Run jobs on the research servers over ssh.")
    ap.add_argument("--config", default=str(here / "servers.json"))
    ap.add_argument("--server", default=None, help="server name (default: the config's default)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run", help="run a shell command on the server (in the conda env, from the repo copy)")
    p.add_argument("--timeout", type=float, default=600)
    p.add_argument("--threads", default="1", help="BLAS threads for the job, or 'inherit'")
    p.add_argument("--no-jobrun", action="store_true", help="skip the slot lock wrapper (quick commands only)")
    p.add_argument("--tag", default="agent")
    p.add_argument("command", nargs=argparse.REMAINDER)
    sub.add_parser("sync", help="push ../ai4r-ies134 and ./tools to the server and verify sha256")
    p = sub.add_parser("fetch", help="copy remote paths (relative to the run root, e.g. out/x) to a local dir")
    p.add_argument("paths", nargs="+")
    p.add_argument("--to", default=".")
    sub.add_parser("info", help="server load, cores, disk, conda env")
    a = ap.parse_args(argv)
    cfg = load_config(Path(a.config))
    broker = os.environ.get("AI4R_SRV_MODE", cfg.get("mode", "direct")) == "broker"
    cmd = " ".join(a.command[1:] if getattr(a, "command", [])[:1] == ["--"] else getattr(a, "command", []))
    if broker:
        qdir = Path(cfg["_dir"]) / cfg.get("broker_dir", "../.srvq")
        args = {"run": {"command": cmd, "timeout": a.timeout if a.cmd == "run" else 0,
                        "threads": getattr(a, "threads", "1"), "no_jobrun": getattr(a, "no_jobrun", False),
                        "tag": getattr(a, "tag", "agent")},
                "fetch": {"paths": getattr(a, "paths", []),
                          "to": os.path.relpath(Path(getattr(a, "to", ".")).resolve(), Path(cfg["_dir"]).parent)},
                }.get(a.cmd, {})
        wait = (a.timeout + SLOT_WAIT_S + 300) if a.cmd == "run" else 1200
        return _emit(broker_request(qdir, {"op": a.cmd, "server": a.server, "args": args}, wait))
    srv = pick(cfg, a.server)
    if a.cmd == "run":
        r = run(srv, cmd, a.timeout, a.threads, not a.no_jobrun, a.tag)
        return _emit({"rc": r.returncode, "stdout": r.stdout.decode("utf-8", "replace"),
                      "stderr": r.stderr.decode("utf-8", "replace")})
    if a.cmd == "sync":
        parts = {k: str((Path(cfg["_dir"]) / v).resolve()) for k, v in cfg["local_parts"].items()}
        res = sync(srv, parts)
        print(json.dumps({k: v for k, v in res.items() if k not in ("manifest_sha256", "manifest")}, indent=1))
        return 0 if res["ok"] else 1
    if a.cmd == "fetch":
        for f in fetch(srv, a.paths, Path(a.to)):
            print(f)
        return 0
    print(json.dumps(info(srv), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
