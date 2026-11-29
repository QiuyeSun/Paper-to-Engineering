"""bwrap wall for agent backends without an OS sandbox of their own (opencode, HTTP backends), Linux only.

    ConfineSpec(workdir, ro_roots, network='none'|'host', ...)     what the wall exposes
    bwrap_argv(spec) -> argv prefix                                 bubblewrap command (ends with '--')
    ConfinedBackend(inner, spec)                                    an AgentBackend whose command runs inside the wall
    probe(spec, checks, network=False) -> paperflow.read.audit.sandbox_probe record under the same wall
    available() -> (ok, detail)                                     Linux with a working bwrap

The wall: every namespace unshared (--unshare-all; --share-net only for network='host', which an HTTP agent needs
to reach its model API), a new session, --die-with-parent; the system directories (/usr, /bin, /sbin, /lib*,
/etc) and the given read roots (interpreter prefix, the agent CLI's installation) read-only; the workdir read-write;
a private /proc and /dev and no /tmp (as in the Codex profile); HOME and TMPDIR inside the workdir.  The parents of
the workdir exist inside the wall only as empty mount points on the wall's root, which is remounted read-only.  Nothing else of the host exists inside: the
home directory, the repository, the literature pack, the sealed store and the run's other zones are not mounted.

Network: with network='host' the agent's shell commands share the host network (bwrap cannot split the agent
process from its commands), so such a session is recorded with network_confined false; qualify_linux.py reports
it.  Codex on Linux keeps its own command sandbox inside this wall (outer wall plus inner profile).

Environment (CONF-5): the wall passes an allow-list, never the harness environment.  Inside the wall exist only
HOME/TMPDIR/TMPPREFIX (in the workdir), the host variables named in spec.pass_env (locale, terminal), spec.env (the
agent's PATH and interpreter pin), the names in spec.keep_env (the agent's own key variable), CODEX_HOME when
spec.codex_home is set, and what the inner backend's own command adds (its permission and routing variables; the
adapters' run mark).  Every other host variable is removed twice: from the environment the wall is started with
(ConfinedBackend.env_remove) and with `--unsetenv NAME` in the bwrap argv (names only; no value of a variable ever
appears in the argv).  The probe records, by name only, which KEY/TOKEN/SECRET/PASSWORD variables are visible.

Codex on Linux: the wall mounts no host directory but the workdir and the read roots, so Codex needs a harness-only
Codex home ($AI4R_S9_CODEX_HOME: auth.json, and where Codex writes its rollouts; outside the run, the repository and
the sealed store).  It is bound read-write at its own path and exported as CODEX_HOME inside the wall; the rollout
audit reads the rollouts from there (ConfinedBackend.rollout_file).  Without it a Linux Codex session is refused.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Mapping, Optional

SYSTEM_RO = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/etc", "/opt/conda")
BWRAP_CANDIDATES = ("/usr/bin/bwrap", "/usr/local/bin/bwrap")
CONFINE_VERSION = "ai4r-s9-confine/1"
PASS_ENV = ("LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE", "LC_MESSAGES", "TERM", "TZ", "NO_COLOR")
ALWAYS_KEEP = ("AI4R_AGENT_RUN_MARK", "AI4R_SRV_MODE")     # providers.adapters' run mark and server route
SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSW|CREDENTIAL", re.I)
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
CODEX_HOME_ENV = "AI4R_S9_CODEX_HOME"


def codex_home_for_wall() -> Optional[Path]:
    """$AI4R_S9_CODEX_HOME (a harness-only Codex home for Codex inside the Linux wall) or None."""
    v = os.environ.get(CODEX_HOME_ENV)
    return Path(v).expanduser() if v else None


def secret_like(names) -> list:
    """The variable names among `names` that look like credentials (KEY, TOKEN, SECRET, PASSW, CREDENTIAL)."""
    return sorted(n for n in names if SECRET_NAME.search(str(n)) and _ENV_NAME.match(str(n)))


def bwrap_path() -> Optional[str]:
    w = shutil.which("bwrap")
    if w:
        return w
    for c in BWRAP_CANDIDATES:
        if os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def bwrap_version(path: Optional[str] = None) -> Optional[str]:
    p = path or bwrap_path()
    if not p:
        return None
    try:
        r = subprocess.run([p, "--version"], capture_output=True, text=True, timeout=10)
        return (r.stdout or r.stderr).strip() or None
    except (OSError, subprocess.TimeoutExpired):
        return None


@dataclass
class ConfineSpec:
    workdir: Path
    ro_roots: list = field(default_factory=list)       # extra read-only roots (interpreter prefix, agent CLI install)
    rw_roots: list = field(default_factory=list)       # extra read-write roots (normally none)
    network: str = "none"                              # 'none' | 'host'
    system_ro: tuple = SYSTEM_RO
    home_in_work: str = ".agent_home"
    env: dict = field(default_factory=dict)            # --setenv pairs (besides HOME, TMPDIR)
    bwrap: Optional[str] = None
    pass_env: tuple = PASS_ENV                         # host variables copied in when set (names; no secrets)
    keep_env: tuple = ()                               # further names kept from the start environment (agent key)
    codex_home: Optional[str] = None                   # Codex inside the wall: harness-only CODEX_HOME (bound rw)

    def to_json(self) -> dict:
        return {"workdir": str(self.workdir), "ro_roots": [str(x) for x in self.ro_roots],
                "rw_roots": [str(x) for x in self.rw_roots], "network": self.network,
                "system_ro": list(self.system_ro), "home": f"<workdir>/{self.home_in_work}",
                "env_names": sorted(self.env), "pass_env": list(self.pass_env), "keep_env": list(self.keep_env),
                "codex_home": str(self.codex_home) if self.codex_home else None}


def fixed_env(spec: ConfineSpec) -> dict:
    """The variables the wall sets itself (--setenv): spec.env, CODEX_HOME, then HOME, TMPDIR, TMPPREFIX."""
    work = str(Path(spec.workdir).resolve())
    out = {str(k): str(v) for k, v in spec.env.items()}
    if spec.codex_home:
        out["CODEX_HOME"] = str(spec.codex_home)
    out.update({"HOME": f"{work}/{spec.home_in_work}", "TMPDIR": f"{work}/.tmp", "TMPPREFIX": f"{work}/.tmp/zsh"})
    return out


def allowed_names(spec: ConfineSpec, extra: Optional[Mapping] = None) -> set:
    """Names that may exist inside the wall: pass_env, keep_env, the fixed variables, the adapters' run mark and
    server route, and `extra` (the inner backend command's own variables)."""
    return (set(spec.pass_env) | set(spec.keep_env) | set(fixed_env(spec)) | set(ALWAYS_KEEP)
            | {str(k) for k in (extra or {})})


def removed_names(spec: ConfineSpec, extra: Optional[Mapping] = None, host_env: Optional[Mapping] = None) -> list:
    """Host variables (names) that must not reach the wall."""
    host = os.environ if host_env is None else host_env
    keep = allowed_names(spec, extra)
    return sorted(k for k in host if k not in keep)


def bwrap_argv(spec: ConfineSpec, *, check_paths: bool = True, extra_env: Optional[Mapping] = None,
               host_env: Optional[Mapping] = None) -> list:
    """The bwrap argv prefix for spec (the confined command follows).  check_paths False keeps every listed root
    (tests on hosts without them).  extra_env: the inner command's own variables (their names are kept; their values
    come from the environment the wall is started with, never from the argv).  host_env: the environment whose other
    names are unset (default os.environ)."""
    if spec.network not in ("none", "host"):
        raise ValueError(f"network {spec.network!r} (none|host)")
    work = str(Path(spec.workdir).resolve())
    exe = spec.bwrap or bwrap_path() or "bwrap"
    argv = [exe, "--die-with-parent", "--new-session", "--unshare-all"]
    if spec.network == "host":
        argv.append("--share-net")
    seen = set()
    for r in list(spec.system_ro) + [str(x) for x in spec.ro_roots]:
        r = str(r)
        if r in seen or (check_paths and not os.path.exists(r)):
            continue
        seen.add(r)
        argv += ["--ro-bind", r, r]
    argv += ["--proc", "/proc", "--dev", "/dev"]          # no /tmp at all (as in the Codex profile): TMPDIR is in work/
    rw = [str(x) for x in spec.rw_roots]
    if spec.codex_home and str(spec.codex_home) not in rw:
        rw.append(str(spec.codex_home))
    for r in rw:
        if check_paths and not os.path.exists(r):
            continue
        argv += ["--bind", r, r]
    argv += ["--bind", work, work, "--chdir", work]
    # CONF-5: an allow-list environment (names only in the argv; see the module docstring)
    for k in removed_names(spec, extra_env, host_env):
        argv += ["--unsetenv", k]
    for k, v in sorted(fixed_env(spec).items()):
        argv += ["--setenv", k, v]
    # the wall's own root (a tmpfs holding the mount points, e.g. the parents of the workdir) becomes read-only, so
    # nothing but the bound workdir can be written; bind mounts keep their own flags
    argv += ["--remount-ro", "/", "--"]
    return argv


def prepare(spec: ConfineSpec) -> None:
    """Create the in-work HOME and TMPDIR the wall points at."""
    w = Path(spec.workdir)
    (w / spec.home_in_work).mkdir(exist_ok=True)
    (w / ".tmp").mkdir(exist_ok=True)


def available() -> tuple:
    """(ok, detail): Linux with a bwrap that can run `true` with every namespace unshared."""
    if not sys.platform.startswith("linux"):
        return False, f"bwrap wall needs Linux (platform {sys.platform})"
    p = bwrap_path()
    if not p:
        return False, "bwrap not found"
    try:
        r = subprocess.run([p, "--die-with-parent", "--unshare-all", "--ro-bind", "/", "/", "--", "true"],
                           capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"bwrap could not run: {e}"
    if r.returncode != 0:
        return False, f"bwrap smoke test failed: {(r.stderr or r.stdout).strip()[:200]}"
    return True, f"{p} ({bwrap_version(p)})"


def install_roots(exe: str) -> list:
    """Read-only roots an agent CLI needs: the directory of its resolved executable and that directory's parent
    (a prefix such as ~/.opencode or a node installation)."""
    w = shutil.which(exe) or exe
    if not os.path.exists(w):
        return []
    real = Path(os.path.realpath(w))
    return [str(real.parent), str(real.parent.parent)] if real.parent.parent != Path("/") else [str(real.parent)]


def _backend_base():
    from providers.adapters import AgentBackend
    return AgentBackend


def ConfinedBackend(inner, spec_for):
    """An AgentBackend that runs `inner`'s command inside the bwrap wall.  spec_for: a ConfineSpec or a callable
    task -> ConfineSpec.  The result keeps inner's name, parser and availability (plus bwrap's)."""
    Base = _backend_base()

    class _Confined(Base):
        name = inner.name
        exe = inner.exe
        confined = True

        def __init__(self):
            super().__init__(inner.registry)
            self.inner = inner
            self._removed: tuple = ()
            self._codex_home = None if callable(spec_for) else getattr(spec_for, "codex_home", None)

        @property
        def env_remove(self):
            """CONF-5: every host variable outside the wall's allow-list is dropped from the environment the wall
            is started with (computed by command(), which providers.adapters calls first), plus the inner
            backend's own removals."""
            return tuple(dict.fromkeys(tuple(getattr(inner, "env_remove", ()) or ()) + self._removed))

        def spec(self, task) -> ConfineSpec:
            sp = spec_for(task) if callable(spec_for) else spec_for
            keys = key_names(inner, task)
            if keys and not set(keys) <= set(sp.keep_env):
                sp = _replace(sp, keep_env=tuple(dict.fromkeys(tuple(sp.keep_env) + tuple(keys))))
            self._codex_home = sp.codex_home
            return sp

        def available(self):
            ok, why = inner.available()
            if not ok:
                return ok, why
            b_ok, b_why = available()
            return (b_ok, f"{why}; {b_why}") if b_ok else (False, b_why)

        def command(self, task):
            argv, env, stdin = inner.command(task)
            sp = self.spec(task)
            prepare(sp)
            extra = dict(env or {})
            extra.update((getattr(task, "extra", None) or {}).get("env") or {})
            self._removed = tuple(removed_names(sp, extra))
            return bwrap_argv(sp, extra_env=extra) + list(argv), env, stdin

        def parse(self, task, stdout, stderr):
            return inner.parse(task, stdout, stderr)

        def sandbox_argv(self, task):
            """The wall, and inside it the inner backend's own sandbox when it has one (Codex: outer bwrap wall
            plus the inner permission profile), for probes."""
            sp = self.spec(task)
            prepare(sp)
            inner_sb = getattr(inner, "sandbox_argv", None)
            extra = dict((getattr(task, "extra", None) or {}).get("env") or {})
            return bwrap_argv(sp, extra_env=extra) + (list(inner_sb(task)) if inner_sb else [])

        def rollout_file(self, sid):
            """The rollout of a session; Codex inside the wall writes it under the harness-only CODEX_HOME."""
            f = getattr(inner, "rollout_file", None)
            if not f:
                return None
            if self._codex_home:
                return f(sid, codex_home=Path(self._codex_home))
            return f(sid)

    return _Confined()


def _replace(spec: ConfineSpec, **kw) -> ConfineSpec:
    import dataclasses
    return dataclasses.replace(spec, **kw)


def key_names(inner, task) -> list:
    """The agent's own key variable names (providers.registry key_env of the task's provider; task.extra
    'key_env'), kept inside the wall when set; [] when unknown."""
    out = []
    extra = getattr(task, "extra", None) or {}
    prov = extra.get("opencode_provider") or getattr(task, "provider", None)
    try:
        reg = getattr(inner, "reg", None) or getattr(inner, "registry", None)
        if reg is not None and prov:
            out += [str(x) for x in (reg.provider(prov).get("key_env") or [])]
    except Exception:  # noqa: BLE001 - an unknown provider has no key variable to keep
        pass
    out += [str(x) for x in extra.get("key_env") or []]
    return list(dict.fromkeys(x for x in out if _ENV_NAME.match(x)))


class _ProbeShim:
    def __init__(self, spec: ConfineSpec):
        self.spec = spec

    def sandbox_argv(self, task):
        prepare(self.spec)
        return bwrap_argv(self.spec, extra_env=(getattr(task, "extra", None) or {}).get("env") or {})


def probe(spec: ConfineSpec, checks: dict, *, network: bool = False, env: Optional[dict] = None) -> dict:
    """paperflow.read.audit.sandbox_probe with the bwrap wall as the sandbox (expects the wall's network setting)."""
    from paperflow.read.audit import sandbox_probe
    task = SimpleNamespace(workdir=Path(spec.workdir), network=network, extra={"env": dict(env or {})})
    rec = sandbox_probe(_ProbeShim(spec), task, checks)
    rec["wall"] = spec.to_json()
    rec["confine"] = CONFINE_VERSION
    return rec
