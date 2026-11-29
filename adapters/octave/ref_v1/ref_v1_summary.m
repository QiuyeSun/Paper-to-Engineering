function [names, vals, info] = ref_v1_summary(S)
%REF_V1_SUMMARY  Census summary of one ref-v1 result S (ref_v1_engine output).
%   [names, vals, info] = ref_v1_summary(S)
%   names/vals  numeric columns (the census CSV of ref_v1_batch.m and the JSON summary of ref_v1_jobs.m)
%   info        struct: status, validity, fail_reasons (text) and validity_code (0 VALID, 1 DISPATCH_INVALID,
%               2 DERIVED_INPUT, -1 not converged)
%   Screens: heat T outside [-5, 120] degC at active (non-pruned) nodes, cold T outside [-5, 12]; V_lim counts
%   buses outside the Edata Vmin/Vmax columns. heat_bal_resid = HS1+HS2+CCHP_H+dis - load - losses.
%   ref_v1_summary() with no argument returns the column names only.
NAMES = {'Iter_C', 'Iter_H', 'Iter_G', 'MAX_mERROR_H', 'I_ERROR_G', 'runpf_success', 'runpf_iter', 'HS1_H', ...
  'HS1_H_main_formula', 'HS2_H', 'CCHP_C', 'CCHP_E', 'CCHP_G', 'GS1_G', 'P2G_G', 'DS_P', 'DS_Q', 'WT1bus_Q', ...
  'CCHP_Q', 'V_min', 'V_max', 'gasP_min', 'gasP_max', 'TsH_min', 'TrH_min', 'TsC_min', 'TrC_max', 'heat_loss', ...
  'cold_exchange', 'heat_bal_resid', 'cold_bal_resid', 'n_pruned_nodes', 'zg_iters', 'zero_in_s', 'zero_in_r', ...
  'n_rev_H', 'min_rcond_Y', 'hs1_negative', 'net_injection', 'heat_T_oob', 'cold_T_oob', 'V_lim', 'load_P', ...
  'load_H', 'load_G', 'load_C', 'n_rev_C', 'cold_net_injection', 'legacy_subst', 'omega_min', 'dT_last_H', 'V_N131'};
if nargin == 0
  names = NAMES; vals = []; info = struct();
  return
end
F = S.ref_flags;
g = S.E_results.gen; b = S.E_results.bus;
actH = isfinite(S.Ts_H);
oobH = sum(S.Ts_H(actH) < -5-1e-6 | S.Ts_H(actH) > 120+1e-6) + sum(S.Tr_H(actH) < -5-1e-6 | S.Tr_H(actH) > 120+1e-6);
oobC = sum(S.Ts_C < -5-1e-6 | S.Ts_C > 12+1e-6) + sum(S.Tr_C < -5-1e-6 | S.Tr_C > 12+1e-6);
vlim = sum(b(:, 8) < S.E_data.bus(:, 13) - 1e-9 | b(:, 8) > S.E_data.bus(:, 12) + 1e-9);
hbal = S.HS1_H + S.HS2_H + S.CCHP_H + sum(S.dis_power_H) - sum(S.load_H) - sum(S.Q_loss_H);
cbal = S.CCHP_C - (sum(S.load_C) - sum(S.supply_C(2:end))) - sum(S.Q_loss_C);
q19 = g(g(:, 1) == 19, 3); qc = g(g(:, 1) == 111, 3);
C = {
  'Iter_C', S.Iter_C; 'Iter_H', S.Iter_H; 'Iter_G', S.Iter_G; 'MAX_mERROR_H', S.MAX_mERROR_H;
  'I_ERROR_G', S.I_ERROR_G; 'runpf_success', F.runpf_success; 'runpf_iter', F.runpf_iterations;
  'HS1_H', S.HS1_H; 'HS1_H_main_formula', S.HS1_H_main_formula; 'HS2_H', S.HS2_H; 'CCHP_C', S.CCHP_C;
  'CCHP_E', S.CCHP_E; 'CCHP_G', S.CCHP_G; 'GS1_G', S.GS1_G; 'P2G_G', S.P2G_G; 'DS_P', g(1, 2); 'DS_Q', g(1, 3);
  'WT1bus_Q', q19; 'CCHP_Q', qc; 'V_min', min(b(:, 8)); 'V_max', max(b(:, 8));
  'gasP_min', min(real(S.Pnode_G)); 'gasP_max', max(real(S.Pnode_G));
  'TsH_min', min(S.Ts_H(actH)); 'TrH_min', min(S.Tr_H(actH)); 'TsC_min', min(S.Ts_C); 'TrC_max', max(S.Tr_C);
  'heat_loss', sum(S.Q_loss_H); 'cold_exchange', sum(S.Q_loss_C); 'heat_bal_resid', hbal; 'cold_bal_resid', cbal;
  'n_pruned_nodes', F.heat_n_pruned_nodes; 'zg_iters', F.heat_zg_iterations;
  'zero_in_s', F.heat_zero_inflow_supply; 'zero_in_r', F.heat_zero_inflow_return; 'n_rev_H', F.heat_n_reversed;
  'min_rcond_Y', F.heat_min_rcond_Y; 'hs1_negative', double(F.hs1_negative);
  'net_injection', F.net_injection_load_nodes; 'heat_T_oob', oobH; 'cold_T_oob', oobC; 'V_lim', vlim;
  'load_P', sum(S.E_data.bus(:, 3)); 'load_H', sum(S.load_H); 'load_G', sum(S.load_G); 'load_C', sum(S.load_C);
  'n_rev_C', F.cold_n_reversed; 'cold_net_injection', F.cold_net_injection_load_nodes;
  'legacy_subst', double(F.legacy_input_substitution); 'omega_min', F.heat_omega_min; 'dT_last_H', S.heat_dT_last;
  'V_N131', b(107, 8)
};
names = C(:, 1)';
if ~isequal(names, NAMES), error('ref_v1_summary: column list out of date'); end
vals = zeros(1, size(C, 1));
for k = 1:size(C, 1)
  v = C{k, 2};
  if isempty(v), v = NaN; end
  vals(k) = double(real(v(1)));
end
info.status = F.status;
info.validity = F.validity;
info.fail_reasons = F.fail_reasons;
if ~strcmp(F.status, 'CONVERGED')
  info.validity_code = -1;
else
  info.validity_code = find(strcmp(F.validity, {'VALID', 'DISPATCH_INVALID', 'DERIVED_INPUT'})) - 1;
end
end
