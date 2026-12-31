# Path toward 65,000 concurrent visitors

Capacity is **Not measured**. No 65,000-user support claim is made. The benchmark
suite is a starting point for a defined workload, not a certificate of capacity.

Concurrent visitors are different from simultaneous origin work. For illustration
only, 65,000 visitors making one public request each minute generate about 1,083
requests/s. A verified 95% edge-hit ratio would reduce that portion to about 54
origin requests/s; the current gated API has no such shared edge caching. Neither
number estimates current capacity. Authenticated traffic, misses, bursts, startup,
provider quotas and polling add separate work.

In particular, the existing 15-second feature-policy polling interval would alone
imply about 4,333 requests/s if all 65,000 visitors kept an active polling tab.
Actual request counts and active-tab fractions are **Not measured**. Include this
traffic in a browser-informed workload; the one-request-per-minute illustration
must not be used as a forecast of the current client.

## Current constraints

* Static hashed assets already use Vercel CDN caching. Public API policy and
  session checks reach PostgreSQL before every response. Database snapshot hits
  are not CDN hits. Keep emergency/role/user revocation correct before introducing
  versioned, anonymous-only edge documents outside those policy checks.
* Maximum application connections scale roughly as instance count × pool maximum,
  plus separate RAG/migration/sync clients. The new default maximum 3 is a budget
  input, not a global cap. Verify Neon pooler/backend limits and measured waiting
  time before raising it. HTTP worker counts remain unchanged without profiling.
* Shared sensitive-operation counters are opt-in and require migration/grants.
  Process-local limits remain a secondary guard. No shared counters cover a
  nonexistent password-recovery route; protect any future route when introduced.
  Preview/calculation jobs remain protected by durable queue/owner bounds.
* The outbound publication worker and local source availability remain a refresh
  bottleneck. Prepublish exact frequently requested views after a successful
  dataset update; monitor queue age, leases, failures and freshness independently
  from process liveness. Expensive filter variants cannot be precomputed without
  bounds. A stopped worker cannot be fixed by longer frontend retry chains.
* The in-process general limiter still retains IP state. High-cardinality abuse,
  proxy deployment trust, counter expiry cleanup, feature/session query volume,
  query cancellation under timeouts and global statement-timeout policy need
  further controlled profiling and operational review.

## Workload suite

`scripts/performance/load.js` uses k6 with two VUs for 20 s, 3–7 s think time,
and loopback URLs only. The spike case peaks at five VUs. Set `SCENARIO` to
`homepage`, `sports`, `predictions`, `cache_hit`, `cache_miss`, `dashboard`,
`login`, `best_picks`, `live`, `mixed`, `spike`, or `database_unavailable`.

```powershell
$env:SCENARIO = 'mixed'
k6 run --summary-export .release/k6-mixed.json scripts/performance/load.js
$env:SCENARIO = 'spike'
k6 run --summary-export .release/k6-spike.json scripts/performance/load.js
```

For a self-contained HTML-only smoke, build the frontend and run
`py -3 scripts/performance/run_k6_homepage.py`. It uses the locally downloaded,
checksum-verified k6 v1.0.0 binary, serves `frontend/dist` on an isolated loopback
port, disables k6 usage reporting and closes the server afterwards. Nine checks
passed with two visitors; this does not execute browser JavaScript or API calls.

`BASE_URL` and `WEB_URL` must be loopback HTTP origins. Start the frontend, backend
and publication worker before data scenarios. Ensure required fixture views are
actually published. `dashboard` needs a disposable local `TEST_TOKEN`; `login`
additionally requires explicit `ALLOW_AUTH_WRITES=true`, `TEST_EMAIL` and
`TEST_PASSWORD`. The script never logs those values. Use a throwaway account;
successful login creates sessions. `database_unavailable` requires a separate
disposable backend started against its test database, followed by interruption of
only that test connection through a local fault proxy. Startup currently requires
database connectivity. Never stop a shared development or production database.
The harness does not inject faults itself.

`cache_hit` repeats an exact default query; `cache_miss` varies only pages 2–4.
These names describe intended access patterns, not guaranteed cache states. Record
Rust snapshot counters, pending responses and actual Vercel cache headers. A 202
is counted as data not ready, never a successful prediction read. Homepage HTML
does not execute browser JavaScript; use browser traces for client fan-out/assets.

Before remote staging tests, review a separate staging-only harness configuration
with explicit hostname allowlist and approvals. Production is intentionally refused
by this harness. Increase load gradually only after proving correctness and
observing p50/p95/p99, errors, RPS, origin RPS, cache hits, CPU/RSS, connections,
function duration and queue/freshness metrics. Simultaneously schedule publication
to evaluate data rollover. Separate warm hits, misses and authenticated requests.
Stop on sustained errors, pool exhaustion or uncontrolled cost.

## Cost

No new paid infrastructure or subscriptions were provisioned. Actual monthly
cost is **Not measured**. The changes trade fewer sync round trips and smaller
anonymous entry assets against a small amount of additional code, retained
snapshot storage, optional counter writes and structured request logs. Estimate
using measured origin requests × execution duration/memory, DB active time,
connections, row retention, egress, logs and plan-specific rates. A cost estimate
without those measurements would be speculative. Keep counters/log retention
bounded and avoid refreshing identical expensive views more often than their TTL.
