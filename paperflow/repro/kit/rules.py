"""Constants shared by the kit (driver, blocker, static scan, dev_check, cardcheck) and the trusted evaluator.

Standard library only: staged into sandboxes next to the other kit files.
"""
from __future__ import annotations

import math
import re
import sys

KIT_VERSION = "ai4r-s9-kit/1"

# ------------------------------------------------------------------------------------------- runtime import blocker
# never importable after the driver's setup, by anyone (new loads are refused by the meta-path finder; candidate
# frames are refused even when the module is already loaded)
BLOCKED_MODULES = frozenset({
    "iescore", "iesresults", "ies134eval", "evaluator", "paperflow", "pandapower", "pypower", "matpower",
    "subprocess", "socket", "ctypes", "importlib", "multiprocessing", "pickle",
    # additions: the rest of the repository's trusted packages and network / process / serialisation modules
    "ies134", "providers", "xval", "scan", "postprocess", "_socket", "_ctypes", "_posixsubprocess", "ssl", "urllib",
    "http", "ftplib", "smtplib", "poplib", "imaplib", "telnetlib", "asyncio", "selectors", "select", "marshal",
    "shelve", "dill", "cloudpickle", "joblib", "requests", "cffi", "_pickle", "webbrowser",
})

# ------------------------------------------------------------------------------------------- candidate allow-list
CANDIDATE_IMPORTS = frozenset({"numpy", "math", "cmath", "dataclasses", "typing", "itertools", "functools",
                               "collections", "enum", "ai4r_method_api", "__future__"})
# scipy: only scipy.sparse and its submodules (import scipy.sparse, from scipy import sparse, from scipy.sparse ...)
SCIPY_ALLOWED_PREFIX = "scipy.sparse"
TEST_EXTRA_IMPORTS = frozenset({"pytest", "unittest"})

# dotted names a candidate may not reference (attribute chains after alias expansion); '*' = every attribute
FORBIDDEN_DOTTED = {
    "numpy.linalg": ("*", {"norm", "LinAlgError"}),
    "scipy.sparse.linalg": ("*", {"norm", "LinearOperator", "aslinearoperator", "onenormest"}),
    "scipy.linalg": ("*", set()),
    "numpy.random": ("*", set()),
    "numpy.fft": ("*", set()),
    "numpy.ctypeslib": ("*", set()),
    "numpy.lib.npyio": ("*", set()),
    "numpy": ("load|save|savez|savez_compressed|loadtxt|savetxt|genfromtxt|fromfile|tofile|memmap|frombuffer|"
              "DataSource|get_include|show_config|info", set()),
}
FORBIDDEN_NAMES = frozenset({"eval", "exec", "compile", "__import__", "open", "globals", "vars", "locals",
                             "breakpoint", "input", "help", "exit", "quit", "memoryview", "__builtins__", "__loader__",
                             "__spec__", "__file__", "__dict__"})
DYNAMIC_ATTR_CALLS = frozenset({"getattr", "setattr", "delattr", "hasattr"})
ALLOWED_DUNDER_ATTRS = frozenset({"__init__"})
STRUCTURAL_LITERALS = (0.0, 1.0, 2.0, 3.0, 4.0, 0.5)

# ------------------------------------------------------------------------------------------- S2 DEFAULT_FALLBACK
# (S9 harden round 5, SEC-3) the card / case parameter mappings: X.constants, X.choices (SolveOpts), X.params
# (CouplingSpec), X.param_keys (ResolvedCase) for X not self/cls, and the copies X["constants" | "choices" | "params"]
# / X.get("constants" | ...) (a unit's ["params"], an own dict that copies one).  The API records every question it
# answers about an absent name; these rules refuse the forms it cannot see, also through a name, a slice, a container
# element or a self attribute bound to a mapping (kit/static_scan.py _Flow, S9 harden round 7).  The case view holds no
# parameter records at all (case['params'] raises KeyError; api/case.py).
PARAM_MAPPING_ATTRS = frozenset({"constants", "choices", "params", "param_keys"})
PARAM_MAPPING_KEYS = frozenset({"constants", "choices", "params"})
PARAM_COPY_KEYS = frozenset({"constants", "choices"})            # X["constants"] is a copy in every use
PARAM_MEMBERSHIP_CALLS = frozenset({"has_param"})
PARAM_READ_CALLS = frozenset({"param", "constant", "choice"})
FALLBACK_EXCEPTIONS = frozenset({"KeyError", "LookupError", "Exception", "BaseException"})
COPY_CALLS = frozenset({"dict", "list", "tuple", "set", "frozenset", "sorted", "iter", "next", "enumerate", "zip",
                        "map", "filter", "reversed", "any", "all"})

