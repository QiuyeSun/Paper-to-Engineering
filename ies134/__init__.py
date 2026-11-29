"""ies134: minimal command-line entry for the AI4R-IES134 pipeline.

    python -m ies134 doctor                       # check Octave, MATPOWER, Python deps, dirs
    python -m ies134 run-legacy --abc 1 --out R   # run the unmodified legacy Demo in Octave
    python -m ies134 evaluate --run R             # clean-room residuals (ies134eval)
    python -m ies134 report --run R               # figures/tables/CSVs (ies134post, or CSV only)

The package only orchestrates existing pieces: the Octave runner
(adapters/octave/run_legacy_demo.m), the evaluator (evaluator/ies134eval) and the
post-processor (postprocess/ies134post).  It never edits the legacy files; a run whose
legacy files do not hash to the case registry is labelled DERIVED, never LEGACY.
"""
__version__ = "0.1.0"
