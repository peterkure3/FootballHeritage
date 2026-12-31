"""
Transform raw JSON/CSV data into processed Parquet files.
Normalize data, engineer features, and prepare for database loading.
"""

import os
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.append(str(Path(__file__).parent.parent))

from config import (
    FOOTBALL_DATA_ORG_DIR,
    HISTORICAL_CSV_DIR,
    LOG_LEVEL,
    NBA_DATA_DIR,
    PROCESSED_DATA_DIR,
    TEAM_FORM_WINDOW,
    THE_ODDS_API_DIR,
)
from models.data import canonical_matches, historical_frames, merge_prematch_odds

from etl.identities import latest_fixtures
from etl.utils import (
    ensure_dir,
    load_json,
    setup_logger,
)

logger = setup_logger(__name__, LOG_LEVEL)


def normalize_football_data_org_matches(json_files: list[Path]) -> pd.DataFrame:
    """
    Normalize football-data.org match JSON files to DataFrame.
    
    Args:
        json_files: List of JSON file paths
    
    Returns:
        Normalized DataFrame
    """
    all_matches = []
    
    for json_file in sorted(json_files):
        try:
            data = load_json(json_file)
            matches = data.get("matches", [])
            
            for match in matches:
                normalized = {
                    "match_id": match.get("id"),
                    "last_update": match.get("lastUpdated"),
                    "competition": match.get("competition", {}).get("name"),
                    "season": match.get("season", {}).get("startDate"),
                    "date": match.get("utcDate"),
                    "home_team": match.get("homeTeam", {}).get("name"),
                    "away_team": match.get("awayTeam", {}).get("name"),
                    "home_score": match.get("score", {}).get("fullTime", {}).get("home"),
                    "away_score": match.get("score", {}).get("fullTime", {}).get("away"),
                    "status": match.get("status"),
                    "venue": match.get("venue"),
                    "referee": match.get("referees", [{}])[0].get("name") if match.get("referees") else None,
                    "data_source": "football_data_org",
                }
                
                # Calculate result
                if normalized["home_score"] is not None and normalized["away_score"] is not None:
                    if normalized["home_score"] > normalized["away_score"]:
                        normalized["result"] = "home_win"
                    elif normalized["home_score"] < normalized["away_score"]:
                        normalized["result"] = "away_win"
                    else:
                        normalized["result"] = "draw"
                else:
                    normalized["result"] = None
                
                all_matches.append(normalized)
        
        except Exception as e:
            if os.getenv('FH_INCREMENTAL_TRANSFORM', '').lower() == 'true':
                raise
            logger.error(f"Error processing {json_file}: {e!s}")
    
    df = pd.DataFrame(all_matches)
    logger.info(f"Normalized {len(df)} matches from football-data.org")
    return latest_fixtures(df, "match_id")


def normalize_the_odds_api_odds(json_files: list[Path]) -> pd.DataFrame:
    """
    Normalize The Odds API odds JSON files to DataFrame.
    
    Args:
        json_files: List of JSON file paths
    
    Returns:
        Normalized DataFrame
    """
    all_odds = []
    
    for json_file in json_files:
        try:
            data = load_json(json_file)
            events = data.get("events", [])
            fetched_at = data.get("fetched_at")
            
            for event in events:
                event_id = event.get("id")
                home_team = event.get("home_team")
                away_team = event.get("away_team")
                commence_time = event.get("commence_time")
                
                for bookmaker in event.get("bookmakers", []):
                    bookmaker_name = bookmaker.get("key")
                    
                    for market in bookmaker.get("markets", []):
                        if market.get("key") == "h2h":
                            outcomes = market.get("outcomes", [])
                            
                            odds_dict = {
                                "match_id": event_id,
                                "home_team": home_team,
                                "away_team": away_team,
                                "commence_time": commence_time,
                                "bookmaker": bookmaker_name,
                                "updated_at": market.get("last_update") or fetched_at,
                            }
                            
                            for outcome in outcomes:
                                name = outcome.get("name")
                                price = outcome.get("price")
                                
                                if name == home_team:
                                    odds_dict["home_win"] = price
                                elif name == away_team:
                                    odds_dict["away_win"] = price
                                elif name == "Draw":
                                    odds_dict["draw"] = price
                            
                            all_odds.append(odds_dict)
        
        except Exception as e:
            if os.getenv('FH_INCREMENTAL_TRANSFORM', '').lower() == 'true':
                raise
            logger.error(f"Error processing {json_file}: {e!s}")
    
    df = pd.DataFrame(all_odds)
    logger.info(f"Normalized {len(df)} odds records from The Odds API")
    return df


