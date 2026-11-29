"""Execution tools: run_class_baseline (registered class-baseline package) and run_method (per-paper method package).

Both execute the registered entry in a subprocess on a temp copy (studio/mcp/execution.py) and return an envelope
whose result names the algorithm object that actually produced the numbers (package path, file sha256, version),
the inputs, the outputs with units, the executed command, log and file hashes, and the checks run for THIS call:
the independent verifier (studio/mcp/verify.py) where the output is an IES134 network state, the class-specific
independent checks of studio/mcp/class_checks.py for class baselines, and explicit "未核验" items (passed = None,
never "passed") for whatever has no meaningful independent check.  If the package cannot run, the envelope says so; nothing falls back
to the reference engine.
"""
from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path

from . import applicability as AP
from . import class_checks as CC
from . import envelope as E
from . import execution as X
from . import ies134 as I
from . import library as L
from . import packages as PK
from . import paths
from . import verify as V
from .units import CANONICAL, infer_unit

STEADY = tuple(I.SUITE_KEYS)

# ------------------------------------------------------------------------------------------- small helpers
_EXTRA_SUFFIX = [("_kA", "kA"), ("_kPa_gauge", "kPa"), ("_kPa_absolute", "kPa"), ("_m3_per_h", "m3/h"), ("_kg_per_s", "kg/s"),
                 ("_kPa2", "kPa^2"), ("_degC", "degC"), ("_1", "-"), ("_pu2", "p.u.^2")]


def _unit_from_name(name: str) -> str | None:
    for suf, u in _EXTRA_SUFFIX:
        if name.endswith(suf):
            return u
    return infer_unit(name)


def _unit_for_path(parts: list) -> str | None:
    for name in reversed(parts):
        u = _unit_from_name(str(name))
        if u:
            return u
    return None


def _flat_numbers(o):
    if isinstance(o, bool) or o is None:
        return []
    if isinstance(o, (int, float)):
        return [float(o)] if math.isfinite(float(o)) else []
    if isinstance(o, (list, tuple)):
        out = []
        for v in o:
            out += _flat_numbers(v)
        return out
    return []


def _summarise_outputs(res: dict, section: str = "results") -> tuple[dict, dict, list]:
    """Compact, unit-annotated summary of a package's output section: {path: {n, min, max, unit}}."""
    summary, units, unknown = {}, {}, []

    def walk(o, parts):
        if isinstance(o, dict):
            for k, v in o.items():
                walk(v, parts + [k])
            return
        nums = _flat_numbers(o)
        if not nums:
            return
        key = ".".join(map(str, parts))
        u = _unit_for_path(parts)
        shape = None
        if isinstance(o, list):
            shape = [len(o)] + ([len(o[0])] if o and isinstance(o[0], list) else [])
        summary[key] = {"n": len(nums), "min": min(nums), "max": max(nums), "shape": shape, "unit": u}
        units[f"outputs.{section}.{key}.n"] = "-"
        units[f"outputs.{section}.{key}.shape[*]"] = "-"
        if u:
            units[f"outputs.{section}.{key}.min"] = u
            units[f"outputs.{section}.{key}.max"] = u
        else:
            unknown.append(key)

    walk(res.get(section) or {}, [])
    return summary, units, unknown


def _scalars(res: dict) -> tuple[dict, dict]:
    out, units = {}, {}
    for k, v in res.items():
        if k in ("results", "diagnostics", "identifiers", "locations", "metadata", "scenario", "settings", "solver"):
            continue
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out[k] = v
            u = _unit_from_name(k)
            if k in ("iterations", "steps", "order") or k.startswith("n_") or k.endswith("_count"):
                u = "-"
            if u:
                units[f"outputs.scalars.{k}"] = u
        elif isinstance(v, dict) and k == "iterations":
            out[k] = {kk: vv for kk, vv in v.items() if isinstance(vv, (int, float))}
            units[f"outputs.scalars.{k}.*"] = "-"
        elif isinstance(v, (bool, str)) and k in ("converged", "method", "class_id", "scenario_id", "skipped"):
            out[k] = v if not isinstance(v, str) else v[:200]
    return out, units


def _public_modules(mods: list, tmp_prefix: str) -> list:
    return [{"module": m["module"], "file": m["file"], "sha256": m["sha256"]} for m in mods]


# ------------------------------------------------------------------------------------------- baselines
def _strip_kitpath_shim(text: str) -> str | None:
    lines = text.split("\n")
    try:
        i = lines.index("# ai4r-kitpath-shim")
    except ValueError:
        return None
    j = i + 1
    end = "    _ai4r_sys.path.insert(0, str(_ai4r_pl.Path(__file__).resolve().parent))"
    while j < len(lines) and not lines[j].startswith(end):
        j += 1
    return "\n".join(lines[:i] + lines[j + 1:]) if j < len(lines) else None


def _validated_relation(src: Path, executed_sha: str, validated_sha: str) -> str:
    """identical | shim_only (validated bytes + the portability path shim) | differs."""
    import hashlib
    if executed_sha == validated_sha:
        return "identical"
    try:
        stripped = _strip_kitpath_shim(Path(src).read_text(encoding="utf-8"))
    except OSError:
        stripped = None
    if stripped is not None and hashlib.sha256(stripped.encode()).hexdigest() == validated_sha:
        return "shim_only"
    return "differs"


def _baseline_ids() -> list:
    d = paths.baselines_dir() / "baselines"
    if not d.is_dir():
        return []
    return sorted(p.name for p in d.iterdir() if p.is_dir() and (p / "baseline.py").is_file())


def _baseline_scenarios(bid: str) -> list:
    pkg = L.baseline_package(bid) or {}
    sc = list(pkg.get("scenarios") or [])
    return sc


def _resolve_baseline(problem_class: str, scenario: str):
    ids = _baseline_ids()
    if problem_class in ids:
        return problem_class, None
    reg = L.baselines().get("classes", [])
    cls = problem_class.split(".")[0]
    cands = [c for c in reg if c["id"] == problem_class or c["class"] == cls]
    if not cands:
        return None, f"没有类别 {problem_class!r}；有基准包的类别：{ids}"
    with_pkg = [c["id"] for c in cands if c["id"] in ids]
    if not with_pkg:
        names = "；".join(f"{c['id']}：{c.get('baseline_zh') or ''}（status={c.get('status')}）" for c in cands)
        return None, ("该类别没有可执行的类别基准包（登记：" + names + "）。稳态牛顿类基准由平台参考引擎提供，"
                      "请用 run_ies134_powerflow；本工具不改用参考引擎代替基准包")
    match = [i for i in with_pkg if scenario in _baseline_scenarios(i)]
    if len(match) == 1:
        return match[0], None
    if not match:
        return None, f"{problem_class} 的基准包 {with_pkg} 都没有登记场景 {scenario!r}（登记场景：" + \
            "；".join(f"{i}: {_baseline_scenarios(i)}" for i in with_pkg) + "）"
    return None, f"场景 {scenario!r} 对应多个基准包 {match}，请直接给出基准编号"


