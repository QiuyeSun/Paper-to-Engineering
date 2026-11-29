"""WP5: stored job results for the trusted-only re-judge, the trusted-root staging of a job, the pin check before an
evaluation, and the mechanical IES134 labels.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "fixtures" / "eval"))

import evalkit as K  # noqa: E402

from paperflow.repro import api  # noqa: E402
from paperflow.repro.eval import evaluate as E  # noqa: E402
from paperflow.repro.eval import execute as EX  # noqa: E402
from paperflow.repro.eval.pack import TrustedPack  # noqa: E402


def _store(tmp_path, spec, outputs: dict, rc=0):
    ev = tmp_path / "ev"
    out = ev / "jobs" / spec.name
    out.mkdir(parents=True)
    shas = {}
    for fn, data in outputs.items():
        (out / fn).write_bytes(data)
        shas[fn] = hashlib.sha256(data).hexdigest()
    rec = {"name": spec.name, "inputs": spec.input_sha(), "rc": rc, "outputs": shas, "integrity": [],
           "isolation": "bwrap", "interpreter": {}, "wall_s": 0.1}
    (ev / "jobs.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
    return ev


def _outcome():
    return json.dumps({"schema": "ai4r-s9-outcome/1", "job_id": "j", "entry": "e1", "component_id": "c",
                       "mode": "probe", "status": "ok", "converged": None, "iterations": None, "stop_reason": None,
                       "extra": {}, "error": None, "state": None, "accessed_params": [], "x_out": None,
                       "interpreter": {"python": "3", "numpy": "1", "scipy": "1", "platform": "p"},
                       "stdout_tail": "", "notes": [], "wall_s": 0.0}).encode()


def test_stored_executor_verifies_inputs_and_relaxes_only_probe_points(tmp_path):
    job = json.loads((K.FX / "schema" / "job.good.json").read_text(encoding="utf-8"))
    pts = api.npz_bytes({"X": np.zeros((1, 3)), "want_J": np.ones(1, bool)})
    spec = EX.JobSpec("e1.probe1", job, b"{}", probe=pts)
    ev = _store(tmp_path, spec, {"outcome.json": _outcome()})
    st = EX.StoredExecutor(ev)
    r = st.run(spec)
    assert r.outcome is not None and not r.integrity and st.stored_isolation == "bwrap"
    other = api.npz_bytes({"X": np.full((1, 3), 1e-17), "want_J": np.ones(1, bool)})
    assert st.run(EX.JobSpec("e1.probe1", job, b"{}", probe=other)).outcome is not None
    with pytest.raises(EX.StoredJobMissing):
        EX.StoredExecutor(ev, relax_probe_points=False).run(EX.JobSpec("e1.probe1", job, b"{}", probe=other))
    with pytest.raises(EX.StoredJobMissing):
        st.run(EX.JobSpec("e1.probe1", dict(job, x0_rule="case"), b"{}", probe=pts))
    with pytest.raises(EX.StoredJobMissing):
        st.run(EX.JobSpec("e2", job, b"{}"))
    (ev / "jobs" / "e1.probe1" / "extra.txt").write_text("x", encoding="utf-8")
    assert any("unannounced" in m for m in st.run(spec).integrity)


def test_stage_trusted_root_copies_only_code(tmp_path):
    repo = tmp_path / "repo"
    for rel in ("pkg/__init__.py", "pkg/a.py", "pkg/data.json", "pkg/tests/test_a.py", "pkg/benchmarks/x.json",
                "pkg/notes.md", "other/b.py"):
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text("x = 1\n", encoding="utf-8")
    m = EX.stage_trusted_root(tmp_path / "root", repo, packages=("pkg",))
    assert sorted(m) == ["pkg/__init__.py", "pkg/a.py", "pkg/data.json"]
    with pytest.raises(FileExistsError):
        EX.stage_trusted_root(tmp_path / "root", repo, packages=("pkg",))


def test_pins_are_checked_before_anything_runs(tmp_path):
    w = K.stage(tmp_path)
    inp = K.inputs(w)
    act = E.check_pins(inp)
    assert set(act) == {"policy_sha256", "card_sha256", "ledger_sha256", "kit_sha256", "evaluator_sha256", "cases"}
    for bad in ({"policy_sha256": "0" * 64}, {"cases": {"case.good.json": "0" * 64}},
                {"files": {"paperflow/repro/eval/verdict.py": "0" * 64}}):
        with pytest.raises(E.IntegrityError):
            E.check_pins(K.inputs(w, pins=bad))
    E.check_pins(K.inputs(w, pins=dict(act)))
    (w["kit"] / "rules.py").write_text("# tampered\n", encoding="utf-8")
    with pytest.raises(E.IntegrityError):
        E.check_pins(inp)


def _an(kind, iterations, target="ies134"):
    return SimpleNamespace(job={"component": {"kind": kind}}, entry={"target": target},
                           outcome={"iterations": iterations})


def test_ies134_mechanical_labels():
    pol = {"ies134": {"applicable": True, "rules": [{"id": "one_way", "when": "outer passes equal 1",
                                                     "label": "DEGENERATE"},
                                                    {"id": "no_comp", "when": "precondition absent: compressor",
                                                     "label": "METHOD_NOT_APPLICABLE"}]}}
    pack = TrustedPack("x")
    assert E.ies134_labels(pol, {"a": _an("coordinator", 1)}, pack) == ["DEGENERATE"]
    assert E.ies134_labels(pol, {"a": _an("coordinator", 4)}, pack) == []
    assert E.ies134_labels(pol, {"a": _an("formulation", 1)}, pack) == []
    pack2 = TrustedPack("x", ies134_rule=lambda rule, ctx: rule["id"] == "no_comp")
    assert E.ies134_labels(pol, {"a": _an("coordinator", 4)}, pack2) == ["METHOD_NOT_APPLICABLE"]
    assert E.ies134_labels({"ies134": {"applicable": False}}, {}, pack) == ["METHOD_NOT_APPLICABLE"]


def test_missing_data_and_sweeps_plan_the_matrix():
    pol = json.loads((K.TOY / "policy_scheme.json").read_text(encoding="utf-8"))
    led = json.loads((K.FX / "schema" / "ledger.good.json").read_text(encoding="utf-8"))
    assert E.missing_data_entries(pol, led, {"case.good.json": b"{}"}) == {}
    led["entries"][4]["affects"] = ["e1-cnrm", "T"]
    got = E.missing_data_entries(pol, led, {})
    assert got["toy_state"] == ["case case.good.json not provided"] and got["e1-cnrm"][0].startswith("L005")
    e = dict(pol["matrix"][0], sweep={"axis": "x0_scale", "values": [0.5, 1.5]})
    subs = E.expand_sweeps([e, pol["matrix"][1]])
    assert [s["id"] for s in subs] == ["e1-tocnr1.s0", "e1-tocnr1.s1", "e1-cnrm"]
    assert subs[1]["sweep_value"] == 1.5 and subs[1]["base_id"] == "e1-tocnr1" and subs[2]["sweep_value"] is None
