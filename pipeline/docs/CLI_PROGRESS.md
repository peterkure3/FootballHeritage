# Daily CLI progress monitor

The existing daily runner now displays all 13 task identifiers, in their existing
order, with 40-character ASCII bars, status, work percentage and elapsed duration.
No ETL commands, dependencies, transactions or scheduling rules change. Official
football HTTP 429 responses now receive bounded, provider-directed retries.

From `pipeline/`, install the updated environment and run your normal command:

```powershell
.\setup_automation.bat
.\run_pipeline.bat daily --public-only
```

Remove `--public-only` when paid-provider access is configured. Existing daily
batch wrappers and scheduled tasks automatically use the monitor. All 13 rows
remain visible: configuration omissions are marked `[SKIP]`.

```powershell
.\run_pipeline.bat daily --progress plain
.\run_pipeline.bat daily --progress off
```

`auto` (default) uses in-place rendering in an ANSI-capable interactive terminal
at most five times per second. Colorama enables Windows ANSI compatibility;
termcolor colors task names/bars and status labels independently. `NO_COLOR`
disables colors, including when set to an empty string. Redirected output, dumb
terminals and terminals smaller than 80 columns by 24 lines use ordinary,
uncolored lines. A terminal resize also switches to plain output for the rest
of the run so cursor rewinds cannot corrupt wrapped rows.
`plain` forces those lines; `off` preserves the original `[daily] task` display.
There is no rendering thread and no change to the sequential scheduler.

| State | Meaning |
|---|---|
| `[WAIT]` | Not started |
| `[RUN]` | Process is executing; `--%` means its work total is unknown |
| `[OK]` | Child exited successfully |
| `[FAIL]` | Failed, timed out, or interrupted; full details remain in its log |
| `[SKIP]` | Intentionally omitted, or explicitly blocked by a failed dependency |

A running task at 0% remains `[RUN]`. Work can reach 100% before process exit,
for example while a final transaction is committing. It does **not** become
`[OK]` until the runner receives exit code zero. Failed work never contributes
successful completion to the overall bar. Blocked dependencies retain their
existing failure semantics and the job returns its existing nonzero exit code.
Cursor visibility and color state are restored on exit, including interruption.

The overall bar uses equal task weights initially. It combines successful tasks
with explicitly measured work for running tasks. If work totals are unknown,
the display labels the metric `successful-task weights`. Intentional skips are
excluded from its denominator; dependency-blocked skips are not. A successful
100% pipeline requires a valid terminal state, not merely filled work bars.

For measured runtime costs, supply an optional JSON object, for example
`{"load": 3, "predictions": 2}`, using exact task identifiers:

```powershell
.\run_pipeline.bat daily --progress-weights path\to\weights.json
```

Weights must be finite positive numbers. Unspecified tasks retain weight 1.

## Work reporting and logs

Measured counts currently cover saved official/paid football API responses,
processed form competitions, generated forecasts, and the three written export
files. Cached responses count as processed payloads, not new network calls.
Other tasks intentionally display indeterminate progress. No log text, elapsed
time, guessed duration or invented record total is converted into a percentage.

Existing child stdout/stderr stay in `logs/automation/<run>/TASK.log`. Optional
structured counts go to bounded, atomic `TASK.progress.json` files beside them.
The runner polls these files for numeric work reports. Child updates cannot change
task lifecycle state or exit codes. Malformed or unavailable telemetry is ignored;
it cannot turn an unsuccessful job into a success or fail a working ETL job.

The display also describes each task, its module, timeout and full log path.
Structured INFO/WARNING/ERROR log messages appear live above the progress display,
with credential redaction and terminal controls removed. Reads are bounded to
64 KiB and at most eight messages per poll; full logs remain on disk. Unstructured
child output remains in the log. Work-count rows show completed/total units.
On failure, a bounded log tail supplies a concise redacted error cause, which is
also saved as `diagnostic` in `run.json`. Diagnostic text never sets percentages
or overrides process exit codes. These details apply to daily and weekly runs.

Official football HTTP 429 responses are retried up to three attempts. The fetcher
uses `Retry-After` (seconds or HTTP date), the provider's `Wait N seconds` message,
or a 60-second fallback, with a one-second margin capped at 120 seconds. Longer
cooldowns fail visibly. HTTP 401/403 responses are not retried by this change.

An existing script can report a reliable unit without depending on a renderer:

```python
from cli_progress import ProgressReporter

reporter = ProgressReporter.from_environment()
# Report only after the corresponding work actually completes.
reporter.update("load", completed=committed_records, total=total_records,
                unit="committed records")
```

Without the runner's task-scoped environment, this reporter is a no-op. Child
updates are throttled, except final measured work. A zero/unknown total remains
indeterminate until successful process completion. The reusable `PipelineProgress`
and parent `ProgressReporter` support synchronized updates from concurrent task
workers and explicit retries, while the current runner retains its own sequencing
and existing external Task Scheduler retry policy.

## Safe demonstration and tests

These demonstrations replace execution with mock work. They make no API requests,
spawn no pipeline jobs, and access no databases. Temporary run artifacts are cleaned
up automatically; demo percentages are explicitly labeled as mock work.

```powershell
.venv\Scripts\python.exe -m scripts.demo_pipeline_progress
.venv\Scripts\python.exe -m scripts.demo_pipeline_progress --plain
.venv\Scripts\python.exe -m scripts.demo_pipeline_progress --plain --fail football_fetch
.venv\Scripts\python.exe -m pytest -q tests/test_cli_progress.py tests/test_pipeline_automation.py
```

The failure demonstration returns nonzero and shows dependent tasks as blocked.
Full verification uses `python -m pytest -q tests`; it does not require a live
daily pipeline run. Use `--progress plain` for older consoles that do not handle
ANSI cursor controls correctly.

## Weekly retraining

The existing weekly launcher now uses the same monitor with a **WEEKLY RETRAIN**
heading and the two actual jobs, `football_candidate` and `league_candidates`.
It retains their original order, six-hour task timeouts, independent failure
handling and candidate-only output. Neither job automatically activates a model.

```powershell
.\run_weekly_retrain.bat
.\run_weekly_retrain.bat --threads 4 --trees 100
.\run_pipeline.bat weekly --progress plain --training-args --threads 4
.\run_pipeline.bat weekly --dry-run
.venv\Scripts\python.exe -m scripts.demo_pipeline_progress --job weekly --plain
```

The legacy weekly batch file still forwards its arguments to the **global trainer**.
Use `run_pipeline.bat weekly` for runner options such as `--progress`, `--dry-run`
and `--progress-weights`; put trainer flags last, after `--training-args`.

The odds-aware global trainer reports its 12 completed fitting stages, then
completed evaluation and bundle saving (14 real units). The stacking alternative
reports its initial fit, refit, calibration, evaluation and bundle saving (5 units).
A fit in progress never advances its completed-stage count just because time passes.
Existing detailed training/ETA messages remain in `football_candidate.log`.

The league trainer advances after each league bundle has completed training,
evaluation, artifact replay checks and its root report write. The total is the
number of requested leagues. Partial or failed fits are never counted as completed
bundles, and optional telemetry failures cannot abort a successful training stage.
The runner still waits for a zero process exit before marking either job `[OK]`.

Weekly weight files use `football_candidate` and `league_candidates`, for example
`{"football_candidate": 2, "league_candidates": 3}`. Task names and bars align in
80 columns; individual durations are omitted when needed to fit longer weekly
names, while overall elapsed time remains visible. The weekly demonstration is
fully mocked and never trains or publishes a real model.
