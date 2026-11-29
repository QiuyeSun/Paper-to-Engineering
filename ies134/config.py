"""Case configuration (YAML) and path resolution.

Path strings in a case file may use ${VAR} and ${VAR:-default}; ~ is expanded.
Relative paths are relative to the repository root (the directory holding ies134/),
except `reference.key_numbers`, which is relative to the case file.  A list of paths
means "first existing wins"; entries that expand to an empty string are skipped.

Legacy Demo directory (shared convention): $IES134_DEMO_DIR when set (then the only candidate: a wrong value is
reported, never replaced by another copy), else `legacy.demo_dir` of the case file (default: the repository's
legacy/demo_mef).  `legacy.demo_dir_fallbacks` (other copies, e.g. ../Demo/多能流计算) are tried only after an
explicit opt-in: IES134_DEMO_FALLBACKS=1 or `python -m ies134 <cmd> --demo-fallbacks`.
"""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent
REPO_DIR = PKG_DIR.parent
CASES_DIR = REPO_DIR / "cases"          # case files, registry, schemas and reference snapshots
OLD_CASES_DIR = PKG_DIR / "cases"       # location until 2026-10-25; now holds only a pointer README


def _default_case() -> Path:
    """cases/legacy_abc1.yaml; the old ies134/cases/ copy only when the new file is missing."""
    new, old = CASES_DIR / "legacy_abc1.yaml", OLD_CASES_DIR / "legacy_abc1.yaml"
    return old if old.exists() and not new.exists() else new


DEFAULT_CASE = _default_case()

DEMO_ENV = "IES134_DEMO_DIR"
DEMO_FALLBACKS_ENV = "IES134_DEMO_FALLBACKS"

_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def expand(s) -> str:
    s = _VAR.sub(lambda m: os.environ.get(m.group(1)) or (m.group(2) or ""), str(s))
    return os.path.expanduser(s).strip()


def resolve(s, base: Path = REPO_DIR) -> Path | None:
    s = expand(s) if s is not None else ""
    if not s:
        return None
    p = Path(s)
    return p if p.is_absolute() else (base / p)


def first_existing(candidates, base: Path = REPO_DIR) -> tuple[Path | None, list[str]]:
    """Return (first existing path, list of candidates tried as strings)."""
    if candidates is None:
        return None, []
    if isinstance(candidates, (str, Path)):
        candidates = [candidates]
    tried = []
    for c in candidates:
        p = resolve(c, base)
        if p is None:
            continue
        tried.append(str(p))
        if p.exists():
            return p.resolve(), tried
    return None, tried


def _as_list(x) -> list:
    if x is None:
        return []
    return [x] if isinstance(x, (str, Path)) else list(x)


