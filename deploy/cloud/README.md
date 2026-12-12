# Always-on FootballHeritage workers

This runs the Python services on a Linux cloud host with Docker Compose, alongside
a private PostgreSQL producer database. The existing hosted Rust API, frontend and
application database remain the public entry points. No inbound Python/database
ports, Windows computer, tunnel, Codex session or desktop scheduler are needed
after cutover. An always-on host and its storage are required; code changes alone
do not provision that host or move existing data.

Services:

- `jobs`: daily collection, forecasts, local producer event/intelligence sync and
  reports; public market refreshes every ten minutes, sequentially. First boot
  catches up immediately. Successful completion times survive restarts. Failures
  and lock contention retry after fifteen minutes. Slow runs can delay the next
  refresh; these intervals do not promise continuously live prices.
- `publisher`: continually projects and publishes approved fixtures/predictions.
- `gateway`: answers queued feature requests and warms public views.
- `producer-db`: both **source** databases on a persistent volume, isolated from
  public ports. This is separate from the hosted application database.

Automatic training/model promotion is deliberately absent. Existing `weekly`
candidate training remains available as a manual command. Freshness rules,
prediction exclusions, feature policies, queue security and worker role separation
are unchanged. Provider access still depends on keys, quotas and availability
from the chosen host. Inspect collection errors rather than treat partial reports
as complete coverage.

## Prepare a cloud host

Use an always-on Linux VM with Docker Engine and Compose v2, enough CPU/RAM for
the existing models and enough backed-up disk for both databases and data/model
directories. Check available space against the real source sizes. Follow the
hosting provider's firewall and backup setup. PostgreSQL 17 must be at least as
new as the source server for the example restore; adapt the image/tools if the
source is newer. These commands run on the **cloud host**, from `deploy/cloud`:

```sh
cp compose.env.example .env
cp common.env.example common.env
cp publisher.env.example publisher.env
cp gateway.env.example gateway.env
chmod 600 .env common.env publisher.env gateway.env
install -d -o 10001 -g 10001 state/data state/models state/logs
```

Fill in the four private files using the existing approved deployment values.
Generate distinct hex producer/admin passwords, e.g. `openssl rand -hex 32`.
Never commit these files or place their values in VITE variables. `publisher.env`
uses the restricted fixture role; `gateway.env` uses the distinct gateway role.
Use the existing registered stream UUID, verified TLS and a direct/session
PostgreSQL endpoint for the publisher (its advisory locks are session scoped).
Keep existing source/grant restrictions from
[database-ownership.md](../../docs/database-ownership.md). The destination database
must already have the publication/gateway migrations and retention fix. This
setup does not change migrations, hosted roles, source registration or API config.

Keep `DATABASE_URL`, `HERITAGE_DATABASE_URL`, `PIPELINE_DATABASE_URL`,
`BACKEND_DATABASE_URL` and `SYNC_LOCAL_DATABASE_URL` out of the private files;
Compose sets them to the cloud producer. In particular, legacy `sync_to_backend`
must target the restored **producer** heritage DB, never the hosted application DB.

## Restore source state before starting workers

Back up the current source databases (`football_betting` and the local producer
`football_heritage`) using `pg_dump --format=custom --no-owner --no-acl`. Use private
connection/service configuration; avoid putting credentials in shell history.
Stop the local collection, sync and gateway scheduled tasks/processes for the
cutover, then take final dumps and copy the final files. Do not copy or restore
over the hosted application's users, wallets, sessions or transactions.

The pipeline dump must include **all of `fh_sync`**, particularly `identity`,
outbox, sequence values, triggers and dirty queues. Never initialize a new stream
or reset publication versions while reusing the existing hosted stream ID.
Copy the complete existing `pipeline/data/` contents into `state/data/` and
`pipeline/models/model_store/` contents into `state/models/` over an encrypted
transfer. This includes serving registries, approved artifacts, histories and
frozen trials. Model files are trusted code: copy only the project's own files.
The image intentionally contains neither private data nor model files.

