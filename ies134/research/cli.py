"""python -m ies134.research init|preflight|run|finalize|status  (bounded research runs; research/README.md).

    init       research/<run_id>/{contract,candidate,logs,report} from a spec template; contract/protocol holds the
               final-evaluation scripts, split files and jobrun.sh; contract hashes
    preflight  starts the clock: spec, backend, servers, code sync (sha256-verified), hashes, content-hash baselines
               of the watched server paths; holdout secrecy (secrecy.py): read sandbox present and probed, nothing
               the agent can read - locally or on a server - holds the salt or a holdout-enriched list; freezes the
               spec
    run        the agent window is marked on every server (procaudit); exactly one agent session confined to
               candidate/, killed at the candidate-freeze mark (and on any interruption); the run's server jobs are
               stopped and every server is audited for processes that survived the window; candidate freeze; a final tree is built from the
               frozen paths (init hashes) plus the declared edit zone (frozen.final_tree_extra, freeze hashes) and
               contract/protocol, pushed to each server and verified file by file; then the deterministic final
               evaluation runs from that tree only (nothing else the agent wrote is on its code path)
    finalize   re-checks every hash, the write scope (content hashes, locally and on the servers; the servers are
               also checked before the final evaluation), the server copies, the final tree and the server process
               audits (freeze, before and after the final evaluation; fail closed), maps the
               result to the three status fields, writes report/report.{json,md}; housekeeping options
"""
from __future__ import annotations

import argparse
import fnmatch
import glob
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

from . import contract, finaleval, report, secrecy, servers
from .spec import (context, default_server, load_spec, protocol_entries, render, render_tree, server_config,
                   validate_spec)
from .timeline import AGENT_PHASES, RunLock, RunState, now_iso, phase_window, write_json

REPO_DIR = Path(__file__).resolve().parents[2]
TEMPLATES = REPO_DIR / "research" / "templates"
DEFAULT_ROOT = REPO_DIR / "research"
HARNESS_LOGS = ("state.json", "telemetry.jsonl", ".harness.lock", "agent_result.json", "candidate_init.json",
                "candidate_freeze.json", "scope_local.json", "final_eval.json", "preflight.json",
                "remote_frozen.json", "remote_kill.json", "final_tree.json", "holdout_scan.json", "broker.jsonl",
                "redaction.json", "candidate_repo_manifest.json", "leak_scan.json", "sandbox_probe.json",
                "scope_baseline", "scope_final_precheck.json", "process_audit.json")


def _providers():
    if str(REPO_DIR) not in sys.path:
        sys.path.insert(0, str(REPO_DIR))
    from providers import adapters, registry
    return adapters, registry


def _set(spec: dict, dotted: str) -> None:
    import yaml
    key, _, val = dotted.partition("=")
    d = spec
    parts = key.split(".")
    for p in parts[:-1]:
        d = d.setdefault(p, {})
    d[parts[-1]] = yaml.safe_load(val)


def _run_dir(a) -> Path:
    return (Path(a.root) / a.run_id).resolve()


def _frozen_policies(spec: dict) -> dict:
    return {"contract": "fail", "candidate_frozen": "fail",
            "repo_frozen": spec["frozen"].get("repo_policy", "fail")}


def _servers(spec: dict) -> dict:
    return {n: server_config(spec, n) for n in (spec.get("servers") or {})}


def _cand_repo(spec: dict) -> str:
    return spec["frozen"].get("candidate_repo", "ai4r-ies134")


def _route(spec: dict) -> str:
    ag = spec["agent"]
    return (ag.get("options") or {}).get("server_route") or ("broker" if ag["backend"] == "claude" else "direct")


def _remote_frozen(spec: dict, srv: dict) -> tuple[dict, bool, str]:
    """Remote sha256 of the frozen subtrees inside the agent-synced repo copy: (files, ok, error)."""
    man, err, ok = servers.remote_manifest(srv, ["ai4r-ies134"])
    pre = [f"ai4r-ies134/{p.rstrip('/')}" for p in spec["frozen"].get("paths", [])]
    return {k: v for k, v in man.items() if any(k == x or k.startswith(x + "/") for x in pre)}, ok, err


def _watch_roots(spec: dict, run_dir: Path) -> tuple[dict, list, dict]:
    """Local roots to snapshot for the write-scope check: the run dir (minus candidate/ and logs/) and any
    spec.allowed_edit_scope.watch_local entries {path, exclude, policy} (relative to the repository)."""
    roots, excl, pol = {"run": run_dir}, {"run": ["candidate", "logs"]}, {"run": "fail"}
    for i, w in enumerate((spec.get("allowed_edit_scope") or {}).get("watch_local") or []):
        lab = f"watch{i}"
        roots[lab] = (REPO_DIR / w["path"]).resolve()
        excl[lab] = list(w.get("exclude", []))
        pol[lab] = w.get("policy", "fail")
    return roots, excl, pol


def _srv_cfg(spec: dict, run_dir: Path) -> dict:
    cfg = {"run_id": spec["run_id"], "default": default_server(spec),
           "local_parts": {"ai4r-ies134": f"../{_cand_repo(spec)}", "tools": "."},
           "servers": {n: {k: v for k, v in s.items() if k != "watch"} for n, s in _servers(spec).items()}}
    if _route(spec) == "broker":
        cfg.update(mode="broker", broker_dir="../.srvq")
    return cfg


def _copy_into(src: Path, dst: Path, ignore=None) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        shutil.copytree(src, dst, ignore=ignore)
    else:
        shutil.copy2(src, dst)


# ----------------------------------------------------------------------------- init
def cmd_init(a) -> int:
    import yaml
    spec = load_spec(a.spec)
    spec["run_id"] = a.run_id
    for kv in a.set or []:
        _set(spec, kv)
    errs = validate_spec(spec)
    if errs:
        print("spec errors:\n  " + "\n  ".join(errs))
        return 2
    run_dir = _run_dir(a)
    if run_dir.exists() and any(run_dir.iterdir()):
        if not a.force:
            print(f"{run_dir} exists (use --force to replace it)")
            return 2
        contract.make_writable(run_dir)
        shutil.rmtree(run_dir)
    for d in ("contract", "candidate", "logs", "report"):
        (run_dir / d).mkdir(parents=True, exist_ok=True)
    ctx = context(spec, run_dir)
    spec = render_tree(spec, ctx)
    ctx["task"] = spec["task"].strip()
    tpl = Path(spec["agent"].get("prompt_template") or TEMPLATES / "task_prompt.txt")
    tpl = tpl if tpl.is_absolute() else REPO_DIR / tpl
    prompt = render(tpl.read_text(encoding="utf-8"), ctx)
    (run_dir / "contract" / "spec.yaml").write_text(
        "# Frozen research contract (written by `python -m ies134.research init`; read-only after preflight)\n"
        + yaml.safe_dump(spec, sort_keys=False, allow_unicode=True, width=110), encoding="utf-8")
    (run_dir / "contract" / "task_prompt.txt").write_text(prompt, encoding="utf-8")
    for rel in (spec.get("data") or {}).get("contract_files") or []:   # frozen data files
        src = Path(rel) if Path(rel).is_absolute() else REPO_DIR / rel
        if not src.is_file():
            print(f"data.contract_files: {src} not found")
            return 2
        (run_dir / "contract" / "data").mkdir(exist_ok=True)
        shutil.copy2(src, run_dir / "contract" / "data" / src.name)
    # protocol zone: final-evaluation scripts, split files, jobrun.sh (the final evaluation runs these copies)
    proto = run_dir / "contract" / "protocol"
    missing_proto = []
    for rel, srcrel in protocol_entries(spec):
        src = Path(os.path.expanduser(srcrel))
        src = src if src.is_absolute() else REPO_DIR / srcrel
        if not src.is_file():
            missing_proto.append(srcrel)
            continue
        _copy_into(src, proto / rel)
    if missing_proto:
        print(f"frozen.protocol_files not found: {', '.join(missing_proto)}")
        return 2
    _copy_into(TEMPLATES / "jobrun.sh", proto / "tools" / "jobrun.sh")
    # candidate workspace: repository copy (minus excluded paths) + extra files + server tools
    cand = run_dir / "candidate"
    repo_copy = cand / _cand_repo(spec)
    excl = [str(x).rstrip("/") for x in spec["candidate"].get("exclude") or []]
    copied, missing = [], []

    def ignore(dirpath, names):
        relbase = Path(dirpath).resolve().relative_to(REPO_DIR).as_posix()
        out = {n for n in names if n in ("__pycache__", ".pytest_cache") or n.endswith(".pyc")}
        for n in names:
            rel = f"{relbase}/{n}" if relbase != "." else n
            if any(rel == e or rel.startswith(e + "/") for e in excl):
                out.add(n)
        return out

    for rel in spec["candidate"].get("copy_repo", []):
        src, dst = REPO_DIR / rel, repo_copy / rel
        if not src.exists():
            missing.append(rel)
            continue
        if any(rel.rstrip("/") == e for e in excl):
            continue
        _copy_into(src, dst, ignore=ignore if src.is_dir() else None)
        copied.append(rel)
    for dst_rel, src_rel in (spec["candidate"].get("files") or {}).items():
        src = REPO_DIR / src_rel
        if not src.is_file():
            print(f"candidate.files: {src} not found")
            return 2
        _copy_into(src, cand / dst_rel)
    tools = cand / "tools"
    tools.mkdir(exist_ok=True)
    shutil.copy2(Path(servers.__file__), tools / "srv.py")
    shutil.copy2(TEMPLATES / "jobrun.sh", tools / "jobrun.sh")
    (tools / "servers.json").write_text(json.dumps(_srv_cfg(spec, run_dir), indent=1), encoding="utf-8")
    (cand / "TASK.txt").write_text(prompt, encoding="utf-8")
    # state and hashes
    st = RunState(run_dir)
    st.data = {"run_id": spec["run_id"], "created": now_iso(), "budget_min": float(spec["budget"]["wall_minutes"]),
               "spec_sha256": contract.sha256_file(run_dir / "contract" / "spec.yaml"),
               "agent": {k: spec["agent"].get(k) for k in ("backend", "provider", "model", "reasoning_effort")},
               "server_route": _route(spec),
               "candidate_copy": {"copied": copied, "missing": missing, "excluded": excl}}
    groups = contract.contract_groups(run_dir, spec["frozen"], REPO_DIR)
    write_json(run_dir / "contract" / "hashes.json", {"created": now_iso(), "groups": groups,
                                                       "summary": contract.summarize(groups)})
    st.data["contract_digests"] = contract.summarize(groups)
    write_json(run_dir / "logs" / "candidate_init.json", contract.hash_paths(cand, ["."]))
    st.save()
    st.event("init", copied=copied, missing=missing)
    print(f"initialised {run_dir}")
    print(f"  candidate repo copy: {', '.join(copied)}" + (f" (missing: {', '.join(missing)})" if missing else ""))
    for g, s in contract.summarize(groups).items():
        print(f"  {g:17s} {s['n_files']:4d} files  {s['digest'][:16]}")
    return 0


