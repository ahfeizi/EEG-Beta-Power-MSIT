r"""Review round 1: spectra of four reclassified participants with both thresholds, for the supervisor (decision log §11al).

    python r1_fig_reclassified.py --out-root <outRoot> --out-dir <outRoot>/review1/fig_reclassified

Needs matplotlib, not fooof: curves come from r1_component_provenance.py, peaks and thresholds from the stored outputs.
Top: ROI spectrum, fixed aperiodic component of the full fit, both p95 thresholds at their height above it.
Bottom: the same relative to the aperiodic fit, so that the thresholds are horizontal. Not a manuscript figure.
Stops unless the markers reproduce both stored classes. Never overwrites.
"""
import argparse
import csv
import hashlib
import json
import math
import os

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

BAND = (13.0, 30.0)
PRI, DET, APER = '#d62728', '#2a78d6', '#6b6b6b'


def rd(path):
    with open(path, newline='', encoding='utf-8') as fh:
        return list(csv.DictReader(fh))


def sha(path):
    with open(path, 'rb') as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def mark(detected, size):
    """Left half: primary calibration; right half: detrended calibration. Filled: detected."""
    p, d = detected
    if p == d:
        return dict(marker='o', ms=size, ls='none', mec='black', mew=1.2, mfc='black' if p else 'white')
    return dict(marker='o', ms=size, ls='none', mec='black', mew=1.2, fillstyle='right', mfc='black', markerfacecoloralt='white')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--out-root', required=True)
    ap.add_argument('--out-dir', required=True)
    a = ap.parse_args()
    R = lambda *x: os.path.join(a.out_root, *x)
    inp = dict(curves=R('review1', 'component_provenance', 'r1_component_provenance_figure_curves.csv'),
               choice=R('review1', 'component_provenance', 'r1_component_provenance.json'),
               peaks=R('stage4', 'peak_detection', 'peaks_all_in_range.csv'), primary=R('stage4', 'peak_detection', 'peaks_primary.csv'),
               detrended=R('review1', 'detrended_thresholds', 'report', 'r1_detrended_report_subjects.csv'))
    outs = [os.path.join(a.out_dir, f'reclassified_spectra{e}') for e in ('.png', '.pdf', '.json')]
    for p in outs:
        if os.path.exists(p):
            raise SystemExit(f'output exists, not overwritten: {p}')
    with open(inp['choice'], encoding='utf-8') as fh:
        subs = json.load(fh)['figure_subjects']
    pri = {r['subject']: r for r in rd(inp['primary'])}
    det = {r['subject']: r for r in rd(inp['detrended'])}
    curves, peaks = {}, {}
    for r in rd(inp['curves']):
        curves.setdefault(r['subject'], []).append([float(r[k]) for k in ('freq_hz', 'log10_power', 'aperiodic_fit', 'full_model')])
    for r in rd(inp['peaks']):
        peaks.setdefault(r['subject'], []).append((float(r['cf']), float(r['pw'])))

    plt.rcParams.update({'font.size': 9, 'axes.linewidth': 0.8, 'pdf.fonttype': 42})
    fig, axes = plt.subplots(2, 4, figsize=(13.2, 7.4), sharex=True, sharey='row', gridspec_kw=dict(height_ratios=(1.15, 1)))
    info = []
    for col, s in enumerate(subs):
        t_pri, t_det = float(pri[s]['thr_p95']), float(det[s]['thr_p95_detrended'])
        f, y, base, full = zip(*curves[s])
        lo, hi = math.log10(f[0]), math.log10(f[-1])       # fixed model: a straight line in log10 f
        slope = (base[-1] - base[0]) / (hi - lo)
        offset = base[0] - slope * lo
        level = lambda x: offset + slope * math.log10(x)
        assert max(abs(level(x) - b) for x, b in zip(f, base)) < 1e-9
        inb = [x for x in f if BAND[0] <= x <= BAND[1]]
        top, bot = axes[0, col], axes[1, col]
        for ax in (top, bot):
            ax.axvspan(*BAND, color='#e3ecf6', lw=0, zorder=0)
            ax.spines[['top', 'right']].set_visible(False)
        top.plot(f, y, color='black', lw=1.3, zorder=3)
        top.plot(f, base, color=APER, lw=1.4, ls=(0, (1, 1.2)), zorder=2)
        top.plot(inb, [level(x) + t_pri for x in inb], color=PRI, lw=1.8, ls=(0, (4, 2)), zorder=4)
        top.plot(inb, [level(x) + t_det for x in inb], color=DET, lw=1.8, zorder=4)
        bot.axhline(0, color=APER, lw=1.4, ls=(0, (1, 1.2)), zorder=2)
        bot.plot(f, [p - b for p, b in zip(y, base)], color='black', lw=1.0, zorder=3)
        bot.plot(f, [m - b for m, b in zip(full, base)], color='#e08a00', lw=1.4, zorder=3)
        bot.plot(BAND, (t_pri, t_pri), color=PRI, lw=1.8, ls=(0, (4, 2)), zorder=4)
        bot.plot(BAND, (t_det, t_det), color=DET, lw=1.8, zorder=4)
        bot.set_title(f'threshold: primary {t_pri:.2f}, detrended {t_det:.2f}', fontsize=9)
        states = []
        for k, (cf, pw) in enumerate(peaks[s]):
            d = (pw >= t_pri, pw >= t_det)
            top.plot(cf, level(cf) + pw, zorder=6, **mark(d, 8 if k == 0 else 5.5))
            bot.plot(cf, pw, zorder=6, **mark(d, 8 if k == 0 else 5.5))
            states.append(dict(cf=cf, pw=pw, detected_primary=d[0], detected_detrended=d[1]))
        cf, pw = peaks[s][0]
        assert pw == max(p for _, p in peaks[s])
        cls = tuple('peak' if states[0][k] else 'no_peak' for k in ('detected_primary', 'detected_detrended'))
        assert cls == (pri[s]['class_p95'], det[s]['class_p95_detrended']) == ('no_peak', 'peak'), s
        top.set_title(f'{s}\ntallest peak: {cf:.1f} Hz, height {pw:.2f}', fontsize=10)
        info.append(dict(subject=s, thr_primary=t_pri, thr_detrended=t_det, peaks=states))
    axes[0, 0].set_ylabel('log$_{10}$ power (µV²/Hz)')
    axes[1, 0].set_ylabel('log$_{10}$ power above the aperiodic fit')
    axes[0, 0].set_xlim(2, 40)
    axes[0, 0].set_xticks([2, 10, 20, 30, 40])
    for ax in axes[1]:
        ax.set_xlabel('Frequency (Hz)')
    h = [Line2D([], [], color='black', lw=1.3), Line2D([], [], color=APER, lw=1.4, ls=(0, (1, 1.2))), Line2D([], [], color='#e08a00', lw=1.4),
         Patch(color='#e3ecf6'), Line2D([], [], color=PRI, lw=1.8, ls=(0, (4, 2))), Line2D([], [], color=DET, lw=1.8),
         Line2D([], [], **mark((False, True), 8)), Line2D([], [], **mark((False, False), 8))]
    fig.legend(h, ['ROI spectrum', 'aperiodic fit (fixed model)', 'fitted peaks', 'beta band (13–30 Hz)', 'primary threshold (pre-registered)',
                   'detrended threshold (post-hoc, lenient)', 'peak detected with the detrended threshold only', 'peak detected with neither'],
               loc='lower center', ncol=4, frameon=False, fontsize=9)
    fig.tight_layout(rect=(0, 0.085, 1, 1), w_pad=1.2)
    os.makedirs(a.out_dir, exist_ok=True)
    fig.savefig(outs[0], dpi=200)
    fig.savefig(outs[1])
    with open(outs[2], 'w', encoding='utf-8') as fh:
        json.dump(dict(rule='decision log §11al', panels=info, script_sha256=sha(os.path.abspath(__file__)),
                       inputs={k: dict(path=v, sha256=sha(v)) for k, v in inp.items()}, matplotlib=matplotlib.__version__), fh, indent=2, ensure_ascii=False)
    print(json.dumps(info))


if __name__ == '__main__':
    main()
