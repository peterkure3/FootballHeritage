# Implemented optimizations

This is an incremental stabilization change, not a new hosting topology. No model
weights, feature schemas, probability calculations or sport identities were changed.

## Backend

* `backend/src/database.rs`, `main.rs`: validated shared-pool settings. Default
  production maximum 3/minimum 0; development 10/1. Acquisition defaults to 5 s,
  idle expiry 60 s; existing overrides remain supported. Connection health checks
  stay enabled. Logs record initialization duration, worker count and pool bounds.
* `handlers/health.rs`: readiness bounds acquisition plus SELECT to 2 s; failures
  return 503, no-store and retry guidance. Liveness remains independent of data.
* `pipeline_gateway.rs`: reuse a process-wide reqwest client, including TLS/HTTP
  connection pooling, 3 s connect timeout, existing 45 s total timeout and no
  redirects. Production still uses published PostgreSQL rather than local HTTP.
* `durable_gateway.rs`: deserialize immutable route contracts once; preserve exact
  route precedence. Instance-local atomic hit/miss counters distinguish published
  response reuse from queue misses. No cache can grant authorization.
  Existing expired keys now obey queue admission too; polling queued/running jobs
  is still allowed at capacity. Prewarming uses the same advisory admission lock.
* `password_work.rs`, `handlers/auth.rs`: hash/verify on the blocking pool, bounded
  to two concurrent jobs across HTTP workers. The permit remains inside the job
  after client cancellation. Saturation returns 429; password formats unchanged.
* `shared_limits.rs`, auth/wallet/chat handlers: opt-in PostgreSQL atomic windows
  across instances. Login/register use configured quotas; deposit 10/hour,
  withdrawal 5/hour, chat 20/minute per user shared across both chat routes.
  Subjects are HMAC hashes, not stored IP/user strings. Storage failure returns
  503 within 2 s and fails closed; flag defaults off. Windows start on first use,
  so they permit boundary bursts and are not a sliding-window limiter.
* `utils.rs`, rate middleware: forwarded IPs require an explicitly trusted socket
  peer; walk the X-Forwarded-For chain from the right, reject malformed/oversized
  chains. All other callers use the socket IP. Review actual ingress before release.
* Monitoring middleware now wraps policy/rate middleware, logs method, matched
  route template, status, duration and generated request ID. It never logs query
  strings, credentials or bodies. Admin-only `/metrics` adds pool size/idle and
  instance-local publication counters. 429/503 errors include retry guidance;
  application errors and metrics are no-store.

## Pipeline and database

* `sync/worker.py`: replace per-record locked version lookups with one paired-array
  join, retaining the stream lock, deterministic key order, receipts, batch upserts,
  rollback, version monotonicity, tombstones and commit-before-ack semantics.
* `sync/gateway.py`: prewarm the exact default frontend NBA/NCAAB settled query,
  including `result_filter=all`. Requeue no longer deletes prior successful fields.
* Migration `20261112000001`: relax only the gateway completion-field constraint
  so queued/failed jobs can retain last-good responses. Fresh reads still require
  completed state and an unexpired freshness deadline. No stale odds are served.
* Migration `20261112000002`: optional shared request counters plus expiry index.
  No production migration has been executed. Runtime grants and periodic expired
  counter cleanup require the approved deployment procedure.
* `etl/incremental.py`, `etl/transform.py`: opt-in content-addressed transform
  checkpoint. Input bytes, code, form-window setting and numerical library versions
  identify a dataset. Verify latest output hashes before skipping. New/deleted or
  changed inputs, altered outputs and code changes invalidate it. Failure or racing
  inputs never advance the atomic checkpoint. Run through the existing locked
  daily runner; this is not a replacement for its lock. Ingestion, training, DB
  loads, publication and time-sensitive market snapshots are never skipped.
  Checkpointed football/NBA normalizers fail on corrupt sources rather than log
  and accept partial data. The default legacy mode retains its previous behavior.

## Frontend

* `App.jsx`: lazy admin shell and CSS; default reads retry transient errors at most
  once rather than retrying 401/403/validation/429 or timed-out publication polls.
  Mutations still have no automatic retries. Explicit per-query overrides remain.
* `requestPolicy.mjs`, prediction service and API helper: retain status/code/message;
  combine Query cancellation with a 65 s total deadline (including publication
  polling). Explicit preview timeout remains a shorter independent bound.
* NBA/NCAAB settled table uses the selective default retry policy.
* `publicSnapshot.mjs`: settled evidence uses 30 s Query freshness and conditional
  mount refetch, retaining the existing 120 s browser-session restore bound.
  Never used for account balances or current prices.
* Existing hashed-asset caching, lazy routes and design system remain intact.

## Verification and limits

See [BENCHMARKS.md](BENCHMARKS.md) for measured evidence and commands. New tests
cover pool validation, every route contract, Argon2 compatibility, trusted proxies,
shared-counter atomicity/expiry, batch conflicts, refresh failure, checkpoint
failure/invalidation, cancellation and selective retries. Existing browser and
simulation tests remain unchanged and passing in the reported selections.

Further profiling is needed for feature-policy/session query counts, the legacy
sync path, Python API engine overflow, team-form loops, repeated candidate artifact
loads and password change flows. No unmeasured dependency removal, worker-count
increase, simulation rewrite, global statement timeout, region change, Redis or
paid monitoring service was introduced.
