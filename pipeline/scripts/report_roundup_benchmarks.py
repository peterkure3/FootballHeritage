"""Assemble the November research evidence without changing production models."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import numpy as np

from models.roundup_evaluation import event_recalibration


def run(root: Path, output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=False)
    paths = {'soccer_archive': root / 'soccer-verified/report.json',
             'soccer_tabular': root / 'soccer-tabular/report.json',
             'nba': root / 'nba-verified/report.json',
             'nba_protocol': root / 'nba-verified/adoption_protocol.json',
             'nba_checkpoints': root / 'nba-checkpoints/report.json'}
    reports = {key: json.loads(path.read_text()) for key, path in paths.items()}
    soccer, nba, checkpoint = reports['soccer_archive'], reports['nba'], reports['nba_checkpoints']
    matched = json.loads((root / 'soccer-verified/matched_predictions.json').read_text())
    from scipy.stats import poisson

    total = np.array([row['home_score'] + row['away_score'] for row in matched])
    probability = poisson.sf(2, np.array([row['lambda_home_replay'] + row['lambda_away_replay'] for row in matched]))
    recalibration = event_recalibration(np.array([row['kickoff_utc'] for row in matched]), total > 2.5, probability)
    manifest = {'created_at': datetime.now(timezone.utc).isoformat(), 'production_changed': False,
                'inputs': {key: {'path': str(path.resolve()), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
                           for key, path in paths.items()},
                'recalibration': recalibration,
                'nba_simulator_threshold_audit': {'status': 'not_run_no_validated_archived_NBA_score_distribution'},
                'verification': 'See verification.json for independently recomputed per-game scores and test results.'}
    lines = ['# Sports ML experiments — November 25, 2026', '',
             'Executed the November 13 and 20 research briefs. All results remain research artifacts; no model was activated.', '',
             '## Matched second-source soccer benchmark', '',
             f"Frozen Football Analytics archive: {soccer['external_fixtures']:,} settled matches. Exact matches to pregame FH trials: {soccer['internal_exact_matches']}; three-way comparison after Poisson history checks: {soccer['three_way_matched_fixtures']} ({soccer['external_match_rate']:.2%} of the external archive).", '',
             'Data: [Football Analytics open data](https://footballanalytics.pro/en/data), CC BY 4.0. Probabilities become public after settlement; claimed pregame storage is not independent public timestamp evidence.', '',
             '| Forecast | Same fixtures | Log loss ↓ | Summed multiclass Brier ↓ | Accuracy |',
             '|---|---:|---:|---:|---:|']
    for name, metrics in soccer['matched_metrics'].items():
        lines.append(f"| {name} | {metrics['samples']} | {metrics['log_loss']:.4f} | {metrics['brier_score']:.4f} | {metrics['accuracy']:.2%} |")
    lines.extend(['', 'FH uses archived candidate forecasts; Poisson is a new causal reconstruction, not a forecast captured before those matches. Its input availability inherits the next-day assumption. The overlap is small, and these outcomes have already been examined.', '',
                  '### Draw reliability on the matched fixtures', '',
                  '| Forecast | Bin count | Mean draw probability | Observed draw rate |', '|---|---:|---:|---:|'])
    for name, metrics in soccer['matched_metrics'].items():
        for bucket in metrics['calibration_bins']['draw']:
            lines.append(f"| {name} | {bucket['count']} | {bucket['mean_probability']:.2%} | {bucket['observed_frequency']:.2%} |")
    lines.extend(['', '## Soccer tabular baselines', '',
                  'Identical date-blocked folds compare logistic, LightGBM and XGBoost. Archive-odds results are a separate sensitivity analysis because historical observation times are unverified.', '',
                  '| Historical holdout arm | Model | Fixtures | Log loss ↓ | Brier ↓ |', '|---|---|---:|---:|---:|'])
    final = reports['soccer_tabular']['folds'][-1]
    for arm, result in final['arms'].items():
        for name, metrics in result.get('metrics', {}).items():
            lines.append(f"| {arm} | {name} | {metrics['samples']} | {metrics['log_loss']:.4f} | {metrics['brier_score']:.4f} |")
    lines.extend(['', '## NBA pregame baselines', '',
                  f"NBA-only corpus: {nba['games']:,} games. Three expanding development folds selected {nba['development_selection']}; the historical holdout below is exploratory, not an untouched adoption test.", '',
                  '| Forecast | Historical holdout games | Log loss ↓ | Brier ↓ | Accuracy |', '|---|---:|---:|---:|---:|'])
    for name, metrics in nba['historical_holdout']['metrics'].items():
        lines.append(f"| {name} | {metrics['samples']} | {metrics['log_loss']:.4f} | {metrics['brier_score']:.4f} | {metrics['accuracy']:.2%} |")
    policy = reports['nba_protocol']
    lines.extend(['', f"Only {nba['market_blend']['eligible_games']} NBA games have usable historical timestamped odds. Market-blend scoring and player-feature ablations cannot be substantiated by the available input coverage. Frozen research reference models and hashes are saved.", '',
                  '### Frozen adoption rule', '',
                  f"Registered {policy['registered_at']}. Reserved block: {policy['final_start']} through {policy['final_end_exclusive']} (exclusive).", '',
                  '- At least 500 eligible games over 30 UTC match days.',
                  '- At least 1% relative log-loss improvement against both frozen logistic and timestamped de-vigged market references.',
                  '- Upper bound of the paired UTC-day bootstrap interval for log-loss difference must be below zero; summed Brier must not worsen.',
                  '- Forecasts share a 60-minute pregame cutoff and differ by no more than 120 seconds. Player ratings and projected minutes must have pre-cutoff evidence.',
                  '- Blend weights use earlier out-of-fold predictions with already observed results. Final-period outcomes never choose weights or features.',
                  '- Passing means eligible for review. No automatic activation.', '',
                  '## NBA live checkpoints', '',
                  f"Extracted {checkpoint['rows']} states from {checkpoint['games']} completed games over {checkpoint['distinct_game_days']} UTC days: Q1 end, halftime and Q3 end. Each game contributes once to each checkpoint.", '',
                  f"Training status: {checkpoint['status']}; the declared minimum is {checkpoint['minimum_games']} games and {checkpoint['minimum_days']} days. No live-model score is reported for this undersized sample.", '',
                  'The stored feed includes rebuilt scores. Historical event order is audited, but this cannot prove what was available live at each wall-clock cutoff. Possession, reviewed foul state and historical pregame-strength inputs remain absent.', '',
                  '## Fixed-event simulator diagnostics', '',
                  '| Event | Games | Events observed | Mean predicted probability | Observed rate | Binary Brier ↓ |', '|---|---:|---:|---:|---:|---:|'])
    for name, metrics in soccer['fixed_event_calibration'].items():
        lines.append(f"| {name} | {metrics['samples']} | {metrics['positives']} | {metrics['mean_probability']:.2%} | {metrics['observed_frequency']:.2%} | {metrics['brier_score']:.4f} |")
    lines.extend(['', 'Every eligible game is included, including games where the event did not happen. These are Poisson-baseline diagnostics, not a validated advanced simulator.', '',
                  f"Temporal recalibration status: {recalibration['status']}. Require 100 earlier calibration games and 100 later evaluation games; no calibrator was fitted on this small overlap.", '',
                  'NBA margin/total threshold evaluation remains unavailable because no validated archived NBA score distributions were found. The shared scorer supports paired final-score draws when those inputs exist.', '',
                  '## Reproducibility and verification', '',
                  'Input hashes, normalized external records, frozen trial hashes, forecast cutoffs, fold periods, model versions, calibration reliability, paired score uncertainty and per-game predictions are saved in the linked run directories.', '',
                  *[f"- {key}: {path.resolve().as_posix()}" for key, path in paths.items()], '',
                  'The source CSV/JSON were cross-checked. Existing and new regression tests cover timing, non-event inclusion, common fixtures, probability arithmetic and adoption safeguards. Verification counts are in verification.json.', '',
                  'Fallow reports pre-existing frontend dead-code/complexity findings and warns that root node_modules is absent; it does not establish Python research correctness. No production services, wallets, bets or registries were changed.'])
    (output / 'report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    (output / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    run(args.root, args.output)
