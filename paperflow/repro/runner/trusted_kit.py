"""The evaluator's trusted root, staged read-only into the agent's work kit for dev_check (decision D2).

    kit_files(repo=REPO) -> {kit relpath: source path}
    carriers_closure(repo=REPO) -> {module name: repo relpath}
    record(repo=REPO) -> {files, iescore_modules, iescore_excluded, closure_of}

What is staged, under kit/trusted_root/ at repository-relative paths (the layout of eval.execute.stage_trusted_root,
so kit/trusted_root is a trusted root for the job driver's --trusted-root; kit/dev_check.py passes it):
    paperflow/__init__.py, paperflow/repro/__init__.py
    paperflow/repro/api/*.py                    the method API (also staged as ai4r_method_api)
    paperflow/repro/problems/**.py|.json        the trusted problems and carrier solves (ports_np included)
    iescore/iescore/<module>.py                 only the iescore modules in the import closure of
                                                paperflow.repro.problems.carriers
The closure is the static closure of module-level imports (what `import paperflow.repro.problems.carriers`
executes), followed through paperflow and iescore modules; imports inside functions are not followed (thermal's
optional solver registry, jsoncase_v2's legacy readers), so iescore.solvers, iescore.ies134, the CLI, sweeps and the
evaluation adapters stay out.  With --trusted-root kit/trusted_root the job driver puts that directory and its
iescore/ on sys.path in its setup phase; the staged ai4r_problems factory then delegates carrier_solve to
paperflow.repro.problems.  The import blocker keeps `import iescore` and `import paperflow` refused for candidate code
(kit/rules.BLOCKED_MODULES); the kit's SHA256SUMS lists every staged file and the build's leak and sealed-token gates
scan them like the rest of work/.

Stubs (CONF-3): iescore.system, the IES134 coupled multi-carrier solve, is in the closure only because
iescore.jsoncase_v2 imports its device and case data classes at module level.  The sandbox gets a generated stub
instead (STUBS): those data classes copied verbatim (source lines, class docstrings dropped) from the repository's
module, nothing else, so solve_system, cchp_algebra and the device coupling never enter a sandbox (D2's intent).  The
stub is listed in the kit's SHA256SUMS like every file and its source and stub sha256 are in the build record
(record()['stubbed']).  The evaluator's own trusted root (eval/execute.stage_trusted_root) is not affected.
"""
from __future__ import annotations

import ast
import builtins
import hashlib
from pathlib import Path
from typing import Optional

REPO = Path(__file__).resolve().parents[3]
KIT_SUBDIR = "trusted_root"
START = "paperflow.repro.problems.carriers"
PACKAGES = ("paperflow/__init__.py", "paperflow/repro/__init__.py", "paperflow/repro/api", "paperflow/repro/problems")
SUFFIXES = (".py", ".json")
# never staged even if a future import pulls them into the closure: the IES134 coupled demo solver and the optional
# registry of unified heat solvers (a refusal, so a change of problems.carriers is noticed)
NEVER = ("iescore.ies134", "iescore.solvers", "iescore.evaladapter", "iescore.sweep", "iescore.cli")
# modules staged as data-class stubs: {module: the classes the closure imports from it}
STUBS = {"iescore.system": ("CCHP", "P2G", "EB", "GB", "TS", "EC", "Devices", "Control", "MultiEnergyCase")}
STUB_HEADER = ('"""Kit stub of {name} (paperflow.repro.runner.trusted_kit, CONF-3).\n\n'
               "Only these data classes, copied verbatim from the repository module (class docstrings dropped):\n"
               "    {classes}\n"
               "Its solver code (the coupled multi-carrier solve) is not staged in a sandbox.\n"
               '"""\n'
               "from __future__ import annotations\n\n"
               "import copy  # noqa: F401\n"
               "from dataclasses import dataclass, field  # noqa: F401\n"
               "from typing import List, Optional  # noqa: F401\n\n"
               "import numpy as np  # noqa: F401\n\n"
               "__all__ = {all}\n")


class TrustedKitError(RuntimeError):
    """The closure reaches a module that must never enter a sandbox, or a module file is missing."""


