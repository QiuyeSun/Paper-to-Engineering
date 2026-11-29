"""Generate a demo BATCH_ROOT for developing and testing AI4R Studio.

    python studio/web/fixtures/make_fixtures.py OUT_ROOT [--force]

Writes ~14 papers in different states.  Finished papers are produced with the real batch code:
scorer.score() makes their rounds/<tag>/score.json and orchestrator.build_summary() their summary.json.
Running papers and the edge cases (prep failure, mid-tier error, reset with a stale summary, placeholder
summary; keys prefixed demo_) are written directly in the same shapes as real files.  All results are SYNTHETIC: every
meta.json carries "demo": true and the UI shows a 演示数据 banner.  Bibliographic data are public.
Figures use matplotlib when the running python has it, else a tiny built-in PNG rasteriser.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import random
import shutil
import struct
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
BATCH = HERE.parent.parent / "batch"
sys.path.insert(0, str(BATCH))
import orchestrator  # noqa: E402
import scorer  # noqa: E402

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    HAVE_MPL = True
except Exception:  # noqa: BLE001
    HAVE_MPL = False

T0 = dt.datetime.now().astimezone().replace(microsecond=0)


def ts(minutes_ago):
    return (T0 - dt.timedelta(minutes=minutes_ago)).isoformat(timespec="seconds")


def jdump(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


# =============================================================================================
# Figures
# =============================================================================================
PALETTE = ["#0d7377", "#d9480f", "#4c6ef5", "#868e96"]


def _png_write(path, w, h, px):
    raw = b"".join(b"\x00" + bytes(px[y * w * 3:(y + 1) * w * 3]) for y in range(h))

    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    Path(path).write_bytes(data)


class Canvas:
    def __init__(self, w=720, h=440):
        self.w, self.h = w, h
        self.px = bytearray([255]) * (w * h * 3)
        self.l, self.r, self.t, self.b = 70, w - 24, 24, h - 54

    def dot(self, x, y, c):
        x, y = int(x), int(y)
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.px[i:i + 3] = bytes(c)

    def rect(self, x0, y0, x1, y1, c):
        for y in range(int(min(y0, y1)), int(max(y0, y1)) + 1):
            for x in range(int(min(x0, x1)), int(max(x0, x1)) + 1):
                self.dot(x, y, c)

    def line(self, x0, y0, x1, y1, c, wdt=2):
        n = int(max(abs(x1 - x0), abs(y1 - y0))) + 1
        for i in range(n + 1):
            x = x0 + (x1 - x0) * i / max(n, 1)
            y = y0 + (y1 - y0) * i / max(n, 1)
            self.rect(x - wdt / 2, y - wdt / 2, x + wdt / 2, y + wdt / 2, c)

    def frame(self):
        grey = (226, 230, 234)
        for k in range(1, 5):
            y = self.t + (self.b - self.t) * k / 5
            self.line(self.l, y, self.r, y, grey, 1)
        self.line(self.l, self.b, self.r, self.b, (60, 66, 72), 2)
        self.line(self.l, self.t, self.l, self.b, (60, 66, 72), 2)

    def save(self, path):
        _png_write(path, self.w, self.h, self.px)


def _hex(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def fig_lines(path, series, xlabel, ylabel, title, logy=False):
    """series: list of (label, xs, ys)."""
    csv = ["series,x,y"] + [f"{lab},{x},{y}" for lab, xs, ys in series for x, y in zip(xs, ys)]
    Path(path).with_suffix(".csv").write_text("\n".join(csv) + "\n")
    if HAVE_MPL:
        fig, ax = plt.subplots(figsize=(6.4, 3.8), dpi=160)
        for i, (lab, xs, ys) in enumerate(series):
            ax.plot(xs, ys, marker="o", ms=3.5, lw=1.8, color=PALETTE[i % 4], label=lab)
        if logy:
            ax.set_yscale("log")
        ax.set_xlabel(xlabel)
        ax.set_ylabel(ylabel)
        ax.set_title(title, fontsize=10.5)
        ax.grid(alpha=0.3, lw=0.6)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        ax.legend(frameon=False, fontsize=8.5)
        fig.tight_layout()
        fig.savefig(path, facecolor="white")
        plt.close(fig)
        return
    cv = Canvas()
    cv.frame()
    allx = [x for _, xs, _ in series for x in xs]
    ally = [math.log10(max(y, 1e-14)) if logy else y for _, _, ys in series for y in ys]
    x0, x1 = min(allx), max(allx)
    y0, y1 = min(ally), max(ally)
    if y1 == y0:
        y1 = y0 + 1
    for i, (_, xs, ys) in enumerate(series):
        pts = []
        for x, y in zip(xs, ys):
            yy = math.log10(max(y, 1e-14)) if logy else y
            pts.append((cv.l + (x - x0) / max(x1 - x0, 1e-9) * (cv.r - cv.l), cv.b - (yy - y0) / (y1 - y0) * (cv.b - cv.t)))
        for a, b in zip(pts, pts[1:]):
            cv.line(a[0], a[1], b[0], b[1], _hex(PALETTE[i % 4]), 3)
        for p in pts:
            cv.rect(p[0] - 3, p[1] - 3, p[0] + 3, p[1] + 3, _hex(PALETTE[i % 4]))
    cv.save(path)


def fig_bars(path, cats, groups, ylabel, title, logy=False):
    """groups: list of (label, values aligned with cats)."""
    csv = ["group," + ",".join(cats)] + [lab + "," + ",".join(str(v) for v in vals) for lab, vals in groups]
    Path(path).with_suffix(".csv").write_text("\n".join(csv) + "\n")
    if HAVE_MPL:
        fig, ax = plt.subplots(figsize=(6.4, 3.8), dpi=160)
        n = len(groups)
        wdt = 0.8 / n
        for i, (lab, vals) in enumerate(groups):
            ax.bar([k + (i - (n - 1) / 2) * wdt for k in range(len(cats))], vals, wdt * 0.92, label=lab, color=PALETTE[i % 4])
        ax.set_xticks(range(len(cats)))
        ax.set_xticklabels(cats, fontsize=8.5)
        if logy:
            ax.set_yscale("log")
        ax.set_ylabel(ylabel)
        ax.set_title(title, fontsize=10.5)
        ax.grid(axis="y", alpha=0.3, lw=0.6)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        ax.legend(frameon=False, fontsize=8.5)
        fig.tight_layout()
        fig.savefig(path, facecolor="white")
        plt.close(fig)
        return
    cv = Canvas()
    cv.frame()
    vals_all = [math.log10(max(v, 1e-14)) if logy else v for _, vals in groups for v in vals]
    lo = min(0, min(vals_all))
    hi = max(vals_all) or 1
    n, m = len(groups), len(cats)
    slot = (cv.r - cv.l) / m
    bw = slot * 0.8 / n
    for i, (_, vals) in enumerate(groups):
        for k, v in enumerate(vals):
            vv = math.log10(max(v, 1e-14)) if logy else v
            x = cv.l + slot * k + slot * 0.1 + i * bw
            y = cv.b - (vv - lo) / (hi - lo) * (cv.b - cv.t)
            cv.rect(x, y, x + bw * 0.9, cv.b, _hex(PALETTE[i % 4]))
    cv.save(path)


# =============================================================================================
# Paper specs (synthetic results; public bibliographic data)
# =============================================================================================
def meta(key, title, year, doi, venue, authors, cites, label, priority=0):
    return {"key": key, "title": title, "year": year, "doi": doi, "venue": venue, "authors": authors,
            "cites": cites, "label": label, "priority": priority, "text_source": "mineru4", "demo": True}


def T(i, q, v, unit, kind="scalar", tol_rel=0.05, tol_abs=None, source=""):
    d = {"id": f"T{i}", "quantity": q, "value": v, "unit": unit, "kind": kind, "tol_rel": tol_rel, "tol_abs": tol_abs, "source": source}
    if tol_abs is not None:
        d["tol_rel"] = None
    return d


SPECS = []

SPECS.append(dict(
    meta=meta("liu2016_barry", "Combined analysis of electricity and heat networks", "2016", "10.1016/j.apenergy.2015.01.102",
              "Applied Energy", ["Xuezhi Liu", "Jianzhong Wu", "Nick Jenkins", "Audrius Bagdanavičius"], 741, "Liu et al. 2016", 3),
    targets={
        "summary_zh": "提出电—热耦合网络的联合潮流分析方法，分别给出分解法（交替求解电网与热网）和整体法（统一牛顿迭代）两种求解框架，并在 Barry Island 区域能源系统上验证。",
        "method_zh": "电热联合潮流的整体牛顿法与分解法",
        "category": "multi_energy_flow", "carriers": ["electric", "heat"],
        "case_zh": "英国 Barry Island 区域供热与配电网（热网 32 节点、电网 9 节点），数据取自原文附录表格。",
        "feasibility": {"score": 4, "data": "complete", "why_zh": "网络参数与负荷完整给出，求解只需牛顿迭代；仅热损系数单位需要换算。", "solver_needs": ["none"]},
        "targets": [
            T(1, "整体法收敛后热源 1 供水温度", 100.0, "°C", tol_rel=0.02, source="Table 4"),
            T(2, "节点 31 负荷供水温度（整体法）", 69.73, "°C", tol_rel=0.02, source="Table 5"),
            T(3, "热网总热损（整体法）", 0.274, "MW", tol_rel=0.05, source="Table 5"),
            T(4, "平衡电源有功出力", 0.531, "MW", tol_rel=0.05, source="Table 6"),
            T(5, "CHP 热电比为 1.3 时 CHP 电出力", 1.204, "MW", tol_rel=0.05, source="Table 6"),
            T(6, "整体法迭代次数（容差 1e-3）", 5, "次", kind="iterations", tol_abs=1, source="Sec. 5.2"),
            T(7, "分解法迭代次数（容差 1e-3）", 13, "次", kind="iterations", tol_abs=2, source="Sec. 5.2"),
            T(8, "管道 9 质量流量", 2.36, "kg/s", tol_rel=0.05, source="Fig. 9 (read from plot)"),
            T(9, "最低节点电压幅值", 0.982, "p.u.", tol_rel=0.02, source="Table 6"),
            T(10, "热网回水混合温度", 47.6, "°C", tol_rel=0.02, source="Table 5"),
        ],
        "claims": [
            {"id": "C1", "statement": "整体牛顿法比分解法需要更少的迭代次数", "metric": "iterations", "direction": "lower_better",
             "method": "integrated Newton", "baseline": "decomposed", "paper_values": {"proposed": 5, "baseline": 13}, "source": "Sec. 5.2"},
            {"id": "C2", "statement": "整体牛顿法计算时间短于分解法", "metric": "time_s", "direction": "lower_better",
             "method": "integrated Newton", "baseline": "decomposed", "paper_values": {"proposed": 0.42, "baseline": 0.97}, "source": "Table 7"},
        ],
        "ies134": {"applicable": "adapted", "carriers": ["electric", "heat"],
                   "plan_zh": "在 IES134 的电网与热网子系统上运行整体法与分解法，与 iescore 牛顿参考解对比。",
                   "risk_zh": "原方法假设热网只有一个平衡热源且源节点无入流；IES134 有两个串联热源。"},
    },
    rounds=[("A1", 5, False), ("A2", 8, False)],
    claims_ours={"A1": {"C1": (6, 14), "C2": (0.51, 1.12)}, "A2": {"C1": (5, 13), "C2": (0.38, 0.91)}},
    final="reproduced",
    ies=dict(applicable="adapted", carriers=["electric", "heat"], verdict="mixed",
             adaptations=[{"change_zh": "将热网中串联的热源 H2（节点 57）改为定出力 PQ 型热源，只保留 H1 为平衡热源；其余拓扑与负荷不变。",
                           "reason_zh": "原方法的热网方程要求唯一平衡热源，且源节点不能有上游入流；IES134 的 H1→H2 串联结构违反该假设，原样运行时雅可比奇异。"}],
             proposed=(6, 0.094), baseline=(15, 0.188), newton=(5, 0.071),
             strengths=["在修改后的 IES134 上与 iescore 参考解一致（温度误差 < 0.02 °C）", "整体法比分解法迭代次数少约 60%，与原文结论方向一致", "负荷 ×1.2 时仍能收敛"],
             weaknesses=["必须把串联热源改为 PQ 型，结论只适用于修改后的拓扑", "比 iescore 牛顿引擎慢约 30%（未利用稀疏结构）", "负荷 ×0.8 时需 8 次迭代"],
             summary="原方法不能直接用于 IES134（串联热源违反唯一平衡热源假设）。把 H2 改为定出力后，整体法在电—热子系统上收敛到与 iescore 一致的解，迭代次数显著少于分解法，但计算时间仍慢于 iescore 牛顿引擎。结论为“优劣并存”，且只针对修改后的 IES134。"),
    events_span=180,
))

SPECS.append(dict(
    meta=meta("sun2020_rapid", "Rapid energy flow calculation method for integrated electrical and thermal systems", "2020",
              "10.1016/j.ijepes.2020.106317", "International Journal of Electrical Power & Energy Systems",
              ["Guoqiang Sun", "Wenxue Wang", "Xiao Bo Lu", "Yi Wu", "Wei Jun Hu", "Zijun Yang", "Zhinong Wei"], 19, "Sun et al. 2020", 2),
    targets={
        "summary_zh": "针对电热耦合系统提出快速能流计算方法：热网水力部分用回路—割集降维，热力部分用解析温度传播，替代全量牛顿迭代，在保证精度的同时显著减少计算时间。",
        "method_zh": "基于降维水力与解析温度传播的电热快速能流计算",
        "category": "multi_energy_flow", "carriers": ["electric", "heat"],
        "case_zh": "改造的 IEEE 33 节点配电网 + 32 节点区域热网，以及一个 118 节点 + 90 节点的大系统。",
        "feasibility": {"score": 4, "data": "mostly", "why_zh": "小系统数据完整；大系统热网管道长度缺失，只复现小系统。", "solver_needs": ["none"]},
        "targets": [
            T(1, "小系统：快速法收敛迭代次数", 4, "次", kind="iterations", tol_abs=1, source="Table 3"),
            T(2, "小系统：牛顿法迭代次数", 6, "次", kind="iterations", tol_abs=1, source="Table 3"),
            T(3, "快速法与牛顿法计算时间比", 0.38, "-", kind="time", tol_rel=0.25, source="Table 3"),
            T(4, "节点 18 供水温度", 86.41, "°C", tol_rel=0.02, source="Table 4"),
            T(5, "节点 30 回水温度", 41.92, "°C", tol_rel=0.02, source="Table 4"),
            T(6, "最大供水温度偏差（快速法 vs 牛顿法）", 0.012, "°C", kind="error", tol_rel=0.5, source="Table 4"),
            T(7, "热源总出力", 2.874, "MW", tol_rel=0.03, source="Table 5"),
        ],
        "claims": [
            {"id": "C1", "statement": "快速法计算时间显著短于牛顿法", "metric": "time_s", "direction": "lower_better",
             "method": "rapid", "baseline": "Newton-Raphson", "paper_values": {"proposed": 0.061, "baseline": 0.162}, "source": "Table 3"},
            {"id": "C2", "statement": "快速法迭代次数少于牛顿法", "metric": "iterations", "direction": "lower_better",
             "method": "rapid", "baseline": "Newton-Raphson", "paper_values": {"proposed": 4, "baseline": 6}, "source": "Table 3"},
            {"id": "C3", "statement": "快速法精度与牛顿法相当（温度误差 < 0.05 °C）", "metric": "max_error", "direction": "lower_better",
             "method": "rapid", "baseline": "tolerance", "paper_values": {"proposed": 0.012, "baseline": 0.05}, "source": "Table 4"},
        ],
        "ies134": {"applicable": "yes", "carriers": ["electric", "heat"],
                   "plan_zh": "在 IES134 电—热子系统上与 iescore 牛顿法比较时间、迭代与误差。", "risk_zh": "多热源环网的割集选取需要重新实现。"},
    },
    rounds=[("A1", 2, False), ("A2", 3, False), ("B1", 5, False)],
    claims_ours={"A1": {"C1": (0.09, 0.15)}, "A2": {"C1": (0.072, 0.158), "C2": (5, 6)}, "B1": {"C1": (0.064, 0.171), "C2": (4, 6), "C3": (0.009, 0.05)}},
    final="reproduced",
    ies=dict(applicable="yes", carriers=["electric", "heat"], verdict="advantage", adaptations=[],
             proposed=(4, 0.031), baseline=(6, 0.068), newton=(5, 0.066),
             strengths=["在原始 IES134 上直接适用，无需改动拓扑", "计算时间约为 iescore 牛顿法的 47%", "三种负荷水平下均收敛，最大温度误差 < 0.01 °C"],
             weaknesses=["只处理电—热两种能流，气网与冷网按固定耦合功率处理", "环网割集需要人工指定一次"],
             summary="快速法在原始 IES134 的电—热子系统上直接运行，三种负荷水平均收敛，与 iescore 参考解的最大供水温度误差小于 0.01 °C，计算时间约为牛顿法的一半。结论：在电—热子问题上具有速度优势。"),
    events_span=320,
))

SPECS.append(dict(
    meta=meta("zheng2022_thirdorder", "A variant of Newton–Raphson method with third-order convergence for energy flow calculation of the integrated electric power and natural gas system",
              "2022", "10.1049/gtd2.12298", "IET Generation Transmission & Distribution",
              ["Jiehui Zheng", "Chang-Hong Wu", "Kaishun Xiahou", "Zhigang Li", "Qinghua Wu"], 13, "Zheng et al. 2022"),
    targets={
        "summary_zh": "把三阶收敛的牛顿变体（两步预测—校正）用于电—气联合能流计算，在相同精度下减少迭代次数与雅可比求逆次数。",
        "method_zh": "三阶收敛牛顿—拉夫逊变体求解电气联合能流",
        "category": "numerical_method", "carriers": ["electric", "gas"],
        "case_zh": "IEEE 14 节点电网 + 比利时 20 节点天然气网，以及 IEEE 118 + 48 节点组合系统。",
        "feasibility": {"score": 5, "data": "complete", "why_zh": "标准算例数据公开，方法为纯数值迭代。", "solver_needs": ["none"]},
        "targets": [
            T(1, "14+20 系统：三阶法迭代次数", 3, "次", kind="iterations", tol_abs=1, source="Table 2"),
            T(2, "14+20 系统：牛顿法迭代次数", 5, "次", kind="iterations", tol_abs=1, source="Table 2"),
            T(3, "气网节点 20 压力", 2.512, "bar", tol_rel=0.03, source="Table 3"),
            T(4, "气源 1 出力", 15.11, "MSCM/day", tol_rel=0.03, source="Table 3"),
            T(5, "118+48 系统：三阶法迭代次数", 4, "次", kind="iterations", tol_abs=1, source="Table 4"),
            T(6, "118+48 系统：牛顿法迭代次数", 6, "次", kind="iterations", tol_abs=1, source="Table 4"),
            T(7, "三阶法/牛顿法时间比（118+48）", 0.71, "-", kind="time", tol_rel=0.25, source="Table 4"),
            T(8, "燃气机组耗气量", 4.37, "MSCM/day", tol_rel=0.03, source="Table 3"),
            T(9, "电网最低电压", 1.010, "p.u.", tol_rel=0.02, source="Table 3"),
            T(10, "收敛时最大不平衡量", 3.2e-9, "p.u.", kind="error", tol_rel=10, source="Fig. 4"),
        ],
        "claims": [
            {"id": "C1", "statement": "三阶法迭代次数少于牛顿法", "metric": "iterations", "direction": "lower_better",
             "method": "third-order", "baseline": "Newton-Raphson", "paper_values": {"proposed": 4, "baseline": 6}, "source": "Table 4"},
            {"id": "C2", "statement": "三阶法计算时间短于牛顿法", "metric": "time_s", "direction": "lower_better",
             "method": "third-order", "baseline": "Newton-Raphson", "paper_values": {"proposed": 0.088, "baseline": 0.124}, "source": "Table 4"},
        ],
        "ies134": {"applicable": "yes", "carriers": ["electric", "gas"],
                   "plan_zh": "替换 iescore 的牛顿步为三阶变体，在电—气子系统上比较。", "risk_zh": "无明显假设冲突。"},
    },
    rounds=[("A1", 9, False)],
    claims_ours={"A1": {"C1": (4, 6), "C2": (0.094, 0.121)}},
    final="reproduced",
    ies=dict(applicable="adapted", carriers=["electric", "gas"], verdict="disadvantage",
             adaptations=[{"change_zh": "未改动 IES134 数据；把通用数值方法（三阶牛顿变体）替换进 iescore 的电—气联合迭代，热网与冷网按固定耦合功率处理。",
                           "reason_zh": "论文提出的是通用迭代格式而非新的系统模型，按批处理规则这种“方法移植”记为修改后适用。"}],
             proposed=(3, 0.071), baseline=(5, 0.061), newton=(5, 0.058),
             strengths=["迭代次数从 5 次降到 3 次", "与 iescore 参考解误差在 1e-6 量级"],
             weaknesses=["每次迭代需两次函数求值与额外的雅可比更新，墙钟时间比牛顿法慢约 22%", "在负荷 ×1.2 时需要 4 次迭代，优势缩小"],
             summary="三阶变体在 IES134 电—气子系统上收敛到与 iescore 相同的解，迭代次数减少 40%，但每步多一次残差与雅可比计算，墙钟时间反而比 iescore 牛顿法慢约 22%。论文的“更快”主张在 IES134 规模上不成立。结论：劣势。"),
    events_span=600,
))

SPECS.append(dict(
    meta=meta("huang2019_vsi", "面向综合能源系统的静态电压稳定性分析", "2019", "10.13334/j.0258-8013.pcsee.190894", "中国电机工程学报",
              ["黄雨佳", "孙秋野", "王睿", "黄博南"], 0, "黄雨佳等 2019", 1),
    targets={
        "summary_zh": "建立考虑气、热网络约束的综合能源系统静态电压稳定分析模型，用连续潮流求取电压崩溃点，并分析耦合设备对负荷裕度的影响。",
        "method_zh": "计及多能耦合约束的连续潮流静态电压稳定分析",
        "category": "stability", "carriers": ["electric", "gas", "heat"],
        "case_zh": "IEEE 30 节点电网 + 7 节点气网 + 6 节点热网组成的综合能源算例。",
        "feasibility": {"score": 3, "data": "partial", "why_zh": "气网与热网管道参数部分缺失，连续潮流步长控制细节未给出。", "solver_needs": ["none"]},
        "targets": [
            T(1, "不计气热约束时最大负荷裕度 λmax", 2.94, "p.u.", tol_rel=0.03, source="Table 3"),
            T(2, "计及气热约束时最大负荷裕度 λmax", 2.41, "p.u.", tol_rel=0.03, source="Table 3"),
            T(3, "崩溃点节点 30 电压", 0.612, "p.u.", tol_rel=0.03, source="Fig. 6 (read from plot)"),
            T(4, "气网约束触发时的 λ", 2.12, "p.u.", tol_rel=0.05, source="Sec. 4.2"),
            T(5, "P2G 接入后 λmax", 2.57, "p.u.", tol_rel=0.03, source="Table 4"),
            T(6, "CHP 热电比 1.5 时 λmax", 2.33, "p.u.", tol_rel=0.03, source="Table 4"),
            T(7, "弱节点个数（L 指标 > 0.8）", 4, "个", kind="count", tol_abs=1, source="Table 5"),
            T(8, "最弱节点 L 指标", 0.874, "-", tol_rel=0.05, source="Table 5"),
            T(9, "连续潮流步数", 38, "步", kind="count", tol_abs=8, source="Fig. 5"),
            T(10, "基态网损", 0.0172, "p.u.", tol_rel=0.05, source="Table 2"),
        ],
        "claims": [
            {"id": "C1", "statement": "计及气热约束后负荷裕度低于仅电网模型（避免高估稳定裕度）", "metric": "lambda_max", "direction": "lower_better",
             "method": "coupled model", "baseline": "electric-only", "paper_values": {"proposed": 2.41, "baseline": 2.94}, "source": "Table 3"},
            {"id": "C2", "statement": "P2G 接入可提高负荷裕度", "metric": "lambda_max", "direction": "higher_better",
             "method": "with P2G", "baseline": "without P2G", "paper_values": {"proposed": 2.57, "baseline": 2.41}, "source": "Table 4"},
        ],
        "ies134": {"applicable": "yes", "carriers": ["electric", "gas", "heat"],
                   "plan_zh": "在 IES134 上运行连续潮流求 λmax，对比 iescore 的牛顿潮流在高负荷下的收敛边界。", "risk_zh": "IES134 冷网需按固定负荷处理。"},
    },
    rounds=[("A1", 2, False), ("A2", 2, False), ("B1", 3, False), ("B2", 4, False), ("C1", 5, True), ("C2", 5, False)],
    claims_ours={"A2": {"C1": (2.55, 3.01)}, "B2": {"C1": (2.47, 2.97), "C2": (2.51, 2.47)}, "C1": {"C1": (2.45, 2.96), "C2": (2.55, 2.45)}, "C2": {"C1": (2.45, 2.96), "C2": (2.55, 2.45)}},
    final="partial",
    ies=dict(applicable="yes", carriers=["electric", "gas", "heat"], verdict="mixed", adaptations=[],
             proposed=(38, 1.92), baseline=(None, None), newton=(5, 0.071),
             strengths=["能给出 IES134 的电压崩溃点（λmax ≈ 1.83），牛顿法本身无法给出该信息", "识别出 4 个弱节点，与灵敏度分析一致"],
             weaknesses=["单次分析需 38 个连续潮流步，耗时约为一次牛顿潮流的 27 倍", "气网约束触发点对步长敏感"],
             summary="连续潮流方法在原始 IES134 上可以运行并给出电压崩溃点与弱节点，这是常规牛顿潮流不提供的信息；但计算代价高，且复现本身只达到部分复现（50%）。结论：优劣并存。"),
    events_span=900,
))

SPECS.append(dict(
    meta=meta("2LANHA6N", "Probabilistic energy flow calculation for regional integrated energy system considering cross-system failures",
              "2022", "10.1016/j.apenergy.2021.118326", "Applied Energy",
              ["Hang Li", "Kai Hou", "Xiandong Xu", "Hongjie Jia", "Lewei Zhu", "Yunfei Mu"], 84, "Li et al. 2022"),
    targets={
        "summary_zh": "提出考虑跨系统故障传播的区域综合能源系统概率能流计算方法，结合状态枚举与蒙特卡洛抽样评估节点电压、压力与温度的概率分布。",
        "method_zh": "计及跨系统故障的概率能流计算",
        "category": "probabilistic_flow", "carriers": ["electric", "gas", "heat"],
        "case_zh": "IEEE 33 节点 + 20 节点气网 + 32 节点热网的区域综合能源系统，设备可靠性参数取自文献。",
        "feasibility": {"score": 2, "data": "partial", "why_zh": "故障率与修复时间部分取自外部文献且未列全；抽样次数大，结果依赖随机种子。", "solver_needs": ["Monte Carlo"]},
        "targets": [T(i, q, v, u, tol_rel=0.05, source=s) for i, (q, v, u, s) in enumerate([
            ("节点 18 电压均值", 0.951, "p.u.", "Table 5"), ("节点 18 电压标准差", 0.0124, "p.u.", "Table 5"),
            ("气网节点 12 压力越限概率", 0.031, "-", "Table 6"), ("热网节点 20 温度越限概率", 0.018, "-", "Table 6"),
            ("期望缺供电量", 12.4, "MWh/yr", "Table 7"), ("期望缺供热量", 8.71, "MWh/yr", "Table 7"),
            ("计及跨系统故障时 EENS 增量", 23.5, "%", "Sec. 5.3"), ("抽样次数（收敛判据 1%）", 20000, "次", "Sec. 5.1")], start=1)],
        "claims": [
            {"id": "C1", "statement": "忽略跨系统故障会低估缺供电量", "metric": "EENS", "direction": "higher_better",
             "method": "with cross-system failures", "baseline": "independent failures", "paper_values": {"proposed": 12.4, "baseline": 10.04}, "source": "Table 7"},
        ],
        "ies134": {"applicable": "no", "carriers": ["electric", "gas", "heat"], "plan_zh": "需要 IES134 设备可靠性参数。", "risk_zh": "IES134 缺少可靠性数据。"},
    },
    rounds=[("A1", 0, False), ("A2", 1, False), ("B1", 1, False), ("B2", 2, False), ("C1", 2, False)],
    claims_ours={"B2": {"C1": (11.1, 11.6)}, "C1": {"C1": (11.4, 11.7)}},
    final="failed", ies=None, events_span=1300,
))

SPECS.append(dict(
    meta=meta("yang2024_cfd", "Multi-energy flow analysis of large energy networks motivated by CFD method", "2024", "10.1016/j.energy.2024.132052",
              "Energy", ["Xiaoyu Yang", "Xiaoxin Zhou", "Ning An"], 2, "Yang et al. 2024"),
    targets={
        "summary_zh": "借鉴计算流体力学的有限体积离散，构建大规模多能网络的统一能流模型，并用分区并行求解提高大系统计算效率。",
        "method_zh": "CFD 启发的有限体积多能流统一求解",
        "category": "dynamic_flow", "carriers": ["electric", "gas", "heat"],
        "case_zh": "某省级电—气—热网络（数千节点），网络数据未公开。",
        "feasibility": {"score": 1, "data": "missing", "why_zh": "主算例网络数据未公开，且需要偏微分方程离散与并行求解环境。", "solver_needs": ["ODE/PDE"]},
        "targets": [T(1, "省级系统求解时间", 41.2, "s", kind="time", tol_rel=0.25, source="Table 6")],
        "claims": [],
        "ies134": {"applicable": "no", "carriers": [], "plan_zh": "", "risk_zh": "需要动态 PDE 求解。"},
    },
    rounds=[], claims_ours={}, final="skipped", ies=None, events_span=60,
))

SPECS.append(dict(
    meta=meta("boghetti2024_pydhn", "Verification of an open-source python library for the simulation of district heating networks with complex topologies",
              "2024", "10.1016/j.energy.2023.130169", "Energy", ["Roberto Boghetti", "Jérôme Henri Kämpf"], 24, "Boghetti & Kämpf 2024"),
    targets={
        "summary_zh": "介绍并验证开源 Python 库 pydhn 对复杂拓扑区域供热网络的稳态水力—热力仿真能力，与商用软件结果对比。",
        "method_zh": "pydhn 区域供热网络稳态仿真（环网水力 + 热力）",
        "category": "heat_flow", "carriers": ["heat"],
        "case_zh": "含环路的 3 个区域供热网络（最大 140 管段），与商用软件结果对照。",
        "feasibility": {"score": 3, "data": "mostly", "why_zh": "拓扑与管道参数给出，但土壤温度与部分换热系数需补充。", "solver_needs": ["none"]},
        "targets": [
            T(1, "网络 A 最大流速", 1.42, "m/s", tol_rel=0.05, source="Table 3"),
            T(2, "网络 A 末端供水温度", 76.8, "°C", tol_rel=0.02, source="Table 3"),
            T(3, "网络 B 总压降", 182.4, "kPa", tol_rel=0.05, source="Table 4"),
            T(4, "网络 B 热损", 3.12, "%", tol_rel=0.05, source="Table 4"),
            T(5, "网络 C 迭代次数", 7, "次", kind="iterations", tol_abs=2, source="Sec. 4.3"),
            T(6, "与商用软件最大温度偏差", 0.21, "°C", kind="error", tol_rel=0.5, source="Fig. 8"),
        ],
        "claims": [
            {"id": "C1", "statement": "pydhn 与商用软件温度偏差小于 0.5 °C", "metric": "max_error", "direction": "lower_better",
             "method": "pydhn", "baseline": "tolerance 0.5 °C", "paper_values": {"proposed": 0.21, "baseline": 0.5}, "source": "Fig. 8"},
        ],
        "ies134": {"applicable": "no", "carriers": ["heat"], "plan_zh": "仅热网，可对比 IES134 热网子系统。", "risk_zh": "pydhn 不支持电—热耦合设备。"},
    },
    rounds=[("A1", 2, False), ("A2", 3, False), ("B1", 3, False), ("B2", 3, False), ("C1", 4, False)],
    claims_ours={"B2": {"C1": (0.34, 0.5)}, "C1": {"C1": (0.27, 0.5)}},
    final="reproduced",
    ies=dict(applicable="no", carriers=["heat"], verdict="not_applicable", adaptations=[],
             proposed=(None, None), baseline=(None, None), newton=(5, 0.071),
             strengths=["热网子系统单独计算时与 iescore 一致（温度误差 0.03 °C）"],
             weaknesses=["方法本身不含电—热耦合与多能流迭代，无法在 IES134 上形成完整的方法对比", "需要固定 CHP 出力作为边界条件"],
             summary="pydhn 是热网仿真库的验证工作，不提出新的多能流算法；在 IES134 上只能把耦合设备固定为边界条件单独算热网，不构成公平的方法对比。结论：不适用。"),
    events_span=1500,
))

# running / queued papers (no summary.json)
RUNNING = [
    dict(meta=meta("zeng2016_bidirectional", "Steady-state analysis of the integrated natural gas and electric power system with bi-directional energy conversion",
                   "2016", "10.1016/j.apenergy.2016.05.060", "Applied Energy", ["Qing Zeng", "Jiakun Fang", "Jinghua Li", "Zhe Chen"], 273, "Zeng et al. 2016"),
         category="multi_energy_flow", feas=4, n_targets=9, history=[("A1", 3), ("A2", 4)], current="B1", stage="tier B"),
    dict(meta=meta("huang2023_damping", "Damping technique empowered robust energy flow calculation for integrated energy systems", "2023",
                   "10.1016/j.apenergy.2023.121168", "Applied Energy", ["Yujia Huang", "Qiuye Sun", "Yushuai Li", "Chenghao Sun", "Zhe Chen"], 22, "Huang et al. 2023"),
         category=None, feas=None, n_targets=None, history=[], current=None, stage="prep"),
    dict(meta=meta("gao2021_sequence", "Sequence iterative method-based steady-state analysis of integrated electricity, gas and heating networks", "2021",
                   "10.1016/j.ijepes.2020.106359", "International Journal of Electrical Power & Energy Systems", ["Pengfei Gao", "Xiaoxin Zhou", "Xiaoyu Yang", "Yalou Li"], 13, "Gao et al. 2021"),
         category="multi_energy_flow", feas=3, n_targets=8, history=[], current=None, stage="prepared"),
]


# =============================================================================================
# Writers
# =============================================================================================
def report_md(spec, tag, n_ok, n):
    t = spec["targets"]
    return f"""# 复现报告 · {spec['meta']['label']}（{tag}）

