"""Case builder for the 2019 PCSEE paper case 1 (IEEE 9-NGS6-DHS7).

Source data: Mendeley rs6gw95g9y v1 ``Data_IEEE9-NGS6-DHS7.xlsx`` (Yu et al. 2018,
CC BY-NC 3.0), read cell by cell with openpyxl.  The 2019 paper's Table 2 device
placement and the frozen assumption set A0′ are applied on top.  A0′ is the spec's set A0
(design_claude_2026-10-25/audit/paper2019/paper2019_reproduction_spec.md section 6.6)
with the deviations listed in ``A0P_DEVIATIONS`` (well 2 at gas node 4, compressor
C_c = 1000, ...); its label is 'A0′' and the ASCII names 'A0' / 'A0p' are aliases
(registry card paper_2019/case1/A0p; methods/vsi2019/BENCHMARK.txt).  Every value that is
not read verbatim from the xlsx carries an assumption ID in ``Case.assumptions``; every
derived (modified) case gets a label starting with ``derived:``.  Paper/data text is
analysis material only.
"""
from __future__ import annotations

import copy
import hashlib
import os
from dataclasses import dataclass, field

_HERE = os.path.dirname(os.path.abspath(__file__))
XLSX_NAME = 'Data_IEEE9-NGS6-DHS7.xlsx'
MENDELEY_DOI = '10.17632/rs6gw95g9y.1'
XLSX_SHA256 = '151ccbaf6799392af54cecde50ef2f9f85b18330b017ebbab8c0a736212071d3'


def find_xlsx():
    """Mendeley 9-6-7 workbook (CC BY-NC 3.0, not part of the Apache-licensed code), first existing of:
    $VSI2019_XLSX (a file), $AI4R_MENDELEY_DIR/<XLSX_NAME>, the private-repository copy
    data/external/mendeley_rs6gw95g9y_v1/<XLSX_NAME>.  None when absent (e.g. a public clone)."""
    cands = [os.environ.get('VSI2019_XLSX'),
             os.path.join(os.environ['AI4R_MENDELEY_DIR'], XLSX_NAME) if os.environ.get('AI4R_MENDELEY_DIR') else None,
             os.path.join(_HERE, '..', '..', '..', 'data', 'external', 'mendeley_rs6gw95g9y_v1', XLSX_NAME)]
    return next((os.path.normpath(p) for p in cands if p and os.path.exists(p)), None)


DEFAULT_XLSX = find_xlsx()


def require_xlsx(path=None):
    """The workbook path, or a FileNotFoundError that says where to put the data."""
    p = path or DEFAULT_XLSX
    if p is None or not os.path.exists(p):
        raise FileNotFoundError(
            f'Mendeley 9-6-7 data {XLSX_NAME} not found (CC BY-NC 3.0, doi:{MENDELEY_DOI}, sha256 {XLSX_SHA256[:12]}...): '
            'download it and set AI4R_MENDELEY_DIR to its directory (or VSI2019_XLSX to the file)')
    return p


# Frozen assumption set A0′ = spec section 6.6 set A0 + these deviations (registry paper_2019/case1/A0p).
A0P_LABEL = 'A0′'
A0P_ALIASES = ('A0', 'A0p')
A0P_DEFAULTS = dict(eta_eb=1.0, pg3=85.0, qmax_pv=48.0, ghv=1.0, heat_topology='fig1', well2_node=4,
                    comp_C=1000.0, p_ref=120.0)
A0P_DEVIATIONS = (
    dict(id='DEV-A0P-01', assumption='A-G1', assumption_id='A0′-W2N4', applies=lambda kw: kw['well2_node'] == 4,
         spec='Mendeley well 2 at gas node 5 [F spec L260, L328]', code='well2_node=4',
         reason='2019 Fig. 1 draws W2 at node 4; node 5 makes pipe 4-5 a zero-flow dead end with unbounded dF/dPi'),
    dict(id='DEV-A0P-02', assumption='A-G1', assumption_id='A0′-CC1000', applies=lambda kw: kw['comp_C'] == 1000.0,
         spec='compressor = Weymouth element x ratio 1.25; no flow coefficient given',
         code='comp_C=1000 kcf/(psia h), near-ideal, not in data',
         reason='assumed; C_c = 50.6 (set A8) moves the gas limit to 298 MW'),
    dict(id='DEV-A0P-03', assumption='A-G1', assumption_id=None, applies=lambda kw: True,
         spec='reference node 1, value not fixed', code='p_ref = 120 psia (Mendeley node-1 Pmax)',
         reason='value choice; A1 re-fits it to 123.443'),
    dict(id='DEV-A0P-04', assumption='A-H3', assumption_id=None, applies=lambda kw: kw['eta_eb'] == 1.0,
         spec='lambda*L calibrated jointly with eta_EB in {0.95, 1.0}', code='eta_EB = 1.0 fixed (A-EB)',
         reason='spec section 6.3 compatibility argument; 0.95 is set A2'),
    dict(id='DEV-A0P-05', assumption='extra', assumption_id=None, applies=lambda kw: True,
         spec='spec section 6.6 lists A-E1/E2, A-L1, A-H1-H3, A-G1/G2, A-M1/M2, A-J1',
         code='A-S1, A-EB, A-H4, A-J2 added',
         reason='PV->PQ rule, EB placement, Fig. 3 increment split 50/50 at nodes 6/7, dV vs VdV'),
)


