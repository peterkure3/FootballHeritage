"""Pregame-only NBA player-impact benchmark; it never publishes a model."""
from __future__ import annotations

import json
from pathlib import Path
import argparse

import numpy as np
import pandas as pd
from sklearn.calibration import CalibratedClassifierCV
from sklearn.frozen import FrozenEstimator
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline

from models.validation import probability_metrics

GAME_COLUMNS = {"fixture_id", "date", "home_team", "away_team", "home_score", "away_score",
                "home_strength", "away_strength", "forecast_cutoff", "strength_available_at"}
PROJECTION_COLUMNS = {"fixture_id", "team", "player_id", "rating", "projected_minutes",
                      "published_at", "rating_available_at"}


def _timestamps(frame: pd.DataFrame, *columns: str) -> pd.DataFrame:
    result = frame.copy()
    for column in columns:
        result[column] = pd.to_datetime(result[column], utc=True, errors="raise")
        if result[column].isna().any():
            raise ValueError(f"Missing timestamp: {column}")
    return result


def pregame_player_impact(games: pd.DataFrame, projections: pd.DataFrame) -> pd.DataFrame:
    """Return one causal impact row per fixture, rejecting post-tip projections."""
    missing_games = GAME_COLUMNS - set(games)
    missing_projections = PROJECTION_COLUMNS - set(projections)
    if missing_games or missing_projections:
        raise ValueError(f"Missing columns: games={sorted(missing_games)}, projections={sorted(missing_projections)}")
    games = _timestamps(games, "date", "forecast_cutoff", "strength_available_at")
    projections = _timestamps(projections, "published_at", "rating_available_at")
    if (games.forecast_cutoff >= games.date).any() or (games.strength_available_at > games.forecast_cutoff).any():
        raise ValueError("Team strength must be available at the declared pregame cutoff")
    if games.fixture_id.duplicated().any() or projections.duplicated(["fixture_id", "team", "player_id"]).any():
        raise ValueError("Fixture IDs and player projections must be unique")
    joined = projections.merge(games[["fixture_id", "date", "forecast_cutoff", "home_team", "away_team"]], on="fixture_id", validate="many_to_one")
    if len(joined) != len(projections):
        raise ValueError("Projection references an unknown fixture")
    if (joined.published_at > joined.forecast_cutoff).any() or (joined.rating_available_at > joined.forecast_cutoff).any():
        raise ValueError("Ratings and projections must be available at the forecast cutoff")
    if (~joined.projected_minutes.between(0, 48)).any() or ~np.isfinite(joined[["rating", "projected_minutes"]]).all().all():
        raise ValueError("Ratings and minutes must be finite; player regulation minutes must be in [0, 48]")
    valid_team = joined.team.eq(joined.home_team) | joined.team.eq(joined.away_team)
    if not valid_team.all():
        raise ValueError("Projection team must match the fixture")
    impacts = (joined.assign(weighted=lambda row: row.rating * row.projected_minutes)
               .groupby(["fixture_id", "team"], as_index=False)
               .agg(weighted=("weighted", "sum"), projected_minutes=("projected_minutes", "sum")))
    if not np.isclose(impacts.projected_minutes, 240., atol=1e-6, rtol=0).all():
        raise ValueError("Projected regulation minutes must sum to 240 per team")
    impacts["impact"] = impacts.weighted / impacts.projected_minutes
    wide = impacts.pivot(index="fixture_id", columns="team", values=["impact", "projected_minutes"])
    rows = games.set_index("fixture_id")
    result = pd.DataFrame(index=rows.index)
    for side in ["home", "away"]:
        result[f"{side}_impact"] = [wide.loc[key, ("impact", team)] if key in wide.index and ("impact", team) in wide.columns else np.nan
                                      for key, team in zip(rows.index, rows[f"{side}_team"])]
        result[f"{side}_minutes"] = [wide.loc[key, ("projected_minutes", team)] if key in wide.index and ("projected_minutes", team) in wide.columns else np.nan
                                       for key, team in zip(rows.index, rows[f"{side}_team"])]
    result["impact_diff"] = result.home_impact - result.away_impact
    result["lineup_coverage"] = np.minimum(result.home_minutes, 240.0) + np.minimum(result.away_minutes, 240.0)
    return result.reset_index()


