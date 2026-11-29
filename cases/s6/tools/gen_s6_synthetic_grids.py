#!/usr/bin/env python3
"""Deterministic synthetic meshed heat grids of the S6 acceptance policy (case synthetic/grid_multisource*, policy_v2).

An n x n grid of nodes 1..n*n (row-major, node (r, c) = r*n + c + 1, r and c from 0) with one pipe between every
pair of horizontal and vertical neighbours, oriented right (r, c) -> (r, c+1) and down (r, c) -> (r+1, c); pipes are
numbered 1..2n(n-1), for each node in row-major order first its right pipe, then its down pipe. The heat network has
2n(n-1) - n^2 + 1 = (n-1)^2 independent loops (9 for 4 x 4, 16 for 5 x 5); the (n-1)^2 unit squares are a cycle
basis and are listed as the loops. Roles: the slack at node 1 (top-left corner), fixed-power source A at node n*n
(bottom-right corner) and fixed-power source B at node n (top-right corner); every other node is a load.

Flow reversal is certain [S]: source A injects supply water (its fixed power heats the return water it takes in and
pushes it into the supply network), and both of its pipes are oriented INTO it, (n, n-1) -> (n, n) and
(n-1, n) -> (n, n); its net supply outflow is positive, so at least one of them carries a negative flow against its
orientation in every steady state.

Every input number comes from the 64-bit linear congruential generator below (Knuth's MMIX constants, pure integer
arithmetic) seeded with the grid's seed, and is rounded to the printed precision BEFORE it is used, so that the JSON
holds exactly the values every code uses; these inputs (L, D, lambda, loads, source injections) are exact on every
platform. The load total and the two source injections are computed exactly, in integer and Fraction arithmetic on
the 4-decimal loads (never by a float sum, whose result changed in CPython 3.12, where the built-in sum() became a
compensated sum); total_load_MW is the correctly rounded float of that exact total. The two derived per-pipe values
(darcy_f_at_reference_dimless, K_frozen_Pa_s2_kg2) use the platform's libm pow (** 0.25, D ** 5) and may differ in the
last bit on another libm; the whole output of both registered grids was checked byte-identical on macOS arm64 with
CPython 3.9.12 and on Linux x86_64 with CPython 3.10.12, 3.11.17 and 3.12.13. The inputs are:
  per pipe (in pipe order): L_m = round(150 + 450 u, 1), D_mm = (100, 125, 150, 200, 250)[floor(5 u)],
                            lambda_W_mK = round(0.15 + 0.20 u, 3)
  per load (in node order): load_MW = round(0.15 + 0.45 u, 4)
  sources:                  with L_e4 = the exact integer sum of 10^4 load_MW over the loads (L_tot = L_e4 / 10^4 MW),
                            A = round(3/10 L_e4) / 10^4 MW and B = round(1/5 L_e4) / 10^4 MW, each rounded exactly
                            (half to even) and divided as integers (correctly rounded)
Network-wide constants (CONSTANTS): supply temperature, load outlet temperature, ambient temperature, cp, rho, the
pipe roughness and the local-loss factor alpha. Friction (rough-pipe Shifrinson law, flow independent):
  lambda_f = 0.11 (k/D)^0.25,  K = (1 + alpha) 8 lambda_f L / (pi^2 rho D^5)  [Pa/(kg/s)^2]
both written per pipe (darcy_f_at_reference_dimless, K_frozen_Pa_s2_kg2) next to the inputs they derive from.

Standard library only; no third-party input. Used by cases/s6/tools/build_s6_benchmarks.py (synthetic), which pins the
sha256 of this file; `python3 -I cases/s6/tools/gen_s6_synthetic_grids.py 4 1` prints one grid as JSON.
"""
from __future__ import annotations

import json
import math
import sys
from fractions import Fraction

GENERATOR_VERSION = 1
# (n, seed) of the registered grids (policy_v2: synthetic/grid_multisource is 4 x 4, synthetic/grid_multisource_5x5)
GRIDS = ((4, 1), (5, 2))
CONSTANTS = {
    "Ts_supply_C": 85.0,          # slack and source supply temperature
    "To_load_C": 45.0,            # load outlet temperature
    "Ta_C": 5.0,                  # ambient temperature
    "cp_J_kgK": 4186.0,
    "rho_kg_m3": 970.0,
    "rough_mm": 0.5,              # every pipe
    "local_loss_alpha_dimless": 0.2,
}
DIAMETERS_MM = (100.0, 125.0, 150.0, 200.0, 250.0)
SOURCE_SHARE = {"A": 0.30, "B": 0.20}
LCG_A, LCG_C, LCG_M = 6364136223846793005, 1442695040888963407, 1 << 64


