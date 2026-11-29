
Acceptance gate (in addition to the deliverables above). This stage is accepted ONLY by an independent check of your
solution against the IES134 network equations, run by the platform after your session; what you write in the report
does not decide it. Deliver:
- `solution_base.json`: the solved state of the ORIGINAL IES134 `base` condition computed by the PROPOSED method (by
  your code, starting from the condition's initial values; never copied from `kit/reference`, and never the output of
  the iescore Newton baseline), for every carrier listed in `carriers` of `ies134_results.json`, for EVERY element of
  that carrier, keyed by the `global_id` column of `kit/reference/results.csv`, finite numbers only, field names with
  their unit suffix:
  {"electric": {"Vm_pu": {"N1": 1.0, ...}, "Va_deg": {...}},
   "gas": {"P_gauge_kPa": {...}, "f_m3h": {...}},
   "heat": {"m_kgs": {...}, "Ts_degC": {...}, "Tr_degC": {...}, "p_Pa": {...}},
   "cold": {"m_kgs": {...}, "Ts_degC": {...}, "Tr_degC": {...}, "p_Pa": {...}}}
  (`p_Pa` is optional.) `carriers` must list exactly the carriers the method solves. If only an adapted IES134 could be
  solved, write `{}` here and the adapted state to `solution_adapted.json` (the stage is then recorded as not verified
  on IES134). If the method is not applicable, write `{}`.
- The check uses the IES134 model of `kit/iescore` (corrected profile: absolute gas pressure = gauge + 101.325 kPa,
  kinematic Reynolds number, Altshul friction, exponential temperature drop with mixing at nodes) and these
  tolerances: 1e-3 MW / Mvar nodal mismatch; 1e-3 m3/h gas continuity; 1e-3 kPa equivalent gas pipe-law error;
  1e-4 kg/s thermal continuity; 1 Pa hydraulic law; 1e-3 K temperatures. A solution identical to the stored reference
  is treated as a copy and not accepted; your code is kept with the results and may be audited.
- If a previous attempt was not accepted, `GATE_FEEDBACK.md` in this folder lists the residual of every check.
