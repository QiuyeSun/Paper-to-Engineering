"""Reduced matrices J_r, J_R (paper eqs. 19-28, 35-37) and SVD indices (eqs. 29-31).

Closed forms follow the paper with two corrections (spec 3.1-3.2, METHOD_DEFECT items):
  * M4 = (J_PTr - M1 J_fTr) J_TrTr^-1     (printed: (J_PTr - M1 J_fTr - M2) J_TrTr^-1,
                                            case 1 eq.37: (J_PTr - M2) J_TrTr^-1)
  * eq.(40): J_Ftheta = J_Qtheta (I - J_Ptheta^-1 J_PPi J_fPi^-1 J_ftheta)^-1.
Generic, implementation-independent definitions (spec 3.3):
  J_r^-1 = E_V^T J^-1 E_Q,     J_R^-1 = E_V^T J^-1 T,
  T = [M_PQ; I; M_fP M_PQ; M_phiP M_PQ; M_Tsphi M_phiP M_PQ; M_TrP M_PQ].
"""
from __future__ import annotations

import numpy as np

inv = np.linalg.inv


def smin(A):
    return float(np.linalg.svd(A, compute_uv=False).min())


def blocks(model, J):
    fs, xs = model.fs, model.xs
    B = {}
    for r in ('P', 'Q', 'f', 'phi', 'Ts', 'Tr'):
        for c in ('th', 'V', 'Pi', 'm', 'Ts', 'Tr'):
            B[r + c] = J[fs[r], xs[c]]
    return B


def zero_block_report(model, J, tol=0.0):
    """Max |entry| of every block that eq.(18) requires to be zero."""
    req = ['QPi', 'Qm', 'QTs', 'QTr', 'PTs', 'fTs', 'phiPi', 'phiTr',
           'Tsth', 'TsV', 'TsPi', 'Tsm', 'TsTr', 'Trth', 'TrV', 'TrPi', 'Trm', 'TrTs']
    B = blocks(model, J)
    return {k: float(np.max(np.abs(B[k]))) if B[k].size else 0.0 for k in req}


def Jr_closed(model, J):
    """Eqs. (21)-(22), general form (all blocks, zero or not)."""
    B = blocks(model, J)
    nP = B['Pth'].shape[0]
    iPth = inv(B['Pth'])
    iFPi = inv(B['fPi']) if B['fPi'].size else np.zeros((0, 0))
    iPhim = inv(B['phim'])
    X = B['PPi'] @ iFPi
    inner = np.eye(nP) + iPth @ (X @ B['fm'] - B['Pm']) @ iPhim @ B['phith'] - iPth @ X @ B['fth']
    JFth = B['Qth'] @ inv(inner)
    JFV = B['PV'] - (B['Pm'] - X @ B['fm']) @ iPhim @ B['phiV'] - X @ B['fV']
    return B['QV'] - JFth @ iPth @ JFV, JFth, JFV


def Jr_eq35(model, J):
    B = blocks(model, J)
    return B['QV'] - B['Qth'] @ np.linalg.solve(B['Pth'], B['PV'])


def Jr_eq40(model, J, printed=False):
    """Case-2 form (eq.38 with eq.40).  printed=True uses the printed multiplication order
    J_Ftheta = (I - J_Pth^-1 J_PPi J_fPi^-1 J_fth)^-1 J_Qth, which is dimensionally
    inconsistent (raises ValueError); the corrected order is J_Qth (...)^-1."""
    B = blocks(model, J)
    nP = B['Pth'].shape[0]
    X = np.eye(nP) - np.linalg.solve(B['Pth'], B['PPi'] @ inv(B['fPi']) @ B['fth'])
    JFth = inv(X) @ B['Qth'] if printed else B['Qth'] @ inv(X)
    JFV = B['PV'] - B['PPi'] @ inv(B['fPi']) @ B['fV']
    return B['QV'] - JFth @ np.linalg.solve(B['Pth'], JFV)


def Jr_generic(model, J):
    Ji = inv(J)
    return inv(Ji[model.xs['V'], model.fs['Q']])


