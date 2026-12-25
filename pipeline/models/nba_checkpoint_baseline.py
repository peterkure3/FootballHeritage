"""Extract quarter-end states and gate an exploratory live NBA tabular baseline."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.base import clone

from etl.audit_basketball_pbp import normalize, audit
from models.research_experiments import candidates
from models.training_resources import training_threads
from models.validation import chronological_split, probability_metrics

FEATURES = ['score_difference', 'points_total', 'seconds_remaining', 'recent_score_difference',
            'observed_foul_events', 'events_seen']


def checkpoint_rows(events: pd.DataFrame, schedule: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    mapped_events = normalize(events, {'game_id': 'game_id', 'event_id': 'id', 'sequence': 'game_play_number',
        'period': 'period_number', 'clock_seconds': 'start_quarter_seconds_remaining',
        'home_score': 'home_score', 'away_score': 'away_score'},
        ['game_id', 'event_id', 'sequence', 'period', 'clock_seconds', 'home_score', 'away_score'])
    mapped_schedule = normalize(schedule, {'game_id': 'game_id', 'date': 'date', 'completed': 'status_type_completed',
        'home_score': 'home_score', 'away_score': 'away_score'},
        ['game_id', 'date', 'completed', 'home_score', 'away_score'])
    structural = audit(mapped_events, mapped_schedule)
    if not structural['structural_checks_passed']:
        raise ValueError('PBP structural audit failed; do not sort or repair before evaluation')
    truth = mapped_schedule[mapped_schedule.completed].set_index('game_id')
    rows, missing = [], []
    for game_id, group in events.groupby('game_id', sort=False):
        key = str(game_id)
        for quarter in (1, 2, 3):
            terminal = group[group.period_number.eq(quarter) & group.start_quarter_seconds_remaining.eq(0)]
            if terminal.empty:
                missing.append({'game_id': key, 'checkpoint': quarter, 'reason': 'no_quarter_end_event'})
                continue
            end = terminal.game_play_number.max()
            prefix = group[group.game_play_number.le(end)]
            row, earlier = prefix.iloc[-1], prefix.iloc[max(0, len(prefix) - 11)]
            home, away = float(row.home_score), float(row.away_score)
            target = truth.loc[key]
            if target.home_score == target.away_score:
                raise ValueError('Completed NBA game cannot have a tied final score')
            rows.append({'game_id': key, 'date': pd.Timestamp(target.date).isoformat(),
                         'checkpoint': f'Q{quarter}_end', 'actual': int(target.home_score > target.away_score),
                         'last_event_id': str(row.id), 'last_sequence': int(end),
                         'event_wallclock': row.get('wallclock'), 'score_source': row.get('score_source'),
                         'score_difference': home - away, 'points_total': home + away,
                         'seconds_remaining': (4 - quarter) * 720,
                         'recent_score_difference': home - away - float(earlier.home_score) + float(earlier.away_score),
                         'observed_foul_events': int(prefix.type_text.fillna('').str.contains('foul', case=False).sum()),
                         'events_seen': len(prefix)})
    return pd.DataFrame(rows), {'structural': structural, 'missing_checkpoints': missing}


def run(capture: Path, output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=False)
    metadata = json.loads((capture / 'manifest.json').read_text())
    hashes = {}
    for name in ('events.parquet', 'schedule.parquet'):
        expected = next(row['sha256'] for row in metadata['captures'] if row['path'] == name)
        actual = hashlib.sha256((capture / name).read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError('PBP capture checksum mismatch')
        hashes[name] = actual
    rows, structural = checkpoint_rows(pd.read_parquet(capture / 'events.parquet'), pd.read_parquet(capture / 'schedule.parquet'))
    rows.to_csv(output / 'checkpoints.csv', index=False)
    days = pd.to_datetime(rows.date, utc=True).dt.normalize().nunique() if len(rows) else 0
    report = {'inputs': hashes, 'rows': len(rows), 'games': rows.game_id.nunique() if len(rows) else 0,
              'distinct_game_days': int(days), 'features': FEATURES, 'audit': structural,
              'status': 'insufficient_history', 'minimum_games': 200, 'minimum_days': 20,
              'production_changed': False, 'checkpoint_metrics': {},
              'limitations': ['Historical PBP is retrospective; revised/rebuilt scores do not establish what a live feed knew at each wall-clock cutoff.',
                             'Possession, pregame strength, and reviewed team foul counts are unavailable; no proxies are invented.',
                             'Observed foul-event count is not team foul state. End of regulation is excluded because the result is often already known.',
                             'Every game has one row per checkpoint; metrics are separate by checkpoint, not event-pooled.',
                             'Future use needs a longer history and independent live feature-availability evidence.']}
    if report['games'] >= 200 and days >= 20:
        report['status'] = 'exploratory_retrospective_evaluation'
        common = rows.groupby('game_id').checkpoint.nunique()
        rows = rows[rows.game_id.isin(common[common.eq(3)].index)]
        game_dates = rows.drop_duplicates('game_id').sort_values(['date', 'game_id']).reset_index(drop=True)
        split = chronological_split(game_dates.date)
        train_ids = set(game_dates.iloc[np.concatenate([split['train'], split['tune']])].game_id)
        test_ids = set(game_dates.iloc[split['test']].game_id)
        report['fold_game_ids'] = {name: game_dates.iloc[idx].game_id.tolist() for name, idx in split.items()}
        for checkpoint, block in rows.groupby('checkpoint'):
            train, test = block[block.game_id.isin(train_ids)], block[block.game_id.isin(test_ids)]
            if min(len(train), len(test)) < 30 or train.actual.nunique() != 2:
                report['checkpoint_metrics'][checkpoint] = {'status': 'insufficient_fold_coverage'}
                continue
            metrics = {}
            with training_threads(2):
                for name, prototype in candidates(42, 100).items():
                    estimator = clone(prototype).fit(train[FEATURES], train.actual)
                    metrics[name] = probability_metrics(test.actual.to_numpy(), estimator.predict_proba(test[FEATURES]), ['away_win', 'home_win'])
            report['checkpoint_metrics'][checkpoint] = metrics
    (output / 'report.json').write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = run(args.capture, args.output)
    print(json.dumps({key: result[key] for key in ('status', 'games', 'rows', 'distinct_game_days')}))
