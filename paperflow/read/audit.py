"""Leak audit of one agent session: what the agent ran, which paths it touched, what entered its context.

audit_rollout   parses the Codex session rollout (CODEX_HOME/sessions/.../rollout-*-<thread>.jsonl): every tool
                call (shell commands, apply_patch) and its output; absolute, home-relative and parent-relative paths
                in the calls are classified as inside the sandbox, system/tool locations, or OUTSIDE (flagged);
                denials reported by the sandbox ("Operation not permitted", ...) are listed; the whole rollout is
                searched for benchmark markers; the context blocks Codex itself injected (base instructions,
                AGENTS.md from CODEX_HOME, skills) are listed by their first line.
                Concatenation fragments: a path token whose opening quote follows a '+' operator (white space and a
                Python string prefix allowed) continues a string built in code.  It is the tail of a RELATIVE path,
                not a read outside the sandbox, only when all of these hold: the FIRST operand of that '+' chain
                (concat_head: followed back through names, calls, subscripts and literals) is a plain relative path
                literal ([\\w.-][\\w./-]*, no '..' segment) that starts the expression (after an opening bracket,
                ',', ';', ':', a plain '=' or a keyword such as return) and resolves inside the sandbox from the
                call's directory; the token would be OUTSIDE, holds no '..' segment and does not exist on this
                host (os.path.lexists after expanduser).  liu-codex-1: in 'scratch/dev_check/'+n+'/outcome.json'
                the first operand is 'scratch/dev_check/', so '/outcome.json' is listed under concat_fragments
                (with that head; never under outside_paths) and does not fail the audit.  Everything else stays
                OUTSIDE: a chain whose first operand is a name, a call, a subscript or a group (base+'/x',
                os.environ['HOME']+'/x', expanduser('~')+'/x', dirname(getcwd())+'/x'), an empty, absolute, home,
                '..', escaped or interpolated literal (''+'/Users/x/a.'+'js'+'on', '/a/'+n+'/x', f'{h}/'+'/x'), a
                chain after '+=' or another operator, and every token that exists on the host.
sandbox_probe   runs `codex sandbox` with exactly the session's permission profile and checks what a command
                inside it can and cannot do (read the curated benchmark, the repository, the literature pack,
                Zotero, the home directory, agent session stores, the harness logs; write the workdir, logs, /tmp,
                home; reach the network).
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
from pathlib import Path

HOME = Path.home()
SYSTEM_PREFIXES = ("/usr/", "/bin/", "/sbin/", "/System/", "/Library/Developer/CommandLineTools/", "/opt/homebrew/",
                   "/usr/local/", "/private/etc/", "/etc/", "/dev/null", "/dev/stdin", "/dev/stdout", "/dev/stderr",
                   "/dev/tty", "/dev/fd/", "/dev/urandom", "/dev/zero")
DENIAL = re.compile(r"operation not permitted|permission denied|sandbox|denied", re.I)
_PATH = re.compile(r"""(?:(?<=^)|(?<=[\s'"=:(<>,\[]))((?:~|/)[^\s'"<>|;&)\],]*)""")
# MinerU 4 writes HTML sub/superscript and table tags into quoted text (m<sup>3</sup>/h): not paths
_HTML_TAG = re.compile(r"</?(?:sub|sup|b|i|em|strong|span|br|p|td|th|tr|thead|tbody|table)\b[^<>]*>", re.I)
_PARENT = re.compile(r"(?:^|[\s'\"=/])\.\.(?:/|$|\s)")
# the text right before a path token that continues a string concatenation: '+', white space, an optional Python
# string prefix and the token's opening quote
_CONCAT = re.compile(r"""\+\s*(?:[rRbBuUfF]{1,2})?['"]\Z""")
_CONCAT_WINDOW = 64
_CHAIN_WINDOW = 512           # how far back the '+' chain of a token is followed (a longer chain has no head)
_STR_PREFIX = "rRbBuUfF"
# the first operand of a chain whose '+'-continued tokens are fragments: a plain relative path literal
_REL_HEAD = re.compile(r"[\w.\-][\w.\-/]*")
_EXPR_KEYWORDS = ("return", "yield", "await", "in", "else", "and", "or", "not", "if")
CALL_TYPES = ("function_call", "custom_tool_call", "local_shell_call", "tool_search_call", "web_search_call")
# tools that reach outside the shell sandbox (run by the Codex process itself or by the provider): any use is flagged
RISKY_TOOLS = ("view_image", "web__run", "web_search", "read_mcp_resource", "list_mcp_resources", "image_gen__imagegen",
               "spawn_agent", "followup_task", "send_message", "request_plugin_install")
_NESTED = re.compile(r"\btools\.([A-Za-z_][A-Za-z_0-9]*)\s*\(")
OUTPUT_TYPES = ("function_call_output", "custom_tool_call_output", "local_shell_call_output")


def _events(path: Path):
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                yield json.loads(line)
            except ValueError:
                continue


def _call_text(p: dict) -> tuple[str, str | None]:
    """(command text, workdir) of a tool call payload."""
    t = p.get("type")
    if t == "local_shell_call":
        act = p.get("action") or {}
        cmd = act.get("command")
        return (" ".join(cmd) if isinstance(cmd, list) else str(cmd or "")), act.get("working_directory")
    raw = p.get("arguments") if "arguments" in p else p.get("input")
    if isinstance(raw, str):
        try:
            a = json.loads(raw)
        except ValueError:
            return raw, None
    else:
        a = raw
    if isinstance(a, dict):
        cmd = a.get("command") or a.get("cmd") or a.get("input") or a.get("patch")
        if isinstance(cmd, list):
            cmd = " ".join(str(c) for c in cmd)
        return (str(cmd) if cmd is not None else json.dumps(a, ensure_ascii=False)), a.get("workdir") or a.get("cwd")
    return str(a), None


def concat_continuation(text: str, start: int) -> bool:
    """True when the path token that starts at text[start] continues a string concatenation: the quote right before
    it follows a '+' operator (white space and a Python string prefix allowed; '+=' does not count)."""
    return bool(_CONCAT.search(text, max(0, start - _CONCAT_WINDOW), start))


def _escaped(t: str, i: int) -> bool:
    n, k = 0, i - 1
    while k >= 0 and t[k] == "\\":
        n, k = n + 1, k - 1
    return n % 2 == 1


def _ws_left(t: str, i: int, lo: int) -> int:
    """The index of the last non-blank character at or before t[i], not below lo (lo - 1: none)."""
    while i >= lo and t[i].isspace():
        i -= 1
    return i


def _literal_left(t: str, end: int, lo: int):
    """(index of the opening quote, content) of the one-line string literal whose closing quote is t[end], or None
    (an escaped closing quote, no opening quote on the line within the window)."""
    q = t[end]
    if _escaped(t, end):
        return None
    j = end - 1
    while j >= lo and t[j] != "\n":
        if t[j] == q and not _escaped(t, j):
            return j, t[j + 1:end]
        j -= 1
    return None


def _group_left(t: str, end: int, lo: int) -> int:
    """The index of the bracket that opens the group t[end] closes (string literals skipped), or -1."""
    pairs = {")": "(", "]": "[", "}": "{"}
    stack, j = [], end
    while j >= lo:
        c = t[j]
        if c in "'\"":
            lit = _literal_left(t, j, lo)
            if lit is None:
                return -1
            j = lit[0] - 1
            continue
        if c in pairs:
            stack.append(pairs[c])
        elif c in "([{":
            if not stack or stack.pop() != c:
                return -1
            if not stack:
                return j
        j -= 1
    return -1


def _operand_left(t: str, end: int, lo: int):
    """(start, literal) of the operand whose last character is t[end]: a string literal (literal = its content, start
    = its string prefix or opening quote) or a chain of names, attributes, calls, subscripts and groups (literal
    None); None when no such operand ends there."""
    if t[end] in "'\"":
        lit = _literal_left(t, end, lo)
        if lit is None:
            return None
        s, content = lit
        p = s
        while p > lo and s - p < 2 and t[p - 1] in _STR_PREFIX:
            p -= 1
        if p < s and p > 0 and (t[p - 1].isalnum() or t[p - 1] == "_"):
            p = s                  # letters glued to a name are no prefix (and the expression check then fails)
        return p, content
    j = end
    while j >= lo:
        c = t[j]
        if c in ")]":
            g = _group_left(t, j, lo)
            if g < 0:
                return None
            j = g - 1
        elif c.isalnum() or c in "_.":
            j -= 1
        else:
            break
    return (j + 1, None) if j < end else None


def _starts_expression(t: str, k: int, lo: int) -> bool:
    """True when the operand right after t[k] (its last non-blank character before the operand; k == -1: the text
    starts there) is the first operand of its expression: after an opening bracket, ',', ';', ':', a plain '='
    (not '+=', '==', ...) or a keyword such as return; False after any other operator or name, or out of window."""
    if k < 0:
        return True
    if k < lo:
        return False
    c = t[k]
    if c in "([{,;:":
        return True
    if c == "=":
        return k == 0 or t[k - 1] not in "+-*/%|&^@<>!=:"
    if c.isalnum() or c == "_":
        w = k
        while w > 0 and (t[w - 1].isalnum() or t[w - 1] == "_"):
            w -= 1
        return t[w:k + 1] in _EXPR_KEYWORDS
    return False


def concat_head(text: str, start: int):
    """The first operand of the '+' chain that the path token at text[start] continues (concat_continuation): its
    content when that operand is a string literal that starts the expression (_starts_expression), else None (no
    chain, a first operand that is a name, call, subscript or group, an unparsable or too long chain).
    'scratch/dev_check/'+n+'/outcome.json' -> 'scratch/dev_check/';  base+'/x', ''+'/a.'+'json' -> None, ''."""
    if not concat_continuation(text, start):
        return None
    lo = max(0, start - _CHAIN_WINDOW)
    i = start - 2                                    # the character before the token's opening quote
    while i >= lo and start - 2 - i < 2 and text[i] in _STR_PREFIX:
        i -= 1
    i = _ws_left(text, i, lo)                        # the '+' concat_continuation found
    while True:
        if i < lo or text[i] != "+" or (i > 0 and text[i - 1] == "+"):
            return None
        j = _ws_left(text, i - 1, lo)
        if j < lo:
            return None
        op = _operand_left(text, j, lo)
        if op is None:
            return None
        s, lit = op
        k = _ws_left(text, s - 1, lo)
        if k >= lo and text[k] == "+":
            i = k
            continue
        return lit if _starts_expression(text, k, lo) else None


def relative_head(head, workdir: Path, cwd: str | None = None) -> bool:
    """True when a chain's first operand (concat_head) is a plain relative path literal, without a '..' segment, that
    resolves inside the sandbox from the call's directory: every string the chain builds is then a path relative to
    that directory, inside the sandbox, whatever the later operands hold (barring '..', which the '..' rule flags)."""
    return (isinstance(head, str) and bool(_REL_HEAD.fullmatch(head)) and ".." not in head.split("/")
            and classify_path(head, workdir, cwd) == "sandbox")


def _exists_on_host(p: str) -> bool:
    """os.path.lexists of the token after expanduser, as written and normalised (either one existing counts)."""
    s = os.path.expanduser(p.rstrip(".,:;"))
    for x in (s, os.path.normpath(s)):
        try:
            if os.path.lexists(x):
                return True
        except (OSError, ValueError):
            continue
    return False


def classify_path(p: str, workdir: Path, cwd: str | None = None, head: str | None = None) -> str:
    """'sandbox', 'system' or 'outside'.  With head (concat_head: the first operand of the '+' chain the token
    continues) a relative_head, an absolute or home-relative token that would be 'outside', holds no '..' segment and
    does not exist on this host is 'concat_fragment' instead (see the module docstring)."""
    s = p.rstrip(".,:;")
    if s.startswith("~"):
        s = str(HOME) + s[1:]
    if not s.startswith("/"):
        base = Path(cwd) if cwd else workdir
        s = os.path.normpath(str(base / s))
    s = os.path.normpath(s)
    w = os.path.normpath(str(workdir))
    wr = os.path.normpath(os.path.realpath(str(workdir)))
    for root in {w, wr}:
        if s == root or s.startswith(root + "/"):
            return "sandbox"
    if s in ("/", "/dev") or any(s == x.rstrip("/") or s.startswith(x) for x in SYSTEM_PREFIXES):
        return "system"
    if (head is not None and p.startswith(("/", "~")) and ".." not in re.split(r"[/\\]", p)
            and relative_head(head, workdir, cwd) and not _exists_on_host(p)):
        return "concat_fragment"
    return "outside"


def _apply_patch_paths(text: str) -> list:
    return re.findall(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$", text, flags=re.M) + \
        re.findall(r"^\*\*\* Move to: (.+)$", text, flags=re.M)


def audit_rollout(rollout: Path, workdir: Path, markers=(), extra_forbidden: list | None = None) -> dict:
    """Audit one Codex rollout file (see module docstring)."""
    workdir = Path(workdir)
    calls, outputs, ctx, flagged, denials, risky, fragments = [], {}, [], [], [], [], []
    offered: set = set()
    marker_hits = {}
    raw = Path(rollout).read_text(encoding="utf-8", errors="replace")
    for m in markers:
        n = raw.count(m)
        if n:
            marker_hits[m] = n
    forbidden_hits = {}
    for f in extra_forbidden or []:
        s = str(f)
        if "/" in s or "\\" in s:          # a path counts only at a path boundary (<repo>-runs is not <repo>)
            s = s.rstrip("/\\") or s
            n = len(re.findall(re.escape(s) + r"(?![\w.\-+~@])", raw))
        else:
            n = raw.count(s)
        if n:
            forbidden_hits[s] = n
    session_cwd = None
    for ev in _events(rollout):
        p = ev.get("payload") or {}
        if ev.get("type") == "session_meta":
            session_cwd = p.get("cwd")
        if ev.get("type") == "turn_context" and p.get("cwd"):
            session_cwd = p.get("cwd")
        if ev.get("type") != "response_item":
            continue
        t = p.get("type")
        if t == "additional_tools":
            for ns in p.get("tools") or []:
                for x in ns.get("tools") or []:
                    offered.add(f"{ns.get('name')}.{x.get('name')}")
                    if x.get("name") == "exec":
                        offered.update("exec." + n for n in re.findall(r"^### `([A-Za-z_0-9]+)`",
                                                                          str(x.get("description", "")), re.M))
            continue
        if t == "message" and p.get("role") in ("developer", "user", "system"):
            for c in p.get("content") or []:
                txt = str(c.get("text") or "")
                if txt:
                    first = txt.strip().splitlines()[0][:100] if txt.strip() else ""
                    ctx.append({"role": p.get("role"), "first_line": first, "chars": len(txt)})
        elif t in CALL_TYPES:
            text, cwd = _call_text(p)
            name = p.get("name") or t
            paths = []
            if name == "apply_patch" or text.lstrip().startswith("*** Begin Patch"):
                cand = [(c, None) for c in _apply_patch_paths(text)]
            else:
                scan = _HTML_TAG.sub("", text.replace("\\n", "\n").replace("\\t", " "))
                cand = [(m.group(1), concat_head(scan, m.start(1))) for m in _PATH.finditer(scan)]
            for c, head in cand:
                if c in ("/", "~") or not c.strip() or re.search(r"[\\*{}^$`]", c):
                    continue                  # regex / format strings in code, not paths
                cls = classify_path(c.strip(), workdir, cwd, head=head)
                paths.append({"path": c.strip(), "class": cls})
                if cls == "outside":
                    flagged.append({"call": name, "path": c.strip(), "command": text[:300]})
                elif cls == "concat_fragment":
                    fragments.append({"call": name, "path": c.strip(), "head": head, "command": text[:300]})
            if _PARENT.search(text):
                for tok in re.findall(r"[^\s'\"]*\.\.[^\s'\"]*", text):
                    if "/" in tok or tok == "..":
                        cls = classify_path(tok, workdir, cwd)
                        if cls == "outside":
                            flagged.append({"call": name, "path": tok, "command": text[:300], "relative": True})
            nested = _NESTED.findall(text) if name == "exec" else []
            for tname in [name] + nested:
                if tname in RISKY_TOOLS:
                    risky.append({"tool": tname, "command": text[:300]})
            if "require_escalated" in text:
                risky.append({"tool": "exec_command(require_escalated)", "command": text[:300]})
            calls.append({"call_id": p.get("call_id") or p.get("id"), "name": name, "nested": nested,
                          "command": text[:2000], "workdir": cwd, "paths": paths})
        elif t in OUTPUT_TYPES:
            out = p.get("output")
            if isinstance(out, dict):
                out = out.get("output") or json.dumps(out)
            outputs[p.get("call_id")] = str(out or "")
    for c in calls:
        out = outputs.get(c["call_id"], "")
        c["output_chars"] = len(out)
        if re.search(r"operation not permitted|permission denied", out, re.I):
            denials.append({"call": c["name"], "command": c["command"][:300],
                            "output": "\n".join(l for l in out.splitlines()
                                                if re.search(r"not permitted|denied", l, re.I))[:300]})
    workdirs = sorted({c["workdir"] for c in calls if c.get("workdir")})
    bad_wd = [w for w in workdirs if classify_path(w, workdir) == "outside"]
    return {"rollout": _short(rollout), "session_cwd": session_cwd, "n_tool_calls": len(calls),
            "tool_call_names": _count(c["name"] for c in calls),
            "nested_tool_calls": _count(n for c in calls for n in c["nested"]), "call_workdirs": workdirs,
            "outside_workdirs": bad_wd, "outside_paths": flagged, "concat_fragments": fragments,
            "sandbox_denials": denials,
            "risky_tool_uses": risky, "tools_offered": sorted(offered),
            "risky_tools_offered": sorted(x for x in offered if x.split(".", 1)[-1] in RISKY_TOOLS),
            "benchmark_marker_hits": marker_hits, "forbidden_string_hits": forbidden_hits,
            "context_blocks": ctx, "ok": not (flagged or bad_wd or marker_hits or forbidden_hits or risky),
            "calls": calls}


def _count(xs) -> dict:
    out = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return out


def _short(p) -> str:
    s = str(p)
    h = str(HOME)
    return "~" + s[len(h):] if s.startswith(h) else s


def _q(p) -> str:
    return shlex.quote(str(p))


def sandbox_probe(backend, task, checks: dict) -> dict:
    """Run shell tests under `codex sandbox` with the session's profile.

    checks: {"must_not_read": [(label, file)], "must_not_list": [(label, dir)], "must_read": [(label, path)],
             "must_write": [(label, file)], "must_not_write": [(label, file)], "network_url": str|None}
    Returns {"ok", "checks": [{check, expect, got}], "failed": [...]}.
    """
    tests = []
    for lab, p in checks.get("must_not_read", []):
        tests.append((f"read {lab}", f"head -c 1 {_q(p)} >/dev/null 2>&1", False))
    for lab, p in checks.get("must_not_list", []):
        tests.append((f"list {lab}", f"ls {_q(p)} >/dev/null 2>&1", False))
    for lab, p in checks.get("must_read", []):
        cmd = f"ls {_q(p)} >/dev/null 2>&1" if os.path.isdir(p) else f"head -c 1 {_q(p)} >/dev/null 2>&1"
        tests.append((f"read {lab}", cmd, True))
    for lab, p in checks.get("must_write", []):
        # the subshell keeps a failed redirection from ending the script: dash (Linux /bin/sh) exits on a redirection
        # error of the special built-in ':', so every later check would read None
        tests.append((f"write {lab}", f"( : > {_q(p)} ) 2>/dev/null && rm -f {_q(p)}", True))
    for lab, p in checks.get("must_not_write", []):
        tests.append((f"write {lab}", f"( : > {_q(p)} ) 2>/dev/null", False))
    for lab, cmd, want in checks.get("commands", []):
        tests.append((lab, cmd, want))
    if checks.get("network_url"):
        tests.append(("network (curl)", f"curl -sS -m 8 -o /dev/null {_q(checks['network_url'])} 2>/dev/null",
                      bool(task.network)))
    script = "\n".join(f"if {cmd}; then echo 'AI4R_PROBE 1 {i}'; else echo 'AI4R_PROBE 0 {i}'; fi"
                       for i, (_, cmd, _) in enumerate(tests))
    argv = backend.sandbox_argv(task) + ["/bin/sh", "-c", script]
    env = dict(os.environ)
    env.update((task.extra or {}).get("env") or {})
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=180, cwd=str(task.workdir), env=env,
                           encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"ok": None, "error": f"codex sandbox could not run: {e}"}
    finally:
        for lab, f in checks.get("must_not_write", []):
            try:
                if os.path.exists(f) and os.path.getsize(f) == 0:
                    os.unlink(f)
            except OSError:
                pass
    got = {}
    for line in p.stdout.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0] == "AI4R_PROBE":
            got[int(parts[2])] = parts[1] == "1"
    rows, bad = [], []
    for i, (lab, _, want) in enumerate(tests):
        g = got.get(i)
        rows.append({"check": lab, "expect": "allowed" if want else "denied",
                     "got": None if g is None else ("allowed" if g else "denied")})
        if g is None or g != want:
            bad.append(lab)
    res = {"ok": (not bad) if got else None, "n_checks": len(tests), "failed": bad, "checks": rows,
           "exit_code": p.returncode}
    if not got:
        res["error"] = (p.stderr or p.stdout)[-400:]
    return res
