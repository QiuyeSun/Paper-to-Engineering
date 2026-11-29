"""Research spec (contract/spec.yaml): loading, validation and @{placeholder} rendering.

A spec is the frozen contract of one bounded research run: hypothesis, allowed edit scope, metrics, dev/holdout
split, gates, budget, stop rules, agent backend/provider/model, the task text, the deterministic final
evaluation and the rule that maps its outcome to a conclusion.  Templates live in research/templates/.

Placeholders use @{name} (not {name}) so that shell snippets with ${VAR} survive.  Known names:
  run_id, run_dir, candidate, title, question_id, hypothesis, budget_min, agent_minutes,
  server, remote_root, remote_repo, remote_out (first/default server), deliverables, frozen, final_extra, task

Protocol zone.  `frozen.protocol_files` (repository paths, or {path, from} for a file kept outside the repository)
are copied into contract/protocol/ at init, together
with tools/jobrun.sh; the final evaluation runs those copies ($AI4R_PROTOCOL_DIR on the server and for local
steps), from the final tree built by the harness ($AI4R_FINAL_REPO): the frozen paths plus
`frozen.final_tree_extra`, the agent's declared edit zone that the evaluation needs (e.g. methods/rqa_m3; each entry
at least two path components deep, so the agent cannot add a top-level package or script next to the frozen
ones).  validate_spec rejects a final-eval command that would execute a script or module outside the protocol
files and the frozen paths.  `agent.deny_read` entries are repository-relative paths or glob patterns.
"""
from __future__ import annotations

import re
from pathlib import Path

SCHEMA = "ai4r-research-spec/1"
REQUIRED = ("schema", "run_id", "title", "question_id", "hypothesis", "allowed_edit_scope", "metrics", "data",
            "gates", "budget", "stop_rules", "agent", "task", "deliverables", "final_eval", "conclusion",
            "candidate", "frozen")
BACKENDS = ("codex", "claude", "opencode", "mock")
EXEC = ("COMPLETED", "TIMEOUT", "CRASH", "ENV_ERROR", "BUDGET_STOP", "SKIPPED_DEFERRED")
VALIDATION = ("PASS", "FAIL_REGRESSION", "FAIL_RESIDUAL", "FAIL_PLAUSIBILITY", "INPUT_INVALID", "NOT_EVALUATED")
CONCLUSION = ("SUPPORTED", "NO_ADVANTAGE", "NEGATIVE", "INCONCLUSIVE", "REPRODUCTION_INCOMPLETE",
              "DISCREPANCY_DOCUMENTED", "METHOD_DEFECT_FOUND", "ASSUMPTION_SENSITIVE", "METHOD_NOT_APPLICABLE",
              "DEGENERATE")
RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_PH = re.compile(r"@\{([A-Za-z_][A-Za-z0-9_]*)\}")
SERVER_ROUTES = ("direct", "broker")
_SCRIPT = re.compile(r"(?<![\w/.-])((?:\$\{?[A-Za-z_][A-Za-z0-9_]*\}?/)?[\w./~-]+\.(?:py|sh|m))(?![\w.])")
_MODULE = re.compile(r"\bpython3?(?:\s+-[A-Za-z]+)*\s+-m\s+([A-Za-z_][\w.]*)")
_VARPATH = re.compile(r"^\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?/(.*)$")


def load_spec(path) -> dict:
    import yaml
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def render(text: str, ctx: dict) -> str:
    """Replace @{name}; unknown names are left untouched (validate_spec reports them)."""
    return _PH.sub(lambda m: str(ctx[m.group(1)]) if m.group(1) in ctx else m.group(0), str(text))


def render_tree(obj, ctx: dict):
    if isinstance(obj, str):
        return render(obj, ctx)
    if isinstance(obj, list):
        return [render_tree(x, ctx) for x in obj]
    if isinstance(obj, dict):
        return {k: render_tree(v, ctx) for k, v in obj.items()}
    return obj


def default_server(spec: dict) -> str | None:
    servers = spec.get("servers") or {}
    return spec.get("default_server") or (next(iter(servers)) if servers else None)


def server_config(spec: dict, name: str) -> dict:
    """Per-run server dict for servers.py: root = <work_root>/<run_id>."""
    s = dict(spec["servers"][name])
    s["root"] = f"{s['work_root'].rstrip('/')}/{spec['run_id']}"
    s.setdefault("host", name)
    return s


