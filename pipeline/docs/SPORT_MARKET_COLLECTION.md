# NCAAB, NFL and NCAAF market collection

An optional [R collector](../r/README.md) uses pinned oddsapiR, hoopR and ncaahoopR
packages and imports their exports into this same market-file contract. Run
`py -3 -m etl.fetch_r_sport_data --sports ncaab nfl ncaaf` after its one-time setup.

From `pipeline/`, with the pipeline Python dependencies installed:

```powershell
py -3 -m etl.fetch_sport_market_data --sports ncaab nfl ncaaf --years 2025 2026
```

Select one sport with `--sports nfl` (or `ncaab`, `ncaaf`). Direct execution also
works from outside the pipeline directory:

```powershell
py -3 "D:\Github\FootballHeritage\pipeline\etl\fetch_sport_market_data.py" --sports ncaab --years 2026
```

`--years` means season **start** years. For NCAAB, 2025 maps to CBBD season 2026
(2025/26); 2026 maps to season 2027. The default is the previous/current start
year. At most five seasons and 100 requests are allowed; `--max-requests` defaults
to 60. Actual API charges can exceed the request count: markets/regions and
historical endpoints have different credit costs. No subscriptions are purchased.

To request a historical point-in-time odds snapshot explicitly:

```powershell
py -3 -m etl.fetch_sport_market_data --sports nfl --years 2025 2026 --historical-at 2025-11-08T12:00:00Z
```

Repeat `--historical-at` for up to ten timestamps. They must be timezone-aware and
in the past. This uses `/v4/historical/sports/{sport}/odds`, records the actual
returned snapshot (which must be no later than the requested time), and excludes
fixtures that had already started at that snapshot. Filtering the live endpoint
by an old kickoff date is **not** historical odds collection. The older
`fetch_historical_nba_odds.py` is not reused because it uses that live endpoint.

## Sources and credentials

| Source | Data | Configuration |
| --- | --- | --- |
| The Odds API | Upcoming events; US bookmaker moneylines, spreads and totals; explicit historical snapshots | `THE_ODDS_API_KEY` |
| CollegeBasketballData | Season schedules, opening and unspecified current/final lines | `CBBD_API_KEY`, falling back to the shared `CFBD_API_KEY`/`CFBD_API_TOKEN` |
| CollegeFootballData | Season schedules and lines for FBS-participant games | `CFBD_API_KEY` or `CFBD_API_TOKEN` |
| nflverse `nfldata/data/games.csv` | NFL schedules, results, moneylines, spreads, totals and contextual fields | Public published CSV |

