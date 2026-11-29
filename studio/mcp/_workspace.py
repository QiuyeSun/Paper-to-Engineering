"""Development-checkout defaults (this file is NOT part of the p2e-mcp distribution; tools/build_mcp_bundle.py
leaves it out).  In this workspace the data root is the batch-output mirror next to the repository and the method
packages sit beside it; the distributed package resolves its own bundled data/ and method_packages/ instead
(paths.data_root, execution.method_packages_dir)."""
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2].parent
DATA_ROOT = WORKSPACE / "batch_runs"
METHOD_PACKAGES = WORKSPACE / "method_packages_20261124"
