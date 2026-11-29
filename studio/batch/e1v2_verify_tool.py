"""E1-v2, condition U-v2: the independent IES134 checker as a documented tool the single-session agent may call.

Installed read-only in the experiment root (ROOT/code/tools/verify_ies134.py) and symlinked into the agent's
workspace as ``ies134/verify_ies134.py``.  It runs exactly the check of the S-v2 acceptance gate
(ies134_gate.gate_workspace, same checker copy ROOT/code/e1mcp, same read-only kit ROOT/kit/ies134) on the agent's
current ``ies134/solution_base.json`` + ``ies134/ies134_results.json`` and prints the same per-check table that the
gate writes to GATE_FEEDBACK.md (verdict, residual, tolerance, unit, worst element; no reference values).  It changes
no file of the agent except appending one line per call to ``.verify_ies134_calls.jsonl`` (call log).

    python ies134/verify_ies134.py [IES134_DIR]      # default: the folder holding the symlink (ies134/)
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True        # the code folder is read-only

import datetime as dt  # noqa: E402
import json  # noqa: E402
from pathlib import Path  # noqa: E402

CODE = Path(__file__).resolve().parents[1]          # ROOT/code (the symlink resolves to ROOT/code/tools/...)
ROOT = CODE.parent
KIT = ROOT / "kit" / "ies134"
sys.path.insert(0, str(CODE))
import ies134_gate as G  # noqa: E402

VERIFIER_PKG = "e1mcp"


def tool_text(g: dict) -> str:
    """The gate's feedback text (feedback_md) with a tool header instead of the 'attempt i of n' header."""
    body = G.feedback_md(g, 1, 2).splitlines()
    # feedback_md: [header, "", intro paragraph, "", ...rest]
    assert body[0].startswith("# IES134 acceptance gate") and body[1] == "" and body[3] == "", "feedback format"
    v = g.get("verdict")
    head = [f"# Independent IES134 check -- verdict `{v}` ({G.VERDICT_ZH.get(v, v)})", "",
            "Checked: `solution_base.json` (state of the ORIGINAL IES134 `base` condition) against the IES134 network "
            "equations, with `ies134_results.json`. `pass` means every check of every carrier the method is "
            "responsible for ran and passed and the results file is complete.", ""]
    return "\n".join(head + body[4:]) + "\n"


def main(argv):
    ies = Path(argv[1]).expanduser().absolute() if len(argv) > 1 else Path(sys.argv[0]).absolute().parent
    try:
        V = G.load_verifier(VERIFIER_PKG)
        g = G.gate_workspace(ies, KIT, "base", verifier=V)
    except Exception as e:  # noqa: BLE001
        g = {"verdict": "gate_error", "accepted": False, "problems_zh": [f"核验器异常：{type(e).__name__}: {e}"]}
    print(tool_text(g), end="")
    try:
        with open(ies / ".verify_ies134_calls.jsonl", "a") as fh:
            fh.write(json.dumps({"t": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                                 "verdict": g.get("verdict"), "solution_sha256": g.get("solution_sha256")}) + "\n")
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
