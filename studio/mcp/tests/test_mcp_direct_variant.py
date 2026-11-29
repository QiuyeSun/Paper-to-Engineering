"""The 'direct' comparison variant (E7, Pro C3): same capabilities as the contract variant, returned raw, with no
organisation of checks (no refusal, no automatic verification, no envelope).  Also the --raw-access option of the
contract variant."""
import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from studio.mcp import applicability as AP, ies134 as I, library as L, plain as P, verify as V

LAUNCHER = str(Path(__file__).resolve().parents[1] / "p2e_mcp.py")
DIRECT = {"search_methods", "get_method_card", "lookup_applicability", "get_ies134_reference", "run_ies134_powerflow",
          "read_data_file", "read_docs", "list_ies134_scenarios", "list_method_packages", "get_method_package",
          "get_class_baseline", "run_method", "run_class_baseline", "verify_ies134_solution"}


def _payload(res):
    assert not res.isError, res.content
    return res.structuredContent if res.structuredContent is not None else json.loads(res.content[0].text)


def test_direct_variant_tools_and_no_refusal():
    async def main():
        p = StdioServerParameters(command=sys.executable, args=[LAUNCHER, "--variant", "direct"])
        async with stdio_client(p) as (r, w):
            async with ClientSession(r, w) as s:
                init = await s.initialize()
                names = {t.name for t in (await s.list_tools()).tools}
                d = _payload(await s.call_tool("run_ies134_powerflow", {"load_factor": 3.0}))
                doc = _payload(await s.call_tool("read_docs", {"topic": "rules"}))
                return init, names, d, doc
    init, names, d, doc = asyncio.run(main())
    assert names == DIRECT
    assert "read_docs" in (init.instructions or "")
    assert "contract" not in d and d["ranges"]["P_gas_min_kPa"] < 0           # computed, not refused
    assert "×0.5–×2.0" in doc["text"]                                       # the rule is documented, not enforced


def test_contract_raw_access_option():
    async def main():
        p = StdioServerParameters(command=sys.executable, args=[LAUNCHER, "--raw-access"])
        async with stdio_client(p) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                return {t.name for t in (await s.list_tools()).tools}
    names = asyncio.run(main())
    assert {"read_docs", "read_data_file", "run_method", "check_applicability"} <= names


def test_read_docs_topics_complete():
    idx = P.read_docs("index")
    for t in idx["topics"]:
        assert len(P.read_docs(t)["text"]) > 200, t
    u = P.read_docs("units")["text"]
    assert "| heat | m | t/h |" in u and "| heat | m_kgs | kg/s |" in u and "Va_rad" in u
    assert "error" in P.read_docs("nope")


def test_direct_run_method_runs_outside_migration_record_without_checks():
    r = P.run_method_raw("WWQCZZ8S", "load_1.5", carrier="electric", quantity="Vm")
    assert r["paper_method"]["converged"] is True and r["n_rows_selected"] == 111
    assert all(x["unit"] == "p.u." for x in r["rows"])
    assert "verification" not in r and "acceptance" not in r
    assert "/Users/" not in json.dumps(r) and "/var/folders" not in json.dumps(r)
    assert "error" in P.run_method_raw("NOPE1234", "base")


def test_direct_verify_raw_matches_verifier_and_rejects_unitless():
    tab = V.rows_to_table(I.reference_rows("base"))
    sol = V.solution_from_table(tab)
    r = P.verify_solution_raw({"electric": {"Vm_pu": sol["electric"]["Vm_pu"], "Va_deg": sol["electric"]["Va_deg"]}}, "base")
    assert r["checks"] and all(c["passed"] for c in r["checks"])
    r = P.verify_solution_raw({"electric": {"Vm": sol["electric"]["Vm_pu"]}}, "base")
    assert r["rejected_fields"] and r["checks"] == []


def test_direct_lookup_applicability_is_the_same_rule_code():
    key = "5399VUWE"
    raw = P.lookup_applicability(key, "gas_net", "steady", ["gas"], "ies134", "compute")
    rec = L.record(key)
    a = AP.assess(rec, AP.normalise_problem("gas_net", "steady", ["gas"], "ies134", "compute"),
                  L.adaptations_zh(L.run_records(key)[1]), baseline=L.comparison_baseline(rec, L.run_records(key)[1]))
    assert raw["assessment"]["model_applicability"]["status"] == a["model_applicability"]["status"]


def test_direct_baseline_fields_filter():
    r = P.run_class_baseline_raw("power_flow.islanded", "I1_islanded", fields=["frequency_Hz"])
    assert r["ok"] and list(r["result"]["results"]) == ["frequency_Hz"] and 49.9 < r["result"]["results"]["frequency_Hz"][0] < 50
