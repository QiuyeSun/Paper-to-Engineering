#!/usr/bin/env python3
"""Build the frozen RQ-A data set D-H2000 (deterministic given its inputs; standard library + numpy only).

    python -I scan/rqa_split.py build --npz <inputs_year.npz> --new-salt --out research/rqa      (once)
    python -I scan/rqa_split.py build --npz <inputs_year.npz> --salt-from <split.json> --out <dir>  (rebuild)
    python -I scan/rqa_split.py verify --npz <inputs_year.npz> --split research/rqa/split_D-H2000.json

Population: the 2019 heating-season timestamps of inputs_year.npz (scan/extract_inputs.py), i.e. total heat
load H >= 20.001 MW (= the fixed CCHP 10 MW + HS2 10.001 MW dispatch) and no heat load node at zero demand
(14,381 timestamps).  Parts:

  dev       the 21 known heat-loop failures (research/rqa/known_failures_21.txt) + 979 random population
            timestamps; overlaps the earlier studies (ts_scan, heat_failures HEAT503, the ref-v1/iescore year
            censuses), which is acceptable for development
  holdout   1,000 random population timestamps drawn only from timestamps that are neither in the earlier
            503-timestamp heating-season sample (research/rqa/heat503_timestamps.txt) nor in dev
  reg30     the 30 REG30 regression timestamps (A5 check of M3 against M2)
  smoke40   10 known failures + 30 random dev timestamps (pipeline smoke tests; never holdout)

Selection is by rank, not by a library RNG, so it is identical on every platform and Python version: each
candidate timestamp t gets a key, and the k smallest keys are taken.
  dev, smoke40   key sha256("D-H2000|<seed>|<part>|<t>")
  holdout        key sha256("D-H2000|<seed>|holdout|<salt>|<t>") with a secret 256-bit salt.  Without the salt the
                 rule, the seed, the lists and the data do not determine the holdout (an agent that can read this
                 file and the year data still cannot rebuild it).  The salt is stored only in the protocol file
                 split_D-H2000.json (never in the DEV view); its sha256 is the pre-registered commitment, and it is
                 revealed with the RQ-A report so that anyone can re-derive the holdout (`verify`).

Outputs (sorted keys, byte-reproducible for the same salt):
  split_D-H2000.json         all parts, salt, npz row index of every listed timestamp, provenance (protocol file:
                             keep it out of git and off the servers until the RQ-A run is finalized)
  split_D-H2000.json.sha256  `sha256sum` line of the split file (the commitment, safe to publish)
  D-H2000_dev.json           the DEV view given to the agent: DEV parts and their npz rows only (no seed, no
                             selection rule, no exclusion counts, no holdout hash)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import secrets
import sys
from pathlib import Path

DATASET = "D-H2000"
SEED = 20261026
VERSION = 2
H_MIN = 20.001
N_DEV_RANDOM, N_HOLDOUT, N_SMOKE_FAIL, N_SMOKE_RANDOM = 979, 1000, 10, 30
SUPERSEDES = {"version": 1, "sha256": "a200fc1ba1a4f902d46921b0cb7dcdf3e1db4d75182fed530a2ede4a95e5048e",
              "reason": "v1 drew the holdout with the public seed only, so it could be rebuilt from the DEV view's "
                        "metadata and the year data (review 2026-10-26); v1's holdout was never evaluated. DEV, "
                        "reg30 and smoke40 are unchanged."}


def read_list(path: Path) -> list[str]:
    return [ln.strip()[:16] for ln in Path(path).read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.startswith("#")]


def rank_key(seed: int, part: str, ts: str, salt: str | None = None) -> str:
    body = f"{DATASET}|{seed}|{part}|{ts}" if salt is None else f"{DATASET}|{seed}|{part}|{salt}|{ts}"
    return hashlib.sha256(body.encode()).hexdigest()


def pick(cands, k: int, seed: int, part: str, salt: str | None = None) -> list[str]:
    cands = sorted(set(cands))
    if len(cands) < k:
        raise ValueError(f"{part}: only {len(cands)} candidates for {k}")
    return sorted(sorted(cands, key=lambda t: rank_key(seed, part, t, salt))[:k])


def check_salt(salt: str) -> str:
    if not isinstance(salt, str) or not re.fullmatch(r"[0-9a-f]{64}", salt):
        raise ValueError("the holdout salt must be 64 lowercase hex characters (256 bits)")
    return salt


def salt_commitment(salt: str) -> str:
    return hashlib.sha256(f"{DATASET}|salt|{salt}".encode()).hexdigest()


def population(ts: list[str], H) -> tuple[list[str], dict]:
    """Heating-season timestamps: fsum(H row) >= 20.001 MW and no zero heat load."""
    pop, border = [], 0
    for t, row in zip(ts, H):
        tot = math.fsum(float(x) for x in row)
        if abs(tot - H_MIN) < 1e-9:
            border += 1
        if tot >= H_MIN and all(float(x) != 0.0 for x in row):
            pop.append(t)
    return pop, {"n_within_1e-9_of_threshold": border}


def build(ts: list[str], H, known: list[str], heat503: list[str], reg30: list[str], salt: str, seed: int = SEED,
          npz_sha256: str | None = None) -> tuple[dict, dict]:
    salt = check_salt(salt)
    ts = [str(t)[:16] for t in ts]
    if len(set(ts)) != len(ts):
        raise ValueError("duplicate timestamps in the input")
    row = {t: i for i, t in enumerate(ts)}
    pop, border = population(ts, H)
    P = set(pop)
    for name, lst in (("known failures", known), ("HEAT503", heat503), ("REG30", reg30)):
        out = sorted(set(lst) - P)
        if out:
            raise ValueError(f"{name} outside the heating-season population: {out[:5]}")
    dev_random = pick(P - set(known), N_DEV_RANDOM, seed, "dev")
    dev = sorted(set(known) | set(dev_random))
    holdout = pick(P - set(heat503) - set(dev), N_HOLDOUT, seed, "holdout", salt)
    smoke = sorted(set(pick(known, N_SMOKE_FAIL, seed, "smoke_fail")) |
                   set(pick(dev_random, N_SMOKE_RANDOM, seed, "smoke_random")))
    parts = {"dev": dev, "dev_known_failures": sorted(known), "dev_random": dev_random, "holdout": holdout,
             "reg30": sorted(reg30), "smoke40": smoke}
    assert len(dev) == len(known) + N_DEV_RANDOM and not set(holdout) & (set(dev) | set(heat503))
    listed = sorted(set().union(*parts.values()))
    source = {"file": "inputs_year.npz (scan/extract_inputs.py, 2025-08-08 workbooks)", "sha256": npz_sha256,
              "n_rows": len(ts), "first": ts[0], "last": ts[-1]}
    popdef = {"definition": "2019 timestamps with total heat load fsum(H) >= 20.001 MW and no heat load node at "
                            "zero demand (heating season under the fixed Demo dispatch)",
              "heat_load_threshold_MW": H_MIN, "n": len(pop), **border}
    notes = [
        "DEV overlaps earlier results (the 21 known failures and HEAT503 members were studied in ts_scan and "
        "heat_failures); every timestamp of the year, holdout included, was also run in the ref-v1 and iescore "
        "year censuses of M0/M1/M2 before this split was drawn. The holdout is pre-registered for the "
        "candidate (M3): it is drawn before the run with a secret salt, kept out of the agent's workspace and "
        "never shown to it.",
        "Inputs per timestamp: DERIVED-LEGACY-INJECT (full-precision workbook rows, Q rule qs, WT/PV v2025, "
        "fixed Demo dispatch, DEMO topology); the heat network reads only the H row.",
    ]
    doc = {
        "schema": "ai4r-rqa-split/2", "dataset": DATASET, "version": VERSION, "seed": seed,
        "created_by": "scan/rqa_split.py", "supersedes": SUPERSEDES, "source": source, "population": popdef,
        "selection": {"method": "rank by a sha256 key, take the k smallest keys (platform and Python independent)",
                      "dev": "known_failures_21 + 979 from population minus known failures, key "
                             "sha256('D-H2000|<seed>|dev|<timestamp>')",
                      "holdout": "1000 from population minus HEAT503 minus dev, key "
                                 "sha256('D-H2000|<seed>|holdout|<salt>|<timestamp>')",
                      "smoke40": "10 of the known failures (part 'smoke_fail') + 30 of dev_random ('smoke_random')",
                      "holdout_salt": salt, "holdout_salt_commitment": salt_commitment(salt),
                      "commitment_rule": "sha256('D-H2000|salt|<salt>')"},
        "exclusions": {"holdout_excludes_heat503": len(heat503), "holdout_excludes_dev": len(dev),
                       "holdout_candidates": len(P - set(heat503) - set(dev))},
        "overlaps": {"dev_in_heat503": len(set(dev) & set(heat503)), "reg30_in_dev": len(set(reg30) & set(dev)),
                     "holdout_in_heat503": 0, "holdout_in_dev": 0},
        "counts": {k: len(v) for k, v in parts.items()},
        "parts": parts,
        "rows": {t: row[t] for t in listed},
        "notes": notes,
    }
    dev_parts = {k: v for k, v in parts.items() if k != "holdout"}
    dev_doc = {"schema": "ai4r-rqa-split-dev/2", "dataset": DATASET, "version": VERSION, "view": "dev",
               "created_by": "scan/rqa_split.py", "source": source, "population": popdef,
               "parts": dev_parts, "counts": {k: len(v) for k, v in dev_parts.items()},
               "rows": {t: row[t] for t in sorted(set().union(*dev_parts.values()))},
               "notes": [notes[1], "This is the DEV view of D-H2000. The holdout is a separate, pre-registered "
                                   "sample that is not part of this file and cannot be derived from it."]}
    return doc, dev_doc


def dumps(doc: dict) -> str:
    return json.dumps(doc, sort_keys=True, indent=1, ensure_ascii=True) + "\n"


def _inputs(npz: Path, lists: Path):
    import numpy as np
    sha = hashlib.sha256(Path(npz).read_bytes()).hexdigest()
    with np.load(npz) as D:
        ts = [str(t)[:16] for t in D["ts"]]
        H = np.asarray(D["H"], float)
    L = Path(lists)
    return ts, H, read_list(L / "known_failures_21.txt"), read_list(L / "heat503_timestamps.txt"), \
        read_list(L / "reg30_timestamps.txt"), sha


def main(argv=None) -> int:
    here = Path(__file__).resolve().parents[1]
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="write split_D-H2000.json, its .sha256 and D-H2000_dev.json")
    b.add_argument("--npz", required=True)
    b.add_argument("--lists", default=str(here / "research" / "rqa"))
    b.add_argument("--seed", type=int, default=SEED)
    g = b.add_mutually_exclusive_group(required=True)
    g.add_argument("--new-salt", action="store_true", help="draw a fresh 256-bit salt (once, before the run)")
    g.add_argument("--salt-from", help="reuse the salt of an existing split file (rebuild / check)")
    b.add_argument("--out", required=True)
    v = sub.add_parser("verify", help="rebuild from the npz, the lists and the split's own salt; compare bytes")
    v.add_argument("--npz", required=True)
    v.add_argument("--lists", default=str(here / "research" / "rqa"))
    v.add_argument("--split", required=True)
    a = ap.parse_args(argv)
    ts, H, known, heat503, reg30, sha = _inputs(Path(a.npz), Path(a.lists))
    if a.cmd == "verify":
        old = Path(a.split).read_text(encoding="utf-8")
        d = json.loads(old)
        doc, dev_doc = build(ts, H, known, heat503, reg30, d["selection"]["holdout_salt"], d["seed"], sha)
        same = dumps(doc) == old
        print(json.dumps({"identical": same, "split_sha256": hashlib.sha256(old.encode()).hexdigest(),
                          "salt_commitment": salt_commitment(d["selection"]["holdout_salt"])}, indent=1))
        return 0 if same else 1
    salt = secrets.token_hex(32) if a.new_salt else \
        json.loads(Path(a.salt_from).read_text(encoding="utf-8"))["selection"]["holdout_salt"]
    doc, dev_doc = build(ts, H, known, heat503, reg30, salt, a.seed, sha)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    txt = dumps(doc)
    h = hashlib.sha256(txt.encode()).hexdigest()
    for name, body in (("split_D-H2000.json", txt), ("split_D-H2000.json.sha256", f"{h}  split_D-H2000.json\n"),
                       ("D-H2000_dev.json", dumps(dev_doc))):
        with open(out / name, "w", encoding="utf-8", newline="\n") as f:     # LF on every platform
            f.write(body)
    print(json.dumps({"population": doc["population"]["n"], "counts": doc["counts"], "overlaps": doc["overlaps"],
                      "split_sha256": h, "salt_commitment": salt_commitment(salt), "npz_sha256": sha}, indent=1),
          file=sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
