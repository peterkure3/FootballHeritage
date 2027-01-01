"""NBA-only exploratory walk-forward baselines and a prospectively frozen adoption gate."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.base import clone

from models.research_experiments import candidates, package_versions
from models.roundup_evaluation import paired_scores, normalized_probabilities
from models.sport_data import load_games, attach_moneylines
from models.sport_features import HISTORY_FEATURES, build_features
from models.training_resources import training_threads
from models.validation import chronological_split, forward_folds, probability_metrics

CLASSES = ['away_win', 'home_win']


def run(output: Path, trees: int = 100) -> dict:
    output.mkdir(parents=True, exist_ok=False)
    now = datetime.now(timezone.utc)
    final_start = pd.Timestamp(now).normalize() + pd.Timedelta(days=1)
    protocol = {'version': 1, 'registered_at': now.isoformat(), 'sport': 'basketball_nba',
                'final_start': final_start.isoformat(),
                'final_end_exclusive': (final_start + pd.Timedelta(days=90)).isoformat(),
                'minimum_final_games': 500, 'minimum_final_days': 30,
                'minimum_relative_log_loss_gain': .01, 'maximum_brier_degradation': 0,
                'paired_day_bootstrap_upper_bound': 'strictly below zero for candidate minus reference log loss',
                'required_references': ['frozen_logistic', 'timestamped_devigged_market'],
                'forecast_cutoff_minutes': 60, 'maximum_forecast_time_skew_seconds': 120,
                'blend_weights': '0..1 in steps of .05, fitted only on earlier out-of-fold predictions',
                'candidate_selection': 'lowest pooled development walk-forward log loss; final block never used for selection',
                'player_feature_rule': 'identical complete-case fixtures with archived pre-cutoff ratings and minutes; no realized minutes',
                'calibration_rule': 'fit on earlier calibration forecasts only; parameters frozen before final evaluation',
                'activation': 'eligible_for_review only; this experiment never promotes a model'}
    policy_bytes = json.dumps(protocol, indent=2).encode()
    (output / 'adoption_protocol.json').write_bytes(policy_bytes)
    games = load_games('basketball')
    games = games[games.league.eq('basketball_nba')].reset_index(drop=True)
    games = attach_moneylines(games, 'basketball')
    games.to_parquet(output / 'dataset.parquet', index=False)
    X = build_features(games, 'basketball')
    y = np.array([CLASSES.index(value) for value in games.result])
    splits = chronological_split(games.date)
    development = np.concatenate([splits[k] for k in ('train', 'tune', 'calibration')])
    holdout = splits['test']
    available = pd.to_datetime(games.result_available_at, utc=True)
    development = development[(available.iloc[development] < games.iloc[holdout].date.min()).to_numpy()]
    report = {'created_at': now.isoformat(), 'scope': 'NBA-only; college games excluded before feature building',
              'status': 'exploratory_historical_comparison', 'production_changed': False,
              'protocol_sha256': hashlib.sha256(policy_bytes).hexdigest(),
              'dataset_sha256': hashlib.sha256((output / 'dataset.parquet').read_bytes()).hexdigest(),
              'games': len(games), 'versions': package_versions(), 'seed': 42, 'trees': trees,
              'features': HISTORY_FEATURES, 'calibration': 'none; raw probabilities assessed for reliability',
              'splits': {name: {'games': len(idx), 'first': games.iloc[idx].date.min().isoformat(),
                                 'last': games.iloc[idx].date.max().isoformat()}
                         for name, idx in splits.items()},
              'market_blend': {'status': 'insufficient_historical_timestamped_market_coverage',
                               'eligible_games': int(X.odds_missing.eq(0).sum())},
              'player_ablation': {'status': 'not_run_missing_historical_pregame_player_ratings_and_minutes'},
              'adoption': {'status': 'retain_reference', 'reason': 'Reserved future block has not occurred; historical evaluation was already exposed.'},
              'limitations': ['Historical result availability inherits conservative source assumptions; it is not independently verified.',
                             'Historical final holdout is exploratory and cannot be reused as a clean adoption test.',
                             'No market or player superiority claim is possible from missing timestamped coverage.'],
              'folds': [], 'historical_holdout': {}}
    prototypes = candidates(42, trees)
    if set(prototypes) != {'logistic', 'lightgbm', 'xgboost'}:
        raise RuntimeError('All three baseline packages must be installed; no silent substitution')
    predictions = []
    folds = [(development[train], development[test])
             for train, test in forward_folds(games.iloc[development].date.reset_index(drop=True))]
    folds.append((development, holdout))
    for number, (train, test) in enumerate(folds):
        train = train[(available.iloc[train] < games.iloc[test].date.min()).to_numpy()]
        name = 'historical_holdout' if number == len(folds) - 1 else f'walk_forward_{number + 1}'
        probabilities = {'elo': np.column_stack([1 - X.iloc[test].home_expected, X.iloc[test].home_expected])}
        with training_threads(2):
            for model_name, prototype in prototypes.items():
                print(f'{name}: {model_name}, train={len(train)}, test={len(test)}', flush=True)
                model = clone(prototype).fit(X.iloc[train][HISTORY_FEATURES], y[train])
                probabilities[model_name] = normalized_probabilities(model.predict_proba(X.iloc[test][HISTORY_FEATURES]))
        result = {'name': name, 'train_games': len(train), 'test_games': len(test),
                  'train_end': games.iloc[train].date.max().isoformat(),
                  'test_start': games.iloc[test].date.min().isoformat(), 'test_end': games.iloc[test].date.max().isoformat(),
                  'metrics': {key: probability_metrics(y[test], p, CLASSES) for key, p in probabilities.items()},
                  'paired_vs_logistic': {key: paired_scores(y[test], p, probabilities['logistic'],
                                                           games.iloc[test].date.dt.strftime('%Y-%m-%d').to_numpy())
                                         for key, p in probabilities.items() if key != 'logistic'}}
        if name == 'historical_holdout':
            report['historical_holdout'] = result
        else:
            report['folds'].append(result)
        for pos, idx in enumerate(test):
            game = games.iloc[idx]
            predictions.append({'fold': name, 'game_id': f'{game.date.isoformat()}:{game.home_key}:{game.away_key}',
                                'date': game.date.isoformat(), 'home_team': game.home_team, 'away_team': game.away_team,
                                'actual': game.result, 'probabilities': {key: p[pos].tolist() for key, p in probabilities.items()}})
        (output / 'report.json').write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')
    report['development_selection'] = min(prototypes, key=lambda key: sum(
        row['metrics'][key]['log_loss'] * row['test_games'] for row in report['folds']) / sum(row['test_games'] for row in report['folds']))
    report['frozen_reference_models'] = {}
    with training_threads(2):
        for name, prototype in prototypes.items():
            model = clone(prototype).fit(X[HISTORY_FEATURES], y)
            path = output / (name + '.pkl')
            joblib.dump(model, path)
            report['frozen_reference_models'][name] = {'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                'trained_at': datetime.now(timezone.utc).isoformat(), 'history_through': games.date.max().isoformat(),
                'features': HISTORY_FEATURES, 'classes': CLASSES, 'calibration': 'none', 'active': False}
    (output / 'report.json').write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')
    (output / 'predictions.json').write_text(json.dumps(predictions, indent=2, allow_nan=False), encoding='utf-8')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--trees', type=int, default=100)
    args = parser.parse_args()
    if args.trees < 1:
        parser.error('Trees must be positive')
    result = run(args.output, args.trees)
    print(json.dumps({'games': result['games'], 'development_selection': result['development_selection'], 'adoption': result['adoption']}))