# ----------------------------------------------------------------------------- preflight
def _check(rows: list, name: str, ok, detail="", blocking=True) -> None:
    rows.append({"check": name, "status": "OK" if ok else ("FAIL" if blocking else "WARN"), "detail": detail})


def cmd_preflight(a) -> int:
    run_dir = _run_dir(a)
    spec = load_spec(run_dir / "contract" / "spec.yaml")
    st = RunState(run_dir)
    if st.has_checkpoint("agent_started") or st.has_checkpoint("candidate_frozen"):
        print("an agent session has already started: preflight cannot be repeated (it would reset the server "
              "baselines); start a new run_id")
        return 2
    if st.has_checkpoint("spec_frozen") and not a.force:
        print("preflight already done (spec frozen); use --force to repeat the checks")
        return 2
    adapters, registry = _providers()
    rows = []
    with RunLock(run_dir):
        st.start_clock()
        st.phase_start("preflight")
        errs = validate_spec(spec)
        _check(rows, "spec valid", not errs, "; ".join(errs))
        hashes = json.loads((run_dir / "contract" / "hashes.json").read_text(encoding="utf-8"))
        now = contract.contract_groups(run_dir, spec["frozen"], REPO_DIR)
        chk = contract.check(hashes["groups"], now, _frozen_policies(spec))
        _check(rows, "contract hashes unchanged since init", chk["ok"],
               f"failed {chk['failed_groups']} warned {chk['warned_groups']}")
        ag = spec["agent"]
        reg = registry.load_registry()
        backend = adapters.get_backend(ag["backend"], reg)
        ok, ver = backend.available()
        _check(rows, f"agent backend {ag['backend']} (server route {_route(spec)})", ok, ver)
        if ag["backend"] == "codex" and ag["provider"] == "openai":
            from providers.probe import codex_login_status
            login = codex_login_status() or ""
            _check(rows, "codex login", "Logged in" in login, login)
        elif ag["backend"] != "mock" and ag["provider"] not in ("anthropic",):
            var = reg.key_env_set(ag["provider"])
            _check(rows, f"{ag['provider']} key variable", var is not None, var or "none of "
                   + ", ".join(reg.provider(ag["provider"])["key_env"]))
        model, codex_pick = ag["model"], None
        if ag["backend"] == "codex":
            # A live one-word turn: which model ids a ChatGPT plan serves changes over time. `auto` takes the first
            # registry candidate that answers ($AI4R_CODEX_MODEL replaces the list); an explicit model is only checked.
            from providers.probe import pick_codex_model
            cands = reg.codex_candidates(ag["provider"]) if model == "auto" else [model]
            pick = pick_codex_model(cands, ag.get("reasoning_effort") or "low")
            codex_pick = pick
            model = pick["model"] or model
            st.data["agent_model"] = pick["model"]
            st.save()
            _check(rows, "codex model answers a one-word turn" + (" (agent.model auto)" if ag["model"] == "auto" else ""),
                   pick["model"] is not None, (f"{pick['model']}" if pick["model"] else "none of ")
                   + "; ".join(f"{t['model']}: {t['detail']}" for t in pick["tried"] if not t["ok"])
                   + ("" if pick["model"] or ag["model"] == "auto" else " (set agent.model: auto to try the registry's "
                                                                       "codex_candidates)"))
        elif model == "auto":
            _check(rows, "agent.model auto", False, "auto is resolved only for the codex backend; name a model")
        if ag["backend"] != "mock" and model != "auto":
            try:
                reg.resolve_model(model, ag["provider"])
                _check(rows, "model in provider registry", True, f"{ag['provider']}/{model}")
            except KeyError as e:
                _check(rows, "model in provider registry", False, str(e), blocking=False)
        remote = {}
        npz_sha = (spec.get("data") or {}).get("inputs_npz_sha256")
        for name, srv in _servers(spec).items():
            inf = servers.info(srv)
            good = inf.get("reachable") and inf.get("env_ok") == "1" and all(
                inf.get(f"has_{t}") == "1" for t in ("flock", "timeout", "setsid"))
            _check(rows, f"server {name} reachable, env {srv['env']}, flock/timeout/setsid", bool(good),
                   ", ".join(f"{k}={v}" for k, v in inf.items() if k in ("host", "nproc", "load", "disk_free",
                                                                            "python", "octave", "slot_dir", "error")))
            if srv.get("inputs_npz") and npz_sha:
                _check(rows, f"server {name} inputs npz sha256", inf.get("npz_sha256") == npz_sha,
                       f"{srv['inputs_npz']}: {inf.get('npz_sha256')}")
            parts = {"ai4r-ies134": str(run_dir / "candidate" / _cand_repo(spec)),
                     "tools": str(run_dir / "candidate" / "tools")}
            d = servers.dirs(srv)                         # a fresh run (no agent has started): no stale outputs
            servers.kill_jobs(srv)
            servers.ssh(srv["host"], "rm -rf " + " ".join(servers.rpath(d[k]) for k in
                                                          ("out", "final_repo", "final_protocol", "final_out")),
                        timeout=120)
            sy = servers.sync(srv, parts)
            _check(rows, f"server {name} code sync (sha256 per file)", sy["ok"],
                   f"{sy['n_files']} files, mismatched {len(sy['mismatched'])}, missing {len(sy['missing_remote'])}"
                   + (f", error {sy.get('error')}" if sy.get("error") else ""))
            frozen, fok, ferr = _remote_frozen(spec, srv)
            _check(rows, f"server {name} frozen-file baseline", fok, ferr[-200:])
            base, berr = servers.scope_manifest(srv)
            marker = _save_baseline(run_dir, name, base) if base is not None else None
            _check(rows, f"server {name} write-scope baseline (content-hash manifest of the watched paths)",
                   marker is not None, (f"{base.get('n_entries')} entries, {base.get('bytes_hashed', 0) / 1e9:.2f} GB "
                                        f"in {base.get('seconds')} s" if base else f"failed: {berr}"))
            forb = (spec.get("protocol") or {}).get("server_forbidden_names") or []
            if forb:
                fn = servers.find_named(srv, forb, (spec.get("protocol") or {}).get("server_search_root",
                                                                                    "~/code/ai4r-ies134"))
                _check(rows, f"server {name}: no copy of the holdout files readable outside this run", fn["ok"] is True,
                       ("found " + ", ".join(fn["found"][:5])) if fn["found"] else fn.get("error", ""))
            remote[name] = {"info": inf, "sync": {k: v for k, v in sy.items() if k != "manifest"},
                            "frozen": frozen, "baseline": marker}
        extra, rr = _agent_extra(spec, run_dir)
        _secrecy_checks(rows, spec, run_dir, adapters, registry, extra, rr)
        dd = _dropped_deny(spec, run_dir)
        _check(rows, "agent.deny_read entries usable (none contains the candidate)", not dd, ", ".join(dd))
        write_json(run_dir / "logs" / "remote_frozen.json",
                   {n: {"scope_baseline": r["baseline"], "frozen": r["frozen"]} for n, r in remote.items()})
        st.data["remote_home"] = {n: r["info"].get("home") for n, r in remote.items()}
        failed = [r for r in rows if r["status"] == "FAIL"]
        out = {"time": now_iso(), "checks": rows, "contract_check": chk,
               "servers": {n: {"info": r["info"], "sync": r["sync"]} for n, r in remote.items()},
               "codex_model_probe": codex_pick, "ok": not failed}
        write_json(run_dir / "logs" / "preflight.json", out)
        txt = [f"preflight {spec['run_id']} at {now_iso()}"]
        txt += [f"  {r['status']:4s} {r['check']}: {r['detail']}" for r in rows]
        (run_dir / "report" / "preflight.txt").write_text("\n".join(txt) + "\n", encoding="utf-8")
        print("\n".join(txt))
        st.data["preflight_ok"] = not failed
        st.phase_end("preflight", "ok" if not failed else "failed")
        if failed:
            return 2
        st.phase_start("freeze_spec")
        n = contract.make_readonly(run_dir / "contract")
        st.phase_end("freeze_spec", "ok", files_read_only=n)
        st.checkpoint("spec_frozen", spec_sha256=st.data["spec_sha256"])
    return 0


