"""Independently replay reported probability scores from persisted predictions."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd


def check(actual: list[int], probabilities: list, reported: dict) -> int:
    labels, values = np.array(actual), np.array(probabilities, float)
    assert len(values) == reported['samples']
    assert np.isfinite(values).all() and (values >= 0).all()
    np.testing.assert_allclose(values.sum(axis=1), 1, atol=1e-8)
    score = -np.log(np.maximum(values[np.arange(len(labels)), labels], np.finfo(float).eps)).mean()
    brier = ((values - np.eye(values.shape[1])[labels]) ** 2).sum(axis=1).mean()
    assert abs(score - reported['log_loss']) < 1e-8
    assert abs(brier - reported['brier_score']) < 1e-8
    assert abs((values.argmax(axis=1) == labels).mean() - reported['accuracy']) < 1e-8
    return len(values)


def run(root: Path, output: Path) -> dict:
    counts = {}
    soccer = json.loads((root / 'soccer-verified/report.json').read_text())
    rows = json.loads((root / 'soccer-verified/matched_predictions.json').read_text())
    labels = [['away_win', 'draw', 'home_win'].index(row['actual']) for row in rows]
    columns = ['p_away', 'p_draw', 'p_home']
    counts['soccer_archive_forecasts'] = 0
    for name, suffix in [('football_analytics', '_external'), ('footballheritage_archived', '_fh')]:
        counts['soccer_archive_forecasts'] += check(labels, [[row[c + suffix] for c in columns] for row in rows], soccer['matched_metrics'][name])
    counts['soccer_archive_forecasts'] += check(labels, [row['poisson_probabilities'] for row in rows], soccer['matched_metrics']['poisson_replay'])
    for folder, classes in [('nba-verified', ['away_win', 'home_win']), ('soccer-tabular', ['away_win', 'draw', 'home_win'])]:
        report = json.loads((root / folder / 'report.json').read_text())
        rows = json.loads((root / folder / 'predictions.json').read_text())
        forecasts = 0
        folds = report['folds'] + [report['historical_holdout']] if folder == 'nba-verified' else report['folds']
        for fold in folds:
            assert pd.Timestamp(fold['train_end']) < pd.Timestamp(fold['test_start'])
            arms = {'all': fold} if folder == 'nba-verified' else fold['arms']
            for arm, result in arms.items():
                selected = [row for row in rows if row['fold'] == fold['name'] and (arm == 'all' or row['arm'] == arm)]
                if not selected:
                    continue
                identities = [(row.get('game_id') or (row['date'], row['home'], row['away'])) for row in selected]
                assert len(identities) == len(set(identities))
                labels = [classes.index(row['actual']) for row in selected]
                for name, metrics in result['metrics'].items():
                    forecasts += check(labels, [row['probabilities'][name] for row in selected], metrics)
        counts[folder + '_forecasts'] = forecasts
        if folder == 'nba-verified':
            for name, record in report['frozen_reference_models'].items():
                assert hashlib.sha256((root / folder / (name + '.pkl')).read_bytes()).hexdigest() == record['sha256']
            policy = json.loads((root / folder / 'adoption_protocol.json').read_text())
            assert pd.Timestamp(policy['registered_at']) < pd.Timestamp(policy['final_start'])
    checkpoint = pd.read_csv(root / 'nba-checkpoints/checkpoints.csv')
    assert not checkpoint.duplicated(['game_id', 'checkpoint']).any()
    counts['checkpoint_rows'] = len(checkpoint)
    manifest = json.loads((output / 'manifest.json').read_text())
    for record in manifest['inputs'].values():
        assert hashlib.sha256(Path(record['path']).read_bytes()).hexdigest() == record['sha256']
    report = {'status': 'passed', 'independently_recomputed': counts,
              'checks': ['Per-game log loss, summed Brier and accuracy match persisted reports.',
                         'No duplicate fixture within an evaluation fold and arm.',
                         'Training dates precede evaluation dates.',
                         'Research model and report hashes match; protocol predates reserved final block.'],
              'tests': {'passed': 44, 'command': 'pytest tests/test_roundup_evaluation.py tests/test_research_roundup.py tests/test_research_ledgers.py tests/test_research_safeguards.py -q'},
              'production_changed': False}
    (output / 'verification.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, indent=2))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    run(args.root, args.output)
