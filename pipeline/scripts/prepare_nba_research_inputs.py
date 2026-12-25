"""Normalize publicly captured NBA minutes without inventing rating coverage."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd


def prepare(capture: Path, output: Path) -> dict:
    metadata = json.loads((capture / "capture.json").read_text(encoding="utf-8"))["sources"]
    for name in ["drop_projections.json", "drop_games.json"]:
        if hashlib.sha256((capture / name).read_bytes()).hexdigest() != metadata[name]["sha256"]:
            raise ValueError("Captured source hash mismatch")
    players = json.loads((capture / "drop_projections.json").read_text(encoding="utf-8"))
    games = json.loads((capture / "drop_games.json").read_text(encoding="utf-8"))["games"]
    observed = max(pd.Timestamp(metadata[name]["retrieved_at"]) for name in ["drop_projections.json", "drop_games.json"])
    data = pd.DataFrame(players["rows"])
    data = data[data.minutes.notna()].copy()
    keys = ["game", "team", "player_id"]
    if data.groupby(keys).minutes.nunique().gt(1).any():
        raise ValueError("Conflicting minutes across prop markets")
    data = data.drop_duplicates(keys)
    if not np.isfinite(data.minutes).all() or (~data.minutes.between(0, 48)).any():
        raise ValueError("Invalid regulation-minute projections")
    rows, schedules = [], []
    for row in data.to_dict("records"):
        matching = [game for game in games if {game["home"], game["away"]} == {row["team"], row["opp"]}]
        if len(matching) != 1:
            raise ValueError("Projection does not identify exactly one scheduled fixture")
        game = matching[0]
        tipoff = pd.Timestamp(game["start"])
        if observed >= tipoff - pd.Timedelta(minutes=60):
            continue
        rows.append({"fixture_id": "espn:" + str(game["event_id"]), "team": row["team"],
                     "player_id": row["player_id"], "player": row["player"], "projected_minutes": row["minutes"],
                     "published_at": observed.isoformat(), "timestamp_basis": "first_observed_in_local_capture",
                     "model_version": players["model_version"], "source": "https://thedropcoverage.com"})
        schedules.append({"fixture_id": "espn:" + str(game["event_id"]), "date": tipoff.isoformat(),
                          "home_team": game["home"], "away_team": game["away"],
                          "forecast_cutoff": (tipoff - pd.Timedelta(minutes=60)).isoformat()})
    frame = pd.DataFrame(rows)
    if frame.empty:
        raise ValueError("No projections observed before the pregame cutoff")
    totals = frame.groupby(["fixture_id", "team"]).projected_minutes.agg(["sum", "count"])
    if not np.isclose(totals["sum"], 240, atol=1e-6, rtol=0).all():
        raise ValueError("Incomplete team minutes; no automatic rescaling")
    if frame.groupby("fixture_id").team.nunique().ne(2).any():
        raise ValueError("Both teams need projected minutes")
    output.mkdir(parents=True, exist_ok=True)
    frame.to_csv(output / "minutes.csv", index=False)
    pd.DataFrame(schedules).drop_duplicates("fixture_id").to_csv(output / "schedule.csv", index=False)
    report = {"fixtures": frame.fixture_id.nunique(), "players": len(frame), "first_observed_at": observed.isoformat(),
              "team_minutes": [{"fixture_id": key[0], "team": key[1], "minutes": value["sum"], "players": int(value["count"])}
                               for key, value in totals.iterrows()],
              "status": "prospective_minutes_captured; player ratings and future outcomes required",
              "historical_archive_recovered": False, "production_changed": False,
              "attribution": "Drop Coverage — https://thedropcoverage.com; public JSON reuse with link under /api.html and /terms.html",
              "inputs": {name: metadata[name] for name in ["drop_projections.json", "drop_games.json"]}}
    (output / "manifest.json").write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    return report


def attach_ratings(output: Path, ratings_capture: Path, identities_capture: Path) -> dict:
    """Join observed current ratings by NBA ID; report every missing rating."""
    frames = []
    for directory, filename in [(ratings_capture, "openrapm_current.json"), (identities_capture, "nba_players.csv")]:
        meta = json.loads((directory / "capture.json").read_text(encoding="utf-8"))["sources"][filename]
        if hashlib.sha256((directory / filename).read_bytes()).hexdigest() != meta["sha256"]:
            raise ValueError("Rating or identity capture hash mismatch")
        frames.append(meta)
    rating_payload = json.loads((ratings_capture / "openrapm_current.json").read_text(encoding="utf-8"))
    season = int(rating_payload["meta"]["default_season"])
    ratings = pd.DataFrame(rating_payload["rows"])
    ratings = ratings[ratings.s.isin([season - 1, season])].copy()
    if ratings.duplicated(["s", "id"]).any():
        raise ValueError("Duplicate player-season rating")
    ratings = ratings.sort_values("s").drop_duplicates("id", keep="last")
    identities = pd.read_csv(identities_capture / "nba_players.csv")
    if identities.name.duplicated().any():
        raise ValueError("Ambiguous exact player names")
    minutes = pd.read_csv(output / "minutes.csv")
    joined = minutes.merge(identities[["nba_id", "name"]], left_on="player", right_on="name", how="left", validate="many_to_one")
    joined["source_player_id"] = joined.player_id
    joined["player_id"] = joined.player_id.where(joined.player_id.gt(0), joined.nba_id)
    joined = joined.merge(ratings[["id", "s", "t"]], left_on="player_id", right_on="id", how="left", validate="many_to_one")
    missing = joined[joined.t.isna() | joined.player_id.isna()]
    report = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    report["rating_coverage"] = {"projected_players": len(joined), "rated_players": int(joined.t.notna().sum()),
                                 "missing": missing[["player", "projected_minutes"]].to_dict("records"),
                                 "rule": "Use current season, else previous season from the same observed snapshot; no rating imputation.",
                                 "rating_unit": "OpenRAPM points per 100 possessions",
                                 "inputs": frames}
    report["status"] = "ratings_incomplete" if missing.projected_minutes.gt(0).any() else "prospective_rated_projections_ready; future outcomes required"
    if not missing.projected_minutes.gt(0).any():
        rated = joined[joined.t.notna()].copy()
        rated["rating"] = rated.t
        rated["rating_season"] = rated.s.astype(int)
        rated["player_id"] = rated.player_id.astype(int)
        rated["rating_available_at"] = max(pd.Timestamp(frame["retrieved_at"]) for frame in frames).isoformat()
        rated["rating_source"] = "https://github.com/bbstats/openrapm"
        schedule = pd.read_csv(output / "schedule.csv")
        validation = rated.merge(schedule[["fixture_id", "forecast_cutoff"]], on="fixture_id", validate="many_to_one")
        if (pd.to_datetime(validation.rating_available_at, utc=True) > pd.to_datetime(validation.forecast_cutoff, utc=True)).any():
            raise ValueError("Rating observed after fixture cutoff")
        rated.to_csv(output / "projections.csv", index=False)
    (output / "manifest.json").write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--ratings-capture", type=Path)
    parser.add_argument("--identities-capture", type=Path)
    args = parser.parse_args()
    report = prepare(args.capture, args.output)
    if args.ratings_capture is not None and args.identities_capture is not None:
        report = attach_ratings(args.output, args.ratings_capture, args.identities_capture)
    print(json.dumps(report, indent=2))
