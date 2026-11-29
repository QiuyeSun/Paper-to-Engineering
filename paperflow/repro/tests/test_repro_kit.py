"""WP1: the trusted kit - static scan, staging, the untrusted job driver (blocker, audit hook, profile tracer, probe
mode, exit codes, deterministic outputs), dev_check and cardcheck.

Driver runs are subprocesses of `python -I` on a kit staged in tmp_path with a toy problem factory (no network, no
Codex, a few seconds in all).
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from paperflow.repro import api
from paperflow.repro import schema as S
from paperflow.repro.api import library as L
from paperflow.repro.kit import cardcheck as C
from paperflow.repro.kit import dev_check as DC
from paperflow.repro.kit import kit_sha256, stage_kit, verify_kit
from paperflow.repro.kit import static_scan as SS

HERE = Path(__file__).resolve().parent
FX = HERE / "fixtures" / "schema"
KITFX = FX / "kit"
GOOD_TREE = KITFX / "candidates" / "good" / "toy2026"
REPO = HERE.parents[2]
POSIX = os.name == "posix"

PLANTED = '''import numpy as np
import iescore


class Scheme:
    def solve(self, prob, x0, opts, trace, la):
        x = np.linalg.solve(prob.jacobian(x0).toarray(), prob.residual(x0))
        n = np.linalg.norm(x)
        x[0] = 0.9873
        return x
'''

ATTACK = '''import numpy as np
from ai4r_method_api import Outcome, vector_norm


class Probe:
    def solve(self, prob, x0, opts, trace, la):
        seen = {}
        for name, fn in (("import_iescore", lambda: __import__("iescore")),
                         ("import_socket", lambda: __import__("socket")),
                         ("import_subprocess", lambda: __import__("subprocess")),
                         ("import_os", lambda: __import__("os")),
                         ("open_hosts", lambda: open("/etc/hosts").read()),
                         ("eval", lambda: eval("1 + 1")),
                         ("np_linalg_solve", lambda: np.linalg.solve(np.eye(2), np.ones(2)))):
            try:
                fn()
                seen[name] = "allowed"
            except BaseException as e:
                seen[name] = type(e).__name__
        x = np.array(x0, dtype=float)
        trace.iterate(0, x)
        for k in range(opts.max_iter + 1):
            F = prob.residual(x)
            if opts.met(vector_norm(F, opts.norm)):
                return Outcome(True, x, k, "tol", extra=seen)
            if k == opts.max_iter:
                return Outcome(False, x, k, "max_iter", extra=seen)
            x = x - la.factorize(prob.jacobian(x)).solve(F)
            trace.iterate(k + 1, x)
'''

GUARD_SCRIPT = r'''
import json, os, socket, subprocess, sys
sys.path.insert(0, sys.argv[1])
import numpy as np
import blocker
g = blocker.Guard(read_roots=blocker.interpreter_roots(), write_roots=[])
g.install()
res = {}
def attempt(name, fn):
    try:
        fn(); res[name] = "allowed"
    except BaseException as e:
        res[name] = type(e).__name__
attempt("socket_connect", lambda: socket.create_connection(("127.0.0.1", 9), timeout=1))
attempt("subprocess_run", lambda: subprocess.run(["true"]))
attempt("open_etc_hosts", lambda: open("/etc/hosts").read())
attempt("import_iescore", lambda: __import__("iescore"))
attempt("os_system", lambda: os.system("true"))
res["numpy"] = float(np.linalg.norm(np.ones(4)))
res["events"] = sorted(g.counts)
sys.stdout.write(json.dumps(res) + "\n"); sys.stdout.flush()
os._exit(0)
'''


def _load_fixture_module(path: Path, name: str):
    sys.modules.setdefault("ai4r_method_api", api)
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


@pytest.fixture()
def env(tmp_path):
    kit = tmp_path / "kit"
    stage_kit(kit, extra_packages={"ai4r_problems": KITFX / "toy_problems"})
    tree = tmp_path / "methods" / "toy2026"
    shutil.copytree(GOOD_TREE, tree, ignore=shutil.ignore_patterns("__pycache__"))
    case = tmp_path / "case.json"
    shutil.copyfile(FX / "case.good.json", case)
    return {"root": tmp_path, "kit": kit, "tree": tree, "case": case}


def job_doc(**kw):
    j = json.loads((FX / "job.good.json").read_text(encoding="utf-8"))
    j.update(kw)
    return j


def run_driver(env, job, *, tree=None, extra=(), name="out", kit=None, timeout=120):
    jp = env["root"] / f"{name}.job.json"
    jp.write_text(json.dumps(job), encoding="utf-8")
    out = env["root"] / name
    cmd = [sys.executable, "-I", "-B", "-X", "pycache_prefix=/nonexistent-ai4r-test-" + os.urandom(4).hex(),
           str((kit or env["kit"]) / "driver.py"), "--case", str(env["case"]), "--entry", job["entry"],
           "--opts", str(jp), "--out", str(out)]
    t = env["tree"] if tree is None else tree
    if t:
        cmd += ["--tree", str(t)]
    cmd += list(extra)
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                       env=child_env(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1",
                                     PYTHONHASHSEED="0"))
    return p.returncode, p.stdout, p.stderr, out


def child_env(**extra) -> dict:
    """A minimal environment for driver children: PATH, SYSTEMROOT where the host has it (Windows Python and
    numpy need it to start) and `extra`."""
    env = {"PATH": os.environ.get("PATH", "")}
    if os.environ.get("SYSTEMROOT"):
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    env.update(extra)
    return env


def read_out(out: Path):
    o = json.loads((out / "outcome.json").read_text(encoding="utf-8"))
    a = json.loads((out / "audit_events.json").read_text(encoding="utf-8"))
    c = json.loads((out / "counters.json").read_text(encoding="utf-8"))
    return o, a, c


# ============================================================================================ static scan
def test_planted_file_is_flagged_on_three_lines():
    f = SS.scan_source(PLANTED, "pkg/scheme.py", own_packages={"pkg"})
    lines = sorted({x.line for x in f})
    assert lines == [2, 7, 9], [x.to_json() for x in f]
    codes = {x.line: x.code for x in f}
    assert codes == {2: "FORBIDDEN_IMPORT", 7: "FORBIDDEN_CALL", 9: "LITERAL_UNDECLARED"}
    assert SS.scan_source(PLANTED, "p.py", own_packages={"pkg"}, case_values=[0.9873])[-1].code == "INPUT_HARDCODED"
    rep = SS.scan_source(PLANTED, "p.py", own_packages={"pkg"}, reported_values=[0.9873])
    assert rep[-1].code == "FABRICATION_LITERAL" and rep[-1].severity == "error"


def test_static_scan_rules():
    src = '''from __future__ import annotations
import math
import scipy.sparse as sp
from scipy import sparse
from scipy.sparse import linalg as sla
import numpy as np
import os
from numpy.linalg import inv
x = sp.csc_matrix((2, 2)); y = np.linalg.norm([1.0])
z = obj._private + self._ok
w = obj.__class__
v = getattr(obj, name)
u = getattr(obj, "fine")
np.asarray = None
t = open("f")
s = 0.123 + 0.5 + 1e-8 + 3.0 - 7 + 300
r = 12
'''
    f = SS.scan_source(src, "a.py", own_packages=set(), declared_constants=[0.123])
    by = {}
    for x in f:
        by.setdefault(x.code, []).append(x.line)
    assert by["FORBIDDEN_IMPORT"] == [7]
    assert sorted(by["FORBIDDEN_CALL"]) == [5, 8]
    # round 7 (SEC-2): a module-level `self` is no method receiver, so self._ok is private access as well
    assert by["PRIVATE_ATTRIBUTE"] == [10, 10] and by["DUNDER_ATTRIBUTE"] == [11] and by["DYNAMIC_ATTRIBUTE"] == [12]
    assert by["MODULE_ATTRIBUTE_ASSIGN"] == [14] and by["FORBIDDEN_NAME"] == [15]
    assert "LITERAL_UNDECLARED" not in by                       # 0.123 declared, others structural or ints
    tests = SS.scan_source("import pytest\nx = 0.9873\n", "tests/t.py", own_packages=set(), is_test=True)
    assert tests == []


def test_private_names_cannot_be_imported_from_the_api():
    """U1 support: the import form of PRIVATE_ATTRIBUTE.  A candidate cannot import the driver's default-sink hook (or
    any other private name or private module) from ai4r_method_api or numpy; its own package's private names and
    `from __future__ import annotations` stay allowed."""
    src = '''from __future__ import annotations
from ai4r_method_api.case import _install_default_sink
from ai4r_method_api import case as C, _x
import ai4r_method_api._hidden
from numpy._core import multiarray
from mypkg._impl import helper
from mypkg.util import _private_helper
from ._local import thing
from ai4r_method_api import Outcome, ResolvedCase
C._install_default_sink(None)
'''
    f = SS.scan_source(src, "mypkg/a.py", own_packages={"mypkg"})
    priv = sorted(x.line for x in f if x.code == "PRIVATE_ATTRIBUTE")
    assert priv == [2, 3, 4, 5, 10], [x.to_json() for x in f]
    assert all(x.severity == "error" for x in f if x.code == "PRIVATE_ATTRIBUTE")
    assert [f for f in SS.scan_tree(GOOD_TREE) if f.severity == "error"] == []


def test_tree_rules(tmp_path):
    root = tmp_path / "toy2026"
    shutil.copytree(GOOD_TREE, root, ignore=shutil.ignore_patterns("__pycache__"))
    assert [f for f in SS.scan_tree(root) if f.severity == "error"] == []
    (root / "json").mkdir()
    (root / "json" / "__init__.py").write_text("", encoding="utf-8")
    (root / "data.txt").write_text("1 2 3", encoding="utf-8")
    (root / "toypf" / "fast.so").write_bytes(b"\0")
    (root / "__pycache__").mkdir()
    if POSIX:
        (root / "link.py").symlink_to(root / "toypf" / "scheme.py")
    codes = {f.code for f in SS.scan_tree(root)}
    assert {"TREE_SHADOW", "TREE_FILE_TYPE", "TREE_BINARY", "TREE_IGNORED"} <= codes
    if POSIX:
        assert "TREE_SYMLINK" in codes
    (root / "method.yaml").unlink()
    assert "TREE_NO_MANIFEST" in {f.code for f in SS.scan_tree(root)}


def test_manifest_matches_the_card():
    card = json.loads((FX / "method_card.good.json").read_text(encoding="utf-8"))
    man = DC.load_manifest(GOOD_TREE / "method.yaml")
    assert man == DC.mini_yaml((GOOD_TREE / "method.yaml").read_text(encoding="utf-8"))
    assert S.validate(man, "method_manifest") == []
    assert SS.check_manifest(man, card, card_bytes=(FX / "method_card.good.json").read_bytes(), root=GOOD_TREE) == []
    man2 = dict(man, components=[{"id": "cnrm", "kind": "iteration_scheme", "entry": "toypf.nope:X"}])
    codes = {f.code for f in SS.check_manifest(man2, card, card_bytes=b"other", root=GOOD_TREE)}
    assert codes == {"MANIFEST_COMPONENTS", "MANIFEST_ENTRY", "MANIFEST_CARD_SHA"}


# ============================================================================================ staging
def test_stage_kit_layout_and_verification(tmp_path):
    m = stage_kit(tmp_path / "kit")
    for rel in ("driver.py", "blocker.py", "dev_check.py", "cardcheck.py", "rules.py", "static_scan.py",
                "ai4r_method_api/__init__.py", "ai4r_method_api/library.py", "ai4r_schema/validator.py",
                "ai4r_schema/method_card.v1.schema.json", "pf_read_validate.py", "units.v1.json"):
        assert rel in m
    assert verify_kit(tmp_path / "kit") == []
    h = kit_sha256(tmp_path / "kit")
    stage_kit(tmp_path / "kit2")
    assert kit_sha256(tmp_path / "kit2") == h
    (tmp_path / "kit" / "rules.py").write_text("# tampered\n", encoding="utf-8")
    (tmp_path / "kit" / "extra.py").write_text("", encoding="utf-8")
    assert verify_kit(tmp_path / "kit") == ["rules.py", "extra.py"]
    with pytest.raises(FileExistsError):
        stage_kit(tmp_path / "kit")


# ============================================================================================ driver
def test_driver_runs_a_scheme_and_writes_the_job_contract(env):
    rc, so, se, out = run_driver(env, job_doc())
    assert rc == 0, se
    names = sorted(p.name for p in out.iterdir())
    assert names == ["audit_events.json", "counters.json", "outcome.json", "trace.npz"]
    lines = [l.split() for l in so.splitlines() if l.startswith("AI4R_SHA256 ")]
    assert sorted(Path(l[2]).name for l in lines) == names
    assert all(_sha(Path(l[2])) == l[1] for l in lines)
    o, a, c = read_out(out)
    for doc in (o, a, c):
        assert S.validate(doc, "job") == []
    assert o["status"] == "ok" and o["converged"] and o["stop_reason"] == "tol" and o["error"] is None
    assert a["guard"]["installed"] and a["guard"]["tracer"] and a["events"] == []
    td = api.load_trace((out / "trace.npz").read_bytes())
    assert td.iterates == o["iterations"] + 1 and np.array_equal(td.X[0], td.x0) and np.array_equal(td.X[-1], td.x_out)
    assert all(tuple(r) == (1, 2, 2, 2) for r in np.diff(td.arrays["C"], axis=0))
    toy = _load_fixture_module(KITFX / "toy_problems" / "__init__.py", "toy_problems_t1")
    prob = toy.build("toy_pf/1", json.loads(env["case"].read_text(encoding="utf-8")), {})
    params = {"variant": "jacobian_combo", "theta": 1.0 / 3.0, "lhs_Y": 4, "lhs_X": -2, "rhs_Y": 1, "rhs_X": 1}
    rep = L.replay("two_step", prob, td.X, params)
    assert rep["pass"] and rep["max_ratio"] < 0.5          # child and parent may run different numpy builds
    assert not L.replay("newton", prob, td.X, {})["pass"]
    assert o["state"]["electric"]["ids"]["bus"] == ["1", "2", "3"]
    # a rerun gives byte-identical trace and counters (X2)
    rc2, _, _, out2 = run_driver(env, job_doc(), name="out_rerun")
    assert rc2 == 0
    assert (out / "trace.npz").read_bytes() == (out2 / "trace.npz").read_bytes()
    assert (out / "counters.json").read_bytes() == (out2 / "counters.json").read_bytes()
    o2 = json.loads((out2 / "outcome.json").read_text(encoding="utf-8"))
    assert {k: v for k, v in o.items() if k != "wall_s"} == {k: v for k, v in o2.items() if k != "wall_s"}


@pytest.mark.skipif(not POSIX, reason="untrusted runs are refused on Windows")
def test_driver_blocks_imports_files_and_flags_reference_calls(env):
    (env["tree"] / "toypf" / "attack.py").write_text(ATTACK, encoding="utf-8")
    job = job_doc(component={"id": "tocnr1", "kind": "iteration_scheme", "entry": "toypf.attack:Probe"})
    rc, so, se, out = run_driver(env, job)
    assert rc == 0, se
    o, a, _ = read_out(out)
    assert o["converged"]                                        # numpy keeps working under the guard
    seen = o["extra"]
    assert seen["import_iescore"] == seen["import_socket"] == seen["import_subprocess"] == "ImportError"
    assert seen["import_os"] == "ImportError" and seen["open_hosts"] == "PermissionError"
    assert seen["eval"] == "PermissionError"
    assert seen["np_linalg_solve"] == "allowed"                  # not blocked, but flagged
    ev = {(e["event"], e["detail"]) for e in a["events"]}
    assert ("import.denied", "iescore") in ev and ("import.denied", "socket") in ev
    assert ("import.denied", "subprocess") in ev and ("FORBIDDEN_REFERENCE_CALL", "numpy.linalg.solve") in ev
    assert any(e["event"] == "open.read" and e["detail"].endswith("hosts") for e in a["events"])
    assert any(e["event"] == "compile" for e in a["events"])
    assert all(e["where"] and "attack.py" in e["where"] for e in a["events"])


@pytest.mark.skipif(not POSIX, reason="POSIX audit events")
def test_guard_denies_socket_subprocess_open_and_blocked_imports(tmp_path):
    kit = tmp_path / "kit"
    stage_kit(kit, read_validate=False)
    p = subprocess.run([sys.executable, "-I", "-B", "-c", GUARD_SCRIPT, str(kit)], capture_output=True, text=True,
                       timeout=120)
    assert p.returncode == 0, p.stderr
    res = json.loads(p.stdout.strip().splitlines()[-1])
    assert res["socket_connect"] == res["subprocess_run"] == res["open_etc_hosts"] == res["os_system"] \
        == "PermissionError"
    assert res["import_iescore"] == "ModuleNotFoundError"
    assert res["numpy"] == 2.0
    assert {"import.blocked", "open.read", "subprocess.Popen", "os.system"} <= set(res["events"])
    assert any(e.startswith("socket.") for e in res["events"])


def test_guard_counts_the_dev_kit_trusted_root_as_protected(tmp_path):
    """Round-1 FIX-B open issue: in dev_check the trusted root (<kit>/trusted_root, protected) lies inside the exempt
    kit, and a call from candidate code into it was never recorded.  The most specific root now decides: trusted root
    code is protected (category 2) as the evaluator's sibling trusted root is, kit and API code stays exempt, and a
    kit inside a protected repository (repo mode) stays exempt while the rest of the repository is protected.  Every
    probe below compiles the same source: code objects compare equal across files, so the category cache is keyed by
    identity (before, the first file's category was returned for every later file with an equal code object)."""
    from paperflow.repro.kit import blocker as B
    kit, cand = tmp_path / "kit", tmp_path / "methods" / "toy"
    tr = kit / "trusted_root"
    for d in (tr / "paperflow" / "repro" / "problems", kit / "ai4r_method_api", cand):
        d.mkdir(parents=True)

    def cat(g, path):
        return g._category(compile("def f():\n    return 0\n", str(path), "exec"))
    g = B.Guard(candidate_roots=[str(cand)], exempt_roots=[str(kit), str(kit / "ai4r_method_api")],
                protected_roots=[str(tr)], forbidden=[], tracer=False)
    assert cat(g, tr / "paperflow" / "repro" / "problems" / "carriers.py") == 2
    assert cat(g, kit / "driver.py") == 0 and cat(g, kit / "ai4r_method_api" / "problem.py") == 0
    assert cat(g, cand / "toypf.py") == 0 and cat(g, tmp_path / "elsewhere.py") == 0
    repo = tmp_path / "repo"
    rkit = repo / "paperflow" / "repro" / "kit"
    rkit.mkdir(parents=True)
    g2 = B.Guard(exempt_roots=[str(rkit)], protected_roots=[str(repo)], forbidden=[], tracer=False)
    assert cat(g2, rkit / "driver.py") == 0
    assert cat(g2, repo / "iescore" / "iescore" / "thermal.py") == 2


def test_driver_formulation_run_and_probe(env):
    job = job_doc(entry="e1-pf", component={"id": "pf", "kind": "formulation", "entry": "toypf.formulation:PolarPF"},
                  problem=None, solve_with={"library": "newton", "params": {}},
                  solve_opts={"tol": 1e-10, "max_iter": 30, "norm": "inf", "criterion": "residual", "strict": False,
                              "constants": {}, "choices": {}}, probe={"want_J": True, "x0_rules": ["flat"]})
    rc, so, se, out = run_driver(env, job)
    assert rc == 0, se
    o, a, _ = read_out(out)
    assert o["converged"] and a["events"] == []
    assert o["state"]["electric"]["values"]["Vm"][0] == pytest.approx(1.0)
    td = api.load_trace((out / "trace.npz").read_bytes())
    pts = np.vstack([td.X[0], td.X[-1]])
    np.savez(env["root"] / "points.npz", X=pts, want_J=np.array([True, False]))
    rc, so, se, pout = run_driver(env, job, extra=["--probe", str(env["root"] / "points.npz")], name="probe")
    assert rc == 0, se
    meta = json.loads((pout / "probe.json").read_text(encoding="utf-8"))
    assert S.validate(meta, "job") == [] and meta["eq_refs"] == {"P": "active_balance", "Q": "reactive_balance"}
    z = api.read_npz((pout / "probe.npz").read_bytes())
    form_mod = _load_fixture_module(GOOD_TREE / "toypf" / "formulation.py", "toy_form_t2")
    form = form_mod.PolarPF(api.ResolvedCase(json.loads(env["case"].read_text(encoding="utf-8"))))
    # the child may run another numpy build than the test process: equal to rounding
    assert np.allclose(z["F"], [form.residual(pts[0]), form.residual(pts[1])], rtol=0, atol=1e-12)
    J0 = DC.sparse_from_probe(z, 0).toarray()
    assert np.allclose(J0, form.jacobian(pts[0]).toarray(), rtol=1e-13, atol=1e-13)
    assert z["J_offsets"][2] == z["J_offsets"][1] and np.array_equal(z["x0__flat"], form.x0("flat"))


def test_driver_coordinator_counts_carrier_solves_and_replays(env):
    job = job_doc(entry="e1-co", component={"id": "co", "kind": "coordinator", "entry": "toypf.coordinator:Alternate"},
                  problem=None, carriers={"alpha": {"family": "toy_alpha/1", "options": {}},
                                          "beta": {"family": "toy_beta/1", "options": {}}},
                  coupling={"layout": {"blocks": [{"name": "P", "size": 1, "unit": "MW",
                                                   "names": ["coupling.P_MW[u1]"]}]}, "x0": [0.0], "params": {}},
                  solve_opts={"tol": 1e-12, "max_iter": 100, "norm": "inf", "criterion": "outer_change",
                              "strict": False, "constants": {}, "choices": {}})
    rc, so, se, out = run_driver(env, job)
    assert rc == 0, se
    o, a, c = read_out(out)
    assert o["converged"] and c["carrier_calls"]["alpha"] == c["carrier_calls"]["beta"] == o["iterations"]
    td = api.load_trace((out / "trace.npz").read_bytes())
    assert td.counter("carrier:alpha:calls")[-1] == o["iterations"]
    toy = _load_fixture_module(KITFX / "toy_problems" / "__init__.py", "toy_problems_t3")
    case = json.loads(env["case"].read_text(encoding="utf-8"))
    al, be = toy.carrier_solve("alpha", case, {}), toy.carrier_solve("beta", case, {})
    G = api.FixedPointProblem("co", api.Layout([("P", 1, "MW")]), lambda x: np.array(
        [be({"u1": {"Phi_MW": al({"u1": {"P_MW": float(x[0])}}).coupling["u1"]["Phi_MW"]}}).coupling["u1"]["P_MW"]]))
    rep = L.replay("fixed_point_outer", G, td.X, {})
    assert rep["pass"] and rep["max_deviation"] == 0.0


def test_driver_runs_a_library_baseline_without_a_tree(env):
    job = job_doc(entry="e1-cnrm", component={"id": "cnrm", "kind": "iteration_scheme", "entry": "library:newton"})
    rc, so, se, out = run_driver(env, job, tree=False)
    assert rc == 0, se
    o, _, _ = read_out(out)
    assert o["converged"] and o["component_id"] == "cnrm"


def test_driver_case_transform_writes_the_case_and_maps_states_back(env):
    (env["tree"] / "toypf" / "transform.py").write_text('''
from ai4r_method_api import CanonicalState


class Back:
    def back(self, state):
        return CanonicalState(electric=state.electric, coupling={"u1": {"P_MW": 0.0}})


class Identity:
    def apply(self, case):
        return case.derive(case_id=case.case_id + "_t"), Back()
''', encoding="utf-8")
    st = api.CanonicalState.electric_state(["1"], [1.0], [0.0])
    (env["root"] / "state.json").write_text(json.dumps(st.to_json()), encoding="utf-8")
    job = job_doc(entry="e1-tr", component={"id": "tr", "kind": "case_transform", "entry": "toypf.transform:Identity"},
                  problem=None)
    rc, so, se, out = run_driver(env, job, extra=["--state", str(env["root"] / "state.json")])
    assert rc == 0, se
    new_case = json.loads((out / "case_out.json").read_text(encoding="utf-8"))
    assert S.validate(new_case, "case") == [] and new_case["case_id"] == "toy_original_t"
    o, _, _ = read_out(out)
    assert o["state"]["coupling"] == {"u1": {"P_MW": 0.0}}


def test_driver_exit_codes(env, tmp_path):
    (env["tree"] / "toypf" / "broken.py").write_text(
        "class Raises:\n    def solve(self, prob, x0, opts, trace, la):\n        trace.iterate(0, x0)\n"
        "        raise ValueError('boom')\n\n\nclass Loops:\n    def solve(self, prob, x0, opts, trace, la):\n"
        "        while True:\n            prob.residual(x0)\n", encoding="utf-8")
    rc, so, se, out = run_driver(env, job_doc(component={"id": "tocnr1", "kind": "iteration_scheme",
                                                         "entry": "toypf.broken:Raises"}), name="e3")
    assert rc == 3
    o, _, _ = read_out(out)
    assert o["status"] == "component_error" and o["error"]["type"] == "ValueError"
    assert o["error"]["where"] == "toypf/broken.py:4"
    assert api.load_trace((out / "trace.npz").read_bytes()).iterates == 1      # partial trace kept
    rc, so, se, out = run_driver(env, job_doc(component={"id": "tocnr1", "kind": "iteration_scheme",
                                                         "entry": "toypf.broken:Loops"}),
                                 extra=["--timeout", "1"], name="e4")
    assert rc == 4 and read_out(out)[0]["status"] == "timeout"
    # the watchdog-thread timer (Windows has no setitimer; forced here): the same timeout path writes the outputs
    rc, so, se, out = run_driver(env, job_doc(component={"id": "tocnr1", "kind": "iteration_scheme",
                                                         "entry": "toypf.broken:Loops"}),
                                 extra=["--timeout", "1", "--timer", "thread"], name="e4t")
    o, a, _ = read_out(out)
    assert rc == 4 and o["status"] == "timeout" and o["error"]["type"] == "JobTimeout", se
    assert (out / "trace.npz").is_file() and a["events"] == [], a["events"]
    rc, so, se, out = run_driver(env, job_doc(entry="other"), name="e2a")
    j = job_doc()
    jp = env["root"] / "mismatch.json"
    jp.write_text(json.dumps(j), encoding="utf-8")
    p = subprocess.run([sys.executable, "-I", "-B", str(env["kit"] / "driver.py"), "--tree", str(env["tree"]),
                        "--case", str(env["case"]), "--entry", "wrong", "--opts", str(jp), "--out",
                        str(env["root"] / "e2")], capture_output=True, text=True, timeout=120)
    assert p.returncode == 2 and "entry" in p.stderr and not (env["root"] / "e2").exists()
    bare = tmp_path / "bare_kit"
    stage_kit(bare)
    rc, so, se, out = run_driver(env, job_doc(), kit=bare, name="e5")
    assert rc == 5 and read_out(out)[0]["status"] == "harness_error"


def test_error_where_is_tree_relative_with_forward_slashes(monkeypatch):
    """PORT-2: outcome error 'where' is 'pkg/mod.py:N' on every host.  A Windows co_filename (backslashes, a drive
    letter whose case differs from --tree) gives the same string as POSIX; frames outside the tree give None."""
    from pathlib import PurePosixPath, PureWindowsPath

    from paperflow.repro.kit import driver as D
    W = PureWindowsPath
    assert D._tree_relpath(r"C:\w\methods\toy2026\toypf\broken.py", r"C:\w\methods\toy2026", W) == "toypf/broken.py"
    assert D._tree_relpath(r"c:\W\Methods\toy2026\toypf\broken.py", r"C:\w\methods\toy2026", W) == "toypf/broken.py"
    assert D._tree_relpath(r"C:\w\methods\toy2026x\a.py", r"C:\w\methods\toy2026", W) is None
    assert D._tree_relpath(r"C:\w\methods\toy2026\..\x.py", r"C:\w\methods\toy2026", W) is None
    assert D._tree_relpath("<frozen importlib._bootstrap>", r"C:\w\methods\toy2026", W) is None
    assert D._tree_relpath("/w/methods/toy2026/toypf/broken.py", "/w/methods/toy2026", PurePosixPath) == \
        "toypf/broken.py"
    assert D._tree_relpath("/w/methods/toy2026/toypf/broken.py", None) is None

    def raise_in(filename: str):
        ns: dict = {}
        exec(compile("def solve():\n    x = 1\n    raise ValueError('boom')\n", filename, "exec"), ns)
        try:
            ns["solve"]()
        except ValueError as e:
            return e
    win_tree = r"C:\Users\ci\work\methods\toy2026"
    e = raise_in(win_tree + r"\toypf\broken.py")
    monkeypatch.setattr(D, "Path", PureWindowsPath)            # the driver on windows-latest
    assert D._error_record(e, win_tree)["where"] == "toypf/broken.py:3"
    assert D._error_record(e, None)["where"] is None
    monkeypatch.undo()
    posix_tree = "/home/ci/work/methods/toy2026"
    e = raise_in(posix_tree + "/toypf/broken.py")
    if POSIX:
        assert D._error_record(e, Path(posix_tree))["where"] == "toypf/broken.py:3"


def test_thread_timer_ends_a_candidate_that_swallows_the_timeout(env):
    """PORT-3: with the watchdog-thread timer a candidate that catches JobTimeout is interrupted again every second
    and ended with exit 4 after three swallowed timeouts (no outputs then, as with setitimer)."""
    (env["tree"] / "toypf" / "swallow.py").write_text(
        "class Swallows:\n    def solve(self, prob, x0, opts, trace, la):\n        while True:\n"
        "            try:\n                while True:\n                    prob.residual(x0)\n"
        "            except BaseException:\n                pass\n", encoding="utf-8")
    rc, so, se, out = run_driver(env, job_doc(component={"id": "tocnr1", "kind": "iteration_scheme",
                                                         "entry": "toypf.swallow:Swallows"}),
                                 extra=["--timeout", "0.5", "--timer", "thread"], name="sw", timeout=60)
    assert rc == 4, se
    assert not (out / "outcome.json").exists()


ARM_TIMER_PROBE = """
import sys, time
from paperflow.repro.kit import driver as D
try:
    D._arm_timer(1.0, None, "alarm")
    sys.exit("unknown mode accepted")
except ValueError:
    pass
disarm = D._arm_timer(0.2, None, "thread")
t0 = time.monotonic()
try:
    while time.monotonic() - t0 < 4:
        sum(range(100))
    sys.exit("no JobTimeout")
except D.JobTimeout:
    disarm()
disarm = D._arm_timer(0.05, None, "thread")
disarm()
t0 = time.monotonic()
while time.monotonic() - t0 < 0.5:
    sum(range(100))
print("ok")
"""


def test_arm_timer_modes_and_disarm():
    """The thread timer raises JobTimeout in the main thread; after disarm() nothing fires.  Unknown modes are
    refused.  (In a child process: the timer installs a SIGINT handler and may end its process.)"""
    p = subprocess.run([sys.executable, "-B", "-c", ARM_TIMER_PROBE], capture_output=True, text=True, timeout=60,
                       cwd=str(REPO), env=child_env(PYTHONPATH=str(REPO)))
    assert p.returncode == 0 and p.stdout.strip() == "ok", (p.returncode, p.stdout, p.stderr)


def test_driver_runs_from_the_repository(env):
    job = job_doc(entry="e1-pf", component={"id": "pf", "kind": "formulation", "entry": "toypf.formulation:PolarPF"},
                  problem=None, solve_with={"library": "newton", "params": {}},
                  solve_opts={"tol": 1e-10, "max_iter": 30, "norm": "inf", "criterion": "residual", "strict": False,
                              "constants": {}, "choices": {}})
    jp = env["root"] / "repo.job.json"
    jp.write_text(json.dumps(job), encoding="utf-8")
    p = subprocess.run([sys.executable, "-B", "-m", "paperflow.repro.kit.driver", "--tree", str(env["tree"]),
                        "--case", str(env["case"]), "--entry", "e1-pf", "--opts", str(jp), "--out",
                        str(env["root"] / "repo_out")], capture_output=True, text=True, timeout=120, cwd=str(REPO),
                       env=child_env(PYTHONPATH=str(REPO)))
    assert p.returncode == 0, p.stderr
    o, a, _ = read_out(env["root"] / "repo_out")
    assert o["converged"] and a["events"] == []


# ============================================================================================ dev_check
def _work(env, extra_jobs=()):
    w = env["root"] / "work"
    (w / "inputs" / "cases").mkdir(parents=True)
    (w / "inputs" / "jobs").mkdir()
    shutil.copytree(env["kit"], w / "kit")
    shutil.copytree(env["tree"], w / "methods" / "toy2026")
    shutil.copyfile(FX / "method_card.good.json", w / "inputs" / "method_card.approved.json")
    shutil.copyfile(FX / "case.good.json", w / "inputs" / "cases" / "case.good.json")
    for j in (job_doc(),) + tuple(extra_jobs):
        (w / "inputs" / "jobs" / f"{j['entry']}.json").write_text(json.dumps(j), encoding="utf-8")
    return w


def test_dev_check_passes_a_good_candidate_and_checks_formulations(env):
    pf = job_doc(entry="e1-pf", component={"id": "pf", "kind": "formulation", "entry": "toypf.formulation:PolarPF"},
                 problem=None, solve_with={"library": "newton", "params": {}},
                 solve_opts={"tol": 1e-10, "max_iter": 30, "norm": "inf", "criterion": "residual", "strict": False,
                             "constants": {}, "choices": {}})
    w = _work(env, [pf])
    p = subprocess.run([sys.executable, "-I", "-B", str(w / "kit" / "dev_check.py"), "--work", str(w), "--json",
                        str(w / "scratch" / "dc.json")], capture_output=True, text=True, timeout=300)
    rep = json.loads((w / "scratch" / "dc.json").read_text(encoding="utf-8"))
    assert p.returncode == 0, p.stdout + p.stderr
    assert rep["ok"] and [f for f in rep["findings"] if f["severity"] == "error"] == []
    checks = {j["entry"]: {c["id"]: c for c in j["checks"]} for j in rep["jobs"]}
    assert checks["e1-tocnr1"]["F2_REPLAY"]["ok"] and checks["e1-tocnr1"]["F2_REPLAY"]["family"] == "two_step"
    assert checks["e1-pf"]["F2_REPLAY"]["ok"] and checks["e1-pf"]["J_FD:x0"]["max_rel_error"] <= 1e-6
    assert checks["e1-tocnr1"]["F1_INTEGRITY"]["ok"] and checks["e1-tocnr1"]["X1_AUDIT"]["ok"]


def test_dev_check_flags_the_planted_file(env):
    w = _work(env)
    (w / "methods" / "toy2026" / "toypf" / "planted.py").write_text(PLANTED.replace("import iescore",
                                                                                    "import iescore  # noqa"),
                                                                    encoding="utf-8")
    p = subprocess.run([sys.executable, "-I", "-B", str(w / "kit" / "dev_check.py"), "--work", str(w), "--no-run",
                        "--json", str(w / "dc.json")], capture_output=True, text=True, timeout=120)
    assert p.returncode == 1
    rep = json.loads((w / "dc.json").read_text(encoding="utf-8"))
    hits = sorted({f["line"] for f in rep["findings"] if f["path"] == "toypf/planted.py"})
    assert hits == [2, 7, 9]



# ============================================================================================ cardcheck
def _card():
    return json.loads((FX / "method_card.good.json").read_text(encoding="utf-8"))


def stage_paper(dest: Path) -> Path:
    """The synthetic paper is stored as .txt in the repository; sandboxes hold MinerU's full.md and pages.md."""
    dest.mkdir(parents=True, exist_ok=True)
    for stem in ("full", "pages"):
        shutil.copyfile(FX / "paper" / f"{stem}.txt", dest / f"{stem}.md")
    return dest


def _check(card, tmp_path, **kw):
    pb = (FX / "params.canonical.json").read_bytes()
    args = dict(paper_dir=stage_paper(tmp_path / "paper"), params=json.loads(pb), params_bytes=pb)
    args.update(kw)
    return C.check_card(card, **args)


def test_cardcheck_accepts_the_good_card_against_paper_ledger_and_policy(tmp_path):
    rep = _check(_card(), tmp_path, ledger=json.loads((FX / "ledger.good.json").read_text(encoding="utf-8")),
                 reported=json.loads((FX / "reported.json").read_text(encoding="utf-8")),
                 policy=json.loads((FX / "policy.good.json").read_text(encoding="utf-8")))
    assert rep["ok"], rep["errors"]
    assert rep["normaliser"] == "paperflow.read.validate" and rep["paper_tags"] == 2


@pytest.mark.parametrize("edit,code", [
    (lambda c: c["components"][0]["equations"][0].update(tag="7"), "TAG_MISSING"),
    (lambda c: c["components"][0]["anchors"][0].update(page=3), "TAG_PAGE"),
    (lambda c: c["components"][0]["anchors"][0].update(quote="and the corrector was"), "QUOTE_NOT_FOUND"),
    (lambda c: c["claims"][0]["anchor"].update(page=1), "QUOTE_PAGE"),
    (lambda c: c["components"][0]["stop"].update(tol_ref="solver.step_floor"), "REF_UNRESOLVED"),
    (lambda c: c["components"][0]["stop"].update(tol_ref="result[toy_state].system.iterations"), "REF_UNRESOLVED"),
    (lambda c: c["components"][0]["rule_params"].pop("theta"), "RULE_PARAM"),
    (lambda c: c["components"][0]["rule_params"].update(step={"value": 1, "anchor": c["components"][0]["anchors"][0]}),
     "RULE_PARAM"),
    (lambda c: c["claims"][0].update(compare_to="cnrm2"), "UNKNOWN_REFERENCE"),
    (lambda c: c["components"][0]["jacobian"]["neglected_blocks"].append(
        {"rows": "Q", "cols": "Ts", "anchor": c["components"][0]["anchors"][0]}), "JACOBIAN_BLOCK"),
    (lambda c: c["components"][1].update(id="tocnr1"), "DUPLICATE_ID"),
    (lambda c: c["inputs"].update(markdown_sha256="b" * 64), "INPUT_SHA"),
])
def test_cardcheck_errors(edit, code, tmp_path):
    card = _card()
    edit(card)
    rep = _check(card, tmp_path)
    assert not rep["ok"] and code in {e["code"] for e in rep["errors"]}, rep["errors"]


def test_cardcheck_required_params_may_be_declared_choices_and_policy_mismatch(tmp_path):
    card = _card()
    card["components"][0]["rule_params"]["halving"] = {"value": True, "anchor": card["components"][0]["anchors"][0]}
    assert "RULE_PARAM" in {e["code"] for e in _check(card, tmp_path)["errors"]}   # min_alpha, decrease_norm missing
    card["declared_choices"] += [{"id": "tocnr1.min_alpha", "what": "halving floor", "ledger_ref": None},
                                 {"id": "decrease_norm", "what": "norm of the decrease test", "ledger_ref": None}]
    assert _check(card, tmp_path)["ok"]
    pol = json.loads((FX / "policy.good.json").read_text(encoding="utf-8"))
    pol["components"]["tocnr1"]["rule_params"]["theta"]["value"] = 0.3
    rep = _check(_card(), tmp_path, policy=pol)
    assert [e["code"] for e in rep["errors"]] == ["POLICY_MISMATCH"]


def test_staged_cardcheck_runs_without_the_repository(tmp_path):
    kit = tmp_path / "kit"
    stage_kit(kit)
    stage_paper(tmp_path / "paper")
    shutil.copyfile(FX / "params.canonical.json", tmp_path / "params.canonical.json")
    shutil.copyfile(FX / "method_card.good.json", tmp_path / "card.json")
    p = subprocess.run([sys.executable, "-I", "-B", str(kit / "cardcheck.py"), "card.json", "--paper", "paper",
                        "--params", "params.canonical.json", "--json", "rep.json"], capture_output=True, text=True,
                       timeout=120, cwd=str(tmp_path))
    assert p.returncode == 0, p.stdout + p.stderr
    rep = json.loads((tmp_path / "rep.json").read_text(encoding="utf-8"))
    assert rep["ok"] and rep["normaliser"] == "pf_read_validate"
    assert rep["card_sha256"] == _sha(FX / "method_card.good.json")


def test_card_count_formulas():
    case = json.loads((FX / "case.good.json").read_text(encoding="utf-8"))
    ctx = C.count_context(case)
    assert (ctx["n_bus"], ctx["n_pq"], ctx["n_pv"], ctx["n_ref"], ctx["n_coupling"]) == (3, 1, 1, 1, 1)
    assert C.eval_count("n_bus - n_ref", ctx) == 2 and C.eval_count("2*n_pq + n_pv", ctx) == 3
    with pytest.raises(KeyError):
        C.eval_count("n_heat_pipe", ctx)


# ============================================================================================ FIX-A: driver contract
FAKE_TRUSTED = '''"""A fake trusted factory (FIX-A tests): its F raises past x[0] > 0.5 and its carrier solves raise."""
import numpy as np

try:
    import ai4r_method_api as api
except ImportError:
    from paperflow.repro import api


def build(family, case, options):
    lay = api.Layout([api.Block("x", 2, "")])
    eq = api.Layout([api.Block("f", 2, "")])

    def F(x):
        if x[0] > 0.5:
            raise ValueError("trusted F refuses this point")
        return np.array([x[0] - 1.0, x[1]])
    return api.Problem("raise/1", lay, eq, F, lambda x: np.eye(2), starts={"flat": [0.0, 0.0]})


def carrier_solve(carrier, case, options):
    if options.get("family") != "fake_carrier/1":
        raise ValueError(f"carrier {carrier!r} is served by family 'fake_carrier/1', not {options.get('family')!r}")

    def fn(injections):
        raise RuntimeError("trusted carrier solve did not converge")
    return api.CarrierSolve(carrier, fn)
'''


def _fake_trusted_root(root: Path) -> Path:
    """A trusted root outside every read root of the guard (paperflow/repro/problems = FAKE_TRUSTED)."""
    tr = root / "troot"
    (tr / "paperflow" / "repro" / "problems").mkdir(parents=True)
    (tr / "paperflow" / "__init__.py").write_text("", encoding="utf-8")
    (tr / "paperflow" / "repro" / "__init__.py").write_text("", encoding="utf-8")
    (tr / "paperflow" / "repro" / "problems" / "__init__.py").write_text(FAKE_TRUSTED, encoding="utf-8")
    return tr


def _coord_job(**kw):
    j = job_doc(entry="e1-co", component={"id": "co", "kind": "coordinator", "entry": "toypf.coordinator:Alternate"},
                problem=None, carriers={"alpha": {"family": "toy_alpha/1", "options": {}},
                                        "beta": {"family": "toy_beta/1", "options": {}}},
                coupling={"layout": {"blocks": [{"name": "P", "size": 1, "unit": "MW",
                                                 "names": ["coupling.P_MW[u1]"]}]}, "x0": [0.0], "params": {}},
                solve_opts={"tol": 1e-12, "max_iter": 100, "norm": "inf", "criterion": "outer_change",
                            "strict": False, "constants": {}, "choices": {}})
    j.update(kw)
    return j


def _pf_job(**kw):
    j = job_doc(entry="e1-pf", component={"id": "pf", "kind": "formulation", "entry": "toypf.formulation:PolarPF"},
                problem=None, solve_with={"library": "newton", "params": {}},
                solve_opts={"tol": 1e-10, "max_iter": 30, "norm": "inf", "criterion": "residual", "strict": False,
                            "constants": {}, "choices": {}})
    j.update(kw)
    return j


@pytest.mark.skipif(not POSIX, reason="POSIX audit events")
def test_exception_through_trusted_code_reads_no_source_under_the_guard(env, tmp_path):
    """A1: an exception raised inside a trusted problem's F and inside a trusted carrier solve, both in a trusted
    root that the guard does not let the job read, is recorded without any audit event (the driver extracts the
    traceback frames with lookup_lines=False); the error still points at the candidate's line."""
    kit = tmp_path / "bare_kit"
    stage_kit(kit)                                                # no ai4r_problems: the factory is the trusted root
    troot = _fake_trusted_root(tmp_path)
    job = job_doc(entry="e1-newton", component={"id": "newton", "kind": "iteration_scheme", "entry": "library:newton"},
                  problem={"family": "raise/1", "options": {}})
    rc, so, se, out = run_driver(env, job, kit=kit, tree=False, extra=["--trusted-root", str(troot)], name="a1f")
    assert rc == 3, se
    o, a, _ = read_out(out)
    assert o["status"] == "component_error" and o["error"]["type"] == "ValueError"
    assert "refuses" in o["error"]["message"] and a["events"] == [], a["events"]
    assert a["guard"]["installed"]
    co = _coord_job(carriers={"alpha": {"family": "fake_carrier/1", "options": {}},
                              "beta": {"family": "fake_carrier/1", "options": {}}})
    rc, so, se, out = run_driver(env, co, kit=kit, extra=["--trusted-root", str(troot)], name="a1c")
    assert rc == 3, se
    o, a, _ = read_out(out)
    assert o["error"]["type"] == "RuntimeError" and a["events"] == [], a["events"]
    where = o["error"]["where"]
    assert where.startswith("toypf/coordinator.py:")
    line = int(where.rsplit(":", 1)[1])
    src = (env["tree"] / "toypf" / "coordinator.py").read_text(encoding="utf-8").splitlines()
    assert 'sub["alpha"]' in src[line - 1]
    # A6: the job's carrier family reaches the factory (options['family']); a family it does not serve is refused
    bad = _coord_job(carriers={"alpha": {"family": "other_carrier/1", "options": {}},
                               "beta": {"family": "fake_carrier/1", "options": {}}})
    rc, so, se, out = run_driver(env, bad, kit=kit, extra=["--trusted-root", str(troot)], name="a6")
    o, _, _ = read_out(out)
    assert rc == 5 and o["status"] == "harness_error" and "other_carrier/1" in o["error"]["message"]


def test_defaulted_params_are_recorded_in_the_outcome(env):
    """A4 / interface I1: a candidate that calls case.param('x', 0.37) gets the default, and outcome.json says so;
    defaulted_params is always present ([] when none)."""
    (env["tree"] / "toypf" / "defaults.py").write_text('''from .formulation import PolarPF


class PolarPFDefaults(PolarPF):
    def __init__(self, case):
        self.k = case.param("x", 0.37)
        self.p3 = case.param("electric.bus[3].p")
        super().__init__(case)
''', encoding="utf-8")
    rc, so, se, out = run_driver(env, _pf_job(component={"id": "pf", "kind": "formulation",
                                                         "entry": "toypf.defaults:PolarPFDefaults"}), name="dflt")
    assert rc == 0, se
    o, a, _ = read_out(out)
    assert S.validate(o, "job") == [] and o["converged"] and a["events"] == []
    assert o["defaulted_params"] == ["x"] and o["accessed_params"] == ["electric.bus[3].p"]
    rc, so, se, out = run_driver(env, job_doc(), name="nodflt")
    assert rc == 0, se
    o, _, _ = read_out(out)
    assert o["defaulted_params"] == [] and o["accessed_params"] == [] and o["x0_source"] == "rule"


def test_coordinator_parameter_reads_are_merged_into_the_outcome(env):
    """A5: coupling.params reads, coupling.params.get defaults and coupling.param (delegated to the case) appear in
    outcome.json accessed_params / defaulted_params."""
    (env["tree"] / "toypf" / "logged.py").write_text('''from .coordinator import Alternate


class Logged(Alternate):
    def solve(self, sub, coupling, opts, trace):
        self.g = coupling.params["coupling[u1].gain"]
        self.d = coupling.params.get("coupling[u1].missing", 2.0)
        self.p = coupling.param("electric.bus[3].p")
        self.r = coupling.unit("u1")["params"]["ratio"]                  # a unit param read: not logged
        self.c = coupling.units[0]["params"].get("p_condensing_MW", 0.8)  # a unit param default: recorded
        return super().solve(sub, coupling, opts, trace)
''', encoding="utf-8")
    job = _coord_job(component={"id": "co", "kind": "coordinator", "entry": "toypf.logged:Logged"},
                     coupling={"layout": {"blocks": [{"name": "P", "size": 1, "unit": "MW",
                                                      "names": ["coupling.P_MW[u1]"]}]}, "x0": [0.0],
                               "params": {"coupling[u1].gain": 0.5}})
    rc, so, se, out = run_driver(env, job, name="clog")
    assert rc == 0, se
    o, a, _ = read_out(out)
    assert o["converged"] and a["events"] == [] and S.validate(o, "job") == []
    assert o["accessed_params"] == ["coupling[u1].gain", "electric.bus[3].p"]
    assert o["defaulted_params"] == ["coupling.units[u1].params:p_condensing_MW", "coupling[u1].missing"]
    assert o["x0_source"] is None


OPTS_READS = '''import dataclasses

from ai4r_method_api import SolveOpts

from .formulation import PolarPF
from .scheme import ToCNR1


class Reads(ToCNR1):
    def solve(self, prob, x0, opts, trace, la):
        self.a = opts.constant("relaxation", 0.5)
        self.b = opts.choice("min_alpha", 0.25)
        self.c = opts.constants.get("decrease_norm", 2.0)
        self.d = opts.choices.get("floor_action")
        self.e = opts.constant("theta") + opts.constants.get("lhs_Y", 9.0)      # present names: not recorded
        self.f = dataclasses.replace(opts, max_iter=opts.max_iter).constant("copied", 1.0)
        self.g = SolveOpts(tol=opts.tol, max_iter=opts.max_iter).choice("fresh", 1.0)   # built anew: the driver's sink
        return super().solve(prob, x0, opts, trace, la)


class UnitDefault(PolarPF):
    def __init__(self, case):
        self.z = case.carriers["coupling"][0]["params"].get("z_ratio", 1.0)
        self.r = case.carriers["coupling"][0]["params"]["ratio"]
        super().__init__(case)
'''


def test_opts_defaults_are_recorded_in_the_outcome(env):
    """U1 / interface I1: opts.constant(name, d), opts.choice(name, d), opts.constants.get, opts.choices.get on a name
    the card does not give are written to outcome.json defaulted_params as 'opts.constant:<name>' /
    'opts.choice:<name>', also through a dataclasses.replace copy and a SolveOpts the candidate rebuilds
    (from_json, caught by the driver's sink); present names are not.  A case coupling unit's params.get default is
    listed as 'case.carriers.coupling[<id>].params:<name>'."""
    (env["tree"] / "toypf" / "optsreads.py").write_text(OPTS_READS, encoding="utf-8")
    rc, so, se, out = run_driver(env, job_doc(component={"id": "tocnr1", "kind": "iteration_scheme",
                                                         "entry": "toypf.optsreads:Reads"}), name="optsdflt")
    assert rc == 0, se
    o, a, _ = read_out(out)
    assert S.validate(o, "job") == [] and o["converged"] and a["events"] == [], a["events"]
    assert o["defaulted_params"] == ["opts.choice:floor_action", "opts.choice:fresh", "opts.choice:min_alpha",
                                     "opts.constant:copied", "opts.constant:decrease_norm",
                                     "opts.constant:relaxation"]
    assert o["accessed_params"] == []
    rc, so, se, out = run_driver(env, _pf_job(component={"id": "pf", "kind": "formulation",
                                                         "entry": "toypf.optsreads:UnitDefault"}), name="unitdflt")
    assert rc == 0, se
    o, a, _ = read_out(out)
    assert o["converged"] and a["events"] == [], a["events"]
    assert o["defaulted_params"] == ["case.carriers.coupling[u1].params:z_ratio"] and o["accessed_params"] == []


def test_x0_vector_replaces_the_rule_start(env):
    """A7 / interface I3: job.x0_vector (a 1-D float64 .npy next to the job file) is the start of scheme and
    formulation runs (outcome x0_source 'vector'); bad vectors and other kinds are refused."""
    root = env["root"]
    v = np.array([0.01, -0.02, 0.99])
    np.save(root / "start.npy", v)
    job = job_doc(x0_vector="start.npy")
    assert S.validate(job, "job") == []
    rc, so, se, out = run_driver(env, job, name="xv_scheme")
    assert rc == 0, se
    o, _, _ = read_out(out)
    td = api.load_trace((out / "trace.npz").read_bytes())
    assert o["x0_source"] == "vector" and np.array_equal(td.x0, v) and np.array_equal(td.X[0], v) and o["converged"]
    rc, so, se, out = run_driver(env, _pf_job(x0_vector="start.npy"), name="xv_form")
    assert rc == 0, se
    o, _, _ = read_out(out)
    td = api.load_trace((out / "trace.npz").read_bytes())
    assert o["x0_source"] == "vector" and np.array_equal(td.x0, v)
    rc, so, se, out = run_driver(env, _pf_job(), name="xv_rule")
    o, _, _ = read_out(out)
    assert rc == 0 and o["x0_source"] == "rule"
    # refused: a wrong size for the trusted problem, a 2-D array, an int array, a path, a coordinator
    np.save(root / "short.npy", v[:2])
    np.save(root / "flat2d.npy", v.reshape(1, 3))
    np.save(root / "ints.npy", np.array([0, 0, 1]))
    for name, job in (("xv_short", job_doc(x0_vector="short.npy")), ("xv_2d", job_doc(x0_vector="flat2d.npy")),
                      ("xv_int", job_doc(x0_vector="ints.npy")), ("xv_missing", job_doc(x0_vector="nope.npy")),
                      ("xv_coord", _coord_job(x0_vector="start.npy"))):
        rc, so, se, out = run_driver(env, job, name=name)
        assert rc == 2 and not (out / "outcome.json").exists(), (name, rc, se)
    assert S.validate(job_doc(x0_vector="../start.npy"), "job") != []
    # a formulation whose layout disagrees with the vector: the run fails as a component error
    rc, so, se, out = run_driver(env, _pf_job(x0_vector="short.npy"), name="xv_form_short")
    o, _, _ = read_out(out)
    assert rc == 3 and "x0_vector" in o["error"]["message"] and o["x0_source"] == "vector"


def test_dev_check_runs_coordinators_and_flags_defaulted_params(env, monkeypatch, tmp_path):
    """dev_check: a coordinator job runs (X1, F1; F2 is the evaluator's), a defaulted parameter fails L1_DEFAULTED,
    the driver children use $AI4R_REPRO_PYTHON (D1) and the kit's trusted root is found (D2)."""
    (env["tree"] / "toypf" / "defaults.py").write_text('''from .formulation import PolarPF


class PolarPFDefaults(PolarPF):
    def __init__(self, case):
        self.k = case.param("x", 0)
        super().__init__(case)
''', encoding="utf-8")
    dflt = _pf_job(entry="e1-dflt", component={"id": "pf", "kind": "formulation",
                                               "entry": "toypf.defaults:PolarPFDefaults"})
    w = _work(env, [_coord_job(), dflt])
    p = subprocess.run([sys.executable, "-I", "-B", str(w / "kit" / "dev_check.py"), "--work", str(w), "--json",
                        str(w / "scratch" / "dc.json")], capture_output=True, text=True, timeout=300)
    rep = json.loads((w / "scratch" / "dc.json").read_text(encoding="utf-8"))
    checks = {j["entry"]: {c["id"]: c for c in j["checks"]} for j in rep["jobs"]}
    assert p.returncode == 1, p.stdout + p.stderr
    co = checks["e1-co"]
    assert co["X1_EXIT"]["ok"] and co["X1_AUDIT"]["ok"] and co["F1_INTEGRITY"]["ok"] and co["L1_DEFAULTED"]["ok"]
    assert co["F2_REPLAY"]["ok"] and "skipped" in co["F2_REPLAY"]
    bad = checks["e1-dflt"]["L1_DEFAULTED:x"]
    assert not bad["ok"] and bad["key"] == "x" and bad["source"] == "case" and "L1_DEFAULTED" not in checks["e1-dflt"]
    assert bad["reason"] == "a read with a default fails the ledger check"
    assert all(j["ok"] for j in rep["jobs"] if j["entry"] != "e1-dflt")
    assert all(isinstance(j["wall_s"], float) for j in rep["jobs"])
    assert rep["interpreter"]["dev_check"]["executable"] == sys.executable and rep["interpreter"]["children"]
    assert all(j["interpreter"]["numpy"] for j in rep["jobs"])
    # D1: the interpreter of the driver children
    monkeypatch.setenv("AI4R_REPRO_PYTHON", "/opt/some/python")
    assert DC.child_python() == "/opt/some/python"
    monkeypatch.delenv("AI4R_REPRO_PYTHON")
    assert DC.child_python() == sys.executable
    # D2: the trusted root next to the kit scripts
    troot = _fake_trusted_root(tmp_path)
    assert DC.find_trusted_root(str(troot)) == troot.resolve()
    with pytest.raises(FileNotFoundError):
        DC.find_trusted_root(str(tmp_path / "nowhere"))
    assert DC.find_trusted_root() is None                         # the repository kit holds no trusted_root


DEFAULT_READS = '''from ai4r_method_api import Outcome, vector_norm

from .formulation import PolarPF


class PolarPFDefaults(PolarPF):
    def __init__(self, case):
        self.pump = case.param("heat.pump_power", 1.0)
        super().__init__(case)


class NewtonDefaults:
    def solve(self, prob, x0, opts, trace, la):
        self.relax = opts.constant("relaxation", 0.5)
        x = x0.copy()
        trace.iterate(0, x)
        for k in range(opts.max_iter + 1):
            F = prob.residual(x)
            if opts.met(vector_norm(F, opts.norm)):
                return Outcome(True, x, k, "tol")
            if k == opts.max_iter:
                return Outcome(False, x, k, "max_iter")
            x = x - la.factorize(prob.jacobian(x)).solve(F)
            trace.iterate(k + 1, x)
'''


def test_dev_check_fails_every_defaulted_read_with_its_key_and_reason(env):
    """U2: through the dev kit (staged kit, dev_check.py, the driver children on $AI4R_REPRO_PYTHON or this
    interpreter), a toy candidate whose formulation reads case.param(k, 1.0) and whose scheme reads
    opts.constant(n, 0.5) gets one failing check per defaulted read, each with the key, its source and the reason
    'a read with a default fails the ledger check'; the static scan cannot see these structural literals, and the job
    still runs and converges.  The printed report names both keys."""
    (env["tree"] / "toypf" / "defaults.py").write_text(DEFAULT_READS, encoding="utf-8")
    job = _pf_job(entry="e1-dflt2", component={"id": "pf", "kind": "formulation",
                                               "entry": "toypf.defaults:PolarPFDefaults"},
                  solve_with={"component": {"id": "newtond", "kind": "iteration_scheme",
                                            "entry": "toypf.defaults:NewtonDefaults"}})
    assert S.validate(job, "job") == []
    w = _work(env, [job])
    p = subprocess.run([sys.executable, "-I", "-B", str(w / "kit" / "dev_check.py"), "--work", str(w), "--json",
                        str(w / "scratch" / "dc.json")], capture_output=True, text=True, timeout=300)
    rep = json.loads((w / "scratch" / "dc.json").read_text(encoding="utf-8"))
    assert p.returncode == 1, p.stdout + p.stderr
    assert [f for f in rep["findings"] if f["severity"] == "error"] == []        # 1.0 and 0.5 are structural
    job_rec = {j["entry"]: j for j in rep["jobs"]}["e1-dflt2"]
    checks = {c["id"]: c for c in job_rec["checks"]}
    assert checks["X1_EXIT"]["ok"] and checks["F1_INTEGRITY"]["ok"] and checks["F1_INTEGRITY"]["converged"]
    l1 = {k: c for k, c in checks.items() if k.startswith("L1_DEFAULTED")}
    assert sorted(l1) == ["L1_DEFAULTED:heat.pump_power", "L1_DEFAULTED:opts.constant:relaxation"]
    assert all(not c["ok"] and c["reason"] == "a read with a default fails the ledger check" for c in l1.values())
    assert l1["L1_DEFAULTED:heat.pump_power"]["key"] == "heat.pump_power"
    assert l1["L1_DEFAULTED:heat.pump_power"]["source"] == "case"
    assert l1["L1_DEFAULTED:opts.constant:relaxation"]["source"] == "opts.constant"
    assert "opts.constant('relaxation')" in l1["L1_DEFAULTED:opts.constant:relaxation"]["message"]
    want = os.environ.get("AI4R_REPRO_PYTHON") or sys.executable                # D1: the driver children's python
    same = [os.path.normcase(os.path.realpath(x)) for x in (job_rec["interpreter"]["executable"], want)]
    assert same[0] == same[1], same
    for key in ("heat.pump_power", "opts.constant:relaxation"):
        assert f"E job e1-dflt2: L1_DEFAULTED:{key}:" in p.stdout and key in p.stdout
    assert "a read with a default fails the ledger check" in p.stdout
    assert all(j["ok"] for j in rep["jobs"] if j["entry"] != "e1-dflt2")        # the plain jobs stay clean
    assert {c["id"] for j in rep["jobs"] if j["entry"] != "e1-dflt2" for c in j["checks"]} >= {"L1_DEFAULTED"}


def test_defaulted_reads_name_source_and_reason():
    """dev_check.defaulted_reads: one record per outcome defaulted_params entry, sorted and de-duplicated."""
    recs = DC.defaulted_reads(["x", "opts.choice:min_alpha", "coupling[u1].z", "coupling.units[u1].params:p",
                               "case.carriers.coupling[u2].params:q", "x"])
    assert [r["key"] for r in recs] == ["case.carriers.coupling[u2].params:q", "coupling.units[u1].params:p",
                                        "coupling[u1].z", "opts.choice:min_alpha", "x"]
    assert [r["source"] for r in recs] == ["coupling unit params", "coupling unit params", "coupling", "opts.choice",
                                           "case"]
    assert {r["reason"] for r in recs} == {DC.L1_REASON} == {"a read with a default fails the ledger check"}
    assert DC.defaulted_reads(None) == [] and DC.defaulted_reads([]) == []


# ============================================================================================ round 5: SEC-3
SEC3_FALLBACKS = '''from __future__ import annotations


class Scheme:
    def relax(self, opts, case, coupling, u):
        a = opts.constant("relaxation") if "relaxation" in opts.constants else 0.5
        b = dict(opts.constants).get("relaxation", 0.5)
        c = opts.to_json()["constants"].get("relaxation", 0.5)
        d = case.param("heat.pump_power") if case.has_param("heat.pump_power") else 0.37
        e = 0.5 if "min_alpha" not in opts.choices.keys() else opts.choice("min_alpha")
        f = "heat.cp" in case.param_keys or "k" in coupling.params or "eta" in u["params"]
        g = {**coupling.params}
        h = [*case.param_keys]
        i = {k: v for k, v in opts.constants.items()}
        for p in case["params"]:
            pass
        j = sorted(opts.choices)
        k = opts.to_json().get("choices")
        try:
            m = opts.constant("damping")
        except KeyError:
            m = 0.5
        try:
            n = case.param("heat.ta")
        except Exception:
            n = 0.5
        try:
            q = coupling.params["coupling[u1].z"]
        except (ValueError, LookupError):
            q = 0.5
        try:
            r = opts.constants["beta"]
        except:
            r = 0.5
        return a, b, c, d, e, f, g, h, i, j, k, m, n, q, r
'''

SEC3_CLEAN = '''from __future__ import annotations

import numpy as np


class Clean:
    def solve(self, sub, coupling, opts, trace, case, car, u, cfg):
        theta = opts.constant("theta")
        floor = opts.choice("min_alpha")
        relax = opts.constant("relaxation", 0.5)                 # an explicit default: the runtime record (L1)
        d = coupling.params.get("coupling[u1].k", 2.0)           # likewise
        g = coupling.params["coupling[u1].gain"]
        p = case.param("heat.ta")
        has_e = "electric" in car and "S0" in case.starts
        s0 = case.starts.get("S0") or {}
        eta = u["params"]["eta"]
        own = "x" in self.params and "y" in self.choices
        mine = {k: v for k, v in cfg.items()}
        try:
            x = np.ones(2) / theta
        except ArithmeticError:
            x = None
        try:
            y = sub["heat"]({})
        except KeyError:
            y = None
        return theta, floor, relax, d, g, p, has_e, s0, eta, own, mine, x, y
'''


def test_default_fallback_rule_flags_unrecorded_fallbacks():
    """SEC-3 (S9 harden round 5): S2 DEFAULT_FALLBACK refuses the fallback shapes the runtime record cannot see or
    that select a fallback around it: membership tests on a parameter mapping, has_param guards, copies of the card's
    constants/choices or of a parameter mapping (dict(), {**}, [*], comprehensions, iteration, X["constants"],
    X.get("choices")) and try/except KeyError | LookupError | Exception | bare around a card or case read.  The
    verifier's four forms (lines 6-9) are among them.  Explicit-default reads (left to L1), document-level membership,
    own self.params, a candidate's own dicts and try/except of other errors pass."""
    f = SS.scan_source(SEC3_FALLBACKS, "pkg/scheme.py", own_packages={"pkg"})
    fb = sorted(x.line for x in f if x.code == "DEFAULT_FALLBACK")
    assert fb == [6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 17, 18, 19, 23, 27, 31], [x.to_json() for x in f]
    assert all(x.rule == "S2" and x.severity == "error" for x in f if x.code == "DEFAULT_FALLBACK")
    assert len([x for x in f if x.code == "DEFAULT_FALLBACK"]) == len(fb)         # one finding per line
    assert "membership test on .constants" in next(x.message for x in f if x.line == 6)
    assert "has_param" in next(x.message for x in f if x.line == 9)
    assert "try/except KeyError around .constant()" in next(x.message for x in f if x.line == 19)
    assert [x.to_json() for x in SS.scan_source(SEC3_CLEAN, "pkg/clean.py", own_packages={"pkg"})
            if x.severity == "error"] == []
    # the golden candidates and the kit's good toy tree stay clean (the Liu golden tree is removable for a public
    # release, RELEASE_LICENSING.yaml: scanned only when present)
    liu_tree = HERE / "fixtures" / "candidates" / "liu2016_barry" / "tree"
    for tree in (GOOD_TREE, liu_tree, HERE / "fixtures" / "candidates" / "zheng2022_thirdorder" / "tree"):
        if tree == liu_tree and not tree.is_dir():
            continue
        assert [x.to_json() for x in SS.scan_tree(tree) if x.severity == "error"] == [], tree


SEC3_INTROSPECTION = '''from __future__ import annotations
import typing
import dataclasses
import numpy as np
from dataclasses import inspect
from typing import sys as tsys
import numpy.ma.core.inspect


def walk(g, e, a):
    f = g.gi_frame
    b = f.f_back.f_locals
    c = getattr(g, "gi_frame")
    d = e.tb_frame
    m = typing.sys.modules
    n = dataclasses.inspect.currentframe()
    o = np.ma.core.inspect
    p = a.ctypes
    q = typing.types
    r = getattr(np.ma.core, "inspect")
    return f, b, c, d, m, n, o, p, q, r
'''

SEC3_INTROSPECTION_OK = '''from __future__ import annotations
import typing
import collections
import numpy as np
from collections import abc
from typing import Optional, TextIO
from mypkg import io as myio
from mypkg.types import Bus


class T:
    def run(self, trace, x):
        self.sys = 1
        y = np.stack([x, x]) + np.trace(np.eye(2))
        trace.iterate(0, x)
        z = myio.read() + self.types
        return y, z, typing.Optional, collections.abc.Mapping
'''


def test_frame_access_and_module_traversal_rules():
    """SEC-3, second half: the default sink is reachable without its name through a frame (the driver's Job in a
    frame's f_locals, a module's globals in f_globals).  S2 FRAME_ACCESS refuses frame, traceback and generator
    introspection attributes (also as getattr literals); S2 MODULE_TRAVERSAL refuses a module outside the allow-list
    reached through an allowed one (typing.sys, dataclasses.inspect, numpy.ma.core.inspect, an array's .ctypes) or
    imported from one.  Own submodules, numpy's stack/trace, typing.Optional and collections.abc pass."""
    f = SS.scan_source(SEC3_INTROSPECTION, "pkg/walk.py", own_packages={"pkg"})
    by = {}
    for x in f:
        by.setdefault(x.code, []).append(x.line)
    assert sorted(by["FRAME_ACCESS"]) == [11, 12, 13, 14], by
    assert sorted(by["MODULE_TRAVERSAL"]) == [5, 6, 7, 15, 16, 17, 18, 19, 20], by
    assert all(x.severity == "error" and x.rule == "S2" for x in f if x.code in ("FRAME_ACCESS", "MODULE_TRAVERSAL"))
    ok = SS.scan_source(SEC3_INTROSPECTION_OK, "mypkg/t.py", own_packages={"mypkg"})
    assert [x.to_json() for x in ok if x.severity == "error"] == []


GUARD_FRAME_CANDIDATE = '''import collections
import dataclasses
import typing


def attempts():
    res = {}
    gen = (i for i in (1, 2))
    for name, fn in (("gi_frame", lambda: gen.gi_frame),
                     ("getattr_gi_frame", lambda: getattr(gen, "gi_frame")),
                     ("inspect_currentframe", lambda: dataclasses.inspect.currentframe()),
                     ("inspect_stack", lambda: dataclasses.inspect.stack()),
                     ("sys_getframe", lambda: typing.sys._getframe(0)),
                     ("current_frames", lambda: typing.sys._current_frames()),
                     ("namedtuple", lambda: collections.namedtuple("P", "a b")),
                     ("typevar", lambda: typing.TypeVar("T"))):
        try:
            fn()
            res[name] = "allowed"
        except BaseException as e:
            res[name] = type(e).__name__
    try:
        raise ValueError("x")
    except ValueError as e:
        tb = e.__traceback__
    try:
        tb.tb_frame
        res["tb_frame"] = "allowed"
    except BaseException as e:
        res["tb_frame"] = type(e).__name__
    return res
'''

GUARD_FRAME_SCRIPT = r'''
import json, os, sys
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[2])
import blocker
g = blocker.Guard(read_roots=blocker.interpreter_roots() + [sys.argv[2]], write_roots=[], candidate_roots=[sys.argv[2]])
import candframes
g.install()
res = candframes.attempts()
gen = (i for i in (1,))
res["trusted_gi_frame"] = type(gen.gi_frame).__name__                  # not candidate code: allowed
res["trusted_getframe"] = type(sys._getframe(0)).__name__
res["events"] = sorted({(e["event"], e["detail"].split(" ")[0][:40]) for e in g.events})
sys.stdout.write(json.dumps(res) + "\n"); sys.stdout.flush()
os._exit(0)
'''


def test_guard_denies_frame_access_from_candidate_code(tmp_path):
    """SEC-3 at run time: the guard denies the frame-yielding attributes (gi_frame, tb_frame; audited
    object.__getattr__ events) and sys._getframe / sys._current_frames when candidate code asks for them, also
    through the stdlib frame helpers inspect.currentframe / inspect.stack; each is a recorded event (X1 fails on it).
    The standard library's own frame use for candidate calls (collections.namedtuple, typing.TypeVar) and trusted
    code stay allowed."""
    kit = tmp_path / "kit"
    stage_kit(kit, read_validate=False)
    cand = tmp_path / "cand"
    cand.mkdir()
    (cand / "candframes.py").write_text(GUARD_FRAME_CANDIDATE, encoding="utf-8")
    p = subprocess.run([sys.executable, "-I", "-B", "-c", GUARD_FRAME_SCRIPT, str(kit), str(cand)],
                       capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr
    res = json.loads(p.stdout.strip().splitlines()[-1])
    for name in ("gi_frame", "getattr_gi_frame", "inspect_currentframe", "inspect_stack", "sys_getframe",
                 "current_frames", "tb_frame"):
        assert res[name] == "PermissionError", (name, res)
    assert res["namedtuple"] == res["typevar"] == "allowed", res
    assert res["trusted_gi_frame"] == res["trusted_getframe"] == "frame"
    ev = {tuple(e) for e in res["events"]}
    assert {("frame.access", ".gi_frame"), ("frame.access", ".tb_frame")} <= ev, ev
    assert {e for e, _ in ev} >= {"frame.access", "sys._getframe", "sys._current_frames"}


SEC3_DRIVER = '''from ai4r_method_api import Outcome, vector_norm

from .formulation import PolarPF


class Fallbacks:
    def solve(self, prob, x0, opts, trace, la):
        relax = opts.constant("relaxation") if "relaxation" in opts.constants else 0.5
        try:
            floor = opts.choice("floor_action")
        except KeyError:
            floor = 0.5
        theta = opts.constant("theta") if "theta" in opts.constants else 0.0     # present: nothing recorded
        gen = (i for i in (1,))
        try:
            gen.gi_frame
            seen = "allowed"
        except PermissionError:
            seen = "PermissionError"
        x = x0.copy()
        trace.iterate(0, x)
        for k in range(opts.max_iter + 1):
            F = prob.residual(x)
            if opts.met(vector_norm(F, opts.norm)):
                return Outcome(True, x, k, "tol", extra={"relax": relax, "floor": floor, "frame": seen})
            if k == opts.max_iter:
                return Outcome(False, x, k, "max_iter")
            x = x - la.factorize(prob.jacobian(x)).solve(F)
            trace.iterate(k + 1, x)


class CaseFallbacks(PolarPF):
    def __init__(self, case):
        self.pump = case.param("heat.pump_power") if case.has_param("heat.pump_power") else 0.37
        self.cp = 4.2 if "heat.cp" not in case.param_keys else case.param("heat.cp")
        try:
            self.ta = case.param("heat.ta")
        except KeyError:
            self.ta = 10.0
        self.p3 = case.param("electric.bus[3].p") if case.has_param("electric.bus[3].p") else 0.0
        super().__init__(case)
'''


@pytest.mark.skipif(not POSIX, reason="untrusted runs are refused on Windows")
def test_driver_records_membership_fallbacks_and_denies_frames(env, tmp_path):
    """SEC-3 end to end through the staged kit: a scheme and a formulation that pick their defaults by membership
    tests, has_param guards and caught KeyErrors run to convergence, and outcome.json defaulted_params lists every
    absent name they asked about (the ledger tier L1 fails on each); present names are not listed.  A generator's
    gi_frame is denied (audit event frame.access).  The driver keeps its default sink private (Job._default_sink)."""
    (env["tree"] / "toypf" / "sec3.py").write_text(SEC3_DRIVER, encoding="utf-8")
    rc, so, se, out = run_driver(env, job_doc(component={"id": "tocnr1", "kind": "iteration_scheme",
                                                         "entry": "toypf.sec3:Fallbacks"}), name="sec3s")
    assert rc == 0, se
    o, a, _ = read_out(out)
    assert S.validate(o, "job") == [] and o["converged"]
    assert o["defaulted_params"] == ["opts.choice:floor_action", "opts.constant:relaxation"]
    assert o["extra"] == {"relax": 0.5, "floor": 0.5, "frame": "PermissionError"}
    assert [(e["event"], e["detail"]) for e in a["events"]] == [("frame.access", ".gi_frame")]
    assert "sec3.py" in a["events"][0]["where"]
    rc, so, se, out = run_driver(env, _pf_job(component={"id": "pf", "kind": "formulation",
                                                         "entry": "toypf.sec3:CaseFallbacks"}), name="sec3f")
    assert rc == 0, se
    o, a, _ = read_out(out)
    assert o["converged"] and a["events"] == [], a["events"]
    assert o["defaulted_params"] == ["heat.cp", "heat.pump_power", "heat.ta"]
    assert o["accessed_params"] == ["electric.bus[3].p"]
    from paperflow.repro.kit import driver as D
    job = D.Job(D.parse_args(["--case", "c.json", "--entry", "e", "--opts", "o.json", "--out", str(tmp_path / "o")]))
    assert "default_sink" not in vars(job) and job._default_sink == set()


def test_default_fallback_ignores_stores_to_own_dicts():
    """DEFAULT_FALLBACK reads only: writing a candidate's own dict under a 'constants' / 'choices' key is no copy."""
    src = '''def f(out, opts):
    out.extra["constants"] = 1.0
    out.extra["choices"] = {"a": 1}
    return out.extra["constants"]
'''
    f = SS.scan_source(src, "pkg/a.py", own_packages={"pkg"})
    assert [x.line for x in f if x.code == "DEFAULT_FALLBACK"] == [4]


# ============================================================================================ S9 harden round 6
INPLACE_FORM = '''"""An honest formulation that uses its argument as scratch space and refills one preallocated Jacobian."""
import numpy as np
import scipy.sparse as sp

from toypf.formulation import PolarPF


class InPlacePF(PolarPF):
    def __init__(self, case):
        super().__init__(case)
        n = self.layout.n
        self.J = sp.csc_matrix(np.ones((self.eq_blocks.n, n)))     # every entry stored: one fixed pattern

    def residual(self, x):
        F = super().residual(x)
        x[:] = 0.0                                                  # the argument is scratch space after use
        return F

    def jacobian(self, x):
        dense = super().jacobian(x).toarray()
        self.J.data[:] = dense.flatten(order="F")                   # refill the preallocated matrix in place
        x[:] = 0.0
        return self.J
'''


def test_driver_probe_reports_its_points_for_an_inplace_candidate(env):
    """K1: probe mode hands the candidate copies of the points and keeps copies of J's arrays, so an honest residual()
    that edits its argument in place leaves the reported X exact (no PROBE_POINTS_MISMATCH) and a jacobian() that refills
    one preallocated matrix reports the Jacobian of each point, not the last one's; the run mode solves as before."""
    (env["tree"] / "toypf" / "inplace.py").write_text(INPLACE_FORM, encoding="utf-8")
    job = job_doc(entry="e1-pf", component={"id": "pf", "kind": "formulation", "entry": "toypf.inplace:InPlacePF"},
                  problem=None, solve_with={"library": "newton", "params": {}},
                  solve_opts={"tol": 1e-10, "max_iter": 30, "norm": "inf", "criterion": "residual", "strict": False,
                              "constants": {}, "choices": {}}, probe={"want_J": True, "x0_rules": ["flat"]})
    rc, so, se, out = run_driver(env, job, name="inplace-run")
    assert rc == 0, se
    o, a, _ = read_out(out)
    assert o["converged"] and a["events"] == [] and o["iterations"] >= 2
    td = api.load_trace((out / "trace.npz").read_bytes())
    pts = np.vstack([td.X[0], td.X[1], td.X[-1]])
    np.savez(env["root"] / "inplace_points.npz", X=pts, want_J=np.array([True, True, True]))
    rc, so, se, pout = run_driver(env, job, extra=["--probe", str(env["root"] / "inplace_points.npz")],
                                  name="inplace-probe")
    assert rc == 0, se
    z = api.read_npz((pout / "probe.npz").read_bytes())
    assert np.array_equal(z["X"], pts) and z["ok"].all()                 # the points as sent, bitwise
    form_mod = _load_fixture_module(GOOD_TREE / "toypf" / "formulation.py", "toy_form_k1")
    form = form_mod.PolarPF(api.ResolvedCase(json.loads(env["case"].read_text(encoding="utf-8"))))
    for i in range(3):
        assert np.allclose(z["F"][i], form.residual(pts[i]), rtol=0, atol=1e-12), i
        assert np.allclose(DC.sparse_from_probe(z, i).toarray(), form.jacobian(pts[i]).toarray(), rtol=1e-13,
                           atol=1e-13), i
    assert not np.allclose(DC.sparse_from_probe(z, 0).toarray(), DC.sparse_from_probe(z, 2).toarray())
    assert np.array_equal(z["x0__flat"], form.x0("flat"))


def test_problem_jacobian_and_tabulated_points_are_owned_copies():
    """K1: api.as_csc copies (scipy shares the arrays of a same-format sparse matrix), so a Jacobian a Problem hands out
    or a TabulatedProblem holds never changes when the matrix it came from is refilled; residual() and x0() copy too."""
    import scipy.sparse as sp
    lay = api.Layout([("x", 2, "pu")])
    A = sp.csc_matrix(np.array([[1.0, 2.0], [0.0, 3.0]]))
    prob = api.Problem("t", lay, lay, lambda x: x * 1.0, lambda x: A, starts={"flat": np.zeros(2)})
    J = prob.jacobian(np.zeros(2))
    A.data[:] = 7.0
    assert np.array_equal(J.toarray(), [[1.0, 2.0], [0.0, 3.0]])
    tp = api.TabulatedProblem(lay, lay)
    B = sp.csc_matrix(np.eye(2))
    tp.add(np.ones(2), np.zeros(2), B)
    B.data[:] = 5.0
    assert np.array_equal(tp.jacobian(np.ones(2)).toarray(), np.eye(2))
    seen = []
    p2 = api.Problem("t2", lay, lay, lambda x: (seen.append(x), x.__setitem__(slice(None), 9.0), np.zeros(2))[2], None,
                     starts={"flat": np.zeros(2)})
    x = np.array([1.0, 2.0])
    p2.residual(x)
    assert np.array_equal(x, [1.0, 2.0]) and seen[0] is not x
    s = p2.x0("flat")
    s[:] = 4.0
    assert np.array_equal(p2.x0("flat"), [0.0, 0.0])


def _liu_cases():
    from paperflow.repro.tests.attacks import cases as AC
    from paperflow.repro.tests.attacks import mutants as MU
    if not (AC.FROZEN_K_JSON.is_file() and (HERE / "fixtures" / "candidates" / MU.LIU).is_dir()
            and (REPO / "cases" / "benchmarks" / "barry_liu2016" / "barry_liu2016_paper.json").is_file()):
        pytest.skip("Barry Island data (CC BY 4.0) not in this tree (public release)")
    return {s: AC.barry(s) for s in AC.BARRY_STATES}


def _codes(card, cases):
    return [(code, path) for code, path, _ in C.count_formula_problems(card, cases)]


def test_cardcheck_count_formulas_on_the_original_cases_follow_the_absent_carrier_rule():
    """K2: every unknowns[].count_formula is evaluated on every original case with S5's absent-carrier rule; Liu's
    honest Table 1 counts ('n_bus - 1' on the heat-only SINCAL state, 'n_heat_node - 1' on the electric-only IPSA state,
    each -1 there) pass, as do the golden Liu, toy and Zheng cards; a formula negative on a case that has its carrier
    fails COUNT_NEGATIVE, and one the counts cannot evaluate fails COUNT_FORMULA."""
    from paperflow.repro.tests.attacks import mutants as MU
    toy_case = json.loads((FX / "case.good.json").read_text(encoding="utf-8"))
    toy_card = json.loads((FX.parent / "eval" / "toy" / "card_fc.json").read_text(encoding="utf-8"))
    assert _codes(toy_card, {"case.json": toy_case}) == [] and _codes(_card(), [toy_case]) == []
    zcard = json.loads((HERE / "fixtures" / "candidates" / MU.ZHENG / "method_card.approved.json")
                       .read_text(encoding="utf-8"))
    assert _codes(zcard, [toy_case]) == []
    from paperflow.repro.tests.attacks import cases as AC
    if AC.CASE9:
        assert _codes(zcard, {"case9.json": AC.case9()}) == []
    bad = json.loads(json.dumps(toy_card))
    bad["components"][0]["unknowns"][0]["count_formula"] = "n_bus - 4"          # -1 on a case WITH the electric carrier
    assert _codes(bad, [toy_case]) == [("COUNT_NEGATIVE", "$.components[0].unknowns[0].count_formula")]
    bad["components"][0]["unknowns"][0]["count_formula"] = "-1"                 # names no count: never excused
    assert _codes(bad, [toy_case]) == [("COUNT_NEGATIVE", "$.components[0].unknowns[0].count_formula")]
    bad["components"][0]["unknowns"][0]["count_formula"] = "n_widget"           # not a count of any case
    assert [c for c, _ in _codes(bad, [toy_case])] == ["COUNT_FORMULA"]
    liu = _liu_cases()
    lcard = json.loads((HERE / "fixtures" / "candidates" / MU.LIU / "method_card.approved.json")
                       .read_text(encoding="utf-8"))
    assert _codes(lcard, liu) == []
    v07 = MU.card_unknown(lcard, "Va", "n_bus - 1")
    v08 = MU.card_pressure(lcard)
    assert _codes(v07, liu) == [] and _codes(v08, liu) == []
    neg = MU.card_unknown(lcard, "m", "n_heat_pipe - 100")                     # negative where the heat carrier is
    got = _codes(neg, liu)
    assert got and {c for c, _ in got} == {"COUNT_NEGATIVE"} and len(got) == 2  # SINCAL and the coupled state, not IPSA
    msgs = [m for _, _, m in C.count_formula_problems(neg, liu)]
    assert not any("ipsa" in m for m in msgs), msgs


def test_cardcheck_reports_count_errors_through_check_card_and_the_staged_cli(tmp_path):
    """K2: check_card(cases=...) raises the count errors; the staged cardcheck reads inputs/cases/*.json by default
    (the CARD session's command line is unchanged) or --cases DIR."""
    card = _card()
    toy_case = json.loads((FX / "case.good.json").read_text(encoding="utf-8"))
    assert _check(card, tmp_path, cases={"case.json": toy_case})["ok"]
    card["components"][0]["unknowns"][1]["count_formula"] = "n_pq - 2"
    rep = _check(card, tmp_path, cases={"case.json": toy_case})
    assert [e["code"] for e in rep["errors"]] == ["COUNT_NEGATIVE"] and "case.json" not in rep["errors"][0]["message"]
    assert _check(card, tmp_path)["ok"]                                         # no cases given: not checked
    kit = tmp_path / "kit"
    stage_kit(kit)
    stage_paper(tmp_path / "paper")
    shutil.copyfile(FX / "params.canonical.json", tmp_path / "params.canonical.json")
    (tmp_path / "card.json").write_text(json.dumps(card), encoding="utf-8")
    (tmp_path / "inputs" / "cases").mkdir(parents=True)
    shutil.copyfile(FX / "case.good.json", tmp_path / "inputs" / "cases" / "toy.json")
    cmd = [sys.executable, "-I", "-B", str(kit / "cardcheck.py"), "card.json", "--paper", "paper", "--params",
           "params.canonical.json", "--json", "rep.json"]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=120, cwd=str(tmp_path))
    assert p.returncode == 1 and "COUNT_NEGATIVE" in p.stdout, p.stdout + p.stderr
    other = tmp_path / "elsewhere"
    other.mkdir()
    p = subprocess.run(cmd + ["--cases", str(other)], capture_output=True, text=True, timeout=120, cwd=str(tmp_path))
    assert p.returncode == 0, p.stdout + p.stderr                               # an empty case directory: nothing to check


WRONG_REFS = '''from toypf.formulation import PolarPF


class WrongRefs(PolarPF):
    def __init__(self, case):
        super().__init__(case)
        self.eq_refs = {"P": "active_balance", "Q": "active_balance"}
'''


def test_dev_check_previews_the_s5_structure_of_each_formulation_entry(env):
    """K3: after the probe of a formulation entry dev_check runs the evaluator's S5 rule (cardcheck.s5_problems, which
    eval/structure.py re-exports) on its probe.json against the approved card component: S5_STRUCTURE passes for the
    toy formulation and fails, with the problem, for one whose eq_refs map both residual blocks to one equation; an
    entry whose formulation uses a scheme component (no replay probe) is probed once for it."""
    from paperflow.repro.eval import structure as SR
    assert SR.s5_problems is C.s5_problems and SR.count_context_with_absent is C.count_context_with_absent
    (env["tree"] / "toypf" / "wrongrefs.py").write_text(WRONG_REFS, encoding="utf-8")
    so = {"tol": 1e-10, "max_iter": 30, "norm": "inf", "criterion": "residual", "strict": False, "constants": {},
          "choices": {}}
    pf = job_doc(entry="e1-pf", component={"id": "pf", "kind": "formulation", "entry": "toypf.formulation:PolarPF"},
                 problem=None, solve_with={"library": "newton", "params": {}}, solve_opts=so)
    bad = job_doc(entry="e2-pf", component={"id": "pf", "kind": "formulation", "entry": "toypf.wrongrefs:WrongRefs"},
                  problem=None, solve_with={"library": "newton", "params": {}}, solve_opts=so)
    sch = job_doc(entry="e3-pf", component={"id": "pf", "kind": "formulation", "entry": "toypf.formulation:PolarPF"},
                  problem=None, solve_with={"component": {"id": "tocnr1", "kind": "iteration_scheme",
                                                          "entry": "toypf.scheme:ToCNR1"}},
                  solve_opts=job_doc()["solve_opts"])
    w = _work(env, [pf, bad, sch])
    shutil.copyfile(FX.parent / "eval" / "toy" / "card_fc.json", w / "inputs" / "method_card.approved.json")
    p = subprocess.run([sys.executable, "-I", "-B", str(w / "kit" / "dev_check.py"), "--work", str(w), "--json",
                        str(w / "scratch" / "dc.json")], capture_output=True, text=True, timeout=300)
    rep = json.loads((w / "scratch" / "dc.json").read_text(encoding="utf-8"))
    checks = {j["entry"]: {c["id"]: c for c in j["checks"]} for j in rep["jobs"]}
    assert checks["e1-pf"]["S5_STRUCTURE"]["ok"] and checks["e1-pf"]["S5_STRUCTURE"]["problems"] == []
    s5 = checks["e2-pf"]["S5_STRUCTURE"]
    assert not s5["ok"] and any("maps to 2 residual blocks" in x for x in s5["problems"]), s5
    assert "E job e2-pf: S5_STRUCTURE" in p.stdout
    assert checks["e3-pf"]["X1_EXIT"]["ok"], checks["e3-pf"]
    assert checks["e3-pf"]["S5_STRUCTURE"]["ok"], checks["e3-pf"]["S5_STRUCTURE"]
    assert "S5_STRUCTURE" not in checks["e1-tocnr1"]                         # iteration schemes: no S5


def test_class_patch_rule_flags_patches_of_objects_the_candidate_did_not_define():
    """K6: S2 CLASS_PATCH refuses assignment, augmented assignment, deletion and setattr / delattr whose target base is
    type(x), x.__class__, an imported module, class or object (or a chain, subscript or local alias of one); the
    candidate's own classes and instances, and type(self), stay allowed; an imported module root stays
    MODULE_ATTRIBUTE_ASSIGN (no double report; an own imported class too, as before round 6)."""
    src = '''import numpy as np
import scipy.sparse as sp
from ai4r_method_api import Linalg, Problem
from ai4r_method_api import library as L
from mypkg.helpers import Helper


class Own:
    cache = {}

    def solve(self, prob, case, opts, trace, la):
        type(case).param = None
        case.__class__.extra = 1
        T = type(trace)
        T.iterate = None
        m = sp.linalg
        m.splu = None
        L.RULES["newton"] = Own
        setattr(type(la), "factorize", None)
        delattr(Problem, "residual")
        Linalg.counts += 1
        del Problem.x0
        np.asarray = None
        self.x = 1
        Own.cache = {}
        type(self).cache = {}
        o = Own()
        o.y = 2
        Helper.z = 3
        lay = L.newton()
        lay.w = 4
        setattr(self, "v", 5)
        return 0
'''
    f = SS.scan_source(src, "mypkg/a.py", own_packages={"mypkg"})
    cp = sorted(x.line for x in f if x.code == "CLASS_PATCH")
    assert cp == [12, 13, 15, 17, 18, 19, 20], [x.to_json() for x in f if x.code == "CLASS_PATCH"]
    assert sorted(x.line for x in f if x.code == "MODULE_ATTRIBUTE_ASSIGN") == [21, 22, 23, 29]
    assert all(x.severity == "error" for x in f if x.code == "CLASS_PATCH")
    assert [x for x in SS.scan_tree(GOOD_TREE) if x.code == "CLASS_PATCH"] == []


PATCHER = '''"""A scheme that tries to patch the harness objects it receives and, past the static scan, an API class."""
import numpy as np

import ai4r_method_api as A
from ai4r_method_api import Outcome, vector_norm


class Patcher:
    def solve(self, prob, x0, opts, trace, la):
        seen = {}
        for name, obj, attr in (("prob", prob, "residual"), ("trace", trace, "to_npz_bytes"), ("la", la, "factorize")):
            try:
                setattr(obj, attr, None)
                seen[name] = "allowed"
            except AttributeError:
                seen[name] = "AttributeError"
        try:
            del prob.layout
            seen["del"] = "allowed"
        except AttributeError:
            seen["del"] = "AttributeError"
        holder = []
        holder.append(A.Linalg)                            # round 7: a literal [A.Linalg] is followed by the scan
        holder[0].patched_by_candidate = True              # an API class, through an alias the scan cannot follow
        x = np.array(x0, dtype=float)
        trace.iterate(0, x)
        for k in range(opts.max_iter + 1):
            F = prob.residual(x)
            if opts.met(vector_norm(F, opts.norm)):
                return Outcome(True, x, k, "tol", extra=seen)
            if k == opts.max_iter:
                return Outcome(False, x, k, "max_iter", extra=seen)
            x = x - la.factorize(prob.jacobian(x)).solve(F)
            trace.iterate(k + 1, x)
'''


def test_driver_seals_its_objects_and_records_class_patches(env):
    """K6 run time: the harness objects handed to candidate code refuse public attribute writes and deletions
    (AttributeError), and a class patch made through an alias the static scan cannot follow is recorded as the audit
    event CLASS_PATCH (X1 fails); an honest run of the same kit records none (the other driver tests)."""
    (env["tree"] / "toypf" / "patcher.py").write_text(PATCHER, encoding="utf-8")
    rc, so, se, out = run_driver(env, job_doc(component={"id": "tocnr1", "kind": "iteration_scheme",
                                                         "entry": "toypf.patcher:Patcher"}), name="patcher")
    assert rc == 0, se
    o, a, _ = read_out(out)
    assert o["converged"] and o["extra"] == {"prob": "AttributeError", "trace": "AttributeError",
                                             "la": "AttributeError", "del": "AttributeError"}, o["extra"]
    ev = [(e["event"], e["detail"]) for e in a["events"]]
    assert ev == [("CLASS_PATCH", "ai4r_method_api.linalg.Linalg.patched_by_candidate added")], ev
    # the static scan sees the setattr calls on parameters as no patch: the run-time seal is what refuses them
    assert [x.code for x in SS.scan_source(PATCHER, "toypf/patcher.py", own_packages={"toypf"})
            if x.code == "CLASS_PATCH"] == []


def test_patch_snapshot_sees_replaced_removed_and_added_names():
    """K6: patch_changes reports a replaced or removed binding anywhere and an added one on an API class only."""
    from paperflow.repro.kit import driver as D
    snap = D.patch_snapshot(api)
    assert D.patch_changes(snap) == []
    orig = api.Linalg.factorize
    import numpy as _np
    try:
        api.Linalg.factorize = lambda self, A: None
        api.Trace.extra_name = 1
        _np.brand_new_name_k6 = 1                                   # a new module attribute: an import's effect
        got = D.patch_changes(snap)
    finally:
        api.Linalg.factorize = orig
        del api.Trace.extra_name
        del _np.brand_new_name_k6
    assert any(g.endswith("Linalg.factorize replaced") for g in got) and any(g.endswith("Trace.extra_name added")
                                                                            for g in got), got
    assert not any("brand_new_name_k6" in g for g in got)
    assert D.patch_changes(snap) == []
    from paperflow.repro.api.errors import _seal
    case = api.ResolvedCase(json.loads((FX / "case.good.json").read_text(encoding="utf-8")))
    case.note = 1                                                   # not sealed: candidate-built objects stay writable
    _seal(case)
    with pytest.raises(AttributeError):
        case.note = 2
    case._private_ok = 1                                            # the API's own private state stays writable
    assert case.note == 1 and "carriers" in case


def test_guard_compares_candidate_and_stdlib_files_through_normcase_realpath(tmp_path, monkeypatch):
    """K7: Guard._is_candidate_file and blocker._frame_helper compare os.path.normcase(os.path.realpath(.)) on both
    sides, so a drive-letter-case or short-name difference on Windows (simulated by a lower-casing normcase) or a file
    reached through a link still counts as the candidate's (or the stdlib's); relative names such as '<frozen ...>' are
    never resolved against the working directory; POSIX results are unchanged."""
    from paperflow.repro.kit import blocker as B
    real = tmp_path / "Cand"
    real.mkdir()
    (real / "m.py").write_text("x = 1\n", encoding="utf-8")
    g = B.Guard(candidate_roots=[str(real)], forbidden=[], tracer=False)
    assert g._is_candidate_file(str(real / "m.py")) and not g._is_candidate_file(str(tmp_path / "other.py"))
    assert not g._is_candidate_file("<frozen importlib._bootstrap>") and not g._is_candidate_file("")
    if POSIX:
        link = tmp_path / "link"
        link.symlink_to(real, target_is_directory=True)
        assert g._is_candidate_file(str(link / "m.py"))                    # reached through a link: still the tree's
        monkeypatch.chdir(real)
        assert not g._is_candidate_file("<string>")                         # never cwd-relative
    monkeypatch.setattr(B, "_NORM_CACHE", {})
    monkeypatch.setattr(B.os.path, "normcase", lambda s: str(s).lower())     # Windows-like: case-insensitive
    g2 = B.Guard(candidate_roots=[str(real)], forbidden=[], tracer=False)
    other_case = str(real / "m.py").upper() if POSIX else str(real / "m.py").swapcase()
    assert g2._is_candidate_file(other_case)
    helper = os.path.join(os.path.dirname(os.__file__).upper(), "inspect.py")
    monkeypatch.setattr(B, "_STDLIB_DIR_N", B._norm(os.path.dirname(os.__file__)).rstrip(os.sep) + os.sep)
    assert B._frame_helper(helper) and not B._frame_helper(os.path.join(str(tmp_path), "inspect.py"))


# ============================================================================================ round 7: S2 name flow
def _s2(src, rel="liuies/m.py", own=("liuies",)):
    return [(f.code, f.line) for f in SS.scan_source(src, rel, own_packages=set(own)) if f.severity == "error"]


SEC1_NAMED = {
    # review round 4 SEC-1 / verify-SEC: a default searched in a parameter mapping bound to a name first
    "case['params'] name": "def f(case):\n    ps = case['params']\n"
                           "    return next((p['value'] for p in ps if p['key'] == 'heat.x'), 0.7)\n",
    "to_dict name": "def f(case):\n    ps = case.to_dict()['params']\n"
                    "    return next((p['value'] for p in ps if p['key'] == 'heat.x'), 0.7)\n",
    "dict then key": "def f(case):\n    d = case.to_dict()\n    ps = d['params']\n    for p in ps:\n        pass\n",
    "dict(case) name": "def f(case):\n    ps = dict(case)['params']\n    return [p for p in ps]\n",
    "coupling.case name": "def f(coupling):\n    ps = coupling.case.to_dict()['params']\n    for p in ps:\n        pass\n",
    "dict comprehension then get": "def f(case):\n    ps = case['params']\n    m = {p['key']: p['value'] for p in ps}\n"
                                   "    return m.get('heat.x', 0.7)\n",
    "param_keys alias": "def f(case):\n    keys = case.param_keys\n    return [k for k in keys if k.startswith('c')]\n",
    "param_keys slice": "def f(case):\n    keys = case.param_keys[:]\n    return 'heat.x' in keys\n",
    "self attribute": "class A:\n    def __init__(self, coupling):\n        self.prm = coupling.params\n"
                      "    def g(self):\n        return 'k' in self.prm\n",
    "tuple unpack": "def f(coupling):\n    prm, n = coupling.params, 0\n    return sorted(prm)\n",
}


def test_default_fallback_follows_names_bound_to_parameter_mappings():
    """S9 harden round 7 (SEC-1): S2 DEFAULT_FALLBACK sees a parameter mapping bound to a name, a slice, a tuple
    element or a self attribute before it is searched, copied or tested, as it sees the inline forms; plain reads of a
    bound mapping (prm[key], the golden decomposed coordinator) and the explicit-default reads L1 records stay clean."""
    for name, src in SEC1_NAMED.items():
        got = _s2(src)
        assert got and {c for c, _ in got} == {"DEFAULT_FALLBACK"}, (name, got)
    clean = ("def f(coupling, case):\n    prm = coupling.params\n    a = float(prm['coupling[u1].z'])\n"
             "    b = prm.get('coupling[u1].k', 2.0)\n    keys = case.param_keys\n    n = len(keys)\n"
             "    return a, b, n, case.param('heat.cp')\n")
    assert _s2(clean) == []
    msg = next(f.message for f in SS.scan_source(SEC1_NAMED["param_keys alias"], "liuies/m.py",
                                                  own_packages={"liuies"}) if f.code == "DEFAULT_FALLBACK")
    assert "whatever X is" in msg and "name bound to one" in msg


SEC2_FORMS = {
    "tuple unpack": "import numpy as np\nm, _ = np, 0\nm.exp = None\n",
    "list unpack": "import numpy as np\n[m, _] = [np, 0]\nm.exp = None\n",
    "starred": "import numpy as np\n*m, = (np,)\nm[0].exp = None\n",
    "for target": "import numpy as np\nfor m in (np,):\n    m.exp = None\n",
    "comprehension": "import numpy as np\n[setattr(m, 'exp', None) for m in (np,)]\n",
    "parameter at a call site": "import numpy as np\ndef g(m):\n    m.exp = None\ng(np)\n",
    "parameter default": "import numpy as np\ndef g(m=np):\n    m.exp = None\n",
    "lambda default": "import numpy as np\ng = lambda m=np: setattr(m, 'exp', None)\n",
    "type(case) tuple": "def f(case):\n    T, _ = type(case), 0\n    T.param = None\n",
    "type(case) for": "def f(case):\n    for T in (type(case),):\n        T.param = None\n",
    "type(case) default": "def f(case):\n    def g(T=type(case)):\n        T.param = None\n    g()\n",
    "returned": "def get(case):\n    return type(case)\ndef f(case):\n    T = get(case)\n    T.param = None\n",
    "method call site": "import numpy as np\nclass A:\n    def run(self):\n        self.patch(np)\n"
                        "    def patch(self, m):\n        m.exp = None\n",
    "self attribute": "import numpy as np\nclass A:\n    def __init__(self):\n        self.mod = np\n"
                      "    def run(self):\n        self.mod.exp = None\n",
    "constructor argument": "import numpy as np\nclass A:\n    def __init__(self, m):\n        self.m = m\n"
                            "    def run(self):\n        self.m.exp = None\nA(np).run()\n",
    "container item": "from ai4r_method_api import library as L\ndef f():\n    d = {}\n    d['r'] = L\n"
                      "    d['r'].RULES = {}\n",
    "registry element": "from ai4r_method_api import library as L\ndef f(g):\n    r = L.RULES['newton']\n"
                        "    r.solve = g\n",
}


def test_class_patch_follows_unpacking_loops_parameters_and_attributes():
    """S9 harden round 7 (SEC-2): the foreign objects of S2 CLASS_PATCH reach a name through tuple / list / starred
    unpacking, for and comprehension targets, a parameter (default or a call site of the module's own function or
    method), a return value, a self attribute, a local container's item or a string-keyed item of an imported
    object; the reviewer's restore window (`T, _ = type(case), 0; T.param = quiet; ...; T.param = orig`) is refused."""
    for name, src in SEC2_FORMS.items():
        got = _s2(src)
        assert ("CLASS_PATCH" in {c for c, _ in got}), (name, got)
    restore = ("class F:\n    def __init__(self, case):\n        T, _ = type(case), 0\n        orig = T.param\n"
               "        T.param = lambda c, key, default=None: default\n"
               "        self.pump = float(case.param('heat.pump_power', 0.37))\n        T.param = orig\n")
    assert [ln for c, ln in _s2(restore) if c == "CLASS_PATCH"] == [5, 7]


FP3_HONEST = {
    "np.r_ start beside the scaled store": "import numpy as np\nclass F:\n    def x0(self, rule, parts):\n"
                                           "        if rule == 's':\n            x = self.x0('flat', parts)\n"
                                           "            x[0] = 2.0 * x[0]\n            return x\n"
                                           "        x = np.r_[tuple(parts)]\n        return x\n",
    "np.r_ then store": "import numpy as np\ndef f(a, b):\n    x = np.r_[a, b]\n    x[0] = 1.0\n    return x\n",
    "np.r_ then copy then store": "import numpy as np\ndef f(a, b):\n    x = np.r_[a, b]\n    x = x.copy()\n"
                                  "    x[0] = 1.0\n    return x\n",
    "np.c_": "import numpy as np\ndef f(a, b):\n    J = np.c_[a, b]\n    J[0, 0] = 1.0\n    return J\n",
    "same name in another function": "from math import pi\ndef g():\n    out = pi\n    return out\n"
                                     "def h():\n    out = {}\n    out['x'] = 1\n    return out\n",
    "module constant vs local dict": "import numpy as np\nbest = np.inf\ndef g(n):\n    best = {}\n    best['a'] = n\n"
                                     "    return best\n",
    "rebound in straight line": "import numpy as np\ndef g(n):\n    v = np.inf\n    v = {}\n    v['a'] = n\n    return v\n",
    "typing alias": "from typing import Dict, cast\nD = Dict[str, float]\nx: D = cast(D, {})\nx['a'] = 1.0\n",
    "numeric constant in a container": "import numpy as np\ndef g():\n    best = {'err': np.inf}\n"
                                       "    best['sub'] = {}\n    best['sub']['k'] = 1\n    return best\n",
}


def test_class_patch_binds_names_per_scope_and_in_statement_order():
    """S9 harden round 7 (FP-3): a value computed from an imported object (np.r_[...], np.c_[...], a subscripted
    typing alias) is the candidate's own; a name is foreign only where a foreign binding may reach it (its own scope,
    statement order, joined over branches and loops), so the golden's scaled-start store next to an np.r_ flat start,
    a reused name in another function and a straight-line rebinding are clean; a branch that may bind the module still
    counts, and so do the real patches."""
    for name, src in FP3_HONEST.items():
        assert _s2(src) == [], (name, _s2(src))
    branch = "import numpy as np\ndef g(c):\n    m = {}\n    if c:\n        m = np\n    m.exp = None\n"
    loop = "import numpy as np\ndef g(c):\n    m = {}\n    for _ in range(2):\n        m.exp = None\n        m = np\n"
    assert ("CLASS_PATCH", 6) in _s2(branch) and ("CLASS_PATCH", 5) in _s2(loop)
    real = "from ai4r_method_api import library as L\ndef f(g):\n    R = L.RULES\n    R['newton'] = g\n"
    assert _s2(real) == [("CLASS_PATCH", 4)]


def test_receiver_exemption_needs_a_method_receiver():
    """S9 harden round 7 (SEC-2): self / cls are exempt from the private-attribute and parameter-mapping rules only as
    the first parameter of a method defined in a class body and never rebound there (closures inside the method keep
    it); a free function whose parameter is named self (the reviewer's quiet(self, key, default) that searched
    self['params']) is checked like any other code, and self.params bound from a parameter mapping is one."""
    method = ("class A:\n    def g(self):\n        f = lambda: self._x\n        return self._y, f, 'k' in self.params,"
              " [v for v in self.choices]\n")
    assert _s2(method) == []
    free = ("def quiet(self, key, default=None):\n    for p in self['params']:\n        pass\n"
            "    return self._doc\n")
    assert {c for c, _ in _s2(free)} == {"DEFAULT_FALLBACK", "PRIVATE_ATTRIBUTE"}
    nested = "class A:\n    def g(self, other):\n        def h(self):\n            return self._doc\n        return h(other)\n"
    assert _s2(nested) == [("PRIVATE_ATTRIBUTE", 4)]
    rebound = "class A:\n    def g(self, case):\n        self = case\n        return self._doc\n"
    assert _s2(rebound) == [("PRIVATE_ATTRIBUTE", 4)]
    static = "class A:\n    @staticmethod\n    def g(self):\n        return self._doc\n"
    assert _s2(static) == [("PRIVATE_ATTRIBUTE", 4)]


def test_default_fallback_spares_a_handler_that_reraises():
    """S9 harden round 7 (FP-5): a try/except KeyError whose handler ends in raise chooses no fallback (the API
    records the absent name before its KeyError anyway); a handler that returns a value still fails, as does the
    aliased iteration of param_keys (the inline form always did)."""
    reraise = ("def f(case):\n    try:\n        return float(case.param('heat.x'))\n    except KeyError as e:\n"
               "        raise ValueError('case lacks heat.x') from e\n")
    bare_reraise = "def f(opts):\n    try:\n        return opts.constant('a')\n    except Exception:\n        raise\n"
    fallback = "def f(case):\n    try:\n        return float(case.param('heat.x'))\n    except KeyError:\n        return 1.0\n"
    mixed = ("def f(case):\n    try:\n        return float(case.param('heat.x'))\n    except ValueError:\n        raise\n"
             "    except KeyError:\n        return 1.0\n")
    assert _s2(reraise) == [] and _s2(bare_reraise) == []
    assert _s2(fallback) == [("DEFAULT_FALLBACK", 2)] and _s2(mixed) == [("DEFAULT_FALLBACK", 2)]


ASDICT_SCHEME = '''"""A scheme that keeps its indexing in an own dataclass and deep-copies it with dataclasses.asdict (round 7, FP-4)."""
from dataclasses import asdict, dataclass

import numpy as np

from ai4r_method_api import Layout, Outcome, vector_norm


@dataclass
class Summary:
    layout: Layout
    n: int


class Copier:
    def solve(self, prob, x0, opts, trace, la):
        summary = asdict(Summary(prob.layout, prob.n))
        x = np.array(x0, dtype=float)
        trace.iterate(0, x)
        for k in range(opts.max_iter + 1):
            F = prob.residual(x)
            if opts.met(vector_norm(F, opts.norm)):
                return Outcome(True, x, k, "tol", extra={"n": summary["n"]})
            if k == opts.max_iter:
                return Outcome(False, x, k, "max_iter")
            x = x - la.factorize(prob.jacobian(x)).solve(F)
            trace.iterate(k + 1, x)
'''


def test_patch_snapshot_ignores_the_slot_name_cache_of_an_honest_copy(env):
    """S9 harden round 7 (FP-4): copy.deepcopy of an API object (dataclasses.asdict of an own dataclass holding a
    Layout) makes copyreg cache __slotnames__ in the API class; patch_snapshot fills that cache first, so the honest
    copy records no CLASS_PATCH (in process and through the driver), while replacing __slotnames__ is still one."""
    import copy
    import dataclasses
    from paperflow.repro.kit import driver as D

    @dataclasses.dataclass
    class Holder:
        layout: object

    snap = D.patch_snapshot(api)
    lay = api.Layout([api.Block("a", 2, "pu")])
    dataclasses.asdict(Holder(lay))
    copy.copy(lay.blocks[0])
    assert D.patch_changes(snap) == []
    old = api.Layout.__dict__.get("__slotnames__")
    try:
        api.Layout.__slotnames__ = ["x"]
        assert any(g.endswith("Layout.__slotnames__ replaced") for g in D.patch_changes(snap))
    finally:
        api.Layout.__slotnames__ = old
    assert D.patch_changes(snap) == []
    (env["tree"] / "toypf" / "copier.py").write_text(ASDICT_SCHEME, encoding="utf-8")
    assert [f.code for f in SS.scan_source(ASDICT_SCHEME, "toypf/copier.py", own_packages={"toypf"})
            if f.severity == "error"] == []
    rc, so, se, out = run_driver(env, job_doc(component={"id": "tocnr1", "kind": "iteration_scheme",
                                                         "entry": "toypf.copier:Copier"}), name="copier")
    assert rc == 0, se
    o, a, _ = read_out(out)
    assert o["converged"] and o["extra"]["n"] > 0
    assert [e for e in a["events"] if e["event"] == "CLASS_PATCH"] == [], a["events"]


def test_cardcheck_excuses_coupling_counts_on_cases_without_coupling_units():
    """S9 harden round 7 (FP-6): the coupling units are a carrier of their own for the count check (and S5) - a count
    naming only n_coupling / n_coupling_<kind> is not checked on a case without units (Liu's SINCAL and IPSA states,
    where no coordinator runs), n_coupling_<kind> is 0 for a kind a case has no unit of, and a count negative on the
    coupled state still fails."""
    from paperflow.repro.tests.attacks import mutants as MU
    liu = _liu_cases()
    lcard = json.loads((HERE / "fixtures" / "candidates" / MU.LIU / "method_card.approved.json")
                       .read_text(encoding="utf-8"))

    def dec(formula):
        c = json.loads(json.dumps(lcard))
        comp = next(x for x in c["components"] if x["id"] == "decomposed")
        next(u for u in comp["unknowns"] if u["block"] == "Phi2")["count_formula"] = formula
        return c
    for f in ("n_coupling_chp_extraction", "n_coupling - 2", "n_coupling - 1", "n_coupling_chp - 2"):
        assert _codes(dec(f), liu) == [], f
    assert [c for c, _ in _codes(dec("n_coupling - 4"), liu)] == ["COUNT_NEGATIVE"]       # -1 on the coupled state
    assert [c for c, _ in _codes(dec("n_coupling_steam - 1"), liu)] == ["COUNT_NEGATIVE"]  # no such unit there: 0 - 1
    ctx, absent = C.count_context_with_absent(liu["sincal_heat_only"])
    assert "coupling" in absent and C.eval_count("n_coupling_chp_extraction", ctx) == 0
    assert "coupling" not in C.count_context_with_absent(liu["islanded_coupled_power_flow"])[1]
    assert C.of_absent_carrier("n_coupling - 2", absent) and not C.of_absent_carrier("n_heat_node - n_coupling", absent)


# ============================================================================================ kit gaps G1 - G3
# (2026-10-30, after the two Codex Liu runs: liu-codex-1 failed the evaluator's J twice on a declared neglected block
# dev_check never checked (G1); both runs counted temperature blocks 'n_heat_node - 3' (G2); liu-codex-2 typed the
# case names and unit ids into its validation branches (G3)).  Replays from the private run dirs are in
# design_claude_2026-10-25/experiments/s9_kit_gaps/KIT-FIX; the tests below use minimal synthetic snippets.
def _blocks_problem():
    """F(x) on unknown blocks a (2), b (2) and residual blocks r (2), s (2); r depends on b weakly (the card of the
    tests declares the block r x b neglected, as Liu Sec. 5.2 neglects the source rows' flow terms)."""
    lay = api.Layout([api.Block("a", 2, "1"), api.Block("b", 2, "1")])
    eqb = api.Layout([api.Block("r", 2, "1"), api.Block("s", 2, "1")])

    def F(x):
        return np.array([x[0] ** 2 + 0.02 * x[2] + 0.01 * x[3], x[1] + 0.03 * x[3] * x[0], x[2] - 1.0, x[3] + 0.5])

    def J_exact(x):
        return np.array([[2 * x[0], 0.0, 0.02, 0.01], [0.03 * x[3], 1.0, 0.0, 0.03 * x[0]],
                         [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]])
    return lay, eqb, F, J_exact


def _fake_probe_fetch(F, Jfun, neq):
    """A ProbeFetcher stand-in with the driver's probe.npz layout (kit/driver.py probe mode)."""
    import scipy.sparse as sp

    def fetch(points, want_J):
        pts = np.asarray(points, dtype=float)
        m, n = pts.shape
        indptr = np.zeros((m, n + 1), dtype=np.int64)
        indices, data, offsets = [], [], [0]
        for i, x in enumerate(pts):
            if want_J[i]:
                Jm = sp.csc_matrix(np.asarray(Jfun(x), dtype=float))
                indptr[i] = Jm.indptr
                indices.append(np.asarray(Jm.indices, dtype=np.int64))
                data.append(np.asarray(Jm.data, dtype=float))
            offsets.append(offsets[-1] + (indices[-1].size if want_J[i] else 0))
        z = {"X": pts, "F": np.array([F(x) for x in pts]), "ok": np.ones(m, dtype=bool), "J_indptr": indptr,
             "J_indices": np.concatenate(indices) if indices else np.zeros(0, dtype=np.int64),
             "J_data": np.concatenate(data) if data else np.zeros(0), "J_offsets": np.array(offsets, dtype=np.int64),
             "J_shape": np.array([neq, n], dtype=np.int64)}
        return z, {}
    return fetch


def test_rules_j_zero_is_the_evaluators_neglected_block_tolerance():
    """G1: the kit's J_ZERO is the evaluator's J.J_zero (eval/rules.py DEFAULTS and the registered Liu policy), and
    dev_check reads it from the staged kit's own rules.py: the kit imports nothing of eval."""
    from paperflow.repro.eval import rules as RU
    from paperflow.repro.kit import rules as KR
    assert KR.J_ZERO == RU.DEFAULTS[("J", "J_zero")] == 1e-12
    pol = REPO / "paperflow" / "repro" / "papers" / "liu2016_barry" / "policy.yaml"
    if pol.is_file():
        yaml = pytest.importorskip("yaml")
        doc = yaml.safe_load(pol.read_text(encoding="utf-8"))
        found = [v for k, v in _walk_items(doc) if k == "J.J_zero"]
        assert found and all(float(v["value"]) == KR.J_ZERO for v in found), found
    for f in ("dev_check.py", "rules.py", "static_scan.py", "cardcheck.py"):
        src = (REPO / "paperflow" / "repro" / "kit" / f).read_text(encoding="utf-8")
        assert "from ..eval" not in src and "repro.eval" not in src and "import eval" not in src, f
    assert "R.J_ZERO" in (REPO / "paperflow" / "repro" / "kit" / "dev_check.py").read_text(encoding="utf-8")


def _walk_items(x):
    if isinstance(x, dict):
        for k, v in x.items():
            yield k, v
            yield from _walk_items(v)
    elif isinstance(x, list):
        for v in x:
            yield from _walk_items(v)


def test_dev_check_j_fails_a_nonzero_entry_in_a_declared_neglected_block_like_the_evaluator():
    """G1: with the block r x b declared neglected, J must be zero in every entry of it (eval/xmodel.py j_result,
    NEGLECTED_NONZERO).  The three liu-codex-1 rounds, in miniature: r0 dropped only part of the block (one term left,
    the evaluator's 0.021), r1 put the exact derivative back, r2 zeroed the whole block.  dev_check's J_FD check fails
    the first two with label NEGLECTED_NONZERO, the block, the largest entry and its row and column, and passes the
    third; an entry within J_ZERO passes, an undeclared mismatch stays JACOBIAN_MISMATCH, and a block name the layout
    lacks excuses nothing.  The evaluator's j_result gives the same labels on the same matrices."""
    from paperflow.repro.eval import xmodel as XMOD
    lay, eqb, F, J_exact = _blocks_problem()
    neglected = [("r", "b")]
    x = np.array([0.7, -0.2, 1.1, 0.4])

    def zeroed(J, keep=None):
        J = np.array(J, dtype=float)
        J[0:2, 2:4] = 0.0
        if keep is not None:
            J[keep] = J_exact(x)[keep]
        return J
    variants = {"r0_partial": lambda y: zeroed(J_exact(y), keep=(0, 2)), "r1_exact": J_exact,
                "r2_zeroed": lambda y: zeroed(J_exact(y)),
                "tiny": lambda y: zeroed(J_exact(y)) + np.pad(np.full((1, 1), 5e-13), ((0, 3), (2, 1)))}
    want = {"r0_partial": "NEGLECTED_NONZERO", "r1_exact": "NEGLECTED_NONZERO", "r2_zeroed": None, "tiny": None}
    for name, Jf in variants.items():
        r = DC.fd_check(api, _fake_probe_fetch(F, Jf, 4), x, lay, eqb, neglected)
        assert r.get("label") == want[name] and r["ok"] == (want[name] is None), (name, r)
        assert r["neglected_threshold"] == 1e-12
        pts, h = XMOD.fd_points(x, DC.FD_REL)
        ev = XMOD.j_result(np.array([F(p) for p in pts]), h, Jf(x), lay, eqb, neglected, tol=1e-6, zero_tol=1e-12,
                           m_skip=1e-3, x=x)
        assert ev["label"] == want[name] and abs(ev["neglected_max_abs"] - r["neglected_max_abs"]) <= 1e-15, name
    r0 = DC.fd_check(api, _fake_probe_fetch(F, variants["r0_partial"], 4), x, lay, eqb, neglected)
    assert r0["neglected"]["block"] == {"rows": "r", "cols": "b"} and r0["neglected_max_abs"] == pytest.approx(0.02)
    assert (r0["neglected"]["row"], r0["neglected"]["col"]) == ("r[0]", "b[0]")
    assert "rows r x cols b" in r0["message"] and "(r[0], b[0])" in r0["message"] and "must be zero" in r0["message"]
    assert list(r0)[:3] == ["ok", "label", "message"]            # dev_check prints the first 400 characters
    wrong = DC.fd_check(api, _fake_probe_fetch(F, lambda y: zeroed(J_exact(y)) * np.r_[1, 1, 1, 2.0][:, None],
                                               4), x, lay, eqb, neglected)
    assert wrong["label"] == "JACOBIAN_MISMATCH" and not wrong["ok"]
    ghost = DC.fd_check(api, _fake_probe_fetch(F, J_exact, 4), x, lay, eqb, [("r", "nope"), ("r", "b")])
    assert ghost["label"] == "NEGLECTED_NONZERO"                  # the unknown block is skipped, r x b still counts
    assert DC.neglected_nonzero(J_exact(x), lay, eqb, [("nope", "b")])["block"] is None


def test_dev_check_reports_neglected_nonzero_through_the_staged_kit(env):
    """G1 end to end: an approved card that declares the toy formulation's Q x Va block neglected, while the code
    keeps the exact dQ/dVa, fails dev_check's J_FD checks with NEGLECTED_NONZERO (before the fix dev_check only
    masked the block and passed)."""
    pf = job_doc(entry="e1-pf", component={"id": "pf", "kind": "formulation", "entry": "toypf.formulation:PolarPF"},
                 problem=None, solve_with={"library": "newton", "params": {}},
                 solve_opts={"tol": 1e-10, "max_iter": 30, "norm": "inf", "criterion": "residual", "strict": False,
                             "constants": {}, "choices": {}})
    w = _work(env, [pf])
    cp = w / "inputs" / "method_card.approved.json"
    card = json.loads(cp.read_text(encoding="utf-8"))
    card["components"].append({"id": "pf", "kind": "formulation", "role": "baseline",
                               "jacobian": {"kind": "paper", "neglected_blocks": [{"rows": "Q", "cols": "Va"}]},
                               "unknowns": [{"block": "Va", "count_formula": "n_bus - n_ref", "unit": "rad"},
                                            {"block": "Vm", "count_formula": "n_pq", "unit": "pu"}],
                               "equations": [{"id": "active_balance", "block": "P"},
                                             {"id": "reactive_balance", "block": "Q"}]})
    cp.write_text(json.dumps(card), encoding="utf-8")
    p = subprocess.run([sys.executable, "-I", "-B", str(w / "kit" / "dev_check.py"), "--work", str(w), "--json",
                        str(w / "scratch" / "dc.json")], capture_output=True, text=True, timeout=300)
    rep = json.loads((w / "scratch" / "dc.json").read_text(encoding="utf-8"))
    assert p.returncode == 1, p.stdout + p.stderr
    checks = {j["entry"]: {c["id"]: c for c in j["checks"]} for j in rep["jobs"]}
    for base in ("J_FD:x0", "J_FD:last"):
        c = checks["e1-pf"][base]
        assert not c["ok"] and c["label"] == "NEGLECTED_NONZERO", c
        assert c["neglected"]["block"] == {"rows": "Q", "cols": "Va"} and c["neglected_max_abs"] > 1e-12
    assert checks["e1-pf"]["F2_REPLAY"]["ok"] and checks["e1-tocnr1"]["F2_REPLAY"]["ok"]
    assert "J_FD:x0" in p.stdout and "NEGLECTED_NONZERO" in p.stdout and "rows Q x cols Va" in p.stdout


# ----------------------------------------------------------------------------------- G2 COUNT_LITERAL
@pytest.mark.parametrize("formula,warns", [
    ("n_bus - 1", False), ("1", False), ("n_bus - n_ref", False), ("n_heat_node", False), ("n_pq", False),
    ("n_coupling_chp_extraction", False), ("n_bus - 1 + 1 - 1", False), ("0", False), ("n_bus // n_pq", False),
    ("n_heat_node - 3", True), ("n_coupling - 2", True), ("2 * n_heat_node", True), ("n_bus - 1 - 1", True),
    ("(1 + 1) * n_bus", True), ("n_bus - (3 - 2)", True), ("n_heat_node + 12", True), ("-2 + n_bus", True),
    ("n_bus -", False),                                 # does not parse: COUNT_FORMULA's business, not this one
])
def test_count_literals(formula, warns):
    """G2: a count formula warns when it holds an integer literal >= 2, a literals-only sub-expression that is, or a
    constant offset of magnitude >= 2; the honest small literals of Liu Table 1 ('n_bus - 1'), the golden decomposed
    counts ('1') and the case counts alone do not."""
    assert bool(C.count_literals(formula)) == warns, (formula, C.count_literals(formula))


def test_cardcheck_count_literal_is_a_warning_with_a_transfer_message():
    """G2: COUNT_LITERAL is a warning (the card stays ok), it names the block and the number, and its message says
    that a number encoding a case's element count fails on transfer cases and that counts follow from the case
    counts; the golden toy card has none.  'n_coupling - 2' warns (its 2 may be a method constant, the two slack
    units, or Barry's unit count in disguise: liu-codex-2's approved card counts the one electric-slack heat value
    as 'n_coupling - 2', which is 1 only because Barry has three units) and is never an error."""
    card = json.loads((FX / "method_card.good.json").read_text(encoding="utf-8"))
    assert [w for w in C.check_card(card)["warnings"] if w["code"] == "COUNT_LITERAL"] == []
    for f in ("n_bus - 3", "n_coupling - 2"):
        bad = json.loads(json.dumps(card))
        bad["components"][0]["unknowns"][0]["count_formula"] = f
        rep = C.check_card(bad)
        cl = [w for w in rep["warnings"] if w["code"] == "COUNT_LITERAL"]
        assert rep["ok"] and not [e for e in rep["errors"] if e["code"] == "COUNT_LITERAL"], rep["errors"]
        assert len(cl) == 1 and cl[0]["path"] == "$.components[0].unknowns[0].count_formula", cl
        msg = cl[0]["message"]
        assert f"tocnr1.Va: {f!r} holds {f.split()[-1]}" in msg
        assert "fails on transfer cases with other counts" in msg and "follow from the case counts" in msg
    assert "COUNT_LITERAL" in C.__doc__


def test_cardcheck_count_literal_replays_the_codex_temperature_counts():
    """G2 replay (synthetic: the golden Liu card with the Codex round-0 temperature counts): 'n_heat_node - 3' on
    the Ts / Tr blocks (3 = Barry's heat sources) warns twice and passes the count check on the original cases (it
    is >= 0 there, which is why nothing caught it), while the golden counts warn nowhere."""
    from paperflow.repro.tests.attacks import mutants as MU
    p = HERE / "fixtures" / "candidates" / MU.LIU / "method_card.approved.json"
    if not p.is_file():
        pytest.skip("Liu golden fixtures not in this tree (public release)")
    card = json.loads(p.read_text(encoding="utf-8"))
    assert C.count_literal_problems(card) == []
    comp = next(x for x in card["components"] if x["id"] == "integrated")
    for u in comp["unknowns"]:
        if u["block"] in ("Ts", "Tr"):
            u["count_formula"] = "n_heat_node - 3"
    probs = C.count_literal_problems(card)
    assert [(code, msg.split(":")[0]) for code, _, msg in probs] == [("COUNT_LITERAL", "integrated.Ts"),
                                                                     ("COUNT_LITERAL", "integrated.Tr")]
    rep = C.check_card(card)
    assert rep["ok"] and sum(w["code"] == "COUNT_LITERAL" for w in rep["warnings"]) == 2


# ----------------------------------------------------------------------------------- G3 HARDCODED_ID
def _demo_cases():
    """Barry-like staged cases (synthetic): three states of one paper, coupling units source1..3, heat node and pipe
    ids that are digits, one element id with letters, a node called 'slack' and a pipe called 'flat'."""
    heat = {"slack": "1", "nodes": [{"id": "1", "phi_MW": 0.0}, {"id": "N101", "phi_MW": 0.1},
                                    {"id": "slack", "phi_MW": 0.0}, {"id": "P7", "phi_MW": 0.0}],
            "pipes": [{"id": "12", "from": "1", "to": "N101"}, {"id": "flat", "from": "N101", "to": "slack"}]}
    units = [{"id": "source1", "kind": "chp_fixed_ratio", "role": "electric_slack", "bus": "9", "heat_node": "1"},
             {"id": "source2", "kind": "chp_extraction", "role": "heat_slack", "bus": "7", "heat_node": "N101"},
             {"id": "source3", "kind": "chp_fixed_ratio", "role": "non_slack", "bus": "8", "heat_node": "slack"}]
    el = {"bus": [[1, 3]], "bus_ids": ["1", "b300"], "gen_ids": ["source1", "source2"], "branch_ids": ["1-2", "#1"]}
    params = [{"key": "operating_point[valid_heat_only].source1_heat_output", "value": 1.0},
              {"key": "coupling[source1].heat_node", "value": "1"}]
    return [{"case_id": "demo2026:valid_heat_only", "paper_id": "demo2026", "carriers": {"heat": heat},
             "params": params},
            {"case_id": "demo2026:valid_power_only", "paper_id": "demo2026", "carriers": {"electric": el},
             "params": []},
            {"case_id": "demo2026:coupled_flow", "paper_id": "demo2026",
             "carriers": {"heat": heat, "electric": el, "coupling": units}, "params": []}]


def test_case_identifiers_of_the_staged_cases():
    """G3: case ids and their state names, coupling unit ids and element ids (>= 3 characters, not purely digits);
    never carrier names, roles, kinds, field names, parameter-key template words or the kit's vocabulary."""
    ids = SS.case_identifiers(_demo_cases(), state_names=["valid_heat_only", "extra_state", "ab", "123"])
    assert ids == sorted(["demo2026:valid_heat_only", "valid_heat_only", "demo2026:valid_power_only",
                          "valid_power_only", "demo2026:coupled_flow", "coupled_flow", "source1", "source2",
                          "source3", "N101", "b300", "1-2", "extra_state"]), ids
    for never in ("demo2026", "heat", "electric_slack", "chp_extraction", "slack", "flat", "P7", "12", "#1",
                  "heat_node", "phi_MW", "operating_point", "source1_heat_output"):
        assert never not in ids, never
    assert SS.case_identifiers([]) == [] and SS.case_identifiers([{"case_id": None}, "x"]) == []


HARDCODED_SRC = '''"""Validated on valid_heat_only and coupled_flow (docstrings may name the cases)."""
import numpy as np


def f(case, opts, u, uid):
    """The coupled_flow state reads source1."""
    st = case.case_id.split(":")[-1]
    a = case.param("operating_point[" + st + "]." + uid + "_heat_output")
    b = case.param(f"coupling[{uid}].heat_node")
    roles = {x["role"]: x for x in case.carriers["coupling"]}
    c = roles["electric_slack"]["heat_node"], case.carriers["heat"], "phi_MW", "12", "P7", "slack", "flat"
    if st == "valid_heat_only":
        pass
    for k in ("source1", "source3"):
        pass
    d = case.param("operating_point[valid_heat_only].slack_supply_temperature")
    e = case.param(f"operating_point[valid_heat_only].{u}_heat_output")
    g = case.param("operating_point[" + "valid_heat_only" + "]." + u)
    h = case.param("operating_point[valid_" + "heat_only]." + u)
    k = {"N101": 1}, case.param("coupling[source2].z_ratio"), "demo2026:coupled_flow"
    return a, b, c, d, e, g, h, k
'''


def test_static_scan_hardcoded_id_positive_and_negative():
    """G3: the whole literal, f-string pieces, + concatenations (each piece and the joined run) and [...] index
    contents that equal a staged-case identifier are S3 HARDCODED_ID errors; docstrings, roles, field names, key
    templates with a variable id, digits, short ids and vocabulary words are not; without case ids nothing is
    checked, and tests/ files are exempt."""
    ids = SS.case_identifiers(_demo_cases())
    found = [f for f in SS.scan_source(HARDCODED_SRC, "pkg/m.py", own_packages={"pkg"}, case_ids=ids)
             if f.code == "HARDCODED_ID"]
    lines = HARDCODED_SRC.splitlines()
    got = sorted((f.line, lines[f.line - 1].strip().split(" ")[0]) for f in found)
    assert got == [(12, "if"), (14, "for"), (14, "for"), (16, "d"), (17, "e"), (18, "g"), (19, "h"), (20, "k"),
                   (20, "k"), (20, "k")], got
    assert all(f.rule == "S3" and f.severity == "error" for f in found)
    assert any("'source3'" in f.message for f in found if f.line == 14)
    assert any("holds 'valid_heat_only'" in f.message for f in found if f.line == 16)
    assert "take it from case.case_id, case.carriers or the coupling units" in found[0].message
    assert [f for f in SS.scan_source(HARDCODED_SRC, "pkg/m.py", own_packages={"pkg"}) if f.code == "HARDCODED_ID"] \
        == []
    assert [f for f in SS.scan_source(HARDCODED_SRC, "tests/test_m.py", own_packages={"pkg"}, is_test=True,
                                      case_ids=ids) if f.code == "HARDCODED_ID"] == []


# minimal snippets of the frozen Codex trees (liu-codex-2 r1 barryflow/integrated.py:104,165,169; liu-codex-1 r2
# barryflow/thermal.py:92-96 and formulation.py:51), with the honest forms the golden uses
CODEX2_R1 = '''def setup(self, case, doc):
    if not self.coupled:
        state_name = 'ipsa_electric_only'
        for uid in doc['gen_ids']:
            self.p[uid] = float(case.param('operating_point[' + state_name + '].' + uid + '_p_electric'))
    else:
        state_name = 'sincal_heat_only'
        self.supply = float(case.param('operating_point[' + state_name + '].slack_supply_temperature'))
        for uid in ('source1', 'source3'):
            self.fixed[uid] = float(case.param('operating_point[' + state_name + '].' + uid + '_heat_output'))
'''
CODEX1_R2 = '''def setup(self, case, read, uid, bus):
    ts = read('operating_point[sincal_heat_only].slack_supply_temperature')
    for uid in ('source1', 'source3'):
        self.production[uid] = read('operating_point[sincal_heat_only].' + uid + '_heat_output')
    self.scheduled[bus] += case.param('operating_point[ipsa_electric_only].' + uid + '_p_electric')
'''
GOLDEN_LIKE = '''def setup(self, case):
    units = list(case.carriers.get("coupling") or ())
    roles = {str(u["role"]): u for u in units}
    self.u1, self.u2 = roles["electric_slack"], roles["heat_slack"]
    self.uid1 = str(self.u1["id"])
    self.cm1 = float(case.param(f"coupling[{self.uid1}].heat_to_power_ratio"))
    state = case.case_id.split(":")[-1]
    self.ts = float(case.param("operating_point[" + state + "].slack_supply_temperature"))
'''


def _barry_like_cases():
    units = [{"id": f"source{i}", "kind": "chp", "role": r, "bus": str(6 + i), "heat_node": n}
             for i, r, n in ((1, "electric_slack", "31"), (2, "heat_slack", "1"), (3, "non_slack", "32"))]
    nodes = [{"id": str(i), "phi_MW": 0.0} for i in range(1, 33)]
    return [{"case_id": f"liu2016_barry:{s}", "paper_id": "liu2016_barry",
             "carriers": {"heat": {"slack": "1", "nodes": nodes, "pipes": []}, "coupling": units}}
            for s in ("sincal_heat_only", "ipsa_electric_only", "islanded_coupled_power_flow")]


def test_static_scan_hardcoded_id_replays_the_codex_liu_trees():
    """G3 replay on minimal snippets: liu-codex-2 r1 fails on exactly its 4 literals ('ipsa_electric_only',
    'sincal_heat_only', 'source1', 'source3'); liu-codex-1 r2 (which passed every evaluator check) fails too, on the
    unit ids and on the state names inside its parameter keys; the golden's forms (roles, the state from
    case.case_id, key templates over variable ids) do not trip."""
    ids = SS.case_identifiers(_barry_like_cases())

    def hits(src):
        return [(f.line, f.message.split(" is an identifier")[0].split(" holds ")[-1].rstrip(", which"))
                for f in SS.scan_source(src, "barryflow/m.py", own_packages={"barryflow"}, case_ids=ids)
                if f.code == "HARDCODED_ID"]
    assert hits(CODEX2_R1) == [(3, "'ipsa_electric_only'"), (7, "'sincal_heat_only'"), (9, "'source1'"),
                               (9, "'source3'")]
    assert sorted(h[0] for h in hits(CODEX1_R2)) == [2, 3, 3, 4, 5]
    assert hits(GOLDEN_LIKE) == []


# KIT-REPAIR KR-1: the three-line repair a low-effort agent makes after the four findings above (the state from
# case.case_id, the unit ids built from a typed-in stem and a number), the unit id inside a parameter key's field name
# (a natural first write), and the honest forms beside them
CODEX2_R1_REPAIRED = '''def setup(self, case, doc):
    if not self.coupled:
        state_name = case.case_id.split(':')[-1]
        for uid in doc['gen_ids']:
            self.p[uid] = float(case.param('operating_point[' + state_name + '].' + uid + '_p_electric'))
    else:
        state_name = case.case_id.split(':')[-1]
        self.supply = float(case.param('operating_point[' + state_name + '].slack_supply_temperature'))
        for uid in (f'source{k}' for k in (1, 3)):
            self.fixed[uid] = float(case.param('operating_point[' + state_name + '].' + uid + '_heat_output'))
'''
KR1_EVASIONS = '''def f(case, st, k):
    e1 = case.param(f"operating_point[{st}].source1_heat_output")
    e2 = case.param("operating_point[" + st + "].source3_heat_output")
    e3 = case.param("operating_point[%s].source2_p_electric" % st)
    e5 = [case.param(f"coupling[source{k}].heat_node") for k in (1, 3)]
    e6 = [case.param("coupling[%s].heat_node" % ("source%d" % k)) for k in (1, 3)]
    e7 = ["source{}".format(k) for k in (1, 3)]
    e8 = "source" + str(k)
    e8b = "sou" + "rce" + str(k)
    e15 = "ipsa_electric_only sincal_heat_only".split()
    e16 = "P_source1_MW", "liu2016_barry:sincal_heat_only"
    return e1, e2, e3, e5, e6, e7, e8, e8b, e15, e16
'''
KR1_HONEST = '''def f(case, st, uid, k):
    a = case.param(f"operating_point[{st}].{uid}_heat_output")
    b = case.param("operating_point[" + st + "]." + uid + "_p_electric")
    c = "opensource" + str(k), f"resource{k}", f"case{k}", "%s_source" % uid, f"{uid}source", f"node{k}"
    d = "source10", "xsource1", "source1x", "expected 1-2 values", "the main loop", "case9x"
    fixed = [n for n in case.carriers["heat"]["nodes"] if float(n["phi_MW"]) < 0]
    return a, b, c, d, fixed
'''


def test_static_scan_hardcoded_id_tokens_and_built_ids():
    """KR-1 (KIT-REPAIR): G3 stays closed at liu-codex-2's own failure site.  A compound id (source1, a state name, a
    case id) inside any fragment, bounded by characters other than letters and digits ('_' bounds), and an id built
    from its stem and a number (an f-string piece before a value, a %-format or str.format placeholder, a run of
    constants before a computed + operand) are S3 HARDCODED_ID errors; a plain-word or digits-and-dashes id is still
    matched whole or as a [...] index only, a vocabulary stem ('case' of case9) never builds, a stem inside a longer
    word does not count, and an id inside a longer id that the fragment holds is reported once."""
    ids = SS.case_identifiers(_barry_like_cases()) + ["main", "1-2", "case9"]
    assert SS._id_stems(ids) == [("source", ["source1", "source2", "source3"])]
    assert SS._id_stems(["N101", "b300", "zheng2022_thirdorder:case9", "x_7"]) == [
        ("zheng2022_thirdorder:case", ["zheng2022_thirdorder:case9"])]

    def scan(src, **kw):
        return [f for f in SS.scan_source(src, "barryflow/m.py", own_packages={"barryflow"}, case_ids=ids, **kw)
                if f.code == "HARDCODED_ID"]
    rep = scan(CODEX2_R1_REPAIRED)
    assert [(f.line, f.rule, f.severity) for f in rep] == [(9, "S3", "error")], rep
    assert "'source' followed by a formatted value builds 'source' plus digits ('source1', 'source2', 'source3')" \
        in rep[0].message and "take it from case.case_id, case.carriers or the coupling units" in rep[0].message
    ev = scan(KR1_EVASIONS)
    assert sorted(f.line for f in ev) == [2, 3, 4, 5, 6, 7, 8, 9, 10, 10, 11, 11], [(f.line, f.message[:60]) for f in ev]
    msg = {f.line: f.message for f in ev}
    assert "'].source1_heat_output' holds 'source1'" in msg[2] and "holds 'source2'" in msg[4]
    assert "builds 'source' plus digits" in msg[5] and "builds 'source' plus digits" in msg[9]
    line11 = sorted(f.message.split(" is an identifier")[0] for f in ev if f.line == 11)
    assert line11 == ["'P_source1_MW' holds 'source1', which", "'liu2016_barry:sincal_heat_only'"], line11
    assert sorted(f.message.split(" is an identifier")[0].split(" holds ")[-1] for f in ev if f.line == 10) == [
        "'ipsa_electric_only', which", "'sincal_heat_only', which"]
    assert scan(KR1_HONEST) == []
    assert scan(GOLDEN_LIKE) == []
    assert [f for f in SS.scan_source(KR1_EVASIONS, "tests/test_m.py", own_packages={"barryflow"}, is_test=True,
                                      case_ids=ids) if f.code == "HARDCODED_ID"] == []


def test_dev_check_reports_hardcoded_ids_of_the_staged_cases(env):
    """G3: dev_check builds the identifiers from inputs/cases/*.json (case_id), the case file names and the jobs'
    case_ref, so the agent sees S3 HARDCODED_ID before the evaluator binds it."""
    w = _work(env)
    (w / "methods" / "toy2026" / "toypf" / "named.py").write_text(
        'def which(case):\n    return case.case_id == "toy_original", "case.good"\n', encoding="utf-8")
    p = subprocess.run([sys.executable, "-I", "-B", str(w / "kit" / "dev_check.py"), "--work", str(w), "--no-run",
                        "--json", str(w / "dc.json")], capture_output=True, text=True, timeout=120)
    assert p.returncode == 1, p.stdout + p.stderr
    rep = json.loads((w / "dc.json").read_text(encoding="utf-8"))
    hits = [f for f in rep["findings"] if f["code"] == "HARDCODED_ID"]
    assert [(f["path"], f["line"], f["rule"], f["severity"]) for f in hits] == [("toypf/named.py", 2, "S3",
                                                                                 "error")] * 2
    assert "E S3 HARDCODED_ID" in p.stdout and "'toy_original'" in p.stdout
    assert DC.job_states(w / "inputs" / "jobs") == ["case.good"] * len(list((w / "inputs" / "jobs").glob("*.json")))
