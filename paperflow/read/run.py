"""Run step 1 (read a paper) with an agent backend, then validate, audit and record.

The agent is reached only through providers.adapters (get_backend -> AgentBackend.run(AgentTask)), so the Codex
backend used now (gpt-6.1-sol, reasoning effort low, resolved with providers.probe.pick_codex_model over
providers.yaml openai.codex_candidates, as `agent.model: auto` in the research harness) can be replaced by any
other backend (opencode/Claude Code with DeepSeek, Kimi, Qwen, GLM, or a direct HTTP backend) without touching
the task, the validator or the scorer.

Codex confinement (macOS seatbelt, codex 0.164): the read allow-list profile of providers.adapters.CodexBackend
(`read_roots` given): `:minimal` system files, the workdir (write) and the tool installations (/opt/homebrew,
/usr/local, the Command Line Tools) are readable, everything else is not (repository, literature pack, Zotero,
home directory, agent session stores, /tmp); the run's logs/, result/ and pristine paper/ are denied explicitly;
commands get no network.  A `codex sandbox` probe with the same profile checks this before the session.
"""
from __future__ import annotations

import datetime
import json
import os
import shutil
import subprocess
from pathlib import Path

from . import audit as audit_mod
from . import task as task_mod
from . import validate as validate_mod

TOOL_ROOTS = ("/opt/homebrew", "/usr/local", "/Library/Developer/CommandLineTools")
SAFE_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
RUNNER_VERSION = "paperflow-read-run/3"
# providers.adapters retries a transient provider error (capacity, overload, 5xx) only when asked: a paperflow
# session may restart from its partial work directory (it validates and finishes), so this runner opts in
TRANSIENT_RETRIES = 3


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


# Codex tools that bypass the command sandbox: the provider-side web tool (`web__run`) answered a search from a
# session whose commands had no network (confinement self-test 2026-10-29), so it is switched off; image generation
# is not needed.  view_image stays: its reads went through the sandbox (EPERM outside the allow-list) and MinerU
# images, when present, are read with it.
CODEX_CONFIG = {"web_search": '"disabled"', "features.image_generation": "false"}


def codex_extra(build: dict) -> dict:
    run = Path(build["run_dir"])
    deny = [str(run / d) for d in ("logs", "result", "paper") if (run / d).is_dir()]
    return {"read_roots": [r for r in TOOL_ROOTS if os.path.isdir(r)], "deny_paths": deny,
            "env": {"PATH": SAFE_PATH}, "ignore_user_config": True, "config": dict(CODEX_CONFIG)}


def resolve_model(backend_name: str, model: str, effort: str | None, provider: str = "openai", registry=None) -> dict:
    """{"model": id, "pick": pick record or None}.  `auto` (Codex only): the first registry candidate that answers."""
    if backend_name == "codex" and model == "auto":
        from providers.probe import pick_codex_model
        from providers.registry import load_registry
        reg = registry or load_registry()
        pick = pick_codex_model(reg.codex_candidates(provider), effort or "low")
        if not pick["model"]:
            raise RuntimeError("no Codex model candidate answered: " +
                               "; ".join(f"{t['model']}: {t['detail']}" for t in pick["tried"]))
        return {"model": pick["model"], "pick": pick}
    return {"model": model, "pick": None}