def context(spec: dict, run_dir: Path) -> dict:
    from .timeline import AGENT_PHASES, phase_window
    run_dir = Path(run_dir).resolve()
    budget = float(spec["budget"]["wall_minutes"])
    a0, a1 = phase_window(budget, AGENT_PHASES)
    ctx = {"run_id": spec["run_id"], "run_dir": run_dir.as_posix(), "candidate": (run_dir / "candidate").as_posix(),
           "title": spec.get("title", ""), "question_id": spec.get("question_id", ""),
           "hypothesis": str(spec.get("hypothesis", "")).strip(), "budget_min": f"{budget:g}",
           "agent_minutes": f"{a1 - a0:.1f}"}
    srv = default_server(spec)
    if srv:
        s = server_config(spec, srv)
        ctx.update({"server": srv, "remote_root": s["root"], "remote_repo": f"{s['root']}/ai4r-ies134",
                    "remote_out": f"{s['root']}/out"})
    ctx["deliverables"] = "\n".join(f"  - {d}" for d in spec.get("deliverables", []))
    repo = (spec.get("frozen") or {}).get("candidate_repo", "ai4r-ies134")
    ctx["frozen"] = ", ".join(f"{repo}/{p}" for p in (spec.get("frozen") or {}).get("paths") or []) or "(none)"
    ctx["final_extra"] = ", ".join(f"{repo}/{p}" for p in (spec.get("frozen") or {}).get("final_tree_extra") or []) \
        or "(none)"
    return ctx


def _under(rel: str, roots) -> bool:
    rel = rel.lstrip("./") if rel.startswith("./") else rel
    return any(rel == r.rstrip("/") or rel.startswith(r.rstrip("/") + "/") for r in roots)


def protocol_entries(spec: dict) -> list[tuple[str, str]]:
    """frozen.protocol_files as [(path inside contract/protocol, source)]: a repository path (copied from the same
    path), or {path: <protocol path>, from: <absolute or repository-relative source>} for a protocol file kept
    outside the repository (e.g. a test split in the evidence tree)."""
    out = []
    for x in (spec.get("frozen") or {}).get("protocol_files") or []:
        if isinstance(x, dict):
            out.append((str(x.get("path", "")), str(x.get("from") or x.get("path", ""))))
        else:
            out.append((str(x), str(x)))
    return out


def final_eval_reference_errors(spec: dict) -> list[str]:
    """Scripts and modules a final-eval command would execute must be protocol files or frozen paths."""
    fz = spec.get("frozen") or {}
    frozen = [str(x).rstrip("/") for x in fz.get("paths") or []]
    proto = [d for d, _ in protocol_entries(spec)] + ["tools/jobrun.sh"]
    errs = []
    for i, st in enumerate(spec.get("final_eval") or []):
        cmd = st.get("command", "")
        cmd = " ".join(cmd) if isinstance(cmd, list) else str(cmd)
        for m in _SCRIPT.finditer(cmd):
            tok = m.group(1)
            v = _VARPATH.match(tok)
            if v:
                var, rest = v.group(1), v.group(2)
                if var == "AI4R_PROTOCOL_DIR":
                    if rest not in proto:
                        errs.append(f"final_eval[{i}]: {tok} is not a protocol file (frozen.protocol_files)")
                elif var in ("AI4R_FINAL_REPO",):
                    if not _under(rest, frozen):
                        errs.append(f"final_eval[{i}]: {tok} is outside frozen.paths")
                else:
                    errs.append(f"final_eval[{i}]: {tok} executes a file under ${var} (agent-controlled or data)")
            elif tok.startswith(("/", "~")):
                errs.append(f"final_eval[{i}]: {tok} is an absolute script path; use $AI4R_PROTOCOL_DIR")
            elif not _under(tok, frozen):
                errs.append(f"final_eval[{i}]: {tok} is neither a protocol file nor under frozen.paths")
        for m in _MODULE.finditer(cmd):
            top = m.group(1).split(".")[0]
            if not _under(top, frozen):
                errs.append(f"final_eval[{i}]: python -m {m.group(1)}: package {top} is not under frozen.paths")
    return errs