def evaluate(games: pd.DataFrame, projections: pd.DataFrame, test_start: str | pd.Timestamp) -> dict:
    """Compare frozen final-test metrics without fitting or calibrating on test rows."""
    games = _timestamps(games, "date")
    impacts = pregame_player_impact(games, projections)
    frame = games.merge(impacts, on="fixture_id", validate="one_to_one")
    frame = frame.dropna(subset=["impact_diff", "lineup_coverage"]).sort_values("date").reset_index(drop=True)
    boundary = pd.Timestamp(test_start)
    boundary = boundary.tz_localize("UTC") if boundary.tzinfo is None else boundary.tz_convert("UTC")
    train = frame.date < boundary
    test = ~train
    if train.sum() < 20 or test.sum() < 1:
        raise ValueError("Need at least 20 pre-test games and one final-test game with complete projections")
    cutoff = frame.loc[train, "date"].quantile(.8)
    fit_rows = train & (frame.date < cutoff)
    calibration = train & ~fit_rows
    if not calibration.any():
        raise ValueError("Need a separate pre-test calibration period")
    target_margin = (frame.home_score - frame.away_score).to_numpy(float)
    target_total = (frame.home_score + frame.away_score).to_numpy(float)
    target_win = (target_margin > 0).astype(int)
    features = {
        "team_strength": ["strength_diff"],
        "player_impact": ["strength_diff", "impact_diff"],
    }
    frame["strength_diff"] = frame.home_strength - frame.away_strength
    report = {"test_start": boundary.isoformat(), "samples": {"fit": int(fit_rows.sum()), "calibration": int(calibration.sum()), "test": int(test.sum())},
              "coverage": {"input_games": len(games), "usable_games": len(frame), "excluded_games": len(games) - len(frame)},
              "feature_definition": "sum(rating * projected_minutes) / sum(projected_minutes); 240 regulation minutes per team",
              "models": {}, "production_changed": False, "limitations": ["Research-only; projections must be archived before cutoff.", "No realized minutes are used.", "Lineup/availability variant blocked until timestamped features are supplied.", "Single final holdout; walk-forward and season breakdown still required."]}
    for name, columns in features.items():
        X = frame[columns]
        margin_model = make_pipeline(StandardScaler(), Ridge(alpha=10.0)).fit(X.loc[fit_rows], target_margin[fit_rows])
        total_model = make_pipeline(StandardScaler(), Ridge(alpha=10.0)).fit(X.loc[fit_rows], target_total[fit_rows])
        raw_win = make_pipeline(StandardScaler(), LogisticRegression(C=.1, max_iter=1000, random_state=42)).fit(X.loc[fit_rows], target_win[fit_rows])
        win_model = CalibratedClassifierCV(FrozenEstimator(raw_win), method="sigmoid").fit(X.loc[calibration], target_win[calibration])
        margin = margin_model.predict(X.loc[test])
        total = total_model.predict(X.loc[test])
        probabilities = win_model.predict_proba(X.loc[test])
        margin_residual_sd = float(np.std(target_margin[fit_rows] - margin_model.predict(X.loc[fit_rows]), ddof=1))
        total_residual_sd = float(np.std(target_total[fit_rows] - total_model.predict(X.loc[fit_rows]), ddof=1))
        report["models"][name] = {"margin_mae": float(mean_absolute_error(target_margin[test], margin)),
                                  "margin_rmse": float(mean_squared_error(target_margin[test], margin) ** .5),
                                  "margin_r_squared": float(r2_score(target_margin[test], margin)),
                                  "total_mae": float(mean_absolute_error(target_total[test], total)),
                                  "total_rmse": float(mean_squared_error(target_total[test], total) ** .5),
                                  "total_r_squared": float(r2_score(target_total[test], total)),
                                  "simulation": {"distribution": "normal_residual_research_proxy", "seed": 42,
                                                 "margin_residual_sd": margin_residual_sd, "total_residual_sd": total_residual_sd,
                                                 "test_mean_margin": float(margin.mean()), "test_mean_total": float(total.mean())},
                                  **probability_metrics(target_win[test], probabilities, ["away_win", "home_win"])}
    return report


def run(games_path: Path, projections_path: Path, output: Path, test_start: str) -> dict:
    import hashlib
    import sklearn
    reader = pd.read_parquet if games_path.suffix == ".parquet" else pd.read_csv
    games = reader(games_path)
    reader = pd.read_parquet if projections_path.suffix == ".parquet" else pd.read_csv
    report = evaluate(games, reader(projections_path), test_start)
    report["inputs"] = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in [games_path, projections_path]}
    report["versions"] = {"sklearn": sklearn.__version__, "numpy": np.__version__, "pandas": pd.__version__}
    report["seed"] = 42
    report["model_parameters"] = {"margin_and_total": {"estimator": "StandardScaler+Ridge", "alpha": 10.},
                                  "win": {"estimator": "StandardScaler+LogisticRegression", "C": .1, "calibration": "sigmoid"}}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--games", type=Path, required=True)
    parser.add_argument("--projections", type=Path, required=True)
    parser.add_argument("--test-start", required=True)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    run(arguments.games, arguments.projections, arguments.output, arguments.test_start)
