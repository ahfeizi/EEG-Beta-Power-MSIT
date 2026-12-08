r"""Review round 1: reclassification at the detrended thresholds (decision log §11ag Stage 2, §11ag-3; post-hoc bracket).

    python r1_detrended_report.py --mode check --stage4 <outRoot>/stage4
    python r1_detrended_report.py --mode real --stage4 <outRoot>/stage4 --detrended <outRoot>/review1/detrended_thresholds
        --out-dir <outRoot>/review1/detrended_thresholds/report

No refit and no simulation: the stored largest beta PW (peaks_primary.csv, split_half.csv) against the thresholds of
r1_detrended_thresholds.py, with the frozen rule (PW >= threshold; poor_fit unchanged). Current thresholds: conservative bound;
detrended thresholds: lenient bound. The pre-registered classification stays primary.
Both modes first reproduce the stored classes, counts and split-half summary from the ORIGINAL thresholds; `check` stops there.
Never overwrites.
"""
import argparse
import json
import os

import numpy as np

import r1_common as rc

from stage4_peak_detection import icc_2_1                   # frozen; path set by r1_common

THR = ('p90', 'p95', 'p99')
BW_LIMIT = 8.0
N_THIRD = 13                                                # §11ag: 13 of 38 is the smallest count above a third
CLASSES = ('peak', 'no_peak', 'poor_fit')


def load_json(path):
    with open(path, encoding='utf-8') as fh:
        return json.load(fh)


def classify(poor, pw, thr):
    return 'poor_fit' if poor else 'peak' if pw >= thr else 'no_peak'


def classes(prim, thr):
    """thr: {subject: {p90, p95, p99}} -> {subject: {p..: class}}; no beta-range Gaussian: PW 0, as in the frozen code."""
    return {r['subject']: {q: classify(r['poor_fit'] == '1', float(r['primary_pw'] or 0), thr[r['subject']][q]) for q in THR}
            for r in prim}


def halves(half, thr):
    """Split-half classes and summary at half-length p95 thresholds {subject: {n: {p95}}}."""
    cls = {}
    for r in half:
        cls[r['subject']] = tuple(classify(r[f'class_h{h}'] == 'poor_fit', float(r[f'max_beta_pw_h{h}']),
                                           thr[r['subject']][r[f'n_epochs_h{h}']]['p95']) for h in (1, 2))
    ev = [r for r in half if 'poor_fit' not in cls[r['subject']]]
    both = [r for r in ev if cls[r['subject']] == ('peak', 'peak')]
    pw = np.array([[float(r['max_beta_pw_h1']), float(r['max_beta_pw_h2'])] for r in both]).reshape(-1, 2)
    agree = sum(len(set(cls[r['subject']])) == 1 for r in ev)
    return cls, dict(n_evaluable=len(ev), n_agree=agree, agreement_rate=agree / len(ev), n_peak_both=len(both),
                     icc_pw=icc_2_1(pw), disagree=[r['subject'] for r in ev if len(set(cls[r['subject']])) == 2])


