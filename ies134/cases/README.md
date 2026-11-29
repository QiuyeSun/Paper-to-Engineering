# Moved

The case files that used to live here are now in the repository-level `cases/` directory:

| old path | new path |
|---|---|
| `ies134/cases/legacy_abc1.yaml` | `cases/legacy_abc1.yaml` |
| `ies134/cases/reference/R1_abc1_key_numbers.json` | `cases/reference/R1_abc1_key_numbers.json` |

`ies134.config` still accepts the old paths. It uses `ies134/cases/legacy_abc1.yaml` only when
`cases/legacy_abc1.yaml` is missing (an older checkout), and it redirects an explicit
`--case ies134/cases/<name>.yaml` to `cases/<name>.yaml` when the old file is gone.
The case registry, schemas, gates and validator are in `cases/` as well (`cases/validate_cases.py`).
