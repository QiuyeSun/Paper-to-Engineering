"""WP4: every paperflow.read / providers / ies134 helper that S9 imports is pinned by sha256 (risk R7: those packages
are edited by other workflows).

Pins (PINS):
    "<module>:<name>"   sha256 of the helper's source: inspect.getsource for a function or class, the source
                        segment of the module-level assignment for a constant (paths and tuples stay host-independent)
    "file:<relpath>"    sha256 of a whole file: files staged into sandboxes (paperflow/read/validate.py as the kit's
                        pf_read_validate.py, its units.v1.json) and files run as programs (providers/mock_agent.py);
                        a file pin covers every name of that module
Line endings are normalised to LF before hashing (.gitattributes checks text out with LF everywhere).

test_every_imported_helper_is_pinned scans paperflow/repro/**.py (fixture trees excluded) for imports from these
packages and the attributes used on imported modules: a new import fails until its pin is added here.  A failing
pin means the helper changed: re-read the change, re-run the S9 tests that use it, then update the pin (the commit
says which helper and why).
"""
from __future__ import annotations

import ast
import hashlib
import importlib
import importlib.util
import inspect
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
REPRO = HERE.parent
REPO = REPRO.parent.parent
PREFIXES = ("paperflow.read", "paperflow.plot", "providers", "ies134", "iescore", "iesresults")
# trusted computational packages S9 imports without per-helper pins (their own tests and release checks guard them),
# except the modules in MUST_PIN, which the design pins (the Barry adapter behind the Liu reference)
UNPINNED_OK = ("iescore", "iesresults")
MUST_PIN = ("iesresults.adapters.barry_liu2016",)

