"""Export exact-identity archived soccer forecasts; never regenerate predictions."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from models.football_identity import football_identity_key
from models.footinsights_benchmark import compare


def fixture_key(home: str, away: str, kickoff: str) -> str:
    stamp = pd.to_datetime(kickoff, utc=True, errors="raise")
    if pd.isna(stamp) or not home or not away:
        raise ValueError("Missing fixture identity")
    identity = [football_identity_key(home), football_identity_key(away), stamp.isoformat()]
    return "soccer:" + hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:24]


def prepare(external_path: Path, trials_root: Path, output: Path, cutoff_minutes: int = 60) -> dict:
    external = pd.read_csv(external_path)
    external = external[external.market.eq("1x2")].copy()
    external["fixture_id"] = [fixture_key(r.home_team, r.away_team, r.kickoff_utc) for r in external.itertuples()]
    external["actual"] = external.actual.map({"home": "home_win", "draw": "draw", "away": "away_win"})
    external = external.rename(columns={"p_home": "home_probability", "p_draw": "draw_probability",
                                        "p_away": "away_probability", "league": "competition"})
    probability_columns = [side + "_probability" for side in ["home", "draw", "away"]]
    values = external[probability_columns].to_numpy(float)
    sums = values.sum(axis=1)
    if not np.isfinite(values).all() or (values < 0).any() or (values > 1).any() or (abs(sums - 1) > .000150001).any():
        raise ValueError("External probabilities exceed four-decimal rounding tolerance")
    for column in probability_columns:
        external["source_" + column] = external[column]
    external["source_probability_sum"] = sums
    external[probability_columns] = values / sums[:, None]
    external["published_at"] = pd.to_datetime(external.published_at, utc=True, errors="raise")
    external["kickoff_utc"] = pd.to_datetime(external.kickoff_utc, utc=True, errors="raise")
    external = external[external.published_at.notna() & external.actual.notna() &
                        (external.published_at <= external.kickoff_utc - pd.Timedelta(minutes=cutoff_minutes))]
    outcomes = external.groupby("fixture_id").actual.nunique()
    if outcomes.gt(1).any():
        raise ValueError("Conflicting external fixture outcomes")
    identities = external.sort_values("published_at").drop_duplicates("fixture_id", keep="last").set_index("fixture_id")
    rows, market_rows, inputs, rejected = [], [], {}, {}
    for path in sorted(trials_root.glob("*/trial.json")):
        payload = path.read_bytes()
        # Frozen trial directory names are content hashes, not a timestamp claim.
        digest = hashlib.sha256(payload).hexdigest()
        if path.parent.name != digest:
            raise ValueError(f"Frozen trial content hash mismatch: {path}")
        trial = json.loads(payload)
        inputs[str(path)] = digest
        for row in trial["fixtures"]:
            reason = None
            key = fixture_key(row["home"], row["away"], row["kickoff"])
            kickoff = pd.to_datetime(row["kickoff"], utc=True)
            forecast = row.get("forecast", {})
            stamp = pd.to_datetime(row.get("generated_at"), utc=True)
            imported = pd.to_datetime(trial.get("created_at"), utc=True)
            cutoff = kickoff - pd.Timedelta(minutes=cutoff_minutes)
            if row.get("status") != "recorded_pregame" or trial.get("policy", {}).get("settlement") != "REGULATION_TIME":
                reason = "ineligible_status_or_policy"
            elif pd.isna(stamp) or pd.isna(imported) or max(stamp, imported) > cutoff:
                reason = "not_frozen_by_cutoff"
            elif key not in identities.index:
                reason = "no_exact_external_fixture"
            if reason:
                rejected[reason] = rejected.get(reason, 0) + 1
                continue
            truth = identities.loc[key]
            base = {"fixture_id": key, "home_team": row["home"], "away_team": row["away"],
                    "kickoff_utc": kickoff.isoformat(), "published_at": max(stamp, imported).isoformat(),
                    "actual": truth.actual, "competition": truth.competition, "market": "1x2",
                    "source_path": str(path), "source_sha256": digest,
                    "forecast_kind": "archived_candidate", "model_version": forecast.get("model_version"),
                    "candidate_id": trial.get("candidate_id")}
            candidate, market = base.copy(), base.copy()
            for side in ["home", "draw", "away"]:
                outcome = side if side == "draw" else side + "_win"
                candidate[side + "_probability"] = row["outcomes"][outcome]["probability"]
                market[side + "_probability"] = row["outcomes"][outcome]["bookmaker_margin_removed_probability"]
            market.update(model_version="archived_proportional_devig", forecast_kind="archived_market_comparator")
            for item in [candidate, market]:
                values = np.array([item[s + "_probability"] for s in ["home", "draw", "away"]], float)
                if not np.isfinite(values).all() or (values < 0).any() or not np.isclose(values.sum(), 1):
                    raise ValueError("Invalid archived probability vector")
            rows.append(candidate)
            market_rows.append(market)
    output.mkdir(parents=True, exist_ok=True)
    report = {"external_sha256": hashlib.sha256(external_path.read_bytes()).hexdigest(),
              "external_eligible_fixtures": len(identities), "archived_forecast_rows": len(rows),
              "matched_fixtures": len({r['fixture_id'] for r in rows}), "rejected": rejected,
              "cutoff_minutes": cutoff_minutes, "inputs": inputs, "production_changed": False,
              "external_probability_rule": "Preserve source columns; renormalize sums within 0.00015 of one (four-decimal rounding bound); reject larger discrepancies.",
              "limitations": ["Internal timestamps and hashes do not independently prove historical public availability.",
                              "FH forecasts are archived candidates, not necessarily the active production model.",
                              "Market comparator is not an Elo or Poisson model.",
                              "Exact kickoff plus reviewed aliases only; unmatched fixtures are excluded."]}
    if rows:
        internal = pd.DataFrame(rows).sort_values("published_at").drop_duplicates(["fixture_id", "published_at"])
        market = pd.DataFrame(market_rows).sort_values("published_at").drop_duplicates(["fixture_id", "published_at"])
        matched = external[external.fixture_id.isin(internal.fixture_id)].copy()
        matched = matched.sort_values("published_at").drop_duplicates(["fixture_id", "published_at"])
        for name, frame in [("footballheritage", internal), ("footinsights", matched), ("market", market)]:
            frame.to_csv(output / f"{name}.csv", index=False)
        evaluation = compare(matched, internal, market, cutoff_minutes)
        evaluation["baseline_label"] = "archived bookmaker proportional devig; not Elo/Poisson"
        (output / "comparison.json").write_text(json.dumps(evaluation, indent=2, allow_nan=False), encoding="utf-8")
    (output / "manifest.json").write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--external", type=Path, required=True)
    parser.add_argument("--trials", type=Path, default=Path("data/processed/edge_trials"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = prepare(args.external, args.trials, args.output)
    print(json.dumps({key: value for key, value in result.items() if key != "inputs"}, indent=2))
