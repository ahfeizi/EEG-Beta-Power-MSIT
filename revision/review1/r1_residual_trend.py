r"""Review round 1: linear trend in the 31-40 Hz aperiodic-only residual, Stage 1 of decision log §11ag, §11ag-1 (post-hoc).

    python r1_residual_trend.py --mode check
    python r1_residual_trend.py --mode real --stage4 <outRoot>/stage4 --roi-dir <eegOutRoot>/stage4/roi
        --out-dir <outRoot>/review1/residual_trend

Mode `check` (no real data, writes nothing): the decomposition, the planted-trend behaviour and the gate logic.
Mode `real`: for each of the 39 participants, a straight line (OLS, in Hz) on the 19 residual bins at 31-40 Hz:
  T = SS_trend / SS_total, detrended SD = sqrt(SS_res / 18), slope. Stops, writing nothing, unless noise_31_40Hz of the
  extraction file is reproduced within 1e-9 in all 39.
  Generator reference: 100 null spectra per participant (offset, exponent, sigma_i, run lengths; frozen code), same T.
  Excess T = real T - median simulated T. The gate (G1, G2) uses excess T; Holm over excess T and detrended SD.
Only the aperiodic-only fit is used: no full fit, no peak, nothing restricted to 13-30 Hz. No threshold is changed.
Positive r: no_peak higher. Never overwrites.
"""
import argparse
import json
import os
from concurrent.futures import ProcessPoolExecutor

import numpy as np

import r1_common as rc
from r1_class_roughness import N_NO, N_PK, holm, logit_ci, mwu

core = rc.core
BAND = 'noise_31_40Hz'
N_BAND = 19
SEED = 20261210                                            # §11ag-1, new
N_REF = 100                                                # §11ag-1
TOL = 1e-9                                                 # §11ag reproduction check
G1_MIN, G2_MIN = 0.50, 0.25                                # §11ag, applied to excess T (§11ag-1)
HOLM_FAMILY = ('excess_T', 'detrended_sd')                 # §11ag-1
DESCRIPTIVE = ('raw_T',)                                   # compared, but outside the Holm family and without a verdict


def decompose(ap):
    """Line in Hz on the aperiodic-only residual at 31-40 Hz. Returns SD (= noise_31_40Hz), T, detrended SD, slope."""
    lo, hi = core.NOISE_BANDS[BAND]
    m = (ap['freqs'] >= lo) & (ap['freqs'] <= hi)
    f, y = ap['freqs'][m], (ap['logpow'] - ap['curve'])[m]
    assert f.size == N_BAND, f'{f.size} bins, {N_BAND} expected'
    fc, yc = f - f.mean(), y - y.mean()
    slope = float(fc @ yc / (fc @ fc))
    ss_tot, ss_res = float(yc @ yc), float(np.sum((yc - slope * fc) ** 2))
    return dict(sd=float(np.sqrt(ss_tot / (N_BAND - 1))), T=1.0 - ss_res / ss_tot,
                detrended_sd=float(np.sqrt(ss_res / (N_BAND - 1))), slope=slope)


def fit(freqs, psd, who):
    ap = core.aperiodic_only(freqs, psd)
    if not ap['ok']:
        raise RuntimeError(f'{who}: aperiodic-only fit failed: stop and report')
    return ap


def reference(args):
    """N_REF null spectra of participant i from the current generator."""
    i, pair = args
    rng = np.random.default_rng(np.random.SeedSequence(SEED, spawn_key=(i,)))
    out = []
    for rep in range(N_REF):
        runs = core.simulate_runs(rng, pair['run_lengths'], pair['fs'], pair['offset'], pair['exponent'],
                                  rough_sigma=pair['rough_sigma'])
        d = decompose(fit(*core.welch_runs(runs, pair['fs']), pair['subject']))
        out.append(dict(subject=pair['subject'], rep=rep, **d))
    return out


def compare(no, pk, quantity):
    x, y = (np.array([v[quantity] for v in g]) for g in (no, pk))
    u, p, method = mwu(x, y)
    row = dict(quantity=quantity, n_no_peak=x.size, n_peak=y.size, U_no_peak=u, p=p, p_method=method,
               r_rb=2 * u / (x.size * y.size) - 1)
    row['ci_lo'], row['ci_hi'] = logit_ci(x, y, use_t=True)
    for tag, z in (('no_peak', x), ('peak', y)):
        row.update({f'{tag}_{k}': float(v) for k, v in
                    zip(('min', 'q1', 'median', 'q3', 'max'), np.percentile(z, [0, 25, 50, 75, 100]))})
    return row