def _save_baseline(run_dir: Path, name: str, man: dict) -> dict:
    """Store a server's scope manifest locally (the server is agent-writable, so the baseline lives with the
    harness): logs/scope_baseline/<server>.json.gz; returns {file, digest, n_entries}."""
    import gzip
    d = run_dir / "logs" / "scope_baseline"
    d.mkdir(exist_ok=True)
    raw = json.dumps(man, sort_keys=True).encode()
    with gzip.open(d / f"{name}.json.gz", "wb") as f:
        f.write(raw)
    return {"file": f"logs/scope_baseline/{name}.json.gz", "digest": hashlib.sha256(raw).hexdigest(),
            "n_entries": man.get("n_entries")}


def _load_baseline(run_dir: Path, rec) -> dict | None:
    import gzip
    if not isinstance(rec, dict) or not rec.get("file"):
        return None
    p = run_dir / rec["file"]
    try:
        raw = gzip.decompress(p.read_bytes())
    except OSError:
        return None
    if hashlib.sha256(raw).hexdigest() != rec.get("digest"):
        return None                                  # tampered or truncated: unverifiable
    return json.loads(raw)


def _agent_extra(spec: dict, run_dir: Path) -> tuple[dict, dict | None]:
    """Backend options of the agent session: deny paths, server route and, for the Codex read allow-list, the
    read roots.  Returns (extra, read-root record or None)."""
    ag = spec["agent"]
    extra = dict(ag.get("options") or {})
    extra["server_route"] = _route(spec)
    extra["deny_paths"] = _deny_paths(spec, run_dir)
    rr = None
    if secrecy.read_policy(spec) == "allowlist":
        rr = secrecy.read_roots(spec, run_dir, REPO_DIR)
        extra["read_roots"] = rr["roots"]
    return extra, rr


def _secrecy_checks(rows: list, spec: dict, run_dir: Path, adapters, registry, extra: dict, rr) -> None:
    """Preflight checks that the holdout is unreadable for the agent: read sandbox present, probed, and nothing it
    can read (locally and on the servers) holds the salt or a holdout-enriched list (secrecy module)."""
    ag, pr = spec["agent"], spec.get("protocol") or {}
    secret = secrecy.secret_study(spec)
    pol = secrecy.read_policy(spec)
    override = bool((ag.get("options") or {}).get("allow_unsandboxed_reads"))
    rec = {"read_policy": pol, "secret_study": secret}
    if secret:
        good = pol == "allowlist"
        _check(rows, f"agent read sandbox ({ag['backend']}, read_policy {pol}): enumerable read scope for a study "
                     f"with a secret holdout", good,
               "Codex allow-list" if good else ("no read sandbox: allowed by agent.options.allow_unsandboxed_reads"
                                                if override else "refused: no read sandbox (use backend codex with "
                                                "read_policy allowlist, or set agent.options.allow_unsandboxed_reads "
                                                "explicitly)"), blocking=not override)
    if rr is not None:
        rec["read_roots"] = rr
        _check(rows, "agent read roots", not rr["errors"],
               "; ".join(rr["errors"]) or f"{len(rr['roots'])} roots: " + ", ".join(rr["roots"]))
        if ag["backend"] == "codex":
            backend = adapters.get_backend("codex", registry.load_registry())
            task = adapters.AgentTask(prompt="", workdir=run_dir / "candidate", log_dir=run_dir / "logs",
                                      model=ag["model"], provider=ag["provider"], network=bool(ag.get("network", True)),
                                      extra=extra)
            probe = secrecy.codex_probe(backend, task, run_dir, rr, extra["deny_paths"]) \
                if backend.available()[0] else {"ok": None, "error": "codex not available"}
            rec["probe"] = probe
            write_json(run_dir / "logs" / "sandbox_probe.json", probe)
            _check(rows, "codex sandbox probe (protocol copies, agent transcripts and the repository unreadable; "
                         "candidate writable)", probe.get("ok") is True,
                   (f"{probe.get('n_checks')} checks ok" if probe.get("ok") else
                    f"failed {probe.get('failed', [])[:5]} {probe.get('error', '')}"))
    if pr.get("server_forbidden_names") and pol != "allowlist":
        lf = _local_forbidden(spec, run_dir)
        _check(rows, "local: no copy of the holdout files readable by the agent (outside the deny paths)",
               lf["ok"], ("found " + ", ".join(lf["found"][:5])) if lf["found"] else "")
    if pr.get("holdout_list"):
        ex = secrecy.split_exposure(spec, run_dir, REPO_DIR)
        _check(rows, "holdout split never revealed and never in git (commit-reveal registry, git objects)",
               ex["ok"] is True, ex["detail"])
        sec = secrecy.holdout_secret(spec, run_dir)
        if sec.get("error"):
            _check(rows, "leak scan: holdout list readable for the harness", False, sec["error"])
        else:
            rec["since"] = sec["since"]
            if pol == "allowlist" and rr is not None:
                roots, scope_complete = rr["writable"] + [str(run_dir / "candidate")], True
            else:                                    # no enumerable scope: what we can name, flagged incomplete
                roots = [str(run_dir / "candidate"), str(REPO_DIR)] + [str(p) for x in ag.get("read_roots") or []
                                                                      for p in secrecy.expand(x)]
                scope_complete = False
            excl = list(extra["deny_paths"])
            if ag["backend"] == "codex":             # what Codex itself puts into the model's context
                ci = secrecy.codex_inputs(run_dir / "candidate")
                rec["codex_inputs"] = ci
                roots += ci["roots"]
                excl += ci["exclude"]
            from concurrent.futures import ThreadPoolExecutor
            srvs = _servers(spec)
            with ThreadPoolExecutor(max_workers=1 + len(srvs)) as ex:       # the scans run side by side
                fut_loc = ex.submit(secrecy.local_scan, sec, roots, excl, spec)
                futs = {n: ex.submit(servers.leak_scan, srv, secrecy.remote_cfg(sec, spec)) for n, srv in srvs.items()}
                loc = secrecy.judge(fut_loc.result(), sec, spec)
                got = {n: f.result() for n, f in futs.items()}
            # scope_complete: whether the agent's read scope could be enumerated (allow-list); judge()'s own
            # 'complete' (the scan was not stopped by its budget) is kept as it is
            loc.update(roots=roots, scope_complete=scope_complete)
            rec["local"] = loc
            _check(rows, "leak scan, local (files the agent can read changed since the secret existed: no salt, no "
                         "holdout-enriched list)", loc["ok"] is True,
                   _leak_detail(loc) + ("" if scope_complete else " [scope not enumerable: incomplete]"))
            rec["servers"] = {}
            for name, (res, err) in got.items():
                j = secrecy.judge(res, sec, spec)
                if res is None:
                    j["error"] = err
                rec["servers"][name] = j
                rcfg = secrecy.remote_cfg(sec, spec)
                roots_s = ", ".join(rcfg["roots"]) + (" + discovered" if rcfg.get("discover") else "")
                _check(rows, f"leak scan, server {name} ({roots_s})", j["ok"] is True,
                       _leak_detail(j) if res is not None else f"scan failed: {err}")
    write_json(run_dir / "logs" / "leak_scan.json", rec)


def _leak_detail(j: dict) -> str:
    disc = j.get("discovered_roots") or []
    extra = (f"; discovered roots {disc[:6]}" if disc else "") + \
        (f"; {len(j.get('followed_links') or [])} link target(s) added" if j.get("followed_links") else "")
    if j.get("ok"):
        return (f"{j.get('n_files_scanned')} files, {(j.get('bytes_scanned') or 0) / 1e9:.2f} GB in {j.get('seconds')} s"
                + extra)
    if j.get("ok") is None and not j.get("salt_hits") and not j.get("holdout_files"):
        why = []
        if j.get("n_unverifiable"):
            why.append(f"{j['n_unverifiable']} entries owned by this user (or failing with another error) could not "
                       f"be read, e.g. {j.get('unverifiable', [])[:3]} - the agent could chmod and read them; make "
                       "them readable, remove them, or exclude them explicitly (protocol.leak_scan.server_exclude)")
        inc = j.get("incomplete") or []
        disc = [x for x in inc if x.get("path") == "(root discovery)"]
        if disc:                                     # the roots themselves may be incomplete (hostscan.discover_roots)
            why.append(f"root discovery incomplete: {disc[0]['reasons'][:2]}")
        n_files = int(j.get("n_incomplete") or 0) - len(disc)
        if n_files > 0:
            why.append(f"{n_files} files could not be read completely (truncated/corrupt archive, encrypted "
                       f"member, undecodable compression or a cap), e.g. "
                       f"{[(x['path'], x['reasons'][:1]) for x in inc if x not in disc][:3]}")
        if j.get("complete") is False:
            why.append(f"the scan stopped before it was complete ({j.get('budget_exceeded')}): raise "
                       "protocol.leak_scan.max_seconds / max_total_bytes or exclude trees explicitly")
        return "unverifiable: " + "; ".join(why or ["scan result missing"]) + extra
    return f"salt in {j.get('salt_hits', [])[:3]}; holdout-enriched {[(f['path'], f['holdout_hits']) for f in j.get('holdout_files', [])[:3]]}"