def _pinned_candidates(rel: str) -> list:
    root = paths.data_root()
    out = [paths.kit_dir() / rel]
    out += sorted(root.glob(f"papers/*/ies134/kit_pre_suite/{rel}")) + sorted(root.glob(f"papers/*/*/ies134/kit_pre_suite/{rel}"))
    out += sorted(X.method_packages_dir().glob(f"*/src/ies134/kit/{rel}"))
    return out


def _resolve_pins(tmp_kit: Path, scenario: str) -> tuple[list, list]:
    """Make the temp kit hold exactly the bytes the scenario pins (initial_state_source.*_sha256)."""
    subs, problems = [], []
    sj = tmp_kit / "scenarios" / scenario / "scenario.json"
    if not sj.is_file():
        return subs, problems
    s = json.loads(sj.read_text(encoding="utf-8"))
    src = s.get("initial_state_source") or {}
    for key, dkey in (("case", "case_sha256"), ("base_reference", "steady_reference_sha256")):
        rel_s = (s.get("files") or {}).get(key)
        want = src.get(dkey)
        if not rel_s or not want:
            continue
        target = (sj.parent / rel_s).resolve()
        have = X.sha_file(target)
        if have == want:
            continue
        rel = target.relative_to(tmp_kit.resolve()).as_posix()
        found = next((c for c in _pinned_candidates(rel) if X.sha_file(c) == want), None)
        if found is None:
            problems.append(f"场景 {scenario} 固定了 {rel} 的 sha256={want[:12]}…，平台 kit 中为 {str(have)[:12]}…，"
                            "未找到 sha 一致的文件")
            continue
        target.write_bytes(Path(found).read_bytes())
        subs.append({"file": f"kit/{rel}", "pinned_sha256": want, "platform_kit_sha256": have,
                     "taken_from": X.public(found), "reason_zh": "场景按 sha256 固定了该输入文件（initial_state_source."
                     + dkey + "），平台 kit 当前文件为 11-17 重算版（数值差在 1e-12 量级），换成 sha 一致的原字节"})
    return subs, problems


def _build_baseline_tmp(bid: str, scenario: str) -> tuple[Path, list, list]:
    tmp = X.make_tmp("ai4r_cb_")
    kit = tmp / "kit"
    X.copytree(paths.kit_dir(), kit)
    (kit / "ies134kit_pre_scenarios.py").write_bytes((paths.kit_dir() / "ies134kit.py").read_bytes())
    (kit / "ies134kit.py").write_bytes((paths.baselines_dir() / "ies134kit.py").read_bytes())
    X.copytree(paths.baselines_dir() / "scenarios", kit / "scenarios")
    X.copytree(paths.baselines_dir() / "baselines" / bid, kit / "baselines" / bid)
    (tmp / "driver.py").write_bytes((paths.PKG / "exec_drivers" / "baseline_driver.py").read_bytes())
    subs, problems = _resolve_pins(kit, scenario) if scenario not in STEADY else ([], [])
    return tmp, subs, problems


def _electric_checks(condition: str, vm: dict, va_deg: dict, label: str) -> tuple[list, dict]:
    case = I.load_case(condition)
    spec = V.rows_to_table(I.reference_rows(condition))
    sol = {"electric": {"Vm_pu": vm, "Va_deg": va_deg}}
    checks = V.check_solution(case, spec, sol, carriers=["electric"])
    ref = V.solution_from_table(spec).get("electric") or {}
    dev = {}
    for k, vals in sol["electric"].items():
        r = ref.get(k) or {}
        d = [abs(v - r[i]) for i, v in vals.items() if i in r and math.isfinite(v)]
        if d:
            dev[k] = max(d)
    for c in checks:
        c["note_zh"] = (c.get("note_zh") or "") + f"（{label}）"
    return checks, dev


def _baseline_verification(bid: str, scenario: str, res: dict) -> tuple[list, dict]:
    """Checks for THIS run: the independent class-specific checks of studio/mcp/class_checks.py (written from the
    case and scenario data, never from the baseline's code).  extra: deviations from the stored steady reference
    where the output contains a steady IES134 state."""
    extra = {}
    if bid == "power_flow.distribution" and scenario in STEADY:
        r, ids = res.get("results") or {}, res.get("identifiers") or {}
        labels = ids.get("bus_labels") or []
        _c, dev = _electric_checks(scenario, dict(zip(labels, r.get("Vm_pu") or [])),
                                   dict(zip(labels, r.get("Va_deg") or [])), "")
        extra["max_abs_deviation_from_reference"] = {"electric.Vm_pu": dev.get("Vm_pu"), "electric.Va_deg": dev.get("Va_deg")}
    if bid == "other.stability":
        r, md = res.get("results") or {}, res.get("metadata") or {}
        lam, labels = r.get("lambda_1") or [], md.get("bus_labels") or []
        if lam and abs(float(lam[0]) - 1.0) < 1e-12 and labels and r.get("bus_Vm_pu"):
            _c, dev = _electric_checks("base", dict(zip(labels, r["bus_Vm_pu"][0])),
                                       dict(zip(labels, [math.degrees(x) for x in r["bus_Va_rad"][0]])), "")
            extra["lambda_1_point_deviation_from_base_reference"] = {"electric.Vm_pu": dev.get("Vm_pu"),
                                                                    "electric.Va_deg": dev.get("Va_deg")}
    return CC.baseline_checks(bid, scenario, res), extra


