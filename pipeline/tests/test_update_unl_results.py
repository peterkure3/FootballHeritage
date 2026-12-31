"""Manual updater: regulation scores, fixture scope and source integrity."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from etl.update_unl_results import identity, load_capture, normalize


class ManualUNLResultsTests(unittest.TestCase):
    def match(self):
        return {'id':'2043060','seasonYear':2025,'status':'FINISHED',
            'competition':{'id':'2014','sex':'MALE','age':'ADULT','teamCategory':'NATIONAL','sportsType':'FOOTBALL'},
            'homeTeam':{'internationalName':'Spain','countryCode':'ESP','teamTypeDetail':'NATIONAL_MEN_TEAM_A'},
            'awayTeam':{'internationalName':'Netherlands','countryCode':'NED','teamTypeDetail':'NATIONAL_MEN_TEAM_A'},
            'kickOffTime':{'dateTime':'2025-03-23T19:45:00Z'},'stadium':{'countryCode':'ESP'},
            'round':{'mode':'KNOCK_OUT'},'score':{'regular':{'home':2,'away':2},'total':{'home':3,'away':3}}}

    def test_regulation_draw_stays_draw_after_extra_time(self):
        row,reason = normalize(self.match(),2025,'2026-11-17T00:00:00Z')
        self.assertEqual(reason,'accepted')
        self.assertEqual(row['result'],'draw')
        self.assertEqual(row['home_score'],2)

    def test_live_and_upcoming_scores_never_settle(self):
        for status in ['LIVE','UPCOMING']:
            raw = self.match()
            raw['status'] = status
            self.assertEqual(normalize(raw,2025,'2026-11-17T00:00:00Z'),(None,'not_finished'))

    def test_invalid_scores_and_missing_kickoff_are_excluded(self):
        for value in [True,-1,None]:
            raw = self.match()
            raw['score']['regular']['home'] = value
            self.assertEqual(normalize(raw,2025,'2026-11-17T00:00:00Z')[1],'unknown_regulation_score')
        raw = self.match()
        raw['kickOffTime'] = None
        self.assertEqual(normalize(raw,2025,'2026-11-17T00:00:00Z')[1],'missing_kickoff')

    def test_cross_competition_and_wrong_edition_are_rejected(self):
        raw = self.match()
        raw['competition']['id'] = '17'
        with self.assertRaises(ValueError):
            normalize(raw,2025,'2026-11-17T00:00:00Z')
        with self.assertRaises(ValueError):
            normalize(self.match(),2027,'2026-11-17T00:00:00Z')

    def test_administrative_awards_are_excluded(self):
        for date,home,away in [('2020-11-15','Romania','Norway'),('2020-11-17','Switzerland','Ukraine'),('2024-11-15','Romania','Kosovo')]:
            raw = self.match()
            raw['homeTeam']['internationalName'] = home
            raw['awayTeam']['internationalName'] = away
            raw['kickOffTime']['dateTime'] = date+'T19:45:00Z'
            self.assertEqual(normalize(raw,2025,'2026-11-17T00:00:00Z')[1],'administrative_forfeit')

    def test_known_country_aliases_share_fixture_identity(self):
        self.assertEqual(identity('2026-11-17','Czechia','Turkey'),
                         identity('2026-11-17','Czech Republic','Türkiye'))

    def test_modified_and_stale_captures_are_rejected(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            data = json.dumps({'results':[{'date':'2026-11-16','home_team':'Spain','away_team':'Netherlands'}]}).encode()
            (root/'results.json').write_bytes(data)
            manifest = {'status':'complete','results_sha256':hashlib.sha256(data).hexdigest(),
                'sources':[{'observed_at':(datetime.now(timezone.utc)-timedelta(days=2)).isoformat()}]}
            (root/'manifest.json').write_text(json.dumps(manifest),encoding='utf-8')
            with self.assertRaises(ValueError):
                load_capture(root)
            manifest['sources'][0]['observed_at'] = datetime.now(timezone.utc).isoformat()
            (root/'manifest.json').write_text(json.dumps(manifest),encoding='utf-8')
            (root/'results.json').write_text('{}',encoding='utf-8')
            with self.assertRaises(ValueError):
                load_capture(root)
