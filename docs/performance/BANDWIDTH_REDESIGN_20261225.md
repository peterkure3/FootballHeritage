# Faster pages with less bandwidth

Research from 25 December 2026. Measurements are single samples from Kampala on a
busy computer, not a load test. This builds on ADR-006.

## Recommendation

Publish finished data to the CDN and let clients ask only "has it changed?".
Today each page view travels to Virginia, checks policy in the database and may
wait for Python. Keep Rust for accounts, betting and access rules. Keep Python
for collection and forecasts, off the request path.

## What happens now

| Finding | Evidence |
| --- | --- |
| No API response uses the CDN cache | Every sampled API call was `X-Vercel-Cache: MISS`; gateway responses send `no-store` |
| Small responses take about a second | 0.86 to 1.19 s to first byte for 106 to 168 byte bodies, Cape Town edge to Virginia |
| Compression already works | The nine largest stored responses total 741 KB raw and 94 KB with gzip |
| 38% to 72% of raw JSON is field names | Same nine responses |
| Open tabs poll constantly | Feature access and odds every 15 s, wallet every 30 s, feeds every 60 s |
| Default views expire after 5 minutes at most | An expired view returns 202 and the visitor waits for the worker |
| The idle worker queries the database every 2 s | The hosted database never gets five quiet minutes to suspend |

One open tab makes about 240 feature-access and 240 odds requests an hour. Most
return data the browser already has.

## Target design

```mermaid
flowchart LR
  Providers --> Worker["Python worker"]
  Worker -->|"changed views only"| Store["Versioned JSON files"]
  Store --> CDN
  CDN -->|"small manifest, then changed files"| Clients["Web and Android"]
  Clients -->|"accounts, bets, custom requests"| API["Rust API"]
  API --> DB[("PostgreSQL")]
  API -->|"wake when needed"| Worker
```

- The worker writes each public view under a name derived from its content.
- A small manifest lists current names, generation times and expiry times.
- Clients fetch the manifest with `ETag`. No change costs a 304 without a body.
- Unchanged views are never uploaded or downloaded again.
- Actionable prices keep their strict expiry and are checked by Rust when used.

## Order of work

| Step | Change | Effect | Risk |
| --- | --- | --- | --- |
| 1 | Wake the worker on demand | Hosted database can sleep; included with the cloud workers | Low |
| 2 | Poll feature access every 5 minutes and on focus (hidden tabs already pause). **Implemented** | About 95% fewer feature-access requests per open tab | Low; access changes take longer to appear |
| 3 | Let the CDN share approved anonymous views for up to 60 seconds. **Implemented** | Repeat views served from a nearby edge | Medium; needs the policy decision below |
| 4 | Split lists from details | Smaller first load for paper trials, betting intel and EV bets | Medium; client changes |
| 5 | Publish files and a manifest to object storage | Page views stop using the API and database | Higher; do one sport first |
| 6 | Merge the producer and hosted databases | Removes the copy step | Highest; follow ADR-006 gates |

Steps 2 and 3 give most of the benefit for the least work.

## Decision for step 3

Vercel does not cache requests that carry an `Authorization` header, so public
reads must be sent without one. A cached page can also outlive an administrator
switching a feature off, by up to its cache time. The owner accepted 60 seconds on
25 December 2026. `backend/contracts/public_reads.json` lists the approved views:
sports, schedules, matches, settled results and model information.

## Considered and not recommended

- **WebSockets or server-sent events:** hold a connection open per visitor. Data
  changes every few hours, so conditional requests are cheaper.
- **GraphQL or a binary format:** compression already removes most of the overhead.
- **Redis:** the CDN and browser caches cover the same reads without another service.
- **Rewriting the backend:** the delay is distance and missing caching, not Rust.

## Limits that matter

Provider limits change; confirm them before relying on them. The hosted database's
plan was not verified.

- [Neon](https://neon.com/pricing): the free plan lists 100 compute hours and 5 GB
  of egress per project each month, then suspends. At 0.25 units, running all
  month uses about 180 hours.
- [Vercel](https://vercel.com/docs/pricing): Hobby lists 100 GB of data transfer
  and 10 GB of origin transfer each month.
- [Vercel cache rules](https://vercel.com/docs/caching/cdn-cache)
- [Cloudflare R2](https://developers.cloudflare.com/r2/pricing/): lists no egress
  charge and 10 GB of free storage, which suits step 5.
