"""The figure-spec sandbox carries no marker of any curated benchmark file.

paperflow/plot/extract.py, its task text and the sanitized copy of paperflow/plot/mapping.py are copied into every
figure-spec sandbox, so none may contain a marker that paperflow.read.task.benchmark_markers() derives from cases/benchmarks/
(every case directory, the private items included).  The paperflow.plot tests themselves never read that tree
(paperflow/plot/tests/conftest.py redirects the helpers to a synthetic tree), so this whole-tree scan lives here,
beside the other tests that read the curated benchmark data.  A public release deletes the private items; the scan
then covers what is left.
"""
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
BENCH = REPO / "cases" / "benchmarks"


@pytest.mark.skipif(not BENCH.is_dir(), reason="cases/benchmarks/ is absent")
def test_extract_and_sanitized_mapping_carry_no_marker_of_any_curated_benchmark():
    from paperflow.plot import extract as ex
    from paperflow.read import task as rt
    markers = rt.benchmark_markers(BENCH)
    assert markers
    src = (REPO / "paperflow" / "plot" / "extract.py").read_text(encoding="utf-8")
    assert not [m for m in markers if m in src]
    assert not [m for m in markers if m in ex._sanitized_mapping_source()]
    assert ex.TASK_TEXT.count("{paper_id}") >= 2 and not [m for m in markers if m in ex.TASK_TEXT]
