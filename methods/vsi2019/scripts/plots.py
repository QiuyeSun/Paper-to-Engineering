#!/usr/bin/env python3
"""Figures for the paper2019 case-1 report.  usage: plots.py DATADIR FIGDIR
DATADIR = copied-back run output (per-A-set CSVs + analysis.json)."""
import csv
import json
import os
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
from vsi2019.drivers import PAPER  # noqa: E402

# reference categorical palette (dataviz skill), fixed entity -> colour
COL = {'A0': '#2a78d6', 'A1_gascal': '#eb6834', 'A4_qmax35': '#1baf7a', 'A11_gascal_qmax35': '#eda100'}
NAME = {'A0': 'A0 (Mendeley gas)', 'A1_gascal': 'A1 gas calibrated (derived)',
        'A4_qmax35': 'A4 Qmax 35 Mvar (derived)', 'A11_gascal_qmax35': 'A11 gas-cal + Qmax 35 (derived)'}
PAPERC = '#52514e'
TXT = '#0b0b0b'
plt.rcParams.update({'font.size': 9, 'axes.edgecolor': '#8a8984', 'axes.labelcolor': TXT,
                     'xtick.color': '#52514e', 'ytick.color': '#52514e', 'axes.grid': True,
                     'grid.color': '#e6e5e0', 'grid.linewidth': 0.6, 'axes.spines.top': False,
                     'axes.spines.right': False, 'figure.facecolor': 'white', 'legend.frameon': False})


def read(datadir, aset, kind):
    rows = []
    with open(os.path.join(datadir, aset, f'{kind}.csv')) as fh:
        for r in csv.DictReader(fh):
            if r['converged'] == 'True':
                rows.append({k: (float(v) if k not in ('switched', 'converged') and v not in ('', None) else v)
                             for k, v in r.items()})
    return rows


def col(rows, key, scale=1.0):
    return np.array([r['grid'] for r in rows]), np.array([r[key] * scale for r in rows])


def paper(ax, x, y, label='paper (digitised)'):
    ax.plot(x, y, 'o', mfc='white', mec=PAPERC, mew=1.2, ms=5, label=label, zorder=5)


def fig23(datadir, figdir, kind):
    sets = ['A0', 'A1_gascal', 'A4_qmax35'] if kind == 'fig2' else ['A0', 'A1_gascal', 'A11_gascal_qmax35']
    xs = PAPER['fig2_dS'] if kind == 'fig2' else PAPER['fig3_dPhi']
    xl = 'ΔS at bus 7 (p.u., constant pf)' if kind == 'fig2' else 'ΔΦ heat load at nodes 6+7 (MW)'
    fig, axs = plt.subplots(1, 3, figsize=(11.5, 3.5), constrained_layout=True)
    for a in sets:
        rr = read(datadir, a, kind)
        for ax, key, sc in ((axs[0], 'smin_J_paper', 100), (axs[1], 'smin_Jr', 1), (axs[2], 'smin_JR_a_PQ_only', 1)):
            if kind == 'fig2' and a == 'A1_gascal' and key != 'smin_J_paper':
                continue          # identical to A0 (gas does not feed back to the grid)
            x, y = col(rr, key, sc)
            top = a == 'A0' and key != 'smin_J_paper'
            ax.plot(x, y, '--' if top else '-', color=COL[a], lw=1.4 if top else 1.6, label=NAME[a],
                    zorder=4 if top else 3)
    paper(axs[0], xs, PAPER[f'{kind}_J100']); paper(axs[1], xs, PAPER[f'{kind}_Jr']); paper(axs[2], xs, PAPER[f'{kind}_JR'])
    axs[0].set_title('σmin(J) × 100  (unit dependent)', fontsize=9, loc='left')
    axs[1].set_title('σmin(J_r)', fontsize=9, loc='left')
    axs[2].set_title('σmin(J_R), variant (a) M_P→Q only', fontsize=9, loc='left')
    for ax in axs:
        ax.set_xlabel(xl); ax.set_ylim(bottom=0)
    axs[2].legend(loc='upper right', fontsize=7.5)
    axs[0].legend(loc='lower left', fontsize=7.5)
    tag = 'Fig. 2 replica: electric-load ramp' if kind == 'fig2' else 'Fig. 3 replica: heat-load ramp'
    fig.suptitle(tag + ' (lines: this reproduction, circles: paper)', fontsize=10, x=0.01, ha='left')
    p = os.path.join(figdir, f'{kind}_replica.png'); fig.savefig(p, dpi=150); plt.close(fig)
    return p


