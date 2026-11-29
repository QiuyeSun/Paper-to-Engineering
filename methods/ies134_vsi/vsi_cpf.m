function vsi_cpf(base_ws, params_json, out_json)
% Continuation power flow (MATPOWER runcpf) on the ELECTRIC part of the IES134 legacy case.
% Independent nose locator for the ramp directions (derived analysis; legacy runpf has no CPF).
% base_ws    : legacy_ws.mat of the unmodified base run (E_results used as the base case)
% params_json: {"slope_E_cold": dCCHP_E/dlam (MW), "slope_P_EBM": dP_EB/dlam (MW), "k_target": 6,
%               "k_target_lat": 30, "lat_buses": [...]}
% Directions (load factor k = 1 + lam*(k_target-1); constant power factor):
%   A   all electric loads (P2G bus 110 excluded)
%   B   lateral N55 loads only
%   E   A + CCHP_E (bus 111) rising with the co-scaled cold load (legacy control, cold slack)
%   E3  E + EB electric load at buses 79/98 (split 2:1 by capacity) covering the marginal heat
%       (derived control DC-EBM, uncapped stress construct)
%   E3c E with the EB electric load fixed at the configured capacity 2.8 + 1.4 MW (capped DC-EBM;
%       the EB saturates at k ~ 1.11, far below the nose)
% Q-limit sets: none | given (Edata +-50/+-100 Mvar) | cap (assumed capability: WT1+ES7 bus 19
%   +-15.78 Mvar = 48 MW at pf 0.95; CCHP bus 111 +-12.39 Mvar = 20 MW at pf 0.85).
mp = getenv('MATPOWER_ROOT');
addpath(fullfile(mp,'lib'), fullfile(mp,'mips','lib'), fullfile(mp,'mp-opt-model','lib'), fullfile(mp,'mptest','lib'));
addpath(fullfile(fileparts(mfilename('fullpath')), 'octave_shims'));   % dense-eig shim for eigs (see shim header)
P = jsondecode(fileread(params_json));
S = load(base_ws, 'E_results'); R = S.E_results;
base.version = '2'; base.baseMVA = R.baseMVA;
base.bus = R.bus(:,1:13); base.gen = R.gen(:,1:21); base.branch = R.branch(:,1:13);
base.branch(:, 11) = 1;
dirs = {'A','B','E','E3','E3c'}; qsets = {'none','given','cap'};
res = struct('dir', {}, 'qset', {}, 'k_nose', {}, 'max_lam', {}, 'k_V090', {}, 'events', {}, 'Vmin_at_nose', {}, 'success', {});
for d = 1:numel(dirs)
  for q = 1:numel(qsets)
    b = base;
    if strcmp(qsets{q}, 'cap')
      g19 = find(b.gen(:,1) == 19); g111 = find(b.gen(:,1) == 111);
      b.gen(g19, 4) = 15.78; b.gen(g19, 5) = -15.78;
      b.gen(g111, 4) = 12.39; b.gen(g111, 5) = -12.39;
    end
    t = b;
    switch dirs{d}
      case 'B'
        kt = P.k_target_lat; idx = P.lat_buses(:);
      otherwise
        kt = P.k_target; idx = find(b.bus(:,3) ~= 0 | b.bus(:,4) ~= 0); idx = idx(idx ~= 110);
    end
    t.bus(idx, 3) = kt * b.bus(idx, 3); t.bus(idx, 4) = kt * b.bus(idx, 4);
    if strcmp(dirs{d}, 'E3c')   % EB saturated at configured capacity (2.8 + 1.4 MW) from k ~ 1.11 on
      b.bus(79, 3) = base.bus(79, 3) + 2.8; b.bus(98, 3) = base.bus(98, 3) + 1.4;
      t = b; t.bus(idx, 3) = kt * base.bus(idx, 3); t.bus(idx, 4) = kt * base.bus(idx, 4);
      t.bus(79, 3) = t.bus(79, 3) + 2.8; t.bus(98, 3) = t.bus(98, 3) + 1.4;
    end
    if any(strcmp(dirs{d}, {'E','E3','E3c'}))
      g = find(t.gen(:,1) == 111);
      t.gen(g, 2) = b.gen(g, 2) + (kt - 1) * P.slope_E_cold;
    end
    if strcmp(dirs{d}, 'E3')
      t.bus(79, 3) = t.bus(79, 3) + (2/3) * (kt - 1) * P.slope_P_EBM;
      t.bus(98, 3) = t.bus(98, 3) + (1/3) * (kt - 1) * P.slope_P_EBM;
    end
    mpopt = mpoption('out.all', 0, 'verbose', 0, 'cpf.stop_at', 'NOSE', 'cpf.step', 0.02, ...
                     'cpf.adapt_step', 1, 'cpf.step_min', 1e-5, 'cpf.step_max', 0.05, ...
                     'cpf.enforce_q_lims', double(~strcmp(qsets{q}, 'none')));
    try
      r = runcpf(b, t, mpopt);
      lam = r.cpf.lam; Vm = abs(r.cpf.V);
      Vmin = min(Vm, [], 1);
      ml = r.cpf.max_lam;
      kv = NaN;
      i = find(Vmin < 0.9, 1);
      if ~isempty(i) && i > 1
        kv = 1 + (kt - 1) * interp1(Vmin(i-1:i), lam(i-1:i), 0.9);
      end
      ev = {};
      if isfield(r.cpf, 'events')
        for e = 1:numel(r.cpf.events)
          ev{end+1} = sprintf('%s@k=%.4f:%s', r.cpf.events(e).name, 1 + (kt-1)*r.cpf.lam(min(r.cpf.events(e).k + 1, numel(r.cpf.lam))), r.cpf.events(e).msg);
        end
      end
      [~, inose] = max(lam);
      res(end+1) = struct('dir', dirs{d}, 'qset', qsets{q}, 'k_nose', 1 + (kt - 1) * ml, 'max_lam', ml, ...
                          'k_V090', kv, 'events', {ev}, 'Vmin_at_nose', Vmin(inose), 'success', r.success);
    catch err
      res(end+1) = struct('dir', dirs{d}, 'qset', qsets{q}, 'k_nose', NaN, 'max_lam', NaN, 'k_V090', NaN, ...
                          'events', {{err.message}}, 'Vmin_at_nose', NaN, 'success', 0);
    end
  end
end
fid = fopen(out_json, 'w'); fprintf(fid, '%s', jsonencode(res)); fclose(fid);
end