def add_direction(rows):
    """Holm over the given rows; 'higher' = Holm p < .05 and the whole CI above 0 (§11ad rule)."""
    for row, ph in zip(rows, holm([r['p'] for r in rows])):
        row['p_holm'] = float(ph)
        sg = ph < 0.05
        row['direction'] = ('higher' if sg and row['ci_lo'] > 0 else 'lower' if sg and row['ci_hi'] < 0 else 'neither')


def gate(median_excess_no_peak, direction):
    g1 = median_excess_no_peak >= G1_MIN
    g2 = direction == 'higher' and median_excess_no_peak >= G2_MIN
    return dict(G1=bool(g1), G2=bool(g2), passed=bool(g1 or g2))


def check():
    f = np.arange(N_BAND) * 0.5 + 31.0
    mk = lambda y: dict(freqs=f, logpow=y, curve=np.zeros_like(f))
    d = decompose(mk(0.3 - 0.02 * f))                      # a pure line: T = 1, slope recovered
    assert np.isclose(d['T'], 1) and np.isclose(d['slope'], -0.02) and d['detrended_sd'] < 1e-12
    q = (f - f.mean()) ** 2                                # symmetric curvature: no linear trend
    assert abs(decompose(mk(q))['T']) < 1e-12
    rng = np.random.default_rng(1)
    ts = []
    for _ in range(20000):
        y = rng.standard_normal(N_BAND)
        d = decompose(mk(y))
        ts.append(d['T'])
        if len(ts) <= 200:
            assert np.isclose(d['T'], np.corrcoef(f, y)[0, 1] ** 2)
            assert np.isclose(d['sd'], np.std(y, ddof=1))
            assert np.isclose(d['sd'] ** 2 * (1 - d['T']), d['detrended_sd'] ** 2)
    print(f'independent bins: mean T {np.mean(ts):.4f} (expected 1/18 = {1 / 18:.4f})')
    assert abs(np.mean(ts) - 1 / 18) < 0.002

    # made-up participant: null spectra without and with a planted fall above 31 Hz
    pair = dict(subject='made-up', fs=500.0, offset=1.0, exponent=1.2, rough_sigma=0.2, run_lengths=[150000])
    base, planted = [], []
    for k in range(20):
        rng = np.random.default_rng(np.random.SeedSequence(2, spawn_key=(k,)))
        fr, psd = core.welch_runs(core.simulate_runs(rng, pair['run_lengths'], pair['fs'], pair['offset'],
                                                     pair['exponent'], rough_sigma=pair['rough_sigma']), pair['fs'])
        a = fit(fr, psd, 'made-up')
        base.append(decompose(a))
        assert np.isclose(base[-1]['sd'], core.noise_floor(a)[BAND], rtol=0, atol=1e-12)
        planted.append(decompose(fit(fr, psd * 10 ** (-0.04 * np.clip(fr - 31, 0, None)), 'made-up')))
    b, p = (np.median([d['T'] for d in g]) for g in (base, planted))
    print(f'made-up participant: median T {b:.3f} without, {p:.3f} with a planted fall')
    assert p > b + 0.3 and np.median([d['slope'] for d in planted]) < 0

    assert gate(0.50, 'neither') == dict(G1=True, G2=False, passed=True)
    assert gate(0.49, 'neither') == dict(G1=False, G2=False, passed=False)
    assert gate(0.25, 'higher') == dict(G1=False, G2=True, passed=True)
    assert gate(0.24, 'higher') == dict(G1=False, G2=False, passed=False)
    assert gate(0.30, 'lower')['passed'] is False
    rows = [dict(p=0.03, ci_lo=0.1, ci_hi=0.8), dict(p=0.04, ci_lo=0.1, ci_hi=0.8)]
    add_direction(rows)                                    # Holm: 0.06, 0.06 -> neither, although both CIs exclude 0
    assert [r['direction'] for r in rows] == ['neither', 'neither']
    print('all checks passed')


