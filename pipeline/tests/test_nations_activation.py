"""Official updater integrity and active forecast routing."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from api.league_predictions import fixture_prediction, load_predictions
from scripts.update_nations_league import read_capture
import test_expanded_international as fixtures


class NationsActivationTests(unittest.TestCase):
    def capture(self, directory, rows):
        root = Path(directory)
        data = json.dumps(rows).encode()
        (root/'matches.json').write_bytes(data)
        manifest = {'status':'complete','collections':[{'competition_id':'2014','pagination_complete':True,'matches':len(rows)}],
            'sources':[{'filename':'matches.json','sha256':hashlib.sha256(data).hexdigest(),
                'status':'collected','matches':len(rows),'season_year':2025,'observed_at':datetime.now(timezone.utc).isoformat()}]}
        (root/'manifest.json').write_text(json.dumps(manifest),encoding='utf-8')
        return root

    def test_updater_uses_regulation_draw_instead_of_extra_time_winner(self):
        with TemporaryDirectory() as directory:
            capture = self.capture(directory,[fixtures.ExpandedInternationalTests().match()])
            rows,_,_ = read_capture(capture)
            self.assertEqual(rows[0]['result'],'draw')
            self.assertEqual((rows[0]['home_score'],rows[0]['away_score']),(2,2))

    def test_upcoming_and_live_never_become_completed_results(self):
        for status in ['UPCOMING','LIVE']:
            row = fixtures.ExpandedInternationalTests().match()
            row['status'] = status
            with TemporaryDirectory() as directory:
                rows,_,_ = read_capture(self.capture(directory,[row]))
                self.assertIsNone(rows[0]['result'])
                self.assertIsNone(rows[0]['home_score'])
                self.assertEqual(rows[0]['status'],'SCHEDULED' if status=='UPCOMING' else 'LIVE')

    def test_tampered_source_and_duplicate_id_are_rejected(self):
        row = fixtures.ExpandedInternationalTests().match()
        with TemporaryDirectory() as directory:
            root = self.capture(directory,[row])
            (root/'matches.json').write_text('[]',encoding='utf-8')
            with self.assertRaises(ValueError):
                read_capture(root)
        with TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                read_capture(self.capture(directory,[row,row]))

    def test_only_registered_nations_forecasts_become_active_and_revocation_applies(self):
        now = datetime.now(timezone.utc)
        kickoff = now+timedelta(days=1)
        row = {'match_id':1,'competition':'UEFA Nations League','home_team':'Spain','away_team':'Netherlands',
            'date':kickoff.replace(tzinfo=None)}
        candidate = {**row,'kickoff':kickoff.isoformat(),'generated_at':now.isoformat(),
            'feature_cutoff':now.isoformat(),'trained_at':(now-timedelta(days=1)).isoformat(),
            'probabilities':{'home_win':.6,'draw':.3,'away_win':.1},'winner':'home_win','active':True,
            'model_kind':'international_nations_league','activation_id':'approved','model_version':'unl-v1'}
        candidate.pop('date')
        with TemporaryDirectory() as directory:
            registry = Path(directory)/'registry.json'
            registry.write_text(json.dumps({'active':True,'competition':'UEFA Nations League',
                'activation_id':'approved','model_version':'unl-v1'}),encoding='utf-8')
            with patch('api.league_predictions.NATIONS_REGISTRY',registry):
                self.assertTrue(fixture_prediction(row,{1:candidate},now)['active'])
                self.assertFalse(fixture_prediction(row,{1:{**candidate,'activation_id':'other'}},now)['active'])
                registry.write_text('{"active":false}',encoding='utf-8')
                self.assertFalse(fixture_prediction(row,{1:candidate},now)['active'])

    def test_nations_snapshot_merges_without_replacing_domestic_snapshot(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            base,nations,registry = [root/name for name in ['base.json','nations.json','registry.json']]
            base.write_text(json.dumps({'schema_version':1,'predictions':[{'match_id':7}]}),encoding='utf-8')
            candidate = {'match_id':8,'active':True,'competition':'UEFA Nations League','activation_id':'yes',
                'model_version':'v1','model_kind':'international_nations_league'}
            nations.write_text(json.dumps({'schema_version':1,'predictions':[candidate]}),encoding='utf-8')
            registry.write_text(json.dumps({'active':True,'competition':'UEFA Nations League',
                'activation_id':'yes','model_version':'v1'}),encoding='utf-8')
            with patch('api.league_predictions.DEFAULT_SNAPSHOT',base), patch('api.league_predictions.NATIONS_SNAPSHOT',nations), patch('api.league_predictions.NATIONS_REGISTRY',registry):
                self.assertEqual(set(load_predictions(base)),{7,8})
