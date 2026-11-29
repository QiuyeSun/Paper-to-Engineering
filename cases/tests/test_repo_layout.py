"""Repository-level integration checks (integration track): root pytest configuration, licence boundary of legacy/,
default environment profile, ignore rules and the top-level README.
"""
import hashlib
import re
import subprocess
from collections import defaultdict
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
PYPROJECT = (REPO / "pyproject.toml").read_text(encoding="utf-8")


def _toml_list(key: str) -> list:
    m = re.search(rf"^{key}\s*=\s*\[(.*?)\]", PYPROJECT, re.S | re.M)
    assert m, key
    return re.findall(r'"([^"]+)"', m.group(1))


def _repo_files() -> list:
    """Tracked and untracked-but-not-ignored files when git is available, else every file (server copies)."""
    try:
        out = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=REPO, capture_output=True,
                             text=True, check=True, timeout=60, encoding="utf-8", errors="replace").stdout.splitlines()
        return [REPO / p for p in out if (REPO / p).is_file()]
    except (OSError, subprocess.SubprocessError):
        skip = {".git", "__pycache__", ".pytest_cache"}
        gi = (REPO / ".gitignore").read_text(encoding="utf-8").splitlines() if (REPO / ".gitignore").exists() else []
        top = {x.strip().strip("/") for x in gi if x.strip().startswith("/") and x.strip().endswith("/")}
        return [p for p in REPO.rglob("*") if p.is_file() and not skip & set(p.relative_to(REPO).parts)
                and p.relative_to(REPO).parts[0] not in top]


def test_root_pytest_covers_every_package_and_basenames_are_unique():
    paths = _toml_list("testpaths")
    for need in ("iescore/tests", "providers/tests", "ies134/research/tests", "adapters/octave/ref_v1/tests",
                 "cases/tests", "ies134/tests", "evaluator/tests", "postprocess/tests", "methods/vsi2019/tests",
                 "iesresults/tests", "paperflow/read/tests", "paperflow/plot/tests", "paperflow/repro/tests",
                 "env/mineru/tests", "cases/benchmarks/zhu2021_pcmp/tests"):
        assert need in paths, need
    assert "iescore" in _toml_list("pythonpath")
    seen = defaultdict(list)
    for tp in paths:
        for f in (REPO / tp).rglob("test_*.py"):
            seen[f.name].append(f.relative_to(REPO).as_posix())
    dup = {k: v for k, v in seen.items() if len(v) > 1}
    assert not dup, f"duplicate test basenames break the default pytest import mode: {dup}"
    on_disk = {p.parent.relative_to(REPO).as_posix() for p in _repo_files()
               if p.name.startswith("test_") and p.suffix == ".py"
               and "legacy" not in p.parts and "candidate" not in p.parts}
    assert {d for d in on_disk if not any(d == t or d.startswith(t + "/") for t in paths)} == set(), \
        "test directories outside the root testpaths"


