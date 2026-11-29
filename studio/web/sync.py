"""Mirror the safe result files of every paper from the compute server into the local batch root.

    python studio/web/sync.py --root BATCH_ROOT [--config studio/web/config.json] [--loop 60] [--dry-run]

Only these files leave the server (see common.PAPER_INCLUDES):
  papers/*/status.json, papers/*/summary.json, papers/*/rounds/*/{figures/**, score.json, REPORT.md, ASSUMPTIONS.md},
  papers/*/ies134/{figures/**, *.md, ies134_results.json}, papers/*/src/meta.json, papers/*/notes/{*.md,*.png}, manifest.json
Never: papers/*/src (paper text), work/ (blind copy), ies134/paper, ies134/kit, codex logs and prompts, the sealed dir.
Writes BATCH_ROOT/sync_state.json, which the web server shows as "last sync".
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
try:
    from . import common  # type: ignore
except ImportError:
    import common  # type: ignore


def build_cmd(cfg, root: Path, dry=False, host=None):
    host = host or cfg["compute"]["host"]
    rroot = cfg["compute"]["root"].rstrip("/")
    cmd = ["rsync", "-a", "--prune-empty-dirs", "--itemize-changes", "--timeout=120", *common.RSYNC_SAFE,
           "-e", "ssh -o BatchMode=yes -o ConnectTimeout=15"]
    if dry:
        cmd.append("--dry-run")
    cmd += common.rsync_filter_args("papers/*")
    cmd += [f"{host}:{rroot}/", str(root) + "/"]
    return cmd


def sync_once(cfg, root: Path, dry=False, host=None):
    root.mkdir(parents=True, exist_ok=True)
    cmd = build_cmd(cfg, root, dry, host)
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800)
        rc, out, err = p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        rc, out, err = 124, "", "timeout"
    except FileNotFoundError as e:  # rsync or ssh not installed (e.g. Windows without WSL)
        rc, out, err = 127, "", f"rsync/ssh not found: {e}"
    changed = [l for l in out.splitlines() if l and not l.startswith("cd")]
    state = {"last_sync": common.now(), "ok": rc == 0, "rc": rc, "changed": len(changed),
             "seconds": round(time.time() - t0, 1), "host": host or cfg["compute"]["host"],
             "error": None if rc == 0 else err.strip()[-400:]}
    if not dry:
        common.jdump(root / "sync_state.json", state)
    return state


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True, help="local batch root (mirror)")
    ap.add_argument("--config", default=None)
    ap.add_argument("--host", default=None, help="override compute.host")
    ap.add_argument("--loop", type=int, default=0, help="repeat every N seconds")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--print-cmd", action="store_true", help="only print the rsync command")
    a = ap.parse_args()
    cfg = common.load_config(a.config)
    root = Path(a.root).expanduser().resolve()
    if a.print_cmd:
        print(" ".join(build_cmd(cfg, root, a.dry_run, a.host)))
        return
    while True:
        try:
            st = sync_once(cfg, root, a.dry_run, a.host)
        except Exception as e:  # noqa: BLE001  keep --loop alive through one bad cycle
            st = {"last_sync": common.now(), "ok": False, "rc": 1, "changed": 0, "seconds": 0, "error": f"{type(e).__name__}: {e}"}
            if not a.dry_run:
                try:
                    common.jdump(root / "sync_state.json", st)
                except Exception:  # noqa: BLE001
                    pass
        print(f"[{st['last_sync']}] sync {'ok' if st['ok'] else 'FAILED'}: {st['changed']} changes in {st['seconds']} s"
              + (f" – {st['error']}" if st["error"] else ""), flush=True)
        if a.loop <= 0:
            sys.exit(0 if st["ok"] else 1)
        time.sleep(a.loop)


if __name__ == "__main__":
    main()
