"""Errors of paperflow.plot and their CLI exit statuses.

    0  success
    1  check: the figure no longer matches its package / spec / mapping / code (see the report)
    2  invalid figure spec, CLI usage, or a spec that does not determine what to read from this package (ambiguous step)
    3  MissingQuantity: the package lacks a quantity, element, step or package the figure needs (nothing is drawn)
    4  PackageProblem: the package is unreadable, a file differs from its package.json hash, or a unit conflicts
    5  RenderError: the data cannot be drawn as specified (e.g. a non-positive value on a logarithmic axis, a layout
       that collapses, text no installed font can draw)
    6  check: nothing failed, but not everything could be verified (e.g. the image: the byte re-render was skipped and
       no tolerant comparison was possible; or the data digest: the code changed since rendering)
"""
from __future__ import annotations

from iesresults.reader import MissingQuantity as _IRMissingQuantity

EXIT_OK, EXIT_CHECK_FAILED, EXIT_SPEC, EXIT_MISSING, EXIT_PACKAGE, EXIT_RENDER, EXIT_PARTIAL = 0, 1, 2, 3, 4, 5, 6


class MissingQuantity(_IRMissingQuantity):
    """A quantity / element / step / package the figure needs is absent: never draw an empty or partial plot.
    (A subclass of iesresults.reader.MissingQuantity.)"""


class BindingError(ValueError):
    """The spec is valid but does not determine what to read from this package (e.g. several steps, none chosen)."""


class PackageProblem(ValueError):
    """The package is unreadable, changed after packaging (sha256), or contradicts the mapping's units."""


class RenderError(ValueError):
    """The bound data cannot be drawn as the spec asks (e.g. non-positive values on a log axis)."""