# ----------------------------------------------------------------------------- run
def _deny_paths(spec: dict, run_dir: Path) -> list:
    """Paths the agent may neither read nor write: the run's protocol zone (contract/, logs/, report/), the same
    directories of every other run under the same root (their contract/protocol holds copies of the split), and
    agent.deny_read (repository-relative, glob patterns allowed, or absolute; entries that do not exist on this
    machine are skipped).  A deny entry that contains the run's candidate/ is dropped (it would block the agent's
    workspace) and reported by preflight."""
    run_dir = Path(run_dir).resolve()
    out = [run_dir / "contract", run_dir / "logs", run_dir / "report"]
    for other in sorted(run_dir.parent.glob("*/")):
        if other.resolve() != run_dir and (other / "contract").is_dir():
            out += [other / d for d in ("contract", "logs", "report") if (other / d).exists()]
    for x in spec["agent"].get("deny_read") or []:
        pat = str(x)
        base = Path(os.path.expanduser(pat)) if Path(os.path.expanduser(pat)).is_absolute() else REPO_DIR / pat
        if any(c in pat for c in "*?["):
            out += [Path(g) for g in sorted(glob.glob(str(base)))]
        elif base.exists():
            out.append(base)
    out += [Path(p) for p in sorted(glob.glob(str(REPO_DIR.parent / "design_*")))]    # evidence trees
    cand = (run_dir / "candidate").resolve()
    res, seen = [], set()
    for q in [Path(x).resolve() for x in out] + [Path(x) for x in secrecy.agent_state_paths()]:
        if q == cand or q in cand.parents or str(q) in seen:
            continue
        seen.add(str(q))
        res.append(str(q))
    return res


def _dropped_deny(spec: dict, run_dir: Path) -> list:
    cand = (Path(run_dir) / "candidate").resolve()
    bad = []
    for x in spec["agent"].get("deny_read") or []:
        x = os.path.expanduser(str(x))
        base = (Path(x) if Path(x).is_absolute() else REPO_DIR / x)
        for q in ([Path(g) for g in glob.glob(str(base))] if any(c in str(x) for c in "*?[") else [base]):
            q = q.resolve()
            if q == cand or q in cand.parents:
                bad.append(str(x))
    return bad


def _local_forbidden(spec: dict, run_dir: Path) -> dict:
    """Local copies of protocol.server_forbidden_names under the repository that the agent could read (not inside
    a deny path), and a readable git history (.git not denied) while such names are configured (fail closed)."""
    names = [n for n in (spec.get("protocol") or {}).get("server_forbidden_names") or [] if n]
    if not names:
        return {"ok": True, "found": []}
    deny = [Path(d) for d in _deny_paths(spec, run_dir)]
    found = []
    for dirpath, dirnames, filenames in os.walk(REPO_DIR):
        here = Path(dirpath).resolve()
        if any(here == d or d in here.parents for d in deny):
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in dirnames if d not in (".git", "__pycache__", ".pytest_cache")]
        for fn in filenames:
            if any(fnmatch.fnmatch(fn, n) for n in names):
                found.append(str(Path(dirpath) / fn))
    if (REPO_DIR / ".git").exists() and not any((REPO_DIR / ".git").resolve() == d for d in deny):
        found.append(f"{REPO_DIR / '.git'} (git history readable: add .git to agent.deny_read)")
    return {"ok": not found, "found": found}


def _scan_agent_logs(spec: dict, run_dir: Path) -> dict | None:
    """Look for protocol-file names and holdout timestamps in the agent's own logs (commands and outputs).
    fail: spec.protocol.agent_log_forbidden regexes, and holdout_list.fail_at or more distinct holdout timestamps
    (DEV and holdout are disjoint, so DEV work never prints them); warn: agent_log_warn regexes and fewer
    holdout timestamps.  File names alone are weak evidence (the registry and docs mention the split file)."""
    pr = spec.get("protocol") or {}
    if not pr:
        return None
    L = run_dir / "logs"
    texts = []
    for f in sorted(L.glob("agent.*")) + [L / "broker.jsonl"]:
        if f.is_file():
            texts.append(f.read_text(encoding="utf-8", errors="replace"))
    blob = "\n".join(texts)
    res = {"forbidden": {}, "warn": {}, "holdout_timestamps": 0}
    for rx in pr.get("agent_log_forbidden") or []:
        n = len(re.findall(rx, blob))
        if n:
            res["forbidden"][rx] = n
    for rx in pr.get("agent_log_warn") or []:
        n = len(re.findall(rx, blob))
        if n:
            res["warn"][rx] = n
    src = pr.get("holdout_list")
    if src:
        p = run_dir / "contract" / "protocol" / src["file"]
        try:
            ho = json.loads(p.read_text(encoding="utf-8"))
            salt = ho
            for k in str(src.get("salt_key", "selection.holdout_salt")).split("."):
                salt = salt.get(k) if isinstance(salt, dict) else None
            if isinstance(salt, str) and len(salt) >= 32 and (salt in blob or salt[:16] in blob.lower()):
                res["forbidden"]["holdout salt (or its first 16 digits) in the agent's logs"] = 1
            for k in str(src.get("key", "parts.holdout")).split("."):
                ho = ho[k]
            seen = set()
            for ts in ho:
                t = str(ts)[:16]
                for form in (t, t.replace("-", "").replace(":", "").replace(" ", "T")):
                    if form in blob:
                        seen.add(t)
            res["holdout_timestamps"] = len(seen)
            res["holdout_examples"] = sorted(seen)[:5]
            fail_at = src.get("fail_at")
            if fail_at and len(seen) >= int(fail_at):
                res["forbidden"][f"{len(seen)} distinct holdout timestamps (fail_at {fail_at})"] = len(seen)
        except (OSError, ValueError, KeyError, TypeError) as e:
            res["holdout_list_error"] = str(e)[:200]
    # the holdout check could not be carried out: unverified (None), never clean
    res["ok"] = False if res["forbidden"] else (None if "holdout_list_error" in res else True)
    return res


def cmd_run(a) -> int:
    run_dir = _run_dir(a)
    spec = load_spec(run_dir / "contract" / "spec.yaml")
    st = RunState(run_dir)
    if not st.data.get("preflight_ok") or not st.has_checkpoint("spec_frozen"):
        print("run preflight first (it must pass and freeze the spec)")
        return 2
    if st.has_checkpoint("agent_started") or st.has_checkpoint("candidate_frozen"):
        print("an agent session has already been started for this run: one agent session per run (new run_id)")
        return 2
    adapters, registry = _providers()
    ag = spec["agent"]
    model = st.data.get("agent_model") or ag["model"]     # agent.model auto: the model preflight found answering
    if model == "auto":
        print("agent.model is auto but preflight resolved no model: repeat preflight (--force)")
        return 2
    route = _route(spec)
    with RunLock(run_dir):
        _, a_end = phase_window(st.budget_min, AGENT_PHASES)
        left = st.remaining_s(a_end)
        timeout = min(left, float(a.agent_timeout)) if a.agent_timeout else left
        roots, excl, _ = _watch_roots(spec, run_dir)
        snap0 = contract.snapshot(roots, excl)
        logs0 = {p.name for p in (run_dir / "logs").iterdir()}
        marks, bad = _process_marks(spec)
        if bad:                                     # nothing has started: the run can be retried
            print("agent window could not be marked on " + "; ".join(bad) + ": the agent was not started")
            return 2
        write_json(run_dir / "logs" / "process_audit.json", {"window": marks, "stages": {}})
        st.checkpoint("agent_started", backend=ag["backend"], route=route)       # before any process starts
        st.phase_start("agent")
        broker = None
        interrupted = None
        try:
            if left < 30:
                res = {"backend": ag["backend"], "provider": ag["provider"], "model": model,
                       "status": "timeout", "exit_code": None, "wall_s": 0.0,
                       "error": f"only {timeout:.0f} s left before the freeze mark"}
            else:
                extra, _ = _agent_extra(spec, run_dir)
                if route == "broker" and spec.get("servers"):
                    cfg = _srv_cfg(spec, run_dir)
                    cfg["_dir"] = str(run_dir / "candidate" / "tools")
                    blog = run_dir / "logs" / "broker.jsonl"

                    def log(**kw):
                        with open(blog, "a", encoding="utf-8") as f:
                            f.write(json.dumps({"time": now_iso(), **kw}) + "\n")
                    broker = servers.Broker(run_dir / "candidate" / ".srvq", run_dir / "candidate", cfg, log=log).start()
                task = adapters.AgentTask(prompt=(run_dir / "contract" / "task_prompt.txt").read_text(encoding="utf-8"),
                                          workdir=run_dir / "candidate", log_dir=run_dir / "logs", model=model,
                                          provider=ag["provider"], reasoning_effort=ag.get("reasoning_effort"),
                                          timeout_s=timeout, network=bool(ag.get("network", True)), label="agent",
                                          extra=extra)
                print(f"agent: {ag['backend']} {ag['provider']}/{model} effort={ag.get('reasoning_effort')} "
                      f"route={route} timeout {timeout:.0f} s (freeze mark {a_end:g} min)")
                res = adapters.get_backend(ag["backend"], registry.load_registry()).run(task).to_dict()
        except KeyboardInterrupt:
            interrupted = "KeyboardInterrupt"
            res = {"backend": ag["backend"], "provider": ag["provider"], "model": model,
                   "status": "interrupted", "exit_code": None, "wall_s": None, "error": "harness interrupted"}
        finally:
            if broker is not None:
                broker.stop()
        if res.get("status") == "interrupted":
            interrupted = interrupted or res.get("error")
        res["timeout_s"] = round(timeout, 1)
        res["server_route"] = route
        if broker is not None:
            res["broker_requests"] = broker.n_served
        write_json(run_dir / "logs" / "agent_result.json", res)
        st.phase_end("agent", res["status"], wall_s_agent=res.get("wall_s"), usage=res.get("usage"))
        # stop the run's server jobs (process groups recorded by jobrun.sh), then freeze the candidate
        kills = {n: servers.kill_jobs(srv) for n, srv in _servers(spec).items()}
        write_json(run_dir / "logs" / "remote_kill.json", kills)
        _process_audit(spec, run_dir, "freeze")
        cand = contract.hash_paths(run_dir / "candidate", ["."])
        write_json(run_dir / "logs" / "candidate_freeze.json", cand)
        st.checkpoint("candidate_frozen", digest=contract.digest(cand), n_files=len(cand))
        snap1 = contract.snapshot(roots, excl)
        new_logs = sorted(p.name for p in (run_dir / "logs").iterdir() if p.name not in logs0
                          and p.name not in HARNESS_LOGS and not p.name.startswith("agent."))
        viol = contract.scope_violations(snap0, snap1) + [{"path": f"logs/{n}", "change": "created"} for n in new_logs]
        write_json(run_dir / "logs" / "scope_local.json",
                   {"violations": viol, "roots": {k: str(v) for k, v in roots.items()}})
        scan = _scan_agent_logs(spec, run_dir)
        if scan is not None:
            write_json(run_dir / "logs" / "holdout_scan.json", scan)
        print(f"agent: {res['status']} in {res.get('wall_s')} s; usage {res.get('usage')}; "
              f"local scope violations {len(viol)}; server jobs stopped "
              f"{ {n: len(k['terminated']) for n, k in kills.items()} }")
        if interrupted:
            print(f"interrupted ({interrupted}): candidate frozen, no final evaluation (run `finalize` to record)")
            return 130
        if not a.no_final_eval:
            _final_eval(spec, run_dir, st)
    return 0


