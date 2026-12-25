"""Run the optional offline R packages and import their verified market exports."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import BASE_DIR, RAW_DATA_DIR, THE_ODDS_API_KEY
from api.betting_intel import timestamp
from etl.fetch_sport_market_data import ROOT, SPORTS, college, odds_api, publish_bundle

R_ROOT = BASE_DIR / 'r'


def rscript() -> str:
    configured = os.getenv('RSCRIPT') or shutil.which('Rscript')
    if configured:
        return configured
    root = Path(os.getenv('ProgramFiles', 'C:/Program Files')) / 'R'
    found = sorted(root.glob('R-*/bin/Rscript.exe'))
    if found:
        return str(found[-1])
    raise FileNotFoundError('Rscript unavailable; install R or set RSCRIPT')


def odds_events(rows: list[dict], sport: str, observed: datetime, ref: str,
                requested_snapshot: datetime | None = None) -> tuple[list[dict], list[dict]]:
    """Reconstruct provider market pairs from oddsapiR's long-format outcomes."""
    events, books, markets = {}, {}, {}
    snapshots = set()
    for row in rows:
        if row.get('sport_key') != SPORTS[sport]:
            raise ValueError('Cross-sport R odds export')
        event_id = row.get('id')
        identity = {key: row.get(key) for key in ('id', 'sport_key', 'commence_time', 'home_team', 'away_team')}
        if event_id not in events:
            events[event_id] = {**identity, 'bookmakers': []}
        elif any(events[event_id][key] != identity[key] for key in identity):
            raise ValueError('Conflicting R provider fixture identity')
        if requested_snapshot:
            actual = timestamp(row.get('timestamp'))
            if actual is None or actual > requested_snapshot or actual > observed:
                raise ValueError('Invalid R historical snapshot')
            snapshots.add(actual)
        if not row.get('bookmaker_key'):
            continue  # Free event rows have no market columns.
        book_key = (event_id, row['bookmaker_key'])
        if book_key not in books:
            books[book_key] = {'key': row['bookmaker_key'], 'last_update': row.get('bookmaker_last_update'), 'markets': []}
            events[event_id]['bookmakers'].append(books[book_key])
        market_key = (*book_key, row.get('market_key'), row.get('market_last_update'))
        if market_key not in markets:
            markets[market_key] = {'key': row.get('market_key'), 'last_update': row.get('market_last_update'), 'outcomes': []}
            books[book_key]['markets'].append(markets[market_key])
        markets[market_key]['outcomes'].append({'name': row.get('outcomes_name'), 'price': row.get('outcomes_price'),
                                               'point': row.get('outcomes_point')})
    if requested_snapshot and len(snapshots) > 1:
        raise ValueError('Mixed R historical snapshots')
    actual = next(iter(snapshots), None)
    return odds_api(list(events.values()), sport, observed, ref, actual)


def college_rows(rows: list[dict]) -> list[dict]:
    names = {'game_id': 'gameId', 'start_date': 'startDate', 'home_team': 'homeTeam', 'away_team': 'awayTeam',
             'neutral_site': 'neutralSite', 'start_time_tbd': 'startTimeTbd'}
    line_names = {'spread_open': 'spreadOpen', 'over_under': 'overUnder', 'over_under_open': 'overUnderOpen',
                  'home_moneyline': 'homeMoneyline', 'away_moneyline': 'awayMoneyline'}
    converted = []
    for row in rows:
        event = {names.get(key, key): value for key, value in row.items()}
        if event.get('lines') is not None:
            if not isinstance(event['lines'], list):
                raise ValueError('Unexpected nested R line schema')
            event['lines'] = [{line_names.get(key, key): value for key, value in line.items()} for line in event['lines']]
        converted.append(event)
    return converted


