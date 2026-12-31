"""Prospective boundaries, immutable decisions and preregistered accuracy cohort."""
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

from models.nations_trial import POLICY, eligibility, freeze, neutral_flag, read_frozen, summarize_entries, history_state, settle
from models.paper_trial import result_key
from models.data import canonical_matches


class NationsTrialTests(unittest.TestCase):
    def test_first_forecast_is_never_replaced(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'forecast.json'
            freeze(path,{'winner':'home_win','selected':False})
            freeze(path,{'winner':'away_win','selected':True})
            self.assertEqual(read_frozen(path),{'winner':'home_win','selected':False})

    def test_modified_ledger_is_rejected(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'forecast.json'
            freeze(path,{'winner':'home_win'})
            path.write_text(path.read_text().replace('home_win','away_win'))
            with self.assertRaisesRegex(ValueError,'checksum'):
                read_frozen(path)

    def test_neutral_venue_must_be_known(self):
        self.assertFalse(neutral_flag('Ireland','Ireland'))
        self.assertTrue(neutral_flag('Ukraine','Poland'))
        self.assertIsNone(neutral_flag('England','Europe'))
        self.assertIsNone(neutral_flag('Unknown','England'))

    def test_pregame_freshness_corroboration_and_group_phase_gates(self):
        now = pd.Timestamp('2026-11-16T10:00:00Z')
        row = {'home_team':'England','away_team':'Greece','date':'2026-11-16T19:45:00Z',
               'observed_at':now.isoformat(),'venue_country':'England','stage':' - League A'}
        protocol = {'frozen_at':'2026-11-16T09:00:00Z'}
        history = pd.DataFrame([{'date':now-pd.Timedelta(days=i+1),'home_key':'england','away_key':'greece'} for i in range(5)])
        corroborated = {result_key('England','Greece',row['date'])}
        self.assertIsNone(eligibility(row,corroborated,history,set(),protocol,now))
        self.assertEqual(eligibility(row,set(),history,set(),protocol,now),'fixture_not_corroborated')
        for changes in [{'date':now.isoformat()}, {'observed_at':(now-pd.Timedelta(hours=1)).isoformat()},
                        {'observed_at':(now+pd.Timedelta(seconds=1)).isoformat()},
                        {'stage':' - Final'},{'venue_country':'Europe'}]:
            self.assertIsNotNone(eligibility(row|changes,corroborated,history,set(),protocol,now))
        self.assertEqual(eligibility(row,corroborated,history,{'england'},protocol,now),'unverified_recent_result_or_venue')

    def entries(self, days=20):
        entries,observed = [],{}
        start = pd.Timestamp('2028-09-01T18:45:00Z')
        for day in range(days):
            for game in range(5):
                identifier = f'{day}-{game}'
                kickoff = (start+pd.Timedelta(days=day)).isoformat()
                entry = {'forecast':{'fixture_id':identifier,'kickoff':kickoff,'selected':True},'settlement':{'correct':True}}
                entries.append(entry)
                observed[identifier] = kickoff
        return entries,observed

    def test_small_samples_do_not_pass_even_at_100pct(self):
        entries,observed = self.entries(2)
        result = summarize_entries(entries,observed)
        self.assertEqual(result['status'],'collecting')
        self.assertFalse(result['active'])
        self.assertEqual(result['selected_accuracy_so_far'],1)

    def test_first_complete_cohort_is_not_retuned_by_later_results(self):
        entries,observed = self.entries(21)
        for entry in entries[100:]:
            entry['settlement']['correct'] = False
        result = summarize_entries(entries,observed)
        self.assertEqual(result['cohort_selected'],100)
        self.assertEqual(result['cohort_accuracy'],1)
        self.assertEqual(result['status'],'paper_accuracy_evidence_passed')
        self.assertFalse(result['activation_performed'])

    def test_pending_early_results_cannot_be_dropped(self):
        entries,observed = self.entries(21)
        entries[0]['settlement'] = None
        result = summarize_entries(entries,observed)
        self.assertEqual(result['status'],'collecting')
        self.assertEqual(result['cohort_selected'],100)

    def test_coverage_includes_observed_missing_data_exclusions(self):
        entries,observed = self.entries()
        for i in range(600):
            observed['excluded-'+str(i)] = entries[0]['forecast']['kickoff']
        result = summarize_entries(entries,observed)
        self.assertEqual(result['status'],'paper_accuracy_target_not_established')
        self.assertLess(result['cohort_coverage'],POLICY['minimum_coverage'])

    def test_missing_official_recent_result_blocks_team_predictions(self):
        rows = pd.DataFrame([{'date':'2026-10-01T00:00:00Z','home_team':'England','away_team':'Greece',
            'home_score':1,'away_score':0,'competition':'UNL','status':'FINISHED','neutral':False}])
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            canonical_matches([rows]).to_parquet(root/'dataset.parquet',index=False)
            _,history,blocked = history_state(root,[],{('2026-11-15','England','Greece'):(2,0)},pd.Timestamp('2026-11-16T12:00:00Z'))
            self.assertEqual(len(history),1)
            self.assertEqual(blocked,{'england','greece'})

    def settlement_case(self, root, official=True, late=False):
        (root/'forecasts').mkdir()
        (root/'settlements').mkdir()
        now = pd.Timestamp.now(tz='UTC')
        kickoff = now-pd.Timedelta(hours=3)
        forecast = {'fixture_id':'game','home':'England','away':'Greece','kickoff':kickoff.isoformat(),
            'generated_at':(now if late else kickoff-pd.Timedelta(hours=1)).isoformat(),'winner':'home_win'}
        freeze(root/'forecasts/game.json',forecast)
        row = {'data_source':'oddsportal:nations-league','status':'FINISHED','home_team':'England','away_team':'Greece',
            'date':kickoff.isoformat(),'observed_at':(now-pd.Timedelta(minutes=1)).isoformat(),
            'home_score':2,'away_score':0,'source_url':'https://www.oddsportal.com/match'}
        scores = {(kickoff.strftime('%Y-%m-%d'),'England','Greece'):(2,0)} if official else {}
        return {'events':[row]},{'dataset_sha256':'verified'},scores

    def test_settlement_needs_independent_official_score_and_is_idempotent(self):
        for official in [False,True]:
            with TemporaryDirectory() as tmp:
                root = Path(tmp)
                data = self.settlement_case(root,official)
                with patch('models.nations_trial.load_protocol',return_value={'study_id':'study'}),patch('models.nations_trial.source_checks',return_value=data),patch('models.nations_trial.event_id',return_value='game'):
                    self.assertEqual(settle(root,root)['newly_settled'],int(official))
                    self.assertEqual(settle(root,root)['newly_settled'],0)

    def test_late_forecasts_never_settle_as_prospective(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = self.settlement_case(root,late=True)
            with patch('models.nations_trial.load_protocol',return_value={'study_id':'study'}),patch('models.nations_trial.source_checks',return_value=data),patch('models.nations_trial.event_id',return_value='game'):
                with self.assertRaisesRegex(ValueError,'timestamps'):
                    settle(root,root)


if __name__ == '__main__':
    unittest.main()