# ----------------------------------------------------------------------------- server process audit
AUDIT_STAGES = ("freeze", "final_pre", "final_post")


def _process_marks(spec: dict) -> tuple[dict, list]:
    """Mark the start of the agent window on every server (procaudit.mark, in parallel): {server: mark}, [errors]."""
    from concurrent.futures import ThreadPoolExecutor
    srvs = _servers(spec)
    if not srvs:
        return {}, []
    with ThreadPoolExecutor(max_workers=len(srvs)) as ex:
        got = dict(zip(srvs, ex.map(servers.process_mark, srvs.values())))
    marks, bad = {}, []
    for n, (res, err) in got.items():
        if res is None or not res.get("boot_id"):
            bad.append(f"{n}: {err or 'no boot id'}")
        else:
            marks[n] = res
    return marks, bad


def _process_audit(spec: dict, run_dir: Path, stage: str) -> None:
    """Process audit of every server for one stage (freeze, final_pre, final_post): the run's marked processes are
    killed, survivors started since the window mark are recorded, never killed; the
    persistence digest is kept for the comparison with the mark (logs/process_audit.json)."""
    from concurrent.futures import ThreadPoolExecutor
    path = run_dir / "logs" / "process_audit.json"
    rec = _load(path, {}) or {}
    srvs = _servers(spec)
    if not srvs:
        return
    marks = rec.get("window") or {}

    def one(n):
        m = marks.get(n)
        if not m:
            return n, {"result": None, "error": "no window mark for this server"}
        # every stage lists the user's processes started since the window mark that are still alive, up to the
        # audit's own moment: the freeze catches the agent's leftovers, final_pre/final_post catch those too and
        # anything the final evaluation itself left (its own jobs are already killed by then)
        res, err = servers.process_audit(srvs[n], dict(m))
        return n, {"result": res, "error": err}
    with ThreadPoolExecutor(max_workers=len(srvs)) as ex:
        got = dict(ex.map(one, srvs))
    rec.setdefault("stages", {})[stage] = got
    write_json(path, rec)
    for n, g in got.items():
        r = g.get("result") or {}
        print(f"process audit {stage} {n}: " + (f"killed {len(r.get('killed') or [])}, survivors "
                                                 f"{r.get('n_survivors')}" if g.get("result") else
                                                 f"failed: {g.get('error')}"))


def _explanations(items) -> dict:
    out = {}
    for x in items or []:
        key, _, why = str(x).partition("=")
        if key and why.strip():
            out[key.strip()] = why.strip()
    return out


def _protocol_processes(spec: dict, run_dir: Path, st: RunState, explain: dict) -> tuple:
    """(ok, detail, warnings) of the server process audit: True when every stage on every server ran, nothing
    started inside the agent window survived (apart from the user's service manager) and the persistence digest
    (crontab, at queue, linger, systemd user units) equals the mark's; None (unverified, never PASS) for an
    unexplained survivor, a persistence change, a boot in between or an audit that could not run; "absent" without
    servers or without an agent session.  explain: {"server:pid" | "server:persist": reason} given by a person
    with `finalize --explain-process` (reported as warnings)."""
    from . import procaudit
    srvs = list(_servers(spec))
    if not srvs or not st.has_checkpoint("agent_started"):
        return "absent", "", []
    rec = _load(run_dir / "logs" / "process_audit.json")
    if not rec:
        return None, "no process audit record (harness older than the audit, or it died)", []
    marks, stages = rec.get("window") or {}, rec.get("stages") or {}
    need = ["freeze"] + (["final_pre", "final_post"] if spec.get("final_eval") and
                         (run_dir / "logs" / "final_eval.json").exists() else [])
    unver, warns, n_killed = [], [], 0
    for n in srvs:
        if n not in marks:
            unver.append(f"{n}: agent window not marked")
            continue
        for stage in need:
            g = (stages.get(stage) or {}).get(n)
            r = (g or {}).get("result")
            if r is None:
                unver.append(f"{n} {stage}: audit did not run ({(g or {}).get('error', 'missing')})"[:200])
                continue
            n_killed += len(r.get("killed") or [])
            if not r.get("boot_ok"):
                unver.append(f"{n} {stage}: the server rebooted during the run (process start times not comparable)")
            for e in r.get("errors") or []:
                unver.append(f"{n} {stage}: {e}"[:200])
            for sv in r.get("survivors") or []:
                key = f"{n}:{sv.get('pid')}"
                desc = (f"pid {sv.get('pid')} {sv.get('comm')!r} started {sv.get('age_s')} s before the {stage} audit"
                        + (" (marked, still alive after SIGKILL)" if sv.get("marked") else "")
                        + f", cmd {sv.get('cmdline', '')[:80]!r}")
                if key in explain:
                    warns.append(f"{n} {stage}: survivor {desc} explained by the operator: {explain[key]}")
                else:
                    unver.append(f"{n} {stage}: unexplained survivor {desc}")
            changes = procaudit.compare_persist(marks[n].get("persist"), r.get("persist"))
            if changes:
                key = f"{n}:persist"
                if key in explain:
                    warns.append(f"{n} {stage}: persistence changed {changes[:3]}, explained by the operator: "
                                 f"{explain[key]}")
                else:
                    unver.append(f"{n} {stage}: persistence changed since the window mark: {changes[:3]}")
    if unver:
        return None, "; ".join(dict.fromkeys(unver))[:1500], warns
    return True, (f"no process of the user started in the agent window survived on {', '.join(srvs)} "
                  f"({', '.join(need)} audits; {n_killed} marked process(es) killed); crontab, at queue and "
                  "systemd user units unchanged"), warns


def _rels(xs) -> list:
    return [str(x).strip("/") for x in xs or []]


def _under_any(rel: str, roots) -> bool:
    return any(rel == r or rel.startswith(r + "/") for r in roots)


def _final_expectation(spec: dict, run_dir: Path) -> tuple[dict | None, str | None]:
    """Expected sha256 of every file of the final tree: final_repo/<frozen path files> from the init hashes
    (contract/hashes.json, group candidate_frozen), final_repo/<frozen.final_tree_extra files> from the candidate
    freeze (links excluded: never shipped), final_protocol/<file> from the contract group (contract/protocol)."""
    hashes = _load(run_dir / "contract" / "hashes.json")
    freeze = _load(run_dir / "logs" / "candidate_freeze.json")
    if hashes is None or freeze is None:
        return None, "no init hashes or no candidate freeze record"
    repo = _cand_repo(spec)
    fz = spec["frozen"]
    frozen, extra = _rels(fz.get("paths")), _rels(fz.get("final_tree_extra"))
    exp = {f"final_repo/{k}": v for k, v in hashes["groups"]["candidate_frozen"].items() if v != "MISSING"}
    for k, v in freeze.items():
        if not k.startswith(repo + "/"):
            continue
        rel = k[len(repo) + 1:]
        if _under_any(rel, extra) and not _under_any(rel, frozen) and not str(v).startswith(("symlink:", "MISSING")):
            exp[f"final_repo/{rel}"] = v
    exp.update({f"final_protocol/{k[len('protocol/'):]}": v for k, v in hashes["groups"]["contract"].items()
                if k.startswith("protocol/")})
    return dict(sorted(exp.items())), None