def load_historical_csvs() -> pd.DataFrame:
    """
    Load historical CSV files.
    
    Returns:
        Combined DataFrame from all CSVs
    """
    frames = historical_frames(HISTORICAL_CSV_DIR)
    return canonical_matches(frames) if frames else pd.DataFrame()


def calculate_team_form(df: pd.DataFrame, window: int = TEAM_FORM_WINDOW) -> pd.DataFrame:
    """
    Calculate team form (wins, draws, losses) over last N matches.
    
    Args:
        df: DataFrame with match data
        window: Number of recent matches to consider
    
    Returns:
        DataFrame with form features added
    """
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"], errors='coerce', utc=True).dt.tz_localize(None)
    df = df.sort_values("date")
    
    # Initialize form columns
    df["home_team_wins_last_n"] = 0
    df["home_team_draws_last_n"] = 0
    df["home_team_losses_last_n"] = 0
    df["away_team_wins_last_n"] = 0
    df["away_team_draws_last_n"] = 0
    df["away_team_losses_last_n"] = 0
    
    teams = set(df["home_team"].unique()) | set(df["away_team"].unique())
    
    for team in teams:
        # Get all matches for this team
        team_matches = df[
            (df["home_team"] == team) | (df["away_team"] == team)
        ].copy()
        
        if len(team_matches) < window:
            continue
        
        for idx in team_matches.index:
            # Get previous N matches
            prev_matches = team_matches[(team_matches["date"] < df.loc[idx, "date"]) & team_matches["result"].notna()].tail(window)
            
            if len(prev_matches) == 0:
                continue
            
            wins = 0
            draws = 0
            losses = 0
            
            for _, match in prev_matches.iterrows():
                if pd.isna(match["result"]):
                    continue
                
                if match["home_team"] == team:
                    if match["result"] == "home_win":
                        wins += 1
                    elif match["result"] == "draw":
                        draws += 1
                    else:
                        losses += 1
                else:  # away team
                    if match["result"] == "away_win":
                        wins += 1
                    elif match["result"] == "draw":
                        draws += 1
                    else:
                        losses += 1
            
            # Update form for this match
            if df.loc[idx, "home_team"] == team:
                df.loc[idx, "home_team_wins_last_n"] = wins
                df.loc[idx, "home_team_draws_last_n"] = draws
                df.loc[idx, "home_team_losses_last_n"] = losses
            else:
                df.loc[idx, "away_team_wins_last_n"] = wins
                df.loc[idx, "away_team_draws_last_n"] = draws
                df.loc[idx, "away_team_losses_last_n"] = losses
    
    logger.info(f"Calculated team form for {len(teams)} teams")
    return df


def calculate_goal_difference(df: pd.DataFrame, window: int = TEAM_FORM_WINDOW) -> pd.DataFrame:
    """
    Calculate average goal difference over last N matches.
    
    Args:
        df: DataFrame with match data
        window: Number of recent matches to consider
    
    Returns:
        DataFrame with goal difference features added
    """
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"], errors='coerce', utc=True).dt.tz_localize(None)
    df = df.sort_values("date")
    
    df["home_team_avg_gd_last_n"] = 0.0
    df["away_team_avg_gd_last_n"] = 0.0
    
    teams = set(df["home_team"].unique()) | set(df["away_team"].unique())
    
    for team in teams:
        team_matches = df[
            (df["home_team"] == team) | (df["away_team"] == team)
        ].copy()
        
        if len(team_matches) < window:
            continue
        
        for idx in team_matches.index:
            prev_matches = team_matches[(team_matches["date"] < df.loc[idx, "date"]) & team_matches["result"].notna()].tail(window)
            
            if len(prev_matches) == 0:
                continue
            
            goal_diffs = []
            
            for _, match in prev_matches.iterrows():
                if pd.isna(match["home_score"]) or pd.isna(match["away_score"]):
                    continue
                
                if match["home_team"] == team:
                    gd = match["home_score"] - match["away_score"]
                else:
                    gd = match["away_score"] - match["home_score"]
                
                goal_diffs.append(gd)
            
            if goal_diffs:
                avg_gd = np.mean(goal_diffs)
                
                if df.loc[idx, "home_team"] == team:
                    df.loc[idx, "home_team_avg_gd_last_n"] = avg_gd
                else:
                    df.loc[idx, "away_team_avg_gd_last_n"] = avg_gd
    
    logger.info(f"Calculated goal difference for {len(teams)} teams")
    return df


