# Performance baseline — 2026-11-12

Base commit: `7f23879`. Work is isolated on local branch
`feature/performance-stabilization`; no push or deployment is authorized by this
assignment. Existing dirty pipeline/CI/research work is preserved. Measurements
on this workstation include that existing work and are not clean-checkout CI results.

## Observed implementation

* Rust Actix server entrypoint is `backend/src/main.rs`, also used by the Vercel
  standalone server adapter. One application SQLx pool is shared across workers;
  default maximum 10, minimum 1, acquisition timeout 30 s. Separate development
  RAG pool is bounded. Workers default to twice detected CPU count; release already
  uses size optimization, LTO, one codegen unit and stripped symbols.
* Production pipeline requests read approved PostgreSQL gateway snapshots. Cache
  misses enqueue bounded jobs (128 per stream, 16 per owner); an outbound Python
  worker evaluates them. There is no public local Python HTTP dependency, but
  fresh computation still depends on worker availability and local data.
* Gateway route lookup deserializes the entire bundled manifest once or twice per
  request. Development proxy constructs a new reqwest client per request.
* Published hits use an indexed source/job read; misses use a bounded transaction
  and advisory lock. Public HTTP responses are `no-store` because current feature
  policy and emergency revocation must be checked before every response.
* Refresh enqueue clears the previous response. Worker failure can therefore
  discard last-good evidence. Default settled-history prewarm omits the frontend's
  explicit `result_filter=all`, producing a different publication request key.
* Sync already has stable identities, content hashes, bounded batches, jittered
  retries, dead letters, transactional receipts, commit-before-ack recovery and
  change capture. Version-conflict checks still issue one SELECT per record.
* Python daily runner already has dependency gates, an OS lock, process timeouts,
  durable reports and atomic JSON writes; it reruns transformations on unchanged
  raw captures. Its in-progress user edits must be retained.
* ML artifacts already have schema checks; sport candidates have checksum guards.
  Simulation is already NumPy-based with seeded tests. No model-policy change is
  justified by this audit. Repeated candidate preview artifact loads remain a
  profiling candidate; no speculative mutable global model cache is introduced.
* React routes are lazy-loaded and TanStack Query already deduplicates matching
  keys. Prediction requests discard structured status/code information. A supplied
  cancellation signal disables the fallback timeout. Pending publications can
  poll for 60 s and then be retried by Query up to several times.
* Auth has durable PostgreSQL sessions, intended-destination validation and no
  redirect on 503. Some consumers still use whole-store subscriptions. General
  and operation limiters use process memory; forwarded-IP trust and distributed
  sensitive-operation enforcement require further work before scale-out claims.
* Hashed frontend assets already have immutable caching and SPA deep-link rewrites.
  Production environment validation rejects local API URLs and secret-like VITE
  values. Vite emits public source maps and compressed sidecars; usefulness and
  delivery of sidecars on Vercel have not been measured.

## Measurements and constraints

| Metric | Baseline |
|---|---|
| Fallow | 217 files; 98 findings; 45 clone groups; 3.6% duplication; MI 88.6; 204 functions above threshold |
| Fallow coverage | JS/TS only; warns root node_modules absent; findings need manual confirmation |
| Prior NBA result-load profile, same day | 23.7 s before previous commit, 5.52–6.0 s after vectorized parsing; full frozen response unchanged |
| Prior hosted NBA browser check | 61.377 s for initial results plus changed filter; included 202 polling, not API latency percentiles |
| API p50/p95/p99, cold/warm startup | **Not measured** in a controlled workload yet |
| Process CPU/peak RSS, pool utilization | **Not measured** |
| Production query plans and query duration | **Not measured** |
| Current production bundle | Build being collected; see BENCHMARKS.md |
| ETL stage time/peak memory, full sync duration | **Not measured** |
| Network bytes/request, per-page API counts | **Not measured** in a controlled workload yet |
| Production regions / Neon distance | **Not measured**; no region changes |
| 65,000 visitor capacity and hosting cost | **Not measured** |

No production load tests, schema changes, provider calls, model retraining or
infrastructure provisioning are part of baseline collection. Existing deployment
notes contain historical topology statements; source and current configuration
take precedence.
