r"""Review round 1: transparency notes on the Item 3B sensitivity table (decision log §11ac, post-hoc).

    python r1_sens_cf_note.py --sens-cf <outRoot>/review1/sens_cf --stage4 <outRoot>/stage4 \
        --out-dir <outRoot>/review1/sens_cf_note

Reads the existing Item 3B (§11c, §11h) and Stage-4 (§7b, §9) outputs and never rewrites them. No simulation is
run and no real EEG is read.
  gate     the §11c minimum detectable height (MDE: smallest PW with pooled +/-2 Hz detection >= 0.80) is
           recomputed from r1_sens_cf_curve.csv and must equal r1_sens_cf_mde.csv in all 20 cells
  note 1   the same rule with the Clopper-Pearson 95 % lower limit of the pooled rate in place of the rate
  note 2   the spread of the 14 participants' own rates at the §11c MDE (cells without an MDE: at the largest PW)
  note 3   which no_peak participants (class_p95, §9) have a full-record p95 threshold above the largest PW
           tested, and their own +/-2 Hz rates at that PW over the 20 cells
The §11c MDE stays the reported result; no note replaces it.
"""
import argparse
import json
import os

import r1_common as rc

TARGET = 0.80
N_SUBJECTS = 14


def pct(pw):
    return 100 * (10 ** pw - 1)


def first_level(cells, key):
    """Smallest PW whose `key` is >= TARGET, or None."""
    hit = [float(c['pw']) for c in cells if float(c[key]) >= TARGET]
    return min(hit) if hit else None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--sens-cf', required=True)
    ap.add_argument('--stage4', required=True)
    ap.add_argument('--out-dir', required=True)
    args = ap.parse_args()
    inputs = {k: os.path.join(args.sens_cf, f'r1_sens_cf_{k}.csv') for k in ('curve', 'per_subject', 'mde')}
    inputs.update(thresholds=os.path.join(args.stage4, 'sim_rough', 'thresholds_per_subject.json'),
                  peaks_primary=os.path.join(args.stage4, 'peak_detection', 'peaks_primary.csv'))
    out_csv = os.path.join(args.out_dir, 'r1_sens_cf_note.csv')
    out_json = os.path.join(args.out_dir, 'r1_sens_cf_note.json')
    rc.refuse_existing([out_csv, out_json])
    curve, persub, mde = (rc.read_csv(inputs[k]) for k in ('curve', 'per_subject', 'mde'))
    assert len(mde) == 20, f'{len(mde)} cells, 20 expected'

    rows = []
    for m in mde:
        here = [c for c in curve if (c['cf'], c['bw']) == (m['cf'], m['bw'])]
        point, low = first_level(here, 'p_m2'), first_level(here, 'p_m2_ci_low')
        stored = None if m['mde_pw'] == 'not reached' else float(m['mde_pw'])
        if point != stored:                                                     # gate
            raise SystemExit(f"gate failed at CF {m['cf']} BW {m['bw']}: {point} vs stored {stored}")
        at = point if point is not None else max(float(c['pw']) for c in here)
        c = next(c for c in here if float(c['pw']) == at)
        subj = sorted((float(p['p_m2']), p['subject']) for p in persub
                      if (p['cf'], p['bw']) == (m['cf'], m['bw']) and float(p['pw']) == at)
        assert len(subj) == N_SUBJECTS
        rows.append(dict(cf=float(m['cf']), bw=float(m['bw']), reached=int(point is not None), pw_evaluated=at,
                         p_m2=float(c['p_m2']), p_m2_ci_low=float(c['p_m2_ci_low']),
                         p_m2_ci_high=float(c['p_m2_ci_high']),
                         mde_point='not reached' if point is None else point,
                         mde_ci_low='not reached' if low is None else low,
                         subj_min=subj[0][0], subj_min_id=subj[0][1], subj_max=subj[-1][0],
                         n_subj_ge_target=sum(p >= TARGET for p, _ in subj)))

    thr, cls = rc.read_thresholds(inputs['thresholds']), rc.read_classes(inputs['peaks_primary'])
    no_peak = {s for s, c in cls.items() if c == 'no_peak'}
    assert no_peak == {p['subject'] for p in persub} and len(no_peak) == N_SUBJECTS
    top = max(float(c['pw']) for c in curve)
    above = {}
    for s in sorted((s for s in no_peak if thr[s] > top), key=lambda s: -thr[s]):
        rates = [float(p['p_m2']) for p in persub if p['subject'] == s and float(p['pw']) == top]
        assert len(rates) == len(mde)
        above[s] = dict(thr_p95=thr[s], p_m2_at_max_pw=[min(rates), max(rates)])

    ok = [r for r in rows if r['reached']]
    lows = [r['mde_ci_low'] for r in ok]
    summary = dict(
        rule='decision log §11ac (post-hoc, descriptive)', target=TARGET, n_cells=len(rows), n_reached=len(ok),
        n_reached_ci_low=sum(r['mde_ci_low'] != 'not reached' for r in rows),
        mde_point_pct_range=[pct(min(r['mde_point'] for r in ok)), pct(max(r['mde_point'] for r in ok))],
        mde_ci_low_pct_range=None if 'not reached' in lows else [pct(min(lows)), pct(max(lows))],
        cells_changed=[[r['cf'], r['bw'], r['mde_point'], r['mde_ci_low']] for r in ok
                       if r['mde_ci_low'] != r['mde_point']],
        reached_cells_n_subj_ge_target=[min(r['n_subj_ge_target'] for r in ok), max(r['n_subj_ge_target'] for r in ok)],
        reached_cells_subj_min=[min(r['subj_min'] for r in ok), max(r['subj_min'] for r in ok)],
        reached_cells_subj_min_ids=sorted({r['subj_min_id'] for r in ok}),
        reached_cells_subj_max=[min(r['subj_max'] for r in ok), max(r['subj_max'] for r in ok)],
        max_pw_tested=top, n_no_peak=len(no_peak), n_thr_above_max_pw=len(above), thr_above_max_pw=above,
        provenance=rc.provenance(__file__, inputs))
    os.makedirs(args.out_dir, exist_ok=True)
    rc.write_csv(out_csv, rows)
    with open(out_json, 'w', encoding='utf-8') as fh:
        json.dump(summary, fh, indent=2, ensure_ascii=False)
    print(json.dumps({k: v for k, v in summary.items() if k != 'provenance'}, indent=1, ensure_ascii=False))


if __name__ == '__main__':
    main()