Start only PostgreSQL, then restore both custom dumps (paths below are examples):

```sh
docker compose up -d --wait producer-db
docker compose exec -T producer-db pg_restore -U postgres --role=fh_producer --no-owner --no-acl --exit-on-error -d football_betting < /private/football_betting.dump
docker compose exec -T producer-db pg_restore -U postgres --role=fh_producer --no-owner --no-acl --exit-on-error -d football_heritage < /private/football_heritage.dump
sudo chown -R 10001:10001 state
docker compose exec -T producer-db psql -U postgres -d football_betting -c 'SELECT stream_id FROM fh_sync.identity'
docker compose build jobs
docker compose run --rm --no-deps jobs python -m scripts.run_pipeline doctor
```

Preparation verification note (2026-11-22): scheduler tests and API import passed
inside Linux. The image includes explicit Playwright and Patchright browser
installation. Local Docker Desktop hit a storage I/O error while exporting the
final image, so final browser runtime verification must be repeated before cutover.
After building on the host, an offline browser smoke is:

```sh
docker compose run --rm --no-deps jobs /opt/scraping/bin/python -c "from scrapling.fetchers import StealthyFetcher; p=StealthyFetcher.fetch('data:text/html,<title>cloud-ready</title>',headless=True,timeout=15000); print(p.css('title::text').get())"
```

Restore into newly initialized empty databases only. If either restore fails,
stop and investigate before running services; do not continue from a partial
restore. Retain the original backups. Compare the queried stream UUID to
`SYNC_GATEWAY_STREAM_ID` and the hosted API's `PUBLICATION_STREAM_ID`. Check
model versions, registry paths and producer data counts against the source.
`doctor` checks dependencies/models/connectivity, not real provider access.
The container uses Python 3.12 and the automation lock to match the existing
model environment; watch for artifact/library compatibility errors.

## Verify and start

```sh
docker compose config --quiet
docker compose run --rm --no-deps publisher python -m sync.scheduler --once
docker compose run --rm --no-deps gateway python -m sync.gateway --once
docker compose up -d jobs publisher gateway
docker compose ps
docker compose logs --tail=100 jobs publisher gateway
```

The one-shot publisher/gateway commands perform real publication/computation on
the configured target. Run them only during the approved cutover. Check for
successful publication/computation, not merely a running container. Verify the
hosted `/health`, `/ready`, fixture/prediction pages, sport schedules, intelligence,
simulations, FPL and authenticated/admin feature flows. Compare real prediction
values/source times, and confirm queued responses finish. Then shut down this PC
and repeat those checks from another device, including a previously uncached
request. Confirm a new collection cycle completes with the PC off and that a
cloud-host reboot resumes all services and preserves models/data.

For run details, inspect `state/logs/automation/latest-*.json`, individual run logs
and `cloud-schedule.json`. Failed runs retain their nonzero exit codes and last
successful timestamps. Docker restarts crashed services; it does not repair bad
credentials, missing models or source denials. Monitor job success ages, queue
completion, publication freshness, disk space and provider errors externally.
Docker console logs rotate, but data and per-run evidence need a retention/backup
policy. Back up the producer DB volume and data/models together and test restores.

`jobs` defaults to public-only Odds API operation. To enable paid odds, set its
Compose command to `[python, -m, scripts.cloud_worker, --paid-odds]` after verifying
the key/quota. To train a candidate manually without changing serving models:

```sh
docker compose run --rm jobs python -m scripts.run_pipeline weekly
```

The existing shared job lock serializes manual and scheduled pipeline runs.
Do not run a second host against the same publication stream. For rollback, stop
the cloud workers first, reconcile any new source/outbox state back to the old
host, and only then restart the old workers. Restarting an old producer snapshot
can conflict with newer publication versions; do not reset versions/receipts to
force it through. `docker compose stop` preserves state. Never use `down -v` as a
restart procedure.