def fig4(datadir, figdir):
    sets = ['A0', 'A1_gascal', 'A11_gascal_qmax35']
    fig, axs = plt.subplots(1, 3, figsize=(11.5, 3.4), constrained_layout=True)
    for a in sets:
        rr = read(datadir, a, 'fig3')
        for ax, key in ((axs[0], 'V5'), (axs[1], 'P_EB'), (axs[2], 'p6_bar')):
            x, y = col(rr, key)
            ax.plot(x, y, '-', color=COL[a], lw=1.6, label=NAME[a])
    v5 = PAPER['fig4_V5']; paper(axs[0], list(v5), list(v5.values()))
    paper(axs[1], [0, 280], [95.3, 377.1], 'paper text (95.3 → 377.1)')
    axs[1].plot([280], [352], 's', mfc='white', mec=PAPERC, ms=5, label='paper figure (~352)')
    p6 = PAPER['fig4_p6_bar']; paper(axs[2], list(p6), list(p6.values()))
    axs[0].set_title('V5 (p.u.)', fontsize=9, loc='left'); axs[1].set_title('P_EB (MW)', fontsize=9, loc='left')
    axs[2].set_title('gas node 6 pressure (bar)', fontsize=9, loc='left')
    for ax in axs:
        ax.set_xlabel('ΔΦ (MW)'); ax.set_xlim(-5, 290)
    axs[1].legend(loc='upper left', fontsize=7.5)
    axs[2].legend(loc='lower left', fontsize=7.5)
    fig.suptitle('Fig. 4 replica: traces along the heat-load ramp (A1/A11 gas side calibrated to p6 at 0 and 160 MW)',
                 fontsize=10, x=0.01, ha='left')
    p = os.path.join(figdir, 'fig4_replica.png'); fig.savefig(p, dpi=150); plt.close(fig)
    return p


def ablation(datadir, figdir):
    var = [('smin_JR_a_PQ_only', '(a) M_P→Q only = (b)/(c)/(d) literal', '#2a78d6', '-'),
           ('smin_JR_b_heat_chainTr+', '(b) constructed heat chain Tr, +sign (≈ chainPhi −)', '#eb6834', '-'),
           ('smin_JR_b_heat_chainTr-', '(b) constructed heat chain Tr, −sign (≈ chainPhi +)', '#1baf7a', '-'),
           ('smin_JR_d_all_chainBoth+', '(d) both chains, +sign', '#eda100', '--')]
    fig, axs = plt.subplots(1, 2, figsize=(11, 3.6), constrained_layout=True)
    for ax, (kind, a) in zip(axs, (('fig2', 'A0'), ('fig3', 'A1_gascal'))):
        rr = read(datadir, a, kind)
        for key, lab, c, ls in var:
            x, y = col(rr, key)
            ax.plot(x, y, ls, color=c, lw=1.6, label=lab)
        x, y = col(rr, 'smin_Jr')
        ax.plot(x, y, ':', color='#8a8984', lw=1.4, label='σmin(J_r) for reference')
        xs = PAPER['fig2_dS'] if kind == 'fig2' else PAPER['fig3_dPhi']
        paper(ax, xs, PAPER[f'{kind}_JR'], 'paper J_R')
        ax.set_xlabel('ΔS (p.u.)' if kind == 'fig2' else 'ΔΦ (MW)'); ax.set_ylim(bottom=0)
        ax.set_title(('Fig. 2 path, A0' if kind == 'fig2' else 'Fig. 3 path, A1 gas-cal') + ': σmin(J_R) by map variant',
                     fontsize=9, loc='left')
    h, l = axs[0].get_legend_handles_labels()
    fig.legend(h, l, loc='lower center', ncol=3, fontsize=7.5, bbox_to_anchor=(0.5, -0.12))
    fig.suptitle('J_R ablation (spec 12.5): gas maps and literal heat maps change nothing; constructed heat maps move J_R ±25-40 % away from the paper',
                 fontsize=9.5, x=0.01, ha='left')
    p = os.path.join(figdir, 'jr_ablation.png'); fig.savefig(p, dpi=150, bbox_inches='tight'); plt.close(fig)
    return p


