"""ies134post: redraw the legacy IES-134 Demo outputs (MAIN.m figures 1-12, paper Fig. E1/E2,
Table E1) from a sanitized Octave workspace, export full-precision CSVs, and check run determinism.

Nothing here re-solves the network: every plotted or exported number is read from the legacy
workspace (legacy_ws.mat written by run_legacy_demo.m).  Index lists and stacking follow
Demo/多能流计算/MAIN.m lines 648-964.
"""
__version__ = "0.1.0"
