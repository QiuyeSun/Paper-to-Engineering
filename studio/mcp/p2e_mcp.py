"""Launcher: python studio/mcp/p2e_mcp.py [options]  (works from any working directory).

Running a file inside studio/mcp puts that directory first on sys.path; it is removed here so that the official
``mcp`` SDK, not this package, is imported, and the repository root is added so ``studio.mcp`` resolves.
"""
import sys
from pathlib import Path

_here = Path(__file__).resolve().parent
sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != _here]
sys.path.insert(0, str(_here.parents[1]))
sys.dont_write_bytecode = True

from studio.mcp.server import main  # noqa: E402

if __name__ == "__main__":
    main()
