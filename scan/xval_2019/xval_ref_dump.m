function xval_ref_dump(inputs_mat, rows_file, spec, out_mat, ws_dir, save_file)
%XVAL_REF_DUMP  Run ref-v1 on dataset rows and keep the full state of every row (xval_common.py LAYOUT).
%   xval_ref_dump(inputs_mat, rows_file, spec, out_mat, ws_dir, save_file)
%   inputs_mat  v7 .mat from scan/ref_year_inputs.py (P, Q, H, G, C, WT, PV, ts, tag)
%   rows_file   text file of 1-based row indices (the chunk)
%   spec        profile name or cfg JSON (file or text), as for ref_v1_batch.m / run_ref_v1.m
%   out_mat     output: one matrix per LAYOUT field (rows x size), diagnostics, row indices, error texts
%   ws_dir, save_file  optional: full ref-v1 workspaces of the listed rows (ws_dir/<tag>_<ts>/ref_ws.mat) for
%               the evaluator gates (scan/ref_gate.py)
% The engine and its patches are not touched; this only collates the variables ref_v1_engine returns.
here = fileparts(mfilename('fullpath'));
addpath(fullfile(fileparts(fileparts(here)), 'adapters', 'octave', 'ref_v1'));
ref_v1_setup();
if nargin < 5, ws_dir = ''; end
if nargin < 6, save_file = ''; end
I = load(inputs_mat);
rows = load('-ascii', rows_file); rows = rows(:)';
save_rows = [];
if ~isempty(save_file), save_rows = load('-ascii', save_file); save_rows = save_rows(:)'; end
[cfg0, cfg_json] = ref_v1_cfg_from_spec(spec, '', 1);
n = numel(rows);
NB = 111; NG = 26; NBR = 111; NGN = 100; NGP = 103; NHN = 104; NHP = 104; NCN = 9; NCP = 8;
vec = {'e_Vm', NB; 'e_Va', NB; 'e_Pg', NG; 'e_Qg', NG; 'e_Pf', NBR; 'e_Qf', NBR; 'e_Pt', NBR; 'e_Qt', NBR; ...
       'g_P', NGN; 'g_f', NGP; 'h_m', NHP; 'h_Ts', NHN; 'h_Tr', NHN; 'h_loss_s', NHP; 'h_loss_r', NHP; ...
       'c_m', NCP; 'c_Ts', NCN; 'c_Tr', NCN; 'c_exch', NCP};
sca = {'DS_P', 'DS_Q', 'GS1', 'P2G_G', 'HS1_exact', 'HS1_nodal', 'CCHP_C', 'CCHP_E', 'CCHP_G', 'CCHP_QT', ...
       'e_loss', 'h_loss', 'c_exch_tot', 'status', 'valid', 'n_pruned', 'n_rev_h', 'it_h', 'it_g', 'it_c', ...
       'wall_s', 'ladder', 'HS1_main', 'gas_complex', 'omega_min', 'm_damped_gap'};