# ------------------------------------------------------------------------------------------- S2 FRAME_ACCESS
# frame, traceback, generator and coroutine introspection: a frame reaches the driver's locals (the Job and its
# default sink) and every module's globals.  The guard also denies the audited ones from candidate code at run time
# (object.__getattr__ events of FRAME_GETATTR_AUDITED; sys._getframe / sys._current_frames).
FRAME_ATTRS = frozenset({"gi_frame", "gi_code", "gi_yieldfrom", "cr_frame", "cr_code", "cr_await", "cr_origin",
                         "ag_frame", "ag_code", "ag_await", "tb_frame", "tb_next", "tb_lasti", "f_back", "f_locals",
                         "f_globals", "f_builtins", "f_code", "f_trace", "f_lasti"})
FRAME_GETATTR_AUDITED = frozenset({"gi_frame", "cr_frame", "ag_frame", "tb_frame"})
# ------------------------------------------------------------------------------------------- S2 MODULE_TRAVERSAL
# modules an allowed module re-exports as an attribute (typing.sys, dataclasses.inspect, numpy.ma.core.inspect,
# numpy arrays' .ctypes): MODULE_ATTRS_DENIED as any attribute (base not self/cls); MODULE_CHAIN_DENIED also inside a
# dotted name rooted at an imported module and in import statements (generic names such as 'types' or 'io' only there)
MODULE_ATTRS_DENIED = frozenset({"sys", "os", "inspect", "traceback", "builtins", "gc", "importlib", "threading",
                                 "ctypes", "subprocess", "pickle", "marshal", "weakref", "linecache",
                                 "socket", "shutil", "tempfile", "runpy", "pkgutil", "atexit", "copyreg", "contextlib",
                                 "pathlib"})
MODULE_CHAIN_DENIED = MODULE_ATTRS_DENIED | frozenset({"types", "io", "warnings", "codecs", "platform", "sysconfig",
                                                       "signal", "fileinput", "faulthandler", "tracemalloc", "code",
                                                       "codeop", "site"})

# ------------------------------------------------------------------------------------------- candidate tree (S1)
TREE_MAX_FILES = 200
TREE_MAX_BYTES = 2_000_000
TREE_ALLOWED_SUFFIXES = (".py",)
TREE_MANIFEST = "method.yaml"
TREE_TESTS_DIR = "tests"
TREE_IGNORED = ("__pycache__", ".pyc", ".pyo", ".DS_Store")
KIT_MODULE_NAMES = frozenset({"driver", "blocker", "rules", "static_scan", "dev_check", "cardcheck",
                              "pf_read_validate", "ai4r_schema", "ai4r_problems", "ai4r_method_api", "ai4r_kit"})

# ------------------------------------------------------------------------------------------- J (dev_check)
# the evaluator's J.J_zero (eval/rules.py DEFAULTS, Liu policy J.J_zero): every entry of a block the approved card
# declares neglected must hold |J| <= J_ZERO in the candidate's own matrix (eval/xmodel.py j_result, label
# NEGLECTED_NONZERO); kit/dev_check.py applies the same tolerance (kit gap G1, liu-codex-1 failed on it twice)
J_ZERO = 1e-12

# ------------------------------------------------------------------------------------------- S3 HARDCODED_ID
# (kit gap G3) a string literal in candidate code equal to an identifier of the staged original cases: a case id or
# state name, a coupling unit id, an element id (buses, nodes, pipes and the other carrier element lists) of at least
# ID_MIN_CHARS characters that is not purely digits.  Never an identifier: these vocabularies (carrier names, canonical
# roles and the kit's / schemas' own words), the field names of the case documents and the words of its parameter-key
# templates (static_scan.case_identifiers).
ID_MIN_CHARS = 3
ID_VOCAB = frozenset({
    # carriers and the coupling carrier
    "electric", "heat", "cold", "gas", "coupling",
    # canonical coupling roles and bus types
    "electric_slack", "heat_slack", "gas_slack", "cold_slack", "non_slack", "slack", "ref", "pv", "pq",
    # component kinds and roles, rule families, Jacobian kinds (schema/vocab.py)
    "iteration_scheme", "formulation", "coordinator", "case_transform", "proposed", "baseline",
    "newton", "damped_newton", "lm", "two_step", "fixed_point_outer", "none", "exact", "paper",
    # stop criteria, norms, stop reasons, start rules, matrix stops, targets and case kinds
    "residual", "step", "gradient", "outer_change", "inf", "tol", "max_iter", "diverged", "singular", "nonfinite",
    "flat", "registered", "scaled", "case", "tight", "original", "derived", "ies134", "operating_point", "solver",
})