def run_class_baseline(problem_class: str, scenario: str, timeout_s: float = X.DEFAULT_TIMEOUT_S,
                       include_state: bool = False) -> dict:
    tool = "run_class_baseline"
    bid, why = _resolve_baseline(problem_class, scenario)
    prob = {"problem_class": problem_class, "scenario": scenario}
    if not bid:
        return E.refused(tool, [why], problem=prob,
                         sources=[paths.source(paths.library_dir() / "baselines.json", "类别基准登记")],
                         applicability_=E.coverage_applicability([why], problem=prob),
                         message_zh="未执行：" + why)
    allowed = _baseline_scenarios(bid)
    if scenario not in allowed:
        why = f"基准包 {bid} 只登记了场景 {allowed}（validation.json），{scenario!r} 不在其中，未执行"
        pkg = L.baseline_package(bid) or {}
        return E.refused(tool, [why], problem=prob,
                         sources=[paths.source(paths.baselines_dir() / "baselines" / bid / "validation.json", "基准包验证记录")],
                         applicability_=E.coverage_applicability(
                             [why], problem=prob,
                             execution_eligibility={"status": "conditional" if pkg.get("validated") else "not_eligible",
                                                    "reasons_zh": ["condition not covered by registration record："
                                                                   f"validation.json 只登记 {allowed}"],
                                                    "covered_conditions": allowed,
                                                    "this_run": {"executed": False, "condition_covered": False}}))
    timeout_s = max(5.0, min(float(timeout_s or X.DEFAULT_TIMEOUT_S), X.MAX_TIMEOUT_S))
    pkg_src = paths.baselines_dir() / "baselines" / bid
    t_all = time.perf_counter()
    guard = X.Guard({"baseline_package": pkg_src})
    tmp, subs, pin_problems = _build_baseline_tmp(bid, scenario)
    py, py_how = X.exec_python()
    args = [py, "-B", str(tmp / "driver.py"), "--pkg", str(tmp / "kit" / "baselines" / bid), "--scenario", scenario,
            "--root", str(tmp), "--out", str(tmp / "out.json"), "--forbid", str(paths.data_root()),
            "--forbid", str(X.method_packages_dir())]
    try:
        run = X.run_sandboxed(args, tmp, timeout_s)
        out = None
        if (tmp / "out.json").is_file():
            try:
                out = X.scrub_obj(json.loads((tmp / "out.json").read_text(encoding="utf-8")), tmp)
            except Exception:
                out = None
    finally:
        X.cleanup(tmp)
    g = guard.after()
    total_s = time.perf_counter() - t_all
    pkg = L.baseline_package(bid) or {}
    try:
        val = paths.read_json(pkg_src / "validation.json")
    except Exception:
        val = {}
    entry_sha = paths.sha256(pkg_src / "baseline.py")
    identity = {"kind": "class_baseline_package", "id": bid, "package_path": paths.public_path(pkg_src),
                "entry": "baseline.run(scenario_id)", "entry_file": "baseline.py", "entry_sha256": entry_sha,
                "package_tree_sha256_py": paths.tree_sha256(pkg_src),
                "version": {"validation_validated": val.get("validated"),
                            "validation_timestamp": val.get("timestamp_utc") or val.get("generated_utc") or val.get("date_UTC"),
                            "schema_version": val.get("schema_version"),
                            "id": "tree-sha256:" + str(paths.tree_sha256(pkg_src))[:16]},
                "method_reported": None}
    srcs = [paths.source(pkg_src / "baseline.py", f"{bid} 基准包入口"), paths.source(pkg_src / "validation.json", "基准包验证记录"),
            paths.source(paths.library_dir() / "baselines.json", "类别基准登记"),
            paths.source(paths.PKG / "exec_drivers" / "baseline_driver.py", "执行驱动（平台）"),
            paths.source(paths.PKG / "execution.py", "沙箱与数据保护（平台）")]
    if scenario in STEADY:
        inputs = {"scenario": scenario, "kind": "IES134 稳态工况",
                  "case": paths.source(I.case_path(scenario), "工况算例")}
    else:
        sj = paths.baselines_dir() / "scenarios" / scenario / "scenario.json"
        inputs = {"scenario": scenario, "kind": "类别基准共享场景", "scenario_json": paths.source(sj, "场景定义"),
                  "pinned_input_substitutions": subs, "pinned_input_problems_zh": pin_problems}
        srcs.append(paths.source(sj, "场景定义"))
    sandbox = {"temp_root": "$TMP（系统临时目录下新建，运行后删除）", "layout_zh": "kit/（平台 kit/ies134 副本 + 场景 + 本基准包副本）、work/（当前目录）、home/（HOME 与缓存）",
               "interpreter": X.public(py), "interpreter_source": py_how, "command": run["command"],
               "returncode": run["returncode"], "timed_out": run["timed_out"], "timeout_s": run["timeout_s"],
               "subprocess_wall_s": round(run["wall_s"], 3), "total_wall_s": round(total_s, 3),
               "stdout_tail": run["stdout_tail"][-1500:], "stderr_tail": run["stderr_tail"][-2000:],
               "log_sha256": run["log_sha256"], "log_lines": run["log_lines"], "guard": g}
    id_checks = [E.check("guard.data_root_untouched", g["data_root"]["untouched"], g["data_root"]["diff"]["n_changed"]
                         + g["data_root"]["diff"]["n_added"] + g["data_root"]["diff"]["n_removed"], 0, "-", None,
                         "运行前后数据根目录逐文件大小与修改时间、目录修改时间一致"),
                 E.check("guard.package_source_unchanged", g["sources"]["baseline_package"]["unchanged"], None, None, None,
                         None, "基准包源目录内容 sha256 运行前后一致")]
    executed = bool(out and out.get("ok"))
    if not executed:
        msg = ("基准包未能运行：" + ((out or {}).get("error") or ("超时" if run["timed_out"] else f"返回码 {run['returncode']}"))
               + "；未改用参考引擎或其他方法")
        result = {"executed": False, "baseline_id": bid, "scenario": scenario, "identity": identity, "inputs": inputs,
                  "failure": {"error": (out or {}).get("error"), "traceback_tail": ((out or {}).get("traceback") or "")[-1500:],
                              "timed_out": run["timed_out"], "returncode": run["returncode"]},
                  "fallback": "none", "identity_checks": id_checks, "sandbox": sandbox}
        units = {"sandbox.returncode": "-", "sandbox.timeout_s": "s", "sandbox.subprocess_wall_s": "s",
                 "sandbox.total_wall_s": "s", "sandbox.log_lines": "-", "sandbox.guard.*": "-",
                 "sandbox.guard.fingerprint_s": "s", "identity_checks[*].value": "-", "identity_checks[*].tolerance": "-"}
        return E.envelope(tool, result, units=units, sources=srcs, checks=[], status="error", message_zh=msg,
                          applicability_=E.applicability("未判定", ["未执行，无结果可判定"]))
    res = out.get("result") or {}
    identity["method_reported"] = res.get("method") or (res.get("metadata") or {}).get("method") or (res.get("solver") or {}).get("method")
    # executed code = registered package code (temp copy path kit/baselines/<id>/... -> data root file sha)
    mods = (out.get("modules") or {}).get("under_temp_root") or []
    prefix = f"kit/baselines/{bid}/"
    pkg_mods = [m for m in mods if m["file"].startswith(prefix)]
    mism = []
    for m in pkg_mods:
        src = pkg_src / m["file"][len(prefix):]
        if X.sha_file(src) != m["sha256"]:
            mism.append(m["file"])
    vsha = val.get("source_sha256") if isinstance(val.get("source_sha256"), dict) else {}
    vclass = {}
    for m in pkg_mods:
        rel = m["file"][len(prefix):]
        if rel in vsha:
            vclass[rel] = _validated_relation(pkg_src / rel, m["sha256"], vsha[rel])
    forb = (out.get("modules") or {}).get("from_forbidden_roots") or []
    identity["executed_modules"] = _public_modules(pkg_mods, prefix)
    identity["executed_kit_modules"] = [m["file"] for m in mods if not m["file"].startswith(prefix)][:40]
    id_checks += [
        E.check("identity.entry_is_registered_package", out.get("entry", {}).get("file") == prefix + "baseline.py", None,
                None, None, out.get("entry", {}).get("file"), "实际调用的入口是该基准包的 baseline.run"),
        E.check("identity.executed_code_matches_package", not mism and bool(pkg_mods), len(mism), 0, "-", mism[:3] or None,
                f"实际导入的 {len(pkg_mods)} 个基准包模块与数据根目录中的包文件 sha256 一致"),
        E.check("identity.no_module_from_data_root", not forb, len(forb), 0, "-", None,
                "子进程没有从数据根目录或方法包目录直接导入任何模块（只用临时副本）"),
    ]
    identity["validated_version_relation"] = vclass
    if vclass:
        differs = [f for f, r in vclass.items() if r == "differs"]
        shim = [f for f, r in vclass.items() if r == "shim_only"]
        if differs:
            id_checks.append(E.check("identity.matches_validation_record", None, len(differs), 0, "-", differs[:3],
                                     f"未核验：validation.json 记录的源码 sha256 早于可移植性改动；{len(vclass)} 个执行模块中 "
                                     f"{len(vclass) - len(differs) - len(shim)} 个逐字节相同、{len(shim)} 个只差路径垫片、"
                                     f"{len(differs)} 个另有改动（见包内 PORTABILITY.md），不能用验证记录证明执行字节即验证版本"))
        else:
            id_checks.append(E.check("identity.matches_validation_record", True, 0, 0, "-", None,
                                     f"{len(vclass)} 个执行模块与 validation.json 记录一致（{len(shim)} 个只差 ai4r-kitpath-shim 路径垫片）"))
    scal, u_s = _scalars(res)
    summ, u_o, unknown = _summarise_outputs(res, "results")
    checks, extra = _baseline_verification(bid, scenario, res)
    conv = res.get("converged")
    result = {"executed": True, "baseline_id": bid, "scenario": scenario, "identity": identity, "inputs": inputs,
              "outputs": {"solver_reported_converged": conv, "scalars": scal, "results": summ,
                          "fields_without_declared_unit": unknown,
                          "notes_zh": (res.get("notes_zh") if isinstance(res.get("notes_zh"), str) else
                                       "；".join(res.get("notes_zh") or []))[:600] or None},
              "this_run_checks_extra": extra, "identity_checks": id_checks,
              "timing": {"package_import_s": out.get("import_s"), "package_run_s": out.get("run_s"),
                         "subprocess_wall_s": run["wall_s"], "total_wall_s": total_s,
                         "guard_fingerprint_s": g["fingerprint_s"]},
              "environment": {"python": out.get("python"), "packages": out.get("versions")},
              "sandbox": sandbox, "fallback": "none"}
    if include_state and bid == "power_flow.distribution":
        r, ids = res.get("results") or {}, res.get("identifiers") or {}
        result["state"] = {"electric": {"Vm_pu": dict(zip(ids.get("bus_labels") or [], r.get("Vm_pu") or [])),
                                        "Va_deg": dict(zip(ids.get("bus_labels") or [], r.get("Va_deg") or []))}}
    units = {**u_s, **u_o, "timing.*": "s", "identity.version.schema_version": "-", "sandbox.returncode": "-", "sandbox.timeout_s": "s",
             "sandbox.subprocess_wall_s": "s", "sandbox.total_wall_s": "s", "sandbox.log_lines": "-",
             "sandbox.guard.*": "-", "sandbox.guard.fingerprint_s": "s", "identity_checks[*].value": "-",
             "identity_checks[*].tolerance": "-", "this_run_checks_extra.*.electric.Vm_pu": "p.u.",
             "this_run_checks_extra.*.electric.Va_deg": "deg", "state.electric.Vm_pu.*": "p.u.",
             "state.electric.Va_deg.*": "deg"}
    bad_id = [c["name"] for c in id_checks if c["passed"] is False]
    blockers = []
    if conv is not True:
        blockers.append(f"基准包自报未收敛（converged={conv}）")
    if bad_id:
        blockers.append("身份或数据保护检查未通过：" + ", ".join(bad_id))
    blockers += list(pin_problems)
    ver = E.verification(checks, blockers, gate_checks=id_checks)       # a required identity check that did not run -> 未核验
    status, msg = "ok", f"已执行基准包 {bid}（{scenario}），用时 {run['wall_s']:.2f} s"
    if ver["verdict"] == "fail":
        status = "warning"
        msg += "；有核验未通过：" + ", ".join(ver["failed"]) + "，数值不能作为结论"
    elif ver["verdict"] == "未核验":
        status = "warning"
        msg += (f"；本次独立核验 {ver['n_checks']} 项通过、{ver['n_not_verified_required']} 项未核验（"
                + "、".join(ver["not_verified"][:6]) + "，原因见各项 note_zh）；数值可作为结论返回，但须标注“未独立核验”并说明原因")
    else:
        msg += f"；本次独立核验 {ver['n_checks']} 项全部通过"
    if blockers:
        status = "warning"
        msg += "；" + "；".join(blockers) + "，数值不能作为结论"
    if unknown:
        msg += f"；{len(unknown)} 个输出字段名不含可识别单位（列于 fields_without_declared_unit）"
    cls = (L.baselines().get("classes") and next((c for c in L.baselines()["classes"] if c["id"] == bid), None)) or {}
    appl = E.applicability("适用", [f"类别基准包 {bid} 登记的场景 {scenario}"],
                           execution_eligibility={"status": "eligible" if pkg.get("validated") else "conditional",
                                                  "reasons_zh": [f"validation.json validated={pkg.get('validated')}"],
                                                  "this_run": {"executed": True}},
                           model_applicability={"status": "适用", "reasons_zh": ["场景在基准包登记范围内"]},
                           comparative_performance={"status": "not_compared",
                                                    "reasons_zh": ["这是类别基准本身，不与自己比较"]},
                           baseline_zh=cls.get("baseline_zh"))
    srcs.append(paths.source(paths.PKG / "class_checks.py", "类别独立核验（平台，不调用基准包代码）"))
    return E.envelope(tool, result, units=units, sources=srcs, engine={"name": bid, "kind": "class_baseline_package",
                                                                        "version": identity["version"]["id"]},
                      applicability_=appl, checks=checks, status=status, message_zh=msg, blockers_zh=blockers,
                      gate_checks=id_checks)


