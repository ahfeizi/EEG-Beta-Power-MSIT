r"""Review round 1: could processing have produced the smooth 31-40 Hz component? (decision log §11al; post-hoc, descriptive)

    python r1_component_provenance.py --out-root <outRoot> --eeg-root <eegOutRoot>
        --filter-response <out-dir>/r1_filter_response.csv --out-dir <outRoot>/review1/component_provenance

Check Q: eight QC metrics, the 13 reclassified participants against the other 26. Check F: reads the response written by
r1_filter_response.m. Check S: the 31-40 Hz residual at four processing stages rebuilt from the stored Stage 3 bundles
(A online reference FCz; B average reference; C components removed except muscle; D all non-brain components removed), on the
epochs of the pipeline export and the non-interpolated ROI channels; E is the pipeline export itself.
Welch and fits are the frozen Stage-4 code. Stops, writing nothing, unless E reproduces noise_31_40Hz and the §11ah slope in
all 39, the epochs are located exactly, and the refitted peaks of the 13 equal the stored ones. Never overwrites.
"""
import argparse
import glob
import json
import os
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from scipy.io import loadmat
from scipy.stats import spearmanr

import r1_common as rc
from r1_class_roughness import exact_p, holm
from r1_residual_trend import decompose, fit

core = rc.core
TOL = 1e-9
TOL_UV = 1e-3                                              # single-precision export against the rebuilt data
STAGES = ('A_online_ref', 'B_average_ref', 'C_ica_muscle_kept', 'D_ica_all_nonbrain', 'E_pipeline')
METRICS = ('rejected_epoch_fraction', 'n_interpolated', 'n_interpolated_roi', 'asr_modified_fraction', 'n_components_removed',
           'n_muscle_components', 'n_channel_noise_components', 'line50_excess_db')
N_NEG_MIN, RATIO_MIN, STEP_MIN, GAIN_MAX = 12, 0.5, 0.25, 0.01   # §11al conventions


def describe(runs, fs, who):
    f, psd = core.welch_runs(runs, fs)
    ap = fit(f, psd, who)
    d = decompose(ap)
    out = dict(sd=d['sd'], slope=d['slope'], T=d['T'], detrended_sd=d['detrended_sd'], exponent_fit=float(ap['params'][1]))
    for tag, lo, hi in (('local_exp_31_40', 31, 40), ('local_exp_40_47', 40, 47)):
        m = (f >= lo) & (f <= hi)
        out[tag] = -float(np.polyfit(np.log10(f[m]), np.log10(psd[m]), 1)[0])
    m = (f >= 2) & (f <= 47)
    return out, dict(zip((f'{v:.1f}' for v in f[m]), np.log10(psd[m]).tolist()))


