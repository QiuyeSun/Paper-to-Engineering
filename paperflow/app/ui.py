"""Streamlit pages of the reproduction platform (T6).  Start with `ai4r-ui --root DIR` (or
`streamlit run paperflow/app/ui.py -- --root DIR --repo CHECKOUT`; $AI4R_UI_ROOT / $AI4R_REPO work too).

The pages only write requests (DIR/queue), uploads (DIR/uploads), settings (DIR/settings.json) and keys (the local
secrets file outside the repository); the worker runs every step.  Run directories are only read.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import streamlit as st

if __package__ in (None, ""):                      # `streamlit run .../paperflow/app/ui.py`: make the package importable
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from paperflow.app import jobqueue as Q            # noqa: E402
from paperflow.app import paths as PA              # noqa: E402
from paperflow.app import plans as P               # noqa: E402
from paperflow.app import views as V               # noqa: E402
from paperflow.app.worker import HUMAN_CHOICES     # noqa: E402

PAGES = ("总览", "论文", "提取与缺项", "人工审核", "科学问题", "运行与进度", "结果", "设置")


def _args():
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--root", default=os.environ.get("AI4R_UI_ROOT"))
    ap.add_argument("--repo", default=os.environ.get("AI4R_REPO"))
    a, _ = ap.parse_known_args(sys.argv[1:])
    return a


@st.cache_resource
def _root(root_arg: str, repo_arg: str):
    repo = PA.find_repo(repo_arg or None)
    return PA.Root(root_arg, repo), repo


def submit(root, rtype, **kw):
    Q.submit(root, rtype, **kw)
    st.toast("请求已提交，工作进程会在几秒内处理")


def job_label(j) -> str:
    return f"{j['id']} · {j.get('title')} · {V.JOB_STATE_ZH.get(j.get('state'), j.get('state'))}"


def pick_job(root, kinds=None, key="job"):
    st.button("刷新", key=f"refresh_{key}", help="重新读取任务记录")
    jobs = [j for j in Q.list_jobs(root) if kinds is None or j.get("kind") in kinds]
    if not jobs:
        st.info("还没有任务。到“论文”页选择或上传论文后开始。")
        return None
    ids = [j["id"] for j in jobs]
    want = st.session_state.get("focus_job")
    idx = ids.index(want) if want in ids else 0
    jid = st.selectbox("任务", ids, index=idx, format_func=lambda i: job_label(next(j for j in jobs if j["id"] == i)),
                       key=key)
    st.session_state["focus_job"] = jid
    return Q.load_job(root, jid)


def mock_banner(job):
    if (job or {}).get("params", {}).get("backend") == "mock":
        st.warning(P.MOCK_NOTE)


# ============================================================================================ pages
def page_overview(root, repo):
    st.header("AI4R-IES134 论文复现平台")
    st.write("流程：上传或选择论文 → 提取方法与参数、列出缺项 → 人工审核 → 智能体编写代码 → 原算例评价 → "
             "IES134 迁移验证 → 下载报告、图和结果包。每一步都是可续跑的命令；失败时显示原因，可以从失败的那一步重试。")
    caps = V.platform_caps()
    (st.success if caps["level"] == "full" else st.info if caps["level"] == "dev" else st.warning)(caps["text"])
    hb = Q.worker_status(root)
    if hb.get("alive"):
        cur = hb.get("current") or {}
        st.caption(f"工作进程运行中（pid {hb.get('pid')}，{hb.get('updated')}）" +
                   (f"：正在执行 {cur.get('job')} / {cur.get('step')}" if cur else "：空闲"))
    else:
        st.error("工作进程没有运行：任务不会推进。请用 `ai4r-ui --root ...` 启动（它会同时启动工作进程），"
                 "或单独运行 `python -m paperflow.app.worker --root " + str(root.path) + "`。")
    st.caption(f"任务目录：{root.path} ｜ 代码仓库：{repo}")
    jobs = Q.list_jobs(root)
    if jobs:
        st.subheader("任务")
        st.dataframe([{"任务": j["id"], "类型": j["kind"], "标题": j.get("title"),
                       "状态": V.JOB_STATE_ZH.get(j.get("state"), j.get("state")),
                       "当前步骤": (j["steps"][Q.current_index(j)]["label"] if Q.current_index(j) is not None else "—"),
                       "智能体": j.get("params", {}).get("backend"), "创建": j.get("created")} for j in jobs],
                     hide_index=True, width="stretch")
    reqs = [r for r in Q.handled_requests(root, 8) if not r.get("ok")]
    if reqs:
        with st.expander(f"最近被拒绝的请求（{len(reqs)}）"):
            for r in reqs:
                st.write(f"{r.get('at')} {r.get('type')}：{r.get('error')}")


def page_paper(root, repo):
    st.header("论文：上传或选择")
    regs = V.registered_papers(repo)
    st.write("复现需要“已登记的论文包”（policy.yaml：方法组件、工况、阈值、判定规则，由协调者登记）。"
             "未登记的论文可以完成解析和参数提取，但不能直接复现。")
    if regs:
        st.dataframe([{"论文包": r["paper_id"], "题目": r["title"], "规则版本": r["policy_version"],
                       "运行类型": r["run_type"]} for r in regs], hide_index=True, width="stretch")
    src_kind = st.radio("论文来源", ("上传文件", "从本地文献包选择", "已上传的文件"), horizontal=True)
    source = None
    if src_kind == "上传文件":
        files = st.file_uploader("拖拽或选择文件：PDF，或 MinerU 解析结果（zip，含 content_list.json / full.md）",
                                 type=["pdf", "zip", "json", "md"], accept_multiple_files=True)
        who = st.text_input("上传人", value=root.settings().get("reviewer") or "")
        sig = [(f.name, f.size) for f in files or []]
        if files and st.button("保存上传", disabled=sig == st.session_state.get("upload_sig")):
            st.session_state["upload_sig"] = sig
            try:
                meta = V.save_upload(root, [(f.name, f.getvalue()) for f in files], who)
                st.session_state["upload_id"] = meta["id"]
                st.success(f"已保存 {len(meta['files'])} 个文件：{meta['id']}")
            except ValueError as e:
                st.error(str(e))
        if st.session_state.get("upload_id"):
            source = {"kind": "upload", "dir": str(root.uploads / st.session_state["upload_id"]),
                      "upload_id": st.session_state["upload_id"]}
    elif src_kind == "从本地文献包选择":
        lit = root.literature_dir()
        papers = V.library_papers(lit)
        if not papers:
            st.info("没有找到文献包（在“设置”里填写文献包目录）。")
        else:
            pid = st.selectbox("文献包中的论文", [p["id"] for p in papers],
                               format_func=lambda i: next(f"{p['id']} · {p['title']} ({p['mineru']})"
                                                          for p in papers if p["id"] == i))
            p = next(p for p in papers if p["id"] == pid)
            source = {"kind": "library", "dir": p["dir"], "paper": pid}
    else:
        ups = V.uploads(root)
        if ups:
            uid = st.selectbox("已上传", [u["id"] for u in ups], format_func=lambda i: next(
                f"{u['id']} · {', '.join(f['name'] for f in u['files'])}" for u in ups if u["id"] == i))
            source = {"kind": "upload", "dir": str(root.uploads / uid), "upload_id": uid}
        else:
            st.info("还没有上传。")
    if source is None:
        return
    st.subheader("开始")
    opts = [r["paper_id"] for r in regs] + ["（未登记）"]
    default = source.get("paper") if source.get("paper") in opts else (opts[0] if regs else opts[-1])
    pid = st.selectbox("对应的论文包", opts, index=opts.index(default))
    pid = None if pid == "（未登记）" else pid
    s = root.settings()
    st.caption(f"智能体：{s['backend']}（模型 {s['model']}，档位 {s['effort']}；在“设置”中更改）")
    if s["backend"] == "mock":
        st.info(P.MOCK_NOTE)
    c1, c2 = st.columns(2)
    if c1.button("① 开始提取（列出缺项）", width="stretch"):
        submit(root, "create", job={"kind": "extract", "title": f"提取 {pid or '未登记论文'}",
                                    "params": {"paper_id": pid, "source": source}})
    if c2.button("② 开始复现（已登记输入 → 原算例 → IES134）", width="stretch", disabled=pid is None):
        submit(root, "create", job={"kind": "repro", "title": f"复现 {pid}",
                                    "params": {"paper_id": pid, "source": source}})


def page_extract(root, repo):
    st.header("提取结果与缺项")
    job = pick_job(root, key="job_extract")
    if not job:
        return
    mock_banner(job)
    steps = {s["name"]: s for s in job["steps"]}
    sp = steps.get("stage_paper", {}).get("result") or {}
    if sp.get("details"):
        d = sp["details"]
        st.write(f"论文文件：{', '.join(d.get('files') or [])}" +
                 (f"；解析版本与已登记论文 {', '.join(d['registered_match'])} 一致" if d.get("registered_match") else ""))
    rd = steps.get("read", {}).get("result") or {}
    if rd:
        st.subheader("参数表（paperflow.read）")
        det = rd.get("details") or {}
        st.write(rd.get("message"))
        v = det.get("validation") or {}
        if v:
            st.write(f"确定性校验：错误 {v.get('n_errors')}，警告 {v.get('n_warnings')}，缺失 {v.get('n_missing')}，"
                     f"候选 {v.get('n_candidates')}；错误类型 {v.get('error_codes')}")
        if det.get("score"):
            st.write(f"对照整理者参考表的打分：{det['score']}")
        if job["params"].get("backend") == "mock":
            st.caption("模拟提取回放的是仓库里的 S8 测试样例（引文截短到 40 字），所以引文校验会报错；真实智能体的提取不受此影响。")
        miss = V.extraction_missing((job.get("ctx") or {}).get("paper_params") or {})
        if miss:
            st.write(f"提取时标为缺失的参数（{len(miss)} 项：缺什么、在哪里可能找到）：")
            st.dataframe([{"参数": m["key"], "可能出处": m["where"], "说明": m["why"]} for m in miss],
                         hide_index=True, width="stretch")
    ch = steps.get("chained") or {}
    chd = (ch.get("result") or {}).get("details") or {}
    if chd.get("states"):
        st.subheader("按提取结果组装原算例")
        (st.error if ch.get("state") == "blocked" else st.success)(ch.get("message") or "")
        st.dataframe(chd["states"], hide_index=True, width="stretch")
        led = V.ledger_summary(PA.read_json(Path(chd["ledger_draft"]))) if chd.get("ledger_draft") else {}
        if led.get("present"):
            st.write(f"由提取结果生成的输入账本草稿（{led['n_entries']} 项）：", led["counts_zh"])
            st.dataframe([{k: v for k, v in r.items() if not k.startswith("_")} for r in led["notable"]],
                         hide_index=True, width="stretch", height=320)
    run = V.job_run_dir(root, job)
    if run is not None:
        led = V.ledger_view(run)
        if led.get("present"):
            st.subheader(f"输入账本（{led['mode']}，{led['n_entries']} 项）")
            st.write("按状态计数：", led["counts_zh"])
            st.caption("下表只列不是“原文直接给出/推导”的项：缺失、标定、假设（登记区间）、从图读取。")
            st.dataframe([{k: v for k, v in r.items() if not k.startswith("_")} for r in led["notable"]],
                         hide_index=True, width="stretch", height=360)
            if led.get("approved"):
                st.success(f"账本已批准：{led['approved']}")
    if job["kind"] == "extract" and ch.get("state") == "blocked":
        st.subheader("处理缺项")
        st.write("两条路：A）由人从论文图上读数，填写图读数表（ai4r-s9-figure-sheet/1，确认人必须是人）后重试；"
                 "B）改用已登记的金标准输入（整理者从论文和学位论文整理、已审核的输入账本 A0）开始复现。")
        sheet = st.file_uploader("A）上传图读数表 JSON", type=["json"], key="sheet")
        if sheet is not None and st.button("用图读数表重试建立运行"):
            p = root.uploads / f"sheet_{job['id']}_{PA.new_id('')}.json"
            PA.atomic_write(p, sheet.getvalue())
            submit(root, "retry", job_id=job["id"], step="chained", ctx={"figure_sheet": str(p)})
        if st.button("B）用已登记输入开始复现", disabled=not job["params"].get("paper_id")):
            submit(root, "create", job={"kind": "repro", "title": f"复现 {job['params']['paper_id']}（已登记输入）",
                                        "params": {"paper_id": job["params"]["paper_id"],
                                                   "source": job["params"].get("source"),
                                                   "from_extract": job["id"]}})


def human_form(root, job, step):
    what = step["spec"]["what"]
    st.subheader(step["label"])
    if step.get("message"):
        (st.error if "拒绝" in step["message"] else st.info)(step["message"])
    for b in step.get("blockers") or []:
        st.write(f"- [{b.get('kind')}] {b.get('message')}")
    labels = {"approve": "批准", "approve_with_findings": "已逐条查看检查发现，仍批准", "reject": "退回修改",
              "keep": "保留（keep）", "park": "搁置（park）"}
    if what == "g4":
        labels["reject"] = "否决（reject）"
    choices = list(HUMAN_CHOICES[what])
    with st.form(f"form_{job['id']}_{step['name']}"):
        rev = st.text_input("审阅人姓名（登记在审批记录中）", value=root.settings().get("reviewer") or "")
        choice = st.radio("决定", choices, format_func=lambda c: labels.get(c, c), horizontal=True)
        notes = st.text_area("意见（退回时必填；智能体会读到退回理由，不要写论文结果数值）") if what == "card" else ""
        if st.form_submit_button("提交决定"):
            submit(root, "decide", job_id=job["id"], step=step["name"], reviewer=rev,
                   decision={"choice": choice, "notes": notes})
            import time as _t
            _t.sleep(2.5)                                  # the worker polls every second: show its result
            st.rerun()


def page_review(root, repo):
    st.header("人工审核")
    st.write("方法卡、输入账本和 G4 决定由人审核。提交后，工作进程调用 `paperflow.repro approve` 写入现有审批记录"
             "（审阅人和日期在运行目录的审批记录里，决定时间在任务记录里）。")
    job = pick_job(root, kinds=("repro",), key="job_review")
    if not job:
        return
    mock_banner(job)
    run = V.job_run_dir(root, job)
    i = Q.current_index(job)
    cur = job["steps"][i] if i is not None else None
    if run is not None:
        with st.expander("方法卡（智能体从论文写出）", expanded=bool(cur and cur["spec"].get("what") == "card")):
            cv = V.card_view(run)
            if cv.get("present"):
                st.dataframe(cv["components"], hide_index=True, width="stretch")
                st.dataframe(cv["claims"], hide_index=True, width="stretch")
                if cv.get("declared_choices"):
                    st.json(cv["declared_choices"], expanded=False)
            else:
                st.write("还没有方法卡。")
        with st.expander("输入账本（缺项、标定与假设）", expanded=bool(cur and cur["spec"].get("what") == "ledger")):
            led = V.ledger_view(run)
            if led.get("present"):
                st.write(led["counts_zh"])
                st.dataframe([{k: v for k, v in r.items() if not k.startswith("_")} for r in led["notable"]],
                             hide_index=True, width="stretch", height=300)
    if cur is not None and cur["kind"] == "human" and cur["state"] == "waiting":
        human_form(root, job, cur)
    elif cur is not None and cur["kind"] == "human" and cur.get("decision"):
        st.info("决定已提交，等待工作进程执行审批命令。")
    else:
        st.write("当前没有等待审核的步骤。")
    done = [s for s in job["steps"] if s["kind"] == "human" and s.get("state") == "passed"]
    if done:
        st.subheader("已记录的决定")
        st.dataframe([{"步骤": s["label"], "决定": s["decision"]["choice"], "审阅人": s["decision"]["reviewer"],
                       "决定时间（UTC）": s["decision"]["decided_utc"], "意见": s["decision"].get("notes")}
                      for s in done if s.get("decision")], hide_index=True, width="stretch")


def page_questions(root, repo):
    st.header("需要人工判断的科学问题")
    regs = [r["paper_id"] for r in V.registered_papers(repo)]
    if not regs:
        st.info("没有已登记的论文包。")
        return
    pid = st.selectbox("论文包", regs)
    qs = V.questions(pid)
    if not qs:
        st.info("该论文包没有登记的科学问题。")
        return
    st.caption("这里只记录决定（审阅人、时间、选项、意见），不会自动改变已登记的规则；"
               "决定若要求改规则，按版本升级登记，旧结果保留。")
    dec = V.question_decisions(root, pid)
    for q in qs:
        with st.expander(f"{q['id']} {q['title']}" + ("（已有决定）" if dec.get(q["id"]) else "")):
            st.write(q["text"])
            st.caption(f"影响：{q.get('affects')}")
            for d in dec.get(q["id"]) or []:
                st.write(f"- {d['at']} {d['reviewer']}：{d['choice']}  {d.get('notes') or ''}")
            with st.form(f"q_{pid}_{q['id']}"):
                rev = st.text_input("审阅人", value=root.settings().get("reviewer") or "", key=f"qr_{q['id']}")
                ch = st.radio("决定", q["options"], key=f"qc_{q['id']}")
                nt = st.text_area("意见与依据", key=f"qn_{q['id']}")
                if st.form_submit_button("记录决定"):
                    submit(root, "question", paper_id=pid, qid=q["id"], choice=ch, notes=nt, reviewer=rev)


def render_timeline(root, job):
    rows = V.timeline(root, job)
    st.write(f"任务状态：**{V.JOB_STATE_ZH.get(job.get('state'), job.get('state'))}**　（更新 {job.get('updated')}）")
    st.dataframe([{"": r["icon"], "#": r["i"], "步骤": r["label"], "状态": r["state_zh"], "尝试": r["attempts"],
                   "退出码": r["rc"], "耗时(s)": r["wall_s"], "说明": (r["message"] or "")[:160]} for r in rows],
                 hide_index=True, width="stretch", height=min(40 + 35 * len(rows), 760))
    for r in rows:
        if r["state"] in ("failed", "blocked", "interrupted", "waiting", "running") or (r["current"] and r["attempts"]):
            box = {"failed": st.error, "blocked": st.warning, "interrupted": st.warning}.get(r["state"], st.info)
            box(f"{r['icon']} 第 {r['i']} 步「{r['label']}」{r['state_zh']}：\n\n{V.failure_text(r)}")
            if r["out"] or r["err"]:
                with st.expander(f"第 {r['i']} 步日志（命令：{r['argv'][:300]}）"):
                    st.code(Q.tail(Path(r["out"]), 3000) if r["out"] else "", language="text")
                    st.code(Q.tail(Path(r["err"]), 3000) if r["err"] else "", language="text")
            if r["can_retry"]:
                if st.button(f"从第 {r['i']} 步「{r['label']}」重试", key=f"retry_{job['id']}_{r['i']}_{r['attempts']}"):
                    submit(root, "retry", job_id=job["id"], step=r["name"])
            if r["name"].startswith("select") and r["state"] in ("failed", "blocked"):
                if st.button("添加一轮修复（智能体按去掉结果数值的反馈修改代码）", key=f"repair_{job['id']}_{r['i']}"):
                    submit(root, "extend", job_id=job["id"], what="repair")
            if r["state"] == "waiting":
                st.write("→ 到“人工审核”页提交决定。")


def page_progress(root, repo):
    st.header("运行与进度")
    job = pick_job(root, key="job_progress")
    if not job:
        return
    mock_banner(job)
    auto = st.toggle("每 3 秒自动刷新", value=True)

    @st.fragment(run_every=3 if auto else None)
    def live():
        j = Q.load_job(root, job["id"]) or job
        render_timeline(root, j)
    live()
    c1, c2 = st.columns(2)
    if c1.button("取消该任务", disabled=job.get("state") in ("done", "cancelled")):
        submit(root, "cancel", job_id=job["id"])
    with c2.expander("任务记录（job.json）"):
        st.json({k: v for k, v in job.items() if k != "steps"}, expanded=False)


def page_results(root, repo):
    st.header("结果")
    runs = V.list_runs(root)
    if not runs:
        st.info("还没有运行目录。可在“设置”里加入只读的已完成运行目录。")
        return
    st.subheader("运行比较表")
    st.dataframe(V.comparison_rows(runs), hide_index=True, width="stretch")
    rid = st.selectbox("查看运行", [r["dir"] for r in runs],
                       format_func=lambda d: next(f"{r['run_id']}{'（只读）' if r['readonly'] else ''}"
                                                  for r in runs if r["dir"] == d))
    rd = Path(rid)
    bi = V.build_info(rd)
    st.caption(f"输入方式：{bi.get('mode')}；运行类型：{V.run_type_zh(bi)}")
    for tgt, name in (("original", "原算例"), ("ies134", "IES134")):
        vs = V.verdict_summary(V.verdict_of(rd, tgt))
        st.subheader(name)
        if not vs.get("present"):
            st.write("尚无评价结果。")
            continue
        ok = vs["validation_status"] == "PASS"
        (st.success if ok else st.error)(f"检查：{vs['validation_zh']}；结论：{vs['conclusion_zh']}（{vs['conclusion']}）")
        if vs.get("reasons"):
            st.write("依据：", "；".join(map(str, vs["reasons"])))
        st.dataframe(vs["tiers"], hide_index=True, width="stretch")
        if vs["fails"]:
            st.write("未通过的检查：")
            st.dataframe(vs["fails"], hide_index=True, width="stretch")
        if tgt == "ies134":
            states = V.ies134_states(rd)
            if states:
                st.write("IES134 各工况（NA = 该工况未评价或不适用）：")
                st.dataframe(states, hide_index=True, width="stretch")
    pk = [p for p in V.packages(rd)]
    st.subheader("结果包与图（数值只来自结果包）")
    if pk:
        st.dataframe([{k: v for k, v in p.items() if k != "dir"} for p in pk], hide_index=True,
                     width="stretch")
        have = [p for p in pk if p.get("dir")]
        if have:
            name = st.selectbox("结果包", [p["name"] for p in have])
            pdir = Path(next(p["dir"] for p in have if p["name"] == name))
            draw_package(pdir)
            st.download_button("下载所选结果包（zip）", V.package_zip_bytes([pdir]), file_name=f"{rd.name}_{name}.zip")
            st.download_button("下载全部结果包（zip）", V.package_zip_bytes([Path(p["dir"]) for p in have]),
                               file_name=f"{rd.name}_packages.zip")
    rep = rd / "result" / "report.json"
    if rep.is_file():
        st.download_button("下载报告 report.json", rep.read_bytes(), file_name=f"{rd.name}_report.json")
    st.download_button("下载简明结论（中文 Markdown）", V.summary_markdown(rd).encode("utf-8"),
                       file_name=f"{rd.name}_summary_zh.md")
    for job in Q.list_jobs(root):
        if (job.get("ctx") or {}).get("run") == rd.name:
            dl = root.job_dir(job["id"]) / "out" / "downloads"
            figs = root.job_dir(job["id"]) / "out" / "figures"
            if figs.is_dir():
                st.subheader("作图结果（paperflow.app.tasks plot）")
                for png in sorted(figs.rglob("*.png")):
                    st.image(str(png), caption=png.relative_to(figs).as_posix())
            pl = next((s for s in job["steps"] if s["name"] == "plot"), None)
            if pl and (pl.get("result") or {}).get("details", {}).get("not_drawn"):
                st.caption("未作的图：" + "；".join(f"{x['figure']}：{x['reason']}"
                                                  for x in pl["result"]["details"]["not_drawn"]))
            if dl.is_dir():
                for f in sorted(dl.iterdir()):
                    st.download_button(f"下载 {f.name}", f.read_bytes(), file_name=f"{rd.name}_{f.name}",
                                       key=f"dl_{job['id']}_{f.name}")


def draw_package(pdir: Path):
    import altair as alt
    import pandas as pd
    conv = V.convergence_series(pdir)
    if conv:
        df = pd.DataFrame([{"series": k, "iteration": it, "abs_value": max(v, 1e-16)} for k, pts in conv.items()
                           for it, v in pts])
        st.altair_chart(alt.Chart(df).mark_line(point=True).encode(
            x=alt.X("iteration:Q", title="迭代"), y=alt.Y("abs_value:Q", scale=alt.Scale(type="log"),
                                                          title="|残差|"),
            color=alt.Color("series:N", title="量")).properties(height=300, title="收敛过程（convergence_history.csv）"),
            width="stretch")
    nq = V.node_quantities(pdir)
    if nq:
        keys = sorted(nq, key=lambda k: (str(k[0]), str(k[1])))
        k = st.selectbox("节点结果", keys, format_func=lambda k: f"{k[0]} · {k[1]} [{k[2]}]")
        df = pd.DataFrame([{"节点": e, "值": v} for e, v in nq[k]])
        st.altair_chart(alt.Chart(df).mark_bar().encode(x=alt.X("节点:N", sort=None), y="值:Q").properties(
            height=260, title=f"{k[0]} {k[1]} [{k[2]}]（results_nodes.csv）"), width="stretch")


def page_settings(root, repo):
    st.header("设置")
    caps = V.platform_caps()
    st.info(caps["text"])
    s = root.settings()
    with st.form("settings"):
        st.subheader("模型渠道")
        backend = st.selectbox("智能体后端", PA.BACKENDS, index=PA.BACKENDS.index(s["backend"]),
                               help="mock：回放已登记的固定输出，不调用模型；codex / claude / opencode：真实智能体，需要对应的命令行工具和密钥")
        chans = V.model_channels(repo)
        provs = [c["provider"] for c in chans] or ["openai"]
        provider = st.selectbox("模型提供方", provs, index=provs.index(s["provider"]) if s["provider"] in provs else 0)
        model = st.text_input("模型（auto = 按登记表探测第一个可用模型）", value=s["model"])
        effort = st.selectbox("推理档位", ("low", "medium", "high"), index=("low", "medium", "high").index(s["effort"])
                              if s["effort"] in ("low", "medium", "high") else 0)
        st.subheader("计算环境")
        cpy = st.text_input("计算用 Python（运行流水线命令和评价子进程；空 = 工作进程自身）", value=s["compute_python"])
        sealed = st.text_input("封存数据目录 AI4R_S9_SEALED（只传给评价程序，界面不读取）", value=s["sealed_dir"])
        demo = st.text_input("IES134 Demo 目录 IES134_DEMO_DIR（仓库没有 legacy/demo_mef 时）", value=s["demo_dir"])
        lit = st.text_input("文献包目录（papers/<id>/mineru4）", value=s["literature_dir"])
        mineru = st.text_input("MinerU 命令（PDF 解析；空 = PATH 上的 mineru）", value=s["mineru_cmd"])
        ro = st.text_area("只读的已完成运行目录（每行一个，结果页只读取）", value="\n".join(s["readonly_runs"]))
        rev = st.text_input("默认审阅人", value=s["reviewer"])
        tmo = st.number_input("智能体会话时限（秒）", value=int(s["session_timeout_s"]), min_value=60, step=60)
        if st.form_submit_button("保存设置"):
            try:
                root.save_settings({"backend": backend, "provider": provider, "model": model, "effort": effort,
                                    "compute_python": cpy.strip(), "sealed_dir": sealed.strip(),
                                    "demo_dir": demo.strip(), "literature_dir": lit.strip(),
                                    "mineru_cmd": mineru.strip(), "reviewer": rev.strip(),
                                    "readonly_runs": [x.strip() for x in ro.splitlines() if x.strip()],
                                    "session_timeout_s": int(tmo)})
                st.success("已保存（新任务使用新的智能体设置；计算环境设置在下一步开始时生效）")
            except PA.RootError as e:
                st.error(str(e))
    st.subheader("API 密钥")
    st.write(f"密钥只保存在本机环境变量或本机文件 `{PA.secrets_file()}`（不在仓库、不在任务目录，权限 600），"
             "只传给智能体会话。界面不显示密钥内容。")
    names = sorted({k for c in V.model_channels(repo) for k in c["key_env"]})
    stat = PA.key_status(names)
    st.dataframe([{"变量": n, "状态": stat[n] or "未设置"} for n in names], hide_index=True, width="stretch")
    with st.form("secret"):
        name = st.selectbox("变量", names or ["OPENAI_API_KEY"])
        val = st.text_input("密钥（留空并保存 = 删除文件中的这一项）", type="password")
        if st.form_submit_button("保存密钥"):
            try:
                p = PA.save_secret(name, val.strip() or None, repo=repo, root=root.path)
                st.success(f"已写入 {p}")
            except PA.RootError as e:
                st.error(str(e))


def main():
    st.set_page_config(page_title="AI4R 论文复现平台", page_icon="🔬", layout="wide")
    a = _args()
    if not a.root:
        st.error("没有任务目录：用 `ai4r-ui --root <目录>` 启动，或设置 AI4R_UI_ROOT。")
        st.stop()
    try:
        root, repo = _root(a.root, a.repo or "")
    except PA.RootError as e:
        st.error(str(e))
        st.stop()
    page = st.sidebar.radio("页面", PAGES, key="page")
    st.sidebar.caption(V.platform_caps()["text"])
    hb = Q.worker_status(root)
    st.sidebar.caption("工作进程：" + ("运行中" if hb.get("alive") else "未运行"))
    {"总览": page_overview, "论文": page_paper, "提取与缺项": page_extract, "人工审核": page_review,
     "科学问题": page_questions, "运行与进度": page_progress, "结果": page_results, "设置": page_settings}[page](root, repo)


main()