def M_coeffs(model, J, m4='corrected'):
    B = blocks(model, J)
    M1 = B['PPi'] @ inv(B['fPi'])
    M2 = (B['Pm'] - M1 @ B['fm']) @ inv(B['phim'])
    M3 = -M2 @ B['phiTs'] @ inv(B['TsTs'])
    if m4 == 'corrected':
        M4 = (B['PTr'] - M1 @ B['fTr']) @ inv(B['TrTr'])
    elif m4 == 'printed_eq25':
        M4 = (B['PTr'] - M1 @ B['fTr'] - M2) @ inv(B['TrTr'])      # raises on shape
    elif m4 == 'printed_eq37':
        M4 = (B['PTr'] - M2) @ inv(B['TrTr'])                       # raises on shape
    else:
        raise ValueError(m4)
    return M1, M2, M3, M4


def JR_closed(model, J, maps, m4='corrected'):
    Jr, JFth, JFV = Jr_closed(model, J)
    B = blocks(model, J)
    M1, M2, M3, M4 = M_coeffs(model, J, m4)
    PQ, fP, phiP, Tsphi, TrP = maps['PQ'], maps['fP'], maps['phiP'], maps['Tsphi'], maps['TrP']
    inner = PQ - M1 @ fP @ PQ - M4 @ TrP @ PQ - (M2 + M3 @ Tsphi) @ phiP @ PQ
    nQ = Jr.shape[0]
    return np.linalg.solve(np.eye(nQ) - JFth @ np.linalg.solve(B['Pth'], inner), Jr)


def build_T(model, maps):
    PQ = maps['PQ']
    return np.vstack([PQ, np.eye(PQ.shape[1]), maps['fP'] @ PQ, maps['phiP'] @ PQ,
                      maps['Tsphi'] @ maps['phiP'] @ PQ, maps['TrP'] @ PQ])


def JR_generic(model, J, maps):
    T = build_T(model, maps)
    Ji = inv(J)
    return inv(Ji[model.xs['V'], :] @ T)


# ----------------------------------------------------------------------------- maps
def build_maps(model, x, J_paper, pq_mode='base_load', gas='none', heat='none', sign=+1):
    """Control-variable maps of eq.(26) (assumptions A-M1, A-M2).

    pq_mode : 'base_load' (A-M1: base-load cot(phi), EB excluded) | 'with_EB'
    gas     : 'none' | 'literal' (CHP fuel map of the CHP bus; no electric compressor)
    heat    : 'none' | 'literal' | 'chainTr' | 'chainPhi' | 'chainBoth'
    sign    : +1 'phys' (an EB consumption increase raises its heat output) | -1 flipped
    """
    c, base = model.c, model.c.baseMVA
    nP, nQ = len(model.pvpq), len(model.pq)
    nf, nphi, nN = model.fs['f'].stop - model.fs['f'].start, model.fs['phi'].stop - model.fs['phi'].start, len(model.Nn)
    PQ = np.zeros((nP, nQ))
    hs = model.heat_state(x)
    P_EB, _ = model.p_eb(hs)
    for k, b in enumerate(model.pq):
        P, Q = model.Pd0[b], model.Qd0[b]
        if pq_mode == 'with_EB' and b == model.ieb:
            P = P + P_EB
        if abs(Q) > 1e-12:
            PQ[model.pvpq.index(b), k] = P / Q
    fP = np.zeros((nf, nP))
    if gas == 'literal':
        g = model.gidx[c.chp['gas_node']]
        bch = model.bidx[c.chp['bus']]
        if g in model.gn and bch in model.pvpq:
            fP[model.gn.index(g), model.pvpq.index(bch)] = -3.412 * base / (c.chp['eta'] * c.ghv)
    phiP = np.zeros((nphi, nP))
    Tsphi = np.zeros((nN, nphi))
    TrP = np.zeros((nN, nP))
    B = blocks(model, J_paper)
    eta = c.eb['eta']
    pEB = model.pvpq.index(model.ieb)
    hEB = model.hidx[c.eb['heat_node']]
    # eq.(6) map Delta phi -> Delta Ts (load rows, m fixed), expressed as Ts-mismatch
    D = np.zeros((nN, nphi))
    for a, i in enumerate(model.phi_rows):
        if i in model.posN and model.is_load[i] and abs(hs['mq'][i]) > 1e-9:
            D[model.posN[i], a] = 1.0 / (c.Cp * hs['mq'][i])
    if heat != 'none':
        Tsphi = B['TsTs'] @ D
    if heat == 'literal':
        if hEB in model.phi_rows:
            phiP[model.phi_rows.index(hEB), pEB] = -eta * base
        if hEB in model.posN:
            TrP[model.posN[hEB], pEB] = (B['TrTr'] @ np.eye(nN)[:, model.posN[hEB]] *
                                         (eta * base / (c.Cp * hs['mq'][hEB])))[model.posN[hEB]]
    if heat in ('chainTr', 'chainBoth') and hEB in model.posS:
        g = hs['dTrS_dTrN'][model.posS[hEB]]
        if g.sum() > 0:
            dTr_sl = eta * base / (c.Cp * hs['mq'][hEB])        # per unit Delta spec_P
            e = np.where(g > 1e-14, dTr_sl / g.sum(), 0.0)
            TrP[:, pEB] = sign * (B['TrTr'] @ e)
    if heat in ('chainPhi', 'chainBoth') and hEB in model.posS:
        out = [k for k in range(model.NP) if hs['sf'][k] == hEB]
        tot = sum(hs['am'][k] for k in out)
        for k in out:
            j = hs['st'][k]
            if j in model.phi_rows and j not in model.posS:
                phiP[model.phi_rows.index(j), pEB] += sign * (-eta * base) * hs['am'][k] / tot
    return dict(PQ=PQ, fP=fP, phiP=phiP, Tsphi=Tsphi, TrP=TrP,
                meta=dict(pq_mode=pq_mode, gas=gas, heat=heat, sign=sign))