## 方法
{t['method_zh']}。按论文方程实现了所提方法与对比基线，统一使用相同的收敛判据（最大不平衡量 < 1e-6 p.u.）。

## 算例
{t['case_zh']}

## 结果概览
- 在 {n} 个隐藏数值目标中，{n_ok} 个落在容差内（检查器判定）。
- 所提方法与基线在相同初值、相同容差下运行，结果由 `code/run.py` 一次生成。
- 图：收敛过程对比、节点量剖面。

| 项目 | 说明 |
|---|---|
| 入口 | `python code/run.py` |
| 运行时间 | 约 {random.Random(n_ok).randint(8, 40)} s |
| 随机性 | 无 |

## 偏差与可能原因
1. 热损系数单位（W/m·K 与 kW/m·K）需要换算，已在 ASSUMPTIONS.md 记录。
2. 论文未给出初值，采用平启动；对迭代次数可能有 ±1 的影响。

> 注：本页为演示数据（fixtures），用于界面开发。
"""


def assumptions_md(spec):
    return """# 假设与补充参数

| 参数 | 取值 | 理由 | 来源 |
|---|---|---|---|
| 初值 | 平启动（V=1 p.u.，T=设计温度） | 论文未说明 | 常规做法 |
| 收敛容差 | 1e-6 p.u. | 论文写“足够小” | 假设 |
| 水比热容 | 4.182 kJ/(kg·K) | 标准物性 | 常规做法 |
| 环境温度 | 10 °C | 论文 Sec. 4 | 论文 |

