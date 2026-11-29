# R1 legacy run, abc=1 (Octave) — run record

- Date: 2026-10-25. Host: compute-host (Ubuntu 22.04, 16 cores). Env: conda env `ai4r-ies` = GNU Octave 10.3.0 (conda-forge), MATPOWER 8.1 (PyPI wheel `matpower==8.1.0.2.3.0`), Python 3.11.
- Code: the 11 original files of `Demo/多能流计算/`, byte-identical (sha256 checked; MAIN.m feee9a28…). Runner `run_legacy_demo.m` evaluates MAIN.m in place with two textual changes only: `clear all` is disabled, and the source is cut at `%% plot and bar` (Octave has no `yyaxis`). No numerical line was changed.
- Status: EXIT=0. MATPOWER NR converged in 3 iterations. Legacy loop counters: cold Iter_C=18 (max dm 0.0081 ≤ 0.01), heat Iter_H=19 (0.0064 ≤ 0.01), gas Iter_G=23 (0.00082 < 0.001). Wall 14.2 s for the whole section.
- Matches with paper §5.1 text (PDF p. 9–10; the earlier "p. ~20" was a typo) and Table E1 (PDF p. 32), at the printed precision: V 0.9762–1.0 p.u. (paper 0.976–1.0); gas pressure 275.616–319.803 kPa (paper 275.6–319.8); heat Ts 117.395–120 °C, Tr 69.063–70 °C (paper 117.39–120 / 69.06–70); heat load 38.58 MW; cold load 7.979 MW (paper 7.98); WT/PV/ES/P2G set points identical to Table E1.
- Totals that do not match the paper text as printed: electric Q load in the run = 18.140 Mvar (timeloadQ row 1 overwrites Edata Q 18.271; the paper prints 18.271). Electric P load in the run = 51.857 MW = paper 48.857 + 3 MW P2G at bus 110. Gas load in the run = 6093.28 m3/h = paper 2538.3 + CCHP gas 3554.98.
- Evidence class: run result of the SAME implementation as the paper (not an independent truth). Physical residuals not yet checked.