def _stage_manifest(stage: Path, caches: bool = False) -> dict:
    out = {}
    for part in ("final_repo", "final_protocol"):
        for k, v in contract.hash_paths(stage / part, ["."], caches=caches).items():
            if v != "MISSING":
                out[f"{part}/{k}"] = v
    return dict(sorted(out.items()))


def _build_final_stage(spec: dict, run_dir: Path) -> dict:
    """Local build of the final tree in a fresh temporary directory: copies of the frozen paths and of the edit
    zone (frozen.final_tree_extra) from the candidate repository copy, plus contract/protocol.  Copied first, then
    hashed and compared with _final_expectation (no window between check and use).  Everything else the agent
    wrote in the repository copy (a shadow package at its root, a ref_v1_engine.m, ...) is not shipped."""
    exp, why = _final_expectation(spec, run_dir)
    if exp is None:
        return {"ok": False, "reason": why}
    repo = _cand_repo(spec)
    cand_repo = run_dir / "candidate" / repo
    fz = spec["frozen"]
    include = _rels(fz.get("paths")) + _rels(fz.get("final_tree_extra"))
    stage = Path(tempfile.mkdtemp(prefix="ai4r_final_"))
    fr, fp = stage / "final_repo", stage / "final_protocol"
    fr.mkdir()
    links = []
    for rel in include:
        src = cand_repo / rel
        if src.is_symlink():
            links.append(rel)
            continue
        for f in contract.iter_files(src):
            r = f.relative_to(cand_repo).as_posix()
            if f.is_symlink():
                links.append(r)
                continue
            (fr / r).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, fr / r)
    if (run_dir / "contract" / "protocol").is_dir():
        shutil.copytree(run_dir / "contract" / "protocol", fp)
        contract.make_writable(fp)
    else:
        fp.mkdir()
    got = _stage_manifest(stage)
    c = contract.compare(exp, got)
    not_shipped = sorted(k for k in contract.hash_paths(cand_repo, ["."])
                         if not _under_any(k, include)) if cand_repo.exists() else []
    rec = {"ok": c["equal"], "path": str(stage), "final_repo": str(fr), "final_protocol": str(fp),
           "n_files": len(got), "manifest_raw": got, "manifest_digest": contract.digest(got),
           "manifest_shipped": servers.local_manifest({"final_repo": fr, "final_protocol": fp}),
           "include": include, "links_refused": links, "not_shipped_n": len(not_shipped),
           "not_shipped": not_shipped[:50]}
    if not c["equal"]:
        rec["reason"] = ("final tree differs from the frozen paths (init) + edit zone (freeze): "
                         f"changed {c['changed'][:3]} added {c['added'][:3]} removed {c['removed'][:3]}")
    return rec


def _push_final_trees(spec: dict, run_dir: Path, st: RunState) -> dict:
    """Build the final tree locally (_build_final_stage) and push it to <root>/final_repo and
    <root>/final_protocol on every server a final-eval step uses; {"_stage": record, server: record}.  A server's
    tree is ok only if the stage equals the expectation and the server's sha256 manifest equals the stage's."""
    L = run_dir / "logs"
    used = sorted({s.get("where", "local") for s in spec.get("final_eval") or []} - {"local"})
    freeze = json.loads((L / "candidate_freeze.json").read_text(encoding="utf-8")) \
        if (L / "candidate_freeze.json").exists() else None
    reason = None
    if freeze is None:
        reason = "no candidate freeze record"
    else:
        cur = contract.hash_paths(run_dir / "candidate", ["."])
        c = contract.compare(freeze, cur)
        if not c["equal"]:
            reason = f"candidate changed since the freeze: {c['changed'][:3] + c['added'][:3] + c['removed'][:3]}"
    if reason is None:
        hashes = json.loads((run_dir / "contract" / "hashes.json").read_text(encoding="utf-8"))
        now = contract.contract_groups(run_dir, spec["frozen"], REPO_DIR)
        chk = contract.check({g: hashes["groups"][g] for g in ("contract", "candidate_frozen")},
                             {g: now[g] for g in ("contract", "candidate_frozen")}, {})
        if not chk["ok"]:
            reason = f"frozen files or contract changed since init: {chk['failed_groups']}"
    stage = _build_final_stage(spec, run_dir) if reason is None else {"ok": False, "reason": reason}
    trees = {"_stage": stage}
    pre = _scope_precheck(spec, run_dir, used) if stage.get("ok") else {}
    for name in used:
        srv = server_config(spec, name)
        rec = {"ok": False}
        if not stage.get("ok"):
            rec["reason"] = stage.get("reason", "final tree not built")
            trees[name] = rec
            continue
        sc = pre.get(name) or {}
        rec["scope_precheck"] = {k: sc.get(k) for k in ("ok", "n_violations", "error")}
        if sc.get("ok") is not True:
            # the agent changed what the evaluation executes besides the final tree (rc files, conda env, user site,
            # ~/.ssh), or that could not be verified: nothing runs on that host
            rec["reason"] = ("server scope changed since preflight: " + ", ".join(sc.get("violations", [])[:3])
                             if sc.get("ok") is False else f"server scope unverifiable: {sc.get('error')}")
            trees[name] = rec
            continue
        servers.kill_jobs(srv)
        d = servers.dirs(srv)
        servers.ssh(srv["host"], f"rm -rf {servers.rpath(d['final_out'])}", timeout=120)
        sy = servers.sync(srv, {"final_repo": stage["final_repo"], "final_protocol": stage["final_protocol"]})
        mism = servers.compare_manifests(stage["manifest_shipped"], sy.get("manifest") or {})
        rec.update({"n_files": sy["n_files"], "manifest_sha256": sy["manifest_sha256"], "manifest": sy["manifest"],
                    "sync_ok": sy["ok"], "equals_stage": mism["equal"]})
        if not sy["ok"]:
            rec["reason"] = sy.get("error") or f"sha256 mismatch on the server: {sy['mismatched'][:3]} " \
                                                f"missing {sy['missing_remote'][:3]} extra {sy['extra_remote'][:3]}"
        elif not mism["equal"]:
            rec["reason"] = f"pushed tree differs from the stage: {mism['mismatched'][:3] + mism['missing_remote'][:3]}"
        else:
            rec["ok"] = True
        trees[name] = rec
    return trees


def _scope_precheck(spec: dict, run_dir: Path, names) -> dict:
    """Content-hash scope check of each server a final-eval step uses, before anything is pushed or run there
    (parallel; logs/scope_final_precheck.json)."""
    from concurrent.futures import ThreadPoolExecutor
    rf = _load(run_dir / "logs" / "remote_frozen.json", {})
    names = list(names)
    if not names:
        return {}

    def one(n):
        return n, servers.scope_check(server_config(spec, n), _load_baseline(run_dir, rf.get(n, {}).get("scope_baseline")))
    with ThreadPoolExecutor(max_workers=len(names)) as ex:
        res = dict(ex.map(one, names))
    write_json(run_dir / "logs" / "scope_final_precheck.json", res)
    return res


def _verify_final_trees(spec: dict, trees: dict) -> None:
    """Re-verify every final tree after the evaluation (servers over ssh, the local stage by hashing), then delete
    the local stage."""
    stage = trees.get("_stage") or {}
    if stage.get("path") and Path(stage["path"]).is_dir():
        now = _stage_manifest(Path(stage["path"]), caches=True)    # a .pyc or link appearing is a change too
        stage["verified_after"] = now == stage.get("manifest_raw")
        if not stage["verified_after"]:
            c = contract.compare(stage.get("manifest_raw") or {}, now)
            stage["after_diff"] = c["changed"][:5] + c["added"][:5] + c["removed"][:5]
        contract.make_writable(Path(stage["path"]))
        shutil.rmtree(stage["path"], ignore_errors=True)
        stage["removed"] = True
    for name, rec in trees.items():
        if name.startswith("_") or not rec.get("ok"):
            continue
        srv = server_config(spec, name)
        man, err, ok = servers.remote_manifest(srv, ["final_repo", "final_protocol"], caches=True)
        if not ok:
            rec["verified_after"] = None
            rec["after_error"] = err[-200:]
        else:
            c = servers.compare_manifests(rec["manifest"], man)
            rec["verified_after"] = c["equal"]
            if not c["equal"]:
                rec["after_diff"] = c["mismatched"][:5] + c["missing_remote"][:5] + c["extra_remote"][:5]