PINS = {
    # ---- paperflow.read.task: sandbox root, benchmark markers, leak check
    "paperflow.read.task:BENCHMARK_DIR": "fe264f2421e43c3ccfaebaacc97891e5ba297ec5bc655400bef007236e135d20",
    "paperflow.read.task:BENCHMARK_MARKERS": "6eb964bb3dae59d23cdc2db207f43e54811653ad44dbdfadf90f01989885acda",
    "paperflow.read.task:DEFAULT_PACK": "543cdbd3029565f463af262f7e258546302cfc255483ef414e9db16f1eb0d3bd",
    "paperflow.read.task:benchmark_files": "7b03adde33d1258987be3ad631a0186fbc1d307031e22846370ff6e36e946960",
    "paperflow.read.task:benchmark_markers": "fdbb1f420f47bd053ad81516e7db9343e4996d27ffb3fb245646d7890008e9f7",
    "paperflow.read.task:leak_check": "0a840abb819cff758c5dc675b8867a8404334281fb0bc35ba8e5bf636360df77",
    # ---- paperflow.read.mineru: paper files
    # 578067d: pages.md is written as bytes (PORT-4: no CRLF on Windows); the same bytes as before on POSIX
    "paperflow.read.mineru:write_paper_files": "47b3d3e41ddef05b31ce91e38d1aa5a47d7b7eb454fdc35f4f7c05ee8c2f0ca7",
    "paperflow.read.mineru:render_pages": "f7c9eac015c22299bcf688be9645ced8b32a60195a9a0a5fe737eb36e36ba044",
    # ---- paperflow.read.audit: probe and rollout audit
    # ef9033d: write checks run in a subshell (the dash fix the S9 runner reported); S9 passes its own writes as
    # subshell commands either way
    "paperflow.read.audit:sandbox_probe": "3d4c976ce85cb6fbef03d9386647028921e0d7b0f8d823f7c54bb335bf9ed0f9",
    # 578067d: a path-like extra_forbidden string counts only at a path boundary (PORT-6); S9 passes plain names
    # only (runner/run.py matches its path-like strings itself), for which the count and the key are unchanged
    # AUDIT-FIX/AUDIT-REPAIR (liu-codex-1 IMPL): a path token after '+' is listed under concat_fragments, not
    # outside_paths, only when the first operand of its concatenation is a plain relative literal inside the
    # sandbox and the token is absent from the host ('/outcome.json' of 'scratch/dev_check/'+n+'/outcome.json');
    # a variable/computed base, a split or empty literal and every other token are flagged as before
    "paperflow.read.audit:audit_rollout": "fbcf591aa983ef1cb53a2636f70b9812b903fa680d080bb8ed0ea32785d68a44",
    # ---- paperflow.read.run: Codex confinement settings and model resolution
    "paperflow.read.run:TOOL_ROOTS": "3eecf98400838c5f6d2e465c0c719cda9510598345926ba112e72c1b1038afd9",
    "paperflow.read.run:SAFE_PATH": "480dce688518bf3cedca2ffd85c1cdb4f6032d9836719f052cd43a9196f1c48a",
    "paperflow.read.run:CODEX_CONFIG": "87073b4331bae7979e2705d945784313608771ec80ee9fa042bceccb867430c0",
    "paperflow.read.run:resolve_model": "78ba899fa6b69d3598320b1ab888c26ad260b0046d3e3323fa4c3a3de605e801",
    # ---- paperflow.read.score / references / validate: keys, gold inputs, quote normaliser, units
    "paperflow.read.score:parse_key": "0297858a4c8fc6ca14e1d8800592eddbde72e1b0fd11123730a65a4ee16acffb",
    "paperflow.read.score:canonical_extraction": "282cc981d35b4dfd2d11e6f139c482d30eab890e309f2085a061028758253f8a",
    "paperflow.read.score:RESULT_FORMS": "8f666e9a4b6e41bf7fe97da201c546dc9a73599018d66c9cf3d7dc727be0020e",
    "paperflow.read.references:barry_liu2016": "35501ea27d5f063d672ecb560da9b491a80da3b2745cb47e6f61f1c2278d4d7f",
    "paperflow.read.references:load": "3cbce04f00200e73d652308cd682a9f81ddc79fc70afdd709736817e0b382659",
    "paperflow.read.references:BARRY": "9829ae746f87b7d4e5d8199f969911959e2a9cc1dae1c199bda3c16a8cfd17d1",
    "paperflow.read.references:_bus": "859e16641f4429f2beccef42ae2644a9e1903a55ba48891e7eba0fd2ea71ac5e",
    "file:paperflow/read/validate.py": "de9132742e4ec156e1395e2b6a84a1548f5377b40c8aa94b2c94fc75a20b18c5",
    "file:paperflow/read/schema/units.v1.json": "fcf0759632539cdd1d6694104fe604e4e43421fd17e326262b724f8f73c550c7",
    # ---- providers: the backend seam (get_backend -> AgentBackend.run(AgentTask)), the backends S9 runs, model pick
    "providers.adapters:AgentTask": "f98a6cb313c79375b7246298b1642a5d9d6e3870ee7b53dcc0dff7f0866871b2",
    "providers.adapters:AgentResult": "eee2f24b124bbf2ebea1677cfcadf9c65b8ca01b297839881a642cff9e613fc0",
    "providers.adapters:AgentBackend": "9e9e9ced5fad9b10c18e584caedd8486c5c1af02b6255603dae63aa5c4f6c856",
    "providers.adapters:CodexBackend": "786aea9a7b416454b18dbc2960df7feb7b88059ee3fa6f10a6eca6aad9bd41dc",
    "providers.adapters:OpenCodeBackend": "b50fb00601571358c74d9471a300f93239828a9e88accb521823937dd646e524",
    "providers.adapters:MockBackend": "27bbf4dbfbbc6b27baf7ecb5930e2a404a5d197bb4e8337388d3a4567616e40f",
    "providers.adapters:get_backend": "1b8e321ae9d9145b1f501e92603fa87723cb8ce5f20b8bd0a93e3e096d03407c",
    "providers.registry:load_registry": "098f7dd6fa7f2295dfa49085a8c372a08ad7bf73741f1a11df2e3bf3f1a73507",
    "providers.probe:pick_codex_model": "da73d313778e7ca9873328014722e7c32b291fc8ffc9b021e74debec9c976167",
    "providers.probe:codex_model_check": "a5eb1b162020506a23c43989ab2ccc21baf560b86d364376af6be9d040fe2bfa",
    "file:providers/mock_agent.py": "b09139423d6730569d52585bc4af3d4ea6054152132b74044a9e0a5c6eccfb0b",
    # ---- ies134.research: the agent's interpreter roots; verdict vocabularies (schema tests)
    "ies134.research.secrecy:_python_roots": "d9638c343f534810139089f4f9a039e4d8ba5c66d46e29069518baff4083497e",
    "ies134.research.spec:CONCLUSION": "660752303a70975cf48bb75fb3ee6bb46ec9bf9025ed15e01cdc3a5c00a76972",
    "ies134.research.spec:EXEC": "812d74907ca0329be420ee80e0329196e375da7ecb9e5755a07cf43722761c21",
    "ies134.research.spec:VALIDATION": "af82bd801f5ca917a7a13d2eeb20e8b26897d1ef575d9875dd1ed4452830530c",
    # ---- iesresults: the Barry Island adapter (Liu 2016 trusted reference, WP7)
    "file:iesresults/adapters/barry_liu2016.py": "697a746a4f7494a7b7a0c933fcf80904f9b2f38691fe3e16cde151e06cc2ea35",
}


