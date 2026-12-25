# Local and production data flow

## Local development

```mermaid
flowchart LR
  Browser[React and TanStack Query] --> Rust[Actix API :8888]
  Rust --> AppDB[(Local application PostgreSQL)]
  Rust -->|Private token, pooled HTTP client| Python[FastAPI :5555]
  Python --> PipelineDB[(Local prediction PostgreSQL)]
  Files[Verified captures and model artifacts] --> Python
  Daily[Locked daily runner] --> Ingest[Fetch and transform]
  Ingest -->|Optional verified checkpoint| Parquet[Versioned Parquet outputs]
  Parquet --> PipelineDB
  PipelineDB --> Predict[Python inference and validation]
  Predict --> PipelineDB
```

## Existing production topology

```mermaid
flowchart LR
  Browser[React browser] --> CDN[Vercel frontend assets]
  Browser --> API[Vercel Rust instance]
  API --> Policy[Current feature policy and durable sessions]
  Policy --> DB[(Neon application database)]
  API --> Read[Published response lookup]
  Read --> DB
  Read -->|Miss, bounded queue| Jobs[(Durable computation jobs)]
  Worker[Outbound Python worker] -->|Claims and leases| Jobs
  Worker --> Compute[Local verified data and inference]
  Compute -->|Validated response and freshness| DB
  Source[(Local prediction DB)] --> Outbox[Transactional outbox]
  Outbox --> Sync[Bounded incremental sync]
  Sync -->|Atomic upserts and receipts| DB
  API -->|Opt-in sensitive operations| Limits[(Shared rate windows)]
```

Rust does not load ML models. Normal published hits do not call Python. Workers
initiate outbound connections; no public tunnel to a developer Python server is
required. In-memory pools, counters, clients and route manifests are per instance.

Publication uses schema-versioned envelopes, model/dataset metadata already in
payloads, explicit freshness deadlines and immutable private idempotency responses.
Feature policy is evaluated before data is served; neither in-memory response
caches nor CDN caching bypass that check. Public response hits still reach Rust
and PostgreSQL. This is a significant scaling constraint, not an edge-cache hit.

The current worker must be running to compute new/expired views. Exact default
prewarming reduces demand-triggered misses but does not make a stopped Windows
machine available. Failed refreshes retain prior evidence for recovery; current
reads remain unavailable/pending after expiry. A future release should publish a
complete bounded read model after each pipeline dataset commit, on an independently
available worker, without assuming Vercel continues background work after response.

Authentication remains bearer-token based with browser-session storage and server
session revocation. No cross-origin cookie authentication or new CSRF mechanism is
introduced. Intended destinations and existing frontend design components remain.
