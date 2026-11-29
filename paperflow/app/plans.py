"""Step lists of the interface's jobs.  Every step is one existing command-line step (kind cli: `python -m <module>`
in the repository checkout), a helper task (kind task: `python -m paperflow.app.tasks <name>`, also run from the
checkout) or a human decision (kind human: the worker runs the matching `paperflow.repro approve` once the reviewer has
decided on the interface).

Placeholders in argv are filled from the job context (job["ctx"]) when the step starts: {runs} (the reproduction
root), {run} (the run id), {out} (jobs/<id>/out), {paper_id}, {backend}, {model}, {effort}, {timeout}, {blind_dir},
{paper_params}, {figure_sheet}, {pdf}, {mineru_dir}, {round}.  An item {"opt": [...]} is used only when every
placeholder in it can be filled.

Job kinds
    extract   paper -> MinerU text -> parameter table (paperflow.read) -> chained build: the extraction's missing
              items block the build (they are listed on the "提取与缺项" page)
    repro     paper -> blind pack -> build -> probe -> method card -> card review (human) -> input ledger review
              (human) -> implementation -> freeze -> evaluate -> select -> reveal -> IES134 transfer -> export ->
              figures -> G4 decision (human) -> report -> download bundle
    rejudge   evaluate --trusted-only on a finished run (Windows: view and re-evaluate only)
"""
from __future__ import annotations

from typing import Mapping, Optional

from .jobqueue import new_step

MOCK_NOTE = ("模拟智能体（mock）：回放仓库里已登记的固定输出（S8 提取样例、金标准方法卡和代码），不调用任何模型、"
             "不产生费用。流程中的检查、评价、IES134 迁移和导出都是真实执行的；但这不是一次复现，结论不能当作复现结果。")
GOLDEN = {"liu2016_barry": "liu2016_barry_g2"}            # golden candidate fixture the mock agent replays
S8_FIXTURE = {"liu2016_barry": "paperflow/repro/tests/fixtures/inputs/liu2016/pilotH_r3.paper_params.json"}
OPEN_BENCH = ("barry_liu2016", "barry_solutil", "pandapipes", "synthetic", "wgu101")   # the leak gate's directories
LONG = 4 * 3600.0


def repro(*args, label: str, name: str, timeout: float = 1800.0, stop_if_blocked: bool = False,
          ok_codes=(0,), env_keys: bool = False, run_arg: bool = True) -> dict:
    """One `python -m paperflow.repro` step (with --root {runs} and, unless run_arg is false, --run {run})."""
    argv = list(args) + ["--root", "{runs}"] + (["--run", "{run}"] if run_arg else [])
    return new_step(name, label, "cli", {"module": "paperflow.repro", "argv": argv, "timeout": timeout,
                                          "stop_if_blocked": stop_if_blocked, "ok_codes": list(ok_codes),
                                          "env_keys": env_keys, "bench": True})


def task(name: str, label: str, tname: str, *args, timeout: float = 1800.0, env_keys: bool = False,
         skip_unless: Optional[str] = None) -> dict:
    spec = {"module": "paperflow.app.tasks", "argv": [tname] + list(args) + ["--out-json", "{out}/" + name + ".json"],
            "timeout": timeout, "env_keys": env_keys}
    if skip_unless:
        spec["skip_unless"] = skip_unless
    return new_step(name, label, "task", spec)


def human(name: str, label: str, what: str) -> dict:
    return new_step(name, label, "human", {"what": what})


def session(stage: str, label: str, name: str, mock: bool, round_k: Optional[int] = None) -> dict:
    args = ["session", "--stage", stage, "--backend", "{backend}", "--model", "{model}", "--timeout", "{timeout}"]
    if round_k is not None:
        args += ["--round", str(round_k)]
    if mock:
        args += ["--mock-script", "{out}/mock/" + name + ".json"]
    else:
        args += [{"opt": ["--effort", "{effort}"]}]
    return repro(*args, label=label, name=name, timeout=LONG, env_keys=True, ok_codes=(0,))


def paper_steps(registered: bool) -> list:
    return [task("stage_paper", "整理论文文件", "stage_paper", "--source", "{source}"),
            task("mineru", "MinerU 解析 PDF", "mineru", {"opt": ["--pdf", "{pdf}"]}, {"opt": ["--have", "{mineru_dir}"]},
                 "--dest", "{out}/mineru", {"opt": ["--cmd", "{mineru_cmd}"]}, timeout=LONG)] + \
        ([task("blindpack", "生成遮蔽包（盲复现输入）", "blindpack", "--paper", "{paper_id}", "--mineru-dir",
               "{mineru_dir}", "--dest", "{out}/blind")] if registered else [])


