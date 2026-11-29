"""Build the IES134 kit handed to the IES134 agents (runs from the repository root).

    python studio/batch/build_kit.py --out BATCH_ROOT/kit/ies134
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
KIT_PY = '''"""Helpers for applying a method to IES134 (see README.md)."""
import json, time, statistics
from pathlib import Path
import pandas as pd

KIT = Path(__file__).resolve().parent

def load_case(name="case_ies134_abc1.json"):
    """The generic iescore JSON case (dict): electric/gas/heat/cold/devices/control."""
    return json.loads((KIT / name).read_text())

def _ref_dir(condition="base"):
    return KIT / "reference" if condition in (None, "base") else KIT / "conditions" / condition / "reference"

def load_reference(condition="base"):
    """Reference solution of a suite condition (default base): (DataFrame of every value, summary dict).
    columns: carrier, local_id, global_id, quantity, unit, value, source.
    Initial-value conditions (init_far, ill_init) share the base operating point, so their reference is the base one."""
    d = _ref_dir(condition)
    return pd.read_csv(d / "results.csv"), json.loads((d / "summary.json").read_text())

def ref_series(carrier, quantity, condition="base"):
    """e.g. ref_series('heat','Ts', 'load_1.5') -> pandas Series indexed by global_id."""
    df, _ = load_reference(condition)
    s = df[(df.carrier == carrier) & (df.quantity == quantity)]
    return pd.Series(s.value.values, index=s.global_id.values, name=f"{carrier}.{quantity}")

def compare(values: dict, carrier: str, quantity: str, condition="base"):
    """values: {global_id: value}. Returns dict(max_abs_err, mean_abs_err, n, worst_id)."""
    ref = ref_series(carrier, quantity, condition)
    errs = {k: abs(float(v) - float(ref[k])) for k, v in values.items() if k in ref.index}
    if not errs:
        return {"n": 0}
    worst = max(errs, key=errs.get)
    return {"n": len(errs), "max_abs_err": errs[worst], "mean_abs_err": sum(errs.values()) / len(errs), "worst_id": worst}

def time_it(fn, repeats=5, *a, **kw):
    """Run fn repeats times; returns (last_result, median_seconds, all_seconds)."""
    ts, out = [], None
    for _ in range(repeats):
        t0 = time.perf_counter(); out = fn(*a, **kw); ts.append(time.perf_counter() - t0)
    return out, statistics.median(ts), ts

def conditions():
    """The standard condition suite (list of dicts: key, group_zh, name_zh, desc_zh, load_factor, init, validation).
    See conditions/SUITE.md.  Keys: base, load_0.5, load_0.8, load_1.2, load_1.5, load_2.0, init_far, ill_init,
    ill_topo, ill_weak."""
    return json.loads((KIT / "conditions" / "suite.json").read_text())["conditions"]

def load_condition(key):
    """(case dict, init dict or None).  init: per-carrier initial values every method must start from."""
    d = KIT / "conditions" / key
    init = json.loads((d / "init.json").read_text()) if (d / "init.json").exists() else None
    return json.loads((d / "case.json").read_text()), init

def condition_case_path(key):
    return KIT / "conditions" / key / "case.json"

def iescore_condition(key, safeguards=False):
    """The suite's Newton baseline on one condition, started from the condition's initial values.
    Returns (SystemResult, gas result re-solved from init or None); see ies134suite.solve_condition."""
    import sys
    if str(KIT) not in sys.path:
        sys.path.insert(0, str(KIT))
    import ies134suite
    case, init = load_condition(key)
    return ies134suite.solve_condition(case, init, safeguards=safeguards)

def run_iescore(case_path=None, out_dir="iescore_run", profile="corrected", extra=()):
    """Run the reference Newton engine on a (possibly modified) JSON case; returns summary dict."""
    import subprocess, sys, os
    case_path = str(case_path or KIT / "case_ies134_abc1.json")
    env = dict(os.environ, PYTHONPATH=str(KIT) + os.pathsep + os.environ.get("PYTHONPATH", ""))
    subprocess.run([sys.executable, "-m", "iescore", "run", "--case", case_path, "--profile", profile,
                    "--out", out_dir, *extra], check=True, env=env)
    return json.loads((Path(out_dir) / "summary.json").read_text())
'''

README = '''# IES134 kit

IES-134 is the project's electricity–gas–heat–cooling benchmark (Sun Qiuye's group, "综合能源仿真系统及其多场景数据集构建策略和案例", 电力系统自动化 2026):
111 electric buses / 112 branches (radial distribution feeders, `DS` = substation slack),
100 gas nodes / 103 pipes (`GS1` gas source slack), 104 heat nodes / 104 pipes (supply/return district
heating, `HS1` = slack heat source at node N62), 9 cooling nodes. Coupling devices: one CCHP unit
(gas → electricity + heat + cooling; its heat enters the heat network at node N64 and flows through pipe
H104 to the slack source N62 – i.e. two heat sources in series), P2G, electric boiler, gas boiler,
thermal storage, electric chiller. The operating point is Demo row abc = 1 (winter, base load).

Files
- `case_ies134_abc1.json` – generic iescore JSON case (format `iescore-case` v1). Keys: `electric`
  (MATPOWER-like bus/gen/branch arrays with labels, baseMVA), `gas` (nodes, pipes, slack, P_slack_kPa,
  rho, nu, roughness), `heat` / `cold` (nodes with phi_MW, pipes with L_m, D_mm, U heat-loss coefficient,
  Ts_set, To/Ta, cp, rho), `devices` (cchp, p2g, eb, gb, ts, ec with efficiencies and node links),
  `control`.
- `reference/results.csv` – every solved value of the base case from iescore (corrected profile, Newton):
  carrier ∈ {electric, electric_gen, gas, heat, cold, coupling}, quantity e.g. Vm (p.u.), Va (deg),
  P_kPa, m (kg/s), Ts / Tr (°C), Q / phi (MW).  `reference/summary.json` – iterations, timing,
  slack powers, ranges.
- `iescore/` – the reference engine's source (numpy/scipy). Electric: Newton power flow; gas: Newton
  nodal pressure (Altshul friction); heat/cold: hydraulic–thermal model with mass-flow continuity, loop
  pressure drop, supply/return temperature drop along pipes (exp(-U L / (cp m))) and mixing at nodes,
  solved by Newton inside an outer loop that updates the slack source and couplings.
  Run it: `PYTHONPATH=kit python -m iescore run --case kit/case_ies134_abc1.json --profile corrected --out ref_run`.
- `ies134kit.py` – load_case(), load_reference(), ref_series(carrier, quantity), compare(values, carrier,
  quantity), time_it(fn, repeats), run_iescore(case_path, out_dir).

Standard condition suite (`conditions/`, read `conditions/SUITE.md`): ten conditions every comparison runs –
`base` (良态), `load_0.5`, `load_0.8` (轻载), `load_1.2`, `load_1.5`, `load_2.0` (重载, never more than x2),
`init_far` (poor initial values), `ill_init` (initial values with a singular Jacobian), `ill_topo` (near-zero-
impedance electric branch + near-zero-flow heat tie pipe), `ill_weak` (loads x2 + electric impedances x4, near the
voltage-stability limit).  Each `conditions/<key>/` has `case.json` (iescore JSON), `init.json` (initial values,
init conditions only), `reference/` (Newton reference, same format as `reference/`) and `validation.json`
(Newton convergence, iterations, Jacobian condition numbers).  `conditions/suite.json` is the index;
`ies134suite.py` builds and solves them (`ies134kit.iescore_condition(key)` = the Newton baseline per condition).

Conventions: temperatures in °C, mass flow kg/s, heat in MW, gas pressure in kPa (gauge as stored), electric
per unit on baseMVA. When you modify the case (adapted IES134), save the modified JSON next to your code
and describe the change in ADAPTATION.md.
'''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out).resolve()
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    env = {"PYTHONPATH": str(REPO / "iescore")}
    import os
    env = dict(os.environ, **env)
    subprocess.run([sys.executable, "-m", "ies134", "iescore", "export-json", "--case", "ies134", "--abc", "1",
                    "--profile", "corrected", "--topology", "CFG", "--out", str(out / "case_ies134_abc1.json")],
                   cwd=REPO, check=True)
    subprocess.run([sys.executable, "-m", "iescore", "run", "--case", str(out / "case_ies134_abc1.json"),
                    "--profile", "corrected", "--out", str(out / "reference")], cwd=REPO, check=True, env=env)
    shutil.copytree(REPO / "iescore" / "iescore", out / "iescore",
                    ignore=shutil.ignore_patterns("__pycache__", "tests", "*.pyc"))
    for f in ("LICENSE", "NOTICE"):
        if (REPO / "iescore" / f).exists():
            shutil.copy2(REPO / "iescore" / f, out / f"iescore_{f}")
    # standard condition suite (meeting 2026-11-17 items 9/13): cases, initial values, Newton references, validation
    shutil.copy2(REPO / "studio" / "batch" / "ies134_suite.py", out / "ies134suite.py")
    subprocess.run([sys.executable, str(out / "ies134suite.py"), "--case", str(out / "case_ies134_abc1.json"),
                    "--out", str(out / "conditions")], cwd=out, check=True, env=dict(env, PYTHONPATH=str(out)))
    spec = REPO / "docs" / "design" / "IES134_condition_suite.md"
    if spec.exists():
        shutil.copy2(spec, out / "conditions" / "SUITE.md")
    (out / "ies134kit.py").write_text(KIT_PY)
    (out / "README.md").write_text(README)
    print("kit written to", out)


if __name__ == "__main__":
    main()
