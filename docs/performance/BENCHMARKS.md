# Benchmarks and verification

Windows workstation, 2026-11-12; base `7f23879`. Existing user edits and concurrent
builds were present. These are diagnostic measurements, not production SLOs.

| Workload | Before | After | Interpretation |
|---|---:|---:|---|
| Publish 100 distinct fixture records, SQL calls | 106 | 7 | Three local disposable-schema repetitions per arm; same 100 records and receipts |
| Same batch median elapsed | 468.6 ms | 446.0 ms | High variance (before 340–490 ms; after 162–538 ms); no general latency guarantee |
| 10,000 exact gateway route lookups, debug microbenchmark | 2,589.7 ms | 10.57 ms | Deserialization removed; not HTTP, database or concurrency capacity |
| Main JS entry, raw | 343,146 bytes | 332,183 bytes | 3.2% reduction, admin shell deferred |
| Main JS entry, gzip | 106,211 bytes | 102,979 bytes | Diagnostic local gzip, not measured CDN transfer |
| All JS chunks, raw | 899,886 bytes | 901,616 bytes | Small overall increase for structured errors and split boundaries |
| Main CSS | 98.26 kB | 91.30 kB | Admin styles moved to lazy chunk |
| Total CSS, raw | 173,970 bytes | 173,971 bytes | Essentially unchanged |
| Local `/health`, 20 requests | p50 17.81 ms; p95 26.58 ms; p99 1,144.75 ms | p50 2.60 ms; p95 22.58 ms; p99 114.66 ms | Different running baseline vs isolated release build/config; not a controlled optimization comparison |
| Final release `/health`, 40 requests, 4 workers | **Not measured** | p50 4.33 ms; p95 213.12 ms; p99 215.50 ms; zero errors | Tiny loopback liveness workload; not application capacity |
| Local release startup to first health | **Not measured** | 0.816 s | Includes process start and local pool initialization; migrations disabled; not Vercel cold start |
| Final process snapshot after smoke | **Not measured** | 43,278,336-byte working set; 0.344 CPU seconds | A point-in-time Windows process counter, not peak memory or CPU utilization |
| k6 HTML smoke, 2 VUs, 20 s with think times | **Not measured** | 9/9 checks passed, p50 3.50 ms, p95 691.15 ms, zero errors, about 11 kB received | Isolated static frontend build; no JS execution, API workload or capacity inference |
| Production API p50/p95/p99, edge-hit ratio | **Not measured** | **Not measured** | No production load test authorized |
| Cold start, CPU, peak RSS, connection utilization | **Not measured** | **Not measured** | Pool configuration bounds are not measured utilization |
| Real daily ETL duration / peak memory / checkpoint speedup | **Not measured** | **Not measured** | No paid ingestion, retraining or production publication run |
| Full local-to-Neon sync duration and RTT | **Not measured** | **Not measured** | Local SQL-call reduction does not establish Neon latency |
| Per-page API counts / production network transfer | **Not measured** | **Not measured** | Browser checks below use explicit fixtures |
| 65,000 visitors and estimated bill | **Not measured** | **Not measured** | No capacity claim |

The previous commit already improved NBA result timestamp parsing from a profiled
23.7 s to 5.52–6.0 s with frozen response parity. That prior improvement is not
attributed to this change. Its hosted 61.377 s two-view browser check included
publication polling and is not an endpoint percentile.

## Reproduce from repository root (PowerShell)

```powershell
py -3 scripts/performance/sync_benchmark.py --output .release/performance-sync.json
py -3 scripts/performance/measure.py --output .release/performance-http.json
py -3 scripts/performance/measure.py --concurrency 4 --requests 40 --output .release/performance-http-concurrent.json
py -3 scripts/run_publication_tests.py
py -3 scripts/performance/verify_local_rust.py
py -3 scripts/performance/smoke_backend.py
py -3 scripts/performance/run_k6_homepage.py
cargo test --manifest-path backend/Cargo.toml --offline benchmark_route_lookup -- --ignored --nocapture
npm --prefix frontend run build
node scripts/performance/bundle.mjs
```

The sync comparison reads the original committed implementation with `git show`,
executes only that trusted repository code, and compares it against the current
publisher using separate UUID schemas on loopback PostgreSQL. It refuses remote
DSNs and never prints credentials. HTTP measurement accepts only loopback, caps
requests at 100/concurrency at 4, records non-2xx as failures, and does not follow a
publication's polling protocol. Capture warm/cold cases separately; a first sample
is not proof of cold start. The main entry excludes shared vendor/route imports,
so these bundle numbers must not be described as total first-page transfer.

## Checks observed

Sanitized samples and aggregates are checked in as `MEASUREMENTS.json`. Health
samples contain only timing, status, byte counts and cache/source headers. No
tokens, connection strings, user records or model artifacts are included.

* Rust: final fmt/check, clippy, tests and release build passed.
  Full bin tests: 48 passed, 7 deliberately ignored; the route microbenchmark,
  shared-counter and durable cross-instance session tests were then explicitly run
  and passed. SQLx 0.7.4 future-incompatibility warning remains.
* Publication: 22 tests passed on disposable local schemas, including new migration
  and failed-refresh retention. No production schemas modified.
* Python: 16 simulation, 7 settled-performance, 8 gateway-publication, 3 ingress,
  3 checkpoint and 9 existing runner tests passed. The runner suite deliberately
  prints simulated failed/interrupted jobs; the suite itself passed.
  Additional model checks passed: 10 sport-model, 17 model-pipeline and 5 sport-data
  tests. No artifact from outside this repository was unpickled.
* Frontend: 16 Node tests, typecheck/build, ESLint and 12 Chromium presentation/
  polling checks passed. Browser data fixtures are not production data validation.
* Ruff and pyflakes were absent initially. Ruff is installed only under ignored
  `.release/performance-tools`; affected application modules and new utilities
  pass lint after review fixes. No dependency manifests changed.
* Official k6 v1.0.0 was downloaded locally under `.release/performance-k6` and
  its SHA-256 verified against the release checksum. The first attempt correctly
  failed its thresholds because no frontend was listening on port 5173. The
  isolated static-build wrapper then passed (9/9 checks). API, authenticated,
  spike and database-fault k6 scenarios remain **Not measured**; no remote test ran.
* Fallow initially reports 98 existing issues and 204 complexity findings. CLI
  benchmarks initially appeared as two new unreferenced files; command wiring
  resolves those entries. Harness complexity was split into named workloads;
  final findings are unchanged: 98 issues, 45 clone groups, 204 complexity findings,
  3.6% duplication and MI 88.6.
  Existing unresolved imports and missing
  root node_modules prevent claiming a clean architectural gate. Fallow boundary
  policies are not configured; zero reported violations are not measured coverage.
  The full `fallow audit` also fails against its default merge base with
  `origin/main`, covering 2,919 changed files across the existing feature branch;
  that report is not an isolated comparison of these optimizations to `7f23879`.

Read-only metadata verified the existing backend deployment region `iad1` and
Neon publication compute region `aws-us-east-2`. Regional RTT is **Not measured**;
no region settings were changed.

No failed assertion has been removed or weakened. Production CORS, cache behavior,
deployment compatibility and the full repository test matrix require
approved staging/deployment verification; Linux Rust deployment was not rebuilt
inside a Linux runtime by these Windows checks.
