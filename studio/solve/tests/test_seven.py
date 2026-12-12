"""Offline contracts, control flow and replay for seven-agent jobs."""
import json
from pathlib import Path

import pytest

from studio.solve import contracts, host, runner, trace, turns
from studio.web import solveapi


def write(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding="utf-8")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def outputs():
    criterion = dict(id="C1", quantity_zh="残差", limit=1e-6, unit="p.u.", level=3)
    check = dict(object_zh="节点", criterion_zh="功率平衡", value_zh="满足", value=0, limit=1e-6, **{"pass": True})
    metric = dict(name_zh="电压", value=1, unit="p.u.")
    return dict(
        analyze=dict(title_zh="潮流", restated_zh="求电压", task_type="power_flow", data_available_zh="齐全",
                     system=dict(carriers=["electric"], network_zh="九节点", steady_or_dynamic="steady", time_scale_zh="", special_zh=""),
                     difficulties_zh=[], requirements_zh=[], success_criteria_zh=[], keywords_en=[], keywords_zh=[],
                     related_fields_en=[], user_wants_new_method=False, clarifications_zh=[],
                     scope_check=dict(network_computation=True, well_posed=True, reason_zh=""),
                     objective=dict(object_zh="电网", task_zh="潮流", inputs_zh=[], missing_zh=[], conditions_zh=[],
                                    constraints_zh=[], outputs_zh=["电压"], criteria=[criterion])),
        plan=dict(complexity="低", tasks=[dict(id="T1", agent="环境诊断智能体", step="environment", name_zh="诊断", depends=[], tools_zh=[])],
                  search=dict(terms_zh=[], terms_en=[], scope_zh="本地"),
                  knowledge=[dict(name_zh="节点", reason_zh="约束", detail="公式")], risks_zh=[]),
        environment=dict(items=[dict(item_zh="软件", value_zh="可用", ok=True, advice_zh="")], ok=True),
        retrieve=dict(coverage="not_found", coverage_zh="无", searched_keywords=[], candidates=[],
                      need_online=True, need_online_zh="未覆盖", fulltext_wanted=[]),
        online=dict(queries=[], candidates=[], fulltext_wanted=[]),
        synthesize=dict(answer_type="new_method", summary_zh="牛顿法", ranking=[],
                        plan=dict(title_zh="牛顿法", steps_zh=[], inputs_needed_zh=[], expected_zh="", baseline_zh="", risks_zh=[],
                                  verification_sim=dict(system_zh="", method_zh="", baseline_zh="", scenarios_zh=[], criteria_zh=[], effort_zh="")),
                        combination=dict(needed=False, name_zh="", components=[], rationale_zh="", new_risks_zh=[], verification_zh=""),
                        transfer_notes_zh=[], next_actions=[], confidence="medium", limitations_zh=[]),
        mapping=dict(knowledge=[], variables=[], rows=[], assumed=[]),
        build=dict(method_zh="牛顿法", refs=[], equations=[], iteration_zh=[], convergence_zh="残差", files=[],
                   benchmark=dict(name_zh="九节点", source_zh="标准", checks=[
                       dict(quantity_zh="电压", reference=1, value=1, unit="p.u.", tol=1e-6, **{"pass": True})])),
        migrate=dict(changes_zh=[], results=[dict(metric, id="V")], figures=[dict(file=f"{k}.png", caption_zh="电压") for k in (1, 2)],
                     converged=True, iterations=3, residual=0),
        verify={"levels": [dict(id=i, checks=[check.copy(), check.copy()]) for i in range(1, 5)],
                "pass": True, "fix": [], "conclusion_zh": "结论"},
        replan=dict(trigger_zh="残差", action_zh="重算", rerun=["migrate", "build"]),
        report=dict(title_zh="潮流", summary_zh="电压", key_results=[metric], limits_zh=[]),
        followup=dict(summary_zh="追问", actions=[], results=[], figures=[], candidates=[], selected=None,
                      next_steps_zh=[], limits_zh=[], fulltext_wanted=[]))


