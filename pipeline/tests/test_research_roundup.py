import unittest

import numpy as np
import pandas as pd

from models.footinsights_benchmark import compare
from models.movement_quantiles import arrival_advantage, arrival_time_lower_bound, fit_arrival_quantile
from models.nba_player_impact_research import pregame_player_impact
from models.pbp_leakage_audit import audit, validation_plan


class ResearchRoundupTests(unittest.TestCase):
    def test_player_impact_is_pregame_and_minute_weighted(self):
        games = pd.DataFrame([{"fixture_id": "g1", "date": "2026-01-02T00:00:00Z", "home_team": "Home", "away_team": "Away",
                               "home_score": 100, "away_score": 90, "home_strength": 1, "away_strength": 0,
                               "forecast_cutoff": "2026-01-01T12:00:00Z", "strength_available_at": "2026-01-01T00:00:00Z"}])
        projections = pd.DataFrame([
            {"fixture_id": "g1", "team": side, "player_id": f"{side}{index}", "rating": rating,
             "projected_minutes": 48, "published_at": "2026-01-01T00:00:00Z", "rating_available_at": "2026-01-01T00:00:00Z"}
            for side, rating in [("Home", 2), ("Away", 1)] for index in range(5)
        ])
        row = pregame_player_impact(games, projections).iloc[0]
        self.assertEqual(row.impact_diff, 1)
        projections.loc[0, "projected_minutes"] = 47
        with self.assertRaisesRegex(ValueError, "240"):
            pregame_player_impact(games, projections)
        projections.loc[0, "projected_minutes"] = 48
        projections.loc[0, "rating_available_at"] = "2026-01-01T13:00:00Z"
        with self.assertRaisesRegex(ValueError, "cutoff"):
            pregame_player_impact(games, projections)
        projections.loc[0, "rating_available_at"] = "2026-01-01T00:00:00Z"
        projections.loc[0, "published_at"] = "2026-01-03T00:00:00Z"
        with self.assertRaises(ValueError):
            pregame_player_impact(games, projections)

    def test_leakage_audit_detects_each_requested_class(self):
        windows = pd.DataFrame([
            {"window_id": "a", "game_id": "g", "player_id": "p", "start_sequence": 1, "end_sequence": 4, "split": "train", "prediction_at": "2026-01-01T00:00:00Z", "feature_available_at": "2026-01-02T00:00:00Z"},
            {"window_id": "b", "game_id": "g", "player_id": "p", "start_sequence": 3, "end_sequence": 5, "split": "test", "prediction_at": "2026-01-01T00:00:00Z", "feature_available_at": "2026-01-01T00:00:00Z"},
        ])
        report = audit(windows, pd.DataFrame([{"game_id": "g", "published_at": "2026-01-02T00:00:00Z", "prediction_at": "2026-01-01T00:00:00Z"}]),
                       pd.DataFrame([{"observed_at": "2026-01-02T00:00:00Z", "prediction_at": "2026-01-01T00:00:00Z"}]))
        self.assertFalse(report["passed"])
        for key in ["same_game_split_leakage", "future_statistics", "post_prediction_lineups", "post_cutoff_revisions"]:
            self.assertGreater(report["findings"][key], 0)

    def test_validation_plan_keeps_groups_disjoint(self):
        windows = pd.DataFrame([{"game_id": f"g{index}", "player_id": f"p{index}", "prediction_at": f"2026-01-{index + 1:02}T00:00:00Z"}
                                for index in range(5)])
        plan = validation_plan(windows)
        self.assertEqual(len(plan["game_generalization"]), 5)
        self.assertEqual(plan["chronological_order"], [0, 1, 2, 3, 4])
        for fold in plan["forward_game_folds"]:
            self.assertLess(max(fold["train"]), min(fold["test"]))

    def test_external_benchmark_matches_pregame_ledger_rows(self):
        rows = pd.DataFrame([{"fixture_id": "f", "kickoff_utc": "2026-01-02T00:00:00Z", "published_at": "2026-01-01T00:00:00Z",
                              "home_probability": .6, "draw_probability": .2, "away_probability": .2, "actual": "home_win"}])
        report = compare(rows, rows)
        self.assertEqual(report["matched_fixtures"], 1)
        self.assertEqual(compare(rows, rows, rows)["baseline"]["samples"], 1)
        late = rows.copy()
        late["published_at"] = "2026-01-01T23:30:00Z"
        with self.assertRaisesRegex(ValueError, "No matched"):
            compare(late, rows)
        wrong = rows.copy()
        wrong["kickoff_utc"] = "2026-01-03T00:00:00Z"
        with self.assertRaisesRegex(ValueError, "kickoff"):
            compare(wrong, rows)

    def test_shared_players_are_optional_robustness_diagnostic(self):
        windows = pd.DataFrame([
            {"window_id": str(i), "game_id": f"g{i}", "player_id": "same",
             "start_sequence": 1, "end_sequence": 4, "split": split,
             "prediction_at": f"2026-01-0{i+1}T00:00:00Z",
             "feature_available_at": "2025-12-01T00:00:00Z"}
            for i, split in enumerate(["train", "test"])
        ])
        self.assertTrue(audit(windows)["passed"])
        windows = windows.drop(columns="feature_available_at")
        self.assertFalse(audit(windows)["passed"])

    def test_movement_features_have_expected_direction(self):
        first = arrival_time_lower_bound(np.array([10.]), np.array([0.]), np.array([2.]))
        second = arrival_time_lower_bound(np.array([20.]), np.array([0.]), np.array([2.]))
        self.assertLess(first[0], second[0])
        self.assertGreater(arrival_advantage(first, second)[0], 0)
        model = fit_arrival_quantile(np.arange(20).reshape(10, 2), np.arange(10, dtype=float))
        self.assertEqual(model.predict([[1, 2]]).shape, (1,))
