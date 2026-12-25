# Performance stabilization — 2026-11-12

Local branch: `feature/performance-stabilization`, based on `7f23879`.
Existing pipeline automation, CI, research and index edits were preserved.
No push, production deployment, production migration or paid provisioning.

Deliverables are in `docs/performance/`: BASELINE, OPTIMIZATIONS, ARCHITECTURE,
BENCHMARKS, SCALING, DEPLOYMENT and sanitized MEASUREMENTS.json.

Implemented bounded API resource handling, shared HTTP/route initialization,
blocking-pool Argon2 with admission limits, opt-in distributed sensitive-operation
quotas, explicit proxy trust, snapshot retention, shared queue admission,
batched incremental synchronization, verified optional transform checkpoints,
frontend request deadlines/retry selection/fresh evidence reuse, lazy admin assets,
structured observability and guarded local benchmark/load tools.

Measured: sync SQL calls 106 → 7 for 100 records; main JS entry 343,146 → 332,183
bytes; 10,000 debug route lookups 2,589.7 → 10.57 ms. Timing caveats and local
health/startup/resource snapshots are recorded in BENCHMARKS and MEASUREMENTS.

Verified: Rust fmt/check/clippy/release build, 48 regular Rust tests plus two
explicit DB-backed tests and one microbenchmark; 100 targeted Python tests;
16 Node tests; 12 unique Chromium checks (three repeated after evidence-cache
changes); Python lint for affected modules/utilities; disposable-schema migration,
transaction rollback/recovery and queue-bound tests; release health/readiness/CORS smoke;
k6 two-visitor HTML smoke (9/9 checks). Initial k6 run failed correctly when its
default frontend server was absent; an isolated build-server wrapper resolved setup.

Fallow remains at baseline: 98 issues, 45 clone groups, 204 complexity findings,
3.6% duplication, MI 88.6. Root dependency/boundary analysis limitations remain.
SQLx 0.7.4 future-incompatibility warning remains. The complete repository matrix,
Linux deployment build, full ETL memory/time, production queries, regional RTT, cost,
data-API load/fault scenarios and 65,000-visitor capacity are not measured.

Release gate remains open: review/apply migrations only with approval, verify
runtime grants and actual ingress proxy trust, then stage the code and worker.
Leave optional shared limits off until verified; leave compatible additive schema
in place on source rollback. See DEPLOYMENT.md for the concrete release sequence.