class Run:
    cfg = {"solve": {"mode": "local"}}
    sid = "seven1"

    def __init__(self, root):
        self.root = root
        self.d = root / "solve" / self.sid
        self.out = self.d / "out"
        self.calls = []
        self.actions = []
        self.fail = self.bad = 0
        self.tamper = self.mismatch = self.diverged = self.refused = False
        self.crash = None
        write(root / "solver/library/methods.jsonl", {"key": "K1"})

    def host(self, job, action):
        self.actions.append(action)
        if action == "probe":
            return dict(os="test", cpu_threads=2, python="3", packages={}, sparse={}, case9={}, attachments=[])
        return dict(ok=not self.mismatch, max_rel_diff=1 if self.mismatch else 0, wall_s=1)

    def agent(self, job, step, **kw):
        name = kw["logname"]
        self.calls.append((step, kw))
        assert "{PYTHON}" not in kw["prompt"]
        if name == self.crash:
            raise runner.StepError("interrupted")
        data = outputs()["replan" if kw["outrel"].startswith("out/plan_r") else step]
        w = self.out / "work"
        if step == "plan" and self.bad:
            self.bad -= 1
            data["tasks"][0]["agent"] = "unknown"
        if step == "environment":
            assert read(self.out / "env_probe.json")["cpu_threads"] == 2
        if step == "synthesize":
            write(self.out / "solution.md", "建议")
        if step == "mapping":
            write(w / "case/net.json", {"source": "standard test system", "V": 1})
        if step == "build":
            write(w / "code/run_benchmark.py", "# benchmark")
            write(w / "benchmark.json", {"V": 1})
        if step == "migrate":
            write(w / "code/run_case.py", "# run")
            write(w / "results.json", {"V": 1})
            data["converged"] = not self.diverged
            for i in (1, 2):
                write(w / f"figures/{i}.png", name)
        if step == "verify":
            assert (self.out / "rerun.json").exists()
            write(w / "verify/test.py", "# independent")
            if self.fail:
                self.fail -= 1
                data["levels"][2]["checks"][0]["pass"] = False
                data["pass"] = True
            if self.refused:
                data["pass"] = False
            if self.tamper:
                write(w / "results.json", {"V": 2})
        if step == "followup":
            write((self.d / kw["outrel"]).with_suffix(".md"), "回答")
        if step == "report":
            write(self.out / "report.md", "报告")
        write(self.d / kw["outrel"], data)
        return {"wall_s": 2, "tokens": 3}

    def start(self, **opts):
        runner.create(self.root, self.sid, "电网潮流计算", [], opts, self.cfg)
        return self.resume()

    def resume(self, step=None):
        runner.run(self.root, self.sid, self.cfg, step)
        return runner.load(self.root, self.sid)

    def events(self):
        return trace.build(self.root, self.sid, "demo")["events"]


@pytest.fixture
def run(tmp_path, monkeypatch):
    r = Run(tmp_path)
    monkeypatch.setattr(runner, "run_agent", r.agent)
    monkeypatch.setattr(runner, "host_run", r.host)
    return r


def test_full(run):
    j = run.start()
    assert j["state"] == "done" and j["depth"] == "full"
    assert [s["name"] for s in j["steps"]] == "intake analyze plan environment retrieve online fulltext synthesize mapping build migrate verify report".split()
    assert [s["stage"] for s in j["steps"]] == ["统筹"] * 3 + ["执行"] * 7 + ["校验"] * 3
    owners = "目标解析 任务统筹 环境诊断 算法生成 算法生成 任务统筹 算法生成 约束映射 算法生成 算法迁移 合规校验 任务统筹"
    assert [s["agent"] for s in j["steps"]] == [None] + [a + "智能体" for a in owners.split()]
    assert [(s, kw["agent"]) for s, kw in run.calls] == [(s["name"], s["agent"]) for s in j["steps"] if s["name"] in runner.OUTPUTS]
    assert run.actions == ["probe", "rerun"]
    v = solveapi.view(run, run.sid)
    assert all(v[k] for k in ("plan", "environment", "mapping", "algorithm", "migration", "evaluation", "record", "report", "report_md"))
    assert v["evaluation"]["pass"] and v["problem_card"]["objective"]["criteria"][0]["limit"] == 1e-6
    assert j["evaluation"] == {"pass": True, "levels": [[2, 2]] * 4}
    rec = read(run.out / "record.json")
    assert len(rec["code"]) == 2 and len(rec["inputs"][0]["sha256"]) == 64
    assert rec["environment"]["cpu_threads"] == 2 and rec["key_results"][0]["value"] == 1
    events = run.events()
    assert [(e["step"], e["stage"]) for e in events if e["kind"] == "phase"] == [(s["name"], s["stage"]) for s in j["steps"]]
    assert [e["kind"] for e in events if e["kind"] != "phase"] == (
        "user card objective plan env ranking ranking answer mapping algorithm migration figure figure rerun evaluation record report").split()
    assert next(e["file"] for e in events if e["kind"] == "figure") == "work/figures/1.png"


