function S = ref_v1_engine(cfg)
%REF_V1_ENGINE  IES-134 multi-energy flow, reference engine ref-v1 (derived from legacy MAIN.m).
%   S = ref_v1_engine(cfg) runs the one-pass chain of the legacy Demo (legacy/demo_mef/MAIN.m, numerical
%   section L1-646): cold -> heat -> CCHP -> electric -> P2G -> gas, as a function. S holds the workspace
%   variables under their legacy names (so the evaluator and the scan tools read it unchanged) plus
%   S.ref_flags (execution guards and validity flags) and S.ref_meta (configuration record).
%
%   cfg = ref_v1_config(profile, ...). Every deviation from MAIN.m is a registered patch (PATCHES.txt,
%   ref_v1_patches.m) switched by cfg.patch.<ID>; '[Lnnn]' comments give the MAIN.m line it replaces.
%   With every patch off (profile 'asis') the arithmetic is that of MAIN.m; the loops are rewritten
%   from O(nodes x mixing nodes x pipes) to O(pipes) with the same operation order per matrix entry.
if nargin < 1 || isempty(cfg), cfg = ref_v1_config('legacy'); end
t_engine = tic;
here = pwd;
wstate = warning();
warning('off', 'Octave:singular-matrix');          % singular steps are recorded as rcond, not printed
warning('off', 'Octave:nearly-singular-matrix');
cd(cfg.data_dir);
try
  S = engine_body(cfg);
catch err
  cd(here); warning(wstate);
  rethrow(err);
end
cd(here); warning(wstate);
S.ref_meta.wall_s = toc(t_engine);
end

