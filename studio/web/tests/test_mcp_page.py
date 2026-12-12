"""MCP 接入 page (#/mcp) in app.js: install-order sections, client tabs and their generated config snippets.

    python -m pytest -q studio/web/tests/test_mcp_page.py      (from the worktree root)

The client snippets are generated in the browser; this test runs the same generator functions under node (skipped
when node is not installed) and checks that every JSON / TOML snippet parses and carries the right command for each
OS and install route.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent
JS = (WEB / "static" / "v2" / "app.js").read_text(encoding="utf-8")


def mcp_block() -> str:
    a = JS.index("  // the 12 tools of the default contract build")
    b = JS.index("  // 工程问题求解案例")
    return JS[a:b]


def test_sections_in_install_order():
    blk = mcp_block()
    titles = ["这是什么", "下载与安装", "在智能体中配置", "验证与示例", "源码与引用"]
    pos = [blk.index(f'mcpSec({i + 1}, "{t}"') for i, t in enumerate(titles)]
    assert pos == sorted(pos)
    assert 'typeof usageModes === "function" ? usageModes("mcp") : ""' in blk
    assert "引用工程模型库（IES134）算例与数据集" in JS
    assert "工程模型库（IES134）" in blk.split("mcpSec(1,")[0]          # first mention on the page uses the full name
    for bad in ("AI4R", "/Users/", "大陆以外", "境内外"):
        assert bad not in blk, bad


def test_general_tools_before_programming_tools():
    blk = mcp_block()
    ids = re.findall(r'\{ id: "(\w+)", g: "(gen|dev)"', blk)
    assert [i for i, _ in ids][:4] == ["workbuddy", "cherry", "tongyi", "deepseek"]
    groups = [g for _, g in ids]
    assert groups == sorted(groups, key=lambda g: g != "gen")            # every general tool before the programming tools
    names = dict(re.findall(r'\{ id: "(\w+)", g: "\w+", name: "([^"]+)"', blk))
    assert names["tongyi"] == "通义千问" and names["lingma"] == "通义灵码"  # two products, listed separately
    assert {"codebuddy", "trae", "qwen", "kimi", "claude", "cursor", "codex"} <= {i for i, _ in ids}


NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_generated_snippets_parse():
    a = JS.index("  const MCP_OS = ")
    b = JS.index("  const codeBlock = ")
    src = JS[a:b] + """
const out = [];
for (const os of ["posix", "win"]) for (const route of ["venv", "uv"]) {
  const dir = MCP_DIR_DEFAULT[os];
  out.push({ os, route, bin: mcpBin(dir, route, os), steps: mcpSteps(dir, os), clients: mcpClients(dir, route, os) });
}
out.push({ dirs: [mcpDir("/opt/x/", "posix"), mcpDir("/opt/x/p2e-mcp", "posix"), mcpDir("D:\\\\t\\\\", "win"),
  mcpParent("C:\\\\p2e-mcp", "win"), mcpParent("/p2e-mcp", "posix")] });
process.stdout.write(JSON.stringify(out));
"""
    r = subprocess.run([NODE, "-e", src], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data[-1]["dirs"] == ["/opt/x/p2e-mcp", "/opt/x/p2e-mcp", "D:\\t\\p2e-mcp", "C:\\", "/"]
    for case in data[:-1]:
        bin_ = case["bin"]
        if case["route"] == "uv":
            assert bin_ == "p2e-mcp"
        elif case["os"] == "win":
            assert bin_ == "C:\\p2e\\p2e-mcp\\.venv\\Scripts\\p2e-mcp.exe"
        else:
            assert bin_ == "/path/to/p2e-mcp/.venv/bin/p2e-mcp"
        for c in case["clients"]:
            assert c["check"] and c["blocks"], c["id"]
            for label, code in c["blocks"]:
                if code.lstrip().startswith("{"):
                    srv = json.loads(code)["mcpServers"]["p2e"]
                    assert srv["command"] == bin_ and srv["args"] == []
                elif code.startswith("[mcp_servers.p2e]"):
                    t = tomllib.loads(code)["mcp_servers"]["p2e"]
                    assert t["command"] == bin_ and t["tool_timeout_sec"] == 600
        # windows steps use PowerShell, posix steps use unzip
        first = case["steps"][0][1][0][1]
        assert first.startswith("Expand-Archive" if case["os"] == "win" else "unzip")


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
