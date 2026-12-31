"""Research-only matched-fixture probability benchmark against FootInsights."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd

from models.validation import probability_metrics


def _bootstrap_difference(actual: np.ndarray, left: np.ndarray, right: np.ndarray, draws: int = 2000) -> dict:
    rng = np.random.default_rng(42)
    index = rng.integers(0, len(actual), size=(draws, len(actual)))
    one_hot = np.eye(3)[actual]
    brier = ((left[index] - one_hot[index]) ** 2).sum(axis=2).mean(axis=1) - ((right[index] - one_hot[index]) ** 2).sum(axis=2).mean(axis=1)
    logloss = -np.log(np.clip(left[index, actual[index]], 1e-15, 1)).mean(axis=1) + np.log(np.clip(right[index, actual[index]], 1e-15, 1)).mean(axis=1)
    def interval(values: np.ndarray) -> dict:
        return {"estimate": float(values.mean()), "confidence_interval_95": [float(np.quantile(values, .025)), float(np.quantile(values, .975))]}
    return {"footballheritage_minus_footinsights": {"brier_score": interval(brier), "log_loss": interval(logloss)}, "resamples": draws}


def compare(footinsights: pd.DataFrame, footballheritage: pd.DataFrame,
            baseline: pd.DataFrame | None = None, cutoff_minutes: int = 60) -> dict:
    required = {"fixture_id", "kickoff_utc", "published_at", "home_probability", "draw_probability", "away_probability", "actual"}
    if required - set(footinsights) or required - set(footballheritage):
        raise ValueError("Both ledgers require fixture_id, timestamps, 1X2 probabilities, and actual")
    if cutoff_minutes < 0:
        raise ValueError("Cutoff minutes cannot be negative")
    external = footinsights.copy(); internal = footballheritage.copy()
    for frame in [external, internal]:
        frame["kickoff_utc"] = pd.to_datetime(frame.kickoff_utc, utc=True, errors="raise")
        frame["published_at"] = pd.to_datetime(frame.published_at, utc=True, errors="raise")
        if frame[list(required)].isna().any().any():
            raise ValueError("Ledger fields and timestamps cannot be missing")
        if (frame.published_at >= frame.kickoff_utc).any():
            raise ValueError("All ledger predictions must precede kickoff")
        if "market" in frame and not frame.market.eq("1x2").all():
            raise ValueError("Filter to 1x2 records before evaluation")
        if frame.duplicated(["fixture_id", "published_at"]).any():
            raise ValueError("Ambiguous forecasts at the same publication timestamp")
    external = external[external.published_at <= external.kickoff_utc - pd.Timedelta(minutes=cutoff_minutes)]
    internal = internal[internal.published_at <= internal.kickoff_utc - pd.Timedelta(minutes=cutoff_minutes)]
    external = external.sort_values("published_at").drop_duplicates("fixture_id", keep="last")
    internal = internal.sort_values("published_at").drop_duplicates("fixture_id", keep="last")
    matched = internal.merge(external, on="fixture_id", suffixes=("_fh", "_fi"), validate="one_to_one")
    if matched.empty:
        raise ValueError("No matched fixtures at the declared cutoff")
    if not matched.kickoff_utc_fh.eq(matched.kickoff_utc_fi).all():
        raise ValueError("Canonical fixtures have inconsistent kickoff times")
    if not matched.actual_fh.eq(matched.actual_fi).all():
        raise ValueError("Matched fixtures have inconsistent results")
    classes = ["away_win", "draw", "home_win"]
    actual = pd.Categorical(matched.actual_fh, categories=classes).codes
    if (actual < 0).any():
        raise ValueError("Unexpected 1X2 result")
    def probabilities(prefix: str) -> np.ndarray:
        return matched[[f"away_probability_{prefix}", f"draw_probability_{prefix}", f"home_probability_{prefix}"]].to_numpy(float)
    fh, fi = probabilities("fh"), probabilities("fi")
    by_competition = {}
    if "competition_fh" in matched:
        for competition, rows in matched.groupby("competition_fh"):
            row_actual = pd.Categorical(rows.actual_fh, categories=classes).codes
            by_competition[str(competition)] = {"samples": int(len(rows)), "footballheritage": probability_metrics(row_actual, rows[["away_probability_fh", "draw_probability_fh", "home_probability_fh"]], classes),
                                                "footinsights": probability_metrics(row_actual, rows[["away_probability_fi", "draw_probability_fi", "home_probability_fi"]], classes)}
    baseline_report = None
    if baseline is not None:
        # Evaluate all three on precisely the same fixture set.
        baseline_report = compare(footinsights[footinsights.fixture_id.isin(matched.fixture_id)],
                                  baseline[baseline.fixture_id.isin(matched.fixture_id)], cutoff_minutes=cutoff_minutes)
        baseline_ids = set(baseline.fixture_id)
        if not set(matched.fixture_id).issubset(baseline_ids) or baseline_report["matched_fixtures"] != len(matched):
            raise ValueError("Baseline must cover exactly the matched fixture set at the cutoff")
        baseline_report = baseline_report["footballheritage"]
    return {"matched_fixtures": len(matched), "footballheritage": probability_metrics(actual, fh, classes),
            "footinsights": probability_metrics(actual, fi, classes), "confidence_interval": _bootstrap_difference(actual, fh, fi),
            "by_competition": by_competition,
            "baseline": baseline_report, "cutoff_minutes_before_kickoff": cutoff_minutes,
            "fixture_match_rate": len(matched) / len(internal) if len(internal) else 0,
            "forecast_age_minutes": {side: ((matched[f"kickoff_utc_{side}"] - matched[f"published_at_{side}"]).dt.total_seconds() / 60).agg(["min", "max", "mean"]).to_dict() for side in ["fh", "fi"]},
            "limitations": ["Publication timestamps are assertions, not independent evidence of public availability.", "Bootstrap assumes independent fixtures; season-block uncertainty remains unmeasured."],
            "production_changed": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--footinsights", type=Path, required=True)
    parser.add_argument("--footballheritage", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True, help="Archived pregame Elo/Poisson 1X2 ledger")
    parser.add_argument("--cutoff-minutes", type=int, default=60)
    arguments = parser.parse_args()
    report = compare(pd.read_csv(arguments.footinsights), pd.read_csv(arguments.footballheritage),
                     pd.read_csv(arguments.baseline), arguments.cutoff_minutes)
    import hashlib
    report["inputs"] = {str(path): hashlib.sha256(path.read_bytes()).hexdigest()
                        for path in [arguments.footinsights, arguments.footballheritage, arguments.baseline]}
    report["seed"] = 42
    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    arguments.output.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
