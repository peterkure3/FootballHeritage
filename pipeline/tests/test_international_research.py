"""Causal international features and isolated Nations League evaluation periods."""
import unittest

import numpy as np
import pandas as pd

from models.international_research import InternationalState, build_features, prepare_archive, research_splits


class InternationalResearchTests(unittest.TestCase):
    def archive_row(self, **changes):
        return {'date':'2024-10-10','home_team':'England','away_team':'Greece',
                'home_score':1,'away_score':2,'tournament':'UEFA Nations League', 'neutral':False, **changes}

    def test_awards_knockouts_and_other_competitions_excluded(self):
        rows = [self.archive_row(), self.archive_row(date='2024-11-15',home_team='Romania',away_team='Kosovo'),
                self.archive_row(date='2025-06-05'), self.archive_row(tournament='FIFA World Cup')]
        history = prepare_archive(pd.DataFrame(rows),pd.DataFrame(columns=['date','home_team','away_team']),pd.Timestamp('2026-01-01',tz='UTC'))
        self.assertEqual(len(history),1)

    def test_shootouts_and_future_matches_excluded(self):
        rows = pd.DataFrame([self.archive_row(),self.archive_row(date='2026-10-10')])
        shootouts = pd.DataFrame([{'date':'2024-10-10','home_team':'England','away_team':'Greece'}])
        with self.assertRaisesRegex(ValueError,'No valid football'):
            prepare_archive(rows,shootouts,pd.Timestamp('2026-01-01',tz='UTC'))

    def test_unknown_venue_is_rejected(self):
        with self.assertRaisesRegex(ValueError,'neutral'):
            prepare_archive(pd.DataFrame([self.archive_row(neutral='unknown')]),pd.DataFrame(columns=['date','home_team','away_team']),pd.Timestamp('2026-01-01',tz='UTC'))

    def test_neutral_elo_has_no_home_advantage(self):
        state = InternationalState()
        self.assertEqual(state.vector('England','Greece',True)['home_expected'],.5)
        self.assertGreater(state.vector('England','Greece',False)['home_expected'],.5)
        state.update({'home_key':'england','away_key':'greece','home_score':0,'away_score':0,'result':'draw','neutral':True})
        self.assertEqual(state.elo['england'],1500)
        self.assertEqual(state.elo['greece'],1500)

    def test_same_day_and_future_scores_cannot_change_earlier_features(self):
        rows = pd.DataFrame([self.archive_row(),self.archive_row(home_team='Greece',away_team='England'),
                             self.archive_row(date='2024-10-11')])
        history = prepare_archive(rows,pd.DataFrame(columns=['date','home_team','away_team']),pd.Timestamp('2026-01-01',tz='UTC'))
        before,_ = build_features(history)
        history.loc[history.date.eq(pd.Timestamp('2024-10-10',tz='UTC')),'home_score'] = 9
        history.loc[history.date.eq(pd.Timestamp('2024-10-10',tz='UTC')),'result'] = 'home_win'
        after,_ = build_features(history)
        np.testing.assert_allclose(before.iloc[:2],after.iloc[:2])
        self.assertFalse(np.array_equal(before.iloc[2],after.iloc[2]))

    def test_test_period_is_nations_only_and_after_calibration(self):
        fixtures = pd.DataFrame({'date':pd.to_datetime(['2021-10-01','2022-10-01','2024-09-01','2024-11-01','2024-11-02'],utc=True),
                                 'competition':['INT_FRIENDLY','UNL','UNL','UNL','INT_FRIENDLY']})
        splits = research_splits(fixtures)
        self.assertEqual(splits['test'].tolist(),[3])
        self.assertEqual(splits['calibration'].tolist(),[2])
        self.assertLess(fixtures.iloc[splits['tune']].date.max(),fixtures.iloc[splits['calibration']].date.min())
        self.assertLess(fixtures.iloc[splits['development']].date.max(),fixtures.iloc[splits['calibration']].date.min())


if __name__ == '__main__':
    unittest.main()
