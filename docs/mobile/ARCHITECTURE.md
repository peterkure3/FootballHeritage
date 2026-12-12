# Mobile architecture assessment

Status: initial source inspection, 2026-12-08. Application implementation has not
started. Source: `D:\Github\FootballHeritage`; inspection outputs are in the
separate writable `D:\Github\fh-app` workspace.

## Existing integration boundaries

`backend/src/main.rs` registers the public Actix API under `/api/v1`. Reuse it:

| Capability | Observed entry point | Client consequence |
|---|---|---|
| Sessions | `POST /auth/register`, `/login`, `/logout`, `/refresh` | Reuse existing session semantics; inspect refresh handler before implementing renewal |
| Effective feature policy | `GET /me/features` | Fetch backend-controlled availability; never infer permission from navigation |
| Published prediction | `GET /predictions/{match_id}` | Preserve original generation time and provenance |
| Pipeline features | `/pipeline/{tail:.*}` | Use the Rust gateway, never contact Python directly |
| Chat | `POST /chat` | Inspected handler returns JSON; streaming needs explicit backend work |
| Profile | `GET/PUT /user/profile` | Authenticated existing user API |
| Sports | `GET /sports`, `/sports/{sport}/leagues` | Discover available data rather than trust static navigation |
| Financial/responsible-use | `/wallet`, `/betting`, `/limits` scopes | Preserve existing authorisation and responsible-use constraints |

These paths are relative to `/api/v1`. Registration does not establish live
availability or full response contracts. Additional routes exist.

`AuthService::validate_request_token` decodes JWT and checks PostgreSQL-backed
sessions when configured. Local mobile state must never override revocation.
Login/register response fields include `token` and `user`; do not invent a
separate OAuth refresh-token contract. Keep credentials in Android Keystore-backed
storage and out of SQLite snapshots, logs, and inspection reports.

## Contract inventory

Run from the inspection workspace:

```powershell
.\scripts\inspect-platform.ps1 -Repository D:\Github\FootballHeritage
```

`CONTRACT_INVENTORY.json` records both gateway files, source SHA-256 fingerprints,
route order, and structured policy comparison. The run observed 52 routes per
side with matching policies. It checks duplicates and policy field validity.
It does not prove runtime dispatch, feature-policy enforcement, or response parity.

## Required design decisions

Keep the existing Rust backend, React frontend, and Python pipeline intact.
Start with a small shared Rust client/core boundary, a UI/platform boundary, and
xtask; split further only when dependency or ownership benefits are demonstrated.
No server package, SQLx, or PostgreSQL driver belongs in the mobile dependency tree.

The current documented deployment uses private producer databases plus the hosted
application database. Hosted accounts, sessions, financial state, and approved
publication have distinct ownership from raw feeds/training state. This differs
from the requested single-database topology. Establish the intended authority
contract explicitly; do not merge databases or redirect legacy writers during
mobile implementation. See source `docs/database-ownership.md` and
`deploy/cloud/README.md`.

The frontend sport navigation includes Football, NBA, NFL, WNBA, NCAAB, and College
Football, but its source explicitly disclaims complete data/model coverage. Inspect
the runtime catalogue and pipeline registries before defining supported competitions.

## Remaining gates

Complete response/schema/feature inventory, immutable GPUI source review,
Android proof, baseline measurements, toolchain comparison, then vertical feature
implementation. No API requests, database changes, or backend builds ran here.
