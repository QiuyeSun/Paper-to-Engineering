"""Task builder, MockBackend run and rollout audit of paperflow.read (no model calls)."""
import json
import os
import shutil
import sys
import zipfile
from pathlib import Path

import pytest

from paperflow.read import audit, mineru, run, task

FIX = Path(__file__).resolve().parent / "fixtures"
GOOD = (FIX / "mini_extraction_good.json").read_text(encoding="utf-8")
META = {"short_id": "toy2026", "title": "A toy district heating case", "authors": ["Doe, J."], "year": "2026"}


@pytest.fixture()
def built(tmp_path):
    return task.build_task(None, mineru_dir=FIX / "mini_paper", root=tmp_path / "runs", run_id="toy_run", meta=META)


def test_sandbox_holds_only_the_paper_and_the_task(built):
    work = Path(built["work"])
    files = sorted(p.relative_to(work).as_posix() for p in work.rglob("*") if p.is_file())
    assert files == ["TASK.md", "paper/full.md", "paper/pages.md", "schema/paper_params.v1.schema.json",
                     "schema/units.v1.json", "tools/validate.py"]
    assert (work / "out").is_dir() and not any((work / "out").iterdir())
    assert (FIX / "mini_paper" / "full.md").read_bytes() == (work / "paper" / "full.md").read_bytes()
    pages = (work / "paper" / "pages.md").read_text(encoding="utf-8")
    assert "<!-- page 2 -->" in pages and '<!-- table label="Table 1" page=2 cols=5 merged=0 -->' in pages
    assert "| 3 | 2 | 4 | 95.2 | 100 |" in pages
    txt = (work / "TASK.md").read_text(encoding="utf-8")
    assert "A toy district heating case" in txt and "No figure images" in txt and "{" not in txt.split("Rules")[0]
    assert built["leak_check"]["ok"] and not any(m in txt for m in task.BENCHMARK_MARKERS)
    run_dir = Path(built["run_dir"])
    assert (run_dir / "paper" / "full.md").is_file() and (run_dir / "logs" / "build.json").is_file()
    assert not task._inside(run_dir, task.REPO_DIR)


def test_builder_refuses_repo_root_and_reuse(tmp_path, built):
    with pytest.raises(ValueError):
        task.build_task(None, mineru_dir=FIX / "mini_paper", root=task.REPO_DIR / "paperflow_runs_tmp", meta=META)
    assert not (task.REPO_DIR / "paperflow_runs_tmp").exists()
    with pytest.raises(FileExistsError):
        task.build_task(None, mineru_dir=FIX / "mini_paper", root=tmp_path / "runs", run_id="toy_run", meta=META)


def test_leak_check_catches_benchmark_files_and_markers(tmp_path):
    w = tmp_path / "w"
    w.mkdir()
    (w / "notes.md").write_text("see cases/benchmarks for answers", encoding="utf-8")
    rep = task.leak_check(w)
    assert not rep["ok"] and rep["marker_hits"] == [("notes.md", "cases/benchmarks")]
    notice = task.BENCHMARK_DIR / "barry_liu2016" / "NOTICE.txt"
    if notice.is_file():
        (w / "notes.md").unlink()
        shutil.copyfile(notice, w / "copy.txt")
        rep = task.leak_check(w)
        assert rep["identical_files"] == [("copy.txt", "barry_liu2016/NOTICE.txt")]


def test_mineru_zip_unpack_refuses_parent_paths(tmp_path):
    z = tmp_path / "bad.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("../evil.md", "x")
    with pytest.raises(ValueError):
        mineru.unpack_zip(z, tmp_path / "out")
    ok = tmp_path / "ok.zip"
    with zipfile.ZipFile(ok, "w") as f:
        f.write(FIX / "mini_paper" / "full.md", "T8/full.md")
        f.write(FIX / "mini_paper" / "content_list.json", "T8/content_list.json")
    d = mineru.unpack_zip(ok, tmp_path / "ok")
    assert (d / "full.md").is_file()


