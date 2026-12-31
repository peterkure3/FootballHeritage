# Active Nations League model and result updates

On 16 November 2026 the user explicitly requested activation after reviewing the
59.42% retrospective accuracy. The expanded calibrated international model is now
active for Nations League group fixtures. **The 80% target remains unverified.**
Original research metrics and the separate frozen prospective study are unchanged.

The activation receipt is `models/model_store/nations_league/serving.json`, pointing
to `international_expanded/20261116_complete` within the model store. It records
the user's instruction, measured accuracy and exact model/metrics checksums.
The model verifies its feature schema and hashes on each forecast run.

From the repository root, update official results and refresh active forecasts:

```powershell
.\scripts\update-nations-league.ps1
```

This uses Scrapling to collect the public UEFA match feed with checked crawl
policy, pagination, observation times and retained-payload hashes. The scraping
and model environments are selected automatically. The default edition ends in
2027 (2026/27); for a later edition pass its ending year:

```powershell
.\scripts\update-nations-league.ps1 -SeasonYear 2029
```

The updater imports missing fixtures, updates played regulation-time results and
publishes eligible upcoming group forecasts for the next seven days. UEFA's
`UPCOMING` maps to `SCHEDULED`; live scores never become completed labels.
Extra time and penalties do not change regulation-time 1X2 results. Known awarded
matches, missing venue flags and unverified score metadata are excluded.
Stored settled scores that disagree with the official source abort the transaction
for review. A repeat unchanged capture leaves existing database rows unchanged.
Official IDs receive a checked negative namespace when importing new fixtures;
an existing unambiguous competition/day/team identity keeps its original ID.

Raw captures remain under `data/raw/nations_official_updates/`. Result history is
retained across editions in `data/processed/nations_league_results.json`; each
update writes an audit under `data/processed/nations_league_updates/`.
The script rejects captures older than 24 hours. Forecast features use earlier
UTC days only. The updater does not retrain or automatically change the active
candidate, and no recurring update schedule was added by this change.

Forecasts are written to `data/processed/nations_league_predictions.json`.
The existing prediction-dashboard API merges this separate snapshot with domestic
league forecasts. Only forecasts matching the current Nations League activation
receipt can be active. Domestic forecast publication cannot overwrite this file.
The API's global `active_model_version` continues to describe the generic model;
the fixture's `prediction.model_version` identifies this Nations League model.

Verify the running local API from `pipeline/`:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m scripts.verify_nations_active
```

The verifier requires eligible upcoming forecasts; it fails outside an upcoming
cohort rather than claiming an empty response proves active prediction serving.
First activation imported 156 current-edition fixtures: 138 finished, two live,
16 upcoming. HTTP verification returned all 16 active forecasts with identical
saved probabilities. The PowerShell runner was tested with another live capture,
which left all 156 database records unchanged and refreshed the 16 forecasts.

To deliberately select another reviewed locally trained compatible artifact:

```powershell
.\scripts\update-nations-league.ps1 -Activate -ModelRun 'models/model_store/international_expanded/NEW_RUN'
```

For rollback, set `active` to `false` in the Nations League activation receipt;
the API then ignores its snapshot. Previous receipts are backed up on subsequent
activations. This does not alter the original trial's candidate or ledgers.

Verification evidence: `stages/04-test/output/nations-active-20261116.json`.
Five new activation/updater tests and seven existing league-prediction tests pass;
the seven expanded-data tests also passed during the first activation test run.
The independent frozen study's integrity check still passes.
