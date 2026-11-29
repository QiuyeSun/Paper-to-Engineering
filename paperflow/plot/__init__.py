"""Step 4 of the paper pipeline: draw a paper's figures in the paper's STYLE from OUR results only.

    spec.py       figure-spec validator (schema/figspec.v1.schema.json): structure, NO numeric data, semantics
    mapping.py    concept -> IES-Results quantity mapping (mapping/concepts.v1.json) and declared unit conversions
                  (mapping/units.v1.json), checked against the iesresults dictionary
    bind.py       spec + IES-Results packages -> the values to draw (via iesresults.reader), every query recorded,
                  MissingQuantity when the package lacks anything the figure needs
    templates.py  matplotlib (Agg) templates for every chart type; style.py the fixed house style and byte-stable saving
    render.py     render (all-or-nothing, PDF / PNG / SVG + <figure>.provenance.json) and check (PASS / PARTIAL / FAIL)
    extract.py    step 4a: an agent (Codex via providers, model auto) writes figure specs from a paper's figure images,
                  captions and mentions in a sandbox; checks, audit, render and re-render of the examples
                  (python -m paperflow.plot.extract; not part of the code hash recorded in the sidecars)

CLI: python -m paperflow.plot {validate-spec,render,check,list-concepts} --help
No number from a paper (text, table or figure) can enter a plot: specs carry none (validator), and the templates only
draw what the binder read from IES-Results packages.
"""
__version__ = "0.2.0"

from .errors import (BindingError, MissingQuantity, PackageProblem, RenderError, EXIT_CHECK_FAILED,  # noqa: E402,F401
                     EXIT_MISSING, EXIT_OK, EXIT_PACKAGE, EXIT_PARTIAL, EXIT_RENDER, EXIT_SPEC)
from .mapping import ConceptRefused, Mapping, MappingError, check_against_dictionary, default_mapping  # noqa: E402,F401
from .spec import SpecError, load_spec, scan_drawn_text, scan_text, validate_spec  # noqa: E402,F401


def render(*args, **kw):
    """See :func:`paperflow.plot.render.render` (imports matplotlib lazily)."""
    from .render import render as _render
    return _render(*args, **kw)


def check(*args, **kw):
    """See :func:`paperflow.plot.render.check`."""
    from .render import check as _check
    return _check(*args, **kw)


def list_concepts(mapping=None):
    return (mapping or default_mapping()).listing()
