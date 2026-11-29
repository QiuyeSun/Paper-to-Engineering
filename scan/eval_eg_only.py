"""Electric + gas residual checks only (clean-room evaluator stages), for runs whose heat loop failed.
usage: python -I eval_eg_only.py <evaluator_root> <legacy_ws.mat> <labels_dir> <out_dir>
The evaluator's own heat solve cannot handle the heat-surplus states, so run_eval.main() stops there; electric and gas
are independent of the heat results in the legacy one-pass coupling, so their checks remain meaningful."""
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from ies134eval import run_eval as R  # noqa: E402
from ies134eval import legacy_io as io  # noqa: E402

out = Path(sys.argv[4]); out.mkdir(parents=True, exist_ok=True)
ws = io.load_ws(sys.argv[2])
lbls = io.labels(sys.argv[3])
S = R.Summary()
R.eval_electric(ws, lbls, out, S, do_pp=False)
R.eval_gas(ws, lbls, out, S, None)
R.write_csv(out / "residual_summary_eg.csv", S.rows)
for r in S.rows:
    if r["check"][:3] in ("E1 ", "E2 ", "E4 ", "G1 ", "G3 ", "G6 "):
        print(r["network"], r["check"][:70], r["unit"], r["max_abs"])
