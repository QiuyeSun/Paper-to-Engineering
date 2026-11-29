function vsi_octave_indices(wslist, tmat, out_csv)
% MATPOWER-based cross-check of the 2019 VSI indices on legacy-engine workspaces.
% wslist : text file, each line "<job> <path to legacy_ws.mat>"
% tmat   : vsi_T.mat written by collect.py (M, T_cold, T_heatEBM, T_all, pvpq_bus, pq_bus)
% out_csv: output table
% Jacobian = MATPOWER makeJac (complex-matrix dSbus_dV, Zimmerman Tech. Note 2), reduced form
% [P(pv;pq); Q(pq)] x [theta(pv;pq); V(pq)].  Independent of the numpy polar implementation.
mp = getenv('MATPOWER_ROOT');
addpath(fullfile(mp,'lib'), fullfile(mp,'mips','lib'), fullfile(mp,'mp-opt-model','lib'), fullfile(mp,'mptest','lib'));
T = load(tmat);
fid = fopen(wslist, 'r'); C = textscan(fid, '%s %s'); fclose(fid);
jobs = C{1}; paths = C{2};
fo = fopen(out_csv, 'w');
fprintf(fo, 'job,smin_J_dV,smin_J_VdV,smin_Jr_dV,smin_Jr_VdV,smin_JR0_dV,smin_JR0_VdV,smin_JR_cold_dV,smin_JR_heatEBM_dV,smin_JR_all_dV,smin_JR_ebloc_dV,order_ok\n');
for k = 1:numel(jobs)
  S = load(paths{k}, 'E_results');
  R = S.E_results;
  mpc.baseMVA = R.baseMVA; mpc.bus = R.bus(:,1:13); mpc.gen = R.gen(:,1:21); mpc.branch = R.branch(:,1:13);
  [ref, pv, pq] = bustypes(mpc.bus, mpc.gen);
  order_ok = isequal([pv; pq], T.pvpq_bus(:)) && isequal(pq, T.pq_bus(:));
  J = full(makeJac(mpc));
  nP = numel(pv) + numel(pq); nQ = numel(pq);
  Vq = mpc.bus(pq, 8);
  JV = J; JV(:, nP+1:end) = JV(:, nP+1:end) .* repmat(Vq.', size(J,1), 1);
  r = zeros(1, 10);
  forms = {J, JV};
  for f = 1:2
    A = forms{f};
    J11 = A(1:nP,1:nP); J12 = A(1:nP,nP+1:end); J21 = A(nP+1:end,1:nP); J22 = A(nP+1:end,nP+1:end);
    r(f) = min(svd(A));
    Jr = J22 - J21 * (J11 \ J12);
    r(2+f) = min(svd(Jr));
    Ainv = inv(A);
    T0 = [T.M; eye(nQ)];
    r(4+f) = min(svd(inv(Ainv(nP+1:end,:) * T0)));
    if f == 1
      r(7)  = min(svd(inv(Ainv(nP+1:end,:) * (T0 + T.T_cold))));
      r(8)  = min(svd(inv(Ainv(nP+1:end,:) * (T0 + T.T_heatEBM))));
      r(9)  = min(svd(inv(Ainv(nP+1:end,:) * (T0 + T.T_all))));
      r(10) = min(svd(inv(Ainv(nP+1:end,:) * (T0 + T.T_ebloc))));
    end
  end
  fprintf(fo, '%s,%.15g,%.15g,%.15g,%.15g,%.15g,%.15g,%.15g,%.15g,%.15g,%.15g,%d\n', jobs{k}, ...
          r(1), r(2), r(3), r(4), r(5), r(6), r(7), r(8), r(9), r(10), order_ok);
end
fclose(fo);
end