def _roots(repo: Path) -> dict:
    return {"paperflow": repo, "iescore": repo / "iescore"}


def module_file(name: str, repo: Path = REPO) -> Optional[Path]:
    base = _roots(repo).get(name.split(".")[0])
    if base is None:
        return None
    p = base.joinpath(*name.split("."))
    if (p / "__init__.py").is_file():
        return p / "__init__.py"
    if p.with_suffix(".py").is_file():
        return p.with_suffix(".py")
    return None


def module_level_imports(path: Path, name: str) -> set:
    """Dotted names a module imports when it is executed (module level, including if/try blocks and class bodies;
    function bodies excluded); for `from X import y` both X and X.y are returned (y may be a submodule)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    pkg = name if path.name == "__init__.py" else name.rpartition(".")[0]
    nodes, stack = [], list(tree.body)
    while stack:
        n = stack.pop()
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            nodes.append(n)
            continue
        for fld in ("body", "orelse", "finalbody", "handlers"):
            stack.extend(getattr(n, fld, None) or [])
    out = set()
    for n in nodes:
        if isinstance(n, ast.Import):
            out.update(a.name for a in n.names)
            continue
        if n.level:
            parts = pkg.split(".")
            parts = parts[:len(parts) - (n.level - 1)]
            mod = ".".join(parts + ([n.module] if n.module else []))
        else:
            mod = n.module or ""
        out.add(mod)
        out.update(f"{mod}.{a.name}" for a in n.names if a.name != "*")
    return out


def carriers_closure(repo: Path = REPO, start: str = START) -> dict:
    """{module: repo relpath} of the module-level import closure of `start` within paperflow and iescore (every
    parent package included, as the import system executes it)."""
    repo = Path(repo)
    seen: dict = {}
    todo = [start]
    while todo:
        name = todo.pop()
        parts = name.split(".")
        for i in range(1, len(parts) + 1):
            m = ".".join(parts[:i])
            if m in seen:
                continue
            f = module_file(m, repo)
            if f is None:
                continue
            seen[m] = f.relative_to(repo).as_posix()
            todo.extend(sorted(module_level_imports(f, m)))
    bad = sorted(m for m in seen if any(m == x or m.startswith(x + ".") for x in NEVER))
    if bad:
        raise TrustedKitError(f"the import closure of {start} reaches {bad}, which never enter a sandbox")
    if start not in seen:
        raise TrustedKitError(f"{start} not found under {repo}")
    return dict(sorted(seen.items()))


def _package_files(repo: Path, rel: str) -> list:
    src = repo / rel
    if src.is_file():
        return [src]
    return sorted(p for p in src.rglob("*") if p.is_file() and p.suffix in SUFFIXES
                  and not ({"__pycache__", "tests", "benchmarks"} & set(p.relative_to(repo).parts)))


def root_files(repo: Path = REPO) -> dict:
    """{repo relpath: source path} of the trusted root (see the module docstring)."""
    repo = Path(repo)
    out = {}
    for rel in PACKAGES:
        for f in _package_files(repo, rel):
            out[f.relative_to(repo).as_posix()] = f
    for m, rel in carriers_closure(repo).items():
        if m.split(".")[0] == "iescore":
            out[rel] = repo / rel
    return dict(sorted(out.items()))


def stub_source(path: Path, name: str, classes) -> bytes:
    """The kit stub of module `name` (file `path`): STUB_HEADER plus the source lines of each class in `classes`
    (decorators included, class docstrings dropped), in source order.  Refused (TrustedKitError) when a class is
    missing, is decorated with anything but @dataclass, or refers to a module-level function or to a name the
    header does not provide."""
    raw = Path(path).read_bytes().decode("utf-8")
    lines = raw.splitlines(keepends=True)
    tree = ast.parse(raw)
    defs = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}
    funcs = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    missing = [c for c in classes if c not in defs]
    if missing:
        raise TrustedKitError(f"{name}: classes {missing} not found for its kit stub")
    provided = {"copy", "dataclass", "field", "List", "Optional", "np"} | set(classes)
    chunks = []
    for node in sorted((defs[c] for c in classes), key=lambda n: n.lineno):
        for d in node.decorator_list:
            if not (isinstance(d, ast.Name) and d.id == "dataclass"):
                raise TrustedKitError(f"{name}.{node.name}: only @dataclass classes are stubbed")
        # annotations are strings under `from __future__ import annotations`; only evaluated names matter
        bad = sorted(x for x in _evaluated_names(node)
                     if x in funcs or (x not in provided and x not in _BUILTINS))
        if bad:
            raise TrustedKitError(f"{name}.{node.name}: refers to {bad}, which its kit stub does not provide")
        start = min([d.lineno for d in node.decorator_list] + [node.lineno])
        skip = set()
        body0 = node.body[0] if node.body else None
        if isinstance(body0, ast.Expr) and isinstance(getattr(body0, "value", None), ast.Constant) \
                and isinstance(body0.value.value, str):
            skip = set(range(body0.lineno, body0.end_lineno + 1))
        chunks.append("".join(lines[i - 1] for i in range(start, node.end_lineno + 1) if i not in skip))
    head = STUB_HEADER.format(name=name, classes=", ".join(classes), all=repr(list(classes)))
    return (head + "".join("\n\n" + c.rstrip("\n") + "\n" for c in chunks)).encode("utf-8")


_BUILTINS = set(dir(builtins)) | {"self", "cls"}


def _evaluated_names(cls: ast.ClassDef) -> set:
    """Names a class body evaluates at run time (default values, method bodies), not annotations."""
    out = set()
    for st in cls.body:
        if isinstance(st, ast.AnnAssign):
            nodes = [st.value] if st.value is not None else []
        elif isinstance(st, (ast.Expr,)) and isinstance(getattr(st, "value", None), ast.Constant):
            nodes = []
        elif isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
            nodes = st.body + st.decorator_list + st.args.defaults + st.args.kw_defaults
        else:
            nodes = [st]
        for n in nodes:
            if n is None:
                continue
            out |= {x.id for x in ast.walk(n) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Load)}
    return out


def stubs(repo: Path = REPO) -> dict:
    """{repo relpath: stub bytes} of the STUBS modules that are in the closure."""
    repo = Path(repo)
    clo = carriers_closure(repo)
    return {clo[m]: stub_source(repo / clo[m], m, cls) for m, cls in sorted(STUBS.items()) if m in clo}


def kit_files(repo: Path = REPO) -> dict:
    """{kit relpath: source path, or the stub bytes of a STUBS module}: root_files() under kit/trusted_root/."""
    st = stubs(repo)
    return {f"{KIT_SUBDIR}/{rel}": st.get(rel, src) for rel, src in root_files(repo).items()}


def record(repo: Path = REPO) -> dict:
    """What the build record says about the staged trusted root."""
    repo = Path(repo)
    clo = carriers_closure(repo)
    ies = sorted(m for m in clo if m.split(".")[0] == "iescore")
    pkg = repo / "iescore" / "iescore"
    every = sorted("iescore." + ".".join(p.relative_to(pkg).with_suffix("").parts).replace(".__init__", "")
                   for p in pkg.rglob("*.py") if "__pycache__" not in p.parts) if pkg.is_dir() else []
    every = sorted({("iescore" if m == "iescore.__init__" else m) for m in every})
    st = stubs(repo)
    stubbed = {m: {"path": clo[m], "classes": list(STUBS[m]),
                   "source_sha256": hashlib.sha256((repo / clo[m]).read_bytes()).hexdigest(),
                   "stub_sha256": hashlib.sha256(st[clo[m]]).hexdigest()}
               for m in sorted(STUBS) if m in clo}
    return {"closure_of": START, "kit_dir": KIT_SUBDIR, "files": len(root_files(repo)), "iescore_modules": ies,
            "iescore_excluded": [m for m in every if m not in ies], "stubbed": stubbed}


__all__ = ["START", "KIT_SUBDIR", "PACKAGES", "NEVER", "STUBS", "TrustedKitError", "carriers_closure", "root_files",
           "kit_files", "record", "module_level_imports", "stub_source", "stubs"]
