"""Probability, timing, and sample-selection regressions for the November brief."""
import unittest

import numpy as np
import pandas as pd

from models.nba_checkpoint_baseline import checkpoint_rows
from models.roundup_evaluation import (adoption_decision, adoption_review, binary_reliability, choose_blend,
                                      event_recalibration, normalized_probabilities, paired_scores,
                                      threshold_probabilities, walk_forward_blend)
from scripts.benchmark_soccer_archive import normalize_archive


class RoundupEvaluationTests(unittest.TestCase):
    def test_threshold_reliability_includes_non_events_and_weights_games_equally(self):
        scores = np.array([[[3, 0], [0, 0]], [[0, 0], [0, 0]]])
        result = threshold_probabilities(scores, np.array([[3, 0], [0, 0]]),
                                        {'over': {'quantity': 'total', 'above': 2.5}})['over']
        self.assertEqual(result['samples'], 2)
        self.assertEqual(result['positives'], 1)
        self.assertEqual(result['probabilities'], [.5, 0])
        self.assertEqual(result['brier_score'], .125)

    def test_exact_margin_threshold_is_strictly_greater(self):
        scores = np.array([[[110, 100], [111, 100]]])
        result = threshold_probabilities(scores, np.array([[110, 100]]),
                                        {'margin': {'quantity': 'margin', 'above': 10}})['margin']
        self.assertEqual(result['positives'], 0)
        self.assertEqual(result['probabilities'], [.5])

    def test_invalid_probability_or_score_data_is_rejected(self):
        for probability in ([1.1], [np.nan], [-.1]):
            with self.assertRaises(ValueError):
                binary_reliability(np.array([1]), np.array(probability))
        with self.assertRaises(ValueError):
            threshold_probabilities(np.array([[[.5, 0], [0, 0]]]), np.array([[0, 0]]), {})
        with self.assertRaises(ValueError):
            normalized_probabilities(np.array([[.1, .1]]))

    def test_probability_roundoff_is_normalized_without_hiding_invalid_vectors(self):
        actual = normalized_probabilities(np.array([[.6, .40000004]], dtype=np.float32))
        self.assertAlmostEqual(actual.sum(), 1, places=15)

    def test_paired_estimate_is_observed_difference_not_bootstrap_average(self):
        y = np.array([0, 1, 0])
        left = np.array([[.9, .1], [.2, .8], [.6, .4]])
        right = np.full((3, 2), .5)
        result = paired_scores(y, left, right, np.array(['a', 'a', 'b']))
        expected = -np.log([.9, .8, .6]).mean() + np.log(.5)
        self.assertAlmostEqual(result['log_loss']['estimate'], expected)
        self.assertEqual(result['blocks'], 2)

    def test_blend_selection_can_retain_the_reference(self):
        y = np.array([0, 1])
        model = np.array([[.1, .9], [.9, .1]])
        reference = np.array([[.9, .1], [.1, .9]])
        self.assertEqual(choose_blend(y, model, reference), 0)

    def test_blend_weights_use_only_earlier_settled_fold(self):
        rows = []
        for day, actual in [(1, 0), (2, 1), (3, 0)]:
            kickoff = pd.Timestamp(f'2026-10-0{day}T15:00:00Z')
            rows.append({'game_id': str(day), 'fold': day, 'kickoff': kickoff,
                         'model_at': kickoff - pd.Timedelta(hours=1),
                         'reference_at': kickoff - pd.Timedelta(hours=1),
                         'result_available_at': kickoff + pd.Timedelta(hours=3),
                         'model_home_probability': .9 if actual == 0 else .1,
                         'reference_home_probability': .1 if actual == 0 else .9, 'actual': actual})
        frame = pd.DataFrame(rows)
        report = walk_forward_blend(frame, minimum_fit_games=1)
        self.assertEqual(report['folds'][0]['status'], 'insufficient_earlier_out_of_fold_games')
        self.assertEqual(report['folds'][1]['fit_game_ids'], ['1'])
        self.assertEqual(report['folds'][2]['fit_game_ids'], ['1', '2'])
        self.assertEqual(report['folds'][2]['model_weight'], 0)
        frame.loc[0, 'reference_at'] -= pd.Timedelta(minutes=3)
        with self.assertRaisesRegex(ValueError, 'shared|share'):
            walk_forward_blend(frame, minimum_fit_games=1)

    def test_unavailable_earlier_labels_cannot_fit_a_blend(self):
        frame = pd.DataFrame([{'game_id': str(day), 'fold': day, 'kickoff': f'2026-10-0{day}T15:00:00Z',
            'model_at': f'2026-10-0{day}T14:00:00Z', 'reference_at': f'2026-10-0{day}T14:00:00Z',
            'result_available_at': '2026-10-05T00:00:00Z', 'model_home_probability': .7,
            'reference_home_probability': .6, 'actual': 1} for day in (1, 2)])
        report = walk_forward_blend(frame, minimum_fit_games=1)
        self.assertEqual(report['folds'][1]['fit_games'], 0)

    def test_recalibration_requires_earlier_data_and_sufficient_samples(self):
        dates = pd.date_range('2026-01-01', periods=20, tz='UTC').to_numpy()
        actual = np.tile([0, 1], 10)
        probabilities = np.tile([.2, .7], 10)
        self.assertEqual(event_recalibration(dates, actual, probabilities)['status'],
                         'insufficient_calibration_or_evaluation_games')
        report = event_recalibration(dates, actual, probabilities, minimum_partition_games=5)
        self.assertLess(pd.Timestamp(report['calibration_end']), pd.Timestamp(report['evaluation_start']))
        self.assertEqual(report['recalibrated']['samples'], 8)

    def test_adoption_rejects_historical_and_unverified_results(self):
        protocol = {'registered_at': '2026-11-25T00:00:00Z', 'final_start': '2026-11-26T00:00:00Z',
                    'final_end_exclusive': '2027-02-24T00:00:00Z', 'minimum_final_games': 500,
                    'minimum_final_days': 30, 'minimum_relative_log_loss_gain': .01}
        comparison = {'samples': 600, 'blocks': 40,
                      'log_loss': {'estimate': -.02, 'confidence_interval_95': [-.03, -.01]},
                      'brier_score': {'estimate': -.01}}
        result = adoption_decision(protocol, comparison, .6, '2026-11-01T00:00:00Z', '2026-11-20T00:00:00Z', False)
        self.assertEqual(result['status'], 'retain_reference')
        self.assertIn('outside_reserved_final_block', result['reasons'])
        self.assertIn('unverified_feature_or_forecast_timing', result['reasons'])
        result = adoption_decision(protocol, comparison, .6, '2026-11-26T00:00:00Z', '2027-01-20T00:00:00Z', True)
        self.assertEqual(result['status'], 'eligible_for_review')
        self.assertFalse(result['production_changed'])
        comparison['brier_score']['estimate'] = .001
        self.assertIn('brier_score_degraded', adoption_decision(protocol, comparison, .6,
            '2026-11-26T00:00:00Z', '2027-01-20T00:00:00Z', True)['reasons'])
        protocol['required_references'] = ['logistic', 'market']
        result = adoption_review(protocol, {'logistic': {'comparison': comparison, 'reference_log_loss': .6}},
                                 '2026-11-26T00:00:00Z', '2027-01-20T00:00:00Z', True)
        self.assertEqual(result['status'], 'retain_reference')
        self.assertEqual(result['missing_references'], ['market'])
        comparison['log_loss']['estimate'] = float('nan')
        with self.assertRaisesRegex(ValueError, 'finite'):
            adoption_decision(protocol, comparison, .6, '2026-11-26T00:00:00Z', '2027-01-20T00:00:00Z', True)

    def external(self):
        return pd.DataFrame([dict(fixture_id=1, kickoff_utc='2026-10-01T15:00:00Z', home_team='A', away_team='B',
                                  home_score=1, away_score=0, result='1', league='PL', p_home=.5025, p_draw=.2597, p_away=.2377)])

    def test_archive_timing_is_not_fabricated_and_rounding_is_preserved(self):
        result = normalize_archive(self.external())
        self.assertNotIn('published_at', result)
        self.assertIn('public_after_settlement', result.timing_evidence.iloc[0])
        self.assertAlmostEqual(result.source_probability_sum.iloc[0], .9999)
        self.assertAlmostEqual(result[['p_home', 'p_draw', 'p_away']].sum(axis=1).iloc[0], 1)
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            normalize_archive(pd.concat([self.external(), self.external()]))
        frame = self.external()
        frame.loc[0, 'result'] = '2'
        with self.assertRaisesRegex(ValueError, 'disagrees'):
            normalize_archive(frame)

    def test_quarter_checkpoint_cannot_use_later_scores(self):
        events = []
        for quarter in range(1, 5):
            for clock in (720, 0):
                position = len(events) + 1
                events.append({'game_id': 1, 'id': position, 'game_play_number': position,
                               'period_number': quarter, 'start_quarter_seconds_remaining': clock,
                               'home_score': position - 1, 'away_score': 0, 'type_text': 'End Period' if clock == 0 else 'Start Period'})
        schedule = pd.DataFrame([{'game_id': 1, 'date': '2026-10-01T00:00:00Z',
                                  'status_type_completed': True, 'home_score': 7, 'away_score': 0}])
        rows, _ = checkpoint_rows(pd.DataFrame(events), schedule)
        self.assertEqual(rows.checkpoint.tolist(), ['Q1_end', 'Q2_end', 'Q3_end'])
        self.assertEqual(rows.score_difference.tolist(), [1, 3, 5])
        self.assertEqual(rows.events_seen.tolist(), [2, 4, 6])


if __name__ == '__main__':
    unittest.main()
