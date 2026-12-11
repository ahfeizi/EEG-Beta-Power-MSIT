"""Sample-size sensitivity, bootstrap CIs, trial counts and two figures for the Psychophysiology version.

Rule: docs/decision_log.md §11ao (post hoc, written before this script was run). Nothing here changes a test,
a verdict or a classification; everything is descriptive.

    python r1_psyp_sensitivity_cis.py --out-root <outRoot> --eeg-root <eegOutRoot> --out-dir <outRoot>/review1/psyp_sensitivity

Parts
  A  Monte Carlo sensitivity (80 % power) of the Friedman test (k = 4), the three-level Page test and the 14-vs-24
     Mann-Whitney test, n as in the manuscript, with analytic cross-checks and a type I check at delta = 0.
     The test statistics are computed in vectorized form; before use, each vectorized p-value is verified against
     the SciPy function the manuscript used (friedmanchisquare, page_trend_test, mannwhitneyu exact).
  B  Percentile bootstrap CIs over participants (B = 10,000): matched-pairs rank-biserial r, Kendall's W (method (b):
     pairs of distinct original participants; the plain resample (a) as a diagnostic, with a synthetic coverage
     check), and the Page effect size rho-bar. Step 0 reproduces every stored point estimate or stops.
  C  Trial counts per condition and class, and the proportion of task trials rejected by the 150 uV rule (counting).
  D  Figure 3 (ERD% by condition, plotted from the stored CSV) and a supplementary figure of grand-average task
     spectra recomputed from the stored trial windows with the estimator of stage5_erd_by_condition.psd_band.
"""
import argparse
import csv
import glob
import hashlib
import itertools
import json
import os
import sys

import numpy as np
from scipy.io import loadmat
from scipy.optimize import brentq
from scipy.signal import welch
from scipy.stats import chi2 as chi2dist, friedmanchisquare, mannwhitneyu, ncx2, norm, page_trend_test

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, 'revision', 'stage5'))
import stage5_erd_stats as st                  # noqa: E402  (rank_biserial, read_cells, COND_ORDER, TREND_LEVELS)
import stage5_robust_sensitivity as rb         # noqa: E402  (read_trials, build_cells: median / trim20 cells)
import stage5_erd_by_condition as erd          # noqa: E402  (load_trials, NPERSEG, NOVERLAP, ROI)

SEED = 20261211
ALPHA, POWER = 0.05, 0.80
N_SUB, K = 39, 4
N_NO, N_PK = 14, 24
HOLM_ALPHA = 0.025                              # first Holm step of the two-test family (r1_residual_trend_stats.csv)
RHOS = (0.2, 0.5, 0.8)
PATTERN = np.array([0.0, 1.0, 1.0, 2.0])        # 00, S0, F0, FS: number of conflict sources
R_MC = 10_000
B = 10_000
SYN_SETS, SYN_B, SYN_TRUTH = 1000, 2000, 20_000
SYN_TARGET_W = (0.04, 0.14, 0.48)
FOUR_LEVEL = ('00', 'S0', 'F0', 'FS')
DISPLAY = ('00', 'S0', 'F0', 'FS')
COND_LABEL = {'00': '00 (no conflict)', 'S0': 'S0 (Simon)', 'F0': 'F0 (flanker)', 'FS': 'FS (double)'}
COLORS = {'00': '#257de0', 'S0': '#f47230', 'F0': '#00b894', 'FS': '#f2a600'}   # validated (dataviz validator)
STYLES = {'00': '-', 'S0': '--', 'F0': '-.', 'FS': ':'}