def test_from_conftest_imports_have_their_own_conftest(tmp_path):
    """`from conftest import x` is routed to the module's nearest conftest.py by cases/tests/conftest.py
    (ConftestRouter); every directory that relies on it must have that conftest.py."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("_ai4r_router", REPO / "cases" / "tests" / "conftest.py")
    router = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(router)
    paths = _toml_list("testpaths")
    assert "cases/tests" in paths
    for tp in paths:
        for f in (REPO / tp).rglob("test_*.py"):
            if "from conftest import" in f.read_text(encoding="utf-8"):
                c = router.nearest_conftest(f)
                assert c is not None and REPO in c.parents, f
    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / "conftest.py").write_text("X = 1\n", encoding="utf-8")
    assert router.nearest_conftest(tmp_path / "a" / "b" / "test_x.py", stop=tmp_path) == (tmp_path / "conftest.py").resolve()
    assert router.nearest_conftest(tmp_path / "a" / "b" / "test_x.py", stop=tmp_path / "a") is None

    class PM:
        def __init__(self, mods):
            self.mods = mods

        def get_plugins(self):
            return self.mods

    class M:
        __file__ = str(tmp_path / "conftest.py")
    r = router.ConftestRouter(PM([object(), M]))
    assert r.module_for((tmp_path / "conftest.py").resolve()) is M


def test_no_copy_of_a_legacy_file_outside_legacy():
    """Engines read the Demo from $IES134_DEMO_DIR or legacy/demo_mef; legacy/ must be removable for the public
    release, so no byte-identical copy may live elsewhere in the Apache-licensed tree."""
    leg = REPO / "legacy"
    if not leg.is_dir():
        pytest.skip("legacy/ removed (public release layout)")
    want = {hashlib.sha256(p.read_bytes()).hexdigest(): p.relative_to(REPO).as_posix()
            for p in leg.rglob("*.m")}
    copies = [(p.relative_to(REPO).as_posix(), want[h]) for p in _repo_files()
              if "legacy" != p.relative_to(REPO).parts[0] and p.suffix == ".m"
              and (h := hashlib.sha256(p.read_bytes()).hexdigest()) in want]
    assert copies == [], copies


def test_gitignore_keeps_small_reference_snapshots():
    lines = [x.strip() for x in (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()]
    assert lines.index("!cases/reference/*.npz") > lines.index("*.npz")
    assert lines.index("!cases/reference/*.mat") > lines.index("*.mat")


def test_one_gitignore_keeps_the_protocol_file_and_run_scratch_out():
    """One ignore file for the whole repository (release round 3: the nested research/.gitignore moved into the root
    .gitignore, anchored at /research/); the RQ-A protocol file and the per-run scratch stay out of git."""
    nested = [p.relative_to(REPO).as_posix() for p in _repo_files() if p.name == ".gitignore" and p.parent != REPO]
    assert nested == [], nested
    lines = [x.strip() for x in (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()]
    for rule in ("/research/rqa/split_D-H2000.json", "/research/*/candidate/ai4r-ies134/", "/research/*/candidate/.tmp/",
                 "/research/*/candidate/.srvq/", "/research/*/logs/.harness.lock", "/research/*/logs/scope_baseline/"):
        assert rule in lines, rule
    try:
        def ignored(rel):
            return subprocess.run(["git", "check-ignore", "-q", "--no-index", rel], cwd=REPO, capture_output=True,
                                  timeout=30).returncode == 0
        if subprocess.run(["git", "rev-parse", "--git-dir"], cwd=REPO, capture_output=True, timeout=30).returncode:
            raise OSError("not a git checkout")
    except (OSError, subprocess.SubprocessError):
        return                                          # server copies have no .git
    for rel in ("research/rqa/split_D-H2000.json", "research/dryrun_x/candidate/ai4r-ies134/a.py",
                "research/dryrun_x/candidate/.tmp/t", "research/dryrun_x/logs/.harness.lock",
                "research/dryrun_x/logs/scope_baseline/b.json"):
        assert ignored(rel), rel
    for rel in ("research/rqa/split_D-H2000.json.sha256", "research/rqa/D-H2000_dev.json",
                "research/dryrun_x/candidate/notes.txt", "research/dryrun_x/logs/state.json"):
        assert not ignored(rel), rel


def test_env_default_profile_is_core():
    sh = (REPO / "env" / "setup_env.sh").read_text(encoding="utf-8")
    assert "PROFILE=${PROFILE:-core}" in sh
    assert 'DEFAULT_ENV=ai4r-ies;' not in sh                   # the unprofiled env name is no longer a default
    assert "default profile is `core`" in (REPO / "env" / "README.md").read_text(encoding="utf-8")


def test_root_readme_matches_registry_and_cli():
    text = (REPO / "docs" / "TOOLKIT_README.md").read_text(encoding="utf-8")
    reg = yaml.safe_load((REPO / "cases" / "registry.yaml").read_text(encoding="utf-8"))
    gates = yaml.safe_load((REPO / "cases" / "gates_v1.yaml").read_text(encoding="utf-8"))
    assert f"{len(reg['cases'])} case cards" in text and f"{len(gates['gates'])} three-tier gates" in text
    assert f"Gates v{gates['gates_version']}" in text
    for cmd in ("run-ref", "iescore", "research", "registry"):
        assert f"python -m ies134 {cmd}" in text, cmd
    assert "Windows" in text and "pip" in text and "AI4R_MENDELEY_DIR" in text and "IES134_DEMO_DIR" in text
    assert "44 case cards" not in text


def test_readme_pip_only_test_selection():
    """The pip-only quick start runs the whole suite: with numpy + scipy + pyyaml + pytest every package collects
    and the tests that need matplotlib, openpyxl or the Mendeley data skip (skip guards applied in release round 1)."""
    text = (REPO / "docs" / "TOOLKIT_README.md").read_text(encoding="utf-8")
    block = text.split("### Python only", 1)[1].split("###", 1)[0]
    assert "python -m pip install numpy scipy pyyaml pytest" in block
    line = next(ln for ln in block.splitlines() if ln.startswith("python -m pytest"))
    assert line.split() == ["python", "-m", "pytest", "-q"], line
    assert "matplotlib" in block and "openpyxl" in block and ".github/ci-requirements.txt" in block
    pp = (REPO / "postprocess" / "tests" / "test_postprocess.py").read_text(encoding="utf-8")
    assert 'importorskip("matplotlib"' in pp
    conf = (REPO / "methods" / "vsi2019" / "tests" / "conftest.py").read_text(encoding="utf-8")
    assert "openpyxl" in conf and "AI4R_MENDELEY_DIR" in conf


# ----------------------------------------------------------------------------- public-release layout (E-Q5 policy)
# legacy/ and data/external/ (CC BY-NC Mendeley data) must be removable: every test that needs them must skip with a
# clear message, and test code must locate the Demo through $IES134_DEMO_DIR (the shared convention), not a hard-coded
# legacy/demo_mef. Open items outside the integration track; remove an entry once its owner has fixed it (and update
# cases/registry.yaml E-Q5 policy_status).
# (ies134/research/tests/test_rqa.py was fixed by the runner track on 2026-10-26; the methods/vsi2019 skip guard was
# applied in release round 1.) Every removable item of RELEASE_LICENSING.yaml is covered by the simulation below.
PENDING_LAYOUT = {}
# test packages whose fixtures build cases from external data inside library code (invisible to the static scan):
# their conftest.py must skip the package when the data are absent; value = tokens that show such a guard
DATA_PACKAGES = {"methods/vsi2019/tests/": ("AI4R_MENDELEY_DIR", "DEFAULT_XLSX", "find_xlsx", "Mendeley")}
# test files kept byte-identical to a frozen research artifact (sha256 in the method's README): their data skip
# guards live in the sibling conftest.py, which must skip and name every listed test
FROZEN_TESTS = {"methods/rqa_m3/tests/test_unified.py": ("test_demo_abc1_agrees_with_M2",
                                                         "test_dev_flow_transition_regressions")}
_SKIP_RE = re.compile(r"pytest\.skip\(|importorskip\(|skipif\(|mark\.skip\b")
_MENDELEY_RE = re.compile(r"mendeley_rs6gw95g9y|Data_IEEE9-NGS6-DHS7")
_PLATFORM_ONLY_RE = re.compile(r"skipif\(\s*(?:sys\.platform|os\.name)\s*[=!]=\s*['\"][\w.]+['\"]\s*,")
_STRING_OPS = {"compile", "search", "match", "fullmatch", "findall", "finditer", "sub", "startswith", "endswith",
               "index", "count", "replace", "split", "format", "join_text"}      # text/regex operations, not reads


def _div_parts(n):
    import ast
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Div):
        return _div_parts(n.left) + _div_parts(n.right)
    return [n.value] if isinstance(n, ast.Constant) and isinstance(n.value, str) else [None]


def _is_demo_path(n) -> bool:
    import ast
    parts = _div_parts(n) if isinstance(n, ast.BinOp) else []
    return any(a == "legacy" and b == "demo_mef" for a, b in zip(parts, parts[1:]))


def _names_mendeley(n) -> bool:
    import ast
    parts = _div_parts(n) if isinstance(n, ast.BinOp) else \
        ([n.value] if isinstance(n, ast.Constant) and isinstance(n.value, str) else [])
    return any(isinstance(x, str) and _MENDELEY_RE.search(x) for x in parts)


def layout_violations(src: str) -> list:
    """Direct legacy/ or Mendeley readers in one test file that would break once the data are removed:
    - a hard-coded <...>/"legacy"/"demo_mef" path passed to a call (ignores $IES134_DEMO_DIR, no skip);
    - load_legacy(...) or a Mendeley file/dir name passed to a call inside a function (or module) without a skip
      guard (pytest.skip / importorskip / skipif / mark.skip in the function, its decorators, or pytestmark)."""
    import ast
    tree = ast.parse(src)
    out = []
    # a module-wide platform guard (e.g. the research harness tests skip on native Windows) is not a data guard
    module_guard = any(isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "pytestmark" for t in n.targets)
                       and _SKIP_RE.search(ast.get_source_segment(src, n) or "")
                       and not _PLATFORM_ONLY_RE.search(ast.get_source_segment(src, n) or "") for n in tree.body)

    def guarded(fn) -> bool:
        if module_guard:
            return True
        if fn is None:
            return False
        seg = ast.get_source_segment(src, fn) or ""
        decos = " ".join(ast.get_source_segment(src, d) or "" for d in fn.decorator_list)
        return bool(_SKIP_RE.search(seg) or _SKIP_RE.search(decos) or re.search(r"\bneeds_\w+", decos))

    def visit(node, fn):
        for ch in ast.iter_child_nodes(node):
            visit(ch, ch if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)) else fn)
        if not isinstance(node, ast.Call):
            return
        args = list(node.args) + [k.value for k in node.keywords]
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        if any(_is_demo_path(a) for a in args):
            out.append(f"line {node.lineno}: hard-coded legacy/demo_mef passed to {name}() "
                       "(resolve $IES134_DEMO_DIR, else legacy/demo_mef, else skip)")
        elif name == "load_legacy" and not guarded(fn):
            out.append(f"line {node.lineno}: load_legacy() without a skip guard")
        elif name not in _STRING_OPS and any(_names_mendeley(a) for a in args) and not guarded(fn):
            out.append(f"line {node.lineno}: Mendeley data read without a skip guard")

    visit(tree, None)
    return out


def _test_sources():
    for tp in _toml_list("testpaths"):
        for f in sorted((REPO / tp).rglob("*.py")):
            if "__pycache__" not in f.parts:
                yield f.relative_to(REPO).as_posix(), f


def _pending(rel: str):
    return next((k for k in PENDING_LAYOUT if rel == k or (k.endswith("/") and rel.startswith(k))), None)


def test_layout_scanner_flags_the_known_patterns():
    bad = ('import pytest\nfrom pathlib import Path\nREPO = Path(".")\n'
           '@pytest.fixture\ndef demo():\n    return load_legacy(REPO / "legacy" / "demo_mef")\n'
           'def f():\n    return load_legacy()\n'
           'def g():\n    return open("data/external/mendeley_rs6gw95g9y_v1/x.xlsx")\n')
    v = layout_violations(bad)
    assert len(v) == 3 and "hard-coded" in v[0] and "load_legacy() without" in v[1] and "Mendeley" in v[2]
    good = ('import pytest\n'
            'def f():\n    if not ok():\n        pytest.skip("legacy Demo absent")\n    return load_legacy()\n'
            '@needs_legacy\ndef g():\n    return load_legacy()\n'
            'LEGACY = ROOT / "legacy" / "demo_mef"\n'                       # a constant, not a read
            'def h():\n    assert d == ROOT / "legacy" / "demo_mef"\n'       # a comparison, not a read
            'X = ["legacy/demo_mef/MAIN.m", "mendeley_rs6gw95g9y"]\n'       # data in a list, not a read
            'R = re.compile(r"mendeley_rs6gw95g9y")\n')                       # a pattern, not a read
    assert layout_violations(good) == []
    assert "Mendeley" in layout_violations('def k():\n    return xl(REPO / "data" / "external" / "mendeley_rs6gw95g9y_v1")\n')[0]
    assert layout_violations('import pytest\npytestmark = pytest.mark.skipif(True, reason="x")\n'
                             'def f():\n    return load_legacy()\n') == []
    assert layout_violations('import pytest, sys\npytestmark = pytest.mark.skipif(sys.platform == "win32", '
                             'reason="POSIX hosts only")\ndef f():\n    return load_legacy()\n') != []


def test_legacy_and_external_data_readers_in_tests_skip_when_absent():
    """Static half of the E-Q5 check (the dynamic half: AI4R_LAYOUT_TEST=1 below)."""
    new, still_open = {}, set()
    for rel, f in _test_sources():
        v = layout_violations(f.read_text(encoding="utf-8"))
        if rel in FROZEN_TESTS:
            conf = f.parent / "conftest.py"
            src = conf.read_text(encoding="utf-8") if conf.exists() else ""
            v = [] if _SKIP_RE.search(src) and all(t in src for t in FROZEN_TESTS[rel]) else \
                v + ["frozen test file: the sibling conftest.py must skip and name " + ", ".join(FROZEN_TESTS[rel])]
        if v:
            (still_open.add(_pending(rel)) if _pending(rel) else new.setdefault(rel, v))
    for pkg, tokens in DATA_PACKAGES.items():
        conf = REPO / pkg / "conftest.py"
        src = conf.read_text(encoding="utf-8") if conf.exists() else ""
        if not (_SKIP_RE.search(src) and any(t in src for t in tokens)):
            (still_open.add(_pending(pkg)) if _pending(pkg) else new.setdefault(pkg, ["conftest.py has no data skip guard"]))
    assert new == {}, f"tests that break once legacy/ or data/external/ is removed: {new}"
    q5 = yaml.safe_load((REPO / "cases" / "registry.yaml").read_text(encoding="utf-8"))["user_questions"]["E-Q5"]
    if still_open:
        assert "not yet achieved" in q5["policy"], "open layout items exist: the registry must not claim the policy is met"
        for k in still_open:
            token = str(Path(k).parent.as_posix()) if k.endswith("/") else Path(k).name   # methods/vsi2019 | test_x.py
            assert token in q5["policy_status"], k
    elif "not yet achieved" in q5["policy"]:
        import warnings
        warnings.warn("every PENDING_LAYOUT item is fixed: update registry E-Q5 policy/policy_status and PENDING_LAYOUT")


def _load_sim():
    import importlib.util
    spec = importlib.util.spec_from_file_location("ai4r_public_release_sim", REPO / "cases" / "public_release_sim.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _manifest() -> dict:
    return yaml.safe_load((REPO / "RELEASE_LICENSING.yaml").read_text(encoding="utf-8"))


def test_release_manifest_covers_the_licence_boundary():
    """RELEASE_LICENSING.yaml is the single list of non-Apache material: it names legacy/, the Mendeley data, the
    IES-134 fixture rows, the legacy-output snapshots and the MATPOWER case-9 data; NOTICE lists every item; the
    user decision (legacy/, Mendeley data and fixture rows removable) holds."""
    m = _manifest()
    items = {it["path"]: it for it in m["items"]}
    for need in ("legacy/", "data/external/mendeley_rs6gw95g9y_v1/", "adapters/octave/ref_v1/tests/fixtures/",
                 "cases/reference/iescore_legacy_abc1-4.json", "cases/reference/R1_abc1_key_numbers.json",
                 "iescore/iescore/examples/case9_electric.json", "adapters/octave/ref_v1/ref_v1_engine.m"):
        assert need in items, need
    for must in ("legacy/", "data/external/mendeley_rs6gw95g9y_v1/", "adapters/octave/ref_v1/tests/fixtures/"):
        assert items[must]["removable_for_public_release"] is True, must
    notice = (REPO / "NOTICE").read_text(encoding="utf-8")
    for p in items:
        assert p.rstrip("/") in notice, f"NOTICE does not name {p}"
    assert "RELEASE_LICENSING.yaml" in notice
    # every data directory under data/external/ is in the manifest (no unlisted third-party data)
    ext = REPO / "data" / "external"
    if ext.is_dir():
        for d in ext.iterdir():
            if d.is_dir():
                assert f"data/external/{d.name}/" in items, d.name
    # every research record directory (research/* except the templates and the RQ-A protocol files) and docs/dataset/
    # hold legacy outputs or IES-134-derived results: each needs a manifest decision before it is committed
    unlisted = [d for d in _record_dirs() if not _covered(d, items)]
    assert unlisted == [], f"directories without a RELEASE_LICENSING.yaml item: {unlisted}"
    # `release_tree: public` only on a tree that really lacks every removable item
    assert m.get("release_tree", "private") in ("private", "public")
    if m.get("release_tree") == "public":
        left = [p for p, it in items.items() if it["removable_for_public_release"] and (REPO / p.rstrip("/")).exists()]
        assert left == [], f"release_tree: public, but removable items are present: {left}"
    sim = _load_sim()
    assert [it["path"] for it in sim.removable_items(m)] == [p for p, it in items.items()
                                                             if it["removable_for_public_release"] is True]


RECORD_ROOTS = ("research", "docs/dataset")          # research/<record>/ and docs/dataset/ need a manifest item
RESEARCH_OWN = ("templates", "rqa")                  # the project's own templates and RQ-A protocol files


def _record_dirs(files=None) -> list:
    """Git-visible record directories ('research/<d>/' except RESEARCH_OWN, and 'docs/dataset/')."""
    out = set()
    for f in (_repo_files() if files is None else files):
        parts = f.relative_to(REPO).parts
        if len(parts) >= 3 and parts[0] == "research" and parts[1] not in RESEARCH_OWN:
            out.add(f"research/{parts[1]}/")
        if len(parts) >= 3 and parts[:2] == ("docs", "dataset"):
            out.add("docs/dataset/")
    return sorted(out)


def _covered(rel_dir: str, items: dict) -> bool:
    return any(rel_dir == p or (p.endswith("/") and rel_dir.startswith(p)) for p in items)


def test_record_directory_coverage_rule(tmp_path):
    """The coverage rule itself: a new research record or docs/dataset/ without a manifest item is reported."""
    fake = [REPO / "research" / "dryrun_x" / "logs" / "a.json", REPO / "research" / "templates" / "t.yaml",
            REPO / "research" / "rqa" / "README.md", REPO / "research" / "README.md",
            REPO / "docs" / "dataset" / "tables" / "t.csv", REPO / "docs" / "design" / "x.md"]
    dirs = _record_dirs(fake)
    assert dirs == ["docs/dataset/", "research/dryrun_x/"]
    assert [d for d in dirs if not _covered(d, {"research/": {}})] == ["docs/dataset/"]
    assert [d for d in dirs if not _covered(d, {"research/dryrun_x/": {}, "docs/dataset/": {}})] == []


# ------------------------------------------------------------------ holdout hygiene (counts only, never the values)
_TS = re.compile(rb"(20\d\d)-?(\d\d)-?(\d\d)[ T_]?(\d\d):?(\d\d)")


def _quarter(m, year: int):
    y, mo, d, hh, mm = (int(x) for x in m.groups())
    if y != year or mm % 15 or hh > 23:
        return None
    import datetime
    try:
        return (datetime.date(y, mo, d) - datetime.date(year, 1, 1)).days * 96 + hh * 4 + mm // 15
    except ValueError:
        return None


def holdout_leak_counts(files=None):
    """Counts-only leak scan of the git-visible files against the RQ-A protocol file (local only: it is git-ignored
    and never copied to a server). None when the protocol file is absent, {"revealed": True} when its sha256 is in
    the commit-reveal registry. Returns {"n_holdout": int, "year": int,
    "fail_at": int, "min_fraction": float, "files": {relpath: {"salt": bool, "n_ts": int, "holdout": int}}} for the
    files that hold the salt (or its 16-hex-digit prefix) or at least one holdout timestamp; the timestamps and the
    salt themselves never leave this function."""
    spec_p = REPO / "research" / "templates" / "spec_rqa_heat_methods.yaml"
    if not spec_p.exists():
        return None
    pr = (yaml.safe_load(spec_p.read_text(encoding="utf-8")) or {}).get("protocol") or {}
    hl, ls = pr.get("holdout_list") or {}, pr.get("leak_scan") or {}
    src = REPO / str(hl.get("file", "research/rqa/split_D-H2000.json"))
    if not src.is_file():
        return None
    reg = REPO / str(hl.get("revealed_registry", "research/rqa/revealed.yaml"))
    if reg.is_file():                                   # commit-reveal done: the split itself is public now
        sha = hashlib.sha256(src.read_bytes()).hexdigest()
        if any(isinstance(e, dict) and str(e.get("sha256", "")).lower() == sha
               for e in (yaml.safe_load(reg.read_text(encoding="utf-8")) or {}).get("revealed") or []):
            return {"revealed": True}
    import json
    doc = json.loads(src.read_text(encoding="utf-8"))
    ho = doc
    for k in str(hl.get("key", "parts.holdout")).split("."):
        ho = ho[k]
    salt = doc
    for k in str(hl.get("salt_key", "selection.holdout_salt")).split("."):
        salt = salt.get(k) if isinstance(salt, dict) else None
    year = int(ls.get("year", 2019))
    hidx = set()
    for t in ho:
        m = _TS.match(str(t).encode())
        q = _quarter(m, year) if m else None
        if q is not None:
            hidx.add(q)
    needles = [salt[:16].lower().encode(), salt[:16].upper().encode()] if isinstance(salt, str) and len(salt) >= 16 else []
    out = {}
    skip = {src.resolve(), (src.parent / (src.name + ".sha256")).resolve()}
    for f in (_repo_files() if files is None else files):
        if f.resolve() in skip:
            continue
        b = f.read_bytes()
        has_salt = any(n in b for n in needles) or (isinstance(salt, str) and salt.lower().encode() in b.lower())
        ts = set()
        if str(year).encode() in b:
            for m in _TS.finditer(b):
                q = _quarter(m, year)
                if q is not None:
                    ts.add(q)
        hits = len(ts & hidx)
        if has_salt or hits:
            out[f.relative_to(REPO).as_posix()] = {"salt": has_salt, "n_ts": len(ts), "holdout": hits}
    return {"n_holdout": len(hidx), "year": year, "fail_at": int(ls.get("min_holdout_hits") or hl.get("fail_at") or 25),
            "min_fraction": float(ls.get("min_fraction", 0.25)), "files": out}


def test_no_holdout_secret_in_repository_files():
    """Holdout hygiene for everything a commit (and a public release) would carry: no git-visible file holds the RQ-A
    salt, and none is holdout-enriched by the harness's own criterion (>= fail_at holdout timestamps and >=
    min_fraction of the file's timestamps; research/templates/spec_rqa_heat_methods.yaml). Runs where the protocol
    file exists (the design machine); the message names files and counts only."""
    res = holdout_leak_counts()
    if res is None:
        pytest.skip("RQ-A protocol file not present (it never leaves the design machine)")
    if res.get("revealed"):
        pytest.skip("the RQ-A protocol file is revealed (research/rqa/revealed.yaml): no secret left to guard")
    salted = sorted(p for p, c in res["files"].items() if c["salt"])
    enriched = sorted(f"{p} ({c['holdout']} of {c['n_ts']} timestamps)" for p, c in res["files"].items()
                      if c["holdout"] >= res["fail_at"] and c["holdout"] >= res["min_fraction"] * max(c["n_ts"], 1))
    if salted or enriched:
        pytest.fail(f"holdout secret in repository files: salt in {salted}; holdout-enriched {enriched}")


def test_iescore_ships_its_own_licence():
    """A standalone iescore wheel or sdist carries LICENSE (Apache-2.0, identical to the repository's) and NOTICE."""
    lic = REPO / "iescore" / "LICENSE"
    assert lic.is_file() and lic.read_bytes() == (REPO / "LICENSE").read_bytes()
    assert (REPO / "iescore" / "NOTICE").is_file()
    assert "Apache License" in lic.read_text(encoding="utf-8")


def test_public_release_sim_removes_items_in_a_copy(tmp_path):
    """Fast half of the simulation: the copy + removal steps on a tiny fake tree (the full run is opt-in below)."""
    sim = _load_sim()
    (tmp_path / "src" / "legacy" / "demo").mkdir(parents=True)
    (tmp_path / "src" / "legacy" / "demo" / "x.m").write_text("x\n", encoding="utf-8")
    (tmp_path / "src" / "keep.py").write_text("y = 1\n", encoding="utf-8")
    (tmp_path / "src" / "one.json").write_text("{}\n", encoding="utf-8")
    dst = tmp_path / "dst"
    import shutil
    shutil.copytree(tmp_path / "src", dst)
    res = sim.remove_items(dst, [{"path": "legacy/"}, {"path": "one.json"}, {"path": "absent/"}])
    assert res == [("legacy/", True, True), ("one.json", True, True), ("absent/", False, True)]
    assert (dst / "keep.py").exists() and not (dst / "legacy").exists()
    assert "IES134_DEMO_DIR" in sim.CLEARED_ENV and "AI4R_MENDELEY_DIR" in sim.CLEARED_ENV
    assert "AI4R_PUBLIC_RELEASE" in sim.CLEARED_ENV          # the copy is public by its own manifest marker
    # the public tree carries `release_tree: public` (validate_cases.public_release_mode), the repository `private`
    (dst / "RELEASE_LICENSING.yaml").write_text("manifest_version: 1\nrelease_tree: private\nitems: []\n",
                                                encoding="utf-8")
    assert sim.mark_public_tree(dst)
    assert yaml.safe_load((dst / "RELEASE_LICENSING.yaml").read_text(encoding="utf-8"))["release_tree"] == "public"
    (dst / "RELEASE_LICENSING.yaml").write_text("manifest_version: 1\nitems: []\n", encoding="utf-8")
    assert sim.mark_public_tree(dst)                          # inserted when the key is missing
    if _manifest().get("release_tree", "private") == "private":
        assert any(it["removable_for_public_release"] and (REPO / it["path"].rstrip("/")).exists()
                   for it in _manifest()["items"])


@pytest.mark.slow
@pytest.mark.skipif(__import__("os").environ.get("AI4R_LAYOUT_TEST") != "1",
                    reason="opt-in (about a minute): AI4R_LAYOUT_TEST=1 runs cases/public_release_sim.py (the whole "
                           "suite in a copy without every removable item of RELEASE_LICENSING.yaml)")
def test_public_release_layout_full_suite(tmp_path):
    """Dynamic half of the E-Q5 check: the public-release simulation must pass (0 failures, 0 errors)."""
    import os
    sim = _load_sim()
    rep = sim.simulate(tmp_path / "sim", keep=False)
    log = Path(os.environ.get("AI4R_LAYOUT_LOG", tmp_path / "layout.json"))
    log.write_text(__import__("json").dumps(rep, indent=1), encoding="utf-8")
    assert rep["ok"], {k: rep.get(k) for k in ("removed", "graceful")} | {"bad": rep["suite"].get("bad"),
                                                                         "tail": rep["suite"].get("tail")}


def test_ci_workflow_covers_linux_windows_macos_octave_and_release():
    """.github/workflows/ci.yml: the pure-Python suite on ubuntu and windows (macOS on a manual dispatch, never
    blocking; Python 3.11, pip cache), an
    Octave job (conda-forge Octave 10.3 + Python 3.11 through micromamba, pip MATPOWER) and the public-release
    simulation; every job has a time limit."""
    wf_path = REPO / ".github" / "workflows" / "ci.yml"
    if not wf_path.exists():
        pytest.skip("no .github/ in this tree")
    wf = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
    jobs = wf["jobs"]
    assert set(jobs) == {"python", "octave", "public-release"}
    # ubuntu and windows on every push; macOS only on a manual dispatch and never blocking (hosted arm64 capacity)
    os_expr = str(jobs["python"]["strategy"]["matrix"]["os"])
    assert "github.event_name == 'workflow_dispatch'" in os_expr and os_expr.count("macos-latest") == 1
    assert os_expr.count("ubuntu-latest") == 2 and os_expr.count("windows-latest") == 2
    assert jobs["python"]["continue-on-error"] == "${{ matrix.os == 'macos-latest' }}"
    for name, job in jobs.items():
        assert job.get("timeout-minutes", 999) <= 15, name
        if name == "octave":
            mm = next(s for s in job["steps"] if str(s.get("uses", "")).startswith("mamba-org/setup-micromamba"))
            args = mm["with"]["create-args"].split()
            assert {"python=3.11", "octave=10.3"} <= set(args) and mm["with"]["cache-environment"] is True
            continue
        setup = next(s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/setup-python"))
        assert setup["with"]["python-version"] == "3.11" and setup["with"]["cache"] == "pip", name
    text = wf_path.read_text(encoding="utf-8")
    assert "matpower==8.1.0.2.3.0" in text and "cases/public_release_sim.py" in text
    assert '-m "not slow and not server"' in text and '-m "octave and not slow and not server"' in text
    req = {re.split(r"[<>=!~;\[ ]", ln.strip(), maxsplit=1)[0].lower()
           for ln in (REPO / ".github" / "ci-requirements.txt").read_text(encoding="utf-8").splitlines()
           if ln.strip() and not ln.lstrip().startswith("#")}          # requirement names, whatever the specifiers
    assert {"numpy", "scipy", "pyyaml", "pytest", "matplotlib", "openpyxl", "jsonschema", "pandapower"} <= req
    markers = _toml_list("markers")
    assert any(m.startswith("slow:") for m in markers) and any(m.startswith("server:") for m in markers)