The companion basketball API authorizes the existing shared subscription key;
its [official repository](https://github.com/CFBD/cbb-api) documents cross-API key
support. Its game and lines responses are capped at 3,000 games, so the collector
recursively bisects date windows until each accepted response is below that cap.
Inclusive windows are separated by one microsecond. A request budget failure or
unresolved cap is reported as partial coverage, never a complete season.

The Odds API's [documentation](https://the-odds-api.com/liveapi/guides/v4/index.html)
requires paid-plan access for historical snapshots. Its free events endpoint can
still supply schedules when odds credits are exhausted. HTTP 401/402/403/429
stops further requests to that provider component for the run; access failures are
not repeatedly retried. Each request has a timeout and a short collection delay.

Source terms were reviewed on November 8, 2026:

- [The Odds API terms](https://the-odds-api.com/terms-and-conditions.html) permit
  storage, research, models and application display, while restricting standalone
  raw-data resale/redistribution.
- [CollegeFootballData/CollegeBasketballData terms](https://collegefootballdata.com/terms)
  permit private API caching, commercial applications and derived models, while
  restricting raw-data redistribution and quota evasion. Credentials stay server-side.
- [nflreadr's source and terms notes](https://nflreadr.nflverse.com/) distinguish the
  package's MIT code license from the underlying data owners' rights. No new
  universal redistribution license is assumed for the published CSV.
- Bovada, Cloudbet and ESPN website terms restrict commercial copying/automated
  collection. This collector does not scrape those sites or bypass their controls.
  The Scrapling skill was consulted; approved API feeds and the published CSV
  provide this task's collected data, so no browser scraping dependency was needed.

## Files, timestamps and downstream use

Each run creates an isolated `data/raw/sport_markets/<UTC timestamp>/` directory:

- `*.raw`: original source bodies, with any echoed credential redacted.
- `fixtures.jsonl`: provider-scoped identities, kickoff, season, venue/neutral-site
  information and completion/TBD flags where supplied. Raw schedules additionally
  retain results, attendance, rankings/Elo fields or NFL contextual fields.
- `upcoming.jsonl`: future scheduled fixtures within 14 days; completed, TBD and
  explicitly nonscheduled games are excluded.
- `odds.jsonl`: normalized prices or lines, with bookmaker, market, selection,
  source reference, capture time and timing classification.
- `manifest.json`: source URLs without keys, safe request parameters, HTTP/credit
  metadata, hashes, row counts, failures and a complete/partial status. Published
  last; unfinished directories have no usable manifest.

All three supported markets are collected where the source supplies them.
American prices are converted to decimal. NFL spread signs follow the
[nflverse dictionary](https://raw.githubusercontent.com/nflverse/nflreadr/main/data-raw/dictionary_schedules.csv):
a positive `spread_line` means the home team is favored, so its selected-team
handicap is negative. NFL kickoff times are converted from Eastern time with
daylight-saving rules. Missing kickoff times are retained only in raw captures.
Missing prices remain missing; the collector does not invent -110 or other prices.

The timing classes have different uses:

| Class | Meaning | Production quote eligibility |
| --- | --- | --- |
| `CURRENT` | Provider-timestamped, pregame quote, at most 30 minutes old | Eligible for existing h2h checks |
| `HISTORICAL_SNAPSHOT` | Quote from a validated point-in-time provider snapshot | Research only |
| `ARCHIVAL_UNTIMESTAMPED` | Published line/price without verified pregame observation time | Research only |

Timestamp validation checks provider fields and ordering; it does not independently
prove when a bookmaker price was publicly available or executable.

College API and nflverse archived lines are **not** claimed to be complete closing
prices or prices available at a forecast cutoff. `OPENING` records preserve the
provider's opening-line designation, but still have no invented availability
timestamp. Spread/total records without prices have `decimal_odds: null` and are
line observations, not executable bets. Raw completed-game and postgame fields
must not be used as pregame features without a separate timestamp/leakage audit.

`etl.betting_intel.load_raw` reads the newest fresh schedule capture per sport/provider, verifies
normalized-file hashes, and supplies schedules within the existing seven-day
publication horizon. Only fresh `CURRENT` h2h pairs can supply live offers;
archives cannot become EV/arbitrage inputs. NFL native team codes reuse the
existing `models.gridiron_sources` mapping. Provider IDs are retained and fixtures
merge only through existing exact-name/kickoff rules; college provider aliases
are not guessed. Counts across providers can therefore include the same game.

A partial run exits 1 while retaining successful components and recording the
blockers. This does not change active models, train/calibrate candidates, settle
financial bets, schedule jobs, refresh the published intelligence snapshot or
deploy services. Re-run the existing publication workflow when appropriate.

## Displaying collected fixtures

After collection, refresh the local intelligence snapshot with:

```powershell
py -3 -m etl.betting_intel
```

The sport endpoint returns a separate `fixtures` list alongside `predictions`.
Every eligible upcoming schedule entry remains visible even if its `prediction`
is null. The sport Predictions pages show those games with “Prediction unavailable”
and no invented probabilities or prices. Best Picks still requires an eligible
forecast. Candidate generation retains its existing bounded per-sport limit,
training-history checks and tie-policy checks; this refresh does not promote models.

## November 8 local capture

Run `20261108T091814153914Z` made 38 requests for the 2025 and 2026 start seasons:

| Sport | Provider fixture records | Upcoming records (14 days) | Archive line/price rows | Rows for already-started games |
| --- | ---: | ---: | ---: | ---: |
| NCAAB | 12,344 | 727 | 59,910 | 59,802 |
| NFL | 584 | 56 | 2,604 | 2,442 |
| NCAAF | 1,864 | 125 | 22,358 | 22,064 |

These are provider records/market observations, not unique match or complete
bookmaker-coverage counts. The seven-day production adapter loaded 391 NCAAB,
30 NFL and 95 NCAAF provider fixtures; exact existing merge rules reduced NFL to
16 fixtures. None received an invented current quote.

Fresh multi-market quotes and verified historical snapshots remain unavailable:
The Odds API returned HTTP 401 with `OUT_OF_USAGE_CREDITS`; a historical request
was also denied. No usable current quotes or timestamped historical snapshots were
saved. Restore provider quota and ensure historical entitlement, then rerun the
commands above. The archived lines and upcoming schedules are already saved.
