"""Count, for the 算法库 page, how many papers of the statistical set call each open-source library.

Scope: the papers shown in 总览 / 论文库 (the display set, 200 papers), restricted to those with a public
reproduction package (reproduced or partly reproduced). Only the code the agents wrote is scanned: the shared
IES134 kit, vendored standard cases and helper copies inside a package are skipped.

    python -m studio.web.tools.count_algo_usage --api http://127.0.0.1:8780 --packages <root>/packages/papers

Prints the per-library counts; copy them into ALGOS (used:) in static/v2/app.js.
"""
import argparse
import json
import re
import urllib.request
import zipfile
from collections import Counter
from pathlib import Path

LIBS = {
    "scipy": {"scipy"}, "pandapower": {"pandapower"}, "networkx": {"networkx"}, "numba": {"numba"},
    "sympy": {"sympy"}, "cvxpy": {"cvxpy"}, "pyomo": {"pyomo"}, "casadi": {"casadi"}, "gurobi": {"gurobipy"},
    "opendss": {"opendssdirect"}, "pypower": {"pypower"}, "pandapipes": {"pandapipes"}, "tespy": {"tespy"},
    "andes": {"andes"}, "highs": {"highspy"},
}
IMPORT = re.compile(r"^\s*(?:import|from)\s+([A-Za-z_][\w.]*)", re.M)
HIGHS_METHOD = re.compile(r"""['"]highs(?:-ds|-ipm)?['"]""", re.I)  # scipy.optimize.linprog / milp(method="highs")
SKIP = ("/kit/", "stdcases", "_vendor")
ATTEMPTED = {"reproduced", "partial", "failed"}


def in_display(c):
    m = c.get("meta") or {}
    if c.get("dup_of") or m.get("variant_of") or m.get("dry"):
        return False
    if c.get("cls"):
        return bool(c.get("show"))
    return c.get("final") in ATTEMPTED and c.get("category") != "dispatch"


def libs_in_package(zpath):
    found = set()
    with zipfile.ZipFile(zpath) as zf:
        for n in zf.namelist():
            if not n.endswith(".py") or any(s in n for s in SKIP):
                continue
            src = zf.read(n).decode("utf-8", "replace")
            mods = {m.split(".")[0].lower() for m in IMPORT.findall(src)}
            for lib, names in LIBS.items():
                if mods & names:
                    found.add(lib)
            if HIGHS_METHOD.search(src):
                found.add("highs")
    return found


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:8780")
    ap.add_argument("--packages", required=True)
    a = ap.parse_args()
    req = urllib.request.Request(a.api.rstrip("/") + "/api/v2/papers", headers={"Accept": "application/json", "X-AI4R": "1"})
    cards = [c for c in json.load(urllib.request.urlopen(req)) if in_display(c)]
    pk = Path(a.packages)
    scanned, cnt = 0, Counter()
    for c in cards:
        z = pk / f"{c['key']}.zip"
        if z.is_file():
            scanned += 1
            cnt.update(libs_in_package(z))
    print(json.dumps({"display_set": len(cards), "with_package": scanned,
                      "counts": {k: cnt.get(k, 0) for k in LIBS}}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
