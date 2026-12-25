# Deployment and rollback

No production push, deployment, database migration, region change or paid resource
has been performed for this optimization assignment. Existing projects remain
`football-heritage-frontend` and `footballheritage-backend`. The local work branch
is `feature/performance-stabilization`; do not push to a branch that automatically
assigns production domains before release approval.

## Configuration

The Windows HTML smoke can use the pinned local k6 binary without a system-wide
installation. Download the official `grafana/k6` v1.0.0 Windows amd64 ZIP and
`k6-v1.0.0-checksums.txt` from its GitHub release into `.release/`, compare the ZIP's
`Get-FileHash -Algorithm SHA256` with the exact checksum entry, then extract into
`.release/performance-k6`. Never commit these downloaded tools or private logs.
Ruff was similarly isolated in `.release/performance-tools`; project dependency
manifests remain unchanged.

| Setting | Behavior / review |
|---|---|
| `DATABASE_URL` | Existing runtime SQLx pool; use Neon pooled endpoint for ordinary serverless traffic, TLS required. Never print its value. |
| `MIGRATION_DATABASE_URL` | Existing dedicated migration binary; direct endpoint and migration role, approved release only. |
| `DB_MAX_CONNECTIONS` / `DB_MIN_CONNECTIONS` | Defaults prod 3/0, development 10/1; positive max ≤100, min ≤max. Existing explicit settings override defaults. |
| `DB_ACQUIRE_TIMEOUT_SECONDS` | Positive; default 5; whole readiness probe still bounded to 2 s. |
| `DB_IDLE_TIMEOUT_SECONDS` | Positive; default 60; max lifetime remains 1,800 s. |
| `RUN_MIGRATIONS` | Use false for runtime after an approved separate migration run. No request-time migrations. |
| `HTTP_WORKERS` | Preserve current explicit value; no unmeasured automatic increase. |
| `PUBLICATION_STREAM_ID` | Required existing approved source identity for production published reads. |
| `PIPELINE_API_URL`, `PIPELINE_INTERNAL_TOKEN` | Development private proxy only; production reads do not require a reachable local HTTP API. |
| `SYNC_NEON_DATABASE_URL`, worker stream | Existing outbound worker credentials, verified TLS and scoped permissions; never place in frontend. |
| `DISTRIBUTED_RATE_LIMITS` | Default false; enable only after migration, runtime grants, ingress validation and staging quota/outage checks. Invalid boolean fails startup. |
| `TRUSTED_PROXY_IPS` | Comma-separated exact socket-peer IP addresses; default trusts no forwarded headers. Confirm proxy appends/overwrites X-Forwarded-For. Not needed on Vercel: when the platform sets `VERCEL=1`, the API uses its overwritten X-Forwarded-For. The startup log line `Client address source selected` shows which applies. |
| `FH_INCREMENTAL_TRANSFORM` | Default off. Set true on the existing locked daily runner to skip only identical verified file transformation. Remove/disable to recompute. |
| `JWT_SECRET`, `ENCRYPTION_KEY`, `ALLOWED_ORIGINS` | Existing validation retained. Same JWT secret across instances for stable rate-key hashes. Never rotate encryption key as an optimization. |
| `VITE_API_URL` | HTTPS Rust API origin/base; no backend secrets in any VITE variable. Build-time value requires rebuild. |
| `RAG_DATABASE_URL` | Legacy/development paths still referenced; not removed. Production published reads use existing application DB. |

Ordinary pooler traffic cannot safely assume session-level SET options persist
between transactions. Existing published-read transactions have statement timeouts;
a general query-timeout policy for all SQL paths is still pending. Sync's existing
direct connection uses verified TLS and bounded statement/lock/connect timeouts.

## Approved release sequence

1. Review these changes independently from pre-existing dirty CI/research work.
   Run the full checks in BENCHMARKS.md on a clean release checkout and Linux.
2. Verify project root/runtime, frontend environment, pooler endpoint and runtime
   role grants. Read-only metadata confirms the existing backend deployment is
   `iad1` and the configured Neon publication branch computes are `aws-us-east-2`.
   Cross-region RTT is **Not measured**; no region change is justified yet.
3. Test migrations `20261112000001_gateway_refresh_retention.sql` and
   `20261112000002_shared_request_limits.sql` on an isolated database/Neon branch.
   They retain data: one constraint is relaxed and one new table/index is added.
   Lock impact on production is **Not measured**. Take the normal backup/PITR
   checkpoint and obtain explicit production approval before applying them.
4. Grant runtime SELECT/INSERT/UPDATE/DELETE on `request_rate_limits` if using a
   non-owner runtime role; do not grant table ownership/DDL. Keep the flag false
   initially. The table is required even then: public reads that queue new work are
   always counted there (30 a minute and 300 an hour for each address), and each
   one also removes up to 20 counters that expired more than a day ago.
5. Apply the constraint migration before starting the new gateway worker or
   backend requeue code. Older binaries remain compatible with the relaxed
   constraint. Keep the worker running on durable infrastructure, not inside a
   Vercel request or unguaranteed post-response background task.
6. Deploy approved source builds. Verify `/health`, `/ready`, public fixture and
   settled-history success, explicit pending/error states, query filters, source
   timestamps, CORS from the real frontend, auth intended destination, session
   revocation and private-response no-store behavior. Check actual asset caching
   headers and release discovery through HTML revalidation.
7. Verify socket peer and forwarded-chain handling on the actual ingress before
   exposure. With no trusted proxy configuration, all proxied visitors can share
   the ingress IP limiter. Do not enable a guessed proxy trust rule.
8. Enable distributed limits only after multi-instance quota and storage-outage
   checks. Test with disposable accounts; do not fund real wallets. Monitor
   counter size and expiry cleanup, pool waits, p95, queue age and freshness.

The current gateway deliberately remains no-store at browser/CDN level. Repeated
HTTP requests should not be reported as CDN HITs just because PostgreSQL serves a
snapshot. Feature restrictions and emergency controls must remain immediate.

## Rollback

Record both previous deployment IDs and the source commit. Disable
`DISTRIBUTED_RATE_LIMITS` and `FH_INCREMENTAL_TRANSFORM` to remove their optional
behavior. Restore prior pool environment values if acquisition/pool sizing causes
regressions. With approval, roll back both source deployments and worker together.
Leave the new counter table/index and relaxed completion constraint in place:
they are compatible with previous binaries. No data deletion or down migration is
needed. Reinstating the old equality constraint would require clearing retained
failed/queued responses and is intentionally not an automatic rollback step.

Rollback must preserve current feature enforcement and durable sessions. Do not
re-enable shared edge caching or publish expired prices to mask worker failure.
No production outage, backup restore, automatic failover or region failover has
been tested in this assignment.
