import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from etl.incremental import run_checkpointed


class IncrementalTests(unittest.TestCase):
    def test_incremental_mode_never_accepts_partial_json_sources(self):
        from etl.transform import (
            normalize_football_data_org_matches,
            normalize_the_odds_api_odds,
        )
        from etl.transform_nba_odds import normalize_nba_odds, normalize_nba_scores
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ', {'FH_INCREMENTAL_TRANSFORM': 'true'}):
            path = Path(directory) / 'capture.json'
            path.write_text('{broken')
            for normalize in (normalize_football_data_org_matches, normalize_the_odds_api_odds,
                              normalize_nba_odds, normalize_nba_scores):
                with self.subTest(normalize=normalize.__name__), self.assertRaises(ValueError):
                    normalize([path])

    def test_content_changes_missing_outputs_and_version_invalidate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, output, checkpoint = [root / name for name in ('input', 'output', 'checkpoint.json')]
            source.write_text('one')
            calls = []

            def action():
                calls.append(1)
                output.write_text(source.read_text())

            def run(version='v1'):
                return run_checkpointed(checkpoint, lambda: [source], lambda: [output] if output.exists() else [], action, version)

            self.assertTrue(run())
            self.assertFalse(run())
            # Same length, changed bytes must invalidate (mtime/size is insufficient).
            source.write_text('two')
            self.assertTrue(run())
            self.assertFalse(run())
            output.write_text('bad')
            self.assertTrue(run())
            output.unlink()
            self.assertTrue(run())
            self.assertTrue(run('v2'))
            # The v2 no-op did not produce a new verified checkpoint.
            self.assertEqual(len(calls), 5)

    def test_failure_and_input_changes_during_run_never_advance_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, output, checkpoint = [root / name for name in ('input', 'output', 'checkpoint.json')]
            source.write_text('one')

            def action():
                output.write_text('partial')
                raise RuntimeError('interrupted')

            with self.assertRaises(RuntimeError):
                run_checkpointed(checkpoint, lambda: [source], list, action, 'v1')
            self.assertFalse(checkpoint.exists())

            def racing_action():
                output.write_text('result')
                source.write_text('changed')

            run_checkpointed(checkpoint, lambda: [source], lambda: [output], racing_action, 'v1')
            self.assertFalse(checkpoint.exists())