def validate_spec(spec: dict) -> list[str]:
    errs = []
    for k in REQUIRED:
        if k not in spec:
            errs.append(f"missing field: {k}")
    if errs:
        return errs
    if spec["schema"] != SCHEMA:
        errs.append(f"schema {spec['schema']!r} != {SCHEMA!r}")
    if not RUN_ID.match(str(spec["run_id"])):
        errs.append(f"run_id {spec['run_id']!r} must match {RUN_ID.pattern}")
    b = spec["budget"]
    try:
        if float(b["wall_minutes"]) <= 0:
            errs.append("budget.wall_minutes must be > 0")
    except (KeyError, TypeError, ValueError):
        errs.append("budget.wall_minutes missing or not a number")
    ag = spec["agent"]
    if ag.get("backend") not in BACKENDS:
        errs.append(f"agent.backend must be one of {BACKENDS}")
    for k in ("provider", "model"):
        if not ag.get(k):
            errs.append(f"agent.{k} missing")
    if int(ag.get("max_sessions", 1)) != 1:
        errs.append("agent.max_sessions must be 1 (the harness runs exactly one agent session per run)")
    route = (ag.get("options") or {}).get("server_route")
    if route is not None and route not in SERVER_ROUTES:
        errs.append(f"agent.options.server_route must be one of {SERVER_ROUTES}")
    if ag.get("backend") == "claude" and ag.get("network", True) and route == "direct":
        errs.append("agent.backend claude cannot use server_route direct (its sandbox carries no ssh); use broker")
    servers = spec.get("servers") or {}
    for name, s in servers.items():
        for k in ("work_root", "conda_sh", "env"):
            if k not in s:
                errs.append(f"servers.{name}.{k} missing")
        if "conda_sh" in s and "env" in s and any(st.get("where") == name for st in spec.get("final_eval") or []):
            from .servers import env_prefix_path     # final steps here run the env by its absolute prefix
            try:
                env_prefix_path(s)
            except ValueError as e:
                errs.append(f"servers.{name}: {e}")
    for i, st in enumerate(spec["final_eval"] or []):
        where = st.get("where", "local")
        if where != "local" and where not in servers:
            errs.append(f"final_eval[{i}].where={where!r} is neither 'local' nor a server")
        if not st.get("name") or not st.get("command"):
            errs.append(f"final_eval[{i}] needs name and command")
    c = spec["conclusion"]
    if c.get("source") not in ("T2", "overall", "validation_status", "decision"):
        errs.append("conclusion.source must be T2, overall, validation_status or decision")
    for v in list((c.get("map") or {}).values()) + [c.get("default", "INCONCLUSIVE")]:
        if v not in CONCLUSION:
            errs.append(f"conclusion value {v!r} not in {CONCLUSION}")
    fz = spec["frozen"]
    if fz.get("repo_policy", "fail") not in ("fail", "warn", "off"):
        errs.append("frozen.repo_policy must be fail, warn or off")
    for k in ("paths", "protocol_files"):
        if not isinstance(fz.get(k, []), list):
            errs.append(f"frozen.{k} must be a list of repository paths")
        for x in fz.get(k, []) if isinstance(fz.get(k, []), list) else []:
            if isinstance(x, dict) and k == "protocol_files":
                x = x.get("path", "")
                if not x:
                    errs.append("frozen.protocol_files: an entry {path, from} needs a path")
            if str(x).startswith(("/", "~")) or ".." in Path(str(x)).parts:
                errs.append(f"frozen.{k}: {x!r} must be a relative path inside the repository")
    extra = fz.get("final_tree_extra", [])
    if not isinstance(extra, list):
        errs.append("frozen.final_tree_extra must be a list of repository paths")
    else:
        for x in extra:
            parts = Path(str(x).strip("/")).parts
            if str(x).startswith(("/", "~")) or ".." in parts or len(parts) < 2:
                errs.append(f"frozen.final_tree_extra: {x!r} must be a relative path at least two levels deep "
                            "(e.g. methods/rqa_m3): a top-level entry could shadow a frozen package")
    for k in ("exclude",):
        if not isinstance(spec["candidate"].get(k, []), list):
            errs.append(f"candidate.{k} must be a list of repository paths")
    if not isinstance(spec["candidate"].get("files", {}), dict):
        errs.append("candidate.files must map candidate paths to repository files")
    if not isinstance(ag.get("deny_read", []), list):
        errs.append("agent.deny_read must be a list of repository paths")
    errs += final_eval_reference_errors(spec)
    if not isinstance(spec["candidate"].get("copy_repo", []), list):
        errs.append("candidate.copy_repo must be a list of repository paths")
    ctx = context(spec, Path("."))
    for m in _PH.finditer(str(spec)):
        if m.group(1) not in ctx and m.group(1) != "task":
            errs.append(f"unknown placeholder @{{{m.group(1)}}}")
    return sorted(set(errs))