- 未使用任何论文结果数值作为常数。
"""


def brief_md(spec):
    t = spec["targets"]
    lines = ["# Brief for the coder", "", f"Implement: {t['method_zh']} and the baseline(s) named in the claims.", "",
             "## Outputs to report", "", "| id | quantity | unit |", "|---|---|---|"]
    lines += [f"| {x['id']} | {x['quantity']} | {x['unit']} |" for x in t["targets"]]
    lines += ["", "## Claims", ""] + [f"- {c['id']}: measure `{c['metric']}` for proposed and baseline" for c in t["claims"]]
    lines += ["", "## Known gaps", "", "- Initial values are not stated in the paper."]
    return "\n".join(lines) + "\n"


def make_round_values(spec, tag, n_ok, rng):
    tg = spec["targets"]["targets"]
    idx = list(range(len(tg)))
    rng.shuffle(idx)
    ok = set(idx[:n_ok])
    vals = {}
    for i, t in enumerate(tg):
        v = float(t["value"])
        if i in ok:
            if t.get("tol_abs") is not None:
                got = v + rng.choice([0, 0, 1 if t["tol_abs"] >= 1 else 0])
            else:
                got = v * (1 + rng.uniform(-0.6, 0.6) * (t.get("tol_rel") or 0.05))
        else:
            if tag.startswith("A") and rng.random() < 0.15:
                continue  # missing
            if t.get("tol_abs") is not None:
                got = v + (t["tol_abs"] + rng.randint(1, 4)) * rng.choice([-1, 1])
            else:
                got = v * (1 + rng.choice([-1, 1]) * (t.get("tol_rel") or 0.05) * rng.uniform(1.6, 5.0))
        vals[t["id"]] = round(got, 6) if abs(got) > 1e-3 else got
    return vals


def write_round_figures(d: Path, spec, tag, rng):
    figs = d / "figures"
    figs.mkdir(parents=True, exist_ok=True)
    k = list(range(0, 9))
    a = [10 ** (-(1.6 * i) + rng.uniform(-0.2, 0.2)) for i in k[:6]]
    b = [10 ** (-(0.85 * i) + rng.uniform(-0.2, 0.2)) for i in k]
    fig_lines(figs / "convergence.png", [("proposed", k[:6], a), ("baseline", k, b)], "iteration", "max mismatch (p.u.)",
              f"Convergence history ({tag})", logy=True)
    nodes = list(range(1, 21))
    base = [90 - 1.6 * n + 3 * math.sin(n / 3) for n in nodes]
    ours = [x + rng.uniform(-0.6, 0.6) for x in base]
    fig_lines(figs / "profile.png", [("reference (paper inputs)", nodes, [round(x, 2) for x in base]), ("this reproduction", nodes, [round(x, 2) for x in ours])],
              "node", "supply temperature (°C)", "Node supply temperature profile")
    if spec["targets"]["claims"]:
        fig_bars(figs / "claims.png", [c["id"] for c in spec["targets"]["claims"]], [("proposed", [1.0] * len(spec["targets"]["claims"])),
                 ("baseline", [round(1.4 + rng.random(), 2) for _ in spec["targets"]["claims"]])], "normalised metric", "Claims: proposed vs baseline")


def write_ies(pdir: Path, ies, rng):
    if not ies:
        return
    d = pdir / "ies134"
    (d / "figures").mkdir(parents=True, exist_ok=True)
    (d / "paper").mkdir(parents=True, exist_ok=True)
    (d / "paper" / "paper.md").write_text("FIXTURE BLIND COPY - MUST NEVER BE SERVED\n")

    heat = "heat" in ies["carriers"]

    def run(it_t, scale=1.0, errs=None, newton=False):
        it, t = it_t
        if it is None:
            return {"converged": None, "iterations": None, "time_s": None, "max_err": dict.fromkeys(errs or {}, None),
                    "status": "not_implemented_as_energy_flow", "reason_zh": "该方法不是能流求解器，没有可比的迭代过程"}
        k = it if scale == 1.0 else it + (1 if scale > 1 else 0)
        # real iescore runs report per-carrier iteration counts when the heat network is solved in an outer loop
        iters = {"electric": k, "heat_outer": k + 3, "heat_newton": 2 * k + 2} if (newton and heat) else k
        return {"converged": True, "iterations": iters, "time_s": round(t * scale * rng.uniform(0.95, 1.08), 4), "max_err": errs or {}}

    def errs_for():
        # real files carry 16-70 keys, many of them null; the UI must show the standard ones first
        e = {"V_pu": float(f"{rng.uniform(1, 9):.1f}e-6"), "angle_deg": float(f"{rng.uniform(1, 9):.1f}e-5"),
             "gas_pressure_kPa": round(rng.uniform(0.001, 0.01), 4) if "gas" in ies["carriers"] else None,
             "Ts_C": round(rng.uniform(0.002, 0.02), 4) if heat else None, "Tr_C": round(rng.uniform(0.002, 0.02), 4) if heat else None,
             "mass_flow_kg_s": round(rng.uniform(0.0005, 0.004), 5) if heat else None, "slack_P_MW": round(rng.uniform(1e-4, 9e-4), 6),
             "slack_Q_MVAr": round(rng.uniform(1e-4, 9e-4), 6), "gas_flow_m3_s": None if "gas" not in ies["carriers"] else round(rng.uniform(1e-4, 5e-4), 6),
             "cold.role": None, "cold.T_C": None, "coupling.CCHP_C": None, "coupling.P2G_MW": None, "coupling.GT_MW": round(rng.uniform(1e-4, 9e-4), 6),
             "heat_loss_MW": round(rng.uniform(1e-4, 9e-4), 6) if heat else None, "Q_HS_MW": None}
        return e
    cases = {}
    for name, scale in (("base", 1.0), ("load_1.2", 1.2), ("load_0.8", 0.8)):
        errs = errs_for()
        c = {"proposed": run(ies["proposed"], scale, errs), "iescore_newton": run(ies["newton"], scale, {}, newton=True)}
        if ies["baseline"][0] is not None:
            c["baseline_paper"] = run(ies["baseline"], scale, {k: (v * 1.3 if isinstance(v, float) else v) for k, v in errs.items()})
        if ies["verdict"] == "mixed" and len(ies["carriers"]) >= 3:
            c["plain_simultaneous_newton"] = run((ies["newton"][0] + 2, ies["newton"][1] * 1.6), scale, {k: v for k, v in errs.items() if v is not None})
        cases[name] = c
    if ies["verdict"] == "not_applicable":
        cases = {"base": {"proposed": run((None, None), errs={"V_pu": None, "Ts_C": None}), "iescore_newton": run(ies["newton"], newton=True)}}
    if ies["applicable"] == "adapted" and "heat" in ies["carriers"]:
        # the as-is attempt on the unmodified IES134 comes first (supervisor's 2026-11-11 request)
        orig = {"proposed": {"converged": False, "iterations": 20, "time_s": None, "max_err": {"V_pu": None, "Ts_C": None},
                             "status": "failed_as_is", "reason_zh": "原样运行时雅可比奇异：串联热源 H2 的源节点存在上游入流"},
                "iescore_newton": run(ies["newton"], 1.0, {}, newton=True)}
        cases = {"original_base": orig, **cases}
    res = {"protocol": {"repeats": 5, "tol": 1e-6, "time": "median of 5 runs"},
           "applicable": ies["applicable"], "carriers": ies["carriers"], "adaptations": ies["adaptations"], "cases": cases,
           "verdict": ies["verdict"], "strengths_zh": ies["strengths"], "weaknesses_zh": ies["weaknesses"], "summary_zh": ies["summary"]}
    if ies["applicable"] == "adapted":
        res["as_is_attempt"] = {"ran": True, "converged": False, "note_zh": "先在原始 IES134 上原样运行并记录失败原因，再做最小修改"}
    jdump(d / "ies134_results.json", res)
    if ies["proposed"][0] is not None:
        names = [n for n in ("proposed", "baseline_paper", "iescore_newton") if n in cases["base"]]
        fig_bars(d / "figures" / "iterations_time.png", ["base", "load_1.2", "load_0.8"],
                 [(n, [cases[c][n]["time_s"] or 0 for c in ("base", "load_1.2", "load_0.8")]) for n in names],
                 "wall time (s)", "IES134: wall time by case")
        k = list(range(1, 105))
        fig_lines(d / "figures" / "error_map.png", [("|Ts - Ts_ref| (°C)", k, [abs(rng.gauss(0, 0.005)) for _ in k])],
                  "heat node", "abs. error (°C)", "IES134: supply temperature error vs iescore")
    (d / "REPORT_IES134.md").write_text(f"""# IES134 对比报告

