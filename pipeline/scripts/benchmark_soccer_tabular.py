"""Exploratory soccer model-family comparison on identical chronological fixtures."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.base import clone

from models.features import FEATURE_NAMES, build_feature_frame
from models.research_experiments import candidates, package_versions
from models.roundup_evaluation import normalized_probabilities, paired_scores
from models.training_resources import training_threads
from models.validation import chronological_split, forward_folds, probability_metrics


def run(bundle: Path, output: Path) -> dict:
    metadata = json.loads((bundle / 'metrics_v2.1.0.json').read_text())
    dataset = bundle / 'dataset.parquet'
    if hashlib.sha256(dataset.read_bytes()).hexdigest() != metadata['dataset_sha256']:
        raise ValueError('Candidate dataset checksum mismatch')
    output.mkdir(parents=True, exist_ok=False)
    X, games = build_feature_frame(pd.read_parquet(dataset))
    classes = ['away_win', 'draw', 'home_win']
    y = pd.Categorical(games.result, categories=classes).codes
    if (y < 0).any():
        raise ValueError('Only completed three-way football results may be scored')
    split = chronological_split(games.date)
    development = np.concatenate([split[k] for k in ('train', 'tune', 'calibration')])
    folds = [(development[train], development[test])
             for train, test in forward_folds(games.iloc[development].date.reset_index(drop=True))]
    folds.append((development, split['test']))
    history_columns = FEATURE_NAMES[FEATURE_NAMES.index('home_elo'):FEATURE_NAMES.index('odds_missing')]
    report = {'status': 'exploratory_historical_comparison', 'production_changed': False,
              'dataset_sha256': metadata['dataset_sha256'], 'versions': package_versions(), 'classes': classes,
              'seed': 42, 'trees': 100, 'games': len(games), 'folds': [],
              'calibration': 'raw candidate probabilities; no recalibration fitted to evaluation outcomes',
              'limitations': ['These historical outcomes have already been examined; results are exploratory, not a fresh adoption test.',
                             'Historical odds without independently verified observation times are an explicitly separate sensitivity arm.',
                             'The odds arm compares all models, with and without odds, on identical complete-case training and evaluation fixtures.',
                             'History features exclude same-day results using the inherited availability assumption, not a verified timing contract.',
                             'Per-league and timestamp-verified validation remain necessary before model adoption.']}
    learners = candidates(42, 100)
    if set(learners) != {'logistic', 'lightgbm', 'xgboost'}:
        raise RuntimeError('All requested model families must be installed')
    predictions = []
    for number, (train, test) in enumerate(folds):
        name = 'historical_holdout' if number == len(folds) - 1 else f'walk_forward_{number + 1}'
        arms = {'history_only': (train, test, {'history': history_columns}),
                'archive_odds_sensitivity': (train[X.iloc[train].odds_missing.eq(0).to_numpy()],
                    test[X.iloc[test].odds_missing.eq(0).to_numpy()],
                    {'history': history_columns, 'with_odds': FEATURE_NAMES})}
        result = {'name': name, 'train_end': games.iloc[train].date.max().isoformat(),
                  'test_start': games.iloc[test].date.min().isoformat(), 'test_end': games.iloc[test].date.max().isoformat(), 'arms': {}}
        for arm, (fit, evaluate, feature_groups) in arms.items():
            if min(len(fit), len(evaluate)) < 30 or len(np.unique(y[fit])) != 3:
                result['arms'][arm] = {'status': 'insufficient_partition_coverage', 'train_games': len(fit), 'test_games': len(evaluate)}
                continue
            vectors = {}
            with training_threads(2):
                for group, columns in feature_groups.items():
                    for model_name, prototype in learners.items():
                        key = group + '/' + model_name
                        print(f'{name}: {arm}/{key} train={len(fit)}, test={len(evaluate)}', flush=True)
                        estimator = clone(prototype).fit(X.iloc[fit][columns], y[fit])
                        vectors[key] = normalized_probabilities(estimator.predict_proba(X.iloc[evaluate][columns]))
            if arm == 'archive_odds_sensitivity':
                vectors['devigged_archive_odds'] = X.iloc[evaluate][['fair_away_prob', 'fair_draw_prob', 'fair_home_prob']].to_numpy()
            result['arms'][arm] = {'train_games': len(fit), 'test_games': len(evaluate),
                'metrics': {key: probability_metrics(y[evaluate], value, classes) for key, value in vectors.items()},
                'paired_vs_history_logistic': {key: paired_scores(y[evaluate], value, vectors['history/logistic'],
                    games.iloc[evaluate].date.dt.strftime('%Y-%m-%d').to_numpy()) for key, value in vectors.items() if key != 'history/logistic'}}
            for pos, idx in enumerate(evaluate):
                row = games.iloc[idx]
                predictions.append({'fold': name, 'arm': arm, 'date': row.date.isoformat(),
                    'home': row.home_team, 'away': row.away_team, 'actual': row.result,
                    'probabilities': {key: value[pos].tolist() for key, value in vectors.items()}})
        report['folds'].append(result)
        (output / 'report.json').write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')
    (output / 'predictions.json').write_text(json.dumps(predictions, indent=2, allow_nan=False), encoding='utf-8')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    run(args.bundle, args.output)
