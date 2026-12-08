r"""Review round 1: thresholds with the roughness calibrated on the detrended 31-40 Hz residual (decision log §11ag Stage 2,
§11ag-3; post-hoc bracketing sensitivity analysis). Simulation only: no beta-band quantity of the real data is read.

    python r1_detrended_thresholds.py --mode check --stage4 <outRoot>/stage4 --stage1 <outRoot>/review1/residual_trend
        --out-dir <outRoot>/review1/detrended_thresholds
    python r1_detrended_thresholds.py --mode run   (same arguments)

Recalibration: the frozen search (stage4_calibrate_rough_sigma.calibrate: grids, refinement, floor, extension, 50
repetitions, seed), with the participant's detrended SD as target and every simulated residual detrended in the same way
before its SD is taken. Thresholds: the frozen null cells (stage4_simulate_threshold.run_cell, condition 0, and
stage4_simulate_half_threshold.run_cell) at sigma*, with their original seeds; p90 / p95 / p99 of 1000.
Mode check: with the original target and sigma_i, sub-01, sub-10 and sub-06 must reproduce the stored sigma_i, null values and
thresholds within 1e-9. Mode run refuses to start without a passed check by the same script.
RESUMABLE: one part file per participant (recalibration) and per threshold cell, written when complete; rerun the same command
after an interruption. A manifest refuses a restart under different code or inputs. Finished outputs are never overwritten.
"""
import argparse
import json
import os
import time
from concurrent.futures import ProcessPoolExecutor, as_completed

import numpy as np

import r1_common as rc
from r1_residual_trend import decompose

import stage4_calibrate_rough_sigma as cal                  # frozen; path set by r1_common
import stage4_simulate_half_threshold as hsim               # frozen

core, sim = rc.core, rc.sim
N_REPS = sim.N_REPS
CHECK_SUBJECTS = ('sub-01', 'sub-10', 'sub-06')             # highest, intermediate and zero sigma_i (§11ag)
TOL = 1e-9
METRICS = dict(sd=lambda a: core.noise_floor(a)[cal.BAND], detrended_sd=lambda a: decompose(a)['detrended_sd'])


def sim_median(metric, i, pair, sigma):
    """stage4_calibrate_rough_sigma.sim_median with the statistic as a parameter (same seed, same draws)."""
    rng = np.random.default_rng(np.random.SeedSequence(cal.SEED, spawn_key=(i,)))
    vals = []
    for _ in range(cal.N_REPS):
        runs = core.simulate_runs(rng, pair['run_lengths'], pair['fs'], pair['offset'], pair['exponent'],
                                  rough_sigma=sigma)
        a = core.aperiodic_only(*core.welch_runs(runs, pair['fs']))
        assert a['ok'], f"{pair['subject']}: aperiodic-only fit failed"
        vals.append(METRICS[metric](a))
    return float(np.median(vals))


def calibrate(i, pair, target, metric):
    """The frozen search, run on the chosen statistic."""
    cal.sim_median = lambda *a: sim_median(metric, *a)      # in this worker process only; the file is not changed
    res, pts = cal.calibrate((i, pair, target))
    res['target'] = res.pop('real_noise_31_40Hz')
    return dict(res, metric=metric, points=[(p['sigma'], p['sim_median']) for p in pts])