@pytest.mark.parametrize("bad", [1, 2])
def test_validation_and_advise(run, bad):
    run.bad = bad
    j = run.start(depth="advise")
    assert len(j["steps"]) == 8 and j["steps"][-1]["name"] == "synthesize"
    assert "tasks[0].agent" in run.calls[2][1]["prompt"]
    assert j["steps"][2]["tokens"] == 6
    assert (run.out / "plan.json").exists() is (bad == 1) and (run.d / "logs/plan/rejected.json").exists()
    assert j["state"] == ("done" if bad == 1 else "error")
    assert "evaluation" not in j and "rerun" not in run.actions


@pytest.mark.parametrize("reason", ["repair", "exhaust", "tamper", "mismatch", "diverged", "refused"])
def test_loop(run, reason):
    run.fail = {"repair": 1, "exhaust": 3}.get(reason, 0)
    run.tamper = reason == "tamper"
    run.mismatch = reason == "mismatch"
    run.diverged = reason == "diverged"
    run.refused = reason == "refused"
    j = run.start()
    passed = reason == "repair"
    assert j["state"] == "done" and j["evaluation"]["pass"] is passed
    assert len(j["loops"]) == (1 if passed else 2)
    assert j["loops"][-1]["pass"] is passed
    assert run.actions == ["probe"] + ["rerun"] * (1 + len(j["loops"]))
    for loop in j["loops"]:
        k = loop["n"]
        assert loop["rerun"] == ["build", "migrate"]
        for step in ("plan", "build", "migrate", "verify"):
            assert (run.d / f"logs/{step}_r{k}").is_dir()
        assert not read(run.out / f"evaluation_r{k-1}.json")["pass"]
    assert read(run.out / "work/results.json") == {"V": 1}
    assert read(run.out / "evaluation.json")["protected_ok"] is not run.tamper
    assert j["steps"][11]["tokens"] == 3 * (1 + len(j["loops"]))
    events = run.events()
    first = next(e["file"] for e in events if e["kind"] == "figure")
    assert first == "rounds/r0/figures/1.png" and (run.out / first).read_text() == "migrate"
    kinds = [e["kind"] for e in events if e["kind"] in ("rerun", "evaluation", "replan")]
    assert kinds == ["rerun", "evaluation"] + ["replan", "rerun", "evaluation"] * len(j["loops"])


def test_resume_round(run):
    run.fail, run.crash = 1, "build_r1"
    j = run.start()
    assert j["state"] == "error" and j["error"]["step"] == "build"
    run.crash = None
    j = run.resume("build")
    assert j["evaluation"]["pass"] and len(j["loops"]) == 1
    assert [kw["logname"] for _, kw in run.calls][-4:] == ["build_r1", "migrate_r1", "verify_r1", "report"]


def test_old_job_and_followup(run):
    j = runner.create(run.root, run.sid, "电网潮流", [], {}, run.cfg)
    j.pop("depth")
    j.pop("loops")
    j["steps"] = [dict(name="synthesize", label="旧步骤", agent="求解智能体", state="pending")]
    runner.save(run.root, j)
    assert solveapi.view(run, run.sid)["steps"] == j["steps"]
    assert run.resume()["state"] == "done"
    for mode, agent in (("ask", contracts.PLAN), ("compute", contracts.GENERATE), ("explore", contracts.GENERATE)):
        n = turns.add_turn(run.root, run.sid, "计算", [], mode)
        assert turns.run_turn(run.root, run.sid, n, run.cfg) == 0
        assert run.calls[-1][1]["agent"] == agent
    assert runner.load(run.root, run.sid)["steps"][0]["agent"] == "求解智能体"
    assert next(e for e in run.events() if e["kind"] == "answer")["agent"] == contracts.GENERATE


