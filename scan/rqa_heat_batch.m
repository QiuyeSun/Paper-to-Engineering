function rqa_heat_batch(inputs_mat, profile, ref_v1_dir, data_dir, out_txt)
%RQA_HEAT_BATCH  RQ-A methods M0/M1: run the ref-v1 Octave engine on dataset rows, write the heat state per row.
%   rqa_heat_batch(inputs_mat, profile, ref_v1_dir, data_dir, out_txt)
%   inputs_mat  v7 .mat written by scan/rqa_final_eval.py: idx (n x 1), P, Q (n x 58), H (n x 52), G (n x 50),
%               C (n x 4), WT (n x 5), PV (n x 15) -- DERIVED-LEGACY-INJECT rows (Q rule qs, WT/PV v2025)
%   profile     'asis' (M0: no patch, the arithmetic of the unmodified MAIN.m) or 'legacy' (M1: all numerical,
%               reporting, assembly and model-handling patches; legacy model), default tolerances
%   ref_v1_dir  adapters/octave/ref_v1 of the frozen repository
%   data_dir    the original Demo data (legacy/demo_mef), read in place
%   out_txt     one line per row, appended and flushed as each row finishes (a watchdog can resume after a
%               stuck row): idx code failed heat_conv heat_cap nonfinite_heat reasons Iter_H MAX_mERROR_H HS1_H
%               HS1_H_exact HS2_H CCHP_H wall_s, then m_pipeH (t/h), Ts_H, Tr_H, dis_power_H, load_H (104 each)
%   code: 0 = engine returned, 2 = engine error (message on stderr).  reasons: bit mask 1 COLD, 2 HEAT,
%   4 GAS not converged, 8 MATPOWER_FAIL, 16 NONFINITE_COLD, 32 NONFINITE_HEAT, 64 NONFINITE_CCHP,
%   128 NONFINITE_ELECTRIC, 256 NONFINITE_GAS.
%   Linear solves per heat iteration of the legacy loop: 3 (inv(Y), Cs\, Cr\) [ref_v1_engine.m heat_loop].
addpath(ref_v1_dir);
if exist('ref_v1_setup', 'file') == 2
  ref_v1_setup();          % MATPOWER path, no core dumps into the read-only data directory
else
  mp = getenv('MATPOWER_ROOT');
  addpath(fullfile(mp, 'lib'), fullfile(mp, 'mips', 'lib'), fullfile(mp, 'mp-opt-model', 'lib'), fullfile(mp, 'mptest', 'lib'));
  for f = {'crash_dumps_octave_core', 'sighup_dumps_octave_core', 'sigquit_dumps_octave_core', 'sigterm_dumps_octave_core'}
    try, feval(f{1}, false); catch, end
  end
end
I = load(inputs_mat);
idx = I.idx(:)';
names = {'COLD_NOT_CONVERGED', 'HEAT_NOT_CONVERGED', 'GAS_NOT_CONVERGED', 'MATPOWER_FAIL', 'NONFINITE_COLD', ...
         'NONFINITE_HEAT', 'NONFINITE_CCHP', 'NONFINITE_ELECTRIC', 'NONFINITE_GAS'};
fid = fopen(out_txt, 'a');
for r = 1:numel(idx)
  t0 = tic;
  rows = struct('P', I.P(r, :), 'Q', I.Q(r, :), 'H', I.H(r, :), 'G', I.G(r, :), 'C', I.C(r, :), ...
                'WT', I.WT(r, :), 'PV', I.PV(r, :));
  try
    cfg = ref_v1_config(profile, 'data_dir', data_dir, 'rows', rows);
    S = ref_v1_engine(cfg);
    w = toc(t0);
    F = S.ref_flags;
    mask = 0;
    rs = strsplit(F.fail_reasons, ',');
    for k = 1:numel(names)
      if any(strcmp(rs, names{k})), mask = mask + 2^(k - 1); end
    end
    head = [idx(r), 0, double(~strcmp(F.status, 'CONVERGED')), double(F.heat_converged), double(F.heat_iter_cap), ...
            double(F.nonfinite_heat), mask, S.Iter_H, S.MAX_mERROR_H, S.HS1_H, S.HS1_H_exact, S.HS2_H, S.CCHP_H, w];
    vec = [S.m_pipeH(:); S.Ts_H(:); S.Tr_H(:); S.dis_power_H(:); S.load_H(:)]';
    fprintf(fid, '%.17g ', [head, vec]);
    fprintf(fid, '\n');
  catch err
    w = toc(t0);
    fprintf(stderr, 'rqa_heat_batch: row %d (%s): %s\n', idx(r), profile, err.message);
    fprintf(fid, '%.17g ', [idx(r), 2, 1, 0, 0, 0, 0, NaN, NaN, NaN, NaN, NaN, NaN, w]);
    fprintf(fid, '\n');
  end
  fflush(fid);
end
fclose(fid);
end