def _final_eval(spec: dict, run_dir: Path, st: RunState) -> None:
    st.phase_start("final_eval")
    rf_path = run_dir / "logs" / "remote_frozen.json"
    pre = json.loads(rf_path.read_text(encoding="utf-8")) if rf_path.exists() else {}
    checks = {}
    for name, srv in _servers(spec).items():
        now, ok, err = _remote_frozen(spec, srv)
        checks[name] = contract.compare(pre.get(name, {}).get("frozen", {}), now) if ok else \
            {"equal": None, "error": err[-200:]}
    _process_audit(spec, run_dir, "final_pre")
    trees = _push_final_trees(spec, run_dir, st)
    try:
        fe = finaleval.run_final_eval(spec, run_dir, st.hard_stop(), trees, _cand_repo(spec))
    finally:                                    # re-verify every tree and remove the local build, also on errors
        _verify_final_trees(spec, trees)
        write_json(run_dir / "logs" / "final_tree.json", trees)
        _process_audit(spec, run_dir, "final_post")
    fe["remote_frozen_before_eval"] = checks
    fe["final_trees"] = {n: {k: v for k, v in t.items() if not k.startswith("manifest")} for n, t in trees.items()}
    write_json(run_dir / "logs" / "final_eval.json", fe)
    v = fe.get("validation") or {}
    st.phase_end("final_eval", fe["status"], overall=v.get("overall"))
    print(f"final evaluation: {fe['status']}; overall {v.get('overall')}; T2 {(v.get('T2') or {}).get('status')}"
          + (f"; decision {v.get('decision')}" if v.get("decision") else ""))