def test_relabel(tmp_path):
    path = tmp_path / "solver/cases/demo.json"
    write(path, {"events": [dict(kind="phase", agent="总控智能体", text="问题分析"),
                            dict(kind="say", agent="知识智能体", text="知识智能体 原文"),
                            dict(kind="run", agent="文献智能体", code="print('原文')"),
                            dict(kind="upload_req", agent="总控智能体"),
                            dict(kind="review", agent="审查智能体（数值）")]})
    raw = path.read_bytes()
    assert trace.relabel(tmp_path, "all") == 1
    assert trace.relabel(tmp_path, "demo") == 0
    assert path.with_suffix(".bak_agents").read_bytes() == raw
    ev = read(path)["events"]
    assert [e["agent"] for e in ev] == [contracts.TARGET, contracts.GENERATE, contracts.GENERATE, contracts.PLAN, "合规校验智能体（数值）"]
    assert ev[0]["stage"] == "统筹" and ev[1]["text"] == "知识智能体 原文" and ev[2]["code"] == "print('原文')"


def test_comparison_and_clean_copy(tmp_path, monkeypatch):
    assert host.compare({"x": [1, 2]}, {"x": [1, 2.000001]}) < 1e-6
    assert host.compare({"x": [1, 2]}, {"x": [1]}) is None
    assert host.compare({"x": [0]}, {"x": [1e-9]}) > 1e-6
    assert host.compare({"x": [1e-13]}, {"x": [3e-13]}) < 1e-6     # both at machine zero
    assert host.compare({"x": 1, "wall_time_s": 0.2}, {"x": 1, "wall_time_s": 0.4}) == 0     # a run time is no result
    assert host.compare({"x": 1, "time_s": 0.2}, {"x": 1, "time_s": 0.4}) > 0.1              # a simulated instant is
    assert host.compare({"wall_time_s": 0.2}, {"wall_time_s": 0.2}) is None
    for k in ("pipe_wall_temperature_C", "settling_time_mean_s", "transport_delay_avg_s", "unit_runtime_h"):
        assert host.compare({"x": 1, k: 2.0}, {"x": 1, k: 1.0}) > 0.1, k                                     # results, not clocks
    assert host.compare({"x": 1, "unified_median_s": 0.2}, {"x": 1, "unified_median_s": 0.4}) == 0
    for k in ("water_velocity_mean_m_s", "mean_flow_kg_s", "time_s", "delay_max_s"):         # physical quantities stay compared
        assert host.compare({"x": 1, k: 0.2}, {"x": 1, k: 0.4}) > 0.1
    assert list(host.clocks({"a": [{"wall_time_s": 1}], "m": {"unified_median_s": 2, "v_m_s": 3}})) == ["a/0/wall_time_s", "m/unified_median_s"]
    monkeypatch.chdir(tmp_path)
    write(Path("out/work/results.json"), {"v": [1]})
    write(Path("out/work/figures/old.png"), "old")
    write(Path("out/work/code/run_case.py"), "pass")

    def fake(cmd, cwd, **kw):
        w = Path(cwd) / "out/work"
        assert not (w / "figures").exists() and not (w / "results.json").exists()
        write(w / "results.json", {"v": [2]})
    monkeypatch.setattr(host.subprocess, "run", fake)
    assert not host.rerun()["ok"]
    assert read(Path("out/work/results.json"))["v"] == [1]


def test_host_failure(monkeypatch, tmp_path):
    runner.create(tmp_path, "demo", "计算", [], {}, Run.cfg)
    job = runner.SolveJob(tmp_path, "demo", Run.cfg)

    def fail(*args, **kwargs):
        raise OSError("unavailable")

    monkeypatch.setattr(runner.subprocess, "run", fail)
    assert not runner.host_run(job, "rerun")["ok"]
    with pytest.raises(runner.StepError):
        runner.host_run(job, "probe")


def test_credential_scrub(run, monkeypatch):
    secret = "example_key_012345678901234"
    monkeypatch.setenv(runner.jobrunner.AGENT_KEY_ENV, secret)
    original = run.agent

    def echo(job, step, **kw):
        result = original(job, step, **kw)
        if step == "report":
            write(run.out / "report.md", secret)
            job.log(secret)
        return result

    monkeypatch.setattr(runner, "run_agent", echo)
    assert run.start()["state"] == "done"
    assert all(secret.encode() not in p.read_bytes() for p in run.d.rglob("*") if p.is_file())