def merge_odds_with_matches(matches_df: pd.DataFrame, odds_df: pd.DataFrame) -> pd.DataFrame:
    """
    Merge odds data with matches data.
    
    Args:
        matches_df: DataFrame with match data
        odds_df: DataFrame with odds data
    
    Returns:
        Merged DataFrame
    """
    return merge_prematch_odds(matches_df, odds_df)


def transform_data():
    """Main transformation pipeline."""
    from etl.transform_nba_odds import transform_nba_data
    
    logger.info("Starting data transformation")
    
    # Ensure output directory exists
    ensure_dir(PROCESSED_DATA_DIR)
    
    # Process football data
    logger.info("Processing football data...")
    football_data_org_files = list(FOOTBALL_DATA_ORG_DIR.glob("matches_*.json"))
    the_odds_api_files = list(THE_ODDS_API_DIR.glob("odds_*.json"))
    
    # Normalize data from different sources
    football_matches = pd.DataFrame()
    if football_data_org_files:
        logger.info(f"Processing {len(football_data_org_files)} football-data.org files")
        football_matches = normalize_football_data_org_matches(football_data_org_files)
    
    odds_data = pd.DataFrame()
    if the_odds_api_files:
        logger.info(f"Processing {len(the_odds_api_files)} The Odds API files")
        odds_data = normalize_the_odds_api_odds(the_odds_api_files)
    
    # Load historical data
    historical_data = load_historical_csvs()
    
    # Combine all match data
    frames = [historical_data, football_matches]
    all_matches = canonical_matches(frames) if any(not f.empty for f in frames) else pd.DataFrame()
    
    if not all_matches.empty:
        # Calculate features
        all_matches = calculate_team_form(all_matches)
        all_matches = calculate_goal_difference(all_matches)
        
        # Merge with odds if available
        if not odds_data.empty:
            all_matches = merge_odds_with_matches(all_matches, odds_data)

        # Cleanup: remove rows with missing critical fields before saving
        critical_columns = [col for col in ["match_id", "home_team", "away_team"] if col in all_matches.columns]
        if critical_columns:
            before_count = len(all_matches)
            all_matches = all_matches.dropna(subset=critical_columns)
            removed_count = before_count - len(all_matches)
            if removed_count > 0:
                logger.info(f"Removed {removed_count} rows with missing critical data before saving processed matches")
        
        # Save processed data
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_file = PROCESSED_DATA_DIR / f"matches_processed_{timestamp}.parquet"
        all_matches.to_parquet(output_file, index=False)
        logger.info(f"Saved processed football matches to {output_file}")
    
    # Process NBA data
    logger.info("Processing NBA data...")
    transform_nba_data()
    
    logger.info("Data transformation completed")


def main() -> None:
    """Main entry point."""
    try:
        if os.getenv('FH_INCREMENTAL_TRANSFORM', '').lower() == 'true':
            from importlib.metadata import version

            from etl.incremental import run_checkpointed
            base = Path(__file__).resolve().parents[1]

            def inputs():
                return [*FOOTBALL_DATA_ORG_DIR.glob('matches_*.json'),
                        *THE_ODDS_API_DIR.glob('odds_*.json'),
                        *HISTORICAL_CSV_DIR.glob('*.csv'),
                        *NBA_DATA_DIR.glob('nba_odds_*.json'),
                        *NBA_DATA_DIR.glob('nba_scores_*.json'),
                        *base.joinpath('etl').glob('*.py'),
                        *base.joinpath('models').glob('*.py'), base / 'config.py']

            def outputs():
                # The loader consumes the latest artifact of each kind. Do not
                # rehash years of old processed backups to verify a checkpoint.
                latest = [max(PROCESSED_DATA_DIR.glob(pattern), default=None)
                          for pattern in ('matches_processed_*.parquet',
                                          'nba_odds_processed_*.parquet',
                                          'nba_scores_processed_*.parquet')]
                return [path for path in latest if path is not None]

            changed = run_checkpointed(
                PROCESSED_DATA_DIR / '.transform-checkpoint.json', inputs,
                outputs,
                transform_data,
                f'v1:form={TEAM_FORM_WINDOW}:pandas={pd.__version__}:numpy={np.__version__}:arrow={version("pyarrow")}')
            logger.info('Transform checkpoint: %s', 'processed' if changed else 'unchanged, verified outputs')
        else:
            transform_data()
    except Exception:
        logger.exception("Transformation failed")
        sys.exit(1)


if __name__ == "__main__":
    main()