# ------------------------------------------------------------------------------------------- method packages
def _verify_rows(condition: str, rows: list, paper_carriers: list) -> tuple[list, dict]:
    tab = V.rows_to_table(rows)
    sol = V.solution_from_table(tab)
    case = I.load_case(condition)
    spec = V.rows_to_table(I.reference_rows(condition))
    checks = V.check_solution(case, spec, sol)
    for c in checks:
        car = c["name"].split(".", 1)[0]
        c["computed_by"] = "paper_method" if car in paper_carriers else "embedded_engine"
        c["note_zh"] = (c.get("note_zh") or "") + ("（论文方法计算）" if car in paper_carriers else "（包内 iescore 计算，不归于论文方法）")
    ref = V.solution_from_table(spec)
    dev = {}
    for car, m in sol.items():
        for ck, vals in m.items():
            r = (ref.get(car) or {}).get(ck) or {}
            d = [abs(v - r[i]) for i, v in vals.items() if i in r and math.isfinite(v) and math.isfinite(r[i])]
            if d:
                dev[f"{car}.{ck}"] = max(d)
    return checks, {"deviation": dev, "state": sol}


def _method_problem(m: dict) -> dict:
    lib = m.get("library") or {}
    car = [{"cooling": "cold"}.get(c, c) for c in (m.get("entry_point") or {}).get("carriers_by_paper_method") or []]
    return AP.normalise_problem(lib.get("class"), lib.get("mode"), car, "ies134", "compute")