def half_sizes(pair):
    n = sum(pair['run_lengths']) // int(round(core.EPOCH_S * pair['fs']))
    return sorted({(n + 1) // 2, n // 2})


def null_cell(i, pair, n_ep):
    return sim.run_cell(i, 0, pair, N_REPS) if n_ep == 0 else hsim.run_cell(i, n_ep, pair, N_REPS)


def percentiles(rows):
    v = np.array([float(r['max_beta_pw']) for r in rows])
    assert v.size == N_REPS
    return {f'p{q}': float(np.percentile(v, q, method='linear')) for q in sim.PERCENTILES}


def write_json(path, obj):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(obj, fh, indent=2, ensure_ascii=False)
        fh.flush()
        os.fsync(fh.fileno())                               # a part survives a crash only if it is on disk
    os.replace(tmp, path)


def read_json(path):
    with open(path, encoding='utf-8') as fh:
        return json.load(fh)


def parts_run(tasks, fn, workers, label):
    """tasks: {path: args}. Runs fn(*args) for every missing part and saves it; returns all parts."""
    todo = {p: a for p, a in tasks.items() if not os.path.exists(p)}
    print(f'{label}: {len(tasks)} parts, {len(tasks) - len(todo)} already done', flush=True)
    t0 = time.time()
    if todo:
        with ProcessPoolExecutor(max_workers=workers) as ex:
            fut = {ex.submit(fn, *a): p for p, a in todo.items()}
            for k, f in enumerate(as_completed(fut), 1):
                write_json(fut[f], f.result())
                print(f'{label}: {os.path.basename(fut[f])} ({k}/{len(todo)}, {(time.time() - t0) / 60:.1f} min)', flush=True)
    return {p: read_json(p) for p in tasks}


def code_and_inputs(inputs):
    return dict(code={m: rc.sha256(f) for m, f in dict(
        script=os.path.abspath(__file__), r1_common=rc.__file__, core=core.__file__, simulate=sim.__file__,
        calibrate=cal.__file__, half=hsim.__file__,
        residual_trend=os.path.join(rc.HERE, 'r1_residual_trend.py')).items()},
        inputs={k: rc.sha256(v) for k, v in inputs.items()}, numpy=np.__version__, fooof=core.FOOOF_VERSION)


def manifest(folder, inputs):
    """First start: write it. Restart: the code and inputs must be the same."""
    os.makedirs(folder, exist_ok=True)
    path, now = os.path.join(folder, 'manifest.json'), code_and_inputs(inputs)
    if os.path.exists(path):
        if read_json(path) != now:
            raise SystemExit('the code or the inputs changed since these parts were started: not resumed')
    else:
        write_json(path, now)
    return now


def check(args, inputs, pairs, out):
    rc.refuse_existing([out])
    folder = os.path.join(args.out_dir, 'parts_check')
    man = manifest(folder, inputs)
    stored = {r['subject']: r for r in rc.read_csv(inputs['rough_sigma'])}
    full, half = read_json(inputs['thresholds']), read_json(inputs['half_thresholds'])
    idx = [i for i, p in enumerate(pairs) if p['subject'] in CHECK_SUBJECTS]
    assert len(idx) == len(CHECK_SUBJECTS)
    P = lambda name: os.path.join(folder, name)
    cals = {P(f'cal_{pairs[i]["subject"]}.json'): (i, pairs[i], float(stored[pairs[i]['subject']]['real_noise_31_40Hz']), 'sd')
            for i in idx}
    cells = {P(f'null_{pairs[i]["subject"]}_n{n:03d}.json'): (i, pairs[i], n) for i in idx for n in [0] + half_sizes(pairs[i])}
    rc_, rn = parts_run(cals, calibrate, args.workers, 'check calibration'), parts_run(cells, null_cell, args.workers, 'check nulls')

    rep = []
    for (i, pair, *_), r in zip(cals.values(), rc_.values()):
        q = stored[pair['subject']]
        ok = all(abs(float(r[k]) - float(q[k])) <= TOL for k in
                 ('rough_sigma', 'sim_median_at_sigma', 'floor', 'extended', 'ceiling', 'n_points'))
        rep.append(dict(subject=pair['subject'], what='sigma_i', value=r['rough_sigma'], stored=float(q['rough_sigma']), ok=ok))
    old_null = {0: {}, 1: {}}
    for r in rc.read_csv(inputs['sim_null']):
        old_null[0].setdefault((r['subject'], 0), []).append(float(r['max_beta_pw']))
    for r in rc.read_csv(inputs['sim_null_half']):
        old_null[1].setdefault((r['subject'], int(r['n_epochs'])), []).append(float(r['max_beta_pw']))
    for (i, pair, n), rows in zip(cells.values(), rn.values()):
        s = pair['subject']
        t_old = full['thresholds'][s] if n == 0 else half['thresholds'][s][str(n)]
        t_new = percentiles(rows)
        d_null = np.max(np.abs(np.array([r['max_beta_pw'] for r in rows]) - np.array(old_null[int(n > 0)][(s, n)])))
        ok = bool(d_null <= TOL and all(abs(t_new[k] - t_old[k]) <= TOL for k in t_new))
        rep.append(dict(subject=s, what='full' if n == 0 else f'half {n}', value=t_new['p95'], stored=t_old['p95'],
                        max_abs_dev_null=float(d_null), ok=ok))
    passed = all(r['ok'] for r in rep)
    write_json(out, dict(rule='decision log §11ag, §11ag-3', passed=passed, tolerance=TOL, results=rep,
                         n_simulations=sum(r['n_points'] for r in rc_.values()) * cal.N_REPS + len(cells) * N_REPS, manifest=man))
    for r in rep:
        print(r)
    print('check passed:', passed)
    if not passed:
        raise SystemExit('reproduction check failed: stop and report')


def run(args, inputs, pairs, chk):
    if not os.path.exists(chk):
        raise SystemExit('mode check has not been run')
    c = read_json(chk)
    if not (c['passed'] and c['manifest'] == code_and_inputs(inputs)):
        raise SystemExit('no passed check with this code and these inputs')
    outs = {k: os.path.join(args.out_dir, k) for k in
            ('rough_sigma_detrended.csv', 'rough_sigma_detrended_points.csv', 'sim_null_detrended.csv',
             'sim_null_half_detrended.csv', 'thresholds_detrended.json')}
    rc.refuse_existing(outs.values())
    folder = os.path.join(args.out_dir, 'parts')
    man = manifest(folder, inputs)
    P = lambda name: os.path.join(folder, name)
    target = {r['subject']: float(r['detrended_sd']) for r in rc.read_csv(inputs['stage1_values'])}
    assert set(target) == {p['subject'] for p in pairs} and len(pairs) == 39

    cals = {P(f'cal_{p["subject"]}.json'): (i, p, target[p['subject']], 'detrended_sd') for i, p in enumerate(pairs)}
    sig = list(parts_run(cals, calibrate, args.workers, 'recalibration').values())
    if any(s['ceiling'] for s in sig):
        raise SystemExit(f"unresolved at sigma = 1.00: {[s['subject'] for s in sig if s['ceiling']]}: stop (§11ag)")
    new = [dict(p, rough_sigma=s['rough_sigma']) for p, s in zip(pairs, sig)]
    assert all(p['subject'] == s['subject'] for p, s in zip(pairs, sig))
    full = {P(f'null_{p["subject"]}_n000.json'): (i, p, 0) for i, p in enumerate(new)}
    half = {P(f'null_{p["subject"]}_n{n:03d}.json'): (i, p, n) for i, p in enumerate(new) for n in half_sizes(p)}
    assert len(half) == 47
    rf = parts_run(full, null_cell, args.workers, 'full-length nulls')
    rh = parts_run(half, null_cell, args.workers, 'half-length nulls')
    for tasks, parts in ((full, rf), (half, rh)):            # every part belongs to its participant and its sigma*
        for (i, p, n), rows in zip(tasks.values(), parts.values()):
            assert len(rows) == N_REPS and all(r['subject'] == p['subject'] and r['rough_sigma'] == p['rough_sigma'] for r in rows)

    thr_h = {}
    for (i, p, n), rows in zip(half.values(), rh.values()):
        thr_h.setdefault(p['subject'], {})[str(n)] = percentiles(rows)
    allf, allh = [r for x in rf.values() for r in x], [r for x in rh.values() for r in x]
    rc.write_csv(outs['rough_sigma_detrended.csv'], [
        dict(subject=s['subject'], detrended_sd=s['target'], sigma_original=p['rough_sigma'], sigma_detrended=s['rough_sigma'],
             floor=s['floor'], extended=s['extended'], ceiling=s['ceiling'], sim_median_at_sigma=s['sim_median_at_sigma'],
             sim_median_at_zero=dict(map(tuple, s['points']))[0.0], n_points=s['n_points']) for p, s in zip(pairs, sig)])
    rc.write_csv(outs['rough_sigma_detrended_points.csv'],
                 [dict(subject=s['subject'], sigma=x, sim_median=y, detrended_sd=s['target']) for s in sig for x, y in s['points']])
    rc.write_csv(outs['sim_null_detrended.csv'], allf)
    rc.write_csv(outs['sim_null_half_detrended.csv'], allh)
    write_json(outs['thresholds_detrended.json'], dict(
        rule='decision log §11ag Stage 2 (post-hoc, lenient bound)', full={p['subject']: percentiles(rows) for (i, p, n), rows in
                                                                         zip(full.values(), rf.values())},
        half=thr_h, primary='p95', percentile_method='linear', n_reps=N_REPS,
        seeds=dict(calibration=cal.SEED, full=sim.SEED, half=hsim.SEED),
        fit_failed=dict(full=sum(r['fit_failed'] for r in allf), half=sum(r['fit_failed'] for r in allh)),
        n_simulations=sum(s['n_points'] for s in sig) * cal.N_REPS + len(allf) + len(allh), manifest=man))
    print('run complete')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--mode', required=True, choices=('check', 'run'))
    for a in ('--stage4', '--stage1', '--out-dir'):
        ap.add_argument(a, required=True)
    ap.add_argument('--workers', type=int, default=os.cpu_count())
    args = ap.parse_args()
    S = lambda *x: os.path.join(args.stage4, *x)
    inputs = dict(extraction=S('stage4_extraction_fixedonly.csv'), rough_sigma=S('rough_sigma_per_subject.csv'),
                  thresholds=S('sim_rough', 'thresholds_per_subject.json'),
                  half_thresholds=S('sim_rough', 'thresholds_per_subject_half.json'),
                  sim_null=S('sim_rough', 'sim_null.csv'), sim_null_half=S('sim_rough', 'sim_null_half.csv'),
                  stage1_values=os.path.join(args.stage1, 'r1_residual_trend_values.csv'))
    pairs = sim.read_pairs(inputs['extraction'], inputs['rough_sigma'])
    chk = os.path.join(args.out_dir, 'r1_detrended_check.json')
    (check(args, inputs, pairs, chk) if args.mode == 'check' else run(args, inputs, pairs, chk))


if __name__ == '__main__':
    main()
