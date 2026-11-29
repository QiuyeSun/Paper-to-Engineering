"""IES134: standard conditions, stored references and the bundled iescore engine (read-only).

The engine is the copy of iescore shipped in the data root's kit (kit/ies134/iescore), the one every platform
comparison used; it is imported with bytecode writing disabled so that nothing is written into the data root.
"""
from __future__ import annotations

import copy
import csv
import importlib
import sys
import time
from functools import lru_cache

from . import paths

SUITE_KEYS = ("base", "load_0.5", "load_0.8", "load_1.2", "load_1.5", "load_2.0", "init_far", "ill_init",
              "ill_topo", "ill_weak")
# custom load factors: the range the suite defines and why (kit/ies134/conditions/SUITE.md, section 1)
LOAD_FACTOR_RANGE = (0.5, 2.0)
LOAD_FACTOR_LIMITS_ZH = {
    "low": "低于 ×0.5 时平衡热源 HS1 需吸热，超出本算例的控制方式（SUITE.md §1：×0.5 时 HS1 只剩约 0.2 MW）",
    "high": "高于 ×2.0 超出标准工况集上限；SUITE.md §1 记录 ×2.5 时最低气压降到 142 kPa、×3 时出现负气压（不可行）",
}
CARRIERS = ("electric", "gas", "heat", "cold")


def suite_index() -> dict:
    return paths.read_json(paths.kit_dir() / "conditions" / "suite.json")


def suite_conditions() -> list:
    return suite_index()["conditions"]


def condition_dir(key: str):
    return paths.kit_dir() / "conditions" / key


def case_path(key: str):
    return paths.kit_dir() / "case_ies134_abc1.json" if key == "base" else condition_dir(key) / "case.json"


def reference_dir(key: str):
    return paths.kit_dir() / "reference" if key == "base" else condition_dir(key) / "reference"


def load_case(key: str) -> dict:
    return paths.read_json(case_path(key))


def load_init(key: str):
    p = condition_dir(key) / "init.json"
    return paths.read_json(p) if p.is_file() else None


@lru_cache(maxsize=16)
def reference_rows(key: str) -> tuple:
    with open(reference_dir(key) / "results.csv", "r", encoding="utf-8") as fh:
        return tuple(dict(r) for r in csv.DictReader(fh))


@lru_cache(maxsize=16)
def reference_summary(key: str) -> dict:
    return paths.read_json(reference_dir(key) / "summary.json")


def shared_scenarios() -> list:
    """The dynamic / probabilistic / islanded / stability / estimation scenarios of the class baselines."""
    out = []
    d = paths.baselines_dir() / "scenarios"
    if not d.is_dir():
        return out
    for sj in sorted(d.glob("*/scenario.json")):
        try:
            s = paths.read_json(sj)
        except Exception:
            continue
        out.append({"key": s.get("id") or sj.parent.name, "kind": "class_baseline_scenario",
                    "carriers": s.get("carriers"), "description": s.get("description"),
                    "time": s.get("time"), "path": sj})
    return out


# ------------------------------------------------------------------------------------------------- engine
class EngineError(RuntimeError):
    pass


@lru_cache(maxsize=1)
def engine():
    """(iescore package, ies134suite module) from the kit, imported without writing bytecode."""
    kit = paths.kit_dir()
    if not (kit / "iescore" / "__init__.py").is_file():
        raise EngineError(f"找不到 IES134 计算引擎：{paths.public_path(kit / 'iescore')}")
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        loaded = sys.modules.get("iescore")
        if loaded is not None and not str(getattr(loaded, "__file__", "")).startswith(str(kit)):
            raise EngineError("进程中已载入另一份 iescore（" + paths.public_path(loaded.__file__) + "），"
                              "为避免混用，请在独立进程中运行本服务")
        if str(kit) not in sys.path:
            sys.path.insert(0, str(kit))
        ie = importlib.import_module("iescore")
        suite = importlib.import_module("ies134suite")
        importlib.import_module("iescore.results")
    finally:
        sys.dont_write_bytecode = old
    return ie, suite


def engine_info() -> dict:
    kit = paths.kit_dir()
    try:
        ie, _ = engine()
        ver = getattr(ie, "__version__", None)
    except EngineError as exc:
        return {"name": "iescore", "available": False, "error": str(exc)}
    return {"name": "iescore", "version": ver, "profile": "corrected", "available": True,
            "source": paths.public_path(kit / "iescore"), "source_tree_sha256": paths.tree_sha256(kit / "iescore"),
            "suite_module_sha256": paths.sha256(kit / "ies134suite.py"),
            "license_files": [paths.public_path(kit / "iescore_LICENSE"), paths.public_path(kit / "iescore_NOTICE")]}


def run(key: str | None = "base", load_factor: float | None = None, safeguards: bool = False) -> dict:
    """Solve one condition with the kit's Newton engine.  Returns
    {case (dict actually solved), rows (long rows), summary (iescore summary), wall_s, init_used, gas_from_init}."""
    _ie, suite = engine()
    from iescore import results as R
    if load_factor is not None:
        case = suite.scale_loads(load_case("base"), float(load_factor))
        case["name"] = f"IES134 [load x{float(load_factor):g}]"
        init = None
    else:
        case = load_case(key)
        init = load_init(key)
    t0 = time.perf_counter()
    res, rg = suite.solve_condition(copy.deepcopy(case), init, safeguards=bool(safeguards))
    wall = time.perf_counter() - t0
    rows = R.long_rows(res)
    summ = R.summary(res)
    gas_init = None
    if rg is not None:
        gas_init = {"converged": bool(rg.converged), "iterations": int(rg.iterations)}
    return {"case": case, "rows": rows, "summary": summ, "wall_s": wall, "init_used": init is not None,
            "gas_from_init": gas_init}