class Lcg:
    """x_{k+1} = (A x_k + C) mod 2^64; u = (x >> 11) / 2^53 in [0, 1)."""

    def __init__(self, seed: int):
        self.x = int(seed) % LCG_M

    def u(self) -> float:
        self.x = (LCG_A * self.x + LCG_C) % LCG_M
        return (self.x >> 11) / float(1 << 53)


def node_id(n: int, r: int, c: int) -> int:
    return r * n + c + 1


def shifrinson(rough_mm: float, D_mm: float) -> float:
    return 0.11 * (rough_mm / D_mm) ** 0.25


def exact_e4(x: float) -> int:
    """A value rounded to 4 decimals as the exact integer number of 1e-4 units (checked to round-trip)."""
    k = round(x * 10000)
    if k / 10000 != x:
        raise ValueError(f"{x!r} is not a value rounded to 4 decimals")
    return k


def share_e4(share: float, total_e4: int) -> int:
    """round(share * total_e4) in exact arithmetic (share as its decimal literal, e.g. 0.30 = 3/10; ties to even)."""
    return round(Fraction(repr(share)) * total_e4)


def pipe_K(L_m: float, D_mm: float, lam: float, rho: float, alpha: float) -> float:
    D = D_mm / 1000.0
    return (1.0 + alpha) * 8.0 * lam * L_m / (math.pi ** 2 * rho * D ** 5)


def grid(n: int, seed: int) -> dict:
    """One grid as plain data (nodes, pipes, unit-square loops as closed node sequences, sources, constants)."""
    if n < 3:
        raise ValueError("n >= 3 (two corner sources besides the slack)")
    rng = Lcg(seed)
    k = CONSTANTS
    pipes = []
    for r in range(n):
        for c in range(n):
            ends = []
            if c + 1 < n:
                ends.append(node_id(n, r, c + 1))
            if r + 1 < n:
                ends.append(node_id(n, r + 1, c))
            for to in ends:
                L = round(150.0 + 450.0 * rng.u(), 1)
                D = DIAMETERS_MM[min(int(5.0 * rng.u()), 4)]
                lam_w = round(0.15 + 0.20 * rng.u(), 3)
                f = shifrinson(k["rough_mm"], D)
                pipes.append({"id": len(pipes) + 1, "from": node_id(n, r, c), "to": to, "L_m": L, "D_mm": D,
                              "lambda_W_mK": lam_w, "rough_mm": k["rough_mm"], "darcy_f_at_reference_dimless": f,
                              "K_frozen_Pa_s2_kg2": pipe_K(L, D, f, k["rho_kg_m3"], k["local_loss_alpha_dimless"])})
    slack, src_a, src_b = 1, n * n, n
    nodes = []
    for i in range(1, n * n + 1):
        if i == slack:
            nodes.append({"id": i, "role": "slack_source", "label": "slack (top-left corner)"})
        elif i == src_a:
            nodes.append({"id": i, "role": "source", "label": "source A (bottom-right corner)"})
        elif i == src_b:
            nodes.append({"id": i, "role": "source", "label": "source B (top-right corner)"})
        else:
            nodes.append({"id": i, "role": "load", "load_MW": round(0.15 + 0.45 * rng.u(), 4)})
    total_e4 = sum(exact_e4(nd["load_MW"]) for nd in nodes if "load_MW" in nd)       # integer: exact
    total = total_e4 / 10000                                                          # correctly rounded
    sources = [{"node": src_a, "injection_MW": share_e4(SOURCE_SHARE["A"], total_e4) / 10000},
               {"node": src_b, "injection_MW": share_e4(SOURCE_SHARE["B"], total_e4) / 10000}]
    loops = [[node_id(n, r, c), node_id(n, r, c + 1), node_id(n, r + 1, c + 1), node_id(n, r + 1, c),
              node_id(n, r, c)] for r in range(n - 1) for c in range(n - 1)]
    into_a = [p["id"] for p in pipes if p["to"] == src_a]
    return {"n": n, "seed": seed, "generator_version": GENERATOR_VERSION, "constants": dict(k), "nodes": nodes,
            "pipes": pipes, "loop_node_sequences": loops, "slack_node": slack, "sources": sources,
            "total_load_MW": total, "independent_loops": len(pipes) - len(nodes) + 1,
            "pipes_into_source_A": into_a,
            "lcg": {"a": LCG_A, "c": LCG_C, "modulus": "2^64", "u": "(x >> 11) / 2^53"}}


def main(argv=None) -> int:
    a = sys.argv[1:] if argv is None else argv
    n, seed = (int(a[0]), int(a[1])) if len(a) >= 2 else GRIDS[0]
    print(json.dumps(grid(n, seed), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
