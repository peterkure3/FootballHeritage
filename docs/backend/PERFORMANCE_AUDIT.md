# Initial backend performance audit

Source inspection only, 2026-12-08. No new latency, throughput, CPU, allocation,
memory, or database measurements have been made in this run.

## Preserve existing work

Read source `docs/performance/OPTIMIZATIONS.md` and `BENCHMARKS.md` before changes.
They describe existing pool bounds, reusable gateway clients, immutable contract
deserialization, bounded password work, shared rate limits, publication queue
admission, batch sync, and tracing. Historical figures are evidence from their
recorded workloads, not current production SLOs or new measurements.

The inspected startup uses shared database/auth/AI-picks/RAG services. Cloning a
pool/client handle is not evidence of copying its underlying pool. Measure before
eliminating clones or changing worker counts.

## Correct prioritisation

`handlers/chat.rs` builds clients per request in the development-only legacy
Node integration and its health probe. Production/publication mode uses the
injected Rust RAG agent. Reusing those legacy clients is a possible cleanup,
but cannot be claimed as a production RAG optimisation.

The inspected chat endpoint buffers a complete JSON response. Targeted searches
found no `EventSource`, `WebSocket`, `text/event-stream`, or Actix `streaming(`
implementation in backend/frontend/chatbot sources. Streaming remains an
unimplemented or unlocated capability, not an established reusable subsystem.

## Measurement plan

1. Inspect the existing guarded loopback performance scripts; preserve their
   request caps and isolation. Define actual endpoint mix, payload sizes, auth
   state, pool limits, database location, concurrency, cache state and error rates.
2. Capture p50/p95/p99, throughput, process CPU/peak working set, and query counts
   for fixture, published prediction, effective features, authenticated profile,
   and representative gateway hit/miss paths. Separate queued responses from
   completed feature latency.
3. Inspect session/feature middleware query duplication. Preserve durable
   revocation and policy checks; do not cache authorisation merely for speed.
4. Capture representative query plans on a development database before proposing
   indexes, pagination changes, or query rewrites. Do not run mutating workload
   generators or EXPLAIN ANALYZE on production implicitly.
5. Compare current size-oriented release settings against speed-oriented settings
   with identical locked dependencies and workloads. Preserve external symbols
   for crash diagnosis; do not apply device-specific CPU flags globally.

## Toolchain and audit limitations

`backend/scripts/run.ps1` explicitly selects Rust 1.99.1 and isolates its target
directory. Current PATH resolves Cargo/rustc to standalone Rust 1.100. The repository
index records SQLx 0.7.4 incompatibility with 1.100. Do not repeat that known path;
use the documented compatible compiler after verifying installation.

`fallow --help` failed because Fallow is not on PATH. Do not report new Fallow
results; historical report counts are not a fresh analysis. No tool was installed.
No source changes, database access, migrations, deployments, or load tests ran.