def import_capture(output: Path, sports: list[str], years: list[int]) -> dict:
    manifest_path = output / 'r_exports/manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    captured = timestamp(manifest.get('captured_at'))
    if manifest.get('schema_version') != 1 or captured is None or captured > datetime.now(timezone.utc):
        raise ValueError('Invalid R capture manifest')
    pins = json.loads((R_ROOT / 'packages.json').read_text())['packages']
    versions = {entry['package']: entry for entry in manifest['packages']}
    if any(versions.get(name, {}).get('sha') != pin['sha'] or versions.get(name, {}).get('version') != pin['version'] for name, pin in pins.items()):
        raise ValueError('R package revision mismatch')
    games, prices, sources = [], [], []
    failures = list(manifest.get('failures') or [])
    for entry in manifest['artifacts']:
        if Path(entry['file']).name != entry['file'] or entry['sport'] not in sports:
            # Team dictionaries are useful context even for a gridiron-only run.
            if entry.get('kind') != 'team_identity':
                raise ValueError('R artifact path or scope mismatch')
        path = manifest_path.parent / entry['file']
        if path.parent.resolve() != manifest_path.parent.resolve():
            raise ValueError('R artifact path escape')
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry['sha256']:
            raise ValueError('R export checksum mismatch')
        rows = [json.loads(line) for line in raw.decode('utf-8').splitlines() if line.strip()]
        if len(rows) != entry['rows']:
            raise ValueError('R export row count mismatch')
        observed = timestamp(entry.get('observed_at'))
        if observed is None or observed < captured or observed > datetime.now(timezone.utc):
            raise ValueError('Invalid R export observation time')
        sources.append({**entry, 'file': 'r_exports/' + entry['file'], 'transport': 'R_package'})
        kind = entry['kind']
        expected_package = 'oddsapiR' if kind.startswith('oddsapi_') else 'hoopR' if kind.startswith('hoopr_') else 'ncaahoopR'
        if entry['package'] != expected_package:
            raise ValueError('R source package mismatch')
        if entry.get('truncated') or kind == 'team_identity':
            continue
        if kind.startswith('oddsapi_'):
            snapshot = timestamp(entry.get('arguments', {}).get('date')) if kind == 'oddsapi_history' else None
            if kind == 'oddsapi_history' and snapshot is None:
                raise ValueError('Historical R call has no requested timestamp')
            parsed = odds_events(rows, entry['sport'], observed, str(path.resolve()), snapshot)
            if kind != 'oddsapi_history':
                games.extend(parsed[0])
            prices.extend(parsed[1])
        elif kind in {'hoopr_games', 'hoopr_lines'}:
            if entry['sport'] != 'ncaab':
                raise ValueError('hoopR college data cannot represent gridiron')
            parsed = college(college_rows(rows), 'ncaab', observed, str(path.resolve()), lines=kind == 'hoopr_lines')
            games.extend(parsed[0]); prices.extend(parsed[1])
        else:
            raise ValueError('Unknown R export kind')
    sources.append({'file': 'r_exports/manifest.json', 'sha256': hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
                    'transport': 'R_package_manifest'})
    capture = SimpleNamespace(output=output, sources=sources, failures=failures, calls=manifest['package_calls'])
    return publish_bundle(games, prices, capture, sports, years, captured,
                          metadata={'engine': 'R', 'packages': manifest['packages'], 'R_version': manifest['R_version'],
                                    'request_count_is_package_calls': True})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    today = datetime.now(timezone.utc).date()
    parser.add_argument('--sports', choices=list(SPORTS), nargs='+', default=list(SPORTS))
    parser.add_argument('--years', type=int, nargs='+', default=[today.year if today.month >= 7 else today.year - 1])
    parser.add_argument('--start-date', type=date.fromisoformat, default=today - timedelta(days=7))
    parser.add_argument('--end-date', type=date.fromisoformat, default=today + timedelta(days=14))
    parser.add_argument('--historical-at', action='append', default=[])
    parser.add_argument('--max-calls', type=int, default=20)
    parser.add_argument('--regions', default='us,us2')
    parser.add_argument('--output-dir', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    if (args.start_date > args.end_date or (args.end_date - args.start_date).days > 400 or
            len(args.years) > 5 or any(y < 2000 or y > today.year for y in args.years) or
            not 1 <= args.max_calls <= 100 or len(args.historical_at) > 10 or
            not set(args.regions.split(',')) <= {'us', 'us2', 'uk', 'eu', 'au'} or
            any(timestamp(value) is None or timestamp(value) >= datetime.now(timezone.utc) for value in args.historical_at)):
        parser.error('Invalid bounded date, season, snapshot or call options')
    try:
        executable = rscript()
        if args.check:
            return subprocess.call([executable, '--vanilla', str(R_ROOT / 'setup.R')])
        destination = RAW_DATA_DIR / 'research/r_sport_data' if args.end_date < today else ROOT
        output = args.output_dir or destination / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        output.mkdir(parents=True, exist_ok=False)
        config = {'sports': list(dict.fromkeys(args.sports)), 'years': sorted(set(args.years)),
                  'start': args.start_date.isoformat() + 'T00:00:00.000Z', 'end': args.end_date.isoformat() + 'T23:59:59.999Z',
                  'snapshots': args.historical_at, 'max_calls': args.max_calls,
                  'regions': args.regions,
                  'output': str((output / 'r_exports').resolve())}
        path = output / 'r_config.json'
        path.write_text(json.dumps(config), encoding='utf-8')
        env = dict(os.environ)
        if os.name == 'nt':
            # Windows R does not accept the POSIX C.UTF-8 inherited from some shells.
            env['LC_ALL'] = 'English_United States.utf8'
        # Both providers document the shared subscription; no credential goes in argv/config.
        env['CBBD_API_KEY'] = env.get('CBBD_API_KEY') or env.get('CFBD_API_KEY') or env.get('CFBD_API_TOKEN') or ''
        env['ODDS_API_KEY'] = THE_ODDS_API_KEY
        env['THE_ODDS_API_KEY'] = THE_ODDS_API_KEY
        process = subprocess.run([executable, '--vanilla', str(R_ROOT / 'collect_markets.R'), str(path.resolve())],
                                 env=env, capture_output=True, text=True, timeout=1800)
        log = process.stdout + process.stderr
        for name in ('CBBD_API_KEY', 'CFBD_API_KEY', 'CFBD_API_TOKEN', 'ODDS_API_KEY', 'THE_ODDS_API_KEY'):
            if env.get(name):
                log = log.replace(env[name], '[REDACTED]')
        (output / 'r.log').write_text(log, encoding='utf-8')
        if process.returncode not in {0, 2}:
            print('R collection failed; inspect the redacted r.log at ' + str(output), file=sys.stderr)
            return 1
        report = import_capture(output, config['sports'], config['years'])
        print(json.dumps({key: report[key] for key in ('output', 'status', 'counts', 'failures')}, indent=2))
        return 1 if report['failures'] else 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        print('R collector blocked: ' + type(error).__name__, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
