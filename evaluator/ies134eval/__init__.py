"""ies134eval: clean-room residual evaluator for IES-134 steady-state multi-energy flow.

The evaluator recomputes physical residuals of a reported operating point
(electric AC power flow, gas squared-pressure network, heat/cold
hydraulic-thermal networks, coupling devices) from first-principles
formulations written in this package.  It never calls the legacy MATLAB code.
Governing equations and their sources are documented in each module.

Modules
-------
legacy_io  : read a legacy workspace (.mat) into neutral input/state records
electric   : own Ybus, nodal mismatch, own Newton-Raphson, pandapower cross-solve
gas        : node balance, GB 50028 / Weymouth pipe laws, own Newton solve
thermal    : heat/cold networks (Liu et al. 2016 formulation), own solve
coupling   : CCHP, P2G, EB/GB/EC/TS identities
"""

__version__ = "0.1.0"
