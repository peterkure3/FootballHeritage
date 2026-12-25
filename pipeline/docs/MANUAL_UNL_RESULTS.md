# Manual Nations League results update

From the repository root, run:

```powershell
.\pipeline\.venv\Scripts\python.exe .\pipeline\etl\update_unl_results.py
```

Preview without changing stored results:

```powershell
.\pipeline\.venv\Scripts\python.exe .\pipeline\etl\update_unl_results.py --dry-run
```

`--season-year 2027` selects the 2026/27 edition and is the default. Use the ending
year of another Nations League edition when needed. You can also run
`python -m etl.update_unl_results` from `pipeline/` in the model environment.

The script uses `.venv-scrapling` for public official UEFA collection and the
model environment for PostgreSQL updates. Install `requirements-scraping.txt`
in the scraping environment and configure the normal pipeline database settings.
It works independently of the uncommitted Nations League research modules.

Only finished men's senior Nations League regulation-time scores are accepted.
Live matches, upcoming fixtures and known administrative awards never settle
results. Stored conflicting final scores and ambiguous fixture identities abort
the database transaction. Missing completed fixtures are inserted with checked
provider IDs in a separate negative namespace. Repeating an unchanged capture
leaves the corresponding database records unchanged.

The capture stores match-level results and response checksums, not player profiles.
Captures are under `pipeline/data/raw/unl_manual_results/`; update receipts are
under `pipeline/data/processed/nations_league_updates/`. Verified history is retained
in `pipeline/data/processed/nations_league_results.json` across editions.
`--capture PATH` reuses this script's own capture format, provided it is no more
than 24 hours old and its edition matches `--season-year`.

This command updates results only. It does not retrain, activate models, regenerate
forecasts or add a recurring schedule.
