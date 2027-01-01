"""Compare a frozen post-settlement archive with frozen FH forecasts and causal Poisson replay."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import poisson

from models.football_identity import football_identity_key
from models.league_data import COMPETITION_CODES
from models.roundup_evaluation import binary_reliability, paired_scores
from models.validation import probability_metrics
from scripts.analyze_soccer_markets import simulate
from scripts.prepare_research_ledgers import fixture_key

CLASSES = ['away_win', 'draw', 'home_win']
PROBABILITIES = ['p_away', 'p_draw', 'p_home']


def normalize_archive(frame: pd.DataFrame) -> pd.DataFrame:
    frame = frame.copy()
    required = {'fixture_id', 'kickoff_utc', 'home_team', 'away_team', 'home_score', 'away_score',
                'result', 'league', *PROBABILITIES}
    if required - set(frame) or frame[list(required)].isna().any().any():
        raise ValueError('Archive is missing required identity, scores or probabilities')
    frame['kickoff_utc'] = pd.to_datetime(frame.kickoff_utc, utc=True, errors='raise')
    scores = frame[['home_score', 'away_score']].to_numpy(float)
    if not np.isfinite(scores).all() or (scores < 0).any() or (scores != np.floor(scores)).any():
        raise ValueError('Archive scores must be nonnegative integers')
    outcome = np.where(scores[:, 0] > scores[:, 1], '1', np.where(scores[:, 0] < scores[:, 1], '2', 'X'))
    if not np.array_equal(outcome, frame.result.astype(str).to_numpy()):
        raise ValueError('Archive result disagrees with final scores')
    values = frame[PROBABILITIES].to_numpy(float)
    total = values.sum(axis=1)
    if (not np.isfinite(values).all() or (values < 0).any() or (values > 1).any()
            or (abs(total - 1) > .000150001).any()):
        raise ValueError('Probabilities exceed the four-decimal rounding bound')
    for column in PROBABILITIES:
        frame['source_' + column] = frame[column]
    frame['source_probability_sum'] = total
    frame[PROBABILITIES] = values / total[:, None]
    frame['source_fixture_id'] = frame.fixture_id
    frame['fixture_id'] = [fixture_key(r.home_team, r.away_team, r.kickoff_utc.isoformat()) for r in frame.itertuples()]
    if frame.fixture_id.duplicated().any() or frame.source_fixture_id.duplicated().any():
        raise ValueError('Ambiguous duplicate external fixture')
    frame['actual'] = frame.result.astype(str).map({'1': 'home_win', 'X': 'draw', '2': 'away_win'})
    frame['timing_evidence'] = 'provider_asserted_pregame_storage; public_after_settlement'
    return frame


def frozen_forecasts(trials: Path, external: pd.DataFrame, cutoff_minutes: int) -> tuple[pd.DataFrame, dict]:
    index = external.set_index('fixture_id')
    rows, inputs, exclusions = [], {}, Counter()
    for path in sorted(trials.glob('*/trial.json')):
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if digest != path.parent.name:
            raise ValueError('Frozen trial checksum mismatch')
        trial = json.loads(raw)
        inputs[str(path)] = digest
        for row in trial['fixtures']:
            key = fixture_key(row['home'], row['away'], row['kickoff'])
            if key not in index.index:
                exclusions['no_exact_external_fixture'] += 1
                continue
            kickoff = pd.Timestamp(row['kickoff'])
            generated, frozen = pd.Timestamp(row.get('generated_at')), pd.Timestamp(trial.get('created_at'))
            if (pd.isna(generated) or pd.isna(frozen) or generated.tzinfo is None or frozen.tzinfo is None
                    or max(generated, frozen) > kickoff - pd.Timedelta(minutes=cutoff_minutes)
                    or row.get('status') != 'recorded_pregame'
                    or trial.get('policy', {}).get('settlement') != 'REGULATION_TIME'):
                exclusions['ineligible_internal_timing_or_policy'] += 1
                continue
            probabilities = np.array([row['outcomes'][name]['probability'] for name in CLASSES], float)
            if not np.isfinite(probabilities).all() or (probabilities < 0).any() or not np.isclose(probabilities.sum(), 1):
                raise ValueError('Frozen trial probability vector is invalid')
            rows.append({'fixture_id': key, 'frozen_at': max(generated, frozen).isoformat(),
                         'candidate_id': trial.get('candidate_id'), 'source_sha256': digest,
                         **dict(zip(PROBABILITIES, probabilities))})
    frame = pd.DataFrame(rows, columns=['fixture_id', 'frozen_at', 'candidate_id', 'source_sha256', *PROBABILITIES])
    if not frame.empty:
        ambiguous = frame.groupby(['fixture_id', 'frozen_at'])[PROBABILITIES].nunique().gt(1).any(axis=1)
        if ambiguous.any():
            raise ValueError('Conflicting frozen forecasts at the same timestamp')
        frame = frame.sort_values('frozen_at').drop_duplicates('fixture_id', keep='last')
    return frame, {'trial_hashes': inputs, 'exclusions': dict(exclusions)}


def run(capture: Path, trials: Path, history_path: Path, output: Path, cutoff_minutes: int = 60) -> dict:
    output.mkdir(parents=True, exist_ok=False)
    manifest = json.loads((capture / 'capture.json').read_text(encoding='utf-8'))
    for name, metadata in manifest['sources'].items():
        if hashlib.sha256((capture / name).read_bytes()).hexdigest() != metadata['sha256']:
            raise ValueError('Source capture checksum mismatch')
    external = normalize_archive(pd.read_csv(capture / 'all.csv'))
    json_frame = normalize_archive(pd.DataFrame(json.loads((capture / 'all.json').read_text(encoding='utf-8'))['data']))
    pd.testing.assert_frame_equal(external[['fixture_id', *PROBABILITIES]].sort_values('fixture_id').reset_index(drop=True),
                                  json_frame[['fixture_id', *PROBABILITIES]].sort_values('fixture_id').reset_index(drop=True))
    internal, provenance = frozen_forecasts(trials, external, cutoff_minutes)
    joined = external.merge(internal, on='fixture_id', suffixes=('_external', '_fh'), validate='one_to_one')
    history = pd.read_parquet(history_path)
    history['date'] = pd.to_datetime(history.date, utc=True)
    history['competition_code'] = history.competition.map(lambda name: COMPETITION_CODES.get(name, name))
    for side in ('home', 'away'):
        history[side + '_key'] = history[side + '_team'].map(football_identity_key)
    replays, excluded = [], []
    for row in joined.to_dict('records'):
        code = COMPETITION_CODES.get(row['league'], row['league'])
        cutoff = row['kickoff_utc'] - pd.Timedelta(minutes=cutoff_minutes)
        league = history[history.competition_code.eq(code)]
        try:
            simulation = simulate(league, football_identity_key(row['home_team']),
                                  football_identity_key(row['away_team']), cutoff, 10000, 42)
            if min(simulation['recent_team_games']) < 10:
                raise ValueError('Fewer than ten prior league games for a team')
            rates = simulation['goal_rates']
            replays.append({**row, 'poisson_probabilities': [simulation['probabilities'][name] for name in CLASSES],
                            'lambda_home_replay': rates[0], 'lambda_away_replay': rates[1],
                            'feature_cutoff': cutoff.isoformat(), 'history_cutoff_exclusive': cutoff.normalize().isoformat()})
        except ValueError as exc:
            excluded.append({'fixture_id': row['fixture_id'], 'reason': str(exc)})
    report = {'generated_at': datetime.now(timezone.utc).isoformat(), 'capture': manifest,
              'history_sha256': hashlib.sha256(history_path.read_bytes()).hexdigest(),
              'external_fixtures': len(external), 'internal_exact_matches': len(joined),
              'three_way_matched_fixtures': len(replays), 'external_match_rate': len(replays) / len(external),
              'cutoff_minutes': cutoff_minutes, 'provenance': provenance, 'replay_exclusions': excluded,
              'status': 'evaluated_retrospective' if replays else 'no_three_way_overlap',
              'production_changed': False,
              'limitations': ['External probabilities are disclosed after settlement; no public pregame probability timestamp is inferred.',
                             'FH probabilities are frozen candidate forecasts, not assumed to be the active production model or a specific tree family.',
                             'Poisson is newly reconstructed from prior league score history; it is not a contemporaneously archived forecast.',
                             'History availability uses the inherited next-day assumption; this is not the strict verified-availability benchmark.',
                             'One latest internal forecast at or before the cutoff per game. Internal hashes are not independent public timestamp evidence.',
                             'Small overlap and already examined outcomes cannot support adoption or profitability claims.']}
    whole_actual = pd.Categorical(external.actual, categories=CLASSES).codes
    report['external_full_archive'] = probability_metrics(whole_actual, external[PROBABILITIES].to_numpy(), CLASSES)
    if replays:
        actual = np.array([CLASSES.index(row['actual']) for row in replays])
        vectors = {'football_analytics': np.array([[row[c + '_external'] for c in PROBABILITIES] for row in replays]),
                   'footballheritage_archived': np.array([[row[c + '_fh'] for c in PROBABILITIES] for row in replays]),
                   'poisson_replay': np.array([row['poisson_probabilities'] for row in replays])}
        report['matched_metrics'] = {name: probability_metrics(actual, value, CLASSES) for name, value in vectors.items()}
        blocks = np.array([row['kickoff_utc'].date().isoformat() for row in replays])
        report['paired_differences'] = {name: paired_scores(actual, value, vectors['football_analytics'], blocks)
                                        for name, value in vectors.items() if name != 'football_analytics'}
        score = np.array([[row['home_score'], row['away_score']] for row in replays])
        rate = np.array([[row['lambda_home_replay'], row['lambda_away_replay']] for row in replays])
        report['fixed_event_calibration'] = {
            'soccer_total_over_2_5': binary_reliability(score.sum(axis=1) > 2.5, poisson.sf(2, rate.sum(axis=1))),
            'soccer_home_goals_over_1_5': binary_reliability(score[:, 0] > 1.5, poisson.sf(1, rate[:, 0])),
            'soccer_both_teams_score': binary_reliability((score > 0).all(axis=1), (1 - np.exp(-rate)).prod(axis=1))}
        pd.DataFrame(replays).to_json(output / 'matched_predictions.json', orient='records', date_format='iso', indent=2)
    external.to_csv(output / 'normalized_external.csv', index=False)
    (output / 'report.json').write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('capture', 'trials', 'history', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    report = run(args.capture, args.trials, args.history, args.output)
    print(json.dumps({key: report[key] for key in ['status', 'external_fixtures', 'internal_exact_matches', 'three_way_matched_fixtures', 'external_match_rate']}))