ABLATION = {
    'a_PQ_only': dict(gas='none', heat='none'),
    'b_heat_literal': dict(gas='none', heat='literal'),
    'b_heat_chainTr+': dict(gas='none', heat='chainTr', sign=+1),
    'b_heat_chainTr-': dict(gas='none', heat='chainTr', sign=-1),
    'b_heat_chainPhi+': dict(gas='none', heat='chainPhi', sign=+1),
    'b_heat_chainPhi-': dict(gas='none', heat='chainPhi', sign=-1),
    'c_gas_literal': dict(gas='literal', heat='none'),
    'd_all_literal': dict(gas='literal', heat='literal'),
    'd_all_chainBoth+': dict(gas='literal', heat='chainBoth', sign=+1),
    'd_all_chainBoth-': dict(gas='literal', heat='chainBoth', sign=-1),
}


def indices(model, x, ablation=ABLATION, with_closed=True):
    """All indices at a converged point.  J_r/J_R from the paper-structure J (closed and
    generic) and from the exact J (generic)."""
    Jp = model.jacobian(x, 'paper')
    Je = model.jacobian(x, 'exact')
    out = dict(n_J=int(Jp.shape[0]), n_Jr=len(model.pq),
               smin_J_paper=smin(Jp), smin_J_exact=smin(Je),
               cond_J_paper=float(np.linalg.cond(Jp)))
    Jr_g = Jr_generic(model, Jp)
    out['smin_Jr'] = smin(Jr_g)
    out['smin_Jr_exactJ'] = smin(Jr_generic(model, Je))
    if with_closed:
        Jr_c, _, _ = Jr_closed(model, Jp)
        Jr_35 = Jr_eq35(model, Jp)
        out['relerr_Jr_closed_vs_generic'] = float(np.linalg.norm(Jr_c - Jr_g) / np.linalg.norm(Jr_g))
        out['relerr_Jr_eq35_vs_generic'] = float(np.linalg.norm(Jr_35 - Jr_g) / np.linalg.norm(Jr_g))
        B = blocks(model, Jp)
        Jsub = np.delete(np.delete(Jp, np.r_[model.fs['Q']], 0), np.r_[model.xs['V']], 1)
        sd1, ld1 = np.linalg.slogdet(Jp)
        sd2, ld2 = np.linalg.slogdet(Jsub)
        sd3, ld3 = np.linalg.slogdet(Jr_g)
        out['det_identity_logerr'] = float(abs(ld1 - ld2 - ld3)) if sd1 == sd2 * sd3 else float('inf')
    for name, kw in ablation.items():
        maps = build_maps(model, x, Jp, **kw)
        JRg = JR_generic(model, Jp, maps)
        out[f'smin_JR_{name}'] = smin(JRg)
        out[f'smin_JR_{name}_exactJ'] = smin(JR_generic(model, Je, maps))
        if with_closed:
            JRc = JR_closed(model, Jp, maps)
            out[f'relerr_JR_{name}_closed_vs_generic'] = float(np.linalg.norm(JRc - JRg) / np.linalg.norm(JRg))
    return out