def sha256(p):
    with open(p, 'rb') as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def write_csv(path, rows):
    with open(path, 'w', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def read_csv(path):
    with open(path, newline='') as fh:
        return list(csv.DictReader(fh))


def close(a, b, tol, what):
    rel = abs(a - b) / max(abs(b), 1e-12)
    if rel > tol:
        raise SystemExit(f'provenance check failed: {what}: {a!r} vs stored {b!r} (rel {rel:.2e})')
    return rel


# ----------------------------------------------------------------------------------------------- statistics
def row_ranks(x):
    """Ranks 1..k within each row of (..., n, k); continuous data, no ties (asserted by the callers)."""
    return np.argsort(np.argsort(x, axis=-1), axis=-1) + 1.0


def friedman_vec(x):
    """x: (R, n, k). Friedman chi2 (no ties), its p and Kendall's W, as scipy.stats.friedmanchisquare."""
    _, n, k = x.shape
    rs = row_ranks(x).sum(axis=1)
    c2 = 12.0 / (n * k * (k + 1)) * (rs ** 2).sum(axis=1) - 3.0 * n * (k + 1)
    return c2, chi2dist.sf(c2, k - 1), c2 / (n * (k - 1))


def page_vec(lev):
    """lev: (R, n, k) in hypothesized increasing order. Page's L and its asymptotic one-sided p, as
    scipy.stats.page_trend_test(method='asymptotic'); rho-bar = mean within-participant Spearman."""
    _, n, k = lev.shape
    r = row_ranks(lev)
    L = (r.sum(axis=1) * np.arange(1, k + 1)).sum(axis=1)
    mu = n * k * (k + 1) ** 2 / 4.0
    var = n * k ** 2 * (k + 1) * (k ** 2 - 1) / 144.0
    return L, norm.sf((L - mu) / np.sqrt(var)), rho_bar_from_L(L, n, k)


def rho_bar_from_L(L, n, k):
    return 12.0 * L / (n * k * (k ** 2 - 1)) - 3.0 * (k + 1) / (k - 1)


def levels3(x):
    """(…, n, 4) in COND order 00, S0, F0, FS -> three levels 00 < mean(S0, F0) < FS, as stage5_erd_stats."""
    return np.stack([x[..., 0], x[..., [1, 2]].mean(axis=-1), x[..., 3]], axis=-1)


def mwu_U(x, y):
    """U of x (scipy's statistic) for (R, n1), (R, n2); no ties."""
    allv = np.concatenate([x, y], axis=1)
    r = np.argsort(np.argsort(allv, axis=1), axis=1) + 1.0
    n1 = x.shape[1]
    return r[:, :n1].sum(axis=1) - n1 * (n1 + 1) / 2.0


def verify_vectorized(rng):
    """The vectorized statistics must equal SciPy's on random data before they are used."""
    out = {}
    x = rng.standard_normal((300, N_SUB, K)) + 0.3 * PATTERN
    c2, p, _ = friedman_vec(x)
    ref = np.array([friedmanchisquare(*x[i].T) for i in range(x.shape[0])])
    out['friedman_max_abs_diff_p'] = float(np.max(np.abs(p - ref[:, 1])))
    out['friedman_max_abs_diff_chi2'] = float(np.max(np.abs(c2 - ref[:, 0])))
    lev = levels3(x)
    L, pp, _ = page_vec(lev)
    refs = [page_trend_test(lev[i], ranked=False) for i in range(lev.shape[0])]
    assert all(r.method == 'asymptotic' for r in refs), 'page_trend_test did not choose the asymptotic method'
    out['page_max_abs_diff_L'] = float(np.max(np.abs(L - np.array([r.statistic for r in refs]))))
    out['page_max_abs_diff_p'] = float(np.max(np.abs(pp - np.array([r.pvalue for r in refs]))))
    a, b = rng.standard_normal((300, N_NO)) + 0.5, rng.standard_normal((300, N_PK))
    U = mwu_U(a, b)
    refm = [mannwhitneyu(a[i], b[i], method='exact') for i in range(300)]
    out['mwu_max_abs_diff_U'] = float(np.max(np.abs(U - np.array([r.statistic for r in refm]))))
    for key, v in out.items():
        assert v < 1e-9, f'vectorized statistic differs from SciPy: {key} = {v}'
    return out


class ExactMWU:
    """Exact two-sided Mann-Whitney p as a function of U, taken from scipy.stats.mannwhitneyu(method='exact')."""
    def __init__(self, n1, n2):
        self.n1, self.n2, self.cache = n1, n2, {}

    def p(self, U):
        out = np.empty(U.size)
        for i, u in enumerate(U):
            key = int(round(u))
            if key not in self.cache:
                x = self._data_with_U(key)
                res = mannwhitneyu(x, np.arange(self.n2, dtype=float), method='exact')
                assert int(round(res.statistic)) == key
                self.cache[key] = float(res.pvalue)
            out[i] = self.cache[key]
        return out

    def _data_with_U(self, U):
        """x of size n1 whose U against y = 0..n2-1 equals U: each x_i beats c_i of the y values."""
        c = np.zeros(self.n1, dtype=int)
        rem = U
        for i in range(self.n1):
            c[i] = min(self.n2, rem)
            rem -= c[i]
        assert rem == 0
        return c - 0.5 + 1e-3 * np.arange(self.n1)     # distinct, no ties with y


# ----------------------------------------------------------------------------------------------- part A
def mc_paired(Z, U, rho, delta):
    """Data for A1/A2: (R, n, 4), exchangeable correlation rho, means delta * PATTERN."""
    return np.sqrt(rho) * U + np.sqrt(1.0 - rho) * Z + delta * PATTERN


def solve_delta(power_fn, lo=0.0, hi=0.25, tol=1e-4):
    while power_fn(hi)[0] < POWER:
        hi *= 2.0
        assert hi < 100, 'power never reached 0.80'
    while hi - lo > tol:
        mid = 0.5 * (lo + hi)
        if power_fn(mid)[0] >= POWER:
            hi = mid
        else:
            lo = mid
    return hi


def part_a(rng_a):
    rows = []
    Z = rng_a.standard_normal((R_MC, N_SUB, K))
    U = rng_a.standard_normal((R_MC, N_SUB, 1))
    for rho in RHOS:
        def fried(d):
            _, p, w = friedman_vec(mc_paired(Z, U, rho, d))
            return float(np.mean(p < ALPHA)), float(np.mean(w))

        def page(d):
            _, p, rb_ = page_vec(levels3(mc_paired(Z, U, rho, d)))
            return float(np.mean(p < ALPHA)), float(np.mean(rb_))
        for test, fn, eff in (('friedman_k4', fried, 'kendall_w'), ('page_3level_one_sided', page, 'rho_bar')):
            d = solve_delta(fn)
            pw, m = fn(d)
            t1, m0 = fn(0.0)
            rows.append(dict(test=test, n1=N_SUB, n2='', rho=rho, alpha=ALPHA, delta=d, power=pw,
                             mc_se_power=float(np.sqrt(pw * (1 - pw) / R_MC)), effect_scale=eff,
                             mean_effect_at_80=m, type1_rate_delta0=t1, mean_effect_delta0=m0))
    X = rng_a.standard_normal((R_MC, N_NO))
    Y = rng_a.standard_normal((R_MC, N_PK))
    ex = ExactMWU(N_NO, N_PK)
    for alpha in (ALPHA, HOLM_ALPHA):
        def mw(d):
            u = mwu_U(X + d, Y)
            return float(np.mean(ex.p(u) < alpha)), float(np.mean(2.0 * u / (N_NO * N_PK) - 1.0))
        d = solve_delta(mw)
        pw, m = mw(d)
        t1, m0 = mw(0.0)
        rows.append(dict(test='mannwhitney_exact_two_sided', n1=N_NO, n2=N_PK, rho='', alpha=alpha, delta=d,
                         power=pw, mc_se_power=float(np.sqrt(pw * (1 - pw) / R_MC)), effect_scale='r_rb',
                         mean_effect_at_80=m, type1_rate_delta0=t1, mean_effect_delta0=m0))
    # analytic cross-checks
    crit = chi2dist.isf(ALPHA, K - 1)
    lam = brentq(lambda l: ncx2.sf(crit, K - 1, l) - POWER, 1e-6, 100)
    zb = norm.ppf(POWER)
    c = N_NO / (N_NO + N_PK)
    analytic = dict(
        friedman_lambda=lam, friedman_W=(lam + K - 1) / (N_SUB * (K - 1)),
        page_rho_bar=(norm.ppf(1 - ALPHA) + zb) / np.sqrt(N_SUB * (3 - 1)),
        mwu_r_rb_noether={str(a): 2.0 * (norm.ppf(1 - a / 2) + zb) / np.sqrt(12 * c * (1 - c) * (N_NO + N_PK))
                          for a in (ALPHA, HOLM_ALPHA)})
    return rows, analytic


# ----------------------------------------------------------------------------------------------- part B
def spearman_matrix(m):
    """Pairwise Spearman correlation between participants' rank vectors over the k conditions (no ties)."""
    n, k = m.shape
    assert all(np.unique(r).size == k for r in m), 'tied cell values within a participant'
    c = row_ranks(m) - (k + 1) / 2.0
    return c @ c.T / (k * (k ** 2 - 1) / 12.0)


def w_boot(m, counts):
    """Kendall's W under resampling counts (B, n): method (b), distinct original pairs, and (a), plain."""
    n = m.shape[0]
    S = spearman_matrix(m)
    tot = np.einsum('bi,ij,bj->b', counts, S, counts, optimize=True)
    sq = (counts ** 2).sum(axis=1)
    rb_b = (tot - sq) / (n * n - sq)                 # S_ii = 1: remove every pair of copies of one participant
    rb_a = (tot - n) / (n * (n - 1))                 # remove only the n self-positions, as the Friedman test does
    return ((n - 1) * rb_b + 1) / n, ((n - 1) * rb_a + 1) / n


def w_point(m):
    n = m.shape[0]
    S = spearman_matrix(m)
    return ((n - 1) * (S.sum() - n) / (n * (n - 1)) + 1) / n


def pct(v):
    lo, hi = np.percentile(v, [2.5, 97.5])
    return float(lo), float(hi)


def rho_i(lev):
    """Per-participant Spearman between the hypothesized order 1..k and the ranks of the levels."""
    n, k = lev.shape
    d = row_ranks(lev) - np.arange(1, k + 1)
    return 1.0 - 6.0 * (d ** 2).sum(axis=1) / (k * (k ** 2 - 1))


def part_b(args, rng_b, counts):
    S5 = os.path.join(args.out_root, 'stage5')
    cells, _ = st.read_cells(os.path.join(S5, 'erd', 'stage5_erd_per_subject_condition.csv'))
    omni = {(r['metric'], r['miniblock_class']): r for r in read_csv(os.path.join(S5, 'erd', 'stage5_erd_stats_omnibus.csv'))}
    pairs = {(r['metric'], r['miniblock_class'], r['pair']): r for r in read_csv(os.path.join(S5, 'erd', 'stage5_erd_stats_pairwise.csv'))}
    trend = {(r['metric'], r['miniblock_class']): r for r in read_csv(os.path.join(S5, 'erd', 'stage5_erd_stats_trend.csv'))}
    trend4 = {(r['metric'], r['miniblock_class']): r for r in read_csv(os.path.join(S5, 'trend_fourlevel', 'stage5_trend_fourlevel.csv'))}
    romni = {(r['estimator'], r['metric'], r['miniblock_class']): r for r in read_csv(os.path.join(S5, 'robust', 'stage5_robust_omnibus.csv'))}
    trials = rb.read_trials(os.path.join(S5, 'erd', 'stage5_erd_per_trial.csv'))
    robust = {how: rb.build_cells(trials, how) for how in ('median', 'trim20')}
    rows, checks = [], []
    idx = {c: j for j, c in enumerate(st.COND_ORDER)}

    # B2 Kendall's W
    w_list = [('mean', 'erd_pct', 'all'), ('mean', 'erd_pct', 'first'), ('mean', 'erd_pct', 'later'),
              ('median', 'erd_pct', 'first'), ('trim20', 'erd_pct', 'first'),
              ('mean', 'baseline_power_mean', 'first'), ('mean', 'baseline_power_mean', 'later')]
    for est, metric, cls in w_list:
        subs, m = cells[(metric, cls)] if est == 'mean' else robust[est][(metric, cls)]
        assert m.shape == (N_SUB, K)
        stored = float(omni[(metric, cls)]['kendall_w'] if est == 'mean' else romni[(est, metric, cls)]['kendall_w'])
        w = w_point(m)
        checks.append(dict(what=f'W {est} {metric} {cls}', rel=close(w, stored, 1e-9, f'W {est} {metric} {cls}')))
        wb, wa = w_boot(m, counts)
        rep = np.repeat(m, counts[0].astype(int), axis=0)
        close(wa[0], float(friedmanchisquare(*rep.T).statistic) / (N_SUB * (K - 1)), 1e-9, 'plain W vs scipy')
        lb, hb = pct(wb)
        la, ha = pct(wa)
        rows.append(dict(family='kendall_w', estimator=est, metric=metric, miniblock_class=cls, item='',
                         estimate=w, stored=stored, ci_lo=lb, ci_hi=hb, method='percentile, distinct-pair (b)',
                         diag_plain_ci_lo=la, diag_plain_ci_hi=ha, boot_mean=float(wb.mean()),
                         diag_plain_boot_mean=float(wa.mean())))

    # B1 rank-biserial, ERD pairs (all six, pooled and first)
    for cls in ('all', 'first'):
        subs, m = cells[('erd_pct', cls)]
        for i, j in itertools.combinations(range(K), 2):
            name = f'{st.COND_ORDER[i]}_vs_{st.COND_ORDER[j]}'
            x, y = m[:, i], m[:, j]
            r = st.rank_biserial(x, y)[0]
            stored = float(pairs[('erd_pct', cls, name)]['r_rankbiserial'])
            checks.append(dict(what=f'r_rb erd {cls} {name}', rel=close(r, stored, 1e-9, f'r_rb {cls} {name}')))
            bs = boot_rrb(x, y, counts)
            lo, hi = pct(bs)
            rows.append(dict(family='r_rb', estimator='mean', metric='erd_pct', miniblock_class=cls, item=name,
                             estimate=r, stored=stored, ci_lo=lo, ci_hi=hi, method='percentile',
                             diag_plain_ci_lo='', diag_plain_ci_hi='', boot_mean=float(bs.mean()),
                             diag_plain_boot_mean=''))

    # B1 rank-biserial, rest versus task (mean estimator, Table 2)
    per = {r['subject']: r for r in read_csv(os.path.join(S5, 'rest_vs_task', 'stage5_rest_vs_task_per_subject.csv'))}
    tests = {(r['band'], r['estimator'], r['comparison']): r for r in read_csv(os.path.join(S5, 'rest_vs_task', 'stage5_rest_vs_task_tests.csv'))}
    subs = sorted(per)
    assert len(subs) == N_SUB
    for band in ('beta_13_30', 'control_55_95'):
        for name, a, b_ in (('A_taskpre_vs_rest', 'taskpre', 'rest'), ('B_control_vs_rest', 'control', 'rest'),
                            ('C_taskpre_vs_control', 'taskpre', 'control')):
            xa = np.array([float(per[s][f'{a}_{band}']) for s in subs])
            xb = np.array([float(per[s][f'{b_}_{band}']) for s in subs])
            d = np.log10(xa) - np.log10(xb)
            r = st.rank_biserial(d, np.zeros_like(d))[0]
            stored = float(tests[(band, 'mean', name)]['r_rankbiserial'])
            checks.append(dict(what=f'r_rb rest-vs-task {band} {name}', rel=close(r, stored, 1e-9, f'r_rb {band} {name}')))
            bs = boot_rrb(d, np.zeros_like(d), counts)
            lo, hi = pct(bs)
            rows.append(dict(family='r_rb', estimator='mean', metric=f'log10_ratio_{band}', miniblock_class='',
                             item=name, estimate=r, stored=stored, ci_lo=lo, ci_hi=hi, method='percentile',
                             diag_plain_ci_lo='', diag_plain_ci_hi='', boot_mean=float(bs.mean()),
                             diag_plain_boot_mean=''))

    # B3 Page effect size rho-bar
    for metric, cls, nlev in (('erd_pct', 'all', 3), ('erd_pct', 'first', 3), ('erd_pct', 'first', 4),
                              ('baseline_power_mean', 'first', 3)):
        subs, m = cells[(metric, cls)]
        if nlev == 3:
            lev = np.column_stack([m[:, [idx[c] for c in g]].mean(axis=1) for g in st.TREND_LEVELS])
            stored_L = float(trend[(metric, cls)]['page_L'])
        else:
            lev = m[:, [idx[c] for c in FOUR_LEVEL]]
            stored_L = float(trend4[(metric, cls)]['page_L_4'])
        L = float(page_trend_test(lev, ranked=False).statistic)
        checks.append(dict(what=f'L {metric} {cls} {nlev}', rel=close(L, stored_L, 1e-9, f'L {metric} {cls} {nlev}')))
        ri = rho_i(lev)
        close(float(ri.mean()), float(rho_bar_from_L(L, N_SUB, nlev)), 1e-9, 'rho-bar identity')
        bs = counts @ ri / N_SUB
        lo, hi = pct(bs)
        rows.append(dict(family='page_rho_bar', estimator='mean', metric=metric, miniblock_class=cls,
                         item=f'{nlev}-level L={L:g}', estimate=float(ri.mean()), stored=stored_L, ci_lo=lo,
                         ci_hi=hi, method='percentile', diag_plain_ci_lo='', diag_plain_ci_hi='',
                         boot_mean=float(bs.mean()), diag_plain_boot_mean=''))
    return rows, checks, cells


def boot_rrb(x, y, counts):
    out = np.empty(counts.shape[0])
    ids = np.arange(x.size)
    for b in range(counts.shape[0]):
        sel = np.repeat(ids, counts[b].astype(int))
        out[b] = st.rank_biserial(x[sel], y[sel])[0]
    return out


def synthetic_w(rng_s):
    """Coverage of the (a) and (b) intervals for the expected W at n = 39 (descriptive check, §11ao-B2)."""
    rows = []
    U = rng_s.standard_normal((4000, N_SUB, 1))
    Z = rng_s.standard_normal((4000, N_SUB, K))

    def mean_w(d):
        return float(np.mean(friedman_vec(mc_paired(Z, U, 0.5, d))[2]))
    for target in SYN_TARGET_W:
        d = 0.0 if mean_w(0.0) >= target else brentq(lambda v: mean_w(v) - target, 0.0, 5.0, xtol=1e-4)
        truth = float(np.mean(friedman_vec(mc_paired(rng_s.standard_normal((SYN_TRUTH, N_SUB, K)),
                                                     rng_s.standard_normal((SYN_TRUTH, N_SUB, 1)), 0.5, d))[2]))
        cov_a = cov_b = 0
        for _ in range(SYN_SETS):
            m = mc_paired(rng_s.standard_normal((N_SUB, K)), rng_s.standard_normal((N_SUB, 1)), 0.5, d)
            cnt = rng_s.multinomial(N_SUB, np.full(N_SUB, 1.0 / N_SUB), size=SYN_B).astype(float)
            wb, wa = w_boot(m, cnt)
            lb, hb = pct(wb)
            la, ha = pct(wa)
            cov_b += lb <= truth <= hb
            cov_a += la <= truth <= ha
        rows.append(dict(target_W=target, delta=d, expected_W_n39=truth, n_datasets=SYN_SETS, n_boot=SYN_B,
                         coverage_b_distinct=cov_b / SYN_SETS, coverage_a_plain=cov_a / SYN_SETS))
    return rows


# ----------------------------------------------------------------------------------------------- part C
def part_c(args):
    S5 = os.path.join(args.out_root, 'stage5', 'erd')
    cnt_rows = []
    cells = read_csv(os.path.join(S5, 'stage5_erd_per_subject_condition.csv'))
    for cls in ('all', 'first', 'later'):
        for c in DISPLAY:
            v = np.array([int(float(r['n_trials'])) for r in cells if r['miniblock_class'] == cls and r['condition'] == c])
            assert v.size == N_SUB
            cnt_rows.append(dict(miniblock_class=cls, condition=c, n_subjects=v.size, mean=float(v.mean()),
                                 median=float(np.median(v)), min=int(v.min()), max=int(v.max())))
    per_sub, mismatch = {}, 0
    for r in read_csv(os.path.join(S5, 'stage5_erd_per_trial.csv')):
        d = per_sub.setdefault(r['subject'], dict(total=0, outside=0, in_block=0, rejected=0, usable=0))
        d['total'] += 1
        inb = r['outside_baseline'] == '0' and r['outside_active'] == '0'
        rej = inb and (r['rejected_baseline'] == '1' or r['rejected_active'] == '1')
        use = r['usable'] == '1'
        d['outside'] += not inb
        d['in_block'] += inb
        d['rejected'] += rej
        d['usable'] += use
        mismatch += use != (inb and not rej)
    rej_rows = [dict(subject=s, **d, prop_rejected=d['rejected'] / d['in_block']) for s, d in sorted(per_sub.items())]
    pr = np.array([r['prop_rejected'] for r in rej_rows])
    summ = dict(n_subjects=len(rej_rows), total_trials=int(sum(r['total'] for r in rej_rows)),
                outside_blocks=int(sum(r['outside'] for r in rej_rows)),
                in_block=int(sum(r['in_block'] for r in rej_rows)),
                rejected=int(sum(r['rejected'] for r in rej_rows)), usable=int(sum(r['usable'] for r in rej_rows)),
                usable_mismatch_trials=int(mismatch),
                pooled_prop_rejected=float(sum(r['rejected'] for r in rej_rows) / sum(r['in_block'] for r in rej_rows)),
                median_prop_rejected=float(np.median(pr)), min_prop_rejected=float(pr.min()),
                max_prop_rejected=float(pr.max()),
                n_subjects_zero_rejected=int((pr == 0).sum()))
    return cnt_rows, rej_rows, summ


# ----------------------------------------------------------------------------------------------- part D
def psd_full(x, fs):
    """The estimator of stage5_erd_by_condition.psd_band, returning the full ROI-averaged spectrum per window."""
    nch, ns, ntr = x.shape
    xx = np.moveaxis(x, 2, 1)
    f, p = welch(xx.reshape(nch * ntr, ns), fs=fs, window='hann', nperseg=erd.NPERSEG, noverlap=erd.NOVERLAP,
                 nfft=erd.NPERSEG, detrend='constant', scaling='density', average='mean', axis=-1)
    return f, p.reshape(nch, ntr, f.size).mean(axis=0)


def part_d_spectra(args, cells_ref):
    files = sorted(glob.glob(os.path.join(args.eeg_root, 'stage5', 'trials', 'sub-*_msit_trials.mat')))
    assert len(files) == N_SUB, f'{len(files)} trial files'
    ref = {(r['subject'], r['condition'], r['miniblock_class']): r for r in
           read_csv(os.path.join(args.out_root, 'stage5', 'erd', 'stage5_erd_per_subject_condition.csv'))}
    ctrl_ref = {r['subject']: float(r['control_beta_13_30']) for r in
                read_csv(os.path.join(args.out_root, 'stage5', 'rest_vs_task', 'stage5_rest_vs_task_per_subject.csv'))}
    spec, worst, f_keep = {}, 0.0, None
    for path in files:
        rec = erd.load_trials(path)
        sub, fs = rec['subject'], rec['fs']
        assert not rec['excluded_D12']
        f, pb = psd_full(rec['base'], fs)
        _, pa = psd_full(rec['act'], fs)
        band = (f >= erd.BETA[0]) & (f <= erd.BETA[1])
        f_keep = f
        exp = rec['exported'].astype(int)
        for cname_i, cname in enumerate(erd.COND_ORDER):
            for cls, sel in (('all', None), ('first', 1), ('later', 0)):
                tsel = [(e - 1) for i, e in enumerate(exp) if e and rec['usable'][i] == 1
                        and int(rec['cond'][i]) - 1 == cname_i and (sel is None or int(rec['first_mb'][i]) == sel)]
                mb, ma = pb[tsel].mean(axis=0), pa[tsel].mean(axis=0)
                r = ref[(sub, cname, cls)]
                worst = max(worst, close(float(mb[band].mean()), float(r['baseline_power_mean']), 1e-6, f'{sub} {cname} {cls} base'),
                            close(float(ma[band].mean()), float(r['active_power_mean']), 1e-6, f'{sub} {cname} {cls} act'))
                if cls != 'all':
                    spec[(sub, cls, 'pre-stimulus', cname)] = mb
                    spec[(sub, cls, 'post-onset', cname)] = ma
        c = loadmat(os.path.join(args.eeg_root, 'stage5', 'control', f'{sub}_msit_control.mat'))
        x = np.asarray(c['ctrl'], dtype=np.float64)
        x = x[:, :, None] if x.ndim == 2 else x
        _, pc = psd_full(x, fs)
        worst = max(worst, close(float(pc[:, band].mean(axis=1).mean()), ctrl_ref[sub], 1e-6, f'{sub} control'))
        # §11ao-D2: the control window per condition, i.e. the condition of the upcoming first-in-mini-block
        # trial whose inter-mini-block interval holds the window (stage5_export_control_task.m). The first
        # run of this script pooled the conditions here, against the rule; corrected 2026-12-11.
        cnames = tuple(str(np.ravel(v)[0]) for v in np.ravel(c['condNames']))
        assert cnames == erd.COND_ORDER, f'{sub}: control conditions {cnames}'
        exp_c = np.ravel(c['trialExported']).astype(int)
        ccond = np.ravel(c['trialCond']).astype(int)
        order = np.argsort(exp_c[exp_c > 0])
        ccond = ccond[exp_c > 0][order]                        # condition of each exported window, in ctrl order
        assert ccond.size == pc.shape[0] and np.array_equal(np.sort(exp_c[exp_c > 0]), np.arange(1, ccond.size + 1))
        for cname_i, cname in enumerate(erd.COND_ORDER):
            sel = ccond == cname_i + 1
            assert sel.any(), f'{sub}: no control window for {cname}'
            spec[(sub, 'first', 'control', cname)] = pc[sel].mean(axis=0)
    return spec, f_keep, worst


def plot_fig3(cells, out_base):
    import matplotlib
    matplotlib.use('Agg')
    matplotlib.rcParams.update({'pdf.fonttype': 42, 'ps.fonttype': 42, 'font.size': 8, 'axes.titlesize': 8.5,
                                'axes.spines.top': False, 'axes.spines.right': False})
    import matplotlib.pyplot as plt
    idx = {c: j for j, c in enumerate(st.COND_ORDER)}
    fig, axes = plt.subplots(1, 3, figsize=(7.0, 2.7), sharey=True)
    xs = np.arange(len(DISPLAY))
    meds = {}
    for ax, (cls, title) in zip(axes, (('all', 'All trials'), ('first', 'First in mini-block'),
                                       ('later', 'Later in mini-block'))):
        subs, m = cells[('erd_pct', cls)]
        v = m[:, [idx[c] for c in DISPLAY]]
        for row in v:
            ax.plot(xs, row, color='#9a9a9a', lw=0.5, alpha=0.55, zorder=1)
        ax.scatter(np.repeat(xs[None, :], v.shape[0], 0).ravel() + 0.0, v.ravel(), s=6, color='#7a7a7a',
                   alpha=0.6, lw=0, zorder=2)
        q1, md, q3 = np.percentile(v, [25, 50, 75], axis=0)
        meds[cls] = md
        ax.errorbar(xs + 0.18, md, yerr=[md - q1, q3 - md], fmt='o', ms=4.5, color='#191919', ecolor='#191919',
                    elinewidth=1.4, capsize=0, zorder=3)
        ax.axhline(0, color='#666666', lw=0.6, zorder=0)
        ax.set_xticks(xs, DISPLAY)
        ax.set_xlim(-0.4, 3.6)
        ax.set_title(f'{title} (n = {v.shape[0]})')
        ax.set_xlabel('Condition (conflict sources 0, 1, 1, 2)')
    axes[0].set_ylabel('ERD% (positive = desynchronization)')
    fig.tight_layout()
    fig.savefig(out_base + '.pdf')
    fig.savefig(out_base + '.png', dpi=300)
    plt.close(fig)
    return meds


def plot_spectra(spec, f, out_base):
    import matplotlib
    matplotlib.use('Agg')
    matplotlib.rcParams.update({'pdf.fonttype': 42, 'ps.fonttype': 42, 'font.size': 8, 'axes.titlesize': 8.5,
                                'axes.spines.top': False, 'axes.spines.right': False})
    import matplotlib.pyplot as plt
    keep = (f >= 2) & (f <= 100)
    subs = sorted({k[0] for k in spec})
    ga = {}
    fig, axes = plt.subplots(2, 3, figsize=(7.0, 4.4), sharex=True, sharey=True)
    panels = ((0, 0, 'first', 'pre-stimulus', 'First · pre-stimulus\n−500 to 0 ms'),
              (0, 1, 'first', 'post-onset', 'First · post-onset\n0 to 1000 ms'),
              (0, 2, 'first', 'control', 'First · within-task control\n500 ms between mini-blocks'),
              (1, 0, 'later', 'pre-stimulus', 'Later · pre-stimulus\n−500 to 0 ms'),
              (1, 1, 'later', 'post-onset', 'Later · post-onset\n0 to 1000 ms'))
    for r_i, c_i, cls, win, title in panels:
        ax = axes[r_i, c_i]
        ax.axvspan(13, 30, color='#efefef', zorder=0)
        ax.axvspan(55, 95, color='#efefef', zorder=0)
        ax.axvspan(47, 53, color='#d6d6d6', zorder=0)
        for cname in DISPLAY:
            g = np.mean([np.log10(spec[(s, cls, win, cname)]) for s in subs], axis=0)
            ga[(cls, win, cname)] = g
            ax.plot(f[keep], g[keep], color=COLORS[cname], ls=STYLES[cname], lw=1.2, label=COND_LABEL[cname])
        ax.set_title(title, fontsize=7.5)
        if r_i == 1 or c_i == 2:
            ax.set_xlabel('Frequency (Hz)')
            ax.xaxis.set_tick_params(labelbottom=True)
        if c_i == 0:
            ax.set_ylabel('log$_{10}$ power (µV²/Hz)')
    axes[1, 2].axis('off')
    h, lab = axes[0, 0].get_legend_handles_labels()
    axes[1, 2].legend(h, lab, frameon=False, fontsize=7.5, loc='center')
    fig.tight_layout()
    fig.savefig(out_base + '.pdf')
    fig.savefig(out_base + '.png', dpi=300)
    plt.close(fig)
    return ga, subs


# ----------------------------------------------------------------------------------------------- §11ao-E1 rerun
def write_spectra(spec, f, o):
    ga, subs = plot_spectra(spec, f, o('psyp_figureS_task_spectra'))
    write_csv(o('psyp_task_spectra_grand_average.csv'),
              [dict(miniblock_class=k[0], window=k[1], condition=k[2], freq_hz=float(fr), mean_log10_power=float(v),
                    n_participants=len(subs)) for k, g in ga.items() for fr, v in zip(f, g)])
    write_csv(o('psyp_task_spectra_per_subject.csv'),
              [dict(subject=k[0], miniblock_class=k[1], window=k[2], condition=k[3], freq_hz=float(fr),
                    power_uV2_per_Hz=float(v)) for k, g in sorted(spec.items()) for fr, v in zip(f, g)])


def spectra_only(args):
    first_mc = os.path.join(args.spectra_only, 'psyp_sensitivity_mc.csv')
    mc_rows = read_csv(first_mc)                                   # fails before anything is written if missing
    os.makedirs(args.out_dir)
    o = lambda name: os.path.join(args.out_dir, name)
    spec, f, worst = part_d_spectra(args, None)
    write_spectra(spec, f, o)
    se_rows = []
    for r in mc_rows:
        p = float(r['type1_rate_delta0'])
        se_rows.append(dict(test=r['test'], rho=r['rho'], alpha=r['alpha'], R=R_MC, type1_rate_delta0=p,
                            mc_se_type1=float(np.sqrt(p * (1 - p) / R_MC))))
    write_csv(o('psyp_type1_mc_se.csv'), se_rows)
    import matplotlib
    meta = dict(script=os.path.basename(__file__), script_sha256=sha256(os.path.abspath(__file__)),
                mode='spectra-only rerun, decision log §11ao-E1', decision_log_sha256=sha256(os.path.join(REPO, 'docs', 'decision_log.md')),
                first_run_mc=dict(path=first_mc, sha256=sha256(first_mc)),
                versions=dict(python=sys.version.split()[0], numpy=np.__version__, matplotlib=matplotlib.__version__),
                spectra_max_rel_diff=worst)
    with open(o('psyp_meta.json'), 'w') as fh:
        json.dump(meta, fh, indent=2)
    print(json.dumps(dict(spectra_max_rel_diff=worst, type1_se=se_rows), indent=1))


# ----------------------------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--out-root', required=True, help='Revision_Output')
    ap.add_argument('--eeg-root', required=True, help='eegOutRoot (Revision_EEG)')
    ap.add_argument('--out-dir', required=True)
    ap.add_argument('--spectra-only', metavar='FIRST_RUN_DIR',
                    help='§11ao-E1: rerun D2 alone (control window per condition) and the type I MC standard errors '
                         'of FIRST_RUN_DIR/psyp_sensitivity_mc.csv, into --out-dir')
    args = ap.parse_args()
    if os.path.exists(args.out_dir):
        raise SystemExit(f'output folder exists, not overwritten: {args.out_dir}')
    if args.spectra_only:
        return spectra_only(args)
    os.makedirs(args.out_dir)
    o = lambda name: os.path.join(args.out_dir, name)

    ss = np.random.SeedSequence(SEED)
    s_ver, s_a, s_b, s_syn = ss.spawn(4)
    verify = verify_vectorized(np.random.default_rng(s_ver))
    print('vectorized statistics verified against SciPy:', verify)

    rows_a, analytic = part_a(np.random.default_rng(s_a))
    write_csv(o('psyp_sensitivity_mc.csv'), rows_a)
    print('A done')

    rng_b = np.random.default_rng(s_b)
    counts = rng_b.multinomial(N_SUB, np.full(N_SUB, 1.0 / N_SUB), size=B).astype(float)
    rows_b, checks, cells = part_b(args, rng_b, counts)
    write_csv(o('psyp_bootstrap_ci.csv'), rows_b)
    write_csv(o('psyp_provenance_checks.csv'), checks)
    print('B done')
    syn = synthetic_w(np.random.default_rng(s_syn))
    write_csv(o('psyp_w_synthetic_coverage.csv'), syn)
    print('B synthetic done')

    cnt_rows, rej_rows, rej_summary = part_c(args)
    write_csv(o('psyp_trial_counts.csv'), cnt_rows)
    write_csv(o('psyp_trial_rejection_per_subject.csv'), rej_rows)

    meds = plot_fig3(cells, o('psyp_figure3_erd_by_condition'))
    omni = {(r['metric'], r['miniblock_class']): r for r in
            read_csv(os.path.join(args.out_root, 'stage5', 'erd', 'stage5_erd_stats_omnibus.csv'))}
    for cls, md in meds.items():
        for c, v in zip(DISPLAY, md):
            close(float(v), float(omni[('erd_pct', cls)][f'median_{c}']), 1e-9, f'Figure 3 median {cls} {c}')
    spec, f, worst = part_d_spectra(args, cells)
    write_spectra(spec, f, o)

    import matplotlib
    import scipy
    inputs = {k: v for k, v in {
        'erd_cells': os.path.join(args.out_root, 'stage5', 'erd', 'stage5_erd_per_subject_condition.csv'),
        'erd_trials': os.path.join(args.out_root, 'stage5', 'erd', 'stage5_erd_per_trial.csv'),
        'erd_omnibus': os.path.join(args.out_root, 'stage5', 'erd', 'stage5_erd_stats_omnibus.csv'),
        'erd_pairwise': os.path.join(args.out_root, 'stage5', 'erd', 'stage5_erd_stats_pairwise.csv'),
        'erd_trend': os.path.join(args.out_root, 'stage5', 'erd', 'stage5_erd_stats_trend.csv'),
        'trend_fourlevel': os.path.join(args.out_root, 'stage5', 'trend_fourlevel', 'stage5_trend_fourlevel.csv'),
        'robust_omnibus': os.path.join(args.out_root, 'stage5', 'robust', 'stage5_robust_omnibus.csv'),
        'rvt_per_subject': os.path.join(args.out_root, 'stage5', 'rest_vs_task', 'stage5_rest_vs_task_per_subject.csv'),
        'rvt_tests': os.path.join(args.out_root, 'stage5', 'rest_vs_task', 'stage5_rest_vs_task_tests.csv')}.items()}
    meta = dict(script=os.path.basename(__file__), script_sha256=sha256(os.path.abspath(__file__)),
                decision_log='docs/decision_log.md §11ao', decision_log_sha256=sha256(os.path.join(REPO, 'docs', 'decision_log.md')),
                imported=dict(stage5_erd_stats=sha256(st.__file__), stage5_robust_sensitivity=sha256(rb.__file__),
                              stage5_erd_by_condition=sha256(erd.__file__)),
                inputs={k: dict(path=v, sha256=sha256(v)) for k, v in inputs.items()},
                versions=dict(python=sys.version.split()[0], numpy=np.__version__, scipy=scipy.__version__,
                              matplotlib=matplotlib.__version__),
                seed=SEED, R_mc=R_MC, B=B, alpha=ALPHA, power=POWER, holm_alpha=HOLM_ALPHA, pattern=PATTERN.tolist(),
                rhos=RHOS, vectorized_vs_scipy=verify, analytic=analytic,
                provenance_max_rel_diff=max(c['rel'] for c in checks), spectra_max_rel_diff=worst,
                trial_rejection=rej_summary,
                r_rb_limitation='for |r| near 1 the bootstrap distribution is bounded at 1; percentile intervals '
                                'tend to under-cover there',
                w_method='(b) mean Spearman over pairs of distinct original participants; (a) plain, diagnostic')
    with open(o('psyp_meta.json'), 'w') as fh:
        json.dump(meta, fh, indent=2)
    print(json.dumps(dict(analytic=analytic, rejection=rej_summary, spectra_max_rel_diff=worst), indent=1))


if __name__ == '__main__':
    main()
