"""Deterministic stand-in for an agent CLI (used by the mock backend and the unit tests; no network).

Reads {"prompt": str, "script": [action, ...]} as JSON on stdin, runs in the current directory (the task's
workdir) and prints Codex-like JSONL events on stdout.  Actions:
  {"write": "notes.txt", "text": "..."}          write a file relative to the workdir
  {"write_abs": "/abs/path", "text": "..."}      write anywhere (to test the harness's write-scope check)
  {"append": "log.txt", "text": "..."}
  {"run": ["cmd", "arg"]}                        run a command (output discarded; exit code reported)
  {"sleep": 1.5}
  {"usage": {"input_tokens": 10, "output_tokens": 2}}   emit a turn.completed event
  {"say": "final message"}
  {"stderr": "text"}                              write to stderr
  {"error_event": "text"}                         emit a turn.failed event (e.g. a usage-limit message)
  {"exit": 3}
"""
import json
import subprocess
import sys
import time
from pathlib import Path


def emit(ev):
    print(json.dumps(ev), flush=True)


def main() -> int:
    job = json.loads(sys.stdin.read() or "{}")
    emit({"type": "thread.started", "thread_id": "mock-0000"})
    for a in job.get("script", []):
        if "write" in a or "write_abs" in a or "append" in a:
            p = Path(a.get("write") or a.get("write_abs") or a.get("append"))
            p.parent.mkdir(parents=True, exist_ok=True)
            # newline="": the text as given on every platform (text mode wrote CRLF on Windows, so a written card's
            # sha256 differed from the same card written on Linux or macOS)
            with open(p, "a" if "append" in a else "w", encoding="utf-8", newline="") as f:
                f.write(a.get("text", ""))
            emit({"type": "item.completed", "item": {"type": "file_change", "changes": [{"path": str(p)}]}})
        elif "run" in a:
            rc = subprocess.run(a["run"], capture_output=True).returncode
            emit({"type": "item.completed", "item": {"type": "command_execution", "exit_code": rc}})
        elif "sleep" in a:
            time.sleep(float(a["sleep"]))
        elif "usage" in a:
            emit({"type": "turn.completed", "usage": a["usage"]})
        elif "say" in a:
            emit({"type": "agent_message", "text": a["say"]})
        elif "stderr" in a:
            print(a["stderr"], file=sys.stderr, flush=True)
        elif "error_event" in a:
            emit({"type": "turn.failed", "error": {"message": a["error_event"]}})
        elif "exit" in a:
            return int(a["exit"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
