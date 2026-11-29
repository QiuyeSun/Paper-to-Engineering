"""The method API module the ports build their Problems with.

Staged into a kit (kit.stage_kit(..., extra_packages={'ai4r_problems': <this directory>})) the ports run next to
`ai4r_method_api`; in the repository they use paperflow.repro.api.  The job driver makes both names one module, and
the repository tests alias them the same way, so a Problem built here is always an instance of the driver's
api.Problem.
"""
from __future__ import annotations

try:
    import ai4r_method_api as api  # noqa: F401  (staged kit: sandbox work dir or evaluation dir)
except ImportError:  # repository
    from paperflow.repro import api  # noqa: F401

__all__ = ["api"]
