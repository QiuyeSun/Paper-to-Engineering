"""Turn a finished solve job into a replayable case (首页“工程问题求解案例”).

    python -m studio.solve.trace --root BATCH_ROOT --relabel CASE_ID|all
    python -m studio.solve.trace --root BATCH_ROOT --job SOLVE_ID --case CASE_ID [--title ...] [--path N] [--feature]

Reads job.json (log, steps, turns) and every agent's Codex event stream (logs/<step>/codex.jsonl) and writes
BATCH_ROOT/solver/cases/<CASE_ID>.json: an ordered list of events -- the engineer's messages, the agents' short
progress messages, library searches, web searches (queries + result titles/domains), files read, code runs, papers
requested and delivered, reviews, answers and figures -- with the real elapsed time of each phase.  The web page
replays them in compressed time (thinking and search latency removed, nothing of the workflow left out).
Figures and answer markdown stay in the job dir and are served by /api/solve/<id>/file/...
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "studio" / "web"))
import common  # noqa: E402

from studio.solve import contracts, mathml  # noqa: E402
from studio.solve.contracts import STEPS, AGENTS as AGENT, GENERATE, PLAN, TARGET, VERIFY  # noqa: E402

PHASE = {n: label for n, label, _, _ in STEPS}
STAGE = {n: stage for n, _, _, stage in STEPS}
OLD = {k + "智能体": v for k, v in (("总控", TARGET), ("文献", GENERATE), ("知识", GENERATE), ("求解", GENERATE), ("审查", VERIFY))}


def relabel_events(events):
    phase = ""
    modes = {}
    lens = ""
    for e in events:
        kind, turn = e.get("kind"), e.get("turn") or 0
        if kind == "user":
            modes[turn] = e.get("mode")
        old = e.get("agent") or ""
        text = e.get("text") or ""
        if kind == "phase":
            lens = text.partition("：")[2] if text.startswith("独立审查") else ""
            phase = e.get("step") or next((k for k, label in PHASE.items() if text.startswith(label)), "")
            if not phase:
                phase = "fulltext" if "获取论文" in text else "analyze" if "问题分析" in text else ""
        agent = OLD.get(old, old)
        if kind in ("upload_req", "upload", "repro") or (kind == "read" and "MinerU 解析" in e.get("code", "")):
            agent = PLAN
        elif old.startswith("审查" + "智能体") or kind == "review":
            lens = old.partition("（")[2].rstrip("）") or lens
            agent = VERIFY + (f"（{lens}）" if lens else "")
        elif old in OLD and turn:
            agent = PLAN if modes.get(turn) == "ask" else GENERATE
        elif old in OLD and phase == "fulltext" and old == "总控" + "智能体":
            agent = PLAN
        if agent:
            e["agent"] = agent
        if kind == "phase":
            e.setdefault("stage", STAGE.get(phase, "校验" if agent.startswith(VERIFY) else
                                            "统筹" if agent in (PLAN, TARGET) else "执行"))
        if kind == "phase" and isinstance(e.get("text"), str):  # headings only: recorded speech and code stay as they were
            for name, replacement in OLD.items():
                e["text"] = e["text"].replace(name, agent if name == old and agent else replacement)
    return events


def relabel(root, cid):
    folder = Path(root) / "solver/cases"
    if not re.fullmatch(r"[\w-]+", cid):
        raise ValueError("invalid case id")
    count = 0
    for p in sorted(folder.glob("*.json")) if cid == "all" else [folder / f"{cid}.json"]:
        if p.is_symlink() or p.name == "featured.json":
            continue
        case = common.jload(p)
        if not isinstance(case, dict) or not isinstance(case.get("events"), list):
            continue
        before = json.dumps(case["events"])
        relabel_events(case["events"])
        if before != json.dumps(case["events"]):
            backup = p.with_suffix(".bak_agents")
            if not backup.exists() and not backup.is_symlink():
                with backup.open("xb") as f:
                    f.write(p.read_bytes())
            case["relabelled"] = True  # the page says that the names were mapped after the recording
            common.jdump(p, case)
            count += 1
    return count


def timeline(j):
    steps = {st["name"]: st for st in j.get("steps") or []}
    for st in steps.values():
        yield st, 0
        if st["name"] == "verify":
            for loop in j.get("loops", []):
                for name in ["plan", *loop["rerun"], "verify"]:
                    if name in steps:
                        yield steps[name], loop["n"]


def artifacts(out, name, n):
    stems = {Path(v).stem: k for k, v in contracts.OUTPUTS.items()}
    kept = out / "rounds" / f"r{n}" / "figures"

    def read(stem):
        earlier = out / f"{stem}_r{n}.json"
        data = common.jload(earlier if earlier.exists() else out / f"{stem}.json")
        if stem == "plan" and n:
            return contracts.public_fields(data, contracts.repair) or {}
        if stem == "env_probe":
            return contracts.public_fields(data, contracts.probe) or {}
        return contracts.public(data, stems.get(stem, stem)) or {}

    base = dict(agent=AGENT[name], turn=0)
    if name == "analyze":
        obj = read("problem_card").get("objective")
        if obj:
            yield dict(base, kind="objective", data=obj)
    elif name == "environment":
        yield dict(base, kind="env", items=read(name).get("items", []), probe=read("env_probe"))
    elif name == "plan" and n:
        plan = read("plan")
        yield dict(base, kind="replan", n=n, **{k: plan.get(k) for k in ("trigger_zh", "action_zh", "rerun")})
    elif name in ("plan", "mapping", "build", "migrate"):
        key = {"build": "algorithm", "migrate": "migration"}.get(name, name)
        data = read(key)
        if data:
            if key == "algorithm":
                data["equations"] = mathml.add(data.get("equations") or [])
            yield dict(base, kind=key, data=data)
            for fig in data.get("figures", []):
                folder = f"rounds/r{n}/figures/" if (kept / fig["file"]).is_file() else "work/figures/"
                yield dict(base, kind="figure", file=folder + fig["file"], caption_zh=fig.get("caption_zh"))
    elif name == "verify":
        data = read("evaluation")
        if data:
            yield dict(base, kind="evaluation", n=n, levels=data["levels"], **{"pass": data["pass"]})
    elif name == "report":
        if read("record"):
            yield dict(base, kind="record", data=read("record"))
        if read("report"):
            yield dict(base, kind="report", md="report.md", summary_zh=read("report").get("summary_zh"))


def ts(s):
    try:
        return datetime.fromisoformat(s).timestamp()
    except Exception:  # noqa: BLE001
        return None


def classify(cmd: str):
    c = cmd
    m = re.match(r"^/bin/(?:ba)?sh -lc (.*)$", c, re.S)
    if m:
        c = m.group(1).strip().strip("'\"")
    low = c.lower()
    files = re.findall(r"(?:library/methods/[\w.-]+\.md|fulltext/[\w.\-]+\.md|out/[\w./-]+\.(?:json|md)|input/[\w./-]+\.md|"
                       r"kit/[\w./-]+|methods/[\w./-]+)", c)
    first = low.split()[0] if low.split() else ""
    searching = re.search(r"\b(rg|grep)\b(?!\s+--files)", low) or ("jsonl" in low and re.search(r"re\.search|terms|patterns|query|keywords|lower\(\)", low))
    writing = re.search(r"(cat\s*>|tee\s|>\s*out/|write_text|json\.dump|open\([^)]*,\s*['\"]w)", c)
    if searching and not re.search(r"out/(local|online)_candidates|out/solution|out/problem_card", c):
        kind = "search_lib"
    elif writing:
        kind = "write"
    elif first in ("cat", "sed", "head", "tail", "nl", "less"):
        kind = "read"
    elif first in ("ls", "find", "pwd", "wc") or "rg --files" in low:
        kind = "list"
    elif re.search(r"\bpython3?\b|\.py\b", low):
        kind = "run"
    else:
        kind = "run"
    return kind, c, sorted(set(files))[:12]


def code_excerpt(c, n=14):
    lines = c.splitlines()
    out = "\n".join(lines[:n])
    if len(lines) > n:
        out += f"\n… （共 {len(lines)} 行）"
    return out[:1600]


def web_results(item):
    res = []
    raw = item.get("results")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw.replace("'", '"'))
        except Exception:  # noqa: BLE001
            raw = []
    for r in raw or []:
        if isinstance(r, dict):
            t = r.get("title") or (r.get("snippet") or "").lstrip("# ").split("\n")[0]
            res.append({"title": (t or "")[:140], "domain": r.get("domain") or "", "url": r.get("url") or ""})
    return res[:8]


def codex_events(path: Path, agent, turn=None):
    evs = []
    if not path.is_file():
        return evs
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            e = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        if e.get("type") != "item.completed":
            continue
        it = e.get("item") or {}
        ty = it.get("type")
        base = {"agent": agent, "turn": turn}
        if ty == "agent_message":
            txt = (it.get("text") or "").strip()
            if txt:
                evs.append(dict(base, kind="say", text=txt[:1200]))
        elif ty == "reasoning":
            txt = (it.get("text") or it.get("summary") or "")
            if isinstance(txt, list):
                txt = " ".join(map(str, txt))
            if txt:
                evs.append(dict(base, kind="think", text=str(txt)[:300]))
        elif ty == "command_execution":
            kind, c, files = classify(it.get("command") or "")
            out = (it.get("aggregated_output") or "")
            ev = dict(base, kind=kind, code=code_excerpt(c), files=files, ok=str(it.get("exit_code")) in ("0", "None"),
                      out=out[-900:] if kind in ("run", "search_lib") else out[:700])
            evs.append(ev)
        elif ty == "web_search":
            act = it.get("action")
            if isinstance(act, str):
                try:
                    act = json.loads(act.replace("'", '"'))
                except Exception:  # noqa: BLE001
                    act = {}
            act = act or {}
            if act.get("type") == "open_page":
                evs.append(dict(base, kind="open_page", url=act.get("url") or it.get("query"), results=web_results(it)))
            else:
                qs = act.get("queries") or [it.get("query") or ""]
                evs.append(dict(base, kind="web_search", queries=[q for q in qs if q][:8], results=web_results(it)))
        elif ty == "file_change":
            evs.append(dict(base, kind="write", files=[c.get("path") for c in it.get("changes") or [] if isinstance(c, dict)][:10], code=""))
    # the step's final one-line reply repeats the result card that follows it
    if evs and evs[-1]["kind"] == "say" and len(evs[-1]["text"]) < 300:
        evs.pop()
    return evs


def _is_claude_stream(path: Path):
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                e = json.loads(line)
                return e.get("type") == "system" and e.get("subtype") == "init"
    except Exception:  # noqa: BLE001
        return False
    return False


def _result_text(c):
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "\n".join(str(x.get("text") or "") for x in c if isinstance(x, dict))
    return ""


def claude_events(path: Path, agent, turn=None):
    """The same replay events as codex_events, from a Claude Code stream-json log (the agent behind Kimi, DeepSeek and
    other Anthropic-compatible models): text -> say, thinking -> think, Bash -> classified command, Read -> read,
    Write/Edit -> write, WebSearch -> web_search (queries + result links), WebFetch -> open_page."""
    evs, pend = [], {}
    root = None
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            e = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        if e.get("type") == "system" and e.get("subtype") == "init" and not root:
            root = (e.get("cwd") or "").rstrip("/") + "/"
        rel = (lambda f: f[len(root):] if root and isinstance(f, str) and f.startswith(root) else f)
        msg = e.get("message") or {}
        blocks = msg.get("content") if isinstance(msg.get("content"), list) else []
        base = {"agent": agent, "turn": turn}
        if e.get("type") == "assistant":
            for b in blocks:
                ty = b.get("type")
                if ty == "text" and (b.get("text") or "").strip():
                    evs.append(dict(base, kind="say", text=b["text"].strip()[:1200]))
                elif ty == "thinking" and b.get("thinking"):
                    evs.append(dict(base, kind="think", text=str(b["thinking"])[:300]))
                elif ty == "tool_use":
                    nm, inp = b.get("name"), b.get("input") or {}
                    if nm == "Bash":
                        kind, c, files = classify(inp.get("command") or "")
                        ev = dict(base, kind=kind, code=code_excerpt(c), files=[rel(f) for f in files], ok=True, out="")
                    elif nm == "Read":
                        ev = dict(base, kind="read", code="", files=[rel(inp.get("file_path"))], ok=True, out="")
                    elif nm in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
                        ev = dict(base, kind="write", files=[rel(inp.get("file_path") or inp.get("notebook_path"))], code="")
                    elif nm == "WebSearch":
                        ev = dict(base, kind="web_search", queries=[str(inp.get("query") or "")][:8], results=[])
                    elif nm == "WebFetch":
                        ev = dict(base, kind="open_page", url=inp.get("url"), results=[])
                    else:
                        continue
                    evs.append(ev)
                    pend[b.get("id")] = ev
        elif e.get("type") == "user":
            for b in blocks:
                if b.get("type") != "tool_result" or b.get("tool_use_id") not in pend:
                    continue
                ev, out = pend.pop(b["tool_use_id"]), _result_text(b.get("content"))
                if ev["kind"] == "web_search":
                    m = re.search(r"Links:\s*(\[.*?\])\s*(?:\n|$)", out, re.S)
                    try:
                        links = json.loads(m.group(1)) if m else []
                    except Exception:  # noqa: BLE001
                        links = []
                    ev["results"] = [{"title": str(x.get("title") or "")[:140], "url": str(x.get("url") or ""),
                                      "domain": re.sub(r"^https?://(www\.)?([^/]+).*$", r"\2", str(x.get("url") or ""))} for x in links if isinstance(x, dict)][:8]
                elif ev["kind"] == "open_page":
                    ev["results"] = []
                elif "out" in ev:
                    ev["ok"] = not b.get("is_error")
                    ev["out"] = out[-900:] if ev["kind"] in ("run", "search_lib") else out[:700]
    if evs and evs[-1]["kind"] == "say" and len(evs[-1]["text"]) < 300:
        evs.pop()
    return evs


def agent_events(path: Path, agent, turn=None):
    if not path.is_file():
        return []
    return claude_events(path, agent, turn) if _is_claude_stream(path) else codex_events(path, agent, turn)


def build(root: Path, sid: str, case_id: str, title=None, path=None, engine=None, note=None):
    d = root / "solve" / sid
    j = common.jload(d / "job.json") or {}
    record = common.jload(d / "out" / "record.json") or {}
    card = common.jload(d / "out" / "problem_card.json") or {}
    sol = common.jload(d / "out" / "solution.json") or {}
    loc = common.jload(d / "out" / "local_candidates.json") or {}
    onl = common.jload(d / "out" / "online_candidates.json") or {}
    ev = [{"kind": "user", "text": j.get("problem"), "turn": 0, "files": [f["name"] for f in j.get("files") or []]}]
    real = {}
    for st, k in timeline(j):
        n = st["name"]
        log = f"{n}_r{k}" if k else n
        a, b = ts(st.get("started") or ""), ts(st.get("finished") or "")
        if st.get("runs"):
            real[log] = sum(r["wall_s"] for r in st["runs"] if r["n"] == k)
        elif a and b:
            real[log] = round(b - a)
        if st.get("state") == "pending" and not (d / "logs" / log).exists():
            continue
        label = st.get("label") or PHASE.get(n, n)
        if st.get("state") == "skipped":
            label += "（跳过：" + (st.get("detail") or "") + "）"
        ev.append(dict(kind="phase", step=n, text=label, agent=AGENT.get(n), turn=0,
                       stage=st.get("stage") or STAGE.get(n), real_s=real.get(log)))
        if n == "intake" or st.get("state") == "skipped":
            continue
        if n == "fulltext":
            items = j.get("fulltext") or []
            if items:
                ev.append({"kind": "upload_req", "agent": PLAN, "turn": 0,
                           "items": [{k: x.get(k) for k in ("id", "title", "authors", "venue", "year", "doi", "url", "why_zh")} for x in items],
                           "bib": (d / "out" / "requested.bib").is_file(), "bib_dir": ""})
                got = [x for x in items if str(x.get("state", "")).startswith("delivered")]
                if got:
                    ev.append({"kind": "upload", "turn": 0,
                               "items": [{"id": x.get("id"), "title": x.get("title")} for x in got]})
            continue
        if n == "verify":
            rerun = common.jload(d / "out" / f"rerun_r{k}.json") or common.jload(d / "out/rerun.json")
            if rerun:
                ev.append(dict(kind="rerun", turn=0, data=rerun))
        for folder in (log, log + "_retry"):
            ev += agent_events(d / "logs" / folder / "codex.jsonl", AGENT.get(n), 0)
        if n == "analyze" and card:
            ev.append({"kind": "card", "agent": AGENT[n], "turn": 0, "data": {k: card.get(k) for k in ("title_zh", "class", "difficulties_zh", "keywords_en", "related_fields_en", "summary_zh") if card.get(k)}})
        if n == "retrieve" and loc:
            ev.append({"kind": "ranking", "agent": AGENT[n], "turn": 0, "source": "local", "coverage": loc.get("coverage"),
                       "items": [{"rank": c.get("rank"), "key": c.get("key"), "title": c.get("title_zh") or c.get("title"), "fit": c.get("fit"), "why_zh": c.get("why_zh")} for c in (loc.get("candidates") or [])[:10]]})
        if n == "online" and onl:
            ev.append({"kind": "ranking", "agent": AGENT[n], "turn": 0, "source": "online",
                       "items": [{"rank": c.get("rank"), "key": c.get("doi") or c.get("ref"), "title": c.get("title"), "fit": c.get("fit"), "why_zh": c.get("why_zh"), "year": c.get("year"), "venue": c.get("venue")} for c in (onl.get("candidates") or [])[:12]],
                       "bib": (d / "out" / "online.bib").is_file()})
        ev.extend(artifacts(d / "out", n, k))
        if n == "synthesize" and sol:
            ev.append({"kind": "answer", "agent": GENERATE, "turn": 0, "answer_type": sol.get("answer_type"), "summary_zh": sol.get("summary_zh"),
                       "md": "solution.md", "ranking": [{"rank": r.get("rank"), "ref": r.get("ref"), "title": r.get("title"), "fit": r.get("fit"), "verified": r.get("verified"), "source": r.get("source")} for r in (sol.get("ranking") or [])[:10]],
                       "plan": (sol.get("plan") or {}).get("title_zh"), "confidence": sol.get("confidence")})
    for t in j.get("turns") or []:
        n = t["n"]
        agent = PLAN if t.get("mode") == "ask" else GENERATE
        ev.append({"kind": "user", "text": t.get("user"), "turn": n, "files": [f["name"] for f in t.get("files") or []], "mode": t.get("mode"), "simulated_user": t.get("simulated_user")})
        a, b = ts(t.get("started") or ""), ts(t.get("finished") or "")
        if a and b:
            real[f"T{n}"] = round(b - a)
        for f in t.get("files") or []:
            if f["name"].lower().endswith(".pdf"):
                ev.append({"kind": "read", "agent": PLAN, "turn": n, "files": [f["name"]], "code": "MinerU 解析 PDF → fulltext/", "ok": True})
        td = d / "out" / "turns" / f"T{n}"
        for p in sorted((d / "logs").glob(f"T{n}_review_*")):
            lens = p.name.split("_review_")[-1]
            ev.append({"kind": "phase", "text": "独立审查：" + lens, "stage": "校验", "agent": f"{VERIFY}（{lens}）", "turn": n})
            ev += agent_events(p / "codex.jsonl", f"{VERIFY}（{lens}）", n)
            r = common.jload(td / f"review_{lens}.json")
            if r:
                ev.append({"kind": "review", "agent": f"{VERIFY}（{lens}）", "turn": n, "summary_zh": r.get("summary_zh"),
                           "verdicts": [{k: v.get(k) for k in ("id", "verdict", "objection_zh")} for v in r.get("verdicts") or [] if isinstance(v, dict)][:16]})
        for p in sorted((d / "input" / "turns" / f"T{n}_reviews").glob("*.md")) if (d / "input" / "turns" / f"T{n}_reviews").is_dir() else []:
            ev.append({"kind": "review_ext", "agent": p.stem.replace("-", " "), "turn": n, "text": p.read_text(encoding="utf-8")[:2500]})
        ev.append({"kind": "phase", "text": f"第 {n} 轮：{agent}", "stage": "统筹" if agent == PLAN else "执行", "agent": agent, "turn": n, "real_s": real.get(f"T{n}")})
        ev += agent_events(d / "logs" / f"T{n}" / "codex.jsonl", agent, n)
        ans = common.jload(td / "answer.json") or {}
        for fg in ans.get("figures") or []:
            if isinstance(fg, dict) and fg.get("file") and (td / fg["file"]).is_file():
                ev.append({"kind": "figure", "agent": agent, "turn": n, "file": f"turns/T{n}/{fg['file']}", "caption_zh": fg.get("caption_zh")})
        for rj in [x for x in j.get("repro_jobs") or [] if x.get("turn") == n]:
            ev.append({"kind": "repro", "agent": PLAN, "turn": n, "name": rj.get("name"), "job": rj.get("job"),
                       "key": "up_" + str(rj.get("job"))})
        if ans:
            ev.append({"kind": "answer", "agent": agent, "turn": n, "summary_zh": ans.get("summary_zh"), "md": f"turns/T{n}/answer.md",
                       "results": (ans.get("results") or [])[:12], "candidates": [{k: c.get(k) for k in ("id", "name_zh", "idea_zh", "builds_on")} for c in ans.get("candidates") or [] if isinstance(c, dict)][:16],
                       "selected": ans.get("selected")})
            reqs = [x for x in ans.get("fulltext_wanted") or [] if isinstance(x, dict)]
            if reqs:
                ev.append({"kind": "upload_req", "agent": agent, "turn": n,
                           "items": [{k: x.get(k) for k in ("title", "authors", "venue", "year", "doi", "url", "why_zh")} for x in reqs],
                           "bib": (td / "requested.bib").is_file(), "bib_dir": f"turns/T{n}/"})
    for i, e in enumerate(relabel_events(ev)):
        e["i"] = i
    counts = {k: sum(1 for e in ev if e["kind"] == k) for k in ("web_search", "search_lib", "read", "run", "figure", "user")}
    counts["queries"] = sum(len(e.get("queries") or []) for e in ev if e["kind"] == "web_search")
    if not counts["queries"]:  # searched through the interfaces of OpenAlex, Crossref …: the step lists its queries
        counts["queries"] = len((common.jload(d / "out" / "online_candidates.json") or {}).get("queries") or [])
    full = j.get("depth") == "full"
    read = {re.sub(r"^.*fulltext/(T?\d*_?F?\d+)[^/]*$", r"\1", f) for e in ev for f in e.get("files") or [] if ("fulltext/" in f or f.endswith(".pdf")) and not f.endswith("INDEX.json")}
    for e in ev:  # reads by wildcard (cat fulltext/F3* ...) name no single file
        if e.get("kind") == "read" and isinstance(e.get("code"), str):
            read.update(re.findall(r"fulltext/(T?\d*_?F\d+)", e["code"]))
        if isinstance(e.get("code"), str):  # open-access articles the agent fetched itself as web pages
            read.update(re.findall(r"work/papers/([\w.-]+)\.(?:html?|xml)\b", e["code"]))
    counts["papers_read"] = len(read)
    case = {"id": case_id, "job": sid, "title": title or card.get("title_zh") or (j.get("problem") or "")[:40], "path": path or (4 if full else None),
            "problem": j.get("problem"), "engine": engine or record.get("engine") or j.get("agent_model") or j.get("model") or "Codex（GPT-6.1 Sol）", "note": note,
            "answer_type": sol.get("answer_type"), "real_s": sum(v for v in real.values() if v), "real": real,
            "counts": counts, "turns": len(j.get("turns") or []), **({"evaluation": j["evaluation"]} if full and j.get("evaluation") else {}), "built": common.now(), "events": ev}
    out = root / "solver" / "cases"
    out.mkdir(parents=True, exist_ok=True)
    common.jdump(out / f"{case_id}.json", case)
    return case


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--job")
    ap.add_argument("--relabel")
    ap.add_argument("--case")
    ap.add_argument("--title")
    ap.add_argument("--path", type=int)
    ap.add_argument("--engine")
    ap.add_argument("--note")
    a = ap.parse_args()
    if a.relabel:
        print(relabel(a.root, a.relabel))
        return
    if not a.job or not a.case:
        ap.error("provide --job and --case or --relabel")
    c = build(Path(a.root), a.job, a.case, a.title, a.path, a.engine, a.note)
    print(c["id"], len(c["events"]), c["counts"], c["real_s"])


if __name__ == "__main__":
    main()
