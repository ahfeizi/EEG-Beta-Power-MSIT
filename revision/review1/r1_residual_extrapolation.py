r"""Review round 1: does the 31-40 Hz fall of the residual continue beyond 40 Hz? (decision log §11ag-2, descriptive only)

    python r1_residual_extrapolation.py --stage4 <outRoot>/stage4 --roi-dir <eegOutRoot>/stage4/roi
        --stage1 <outRoot>/review1/residual_trend --out-dir <outRoot>/review1/residual_extrapolation

The fixed aperiodic-only fit of each participant (2-40 Hz, frozen code, not refitted) is extrapolated to 47 Hz; residual =
log10 power - curve in every Welch bin from 31 to 47 Hz; OLS slopes in Hz over 31-35, 35-40 and 40-47 Hz, and over
40-46 Hz as a check on the edge of the 50 Hz band-stop filter. No gate, no test, no simulation.
Stops unless noise_31_40Hz and the stored Stage 1 slope are reproduced within 1e-9 in all 39. Never overwrites.
"""
import argparse
import json
import os

import numpy as np

import r1_common as rc
from r1_residual_trend import fit

core = rc.core
TOL = 1e-9
RANGES = dict(slope_31_35=(31, 35, 9), slope_35_40=(35, 40, 11), slope_40_47=(40, 47, 15), slope_40_46=(40, 46, 13))
R_CONTINUES = 0.5                                          # §11ag-2: counting convention, not a criterion
EXCESS_CLEAR = 0.50


def ols_slope(f, y):
    fc = f - f.mean()
    return float(fc @ (y - y.mean()) / (fc @ fc))


def pattern(early, late):
    if early >= 0:
        return 'no early decline'
    return 'continues' if late / early >= R_CONTINUES else 'flattens'


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for a in ('--stage4', '--roi-dir', '--stage1', '--out-dir'):
        ap.add_argument(a, required=True)
    args = ap.parse_args()
    assert pattern(-1, -0.5) == 'continues' and pattern(-1, -0.49) == pattern(-1, 0.2) == 'flattens'
    assert pattern(0.1, -1) == 'no early decline'

    inputs = dict(extraction=os.path.join(args.stage4, 'stage4_extraction_fixedonly.csv'),
                  stage1_values=os.path.join(args.stage1, 'r1_residual_trend_values.csv'))
    outs = [os.path.join(args.out_dir, f'r1_residual_extrapolation{s}') for s in ('_slopes.csv', '_residuals.csv', '.json')]
    rc.refuse_existing(outs)
    ext = {r['subject']: r for r in rc.read_csv(inputs['extraction'])}
    st1 = rc.read_csv(inputs['stage1_values'])
    assert len(st1) == 39

    rows, res, dev = [], [], []
    for v in st1:
        s = v['subject']
        inputs[f'roi_{s}'] = os.path.join(args.roi_dir, f'{s}_rest_roi.mat')
        rec = core.load_roi(inputs[f'roi_{s}'])
        freqs, psd = core.welch_runs(rec['runs'], rec['fs'])
        ap_fit = fit(freqs, psd, s)
        m = (freqs >= 31) & (freqs <= 47)
        f = freqs[m]
        r = np.log10(psd[m]) - core.gen_aperiodic(f, ap_fit['params'], core.APERIODIC_MODE)
        assert f.size == 33
        m40 = f <= 40
        dev += [abs(np.std(r[m40], ddof=1) - float(ext[s]['noise_31_40Hz'])),
                abs(ols_slope(f[m40], r[m40]) - float(v['slope_per_hz'])),
                abs(ap_fit['params'][1] - float(ext[s]['exponent_fixed']))]
        row = dict(subject=s, class_p95=v['class_p95'], excess_T=float(v['excess_T']))
        for k, (lo, hi, n) in RANGES.items():
            q = (f >= lo) & (f <= hi)
            assert q.sum() == n
            row[k] = ols_slope(f[q], r[q])
        for tag in ('40_47', '40_46'):
            late = row[f'slope_{tag}']
            row[f'R_{tag}'] = late / row['slope_31_35'] if row['slope_31_35'] < 0 else ''
            row[f'pattern_{tag}'] = pattern(row['slope_31_35'], late)
        rows.append(row)
        res.append(dict(subject=s, class_p95=v['class_p95'], **{f'{x:.1f}': float(y) for x, y in zip(f, r)}))
    if max(dev) > TOL:
        raise SystemExit(f'stored values not reproduced (largest deviation {max(dev):.3g}): stop, nothing written')

    summary = {}
    for c in ('no_peak', 'peak'):
        for sub, keep in (('all', lambda x: True), ('excess_T_ge_0.50', lambda x: x['excess_T'] >= EXCESS_CLEAR)):
            g = [x for x in rows if x['class_p95'] == c and keep(x)]
            d = dict(n=len(g))
            for k in RANGES:
                z = np.array([x[k] for x in g])
                d[k] = dict(zip(('q1', 'median', 'q3'), map(float, np.percentile(z, [25, 50, 75]))), n_negative=int((z < 0).sum()))
            for tag in ('40_47', '40_46'):
                z = [x[f'R_{tag}'] for x in g if x[f'R_{tag}'] != '']
                d[f'R_{tag}'] = dict(zip(('q1', 'median', 'q3'), map(float, np.percentile(z, [25, 50, 75]))), n=len(z))
                d[f'pattern_{tag}'] = {p: sum(x[f'pattern_{tag}'] == p for x in g)
                                       for p in ('continues', 'flattens', 'no early decline')}
            summary[f'{c}/{sub}'] = d
    curves = {c: {k: float(np.median([x[k] for x in res if x['class_p95'] == c])) for k in res[0] if k[0].isdigit()}
              for c in ('no_peak', 'peak')}

    os.makedirs(args.out_dir, exist_ok=True)
    rc.write_csv(outs[0], rows)
    rc.write_csv(outs[1], res)
    with open(outs[2], 'w', encoding='utf-8') as fh:
        json.dump(dict(rule='decision log §11ag-2 (descriptive only)', max_abs_dev=max(dev), summary=summary,
                       median_residual_by_class=curves, provenance=rc.provenance(__file__, inputs)), fh, indent=2,
                  ensure_ascii=False)
    print('largest deviation', max(dev))
    for k, d in summary.items():
        print(k, json.dumps(d))
    for r in sorted(rows, key=lambda x: (x['class_p95'], -x['excess_T'])):
        print(r['class_p95'], r['subject'], f"exT {r['excess_T']:.2f}", *(f'{r[k]:+.4f}' for k in RANGES),
              r['pattern_40_47'], '|', r['pattern_40_46'])
    print({c: {k: round(x, 3) for k, x in d.items() if k.endswith('.0')} for c, d in curves.items()})


if __name__ == '__main__':
    main()