@dataclass
class Case:
    label: str
    assumptions: dict = field(default_factory=dict)
    baseMVA: float = 100.0
    # electric -------------------------------------------------------------
    buses: list = field(default_factory=list)      # dicts: id,type,Pd,Qd,Vset (MW/Mvar)
    branches: list = field(default_factory=list)   # (f,t,r,x,b)
    pv_gen: dict = field(default_factory=dict)     # bus -> dict(Pg,Qmax,Qmin) (MW/Mvar)
    ref_bus: int = 1
    # devices ----------------------------------------------------------------
    gg: dict = field(default_factory=dict)         # bus, gas_node, a,b,c (MMBtu/h ...)
    eb: dict = field(default_factory=dict)         # bus, heat_node, eta
    chp: dict = field(default_factory=dict)        # bus, gas_node, heat_node, P, phi, eta, ratio
    gb: dict = field(default_factory=dict)         # gas_node, heat_node, phi, eta
    ghv: float = 1.0                               # MMBtu/kcf
    # gas --------------------------------------------------------------------
    gas_nodes: list = field(default_factory=list)
    gas_ref: int = 1
    gas_pref: float = 120.0                        # psia
    gas_pipes: list = field(default_factory=list)  # dicts: f,t,C,R (R=1 pipe; R>1 compressor)
    gas_load: dict = field(default_factory=dict)   # node -> kcf/h (fixed, excl. devices)
    gas_inj: dict = field(default_factory=dict)    # node -> kcf/h fixed well injection (non-ref)
    # heat -------------------------------------------------------------------
    heat_nodes: list = field(default_factory=list)
    heat_slack: int = 1
    heat_src: dict = field(default_factory=dict)   # node -> fixed heat (MW) for non-slack sources
    heat_load: dict = field(default_factory=dict)  # node -> MW
    heat_pipes: list = field(default_factory=list)  # dicts: f,t,LamL (MW/K),K
    Ts_src: float = 100.0
    To: float = 50.0
    Ta: float = 10.0
    Cp: float = 4.182e-3                           # MJ/(kg K)
    meta: dict = field(default_factory=dict)
    deviations: list = field(default_factory=list)  # A0′ deviations from the spec's A0 that apply to this case

    def log(self, aid, value, desc, source):
        self.assumptions[aid] = dict(value=value, desc=desc, source=source)

    def copy(self, label=None):
        c = copy.deepcopy(self)
        if label is not None:
            c.label = label
        return c

    @property
    def heat_sources(self):
        return [self.heat_slack] + sorted(self.heat_src)


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        h.update(fh.read())
    return h.hexdigest()


def read_mendeley(path=None):
    """Return {sheet: list of row lists} with every cell value as read by openpyxl."""
    import openpyxl
    wb = openpyxl.load_workbook(require_xlsx(path), data_only=True)
    out = {}
    for ws in wb.worksheets:
        rows = []
        for row in ws.iter_rows(values_only=True):
            if any(v is not None for v in row):
                rows.append(list(row))
        out[ws.title] = rows
    return out


def _k_readings(s):
    """Mendeley heat-pipe k is the string '0.2189*10e-6'.  Two readings (A-H1)."""
    s = str(s).strip()
    a, b = s.split('*')
    matlab_literal = float(a) * float(b)          # 10e-6 == 1e-5 -> 2.189e-6
    intended = float(a) * 1e-6                    # 0.2189 x 10^-6 -> 2.189e-7
    return matlab_literal, intended


