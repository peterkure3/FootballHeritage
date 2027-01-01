# UEFA Nations League collection and research

`UNL` is registered in `football_competitions.py`, including the public sportsbook
whitelist, competition aliases and `soccer_uefa_nations_league`. The Odds API sport
is configured, but no paid provider request was made for this task.

Run these commands from `pipeline/`. Scraping uses the optional environment with
`requirements-scraping.txt`; model commands use the existing model environment.

```powershell
.\.venv-scrapling\Scripts\python.exe -X utf8 -m etl.fetch_nations_league --browser
.\.venv-scrapling\Scripts\python.exe -X utf8 -m etl.fetch_international_history
.\.venv-scrapling\Scripts\python.exe -X utf8 -m etl.fetch_nations_squads
```

Every successful capture retains its source, observed time and SHA-256 checksum.
The collector observes crawl policies, bounds requests and records denied sources.
`--replay <capture>` reparses frozen pages into a new output directory without
network access. Failed or interrupted captures never enter the history loader.

The supplied OddAlerts and OddsPortal pages yielded current fixtures, group-phase
results, aggregate current prices and individual bookmaker archive prices.
FootyStats returned 403 through both HTTP and the Scrapling browser. Older seasons
on the supplied sites were disallowed by their robots policies. OddsPortal archive
pagination is reported; this collector does not claim complete historical coverage.

With the user's approval, international results were supplemented from
[martj42/international_results](https://github.com/martj42/international_results)
under CC0. Official current competition rosters came from
[UEFA](https://www.uefa.com/uefanationsleague/teams/). Rosters are separate from
confirmed match lineups. Source pages and images are not republished by the app.

## Models and backtesting

The existing isolated league trainer accepts `UNL` and retains its 1,000-game
minimum. The approved international research path is separate:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m models.international_research --archive <international-capture> --capture <nations-capture> --output-dir <new-model-directory>
.\.venv\Scripts\python.exe -X utf8 -m scripts.review_international_model --run-dir <model-directory> --output <new-review.json>
```

It compares logistic regression and gradient boosting. Selection uses the 2022
Nations League group phase. The selected estimator is refitted through August
2024, calibrated on September/October 2024 Nations League games and tested on
later Nations League group games. Features use earlier days only. Neutral venues
remove the Elo home advantage; unknown venue flags are not silently imputed.

The dataset uses national-team friendlies since 2000 and starting-year Nations
League group games. Knockouts, shootouts and the known Switzerland–Ukraine 2020
and Romania–Kosovo 2024 administrative awards are excluded. The source contains
final scores including extra time; the group restriction avoids that ambiguity in
the target competition. Friendly records lack duration metadata, so unusual
nonstandard friendlies remain a research limitation.

No market or squad features enter these models. Historical prices lack verified
pre-kickoff observation times. They cannot validate a betting ROI claim. Current
aggregate best prices are not an executable offer from a single bookmaker.

The research command writes both candidates, a calibrated selected model, its
dataset, holdout probabilities, metrics and artifact hashes. The independent
review replays the saved model, verifies fixtures and temporal splits, recalculates
metrics and reports day-block bootstrap intervals. It never activates a model.

`scripts.report_nations_league` combines the captures, official squads, available
form and model evidence. Form covers the available friendlies and Nations League
group games, not every international competition. Current rosters are not used to
reconstruct historical squads.

## Verification

```powershell
.\.venv-scrapling\Scripts\python.exe -X utf8 -m unittest discover -s tests -p 'test_nations*.py' -v
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -p test_international_research.py -v
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -p test_league_predictions.py -v
```

Source parser tests require Scrapling and explicitly skip when that optional
dependency is absent. Integrity and model tests do not require a browser.
The delivery evidence is in `stages/03-build/output/nations-league-20261116/`.
Production model promotion, UI deployment, database imports and scheduling are
separate from this research implementation.
