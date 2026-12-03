"""The downloadable p2e-mcp bundle (studio/web/tools/build_mcp_bundle.py): built once into a temp dir from this data
root, then checked for its content rules and run from the unzipped folder without any workspace configuration."""
import json
import os
import re
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

from studio.mcp import __version__, execution as X, paths

TOOLS_DIR = paths.REPO / "studio" / "web" / "tools"
ROOT = "p2e-mcp"
REGION = re.compile(r"大陆以外|境外|境内外|海外作者|国外作者|国内作者|外国作者|作者地区|团队论文")


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    sys.path.insert(0, str(TOOLS_DIR))
    import build_mcp_bundle as B
    out = tmp_path_factory.mktemp("mcp_bundle")
    meta = B.build(paths.data_root(), X.method_packages_dir(), out)
    z = zipfile.ZipFile(out / "p2e-mcp.zip")
    names = [n[len(ROOT) + 1:] for n in z.namelist() if not n.endswith("/")]
    ext = tmp_path_factory.mktemp("mcp_bundle_x")
    z.extractall(ext)
    yield {"B": B, "out": out, "meta": meta, "zip": z, "names": names, "dir": ext / ROOT}
    z.close()


def test_build_record_matches_zip(bundle):
    meta, out = bundle["meta"], bundle["out"]
    rec = json.loads((out / "p2e-mcp.json").read_text(encoding="utf-8"))
    assert rec == meta
    zp = out / "p2e-mcp.zip"
    assert rec["bytes"] == zp.stat().st_size and rec["sha256"] == bundle["B"].pc.sha256_file(zp)
    assert rec["version"] == __version__ and rec["files"] == len(bundle["names"]) and rec["tools"] == 12
    assert rec["entry"] == "p2e-mcp" and rec["ies134_data"] is True and rec["mcp_sdk"] == "mcp>=1.30,<2"
    assert rec["data_dir"] == "p2e-mcp/data" and rec["packages_dir"] == "p2e-mcp/method_packages"
    assert rec["bytes"] < 60 * 1024 * 1024, rec["bytes"]           # practical download size (no caches)


def test_rescan_finds_nothing(bundle):
    assert bundle["B"].verify_zip(bundle["out"] / "p2e-mcp.zip", bundle["B"].config_secrets()) == []


def test_layout_and_exclusions(bundle):
    names, B = set(bundle["names"]), bundle["B"]
    for f in ("pyproject.toml", "README.md", "LICENSE", "NOTICE", "MANIFEST.sha256", "requirements-exec.txt",
              "licenses/LICENSE.MATPOWER", "p2e_mcp/server.py", "p2e_mcp/__main__.py",
              "p2e_mcp/exec_drivers/baseline_driver.py", "p2e_mcp/na_cause_overrides.json",
              "data/kit/ies134/case_ies134_abc1.json", "data/kit/ies134/reference/results.csv",
              "data/kit/ies134/iescore/__init__.py", "data/kit_baselines_20261121/ies134kit.py",
              "data/solver/library/methods.jsonl", "data/solver/library/baselines.json"):
        assert f in names, f
    # code: every module of studio/mcp except the checkout-only ones, nothing else
    want = {f"p2e_mcp/{p.name}" for p in (paths.PKG).glob("*.py") if p.name not in B.CODE_SKIP}
    assert {n for n in names if re.fullmatch(r"p2e_mcp/[^/]+\.py", n)} == want
    assert not any(n.startswith(("p2e_mcp/tests", "studio/")) for n in names)
    for n in names:
        assert not B.denied(n), n
        assert n.split("/")[0] in ("p2e_mcp", "data", "method_packages", "licenses") or "/" not in n, n
    assert "data/solver/library/wos_pool.jsonl" not in names
    assert not any("/cache/" in n or "/figures/" in n or n.endswith("paper.md") for n in names if n.startswith("data/"))
    assert not any(n.startswith("data/papers/") and not re.search(
        r"/(summary\.json|ies134/(ies134_results\.json|ADAPTATION\.md|REPORT_IES134\.md))$", n) for n in names)
    # every library method has its run record; every class baseline its entry and validation record
    keys = [json.loads(ln)["key"] for ln in (bundle["dir"] / "data/solver/library/methods.jsonl").read_text(
        encoding="utf-8").splitlines() if ln.strip()]
    assert keys and all(f"data/papers/{k}/summary.json" in names for k in keys
                        if (paths.papers_dir() / k / "summary.json").is_file())
    for d in (paths.baselines_dir() / "baselines").iterdir():
        if (d / "baseline.py").is_file():
            assert f"data/kit_baselines_20261121/baselines/{d.name}/baseline.py" in names
            assert f"data/kit_baselines_20261121/baselines/{d.name}/validation.json" in names


