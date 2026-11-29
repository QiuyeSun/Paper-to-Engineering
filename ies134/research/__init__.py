"""ies134.research: bounded (240-minute) research runs with a protocol zone and a candidate zone.

    python -m ies134.research init RUN_ID --spec research/templates/spec_rqa_heat_methods.yaml
    python -m ies134.research preflight RUN_ID      # clock starts; checks, code sync, spec freeze
    python -m ies134.research run RUN_ID            # agent session (candidate/ only) -> freeze -> final eval
    python -m ies134.research finalize RUN_ID       # hash and scope re-checks, three-field status, report

Design: docs/design/C_整体执行设计.md §5-§7.  Agent backends and model providers: providers/.
"""
