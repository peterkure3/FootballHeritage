"""Scope, odds timing, archive separation and bounded collection contracts."""
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from etl.fetch_sport_market_data import (Capture, american, college, collect, fixture,
                                       load_market_fixtures, nfl_csv, odds_api, offer)

NOW = datetime(2026, 11, 8, 12, tzinfo=timezone.utc)


def event(sport='basketball_ncaab', **changes):
    return {'id': 'one', 'sport_key': sport, 'home_team': 'Home', 'away_team': 'Away',
            'commence_time': (NOW + timedelta(days=1)).isoformat(), 'bookmakers': [{'key': 'testbook',
            'last_update': NOW.isoformat(), 'markets': [{'key': 'h2h', 'outcomes': [
                {'name': 'Home', 'price': 1.8}, {'name': 'Away', 'price': 2.2}]}]}], **changes}


class SportMarketTests(unittest.TestCase):
    def test_scope_complete_pairs_and_freshness(self):
        games, prices = odds_api([event()], 'ncaab', NOW, 'raw')
        self.assertEqual(len(games), 1)
        self.assertEqual(len(prices), 2)
        self.assertTrue(all(p['timing_class'] == 'CURRENT' for p in prices))
        with self.assertRaisesRegex(ValueError, 'Cross-sport'):
            odds_api([event('basketball_wnba')], 'ncaab', NOW, 'raw')
        old = event()
        old['bookmakers'][0]['last_update'] = (NOW - timedelta(hours=1)).isoformat()
        self.assertEqual(odds_api([old], 'ncaab', NOW, 'raw')[1], [])
        old['bookmakers'][0]['last_update'] = (NOW + timedelta(seconds=1)).isoformat()
        self.assertEqual(odds_api([old], 'ncaab', NOW, 'raw')[1], [])
        incomplete = event()
        incomplete['bookmakers'][0]['markets'][0]['outcomes'].pop()
        self.assertEqual(odds_api([incomplete], 'ncaab', NOW, 'raw')[1], [])
        self.assertEqual(odds_api([event(commence_time=(NOW - timedelta(hours=1)).isoformat())], 'ncaab', NOW, 'raw'), ([], []))

    def test_historical_quotes_use_actual_snapshot_and_never_become_current(self):
        past = NOW - timedelta(days=365)
        original = event(commence_time=(past + timedelta(days=1)).isoformat())
        original['bookmakers'][0]['last_update'] = past.isoformat()
        _, prices = odds_api([original], 'ncaab', NOW, 'raw', snapshot=past)
        self.assertEqual(len(prices), 2)
        self.assertEqual(prices[0]['snapshot_at'], past.isoformat())
        self.assertEqual(prices[0]['observed_at'], NOW.isoformat())
        self.assertEqual(prices[0]['timing_class'], 'HISTORICAL_SNAPSHOT')
        self.assertEqual(odds_api([original], 'ncaab', NOW, 'raw')[1], [])

    def test_college_opening_lines_have_no_invented_prices_or_timestamps(self):
        payload = [{'id': 1, 'homeTeam': 'Home', 'awayTeam': 'Away', 'startDate': NOW.isoformat(),
                    'homeClassification': 'fbs', 'awayClassification': 'fcs',
                    'lines': [{'provider': 'book', 'homeMoneyline': -150, 'awayMoneyline': 120,
                               'spread': -3, 'spreadOpen': 0, 'overUnder': 42.5}]}]
        _, prices = college(payload, 'ncaaf', NOW, 'raw', lines=True)
        self.assertEqual(len(prices), 5)
        self.assertTrue(all(not p['pregame_timestamp_verified'] for p in prices))
        self.assertTrue(all(p['source_updated_at'] is None for p in prices))
        spread = next(p for p in prices if p['line_kind'] == 'OPENING')
        self.assertEqual(spread['line'], 0)
        self.assertIsNone(spread['decimal_odds'])
        payload[0]['homeClassification'] = 'fcs'
        self.assertEqual(college(payload, 'ncaaf', NOW, 'raw', lines=True), ([], []))
        with self.assertRaisesRegex(ValueError, '3000-game cap'):
            college([{}] * 3000, 'ncaab', NOW, 'raw')

    def test_nfl_timezone_spread_sign_and_archive_timing(self):
        output = io.StringIO()
        fields = ['game_id', 'gameday', 'gametime', 'home_team', 'away_team', 'season', 'home_moneyline',
                  'spread_line', 'game_type', 'home_spread_odds', 'away_spread_odds']
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        writer.writerow(dict(zip(fields, ['test', '2026-11-08', '13:00', 'H', 'A', 2026, -150, 3.5, 'REG', -110, -110])))
        games, prices = nfl_csv(output.getvalue().encode(), [2026], NOW, 'raw')
        self.assertEqual(games[0]['kickoff'], '2026-11-08T18:00:00+00:00')
        self.assertEqual(next(p['line'] for p in prices if p['market'] == 'spreads' and p['selection'] == 'home_win'), -3.5)
        self.assertTrue(all(p['timing_class'] == 'ARCHIVAL_UNTIMESTAMPED' for p in prices))
        self.assertAlmostEqual(american(-150), 5 / 3)
        self.assertIsNone(american(0))
        self.assertIsNone(american(float('nan')))

    @patch('etl.fetch_sport_market_data.time.sleep')
    @patch('etl.fetch_sport_market_data.requests.get')
    def test_credentials_redacted_and_access_failures_not_retried(self, get, _sleep):
        get.return_value = Mock(status_code=401, content=b'{"message":"secret"}', headers={})
        with TemporaryDirectory() as folder:
            capture = Capture(Path(folder) / 'run', 2)
            self.assertIsNone(capture.get('one', 'provider', 'https://example.org', key='secret'))
            self.assertIsNone(capture.get('two', 'provider', 'https://example.org', key='secret'))
            self.assertEqual(get.call_count, 1)
            self.assertNotIn('secret', (capture.output / 'one.raw').read_text())
            self.assertNotIn('secret', json.dumps(capture.sources))

    @patch('etl.fetch_sport_market_data.time.sleep')
    def test_basketball_row_cap_bisects_and_maps_both_boundaries(self, _sleep):
        with TemporaryDirectory() as folder:
            capture = Capture(Path(folder) / 'run', 5)
            capture.get = Mock(side_effect=[(json.dumps([{}] * 3000).encode(), NOW, 'cap'),
                                           (b'[]', NOW, 'left'), (b'[]', NOW, 'right')])
            pages = capture.basketball_pages('games', 'https://example.org', 2027, 'key', NOW, NOW + timedelta(days=20))
            self.assertEqual([p[2] for p in pages], ['left', 'right'])
            left = capture.get.call_args_list[1].args[3]
            right = capture.get.call_args_list[2].args[3]
            self.assertEqual(datetime.fromisoformat(left['endDateRange']) + timedelta(microseconds=1),
                             datetime.fromisoformat(right['startDateRange']))

    @patch('etl.fetch_sport_market_data.Capture.get')
    def test_bundle_live_loader_excludes_archives_and_checks_hashes(self, get):
        now = datetime.now(timezone.utc)
        future = event(commence_time=(now + timedelta(days=1)).isoformat())
        future['bookmakers'][0]['last_update'] = now.isoformat()
        def response(name, *_args, **_kwargs):
            data = [future] if name.endswith('-odds') else [{**future, 'bookmakers': []}] if name.endswith('-events') else []
            return json.dumps(data).encode(), now, 'source.raw'
        get.side_effect = response
        with TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.dict('os.environ', {'CBBD_API_KEY': 'test'}):
                report = collect(['ncaab'], [2026], output=root / 'run', budget=10)
            self.assertEqual(report['counts']['ncaab']['current_quotes'], 2)
            rows = load_market_fixtures(now + timedelta(seconds=2), root)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['sport'], 'ncaab')
            self.assertEqual(len(rows[0]['offers']), 2)
            path = root / 'run/odds.jsonl'
            archive = {**json.loads(path.read_text().splitlines()[0]), 'timing_class': 'ARCHIVAL_UNTIMESTAMPED'}
            path.write_text(path.read_text() + json.dumps(archive) + '\n')
            manifest = root / 'run/manifest.json'
            saved = json.loads(manifest.read_text())
            saved['files']['odds']['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
            manifest.write_text(json.dumps(saved))
            self.assertEqual(len(load_market_fixtures(now + timedelta(seconds=2), root)[0]['offers']), 2)
            with patch('etl.betting_intel.RAW_DATA_DIR', root / 'empty'), patch('etl.fetch_sport_market_data.load_market_fixtures', return_value=rows):
                from etl.betting_intel import load_raw
                self.assertEqual(load_raw(now), rows)
            (root / 'run/odds.jsonl').write_text('tampered')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                load_market_fixtures(now + timedelta(seconds=2), root)

    def test_newer_empty_capture_does_not_resurrect_removed_fixtures(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            g = fixture('ncaab', 'provider', '1', 'Home', 'Away', NOW + timedelta(days=1), NOW, 'raw')
            for run, games, captured in [('a', [g], NOW - timedelta(minutes=1)), ('b', [], NOW)]:
                directory = root / run
                directory.mkdir()
                files = {}
                for name, rows in [('upcoming', games), ('odds', [])]:
                    raw = ''.join(json.dumps(row) + '\n' for row in rows).encode()
                    (directory / (name + '.jsonl')).write_bytes(raw)
                    files[name] = {'file': name + '.jsonl', 'sha256': hashlib.sha256(raw).hexdigest()}
                (directory / 'manifest.json').write_text(json.dumps({'sports': ['ncaab'], 'captured_at': captured.isoformat(), 'files': files}))
            self.assertEqual(load_market_fixtures(NOW + timedelta(seconds=1), root), [])

    def test_invalid_options_make_no_requests(self):
        with patch('etl.fetch_sport_market_data.requests.get') as get:
            with self.assertRaises(ValueError):
                collect(['wnba'], [2026])
            with self.assertRaises(ValueError):
                collect(['ncaab'], [2026], snapshots=[datetime(2020, 1, 1)])
            get.assert_not_called()

    def test_empty_provider_refresh_preserves_other_fresh_schedule_sources(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            game = fixture('ncaab', 'cbbd', '1', 'Home', 'Away', NOW + timedelta(days=1), NOW, 'raw')
            other = {**game, 'fixture_id': 'oddsapi:2', 'provider': 'oddsapi'}
            for run, games, coverage in [('a', [game, other], ['cbbd', 'oddsapi']), ('b', [], ['oddsapi'])]:
                directory = root / run
                directory.mkdir()
                files = {}
                for name, rows in [('upcoming', games), ('odds', [])]:
                    raw = ''.join(json.dumps(row) + '\n' for row in rows).encode()
                    (directory / (name + '.jsonl')).write_bytes(raw)
                    files[name] = {'file': name + '.jsonl', 'sha256': hashlib.sha256(raw).hexdigest()}
                (directory / 'manifest.json').write_text(json.dumps({'sports': ['ncaab'], 'captured_at': NOW.isoformat(),
                    'schedule_providers': {'ncaab': coverage}, 'files': files}))
            rows = load_market_fixtures(NOW + timedelta(seconds=1), root)
            self.assertEqual([row['fixture_id'] for row in rows], ['cbbd:1'])
