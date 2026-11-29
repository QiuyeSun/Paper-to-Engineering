"""S9 inputs (WP3): what a candidate receives, and where every value comes from.  Trusted side only; nothing here
is staged into a sandbox except validate_fills.py (standard library + the staged kit).

    case.py           resolved cases ai4r-s9-case/1 (gold, chained, MATPOWER .m, iescore/IES134, metamorphic M1-M4)
    records.py        ledger records of the two input modes (curated benchmark / S8 paper_params)
    ledger.py         input ledger ai4r-s9-ledger/1: status / class rules, holes, fills, approval
    search.py         deterministic retrieval bundle for holes (same paper, cited pack papers, other pack papers,
                      registered open sources, S6 inferred constants)
    validate_fills.py checker of session B's fills.json (six distinct refusals and more)
    figure_sheet.py   human-confirmed figure readings ai4r-s9-figure-sheet/1 (chained mode)
    sources.yaml      registered open sources (MATPOWER 8.1 files pending the user's OK; never zhu2021_pcmp)
"""