@pytest.mark.parametrize("bad", ["level", "number", "boolean", "unnamed", "outside", "unmeasured"])
def test_invalid_checks(bad, tmp_path):
    data = outputs()["verify"]
    if bad == "level":
        data["levels"][1]["id"] = 1
    elif bad == "number":
        data["levels"][1]["checks"][0]["value"] = True
    elif bad == "unnamed":
        data["levels"][0]["checks"][0]["object_zh"] = " "
    elif bad == "outside":
        data["levels"][3]["checks"][0]["value"] = 1
    elif bad == "unmeasured":
        for c in data["levels"][2]["checks"]:
            c["value"] = None
    else:
        data["levels"][1]["checks"][0]["pass"] = "false"
    with pytest.raises(ValueError):
        contracts.validate("verify", data, tmp_path)


def test_gate_before_checkpoint(run, monkeypatch):
    """An interruption while the branch decision is written repeats the step on resume; it never skips the decision."""
    real, state = runner.record_route, {"down": True}

    def record(job, stage, rec):
        if state["down"]:
            raise runner.StepError("interrupted")
        return real(job, stage, rec)

    monkeypatch.setattr(runner, "record_route", record)
    j = run.start()
    assert j["state"] == "error" and next(s for s in j["steps"] if s["name"] == "analyze")["state"] != "done"
    state["down"] = False
    j = run.resume("analyze")
    assert j["state"] == "done" and "after_analyze" in j["route"]


def test_replay_is_projected(run):
    """The replay holds the contract fields only, without credentials, account paths or markup from the model."""
    original = run.agent

    def noisy(job, step, **kw):
        result = original(job, step, **kw)
        path = run.d / kw["outrel"]
        data = read(path)
        data["internal"] = "x"
        if step == "build":
            data["equations"] = [dict(name_zh="功率", latex="P=V^2", code="a.py", mathml="<math onclick=alert(1)>")]
            data["method_zh"] = "读取 /home/someone/job 与 api_key=abcdefgh12345"
        write(path, data)
        return result

    runner.run_agent = noisy          # restored by the fixture's monkeypatch
    assert run.start()["state"] == "done"
    ev = next(e for e in run.events() if e["kind"] == "algorithm")["data"]
    assert "internal" not in ev and ev["method_zh"] == "读取 ~/job 与 ***"
    assert "onclick" not in json.dumps(ev["equations"])


def test_public_drops_empty_entries():
    data = dict(outputs()["migrate"], results=[None, "x", dict(id="V", name_zh="电压", value=1, unit="p.u.")])
    assert len(contracts.public(data, "migrate")["results"]) == 1


def test_case_needs_every_value(tmp_path):
    import json
    import pytest
    from studio.solve import contracts
    f = tmp_path / "case.json"
    good = [{"source": "given by the user", "items": [{"name": "line 1", "value": 3.0, "max": None}]}]
    f.write_text(json.dumps(good), encoding="utf-8")
    contracts.validate_case(tmp_path)
    good[0]["items"].append({"name": "gas_density", "value": None, "unit": "kg/m3"})
    f.write_text(json.dumps(good), encoding="utf-8")
    with pytest.raises(ValueError, match="gas_density"):
        contracts.validate_case(tmp_path)
    good[0]["items"][-1]["value"] = " "
    f.write_text(json.dumps(good), encoding="utf-8")
    with pytest.raises(ValueError, match="gas_density"):
        contracts.validate_case(tmp_path)
    for ok in ({"limits": {"max": {"value": None, "unit": "MW"}}}, {"items": [{"name": "line_1_max", "value": None}]}, {"items": [{"name": "功率上限", "value": None}]}):
        assert contracts.open_values([ok]) == []
    assert contracts.open_values([{"gas": {"minor_loss": {"value": None}}}]) == ["minor_loss"]
    f.unlink()
    (tmp_path / "gas.csv").write_text("source,name,value\nengineering assumption,density,\n", encoding="utf-8")
    with pytest.raises(ValueError, match="density"):
        contracts.validate_case(tmp_path)