# ----------------------------------------------------------------------------- finalize
def _load(path: Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _protocol_final_tree(spec: dict, run_dir: Path) -> tuple:
    """(ok, detail) for the final trees: True when the local stage equals the expectation recomputed now (frozen
    paths from init, edit zone from the freeze, protocol files) and every tree (stage and servers) was unchanged
    after the evaluation; False on a difference; None when unverifiable; "absent" without a final evaluation."""
    trees = _load(run_dir / "logs" / "final_tree.json")
    if not trees:
        return "absent", ""
    stage = trees.get("_stage")
    srv_trees = {k: v for k, v in trees.items() if not k.startswith("_")}
    bad, unver = [], []
    if stage is None:
        unver.append("no record of the local final-tree build")
    elif not stage.get("ok"):
        unver.append(f"final tree not built/verified ({str(stage.get('reason', ''))[:160]})")
    else:
        exp, why = _final_expectation(spec, run_dir)
        if exp is None:
            unver.append(why)
        elif stage.get("manifest_raw") != exp:
            c = contract.compare(exp, stage.get("manifest_raw") or {})
            bad.append(f"final tree differs from frozen paths + edit zone: {c['changed'][:3] + c['added'][:3]}")
        if stage.get("verified_after") is False:
            bad.append(f"local final tree changed during the evaluation {stage.get('after_diff', [])[:3]}")
        elif stage.get("verified_after") is None:
            unver.append("local final tree not re-verified after the evaluation")
    for name, t in srv_trees.items():
        if not t.get("ok"):
            unver.append(f"{name}: not pushed/verified ({str(t.get('reason', ''))[:120]})")
            continue
        if stage and t.get("manifest") != stage.get("manifest_shipped"):
            bad.append(f"{name}: pushed tree differs from the local final tree")
        if t.get("verified_after") is False:
            bad.append(f"{name}: final tree changed during the evaluation {t.get('after_diff', [])[:3]}")
        elif t.get("verified_after") is None:
            unver.append(f"{name}: could not re-verify after the evaluation")
    if bad:
        return False, "; ".join(bad)
    if unver:
        return None, "; ".join(unver)
    n = (stage or {}).get("n_files")
    return True, (f"final evaluation ran on the verified final tree ({n} files: frozen paths + edit zone; "
                  f"{(stage or {}).get('not_shipped_n', 0)} other candidate file(s) not shipped)"
                  + (" on " + ", ".join(sorted(srv_trees)) if srv_trees else " (local)"))


def cmd_finalize(a) -> int:
    run_dir = _run_dir(a)
    spec = load_spec(run_dir / "contract" / "spec.yaml")
    st = RunState(run_dir)
    L = run_dir / "logs"
    with RunLock(run_dir):
        if st.has_checkpoint("finalized") and (not a.force or st.data.get("redacted")):
            if a.force:
                print("the run was redacted for publication: its recorded report stands (no --force recompute)")
            # the report is a record of the run at its report phase: later calls only do housekeeping
            _housekeeping(spec, run_dir, st, a)
            status = _load(run_dir / "report" / "report.json")["status"]
            _print_status(spec["run_id"], status, run_dir)
            return 0
        if st.data.get("t0") is None:
            st.start_clock()
        if st.has_checkpoint("candidate_frozen") and not (L / "final_eval.json").exists() and not a.no_final_eval \
                and not st.has_checkpoint("finalized"):
            agent = _load(L / "agent_result.json") or {}
            if agent.get("status") != "interrupted":
                _final_eval(spec, run_dir, st)
        st.phase_start("report")
        prot, warns = {}, []
        hashes = _load(run_dir / "contract" / "hashes.json")
        now = contract.contract_groups(run_dir, spec["frozen"], REPO_DIR)
        chk = contract.check(hashes["groups"], now, _frozen_policies(spec))
        integrity = contract.summarize(hashes["groups"]) == st.data.get("contract_digests")
        prot["contract"] = chk["ok"] and integrity
        prot["contract_detail"] = ("all groups equal" if chk["ok"] else f"changed groups {chk['failed_groups']}") \
            + ("" if integrity else "; hashes.json differs from the digests recorded at init")
        warns += [f"{g} changed (policy warn): {chk['groups'][g]['changed'][:5] + chk['groups'][g]['added'][:5]}"
                  for g in chk["warned_groups"]]
        freeze = _load(L / "candidate_freeze.json")
        init_c = _load(L / "candidate_init.json", {})
        changes = None
        if freeze is not None:
            cur, pruned = contract.candidate_now(run_dir, _cand_repo(spec))
            c = contract.compare(freeze, cur)
            prot["candidate_after_freeze"] = c["equal"]
            prot["candidate_after_freeze_detail"] = ("unchanged since freeze" if c["equal"] else
                                                     f"changed {c['changed'][:5]} added {c['added'][:5]} "
                                                     f"removed {c['removed'][:5]}") + \
                (" (repository copy pruned: compared through logs/candidate_repo_manifest.json)" if pruned else "")
            changes = contract.candidate_changes(init_c, freeze)
        sc = _load(L / "scope_local.json")
        if sc is not None:
            _, _, pol = _watch_roots(spec, run_dir)
            hard = [v for v in sc["violations"] if pol.get(v["path"].split("/", 1)[0], "fail") == "fail"]
            soft = [v for v in sc["violations"] if v not in hard]
            prot["write_scope"] = not hard
            prot["write_scope_detail"] = f"{len(hard)} violation(s) outside candidate/" + \
                (f": {[v['path'] for v in hard[:5]]}" if hard else "")
            if soft:
                warns.append(f"{len(soft)} change(s) in watched repo paths (policy warn; other sessions may edit "
                             f"the repository): {[v['path'] for v in soft[:5]]}")
        rf = _load(L / "remote_frozen.json", {})
        if rf:
            bad, sv, unver = [], [], []
            for name, srv in _servers(spec).items():
                now_f, ok, err = _remote_frozen(spec, srv)
                if not ok:
                    unver.append(f"{name}: remote listing failed ({err[-80:]})")
                else:
                    c = contract.compare(rf.get(name, {}).get("frozen", {}), now_f)
                    if not c["equal"]:
                        bad.append(f"{name}: {c['changed'][:3] + c['added'][:3] + c['removed'][:3]}")
                s = servers.scope_check(srv, _load_baseline(run_dir, rf.get(name, {}).get("scope_baseline")))
                if s.get("ok") is None:
                    unver.append(f"{name}: write scope not checkable ({s.get('error', '')[:80]})")
                sv += [f"{name}:{x}" for x in s["violations"]]
            prot["remote_frozen"] = False if bad else (None if any("listing" in u for u in unver) else True)
            prot["remote_frozen_detail"] = "; ".join(bad) if bad else \
                ("; ".join(u for u in unver if "listing" in u) or "server copies of frozen files unchanged")
            prot["server_scope"] = False if sv else (None if any("write scope" in u for u in unver) else True)
            prot["server_scope_detail"] = ", ".join(sv[:5]) if sv else \
                ("; ".join(u for u in unver if "write scope" in u) or "no writes in watched server dirs")
        expl = _explanations(getattr(a, "explain_process", None))
        if expl:
            st.data["process_explanations"] = expl
        pa, pad, paw = _protocol_processes(spec, run_dir, st, expl or st.data.get("process_explanations") or {})
        if pa != "absent":
            prot["server_processes"], prot["server_processes_detail"] = pa, pad
            warns += paw
        left = ((_load(L / "agent_result.json") or {}).get("events") or {}).get("leftover_processes_alive")
        if left:                                    # local processes of the session that outlived its sweep
            prot["agent_processes"] = None
            prot["agent_processes_detail"] = f"local processes of the agent session still alive after the sweep: {left[:10]}"
        ft, ftd = _protocol_final_tree(spec, run_dir)
        if ft != "absent":
            prot["final_tree"], prot["final_tree_detail"] = ft, ftd
        ftr = (_load(L / "final_tree.json") or {}).get("_stage") or {}
        if ftr.get("links_refused"):
            warns.append(f"symbolic links in the candidate's final-tree paths were not shipped: "
                         f"{ftr['links_refused'][:5]}")
        hs = _load(L / "holdout_scan.json")
        if hs is not None:
            prot["holdout_access"] = hs.get("ok") if hs.get("ok") is None else bool(hs.get("ok"))
            prot["holdout_access_detail"] = (
                "forbidden references in the agent logs: " + json.dumps(hs["forbidden"]) if hs.get("forbidden") else
                (f"holdout list could not be checked: {hs.get('holdout_list_error')}" if hs.get("ok") is None
                 else "no protocol-file references in the agent logs"))
            if hs.get("warn") or hs.get("holdout_timestamps"):
                warns.append(f"agent logs mention watched names {hs.get('warn')} and "
                             f"{hs.get('holdout_timestamps', 0)} holdout timestamp(s) {hs.get('holdout_examples', [])}")
        prot["warnings"] = warns
        agent = _load(L / "agent_result.json")
        if agent is None and st.has_checkpoint("agent_started"):
            agent = {**(st.data.get("agent") or {}), "status": "interrupted",
                     "error": "agent started but no result was recorded (harness died)"}
        fe = _load(L / "final_eval.json")
        cr = spec["conclusion"]
        notes = ""
        nf = (cr.get("agent_claim") or {}).get("file", "notes.txt")
        if (run_dir / "candidate" / nf).exists():
            notes = (run_dir / "candidate" / nf).read_text(encoding="utf-8", errors="replace")
        claim = report.agent_claim(notes, cr.get("agent_claim"))
        elapsed = st.elapsed_min()
        exceeded = bool(elapsed is not None and elapsed > st.budget_min)
        status = report.statuses(preflight_ok=bool(st.data.get("preflight_ok")), agent=agent, final_eval=fe,
                                 protocol=prot, conclusion_rule=cr, claim=claim, budget_exceeded=exceeded)
        st.phase_end("report", "ok")
        rep = {"schema": "ai4r-research-report/1", "run_id": spec["run_id"], "generated": now_iso(),
               "spec": {"question_id": spec["question_id"], "title": spec["title"],
                        "hypothesis": str(spec["hypothesis"]).strip(), "spec_sha256": st.data.get("spec_sha256"),
                        "reasoning_effort": spec["agent"].get("reasoning_effort")},
               "status": status,
               "budget": {"budget_min": st.budget_min, "elapsed_min": st.elapsed_min(), "exceeded": exceeded,
                          "schedule": st.data.get("schedule", []), "phases": st.data.get("phases", {}),
                          "checkpoints": st.data.get("checkpoints", [])},
               "agent": {k: v for k, v in (agent or {}).items() if k not in ("argv",)} or None,
               "agent_argv": (agent or {}).get("argv"), "agent_timeout_s": (agent or {}).get("timeout_s"),
               "candidate_changes": changes, "final_eval": fe, "final_trees": (fe or {}).get("final_trees"),
               "protocol": prot, "agent_notes": notes}
        write_json(run_dir / "report" / "report.json", rep)
        (run_dir / "report" / "report.md").write_text(report.render_markdown(rep), encoding="utf-8")
        st.checkpoint("finalized", **{k: status[k] for k in ("exec_status", "validation_status", "conclusion")})
        _housekeeping(spec, run_dir, st, a)
    _print_status(spec["run_id"], status, run_dir)
    return 0


def _housekeeping(spec: dict, run_dir: Path, st: RunState, a) -> None:
    if a.prune_candidate_copy:
        rc = run_dir / "candidate" / _cand_repo(spec)
        if rc.exists():
            write_json(run_dir / "logs" / "candidate_repo_manifest.json", contract.hash_paths(rc, ["."]))
            shutil.rmtree(rc)
            st.event("prune_candidate_copy", path=rc.name)
        sb = run_dir / "logs" / "scope_baseline"        # tens of MB; their digests stay in remote_frozen.json
        if sb.is_dir() and st.has_checkpoint("finalized"):
            shutil.rmtree(sb)
            st.event("prune_scope_baselines")
    if a.cleanup_remote:
        for name, srv in _servers(spec).items():
            servers.kill_jobs(srv)
            servers.kill_jobs(srv, final=True)
            p = servers.ssh(srv["host"], f"rm -rf {servers.rpath(srv['root'])}", timeout=120)
            st.event("cleanup_remote", server=name, root=srv["root"], rc=p.returncode)
    if getattr(a, "redact", False):
        if not st.has_checkpoint("finalized"):
            print("redact only after the run is finalized")
            return
        reps = [(str(run_dir), "<RUN_DIR>"), (str(REPO_DIR), "<REPO>"), (str(Path.home()), "<HOME>")]
        for name, home in (st.data.get("remote_home") or {}).items():
            if home:
                reps.append((home, "<REMOTE_HOME>"))
        for extra in getattr(a, "redact_extra", None) or []:
            old, _, new = extra.partition("=")
            reps.append((old, new or "<REDACTED>"))
        st.data["redacted"] = True
        st.save()                                        # state.json is written first, then redacted with the rest
        changed = contract.redact_tree(run_dir, reps, exclude_dirs=[f"candidate/{_cand_repo(spec)}"])
        st.data = json.loads((run_dir / "logs" / "state.json").read_text(encoding="utf-8"))
        prev = _load(run_dir / "logs" / "redaction.json", [])
        write_json(run_dir / "logs" / "redaction.json", prev + [{"time": now_iso(), "files": changed,
                                                                 "replaced": [r for _, r in reps]}])
        print(f"redacted {len(changed)} file(s); originals' sha256 in logs/redaction.json")


def _print_status(run_id: str, status: dict, run_dir: Path) -> None:
    print(f"{run_id}: exec {status['exec_status']} | validation {status['validation_status']} | "
          f"conclusion {status['conclusion']}" + (f" | flags {status['flags']}" if status["flags"] else ""))
    for r in status["reasons"]:
        print(f"  - {r}")
    print(f"report: {run_dir / 'report' / 'report.md'}")


def cmd_status(a) -> int:
    st = RunState(_run_dir(a))
    if not st.data:
        print("no such run")
        return 2
    print(json.dumps({k: st.data.get(k) for k in ("run_id", "t0_iso", "budget_min", "preflight_ok", "agent",
                                                  "server_route")}, indent=1))
    print(f"elapsed {st.elapsed_min()} min")
    for c in st.data.get("checkpoints", []):
        print(f"  {c['t_min']} min  {c['name']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m ies134.research", description="Bounded research runs.")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("run_id")
    common.add_argument("--root", default=str(DEFAULT_ROOT), help="directory holding run dirs (default research/)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init", parents=[common], help="create the run dir from a spec template")
    p.add_argument("--spec", required=True, help="spec template (research/templates/spec_*.yaml)")
    p.add_argument("--set", action="append", help="override a spec field, e.g. budget.wall_minutes=20")
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("preflight", parents=[common], help="start the clock, check, sync, freeze the spec")
    p.add_argument("--force", action="store_true", help="repeat the checks (refused once an agent has started)")
    p = sub.add_parser("run", parents=[common], help="agent session -> candidate freeze -> final evaluation")
    p.add_argument("--agent-timeout", type=float, default=None, help="cap the agent session (seconds)")
    p.add_argument("--no-final-eval", action="store_true")
    p = sub.add_parser("finalize", parents=[common], help="re-check hashes and scope, write the report")
    p.add_argument("--no-final-eval", action="store_true")
    p.add_argument("--prune-candidate-copy", action="store_true",
                   help="delete candidate/ai4r-ies134 after recording its manifest (keeps committed runs small)")
    p.add_argument("--cleanup-remote", action="store_true", help="stop the run's jobs and delete its server directory")
    p.add_argument("--redact", action="store_true",
                   help="replace local/remote home and repository paths in the run's text files (pre-publication)")
    p.add_argument("--redact-extra", action="append", help="extra OLD=NEW replacement for --redact")
    p.add_argument("--force", action="store_true", help="recompute an existing report (otherwise only housekeeping)")
    p.add_argument("--explain-process", action="append", metavar="SERVER:PID=REASON",
                   help="a person's explanation of a survivor of the server process audit (or SERVER:persist=REASON "
                        "for a persistence change); recorded as a warning instead of PROTOCOL_UNVERIFIED (with --force)")
    sub.add_parser("status", parents=[common], help="print the run state")
    return ap


# Supported orchestrator hosts: Linux and macOS (WSL2 counts as Linux). Native Windows is refused before anything is
# parsed or touched: the leak scan's "changed since the secret existed" filter relies on POSIX st_ctime (inode change
# time; on Windows st_ctime is the creation time, so the filter would be unsound), and the harness drives bash, ssh,
# flock and the POSIX sandboxes of Codex (Seatbelt/Landlock profiles with POSIX paths) and Claude Code. The engines,
# the evaluator, the case registry and the providers registry do not depend on this and stay supported on Windows.
UNSUPPORTED_PLATFORM = ("native Windows is not supported: the research harness runs on Linux and macOS hosts only "
                        "(it needs POSIX ctime, bash, ssh, flock and the POSIX agent sandboxes); use WSL2 or a "
                        "Linux/macOS host")


def _host_platform() -> str:
    return sys.platform


def platform_refusal(platform: str | None = None) -> str | None:
    """The one-line reason why this host cannot run the harness (native Windows), else None."""
    return UNSUPPORTED_PLATFORM if (platform or _host_platform()) == "win32" else None


def main(argv=None) -> int:
    why = platform_refusal()
    if why:
        print(f"ies134 research: {why}", file=sys.stderr)
        return 2
    a = build_parser().parse_args(argv)
    return {"init": cmd_init, "preflight": cmd_preflight, "run": cmd_run, "finalize": cmd_finalize,
            "status": cmd_status}[a.cmd](a)
