"""Rebuild expanded history and independently replay its diagnostic evidence."""
import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from models.expanded_international import FORFEITS, build_dataset, expanded_splits, key, sha
from models.international_research import build_features
from models.training_resources import training_threads
from models.validation import probability_metrics
from scripts.audit_nations_research import official_results, wilson


def audit(run: Path, official: Path, archive: Path, baseline: Path, articles: Path, output: Path) -> dict:
    metrics = json.loads((run/'metrics.json').read_text(encoding='utf-8'))
    for name, digest in metrics['artifact_hashes'].items():
        if sha(run/name) != digest:
            raise ValueError('Artifact checksum mismatch: '+name)
    rebuilt, coverage = build_dataset(official, archive, baseline)
    X, fixtures = build_features(rebuilt)
    saved = pd.read_parquet(run/'dataset.parquet')
    pd.testing.assert_frame_equal(fixtures, saved)
    if coverage != metrics['coverage']:
        raise ValueError('Rebuilt coverage changed')
    if any(key(r.date, r.home_team, r.away_team) in FORFEITS for r in saved.itertuples()):
        raise ValueError('Administrative forfeit remains')
    splits = expanded_splits(fixtures)
    idx = splits['test']
    for name in ['development', 'calibration']:
        if set(splits[name]) & set(idx):
            raise ValueError('Evaluation labels overlap fitting')
    labels = {name:i for i,name in enumerate(metrics['classes'])}
    truth = fixtures.iloc[idx].result.map(labels).to_numpy()
    with training_threads(2):
        probabilities = joblib.load(run/'model.pkl').predict_proba(X.iloc[idx])
    frozen = pd.read_csv(run/'diagnostic_predictions.csv')
    pd.testing.assert_frame_equal(
        fixtures.iloc[idx][['home_team','away_team','home_score','away_score','result']].reset_index(drop=True),
        frozen[['home_team','away_team','home_score','away_score','result']], check_dtype=False)
    np.testing.assert_array_equal(fixtures.iloc[idx].date.to_numpy(), pd.to_datetime(frozen.date,utc=True).to_numpy())
    np.testing.assert_allclose(probabilities, frozen[metrics['classes']], rtol=0, atol=1e-12)
    scores = probability_metrics(truth, probabilities, metrics['classes'])
    if scores != metrics['test']:
        raise ValueError('Replayed metrics changed')
    # Changing the final day's outcomes must not change any feature on that day.
    changed = rebuilt.copy()
    last_day = changed.date.dt.normalize().max()
    changed.loc[changed.date.dt.normalize().eq(last_day), ['home_score','away_score']] = [9,0]
    changed.loc[changed.date.dt.normalize().eq(last_day), 'result'] = 'home_win'
    changed_X, changed_fixtures = build_features(changed)
    pd.testing.assert_frame_equal(X, changed_X)
    np.testing.assert_array_equal(fixtures.date.to_numpy(), changed_fixtures.date.to_numpy())
    article_scores = official_results(articles)
    missing, conflicts, matched = [], [], 0
    for row in fixtures.iloc[idx].itertuples():
        identity = key(row.date,row.home_team,row.away_team)
        if identity not in article_scores:
            missing.append(identity)
        elif article_scores[identity] != (row.home_score,row.away_score):
            conflicts.append(identity)
        else:
            matched += 1
    if missing or conflicts:
        raise ValueError(f'Official article discrepancies: {missing=}, {conflicts=}')
    correct = probabilities.argmax(axis=1)==truth
    selected = probabilities.max(axis=1)>=.7
    count, wins = len(truth), int(correct.sum())
    n, k = int(selected.sum()), int(correct[selected].sum())
    report = {'artifact_hashes_verified':True, 'source_dataset_rebuilt_and_equal':True,
        'saved_probabilities_and_metrics_replayed':True, 'evaluation_excluded_from_fitting':True,
        'last_day_outcome_perturbation_leaves_features_unchanged':True,
        'known_forfeits_absent':True, 'official_article_score_matches':matched,
        'official_missing':missing, 'official_conflicts':conflicts,
        'diagnostic':{'correct':wins,'total':count,'accuracy':wins/count,'wilson_95pct':wilson(wins,count)},
        'confidence_70pct_descriptive_only':{'correct':k,'total':n,'accuracy':k/n if n else None,
            'coverage':n/count,'wilson_95pct':wilson(k,n)},
        'draws_correct':int((correct & (truth==labels['draw'])).sum()),
        'draws_actual':int((truth==labels['draw']).sum()),
        'activation':'not_activated', 'reason':'Overall accuracy below 80%; selective diagnostic has too few matches and insufficient coverage; no fresh prospective proof.',
        'run_metrics_sha256':sha(run/'metrics.json'), 'articles_manifest_sha256':sha(articles/'manifest.json')}
    output.mkdir(parents=True,exist_ok=False)
    (output/'audit.json').write_text(json.dumps(report,indent=2,allow_nan=False),encoding='utf-8')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ['run','official','archive','baseline','articles','output']:
        parser.add_argument('--'+name,type=Path,required=True)
    args = parser.parse_args()
    print(json.dumps(audit(args.run,args.official,args.archive,args.baseline,args.articles,args.output),indent=2))