def run_method(method_key: str, condition: str = "base", timeout_s: float = 120, include_state: bool = False) -> dict:
    tool = "run_method"
    m = PK.method_package(method_key)
    if not m:
        avail = PK.list_method_packages()
        return E.error(tool, f"{method_key!r} 没有登记的可执行方法包（已登记：{avail}）；未执行，也不会改用参考引擎代替")
    ex = m.get("execution") or {}
    allowed = ex.get("supported_conditions") or []
    lib = L.record(method_key) or {}
    if condition not in allowed:
        why = f"方法包 {method_key} 的迁移记录只覆盖工况 {allowed}；{condition!r} 未经该方法的 IES134 运行验收，未执行"
        return E.refused(tool, [why], problem={"method_key": method_key, "condition": condition},
                         sources=[paths.source(PK.method_package_dir(method_key) / "method.json", "算法对象登记")],
                         paper=_paper_of(m), applicability_=_uncovered_condition(m, lib, condition, allowed, why))
    pdir = PK.method_package_dir(method_key)
    # integrity: the package tree is exactly the registered file set, each with the registered sha256
    reg = _registry_comparison(m, X.content_hashes(pdir))
    if not reg["exact"]:
        parts = []
        if reg["unlisted"]:
            parts.append(f"{len(reg['unlisted'])} 个文件未在 method.json 登记（如 {reg['unlisted'][:3]}），可能被导入")
        if reg["missing"] or reg["changed"]:
            bad = reg["missing"] + reg["changed"]
            parts.append(f"方法包文件与 method.json 登记不一致（{len(bad)} 个，如 {bad[:3]}）")
        return E.error(tool, "；".join(parts) + "；未执行")
    timeout_s = max(5.0, min(float(timeout_s or ex.get("timeout_s_default") or 120), X.MAX_TIMEOUT_S))
    ep = m.get("entry_point") or {}
    paper_car = ep.get("carriers_by_paper_method") or []
    t_all = time.perf_counter()
    guard = X.Guard({"method_package": pdir})
    tmp = X.make_tmp("ai4r_rm_")
    X.copytree(pdir, tmp / "pkg", ignore=("__pycache__",))
    reg_copy = _registry_comparison(m, X.content_hashes(tmp / "pkg"))       # what will actually run
    if not reg_copy["exact"]:
        X.cleanup(tmp)
        return E.error(tool, "临时副本与 method.json 登记不完全一致（复制期间源目录有变动："
                       f"未登记 {reg_copy['unlisted'][:3]}，缺失 {reg_copy['missing'][:3]}，改动 {reg_copy['changed'][:3]}）；未执行")
    case_src = I.case_path(condition)
    (tmp / "in" / "case.json").write_bytes(case_src.read_bytes())
    py, py_how = X.exec_python()
    args = [py, "-B", str(tmp / "pkg" / ep.get("file", "entry.py")), "--case", str(tmp / "in" / "case.json"),
            "--condition", condition, "--out", str(tmp / "out.json"), "--root", str(tmp),
            "--forbid", str(paths.data_root()), "--forbid", str(X.method_packages_dir())]
    init_src = I.condition_dir(condition) / "init.json"
    used_init = init_src.is_file() and ex.get("init_supported")
    if init_src.is_file() and not ex.get("init_supported"):
        X.cleanup(tmp)
        why = f"工况 {condition} 规定了初值 init.json，方法包 {method_key} 不支持初值输入，未执行"
        return E.refused(tool, [why], problem={"method_key": method_key, "condition": condition}, paper=_paper_of(m),
                         applicability_=_uncovered_condition(m, lib, condition, allowed, why))
    if used_init:
        (tmp / "in" / "init.json").write_bytes(init_src.read_bytes())
        args += ["--init", str(tmp / "in" / "init.json")]
    try:
        run = X.run_sandboxed(args, tmp, timeout_s)
        out = None
        if (tmp / "out.json").is_file():
            try:
                out = X.scrub_obj(json.loads((tmp / "out.json").read_text(encoding="utf-8")), tmp)
            except Exception:
                out = None
        after_copy = X.content_hashes(tmp / "pkg")
    finally:
        X.cleanup(tmp)
    g = guard.after()
    total_s = time.perf_counter() - t_all
    files = m.get("files") or {}
    copy_changed = sorted(f for f, h in after_copy.items() if f != "method.json" and files.get(f) != h)
    identity = {"kind": "method_package", "method_key": method_key, "package_path": X.public(pdir),
                "method_json_sha256": X.sha_file(pdir / "method.json"),
                "paper": m.get("paper"), "executed_source_kind": (m.get("source") or {}).get("executed_kind"),
                "source_kinds": {k: len(v) for k, v in ((m.get("source") or {}).get("kinds") or {}).items()},
                "author_code_used": bool(((m.get("source") or {}).get("kinds") or {}).get("author_code")),
                "entry": ep, "paper_solver": ep.get("paper_solver"),
                "carriers_by_paper_method": paper_car, "carriers_by_embedded_engine": ep.get("carriers_by_embedded_engine")}
    srcs = [paths.source(pdir / "method.json", "算法对象登记 method.json"), paths.source(pdir / ep.get("file", "entry.py"), "运行入口"),
            paths.source(case_src, "工况算例（输入，原样复制）"), paths.source(I.reference_dir(condition) / "results.csv", "工况设定注入与参考解（核验用）"),
            paths.source(paths.PKG / "execution.py", "沙箱与数据保护（平台）"), paths.source(paths.PKG / "verify.py", "独立核验器")]
    if used_init:
        srcs.append(paths.source(init_src, "工况初值（输入，原样复制）"))
    inputs = {"condition": condition, "case": paths.source(case_src, "工况算例"),
              "init": paths.source(init_src, "工况初值") if used_init else None}
    sandbox = {"temp_root": "$TMP（系统临时目录下新建，运行后删除）", "layout_zh": "pkg/（整个方法包的副本）、in/（工况输入副本）、work/（当前目录）、home/",
               "interpreter": X.public(py), "interpreter_source": py_how, "command": run["command"],
               "returncode": run["returncode"], "timed_out": run["timed_out"], "timeout_s": run["timeout_s"],
               "subprocess_wall_s": round(run["wall_s"], 3), "total_wall_s": round(total_s, 3),
               "stdout_tail": run["stdout_tail"][-1500:], "stderr_tail": run["stderr_tail"][-2000:],
               "log_sha256": run["log_sha256"], "log_lines": run["log_lines"], "guard": g,
               "files_changed_in_temp_copy": copy_changed}
    id_checks = [E.check("guard.data_root_untouched", g["data_root"]["untouched"], g["data_root"]["diff"]["n_changed"]
                         + g["data_root"]["diff"]["n_added"] + g["data_root"]["diff"]["n_removed"], 0, "-", None,
                         "运行前后数据根目录逐文件大小与修改时间、目录修改时间一致"),
                 E.check("guard.package_source_unchanged", g["sources"]["method_package"]["unchanged"], None, None, None,
                         None, "方法包源目录内容 sha256 运行前后一致"),
                 E.check("identity.package_files_match_registry", reg_copy["exact"],
                         len(reg_copy["unlisted"]) + len(reg_copy["missing"]) + len(reg_copy["changed"]), 0, "-",
                         (reg_copy["unlisted"] + reg_copy["missing"] + reg_copy["changed"])[:3] or None,
                         f"运行前临时副本的文件集合与 method.json 登记逐项比较：登记 {reg_copy['n_registered']} 个、"
                         f"副本 {reg_copy['n_tree']} 个（不计 method.json 与 __pycache__），未登记 {len(reg_copy['unlisted'])}、"
                         f"缺失 {len(reg_copy['missing'])}、sha256 不同 {len(reg_copy['changed'])}")]
    problem = _method_problem(m)
    a = AP.assess(lib, problem, L.adaptations_zh(L.run_records(method_key)[1]),
                  baseline=(m.get("ies134_adaptation") or {}).get("comparison_baseline"), package=PK.package_brief(method_key))
    executed = bool(out and out.get("ok"))
    base_units = {"sandbox.returncode": "-", "sandbox.timeout_s": "s", "sandbox.subprocess_wall_s": "s",
                  "sandbox.total_wall_s": "s", "sandbox.log_lines": "-", "sandbox.guard.*": "-",
                  "sandbox.guard.fingerprint_s": "s", "identity_checks[*].value": "-", "identity_checks[*].tolerance": "-"}
    if not executed:
        msg = (f"方法包 {method_key} 未能运行：" + ((out or {}).get("error") or ("超时" if run["timed_out"] else f"返回码 {run['returncode']}"))
               + "；没有改用参考引擎或其他方法，本次不给数值")
        a["execution_eligibility"]["this_run"] = {"executed": False}
        result = {"executed": False, "method_key": method_key, "condition": condition, "identity": identity,
                  "inputs": inputs, "failure": {"error": (out or {}).get("error"),
                                                "traceback_tail": ((out or {}).get("traceback") or "")[-1500:],
                                                "timed_out": run["timed_out"], "returncode": run["returncode"]},
                  "fallback": "none", "identity_checks": id_checks, "sandbox": sandbox}
        return E.envelope(tool, result, units={**base_units, "identity.source_kinds.*": "-"}, sources=srcs,
                          paper=_paper_of(m), applicability_=a,
                          checks=[], status="error", message_zh=msg)
    mods = (out.get("modules") or {}).get("under_root") or []
    pkg_mods = [x for x in mods if x["file"].startswith("pkg/")]
    unreg = [x["file"] for x in pkg_mods if files.get(x["file"][4:]) != x["sha256"]]
    forb = (out.get("modules") or {}).get("from_forbidden_roots") or []
    pm = out.get("paper_method") or {}
    solver_file = ep.get("paper_solver", "").split(":")[0]
    imported = {x["file"][4:] for x in pkg_mods}
    identity["executed_modules"] = [{"file": x["file"][4:], "sha256": x["sha256"], "registered": files.get(x["file"][4:]) == x["sha256"]}
                                    for x in pkg_mods]
    identity["paper_solver_calls"] = pm.get("solver_calls")
    tr = out.get("trace") or {}
    identity["trace_summary"] = {k: tr.get(k) for k in ("paper_solver", "electric_status", "heat_solver_name",
                                                         "gas_message", "heat_message", "note_zh") if k in tr}
    identity["trace_raw_json"] = json.dumps(tr, ensure_ascii=False)[:4000]
    identity["trace_note_zh"] = "trace_raw_json 为论文求解器的原始诊断（迭代历史、调用计数、残差），单位见方法包 README"
    id_checks += [
        E.check("identity.method_key_echo", out.get("method_key") == method_key, None, None, None, out.get("method_key"),
                "入口回报的方法键与请求一致"),
        E.check("identity.paper_solver_module_imported", solver_file in imported, None, None, None, solver_file,
                "论文求解器所在文件确实被子进程从包副本导入"),
        E.check("identity.paper_solver_invoked", (pm.get("solver_calls") or 0) >= 1, pm.get("solver_calls"), 1, "-", None,
                "论文求解器在本次计算中被调用（调用计数 ≥ 1）"),
        E.check("identity.executed_code_registered", not unreg and bool(pkg_mods), len(unreg), 0, "-", unreg[:3] or None,
                f"实际导入的 {len(pkg_mods)} 个包内模块 sha256 全部与 method.json 登记一致"),
        E.check("identity.no_module_from_data_root", not forb, len(forb), 0, "-", None,
                "没有从数据根目录或方法包源目录直接导入模块（平台参考引擎未被调用；包内 iescore 为包自带副本）"),
    ]
    rows = out.get("rows") or []
    checks, vx = _verify_rows(condition, rows, paper_car)
    conv = out.get("converged") or {}
    for car in ("electric", "gas", "heat", "cold"):
        if car in conv:
            checks.insert(0, E.check(f"{car}.converged", bool(conv[car]), None, None, None, None,
                                     "求解器收敛标志" + ("（论文方法）" if car in paper_car else "（包内 iescore）")))
            checks[0]["computed_by"] = "paper_method" if car in paper_car else "embedded_engine"
    rec = (ex.get("recorded_results") or {}).get(condition) or {}
    if rec:
        same = (bool(rec.get("converged")) == bool(pm.get("converged"))) and (rec.get("iterations") == pm.get("iterations"))
        checks.append(E.check("reproduces_recorded_outcome", same, pm.get("iterations"), rec.get("iterations"), "-", None,
                              f"本次论文方法收敛={pm.get('converged')}、迭代 {pm.get('iterations')}；迁移记录收敛={rec.get('converged')}、"
                              f"迭代 {rec.get('iterations')}（{rec.get('record_path')}）；与记录对照，不是数值正确性核验", required=False))
        checks[-1]["computed_by"] = "paper_method"
    paper_checks = [c for c in checks if c.get("computed_by") == "paper_method" and c["name"] != "reproduces_recorded_outcome"]
    paper_ok = bool(paper_checks) and all(c["passed"] is True for c in paper_checks)
    blocked_by = [c["name"] for c in id_checks if c["passed"] is False]
    id_unverified = [c["name"] for c in id_checks if c["passed"] is None and c.get("required", True)]
    accepted = paper_ok and not blocked_by and not id_unverified
    if accepted:
        acc_reason = "论文方法负责的能流全部核验通过，身份与数据保护检查无一失败"
    elif any(c["passed"] is False for c in paper_checks):
        acc_reason = "论文方法负责的能流有核验未通过"
    elif not paper_ok:
        acc_reason = "论文方法负责的能流有未核验项或无可核验项（未通过完整验收；数值可标注“未独立核验”后作为结论）"
    elif id_unverified and not blocked_by:
        acc_reason = ("身份检查未能运行（" + "、".join(id_unverified) + "），未通过完整验收；数值可标注“未独立核验”后作为结论")
    else:
        acc_reason = "论文方法核验通过，但身份或数据保护检查失败，不能确认数值由登记的论文方法产生且未改动数据：" + "、".join(blocked_by)
    eng_checks = [c for c in checks if c.get("computed_by") == "embedded_engine"]
    a["execution_eligibility"]["this_run"] = {"executed": True, "paper_method_accepted": accepted}
    dev = vx["deviation"]
    result = {"executed": True, "method_key": method_key, "condition": condition, "identity": identity, "inputs": inputs,
              "outputs": {"paper_method": {"carriers": paper_car, "converged": pm.get("converged"),
                                           "iterations": pm.get("iterations"), "dimension": pm.get("dimension")},
                          "converged_by_carrier": conv, "iterations_by_carrier": out.get("iterations"),
                          "n_rows": len(rows),
                          "max_abs_deviation_from_reference": dev,
                          "deviation_note_zh": "与平台存档参考解的逐元件最大偏差，只作参考；是否满足网络方程以 verification 为准"},
              "acceptance": {"paper_method_accepted": accepted, "paper_checks_all_passed": paper_ok,
                             "blocked_by_identity_or_guard_checks": blocked_by, "reason_zh": acc_reason,
                             "identity_checks_not_run": id_unverified,
                             "paper_checks_passed": sum(1 for c in paper_checks if c["passed"] is True),
                             "paper_checks_total": len(paper_checks),
                             "embedded_engine_checks_passed": sum(1 for c in eng_checks if c["passed"] is True),
                             "embedded_engine_checks_total": len(eng_checks),
                             "rule_zh": (m.get("verification_requirements") or {}).get("acceptance_zh")},
              "identity_checks": id_checks,
              "timing": {"entry_solve_s": out.get("solve_s"), "entry_wall_s": out.get("wall_s"),
                         "subprocess_wall_s": run["wall_s"], "total_wall_s": total_s, "guard_fingerprint_s": g["fingerprint_s"]},
              "environment": {"python": out.get("python"), "packages": out.get("versions")},
              "sandbox": sandbox, "fallback": "none"}
    if include_state:
        result["state"] = {car: v for car, v in vx["state"].items()}
    units = dict(base_units)
    units.update({"identity.source_kinds.*": "-", "identity.paper_solver_calls": "-", "timing.*": "s", "outputs.paper_method.iterations": "-", "outputs.paper_method.dimension": "-",
                  "outputs.iterations_by_carrier.*": "-", "outputs.iterations_by_carrier.electric_max_mismatch_pu": "p.u.",
                  "outputs.n_rows": "-", "acceptance.*": "-"})
    for k in dev:
        car, ck = k.split(".", 1)
        units[f"outputs.max_abs_deviation_from_reference.{k}"] = next(u for q, (c, u) in CANONICAL[car].items() if c == ck)
    if include_state:
        for car, mm in vx["state"].items():
            for ck in mm:
                units[f"state.{car}.{ck}.*"] = next(u for q, (c, u) in CANONICAL[car].items() if c == ck)
    bad_id = blocked_by
    status = "ok" if accepted else "warning"
    msg = (f"已执行方法包 {method_key}（{(m.get('paper') or {}).get('title', '')[:40]}…）工况 {condition}："
           f"论文方法负责 {paper_car}，收敛={pm.get('converged')}，迭代 {pm.get('iterations')}；"
           f"本次独立核验 论文方法 {result['acceptance']['paper_checks_passed']}/{len(paper_checks)} 项通过，"
           f"包内引擎 {result['acceptance']['embedded_engine_checks_passed']}/{len(eng_checks)} 项通过；子进程 {run['wall_s']:.2f} s")
    paper_failed = [c["name"] for c in paper_checks if c["passed"] is False]
    paper_unver = [c["name"] for c in paper_checks if c["passed"] is None and c.get("required", True)]
    if paper_failed:
        msg += "；论文方法结果有核验未通过（" + "、".join(paper_failed[:4]) + "），数值不能作为结论"
    elif not paper_checks:
        msg += "；论文方法负责的能流没有可运行的核验项，数值可作为结论返回，但须标注“未独立核验”"
    elif paper_unver:
        msg += ("；论文方法结果有 " + str(len(paper_unver)) + " 项未核验（" + "、".join(paper_unver[:4])
                + "），未通过完整验收；数值可作为结论返回，但须标注“未独立核验”并说明原因")
    if id_unverified:
        msg += "；身份检查未能运行（" + "、".join(id_unverified) + "），数值须标注“未独立核验”"
    if bad_id:
        msg += "；身份或数据保护检查未通过：" + ", ".join(bad_id) + "，论文方法结果不予验收，数值不能作为结论"
    blockers = (["身份或数据保护检查未通过：" + ", ".join(bad_id)] if bad_id else [])
    return E.envelope(tool, result, units=units, sources=srcs, paper=_paper_of(m), blockers_zh=blockers,
                      engine={"name": f"method_package:{method_key}", "kind": "method_package",
                              "version": "method.json sha256:" + str(identity["method_json_sha256"])[:16]},
                      evidence={"recorded_outcome": rec or None, "reproduction": m.get("reproduction"),
                                "ies134_verdict": (m.get("ies134_adaptation") or {}).get("verdict")},
                      applicability_=a, checks=checks, status=status, message_zh=msg, gate_checks=id_checks)