def demo_fallbacks_enabled(flag=None) -> bool:
    """Explicit opt-in for `legacy.demo_dir_fallbacks`: the flag if given, else $IES134_DEMO_FALLBACKS in 1/true/yes/on."""
    if flag is not None:
        return bool(flag)
    return os.environ.get(DEMO_FALLBACKS_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def resolve_demo_dir(legacy: dict, fallbacks=None) -> tuple[Path | None, list[str], str]:
    """(directory or None, candidates tried, source) for the legacy Demo files of a case file's `legacy` block."""
    env = expand(os.environ.get(DEMO_ENV, ""))
    if env:
        p = resolve(env)
        return (p.resolve() if p.exists() else None), [str(p)], f"${DEMO_ENV}"
    found, tried = first_existing([c for c in _as_list(legacy.get("demo_dir")) if expand(c)])
    if found is not None:
        return found, tried, "case file legacy.demo_dir"
    if demo_fallbacks_enabled(fallbacks):
        fb, tried_fb = first_existing(_as_list(legacy.get("demo_dir_fallbacks")))
        return fb, tried + tried_fb, f"case file legacy.demo_dir_fallbacks (opt-in {DEMO_FALLBACKS_ENV}=1)"
    return None, tried, "not found"


def find_case_file(path=None) -> Path:
    """Resolve a --case argument to an existing file when possible.

    Tried in order: the path as given (absolute, or relative to the working directory); then, for a
    relative path, the repository root, cases/, ies134/ and the old ies134/cases/.  A path into the
    old layout (.../ies134/cases/<x>) that no longer exists is redirected to .../cases/<x> of the
    same checkout, then to this repository's cases/<x>.  Returns the path unchanged if nothing exists.
    """
    if not path:
        return DEFAULT_CASE
    p = Path(path)
    cands = [p] if p.is_absolute() else [p, REPO_DIR / p, CASES_DIR / p, PKG_DIR / p, OLD_CASES_DIR / p]
    parts = p.parts
    for i in range(len(parts) - 1):
        if parts[i] == "ies134" and parts[i + 1] == "cases":
            rest = parts[i + 2:]
            if i:
                cands.append(Path(*parts[:i], "cases", *rest))
            cands.append(CASES_DIR.joinpath(*rest))
            break
    return next((c for c in cands if c.exists()), p)


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class Case:
    path: Path
    data: dict
    sha256: str
    case_id: str
    abc: int
    demo_dir: Path | None
    demo_dir_tried: list
    runner: Path | None
    legacy_sha256: dict
    octave_exe: str
    octave_args: list
    eval_flag: str
    timeout_s: float
    threads: int | None
    matpower_root: Path | None
    pandapower: bool = True
    english: bool = False
    reference_json: Path | None = None
    rtol: float = 1e-9
    extra: dict = field(default_factory=dict)
    demo_dir_source: str = ""


def load_case(path=None, demo_fallbacks=None) -> Case:
    """Read a case YAML. demo_fallbacks: True/False forces the opt-in for legacy.demo_dir_fallbacks (default:
    $IES134_DEMO_FALLBACKS)."""
    try:
        import yaml
    except ImportError as e:  # pragma: no cover - doctor reports this
        raise SystemExit("PyYAML is required to read case files (conda install pyyaml)") from e
    path = find_case_file(path).resolve()
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    leg = data.get("legacy", {})
    octv = data.get("octave", {})
    ref = data.get("reference", {}) or {}
    demo, tried, demo_src = resolve_demo_dir(leg, demo_fallbacks)
    runner, _ = first_existing(leg.get("runner"))
    mp = resolve(data.get("matpower", {}).get("root"))
    threads = octv.get("threads")
    return Case(
        path=path, data=data, sha256=sha256_file(path),
        case_id=str(data["case_id"]), abc=int(data.get("abc", 1)),
        demo_dir=demo, demo_dir_tried=tried, runner=runner,
        legacy_sha256=dict(leg.get("files_sha256", {})),
        octave_exe=expand(octv.get("executable", "octave")) or "octave",
        octave_args=list(octv.get("args", ["--no-gui", "--norc"])),
        eval_flag=str(octv.get("eval_flag", "--eval")),
        timeout_s=float(octv.get("timeout_s", 900)),
        threads=int(threads) if threads not in (None, "", "inherit") else None,
        matpower_root=mp,
        pandapower=bool(data.get("evaluate", {}).get("pandapower_cross_check", True)),
        english=bool(data.get("report", {}).get("english_labels", False)),
        reference_json=resolve(ref.get("key_numbers"), path.parent) if ref.get("key_numbers") else None,
        rtol=float(ref.get("rtol", 1e-9)),
        demo_dir_source=demo_src,
    )


def check_legacy_files(case: Case, demo_dir: Path | None = None) -> dict:
    """Hash the registered legacy files in demo_dir and compare with the case registry."""
    demo_dir = Path(demo_dir or case.demo_dir)
    files, mismatch, missing = {}, [], []
    for name, want in sorted(case.legacy_sha256.items()):
        p = demo_dir / name
        if not p.exists():
            missing.append(name)
            continue
        got = sha256_file(p)
        files[name] = got
        if got != want:
            mismatch.append(name)
    extra = sorted(p.name for p in demo_dir.iterdir() if p.is_file() and p.name not in case.legacy_sha256)
    return {"dir": str(demo_dir), "sha256": files, "mismatch": mismatch, "missing": missing,
            "unregistered_files": extra, "all_match": not mismatch and not missing}
