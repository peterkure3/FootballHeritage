"""Capture integrity and training isolation without the optional scraping runtime."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from models.nations_league_data import load_capture, load_history


class NationsLeagueDataTests(unittest.TestCase):
    def capture(self, root: Path, rows: list[dict]) -> Path:
        path = root/'capture'
        path.mkdir()
        raw = json.dumps({'events': rows, 'odds': [], 'player_context': []}).encode()
        (path/'dataset.json').write_bytes(raw)
        (path/'manifest.json').write_text(json.dumps({'schema_version': 1, 'competition': 'UNL',
            'status': 'complete', 'dataset_sha256': hashlib.sha256(raw).hexdigest()}), encoding='utf-8')
        return path

    def row(self, **changes) -> dict:
        return {'date':'2024-10-10T18:45:00+00:00','home_team':'England','away_team':'Greece',
                'home_score':1,'away_score':2,'status':'FINISHED','competition':'UNL',
                'data_source':'oddsportal:nations-league', **changes}

    def test_tampered_dataset_rejected(self):
        with TemporaryDirectory() as tmp:
            path = self.capture(Path(tmp), [self.row()])
            (path/'dataset.json').write_text('{}')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                load_capture(path)

    def test_conflicting_results_cannot_be_silently_deduplicated(self):
        with TemporaryDirectory() as tmp:
            self.capture(Path(tmp), [self.row(), self.row(home_score=3)])
            with self.assertRaisesRegex(ValueError, 'conflicting results'):
                load_history(Path(tmp))

    def test_unfinished_captures_are_not_training_data(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'failed'
            path.mkdir()
            (path/'manifest.json').write_text(json.dumps({'status':'captured'}))
            self.assertTrue(load_history(Path(tmp)).empty)

    def test_training_only_completed_nations_matches(self):
        with TemporaryDirectory() as tmp:
            self.capture(Path(tmp), [self.row(), self.row(status='UNVERIFIED'), self.row(competition='CL')])
            history = load_history(Path(tmp))
            self.assertEqual(len(history), 1)
            self.assertEqual(history.iloc[0].result, 'away_win')
            self.assertEqual(history.iloc[0].competition, 'UNL')


if __name__ == '__main__':
    unittest.main()
