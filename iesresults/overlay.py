"""Reference branch-rating overlays (opt-in topology data from an external source; standard library only).

The electric data of a case may carry no ratings (IES134 Edata: RATE_A = 0 for every line) while a paper states them
(the IES134 paper's Table B1: rating and length of every line).  An overlay fills branches.csv ``rate_ref_MVA`` and
the electric line ``length_m`` of the branches whose label AND end nodes match (either orientation); the case's own
``rate_a_MVA`` is never changed.  The source file and its sha256 are recorded (meta topology.branch_overlay, run
branch_overlay); unmatched branches stay empty and are named (meta topology.branch_overlay_unmatched), e.g. E107-E109
of the IES134 DEMO topology, whose ends differ from the CFG topology Table B1 describes.
"""
from __future__ import annotations

import csv
import hashlib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BRANCH_OVERLAYS = {"ies134-tableB1": REPO / "methods" / "ies134_vsi" / "ies134_branch_ratings_tableB1.csv"}


class OverlayError(ValueError):
    pass


def load_branch_overlay(spec) -> dict:
    """A CSV with the columns label, from, to, rate_MVA (+ length_m), or a preset name of :data:`BRANCH_OVERLAYS`.
    Returns {'source', 'sha256', 'preset', 'rows': {label: (from, to, rate_MVA, length_m)}}."""
    path = BRANCH_OVERLAYS.get(str(spec), Path(spec))
    if not path.is_file():
        raise FileNotFoundError(f"branch rating overlay {spec}: {path} not found")
    rows = {}
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        rd = csv.DictReader(fh)
        need = {"label", "from", "to", "rate_MVA"}
        if not need <= set(rd.fieldnames or []):
            raise OverlayError(f"{path}: an overlay needs the columns {sorted(need)} (+ length_m), got {rd.fieldnames}")
        for r in rd:
            def num(x):
                return float(x) if x not in ("", None) else None
            if r["label"] in rows:
                raise OverlayError(f"{path}: label {r['label']!r} twice")
            rows[r["label"]] = (r["from"], r["to"], num(r["rate_MVA"]), num(r.get("length_m")))
    try:
        name = path.resolve().relative_to(REPO).as_posix()
    except ValueError:
        name = path.name
    return {"source": name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "rows": rows,
            "preset": str(spec) if str(spec) in BRANCH_OVERLAYS else None}


def match(overlay: dict, label: str, from_label: str, to_label: str):
    """(rate_MVA, length_m) of a branch whose label and end nodes match the overlay, else None."""
    o = (overlay or {}).get("rows", {}).get(label)
    if o is not None and {o[0], o[1]} == {from_label, to_label}:
        return o[2], o[3]
    return None


def meta_rows(overlay: dict, unmatched: list) -> list:
    return [("topology.branch_overlay", f"{overlay['source']} sha256={overlay['sha256']} ({len(overlay['rows'])} rows): "
                                        "rate_ref_MVA and electric line length_m"),
            ("topology.branch_overlay_unmatched", ",".join(unmatched))]


def run_record(overlay: dict) -> dict:
    return {"source": overlay["source"], "sha256": overlay["sha256"]}