def test_method_packages_match_their_registration(bundle):
    d = bundle["dir"] / "method_packages"
    pkgs = sorted(p.parent.name for p in d.glob("*/method.json"))
    assert pkgs and pkgs == sorted(p.parent.name for p in X.method_packages_dir().glob("*/method.json"))
    B = bundle["B"]
    for k in pkgs:
        reg = json.loads((d / k / "method.json").read_text(encoding="utf-8"))["files"]
        for rel, h in reg.items():
            assert B.pc.sha256_file(d / k / rel) == h, (k, rel)


def test_manifest_covers_every_entry(bundle):
    man = dict(reversed(ln.split("  ", 1)) for ln in
               (bundle["dir"] / "MANIFEST.sha256").read_text(encoding="utf-8").splitlines())
    assert set(man) == set(bundle["names"]) - {"MANIFEST.sha256"}


def test_texts(bundle):
    d = bundle["dir"]
    notice = (d / "NOTICE").read_text(encoding="utf-8")
    assert "孙秋野" in notice and "10.7500/AEPS20250627005" in notice and "MATPOWER" in notice and "iescore" in notice
    assert "Apache License" in (d / "LICENSE").read_text(encoding="utf-8")
    readme = (d / "README.md").read_text(encoding="utf-8")
    assert readme.lstrip().startswith("# Paper-to-Engineering MCP 服务")
    for s in ("uv tool install", "pip install", "claude mcp add", ".mcp.json", "~/.cursor/mcp.json", "Cherry Studio",
              "[mcp_servers.p2e]", "127.0.0.1", "search_methods", "run_method",
              # domestic agents (2026-12-03), each as documented by the client's own MCP guide
              "WorkBuddy", "codebuddy mcp add --scope user p2e -- p2e-mcp", "RUN_MCP_TIMEOUT_MS", "通义灵码",
              "qwen mcp add p2e p2e-mcp", "~/.kimi-code/mcp.json", "https://api.deepseek.com/anthropic"):
        assert s in readme, s
    for t in (readme, notice):
        assert not REGION.search(t)
    pp = tomllib.loads((d / "pyproject.toml").read_text(encoding="utf-8"))
    assert pp["project"]["name"] == "p2e-mcp" and pp["project"]["version"] == __version__
    assert pp["project"]["scripts"] == {"p2e-mcp": "p2e_mcp.server:main"}
    assert "mcp>=1.30,<2" in pp["project"]["dependencies"] and "exec" in pp["project"]["optional-dependencies"]
    assert pp["tool"]["setuptools"]["package-dir"] == {"p2e_mcp.data": "data", "p2e_mcp.method_packages": "method_packages"}
    assert pp["project"]["license"] == "Apache-2.0"                  # SPDX string (a TOML table is deprecated)
    assert any(d.startswith("numba") and "<" in d for d in pp["project"]["optional-dependencies"]["exec"])
    # README: Debian/Ubuntu venv note, full tool descriptions, consistent counts, the verified Codex timeout key
    assert "python3.X-venv" in readme and "…" not in readme and "tool_timeout_sec = 600" in readme
    m = re.search(r"压缩包共 (\d+) 个文件", readme)
    assert m and int(m.group(1)) == len(bundle["names"])
    m = re.search(r"`data/` 下 (\d+) 个数据文件", readme)
    assert m and int(m.group(1)) == sum(1 for n in bundle["names"] if n.startswith("data/"))
    assert "conclusion.allowed" in readme


