# Optional R sport-data collector

This isolated ETL adapter uses the requested R packages without adding R to the
Rust API or production request path. The Python launcher imports hashed JSONL
exports into the existing `data/raw/sport_markets` contract.

| Package | Pinned version | Use |
| --- | --- | --- |
| oddsapiR | 1.0.1 | NCAAB/NFL/NCAAF upcoming events, h2h moneylines, spreads, totals and explicit historical snapshots |
| hoopR | 3.2.0 | Authenticated CollegeBasketballData schedules and opening/unspecified lines |
| ncaahoopR | 1.8.10 | Package-provided team IDs and cross-source name dictionary, retained as research context |

`packages.json` pins all three Git revisions, not moving branches. Setup installs
missing dependencies into `.library/` under this directory and reuses compatible
existing R dependencies. It leaves system/user libraries unchanged. Transitive
dependencies are not frozen: each capture records their installed versions and
R version. The package code licenses do not grant additional upstream data rights.

## Setup and run

R 4.6.1 was used locally. On Windows PowerShell, from the repository root:

```powershell
& 'C:/Program Files/R/R-4.6.1/bin/Rscript.exe' --vanilla pipeline/r/setup.R --bootstrap
& 'C:/Program Files/R/R-4.6.1/bin/Rscript.exe' --vanilla pipeline/r/setup.R --install
& 'C:/Program Files/R/R-4.6.1/bin/Rscript.exe' --vanilla pipeline/r/test_contract.R
```

On another platform use its `Rscript` executable. From `pipeline/`:

```powershell
py -3 -m etl.fetch_r_sport_data --check
py -3 -m etl.fetch_r_sport_data --sports ncaab nfl ncaaf --years 2026 --start-date 2026-11-01 --end-date 2026-11-22
```

The launcher discovers `Rscript` on PATH or under Windows Program Files. Set
`RSCRIPT` to an executable path for another installation. `--check` validates
package pins without provider requests. Source scripts run with `--vanilla`.
On Windows, the launcher selects a UTF-8 locale only for the child R process;
this avoids a janitor/hoopR encoding warning discarding otherwise successful data.

Credentials come from the existing pipeline environment/`.env`. No keys appear
in config JSON, command arguments or manifests. `THE_ODDS_API_KEY` is mapped to
`ODDS_API_KEY`, the variable actually read by oddsapiR. `CBBD_API_KEY` falls back
to the existing shared `CFBD_API_KEY`/`CFBD_API_TOKEN` subscription credential.

`--years` uses season **start** years; 2026 maps to basketball ending-year season
2027. The default date window is seven days before today through fourteen days
after today, inclusive UTC. College API filters are bounded to that window and
specified seasons; the free odds event endpoint uses its provider's upcoming
coverage. CBBD responses hitting its 3,000-game cap are split by date until each
accepted leaf is below the cap; capped parents are retained for audit and not
imported. Repeated identical observations are deduplicated by the shared publisher.

Default `--regions us,us2` asks for US bookmakers across those two provider regions;
the supported region choices are `us`, `us2`, `uk`, `eu`, `au`. Bookmaker coverage
is whatever the provider returns, not a promise of all eight ScoresAndOdds columns.
Prediction-market contracts such as Kalshi are not silently reclassified as
ordinary sportsbook moneylines.

For historical point-in-time odds, add a past timezone-aware timestamp:

```powershell
py -3 -m etl.fetch_r_sport_data --sports ncaab --years 2025 --start-date 2025-11-01 --end-date 2025-11-22 --historical-at 2025-11-08T12:00:00Z
```

At most five seasons, a 400-day college date window, ten requested snapshots and
100 package calls are allowed. `--max-calls` defaults to 20. A package call is not
necessarily one HTTP request or one credit: package internals and provider market/
region multipliers govern actual usage. No plan upgrade or purchase is performed.

## Coverage and safety boundaries

- oddsapiR uses The Odds API account and its existing quota/entitlements; it does
  not bypass exhausted credits or paid historical access. Failed components stop
  further calls to that component in the run while other sources can succeed.
- hoopR's CBBD wrappers return actual nested provider lines. Missing moneyline
  prices stay missing. Opening/unspecified spreads and totals without verified
  observation times are `ARCHIVAL_UNTIMESTAMPED`, not fresh live bets.
- ncaahoopR is primarily a basketball play-by-play package, not an eight-book odds
  feed. Its historical win-probability tooling can impute missing spreads; none of
  those modeled/imputed values are imported as bookmaker prices here. Its ID/name
  datasets are exported without scraping ESPN, automatic fuzzy matching, or
  changing active model identities. Direct ESPN scraping functions are not invoked.
- Package warnings/errors may be swallowed by upstream wrappers. The collector
  requires typed successful results and records an untyped empty return as a
  failure, rather than inventing a successful empty odds capture.
- Historical odds retain actual returned snapshot times separately from retrieval
  times and never enter today's schedule/quote view. Future/in-play quotes, stale
  quotes and incomplete market pairs are checked by the existing Python validators.

Each run stores `r_config.json` (no credentials), redacted `r.log`, package exports
under `r_exports/`, and an R manifest with function names/arguments, package SHAs,
dependency versions, retrieval timestamps and export hashes. These are serialized
**package outputs**, not original HTTP response bodies. The importer verifies
checksums/revisions/scope, then publishes the shared normalized manifest last.
Partial runs preserve usable exports and exit nonzero with explicit failures;
unfinished runs cannot replace the prior usable market capture.
Historical-only date windows (ending before today) default to
`data/raw/research/r_sport_data/`, so a backfill cannot displace the current fixture
feed. `--output-dir` can select another new capture directory explicitly.
Successful R captures supersede their own providers' schedules; they preserve
still-fresh schedules from other providers, such as the existing nflverse and CFBD
inputs. An explicitly empty successful provider refresh clears only that
provider's prior rows. Older manifests retain their conservative legacy behavior.

The usual intelligence refresh can consume a successful imported bundle:

```powershell
py -3 -m etl.betting_intel
```

This adapter does not train/promote models, settle bets, install schedules, or
deploy. Untimestamped lines remain research-only. See
[`../docs/SPORT_MARKET_COLLECTION.md`](../docs/SPORT_MARKET_COLLECTION.md) for the
shared market contract and source terms. No ScoresAndOdds account cookies are used.

## References and checks

Primary documentation: [oddsapiR](https://oddsapir.sportsdataverse.org/),
[hoopR](https://hoopr.sportsdataverse.org/),
[ncaahoopR](https://github.com/lbenz730/ncaahoopR).

Python bridge tests require no R installation or credentials and run in the
existing pytest CI job. A separate CI job installs only `jsonlite`/`digest`, parses
the R scripts and checks nested-line serialization, timestamps and hashes. Live
package/provider calls are local, opt-in operations; CI does not spend API credits.