def sensitivity(datadir, figdir):
    A = json.load(open(os.path.join(datadir, 'analysis.json')))['asets']
    names = list(A)
    fig, axs = plt.subplots(1, 2, figsize=(11, 4.4), constrained_layout=True)
    for ax, kind, (s0, s1), col_ in ((axs[0], 'fig2', (0.8, 1.0), 2.0), (axs[1], 'fig3', (80, 120), 280)):
        ax.axvspan(s0, s1, color='#e6e5e0', zorder=0, label='paper: switching interval')
        ax.axvline(col_, color=PAPERC, lw=1.2, ls='--', label='paper: σmin → 0')
        for i, a in enumerate(names):
            e = A[a][kind]['events']
            y = len(names) - 1 - i
            if e['first_7'] is not None:
                ax.plot(e['first_7'], y, 'o', color='#2a78d6', ms=6, label='1st PV→PQ' if i == 0 else None)
            if e['first_8'] is not None:
                ax.plot(e['first_8'], y, 's', color='#1baf7a', ms=5, label='2nd PV→PQ' if i == 0 else None)
            nose = e.get('nose')
            if nose is not None:
                gas = e.get('limit_type') == 'gas'
                ax.plot(nose, y, 'x' if gas else 'D', color='#e34948' if gas else '#6250d6', ms=6,
                        label=None)
        ax.plot([], [], 'D', color='#6250d6', label='last solvable point: voltage')
        ax.plot([], [], 'x', color='#e34948', label='last solvable point: gas infeasible')
        ax.plot([], [], 'D', color='#6250d6', alpha=0)
        ax.set_yticks(range(len(names))); ax.set_yticklabels(names[::-1], fontsize=7.5)
        ax.set_xlabel('ΔS (p.u.)' if kind == 'fig2' else 'ΔΦ (MW)')
        ax.set_title(('Fig. 2 path' if kind == 'fig2' else 'Fig. 3 path') + ': events per assumption set',
                     fontsize=9, loc='left')
    axs[1].legend(loc='lower left', fontsize=7)
    p = os.path.join(figdir, 'assumption_sensitivity.png'); fig.savefig(p, dpi=150); plt.close(fig)
    return p


def jshare(datadir, figdir):
    """sigma_min(J) under unit systems along both ramps (A0) and heat-block value."""
    fig, axs = plt.subplots(1, 2, figsize=(11, 3.4), constrained_layout=True)
    for ax, kind in zip(axs, ('fig2', 'fig3')):
        rr = read(datadir, 'A0', kind)
        for key, lab, c in (('smin_J_paper', 'U0: kcf/h, psia (A0)', '#2a78d6'),
                            ('smin_J_U1_Mm3h_bar', 'U1: Mm³/h, bar', '#eb6834'),
                            ('smin_J_U2_gas_pu', 'U2: gas p.u. (demand, p_ref)', '#1baf7a'),
                            ('smin_block_heat', 'heat sub-block only', '#eda100')):
            x, y = col(rr, key, 100)
            ax.plot(x, y, '-' if key != 'smin_block_heat' else '--', color=c, lw=1.6, label=lab)
        xs = PAPER['fig2_dS'] if kind == 'fig2' else PAPER['fig3_dPhi']
        paper(ax, xs, PAPER[f'{kind}_J100'], 'paper J×100')
        ax.set_ylim(bottom=0); ax.set_xlabel('ΔS (p.u.)' if kind == 'fig2' else 'ΔΦ (MW)')
        ax.set_title(('Fig. 2' if kind == 'fig2' else 'Fig. 3') + ' path, A0: σmin(J)×100 by unit system', fontsize=9, loc='left')
    axs[0].legend(loc='lower left', fontsize=7)
    p = os.path.join(figdir, 'j_unit_dependence.png'); fig.savefig(p, dpi=150); plt.close(fig)
    return p


if __name__ == '__main__':
    d, f = sys.argv[1], sys.argv[2]
    os.makedirs(f, exist_ok=True)
    for p in (fig23(d, f, 'fig2'), fig23(d, f, 'fig3'), fig4(d, f), ablation(d, f), sensitivity(d, f), jshare(d, f)):
        print(p)