R = struct();
for k = 1:size(vec, 1), R.(vec{k, 1}) = nan(n, vec{k, 2}); end
for k = 1:numel(sca), R.(sca{k}) = nan(n, 1); end
R.status(:) = 3;
R.row = rows(:);
R.err = repmat({''}, n, 1);
for j = 1:n
  r = rows(j);
  t0 = tic;
  cfg = cfg0;
  cfg.rows = struct('P', I.P(r, :), 'Q', I.Q(r, :), 'H', I.H(r, :), 'G', I.G(r, :), 'C', I.C(r, :), ...
                    'WT', I.WT(r, :), 'PV', I.PV(r, :));
  try
    S = ref_v1_engine(cfg);
    F = S.ref_flags;
    b = S.E_results.bus; g = S.E_results.gen; br = S.E_results.branch;
    R.e_Vm(j, :) = b(:, 8)'; R.e_Va(j, :) = b(:, 9)';
    R.e_Pg(j, :) = g(:, 2)'; R.e_Qg(j, :) = g(:, 3)';
    R.e_Pf(j, :) = br(:, 14)'; R.e_Qf(j, :) = br(:, 15)'; R.e_Pt(j, :) = br(:, 16)'; R.e_Qt(j, :) = br(:, 17)';
    R.g_P(j, :) = real(S.Pnode_G(:))'; R.gas_complex(j) = any(imag(S.Pnode_G(:)) ~= 0);
    R.g_f(j, :) = S.f_pipeG(:)';
    R.h_m(j, :) = S.m_pipeH(:)'; R.h_Ts(j, :) = S.Ts_H(:)'; R.h_Tr(j, :) = S.Tr_H(:)';
    R.h_loss_s(j, :) = S.Q_loss_H_sup(:)'; R.h_loss_r(j, :) = S.Q_loss_H_ret(:)';
    R.c_m(j, :) = S.m_pipeC(:)'; R.c_Ts(j, :) = S.Ts_C(:)'; R.c_Tr(j, :) = S.Tr_C(:)';
    R.c_exch(j, :) = S.Q_loss_C(:)';
    R.DS_P(j) = g(1, 2); R.DS_Q(j) = g(1, 3); R.GS1(j) = S.GS1_G; R.P2G_G(j) = S.P2G_G;
    R.HS1_exact(j) = S.HS1_H_exact; R.HS1_nodal(j) = S.HS1_H_nodal_restored; R.HS1_main(j) = S.HS1_H_main_formula;
    R.CCHP_C(j) = S.CCHP_C; R.CCHP_E(j) = S.CCHP_E; R.CCHP_G(j) = S.CCHP_G; R.CCHP_QT(j) = S.CCHP_QT;
    R.e_loss(j) = sum(br(:, 14) + br(:, 16));
    R.h_loss(j) = sum(S.Q_loss_H_sup) + sum(S.Q_loss_H_ret);
    R.c_exch_tot(j) = sum(S.Q_loss_C);
    R.status(j) = double(~strcmp(F.status, 'CONVERGED'));
    if strcmp(F.status, 'CONVERGED')
      R.valid(j) = find(strcmp(F.validity, {'VALID', 'DISPATCH_INVALID', 'DERIVED_INPUT'})) - 1;
    else
      R.valid(j) = -1;
      R.err{j} = F.fail_reasons;
    end
    R.n_pruned(j) = F.heat_n_pruned_nodes; R.n_rev_h(j) = F.heat_n_reversed;
    R.it_h(j) = S.Iter_H; R.it_g(j) = S.Iter_G; R.it_c(j) = S.Iter_C;
    R.omega_min(j) = F.heat_omega_min; R.ladder(j) = double(F.heat_omega_min < 0.5);
    R.m_damped_gap(j) = F.heat_m_damped_gap;
    if any(save_rows == r) && ~isempty(ws_dir)
      d = fullfile(ws_dir, sprintf('%s_%s', I.tag, regexprep(strtrim(I.ts(r, :)), '[-: ]', '')));
      S.ref_cfg_json = cfg_json; S.ref_row = r; S.ref_ts = strtrim(I.ts(r, :)); S.ref_inputs_tag = I.tag;
      ref_v1_save(fullfile(d, 'ref_ws.mat'), S);
    end
  catch err
    R.status(j) = 2; R.valid(j) = -1;
    R.err{j} = regexprep(err.message, '[\n\r]', ' ');
  end
  R.wall_s(j) = toc(t0);
end
R.cfg_json = cfg_json;
R.engine_sha256 = engine_file_hash();
R.octave_version = OCTAVE_VERSION;
R.matpower_version = mpver();
tmp = [out_mat '.part.mat'];
save('-v7', tmp, '-struct', 'R');
rename(tmp, out_mat);
end

function h = engine_file_hash()
% sha256 of ref_v1_engine.m with CRLF normalised: the same rule as the engine's own ref_meta.engine_sha256
txt = fileread(which('ref_v1_engine'));
h = hash('sha256', strrep(txt, sprintf('\r\n'), sprintf('\n')));
end