def _registry_comparison(m: dict, tree: dict) -> dict:
    """Exact comparison of a package tree {relpath: sha256} (method.json and __pycache__ excluded) with method.json."""
    files = m.get("files") or {}
    t = {f: h for f, h in tree.items() if f != "method.json"}
    unlisted = sorted(set(t) - set(files))
    missing = sorted(set(files) - set(t))
    changed = sorted(f for f in set(t) & set(files) if t[f] != files[f])
    return {"exact": not (unlisted or missing or changed), "unlisted": unlisted, "missing": missing, "changed": changed,
            "n_registered": len(files), "n_tree": len(t)}


def _uncovered_condition(m: dict, lib: dict, condition: str, allowed: list, why: str) -> dict:
    """Applicability of a refusal for a condition the migration record does not cover: the method's assessed model
    status (never '不适用' because of the coverage limit), execution eligibility conditional (eligible only within
    the covered conditions) or not_eligible if the method is not eligible at all."""
    key = m.get("method_key")
    a = AP.assess(lib, _method_problem(m), L.adaptations_zh(L.run_records(key)[1]) if key else None,
                  baseline=(m.get("ies134_adaptation") or {}).get("comparison_baseline"), package=PK.package_brief(key))
    base = a["execution_eligibility"]
    st = "conditional" if base["status"] in ("eligible", "conditional") else "not_eligible"
    a["execution_eligibility"] = dict(base, status=st, status_zh=AP.EXEC_ZH[st],
                                      reasons_zh=[f"condition not covered by migration record：{why}"] + base["reasons_zh"],
                                      covered_conditions=allowed,
                                      this_run={"executed": False, "condition": condition, "condition_covered": False})
    a["refusal_kind"] = "coverage"
    a["refusal_note_zh"] = "拒绝原因是迁移记录的覆盖范围，不是模型不适用；applicability.status 为该方法的模型适用性"
    return a