def test_public_records_only(bundle):
    """Run records ship in their public form: no agent brief, working notes, token counts, event history, server
    time zone, home paths, publisher abstracts, vendor score files or internal collection notes."""
    d, names = bundle["dir"], bundle["names"]
    summaries = [n for n in names if re.fullmatch(r"data/papers/[^/]+/summary\.json", n)]
    assert summaries
    for n in summaries:
        s = json.loads((d / n).read_text(encoding="utf-8"))
        assert "brief.md" not in (s.get("reports") or {}), n
        assert not s.get("notes") and "events" not in s, n
        assert all(set(h) <= {"tag", "tier", "verdict", "score", "n_ok", "n", "rerun_ok"} for h in s.get("history") or [])
        assert set(s.get("meta") or {}) <= {"key", "title", "year", "doi", "venue", "authors", "cites"}
        assert (s.get("status") or {}).get("state"), n                 # what the MCP reads stays
    lit = [json.loads(ln) for ln in (d / "data/solver/library/literature.jsonl").read_text(encoding="utf-8").splitlines() if ln]
    assert lit and not any("abstract" in r for r in lit)
    assert all(r.get("title") and "doi" in r and "authors" in r and "venue" in r and "year" in r for r in lit)
    assert not any(n.endswith("/score.json") for n in names)
    assert "method_packages/RUNS_20261124.json" not in names
    mp = (d / "method_packages/README.md").read_text(encoding="utf-8")
    assert "pull.sh" not in mp and "build_method_json" not in mp and "ai4r-ies134-batch" not in mp
    bad = re.compile(r"计算服务器|ai4r-batch|pull\.sh|build_method_json|repo:studio/|\.venv-exec|AI4R-STATS-")
    for k in (p.parent.name for p in (d / "method_packages").glob("*/method.json")):
        assert not bad.search((d / "method_packages" / k / "method.json").read_text(encoding="utf-8")), k
    tz = re.compile(r"T\d{2}:\d{2}:\d{2}(\.\d+)?[+-]\d{2}:?\d{2}\b")
    home = re.compile(r"(?:\\[ntr]|[\s\"'(=])/(?:Users|home)/[A-Za-z0-9._-]+")
    for n in names:
        if n.startswith(("data/", "method_packages/")) and n.endswith((".json", ".jsonl", ".md", ".txt")):
            t = (d / n).read_text(encoding="utf-8", errors="replace")
            assert not home.search(t), n
            if bundle["B"].TZ_FILES.match(n):
                assert not tz.search(t), n


def test_public_wording_across_the_data_tree(bundle):
    """No author-region wording in any text entry; no internal workspace references; method-package run records without
    agent bookkeeping (and still registered); the library README describes the shipped files; the README and the
    power_flow.distribution validation record carry the uv path and the re-validation environment note."""
    d, names, B = bundle["dir"], bundle["names"], bundle["B"]
    internal = re.compile(r"~/ai4r-batch|计算服务器同路径镜像|从本机 docs/design")
    for n in names:
        b = (d / n).read_bytes()
        if B.pc.is_text_name(n):
            t = b.decode("utf-8", errors="replace")
            assert not REGION.search(t), n
            if not B._is_code_like(n) or n.startswith("data/kit_baselines_20261121/baselines/mef_dynamic/vendor/"):
                assert not internal.search(t), n
    runs = [n for n in names if B.RUN_JSON.match(n)]
    assert runs
    for n in runs:
        r = json.loads((d / n).read_text(encoding="utf-8")).get("run") or {}
        assert not set(r) & {"tokens", "rc", "net_wait_s"}, n
        key, rel = n.split("/")[1], n.split("/", 2)[2]
        reg = json.loads((d / "method_packages" / key / "method.json").read_text(encoding="utf-8"))["files"]
        assert reg[rel] == B.pc.sha256((d / n).read_bytes()), n
    lib = (d / "data/solver/library/README.md").read_text(encoding="utf-8")
    assert "methods.jsonl" in lib and "literature.jsonl" in lib and "search_methods" in lib
    assert not re.search(r"wos_pool|fulltext_requests|摘要与|索取 PDF", lib)
    readme = (d / "README.md").read_text(encoding="utf-8")
    assert "uv tool dir --bin" in readme and ".venv/bin/p2e-mcp" in readme
    pfd = d / "data/kit_baselines_20261121/baselines/power_flow.distribution"
    assert "Linux-API shim" in (pfd / "VALIDATION.md").read_text(encoding="utf-8")
    assert "sched_getaffinity" in json.loads((pfd / "validation.json").read_text(encoding="utf-8"))["provenance"]["environment_note"]
    # the copy-provenance hashes follow the shipped vendor files
    prov = d / "data/kit_baselines_20261121/baselines/mef_dynamic/PROVENANCE.json"
    if prov.is_file():
        for row in json.loads(prov.read_text(encoding="utf-8")):
            f = prov.parent / row["path"]
            if f.is_file():
                assert B.pc.sha256(f.read_bytes()) == row["sha256"], row["path"]


