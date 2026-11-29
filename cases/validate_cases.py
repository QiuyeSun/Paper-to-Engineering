#!/usr/bin/env python3
"""Validate the AI4R-IES134 case registry, run records and validation reports against cases/schema/*.json.

usage (from anywhere; ROOT = $AI4R_ROOT or the directory above the repository, where the evidence lives):
  python validate_cases.py registry [--check-paths]          case cards + cross-file consistency
  python validate_cases.py gates                              gates_v1.yaml structure
  python validate_cases.py runs [PATH...] [--profile v1]      run.json files (or dirs searched for run.json);
                                                              default: the env_cli and env_split runs
  python validate_cases.py derive-provenance PATH... --out F  fill the v1 provenance block from emitted run.json
  python validate_cases.py build-report RUN_DIR --out F       three-tier validation report (T1/T2/T3 + status block)
  python validate_cases.py all [--check-paths]                registry + gates + default runs that exist here

Entry point for other tools: main(argv, prog=None) returns the exit code (python -m ies134 registry [ARGS] calls
main(ARGS); no command, or options first such as `--check-paths`, means `all`). JSON output (--out) is UTF-8. Uses `jsonschema` (Draft 2020-12) when importable, otherwise a built-in subset
validator that covers exactly the keywords these schemas use. Exit code 0 = no errors. Nothing outside --out is
written; run.json files are only read.

Registry paths: `repo:<path>` is relative to the repository root (any clone name), other relative paths to ROOT.

Convention-aware gating (gates_v1.yaml 1.1.0): engine adapters (scan/ref_gate.py, iescore/evaladapter.py) can reuse
load_gates(), state_conventions(), gate_applies(), row_convention_of(), gate_value() and apply_t2_gates() instead of
re-implementing the rules; every function falls back to gates_v1.yaml `convention_defaults` (and to the 1.0.1
behaviour) when a key is missing.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parent                                  # repository root (any clone name)
ROOT = Path(os.environ.get("AI4R_ROOT") or HERE.parents[1])   # registry `root`: evidence paths are relative to it
SCHEMA_DIR = HERE / "schema"
REGISTRY = HERE / "registry.yaml"
GATES = HERE / "gates_v1.yaml"
EXPERIMENTS = ROOT / "design_claude_2026-10-25" / "experiments"
DEFAULT_RUNS = EXPERIMENTS / "env_cli" / "runs"     # 9 run.json, before environment.env_hash existed
ENV_SPLIT_RUNS = EXPERIMENTS / "env_split" / "runs"  # 2 run.json with environment.env_hash (core env, both hosts)
DEFAULT_RUN_DIRS = [DEFAULT_RUNS, ENV_SPLIT_RUNS]
REPO_PREFIX = "repo:"                               # registry paths inside the repository (independent of the clone name)
PATCH_TABLE = REPO / "adapters" / "octave" / "ref_v1" / "ref_v1_patches.m"   # ref-v1 patch register (ID, class)
TABLE_B1 = REPO / "scan" / "table_b1_ratings.csv"      # IES-134 paper Table B1 ratings (T3-L-LINE); may be absent
# Material outside the Apache-2.0 licence and whether a public release may remove it (the single licensing manifest).
RELEASE_MANIFEST = REPO / "RELEASE_LICENSING.yaml"
# engine packages whose version string the engine-profile cards must name (engine.version contains "<id> <version>")
ENGINE_VERSION_FILES = {"iescore": REPO / "iescore" / "iescore" / "__init__.py"}
# the CLI case file moved from ies134/cases/ to cases/ (2026-10-25); the old path is used only if the new one is missing
CLI_CASE = next((p for p in (HERE / "legacy_abc1.yaml", REPO / "ies134" / "cases" / "legacy_abc1.yaml") if p.exists()),
                HERE / "legacy_abc1.yaml")
DATA_FILES = ["Cdata.m", "EB_GB_TS_EC.m", "Edata.m", "Gdata.m", "Hdata.m", "WT_PV_ES_P2G.m"]
CODE_FILES = ["MAIN.m", "c_text.m", "e_text.m", "g_text.m", "h_text.m"]
ID_PREFIX = {"legacy": ("legacy/",), "paper": ("paper_2026/", "paper_2019/"), "dataset": ("dataset/",),
             "derived": ("derived/", "ref-v1/", "iescore/"), "method": ("method/",), "research": ("research/",)}
ENGINE_PREFIXES = ("ref-v1/", "iescore/")       # engine-profile cards: every edit carries a change_class
STATUS_BY_FAMILY = {"derived": ("diagnostic", "planned"), "research": ("planned", "diagnostic", "verified")}
TOPO_ENDPOINTS = {"DEMO": ("N79", "N21", "N20"), "HYBRID": ("N79", "N20", "N21"), "CFG": ("N22", "N20", "N21"),
                  "E107CFG": ("N22", "N21", "N20")}
HEAT_POOL = {"NAN", "SILENT_ITER_CAP", "SILENT_BAD_STATE"}
# convention-aware gating (gates_v1.yaml 1.1.0); used only when the gates file lacks the block (fallback)
MODEL_CONVENTIONS = ("legacy_0278", "exact")
CONVENTION_DIMENSIONS = {"model": list(MODEL_CONVENTIONS), "hs1": ["nodal", "enthalpy_exact"]}
FALLBACK_PROFILE_CONVENTIONS = {
    "legacy/MAIN.m": {"model": "legacy_0278", "hs1": "nodal"},
    "ref-v1/asis": {"model": "legacy_0278", "hs1": "nodal"},
    "ref-v1/legacy_ra": {"model": "legacy_0278", "hs1": "enthalpy_exact"},
    "ref-v1/legacy": {"model": "legacy_0278", "hs1": "enthalpy_exact"},
    "ref-v1/corrected": {"model": "exact", "hs1": "enthalpy_exact"},
    "iescore/legacy": {"model": "legacy_0278", "hs1": "nodal"},
    "iescore/corrected": {"model": "exact", "hs1": "nodal"},
}
FALLBACK_CONVENTION_DEFAULTS = {"engine_profile": "legacy/MAIN.m", "model_convention": "any", "row_convention": None,
                                "load_floor_MW": 0.0}
ENGINE_ALIASES = {"ref-v1": "ref-v1", "ref_v1": "ref-v1", "refv1": "ref-v1", "ref-v1-octave": "ref-v1",
                  "iescore": "iescore", "legacy": "legacy", "legacy-main.m": "legacy", "main.m": "legacy",
                  "legacy_engine": "legacy", "legacy-demo": "legacy"}


# ----------------------------------------------------------------------------- schema engine
def load_schema(name: str) -> dict:
    return json.loads((SCHEMA_DIR / name).read_text(encoding="utf-8"))


def _is_type(x, t: str) -> bool:
    if t == "object":
        return isinstance(x, dict)
    if t == "array":
        return isinstance(x, list)
    if t == "string":
        return isinstance(x, str)
    if t == "boolean":
        return isinstance(x, bool)
    if t == "null":
        return x is None
    if isinstance(x, bool):
        return False
    if t == "integer":
        return isinstance(x, int) or (isinstance(x, float) and x.is_integer())
    if t == "number":
        return isinstance(x, (int, float))
    raise ValueError(f"unsupported type {t}")


def _json_equal(a, b) -> bool:
    """Equality of two JSON values as JSON Schema defines it for const and enum: a boolean equals only a boolean
    (in Python True == 1 and False == 0.0), numbers compare by value (1 == 1.0), arrays and objects element by
    element."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_json_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_json_equal(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def mini_validate(inst, schema: dict, root: dict, path: str = "$") -> list[str]:
    """Subset of JSON Schema 2020-12: $ref(local), type, const, enum, pattern, minLength, minimum, maximum,
    required, properties, additionalProperties, items, minItems, maxItems, anyOf, allOf, oneOf, not, if/then/else."""
    errs: list[str] = []
    if "$ref" in schema:
        node = root
        for part in schema["$ref"][2:].split("/"):
            node = node[part]
        errs += mini_validate(inst, node, root, path)
    t = schema.get("type")
    if t is not None:
        types = [t] if isinstance(t, str) else t
        if not any(_is_type(inst, x) for x in types):
            return errs + [f"{path}: expected type {types}, got {type(inst).__name__}"]
    if "const" in schema and not _json_equal(inst, schema["const"]):
        errs.append(f"{path}: expected const {schema['const']!r}")
    if "enum" in schema and not any(_json_equal(inst, v) for v in schema["enum"]):
        errs.append(f"{path}: {inst!r} not in enum")
    if isinstance(inst, str):
        if "minLength" in schema and len(inst) < schema["minLength"]:
            errs.append(f"{path}: shorter than {schema['minLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], inst):
            errs.append(f"{path}: {inst!r} does not match {schema['pattern']}")
    if _is_type(inst, "number"):
        if "minimum" in schema and inst < schema["minimum"]:
            errs.append(f"{path}: {inst} < {schema['minimum']}")
        if "maximum" in schema and inst > schema["maximum"]:
            errs.append(f"{path}: {inst} > {schema['maximum']}")
    if isinstance(inst, dict):
        for k in schema.get("required", []):
            if k not in inst:
                errs.append(f"{path}: missing required '{k}'")
        props = schema.get("properties", {})
        for k, v in inst.items():
            if k in props:
                errs += mini_validate(v, props[k], root, f"{path}.{k}")
            elif "additionalProperties" in schema:
                ap = schema["additionalProperties"]
                if ap is False:
                    errs.append(f"{path}: unexpected property '{k}'")
                elif isinstance(ap, dict):
                    errs += mini_validate(v, ap, root, f"{path}.{k}")
    if isinstance(inst, list):
        if "minItems" in schema and len(inst) < schema["minItems"]:
            errs.append(f"{path}: fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(inst) > schema["maxItems"]:
            errs.append(f"{path}: more than {schema['maxItems']} items")
        if "items" in schema:
            for i, v in enumerate(inst):
                errs += mini_validate(v, schema["items"], root, f"{path}[{i}]")
    for sub in schema.get("allOf", []):
        errs += mini_validate(inst, sub, root, path)
    if "anyOf" in schema and all(mini_validate(inst, s, root, path) for s in schema["anyOf"]):
        errs.append(f"{path}: matches none of anyOf")
    if "oneOf" in schema and sum(not mini_validate(inst, s, root, path) for s in schema["oneOf"]) != 1:
        errs.append(f"{path}: does not match exactly one of oneOf")
    if "not" in schema and not mini_validate(inst, schema["not"], root, path):
        errs.append(f"{path}: must not match the 'not' schema")
    if "if" in schema:
        branch = "then" if not mini_validate(inst, schema["if"], root, path) else "else"
        if branch in schema:
            errs += mini_validate(inst, schema[branch], root, path)
    return errs


def validate(inst, schema: dict, engine: str = "auto") -> list[str]:
    if engine in ("auto", "jsonschema"):
        try:
            import jsonschema
        except ImportError:
            if engine == "jsonschema":
                raise
        else:
            v = jsonschema.Draft202012Validator(schema)
            return sorted(f"$.{'.'.join(str(p) for p in e.absolute_path)}: {e.message}" for e in v.iter_errors(inst))
    return mini_validate(inst, schema, schema)


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path) -> str:
    return sha256_bytes(Path(p).read_bytes())


def canon(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode()


# ----------------------------------------------------------------------------- registry
def load_registry(path: Path = REGISTRY) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def resolve_path(rel: str, root: Path = ROOT) -> Path:
    """Registry path -> local path: `repo:x` is relative to the repository, other relative paths to `root`."""
    rel = str(rel)
    if rel.startswith(REPO_PREFIX):
        return REPO / rel[len(REPO_PREFIX):]
    return Path(root) / rel


def _tree_absent(rel: str, root: Path = ROOT) -> bool:
    """True when a ROOT-relative path's top directory (e.g. the design evidence tree design_claude_2026-10-25/) is
    not present under `root` at all: such a path cannot be checked on this machine (a clone, a server copy)."""
    rel = str(rel)
    if rel.startswith(REPO_PREFIX) or Path(rel).is_absolute():
        return False
    top = Path(rel).parts[0] if Path(rel).parts else ""
    return bool(top) and not (Path(root) / top).exists()


def _exists_or_mirrored(rel: str, reg: dict, root: Path = ROOT) -> bool:
    """A local evidence path exists, or its copy under a registry `evidence_mirrors` prefix does."""
    if resolve_path(rel, root).exists():
        return True
    for m in reg.get("evidence_mirrors", []):
        if str(rel).startswith(m["from"]) and resolve_path(m["to"] + str(rel)[len(m["from"]):], root).exists():
            return True
    return False


# Absolute local paths in report copies (docs/evidence/): the design machine's root, home directories and scratch
# directories become placeholders (no user names in the public tree). Order matters: agent state and scratch before
# the root, the root before the home. Agent-CLI state (session transcripts, tool outputs under ~/.claude/projects,
# ~/.codex/sessions) is replaced as a whole when a path goes below those roots: a copy must not even name the file
# that holds some session's output, nor the user name that Claude Code encodes into its project directory names
# (-Users-<name>, -home-<name>). The bare roots (e.g. "~/.codex/sessions" in a list of deny paths) stay readable.
# A path is only rewritten where it starts a path: not inside a URL (https://host/home/...), a relative path
# (docs/home/...), a longer name or a CLI flag (--home-dir); "file://" and "host:" prefixes and non-ASCII text right
# before it are fine (release round 3: no false rewrites of normal text).
_PATH_START = r"(?:(?<=file://)|(?<![A-Za-z0-9._~/-]))"
_ENC_START = r"(?:(?<=[\s'\"`(\[=,])|^)"              # Claude's encoded project directory names, as a word
LOCAL_PATH_REDACTIONS = (
    (re.compile(_PATH_START + r"(?:(?:/Users|/home)/[A-Za-z0-9._-]+|~|<HOME>)/\.(?:claude/projects|codex/"
                r"(?:archived_)?sessions)/[^\s'\"`)\],;]+"), "<AGENT_STATE>"),   # below them (the bare roots stay)
    (re.compile(_PATH_START + r"(?:/private)?/tmp/claude-\d+/[^\s/'\"`]+"), "<TMP>"),
    (re.compile(r"(?<=projects/)-(?:Users|home)-[A-Za-z0-9._]+"), "-<HOME>"),
    (re.compile(_ENC_START + r"-Users-[A-Za-z0-9._]+(?=[-/\s'\"`)\],.;:]|$)", re.M), "-<HOME>"),
    (re.compile(_ENC_START + r"-home-[A-Za-z0-9._]+(?=[-/])", re.M), "-<HOME>"),
    (re.compile(_PATH_START + r"(?:/private)?/var/folders/[^\s/'\"`]+/[^\s/'\"`]+/T(?![A-Za-z0-9._-])"), "<TMP>"),
    (re.compile(_PATH_START + r"(?:/Users|/home)/[A-Za-z0-9._-]+/ARIS/research/AI_for_Research(?![A-Za-z0-9._-])"),
     "<ROOT>"),
    (re.compile(_PATH_START + r"/Users/[A-Za-z0-9._-]+(?![A-Za-z0-9._-])"), "<HOME>"),
    (re.compile(_PATH_START + r"/home/[A-Za-z0-9._-]+(?![A-Za-z0-9._-])"), "<HOME>"),
)
# what copy_reports.py --check still reports as an absolute local path after redaction
LOCAL_PATH_RESIDUAL = re.compile(_PATH_START + r"(?:/Users/[A-Za-z0-9._-]+|/home/[A-Za-z0-9._-]+|"
                                 r"(?:/private)?/tmp/claude-\d+|(?:/private)?/var/folders/)")


def redact_local_paths(text: str) -> str:
    """Report text with absolute local paths replaced by <ROOT>, <HOME>, <TMP>, <AGENT_STATE> (see
    LOCAL_PATH_REDACTIONS)."""
    for rx, rep in LOCAL_PATH_REDACTIONS:
        text = rx.sub(rep, text)
    return text


def same_report_copy(original: Path, copy: Path) -> bool:
    """A repository copy matches its original if it is byte-identical or equals the original after redaction."""
    a, b = Path(original).read_bytes(), Path(copy).read_bytes()
    if a == b:
        return True
    try:
        return redact_local_paths(a.decode("utf-8")) == b.decode("utf-8")
    except UnicodeDecodeError:
        return False


RELEASE_DECISIONS = ("remove", "undecided", "keep_notice")
RELEASE_ITEM_KEYS = ("id", "path", "what", "terms", "decision", "removable_for_public_release")
RELEASE_TREES = ("private", "public")
PUBLIC_RELEASE_ENV = "AI4R_PUBLIC_RELEASE"


def public_release_mode(manifest: dict | None = None, flag: bool | None = None) -> bool:
    """Explicit public-release mode: the --public-release flag if given, else $AI4R_PUBLIC_RELEASE in 1/true/yes/on,
    else `release_tree: public` in RELEASE_LICENSING.yaml (written into the public tree by
    cases/public_release_sim.py). Only in this mode is a missing removable item (or a repo: path inside one) a
    warning; in the private repository it is an error, so an accidental deletion is caught."""
    if flag is not None:
        return bool(flag)
    if os.environ.get(PUBLIC_RELEASE_ENV, "").strip().lower() in ("1", "true", "yes", "on"):
        return True
    m = load_release_manifest() if manifest is None else manifest
    return str((m or {}).get("release_tree", "private")).strip().lower() == "public"


def load_release_manifest(path: Path = RELEASE_MANIFEST) -> dict:
    """RELEASE_LICENSING.yaml as a dict ({} when the file is absent)."""
    p = Path(path)
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}


def release_removable_paths(manifest: dict | None = None) -> list:
    """Repository-relative paths (posix, no trailing /) that a public release may delete (removable items)."""
    m = load_release_manifest() if manifest is None else manifest
    return [str(it["path"]).strip("/") for it in m.get("items", []) if it.get("removable_for_public_release") is True]


def removed_for_release(rel: str, manifest: dict | None = None) -> str | None:
    """For a registry path `repo:x` inside an item that RELEASE_LICENSING.yaml lets a public release remove: that
    item's path (the caller decides what a missing file means), else None."""
    rel = str(rel)
    if not rel.startswith(REPO_PREFIX):
        return None
    x = rel[len(REPO_PREFIX):].strip("/")
    return next((p for p in release_removable_paths(manifest) if x == p or x.startswith(p + "/")), None)


def check_release_manifest(manifest: dict, repo: Path = REPO, public_release: bool | None = None) -> tuple[list, list]:
    """Structure of RELEASE_LICENSING.yaml: required keys, known decisions, unique ids and paths, a reason for every
    non-removable item, a notice file for keep_notice. An absent path is an error, except for a removable item in
    the explicit public-release mode (public_release_mode(): flag, $AI4R_PUBLIC_RELEASE, `release_tree: public`)."""
    errs, warns = [], []
    items = manifest.get("items")
    if not isinstance(items, list) or not items:
        return [f"{RELEASE_MANIFEST.name}: no items"], warns
    tree = str(manifest.get("release_tree", "private"))
    if tree not in RELEASE_TREES:
        errs.append(f"{RELEASE_MANIFEST.name}: release_tree '{tree}' not in {list(RELEASE_TREES)}")
    public = public_release_mode(manifest, public_release)
    seen_id, seen_path = set(), set()
    for i, it in enumerate(items):
        tag = f"{RELEASE_MANIFEST.name} items[{i}] {it.get('id', '?')}"
        miss = [k for k in RELEASE_ITEM_KEYS if k not in it]
        if miss:
            errs.append(f"{tag}: missing {miss}")
            continue
        if it["decision"] not in RELEASE_DECISIONS:
            errs.append(f"{tag}: decision '{it['decision']}' not in {list(RELEASE_DECISIONS)}")
        if not isinstance(it["removable_for_public_release"], bool):
            errs.append(f"{tag}: removable_for_public_release must be true or false")
        if it["id"] in seen_id or it["path"] in seen_path:
            errs.append(f"{tag}: duplicate id or path")
        seen_id.add(it["id"])
        seen_path.add(it["path"])
        p = str(it["path"])
        if p.startswith(("/", "..")) or "\\" in p:
            errs.append(f"{tag}: path must be repository-relative posix ({p})")
        if it["removable_for_public_release"] is True and not it.get("when_removed"):
            errs.append(f"{tag}: removable item without when_removed")
        if it["removable_for_public_release"] is False and not it.get("why_not_removable"):
            errs.append(f"{tag}: non-removable item without why_not_removable")
        if it["decision"] == "keep_notice" and not (it.get("notice") and (repo / it["notice"]).exists()
                                                    or it["removable_for_public_release"]):
            errs.append(f"{tag}: keep_notice needs an existing notice file")
        if not (repo / p.rstrip("/")).exists():
            if it["removable_for_public_release"] and public:
                warns.append(f"{tag}: {p} not present (removed for the public release)")
            else:
                errs.append(f"{tag}: {p} not present" + (
                    f" (removable, but this is not a public-release tree: set {PUBLIC_RELEASE_ENV}=1 or "
                    "--public-release if it was removed on purpose)" if it["removable_for_public_release"] else ""))
    return errs, warns


def load_patch_table(path: Path = PATCH_TABLE) -> dict:
    """{patch_id: change_class} from adapters/octave/ref_v1/ref_v1_patches.m (rows `'ID', 'class', 'summary'`)."""
    out = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\s*'([A-Za-z0-9_]+)'\s*,\s*'([a-z_]+)'\s*,", line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def _classes(edit: dict) -> list:
    cc = edit.get("change_class")
    return [] if cc is None else ([cc] if isinstance(cc, str) else list(cc))


def check_patch_table(reg: dict, table: dict) -> list[str]:
    """Registry ref-v1 cards vs the engine's patch register: every patch is registered on exactly one ref-v1 card
    (model patches on ref-v1/corrected, the others on ref-v1/legacy) with the same change class, and every
    registered `patch` exists in the register."""
    errs = []
    seen = {}
    for c in reg.get("cases", []):
        if not c.get("id", "").startswith("ref-v1/"):
            continue
        for i, d in enumerate(c.get("input_differences", [])):
            for pid in ([d["patch"]] if isinstance(d.get("patch"), str) else d.get("patch", [])):
                if pid in seen:
                    errs.append(f"{c['id']}: patch {pid} registered twice ({seen[pid]})")
                seen[pid] = c["id"]
                if pid not in table:
                    errs.append(f"{c['id']}: input_differences[{i}] patch {pid} is not in the ref-v1 patch register")
                    continue
                if _classes(d) != [table[pid]]:
                    errs.append(f"{c['id']}: patch {pid} change_class {_classes(d)} != register class '{table[pid]}'")
                want = "ref-v1/corrected" if table[pid] == "model" else "ref-v1/legacy"
                if c["id"] != want:
                    errs.append(f"{c['id']}: patch {pid} (class {table[pid]}) belongs on {want}")
    for pid in sorted(set(table) - set(seen)):
        errs.append(f"ref-v1 patch {pid} ({table[pid]}) is not registered on a ref-v1 card")
    return errs


def engine_versions(files: dict | None = None) -> dict:
    """{engine id: __version__} read (not imported) from each package file that exists here."""
    out = {}
    for eid, f in (ENGINE_VERSION_FILES if files is None else files).items():
        f = Path(f)
        if f.exists():
            m = re.search(r"^__version__\s*=\s*[\"']([^\"']+)[\"']", f.read_text(encoding="utf-8"), re.M)
            if m:
                out[eid] = m.group(1)
    return out


def schema_enum(schema: dict, defname: str, key: str = "id") -> list:
    d = schema["$defs"][defname]
    return d["properties"][key]["enum"] if "properties" in d else d["enum"]


def check_registry(reg: dict, check_paths: bool = False, engine: str = "auto", root: Path = ROOT,
                   gates: dict | None = None, patch_table: dict | None = None,
                   versions: dict | None = None, public_release: bool | None = None) -> tuple[list, list]:
    """Schema + cross-card checks. `gates` (default: the registry's gates file) resolves limits[].gate_id;
    `patch_table` (default: adapters/octave/ref_v1/ref_v1_patches.m when present; {} disables) is compared with
    the ref-v1 cards; `versions` ({engine id: version}, default: engine_versions(); {} disables) must be named
    in the engine.version of every card of that engine. `public_release` (default: public_release_mode()): with
    check_paths, a missing repo: path inside a removable item of RELEASE_LICENSING.yaml is a warning only in the
    explicit public-release mode, an error otherwise."""
    errs, warns, unchecked, removed = [], [], [], []
    schema = load_schema("case_card.schema.json")
    manifest = load_release_manifest()
    public = public_release_mode(manifest, public_release)
    rl = reg.get("release_licensing", {})
    if rl.get("manifest"):
        mp = resolve_path(rl["manifest"], root)
        if not mp.exists():
            errs.append(f"release_licensing.manifest {rl['manifest']} not found")
        else:
            e, w = check_release_manifest(manifest if mp == RELEASE_MANIFEST else load_release_manifest(mp),
                                          public_release=public)
            errs += e
            warns += w
    if gates is None:
        gpath = HERE / reg.get("gates", GATES.name)
        gates = yaml.safe_load(gpath.read_text(encoding="utf-8")) if gpath.exists() else {}
    gate_by_id = {g.get("id"): g for g in gates.get("gates", [])}
    if versions is None:
        versions = engine_versions()
    cases = reg.get("cases", [])
    ids = [c.get("id") for c in cases]
    for dup in sorted({i for i in ids if ids.count(i) > 1}):
        errs.append(f"duplicate id {dup}")
    known = set(ids)
    alias_owner = {}
    for c in cases:
        for a in c.get("aliases", []):
            if a in known and a != c.get("id"):
                errs.append(f"{c['id']}: alias {a} collides with a case id")
            if a in alias_owner and alias_owner[a] != c["id"]:
                warns.append(f"alias {a} used by {alias_owner[a]} and {c['id']}")
            alias_owner.setdefault(a, c["id"])
    reports = reg.get("reports", {})
    for k in reg.get("report_mirrors", {}):
        if k not in reports:
            errs.append(f"report_mirrors.{k} is not a key of `reports`")
    outcome_enum = schema["$defs"]["outcome_class"]["enum"]
    # registry enum blocks must mirror the schema enums
    pairs = [("topology_labels", schema["$defs"]["topology"]["properties"]["label"]["enum"]),
             ("q_rules", schema_enum(schema, "q_rule")), ("cold_rules", schema_enum(schema, "cold_rule")),
             ("wtpv_versions", schema_enum(schema, "wtpv_version")), ("dispatch_rules", schema_enum(schema, "dispatch")),
             ("control_modes", schema_enum(schema, "control_mode")), ("outcome_taxonomy", outcome_enum),
             ("change_classes", schema["$defs"]["change_class_id"]["enum"])]
    for block, enum in pairs:
        if sorted(reg.get(block, {})) != sorted(enum):
            errs.append(f"registry block '{block}' keys {sorted(reg.get(block, {}))} != schema enum {sorted(enum)}")
    pool = set(reg.get("outcome_pooling", {}).get("HEAT_LOOP_FAIL", []))
    if pool != HEAT_POOL:
        errs.append(f"outcome_pooling.HEAT_LOOP_FAIL {sorted(pool)} != {sorted(HEAT_POOL)}")
    # legacy hashes agree with the CLI case file (and with the files on disk when asked)
    leg = reg.get("legacy_code", {}).get("files_sha256", {})
    if CLI_CASE.exists():
        cli = yaml.safe_load(CLI_CASE.read_text(encoding="utf-8"))["legacy"]["files_sha256"]
        if cli != leg:
            errs.append(f"legacy_code.files_sha256 differs from {CLI_CASE.relative_to(REPO).as_posix()}")
    if check_paths:
        demo = resolve_path(reg.get("legacy_code", {}).get("path", ""), root)
        for name, want in leg.items():
            p = demo / name
            if p.exists() and sha256_file(p) != want:
                errs.append(f"legacy file {name} on disk differs from the registry hash")
            elif not p.exists():
                warns.append(f"legacy file {p} not found (hash not checked)")
        mirrors = reg.get("report_mirrors", {})
        for k, rel in reports.items():
            p, m = resolve_path(rel, root), (resolve_path(mirrors[k], root) if k in mirrors else None)
            if p.exists() and m is not None and m.exists() and not same_report_copy(p, m):
                warns.append(f"report '{k}': repository copy {mirrors[k]} differs from {rel}")
            if not p.exists() and not (m is not None and m.exists()):
                msg = f"report '{k}' path missing: {rel}" + (f" (and its copy {mirrors[k]})" if m else "")
                if public and (removed_for_release(rel, manifest)
                               or (k in mirrors and removed_for_release(mirrors[k], manifest))):
                    removed.append(msg)
                else:
                    (unchecked if _tree_absent(rel, root) else errs).append(msg)
    for c in cases:
        cid = c.get("id", "?")
        for e in validate(c, schema, engine):
            errs.append(f"{cid}: {e}")
        fam = c.get("family")
        if fam in ID_PREFIX and not cid.startswith(ID_PREFIX[fam]):
            errs.append(f"{cid}: id prefix does not match family '{fam}'")
        base = c.get("base")
        if base is not None and base not in known:
            errs.append(f"{cid}: base {base} not in registry")
        for u in c.get("used_by", []):
            if u not in reports:
                errs.append(f"{cid}: used_by '{u}' is not a key of `reports`")
        allowed = STATUS_BY_FAMILY.get(fam)
        if allowed and c.get("status") not in allowed:
            errs.append(f"{cid}: {fam} cases must be " + " or ".join(repr(s) for s in allowed))
        eng = c.get("engine", {}) if isinstance(c.get("engine"), dict) else {}
        if eng.get("id") in versions and f"{eng['id']} {versions[eng['id']]}" not in str(eng.get("version", "")):
            errs.append(f"{cid}: engine.version does not name the current package version "
                        f"'{eng['id']} {versions[eng['id']]}' (update the card and say which version each result came from)")
        if cid.startswith(ENGINE_PREFIXES):
            prof = c.get("engine", {}).get("profile")
            if prof is None:
                errs.append(f"{cid}: engine-profile card needs engine.profile")
            elif cid.split("/")[1] != prof:
                errs.append(f"{cid}: id profile segment '{cid.split('/')[1]}' != engine.profile '{prof}'")
            for i, d in enumerate(c.get("input_differences", [])):
                if "change_class" not in d and (d.get("action") != "instrument" or d.get("patch")):
                    errs.append(f"{cid}: input_differences[{i}] needs a change_class (engine-profile card"
                                + ("; an edit that carries an engine patch is never exempt)" if d.get("patch") else ")"))
        if c.get("status") == "planned" and any(i.get("outcomes") for i in c.get("instances", [])):
            errs.append(f"{cid}: planned card lists instance outcomes (planned = not run under this card yet)")
        for lim in c.get("limits", []):
            q = lim.get("gate_id") or lim.get("quantity")
            if lim.get("source_disputed") and lim.get("enforcement") == "enforce":
                errs.append(f"{cid}: limit {q}: a source-disputed limit cannot be enforced")
            gid = lim.get("gate_id")
            if gid and gate_by_id:
                g = gate_by_id.get(gid)
                if g is None:
                    errs.append(f"{cid}: limit gate_id {gid} is not a gate")
                    continue
                if bool(g.get("source_disputed", False)) != bool(lim.get("source_disputed")):
                    errs.append(f"{cid}: limit {gid}: source_disputed differs from the gate")
                if "enforcement" in lim and lim["enforcement"] != g.get("enforcement", "inform"):
                    errs.append(f"{cid}: limit {gid}: enforcement '{lim['enforcement']}' differs from the gate")
                gb, lb = g.get("bounds"), lim.get("bounds")
                if isinstance(gb, list) and isinstance(lb, list) and len(gb) == len(lb):
                    for a, b in zip(gb, lb):
                        if isinstance(a, (int, float)) and not isinstance(a, bool) and a != b:
                            errs.append(f"{cid}: limit {gid}: bounds {lb} differ from the gate {gb}")
                            break
        aids = set(c.get("assumptions", []))
        for d in c.get("deviations", []):
            if d.get("assumption_id") and d["assumption_id"] not in aids:
                errs.append(f"{cid}: deviation {d['id']} assumption_id {d['assumption_id']} not in assumptions")
        acc = [a.get("id") for a in c.get("acceptance", [])]
        for dup in sorted({a for a in acc if acc.count(a) > 1}):
            errs.append(f"{cid}: duplicate acceptance id {dup}")
        if fam == "derived" and not c.get("input_differences"):
            errs.append(f"{cid}: derived case without input_differences")
        if cid.startswith("legacy/") and c.get("input_differences"):
            errs.append(f"{cid}: legacy/as-is case must not carry input differences")
        topo = c.get("topology", {})
        want = TOPO_ENDPOINTS.get(topo.get("label"))
        if want:
            for edge, node in zip(("E107", "E108", "E109"), want):
                if edge in topo and not re.match(rf"^{node}\b", topo[edge]):
                    errs.append(f"{cid}: topology {topo['label']} expects {edge} from {node}, got '{topo[edge]}'")
        for inst in c.get("instances", []):
            for k in inst.get("outcomes", {}):
                if k not in outcome_enum:
                    errs.append(f"{cid}: instance outcome '{k}' not in outcome taxonomy")
        for r in c.get("realizations", []) + c.get("consistent_realizations", []):
            rid = r.split(" ")[0]
            if rid.count("/") >= 1 and rid not in known:
                errs.append(f"{cid}: realization {rid} not in registry")
        if check_paths:
            for ev in c.get("evidence", []):
                if ev.get("host") == "local" and not _exists_or_mirrored(ev["path"], reg, root):
                    msg = f"{cid}: local evidence path missing: {ev['path']}"
                    if public and removed_for_release(ev["path"], manifest):
                        removed.append(msg)
                    else:
                        (unchecked if _tree_absent(ev["path"], root) else errs).append(msg)
    if removed:
        warns.append(f"{len(removed)} repo: evidence/report paths are not present: removed for the public release "
                     f"({RELEASE_MANIFEST.name}): " + "; ".join(m.split(": ")[-1] for m in removed))
    if unchecked:
        tops = sorted({m.split(": ")[-1].split(" ")[0].split("/")[0] for m in unchecked})
        warns.append(f"{len(unchecked)} ROOT-relative evidence/report paths not checked: their tree(s) {tops} are not "
                     f"present under {root} (design-machine evidence; repo: paths and mirrors were checked)")
    if patch_table is None and PATCH_TABLE.exists():
        patch_table = load_patch_table(PATCH_TABLE)
    if patch_table:
        errs += check_patch_table(reg, patch_table)
    # base graph has no cycles
    parent = {c["id"]: c.get("base") for c in cases if "id" in c}
    for cid in parent:
        seen, cur = set(), cid
        while cur is not None and cur in parent:
            if cur in seen:
                errs.append(f"base cycle through {cid}")
                break
            seen.add(cur)
            cur = parent[cur]
    return errs, warns


def check_gates(g: dict) -> list[str]:
    errs = []
    seen = set()
    for gate in g.get("gates", []):
        gid = gate.get("id", "?")
        if gid in seen:
            errs.append(f"duplicate gate {gid}")
        seen.add(gid)
        tier = gate.get("tier")
        if tier not in ("T1", "T2", "T3") or not gid.startswith(tier + "-"):
            errs.append(f"{gid}: tier '{tier}' does not match id")
        kind = gate.get("kind")
        if kind in ("abs", "rel", "rel_load", "normwise_rel") and not isinstance(gate.get("threshold"), (int, float)):
            errs.append(f"{gid}: numeric threshold required for kind {kind}")
        if tier == "T2" and kind != "info" and not gate.get("applies_to"):
            errs.append(f"{gid}: T2 gate needs applies_to")
        if kind == "limit":
            for k in ("source", "source_disputed", "enforcement", "bounds"):
                if k not in gate:
                    errs.append(f"{gid}: limit needs '{k}'")
            if gate.get("enforcement") not in ("enforce", "inform", "none"):
                errs.append(f"{gid}: bad enforcement")
            if gate.get("source_disputed") and gate.get("enforcement") == "enforce":
                errs.append(f"{gid}: a source-disputed limit cannot be enforced by default")
        if kind in ("limit", "screen", "info") and tier == "T3":
            src = gate.get("source", {})
            if not re.match(r"^\[(F|U|P|S|R|W)\]$", str(src.get("class", ""))):
                errs.append(f"{gid}: source.class must be one evidence class")
        mc = gate.get("model_convention")
        if mc is not None and mc not in ("any",) + MODEL_CONVENTIONS:
            errs.append(f"{gid}: model_convention '{mc}' not in any|{'|'.join(MODEL_CONVENTIONS)}")
        if "load_floor_MW" in gate:
            lf = gate["load_floor_MW"]
            if kind != "rel_load":
                errs.append(f"{gid}: load_floor_MW only applies to kind rel_load")
            if not isinstance(lf, (int, float)) or isinstance(lf, bool) or lf < 0:
                errs.append(f"{gid}: load_floor_MW must be a number >= 0")
        rc = gate.get("row_convention")
        if rc is not None:
            dims = g.get("convention_dimensions") or CONVENTION_DIMENSIONS
            dim = rc.get("dimension") if isinstance(rc, dict) else None
            if dim not in dims:
                errs.append(f"{gid}: row_convention.dimension '{dim}' not in {sorted(dims)}")
            else:
                vals = set(dims[dim])
                if rc.get("native") not in vals or not set(rc.get("tags", {})) <= vals or not rc.get("tags"):
                    errs.append(f"{gid}: row_convention native/tags must be values of '{dim}' {sorted(vals)}")
                if rc.get("if_missing") not in ("not_evaluable", "native"):
                    errs.append(f"{gid}: row_convention.if_missing must be not_evaluable or native")
    mcs = g.get("model_conventions")
    if mcs is not None:
        for name in MODEL_CONVENTIONS:
            gl = (mcs.get(name) or {}).get("gas_law", {})
            for k in ("reynolds", "pressure_in_law", "p_offset_kPa", "evaluator"):
                if k not in gl:
                    errs.append(f"model_conventions.{name}.gas_law needs '{k}'")
        ex = (mcs.get("exact") or {}).get("gas_law", {})
        if ex and (ex.get("pressure_in_law") != "absolute" or ex.get("evaluator", {}).get("visc_kind") != "kinematic"
                   or abs(float(ex.get("p_offset_kPa", 0)) - 101.325) > 1e-9):
            errs.append("model_conventions.exact.gas_law must be Re = v d / nu (visc_kind kinematic) at absolute pressure (+101.325 kPa)")
        for prof, cv in (g.get("profile_conventions") or {}).items():
            if cv.get("model") not in MODEL_CONVENTIONS or cv.get("hs1") not in CONVENTION_DIMENSIONS["hs1"]:
                errs.append(f"profile_conventions.{prof}: model/hs1 values {cv} not recognised")
    for need in ("T1-NUM", "T1-EXACT", "T1-CLASS", "T2-E-NODAL", "T2-HC-GLOBAL", "T3-L-LINE"):
        if need not in seen:
            errs.append(f"missing gate {need}")
    line = next((x for x in g.get("gates", []) if x.get("id") == "T3-L-LINE"), {})
    if line and not line.get("source_disputed"):
        errs.append("T3-L-LINE (Table B1 ratings) must be source_disputed")
    return errs


# ----------------------------------------------------------------------------- run records
def find_runs(paths) -> list[Path]:
    out = []
    for p in paths:
        p = Path(p)
        out += sorted(p.rglob("run.json")) if p.is_dir() else [p]
    return out


def registry_id_for(case: dict, reg: dict) -> str | None:
    if case.get("label") != "LEGACY":
        return None
    cid = case.get("case_id")
    for c in reg.get("cases", []):
        if cid == c["id"] or cid in c.get("aliases", []):
            return c["id"]
    return None


def check_run(rec: dict, reg: dict, profile: str = "emitted", engine: str = "auto") -> tuple[list, list]:
    errs = validate(rec, load_schema("run_record.schema.json"), engine)
    warns = []
    if profile == "v1" and "provenance" not in rec:
        errs.append("$: profile v1 requires 'provenance'")
    lf = rec.get("legacy_files", {})
    runners = reg.get("legacy_code", {}).get("runners", {})
    rh = lf.get("runner", {}).get("sha256")
    if rh and rh not in runners:
        errs.append(f"runner sha256 {rh[:12]} is not a registered runner")
    leg = reg.get("legacy_code", {}).get("files_sha256", {})
    src = lf.get("source", {})
    label = rec.get("case", {}).get("label")
    matches = src.get("sha256") == leg and not src.get("mismatch") and not src.get("missing")
    if label == "LEGACY" and not matches:
        errs.append("label LEGACY but source hashes differ from the registry")
    if label == "DERIVED" and matches:
        errs.append("label DERIVED but all legacy hashes match")
    if lf.get("scratch_copy", {}).get("sha256") != src.get("sha256"):
        errs.append("scratch copy hashes differ from source")
    rc = rec.get("reference_check")
    if rc and rc.get("n_bitwise_equal", 0) > rc.get("n_checked", 0):
        errs.append("reference_check: n_bitwise_equal > n_checked")
    if rec.get("status") == "ok" and rc and not rc.get("pass"):
        warns.append("status ok but reference check failed")
    e, w = check_env_hash(rec.get("environment", {}).get("env_hash"))
    errs += e
    warns += w
    rid = registry_id_for(rec.get("case", {}), reg)
    if rid is None:
        warns.append(f"case {rec.get('case', {}).get('case_id')} ({label}) has no registry entry")
    if "provenance" in rec and rid and rec["provenance"].get("registry_case_id") != rid:
        errs.append(f"provenance.registry_case_id != {rid}")
    return errs, warns


def check_env_hash(eh) -> tuple[list, list]:
    """Consistency of environment.env_hash (ies134/envinfo.py env_fingerprint): matches_lock must name exactly
    the lock profile whose hash equals sha256 (null when none does). Absent in pre-env_split records."""
    if eh is None:
        return [], []
    if not isinstance(eh, dict) or not isinstance(eh.get("lock_sha256", {}), dict):
        return [], []          # malformed: the schema error from validate() is the one reported
    if "error" in eh:
        return [], [f"environment.env_hash not captured: {eh['error']}"]
    locks = eh.get("lock_sha256", {})
    equal = sorted(p for p, h in locks.items() if h == eh.get("sha256"))
    m = eh.get("matches_lock")
    if m is None and equal:
        return [f"env_hash equals lock '{equal[0]}' but matches_lock is null"], []
    if m is not None and m not in equal:
        return [f"env_hash.matches_lock '{m}' but the hash differs from that lock"], []
    if m is None:
        return [], ["environment matches no lock profile (env drift: rebuild from env/locks)"]
    return [], []


def det_class(rec: dict) -> dict:
    env = rec.get("environment", {})
    # threads_env_octave was added mid-session; older records let Octave inherit threads_env
    blas = (env.get("threads_env_octave") or env.get("threads_env") or {}).get("OPENBLAS_NUM_THREADS")
    host, cpu = str(env.get("host")), str(env.get("cpu"))
    return {"host": host, "cpu": cpu, "blas_threads": blas, "key": f"{host} | {cpu} | {blas}"}


def env_fingerprint(rec: dict) -> dict:
    env = rec.get("environment", {})
    fields = ["python", "packages", "octave_version", "matpower_root_source", "machine"]
    return {"method": "runjson-env-fingerprint", "sha256": sha256_bytes(canon({k: env.get(k) for k in fields})),
            "fields": fields}


def env_identity(rec: dict) -> dict:
    """Provenance env hash: environment.env_hash (content hash of conda-meta + pypi dists, the same as the lock
    hash when the env was built from env/locks) when present, else the weaker run.json fingerprint."""
    eh = rec.get("environment", {}).get("env_hash") or {}
    if eh.get("sha256"):
        return {"method": "envinfo-content-hash", "sha256": eh["sha256"], "matches_lock": eh.get("matches_lock")}
    return env_fingerprint(rec)


def derive_provenance(rec: dict, reg: dict) -> dict:
    """v1 provenance from an emitted run.json (env hash: see env_identity)."""
    lf, case, tool = rec["legacy_files"], rec["case"], rec["tool"]
    hashes = lf["source"]["sha256"]
    envh = env_identity(rec)
    dc = det_class(rec)
    kn = rec.get("key_numbers", {})
    data_files = {k: hashes.get(k) for k in DATA_FILES}
    code = {"tool": f"{tool['name']} {tool['version']}", "runner": lf["runner"]["sha256"],
            **{k: hashes.get(k) for k in CODE_FILES}}
    kn_hash = sha256_bytes(canon(kn))
    return {
        "schema_version": "run_record/1",
        "registry_case_id": registry_id_for(case, reg) or "derived/unregistered",
        "env_hash": envh,
        "runner_hash": lf["runner"]["sha256"],
        "determinism_class": dc,
        "versions": {
            "config": {"id": f"{case['case_id']} @ {Path(case['case_file']).name}", "sha256": case["case_file_sha256"]},
            "timeseries_case": {"id": f"legacy data files (embedded rows + network tables), abc={case['abc']}",
                                "sha256": sha256_bytes(canon(data_files)), "inputs": {"abc": case["abc"], **data_files}},
            "code_model": {"id": f"{code['tool']} | MAIN.m {hashes.get('MAIN.m', '')[:8]} | runner {code['runner'][:8]}",
                           "sha256": sha256_bytes(canon(code)), "inputs": code},
            "result_env": {"id": f"{dc['key']} | env {envh['sha256'][:12]} | key_numbers {kn_hash[:12]}",
                           "sha256": sha256_bytes(canon({"key_numbers": kn_hash, "env": envh["sha256"], "class": dc["key"]})),
                           "inputs": {"key_numbers_sha256": kn_hash, "env_sha256": envh["sha256"], "class": dc["key"]}},
        },
    }


# ----------------------------------------------------------------------------- validation report
def _finite(x) -> bool:
    return isinstance(x, (int, float)) and math.isfinite(x)


def _pool(cls: str) -> str:
    return "HEAT_LOOP_FAIL" if cls in HEAT_POOL else ("SOLVED" if cls.startswith("OK") else cls)


def _load_ws(run_dir: Path):
    ws = run_dir / "legacy_ws.mat"
    if not ws.exists():
        return None
    try:
        import scipy.io as sio
        return sio.loadmat(str(ws), squeeze_me=True, struct_as_record=False)
    except Exception:  # noqa: BLE001
        return None


def _t1(rec: dict, run_dir: Path, gates: dict, rid: str | None) -> dict:
    ref = gates["determinism"]["references"].get(rid or "")
    if not ref or not (run_dir / "key_numbers.json").exists():
        return {"status": "not_run", "failures": ["no class reference or no key_numbers.json"]}
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    from ies134 import keynumbers  # noqa: PLC0415  (reuse the CLI rule, do not re-implement it)
    ref_path = (HERE / ref["key_numbers"]).resolve()
    if not ref_path.exists():                   # e.g. a public tree without the legacy-output snapshot
        return {"status": "not_run", "failures": [f"class reference {_rel(ref_path)} not present here"]}
    run_kn = keynumbers.load(run_dir / "key_numbers.json")
    ref_kn = keynumbers.load(ref_path)
    rtol = next(g["threshold"] for g in gates["gates"] if g["id"] == "T1-NUM")
    cmp = keynumbers.compare(run_kn, ref_kn, rtol)
    exact_ok = all(r["ok"] for r in cmp["rows"] if r["name"] in keynumbers.EXACT)
    same = det_class(rec)["key"] == ref["class"]
    obs = "OK" if rec.get("status") == "ok" else ("TIMEOUT" if rec.get("status") == "timeout" else "CRASH")
    exp = "OK"
    out = {"status": "pass" if cmp["pass"] and exact_ok else "fail",
           "reference": {"case_id": rid, "key_numbers": _rel(ref_path), "class_key": ref["class"]},
           "same_class": same, "rule": cmp["rule"], "rtol": rtol, "n_checked": cmp["n_checked"],
           "n_bitwise_equal": cmp["n_bitwise_equal"], "max_abs_diff": cmp["max_abs_diff"],
           "max_normwise_rel_diff": cmp["max_normwise_rel_diff"], "exact_fields_ok": exact_ok,
           "bitwise_warning": bool(same and cmp["n_bitwise_equal"] != cmp["n_checked"]),
           "outcome_compare": {"expected": exp, "observed": obs, "pooled_expected": _pool(exp),
                               "pooled_observed": _pool(obs), "ok": _pool(exp) == _pool(obs)},
           "failures": cmp["failures"]}
    if not out["outcome_compare"]["ok"]:
        out["status"] = "fail"
    return out


def _rel(p: Path) -> str:
    """Path for a report: `repo:<path>` inside the repository (any clone name), else relative to ROOT (registry
    convention), else absolute."""
    rp = Path(p).resolve()
    try:
        return REPO_PREFIX + rp.relative_to(REPO.resolve()).as_posix()
    except ValueError:
        pass
    try:
        return rp.relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return str(p)


# ----------------------------------------------------------------------------- convention-aware T2 gating
def load_gates(path: Path = GATES) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def convention_defaults(gates: dict) -> dict:
    return FALLBACK_CONVENTION_DEFAULTS | (gates.get("convention_defaults") or {})


def normalize_engine_profile(engine=None, profile=None) -> str | None:
    """('ref-v1-octave', 'corrected') / 'ref-v1/corrected' / ('legacy-MAIN.m', None) -> 'ref-v1/corrected' etc."""
    if engine is None and profile is None:
        return None
    if profile is None and isinstance(engine, str) and "/" in engine and not engine.lower().startswith("legacy/"):
        engine, profile = engine.split("/", 1)
    e = ENGINE_ALIASES.get(str(engine).strip().lower(), str(engine).strip().lower()) if engine is not None else None
    if e == "legacy" or (str(engine).lower().startswith("legacy/")):
        return "legacy/MAIN.m"
    return f"{e}/{profile}" if e and profile else (e or profile)


def state_conventions(gates: dict, engine_profile: str | None = None, patches_on=None, source: str = "") -> dict:
    """Conventions of a solved state: {engine_profile, model, hs1, source}. engine_profile is '<engine>/<profile>'
    (gates_v1 profile_conventions); a bare profile name is resolved when every engine agrees on a dimension (else
    that dimension is 'mixed'); None -> convention_defaults.engine_profile. For ref-v1 runs the patch list
    (ref_meta.patches_on) decides per patch_rules: model exact iff M20, M21, M36 all on, legacy_0278 iff none, else
    mixed; hs1 enthalpy_exact iff R11 on."""
    table = gates.get("profile_conventions") or FALLBACK_PROFILE_CONVENTIONS
    ep = engine_profile or convention_defaults(gates)["engine_profile"]
    src = source or ("default" if engine_profile is None else "given")
    if ep in table:
        conv = dict(table[ep])
    else:
        cands = [v for k, v in table.items() if k.split("/", 1)[-1] == ep]
        conv = {d: (cands[0][d] if cands and all(c[d] == cands[0][d] for c in cands) else "mixed")
                for d in CONVENTION_DIMENSIONS}
        src += f"; profile '{ep}' " + ("resolved by name" if cands else "unknown")
    if patches_on is not None and ep.startswith("ref-v1"):
        pon = {str(x) for x in patches_on}
        m = [x in pon for x in ("M20", "M21", "M36")]
        conv["model"] = "exact" if all(m) else ("legacy_0278" if not any(m) else "mixed")
        conv["hs1"] = "enthalpy_exact" if "R11" in pon else "nodal"
        src += "; patch list"
    return {"engine_profile": ep, "model": conv.get("model", "mixed"), "hs1": conv.get("hs1", "mixed"), "source": src}


def gate_applies(gate: dict, conv: dict, gates: dict | None = None) -> bool:
    """model_convention filter (absent/'any' -> always). A 'mixed' state matches no convention-specific gate."""
    mc = gate.get("model_convention", convention_defaults(gates or {})["model_convention"]) or "any"
    return mc == "any" or mc == conv.get("model")


def row_convention_of(gate: dict, check: str, network: str | None = None):
    """(dimension, convention of this residual row) for a gate with row_convention, else None."""
    rc = gate.get("row_convention")
    if not rc or (rc.get("networks") and network not in rc["networks"]):
        return None
    for val, tag in (rc.get("tags") or {}).items():
        if tag and tag in check:
            return rc["dimension"], val
    return rc["dimension"], rc.get("native")


def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def gate_value(gate: dict, row: dict, gates: dict | None = None):
    """(value compared with the threshold, normalizer used). rel_load with load_floor_MW F: max_abs / max(load, F)."""
    kind = gate.get("kind")
    if kind == "rel_load":
        floor = gate.get("load_floor_MW", convention_defaults(gates or {})["load_floor_MW"]) or 0.0
        if floor > 0:
            a, load = _num(row.get("max_abs")), _num(row.get("normalizer_value"))
            if a is None:
                return None, None
            den = max(load, floor) if load is not None else floor
            return a / den, den
        return _num(row.get("max_normalized")), _num(row.get("normalizer_value"))
    if kind == "rel":
        return _num(row.get("max_normalized")), _num(row.get("normalizer_value"))
    return _num(row.get("max_abs")), None


def apply_t2_gates(rows, gates: dict, conv: dict, require_rows: bool = False) -> dict:
    """Gate evaluator residual rows (dicts with network, check, unit, n, max_abs, max_normalized, normalizer_value)
    in the state's conventions `conv` (state_conventions()). First matching gate per row wins, as in 1.0.1. Returns
    {status, checks, n_gated, n_failed, unmatched_rows, not_evaluated, gates_without_rows}. gates_without_rows lists
    the applicable non-info T2 gates that matched no row at all; with require_rows=True they make the status
    not_evaluable (no vacuous pass when a full evaluator table is expected)."""
    t2 = [g for g in gates["gates"] if g["tier"] == "T2"]
    checks, unmatched = [], []
    by_gate = {}
    for row in rows:
        net, name = row["network"], row["check"]
        gate = next((g for g in t2 if net in g["network"].split("|") and any(re.search(p, name) for p in g["applies_to"])), None)
        if gate is None:
            unmatched.append(f"{net}: {name}")
            continue
        v, den = gate_value(gate, row, gates)
        thr = gate.get("threshold")
        nn = _num(row.get("n"))
        n = int(nn) if nn is not None else None
        rcv = row_convention_of(gate, name, net)
        applicable, why = gate_applies(gate, conv, gates), None
        if not applicable:
            why = f"model_convention {gate.get('model_convention')} != state {conv.get('model')}"
        elif rcv is not None and rcv[1] != conv.get(rcv[0]):
            applicable, why = False, f"row in {rcv[0]} convention {rcv[1]}, state {conv.get(rcv[0])}"
        c = {"gate_id": gate["id"], "check": name, "network": net, "unit": row.get("unit", ""), "kind": gate["kind"],
             "value": v, "threshold": thr, "pass": None, "n": n, "applicable": applicable}
        if "convention" in gate:
            c["convention"] = gate["convention"]
        if gate.get("model_convention"):
            c["model_convention"] = gate["model_convention"]
        if rcv is not None:
            c["row_convention"] = f"{rcv[0]}={rcv[1]}"
        if den is not None and gate["kind"] == "rel_load":
            c["normalizer"] = den
        if why:
            c["note"] = why
        checks.append(c)
        by_gate.setdefault((gate["id"], net), []).append(c)
    not_evaluated = []
    for (gid, net), cs in by_gate.items():
        gate = next(g for g in t2 if g["id"] == gid)
        rc = gate.get("row_convention")
        if gate["kind"] == "info":
            continue
        if not rc or not any("row_convention" in c for c in cs):
            if gate.get("model_convention") not in (None, "any") and conv.get("model") not in MODEL_CONVENTIONS:
                not_evaluated.append(f"{gid} ({net}): state model convention '{conv.get('model')}' is not determined")
            continue
        dim = rc["dimension"]
        if any(c["applicable"] for c in cs if "row_convention" in c):
            continue
        if conv.get(dim) not in CONVENTION_DIMENSIONS.get(dim, ()):
            not_evaluated.append(f"{gid} ({net}): state {dim} convention '{conv.get(dim)}' is not determined")
        elif rc.get("if_missing") == "native" and gate_applies(gate, conv, gates):
            for c in cs:
                if c.get("row_convention") == f"{dim}={rc.get('native')}":
                    c["applicable"] = True
                    c["note"] = f"no row in the state's {dim} convention {conv.get(dim)}: native row gated (if_missing: native)"
        else:
            not_evaluated.append(f"{gid} ({net}): no residual row in the state's {dim} convention "
                                 f"'{conv.get(dim)}' (rows: {sorted({c['row_convention'] for c in cs})})")
    no_rows = [g["id"] for g in t2 if g["kind"] != "info" and gate_applies(g, conv, gates)
               and not any(gid == g["id"] for gid, _ in by_gate)]
    if require_rows:
        not_evaluated += [f"{gid}: no residual row matched (an evaluator check is missing or renamed)" for gid in no_rows]
    for c in checks:
        if c["applicable"] and c["kind"] != "info" and c["value"] is not None:
            c["pass"] = bool(abs(c["value"]) <= c["threshold"])
    for c in checks:
        if c["n"] == 0 and c["kind"] != "info" and c["applicable"]:
            c.setdefault("note", "n = 0: nothing to check (e.g. no mixing node); not counted as gated")
    # n == 0: the check has no elements (e.g. no mixing node), so it is neither gated nor missing
    gated = [c for c in checks if c["kind"] != "info" and c["applicable"] and c["n"] != 0]
    failed = [c for c in gated if c["pass"] is False]
    missing = [c for c in gated if c["pass"] is None]
    status = "fail" if failed else ("not_evaluable" if (missing or not_evaluated) else "pass")
    return {"status": status, "checks": checks, "n_gated": len(gated), "n_failed": len(failed),
            "unmatched_rows": unmatched, "not_evaluated": not_evaluated, "gates_without_rows": no_rows}


def run_engine_profile(rec: dict, run_dir: Path | None = None, override: str | None = None):
    """(engine_profile, patches_on, source) of a run record: --engine-profile override; run.json `engine` block
    ({id|name, profile[, patches_on]}) or `engine_profile`; the workspace's ref_meta (ref-v1); else None (the
    unmodified Demo, python -m ies134 run-legacy)."""
    if override:
        return normalize_engine_profile(override), None, "override"
    for blk in (rec.get("engine"), rec.get("case", {}).get("engine") if isinstance(rec.get("case"), dict) else None):
        if isinstance(blk, dict) and (blk.get("profile") or blk.get("engine_profile")):
            ep = blk.get("engine_profile") or normalize_engine_profile(blk.get("id") or blk.get("name"), blk.get("profile"))
            return normalize_engine_profile(ep), blk.get("patches_on"), "run.json engine"
    for key in ("engine_profile", "engine"):          # 'engine' as a string: ies134.refv1 records ("ref-v1/corrected")
        if isinstance(rec.get(key), str) and rec[key]:
            return normalize_engine_profile(rec[key]), rec.get("patches_on"), f"run.json {key}"
    if run_dir is not None:
        ws = _load_ws(Path(run_dir))
        meta = ws.get("ref_meta") if ws is not None else None
        if meta is not None and getattr(meta, "profile", None) is not None:
            import numpy as np  # noqa: PLC0415
            pon = [str(x) for x in np.atleast_1d(getattr(meta, "patches_on", [])) if str(x)]
            return normalize_engine_profile("ref-v1", str(meta.profile)), pon, "workspace ref_meta"
    return None, None, "default (unmodified Demo)"


def _t2(rec: dict, run_dir: Path, gates: dict, override: str | None = None, require_rows: bool = False) -> dict:
    summ = run_dir / "eval" / "residual_summary.csv"
    ep, pon, src = run_engine_profile(rec, run_dir, override)
    conv = state_conventions(gates, ep, pon, src)
    if not summ.exists():
        return {"status": "not_run", "checks": [], "n_gated": 0, "n_failed": 0, "conventions": conv}
    with summ.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    res = apply_t2_gates(rows, gates, conv, require_rows)
    ev = rec.get("steps", {}).get("evaluate", {})
    out = {"status": res["status"],
           "evaluator": {"version": ev.get("evaluator_version"), "independence": "partial",
                         "source": "eval/residual_summary.csv"},
           "conventions": conv, "checks": res["checks"], "n_gated": res["n_gated"], "n_failed": res["n_failed"],
           "unmatched_rows": res["unmatched_rows"]}
    if res["not_evaluated"]:
        out["not_evaluated"] = res["not_evaluated"]
    if res["gates_without_rows"]:
        out["gates_without_rows"] = res["gates_without_rows"]
    return out


def _screen(g, value, ok):
    out = {"gate_id": g["id"], "value": value, "pass": ok, "source": g["source"]}
    if "bounds" in g:
        out["bounds"] = g["bounds"]
    return out


def _t3(rec: dict, run_dir: Path, gates: dict) -> dict:
    import numpy as np  # noqa: PLC0415
    G = {g["id"]: g for g in gates["gates"] if g["tier"] == "T3"}
    kn = rec.get("key_numbers", {})
    ws = _load_ws(run_dir)
    f = lambda k: kn.get(k) if _finite(kn.get(k)) else None  # noqa: E731
    screens = []
    finite = rec.get("status") == "ok" and all(_finite(v) for v in kn.values() if v is not None)
    screens.append(_screen(G["T3-P-FINITE"], finite, finite))
    mp_ok = kn.get("runpf_success") == 1
    screens.append(_screen(G["T3-P-MP"], kn.get("runpf_success"), mp_ok))
    capped = any((kn.get(f"Iter_{x}", 0) or 0) >= 100 and (kn.get(f"MAX_mERROR_{x}", 0) or 0) > 0.01 for x in "CH")
    screens.append(_screen(G["T3-P-CAP"], "capped" if capped else "below cap", not capped))
    ht = [f(k) for k in ("heat_Ts_min", "heat_Ts_max", "heat_Tr_min", "heat_Tr_max")]
    screens.append(_screen(G["T3-P-HEAT-T"], None if None in ht else f"{min(ht):.6g}..{max(ht):.6g}",
                           None if None in ht else bool(min(ht) >= -5 - 1e-6 and max(ht) <= 120 + 1e-6)))
    ct = [f(k) for k in ("cold_Ts_min", "cold_Ts_max", "cold_Tr_min", "cold_Tr_max")]
    screens.append(_screen(G["T3-P-COLD-T"], None if None in ct else f"{min(ct):.6g}..{max(ct):.6g}",
                           None if None in ct else bool(min(ct) >= -5 - 1e-6 and max(ct) <= 12 + 1e-6)))
    dis = float(np.sum(ws["dis_power_H"])) if ws is not None and "dis_power_H" in ws else 0.0
    hb = None
    if None not in (f("HS1_H"), f("HS2_H"), f("CCHP_H"), f("heat_load_total_MW")):
        load = f("heat_load_total_MW")
        hb = f("HS1_H") + f("HS2_H") + f("CCHP_H") + dis - load
        screens.append(_screen(G["T3-P-HEAT-BAL"], hb, bool(-0.1 <= hb <= max(3.0, 0.1 * load))))
    else:
        screens.append(_screen(G["T3-P-HEAT-BAL"], None, None))
    if ws is not None:
        supC = np.real(np.asarray(ws["supply_C"], dtype=complex))
        cb = float(np.real(ws["CCHP_C"])) - (float(np.sum(np.real(ws["load_C"]))) - float(np.sum(supC[1:])))
        gb = float(np.sum(np.real(ws["supply_G"])) - np.sum(np.real(ws["load_G"])))
        screens.append(_screen(G["T3-P-COLD-BAL"], cb, bool(abs(cb) <= 0.5)))
        screens.append(_screen(G["T3-P-GAS-BAL"], gb, bool(abs(gb) <= 1.0)))
    else:
        screens.append(_screen(G["T3-P-COLD-BAL"], None, None))
        screens.append(_screen(G["T3-P-GAS-BAL"], None, None))
    vmin, vmax = f("V_min"), f("V_max")
    screens.append(_screen(G["T3-P-V"], None if vmin is None else f"{vmin:.6g}..{vmax:.6g}",
                           None if vmin is None else bool(vmin >= 0.5 and vmax <= 1.5)))

    def lim(gid, observed, violated, n=None):
        g = G[gid]
        d = {"gate_id": gid, "quantity": g["quantity"], "observed": observed, "violated": violated,
             "source": g["source"], "source_disputed": bool(g.get("source_disputed", False)),
             "enforcement": g.get("enforcement", "inform")}
        if "bounds" in g:
            d["bounds"] = g["bounds"]
        if "dispute" in g:
            d["dispute"] = g["dispute"]
        if n is not None:
            d["n_violations"] = n
        return d

    limits = []
    gen = np.asarray(ws["E_results"].gen, dtype=float) if ws is not None else None
    bus = np.asarray(ws["E_results"].bus, dtype=float) if ws is not None else None
    if bus is not None:
        Vm, vhi, vlo = bus[:, 7], bus[:, 11], bus[:, 12]
        nv = int(np.sum((Vm > vhi + 1e-9) | (Vm < vlo - 1e-9)))
        limits.append(lim("T3-L-V", f"{Vm.min():.6g}..{Vm.max():.6g}", nv > 0, nv))
    elif vmin is not None:
        limits.append(lim("T3-L-V", f"{vmin:.6g}..{vmax:.6g}", bool(vmin < 0.95 or vmax > 1.05)))
    pmin, pmax = f("gas_P_kPa_min"), f("gas_P_kPa_max")
    limits.append(lim("T3-L-GASP", None if pmin is None else f"{pmin:.6g}..{pmax:.6g}",
                      None if pmin is None else bool(pmin < 200 or pmax > 400)))
    if ws is not None and TABLE_B1.exists():
        ratings = {}
        with open(TABLE_B1, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                ratings[int(r["demo_row"])] = float(r["rating_MVA"])
        br = np.asarray(ws["E_results"].branch, dtype=float)
        S = np.maximum(np.hypot(br[:, 13], br[:, 14]), np.hypot(br[:, 15], br[:, 16]))
        load = np.array([S[k - 1] / v for k, v in ratings.items() if k - 1 < S.size and v > 0])
        n_over = int(np.sum(load > 1.0))
        limits.append(lim("T3-L-LINE", f"max loading {load.max():.4g}", n_over > 0, n_over))
    else:       # no workspace, or the Table B1 transcription removed with the IES-134 data (RELEASE_LICENSING.yaml)
        limits.append(lim("T3-L-LINE", None if ws is None else f"not evaluated: {_rel(TABLE_B1)} not present", None))
    if None not in (f("DS_P_E"), f("DS_Q_E")):
        s = math.hypot(f("DS_P_E"), f("DS_Q_E"))
        limits.append(lim("T3-L-DS-S", s, bool(s > 63)))
        limits.append(lim("T3-L-DS-Q", f("DS_Q_E"), bool(abs(f("DS_Q_E")) > 100)))
    limits.append(lim("T3-L-GS1", f("GS1_G"), None if f("GS1_G") is None else bool(f("GS1_G") > 8000)))
    limits.append(lim("T3-L-HS1", f("HS1_H"), None if f("HS1_H") is None else bool(f("HS1_H") > 50)))
    limits.append(lim("T3-L-CCHP-P", f("CCHP_E"), None if f("CCHP_E") is None else bool(f("CCHP_E") > 20)))
    if gen is not None:
        q = {int(r[0]): r[2] for r in gen}
        limits.append(lim("T3-L-WT1-Q", float(q[19]), bool(abs(q[19]) > 50)))
        limits.append(lim("T3-L-CCHP-Q", float(q[111]), bool(abs(q[111]) > 50)))
        npm = int(np.sum(gen[:, 1] > 10 + 1e-9))
        limits.append(lim("T3-L-GEN-PMAX", f"{npm} units above 10 MW", npm > 0, npm))
        eb = float(np.sum(np.asarray(ws["EB"], dtype=float)[:, 3])) if "EB" in ws else 0.0
        limits.append(lim("T3-L-EB-CAP", eb, bool(eb > 4.2 + 1e-9)))
    else:
        for gid in ("T3-L-WT1-Q", "T3-L-CCHP-Q", "T3-L-GEN-PMAX", "T3-L-EB-CAP"):
            limits.append(lim(gid, None, None))
    limits.append(lim("T3-I-DS-REV", f("DS_P_E"), None if f("DS_P_E") is None else bool(f("DS_P_E") < 0)))
    for d in limits:
        if d["gate_id"] == "T3-I-DS-REV":
            d["enforcement"] = "inform"

    # outcome class (first match wins), ts_scan taxonomy
    if rec.get("status") == "timeout":
        base = "TIMEOUT"
    elif rec.get("status") != "ok":
        base = "CRASH"
    elif not finite:
        base = "NAN"
    elif not mp_ok:
        base = "MATPOWER_FAIL"
    elif capped:
        base = "SILENT_ITER_CAP"
    elif any(s["pass"] is False for s in screens):
        base = "SILENT_BAD_STATE"
    else:
        base = None
    viol_enf = any(d["violated"] for d in limits if d["enforcement"] == "enforce")
    viol_all = any(d["violated"] for d in limits if d["enforcement"] in ("enforce", "inform") and d["gate_id"] != "T3-I-DS-REV")
    oc = base or ("OK_WITH_LIMIT_VIOLATIONS" if viol_enf else "OK")
    ocs = base or ("OK_WITH_LIMIT_VIOLATIONS" if viol_all else "OK")
    status = "fail" if any(s["pass"] is False for s in screens) else (
        "partial" if any(s["pass"] is None for s in screens) else "pass")
    return {"status": status, "screens": screens, "limits": limits, "outcome_class": oc,
            "outcome_class_strict": ocs, "pooled_class": _pool(oc)}


OVERALL_TO_VALIDATION = {"ACCEPT": "PASS", "ACCEPT_WITH_LIMIT_FLAGS": "PASS", "REJECT_REGRESSION": "FAIL_REGRESSION",
                         "REJECT_PHYSICS": "FAIL_RESIDUAL", "REJECT_PLAUSIBILITY": "FAIL_PLAUSIBILITY",
                         "NOT_EVALUABLE": "NOT_EVALUATED"}
PLAUSIBILITY_SUBCLASSES = ("NAN", "SILENT_ITER_CAP", "SILENT_BAD_STATE", "MATPOWER_FAIL")


def exec_status(rec: dict) -> str:
    """run.json status -> C section 5 exec_status (a record still 'running' means the process died)."""
    st = rec.get("status")
    if st == "ok":
        return "COMPLETED"
    if st == "timeout":
        return "TIMEOUT"
    env = rec.get("environment", {})
    if "octave_executable" in env and not env.get("octave_executable"):
        return "ENV_ERROR"
    return "CRASH"


def status_block(rec: dict, overall: str, t3: dict, conclusion: str | None = None) -> dict:
    """Three-field status (C section 5) next to the ACCEPT/REJECT vocabulary; mapping in the report schema."""
    ex = exec_status(rec)
    val = OVERALL_TO_VALIDATION[overall] if ex == "COMPLETED" else "NOT_EVALUATED"
    sub = t3.get("outcome_class") if val == "FAIL_PLAUSIBILITY" else None
    return {"exec_status": ex, "validation_status": val,
            "validation_subclass": sub if sub in PLAUSIBILITY_SUBCLASSES else None,
            "limit_flags": overall == "ACCEPT_WITH_LIMIT_FLAGS", "conclusion": conclusion,
            "derived_from": f"overall {overall}; run.json status {rec.get('status')}"}


def build_report(run_dir: Path, reg: dict, gates: dict, engine_profile: str | None = None,
                 require_all_gates: bool = False) -> dict:
    run_dir = Path(run_dir)
    rec = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    rid = registry_id_for(rec["case"], reg)
    t1, t2, t3 = _t1(rec, run_dir, gates, rid), _t2(rec, run_dir, gates, engine_profile, require_all_gates), _t3(rec, run_dir, gates)
    if t1["status"] == "fail":
        overall = "REJECT_REGRESSION"
    elif t3["outcome_class"] not in ("OK", "OK_WITH_LIMIT_VIOLATIONS"):
        overall = "REJECT_PLAUSIBILITY"
    elif t2["status"] == "fail":
        overall = "REJECT_PHYSICS"
    elif t2["status"] in ("not_run", "not_evaluable"):
        overall = "NOT_EVALUABLE"
    else:
        overall = "ACCEPT" if t3["outcome_class"] == "OK" else "ACCEPT_WITH_LIMIT_FLAGS"
    rel = _rel(run_dir)
    notes = ["same-implementation regression (T1) and partially independent residuals (T2); not independent truth"]
    skipped = [s["gate_id"] for s in t3["screens"] if s["pass"] is None] + \
        [d["gate_id"] for d in t3["limits"] if d["violated"] is None and d["enforcement"] != "none"]
    if skipped:
        notes.append("not evaluated (no workspace field): " + ", ".join(skipped))
    if t3["outcome_class"] != t3["outcome_class_strict"]:
        notes.append("outcome_class_strict differs only through source-disputed limits (Table B1 ratings / unsourced Q limits)")
    cv = t2.get("conventions", {})
    notes.append(f"T2 gated in the state's conventions (gates {gates.get('gates_version')}): engine {cv.get('engine_profile')}, "
                 f"model {cv.get('model')}, hs1 {cv.get('hs1')} ({cv.get('source')}); cross-convention rows are information")
    for ne in t2.get("not_evaluated", []):
        notes.append("T2 not evaluated: " + ne)
    if t2.get("gates_without_rows") and not require_all_gates:
        notes.append("T2 gates with no residual row (not enforced; build-report --require-all-gates makes them "
                     "not evaluable): " + ", ".join(t2["gates_without_rows"]))
    return {"schema_version": "validation_report/1", "gates_version": gates["gates_version"],
            "run": {"run_dir": rel, "run_json_sha256": sha256_file(run_dir / "run.json"),
                    "registry_case_id": rid or "derived/unregistered", "label": rec["case"]["label"],
                    "determinism_class": det_class(rec)},
            "T1": t1, "T2": t2, "T3": t3, "overall": overall, "notes": notes,
            "status": status_block(rec, overall, t3)}


# ----------------------------------------------------------------------------- CLI
def write_json(path: Path, obj) -> None:
    """JSON output is always UTF-8 (reports carry non-ASCII source text, e.g. the T3 refs from gates_v1.yaml),
    whatever the locale: cp1252 cannot encode it and cp936 would write bytes a UTF-8 reader rejects."""
    with open(path, "w", encoding="utf-8", newline="\n") as f:      # Path.write_text(newline=) needs Python 3.10
        f.write(json.dumps(obj, indent=1, ensure_ascii=False) + "\n")


def _print(title, errs, warns=()):
    for w in warns:
        print(f"  WARN {w}")
    for e in errs:
        print(f"  ERROR {e}")
    print(f"{title}: {'OK' if not errs else f'{len(errs)} error(s)'}" + (f", {len(warns)} warning(s)" if warns else ""))


COMMANDS = ["registry", "gates", "runs", "derive-provenance", "build-report", "all"]


COMMAND_ALIASES = {"validate": "all"}
# options of main() that take a value: their value is never the command (`--engine builtin gates`)
VALUE_OPTIONS = ("--registry", "--gates", "--profile", "--engine", "--out", "--engine-profile")


def default_command(argv) -> list:
    """The first positional token is the command, wherever it stands (`--check-paths validate` = `validate
    --check-paths`). `validate` is an alias of `all`; no positional token (no arguments, or options only such as
    `--check-paths`) means `all`; -h/--help is left to argparse. Idempotent."""
    argv = list(argv)
    if argv[:1] in (["-h"], ["--help"]):
        return argv
    i = 0
    while i < len(argv):
        t = argv[i]
        if t == "--":
            break
        if t.startswith("-"):
            i += 2 if t in VALUE_OPTIONS else 1
            continue
        if t in COMMAND_ALIASES:
            argv[i] = COMMAND_ALIASES[t]
        return argv
    return ["all"] + argv


def main(argv=None, prog: str | None = None) -> int:
    """Exit code 0 = no errors. `prog` names the caller in usage text (python -m ies134 registry passes its own)."""
    for s in (sys.stdout, sys.stderr):   # Windows pipes use the ANSI code page: escape what it cannot encode
        if (getattr(s, "encoding", None) or "").lower().replace("-", "") not in ("utf8", "utf8sig"):
            try:
                s.reconfigure(errors="backslashreplace")
            except (AttributeError, ValueError, OSError):
                pass
    argv = default_command(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(prog=prog, description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=COMMANDS, help="default: all")
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--registry", default=str(REGISTRY))
    ap.add_argument("--gates", default=str(GATES))
    ap.add_argument("--check-paths", action="store_true", help="also check local evidence/report paths and legacy file hashes")
    ap.add_argument("--public-release", action="store_true", default=None,
                    help="this tree is a public release: missing removable items of RELEASE_LICENSING.yaml (and repo: "
                         f"paths inside them) are warnings, not errors (also ${PUBLIC_RELEASE_ENV}=1 or "
                         "`release_tree: public` in the manifest)")
    ap.add_argument("--profile", choices=["emitted", "v1"], default="emitted")
    ap.add_argument("--engine", choices=["auto", "jsonschema", "builtin"], default="auto")
    ap.add_argument("--out", default=None)
    ap.add_argument("--engine-profile", default=None,
                    help="build-report: engine/profile of the solved state (e.g. ref-v1/corrected, iescore/legacy); "
                         "default: from run.json / the workspace, else the unmodified Demo")
    ap.add_argument("--require-all-gates", action="store_true",
                    help="build-report: an applicable T2 gate with no residual row makes T2 not evaluable")
    a = ap.parse_args(argv)
    reg = load_registry(a.registry)
    gates = yaml.safe_load(Path(a.gates).read_text(encoding="utf-8"))
    n_err = 0
    if a.cmd in ("registry", "all"):
        e, w = check_registry(reg, a.check_paths, a.engine, gates=gates, public_release=a.public_release)
        _print(f"registry ({len(reg['cases'])} case cards)", e, w)
        n_err += len(e)
    if a.cmd in ("gates", "all"):
        e = check_gates(gates)
        _print(f"gates ({len(gates['gates'])} gates)", e)
        n_err += len(e)
    if a.cmd in ("runs", "all", "derive-provenance"):
        missing = [p for p in a.paths if not Path(p).exists()]
        for p in missing:
            print(f"  ERROR path not found: {p}")
        n_err += len(missing)
        default = [d for d in DEFAULT_RUN_DIRS if d.exists()]
        found = find_runs([p for p in a.paths if Path(p).exists()] if a.paths else default)
        if not found:
            if a.paths:
                print("  ERROR no run.json under the given paths")
                n_err += 1
            else:
                print(f"{a.cmd}: nothing to validate (no default run dirs under {EXPERIMENTS}); pass run dirs explicitly")
    if a.cmd in ("runs", "all"):
        for p in found:
            e, w = check_run(json.loads(p.read_text(encoding="utf-8")), reg, a.profile, a.engine)
            _print(f"run {p}", e, w)
            n_err += len(e)
    if a.cmd == "derive-provenance":
        out = []
        for p in found:
            rec = json.loads(p.read_text(encoding="utf-8"))
            prov = derive_provenance(rec, reg)
            e, w = check_run(rec | {"provenance": prov}, reg, "v1", a.engine)
            _print(f"provenance {p}", e, w)
            n_err += len(e)
            out.append({"run_json": str(p), "provenance": prov})
        if a.out:
            write_json(Path(a.out), out)
    if a.cmd == "build-report":
        schema = load_schema("validation_report.schema.json")
        if not a.paths:
            print("  ERROR build-report needs at least one RUN_DIR")
            n_err += 1
        for p in a.paths:
            rep = build_report(Path(p), reg, gates, a.engine_profile, a.require_all_gates)
            e = validate(rep, schema, a.engine)
            st = rep["status"]
            _print(f"report {p}: overall {rep['overall']} ({st['exec_status']}/{st['validation_status']}), "
                   f"T1 {rep['T1']['status']}, T2 {rep['T2']['status']}, "
                   f"T3 {rep['T3']['outcome_class']} (strict {rep['T3']['outcome_class_strict']})", e)
            n_err += len(e)
            if a.out:
                outp = Path(a.out)
                if len(a.paths) > 1 or outp.is_dir():
                    outp.mkdir(parents=True, exist_ok=True)
                    outp = outp / f"{Path(p).name}.validation.json"
                write_json(outp, rep)
    return 1 if n_err else 0


if __name__ == "__main__":
    sys.exit(main())
