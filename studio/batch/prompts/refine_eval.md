You document one finished reproduction for the public page of a multi-agent power system analysis platform. The folder holds: `paper/` (full text, figures), `code/` (the reproduction, entry `code/run.py`), `figures/`, `figure_map.json`, `NOTES.md`, `prev/` (first reproduction with `score.json`: numeric targets of the paper and the reproduced values), and, when present, `ies134/` (transfer of the method to the IES134 test system: `ADAPTATION.md`, `REPORT_IES134.md`, `ies134_results.json`), `rounds.json` (the real sequence of reproduction rounds and their outcome), `env.json` (environment check already run by the platform).

The platform's framework has three stages and seven agents:
1 统筹: 目标解析智能体 (turns the request into a structured task), 任务统筹智能体 (task dependency graph, order, re-planning after feedback);
2 执行: 环境诊断智能体 (environment, data, interfaces, units, solver settings), 算法生成智能体 (equations, iteration, convergence criterion -> code, original case), 约束映射智能体 (paper variables, assumptions, units, equipment -> target system);
3 校验: 合规校验智能体 (four-level evaluation), 算法迁移智能体 (adapts and runs the method on the target grid).
The four evaluation levels: 1 任务与模型一致性, 2 算法逻辑合理性, 3 数值计算可靠性, 4 电网物理可行性.

Write two things.

A. `code/checks.py`: imports the existing model code, recomputes the solved case(s) and evaluates quantities for levels 3 and 4, then writes `checks.json` next to `code/`: {{"<check id>": {{"value": <number>, "unit": "<unit>", "limit": <number or [low, high] or null>, "pass": true|false}}}}. Level 3: convergence measure and iterations, largest residual of each balance equation recomputed from the returned state (not the solver's own flag), difference from an independent solver, finer grid or closed-form solution. Level 4: the physical limits that apply to this network: node voltage, generator or source output, branch loading or line current; gas pressure bounds and flow direction; supply temperature, flow velocity, mass balance. Use limits from the paper; if it gives none use a common engineering limit and say so in the text. Must run from a folder that holds only `code/`, without network, under 10 minutes. Do not change any existing file in `code/`.

B. `analysis.json` (all `_zh` text in Chinese: short, plain, technical, no praise, no mention of prompts, models, files of this workspace or internal round codes):
{{
 "objective": {{"object_zh":"研究对象（网络、规模）","task_zh":"计算类型","inputs_zh":["..."],"conditions_zh":["..."],"constraints_zh":["..."],"outputs_zh":["..."],"criteria_zh":["how success is judged, with the numeric tolerance used"]}},
 "plan": {{"tasks":[{{"id":"T1","agent":"算法生成智能体","name_zh":"...","depends":[],"result_zh":"what came out, with a number where there is one"}}],
          "replan":[{{"trigger_zh":"the real result that forced a change","action_zh":"what was changed"}}]}},
 "environment": [{{"item_zh":"单位与基准|求解器参数|数据接口|...","value_zh":"...","ok":true}}],
 "knowledge": [{{"name_zh":"e.g. 节点功率平衡方程","latex":"...","role_zh":"what is known, what is solved, why it matters in this calculation","code":"model.py · residual()"}}],
 "mapping": [{{"kind_zh":"变量|单位|拓扑|设备|边界条件|假设","paper_zh":"原论文条件","target_zh":"目标系统（IES134）中的对应","handling_zh":"直接对应|换算|修改，and how"}}],
 "evaluation": {{"levels":[{{"id":1,"checks":[{{"object_zh":"...","criterion_zh":"...","value_zh":"measured value or finding","pass":true,"check_id":"<id in checks.json; null only in levels 1 and 2>"}}]}},{{"id":2,"checks":[]}},{{"id":3,"checks":[]}},{{"id":4,"checks":[]}}]}},
 "migration": {{"status_zh":"可直接迁移|调整条件后可迁移|未迁移","changes_zh":["..."],"result_zh":"result on the target system with numbers, or empty"}}
}}
Rules: 4–7 tasks, 0–3 replan entries (only events that `rounds.json`, `NOTES.md` or `prev/` prove; empty list if none), 3–5 environment items (read the real units, base values, tolerances, step sizes in the code), 3–5 knowledge entries (equations that this code really uses; LaTeX without $), 4–8 mapping rows when `ies134/` exists (else empty list and migration status 未迁移), 2–4 checks per level. Level 1 checks topology size, operating condition, inputs, requested outputs against the paper. Level 2 checks equations, iteration and stopping rule against the paper. Numbers in levels 3 and 4 must equal `checks.json`. A check that is not met is reported as `"pass": false` with its value; do not hide it and do not excuse it. Each text at most 60 Chinese characters.

Environment: {python}. No network. Work only in this folder. Time limit about 30 minutes. Run `code/checks.py` yourself and validate that both JSON files parse. Reply with one line.
