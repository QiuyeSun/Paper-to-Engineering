"""Paper-to-Engineering MCP server (official Python SDK, FastMCP), stdio or streamable HTTP.

    python studio/mcp/p2e_mcp.py [--transport stdio|http] [--host 127.0.0.1] [--port 8765]
                                  [--variant contract|plain|direct] [--raw-access] [--data-root PATH]
                                  [--method-packages PATH]
    p2e-mcp [same options]        (installed distribution, see tools/build_mcp_bundle.py)

variant 'contract' (default): every tool answers with the domain envelope (studio/mcp/envelope.py).
variant 'plain': the same data exposed as raw functions (studio/mcp/plain.py), for comparison experiments only.
variant 'direct': a well-documented direct wrapper with the same capabilities as the contract variant (run_method,
run_class_baseline, verifier, applicability lookup, docs, raw data) but no organisation of checks (E7, Pro C3).
All tools are read-only with respect to the data root and the method packages (no network); run_class_baseline and
run_method execute registered code in a subprocess on a temp copy that is deleted afterwards, and check before/after
fingerprints of the data root.  HTTP binds 127.0.0.1 unless told otherwise.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Annotated, Any, Optional

from pydantic import Field

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from . import __version__, envelope as _env, applicability as _ap

RO = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

INSTRUCTIONS = (
    "Paper-to-Engineering 平台能力（论文方法库、类别基准、IES134 电-气-热-冷综合能源算例与计算引擎）。"
    "每个工具返回统一信封：result（结果）、units（每个数值字段的单位）、provenance（来源文件与 sha256、论文 DOI、引擎版本）、"
    "evidence（复现与 IES134 迁移记录）、applicability（三项分别记录：execution_eligibility 执行资格、"
    "model_applicability 模型适用性、comparative_performance 比较性能；applicability.status 只表示模型适用性）、"
    "verification（本次实际运行的独立核验，含数值与容差；passed 为 null 表示未核验；verdict 为 pass / fail / 未核验；"
    "conclusion 给出这些数值能否作为结论及标注）。"
    "使用规则：先 search_methods 并给出问题描述（problem_class、mode、carriers、network）；"
    "模型不适用的方法不要用于计算；执行资格未通过的方法没有可调用实现；不及基准不等于不适用；"
    "IES134 记录中的 not_applicable 先推出原因（method_scope.not_applicable_cause），只有方法假设不符才判模型不适用。"
    "status 为 refused 时看 applicability.refusal_kind：coverage 是登记或覆盖范围的限制，不等于模型不适用。"
    "要用某篇论文的方法计算，调用 run_method（结果的 identity 证明由该方法包生成，不会回退到参考引擎）；"
    "要类别基准的结果，调用 run_class_baseline。引用数值时带上 units 中的单位和 provenance 中的来源；"
    "结论规则看 verification.conclusion：verdict=pass 可作结论（已独立核验）；verdict=未核验 可作为结论返回，但必须标注"
    "“未独立核验”并写明原因（verification.not_verified 与各项 note_zh），不要因此拒绝；verdict=fail、conclusion.allowed=false"
    "（未收敛、身份或数据保护检查失败等）或 status 为 refused/error 的数值不能作为结论。契约全文见资源 p2e://contract。"
)

Carriers = Annotated[Optional[list[str]], Field(description="能流子集：electric, gas, heat, cold")]
ProblemClass = Annotated[Optional[str], Field(
    description="问题类别：power_flow | mef_steady | mef_dynamic | gas_net | heat_net | probabilistic | other，"
                "或类别基准编号如 gas_net.dynamic、power_flow.islanded")]
Mode = Annotated[Optional[str], Field(description="steady | dynamic | quasi_dynamic")]
Network = Annotated[Optional[str], Field(description="目标网络：ies134 或 other")]
Use = Annotated[str, Field(description="compute＝用于计算或迁移（严格判定）；reference＝只查阅引用")]


def _contract_tools(mcp: FastMCP) -> None:
    from . import exec_tools as XT
    from . import tools as T

    @mcp.tool(annotations=RO)
    def search_methods(query: Annotated[str, Field(description="中英文关键词或问题描述")],
                       problem_class: ProblemClass = None, mode: Mode = None, carriers: Carriers = None,
                       network: Network = None, intended_use: Use = "compute",
                       top_k: Annotated[int, Field(ge=1, le=50)] = 8, include_literature: bool = False,
                       include_not_applicable: bool = False) -> dict[str, Any]:
        """检索方法库（已尝试复现的论文，可选加入未复现文献题录）。给出问题描述时逐条判定适用性：
        不适用的方法移出排名并说明理由，其余按 适用 > 有条件适用、再按相关度排序。"""
        return T.search_methods(query, problem_class, mode, carriers, network, intended_use, top_k,
                                include_literature, include_not_applicable)

    @mcp.tool(annotations=RO)
    def get_method_card(key: Annotated[str, Field(description="8 位方法键，如 24K9YII4")],
                        problem_class: ProblemClass = None, mode: Mode = None, carriers: Carriers = None,
                        network: Network = None, intended_use: Use = "reference") -> dict[str, Any]:
        """方法档案：论文题录与 DOI、方法与模型、复现证据（得分、信息条件）、IES134 迁移记录（改动、各工况结果、对比基准），
        并对所述问题判定适用性；同时核对方法库记录与运行记录是否一致。"""
        return T.get_method_card(key, problem_class, mode, carriers, network, intended_use)

    @mcp.tool(annotations=RO)
    def check_applicability(key: str, problem_class: ProblemClass = None, mode: Mode = None,
                            carriers: Carriers = None, network: Network = None,
                            intended_use: Use = "compute") -> dict[str, Any]:
        """判定一个方法对所述问题是否适用（适用 / 有条件适用 / 不适用），理由逐条指明所依据的记录字段。"""
        return T.check_applicability(key, problem_class, mode, carriers, network, intended_use)

    @mcp.tool(annotations=RO)
    def list_problem_classes() -> dict[str, Any]:
        """问题类别、各类公认对比基准（牛顿法是否适合作基准）、基准包是否存在与是否通过验证、各类方法数。"""
        return T.list_problem_classes()

    @mcp.tool(annotations=RO)
    def get_class_baseline(problem_class: Annotated[str, Field(description="类别或类别基准编号，如 heat_net 或 heat_net.dynamic")]) -> dict[str, Any]:
        """某类问题的对比基准：基准方法、文献 DOI、基准包接口 run(scenario)/reference(scenario)、验证状态与适用场景。"""
        return T.get_class_baseline(problem_class)

    @mcp.tool(annotations=RO)
    def list_ies134_scenarios() -> dict[str, Any]:
        """IES134 标准十工况（良态、轻载、重载、初值扰动、病态）与七个类别基准场景（动态、概率、孤岛、负荷裕度、状态估计），
        以及自定义负荷系数的允许范围与理由。"""
        return T.list_ies134_scenarios()

    @mcp.tool(annotations=RO)
    def get_ies134_reference(scenario: Annotated[str, Field(description="稳态工况键，如 base、load_1.5、ill_topo")] = "base",
                             carrier: Annotated[str, Field(description="electric | electric_gen | gas | heat | cold | coupling | unit")] = "electric",
                             quantity: Annotated[Optional[str], Field(description="物理量，如 Vm、Va、P_gauge、f、m_kgs、Ts、Tr；不填返回全部")] = None,
                             element_ids: Annotated[Optional[list[str]], Field(description="元件编号，如 N62、G1、H104")] = None,
                             max_items: Annotated[int, Field(ge=1, le=2000)] = 300) -> dict[str, Any]:
        """IES134 参考解（iescore 牛顿法），每个物理量带单位与来源（solved/input/derived），并对该工况参考解做独立网络方程核验。"""
        return T.get_ies134_reference(scenario, carrier, quantity, element_ids, max_items)

    @mcp.tool(annotations=RO)
    def run_ies134_powerflow(condition: Annotated[str, Field(description="稳态工况键")] = "base",
                             load_factor: Annotated[Optional[float], Field(description="自定义全部负荷倍数（只在 0.5–2.0 内执行）；给出时忽略 condition")] = None,
                             safeguards: Annotated[bool, Field(description="热网、冷网启用松弛阶梯（会从引擎自身初值重启）")] = False,
                             include_state: Annotated[bool, Field(description="返回全部节点/管道状态量")] = False) -> dict[str, Any]:
        """用平台自带的 iescore 引擎计算 IES134 电-气-热-冷能流，并对结果做独立的网络方程核验和与存档参考解的比对。
        超出记录范围的请求（负荷倍数 <0.5 或 >2.0、动态/概率场景）拒绝执行并说明原因。"""
        return T.run_ies134_powerflow(condition, load_factor, safeguards, include_state)

    @mcp.tool(annotations=RO)
    def run_class_baseline(problem_class: Annotated[str, Field(description="类别基准编号（如 power_flow.distribution、gas_net.dynamic）或类别名（如 heat_net，配合 scenario 唯一确定）")],
                           scenario: Annotated[str, Field(description="基准包登记的场景：稳态工况键（base、load_1.2…）或共享场景（D1_gas_step、D2_heat_step、D3_coupled_step、P1_uncertain、L1_loadability、I1_islanded、S1_measure）")],
                           timeout_s: Annotated[float, Field(ge=5, le=1800, description="子进程超时（秒）")] = 300,
                           include_state: Annotated[bool, Field(description="稳态电网基准：返回全部节点电压")] = False) -> dict[str, Any]:
        """真正执行登记的类别基准包入口 baseline.run(scenario)：在临时目录的副本中以子进程运行（超时、日志、运行前后数据目录指纹比对），
        返回执行对象身份（包路径、sha256、版本）、输入、带单位的输出摘要，以及本次核验：按类别独立列写的检查（稳态潮流方程、
        孤岛下垂律与功率平衡、连续潮流各点潮流方程与鼻点、动态初/终态稳态方程与质量/能量守恒、概率矩与分位数一致性、
        状态估计目标函数与精确约束等，不调用基准包代码），没有独立核验手段的部分逐项标为未核验并说明原因
        （verdict=未核验 时数值可标注“未独立核验”后作为结论）。包不能运行时如实返回失败，不改用参考引擎。只在临时目录写文件，运行后删除。"""
        return XT.run_class_baseline(problem_class, scenario, timeout_s, include_state)

    @mcp.tool(annotations=RO)
    def run_method(method_key: Annotated[str, Field(description="已登记方法包的方法键：8HQM34H2（电力潮流）、5YKDTVBI（气网）、WWQCZZ8S（电-热多能流）")],
                   condition: Annotated[str, Field(description="IES134 稳态工况键（须在方法包 supported_conditions 内）")] = "base",
                   timeout_s: Annotated[float, Field(ge=5, le=1800, description="子进程超时（秒）")] = 120,
                   include_state: Annotated[bool, Field(description="返回全部状态量（各能流、带单位后缀的字段）")] = False) -> dict[str, Any]:
        """用指定论文的方法包（算法对象 method.json：来源、入口、输入输出与单位、模型假设、依赖、逐文件 sha256、IES134 迁移记录）计算 IES134 工况：
        在临时目录的包副本中以子进程运行入口，记录命令、文件哈希与输出；返回的 identity 证明结果由该方法包生成（论文求解器调用计数、
        实际导入模块的 sha256 与登记一致），并对同一工况跑独立核验器，按“论文方法计算 / 包内引擎计算”分列通过、失败与未核验。
        方法包不能运行时返回失败信封，不回退到参考引擎。"""
        return XT.run_method(method_key, condition, timeout_s, include_state)

    @mcp.tool(annotations=RO)
    def list_method_packages() -> dict[str, Any]:
        """已登记的可执行算法对象：逐篇论文方法包（run_method）与类别基准包（run_class_baseline），含支持的工况与场景。"""
        return XT.list_algorithm_objects()

    @mcp.tool(annotations=RO)
    def verify_ies134_solution(solution: Annotated[dict[str, dict[str, dict[str, float]]], Field(
            description="{能流: {带单位后缀的字段: {元件编号: 数值}}}。电：Vm_pu, Va_deg|Va_rad；气：P_gauge_kPa|P_gauge_MPa|"
                        "P_abs_kPa, f_m3h|f_m3s；热/冷：m_kgs|m_t_h, Ts_degC|Ts_K, Tr_degC|Tr_K, p_Pa（可选）")],
                               condition: str = "base") -> dict[str, Any]:
        """核验客户给出的 IES134 解是否满足网络方程（电网功率平衡、气网连续性与压降、热网冷网连续性、压降与温度混合），
        字段必须带单位后缀（不猜单位），返回每组方程的最大残差、容差与最大处元件。"""
        return T.verify_ies134_solution(solution, condition)


def _plain_tools(mcp: FastMCP) -> None:
    from . import plain as P

    @mcp.tool()
    def search_methods(query: str, top_k: int = 8) -> dict[str, Any]:
        """Search the method library (raw records)."""
        return P.search_methods(query, top_k)

    @mcp.tool()
    def get_method_card(key: str) -> dict[str, Any]:
        """Raw dossier text of a method."""
        return P.get_method_card(key)

    @mcp.tool()
    def get_ies134_reference(scenario: str = "base", carrier: str = "electric", quantity: Optional[str] = None,
                             element_ids: Optional[list[str]] = None) -> dict[str, Any]:
        """Raw IES134 reference values."""
        return P.get_ies134_reference(scenario, carrier, quantity, element_ids)

    @mcp.tool()
    def run_ies134_powerflow(condition: str = "base", load_factor: Optional[float] = None,
                             safeguards: bool = False) -> dict[str, Any]:
        """Run the IES134 engine and return its raw summary."""
        return P.run_ies134_powerflow(condition, load_factor, safeguards)

    @mcp.tool()
    def read_data_file(relpath: str, max_chars: int = 20000) -> dict[str, Any]:
        """Read a text file under the data root."""
        return P.read_data_file(relpath, max_chars)


def _raw_access_tools(mcp: FastMCP) -> None:
    """Documentation and raw-file tools.  Always part of the direct variant; added to the contract variant only with
    --raw-access (E7: both conditions then hold the same raw data and documentation)."""
    from . import plain as P

    @mcp.tool(annotations=RO)
    def read_docs(topic: Annotated[str, Field(description="index | units | suite | applicability_rules | verifier | "
                                                          "method_packages | class_baselines | rules")] = "index") -> dict[str, Any]:
        """平台文档（Markdown）：units＝各物理量与字段的单位及单位陷阱；suite＝IES134 标准工况定义、自定义负荷系数允许范围与理由、
        类别基准共享场景；applicability_rules＝执行资格/模型适用性/比较性能三项状态规则；verifier＝独立核验器的方程、模型假设与容差；
        method_packages＝逐篇论文方法包说明；class_baselines＝类别基准登记；rules＝使用规则。"""
        return P.read_docs(topic)

    @mcp.tool(annotations=RO)
    def read_data_file(relpath: Annotated[str, Field(description="数据根目录下的相对路径，如 kit/ies134/conditions/SUITE.md")],
                       max_chars: Annotated[int, Field(ge=100, le=200000)] = 20000) -> dict[str, Any]:
        """读取数据根目录（平台批处理数据镜像）下的一个文本文件的原文（只读）。"""
        return P.read_data_file(relpath, max_chars)


def _direct_tools(mcp: FastMCP) -> None:
    """Variant 'direct' (E7, Pro C3): a well-documented direct MCP wrapper with the same capabilities as the contract
    variant -- paper methods, class baselines, reference engine, verifier, applicability lookup, raw data, unit docs,
    retrieval candidates -- returned raw.  The server organises nothing: no envelope, no pre-call refusal, no
    automatic post-call verification or acceptance.  The client decides which checks to run (plain.py)."""
    from . import plain as P

    @mcp.tool(annotations=RO)
    def search_methods(query: Annotated[str, Field(description="中英文关键词或问题描述")],
                       top_k: Annotated[int, Field(ge=1, le=50)] = 8) -> dict[str, Any]:
        """检索方法库（已尝试复现的论文），BM25 加领域同义词排序，返回原始方法库记录（含 tier、mode、carriers、class、
        ies134 迁移记录字段）。不做适用性判定；需要判定时对候选调用 lookup_applicability。"""
        return P.search_methods(query, top_k)

    @mcp.tool(annotations=RO)
    def get_method_card(key: Annotated[str, Field(description="8 位方法键，如 24K9YII4")]) -> dict[str, Any]:
        """一篇论文方法的复现档案原文（平台撰写，含题录、DOI、方法、复现证据、IES134 迁移记录）。"""
        return P.get_method_card(key)

    @mcp.tool(annotations=RO)
    def lookup_applicability(key: Annotated[str, Field(description="8 位方法键")],
                             problem_class: ProblemClass = None, mode: Mode = None, carriers: Carriers = None,
                             network: Network = None, intended_use: Use = "compute") -> dict[str, Any]:
        """按平台规则（read_docs('applicability_rules')）查询一个方法对所述问题的三项状态：execution_eligibility（执行资格）、
        model_applicability（模型适用性）、comparative_performance（比较性能），以及 callable_for_compute 与理由；同时返回原始方法库记录。"""
        return P.lookup_applicability(key, problem_class, mode, carriers, network, intended_use)

    @mcp.tool(annotations=RO)
    def list_ies134_scenarios() -> dict[str, Any]:
        """IES134 标准十工况（suite.json 原始条目）与类别基准共享场景（动态、概率、孤岛、负荷裕度、状态估计）列表，
        以及文档记载的自定义负荷系数范围。"""
        return P.list_ies134_scenarios_raw()

    @mcp.tool(annotations=RO)
    def get_ies134_reference(scenario: Annotated[str, Field(description="稳态工况键，如 base、load_1.5、ill_topo")] = "base",
                             carrier: Annotated[str, Field(description="electric | electric_gen | gas | heat | cold | coupling | unit")] = "electric",
                             quantity: Annotated[Optional[str], Field(description="物理量，如 Vm、Va、P_gauge、f、m、m_kgs、Ts、Tr；不填返回全部")] = None,
                             element_ids: Annotated[Optional[list[str]], Field(description="元件编号，如 N62、G1、H104")] = None) -> dict[str, Any]:
        """IES134 稳态工况的 iescore 牛顿参考解原始数值 {物理量: {元件编号: 数值}}（results.csv）。单位见 read_docs('units')。"""
        return P.get_ies134_reference(scenario, carrier, quantity, element_ids)

    @mcp.tool(annotations=RO)
    def run_ies134_powerflow(condition: Annotated[str, Field(description="稳态工况键")] = "base",
                             load_factor: Annotated[Optional[float], Field(description="自定义全部负荷倍数；给出时忽略 condition")] = None,
                             safeguards: Annotated[bool, Field(description="热网、冷网启用松弛阶梯（会从引擎自身初值重启）")] = False,
                             include_state: Annotated[bool, Field(description="返回全部节点/管道状态量")] = False) -> dict[str, Any]:
        """用平台参考引擎 iescore 计算 IES134 电-气-热-冷能流，返回引擎原始摘要（收敛、迭代、ranges、slacks、losses、balances）。
        按请求直接计算，不检查负荷系数范围，不核验结果。"""
        return P.run_ies134_powerflow_direct(condition, load_factor, safeguards, include_state)

    @mcp.tool(annotations=RO)
    def list_method_packages() -> dict[str, Any]:
        """已登记的可执行算法对象：逐篇论文方法包（入口、论文、支持工况）与类别基准包（登记场景、validated）。"""
        return P.list_method_packages_raw()

    @mcp.tool(annotations=RO)
    def get_method_package(key: Annotated[str, Field(description="方法包的方法键：8HQM34H2、5YKDTVBI、WWQCZZ8S")]) -> dict[str, Any]:
        """一个逐篇论文方法包的完整算法对象登记 method.json：论文、来源类别、入口、输入输出与单位、模型假设、依赖、逐文件 sha256、
        IES134 迁移记录、execution.supported_conditions（迁移记录已验收的工况）与 verification_requirements（验收规则）。"""
        return P.get_method_package(key)

    @mcp.tool(annotations=RO)
    def get_class_baseline(problem_class: Annotated[str, Field(description="类别或类别基准编号，如 heat_net 或 heat_net.dynamic")]) -> dict[str, Any]:
        """类别基准登记原文（baselines.json）与基准包信息（登记场景、validated、README 节选）。"""
        return P.get_class_baseline_raw(problem_class)

    @mcp.tool(annotations=RO)
    def run_method(method_key: Annotated[str, Field(description="方法包的方法键：8HQM34H2（电力潮流）、5YKDTVBI（气网）、WWQCZZ8S（电-热多能流）")],
                   condition: Annotated[str, Field(description="IES134 稳态工况键（十个标准工况之一）")] = "base",
                   timeout_s: Annotated[float, Field(ge=5, le=1800, description="子进程超时（秒）")] = 120,
                   carrier: Annotated[Optional[str], Field(description="只返回该能流的结果行：electric | gas | heat | cold")] = None,
                   quantity: Annotated[Optional[str], Field(description="只返回该物理量的结果行，如 Vm、P_gauge、m_kgs")] = None,
                   max_rows: Annotated[int, Field(ge=1, le=5000)] = 400) -> dict[str, Any]:
        """在临时目录的包副本中运行指定论文方法包的入口，返回其原始输出：paper_method（论文求解器的收敛、迭代、调用次数）、trace、
        实际导入的模块及 sha256、结果长表 rows（每行 carrier、global_id、quantity、unit、value、source：source 标明由论文方法还是包内引擎计算）。
        不检查工况是否在迁移记录内，不核验结果；不回退到参考引擎。"""
        return P.run_method_raw(method_key, condition, timeout_s, carrier, quantity, max_rows)

    @mcp.tool(annotations=RO)
    def run_class_baseline(baseline_id: Annotated[str, Field(description="类别基准包编号，如 power_flow.distribution、gas_net.dynamic、other.stability")],
                           scenario: Annotated[str, Field(description="稳态工况键或共享场景（D1_gas_step、D2_heat_step、D3_coupled_step、P1_uncertain、L1_loadability、I1_islanded、S1_measure）")],
                           timeout_s: Annotated[float, Field(ge=5, le=1800, description="子进程超时（秒）")] = 300,
                           max_list: Annotated[int, Field(ge=2, le=2000, description="长数组只保留首尾各一半与长度")] = 20,
                           fields: Annotated[Optional[list[str]], Field(description="只返回 result.results 中的这些字段（配合较大的 max_list 读完整序列）")] = None,
                           with_checks: Annotated[bool, Field(description="另返回独立的类别核验项原始列表（不汇总判定）")] = False) -> dict[str, Any]:
        """在临时目录中运行类别基准包入口 baseline.run(scenario)，返回包的原始结果（长数组截断为首尾与长度；可用 fields 只取部分字段）。
        不检查登记场景，默认不核验结果；with_checks=true 时附上按类别独立列写的检查项（name、passed、value、tolerance、unit、required、note_zh）。"""
        return P.run_class_baseline_raw(baseline_id, scenario, timeout_s, max_list, fields, with_checks)

    @mcp.tool(annotations=RO)
    def verify_ies134_solution(solution: Annotated[dict[str, dict[str, dict[str, float]]], Field(
            description="{能流: {带单位后缀的字段: {元件编号: 数值}}}。电：Vm_pu, Va_deg|Va_rad；气：P_gauge_kPa|P_gauge_MPa|"
                        "P_abs_kPa, f_m3h|f_m3s；热/冷：m_kgs|m_t_h, Ts_degC|Ts_K, Tr_degC|Tr_K, p_Pa（可选）")],
                               condition: str = "base") -> dict[str, Any]:
        """独立网络方程核验器（不依赖 iescore）：按工况算例参数重新列写电网功率平衡、气网连续性与压降、热网冷网连续性、压降与温度混合，
        返回每组方程的原始检查项（name、passed、value 残差、tolerance、unit、worst 最大处元件）与单位换算记录、被拒字段。
        方程、假设与容差见 read_docs('verifier')。"""
        return P.verify_solution_raw(solution, condition)

    _raw_access_tools(mcp)


def _resources(mcp: FastMCP) -> None:
    from . import library as L, paths

    @mcp.resource("p2e://contract", mime_type="text/markdown")
    def contract() -> str:
        """统一信封与适用性规则（契约 p2e-domain-contract/1）。"""
        return "# p2e 领域契约\n\n```\n" + (_env.__doc__ or "") + "\n```\n\n## 适用性规则\n\n```\n" + (_ap.__doc__ or "") + "\n```\n"

    @mcp.resource("p2e://methods/{key}", mime_type="text/markdown")
    def method_dossier(key: str) -> str:
        """一篇论文方法的复现档案（平台撰写）。"""
        p = L.dossier_path(key)
        if not key.isalnum() or not p.is_file():
            return f"没有方法 {key} 的档案"
        return p.read_text(encoding="utf-8", errors="ignore")

    @mcp.resource("p2e://method-packages/{key}", mime_type="application/json")
    def method_package(key: str) -> str:
        """一个逐篇论文方法包的算法对象登记（method.json）。"""
        import json as _json
        from . import packages as PK
        m = PK.method_package(key)
        return _json.dumps(m, ensure_ascii=False, indent=1) if m else f"没有方法包 {key}"

    @mcp.resource("p2e://ies134/suite", mime_type="text/markdown")
    def ies134_suite() -> str:
        """IES134 标准工况集说明（工况定义、初值、牛顿法校核）。"""
        return (paths.kit_dir() / "conditions" / "SUITE.md").read_text(encoding="utf-8")


def _prompts(mcp: FastMCP) -> None:
    @mcp.prompt()
    def solve_flow_problem(question: str) -> str:
        """按平台规则回答一个电力潮流/综合能源能流工程问题。"""
        return (
            f"工程问题：{question}\n\n按以下步骤使用 p2e 工具：\n"
            "1. 判断问题类别（problem_class）、稳态/动态（mode）、涉及的能流（carriers）和目标网络（network）。\n"
            "2. search_methods 带上这些描述检索；只考虑 applicability 为“适用”或“有条件适用”的方法，并读出其理由。\n"
            "3. 对候选方法 get_method_card，核对复现证据、IES134 迁移改动和对比基准；类别不清时 get_class_baseline。\n"
            "4. 需要数值时，IES134 用 get_ies134_reference 或 run_ies134_powerflow；指定论文方法时用 run_method（核对 result.identity），"
            "类别基准用 run_class_baseline；自己算出的解用 verify_ies134_solution 核验。\n"
            "5. 回答中的每个数值都写单位和来源（provenance.sources 的文件与论文 DOI）；按 verification.conclusion 使用数值："
            "已独立核验的直接作结论；未独立核验的可作结论但须注明“未独立核验”及原因；核验未通过、conclusion.allowed 为 false "
            "或 status 为 refused/error 的数值不作为结论，如实说明。")


def make_server(variant: str = "contract", host: str = "127.0.0.1", port: int = 8765,
                raw_access: bool = False) -> FastMCP:
    """variant contract | plain | direct; raw_access adds read_docs / read_data_file to the contract variant."""
    from . import plain as P
    name = {"contract": "p2e", "plain": "p2e-plain", "direct": "p2e-direct"}.get(variant, "p2e")
    instr = {"contract": INSTRUCTIONS, "plain": "Paper-to-Engineering data (plain wrapper).", "direct": P.DIRECT_INSTRUCTIONS}.get(variant)
    mcp = FastMCP(name, instructions=instr, host=host, port=port, log_level="WARNING")
    mcp._mcp_server.version = __version__      # serverInfo.version = p2e-mcp, not the SDK version
    if variant == "contract":
        _contract_tools(mcp)
        _resources(mcp)
        _prompts(mcp)
        if raw_access:
            _raw_access_tools(mcp)
    elif variant == "direct":
        _direct_tools(mcp)
    elif variant == "plain":
        _plain_tools(mcp)
    else:
        raise SystemExit(f"unknown variant {variant!r}")
    return mcp


def _warn_missing_data() -> None:
    """One line on stderr (never on stdout: stdio transport) when the data root or the method packages are missing."""
    import sys
    from . import execution as X, paths
    root = paths.data_root()
    if not (root / "solver" / "library" / "methods.jsonl").is_file():
        print("p2e-mcp: 未找到数据根目录（solver/library/methods.jsonl 缺失）；用 --data-root 或 P2E_DATA_ROOT 指定",
              file=sys.stderr)
    if not X.method_packages_dir().is_dir():
        print("p2e-mcp: 未找到方法包目录；run_method 不可用（--method-packages 或 P2E_METHOD_PACKAGES）", file=sys.stderr)


def main(argv=None) -> None:
    import sys
    # no bytecode next to the IES134 kit / packages the server imports in-process (iescore): the data root must stay
    # byte-identical (execution guard: data_root_untouched)
    sys.dont_write_bytecode = True
    ap = argparse.ArgumentParser(description=f"Paper-to-Engineering MCP server {__version__}")
    ap.add_argument("--transport", choices=("stdio", "http", "streamable-http"), default=os.environ.get("P2E_MCP_TRANSPORT", "stdio"))
    ap.add_argument("--host", default=os.environ.get("P2E_MCP_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("P2E_MCP_PORT", "8765")))
    ap.add_argument("--variant", choices=("contract", "plain", "direct"), default="contract",
                    help="contract＝领域契约（默认）；plain＝最简原始封装（eval_contract 用）；direct＝能力相同、文档齐全的直接 MCP（E7 对照）")
    ap.add_argument("--raw-access", action="store_true", help="契约版另加 read_docs、read_data_file（E7 两组同等原始数据与文档）")
    ap.add_argument("--data-root", default=None,
                    help="数据根目录（默认 $P2E_DATA_ROOT，否则随包数据 data/；开发检出中为工作区的 batch_runs）")
    ap.add_argument("--method-packages", default=None,
                    help="方法包目录（默认 $P2E_METHOD_PACKAGES，否则随包 method_packages/）")
    ap.add_argument("--version", action="version", version=f"p2e-mcp {__version__}")
    a = ap.parse_args(argv)
    if a.data_root:
        os.environ["P2E_DATA_ROOT"] = str(Path(a.data_root).expanduser().resolve())
    if a.method_packages:
        os.environ["P2E_METHOD_PACKAGES"] = str(Path(a.method_packages).expanduser().resolve())
    _warn_missing_data()
    mcp = make_server(a.variant, a.host, a.port, raw_access=a.raw_access)
    if a.transport == "stdio":
        _preload_native_modules()
    mcp.run("stdio" if a.transport == "stdio" else "streamable-http")


def _preload_native_modules(force: bool = False) -> None:
    """Import the compiled modules the tools load lazily (numpy, scipy, the kit's iescore engine) before the stdio
    loop starts.  On Windows, loading an extension DLL (scipy's BLAS) in a tool's worker thread while another thread
    is blocked reading stdin hangs forever (2026-12-03 Windows 11 test: run_ies134_powerflow never returned)."""
    if os.name != "nt" and not force:
        return
    import importlib
    for name in ("numpy", "scipy", "scipy.linalg", "scipy.sparse", "scipy.sparse.linalg", "scipy.optimize"):
        try:
            importlib.import_module(name)
        except Exception:  # noqa: BLE001 -- optional ([exec] extra); the tool reports what is missing
            pass
    try:
        from . import class_checks, ies134  # noqa: F401
        ies134.engine()
    except Exception:  # noqa: BLE001 -- no kit / engine: the tools return their own error envelope
        pass


if __name__ == "__main__":
    main()