def locate(rec, blocks, ref, y, L):
    """Sample ranges of the exported runs: the first later epoch of the same block whose channel differences agree."""
    spans, last = [], {}
    for x, n, b in zip(rec['runs'], rec['run_len_epochs'], blocks['run_block']):
        start, end = blocks['edges'][b - 1]
        d = x[ref[1:]] - x[ref[:1]]                        # differences cancel the final re-reference
        for j in range(last.get(b, 0), (end - start + 1) // L - n + 1):
            a = start + j * L
            if np.abs(y[1:, a:a + L] - y[:1, a:a + L] - d[:, :L]).max() < TOL_UV:
                break
        else:
            raise RuntimeError(f"{rec['subject']}: run not located")
        assert np.abs(y[1:, a:a + n * L] - y[:1, a:a + n * L] - d).max() < TOL_UV, rec['subject']
        spans.append((a, a + n * L))
        last[b] = j + n
    return spans


def one(args):
    s, bundle, roi = args
    rec = core.load_roi(roi)
    fs, L = rec['fs'], int(round(core.EPOCH_S * rec['fs']))
    P = loadmat(bundle, squeeze_me=True, struct_as_record=False, variable_names=['P2'])['P2']
    assert str(P.subject) == s
    E = P.rest
    assert E.srate == fs
    lab = [str(c.labels) for c in E.chanlocs]
    removed = [str(c) for c in np.atleast_1d(P.removedChannels)] if np.size(P.removedChannels) else []
    good = [c for c in core.ROI if c not in removed]
    assert all(c in lab for c in good) and len(good) >= 2
    ic, ir = [lab.index(c) for c in good], [core.ROI.index(c) for c in good]
    X = np.asarray(E.data, dtype=np.float64)
    assert np.abs(X.mean(axis=0)).max() < 1e-3, f'{s}: stored data are not average-referenced'
    W = np.asarray(E.icaweights, float) @ np.asarray(E.icasphere, float)
    winv = np.asarray(E.icawinv, float)
    assert np.array_equal(np.ravel(E.icachansind), np.arange(1, len(lab) + 1))

    def without(rej):
        k = np.atleast_1d(rej).astype(int) - 1 if np.size(rej) else np.array([], int)
        return X[ic] - winv[np.ix_(ic, k)] @ (W[k] @ X)

    data = dict(A_online_ref=X[ic] - X[lab.index('FCz')], B_average_ref=X[ic],
                C_ica_muscle_kept=without(P.lists.emg_withoutOther), D_ica_all_nonbrain=without(P.lists.beta_withoutOther))
    ev = [(str(e.type), float(e.latency)) for e in np.atleast_1d(E.event)]
    b0 = sorted(v for t, v in ev if t.startswith('rest_b') and t.endswith('_start'))
    b1 = sorted(v for t, v in ev if t.startswith('rest_b') and t.endswith('_end'))
    run_block = [int(v) for v in np.ravel(loadmat(roi, variable_names=['runBlock'])['runBlock'])]
    blocks = dict(edges=[(int(a) - 1, int(b) - 1) for a, b in zip(b0, b1)], run_block=run_block)
    spans = locate(rec, blocks, ir, data['D_ica_all_nonbrain'], L)
    rows, spec = [], []
    for st in STAGES:
        runs = rec['runs'] if st == 'E_pipeline' else [data[st][:, a:b] for a, b in spans]
        d, p = describe(runs, fs, s)
        rows.append(dict(subject=s, stage=st, n_roi_channels=7 if st == 'E_pipeline' else len(good), **d))
        spec.append(dict(subject=s, stage=st, **p))
    return s, [c for c in core.ROI if c in removed], rows, spec


def refit(s, roi, stored):
    """Full fit as in the pipeline; returns the plotted curves. The peaks must equal the stored ones."""
    rec = core.load_roi(roi)
    f, psd = core.welch_runs(rec['runs'], rec['fs'])
    fm = core._fooof()
    fm.fit(f, psd, list(core.FIT_RANGE))
    bp = core.beta_peaks(np.reshape(fm.peak_params_, (-1, 3)))
    assert bp.shape == stored.shape and np.abs(bp - stored).max() < 1e-6, f'{s}: stored peaks not reproduced'
    ap = core.gen_aperiodic(fm.freqs, fm.aperiodic_params_, core.APERIODIC_MODE)
    return [dict(subject=s, freq_hz=float(a), log10_power=float(b), aperiodic_fit=float(c), full_model=float(d))
            for a, b, c, d in zip(fm.freqs, fm.power_spectrum, ap, fm.fooofed_spectrum_)]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for a in ('--out-root', '--eeg-root', '--filter-response', '--out-dir'):
        ap.add_argument(a, required=True)
    ap.add_argument('--workers', type=int, default=3)
    a = ap.parse_args()
    R = lambda *x: os.path.join(a.out_root, *x)
    inputs = dict(primary=R('stage4', 'peak_detection', 'peaks_primary.csv'), all_peaks=R('stage4', 'peak_detection', 'peaks_all_in_range.csv'),
                  detrended=R('review1', 'detrended_thresholds', 'report', 'r1_detrended_report_subjects.csv'),
                  extraction=R('stage4', 'stage4_extraction_fixedonly.csv'), trend=R('review1', 'residual_trend', 'r1_residual_trend_values.csv'),
                  qc=R('stage3', 'stage3_p2_qc_summary39.csv'), line=R('stage3', 'd5_0_v2', 'line_noise_by_recording.csv'),
                  filter_response=a.filter_response)
    outs = {k: os.path.join(a.out_dir, f'r1_component_provenance{v}') for k, v in
            dict(qc='_qc_values.csv', stats='_qc_stats.csv', stages='_stages.csv', spectra='_spectra.csv', curves='_figure_curves.csv',
                 json='.json').items()}
    rc.refuse_existing(outs.values())

    prim = {r['subject']: r for r in rc.read_csv(inputs['primary'])}
    det = {r['subject']: r for r in rc.read_csv(inputs['detrended'])}
    subs = sorted(prim)
    changed = [s for s in subs if prim[s]['class_p95'] == 'no_peak' and det[s]['class_p95_detrended'] == 'peak']
    assert len(subs) == 39 and len(changed) == 13
    roi = {s: os.path.join(a.eeg_root, 'stage4', 'roi', f'{s}_rest_roi.mat') for s in subs}
    bundle = {s: os.path.join(a.eeg_root, 'stage3_part2', f'{s}_s3p2.mat') for s in subs}

    # ---- check S
    interp_roi, stages, spectra = {}, [], []
    with ProcessPoolExecutor(a.workers) as ex:
        for s, miss, rows, spec in ex.map(one, [(s, bundle[s], roi[s]) for s in subs]):
            interp_roi[s] = miss
            stages += rows
            spectra += spec
            print(s, miss, *(f"{r['stage'][0]} {r['slope']:+.4f}/{r['sd']:.3f}" for r in rows), flush=True)
    ext = {r['subject']: r for r in rc.read_csv(inputs['extraction'])}
    trend = {r['subject']: r for r in rc.read_csv(inputs['trend'])}
    at = {(r['subject'], r['stage']): r for r in stages}
    dev = max(max(abs(at[s, 'E_pipeline']['sd'] - float(ext[s]['noise_31_40Hz'])),
                  abs(at[s, 'E_pipeline']['slope'] - float(trend[s]['slope_per_hz']))) for s in subs)
    if dev > TOL:
        raise SystemExit(f'stored values not reproduced (largest deviation {dev:.3g}): stop, nothing written')

    def stage_summary(group):
        out = {}
        for st in STAGES:
            g = [at[s, st] for s in group]
            out[st] = dict(n=len(g), n_negative_slope=sum(x['slope'] < 0 for x in g), **{
                f'{k}_{q}': float(v) for k in ('slope', 'sd', 'T', 'exponent_fit', 'local_exp_31_40', 'local_exp_40_47')
                for q, v in zip(('q1', 'median', 'q3'), np.percentile([x[k] for x in g], [25, 50, 75]))})
            ratio = [at[s, st]['sd'] / at[s, 'E_pipeline']['sd'] for s in group]
            out[st]['median_sd_ratio_to_E'] = float(np.median(ratio))
        return out
    groups = {'reclassified': changed, 'peak_at_both': [s for s in subs if prim[s]['class_p95'] == 'peak'],
              'other_26': [s for s in subs if s not in changed]}
    S = {g: stage_summary(v) for g, v in groups.items()}
    r13 = S['reclassified']
    fall = {st: -r13[st]['slope_median'] for st in STAGES}
    steps = {f'{p[0]}->{q[0]}': (fall[q] - fall[p]) / fall['E_pipeline'] for p, q in zip(STAGES, STAGES[1:])}
    s1 = r13['A_online_ref']['n_negative_slope'] >= N_NEG_MIN and r13['A_online_ref']['median_sd_ratio_to_E'] >= RATIO_MIN

    # ---- check Q
    qc = {r['subject']: r for r in rc.read_csv(inputs['qc'])}
    line = {r['subject']: float(r['excess_db_median_kept']) for r in rc.read_csv(inputs['line']) if r['task'] == 'rest' and float(r['f0']) == 50}
    man = {}
    for p in glob.glob(os.path.join(a.eeg_root, 'stage4', 'roi', 'manifest_roi_*.tsv')):
        with open(p, encoding='utf-8') as fh:
            h, *body = [l.rstrip('\r\n').split('\t') for l in fh if l.strip()]
        for r in body:
            assert r[0] not in man, f'{r[0]}: in two manifests'
            man[r[0]] = dict(zip(h, r))
    vals = []
    for s in subs:
        q, n_int = qc[s], int(qc[s]['n_interpolated_channels'])
        named = [c for c in q['interpolated_channels'].split(';') if c]
        assert len(named) == n_int and sorted(c for c in named if c in core.ROI) == sorted(interp_roi[s])
        e = loadmat(roi[s], variable_names=['nRejected', 'nPseudoTotal', 'nOutside', 'fracKept'])   # no manifest for every file
        n_rej, n_tot, n_out = (int(e[k].item()) for k in ('nRejected', 'nPseudoTotal', 'nOutside'))
        rej = n_rej / (n_tot - n_out)
        assert abs(rej - (1 - float(e['fracKept'].item()))) < 1e-9
        if s in man:
            assert [int(man[s][k]) for k in ('n_rejected', 'n_pseudoepochs_total', 'n_outside')] == [n_rej, n_tot, n_out]
        vals.append(dict(subject=s, reclassified=int(s in changed), class_primary=prim[s]['class_p95'], fall_per_hz=-at[s, 'E_pipeline']['slope'],
                         rejected_epoch_fraction=rej, n_interpolated=n_int, n_interpolated_roi=len(interp_roi[s]),
                         asr_modified_fraction=float(q['asr_modified_fraction']), n_components_removed=int(q['n_removed_primary']),
                         n_muscle_components=int(q['p08_muscle']), n_channel_noise_components=int(q['p08_channel_noise']), line50_excess_db=line[s],
                         interpolated_roi_channels=';'.join(interp_roi[s])))
    stats = []
    y = np.array([v['fall_per_hz'] for v in vals])
    is13 = np.array([v['reclassified'] for v in vals], bool)
    for k in METRICS:
        x = np.array([v[k] for v in vals], float)
        q1, med, q3 = np.percentile(x, [25, 50, 75])
        fence = q3 + 1.5 * (q3 - q1)
        out = [v['subject'] for v in vals if v[k] > fence]
        g, h = x[is13], x[~is13]
        r = float(np.mean(np.sign(g[:, None] - h[None, :])))
        rho = spearmanr(x, y)
        stats.append(dict(metric=k, median_13=float(np.median(g)), min_13=float(g.min()), max_13=float(g.max()), median_26=float(np.median(h)),
                          min_26=float(h.min()), max_26=float(h.max()), upper_fence_39=float(fence),
                          outliers_13=';'.join(s for s in out if s in changed), outliers_26=';'.join(s for s in out if s not in changed),
                          r_rb=r, p_exact=float(exact_p(g, h)), rho_with_fall=float(rho.statistic), p_rho=float(rho.pvalue)))
    for src, dst in (('p_exact', 'p_holm'), ('p_rho', 'p_rho_holm')):
        for row, ph in zip(stats, holm([r[src] for r in stats])):
            row[dst] = float(ph)
    q1_reading = not any(r['outliers_13'] for r in stats) and min(min(r['p_holm'], r['p_rho_holm']) for r in stats) >= 0.05

    # ---- check F
    resp = [(float(r['freq_hz']), float(r['log10_power_gain'])) for r in rc.read_csv(inputs['filter_response'])]
    gain = max(abs(g) for f, g in resp if 31 <= f <= 40)

    # ---- figure export: the 13, with the rule that picks four
    stored = {}
    for r in rc.read_csv(inputs['all_peaks']):
        stored.setdefault(r['subject'], []).append([float(r[k]) for k in ('cf', 'pw', 'bw')])
    curves = [row for s in changed for row in refit(s, roi[s], np.array(stored[s]))]
    margin = {s: min(float(det[s]['thr_p95_original']) - stored[s][0][1], stored[s][0][1] - float(det[s]['thr_p95_detrended'])) for s in changed}
    chosen = sorted(changed, key=lambda s: -margin[s])[:4]

    os.makedirs(a.out_dir, exist_ok=True)
    rc.write_csv(outs['qc'], vals)
    rc.write_csv(outs['stats'], stats)
    rc.write_csv(outs['stages'], stages)
    rc.write_csv(outs['spectra'], spectra)
    rc.write_csv(outs['curves'], curves)
    readings = dict(Q='Q1' if q1_reading else 'Q2', F='F1' if gain < GAIN_MAX else 'F2', S='S1' if s1 else 'S2',
                    steps_contributing=[k for k, v in steps.items() if v > STEP_MIN])
    inputs.update({f'roi_{s}': roi[s] for s in subs})
    with open(outs['json'], 'w', encoding='utf-8') as fh:
        json.dump(dict(rule='decision log §11al (post-hoc, descriptive)', subjects_without_roi_manifest=[s for s in subs if s not in man], reclassified=changed, readings=readings, max_abs_dev=dev,
                       max_abs_log10_gain_31_40=gain, step_change_of_median_fall_relative_to_E=steps, stages=S, qc_stats=stats,
                       interpolated_roi={s: v for s, v in interp_roi.items() if v}, figure_margin=margin, figure_subjects=chosen,
                       provenance=rc.provenance(__file__, inputs)), fh, indent=2, ensure_ascii=False)
    print('deviation', dev, '| readings', readings, '| gain', gain)
    for g, d in S.items():
        for st, x in d.items():
            print(g, st, {k: round(v, 4) for k, v in x.items() if k.endswith(('median', 'slope', '_E')) or k == 'n'})
    print('steps', steps)
    for r in stats:
        print(json.dumps(r))
    print('interpolated ROI', {s: v for s, v in interp_roi.items() if v}, '| margins', margin, '| chosen', chosen)


if __name__ == '__main__':
    main()