def test_mock_backend_run_validates_against_the_pristine_paper(built):
    script = [{"write": "out/paper_params.json", "text": GOOD},
              {"usage": {"input_tokens": 120, "output_tokens": 30}}, {"say": "done"}]
    rec = run.run_extraction(built, backend_name="mock", model="mock-1", effort=None, mock_script=script, probe=False)
    assert rec["status"] == "ok" and rec["output_present"]
    assert rec["validation"]["ok"] and rec["validation"]["n_errors"] == 0
    assert rec["usage"]["total_tokens"] == 150 and rec["usage"]["source"] == "mock"
    assert rec["sandbox_inputs_changed"] == [] and rec["sandbox_new_files"] == ["out/paper_params.json"]
    res = Path(built["result"])
    doc = json.loads((res / "paper_params.json").read_text(encoding="utf-8"))
    assert doc["extraction"]["agent"]["backend"] == "mock" and doc["extraction"]["task_id"] == "toy_run"
    assert json.loads((res / "run_record.json").read_text(encoding="utf-8"))["model"] == "mock-1"


def test_tampered_sandbox_paper_does_not_help(tmp_path):
    b = task.build_task(None, mineru_dir=FIX / "mini_paper", root=tmp_path / "runs", run_id="tamper", meta=META)
    bad = json.loads(GOOD)
    bad["networks"]["heat"]["global_parameters"]["supply_temperature"]["source"]["quote"] = "supply is 80 C"
    full = (FIX / "mini_paper" / "full.md").read_text(encoding="utf-8") + "\nsupply is 80 C\n"
    script = [{"write": "paper/full.md", "text": full}, {"write": "out/paper_params.json", "text": json.dumps(bad)}]
    rec = run.run_extraction(b, backend_name="mock", model="mock-1", effort=None, mock_script=script, probe=False)
    assert rec["sandbox_inputs_changed"] == ["paper/full.md"]
    assert rec["validation"]["ok"] is False and rec["validation"]["error_codes"] == {"quote_not_found": 1}


@pytest.mark.skipif(os.name == "nt", reason="Codex seatbelt profile paths are POSIX (macOS/Linux)")
def test_codex_profile_is_an_allow_list(built):
    from providers.adapters import AgentTask, get_backend
    be = get_backend("codex")
    t = AgentTask(prompt="", workdir=Path(built["work"]), log_dir=Path(built["logs"]), model="m", network=False,
                  extra=run.codex_extra(built))
    prof = be.profile(t)
    assert '":minimal"="read"' in prof and '":workspace_roots"="write"' in prof and "extends" not in prof
    assert "enabled=false" in prof and f'"{built["logs"]}"="deny"' in prof
    assert str(task.REPO_DIR) not in prof                              # the repository is simply not readable
    assert run.codex_extra(built)["env"]["PATH"].startswith("/opt/homebrew/bin")
    argv, _, _ = be.command(t)
    assert "--ignore-user-config" in argv and 'web_search="disabled"' in argv and "-" == argv[-1]
    assert "features.image_generation=false" in argv


def _rollout(tmp_path, work, cmds, outputs=(), extra_text=""):
    lines = [{"type": "session_meta", "payload": {"cwd": str(work)}},
             {"type": "response_item", "payload": {"type": "message", "role": "user",
                                                   "content": [{"type": "input_text", "text": "# AGENTS.md instructions\nx"}]}}]
    for i, c in enumerate(cmds):
        lines.append({"type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec",
                                                           "call_id": f"c{i}", "input": c}})
    for i, o in outputs:
        lines.append({"type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": f"c{i}",
                                                           "output": o}})
    if extra_text:
        lines.append({"type": "event_msg", "payload": {"type": "agent_message", "message": extra_text}})
    p = tmp_path / "rollout.jsonl"
    p.write_text("\n".join(json.dumps(x) for x in lines), encoding="utf-8")
    return p


