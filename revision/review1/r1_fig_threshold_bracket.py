r"""Review round 1: Supplementary Figure S5, the two threshold calibrations per participant (decision log §11ak, descriptive).

    python r1_fig_threshold_bracket.py --out-root <outRoot> --out-dir <outRoot>/review1/fig_threshold_bracket

Needs matplotlib, not fooof: every plotted value is read from existing outputs (Figure 1 export, §11ai residuals, stored peaks,
§11aj classes and thresholds). Panels: the 13 participants who change class, sub-17, and 4 reference participants with a
peak at both calibrations, taken at ranks 1, 9, 16 and 24 of the 24 by tallest PW minus the current threshold.
Stops unless the markers reproduce both stored classes in every panel. Never overwrites.
"""
import argparse
import csv
import hashlib
import json
import os

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

BAND = (13.0, 30.0)
CAL = (31.0, 40.0)
REF_RANKS = (1, 9, 16, 24)
Y = (-0.35, 0.95)
CUR, DET, APO = '#d62728', '#2a78d6', '#1b8a5a'


def rd(path):
    with open(path, newline='', encoding='utf-8') as fh:
        return list(csv.DictReader(fh))


def sha(path):
    with open(path, 'rb') as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def clip_marks(ax, xs, ys, color):
    """One triangle at the axis edge for every run of values outside the shared scale; returns their number."""
    n, run = 0, []
    for x, y in list(zip(xs, ys)) + [(None, 0.0)]:
        side = 1 if y > Y[1] else -1 if y < Y[0] else 0
        if run and side != run[0][1]:
            ax.plot(sum(r[0] for r in run) / len(run), Y[1] if run[0][1] > 0 else Y[0], ls='none', marker='^' if run[0][1] > 0 else 'v',
                    ms=4, color=color, clip_on=False, zorder=6)
            n, run = n + 1, []
        if side:
            run.append((x, side))
    return n


