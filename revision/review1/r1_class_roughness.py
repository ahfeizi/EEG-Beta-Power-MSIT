r"""Review round 1: threshold and spectral roughness of the peak and no_peak groups (decision log §11ad, post-hoc).

    python r1_class_roughness.py --mode synthetic --out-dir <outRoot>/review1/class_roughness
    python r1_class_roughness.py --mode synthetic2 --out-dir <outRoot>/review1/class_roughness
    python r1_class_roughness.py --mode real --stage4 <outRoot>/stage4 --out-dir <outRoot>/review1/class_roughness

Mode `synthetic` (no real data): the first calibration of §11ad. It failed, is kept as run, and is not used.
Mode `synthetic2` (no real data): the official calibration of the amendment §11ad-1, logit-DeLong with a t quantile
  and Satterthwaite df; coverage >= 0.92 in all six cells, else mode `real` reports no CI and reads p only.
Mode `real`: (a) full-record p95 threshold, (b) sigma_i, (c) noise_31_40Hz, no_peak (n = 14) against peak (n = 24);
  two-sided Mann-Whitney U, Holm over the three, rank-biserial r, and the §11ad reading, which (b) and (c) carry.
  Refuses to run without the synthetic2 output.
sigma_i is calibrated on 31-40 Hz, outside the beta band. Positive r: no_peak higher.
Reads existing Stage-4 outputs; never overwrites.
"""
import argparse
import itertools
import json
import os
import sys

import numpy as np
from scipy.stats import mannwhitneyu, norm, rankdata, spearmanr, t as tdist

import r1_common as rc

sys.path.insert(0, os.path.join(rc.REPO, 'revision', 'stage5'))
from stage5_erd_stats import holm  # noqa: E402

N_NO, N_PK = 14, 24
Z = norm.ppf(0.975)
SEED_SYN, SEED_SYN2 = 20261207, 20261209
TRUE_R, SD_RATIO = (0.0, 0.4, 0.8), (1.0, 2.0)
N_LOGIT, N_BOOT_SETS, B_SYN, N_SYN2 = 2000, 1000, 1999, 10000
MIN_COVERAGE = 0.92
LABELS = dict(thr_p95='(a) full-record p95 threshold', rough_sigma='(b) sigma_i', noise_31_40Hz='(c) noise_31_40Hz')


def wins(x, y):
    """Pairwise comparison matrix: 1 where x > y, 0.5 for a tie. x, y: (..., n)."""
    d = x[..., :, None] - y[..., None, :]
    return (d > 0) + 0.5 * (d == 0)


def logit_ci(x, y, use_t=False):
    """95 % CI of r = 2 theta - 1: DeLong variance from the placement values, interval on logit(theta) with the
    normal quantile (§11ad) or, use_t, the t quantile with Satterthwaite df (§11ad-1)."""
    w = wins(x, y)
    th = w.mean()
    if th in (0.0, 1.0):
        return float('nan'), float('nan')
    v1, v2 = np.var(w.mean(axis=1), ddof=1) / x.size, np.var(w.mean(axis=0), ddof=1) / y.size
    var = v1 + v2
    q = tdist.ppf(0.975, var ** 2 / (v1 ** 2 / (x.size - 1) + v2 ** 2 / (y.size - 1))) if use_t else Z
    half = q * np.sqrt(var) / (th * (1 - th))
    lg = np.log(th / (1 - th))
    lo, hi = 1 / (1 + np.exp(-(lg - half))), 1 / (1 + np.exp(-(lg + half)))
    return float(2 * lo - 1), float(2 * hi - 1)


def boot_ci(x, y, n_boot, rng):
    """95 % percentile bootstrap CI of r, participants resampled within each group."""
    w = wins(x, y)
    i = rng.integers(0, x.size, (n_boot, x.size))
    j = rng.integers(0, y.size, (n_boot, y.size))
    ci = np.array([np.bincount(a, minlength=x.size) for a in i])      # times each participant is drawn
    cj = np.array([np.bincount(a, minlength=y.size) for a in j])      # times each participant is drawn
    th = np.einsum('bi,ij,bj->b', ci, w, cj, optimize=True) / (x.size * y.size)
    lo, hi = np.percentile(2 * th - 1, [2.5, 97.5])
    return float(lo), float(hi)