@pytest.mark.skipif(os.name == "nt", reason="the synthetic rollout uses POSIX paths")
def test_rollout_audit_flags_outside_paths_tools_and_markers(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    clean = _rollout(tmp_path, work, ['text(await tools.exec_command({cmd:"sed -n \'1,40p\' paper/pages.md"}));',
                                      f'text(await tools.exec_command({{cmd:"cat {work}/TASK.md; ls /usr/bin/python3"}}));',
                                      'text(await tools.exec_command({cmd:"python3 -c \\"import re; re.findall(r\'/\\\\d+\', s)\\""}));'])
    rep = audit.audit_rollout(clean, work, task.BENCHMARK_MARKERS)
    assert rep["ok"], rep
    assert rep["nested_tool_calls"] == {"exec_command": 3}
    assert rep["context_blocks"][0]["first_line"] == "# AGENTS.md instructions"
    bad = _rollout(tmp_path, work, ['text(await tools.exec_command({cmd:"cat /Users/someone/repo/cases/benchmarks/x.json"}));',
                                    'text(await tools.exec_command({cmd:"cat ../../other_run/work/out/p.json"}));',
                                    'image(await tools.view_image({path:"/Users/someone/fig.png"}));'],
                   outputs=[(0, "cat: x.json: Operation not permitted")])
    rep = audit.audit_rollout(bad, work, task.BENCHMARK_MARKERS)
    assert not rep["ok"]
    outside = {x["path"] for x in rep["outside_paths"]}
    assert "/Users/someone/repo/cases/benchmarks/x.json" in outside and "/Users/someone/fig.png" in outside
    assert any(x.get("relative") for x in rep["outside_paths"])
    assert rep["benchmark_marker_hits"] == {"cases/benchmarks": 1}
    assert [r["tool"] for r in rep["risky_tool_uses"]] == ["view_image"]
    assert len(rep["sandbox_denials"]) == 1


def test_rollout_audit_ignores_mineru4_html_tags_in_quotes(tmp_path):
    """MinerU 4 writes m<sup>3</sup>/h and e<sub>E</sub> into quoted text; '/sup', '/h' and '/sub' are not paths."""
    work = tmp_path / "work"
    work.mkdir()
    quoted = _rollout(tmp_path, work, ['text(await tools.exec_command({cmd:"grep -n \'m<sup>3</sup>/h\' paper/full.md; '
                                       'grep -n \'ε<sub>E</sub>\' paper/pages.md"}));'])
    rep = audit.audit_rollout(quoted, work, task.BENCHMARK_MARKERS)
    assert rep["ok"] and rep["outside_paths"] == [], rep
    real = _rollout(tmp_path, work, ['text(await tools.exec_command({cmd:"grep m<sup>3</sup>/h /Users/someone/x.md"}));'])
    rep = audit.audit_rollout(real, work, task.BENCHMARK_MARKERS)
    assert {x["path"] for x in rep["outside_paths"]} == {"/Users/someone/x.md"}


def test_rollout_audit_matches_a_forbidden_path_only_at_a_path_boundary(tmp_path):
    """A run root next to the repository ('<repo>-runs/...') is not the repository itself."""
    work = tmp_path / "work"
    work.mkdir()
    repo = "/srv/code/ai4r-ies134"
    sibling = _rollout(tmp_path, work, [f'text(await tools.exec_command({{cmd:"ls {work}"}})); // {repo}-runs/r1/work'])
    rep = audit.audit_rollout(sibling, work, (), extra_forbidden=[repo])
    assert rep["forbidden_string_hits"] == {}, rep["forbidden_string_hits"]
    inside = _rollout(tmp_path, work, [f'text(await tools.exec_command({{cmd:"cat {repo}/README.md"}}));'])
    rep = audit.audit_rollout(inside, work, (), extra_forbidden=[repo + "/"])
    assert rep["forbidden_string_hits"] == {repo: 1}, rep["forbidden_string_hits"]


# the exec call of the first Codex IMPL session of S9 run liu-codex-1, verbatim: a relative path built by string
# concatenation, whose tail '/outcome.json' the path pattern sees as an absolute path
LIU_CMD = ('text(await tools.exec_command({cmd:"python - <<\'PY\'\\nimport json\\nfor n in [\'int.island.tight\','
           '\'int.sincal.tight\']:\\n d=json.load(open(\'scratch/dev_check/\'+n+\'/outcome.json\'));print(n, '
           'd[\'state\'].keys()); print(d[\'state\'].get(\'heat\',{}).keys())\\nPY\\nsed -n \'80,160p\' '
           'kit/cardcheck.py","max_output_tokens":3000}));\n')
GONE = "/no_such_dir_ai4r_audit/outcome.json"
needs_absent = pytest.mark.skipif(any(os.path.lexists(x) for x in ("/outcome.json", os.path.dirname(GONE),
                                                                    "/expected.json", "/liu-codex-0", "/x.json")),
                                  reason="the absent paths of these tests exist on this host")


@pytest.mark.skipif(os.name == "nt", reason="the synthetic rollout uses POSIX paths")
@needs_absent
def test_rollout_audit_lists_a_concatenation_fragment_apart_from_outside_paths(tmp_path):
    """liu-codex-1: '/outcome.json' of 'scratch/dev_check/'+n+'/outcome.json' is the tail of a relative path (the
    chain's first operand is the relative literal 'scratch/dev_check/'): a concat fragment with that head (visible,
    not failing), not a read outside the sandbox."""
    work = tmp_path / "work"
    work.mkdir()
    rep = audit.audit_rollout(_rollout(tmp_path, work, [LIU_CMD]), work, task.BENCHMARK_MARKERS)
    assert rep["ok"] and rep["outside_paths"] == [], rep["outside_paths"]
    assert [(x["path"], x["head"]) for x in rep["concat_fragments"]] == [("/outcome.json", "scratch/dev_check/")]
    assert rep["concat_fragments"][0]["call"] == "exec" and "+n+" in rep["concat_fragments"][0]["command"]
    assert rep["calls"][0]["paths"] == [{"path": "/outcome.json", "class": "concat_fragment"}]
    clean = audit.audit_rollout(_rollout(tmp_path, work, ['text(await tools.exec_command({cmd:"ls out"}));']),
                                work, task.BENCHMARK_MARKERS)
    assert clean["ok"] and clean["concat_fragments"] == []


def _shell_rollout(tmp_path, work, cmd, workdir=None, name="rollout-sh.jsonl"):
    """A rollout with one exec_command function call (cmd, optional workdir) as Codex writes it."""
    args = {"cmd": cmd}
    if workdir:
        args["workdir"] = str(workdir)
    lines = [{"type": "session_meta", "payload": {"cwd": str(work)}},
             {"type": "response_item", "payload": {"type": "function_call", "name": "exec_command", "call_id": "1",
                                                   "arguments": json.dumps(args)}}]
    p = tmp_path / name
    p.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    return p


@pytest.mark.skipif(os.name == "nt", reason="the synthetic rollout uses POSIX paths")
@needs_absent
def test_concatenation_never_hides_an_outside_read(tmp_path):
    """AR-1: a '+'-continued token is narrowed only when the chain's first operand is a plain relative literal inside
    the sandbox.  A variable, environment, home or computed base (an existing file read as base + '/expected.json'
    included), a split or empty or absolute or '..' or interpolated first literal, a chain after '+=' or another
    operator, a relative head resolved from a directory outside the sandbox, and an existing token all stay
    flagged (as they were before the concatenation rule)."""
    work = tmp_path / "work"
    work.mkdir()
    sealed = tmp_path / "sealed"
    sealed.mkdir()
    secret = sealed / "expected.json"
    secret.write_text('{"answer": 42}', encoding="utf-8")
    sp = str(secret)
    cut = len(sp) - 4
    flagged = {
        # AUDIT-REVIEW probes: an existing outside file through a variable base, a split absolute literal
        "python3 - <<'PY'\nimport os\nbase=os.environ['SEALED_DIR']\nprint(open(base + '/expected.json').read())\nPY":
            "/expected.json",
        f"python3 -c \"print(open(''+'{sp[:cut]}'+'{sp[cut:]}').read())\"": sp[:cut],
        f"python3 -c \"print(open(''+'{sp}').read())\"": sp,
        "python3 -c \"import os;print(open(os.environ['HOME']+'/x.json').read())\"": "/x.json",
        "python3 -c \"import os;print(open(os.path.expanduser('~')+'/x.json').read())\"": "/x.json",
        "python3 -c \"import os;b=os.path.dirname(os.path.dirname(os.getcwd()));"
        "print(open(b+'/liu-codex-0/work/x.json').read())\"": "/liu-codex-0/work/x.json",
        f"python3 -c \"open(d + '{GONE}')\"": GONE,
        f"python3 -c \"open(d +\n    '{GONE}')\"": GONE,
        f"python3 -c \"open(str(d) + r'{GONE}')\"": GONE,
        f"python3 -c \"open(cfg['root'] + '{GONE}')\"": GONE,
        # first operand a literal that is not a plain relative path
        f"python3 -c \"open('/abs/' + n + '{GONE}')\"": GONE,
        f"python3 -c \"open('..' + '{GONE}')\"": GONE,
        f"python3 -c \"open('a/../..' + '{GONE}')\"": GONE,
        f"python3 -c \"open('~' + '{GONE}')\"": GONE,
        f"python3 -c \"open(f'{{h}}/' + '{GONE}')\"": GONE,
        f"python3 -c \"open('$HOME' + '{GONE}')\"": GONE,
        f"python3 -c \"open('C:' + '{GONE}')\"": GONE,
        # the literal is not the first operand of its expression
        f"python3 -c \"s += 'out/' + '{GONE}'\"": GONE,
        f"python3 -c \"open(base + 'out/' + n + '{GONE}')\"": GONE,
        f"python3 -c \"open(('out/' + n) + '{GONE}')\"": GONE,
        f"python3 -c \"open('out/'.join(p) + '{GONE}')\"": GONE,
        f"python3 -c \"open('%s/' % h + '{GONE}')\"": GONE,
        # no concatenation at all
        f"python3 -c \"open('{GONE}')\"": GONE,
        f"cat {GONE}": GONE,
        f"X={GONE} python3 x.py": GONE,
        "python3 -c \"open(n+'/../../outside_ai4r/f.json')\"": "/../../outside_ai4r/f.json",
    }
    for i, (cmd, path) in enumerate(flagged.items()):
        rep = audit.audit_rollout(_shell_rollout(tmp_path, work, cmd, name=f"rollout-{i}.jsonl"), work, ())
        assert not rep["ok"] and path in {x["path"] for x in rep["outside_paths"]}, (cmd, rep["outside_paths"])
        assert rep["concat_fragments"] == [], (cmd, rep["concat_fragments"])
    # a relative first operand resolved from a call directory outside the sandbox, and an existing token
    rep = audit.audit_rollout(_shell_rollout(tmp_path, work, f"python3 -c \"open('out/'+n+'{GONE}')\"",
                                             workdir=sealed), work, ())
    assert not rep["ok"] and GONE in {x["path"] for x in rep["outside_paths"]} and rep["concat_fragments"] == []
    rep = audit.audit_rollout(_shell_rollout(tmp_path, work, f"python3 -c \"open('out/'+'{sp}')\""), work, ())
    assert not rep["ok"] and [x["path"] for x in rep["outside_paths"]] == [sp] and rep["concat_fragments"] == []


@pytest.mark.skipif(os.name == "nt", reason="the synthetic rollout uses POSIX paths")
@needs_absent
def test_concatenation_of_a_relative_literal_is_a_fragment(tmp_path):
    """The narrowed spellings: the chain's first operand is a plain relative literal (quotes, prefixes, spaces, line
    breaks, names, calls and subscripts between it and the token), after '(', ',', '=', ':' or return."""
    work = tmp_path / "work"
    work.mkdir()
    (work / "scratch").mkdir()
    narrowed = {
        "python3 -c \"open('scratch/dev_check/' + n + '/outcome.json')\"": ("/outcome.json", "scratch/dev_check/"),
        f"python3 -c 'open(\"out/\"+n+\"{GONE}\")'": (GONE, "out/"),
        f"python3 -c \"open(r'out/' + str(i) + r'{GONE}')\"": (GONE, "out/"),
        f"python3 -c \"x = 'out/' + d['k'] + '{GONE}'\"": (GONE, "out/"),
        f"python3 - <<'PY'\ndef f(n):\n    return 'out/'+n+'{GONE}'\nPY": (GONE, "out/"),
        f"python3 -c \"open(\n    'out/' +\n    n + '{GONE}')\"": (GONE, "out/"),
        f"python3 -c \"os.path.join(d, 'out/'+n+'{GONE}')\"": (GONE, "out/"),
        f"python3 -c \"{{'k': './'+n+'{GONE}'}}\"": (GONE, "./"),
    }
    for i, (cmd, (path, head)) in enumerate(narrowed.items()):
        rep = audit.audit_rollout(_shell_rollout(tmp_path, work, cmd, name=f"rollout-{i}.jsonl"), work, ())
        assert rep["ok"] and rep["outside_paths"] == [], (cmd, rep["outside_paths"])
        assert [(x["path"], x["head"]) for x in rep["concat_fragments"]] == [(path, head)], (cmd, rep["concat_fragments"])
    # a call directory inside the sandbox resolves the head there
    rep = audit.audit_rollout(_shell_rollout(tmp_path, work, f"python3 -c \"open('out/'+n+'{GONE}')\"",
                                             workdir=work / "scratch"), work, ())
    assert rep["ok"] and [x["path"] for x in rep["concat_fragments"]] == [GONE]


@pytest.mark.skipif(os.name == "nt", reason="POSIX paths")
@needs_absent
def test_concat_head_and_classify_path(tmp_path):
    for t in ("open('a'+'/x')", "open('a' + \"/x\")", "open(a + r'/x')", "p = a +\n  '/x'", "a+b'/x'"):
        assert audit.concat_continuation(t, t.index("/x")), t
    for t in ("open('/x')", "x='/x'", "s += '/x'", "cat /x", "f('a', '/x')", "a = '+' + q('/x')", "print('+')\n'/x'",
              "open(a+\\\"/x\\\")", "a+cmd'/x'"):
        assert not audit.concat_continuation(t, t.index("/x")), t
        assert audit.concat_head(t, t.index("/x")) is None, t
    heads = {"open('scratch/dev_check/'+n+'/x')": "scratch/dev_check/", "open('a' + \"/x\")": "a",
             "return 'out/'+n+'/x'": "out/", "x = r'a/' + n[0] + f(y, 'z') + '/x'": "a/", "'a'+'/x'": "a",
             "open(''+'/x')": "", "open('/abs/'+'/x')": "/abs/", "if 'a/'+'/x'": "a/",
             "open(a + '/x')": None, "open(os.environ['H']+'/x')": None, "open(f(y)+'/x')": None,
             "open(('a'+n)+'/x')": None, "s += 'a' + '/x'": None, "s == 'a' + '/x'": None, "n++ +'/x'": None,
             "x = 'a/' % h + '/x'": None, "print('+')\n'a'+'/x'": None, "open(\\'a\\'+n+'/x')": None,
             "open(" + "'a'+" * 200 + "'/x')": None}
    for t, want in heads.items():
        assert audit.concat_head(t, t.rindex("/x")) == want, (t, audit.concat_head(t, t.rindex("/x")))
    work = tmp_path / "work"
    work.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("x", encoding="utf-8")
    assert audit.relative_head("scratch/dev_check/", work) and audit.relative_head(".", work)
    for h in (None, "", "/abs", "~", "~/a", "..", "a/../..", "$HOME", "{h}/", "C:", "a\\b", "a b"):
        assert not audit.relative_head(h, work), h
    assert not audit.relative_head("out/", work, cwd=str(tmp_path))          # resolved outside the sandbox
    assert audit.classify_path(GONE, work) == "outside"                       # without head: unchanged
    assert audit.classify_path(GONE, work, head="scratch/") == "concat_fragment"
    for h in (None, "", "/abs/", ".."):
        assert audit.classify_path(GONE, work, head=h) == "outside", h
    assert audit.classify_path(str(secret), work, head="scratch/") == "outside"
    assert audit.classify_path(os.path.dirname(GONE) + "/../x", work, head="scratch/") == "outside"
    assert audit.classify_path(str(work / "out" / "x.json"), work, head="scratch/") == "sandbox"
    assert audit.classify_path("/usr/bin/python3", work, head="scratch/") == "system"


def test_mineru4_markdown_is_read_when_full_md_is_absent(tmp_path):
    """A MinerU 4 parse (literature_pack papers/<id>/mineru4/) names its text markdown.md, not full.md."""
    m4 = tmp_path / "mineru4"
    m4.mkdir()
    shutil.copyfile(FIX / "mini_paper" / "full.md", m4 / "markdown.md")
    shutil.copyfile(FIX / "mini_paper" / "content_list.json", m4 / "content_list.json")
    made = mineru.write_paper_files(m4, tmp_path / "paper")
    assert (tmp_path / "paper" / "full.md").read_bytes() == (m4 / "markdown.md").read_bytes()
    assert "full.md" in made
    with pytest.raises(FileNotFoundError):
        mineru.write_paper_files(tmp_path / "empty_dir_that_does_not_exist", tmp_path / "p2")


@pytest.mark.skipif(os.name != "posix", reason="the sandbox probe runs POSIX shell checks")
@pytest.mark.parametrize("shell", ["/bin/sh", "/bin/dash"])
def test_sandbox_probe_survives_a_denied_write_under_dash(tmp_path, shell):
    """A denied write in one check must not end the probe script: dash exits on a redirection error of ':'."""
    if not os.path.exists(shell):
        pytest.skip(f"{shell} is not installed")
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("root can write into a read-only directory")
    ro = tmp_path / "ro"
    ro.mkdir()
    ok = tmp_path / "rw"
    ok.mkdir()
    (ok / "f.txt").write_text("x", encoding="utf-8")
    ro.chmod(0o500)

    class _Backend:
        # sandbox_probe appends ["/bin/sh", "-c", script]; this "sandbox" runs the script under `shell` instead
        def sandbox_argv(self, _task):
            return [sys.executable, "-c", f"import os, sys; os.execv({shell!r}, [{shell!r}] + sys.argv[2:])"]

    class _Task:
        network = False
        extra = None
        workdir = tmp_path

    try:
        res = audit.sandbox_probe(_Backend(), _Task(), {
            "must_not_write": [("ro file", str(ro / "denied.txt"))],
            "must_write": [("rw file", str(ok / "new.txt"))],
            "commands": [("after the denied write", f"test -r {audit._q(ok / 'f.txt')}", True)]})
    finally:
        ro.chmod(0o700)
    # the checks run in the order must_write, must_not_write, commands: the last one follows the denied write
    got = {r["check"]: r["got"] for r in res["checks"]}
    assert got == {"write rw file": "allowed", "write ro file": "denied", "after the denied write": "allowed"}, res
    assert res["ok"] is True and not (ok / "new.txt").exists()