def marker(st):
    return dict(marker='o', ms=6, ls='none', mew=1.1, markeredgecolor='black', markerfacecoloralt='white',
                fillstyle='left' if st == 'left' else 'full', markerfacecolor='white' if st == 'none' else 'black')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--out-root', required=True)
    ap.add_argument('--out-dir', required=True)
    a = ap.parse_args()
    R = lambda *x: os.path.join(a.out_root, *x)
    inp = dict(curves=R('review1', 'fig1_stage4_run2', 'fig1_stage4_plotted.csv'),
               residual=R('review1', 'residual_extrapolation', 'r1_residual_extrapolation_residuals.csv'),
               peaks=R('stage4', 'peak_detection', 'peaks_all_in_range.csv'),
               report=R('review1', 'detrended_thresholds', 'report', 'r1_detrended_report_subjects.csv'))
    outs = [os.path.join(a.out_dir, f'figureS5_threshold_bracket{e}') for e in ('.png', '.pdf', '.json')]
    for p in outs:
        if os.path.exists(p):
            raise SystemExit(f'output exists, not overwritten: {p}')

    rep = {r['subject']: r for r in rd(inp['report'])}
    margin = lambda s: float(rep[s]['pw'] or 0) - float(rep[s]['thr_p95_original'])
    cls = lambda s: (rep[s]['class_p95_original'], rep[s]['class_p95_detrended'])
    by = lambda c: sorted((s for s in rep if cls(s) == c), key=margin, reverse=True)
    changed, same, both = by(('no_peak', 'peak')), by(('no_peak', 'no_peak')), by(('peak', 'peak'))
    assert (len(changed), same, len(both)) == (13, ['sub-17'], 24)
    refs = [both[k - 1] for k in REF_RANKS]
    panels = changed + same + refs

    curves, peaks = {}, {}
    for r in rd(inp['curves']):
        if r['freq_hz'] and not r['rank']:
            curves.setdefault(r['subject'], {}).setdefault(r['element'], []).append((float(r['freq_hz']), float(r['value'])))
    for r in rd(inp['peaks']):
        peaks.setdefault(r['subject'], []).append((float(r['cf']), float(r['pw'])))
    resid = {r['subject']: [(float(k), float(v)) for k, v in r.items() if k[0].isdigit()] for r in rd(inp['residual'])}
    elements = sorted(next(iter(curves.values())))
    assert len(elements) == 2 and 'data_residual' in elements
    model = next(e for e in elements if e != 'data_residual')

    plt.rcParams.update({'font.size': 8, 'axes.linewidth': 0.7, 'pdf.fonttype': 42})
    fig, axes = plt.subplots(4, 5, figsize=(10.4, 8.6), sharex=True, sharey=True)
    info = []
    for ax, s in zip(axes.flat, panels):
        t_cur, t_det = float(rep[s]['thr_p95_original']), float(rep[s]['thr_p95_detrended'])
        top = max((pw for _, pw in peaks.get(s, [])), default=0.0)
        assert ('peak' if top >= t_cur else 'no_peak', 'peak' if top >= t_det else 'no_peak') == cls(s), s
        assert max(t_cur, t_det) < Y[1]
        ax.axvspan(*BAND, color='#dbe7f3', lw=0, zorder=0)
        ax.axvspan(*CAL, color='#ececec', lw=0, zorder=0)
        ax.axhline(0, color='0.75', lw=0.5, zorder=1)
        n_clip = 0
        for pts, kw in ((curves[s]['data_residual'], dict(color='0.40', lw=0.7, zorder=2)),
                        (curves[s][model], dict(color='black', lw=1.3, zorder=3)), (resid[s], dict(color=APO, lw=1.3, zorder=4))):
            x, y = zip(*pts)
            ax.plot(x, y, **kw)
            n_clip += clip_marks(ax, x, y, kw['color'])
        ax.plot(BAND, (t_cur, t_cur), color=CUR, ls=(0, (4, 2)), lw=1.5, zorder=4.2)   # above: both show where they coincide
        ax.plot(BAND, (t_det, t_det), color=DET, ls='-', lw=1.5, zorder=4)
        states = []
        for cf, pw in peaks.get(s, []):
            st = 'full' if pw >= t_cur and pw >= t_det else 'left' if pw >= t_det else 'none'
            assert pw < Y[1]
            ax.plot(cf, pw, zorder=5, **marker(st))
            states.append(dict(cf=cf, pw=pw, state={'full': 'at or above current', 'left': 'between', 'none': 'below both'}[st]))
        group = 'changes class' if s in changed else 'no peak at either' if s in same else 'peak at both'
        ax.set_title(f'{s}: {group}', fontsize=8, pad=5)
        info.append(dict(subject=s, group=group, thr_current=t_cur, thr_detrended=t_det, markers=states, n_clip_marks=n_clip))
    for ax in axes.flat[:18]:
        ax.set_xlim(2, 47)
        ax.set_ylim(*Y)
        ax.set_xticks([10, 20, 30, 40])
        ax.set_yticks([0, 0.4, 0.8])
        ax.spines[['top', 'right']].set_visible(False)
    for ax in axes.flat[18:]:
        ax.axis('off')
    for ax in axes[2, 3:]:
        ax.tick_params(labelbottom=True)
    dot = lambda st: Line2D([], [], **marker(st))
    fig.legend([Line2D([], [], color=CUR, ls=(0, (4, 2)), lw=1.5), Line2D([], [], color=DET, lw=1.5), dot('full'), dot('left'), dot('none'),
                Line2D([], [], color='0.40', lw=0.7), Line2D([], [], color='black', lw=1.3), Line2D([], [], color=APO, lw=1.3),
                Patch(color='#dbe7f3'), Patch(color='#ececec'), Line2D([], [], marker='^', ls='none', ms=4, color='0.4')],
               ['primary threshold (conservative)', 'detrended threshold (lenient)', 'Gaussian at or above the primary threshold',
                'Gaussian at or above the detrended one only', 'Gaussian below both', 'data residual, full fit', 'periodic component, full fit',
                'data residual, aperiodic-only fit (31–47 Hz)', 'beta band (13–30 Hz)', 'calibration band (31–40 Hz)', 'clipped value'],
               loc='center', bbox_to_anchor=(0.80, 0.145), frameon=False, fontsize=8, handlelength=2.4)
    fig.supxlabel('Frequency (Hz)', fontsize=9)
    fig.supylabel('log$_{10}$ power relative to the aperiodic fit', fontsize=9)
    fig.tight_layout(h_pad=1.0, w_pad=0.6)
    os.makedirs(a.out_dir, exist_ok=True)
    fig.savefig(outs[0], dpi=300)
    fig.savefig(outs[1])
    with open(outs[2], 'w', encoding='utf-8') as fh:
        json.dump(dict(rule='decision log §11ak', ref_ranks=REF_RANKS, references=refs, y_range=Y, panels=info,
                       script_sha256=sha(os.path.abspath(__file__)), inputs={k: dict(path=v, sha256=sha(v)) for k, v in inp.items()},
                       matplotlib=matplotlib.__version__), fh, indent=2, ensure_ascii=False)
    print('references', refs, '| clip marks', {i['subject']: i['n_clip_marks'] for i in info if i['n_clip_marks']})


if __name__ == '__main__':
    main()
