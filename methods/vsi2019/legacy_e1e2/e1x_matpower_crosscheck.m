% E1x: independent cross-check of E1 base point with MATPOWER 8.1 (Octave)
% case9 + Mendeley Vset (1.04/1.025/1.025) + EB 95.3 MW at bus 5 (P only)
set(0,'DefaultFigureVisible','off');
define_constants;
mpc = loadcase('case9');
mpc.gen(:,VG) = [1.04; 1.025; 1.025];
mpc.bus(5,PD) = mpc.bus(5,PD) + 95.3;
mpopt = mpoption('verbose',0,'out.all',0,'pf.tol',1e-10);
[res, ok] = runpf(mpc, mpopt);
printf('converged=%d Qg=[%.3f %.3f %.3f] Pg1=%.3f\n', ok, res.gen(:,QG), res.gen(1,PG));
J = makeJac(res);           % full: [dP/dVa(pvpq) dP/dVm(pq); dQ/dVa dQ/dVm], rows P(pvpq),Q(pq)
[ref, pv, pq] = bustypes(res.bus, res.gen);
npvpq = numel(pv)+numel(pq); npq = numel(pq);
J = full(J);
JPt = J(1:npvpq,1:npvpq); JPV = J(1:npvpq,npvpq+1:end);
JQt = J(npvpq+1:end,1:npvpq); JQV = J(npvpq+1:end,npvpq+1:end);
Jr = JQV - JQt*(JPt\JPV);
printf('size J=%dx%d, Jr=%dx%d\n', size(J), size(Jr));
printf('smin(Jr)=%.6f  smin(Je)=%.6f\n', min(svd(Jr)), min(svd(J)));
% constant-pf term (base loads only, EB excluded)
Pd0 = loadcase('case9').bus(:,PD); Qd0 = loadcase('case9').bus(:,QD);
pvpq = [pv; pq]; M = zeros(npvpq, npq);
for k = 1:npq, b = pq(k); if abs(Qd0(b))>0, M(find(pvpq==b),k) = Pd0(b)/Qd0(b); end, end
JR0 = (eye(npq) - JQt*(JPt\M)) \ Jr;
printf('smin(JR0)=%.6f\n', min(svd(JR0)));
