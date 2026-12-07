---
domain:
- multi-modal
tags:
- AI4R
- IES134
- 综合能源系统
license: Apache License 2.0
deployspec:
  entry_file: app.py
---
# Paper-to-Engineering（只读演示版）

Paper-to-Engineering · 大语言模型驱动的多智能体电力系统自主分析框架。本空间是 Paper-to-Engineering 网站的公开只读快照：论文库、复现结果、横向比较、评测规则、平台框架与工程案例回放均可浏览；上传、提交、追问与计算功能已关闭。

- 运行方式：`python app.py`（仅用 Python 标准库），监听 7860 端口，读取同目录 `snapshot.zip`。
- 打开后进入 `/v2/` 页面；任何写操作返回“只读演示版，不支持提交”。
- 数据停在快照导出时刻，网站更新后重新导出并替换 `snapshot.zip`。