def test_operating_violation_is_a_finding():
    import pytest
    from studio.solve import contracts
    def lv(i, **k):
        c = {"object_zh": "最低电压", "criterion_zh": "不低于 0.94 pu", "value_zh": "0.926 pu", "value": 0.926, "limit": [0.94, 1.06], "pass": False}
        return [{"id": i, "checks": [dict(c, **k)]}]
    contracts.evidence(lv(4, finding=True))
    assert contracts.settled(lv(4, finding=True)[0]["checks"][0]) and not contracts.settled(lv(4)[0]["checks"][0])
    for bad in (lv(3, finding=True), lv(4, finding=True, value=0.95), lv(4, finding=True, value=None), lv(4, finding=True, limit=None), lv(4, finding="true")):
        with pytest.raises(ValueError):
            contracts.evidence(bad)
    data = {"levels": lv(4, finding=True), "pass": True, "fix": [], "conclusion_zh": "", "protected_ok": True, "rerun_ok": True}
    assert contracts.public(data, "verify")["levels"][0]["checks"][0]["finding"] is True


def test_unitless_notes_are_not_shown():
    from studio.solve import contracts
    f = lambda t: contracts.public_fields(t, str)
    assert f("缺项数上限为0（量纲1）；残差3.2e-13（1）") == "缺项数上限为0；残差3.2e-13"
    assert f("见式（1）与工况（1）") == "见式（1）与工况（1）"
    assert f("主模型为86个未知量（1），合计23次牛顿更新（1）") == "主模型为86个未知量，合计23次牛顿更新"
    assert f("Python 3.11.17；版本标识的量纲为 1。") == "Python 3.11.17。"
    assert f("范围为49.770982644881～49.92308 Hz，残差 4.440892098500626e-16") == "范围为49.771～49.92308 Hz，残差 4.44089e-16"
    assert f("DOI 10.1016/j.ijepes.2022.108493，版本 3.11.17") == "DOI 10.1016/j.ijepes.2022.108493，版本 3.11.17"


def test_one_sided_limit():
    from studio.solve import contracts
    assert contracts.limit([60, None]) and contracts.limit([None, 2]) and not contracts.limit([None, None]) and not contracts.limit([2, 1])
    c = lambda v, m: contracts.outside({"value": v, "limit": m})
    assert c(59, [60, None]) and not c(68, [60, None]) and c(3, [None, 2]) and not c(1, [None, 2])


def test_readable_keeps_identifiers_and_meaning():
    r = contracts.readable
    for same in ("10.1061/(asce)wr.1943-5452.0001118", "0.8、1.0、1.2 三个负荷倍率的量纲均为 1，并同时乘各负荷",
                 "总成本 1,050.1234567 元", "年费用 1234567.1234567 元", "最低电压 0.94999998 pu，低于 0.95 pu"):
        assert r(same) == same
    assert r("偏差 -3.123456789 kW") == "偏差 -3.12346 kW"
    assert r("Python 3.11.17；版本标识的量纲为 1。") == "Python 3.11.17。"


def test_replay_names_no_account():
    from studio.web import common
    t = common.public_paths({"c": ["mkdir -p /home/user/ai4r-solve/jobs/s12ab/out && cd /home/user/ai4r-solve/jobs/s12ab && /home/user/env/bin/python x.py",
                                   "https://a.org/home/page", 3]})
    assert t == {"c": ["mkdir -p out && cd . && ~/env/bin/python x.py", "https://a.org/home/page", 3]}
    w = "<persisted-output>\nOutput too large (40KB). Full output saved to: /home/user/.claude/projects/-home-user-x/a.txt\n\nPreview (first 2KB):\nrow 1\nrow 2\n...\n</persisted-output>"
    assert common.public_paths(w) == "row 1\nrow 2"
    assert common.public_paths("sed -n 1p /home/user/.claude/projects/-home-user-x/ab-1/tool-results/a.txt") == "sed -n 1p tool-results/a.txt"


def test_formulas_of_a_report_become_mathml():
    pytest.importorskip("latex2mathml")
    from studio.solve import mathml
    t = mathml.table("\\[\nP = \\frac{a}{b}\n\\] and \\(x_1\\), `\\(code\\)`, costs $5 and $6, $$y^2$$", None)
    assert set(t) == {"P = \\frac{a}{b}", "x_1", "y^2"}
    assert all(v.startswith("<math") and "<script" not in v for v in t.values())
    assert not mathml.table("\\(\\href{javascript:alert(1)}{x}\\)")
    assert mathml.BAD.search("<marquee>") and mathml.BAD.search("<meta>")
