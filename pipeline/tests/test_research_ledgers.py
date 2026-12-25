"""Real schema regression cases for archived research ledger exports."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pandas as pd

from scripts.prepare_research_ledgers import fixture_key, prepare
from scripts.prepare_nba_research_inputs import prepare as prepare_minutes
from scripts.prepare_nba_research_inputs import attach_ratings


class ResearchLedgerTests(unittest.TestCase):
    def test_rating_join_resolves_exact_identity_and_reports_missing(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            output = root / "out"
            output.mkdir()
            pd.DataFrame([dict(fixture_id="g", player_id=-1, player="Known", projected_minutes=30),
                          dict(fixture_id="g", player_id=2, player="Unrated", projected_minutes=0)]).to_csv(output / "minutes.csv", index=False)
            pd.DataFrame([dict(fixture_id="g", forecast_cutoff="2026-10-01T12:00:00Z")]).to_csv(output / "schedule.csv", index=False)
            (output / "manifest.json").write_text("{}")
            ratings, identities = root / "ratings", root / "identities"
            ratings.mkdir()
            identities.mkdir()
            payload = json.dumps({"meta": {"default_season": 2027}, "rows": [
                {"s": 2026, "id": 10, "t": 1}, {"s": 2027, "id": 10, "t": 2}]}).encode()
            (ratings / "openrapm_current.json").write_bytes(payload)
            pd.DataFrame([{"nba_id": 10, "name": "Known"}]).to_csv(identities / "nba_players.csv", index=False)
            for directory, filename in [(ratings, "openrapm_current.json"), (identities, "nba_players.csv")]:
                (directory / "capture.json").write_text(json.dumps({"sources": {filename: {
                    "sha256": hashlib.sha256((directory / filename).read_bytes()).hexdigest(),
                    "retrieved_at": "2026-10-01T10:00:00Z"}}}))
            report = attach_ratings(output, ratings, identities)
            self.assertEqual(report["rating_coverage"]["rated_players"], 1)
            exported = pd.read_csv(output / "projections.csv")
            self.assertEqual(exported.player_id.iloc[0], 10)
            self.assertEqual(exported.rating.iloc[0], 2)
            self.assertEqual(report["rating_coverage"]["missing"][0]["player"], "Unrated")

    def test_minutes_require_complete_teams_and_pregame_observation(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            capture = root / "capture"
            capture.mkdir()
            players = {"model_version": "test", "rows": [
                {"game": "A vs B", "team": team, "opp": opponent, "player_id": f"{team}{i}",
                 "player": f"{team}{i}", "minutes": 48.}
                for team, opponent in [("A", "B"), ("B", "A")] for i in range(5)]}
            games = {"games": [{"event_id": 1, "home": "B", "away": "A", "start": "2026-10-01T15:00:00Z"}]}
            def write_capture(observed: str) -> None:
                metadata = {}
                for name, data in [("drop_games.json", games), ("drop_projections.json", players)]:
                    payload = json.dumps(data).encode()
                    (capture / name).write_bytes(payload)
                    metadata[name] = {"sha256": hashlib.sha256(payload).hexdigest(), "retrieved_at": observed}
                (capture / "capture.json").write_text(json.dumps({"sources": metadata}))
            write_capture("2026-10-01T10:00:00Z")
            self.assertEqual(prepare_minutes(capture, root / "out")["players"], 10)
            players["rows"][0]["minutes"] = 47
            write_capture("2026-10-01T10:00:00Z")
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                prepare_minutes(capture, root / "out")
            players["rows"][0]["minutes"] = 48
            write_capture("2026-10-01T14:30:00Z")
            with self.assertRaisesRegex(ValueError, "No projections"):
                prepare_minutes(capture, root / "out")

    def test_identity_uses_reviewed_aliases_and_exact_kickoff(self):
        key = fixture_key("Man City", "Arsenal", "2026-10-01T15:00:00Z")
        self.assertEqual(key, fixture_key("Manchester City FC", "Arsenal", "2026-10-01T18:00:00+03:00"))
        self.assertNotEqual(key, fixture_key("Man City", "Arsenal", "2026-10-01T16:00:00Z"))

    def fixture(self, root: Path) -> tuple[Path, Path]:
        external = root / "external.csv"
        pd.DataFrame([dict(home_team="Man City", away_team="Arsenal", kickoff_utc="2026-10-01T15:00:00Z",
                           published_at="2026-10-01T10:00:00Z", market="1x2", actual="home", league="Premier League",
                           p_home=.5025, p_draw=.2597, p_away=.2377)]).to_csv(external, index=False)
        row = dict(home="Manchester City FC", away="Arsenal", kickoff="2026-10-01T15:00:00Z",
                   generated_at="2026-10-01T11:00:00Z", status="recorded_pregame", forecast={"model_version": "test"},
                   outcomes={name: {"probability": value, "bookmaker_margin_removed_probability": value}
                             for name, value in [("home_win", .5), ("draw", .3), ("away_win", .2)]})
        payload = json.dumps(dict(fixtures=[row], created_at="2026-10-01T11:01:00Z",
                                  policy={"settlement": "REGULATION_TIME"}, candidate_id="test")).encode()
        trials = root / "trials"
        directory = trials / hashlib.sha256(payload).hexdigest()
        directory.mkdir(parents=True)
        (directory / "trial.json").write_bytes(payload)
        return external, trials

    def test_export_preserves_rounded_source_and_evaluates_same_fixtures(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            external, trials = self.fixture(root)
            report = prepare(external, trials, root / "out")
            self.assertEqual(report["matched_fixtures"], 1)
            rows = pd.read_csv(root / "out/footinsights.csv")
            self.assertAlmostEqual(rows.source_probability_sum.iloc[0], .9999)
            self.assertAlmostEqual(rows[["home_probability", "draw_probability", "away_probability"]].sum(axis=1).iloc[0], 1)

    def test_modified_archive_fails_hash_check(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            external, trials = self.fixture(root)
            path = next(trials.glob("*/trial.json"))
            path.write_bytes(path.read_bytes() + b" ")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                prepare(external, trials, root / "out")

    def test_probability_corruption_is_not_silently_normalized(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            external, trials = self.fixture(root)
            rows = pd.read_csv(external)
            rows["p_home"] = .9
            rows.to_csv(external, index=False)
            with self.assertRaisesRegex(ValueError, "rounding tolerance"):
                prepare(external, trials, root / "out")
