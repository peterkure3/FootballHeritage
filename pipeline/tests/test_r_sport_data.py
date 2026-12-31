"""R outcome/schema bridge checks without R or provider credentials in CI."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from etl.fetch_r_sport_data import R_ROOT, college_rows, import_capture, odds_events
from etl.fetch_sport_market_data import college, load_market_fixtures

NOW = datetime.now(timezone.utc) - timedelta(seconds=10)


def outcome(name='Home', **changes):
    return {'id': 'one', 'sport_key': 'basketball_ncaab', 'home_team': 'Home', 'away_team': 'Away',
            'commence_time': (NOW + timedelta(days=1)).isoformat(), 'bookmaker_key': 'book',
            'bookmaker_last_update': NOW.isoformat(), 'market_key': 'h2h', 'market_last_update': NOW.isoformat(),
            'outcomes_name': name, 'outcomes_price': 1.9, 'outcomes_point': None, **changes}


class RBridgeTests(unittest.TestCase):
    def test_long_odds_pairs_and_free_events_are_normalized(self):
        games, prices = odds_events([outcome(), outcome('Away')], 'ncaab', NOW, 'raw')
        self.assertEqual(len(games), 1)
        self.assertEqual(len(prices), 2)
        self.assertTrue(all(row['timing_class'] == 'CURRENT' for row in prices))
        self.assertEqual(odds_events([outcome()], 'ncaab', NOW, 'raw')[1], [])
        event = {k: v for k, v in outcome().items() if k in {'id', 'sport_key', 'commence_time', 'home_team', 'away_team'}}
        self.assertEqual(len(odds_events([event], 'ncaab', NOW, 'raw')[0]), 1)
        with self.assertRaisesRegex(ValueError, 'Cross-sport'):
            odds_events([outcome(sport_key='americanfootball_nfl')], 'ncaab', NOW, 'raw')
        with self.assertRaisesRegex(ValueError, 'Conflicting'):
            odds_events([outcome(), outcome('Away', home_team='Other')], 'ncaab', NOW, 'raw')

    def test_historical_rows_keep_actual_snapshot_and_retrieval_time_separate(self):
        past = NOW - timedelta(days=365)
        args = {'timestamp': past.isoformat(), 'commence_time': (past + timedelta(hours=2)).isoformat(),
                'market_last_update': past.isoformat(), 'bookmaker_last_update': past.isoformat()}
        _, prices = odds_events([outcome(**args), outcome('Away', **args)], 'ncaab', NOW, 'raw', past)
        self.assertEqual(len(prices), 2)
        self.assertEqual(prices[0]['snapshot_at'], past.isoformat())
        self.assertEqual(prices[0]['observed_at'], NOW.isoformat())
        self.assertEqual(prices[0]['timing_class'], 'HISTORICAL_SNAPSHOT')
        with self.assertRaisesRegex(ValueError, 'historical snapshot'):
            odds_events([outcome(timestamp=NOW.isoformat())], 'ncaab', NOW, 'raw', past)

    def test_cbbd_nested_lines_and_zero_spread_preserve_archival_status(self):
        row = {'game_id': 12, 'start_date': NOW.isoformat(), 'home_team': 'Home', 'away_team': 'Away',
               'lines': [{'provider': 'book', 'spread': 0, 'overUnder': 145.5, 'homeMoneyline': -110, 'awayMoneyline': -110}]}
        games, prices = college(college_rows([row]), 'ncaab', NOW, 'raw', lines=True)
        self.assertEqual(games[0]['fixture_id'], 'cbbd:12')
        self.assertTrue(all(p['timing_class'] == 'ARCHIVAL_UNTIMESTAMPED' for p in prices))
        self.assertEqual(next(p['line'] for p in prices if p['market'] == 'spreads'), 0)
        with self.assertRaisesRegex(ValueError, 'nested R line'):
            college_rows([{**row, 'lines': 'invalid'}])

    def test_import_hashes_versions_and_live_loader_connection(self):
        with TemporaryDirectory() as folder:
            output = Path(folder) / 'run'
            exports = output / 'r_exports'
            exports.mkdir(parents=True)
            rows = [outcome(), outcome('Away')]
            raw = ''.join(json.dumps(row) + '\n' for row in rows).encode()
            path = exports / 'odds.jsonl'
            path.write_bytes(raw)
            pins = json.loads((R_ROOT / 'packages.json').read_text())['packages']
            manifest = {'schema_version': 1, 'captured_at': NOW.isoformat(), 'R_version': 'test', 'package_calls': 1,
                        'packages': [{'package': name, 'version': pin['version'], 'sha': pin['sha']} for name, pin in pins.items()],
                        'artifacts': [{'file': path.name, 'kind': 'oddsapi_odds', 'sport': 'ncaab', 'package': 'oddsapiR',
                                       'sha256': hashlib.sha256(raw).hexdigest(), 'rows': 2, 'observed_at': NOW.isoformat()}], 'failures': []}
            report_path = exports / 'manifest.json'
            report_path.write_text(json.dumps(manifest))
            report = import_capture(output, ['ncaab'], [2026])
            self.assertEqual(report['counts']['ncaab']['current_quotes'], 2)
            self.assertEqual(len(load_market_fixtures(datetime.now(timezone.utc), Path(folder))), 1)
            manifest['packages'][0]['sha'] = 'wrong'
            report_path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, 'revision mismatch'):
                import_capture(output, ['ncaab'], [2026])
            manifest['packages'][0]['sha'] = next(iter(pins.values()))['sha']
            report_path.write_text(json.dumps(manifest))
            path.write_text('tampered')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                import_capture(output, ['ncaab'], [2026])