% =====================================================================================================
function S = engine_body(cfg)
P = cfg.patch;
abc = cfg.abc;
zg = cfg.zg;
meta = struct('engine', cfg.engine, 'profile', cfg.profile, 'abc', abc, 'data_dir', cfg.data_dir);
meta.engine_sha256 = engine_hash();
meta.classes = cfg.classes;
pid = fieldnames(P);
meta.patches_on = pid(cellfun(@(f) P.(f), pid))';
meta.tol = cfg.tol; meta.cap = cfg.cap; meta.zg = zg;
if ~isfield(cfg, 'nstop_report'), cfg.nstop_report = true; end
meta.nstop_report = logical(cfg.nstop_report);
meta.rows_overridden = intersect(fieldnames(cfg.rows)', {'P', 'Q', 'H', 'G', 'C', 'WT', 'PV'});

[EB, GB, TS, EC] = EB_GB_TS_EC();                                                        % [L7]
[EB, GB, TS, EC] = apply_devices(EB, GB, TS, EC, cfg.dev);
kgs = 0.278;                                       % t/h -> kg/s in the pipe exponent [L77, L195]
if P.M36, kgs = 1/3.6; end
meta.kgs = kgs;
meta.A14_table_equals_main = isequal(EB(:, 1)', [77 95]) && isequal(EB(:, 2)', [79 98]) && ...
    isequal(TS(:, 1)', [77 95]) && isequal(EC(:, 1)', [6 7]) && isequal(EC(:, 2)', [60 107]);

%% cold  [L8-109]
[nodeC, pipeC, time_cload] = Cdata;
time_cload = override_row(time_cload, abc, cfg.rows, 'C');
rou_C = 1000; cp = 4.186; K_C = 0.5; alpha_C = 0.3;
nodeC(6:9, 3) = time_cload(abc, :)';                                                      % [L18]
Cnode_num = size(nodeC, 1);
type_C = nodeC(:, 2);
Set_source_C = find(type_C == 2 | type_C == 1);
Set_Load_C = find(type_C == 4);
Ta_C = -5;
Ts_C = 7*ones(Cnode_num, 1); Tr_C = 12*ones(Cnode_num, 1); To_C = 12*ones(Cnode_num, 1);
load_C = nodeC(:, 3);
supply_C = nodeC(:, 4);
if P.A14
  supply_C = supply_C + accumarray(EC(:, 1), EC(:, 3), [Cnode_num 1]);
else
  supply_C([6 7]) = EC(:, 3);                                                             % [L31]
end
cload_C = load_C - supply_C;
Cpipe_num = size(pipeC, 1);
fn_C = pipeC(:, 2); tn_C = pipeC(:, 3); L_C = pipeC(:, 4); D_C = pipeC(:, 5); U_C = pipeC(:, 6);
m_pipeC = 0.01*ones(Cpipe_num, 1);
A_C = incidence(Cnode_num, fn_C, tn_C);                                                   % [L43-52]
AR_C = A_C(2:Cnode_num, :);
Tol_ERROR_C = cfg.tol.C;
lambda_C = 0.11*(K_C./D_C).^0.25;                                                          % [L64]
S_C = 6.25e-2*lambda_C/rou_C./((D_C/1000).^5).*L_C*(1+alpha_C)/1000;                      % [L65]
cold_nonfinite = false;
for Iter_C = 1:cfg.cap.C                                                                  % [L56]
  m0_C = m_pipeC;
  m_Cload = cload_C(2:end)*1000*3.6/cp./(Tr_C(2:end) - Ts_C(2:end));
  mG = m_pipeC;
  if P.ZG && P.NDC, mG(abs(mG) < zg) = zg; end   % undamped tree flows can be exactly 0
  G_C = diag(1./(S_C.*mG));                                                               % [L66]
  Y_C = AR_C*G_C*AR_C';
  AP_C = inv(Y_C)*m_Cload;
  BP_C = AR_C'*AP_C;
  m_pipeC = G_C*BP_C;
  mT = m_pipeC;
  if P.ZG && P.NDC, mT(abs(mT) < zg) = zg; end
  fai_C = -U_C*pi.*D_C/1000.*L_C/(cp*1000)./(mT*kgs);                                     % [L77]
  Fai_C = exp(fai_C);
  Ts_C(1) = 7;
  for i = 1:Cpipe_num
    Ts_C(tn_C(i)) = (Ts_C(fn_C(i)) - Ta_C)*Fai_C(i) + Ta_C;
  end
  Tr_C(Set_Load_C) = 12;
  mixrnode_C = [4 3 1];
  for i = 1:Cpipe_num
    if ~ismember(fn_C(i), mixrnode_C)
      Tr_C(fn_C(i)) = (Tr_C(tn_C(i)) - Ta_C)*Fai_C(i) + Ta_C;
    end
  end
  Tr_C(4) = (((Tr_C(5)-Ta_C)*Fai_C(4)+Ta_C)*m_pipeC(4)+((Tr_C(8)-Ta_C)*Fai_C(7)+Ta_C)*m_pipeC(7))/(m_pipeC(4)+m_pipeC(7));
  Tr_C(3) = (((Tr_C(4)-Ta_C)*Fai_C(3)+Ta_C)*m_pipeC(3)+((Tr_C(7)-Ta_C)*Fai_C(6)+Ta_C)*m_pipeC(6))/(m_pipeC(3)+m_pipeC(6));
  Tr_C(1) = (((Tr_C(2)-Ta_C)*Fai_C(1)+Ta_C)*m_pipeC(1)+((Tr_C(3)-Ta_C)*Fai_C(2)+Ta_C)*m_pipeC(2))/(m_pipeC(1)+m_pipeC(2));
  dm_C = abs(m_pipeC - m0_C);                                                             % [L98-100]
  if ~P.NDC
    m_pipeC = (m_pipeC + m0_C)/2;                                                         % [L101]
  end
  MAX_mERROR_C = max(dm_C);
  if P.G18 && (any(~isfinite(dm_C)) || any(~isfinite(Ts_C)) || any(~isfinite(Tr_C)))
    cold_nonfinite = true; break
  end
  if MAX_mERROR_C <= Tol_ERROR_C
    break
  end
end
CCHP_C = (m_pipeC(1) + m_pipeC(2))*cp*(Tr_C(1) - Ts_C(1))/3.6/1000;                       % [L109]

%% heat  [L111-412]
[nodeH, pipeH, time_hload] = Hdata;
time_hload = override_row(time_hload, abc, cfg.rows, 'H');
rou_H = 943; cp = 4.186; K_H = 0.5; alpha_H = 0.3;
hs2_substituted = false;
if ~P.M1516 && nodeH(51, 4) == 0                                                          % [L119-121] DI-15
  nodeH(51, 4) = 0.114; hs2_substituted = true;
end
nodeH(52:103, 3) = time_hload(abc, :)';                                                   % [L123]
Hnode_num = size(nodeH, 1);
type_H = nodeH(:, 2);
heat_demoted_sources = [];
if P.M1516
  heat_demoted_sources = find(type_H == 2 & nodeH(:, 4) == 0);
  type_H(heat_demoted_sources) = 3;
end
Set_source_H = find(type_H == 2 | type_H == 1);
Set_Load_H = find(type_H == 4);
Ta_H = Ta_C;
load_H = nodeH(:, 3);
supply_H = nodeH(:, 4);
dis_power_H = nodeH(:, 5);
if P.A14
  dis_power_H = dis_power_H + accumarray([EB(:, 1); TS(:, 1)], [EB(:, 3); TS(:, 2)], [Hnode_num 1]);
else
  dis_power_H([77 95]) = EB(:, 3) + TS(:, 2);                                             % [L137]
end
if P.A12
  dis_power_H = dis_power_H + accumarray(GB(:, 1), GB(:, 3), [Hnode_num 1]);
else
  dis_power_H([82 91 58]) = GB(:, 3);                                                     % [L138] DI-12
end
cload_H = load_H - supply_H - dis_power_H;
Hpipe_num = size(pipeH, 1);
fn_H = pipeH(:, 2); tn_H = pipeH(:, 3); L_H = pipeH(:, 4); D_H = pipeH(:, 5); U_H = pipeH(:, 6);
Tol_ERROR_H = cfg.tol.H;

% MH1: source-free, zero-demand sub-networks hanging on a bridge carry exactly zero flow
heat_keep_nodes = (1:Hnode_num)'; heat_keep_pipes = (1:Hpipe_num)';
heat_pruned_nodes = zeros(0, 1); heat_pruned_pipes = zeros(0, 1);
if P.MH1
  active = false(Hnode_num, 1);
  active(Set_source_H) = true;
  active(cload_H ~= 0) = true;
  [heat_pruned_nodes, heat_pruned_pipes] = mh1_prune(Hnode_num, fn_H, tn_H, 1, active);
  heat_keep_nodes(heat_pruned_nodes) = [];
  heat_keep_pipes(heat_pruned_pipes) = [];
end
newidx = zeros(Hnode_num, 1);
newidx(heat_keep_nodes) = 1:numel(heat_keep_nodes);
src_r = newidx(Set_source_H); src_r = src_r(src_r > 0);
ld_r = newidx(Set_Load_H);    ld_r = ld_r(ld_r > 0);
hp = heat_keep_pipes;
HR = heat_loop(numel(heat_keep_nodes), newidx(fn_H(hp)), newidx(tn_H(hp)), L_H(hp), D_H(hp), U_H(hp), ...
               cload_H(heat_keep_nodes), src_r, ld_r, rou_H, cp, K_H, alpha_H, Ta_H, kgs, cfg, P);
Iter_H = HR.iter; MAX_mERROR_H = HR.maxerr;
m_pipeH = zeros(Hpipe_num, 1);  m_pipeH(hp) = HR.m;          % current orientation
Rfn_H = fn_H; Rtn_H = tn_H;
Rfn_H(hp) = heat_keep_nodes(HR.Rfn); Rtn_H(hp) = heat_keep_nodes(HR.Rtn);
Ts_H = nan(Hnode_num, 1); Tr_H = nan(Hnode_num, 1);         % relative to Ta; NaN = stagnant (MH1)
Ts_H(heat_keep_nodes) = HR.Ts; Tr_H(heat_keep_nodes) = HR.Tr;

HS1_H = (m_pipeH(1) - m_pipeH(104))*cp*(Ts_H(1) - Tr_H(1))/3.6/1000;                      % [L391]
HS1_H_main_formula = HS1_H;
Ts_H = Ts_H + Ta_H;
Tr_H = Tr_H + Ta_H;
HS2_H = nodeH(51, 4);
if ~P.M1516 && HS2_H == 0.114                                                             % [L394-401] DI-15
  Ts_H(51) = 0; Tr_H(51) = 0; HS1_H = HS1_H + 0.114; HS2_H = 0; m_pipeH(48) = 0;
end
CCHP_H = nodeH(104, 4);
if ~P.M1516 && CCHP_H == 0                                                                % [L402-407] DI-16
  Ts_H(104) = 0; Tr_H(104) = 0; m_pipeH(104) = 0;
end
flip = Rfn_H ~= fn_H;                                                                     % [L408-412]
m_pipeH(flip) = -m_pipeH(flip);
heat_pipes_reversed = find(m_pipeH < 0)';
legacy_zeroed = ~P.M1516 && (hs2_substituted || CCHP_H == 0);   % DI-15/16 wrote T = 0 at nodes 51/104
[Q_loss_H_sup, Q_loss_H_ret, HS1_exact, HS1_nodal_restored] = heat_accounting(m_pipeH, fn_H, tn_H, Ts_H, Tr_H, ...
    L_H, D_H, U_H, cp, Ta_H, kgs);
if P.R11
  HS1_H = HS1_exact + 0.114*hs2_substituted;     % the legacy DI-15 relabelling is kept where it applies
elseif P.RHF8
  HS1_H = HS1_nodal_restored + 0.114*hs2_substituted;
end

%% cchp  [L414-430]
COP_C = 1.2;
CCHP_QC = CCHP_C/COP_C;
eta_H_CCHP = 0.9;
CCHP_QH = CCHP_H/eta_H_CCHP;
eta_Q = 0.5;
CCHP_QW = CCHP_QC + CCHP_QH;
CCHP_QT = CCHP_QW/eta_Q;
eta_cchp_E = 0.4;
CCHP_E = CCHP_QT*eta_cchp_E;
LHV_G = 9.97;
CCHP_G = CCHP_QT*1000/LHV_G;

%% electric  [L432-460]
E_data = loadcase('Edata');
[WT, Time_WT, PV, Time_PV, ES, P2G] = WT_PV_ES_P2G();
Time_WT = override_row(Time_WT, abc, cfg.rows, 'WT');
Time_PV = override_row(Time_PV, abc, cfg.rows, 'PV');
Pd_static = E_data.bus(52:109, 3); Qd_static = E_data.bus(52:109, 4);
E_data.timeloadP = override_row(E_data.timeloadP, abc, cfg.rows, 'P');
E_data.timeloadQ = override_row(E_data.timeloadQ, abc, cfg.rows, 'Q');
q_rule = cfg.q_rule;
if strcmp(q_rule, 'auto')
  if P.MQ && isfield(cfg.rows, 'P'), q_rule = 'static_ratio'; else, q_rule = 'timeloadQ'; end
end
if strcmp(q_rule, 'static_ratio')
  ratio = zeros(size(Pd_static));
  nz = Pd_static ~= 0;
  ratio(nz) = Qd_static(nz)./Pd_static(nz);
  q_new = E_data.timeloadP(abc, :).*ratio';
  meta.q_rule_max_change = max(abs(q_new - E_data.timeloadQ(abc, :)));
  E_data.timeloadQ(abc, :) = q_new;
elseif ~strcmp(q_rule, 'timeloadQ')
  error('ref_v1_engine: unknown q_rule %s', q_rule);
end
meta.q_rule = q_rule;
meta.topology = 'DEMO';
if P.MTOPO                                                         % DI-01/02: configuration workbook (CFG)
  assert(isequal(E_data.branch(107, 1:2), [55 107]) && isequal(E_data.branch(108, 1:2), [21 108]) && ...
         isequal(E_data.branch(109, 1:2), [20 109]), 'MTOPO: unexpected Demo branch rows 107-109');
  E_data.branch(107, 1) = 22; E_data.branch(108, 1) = 20; E_data.branch(109, 1) = 21;
  meta.topology = 'CFG';
end
WT(:, 2) = Time_WT(abc, :)';                                                              % [L435]
PV(:, 2) = Time_PV(abc, :)';
E_data.bus(52:109, 3) = E_data.timeloadP(abc, :)';
E_data.bus(52:109, 4) = E_data.timeloadQ(abc, :)';
E_data.gen(2, 2) = CCHP_E;                                                                % [L441-447]
E_data.gen(3:7, 2) = WT(:, 2);
E_data.gen(8:22, 2) = PV(:, 2);
E_data.gen(23:26, 2) = ES(3:6, 2);
E_data.gen(3, 2) = E_data.gen(3, 2) + ES(7, 2);
E_data.gen(4, 2) = E_data.gen(4, 2) + ES(1, 2);
E_data.gen(7, 2) = E_data.gen(7, 2) + ES(2, 2);
Ebus_num = size(E_data.bus, 1);
if P.A14
  E_data.bus(:, 3) = E_data.bus(:, 3) + accumarray([EB(:, 2); EC(:, 2)], [EB(:, 4); EC(:, 4)], [Ebus_num 1]);
  E_data.bus(P2G(1, 1), 3) = P2G(1, 3);
else
  E_data.bus([79 98], 3) = E_data.bus([79 98], 3) + EB(:, 4);                             % [L451-453]
  E_data.bus([60 107], 3) = E_data.bus([60 107], 3) + EC(:, 4);
  E_data.bus(110, 3) = P2G(1, 3);
end
Ebranch_num = size(E_data.branch, 1);
Egen_num = size(E_data.gen, 1);
shut = mpoption('VERBOSE', 0, 'OUT_ALL', 0);                                              % [L458]
if P.NPF                                           % NR mismatch tolerance consistent with the T2 gates
  shut = mpoption(shut, 'pf.tol', cfg.pf_tol);
end
meta.pf_tol = shut.pf.tol;
if P.G18 || P.NPF
  E_results = runpf(E_data, shut);                 % DI-18: the option set is now passed (quiet)
else
  E_results = runpf(E_data);                                                              % [L460]
end

%% P2G  [L462-466]
if P.A14
  P2G_E = E_data.bus(P2G(1, 1), 3);
else
  P2G_E = E_data.bus(110, 3);
end
eta_P2G = 0.56;
P2G_G = P2G_E*1000*eta_P2G/LHV_G;

%% gas  [L475-551]
[nodeG, pipeG, time_gload] = Gdata;
time_gload = override_row(time_gload, abc, cfg.rows, 'G');
P_GS = 300; rouG = 0.71465; uG = 1.5e-5; K_G = 0.15; T0 = 273.15; TG = 285.15;
nodeG(49:98, 2) = time_gload(abc, :)';
Gnode_num = size(nodeG, 1);
if P.A14
  nodeG(P2G(1, 2), 3) = P2G_G;
else
  nodeG(99, 3) = P2G_G;                                                                   % [L487]
end
nodeG(100, 2) = CCHP_G;
load_G = nodeG(:, 2);
if P.A12
  load_G = load_G + accumarray(GB(:, 2), GB(:, 4), [Gnode_num 1]);
else
  load_G([78 87 55]) = load_G([78 87 55]) + GB(:, 4);                                     % [L490] DI-12
end
supply_G = nodeG(:, 3);
if P.A13
  f_loadG = load_G(2:end) - supply_G(2:end);
else
  f_loadG = nodeG(2:end, 2) - nodeG(2:end, 3);                                            % [L492] DI-13
end
Gpipe_num = size(pipeG, 1);
fn_G = pipeG(:, 2); tn_G = pipeG(:, 3); L_G = pipeG(:, 4); D_G = pipeG(:, 5);
A_G = incidence(Gnode_num, fn_G, tn_G);
AR_G = A_G(2:Gnode_num, :);
f_pipeG = 100*ones(Gpipe_num, 1);
I_ERROR_G = 1;
Tol_ERROR_G = cfg.tol.G;
Iter_G = 1;
gas_nonfinite = false; gas_iter_cap = false;
while I_ERROR_G >= Tol_ERROR_G                                                            % [L522]
  if Iter_G > cfg.cap.G
    gas_iter_cap = true; break
  end
  f0_G = f_pipeG;
  fa_G = abs(f_pipeG);
  if P.ZG                                          % zero-load gas leaves: |f| -> 0 makes G -> Inf (noise
    fa_G(fa_G < cfg.zg_gas) = cfg.zg_gas;          % floor in inv(Y_G)); floor the flow in Re and G only
  end
  v_G = abs(fa_G./(3600*pi*(D_G/2/1000).^2));
  if P.M20
    Re = D_G.*v_G/(1000*uG);
  else
    Re = D_G.*v_G*rouG/(1000*uG);                                                         % [L527] DI-20
  end
  lambda_G = 0.11*(K_G./D_G + 68./Re).^0.25;
  S_G = 1.27e+10*lambda_G*rouG./(D_G.^5).*L_G/1000*TG/T0;
  G_G = diag(1./(S_G.*fa_G));
  Y_G = AR_G*G_G*AR_G';
  AP_G = inv(Y_G)*f_loadG;
  BP_G = AR_G'*AP_G;
  f_pipeG = G_G*BP_G;
  f_pipeG = (f_pipeG + f0_G)/2;
  ERROR_G = abs(f_pipeG - f0_G);
  I_ERROR_G = max(ERROR_G);
  Iter_G = Iter_G + 1;
  if P.G18 && any(~isfinite(ERROR_G))
    gas_nonfinite = true; break
  end
end
if P.M21                                                           % DI-21: GB 50028 p^2 law in absolute kPa
  P_atm = 101.325;
  P_GS_abs = P_GS + P_atm;
  Pnode_G_abs = [P_GS_abs; sqrt(P_GS_abs^2 - AP_G)];
  Pnode_G = Pnode_G_abs - P_atm;                                   % reported gauge
  meta.gas_pressure_basis = 'absolute in the law, gauge reported (P_atm 101.325 kPa)';
else
  Pnode_G = [P_GS; sqrt(P_GS^2 - AP_G)];                                                  % [L547-551]
  meta.gas_pressure_basis = 'legacy (P_GS used directly in the law)';
end

%% variable collation  [L553-646]
Vbus_E = E_results.bus(:, 8);
Abus_E = E_results.bus(:, 9);
In_MW_branch_E = E_results.branch(:, 14);
In_Mvar_branch_E = E_results.branch(:, 15);
Out_MW_branch_E = E_results.branch(:, 16);
Out_Mvar_branch_E = E_results.branch(:, 17);
DS_P_E = E_results.gen(1, 2);
DS_Q_E = E_results.gen(1, 3);
if P.R07                                       % DI-07: gen 2 = CCHP (bus 111), gen 3 = WT1+ES7 (bus 19)
  assert(E_results.gen(2, 1) == 111 && E_results.gen(3, 1) == 19, 'R07: unexpected generator rows');
  CCHP_P_E = E_results.gen(2, 2);
  CCHP_Q_E = E_results.gen(2, 3);
  WT1ES7_P_E = E_results.gen(3, 2);
  WT1ES7_Q_E = E_results.gen(3, 3);
  WT1_P_E = WT(1, 2);                          % device share of gen 3; its Q is not attributable (R08)
  WT1_Q_E = NaN;
else
  WT1_P_E = E_results.gen(2, 2);                                                          % [L565-568]
  WT1_Q_E = E_results.gen(2, 3);
  CCHP_P_E = E_results.gen(3, 2);
  CCHP_Q_E = E_results.gen(3, 3);
end
Results_E_bus = zeros(Ebus_num, 7);
Results_E_bus(:, 1) = E_results.bus(:, 1);
Results_E_bus(:, 2) = E_results.bus(:, 8);
Results_E_bus(:, 3) = E_results.bus(:, 9);
for i = 1:Egen_num
  if P.R08
    Results_E_bus(E_results.gen(i, 1), 4:5) = Results_E_bus(E_results.gen(i, 1), 4:5) + E_results.gen(i, 2:3);
  else
    Results_E_bus(E_results.gen(i, 1), 4) = E_results.gen(i, 2);                          % [L574-577]
    Results_E_bus(E_results.gen(i, 1), 5) = E_results.gen(i, 3);
  end
end
Results_E_bus(:, 6) = E_results.bus(:, 3);
Results_E_bus(:, 7) = E_results.bus(:, 4);
if P.R08
  [Results_E_dev, Results_E_dev_names] = device_table(E_results, WT, PV, ES, EB, EC, P2G);
end
Results_E_branch = zeros(Ebranch_num, 9);
Results_E_branch(:, 1) = 1:Ebranch_num;
Results_E_branch(:, 2) = E_results.branch(:, 1);
Results_E_branch(:, 3) = E_results.branch(:, 2);
Results_E_branch(:, 4) = E_results.branch(:, 14);
Results_E_branch(:, 5) = E_results.branch(:, 15);
Results_E_branch(:, 6) = E_results.branch(:, 16);
Results_E_branch(:, 7) = E_results.branch(:, 17);
Results_E_branch(:, 8) = abs(E_results.branch(:, 14) + E_results.branch(:, 16));
Results_E_branch(:, 9) = abs(E_results.branch(:, 15) + E_results.branch(:, 17));
% gas
GS1_G = f_pipeG(1) + f_pipeG(103);                                                        % [L593]
supply_G(1) = GS1_G;
Results_G_node = [(1:Gnode_num)', Pnode_G, supply_G, load_G];
Results_G_pipe = [(1:Gpipe_num)', fn_G, tn_G, f_pipeG];
% heat
supply_H(1) = HS1_H;
supply_H(51) = HS2_H;
Results_H_node = [(1:Hnode_num)', Ts_H, Tr_H, supply_H + dis_power_H, load_H];
if P.R09                                       % DI-09: pipe-end temperatures, supply + return, per pipe
  Q_loss_H = Q_loss_H_sup + Q_loss_H_ret;
else
  Q_loss_H = zeros(Hpipe_num, 1);                                                         % [L623-625]
  for i = 1:Hpipe_num
    Q_loss_H(i) = (abs(Ts_H(fn_H(i))-Ts_H(tn_H(i)))+abs(Ts_H(fn_H(i))-Ts_H(tn_H(i))))*abs(m_pipeH(i))*cp/3.6/1000;
  end
end
Results_H_pipe = [(1:Hpipe_num)', fn_H, tn_H, m_pipeH, Q_loss_H];
% cold
supply_C(1) = CCHP_C;
Results_C_node = [(1:Cnode_num)', Ts_C, Tr_C, supply_C, load_C];
if P.R10                                       % DI-10: signed; positive = cooling lost to the ground
  [cs, cr] = heat_accounting(m_pipeC, fn_C, tn_C, Ts_C, Tr_C, L_C, D_C, U_C, cp, Ta_C, kgs);
  Q_loss_C = -(cs + cr);
else
  Q_loss_C = zeros(Cpipe_num, 1);                                                         % [L643-645]
  for i = 1:Cpipe_num
    Q_loss_C(i) = abs(Ts_C(fn_C(i))-Ts_C(tn_C(i))+abs(Tr_C(tn_C(i))-Tr_C(fn_C(i))))*m_pipeC(i)*cp/3.6/1000;
  end
end
Results_C_pipe = [(1:Cpipe_num)', fn_C, tn_C, m_pipeC, Q_loss_C];

%% guards and validity flags (written only; they never change a converged path)
F = struct();
F.cold_converged = MAX_mERROR_C <= Tol_ERROR_C;
F.heat_converged = HR.converged;
F.gas_converged = I_ERROR_G < Tol_ERROR_G && ~gas_nonfinite;
F.cold_iter_cap = ~F.cold_converged && ~cold_nonfinite;
F.heat_iter_cap = HR.cap_hit;
F.gas_iter_cap = gas_iter_cap;
F.runpf_success = double(E_results.success);
F.runpf_iterations = double(E_results.iterations);
actH = true(Hnode_num, 1); actH(heat_pruned_nodes) = false;
if legacy_zeroed, actH([51 104]) = actH([51 104]) & ~(Ts_H([51 104]) == 0); end
F.nonfinite_cold = bad({m_pipeC, Ts_C, Tr_C, CCHP_C});
F.nonfinite_heat = bad({m_pipeH, Ts_H(actH), Tr_H(actH), HS1_H});
F.nonfinite_cchp = bad({CCHP_E, CCHP_G, CCHP_QT});
F.nonfinite_electric = bad({E_results.bus(:, 8:9), E_results.gen(:, 2:3), E_results.branch(:, 14:17)});
F.nonfinite_gas = bad({f_pipeG, Pnode_G, GS1_G});
F.heat_n_pruned_nodes = numel(heat_pruned_nodes);
F.heat_n_pruned_pipes = numel(heat_pruned_pipes);
F.heat_demoted_sources = numel(heat_demoted_sources);
F.heat_zg_iterations = HR.zg_iterations;
F.heat_zero_inflow_supply = HR.zero_in_s;
F.heat_zero_inflow_return = HR.zero_in_r;
F.heat_min_G = HR.minG; F.heat_omega_min = HR.omega_min; F.heat_m_damped_gap = HR.m_damped_gap;
F.heat_min_rcond_Y = HR.rc_Y; F.heat_min_rcond_Cs = HR.rc_Cs; F.heat_min_rcond_Cr = HR.rc_Cr;
F.heat_n_reversed = numel(heat_pipes_reversed);
F.hs1_negative = HS1_H < 0;
F.net_injection_load_nodes = sum(cload_H(Set_Load_H) < 0);
% cold network: fixed orientation and hard-coded mixing rows (MAIN.m L82-105). A reversed pipe flow makes
% Fai > 1 and the reported temperatures are not a solution; a cold load node with net injection (EC supply
% above its load) is not an admissible dispatch. Both are flags here, never silent (review finding 7).
F.cold_n_reversed = sum(m_pipeC < -zg);
F.cold_net_injection_load_nodes = sum(cload_C(Set_Load_C) < 0);
F.dispatch_invalid = F.hs1_negative || F.net_injection_load_nodes > 0 || F.cold_net_injection_load_nodes > 0;
% DI-15/16 legacy substitutions (patch M1516 off): HS2 = 0 solved with 0.114 MW injected at N51 and
% reported as HS1 + 0.114; CCHP_H = 0 zeroed post hoc. The solved state then belongs to changed given
% powers: validity DERIVED_INPUT (review finding 6). Unreachable with the Demo and dataset rows.
F.legacy_input_substitution = legacy_zeroed;
F.hs2_substituted = hs2_substituted;
reasons = {};
if ~F.cold_converged, reasons{end+1} = 'COLD_NOT_CONVERGED'; end
if ~F.heat_converged, reasons{end+1} = 'HEAT_NOT_CONVERGED'; end
if ~F.gas_converged, reasons{end+1} = 'GAS_NOT_CONVERGED'; end
if F.runpf_success ~= 1, reasons{end+1} = 'MATPOWER_FAIL'; end
if F.cold_n_reversed > 0, reasons{end+1} = 'COLD_REVERSED_FLOW'; end
nf = {'cold', 'heat', 'cchp', 'electric', 'gas'};
for k = 1:numel(nf)
  if F.(['nonfinite_' nf{k}]), reasons{end+1} = ['NONFINITE_' upper(nf{k})]; end
end
if isempty(reasons)
  F.status = 'CONVERGED';
  % VALID = solved and admissible under the fixed dispatch (heat slack HS1 >= 0, no net injection at load
  % nodes). It does not test the T3 operating limits of cases/gates_v1.yaml (limits are census columns).
  if F.legacy_input_substitution
    F.validity = 'DERIVED_INPUT';
  elseif F.dispatch_invalid
    F.validity = 'DISPATCH_INVALID';
  else
    F.validity = 'VALID';
  end
else
  F.status = 'FAILED';
  F.validity = '';
end
F.fail_reasons = strjoin(reasons, ',');
ref_flags = F;
ref_meta = meta;
HS1_H_exact = HS1_exact; HS1_H_nodal_restored = HS1_nodal_restored;
heat_rev_hist = HR.nrev_hist; heat_dm_hist = HR.dm_hist; heat_dT_hist = HR.dT_hist; heat_dT_last = HR.dT;

clear F meta HR P cfg reasons nf k i hp mG mT active newidx src_r ld_r flip cs cr nz ratio q_new zg kgs ...
      Pd_static Qd_static wstate
vars = who;
S = struct();
for k = 1:numel(vars)
  S.(vars{k}) = eval(vars{k});
end
end

% =====================================================================================================
function H = heat_loop(n, fn, tn, L, D, U, cload, src, ld, rou, cp, K, alpha, Ta, kgs, cfg, P)
%HEAT_LOOP  MAIN.m L150-389 on a (possibly MH1-reduced) heat network whose node 1 is the slack.
zg = cfg.zg;
np = numel(fn);
issrc = false(n, 1); issrc(src) = true;
isld = false(n, 1); isld(ld) = true;
Ts = 120*ones(n, 1) - Ta;                                                                 % [L131-133]
Tr = 70*ones(n, 1) - Ta;
To_rel = 70 - Ta;
Rfn = fn; Rtn = tn;
m = 0.01*ones(np, 1);                                                                     % [L150]
lambda = 0.11*(K./D).^0.25;                                                               % [L181]
Sh = 6.25e-2*lambda/rou./((D/1000).^5).*L*(1+alpha)/1000;                                 % [L182]
H = struct('converged', false, 'cap_hit', false, 'nonfinite', false, 'zg_iterations', 0, ...
           'zero_in_s', 0, 'zero_in_r', 0, 'minG', Inf, 'rc_Y', Inf, 'rc_Cs', Inf, 'rc_Cr', Inf, 'm_damped_gap', 0);
H.nrev_hist = zeros(1, 0); H.dm_hist = zeros(1, 0); H.dT_hist = zeros(1, 0);
maxerr = Inf; dT = Inf;
omega = 0.5; omegaT = 1; nstall = 0;              % flow / temperature relaxation (MAIN.m: 0.5 / 1), NREL
H.omega_min = omega;
for it = 1:cfg.cap.H                                                                      % [L153]
  m0 = m;
  mload = cload(2:end)*1000*3.6/cp./(Ts(2:end) - Tr(2:end));                              % [L156]
  flip = m < 0;                                                                           % [L158-165]
  if any(flip)
    t = Rfn(flip); Rfn(flip) = Rtn(flip); Rtn(flip) = t;
    if P.N04                                       % DI-17: the flow is re-expressed in the new orientation
      m(flip) = -m(flip); m0(flip) = -m0(flip);
    end
  end
  NA = incidence(n, Rfn, Rtn);                                                            % [L166-175]
  AR = NA(2:n, :);
  mG = m;
  if P.ZG
    small = abs(mG) < zg;
    if any(small), mG(small) = zg; H.zg_iterations = H.zg_iterations + 1; end
  end
  G = diag(1./(Sh.*mG));                                                                  % [L183]
  H.minG = min(H.minG, min(diag(G)));
  Y = AR*G*AR';                                                                           % [L185-188]
  H.rc_Y = min(H.rc_Y, rcond(Y));
  AP = inv(Y)*mload;
  BP = AR'*AP;
  m = G*BP;
  if P.N17B                                        % DI-17b: no reversed flow enters the thermal step
    flip = m < 0;
    if any(flip)
      t = Rfn(flip); Rfn(flip) = Rtn(flip); Rtn(flip) = t;
      m(flip) = -m(flip); m0(flip) = -m0(flip);
      NA = incidence(n, Rfn, Rtn);
    end
  end
  H.nrev_hist(it) = sum(Rfn ~= fn);
  mT = m;
  if P.ZG, mT(abs(mT) < zg) = zg; end
  Fai = exp(-U*pi.*D/1000.*L/(cp*1000)./(mT*kgs));                                        % [L193-197]
  w = m*kgs;                                       % mixing weights (MAIN.m: m*0.278; they cancel row-wise)
  % ---- supply temperatures [L199-278]
  smix = find(accumarray(Rtn(:), 1, [n 1]) >= 2)';
  ismix = false(n, 1); ismix(smix) = true;
  Cs = zeros(n, n); bs = zeros(n, 1);
  for k = 1:np                                     % [L218-229] mixing rows
    i = Rtn(k);
    if ismix(i)
      Cs(i, i) = w(k) + Cs(i, i);
      Cs(i, Rfn(k)) = -w(k)*Fai(k);
    end
  end
  for i = 1:n                                      % [L231-243] non-mixing rows
    if any(smix ~= i) && Cs(i, i) == 0
      for k = find(Rtn == i)'
        Cs(i, i) = 1;
        Cs(i, Rfn(k)) = -Fai(k);
      end
    end
  end
  for k = 1:np                                     % [L245-256]
    i = Rtn(k);
    if ismix(i) && issrc(Rfn(k))
      bs(i) = w(k)*Ts(Rfn(k))*Fai(k) + bs(i);
    end
  end
  for i = 1:n                                      % [L258-269]
    if any(smix ~= i) && bs(i) == 0
      for k = find(Rtn == i & issrc(Rfn))'
        bs(i) = Ts(Rfn(k))*Fai(k);
      end
    end
  end
  if P.MHZ                                         % node without supply inflow: m -> 0+ limit, T = Ta
    z = find(~issrc & diag(Cs) == 0);
    for i = z', Cs(i, :) = 0; Cs(i, i) = 1; bs(i) = 0; end
    H.zero_in_s = numel(z);
  end
  Cs(issrc, :) = []; Cs(:, issrc) = []; bs(issrc) = [];                                   % [L272-278]
  NTs = Ts;
  Tsr = Ts(~issrc);
  dTs = Cs*Tsr - bs;
  % ---- return temperatures [L280-358]
  rmix = find(accumarray(Rfn(:), 1, [n 1]) >= 2)';
  isrmix = false(n, 1); isrmix(rmix) = true;
  Cr = zeros(n, n); br = zeros(n, 1);
  for k = 1:np                                     % [L300-311]
    i = Rfn(k);
    if isrmix(i)
      Cr(i, i) = w(k) + Cr(i, i);
      Cr(i, Rtn(k)) = -w(k)*Fai(k);
    end
  end
  for i = 1:n                                      % [L313-325]
    if any(rmix ~= i) && Cr(i, i) == 0
      for k = find(Rfn == i)'
        Cr(i, i) = 1;
        Cr(i, Rtn(k)) = -Fai(k);
      end
    end
  end
  for k = 1:np                                     % [L326-337]
    i = Rfn(k);
    if isrmix(i) && isld(Rtn(k))
      br(i) = w(k)*Tr(Rtn(k))*Fai(k) + br(i);
    end
  end
  for i = 1:n                                      % [L340-351]
    if any(rmix ~= i) && br(i) == 0
      for k = find(Rfn == i & isld(Rtn))'
        br(i) = Tr(Rtn(k))*Fai(k);
      end
    end
  end
  if P.MHZ                                         % node without return inflow (sink slack): T = To
    z = find(~isld & diag(Cr) == 0);
    for i = z', Cr(i, :) = 0; Cr(i, i) = 1; br(i) = To_rel; end
    H.zero_in_r = numel(z);
  end
  Cr(isld, :) = []; Cr(:, isld) = []; br(isld) = [];                                      % [L353-358]
  NTr = Tr;
  Trr = Tr(~isld);
  dTr = Cr*Trr - br;
  H.rc_Cs = min(H.rc_Cs, rcond(Cs)); H.rc_Cr = min(H.rc_Cr, rcond(Cr));
  dts = Cs\dTs;                                                                           % [L360-378]
  dtr = Cr\dTr;
  Ts = NTs; Tr = NTr;
  Ts(~issrc) = Ts(~issrc) - dts;
  Tr(~isld) = Tr(~isld) - dtr;
  dT = max(abs([Ts - NTs; Tr - NTr]));            % temperature change of this thermal step (NSTOP)
  Ts_solve = Ts; Tr_solve = Tr;                    % temperatures of this thermal step (NSTOP)
  if omegaT < 1                                    % NREL: relaxed temperature update after a stall
    Ts = NTs + omegaT*(Ts - NTs); Tr = NTr + omegaT*(Tr - NTr);
  end
  dm = abs(m - m0);                                                                       % [L380-388]
  m_solve = m;                                     % flows of this hydraulic solve = flows of its thermal step
  if omega == 0.5
    m = (m + m0)/2;
  else
    m = omega*m + (1 - omega)*m0;
  end
  maxerr = max(dm);
  H.dm_hist(it) = maxerr; H.dT_hist(it) = dT;
  if P.NREL && it > 2                            % flow or temperature step not shrinking over two
    stall_m = maxerr > cfg.tol.H && maxerr >= 0.98*H.dm_hist(it - 2);          % iterations: a cycle
    stall_T = P.NSTOP && dT > cfg.tol.T && dT >= 0.98*H.dT_hist(it - 2);       % of the iteration map
    if stall_m || stall_T
      nstall = nstall + 1;
    else
      nstall = 0;
    end
    if nstall >= 3 && omega > 1/16                 % halve both relaxation weights (fixed point unchanged)
      omega = omega/2; omegaT = omegaT/2; nstall = 0; H.omega_min = omega;
    end
  end
  if P.G18 && (any(~isfinite(dm)) || any(~isfinite(Ts)) || any(~isfinite(Tr)))
    H.nonfinite = true; break
  end
  if maxerr <= cfg.tol.H && (~P.NSTOP || dT <= cfg.tol.T)   % DI-19: NSTOP adds the temperature test
    H.converged = true;
    if P.NSTOP && cfg.nstop_report                 % DI-19 (b): report the flows of the last hydraulic solve and
      H.m_damped_gap = max(abs(m - m_solve));      % the temperatures of its thermal step. MAIN.m reports the
      m = m_solve; Ts = Ts_solve; Tr = Tr_solve;   % damped flow average, which misses the temperature law by up
    end                                            % to (1-omega)*tol on low-flow pipes (50x the gate under NREL)
    break
  end
end
H.iter = it;
H.maxerr = maxerr; H.dT = dT;
H.cap_hit = ~H.converged && ~H.nonfinite && it == cfg.cap.H;
H.m = m; H.Rfn = Rfn; H.Rtn = Rtn; H.Ts = Ts; H.Tr = Tr;
end

% =====================================================================================================
function h = engine_hash()
%ENGINE_HASH  sha256 of this file with LF line endings (provenance of every result; computed once per
% process). CRLF is normalised so that a Windows checkout (core.autocrlf) records the same hash.
persistent hh
if isempty(hh)
  txt = fileread([mfilename('fullpath') '.m']);
  hh = hash('sha256', strrep(txt, sprintf('\r\n'), sprintf('\n')));
end
h = hh;
end

function A = incidence(n, fn, tn)
%INCIDENCE  node-pipe incidence, -1 at the start node and +1 at the end node (MAIN.m L43-52, L166-175).
np = numel(fn);
A = zeros(n, np);
A(sub2ind([n np], fn(:)', 1:np)) = -1;
A(sub2ind([n np], tn(:)', 1:np)) = 1;
end

function [rmN, rmP] = mh1_prune(n, fn, tn, slack, active)
%MH1_PRUNE  nodes and pipes of source-free, zero-demand sub-networks that hang on a bridge pipe.
% A pipe k qualifies when removing it disconnects a node set from the slack that contains no active node
% (source or non-zero demand): continuity then forces zero flow in k and everywhere inside the set.
% The disconnected side of every pipe depends on the topology only and is cached per process.
persistent key sides
k_now = [n; slack; fn(:); tn(:)];
if ~isequal(key, k_now)
  np = numel(fn);
  Adj = sparse([fn; tn], [tn; fn], 1, n, n);
  sides = false(n, np);
  for k = 1:np
    B = Adj; B(fn(k), tn(k)) = 0; B(tn(k), fn(k)) = 0;
    seen = false(n, 1); seen(slack) = true; frontier = seen;
    while any(frontier)
      nxt = any(B(:, frontier) ~= 0, 2) & ~seen;
      seen = seen | nxt; frontier = nxt;
    end
    sides(:, k) = ~seen;
  end
  key = k_now;
end
rm = false(n, 1);
for k = 1:size(sides, 2)
  side = sides(:, k);
  if any(side) && ~any(active(side))
    rm = rm | side;
  end
end
rmN = find(rm);
rmP = find(rm(fn) | rm(tn));
end

function [sup, ret, P1x, P1n] = heat_accounting(ms, fn, tn, Ts, Tr, L, D, U, cp, Ta, kgs)
%HEAT_ACCOUNTING  per-pipe supply/return losses from pipe-end temperatures and the slack (node 1) power.
% ms: signed flows in the input orientation (t/h); Ts, Tr absolute (degC). Stagnant pipes (m = 0) carry
% no enthalpy and are skipped (their end nodes may be undefined, NaN).
am = abs(ms);
up = fn; dn = tn;
neg = ms < 0;
up(neg) = tn(neg); dn(neg) = fn(neg);
live = am > 0;
sup = zeros(size(am)); ret = zeros(size(am));
Tse = nan(size(am)); Tre = nan(size(am));
Fai = exp(-U(live)*pi.*D(live)/1000.*L(live)/(cp*1000)./(am(live)*kgs));
Tse(live) = Ta + (Ts(up(live)) - Ta).*Fai;
Tre(live) = Ta + (Tr(dn(live)) - Ta).*Fai;
sup(live) = cp*am(live).*(Ts(up(live)) - Tse(live))/3.6/1000;
ret(live) = cp*am(live).*(Tr(dn(live)) - Tre(live))/3.6/1000;
if nargout > 2
  kout = live & up == 1; kin = live & dn == 1;
  qinj = sum(am(kout)) - sum(am(kin));
  P1x = cp*(sum(am(kout))*Ts(1) - sum(am(kin).*Tse(kin)) - qinj*Tr(1))/3.6/1000;  % enthalpy-exact
  P1n = qinj*cp*(Ts(1) - Tr(1))/3.6/1000;                                          % nodal formula
end
end

function M = override_row(M, abc, rows, key)
if isfield(rows, key) && ~isempty(rows.(key))
  v = double(rows.(key)(:)');
  if numel(v) ~= size(M, 2)
    error('ref_v1_engine: rows.%s has %d values, expected %d', key, numel(v), size(M, 2));
  end
  if any(~isfinite(v)) || ~isreal(v)
    error('ref_v1_engine: rows.%s has non-finite or complex values', key);
  end
  M(abc, :) = v;
end
end

function [EB, GB, TS, EC] = apply_devices(EB, GB, TS, EC, dev)
%APPLY_DEVICES  device set points from cfg.dev (validated: shape, finite; EB/GB/EC outputs and inputs >= 0,
% TS signed: discharge > 0, charge < 0).
if isfield(dev, 'EB') && ~isempty(dev.EB), EB(:, 3:4) = check_dev(dev.EB, size(EB(:, 3:4)), 'EB [H E]', true); end
if isfield(dev, 'GB') && ~isempty(dev.GB), GB(:, 3:4) = check_dev(dev.GB, size(GB(:, 3:4)), 'GB [H G]', true); end
if isfield(dev, 'TS') && ~isempty(dev.TS), TS(:, 2) = check_dev(dev.TS(:), size(TS(:, 2)), 'TS', false); end
if isfield(dev, 'EC') && ~isempty(dev.EC), EC(:, 3:4) = check_dev(dev.EC, size(EC(:, 3:4)), 'EC [C E]', true); end
end

function v = check_dev(v, sz, name, nonneg)
v = double(v);
if ~isequal(size(v), sz)
  error('ref_v1_engine: dev.%s must be %dx%d, got %dx%d', name, sz(1), sz(2), size(v, 1), size(v, 2));
end
if any(~isfinite(v(:))) || ~isreal(v)
  error('ref_v1_engine: dev.%s has non-finite or complex values', name);
end
if nonneg && any(v(:) < 0)
  error('ref_v1_engine: dev.%s must be >= 0 (set points of a converter)', name);
end
end

function [T, names] = device_table(E_results, WT, PV, ES, EB, EC, P2G)
%DEVICE_TABLE  one row per device: [type, index, bus, P_MW, Q_Mvar, Q_bus_total, Q_shared]
% type 1 DS, 2 CCHP, 3 WT, 4 PV, 5 ES, 6 EB (load), 7 EC (load), 8 P2G (load). Generators at the same
% bus share one MATPOWER gen row; P is split by the set points, Q only where the row holds one device
% (PQ rows have fixed Q = Qg; PV rows 19/111 and the slack have solved Q).
g = E_results.gen;
rowof = @(bus) find(g(:, 1) == bus);
T = zeros(0, 7); names = {};
add = @(T, names, ty, ix, bus, p, q, qb, sh, nm) deal([T; ty ix bus p q qb sh], [names, {nm}]);
[T, names] = add(T, names, 1, 1, g(1, 1), g(1, 2), g(1, 3), g(1, 3), 0, 'DS');
[T, names] = add(T, names, 2, 1, g(2, 1), g(2, 2), g(2, 3), g(2, 3), 0, 'CCHP');
share = zeros(size(g, 1), 1);                      % devices per gen row
devs = [3*ones(size(WT, 1), 1), (1:size(WT, 1))', WT(:, 1), WT(:, 2);
        4*ones(size(PV, 1), 1), (1:size(PV, 1))', PV(:, 1), PV(:, 2);
        5*ones(size(ES, 1), 1), (1:size(ES, 1))', ES(:, 1), ES(:, 2)];
for d = 1:size(devs, 1)
  r = rowof(devs(d, 3)); share(r) = share(r) + 1;
end
tag = {'', '', 'WT', 'PV', 'ES'};
for d = 1:size(devs, 1)
  r = rowof(devs(d, 3));
  qb = g(r, 3);
  if share(r) > 1 && qb ~= 0, q = NaN; sh = 1; else, q = qb/max(share(r), 1); sh = share(r) > 1; end
  [T, names] = add(T, names, devs(d, 1), devs(d, 2), devs(d, 3), devs(d, 4), q, qb, sh, ...
                   sprintf('%s%d', tag{devs(d, 1)}, devs(d, 2)));
end
for k = 1:size(EB, 1)
  [T, names] = add(T, names, 6, k, EB(k, 2), -EB(k, 4), 0, 0, 0, sprintf('EB%d', k));
end
for k = 1:size(EC, 1)
  [T, names] = add(T, names, 7, k, EC(k, 2), -EC(k, 4), 0, 0, 0, sprintf('EC%d', k));
end
[T, names] = add(T, names, 8, 1, P2G(1, 1), -P2G(1, 3), 0, 0, 0, 'P2G');
end

function b = bad(c)
b = false;
for k = 1:numel(c)
  x = c{k};
  if ~isreal(x) && any(imag(x(:)) ~= 0), b = true; return; end
  if any(~isfinite(real(x(:)))), b = true; return; end
end
end
