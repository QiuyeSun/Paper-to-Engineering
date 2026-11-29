% S8 independent implementation check (MATPOWER 8.1 under GNU Octave).
% usage: octave --no-gui --eval "s8_matpower('mp_states.json','s8_matpower.json')"
% For every exported state (A0, Fig.2/Fig.3 grid points):
%  (1) makeJac(fullJac) at OUR converged V/theta, blocks re-indexed to our ordering and
%      compared with our analytic electric blocks J_Ptheta, J_PV, J_Qtheta, J_QV;
%      J_r and its sigma_min recomputed from the MATPOWER blocks;
%  (2) an independent runpf with Q-limit enforcement (pf.enforce_q_lims = 1, all
%      violators at once) from the unswitched case with the same loads (incl. EB power),
%      compared with our voltages and switched set.
function s8_matpower(infile, outfile)
  set(0, 'DefaultFigureVisible', 'off');
  define_constants;
  S = jsondecode(fileread(infile));
  st = S.states;
  if ~iscell(st), st = num2cell(st); end
  out = {};
  for n = 1:numel(st)
    s = st{n};
    mpc = loadcase('case9');
    mpc.gen(:, VG) = s.Vset([1 2 3]);
    mpc.gen(2, PG) = s.Pg(1); mpc.gen(3, PG) = s.Pg(2);
    mpc.bus(:, PD) = s.Pd(:); mpc.bus(:, QD) = s.Qd(:);
    mpc.gen(:, QMAX) = [9999; 48; 48]; mpc.gen(:, QMIN) = [-9999; -300; -300];
    % ---------------- (1) makeJac at our state
    m1 = mpc;
    m1.bus(:, VM) = s.Vm(:); m1.bus(:, VA) = s.Va_deg(:);
    sw = s.switched(:);
    for k = 1:numel(sw)
      b = sw(k); m1.bus(b, BUS_TYPE) = PQ;
      g = find(m1.gen(:, GEN_BUS) == b); m1.gen(g, VG) = s.Vm(b); m1.gen(g, QG) = s.Qfix(k);
    end
    J = makeJac(m1, 1);
    nb = 9; J = full(J);
    j11 = J(1:nb, 1:nb); j12 = J(1:nb, nb+1:end); j21 = J(nb+1:end, 1:nb); j22 = J(nb+1:end, nb+1:end);
    pvpq = s.pvpq(:); pq = s.pq(:);
    JPth = j11(pvpq, pvpq); JPV = j12(pvpq, pq); JQth = j21(pq, pvpq); JQV = j22(pq, pq);
    d = @(A, B) max(abs(A(:) - B(:))) / max(abs(B(:)));
    r.kind = s.kind; r.grid = s.grid;
    r.relmax_JPth = d(JPth, s.JPth); r.relmax_JPV = d(JPV, s.JPV);
    r.relmax_JQth = d(JQth, s.JQth); r.relmax_JQV = d(JQV, s.JQV);
    Jr = JQV - JQth * (JPth \ JPV);
    r.smin_Jr_matpower = min(svd(Jr));
    r.smin_Je_matpower = min(svd([JPth JPV; JQth JQV]));
    r.n_Jr = size(Jr, 1);
    % ---------------- (2) independent runpf with Q limits
    mpopt = mpoption('verbose', 0, 'out.all', 0, 'pf.tol', 1e-11, 'pf.enforce_q_lims', 1);
    [res, ok] = runpf(mpc, mpopt);
    r.runpf_success = ok;
    if ok
      r.runpf_maxdV = max(abs(res.bus(:, VM) - s.Vm(:)));
      r.runpf_maxdVa_deg = max(abs(res.bus(:, VA) - s.Va_deg(:)));
      r.runpf_pq_gens = find(res.bus(res.gen(:, GEN_BUS), BUS_TYPE) == PQ)';
      r.runpf_Pg1 = res.gen(1, PG);
      r.runpf_Qg = res.gen(:, QG)';
    else
      r.runpf_maxdV = NaN; r.runpf_maxdVa_deg = NaN; r.runpf_pq_gens = []; r.runpf_Pg1 = NaN; r.runpf_Qg = [];
    end
    out{end+1} = r;
    printf('%s %.3f  J blocks rel %.1e %.1e %.1e %.1e  smin(Jr)=%.6f  runpf ok=%d dV=%.2e\n', s.kind, s.grid, ...
           r.relmax_JPth, r.relmax_JPV, r.relmax_JQth, r.relmax_JQV, r.smin_Jr_matpower, ok, r.runpf_maxdV);
  end
  fid = fopen(outfile, 'w'); fputs(fid, jsonencode(out)); fclose(fid);
end
