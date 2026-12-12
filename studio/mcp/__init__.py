"""Paper-to-Engineering MCP server: platform capabilities for large-model agents under a domain-aware contract.

Every tool returns an envelope {result, units, provenance, evidence, applicability, verification}; see
docs/design/MCP_SERVER_20261124.md.  The package only reads the data root and writes nothing.

Run (from the repository root):
    studio/mcp/.venv/bin/python studio/mcp/p2e_mcp.py                     # stdio
    studio/mcp/.venv/bin/python studio/mcp/p2e_mcp.py --transport http    # streamable HTTP on 127.0.0.1:8765
Distributed as the p2e-mcp bundle (studio/mcp/tools/build_mcp_bundle.py): `p2e-mcp` / `python -m p2e_mcp`.
"""
__version__ = "0.4.2"
# 0.4.2 (2026-12-12): method library without a paper withdrawn by its publisher.
# 0.4.1 (2026-12-03): Windows fixes (numpy/scipy preload, UTF-8 child I/O), README for domestic agents.

import os as _os
# 0.4.0 renamed the service ai4r-mcp -> p2e-mcp; the old AI4R_* variable names keep working.
for _k in ("DATA_ROOT", "METHOD_PACKAGES", "EXEC_PYTHON", "MCP_TRANSPORT", "MCP_HOST", "MCP_PORT"):
    if "P2E_" + _k not in _os.environ and "AI4R_" + _k in _os.environ:
        _os.environ["P2E_" + _k] = _os.environ["AI4R_" + _k]
CONTRACT = "p2e-domain-contract/1"
