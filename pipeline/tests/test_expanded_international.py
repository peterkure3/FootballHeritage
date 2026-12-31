"""Official regulation scores, requested seasons and current-season fitting exclusion."""
from copy import deepcopy
import unittest

import pandas as pd

from etl.fetch_uefa_history import retained_match
from models.expanded_international import annual_season, expanded_splits, normalize_official


class ExpandedInternationalTests(unittest.TestCase):
    def match(self):
        return {'id':'2043060','seasonYear':'2025','status':'FINISHED',
            'competition':{'id':'2014','code':'UNL','sex':'MALE','age':'ADULT','teamCategory':'NATIONAL','sportsType':'FOOTBALL'},
            'homeTeam':{'internationalName':'Spain','countryCode':'ESP','teamTypeDetail':'NATIONAL_MEN_TEAM_A'},
            'awayTeam':{'internationalName':'Netherlands','countryCode':'NED','teamTypeDetail':'NATIONAL_MEN_TEAM_A'},
            'kickOffTime':{'dateTime':'2025-03-23T19:45:00Z'},'fullTimeAt':'2025-03-23T22:28:00Z',
            'score':{'regular':{'home':2,'away':2},'total':{'home':3,'away':3},'penalty':{'home':5,'away':4}},
            'stadium':{'countryCode':'ESP'},'round':{'mode':'KNOCK_OUT'}}

    def test_regulation_draw_is_not_changed_by_extra_time_or_penalties(self):
        row,reason = normalize_official(self.match(),'2026-11-16T12:00:00Z',{})
        self.assertEqual(reason,'accepted')
        self.assertEqual((row['home_score'],row['away_score']),(2,2))
        self.assertTrue(row['extra_time_changed_score'])
        self.assertFalse(row['is_group_phase'])

    def test_all_three_known_forfeits_are_excluded(self):
        for date,home,away in [('2020-11-15','Romania','Norway'),('2020-11-17','Switzerland','Ukraine'),('2024-11-15','Romania','Kosovo')]:
            match = self.match()
            match['homeTeam']['internationalName'] = home
            match['awayTeam']['internationalName'] = away
            match['kickOffTime']['dateTime'] = date+'T19:45:00Z'
            _,reason = normalize_official(match,'2026-11-16T12:00:00Z',{})
            self.assertEqual(reason,'administrative_forfeit')

    def test_unplayed_wrong_gender_and_unknown_regulation_scores_are_excluded(self):
        for field,value,reason in [('status','SCHEDULED','not_a_completed_match'),('score',{},'unverified_regulation_score')]:
            match = self.match()
            match[field] = value
            self.assertEqual(normalize_official(match,'2026-11-16T12:00:00Z',{})[1],reason)
        match = self.match()
        match['competition']['sex'] = 'FEMALE'
        self.assertEqual(normalize_official(match,'2026-11-16T12:00:00Z',{})[1],'outside_adult_men_national_scope')

    def test_boolean_or_negative_regulation_goals_rejected(self):
        for bad in [True,-1]:
            match = self.match()
            match['score']['regular']['home'] = bad
            self.assertEqual(normalize_official(match,'2026-11-16T12:00:00Z',{})[1],'unverified_regulation_score')

    def test_explicit_archive_venue_flag_used_only_with_matching_total_score(self):
        secondary = {('2025-03-23','Spain','Netherlands'):{'scores':(3,3),'neutral':True}}
        row,_ = normalize_official(self.match(),'2026-11-16T12:00:00Z',secondary)
        self.assertTrue(row['neutral'])
        secondary[('2025-03-23','Spain','Netherlands')]['scores'] = (9,0)
        row,_ = normalize_official(self.match(),'2026-11-16T12:00:00Z',secondary)
        self.assertFalse(row['neutral'])
        self.assertFalse(row['secondary_score_agreement'])

    def test_annual_season_boundary_and_eight_season_fitting_window(self):
        self.assertEqual(annual_season('2026-06-30'),'2025/2026')
        self.assertEqual(annual_season('2026-07-01'),'2026/2027')
        dates = pd.to_datetime(['2018-06-30','2018-07-01','2024-12-31','2025-01-01','2025-10-01','2026-06-30','2026-07-01'],utc=True)
        frame = pd.DataFrame({'date':dates,'competition':'UNL','is_group_phase':True})
        split = expanded_splits(frame)
        self.assertEqual(split['train'].tolist(),[1,2])
        self.assertEqual(split['tune'].tolist(),[3])
        self.assertEqual(split['calibration'].tolist(),[4,5])
        self.assertEqual(split['test'].tolist(),[6])
        for name in ['train','tune','development','calibration']:
            self.assertNotIn(6,split[name])

    def test_collection_retains_no_player_profiles_or_birth_dates(self):
        raw = self.match()
        raw['playerEvents'] = {'goals':[{'player':{'birthDate':'1990-01-01'}}]}
        raw['referees'] = [{'birthDate':'1980-01-01'}]
        row = retained_match(raw)
        self.assertNotIn('playerEvents',row)
        self.assertNotIn('referees',row)
        self.assertNotIn('birthDate',str(row))
