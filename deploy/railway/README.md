# Low-cost cloud workers on Railway

One container runs the producer PostgreSQL database, publisher, gateway and
scheduled jobs, so the site no longer needs a Windows computer. It differs from
[deploy/cloud](../cloud/README.md), which spreads the same workers over several
containers on a Linux server.

`pipeline/scripts/cloud_supervisor.py` starts the database, starts the workers
once `/state/ENABLED` exists, restarts crashed workers with backoff and removes
old capture folders.

## Budget

Railway's smallest hard limit is $10, so the supervisor enforces its own. It
measures the container's CPU and memory, prices them at Railway's rates and saves
the total on the volume.

- At 85% of `FH_BUDGET_USD`, scheduled jobs stop.
- Below 400 MB of free disk, scheduled jobs stop.
- At 100%, the database and all workers stop until the next billing period.

Railway bills file cache as memory. The supervisor releases cached volume files when
the cache passes 200 MB.

The estimate excludes the volume (about $0.15 per GB each month) and network
traffic. Compare it with `railway usage` and adjust the budget if they differ.

## Service settings

| Setting | Value |
| --- | --- |
| Dockerfile path | `pipeline/cloud.Dockerfile` |
| Start command | `tini -- python -u -m scripts.cloud_supervisor` |
| Volume | `/state` |
| Region | US East, near the hosted database |
| Draining / overlap | 90 seconds / 0 seconds |

Variables (names only; values are private):

- `SYNC_PUBLISHER_DATABASE_URL`, `SYNC_GATEWAY_DATABASE_URL`: the two restricted hosted roles
- `SYNC_GATEWAY_STREAM_ID`, `SYNC_MODEL_VERSION`, `MODEL_VERSION`
- `PGSSLROOTCERT=/etc/ssl/certs/ca-certificates.crt`
- `FOOTBALL_DATA_ORG_API_KEY`, `BALLDONTLIE_API_KEY`, `PIPELINE_INTERNAL_TOKEN`
- `RAILWAY_RUN_UID=0`: lets the supervisor own the volume before it drops root
- `FH_BUDGET_USD`, `FH_BUDGET_RESET_DAY`: monthly budget and billing day
- `FH_MARKET_SECONDS`, `FH_RETRY_SECONDS`: default 21600 (six hours)
- `SYNC_PREWARM_SECONDS`, `SYNC_IDLE_SECONDS`: how often to refresh default views and check an idle queue
- `SYNC_WAKE_TOKEN`: at least 32 random characters

The hosted API needs `GATEWAY_WAKE_URL` (`https://<worker domain>/wake`) and
`GATEWAY_WAKE_TOKEN` with the same token. It then wakes the worker when a visitor
queues work, so the worker and hosted database can sleep in between. Without these
settings, set `SYNC_IDLE_SECONDS=2` or visitors will wait for the next check.

## Deploy

From the repository root: `railway up --detach -s workers`.

## Move or restore data

Only one host may publish a stream. Stop the old workers first.

1. Remove `/state/ENABLED` and wait for `workers_allowed` with an empty list.
2. Dump `football_betting` (including all of `fh_sync`) and `football_heritage`
   with `pg_dump -Fc --no-owner --no-acl`.
3. Upload the dumps, `pipeline/data` and `pipeline/models/model_store` to `/state`.
4. Restore each dump with `pg_restore --no-owner --no-acl --exit-on-error
   --role=fh_producer -h 127.0.0.1 -U postgres -d <database>`.
5. Compare row counts and check that `fh_sync.identity` matches
   `SYNC_GATEWAY_STREAM_ID`.
6. Create `/state/ENABLED`.

To roll back, remove `ENABLED`, copy the cloud databases back, then start the old
workers. Restarting an old database copy can reuse publication versions.
