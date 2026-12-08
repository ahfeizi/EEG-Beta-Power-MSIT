r"""Review round 1: Supplementary Figure S2 redrawn with current labels (decision log §11ak, descriptive).

    python r1_fig_s2_nearedge.py --csv <Rest_Output>/nearEdge_sensitivity_analysis.csv --out-dir <outRoot>/review1/fig_s2_nearedge

Plots the stored counts of legacy_v1/statistics/sensitivity_nearedge_threshold.m; nothing is recomputed.
Stops unless the counts at 0.5 Hz are those of Table 1. Never overwrites.
"""
import argparse
import csv
import hashlib
import json
import os

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

# CSV name: (name in Table 1, count in Table 1, colour, marker); legend order follows the lines from top to bottom
METHODS = {
    'SGF_raw': ('Savitzky-Golay (raw spectrum)', 37, '#1b8a5a', 'D'),
    'FOOOF_fixed': ('FOOOF/specparam (fixed)', 24, '#c99700', '^'),
    'HeuristicDetrend': ('Heuristic detrending', 23, '#d9480f', 's'),
    'AlphaMasked': ('Alpha-masked reanalysis', 22, '#2a78d6', 'o'),
    'FOOOF_knee': ('FOOOF/specparam (knee)', 20, '#8e44ad', 'v'),
}
N = 42


def sha(path):
    with open(path, 'rb') as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--csv', required=True)
    ap.add_argument('--out-dir', required=True)
    a = ap.parse_args()
    outs = [os.path.join(a.out_dir, f'figureS2_nearedge_v2{e}') for e in ('.png', '.pdf', '.json')]
    for p in outs:
        if os.path.exists(p):
            raise SystemExit(f'output exists, not overwritten: {p}')

    data = {}
    with open(a.csv, newline='', encoding='utf-8-sig') as fh:
        for r in csv.DictReader(fh):
            assert int(r['nDetected']) == N and int(r['nNoDetection']) == 0      # every count is a maximum near a band edge
            assert int(r['nEdge']) == int(r['nWithoutStablePeak'])
            data.setdefault(r['method'], {})[float(r['threshold_Hz'])] = int(r['nEdge'])
    assert set(data) == set(METHODS)
    for m, (_, table1, _, _) in METHODS.items():
        assert len(data[m]) == 8 and data[m][0.5] == table1, m

    plt.rcParams.update({'font.size': 9, 'axes.linewidth': 0.7, 'pdf.fonttype': 42})
    fig, ax = plt.subplots(figsize=(6.5, 4.2))
    ax.axhline(N / 2, color='0.55', lw=0.9, ls=':', zorder=1)
    ax.axvline(0.5, color='0.55', lw=0.9, ls='--', zorder=1)
    for m, (name, _, color, mk) in METHODS.items():
        x = sorted(data[m])
        ax.plot(x, [data[m][k] for k in x], color=color, lw=1.6, marker=mk, ms=5.5, mec='white', mew=0.6, label=name, zorder=3, clip_on=False)
    ax.text(0.53, 3, '0.5 Hz (Table 1)', color='0.3', fontsize=8, va='center')
    ax.annotate('half of the sample (n = 21)', xy=(1.75, N / 2), xytext=(1.75, 15.5), color='0.3', fontsize=8, ha='center', va='center',
                arrowprops=dict(arrowstyle='-', color='0.55', lw=0.7))
    ax.set(xlim=(0, 2.04), ylim=(0, N), xlabel='Near-edge threshold (Hz)', ylabel='Participants flagged as having\nno detectable peak (of 42)')
    ax.set_xticks([0, 0.5, 1.0, 1.5, 2.0])
    ax.set_yticks(range(0, 43, 7))
    ax.spines[['top', 'right']].set_visible(False)
    fig.legend(loc='upper center', ncol=3, frameon=False, fontsize=8, columnspacing=1.6, handlelength=2.2)
    fig.tight_layout(rect=(0, 0, 1, 0.90))
    os.makedirs(a.out_dir, exist_ok=True)
    fig.savefig(outs[0], dpi=300)
    fig.savefig(outs[1])
    with open(outs[2], 'w', encoding='utf-8') as fh:
        json.dump(dict(rule='decision log §11ak', input=dict(path=a.csv, sha256=sha(a.csv)), plotted={METHODS[m][0]: data[m] for m in METHODS},
                       script_sha256=sha(os.path.abspath(__file__)), matplotlib=matplotlib.__version__), fh, indent=2, ensure_ascii=False)
    print('written', outs[0])


if __name__ == '__main__':
    main()
