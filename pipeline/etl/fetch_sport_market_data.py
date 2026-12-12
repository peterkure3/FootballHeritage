"""Capture scoped NCAAB/NFL/NCAAF schedules and odds without changing models."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import math
import os
from pathlib import Path
import sys
import time
from zoneinfo import ZoneInfo

import requests

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import RAW_DATA_DIR, THE_ODDS_API_BASE_URL, THE_ODDS_API_KEY
from api.betting_intel import SPORTS as INTEL_SPORTS, timestamp

SPORTS = {'ncaab': 'basketball_ncaab', 'nfl': 'americanfootball_nfl', 'ncaaf': 'americanfootball_ncaaf'}
ROOT = RAW_DATA_DIR / 'sport_markets'


def number(value: object) -> float | None:
    try:
        result = float(value)
        return result if not isinstance(value, bool) and math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def american(value: object) -> float | None:
    value = number(value)
    return (1 + value / 100 if value > 0 else 1 + 100 / abs(value)) if value is not None and abs(value) >= 100 else None


def fixture(sport: str, provider: str, event_id: object, home: str, away: str,
            kickoff: object, observed: datetime, raw_ref: str, **details) -> dict:
    kickoff = timestamp(kickoff)
    if not event_id or not home or not away or home.strip().casefold() == away.strip().casefold() or kickoff is None:
        raise ValueError('Invalid fixture identity or timezone-aware kickoff')
    return {'fixture_id': f'{provider}:{event_id}', 'sport': sport, 'sport_key': SPORTS[sport],
            'provider': provider, 'provider_event_id': str(event_id), 'home_team': home, 'away_team': away,
            'kickoff': kickoff.isoformat(), 'observed_at': observed.isoformat(), 'raw_capture_ref': raw_ref, **details}


def offer(game: dict, bookmaker: str, market: str, selection: str, price: object,
          line: object = None, *, timing: str = 'ARCHIVAL_UNTIMESTAMPED', updated: object = None,
          snapshot: object = None, line_kind: str = 'UNSPECIFIED') -> dict | None:
    price = number(price)
    line = number(line) if line is not None else None
    if price is None or price <= 1 or (market != 'h2h' and line is None):
        return None
    return {**{key: game[key] for key in ('fixture_id', 'sport', 'sport_key', 'home_team', 'away_team', 'kickoff', 'observed_at', 'raw_capture_ref')},
            'provider': game['provider'], 'bookmaker': bookmaker, 'market': market, 'selection': selection,
            'decimal_odds': price, 'line': line, 'timing_class': timing,
            'source_updated_at': updated, 'snapshot_at': snapshot, 'line_kind': line_kind,
            'pregame_timestamp_verified': timing in {'CURRENT', 'HISTORICAL_SNAPSHOT'}}


def odds_api(payload: list, sport: str, observed: datetime, raw_ref: str,
             snapshot: datetime | None = None) -> tuple[list[dict], list[dict]]:
    if not isinstance(payload, list):
        raise ValueError('Expected provider event array')
    games, prices, ids = [], [], set()
    cutoff = snapshot or observed
    for event in payload:
        if event.get('sport_key') != SPORTS[sport] or event.get('id') in ids:
            raise ValueError('Cross-sport or duplicate provider fixture')
        ids.add(event.get('id'))
        game = fixture(sport, 'oddsapi', event.get('id'), event.get('home_team'), event.get('away_team'),
                       event.get('commence_time'), observed, raw_ref)
        if timestamp(game['kickoff']) <= cutoff:
            continue  # This collector deliberately excludes in-play/finished quotes.
        games.append(game)
        for book in event.get('bookmakers', []):
            for market in book.get('markets', []):
                key = market.get('key')
                if key not in {'h2h', 'spreads', 'totals'}:
                    continue
                updated = timestamp(market.get('last_update') or book.get('last_update'))
                if not updated or updated > cutoff or (not snapshot and (observed - updated).total_seconds() > 1800):
                    continue
                outcomes = market.get('outcomes', [])
                expected = {'Over', 'Under'} if key == 'totals' else {game['home_team'], game['away_team']}
                if len(outcomes) != 2 or {outcome.get('name') for outcome in outcomes} != expected:
                    continue
                if key in {'spreads', 'totals'}:
                    lines = [number(outcome.get('point')) for outcome in outcomes]
                    if None in lines or (sum(lines) != 0 if key == 'spreads' else lines[0] != lines[1] or lines[0] < 0):
                        continue
                pair = []
                for outcome in outcomes:
                    selection = ({'Over': 'over', 'Under': 'under'}.get(outcome['name']) if key == 'totals'
                                 else 'home_win' if outcome['name'] == game['home_team'] else 'away_win')
                    row = offer(game, book.get('key'), key, selection, outcome.get('price'), outcome.get('point'),
                                timing='HISTORICAL_SNAPSHOT' if snapshot else 'CURRENT', updated=updated.isoformat(),
                                snapshot=snapshot.isoformat() if snapshot else None)
                    if row:
                        pair.append(row)
                if book.get('key') and len(pair) == 2:
                    prices.extend(pair)
    return games, prices


def college(payload: list, sport: str, observed: datetime, raw_ref: str,
            *, lines: bool = False) -> tuple[list[dict], list[dict]]:
    if not isinstance(payload, list):
        raise ValueError('Expected college API array')
    if sport == 'ncaab' and len(payload) >= 3000:
        raise ValueError('Basketball response reached its documented 3000-game cap')
    games, prices = [], []
    for event in payload:
        if sport == 'ncaaf' and not ({event.get('homeClassification'), event.get('awayClassification')} & {'fbs'}):
            continue
        game = fixture(sport, 'cfbd' if sport == 'ncaaf' else 'cbbd', event.get('id') or event.get('gameId'),
                       event.get('homeTeam'), event.get('awayTeam'), event.get('startDate'), observed, raw_ref,
                       season=event.get('season'), neutral_site=event.get('neutralSite'), venue=event.get('venue'),
                       completed=event.get('completed') is True or event.get('status') == 'final',
                       source_status=event.get('status'),
                       start_time_tbd=event.get('startTimeTBD') is True or event.get('startTimeTbd') is True)
        games.append(game)
        if not lines:
            continue
        for book in event.get('lines', []):
            # CFBD/CBBD provide opening/current-or-final lines, but not their observation times.
            for side in ('home', 'away'):
                row = offer(game, book.get('provider'), 'h2h', side + '_win', american(book.get(side + 'Moneyline')))
                if row and book.get('provider'):
                    prices.append(row)
            for field, kind in [('spread', 'UNSPECIFIED'), ('spreadOpen', 'OPENING')]:
                spread = number(book.get(field))
                if spread is not None:
                    prices.append({**game, 'bookmaker': book.get('provider'), 'market': 'spreads', 'selection': 'home_win',
                                   'line': spread, 'line_kind': kind, 'decimal_odds': None,
                                   'timing_class': 'ARCHIVAL_UNTIMESTAMPED', 'source_updated_at': None,
                                   'snapshot_at': None, 'pregame_timestamp_verified': False})
            for field, kind in [('overUnder', 'UNSPECIFIED'), ('overUnderOpen', 'OPENING')]:
                total = number(book.get(field))
                if total is not None and total >= 0:
                    prices.append({**game, 'bookmaker': book.get('provider'), 'market': 'totals', 'selection': 'over',
                                   'line': total, 'line_kind': kind, 'decimal_odds': None,
                                   'timing_class': 'ARCHIVAL_UNTIMESTAMPED', 'source_updated_at': None,
                                   'snapshot_at': None, 'pregame_timestamp_verified': False})
    return games, prices


def nfl_csv(raw: bytes, years: list[int], observed: datetime, raw_ref: str) -> tuple[list[dict], list[dict]]:
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
    if not {'game_id', 'gameday', 'gametime', 'home_team', 'away_team', 'season', 'home_moneyline', 'spread_line'} <= set(reader.fieldnames or []):
        raise ValueError('Unexpected nflverse schedule schema')
    games, prices = [], []
    for event in reader:
        if int(event['season']) not in years or event.get('game_type') not in {'REG', 'WC', 'DIV', 'CON', 'SB'}:
            continue
        if not event.get('gametime'):
            continue  # Unknown kickoff stays in raw; never invent midnight.
        kickoff = datetime.fromisoformat(event['gameday'] + 'T' + event['gametime']).replace(tzinfo=ZoneInfo('America/New_York'))
        game = fixture('nfl', 'nflverse', event['game_id'], event['home_team'], event['away_team'], kickoff, observed, raw_ref,
                       season=int(event['season']), neutral_site=event.get('location') == 'Neutral', venue=event.get('stadium'),
                       completed=number(event.get('home_score')) is not None and number(event.get('away_score')) is not None)
        games.append(game)
        for side in ('home', 'away'):
            for market, column, line in [('h2h', side + '_moneyline', None),
                                        ('spreads', side + '_spread_odds', (-1 if side == 'home' else 1) * (number(event.get('spread_line')) or 0))]:
                if market == 'spreads' and number(event.get('spread_line')) is None:
                    continue
                row = offer(game, 'nflverse_unspecified', market, side + '_win', american(event.get(column)), line)
                if row:
                    prices.append(row)
        for side in ('over', 'under'):
            row = offer(game, 'nflverse_unspecified', 'totals', side, american(event.get(side + '_odds')), event.get('total_line'))
            if row:
                prices.append(row)
    return games, prices


class Capture:
    """Bound requests and retain safe provenance, including unsuccessful components."""
    def __init__(self, output: Path, budget: int):
        output.mkdir(parents=True, exist_ok=False)
        self.output, self.budget, self.calls = output, budget, 0
        self.sources, self.failures, self.blocked = [], [], set()

    def get(self, name: str, provider: str, url: str, params: dict | None = None,
            key: str | None = None, bearer: bool = False) -> tuple[bytes, datetime, str] | None:
        if provider in self.blocked:
            return None
        if key == '':
            self.failures.append({'source': name, 'provider': provider, 'reason': 'Credential not configured'})
            self.blocked.add(provider)
            return None
        if self.calls >= self.budget:
            self.failures.append({'source': name, 'reason': 'Request budget exhausted'})
            return None
        self.calls += 1
        safe_params = dict(params or {})
        request_params = {**safe_params, **({'apiKey': key} if key and not bearer else {})}
        try:
            response = requests.get(url, params=request_params,
                                    headers={'Authorization': 'Bearer ' + key} if key and bearer else {}, timeout=(10, 60))
            observed = datetime.now(timezone.utc)
            # Error bodies can echo authentication. Never retain secrets or request URLs with keys.
            raw = response.content.replace(key.encode(), b'[REDACTED]') if key else response.content
            filename = name + '.raw'
            (self.output / filename).write_bytes(raw)
            entry = {'name': name, 'provider': provider, 'url': url, 'params': safe_params, 'file': filename,
                     'sha256': hashlib.sha256(raw).hexdigest(), 'observed_at': observed.isoformat(),
                     'http_status': response.status_code, 'bytes': len(raw),
                     'credits_remaining': response.headers.get('x-requests-remaining'),
                     'credits_used': response.headers.get('x-requests-last')}
            self.sources.append(entry)
            if response.status_code != 200:
                self.failures.append({'source': name, 'provider': provider, 'http_status': response.status_code})
                if response.status_code in {401, 402, 403, 429}:
                    self.blocked.add(provider)
                return None
            return raw, observed, str((self.output / filename).resolve())
        except requests.RequestException as error:
            self.failures.append({'source': name, 'provider': provider, 'reason': type(error).__name__})
            return None
        finally:
            time.sleep(.4)

    def basketball_pages(self, name: str, url: str, year: int, key: str,
                         start: datetime, end: datetime, depth: int = 0) -> list[tuple]:
        """Bisect inclusive time windows when CBBD reaches its documented row cap."""
        result = self.get(name, 'cbbd', url, {'season': year, 'startDateRange': start.isoformat(),
                                             'endDateRange': end.isoformat()}, key=key, bearer=True)
        if result is None:
            return []
        try:
            payload = json.loads(result[0])
            if not isinstance(payload, list):
                raise ValueError('Expected basketball array')
            if len(payload) < 3000:
                return [result]
            if depth >= 12 or end - start <= timedelta(days=1):
                raise ValueError('Cannot resolve truncated basketball date window')
            middle = start + (end - start) / 2
            return (self.basketball_pages(name + '-a', url, year, key, start, middle, depth + 1)
                    + self.basketball_pages(name + '-b', url, year, key, middle + timedelta(microseconds=1), end, depth + 1))
        except (ValueError, TypeError):
            self.failures.append({'source': name, 'reason': 'Invalid or unresolved capped basketball response'})
            return []


def collect(sports: list[str], years: list[int], *, snapshots: list[datetime] | None = None,
            output: Path | None = None, budget: int = 60, markets: str = 'h2h,spreads,totals') -> dict:
    now = datetime.now(timezone.utc)
    snapshots = snapshots or []
    if not sports or set(sports) - set(SPORTS) or not years or any(y < 2000 or y > now.year + 1 for y in years):
        raise ValueError('Invalid sports or season years')
    if not 1 <= budget <= 100 or len(years) > 5 or len(snapshots) > 10:
        raise ValueError('Use at most five seasons, ten historical snapshots and 1–100 requests')
    if any(s.tzinfo is None or s >= now for s in snapshots) or not set(markets.split(',')) <= {'h2h', 'spreads', 'totals'}:
        raise ValueError('Use past timezone-aware snapshots and supported markets')
    capture = Capture(output or ROOT / now.strftime('%Y%m%dT%H%M%S%fZ'), budget)
    games, prices = [], []

    def consume(result, parser, *args, **kwargs):
        if result:
            raw, observed, ref = result
            try:
                parsed = parser(json.loads(raw), *args, observed, ref, **kwargs)
                games.extend(parsed[0]); prices.extend(parsed[1])
            except (ValueError, TypeError, KeyError, OverflowError) as error:
                capture.failures.append({'source': Path(ref).name, 'reason': type(error).__name__})

    for sport in sports:
        endpoint = f'{THE_ODDS_API_BASE_URL}/sports/{SPORTS[sport]}'
        # Events are a separate free endpoint and remain useful when paid credits run out.
        consume(capture.get(sport + '-events', 'oddsapi_events', endpoint + '/events', key=THE_ODDS_API_KEY), odds_api, sport)
        consume(capture.get(sport + '-odds', 'oddsapi_odds', endpoint + '/odds',
                            {'regions': 'us', 'markets': markets, 'oddsFormat': 'decimal'}, key=THE_ODDS_API_KEY), odds_api, sport)
        for index, snapshot in enumerate(snapshots):
            result = capture.get(f'{sport}-historical-{index}', 'oddsapi_history',
                                 f'{THE_ODDS_API_BASE_URL}/historical/sports/{SPORTS[sport]}/odds',
                                 {'date': snapshot.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                                  'regions': 'us', 'markets': markets, 'oddsFormat': 'decimal'}, key=THE_ODDS_API_KEY)
            if result:
                raw, observed, ref = result
                try:
                    payload = json.loads(raw)
                    actual = timestamp(payload.get('timestamp'))
                    if actual is None or actual > snapshot:
                        raise ValueError('Invalid historical snapshot timestamp')
                    parsed = odds_api(payload['data'], sport, observed, ref, actual)
                    # Historical future-relative-to-snapshot fixtures are never today's schedule.
                    prices.extend(parsed[1])
                except (ValueError, TypeError, KeyError) as error:
                    capture.failures.append({'source': Path(ref).name, 'reason': type(error).__name__})
        if sport in {'ncaaf', 'ncaab'}:
            provider = 'cfbd' if sport == 'ncaaf' else 'cbbd'
            key = ((os.getenv('CFBD_API_KEY') or os.getenv('CFBD_API_TOKEN')) if sport == 'ncaaf'
                   else (os.getenv('CBBD_API_KEY') or os.getenv('CFBD_API_KEY') or os.getenv('CFBD_API_TOKEN'))) or ''
            base = 'https://api.collegefootballdata.com' if sport == 'ncaaf' else 'https://api.collegebasketballdata.com'
            for year in years:
                params = {'year': year, 'seasonType': 'both'} if sport == 'ncaaf' else {'season': year}
                for kind in ('games', 'lines'):
                    if sport == 'ncaab':
                        # CBBD names a season for its ending year; --years uses start years.
                        pages = capture.basketball_pages(f'{sport}-{year}-{kind}', base + '/' + kind, year + 1, key,
                                                        datetime(year, 7, 1, tzinfo=timezone.utc),
                                                        datetime(year + 1, 7, 1, tzinfo=timezone.utc) - timedelta(microseconds=1))
                        for page in pages:
                            consume(page, college, sport, lines=kind == 'lines')
                    else:
                        consume(capture.get(f'{sport}-{year}-{kind}', provider, base + '/' + kind, params, key=key, bearer=True),
                                college, sport, lines=kind == 'lines')
        if sport == 'nfl':
            result = capture.get('nflverse-games', 'nflverse', 'https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv')
            if result:
                raw, observed, ref = result
                try:
                    parsed = nfl_csv(raw, years, observed, ref)
                    games.extend(parsed[0]); prices.extend(parsed[1])
                except (ValueError, TypeError, KeyError) as error:
                    capture.failures.append({'source': 'nflverse-games', 'reason': type(error).__name__})
        print(f'{sport.upper()}: source collection finished', flush=True)
    return publish_bundle(games, prices, capture, sports, years, now)


def publish_bundle(games: list[dict], prices: list[dict], capture: Capture,
                   sports: list[str], years: list[int], now: datetime, *, metadata: dict | None = None) -> dict:
    """Publish the shared file contract for HTTP and optional offline R collectors."""
    # Retain provider identities; matching across providers must be explicit, never fuzzy.
    unique = {}
    for game in games:
        old = unique.get(game['fixture_id'])
        if old and any(old[k] != game[k] for k in ('home_team', 'away_team', 'kickoff')):
            raise ValueError('Conflicting provider fixture identity')
        # Prefer the schedule response over less detailed lines/event responses.
        if old is None or 'completed' in game and 'completed' not in old:
            unique[game['fixture_id']] = game
    games = list(unique.values())
    # Providers may round date filters to milliseconds; retain one identical line
    # if the inclusive child windows overlap at that precision.
    price_keys = ('fixture_id', 'bookmaker', 'market', 'selection', 'line', 'line_kind',
                  'decimal_odds', 'timing_class', 'source_updated_at', 'snapshot_at')
    unique_prices = {}
    for price in prices:
        unique_prices.setdefault(tuple(price.get(key) for key in price_keys), price)
    prices = list(unique_prices.values())
    schedule_providers = {sport: set() for sport in sports}
    for game in games:
        schedule_providers[game['sport']].add(game['provider'])
    for source in capture.sources:
        if source.get('http_status', 200) != 200 or source.get('truncated'):
            continue
        kind = source.get('kind')
        sport = source.get('sport') or next((s for s in sports if source.get('name', '').startswith(s + '-')), None)
        provider = ('oddsapi' if kind == 'oddsapi_events' or source.get('provider') == 'oddsapi_events'
                    else 'cbbd' if kind == 'hoopr_games' else source.get('provider'))
        if sport in schedule_providers and provider in {'oddsapi', 'cbbd', 'cfbd', 'nflverse'}:
            schedule_providers[sport].add(provider)
    upcoming = [g for g in games if now < timestamp(g['kickoff']) <= now + timedelta(days=14)
                and not g.get('completed') and not g.get('start_time_tbd')
                and g.get('source_status') in {None, 'scheduled'}]
    files = {}
    for name, rows in [('fixtures', games), ('upcoming', upcoming), ('odds', prices)]:
        raw = ''.join(json.dumps(row, allow_nan=False) + '\n' for row in rows).encode()
        (capture.output / (name + '.jsonl')).write_bytes(raw)
        files[name] = {'file': name + '.jsonl', 'sha256': hashlib.sha256(raw).hexdigest(), 'rows': len(rows)}
    counts = {sport: {'fixtures': sum(g['sport'] == sport for g in games),
                     'upcoming': sum(g['sport'] == sport for g in upcoming),
                     'current_quotes': sum(p['sport'] == sport and p['timing_class'] == 'CURRENT' for p in prices),
                     'historical_snapshot_quotes': sum(p['sport'] == sport and p['timing_class'] == 'HISTORICAL_SNAPSHOT' for p in prices),
                     'historical_archive_rows': sum(p['sport'] == sport and p['timing_class'] == 'ARCHIVAL_UNTIMESTAMPED'
                                                    and timestamp(p['kickoff']) < now for p in prices),
                     'untimestamped_archive_rows': sum(p['sport'] == sport and p['timing_class'] == 'ARCHIVAL_UNTIMESTAMPED' for p in prices)} for sport in sports}
    report = {'schema_version': 1, 'captured_at': now.isoformat(), 'sports': sports, 'years': years,
              'schedule_providers': {sport: sorted(providers) for sport, providers in schedule_providers.items()},
              'sources': capture.sources, 'files': files, 'counts': counts, 'failures': capture.failures,
              'requests': capture.calls, 'status': 'partial' if capture.failures else 'complete',
              'policy': 'Untimestamped archives are research-only; no pregame availability or closing-time claim',
              'models_changed': False, 'output': str(capture.output.resolve())}
    if metadata is not None:
        report['collector'] = metadata
    temporary = capture.output / 'manifest.tmp'
    temporary.write_text(json.dumps(report, indent=2), encoding='utf-8')
    temporary.replace(capture.output / 'manifest.json')
    return report


def load_market_fixtures(now: datetime, root: Path = ROOT) -> list[dict]:
    """Read only fresh, verified schedules and timestamped current h2h quotes."""
    rows, seen, covered = [], set(), set()
    for path in sorted(root.glob('*/manifest.json'), reverse=True):
        report = json.loads(path.read_text(encoding='utf-8'))
        captured = timestamp(report.get('captured_at'))
        if not captured or not 0 <= (now - captured).total_seconds() <= 86400:
            continue
        active = {sport for sport in report['sports'] if (sport, '*') not in covered}
        if not active:
            continue
        files = {}
        for name in ('upcoming', 'odds'):
            entry = report['files'][name]
            if Path(entry['file']).name != entry['file']:
                raise ValueError('Invalid capture filename')
            raw = (path.parent / entry['file']).read_bytes()
            if hashlib.sha256(raw).hexdigest() != entry['sha256']:
                raise ValueError('Market capture checksum mismatch')
            files[name] = [json.loads(line) for line in raw.decode().splitlines() if line.strip()]
        current_by_fixture = {}
        for price in files['odds']:
            updated = timestamp(price.get('source_updated_at'))
            if (price['timing_class'] == 'CURRENT' and price['market'] == 'h2h' and updated is not None
                    and 0 <= (now - updated).total_seconds() <= 1800):
                current_by_fixture.setdefault((price['fixture_id'], price['sport']), []).append(price)
        for game in files['upcoming']:
            if game['sport'] not in SPORTS or game['sport_key'] != SPORTS[game['sport']]:
                raise ValueError('Cross-sport market capture')
            if game['sport'] not in active:
                continue
            if (game['sport'], game.get('provider', game['fixture_id'].split(':')[0])) in covered:
                continue
            if game.get('completed') or game.get('start_time_tbd') or game.get('source_status') not in {None, 'scheduled'}:
                continue
            if game['fixture_id'] in seen or not now < timestamp(game['kickoff']) < now + timedelta(days=7):
                continue
            seen.add(game['fixture_id'])
            sport = 'college-football' if game['sport'] == 'ncaaf' else game['sport']
            home, away = game['home_team'], game['away_team']
            if game.get('provider') == 'nflverse':
                from models.gridiron_sources import NFL_NAMES, NFL_RENAMES
                home = NFL_NAMES.get(NFL_RENAMES.get(home, home))
                away = NFL_NAMES.get(NFL_RENAMES.get(away, away))
                if home is None or away is None:
                    continue
            current = current_by_fixture.get((game['fixture_id'], game['sport']), [])
            rows.append({'fixture_id': game['fixture_id'], 'sport': sport, 'competition': INTEL_SPORTS[sport]['label'],
                         'home_team': home, 'away_team': away, 'kickoff': game['kickoff'],
                         'status': 'SCHEDULED', 'settlement_rule': INTEL_SPORTS[sport]['rule'],
                         'offers': [{**p, 'observed_at': p['source_updated_at']} for p in current]})
        # An R basketball capture must not erase a different provider's still-fresh
        # gridiron schedule. Empty successful captures still remove their own rows.
        coverage = report.get('schedule_providers', {sport: ['*'] for sport in report['sports']})
        covered.update((sport, provider) for sport, providers in coverage.items() for provider in providers)
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sports', nargs='+', choices=list(SPORTS), default=list(SPORTS))
    parser.add_argument('--years', nargs='+', type=int, default=[datetime.now(timezone.utc).year - 1, datetime.now(timezone.utc).year],
                        help='Season start years (basketball API ending-year labels are mapped automatically)')
    parser.add_argument('--historical-at', action='append', default=[], help='Explicit historical snapshot timestamp, including timezone')
    parser.add_argument('--max-requests', type=int, default=60)
    parser.add_argument('--markets', default='h2h,spreads,totals')
    parser.add_argument('--output-dir', type=Path)
    args = parser.parse_args()
    snapshots = [timestamp(value) for value in args.historical_at]
    if any(value is None for value in snapshots):
        parser.error('Historical snapshots require valid timezone-aware timestamps')
    try:
        report = collect(list(dict.fromkeys(args.sports)), sorted(set(args.years)), snapshots=snapshots,
                         budget=args.max_requests, output=args.output_dir, markets=args.markets)
    except (ValueError, OSError, KeyError, TypeError) as error:
        print('Market capture failed: ' + type(error).__name__, file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 1 if report['failures'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