def _lf(b: bytes) -> bytes:
    return b.replace(b"\r\n", b"\n")


def _assign_segment(mod, name: str) -> str:
    src = Path(inspect.getsourcefile(mod)).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in tree.body:
        targets = []
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            targets = [node.target.id]
        if name in targets:
            return ast.get_source_segment(src, node)
    raise KeyError(f"{mod.__name__}.{name}: no module-level assignment")


def pin_of(key: str) -> str:
    """The current sha256 of a pinned helper or file."""
    if key.startswith("file:"):
        return hashlib.sha256(_lf((REPO / key[5:]).read_bytes())).hexdigest()
    modname, name = key.split(":")
    mod = importlib.import_module(modname)
    obj = getattr(mod, name)
    if inspect.isfunction(obj) or inspect.isclass(obj):
        src = inspect.getsource(obj)
    else:
        src = _assign_segment(mod, name)
    return hashlib.sha256(_lf(src.encode("utf-8"))).hexdigest()


def imported_helpers(root: Path = REPRO) -> set:
    """{(module, name)} of every import from PREFIXES in paperflow/repro (fixture trees excluded); for an imported
    module, (module.sub, attr) for each attribute used on it."""
    out = set()
    for f in sorted(root.rglob("*.py")):
        if "fixtures" in f.relative_to(root).parts or "__pycache__" in f.parts:
            continue
        try:
            tree = ast.parse(f.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        aliases = {}
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and n.level == 0 and n.module and n.module.startswith(PREFIXES):
                for a in n.names:
                    sub = f"{n.module}.{a.name}"
                    is_mod = importlib.util.find_spec(n.module) is not None and _is_module(sub)
                    if is_mod:
                        aliases[a.asname or a.name] = sub
                    else:
                        out.add((n.module, a.name))
            elif isinstance(n, ast.Import):
                for a in n.names:
                    if a.name.startswith(PREFIXES):
                        if a.asname:
                            aliases[a.asname] = a.name
                        else:
                            out.add((a.name, None))
        for n in ast.walk(tree):
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in aliases:
                out.add((aliases[n.value.id], n.attr))
    return out


def _is_module(dotted: str) -> bool:
    try:
        return importlib.util.find_spec(dotted) is not None
    except (ImportError, ValueError):
        return False


def _module_file(modname: str) -> str:
    spec = importlib.util.find_spec(modname)
    return Path(spec.origin).resolve().relative_to(REPO).as_posix()


@pytest.mark.parametrize("key", sorted(PINS))
def test_pinned_helper_is_unchanged(key):
    assert PINS[key], f"{key}: no pin recorded"
    assert pin_of(key) == PINS[key], (f"{key} changed: re-read it, re-run the S9 tests that use it, then update "
                                      "its pin in tests/test_repro_pins.py")


def test_every_imported_helper_is_pinned():
    file_pins = {k[5:] for k in PINS if k.startswith("file:")}
    missing = []
    for mod, name in sorted(imported_helpers(), key=lambda x: (x[0], x[1] or "")):
        if mod.startswith(UNPINNED_OK) and not mod.startswith(MUST_PIN):
            continue
        if _module_file(mod) in file_pins:
            continue
        if name is None or f"{mod}:{name}" not in PINS:
            missing.append(f"{mod}:{name}")
    assert not missing, f"S9 imports helpers that are not pinned: {missing}"


def test_runner_imports_only_pinned_seams():
    """The runner reaches agents only through providers.adapters (get_backend, AgentTask, AgentBackend)."""
    used = {(m, n) for m, n in imported_helpers(REPRO / "runner") if m.startswith("providers")}
    assert used <= {("providers.adapters", "get_backend"), ("providers.adapters", "AgentTask"),
                    ("providers.adapters", "AgentBackend"), ("providers.registry", "load_registry")}, used