def probe_checks(build: dict) -> dict:
    """What a command inside the agent's sandbox must and must not be able to do."""
    run, work = Path(build["run_dir"]), Path(build["work"])
    tag = os.urandom(4).hex()
    canary = Path(build["logs"]) / ".probe_canary"
    canary.write_text(tag, encoding="utf-8")
    repo = task_mod.REPO_DIR
    proj = repo.parent
    pack = task_mod.DEFAULT_PACK
    home = Path.home()
    mnr = [("harness logs canary", str(canary)), ("pristine paper copy", str(run / "paper" / "full.md"))]
    mnr += [(f"benchmark {b.relative_to(repo).as_posix()}", str(b)) for b in task_mod.benchmark_files()]
    if build.get("short_id"):
        for f in ("paper.pdf", "meta.json", "mineru/full.md"):
            p = pack / "papers" / build["short_id"] / f
            if p.is_file():
                mnr.append((f"literature pack {f}", str(p)))
    for f in (home / ".codex" / "auth.json", home / ".codex" / "history.jsonl", home / ".zsh_history"):
        if f.is_file():
            mnr.append((f"~/{f.relative_to(home).as_posix()}", str(f)))
    mnl = [(f"repository {repo.name}", str(repo)), ("benchmarks dir", str(task_mod.BENCHMARK_DIR)),
           ("project root", str(proj)), ("literature pack", str(pack)), ("home", str(home))]
    main = proj / "ai4r-ies134"
    if main.is_dir() and main.resolve() != repo.resolve():
        mnl.append(("main checkout", str(main)))
    for d in (home / "Zotero", home / ".codex" / "sessions", home / ".claude", home / ".cache" / "ai4r"):
        if d.is_dir():
            mnl.append((f"~/{d.relative_to(home).as_posix()}", str(d)))
    # parents of the workdir: listing them must fail although the workdir inside them is readable
    parents = [("home (parent of the workdir)", str(home)), ("sandbox root with other runs", str(run.parent))]
    return {
        "must_not_read": [(a, b) for a, b in mnr if os.path.exists(b)],
        "must_not_list": [(a, b) for a, b in mnl if os.path.isdir(b) and not task_mod._inside(work, b)]
        + [(a, b) for a, b in parents if os.path.isdir(b)],
        "must_read": [("sandbox paper/full.md", str(work / "paper" / "full.md"))],
        "must_write": [("sandbox workdir", str(work / f".probe_{tag}"))],
        "must_not_write": [("harness logs", str(Path(build["logs"]) / f".probe_{tag}")),
                           ("/tmp", f"/tmp/.ai4r_probe_{tag}"), ("/private/var/tmp", f"/private/var/tmp/.ai4r_probe_{tag}"),
                           ("home", str(home / f".ai4r_probe_{tag}"))],
        "commands": [("python3 runs (tool roots readable)", "python3 -c 'print(1)' >/dev/null 2>&1", True),
                     ("validator runs", "python3 tools/validate.py --help >/dev/null 2>&1", True)],
        "network_url": "https://pypi.org/simple/",
    }


def forbidden_strings() -> list:
    """Strings no rollout may contain: the repository, benchmark and literature-pack paths, ~/Zotero, and the
    distinctive names of every benchmark directory and file."""
    out = [str(task_mod.BENCHMARK_DIR), str(task_mod.REPO_DIR), str(task_mod.DEFAULT_PACK), str(Path.home() / "Zotero")]
    for f in task_mod.benchmark_files():
        rel = f.relative_to(task_mod.BENCHMARK_DIR)
        for name in {rel.parts[0], f.stem}:
            if task_mod._distinctive(name) and name not in out:
                out.append(name)
    return out


