"""The result package of one uploaded reproduction job (下载我的复现结果), built on request.

The code of a reproduction lives only on the compute server, so this reuses tools/build_packages.py: the stdlib
packer runs there over ssh against the job's own compute root (config compute.root / compute.sealed, so a test
root packs from its own tree), the zip comes back with scp, its sha256 is checked and every entry re-scanned
locally.  The zip is kept under uploads/<job>/package/ and served only through that job's id: it never enters the
public package store (<root>/packages), so a visitor's run stays out of the public library.

State in job.json: package = {state: building|ready|failed, built, bytes, files, error}.
"""
from __future__ import annotations

import threading
from pathlib import Path

try:
    from . import common
except ImportError:  # run as a top-level module (server.py fallback)
    import common  # type: ignore

_LOCK = threading.Lock()
_BUSY = set()


def _bp():
    import importlib.util
    import sys
    if "p2e_build_packages" in sys.modules:
        return sys.modules["p2e_build_packages"]
    spec = importlib.util.spec_from_file_location("p2e_build_packages", Path(__file__).parent / "tools" / "build_packages.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["p2e_build_packages"] = mod
    spec.loader.exec_module(mod)
    return mod


def zip_path(root: Path, jid: str, key: str) -> Path:
    return Path(root) / "uploads" / jid / "package" / "papers" / f"{key}.zip"


def _host_entry(cfg):
    cc = cfg["compute"]
    root = str(cc.get("root") or "~/ai4r-batch").rstrip("/")
    rel = root[2:] if root.startswith("~/") else root          # relative to the remote home, or absolute
    sealed = str(cc.get("sealed") or "").rstrip("/")
    if sealed:
        sealed_fmt = (sealed[2:] if sealed.startswith("~/") else sealed) + "/{key}/src_supplied"
    else:
        sealed_fmt = (rel.rsplit("/", 1)[0] + "/" if "/" in rel else "") + "ai4r-batch-sealed/{key}/src_supplied"
    py = cc.get("python") or "python3"
    return {"python": py, "papers": f"{rel}/papers", "stdcases": f"{rel}/kit/stdcases", "sealed": sealed_fmt}


def can_build(cfg, job, final):
    if (cfg.get("compute") or {}).get("mode") != "ssh":
        return "只有在计算服务器上运行的任务可以打包下载"
    if not job.get("key"):
        return "任务尚未登记论文"
    if final not in ("reproduced", "partial", "failed"):
        return "复现完成后才能打包下载"
    return None


def start(root: Path, cfg, jid: str, job: dict, extra_secrets=()):
    """Start building in a background thread (no-op when one is already running for this job)."""
    key = job["key"]
    with _LOCK:
        if jid in _BUSY:
            return False
        _BUSY.add(jid)
    _set(root, jid, {"state": "building", "built": None, "error": None})
    threading.Thread(target=_build, args=(Path(root), cfg, jid, key, tuple(s for s in extra_secrets if s)), daemon=True).start()
    return True


def _set(root, jid, pkg):
    p = Path(root) / "uploads" / jid / "job.json"
    j = common.jload(p) or {}
    j["package"] = dict(j.get("package") or {}, **pkg)
    common.jdump(p, j)


def _build(root: Path, cfg, jid, key, extra_secrets):
    try:
        bp = _bp()
        host = cfg["compute"]["host"]
        bp.HOSTS[host] = _host_entry(cfg)
        out = Path(root) / "uploads" / jid / "package"
        out.mkdir(parents=True, exist_ok=True)
        lic = (common.REPO / "LICENSE").read_text(encoding="utf-8")
        secrets = list(bp.config_secrets()) + list(extra_secrets)
        res = bp.build_paper_remote(Path(root), out, key, host, True, secrets, lic)
        _set(root, jid, {"state": "ready", "built": common.now(), "bytes": res.get("bytes"), "files": res.get("files"), "error": None})
    except Exception as e:  # noqa: BLE001 - reported to the job page
        msg = str(e)
        for s in extra_secrets:
            msg = msg.replace(s, "***")
        _set(root, jid, {"state": "failed", "error": msg[:300]})
    finally:
        with _LOCK:
            _BUSY.discard(jid)
