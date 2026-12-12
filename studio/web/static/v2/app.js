/* Paper-to-Engineering v2 — single-page app (vanilla JS, no external dependencies). Served at /v2/; the v1 site at / is untouched. */
(function () {
  "use strict";

  // =========================================================================================
  // UI text. Every user-visible Chinese string that is not data lives here, so a later
  // language-polishing pass only needs to edit this block.
  // =========================================================================================
  const UI = {
    // shell
    connecting: "连接中…", serverDown: "服务器未连接", batchIdle: "批处理空闲",
    batchBusy: (n) => `批处理运行中 · <b>${n}</b> 个任务`,
    lastSync: (t, ok, host) => `最近同步 ${t}${ok ? "" : "（失败）"}${host ? " · 计算节点 " + host : ""}`,
    dataAt: (t) => `数据更新于 ${t}`,
    loadFail: "加载失败", loadFailHint: "请确认服务器正在运行，然后刷新页面。",
    notFoundPage: "页面不存在", backHome: "返回工作台",
    // pager
    prev: "上一页", next: "下一页", totalPapers: (n) => `共 ${n} 篇`, totalRows: (n) => `共 ${n} 条`,
    // common words
    dash: "—", none: "暂无",
    wos: "引用", wosAsOf: (d) => (d ? `Web of Science 核心合集被引次数，截至 ${d}` : "Web of Science 核心合集被引次数"),
    wosOther: (src, d) => `Web of Science 中未匹配到，此处为 ${src} 记录的被引次数${d ? `（截至 ${d}）` : ""}`,
    wosMissing: "暂无被引次数",
    score: "核验通过率", scoreTip: "核验通过率 = 落在允许差异内的检查量条数 / 检查量总条数（取最佳一轮）",
    capNote: "标定后可独立核对的目标不足 3 个，按规则记为部分复现",
    capRule: "若补充条件层有目标用于标定缺失参数，且剩余可独立核对的目标少于 3 个，即使达标比例不低于 60% 也只记为部分复现。",
    year: "年份", venue: "期刊", authorsTbd: "作者信息待补充",
    // scope note (dispatch papers and deferred papers are not shown)
    scopeNote: () => "统计范围：200 篇已开展复现的能流计算及相关分析论文（含未复现），每篇只计一次；“其他”类含状态估计、安全域等相关分析。",
    wosNote: (d, n) => `引用次数取自 Web of Science 核心合集（截至 ${d || "—"}）${n ? `；其中 ${n} 篇未在 Web of Science 中匹配，改用 OpenAlex 等来源，以浅色数字加 ◦ 标出，悬停可查看来源` : ""}。`,
    wosVisible: (n, d) => `${n}${d ? `（截至 ${d}）` : ""}`,
    dupTitle: "重复记录", dupText: "该条目与另一条记录是同一篇论文，统计时只计一次。",
    dupLink: "查看这篇论文", dispatchTitle: "不在本平台范围内", dispatchText: "该论文属于优化调度类，不属于能流计算，本平台不展示、不计数。",
    backLib: "返回论文库",

    // home
    heroTitle: "Paper-to-Engineering",
    heroSub: "大语言模型驱动的多智能体电力系统自主分析框架",
    heroLead: "描述一个电力工程问题，平台依据目标与约束从文献库中检索候选算法，展示各算法在原论文算例上的复现依据和迁移到工程模型库（IES134）后的同工况比较，给出推荐方案、选用依据与适用条件；也可上传一篇潮流计算论文，复现其主要结论。",
    composerPh: "请上传论文 PDF（可附算例数据、代码等），说明要复现的内容和扩展应用需求。",
    composerHint: "支持论文 PDF、Markdown / TeX / Word 与算例数据、代码或压缩包",
    sendKey: "发送",
    suggestTitle: "快捷提问", suggestNote: "点击填入输入框，可修改后发送",
    modeTabs: [["solve", "工程问题求解", "从工程问题出发检索、比较并推荐算法"], ["repro", "学术论文复现", "上传论文，复现其主要结论并迁移到工程模型库（IES134）"]],
    // [research object, problem line, folder under data/examples, its files, question]
    suggest: [
      ["孤岛微电网", "计及下垂控制特性的无平衡节点潮流计算", "microgrid", ["bus.csv", "line.csv", "dg_droop.csv", "limits.csv"], "研究对象：孤岛运行的 12.66 kV 交流微电网，38 个节点，5 台逆变型电源分别接在节点 34～38，按 P–f、Q–V 下垂特性分担功率，没有平衡节点。\n运行条件：有功、无功负荷分别按电压标幺值的 1.2 次方和 2 次方修正，有功负荷的频率系数取 1.0（标幺）；线路电抗随频率变化；额定频率 50 Hz。\n计算要求：以系统频率、节点电压和各电源出力为未知量，计算稳态潮流；另计算负荷为 0.8 倍和 1.2 倍的工况。\n输出结果：系统频率、节点电压、各电源有功与无功、网损，并校核功率平衡、频率与电压限值。"],
      ["综合能源系统", "电-气-热耦合的稳态多能流计算", "ies", ["bus.csv", "line.csv", "gas_node.csv", "gas_pipe.csv", "heat_node.csv", "heat_pipe.csv", "coupling.csv", "limits.csv"], "研究对象：园区电–气–热综合能源系统，包括 33 节点 12.66 kV 配电网、11 节点中压天然气网和 32 节点环状热网，经热电联产机组、燃气锅炉和电锅炉耦合。\n运行条件：配电网节点 1 为平衡节点，电压 1.0 p.u.；门站压力 0.40 MPa（表压），天然气低位热值 35.8 MJ/m³，温度 15 ℃；热源供水 70 ℃，热负荷出口 30 ℃，环境 10 ℃；热电联产机组平衡热网负荷与散热。\n计算要求：建立交流潮流、气网压降和热网水力–热力方程，联立求解稳态多能流，并比较统一求解与分解求解。\n输出结果：节点电压、节点气压、管道流量、供回水温度、耦合设备出力与耗气量，并校核各网络平衡残差和运行限值。"],
      ["天然气网络", "负荷波动下的管存与压力动态能流计算", "gas", ["node.csv", "pipe.csv", "supply.csv", "demand_profile_node16.csv"], "研究对象：20 节点高压输气网，24 根管段，节点 8 为定压气源，其余气源定流量；节点 16 接燃气电厂。\n运行条件：节点 16 用气量在第 2～3 h 升高 30%，保持 6 h 后恢复；气体视为等温，温度 288 K，压缩因子 0.9；初始状态为稳态。\n计算要求：计及管存，用瞬态方程计算 24 h 内的压力与流量变化，与逐时刻稳态计算比较，并检验时间步长和网格的影响。\n输出结果：节点 16 与末端压力、全网管存、气源流量随时间的变化，并校核质量守恒与最低压力限值（节点 16 不低于 50 bar）。"],
      ["热力网络", "流向变化的水力-热力能流计算", "heat", ["heat_node.csv", "heat_pipe.csv", "source_cases.csv"], "研究对象：32 节点环状热网，32 根管段，热源位于节点 1、31、32。\n运行条件：供水 70 ℃，热负荷出口 30 ℃，环境 10 ℃；工况 A 以节点 1 供热为主，工况 B 将出力转移至节点 31、32，节点 1 平衡其余负荷与散热。\n计算要求：联立求解水力与热力方程，管段流向由计算确定，比较两种工况下流向反转的管段。\n输出结果：管段流量与流向、节点供回水温度、沿程压降和散热损失，并校核节点质量平衡、环路压降和热量平衡。"],
    ],
    solveTitle: "方法检索与求解",
    solvePh: "请描述研究对象、运行条件和计算要求，可附算例数据或论文。",
    solveHint: "可附算例数据（csv / xlsx / mat / json）或相关论文",
    solveScope: [["auto", "自动", "本地方法库优先，找不到对口方法时联网检索"], ["local", "仅本地方法库", "只在已复现论文与本地文献库中检索"], ["online", "本地 + 联网", "无论本地结果如何都联网检索补充"], ["novel", "寻找新思路", "除已有方法外，组合或改进多篇论文的方法"]],
    kpiDisplay: "纳入统计", kpiRepro: "复现成功", kpiPartial: "部分复现", kpiFailed: "未复现", kpiIes: "完成工程迁移",
    unitPaper: "篇",
    casesTitle: "学术论文复现案例", casesSub: "隐去原文结果后独立复现，按论文数值逐项校核，复现图与论文原图逐张对照",
    caseOrig: "论文原图", caseRepro: "本平台复现", caseKey: "重点案例", caseMatch: (m) => `图形吻合度 ${m}/10`,
    caseMatchTip: "由评审 AI 逐张对照论文原图与复现图打分：10 = 曲线几乎重合，7–9 = 结果一致，仅有细微差别",
    caseTotal: (n) => `共 ${n} 个案例`, caseNone: "暂无可展示的案例",
    caseEmpty: "该类别暂无复现成功的论文",
    recentJobs: "最近任务", recentActs: "最新动态", all: "全部", toDashboard: "总览",
    noJobs: "还没有上传任务", noJobsHint: "将论文 PDF（及算例数据）拖入上方输入框即可开始。", noActs: "暂无动态",

    // dashboard
    dashTitle: "复现总览", dashLead: "已开展复现论文的结果汇总。",
    dKpiRate: "复现成功率", dKpiBlind: "隐去原文结果即通过", dKpiClaims: "原文结论得到验证（条）", dKpiIes: "开展方法迁移", dKpiTime: "AI 耗时",
    dRateSub: (p, n) => `含部分复现为 ${p}，共 ${n} 篇`,
    dBlindSub: (n) => (n ? `占复现成功的比例` : "尚无复现成功的论文"),
    dClaimsSub: (a, b, c) => `未得到验证 ${a} 条 · 与对比方法持平 ${b} 条；另有 ${c} 条未测量`,
    dByClass: "各类别复现结果", dByClassSub: "按分类统计，每篇论文只计一次，各类合计等于纳入统计总数",
    dLadder: "复现信息层级：首次通过核验的层级",
    dLadderSub: "每篇只记首次通过的层级",
    dLadderCum: "累计复现率",
    dScatter: "WoS 引用与核验通过率",
    dScatterX: (d) => `WoS 引用次数（对数坐标${d ? "，截至 " + d : ""}）`, dScatterY: "核验通过率（通过条数 / 总条数）",
    dScatterMissing: (n) => `${n} 篇未在 Web of Science 中匹配到，未绘入图中。`,
    dIes: "工程应用 / 方法迁移", dIesSub: "复现成功或部分复现的论文迁移到工程模型库的完成情况",
    dActs: "最新动态",
    lineRepro: "复现成功阈值 60%", linePartial: "部分复现阈值 30%",

    // library
    libTitle: "论文库", libLead: "已开展复现的能流计算及相关分析论文，按潮流类型分类。",
    repMore: (n) => `查看本类全部 ${n} 篇`,
    viewRep: "返回各类代表性论文", viewAll: "全部论文",
    repNote: "每类最多列出 12 篇：复现成功的论文优先，其中盲复现成功者靠前，再按 WoS 被引次数排序。",
    allClasses: "全部类别", allVerdicts: "全部结论", allCarriers: "全部能流", allYears: "全部年份",
    searchPh: "搜索标题、作者、方法或论文键…",
    sortBy: { cites: "按 WoS 引用", score: "按核验通过率", year: "按年份" },
    noMatch: "没有符合条件的论文", noMatchHint: "调整筛选条件或清空搜索。",
    pairsChip: (n) => `原图对照 ${n}`,
    classFallback: "",

    // paper page
    crumbsLib: "论文库",
    verdictLabel: "复现结论",
    facts: { tier: "复现层级", ok: "达标目标", rounds: "复现轮数", time: "AI 耗时" },
    methodTitle: "方法概述", methodProposed: "论文方法", methodCase: "原始算例", methodModel: "模型类型",
    methodEmpty: "方法摘要尚未生成",
    secFigs: "结果图对照", secTargets: "数值目标对比", secIes: "迁移结果", secClaims: "论文结论核验", secMore: "更多信息",
    subnav: { figs: "结果图", targets: "数值目标", ies: "IES134", claims: "结论核验", more: "过程与报告" },
    figSide: "左右对照", figStack: "上下对照",
    figFine: "每张原图对应一张复现图。子图划分、坐标与图例参照原图，曲线和柱形的数值均由所附代码求解得到，不采用原图的结果数据点。论文未给出的参数经标定，见仿真说明。",
    figOrig: "论文原图", figRepro: "本平台复现",
    figRelated: "相关图（与论文原图非同一幅）",
    figExtra: "复现补充图（无可直接对照的论文原图）", figNoteLab: "说明：",
    figOnlyRepro: "该论文尚未整理原图对照，以下仅列本平台复现的图。",
    noCharts: "原文以表格给出计算结果，没有结果图；逐项数值见下表。",
    figNone: "暂无图片", figNoneHint: "每轮复现会生成 2–4 张结果图。",
    figCite: (who, year, venue) => `论文原图来源：${who}${year ? "，" + year : ""}${venue ? "，" + venue : ""}。原图版权归原作者与出版方所有，仅用于本页对照。`,
    figRowOrig: "论文原图", figRowRepro: "本平台复现",
    targetsHidden: "数值目标是从论文中摘取的计算结果，盲复现时对智能体隐藏，仅用于评分。容差在研读论文时按数值来源设定（表格数值从严，读图数值放宽）；复现值落在“论文值 ± 容差”内即为容差内，容差下方的小字为换算后的等效值。",
    targetsCols: ["物理量", "工况", "论文值", "复现值", "相对误差", "容差", "状态"],
    targetsCount: (n, extra, tag) => `${n} 个评分目标${extra ? `（另有 ${extra} 个不计分）` : ""} · 取最好的一轮（${tag}）`,
    skipTip: "经独立核查，该目标不宜作为复现评分依据（例如只能从论文图中粗略读取），不计分。",
    figInput: "计算输入（取自论文）", figInputLead: "以下图形是从论文中提取、作为计算输入使用的数据，不属于复现结果。",
    unitless: "（无量纲）", unitCustom: "（论文自定义指标，无物理单位）", unitResid: "（论文残差，未归一化）", unitTest: "（构造解检验，无物理单位）", unitRatio: "（比值）",
    tolOr: "或",
    targetsEmpty: "暂无评分结果",
    targetsFoot: "判据：60% 及以上目标落在容差内为复现成功，30% 及以上为部分复现。补充条件层中用于标定缺失参数的目标标为“已标定”，不计入分母；若标定后可独立核对的目标不足 3 个，即使达标比例不低于 60% 也只记为部分复现。",
    sealed: "已封存", sealedTip: "论文值封存在服务器上，仅用于评分",
    calibrated: "已标定，不计分", calibratedTip: "补充条件层用该目标标定缺失参数，不计入评分",
    auditDrop: "核查剔除", auditDropTip: (r) => "独立核查：" + r,
    enTip: (q) => "论文原文中的物理量：" + q,
    // IES134 on the paper page
    iesHead: "迁移到 IES134：与牛顿–拉夫逊法同工况比较",
    iesFailedRepro: "仅对复现成功或部分复现的论文开展工程迁移。",
    iesNodes: "111 个电节点 · 100 个气节点 · 104 个热节点 · 9 个冷节点",
    iesNotRun: "未开展工程迁移", iesNotRunHint: "仅对复现成功或部分复现的论文开展工程迁移。",
    iesRunning: "工程迁移进行中", iesRunningHint: "正在将复现方法迁移到 IES134，并与该类问题的基准方法在相同工况下比较。",
    iesFailed: "工程迁移没有产出结果", iesFailedHint: "两次运行均未得到计算结果。",
    iesWaiting: "等待复现完成", iesWaitingHint: "复现成功或部分复现后自动迁移到 IES134。",
    iesSummary: "对比结论", iesCarriers: "参与能流",
    iesAdaptedNote: "方法假设与 IES134 不完全一致，结果基于修改后的算例；修改内容见过程记录中的迁移修改说明。",
    iesMethodAdaptedNote: "IES134 算例数据未作修改，方法用法作了适配；适配内容见过程记录中的迁移修改说明。",
    iesAdapted: "本结果基于修改后的 IES134",
    iesAdaptedLead: "该方法假设与 IES134 不一致，AI 对算例（或方法用法）作了修改，修改内容均有记录。以下结论仅适用于修改后的设置。",
    iesMethodAdapted: "本结果中方法的用法针对 IES134 做了调整",
    iesMethodAdaptedLead: "IES134 算例数据未作修改；该方法的部分假设与 IES134 不一致，已对其用法作出调整，调整内容均有记录。以下结论适用于调整后的用法。",
    iesNotRunPartial: "该论文暂未开展工程迁移。",
    iesChange: (i) => `修改 ${i}`, iesReason: "原因",
    iesNA: "方法不适用于 IES134",
    iesTopoChanged: "IES134 拓扑在对比中已修改，详见上方修改说明。",
    flowTitle: "潮流分布", flowCap: "原始 IES134 网络基态潮流分布（牛顿法参考解）",
    flowDev: (s) => `该论文方法在同一工况下与参考解的最大偏差：${s}。`,
    flowDevOrig: (s) => `该论文方法在原始 IES134 基态下与牛顿法参考解的最大偏差：${s}。`,
    flowDevAdapted: (sc, s) => `该论文方法在修改后的 IES134 算例上与牛顿法参考解的最大偏差：${s}。修改后的算例：${sc}。上图为原始网络，仅用于展示网络结构。`,
    flowDevOther: (n, s) => `已记录 ${n} 项偏差（物理量未标注）：最大 ${s}，详见复现报告。`,
    flowDevNone: "该论文方法在基态未给出可比解，无法计算偏差。",
    flowDevNa: "该论文方法在基态未记录与参考解的偏差。",
    flowTabs: { electric: "电网", gas: "气网", heat: "热网", cold: "冷网" },
    flowNodeQ: { electric: "电压幅值 (p.u.)", gas: "节点气压（表压，kPa）", heat: "供水温度 (°C)", cold: "供水温度 (°C)" },
    flowEdgeQ: { electric: "有功功率 (MW)", gas: "管道流量 (m³/h)", heat: "质量流量 (kg/s)", cold: "质量流量 (kg/s)" },
    flowLegendNode: "节点颜色", flowLegendEdge: { electric: "线宽 ∝ 支路有功功率绝对值（MW）", gas: "线宽 ∝ 管道流量（m³/h）", heat: "线宽 ∝ 管道质量流量（kg/s）", cold: "线宽 ∝ 管道质量流量（kg/s）" },
    flowSize: (n, e) => `${n} 个节点 · ${e} 条支路`,
    flowOff: "停运支路",
    flowLoading: "正在读取 IES134 网络…", flowLoadFail: "IES134 网络数据读取失败",
    topoTitle: "论文中的算例系统", topoLabel: "论文原图",
    convTitle: "收敛性对比",
    convLead: "同一工况、同一收敛容差下，三种方法的迭代次数、计算时间与精度。",
    convMethods: { proposed: "论文方法", baseline_paper: "论文中的对比方法", iescore_newton: "牛顿法（统一对照）" },
    convRows: { it: "迭代次数", time: "计算时间 (s)", err: "精度（与参考解的最大偏差）", conv: "是否收敛" },
    convTips: {
      it: "迭代次数按各方法定义计数：有的按能流分别计数（电、气、热），有的分外/内层循环；分开计数时逐项列出，不相加。",
      time: "各方法记录的计算时间，单位秒，在同一台计算机上运行。悬停数值可查看记录中的重复次数；计时范围（是否含建模、预处理）各论文不同，详见复现报告。",
      err: "与牛顿法参考解相比，各物理量的最大绝对偏差；牛顿法即参考解，偏差为 0。",
      conv: "按统一的收敛容差判断是否收敛。",
    },
    convResid: "残差随迭代变化", convResidY: "残差（对数坐标）", convResidX: "迭代次数",
    convNoMethod: "该方法在此工况无结果",
    robTitle: "鲁棒性测试（IES134 各工况）",
    robLead1: "标准工况集共 10 个工况：基态（正常工况）；轻载 ×0.5、×0.8 与重载 ×1.2、×1.5、×2.0；较差初值；病态工况（初值使雅可比奇异、拓扑参数导致雅可比病态、弱电网重载）。负荷缩放的具体对象见各行说明；部分论文仅包含基态、负荷 ×0.8 与 ×1.2 三个工况。",
    robSuite: "已按标准工况集重跑", robConcl: "鲁棒性结论：",
    robLead2: "初值 ×k：迭代初值按 ×k 扰动，检验偏离平启动时能否收敛。",
    robLead3: "表中列出各方法是否收敛、迭代次数与计算时间。",
    robCols: { cas: "工况", desc: "说明" },
    robOver2: "超出常规运行范围，仅供参考",
    conv: "收敛", notConv: "未收敛", notRun: "未运行", notApplicable: "不适用", noResult: "无结果", notImpl: "未实现",
    strengths: "优势", weaknesses: "不足",
    iesFigs: "IES134 仿真结果图",
    suiteLine: (l) => `标准工况集（10 种工况）结果：${l}`,
    // claims
    claimsLead: "检验论文所报告的比较性结论在本平台复现中是否同样成立。",
    claimsEmpty: "没有可核验的结论", claimsEmptyHint: "该论文未提取到“所提方法与对比方法”的比较性结论，或尚未完成评分。",
    claimPaper: "论文报告", claimOurs: "本平台复现", claimProp: "论文方法", claimBase: "对比方法",
    lowerBetter: "论文结论：论文方法数值更小", higherBetter: "论文结论：论文方法数值更大",
    claimsNote: "迭代次数、计算时间等指标的统计口径（外/内层迭代、收敛判据、硬件）可能与原文不同；方向不一致时，请结合复现报告中的口径说明判断。",
    ratio: (r) => `论文方法 / 对比方法 = ${r}`,
    // collapsed blocks
    moreProcess: "复现过程（轮次）", moreSupp: "补充数据线索", moreReports: "复现与工程应用报告", moreAudit: "校验项", moreFeas: "可行性评估",
    suppUploaded: (n, b) => `上传时附带补充材料 ${n} 个文件（${b}），已随论文提交给 AI。`,
    suppFoot: "线索由智能体整理并复核；链接仅检测可访问性，具体内容以原始来源为准。",
    suppNone: "没有补充数据线索。",

    // compare
    cmpTitle: "横向比较", cmpLead: "将每篇论文的复现结论、论文结论核验和在工程模型库（IES134）上的表现列入同一张表。点击列标题排序；悬停结论标记查看具体数字。",
    cmpCols: { paper: "论文", method: "方法", cls: "类别", verdict: "复现结论", score: "核验通过率", claims: "结论核验", ies: "IES134<br>与基准方法相比", appl: "适用性", speed: "相对牛顿法<br>速度" },
    effortTitle: "推理强度", effortDefault: "（默认，与论文库复现设置一致）",
    effort: [["low", "低", "速度快、成本低，适合结构简单的论文"], ["medium", "中", "速度与推理深度兼顾"], ["high", "高", "推理更充分，耗时更长"], ["xhigh", "超高", "适合推导复杂、条件较多的论文"], ["max", "极高", "最充分的推理，耗时最长"]],
    modelTitle: "技术引擎（底层模型）", modelOwnKey: "填写自己的 Key", modelPlatform: "本地部署", modelKeyOptPh: "本地部署：可留空使用部署方配置的接口，也可填写自己的 API Key", modelPlatformTip: "本地部署服务器可用", modelKeyPh: "粘贴该模型的 API Key", modelBasePh: "接口地址（Anthropic 兼容），例如 https://…", modelNamePh: "模型名称",
    modelKeyNote: "密钥只用于本次任务，保存在服务器内存中，不写入磁盘；服务器重启后需重新填写。同一厂商的各模型共用一个 Key。", modelRemember: "在本浏览器记住",
    modelKeyMissing: "请为所选模型填写 API Key", modelCustomMissing: "请填写自定义接口的地址和模型名称",
    keyUsed: (h) => `已使用你的 API Key（${h}）提交`,
    cmpFoot: "结论核验：✓ 得到验证 · ✗ 未得到验证 · = 持平 · ? 未测量。相对牛顿法速度 = 牛顿法计算时间 / 论文方法计算时间（基态，大于 1 表示更快）；任一方法在基态未收敛时不比较速度。",
    lbTitle: "IES134 方法对比汇总", lbSub: "按能流分组；同一方法可归入多个能流",
    lbMethods: (n) => `${n} 种方法`, adaptedShort: "修改后",
    cmpClaimsOk: (a, b) => `结论验证 ${a}/${b}`, cmpIesN: (n) => `IES134 ${n} 篇`,
    speedFaster: (x) => `速度为牛顿法的 ${x} 倍`, speedSlower: (x) => `用时为牛顿法的 ${x} 倍`,
    speedNoConv: "论文方法或牛顿法在基态未收敛，不比较速度",
    speedTip: (tp, tn) => `基态计算时间：论文方法 ${tp} s，牛顿法 ${tn} s`,

    // method page
    methodPageTitle: "评测规则",
    methodPageLead: "智能体分工、判断逻辑与校核环节，以及所有论文共用的评分规则和统计口径。工程模型库（IES134）的拓扑、工况与运行结果见“工程模型库”页。",
    frameworkPageTitle: "工程模型库",
    frameworkPageLead: "工程模型库是复现后方法迁移所用的工程系统与数据集。目前收录 IES134 电–气–热–冷综合能源系统：复现成功的方法迁移到这一系统上，与同类基准方法在相同工况下比较。",
    mFrame: "三阶段七智能体协同框架", mPipeline: "论文复现流程", mSolveFlow: "方法检索与求解流程", mRules: "规则",
    mScoring: "评分规则", mTaxonomy: "论文分类", mCounting: "统计口径", mFlow: "潮流计算的统一设置", mCite: "引用数据来源", mIes: "工程模型库（IES134）介绍", mAnti: "结果可信性保障",
    mIesLead: "IES134 是本项目采用的电–气–热–冷综合能源系统算例（134 个节点）。下图为论文中的系统结构图，悬停节点编号查看基态潮流参考解。",
    taxDef: {
      power_flow: "仅含电网的潮流计算方法，如牛顿–拉夫逊法改进、快速分解法、全纯嵌入法等。",
      mef_steady: "电、气、热（冷）耦合系统的稳态潮流计算，联合求解或分解迭代均归此类。",
      mef_dynamic: "考虑管道传输时延、气体管存或热惯性的多能流动态计算。",
      gas_net: "仅含天然气管网的潮流（稳态或动态）计算。",
      heat_net: "仅含热力（或冷）管网的水力–热力计算；冷网归入此类。",
      probabilistic: "考虑负荷或新能源不确定性的概率潮流、区间潮流（含概率多能流）。",
      other: "状态估计、稳定性分析等与能流相关的其他计算。",
      dispatch: "优化调度类论文不在本平台范围内，不展示、不计数。",
    },
  };

  // =========================================================================================
  // utilities
  // =========================================================================================
  const $ = (s, el) => (el || document).querySelector(s);
  const $$ = (s, el) => Array.from((el || document).querySelectorAll(s));
  const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ESC[c]);
  const view = $("#view");
  const state = {
    gen: 0, timers: [], pendingFile: null, overview: null, config: null,
    lib: { view: "rep", l1: "", leaf: "", verdict: "", carrier: "", year: "", q: "", sort: "cites", page: 1 },
    cmp: { key: "score", dir: -1, page: 1 }, lb: { e: 1, g: 1, h: 1 }, figMode: "side", flowTab: "electric",
  };

  const live = (g) => g === state.gen;  // is the page that started an async call still the current one?
  async function api(path, opts) {
    const r = await fetch(path, Object.assign({ headers: { Accept: "application/json", "X-AI4R": "1" }, cache: "no-store" }, opts || {}));
    let data = null;
    try { data = await r.json(); } catch (e) { data = null; }
    if (!r.ok) { const err = new Error((data && data.error) || `请求失败（${r.status}）`); err.status = r.status; throw err; }
    return data;
  }
  const isNum = (x) => typeof x === "number" && isFinite(x);
  function num(x, opts) {
    if (x == null || x === "" || typeof x === "object") return "—";
    if (typeof x !== "number") { const f = parseFloat(x); if (!isFinite(f)) return esc(x); x = f; }
    if (!isFinite(x)) return "—";
    const a = Math.abs(x);
    if (Number.isInteger(x) && a < 1e7) return x.toLocaleString("en-US");
    if (a !== 0 && (a < 1e-3 || a >= 1e7)) return x.toExponential(2).replace("e-", "e−");
    const p = (opts && opts.p) || 4;
    let s = Number(x.toPrecision(p)).toString();
    if (Math.abs(parseFloat(s)) >= 1000) s = parseFloat(s).toLocaleString("en-US");
    return s;
  }
  const pct = (x, d) => (isNum(x) ? (x * 100).toFixed(d == null ? 0 : d) + "%" : "—");
  const thousands = (x) => (isNum(x) ? Math.round(x).toLocaleString("en-US") : "—");
  function compact(x) {
    if (!isNum(x)) return "—";
    if (x >= 1e9) return (x / 1e9).toFixed(1) + "B";
    if (x >= 1e6) return (x / 1e6).toFixed(x >= 1e7 ? 0 : 1) + "M";
    if (x >= 1e3) return (x / 1e3).toFixed(x >= 1e4 ? 0 : 1) + "k";
    return String(Math.round(x));
  }
  // token counts in Chinese magnitude words: 约 12 亿 / 3,500 万
  function tokZh(x) {
    if (!isNum(x)) return "—";
    if (x >= 1e8) return `约 ${(x / 1e8).toFixed(x >= 1e9 ? 0 : 1)} 亿`;
    if (x >= 1e4) return `约 ${Math.round(x / 1e4).toLocaleString("en-US")} 万`;
    return String(Math.round(x));
  }
  function dur(s) {
    if (!isNum(s) || s <= 0) return "—";
    if (s < 90) return Math.round(s) + " 秒";
    if (s < 5400) return Math.round(s / 60) + " 分钟";
    return (s / 3600).toFixed(1) + " 小时";
  }
  function parseT(t) { const d = t ? new Date(t) : null; return d && !isNaN(d) ? d : null; }
  function rel(t) {
    const d = parseT(t); if (!d) return "—";
    const s = (Date.now() - d.getTime()) / 1000;
    if (s < 45) return "刚刚";
    if (s < 3600) return Math.round(s / 60) + " 分钟前";
    if (s < 86400) return Math.round(s / 3600) + " 小时前";
    if (s < 86400 * 30) return Math.round(s / 86400) + " 天前";
    return d.toLocaleDateString("zh-CN");
  }
  function hm(t) { const d = parseT(t); if (!d) return ""; const p = (n) => String(n).padStart(2, "0"); return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`; }
  function bytes(n) { if (!isNum(n)) return ""; if (n < 1024) return n + " B"; if (n < 1048576) return (n / 1024).toFixed(0) + " KB"; return (n / 1048576).toFixed(1) + " MB"; }
  // a prebuilt download package (paper reproduction / case materials): a plain same-origin link, hidden when none was built
  const pkgBtn = (pk, label, tip) => (pk && pk.url ? `<a class="btn sm pkg-btn" href="${esc(pk.url)}" download data-tip="${esc(tip)}">${icon("download", "sm")}<span>${esc(label)}${isNum(pk.bytes) && pk.bytes > 0 ? ` · ${esc(bytes(pk.bytes))}` : ""}</span></a>` : "");
  const PKG_TIP_PAPER = "平台复现实现（非作者源代码）：代码、运行入口、依赖、输入、假设、结果与核验报告";
  const PKG_TIP_CASE = "题目、回答、参考文献题录、图表与仿真代码";
  const fileUrl = (key, rel) => `/files/${encodeURIComponent(key)}/${String(rel).split("/").map(encodeURIComponent).join("/")}`;


  // =========================================================================================
  // icons (inline SVG, lucide-style strokes)
  // =========================================================================================
  const P = {
    clip: '<path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48"/>',
    up: '<path d="M12 19V5M5 12l7-7 7 7"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>',
    moon: '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',
    file: '<path d="M14.5 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7.5L14.5 2z"/><path d="M14 2v6h6"/>',
    fileText: '<path d="M14.5 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7.5L14.5 2z"/><path d="M14 2v6h6M16 13H8M16 17H8M10 9H8"/>',
    search: '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
    check: '<path d="M20 6 9 17l-5-5"/>',
    x: '<path d="M18 6 6 18M6 6l12 12"/>',
    alert: '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><path d="M12 9v4M12 17h.01"/>',
    clock: '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
    cpu: '<rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M15 2v2M15 20v2M2 15h2M2 9h2M20 15h2M20 9h2M9 2v2M9 20v2"/>',
    bolt: '<path d="M13 2 3 14h9l-1 8 10-12h-9l1-8z"/>',
    flame: '<path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.07-2.14-.22-4.05 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.15.43-2.29 1-3a2.5 2.5 0 0 0 2.5 2.5z"/>',
    drop: '<path d="M12 22a7 7 0 0 0 7-7c0-2-1-3.9-3-5.5s-3.5-4-4-6.5c-.5 2.5-2 4.9-4 6.5C6 11.1 5 13 5 15a7 7 0 0 0 7 7z"/>',
    snow: '<path d="M2 12h20M12 2v20M20 16l-4-4 4-4M4 8l4 4-4 4M16 4l-4 4-4-4M8 20l4-4 4 4"/>',
    ext: '<path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
    right: '<path d="M5 12h14M12 5l7 7-7 7"/>',
    chevR: '<path d="m9 18 6-6-6-6"/>', chevL: '<path d="m15 18-6-6 6-6"/>', chevD: '<path d="m6 9 6 6 6-6"/>',
    spark: '<path d="M12 3l1.9 5.8L20 11l-6.1 2.2L12 19l-1.9-5.8L4 11l6.1-2.2L12 3z"/><path d="M19 3v4M21 5h-4"/>',
    shield: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="m9 12 2 2 4-4"/>',
    lock: '<rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
    eyeOff: '<path d="M9.88 9.88a3 3 0 1 0 4.24 4.24M10.73 5.08A10.43 10.43 0 0 1 12 5c7 0 10 7 10 7a13.16 13.16 0 0 1-1.67 2.68M6.61 6.61A13.53 13.53 0 0 0 2 12s3 7 10 7a9.74 9.74 0 0 0 5.39-1.61M2 2l20 20"/>',
    refresh: '<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8M21 3v5h-5M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16M8 16H3v5"/>',
    book: '<path d="M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H20v20H6.5a2.5 2.5 0 0 1 0-5H20"/>',
    flask: '<path d="M9 3h6M10 3v6.5L4.5 19A2 2 0 0 0 6.2 22h11.6a2 2 0 0 0 1.7-3L14 9.5V3"/><path d="M7 16h10"/>',
    target: '<circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/>',
    compare: '<circle cx="18" cy="18" r="3"/><circle cx="6" cy="6" r="3"/><path d="M13 6h3a2 2 0 0 1 2 2v7M11 18H8a2 2 0 0 1-2-2V9"/>',
    grid: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/>',
    activity: '<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',
    image: '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.09-3.09a2 2 0 0 0-2.82 0L6 21"/>',
    user: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
    bot: '<rect x="3" y="8" width="18" height="12" rx="3"/><path d="M12 8V4M8 4h8"/><circle cx="9" cy="14" r="1.2"/><circle cx="15" cy="14" r="1.2"/>',
    info: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>',
    trend: '<path d="m22 7-8.5 8.5-5-5L2 17"/><path d="M16 7h6v6"/>',
    minus: '<path d="M5 12h14"/>',
    loader: '<path d="M21 12a9 9 0 1 1-6.22-8.56"/>',
    db: '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5M3 12c0 1.66 4 3 9 3s9-1.34 9-3"/>',
    award: '<circle cx="12" cy="8" r="6"/><path d="M15.48 12.89 17 22l-5-3-5 3 1.52-9.11"/>',
    layers: '<path d="m12 2 10 5-10 5L2 7l10-5z"/><path d="m2 17 10 5 10-5M2 12l10 5 10-5"/>',
    wrench: '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/>',
    net: '<circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><path d="m8.59 13.51 6.83 3.98M15.41 6.51l-6.82 3.98"/>',
    hash: '<path d="M4 9h16M4 15h16M10 3 8 21M16 3l-2 18"/>',
    cloud: '<path d="M4 14.9A7 7 0 1 1 15.7 8h1.8a4.5 4.5 0 0 1 2.5 8.2"/><path d="M12 12v9M8 16l4-4 4 4"/>',
    msg: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
    scale: '<path d="M12 3v18M7 21h10M3 7h18M6 7l-3 7a3 3 0 0 0 6 0L6 7zM18 7l-3 7a3 3 0 0 0 6 0l-3-7z"/>',
    play: '<path d="m6 3 14 9-14 9V3z"/>',
    pause: '<path d="M8 4v16M16 4v16"/>',
    download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5M12 15V3"/>',
    link: '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>',
    chart: '<path d="M3 3v18h18"/><path d="m7 15 4-4 3 3 5-6"/>',
    home: '<path d="m3 10 9-7 9 7v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><path d="M9 22V12h6v10"/>',
    box: '<path d="M21 8 12 3 3 8v8l9 5 9-5V8z"/><path d="m3 8 9 5 9-5M12 13v8"/>',
    plug: '<path d="M9 2v6M15 2v6M6 8h12v3a6 6 0 0 1-12 0V8zM12 17v5"/>',
    panel: '<rect x="3" y="4" width="18" height="16" rx="2.5"/><path d="M9 4v16"/>',
    term: '<rect x="3" y="4" width="18" height="16" rx="2.5"/><path d="m7 9 3 3-3 3M13 15h4"/>',
    copy: '<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    stop: '<rect x="7" y="7" width="10" height="10" rx="1.5" fill="currentColor" stroke="none"/>',
    edit: '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4z"/>',
    key: '<circle cx="7.5" cy="15.5" r="4.5"/><path d="m10.7 12.3 9.8-9.8M17 6l3 3M14.5 8.5l2 2"/>',
  };
  const icon = (n, c) => `<svg class="i ${c || ""}" viewBox="0 0 24 24" aria-hidden="true">${P[n] || ""}</svg>`;


  // =========================================================================================
  // vocabulary (labels for data values)
  // =========================================================================================
  const VERDICT = { reproduced: "复现成功", partial: "部分复现", failed: "未复现", skipped: "暂缓", running: "进行中", queued: "排队中", error: "处理中断" };
  const TIER = {
    A: { name: "隐去原文结果", long: "隐去原文结果，独立复现", desc: "原文结果被隐去，只凭方法、算例与输入数据独立复现", max: "≤ 2 轮", color: "var(--tierA)" },
    B: { name: "开放原文结果", long: "开放原文结果后通过", desc: "首次核验未通过时开放原文数值与逐项差异，用于定位建模错误", max: "≤ 2 轮", color: "var(--tierB)" },
    C: { name: "补充算例条件", long: "补充算例条件后通过", desc: "仍未通过时补充有来源的算例条件（最多标定两个未知量）后重新运行", max: "1 轮（视效果追加 1 轮）", color: "var(--tierC)" },
  };
  // IES134 verdicts are phrased as a comparison with the Newton–Raphson method
  const IESV = { advantage: "优于基准", parity: "与基准相当", mixed: "优劣互见", disadvantage: "不及基准", not_applicable: "不适用" };
  const IESKEYS = ["advantage", "parity", "mixed", "disadvantage", "not_applicable"];
  const IESTIP = {
    advantage: "在 IES134 上，计算时间或收敛性明显好于该类问题的基准方法（稳态问题为牛顿–拉夫逊法），且精度相当",
    parity: "在 IES134 上与该类问题的基准方法总体相当",
    mixed: "部分指标优于基准、部分指标不及基准（例如速度更快但精度较低，或部分工况不收敛）",
    disadvantage: "在 IES134 上整体不如该类问题的基准方法",
    not_applicable: "方法的假设与 IES134 不符，无法直接比较",
  };
  const APPL = { yes: "直接适用", adapted: "修改后适用", no: "不适用" };
  const CLAIMV = { supported: "得到验证", not_supported: "未得到验证", tie: "持平", not_measured: "未测量" };
  const CAT = { power_flow: "电力潮流", heat_flow: "热力潮流", gas_flow: "天然气潮流", multi_energy_flow: "多能流", dynamic_flow: "动态能流", probabilistic_flow: "概率能流", stability: "稳定性分析", optimization: "优化调度", numerical_method: "数值方法", other: "其他" };
  // v1 category -> v2 taxonomy leaf (used only while the v2 classification has not landed for a paper)
  const CAT2LEAF = { power_flow: "power_flow", multi_energy_flow: "mef_steady", dynamic_flow: "mef_dynamic", gas_flow: "gas_net", heat_flow: "heat_net",
    probabilistic_flow: "probabilistic", optimization: "dispatch", stability: "other", numerical_method: "other", other: "other" };
  const TREE_DEFAULT = [
    { id: "power", zh: "电力潮流", leaves: ["power_flow"] },
    { id: "mef", zh: "多能流", leaves: ["mef_steady", "mef_dynamic"] },
    { id: "pipe", zh: "管网潮流（气、热）", leaves: ["gas_net", "heat_net"] },
    { id: "prob", zh: "概率潮流（含概率多能流）", leaves: ["probabilistic"] },
    { id: "other", zh: "其他", leaves: ["other"] },
  ];
  const PRIMARY_ZH_DEFAULT = { power_flow: "电力潮流", mef_steady: "稳态多能流", mef_dynamic: "动态多能流", gas_net: "天然气管网潮流", heat_net: "热力管网潮流", probabilistic: "概率潮流（含概率多能流）", other: "其他", dispatch: "优化调度" };
  const ZH_OVERRIDE = { probabilistic: "概率潮流（含概率多能流）" };  // site wording overrides the API names
  // three carrier groups on the v2 site: electricity, gas, heating/cooling (cooling is merged into heat)
  const CAR3 = { e: { zh: "电", ic: "bolt", cls: "electric" }, g: { zh: "气", ic: "drop", cls: "gas" }, h: { zh: "冷热", ic: "flame", cls: "heat" } };
  const CAR3_OF = { electric: "e", electricity: "e", power: "e", e: "e", gas: "g", g: "g", heat: "h", heating: "h", thermal: "h", cooling: "h", cold: "h", h: "h" };
  const TSTAT = { ok: "容差内", off: "超差", missing: "未给出", skip: "不计分" };
  const UNIT_ZH = { iterations: "次", iteration: "次", iters: "次", "GBP/MWh": "£/MWh", "gbp/mwh": "£/MWh", pu: "p.u.", "p.u": "p.u.", deg: "°", degree: "°", degrees: "°",
    degC: "°C", C: "°C", "deg C": "°C", "m3/h": "m³/h", "m^3/h": "m³/h", "GBP/h": "£/h", GBP: "£", MW_th: "MW（热）", MW_e: "MW（电）", MWth: "MW（热）", MWe: "MW（电）", kg_s: "kg/s", "kg/s": "kg/s", Pa: "Pa", "Nm3/h": "Nm³/h", percent: "%", s: "s", seconds: "s", sec: "s", ms: "ms" };
  const unitZh = (u) => (u == null || u === "" ? "" : UNIT_ZH[u] || UNIT_ZH[String(u).toLowerCase()] || String(u));
  // display unit plus an optional Chinese note for placeholder units (dimensionless, "paper index units", ...)
  function unitInfo(u) {
    const raw = u == null ? "" : String(u).trim(), l = raw.toLowerCase();
    if (!raw) return { u: "", note: "" };
    if (/^(dimensionless.*|1|-|—|none|unitless|n\/a|non-dimensional)$/.test(l)) return { u: "", note: UI.unitless };
    if (/^(ratio|fraction|times|x)$/.test(l)) return { u: "", note: UI.unitRatio };
    if (/residual units|residual/.test(l)) return { u: "", note: UI.unitResid };
    if (/manufactured/.test(l)) return { u: "", note: UI.unitTest };
    if (/units?\b|index|arbitrary|a\.u\./.test(l) && !UNIT_ZH[raw]) return { u: "", note: UI.unitCustom };
    const z = unitZh(raw);
    if (/[a-z]{3,}\s+[a-z]{3,}/i.test(z)) return { u: "", note: UI.unitCustom };  // a sentence, not a unit
    return { u: z, note: "" };
  }

  const CASEZH = { base: "基态", original_base: "原始 IES134 基态", merged_base: "修改后 · 基态",
    init_far: "初值扰动 · 较差初值", ill_init: "病态 · 初值使雅可比奇异", ill_topo: "病态 · 拓扑参数", ill_weak: "病态 · 弱电网重载" };
  // standard condition suite (docs/design/IES134_condition_suite.md): canonical row order and short descriptions
  const SUITE_KEYS = ["base", "load_0.5", "load_0.8", "load_1.2", "load_1.5", "load_2.0", "init_far", "ill_init", "ill_topo", "ill_weak"];
  const SUITE_DESC = {
    init_far: "运行点同基态，迭代初值较差但雅可比非奇异：电网 PQ 节点电压 0.8 p.u.、相角 −10°；气、热、冷网管道流量取总负荷所需流量的 1%",
    ill_init: "运行点同基态，初值取在雅可比奇异处：电网 PQ 节点电压 0.5 p.u.；气、热、冷网管道流量全为 0。未加收敛保护措施的牛顿法在电网、热网上不收敛",
    ill_topo: "电网支路 N6–N7 阻抗乘 0.001（大小阻抗相连），热网 N106–N117 加一条流量接近 0 的联络管；电网雅可比条件数增大约 56 倍，热网约 6 倍",
    ill_weak: "全部负荷 ×2，同时电网支路阻抗 ×4（馈线长 4 倍），最低电压约 0.65 p.u.，接近电压稳定极限；属数值压力测试，并非正常运行点" };
  const SUITE_RX = "base|load_[\\d.]+|initial_[\\d.]+|init_far|ill_init|ill_topo|ill_weak";
  const CASE_TAG = { tree: "辐射状", radial: "辐射状", PQ: "PQ 节点", pq: "PQ 节点", heat: "热网", gas: "气网", electric: "电网", cold: "冷网" };
  const caseTag = (t) => CASE_TAG[t] || String(t).replace(/_/g, " ");
  // adapted: the paper's IES134 result is on a modified case, so plain "base" is the modified base
  function caseName(k, adapted) {
    if (k === "base") return adapted ? "修改后算例 · 基态" : "基态";
    if (CASEZH[k]) return (adapted && SUITE_KEYS.includes(k) ? "修改后算例 · " : "") + CASEZH[k];
    let m;
    if ((m = /^load_([\d.]+)$/.exec(k))) { const f = parseFloat(m[1]); return `${adapted ? "修改后算例 · " : ""}${f < 1 ? "轻载 · " : f > 1 ? "重载 · " : ""}负荷 ×${m[1]}`; }
    if ((m = /^initial_([\d.]+)$/.exec(k))) return `${adapted ? "修改后算例 · " : ""}初值 ×${m[1]}`;
    if ((m = new RegExp(`^(merged|adapted)_(${SUITE_RX})$`).exec(k))) return `修改后 · ${caseName(m[2])}`;
    if ((m = new RegExp(`^(merged|adapted)_([A-Za-z]+)_(${SUITE_RX})$`).exec(k))) return `修改后（${caseTag(m[2])}）· ${caseName(m[3])}`;
    if ((m = /^(merged|adapted)_(.+)$/.exec(k))) return `修改后 · ${caseTag(m[2])}`;
    if ((m = /^original_(.+)$/.exec(k))) return `原始 · ${caseName(m[1])}`;
    if ((m = /^radial_(.+)$/.exec(k))) return `辐射状 · ${caseName(m[1])}`;
    return "其他工况";
  }
  const loadFactor = (k) => { const m = /load_([\d.]+)$/.exec(k); return m ? parseFloat(m[1]) : null; };
  function caseDesc(k) {
    let m;
    if (k === "base") return "IES134 原始运行点";
    if (k === "original_base") return "未经修改、按原样运行的 IES134 基态";
    if (SUITE_DESC[k]) return SUITE_DESC[k];
    if ((m = /^load_([\d.]+)$/.exec(k))) { const f = parseFloat(m[1]); return f < 1 ? `轻载：负荷按 ×${m[1]} 同比例缩放` : f > 1 ? `重载：负荷按 ×${m[1]} 同比例缩放` : "负荷不变"; }
    if ((m = /^ill_/.exec(k))) return "病态工况";
    if ((m = /^initial_([\d.]+)$/.exec(k))) return `迭代初值按 ×${m[1]} 扰动，检验偏离平启动时能否收敛`;
    if ((m = new RegExp(`^(merged|adapted)_(${SUITE_RX})$`).exec(k))) return `修改后的 IES134：${caseDesc(m[2])}`;
    if ((m = new RegExp(`^(merged|adapted)_([A-Za-z]+)_(${SUITE_RX})$`).exec(k))) return `修改后的 IES134（${caseTag(m[2])}）：${caseDesc(m[3])}`;
    if ((m = /^(merged|adapted)_(.+)$/.exec(k))) return `修改后的 IES134（${caseTag(m[2])}）`;
    if ((m = /^radial_(.+)$/.exec(k))) return `改为辐射状网络后：${caseDesc(m[1])}`;
    return "";
  }
  const METHODZH = { proposed: "论文方法", baseline_paper: "论文中的对比方法", iescore_newton: "牛顿–拉夫逊法", proposed_as_is: "论文方法（原样）",
    proposed_MN: "论文方法（MN）", baseline_paper_CN: "对比方法（CN）", baseline_sequential: "顺序求解的对比方法", plain_simultaneous_newton: "常规联立牛顿法", plain_newton: "常规牛顿法" };
  function methodName(k) {
    if (METHODZH[k]) return METHODZH[k];
    let m;
    if ((m = /^(.+)_plus_newton$/.exec(k))) return `${methodName(m[1])} + 牛顿法`;
    if ((m = /^baseline_(.+)$/.exec(k))) return `对比方法 · ${m[1]}`;  // eslint-disable-line
    if ((m = /^proposed_(.+)$/.exec(k))) return `论文方法 · ${m[1]}`;
    return k;
  }
  const VCOLOR = { reproduced: "var(--ok)", partial: "var(--warn)", failed: "var(--bad)", skipped: "var(--mute)", running: "var(--info)", queued: "var(--border-strong)", error: "var(--bad)" };
  const IESCOLOR = { advantage: "var(--ok)", parity: "var(--info)", mixed: "var(--warn)", disadvantage: "var(--bad)", not_applicable: "var(--mute)" };
  const IT_ZH = { electric: "电", gas: "气", heat: "热", cold: "冷", cooling: "冷", heat_outer: "热网外层", heat_newton: "热网内层", heat_inner: "热网内层", outer: "外层", inner: "内层",
    cold_outer: "冷网外层", cold_newton: "冷网内层", cold_inner: "冷网内层", gas_outer: "气网外层", gas_newton: "气网内层", gas_inner: "气网内层", electric_newton: "电网牛顿",
    base_newton: "基态牛顿迭代", sensitivity_newton_updates: "灵敏度牛顿更新", probabilistic_outer_iterations: "概率外层迭代", newton_updates_all_attempts: "全部尝试的牛顿更新",
    hydraulic: "水力", thermal: "热力", total: "合计", newton: "牛顿", outer_iterations: "外层迭代", inner_iterations: "内层迭代" };
  const IT_TOK = { electric: "电", gas: "气", heat: "热", cold: "冷", outer: "外层", inner: "内层", newton: "牛顿", iterations: "迭代", iteration: "迭代", updates: "更新", update: "更新",
    hydraulic: "水力", thermal: "热力", base: "基态", total: "合计", probabilistic: "概率", sensitivity: "灵敏度", all: "全部", attempts: "尝试", linear: "线性", solves: "求解" };
  const itLabel = (k) => IT_ZH[k] || (String(k).split("_").every((t) => IT_TOK[t]) ? String(k).split("_").map((t) => IT_TOK[t]).join("") : k);
  const IT_SHORT = { electric: "电", gas: "气", heat: "热", cold: "冷", heat_outer: "热外", heat_newton: "热内", heat_inner: "热内", cold_outer: "冷外", cold_newton: "冷内", cold_inner: "冷内", gas_outer: "气外", gas_newton: "气内", outer: "外", inner: "内" };
  const IT_SKIP = /mismatch|_pu$|resid|err|order|scope|definition|note|tol/i;  // values that are not iteration counts
  // flatten an iteration record one level deep, keeping only numeric counts
  function itEntries(it) {
    if (!isObj(it)) return [];
    const out = [];
    Object.entries(it).forEach(([k, v]) => {
      if (IT_SKIP.test(k)) return;
      if (isNum(v)) out.push({ k, lab: itLabel(k), short: IT_SHORT[k] || itLabel(k), v });
      else if (isObj(v)) Object.entries(v).forEach(([k2, v2]) => { if (isNum(v2) && !IT_SKIP.test(k2)) out.push({ k: k + "." + k2, lab: `${itLabel(k)}·${itLabel(k2)}`, short: `${IT_SHORT[k2] || itLabel(k2)}`, v: v2 }); });
    });
    return out;
  }
  const ERRQ = [
    [/^(V_pu|electric\.Vm|Vm|V)$/, "电压", "p.u."], [/^(angle_deg|electric\.Va|Va)$/, "相角", "°"], [/^(gas_pressure_kPa|gas\.(p|P_gauge|pressure.*))$/, "气压", "kPa"],
    [/^(Ts_C|heat\.Ts)$/, "供水温度", "°C"], [/^(Tr_C|heat\.Tr)$/, "回水温度", "°C"], [/^(mass_flow_kg_s|mass_flow_kgs|heat\.m(_kgs)?)$/, "管道流量", "kg/s"],
    [/^(gas_flow_m3h|gas\.f(low)?)$/, "燃气流量", "m³/h"], [/^(electric_slack_P_MW|electric_slack_MW)$/, "平衡节点有功", "MW"], [/^electric_slack_Q_Mvar$/, "平衡节点无功", "Mvar"],
    [/^heat_slack_MW$/, "平衡热源出力", "MW"], [/^cold\.Ts$|^cold_Ts_C$/, "冷网供水温度", "°C"],
  ];
  const SUFFIX_U = [[/_pu$/i, "p.u."], [/_deg$/i, "°"], [/_kpa2?$/i, "kPa"], [/_bar$/i, "bar"], [/_mpa$/i, "MPa"], [/_c$|_degc$/i, "°C"], [/_kg_?s$/i, "kg/s"], [/_m3_?h$/i, "m³/h"], [/_mvar$/i, "Mvar"], [/_mw$/i, "MW"]];
  const CARRIER_PRE = { electric: "", e: "", gas: "气网", g: "气网", heat: "", h: "", cold: "冷网", cooling: "冷网", c: "冷网" };
  // [Chinese name, unit, rank, carrier] for a deviation key; covers Vm_pu, P_kPa, heat_Ts_C, cold_Tr_C, slack_P_MW, ...
  function errInfo(k) {
    for (let i = 0; i < ERRQ.length; i++) { const [re, zh, u] = ERRQ[i]; if (re.test(k)) return { zh, u, rank: i, car: /gas|气/.test(zh) ? "g" : /热|水温|管道流量/.test(zh) ? "h" : /冷/.test(zh) ? "h" : "e" }; }
    const key = String(k).replace(/\./g, "_");
    const m = /^(electric|gas|heat|cold|cooling)_(.+)$/i.exec(key);
    const car = m ? m[1].toLowerCase() : "", rest = m ? m[2] : key;
    const pre = CARRIER_PRE[car] || "";
    let u = ""; for (const [re, uu] of SUFFIX_U) if (re.test(rest)) { u = uu; break; }
    const R = (zh, rank, cg) => ({ zh: pre && !zh.startsWith(pre) ? pre + zh : zh, u, rank, car: cg || (car === "gas" ? "g" : car === "heat" || car === "cold" || car === "cooling" ? "h" : car === "electric" ? "e" : "") });
    if (/^(vm|v)(_|$)/i.test(rest)) return R("电压", 0, "e");
    if (/^(va|angle|theta)(_|$)/i.test(rest)) return R("相角", 1, "e");
    if (/slack/i.test(rest) && /(^|_)q(_|$)|mvar/i.test(rest)) return R("平衡节点无功", 7, "e");
    if (/slack/i.test(rest) && /m3/i.test(rest) || car === "gas" && /slack|source|supply/i.test(rest)) return R("气源出力", 7, "g");
    if (/slack/i.test(rest) && (/heat|hs/i.test(rest) || car === "heat")) return R("平衡热源出力", 8, "h");
    if (/slack/i.test(rest) && car === "cold") return R("冷源出力", 9, "h");
    if (/slack/i.test(rest)) return R("平衡节点有功", 6, "e");
    if (/^(p|pgas|p_gas|pressure|pr)(_|$)|kpa/i.test(rest)) return R("气压", 2, "g");
    if (/^ts(_|$)/i.test(rest)) return R("供水温度", 3, "h");
    if (/^tr(_|$)/i.test(rest)) return R("回水温度", 4, "h");
    if (/^to(_|$)/i.test(rest)) return R("出口温度", 4, "h");
    if (/mass_?flow|^m(_|$)|kg_?s/i.test(rest)) return R(car === "gas" ? "流量" : "管道流量", 5);
    if (/flow|m3_?h/i.test(rest)) return R(car === "gas" || !car ? "燃气流量" : "流量", 5, car ? undefined : "g");
    if (/^hs\d*|^(heat|cold)_?source|_mw$/i.test(rest) && u === "MW") return R(/hs/i.test(rest) ? "热源出力" : "功率", 9);
    return { zh: "", u, rank: 99, car: "" };
  }
  function errLabel(k) { const i = errInfo(k); return [i.zh || k, i.u]; }

  // translate English fragments the orchestrator writes into its (mostly Chinese) event text
  function zhEvent(t) {
    t = String(t == null ? "" : t);
    return t
      .replace(/[（(]\s*blind: the paper's results are hidden\s*[)）]/gi, "")
      .replace(/[（(]\s*with the paper's target values visible\s*[)）]/gi, "")
      .replace(/[（(]\s*(with )?supplemented[^)）]*[)）]/gi, "")
      .replace(/prep 失败[（(]\s*rc=[^,，)）]*[,，]\s*timeout=True\s*[)）]/gi, "论文研读超时（同理：论文研读失败、论文研读出错）").replace(/prep 失败[（(]\s*rc=[^)）]*[)）]/gi, "论文研读失败")
      .replace(/staging missed meta\.json; restaged/gi, "任务文件缺失，已重新准备")
      .replace(/「(reproduced|partial|failed|skipped|error)」/g, (_, v) => "「" + VERDICT[v] + "」").replace(/「?prep_error」?/g, (x) => x.replace("prep_error", "论文研读出错"))
      .replace(/([ABC]\d)\s*前景较好[（(]\s*(\d+%)\s*[)）][，,]\s*/g, "$1 得分 $2，")
      .replace(/适用性\s*[：:]?\s*(yes|adapted|no)\s*[，,]\s*结论\s*[：:]?\s*(advantage|parity|disadvantage|mixed|not_applicable)\b/g, (_, a, v) => APPL[a] + "，" + IESV[v])
      .replace(/→\s*(reproduced|partial|failed|skipped)\b/g, (_, v) => "→ " + VERDICT[v])
      .replace(/完成[：:]\s*(reproduced|partial|failed|skipped|error)\b/g, (_, v) => "完成：" + VERDICT[v])
      .replace(/适用性\s*(yes|adapted|no)\b/g, (_, v) => "适用性：" + APPL[v])
      .replace(/结论\s*(advantage|parity|disadvantage|mixed|not_applicable)\b/g, (_, v) => "结论：" + IESV[v])
      .replace(/tier ([ABC])\b/g, (_, x) => TIER[x].name + "层")
      .replace(/·\s*running\b/g, "· 进行中").replace(/·\s*prepared\b/g, "· 已就绪")
      .replace(/\bprep_failed\b/g, "论文研读失败").replace(/\bnot reproduced\b/g, "未复现").replace(/基线/g, "对比方法")
      .replace(/tokens\b/g, "token")
      .replace(/(^|[^A-Za-z0-9])([ABC])([1-9])(?![0-9A-Za-z])/g, (m, pre, t, n) => `${pre}${TIER[t].name}第 ${n} 轮`);
  }
  // unify method names in Chinese free text written by the agents (IES134 summaries, adaptations, method notes)
  function zhTerms(t) {
    if (t == null) return t;
    return String(t)
      .replace(/iescore_newton/gi, "牛顿法（统一对照）")
      .replace(/iescore\s*(的)?\s*(Newton(\s*[–-]\s*Raphson)?|NR|牛顿(–|-)?(拉夫逊)?)(\s*法)?/gi, "牛顿法（统一对照）")
      .replace(/iescore\s*corrected/gi, "IES134 基准模型（修正）").replace(/iescore/gi, "IES134 基准求解器")
      .replace(/[（(]?\s*(详见|见)\s*[A-Za-z0-9_./ -]+\.(json|csv|py|xlsx|md|txt|mat)\s*[)）]?/gi, "")
      .replace(/[A-Za-z0-9_.\/-]+(?: [A-Za-z0-9_.-]+)?\.(py|json|csv|xlsx|md|txt|mat)\b/g, (m, ext) => (ext.toLowerCase() === "py" ? "复现代码" : "数据文件"))
      .replace(/page_\d+_(chart|image)_\d+/gi, "论文原图").replace(/[，,；;]?\s*(的失败工况)?见\s*robustness_zh/g, "，详见鲁棒性测试").replace(/robustness_zh/g, "鲁棒性测试")
      .replace(/[（(]\s*Demo[^）)]*[)）]/g, "").replace(/\bnull\b/g, "无").replace(/\bNaN\b/g, "无")
      .replace(/前次复现/g, "本平台此前的复现").replace(/离线重建/g, "补充").replace(/用于校准/g, "用于标定").replace(/良态/g, "正常工况")
      .replace(/baseline_sequential/g, "顺序求解的对比方法").replace(/(?<![A-Za-z])proposed_[A-Za-z]\w*/g, "论文方法（变体）")
      .replace(/([\u4e00-\u9fa5])—([\u4e00-\u9fa5])/g, "$1–$2")
      .replace(/Newton[–-]Raphson/g, "牛顿–拉夫逊法").replace(/Newton\s*参考/g, "牛顿法参考").replace(/Newton类/g, "类牛顿").replace(/\bNewton\b(\s*法)?/g, "牛顿法").replace(/\bNR\b(\s*法)?/g, "牛顿法")
      .replace(/牛顿法法/g, "牛顿法").replace(/牛顿下降(算)?法/g, "牛顿下山法")
      .replace(/(两个|两种)?基线/g, (m, n) => (n ? n + "对比方法" : "对比方法"))
      .replace(/改编(算例|拓扑|基准|网络)?/g, (m, x) => "修改后的" + (x === "拓扑" ? "拓扑" : x === "网络" ? "网络" : "算例"))
      .replace(/(?<![A-Za-z])baseline_paper_([A-Za-z]\w*)/g, "对比方法（$1）").replace(/(?<![A-Za-z])baseline_paper(?![A-Za-z_])/g, "论文中的对比方法")
      .replace(/(?<![A-Za-z])newton_([A-Za-z]\w*)/gi, "牛顿法（$1）")
      .replace(/\bproposed\b/g, "论文方法").replace(/\bbaseline\b/g, "对比方法")
      .replace(/(?<![A-Za-z_])(adapted_)?(base|load_[\d.]+|init_far|ill_init|ill_topo|ill_weak)(?![A-Za-z_\d])/g, (m, a, k) => (a ? "修改后的" : "") + "“" + SUITE_SHORT(k) + "”")
      .replace(/牛顿法（统一对照）\s*(的)?\s*牛顿法/g, "牛顿法（统一对照）").replace(/\bslack\b/gi, "平衡节点").replace(/。{2,}/g, "。");
  }
  // short Chinese names of suite condition keys inside agent-written text
  function SUITE_SHORT(k) {
    const m = /^load_([\d.]+)$/.exec(k);
    if (m) return `负荷 ×${m[1]}`;
    return { base: "基态", init_far: "较差初值", ill_init: "奇异初值", ill_topo: "病态拓扑", ill_weak: "弱电网重载" }[k] || k;
  }
  const METRIC_ZH = { iterations: ["迭代次数", "次"], iteration: ["迭代次数", "次"], time_s: ["计算时间", "s"], time: ["计算时间", "s"], runtime_s: ["计算时间", "s"], cpu_time_s: ["计算时间", "s"] };
  function metricZh(m) {
    if (!m) return null;
    if (METRIC_ZH[m]) return METRIC_ZH[m];
    const l = String(m).toLowerCase();
    if (/iter/.test(l)) return ["迭代次数", "次"];
    if (/(^|_)time|runtime|cpu/.test(l)) return ["计算时间", /_ms$/.test(l) ? "ms" : "s"];
    if (/rmse|mae|error|err(_|$)|deviation/.test(l)) return ["误差", ""];
    if (/cost|usd|gbp|eur/.test(l)) return ["成本", ""];
    if (/resid|mismatch/.test(l)) return ["残差", ""];
    if (/loss/.test(l)) return ["损耗", ""];
    return null;
  }
  const evText = (t) => `<span>${esc(zhEvent(t))}</span>`;
  const roundWords = (tag) => { const m = /^([ABC])(\d+)$/.exec(String(tag || "")); return m && TIER[m[1]] ? `${TIER[m[1]].name}第 ${m[2]} 轮` : String(tag || "—"); };
  // display labels: fixed spellings, and a title-based label when the bibliography has no authors
  const LABEL_FIX = [[/^Brikic\b/, "Brkić"], [/^Brkic\b/, "Brkić"]];
  function fixLabel(m, titleZh) {
    if (!m) return m;
    let l = String(m.label || "");
    LABEL_FIX.forEach(([re, v]) => { l = l.replace(re, v); });
    if (!(m.authors || []).length && !/ et al\.| & /.test(l) && titleZh) l = `${String(titleZh).slice(0, 14)}${String(titleZh).length > 14 ? "…" : ""}${m.year ? "（" + m.year + "）" : ""}`;
    m.label = l;
    return m;
  }

  // =========================================================================================
  // data layer: cards, taxonomy, display set
  // =========================================================================================
  const cache = { cards: null, cardsAt: 0, meta: null, topo: null };
  // some titles carry inline markup from the bibliography (e.g. <i>N</i>-1); show them as plain text
  const stripTags = (t) => (t == null ? t : String(t).replace(/<[^>]*>/g, "").replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/\s+/g, " ").trim());
  const cleanMeta = (m) => { if (m) m.title = stripTags(m.title); return m; };
  async function loadCards(force) {
    if (!force && cache.cards && Date.now() - cache.cardsAt < 15000) return cache.cards;
    const cards = await api("/api/v2/papers");
    cache.cards = (cards || []).filter((c) => !(c.meta && c.meta.dry)); cache.cardsAt = Date.now();
    cache.cards.forEach((c) => { cleanMeta(c.meta); c.title_zh = zhTerms(stripTags(c.title_zh)); c.method_zh = zhTerms(c.method_zh); c.one_line_zh = zhTerms(c.one_line_zh); fixLabel(c.meta, c.title_zh); });
    return cache.cards;
  }
  async function loadMeta() {
    if (cache.meta) return cache.meta;
    try { cache.meta = await api("/api/v2/meta"); } catch (e) { cache.meta = {}; }
    if (!Array.isArray(cache.meta.tree) || !cache.meta.tree.length) cache.meta.tree = TREE_DEFAULT;
    cache.meta.tree = cache.meta.tree.map((t) => (t.id === "prob" ? Object.assign({}, t, { zh: TREE_DEFAULT[3].zh }) : t));
    cache.meta.primary_zh = Object.assign({}, PRIMARY_ZH_DEFAULT, cache.meta.primary_zh || {});
    return cache.meta;
  }
  const META = () => cache.meta || { tree: TREE_DEFAULT, primary_zh: PRIMARY_ZH_DEFAULT };
  const leafOf = (c) => (c.cls && c.cls.primary) || CAT2LEAF[c.category] || "other";
  const leafZh = (leaf) => ZH_OVERRIDE[leaf] || META().primary_zh[leaf] || leaf;
  const l1Of = (leaf) => (META().tree.find((t) => t.leaves.includes(leaf)) || { id: "other" }).id;
  const isAttempted = (c) => c.final === "reproduced" || c.final === "partial" || c.final === "failed";
  const isDispatch = (c) => leafOf(c) === "dispatch";
  // the display set: attempted papers that are not optimisation/dispatch papers
  const isVariant = (c) => !!(c && c.meta && c.meta.variant_of);  // the same paper reproduced again with another model
  const inDisplay = (c) => !c.dup_of && !isVariant(c) && (c.cls ? !!c.show : isAttempted(c) && !isDispatch(c));
  // IES134 results count only when the reproduction itself succeeded or partly succeeded
  const iesOk = (c) => !!(c && c.ies134 && c.ies134.verdict && (c.final === "reproduced" || c.final === "partial"));
  function scopeCounts(cards) {
    return { deferred: cards.filter((c) => c.final === "skipped" && !isDispatch(c) && !c.dup_of && !isVariant(c)).length, dispatch: cards.filter((c) => isDispatch(c) && !c.dup_of && !isVariant(c)).length };
  }
  const scopeNote = () => `<p class="scope-note">${esc(UI.scopeNote())}</p>`;
  const wosOf = (c) => (c && c.wos && isNum(c.wos.cites) ? c.wos.cites : null);
  // any citation count: WoS when matched, else the labelled fallback (OpenAlex / Crossref / Zotero)
  const citeOf = (c) => (wosOf(c) != null ? { n: wosOf(c), src: "WoS", date: (c.wos && c.wos.date) || META().wos_date }
    : c && c.cite && isNum(c.cite.n) ? c.cite : c && c.meta && isNum(c.meta.cites) ? { n: c.meta.cites, src: "OpenAlex", date: null } : null);
  const otherCites = (c) => { const x = citeOf(c); return x ? x.n : -1; };
  const citeCmp = (a, b) => otherCites(b) - otherCites(a);
  const wosNote = (list) => `<p class="scope-note wos-note">${esc(UI.wosNote(META().wos_date, list.filter((c) => wosOf(c) == null).length))}</p>`;
  const scoreOf = (c) => (c.best && isNum(c.best.score) ? c.best.score : null);
  function carrierGroups(c) {
    const src = (c.cls && (c.cls.carriers || []).length) ? c.cls.carriers : (c.carriers || (c.paper && c.paper.carriers) || []);
    const out = [];
    src.forEach((x) => { const g = CAR3_OF[String(x).toLowerCase()]; if (g && !out.includes(g)) out.push(g); });
    return ["e", "g", "h"].filter((g) => out.includes(g));
  }
  const VRANK = { reproduced: 0, partial: 1, failed: 2 };
  const TRANK = { A: 0, B: 1, C: 2 };
  // representative order: reproduced first, blind tier A first, then more WoS citations
  function repCmp(a, b) {
    return ((VRANK[a.final] ?? 3) - (VRANK[b.final] ?? 3)) ||
      ((TRANK[a.best && a.best.tier] ?? 3) - (TRANK[b.best && b.best.tier] ?? 3)) ||
      citeCmp(a, b);
  }

  // =========================================================================================
  // small renderers
  // =========================================================================================
  const badge = (cls, text, extra, tip) => `<span class="badge v-${esc(cls)} ${extra || ""}"${tip ? ` data-tip="${esc(tip)}"` : ""}>${esc(text)}</span>`;
  const verdictBadge = (final, label, lg) => badge(final, label || VERDICT[final] || final, lg ? "lg" : "");
  const tierTag = (t) => (t && TIER[t] ? `<span class="tier ${esc(t)}" data-tip="${esc(TIER[t].long)}">${esc(TIER[t].name)}</span>` : "");
  const leafChip = (c) => `<span class="chip cls" data-tip="${esc(UI.taxDef[leafOf(c)] || "")}">${esc(leafZh(leafOf(c)))}</span>`;
  const car3 = (groups, withText) => `<span class="carriers">${(groups || []).map((g) => `<span class="carrier ${CAR3[g].cls}" data-tip="${CAR3[g].zh}"><span class="dot">${icon(CAR3[g].ic)}</span>${withText ? CAR3[g].zh : ""}</span>`).join("")}</span>`;
  const iesBadge = (v) => (v ? badge(v, IESV[v] || v, "", IESTIP[v]) : "");
  // 工程迁移状态（与总览“工程应用 / 方法迁移”同一口径；不出现目标系统名与基准方法比较）
  const migOf = (c) => {
    const a = c && c.ies134 && c.ies134.applicable;
    if (iesOk(c)) return a === "yes" ? ["ok", "直接迁移完成"] : a === "adapted" ? ["info", "修改后迁移完成"] : ["warn", "假设不符，未迁移"];
    return a === "no" && c.final !== "failed" ? ["warn", "假设不符，未迁移"] : null;
  };
  const migBadge = (c) => { const m = migOf(c); return m ? badge(m[0], m[1]) : '<span class="faint" style="font-size:12px">未开展迁移</span>'; };
  const applBadge = (a) => (a ? badge(a === "yes" ? "yes" : a === "adapted" ? "adapted" : "no", APPL[a] || a) : "");
  function citeTip(x) { return !x ? UI.wosMissing : x.src === "WoS" ? UI.wosAsOf(x.date) : UI.wosOther(x.src, x.date); }
  function citeNum(x) { return !x ? UI.dash : x.src === "WoS" ? thousands(x.n) : `<span class="cite-alt">${thousands(x.n)}<sup class="cite-mark" aria-label="非 WoS 来源">◦</sup></span>`; }
  function wosText(c, visibleDate) {
    const x = citeOf(c);
    const dd = x && x.src === "WoS" && visibleDate && x.date ? `（截至 ${esc(x.date)}）` : "";
    return `<span class="wos" data-tip="${esc(citeTip(x))}">${UI.wos} ${citeNum(x)}${dd}</span>`;
  }
  function wosNum(c) { const x = citeOf(c); return `<span data-tip="${esc(citeTip(x))}">${citeNum(x)}</span>`; }

  // the scorer caps a >=60% result at partial when calibration leaves fewer than 3 independently checked targets
  const capped = (final, best) => final === "partial" && !!best && isNum(best.score) && best.score >= 0.6;
  function ring(score, final, size, note) {
    size = size || 52;
    const sw = size > 80 ? 8 : 3, r = (size - sw) / 2 - 1, c = 2 * Math.PI * r;
    const v = isNum(score) ? Math.max(0, Math.min(1, score)) : 0;
    const col = "var(--text-2)";  // neutral: the verdict badge is the only coloured outcome mark
    const txt = isNum(score) ? Math.round(score * 100) : "—";
    const fs = size > 80 ? size * 0.26 : 16;
    return `<svg class="ring" width="${size}" height="${size}" viewBox="0 0 ${size} ${size}" aria-label="${UI.score} ${pct(score)}" data-tip="${esc(note ? UI.scoreTip + "\n" + note : UI.scoreTip)}">
      <circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" style="stroke:var(--border)" stroke-width="${sw}"/>
      ${v > 0 ? `<circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" style="stroke:${col}" stroke-width="${sw}"
        stroke-dasharray="${(c * v).toFixed(2)} ${c.toFixed(2)}" transform="rotate(-90 ${size / 2} ${size / 2})"/>` : ""}
      <text x="50%" y="50%" dominant-baseline="central" text-anchor="middle" style="fill:var(--text);font-size:${fs}px">${txt}${isNum(score) && size > 80 ? '<tspan style="font-size:' + fs * 0.5 + 'px;fill:var(--text-3)">%</tspan>' : ""}</text>
      ${size > 80 ? `<text x="50%" y="${size / 2 + fs * 0.9}" text-anchor="middle" style="fill:var(--text-3);font-size:12px;font-weight:500">${UI.score}</text>` : ""}
    </svg>`;
  }
  function skeleton(kind) {
    if (kind === "cards") return `<div class="paper-grid">${Array.from({ length: 6 }, () => `<div class="card" style="height:200px"><div class="skel" style="height:14px;width:40%"></div><div class="skel" style="height:18px;margin-top:14px"></div><div class="skel" style="height:18px;width:70%;margin-top:8px"></div><div class="skel" style="height:12px;width:50%;margin-top:14px"></div></div>`).join("")}</div>`;
    return `<div class="grid g4">${Array.from({ length: 4 }, () => `<div class="card"><div class="skel" style="height:12px;width:50%"></div><div class="skel" style="height:30px;width:60%;margin-top:14px"></div></div>`).join("")}</div>
      <div class="grid g2" style="margin-top:16px"><div class="card"><div class="skel" style="height:220px"></div></div><div class="card"><div class="skel" style="height:220px"></div></div></div>`;
  }
  const empty = (ic, title, text) => `<div class="empty"><div class="ic">${icon(ic, "lg")}</div><h4>${esc(title)}</h4><p>${text || ""}</p></div>`;
  const errorBox = (e) => `<div class="error-box fade-in"><b>${UI.loadFail}</b> · ${esc(e.message || e)}<div class="muted" style="margin-top:6px;font-size:13px">${UI.loadFailHint}</div></div>`;
  const pageHead = (title, lead, right) => `<div class="page-head"><div><h1>${esc(title)}</h1>${lead ? `<p>${esc(lead)}</p>` : ""}</div>${right || ""}</div>`;
  const infoTip = (t) => `<span class="itip" data-tip="${esc(t)}" tabindex="0" aria-label="${esc(t)}">ⓘ</span>`;

  function toast(msg, kind) {
    let t = $("#toast");
    if (!t) { t = document.createElement("div"); t.id = "toast"; document.body.appendChild(t); }
    t.style.cssText = "position:fixed;left:50%;bottom:28px;transform:translateX(-50%);z-index:200;padding:10px 16px;border-radius:8px;font-size:13px;box-shadow:var(--shadow-lg);transition:opacity .3s;max-width:90vw;" +
      (kind === "err" ? "background:var(--bad);color:#fff;" : "background:var(--text);color:var(--bg);");
    t.textContent = msg; t.style.opacity = "1";
    clearTimeout(t._h); t._h = setTimeout(() => { t.style.opacity = "0"; }, 3600);
  }

  // pagination: 上一页 / page numbers / 下一页, 共 N 篇
  function pager(id, total, page, per, unit) {
    const n = Math.max(1, Math.ceil(total / per));
    const p = Math.min(Math.max(1, page), n);
    const nums = [];
    for (let i = 1; i <= n; i++) if (i === 1 || i === n || Math.abs(i - p) <= 2) nums.push(i); else if (nums[nums.length - 1] !== "…") nums.push("…");
    return `<div class="pager" data-pager="${esc(id)}"><span class="pg-total">${esc((unit || UI.totalPapers)(total))}</span>${n > 1 ? `<span class="spacer"></span>
      <button type="button" data-pg="${p - 1}" ${p <= 1 ? "disabled" : ""}>${UI.prev}</button>
      ${nums.map((x) => x === "…" ? `<span class="pg-gap">…</span>` : `<button type="button" data-pg="${x}" class="pn ${x === p ? "on" : ""}">${x}</button>`).join("")}
      <button type="button" data-pg="${p + 1}" ${p >= n ? "disabled" : ""}>${UI.next}</button>` : ""}</div>`;
  }
  const pageSlice = (list, page, per) => { const n = Math.max(1, Math.ceil(list.length / per)); const p = Math.min(Math.max(1, page), n); return list.slice((p - 1) * per, p * per); };
  function wirePager(root, id, onPage) {
    $$(`[data-pager="${id}"] button[data-pg]`, root).forEach((b) => b.addEventListener("click", () => { if (!b.disabled) onPage(+b.dataset.pg); }));
  }

  // =========================================================================================
  // markdown (small, safe: escape first, then a handful of constructs)
  // =========================================================================================
  // Agents cite library papers by key (`9BDKBDQ2`, `JTZTDV3I_kimi`): link such inline code to the paper's page.  With the
  // paper list loaded only known keys link; otherwise the key shape (8 letters/digits, at least one digit) must match.
  function paperKeyLink(c) {
    const k = String(c).trim();
    if (!/^[A-Za-z0-9]{8}(?:_(?:kimi|ds))?$/.test(k)) return "";
    const cards = cache.cards;
    const card = cards ? cards.find((x) => String(x.key).toUpperCase() === k.toUpperCase()) : null;
    if (cards ? !card : !/^(?=[A-Z0-9]*\d)[A-Z0-9]{8}(?:_(?:kimi|ds))?$/.test(k)) return "";
    const key = card ? card.key : k;
    const tip = card ? (card.title_zh || (card.meta && card.meta.title) || "") : "查看论文记录";
    return `<a class="pkey" href="#/paper/${encodeURIComponent(key)}" title="${esc(tip)}"><code>${esc(key)}</code></a>`;
  }
  // Formulas: the server sends {LaTeX: MathML} with a job or a case (solve/mathml.py, same pattern); a formula that is not
  // in the table stays as written.
  const MATH = new Map();
  const MATH_RE = /```[\s\S]*?```|`[^`\n]+`|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)|\$\$([\s\S]+?)\$\$|(?<![\\$\w])\$(?!\s)([^$\n]{1,300}?)(?<!\s)\$(?![\w$])/g;
  const learnMath = (o) => { for (const [k, v] of Object.entries((o && o.math) || {})) if (/^<math[\s>]/.test(v)) MATH.set(k, v); };
  function pullMath(s, put) {  // replace each known formula by put(html)
    return MATH.size ? s.replace(MATH_RE, (m0, d1, i1, d2, i2) => {
      const ml = MATH.get(String(d1 || i1 || d2 || i2 || "").split(/\s+/).filter(Boolean).join(" "));
      if (!ml) return m0;
      return put(d1 || d2 ? `<span class="math-d">${ml.replace('display="inline"', 'display="block"')}</span>` : ml);
    }) : s;
  }
  function inlineMd(s) {
    const maths = [];
    s = pullMath(String(s == null ? "" : s), (h) => { maths.push(h); return `\u0002${maths.length - 1}\u0002`; });
    s = esc(s);
    const codes = [];
    s = s.replace(/`([^`]+)`/g, (_, c) => { codes.push(paperKeyLink(c) || `<code>${c}</code>`); return `\u0000${codes.length - 1}\u0000`; });
    s = s.replace(/\$[^$\n]+\$/g, (m) => { codes.push(`<span class="math">${m}</span>`); return `\u0000${codes.length - 1}\u0000`; });  // $..$ stays literal
    s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>").replace(/(^|[^*])\*([^*\s][^*]*)\*/g, "$1<em>$2</em>");
    s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>')
      .replace(/\[([^\]]+)\]\((#[^)\s]*)\)/g, '<a href="$2">$1</a>');
    return s.replace(/\u0000(\d+)\u0000/g, (_, i) => codes[+i]).replace(/\u0002(\d+)\u0002/g, (_, i) => maths[+i] || "");
  }
  function md(src) {
    if (!src) return "";
    const maths = [];  // taken out before the text is split into lines and table cells: a formula may hold "|" or line breaks
    src = pullMath(String(src), (h) => { maths.push(h); return `\u0001${maths.length - 1}\u0001`; });
    return mdBlocks(src).replace(/\u0001(\d+)\u0001/g, (_, i) => maths[+i] || "");
  }
  function mdBlocks(src) {
    const L = String(src).replace(/\r\n?/g, "\n").split("\n");
    const out = [];
    let i = 0;
    const isTableSep = (l) => /-/.test(l) && /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/.test(l);
    const isTableStart = (k) => k + 1 < L.length && /\|/.test(L[k]) && /\|/.test(L[k + 1]) && isTableSep(L[k + 1]);
    const cells = (l) => l.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
    while (i < L.length) {
      const l = L[i];
      if (/^```/.test(l)) {
        const buf = []; i++;
        while (i < L.length && !/^```/.test(L[i])) buf.push(L[i++]);
        i++; out.push(`<pre><code>${esc(buf.join("\n"))}</code></pre>`); continue;
      }
      let m;
      if ((m = /^(#{1,6})\s+(.*)$/.exec(l))) { const n = Math.min(4, m[1].length); out.push(`<h${n}>${inlineMd(m[2])}</h${n}>`); i++; continue; }
      if (/^\s*(-{3,}|\*{3,})\s*$/.test(l)) { out.push("<hr>"); i++; continue; }
      if (isTableStart(i)) {
        const head = cells(l); i += 2; const rows = [];
        while (i < L.length && L[i].trim() && /\|/.test(L[i])) rows.push(cells(L[i++]));
        out.push(`<div class="table-wrap"><table><thead><tr>${head.map((c) => `<th>${inlineMd(c)}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${inlineMd(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`);
        continue;
      }
      if (/^\s*>/.test(l)) {
        const buf = [];
        while (i < L.length && /^\s*>/.test(L[i])) buf.push(L[i++].replace(/^\s*>\s?/, ""));
        out.push(`<blockquote>${inlineMd(buf.join(" "))}</blockquote>`); continue;
      }
      if (/^\s*([-*+]|\d+[.)])\s+/.test(l)) {
        const ordered = /^\s*\d+[.)]/.test(l); const items = [];
        while (i < L.length && /^\s*([-*+]|\d+[.)])\s+/.test(L[i])) {
          let it = L[i++].replace(/^\s*([-*+]|\d+[.)])\s+/, "");
          while (i < L.length && /^\s{2,}\S/.test(L[i]) && !/^\s*([-*+]|\d+[.)])\s+/.test(L[i])) it += " " + L[i++].trim();
          items.push(`<li>${inlineMd(it)}</li>`);
        }
        out.push(ordered ? `<ol>${items.join("")}</ol>` : `<ul>${items.join("")}</ul>`); continue;
      }
      if (!l.trim()) { i++; continue; }
      const buf = [];
      while (i < L.length && L[i].trim() && !/^(#{1,6}\s|```|\s*>|\s*([-*+]|\d+[.)])\s+)/.test(L[i]) && !isTableStart(i)) buf.push(L[i++]);
      out.push(`<p>${inlineMd(buf.join(" "))}</p>`);
    }
    return out.join("\n");
  }

  function wireChartTips(root) {
    $$(".chart-box", root).forEach((box) => {
      const tip = $(".chart-tip", box);
      tip.style.cssText = "position:absolute;pointer-events:none;background:#1F2A3F;color:#F2F5FA;font-size:12px;padding:7px 10px;border-radius:8px;white-space:pre-line;box-shadow:var(--shadow-lg);z-index:5;";
      box.addEventListener("mousemove", (e) => {
        const t = e.target.closest("[data-t]");
        if (!t) { tip.hidden = true; return; }
        const r = box.getBoundingClientRect();
        tip.textContent = t.getAttribute("data-t"); tip.hidden = false;
        tip.style.left = Math.min(r.width - 180, e.clientX - r.left + 12) + "px"; tip.style.top = (e.clientY - r.top - 10) + "px";
      });
      box.addEventListener("mouseleave", () => { tip.hidden = true; });
    });
  }
  // one tooltip for every [data-tip] element (fixed position, so cards with overflow:hidden cannot clip it)
  function wireTips() {
    const tip = document.createElement("div");
    tip.className = "tipbox"; tip.hidden = true; tip.setAttribute("role", "tooltip");
    document.body.appendChild(tip);
    let cur = null;
    const hide = () => { cur = null; tip.hidden = true; };
    document.addEventListener("mouseover", (e) => {
      const el = e.target.closest && e.target.closest("[data-tip]");
      if (!el) { if (cur) hide(); return; }
      if (el === cur) return;
      const text = el.getAttribute("data-tip");
      if (!text) { hide(); return; }
      cur = el; tip.textContent = text; tip.hidden = false;
      const r = el.getBoundingClientRect(), tw = tip.offsetWidth, th = tip.offsetHeight;
      const left = Math.max(8, Math.min(innerWidth - tw - 8, r.left + r.width / 2 - tw / 2));
      const below = r.top < th + 16;
      tip.style.left = left + "px";
      tip.style.top = (below ? r.bottom + 8 : r.top - th - 8) + "px";
    });
    document.addEventListener("scroll", hide, { passive: true, capture: true });
    window.addEventListener("hashchange", hide);
  }


  // =========================================================================================
  // charts (hand-written SVG; every mark carries a hover explanation)
  // =========================================================================================
  function hbars(rows, maxV, fmt) {
    const m = maxV || Math.max(1, ...rows.map((r) => r.value));
    fmt = fmt || ((v) => v);
    return `<div class="hbars">${rows.map((r) => `
      <div class="hb" data-tip="${esc(r.tip || `${r.label}：${fmt(r.value)}`)}">
        <span class="muted">${esc(r.label)}</span>
        <div class="tr"><div style="width:${(r.value / m) * 100}%;background:${r.color}"></div></div>
        <b class="num">${fmt(r.value)}</b></div>`).join("")}</div>`;
  }
  // one stacked bar per taxonomy leaf: reproduced / partial / failed
  function stackRows(rows) {
    const mx = Math.max(1, ...rows.map((r) => r.total));
    return `<div class="stack-rows">${rows.map((r) => `
      <div class="srow ${r.l1 ? "l1" : ""}"><span class="sl">${esc(r.label)}</span>
        <div class="sb">${r.total ? ["reproduced", "partial", "failed"].map((k) => r[k] ? `<i style="width:${(r[k] / mx) * 100}%;background:${VCOLOR[k]}" data-tip="${esc(`${r.label} · ${VERDICT[k]}：${r[k]} 篇（占该类 ${pct(r[k] / r.total)}）`)}"></i>` : "").join("") : ""}</div>
        <b class="num" data-tip="${esc(`${r.label}：共 ${r.total} 篇，复现成功率 ${r.total ? pct(r.reproduced / r.total) : "—"}`)}">${r.total}</b></div>`).join("")}</div>`;
  }
  function scatter(cards, wosDate) {
    const W = 680, H = 310, L = 64, R = 18, T = 16, B = 46;
    const pts = cards.filter((c) => scoreOf(c) != null && wosOf(c) != null);
    const maxC = Math.max(10, ...pts.map(wosOf));
    const xmax = Math.ceil(Math.log10(maxC + 1) * 2) / 2;
    const X = (c) => L + (Math.log10((c || 0) + 1) / xmax) * (W - L - R);
    const Y = (s) => T + (1 - s) * (H - T - B);
    let g = "";
    for (let k = 0; k <= Math.floor(xmax); k += 1) { const v = k === 0 ? 0 : Math.pow(10, k); const x = X(v); g += `<line class="gridl" x1="${x}" x2="${x}" y1="${T}" y2="${H - B}"/><text x="${x}" y="${H - B + 18}" text-anchor="middle">${num(v)}</text>`; }
    [0, 0.25, 0.5, 0.75, 1].forEach((s) => { g += `<line class="gridl" x1="${L}" x2="${W - R}" y1="${Y(s)}" y2="${Y(s)}"/><text x="${L - 8}" y="${Y(s) + 4}" text-anchor="end">${s * 100}%</text>`; });
    const th = [[0.6, UI.lineRepro, "var(--ok)"], [0.3, UI.linePartial, "var(--warn)"]].map(([s, l, c]) => `<line x1="${L}" x2="${W - R}" y1="${Y(s)}" y2="${Y(s)}" style="stroke:var(--border-strong)" stroke-dasharray="5 4" stroke-width="1.2"/><text x="${W - R - 4}" y="${Y(s) - 5}" text-anchor="end" style="fill:var(--text-3);font-size:12px;font-weight:500">${l}</text>`).join("");
    const dotsSvg = pts.slice().sort((a, b) => wosOf(a) - wosOf(b)).map((c) => {
      const x = X(wosOf(c)), y = Y(scoreOf(c));
      const tip = `${c.meta.label || c.key}\n${c.title_zh || c.meta.title || ""}\n${leafZh(leafOf(c))} · ${VERDICT[c.final] || c.final} · ${UI.score} ${pct(scoreOf(c))}${c.best && c.best.n ? `（${c.best.n_ok}/${c.best.n} 条）` : ""}\n${UI.wos} ${thousands(wosOf(c))}${wosDate ? "（截至 " + wosDate + "）" : ""}`;
      return `<a href="#/paper/${encodeURIComponent(c.key)}"><circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="5.5" style="fill:${VCOLOR[c.final] || "var(--accent)"};stroke:var(--surface)" stroke-width="1.5" opacity=".85" data-t="${esc(tip)}"/></a>`;
    }).join("");
    return `<div class="chart-box" style="position:relative"><svg class="chart" viewBox="0 0 ${W} ${H}">${g}
      <line class="axis" x1="${L}" x2="${W - R}" y1="${H - B}" y2="${H - B}"/><line class="axis" x1="${L}" x2="${L}" y1="${T}" y2="${H - B}"/>${th}${dotsSvg}
      <text x="${(L + W - R) / 2}" y="${H - 8}" text-anchor="middle" class="ax-t">${esc(UI.dScatterX(wosDate))}</text>
      <text transform="translate(13 ${(T + H - B) / 2}) rotate(-90)" text-anchor="middle" class="ax-t">${esc(UI.dScatterY)}</text></svg><div class="chart-tip" hidden></div></div>`;
  }
  // residual vs iteration, log y axis; series: [{name, color, ys:[...]}]
  function lineChart(series, xTitle, yTitle) {
    const W = 640, H = 260, L = 66, R = 16, T = 14, B = 42;
    const all = series.flatMap((s) => s.ys.filter((v) => isNum(v) && v > 0));
    if (!all.length) return "";
    const lo = Math.floor(Math.log10(Math.min(...all))), hi = Math.ceil(Math.log10(Math.max(...all)));
    const span = Math.max(1, hi - lo);
    const nmax = Math.max(2, ...series.map((s) => s.ys.length));
    const X = (i) => L + (i / (nmax - 1)) * (W - L - R);
    const Y = (v) => T + (1 - (Math.log10(v) - lo) / span) * (H - T - B);
    let g = "";
    const step = Math.max(1, Math.ceil(span / 6));
    for (let k = lo; k <= hi; k += step) g += `<line class="gridl" x1="${L}" x2="${W - R}" y1="${Y(Math.pow(10, k))}" y2="${Y(Math.pow(10, k))}"/><text x="${L - 6}" y="${Y(Math.pow(10, k)) + 4}" text-anchor="end">1e${k}</text>`;
    const xs = Math.max(1, Math.ceil((nmax - 1) / 10));
    for (let i = 0; i < nmax; i += xs) g += `<text x="${X(i)}" y="${H - B + 16}" text-anchor="middle">${i + 1}</text>`;
    const lines = series.map((s) => {
      const p = s.ys.map((v, i) => (isNum(v) && v > 0 ? [X(i), Y(v), v, i] : null)).filter(Boolean);
      if (!p.length) return "";
      return `<polyline fill="none" style="stroke:${s.color}" stroke-width="1.8" points="${p.map((q) => q[0].toFixed(1) + "," + q[1].toFixed(1)).join(" ")}"/>` +
        p.map((q) => `<circle cx="${q[0].toFixed(1)}" cy="${q[1].toFixed(1)}" r="3.2" style="fill:${s.color};stroke:var(--surface)" stroke-width="1" data-t="${esc(`${s.name}\n第 ${q[3] + 1} 次迭代：${num(q[2])}`)}"/>`).join("");
    }).join("");
    return `<div class="chart-box" style="position:relative"><svg class="chart" viewBox="0 0 ${W} ${H}">${g}
      <line class="axis" x1="${L}" x2="${W - R}" y1="${H - B}" y2="${H - B}"/><line class="axis" x1="${L}" x2="${L}" y1="${T}" y2="${H - B}"/>${lines}
      <text x="${(L + W - R) / 2}" y="${H - 6}" text-anchor="middle" class="ax-t">${esc(xTitle)}</text>
      <text transform="translate(13 ${(T + H - B) / 2}) rotate(-90)" text-anchor="middle" class="ax-t">${esc(yTitle)}</text></svg><div class="chart-tip" hidden></div>
      <div class="legend" style="margin-top:6px">${series.map((s) => `<span><i style="background:${s.color}"></i>${esc(s.name)}</span>`).join("")}</div></div>`;
  }


  // =========================================================================================
  // shell: theme, nav, status pill
  // =========================================================================================
  function setThemeIcon() { const dark = document.documentElement.getAttribute("data-theme") === "dark"; $("#theme-btn").innerHTML = icon(dark ? "sun" : "moon"); }
  $("#theme-btn").addEventListener("click", () => {
    const t = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", t);
    try { localStorage.setItem("ai4r-v2-theme", t); } catch (e) { /* ignore */ }
    setThemeIcon();
  });
  setThemeIcon();

  async function refreshStatus() {
    try {
      const o = await api("/api/overview");
      state.overview = o;
      $("#demo-banner").hidden = !o.demo;
    } catch (e) { /* the banner simply stays hidden */ }
  }
  setInterval(refreshStatus, 60000);

  // KPI numbers computed on the display set
  function kpis(disp) {
    const n = disp.length, c = { reproduced: 0, partial: 0, failed: 0 };
    disp.forEach((x) => { c[x.final] = (c[x.final] || 0) + 1; });
    const ies = disp.filter(iesOk).length;
    return { n, c, ies, rate: n ? c.reproduced / n : null, rateP: n ? (c.reproduced + c.partial) / n : null };
  }

  // =========================================================================================
  // HOME (hero + agent composer + typical cases)
  // =========================================================================================
  const SUGGEST = UI.suggest;
  const STAGES = [["统筹", ["目标解析智能体", "任务统筹智能体"]], ["执行", ["环境诊断智能体", "算法生成智能体", "约束映射智能体"]], ["校验", ["合规校验智能体", "算法迁移智能体"]]];
  const AGENT7 = {
    "目标解析智能体": ["target", "把论文或工程问题转为结构化任务：计算类型、目标电网、输入数据、运行条件、物理约束与评价标准。"],
    "任务统筹智能体": ["layers", "构建任务依赖图，安排检索、生成、映射、迁移与校验的顺序和计算资源；校验未通过时重新规划。"],
    "环境诊断智能体": ["cpu", "运行前检查软件与依赖版本、程序接口、数据完整性、单位基准和求解器参数。"],
    "算法生成智能体": ["spark", "检索并研读论文，提取公式、迭代步骤与收敛判据，生成代码并复现原算例。"],
    "约束映射智能体": ["net", "建立论文算法与目标电网在变量、单位基准、拓扑、设备和假设上的对应关系。"],
    "合规校验智能体": ["shield", "独立重算平衡残差并用其他求解器对照，完成四级评价，防止改动原始条件和评价标准。"],
    "算法迁移智能体": ["wrench", "保留算法核心模型与迭代逻辑，适配目标电网并完成计算。"],
  };
  const stageOf = (a) => (STAGES.find(([, as]) => as.includes(String(a || "").split("（")[0])) || [""])[0];
  // runs recorded before the seven-agent framework used four role names
  const AGENT_OLD = { "总控智能体": "任务统筹智能体", "知识智能体": "算法生成智能体", "文献智能体": "算法生成智能体", "求解智能体": "算法生成智能体", "审查智能体": "合规校验智能体" };
  const agentZh = (n, step) => { const [a, rest] = String(n || "").split("（"); const b = step === "analyze" ? "目标解析智能体" : AGENT_OLD[a] || a; return b + (rest ? "（" + rest : ""); };
  const LEVELS = [["任务与模型一致性", "研究对象、工况、输入与输出是否与任务一致"], ["算法逻辑合理性", "方程、迭代步骤与收敛判据是否与原方法一致"], ["数值计算可靠性", "平衡残差、收敛过程与独立求解器对照"], ["电网物理可行性", "节点电压、机组出力、支路潮流及气压、温度等运行限值"]];
  async function pageHome(_, g) {
    view.innerHTML = `
      <section class="hero"><div class="hero-in fade-in">
        <h1>${esc(UI.heroTitle)}<span class="sub">${(([a, b]) => b === undefined ? esc(a) : `<span class="ib">${esc(a)}</span><span class="ib">电力系统${esc(b)}</span>`)(UI.heroSub.split("电力系统"))}</span></h1>
        <div class="mode-tabs" id="mode-tabs" role="tablist">${UI.modeTabs.map(([id, lab, tip]) => `<button type="button" role="tab" data-mode="${id}" data-tip="${esc(tip)}">${icon(id === "solve" ? "target" : "fileText", "sm")}<b>${esc(lab)}</b></button>`).join("")}</div>
        <form class="composer" id="composer" autocomplete="off">
          <div class="drop-overlay"><div class="in">${icon("cloud")}<span>松开即可添加论文与数据文件</span><small>论文 PDF（先由 MinerU 转为文本）· Markdown / TeX / Word · 数据（csv / xlsx / mat / json…）· 代码（.m / .py…）· 压缩包 · 文件夹</small></div></div>
          <div class="attach-row" id="attach-row"></div>
          <textarea id="prompt" rows="3" placeholder="${esc(UI.composerPh)}"></textarea>
          <div class="composer-bar">
            <input type="file" id="file-input" multiple hidden>
            <button type="button" class="cbtn icon-only" id="clip-btn" data-tip="附加论文与数据（可多选）" aria-label="附加文件">${icon("clip")}</button>
            <div style="position:relative" id="model-wrap"><button type="button" class="cbtn lab" id="model-btn" data-tip="选择模型厂商与模型，并填写自己的 API Key">${icon("cpu", "sm")}<span class="ck">模型</span><span class="cv" id="model-label">请选择</span>${icon("chevD", "caret")}</button></div>
            <div style="position:relative"><button type="button" class="cbtn lab" id="effort-btn" data-tip="推理强度：中（默认，与论文库复现设置一致）">${icon("activity", "sm")}<span class="ck">推理强度</span><span class="cv" id="effort-label">中</span>${icon("chevD", "caret")}</button></div>
            <div style="position:relative" hidden><button type="button" class="cbtn" id="mode-btn" data-tip="复现轮次：盲复现 2 轮 · 对照数值 2 轮 · 补充条件 1–2 轮"><span class="ladder-mini"><i style="background:var(--tierA)"></i><i style="background:var(--tierB)"></i><i style="background:var(--tierC)"></i></span><span id="mode-label">轮次 A2·B2·C1–2</span>${icon("chevD", "caret")}</button></div>
            <div style="position:relative" id="parse-wrap"><button type="button" class="cbtn lab" id="parse-btn" data-tip="PDF 解析：把上传的论文 PDF 转为文本，供智能体阅读">${icon("fileText", "sm")}<span class="ck">PDF 解析</span><span class="cv" id="parse-label">MinerU</span>${icon("chevD", "caret")}</button></div>
            <div style="position:relative" id="scope-wrap" hidden><button type="button" class="cbtn lab" id="scope-btn" data-tip="${esc(UI.solveScope[0][2])}">${icon("search", "sm")}<span class="ck">检索范围</span><span class="cv" id="scope-label">${esc(UI.solveScope[0][1])}</span>${icon("chevD", "caret")}</button></div>
            <button type="submit" class="send" id="send-btn" disabled aria-label="${UI.sendKey}" title="⌘/Ctrl + Enter ${UI.sendKey}">${icon("up")}</button>
          </div>
        </form>
        <div class="composer-hint"><span id="composer-hint-text">${esc(UI.composerHint)}</span><span class="nowrap"><kbd class="mono">⌘/Ctrl</kbd> + <kbd class="mono">Enter</kbd> ${UI.sendKey}</span></div>
        <div class="suggest-h"><b>${esc(UI.suggestTitle)}</b></div>
        <div class="suggest">${SUGGEST.map((s, i) => `<button type="button" data-s="${i}"><b>${esc(s[0])}</b><small>${esc(s[1])}</small></button>`).join("")}</div>
      </div></section>
      <section class="home-sec"><a class="stg-home" href="#/method" aria-label="三阶段七智能体协同框架">${stageStrip()}</a></section>
      <section class="home-sec"><div class="sec-head"><h2>工程问题求解案例</h2></div><div id="solve-cases"><div class="card"><div class="skel" style="height:160px"></div></div></div></section>
      <section class="home-sec"><div class="sec-head"><h2>${esc(UI.casesTitle)}</h2></div><div id="cases"><div class="card"><div class="skel" style="height:160px"></div></div></div></section>
      <section class="home-sec"><div class="sec-head"><h2>使用方式</h2></div>${usageModes("web")}</section>`;
    wireComposer();
    try {
      const [cards] = await Promise.all([loadCards(), loadMeta()]);
      if (!live(g)) return;
      loadCases(g, 1);
      loadSolveCases(g);
    } catch (e) { const el = $("#cases"); if (live(g) && el) el.innerHTML = errorBox(e); }
  }
  const CASE_PER = 6, CASE_SHOW = 6;  // 小老师 11-27：只列 4–8 个典型案例；展示集已按类别轮排，取前 6 个（每类一篇）
  async function loadCases(g, page) {
    const box = $("#cases"); if (!box) return;
    if (!state.cases) { try { state.cases = await api("/api/v2/showcase"); } catch (e) { if (live(g)) box.innerHTML = errorBox(e); return; } }
    if (!live(g) || !$("#cases")) return;
    const all = (state.cases || []).slice(0, CASE_SHOW);
    if (!all.length) { box.innerHTML = empty("image", UI.caseNone, ""); return; }
    const n = Math.max(1, Math.ceil(all.length / CASE_PER)); page = Math.min(Math.max(1, page), n);
    const list = pageSlice(all, page, CASE_PER);
    box.innerHTML = `<div class="case-grid">${list.map((c) => `
      <a class="card hover case-card fade-in" href="#/paper/${encodeURIComponent(c.key)}">
        <div class="case-cls"><span>${esc(c.leaf ? leafZh(c.leaf) : c.leaf_zh === "概率能流" ? leafZh("probabilistic") : (c.leaf_zh || ""))}</span></div>
        <div class="case-pair">
          <figure><img loading="lazy" src="${esc(fileUrl(c.key, c.orig))}" alt="${esc(UI.caseOrig)}"><figcaption><b class="lab-orig">${esc(UI.caseOrig)}</b>${c.orig_label ? " · " + esc(c.orig_label) : ""}</figcaption></figure>
          <figure><img loading="lazy" src="${esc(fileUrl(c.key, c.repro))}" alt="${esc(UI.caseRepro)}"><figcaption><b class="lab-repro">${esc(UI.caseRepro)}</b></figcaption></figure>
        </div>
        <div class="case-t">${esc(c.title || c.key)}</div>
        <div class="case-m">${esc([((cache.cards || []).find((x) => x.key === c.key) || { meta: {} }).meta.label || c.label, c.venue].filter(Boolean).join(" · "))}</div>
        <div class="case-f">${verdictBadge(c.final)}${c.tier && c.final === "reproduced" ? tierTag(c.tier) : ""}${isNum(c.wos) ? `<span class="spacer"></span><span class="faint" style="font-size:12px" data-tip="${esc(UI.wosAsOf(META().wos_date))}">引用 ${thousands(c.wos)}</span>` : c.cite && isNum(c.cite.n) ? `<span class="spacer"></span><span class="faint" style="font-size:12px" data-tip="${esc(citeTip(c.cite))}">引用 ${citeNum(c.cite)}</span>` : ""}</div></a>`).join("")}</div>
      ${all.length > CASE_PER ? pager("cases", all.length, page, CASE_PER, UI.caseTotal) : ""}`;
    wirePager(box, "cases", (p) => { loadCases(g, p); const h = $("#cases"); if (h) h.closest("section").scrollIntoView({ behavior: "smooth", block: "start" }); });
  }
  function actIcon(t) { t = t || ""; if (/→ reproduced|完成：rep|复现成功/.test(t)) return "check"; if (/失败|failed|错误/.test(t)) return "alert"; if (/IES134/.test(t)) return "net"; if (/prep/.test(t)) return "book"; return "activity"; }
  function jobRow(j) {
    const st = j.state === "failed" ? "failed" : j.state === "done" ? (j.paper && j.paper.final) || "done" : j.state === "queued" ? "queued" : "running";
    const lab = j.state === "failed" ? "失败" : j.state === "done" ? (j.paper ? j.paper.label_zh : "已完成") : j.state === "queued" ? "排队中" : "进行中";
    const cur = (j.pipeline || []).filter((p) => p.state === "running").map((p) => p.label_zh)[0];
    return `<a class="list-item" href="#/jobs/${encodeURIComponent(j.id)}"><span class="ico">${icon(j.ext === ".md" ? "fileText" : "file")}</span>
      <span class="grow"><div class="t">${esc(j.title || j.filename)}</div><div class="s">${esc(j.prompt || "（无附加说明）")}</div></span>
      <span style="text-align:right"><div>${badge(st, lab)}</div><div class="s faint" style="font-size:12px;margin-top:3px">${cur ? esc(cur) + " · " : ""}${rel(j.created)}</div></span></a>`;
  }

  // ---- attachments: the paper plus supplementary data, code and archives --------------------
  const MINERU_LS = "ai4r-mineru-key";  // only when the user ticks 「在本浏览器记住」
  const PAPER_EXT = ["pdf", "md", "markdown", "tex", "docx", "txt", "html", "htm"];
  const ARCHIVE_RE = /\.(zip|tar|tgz|tbz2|txz|gz|7z|rar|tar\.gz|tar\.bz2|tar\.xz)$/i;
  const DATA_EXT = ("csv tsv txt dat json jsonl xml yaml yml toml ini cfg log xlsx xlsm xls ods parquet feather arrow sqlite db sql mat npy npz h5 hdf5 hdf nc pkl pickle " +
    "m py ipynb r jl gms gdx mod run lp mps ampl c cpp h java js ts sh f90 f slx mdl fmu mo tex bib md raw dyr cdf epc pwf dss bus aux glm inp cas uct " +
    "pdf docx doc pptx rtf odt html htm png jpg jpeg gif svg tif tiff bmp webp eps markdown").split(" ");
  const SUPP_RE = /(supp|appendix|annex|si[_\-. ]|supplement|附录|补充)/i;
  const extOf = (n) => { const m = /\.(tar\.(gz|bz2|xz))$/i.exec(n); return (m ? m[1] : (n.split(".").length > 1 ? n.split(".").pop() : "")).toLowerCase(); };
  const kindOf = (n) => ARCHIVE_RE.test(n) ? "archive" : DATA_EXT.includes(extOf(n)) ? "file" : "unknown";
  const FT_COLOR = { pdf: "", md: "md", markdown: "md", tex: "tex", docx: "doc", doc: "doc", archive: "zip", data: "data", code: "code", img: "img" };
  function ftClass(n) {
    const e = extOf(n);
    if (ARCHIVE_RE.test(n)) return "zip";
    if (FT_COLOR[e] !== undefined) return FT_COLOR[e];
    if (/^(csv|tsv|xlsx|xlsm|xls|ods|json|jsonl|xml|dat|mat|npy|npz|h5|hdf5|nc|parquet|txt|raw|cdf|dss|sqlite|db)$/.test(e)) return "data";
    if (/^(py|m|ipynb|r|jl|gms|mod|c|cpp|java|js|ts|sh|mo|slx|mdl)$/.test(e)) return "code";
    if (/^(png|jpg|jpeg|gif|svg|tif|tiff|bmp|webp|eps)$/.test(e)) return "img";
    return "data";
  }
  // files and folders dropped on the page (folders are walked; paths are kept for supplementary files)
  function collectDrop(dt) {
    const items = Array.from((dt && dt.items) || []);
    const entries = items.map((it) => (it.webkitGetAsEntry ? it.webkitGetAsEntry() : null)).filter(Boolean);
    if (!entries.length) return Promise.resolve(Array.from((dt && dt.files) || []).map((f) => ({ file: f, path: f.name })));
    const out = [];
    const walk = (en, prefix) => new Promise((res) => {
      if (en.isFile) en.file((f) => { out.push({ file: f, path: prefix + f.name }); res(); }, () => res());
      else if (en.isDirectory) {
        const rd = en.createReader(), all = [];
        const more = () => rd.readEntries((batch) => { if (!batch.length) Promise.all(all.map((c) => walk(c, prefix + en.name + "/"))).then(res); else { all.push(...batch); more(); } }, () => res());
        more();
      } else res();
    });
    return Promise.all(entries.map((en) => walk(en, ""))).then(() => out);
  }

  function wireComposer() {
    const form = $("#composer"), ta = $("#prompt"), fi = $("#file-input"), send = $("#send-btn");
    let atts = [], main = -1, model = null;  // atts: [{file, path}]
    const ROUNDS_DEFAULT = { A: 2, B: 2, C: 1, Cb: 1 };
    const rounds = Object.assign({}, ROUNDS_DEFAULT);
    const shortModel = (lab) => String(lab || "").replace(/^Codex\s*·\s*GPT/, "ChatGPT").replace(/^Codex\s*·\s*/, "").replace(/（Anthropic 兼容）/, "");
    const setModelLabel = (m) => { $("#model-label").textContent = shortModel(m.label); $("#model-btn").setAttribute("data-tip", "模型：" + m.label + (needsKey(m) ? "（需填写 API Key）" : "")); };
    const cRange = () => `${rounds.C}${rounds.Cb ? "–" + (rounds.C + rounds.Cb) : ""}`;
    const modeFull = () => `复现轮次：盲复现 ${rounds.A} 轮 · 开放原文结果 ${rounds.B} 轮 · 补充条件 ${cRange()} 轮（A = 盲复现，B = 开放原文结果，C = 补充算例条件）`;
    const modeLabel = () => { const b = $("#mode-btn"); if (b) b.setAttribute("data-tip", modeFull()); return `轮次 A${rounds.A}·B${rounds.B}·C${cRange()}`; };
    const cfgP = state.config ? Promise.resolve(state.config) : api("/api/config").then((c) => (state.config = c)).catch(() => null);
    // PDF parser: the server MinerU, or the user's own MinerU API key (sent with the upload, never shown back)
    const parse = { via: "api", key: "", remember: false };
    try { const k = localStorage.getItem(MINERU_LS); if (k) Object.assign(parse, { via: "api", key: k, remember: true }); } catch (e) { /* ignore */ }
    const PARSE_LAB = { api: ["MinerU", "PDF 转文本：使用自己的 MinerU API Key（mineru.net 免费申请）"], server: ["本地部署服务器", "PDF 转文本：本地部署服务器上的 MinerU（本地部署服务器可用）"], none: ["不解析", "不上传 PDF：论文以 Markdown / LaTeX / Word 提供"] };
    const parseLabel = () => { const l = PARSE_LAB[parse.via] || PARSE_LAB.api; $("#parse-label").textContent = parse.via === "api" && parse.key ? "MinerU · 已填 Key" : l[0]; $("#parse-btn").setAttribute("data-tip", l[1]); };
    parseLabel();
    const saveKey = () => { try { if (parse.remember && parse.via === "api" && parse.key) localStorage.setItem(MINERU_LS, parse.key); else localStorage.removeItem(MINERU_LS); } catch (e) { /* ignore */ } };
    // reasoning effort: default from the server config (same as the batch runs)
    let effortDef = "medium", effort = "medium";
    const effortLab = (id) => (UI.effort.find((x) => x[0] === id) || UI.effort[1])[1];
    const effortLabel = () => { $("#effort-label").textContent = effortLab(effort); $("#effort-btn").setAttribute("data-tip", `${UI.effortTitle}：${effortLab(effort)}${effort === effortDef ? UI.effortDefault : ""}`); };
    // the visitor's own model key (needs_key models); kept in memory, in localStorage only when ticked
    const AGENT_LS = (prov) => "ai4r-agent-key:" + (prov || "custom");
    const agent = { key: "", base: "", name: "", remember: false };
    const modelOf = (id) => ((state.config && state.config.models) || []).find((m) => m.id === id) || null;
    const needsKey = (m) => !!m && (m.needs_key != null ? !!m.needs_key : m.provider !== "codex");
    const loadAgent = (m) => {
      Object.assign(agent, { key: "", base: (m && m.base_url) || "", name: "", remember: false });
      if (!m) return;
      try { const v = JSON.parse(localStorage.getItem(AGENT_LS(m.provider)) || "null"); if (v && v.key) Object.assign(agent, { key: v.key, base: v.base || agent.base, name: v.name || "", remember: true }); } catch (e) { /* ignore */ }
    };
    const saveAgent = (m) => { try { if (!m) return; if (agent.remember && agent.key) localStorage.setItem(AGENT_LS(m.provider), JSON.stringify({ key: agent.key, base: m.custom ? agent.base : "", name: m.custom ? agent.name : "" })); else localStorage.removeItem(AGENT_LS(m.provider)); } catch (e) { /* ignore */ } };
    const maskKey = (k) => (k && k.length > 8 ? `${k.slice(0, 3)}…${k.slice(-4)}` : "…");
    cfgP.then((c) => {
      if (!c) return;
      const m = (c.models || []).find((x) => x.id === c.default_model) || (c.models || [])[0];
      if (m) { model = m.id; setModelLabel(m); loadAgent(m); }
      effortDef = c.effort_default || c.effort_code || "medium";
      if (!UI.effort.some((x) => x[0] === effortDef)) effortDef = "medium";
      effort = effortDef; effortLabel();
      if (c.server_parse && !parse.key) { parse.via = "server"; parseLabel(); }
    });
    const autosize = () => { ta.style.height = "auto"; ta.style.height = Math.min(280, ta.scrollHeight) + "px"; };
    const hasArchive = () => atts.some((a) => kindOf(a.path) === "archive");
    let exampleN = 0, exampleWait = false;
    let mode = "repro", scope = "auto";  // "solve" = 方法检索与求解 (the fifth quick input)
    const update = () => { send.disabled = exampleWait ? true : mode === "solve" ? ta.value.trim().length < 8 : !(main >= 0 || hasArchive()); };
    const setMode = (m) => {
      mode = m;
      const solve = m === "solve";
      form.classList.toggle("solve-mode", solve);
      $("#composer-hint-text").textContent = solve ? UI.solveHint : UI.composerHint; $("#scope-wrap").hidden = !solve;
      $("#clip-btn").dataset.tip = solve ? UI.solveHint : "附加论文与数据（可多选）";
      ta.placeholder = solve ? UI.solvePh : UI.composerPh;
      $$(".suggest, .suggest-h").forEach((b) => { b.hidden = !solve; });
      $$("#mode-tabs button").forEach((b) => { const on = b.dataset.mode === m; b.classList.toggle("on", on); b.setAttribute("aria-selected", on ? "true" : "false"); });
      update();
    };
    $$("#mode-tabs button").forEach((b) => b.addEventListener("click", () => { if (b.dataset.mode !== mode) { setMode(b.dataset.mode); atts = atts.filter((a) => !a.example); exampleN += 1; $$(".suggest button").forEach((x) => x.classList.remove("on")); main = -1; pickMain(); render(); ta.value = ""; autosize(); ta.focus(); } }));
    ta.addEventListener("input", () => { autosize(); update(); });
    ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); if (!send.disabled) form.requestSubmit(); } });
    function pickMain() {
      if (main >= 0 && atts[main] && PAPER_EXT.includes(extOf(atts[main].path))) return;
      const idx = (pred) => atts.findIndex(pred);
      main = idx((a) => extOf(a.path) === "pdf" && !SUPP_RE.test(a.file.name));
      if (main < 0) main = idx((a) => extOf(a.path) === "pdf");
      if (main < 0) main = idx((a) => ["md", "markdown", "tex", "docx", "html", "htm"].includes(extOf(a.path)) && !a.path.includes("/"));
      if (main < 0) main = idx((a) => extOf(a.path) === "txt" && !a.path.includes("/"));
    }
    function render() {
      const row = $("#attach-row");
      if (!atts.length) { row.innerHTML = ""; update(); return; }
      const total = atts.reduce((s, a) => s + a.file.size, 0);
      const solve = mode === "solve";
      const chip = (a, i) => {
        const isMain = !solve && i === main, e = extOf(a.path), arc = kindOf(a.path) === "archive";
        const role = isMain ? `<span class="role main">论文正文</span>` : `<span class="role">${arc ? "压缩包 · 将解压" : solve ? (PAPER_EXT.includes(e) && e !== "txt" ? "论文资料" : "算例数据") : "补充材料"}</span>`;
        const how = isMain ? (e === "pdf" ? "MinerU 解析" : e === "docx" ? "转为 Markdown" : "直接登记") : solve ? "" : arc ? "解压后提供给复现 AI" : e === "pdf" ? "也将解析" : "提供给复现 AI";
        const canMain = !solve && !isMain && PAPER_EXT.includes(e) && !a.path.includes("/");
        return `<div class="file-chip ${isMain ? "is-main" : ""}" data-i="${i}"><span class="ft ${ftClass(a.path)}">${esc((arc ? "zip" : e || "file").slice(0, 4).toUpperCase())}</span><span style="min-width:0"><div class="nm" title="${esc(a.path)}">${esc(a.path)}</div><div class="sz">${role}${bytes(a.file.size)}${how ? " · " + how : ""}${canMain ? ` · <button type="button" class="linkish" data-main="${i}">设为论文</button>` : ""}</div></span><button type="button" class="x" data-x="${i}" aria-label="移除">${icon("x", "sm")}</button><i class="prog"></i></div>`;
      };
      const ordered = atts.map((a, i) => i).sort((a, b) => (b === main) - (a === main));
      row.innerHTML = ordered.map((i) => chip(atts[i], i)).join("") +
        (atts.length > 1 ? `<div class="attach-sum">${icon("layers", "sm")}${atts.length} 个文件 · ${bytes(total)}${!solve && main < 0 ? " · 将从压缩包中寻找论文正文" : ""}<button type="button" class="linkish" id="att-clear">全部移除</button></div>` : "");
      update();
    }
    function addFiles(list) {
      const max = ((state.config && state.config.max_mb) || 300) * 1048576;
      const bad = [];
      for (const it of list) {
        const f = it.file || it, path = (it.path || f.name).replace(/^\/+/, "");
        if (/(^|\/)(\.DS_Store|Thumbs\.db)$|(^|\/)__MACOSX\//.test(path) || path.split("/").some((p) => p.startsWith("._"))) continue;
        if (kindOf(path) === "unknown") { bad.push(path); continue; }
        if (atts.some((a) => a.path === path && a.file.size === f.size)) continue;
        atts.push({ file: f, path, example: !!it.example });
      }
      if (bad.length) toast(`已忽略不支持的文件：${bad.slice(0, 3).join("，")}${bad.length > 3 ? ` 等 ${bad.length} 个` : ""}`, "err");
      if (atts.length > 60) { atts = atts.slice(0, 60); toast("单次最多上传 60 个文件，文件较多时请先压缩后上传", "err"); }
      const total = atts.reduce((s, a) => s + a.file.size, 0);
      if (total > max) toast(`总大小 ${bytes(total)} 超过上限 ${Math.round(max / 1048576)} MB，请压缩或分开上传`, "err");
      pickMain(); render(); ta.focus();
    }
    $("#attach-row").addEventListener("click", (e) => {
      const x = e.target.closest("[data-x]"), m = e.target.closest("[data-main]");
      if (x) { const i = +x.dataset.x; atts.splice(i, 1); if (main === i) main = -1; else if (main > i) main--; pickMain(); render(); }
      if (m) { main = +m.dataset.main; render(); }
      if (e.target.closest("#att-clear")) { atts = []; main = -1; render(); }
    });
    $("#clip-btn").addEventListener("click", () => fi.click());
    fi.addEventListener("change", () => { addFiles(Array.from(fi.files || []).map((f) => ({ file: f, path: f.name }))); fi.value = ""; });
    let depth = 0;
    form.addEventListener("dragenter", (e) => { e.preventDefault(); depth++; form.classList.add("drag"); });
    form.addEventListener("dragleave", () => { depth = Math.max(0, depth - 1); if (!depth) form.classList.remove("drag"); });
    form.addEventListener("drop", () => { depth = 0; form.classList.remove("drag"); });
    state.attach = addFiles;  // the global drop handler attaches files dropped anywhere on the home page
    if (state.pendingFiles) { const f = state.pendingFiles; state.pendingFiles = null; addFiles(f); }
    $$(".suggest button").forEach((b) => b.addEventListener("click", () => {
      const sg = SUGGEST[+b.dataset.s];
      setMode("solve"); ta.value = sg[4]; autosize(); exampleWait = true; update(); ta.focus();
      $$(".suggest button").forEach((x) => x.classList.toggle("on", x === b));
      atts = atts.filter((a) => !a.example); main = -1; pickMain(); render();
      exampleN += 1;
      const want = exampleN;
      Promise.all(sg[3].map(async (n) => {
        const r = await fetch(`/v2/data/examples/${sg[2]}/${n}`);
        if (!r.ok) throw new Error(String(r.status));
        return { path: n, example: true, file: new File([await r.blob()], n, { type: "text/csv" }) };
      })).then((fs) => { if (want !== exampleN || !form.isConnected) return; exampleWait = false; addFiles(fs); update(); })
        .catch(() => { if (want !== exampleN || !form.isConnected) return; exampleWait = false; ta.value = ""; b.classList.remove("on"); autosize(); update(); toast("算例数据加载失败，请重新点击", "err"); });
    }));
    if (state.reproMode) { state.reproMode = false; setMode("repro"); } else setMode("solve");
    $("#scope-btn").addEventListener("click", (e) => {
      e.preventDefault(); const had = $("#scope-menu"); $$(".menu", form).forEach((m) => m.remove()); if (had) return;
      const menu = document.createElement("div"); menu.className = "menu wide"; menu.id = "scope-menu";
      menu.innerHTML = `<div class="mh">检索范围</div>` + UI.solveScope.map(([id, lab, hint]) => `<div class="mi" data-v="${id}"><span class="chk">${id === scope ? icon("check", "sm") : ""}</span><span class="ef"><b>${esc(lab)}</b><small>${esc(hint)}</small></span></div>`).join("");
      $("#scope-btn").parentNode.appendChild(menu);
      menu.addEventListener("click", (ev) => {
        ev.stopPropagation(); const it = ev.target.closest(".mi"); if (!it) return; scope = it.dataset.v;
        const sc = UI.solveScope.find((x) => x[0] === scope); $("#scope-label").textContent = sc[1]; $("#scope-btn").setAttribute("data-tip", sc[2]); menu.remove();
      });
    });

    const closeMenus = () => $$(".menu", form).forEach((m) => m.remove());
    $("#model-btn").addEventListener("click", async (e) => {
      e.preventDefault(); const had = $("#model-menu"); closeMenus(); if (had) return;
      const c = await cfgP; const models = (c && c.models) || [];
      const menu = document.createElement("div"); menu.className = "menu"; menu.id = "model-menu";
      menu.className = "menu wide";
      const cur = () => models.find((m) => m.id === model);
      const panel = () => {
        const m = cur();
        if (!needsKey(m) && !(m && m.platform_key)) return "";
        return `<div class="parse-key agent-key">
          <label class="pk-l">${icon("key", "sm")}${esc(((((c && c.vendors) || []).find((x) => x.id === m.vendor) || {}).label || m.label).replace(/（.*?）/, ""))} 的 API Key</label>
          <input type="password" id="agent-key" placeholder="${esc(m.platform_key ? UI.modelKeyOptPh : (((c && c.vendors) || []).find((x) => x.id === m.vendor) || {}).key_hint || UI.modelKeyPh)}" autocomplete="off" spellcheck="false" value="${esc(agent.key)}">
          ${m.custom ? `<input type="text" id="agent-base" placeholder="${esc(UI.modelBasePh)}" autocomplete="off" spellcheck="false" value="${esc(agent.base)}"><input type="text" id="agent-name" placeholder="${esc(UI.modelNamePh)}" autocomplete="off" spellcheck="false" value="${esc(agent.name)}">` : ""}
          <div class="pk-row"><label><input type="checkbox" id="agent-remember" ${agent.remember ? "checked" : ""}>${UI.modelRemember}</label></div>
          <small>${esc(UI.modelKeyNote)}</small></div>`;
      };
      // vendors from the server catalog; an older config without one gets a vendor per model group
      const vendors = (c && c.vendors && c.vendors.length) ? c.vendors : [...new Set(models.map((m) => m.group || "模型"))].map((g) => ({ id: "g:" + g, label: g, group: g }));
      const vOf = (m) => (m && (m.vendor || (c && c.vendors && c.vendors.length ? "" : "g:" + (m.group || "模型")))) || "";
      let vsel = vOf(cur()) || (vendors[0] && vendors[0].id);
      const GROUPS = ["国内", "国外", "自定义通用", "本地部署"];
      const draw = () => {
        const v = vendors.find((x) => x.id === vsel) || vendors[0] || {};
        const vm = models.filter((m) => vOf(m) === v.id);
        const groups = [...GROUPS.filter((g) => vendors.some((x) => x.group === g)), ...[...new Set(vendors.map((x) => x.group))].filter((g) => !GROUPS.includes(g))];
        const left = groups.map((g) => `<div class="mg">${esc(g)}</div>` + vendors.filter((x) => x.group === g).map((x) => {
          const on = x.id === vsel, has = models.some((m) => m.id === model && vOf(m) === x.id);
          return `<button type="button" class="mv${on ? " on" : ""}" data-v="${esc(x.id)}"><span>${esc(x.label)}</span>${has ? `<i class="dot"></i>` : `<small>${models.filter((m) => vOf(m) === x.id).length}</small>`}</button>`;
        }).join("")).join("");
        const local = v.id === "local";
        const rows = vm.map((m) => `<div class="mi${m.usable === false ? " dis" : ""}" data-id="${esc(m.id)}"><span class="chk">${m.id === model ? icon("check", "sm") : ""}</span><span class="mi-l">${esc(m.label)}${m.note ? `<small class="mi-s">${esc(m.note)}</small>` : ""}</span>${m.api_model && !local ? `<code class="r">${esc(m.api_model)}</code>` : ""}</div>`).join("");
        const info = local ? `<div class="mm-note">${icon("info", "sm")}<span>Codex CLI 使用运行平台的电脑上已登录的 Codex，只在<a href="#/deploy">下载本项目在本地部署</a>后可用。网页版请选择「OpenAI · Codex」并填写自己的 OpenAI API Key。更多本地 CLI（Claude Code、Kimi CLI 等）正在开发中。</span></div>` : "";
        const getKey = v.console ? `<a class="mm-get" href="${esc(v.console)}" target="_blank" rel="noopener noreferrer">${icon("key", "sm")}获取 ${esc(v.label.replace(/（.*?）/, ""))} API Key</a>` : "";
        menu.innerHTML = `<div class="mm"><div class="mm-v"><div class="mh">模型厂商</div>${left}</div><div class="mm-m"><div class="mh mm-h"><span>${esc(v.label || "模型")}</span>${getKey}</div>${rows}${info}${vm.some((m) => m.id === model) ? panel() : ""}</div></div>`;
        const m = cur(), k = $("#agent-key", menu), b = $("#agent-base", menu), n = $("#agent-name", menu), r = $("#agent-remember", menu);
        if (k) { k.addEventListener("input", () => { agent.key = k.value.trim(); saveAgent(m); }); k.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); closeMenus(); } }); }
        if (b) b.addEventListener("input", () => { agent.base = b.value.trim(); saveAgent(m); });
        if (n) n.addEventListener("input", () => { agent.name = n.value.trim(); saveAgent(m); });
        if (r) r.addEventListener("change", () => { agent.remember = r.checked; saveAgent(m); });
      };
      draw();
      $("#model-btn").parentNode.appendChild(menu);
      menu.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const vb = ev.target.closest(".mv"); if (vb) { vsel = vb.dataset.v; draw(); return; }
        const it = ev.target.closest(".mi"); if (!it) return;
        const m = models.find((x) => x.id === it.dataset.id); if (!m) return;
        if (m.usable === false) { toast("Codex CLI 只在本地部署时可用；网页版请选择 OpenAI · Codex 并填写自己的 API Key"); return; }
        if (m.id !== model) { model = m.id; loadAgent(m); }
        setModelLabel(m);
        if (needsKey(m)) { draw(); const k = $("#agent-key", menu); if (k) k.focus(); } else if (m.platform_key) draw(); else closeMenus();
      });
    });
    $("#mode-btn").addEventListener("click", (e) => {
      e.preventDefault(); const had = $("#mode-menu"); closeMenus(); if (had) return;
      const menu = document.createElement("div"); menu.className = "menu wide"; menu.id = "mode-menu";
      const stepper = (k) => `<span class="stepper" data-k="${k}"><button type="button" data-d="-1" aria-label="减少">−</button><b class="num">${rounds[k]}</b><button type="button" data-d="1" aria-label="增加">+</button></span>`;
      menu.innerHTML = `<div class="mh">三层复现层级（轮数可调，复现成功即停止）</div><div class="ladder">` + ["A", "B", "C"].map((t, i) => `
        ${i ? '<div class="arrow"></div>' : ""}<div class="st"><span class="tier ${t}" style="width:34px;height:28px">${t}</span><span><b>${TIER[t].long}</b><small>${TIER[t].desc}</small></span><span class="rctl">${stepper(t)}<small>轮</small></span></div>`).join("") +
        `<div class="st" style="padding-top:0"><span></span><span><small>补充算例条件层满足以下条件时追加轮次：得分 ≥ 45% 或提升 ≥ 15 个百分点</small></span><span class="rctl">${stepper("Cb")}<small>轮</small></span></div>` +
        `<div class="arrow"></div><div class="st"><span class="tier" style="width:34px;height:28px;background:var(--text-2)">I</span><span><b>工程迁移（IES134）</b><small>复现成功或部分复现后，把方法迁移到工程模型库，检查是否适用</small></span><span class="chip">1 次</span></div></div>` +
        `<div class="mh" style="display:flex;align-items:center;gap:8px;text-transform:none;letter-spacing:0;font-weight:500"><span>默认 盲复现 2 轮 · 开放原文结果 2 轮 · 补充算例条件 1 轮（视效果追加 1 轮）；某层设为 0 即跳过该层</span><span class="spacer"></span><button type="button" class="btn ghost sm" id="rounds-reset">恢复默认</button></div>`;
      const LIM = { A: [0, 5], B: [0, 5], C: [0, 5], Cb: [0, 2] };
      const refresh = () => { $$(".stepper", menu).forEach((st) => { $("b", st).textContent = rounds[st.dataset.k]; }); $("#mode-label").textContent = modeLabel(); };
      menu.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const b = ev.target.closest(".stepper button");
        if (b) {
          const k = b.closest(".stepper").dataset.k, lo = LIM[k][0], hi = LIM[k][1];
          const v = Math.max(lo, Math.min(hi, rounds[k] + Number(b.dataset.d)));
          if (k !== "Cb" && v === 0 && ["A", "B", "C"].filter((x) => x !== k).every((x) => rounds[x] === 0)) { toast("至少保留一层复现"); return; }
          rounds[k] = v; refresh();
        }
        if (ev.target.closest("#rounds-reset")) { Object.assign(rounds, ROUNDS_DEFAULT); refresh(); }
      });
      $("#mode-btn").parentNode.appendChild(menu);
    });
    $("#effort-btn").addEventListener("click", (e) => {
      e.preventDefault(); const had = $("#effort-menu"); closeMenus(); if (had) return;
      const menu = document.createElement("div"); menu.className = "menu wide"; menu.id = "effort-menu";
      menu.innerHTML = `<div class="mh">${UI.effortTitle}</div>` + UI.effort.map(([id, lab, hint]) => `<div class="mi" data-v="${id}"><span class="chk">${id === effort ? icon("check", "sm") : ""}</span><span class="ef"><b>${esc(lab)}</b>${id === effortDef ? `<span class="faint">${UI.effortDefault}</span>` : ""}<small>${esc(hint)}</small></span></div>`).join("");
      $("#effort-btn").parentNode.appendChild(menu);
      menu.addEventListener("click", (ev) => { ev.stopPropagation(); const it = ev.target.closest(".mi"); if (!it) return; effort = it.dataset.v; effortLabel(); closeMenus(); });
    });
    $("#parse-btn").addEventListener("click", async (e) => {
      e.preventDefault(); const had = $("#parse-menu"); closeMenus(); if (had) return;
      const c = (await cfgP) || {};
      const menu = document.createElement("div"); menu.className = "menu wide parse-menu"; menu.id = "parse-menu";
      const opt = (v, label, r) => `<div class="mi" data-v="${v}"><span class="chk">${parse.via === v ? icon("check", "sm") : ""}</span><span class="ef"><b>${label}</b><small>${r}</small></span></div>`;
      menu.innerHTML = `<div class="mh">PDF 解析 · 论文 PDF 先转为文本再交给智能体</div>` +
        opt("api", "MinerU（填写自己的 API Key）", "mineru.net 免费申请；云端解析，约半分钟一篇") +
        (c.server_parse ? opt("server", "本地部署服务器", "本地部署服务器可用") : "") +
        opt("none", "不解析", "论文以 Markdown / LaTeX / Word 上传，无需 PDF 解析") +
        `<div class="parse-key" ${parse.via === "api" ? "" : "hidden"}>
          <input type="password" id="mineru-key" placeholder="粘贴你的 MinerU API Key" autocomplete="off" spellcheck="false" value="${esc(parse.key)}">
          <div class="pk-row"><label><input type="checkbox" id="mineru-remember" ${parse.remember ? "checked" : ""}>在本浏览器记住</label><span class="spacer"></span><a href="https://mineru.net/apiManage" target="_blank" rel="noopener noreferrer">获取 API Key →</a></div>
          <small>平台不提供 PDF 解析额度。密钥随本次任务发送，只用于解析这次上传的 PDF：保存在服务器内存中，不写入磁盘，服务器重启后需重新填写。</small>
        </div>`;
      $("#parse-btn").parentNode.appendChild(menu);
      const box = $(".parse-key", menu), inp = $("#mineru-key", menu), rem = $("#mineru-remember", menu);
      menu.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const it = ev.target.closest(".mi");
        if (!it) return;
        parse.via = it.dataset.v;
        $$(".mi", menu).forEach((x) => { $(".chk", x).innerHTML = x.dataset.v === parse.via ? icon("check", "sm") : ""; });
        box.hidden = parse.via !== "api"; parseLabel(); saveKey();
        if (parse.via === "api") inp.focus(); else closeMenus();
      });
      inp.addEventListener("input", () => { parse.key = inp.value.trim(); saveKey(); parseLabel(); });
      inp.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); closeMenus(); } });
      rem.addEventListener("change", () => { parse.remember = rem.checked; saveKey(); });
      if (parse.via === "api" && !parse.key) inp.focus();
    });
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (mode === "solve") {
        if (exampleWait) { toast("算例数据加载中，请稍候"); return; }
        if (ta.value.trim().length < 8) { toast("请先描述要解决的潮流问题", "err"); return; }
        const sm = modelOf(model);
        if (needsKey(sm) && !agent.key) { toast(UI.modelKeyMissing, "err"); if (!$("#model-menu")) $("#model-btn").click(); return; }
        if (sm && sm.custom && (!agent.base || !agent.name)) { toast(UI.modelCustomMissing, "err"); if (!$("#model-menu")) $("#model-btn").click(); return; }
        if (atts.some((a) => extOf(a.path) === "pdf") && parse.via !== "server" && !parse.key) { toast("附带的 PDF 需要解析为文本：请在「PDF 解析」中填写自己的 MinerU API Key", "err"); if (!$("#parse-menu")) $("#parse-btn").click(); return; }
        send.disabled = true; send.innerHTML = icon("loader", "spin");
        const fd = new FormData();
        fd.append("problem", ta.value.trim()); fd.append("scope", scope); fd.append("effort", effort);
        if (model) fd.append("model", model);
        if ((needsKey(sm) || (sm && sm.platform_key)) && agent.key) {
          fd.append("agent_key", agent.key);
          if (sm.custom) { fd.append("agent_base_url", agent.base); fd.append("agent_model", agent.name); }
          else if (agent.name) fd.append("agent_model", agent.name);
        }
        if (parse.via !== "server" && parse.key) fd.append("mineru_key", parse.key);
        atts.forEach((a) => fd.append("files", a.file, a.path));
        try { const r = await upload("/api/solve", fd, () => {}); location.hash = "#/solve/" + encodeURIComponent(r.id); }
        catch (err) { toast(err.message, "err"); send.disabled = false; send.innerHTML = icon("up"); }
        return;
      }
      if (main < 0 && !hasArchive()) { toast("请先附加论文 PDF（或 Markdown / LaTeX / Word）", "err"); return; }
      const total = atts.reduce((s, a) => s + a.file.size, 0), max = ((state.config && state.config.max_mb) || 300) * 1048576;
      if (total > max) { toast(`总大小超过上限 ${Math.round(max / 1048576)} MB，请压缩或分开上传`, "err"); return; }
      const needPdf = (main >= 0 ? extOf(atts[main].path) === "pdf" : hasArchive()) || atts.some((a) => extOf(a.path) === "pdf");
      if (needPdf && parse.via !== "server" && !parse.key) { toast("论文 PDF 需要解析为文本：请在「PDF 解析」中填写自己的 MinerU API Key，或改传 Markdown / LaTeX / Word", "err"); if (!$("#parse-menu")) $("#parse-btn").click(); return; }
      const mSel = modelOf(model);
      if (needsKey(mSel) && !agent.key) { toast(UI.modelKeyMissing, "err"); if (!$("#model-menu")) $("#model-btn").click(); return; }
      if (mSel && mSel.custom && (!agent.base || !agent.name)) { toast(UI.modelCustomMissing, "err"); if (!$("#model-menu")) $("#model-btn").click(); return; }
      send.disabled = true; send.innerHTML = icon("loader", "spin");
      const fd = new FormData();
      atts.forEach((a) => fd.append("files", a.file, a.path));
      if (main >= 0) fd.append("main", String(main));
      fd.append("prompt", ta.value.trim()); if (model) fd.append("model", model); fd.append("rounds", JSON.stringify(rounds));
      if (parse.via !== "server" && parse.key) fd.append("mineru_key", parse.key);
      fd.append("effort", effort);
      if ((needsKey(mSel) || (mSel && mSel.platform_key)) && agent.key) {
        fd.append("agent_key", agent.key);
        if (mSel.custom) { fd.append("agent_base_url", agent.base); fd.append("agent_model", agent.name); }
        else if (mSel.base_url) fd.append("agent_base_url", mSel.base_url);
      }
      const chip = $(`#attach-row .file-chip[data-i="${Math.max(0, main)}"]`) || $("#attach-row .file-chip"), sz = chip && $(".sz", chip), bar = chip && $(".prog", chip);
      try {
        const r = await upload("/api/jobs", fd, (frac) => {
          if (sz) sz.textContent = frac < 1 ? `上传中 ${Math.round(frac * 100)}%${atts.length > 1 ? `（共 ${atts.length} 个文件）` : ""}` : "上传完成，正在解压与创建任务…";
          if (bar) bar.style.width = (frac * 100).toFixed(1) + "%";
        });
        if (needsKey(mSel) && agent.key) toast(UI.keyUsed(maskKey(agent.key)));
        location.hash = "#/jobs/" + encodeURIComponent(r.job_id);
      } catch (err) {
        toast(err.message, "err"); send.disabled = false; send.innerHTML = icon("up");
        if (sz) sz.textContent = bytes(total) + " · 上传失败，可再次发送"; if (bar) bar.style.width = "0";
      }
    });
  }

  function upload(path, body, onProgress) {  // XHR for upload progress (fetch cannot report it)
    return new Promise((resolve, reject) => {
      const x = new XMLHttpRequest();
      x.open("POST", path);
      x.setRequestHeader("Accept", "application/json"); x.setRequestHeader("X-AI4R", "1");
      x.upload.onprogress = (e) => { if (e.lengthComputable && onProgress) onProgress(e.loaded / e.total); };
      x.onload = () => {
        let data = null; try { data = JSON.parse(x.responseText); } catch (e) { data = null; }
        if (x.status >= 200 && x.status < 300) resolve(data); else reject(new Error((data && data.error) || `上传失败（${x.status}）`));
      };
      x.onerror = () => reject(new Error("网络错误：上传没有完成"));
      x.send(body);
    });
  }


  // =========================================================================================
  // DASHBOARD
  // =========================================================================================
  async function pageDashboard(_, g) {
    view.innerHTML = pageHead(UI.dashTitle, UI.dashLead) + skeleton();
    let o, cards;
    try { [o, cards] = await Promise.all([api("/api/overview"), loadCards(), loadMeta()]); } catch (e) { if (live(g)) view.innerHTML = errorBox(e); return; }
    if (!live(g)) return;
    const meta = META(), wd = meta.wos_date;
    const disp = cards.filter(inDisplay), k = kpis(disp), c = k.c;
    const tiers = { A: 0, B: 0, C: 0 };
    disp.forEach((x) => { if (x.final === "reproduced" && x.best && tiers[x.best.tier] != null) tiers[x.best.tier]++; });
    const cl = { supported: 0, not_supported: 0, tie: 0, not_measured: 0 };
    disp.forEach((x) => { const q = x.final === "failed" ? {} : x.claims || {}; Object.keys(cl).forEach((kk) => { cl[kk] += q[kk] || 0; }); });
    const measured = cl.supported + cl.not_supported + cl.tie;
    const iesC = {}; IESKEYS.forEach((kk) => { iesC[kk] = 0; });
    disp.filter(iesOk).forEach((x) => { const v = x.ies134.verdict; if (iesC[v] != null) iesC[v]++; });
    const agentS = disp.reduce((a, x) => a + (x.agent_s || 0), 0), tok = disp.reduce((a, x) => a + (x.tokens || 0), 0);
    const tiles = [
      ["award", UI.dKpiRate, pct(k.rate), "", UI.dRateSub(pct(k.rateP), k.n), [[c.reproduced, "var(--ok)"], [c.partial, "var(--warn)"], [c.failed, "var(--bad)"]], k.n],
      ["eyeOff", UI.dKpiBlind, thousands(tiers.A), UI.unitPaper, c.reproduced ? `${UI.dBlindSub(1)} ${pct(tiers.A / c.reproduced)}` : UI.dBlindSub(0), [[tiers.A, "var(--tierA)"], [tiers.B, "var(--tierB)"], [tiers.C, "var(--tierC)"]], c.reproduced],
      ["scale", UI.dKpiClaims, thousands(cl.supported), measured ? `/ ${measured}` : "", UI.dClaimsSub(cl.not_supported, cl.tie, cl.not_measured), [[cl.supported, "var(--ok)"], [cl.tie, "var(--info)"], [cl.not_supported, "var(--bad)"]], measured],
      ["net", UI.dKpiIes, thousands(k.ies), UI.unitPaper, `复现成功或部分复现的 ${c.reproduced + c.partial} 篇中已开展迁移`, [[k.ies, "var(--info)"], [Math.max(0, c.reproduced + c.partial - k.ies), "var(--mute-line)"]], c.reproduced + c.partial],
    ];
    // per-leaf stacked bars; level-1 rows group the leaves
    const rows = [];
    meta.tree.forEach((t) => {
      const sub = t.leaves.map((leaf) => { const r = { label: leafZh(leaf), reproduced: 0, partial: 0, failed: 0, total: 0 }; disp.filter((x) => leafOf(x) === leaf).forEach((x) => { r[x.final]++; r.total++; }); return r; });
      if (t.leaves.length > 1) {
        const r = { label: t.zh, l1: true, reproduced: 0, partial: 0, failed: 0, total: 0 };
        sub.forEach((s) => { ["reproduced", "partial", "failed", "total"].forEach((kk) => { r[kk] += s[kk]; }); });
        rows.push(r); sub.forEach((s) => { s.label = "　" + s.label; rows.push(s); });
      } else { sub[0].label = t.zh; sub[0].l1 = true; rows.push(sub[0]); }
    });
    const cum = (a) => (k.n ? a / k.n : null);
    const ladderSegs = [["A", tiers.A], ["B", tiers.B], ["C", tiers.C]].map(([t, v]) => ({ label: TIER[t].long, value: v, color: TIER[t].color, tip: `${TIER[t].long}：${v} 篇\n${TIER[t].desc}` }))
      .concat([{ label: "全部层级后仍未通过", value: c.partial + c.failed, color: "var(--mute)", tip: `全部层级跑完仍有差异：${c.partial + c.failed} 篇\n其中部分通过 ${c.partial} 篇、未通过 ${c.failed} 篇（保留失败或部分通过的结论）` }]);
    const noWos = disp.filter((x) => wosOf(x) == null).length;
    const migBaseL = disp.filter((x) => x.final === "reproduced" || x.final === "partial");
    const appl = (kk) => migBaseL.filter((x) => iesOk(x) && x.ies134.applicable === kk).length;
    const migDone = appl("yes") + appl("adapted"), migBase = migBaseL.length;
    const mig = [["直接迁移完成", appl("yes"), "var(--ok)", "方法的假设与工程模型库中的系统一致，直接运行并通过核验"],
      ["修改后迁移完成", appl("adapted"), "var(--info)", "对算例或方法作出有记录的修改后运行并通过核验"],
      ["假设不符，未迁移", appl("no"), "var(--warn)", "方法对网络类型、设备或边界条件的假设与工程模型库中的系统不符"],
      ["尚未完成迁移", migBase - migDone - appl("no"), "var(--mute)", "尚未运行，或运行未完成"]];
    view.innerHTML = `
      ${pageHead(UI.dashTitle, UI.dashLead, `<div class="faint" style="font-size:12px;text-align:right">${UI.dataAt(rel(o.last_update))}</div>`)}
      <div class="kpi-row fade-in">${tiles.map(([ic, l, v, s, d, bar, tot]) => `<div class="card kpi"><div class="l">${icon(ic)}${esc(l)}</div><div class="v">${v}<small>${esc(s)}</small></div>
        ${bar ? `<div class="bar">${tot ? bar.map(([n, col]) => `<i style="width:${(n / tot) * 100}%;background:${col}"></i>`).join("") : ""}</div>` : '<div class="bar" style="background:transparent"></div>'}<div class="d">${esc(d)}</div></div>`).join("")}</div>
      ${scopeNote(cards)}
      <div class="grid g2" style="margin-top:16px">
        <div class="card fade-in"><h3>${icon("grid")}${UI.dByClass}</h3>${stackRows(rows)}
          <div class="legend" style="margin-top:12px">${["reproduced", "partial", "failed"].map((kk) => `<span><i style="background:${VCOLOR[kk]}"></i>${VERDICT[kk]} <b>${c[kk]}</b></span>`).join("")}<span class="faint">合计 <b>${k.n}</b></span></div></div>
        <div class="card fade-in"><h3>${icon("layers")}${UI.dLadder}</h3><p class="card-sub">${UI.dLadderSub}</p>
          <div class="ladder-bar">${k.n ? ladderSegs.filter((s) => s.value).map((s) => `<div data-tip="${esc(s.tip)}" style="width:${(s.value / k.n) * 100}%;background:${s.color}">${s.value}</div>`).join("") : ""}</div>
          <div class="legend" style="margin-top:12px">${ladderSegs.map((s) => `<span data-tip="${esc(s.tip)}"><i style="background:${s.color}"></i>${esc(s.label)}</span>`).join("")}</div>
          <div class="cum-grid">${[["A", "盲复现", cum(tiers.A)], ["B", "开放原文结果", cum(tiers.A + tiers.B)], ["C", "补充算例条件", cum(c.reproduced)]].map(([t, l, v]) => `<div data-tip="${esc(`${l}后的累计复现率 = 截至该层复现成功的论文 / 纳入统计的 ${k.n} 篇`)}"><div class="cl">${esc((TIER[t] || {}).name || l)}</div><div class="cv num">${pct(v)}</div><div class="faint" style="font-size:12px">${UI.dLadderCum}</div></div>`).join("")}</div>
        </div>
      </div>
      <div class="grid g-2-1 dash-ies-row" style="margin-top:16px">
        <div class="card fade-in"><div class="row wrap"><h3 style="margin:0">${icon("trend")}${UI.dScatter}</h3><span class="spacer"></span><div class="legend">${["reproduced", "partial", "failed"].map((kk) => `<span><i style="background:${VCOLOR[kk]};border-radius:50%"></i>${VERDICT[kk]}</span>`).join("")}</div></div>
          ${noWos ? `<p class="card-sub">${esc(UI.dScatterMissing(noWos))}</p>` : ""}${scatter(disp, wd)}</div>
        <div class="card fade-in ies-card"><h3>${icon("net")}${UI.dIes}</h3><p class="card-sub">${UI.dIesSub}</p>${hbars(mig.map(([l, v, col, tip]) => ({ label: l, value: v, color: col, tip: `${l}：${v} 篇\n${tip}` })))}
          <div class="mig-total"><b class="num">${pct(migDone / Math.max(1, migBase))}</b><span>迁移完成率（${migDone} / ${migBase} 篇）</span></div></div>
      </div>
`;
    wireChartTips(view);
  }
  function feedItem(a) {
    const t = a.text || "";
    const cls = /→ reproduced|完成：rep|复现成功/.test(t) ? "ok" : /partial/.test(t) ? "warn" : /失败|failed|错误/.test(t) ? "bad" : /开始/.test(t) ? "info" : "";
    return `<div class="feed-item"><span class="dot ${cls}"></span><div><div class="tx">${evText(t)}</div><div class="mt"><a href="#/paper/${encodeURIComponent(a.key)}">${esc(a.label || a.key)}</a><span>${hm(a.t)}</span><span>${rel(a.t)}</span></div></div></div>`;
  }

  // =========================================================================================
  // PAPER LIBRARY
  // =========================================================================================
  const PER = 10;        // tables and lists
  const GRID_PER = 12;   // card grids: fills 3 and 2 columns
  async function pagePapers(_, g) {
    view.innerHTML = pageHead(UI.libTitle, UI.libLead) + skeleton("cards");
    let cards;
    try { [cards] = await Promise.all([loadCards(), loadMeta()]); } catch (e) { if (live(g)) view.innerHTML = errorBox(e); return; }
    if (!live(g)) return;
    const f = state.lib, tree = META().tree;
    const disp = cards.filter(inDisplay);
    // Paper keys pasted from agent answers ("`9BDKBDQ2`；literature/仅有论文", "JTZTDV3I_kimi") are matched against every
    // record, including papers outside the library display (deferred, excluded, duplicates, variants), and ignore the filters.
    const byKey = new Map(cards.map((c) => [String(c.key).toUpperCase(), c]));
    const keyHits = () => [...new Set((f.q.match(/(?<![A-Za-z0-9])[A-Za-z0-9]{8}(?:_(?:kimi|ds))?(?![A-Za-z0-9])/gi) || []).map((t) => t.toUpperCase()))]
      .map((t) => byKey.get(t)).filter(Boolean);
    const hiddenWhy = (c) => c.dup_of ? `与 ${c.dup_of} 为同一论文，已合并` : isVariant(c) ? `同一论文用其他模型的复现记录（原记录 ${c.meta.variant_of}）`
      : c.excluded_zh ? `未纳入统计：${c.excluded_zh}` : c.final === "skipped" ? `暂缓${c.skip_reason ? "：" + c.skip_reason : ""}`
      : !isAttempted(c) ? `${VERDICT[c.final] || "尚未复现"}` : isDispatch(c) ? "调度类论文，不在潮流与能流的展示范围" : "不在论文库的展示集合内";
    const keyBlock = (hits) => `<section class="rep-group key-hits"><div class="rep-head"><h2>${icon("search", "sm")}按论文键匹配</h2><span class="faint">${hits.length} 篇</span></div>
      <div class="paper-grid">${hits.map(paperCard).join("")}</div>
      ${hits.filter((c) => !inDisplay(c)).map((c) => `<p class="scope-note"><a class="mono" href="#/paper/${encodeURIComponent(c.key)}">${esc(c.key)}</a>：${esc(hiddenWhy(c))}；点击卡片可查看该论文的记录。</p>`).join("")}</section>`;
    const years = Array.from(new Set(disp.map((c) => c.meta.year).filter((y) => y != null && y !== "").map(String))).sort().reverse();
    view.innerHTML = `
      ${pageHead(UI.libTitle, UI.libLead, `<div class="seg" id="lib-view"${f.view === "all" ? "" : " hidden"}><button data-v="rep">${icon("chevL", "sm")}${UI.viewRep}</button></div>`)}
      ${scopeNote(cards)}
      <div class="tabs l1-tabs" id="l1-tabs"></div>
      <div class="leaf-chips" id="leaf-chips"></div>
      <div class="toolbar">
        <label class="search">${icon("search")}<input class="input" id="q" placeholder="${esc(UI.searchPh)}" value="${esc(f.q)}"></label>
        <div class="filters">
          <select class="select" id="f-ver"><option value="">${UI.allVerdicts}</option>${["reproduced", "partial", "failed"].map((v) => `<option value="${v}" ${f.verdict === v ? "selected" : ""}>${VERDICT[v]}</option>`).join("")}</select>
          <select class="select" id="f-car"><option value="">${UI.allCarriers}</option>${Object.keys(CAR3).map((k) => `<option value="${k}" ${f.carrier === k ? "selected" : ""}>${CAR3[k].zh}</option>`).join("")}</select>
          <select class="select" id="f-year"><option value="">${UI.allYears}</option>${years.map((y) => `<option ${f.year === y ? "selected" : ""}>${esc(y)}</option>`).join("")}</select>
        </div><span class="spacer"></span>
        <select class="select" id="f-sort">${Object.entries(UI.sortBy).map(([k, l]) => `<option value="${k}" ${f.sort === k ? "selected" : ""}>${l}</option>`).join("")}</select>
      </div>
      <div id="lib-body"></div>`;
    const base = () => {
      const q = f.q.trim().toLowerCase();
      return disp.filter((c) => (!f.verdict || c.final === f.verdict) && (!f.carrier || carrierGroups(c).includes(f.carrier)) && (!f.year || String(c.meta.year) === f.year) &&
        (!q || [c.meta.title, c.title_zh, c.meta.label, (c.meta.authors || []).join(" "), c.method_zh, c.one_line_zh, c.key].join(" ").toLowerCase().includes(q)));
    };
    const sortFn = (a, b) => {
      if (f.sort === "score") return (scoreOf(b) ?? -1) - (scoreOf(a) ?? -1);
      if (f.sort === "year") return String(b.meta.year || "").localeCompare(String(a.meta.year || "")) || citeCmp(a, b);
      return citeCmp(a, b);
    };
    const drawTabs = (list) => {
      const cnt = (pred) => list.filter(pred).length;
      $("#l1-tabs").innerHTML = `<button data-l1="" class="${!f.l1 ? "on" : ""}">${UI.allClasses}<span class="n">${list.length}</span></button>` +
        tree.map((t) => `<button data-l1="${t.id}" class="${f.l1 === t.id ? "on" : ""}">${esc(t.zh)}<span class="n">${cnt((c) => t.leaves.includes(leafOf(c)))}</span></button>`).join("");
      const t = tree.find((x) => x.id === f.l1);
      $("#leaf-chips").innerHTML = t && t.leaves.length > 1 ? `<button data-leaf="" class="${!f.leaf ? "on" : ""}">全部${esc(t.zh)}</button>` + t.leaves.map((leaf) => `<button data-leaf="${leaf}" class="${f.leaf === leaf ? "on" : ""}">${esc(leafZh(leaf))}<span class="n">${cnt((c) => leafOf(c) === leaf)}</span></button>`).join("") : "";
      $$("#l1-tabs button").forEach((b) => b.addEventListener("click", () => { f.l1 = b.dataset.l1; f.leaf = ""; f.page = 1; draw(); }));
      $$("#leaf-chips button").forEach((b) => b.addEventListener("click", () => { f.leaf = b.dataset.leaf; f.page = 1; draw(); }));
    };
    const draw = () => {
      const list0 = base();
      drawTabs(list0);
      $("#f-sort").hidden = f.view === "rep";
      const t = tree.find((x) => x.id === f.l1);
      const leaves = f.leaf ? [f.leaf] : t ? t.leaves : tree.flatMap((x) => x.leaves);
      const hits = keyHits(), hitSet = new Set(hits.map((c) => c.key));
      const list = list0.filter((c) => leaves.includes(leafOf(c)) && !hitSet.has(c.key));
      const body = $("#lib-body");
      const keyHtml = hits.length ? keyBlock(hits) : "";
      if (!list.length) { body.innerHTML = keyHtml || `<div class="card">${empty("search", UI.noMatch, UI.noMatchHint)}</div>`; return; }
      if (f.view === "rep") {
        body.innerHTML = leaves.map((leaf) => {
          const grp = list.filter((c) => leafOf(c) === leaf).sort(repCmp);
          if (!grp.length) return "";
          return `<section class="rep-group"><div class="rep-head"><h2>${esc(leafZh(leaf))}</h2>${grp.length > GRID_PER ? `<span class="faint num" data-tip="${esc(`代表性 ${GRID_PER} 篇 / 共 ${grp.length} 篇`)}">${GRID_PER} / ${grp.length}</span>` : `<span class="faint">共 ${grp.length} 篇</span>`}</div>
            <div class="paper-grid">${grp.slice(0, GRID_PER).map((c) => paperCard(c, true)).join("")}</div>${grp.length > GRID_PER ? `<div class="rep-more"><button type="button" class="btn sm" data-leaf-all="${esc(leaf)}">${esc(UI.repMore(grp.length))}${icon("chevR", "sm")}</button></div>` : ""}</section>`;
        }).join("");
        $$("[data-leaf-all]", body).forEach((b) => b.addEventListener("click", () => {
          f.view = "all"; f.leaf = b.dataset.leafAll; f.l1 = l1Of(f.leaf); f.page = 1;
          $("#lib-view").hidden = false; draw();
          window.scrollTo({ top: $("#l1-tabs").getBoundingClientRect().top + scrollY - 80 });
        }));
      } else {
        const sorted = list.slice().sort(sortFn);
        body.innerHTML = `<div class="paper-grid">${pageSlice(sorted, f.page, GRID_PER).map(paperCard).join("")}</div>${pager("lib", sorted.length, f.page, GRID_PER)}`;
        wirePager(body, "lib", (p) => { f.page = p; draw(); window.scrollTo({ top: $("#l1-tabs").getBoundingClientRect().top + scrollY - 80 }); });
      }
      if (keyHtml) body.insertAdjacentHTML("afterbegin", keyHtml);
    };
    $$("#lib-view button").forEach((b) => b.addEventListener("click", () => { f.view = "rep"; f.leaf = ""; f.page = 1; $("#lib-view").hidden = true; draw(); }));
    $("#q").addEventListener("input", (e) => { f.q = e.target.value; f.page = 1; draw(); });
    $("#q").addEventListener("keydown", (e) => {  // Enter on a query that names exactly one paper key opens that paper
      if (e.key !== "Enter") return;
      const hits = keyHits();
      if (hits.length === 1) location.hash = "#/paper/" + encodeURIComponent(hits[0].key);
    });
    [["#f-ver", "verdict"], ["#f-car", "carrier"], ["#f-year", "year"], ["#f-sort", "sort"]].forEach(([s, k]) => $(s).addEventListener("change", (e) => { f[k] = e.target.value; f.page = 1; draw(); }));
    draw();
  }
  function paperCard(c, grouped) {
    const m = c.meta;
    return `<a class="card hover pcard fade-in" href="#/paper/${encodeURIComponent(c.key)}">
      <div class="top"><div style="flex:1;min-width:0"><div class="lbl">${esc(m.label || c.key)}</div>
        <div class="ttl" title="${esc(m.title)}">${esc(m.title || c.key)}</div>
        <div class="meta">${esc([m.venue, m.year].filter(Boolean).join(" · "))}${m.venue || m.year ? " · " : ""}${wosText(c)}</div></div>
        ${ring(scoreOf(c), c.final, 0, capped(c.final, c.best) ? UI.capNote : "")}</div>
      <div class="mid">${verdictBadge(c.final)}${c.final === "reproduced" && c.best ? tierTag(c.best.tier) : ""}${grouped === true ? "" : leafChip(c)}${car3(carrierGroups(c))}</div>
      <div class="method">${esc(c.one_line_zh || c.method_zh || "")}</div>
      <div class="bottom">${c.best ? `<span class="faint num" style="font-size:12px"${capped(c.final, c.best) ? ` data-tip="${esc(UI.capRule)}"` : ""}>${c.best.n_ok}/${c.best.n} 个目标达标${capped(c.final, c.best) ? "（标定后可独立核对的目标不足 3 个）" : ""}</span>` : ""}${c.n_pairs ? `<span class="faint pc-pairs" data-tip="论文原图与复现图可对照查看">${esc(UI.pairsChip(c.n_pairs))}</span>` : ""}<span class="spacer"></span>${migOf(c) ? `<span class="faint pc-mig">${esc(migOf(c)[1])}</span>` : `<span class="faint pc-mig">未开展迁移</span>`}</div>
    </a>`;
  }


  // =========================================================================================
  // PAPER DETAIL
  // =========================================================================================
  async function pagePaper(key, g) {
    view.innerHTML = `<div class="crumbs"><a href="#/papers">${UI.crumbsLib}</a>${icon("chevR")}<span>…</span></div><div class="skel" style="height:34px;width:70%"></div><div class="skel" style="height:16px;width:40%;margin-top:14px"></div><div class="card" style="margin-top:24px;height:180px"><div class="skel" style="height:100%"></div></div>`;
    let d;
    try { [d] = await Promise.all([api("/api/v2/papers/" + encodeURIComponent(key)), loadMeta()]); } catch (e) { if (live(g)) view.innerHTML = e.status === 404 ? empty("search", "未找到该论文", `<a href="#/papers">返回论文库</a>`) : errorBox(e); return; }
    if (!live(g)) return;
    cleanMeta(d.meta); d.title_zh = zhTerms(stripTags(d.title_zh)); d.one_line_zh = zhTerms(d.one_line_zh); fixLabel(d.meta, d.title_zh);
    if (d.paper) { d.paper.method_zh = zhTerms(d.paper.method_zh); d.paper.summary_zh = zhTerms(d.paper.summary_zh); }
    const card = (cache.cards || []).find((c) => c.key === d.key) || {};
    const dup = d.dup_of || card.dup_of;
    if (dup || isDispatch(d)) {
      if (dup && !cache.cards) { await loadCards().catch(() => null); if (!live(g)) return; }
      const canon = dup ? (cache.cards || []).find((c) => c.key === dup) : null;  // a duplicate shows the canonical record's label (its own metadata can be wrong)
      const crumb = (canon && canon.meta && canon.meta.label) || (d.meta || {}).label || d.key;
      view.innerHTML = `<div class="crumbs"><a href="#/papers">${UI.crumbsLib}</a>${icon("chevR")}<span>${esc(crumb)}</span></div>
        <div class="card notice-card">${dup ? empty("layers", UI.dupTitle, `${esc(UI.dupText)}<br><a class="btn primary sm" style="margin-top:12px" href="#/paper/${encodeURIComponent(dup)}">${UI.dupLink}${icon("chevR", "sm")}</a>`)
          : empty("minus", UI.dispatchTitle, `${esc(UI.dispatchText)}<br><a class="btn sm" style="margin-top:12px" href="#/papers">${UI.backLib}</a>`)}</div>`;
      return;
    }
    if (!cache.cards) { await loadCards().catch(() => null); if (!live(g)) return; }  // variant runs are listed from the cards
    renderPaper(d, g);
    if (d.final === "running" || d.final === "queued" || (d.ies134 == null && d.live && d.live.stage === "IES134")) {
      state.timers.push(setInterval(async () => {
        try {
          const n = await api("/api/v2/papers/" + encodeURIComponent(key));
          if (!live(g)) return;
          cleanMeta(n.meta); n.title_zh = zhTerms(stripTags(n.title_zh)); n.one_line_zh = zhTerms(n.one_line_zh);
          if (JSON.stringify([n.history, n.final, (n.events || []).length, n.live && n.live.stage]) !== JSON.stringify([d.history, d.final, (d.events || []).length, d.live && d.live.stage])) {
            const open = $$("details[data-k]").filter((x) => x.open).map((x) => x.dataset.k);
            d = n; const y = scrollY; renderPaper(d, g, open); scrollTo(0, y);
          }
        } catch (e) { /* keep the current view */ }
      }, 10000));
    }
  }

  function renderPaper(d, g, openDetails) {
    const m = d.meta || {}, v2 = d.v2 || {}, ies = d.ies134;
    const doi = m.doi ? `<a class="it" href="https://doi.org/${esc(m.doi)}" target="_blank" rel="noopener noreferrer">${icon("ext", "sm")}DOI ${esc(m.doi)}</a>` : "";
    const outOfScope = !isAttempted(d) && d.final === "skipped" ? "该论文因缺少数据暂缓，不计入统计。" : "";
    const showIes = ies && iesOk(d);
    // order agreed on 2026-11-27: what the paper gives -> what was added or changed -> the code -> check on the
    // original case -> engineering migration; process and check records last
    const sections = [["paper", "摘要"], ["cond", "补充条件"], ["code", "生成的代码"], ["check", "原算例核验"], ["ies", "工程迁移"], ...((d.v2 || {}).process ? [["eval", "四级评价"]] : []), ["more", "过程记录"]];
    view.innerHTML = `
      <div class="crumbs"><a href="#/papers">${UI.crumbsLib}</a>${icon("chevR")}<span>${esc(m.label || d.key)}</span></div>
      <div class="phead fade-in">
        <div class="row wrap">${leafChip(d)}${car3(carrierGroups(d), true)}${m.demo ? '<span class="chip" style="background:var(--warn-soft);color:var(--warn)">演示数据</span>' : ""}</div>
        <h1>${esc(m.title || d.key)}</h1>
        <div class="authors">${esc((m.authors || []).join(", ") || UI.authorsTbd)}</div>
        <div class="meta-row">${m.venue ? `<span class="it">${icon("book", "sm")}${esc(m.venue)}</span>` : ""}${m.year ? `<span class="it">${icon("clock", "sm")}${esc(m.year)}</span>` : ""}<span class="it">${icon("award", "sm")}${wosText(d, true)}</span>${doi}</div>
        ${outOfScope ? `<p class="scope-note">${esc(outOfScope)}</p>` : ""}
      </div>
      ${variantBanner(d)}
      <div class="pd-layout">
        <div class="pd-main">
          <nav class="subnav" id="subnav">${sections.map(([id, l]) => `<a href="#s-${id}" data-s="${id}">${esc(l)}</a>`).join("")}</nav>
          <section id="s-paper" class="section">${secTitle(1, "摘要")}${refCard(d)}${abstractCard(d)}</section>
          <section id="s-cond" class="section">${secTitle(2, "补充条件")}${condSection(d)}</section>
          <section id="s-code" class="section">${secTitle(3, "生成的代码", "非原作者代码")}${knowledgeCard(d)}${codeSection(d)}</section>
          <section id="s-check" class="section">${secTitle(4, "原算例核验")}${verdictHero(d)}${variantRuns(d)}<div class="sub-block">${figSection(d)}</div><div class="sub-block" id="s-targets">${targetsSection(d)}</div>${d.final === "failed" ? "" : `<div class="sub-block">${claimsSection(d)}</div>`}</section>
          <section id="s-ies" class="section">${secTitle(5, "工程迁移", "能否迁移、为适配工程模型库（IES134）改动的条件与运行结果")}${mappingCard(d)}<div class="sub-block">${showIes ? iesSection(d) : iesMissing(d)}</div></section>
          ${v2.process ? `<section id="s-eval" class="section">${secTitle(6, "四级评价", "由合规校验智能体对上述复现逐项核查，数值由程序重新计算")}${evalSection(d)}</section>` : ""}
          <section id="s-more" class="section">${secTitle(v2.process ? 7 : 6, "过程记录", v2.process ? "七个智能体的分工与产出，各轮运行记录、复现报告与校核项" : "各轮运行记录、复现报告与校核项")}${agentsCard(d)}${moreBlocks(d)}</section>
        </div>
        <aside class="pd-rail">${paperRail(d, sections)}</aside>
      </div>`;
    // sub-nav: smooth scroll + scroll spy
    const links = $$("#subnav a, .pd-rail .rail-nav a");
    links.forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); const s = $("#s-" + a.dataset.s); if (s) scrollTo({ top: s.getBoundingClientRect().top + scrollY - 110, behavior: "smooth" }); }));
    const spy = () => {
      if (!document.body.contains(links[0] || null)) { window.removeEventListener("scroll", spy); return; }
      let cur = sections[0][0];
      sections.forEach(([id]) => { const s = $("#s-" + id); if (s && s.getBoundingClientRect().top < 150) cur = id; });
      links.forEach((a) => a.classList.toggle("on", a.dataset.s === cur));
    };
    window.addEventListener("scroll", spy, { passive: true }); spy();
    (openDetails || []).forEach((k) => { const x = $(`details[data-k="${k}"]`); if (x) x.open = true; });
    labelCells(view);
    wireFigs(view, d);
    wireTargets(view, d);
    wireEvents(view, d);
    wireGallery(view);
    wireTabs(view, d);
    wireChartTips(view);
    wireCode(view, d);
    const rc = $("#ref-copy"); if (rc) rc.addEventListener("click", async () => { try { await navigator.clipboard.writeText(d.v2.reference); toast("参考文献已复制"); } catch (e) { toast("复制失败，请手动选择文本", "err"); } });
    const fv = $("#flow-viewer");
    if (fv) mountFlow(fv, g, flowDeviation(d), d);
  }

  const secTitle = (n, t, sub) => `<div class="pd-sec"><span class="pd-n">${n}</span><div><h2>${esc(t)}</h2>${sub ? `<p>${esc(sub)}</p>` : ""}</div></div>`;
  // right rail: the results at a glance (verdict, checks passed, first passing level, migration) + downloads + index
  function paperRail(d, sections) {
    const best = d.best || {}, ies = d.ies134, final = d.final;
    const lvl = final === "reproduced" && best.tier && TIER[best.tier] ? TIER[best.tier].name : final === "partial" || final === "failed" ? "全部层级后仍未通过" : "—";
    const mig = iesOk(d) ? (ies.applicable === "yes" ? "直接迁移完成" : ies.applicable === "adapted" ? "修改后迁移完成" : "假设不符，未迁移") : (ies && ies.applicable === "no" && final !== "failed" ? "假设不符，未迁移" : "未开展");
    const row = (l, v, cls) => `<div class="rr"><span>${esc(l)}</span><b class="${cls || ""}">${v}</b></div>`;
    return `<div class="rail card">
      <div class="rail-v">${verdictBadge(final)}${best.n ? `<span class="rail-n"><b class="num">${best.n_ok}/${best.n}</b> 目标在容差内</span>` : ""}</div>
      ${row("通过层级", esc(lvl))}
      ${row("工程迁移", esc(mig))}
      ${d.package ? `<div class="rail-dl">${pkgBtn(d.package, "下载复现资料", PKG_TIP_PAPER)}</div>` : ""}
      <nav class="rail-nav" aria-label="页内导航">${sections.map(([id, l]) => `<a href="#s-${id}" data-s="${id}">${esc(l)}</a>`).join("")}</nav>
    </div>`;
  }
  // 补充条件: information opened per round and the supplemented case conditions with sources
  function condSection(d) {
    const hist = d.history || [], best = d.best || {};
    const seenTier = {};
    const rounds = hist.length ? `<div class="cond-rounds">${hist.map((h) => {
      const t = TIER[h.tier] || {}; const win = best.tag === h.tag && best.verdict === "reproduced";
      const first = !seenTier[h.tier]; seenTier[h.tier] = 1;
      return `<div class="cr ${win ? "win" : ""}"><span class="cr-t">${esc(t.name || h.tier)}</span><span><b>第 ${esc(String(h.tag).slice(1))} 轮</b>${first && t.desc ? `<small>${esc(t.desc)}</small>` : ""}</span><span class="num">${h.n ? `${h.n_ok}/${h.n}` : "—"}</span>${win ? `<span class="chip ok-soft">首次通过</span>` : ""}</div>`;
    }).join("")}</div>` : `<p class="faint">尚无复现轮次。</p>`;
    const r = d.supp_leads || {}, leads = (r.leads || []).filter((x) => x.used || x.kind === "standard_case" || x.url);
    const mm = d.meta || {};
    const up = mm.supplied && mm.supplied.n_files ? `<p class="muted" style="margin:0 0 8px">${esc(UI.suppUploaded(mm.supplied.n_files, bytes(mm.supplied.bytes || 0)))}</p>` : "";
    const usedC = hist.some((h) => h.tier === "C");
    const supp = up + (leads.length ? `<div class="leads">${leads.slice(0, 6).map(leadRow).join("")}</div>` : "");
    return `<div class="card"><div class="cr-cap">信息逐级开放记录</div>${rounds}
        ${usedC || supp ? (supp ? `<div class="sub-h" style="margin-top:14px">补充的算例条件及来源</div>${supp}` : "") : `<p class="faint" style="margin:12px 0 0;font-size:12px">未进入补充算例条件层。</p>`}</div>`;
  }
  // 生成的代码: file list from the public download package, shown on demand
  function codeSection(d) {
    if (!d.package) return `<div class="card"><p class="faint" style="margin:0">该论文暂无可公开的代码资料包。</p></div>`;
    return `<div class="card code-card" id="code-card"><div class="row wrap"><div class="code-files" id="code-files"><div class="skel" style="height:34px;width:60%"></div></div><span class="spacer"></span>${pkgBtn(d.package, "下载代码与数据", PKG_TIP_PAPER)}</div><pre class="code-view" id="code-view" hidden></pre></div>`;
  }
  // core method files first (model, solver, equations), then other modules, run scripts, and report / check helpers last;
  // the first file opens by default
  const CODE_CORE = /model|solver|method|equation|newton|flow|network|hydraul|thermal|core|algorithm/;
  const CODE_HELPER = /artifact|report|plot|figure|fig_|valid|verify|check|util|helper|write|summar|bench|compar|diagnos|export|make_/;
  function codeRank(f) {
    const n = String(f.path || "").split("/").pop().toLowerCase().replace(/\.py$/, "");
    if (CODE_HELPER.test(n)) return 3;
    if (/^(run|run_all|main|run_.*)$/.test(n)) return 2;
    return CODE_CORE.test(n) ? 0 : 1;
  }
  function wireCode(root, d) {
    const box = $("#code-files", root); if (!box || !d.package) return;
    api(`/api/v2/papers/${encodeURIComponent(d.key)}/code`).then((r) => {
      const fs = ((r && r.files) || []).slice().sort((a, b) => (b.stage === "refined") - (a.stage === "refined") || codeRank(a) - codeRank(b) || (a.stage === "ies134") - (b.stage === "ies134") || a.path.localeCompare(b.path));
      if (!fs.length) { box.innerHTML = `<span class="faint">资料包中没有代码文件。</span>`; return; }
      const lab = (f) => f.stage === "ies134" ? "迁移" : f.stage === "refined" ? "逐图复现" : fine ? "首次复现" : "复现", fine = d.v2 && d.v2.refined;
      box.innerHTML = fs.map((f, i) => `<button type="button" class="code-f${i ? "" : " on"}" data-f="${esc(f.path)}"><span class="cf-tag">${lab(f)}</span><code>${esc(f.path.split("/").pop())}</code><small>${bytes(f.size)}</small></button>`).join("");
      const view_ = $("#code-view", root);
      const show = (f) => { view_.hidden = false; view_.textContent = "加载中…"; api(`/api/v2/papers/${encodeURIComponent(d.key)}/code/${f.split("/").map(encodeURIComponent).join("/")}`).then((x) => { view_.textContent = x.text; }).catch((e) => { view_.textContent = e.message; }); };
      $$(".code-f", box).forEach((b) => b.addEventListener("click", () => { $$(".code-f", box).forEach((x) => x.classList.toggle("on", x === b)); show(b.dataset.f); }));
      show(fs[0].path);
    }).catch(() => { box.innerHTML = `<span class="faint">代码列表暂不可用，可下载资料包查看。</span>`; });
  }

  // independent reproductions of the same paper with domestic models (keys <KEY>_kimi / <KEY>_ds, meta.variant_of)
  function variantBanner(d) {
    const m = d.meta || {};
    if (!m.variant_of) return "";
    const canon = (cache.cards || []).find((c) => c.key === m.variant_of);
    return `<div class="card variant-banner fade-in">${icon("layers", "sm")}<span>本页是同一论文用 <b>${esc(m.agent_label || m.agent_model || "其他模型")}</b> 重新独立复现的结果：复现流程与评分规则不变，隐藏目标由该模型重新从论文中摘取，尚未经过独立复核；不计入平台统计。${m.variant_note ? `<br><b>说明：</b>${esc(m.variant_note)}` : ""}</span><a class="btn sm" href="#/paper/${encodeURIComponent(m.variant_of)}">查看主记录${canon && canon.best ? `（${esc(canon.label_zh || canon.final)} ${canon.best.n_ok}/${canon.best.n}）` : ""}${icon("chevR", "sm")}</a></div>`;
  }
  function variantRuns(d) {
    const vs = (cache.cards || []).filter((c) => c.meta && c.meta.variant_of === d.key);
    if (!vs.length) return "";
    const row = (c) => {
      const b = c.best || {}, live = ["running", "queued"].includes(c.final), mt = c.meta || {};
      const vcls = mt.variant_label ? (mt.variant_label.includes("部分") ? "partial" : "failed") : c.final;  // a curated verdict replaces the automatic one
      const res = live ? `<span class="faint">${esc(c.stage_zh || "进行中")}</span>` : b.n ? `${badge(vcls, mt.variant_label || c.label_zh || c.final)}<span class="num">${mt.variant_label ? "见说明" : `${b.n_ok}/${b.n} 个目标${b.tier && TIER[b.tier] ? ` · ${esc(TIER[b.tier].name)}` : ""}`}</span>` : badge(c.final, c.label_zh || c.final);
      return `<a class="vr-row" href="#/paper/${encodeURIComponent(c.key)}"><b>${esc(mt.agent_label || mt.agent_model || c.key)}</b>${res}${migOf(c) ? `<span class="faint">工程迁移：${esc(migOf(c)[1])}</span>` : ""}<span class="spacer"></span>${icon("chevR", "sm")}</a>${mt.variant_note ? `<p class="vr-note">${esc(mt.variant_note)}</p>` : ""}`;
    };
    return `<div class="card variant-runs fade-in"><h3>${icon("layers")}国产大模型独立复现</h3><p class="card-sub">同一论文、同一复现流程与评分规则，改由国产大模型完成读论文、设隐藏目标、编码复现和工程迁移。隐藏目标由各模型分别摘取，尚未经过主记录那样的独立复核，结果单独列出，不计入平台统计。</p>${vs.map(row).join("")}</div>`;
  }
  function verdictHero(d) {
    const best = d.best || {}, final = d.final, hist = d.history || [], lv = d.live || {};
    const sub = final === "running" ? `正在${esc(d.stage_zh || "")}${lv.round ? " · " + esc(lv.round) : ""}` :
      final === "queued" ? (lv.state === "prepared" ? "论文研读完成，隐藏目标已封存，等待复现" : "已登记，等待批处理调度") :
        final === "skipped" ? esc(lv.skip_reason || "暂缓：待补充数据后处理") :
          final === "error" ? `处理中断：<span class="mono" style="font-size:12px">${esc(lv.error || "原因未记录")}</span>` :
            best.tag ? (capped(final, best) ? `<span data-tip="${esc(UI.capRule)}">${esc(UI.capNote)}</span>` : "") : "没有得到可评分的结果";
    const facts = [[UI.facts.tier, best.tier && TIER[best.tier] ? TIER[best.tier].name : "—"], [UI.facts.ok, best.n ? `${best.n_ok}/${best.n}` : "—"], [UI.facts.rounds, hist.length]];
    const vcls = { reproduced: "v-ok", partial: "v-partial", failed: "v-failed", skipped: "v-skipped", running: "v-running", queued: "v-queued", error: "v-failed" }[final] || "";
    const tiersHit = (t) => hist.filter((h) => h.tier === t);
    const curTier = final === "running" && /^tier /.test(lv.stage || "") ? lv.stage.slice(-1) : null;
    const winTier = best.verdict === "reproduced" ? best.tier : null;
    const order = "ABC", lastRun = ["C", "B", "A"].find((t) => tiersHit(t).length);
    const ladder = ["A", "B", "C"].map((t) => {
      const hs = tiersHit(t), win = winTier === t;
      const skip = !hs.length && curTier !== t && ((winTier && order.indexOf(t) > order.indexOf(winTier)) || (lastRun && order.indexOf(t) > order.indexOf(lastRun) && ["reproduced", "partial", "failed", "error"].includes(final)));
      return `<div class="tl ${hs.length ? "reached" : ""} ${win ? "win" : ""} ${skip ? "skip" : ""} ${curTier === t ? "cur reached" : ""}" style="--nc:${TIER[t].color};--c:${TIER[t].color}" data-tip="${esc(TIER[t].long + "：" + TIER[t].desc)}"><div class="node">${win ? icon("check") : "ABC".indexOf(t) + 1}</div><div class="nm">${TIER[t].name}</div><div class="ds" title="${esc(hs.length ? hs.map((h) => `第 ${String(h.tag).slice(1)} 轮 ${pct(h.score)}`).join(" · ") : curTier === t ? "进行中" : skip ? (winTier ? "已复现，无需此层" : "未进行") : TIER[t].max)}">${hs.length ? hs.map((h) => `第 ${String(h.tag).slice(1)} 轮 ${pct(h.score)}`).join(" · ") : curTier === t ? "进行中" : skip ? (winTier ? "已复现，无需此层" : "未进行") : TIER[t].max}</div></div>`;
    }).join("");
    const ies = d.ies134, iesV = iesOk(d) ? ies.verdict : null;
    const migS = migOf(d), migC = migS ? (migS[0] === "ok" ? "var(--ok)" : migS[0] === "info" ? "var(--info)" : "var(--warn)") : "var(--text-3)";
    const iesStep = `<div class="tl ${iesV ? "reached win" : ""} ${iesV && !tiersHit("C").length ? "via" : ""}" style="--nc:${iesV ? migC : "var(--text-3)"};--c:${iesV ? migC : "var(--text-3)"}"><div class="node">${iesV ? icon("net") : "4"}</div><div class="nm">工程迁移</div><div class="ds" title="${migS ? esc(migS[1]) : "未开展"}">${migS ? esc(migS[1]) : "未开展"}</div></div>`;
    const big = (final === "running" || final === "queued" || final === "skipped" || (final === "error" && !best.tag));
    return `<div class="card verdict-hero fade-in ${vcls}">
      <div>${big ? `<div class="vh-icon">${icon(final === "running" ? "loader" : final === "error" ? "alert" : "clock", final === "running" ? "lg spin" : "lg")}</div>` : ring(best.score, final, 112, capped(final, best) ? UI.capNote : "")}</div>
      <div><div class="vt">${esc(VERDICT[final] || d.label_zh || final)}</div>
        ${d.one_line_zh ? `<p class="vh-line">${esc(d.one_line_zh)}</p>` : ""}${sub ? `<div class="vs">${sub}</div>` : ""}
        <div class="facts">${facts.map(([l, v]) => `<div class="fact"><div class="l">${l}</div><div class="v">${esc(v)}</div></div>`).join("")}</div></div>
      <div><div class="tier-ladder">${ladder}${iesStep}</div></div>
    </div>`;
  }

  // the paper as a standard reference (GB/T 7714), ready to copy
  function refCard(d) {
    const r = d.v2 && d.v2.reference;
    return r ? `<div class="ref-card fade-in"><div><b>参考文献格式</b><p>${esc(r)}</p></div><button type="button" class="btn sm ghost" id="ref-copy" data-tip="GB/T 7714—2015">${icon("fileText", "sm")}复制</button></div>` : "";
  }
  // ---- what the seven agents left behind for this paper, and the four-level evaluation ----------------
  const P7 = (d) => (d.v2 && d.v2.process) || {};
  const foldCard = (title, sub, body, open) => `<details class="card fold-card fade-in" ${open ? "open" : ""}><summary><b>${esc(title)}</b><span class="faint">${esc(sub)}</span><span class="spacer"></span>${icon("chevD", "sm caret")}</summary><div class="fold-b">${body}</div></details>`;
  const mathOf = (k) => (/^<math[\s>]/.test(k.mathml || "") ? k.mathml : `<code>${esc(k.latex || "")}</code>`);  // MathML is generated and checked by tools/collect_refined.py
  function knowledgeCard(d) {
    const ks = arr(P7(d).knowledge);
    if (!ks.length) return "";
    return foldCard("机理知识与代码对应", `算法生成智能体 · ${ks.length} 组方程`, `<div class="kn-list">${ks.map((k) => `<div class="kn"><div><b>${esc(k.name_zh || "")}</b><p>${esc(k.role_zh || "")}</p>${k.code ? `<code class="kn-code">${esc(k.code)}</code>` : ""}</div><div class="kn-eq">${mathOf(k)}</div></div>`).join("")}</div>`, true);
  }
  function mappingCard(d) {
    const ms = arr(P7(d).mapping);
    if (!ms.length) return "";
    return foldCard("原算例与目标系统的约束映射", `约束映射智能体 · ${ms.length} 项`, `<div class="table-wrap"><table class="t stk map-t"><thead><tr><th>类别</th><th>原论文</th><th>工程模型库（IES134）</th><th>处理方式</th></tr></thead><tbody>${ms.map((m) => `<tr><td><b>${esc(m.kind_zh || "")}</b></td><td>${esc(m.paper_zh || "")}</td><td>${esc(m.target_zh || "")}</td><td>${esc(m.handling_zh || "")}</td></tr>`).join("")}</tbody></table></div>`, false);
  }
  const limTxt = (l) => (Array.isArray(l) ? (l[1] == null ? `≥ ${num(l[0])}` : l[0] == null ? `≤ ${num(l[1])}` : `${num(l[0])} ~ ${num(l[1])}`) : isNum(l) ? num(l) : "");
  const ckVal = (c, k) => { const v = k && isNum(k.value) ? k.value : null, u = k && k.unit && k.unit !== "1" ? " " + esc(k.unit) : ""; return v === null ? esc(c.value_zh || (isNum(c.value) ? num(c.value) : "")) : `${num(v)}${u}`; };
  const levelCards = (levels, ck) => `<div class="ev4-grid">${LEVELS.map(([t, sub], i) => {
    const cs = arr((arr(levels).find((x) => +x.id === i + 1) || {}).checks), ok = cs.filter((c) => c.pass).length, fd = cs.filter((c) => c.finding).length;
    return `<div class="ev4 card"><div class="ev4-h"><span class="ev4-n">${i + 1}</span><div><b>${t}</b><small>${sub}</small></div><span class="badge ${cs.length && ok + fd === cs.length ? "ok" : "warn"}">${ok}/${cs.length} 项满足${fd ? ` · ${fd} 项越限` : ""}</span></div>
      <ul>${cs.map((c) => `<li class="${c.pass ? "ok" : "no"}"><span class="st">${icon(c.pass ? "check" : "alert", "sm")}</span><div><div class="ev4-o"><b>${esc(c.object_zh || "")}${c.finding ? ` ${badge("warn", "运行越限")}` : ""}</b><span class="ev4-v">${ckVal(c, (ck || {})[c.check_id])}</span></div><small>${esc(c.criterion_zh || "")}</small></div></li>`).join("")}</ul></div>`;
  }).join("")}</div>`;
  function evalSection(d) {
    const p = P7(d);
    const e = p.env || {}, pk = Object.entries(e.packages || {}).filter(([, v]) => v).map(([k, v]) => `${k} ${v}`).join("，");
    const items = arr(p.environment);
    const env = foldCard("运行环境与数据检查", `环境诊断智能体${e.python ? ` · Python ${e.python}` : ""}`, `<dl class="kv">${pk ? `<dt>依赖版本</dt><dd>${esc(pk)}</dd>` : ""}${items.filter((x) => !/^运行环境$/.test(x.item_zh || "")).map((x) => `<dt>${esc(x.item_zh || "")}</dt><dd>${esc(x.value_zh || "")}${x.ok === false ? ` ${badge("warn", "需处理")}` : ""}</dd>`).join("")}</dl>`, false);
    return levelCards((p.evaluation || {}).levels, p.checks)+ env;
  }
  function agentsCard(d) {
    const p = P7(d), ts = arr((p.plan || {}).tasks), rp = arr((p.plan || {}).replan), o = p.objective || {};
    if (!ts.length) return "";
    const of = (a) => ts.filter((t) => t.agent === a);
    const col = ([st, as], i) => `<div class="ag-stage"><div class="ag-sh"><span>${i + 1}</span>${st}</div>${as.map((a) => { const l = of(a); return `<div class="ag-c"><div class="ag-n">${icon(AGENT7[a][0], "sm")}${a}</div>${l.length ? l.map((t) => `<p><b>${esc(t.name_zh || "")}</b>${t.result_zh ? `<br>${esc(t.result_zh)}` : ""}</p>`).join("") : `<p class="faint">本篇无单独任务</p>`}</div>`; }).join("")}</div>`;
    return `<div class="card ag-card fade-in"><h3>三阶段七智能体协同</h3>${o.object_zh ? `<p class="card-sub">${esc(o.object_zh)}。${esc(o.task_zh || "")}</p>` : ""}<div class="ag-grid">${STAGES.map(col).join("")}</div>
      ${rp.length ? `<div class="ag-rp"><b>反馈与重新规划</b><ul>${rp.map((r) => `<li>${esc(r.trigger_zh || "")}<span>${icon("chevR", "sm")}${esc(r.action_zh || "")}</span></li>`).join("")}</ul></div>` : ""}</div>`;
  }

  const stageStrip = (cls) => `<div class="stg ${cls || ""}">${STAGES.map(([st, as], i) => `${i ? `<span class="stg-ar">${icon("chevR", "sm")}</span>` : ""}<div class="stg-g" data-st="${st}"><span class="stg-n">${st}</span>${as.map((a) => `<span class="stg-a" data-ag="${a}" data-tip="${esc(AGENT7[a][1])}">${icon(AGENT7[a][0], "sm")}${a.replace("智能体", "")}</span>`).join("")}</div>`).join("")}</div>`;
  // ---- records of the seven agents in a replay (evBox: one step in the timeline; evFull: the side panel) ------
  const EV7 = { objective: ["计算目标", "target"], plan: ["任务分解", "layers"], env: ["运行环境检查", "cpu"], mapping: ["约束映射", "net"], algorithm: ["算法与代码", "spark"], migration: ["目标系统计算结果", "wrench"], rerun: ["独立重跑", "refresh"], evaluation: ["四级评价", "shield"], replan: ["反馈与重新规划", "layers"], record: ["可追溯记录", "db"], report: ["分析报告", "fileText"] };
  const resTable = (rs, n) => (arr(rs).length ? `<div class="table-wrap"><table><tbody>${arr(rs).slice(0, n).map((r) => `<tr><td>${esc(r.name_zh || r.name || r.id || "")}</td><td class="num">${esc(isNum(r.value) ? num(r.value) : r.value)} ${esc(r.unit === "1" ? "" : r.unit || "")}</td></tr>`).join("")}</tbody></table></div>` : "");
  const lis = (xs, n) => (arr(xs).length ? `<ul class="tight">${arr(xs).slice(0, n || 99).map((x) => `<li>${x}</li>`).join("")}</ul>` : "");
  function evBox(e) {
    const [t, ic] = EV7[e.kind], o = e.data || {}; let b = "", extra = "", warn = false;
    if (e.kind === "objective") b = `<b>${esc(o.object_zh || o.task_zh || "")}</b>${lis([o.object_zh && o.task_zh, arr(o.constraints_zh).length ? "约束：" + arr(o.constraints_zh).slice(0, 3).join("；") : "", arr(o.outputs_zh).length ? "输出：" + arr(o.outputs_zh).join("、") : ""].filter(Boolean).map(esc))}`;
    if (e.kind === "plan") { const ts = arr(o.tasks); extra = ` · ${ts.length} 项${o.complexity ? ` · 复杂度${esc(o.complexity)}` : ""}`; b = `<ol class="tight">${ts.slice(0, 9).map((x) => `<li>${esc(x.name_zh || "")} <span class="faint">${esc(x.agent || "")}</span></li>`).join("")}</ol>`; }
    if (e.kind === "env") { const it = arr(e.items); warn = it.some((x) => x.ok === false); extra = ` · ${it.filter((x) => x.ok !== false).length}/${it.length} 项满足`; b = lis(it.slice(0, 5).map((x) => `${esc(x.item_zh || "")}：${esc(x.value_zh || "")}`)); }
    if (e.kind === "mapping") { extra = ` · ${arr(o.rows).length} 项`; b = lis(arr(o.rows).slice(0, 5).map((r) => `<b>${esc(r.kind_zh || "")}</b>：${esc(r.method_zh || "")} → ${esc(r.target_zh || "")}`)); }
    if (e.kind === "algorithm") b = `<b>${esc(o.method_zh || "")}</b>${lis(arr(o.equations).slice(0, 5).map((q) => `${esc(q.name_zh || "")} <code>${esc(q.code || "")}</code>`))}`;
    if (e.kind === "migration") { warn = o.converged === false; extra = o.converged === false ? " · 未收敛" : isNum(o.iterations) ? ` · ${o.iterations} 次迭代收敛` : ""; b = resTable(o.results, 6); }
    if (e.kind === "rerun") { warn = o.ok === false; b = `<p>${o.ok ? "在空目录中重新运行代码，结果一致" : "重新运行的结果不一致"}${isNum(o.max_rel_diff) ? `，最大相对偏差 ${num(o.max_rel_diff)}` : ""}${isNum(o.wall_s) ? `，耗时 ${num(o.wall_s)} s` : ""}。</p>`; }
    if (e.kind === "evaluation") { warn = e.pass === false; extra = `${e.n > 1 ? ` · 第 ${e.n} 次` : ""} · ${e.pass === false ? "未通过" : "通过"}`; b = `<ul class="ev4-mini">${LEVELS.map(([lt], i) => { const cs = arr((arr(e.levels).find((x) => +x.id === i + 1) || {}).checks), ok = cs.filter((c) => c.pass || c.finding).length; return `<li class="${ok === cs.length ? "ok" : "no"}"><span class="ev4-n">${i + 1}</span>${lt}<span class="spacer"></span>${cs.some((c) => c.finding) ? `<span class="ev4-f">${cs.filter((c) => c.finding).length} 项运行越限</span>` : ""}<span class="num">${cs.filter((c) => c.pass).length}/${cs.length}</span></li>`; }).join("")}</ul>`; }
    if (e.kind === "replan") { warn = true; b = `<p>${esc(e.trigger_zh || "")}</p><p><b>调整：</b>${esc(e.action_zh || "")}</p>`; }
    if (e.kind === "record") b = `<p>${arr(o.code).filter((x) => !/__pycache__/.test(x.path || x)).length} 个代码文件、${arr(o.inputs).length} 个输入文件已登记校验值，运行环境与关键结果一并归档。</p>`;
    if (e.kind === "report") b = `<p>${esc(e.summary_zh || "")}</p>`;
    return `<div class="ev ev-box clickable ${warn ? "warn" : ""} ${e.kind === "report" ? "ans" : ""}" data-i="${e.i}"><div class="sub-h">${icon(ic, "sm")}${t}${extra}</div>${b}</div>`;
  }
  function evFull(e, head) {
    const [t, ic] = EV7[e.kind], o = e.data || {}, h = head(t, ic);
    const dl = (rows) => `<dl class="kv">${rows.filter(([, v]) => v).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("")}</dl>`;
    const files = (xs) => `<ul class="ws-files">${arr(xs).map((f) => `<li><code>${esc(f.path || f.name || "")}</code><span class="faint mono">${esc(String(f.sha256 || "").slice(0, 12))}</span></li>`).join("")}</ul>`;
    switch (e.kind) {
      case "objective": return h + dl([["研究对象", esc(o.object_zh || "")], ["计算任务", esc(o.task_zh || "")], ["已知数据", esc(arr(o.inputs_zh).join("；"))], ["缺少数据", esc(arr(o.missing_zh).join("；"))], ["运行条件", esc(arr(o.conditions_zh).join("；"))], ["物理约束", esc(arr(o.constraints_zh).join("；"))], ["输出结果", esc(arr(o.outputs_zh).join("、"))], ["评价标准", lis(arr(o.criteria).map((c) => `${esc(c.quantity_zh || "")}${c.limit != null ? `：${limTxt(c.limit)} ${esc(c.unit === "1" ? "" : c.unit || "")}` : ""} <span class="faint">第 ${esc(c.level)} 级</span>`))]]);
      case "plan": return h + `<div class="table-wrap"><table class="t"><thead><tr><th>任务</th><th>智能体</th><th>依赖</th></tr></thead><tbody>${arr(o.tasks).map((x) => `<tr><td>${esc(x.id || "")} ${esc(x.name_zh || "")}</td><td>${esc(x.agent || "")}</td><td>${esc(arr(x.depends).join("、") || "—")}</td></tr>`).join("")}</tbody></table></div>`;
      case "env": return h + dl(arr(e.items).map((x) => [x.item_zh || "", `${esc(x.value_zh || "")}${x.ok === false ? ` ${badge("warn", "需处理")}<div class="faint">${esc(x.advice_zh || "")}</div>` : ""}`]));
      case "mapping": return h + `<div class="table-wrap"><table class="t map-t"><thead><tr><th>类别</th><th>原方法</th><th>目标系统</th><th>处理方式</th></tr></thead><tbody>${arr(o.rows).map((r) => `<tr><td><b>${esc(r.kind_zh || "")}</b></td><td>${esc(r.method_zh || "")}</td><td>${esc(r.target_zh || "")}</td><td>${esc(r.handling_zh || "")}</td></tr>`).join("")}</tbody></table></div>${arr(o.assumed).length ? `<div class="sub-h" style="margin-top:12px">补充取值与来源</div>${lis(arr(o.assumed).map((a) => `${esc(a.name_zh || "")}：${esc(isNum(a.value) ? num(a.value) : a.value || "")} ${esc(a.unit === "1" ? "" : a.unit || "")} <span class="faint">${esc(a.source_zh || "")}</span>`))}` : ""}`;
      case "algorithm": return h + `<p><b>${esc(o.method_zh || "")}</b></p>${arr(o.equations).map((q) => `<div class="kn"><div><b>${esc(q.name_zh || "")}</b>${q.code ? `<code class="kn-code">${esc(q.code)}</code>` : ""}</div><div class="kn-eq">${mathOf(q)}</div></div>`).join("")}${arr(o.iteration_zh).length ? `<div class="sub-h" style="margin-top:12px">迭代步骤</div><ol class="tight">${arr(o.iteration_zh).map((x) => `<li>${esc(x)}</li>`).join("")}</ol>` : ""}${o.convergence_zh ? `<p class="faint">收敛判据：${esc(o.convergence_zh)}</p>` : ""}`;
      case "migration": return h + resTable(o.results, 99) + (arr(o.changes_zh).length ? `<div class="sub-h" style="margin-top:12px">适配内容</div>${lis(arr(o.changes_zh).map(esc))}` : "") + (isNum(o.residual) ? `<p class="faint">最大残差 ${num(o.residual)}</p>` : "");
      case "evaluation": return h + levelCards(e.levels, {});
      case "replan": return h + dl([["未通过项", esc(e.trigger_zh || "")], ["调整措施", esc(e.action_zh || "")], ["重新执行", esc(arr(e.rerun).map((x) => ({ mapping: "约束映射", build: "代码生成", migrate: "迁移计算" }[x] || x)).join("、"))]]);
      case "record": return h + `<div class="sub-h">代码</div>${files(o.code)}<div class="sub-h" style="margin-top:12px">输入数据</div>${files(o.inputs)}`;
      case "report": return h + `<div class="md ws-md" data-md="${esc(e.md || "")}"><p class="faint">加载中…</p></div>`;
      default: return h + evBox(e);
    }
  }

  // section 1 of a paper page: the paper's own abstract, verbatim (English stays English, Chinese stays Chinese)
  function abstractCard(d) {
    const a = d.v2 && d.v2.abstract;
    if (!a || !a.text) return `<div class="abstract-card fade-in"><p class="faint" style="margin:0">摘要待补充。</p></div>`;
    const zh = /[\u4e00-\u9fff]/.test(a.text.slice(0, 120));
    return `<div class="abstract-card fade-in"><div class="abs-text" lang="${zh ? "zh" : "en"}">${a.text.split(/\n{2,}/).map((x) => `<p>${esc(x)}</p>`).join("")}</div></div>`;
  }
  function methodCard(d) {
    const p = d.paper || {}, mo = (d.v2 && d.v2.model) || d.model;
    if (!p.summary_zh && !p.method_zh) return "";
    return `<div class="card method-card fade-in"><h3>${icon("book")}${UI.methodTitle}</h3>${p.summary_zh ? `<p class="prose" style="margin:0">${esc(p.summary_zh)}</p>` : ""}
      <dl class="kv" style="margin-top:12px">${p.method_zh ? `<dt>${UI.methodProposed}</dt><dd>${esc(p.method_zh)}</dd>` : ""}${p.case_zh ? `<dt>${UI.methodCase}</dt><dd>${esc(zhTerms(p.case_zh))}</dd>` : ""}${mo && (mo.note_zh || mo.type) ? `<dt>${UI.methodModel}</dt><dd>${esc(mo.note_zh || mo.type)}</dd>` : ""}</dl></div>`;
  }

  // ---- figure comparison: original paper figure vs reproduction ----------------------------------
  function figPlan(d) {
    const figs = d.figures || [], pairs = (d.v2 && d.v2.figure_pairs) || [];
    const resolve = (r) => { if (!r) return null; if (figs.includes(r)) return r; if (String(r).includes("/")) return r; return figs.find((f) => f.split("/").pop() === r) || null; };
    const isInput = (p) => p.kind === "input";
    const pub = (p) => Object.assign({}, p, { title_zh: p.title_public_zh || p.title_zh, note_zh: p.note_public_zh != null ? p.note_public_zh : p.note_zh, hasPublicNote: p.note_public_zh != null });
    const main = pairs.filter((p) => !isInput(p) && p.orig && resolve(p.repro)).map((p) => Object.assign(pub(p), { src: resolve(p.repro) }));
    const used = new Set(main.map((p) => p.src));
    const inputs = [];
    pairs.filter((p) => isInput(p) && resolve(p.repro)).forEach((p) => { const s = resolve(p.repro); if (!used.has(s)) { used.add(s); const q = pub(p); inputs.push({ src: s, title: q.title_zh, note: q.note_zh, noteText: q.note_zh || "" }); } });
    const extra = [];
    pairs.filter((p) => !isInput(p) && !p.orig && resolve(p.repro)).forEach((p) => { const s = resolve(p.repro); if (!used.has(s)) { used.add(s); const q = pub(p); extra.push({ src: s, title: q.title_zh, note: q.note_zh, pubNote: q.hasPublicNote }); } });
    const fine = !!(d.v2 && d.v2.refined);  // one reproduced chart per original chart: the drafts of the first rounds are not listed
    if (!fine) figs.forEach((f) => { if (!used.has(f)) { used.add(f); extra.push({ src: f, title: null }); } });
    const notes = (d.v2 && d.v2.notes) || {};
    const noteOf = (src, fallback) => notes[src] || notes[String(src).split("/").pop()] || fallback || "";
    main.forEach((p) => { p.noteText = p.hasPublicNote ? (p.note_zh || "") : noteOf(p.src, p.note_zh); });
    extra.forEach((x) => { x.noteText = x.pubNote ? (x.note || "") : noteOf(x.src, x.note); });
    if (d.final === "failed") [...main, ...extra, ...inputs].forEach((x) => { x.noteText = ""; });  // failed: captions only, no remarks
    return { main, extra, inputs };
  }
  const figName = (s) => String(s).split("/").pop().replace(/\.(png|jpe?g|svg)$/i, "").replace(/[_-]+/g, " ");
  function figEl(key, kind, src, label, caption, related, note, size) {
    const wh = Array.isArray(size) && size.length === 2 && size.every((x) => x > 0) ? ` style="aspect-ratio:${+size[0]}/${+size[1]};height:auto"` : "";  // space reserved before the image loads
    const url = fileUrl(key, src);
    const lab = kind === "orig" ? `${UI.figOrig}${label ? " · " + label : ""}` : kind === "input" ? UI.figInput : UI.figRepro;
    note = zhTerms(note || ""); caption = zhTerms(caption || "");
    return `<figure class="fig2 ${kind}" data-src="${esc(url)}" data-cap="${esc(lab + (caption ? "：" + caption : "") + (note ? "　" + UI.figNoteLab + note : ""))}">
      <div class="fig-lab"><span class="tag ${kind}">${esc(lab)}</span>${related ? `<span class="fig-note" data-tip="${esc(UI.figRelated)}">${esc(UI.figRelated)}</span>` : ""}</div>
      <div class="fig-img"><img loading="lazy"${wh} src="${esc(url)}" alt="${esc(lab)}"></div>
      <figcaption>${esc(caption || "")}${note ? `<div class="fig-note-line">${esc(UI.figNoteLab + note)}</div>` : ""}</figcaption></figure>`;
  }
  function figBlock(d) {
    const { main, extra, inputs } = figPlan(d), key = d.key, m = d.meta || {};
    const inputHtml = inputs.length ? `<div class="fig-extra fig-inputs"><div class="sub-h">${esc(UI.figInput)}</div><p class="scope-note" style="margin:0 0 10px">${esc(UI.figInputLead)}</p><div class="fig-grid">${inputs.map((x) => figEl(key, "input", x.src, null, x.title || "", false, x.noteText)).join("")}</div></div>` : "";
    const extraHtml = extra.length ? `<div class="fig-extra"><div class="sub-h">${main.length ? esc(UI.figExtra) : ""}</div><div class="fig-grid">${extra.map((x) => figEl(key, "repro", x.src, null, x.title || "", false, x.noteText)).join("")}</div></div>` : "";
    if ((d.v2 || {}).no_charts) return `<p class="scope-note" style="margin-top:0">${esc(UI.noCharts)}</p>` + inputHtml;
    if (!main.length) return (extra.length ? `<p class="scope-note" style="margin-top:0">${esc(UI.figOnlyRepro)}</p>` : inputs.length ? "" : `<div class="card">${empty("image", UI.figNone, UI.figNoneHint)}</div>`) + extraHtml + inputHtml;
    const rel = (p) => p.match === "related";
    const side = state.figMode !== "stack";
    const body = side
      ? `<div class="fig-pairs">${main.map((p) => `<div class="fig-pair">${figEl(key, "orig", p.orig, p.orig_label, p.orig_caption_zh, false, "", p.orig_size)}${figEl(key, "repro", p.src, null, p.title_zh || figName(p.src), rel(p), p.noteText, p.size)}</div>`).join("")}</div>`
      : `<div class="fig-stack-wrap"><div class="fig-stack" style="grid-template-columns:repeat(${main.length},minmax(240px,1fr))">
          <div class="row-lab" style="grid-column:1/-1">${UI.figRowOrig}</div>${main.map((p) => figEl(key, "orig", p.orig, p.orig_label, p.orig_caption_zh, false, "", p.orig_size)).join("")}
          <div class="row-lab" style="grid-column:1/-1">${UI.figRowRepro}</div>${main.map((p) => figEl(key, "repro", p.src, null, p.title_zh || figName(p.src), rel(p), p.noteText, p.size)).join("")}</div></div>`;
    const au = m.authors || [];
    const who = au.length ? au.slice(0, 3).join(", ") + (au.length > 3 ? " 等" : "") : (m.label || "");
    return `${body}<p class="fig-cite">${esc(UI.figCite(who, m.year, m.venue))}</p>${extraHtml}${inputHtml}`;
  }
  function figSection(d) {
    const { main } = figPlan(d);
    return `<div class="section-title"><h2>${UI.secFigs}</h2><span class="count">${main.length ? `${main.length} 组对照` : ""}</span><span class="spacer"></span>
      ${main.length ? `<div class="seg" id="fig-mode"><button data-m="side" class="${state.figMode !== "stack" ? "on" : ""}">${UI.figSide}</button><button data-m="stack" class="${state.figMode === "stack" ? "on" : ""}">${UI.figStack}</button></div>` : ""}</div>
      ${d.v2 && d.v2.refined ? `<p class="sec-lead">${esc(UI.figFine)}</p>` : ""}<div id="fig-block">${figBlock(d)}</div>${d.v2 && d.v2.refined_notes ? `<div class="sub-block">${foldCard("仿真说明", "输入数据来源、标定与假设参数、与原图的差异", `<div class="md">${md(d.v2.refined_notes.replace(/^# .*\n/, ""))}</div>`)}</div>` : ""}`;
  }
  function wireFigs(root, d) {
    const wireLb = () => {
      const all = $$("#fig-block figure.fig2", root);
      all.forEach((f) => f.addEventListener("click", (e) => {
        if (e.target.closest(".fig-note") || f.classList.contains("missing")) return;
        const ok = all.filter((x) => !x.classList.contains("missing"));
        lightbox(ok.map((x) => ({ src: x.dataset.src, cap: x.dataset.cap })), ok.indexOf(f));
      }));
    };
    $$("#fig-mode button", root).forEach((b) => b.addEventListener("click", () => {
      state.figMode = b.dataset.m; $$("#fig-mode button", root).forEach((x) => x.classList.toggle("on", x === b));
      $("#fig-block", root).innerHTML = figBlock(d); wireLb();
    }));
    wireLb();
  }
  const FIG_WORDS = [[/suite|condition/, "各工况结果"], [/converg/, "收敛过程"], [/resid/, "残差"], [/perform|timing|time|speed/, "计算时间"], [/reference|ref_err|error|err|deviation|diff/, "与参考解的偏差"],
    [/compar/, "方法对比"], [/volt/, "电压"], [/angle/, "相角"], [/temp|ts_|tr_/, "温度"], [/pressure|press/, "气压"], [/mass|flow/, "流量"], [/loss/, "损耗"], [/load|stress/, "负荷工况"], [/original/, "原始算例"], [/base/, "基态"], [/heat/, "热网"], [/gas/, "气网"], [/power|electric/, "电网"]];
  function figCaption(f, i) {
    const n = String(f).split("/").pop().toLowerCase(), words = [];
    FIG_WORDS.forEach(([re, w]) => { if (re.test(n) && !words.includes(w)) words.push(w); });
    return words.length ? words.slice(0, 3).join(" · ") : `仿真结果图 ${i + 1}`;
  }
  function gallery(key, figs, group) {
    if (!figs || !figs.length) return "";
    return `<div class="gallery" data-g="${group}">${figs.map((f, i) => { const cap = figCaption(f, i); return `<figure class="fig" style="margin:0" data-i="${i}" data-src="${esc(fileUrl(key, f))}" data-cap="${esc(cap)}"><img loading="lazy" src="${esc(fileUrl(key, f))}" alt="${esc(cap)}"><figcaption class="cap"><span>${esc(cap)}</span></figcaption></figure>`; }).join("")}</div>`;
  }
  function wireGallery(root) {
    $$(".gallery", root).forEach((g) => {
      const items = $$(".fig", g).map((f) => ({ src: f.dataset.src, cap: f.dataset.cap }));
      $$(".fig", g).forEach((f) => f.addEventListener("click", () => lightbox(items, +f.dataset.i)));
    });
  }

  // ---- numeric targets --------------------------------------------------------------------------
  // drop reviewer wording ("经审计剔除", "读图有误") from target descriptions; the 不计分 badge already says it
  const auditScrub = (t) => (t ? zhTerms(String(t).replace(/[（(][^（）()]*(审计|剔除|读图有误|读图误差)[^（）()]*[)）]/g, "").replace(/[，,；;]?\s*(读图有误|读图误差大)[^，,；;。]*[，,；;]?\s*(不计分|已剔除)?/g, "")).trim() : t);
  function targetsSection(d, page) {
    const rows = d.targets || [], tz = (d.v2 && d.v2.targets_zh) || {};
    const scored = rows.filter((r) => r.status !== "skip" && !r.calibrated);
    const cnt = { ok: 0, off: 0, missing: 0 };
    scored.forEach((r) => { if (cnt[r.status] != null) cnt[r.status]++; });
    const nCal = rows.filter((r) => r.calibrated).length, nSkip = rows.filter((r) => r.status === "skip" && !r.calibrated).length;
    const head = `<div class="section-title"><h2>${UI.secTargets}</h2><span class="count">${esc(UI.targetsCount(scored.length, nCal + nSkip, roundWords((d.best || {}).tag)))}</span><span class="spacer"></span><div class="row wrap">${badge("ok", `容差内 ${cnt.ok}`)}${badge("off", `超差 ${cnt.off}`)}${cnt.missing ? badge("missing", `未给出 ${cnt.missing}`) : ""}${nCal ? badge("warn", `已标定 ${nCal}`, "", UI.calibratedTip) : ""}${nSkip ? badge("skip", `不计分 ${nSkip}`) : ""}</div></div>
      <p class="sec-lead">${esc(UI.targetsHidden)}</p>`;
    if (!rows.length) return head + `<div class="card">${empty("target", UI.targetsEmpty, "")}</div>`;
    const vu = (v, u) => (v == null || v === "" ? "—" : `${num(v)}${u ? `<span class="u">${esc(u)}</span>` : ""}`);
    const pctTol = (t) => pct(t, Math.abs(t * 100 - Math.round(t * 100)) > 1e-9 ? 1 : 0);
    const body = pageSlice(rows, page || 1, PER).map((r) => {
      const z0 = tz[r.id] || {}, z = Object.assign({}, z0, { name_zh: auditScrub(z0.name_zh), meaning_zh: auditScrub(z0.meaning_zh), cond_zh: auditScrub(z0.cond_zh) }), ui = unitInfo(z.unit || r.unit), u = ui.u;
      const re = r.rel_err;
      const tolTxt = r.tol_abs != null && isNum(r.tol_rel) ? `±${vu(r.tol_abs, u)} ${UI.tolOr} ±${pctTol(r.tol_rel)}` : r.tol_abs != null ? `±${vu(r.tol_abs, u)}` : isNum(r.tol_rel) ? `±${pctTol(r.tol_rel)}` : "—";
      // the same tolerance in the other form, so absolute and relative tolerances read alike
      const ref0 = isNum(r.ref) && r.ref !== 0 ? Math.abs(r.ref) : null;
      const tolEq = !ref0 || (r.tol_abs != null && isNum(r.tol_rel)) ? "" : r.tol_abs != null && isNum(r.tol_abs) ? `≈ ±${pct(r.tol_abs / ref0, r.tol_abs / ref0 < 0.1 ? 1 : 0)}` : isNum(r.tol_rel) ? `≈ ±${num(r.tol_rel * ref0)}${u ? " " + u : ""}` : "";
      const unitNote = ui.note ? `<span class="tm">${esc(ui.note)}</span>` : "";
      const name = z.name_zh ? `<div class="tq" data-tip="${esc(UI.enTip(r.quantity || ""))}">${esc(z.name_zh)}${unitNote}</div>${z.meaning_zh ? `<div class="tm">${esc(z.meaning_zh)}</div>` : ""}` : `<div class="tq en">${esc(r.quantity || r.id)}${unitNote}</div>`;
      const st = badge(r.status, TSTAT[r.status] || r.status, "", r.status === "skip" && !r.calibrated ? UI.skipTip : "") + (r.calibrated ? ` <span class="chip warn-soft" data-tip="${esc(UI.calibratedTip)}">${UI.calibrated}</span>` : "");
      return `<tr class="row-${esc(r.status)}"><td class="tname"><span class="tid mono">${esc(r.id)}</span>${name}</td><td class="tcond">${esc(z.cond_zh || "—")}</td>
        <td class="r num">${r.ref == null && r.status === "missing" ? `<span class="faint" data-tip="${esc(UI.sealedTip)}">${UI.sealed}</span>` : vu(r.ref, u)}</td><td class="r num strong">${vu(r.got, u)}</td>
        <td class="r num">${isNum(re) ? (re === 0 ? "0%" : re < 0.0001 ? "<0.01%" : pct(re, re < 0.1 ? 2 : 1)) : isNum(r.abs_err) ? `Δ ${vu(r.abs_err, u)}` : "—"}</td>
        <td class="r num faint">${tolTxt}${tolEq ? `<small class="tol-eq">${esc(tolEq)}</small>` : ""}</td><td class="nowrap">${st}</td></tr>`;
    }).join("");
    const C = UI.targetsCols;
    return head + `<div class="card pad-0"><div class="table-wrap"><table class="t targets"><thead><tr><th>${C[0]}</th><th>${C[1]}</th><th class="r">${C[2]}</th><th class="r">${C[3]}</th><th class="r">${C[4]}</th><th class="r">${C[5]}</th><th>${C[6]}</th></tr></thead><tbody>${body}</tbody></table></div>
      ${rows.length > PER ? `<div class="pager-wrap">${pager("tg", rows.length, page || 1, PER, UI.totalRows)}</div>` : ""}
      <div class="card-foot">${icon("lock", "sm")} ${esc(UI.targetsFoot)}</div></div>`;
  }
  // copy each column header into data-label so narrow screens can show tables as stacked cards
  function labelCells(root) {
    $$("table.targets, table.rob, table.conv, table.stk", root).forEach((t) => {
      const head = t.querySelector("thead tr") || t.querySelector("tr");
      const labs = head ? Array.from(head.children).map((c) => c.textContent.replace(/[ⓘ↕↑↓]/g, "").trim()) : [];
      $$("tbody tr, tr", t).forEach((tr) => { if (tr === head) return; Array.from(tr.children).forEach((td, i) => { if (labs[i]) td.setAttribute("data-label", labs[i]); }); });
    });
  }
  function wireTargets(root, d) {
    const sec = $("#s-targets", root); if (!sec) return;
    // page change: redraw the table in place and keep its header in view
    const go = (p) => { sec.innerHTML = targetsSection(d, p); labelCells(sec); wirePager(sec, "tg", go); if (sec.getBoundingClientRect().top < 0) scrollTo({ top: sec.getBoundingClientRect().top + scrollY - 110 }); };
    wirePager(sec, "tg", go);
  }
  // reviewer bookkeeping and pipeline housekeeping are not shown to visitors
  const INTERNAL_EV = /^\s*(独立核查|审计|audit)|staging|restaged|已存档|重置/i;
  // curated timeline: only the final reading of the paper, the rounds that count, the final verdict and,
  // when the reproduction succeeded, the IES134 comparison; superseded runs and pipeline notes are left out
  function timeline(d) {
    const evs = d.events || [], hist = {}; (d.history || []).forEach((h) => { hist[h.tag] = h; });
    let start = 0; evs.forEach((e, i) => { if (/^读论文与设定隐藏目标|^\s*prep\s*开始/.test(String(e.text || ""))) start = i; });
    const out = [];
    const put = (key, t, text) => { const i = out.findIndex((x) => x.key === key); if (i >= 0) out.splice(i, 1); out.push({ key, t, text }); };
    evs.slice(start).forEach((e) => {
      const t = String(e.text || ""); let m;
      if (/^读论文与设定隐藏目标|^\s*prep\s*开始/.test(t)) put("prep0", e.t, "开始研读论文并设定评分目标");
      else if (/^\s*prep\s*完成/.test(t)) put("prep1", e.t, "论文研读完成，评分目标已封存");
      else if ((m = /复现\s*([ABC]\d+)\s*开始/.exec(t)) && hist[m[1]]) put("s" + m[1], e.t, `${roundWords(m[1])}开始`);
      else if ((m = /^\s*([ABC]\d+)\s*结束/.exec(t)) && hist[m[1]]) { const h = hist[m[1]]; put("e" + m[1], e.t, `${roundWords(m[1])}结束：${VERDICT[h.verdict] || h.verdict}（${h.n_ok}/${h.n} 个目标在容差内）`); }
      else if (/^\s*完成[：:]/.test(t) && isAttempted(d)) put("done", e.t, `复现完成：${VERDICT[d.final]}`);
      else if (/IES134 对比开始/.test(t) && iesOk(d)) put("i0", e.t, "工程迁移开始");
      else if (/IES134 对比完成/.test(t) && iesOk(d)) put("i1", e.t, `工程迁移完成${d.ies134.applicable ? "：" + (APPL[d.ies134.applicable] || "") : ""}`);
    });
    return out;
  }
  function eventsHtml(d, page) {
    const ev = timeline(d).slice().reverse();
    return ev.length ? pageSlice(ev, page, PER).map((e) => `<div class="ev"><time>${hm(e.t)}</time><span>${esc(e.text)}</span></div>`).join("") + (ev.length > PER ? pager("ev", ev.length, page, PER, UI.totalRows) : "") : '<div class="faint" style="padding:12px 0">暂无事件</div>';
  }
  function wireEvents(root, d) {
    const el = $("#ev-list", root); if (!el) return;
    const go = (p) => { el.innerHTML = eventsHtml(d, p); wirePager(el, "ev", go); };
    wirePager(el, "ev", go);
  }

  // ---- claims ---------------------------------------------------------------------------------
  function claimsSection(d) {
    const cl = d.claims || [], czMap = (d.v2 && d.v2.claims_zh) || {};
    const head = `<div class="section-title"><h2>${UI.secClaims}</h2></div><p class="sec-lead">${esc(UI.claimsLead)}</p>`;
    if (!cl.length) return head + `<div class="card">${empty("scale", UI.claimsEmpty, UI.claimsEmptyHint)}</div>`;
    return head + `<div class="claims">${cl.map((c) => {
      const pp = c.paper || {}, ou = c.ours || {};
      const vals = [pp.proposed, pp.baseline, ou.proposed, ou.baseline].filter(isNum).map(Math.abs);
      const mx = Math.max(1e-12, ...vals);
      const lowerBetter = c.direction ? c.direction === "lower_better" : isNum(pp.proposed) && isNum(pp.baseline) && pp.proposed !== pp.baseline ? pp.proposed < pp.baseline : !/lambda|margin|accura|eens|gain/i.test(c.metric || "");
      const better = (a, b) => (isNum(a) && isNum(b) && a !== b ? ((a < b) === lowerBetter ? "p" : "b") : "");
      const bar = (lab, v, base, win) => `<div class="bar ${base ? "base" : ""} ${win ? "win" : ""}"><span class="faint">${lab}</span><span class="tr"><i style="width:${isNum(v) ? Math.max(2, (Math.abs(v) / mx) * 100) : 0}%"></i></span><b>${num(v)}</b></div>`;
      const bp = better(pp.proposed, pp.baseline), bo = better(ou.proposed, ou.baseline);
      const cz = czMap[c.id] || {}, mz = metricZh(c.metric);
      const mName = cz.metric_zh || (mz && mz[0]) || "", mUnit = cz.unit != null && cz.unit !== "" ? cz.unit : mz ? mz[1] : "";
      const stZh = cz.statement_zh || c.statement_zh;
      const ov = ((d.v2 && d.v2.claims_override) || {})[c.id], verdict = (ov && ov.verdict) || c.verdict;
      return `<div class="card claim fade-in"><div><div class="mt"><span class="mono" style="font-weight:600;color:var(--text-2)">${esc(c.id)}</span>${mName ? `<span class="chip outline">${esc(mName)}${mUnit ? `（${esc(unitInfo(mUnit).u || mUnit)}）` : ""}</span>` : ""}</div><div class="st ${stZh ? "" : "en"}" style="margin-top:6px">${esc(zhTerms(stZh) || c.statement || "")}</div></div>
        <div class="cmp"><div class="side"><div class="h"><span>${UI.claimPaper}</span><span>${lowerBetter ? UI.lowerBetter : UI.higherBetter}</span></div><div class="bars">${bar(UI.claimProp, pp.proposed, false, bp === "p")}${bar(UI.claimBase, pp.baseline, true, bp === "b")}</div></div>
          <div class="side"><div class="h"><span>${UI.claimOurs}</span></div><div class="bars">${bar(UI.claimProp, ou.proposed, false, bo === "p")}${bar(UI.claimBase, ou.baseline, true, bo === "b")}</div></div></div>
        <div class="claim-foot">${badge(verdict, CLAIMV[verdict] || verdict, "lg")}<span class="faint" style="font-size:12px">${isNum(c.ratio) && !ov ? esc(UI.ratio(num(c.ratio, { p: 3 }))) : ""}</span>${ov && ov.reason_zh ? `<div class="claim-note">${esc(zhTerms(ov.reason_zh))}</div>` : ""}</div></div>`;
    }).join("")}</div><div class="faint" style="font-size:12px;margin-top:10px">${icon("info", "sm")} ${esc(UI.claimsNote)}</div>`;
  }

  // ---- collapsed blocks at the bottom -------------------------------------------------------------
  function moreBlocks(d) {
    const det = (k, title, count, body) => `<details class="more" data-k="${k}"><summary><span>${esc(title)}</span>${count ? `<span class="count">${esc(count)}</span>` : ""}<span class="spacer"></span>${icon("chevD", "sm caret")}</summary><div class="more-body">${body}</div></details>`;
    const r = d.supp_leads || {}, leads = r.leads || [], mm = d.meta || {};
    const up = mm.supplied && mm.supplied.n_files ? `<p class="muted" style="margin:0 0 10px">${esc(UI.suppUploaded(mm.supplied.n_files, bytes(mm.supplied.bytes || 0)))}</p>` : "";
    const supp = up + (leads.length ? `${r.summary_zh ? `<p style="margin:0 0 12px">${esc(r.summary_zh)}</p>` : ""}<div class="leads">${leads.map(leadRow).join("")}</div><p class="faint" style="margin:12px 0 0;font-size:12px">${esc(UI.suppFoot)}</p>` : `<p class="faint" style="margin:0">${UI.suppNone}</p>`);
    return det("process", UI.moreProcess, `${(d.history || []).length} 轮`, roundsCard(d)) +
      det("supp", UI.moreSupp, leads.length ? `${leads.length} 条` : "", supp) +
      det("reports", UI.moreReports, "", reportsCard(d)) +
      det("audit", UI.moreAudit, "", auditCard(d));
  }

  // ---- supplementary-data leads ------------------------------------------------------------
  const LEAD_KIND = { repository: ["数据/代码仓库", "db"], publisher_supplement: ["出版社补充材料", "book"], cited_source: ["引用文献中的数据", "fileText"],
    on_request: ["向作者索取", "user"], standard_case: ["标准算例", "net"], tool: ["软件/工具", "cpu"], other: ["其他线索", "spark"] };
  const httpChip = (h) => {
    if (h == null || h === "") return "";
    const n = Number(h);
    if (n >= 200 && n < 400) return `<span class="chip ok-soft" title="HEAD ${esc(h)}">可访问</span>`;
    if (n === 404 || n === 410) return `<span class="chip bad-soft" title="HTTP ${esc(h)}">链接失效</span>`;
    return `<span class="chip" title="${esc(h)}">未确认${isNaN(n) ? "" : " " + esc(h)}</span>`;
  };
  function leadRow(x) {
    const k = LEAD_KIND[x.kind] || LEAD_KIND.other;
    const safe = x.url && /^https?:\/\//i.test(x.url);
    const link = safe ? `<a href="${esc(x.url)}" target="_blank" rel="noopener noreferrer nofollow" class="mono lead-url">${icon("ext", "sm")}${esc(x.url.replace(/^https?:\/\//, "").slice(0, 90))}</a>` : "";
    return `<div class="slead"><div class="lk"><span class="chip">${icon(k[1], "sm")}${k[0]}</span>${x.confidence === "high" ? '<span class="chip accent">可信度高</span>' : x.confidence === "low" ? '<span class="chip">可信度较低</span>' : ""}${httpChip(x.http)}</div>
      <div class="lb">${x.what_zh ? `<div class="lw">${esc(x.what_zh)}</div>` : ""}${link}${x.ref ? `<div class="lr">${esc(x.ref)}</div>` : ""}${x.needed_zh ? `<div class="ln">${icon("target", "sm")}${esc(x.needed_zh)}</div>` : ""}</div></div>`;
  }

  function feasCard(d) {
    const f = (d.paper || {}).feasibility || {};
    const s = isNum(f.score) ? f.score : (d.status || {}).feasibility;
    const bars = Array.from({ length: 5 }, (_, i) => `<i class="${isNum(s) && s >= i + 1 ? "on" : isNum(s) && s > i ? "half" : ""}"></i>`).join("");
    const DATA = { complete: "数据完整", mostly: "数据基本完整", partial: "数据部分缺失", missing: "数据缺失" };
    const pl = (d.paper || {}).ies134 || {};
    return `<div class="card fade-in"><h3>${icon("flask")}${UI.moreFeas}</h3>
      <div class="row" style="gap:14px"><div style="font-size:28px;font-weight:600" class="num">${isNum(s) ? s : "—"}<span class="faint" style="font-size:14px;font-weight:500"> / 5</span></div><div><div class="feas">${bars}</div>${f.data ? `<div style="margin-top:8px">${badge(f.data === "complete" ? "ok" : f.data === "mostly" ? "info" : f.data === "partial" ? "warn" : "bad", DATA[f.data] || f.data)}</div>` : ""}</div></div>
      ${f.why_zh ? `<p class="prose" style="margin:14px 0 0">${esc(f.why_zh)}</p>` : ""}
      ${Array.isArray(f.solver_needs) && f.solver_needs.length ? `<div class="row wrap" style="margin-top:12px"><span class="faint" style="font-size:12px">求解需求</span>${f.solver_needs.map((x) => `<span class="chip outline mono">${esc(x)}</span>`).join("")}</div>` : ""}
      ${pl.plan_zh || pl.risk_zh ? `<div style="margin-top:14px;padding-top:12px;border-top:1px dashed var(--border);font-size:12px"><div class="faint" style="margin-bottom:4px">IES134 预判（读论文时）</div>${pl.plan_zh ? `<div>${esc(pl.plan_zh)}</div>` : ""}${pl.risk_zh ? `<div class="muted" style="margin-top:4px">${icon("alert", "sm")} ${esc(pl.risk_zh)}</div>` : ""}</div>` : ""}
      ${!isNum(s) ? `<p class="faint" style="font-size:12px;margin-top:10px">读完论文后给出可行性评分（1–5，表示数据完整程度与实现难度）。</p>` : ""}</div>`;
  }

  function roundsCard(d) {
    const hist = d.history || [], best = d.best || {}, ev = (d.events || []).slice().reverse();
    const rows = hist.map((h) => {
      const col = VCOLOR[h.verdict] || "var(--accent)";
      const flags = [h.timed_out ? badge("warn", "超时") : "", h.rerun_ok === false ? badge("bad", "重跑失败") : "", h.hardcode ? badge("warn", `硬编码 ${h.hardcode}`) : "", h.sealed_access ? badge("bad", "访问隐藏目标") : ""].join("");
      return `<div class="round ${h.tag === best.tag ? "best" : ""}">
        <div class="tg">${tierTag(h.tier)}<span class="faint">第 ${esc(String(h.tag).slice(1))} 轮</span></div>
        <div class="rv">${badge(h.verdict, VERDICT[h.verdict] || h.verdict, "nodot")}${h.tag === best.tag ? ' <span class="chip accent" style="height:20px;font-size:11px">最佳</span>' : ""}</div>
        <div class="scorewrap"><div class="scorebar" style="--c:${col}"><div class="f" style="width:${(h.score || 0) * 100}%"></div><div class="m" style="left:30%"></div><div class="m pass" style="left:60%"></div></div><b>${pct(h.score)}</b></div>
        <div class="num hide-sm">${h.n_ok}/${h.n} <span class="faint">目标</span></div>
        <div class="num hide-sm faint" style="font-size:12px">${dur(h.wall_s)}</div>
        <div class="flags flags-col">${flags || '<span class="faint" style="font-size:12px">无异常</span>'}</div></div>`;
    }).join("");
    const emptyTxt = d.final === "skipped" ? ["暂未进入复现", esc((d.live || {}).skip_reason || "暂缓：待补充数据后处理。")] :
      d.final === "error" ? ["没有完成的复现轮次", "复现开始前处理中断，原因见上方结论卡片。"] : ["尚无复现轮次", "读完论文后开始盲复现。"];
    return `<div class="grid g-2-1"><div class="card pad-0">${hist.length ? `<div class="rounds"><div class="round head"><div>轮次</div><div>结论</div><div>得分</div><div class="hide-sm">达标</div><div class="hide-sm">耗时</div><div class="flags-col">标记</div></div>${rows}</div>` : empty("layers", emptyTxt[0], emptyTxt[1])}</div>
      <div class="card pad-0"><div class="card-head"><h3>${icon("activity")}过程记录</h3><span class="spacer"></span><span class="faint" style="font-size:12px">${timeline(d).length} 条</span></div><div class="events" id="ev-list">${eventsHtml(d, 1)}</div></div></div>`;
  }

  function reportsCard(d) {
    const r = Object.assign({}, d.reports || {});
    delete r["brief.md"];
    const names = [["REPORT.md", "复现报告"], ["ASSUMPTIONS.md", "自主理解与假设"], ["ADAPTATION.md", "迁移修改说明"], ["REPORT_IES134.md", "工程应用报告"]];
    d._reports = r;
    const first = names.find(([n]) => r[n]);
    if (!first) return `<div class="card">${empty("fileText", "暂无报告", "每轮复现结束后会写出中文复现报告与假设记录。")}</div>`;
    return `<div class="card pad-0"><div class="tabs" data-tabs="reports">${names.map(([n, l]) => `<button data-k="${n}" ${r[n] ? "" : "disabled"} class="${n === first[0] ? "on" : ""}">${icon("fileText", "sm")}${l}</button>`).join("")}</div><div class="md" data-panel="reports">${reportMd(d.key, first[0], r[first[0]])}</div></div>`;
  }
  // relative links / images in a report: the IES134 reports live in <paper>/ies134/, and /files serves only ies134/figures/* and
  // ies134/*.md there, so those become real links and figures; any other relative file link is reduced to its label
  function reportMd(key, name, src) {
    const base = /^(REPORT_IES134|ADAPTATION)\.md$/.test(name) ? "ies134/" : null;
    const imgs = [];
    const s = String(src || "").replace(/!\[([^\]]*)\]\(([^)\s]+)\)/g, (m0, cap, p) => {
      if (base && !p.includes("..") && /^figures\/[\w./-]+\.(png|jpe?g|svg)$/i.test(p)) { imgs.push([cap, fileUrl(key, base + p)]); return `@@IMG${imgs.length - 1}@@`; }
      return cap;
    }).replace(/\[([^\]]+)\]\(([\w][\w./-]*\.\w{1,5})\)/g, (m0, lab, p) =>  // file-like targets only, so math such as [F;G;S](p,T,C) stays as it is
      base && !p.includes("..") && /^[\w-]+\.md$/.test(p) ? `[${lab}](${location.origin}${fileUrl(key, base + p)})` : lab);
    return md(s).replace(/@@IMG(\d+)@@/g, (m0, k) => { const [cap, u] = imgs[+k]; return `<figure class="md-fig"><img loading="lazy" src="${esc(u)}" alt="${esc(cap)}">${cap ? `<figcaption>${esc(cap)}</figcaption>` : ""}</figure>`; });
  }
  function wireTabs(root, d) {
    $$("[data-tabs]", root).forEach((tabs) => {
      const kind = tabs.dataset.tabs; const panel = tabs.parentNode.querySelector(`[data-panel="${kind}"]`);
      $$("button", tabs).forEach((b) => b.addEventListener("click", () => {
        if (b.disabled) return;
        $$("button", tabs).forEach((x) => x.classList.toggle("on", x === b));
        if (kind === "reports") panel.innerHTML = reportMd(d.key, b.dataset.k, (d._reports || d.reports || {})[b.dataset.k]);
      }));
    });
  }
  function auditCard(d) {
    const a = d.audit || {};
    const checks = [];
    const dropped = (d.targets || []).filter((r) => r.status === "skip" && /leak|泄漏|可见|visible/i.test(String(r.reason || ""))).length;
    const leaks = dropped ? [] : a.blind_leaks;
    if (dropped) checks.push(["warn", "eyeOff", "论文结果隐藏检查", `盲复现所用的论文副本中仍可见 ${dropped} 个目标值，这些目标不计分。`]);
    else checks.push(leaks == null ? ["na", "eyeOff", "论文结果隐藏检查", "研读论文后检查盲复现所用的论文副本中是否残留目标数值。"] :
      leaks.length ? ["warn", "eyeOff", "论文结果隐藏检查", `盲复现所用的论文副本中发现 ${leaks.length} 处目标值残留：${leaks.map((l) => `${l.id}=${l.value}`).join("，")}。`] : ["ok", "eyeOff", "论文结果隐藏检查", "盲复现所用的论文副本中未发现任何目标数值。"]);
    const hits = a.hardcode_hits || [];
    checks.push(d.best && d.best.tag ? (hits.length ? ["warn", "hash", "代码硬编码检查", `代码中有 ${hits.length} 处数值常量与目标值相同：${hits.slice(0, 3).map((h) => `${h.file}:${h.line}（${h.target}）`).join("，")}。仅作标记，不改变得分。`] : ["ok", "hash", "代码硬编码检查", "源代码中未发现与目标值相同的数字字面量。"]) : ["na", "hash", "代码硬编码检查", "尚无可扫描的代码。"]);
    checks.push(a.sealed_access == null ? ["na", "lock", "隐藏目标访问检查", "尚无复现日志。"] : a.sealed_access ? ["warn", "lock", "隐藏目标访问检查", "复现日志中出现了隐藏目标的存放路径，已人工复核。"] : ["ok", "lock", "隐藏目标访问检查", "所有轮次的复现日志中均未访问隐藏目标。"]);
    checks.push(a.rerun_ok == null ? ["na", "refresh", "独立重跑检查", "最佳轮次尚无重跑记录。"] : a.rerun_ok ? ["ok", "refresh", "独立重跑检查", "复现结束后由检查程序重新运行代码，结果可以再现。"] : ["warn", "refresh", "独立重跑检查", "检查程序独立重跑未成功，最佳轮次结果的可再现性尚未确认。"]);
    const to = (a.timeouts || []).length ? `<div class="faint" style="font-size:12px;margin-top:10px">${icon("clock", "sm")} 超时轮次：${a.timeouts.map(esc).join("、")}（按固定时限截断，不延长）</div>` : "";
    return `<div class="audit">${checks.map(([s, ic, h, p]) => `<div class="chk ${s} fade-in"><div class="h"><span class="st">${icon(s === "ok" ? "check" : s === "warn" ? "alert" : "minus")}</span>${h}</div><p>${esc(p)}</p></div>`).join("")}</div>${to}`;
  }

  function lightbox(items, idx) {
    const lb = document.createElement("div"); lb.className = "lightbox";
    const draw = () => { lb.innerHTML = `<div style="text-align:center"><img src="${esc(items[idx].src)}" alt=""><div class="cap">${esc(items[idx].cap)} · ${idx + 1}/${items.length}</div></div>
      ${items.length > 1 ? `<button class="nav-b prev" aria-label="上一张">${icon("chevL")}</button><button class="nav-b next" aria-label="下一张">${icon("chevR")}</button>` : ""}<button class="nav-b close" aria-label="关闭">${icon("x")}</button>`; };
    const close = () => { lb.remove(); document.removeEventListener("keydown", key); };
    lb._close = close;  // route() closes it properly so the keydown listener does not leak
    const go = (k) => { idx = (idx + k + items.length) % items.length; draw(); };
    const key = (e) => { if (e.key === "Escape") close(); if (e.key === "ArrowRight") go(1); if (e.key === "ArrowLeft") go(-1); };
    lb.addEventListener("click", (e) => { if (e.target.closest(".prev")) go(-1); else if (e.target.closest(".next")) go(1); else if (e.target.closest(".close") || e.target === lb) close(); });
    document.addEventListener("keydown", key); draw(); document.body.appendChild(lb);
  }


  // =========================================================================================
  // IES134 on the paper page: flow visualisation, convergence, robustness
  // =========================================================================================
  const IES_METHODS = ["proposed", "baseline_paper", "iescore_newton"];
  const M_COLOR = { proposed: "var(--accent)", baseline_paper: "var(--warn)", iescore_newton: "var(--mute)" };
  const isObj = (x) => x && typeof x === "object" && !Array.isArray(x);
  const caseKeysOf = (cases) => Object.keys(cases || {}).filter((k) => !/^legacy_/.test(k) && isObj(cases[k]) && IES_METHODS.some((m) => isObj(cases[k][m])));
  function baseKeyOf(cases) {
    const ks = caseKeysOf(cases);
    const ran = (k) => isObj(cases[k]) && isObj(cases[k].proposed) && !cases[k].proposed.skipped;
    // suite reruns of adapted papers: plain base keeps only the reference run, the paper method ran on adapted_base
    if (cases && isObj(cases.base) && !ran("base") && ran("adapted_base")) return "adapted_base";
    if (cases && isObj(cases.base)) return "base";
    return ks.find((k) => /base/.test(k) && !/^original/.test(k)) || ks[0] || null;
  }

  function iesMissing(d) {
    const st = d.status || {}, lv = d.live || {}, s = String(st.ies_state || "");
    const failedRepro = d.final === "failed" && d.ies134 && d.ies134.verdict;
    const msg = failedRepro ? ["minus", UI.iesNotRun, UI.iesFailedRepro] :
      lv.stage === "IES134" && lv.state === "running" ? ["loader", UI.iesRunning, UI.iesRunningHint] :
        (d.final === "partial" || d.final === "reproduced") && !d.ies134 ? ["minus", UI.iesNotRun, UI.iesNotRunPartial] :
        s.startsWith("skipped") || !isAttempted(d) || d.final === "failed" ? ["minus", UI.iesNotRun, UI.iesNotRunHint] :
          s === "failed" ? ["alert", UI.iesFailed, UI.iesFailedHint] : ["clock", UI.iesWaiting, UI.iesWaitingHint];
    const topo = d.v2 && d.v2.topology;
    return `<div class="section-title"><h2>${UI.secIes}</h2></div><div class="card">${empty(...msg)}</div>${topo ? `<div style="margin-top:16px">${topoCard(d, topo)}</div>` : ""}`;
  }
  function topoCard(d, topo) {
    const url = fileUrl(d.key, topo.img);
    const m = d.meta || {}, au = m.authors || [];
    const who = au.length ? au.slice(0, 3).join(", ") + (au.length > 3 ? " 等" : "") : (m.label || "");
    return `<div class="card topo-card"><h3>${icon("net")}${UI.topoTitle}</h3><div class="gallery" data-g="topo" style="grid-template-columns:minmax(0,1fr)"><figure class="fig fig2 orig" style="margin:0;cursor:zoom-in" data-i="0" data-src="${esc(url)}" data-cap="${esc(UI.topoLabel + (topo.label ? " · " + topo.label : "") + (topo.caption_zh ? "：" + topo.caption_zh : ""))}">
      <div class="fig-lab"><span class="tag orig">${esc(UI.topoLabel)}${topo.label ? " · " + esc(topo.label) : ""}</span></div><div class="fig-img"><img loading="lazy" src="${esc(url)}" alt="${esc(UI.topoLabel)}"></div><figcaption>${esc(zhTerms(topo.caption_zh || ""))}</figcaption></figure></div>
      <p class="fig-cite">${esc(UI.figCite(who, m.year, m.venue))}</p></div>`;
  }
  // Chinese IES134 text: curated v2.ies_text when present, otherwise the agent's text with unified method names
  function iesText(d) {
    const ies = d.ies134 || {}, t = ies.class_baseline ? {} : (d.v2 && d.v2.ies_text) || {};  // curated text describes the superseded NR comparison
    const list = (a, b) => ((a && a.length ? a : b) || []).map(zhTerms);
    return { summary: zhTerms(t.summary_zh || ies.summary_zh || ""), strengths: list(t.strengths_zh, ies.strengths_zh), weaknesses: list(t.weaknesses_zh, ies.weaknesses_zh) };
  }
  const SUITE_TERMS = [[/init_far/g, "远离解的初值"], [/ill_init/g, "病态初值"], [/ill_topo/g, "病态拓扑"], [/ill_weak/g, "弱电网重载"], [/\bNewton\b/g, "牛顿法"]];
  const suiteZh = (t) => { let x = zhTerms(String(t || "")); SUITE_TERMS.forEach(([re, z]) => { x = x.replace(re, z); }); return x; };
  function suiteLine(ies) {
    if (!ies || !ies.verdict_suite) return "";
    const su = ies.suite || {}, ws = (su.suite_weaknesses_zh || []).map(suiteZh).filter(Boolean);
    return `<div class="suite-line"><div class="sl-h">${esc(UI.suiteLine(IESV[ies.verdict_suite] || ies.verdict_suite))}</div>${ws.length ? `<ul>${ws.map((w) => `<li>${esc(w)}</li>`).join("")}</ul>` : ""}</div>`;
  }
  const isAdapted = (d) => !!(d.ies134 && d.ies134.applicable === "adapted");
  // plain case keys (base, load_1.2) are the modified case unless the result also has merged_/adapted_ keys
  const caseModified = (d) => (d.v2 || {}).ies_case_modified !== false;
  const plainModified = (d) => isAdapted(d) && caseModified(d) && !Object.keys((d.ies134 && d.ies134.cases) || {}).some((k) => /^(merged|adapted)_/.test(k));


  // class-baseline comparison (schema ies134-baseline-v1): one table per scenario
  const SCN_ZH = { D1_gas_step: "气网负荷阶跃（暂态）", D2_heat_step: "热源温度与热负荷阶跃（动态）", D3_coupled_step: "电负荷阶跃（电–气–热耦合动态）",
    P1_uncertain: "负荷与光伏不确定性（概率）", L1_loadability: "负荷增长至电压稳定极限", I1_islanded: "孤岛下垂控制运行", S1_measure: "含噪量测状态估计" };
  const SM_ZH = { proposed: "论文方法", class_baseline: "类别基准", baseline_paper: "论文中的对比方法", reference: "精度参照" };
  // error-metric keys written by the agents, e.g. Ts_C_max, p_kPa_rms, pipe_mass_flow_kg_s_max -> 供水温度 最大误差（°C）
  const EQ = [["source_heat", "热源出力"], ["pipe_mass_flow", "管道流量"], ["mass_flow", "质量流量"], ["line_pack", "管存"], ["linepack", "管存"], ["slack_inflow", "气源流入"],
    ["Ts", "供水温度"], ["Tr", "回水温度"], ["T", "温度"], ["p", "压力"], ["P", "有功"], ["Q", "无功"], ["V", "电压"], ["Vm", "电压幅值"], ["Va", "相角"], ["theta", "相角"], ["f", "频率"],
    ["lambda", "负荷裕度"], ["mean", "均值"], ["std", "标准差"], ["q05", "5% 分位"], ["q95", "95% 分位"], ["rmse", "均方根误差"]];
  const EU = { C: "°C", kPa: "kPa", MPa: "MPa", MW: "MW", Mvar: "Mvar", kg_s: "kg/s", pu: "p.u.", deg: "°", Hz: "Hz", kg: "kg", m3_s: "m³/s" };
  const ES = { max: "最大误差", rms: "均方根误差", std: "误差标准差", mean: "平均误差", rel: "相对误差", abs: "绝对误差" };
  function errKeyZh(k) {
    const parts = String(k).split("_"); let stat = "", unit = "";
    if (ES[parts[parts.length - 1]]) stat = ES[parts.pop()];
    for (const n of [2, 1]) { const u = parts.slice(-n).join("_"); if (parts.length > n && EU[u]) { unit = EU[u]; parts.splice(-n, n); break; } }
    const q = parts.join("_"), hit = EQ.find(([e]) => e === q);
    if (!hit) return k;
    return `${hit[1]}${stat ? " " + stat : ""}${unit ? `（${unit}）` : ""}`;
  }
  function scenarioBlock(ies) {
    const sc = ies.scenarios || {};
    const keys = Object.keys(sc);
    if (!keys.length) return "";
    const tables = keys.map((k) => {
      const r = sc[k] || {};
      if (r.skipped) return `<div class="card fade-in" style="margin-top:12px"><h3>${esc(SCN_ZH[k] || SUITE_SHORT(k) || k)}</h3><p class="faint">未运行：${esc(r.skipped)}</p></div>`;
      const ms = ["proposed", "class_baseline", "baseline_paper", "reference"].filter((m) => isObj(r[m]));
      const ek = [...new Set(ms.flatMap((m) => Object.keys((r[m] && r[m].err) || {})))].slice(0, 6);
      const cell = (v) => (isNum(v) ? num(v) : v == null ? "—" : isObj(v) ? itText(v).html : Array.isArray(v) ? esc(v.filter((y) => !isObj(y)).join(", ") || "—") : esc(String(v)));
      // steps may be a per-subsystem object: prefer the numeric total in iterations, keep the breakdown in the tooltip
      const stepsCell = (x) => {
        const s = x.steps, it = x.iterations, o = isObj(s) ? s : isObj(it) ? it : null;
        const tip = o ? itText(o).tip : "", tipAttr = tip ? ` data-tip="${esc(tip)}"` : "";
        if (isNum(s)) return cell(s);
        if (isNum(it)) return `<span${tipAttr}>${num(it)}</span>`;
        if (o) return `<span${tipAttr}>${itText(o).html}</span>`;
        return cell(s != null ? s : it);
      };
      const row = (m) => { const x = r[m] || {}; if (x.skipped) return `<tr><td>${SM_ZH[m]}</td><td colspan="${3 + ek.length}" class="faint">${esc(x.skipped)}</td></tr>`;
        return `<tr><td><b>${SM_ZH[m]}</b>${m === "reference" && x.name_zh ? `<div class="faint" style="font-size:12px">${esc(x.name_zh)}</div>` : ""}</td><td>${x.completed === false || x.converged === false ? badge("failed", "未完成") : m === "reference" ? "—" : badge("ok", "完成")}</td><td class="r num">${stepsCell(x)}</td><td class="r num">${cell(x.time_s)}</td>${ek.map((e) => `<td class="r num">${cell((x.err || {})[e])}</td>`).join("")}</tr>`; };
      return `<div class="card pad-0 fade-in" style="margin-top:12px"><div class="card-head"><h3>${esc(SCN_ZH[k] || SUITE_SHORT(k) || k)}</h3></div>
        <div class="tbl-wrap"><table class="t stk"><thead><tr><th>方法</th><th>状态</th><th class="r">步数/迭代</th><th class="r">计算时间 (s)</th>${ek.map((e) => `<th class="r" data-tip="与精度参照相比 · ${esc(e)}">${esc(errKeyZh(e))}</th>`).join("")}</tr></thead><tbody>${ms.map(row).join("")}</tbody></table></div>
        </div>`;
    }).join("");
    return `<div class="sub-sec"><h3 class="sub-title">与类别基准的对比</h3>${tables}</div>`;
  }
  // 工程迁移 (agreed 2026-12-04): whether the method migrates, which conditions were changed to run it on IES134,
  // and the results. No evaluation of the method (no summary verdict, strengths or weaknesses).
  function migCard(d) {
    const ies = d.ies134 || {}, ch = (d.v2 && d.v2.ies_changes) || {};
    const can = ies.applicable === "yes" ? "直接迁移" : ies.applicable === "adapted" ? "修改条件后迁移" : "未迁移";
    const changes = (ch.changes || []).map(zhTerms).filter(Boolean);
    const rows = [`<dt>能否迁移</dt><dd>${badge(ies.applicable === "yes" ? "yes" : ies.applicable === "adapted" ? "adapted" : "no", can)}</dd>`];
    if (ies.applicable === "no" && ch.na_reason) rows.push(`<dt>说明</dt><dd>${esc(zhTerms(ch.na_reason))}</dd>`);
    if (ch.scope) rows.push(`<dt>计算范围</dt><dd>${esc(zhTerms(ch.scope))}</dd>`);
    if (changes.length && ies.applicable !== "no") rows.push(`<dt>改动的条件</dt><dd><ul class="mig-list">${changes.map((c) => `<li>${esc(c)}</li>`).join("")}</ul></dd>`);
    return `<div class="card mig-card fade-in"><dl class="kv mig-kv">${rows.join("")}</dl></div>`;
  }
  function iesSection(d) {
    const ies = d.ies134, v2 = d.v2 || {}, cases = ies.cases || {};
    const topo = v2.topology;
    const figs = (d.ies134_figures || []).length ? `<details class="more" data-k="iesfigs" style="margin-top:16px"><summary><span>${UI.iesFigs}</span><span class="count">${d.ies134_figures.length} 张</span><span class="spacer"></span>${icon("chevD", "sm caret")}</summary><div class="more-body">${gallery(d.key, d.ies134_figures, "ies")}</div></details>` : "";
    const head = `<div class="section-title"><h2>迁移到 IES134</h2><span class="count">${UI.iesNodes}</span></div>`;
    if (ies.applicable === "no") return head + migCard(d) + (topo ? `<div style="margin-top:16px">${topoCard(d, topo)}</div>` : "");
    const flow = `<div class="sub-sec"><h3 class="sub-title">${UI.flowTitle}</h3><div class="card pad-0" id="flow-viewer"><div style="padding:24px" class="faint">${UI.flowLoading}</div></div>${topo ? `<div class="topo-row">${topoCard(d, topo)}</div>` : ""}</div>`;
    const cb = ies.class_baseline;
    if (cb) {
      return head + migCard(d) + `<p class="faint" style="margin:12px 0 0;font-size:12px">${icon("info", "sm")} 该类问题的运行结果与${esc(cb.name_zh || "类别基准")}在同一工况下列出；基准的选取依据见“评测规则”。</p>`
        + scenarioBlock(ies) + flow + figs;
    }
    return head + migCard(d) + flow + convBlock(d, cases) + robBlock(d, cases) + figs;
  }

  // deviations from the Newton reference: Chinese name + unit; the paper's own carriers first
  function errParts(me, groups) {
    if (!isObj(me)) return [];
    const g = groups || [];
    return Object.entries(me).filter(([, v]) => isNum(v)).map(([k, v]) => { const i = errInfo(k); return { k, zh: i.zh, u: i.u, v, rank: i.rank, car: i.car, known: !!i.zh }; })
      .sort((a, b) => ((a.known ? 0 : 1) - (b.known ? 0 : 1)) || ((g.length && a.car && g.includes(a.car) ? 0 : 1) - (g.length && b.car && g.includes(b.car) ? 0 : 1)) || a.rank - b.rank);
  }
  const errStr = (x) => `${x.zh} ${num(x.v)}${x.u ? " " + x.u : ""}`;
  function flowDeviation(d) {
    const ies = d.ies134; if (!ies) return null;
    const cases = ies.cases || {}, bk = baseKeyOf(cases); if (!bk) return UI.flowDevNa;
    const groups = carrierGroups(d);
    const ob = isObj(cases.original_base) ? cases.original_base.proposed : null;
    const useOrig = plainModified(d) && isObj(ob) && ob.converged !== false && errParts(ob.max_err, groups).some((x) => x.known);
    const p = useOrig ? ob : cases[bk].proposed;
    if (!isObj(p) || (p.converged === false && !isObj(p.max_err))) return UI.flowDevNone;
    const all = errParts(p.max_err, groups), parts = all.filter((x) => x.known).slice(0, 5);
    if (!parts.length) {
      if (!all.length) return UI.flowDevNa;
      const mx = all.reduce((a, b) => (Math.abs(b.v) > Math.abs(a.v) ? b : a));
      return UI.flowDevOther(all.length, `${num(mx.v)}${mx.u ? " " + mx.u : ""}`);
    }
    const s = parts.map(errStr).join("，");
    if (useOrig) return UI.flowDevOrig(s);
    if (plainModified(d) && !/^original/.test(bk)) {
      const sc = zhTerms(((d.v2 && d.v2.ies_scenarios) || {})[bk] || caseDesc(bk) || caseName(bk, true));
      return UI.flowDevAdapted(sc, s);
    }
    return UI.flowDev(s);
  }

  function itText(it) {
    if (isObj(it)) {
      const ent = itEntries(it);
      if (!ent.length) return { html: "—", tip: "" };
      return { html: `<span class="it-split">${ent.map((e) => `<span><small>${esc(e.lab)}</small> ${num(e.v)}</span>`).join("")}</span>`, tip: ent.map((e) => `${e.lab}：${num(e.v)}`).join("\n") };
    }
    return { html: num(it), tip: "" };
  }
  function convCell(r) {
    const why = zhTerms((typeof r.skipped === "string" ? r.skipped : "") || r.reason_zh || r.note_zh || r.failure || r.message || "");
    if (r.skipped) return `<span ${why ? `data-tip="${esc(why)}"` : ""}>${badge("skip", UI.notApplicable)}</span>`;
    if (r.converged === true) return badge("ok", UI.conv);
    if (r.converged === false) return `<span ${why ? `data-tip="${esc(why)}"` : ""}>${badge(r.iterations == null && r.time_s == null ? "skip" : "bad", r.iterations == null && r.time_s == null ? UI.notRun : UI.notConv)}</span>`;
    return `<span ${why ? `data-tip="${esc(why)}"` : ""}>${badge("skip", UI.noResult)}</span>`;
  }
  function errCellV2(me, isRef, groups) {
    if (isRef) return `<span class="faint">0（参考解）</span>`;
    const parts = errParts(me, groups);
    if (!parts.length) return '<span class="faint">—</span>';
    const known = parts.filter((x) => x.known), other = parts.filter((x) => !x.known);
    const use = known.slice(0, 3), rest = known.slice(3);
    const tip = rest.map((x) => `${x.zh}  ${num(x.v)}${x.u ? " " + x.u : ""}`).concat(other.length ? [`另有其他偏差 ${other.length} 项（物理量未标注，详见复现报告）`] : []).join("\n");
    const more = rest.length + (other.length ? 1 : 0);
    return `<div class="errs">${use.map((x) => `<span>${esc(errStr(x))}</span>`).join("")}${!use.length ? `<span>其他偏差 ${other.length} 项</span>` : more ? `<span class="more" data-tip="${esc(tip)}">+${rest.length + other.length}</span>` : ""}</div>`;
  }
  // timing cell: show repeats only when the record itself carries the repeated samples
  function timeSamples(r) { for (const k of ["times_s", "time_samples_s", "time_repeats_s"]) if (Array.isArray(r[k]) && r[k].filter(isNum).length > 1) return r[k].filter(isNum); return null; }
  function timeTip(r) {
    const xs = timeSamples(r);
    if (!xs) return isNum(r.time_s) ? "记录中只有一个计时值" : "";
    return `记录了 ${xs.length} 次运行：最短 ${num(Math.min(...xs))} s，最长 ${num(Math.max(...xs))} s；表中为记录的计时值`;
  }
  const fmtRatio = (x) => (x < 0.01 ? "<0.01" : x.toFixed(2));
  // speed relative to Newton; only when both methods converged in the base case
  function speedOf(prop, newton) {
    if (!isObj(prop) || !isObj(newton) || prop.converged !== true || newton.converged !== true || !isNum(prop.time_s) || !isNum(newton.time_s) || prop.time_s <= 0 || newton.time_s <= 0) return null;
    return newton.time_s / prop.time_s;
  }
  // pull residual-like series out of the heterogeneous `history` records
  const HKEYS = [/resid/i, /mismatch/i, /law_rel/i, /balance/i, /step_norm|change/i, /gap/i];
  function historySeries(h, prefix) {
    const out = [];
    if (Array.isArray(h)) {
      if (h.length && h.every((v) => isNum(v) || v == null)) { out.push({ suffix: prefix || "", ys: h.map((v) => (isNum(v) ? Math.abs(v) : null)) }); return out; }
      const recs = h.filter(isObj);
      if (!recs.length) return out;
      const keys = Object.keys(recs[0]);
      for (const re of HKEYS) {
        const k = keys.find((x) => re.test(x) && recs.some((r) => isNum(r[x]) && r[x] !== 0));
        if (k) { out.push({ suffix: prefix || "", ys: recs.map((r) => (isNum(r[k]) ? Math.abs(r[k]) : null)) }); break; }
      }
      return out;
    }
    if (isObj(h)) Object.entries(h).forEach(([k, v]) => historySeries(v, (prefix ? prefix + " · " : "") + itLabel(k)).forEach((s) => out.push(s)));
    return out;
  }
  function convBlock(d, cases) {
    const bk = baseKeyOf(cases);
    if (!bk) return "";
    const c = cases[bk], groups = carrierGroups(d);
    const M = IES_METHODS, nw = c.iescore_newton;
    const cell = (k, f) => (isObj(c[k]) ? f(c[k]) : `<span class="faint" data-tip="${esc(UI.convNoMethod)}">—</span>`);
    const head = `<tr><th></th>${M.map((k) => `<th class="r">${esc(UI.convMethods[k])}</th>`).join("")}</tr>`;
    const row = (lab, tip, f) => `<tr><td class="mlab">${esc(lab)} ${infoTip(tip)}</td>${M.map((k) => `<td class="r">${cell(k, f)}</td>`).join("")}</tr>`;
    const body = row(UI.convRows.conv, UI.convTips.conv, (r) => convCell(r)) +
      row(UI.convRows.it, UI.convTips.it, (r) => { const it = r.iterations != null ? r.iterations : r.iterations_by_carrier; const t = itText(it); const fe = r.nfev != null ? r.nfev : r.function_evaluations; return (t.tip ? `<span data-tip="${esc(t.tip)}">${t.html}</span>` : t.html) + (it == null && isNum(fe) ? `<div class="faint rel">函数求值 ${num(fe)} 次</div>` : ""); }) +
      row(UI.convRows.time, UI.convTips.time, (r) => { const sp = r !== nw ? speedOf(r, nw) : null; const tt = timeTip(r);
        return `<span ${tt ? `data-tip="${esc(tt)}"` : ""}>${num(r.time_s)}</span>${sp != null ? `<div class="faint rel">${esc(UI.speedSlower(fmtRatio(1 / sp)))}</div>` : ""}`; }) +
      row(UI.convRows.err, UI.convTips.err, (r) => errCellV2(r.max_err, r === nw, groups));
    const series = [];
    M.forEach((k) => { if (isObj(c[k]) && c[k].history != null) historySeries(c[k].history).forEach((s) => { if (s.ys.some((v) => isNum(v) && v > 0)) series.push({ name: UI.convMethods[k] + (s.suffix ? " · " + s.suffix : ""), color: M_COLOR[k], ys: s.ys }); }); });
    // several sub-series of one method: vary the shade so they stay distinguishable
    const shade = ["var(--accent)", "var(--accent-3)", "var(--tierC)", "var(--warn)", "var(--c-heat)", "var(--mute)"];
    if (series.length > 3) series.forEach((s, i) => { s.color = shade[i % shade.length]; });
    const chart = series.length ? `<div class="card fade-in" style="margin-top:16px"><h3>${icon("activity")}${UI.convResid}</h3>${lineChart(series, UI.convResidX, UI.convResidY)}</div>` : "";
    return `<div class="sub-sec"><h3 class="sub-title">${UI.convTitle}<span class="chip" style="margin-left:8px;font-weight:500">${esc(caseName(bk, plainModified(d)))}</span></h3><p class="sec-lead">${UI.convLead}</p>
      <div class="card pad-0"><div class="table-wrap"><table class="t conv">${head}${body}</table></div></div>${chart}</div>`;
  }
  function robBlock(d, cases) {
    const rank = (k) => { const b = k.replace(/^(merged|adapted)_/, ""), i = SUITE_KEYS.indexOf(b); return i < 0 ? 100 : i; };
    // a plain suite row where every non-reference method was skipped adds nothing when its adapted_ row exists
    const onlyRef = (k) => IES_METHODS.filter((m) => m !== "iescore_newton").every((m) => !isObj(cases[k][m]) || cases[k][m].skipped);
    const ks = caseKeysOf(cases).filter((k) => !(SUITE_KEYS.includes(k) && isObj(cases["adapted_" + k]) && onlyRef(k)))
      .map((k, i) => [k, i]).sort((a, b) => rank(a[0]) - rank(b[0]) || a[1] - b[1]).map((x) => x[0]);
    if (!ks.length) return "";
    const scen = (d.v2 && d.v2.ies_scenarios) || {}, adapted = plainModified(d);
    const M = IES_METHODS.filter((m) => ks.some((k) => isObj(cases[k][m])));
    const cellOf = (r) => {
      if (!isObj(r)) return `<span class="faint">—</span>`;
      let itS = "";
      if (isObj(r.iterations)) { const ent = itEntries(r.iterations); itS = ent.length ? `<span data-tip="${esc(ent.map((e) => `${e.lab}：${num(e.v)}`).join("\n"))}">${ent.map((e) => `${esc(e.short)} ${num(e.v)}`).join(" · ")} 次</span>` : ""; }
      else if (isNum(r.iterations)) itS = `${num(r.iterations)} 次`;
      const tt = timeTip(r);
      return `<div class="rob-cell">${convCell(r)}<span class="rob-m">${[itS, isNum(r.time_s) ? `<span ${tt ? `data-tip="${esc(tt)}"` : ""}>${num(r.time_s)} s</span>` : ""].filter(Boolean).join(" · ")}</span></div>`;
    };
    const rows = ks.map((k) => {
      const lf = loadFactor(k);
      const desc = zhTerms(scen[k] || caseDesc(k));
      return `<tr><td class="nowrap"><b>${esc(caseName(k, adapted))}</b></td><td class="rob-desc">${esc(desc || "—")}${lf != null && lf > 2 ? `<div class="over2">${UI.robOver2}</div>` : ""}</td>${M.map((m) => `<td>${cellOf(cases[k][m])}</td>`).join("")}</tr>`;
    }).join("");
    const hasInit = ks.some((k) => /initial_/.test(k));
    const suiteTag = d.ies134 && d.ies134.suite ? ` <span class="tag">${esc(UI.robSuite)}</span>` : "";
    const robZh = zhTerms(((d.v2 && d.v2.ies_text) || {}).robustness_zh || (d.ies134 && d.ies134.robustness_zh) || "");
    return `<div class="sub-sec"><h3 class="sub-title">${UI.robTitle}${suiteTag}</h3><p class="sec-lead">${esc(UI.robLead1)}${hasInit ? "<br>" + esc(UI.robLead2) : ""}<br>${esc(UI.robLead3)}</p>
      <div class="card pad-0"><div class="table-wrap"><table class="t rob"><thead><tr><th>${UI.robCols.cas}</th><th>${UI.robCols.desc}</th>${M.map((m) => `<th>${esc(UI.convMethods[m] || methodName(m))}</th>`).join("")}</tr></thead><tbody>${rows}</tbody></table></div></div></div>`;
  }

  // =========================================================================================
  // IES134 network viewer (SVG from /v2/data/ies134_topo.json, Newton reference solution)
  // =========================================================================================
  async function loadTopo() {
    if (cache.topo) return cache.topo;
    const r = await fetch("/v2/data/ies134_topo.json", { cache: "no-cache" });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    cache.topo = await r.json();
    return cache.topo;
  }
  const BUS_TYPE = { 1: "PQ 节点", 2: "PV 节点", 3: "平衡节点" };
  function nodeTip(net, n) {
    const f = (v, u) => (isNum(v) ? `${num(v)}${u ? " " + u : ""}` : "—");
    if (net === "electric") return `节点 ${n.id}${BUS_TYPE[n.type] ? "（" + BUS_TYPE[n.type] + "）" : ""}\n电压 ${f(n.Vm, "p.u.")} · 相角 ${f(n.Va, "°")}\n负荷 ${f(n.Pd, "MW")} / ${f(n.Qd, "Mvar")}${isNum(n.Pg) && n.Pg ? "\n发电 " + f(n.Pg, "MW") : ""}`;
    if (net === "gas") return `节点 ${n.id}\n气压 ${f(n.P_gauge, "kPa")}（表压）\n负荷 ${f(n.load, "m³/h")}${isNum(n.supply) && n.supply ? "\n气源 " + f(n.supply, "m³/h") : ""}`;
    return `节点 ${n.id}\n供水温度 ${f(n.Ts, "°C")} · 回水温度 ${f(n.Tr, "°C")}\n${isNum(n.phi) && n.phi < 0 ? "热源注入 " + f(-n.phi, "MW") : (net === "cold" ? "冷负荷 " : "热负荷 ") + f(n.phi, "MW")}`;
  }
  // IES134 system structure: the authors' original vector figure; carriers can be brought to the front, every node label
  // and every branch shows the base-case Newton reference solution, and an overlay marks the branches worth a look
  // (largest / smallest flow per network, near-zero flow, reference-limit checks). Used on 平台框架 and on every paper.
  const BR_CAR = { electric: "c-elec", gas: "c-gas", heat: "c-heat", cold: "c-cold" };
  const BR_NETZH = { electric: "电网", gas: "气网", heat: "热网", cold: "冷网" };
  const BR_FLAG = { max: "本网流量最大的支路", min: "本网流量最小的支路（不含近零流量）", zero: "近零流量支路" };
  function brTip(id, b) {
    const f = (v, u, o) => (isNum(v) ? `${num(v, o)}${u ? " " + u : ""}` : "—");
    const neg = (b.net === "electric" ? b.Pf : b.net === "gas" ? b.flow : b.m) < 0;
    const dir = neg ? `${b.t} → ${b.f}` : `${b.f} → ${b.t}`;
    const kind = b.net === "electric" ? "线路" : "管道";
    const L = [`${BR_NETZH[b.net]}${kind} ${id}：${b.f} — ${b.t}${b.on === false ? "（停运）" : ""}`];
    if (b.net === "electric") {
      L.push(`实际有功流向 ${dir}`, `首端 ${b.f}：有功 ${f(b.Pf, "MW")} · 无功 ${f(b.Qf, "Mvar")}`, `末端 ${b.t}：有功 ${f(b.Pt, "MW")} · 无功 ${f(b.Qt, "Mvar")}`,
        `损耗：有功 ${f(b.Ploss, "MW")} · 无功 ${f(b.Qloss, "Mvar")}${isNum(b.Ploss) && isNum(b.Pf) && Math.abs(b.Pf) > 1e-6 ? `（线损率 ${num(100 * b.Ploss / Math.abs(b.Pf), { p: 2 })}%）` : ""}`,
        `两端电压 ${f(b.Vf, "p.u.")} / ${f(b.Vt, "p.u.")}`, "负载率：容量限值待核验");
    } else if (b.net === "gas") {
      L.push(`流量 ${f(Math.abs(b.flow), "m³/h")}，流向 ${dir}`, `两端气压（表压）${f(b.Pf_kPa, "kPa", { p: 5 })} / ${f(b.Pt_kPa, "kPa", { p: 5 })}`,
        `管内流速约 ${f(b.v, "m/s")} · 长 ${f(b.L_m, "m")} · 管径 ${f(b.D_mm, "mm")}`);
    } else {
      L.push(`质量流量 ${f(Math.abs(b.m), "kg/s")}，流向 ${dir}`, `供水温度 ${f(b.Ts_in, "°C")} → ${f(b.Ts_out, "°C")}（沿程）`, `回水出口温度 ${f(b.Tr_out, "°C")}`,
        `热损失：供水 ${f(b.loss_s, "MW")} · 回水 ${f(b.loss_r, "MW")}`, `管内流速约 ${f(b.v, "m/s")} · 长 ${f(b.L_m, "m")} · 管径 ${f(b.D_mm, "mm")}`);
    }
    if (b.flag) L.push(`★ ${BR_FLAG[b.flag]}`);
    (b.warn || []).forEach((w) => L.push(`⚠ ${w}`));
    if (b.note) L.push(`注：${b.note}`);
    L.push("数据：IES134 基态参考解（牛顿–拉夫逊法）");
    return L.join("\n");
  }
  function brOverlay(br) {
    const B = (br && br.branches) || {};
    const hl = [], hit = [];
    Object.entries(B).forEach(([id, b]) => {
      if (!b.d) return;
      const car = BR_CAR[b.net];
      const d = esc(b.d), fl = esc(b.flag || "");
      if (b.warn) hl.push(`<path class="br-hl br-warn ${car}" d="${d}"/>`);
      if (b.flag) hl.push(`<path class="br-hl br-${fl} ${car}" d="${d}"/>`);
      hit.push(`<path class="br-hit ${car}" data-b="${esc(id)}" d="${d}" data-tip="${esc(brTip(id, b))}"/>`);
    });
    return `<g class="br-layer">${hl.join("")}${hit.join("")}</g>`;
  }
  function brKeyList(br) {
    const B = (br && br.branches) || {};
    const row = (net) => {
      const it = Object.entries(B).filter(([, b]) => b.net === net && (b.flag || b.warn));
      const key = { max: 0, min: 1, zero: 2 };
      it.sort((a, b) => (key[a[1].flag] ?? 3) - (key[b[1].flag] ?? 3));
      const val = (b) => b.net === "electric" ? `${num(Math.abs(b.Pf))} MW` : b.net === "gas" ? `${num(Math.abs(b.flow))} m³/h` : `${num(Math.abs(b.m))} kg/s`;
      const lab = { max: ["最大", "max"], min: ["最小", "min"], zero: ["近零", "zero"] };
      return `<div class="brk-row"><b>${BR_NETZH[net]}</b>${it.map(([id, b]) => {
        const l = b.warn && !b.flag ? ["提示", "warn"] : lab[b.flag];
        return `<button type="button" class="brk br-k-${l[1]}${b.warn ? " has-warn" : ""}" data-go="${id}" data-net="${net}" data-tip="${esc(brTip(id, b))}"><i></i>${l[0]} ${id}<span class="faint"> ${val(b)}${b.warn ? " · ⚠" : ""}</span></button>`;
      }).join("") || '<span class="faint">—</span>'}</div>`;
    };
    return ["electric", "gas", "heat", "cold"].map(row).join("");
  }
  async function mountStructure(el, g, opts) {
    const o = opts || {};
    let svg, topo, br;
    try {
      [svg, topo, br] = await Promise.all([
        cache.iesSvg || fetch("/v2/data/ies134_structure.svg").then((r) => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.text(); }),
        loadTopo(),
        cache.iesBr || fetch("/v2/data/ies134_branches.json").then((r) => (r.ok ? r.json() : null)).catch(() => null)]);
      cache.iesSvg = svg; cache.iesBr = br;
    } catch (e) { if (live(g) && document.body.contains(el)) el.innerHTML = `<div style="padding:24px" class="faint">${UI.flowLoadFail}</div>`; return; }
    if (!live(g) || !document.body.contains(el)) return;
    const full = br ? svg.replace(/<\/svg>\s*$/, brOverlay(br) + "</svg>") : svg;
    const NETS = [["all", "全部"], ["elec", "电网"], ["gas", "气网"], ["heat", "热网"], ["cold", "冷网"]];
    const KEY = { elec: "electric", gas: "gas", heat: "heat", cold: "cold" };
    const FOCUS = { electric: "elec", gas: "gas", heat: "heat", cold: "cold" };
    const byId = {};
    Object.values(KEY).forEach((net) => (((topo.networks || {})[net] || {}).nodes || []).forEach((n) => { (byId[n.id] = byId[n.id] || []).push([net, n]); }));
    const NETZH = { electric: "电", gas: "气", heat: "热", cold: "冷" };
    const tipOf = (id) => {
      const rows = byId[id];
      if (!rows) return `节点 ${id}`;
      return `节点 ${id}（${rows.map((r) => NETZH[r[0]]).join(" · ")}）\n` + rows.map(([net, n]) => nodeTip(net, n).split("\n").slice(1).map((l) => `${NETZH[net]}｜${l}`).join("\n")).join("\n");
    };
    const label = (root) => $$("[data-n]", root).forEach((t) => t.setAttribute("data-tip", tipOf(t.getAttribute("data-n"))));
    const nw = br ? Object.values(br.branches || {}).filter((b) => b.warn).length : 0;
    const legend = br ? `<div class="br-legend"><span class="fl-t">叠加标注</span><span class="brl br-k-max"><i></i>本网流量最大</span><span class="brl br-k-min"><i></i>本网流量最小</span><span class="brl br-k-zero"><i></i>近零流量</span><span class="brl br-k-warn"><i></i>参考判据提示${nw ? `（${nw} 条）` : "（无）"}</span>
        <span class="faint" data-tip="${esc(Object.entries(br.limits || {}).map(([k, v]) => `${BR_NETZH[k]}：${v}`).join("\n") + "\n" + (br.capacity || ""))}">${icon("info", "sm")}判据说明</span></div>
        <div class="brk-list">${brKeyList(br)}</div>` : "";
    el.innerHTML = `<div class="ies-bar"><div class="tabs ies-tabs">${NETS.map(([k, t]) => `<button type="button" data-f="${k}" class="${k === "all" ? "on" : ""}">${t}</button>`).join("")}</div>
        ${br ? `<label class="br-tog"><input type="checkbox" checked> 突出显示重点支路</label>` : ""}
        <span class="spacer"></span><button type="button" class="btn sm ies-zoom">${icon("search", "sm")}放大查看</button></div>
      <div class="ies-fig" data-focus="all">${full}</div>${legend}
      <div class="flow-cap">${o.caption || `<b>IES134 系统结构图</b>（论文原图矢量版）。悬停节点或线路查看基态潮流参考解；按钮可单独突出某一网络。色线标出各网流量最大、最小与近零的支路，点击下方条目可定位。`}${o.devText ? `<div>${esc(o.devText)}</div>` : ""}</div>`;
    const fig = $(".ies-fig", el);
    label(fig);
    const setFocus = (k) => { fig.dataset.focus = k; $$(".ies-bar [data-f]", el).forEach((x) => x.classList.toggle("on", x.dataset.f === k)); };
    $$(".ies-bar [data-f]", el).forEach((b) => b.addEventListener("click", () => setFocus(b.dataset.f)));
    const tog = $(".br-tog input", el);
    if (tog) tog.addEventListener("change", () => fig.classList.toggle("no-hl", !tog.checked));
    $$(".brk[data-go]", el).forEach((b) => b.addEventListener("click", () => {
      if (fig.dataset.focus !== "all") setFocus(FOCUS[b.dataset.net]);
      const p = $(`.br-hit[data-b="${b.dataset.go}"]`, fig);
      if (!p) return;
      p.classList.remove("flash"); void p.getBoundingClientRect(); p.classList.add("flash");
      const r = p.getBoundingClientRect();
      if (r.top < 60 || r.bottom > window.innerHeight) window.scrollBy({ top: r.top - window.innerHeight / 2, behavior: "smooth" });
      setTimeout(() => p.classList.remove("flash"), 2600);
    }));
    $(".ies-zoom", el).addEventListener("click", () => {
      const lb = document.createElement("div");
      lb.className = "lightbox ies-lb";
      lb.innerHTML = `<div class="ies-fig ies-lb-in${fig.classList.contains("no-hl") ? " no-hl" : ""}" data-focus="${fig.dataset.focus}">${full}</div><button type="button" class="lb-x" aria-label="关闭">${icon("x")}</button>`;
      label(lb);
      const onKey = (e) => { if (e.key === "Escape") close(); };
      const close = () => { lb.parentNode && lb.parentNode.removeChild(lb); document.removeEventListener("keydown", onKey); };
      lb._close = close;
      lb.addEventListener("click", (e) => { if (e.target === lb || e.target.closest(".lb-x")) close(); });
      document.addEventListener("keydown", onKey);
      document.body.appendChild(lb);
    });
  }
  // every paper page: the same structure figure, labelled as the IES134 reference solution (not the paper's method)
  function mountFlow(el, g, devText, d) {
    const mod = d && isAdapted(d) ? "该论文在修改后的 IES134 上运行（修改内容见过程记录中的迁移修改说明），本图仍为原始网络。" : "";
    return mountStructure(el, g, { devText, caption: `<b>IES134 基态潮流分布（参考解）</b>：图中数值为原始 IES134 网络用牛顿–拉夫逊法求得的基态参考解，不是该论文方法的计算结果；该论文方法与参考解的偏差见上文对比。${mod}悬停节点编号或线路查看数值，叠加色线标出各网流量最大、最小与近零流量的支路。` });
  }


  // =========================================================================================
  // COMPARE (display set only; table and leaderboard groups paginated 10 per page)
  // =========================================================================================
  const IRANK = { advantage: 5, parity: 4, mixed: 3, disadvantage: 2, not_applicable: 1 };
  async function pageCompare(_, g) {
    view.innerHTML = pageHead(UI.cmpTitle, UI.cmpLead) + skeleton();
    let rows, cards;
    try { [rows, cards] = await Promise.all([api("/api/compare"), loadCards(), loadMeta()]); } catch (e) { if (live(g)) view.innerHTML = errorBox(e); return; }
    if (!live(g)) return;
    const byKey = {}; cards.forEach((c) => { byKey[c.key] = c; });
    rows = rows.filter((r) => byKey[r.key] && inDisplay(byKey[r.key])).map((r) => {
      const b = (r.ies134 && r.ies134.base) || {}, ok = iesOk(byKey[r.key]), cv = (byKey[r.key].ies134 || {}).verdict;
      const sp = ok ? speedOf(b.proposed, b.iescore_newton) : null;
      const noConv = ok && ((isObj(b.proposed) && b.proposed.converged === false) || (isObj(b.iescore_newton) && b.iescore_newton.converged === false));
      const ov = byKey[r.key].claims_override || ((byKey[r.key].v2 || {}).claims_override) || {};
      const claims = (r.final === "failed" ? [] : r.claims || []).map((c) => (ov[c.id] && ov[c.id].verdict ? Object.assign({}, c, { verdict: ov[c.id].verdict }) : c));
      return Object.assign({}, r, { claims, label: byKey[r.key].meta.label || r.label, title: stripTags(r.title), card: byKey[r.key], ies134: Object.assign({}, r.ies134, ok ? { verdict: cv } : { verdict: null, applicable: null }, { speed: sp, noConv, tp: isObj(b.proposed) ? b.proposed.time_s : null, tn: isObj(b.iescore_newton) ? b.iescore_newton.time_s : null }) });
    });
    const speedTxt = (r) => (r.ies134.speed == null ? null : r.ies134.speed >= 1 ? UI.speedFaster(fmtRatio(r.ies134.speed)) : UI.speedSlower(fmtRatio(1 / r.ies134.speed)));
    const speedCell = (r) => (r.ies134.speed != null ? `<b data-tip="${esc(UI.speedTip(num(r.ies134.tp), num(r.ies134.tn)))}" style="color:${r.ies134.speed > 1.05 ? "var(--ok)" : r.ies134.speed < 0.95 ? "var(--bad)" : "var(--text-2)"}">${fmtRatio(r.ies134.speed)}×</b>` : r.ies134.noConv ? `<span class="faint" data-tip="${esc(UI.speedNoConv)}">—</span>` : '<span class="faint">—</span>');
    const s = state.cmp;
    const draw = () => {
      const val = { paper: (r) => r.label || "", method: (r) => r.method || "", cls: (r) => leafZh(leafOf(r.card)), verdict: (r) => (3 - (VRANK[r.final] ?? 3)) * 10 + ({ A: 3, B: 2, C: 1 }[r.tier] || 0), score: (r) => (isNum(r.score) ? r.score : -1),
        claims: (r) => r.claims.filter((c) => c.verdict === "supported").length - r.claims.filter((c) => c.verdict === "not_supported").length, ies: (r) => IRANK[r.ies134.verdict] || 0, appl: (r) => ({ yes: 3, adapted: 2, no: 1 }[r.ies134.applicable] || 0),
        speed: (r) => (r.ies134.speed == null ? -1 : r.ies134.speed), wos: (r) => (wosOf(r.card) != null ? 1e9 + wosOf(r.card) : otherCites(r.card)) }[s.key] || ((r) => r.score || 0);
      const sorted = rows.slice().sort((a, b) => { const x = val(a), y = val(b); return (x < y ? -1 : x > y ? 1 : 0) * s.dir; });
      const th = (k, l, cls) => `<th class="sort ${s.key === k ? "on" : ""} ${cls || ""}" data-k="${k}" tabindex="0" aria-sort="${s.key === k ? (s.dir > 0 ? "ascending" : "descending") : "none"}">${l}<span class="ar">${s.key === k ? (s.dir > 0 ? "↑" : "↓") : "↕"}</span></th>`;
      const cc = (c) => { const v = c.verdict; const sym = v === "supported" ? "✓" : v === "not_supported" ? "✗" : v === "tie" ? "=" : "?"; const pp = c.paper || {}, ou = c.ours || {};
        const mz = metricZh(c.metric);
        return `<span class="cc v-${esc(v)}" data-tip="${esc(`${c.id}${mz ? " · " + mz[0] + (mz[1] ? "（" + mz[1] + "）" : "") : ""}\n论文：论文方法 ${num(pp.proposed)} / 对比方法 ${num(pp.baseline)}\n本平台：论文方法 ${num(ou.proposed)} / 对比方法 ${num(ou.baseline)}\n结论：${CLAIMV[v] || v}`)}">${sym}</span>`; };
      const C = UI.cmpCols;
      $("#cmp-table").innerHTML = `<table class="t"><thead><tr>${th("paper", C.paper)}${th("wos", UI.wos, "r")}${th("cls", C.cls)}${th("verdict", C.verdict)}${th("score", C.score, "r")}${th("claims", C.claims)}${th("ies", C.ies)}${th("appl", C.appl)}${th("speed", C.speed, "r")}</tr></thead><tbody>${pageSlice(sorted, s.page, PER).map((r) => `
        <tr><td style="min-width:220px;max-width:340px"><a href="#/paper/${encodeURIComponent(r.key)}" style="font-weight:600">${esc(r.label)}</a><div class="faint" style="font-size:12px">${esc(r.card.title_zh || r.title || "")}</div><div style="margin-top:4px">${car3(carrierGroups(r.card))}</div></td>
        <td class="r num">${wosNum(r.card)}</td>
        <td>${leafChip(r.card)}</td>
        <td class="nowrap">${verdictBadge(r.final)}${r.tier && r.final === "reproduced" ? " " + tierTag(r.tier) : ""}</td>
        <td class="r"><div class="scorewrap" style="justify-content:flex-end"><div class="scorebar" style="width:64px;--c:${VCOLOR[r.final]}"><div class="f" style="width:${(r.score || 0) * 100}%"></div><div class="m pass" style="left:60%"></div></div><b${capped(r.final, { score: r.score }) ? ` data-tip="${esc(UI.capNote)}"` : ""}>${pct(r.score)}${capped(r.final, { score: r.score }) ? '<sup class="faint">*</sup>' : ""}</b></div></td>
        <td><div class="claim-chips">${r.claims.map(cc).join("") || '<span class="faint">—</span>'}</div></td>
        <td>${r.ies134.verdict ? iesBadge(r.ies134.verdict) : '<span class="faint">未进行</span>'}</td>
        <td>${r.ies134.applicable ? applBadge(r.ies134.applicable) : '<span class="faint">—</span>'}${r.ies134.applicable === "adapted" ? `<div class="faint" style="font-size:11px;margin-top:3px" data-tip="${esc((r.ies134.adaptations || []).map((a) => zhTerms((a && a.change_zh) || a)).join("\n"))}">${icon("wrench", "sm")} 修改后的 IES134</div>` : ""}</td>
        <td class="r num">${speedCell(r)}</td></tr>`).join("")}</tbody></table>`;
      $("#cmp-pager").innerHTML = pager("cmp", sorted.length, s.page, PER);
      wirePager($("#cmp-pager"), "cmp", (p) => { s.page = p; draw(); });
      const sortBy = (t) => { if (s.key === t.dataset.k) s.dir = -s.dir; else { s.key = t.dataset.k; s.dir = -1; } s.page = 1; draw(); const n = $(`#cmp-table th[data-k="${t.dataset.k}"]`); if (n) n.focus(); };
      $$("#cmp-table th.sort").forEach((t) => { t.addEventListener("click", () => sortBy(t)); t.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); sortBy(t); } }); });
    };
    // base row without the paper method (suite reruns): take the speed from the first base-like case in the detail.
    // Fetched after the table is shown, a few at a time, then the table is redrawn (100+ parallel requests stalled the page).
    const fillSpeeds = async () => {
      const todo = rows.filter((r) => iesOk(r.card) && r.ies134.speed == null && !r.ies134.noConv);
      const one = async (r) => {
      try {
        const dd = await api("/api/v2/papers/" + encodeURIComponent(r.key)), cs = (dd.ies134 || {}).cases || {};
        const k = baseKeyOf(cs);
        if (k && isObj(cs[k].proposed) && isObj(cs[k].iescore_newton)) {
          r.ies134.speed = speedOf(cs[k].proposed, cs[k].iescore_newton); r.ies134.tp = cs[k].proposed.time_s; r.ies134.tn = cs[k].iescore_newton.time_s;
          r.ies134.noConv = cs[k].proposed.converged === false || cs[k].iescore_newton.converged === false;
        }
      } catch (e) { /* leave the speed empty */ }
      };
      for (let i = 0; i < todo.length; i += 6) {
        if (!live(g)) return;
        await Promise.all(todo.slice(i, i + 6).map(one));
      }
      if (live(g) && $("#cmp-table")) draw();
    };
    const withIes = rows.filter((r) => iesOk(r.card));
    const groups = ["e", "g", "h"].map((gk) => [gk, withIes.filter((r) => { const src = r.ies134.carriers && r.ies134.carriers.length ? r.ies134.carriers : (r.carriers || []); return src.some((x) => CAR3_OF[String(x).toLowerCase()] === gk); })
      .sort((a, b) => (IRANK[b.ies134.verdict] || 0) - (IRANK[a.ies134.verdict] || 0) || ((b.ies134.speed ?? -1) - (a.ies134.speed ?? -1)))]);
    const sup = rows.reduce((a, r) => a + r.claims.filter((c) => c.verdict === "supported").length, 0), tot = rows.reduce((a, r) => a + r.claims.filter((c) => c.verdict !== "not_measured").length, 0);
    view.innerHTML = `
      ${pageHead(UI.cmpTitle, UI.cmpLead, `<div class="row">${badge("ok", UI.cmpClaimsOk(sup, tot), "lg")}${badge("info", UI.cmpIesN(withIes.length), "lg")}</div>`)}
      ${wosNote(rows.map((r) => r.card))}
      ${rows.length ? `<div class="card pad-0 fade-in"><div class="table-wrap" id="cmp-table"></div><div id="cmp-pager" class="pager-wrap"></div><div class="card-foot">${UI.cmpFoot}</div></div>` : `<div class="card">${empty("compare", UI.none, "")}</div>`}
      <div class="section"><div class="section-title"><h2>${UI.lbTitle}</h2><span class="count">${UI.lbSub}</span></div>
        <div class="grid g3" id="lb-grid"></div></div>`;
    const drawLb = () => {
      $("#lb-grid").innerHTML = groups.map(([gk, list]) => `<div class="card pad-0 lb-group fade-in"><div class="lb-head">${car3([gk])}<h4>${CAR3[gk].zh}</h4><span class="spacer"></span><span class="faint" style="font-size:12px">${UI.lbMethods(list.length)}</span></div>
        ${list.length ? pageSlice(list, state.lb[gk], PER).map((r) => `<a class="lb-row" href="#/paper/${encodeURIComponent(r.key)}"><div style="min-width:0"><div class="t">${esc(r.label)}</div><div class="s" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(r.card.one_line_zh || r.method || "")}${r.ies134.applicable === "adapted" ? " · " + UI.adaptedShort : ""}</div></div>
          <div style="text-align:right">${iesBadge(r.ies134.verdict)}<div class="speed" ${r.ies134.speed != null ? `data-tip="${esc(UI.speedTip(num(r.ies134.tp), num(r.ies134.tn)))}"` : (r.ies134.noConv ? `data-tip="${esc(UI.speedNoConv)}"` : "")}>${esc(speedTxt(r) || "—")}</div></div></a>`).join("") + `<div class="lb-pager">${pager("lb-" + gk, list.length, state.lb[gk], PER, UI.totalRows)}</div>` : `<div class="faint" style="padding:10px 18px 16px;font-size:12px">${UI.none}</div>`}</div>`).join("");
      groups.forEach(([gk]) => wirePager($("#lb-grid"), "lb-" + gk, (p) => { state.lb[gk] = p; drawLb(); }));
    };
    if (rows.length) { draw(); fillSpeeds(); }
    drawLb();
  }

  // =========================================================================================
  // JOBS
  // =========================================================================================
  function attCard(j) {
    const files = j.files || [];
    if (files.length <= 1 && !(j.supplied || {}).n_files) return "";
    const sup = j.supplied || {};
    const rows = files.map((f) => {
      const arc = f.kind === "archive", e = (f.ext || "").replace(/^\./, "");
      const role = f.role === "paper" ? `<span class="role main">论文正文</span>` : `<span class="role">${arc ? "压缩包" : "补充材料"}</span>`;
      return `<div class="file-chip ${f.role === "paper" ? "is-main" : ""}"><span class="ft ${ftClass(f.name)}">${esc((arc ? "zip" : e || "file").slice(0, 4).toUpperCase())}</span><span style="min-width:0"><div class="nm">${esc(f.path || f.name)}</div><div class="sz">${role}${bytes(f.size)}${arc && f.members != null ? ` · 解压出 ${f.members} 个文件` : ""}</div></span></div>`;
    }).join("");
    const fromArc = j.paper_from && j.paper_from !== "upload" ? `<p class="faint" style="margin:8px 0 0;font-size:12px">论文正文取自压缩包 ${esc(j.paper_from)}。</p>` : "";
    const top = (sup.top || []).length ? `<div class="faint" style="margin-top:10px;font-size:12px;line-height:1.7">复现 AI 可见的补充文件（前 ${Math.min(12, sup.top.length)} 个）：<br>${sup.top.map((x) => `<span class="mono">${esc(x)}</span>`).join("<br>")}${sup.n_files > sup.top.length ? `<br>… 共 ${sup.n_files} 个` : ""}</div>` : "";
    return `<div class="card fade-in" style="margin-top:16px"><h3>${icon("clip")}附件</h3><div class="att-list">${rows}</div>${fromArc}${top}
      <p class="faint" style="margin:10px 0 0;font-size:12px">补充文件随论文一并提供给目标解析智能体与算法生成智能体；含论文结果的文件在盲复现层暂不提供。${sup.n_skipped ? `另有 ${sup.n_skipped} 个不支持或不安全的条目未解压。` : ""}</p></div>`;
  }
  async function pageJobs(_, g) {
    view.innerHTML = `<div class="page-head"><div><h1>任务</h1><p>在工作台提交的方法检索与论文复现任务。</p></div><a class="btn primary" href="#/">${icon("cloud")}前往工作台</a></div>
      <div class="sec-head left"><h2>方法检索与求解</h2></div><div class="card" id="solve-list"><div class="skel" style="height:80px"></div></div>
      <div class="sec-head left" style="margin-top:28px"><h2>论文复现</h2></div><div class="card" id="job-list"><div class="skel" style="height:120px"></div></div>`;
    try {
      const [solves, jobs] = await Promise.all([api("/api/solve").catch(() => []), api("/api/jobs")]);
      if (!live(g)) return;
      $("#solve-list").outerHTML = `<div class="card pad-0 fade-in"><div class="list">${solves.length ? solves.map(solveRow).join("") : empty("search", "还没有方法检索任务", '在工作台点击「求解潮流问题」描述你的问题')}</div></div>`;
      $("#job-list").outerHTML = `<div class="card pad-0 fade-in"><div class="list">${jobs.length ? jobs.map(jobRow).join("") : empty("cloud", "还没有上传任务", '<a href="#/">去工作台上传第一篇论文</a>')}</div></div>`;
    } catch (e) { if (live(g)) view.innerHTML = errorBox(e); }
  }

  const STEP_ICON = { parse: "fileText", stage: "db", dispatch: "cpu", prep: "book", A: "eyeOff", B: "target", C: "wrench", IES134: "net", done: "award" };
  const jobDone = (j) => j.state === "done" && (!j.paper || j.paper.stage === "done" || j.dry);
  const jobRunning = (j) => j.state !== "failed" && j.state !== "stopped" && !jobDone(j);
  async function pageJob(id, g) {
    view.innerHTML = `<div class="crumbs"><a href="#/">工作台</a>${icon("chevR")}<span>论文复现</span></div><div class="card"><div class="skel" style="height:80px"></div></div>`;
    let last = "";
    const load = async () => {
      let j;
      try { j = await api("/api/jobs/" + encodeURIComponent(id)); } catch (e) { if (!live(g)) return false; if (!last) view.innerHTML = e.status === 404 ? empty("search", "未找到该任务", '<a href="#/">返回工作台</a>') : errorBox(e); return !!last; }
      if (!live(g)) return false;
      const sig = JSON.stringify([j.state, j.pipeline, (j.log || []).length, j.paper && (j.paper.events || []).length, (j.package || {}).state]);
      if (sig !== last) {
        const first = !last, nearBottom = innerHeight + scrollY > document.body.scrollHeight - 260, y = scrollY;
        last = sig; renderJob(j);
        if (first ? jobRunning(j) : nearBottom && jobRunning(j)) scrollTo({ top: document.body.scrollHeight, behavior: first ? "auto" : "smooth" });  // follow new messages
        else if (!first) scrollTo(0, y);
      }
      return jobRunning(j);
    };
    const keep = await load();
    if (keep && live(g)) { const t = setInterval(async () => { if (!(await load())) { clearInterval(t); loadHistory(true); } }, 3000); state.timers.push(t); }
  }
  // which PDF parser a job used (job.json keeps only mineru_via and a masked key hint)
  const agentText = (j) => (j.agent_key_hint ? `模型 API Key：${j.agent_key_hint}` : "");
  function parserText(j) {
    const hasPdf = j.ext === ".pdf" || ((j.supplied || {}).n_pdf > 0);
    if (!hasPdf) return "";
    const hint = j.mineru_key_hint ? `（我的 Key ${j.mineru_key_hint}）` : "";
    if (j.mineru_via === "api") return `PDF 解析：MinerU 云端 API${hint}`;
    if (j.mineru_via === "server") return j.mineru_request === "api" ? "PDF 解析：服务器 MinerU（云端 API 调用未成功，已自动改用服务器解析）" : "PDF 解析：服务器 MinerU";
    if (j.dry) return "PDF 解析：试运行模式，未解析";
    const parsed = (j.steps || []).some((s) => s.name === "parse" && s.state === "done");
    return `PDF 解析：${j.mineru_request === "api" ? `MinerU 云端 API${hint}` : "服务器 MinerU"}${parsed ? "" : " · 待解析"}`;
  }
  function retryKeyBox(j, pipe) {
    const f = pipe.find((p) => p.state === "failed");
    if (j.mineru_request !== "api" || !f || f.name !== "parse") return "";
    let saved = ""; try { saved = localStorage.getItem(MINERU_LS) || ""; } catch (e) { saved = ""; }
    return `<div class="retry-key"><input type="password" id="retry-key" placeholder="可重新填入 MinerU API Key（留空则沿用本次会话中的密钥）" autocomplete="off" spellcheck="false" value="${esc(saved)}"><a href="https://mineru.net/apiManage" target="_blank" rel="noopener noreferrer">获取 API Key →</a></div>`;
  }
  // 下载我的复现结果: the visitor's own run, packed on request (code, inputs, results, reports)
  function jobPkgBtn(j) {
    const pk = j.package || {};
    if (pk.state === "ready" && pk.url) return `<a class="btn sm" href="${esc(pk.url)}" download data-tip="本任务生成的代码、输入数据、复现结果与报告${pk.bytes ? "（" + bytes(pk.bytes) + "）" : ""}">${icon("download", "sm")}<span>下载我的复现结果</span></a>`;
    if (pk.state === "building") return `<button type="button" class="btn sm" disabled>${icon("loader", "sm spin")}<span>正在打包…</span></button>`;
    if (!pk.can || !j.mine) return "";
    return `<button type="button" class="btn sm" id="jobpkg-btn" data-tip="${esc(pk.state === "failed" ? "上次打包失败：" + (pk.error || "") + "，可重试" : "打包本任务生成的代码、输入数据、复现结果与报告")}">${icon("download", "sm")}<span>${pk.state === "failed" ? "重新生成下载资料" : "生成下载资料"}</span></button>`;
  }
  function renderJob(j) {
    const pipe = j.pipeline || [];
    const failed = j.state === "failed", stopped = j.state === "stopped", done = jobDone(j), running = jobRunning(j);
    const stLabel = failed ? badge("failed", "失败", "lg") : stopped ? badge("stopped", "已停止", "lg") : done ? badge("done", j.paper ? j.paper.label_zh : "已完成", "lg") : badge("running", "进行中", "lg");
    const steps = pipe.map((p) => `<div class="step ${esc(p.state)}"><div class="bul">${stepBul(p.state, STEP_ICON[p.name])}</div>
      <div><div class="nm">${esc(p.label_zh)}${p.state === "skipped" ? ' <span class="faint" style="font-weight:500;font-size:12px">· 暂缓</span>' : p.state === "stopped" ? ' <span class="faint" style="font-weight:500;font-size:12px">· 已停止</span>' : ""}</div>${p.detail && p.state !== "stopped" ? `<div class="dt">${esc(zhEvent(p.detail))}</div>` : ""}</div></div>`).join("");
    const nDone = pipe.filter((p) => p.state === "done" || p.state === "skipped").length;
    const cur = pipe.find((p) => p.state === "running");
    const msgs = [];
    (j.log || []).forEach((l) => msgs.push({ t: l.t, text: l.text, level: l.level, src: "job" }));
    ((j.paper && j.paper.events) || []).forEach((e) => msgs.push({ t: e.t, text: e.text, src: "paper", level: /内部错误|失败/.test(e.text || "") ? "error" : "" }));
    msgs.sort((a, b) => (a.t || "").localeCompare(b.t || ""));
    const t1 = elapsed(j.created, running ? null : j.updated);
    const notes = [j.dry ? `<div class="ev ev-box"><div class="sub-h">${icon("info", "sm")}试运行模式</div><p>仅记录流程步骤，未调用 MinerU 或计算服务器。</p></div>` : "",
      j.demo ? `<div class="ev ev-box warn"><div class="sub-h">${icon("info", "sm")}演示模式</div><p>此任务的进度与结果为模拟数据，仅用于展示界面流程。</p></div>` : ""].join("");
    const fileChips = `<div class="rk-tags" style="margin-top:6px"><span class="chip outline">${icon("fileText", "sm")}${esc(j.filename)} · ${bytes(j.size)}</span>${(j.files || []).length > 1 ? `<span class="chip outline">${icon("clip", "sm")}另附 ${(j.files || []).length - 1} 个文件</span>` : ""}</div>`;
    const failCard = failed ? `<div class="card fail-card fade-in"><h3>${icon("alert")}「${esc((pipe.find((p) => p.state === "failed") || {}).label_zh || "任务")}」失败</h3><p style="margin:0 0 6px">${esc(j.error || "")}</p>${j.hint ? `<p class="muted" style="margin:0 0 14px;font-size:13px">${icon("info", "sm")} ${esc(j.hint)}</p>` : ""}${j.mine ? `${retryKeyBox(j, pipe)}<button class="btn primary" data-job-retry>${icon("refresh", "sm")}从此步重试</button>` : ""}</div>` : "";
    const stopBox = stopped ? `<div class="ev ev-box stop-box fade-in"><div class="sub-h">${icon("pause", "sm")}已停止${(j.user_stopped || {}).step ? ` · 停在「${esc((pipe.find((p) => p.name === j.user_stopped.step) || (j.steps || []).find((s) => s.name === j.user_stopped.step) || {}).label_zh || "")}」` : ""}</div><p>已完成的步骤与结果均已保留，可从停止处继续运行。</p>${j.mine ? `<button class="btn primary sm" data-job-retry>${icon("play", "sm")}继续运行</button>` : ""}</div>` : "";
    const result = done && j.paper ? `${chatPhase("复现流程", "复现结果", hm(j.updated), "bot")}<div class="ev ev-box ans"><p><b>${esc(j.paper.label_zh || "")}</b>${j.paper.best && isNum(j.paper.best.score) ? ` · 最佳一轮 ${esc(roundWords(j.paper.best.tag))}，得分 ${Math.round(j.paper.best.score * 100)}%` : ""}</p>${j.paper_ready && j.key ? `<a class="btn sm primary" href="#/paper/${encodeURIComponent(j.key)}">查看论文页${icon("right", "sm")}</a>` : ""}</div>` : "";
    view.querySelector("#job-main") || (view.innerHTML = `<div class="crumbs"><a href="#/">工作台</a>${icon("chevR")}<span>论文复现</span></div><div id="job-main"></div>`);
    $("#job-main").innerHTML = `
      <div class="case-head card chat-head fade-in"><div class="cc-top">${stLabel}<span class="chip">${icon("cpu", "sm")}${esc(j.model_label || j.model || "")}</span>${parserText(j) ? `<span class="chip outline">${esc(parserText(j))}</span>` : ""}<span class="spacer"></span>${jobPkgBtn(j)}${j.paper_ready && j.key ? `<a class="btn sm primary" href="#/paper/${encodeURIComponent(j.key)}">查看论文页${icon("right", "sm")}</a>` : ""}</div>
        <h1>${esc(j.title || j.filename)}</h1>
        <div class="cc-stats"><span>${icon("layers", "sm")}流水线 ${nDone} / ${pipe.length} 步</span><span>${icon("fileText", "sm")}${esc(j.filename)} · ${bytes(j.size)}</span>${(j.supplied || {}).n_files ? `<span>${icon("clip", "sm")}附件 ${j.supplied.n_files} 个（${bytes(j.supplied.bytes)}）</span>` : ""}${agentText(j) ? `<span>${icon("key", "sm")}${esc(agentText(j))}</span>` : ""}<span class="spacer"></span><span class="faint">提交于 ${hm(j.created)}${t1 != null ? ` · ${running ? "已耗时" : "耗时"} ${dur(t1)}` : ""}</span></div></div>
      <div class="case-wrap chat-wrap"><div class="case-conv chat-conv noanim">
        ${chatUser("论文复现", "fileText", `<div class="q-text">${esc(j.prompt || "按默认流程复现论文主要结果，并迁移到 IES134 比较")}</div>`, fileChips)}
        ${notes}
        ${procBlock(running && cur ? esc(cur.label_zh) : failed ? "流程出错" : stopped ? "流程已停止" : "复现流程", `${nDone} / ${pipe.length} 步 · 过程记录 ${msgs.length} 条`, procLines(msgs), running, running)}
        ${failCard}${stopBox}${result}
        ${running ? chatTyping(cur ? `正在${cur.label_zh}…` : "排队中…") : ""}
      </div>
      <aside class="case-ws card live-ws" id="live-ws"><div class="ws-tabs" id="ws-toggle" role="button" tabindex="0" aria-expanded="false"><span class="on">流水线</span><span class="faint">${nDone} / ${pipe.length} 步</span><span class="spacer"></span><span class="ws-caret faint">${icon("chevR", "sm")}</span></div>
        <div class="ws-body"><div class="steps live-steps">${steps}</div><div class="ws-sec"><div class="sub-h">任务信息</div><dl class="kv"><dt>编号</dt><dd class="mono">${esc(j.id)}</dd><dt>模型</dt><dd>${esc(j.model_label || j.model || "—")}</dd><dt>提交时间</dt><dd>${hm(j.created)}</dd></dl></div>${attCard(j).replace('class="card fade-in" style="margin-top:16px"', 'class="ws-sec"')}</div></aside></div>`;
    // the bottom dock: what is happening now and the one action that fits (停止 / 继续运行 / 从此步重试)
    let dk = $("#chat-dock");
    if (!dk) { view.insertAdjacentHTML("beforeend", `<div class="case-bar card chat-dock ro" id="chat-dock"></div>`); dk = $("#chat-dock"); }
    const curTxt = running ? `${cur ? esc(cur.label_zh) : "排队中"}${t1 != null ? ` · 已耗时 ${dur(t1)}` : ""}` : failed ? "复现未完成：可从失败的步骤重试" : stopped ? "已停止：可从停止处继续运行" : "复现流程已完成";
    dk.innerHTML = `<span class="dock-st">${running ? icon("loader", "sm spin") : failed ? icon("alert", "sm") : stopped ? icon("pause", "sm") : icon("check", "sm")}</span><span class="dock-t">${curTxt}</span><span class="spacer"></span>${
      !j.mine ? (running ? '<span class="faint">只有提交者可以停止该任务</span>' : "") : running ? STOP_BTN() : failed || stopped ? `<button class="btn sm primary" data-job-retry>${icon(stopped ? "play" : "refresh", "sm")}${stopped ? "继续运行" : "从此步重试"}</button>` : ""}${done && j.paper_ready && j.key ? `<a class="btn sm primary" href="#/paper/${encodeURIComponent(j.key)}">查看论文页${icon("right", "sm")}</a>` : ""}`;
    const wrapEl = $(".case-wrap"); if (wrapEl) wrapEl.style.setProperty("--cb-h", dk.offsetHeight + "px");
    const sb = $("#chat-stop");
    if (sb) sb.addEventListener("click", () => stopJob(`/api/jobs/${encodeURIComponent(j.id)}/stop`, sb));
    if ((j.package || {}).state === "building") state.timers.push(setTimeout(() => { if (location.hash === "#/jobs/" + encodeURIComponent(j.id)) route(); }, 6000));
    const pb = $("#jobpkg-btn");
    if (pb) pb.addEventListener("click", async () => {
      pb.disabled = true; pb.innerHTML = `${icon("loader", "sm spin")}<span>正在打包…</span>`;
      try { await api(`/api/jobs/${encodeURIComponent(j.id)}/package`, { method: "POST" }); toast("正在打包本任务的代码、数据与报告，约需一两分钟"); setTimeout(() => { if (location.hash === "#/jobs/" + encodeURIComponent(j.id)) route(); }, 4000); }
      catch (e) { toast(e.message, "err"); pb.disabled = false; pb.innerHTML = `${icon("download", "sm")}<span>生成下载资料</span>`; }
    });
    $$("[data-job-retry]").forEach((rb) => rb.addEventListener("click", async () => {
      $$("[data-job-retry]").forEach((b) => { b.disabled = true; });
      const ki = $("#retry-key"), key = ki ? ki.value.trim() : "";
      const opts = key ? { method: "POST", headers: { Accept: "application/json", "X-AI4R": "1", "Content-Type": "application/json" }, body: JSON.stringify({ mineru_key: key }) } : { method: "POST" };
      try { await api(`/api/jobs/${encodeURIComponent(j.id)}/retry`, opts); toast(stopped ? "已继续运行" : "已重新开始"); loadHistory(true); setTimeout(() => route(), 600); } catch (e) { toast(e.message, "err"); $$("[data-job-retry]").forEach((b) => { b.disabled = false; }); }
    }));
    wireWs();
  }

  // =========================================================================================
  // 方法检索与求解 (problem -> ranked methods -> solution): #/solve/<id>
  // =========================================================================================
  const SRC = {
    reproduced: ["已复现", "ok", "本平台复现成功的方法，有复现与 IES134 证据"], partial: ["部分复现", "partial", "本平台部分复现的方法"],
    failed: ["复现未成功", "failed", "本平台尝试复现但未达标，证据较弱"], literature: ["本地文献库", "queued", "尚未复现，依据摘要或全文"],
    wos_pool: ["WoS 检索池", "queued", "Web of Science 固定检索式得到的论文，尚未复现"], online: ["联网检索", "running", "本次联网检索得到的论文"],
  };
  const arr = (x) => (Array.isArray(x) ? x : x == null || x === "" ? [] : [x]);  // agents sometimes write a string for a list
  const srcBadge = (t) => { const x = SRC[t] || [t || "—", "queued", ""]; return badge(x[1], x[0], "", x[2]); };
  const ANSWER = { existing_method: "已有方法可直接解决", transferred_method: "迁移已有方法解决", combined_method: "组合多篇论文的方法", new_method: "提出新方法" };
  const CONF = { high: "高", medium: "中", low: "低" };
  const FT_STATE = { delivered_user: ["已收到全文", "ok"], delivered_simulated: ["已收到全文", "ok"], requested: ["等待上传", "running"],
    uploaded: ["已上传，待解析", "running"], missing: ["缺全文（仅依据摘要）", "failed"], parse_failed: ["解析失败", "failed"] };
  const SSTEP_ICON = { intake: "fileText", analyze: "target", retrieve: "db", online: "search", fulltext: "book", synthesize: "spark" };
  const fitBar = (v) => isNum(v) ? `<span class="fit" data-tip="匹配度 ${v}/100"><i style="width:${Math.max(4, Math.min(100, v))}%"></i></span><span class="num faint" style="font-size:12px">${v}</span>` : "";
  function candTitle(c) {
    const lib = c.lib, key = (lib && lib.key) || (c.tier !== "online" && c.source !== "online" ? c.key || c.ref : null);
    const t = esc(stripTags((lib && lib.title_zh) || c.title || c.ref || ""));  // metadata may carry HTML entities such as &amp;
    const sub = lib && lib.title_zh && c.title ? `<div class="faint" style="font-size:12px">${esc(stripTags(c.title))}</div>` : "";
    const by = [c.authors_short || c.authors, c.venue, c.year].filter(Boolean).map((x) => esc(stripTags(x))).join(" · ");
    const doi = c.doi ? ` · <a href="https://doi.org/${esc(c.doi)}" target="_blank" rel="noopener noreferrer">DOI</a>` : "";
    return `${lib ? `<a href="#/paper/${encodeURIComponent(lib.key)}"><b>${t}</b></a>` : `<b>${t}</b>`}${sub}<div class="faint" style="font-size:12px">${by}${doi}</div>`;
  }
  function rankTable(rows, src) {
    if (!rows || !rows.length) return empty("search", "暂无候选", "");
    return `<div class="rank-list">${rows.map((c, i) => `<div class="rank-row">
      <div class="rk num">${isNum(c.rank) ? c.rank : i + 1}</div>
      <div class="rk-main">${candTitle(c)}
        <div class="rk-tags">${srcBadge(src === "online" ? "online" : (c.source === "online" ? "online" : c.tier || c.source || (c.lib && c.lib.tier)))}${c.transfer || c.field && c.field !== "power" && c.field !== "energy" ? `<span class="chip accent">跨领域迁移</span>` : ""}${c.verified === "reproduced" ? `<span class="chip" data-tip="排序依据中包含本平台的复现结果">有复现证据</span>` : ""}${fitBar(c.fit)}</div>
        ${c.why_zh ? `<p>${esc(c.why_zh)}</p>` : ""}
        ${c.evidence_zh ? `<p class="faint"><b>证据：</b>${esc(c.evidence_zh)}</p>` : ""}
        ${c.how_to_apply_zh ? `<p class="faint"><b>应用要点：</b>${esc(c.how_to_apply_zh)}</p>` : ""}
        ${c.risks_zh ? `<p class="faint"><b>局限：</b>${esc(c.risks_zh)}</p>` : ""}
      </div></div>`).join("")}</div>`;
  }
  function problemCardHtml(pc) {
    if (!pc) return "";
    const sys = pc.system || {};
    const chips = [arr(sys.carriers).map((c) => ({ electric: "电", gas: "气", heat: "热", cold: "冷" }[c] || c)).join("、"),
      { steady: "稳态", dynamic: "动态", quasi_dynamic: "准动态", unclear: "稳态/动态未说明" }[sys.steady_or_dynamic], sys.network_zh].filter(Boolean);
    const li = (a) => arr(a).filter(Boolean).map((x) => `<li>${esc(x)}</li>`).join("");
    return `<div class="card fade-in"><h3>${icon("target")}问题分析<span class="faint" style="font-weight:500;font-size:12px">· 目标解析智能体</span></h3>
      <p style="margin:0 0 10px"><b>${esc(pc.title_zh || "")}</b>　${esc(pc.restated_zh || "")}</p>
      <div class="rk-tags" style="margin-bottom:10px">${chips.map((c) => `<span class="chip">${esc(c)}</span>`).join("")}${sys.special_zh ? `<span class="chip outline">${esc(sys.special_zh)}</span>` : ""}</div>
      <div class="grid g2" style="gap:12px">${pc.difficulties_zh && pc.difficulties_zh.length ? `<div><div class="sub-h">难点</div><ul class="tight">${li(pc.difficulties_zh)}</ul></div>` : ""}
      ${pc.requirements_zh && pc.requirements_zh.length ? `<div><div class="sub-h">要求</div><ul class="tight">${li(pc.requirements_zh)}</ul></div>` : ""}</div></div>`;
  }
  function solutionHtml(sol, md_) {
    if (!sol) return "";
    const pl = sol.plan || {}, cb = sol.combination || {};
    const li = (a) => arr(a).filter(Boolean).map((x) => `<li>${esc(x)}</li>`).join("");
    ["steps_zh", "inputs_needed_zh", "risks_zh"].forEach((k) => { pl[k] = arr(pl[k]); });
    ["components", "new_risks_zh"].forEach((k) => { cb[k] = arr(cb[k]); });
    sol.ranking = arr(sol.ranking); sol.transfer_notes_zh = arr(sol.transfer_notes_zh); sol.limitations_zh = arr(sol.limitations_zh);
    return `<div class="card fade-in sol-head"><h3>${icon("spark")}解决方案<span class="faint" style="font-weight:500;font-size:12px">· 算法生成智能体</span><span class="spacer"></span>${badge("ok", ANSWER[sol.answer_type] || sol.answer_type || "")}${sol.confidence ? badge(sol.confidence === "high" ? "ok" : sol.confidence === "low" ? "failed" : "partial", "置信度：" + (CONF[sol.confidence] || sol.confidence)) : ""}</h3>
        <p style="margin:0">${esc(sol.summary_zh || "")}</p></div>
      ${pl.title_zh || (pl.steps_zh || []).length ? `<div class="card fade-in" style="margin-top:16px"><h3>${icon("wrench")}推荐方案：${esc(pl.title_zh || "")}</h3>
        ${(pl.steps_zh || []).length ? `<ol class="tight">${li(pl.steps_zh)}</ol>` : ""}
        <dl class="kv" style="margin-top:10px">${pl.inputs_needed_zh && pl.inputs_needed_zh.length ? `<dt>所需数据</dt><dd>${esc(pl.inputs_needed_zh.join("；"))}</dd>` : ""}${pl.expected_zh ? `<dt>预期效果</dt><dd>${esc(pl.expected_zh)}</dd>` : ""}${pl.baseline_zh ? `<dt>对比基准</dt><dd>${esc(pl.baseline_zh)}</dd>` : ""}${pl.risks_zh && pl.risks_zh.length ? `<dt>风险</dt><dd>${esc(pl.risks_zh.join("；"))}</dd>` : ""}</dl></div>` : ""}
      ${cb.needed && (cb.components || []).length ? `<div class="card fade-in combo" style="margin-top:16px"><h3>${icon("layers")}组合 / 改进方案：${esc(cb.name_zh || "")}</h3>
        <div class="combo-parts">${cb.components.map((x) => `<div class="combo-part"><b>${esc(x.ref)}</b><span>${esc(x.part_zh || "")}</span></div>`).join(`<span class="plus">+</span>`)}</div>
        ${cb.rationale_zh ? `<p>${esc(cb.rationale_zh)}</p>` : ""}${(cb.new_risks_zh || []).filter(Boolean).length ? `<p class="faint"><b>新增风险：</b>${esc(cb.new_risks_zh.join("；"))}</p>` : ""}${cb.verification_zh ? `<p class="faint"><b>验证：</b>${esc(cb.verification_zh)}</p>` : ""}</div>` : ""}
      ${(sol.transfer_notes_zh || []).filter(Boolean).length ? `<div class="card fade-in" style="margin-top:16px"><h3>${icon("compare")}跨领域迁移</h3><ul class="tight">${li(sol.transfer_notes_zh)}</ul></div>` : ""}
      <div class="card fade-in" style="margin-top:16px"><h3>${icon("award")}方法排名（前 ${Math.min(10, (sol.ranking || []).length)} 名）</h3>${rankTable((sol.ranking || []).slice(0, 10))}</div>
      ${(sol.limitations_zh || []).filter(Boolean).length ? `<div class="card fade-in" style="margin-top:16px"><h3>${icon("info")}局限</h3><ul class="tight">${li(sol.limitations_zh)}</ul></div>` : ""}
      ${md_ ? `<details class="card fade-in more" style="margin-top:16px"><summary><b>完整报告</b><span class="faint">（算法生成智能体撰写）</span></summary><div class="md">${md(md_)}</div></details>` : ""}`;
  }
  // full record of a requested paper: authors · venue · year · DOI / link, so the user can fetch the PDF directly
  function refLine(x) {
    const au = arr(x.authors), a = au.slice(0, 4).join(", ") + (au.length > 4 ? " et al." : "");
    const parts = [a, x.venue, x.year].filter(Boolean).map((v) => esc(stripTags(v))).join(" · ");
    const link = x.doi ? `<a href="https://doi.org/${esc(x.doi)}" target="_blank" rel="noopener noreferrer">DOI ${esc(x.doi)}</a>` : (x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener noreferrer">链接</a>` : "");
    return `<div class="s ref">${parts}${parts && link ? " · " : ""}${link}</div>`;
  }
  const bibBtns = (url, label) => `<div class="bib-btns">${label ? `<span class="faint">${esc(label)}</span>` : ""}<a class="btn sm ghost" href="${esc(url)}requested.bib" download>${icon("download", "sm")}BibTeX</a><a class="btn sm ghost" href="${esc(url)}requested.ris" download>${icon("download", "sm")}RIS</a></div>`;
  const solvePdf = (j, rel) => ((j.pdfs || []).includes(rel) ? `/api/solve/${encodeURIComponent(j.id)}/upload/${rel.split("/").map(encodeURIComponent).join("/")}` : null);
  function fulltextCard(j) {
    const items = j.fulltext || [];
    if (!items.length) return "";
    const waiting = j.state === "waiting_fulltext";
    return `<div class="card fade-in" style="margin-top:16px" id="ft-card"><h3>${icon("book")}论文全文${waiting ? `<span class="spacer"></span><span class="faint" style="font-size:12px;font-weight:500">请上传以下论文的 PDF，智能体研读后给出方案</span>` : ""}</h3>
      <div class="list">${items.map((x) => { const st = FT_STATE[x.state] || [x.state || "—", "queued"]; return `<div class="list-item" style="align-items:flex-start">
        <span class="ico">${icon("fileText")}</span><span class="grow"><div class="t">${esc(stripTags(x.title || x.key || ""))}</div>${refLine(x)}${(() => { const u = solvePdf(j, `supplied/${x.id}.pdf`) || solvePdf(j, `fulltext_pdf/${x.id}.pdf`); return u ? `<a class="pdf-link s" href="${esc(u)}" target="_blank" rel="noopener">${icon("fileText", "sm")}预览 PDF${icon("ext", "sm")}</a>` : ""; })()}${x.why_zh ? `<div class="s ref">${esc(x.why_zh)}</div>` : ""}
        ${waiting && (x.state === "requested" || x.state === "uploaded") ? `<label class="btn sm" style="margin-top:8px">${icon("cloud", "sm")}${x.state === "uploaded" ? "重新上传" : "上传 PDF"}<input type="file" accept=".pdf,.md,.txt,.tex" data-ft="${esc(x.id)}" hidden></label>` : ""}
        ${String(x.state || "").startsWith("delivered") && !x.repro_job && !(x.key && SRC[x.key]) ? `<button class="btn sm ghost" data-repro="${esc(x.id)}" style="margin-top:6px">${icon("play", "sm")}复现该论文</button>` : ""}${x.repro_job ? `<a class="btn sm ghost" href="#/jobs/${encodeURIComponent(x.repro_job)}" style="margin-top:6px">查看复现任务</a>` : ""}</span>
        <span>${badge(st[1], st[0])}</span></div>`; }).join("")}</div>
      ${bibBtns(`/api/solve/${encodeURIComponent(j.id)}/file/`, "全部题录（可导入 Zotero / EndNote）")}
      ${waiting ? `<div style="display:flex;gap:8px;margin-top:12px;flex-wrap:wrap"><button class="btn primary" id="ft-go">${icon("play", "sm")}已上传，继续</button><button class="btn" id="ft-skip">跳过，仅依据摘要继续</button></div>` : ""}</div>`;
  }
  // ---- shared conversation pieces: the live pages (#/solve, #/jobs) use the case replay's layout classes (case-head,
  // case-wrap, case-conv, case-ws, case-bar), so a running conversation and a recorded showcase look the same ----------
  const SOLVE_RUN = ["running", "queued", "turn_running", "turn_queued"];
  const chatUser = (tag, ic, body, extra, attrs) => `<div class="bubble-row me ev"${attrs || ""}><div class="bubble"><div class="turn-tag">${icon(ic, "sm")}${tag}</div>${body}${extra || ""}</div></div>`;
  const chatPhase = (agent, text, meta, ic) => `<div class="ev ev-phase">${agent ? `<span class="ev-ag">${icon(ic || (AGENT7[String(agent).split("（")[0]] || ["bot"])[0], "sm")}${esc(agent)}</span>` : ""}<b>${text}</b>${meta ? `<span class="faint">${meta}</span>` : ""}</div>`;
  const chatTyping = (text) => `<div class="ev ev-typing ev-think"><span class="typing"><i></i><i></i><i></i></span>${text ? `<span class="faint">${esc(text)}</span>` : ""}</div>`;
  const stepBul = (st, ic) => (st === "done" ? icon("check") : st === "error" || st === "failed" ? icon("x") : st === "running" ? icon("loader") : st === "stopped" ? icon("pause", "sm") : icon(ic || "minus", "sm"));
  const elapsed = (a, b) => { const x = parseT(a), y = b ? parseT(b) : new Date(); return x && y ? Math.max(0, (y - x) / 1000) : null; };
  // the agents' log as compact process lines (过程记录), newest last
  const procLines = (log) => (log || []).map((l) => `<div class="ev ev-act proc-l ${l.level === "error" ? "bad" : ""}">${icon(l.level === "error" ? "alert" : l.level === "warn" ? "info" : "activity", "sm")}<span class="ev-q">${evText(l.text)}</span><span class="faint num">${hm(l.t)}</span></div>`).join("");
  // collapsible 智能体流程 block in the conversation: what the agents are doing now, the full log one click away
  function procBlock(head, meta, lines, open, running) {
    return `<details class="ev proc${running ? " run" : ""}" ${open ? "open" : ""}><summary>${running ? icon("loader", "sm spin") : icon("layers", "sm")}<b>${head}</b>${meta ? `<span class="faint">${meta}</span>` : ""}<span class="spacer"></span><span class="proc-tg faint">${icon("chevR", "sm")}</span></summary><div class="proc-body">${lines || '<p class="faint" style="margin:4px 0">暂无记录</p>'}</div></details>`;
  }
  // narrow screens: the side panel folds under its header; the choice survives the page's poll re-renders
  function wireWs() {
    const wt = $("#ws-toggle"), ws = $("#live-ws"); if (!wt || !ws) return;
    const set = (on) => { ws.classList.toggle("open", on); wt.setAttribute("aria-expanded", on ? "true" : "false"); };
    set(!!state.wsOpen);
    const tg = () => { state.wsOpen = !ws.classList.contains("open"); set(state.wsOpen); };
    wt.addEventListener("click", tg); wt.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); tg(); } });
  }
  const STOP_BTN = (lab) => `<button type="button" class="btn sm stop-btn" id="chat-stop" data-tip="停止当前任务；已完成的步骤保留，可随时继续">${icon("stop", "sm")}<span>${lab || "停止"}</span></button>`;
  async function stopJob(url, btn) {
    if (btn) { btn.disabled = true; btn.innerHTML = `${icon("loader", "sm spin")}<span>正在停止…</span>`; }
    try { await api(url, { method: "POST" }); toast("已停止"); loadHistory(true); setTimeout(route, 300); }
    catch (e) { toast(e.message, "err"); if (btn) { btn.disabled = false; btn.innerHTML = `${icon("stop", "sm")}<span>停止</span>`; } }
  }

  async function pageSolve(id, g) {
    view.innerHTML = `<div class="crumbs"><a href="#/">工作台</a>${icon("chevR")}<span>工程问题求解</span></div><div class="card"><div class="skel" style="height:80px"></div></div>`;
    let last = "";
    const load = async () => {
      let j;
      try { j = await api(`/api/solve/${encodeURIComponent(id)}`); learnMath(j); } catch (e) { if (!live(g)) return false; if (!last) view.innerHTML = e.status === 404 ? empty("search", "未找到该对话", '<a href="#/">返回工作台</a>') : errorBox(e); return !!last; }
      if (!live(g)) return false;
      const sig = JSON.stringify([j.state, j.alive, j.steps, (j.log || []).length, j.fulltext, (j.turns || []).map((t) => [t.state, t.n]), !!j.solution]);
      if (sig !== last) {
        // a poll re-render keeps what the reader opened or closed and the scroll position; new messages are followed
        // while the reader is at the bottom.  The composer is built once, so a draft and its focus survive.
        const detKeys = () => { const seen = {}; return $$("#solve-main details").map((d) => { const sm = d.querySelector("summary"); const t = ((sm && sm.textContent) || "").replace(/\d+/g, "").trim(); seen[t] = (seen[t] || 0) + 1; return [d, t + "#" + seen[t]]; }); };
        const prev = last ? new Map(detKeys().map(([d, k]) => [k, d.open])) : null;
        const y = window.scrollY, nearBottom = !last || innerHeight + scrollY > document.body.scrollHeight - 260;
        const first = !last;
        last = sig; renderSolve(j);
        if (prev) detKeys().forEach(([d, k]) => { if (prev.has(k) && !d.classList.contains("proc")) d.open = prev.get(k); });
        if (first) { if (SOLVE_RUN.includes(j.state)) scrollTo({ top: document.body.scrollHeight }); }
        else if (nearBottom && SOLVE_RUN.includes(j.state)) scrollTo({ top: document.body.scrollHeight, behavior: "smooth" });
        else window.scrollTo(0, y);
      }
      return SOLVE_RUN.includes(j.state);
    };
    const keep = await load();
    if (keep && live(g)) { const t = setInterval(async () => { if (!(await load())) { clearInterval(t); loadHistory(true); } }, 4000); state.timers.push(t); }
  }
  function solveStatus(j) {
    if (["running", "queued"].includes(j.state) && j.alive === false) return ["failed", "已中断"];  // runner died without recording an error
    if (SOLVE_RUN.includes(j.state)) return ["running", j.state.startsWith("turn") ? "追问处理中" : "进行中"];
    return { done: ["done", "已完成"], error: ["failed", "出错"], waiting_fulltext: ["partial", "等待上传全文"], stopped: ["stopped", "已停止"] }[j.state] || ["queued", "排队中"];
  }
  function solveAside(j, nDone) {
    const steps = (j.steps || []).map((p) => `<div class="step ${esc(p.state === "error" ? "failed" : p.state === "waiting" ? "running" : p.state)}"><div class="bul">${stepBul(p.state === "waiting" ? "running" : p.state, SSTEP_ICON[p.name])}</div>
      <div><div class="nm">${esc(p.label)}${p.agent ? `<span class="faint" style="font-weight:500;font-size:12px"> · ${esc(agentZh(p.agent, p.name))}</span>` : ""}${p.state === "skipped" ? ' <span class="faint" style="font-weight:500;font-size:12px">· 跳过</span>' : p.state === "stopped" ? ' <span class="faint" style="font-weight:500;font-size:12px">· 已停止</span>' : ""}</div>${p.detail && p.state !== "stopped" ? `<div class="dt">${esc(p.detail)}</div>` : ""}</div></div>`).join("");
    const raw = (j.pdfs || []).filter((r) => r.startsWith("raw/"));
    const others = (j.files || []).filter((f) => !raw.includes("raw/" + f.name));
    const repro = [...(j.fulltext || []).filter((x) => x.repro_job).map((x) => [x.repro_job, x.title || x.id]), ...(j.repro_jobs || []).map((x) => [x.job, x.name])];
    return `<aside class="case-ws card live-ws" id="live-ws"><div class="ws-tabs" id="ws-toggle" role="button" tabindex="0" aria-expanded="false"><span class="on">智能体流程</span><span class="faint">${nDone} / ${(j.steps || []).length} 步</span><span class="spacer"></span><span class="ws-caret faint">${icon("chevR", "sm")}</span></div>
      <div class="ws-body"><div class="steps live-steps">${steps}</div>
        <div class="ws-sec"><div class="sub-h">任务信息</div><dl class="kv"><dt>编号</dt><dd class="mono">${esc(j.id)}</dd><dt>检索范围</dt><dd>${esc(j.scope_zh || "—")}</dd>${j.model_label ? `<dt>模型</dt><dd>${esc(j.model_label)}${j.agent_key_hint ? `<span class="faint">（API Key ${esc(j.agent_key_hint)}）</span>` : ""}</dd>` : ""}<dt>提交时间</dt><dd>${hm(j.created)}</dd></dl>
          ${raw.length || others.length ? `<div class="sub-h" style="margin-top:12px">附件</div><div class="rk-tags">${raw.map((r) => pdfChip(r.slice(4), solvePdf(j, r))).join("")}${others.map((f) => `<span class="chip outline">${icon("fileText", "sm")}${esc(f.name)}</span>`).join("")}</div>` : ""}
          ${repro.length ? `<div class="sub-h" style="margin-top:12px">发起的复现任务</div><div class="list">${repro.map(([jid, t]) => `<a class="list-item" href="#/jobs/${encodeURIComponent(jid)}"><span class="ico">${icon("play", "sm")}</span><span class="grow"><div class="t">${esc(stripTags(t || jid))}</div></span>${icon("chevR", "sm")}</a>`).join("")}</div>` : ""}
          ${j.result_url ? `<a class="btn sm pkg-btn" style="margin-top:12px" href="${esc(j.result_url)}" download data-tip="推荐方案、方法排名、问题卡、候选方法与追问各轮的图和代码">${icon("download", "sm")}<span>下载本任务结果</span></a>` : ""}</div></div></aside>`;
  }
  // what the execution and verification stages left: report, four-level evaluation, results and figures, repairs, algorithm, mapping
  function solveResults(j) {
    const none = () => "", full = (kind, data, more) => evFull(Object.assign({ kind, data }, more || {}), none);
    const ev = j.evaluation, mg = j.migration, al = j.algorithm, loops = arr(j.loops);
    if (!al && !mg && !ev && !j.report_md) return "";
    const file = (f) => `/api/solve/${encodeURIComponent(j.id)}/file/work/figures/${encodeURIComponent(f)}`;
    const bm = al && al.benchmark, bc = bm ? arr(bm.checks) : [];
    const card = (x) => `<div class="chat-ai">${x}</div>`;
    return chatPhase(AGENT7["合规校验智能体"] ? "合规校验智能体" : "智能体", "计算结果与四级评价", ev ? (ev.pass ? "四级评价通过" : "四级评价未通过") : "计算中")
      + (j.report_md ? card(`<div class="card fade-in"><h3>${icon("fileText")}分析报告</h3><div class="md">${md(j.report_md)}</div></div>`) : "")
      + (ev ? card(`<div class="card fade-in"><h3>${icon("shield")}四级评价<span class="spacer"></span>${badge(ev.pass ? "ok" : "warn", ev.pass ? "通过" : "未通过")}</h3>${ev.conclusion_zh ? `<p style="margin:0 0 12px">${esc(ev.conclusion_zh)}</p>` : ""}${levelCards(ev.levels, {})}</div>`) : "")
      + (mg ? card(foldCard("目标系统计算结果", `算法迁移智能体 · ${mg.converged === false ? "未收敛" : `${esc(mg.iterations)} 次迭代收敛`}`, full("migration", mg) + (arr(mg.figures).length ? `<div class="solve-figs">${arr(mg.figures).map((f) => `<figure><img src="${file(f.file)}" alt="${esc(f.caption_zh || "")}" loading="lazy"><figcaption>${esc(f.caption_zh || "")}</figcaption></figure>`).join("")}</div>` : ""), true)) : "")
      + (loops.length ? card(foldCard("反馈与重新规划", `任务统筹智能体 · ${loops.length} 次`, loops.map((x) => full("replan", null, x) + `<p class="faint">重新评价：${x.pass ? "通过" : "未通过"}</p>`).join(""), false)) : "")
      + (al ? card(foldCard("算法与基准算例", `算法生成智能体${bc.length ? ` · 基准核对 ${bc.filter((c) => c.pass).length}/${bc.length} 项满足` : ""}`, full("algorithm", al) + (bc.length ? `<div class="table-wrap"><table class="t"><thead><tr><th>${esc(bm.name_zh || "基准算例")}</th><th class="num">基准值</th><th class="num">计算值</th></tr></thead><tbody>${bc.map((c) => `<tr><td>${esc(c.quantity_zh)}</td><td class="num">${num(c.reference)}</td><td class="num">${num(c.value)} ${esc(c.unit === "1" ? "" : c.unit)}</td></tr>`).join("")}</tbody></table></div>` : ""), false)) : "")
      + (j.mapping ? card(foldCard("约束映射", `约束映射智能体 · ${arr(j.mapping.rows).length} 项`, full("mapping", j.mapping), false)) : "");
  }
  function renderSolve(j) {
    const [stCls, stLab] = solveStatus(j);
    const stalled = stCls === "failed" && j.state !== "error";
    const running = SOLVE_RUN.includes(j.state) && !stalled, failed = j.state === "error" || stalled;
    if (stalled && !j.error) j.error = { msg: "任务已中断，尚未完成", hint: "点击「从此步继续」接着运行" };
    const steps = j.steps || [], nDone = steps.filter((p) => p.state === "done" || p.state === "skipped").length;
    const cur = steps.find((p) => p.state === "running" || p.state === "waiting");
    const firstRun = running && !j.state.startsWith("turn");
    const loc = j.local, onl = j.online;
    const title = (j.problem_card && j.problem_card.title_zh) || String(j.problem || "工程问题").replace(/\s+/g, " ").slice(0, 60);
    const t1 = elapsed(j.created, running ? null : j.finished || j.updated);
    const turnsN = (j.turns || []).length;
    const head = `<div class="case-head card chat-head fade-in"><div class="cc-top">${badge(stCls, stLab, "lg")}<span class="chip">${esc(j.scope_zh || "")}</span>${(j.files || []).length ? `<span class="chip outline">${icon("clip", "sm")}附件 ${j.files.length} 个</span>` : ""}<span class="spacer"></span>${j.model_label ? `<span class="chip" data-tip="本任务调用的模型${j.agent_key_hint ? `（API Key ${esc(j.agent_key_hint)}）` : ""}">${icon("cpu", "sm")}${esc(j.model_label)}</span>` : ""}${j.result_url ? `<a class="btn sm pkg-btn" href="${esc(j.result_url)}" download data-tip="推荐方案、方法排名、问题卡、候选方法与追问各轮的图和代码">${icon("download", "sm")}<span>下载本任务结果</span></a>` : ""}</div>
      <h1>${esc(title)}</h1>
      <div class="cc-stats"><span>${icon("layers", "sm")}智能体流程 ${nDone} / ${steps.length} 步</span><span>${icon("db", "sm")}本地候选 ${((loc && loc.candidates) || []).length} 个</span><span>${icon("search", "sm")}联网候选 ${((onl && onl.candidates) || []).length} 篇</span><span>${icon("book", "sm")}全文 ${(j.fulltext || []).filter((x) => String(x.state || "").startsWith("delivered")).length} 篇</span><span>${icon("msg", "sm")}追问 ${turnsN} 轮</span><span class="spacer"></span><span class="faint">提交于 ${hm(j.created)}${t1 != null ? ` · ${running ? "已耗时" : "耗时"} ${dur(t1)}` : ""}</span></div></div>`;
    // ---- the conversation, in order --------------------------------------------------------------------------------
    const rawPdfs = (j.pdfs || []).filter((r) => r.startsWith("raw/"));
    const files = (j.files || []).length ? `<div class="rk-tags" style="margin-top:6px">${(j.files || []).map((f) => pdfChip(f.name, rawPdfs.includes("raw/" + f.name) ? solvePdf(j, "raw/" + f.name) : null)).join("")}</div>` : "";
    const q = chatUser("工程问题", "msg", `<div class="q-text">${esc(j.problem || "")}</div>`, files);
    const procHead = firstRun && cur ? `${esc(agentZh(cur.agent, cur.name) || "智能体")} · ${esc(cur.label)}` : j.state === "waiting_fulltext" ? "等待上传论文全文" : failed ? "流程出错" : j.state === "stopped" && !(j.user_stopped || {}).turn ? "流程已停止" : "智能体流程";
    const proc = procBlock(procHead, `${nDone} / ${steps.length} 步${t1 != null && !j.solution ? ` · ${dur(elapsed(j.created, firstRun ? null : j.updated))}` : ""} · 过程记录 ${(j.log || []).length} 条`, procLines(j.log), firstRun, firstRun);
    const interim = !j.solution && loc ? `<div class="card fade-in"><h3>${icon("db")}本地方法库检索结果<span class="faint" style="font-weight:500;font-size:12px">· 算法生成智能体</span><span class="spacer"></span>${loc.coverage ? badge(loc.coverage === "solved" ? "ok" : loc.coverage === "partial" ? "partial" : "failed", { solved: "本地库可解决", partial: "本地库部分解决", not_found: "本地库未找到" }[loc.coverage] || loc.coverage) : ""}</h3>${loc.coverage_zh ? `<p style="margin:0 0 10px">${esc(loc.coverage_zh)}</p>` : ""}${rankTable(loc.candidates)}</div>` : "";
    const online = onl && (onl.candidates || []).length ? `<details class="card fade-in more" ${j.solution ? "" : "open"}><summary><b>联网检索到的论文（${onl.candidates.length} 篇）</b><span class="faint">算法生成智能体 · OpenAlex / Crossref / arXiv / Semantic Scholar</span></summary>
      ${j.bib ? `<div style="display:flex;gap:8px;margin:10px 0"><button class="btn sm" id="bib-copy">${icon("fileText", "sm")}复制 BibTeX</button><a class="btn sm ghost" download="p2e_${esc(j.id)}.bib" href="data:text/plain;charset=utf-8,${encodeURIComponent(j.bib)}">下载 .bib</a></div>` : ""}${rankTable(onl.candidates, "online")}</details>` : "";
    const stopNote = j.state === "stopped" && !(j.user_stopped || {}).turn ? `<div class="ev ev-box stop-box fade-in"><div class="sub-h">${icon("pause", "sm")}已停止${(j.user_stopped || {}).step ? ` · 停在「${esc((steps.find((p) => p.name === j.user_stopped.step) || {}).label || "")}」` : ""}</div><p>已完成的步骤与结果均已保留，可从停止处继续。</p>${j.mine ? `<button class="btn primary sm" id="solve-retry">${icon("play", "sm")}从此步继续</button>` : ""}</div>` : "";
    const err = failed && j.error ? `<div class="card fail-card fade-in"><h3>${icon("alert")}出错：${esc(j.error.msg || "")}</h3>${j.error.hint ? `<p class="muted" style="margin:0 0 14px;font-size:13px">${icon("info", "sm")} ${esc(j.error.hint)}</p>` : ""}${j.mine ? `<button class="btn primary" id="solve-retry">${icon("refresh", "sm")}从此步继续</button>` : ""}</div>` : "";
    const answer = j.solution ? `${chatPhase("算法生成智能体", "解决方案", t1 != null ? `第一轮回答 · ${hm(j.finished || j.updated)}` : "")}<div class="chat-ai">${solutionHtml(j.solution, j.solution_md)}</div>` : "";
    const typing = firstRun ? chatTyping(cur ? `${agentZh(cur.agent, cur.name) || "智能体"}正在${cur.label}…` : "排队中…") : "";
    view.querySelector("#solve-main") || (view.innerHTML = `<div class="crumbs"><a href="#/">工作台</a>${icon("chevR")}<span>工程问题求解</span></div><div id="solve-main"></div>`);
    $("#solve-main").innerHTML = `${head}
      <div class="case-wrap chat-wrap"><div class="case-conv chat-conv noanim" id="chat-conv">
        ${q}${proc}${j.problem_card ? `<div class="chat-ai">${problemCardHtml(j.problem_card)}</div>` : ""}${interim ? `<div class="chat-ai">${interim}</div>` : ""}${fulltextCard(j) ? `<div class="chat-ai">${fulltextCard(j)}</div>` : ""}
        ${err}${stopNote}${answer}${solveResults(j)}${online ? `<div class="chat-ai">${online}</div>` : ""}${turnsHtml(j)}${typing}
        ${/* a single insertion point stays free here for future result blocks */ ""}
      </div>${solveAside(j, nDone)}</div>`;
    const rb = $("#solve-retry");
    if (rb) rb.addEventListener("click", async () => { rb.disabled = true; try { await api(`/api/solve/${encodeURIComponent(j.id)}/retry`, { method: "POST" }); toast("已继续运行"); loadHistory(true); setTimeout(route, 600); } catch (e) { toast(e.message, "err"); rb.disabled = false; } });
    $$("input[data-ft]").forEach((inp) => inp.addEventListener("change", async () => {
      const f = inp.files && inp.files[0]; if (!f) return;
      const fd = new FormData(); fd.append("file", f, f.name);
      try { await upload(`/api/solve/${encodeURIComponent(j.id)}/upload/${encodeURIComponent(inp.dataset.ft)}`, fd, () => {}); toast("已上传：" + f.name); route(); } catch (e) { toast(e.message, "err"); }
    }));
    const go = (skip) => async () => { try { await api(`/api/solve/${encodeURIComponent(j.id)}/continue`, { method: "POST", headers: { Accept: "application/json", "X-AI4R": "1", "Content-Type": "application/json" }, body: JSON.stringify({ skip }) }); toast(skip ? "将仅依据摘要继续" : "继续处理"); setTimeout(route, 600); } catch (e) { toast(e.message, "err"); } };
    const once = (fn) => async (e) => { $$("#ft-go, #ft-skip").forEach((b) => { b.disabled = true; }); await fn(e); };
    if ($("#ft-go")) $("#ft-go").addEventListener("click", once(go(false)));
    if ($("#ft-skip")) $("#ft-skip").addEventListener("click", once(go(true)));
    $$("[data-repro]").forEach((b) => b.addEventListener("click", async () => {
      b.disabled = true;
      try { const r = await api(`/api/solve/${encodeURIComponent(j.id)}/reproduce`, { method: "POST", headers: { Accept: "application/json", "X-AI4R": "1", "Content-Type": "application/json" }, body: JSON.stringify({ item: b.dataset.repro }) }); loadHistory(true); location.hash = "#/jobs/" + encodeURIComponent(r.job_id); } catch (e) { toast(e.message, "err"); b.disabled = false; }
    }));
    $$("[data-turn-retry]").forEach((b) => b.addEventListener("click", async () => {
      b.disabled = true;
      try { await api(`/api/solve/${encodeURIComponent(j.id)}/retry`, { method: "POST" }); toast("本轮重新开始"); loadHistory(true); setTimeout(route, 500); } catch (e) { toast(e.message, "err"); b.disabled = false; }
    }));
    wireWs();
    const bc = $("#bib-copy");
    if (bc) bc.addEventListener("click", async () => { try { await navigator.clipboard.writeText(j.bib); toast("BibTeX 已复制"); } catch (e) { toast("复制失败，请用下载", "err"); } });
    askDock(j);
  }
  function solveRow(r) {
    const lab = { done: ["done", "已完成"], error: ["failed", "出错"], waiting_fulltext: ["partial", "等待上传全文"], queued: ["queued", "排队中"] }[r.state] || ["running", "进行中"];
    return `<a class="list-item" href="#/solve/${encodeURIComponent(r.id)}"><span class="ico">${icon("search")}</span>
      <span class="grow"><div class="t">${esc(r.title || r.problem)}</div><div class="s">${esc(r.problem || "")}</div></span>
      <span style="text-align:right"><div>${badge(lab[0], lab[1])}</div><div class="s faint" style="font-size:12px;margin-top:3px">${r.answer_type ? esc(ANSWER[r.answer_type] || "") + " · " : ""}${rel(r.created)}</div></span></a>`;
  }

  // orthogonal polyline through pts [[x, y], ...] with every corner rounded (radius r, smaller on short legs)
  function rpath(pts, r) {
    r = r || 12;
    let d = `M${pts[0][0]} ${pts[0][1]}`;
    for (let i = 1; i < pts.length - 1; i++) {
      const [x0, y0] = pts[i - 1], [x1, y1] = pts[i], [x2, y2] = pts[i + 1];
      const l1 = Math.hypot(x1 - x0, y1 - y0), l2 = Math.hypot(x2 - x1, y2 - y1), k = Math.min(r, l1 / 2, l2 / 2);
      const ax = x1 - (x1 - x0) / l1 * k, ay = y1 - (y1 - y0) / l1 * k, bx = x1 + (x2 - x1) / l2 * k, by = y1 + (y2 - y1) / l2 * k;
      d += ` L${ax} ${ay} Q${x1} ${y1} ${bx} ${by}`;
    }
    const e = pts[pts.length - 1];
    return d + ` L${e[0]} ${e[1]}`;
  }
  // three stages, seven agents, one closed loop: columns 0-4, both decisions return to 任务统筹 along the right margin
  function frameSvg() {
    const W = 1240, bw = 196, bh = 62, x0 = 64, gap = 30, X = (i) => x0 + i * (bw + gap), A = "var(--accent)";
    const Y = [34, 166, 298, 398], mid = (r) => Y[r] + bh / 2;
    const box = (c, r, t, s1, a) => `<g><rect x="${X(c)}" y="${Y[r]}" width="${bw}" height="${bh}" rx="6" style="fill:var(--surface);stroke:${a ? A : "var(--border-strong)"}" stroke-width="1.3"/>
      <text x="${X(c) + bw / 2}" y="${Y[r] + (a ? 19 : 27)}" text-anchor="middle" style="font-size:13px;font-weight:600;fill:var(--text)">${t}</text>
      <text x="${X(c) + bw / 2}" y="${Y[r] + (a ? 35 : 44)}" text-anchor="middle" style="font-size:11px;fill:var(--text-3)">${s1}</text>
      ${a ? `<text x="${X(c) + bw / 2}" y="${Y[r] + 52}" text-anchor="middle" style="font-size:11px;font-weight:600;fill:${A}">${a}</text>` : ""}</g>`;
    const dia = (c, r, t, s1) => { const cx = X(c) + bw / 2, cy = mid(r), w = 82, h = 41; return `<polygon points="${cx},${cy - h} ${cx + w},${cy} ${cx},${cy + h} ${cx - w},${cy}" style="fill:var(--surface);stroke:var(--warn)" stroke-width="1.3"/>
      <text x="${cx}" y="${cy + (s1 ? 0 : 4)}" text-anchor="middle" style="font-size:12.5px;font-weight:600;fill:var(--text)">${t}</text>${s1 ? `<text x="${cx}" y="${cy + 15}" text-anchor="middle" style="font-size:11px;fill:var(--text-3)">${s1}</text>` : ""}`; };
    const ln = (pts, o) => `<path d="${rpath(pts, 8)}" fill="none" style="stroke:${(o && o.c) || "var(--text-3)"};${o && o.dash ? "stroke-dasharray:5 4" : ""}" stroke-width="1.3" marker-end="url(#fah)"/>`;
    const right = (c, r, d0, d1) => ln([[X(c) + (d0 ? bw / 2 + 82 : bw), mid(r)], [X(c + 1) + (d1 ? bw / 2 - 82 : 0) - 3, mid(r)]]);
    const down = (r) => { const gy = Y[r] + bh + 35; return ln([[X(4) + bw / 2, Y[r] + bh], [X(4) + bw / 2, gy], [X(0) + bw / 2, gy], [X(0) + bw / 2, Y[r + 1] - 3]]); };
    const band = (r, t) => `<rect x="10" y="${Y[r] - 18}" width="${W - 56}" height="${bh + 36}" rx="8" style="fill:var(--surface-2);stroke:none"/><text x="34" y="${mid(r) - 4}" text-anchor="middle" style="font-size:14px;font-weight:600;fill:${A}">${t[0]}</text><text x="34" y="${mid(r) + 15}" text-anchor="middle" style="font-size:14px;font-weight:600;fill:${A}">${t[1]}</text>`;
    const yb = Y[2] + bh + 122, xr = W - 16;
    const txt = (x, y, t, o) => `<text x="${x}" y="${y}" text-anchor="${(o && o.a) || "start"}" style="font-size:11.5px;fill:${(o && o.c) || "var(--text-2)"}">${t}</text>`;
    return `<svg viewBox="0 0 ${W} 500" role="img" aria-label="三阶段七智能体协同流程"><defs><marker id="fah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" style="fill:var(--text-3)"/></marker></defs>
      ${band(0, "统筹")}${band(1, "执行")}${band(2, "校验")}
      ${box(0, 0, "输入论文或工程问题", "算例数据 · 电网资料")}${box(1, 0, "解析计算目标", "潮流类型 · 求解变量 · 输出", "目标解析智能体")}${box(2, 0, "明确运行条件与约束", "负荷 · 机组出力 · 电压限值", "目标解析智能体")}${box(3, 0, "分解任务", "构建任务依赖图", "任务统筹智能体")}${box(4, 0, "制定或调整计划", "分配智能体与计算资源", "任务统筹智能体")}
      ${[0, 1, 2, 3].map((c) => right(c, 0)).join("")}${down(0)}
      ${box(0, 1, "核查数据与求解环境", "单位基准 · 依赖 · 求解器参数", "环境诊断智能体")}${box(1, 1, "检索算法与机理知识", "已复现方法库 · 学术文献", "算法生成智能体")}${box(2, 1, "映射节点功率平衡约束", "变量 · 拓扑 · 标幺基准", "约束映射智能体")}${box(3, 1, "生成能流求解代码", "修正方程 · 迭代 · 收敛判据", "算法生成智能体")}${box(4, 1, "复现原算例", "逐图计算", "算法生成智能体")}
      ${[0, 1, 2, 3].map((c) => right(c, 1)).join("")}${down(1)}
      ${box(0, 2, "核对原文算法与基准解", "数值目标 · 独立求解器", "合规校验智能体")}${dia(1, 2, "复现达标？")}${box(2, 2, "适配目标电网并计算", "接口 · 参数 · 单位", "算法迁移智能体")}${box(3, 2, "四级评价", "任务 · 算法 · 数值 · 电网物理", "合规校验智能体")}${dia(4, 2, "校验通过？")}
      ${right(0, 2, 0, 1)}${right(1, 2, 1, 0)}${right(2, 2)}${right(3, 2, 0, 1)}
      ${txt(X(1) + bw / 2 + 86, mid(2) - 7, "是")}
      ${ln([[X(1) + bw / 2, mid(2) + 41], [X(1) + bw / 2, yb], [xr, yb], [xr, mid(0)], [X(4) + bw + 4, mid(0)]], { dash: 1, c: "var(--warn)" })}
      <path d="M${X(4) + bw / 2 + 82} ${mid(2)} L${xr} ${mid(2)}" fill="none" style="stroke:var(--warn);stroke-dasharray:5 4" stroke-width="1.3"/>
      ${txt(X(1) + bw / 2 + 8, mid(2) + 58, "否", { c: "var(--warn)" })}${txt(X(4) + bw / 2 + 88, mid(2) - 7, "否", { c: "var(--warn)" })}
      ${txt(X(2) + bw / 2, yb - 8, "反馈未通过项，重新规划", { c: "var(--warn)" })}
      ${ln([[X(4) + bw / 2, mid(2) + 41], [X(4) + bw / 2, Y[3] - 3]])}${txt(X(4) + bw / 2 + 8, mid(2) + 58, "是")}
      ${box(4, 3, "生成分析报告并归档", "代码版本 · 输入数据 · 运行环境", "任务统筹智能体")}
    </svg>`;
  }
  const agentDuty = () => `<div class="duty">${STAGES.map(([st, as], i) => `<div class="duty-s"><div class="ag-sh"><span>${i + 1}</span>${st}</div>${as.map((a) => `<div class="duty-a">${icon(AGENT7[a][0], "sm")}<div><b>${a}</b><p>${AGENT7[a][1]}</p></div></div>`).join("")}</div>`).join("")}</div>`;
  const levelTable = () => `<div class="lv4">${LEVELS.map(([t, sub], i) => `<div><span class="ev4-n">${i + 1}</span><b>${t}</b><p>${sub}</p></div>`).join("")}</div>`;


  async function pageMethod(_, g) {
    let ruleNo = 0;
    const rule = (ic, t, body, id) => `<div class="rule fade-in" ${id ? `id="${id}"` : ""}><div><h4><span class="rule-n num">${String(++ruleNo).padStart(2, "0")}</span>${esc(t)}</h4>${body}</div></div>`;
    view.innerHTML = `
      ${pageHead(UI.methodPageTitle, UI.methodPageLead)}
      <div class="sec-head left"><h2>${UI.mFrame}</h2></div>
      <div class="card flow fade-in" style="padding:20px 22px 10px" id="m-frame"><div class="flow-x">${frameSvg()}</div></div>
      <div class="card fade-in" style="margin-top:16px"><h3>七个智能体的职责</h3>${agentDuty()}</div>
      <div class="card fade-in" style="margin-top:16px"><h3>四级评价</h3><p class="card-sub">每级逐项记录核查对象、判据、数值与结论，同时留存代码版本、输入数据和运行环境，结果可追溯。</p>${levelTable()}</div>
      <div class="card fade-in" style="margin-top:16px"><h3>${icon("grid")}${UI.mTaxonomy}</h3><p class="card-sub">两级分类，互不重叠：每篇论文只归入一个小类。冷网与热网并为一类。</p><div id="m-tax" class="tax"></div></div>
      <div class="sec-head left" style="margin-top:28px"><h2>${UI.mRules}</h2></div>
      <div class="grid g2">
        ${rule("target", "复现评分与分层", `<p>目标解析智能体从论文中摘取 5–15 个数值结果作为隐藏目标（优先取表格数值；从图中读取的数值容差放宽到 10%），封存后由合规校验智能体调用检查程序评分。</p>
          <div class="gauge"><div class="track"><i style="width:30%;background:var(--bad-soft)"></i><i style="width:30%;background:var(--warn-soft)"></i><i style="width:40%;background:var(--ok-soft)"></i></div>
          <div class="lbls"><span style="left:15%">未复现</span><span style="left:45%">部分复现</span><span style="left:80%">复现成功</span></div><div class="lbls" style="margin-top:0"><span style="left:30%;font-weight:600;color:var(--warn)">30%</span><span style="left:60%;font-weight:600;color:var(--ok)">60%</span></div></div>
          <p>得分 = 落在容差内的目标所占比例，取最好的一轮。容差：物理量 2%–5%，迭代次数 ±1 次或 ±20%，计算时间之比 ±25%。三层依次进行，任一层达到 60% 即停止。${esc(UI.capRule)}</p>
          <ul><li><b>盲复现（≤ 2 轮）</b>：论文结果已从副本中删去，只依据方程、算法和输入数据复现。</li><li><b>开放原文结果（≤ 2 轮）</b>：可看到逐项误差，只能用来查找建模错误，不得为贴合数值而调参。</li><li><b>补充算例条件（1 轮，视效果追加 1 轮）</b>：可补充论文缺失的参数，最多标定两个确实未知的参数，并逐项记录。</li></ul>`)}
        ${rule("shield", UI.mAnti, `<ul><li><b>盲复现文本</b>：删除论文结果后再自动检查是否残留目标数值。</li><li><b>封存目标</b>：目标数值存放在算法生成智能体无法访问的位置，读完论文后正文与作者代码也一并封存。</li><li><b>独立重跑</b>：复现结束后由检查程序重新运行代码，结果必须可以再现。</li><li><b>硬编码扫描</b>：代码中与目标值相同的数字逐条列出并复核。</li><li><b>独立核查</b>：对评分有疑问的目标，由一名核查员提出修改，再由两名独立复核员分别复算，结果一致后方可生效。</li><li><b>逐图复现</b>：数值核验通过后参照原图统一子图、坐标与图例，曲线仍由代码计算；另一智能体在空目录中重跑代码并核对数据来源，禁止描点。</li></ul>`)}
        ${rule("net", "工程模型库（IES134）验证与对比基准", `<ul>
          <li><b>按类别选基准</b>：不同潮流问题采用该领域公认的基准方法（见下表）。稳态潮流以牛顿–拉夫逊法为基准；暂态/动态能流、概率能流、孤岛微网等问题不以稳态牛顿法为基准。</li>
          <li><b>统一设置</b>：同一工况下，论文方法、论文中的对比方法与基准方法采用相同的收敛容差、相同的初值（默认平启动，较差初值与病态工况另行设定）和同一参考解。</li>
          <li><b>标准工况集</b>：基态；轻载 ×0.5、×0.8；重载 ×1.2、×1.5、×2.0（负荷最多 2 倍）；较差初值；三种病态工况（初值使雅可比奇异、拓扑参数导致雅可比病态、弱电网重载）。结论统一按基态与负荷 ×0.8、×1.2 判定。</li>
          <li><b>修改须记录</b>：方法假设与 IES134 冲突时先原样运行并记录原因，必要时做最小修改，页面标注“基于修改后的 IES134”。计算时间取多次运行的中位数。</li></ul>`)}
        ${rule("search", "方法检索与排序", `<ul>
          <li><b>检索顺序</b>：先查已复现的方法库（有复现与 IES134 证据），再查本地文献库与 Web of Science 固定检索池，仍不足或用户要求时联网检索学术数据库，并考虑其他行业的成熟方法。</li>
          <li><b>排序依据</b>：按“能否解决该问题”的可能性排序（能流种类、稳态/动态、网络类型、具体难点、数据要求），不按引用数排序；具有复现证据的方法适当优先，但不优先于与问题明显更契合的文献。</li>
          <li><b>全文与新方法</b>：需要全文时列出论文与 BibTeX，请用户补充 PDF；读完全文后给出方案。没有现成答案或用户要求时，说明由哪几篇论文的哪一部分组合，以及新增风险与验证方法。</li>
          <li><b>可溯源</b>：每个候选都必须能在方法库或学术数据库中查到，DOI 经核对；未经本平台复现的结论标为“论文自述”。</li></ul>`)}
        ${rule("hash", "统计口径与引用来源", `<ul>
          <li><b>文献来源</b>：Web of Science 核心合集固定检索式（高级检索，检索日 2026-11-15，命中 <b>4,980</b> 条），并补充本地综合能源系统文献库中的相关论文。检索关键词见下。</li>
          <li><b>筛选与复现顺序</b>：排除优化调度、规划、市场、预测、综述等不属于能流计算的研究，以及重复记录、数据集与通用工具箱说明；按主题契合度、数据可得性和可核对的数值输出评定，优先复现算例数据较完整或附有效外部数据链接的论文。</li>
          <li><b>纳入统计的 200 篇</b>：在已完成复现流程的论文中，由两名评审按同一标准独立评定与 IES134 综合能源系统的相关性（网络类型与能源种类、方法能否用于 IES134），评定时不参考复现结果，取相关性最高的 200 篇，覆盖电力潮流、稳态与动态多能流、天然气管网与热力管网潮流、概率能流及状态估计、安全域等相关分析各方向。</li>
          <li><b>复现成功率</b> = 复现成功 /（复现成功 + 部分复现 + 未复现），每篇只计一次；因论文缺少可核对数据而暂缓、或仍在处理中的论文不计入。</li>
          <li><b>引用次数</b>：取 Web of Science 核心合集被引次数（Times Cited）；Web of Science 未收录的少数论文改用 OpenAlex（按 DOI）被引次数，以浅色数字加 <span class="cite-alt">◦</span> 标出，悬停可查看来源与日期。</li></ul>
          <div class="kw-box"><div class="sub-h">Web of Science 检索关键词</div><div class="kw-row"><b>网络背景</b><span class="kw">integrated energy system</span><span class="kw">multi-energy</span><span class="kw">energy hub</span><span class="kw">electricity-gas</span><span class="kw">electricity-heat</span><span class="kw">district heating / cooling</span><span class="kw">natural gas network</span><span class="kw">hydrogen pipeline</span></div><div class="kw-row"><b>计算任务</b><span class="kw">energy flow</span><span class="kw">power flow</span><span class="kw">load flow</span><span class="kw">gas flow</span><span class="kw">thermal-hydraulic</span><span class="kw">state estimation</span><span class="kw">transient / dynamic simulation</span><span class="kw">stability / security analysis</span></div><div class="kw-row"><b>题名限定</b><span class="kw">model</span><span class="kw">simulation</span><span class="kw">calculation</span><span class="kw">algorithm</span><span class="kw">method</span><span class="kw">probabilistic</span><span class="kw">quasi-dynamic</span></div><div class="kw-row"><b>排除</b><span class="kw">dispatch</span><span class="kw">scheduling</span><span class="kw">planning</span><span class="kw">unit commitment</span><span class="kw">market</span><span class="kw">forecast</span><span class="kw">review</span><span class="kw">energy management</span></div>
          <details class="kw-q"><summary>完整检索式</summary><pre class="mono">#1 TS=(&quot;integrated energy system*&quot; OR &quot;integrated energy network*&quot; OR &quot;multi-energy system*&quot; OR &quot;multi energy system*&quot; OR &quot;multi-energy network*&quot; OR &quot;multi-energy&quot; OR &quot;multi-carrier&quot; OR &quot;multiple energy carrier*&quot; OR &quot;energy hub*&quot; OR &quot;electricity-gas&quot; OR &quot;electricity and natural gas&quot; OR &quot;electricity and gas&quot; OR &quot;electrical and natural gas&quot; OR &quot;natural gas and electric*&quot; OR &quot;gas-electric*&quot; OR &quot;electric-gas&quot; OR &quot;power-gas&quot; OR &quot;electricity-heat*&quot; OR &quot;electric-heat*&quot; OR &quot;heat-electric*&quot; OR &quot;electricity and heat*&quot; OR &quot;heat and electric*&quot; OR &quot;electro-thermal&quot; OR &quot;electrical-thermal&quot; OR &quot;combined heat and power network*&quot; OR &quot;power-to-gas&quot; OR &quot;district heating&quot; OR &quot;district cooling&quot; OR &quot;heating network*&quot; OR &quot;heat network*&quot; OR &quot;heating system*&quot; OR &quot;heat system*&quot; OR &quot;natural gas network*&quot; OR &quot;natural gas system*&quot; OR &quot;natural gas pipeline*&quot; OR &quot;gas pipeline network*&quot; OR &quot;gas transmission network*&quot; OR &quot;gas distribution network*&quot; OR &quot;gas network*&quot; OR &quot;gas system*&quot; OR &quot;gas grid*&quot; OR &quot;gas transportation&quot; OR &quot;gas transport network*&quot; OR &quot;hydrogen network*&quot; OR &quot;hydrogen pipeline*&quot; OR &quot;coupled network*&quot; OR &quot;coupled energy&quot;)
#2 TS=(&quot;energy flow*&quot; OR &quot;power flow*&quot; OR &quot;load flow*&quot; OR &quot;gas flow*&quot; OR &quot;heat flow*&quot; OR &quot;thermal-hydraulic&quot; OR &quot;hydraulic-thermal&quot; OR &quot;thermo-hydraulic&quot; OR &quot;hydraulic and thermal&quot; OR &quot;hydraulic model*&quot; OR &quot;hydraulic analysis&quot; OR &quot;hydraulic calculation*&quot; OR &quot;hydraulic simulation*&quot; OR &quot;state estimation&quot; OR &quot;steady-state analysis&quot; OR &quot;steady state analysis&quot; OR &quot;steady-state simulation*&quot; OR &quot;steady-state model*&quot; OR &quot;transient analysis&quot; OR &quot;transient simulation*&quot; OR &quot;transient model*&quot; OR &quot;dynamic simulation*&quot; OR &quot;dynamic analysis&quot; OR &quot;dynamic model*&quot; OR &quot;numerical simulation*&quot; OR &quot;network simulation*&quot; OR &quot;pipeline simulation*&quot; OR &quot;flow calculation*&quot; OR &quot;flow analysis&quot; OR &quot;flow model*&quot; OR &quot;flow distribution&quot; OR &quot;contingency analysis&quot; OR &quot;observability&quot; OR &quot;stability analysis&quot; OR &quot;security assessment&quot; OR &quot;sensitivity analysis&quot; OR &quot;composition tracking&quot; OR &quot;hydrogen tracking&quot; OR &quot;quality tracking&quot; OR &quot;temperature dynamics&quot; OR &quot;quasi-dynamic&quot;)
#3 TI=(&quot;energy flow*&quot; OR &quot;power flow*&quot; OR &quot;load flow*&quot; OR &quot;gas flow*&quot; OR &quot;heat flow*&quot; OR hydraulic* OR &quot;state estimation&quot; OR observability OR model* OR simulat* OR calculat* OR analys* OR solution* OR solver* OR algorithm* OR method* OR dynamic* OR transient* OR &quot;steady-state&quot; OR &quot;steady state&quot; OR stability OR security OR contingency OR estimat* OR probabilistic OR uncertain* OR tracking OR &quot;quasi-dynamic&quot;)
#4 TI=(dispatch* OR scheduling OR schedule* OR planning OR &quot;unit commitment&quot; OR market* OR bidding OR pricing OR price* OR trading OR &quot;demand response&quot; OR expansion OR sizing OR siting OR &quot;capacity configuration&quot; OR &quot;capacity allocation&quot; OR forecast* OR &quot;reinforcement learning&quot; OR review OR survey OR overview OR &quot;state of the art&quot; OR &quot;carbon emission*&quot; OR &quot;life cycle&quot; OR &quot;techno-economic&quot; OR exergy OR &quot;energy management&quot;)
#5 (#1 AND #2 AND #3) NOT #4</pre></details><p class="m-meta faint"><span id="m-count"></span><span id="m-wos"></span></p></div>`, "rule-scope")}
      </div>
      <div class="card fade-in" style="margin-top:16px"><h3>${icon("scale")}各类潮流问题的对比基准</h3><p class="card-sub">依据各类论文全文中实际采用的对比方法，选取领域内公认、引用广泛的代表性方法作为基准，并纳入本课题组的相关研究成果；文献信息均经独立核对。</p><div id="m-base"></div></div>`;
    try {
      const [cards] = await Promise.all([loadCards(), loadMeta()]);
      if (!live(g)) return;
      const meta = META(), disp = cards.filter(inDisplay), sc = scopeCounts(cards);
      $("#m-count").textContent = `当前纳入统计 ${disp.length} 篇`;
      const bl = meta.baselines || [];
      const mb = $("#m-base");
      const NEWTON = { yes: ["ok", "适用"], partly: ["partial", "仅作精度参考"], no: ["failed", "不适用"] };
      if (mb) mb.innerHTML = bl.length ? `<div class="tbl-wrap"><table class="t base-t stk"><thead><tr><th style="width:19%">问题类别</th><th style="width:27%">对比基准</th><th style="width:136px">牛顿法</th><th class="hide-sm">选取依据</th></tr></thead><tbody>${bl.map((b) => `<tr><td>${esc(b.class_zh)}</td><td><b>${esc(b.baseline_zh)}</b>${b.ref ? `<div class="faint" style="font-size:12px">${esc(b.ref)}</div>` : ""}${b.accuracy_zh ? `<div class="faint" style="font-size:12px">精度参照：${esc(b.accuracy_zh)}</div>` : ""}</td><td>${NEWTON[b.newton] ? badge(NEWTON[b.newton][0], NEWTON[b.newton][1]) : ""}</td><td class="hide-sm faint" style="font-size:12px;line-height:1.6">${esc(b.why_zh || "")}</td></tr>`).join("")}</tbody></table></div>` : "";
      $("#m-wos").textContent = meta.wos_date ? `引用数据截至 ${meta.wos_date}` : "";
      $("#m-tax").innerHTML = meta.tree.map((t) => `<div class="tax-l1"><div class="tax-h">${esc(t.zh)}<span class="faint">${disp.filter((c) => t.leaves.includes(leafOf(c))).length} 篇</span></div>
        ${t.leaves.map((leaf) => `<div class="tax-leaf"><b>${esc(leafZh(leaf))}</b><span class="num faint">${disp.filter((c) => leafOf(c) === leaf).length} 篇</span><p>${esc(UI.taxDef[leaf] || "")}</p></div>`).join("")}</div>`).join("") +
        `<p class="tax-out faint">${esc(leafZh("dispatch"))} 不展示：${esc(UI.taxDef.dispatch)}</p>`;
    } catch (e) { /* the static text above stays useful */ }
  }


  // 工程模型库: what the library is, the IES134 system (structure figure with the reference solution), its components
  const IES134_REF = "孙秋野,王晶宇,胡旭光,等.综合能源仿真系统及其多场景数据集构建策略和案例[J/OL].电力系统自动化,1-34[2026-11-24].";
  const IES134_URL = "https://link.cnki.net/urlid/32.1180.TP.20260303.1814.004";
  async function pageFramework(_, g) {
    view.innerHTML = `
      ${pageHead(UI.frameworkPageTitle, UI.frameworkPageLead)}
      <div class="sec-head left"><h2>IES134 综合能源系统</h2></div>
      <p class="sec-lead">IES134 是本课题组已发表的电–气–热–冷综合能源仿真系统及其多场景数据集<sup><a href="#/framework" class="ref-jump" data-ref="ies-ref" title="跳转到参考文献 [1]">[1]</a></sup>，由工程应用场景抽象而来，含 134 个综合节点及电、气、热、冷四类能源子网。下图为原论文中的系统结构图，悬停节点编号或线路可查看该处的基态潮流参考解。基态潮流参考解用经过校验的稳态牛顿–拉夫逊求解器求得的 IES134 基态运行点，包括各节点电压、功率、气压、流量与供回水温度等，作为方法迁移后结果的比较基准。</p>
      <div class="card pad-0" id="ies-structure"><div style="padding:24px" class="faint">${UI.flowLoading}</div></div><div class="card ies-dev" id="m-dev" style="margin-top:16px"><h3>${icon("cpu")}系统组成</h3><div class="faint">${UI.flowLoading}</div></div>
      <div class="card fade-in" id="ies-ref" style="margin-top:16px"><h3>${icon("book")}参考文献</h3><p style="font-size:13px;line-height:1.7;margin:0">[1] ${esc(IES134_REF)}<a href="${IES134_URL}" target="_blank" rel="noopener">${IES134_URL}</a>.</p></div>`;
    mountStructure($("#ies-structure"), g);
    // in-page reference jump: the hash holds the route, so scroll instead of following #ies-ref
    $$(".ref-jump", view).forEach((a) => a.addEventListener("click", (e) => {
      e.preventDefault();
      const t = document.getElementById(a.dataset.ref);
      if (!t) return;
      t.scrollIntoView({ behavior: "smooth", block: "center" });
      t.classList.add("ref-hit");
      setTimeout(() => t.classList.toggle("ref-hit", false), 1700);
    }));
    try {
      const topo = await loadTopo();
      if (!live(g)) return;
      const nets = topo.networks || {}, dev = topo.devices || {};
      const DEVZH = { cchp: "冷热电联供（CCHP）", p2g: "电转气（P2G）", eb: "电锅炉", gb: "燃气锅炉", ts: "储热", ec: "电制冷机" };
      $("#m-dev").innerHTML = `<h3>${icon("cpu")}系统组成</h3><dl class="kv">${["electric", "gas", "heat", "cold"].filter((k) => nets[k]).map((k) => `<dt>${UI.flowTabs[k]}</dt><dd>${esc(UI.flowSize((nets[k].nodes || []).length, (nets[k].edges || []).length))}</dd>`).join("")}</dl>
        <div class="sub-h" style="margin-top:14px">耦合设备</div><dl class="kv">${Object.keys(dev).filter((k) => (dev[k] || []).length).map((k) => `<dt>${esc(DEVZH[k] || k)}</dt><dd>${dev[k].length} 台</dd>`).join("")}</dl>`;
    } catch (e) { const el = $("#m-dev"); if (el && live(g)) el.innerHTML = `<p class="faint">${UI.flowLoadFail}</p>`; }
  }

  // =========================================================================================
  // MCP 接入 (#/mcp): the Paper-to-Engineering MCP service for the user's own agent, in install order
  // (what it is -> download & install -> configure the agent -> verify & example -> source & citation)
  // =========================================================================================

  // ---- public links and the IES134 citation (MCP 接入, 本地部署, 工程模型库) ------------------------------------------
  const GH = { main: "https://github.com/QiuyeSun/Paper-to-Engineering", mcp: "https://github.com/QiuyeSun/Paper-to-Engineering-MCP" };
  const GH_SVG = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z"/></svg>';
  const IES_CITE = "[1]孙秋野,王晶宇,胡旭光,等.综合能源仿真系统及其多场景数据集构建策略和案例[J/OL].电力系统自动化,1-34[2026-11-29].https://link.cnki.net/urlid/32.1180.TP.20260303.1814.004.";
  const ghCards = () => `<div class="gh-cards">
      <a class="gh-card card" href="${GH.main}" target="_blank" rel="noopener noreferrer">${GH_SVG}<span><b>Paper-to-Engineering</b><small>平台完整源码：网页、复现编排、工程求解，下载后本地部署</small><code>github.com/QiuyeSun/Paper-to-Engineering</code></span>${icon("ext", "sm")}</a>
      <a class="gh-card card" href="${GH.mcp}" target="_blank" rel="noopener noreferrer">${GH_SVG}<span><b>Paper-to-Engineering-MCP</b><small>独立分发的 MCP 服务包（p2e-mcp），接入自己的大模型智能体</small><code>github.com/QiuyeSun/Paper-to-Engineering-MCP</code></span>${icon("ext", "sm")}</a>
    </div>`;
  const citeBlock = () => `<div class="cite-box card fade-in">
      <div class="cite-h">${icon("book", "sm")}<b>引用工程模型库（IES134）算例与数据集</b></div>
      <p class="mcp-p">工程模型库（IES134）的算例与数据集出自孙秋野等，综合能源仿真系统及其多场景数据集构建策略和案例，电力系统自动化，2026，DOI 10.7500/AEPS20250627005。使用其数据或结果时欢迎引用该文；许可与署名见服务包内的 LICENSE 与 NOTICE。</p>
      <div class="mcp-code"><div class="mcp-code-b"><pre><code>${esc(IES_CITE)}</code></pre><button type="button" class="btn sm ghost mcp-copy" data-copy="${esc(IES_CITE)}" aria-label="复制引用">${icon("check", "sm")}<span>复制</span></button></div></div>
    </div>`;
  // one delegated copy handler for every [data-copy] button (algorithm library, deploy page, citation)
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-copy]"); if (!b || b.dataset.bound) return;
    try { await navigator.clipboard.writeText(b.dataset.copy || ""); toast("已复制"); } catch (err) { toast("复制失败，请手动选中复制", "err"); }
  });

  // the 12 tools of the default contract build, one line each (server docstrings carry the full descriptions)
  const MCP_TOOLS = [
    ["search_methods", "方法库", "按问题描述检索已复现论文的方法，先判适用性再排序"],
    ["get_method_card", "方法库", "读取一篇论文的方法档案：题录、复现证据与 IES134 迁移记录"],
    ["check_applicability", "方法库", "判断某方法对所述问题能否执行、模型是否适用"],
    ["list_problem_classes", "类别基准", "列出问题类别，以及各类的对比基准与方法数"],
    ["get_class_baseline", "类别基准", "读取某类问题的对比基准、文献出处与验证状态"],
    ["list_ies134_scenarios", "IES134", "列出 IES134 的稳态工况、基准场景与负荷系数范围"],
    ["get_ies134_reference", "IES134", "查询 IES134 参考解，每个物理量带单位与来源"],
    ["run_ies134_powerflow", "计算", "计算 IES134 电–气–热–冷能流，并独立核验网络方程"],
    ["run_class_baseline", "计算", "在临时副本中运行登记的类别基准包"],
    ["run_method", "计算", "用指定论文的方法包计算 IES134 工况"],
    ["list_method_packages", "计算", "列出可运行的论文方法包与类别基准包"],
    ["verify_ies134_solution", "核验", "核验你自己算出的 IES134 解是否满足网络方程"],
  ];
  // verification.conclusion.label_zh as returned by envelope.py; a number is cited as a conclusion only when
  // conclusion.allowed is true
  const MCP_VERDICT = [
    [[["ok", "已独立核验"]], "全部必需检查已运行并通过，可直接作为结论。"],
    [[["partial", "未独立核验"]], "部分检查无法运行，可作为结论，但须注明“未独立核验”及原因。"],
    [[["failed", "核验未通过"], ["failed", "无可用结论"], ["failed", "不能作为结论"]], "有检查未通过、请求超出范围或存在阻断项，不作为结论。"],
  ];
  // one recorded call (run_ies134_powerflow, base case x1.2, 2026-12-03), abbreviated to the fields an answer uses
  const MCP_EX_ASK = "用 p2e 计算工程模型库（IES134）负荷提高到 1.2 倍时的电–气–热–冷能流，给出电压最低和气压最低的节点，并说明结果是否经过核验。";
  const MCP_EX_CALL = 'run_ies134_powerflow(condition="base", load_factor=1.2)';
  const MCP_EX_RESULT = JSON.stringify({
    tool: "run_ies134_powerflow", status: "ok", message_zh: "已求解，独立核验通过",
    result: { condition: "load x1.2", converged: true,
      ranges: { V_min: 0.9699, V_min_bus: "N129", P_gas_min_kPa: 274.91, P_gas_min_node: "N77" },
      losses: { electric_P_MW: 1.130 } },
    units: { "ranges.V_min": "p.u.", "ranges.P_gas_min_kPa": "kPa", "losses.electric_P_MW": "MW" },
    applicability: { status: "有条件适用", reasons_zh: ["非标准工况：无存档参考解，只做独立方程核验"] },
    verification: { verdict: "pass", summary_zh: "全部 17 项必需核验已运行并通过", conclusion: { allowed: true, label_zh: "已独立核验" } },
    provenance: { engine: { name: "iescore", profile: "corrected" }, sources: [{ path: "data:kit/ies134/case_ies134_abc1.json", role: "基态算例" }] },
  }, null, 2);
  const MCP_EX_ANSWER = "负荷 1.2 倍时四个能流子系统均收敛。电压最低 0.970 p.u.（节点 N129），气压最低 274.9 kPa（节点 N77），电网有功损耗 1.13 MW。结果已独立核验：17 项网络方程检查全部通过。";
  // the entry to #/mcp from 评测规则 and 工作台

  // ---- install paths: macOS / Linux and Windows (待测试) ------------------------------------------------------------
  const MCP_OS = [["posix", "macOS / Linux"], ["win", "Windows"]];
  const MCP_LS = { posix: "ai4r-v2-mcp-dir", win: "ai4r-v2-mcp-dir-win", os: "ai4r-v2-mcp-os" };
  const MCP_DIR_DEFAULT = { posix: "/path/to/p2e-mcp", win: "C:\\p2e\\p2e-mcp" };
  // no spaces or quotes: the path goes unquoted into shell commands, and TRAE rejects a command with a space
  const MCP_DIR_OK = { posix: /^\/[^\s"'`$\\]{1,199}$/, win: /^[A-Za-z]:(\\[^\s"'`$\\/:*?<>|]+)*\\?$/ };
  const mcpSep = (os) => (os === "win" ? "\\" : "/");
  // the folder the zip is extracted into is the parent of the p2e-mcp folder; a typed path that does not end in
  // p2e-mcp gets that folder appended, so the unzip target and later commands always agree
  const mcpDir = (v, os) => {
    const s = mcpSep(os), t = v.replace(os === "win" ? /\\+$/ : /\/+$/, "");
    return t.endsWith(s + "p2e-mcp") ? t : t + s + "p2e-mcp";
  };
  const mcpParent = (dir, os) => {
    const p = dir.slice(0, -("p2e-mcp".length + 1));
    return os === "win" ? (/^[A-Za-z]:$/.test(p) ? p + "\\" : p) : p || "/";
  };
  const MCP_ROUTES = [["venv", "venv 安装"], ["uv", "uv 安装"]];
  const mcpBin = (dir, route, os) => (route === "uv" ? "p2e-mcp" : os === "win" ? `${dir}\\.venv\\Scripts\\p2e-mcp.exe` : `${dir}/.venv/bin/p2e-mcp`);
  function mcpSteps(dir, os) {
    const par = mcpParent(dir, os);
    const unzip = "解压服务包。压缩包内是一个 p2e-mcp 文件夹，把它的绝对路径填入上方输入框，本页的命令与配置随之更新。";
    const check = "检查能否启动，显示版本号即可。服务由智能体按需启动，无需常驻。";
    const exec = "[exec] 安装计算类工具（run_method、run_class_baseline）所需的科学计算库。";
    if (os === "win") return [
      [unzip, [["", `Expand-Archive p2e-mcp.zip -DestinationPath ${par}`]]],
      ["安装，任选一种。", [["venv：建立虚拟环境并安装", `cd ${dir}\npy -3 -m venv .venv\n.venv\\Scripts\\python -m pip install ".[exec]"`], ["uv：安装为独立命令 p2e-mcp", `cd ${par}\nuv tool install ".\\p2e-mcp[exec]"`]], exec],
      [check, [["", `# venv 安装\n${dir}\\.venv\\Scripts\\p2e-mcp.exe --version\n# uv 安装\np2e-mcp --version`]]],
    ];
    return [
      [unzip, [["", `unzip p2e-mcp.zip -d ${par}`]]],
      ["安装，任选一种。", [["venv：建立虚拟环境并安装", `cd ${dir}\npython3 -m venv .venv\n.venv/bin/pip install ".[exec]"`], ["uv：安装为独立命令 p2e-mcp", `cd ${par}\nuv tool install "./p2e-mcp[exec]"`]],
        exec + "Debian / Ubuntu 提示缺少 ensurepip 时，先安装 python3.X-venv（如 sudo apt install python3.10-venv）。"],
      [check, [["", `# venv 安装\n${dir}/.venv/bin/p2e-mcp --version\n# uv 安装（不在 PATH 上时用 "$(uv tool dir --bin)/p2e-mcp"）\np2e-mcp --version`]]],
    ];
  }
  // ---- client tabs, domestic agents first.  Each entry follows the client's official MCP documentation (src). -----
  function mcpClients(dir, route, os) {
    const bin = mcpBin(dir, route, os);
    const srv = (extra) => JSON.stringify({ mcpServers: { p2e: Object.assign({ command: bin, args: [] }, extra || {}) } }, null, 2);
    const json = srv();
    const dsEnv = os === "win"
      ? `$env:ANTHROPIC_BASE_URL="https://api.deepseek.com/anthropic"\n$env:ANTHROPIC_AUTH_TOKEN="<你的 DeepSeek API Key>"\n$env:ANTHROPIC_MODEL="deepseek-flash[1m]"`
      : `export ANTHROPIC_BASE_URL=https://api.deepseek.com/anthropic\nexport ANTHROPIC_AUTH_TOKEN=<你的 DeepSeek API Key>\nexport ANTHROPIC_MODEL=deepseek-flash[1m]`;
    return [
      { id: "workbuddy", g: "gen", name: "WorkBuddy", by: "腾讯", src: "https://cloud.tencent.com/document/product/1831/134525",
        blocks: [["左侧栏「专家·技能·连接器」→「连接器」→ 右上角「自定义连接器」，按引导填入下面的 MCP 配置", json]],
        check: "保存后在连接器列表中确认 p2e 已启用，即可在对话中提出 IES134 问题。" },
      { id: "cherry", g: "gen", name: "Cherry Studio", by: "可选 DeepSeek、通义千问、Kimi、GLM 等模型", src: "https://cherryai.com.cn/docs/zh-cn/advanced-basic/extensions/mcp/",
        blocks: [["设置 → MCP → MCP 服务器 → 添加：类型选 STDIO，命令填下行，参数留空", bin], ["或选择「从 JSON 导入」，粘贴", json],
          ["也可先在本机启动 HTTP 服务，类型选“可流式传输的 HTTP”，地址填 http://127.0.0.1:8765/mcp", `${bin} --transport http --port 8765`]],
        note: "HTTP 方式没有鉴权，只监听本机 127.0.0.1，不要对外开放。",
        check: "在智能体的「编辑 → MCP」中启用 p2e，对话时即可调用。" },
      { id: "tongyi", g: "gen", name: "通义千问", by: "经支持 MCP 的客户端使用", src: "https://help.aliyun.com/zh/model-studio/get-api-key",
        lead: "通义千问负责理解问题并调用工具，MCP 服务由客户端连接。在 Cherry Studio 中选用通义千问模型，再添加 p2e 即可。",
        blocks: [["1. Cherry Studio：设置 → 模型服务 → 阿里云百炼，填入自己的 API Key，添加所需的千问模型", "https://dashscope.aliyuncs.com/compatible-mode/v1"], ["2. 设置 → MCP → MCP 服务器 → 从 JSON 导入，粘贴", json]],
        check: "新建对话，选择通义千问模型并启用 p2e，提问后可看到工具调用记录。" },
      { id: "deepseek", g: "gen", name: "DeepSeek / GLM", by: "经支持 MCP 的客户端使用", src: "https://api-docs.deepseek.com/zh-cn/quick_start/agent_integrations/claude_code",
        lead: "DeepSeek、智谱 GLM 等模型通过支持 MCP 的客户端调用 p2e：在 Cherry Studio 中选用这些模型（见上一页签），或让 Claude Code 改用它们的 Anthropic 兼容接口后添加 p2e。",
        blocks: [["1. Claude Code 改用 DeepSeek（按 DeepSeek 官方接入说明；智谱 GLM 把接口地址换为 https://open.bigmodel.cn/api/anthropic，令牌换为智谱 API Key）", dsEnv],
          ["2. 添加 p2e", `claude mcp add --scope user p2e -- ${bin}`]],
        check: "启动 claude 后输入 /mcp，p2e 显示已连接即可。" },
      { id: "codebuddy", g: "dev", name: "CodeBuddy", by: "腾讯云代码助手", src: "https://www.codebuddy.cn/docs/ide/User-guide/MCP",
        blocks: [["IDE：输入框左下角「+」→「MCP」→「配置 MCP」，在打开的 mcp.json 中加入", srv({ type: "stdio" })],
          ["命令行（CodeBuddy Code）", `codebuddy mcp add --scope user p2e -- ${bin}`]],
        check: "IDE 在「我的 MCP」中查看连接状态；命令行用 codebuddy mcp list，或在会话中输入 /mcp。" },
      { id: "trae", g: "dev", name: "TRAE", by: "字节跳动", src: "https://docs.trae.cn/ide/add-mcp-servers",
        blocks: [["设置 → MCP → 添加 → 手动添加，粘贴后确认", srv({ env: { RUN_MCP_TIMEOUT_MS: "600000" } })]],
        note: "RUN_MCP_TIMEOUT_MS 把单次工具调用的超时设为 10 分钟，计算类工具可能需要数分钟。",
        check: "确认后 p2e 出现在 MCP 列表中，在智能体对话中即可调用。" },
      { id: "lingma", g: "dev", name: "通义灵码", by: "阿里云，现名 Qoder CN", src: "https://help.aliyun.com/zh/lingma/guide-for-using-mcp",
        blocks: [["JetBrains / VS Code 插件：头像 → 个人设置 → MCP 服务 → 右上角「+」→ 手工添加。类型 STDIO，名称填 p2e，命令填下行，参数留空", bin],
          ["独立 IDE：在同一页面选择配置文件添加，粘贴（插件也可用此方式）", json]],
        note: "在智能体模式下使用；插件需 2.5.0 及以上版本。",
        check: "状态图标显示连接成功后，展开即可看到 p2e 的工具列表。" },
      { id: "qwen", g: "dev", name: "Qwen Code", by: "通义千问", src: "https://qwenlm.github.io/qwen-code-docs/zh/users/features/mcp/",
        blocks: [["命令行添加（默认用户级，写入 ~/.qwen/settings.json）", `qwen mcp add p2e ${bin}`], ["或写入 ~/.qwen/settings.json", json]],
        check: "qwen mcp list 查看连接；已在运行的 Qwen Code 重启后，会话中输入 /mcp 查看工具。" },
      { id: "kimi", g: "dev", name: "Kimi Code", by: "月之暗面", src: "https://www.kimi.com/code/docs/kimi-code-cli/customization/mcp.html",
        blocks: [["写入 ~/.kimi-code/mcp.json（也可在会话中输入 /mcp-config 交互添加）", srv({ toolTimeoutMs: 600000 })]],
        note: "toolTimeoutMs 把单次工具调用的超时设为 10 分钟。",
        check: "新开会话后输入 /mcp 查看连接状态（配置修改对新会话生效）。" },
      { id: "claude", g: "dev", name: "Claude Code",
        blocks: [["命令行添加（当前用户可用）", `claude mcp add --scope user p2e -- ${bin}`], ["或写入项目根目录的 .mcp.json", json]],
        check: "在会话中输入 /mcp 查看连接状态与工具列表。" },
      { id: "cursor", g: "dev", name: "Cursor",
        blocks: [["~/.cursor/mcp.json（全局）或项目内 .cursor/mcp.json", json]],
        check: "保存后在 Cursor 设置的 MCP 页面启用 p2e。" },
      { id: "codex", g: "dev", name: "Codex",
        blocks: [["~/.codex/config.toml", `[mcp_servers.p2e]\ncommand = ${JSON.stringify(bin)}\nargs = []\n# 计算类工具单次可能需要数分钟\ntool_timeout_sec = 600`]],
        check: "保存后重启 Codex，新会话即可调用。" },
    ];
  }
  const codeBlock = (txt, label) => `<div class="mcp-code">${label ? `<div class="mcp-code-h">${esc(label)}</div>` : ""}<div class="mcp-code-b"><pre><code>${esc(txt)}</code></pre><button type="button" class="btn sm ghost mcp-copy" data-copy="${esc(txt)}" aria-label="复制">${icon("check", "sm")}<span>复制</span></button></div></div>`;
  const mcpSec = (n, title, lead) => `<div class="sec-head left mcp-sec"><h2>${esc(title)}</h2></div>${lead ? `<p class="sec-lead">${esc(lead)}</p>` : ""}`;
  async function pageMcp(_, g) {
    let os = "posix";
    try { if (localStorage.getItem(MCP_LS.os) === "win") os = "win"; } catch (e) { /* private window */ }
    const dirs = { posix: MCP_DIR_DEFAULT.posix, win: MCP_DIR_DEFAULT.win };
    for (const o of ["posix", "win"]) {
      try { const v = localStorage.getItem(MCP_LS[o]); if (v && v.length <= 200 && MCP_DIR_OK[o].test(v)) dirs[o] = mcpDir(v, o); } catch (e) { /* private window */ }
    }
    view.innerHTML = `
      ${pageHead("MCP 接入", "把平台的方法库、类别基准和工程模型库（IES134）的算例与计算引擎接入你自己的大模型智能体：下载、安装、在智能体中配置，即可直接提问。")}
      ${typeof usageModes === "function" ? usageModes("mcp") : ""}

      ${mcpSec(1, "这是什么")}
      <div class="fade-in mcp-what">
        <p class="mcp-p">p2e-mcp 是 Paper-to-Engineering 的 MCP 服务包，在你的电脑上运行，智能体通过 MCP 协议调用其中的 <span class="mcp-ntools">${MCP_TOOLS.length}</span> 个工具：检索已复现论文的方法，查询 IES134 工况与参考解，计算 IES134 能流，并核验你自己的解。</p>
        <p class="mcp-p">每次返回都带单位、适用性判定、独立核验结论与数据来源，智能体据此判断哪些数字可以直接作为结论。服务包自带全部数据，对数据只读、不联网。</p>
      </div>

      ${mcpSec(2, "下载与安装")}
      <div class="grid mcp-install">
        <div class="card fade-in mcp-dl" id="mcp-dl"><h3>${icon("download")}下载服务包</h3><div class="skel" style="height:90px"></div></div>
        <div class="card fade-in">
          <div class="mcp-bar">
            <div class="dep-os mcp-os" role="tablist" aria-label="操作系统">${MCP_OS.map(([id, name]) => `<button type="button" role="tab" data-os="${id}" class="${id === os ? "on" : ""}">${esc(name)}${id === "win" ? "<small>待测试</small>" : ""}</button>`).join("")}</div>
            <p class="faint mcp-req">需要 Python 3.10 或以上<span id="mcp-py"></span></p>
          </div>
          <label class="mcp-dir"><span>p2e-mcp 文件夹的绝对路径</span><input class="input mono" id="mcp-dir" spellcheck="false" autocomplete="off"></label>
          <ol class="mcp-steps" id="mcp-steps"></ol>
        </div>
      </div>

      ${mcpSec(3, "在智能体中配置", "先选安装方式，再选你使用的智能体；配置中的命令路径按上一步填写的文件夹生成。")}
      <div class="card fade-in pad-0" id="mcp-clients"></div>

      ${mcpSec(4, "验证与示例")}
      <ol class="mcp-verify fade-in">
        <li><b>能否启动</b><p class="mcp-p">在终端运行上方第 3 步的命令，显示版本号即安装成功。</p></li>
        <li><b>是否已连接</b><p class="mcp-p">在智能体的 MCP 列表中看到 p2e 已连接、共 <span class="mcp-ntools">${MCP_TOOLS.length}</span> 个工具，查看位置见各页签末行。</p></li>
        <li><b>试问一句</b><p class="mcp-p">“调用 p2e 的 list_ies134_scenarios，列出工程模型库（IES134）的工况。”返回工况列表即接入完成。</p></li>
      </ol>
      <h3 class="mcp-sub">工具一览</h3>
      <div class="card pad-0 fade-in"><div class="tbl-wrap"><table class="t mcp-tools stk"><thead><tr><th style="width:30%">工具</th><th class="c-kind" style="width:12%">类别</th><th>作用</th></tr></thead>
        <tbody>${MCP_TOOLS.map(([n, k, d]) => `<tr><td><code class="mcp-tn">${esc(n)}</code></td><td class="c-kind faint">${esc(k)}</td><td>${esc(d)}</td></tr>`).join("")}</tbody></table></div></div>
      <p class="faint mcp-note">另有资源 p2e://contract（返回格式与核验规则全文）、p2e://methods/{key}（复现档案）与提示词 solve_flow_problem（按“检索 → 档案 → 计算 → 核验 → 作答”的顺序回答工程问题）。</p>
      <h3 class="mcp-sub">示例</h3>
      <div class="grid g2 mcp-ex">
        <div class="card fade-in">
          <div class="mcp-ex-h">提问</div><p class="mcp-ex-q">${esc(MCP_EX_ASK)}</p>
          <div class="mcp-ex-h">智能体调用</div><code class="mcp-ex-call mono">${esc(MCP_EX_CALL)}</code>
          <div class="mcp-ex-h">智能体回答</div><p class="mcp-p">${esc(MCP_EX_ANSWER)}</p>
          <div class="mcp-ex-h">核验结论的用法</div>
          <ul class="mcp-vl">${MCP_VERDICT.map(([bs, t]) => `<li><span class="mcp-vb">${bs.map(([c, l]) => badge(c, l)).join("")}</span><span>${esc(t)}</span></li>`).join("")}</ul>
        </div>
        <div class="card fade-in mcp-ex-r"><div class="mcp-ex-h">返回结果（节选）</div>${codeBlock(MCP_EX_RESULT)}</div>
      </div>

      ${mcpSec(5, "源码与引用")}
      ${ghCards()}
      ${citeBlock()}`;
    let tab = "workbuddy", route = "venv";
    const bindCopy = (sel) => $$(sel).forEach((b) => (b.dataset.bound = "1") && b.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(b.dataset.copy || ""); toast("已复制"); } catch (err) { toast("复制失败，请手动选中复制", "err"); }
    }));
    const draw = () => {
      const dir = dirs[os];
      $("#mcp-steps").innerHTML = mcpSteps(dir, os).map(([t, blocks, note]) => `<li><p>${esc(t)}</p>${blocks.map(([l, c]) => codeBlock(c, l)).join("")}${note ? `<p class="faint mcp-note">${esc(note)}</p>` : ""}</li>`).join("");
      const cl = mcpClients(dir, route, os), cur = cl.find((c) => c.id === tab) || cl[0];
      const grp = (gid, label) => `<div class="mcp-cg"><span class="mcp-cg-l">${esc(label)}</span><div class="mcp-seg" role="tablist">${cl.filter((c) => c.g === gid).map((c) => `<button type="button" role="tab" data-k="${c.id}" class="${c.id === cur.id ? "on" : ""}">${esc(c.name)}</button>`).join("")}</div></div>`;
      const binNote = route === "uv"
        ? "uv 安装时命令为 p2e-mcp；该目录不在 PATH 上、或智能体找不到命令时，换成 uv tool dir --bin 所示目录下 p2e-mcp 的绝对路径。"
        : `venv 安装时命令为 ${mcpBin(dir, "venv", os)}。`;
      $("#mcp-clients").innerHTML = `<div class="mcp-cl-top">
          <div class="mcp-cg"><span class="mcp-cg-l">安装方式</span><div class="dep-os mcp-route" role="tablist" aria-label="安装方式">${MCP_ROUTES.map(([id, name]) => `<button type="button" role="tab" data-r="${id}" class="${id === route ? "on" : ""}">${esc(name)}</button>`).join("")}</div></div>
          ${grp("gen", "通用工具")}${grp("dev", "编程工具")}
        </div>
        <div class="mcp-cl">
          <div class="mcp-cl-h"><b>${esc(cur.name)}</b>${cur.by ? `<span class="faint">${esc(cur.by)}</span>` : ""}${cur.src ? `<a class="mcp-src" href="${esc(cur.src)}" target="_blank" rel="noopener noreferrer">官方说明${icon("ext", "sm")}</a>` : ""}</div>
          ${cur.lead ? `<p class="mcp-p">${esc(cur.lead)}</p>` : ""}
          <p class="faint mcp-note mcp-bin">${esc(binNote)}</p>
          ${cur.blocks.map(([l, c]) => codeBlock(c, l)).join("")}
          ${cur.note ? `<p class="faint mcp-note">${esc(cur.note)}</p>` : ""}
          <p class="mcp-chk">${icon("check", "sm")}<span>${esc(cur.check)}</span></p>
        </div>`;
      $$("#mcp-clients button[data-k]").forEach((b) => b.addEventListener("click", () => { tab = b.dataset.k; draw(); }));
      $$("#mcp-clients button[data-r]").forEach((b) => b.addEventListener("click", () => { route = b.dataset.r; draw(); }));
      bindCopy("#mcp-steps .mcp-copy, #mcp-clients .mcp-copy");
    };
    const inp = $("#mcp-dir");
    const setOs = (o) => {
      os = o; inp.value = dirs[os]; inp.classList.remove("bad");
      $$(".mcp-os button").forEach((b) => b.classList.toggle("on", b.dataset.os === os));
      try { localStorage.setItem(MCP_LS.os, os); } catch (e) { /* ignore */ }
      draw();
    };
    $$(".mcp-os button").forEach((b) => b.addEventListener("click", () => setOs(b.dataset.os)));
    inp.addEventListener("input", () => {
      const v = inp.value.trim();
      if (v.length > 200 || !MCP_DIR_OK[os].test(v)) { inp.classList.add("bad"); return; }
      inp.classList.remove("bad"); dirs[os] = mcpDir(v, os); draw();
      try { localStorage.setItem(MCP_LS[os], v); } catch (e) { /* ignore */ }
    });
    setOs(os);
    bindCopy(".mcp-ex-r .mcp-copy");
    let bd = null;
    try { bd = await api("/api/mcp/bundle"); } catch (e) { bd = null; }
    if (!live(g)) return;
    const box = $("#mcp-dl");
    if (!bd || !bd.url) {
      box.innerHTML = `<h3>${icon("download")}下载服务包</h3><p class="mcp-p">服务包也可在 GitHub 仓库 Paper-to-Engineering-MCP 的 Releases 获取。</p><a class="btn primary" href="${GH.mcp}/releases" target="_blank" rel="noopener noreferrer">${icon("ext", "sm")}<span>前往 Releases</span></a>`;
      return;
    }
    const rows = [["版本", bd.version], ["构建时间", bd.built ? String(bd.built).slice(0, 16).replace("T", " ") + (/Z$/.test(String(bd.built)) ? " UTC" : "") : null], ["文件数", isNum(bd.files) ? thousands(bd.files) : null],
      ["工具数", isNum(bd.tools) ? String(bd.tools) : null], ["MCP SDK", bd.mcp_sdk]].filter((r) => r[1]);
    box.innerHTML = `<h3>${icon("download")}下载服务包</h3>
      <a class="btn primary mcp-dl-btn" href="${esc(bd.url)}" download="${esc(bd.name || "p2e-mcp.zip")}">${icon("download", "sm")}<span>下载 ${esc(bd.name || "p2e-mcp.zip")}${isNum(bd.bytes) && bd.bytes > 0 ? ` · ${esc(bytes(bd.bytes))}` : ""}</span></a>
      <p class="faint mcp-note" style="margin:10px 0 12px">含服务代码、方法库与复现记录、IES134 算例与参考解、类别基准包与论文方法包。</p>
      ${rows.length ? `<dl class="kv">${rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl>` : ""}
      ${bd.sha256 ? `<div class="mcp-sha"><span class="faint">SHA-256</span><code class="mono">${esc(bd.sha256)}</code></div>` : ""}`;
    if (bd.python && bd.python.replace(/\s/g, "") !== ">=3.10") { const py = $("#mcp-py"); if (py) py.textContent = `（本服务包要求 Python ${bd.python}）`; }
    if (isNum(bd.tools)) $$(".mcp-ntools").forEach((el) => (el.textContent = String(bd.tools)));
  }

  // =========================================================================================
  // 工程问题求解案例：follow-up turns on a solve job, and the replay of a recorded case (#/case/<id>)
  // =========================================================================================
  const IMG_OK = /^[\w][\w./-]*\.(png|jpe?g|svg)$/i;
  function mdWithImgs(src, base) {  // markdown + ![cap](relative.png) served from the solve job's out/ dir
    const imgs = [];
    const s = String(src || "").replace(/!\[([^\]]*)\]\(([^)\s]+)\)/g, (m0, cap, p) => {
      if (!IMG_OK.test(p) || p.includes("..")) return cap;
      imgs.push([cap, p]); return `@@IMG${imgs.length - 1}@@`;
    }).replace(/\]\(([\w][\w./-]*\.(csv|json|md|png|txt))\)/g, (m0, p) => (p.includes("..") ? m0 : `](${location.origin}${base}${p})`));  // files the agent wrote next to the answer
    return md(s).replace(/@@IMG(\d+)@@/g, (m0, k) => { const [cap, p] = imgs[+k]; return `<figure class="md-fig"><img loading="lazy" src="${esc(base + p)}" alt="${esc(cap)}"><figcaption>${esc(cap)}</figcaption></figure>`; });
  }
  const TURN_MODE = { ask: ["追问 / 计算", "msg"], explore: ["生成候选方案", "spark"], review: ["对抗评审", "scale"] };
  const VERD = { refuted: ["未通过", "failed"], weakened: ["有保留通过", "partial"], survives: ["通过", "ok"] };
  function turnsHtml(j) {
    const ts = j.turns || [];
    const base = `/api/solve/${encodeURIComponent(j.id)}/file/`;
    const last = ts.length ? ts[ts.length - 1].n : null;
    return ts.map((t) => {
      const a = t.answer || {}, m = TURN_MODE[t.mode] || TURN_MODE.ask;
      const reviews = t.reviews ? Object.entries(t.reviews).map(([lens, r]) => r ? `<div class="rv"><b>${esc(lens)}</b> ${esc(r.summary_zh || "")}<div class="rv-chips">${arr(r.verdicts).map((v) => { const x = VERD[v.verdict] || [v.verdict, "queued"]; return `<span class="chip ${x[1]}" data-tip="${esc(v.objection_zh || "")}">${esc(v.id)} ${x[0]}</span>`; }).join("")}</div></div>` : "").join("") : "";
      const files = arr(t.files).length ? `<div class="rk-tags" style="margin-top:6px">${t.files.map((f) => pdfChip(f.name, solvePdf(j, `turns/T${t.n}_files/${f.name}`))).join("")}</div>` : "";
      const busy = t.state === "running" || t.state === "queued";
      const again = j.mine && t.n === last && (t.state === "stopped" || t.state === "error") ? `<button class="btn sm" data-turn-retry="${t.n}">${icon("refresh", "sm")}重试本轮</button>` : "";
      return `<div class="turn">${chatUser(`第 ${t.n} 轮 · ${m[0]}`, m[1], `<div class="q-text">${esc(t.user || "")}</div>`, files)}
        ${busy ? chatPhase("算法生成智能体", `第 ${t.n} 轮 · ${t.mode === "review" ? "组织审查" : "检索、计算"}`, t.started ? `已耗时 ${dur(elapsed(t.started))}` : "排队中") : ""}
        ${reviews ? `<div class="ev ev-box"><div class="sub-h">${icon("scale", "sm")}独立审查</div>${reviews}</div>` : ""}
        ${t.state === "done" && arr(a.fulltext_wanted).length ? `<div class="ev ev-box warn"><div class="sub-h">${icon("book", "sm")}请补充以下论文全文<span class="spacer"></span><span class="faint" style="font-weight:500">下载 PDF 后在下方对话框附上</span></div><div class="list">${a.fulltext_wanted.map((x) => `<div class="list-item" style="align-items:flex-start"><span class="ico">${icon("fileText")}</span><span class="grow"><div class="t">${esc(x.title || "")}</div>${refLine(x)}${x.why_zh ? `<div class="s ref">${esc(x.why_zh)}</div>` : ""}</span></div>`).join("")}</div>${bibBtns(base + `turns/T${t.n}/`, "题录文件")}</div>` : ""}
        ${t.state === "done" && (t.answer_md || a.summary_zh) ? `${chatPhase("算法生成智能体", `第 ${t.n} 轮回答`, isNum(t.wall_s) ? `耗时 ${dur(t.wall_s)}` : "")}<div class="ev ev-box ans turn-ans"><div class="md">${t.answer_md ? mdWithImgs(t.answer_md, base + `turns/T${t.n}/`) : esc(a.summary_zh)}</div></div>`
          : t.state === "error" ? `<div class="ev ev-box err-box"><div class="sub-h">${icon("alert", "sm")}本轮出错</div><p>${esc(t.error || "")}</p>${again}</div>`
          : t.state === "stopped" ? `<div class="ev ev-box stop-box"><div class="sub-h">${icon("pause", "sm")}本轮已停止</div>${again ? `<p>可以重试本轮，或在下方修改后重新提问。</p>${again}` : ""}</div>`
          : chatTyping(`智能体正在${t.mode === "review" ? "组织审查" : "检索、计算"}…`)}</div>`;
    }).join("");
  }
  // the follow-up composer, pinned at the bottom in the replay bar's place.  Built once per page; every poll only updates
  // its state (send / stop / disabled), so a draft, the chosen files and the focus survive re-renders.
  function askDock(j) {
    const running = SOLVE_RUN.includes(j.state) && j.alive !== false;
    let dk = $("#chat-dock");
    if (!j.mine) {
      if (!dk) { view.insertAdjacentHTML("beforeend", `<div class="case-bar card chat-dock ro" id="chat-dock"></div>`); dk = $("#chat-dock"); }
      dk.innerHTML = `${icon("info", "sm")}<span class="faint">${running ? "智能体正在处理该问题。" : ""}只有提出该问题的访客可以继续追问；可在工作台提出自己的问题。</span><span class="spacer"></span><a class="btn sm primary" href="#/">${icon("plus", "sm")}新对话</a>`;
    } else if (!dk || !$("#ask-form", dk)) {
      if (dk) dk.remove();
      view.insertAdjacentHTML("beforeend", `<form class="case-bar card chat-dock" id="chat-dock"><div id="ask-form" class="ask-in">
        <textarea id="ask-text" rows="1" maxlength="12000"></textarea>
        <div class="ask-bar"><label class="cbtn icon-only" data-tip="附上论文 PDF 或数据">${icon("clip")}<input type="file" id="ask-files" multiple hidden></label><span id="ask-fn" class="faint ask-fn"></span><span class="spacer"></span>
          <select id="ask-mode" class="cbtn" aria-label="追问类型">${Object.entries(TURN_MODE).map(([k, v]) => `<option value="${k}">${v[0]}</option>`).join("")}</select>
          <select id="ask-parse" class="cbtn" aria-label="PDF 解析方式" data-tip="本轮附上的 PDF 如何转为文本">${[["server", "PDF 解析：服务器"], ["api", "PDF 解析：我的 MinerU Key"]].map(([k, t]) => `<option value="${k}" ${j.mineru_key_hint && k === "api" ? "selected" : ""}>${t}</option>`).join("")}</select>
          <input id="ask-mkey" class="cbtn" type="password" autocomplete="off" placeholder="MinerU API Key" ${j.mineru_key_hint ? "" : "hidden"}>
          <button class="send-btn" type="submit" id="ask-send" aria-label="发送"></button></div></div></form>`);
      dk = $("#chat-dock");
      wireAsk(j.id);
    }
    if (j.mine) {
      const ta = $("#ask-text"), btn = $("#ask-send"), canAsk = !!j.solution && !running;
      const why = running ? "智能体正在处理，可随时停止" : j.state === "waiting_fulltext" ? "请先在上方上传所需论文全文，或选择跳过" : !j.solution ? "首轮回答完成后可继续追问" : window.innerWidth < 640 ? "继续追问，或要求按推荐方法计算" : "继续追问，例如：“采用推荐方法计算我的系统”“负荷增至 1.5 倍时能否收敛”“给出 10 个以上改进方案并进行对抗评审”";
      ta.placeholder = why;
      ta.disabled = !j.solution && !running;
      $$("#ask-mode, #ask-parse, #ask-files", dk).forEach((x) => { x.disabled = !canAsk; });
      dk.dataset.state = running ? "running" : canAsk ? "ready" : "off";
      btn.classList.toggle("is-stop", running);
      btn.type = running ? "button" : "submit";
      btn.disabled = !running && !canAsk;
      btn.innerHTML = icon(running ? "stop" : "up");
      btn.setAttribute("aria-label", running ? "停止" : "发送");
      btn.setAttribute("data-tip", running ? "停止当前任务（已完成的步骤保留，可继续）" : "发送（Enter；Shift + Enter 换行）");
      dk._sid = j.id;
    }
    const wrapEl = $(".case-wrap");
    if (wrapEl && dk) wrapEl.style.setProperty("--cb-h", dk.offsetHeight + "px");
  }
  function wireAsk(sid) {
    const f = $("#chat-dock"), fi = $("#ask-files"), ta = $("#ask-text");
    fi.addEventListener("change", () => { $("#ask-fn").textContent = Array.from(fi.files).map((x) => x.name).join("、"); });
    const ps = $("#ask-parse"), mk = $("#ask-mkey");
    try { const k = localStorage.getItem(MINERU_LS); if (k && mk) mk.value = k; } catch (e) { /* ignore */ }
    if (ps) ps.addEventListener("change", () => { mk.hidden = ps.value !== "api"; if (!mk.hidden) mk.focus(); });
    const grow = () => { ta.style.height = "auto"; ta.style.height = Math.min(200, ta.scrollHeight) + "px"; const w = $(".case-wrap"); if (w) w.style.setProperty("--cb-h", f.offsetHeight + "px"); };
    ta.addEventListener("input", grow);
    ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing && f.dataset.state === "ready") { e.preventDefault(); f.requestSubmit ? f.requestSubmit() : f.dispatchEvent(new Event("submit", { cancelable: true })); } });
    $("#ask-send").addEventListener("click", (e) => { if (f.dataset.state === "running") { e.preventDefault(); stopJob(`/api/solve/${encodeURIComponent(sid)}/stop`, $("#ask-send")); } });
    f.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (f.dataset.state !== "ready") return;
      const msg = ta.value.trim(); if (msg.length < 2 && !fi.files.length) { toast("请输入至少 2 个字的追问内容，或附上文件", "err"); ta.focus(); return; }
      const pdfs = Array.from(fi.files).some((x) => /\.pdf$/i.test(x.name));
      if (ps && ps.value === "api" && pdfs && !mk.value.trim()) { toast("请填入你的 MinerU API Key，或改回服务器解析", "err"); mk.focus(); return; }
      const fd = new FormData(); fd.append("message", msg); fd.append("mode", $("#ask-mode").value);
      if (ps && ps.value === "api" && mk.value.trim()) fd.append("mineru_key", mk.value.trim());
      Array.from(fi.files).forEach((x) => fd.append("files", x, x.name));
      f.dataset.state = "off"; $("#ask-send").disabled = true;
      try { await upload(`/api/solve/${encodeURIComponent(sid)}/ask`, fd, () => {}); ta.value = ""; fi.value = ""; $("#ask-fn").textContent = ""; grow(); toast("已发送，智能体开始处理"); loadHistory(true); setTimeout(route, 400); }
      catch (err) { toast(err.message, "err"); f.dataset.state = "ready"; $("#ask-send").disabled = false; }
    });
  }
  // ---- case replay ------------------------------------------------------------------------
  // 工程检索路径 (where the methods come from); not the 复现信息层级 A/B/C of a reproduction
  const PATHS = { 1: ["本地文献检索", "只检索已复现方法库与本地文献库", "db", "Local literature"], 2: ["本地＋联网检索", "本地检索后联网定位文献，补充全文后复现与仿真", "book", "Local + web search"], 3: ["多文献综合方案", "综合多篇文献的方法形成候选方案，经评审与仿真比较", "spark", "Multi-paper synthesis"], 4: ["检索、计算与校验", "检索方法，生成代码，计算目标系统并做四级评价", "shield", "Search, computation and verification"] };
  const ACT = { search_lib: ["检索方法库", "db"], read: ["阅读", "fileText"], list: ["浏览目录", "layers"], write: ["写出结果", "check"], run: ["运行代码", "play"], web_search: ["联网搜索", "search"], open_page: ["打开网页", "link"] };
  const fmtMin = (s) => (!isNum(s) ? "—" : s < 90 ? `${Math.round(s)} 秒` : s < 5400 ? `${Math.round(s / 60)} 分钟` : `${(s / 3600).toFixed(1)} 小时`);
  const CASE_NET = [["electric", "电网"], ["gas", "气网"], ["heat", "热网 / 冷网"], ["mef", "多能流耦合"]];
  const CASE_NET_OF = {
    case_microgrid_powerflow_kimi: "electric", case_gas_dynamic_kimi: "gas", case_heat_powerflow_kimi: "heat", case_ies_powerflow_kimi: "mef",
    case_islanded_microgrid_droop_kimi: "electric", case_lv_four_wire_ds: "electric",
    case_gas_net_dynamic_kimi: "gas", case_h2_gas: "gas", case_gas_compressor: "gas",
    case_heat_ring_kimi: "heat", case_heat_net_flow_reversal_kimi: "heat",
    case_cooling_net_kimi: "mef", case_heat_state_estimation_ds: "mef", case_pem_hydrogen_gas_kimi: "mef", case_mef_gnn_transfer_kimi: "mef", case_dyn_mef: "mef",
  };
  const caseNet = (c) => CASE_NET_OF[c.id] || "mef";
  const CASE_SHOW_PER_NET = 2;
  function orderCases(cs) {  // the first case of every research object, then the second ones; within an object as listed in featured.json
    const rank = (c) => CASE_NET.findIndex(([k]) => k === caseNet(c)), seen = {};
    return cs.map((c) => [c, seen[caseNet(c)] = (seen[caseNet(c)] || 0) + 1]).sort((a, b) => a[1] - b[1] || rank(a[0]) - rank(b[0])).map((x) => x[0]);
  }
  // 仿真验证 (cases/engineering_sims): status, system, method vs baseline, metrics, checks, figures, conclusion
  const SIM_ST = { pass: ["仿真通过", "ok"], partial: ["部分通过", "partial"], fail: ["未通过", "failed"] };
  const simNum = (x) => (isNum(x) ? num(x, { p: 6 }) : String(x ?? ""));
  const simVal = (v) => (Array.isArray(v) ? v.map(simNum).join(" / ") : simNum(v));
  function caseSimSection(c) {
    const s = c && c.sim, st = s && SIM_ST[s.status];
    if (!st) return "";
    const figs = arr(s.figures).filter((f) => f && f.url);
    const rt = isNum(s.runtime_s) ? `<span class="faint sim-rt" data-tip="本机单次运行耗时">${icon("clock", "sm")}运行约 ${s.runtime_s < 1 ? "1" : Math.round(s.runtime_s)} s</span>` : "";
    const row = (k, v) => (v ? `<dt>${k}</dt><dd>${esc(v)}</dd>` : "");
    return `<section class="case-sim card fade-in" id="case-sim">
      <div class="section-title"><h2>仿真验证</h2>${badge(st[1], st[0])}<span class="spacer"></span>${rt}${pkgBtn(c.package, "下载仿真代码与数据", "资料包 sim/ 目录：仿真代码 sim.py、结果 results.json、结果图、依赖与说明，可在本地重跑")}</div>
      ${s.title ? `<p class="sim-lead">${esc(s.title)}</p>` : ""}
      <dl class="kv sim-kv">${row("系统", s.system)}${row("方法", s.method)}${row("对照", s.baseline)}</dl>
      ${arr(s.assumptions).length ? `<details class="sim-assume"><summary>主要假设（${s.assumptions.length} 条）</summary><ul class="tight">${s.assumptions.map((a) => `<li>${esc(a)}</li>`).join("")}</ul></details>` : ""}
      <div class="sim-grid">
        ${arr(s.metrics).length ? `<div class="sim-block"><div class="sub-h">${icon("chart", "sm")}关键指标</div><div class="table-wrap"><table class="sim-metrics stk"><thead><tr><th>指标</th><th class="num">数值</th><th>说明</th></tr></thead><tbody>${s.metrics.map((m) => `<tr><td>${esc(m.name)}${m.note ? `<div class="faint sim-note">${esc(m.note)}</div>` : ""}</td><td class="num">${esc(simVal(m.value))}${m.unit ? ` <span class="faint">${esc(m.unit)}</span>` : ""}</td><td class="faint">${esc(m.note || "")}</td></tr>`).join("")}</tbody></table></div></div>` : ""}
        ${arr(s.checks).length ? `<div class="sim-block"><div class="sub-h">${icon("check", "sm")}检验项 <span class="faint">${s.checks.filter((x) => x.ok).length} / ${s.checks.length} 项满足</span></div><ul class="sim-checks">${s.checks.map((x) => `<li class="${x.ok ? "ok" : "no"}"><span class="st">${icon(x.ok ? "check" : "x", "sm")}</span><div><b>${esc(x.name)}</b>${x.detail ? `<div class="faint">${esc(x.detail)}</div>` : ""}</div></li>`).join("")}</ul></div>` : ""}
      </div>
      ${figs.length ? `<div class="gallery sim-gallery">${figs.map((f, i) => { const cap = f.caption || `仿真结果图 ${i + 1}`; return `<figure class="fig" style="margin:0" data-i="${i}" data-src="${esc(f.url)}" data-cap="${esc(cap)}"><img loading="lazy" src="${esc(f.url)}" alt="${esc(cap)}"><figcaption class="cap"><span>${esc(cap)}</span></figcaption></figure>`; }).join("")}</div>` : ""}
      ${s.conclusion ? `<div class="sim-concl"><div class="sub-h">${icon("spark", "sm")}结论</div><p>${esc(s.conclusion)}</p></div>` : ""}
    </section>`;
  }
  function caseCard(c) {
    const p = PATHS[c.path] || ["", "", "spark"], k = c.counts || {};
    const net = (CASE_NET.find(([kk]) => kk === caseNet(c)) || ["", ""])[1];
    return `<a class="case-card card fade-in" href="#/case/${encodeURIComponent(c.id)}">
      <div class="cc-top"><span class="cc-meta"><span>${esc(net)}</span>${net && p[0] ? " · " : ""}<span data-tip="工程检索路径：${esc(p[1])}">${esc(p[0])}</span></span>${c.sim && c.sim.status === "pass" ? `<span class="badge v-ok sim-tag" data-tip="本案例的方法已用独立编写的仿真代码验证">已仿真验证</span>` : c.evaluation && c.evaluation.pass ? `<span class="badge v-ok sim-tag" data-tip="合规校验智能体独立复算后，四级评价通过">四级评价通过</span>` : ""}</div>
      <h3>${esc(c.title)}</h3><p class="cc-q">${esc(c.tagline || c.problem || "")}</p>
      ${arr(c.highlights).length ? `<ul class="cc-hl">${c.highlights.slice(0, 3).map((h) => `<li>${esc(h)}</li>`).join("")}</ul>` : ""}
      <div class="cc-foot"><span class="cc-go">${icon("play", "sm")}查看求解过程</span><span class="spacer"></span><span class="faint" data-tip="智能体计算耗时；回放时压缩了思考与检索等待">耗时 ${fmtMin(c.real_s)}</span></div></a>`;
  }
  async function loadSolveCases(g) {
    const el = $("#solve-cases"); if (!el) return;
    let cs;
    try { cs = await api("/api/cases"); } catch (e) { el.closest("section").hidden = true; return; }
    if (!live(g)) return;
    if (!cs.length) { el.closest("section").hidden = true; return; }
    cs = orderCases(cs);
    // 小老师 11-27：每类只列 4–8 个典型案例。工作台按研究对象各取 2 个（国产模型案例优先），共 8 个；其余案例仍可由链接直接打开
    const perNet = {};
    cs = cs.filter((c) => { const k = caseNet(c); perNet[k] = (perNet[k] || 0) + 1; return perNet[k] <= CASE_SHOW_PER_NET; });
    const PER_CASE = 4;  // one 2 x 2 page
    const draw = (page, scroll) => {
      state.casePage = page;
      const items = pageSlice(cs, page, PER_CASE);
      el.innerHTML = `<div class="case-grid n4">${items.map(caseCard).join("")}</div>${cs.length > PER_CASE ? pager("solvecases", cs.length, page, PER_CASE, (n) => `共 ${n} 个案例`) : ""}`;
      wirePager(el, "solvecases", (p) => draw(p, true));
      if (scroll) el.closest("section").scrollIntoView({ behavior: "smooth", block: "start" });
    };
    draw(state.casePage || 1, false);
  }
  function evDelay(e) {
    switch (e.kind) {
      case "user": return 1300; case "phase": return 650; case "say": return Math.min(1900, 650 + (e.text || "").length * 12);
      case "web_search": return 1000; case "open_page": return 500; case "ranking": return 1500; case "answer": return 2200; case "figure": return 1500;
      case "card": return 1200; case "upload_req": return 1500; case "upload": return 1200; case "review": return 1600; case "review_ext": return 1800;
      case "list": case "write": return 220; default: return EV7[e.kind] ? 1700 : 380;
    }
  }
  function evLine(e, base) {
    const ag = e.agent ? `<span class="ev-ag">${icon((AGENT7[String(e.agent).split("（")[0]] || ["bot"])[0], "sm")}${esc(e.agent)}</span>` : "";
    switch (e.kind) {
      case "user": return chatUser(e.turn ? `第 ${e.turn} 轮追问 · 用户` : "工程问题", e.turn ? (TURN_MODE[e.mode] || TURN_MODE.ask)[1] : "msg", e.points ? pointsHtml(e.points, e.text) : askHtml(e.text),
        arr(e.files).length ? `<div class="rk-tags" style="margin-top:6px">${e.files.map((f) => pdfChip(f, (e.pdf || {})[f])).join("")}</div>` : "", ` data-i="${e.i}"`);
      case "phase": return `<div class="ev ev-phase" data-i="${e.i}">${stageOf(e.agent) ? `<span class="ev-st">${stageOf(e.agent)}</span>` : ""}${ag}<b>${esc(e.text)}</b>${e.real_s >= 1 ? `<span class="faint">耗时 ${fmtMin(e.real_s)}</span>` : ""}</div>`;
      case "say": { const ms = []; const t = esc(pullMath(String(e.text || ""), (h) => { ms.push(h); return `\u0001${ms.length - 1}\u0001`; })); return `<div class="ev ev-say" data-i="${e.i}">${t.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>").replace(/`([^`\n]+)`/g, "<code>$1</code>").replace(/\u0001(\d+)\u0001/g, (_, i) => ms[+i] || "")}</div>`; }
      case "think": return "";
      case "web_search": return `<div class="ev ev-act clickable" data-i="${e.i}">${icon("search", "sm")}<span class="ev-k">联网搜索</span><span class="ev-q">${arr(e.queries).slice(0, 2).map(esc).join(" · ")}${arr(e.queries).length > 2 ? ` 等 ${e.queries.length} 条` : ""}</span><span class="faint">${arr(e.results).length ? `${e.results.length} 条结果` : ""}</span></div>`;
      case "card": return `<div class="ev ev-box" data-i="${e.i}"><div class="sub-h">${icon("target", "sm")}问题卡</div><b>${esc((e.data || {}).title_zh || "")}</b>${arr((e.data || {}).difficulties_zh).length ? `<ul class="tight">${e.data.difficulties_zh.slice(0, 4).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}</div>`;
      case "ranking": return `<div class="ev ev-box clickable" data-i="${e.i}"><div class="sub-h">${icon(e.source === "online" ? "search" : "db", "sm")}${e.source === "online" ? "联网检索到的候选论文" : "本地方法库候选"}${e.coverage ? ` · ${esc({ solved: "本地库可解决", partial: "本地库部分解决", not_found: "本地库未找到对口方法" }[e.coverage] || e.coverage)}` : ""}</div><ol class="tight ev-rank">${arr(e.items).slice(0, 5).map((x) => `<li>${esc(x.title || x.key || "")}${isNum(x.fit) ? ` <span class="faint num">${x.fit}</span>` : ""}</li>`).join("")}</ol>${arr(e.items).length > 5 ? `<div class="faint" style="font-size:12px">共 ${e.items.length} 篇，点击查看全部${e.bib ? "（附 BibTeX）" : ""}</div>` : ""}</div>`;
      case "upload_req": return `<div class="ev ev-box warn clickable" data-i="${e.i}"><div class="sub-h">${icon("book", "sm")}请补充以下 ${arr(e.items).length} 篇论文的全文 PDF</div><ol class="tight">${arr(e.items).slice(0, 6).map((x) => `<li>${esc(x.title || x.doi || "")}</li>`).join("")}</ol></div>`;
      case "upload": return `<div class="bubble-row me ev" data-i="${e.i}"><div class="bubble"><div class="turn-tag">${icon("cloud", "sm")}用户上传全文</div>${arr(e.items).map((x) => pdfChip(x.title || x.id, x.pdf)).join(" ")}</div></div>`;
      case "answer": return `<div class="ev ev-box ans clickable" data-i="${e.i}"><div class="sub-h">${icon("spark", "sm")}${e.turn ? `第 ${e.turn} 轮回答` : "解决方案"}${e.answer_type ? ` · ${esc(ANSWER[e.answer_type] || e.answer_type)}` : ""}</div><p>${esc(e.summary_zh || "")}</p>
        ${arr(e.ranking).length ? `<ol class="tight ev-rank">${e.ranking.slice(0, 3).map((x) => `<li>${esc(x.title || x.ref || "")}</li>`).join("")}</ol>` : ""}
        ${arr(e.candidates).length ? `<div class="rk-tags">${e.candidates.slice(0, 14).map((c) => `<span class="chip" data-tip="${esc(c.idea_zh || "")}">${esc(c.id)} ${esc(c.name_zh || "")}</span>`).join("")}</div>` : ""}
        ${e.selected && e.selected.id ? `<p><b>选定方案：</b>${esc(e.selected.id)} — ${esc(e.selected.why_zh || "")}</p>` : ""}
        ${arr(e.results).length ? `<div class="table-wrap"><table><tbody>${e.results.slice(0, 6).map((r) => `<tr><td>${esc(r.name_zh || "")}</td><td class="num">${esc(isNum(r.value) ? num(r.value) : r.value)} ${esc(r.unit === "1" ? "" : r.unit || "")}</td></tr>`).join("")}</tbody></table></div>` : ""}
        <div class="faint" style="font-size:12px">点击查看完整回答</div></div>`;
      case "figure": return `<figure class="ev ev-fig clickable" data-i="${e.i}"><img loading="lazy" src="${esc(base + e.file)}" alt=""><figcaption>${esc(e.caption_zh || "")}</figcaption></figure>`;
      case "review": return `<div class="ev ev-box clickable" data-i="${e.i}"><div class="sub-h">${icon("scale", "sm")}${esc(e.agent)}</div><p>${esc(e.summary_zh || "")}</p><div class="rk-tags">${arr(e.verdicts).map((v) => { const x = VERD[v.verdict] || [v.verdict, "queued"]; return `<span class="chip ${x[1]}" data-tip="${esc(v.objection_zh || "")}">${esc(v.id)} ${x[0]}</span>`; }).join("")}</div></div>`;
      case "repro": return `<div class="ev ev-box clickable" data-i="${e.i}"><div class="sub-h">${icon("play", "sm")}提交正式复现：${esc(e.name || "")}</div><p class="faint" style="margin:4px 0 0">进入与批量复现相同的盲复现流水线（读论文定隐藏目标 → 盲复现 → 对照数值 → IES134 与类别基准比较），完成后计入论文库。</p></div>`;
      case "review_ext": return `<div class="ev ev-box clickable" data-i="${e.i}"><div class="sub-h">${icon("scale", "sm")}${esc(e.agent)}<span class="chip accent" style="margin-left:6px">跨模型审查</span></div><p class="clamp3">${esc((e.text || "").replace(/[#*`]/g, "").slice(0, 260))}</p></div>`;
      default: { if (EV7[e.kind]) return evBox(e); const a = ACT[e.kind] || ["操作", "bot"]; const what = e.kind === "read" || e.kind === "write" ? arr(e.files).slice(0, 3).join("、") || (e.code || "").split("\n")[0].slice(0, 80) : (e.code || "").split("\n")[0].slice(0, 90);
        return `<div class="ev ev-act clickable ${e.ok === false ? "bad" : ""}" data-i="${e.i}">${icon(a[1], "sm")}<span class="ev-k">${a[0]}</span><span class="ev-q mono">${esc(what)}</span>${e.ok === false ? '<span class="faint">失败，已改用其他方式</span>' : ""}</div>`; }
    }
  }
  function evDetail(e, c, base) {
    const head = (t, ic) => `<div class="ws-h">${icon(ic, "sm")}${t}${e.agent ? `<span class="faint"> · ${esc(e.agent)}</span>` : ""}</div>`;
    switch (e.kind) {
      case "web_search": return head("联网搜索", "search") + `<div class="ws-q">${arr(e.queries).map((q) => `<div>${icon("search", "sm")}${esc(q)}</div>`).join("")}</div><div class="ws-res">${arr(e.results).map((r) => `<div class="ws-r"><b>${esc(String(r.title || "").replace(/<[^>]*>/g, "").trim() || r.domain || "（无标题）")}</b><span class="faint">${esc(r.domain || "")}</span></div>`).join("") || '<p class="faint">（结果摘要未记录）</p>'}</div><p class="faint" style="font-size:12px">本案例调用的模型：${esc(engineLabel(c.engine))}</p>`;
      case "open_page": return head("打开网页", "link") + `<p class="mono" style="word-break:break-all">${esc(e.url || "")}</p>`;
      case "ranking": return head(e.source === "online" ? "联网候选论文" : "本地方法库候选", e.source === "online" ? "search" : "db") + `<ol class="ws-rank">${arr(e.items).map((x) => `<li><b>${esc(stripTags(x.title || x.key || ""))}</b>${isNum(x.fit) ? ` <span class="num faint">匹配度 ${x.fit}</span>` : ""}${x.year ? ` <span class="faint">${esc(stripTags(x.venue || ""))} ${esc(x.year)}</span>` : ""}${x.why_zh ? `<div class="faint">${esc(x.why_zh)}</div>` : ""}</li>`).join("")}</ol>${e.bib ? `<p><a class="btn sm" href="/api/solve/${encodeURIComponent(c.job)}/file/online.bib" target="_blank">${icon("fileText", "sm")}BibTeX</a></p>` : ""}`;
      case "upload_req": return head("所需论文全文", "book") + `<ol class="ws-rank">${arr(e.items).map((x) => `<li><b>${esc(stripTags(x.title || ""))}</b>${refLine(x)}${x.why_zh ? `<div class="faint">${esc(x.why_zh)}</div>` : ""}</li>`).join("")}</ol>${e.bib ? bibBtns(base + (e.bib_dir || ""), "题录文件") : ""}`;
      case "answer": return head(e.turn ? `第 ${e.turn} 轮回答` : "解决方案", "spark") + `<div class="md ws-md" data-md="${esc(e.md || "")}"><p class="faint">加载中…</p></div>`;
      case "figure": return head("计算结果图", "chart") + `<figure class="md-fig"><img src="${esc(base + e.file)}" alt=""><figcaption>${esc(e.caption_zh || "")}</figcaption></figure>`;
      case "review": return head(e.agent, "scale") + `<p>${esc(e.summary_zh || "")}</p>${arr(e.verdicts).map((v) => { const x = VERD[v.verdict] || [v.verdict, "queued"]; return `<div class="ws-r">${badge(x[1], esc(v.id) + " " + x[0])} ${esc(v.objection_zh || "")}</div>`; }).join("")}`;
      case "repro": return head("正式复现任务", "play") + `<p>${esc(e.name || "")}</p><p><a class="btn sm" href="#/paper/${encodeURIComponent(e.key || "")}">查看复现结果</a> <a class="btn sm ghost" href="#/jobs/${encodeURIComponent(e.job || "")}">查看任务进度</a></p>`;
      case "review_ext": return head(e.agent + " · 跨模型审查", "scale") + `<div class="md">${md(e.text || "")}</div>`;
      case "user": return head(e.turn ? `第 ${e.turn} 轮追问` : "工程问题", "msg") + (e.points ? pointsHtml(e.points, e.text) : askHtml(e.text));
      case "card": { const o = e.data || {}, ob = o.objective || {}; const row = (k, v) => (v && v.length ? `<dt>${k}</dt><dd>${esc(Array.isArray(v) ? v.join("；") : v)}</dd>` : "");
        return head("问题卡", "target") + `<p><b>${esc(o.title_zh || "")}</b></p><dl class="kv">${row("研究对象", ob.object_zh)}${row("问题难点", arr(o.difficulties_zh))}${row("必须满足", arr(o.must_have_zh || o.requirements_zh))}${row("输出结果", arr(ob.outputs_zh || o.outputs_zh))}${row("检索词", arr(o.keywords_en).join(", "))}</dl><details class="q-raw"><summary>完整记录</summary><pre class="ws-code">${esc(JSON.stringify(o, null, 1))}</pre></details>`; }
      default: { if (EV7[e.kind]) return evFull(e, head); const a = ACT[e.kind] || ["操作", "bot"]; return head(a[0], a[1]) + (arr(e.files).length ? `<div class="rk-tags" style="margin-bottom:8px">${e.files.map((f) => `<span class="chip outline mono">${esc(f)}</span>`).join("")}</div>` : "") + (e.code ? `<pre class="ws-code">${esc(e.code)}</pre>` : "") + (e.out ? `<div class="sub-h" style="margin-top:8px">输出</div><pre class="ws-code out">${esc(e.out)}</pre>` : ""); }
    }
  }
  // engineering question in three points (研究对象 / 计算需求 / 研究目标), the recorded wording kept under 原始提问
  // a question written as "研究对象：…" lines reads as a labelled list
  const askHtml = (text) => {
    const ls = String(text || "").split("\n").map((x) => x.trim()).filter(Boolean), m = ls.map((x) => /^([\u4e00-\u9fa5]{2,6})：(.+)$/.exec(x));
    return ls.length > 1 && m.every(Boolean) ? `<ul class="q-points">${m.map((x) => `<li><b>${x[1]}</b>${esc(x[2])}</li>`).join("")}</ul>` : `<div>${esc(text || "")}</div>`;
  };
  function pointsHtml(pt, raw) {
    const row = (k, t) => (pt[k] ? `<li><b>${t}</b>${esc(pt[k])}</li>` : "");
    return `<ul class="q-points">${row("object", "研究对象")}${row("scene", "计算需求")}${row("goal", "研究目标")}</ul>${raw ? `<details class="q-raw"><summary>原始提问</summary><div>${esc(raw)}</div></details>` : ""}`;
  }
  // a file the user handed in; PDFs open in the browser's viewer for every visitor
  const pdfChip = (name, url) => url
    ? `<a class="chip outline pdf-link" href="${esc(url)}" target="_blank" rel="noopener" data-tip="点击在新标签页预览 PDF">${icon("fileText", "sm")}${esc(name)}${icon("ext", "sm")}</a>`
    : `<span class="chip outline">${icon("fileText", "sm")}${esc(name)}</span>`;
  // the model a case invoked, e.g. "Codex（GPT-6.1 Sol）": the platform's retrieval is not credited to the model's own web search
  const engineLabel = (e) => String(e || "").replace(/\s*(原生|内置)联网检索\s*/g, "").trim();
  async function pageCase(id, g) {
    view.innerHTML = `<div class="card"><div class="skel" style="height:120px"></div></div>`;
    let c;
    try { c = await api(`/api/cases/${encodeURIComponent(id)}`); learnMath(c); } catch (e) { if (live(g)) view.innerHTML = e.status === 404 ? empty("search", "未找到该案例", `<a href="#/">${UI.backHome}</a>`) : errorBox(e); return; }
    if (!live(g)) return;
    const evs = (c.events || []).filter((e) => e.kind !== "think" && e.kind !== "list");  // directory listings are noise in a replay
    const pdfs = new Set(c.pdfs || []), pdfUrl = (rel) => (pdfs.has(rel) ? `/api/solve/${encodeURIComponent(c.job)}/upload/${rel.split("/").map(encodeURIComponent).join("/")}` : null);
    evs.forEach((e) => {
      if (e.agent) e.agent = agentZh(e.agent, e.kind === "card" ? "analyze" : "");
      if (e.kind === "user" && arr(e.files).length) e.pdf = Object.fromEntries(e.files.map((f) => [f, pdfUrl(`turns/T${e.turn}_files/${f}`) || (e.turn ? null : pdfUrl(`raw/${f}`))]));
      if (e.kind === "upload") arr(e.items).forEach((x) => { x.pdf = pdfUrl(`supplied/${x.id}.pdf`) || pdfUrl(`fulltext_pdf/${x.id}.pdf`); });
    });
    const q0 = evs.find((e) => e.kind === "user" && !e.turn);
    if (q0 && c.problem_points) q0.points = c.problem_points;  // the question in three points; the recorded wording one click away
    const base = `/api/solve/${encodeURIComponent(c.job)}/file/`;
    const p = PATHS[c.path] || ["", "", "spark"], k = c.counts || {};
    const THINK = 2400;  // a visible "thinking" pause before each major step (scaled by the playback speed)
    const total = evs.reduce((s, e) => s + evDelay(e) + (e.kind === "phase" ? THINK : 0), 0);
    view.innerHTML = `<div class="crumbs"><a href="#/">工作台</a>${icon("chevR")}<span>工程问题求解案例</span></div>
      <div class="case-head card fade-in"><div class="cc-top"><span class="path-tag p${esc(c.path)}">${icon(p[2], "sm")}${esc(p[0])}</span><span class="spacer"></span><span class="chip" data-tip="本案例调用的模型">${icon("cpu", "sm")}${esc(engineLabel(c.engine))}</span>${pkgBtn(c.package, "下载案例资料", PKG_TIP_CASE)}</div>
        <h1>${esc(c.title)}</h1>
        <div class="cc-stats">${[["search", "联网检索式", k.queries, "条"], ["db", "方法库检索", k.search_lib, "次"], ["book", "阅读全文", k.papers_read, "篇"], ["play", "运行代码", k.run, "次"], ["msg", "追问", c.turns, "轮"]].filter((x) => x[2]).map((x) => `<span>${icon(x[0], "sm")}${x[1]} ${x[2]} ${x[3]}</span>`).join("")}<span class="spacer"></span><span class="faint" data-tip="默认速度回放，压缩了思考与检索等待，流程完整保留">耗时 ${fmtMin(c.real_s)} · 回放约 ${fmtMin(total / 1000 / (evs.length > 250 ? 4 : 2))}</span></div>
        ${[c.note, c.relabelled && "本回放录制时间较早，智能体名称按职责对应到现行的七个智能体，计算过程与结果未改动。"].filter(Boolean).map((t) => `<p class="faint" style="font-size:12px;margin:8px 0 0">${icon("info", "sm")} ${esc(t)}</p>`).join("")}</div>
      ${stageStrip("case-stg card")}
      <div class="case-wrap"><div class="case-conv" id="case-conv"></div>
        <aside class="case-ws card"><div class="ws-tabs"><span class="on">当前操作</span><span class="faint" id="ws-agent"></span><span class="spacer"></span><button type="button" class="btn sm ghost" id="ws-zoom" data-tip="放大查看当前操作">${icon("search", "sm")}放大</button></div><div id="ws-body" class="ws-body"><p class="faint">点击左侧任一步骤查看详情</p></div></aside></div>
      ${caseSimSection(c)}
      <div class="case-bar card"><button class="btn sm primary" id="cb-play">${icon("pause", "sm")}</button><input type="range" id="cb-pos" min="0" max="${evs.length}" value="0"><span class="num faint" id="cb-n">0 / ${evs.length}</span>
        <button class="btn sm" id="cb-follow" hidden>${icon("chevD", "sm")}回到最新</button><select id="cb-speed" class="cbtn">${[1, 2, 4, 8].map((v) => `<option value="${v}" ${v === (evs.length > 250 ? 4 : 2) ? "selected" : ""}>${v}×</option>`).join("")}</select><button class="btn sm" id="cb-end">跳到结果</button></div>`;
    const conv = $("#case-conv"), ws = $("#ws-body");
    // phones: the 当前操作 panel is a bottom sheet; its header row opens and closes it
    const wsTabs = $(".case-ws .ws-tabs");
    if (wsTabs) wsTabs.addEventListener("click", (e) => { if (e.target.closest("button") || !window.matchMedia("(max-width: 640px)").matches) return; wsTabs.parentElement.classList.toggle("open"); });
    if ($("#case-sim")) wireGallery($("#case-sim"));  // 仿真验证 figures open in the lightbox
    let pos = 0, playing = true, timer = null, sel = null, thinkFor = -1;
    // follow the newest step only while the reader is at the bottom; scrolling up to read stops the auto-scroll
    let stick = true, autoT = 0;
    const ac = new AbortController();
    const atBottom = () => conv.getBoundingClientRect().bottom <= window.innerHeight + 140;
    const narrow = window.matchMedia("(max-width: 1000px)");
    const setStick = (v) => { stick = v; const b = $("#cb-follow"); if (b) b.hidden = v || !playing; };
    // scrolling inside the zoom dialog, the 当前操作 panel or the control bar (or keys in a form control) is not "reading back"
    const userUp = (e) => { if (!live(g)) { ac.abort(); return; } if (e && e.target && e.target.closest && e.target.closest(".lightbox, .case-ws, .case-bar, select, input, textarea")) return; setStick(false); };
    window.addEventListener("wheel", (e) => { if (e.deltaY < 0) userUp(e); }, { passive: true, signal: ac.signal });
    window.addEventListener("touchmove", userUp, { passive: true, signal: ac.signal });
    window.addEventListener("keydown", (e) => { if (["PageUp", "ArrowUp", "Home"].includes(e.key)) userUp(e); }, { signal: ac.signal });
    window.addEventListener("scroll", () => { if (!live(g)) { ac.abort(); return; } if (Date.now() - autoT > 700 && !stick && atBottom()) setStick(true); }, { passive: true, signal: ac.signal });
    const followTail = () => {
      const tail = conv.lastElementChild; if (!tail || !stick) return;
      const r = tail.getBoundingClientRect();
      // narrow screens: the 当前操作 panel is docked above the control bar, so the newest step stops just above it
      const box = narrow.matches ? $(".case-ws") : null, limit = box ? box.getBoundingClientRect().top - 12 : window.innerHeight - 90;
      if (r.bottom > limit || r.top < 0) { autoT = Date.now(); window.scrollBy({ top: r.bottom - (limit - 20), behavior: "smooth" }); }
    };
    // the panel follows playback calmly: only major steps, each kept on screen for a readable dwell (scaled by the speed),
    // and none while the pointer is over it; a manual selection (click, pause, seek, 跳到结果) cancels any queued update
    const MAJOR = new Set(["answer", "figure", "ranking", "web_search", "upload_req", "review", "review_ext", "repro", "card", "user", ...Object.keys(EV7)]);
    const isMajor = (e) => MAJOR.has(e.kind) || (e.kind === "run" && !!e.out);
    let lastShow = 0, pendingEv = null, pendTimer = null, hoverWs = false;
    const cancelAuto = () => { clearTimeout(pendTimer); pendTimer = null; pendingEv = null; };
    // the 放大 dialog mirrors the panel: re-rendered on every show() and again when the answer text finishes loading
    let zoomBody = null, zoomAgent = null;
    const syncZoom = (reset) => {
      if (!zoomBody) return;
      if (!document.body.contains(zoomBody)) { zoomBody = zoomAgent = null; return; }
      zoomBody.innerHTML = ws.innerHTML;
      if (zoomAgent) zoomAgent.textContent = $("#ws-agent").textContent || "";
      if (reset && zoomBody.parentElement) zoomBody.parentElement.scrollTop = 0;
    };
    const fillMd = (m) => {
      if (!m || !m.dataset.md) return;
      const done = (h) => { if (document.body.contains(m)) { m.innerHTML = h; syncZoom(false); } };
      fetch(base + m.dataset.md).then((r) => (r.ok ? r.text() : "")).then((t) => done(t ? mdWithImgs(t, base + m.dataset.md.replace(/[^/]*$/, "")) : '<p class="faint">（无完整回答文本）</p>')).catch(() => done('<p class="faint">（回答文本加载失败，请稍后重试）</p>'));
    };
    const markSel = (i) => { $$(".ev.sel", conv).forEach((x) => x.classList.remove("sel")); const n = conv.querySelector(`[data-i="${i}"]`); if (n) n.classList.add("sel"); };
    const show = (e) => {
      if (!e) return;
      cancelAuto(); lastShow = Date.now();
      if (sel === e.i && ws.dataset.i === String(e.i)) { markSel(e.i); return; }  // same step: keep its content and scroll position
      sel = e.i; ws.dataset.i = String(e.i); ws.innerHTML = evDetail(e, c, base); ws.parentElement.scrollTop = 0;
      $("#ws-agent").textContent = e.agent || "";
      markSel(e.i);
      syncZoom(true);
      fillMd($(".ws-md", ws));
    };
    const autoShow = (e) => {
      if (!e || (!isMajor(e) && sel !== null)) return;  // trivial read/write/search steps stay in the left timeline only
      pendingEv = e;
      if (hoverWs || pendTimer) return;
      const dwell = Math.max(2500, 9000 / (+$("#cb-speed").value || 1));  // ~4.5 s at 2x, at least 2.5 s
      const wait = sel === null ? 0 : Math.max(0, dwell - (Date.now() - lastShow));
      pendTimer = setTimeout(() => { pendTimer = null; if (!live(g) || hoverWs || !pendingEv) return; const x = pendingEv; pendingEv = null; show(x); }, wait);
    };
    const lastShowable = (upto) => { const a = evs.slice(0, upto).reverse(); return a.find(isMajor) || a.find((x) => x.kind !== "say" && x.kind !== "phase"); };
    const wsBox = $(".case-ws");
    wsBox.addEventListener("pointerenter", (ev) => { if (ev.pointerType === "mouse") hoverWs = true; });
    wsBox.addEventListener("pointerleave", (ev) => { if (ev.pointerType !== "mouse") return; hoverWs = false; if (pendingEv && playing) autoShow(pendingEv); });
    // narrow screens dock the panel above the fixed control bar; its offset follows the bar's real height (it can wrap)
    const bar = $(".case-bar"), wrapEl = $(".case-wrap");
    const setBarH = () => { if (bar && wrapEl) wrapEl.style.setProperty("--cb-h", bar.offsetHeight + "px"); };
    setBarH();
    if (window.ResizeObserver && bar) { const ro = new ResizeObserver(setBarH); ro.observe(bar); ac.signal.addEventListener("abort", () => ro.disconnect()); }
    $("#ws-zoom").addEventListener("click", () => {
      const lb = document.createElement("div");
      lb.className = "lightbox ws-lb";
      lb.innerHTML = `<div class="ws-lb-in card"><div class="ws-tabs"><span class="on">当前操作</span><span class="faint ws-lb-agent"></span><span class="spacer"></span><button type="button" class="btn sm ghost lb-close" aria-label="关闭">${icon("x", "sm")}关闭</button></div><div class="ws-body"></div></div>`;
      const onKey = (ev) => { if (ev.key === "Escape") close(); };
      const close = () => { if (lb.parentNode) lb.parentNode.removeChild(lb); document.removeEventListener("keydown", onKey); zoomBody = zoomAgent = null; };
      lb._close = close;
      lb.addEventListener("click", (ev) => { if (ev.target === lb || ev.target.closest(".lb-close")) close(); });
      document.addEventListener("keydown", onKey);
      document.body.appendChild(lb);
      zoomBody = $(".ws-body", lb); zoomAgent = $(".ws-lb-agent", lb);
      syncZoom(true);
    });
    let shown = 0;
    const wire = (root) => $$(".clickable", root).forEach((n) => n.addEventListener("click", () => { const e = evs.find((x) => x.i === +n.dataset.i); playing = false; cancelAuto(); sync(); render(pos, false); show(e); }));
    const render = (upto, follow) => {
      // append only the new events (re-rendering everything would restart every entry animation)
      const typing = $(".ev-typing", conv); if (typing) typing.outerHTML = "";
      if (upto < shown) { conv.innerHTML = ""; shown = 0; conv.classList.add("noanim"); } else if (upto - shown > 1) conv.classList.add("noanim"); else conv.classList.remove("noanim");
      if (upto > shown) {
        const tmp = document.createElement("div");
        tmp.innerHTML = evs.slice(shown, upto).map((e) => evLine(e, base)).join("");
        wire(tmp);
        while (tmp.firstChild) conv.appendChild(tmp.firstChild);
        shown = upto;
      }
      if (upto < evs.length && playing) conv.insertAdjacentHTML("beforeend", `<div class="ev ev-typing"><span class="typing"><i></i><i></i><i></i></span></div>`);
      const cur = [...evs.slice(0, upto)].reverse().find((e) => e.agent), curA = cur ? String(cur.agent).split("（")[0] : "", seen = new Set(evs.slice(0, upto).map((e) => String(e.agent || "").split("（")[0]));
      $$(".case-stg .stg-a").forEach((n) => { n.classList.toggle("on", n.dataset.ag === curA && upto < evs.length); n.classList.toggle("seen", seen.has(n.dataset.ag)); });
      $("#cb-pos").value = upto; $("#cb-n").textContent = `${upto} / ${evs.length}`;
      if (follow && stick) {
        const last = evs[upto - 1]; if (last && last.kind !== "say" && last.kind !== "phase") autoShow(last);
        followTail();
      }
    };
    const step = () => {
      if (!live(g) || !playing) return;
      if (pos >= evs.length) { playing = false; sync(); render(pos, false); return; }
      const nx = evs[pos];
      if (nx.kind === "phase" && thinkFor !== pos) {  // pause and show "thinking" before a new major step starts
        thinkFor = pos;
        const typing = $(".ev-typing", conv); if (typing) typing.outerHTML = "";
        const ag = nx.agent ? `<span class="ev-ag">${icon((AGENT7[String(nx.agent).split("（")[0]] || ["bot"])[0], "sm")}${esc(nx.agent)}</span>` : "";
        conv.insertAdjacentHTML("beforeend", `<div class="ev ev-typing ev-think">${ag}<span class="typing"><i></i><i></i><i></i></span><span class="faint">思考中…</span></div>`);
        followTail();
        timer = setTimeout(step, Math.max(900, THINK / (+$("#cb-speed").value || 1)));
        return;
      }
      pos++; render(pos, true);
      timer = setTimeout(step, evDelay(evs[pos - 1]) / (+$("#cb-speed").value || 1));
    };
    const sync = () => { clearTimeout(timer); $("#cb-play").innerHTML = icon(playing ? "pause" : "play", "sm"); setStick(playing ? stick : true); };
    $("#cb-follow").addEventListener("click", () => { setStick(true); followTail(); });
    $("#cb-play").addEventListener("click", () => { playing = !playing; if (playing && pos >= evs.length) pos = 0; if (!playing) cancelAuto(); sync(); if (playing) step(); else render(pos, false); });
    let seekT = null;
    $("#cb-pos").addEventListener("input", (e) => {
      pos = +e.target.value; playing = false; cancelAuto(); sync(); render(pos, false); followTail();
      clearTimeout(seekT); seekT = setTimeout(() => {  // the panel shows the step at the new position
        if (!live(g) || playing) return;
        const x = lastShowable(pos);
        if (x) show(x);
        else { sel = null; ws.innerHTML = '<p class="faint">点击左侧任一步骤查看详情</p>'; $("#ws-agent").textContent = ""; }
      }, 150);
    });
    $("#cb-end").addEventListener("click", () => { pos = evs.length; playing = false; cancelAuto(); sync(); render(pos, false); const a = [...evs].reverse().find((e) => e.kind === "report" || e.kind === "answer"); if (a) show(a); });
    step();
  }


  // =========================================================================================
  // 算法库: the open-source solvers and libraries the reproductions call, plus a few recommended for the gas / heat /
  // dynamic cases. used = papers of the 200-paper statistical set whose agent-written code calls the library directly
  // (the 173 with a public package; studio/web/tools/count_algo_usage.py, rechecked 2026-12-12). inst = in the install-all line.
  // =========================================================================================
  const ALGO_CATS = [["all", "全部"], ["pf", "潮流与电网分析"], ["num", "数值计算与加速"], ["opt", "优化建模与求解器"], ["mes", "气网 / 热网 / 多能流"]];
  const ALGO_BASE = 173;  // reproduced 162 + partial 11 of the 200-paper statistical set (2026-12-07)
  const ALGOS = [
    { id: "pandapower", name: "pandapower", cat: "pf", used: 23, inst: true, lic: "BSD-3", lang: "Python", by: "Fraunhofer IEE / 卡塞尔大学",
      desc: "电力系统建模与分析库：牛顿–拉夫逊、快速解耦、直流潮流，最优潮流、状态估计、短路计算与拓扑搜索。平台用它搭建与核对配电网、输电网算例。",
      pip: "pip install pandapower", conda: "conda install -c conda-forge pandapower", check: "python -c \"import pandapower.networks as pn, pandapower as pp; n=pn.case9(); pp.runpp(n); print(n.res_bus)\"",
      home: "https://www.pandapower.org", repo: "https://github.com/e2nIEE/pandapower", pypi: "https://pypi.org/project/pandapower/" },
    { id: "pypower", name: "PYPOWER", cat: "pf", used: 0, inst: true, lic: "BSD-3", lang: "Python", by: "MATPOWER 的 Python 移植",
      desc: "MATPOWER 的 Python 版本，提供标准 IEEE 算例与潮流、最优潮流程序，便于与论文中的 MATPOWER 结果直接对照。",
      pip: "pip install PYPOWER", check: "python -c \"from pypower.api import case9, runpf; runpf(case9())\"",
      repo: "https://github.com/rwl/PYPOWER", pypi: "https://pypi.org/project/PYPOWER/" },
    { id: "opendss", name: "OpenDSSDirect.py", cat: "pf", used: 0, inst: true, lic: "BSD-3", lang: "Python", by: "美国 EPRI OpenDSS",
      desc: "配电网仿真引擎 OpenDSS 的 Python 接口：三相不平衡潮流、时序仿真、谐波与分布式电源接入分析。",
      pip: "pip install opendssdirect.py", check: "python -c \"import opendssdirect as dss; print(dss.Basic.Version())\"",
      home: "https://dss-extensions.org", repo: "https://github.com/dss-extensions/OpenDSSDirect.py", pypi: "https://pypi.org/project/OpenDSSDirect.py/" },
    { id: "networkx", name: "NetworkX", cat: "pf", used: 18, inst: true, lic: "BSD-3", lang: "Python", by: "NetworkX 社区",
      desc: "图与网络分析：判断辐射状 / 环状拓扑、生成树、前推回代的节点层次排序、管网回路识别。",
      pip: "pip install networkx", conda: "conda install -c conda-forge networkx", check: "python -c \"import networkx as nx; print(nx.is_tree(nx.path_graph(5)))\"",
      home: "https://networkx.org", repo: "https://github.com/networkx/networkx", pypi: "https://pypi.org/project/networkx/" },
    { id: "scipy", name: "SciPy", cat: "num", used: 172, inst: true, lic: "BSD-3", lang: "Python", by: "SciPy 社区",
      desc: "稀疏矩阵与稀疏 LU 分解、非线性方程组求解（root / fsolve）、常微分方程积分与优化。复现代码中的牛顿类迭代大多基于它。",
      pip: "pip install scipy", conda: "conda install -c conda-forge scipy", check: "python -c \"import scipy, scipy.sparse.linalg as sl; print(scipy.__version__)\"",
      home: "https://scipy.org", repo: "https://github.com/scipy/scipy", pypi: "https://pypi.org/project/scipy/" },
    { id: "numba", name: "Numba", cat: "num", used: 42, inst: true, lic: "BSD-2", lang: "Python", by: "Anaconda",
      desc: "Python 即时编译加速：雅可比矩阵组装、管网水力迭代等循环密集的计算可提速一到两个数量级，用于计算时间对比。",
      pip: "pip install numba", conda: "conda install numba", check: "python -c \"import numba; print(numba.__version__)\"",
      home: "https://numba.pydata.org", repo: "https://github.com/numba/numba", pypi: "https://pypi.org/project/numba/" },
    { id: "sympy", name: "SymPy", cat: "num", used: 1, inst: true, lic: "BSD-3", lang: "Python", by: "SymPy 社区",
      desc: "符号计算：推导潮流方程的解析雅可比、核对论文公式与灵敏度表达式。",
      pip: "pip install sympy", check: "python -c \"import sympy as sp; x=sp.symbols('x'); print(sp.diff(sp.sin(x)*x, x))\"",
      home: "https://www.sympy.org", repo: "https://github.com/sympy/sympy", pypi: "https://pypi.org/project/sympy/" },
    { id: "cvxpy", name: "CVXPY", cat: "opt", used: 4, inst: true, lic: "Apache-2.0", lang: "Python", by: "斯坦福大学",
      desc: "凸优化建模：二阶锥松弛最优潮流、半定松弛与鲁棒模型，可调用 Clarabel、SCS、HiGHS 等求解器。",
      pip: "pip install cvxpy", conda: "conda install -c conda-forge cvxpy", check: "python -c \"import cvxpy as cp; print(cp.installed_solvers())\"",
      home: "https://www.cvxpy.org", repo: "https://github.com/cvxpy/cvxpy", pypi: "https://pypi.org/project/cvxpy/" },
    { id: "highs", name: "HiGHS", cat: "opt", used: 8, inst: true, lic: "MIT", lang: "C++ / Python", by: "爱丁堡大学",
      desc: "高性能开源线性规划与混合整数规划求解器，用于机组组合、分段线性化后的能流优化等模型。",
      pip: "pip install highspy", check: "python -c \"import highspy; print(highspy.Highs().version())\"",
      home: "https://highs.dev", repo: "https://github.com/ERGO-Code/HiGHS", pypi: "https://pypi.org/project/highspy/" },
    { id: "pyomo", name: "Pyomo", cat: "opt", used: 0, inst: true, lic: "BSD-3", lang: "Python", by: "美国桑迪亚国家实验室",
      desc: "代数建模语言：非线性最优潮流、多时段调度与随机规划，可接 IPOPT、HiGHS、Gurobi 等求解器。",
      pip: "pip install pyomo", conda: "conda install -c conda-forge pyomo ipopt", check: "python -c \"import pyomo.environ as pe; print(pe.SolverFactory('ipopt').available())\"",
      home: "https://www.pyomo.org", repo: "https://github.com/Pyomo/pyomo", pypi: "https://pypi.org/project/Pyomo/" },
    { id: "casadi", name: "CasADi", cat: "opt", used: 0, inst: true, lic: "LGPL-3", lang: "Python / MATLAB", by: "鲁汶大学等",
      desc: "非线性优化与最优控制：自动微分加 IPOPT，适合含动态约束的多能流优化与模型预测控制。",
      pip: "pip install casadi", check: "python -c \"import casadi; print(casadi.__version__)\"",
      home: "https://web.casadi.org", repo: "https://github.com/casadi/casadi", pypi: "https://pypi.org/project/casadi/" },
    { id: "gurobi", name: "Gurobi", cat: "opt", used: 1, lic: "商业（学术可免费申请）", lang: "Python", by: "Gurobi Optimization",
      desc: "商业混合整数规划求解器。pip 安装自带受限规模许可，完整规模需学术许可证。",
      pip: "pip install gurobipy", check: "python -c \"import gurobipy; print(gurobipy.gurobi.version())\"",
      home: "https://www.gurobi.com/academia/", pypi: "https://pypi.org/project/gurobipy/" },
    { id: "pandapipes", name: "pandapipes", cat: "mes", used: 2, lic: "BSD-3", lang: "Python", by: "Fraunhofer IEE / 卡塞尔大学",
      desc: "与 pandapower 同源的管网仿真库：天然气与供热管网的稳态水力、热力计算，可与电网耦合做多能流分析。推荐用于气网、热网算例。",
      pip: "pip install pandapipes", check: "python -c \"import pandapipes; print(pandapipes.__version__)\"",
      home: "https://www.pandapipes.org", repo: "https://github.com/e2nIEE/pandapipes", pypi: "https://pypi.org/project/pandapipes/" },
    { id: "tespy", name: "TESPy", cat: "mes", used: 0, lic: "MIT", lang: "Python", by: "TESPy 社区",
      desc: "热力系统工程仿真：热泵、CHP、换热器等设备的稳态热力计算，可为多能流中的耦合设备提供模型。",
      pip: "pip install tespy", check: "python -c \"import tespy; print(tespy.__version__)\"",
      home: "https://tespy.readthedocs.io", repo: "https://github.com/oemof/tespy", pypi: "https://pypi.org/project/tespy/" },
    { id: "andes", name: "ANDES", cat: "pf", used: 0, lic: "GPL-3", lang: "Python", by: "美国 CURENT 中心",
      desc: "电力系统动态仿真：潮流、时域仿真与小干扰稳定分析，适合含逆变器电源的动态场景。",
      pip: "pip install andes", check: "andes selftest",
      home: "https://andes.readthedocs.io", repo: "https://github.com/CURENT/andes", pypi: "https://pypi.org/project/andes/" },
    { id: "matpower", name: "MATPOWER", cat: "pf", used: 0, lic: "BSD-3", lang: "MATLAB / Octave", by: "MATPOWER 社区",
      desc: "MATLAB 平台的经典潮流与最优潮流工具箱，大量论文以其结果为基准。论文给出 MATLAB 代码时用它对照。",
      cmd: "下载解压后在 MATLAB 中运行 install_matpower", check: "runpf('case9')",
      home: "https://matpower.org", repo: "https://github.com/MATPOWER/matpower" },
  ];

  // =========================================================================================
  // 本地部署 (#/deploy): download the project and run it on one's own computer or server
  // =========================================================================================
  // ---- usageModes(current): the three ways to use the platform (网页版 / 本地部署 / MCP 接入), one shared block -----------
  // Same card for each way; the current page is marked 当前页, the other two link to their pages. current: "web" | "deploy" | "mcp".
  function usageModes(current) {
    const MODES = [
      ["web", "#/", "net", "网页版", "在本站浏览论文库与工程案例，回放求解过程，下载代码、数据与图。",
        ["无需安装，打开即用", "案例全过程可回放", "复现资料可下载"], "进入工作台"],
      ["deploy", "#/deploy", "term", "本地部署", "把平台装到自己的电脑或服务器，计算在本机运行，任务与数据不离开本机。",
        ["使用自己的模型 API Key 或 Codex CLI", "可用本地 MinerU 解析 PDF", "可接入自己的文献库与算例"], "查看部署步骤"],
      ["mcp", "#/mcp", "plug", "MCP 接入", "把方法库、类别基准与工程模型库（IES134）的算例和计算引擎接入自己的智能体。",
        ["一个服务包，pip / uv 安装", "无需网页与计算服务器", "结果带单位、适用性与核验"], "查看接入方法"],
    ];
    return `<div class="dep-modes usage-modes">${MODES.map(([id, href, ic, t, d, pts, go]) => {
      const on = id === current;
      const body = `<h3>${icon(ic)}${esc(t)}</h3><p class="mcp-p">${esc(d)}</p>
        <ul>${pts.map((x) => `<li>${icon("check", "sm")}${esc(x)}</li>`).join("")}</ul>
        ${on ? "" : `<div class="um-go"><span>→ ${esc(go)}</span></div>`}`;
      return on ? `<div class="card dep-mode um is-cur fade-in" aria-current="page">${body}</div>`
        : `<a class="card hover dep-mode um fade-in" href="${href}">${body}</a>`;
    }).join("")}</div>`;
  }
  const DEPLOY_STEPS = [
    ["获取代码", "从 GitHub 克隆本项目（也可在仓库页面 Code → Download ZIP 下载后解压）。需要 Git、Python 3.10 及以上与 Node.js（安装智能体命令行用）。", "git clone https://github.com/QiuyeSun/Paper-to-Engineering.git\ncd Paper-to-Engineering", "# 先安装 Git for Windows（自带 Git Bash，智能体命令行经它运行）、Python 与 Node.js\n# 已安装的可跳过；装好后关闭并重新打开 PowerShell\nwinget install Git.Git Python.Python.3.11 OpenJS.NodeJS.LTS\n\ngit clone https://github.com/QiuyeSun/Paper-to-Engineering.git\ncd Paper-to-Engineering"],
    ["准备 Python 环境", "网页服务只用 Python 标准库（3.10 及以上）；复现与迁移代码需要科学计算库。建议建立独立环境，以下各步都在激活了该环境的同一个终端窗口中执行。", "python3 -m venv .venv && source .venv/bin/activate\npip install numpy scipy pandas matplotlib networkx numba pandapower cvxpy highspy sympy pyyaml latex2mathml", "py -m venv .venv\n# 允许当前窗口运行本机脚本（虚拟环境激活脚本与 npm），关闭窗口即恢复\nSet-ExecutionPolicy -Scope Process RemoteSigned -Force\n.venv\\Scripts\\Activate.ps1\n# 本窗口内的 Python 统一按 UTF-8 读写文件（网页服务启动时会自动设置）\n$env:PYTHONUTF8 = \"1\"\npip install numpy scipy pandas matplotlib networkx numba pandapower cvxpy highspy sympy pyyaml latex2mathml"],
    ["安装智能体命令行工具（任选其一或都装）", "Codex CLI 用本机已登录的 OpenAI 账号；Claude Code 通过各厂商的 Anthropic 兼容接口调用 Kimi、DeepSeek、通义千问、智谱 GLM 与 Claude（填写自己的 API Key）。", "# Codex CLI（本地部署后可在工作台选择「Codex CLI（本地部署）」）\nnpm install -g @openai/codex\ncodex login\n\n# Claude Code（用于各厂商 API）\nnpm install -g @anthropic-ai/claude-code", "# Codex CLI（本地部署后可在工作台选择「Codex CLI（本地部署）」）\nnpm install -g @openai/codex\ncodex login\n\n# Claude Code（用于各厂商 API）\nnpm install -g @anthropic-ai/claude-code"],
    ["放入 IES134 算例包与方法库", "迁移到 IES134 需要算例包（算例、工况、参考解与 iescore 引擎），工程问题求解需要已复现的方法库，两者都随 MCP 服务包发布：下载 p2e-mcp.zip（也可在「MCP 接入」页下载），解压后复制到数据目录。", "curl -LO https://github.com/QiuyeSun/Paper-to-Engineering-MCP/releases/latest/download/p2e-mcp.zip\nunzip p2e-mcp.zip -d ./_p2e_mcp\nmkdir -p p2e_data/kit p2e_data/solver\ncp -R ./_p2e_mcp/p2e-mcp/data/kit/ies134 p2e_data/kit/\ncp -R ./_p2e_mcp/p2e-mcp/data/solver/library p2e_data/solver/", "Invoke-WebRequest https://github.com/QiuyeSun/Paper-to-Engineering-MCP/releases/latest/download/p2e-mcp.zip -OutFile p2e-mcp.zip\nExpand-Archive p2e-mcp.zip -DestinationPath .\\_p2e_mcp\nNew-Item -ItemType Directory -Force p2e_data\\kit, p2e_data\\solver | Out-Null\nCopy-Item -Recurse .\\_p2e_mcp\\p2e-mcp\\data\\kit\\ies134 p2e_data\\kit\\\nCopy-Item -Recurse .\\_p2e_mcp\\p2e-mcp\\data\\solver\\library p2e_data\\solver\\"],
    ["填写配置", "复制示例配置，示例已按本机部署设置：compute.mode 与 solve.mode 为 local（任务在本机运行），mineru.mode 为 api（自己的 MinerU Key）；装有本机 MinerU 时可改为 local（见 env/mineru）。配置文件里不要写任何密钥：密钥在网页上填写，只保存在服务器内存中。", "cp studio/web/config.example.json studio/web/config.json\n# 需要时编辑 studio/web/config.json：\n#   \"compute\": { \"mode\": \"local\", ... }\n#   \"mineru\":  { \"mode\": \"api\", ... }", "Copy-Item studio\\web\\config.example.json studio\\web\\config.json\n# 需要时编辑：notepad studio\\web\\config.json\n#   \"compute\": { \"mode\": \"local\", ... }\n#   \"mineru\":  { \"mode\": \"api\", ... }"],
    ["启动网页服务", "在本机启动后用浏览器打开。只在本机（127.0.0.1）访问时才提供 Codex CLI 与本地 MinerU；局域网或公网访问的用户仍需填写自己的 Key。论文库与案例从你自己提交的任务开始积累。", "python3 -m studio.web.server --root ./p2e_data --port 8780 --config studio/web/config.json\n# 浏览器打开 http://127.0.0.1:8780/v2/", "python -m studio.web.server --root .\\p2e_data --port 8780 --config studio\\web\\config.json\n# 浏览器打开 http://127.0.0.1:8780/v2/"],
  ];
  const DEPLOY_FAQ = [
    ["Windows 能用吗？", "可以：在上方切换到「Windows」，按 PowerShell 命令部署（Windows 11 上已按此流程完成部署、测试与 MCP 接入）。智能体命令行经 Git for Windows 自带的 Git Bash 运行；文件锁、进程管理与文字编码已按 Windows 适配，网页服务启动时自动使用 UTF-8。也可在 WSL 2（Ubuntu）中按 macOS / Linux 步骤部署。遇到问题请在 GitHub 提交 Issue。"],
    ["Windows 上怎样安装 MCP 服务？", "解压 p2e-mcp.zip 后在 PowerShell 中进入 p2e-mcp 目录，运行 py -m venv .venv 与 .venv\\Scripts\\python.exe -m pip install \".[exec]\"，智能体里的命令填 p2e-mcp\\.venv\\Scripts\\p2e-mcp.exe 的完整路径；用 uv 时在解压目录运行 uv tool install \"./p2e-mcp[exec]\"，命令为 %USERPROFILE%\\.local\\bin\\p2e-mcp.exe。"],
    ["密钥存在哪里？", "模型 API Key 与 MinerU Key 在网页上随任务提交，只保存在服务进程内存与该任务的运行环境中，不写入配置文件与磁盘；勾选「在本浏览器记住」时只存在你自己的浏览器里。"],
    ["没有 GPU 能解析 PDF 吗？", "可以：选「MinerU（填写自己的 API Key）」走云端解析；也可直接上传 Markdown / LaTeX / Word，跳过 PDF 解析。"],
    ["能部署到服务器上供多人使用吗？", "可以：把 compute.mode 设为 ssh 并填写计算服务器，网页服务放在一台机器上，任务派发到计算服务器运行。经反向代理访问时，访客一律按网页版处理（需自己的 Key）。"],
  ];
  async function pageDeploy(_, g) {
    view.innerHTML = `${pageHead("本地部署", "下载本项目，在自己的电脑或服务器上运行 Paper-to-Engineering：论文复现、工程问题求解都在本机完成，可使用本机已登录的 Codex CLI 与本地 MinerU。")}
      ${usageModes("deploy")}

      <div class="sec-head left" style="margin-top:32px"><h2>部署步骤</h2></div>
      <div class="dep-os" role="tablist"><button type="button" class="on" data-os="posix">macOS / Linux</button><button type="button" data-os="win">Windows</button></div>
      <ol class="dep-steps" data-os="posix">${DEPLOY_STEPS.map(([t, d, c, w], i) => `<li class="card fade-in"><div class="dep-n">${i + 1}</div><div class="dep-b"><h3>${esc(t)}</h3><p class="mcp-p">${esc(d)}</p><div class="os-posix">${codeBlock(c)}</div><div class="os-win">${codeBlock(w || c)}</div></div></li>`).join("")}</ol>

      <div class="sec-head left" style="margin-top:32px"><h2>部署后检查</h2></div>
      <div class="card fade-in"><ul class="dep-check">
        <li>${icon("check", "sm")}打开 <code>http://127.0.0.1:8780/v2/#/</code>，工作台的「模型」中「本地部署 · Codex CLI」不再显示为不可选。</li>
        <li>${icon("check", "sm")}PDF 解析中出现「本地部署服务器」（mineru.mode 为 local 时）。</li>
        <li>${icon("check", "sm")}上传一篇 Markdown 论文提交复现，任务页能看到盲复现、开放原文结果、补充算例条件各层进度，完成后可「下载我的复现结果」。</li>
        <li>${icon("check", "sm")}只需要方法库与 IES134 计算能力时，改用 <a href="#/mcp">MCP 接入</a>，不必部署整个平台。</li>
      </ul></div>

      <div class="sec-head left" style="margin-top:32px"><h2>常见问题</h2></div>
      <div class="dep-faq card fade-in">${DEPLOY_FAQ.map(([q, a]) => `<details><summary>${esc(q)}</summary><p class="mcp-p">${esc(a)}</p></details>`).join("")}</div>

      <div class="sec-head left" style="margin-top:32px"><h2>源码与引用</h2></div>
      ${ghCards()}
      ${citeBlock()}`;
    if (!live(g)) return;
    $$(".dep-os button").forEach((b) => b.addEventListener("click", () => {
      $$(".dep-os button").forEach((x) => x.classList.toggle("on", x === b));
      $(".dep-steps").dataset.os = b.dataset.os;
    }));
  }

  async function pageAlgorithms(_, g) {
    let cat = "all", q = "";
    const instL = ALGOS.filter((a) => a.inst && a.pip);
    const all = "pip install " + instL.map((a) => a.pip.replace("pip install ", "")).join(" ");
    view.innerHTML = `${pageHead("算法库", `平台各智能体在复现与迁移中调用的开源算法库与求解器。数字为纳入统计的 200 篇论文中，${ALGO_BASE} 篇复现成功或部分复现论文的代码直接调用该库的篇数。`)}
      <div class="algo-bar card">
        <div class="tabs algo-tabs" id="algo-cat">${ALGO_CATS.map(([id, lab]) => `<button type="button" data-c="${id}" class="${id === cat ? "on" : ""}">${esc(lab)}</button>`).join("")}</div>
        <span class="spacer"></span>
        <label class="algo-q">${icon("search", "sm")}<input id="algo-q" type="search" placeholder="搜索名称或用途" autocomplete="off"></label>
      </div>
      <div class="algo-all card">
        <div><b>一次安装复现与迁移常用的 ${instL.length} 个开源库</b><small>Python 3.10 及以上；建议先建立独立环境：<code>python -m venv p2e && source p2e/bin/activate</code></small></div>
        <div class="cmd"><code>${esc(all)}</code><button type="button" class="btn sm ghost" data-copy="${esc(all)}">${icon("copy", "sm")}复制</button></div>
      </div>
      <div class="algo-grid" id="algo-grid"></div>`;
    const draw = () => {
      const k = q.trim().toLowerCase();
      const list = ALGOS.filter((a) => (cat === "all" || a.cat === cat) && (!k || (a.name + a.desc + a.by).toLowerCase().includes(k)))
        .sort((a, b) => b.used - a.used);
      $("#algo-grid").innerHTML = list.map((a) => {
        const cmds = [a.pip && ["pip", a.pip], a.conda && ["conda", a.conda], a.cmd && ["安装", a.cmd], a.check && ["验证", a.check]].filter(Boolean);
        const links = [a.home && ["官网", a.home], a.repo && ["源码", a.repo], a.pypi && ["PyPI 下载", a.pypi]].filter(Boolean);
        return `<article class="algo card fade-in">
          <header><div class="algo-t"><h3>${esc(a.name)}</h3><small>${esc(a.by)} · ${esc(a.lang)} · ${esc(a.lic)}</small></div>
            ${a.used ? `<span class="algo-used num" data-tip="${esc(`${a.used} 篇论文调用\n200 篇统计论文中，${ALGO_BASE} 篇复现成功或部分复现论文的代码直接调用该库的篇数`)}"><b>${a.used}</b></span>` : `<span class="chip algo-rec">推荐</span>`}</header>
          <p>${esc(a.desc)}</p>
          ${(() => { const cmdRow = ([t, c]) => `<div class="cmd">${c.startsWith(t + " ") ? "" : `<span class="ct">${esc(t)}</span>`}<code>${esc(c)}</code><button type="button" class="icon-btn sm" data-copy="${esc(c)}" aria-label="复制">${icon("copy", "sm")}</button></div>`;
            return `<div class="algo-cmds">${cmds.slice(0, 1).map(cmdRow).join("")}${cmds.length > 1 ? `<details class="algo-more"><summary>更多命令</summary><div class="algo-cmds">${cmds.slice(1).map(cmdRow).join("")}</div></details>` : ""}</div>`; })()}
          <footer>${links.map(([t, u]) => `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${icon(t.startsWith("PyPI") ? "download" : "ext", "sm")}${esc(t)}</a>`).join("")}</footer>
        </article>`;
      }).join("") || empty("search", "没有匹配的算法库");
    };
    draw();
    $$("#algo-cat button").forEach((b) => b.addEventListener("click", () => { cat = b.dataset.c; $$("#algo-cat button").forEach((x) => x.classList.toggle("on", x === b)); draw(); }));
    $("#algo-q").addEventListener("input", (e) => { q = e.target.value; draw(); });
  }

  // ---- conversation history in the sidebar (owner-scoped on the server by an anonymous visitor cookie) ------------------
  // 新对话 goes to the workbench; items are grouped 今天 / 昨天 / 近 7 天 / 更早 by last activity; running items spin and
  // the list refreshes every 5 s while one runs.  The read-only snapshot answers readonly: true and the block stays hidden.
  const HIST = { items: [], readonly: false, timer: 0, busy: false, last: "", loaded: false };
  const HIST_ST = { running: ["进行中", ""], waiting: ["等待上传全文", "wait"], error: ["出错", "bad"], stopped: ["已停止", "stop"], done: ["", ""] };
  const histHref = (x) => (x.kind === "solve" ? "#/solve/" : "#/jobs/") + encodeURIComponent(x.id);
  function histGroup(t) {
    const d = parseT(t); if (!d) return 3;
    const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
    const n = Math.round((day(new Date()) - day(d)) / 86400000);
    return n <= 0 ? 0 : n === 1 ? 1 : n < 7 ? 2 : 3;
  }
  function renderHistory() {
    const box = $("#side-hist"), nb = $("#side-new");
    if (!box) return;
    box.hidden = HIST.readonly || !HIST.loaded;
    if (nb) nb.hidden = HIST.readonly;
    if (box.hidden) return;
    const cur = cleanHash();
    const HIST_CAP = 8, many = HIST.items.length > HIST_CAP;
    const shown = many && !HIST.all ? HIST.items.slice(0, HIST_CAP) : HIST.items;
    const groups = [[], [], [], []];
    shown.forEach((x) => groups[histGroup(x.t)].push(x));
    const row = (x) => {
      const st = HIST_ST[x.state] || HIST_ST.done, href = histHref(x), on = cur === href;
      return `<a class="hist-item${on ? " on" : ""}${x.state === "running" ? " run" : ""}" href="${href}" title="${esc(x.title)}${st[0] ? " · " + st[0] : ""}" data-k="${esc(x.kind)}" data-id="${esc(x.id)}">
        <span class="hi-ic" aria-hidden="true">${icon(x.kind === "solve" ? "msg" : "book", "sm")}</span><span class="hi-t">${esc(x.title)}</span>
        ${x.state === "running" ? `<span class="hi-st run" aria-label="进行中">${icon("loader", "sm spin")}</span>` : st[1] ? `<span class="hi-st ${st[1]}" aria-label="${esc(st[0])}"></span>` : ""}
        <span class="hi-x" role="button" tabindex="0" aria-label="从历史中删除" data-tip="从历史中删除">${icon("x", "sm")}</span></a>`;
    };
    const names = ["今天", "昨天", "近 7 天", "更早"];
    box.innerHTML = `<div class="side-g hist-h"><span>历史对话</span></div>${HIST.items.length ? (many ? groups.map((gr, i) => (gr.length ? `<div class="hist-g">${names[i]}</div>${gr.map(row).join("")}` : "")).join("") : shown.map(row).join(""))
        + (many ? `<button type="button" class="linkish hist-all" id="hist-all">${HIST.all ? "收起" : `全部历史（${HIST.items.length}）`}</button>` : "")
      : `<p class="hist-empty">提交的问题与复现任务会保存在这里，可随时回来查看进度与结果。</p>`}`;
    const ha = $("#hist-all", box); if (ha) ha.addEventListener("click", () => { HIST.all = !HIST.all; renderHistory(); });
  }
  async function loadHistory(force) {
    if (HIST.busy && !force) return;
    HIST.busy = true;
    try {
      const gen = HIST.gen || 0;
      const r = await api("/api/history");
      if ((HIST.gen || 0) !== gen) return;  // a delete happened meanwhile: this answer may still list it
      HIST.readonly = !!(r && r.readonly);
      HIST.items = (r && r.items) || [];
      HIST.loaded = true;
    } catch (e) {
      if (!HIST.loaded) { HIST.readonly = true; }  // no history service (static snapshot): hide the block
    } finally { HIST.busy = false; }
    const sig = JSON.stringify([HIST.readonly, HIST.items, cleanHash()]);
    if (sig !== HIST.last) { HIST.last = sig; renderHistory(); }
    clearTimeout(HIST.timer);
    if (!HIST.readonly) HIST.timer = setTimeout(() => loadHistory(), HIST.items.some((x) => x.state === "running") ? 5000 : 60000);
  }
  function markHistory() {  // highlight the open conversation without a request
    const cur = cleanHash();
    $$("#side-hist .hist-item").forEach((a) => a.classList.toggle("on", a.getAttribute("href") === cur));
  }
  // a small confirmation dialog (Esc / backdrop = cancel; Enter activates the focused button; Tab stays inside); resolves true or false
  function confirmBox(title, text, okText) {
    return new Promise((resolve) => {
      const prev = document.activeElement;
      const w = document.createElement("div");
      w.className = "cfm-wrap";
      w.innerHTML = `<div class="cfm card" role="alertdialog" aria-modal="true" aria-labelledby="cfm-t" aria-describedby="cfm-d">
        <h3 id="cfm-t">${esc(title)}</h3><p id="cfm-d">${esc(text)}</p>
        <div class="cfm-btns"><button type="button" class="btn ghost" data-v="0">取消</button><button type="button" class="btn danger" data-v="1">${esc(okText || "确定")}</button></div></div>`;
      const done = (v) => { document.removeEventListener("keydown", key, true); w.remove(); if (prev && prev.focus) prev.focus(); resolve(v); };
      const key = (e) => {
        if (e.key === "Escape") { e.preventDefault(); done(false); return; }
        if (e.key === "Enter") {
          const f = document.activeElement;
          if (e.repeat || !(f && w.contains(f) && f.matches("button[data-v]"))) e.preventDefault();  // held key or focus outside: ignore
          return;  // otherwise the focused button's own click decides
        }
        if (e.key === "Tab") {
          const bs = Array.from(w.querySelectorAll("button[data-v]")), i = bs.indexOf(document.activeElement);
          e.preventDefault(); bs[(i + (e.shiftKey ? bs.length - 1 : 1) + bs.length) % bs.length].focus();
        }
      };
      w.addEventListener("click", (e) => { const b = e.target.closest("button[data-v]"); if (b) done(b.dataset.v === "1"); else if (e.target === w) done(false); });
      document.addEventListener("keydown", key, true);
      document.body.appendChild(w);
      $("button[data-v='1']", w).focus();
    });
  }
  // remove a conversation from the history (the task itself is kept): confirm first; when it is the conversation open
  // on the right, leave it for a new conversation on the workbench so nothing of it stays on screen
  document.addEventListener("click", async (e) => {
    const x = e.target.closest && e.target.closest("#side-hist .hi-x");
    if (!x) return;
    e.preventDefault(); e.stopPropagation();
    const a = x.closest(".hist-item");
    if (!a) return;
    const kind = a.dataset.k, id = a.dataset.id, href = a.getAttribute("href"), title = (a.querySelector(".hi-t") || {}).textContent || "";
    const ok = await confirmBox("从历史中删除这条对话？", `“${title.length > 40 ? title.slice(0, 40) + "…" : title}”将不再出现在历史列表中。`, "删除");
    if (!ok) return;
    try {
      await api("/api/history/hide", { method: "POST", headers: { Accept: "application/json", "X-AI4R": "1", "Content-Type": "application/json" }, body: JSON.stringify({ kind, id }) });
      HIST.gen = (HIST.gen || 0) + 1;
      HIST.items = HIST.items.filter((it) => !(it.kind === kind && it.id === id)); HIST.last = ""; renderHistory();
      if (cleanHash() === href) {
        try { history.replaceState(null, "", location.pathname + location.search + "#/"); } catch (err) { /* sandboxed frame */ }
        route();  // the deleted conversation's page is replaced by the workbench (replaceState: Back does not reopen it)
      }
      toast("已从历史中删除");
    } catch (err) { toast(err.message, "err"); }
  }, true);
  document.addEventListener("keydown", (e) => { if ((e.key === "Enter" || e.key === " ") && e.target.classList && e.target.classList.contains("hi-x")) { e.preventDefault(); e.target.click(); } });

  // =========================================================================================
  // router
  // =========================================================================================
  // ---- sidebar: pinned (常驻) or hidden; on narrow screens it opens over the page --------------------------------
  const SIDE_LS = "p2e-side";
  const narrow = () => window.matchMedia("(max-width: 960px)").matches;
  function setSide(mode) {
    document.documentElement.setAttribute("data-side", mode);
    try { localStorage.setItem(SIDE_LS, mode); } catch (e) { /* private window */ }
  }
  const sideOpen = (on) => document.documentElement.classList.toggle("side-open", on);
  $$("#nav-links a[data-ico], #side-new").forEach((a) => a.insertAdjacentHTML("afterbegin", icon(a.dataset.ico)));
  $("#side-hide").innerHTML = icon("panel"); $("#side-show").innerHTML = icon("panel");
  $$(".side-gh").forEach((a) => a.insertAdjacentHTML("afterbegin", GH_SVG));
  $("#side-hide").addEventListener("click", () => (narrow() ? sideOpen(false) : setSide("hidden")));
  $("#side-show").addEventListener("click", () => (narrow() ? sideOpen(true) : setSide("pinned")));
  $("#side-scrim").addEventListener("click", () => sideOpen(false));
  document.addEventListener("keydown", (e) => {
    if (e.key === "\\" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); if (narrow()) sideOpen(!document.documentElement.classList.contains("side-open")); else setSide(document.documentElement.getAttribute("data-side") === "hidden" ? "pinned" : "hidden"); }
  });
  const NAV_TITLE = { home: "工作台", dashboard: "总览", papers: "论文库", algorithms: "算法库", framework: "工程模型库", mcp: "MCP 接入", deploy: "本地部署", method: "评测规则", compare: "横向比较" };

  const ROUTES = [
    [/^#\/algorithms\/?$/, "algorithms", pageAlgorithms],
    [/^#?\/?$/, "home", pageHome], [/^#\/dashboard\/?$/, "dashboard", pageDashboard], [/^#\/papers\/?$/, "papers", pagePapers],
    [/^#\/paper\/([^/]+)$/, "papers", pagePaper], [/^#\/compare\/?$/, "compare", pageCompare], [/^#\/jobs\/?$/, "home", pageJobs],
    [/^#\/jobs\/([^/]+)$/, "home", pageJob], [/^#\/method\/?$/, "method", pageMethod], [/^#\/framework\/?$/, "framework", pageFramework], [/^#\/mcp\/?$/, "mcp", pageMcp], [/^#\/deploy\/?$/, "deploy", pageDeploy], [/^#\/solve\/([^/]+)$/, "home", pageSolve],
    [/^#\/case\/([^/]+)$/, "home", pageCase],
  ];
  // ModelScope Studio deep links (…?app_path=/v2/%23/paper/KEY) load the app as /v2/#/paper/KEY?t=…&studio_token=…&backend_url=/.
  // No route uses a query inside the hash, so drop it, and take it out of the address too (replaceState fires no hashchange).
  function cleanHash() {
    const h = location.hash || "#/";
    const i = h.indexOf("?");
    if (i < 0) return h;
    const clean = h.slice(0, i) || "#/";
    try { history.replaceState(history.state, "", location.pathname + location.search + (clean === "#" ? "#/" : clean)); } catch (e) { /* sandboxed frame: routing still works */ }
    return clean === "#" ? "#/" : clean;
  }
  function route() {
    const g = ++state.gen;  // async work started by an older page checks this before touching the DOM
    state.timers.forEach(clearInterval); state.timers = [];
    state.attach = null;
    $$(".lightbox").forEach((l) => (l._close ? l._close() : l.remove()));  // close() also drops its keydown listener
    const dk = $("#chat-dock"); if (dk) dk.remove();  // the conversation dock belongs to one page
    markHistory(); clearTimeout(HIST.soon); HIST.soon = setTimeout(() => loadHistory(), 400);
    const h = cleanHash();
    for (const [re, nav, fn] of ROUTES) {
      const m = re.exec(h);
      if (m) {
        $$("#nav-links a[data-r]").forEach((a) => a.classList.toggle("on", a.dataset.r === nav));
        const tt = $("#tb-title"); if (tt) tt.textContent = NAV_TITLE[nav] || "";
        document.documentElement.classList.toggle("is-home", nav === "home" && fn === pageHome);
        sideOpen(false);
        window.scrollTo(0, 0);
        let arg;
        try { arg = m[1] ? decodeURIComponent(m[1]) : undefined; } catch (e) { view.innerHTML = empty("search", UI.notFoundPage, `<a href="#/">${UI.backHome}</a>`); return; }
        Promise.resolve(fn(arg, g)).catch((e) => { if (live(g)) view.innerHTML = errorBox(e); });
        return;
      }
    }
    view.innerHTML = empty("search", UI.notFoundPage, `<a href="#/">${UI.backHome}</a>`);
  }
  window.addEventListener("hashchange", route);
  // a file dropped anywhere: attach it on the home page, or carry it there (never let the browser open it)
  document.addEventListener("dragover", (e) => { if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files")) e.preventDefault(); });
  document.addEventListener("drop", (e) => {
    if (!e.dataTransfer || !e.dataTransfer.files || !e.dataTransfer.files.length) return;
    e.preventDefault();
    collectDrop(e.dataTransfer).then((list) => {
      if (!list.length) return;
      if (state.attach && $("#composer")) state.attach(list);
      else { state.pendingFiles = list; location.hash = "#/"; }
    });
  });
  document.addEventListener("click", (e) => { if (!e.target.closest(".menu") && !e.target.closest("#model-btn") && !e.target.closest("#mode-btn") && !e.target.closest("#parse-btn") && !e.target.closest("#effort-btn") && !e.target.closest("#scope-btn")) $$(".menu").forEach((m) => m.remove()); });
  // a paper figure whose file is missing on the server shows a "图片缺失" placeholder instead of an empty image box
  document.addEventListener("error", (e) => {
    const t = e.target;
    if (!t || t.tagName !== "IMG" || !t.parentElement || !t.parentElement.classList.contains("fig-img")) return;
    t.parentElement.classList.add("fig-missing"); t.style.display = "none";
    const f = t.closest("figure"); if (f) f.classList.add("missing");
  }, true);
  // every page: copy column headers into data-label so table.stk can collapse into stacked cards on phones
  let lblPending = false;
  new MutationObserver(() => { if (lblPending) return; lblPending = true; requestAnimationFrame(() => { lblPending = false; labelCells(view); }); }).observe(view, { childList: true, subtree: true });
  wireTips();
  loadMeta();
  refreshStatus();
  route();
  loadHistory();
})();