def mwu(x, y):
    ties = np.unique(np.concatenate([x, y])).size < x.size + y.size
    method = 'asymptotic' if ties else 'exact'
    res = mannwhitneyu(x, y, alternative='two-sided', method=method, use_continuity=True)
    return float(res.statistic), float(res.pvalue), method


def exact_p(x, y):
    """Two-sided exact p of the rank sum of x over all C(N, n) splits of the observed midranks (ties allowed):
    P(|W - E W| >= |w - E W|). Doubled midranks are integers, so the distribution is counted exactly."""
    rk = np.rint(2 * rankdata(np.concatenate([x, y]))).astype(int)
    n, total = x.size, int(rk.sum())
    cnt = [dict() for _ in range(n + 1)]                               # cnt[k][s]: subsets of size k with sum s
    cnt[0][0] = 1
    for v in rk.tolist():
        for k in range(n - 1, -1, -1):
            for s, c in cnt[k].items():
                cnt[k + 1][s + v] = cnt[k + 1].get(s + v, 0) + c
    big = rk.size                                                      # N * (doubled sum) - n * total: integers only
    dev = abs(big * int(rk[:n].sum()) - n * total)
    return sum(c for s, c in cnt[n].items() if abs(big * s - n * total) >= dev) / sum(cnt[n].values())


def synthetic2(args):
    out = os.path.join(args.out_dir, 'r1_class_roughness_synthetic2.json')
    rc.refuse_existing([out])
    rng = np.random.default_rng(np.random.SeedSequence(SEED_SYN2, spawn_key=(99,)))
    for _ in range(5):                                                 # without ties: equals scipy's exact p
        x, y = rng.normal(0.5, 1, N_NO), rng.normal(0, 1, N_PK)
        assert np.isclose(exact_p(x, y), mannwhitneyu(x, y, method='exact').pvalue, rtol=1e-9)
    x, y = np.array([1., 2., 2., 5.]), np.array([0., 0., 2., 3., 1.])  # with ties: equals full enumeration
    rk = rankdata(np.concatenate([x, y]))
    sums = np.array([rk[list(c)].sum() for c in itertools.combinations(range(9), 4)])
    assert np.isclose(exact_p(x, y), np.mean(np.abs(sums - 20) >= abs(rk[:4].sum() - 20) - 1e-9))

    cells = []
    for a, r in enumerate(TRUE_R):
        for b, sd in enumerate(SD_RATIO):
            rng = np.random.default_rng(np.random.SeedSequence(SEED_SYN2, spawn_key=(a, b)))
            shift = norm.ppf((r + 1) / 2) * np.sqrt(sd ** 2 + 1)
            ci = np.array([logit_ci(rng.normal(shift, sd, N_NO), rng.normal(0, 1, N_PK), use_t=True)
                           for _ in range(N_SYN2)])
            hit = int(np.sum((ci[:, 0] <= r) & (r <= ci[:, 1])))       # NaN: not covered
            cells.append(dict(true_r=r, sd_ratio=sd, n=N_SYN2, coverage=hit / N_SYN2, cp=rc.cp_ci(hit, N_SYN2),
                              n_complete_separation=int(np.isnan(ci[:, 0]).sum()),
                              median_width=float(np.nanmedian(ci[:, 1] - ci[:, 0]))))
            print(cells[-1], flush=True)
    passed = all(c['coverage'] >= MIN_COVERAGE for c in cells)
    with open(out, 'w', encoding='utf-8') as fh:
        json.dump(dict(rule='decision log §11ad-1', interval='logit-DeLong, t quantile, Satterthwaite df',
                       seed=SEED_SYN2, n_no_peak=N_NO, n_peak=N_PK, min_coverage=MIN_COVERAGE, cells=cells,
                       passed=passed, provenance=rc.provenance(__file__, {})), fh, indent=2, ensure_ascii=False)
    print('lowest coverage', min(c['coverage'] for c in cells), '| passed:', passed)