def test_builder_scan_and_secrets_unit(tmp_path):
    """clean() fails on author-region wording; config_secrets reads key files named under platform_keys and any
    *key* / *token* / *secret* leaf (temp config; values are never printed)."""
    sys.path.insert(0, str(TOOLS_DIR))
    import build_mcp_bundle as B
    with pytest.raises(SystemExit):
        B.clean("data/x/REPORT.md", "类基线：多速率动态能流法（Huang 等，团队论文）\n".encode("utf-8"), ())
    assert B.public_wording("（Huang 等，团队论文）+ SAInt") == "（Huang 等）+ SAInt"
    kf = tmp_path / "kimi.key"
    kf.write_text("kimiplain0123456789abcdef\n", encoding="utf-8")
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "platform_keys": {"kimi": str(kf), "missing": str(tmp_path / "nope.key")},
        "models": {"available": [{"id": "x", "api_token": "tok-0123456789abcdef", "base_url": "https://example.org/v1"}]},
        "mineru": {"client_secret": "sec-0123456789abcdef", "host": "somehost"},
        "compute": {"root": "~/ai4r-batch", "python": "~/miniforge3/bin/python"},
    }), encoding="utf-8")
    got = set(B.config_secrets(cfg, environ={"AI4R_PLATFORM_KEY_DEEPSEEK": "sk-env-0123456789abcdef", "HOME": "/x"}))
    assert got == {"kimiplain0123456789abcdef", "tok-0123456789abcdef", "sec-0123456789abcdef",
                   "sk-env-0123456789abcdef"}
    with pytest.raises(SystemExit):
        B.clean("data/x/notes.md", b"key kimiplain0123456789abcdef here\n", tuple(got))


def test_snapshot_exporter_accepts_the_bundle(bundle):
    """The snapshot exporter's own scan (export_snapshot.check_package with the bundle rules) passes on this bundle,
    with the credential values of studio/web/config.json."""
    import export_snapshot as ex
    data = (bundle["out"] / "p2e-mcp.zip").read_bytes()
    probs, why, n = ex.check_package(data, "mcp", "p2e-mcp", ex.secret_values() if hasattr(ex, "secret_values")
                                     else set(bundle["B"].config_secrets()), label=ex.MCP_ROUTE, root=ex.MCP_ROOT,
                                     deny=ex.MCP_DENY, code_patterns_ok=True)
    assert probs == [] and why is None and n == len(bundle["names"]), (probs[:5], why)
    # the shipped code itself names no home path, so it passes even without the code exemption
    probs, _, _ = ex.check_package(data, "mcp", "p2e-mcp", set(), label="L", root=ex.MCP_ROOT, deny=ex.MCP_DENY)
    assert not [p for p in probs if "/p2e_mcp/" in p[0]], probs[:5]


def _run_bundle(code: str, d: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AI4R_", "P2E_"))}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    py = X.exec_python()[0]
    if os.environ.get("P2E_EXEC_PYTHON"):
        env["P2E_EXEC_PYTHON"] = os.environ["P2E_EXEC_PYTHON"]
    elif (paths.PKG / ".venv-exec" / "bin" / "python").is_file():
        env["P2E_EXEC_PYTHON"] = py
    r = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(d)!r})\n" + code],
                       capture_output=True, text=True, env=env, cwd=str(d.parent), timeout=600)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_unzipped_bundle_runs_without_configuration(bundle):
    d = bundle["dir"]
    out = _run_bundle(
        "import json\n"
        "from p2e_mcp import paths, execution as X, tools as T, exec_tools as XT\n"
        "s = T.search_methods('天然气 管网 潮流', problem_class='gas_net', mode='steady', carriers=['gas'], network='ies134')\n"
        "r = T.get_ies134_reference('load_1.2')\n"
        "m = XT.run_method('5YKDTVBI', 'base')\n"
        "c = T.list_problem_classes()\n"
        "from p2e_mcp.server import make_server\n"
        "v = make_server()._mcp_server.create_initialization_options().server_version\n"
        "print(json.dumps({'root': str(paths.data_root()), 'mp': str(X.method_packages_dir()), 's': s['status'],"
        " 'c': c['verification']['verdict'], 'v': v,"
        " 'n': len(s['result']['ranked']), 'r': r['status'], 'm': m['status'], 'mv': m['verification']['verdict'],"
        " 'paths': [x['path'] for e in (s, r, m) for x in e['provenance']['sources']]}))", d)
    assert out["root"] == str((d / "data").resolve()) and out["mp"] == str((d / "method_packages").resolve())
    assert out["s"] in ("ok", "warning") and out["n"] > 0 and out["r"] == "ok"
    assert out["m"] == "ok" and out["mv"] == "pass", out
    assert out["c"] == "pass" and out["v"] == __version__, out
    assert out["paths"] and not any(p.startswith("/") for p in out["paths"])