def reproduce(prim, half, full_old, half_old, counts, summary):
    c = classes(prim, full_old)
    assert all(c[r['subject']][q] == r[f'class_{q}'] for r in prim for q in THR), 'stored classes not reproduced'
    for r in counts:
        assert all(sum(v[r['threshold']] == k for v in c.values()) == int(r[f'n_{k}']) for k in CLASSES)
    hc, hs = halves(half, half_old)
    assert all(hc[r['subject']] == (r['class_h1'], r['class_h2']) for r in half), 'stored half classes not reproduced'
    assert all(abs(hs[k] - summary[k]) < 1e-12 for k in ('n_evaluable', 'n_agree', 'agreement_rate', 'n_peak_both', 'icc_pw'))
    return c, hc, hs


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--mode', required=True, choices=('check', 'real'))
    ap.add_argument('--stage4', required=True)
    ap.add_argument('--detrended')
    ap.add_argument('--out-dir')
    args = ap.parse_args()
    S = lambda *x: os.path.join(args.stage4, *x)
    inputs = dict(peaks_primary=S('peak_detection', 'peaks_primary.csv'), split_half=S('peak_detection', 'split_half.csv'),
                  counts=S('peak_detection', 'sensitivity_counts.csv'), summary=S('peak_detection', 'split_half_summary.json'),
                  thresholds=S('sim_rough', 'thresholds_per_subject.json'),
                  half_thresholds=S('sim_rough', 'thresholds_per_subject_half.json'))
    prim, half = rc.read_csv(inputs['peaks_primary']), rc.read_csv(inputs['split_half'])
    full_old, half_old = load_json(inputs['thresholds'])['thresholds'], load_json(inputs['half_thresholds'])['thresholds']
    old, hc_old, hs_old = reproduce(prim, half, full_old, half_old, rc.read_csv(inputs['counts']), load_json(inputs['summary']))
    print('original classes, counts and split-half summary reproduced')
    if args.mode == 'check':
        return
    if not (args.detrended and args.out_dir):
        ap.error('--detrended and --out-dir are required in mode real')

    inputs.update(new_thresholds=os.path.join(args.detrended, 'thresholds_detrended.json'),
                  new_sigma=os.path.join(args.detrended, 'rough_sigma_detrended.csv'))
    outs = [os.path.join(args.out_dir, f'r1_detrended_report{s}') for s in ('_subjects.csv', '_counts.csv', '.json')]
    rc.refuse_existing(outs)
    tj = load_json(inputs['new_thresholds'])
    sig = {r['subject']: r for r in rc.read_csv(inputs['new_sigma'])}
    full_new, half_new = tj['full'], tj['half']
    assert set(full_new) == set(half_new) == set(sig) == set(full_old) and len(sig) == 39
    new = classes(prim, full_new)
    hc_new, hs_new = halves(half, half_new)

    rows = []
    for r in prim:
        s = r['subject']
        so, sn = float(sig[s]['sigma_original']), float(sig[s]['sigma_detrended'])
        if so == sn:                                        # same sigma and seeds: the same nulls (§11ag-3)
            assert all(abs(full_new[s][q] - full_old[s][q]) < 1e-9 for q in THR)
            assert all(abs(half_new[s][n][q] - half_old[s][n][q]) < 1e-9 for n in half_old[s] for q in THR)
        rows.append(dict(subject=s, sigma_original=so, sigma_detrended=sn, floor=int(sig[s]['floor']),
                         thr_p95_original=full_old[s]['p95'], thr_p95_detrended=full_new[s]['p95'],
                         cf=r['primary_cf'], pw=r['primary_pw'], bw=r['primary_bw'],
                         bw_at_limit=int(bool(r['primary_bw']) and float(r['primary_bw']) >= BW_LIMIT - 1e-6),
                         alpha_harmonic=r['primary_alpha_harmonic'],
                         **{f'class_{q}_original': old[s][q] for q in THR}, **{f'class_{q}_detrended': new[s][q] for q in THR},
                         changed_p95=int(old[s]['p95'] != new[s]['p95']),
                         halves_original='/'.join(hc_old[s]), halves_detrended='/'.join(hc_new[s])))

    counts = []
    for tag, c in (('original', old), ('detrended', new)):
        for q in THR:
            k = {x: sum(v[q] == x for v in c.values()) for x in CLASSES}
            n = k['peak'] + k['no_peak']
            lo, hi = rc.cp_ci(k['no_peak'], n)
            counts.append(dict(thresholds=tag, percentile=q, **{f'n_{x}': v for x, v in k.items()}, n_classified=n,
                               prop_no_peak=k['no_peak'] / n, cp_lo=lo, cp_hi=hi))
    ids = lambda f: [r['subject'] for r in rows if f(r)]
    move = lambda a, b: ids(lambda r: (r['class_p95_original'], r['class_p95_detrended']) == (a, b))
    N = sum(v['p95'] == 'no_peak' for v in new.values())
    changed = [r for r in rows if r['changed_p95']]
    med = lambda k, c: float(np.median([r[k] for r in rows if r['class_p95_original'] == c]))
    out = dict(
        rule='decision log §11ag Stage 2, §11ag-3 (post-hoc bracketing sensitivity analysis)',
        primary='the pre-registered classification; the detrended counts never replace it',
        table_p95={f'{a} -> {b}': len(move(a, b)) for a in CLASSES[:2] for b in CLASSES[:2]},
        no_peak_to_peak=move('no_peak', 'peak'), peak_to_no_peak=move('peak', 'no_peak'), still_no_peak=move('no_peak', 'no_peak'),
        changed_bw_at_limit=[r['subject'] for r in changed if r['bw_at_limit']],
        changed_alpha_harmonic=[r['subject'] for r in changed if r['alpha_harmonic'] == '1'],
        N_no_peak_detrended_p95=N, n_third=N_THIRD, reading='B1' if N >= N_THIRD else 'B2', counts=counts,
        floor=ids(lambda r: r['floor']), sigma_zero_without_floor=ids(lambda r: r['sigma_detrended'] == 0 and not r['floor']),
        floor_by_class={c: [r['subject'] for r in rows if r['floor'] and r['class_p95_original'] == c] for c in CLASSES},
        floor_original=ids(lambda r: r['sigma_original'] == 0),
        floor_note='for these participants the null stays somewhat rougher than the real detrended residual: with respect to '
                   'roughness the lenient bound is still somewhat conservative; the smooth misfit is absent from their nulls too',
        sigma_higher=ids(lambda r: r['sigma_detrended'] > r['sigma_original']),
        threshold_higher=ids(lambda r: r['thr_p95_detrended'] > r['thr_p95_original'] + 1e-9),
        medians={c: {k: med(k, c) for k in ('sigma_original', 'sigma_detrended', 'thr_p95_original', 'thr_p95_detrended')}
                 for c in CLASSES[:2]},
        split_half=dict(original=hs_old, detrended=hs_new), provenance=rc.provenance(__file__, inputs))
    os.makedirs(args.out_dir, exist_ok=True)
    rc.write_csv(outs[0], rows)
    rc.write_csv(outs[1], counts)
    with open(outs[2], 'w', encoding='utf-8') as fh:
        json.dump(out, fh, indent=2, ensure_ascii=False)
    print(json.dumps({k: v for k, v in out.items() if k != 'provenance'}, indent=1))


if __name__ == '__main__':
    main()
