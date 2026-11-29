"""Step 1 of the paper pipeline: read a paper (MinerU markdown) -> parameter table with provenance.

    task.py        sandbox builder (paper + task only, outside the repository)
    run.py         one agent session through providers.adapters (Codex gpt-6.1-sol low by default), then
                   validation, leak audit and a run record
    validate.py    deterministic validator (schema, quotes in the MinerU text, numbers in quotes, units, row counts)
    score.py       extraction vs a curated reference -> per-field precision / recall / value accuracy
    references.py  reference adapters (curated benchmark data; read only by the scorer)
    audit.py       Codex rollout audit and `codex sandbox` probe
    mineru.py      MinerU output -> full.md + paginated pages.md

CLI: python -m paperflow.read {build,run,validate,score,audit,probe} --help
"""
