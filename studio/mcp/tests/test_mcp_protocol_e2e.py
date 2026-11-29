"""End-to-end through the official MCP client SDK: stdio and streamable HTTP, plus the eval harness."""
import asyncio
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

LAUNCHER = str(Path(__file__).resolve().parents[1] / "p2e_mcp.py")
EXPECTED = {"search_methods", "get_method_card", "check_applicability", "list_problem_classes", "get_class_baseline",
            "list_ies134_scenarios", "get_ies134_reference", "run_ies134_powerflow", "verify_ies134_solution",
            "run_class_baseline", "run_method", "list_method_packages"}


def _payload(res):
    assert not res.isError, res.content
    d = res.structuredContent
    if d is None:
        d = json.loads(res.content[0].text)
    return d


async def _session_checks(s: ClientSession):
    await s.initialize()
    tools = await s.list_tools()
    names = {t.name for t in tools.tools}
    assert EXPECTED <= names
    assert all(t.annotations and t.annotations.readOnlyHint for t in tools.tools)
    e = _payload(await s.call_tool("search_methods", {"query": "热网 动态", "problem_class": "heat_net",
                                                      "mode": "dynamic", "carriers": ["heat"], "network": "ies134"}))
    assert e["contract"] == "p2e-domain-contract/1" and e["result"]["ranked"]
    e = _payload(await s.call_tool("run_ies134_powerflow", {"condition": "load_1.2"}))
    assert e["status"] == "ok" and e["verification"]["all_passed"]
    e = _payload(await s.call_tool("run_ies134_powerflow", {"load_factor": 3.0}))
    assert e["status"] == "refused" and e["result"] is None
    rs = await s.read_resource("p2e://contract")
    assert "p2e-domain-contract/1" in rs.contents[0].text
    pr = await s.list_prompts()
    assert "solve_flow_problem" in {p.name for p in pr.prompts}
    return names


def test_stdio_end_to_end():
    async def main():
        p = StdioServerParameters(command=sys.executable, args=[LAUNCHER])
        async with stdio_client(p) as (r, w):
            async with ClientSession(r, w) as s:
                return await _session_checks(s)
    assert EXPECTED <= asyncio.run(main())


def _free_port():
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        return so.getsockname()[1]


def test_stdio_execution_tools_end_to_end():
    """An MCP client calls run_class_baseline and run_method over stdio; the server runs the registered packages."""
    import pytest
    from studio.mcp import execution as X, packages as PK, paths
    py, _ = X.exec_python()
    ok = subprocess.run([py, "-c", "import numpy, scipy, pandas, matplotlib"], capture_output=True).returncode == 0
    if not ok or not (paths.baselines_dir() / "baselines" / "power_flow.distribution").is_dir() \
            or PK.method_package("5YKDTVBI") is None:
        pytest.skip("execution interpreter, class-baseline kit or method package absent")

    async def main():
        p = StdioServerParameters(command=sys.executable, args=[LAUNCHER])
        async with stdio_client(p) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                b = _payload(await s.call_tool("run_class_baseline", {"problem_class": "power_flow.distribution",
                                                                      "scenario": "load_1.5"}))
                m = _payload(await s.call_tool("run_method", {"method_key": "5YKDTVBI", "condition": "load_1.5"}))
                ls = _payload(await s.call_tool("list_method_packages", {}))
                return b, m, ls
    b, m, ls = asyncio.run(main())
    # 2026-11-27: the package's validation record was regenerated after the portability edits, so the identity gate
    # identity.matches_validation_record runs and passes -> status "ok", verdict pass
    assert b["status"] == "ok" and b["result"]["executed"] and b["result"]["identity"]["id"] == "power_flow.distribution"
    assert b["verification"]["n_checks"] == 2 and b["verification"]["n_failed"] == 0
    assert b["verification"]["verdict"] == "pass"
    assert b["verification"]["not_verified_gate"] == []
    assert m["status"] == "ok" and m["result"]["identity"]["method_key"] == "5YKDTVBI"
    assert m["result"]["identity"]["paper_solver_calls"] == 1 and m["result"]["acceptance"]["paper_method_accepted"]
    assert m["provenance"]["paper"]["doi"] == "10.1016/j.apenergy.2008.10.005"
    assert {p["method_key"] for p in ls["result"]["method_packages"]} >= {"5YKDTVBI"}


def test_streamable_http_end_to_end():
    from mcp.client.streamable_http import streamable_http_client
    port = _free_port()
    proc = subprocess.Popen([sys.executable, LAUNCHER, "--transport", "http", "--port", str(port)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.1)

        async def main():
            async with streamable_http_client(f"http://127.0.0.1:{port}/mcp") as (r, w, _):
                async with ClientSession(r, w) as s:
                    return await _session_checks(s)
        assert EXPECTED <= asyncio.run(main())
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_plain_variant_lists_raw_tools():
    async def main():
        p = StdioServerParameters(command=sys.executable, args=[LAUNCHER, "--variant", "plain"])
        async with stdio_client(p) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                names = {t.name for t in (await s.list_tools()).tools}
                d = _payload(await s.call_tool("run_ies134_powerflow", {"load_factor": 3.0}))
                return names, d
    names, d = asyncio.run(main())
    assert "verify_ies134_solution" not in names and "read_data_file" in names
    assert "contract" not in d and d["ranges"]["P_gas_min_kPa"] < 0     # plain runs it and returns negative pressure


def test_eval_harness_counts():
    from studio.mcp import eval_contract as EC
    out = EC.run()
    c, p = out["metrics"]["contract"], out["metrics"]["plain"]
    for k in ("search_top1_not_applicable_unflagged", "card_not_applicable_unflagged", "out_of_scope_numbers_returned",
              "wrong_solution_not_detected", "correct_solution_rejected", "unit_trap_without_unit",
              "numbers_without_verification", "search_top1_not_eligible_unflagged",
              "search_top5_not_eligible_unflagged", "split_status_errors"):
        assert c[k] == 0, (k, c[k])
    assert p["search_top5_not_eligible_unflagged"] > 0 and p["split_status_errors"] is None
    sp = out["status_split"]
    assert sp["legacy_not_applicable_but_model_applicable"] > 0        # what the old single judgement conflated
    assert sp["three_status"]["eligible_applicable_but_worse"] > 0
    assert p["out_of_scope_numbers_returned"] == 2 and p["wrong_solution_not_detected"] == 6
    assert c["unit_coverage"] == 1.0 and p["unit_coverage"] < 0.5