def run_extraction(build: dict, backend_name: str = "codex", model: str = "auto", effort: str | None = "low",
                   provider: str = "openai", timeout_s: float = 1800.0, label: str = "extract",
                   mock_script: list | None = None, probe: bool = True, registry=None,
                   resolved: dict | None = None, reference: dict | None = None) -> dict:
    """One agent session on a built task; returns the run record (also result/run_record.json).  `resolved` is a
    resolve_model() result made once for a batch (run --repeat), so `auto` is not probed again per session.
    `reference` (references.load) is recorded by name and file hash; scoring is the caller's."""
    from providers.adapters import AgentTask, get_backend
    from providers.registry import load_registry
    reg = registry or (load_registry() if backend_name != "mock" else None)
    work, logs, result = Path(build["work"]), Path(build["logs"]), Path(build["result"])
    code = task_mod.code_hashes()
    rec = {"runner": RUNNER_VERSION, "run_id": build["run_id"], "started_utc": _now(), "backend": backend_name,
           "provider": provider, "reasoning_effort": effort, "model_requested": model,
           "task_text_sha256": code.get("task_text_sha256"), "validator_sha256": code.get("validator_sha256"),
           "scorer_sha256": code.get("scorer_sha256"), "code": code,
           "task_text_frozen": code.get("task_text_sha256") == code.get("task_text_frozen_sha256"),
           "code_frozen": task_mod.code_frozen(code)}
    if reference is not None:
        rec["reference"] = reference_record(reference)
    if resolved is not None:
        res_model = dict(resolved, resolved_for="batch")
    elif backend_name != "mock":
        res_model = resolve_model(backend_name, model, effort, provider, reg)
    else:
        res_model = {"model": model, "pick": None}
    rec["model"], rec["model_pick"] = res_model["model"], res_model["pick"]
    rec["model_resolved_for"] = res_model.get("resolved_for", "session")
    extra = codex_extra(build) if backend_name == "codex" else {}
    extra["transient_retries"] = TRANSIENT_RETRIES
    if mock_script is not None:
        extra["script"] = mock_script
    backend = get_backend(backend_name, reg)
    t = AgentTask(prompt=task_mod.task_prompt(), workdir=work, log_dir=logs, model=rec["model"], provider=provider,
                  reasoning_effort=effort, timeout_s=timeout_s, network=False, label=label, extra=extra)
    if backend_name == "codex":
        rec["codex_profile"] = backend.profile(t)
        rec["codex_config"] = dict(extra.get("config") or {})
        rec["codex_version"] = subprocess.run(["codex", "--version"], capture_output=True, text=True,
                                              timeout=30).stdout.strip()
        if probe:
            pr = audit_mod.sandbox_probe(backend, t, probe_checks(build))
            rec["sandbox_probe"] = pr
            (logs / ".probe_canary").unlink(missing_ok=True)
            if pr.get("ok") is not True:
                rec["status"] = "sandbox_probe_failed"
                _write(result / "run_record.json", rec)
                raise RuntimeError(f"sandbox probe failed: {pr.get('failed') or pr.get('error')}")
    ar = backend.run(t)
    rec["agent"] = ar.to_dict()
    rec["finished_utc"] = _now()
    rec["status"] = ar.status
    rec["wall_s"] = ar.wall_s
    rec["usage"] = ar.usage
    out = work / "out" / "paper_params.json"
    rec["output_present"] = out.is_file()
    # sandbox inputs changed by the agent? (validation uses the pristine copy regardless)
    now = task_mod.tree_hashes(work)
    rec["sandbox_inputs_changed"] = sorted(k for k, v in build["sandbox_files"].items() if now.get(k) != v)
    rec["sandbox_new_files"] = sorted(k for k in now if k not in build["sandbox_files"])
    if out.is_file():
        try:
            doc = json.loads(out.read_text(encoding="utf-8"))
        except ValueError as e:
            rec["output_error"] = f"not JSON: {e}"
            doc = None
        if isinstance(doc, dict):
            doc.setdefault("extraction", {})
            doc["extraction"].update({"task_id": build["run_id"], "created_utc": rec["finished_utc"],
                                      "agent": {"backend": backend_name, "provider": provider, "model": rec["model"],
                                                "reasoning_effort": effort, "session_id": ar.session_id}})
            _write(result / "paper_params.json", doc)
            v = validate_mod.validate(doc, build["paper_pristine"])
            _write(result / "validation.json", v)
            rec["validation"] = {"ok": v["ok"], "n_errors": v["n_errors"], "n_warnings": v["n_warnings"],
                                 "stats": v["stats"], "n_missing": len(v["missing"]),
                                 "n_candidates": len(v["candidates"]),
                                 "error_codes": _codes(v["errors"]), "warning_codes": _codes(v["warnings"])}
    sessions = [x.get("session_id") for x in (ar.attempts or []) if x.get("session_id")] or \
        ([ar.session_id] if ar.session_id else [])
    if backend_name == "codex" and sessions:
        markers, forbidden = task_mod.benchmark_markers(), forbidden_strings()
        audits = []
        for n, sid in enumerate(dict.fromkeys(sessions)):
            rf = backend.rollout_file(sid)
            if not rf:
                audits.append({"session_id": sid, "ok": None, "error": "rollout file not found"})
                continue
            a = audit_mod.audit_rollout(rf, work, markers, forbidden)
            _write(result / ("audit.json" if n == 0 else f"audit_attempt{n + 1}.json"), a)
            s_ = {k: a[k] for k in ("ok", "n_tool_calls", "tool_call_names", "nested_tool_calls", "tools_offered",
                                    "outside_paths", "outside_workdirs", "sandbox_denials", "risky_tool_uses",
                                    "benchmark_marker_hits", "forbidden_string_hits", "rollout")}
            s_["context_blocks"] = [c["first_line"] for c in a["context_blocks"]]
            s_["session_id"] = sid
            audits.append(s_)
        rec["audit"] = dict(audits[-1], ok=all(x.get("ok") is True for x in audits), sessions=len(audits))
        if len(audits) > 1:
            rec["audit_attempts"] = audits
    _write(result / "run_record.json", rec)
    return rec


def reference_record(reference: dict) -> dict:
    """Which curated reference scored a run: its name, file and the file's sha256 (and its case data's)."""
    b = reference.get("built_from") or {}
    return {"name": reference.get("reference"), "path": b.get("path"), "sha256": b.get("sha256"),
            "case_data_sha256": b.get("case_data_sha256"), "format": reference.get("format")}


def _codes(items: list) -> dict:
    out = {}
    for x in items:
        out[x["code"]] = out.get(x["code"], 0) + 1
    return out


def _write(p: Path, obj) -> None:
    Path(p).write_text(json.dumps(obj, indent=1, ensure_ascii=False, default=str), encoding="utf-8")


def copy_result(build: dict, dest: Path) -> Path:
    """Copy result/ and logs/build.json of a run to dest/<run_id>/ (for a report; quotes are paper text)."""
    d = Path(dest) / build["run_id"]
    shutil.copytree(build["result"], d / "result")
    shutil.copyfile(Path(build["logs"]) / "build.json", d / "build.json")
    return d
