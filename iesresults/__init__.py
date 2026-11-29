"""iesresults: IES-Results v1, one engine-agnostic result package per run (topology, inputs and results in separate
tidy tables; CSV plus an optional Excel view), with adapters from iescore solves and sweeps and from legacy Octave
workspaces, a reader and a validator.  See iesresults/README.md.

The writer, reader, validator and xlsx writer use the standard library only; the adapters import iescore / numpy /
scipy lazily.
"""
__version__ = "0.1.0"

from .spec import SCHEMA_ID, SCHEMA_NAME, SCHEMA_VERSION  # noqa: E402,F401
from .reader import MissingQuantity, Package, PackageReadError, read_package  # noqa: E402,F401
from .validate import validate_package  # noqa: E402,F401
from .writer import PackageError, PackageWriter, fmt_value  # noqa: E402,F401