def synthetic(args):
    out = os.path.join(args.out_dir, 'r1_class_roughness_synthetic.json')
    rc.refuse_existing([out])
    # code checks: U = sum of wins = scipy's U, with and without ties; r = +1 / -1 at complete separation
    rng = np.random.default_rng(np.random.SeedSequence(SEED_SYN, spawn_key=(99,)))
    for dec in (None, 1):
        x, y = rng.normal(0.5, 1, N_NO), rng.normal(0, 1, N_PK)
        if dec is not None:
            x, y = np.round(x, dec), np.round(y, dec)
        assert np.isclose(wins(x, y).sum(), mwu(x, y)[0])
    assert 2 * wins(np.array([3., 4.]), np.array([1., 2.])).mean() - 1 == 1
    assert 2 * wins(np.array([1., 2.]), np.array([3., 4.])).mean() - 1 == -1

    cells = []
    for a, r in enumerate(TRUE_R):
        for b, sd in enumerate(SD_RATIO):
            rng = np.random.default_rng(np.random.SeedSequence(SEED_SYN, spawn_key=(a, b)))
            shift = norm.ppf((r + 1) / 2) * np.sqrt(sd ** 2 + 1)       # P(X > Y) = (r + 1) / 2
            hit_l = hit_b = n_sep = 0
            for k in range(N_LOGIT):
                x, y = rng.normal(shift, sd, N_NO), rng.normal(0, 1, N_PK)
                lo, hi = logit_ci(x, y)
                n_sep += np.isnan(lo)
                hit_l += bool(lo <= r <= hi)                           # NaN: not covered
                if k < N_BOOT_SETS:
                    lo, hi = boot_ci(x, y, B_SYN, rng)
                    hit_b += bool(lo <= r <= hi)
            cells.append(dict(true_r=r, sd_ratio=sd, n_logit=N_LOGIT, cov_logit=hit_l / N_LOGIT,
                              cov_logit_cp=rc.cp_ci(hit_l, N_LOGIT), n_complete_separation=int(n_sep),
                              n_boot_sets=N_BOOT_SETS, cov_boot=hit_b / N_BOOT_SETS,
                              cov_boot_cp=rc.cp_ci(hit_b, N_BOOT_SETS)))
            print(cells[-1], flush=True)
    if all(c['cov_logit'] >= MIN_COVERAGE for c in cells):
        chosen = 'logit'
    elif all(c['cov_boot'] >= MIN_COVERAGE for c in cells):
        chosen = 'boot'
    else:
        chosen = None
    os.makedirs(args.out_dir, exist_ok=True)
    with open(out, 'w', encoding='utf-8') as fh:
        json.dump(dict(rule='decision log §11ad', seed=SEED_SYN, n_no_peak=N_NO, n_peak=N_PK, B=B_SYN,
                       min_coverage=MIN_COVERAGE, cells=cells, chosen_interval=chosen,
                       provenance=rc.provenance(__file__, {})), fh, indent=2, ensure_ascii=False)
    print('chosen interval:', chosen)
    if chosen is None:
        raise SystemExit('neither interval reaches the coverage criterion: stop and report (§11ad)')


