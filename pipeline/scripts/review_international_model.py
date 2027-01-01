"""Independent frozen-artifact replay and day-block uncertainty for UNL research."""
import argparse
import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from models.international_research import build_features, research_splits
from models.training_resources import training_threads
from models.validation import probability_metrics


def review(run: Path, output: Path) -> dict:
    metrics = json.loads((run/'metrics.json').read_text(encoding='utf-8'))
    for filename, expected in metrics['artifact_hashes'].items():
        if hashlib.sha256((run/filename).read_bytes()).hexdigest() != expected:
            raise ValueError('Research artifact checksum mismatch')
    X, fixtures = build_features(pd.read_parquet(run/'dataset.parquet'))
    splits = research_splits(fixtures)
    test = splits['test']
    classes = metrics['classes']
    labels = fixtures.result.map({name:i for i,name in enumerate(classes)}).to_numpy()
    model = joblib.load(run/'model.pkl')
    with training_threads(2):
        p = model.predict_proba(X.iloc[test])
    frozen = pd.read_csv(run/'holdout_predictions.csv')
    np.testing.assert_allclose(p,frozen[classes].to_numpy(),rtol=0,atol=1e-12)
    if list(fixtures.iloc[test].home_team) != frozen.home_team.tolist() or list(fixtures.iloc[test].away_team) != frozen.away_team.tolist():
        raise ValueError('Holdout fixture replay mismatch')
    for name in ['train','tune','development','calibration']:
        if fixtures.iloc[splits[name]].date.max() >= fixtures.iloc[test].date.min():
            raise ValueError('Training/evaluation date leakage')
    recalculated = probability_metrics(labels[test],p,classes)
    for key in ['accuracy','log_loss','brier_score']:
        np.testing.assert_allclose(recalculated[key],metrics['test'][key],atol=1e-12)
    # Resample whole match days: fixtures sharing an international window are correlated.
    loss = -np.log(p[np.arange(len(test)),labels[test]])
    correct = p.argmax(axis=1) == labels[test]
    days = fixtures.iloc[test].fixture_day.reset_index(drop=True)
    groups = [np.flatnonzero(days.eq(day)) for day in days.unique()]
    rng = np.random.default_rng(42)
    bootstrap = []
    for _ in range(2000):
        indices = np.concatenate([groups[i] for i in rng.integers(0,len(groups),len(groups))])
        bootstrap.append([correct[indices].mean(),loss[indices].mean()])
    intervals = np.quantile(np.array(bootstrap),[.025,.975],axis=0)
    by_period = {}
    for year in sorted(fixtures.iloc[test].date.dt.year.unique()):
        local = np.flatnonzero(fixtures.iloc[test].date.dt.year.eq(year))
        by_period[str(year)] = probability_metrics(labels[test][local],p[local],classes)
    report = {'status':'verified_research_artifact','active':False,'model_directory':str(run),
        'artifact_checksums_verified':True,'probability_replay_verified':True,'same_fixtures_verified':True,
        'chronological_periods_verified':True,'test':{k:recalculated[k] for k in ['samples','accuracy','log_loss','brier_score']},
        'holdout_by_year':{year:{k:m[k] for k in ['samples','accuracy','log_loss','brier_score']} for year,m in by_period.items()},
        'day_block_bootstrap_95pct':{'distinct_match_days':len(groups),'accuracy':intervals[:,0].tolist(),'log_loss':intervals[:,1].tolist()},
        'outcome_recall':{name:{'samples':int((labels[test]==i).sum()),'recall':float(correct[labels[test]==i].mean())} for i,name in enumerate(classes)},
        'baselines':{name:{k:metrics[name][k] for k in ['accuracy','log_loss','brier_score']} for name in ['test_nations_prior','test_elo']},
        'roi_verified':False,'note':'Retrospective group-phase research; no profitability or live promotion claim'}
    with output.open('x',encoding='utf-8') as stream:
        json.dump(report,stream,indent=2,allow_nan=False)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    print(json.dumps(review(args.run_dir,args.output),indent=2))
