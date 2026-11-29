"""Helpers of the iesresults tests (a helper module, not a conftest.py; imported as ``from iesresults_testkit import ...``).

``mini_package`` writes a small synthetic two-carrier package with the writer only (no engine), ``rewrite`` edits one
file of a package and refreshes its manifest entry, so a validator test triggers exactly the error it is about.
"""
import csv
import io
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from iesresults.writer import PackageWriter, sha256_file  # noqa: E402

NODES = [dict(carrier="electric", element_id="N1", local_id=1, kind="bus", number=1, role="REF", is_slack=1, base_kV=10.0,
              Vmax_pu=1.07, Vmin_pu=0.93, Gs_MW=0.0, Bs_Mvar=0.0),
         dict(carrier="electric", element_id="N2", local_id=2, kind="bus", number=2, role="PQ", is_slack=0, base_kV=10.0,
              Vmax_pu=1.07, Vmin_pu=0.93, Gs_MW=0.0, Bs_Mvar=0.0),
         dict(carrier="heat", element_id="N1", local_id=1, kind="heat_node", number=1, role="slack", is_slack=1),
         dict(carrier="heat", element_id="N7", local_id=2, kind="heat_node", number=2, role="node", is_slack=0),
         dict(carrier="heat", element_id="N8", local_id=3, kind="heat_node", number=3, role="node", is_slack=0)]
BRANCHES = [dict(carrier="electric", element_id="E1", local_id=1, kind="line", from_element_id="N1", to_element_id="N2",
                 from_local_id=1, to_local_id=2, in_service=1, r_pu=0.01, x_pu=0.02, b_pu=0.0, rate_a_MVA=0.0,
                 tap_ratio=0.0, shift_deg=0.0),
            dict(carrier="heat", element_id="H1", local_id=1, kind="pipe", from_element_id="N1", to_element_id="N7",
                 from_local_id=1, to_local_id=2, in_service=1, length_m=150.0, diameter_mm=200.0, roughness_mm=0.5,
                 U_W_m2K=0.1),
            dict(carrier="heat", element_id="H2", local_id=2, kind="pipe", from_element_id="N7", to_element_id="N8",
                 from_local_id=2, to_local_id=3, in_service=1, length_m=90.0, diameter_mm=100.0, roughness_mm=0.5,
                 U_W_m2K=0.1)]
DEVICES = [dict(element_id="EB1", local_id=1, kind="EB", record="port", carrier="electric", node_element_id="N2",
                node_local_id=2, direction="in"),
           dict(element_id="EB1", local_id=1, kind="EB", record="port", carrier="heat", node_element_id="N7",
                node_local_id=2, direction="out"),
           dict(element_id="EB1", local_id=1, kind="EB", record="parameter", carrier="coupling", quantity="eta", unit="-",
                value=0.95),
           dict(element_id="EB1", local_id=1, kind="EB", record="parameter", carrier="electric", quantity="cap_E",
                unit="MW", value=float("inf"), flag="unbounded")]
NETWORKS = [dict(carrier="electric", quantity="baseMVA", unit="MVA", value=100.0, source="input"),
            dict(carrier="heat", quantity="Ts_set", unit="degC", value=120.0, source="input")]


def step_rows(k: int) -> dict:
    v = 1.0 - 0.01 * k
    return {
        "inputs": [("electric", "node", "N2", 2, "Pd", "MW", 1.5 + k, "input", ""),
                   ("heat", "node", "N8", 3, "phi", "MW", 0.8, "input", ""),
                   ("heat", "device", "EB1", 1, "H_set", "MW", 0.1 * k, "input", "")],
        "results_nodes": [("electric", "node", "N1", 1, "Vm", "p.u.", 1.0, "solved", ""),
                          ("electric", "node", "N2", 2, "Vm", "p.u.", v, "solved", ""),
                          ("heat", "node", "N1", 1, "Ts", "degC", 120.0, "solved", ""),
                          ("heat", "node", "N7", 2, "Ts", "degC", 118.25 + 1e-13 * k, "solved", ""),
                          ("heat", "node", "N8", 3, "Ts", "degC", float("nan"), "solved", "stagnant")],
        "results_branches": [("electric", "branch", "E1", 1, "Pf", "MW", 1.5 + k + 0.1, "derived", ""),
                             ("heat", "branch", "H1", 1, "m", "t/h", -0.0, "solved", "")],
        "results_devices": [("electric", "device", "EB1", 1, "E", "MW", 0.1 * k / 0.95, "derived", "")],
        "system": [("electric", "system", "system", "", "DS_P", "MW", 1.6 + k, "solved", "")],
        "convergence": [("electric", "system", "system", "", "converged", "-", 1, "derived", ""),
                        ("electric", "system", "system", "", "iterations", "-", 3, "derived", ""),
                        ("electric", "system", "system", "", "max_mismatch", "p.u.", 1e-11 * (k + 1), "derived", ""),
                        ("heat", "system", "system", "", "converged", "-", 1, "derived", ""),
                        ("heat", "system", "system", "", "outer_iterations", "-", 7 + k, "derived", ""),
                        ("system", "system", "system", "", "converged", "-", int(k != 1), "derived", ""),
                        ("system", "system", "system", "", "wall_time_s", "s", float("nan"), "derived", "not_assessed")],
    }


def mini_package(out, steps=2, timestamps=True, **kw) -> Path:
    w = PackageWriter(out, {"engine": "test", "engine_version": "0", "case_name": "mini", "adapter": "testkit"}, **kw)
    w.write_topology({"nodes": NODES, "branches": BRANCHES, "devices": DEVICES, "networks": NETWORKS})
    w.add_meta("note", "说明：合成测试包")
    for k in range(steps):
        w.add_step(k, f"2019-02-06T14:{15 * k:02d}" if timestamps else "", step_rows(k))
    return w.close()


def read_csv(path: Path) -> list:
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        return list(csv.reader(fh))


def write_csv(path: Path, rows: list, bom: bool = True):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerows(rows)
    path.write_bytes((("﻿" if bom else "") + buf.getvalue()).encode("utf-8"))


def refresh(pkg: Path, rel: str):
    """Recompute bytes / sha256 / rows of one listed file in package.json (after an intended edit)."""
    mf = json.loads((pkg / "package.json").read_text(encoding="utf-8"))
    for f in mf["files"]:
        if f["path"] == rel:
            p = pkg / rel
            f["bytes"] = p.stat().st_size
            f["sha256"] = sha256_file(p)
            f["rows"] = len(read_csv(p)) - 1
    for t, info in mf["tables"].items():
        info["rows"] = sum(f["rows"] for f in mf["files"] if f["table"] == t)
    (pkg / "package.json").write_text(json.dumps(mf, indent=1, ensure_ascii=False), encoding="utf-8")


def rewrite(pkg: Path, rel: str, transform, fix_manifest: bool = True):
    """Apply ``transform(rows) -> rows`` (rows incl. the header) to a CSV of the package."""
    p = pkg / rel
    write_csv(p, transform(read_csv(p)))
    if fix_manifest:
        refresh(pkg, rel)
