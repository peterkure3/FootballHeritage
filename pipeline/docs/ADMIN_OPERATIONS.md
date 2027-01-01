# Admin terminal tasks

Open **Admin dashboard → Pipeline and backend tasks**. Choose a task and select
**Run dry run**. The table polls every three seconds and retains the latest 20
runs across page reloads. Expand **View steps** to inspect the plan.
For execution, clear **Dry run**, check the data-change confirmation and select
**Run task**. Closing the page does not stop the worker.

## Reviewed task catalog

| Task ID | Existing terminal operation | Effect |
| --- | --- | --- |
| `daily` | `scripts.run_pipeline daily` | Fixtures, odds, form, forecasts, backend sync and reports |
| `daily-local` | `scripts.run_pipeline daily-local` | Daily refresh without backend sync |
| `markets` | `scripts.run_pipeline markets` | Regional prices, snapshots and report export |
| `weekly` | `scripts.run_pipeline weekly` | Train candidates; active-model promotion stays separate |
| `report` | `scripts.run_pipeline report` | Export existing market evidence |
| `backend-sync` | `sync_to_backend` | Synchronize fixtures and odds into backend events |

Commands run as `python -m MODULE` using the API's Python runtime. Pipeline dry
runs execute the existing runner's `--dry-run` parser and plan. They do not fetch
data, train models, or write pipeline/backend data. Backend sync dry runs execute
`sync_to_backend --dry-run`, which reads both databases using read-only sessions
and rolls back without applying changes. Both modes create operational receipts
and local logs.

## API and access

Browser base: `/api/v1/pipeline/admin-operations`.

- `GET /tasks`: fixed catalog and step plans.
- `POST /runs`: accepts only `task`, UUID `request_id`, and Boolean `dry_run`
  (defaults to `true`). Returns HTTP 202 and the run receipt.
- `GET /runs`: latest 20 receipts.
- `GET /runs/{uuid}`: one receipt.

Example request body:

```json
{"task":"markets","request_id":"1436f154-09fb-4cd6-9267-4c6a7efb714d","dry_run":true}
```

Rust checks the authenticated account's current database role on all reads and
writes. The private Python endpoints always require a strong configured
`PIPELINE_INTERNAL_TOKEN` and a verified UUID `X-Admin-Id`, including development.
Rust supplies this identity; caller headers are not forwarded. The hosted durable
gateway uses the same route manifest, checks the current admin role before
dispatch, and derives the identity from the durable job owner.

Reusing a request ID returns the original receipt; conflicting task, mode or
administrator returns 409. Custom commands, arguments, paths, and unknown fields
are rejected. Production service credentials remain on the worker host. Raw logs
and commands containing host paths are not returned to the browser.

## Worker and deployment

The private API starts an independent Python supervisor. It uses the existing
`logs/automation/pipeline.lock`, shared with terminal and scheduled jobs, and
retains their dependency gates and timeouts. Contention produces a `blocked`
receipt; it never silently waits or starts a duplicate job. A heartbeat older
than two minutes produces `indeterminate`: inspect host logs before retrying a
potentially partially completed operation. Interrupted operations are not
automatically replayed.

Receipts and per-run logs live in `pipeline/logs/admin_tasks`; the trusted host
setting `ADMIN_TASK_RUN_ROOT` overrides this location. Persist this directory on
the worker host. Deploy the frontend, Rust gateway, private API, and both packaged
gateway manifests together. The durable worker also needs the updated
`sync.gateway` and `sync.gateway_execute` modules. The private API's interpreter
must contain the dependencies needed by the selected CLI job.

Backend sync retains its existing database resolution: `PIPELINE_DATABASE_URL`
and `BACKEND_DATABASE_URL`, or the respective service `.env` files. A container
without `backend/.env` must configure `BACKEND_DATABASE_URL` explicitly.

## Verification

```powershell
# From pipeline/
.\.venv\Scripts\python.exe -m unittest tests.test_admin_tasks tests.test_gateway_access tests.test_gateway_publication

# From the repo root, after building the backend test executable:
py -3 scripts/verify_admin_tasks_http.py --binary backend/target/rust-1.99.1/debug/deps/football_heritage_backend-a1b2ab88f34907d7.exe
```

Use a Python installation containing the API dependencies, including Uvicorn.
The live harness creates a randomly named local PostgreSQL database, registers a
test account, verifies ordinary-user denial, grants admin only in that disposable
database, and runs all six tasks in dry-run mode from Chromium. It compares the
complete event snapshot before and after, verifies admin revocation, records
desktop/mobile screenshots and cleans up its servers and database. The browser
test is opt-in; it requires the harness-provided credentials and API URL.