# ------------------------------------------------------------------------------------------- driver exit codes
EXIT_OK, EXIT_USAGE, EXIT_COMPONENT, EXIT_TIMEOUT, EXIT_HARNESS = 0, 2, 3, 4, 5

# ------------------------------------------------------------------------------------------- canonical input keys
# the input forms of paperflow.read.score.KEY_FORMS (result forms are never inputs)
INPUT_KEY = re.compile(r"^(?:(?:electric|gas|heat|cold)\.(?:[a-z_]+\[[^\[\]]+\]\.)?|coupling\[[^\[\]]+\]\.|"
                       r"operating_point\[[^\[\]]+\]\.|solver\.)[a-z][a-z0-9_]*$")
RESULT_KEY = re.compile(r"^result\[[^\[\]]+\]\.")

# ------------------------------------------------------------------------------------------- stdlib names (3.9)
_STDLIB_39 = """__future__ _abc _ast _bisect _blake2 _codecs _collections _collections_abc _compat_pickle _datetime
_decimal _functools _hashlib _heapq _imp _io _json _locale _md5 _operator _osx_support _pickle _posixsubprocess
_py_abc _pydecimal _pyio _random _sha1 _sha256 _sha3 _sha512 _signal _socket _sre _ssl _stat _statistics _string
_strptime _struct _thread _threading_local _tracemalloc _warnings _weakref _weakrefset abc aifc antigravity argparse
array ast asynchat asyncio asyncore atexit audioop base64 bdb binascii binhex bisect builtins bz2 cProfile calendar
cgi cgitb chunk cmath cmd code codecs codeop collections colorsys compileall concurrent configparser contextlib
contextvars copy copyreg crypt csv ctypes curses dataclasses datetime dbm decimal difflib dis distutils doctest email
encodings ensurepip enum errno faulthandler fcntl filecmp fileinput fnmatch formatter fractions ftplib functools gc
genericpath getopt getpass gettext glob graphlib grp gzip hashlib heapq hmac html http idlelib imaplib imghdr imp
importlib inspect io ipaddress itertools json keyword lib2to3 linecache locale logging lzma mailbox mailcap marshal
math mimetypes mmap modulefinder msilib msvcrt multiprocessing netrc nis nntplib ntpath nturl2path numbers opcode
operator optparse os ossaudiodev parser pathlib pdb pickle pickletools pipes pkgutil platform plistlib poplib posix
posixpath pprint profile pstats pty pwd py_compile pyclbr pydoc pydoc_data pyexpat queue quopri random re readline
reprlib resource rlcompleter runpy sched secrets select selectors shelve shlex shutil signal site smtpd smtplib
sndhdr socket socketserver spwd sqlite3 sre_compile sre_constants sre_parse ssl stat statistics string stringprep
struct subprocess sunau symbol symtable sys sysconfig syslog tabnanny tarfile telnetlib tempfile termios textwrap
this threading time timeit tkinter token tokenize trace traceback tracemalloc tty turtle turtledemo types typing
unicodedata unittest urllib uu uuid venv warnings wave weakref webbrowser winreg winsound wsgiref xdrlib xml xmlrpc
zipapp zipfile zipimport zlib zoneinfo"""
STDLIB = frozenset(getattr(sys, "stdlib_module_names", ())) | frozenset(_STDLIB_39.split())


def shadow_names() -> frozenset:
    """Top-level module names a candidate package may not use."""
    return STDLIB | KIT_MODULE_NAMES | {"numpy", "scipy", "pytest", "tests", "test", "conftest", "setup"} | BLOCKED_MODULES


def is_structural(v: float) -> bool:
    """0, +-1, 2, 3, 4, 0.5 and integer powers of ten need no declaration."""
    a = abs(float(v))
    if a in STRUCTURAL_LITERALS:
        return True
    if a > 0:
        e = round(math.log10(a))
        return abs(a - 10.0 ** e) <= 1e-12 * a
    return False


def significant_digits(text: str) -> int:
    """Significant digits of a numeric literal as written ('0.9873' -> 4, '1e-8' -> 1, '300' -> 1, '1.50' -> 3)."""
    t = text.strip().lower().lstrip("+-").replace("_", "")
    if t.startswith(("0x", "0o", "0b")):
        return 1
    mant = re.split(r"e", t)[0].rstrip("j")
    if "." in mant:
        digits = mant.replace(".", "").lstrip("0")
        return max(len(digits), 1) if digits else 1
    digits = mant.lstrip("0").rstrip("0")
    return max(len(digits), 1)
