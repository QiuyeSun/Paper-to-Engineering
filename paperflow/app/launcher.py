"""`ai4r-ui --root DIR [--repo CHECKOUT] [--port 8501] [--no-worker]`: start the worker and the Streamlit interface.

The worker runs in the background as `python -m paperflow.app.worker --root DIR` (stopped again when the interface
exits); the interface is `streamlit run paperflow/app/ui.py`.  DIR must be outside the repository checkout.
"""
from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
from pathlib import Path

from .paths import Root, RootError, find_repo


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ai4r-ui", description="AI4R-IES134 论文复现平台（网页界面）")
    ap.add_argument("--root", required=True, help="任务目录（仓库之外）：上传、任务记录、运行目录都在这里")
    ap.add_argument("--repo", default=None, help="代码仓库 checkout（默认 $AI4R_REPO 或本包所在的 checkout）")
    ap.add_argument("--port", type=int, default=8501)
    ap.add_argument("--address", default="localhost", help="监听地址（默认只在本机；局域网访问用 0.0.0.0，注意没有登录）")
    ap.add_argument("--no-worker", action="store_true", help="不启动工作进程（已在别处运行）")
    a = ap.parse_args(argv)
    try:
        repo = find_repo(a.repo)
        root = Root(a.root, repo)
    except RootError as e:
        print(f"ai4r-ui: {e}", file=sys.stderr)
        return 2
    try:
        import streamlit  # noqa: F401
    except ImportError:
        print("ai4r-ui: streamlit is not installed: pip install '.[ui]'", file=sys.stderr)
        return 2
    env = dict(os.environ, AI4R_UI_ROOT=str(root.path), AI4R_REPO=str(repo))
    worker = None
    if not a.no_worker:
        log = open(root.path / "worker.log", "ab")
        worker = subprocess.Popen([sys.executable, "-m", "paperflow.app.worker", "--root", str(root.path),
                                   "--repo", str(repo)], env=env, stdout=log, stderr=subprocess.STDOUT)
        print(f"worker pid {worker.pid} (log {root.path / 'worker.log'})", flush=True)
    ui = Path(__file__).resolve().parent / "ui.py"
    cmd = [sys.executable, "-m", "streamlit", "run", str(ui), "--server.port", str(a.port), "--server.address",
           a.address, "--server.headless", "true", "--browser.gatherUsageStats", "false",
           "--client.toolbarMode", "minimal",
           "--", "--root", str(root.path), "--repo", str(repo)]
    print(f"open http://{a.address}:{a.port}", flush=True)
    ui_proc = subprocess.Popen(cmd, env=env)

    def stop(*_):                                   # SIGTERM / SIGHUP: stop both children, then exit
        raise KeyboardInterrupt
    for sig in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, sig):
            signal.signal(getattr(signal, sig), stop)
    try:
        return ui_proc.wait()
    except KeyboardInterrupt:
        return 0
    finally:
        for proc in (ui_proc, worker):
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
