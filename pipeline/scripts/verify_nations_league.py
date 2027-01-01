"""Audit a Nations League capture and optionally run guarded league training."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

import pandas as pd

from etl.fetch_football_form import last_five
from models.data import canonical_matches
from models.nations_league_data import load_capture


def verify(capture: Path, output: Path, train: bool = False) -> dict:
    data = load_capture(capture)
    manifest = json.loads((capture/'manifest.json').read_text(encoding='utf-8'))
    now = datetime.now(timezone.utc)
    history_rows = [r for r in data['events'] if r['status'] == 'FINISHED']
    history = canonical_matches([pd.DataFrame(history_rows)]) if history_rows else pd.DataFrame()
    if not history.empty:
        history = history[history.date.lt(pd.Timestamp(now).normalize())]
    scheduled = [r for r in data['events'] if r['status'] == 'SCHEDULED'
                 and datetime.fromisoformat(r['date']) > now]
    fixtures = canonical_matches([pd.DataFrame(scheduled)]) if scheduled else pd.DataFrame()
    form = []
    for row in fixtures.to_dict('records'):
        form.append({'date': row['date'].isoformat(), 'home_team': row['home_team'],
            'away_team': row['away_team'], 'home_form': last_five(history, row['home_team'], now),
            'away_form': last_five(history, row['away_team'], now),
            'scope': 'available_nations_league_results_only'})
    report = {'generated_at': now.isoformat(), 'capture': str(capture), 'competition': 'UNL',
        'completed_matches': len(history), 'upcoming_fixtures': len(fixtures),
        'teams': len(set(history.home_key) | set(history.away_key)) if not history.empty else 0,
        'odds_observations': len(data['odds']),
        'observed_prematch_prices': sum(bool(r['prematch_verified']) for r in data['odds']),
        'historical_price_observations': sum(r.get('price_kind') == 'archive_observed_after_kickoff' for r in data['odds']),
        'confirmed_squads': manifest['coverage']['confirmed_squads'],
        'source_failures': [r for r in manifest['sources'] if r['status'] == 'unavailable'],
        'forms': form, 'training': {'status': 'not_requested'},
        'roi_backtest': {'status': 'blocked', 'reason': 'No verified historical pre-match price timestamps'},
        'active': False}
    output.mkdir(parents=True, exist_ok=False)
    if not history.empty:
        history.to_csv(output/'history.csv', index=False)
    if train:
        # Preserve the established league training gates. Never relax them to produce an artifact.
        from models.train_football_leagues import train_league
        try:
            report['training'] = train_league('UNL', history, output/'model', threads=2)
        except ValueError as exc:
            report['training'] = {'status': 'blocked', 'reason': str(exc)}
    (output/'verification.json').write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--train', action='store_true')
    args = parser.parse_args()
    report = verify(args.capture, args.output_dir, args.train)
    print(json.dumps({k:v for k,v in report.items() if k not in {'forms','source_failures'}}, indent=2))


if __name__ == '__main__':
    main()