def real(args):
    inputs = dict(extraction=os.path.join(args.stage4, 'stage4_extraction_fixedonly.csv'),
                  rough_sigma=os.path.join(args.stage4, 'rough_sigma_per_subject.csv'),
                  peaks_primary=os.path.join(args.stage4, 'peak_detection', 'peaks_primary.csv'))
    outs = [os.path.join(args.out_dir, f'r1_residual_trend{s}') for s in
            ('_values.csv', '_reference.csv', '_stats.csv', '.json')]
    rc.refuse_existing(outs)
    cls = rc.read_classes(inputs['peaks_primary'])
    pairs = rc.sim.read_pairs(inputs['extraction'], inputs['rough_sigma'])
    noise = {r['subject']: float(r[BAND]) for r in rc.read_csv(inputs['extraction'])}
    assert len(pairs) == 39 and {p['subject'] for p in pairs} == set(cls)

    vals, dev = [], []
    for p in pairs:
        path = os.path.join(args.roi_dir, f"{p['subject']}_rest_roi.mat")
        inputs[f"roi_{p['subject']}"] = path
        rec = core.load_roi(path)
        assert rec['subject'] == p['subject'] and rec['fs'] == p['fs']
        assert [r.shape[1] for r in rec['runs']] == p['run_lengths']
        d = decompose(fit(*core.welch_runs(rec['runs'], rec['fs']), p['subject']))
        dev.append(abs(d['sd'] - noise[p['subject']]))
        vals.append(dict(subject=p['subject'], class_p95=cls[p['subject']], rough_sigma=p['rough_sigma'],
                         noise_31_40Hz=d['sd'], raw_T=d['T'], detrended_sd=d['detrended_sd'], slope_per_hz=d['slope']))
    if max(dev) > TOL:
        raise SystemExit(f'noise_31_40Hz not reproduced (largest deviation {max(dev):.3g}): stop, nothing written')
    print(f'noise_31_40Hz reproduced in {len(dev)}, largest deviation {max(dev):.3g}', flush=True)

    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        ref = list(ex.map(reference, list(enumerate(pairs))))
    for v, rr in zip(vals, ref):
        assert len(rr) == N_REF and all(r['subject'] == v['subject'] for r in rr)
        t = np.array([r['T'] for r in rr])
        v.update({f'ref_T_{k}': float(q) for k, q in
                  zip(('p5', 'q1', 'median', 'q3', 'p95'), np.percentile(t, [5, 25, 50, 75, 95]))})
        v.update(n_ref_ge_real=int(np.sum(t >= v['raw_T'])),
                 ref_noise_median=float(np.median([r['sd'] for r in rr])), excess_T=v['raw_T'] - v['ref_T_median'])

    no, pk = ([v for v in vals if v['class_p95'] == c] for c in ('no_peak', 'peak'))
    if (len(no), len(pk)) != (N_NO, N_PK):
        raise SystemExit(f'groups {len(no)} / {len(pk)}, expected {N_NO} / {N_PK}')
    family = [compare(no, pk, q) for q in HOLM_FAMILY]
    add_direction(family)
    desc = [dict(compare(no, pk, q), p_holm=None, direction='descriptive') for q in DESCRIPTIVE]
    g = gate(family[0]['no_peak_median'], family[0]['direction'])
    all_t = np.array([r['T'] for rr in ref for r in rr])

    os.makedirs(args.out_dir, exist_ok=True)
    rc.write_csv(outs[0], vals)
    rc.write_csv(outs[1], [r for rr in ref for r in rr])
    rc.write_csv(outs[2], family + desc)
    with open(outs[3], 'w', encoding='utf-8') as fh:
        json.dump(dict(rule='decision log §11ag Stage 1, §11ag-1 (post-hoc)', sign='positive r: no_peak higher',
                       band_hz=core.NOISE_BANDS[BAND], n_bins=N_BAND, seed=SEED, n_ref=N_REF,
                       max_abs_dev_noise=max(dev), g1_min=G1_MIN, g2_min=G2_MIN, holm_family=HOLM_FAMILY,
                       stats=family + desc, gate=g, detrended_sd_direction=family[1]['direction'],
                       reference_T_pooled={k: float(q) for k, q in zip(
                           ('p5', 'q1', 'median', 'q3', 'p95'), np.percentile(all_t, [5, 25, 50, 75, 95]))},
                       n_excess_ge_half={c: int(sum(v['excess_T'] >= 0.5 for v in grp))
                                         for c, grp in (('no_peak', no), ('peak', pk))},
                       n_above_ref_p95={c: int(sum(v['raw_T'] > v['ref_T_p95'] for v in grp))
                                        for c, grp in (('no_peak', no), ('peak', pk))},
                       n_negative_slope={c: int(sum(v['slope_per_hz'] < 0 for v in grp))
                                         for c, grp in (('no_peak', no), ('peak', pk))},
                       provenance=rc.provenance(__file__, inputs)), fh, indent=2, ensure_ascii=False)
    for r in family + desc:
        print(json.dumps(r))
    print('gate:', g, '| detrended SD:', family[1]['direction'])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--mode', required=True, choices=('check', 'real'))
    ap.add_argument('--stage4')
    ap.add_argument('--roi-dir')
    ap.add_argument('--out-dir')
    ap.add_argument('--workers', type=int, default=os.cpu_count())
    args = ap.parse_args()
    if args.mode == 'check':
        check()
    else:
        if not (args.stage4 and args.roi_dir and args.out_dir):
            ap.error('--stage4, --roi-dir and --out-dir are required in mode real')
        real(args)


if __name__ == '__main__':
    main()