def build_case1(path=None, *, eta_eb=1.0, pg3=85.0, qmax_pv=48.0, ghv=1.0,
                heat_topology='fig1', well2_node=4, comp_C=1000.0, p_ref=120.0,
                k_reading='intended', check_sha=True):
    """Assumption set A0′: spec section 6.6 set A0 plus the deviations in A0P_DEVIATIONS
    and the extra IDs logged here.

    Parameters are the assumption knobs used by the sensitivity study; the defaults
    are A0′ (A0P_DEFAULTS).  LamL (pipe heat-loss coefficient x length) is left at 0 here
    and set by ``calibrate_lamL`` (A-H3).
    """
    path = require_xlsx(path)
    if check_sha:
        got = sha256(path)
        assert got == XLSX_SHA256, f'Mendeley xlsx sha256 mismatch: {got}'
    d = read_mendeley(path)
    kw = dict(eta_eb=eta_eb, pg3=pg3, qmax_pv=qmax_pv, ghv=ghv, heat_topology=heat_topology,
              well2_node=well2_node, comp_C=comp_C, p_ref=p_ref)
    c = Case(label=A0P_LABEL if kw == A0P_DEFAULTS else 'derived:custom')
    c.meta['xlsx'] = os.path.abspath(path)
    c.meta['xlsx_sha256'] = XLSX_SHA256
    c.meta['base_set'] = dict(label=A0P_LABEL, aliases=list(A0P_ALIASES),
                              note="spec section 6.6 set A0 with the deviations below; 'A0' is the legacy code label")
    c.deviations = [{k: v for k, v in dv.items() if k != 'applies'} for dv in A0P_DEVIATIONS if dv['applies'](kw)]

    # ---------------- electric (E_bus, E_branch, E_gen) ---------------------
    hdr, *rows = d['E_bus']
    for r in rows:
        bid, typ, pd, qd = int(r[0]), int(r[1]), float(r[2]), float(r[3])
        c.buses.append(dict(id=bid, type=typ, Pd=pd, Qd=qd, Vset=float(r[6])))
    hdr, *rows = d['E_branch']
    for r in rows:
        c.branches.append((int(r[1]), int(r[2]), float(r[3]), float(r[4]), float(r[5])))
    hdr, *rows = d['E_gen']
    gens = {int(r[1]): r for r in rows}
    c.ref_bus = 1
    c.log('A-E1', dict(Pg2=float(gens[2][4]), Pg3=pg3, EB='const-P load at bus 5, Q=0'),
          'Electric data = Mendeley E_bus/E_branch (= MATPOWER case9 + Vset 1.04/1.025/1.025); '
          'Pg2 from E_gen; Pg3 = 85 (Mendeley) or 86.9 = 110/1.266 (heat-led CHP variant); '
          'EB of Table 2 is a constant-P load at bus 5 with Q = 0.', 'spec 6.6 A-E1; xlsx E_gen')
    c.pv_gen[2] = dict(Pg=float(gens[2][4]), Qmax=qmax_pv, Qmin=-300.0)
    c.pv_gen[3] = dict(Pg=float(pg3), Qmax=qmax_pv, Qmin=-300.0)
    c.log('A-E2', dict(Qmax_PV=qmax_pv, Qmin_PV=-300.0, slack='unlimited'),
          'PV units Qmax = 48 Mvar (paper prints "150, 48 and 48 MW"), Qmin = -300 (Mendeley); '
          'slack Q unlimited.', 'spec 6.6 A-E2; paper p.6/49')
    c.log('A-L1', dict(bus=7, cosphi=100 / (100 ** 2 + 35 ** 2) ** 0.5, base_MVA=100.0),
          'Fig.2 Delta S applied at bus 7 at its base power factor (100+j35): dP = dS cos(phi), '
          'dQ = dS sin(phi), 100 MVA base (implemented in drivers.loads_fig2).', 'spec 6.6 A-L1')
    c.log('A-S1', 'all-violators-at-once, no PQ->PV back-switch, warm-started continuation',
          'PV->PQ rule: after Newton convergence every PV unit with Qg > Qmax is fixed at Qmax '
          'and becomes PQ; outer loop re-solves; no back-switching; each ramp point starts from '
          'the previous converged point.', 'spec section 5 (rule not given in paper)')
    # GG on the slack bus (Table 2: bus 1 / gas 6)
    g1 = gens[1]
    c.gg = dict(bus=1, gas_node=int(g1[2]), a=float(g1[11]), b=float(g1[12]), c=float(g1[13]))
    c.ghv = ghv
    c.log('A-G2', dict(GHV=ghv, a=c.gg['a'], b=c.gg['b'], c=c.gg['c']),
          'GHV = 1 MMBtu/kcf (variant 1.037); GG fuel f = (a + b P + c P^2)/GHV with Mendeley '
          'coefficients ("MBtu" read as MMBtu).', 'spec 6.6 A-G2; xlsx E_gen')
    g3 = gens[3]
    hdr, *rows = d['H_node']
    hn = {int(r[0]): r for r in rows}
    c.chp = dict(bus=3, gas_node=3, heat_node=2, P=float(pg3), phi=float(hn[3][2]),
                 eta=float(g3[15]), ratio=float(g3[14]))
    hdr, *rows = d['G_E_EB']
    eb_mendeley = rows[0]
    c.eb = dict(bus=5, heat_node=1, eta=eta_eb)
    c.log('A-EB', dict(bus=5, heat_node=1, eta=eta_eb, mendeley=dict(bus=int(eb_mendeley[1]),
          heat_node=int(eb_mendeley[2]), eta=float(eb_mendeley[3]), Pmax=float(eb_mendeley[4]))),
          'EB placed per 2019 Table 2 (bus 5 / heat node 1 = heat slack), not Mendeley (bus 6 / heat 2); '
          'Mendeley Pmax = 20 MW ignored (EB supplies the heat slack, ~95 MW).',
          'paper Table 2; xlsx G_E_EB')
    hdr, *rows = d['G_H_GB']
    gb = rows[0]
    c.gb = dict(gas_node=int(gb[1]), heat_node=3, phi=float(hn[3][2]), eta=float(gb[3]))
    c.log('A-H2', dict(phi_CHP=c.chp['phi'], phi_GB=c.gb['phi'], Ts_src=100.0, To=50.0, Ta=10.0,
                       Cp=4.182e-3, eta_GB=c.gb['eta'], eta_CHP=c.chp['eta'], ratio=c.chp['ratio']),
          'CHP heat = GB heat = 110 MW fixed (Mendeley Heat Source column of nodes 2,3); GB per '
          'Table 2 at heat node 3 (Mendeley: heat node 1); source supply 100 C; load outlet 50 C; '
          'Ta = 10 C and Cp = 4.182e-3 MJ/(kg K) from Honglin main.m:111,127.',
          'spec 6.6 A-H2; xlsx H_node/G_H_GB')

    # ---------------- heat ----------------------------------------------------
    c.heat_nodes = sorted(hn)
    c.heat_slack = 1
    c.heat_src = {2: c.chp['phi'], 3: c.gb['phi']}
    c.heat_load = {i: float(hn[i][3]) for i in hn if float(hn[i][3]) > 0}
    c.Ts_src = float(hn[1][4])
    c.To = float(hn[6][5])
    hdr, *rows = d['H_pipe']
    kml, kint = _k_readings(rows[0][3])
    kval = kml if k_reading == 'matlab' else kint
    if heat_topology == 'fig1':
        pairs = [(4, 6), (2, 4), (3, 4), (5, 7), (3, 5), (1, 5)]   # nominal supply direction
        c.log('A-H1', dict(topology='2019 Fig.1, 6 radial pipes', pipes=pairs, k=kval,
                           k_readings=dict(matlab_literal=kml, intended=kint)),
              'Heat topology = 2019 Fig.1 (6 radial pipes 6-4,4-2,4-3,7-5,5-3,5-1); Mendeley k '
              'kept for completeness: a radial network without pumps has no loop equation, so k '
              'does not enter F(x).', 'spec 6.6 A-H1; paper Fig.1')
    elif heat_topology == 'mendeley8':
        pairs = [(int(r[1]), int(r[2])) for r in rows]
        c.label = 'derived:' + c.label
        c.log('A-H1', dict(topology='Mendeley 8 pipes (2 loops)', pipes=pairs, k=kval,
                           k_readings=dict(matlab_literal=kml, intended=kint)),
              'DERIVED: Mendeley 8-pipe heat topology with Table-2 sources; uniform k cancels in '
              'the loop equations.', 'xlsx H_pipe')
    else:
        raise ValueError(heat_topology)
    c.heat_pipes = [dict(f=f, t=t, LamL=0.0, K=kval) for f, t in pairs]
    c.log('A-H3', dict(LamL='calibrated', eta_EB=eta_eb, target_P_EB=95.3),
          'Uniform pipe loss coefficient LamL = lambda*L (MW/K, same for every pipe; lengths '
          'unknown) calibrated so that the base EB power equals 95.3 MW (paper p.7/50); eta_EB '
          'scanned in {0.95, 1.0}; A0′ uses 1.0 (spec 6.3: 0.95 is incompatible with 377.1 MW).',
          'spec 6.6 A-H3, 6.3')
    c.log('A-H4', 'split', 'Fig.3 heat-load increment applied at the terminal heat nodes; A0′ '
          'splits it equally between nodes 6 and 7 (variants: node 6 only, node 7 only).',
          'paper p.7/50 "heat network end"; not specified')

    # ---------------- gas -----------------------------------------------------
    hdr, *rows = d['G_node']
    c.gas_nodes = [int(r[0]) for r in rows]
    c.gas_load = {int(r[0]): float(r[1]) for r in rows if float(r[1]) != 0}
    hdr, *rows = d['G_pipe']
    for r in rows:
        c.gas_pipes.append(dict(f=int(r[1]), t=int(r[2]), C=float(r[3]), R=1.0))
    cmp_rows = d['G_compressor']
    crow = [r for r in cmp_rows if isinstance(r[0], (int, float))][0]
    ratio = float(str(crow[5]).split('=')[-1])
    c.gas_pipes.append(dict(f=int(crow[1]), t=int(crow[2]), C=comp_C, R=ratio, compressor=True))
    hdr, *rows = d['G_well']
    wells = {int(r[0]): (int(r[1]), float(r[2])) for r in rows}
    c.gas_ref = 1
    c.gas_pref = p_ref
    c.gas_inj = {well2_node: wells[2][1]}
    c.log('A-G1', dict(ref=1, p_ref=p_ref, compressor=dict(f=int(crow[1]), t=int(crow[2]),
                       R=ratio, C=comp_C), well2_node=well2_node, well2_inj=wells[2][1],
                       mendeley_well2_node=wells[2][0]),
          'Gas topology = Mendeley (pipes 2-3,5-2,4-5,5-6 + compressor 1->2); reference node 1 '
          f'at {p_ref} psia (Mendeley node-1 Pmax); compressor = Weymouth element with ratio 1.25 '
          f'(Honglin style) and C = {comp_C} kcf/(psia h) (near-ideal; not in data); well 2 fixed '
          f'3444 kcf/h at node {well2_node}.  Node 4 per 2019 Fig.1: with the Mendeley node 5 the '
          'dead-end pipe 4-5 carries zero flow and dF/dPi is unbounded (J undefined).  Gas-driven '
          'compressor fuel drawn at node 1 (reference) does not enter any Delta f row.',
          'spec 6.6 A-G1; xlsx G_*; paper Fig.1')
    if well2_node == 4:
        c.log('A0′-W2N4', dict(well2_node=4, mendeley_well2_node=wells[2][0], deviation='DEV-A0P-01'),
              'Deviation of A0′ from the spec\'s A0: gas well 2 injects at node 4 (2019 Fig. 1), not at the '
              'Mendeley node 5 (dead-end pipe 4-5 would carry zero flow, dF/dPi unbounded).', 'spec L260, L328; paper Fig.1')
    if comp_C == 1000.0:
        c.log('A0′-CC1000', dict(comp_C=comp_C, deviation='DEV-A0P-02'),
              'Deviation of A0′ from the spec\'s A0: compressor flow coefficient C_c = 1000 kcf/(psia h) '
              '(near-ideal), not given by the paper or the data; C_c = 50.6 is set A8.', 'assumed')

    # ---------------- reduced-matrix construction assumptions -----------------
    c.log('A-M1', 'base-load cot(phi), EB excluded, unloaded PQ buses 0',
          'M_{P->Q} uses the base-load cot(phi) of each PQ bus (bus 5: 3, bus 7: 100/35, bus 9: '
          '2.5); EB power not counted; switched PV buses have 0.', 'spec 6.6 A-M1; E1c')
    c.log('A-M2', 'none / literal / constructed variants reported',
          'Gas and heat M maps built block-wise (spec 3.3); "none" = zero, "literal" = text of '
          'p.5/48 with the EB on the heat slack (empty rows), "constructed" = eq.(4)-(6),(15) '
          'chains onto the nearest state rows, both signs.', 'spec 6.6 A-M2')
    c.log('A-J1', 'paper and exact', 'Paper-structure J: dDeltaT/dm = 0, J_(phi,sigma)Tr = 0 '
          '(eq.18); exact J: all derivatives.', 'spec 6.6 A-J1')
    c.log('A-J2', 'dV (default) and VdV', 'Electric V columns as d/dV (default) and V d/dV.',
          'spec 2.1')
    return c


def heat_ramp_nodes(case, mode='split'):
    """A-H4: weights of the Fig.3 heat-load increment over the terminal nodes."""
    if mode == 'split':
        return {6: 0.5, 7: 0.5}
    if mode == 'node6':
        return {6: 1.0}
    if mode == 'node7':
        return {7: 1.0}
    raise ValueError(mode)