def _paper_of(m: dict) -> dict:
    p = m.get("paper") or {}
    return {"key": m.get("method_key"), "doi": p.get("doi"), "title": p.get("title"), "year": p.get("year"),
            "venue": p.get("venue"), "authors": (p.get("authors") or [])[:6]}


def list_algorithm_objects() -> dict:
    tool = "list_method_packages"
    pk = []
    srcs = []
    for key in PK.list_method_packages():
        m = PK.method_package(key) or {}
        ep = m.get("entry_point") or {}
        pk.append({"method_key": key, "title": (m.get("paper") or {}).get("title"), "doi": (m.get("paper") or {}).get("doi"),
                   "class": (m.get("library") or {}).get("class"), "carriers_by_paper_method": ep.get("carriers_by_paper_method"),
                   "carriers_by_embedded_engine": ep.get("carriers_by_embedded_engine"),
                   "executed_source_kind": (m.get("source") or {}).get("executed_kind"),
                   "author_code_used": bool(((m.get("source") or {}).get("kinds") or {}).get("author_code")),
                   "supported_conditions": (m.get("execution") or {}).get("supported_conditions"),
                   "information_condition": (m.get("reproduction") or {}).get("information_condition"),
                   "ies134_verdict": (m.get("ies134_adaptation") or {}).get("verdict"), "resource": f"p2e://method-packages/{key}"})
        srcs.append(paths.source(PK.method_package_dir(key) / "method.json", f"{key} 算法对象登记"))
    bl = []
    for bid in _baseline_ids():
        info = L.baseline_package(bid) or {}
        bl.append({"baseline_id": bid, "scenarios": _baseline_scenarios(bid), "validated": info.get("validated")})
    result = {"method_packages": pk, "class_baseline_packages": bl,
              "note_zh": "method_packages 由 run_method 调用；class_baseline_packages 由 run_class_baseline 调用；二者都在临时副本中以子进程执行"}
    return E.envelope(tool, result, sources=srcs, message_zh=f"{len(pk)} 个论文方法包，{len(bl)} 个类别基准包")
