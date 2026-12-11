r"""Review round 1: sex counts and age of the 39 analysed participants, from participants.tsv (decision log §11an; descriptive).

    python r1_participants_demographics.py --bids-root <bidsRoot> --out-root <outRoot> --out-dir <outRoot>/review1/demographics

The 39 are the subjects of the Stage-4 classification (peaks_primary.csv). Reads participants.tsv and participants.json
of ds004621 (read-only), checks the dataset version, and writes the counts, mean, SD (n - 1), minimum and maximum of age,
for the 39 and for all 42. Never overwrites.
"""
import argparse
import csv
import json
import os
import statistics

import r1_common as rc


def summary(rows):
    age = [int(r['age']) for r in rows]
    sex = {}
    for r in rows:
        sex[r['sex'].strip().upper()] = sex.get(r['sex'].strip().upper(), 0) + 1
    return dict(n=len(rows), sex=dict(sorted(sex.items())), age_mean=statistics.mean(age), age_sd=statistics.stdev(age),
                age_min=min(age), age_max=max(age), age_median=statistics.median(age))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for a in ('--bids-root', '--out-root', '--out-dir'):
        ap.add_argument(a, required=True)
    a = ap.parse_args()
    inputs = dict(participants=os.path.join(a.bids_root, 'participants.tsv'), sidecar=os.path.join(a.bids_root, 'participants.json'),
                  description=os.path.join(a.bids_root, 'dataset_description.json'),
                  classes=os.path.join(a.out_root, 'stage4', 'peak_detection', 'peaks_primary.csv'))
    out = os.path.join(a.out_dir, 'r1_participants_demographics.json')
    rc.refuse_existing([out])
    with open(inputs['description'], encoding='utf-8') as fh:
        desc = json.load(fh)
    assert desc['DatasetDOI'].endswith('ds004621.v1.0.3'), desc['DatasetDOI']
    with open(inputs['sidecar'], encoding='utf-8') as fh:
        levels = json.load(fh)['sex']['Levels']
    with open(inputs['participants'], newline='', encoding='utf-8') as fh:
        rows = list(csv.DictReader(fh, delimiter='\t'))
    assert len(rows) == 42 and len({r['participant_id'] for r in rows}) == 42
    assert all(r['sex'].strip().lower() in levels and r['age'].strip().isdigit() for r in rows)
    used = [r['subject'] for r in rc.read_csv(inputs['classes'])]
    assert len(used) == 39
    sel = [r for r in rows if r['participant_id'] in used]
    assert len(sel) == 39
    res = dict(rule='decision log §11an (descriptive)', dataset_doi=desc['DatasetDOI'], sex_levels=levels, analysed=summary(sel),
               all_42=summary(rows), excluded=sorted(set(r['participant_id'] for r in rows) - set(used)),
               provenance=rc.provenance(__file__, inputs))
    os.makedirs(a.out_dir, exist_ok=True)
    with open(out, 'w', encoding='utf-8') as fh:
        json.dump(res, fh, indent=2, ensure_ascii=False)
    print(json.dumps({k: res[k] for k in ('analysed', 'all_42', 'excluded')}, indent=1))


if __name__ == '__main__':
    main()
