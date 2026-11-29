"""Adapters that fill an IES-Results v1 package from an engine's output.

  iescore_result   one iescore solve (SystemResult): any case iescore loads (IES134, JSON v1/v2, converted S6 cases)
  series           time series of iescore solves: IES134 abc rows, dataset rows / timestamps of inputs_year.npz
  sweep_dir        an iescore sweep output directory (records.csv + summary.json): system and convergence series
  legacy_ws        a legacy Octave MAIN.m workspace (.mat) + the Demo label files (via postprocess/ies134post)
  s6bench          S6 benchmark case files (ai4r-s6-benchmark-case) -> iescore cases, where iescore can solve them
  barry_liu2016    the Barry Island case of Liu et al. 2016 (cases/benchmarks/barry_liu2016) solved by iescore: heat-only,
                   electric-only and the coupled power flow (decomposed outer loop, declared friction law), for
                   paperflow.plot; run as python -m iesresults.adapters.barry_liu2016

Each module states in ADAPTER_INFO which quantities it fills and which it cannot.
"""