def real(args):
    syn = os.path.join(args.out_dir, 'r1_class_roughness_synthetic2.json')
    inputs = dict(thresholds=os.path.join(args.stage4, 'sim_rough', 'thresholds_per_subject.json'),
                  rough_sigma=os.path.join(args.stage4, 'rough_sigma_per_subject.csv'),
                  extraction=os.path.join(args.stage4, 'stage4_extraction_fixedonly.csv'),
                  peaks_primary=os.path.join(args.stage4, 'peak_detection', 'peaks_primary.csv'), synthetic=syn)
    outs = [os.path.join(args.out_dir, f) for f in
            ('r1_class_roughness_values.csv', 'r1_class_roughness_stats.csv', 'r1_class_roughness.json')]
    rc.refuse_existing(outs)
    with open(syn, encoding='utf-8') as fh:
        with_ci = json.load(fh)['passed']
    assert with_ci in (True, False)

    cls, thr = rc.read_classes(inputs['peaks_primary']), rc.read_thresholds(inputs['thresholds'])
    sig = {r['subject']: r for r in rc.read_csv(inputs['rough_sigma'])}
    noi = {r['subject']: float(r['noise_31_40Hz']) for r in rc.read_csv(inputs['extraction'])}
    assert set(cls) == set(thr) == set(sig) and set(cls) <= set(noi)
    assert all(np.isclose(float(sig[s]['real_noise_31_40Hz']), noi[s], rtol=0, atol=1e-12) for s in cls)
    vals = [dict(subject=s, class_p95=cls[s], thr_p95=thr[s], rough_sigma=float(sig[s]['rough_sigma']),
                 noise_31_40Hz=noi[s]) for s in sorted(cls) if cls[s] in ('peak', 'no_peak')]
    no, pk = ([v for v in vals if v['class_p95'] == c] for c in ('no_peak', 'peak'))
    if (len(no), len(pk)) != (N_NO, N_PK):
        raise SystemExit(f'groups {len(no)} / {len(pk)}, expected {N_NO} / {N_PK}')

    rows = []
    for q in LABELS:
        x, y = (np.array([v[q] for v in grp]) for grp in (no, pk))
        u, p, method = mwu(x, y)
        row = dict(quantity=q, n_no_peak=x.size, n_peak=y.size, U_no_peak=u, p=p, p_method=method,
                   r_rb=2 * u / (x.size * y.size) - 1)
        row['p_exact'] = exact_p(x, y)
        row['ci_lo'], row['ci_hi'] = logit_ci(x, y, use_t=True) if with_ci else (None, None)
        for tag, z in (('no_peak', x), ('peak', y)):
            row.update({f'{tag}_{k}': float(v) for k, v in
                        zip(('min', 'q1', 'median', 'q3', 'max'), np.percentile(z, [0, 25, 50, 75, 100]))})
            row[f'{tag}_n_zero'] = int(np.sum(z == 0))
        rows.append(row)
    key = 'p' if with_ci else 'p_exact'                                # fallback of §11ad-1: exact p, no CI
    for row, ph in zip(rows, holm([r[key] for r in rows])):
        row['p_holm'] = float(ph)
        sg, lo, hi = ph < 0.05, row['ci_lo'], row['ci_hi']
        if not with_ci:
            lo = hi = row['r_rb']
        row['direction'] = 'higher' if sg and lo > 0 else 'lower' if sg and hi < 0 else 'neither'
    b, c = rows[1]['direction'], rows[2]['direction']                  # (a) carries no verdict (§11ad)
    reading = 'R1' if b == c == 'higher' else 'R2' if b == c == 'neither' else 'R3'

    rho = {f'{p}~{q}': float(spearmanr([v[p] for v in vals], [v[q] for v in vals]).statistic)
           for p, q in (('thr_p95', 'rough_sigma'), ('thr_p95', 'noise_31_40Hz'), ('rough_sigma', 'noise_31_40Hz'))}
    rc.write_csv(outs[0], vals)
    rc.write_csv(outs[1], rows)
    with open(outs[2], 'w', encoding='utf-8') as fh:
        json.dump(dict(rule='decision log §11ad, §11ad-1 (post-hoc)', labels=LABELS, sign='positive r: no_peak higher',
                       sigma_calibration_band_hz=[31, 40], beta_band_hz=[13, 30], p_used=key,
                       interval='logit-DeLong, t, Satterthwaite df' if with_ci else None, stats=rows, spearman_38=rho, verdict_from=['rough_sigma', 'noise_31_40Hz'],
                       reading=reading, provenance=rc.provenance(__file__, inputs)), fh, indent=2, ensure_ascii=False)
    for r in rows:
        print(json.dumps(r))
    print('spearman', rho)
    print('CI reported:', with_ci, '| reading:', reading)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--mode', required=True, choices=('synthetic', 'synthetic2', 'real'))
    ap.add_argument('--stage4')
    ap.add_argument('--out-dir', required=True)
    args = ap.parse_args()
    if args.mode == 'synthetic':
        synthetic(args)
    elif args.mode == 'synthetic2':
        synthetic2(args)
    else:
        if not args.stage4:
            ap.error('--stage4 is required in mode real')
        real(args)


if __name__ == '__main__':
    main()
