"""Download-package builder: selection, exclusion and the secret / path scan on synthetic trees (no network).

    python -m pytest -q studio/web/tests/test_build_packages.py      (from the worktree root)
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent / "tools"
sys.path.insert(0, str(TOOLS))
import package_core as pc  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
CASE_JSON = {"format": "iescore-case v1", "electric": {"bus": [[1, 3]]}, "gas": {"nodes": []}, "heat": {}}
# assembled at run time so this test file itself carries no key-like literal
FAKE_KEY = "sk-" + "Ab3" * 8
MP_CASE = "function mpc = case33bw\n%% CASE33BW Baran & Wu\nmpc.baseMVA = 100;\n".encode()
MP_LIC = b"MATPOWER licence: BSD 3-Clause\n"
STD_LOADER = ('"""Loaders for the standard test-system library."""\nimport json\nfrom pathlib import Path\n'
              "ROOT = Path(__file__).resolve().parent\n\n\ndef load_matpower(name):\n    import numpy as np  # noqa\n"
              "    p = ROOT / 'electric' / 'matpower' / (name + '.m')\n    return {'name': p.stem, 'txt': p.read_text()}\n\n\n"
              "def list_cases():\n    return json.loads((ROOT / 'INDEX.json').read_text())['systems']\n\n\n"
              "def to_pandapower(name):\n    import pandapower  # noqa\n")
# a supplied author repository file and its modified copy (same copyright / author header, other body)
AUTHOR_HDR = ("% Copyright (C) 2021, UChicago Argonne, LLC. All rights reserved.\n% Author: Rui Yao <ruiyao@example.org>\n"
              "%\n% Redistribution and use in source and binary forms, with or without modification, are permitted.\n")


def xlsx_bytes(values):
    """A minimal workbook holding the given numbers (enough for the number extraction of the transcription check)."""
    buf = __import__("io").BytesIO()
    cells = "".join(f'<row r="{i + 1}"><c r="A{i + 1}"><v>{v}</v></c></row>' for i, v in enumerate(values))
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet><sheetData>{cells}</sheetData></worksheet>")
        z.writestr("[Content_Types].xml", "<Types/>")
    return buf.getvalue()


def VF(mods):
    """Fake build environment: only numpy / scipy are installed from an index."""
    known = {"numpy": ("numpy", "2.4.6"), "scipy": ("scipy", "1.16.3")}
    return {m: known.get(m, (m, None)) for m in mods}


def w(p: Path, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, (dict, list)):
        data = json.dumps(data)
    p.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))


class ScanTests(unittest.TestCase):
    def test_scrub_paths_hosts_ips(self):
        s, n = pc.scrub_text("run /home/ef/miniforge3/envs/x/bin/python on k4080-ts and ef-ts at 100.101.2.3, "
                             "data /Users/someone/ARIS/a.csv, tmp /private/tmp/claude-1/x, local 127.0.0.1")
        self.assertIn("run python on", s)          # platform interpreter path -> the bare command
        self.assertNotIn("miniforge3", s)
        self.assertIn("~/ARIS/a.csv", s)
        self.assertNotIn("k4080", s)
        self.assertNotIn("ef-ts", s)
        self.assertNotIn("100.101.2.3", s)
        self.assertNotIn("/private/tmp", s)
        self.assertIn("127.0.0.1", s)
        self.assertGreaterEqual(n, 6)
        self.assertEqual(pc.scan_problems(s), [])

    def test_flag_prefixed_home_paths_scrubbed(self):
        # numpy / scipy show_config() records linker flags such as -L/home/<u>/miniconda3/envs/x/lib
        raw = '"link_args": "-Wl,-rpath,/home/k/miniconda3/envs/x/lib, -L/home/k/miniconda3/envs/x/lib, -I/Users/u/inc"'
        self.assertEqual(pc.scan_problems(raw), ["absolute local path"])
        s, _n = pc.scrub_text(raw)
        self.assertNotIn("/home/k", s)
        self.assertNotIn("/Users/u", s)
        self.assertIn("-L~/<python-env>/lib", s)
        self.assertIn("-I~/inc", s)

    def test_host_details_scrubbed(self):
        s, n = pc.scrub_text('{"cpu": "11th Gen Intel(R) Core(TM) i7-11700K @ 3.60GHz", '
                             '"platform": "Linux-6.8.0-117-generic-x86_64-with-glibc2.35", "kernel": "6.8.0-117-generic", '
                             '"env": "~/anaconda3/envs/ai4r-batch/lib/python3.11", "numpy": "2.4.6"}')
        self.assertNotIn("i7-11700K", s)
        self.assertNotIn("glibc", s)
        self.assertNotIn("6.8.0-117", s)
        self.assertEqual(pc.scrub_text("缓存来自i9-14900KF；本机 i7-11700K。")[0], "缓存来自<CPU>；本机 <CPU>。")
        self.assertNotIn("anaconda3", s)
        self.assertIn('"platform": "Linux"', s)
        self.assertIn('"numpy": "2.4.6"', s)
        self.assertEqual(n, 4)
        self.assertEqual(pc.scrub_text("Intel MKL 2023, numpy 2.4.6")[1], 0)

    def test_url_paths_and_versions_untouched(self):
        s, n = pc.scrub_text("see https://example.org/home/page and numpy 2.4.6, matpower 8.1.0.2.3.0, x=1.25")
        self.assertEqual(n, 0)
        self.assertIn("https://example.org/home/page", s)

    def test_secret_rejected(self):
        for txt in (f"key = '{FAKE_KEY}'", 'api_key = "Zq81kLmN0pQr77"', "Authorization: Bearer " + "a1B2" * 8,
                    "-----BEGIN RSA PRIVATE KEY-----"):
            data, why, _ = pc.clean_bytes("code/x.py", txt.encode())
            self.assertIsNone(data, txt)
            self.assertEqual(why, pc.R_SECRET)
        # placeholders and ordinary code pass
        for txt in ('api_key = "YOUR_API_KEY_HERE"', "token = tok.strip()", "tokens: 249123", "password = os.environ['P']"):
            data, why, _ = pc.clean_bytes("code/x.py", txt.encode())
            self.assertIsNotNone(data, txt)

    def test_binary_scan(self):
        data, why, _ = pc.clean_bytes("figures/a.png", PNG + FAKE_KEY.encode())
        self.assertIsNone(data)
        data, why, _ = pc.clean_bytes("figures/a.png", PNG + b"/Users/someone/x")
        self.assertEqual(why, pc.R_PATH)
        self.assertEqual(pc.clean_bytes("figures/a.png", PNG)[0], PNG)

    def test_hostnames_scrubbed(self):
        s, n = pc.scrub_text('{"hostname": "ef", "node": "N62", "machine": "x86_64", "turbine": {"machine": "WT3"}, '
                             '"host": "k-System-Product-Name", "server": "localhost"}\n'
                             "uname_result(system='Linux', node='ef', release='6.8.0-117-generic', machine='x86_64')\n"
                             "hostname: ef\n")
        self.assertNotIn('"ef"', s)
        self.assertNotIn("'ef'", s)
        self.assertNotIn("hostname: ef", s)
        self.assertNotIn("k-System-Product-Name", s)
        self.assertNotIn("x86_64", s)
        self.assertIn('"node": "N62"', s)                 # a bus name, not a host
        self.assertIn('"machine": "WT3"', s)              # a wind turbine
        self.assertIn('"hostname": "<host>"', s)
        self.assertIn("node='<host>'", s)
        self.assertIn('localhost', s)
        self.assertGreaterEqual(n, 6)
        self.assertEqual(pc.scan_problems(s), [])
        self.assertTrue(pc.scan_problems("ran on k-System-Product-Name"))

    def test_log_names(self):
        for n in ("~default_log.txt", "solver_log.txt", "log.txt", "run_log.csv", "benchmark_round2.log", "logs.json"):
            self.assertTrue(pc.file_excluded(n), n)
        for n in ("log_utils.py", "catalog.json", "logistic.csv", "dialog.md", "blog_notes.md", "biology.m"):
            self.assertFalse(pc.file_excluded(n), n)
        self.assertTrue(pc.looks_like_log("\n".join(f"2026-11-20 10:{i:02d}:00 INFO step {i}" for i in range(30))))
        self.assertFalse(pc.looks_like_log("\n".join(f"{i},0.{i}" for i in range(30))))

    def test_sig_numbers(self):
        self.assertEqual(pc.sig_numbers("bus 12 line 3 year 2020 x=0.5 1.0 0.01234 101 12345 -3.14159 2.50"),
                         {"4:0.01234", "5:12345", "6:3.14159", "3:2.5"})
        # a rounded transcription matches the precise supplied value (multi-precision keys on the supplied side)
        self.assertEqual(pc.sig_numbers("0.01234") & pc.sig_numbers("0.0123449", multi=True), {"4:0.01234"})
        self.assertFalse(pc.sig_numbers("0.01235") & pc.sig_numbers("0.0123449", multi=True))

    def test_config_secret_value(self):
        self.assertTrue(pc.scan_problems("x = 'abcdefghijkl'", secrets=("abcdefghijkl",)))

    def test_exclusion_names(self):
        for n in ("codex.jsonl", "run.log", "prompt.md", "brief.md", "last_message.txt", "FEEDBACK.md", "paper.md",
                  "config.json", "x.pdf", "targets_visible.json", "a.pyc", "REPORT_IES134_pre_suite.md"):
            self.assertTrue(pc.file_excluded(n), n)
        for n in ("run.py", "REPORT.md", "results.json", "branches.csv", "case_inputs_blind.md"):
            self.assertFalse(pc.file_excluded(n), n)
        for d in ("paper", "runs", "outputs", "previous", "__pycache__", ".cache", "mplconfig", "octave_home",
                  "ies134_runs", "comparison_runs", "kit_pre_suite", "figures_pre_suite", "supplied", "prep"):
            self.assertTrue(pc.dir_excluded(d), d)
        self.assertTrue(pc.dir_excluded("fulltext", case=True))
        self.assertTrue(pc.dir_excluded("input", case=True))
        self.assertFalse(pc.dir_excluded("input"))
        self.assertFalse(pc.dir_excluded("code"))

    def test_ies134_case_detection(self):
        self.assertTrue(pc.is_ies134_case(json.dumps(CASE_JSON).encode()))
        self.assertTrue(pc.is_ies134_case(json.dumps({"electric": {}, "heat": {}}).encode()))
        self.assertFalse(pc.is_ies134_case(json.dumps({"electric": 1.0}).encode()))
        self.assertFalse(pc.is_ies134_case(b"[1, 2]"))
        self.assertFalse(pc.is_ies134_case(b"not json"))

    def test_imports(self):
        files = {"code/run.py": b"import numpy as np\nfrom scipy.sparse import csr_matrix\nimport os, json\n"
                                b"from . import helper\nimport helper\nimport iescore\nfrom sklearn import x\n",
                 "code/helper.py": b"import pandas\n"}
        self.assertEqual(pc.third_party_imports(files), ["numpy", "pandas", "scipy", "sklearn"])
        txt = pc.requirements_text(["iesresults", "numpy", "sklearn"],
                                   {"numpy": ("numpy", "2.4.6"), "sklearn": ("scikit-learn", None),
                                    "iesresults": ("iesresults", None)}, "env")
        self.assertIn("numpy==2.4.6", txt)
        self.assertIn("Python >= 3.11", txt)
        # names no installed index distribution provides are never listed (not even as a comment)
        self.assertNotIn("iesresults", txt)
        self.assertNotIn("scikit-learn", txt)
        self.assertEqual(pc.installable(["numpy", "sklearn"], {"numpy": ("numpy", "1")}), (["numpy"], ["sklearn"]))

    def test_resolve_versions_index_only(self):
        """A module provided by an editable / file install (e.g. a platform module) or not installed at all gets no
        version; one from an index does."""
        import importlib
        tmp = Path(tempfile.mkdtemp(prefix="dists_"))
        try:
            for name, mod, direct in (("fake-indexed", "fakeindexed", None),
                                      ("fake-local", "fakelocal", {"url": "file:///src/fakelocal",
                                                                   "dir_info": {"editable": True}})):
                di = tmp / f"{name.replace('-', '_')}-1.2.3.dist-info"
                w(di / "METADATA", f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.2.3\n")
                w(di / "top_level.txt", mod + "\n")
                w(di / "INSTALLER", "pip\n")
                if direct:
                    w(di / "direct_url.json", direct)
            sys.path.insert(0, str(tmp))
            importlib.invalidate_caches()
            v = pc.resolve_versions(["fakeindexed", "fakelocal", "no_such_module_zz9"])
            self.assertEqual(v["fakeindexed"], ("fake-indexed", "1.2.3"))
            self.assertIsNone(v["fakelocal"][1])
            self.assertIsNone(v["no_such_module_zz9"][1])
        finally:
            sys.path.remove(str(tmp))
            shutil.rmtree(tmp, ignore_errors=True)


class PaperPackageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pkgtest_"))
        P = self.tmp / "papers" / "TESTKEY1"
        R = P / "rounds" / "A1"
        author_m = b"function mpc = case_author\nmpc.bus = [1 3 0];\n"
        w(R / "code" / "run.py", "from pathlib import Path\nimport numpy as np\nROOT = Path(__file__).resolve().parents[1]\n"
                                 "SRC = ROOT / 'case_inputs_blind.md'\nX = ROOT / 'stdcases' / 'electric' / 'matpower' / 'case33bw.m'\n"
                                 "OUT = '/home/ef/ai4r-batch/papers/TESTKEY1/work'\n"
                                 "PY = '/home/ef/miniforge3/envs/ai4r-batch/bin/python'\nimport iesresults\n"
                                 "W = ROOT / 'REPORT.md'\n")
        w(R / "code" / "branches.csv", "from,to,r\n1,2,0.1\n")
        w(R / "code" / "author.m", author_m)
        w(R / "code" / "leak.py", f"KEY = '{FAKE_KEY}'\n")
        w(R / "code" / "__pycache__" / "run.cpython-311.pyc", b"\x00\x01")
        w(R / "code" / "runs" / "trace.csv", "a\n1\n")
        w(R / "code" / "big.npz", b"\x00" * (pc.MAX_FILE + 10))
        w(R / "results.json", {"ok": True, "status": "partial"})
        w(R / "REPORT.md", "# report\nran `/home/ef/miniforge3/envs/ai4r-batch/bin/python code/run.py`\n")
        w(R / "ASSUMPTIONS.md", "# assumptions\n")
        w(R / "score.json", {"n_ok": 3, "n": 4})
        w(R / "figures" / "voltage.png", PNG)
        w(R / "figures" / "voltage.csv", "v\n1.0\n")
        for n in ("codex.jsonl", "prompt.md", "last_message.txt", "FEEDBACK.md", "codex.stderr"):
            w(R / n, "x")
        w(P / "rounds" / "prep" / "targets.json", {"t": 1})
        w(P / "work" / "case_inputs_blind.md", "# inputs\n| bus | P |\n")
        w(P / "work" / "unused_blind.md", "never read")
        w(P / "work" / "paper" / "paper.md", "FULL TEXT")
        w(P / "work" / "paper" / "supplied" / "MANIFEST.json", {"files": []})
        w(P / "work" / "paper" / "supplied" / "author_code" / "tb" / "case_author.m", author_m)
        w(P / "src" / "paper.md", "FULL TEXT")
        w(P / "orig" / "fig1.png", PNG)
        I = P / "ies134"
        w(I / "ADAPTATION.md", "# adaptation\n")
        w(I / "REPORT_IES134.md", "# ies134\n运行：`python run_ies134.py`\n")
        w(I / "SCENARIOS.md", "# scen\n")
        w(I / "ies134_results.json", {"r": 1, "environment": {"cpu": "11th Gen Intel(R) Core(TM) i7-11700K @ 3.60GHz",
                                                              "platform": "Linux-6.8.0-117-generic-x86_64-with-glibc2.35"}})
        w(I / "run_ies134.py", "import sys\nimport scipy\nsys.path.insert(0, 'kit')\nimport ies134kit\n"
                               "P = 'kit/baselines/probabilistic'\nS = 'P1_uncertain'\n")
        w(I / "cases" / "load_1.2.json", CASE_JSON)
        w(I / "figures" / "cmp.png", PNG)
        w(I / "runs" / "x.json", {"a": 1})
        w(I / "method" / "code" / "run.py", "dup")
        w(I / "paper" / "paper.md", "FULL TEXT")
        w(I / "REPORT_IES134_pre_suite.md", "old")
        K = I / "kit"
        w(K / "case_ies134_abc1.json", CASE_JSON)
        w(K / "ies134kit.py", "KIT = 1\n")
        w(K / "README.md", "# kit\n")
        w(K / "iescore_LICENSE", "Apache")
        w(K / "iescore" / "__init__.py", "")
        w(K / "iescore" / "cli.py", "def main():\n    import iesresults\n    import numpy\n")
        w(K / "iescore" / "examples" / "case9_electric.json", {"x": 1})
        w(K / "conditions" / "base" / "case.json", CASE_JSON)
        w(K / "conditions" / "SUITE.md", "suite")
        w(K / "reference" / "results.csv", "a\n")
        w(K / "reference" / "summary.json", {"converged": True})
        w(K / "scenarios" / "build_scenarios.py", "x = 1\n")
        w(K / "scenarios" / "P1_uncertain" / "scenario.json", {"s": 1})
        w(K / "scenarios" / "D9_unused" / "scenario.json", {"s": 2})
        w(K / "scenarios" / "D9_unused" / "make.py", "x = 2\n")
        w(K / "baselines" / "probabilistic" / "model.py", "import numpy\n")
        w(K / "baselines" / "probabilistic" / "cache" / "c.npz", b"\x00")
        w(K / "baselines" / "probabilistic" / "baseline_results.json", {"b": 1})
        w(K / "baselines" / "probabilistic" / "conditions" / "SUITE.md", "suite")
        V = K / "baselines" / "probabilistic" / "_vendor"
        w(V / "README.md", "- stdcases/electric/matpower/case33bw.m and LICENSE.MATPOWER: unchanged copies\n")
        w(V / "stdcases" / "electric" / "matpower" / "case33bw.m", MP_CASE)
        w(V / "stdcases" / "electric" / "matpower" / "LICENSE.MATPOWER", MP_LIC)
        w(R.parent / "A1" / ".mplconfig" / "fontlist.json", {"f": "/home/ef/.fonts"})
        w(K / "baselines" / "gas_net.dynamic" / "model.py", "x\n")
        S = self.tmp / "stdcases"
        c5 = b"function mpc = case5\n"
        w(S / "INDEX.json", {"systems": [{"id": "matpower/case33bw", "licence": "BSD-3-Clause (MATPOWER, LICENSE.MATPOWER)",
                                          "files": {"electric/matpower/case33bw.m": pc.sha256(MP_CASE)}},
                                         {"id": "matpower/case5", "licence": "BSD",
                                          "files": {"electric/matpower/case5.m": pc.sha256(c5)}}]})
        w(S / "electric" / "matpower" / "case33bw.m", MP_CASE)
        w(S / "electric" / "matpower" / "case5.m", c5)
        w(S / "electric" / "matpower" / "LICENSE.MATPOWER", MP_LIC)
        w(S / "stdcases.py", STD_LOADER)
        w(S / "README.md", "# standard cases\n")
        self.P, self.S = P, S

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cfg(self, **kw):
        c = {"key": "TESTKEY1", "paper_dir": str(self.P), "stdcases_dir": str(self.S), "sealed_dir": None,
             "out_zip": str(self.tmp / "out" / "TESTKEY1.zip"),
             "best": {"tag": "A1", "tier": "A", "verdict": "reproduced", "score": 0.75, "n_ok": 3, "n": 4},
             "final": "reproduced", "ies_applicable": "adapted",
             "meta": {"title": "A test paper", "authors": ["A. Author", "B. Author"], "year": "2020",
                      "venue": "Test Journal", "doi": "10.1/test", "label": "Author et al. 2020"},
             "license_text": "Apache License\nVersion 2.0\n", "ies134_data": False}
        c.update(kw)
        return c

    def names(self, res):
        with zipfile.ZipFile(res["zip"]) as z:
            return {n.split("/", 1)[1]: z.read(n) for n in z.namelist()}

    def test_default_package(self):
        res = pc.build_paper(self.cfg(), versions_fn=VF)
        self.assertEqual(res["problems"], [])
        f = self.names(res)
        om = {o["path"]: o["reason"] for o in res["omitted"]}
        # included
        for n in ("README.md", "LICENSE", "NOTICE", "MANIFEST.sha256", "requirements.txt", "repro/code/run.py",
                  "repro/code/branches.csv", "repro/results.json", "repro/REPORT.md", "repro/ASSUMPTIONS.md",
                  "repro/score.json", "repro/figures/voltage.png", "repro/figures/voltage.csv",
                  "repro/case_inputs_blind.md", "repro/stdcases/electric/matpower/case33bw.m",
                  "repro/stdcases/electric/matpower/LICENSE.MATPOWER", "ies134/ADAPTATION.md",
                  "ies134/REPORT_IES134.md", "ies134/SCENARIOS.md", "ies134/ies134_results.json",
                  "ies134/run_ies134.py", "ies134/figures/cmp.png", "ies134/kit/ies134kit.py",
                  "ies134/kit/iescore/__init__.py", "ies134/kit/iescore_LICENSE", "ies134/kit/README.md",
                  "ies134/kit/scenarios/build_scenarios.py", "ies134/kit/baselines/probabilistic/model.py",
                  "ies134/use_ies134_data.py", "repro/requirements.txt", "ies134/requirements.txt",
                  # MATPOWER case + licence vendored by a baseline: public standard case, not IES134 data
                  "ies134/kit/baselines/probabilistic/_vendor/stdcases/electric/matpower/case33bw.m",
                  "ies134/kit/baselines/probabilistic/_vendor/stdcases/electric/matpower/LICENSE.MATPOWER"):
            self.assertTrue(n in f, n)
        self.assertFalse(any("D9_unused" in n for n in f))
        self.assertTrue(any("D9_unused" in o["path"] and o["reason"] == pc.R_SCEN_UNUSED for o in res["omitted"]))
        self.assertFalse(any("probabilistic" in o["path"] and "matpower" in o["path"].lower() for o in res["omitted"]))
        self.assertEqual(res["notes"]["vendor_refs_missing"], [])
        self.assertIs(res["ies134_data"], False)
        # excluded
        for n in f:
            self.assertFalse(any(x in n for x in ("codex", "prompt.md", "last_message", "FEEDBACK", "__pycache__",
                                                  "paper.md", "orig/", "/runs/", "method/", "_pre_suite",
                                                  "targets", "unused_blind", "case_author", "examples/")), n)
        for n in ("repro/stdcases/electric/matpower/case5.m", "ies134/kit/case_ies134_abc1.json",
                  "ies134/cases/load_1.2.json", "ies134/kit/reference/results.csv", "repro/code/author.m",
                  "repro/code/leak.py", "repro/code/big.npz", "ies134/kit/baselines/gas_net.dynamic/model.py",
                  "ies134/kit/conditions/SUITE.md"):
            self.assertNotIn(n, f, n)
        self.assertEqual(om["ies134/kit/case_ies134_abc1.json"], pc.R_IES)
        self.assertEqual(om["ies134/kit/conditions/"], pc.R_IES)
        self.assertEqual(om["ies134/kit/reference/"], pc.R_IES)
        self.assertEqual(om["ies134/cases/load_1.2.json"], pc.R_IES)
        self.assertEqual(om["repro/code/leak.py"], pc.R_SECRET)
        self.assertTrue(om["repro/code/author.m"].startswith(pc.R_AUTHOR))
        self.assertTrue(om["repro/code/big.npz"].startswith(pc.R_BIG))
        self.assertIn("ies134/runs/", om)
        self.assertNotIn("ies134/kit/baselines/probabilistic/conditions/SUITE.md", f)
        self.assertNotIn("ies134/kit/baselines/probabilistic/baseline_results.json", f)
        self.assertFalse(any(".mplconfig" in n for n in f))
        self.assertTrue(any(k.startswith("ies134/kit/scenarios/") for k in om))
        self.assertTrue(any("gas_net.dynamic" in k for k in om))
        # scrubbed paths, manifest, README facts
        self.assertNotIn(b"/home/ef", f["repro/REPORT.md"])
        self.assertIn(b"ran `python code/run.py`", f["repro/REPORT.md"])
        self.assertNotIn(b"/home/", f["repro/code/run.py"])
        self.assertIn(b"PY = 'python'", f["repro/code/run.py"])
        env = json.loads(f["ies134/ies134_results.json"])["environment"]
        self.assertEqual(env, {"cpu": "<CPU>", "platform": "Linux"})
        # requirements: repro / ies134 separately, the top level is the union; nothing that is not installable
        rr, ri, rt = (f[k].decode() for k in ("repro/requirements.txt", "ies134/requirements.txt", "requirements.txt"))
        self.assertIn("numpy==2.4.6", rr)
        self.assertNotIn("scipy", rr)
        self.assertIn("scipy==1.16.3", ri)
        self.assertIn("numpy==2.4.6", ri)
        self.assertIn("numpy==2.4.6", rt)
        self.assertIn("scipy==1.16.3", rt)
        for t in (rr, ri, rt):
            self.assertNotIn("iesresults", t)
            self.assertNotIn("iescore", t)
            self.assertNotIn("ies134kit", t)
            self.assertIn("Python >= 3.11", t)
        self.assertIn("iesresults", res["requirements_dropped"])
        man = dict(l.split("  ", 1)[::-1] for l in f["MANIFEST.sha256"].decode().splitlines())
        self.assertEqual(set(man), set(f) - {"MANIFEST.sha256"})
        for r, h in man.items():
            self.assertEqual(pc.sha256(f[r]), h)
        readme = f["README.md"].decode()
        self.assertIn("平台复现实现，非作者源代码", readme)
        self.assertIn("不是论文作者的源代码", readme)
        self.assertIn("3/4", readme)
        self.assertIn("doi.org/10.1/test", readme)
        self.assertIn("IES134_KIT_DIR", readme)
        self.assertIn("code/run.py", readme)
        self.assertIn("## English", readme)
        self.assertIn("MANIFEST", readme)
        self.assertIn("`repro/REPORT.md`", readme)           # the run rewrites the report too
        self.assertIn('"status": "partial"', readme)          # self-assessment vs. the platform verdict
        self.assertIn("pip install -r requirements.txt", readme)
        notice = f["NOTICE"].decode()
        self.assertIn("BSD-3-Clause (MATPOWER", notice)
        self.assertIn("MATPOWER (https://matpower.org)", notice)
        self.assertIn("_vendor/stdcases/electric/matpower/case33bw.m", notice)
        self.assertIn("repro/code/branches.csv", notice)
        self.assertIn("repro/case_inputs_blind.md", notice.split("Inputs the platform extracted", 1)[1].split("\n- ", 1)[0])
        self.assertIn("电力系统自动化", notice)
        self.assertIn("numpy", f["requirements.txt"].decode())
        use = f["ies134/use_ies134_data.py"].decode()
        self.assertIn('"conditions"', use)
        self.assertIn('"baselines/probabilistic"', use)
        self.assertIn('"scenarios/P1_uncertain"', use)
        self.assertIn('"case_ies134_abc1.json"', use)
        self.assertEqual(pc.verify_zip(res["zip"], "TESTKEY1_repro"), [])

    def test_with_ies134_data(self):
        res = pc.build_paper(self.cfg(ies134_data=True), versions_fn=VF)
        f = self.names(res)
        for n in ("ies134/kit/case_ies134_abc1.json", "ies134/kit/conditions/base/case.json",
                  "ies134/kit/conditions/SUITE.md", "ies134/kit/reference/results.csv", "ies134/cases/load_1.2.json",
                  "ies134/kit/scenarios/P1_uncertain/scenario.json", "ies134/use_ies134_data.py"):
            self.assertTrue(n in f, n)
        self.assertFalse(any("D9_unused" in n for n in f))      # only the scenarios the paper uses
        self.assertTrue("ies134/kit/baselines/probabilistic/baseline_results.json" in f)
        self.assertNotIn("ies134/kit/baselines/probabilistic/cache/c.npz", f)
        self.assertFalse(any(o["reason"] == pc.R_IES for o in res["omitted"]))
        self.assertIs(res["ies134_data"], True)
        notice, readme = f["NOTICE"].decode(), f["README.md"].decode()
        for t in (notice, readme):
            self.assertIn("10.7500/AEPS20250627005", t)
            self.assertIn("综合能源仿真系统及其多场景数据集构建策略和案例", t)
            self.assertIn("孙秋野", t)
        self.assertIn("academic research", notice)
        self.assertIn("学术研究", readme)
        self.assertIn("无需设置 `IES134_KIT_DIR`", readme)
        self.assertIn("--replace", readme)
        self.assertNotIn("未包含 IES134", readme)
        self.assertIn("ies134/kit/reference/summary.json", f)     # kit data, not a run record
        self.assertIn("mkdir -p runs", readme)                   # ies134/runs/ was left out: create it first
        self.assertIn("PYTHONPATH=kit python run_ies134.py     # REPORT_IES134.md 给出的运行命令", readme)
        self.assertEqual(pc.verify_zip(res["zip"], "TESTKEY1_repro"), [])

    def test_use_ies134_data_replace_override(self):
        """With the data in the package, use_ies134_data.py --replace swaps in a local kit's files (file by file,
        package code kept)."""
        res = pc.build_paper(self.cfg(ies134_data=True), versions_fn=VF)
        ex = self.tmp / "unz2"
        with zipfile.ZipFile(res["zip"]) as z:
            z.extractall(ex)
        root = ex / "TESTKEY1_repro"
        other = self.tmp / "other_kit"
        w(other / "case_ies134_abc1.json", {**CASE_JSON, "version": "newer"})
        w(other / "conditions" / "base" / "case.json", {"newer": True})
        import subprocess
        env = dict(__import__("os").environ, IES134_KIT_DIR=str(other))
        k2 = root / "ies134" / "kit"
        r = subprocess.run([sys.executable, "-I", str(root / "ies134" / "use_ies134_data.py"), "--copy"],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("newer", (k2 / "case_ies134_abc1.json").read_text())      # kept without --replace
        r = subprocess.run([sys.executable, "-I", str(root / "ies134" / "use_ies134_data.py"), "--copy", "--replace"],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("newer", (k2 / "case_ies134_abc1.json").read_text())
        self.assertIn("newer", (k2 / "conditions" / "base" / "case.json").read_text())
        self.assertTrue((k2 / "conditions" / "SUITE.md").is_file())                  # not in the other kit: kept
        self.assertTrue((k2 / "ies134kit.py").is_file())

    def test_author_content_inside_a_text_file_is_dropped(self):
        """A text file that embeds a supplied author file (whitespace aside) is left out, and the README says which
        author files the user must fetch."""
        author = "function mpc = case_ieee123\n%% author testbed\n" + "".join(
            f"mpc.bus({i},:) = [{i} 1 0.0{i} 0.01 0 0 1 1 0 4.16 1 1.05 0.95];\n" for i in range(1, 8))
        self.assertGreater(len(pc.ws_norm(author)), pc.AUTHOR_CONTENT_MIN)
        w(self.P / "work" / "paper" / "supplied" / "mixed_code_data" / "repo" / "casefiles" / "case_ieee123.m", author)
        w(self.P / "work" / "case_inputs_blind.md", "# Author-supplied network inputs\n\n## case_ieee123.m\n\n```matlab\n"
          + author.replace("\n", "\n    ") + "\n```\n")
        # a short supplied file (below the minimum) and a supplied LICENSE never trigger the check
        w(self.P / "work" / "paper" / "supplied" / "mixed_code_data" / "repo" / "LICENSE", "Apache License\nVersion 2.0\n" * 20)
        res = pc.build_paper(self.cfg(), versions_fn=VF)
        f = self.names(res)
        self.assertNotIn("repro/case_inputs_blind.md", f)
        om = {o["path"]: o["reason"] for o in res["omitted"]}
        self.assertTrue(om["repro/case_inputs_blind.md"].startswith(pc.R_AUTHOR_CONTENT), om)
        self.assertIn("mixed_code_data/repo/casefiles/case_ieee123.m", om["repro/case_inputs_blind.md"])
        self.assertIn("ies134/kit/iescore_LICENSE", f)
        readme = f["README.md"].decode()
        self.assertIn("repro/case_inputs_blind.md", readme)
        self.assertIn("case_ieee123.m", readme)
        self.assertIn("自行获取", readme)
        self.assertNotIn("repro/case_inputs_blind.md", f["NOTICE"].decode())
        # a permissive licence recorded for the supplied folder allows the copy
        w(self.P / "work" / "paper" / "supplied" / "MANIFEST.json",
          {"files": [{"path": "mixed_code_data/repo", "licence": "BSD-3-Clause"}]})
        self.assertIn("repro/case_inputs_blind.md", self.names(pc.build_paper(self.cfg(), versions_fn=VF)))

    def test_blind_leaks_in_readme(self):
        res = pc.build_paper(self.cfg(blind_leaks=[{"id": "T2", "value": "0.167"}, {"id": "T4", "value": "9"}],
                                      leak_reviewed={"T2": "0.167 in the blind copy is an input load (Table 12)."}),
                             versions_fn=VF)
        readme = self.names(res)["README.md"].decode()
        self.assertIn("结果泄漏检查", readme)
        self.assertIn("`T2`（值 0.167）：经校核为巧合", readme)
        self.assertIn("input load (Table 12)", readme)
        self.assertIn("`T4`（值 9）：尚未校核", readme)
        self.assertIn("有 1 个目标值也出现在隐去结果的论文文本中", readme)
        self.assertIn("Result-leak check", readme)
        for old in ("AI4R", "Studio", "审计", "盲本", "A 级", "隐藏目标"):  # public wording: product name and site terms only
            self.assertNotIn(old, readme)
        r2 = self.names(pc.build_paper(self.cfg(blind_leaks=[{"id": "T2", "value": "0.167"}],
                                                leak_reviewed={"T2": "coincidence"}), versions_fn=VF))
        self.assertIn("已校核为巧合", r2["README.md"].decode())

    def test_ies134_method_shipped_when_referenced(self):
        I = self.P / "ies134"
        w(I / "method" / "code" / "run.py", "import numpy\nprint('method')\n")
        w(I / "experiment" / "run.py", "from pathlib import Path\nROOT = Path(__file__).resolve().parents[1]\n"
                                        "M = ROOT / 'method/code/run.py'\n")
        f = self.names(pc.build_paper(self.cfg(), versions_fn=VF))
        self.assertIn("ies134/method/code/run.py", f)
        self.assertIn("ies134/experiment/run.py", f)
        readme = f["README.md"].decode()
        self.assertIn("`ies134/method/` 是 IES134 代码调用的方法代码", readme)
        self.assertNotIn("PYTHONPATH=kit python method/", readme)

    def test_gpl_file_dropped(self):
        w(self.P / "rounds" / "A1" / "code" / "vendor_cfg.json",
          '{"_licence": "This file is part of X. GNU General Public License v3", "a": 1}')
        res = pc.build_paper(self.cfg(), versions_fn=VF)
        self.assertNotIn("repro/code/vendor_cfg.json", self.names(res))
        self.assertIn({"path": "repro/code/vendor_cfg.json", "reason": pc.R_GPL}, res["omitted"])

    def test_permissive_supplied_licence_allows_copy(self):
        w(self.P / "work" / "paper" / "supplied" / "MANIFEST.json",
          {"files": [{"path": "author_code/tb", "role": "author_code", "licence": "MIT"}]})
        f = self.names(pc.build_paper(self.cfg(), versions_fn=VF))
        self.assertIn("repro/code/author.m", f)

    def test_whitespace_copy_of_author_file_omitted(self):
        body = "function mpc = case_x\n" + "mpc.bus = [1 3 0 0 0 0 1 1 0 12.66 1 1.1 0.9];\n" * 4
        w(self.P / "work" / "paper" / "supplied" / "mixed_code_data" / "pkg" / "case_x.m", body)
        w(self.P / "rounds" / "A1" / "code" / "case_x.m", body.replace("\n", "\r\n") + "\n\n")
        res = pc.build_paper(self.cfg(), versions_fn=VF)
        self.assertNotIn("repro/code/case_x.m", self.names(res))
        self.assertTrue(any(o["path"] == "repro/code/case_x.m" for o in res["omitted"]))

    def test_use_ies134_data_script(self):
        res = pc.build_paper(self.cfg(), versions_fn=VF)
        ex = self.tmp / "unz"
        with zipfile.ZipFile(res["zip"]) as z:
            z.extractall(ex)
        root = ex / "TESTKEY1_repro"
        kit = self.tmp / "papers" / "TESTKEY1" / "ies134" / "kit"
        import subprocess
        env = dict(__import__("os").environ, IES134_KIT_DIR=str(kit))
        r = subprocess.run([sys.executable, "-I", str(root / "ies134" / "use_ies134_data.py"), "--copy"],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        k2 = root / "ies134" / "kit"
        self.assertTrue((k2 / "case_ies134_abc1.json").is_file())
        self.assertTrue((k2 / "conditions" / "base" / "case.json").is_file())
        self.assertTrue((k2 / "scenarios" / "P1_uncertain" / "scenario.json").is_file())
        self.assertTrue((k2 / "baselines" / "probabilistic" / "baseline_results.json").is_file())
        self.assertTrue((k2 / "scenarios" / "build_scenarios.py").is_file())

    def unzip(self, res, name="unz_x"):
        ex = self.tmp / name
        with zipfile.ZipFile(res["zip"]) as z:
            z.extractall(ex)
        return ex / "TESTKEY1_repro"

    def test_stdcases_loader_shipped_and_runs(self):
        """Code that imports the stdcases loader gets the loader, the cases it loads by name (also through a variable
        list), their licence and a subset INDEX.json, at <root>stdcases/ for repro/ and for ies134/method/."""
        R = self.P / "rounds" / "A1"
        # the loader call is in model.py, the case names only in cases.py (no 'stdcases' there)
        w(R / "code" / "cases.py", "CASES = ['case5']\n")
        w(R / "code" / "model.py", "import sys\nfrom pathlib import Path\nROOT = Path(__file__).resolve().parents[1]\n"
                                   "sys.path.insert(0, str(ROOT / 'stdcases'))\nimport stdcases as sc\n"
                                   "sys.path.insert(0, str(Path(__file__).resolve().parent))\nfrom cases import CASES\n"
                                   "for name in CASES:\n    print(sc.load_matpower(name)['txt'][:14])\n"
                                   "print(len(sc.list_cases()))\n")
        I = self.P / "ies134"
        w(I / "method" / "code" / "model.py", "import sys\nfrom pathlib import Path\nROOT = Path(__file__).resolve().parents[1]\n"
                                               "sys.path.insert(0, str(ROOT / 'stdcases'))\nfrom stdcases import load_matpower\n"
                                               "C = load_matpower('case33bw')\n")
        w(I / "experiment" / "run.py", "M = ROOT / 'method/code/model.py'\n")
        res = pc.build_paper(self.cfg(), versions_fn=VF)
        f = self.names(res)
        for n in ("repro/stdcases/stdcases.py", "repro/stdcases/README.md", "repro/stdcases/INDEX.json",
                  "repro/stdcases/electric/matpower/case5.m", "repro/stdcases/electric/matpower/LICENSE.MATPOWER",
                  "ies134/method/stdcases/stdcases.py", "ies134/method/stdcases/electric/matpower/case33bw.m",
                  "ies134/method/stdcases/electric/matpower/LICENSE.MATPOWER"):
            self.assertIn(n, f)
        idx = json.loads(f["repro/stdcases/INDEX.json"])
        self.assertEqual(sorted(s["id"] for s in idx["systems"]), ["matpower/case33bw", "matpower/case5"])
        self.assertNotIn("pandapower", f["repro/requirements.txt"].decode())     # to_pandapower is never called
        self.assertIn("numpy==2.4.6", f["repro/requirements.txt"].decode())
        notice, readme = f["NOTICE"].decode(), f["README.md"].decode()
        self.assertIn("repro/stdcases/stdcases.py: the platform's standard-case loader", notice)
        self.assertIn("repro/stdcases/electric/matpower/case5.m (matpower/case5)", notice)
        self.assertIn("`stdcases.py`", readme)
        root = self.unzip(res)
        import subprocess
        r = subprocess.run([sys.executable, str(root / "repro" / "code" / "model.py")], capture_output=True, text=True,
                           cwd=str(self.tmp))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("function mpc", r.stdout)

    def test_relocated_server_paths_resolve_inside_the_package(self):
        R = self.P / "rounds" / "A1"
        w(R / "code" / "case2.py", "from pathlib import Path\n"
                                   "CASE = '/home/ef/ai4r-batch/papers/TESTKEY1/work/stdcases/electric/matpower/case33bw.m'\n"
                                   "BLIND = Path(r'~/ai4r-batch/moved_to_k4080/papers/TESTKEY1/work/case_inputs_blind.md')\n"
                                   "# source: /home/ef/ai4r-batch/papers/TESTKEY1/rounds/A1/code/case2.py\n"
                                   "print(Path(CASE).read_text()[:12], BLIND.is_file())\n")
        w(R / "code" / "cfg.m", "d = '/home/ef/ai4r-batch/papers/TESTKEY1/work/stdcases';\n")
        w(self.P / "ies134" / "where.json", {"m": "/home/ef/ai4r-batch/papers/TESTKEY1/ies134/method/code/run.py"})
        res = pc.build_paper(self.cfg(), versions_fn=VF)
        f = self.names(res)
        src = f["repro/code/case2.py"].decode()
        self.assertNotIn("ai4r-batch", src)
        self.assertIn("# source: repro/code/case2.py", src)
        self.assertIn("__file__", src)
        self.assertIn("fullfile(fileparts(mfilename('fullpath')), '../stdcases')", f["repro/code/cfg.m"].decode())
        self.assertEqual(json.loads(f["ies134/where.json"])["m"], "ies134/method/code/run.py")
        self.assertIn("repro/stdcases/electric/matpower/case33bw.m", f)
        self.assertTrue(any(x["path"] == "repro/code/case2.py" for x in res["notes"]["relocated"]))
        root = self.unzip(res)
        import subprocess
        r = subprocess.run([sys.executable, str(root / "repro" / "code" / "case2.py")], capture_output=True, text=True,
                           cwd=str(self.tmp))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "function mpc True")

    def test_modified_author_code_and_author_dirs(self):
        SUP = self.P / "work" / "paper" / "supplied"
        w(SUP / "MANIFEST.json", {"files": [{"path": "mixed_code_data/powersas", "role": "mixed_code_data"}]})
        w(SUP / "mixed_code_data" / "powersas" / "integ.m", AUTHOR_HDR + "function x = integ(a)\nx = a + 1;\n")
        w(SUP / "mixed_code_data" / "powersas" / "LICENSE.md", "BSD 3-Clause\n")
        R = self.P / "rounds" / "A1" / "code"
        w(R / "integ_fast.m", AUTHOR_HDR + "function x = integ(a)\n% modified by the agent\nx = a + 2;\n")
        w(R / "author_toolbox" / "solve.m", "function y = solve(z)\ny = z;\n")
        w(R / "vendored.py", "# Copyright (C) 2019 Some Lab\n# all rights reserved\nX = 1\n")
        w(R / "mit_helper.py", "# Copyright (c) 2018 Jane Doe\n# Permission is hereby granted, free of charge, to any "
                               "person\nY = 2\n")
        res = pc.build_paper(self.cfg(), versions_fn=VF)
        f = self.names(res)
        om = {o["path"]: o["reason"] for o in res["omitted"]}
        self.assertNotIn("repro/code/integ_fast.m", f)
        self.assertEqual(om["repro/code/integ_fast.m"],
                         pc.R_AUTHOR_MOD + "：supplied/mixed_code_data/powersas/integ.m")
        self.assertFalse(any("author_toolbox" in n for n in f))
        self.assertTrue(om["repro/code/author_toolbox/"].startswith(pc.R_AUTHOR_MOD))
        self.assertEqual(om["repro/code/vendored.py"], pc.R_THIRD_PARTY)
        self.assertIn("repro/code/mit_helper.py", f)          # its own permissive licence text travels with it
        readme = f["README.md"].decode()
        self.assertIn("作者代码的修改版", readme)
        self.assertIn("repro/code/author_toolbox/", readme)
        self.assertNotIn("integ_fast.m", f["NOTICE"].decode())
        # a permissive licence recorded for the author repository: shipped, with the author LICENSE next to it
        w(SUP / "MANIFEST.json", {"files": [{"path": "mixed_code_data/powersas", "role": "mixed_code_data",
                                             "licence": "BSD-3-Clause"}]})
        res = pc.build_paper(self.cfg(), versions_fn=VF)
        f = self.names(res)
        for n in ("repro/code/integ_fast.m", "repro/code/author_toolbox/solve.m", "repro/code/author_toolbox/LICENSE.author",
                  "repro/code/LICENSE.author"):
            self.assertIn(n, f)
        self.assertIn("under its own permissive licence", f["NOTICE"].decode())

    def test_transcriptions_of_supplied_data_dropped(self):
        vals = [round(0.0137 + 0.00731 * i, 5) for i in range(60)]
        pvals = [round(1.0213 + 0.0417 * i, 4) for i in range(50)]        # also printed in the paper
        SUP = self.P / "work" / "paper" / "supplied"
        w(SUP / "MANIFEST.json", {"files": [{"path": "case_data/Data.xlsx", "role": "case_data"}]})
        w(SUP / "case_data" / "Data.xlsx", xlsx_bytes(vals + pvals))
        rows = "\n".join(f"| {i} | {v} |" for i, v in enumerate(vals))
        # names the supplied file -> transcription
        w(self.P / "work" / "case_inputs_blind.md", "# inputs\nTranscribed from supplied/case_data/Data.xlsx\n" + rows)
        R = self.P / "rounds" / "A1" / "code"
        # no mention, but the numbers are the supplied ones -> transcription
        w(R / "loads.csv", "bus,p\n" + "\n".join(f"{i},{v}" for i, v in enumerate(vals)))
        # the same numbers, but the paper prints them: paper-derived, kept
        w(self.P / "work" / "paper" / "paper.md", "Table 3\n" + " ".join(str(v) for v in pvals))
        w(R / "table3.csv", "bus,p\n" + "\n".join(f"{i},{v}" for i, v in enumerate(pvals)))
        w(R / "octave_outputs" / "provenance.json", {"hostname": "ef", "started": "2026-11-20"})
        w(R / "~default_log.txt", "x\n")
        w(R / "notes.txt", "\n".join(f"2026-11-20 10:{i:02d}:00 INFO step {i}" for i in range(30)))
        w(R / "run.py", "from pathlib import Path\nimport numpy as np\nROOT = Path(__file__).resolve().parents[1]\n"
                        "SRC = ROOT / 'case_inputs_blind.md'\nnp.savetxt('series.csv', [1])\n"
                        "Path('summary_out.json').write_text('{}')\n")
        w(R / "series.csv", "0.123456\n")
        w(R / "summary_out.json", {"a": 0.5})
        res = pc.build_paper(self.cfg(), versions_fn=VF)
        f = self.names(res)
        om = {o["path"]: o["reason"] for o in res["omitted"]}
        self.assertEqual(om["repro/case_inputs_blind.md"], pc.R_TRANSCRIPT + "：supplied/case_data/Data.xlsx")
        self.assertEqual(om["repro/code/loads.csv"], pc.R_TRANSCRIPT + "：supplied/case_data/Data.xlsx")
        self.assertIn("repro/code/table3.csv", f)
        self.assertNotIn("repro/code/~default_log.txt", f)
        self.assertEqual(om["repro/code/notes.txt"], pc.R_LOG)
        self.assertIn(b'"hostname": "<host>"', f["repro/code/octave_outputs/provenance.json"])
        notice, readme = f["NOTICE"].decode(), f["README.md"].decode()
        self.assertIn("repro/code/table3.csv", notice)
        for n in ("loads.csv", "case_inputs_blind.md", "octave_outputs", "default_log", "summary_out.json"):
            self.assertNotIn(n, notice, n)       # transcriptions and run outputs are never listed as paper inputs
        self.assertIn("转录自 supplied/case_data/Data.xlsx", readme)
        # a permissive recorded licence allows the transcription
        w(SUP / "MANIFEST.json", {"files": [{"path": "case_data/Data.xlsx", "role": "case_data", "licence": "CC-BY-4.0"}]})
        self.assertIn("repro/code/loads.csv", self.names(pc.build_paper(self.cfg(), versions_fn=VF)))

    def test_ies134_command_sequence(self):
        I = self.P / "ies134"
        w(I / "REPORT_IES134.md", "# r\n\n复现：`OMP_NUM_THREADS=1 python code/run_benchmark.py`，再运行 `code/make_artifacts.py`；"
                                  "动态部分 `python dyn/run.py`，再运行同目录`check.py`、`finalize.py`。\n")
        w(I / "code" / "run_benchmark.py", "save_json(ROOT/'ies134_results.json', out)\n")
        w(I / "code" / "make_artifacts.py", "x = 1\n")
        for n in ("run.py", "check.py", "finalize.py"):
            w(I / "dyn" / n, "x = 1\n")
        w(I / "run_suite.py", '"""Standard condition suite."""\nimport json\n'
                              "dest = ROOT / 'ies134_results.json'\ndest.write_text(json.dumps(d))\n")
        w(I / "old" / "run_first_try.py", '"""First attempt kept for the record."""\nprint(1)\n')
        res = pc.build_paper(self.cfg(), versions_fn=VF)
        readme = self.names(res)["README.md"].decode()
        seq = ["OMP_NUM_THREADS=1 PYTHONPATH=kit python code/run_benchmark.py     # 第 1/6 步",
               "PYTHONPATH=kit python code/make_artifacts.py     # 第 2/6 步", "PYTHONPATH=kit python dyn/run.py     # 第 3/6 步",
               "PYTHONPATH=kit python dyn/check.py     # 第 4/6 步", "PYTHONPATH=kit python dyn/finalize.py     # 第 5/6 步",
               "PYTHONPATH=kit python run_suite.py     # 第 6/6 步：标准工况集"]
        pos = [readme.index(x) for x in seq]
        self.assertEqual(pos, sorted(pos))
        self.assertIn("由上面的命令按顺序生成", readme)
        self.assertIn("`old/run_first_try.py`（First attempt kept for the record.）", readme)
        self.assertNotIn("# PYTHONPATH=kit python", readme)

    def test_ies134_entry_scripts_fallback(self):
        """No reproduce command in the reports: every entry script (library modules imported by others left out) in
        the order the report lists them, with what it does to ies134_results.json."""
        I = self.P / "ies134"
        w(I / "REPORT_IES134.md", "# r\n\n## 文件\n`code/impl.py`（实现）、`code/run_suite.py`、`code/build_results.py`、"
                                  "`code/make_figures.py`\n")
        (I / "run_ies134.py").unlink()
        w(I / "code" / "impl.py", "def solve():\n    return 1\n")
        w(I / "code" / "run_suite.py", '"""Run the method on the suite."""\nimport impl\nif __name__ == "__main__":\n'
                                       "    impl.solve()\n")
        w(I / "code" / "build_results.py", "import json\nout = {}\n(ROOT / 'ies134_results.json').write_text(json.dumps(out))\n")
        w(I / "code" / "make_figures.py", "import json\nd = json.loads((ROOT / 'ies134_results.json').read_text())\n")
        readme = self.names(pc.build_paper(self.cfg(), versions_fn=VF))["README.md"].decode()
        seq = ["PYTHONPATH=kit python code/run_suite.py     # Run the method on the suite.",
               "PYTHONPATH=kit python code/build_results.py     # 写入 ies134_results.json",
               "PYTHONPATH=kit python code/make_figures.py     # 读取 ies134_results.json"]
        pos = [readme.index(x) for x in seq]
        self.assertEqual(pos, sorted(pos))
        self.assertNotIn("python code/impl.py", readme)
        self.assertIn("没有写明运行命令", readme)

    def test_ies134_entry_scripts_fallback_follows_file_dependencies(self):
        """No reproduce command: a script that reads a file another script writes runs after it, and a finalize
        script that updates ies134_results.json in place runs after the other in-place updaters, whatever the order
        in which the report mentions them (8CJUZ7L4: finalize.py reads equation_checks.json from check_equations.py)."""
        I = self.P / "ies134"
        w(I / "REPORT_IES134.md", "# r\n\n## 文件\n`code/run.py`、`code/finalize.py`、`code/check_equations.py`、"
                                  "`code/refresh.py`\n")
        (I / "run_ies134.py").unlink()
        w(I / "code" / "run.py", "OUT = ROOT / 'runs'\ndump(ROOT / 'ies134_results.json', results)\n"
                                 "frame.to_csv(ROOT / 'figures/states.csv')\n")
        w(I / "code" / "finalize.py", "path = ROOT / 'ies134_results.json'; result = json.loads(path.read_text())\n"
                                      "result['eq'] = json.loads((OUT / 'equation_checks.json').read_text())\n"
                                      "dump(path, result)\n")
        w(I / "code" / "check_equations.py", "dump(OUT / 'equation_checks.json', output)\n")
        w(I / "code" / "refresh.py", "result = json.loads((ROOT / 'ies134_results.json').read_text())\n"
                                     "states = pd.read_csv(ROOT / 'figures/states.csv')\n"
                                     "dump(ROOT / 'ies134_results.json', result)\n")
        readme = self.names(pc.build_paper(self.cfg(), versions_fn=VF))["README.md"].decode()
        seq = ["PYTHONPATH=kit python code/run.py     # 写入 ies134_results.json",
               "PYTHONPATH=kit python code/check_equations.py", "PYTHONPATH=kit python code/refresh.py",
               "PYTHONPATH=kit python code/finalize.py"]
        pos = [readme.index(x) for x in seq]
        self.assertEqual(pos, sorted(pos))
        self.assertIn("顺序由打包程序按脚本间的文件读写推定", readme)

    def test_stdcases_named_through_a_template(self):
        """Cases loaded through a name template (f'case{n}' with the numbers in a literal tuple, as IZ3PFGUT's
        f'GasLib-{size}' for sizes 11, 24, 40, 135) are shipped; a case with another suffix is not."""
        self.assertTrue(pc._templated_id("GasLib-24", "name = f'GasLib-{size}'\nfor size in (11, 24, 40, 135):\n"))
        self.assertFalse(pc._templated_id("GasLib-582", "name = f'GasLib-{size}'\nfor size in (11, 24, 40, 135):\n"))
        self.assertFalse(pc._templated_id("GasLib-24", "for size in (11, 24):\n    load('GasLib-11')\n"))
        R = self.P / "rounds" / "A1"
        w(R / "code" / "model.py", "import sys\nfrom pathlib import Path\nROOT = Path(__file__).resolve().parents[1]\n"
                                   "sys.path.insert(0, str(ROOT / 'stdcases'))\nimport stdcases as sc\n"
                                   "for n in (5,):\n    print(sc.load_matpower(f'case{n}')['txt'][:14])\n")
        res = pc.build_paper(self.cfg(), versions_fn=VF)
        f = self.names(res)
        self.assertIn("repro/stdcases/electric/matpower/case5.m", f)
        self.assertFalse(pc._templated_id("case33bw", "for n in (5, 33):\n    load(f'case{n}')\n"))
        # an output file name built from a case number is not a case name (UCK9SQ78: f'case{n}_polyhedral.json')
        self.assertFalse(pc._templated_id("case9", "for n in (4, 9):\n    dump(out / f'case{n}_polyhedral.json', r)\n"))
        root = self.unzip(res)
        import subprocess
        r = subprocess.run([sys.executable, str(root / "repro" / "code" / "model.py")], capture_output=True, text=True,
                           cwd=str(self.tmp))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_octave_home_note(self):
        """Code that starts Octave with OCTAVE_HOME = the Python environment (8CJUZ7L4: sys.prefix; 8MW4HEAR: the
        conda env path, scrubbed to <python-env>) gets a README note; other code does not."""
        R = self.P / "rounds" / "A1"
        readme = self.names(pc.build_paper(self.cfg(), versions_fn=VF))["README.md"].decode()
        self.assertNotIn("OCTAVE_HOME", readme)
        for src in ("env = {**os.environ, 'OCTAVE_HOME': sys.prefix}\n",
                    "ENV = os.environ.copy(); ENV.update(OCTAVE_HOME='/home/ef/miniforge3/envs/ai4r-batch')\n"):
            w(R / "code" / "octave_call.py", "import os, sys\n" + src)
            readme = self.names(pc.build_paper(self.cfg(), versions_fn=VF))["README.md"].decode()
            self.assertIn("`OCTAVE_HOME` 设为 Python 环境的路径", readme)

    def test_no_ies134_part_explained(self):
        shutil.rmtree(self.P / "ies134")
        res = pc.build_paper(self.cfg(ies_state="skipped (not reproduced)"), versions_fn=VF)
        readme = self.names(res)["README.md"].decode()
        self.assertIn("`skipped (not reproduced)`", readme)
        self.assertIn("本包没有 IES134 部分", readme)
        self.assertNotIn("### IES134 部分", readme)
        self.assertNotIn("10.7500/AEPS20250627005", self.names(res)["NOTICE"].decode())

    def test_unguarded_targets_read_is_reported(self):
        R = self.P / "rounds" / "A1" / "code"
        w(R / "diag.py", "import json\nV = ROOT / 'targets_visible.json'\nif V.exists():\n    print(1)\n")
        res = pc.build_paper(self.cfg(), versions_fn=VF)
        self.assertFalse(res["notes"]["needs_targets"])
        self.assertIn("仅用于诊断", self.names(res)["README.md"].decode())
        w(R / "tierc.py", "import json\nS = json.loads((ROOT/'targets_visible.json').read_text())['targets']\n")
        res = pc.build_paper(self.cfg(), versions_fn=VF)
        self.assertTrue(res["notes"]["needs_targets"])
        readme = self.names(res)["README.md"].decode()
        self.assertIn("不只是诊断", readme)
        self.assertNotIn("仅用于诊断", readme)

    def test_paper_text_mention_is_not_a_read(self):
        w(self.P / "rounds" / "A1" / "code" / "report.py", "S = 'source: paper/paper.md A1/A3; tables'\n")
        res = pc.build_paper(self.cfg(), versions_fn=VF)
        self.assertFalse(res["notes"]["needs_paper_text"])
        w(self.P / "rounds" / "A1" / "code" / "read.py", "T = (ROOT / 'paper' / 'paper.md').read_text()\n")
        self.assertTrue(pc.build_paper(self.cfg(), versions_fn=VF)["notes"]["needs_paper_text"])

    def test_k4080_sealed_path_matches_the_server_layout(self):
        """Both compute hosts keep the sealed copies at ~/ai4r-batch-sealed/<KEY>/src_supplied (the tier-C author code
        the author-header and modified-author-code checks compare against)."""
        import build_packages as bp
        for host, hc in bp.HOSTS.items():
            self.assertEqual(hc["sealed"].format(key="K1"), "ai4r-batch-sealed/K1/src_supplied", host)

    def test_supplied_reads_listed_in_readme(self):
        """Literals such as ROOT / 'paper/supplied/case_data', a variable extended with P / 'gaslib-582-G.m' and
        .rglob('*.xlsx') count as reads of the supplied folder and are listed with the part whose code reads them;
        prose strings ('are supplied') do not count."""
        R = self.P / "rounds" / "A1" / "code"
        w(R / "model.py", "from pathlib import Path\nROOT = Path(__file__).resolve().parents[1]\n"
                          "P = ROOT / 'paper/supplied/case_data'\ntext = (P / 'gaslib-582-G.m').read_text()\n"
                          "x = next((ROOT / 'paper' / 'supplied' / 'extra').rglob('*.xlsx'))\n"
                          "note = 'No reactive ratings are supplied: use the nameplate'\n")
        refs = pc.supplied_refs({"repro/code/model.py": (R / "model.py").read_bytes()})
        self.assertEqual([x["path"] for x in refs], ["paper/supplied/case_data", "paper/supplied/extra/**/*.xlsx"])
        self.assertEqual(refs[0]["datasets"][0]["instance"], "GasLib-582")
        self.assertEqual(pc.supplied_refs({"repro/code/a.py": b"msg = 'values are supplied by the user'\n"}), [])
        g = pc.supplied_refs({"repro/code/b.py": b"base = next((ROOT / 'paper/supplied/case_data').glob(f'unpacked__GasLib-{n}*'))\n"})
        self.assertEqual(g[0]["path"], "paper/supplied/case_data/unpacked__GasLib-*")
        readme = self.names(pc.build_paper(self.cfg(), versions_fn=VF))["README.md"].decode()
        self.assertIn("`paper/supplied/case_data`（repro/ 的代码；GasLib-582，公开数据集，https://gaslib.zib.de", readme)
        self.assertIn("`paper/supplied/extra/**/*.xlsx`", readme)

    def test_ies134_paper_text_read_is_flagged_per_step(self):
        """An IES134 script that hashes ROOT / 'paper/paper.md' (not shipped) gets a README warning naming its step and
        where to put the paper; a provenance field file='paper/paper.md' is not a read."""
        I = self.P / "ies134"
        w(I / "REPORT_IES134.md", "# r\n\n复现：`python code/run_ies134.py`，再运行 `code/finalize.py`。\n")
        w(I / "code" / "run_ies134.py", "ROOT = Path(__file__).resolve().parents[1]\n"
                                        "meta = dict(file='paper/paper.md', line=13)\n"
                                        "dump(ROOT / 'ies134_results.json', res)\n")
        w(I / "code" / "finalize.py", "ROOT = Path(__file__).resolve().parents[1]\n"
                                      "res = json.loads((ROOT / 'ies134_results.json').read_text())\n"
                                      "res['sha'] = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in [\n"
                                      "    ROOT / 'paper/paper.md', ROOT / 'kit/case_ies134_abc1.json']}\n"
                                      "dump(ROOT / 'ies134_results.json', res)\n")
        self.assertFalse(pc.reads_paper_text((I / "code" / "run_ies134.py").read_text()))
        self.assertTrue(pc.reads_paper_text((I / "code" / "finalize.py").read_text()))
        readme = self.names(pc.build_paper(self.cfg(), versions_fn=VF))["README.md"].decode()
        self.assertIn("PYTHONPATH=kit python code/finalize.py     # 第 2/2 步；需要论文全文 paper.md（见下）", readme)
        self.assertNotIn("code/run_ies134.py     # 第 1/2 步；需要", readme)
        self.assertIn("第 2/2 步（`code/finalize.py`）运行时读取论文全文", readme)
        self.assertIn("`ies134/paper/paper.md`", readme)

    def test_ies134_shell_driver_named_in_report(self):
        """REPORT_IES134.md names `bash code/run_all.sh`, which ships: that is the command (EXWW2Z3R), with the scripts
        it runs in its own order; a script that reads and rewrites ies134_results.json is an updater, and a read
        guarded by exists() (resume) does not make the main run a reader."""
        I = self.P / "ies134"
        (I / "run_ies134.py").unlink()
        w(I / "REPORT_IES134.md", "# r\n\n复现：`bash code/run_all.sh`（正式计时与核验）。\n")
        w(I / "code" / "run_all.sh", '#!/usr/bin/env bash\nset -euo pipefail\ncd -- "$(dirname -- "$0")/.."\n'
                                     "python code/run_ies134.py\npython code/audit_results.py\n")
        w(I / "code" / "run_ies134.py", "if os.environ.get('R') == '1' and (ROOT / 'ies134_results.json').exists():\n"
                                        "    prev = json.loads((ROOT / 'ies134_results.json').read_text())\n"
                                        "dump(ROOT / 'ies134_results.json', results)\n")
        w(I / "code" / "audit_results.py", "res = json.loads((ROOT / 'ies134_results.json').read_text())\n"
                                           "ex.dump(ROOT / 'ies134_results.json', res)\n")
        w(I / "code" / "diagnose.py", '"""Extra diagnosis."""\nres = json.loads((ROOT / "ies134_results.json").read_text())\n')
        steps, others = pc.ies134_sequence({"ies134/" + p.relative_to(I).as_posix(): p.read_bytes()
                                            for p in I.rglob("*") if p.is_file() and "kit" not in p.parts})
        self.assertEqual(steps, [("code/run_all.sh", "")])
        self.assertEqual([e for e, _ in others], ["code/diagnose.py"])
        self.assertEqual(pc.shell_driver_scripts("code/run_all.sh", (I / "code" / "run_all.sh").read_text(),
                                                 {"code/run_ies134.py", "code/audit_results.py"}),
                         ["code/run_ies134.py", "code/audit_results.py"])
        readme = self.names(pc.build_paper(self.cfg(), versions_fn=VF))["README.md"].decode()
        self.assertIn('PYTHONPATH="$PWD/kit" bash code/run_all.sh     # REPORT_IES134.md 给出的运行命令：依次运行 '
                      "`code/run_ies134.py`、`code/audit_results.py`", readme)
        self.assertNotIn("没有写明运行命令", readme)
        self.assertNotIn("PYTHONPATH=kit python code/audit_results.py", readme)
        self.assertIn("`code/diagnose.py`（Extra diagnosis.；读取 ies134_results.json）", readme)
        self.assertIn("bash code/run_all.sh", readme.split("## English", 1)[1])
        # without the driver line, the in-place updater is labelled as such and the main run as the writer
        w(I / "REPORT_IES134.md", "# r\n")
        readme = self.names(pc.build_paper(self.cfg(), versions_fn=VF))["README.md"].decode()
        self.assertIn("PYTHONPATH=kit python code/run_ies134.py     # 写入 ies134_results.json", readme)
        self.assertIn("PYTHONPATH=kit python code/audit_results.py     # 读取并更新 ies134_results.json", readme)

    def test_public_dataset_conversion_credited_not_paper_derived(self):
        """Files the code converts from a supplied GasLib network (CC BY 3.0, no licence in the MANIFEST) ship with the
        GasLib credit and licence in NOTICE and are not listed as paper-derived inputs (JE5WJYU7 gas40_*.csv); run
        logs (run_stdout.txt, *_stdout.txt) are not shipped; other run outputs of the work folder are not inputs."""
        lens = [round(3.0710852297 + 1.7316 * i, 10) for i in range(45)]
        SUP = self.P / "work" / "paper" / "supplied"
        w(SUP / "MANIFEST.json", {"files": [{"path": "case_data/GasLib-40-v1", "role": "case_data"}]})
        w(SUP / "case_data" / "GasLib-40-v1" / "GasLib-40-v1.net",
          "<network>\n" + "\n".join(f'<pipe id="p{i}"><length unit="km" value="{v}"/></pipe>' for i, v in
                                     enumerate(lens)) + "\n</network>\n")
        D = self.P / "work" / "data"
        w(D / "gas40_pipes.csv", "pipe,length_km\n" + "\n".join(f"{i},{v:.6g}" for i, v in enumerate(lens)))
        w(D / "gas40_nodes.csv", "node,p\n1,0\n2,725\n")
        w(D / "verification.json", {"ok": True})
        w(D / "hand_table.csv", "a,b\n1,2\n")
        w(D / "run_stdout.txt", "solver says hi\n")
        w(D / "run_stderr.txt", "")
        w(self.P / "ies134" / "ies134_data" / "verification_stdout.txt", "ok\n")
        R = self.P / "rounds" / "A1" / "code"
        w(R / "run.py", "from pathlib import Path\nimport numpy as np\nROOT = Path(__file__).resolve().parents[1]\n"
                        "OUT = ROOT / 'data'\nraw = ROOT / 'paper/supplied/case_data/GasLib-40-v1'\n"
                        "for name in ['gas40']:\n    df.to_csv(OUT / f'{name}_pipes.csv', index=False)\n"
                        "    nodes.to_csv(\n        OUT / f'{name}_nodes.csv', index=False)\n"
                        "(OUT / 'verification.json').write_text('{}')\nH = pd.read_csv(OUT / 'hand_table.csv')\n")
        res = pc.build_paper(self.cfg(), versions_fn=VF)
        f = self.names(res)
        for n in ("repro/data/gas40_pipes.csv", "repro/data/gas40_nodes.csv", "repro/data/verification.json"):
            self.assertIn(n, f)
        for n in ("repro/data/run_stdout.txt", "repro/data/run_stderr.txt", "ies134/ies134_data/verification_stdout.txt"):
            self.assertNotIn(n, f)
        notice = f["NOTICE"].decode()
        ds = notice.split("public data set GasLib-40", 1)[1].split("\n- ", 1)[0]
        self.assertIn("CC BY 3.0", ds)
        self.assertIn("doi:10.3390/data2040040", ds)
        self.assertIn("repro/data/gas40_pipes.csv", ds)
        self.assertIn("repro/data/gas40_nodes.csv", ds)        # written by the same code next to it
        self.assertNotIn("verification.json", notice)          # a run output: platform result, Apache-2.0
        self.assertNotIn("repro/data/gas40_pipes.csv", notice.split("Inputs the platform extracted", 1)[-1]
                         if "Inputs the platform extracted" in notice else "")
        self.assertIn("repro/data/hand_table.csv", notice.split("Other data files of the platform", 1)[1])
        self.assertEqual(res["notes"]["dataset_derived"], ["repro/data/gas40_nodes.csv", "repro/data/gas40_pipes.csv"])
        # a data set without a known licence stays omitted (transcription rule unchanged)
        self.assertIsNone(pc.known_dataset("case_data/Data_net.xlsx"))

    def test_written_files_are_outputs(self):
        src = ("df.to_csv(ART / f'{self.name}_trajectories.csv', index=False)\n"
               "(ROOT / f'audit/k{k}_solutions.json').write_text(s)\nnp.savez(ROOT / 'artifacts' / f'debug_{tag}.npz', x=x)\n"
               "path = ROOT / 'data' / 'run_audit.json'\ndump(path, audit)\nfig.savefig(FIG / 'a.png')\n"
               "pd.DataFrame(rows).to_csv(\n    ROOT / 'data' / 'boundary_inputs.csv', index=False)\n"
               "savejson(ROOT / 'code/oracle_validation.json', rows)\n")
        rx = pc.written_files({"repro/code/run.py": src.encode()})
        for n in ("seq_trajectories.csv", "k3_solutions.json", "debug_tight.npz", "run_audit.json", "boundary_inputs.csv",
                  "oracle_validation.json"):
            self.assertTrue(any(r.match(n) for r in rx), n)
        self.assertFalse(any(r.match("belgian_nodes.csv") for r in rx))

    def test_audit_exclusions_and_score_wording_in_readme(self):
        R = self.P / "rounds" / "A1"
        w(R / "score.json", {"n_ok": 3, "n": 4, "rows": [
            {"id": "T1", "status": "ok", "ref": 1.0, "got": 1.0}, {"id": "T2", "status": "ok", "ref": 2.0},
            {"id": "T3", "status": "ok"}, {"id": "T4", "status": "off"},
            {"id": "T5", "status": "skip", "reason": "audit: 审计剔除（两名复核员一致）：Table 3 prints 0 certificates"},
            {"id": "T6", "status": "skip", "reason": "audit: Printed ($8227.6, Sec. 4)"},
            {"id": "T7", "status": "missing"}]})
        readme = self.names(pc.build_paper(self.cfg(), versions_fn=VF))["README.md"].decode()
        self.assertIn("论文的 7 个候选目标中有 2 个经校核剔除、不计入得分", readme)
        self.assertIn("- `T5`：Table 3 prints 0 certificates", readme)
        self.assertIn("- `T6`：Printed ($8227.6, Sec. 4)", readme)
        self.assertNotIn("封存的隐藏目标", readme)
        self.assertIn("`repro/score.json` 含评分所用的论文已发表目标值", readme)
        self.assertIn("repro/score.json contains the paper's published target values used for scoring", readme)
        self.assertIn("2 of 7 candidate targets were removed from scoring by an independent check", readme)
        self.assertEqual(pc.audit_exclusions(b"not json"), ([], 0))
        self.assertIn("- 工程迁移：修改后迁移到工程模型库（IES134）", readme)
        self.assertIn("- 通过层级：隐去原文结果", readme)

    def test_empty_file_never_matches_an_author_file(self):
        w(self.P / "work" / "paper" / "supplied" / "author_code" / "tb" / "docs" / ".placeholder", b"")
        w(self.P / "rounds" / "A1" / "code" / "octave_outputs" / "benchmark.lock", b"")
        res = pc.build_paper(self.cfg(), versions_fn=VF)
        self.assertIn("repro/code/octave_outputs/benchmark.lock", self.names(res))
        self.assertFalse(any("benchmark.lock" in o["path"] for o in res["omitted"]))

    def test_missing_round_fails(self):
        cfg = self.cfg(best={"tag": "B2", "verdict": "reproduced"})
        with self.assertRaises(SystemExit):
            pc.build_paper(cfg)

    def test_soft_cap(self):
        files = {f"repro/figures/d{i}.csv": b"x" * (4 * 1024 * 1024) for i in range(9)}
        files["repro/code/run.py"] = b"x" * 10
        om = []
        pc._soft_cap(files, om)
        self.assertLessEqual(sum(len(b) for b in files.values()), pc.SOFT_CAP)
        self.assertIn("repro/code/run.py", files)
        self.assertTrue(om and all(o["reason"].startswith(pc.R_CAP) for o in om))


class CasePackageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="casetest_"))
        J = self.tmp / "solve" / "JOB1"
        w(J / "out" / "solution.public.md", "# 回答\n首选方法是 X。数据在 /Users/someone/ARIS/x.csv。\n")
        w(J / "out" / "solution.md", "INTERNAL")
        w(J / "out" / "requested.bib", "@article{a1,\n title={A}\n}\n")
        w(J / "out" / "turns" / "T1" / "answer.public.md", "第一轮追问的回答\n")
        w(J / "out" / "turns" / "T1" / "answer.md", "INTERNAL")
        w(J / "out" / "turns" / "T1" / "requested.bib", "@article{a1,\n title={A}\n}\n@article{b2,\n title={B}\n}\n")
        w(J / "out" / "turns" / "T1" / "figures" / "conv.png", PNG)
        w(J / "out" / "turns" / "T1" / "figures" / "conv.csv", "it,res\n1,0.1\n")
        w(J / "out" / "search_evidence" / "page.png", PNG)
        w(J / "out" / "search_evidence" / "fetch.py", "x")
        w(J / "work" / "stage" / "ABCD1234" / "work" / "code" / "run.py", "import numpy\nprint(1)\n")
        w(J / "work" / "stage" / "ABCD1234" / "work" / "code" / ".cache" / "f.py", "x")
        w(J / "work" / "parse" / "T2" / "markdown.md", "FULL TEXT")
        w(J / "work" / "parse" / "T2" / "x.py", "x")
        w(J / "fulltext" / "F1.md", "FULL TEXT")
        w(J / "fulltext" / "x.py", "x")
        w(J / "input" / "upload.py", "x")
        w(J / "logs" / "a.log", "x")
        w(J / "work" / "kit" / "k.py", "x")
        w(J / "work" / "sim" / "leak.py", f"K = '{FAKE_KEY}'\n")
        # the case's own code (a turn folder of the job) and a duplicate of it
        w(J / "work" / "T1" / "sim.py", "import numpy as np\nimport iesresults\nprint(np.pi)\n")
        w(J / "out" / "turns" / "T1" / "sim_copy.py", "import numpy as np\nimport iesresults\nprint(np.pi)\n")
        # other papers' staged data and a copy of a staged file outside the stage folder
        w(J / "work" / "stage" / "ABCD1234" / "work" / "case_data" / "net.xlsx", b"PK\x03\x04 author data")
        w(J / "work" / "stage" / "ABCD1234" / "ies134" / "method" / "code" / "run.py", "import numpy\nprint(1)\n")
        w(J / "out" / "turns" / "T1" / "figures" / "run.py", "import numpy\nprint(1)\n")
        w(J / "work" / "QWER5678" / "work" / "code" / "model.py", "print('staged elsewhere')\n")
        w(J / "work" / "T1" / "gpl_cfg.json", "x")
        w(J / "out" / "turns" / "T1" / "figures" / "fig3_digitized.csv", "t,y\n0,1\n")
        w(J / "out" / "turns" / "T1" / "figures" / "vendor.csv", "# GNU General Public License v3\na\n1\n")
        self.J = J
        self.case = {"id": "case_test", "job": "JOB1", "title": "测试案例", "problem": "原始提问，用 IES134 验证",
                     "engine": "Codex", "events": [{"kind": "user", "turn": 0, "text": "原始提问"},
                                                   {"kind": "user", "turn": 1, "text": "追问一：改用附件（Mendeley 公开数据集 ab12cd v1）",
                                                    "files": ["Data_net.xlsx"]}]}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_case_package(self):
        out = self.tmp / "case_test.zip"
        res = pc.build_case(self.case, self.J, {"object": "对象", "scene": "场景", "goal": "目标"}, out,
                            "Apache License\n",
                            versions_fn=lambda mods: {m: (m, "1.0" if m == "numpy" else None) for m in mods})
        self.assertEqual(res["problems"], [])
        with zipfile.ZipFile(out) as z:
            f = {n.split("/", 1)[1]: z.read(n) for n in z.namelist()}
            self.assertTrue(all(n.startswith("case_test_case/") for n in z.namelist()))
        for n in ("README.md", "question.md", "answer.md", "references.bib", "figures/T1/conv.png",
                  "figures/T1/conv.csv", "code/work/T1/sim.py", "figures/T1/fig3_digitized.csv", "MANIFEST.sha256",
                  "LICENSE", "NOTICE", "requirements.txt"):
            self.assertTrue(n in f, n)
        om = {o["path"]: o["reason"] for o in res["omitted"]}
        # never other papers' staged code / data, nor copies of it, nor a second copy of the case's own code
        self.assertFalse(any("stage/" in n or "ABCD1234" in n or "QWER5678" in n for n in f), sorted(f))
        self.assertEqual(om.get("code/out/turns/T1/figures/run.py"), pc.R_STAGED)
        self.assertEqual(om.get("figures/T1/run.py") or om.get("code/out/turns/T1/figures/run.py"), pc.R_STAGED)
        self.assertEqual(om.get("code/work/QWER5678/work/code/model.py"), pc.R_STAGED)
        self.assertEqual(om.get("work/stage/ABCD1234/"), pc.R_STAGED)
        self.assertTrue(om.get("code/out/turns/T1/sim_copy.py", "").startswith(pc.R_DUP))
        self.assertEqual(om.get("figures/T1/vendor.csv"), pc.R_GPL)
        self.assertEqual(sum(1 for n in f if n.startswith("code/")), 1)
        for n in f:
            self.assertFalse(any(x in n for x in ("search_evidence", "parse/", "fulltext", "input/", "logs/",
                                                  "kit/", ".cache", "solution.md", "answer.md" if n.startswith("figures") else "\0")), n)
        self.assertNotIn("code/work/sim/leak.py", f)
        self.assertIn("code/work/sim/leak.py", {o["path"] for o in res["omitted"]})
        ans = f["answer.md"].decode()
        self.assertIn("首选方法", ans)
        self.assertIn("第一轮追问的回答", ans)
        self.assertIn("追问一", ans)
        self.assertNotIn("INTERNAL", ans)
        self.assertNotIn("/Users/", ans)
        self.assertEqual(f["references.bib"].decode().count("@article"), 2)
        q = f["question.md"].decode()
        self.assertIn("研究对象", q)
        self.assertIn("追问一", q)
        req = f["requirements.txt"].decode()
        self.assertIn("numpy==1.0", req)
        self.assertNotIn("iesresults", req)
        notice = f["NOTICE"].decode()
        self.assertIn("ABCD1234", notice)
        self.assertIn("NOT included", notice)
        self.assertIn("Data_net.xlsx", notice)
        self.assertIn("Mendeley 公开数据集 ab12cd v1", notice)
        self.assertIn("figures/T1/fig3_digitized.csv", notice)
        self.assertIn("10.7500/AEPS20250627005", notice)
        readme = f["README.md"].decode()
        self.assertIn("1 个本案例自己的仿真代码文件", readme)
        self.assertIn("`Data_net.xlsx`", readme)
        self.assertIn("`ABCD1234`", readme)


    def test_seven_agent_case_runs_from_the_package(self):
        J = self.tmp / "solve" / "JOB7"
        sample = sorted(p for p in pc.EXAMPLES.rglob("heat_pipe.csv"))[0]
        w(J / "input" / "attachments" / "heat_pipe.csv", sample.read_bytes())
        w(J / "out" / "record.json", "{}")
        w(J / "out" / "report.md", "# 报告\n结论。\n")
        w(J / "out" / "evaluation.json", "{}")
        w(J / "out" / "work" / "results.json", "{}")
        w(J / "out" / "work" / "case" / "case.json", "{}")
        w(J / "out" / "work" / "code" / "run_case.py", "print(1)\n")
        w(J / "out" / "rounds" / "r0" / "code" / "run_case.py", "print(0)\n")
        w(J / "out" / "rounds" / "r0" / "old.png", PNG)
        case = {"id": "case_seven", "job": "JOB7", "title": "案例", "problem": "问题",
                "events": [{"kind": "user", "turn": 0, "text": "问题", "files": ["heat_pipe.csv"]}]}
        out = self.tmp / "case_seven.zip"

        def names():
            res = pc.build_case(case, J, {}, out, "Apache License\n", versions_fn=lambda mods: {})
            self.assertEqual(res["problems"], [])
            with zipfile.ZipFile(out) as z:
                return {n.split("/", 1)[1] for n in z.namelist()}, z.read("case_seven_case/README.md").decode()
        have, readme = names()
        self.assertLessEqual({"data/heat_pipe.csv", "code/out/work/case/case.json", "code/out/work/code/run_case.py", "answer.md",
                              "results/results.json", "results/evaluation.json"}, have)
        self.assertFalse([n for n in have if "rounds" in n])
        self.assertIn("python out/work/code/run_case.py", readme)
        # a user's own file is never shipped, nor the case built from it
        w(J / "input" / "attachments" / "heat_pipe.csv", "pipe,from\n1,2\n")
        w(J / "out" / "work" / "code" / "data" / "copy.csv", "pipe,from\n1,2\n")
        have, readme = names()
        self.assertFalse([n for n in have if n.startswith("data/") or n.endswith(("case.json", "copy.csv"))])
        self.assertIn("未随包分发", readme)

    def test_case_readme_lists_only_what_ships(self):
        """No code and no figures: the README headline and the English line do not promise simulation code, and work/
        files the answer names get a note in answer.md."""
        J = self.tmp / "solve" / "JOB2"
        w(J / "out" / "solution.public.md", "# 回答\n结果由 `work/T1/run_final.py` 生成，数据在 work/T1/data/*.json。\n")
        case = {"id": "case_nocode", "job": "JOB2", "title": "无代码案例", "problem": "提问", "engine": "Codex",
                "events": [{"kind": "user", "turn": 0, "text": "提问"}]}
        out = self.tmp / "case_nocode.zip"
        res = pc.build_case(case, J, {}, out, "Apache License\n", versions_fn=lambda mods: {})
        self.assertEqual(res["problems"], [])
        with zipfile.ZipFile(out) as z:
            f = {n.split("/", 1)[1]: z.read(n).decode("utf-8", "ignore") for n in z.namelist()}
        head = f["README.md"].split("## 题目", 1)[0]
        self.assertNotIn("仿真代码、", head)
        self.assertNotIn("图表与仿真代码", head)
        self.assertNotIn("本包不含仿真代码", f["README.md"])  # 2026-12-03: plain wording, no "does not contain" line
        self.assertIn("未随包分发", f["README.md"].split("## 文件", 1)[1])
        self.assertNotIn("sim/", f["README.md"])
        self.assertNotIn("simulation code (code", f["README.md"])
        self.assertIn("that working code is not included", f["README.md"])
        self.assertIn("`work/T1/run_final.py`", f["answer.md"].split("关于回答中提到的文件", 1)[1])
        self.assertIn("`work/T1/data/*.json`", f["answer.md"])
        self.assertIn("not included", f["answer.md"])
        self.assertNotIn("and code)", f["NOTICE"].splitlines()[0])
        self.assertNotIn("figures and simulation code", f["NOTICE"])

    def test_case_package_with_simulation(self):
        """cases/engineering_sims/<id>/ ships under sim/ (whitelisted files only, byte-identical, in MANIFEST); the
        README describes sim/ and how to run it; the root requirements.txt ignores sim/ (it has its own)."""
        sd = self.tmp / "sims" / "case_test"
        sim_py = "import numpy as np\nimport scipy\nimport matplotlib\nprint(np.pi)\n"
        w(sd / "sim.py", sim_py)
        w(sd / "README.md", "# 仿真验证\n数据：公开算例（CC BY 4.0）。\n")
        w(sd / "requirements.txt", "numpy>=1.24\nscipy>=1.10\nmatplotlib>=3.7\n")
        res_json = {"case": "case_test", "status": "partial", "title_zh": "测试仿真验证", "system_zh": "33 节点系统",
                    "method_zh": "牛顿法", "baseline_zh": "前推回代", "conclusion_zh": "结论：收敛。负荷 50%%。",
                    "runtime_s": 12.4, "python": "3.9.12", "packages": {"numpy": "2.0.2"}}
        w(sd / "results.json", json.dumps(res_json, ensure_ascii=False))
        w(sd / "figures" / "conv.png", PNG)
        w(sd / "figures" / "notes.txt", "not shipped")
        w(sd / "scratch.py", "not shipped")
        w(sd / "__pycache__" / "sim.cpython-39.pyc", b"\x00")
        out = self.tmp / "case_sim.zip"
        res = pc.build_case(self.case, self.J, {}, out, "Apache License\n", sim_dir=sd,
                            versions_fn=lambda mods: {m: (m, "1.0") for m in mods})
        self.assertEqual(res["problems"], [])
        self.assertEqual(res["n_sim"], 5)
        self.assertEqual(res["sim_status"], "partial")
        with zipfile.ZipFile(out) as z:
            f = {n.split("/", 1)[1]: z.read(n) for n in z.namelist()}
        sims = sorted(n for n in f if n.startswith("sim/"))
        self.assertEqual(sims, ["sim/README.md", "sim/figures/conv.png", "sim/requirements.txt", "sim/results.json", "sim/sim.py"])
        self.assertEqual(f["sim/sim.py"].decode(), sim_py)
        self.assertEqual(f["sim/figures/conv.png"], PNG)
        man = f["MANIFEST.sha256"].decode()
        for n in sims:
            self.assertIn(f"{hashlib.sha256(f[n]).hexdigest()}  {n}", man)
        self.assertNotIn("scipy", f["requirements.txt"].decode())  # root requirements: the solve code only
        readme = f["README.md"].decode()
        self.assertNotIn("本包不含仿真代码", readme)
        self.assertIn("`sim/`：仿真验证", readme)
        self.assertIn("## 仿真验证（部分通过）", readme)
        self.assertIn("cd sim", readme)
        self.assertIn("python sim.py      # 约 12 s", readme)
        self.assertIn("Python 3.9.12、numpy 2.0.2", readme)
        self.assertIn("负荷 50%。", readme)
        self.assertIn("python sim.py", readme.split("## English", 1)[1])
        notice = f["NOTICE"].decode()
        self.assertIn("verification simulation in sim/", notice)
        self.assertIn("sim/README.md", notice)

    def test_case_without_valid_simulation_ships_no_sim(self):
        sd = self.tmp / "sims" / "case_test"
        w(sd / "README.md", "x")
        w(sd / "results.json", "{broken")
        w(sd / "sim.py", "print(1)\n")
        res = pc.build_case(self.case, self.J, {}, self.tmp / "c.zip", "Apache License\n", sim_dir=sd,
                            versions_fn=lambda mods: {})
        self.assertEqual((res["n_sim"], res["sim_status"]), (0, None))
        res = pc.build_case(self.case, self.J, {}, self.tmp / "d.zip", "Apache License\n", sim_dir=self.tmp / "nope",
                            versions_fn=lambda mods: {})
        self.assertEqual(res["n_sim"], 0)


if __name__ == "__main__":
    unittest.main()