## 运行内容
- 适用性：**{ies['applicable']}**；能流：{', '.join(ies['carriers'])}
- 基准：iescore 牛顿引擎（参考解），以及论文自身的基线（如有）
- 工况：基态、负荷 ×1.2、负荷 ×0.8；时间为 5 次重复的中位数

## 结论
{ies['summary']}

## 优点
""" + "\n".join(f"- {s}" for s in ies["strengths"]) + "\n\n## 不足\n" + "\n".join(f"- {s}" for s in ies["weaknesses"]) +
        "\n\n> 演示数据（fixtures）。\n", encoding="utf-8")
    if ies["applicable"] == "adapted":
        a = ies["adaptations"][0]
        (d / "ADAPTATION.md").write_text(f"""# IES134 修改说明

**本结果基于修改后的 IES134，不代表原始 IES134。**

## 修改
{a['change_zh']}

## 原因
{a['reason_zh']}

## 对结论的影响
- 修改只涉及上面列出的内容，其余数据与原始 IES134 相同；
- 结论只适用于修改后的设置，不能直接外推到原始 IES134。
""", encoding="utf-8")


def build_done(root: Path, sealed: Path, spec, rng):
    m = spec["meta"]
    key = m["key"]
    pdir = root / "papers" / key
    src = pdir / "src"
    src.mkdir(parents=True, exist_ok=True)
    jdump(src / "meta.json", m)
    (src / "paper.md").write_text("FIXTURE PAPER TEXT - MUST NEVER BE SERVED\n")
    (src / "READY").write_text("fixture\n")
    prep = sealed / key / "prep"
    jdump(prep / "targets.json", spec["targets"])
    work = pdir / "work"
    (work / "code").mkdir(parents=True, exist_ok=True)
    (work / "brief.md").write_text(brief_md(spec), encoding="utf-8")
    span = spec["events_span"]
    t = span
    events = [{"t": ts(t), "text": "读论文与设定隐藏目标（prep）开始"}]
    t -= 7
    feas = spec["targets"]["feasibility"]["score"]
    ntg = len(spec["targets"]["targets"])
    events.append({"t": ts(t), "text": f"prep 完成：可行性 {feas}，隐藏目标 {ntg} 个"})
    status = {"stage": "prep", "state": "prepared", "prep_done": True, "n_targets": ntg, "feasibility": feas,
              "category": spec["targets"]["category"], "blind_leaks": [],
              "prep_run": {"rc": 0, "timed_out": False, "wall_s": round(rng.uniform(300, 700), 1), "tokens": rng.randint(120000, 260000)}}
    history, best = [], None
    for i, (tag, n_ok, hard) in enumerate(spec["rounds"]):
        tier, rnd = tag[0], int(tag[1:])
        t -= 2
        events.append({"t": ts(t), "text": f"复现 {tag} 开始（{orchestrator.TIERS[tier]['name']}）"})
        vals = make_round_values(spec, tag, n_ok, rng)
        claims = {cid: {"proposed": p, "baseline": b} for cid, (p, b) in (spec["claims_ours"].get(tag) or {}).items()}
        res = {"targets": vals, "claims": claims, "units": {x["id"]: x["unit"] for x in spec["targets"]["targets"]},
               "status": "complete", "notes_zh": "演示数据。"}
        jdump(work / "results.json", res)
        code = "import json\n# fixture run.py\n"
        if hard:
            v = next((x["value"] for x in spec["targets"]["targets"] if isinstance(x["value"], float) and len(str(x["value"]).replace(".", "").strip("0")) >= 3), None)
            if v is not None:
                code += f"LAMBDA_REF = {v!r}\n"
        (work / "code" / "run.py").write_text(code)
        sc = scorer.score(prep / "targets.json", work / "results.json", work)
        wall = round(rng.uniform(600, 2400), 1)
        timed_out = tag == "B2" and key == "2LANHA6N"
        tokens = rng.randint(180000, 520000)
        rerun_ok = not (tag == "A1" and key == "2LANHA6N")
        sc["tier"], sc["round"] = tier, rnd
        sc["codex"] = {"rc": 0, "timed_out": timed_out, "wall_s": wall, "tokens": tokens}
        sc["rerun"] = {"ok": rerun_ok, "rc": 0 if rerun_ok else 1, "wall_s": round(rng.uniform(3, 40), 1)}
        sc["sealed_access"] = False
        d = pdir / "rounds" / tag
        d.mkdir(parents=True, exist_ok=True)
        (d / "REPORT.md").write_text(report_md(spec, tag, sc["n_ok"], sc["n_targets"]), encoding="utf-8")
        (d / "ASSUMPTIONS.md").write_text(assumptions_md(spec), encoding="utf-8")
        (d / "prompt.md").write_text("FIXTURE PROMPT - NEVER SERVED\n")
        (d / "codex.jsonl").write_text("{}\n")
        write_round_figures(d, spec, tag, rng)
        jdump(d / "score.json", sc)
        history.append({"tag": tag, "tier": tier, "verdict": sc["verdict"], "score": sc["score"], "n_ok": sc["n_ok"],
                        "n": sc["n_targets"], "wall_s": wall, "tokens": tokens, "timed_out": timed_out,
                        "rerun_ok": rerun_ok, "hardcode": len(sc.get("hardcode_hits", [])), "sealed_access": False})
        t -= max(3, int(wall / 60))
        events.append({"t": ts(max(t, 1)), "text": f"{tag} 结束：{sc['n_ok']}/{sc['n_targets']} 个目标在容差内 → {sc['verdict']}"})
        if best is None or sc["score"] > best["score"] or (sc["score"] == best["score"] and sc["verdict"] == "reproduced"):
            best = {"tag": tag, "tier": tier, "score": sc["score"], "verdict": sc["verdict"], "n_ok": sc["n_ok"], "n": sc["n_targets"]}
        if tag == "C1" and len(spec["rounds"]) > i + 1:
            events.append({"t": ts(max(t, 1)), "text": f"C1 前景较好（{sc['score']:.0%}），追加 1 轮"})
    status.update(history=history, best=best, repro_done=bool(spec["rounds"]))
    if spec["final"] == "skipped":
        why = f"只有 {ntg} 个可核对的数值目标（论文缺数据或无数值结果）"
        status.update(stage="done", state="skipped", skip_reason=why)
        events.append({"t": ts(max(t - 1, 1)), "text": f"跳过：{why}"})
    else:
        if spec["ies"]:
            write_ies(pdir, spec["ies"], rng)
            t -= 3
            events.append({"t": ts(max(t, 1)), "text": "IES134 对比开始"})
            t -= 20
            events.append({"t": ts(max(t, 1)), "text": f"IES134 对比完成：适用性 {spec['ies']['applicable']}，结论 {spec['ies']['verdict']}"})
            status.update(ies_done=True, ies_state="done", ies_verdict=spec["ies"]["verdict"], ies_applicable=spec["ies"]["applicable"],
                          ies_run={"rc": 0, "timed_out": False, "wall_s": round(rng.uniform(900, 2200), 1), "tokens": rng.randint(200000, 420000)})
        else:
            status.update(ies_done=True, ies_state="skipped (not reproduced)")
        status.update(stage="done", state=spec["final"])
        events.append({"t": ts(max(t - 1, 0)), "text": f"完成：{spec['final']}"})
    status["events"] = events
    status["updated"] = events[-1]["t"]
    jdump(pdir / "status.json", status)
    pp = orchestrator.Paper(root, sealed, key)
    orchestrator.build_summary(pp)
    # keep the summary timestamp consistent with the fixture timeline
    s = json.loads((pdir / "summary.json").read_text())
    s["built"] = status["updated"]
    jdump(pdir / "summary.json", s)


def build_running(root: Path, spec, rng):
    m = spec["meta"]
    key = m["key"]
    pdir = root / "papers" / key
    (pdir / "src").mkdir(parents=True, exist_ok=True)
    jdump(pdir / "src" / "meta.json", m)
    (pdir / "src" / "paper.md").write_text("FIXTURE PAPER TEXT - MUST NEVER BE SERVED\n")
    (pdir / "src" / "READY").write_text("fixture\n")
    if spec["stage"] == "prep":
        st = {"stage": "prep", "state": "running", "events": [{"t": ts(6), "text": "读论文与设定隐藏目标（prep）开始"}]}
        st["updated"] = ts(6)
        jdump(pdir / "status.json", st)
        return
    ev = [{"t": ts(150), "text": "读论文与设定隐藏目标（prep）开始"},
          {"t": ts(141), "text": f"prep 完成：可行性 {spec['feas']}，隐藏目标 {spec['n_targets']} 个"}]
    st = {"stage": "prep", "state": "prepared", "prep_done": True, "n_targets": spec["n_targets"], "feasibility": spec["feas"],
          "category": spec["category"], "blind_leaks": [], "prep_run": {"rc": 0, "timed_out": False, "wall_s": 512.3, "tokens": 201344}}
    if spec["stage"] == "prepared":
        st["events"] = ev
        st["updated"] = ev[-1]["t"]
        jdump(pdir / "status.json", st)
        return
    hist, best = [], None
    t = 140
    for tag, n_ok in spec["history"]:
        n = spec["n_targets"]
        score = round(n_ok / n, 4)
        verdict = "reproduced" if score >= 0.6 else ("partial" if score >= 0.3 else "failed")
        ev.append({"t": ts(t), "text": f"复现 {tag} 开始（{orchestrator.TIERS[tag[0]]['name']}）"})
        t -= 38
        ev.append({"t": ts(t), "text": f"{tag} 结束：{n_ok}/{n} 个目标在容差内 → {verdict}"})
        wall, tok = round(rng.uniform(1500, 2400), 1), rng.randint(250000, 480000)
        hist.append({"tag": tag, "tier": tag[0], "verdict": verdict, "score": score, "n_ok": n_ok, "n": n, "wall_s": wall,
                     "tokens": tok, "timed_out": False, "rerun_ok": True, "hardcode": 0, "sealed_access": False})
        rows = []
        for i in range(n):
            ok = i < n_ok
            ref = round(rng.uniform(0.5, 120), 3)
            got = ref * (1 + (rng.uniform(-0.02, 0.02) if ok else rng.uniform(0.09, 0.3)))
            rows.append({"status": "ok" if ok else "off", "ref": ref, "got": round(got, 4), "abs_err": abs(got - ref),
                         "rel_err": abs(got - ref) / ref, "tol_rel": 0.05, "tol_abs": None, "id": f"T{i + 1}",
                         "quantity": ["气网节点压力", "节点电压幅值", "P2G 耗电功率", "燃气轮机出力", "管道流量"][i % 5] + f"（目标 {i + 1}）",
                         "unit": ["bar", "p.u.", "MW", "MW", "kg/s"][i % 5]})
        sc = {"verdict": verdict, "score": score, "n_ok": n_ok, "n_targets": n, "rows": rows,
              "claims": [{"id": "C1", "statement": "双向转换模型比单向模型更准确地反映气网压力", "metric": "max_error",
                          "paper": {"proposed": 0.8, "baseline": 3.1}, "ours": {"proposed": 1.1, "baseline": 2.9}, "verdict": "supported", "ratio": 0.379}],
              "error": None, "missing": [], "hardcode_hits": [], "tier": tag[0], "round": int(tag[1:]),
              "codex": {"rc": 0, "timed_out": False, "wall_s": wall, "tokens": tok}, "rerun": {"ok": True, "rc": 0, "wall_s": 12.0}, "sealed_access": False}
        d = pdir / "rounds" / tag
        d.mkdir(parents=True, exist_ok=True)
        jdump(d / "score.json", sc)
        (d / "REPORT.md").write_text(f"# 复现报告（{tag}，进行中）\n\n- 已实现双向能量转换的电—气稳态模型；\n- {n_ok}/{n} 个隐藏目标在容差内。\n\n> 演示数据。\n", encoding="utf-8")
        (d / "ASSUMPTIONS.md").write_text("# 假设\n\n| 参数 | 取值 | 理由 |\n|---|---|---|\n| P2G 效率 | 0.6 | 论文 Sec. 2 |\n", encoding="utf-8")
        write_round_figures(d, {"targets": {"claims": []}}, tag, rng)
        if best is None or score > best["score"]:
            best = {"tag": tag, "tier": tag[0], "score": score, "verdict": verdict, "n_ok": n_ok, "n": n}
    ev.append({"t": ts(t - 2), "text": f"复现 {spec['current']} 开始（{orchestrator.TIERS[spec['current'][0]]['name']}）"})
    st.update(stage=spec["stage"], state="running", round=spec["current"], history=hist, best=best, events=ev, updated=ev[-1]["t"])
    jdump(pdir / "status.json", st)


def build_edge(root: Path, rng):
    """Edge cases seen in the real mirror (keys prefixed demo_): prep failure, crash mid-tier, a reset paper with
    a stale summary.json, and a placeholder summary of a paper that never started."""
    def paper(key, title, year, venue, authors, cites, label):
        pdir = root / "papers" / key
        (pdir / "src").mkdir(parents=True, exist_ok=True)
        jdump(pdir / "src" / "meta.json", meta(key, title, year, None, venue, authors, cites, label))
        (pdir / "src" / "paper.md").write_text("FIXTURE PAPER TEXT - MUST NEVER BE SERVED\n")
        return pdir

    # 1. prep failed (agent timed out before writing targets.json)
    d = paper("demo_prep_failed", "Probabilistic multi-energy flow with correlated wind and heat demand (demo)", "2021", "Energy",
              ["A. Author", "B. Author"], 37, "Demo prep failure")
    ev = [{"t": ts(95), "text": "读论文与设定隐藏目标（prep）开始"}, {"t": ts(55), "text": "prep 失败：没有产出 targets.json"}]
    jdump(d / "status.json", {"stage": "prep", "state": "prep_failed", "error": "prep produced no targets.json (agent timed out after 2400 s)",
                              "prep_run": {"rc": 124, "timed_out": True, "wall_s": 2400.0, "tokens": 312000}, "events": ev, "updated": ev[-1]["t"]})

    # 2. orchestrator exception in tier B (state=error, stage stays at the tier)
    d = paper("demo_error_midtier", "Gas network steady-state analysis with compressor stations (demo)", "2019", "IEEE Transactions on Power Systems",
              ["C. Author", "D. Author"], 88, "Demo mid-tier error")
    hist, ev = [], [{"t": ts(240), "text": "读论文与设定隐藏目标（prep）开始"}, {"t": ts(231), "text": "prep 完成：可行性 3，隐藏目标 8 个"}]
    for i, (tag, n_ok) in enumerate((("A1", 1), ("A2", 2))):
        ev.append({"t": ts(229 - 50 * i), "text": f"复现 {tag} 开始（{orchestrator.TIERS['A']['name']}）"})
        verdict = "failed"
        ev.append({"t": ts(190 - 50 * i), "text": f"{tag} 结束：{n_ok}/8 个目标在容差内 → {verdict}"})
        hist.append({"tag": tag, "tier": "A", "verdict": verdict, "score": n_ok / 8, "n_ok": n_ok, "n": 8, "wall_s": 2100.0, "tokens": 300000,
                     "timed_out": False, "rerun_ok": True, "hardcode": 0, "sealed_access": False})
        rows = [{"id": f"T{k + 1}", "quantity": f"节点 {k + 3} 气压", "unit": "bar", "status": "ok" if k < n_ok else ("missing" if k >= 6 else "off"),
                 "ref": None if k >= 6 else round(40 + k * 1.7, 2), "got": None if k >= 6 else round((40 + k * 1.7) * (1.01 if k < n_ok else 1.2), 3),
                 "rel_err": None if k >= 6 else (0.01 if k < n_ok else 0.2), "abs_err": None, "tol_rel": 0.025 if k == 1 else 0.05, "tol_abs": None}
                for k in range(8)]
        rd = root / "papers" / "demo_error_midtier" / "rounds" / tag
        jdump(rd / "score.json", {"verdict": verdict, "score": n_ok / 8, "n_ok": n_ok, "n_targets": 8, "rows": rows, "claims": [],
                                  "error": None, "missing": ["T7", "T8"], "hardcode_hits": [], "tier": "A", "round": i + 1})
        (rd / "REPORT.md").write_text(f"# 复现报告（{tag}）\n\n压缩机模型的参数在论文中缺失，按典型值补充。\n\n> 演示数据。\n", encoding="utf-8")
    ev += [{"t": ts(130), "text": f"复现 B1 开始（{orchestrator.TIERS['B']['name']}）"}, {"t": ts(128), "text": "内部错误：KeyError: 'pipes'"}]
    jdump(d / "status.json", {"stage": "tier B", "state": "error", "round": "B1", "prep_done": True, "n_targets": 8, "feasibility": 3,
                              "category": "gas_flow", "blind_leaks": [], "history": hist,
                              "best": {"tag": "A2", "tier": "A", "score": 0.25, "verdict": "failed", "n_ok": 2, "n": 8},
                              "error": "KeyError: 'pipes'\nTraceback (most recent call last):\n  File \"orchestrator.py\", line 311, in stage_reproduce",
                              "prep_run": {"rc": 0, "timed_out": False, "wall_s": 540.0, "tokens": 190000}, "events": ev, "updated": ev[-1]["t"]})

    # 3. reset for a re-run: status has no history; the old summary.json still shows the previous A1
    d = paper("demo_reset_stale", "Unified energy flow of electricity-heat systems with variable mass flow (demo)", "2022", "Applied Energy",
              ["E. Author", "F. Author"], 54, "Demo reset re-run")
    old_t = ts(400)
    jdump(d / "summary.json", {
        "key": "demo_reset_stale", "meta": {"key": "demo_reset_stale", "label": "Demo reset re-run", "demo": True},
        "status": {"stage": "tier A", "state": "running", "updated": old_t, "feasibility": 4, "n_targets": 7, "category": "heat_flow", "blind_leaks": [],
                   "ies_state": None, "ies_verdict": None, "ies_applicable": None},
        "paper": {"summary_zh": "在变流量运行方式下统一求解电—热耦合能流，热网水力与热力方程联立牛顿迭代。", "method_zh": "变流量电热统一能流牛顿法",
                  "category": "heat_flow", "carriers": ["electric", "heat"], "case_zh": "IEEE 14 节点 + 14 节点热网。",
                  "feasibility": {"score": 4, "data": "mostly", "why_zh": "参数基本完整。", "solver_needs": "none"}, "ies134": None},
        "best": {"tag": "A1", "tier": "A", "score": 0.14, "verdict": "failed", "n_ok": 1, "n": 7}, "best_label": "未看结果的盲复现",
        "targets": [{"id": "T1", "quantity": "旧轮次目标", "status": "off", "ref": 1.0, "got": 2.0, "rel_err": 1.0, "tol_rel": 0.05}],
        "claims": [], "hardcode_hits": [], "history": [{"tag": "A1", "tier": "A", "verdict": "failed", "score": 0.14, "n_ok": 1, "n": 7}],
        "events": [{"t": old_t, "text": "A1 结束：1/7 个目标在容差内 → failed"}], "figures": ["rounds/A1/figures/gone.png"],
        "ies134": None, "ies134_figures": [], "reports": {"REPORT.md": "# 旧报告", "brief.md": "# 编码任务书\n\n（演示）"}, "built": old_t})
    ev = [{"t": ts(12), "text": "重置：按新的提示词重新复现"}]
    jdump(d / "status.json", {"stage": "tier A", "state": "prepared", "prep_done": True, "n_targets": 7, "feasibility": 4, "category": "heat_flow",
                              "history": [], "best": None, "events": ev, "updated": ev[-1]["t"]})

    # 4. placeholder summary (summarize ran before the paper started; no status.json)
    d = paper("demo_placeholder", "Hydraulic-thermal decomposition for meshed district heating (demo)", "2018", "Energy Conversion and Management",
              ["G. Author"], 12, "Demo placeholder")
    jdump(d / "summary.json", {"key": "demo_placeholder", "meta": {"key": "demo_placeholder"},
                               "status": {k: None for k in ("stage", "state", "updated", "feasibility", "n_targets", "category")},
                               "paper": {k: None for k in ("summary_zh", "method_zh", "category", "carriers", "case_zh", "feasibility", "ies134")},
                               "best": {}, "history": [], "events": [], "targets": [], "claims": [], "figures": [], "ies134": None,
                               "reports": {}, "built": ts(0)})


def build_jobs(root: Path):
    up = root / "uploads"
    j1 = "1112090312a1b2"
    d = up / j1
    d.mkdir(parents=True, exist_ok=True)
    key = "zeng2016_bidirectional"
    steps = [{"name": n, "label_zh": l, "state": "done", "started": ts(158 - 2 * i), "ended": ts(157 - 2 * i), "detail": det}
             for i, (n, l, det) in enumerate([("parse", "解析 PDF", "MinerU 解析完成（68 KB 文本）"), ("stage", "登记论文", f"已登记为 {key}"),
                                              ("dispatch", "派发任务", "已在 compute-host 启动编排器（模型 gpt-6.1-sol）"), ("track", "跟踪复现进度", "tier B · running · B1")])]
    steps[-1].update(state="running", ended=None)
    jdump(d / "job.json", {"id": j1, "created": ts(160), "updated": ts(2), "state": "running", "filename": "zeng2016_bidirectional.pdf", "ext": ".pdf",
                           "size": 2483112, "prompt": "复现表 4 的电—气稳态潮流结果，比较双向转换模型与单向模型的气网压力误差，然后在 IES134 上对比 Newton 法。",
                           "model": "gpt-6.1-sol", "model_label": "Codex · GPT-6.1 Sol", "compute_mode": "ssh", "mineru_mode": "ssh", "dry": False, "demo": True,
                           "key": "zeng2016_bidirectional", "error": None, "hint": None, "steps": steps,
                           "log": [{"t": ts(160), "text": "收到文件 zeng2016_bidirectional.pdf（2.37 MB）", "level": "info"}] +
                                  [{"t": s["ended"] or ts(2), "text": f"{s['label_zh']}：{s['detail']}", "level": "info"} for s in steps]})
    j2 = "1112101544c3d4"
    d = up / j2
    d.mkdir(parents=True, exist_ok=True)
    steps = [{"name": n, "label_zh": l, "state": "pending", "started": None, "ended": None, "detail": None}
             for n, l in [("parse", "解析 PDF"), ("stage", "登记论文"), ("dispatch", "派发任务"), ("track", "跟踪复现进度")]]
    steps[0].update(state="failed", started=ts(31), ended=ts(30), detail="MinerU 解析失败（rc=1）：PDF 为扫描件，未检测到文本层")
    jdump(d / "job.json", {"id": j2, "created": ts(32), "updated": ts(30), "state": "failed", "filename": "scan_heat_network_2018.pdf", "ext": ".pdf",
                           "size": 8811520, "prompt": "复现热网水力计算结果。", "model": "gpt-6.1-sol", "model_label": "Codex · GPT-6.1 Sol",
                           "compute_mode": "ssh", "mineru_mode": "ssh", "dry": False, "demo": True, "key": None,
                           "error": "MinerU 解析失败（rc=1）：PDF 为扫描件，未检测到文本层",
                           "hint": "可能是扫描版或加密 PDF。可在本地 OCR/解析后上传 Markdown，或稍后「从此步重试」", "failed_step": "parse", "steps": steps,
                           "log": [{"t": ts(32), "text": "收到文件 scan_heat_network_2018.pdf（8.40 MB）", "level": "info"},
                                   {"t": ts(31), "text": "解析 PDF：开始", "level": "info"},
                                   {"t": ts(30), "text": "解析 PDF失败：MinerU 解析失败（rc=1）：PDF 为扫描件，未检测到文本层", "level": "error"}]})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--force", action="store_true", help="delete OUT first (only if it looks like a fixture root)")
    a = ap.parse_args()
    root = Path(a.out).expanduser().resolve()
    sealed = root.parent / (root.name + "-sealed")
    if root.exists() and any(root.iterdir()):
        if not a.force or not (root / ".ai4r_fixture").exists():
            raise SystemExit(f"{root} is not empty (use --force on a previous fixture root)")
        shutil.rmtree(root)
        if sealed.exists() and (sealed / ".ai4r_fixture").exists():
            shutil.rmtree(sealed)
    (root / "papers").mkdir(parents=True, exist_ok=True)
    sealed.mkdir(parents=True, exist_ok=True)
    (root / ".ai4r_fixture").write_text("generated by make_fixtures.py\n")
    (sealed / ".ai4r_fixture").write_text("generated by make_fixtures.py\n")
    rng = random.Random(20261112)
    for spec in SPECS:
        build_done(root, sealed, spec, rng)
    for spec in RUNNING:
        build_running(root, spec, rng)
    build_edge(root, rng)
    build_jobs(root)
    jdump(root / "sync_state.json", {"last_sync": ts(1), "ok": True, "rc": 0, "changed": 14, "seconds": 3.2, "host": "compute-host", "error": None})
    print(f"fixtures: {len(SPECS) + len(RUNNING) + 4} papers in {root} (matplotlib={'yes' if HAVE_MPL else 'no'}); sealed targets in {sealed}")


if __name__ == "__main__":
    main()
