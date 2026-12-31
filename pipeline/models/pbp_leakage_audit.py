"""Leakage checks for pregame and event-window basketball research datasets."""
from __future__ import annotations

import pandas as pd
import numpy as np
from sklearn.model_selection import GroupKFold


def audit(windows: pd.DataFrame, lineups: pd.DataFrame | None = None,
          revisions: pd.DataFrame | None = None) -> dict:
    required = {"window_id", "game_id", "player_id", "start_sequence", "end_sequence", "split", "prediction_at"}
    missing = required - set(windows)
    if missing:
        raise ValueError(f"Missing window columns: {sorted(missing)}")
    if windows[list(required)].isna().any().any():
        raise ValueError("Window identity, boundaries, split, and cutoff cannot be missing")
    data = windows.copy()
    data["prediction_at"] = pd.to_datetime(data.prediction_at, utc=True, errors="raise")
    if (data.start_sequence > data.end_sequence).any() or data.window_id.duplicated().any():
        raise ValueError("Invalid or duplicate event window")
    overlap = 0
    for _, group in data.groupby("game_id"):
        rows = group.sort_values("start_sequence").to_dict("records")
        for left, right in zip(rows, rows[1:]):
            overlap += int(right["start_sequence"] <= left["end_sequence"])
    same_game = data.groupby("game_id").split.nunique().gt(1).sum()
    same_player = data.groupby("player_id").split.nunique().gt(1).sum()
    order = [name for name in ["train", "tune", "calibration", "validation", "test"] if name in set(data.split)]
    if not data.split.isin(order).all():
        raise ValueError("Unknown split label")
    chronology = sum(int(data.loc[data.split.eq(left), "prediction_at"].max() >=
                         data.loc[data.split.eq(right), "prediction_at"].min())
                     for left, right in zip(order, order[1:]))
    missing_provenance = int(data.prediction_at.isna().sum()) + (len(data) if "feature_available_at" not in data else int(data.feature_available_at.isna().sum()))
    future_events = int((pd.to_datetime(data.get("feature_available_at", data.prediction_at), utc=True) > data.prediction_at).sum())
    postmatch_lineups = 0
    if lineups is not None:
        lineup = lineups.copy()
        required_lineups = {"game_id", "published_at", "prediction_at"}
        if required_lineups - set(lineup):
            raise ValueError("Lineups require game_id, published_at, prediction_at")
        postmatch_lineups = int((pd.to_datetime(lineup.published_at, utc=True) > pd.to_datetime(lineup.prediction_at, utc=True)).sum())
    late_revisions = 0
    if revisions is not None:
        revision = revisions.copy()
        if {"prediction_at", "observed_at"} - set(revision):
            raise ValueError("Revisions require prediction_at and observed_at")
        late_revisions = int((pd.to_datetime(revision.observed_at, utc=True) > pd.to_datetime(revision.prediction_at, utc=True)).sum())
    findings = {"overlapping_event_windows": int(overlap), "same_game_split_leakage": int(same_game),
                "same_player_split_leakage": int(same_player), "future_statistics": future_events,
                "post_prediction_lineups": postmatch_lineups, "post_cutoff_revisions": late_revisions}
    findings["missing_feature_timestamps"] = missing_provenance
    findings["nonchronological_split_boundaries"] = chronology
    if "source_game_id" in data:
        findings["current_game_in_rolling_features"] = int(data.source_game_id.eq(data.game_id).sum())
    else:
        findings["current_game_in_rolling_features"] = 0
    # Shared players and overlapping windows within a game are diagnostics,
    # not leakage when the whole game stays in a chronological fold.
    blocking = ["same_game_split_leakage", "future_statistics", "post_prediction_lineups",
                "post_cutoff_revisions", "missing_feature_timestamps", "nonchronological_split_boundaries",
                "current_game_in_rolling_features"]
    return {"findings": findings, "passed": not any(findings[key] for key in blocking),
            "required_splits": ["game", "chronological"],
            "optional_robustness_split": "player", "production_changed": False}


def validation_plan(windows: pd.DataFrame, folds: int = 5) -> dict:
    """Produce reproducible grouped and chronological validation indices."""
    if {"game_id", "player_id", "prediction_at"} - set(windows):
        raise ValueError("Validation requires game_id, player_id, and prediction_at")
    if folds < 2 or windows.game_id.nunique() < folds:
        raise ValueError("Need at least one distinct game per fold and at least two folds")
    chronological = pd.to_datetime(windows.prediction_at, utc=True, errors="raise").sort_values().index.to_list()
    def grouped(column: str) -> list[dict]:
        splitter = GroupKFold(n_splits=folds)
        return [{"train": train.tolist(), "test": test.tolist()} for train, test in splitter.split(windows, groups=windows[column])]
    dates = pd.to_datetime(windows.prediction_at, utc=True, errors="raise")
    if dates.isna().any() or windows.groupby("game_id").prediction_at.nunique().gt(1).any():
        raise ValueError("Each game needs one nonmissing pregame prediction timestamp")
    blocks = np.array_split(np.sort(dates.unique()), folds + 1)
    forward = []
    for index in range(1, len(blocks)):
        train = np.flatnonzero(dates.isin(np.concatenate(blocks[:index])))
        test = np.flatnonzero(dates.isin(blocks[index]))
        if len(train) and len(test):
            forward.append({"train": train.tolist(), "test": test.tolist()})
    return {"player_generalization": grouped("player_id") if windows.player_id.nunique() >= folds else [], "game_generalization": grouped("game_id"),
            "chronological_order": chronological, "forward_game_folds": forward}
