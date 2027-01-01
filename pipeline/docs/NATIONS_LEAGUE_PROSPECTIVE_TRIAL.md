# Frozen Nations League accuracy trial

The user approved fresh pre-kickoff validation following the independent research
review. This trial measures selected 90-minute home/draw/away predictions. It does
not activate the model, place bets or establish profitability.

The protocol was frozen at **2026-11-16 09:50:48 UTC**, before its first input
capture and first forecast. Study ID:
`304bc41a50db29e379b620076917b411b5bef4410370a79ba0bd0dbdbd80f21b`.

## Prespecified policy

- Select the highest-probability outcome when model confidence is at least 70%.
- Keep every eligible forecast, including below-threshold abstentions. Retain
  observed exclusions and their reasons; coverage includes these observations.
- Pin the audited model, dataset, metadata and prediction-code checksums. The
  fitted model stays frozen; state may incorporate newly observed earlier results.
- Require exact pre-kickoff fixtures corroborated by OddAlerts and OddsPortal,
  input captures within 15 minutes, known venue country, at least five historical
  games per team and team history no older than 14 days.
- Restrict scope to provider-verified league groups, within seven days. Unknown
  recent results or venue information cause exclusion. Results from the same UTC
  day are withheld from features.
- Store the first eligible forecast immutably per provider fixture ID. A later
  cycle cannot change its winner, confidence, selection or kickoff.
- Settle only exact fixtures with a completed regulation score, source observations
  after kickoff and agreement with the official UEFA results article.
- Require at least **100 settled selections across 20 selected match days** and
  at least **20% coverage**. Freeze the first complete chronological cohort reaching
  those counts, including its entire last day. All its forecasts must be settled;
  cancellations or changed kickoffs are not silently dropped to obtain a pass.
- To establish paper accuracy evidence, require observed accuracy and the lower
  bounds of both the 95% Wilson and match-day bootstrap intervals to reach 80%.
  Evaluate the cohort once. Later results cannot rescue a failed frozen cohort.
- Report both selected accuracy and accuracy over all eligible forecasts. Model
  confidence is not a guarantee, and selective accuracy is not all-fixture accuracy.

The remaining 2026 fixtures cannot supply 100 selections across 20 match days.
This is a long-running collection protocol, potentially spanning later group-phase
editions. It cannot justify immediate activation. Future official result articles
are discovered through actual UEFA links; unavailable or unrecognized inputs fail
closed. No claim is made that today's source availability will persist.

## Storage and operation

The study is local at `pipeline/data/processed/nations_accuracy_trial_20261116/`.
`protocol.json` is a checksummed envelope. `candidate/` holds frozen artifacts;
`forecasts/`, `observations/`, `settlements/` and `assessments/` use atomic,
checksummed records. The existing trial writer's exclusive publication logic is
reused. This accuracy study is separate from the existing bookmaker/EV trial.

First live capture:
`pipeline/data/raw/nations_trial_inputs/20261116T0952042802012Z/`.
It retained 16 eligible forecasts: five selections and eleven abstentions. Two
other fixtures failed the history-age rule. All five selections were pending when
recorded. Every eligible forecast was generated before kickoff; no historical
prediction was relabelled as prospective.

From the workspace root, run a collection and settlement cycle:

```powershell
.\scripts\run-nations-validation.ps1
```

It uses Scrapling for the bounded public sources and international archive, then
the model environment for recording and settlement. The runner checks study
integrity before fetching. Outside even-year group-phase months it skips network
collection when all recorded fixtures are settled. After formal assessment it
also stops fetching. Logs are in `pipeline/logs/nations-validation/`.

To inspect progress, from `pipeline/`:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m scripts.run_nations_validation summary --trial-dir data/processed/nations_accuracy_trial_20261116
```

`scripts/register-nations-validation.ps1` registers a hidden two-hour task for the
logged-in user, with overlapping task instances ignored and a 20-minute execution
limit. It does not replace a different task using the same name. Actual registration
status is recorded in the trial-start deliverable.

The task cannot guarantee predictions while the computer is off or the user is
logged out. Missed forecasts are not reconstructed after kickoff. Input/feature
code changes require a new validated study; never edit a frozen protocol to make
a later version look pre-registered. Passing paper accuracy evidence does not
automatically promote the model or prove ROI.