def extract_plan(params: Mapping) -> list:
    pid = params.get("paper_id")
    mock = params.get("backend") == "mock"
    steps = paper_steps(bool(pid))
    steps.append(task("read", "提取参数表（paperflow.read）", "read", "--mineru-dir", "{mineru_dir}",
                      "--root", "{read_runs}", "--backend", "{backend}", "--model", "{model}",
                      {"opt": ["--paper", "{paper_id}"]}, {"opt": ["--effort", "{effort}"]},
                      *(["--mock-fixture", S8_FIXTURE.get(pid, "")] if mock else []), timeout=LONG, env_keys=True))
    if pid:
        steps.append(task("chained", "按提取结果组装原算例（检查缺项）", "chained", "--paper", "{paper_id}",
                          "--paper-params", "{paper_params}", "--dest", "{out}/chained",
                          {"opt": ["--figure-sheet", "{figure_sheet}"]}))
    return steps


def repro_plan(params: Mapping) -> list:
    mock = params.get("backend") == "mock"
    steps = paper_steps(True)
    steps += [
        repro("build", "--paper", "{paper_id}", "--inputs", "gold", "--run-id", "{run}",
              {"opt": ["--paper-dir", "{blind_dir}"]}, label="建立运行目录（已登记输入）", name="build",
              stop_if_blocked=True, run_arg=False),
        repro("probe", "--backend", "{backend}", label="沙箱探测", name="probe", env_keys=True),
    ]
    if mock:
        steps.append(task("mock_card", "准备模拟智能体输出（方法卡）", "mock_card", "--run-dir", "{runs}/{run}",
                          "--paper", "{paper_id}", "--dest", "{out}/mock/card.json"))
    steps += [
        session("card", "智能体会话：方法卡", "card", mock),
        human("approve_card", "人工审核方法卡", "card"),
        human("approve_ledger", "人工审核输入账本（缺项与假设）", "ledger"),
    ]
    if mock:
        steps.append(task("mock_impl", "准备模拟智能体输出（代码）", "mock_impl", "--run-dir", "{runs}/{run}",
                          "--paper", "{paper_id}", "--dest", "{out}/mock/impl.json"))
    steps += [
        session("impl", "智能体会话：编写代码", "impl", mock),
        repro("freeze", label="冻结代码", name="freeze"),
        repro("evaluate", label="原算例评价", name="evaluate", timeout=LONG, ok_codes=(0,)),
        repro("select", label="选定版本", name="select"),
        repro("reveal", label="对照论文公开结果（揭示）", name="reveal", timeout=LONG),
        repro("transfer", label="IES134 迁移验证", name="transfer", timeout=LONG),
        repro("export", label="导出结果包", name="export"),
        task("plot", "按结果包作图", "plot", "--run-dir", "{runs}/{run}", "--paper", "{paper_id}",
             "--dest", "{out}/figures"),
        human("g4", "人工决定（G4：保留 / 搁置 / 否决）", "g4"),
        repro("report", label="生成报告", name="report"),
        task("bundle", "打包下载文件", "bundle", "--run-dir", "{runs}/{run}", "--job-out", "{out}",
             "--dest", "{out}/downloads"),
    ]
    return steps


def repair_steps(round_k: int, mock: bool) -> list:
    """A repair round after a selection that found no passing round: the agent sees the scrubbed feedback."""
    steps = []
    if mock:
        steps.append(task(f"mock_repair_r{round_k}", f"准备模拟智能体输出（修复第 {round_k} 轮）", "mock_impl",
                          "--run-dir", "{runs}/{run}", "--paper", "{paper_id}",
                          "--dest", "{out}/mock/" + f"repair_r{round_k}.json"))
    steps += [session("repair", f"智能体会话：修复第 {round_k} 轮", f"repair_r{round_k}", mock, round_k),
              repro("freeze", label=f"冻结代码（第 {round_k} 轮）", name=f"freeze_r{round_k}"),
              repro("evaluate", label=f"原算例评价（第 {round_k} 轮）", name=f"evaluate_r{round_k}", timeout=LONG),
              repro("select", label="重新选定版本", name=f"select_r{round_k}")]
    return steps


def card_repair_steps(round_k: int, mock: bool) -> list:
    steps = []
    if mock:
        steps.append(task(f"mock_card_r{round_k}", f"准备模拟智能体输出（方法卡修改第 {round_k} 轮）", "mock_card",
                          "--run-dir", "{runs}/{run}", "--paper", "{paper_id}",
                          "--dest", "{out}/mock/" + f"card_r{round_k}.json"))
    steps += [session("card", f"智能体会话：方法卡修改第 {round_k} 轮", f"card_r{round_k}", mock, round_k),
              human(f"approve_card_r{round_k}", f"人工审核方法卡（第 {round_k} 轮）", "card")]
    return steps


def rejudge_plan(params: Mapping) -> list:
    args = ["evaluate", "--trusted-only"] + (["--round", str(params["round"])] if params.get("round") is not None else [])
    return [repro(*args, label="复判已存的评价作业（不运行候选代码）", name="rejudge", timeout=LONG)]


PLANS = {"extract": extract_plan, "repro": repro_plan, "rejudge": rejudge_plan}


def plan_for(kind: str, params: Mapping) -> list:
    if kind not in PLANS:
        raise ValueError(f"unknown job kind {kind!r}")
    return PLANS[kind](params)
