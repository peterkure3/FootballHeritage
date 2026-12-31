# Football Heritage discovery — 2026-12-08

## Local assessment

Inspected `D:\Github\fh-app`, including hidden entries. Before this report, only
`AGENTS.md` existed. `git rev-parse --show-toplevel` failed because the directory
is not a Git checkout. No backend, frontend, pipeline, contracts, schemas,
deployment configuration, tests, or dependency manifests are available.

The architecture in the request is a requirement, not verified evidence about
the existing platform. Endpoint names, authentication flows, supported sports,
database bottlenecks, and reusable Rust modules remain unknown. No application
implementation or backend optimisation can be validated against this directory.

## Preliminary external findings

These are documentation observations, not completed feasibility tests.

- [Kotlin Toolchain Android documentation](https://kotlin-toolchain.org/latest/user-guide/product-types/android-app/)
  documents `android/app`, ABI-specific `jniLibs`, ABI filtering, and automatic
  R8 release shrinking. These justify evaluating Rust native library packaging;
  they do not establish build speed or whether Gradle is invoked internally.
- [Kotlin Toolchain FAQ](https://kotlin-toolchain.org/latest/faq/) documents YAML
  configuration and a preview plugin system. Installation and benchmarking have
  not been performed. The web tool could not retrieve `https://kotl.in/install.ps1`;
  installer contents and redirect provenance remain unverified. Nothing was executed.
- [gpui-mobile README](https://github.com/itsbalamurali/gpui-mobile/blob/main/README.md)
  advertises an Android platform layer using wgpu with Vulkan/GL, ARM64/API 26,
  touch, keyboard, and insets. It labels x86_64 untested. Its IME instructions
  require Java host classes, which need inspection for compatibility with the
  requested Kotlin host. The README lists alternative licenses, but the complete
  dependency license closure has not been reviewed. Candidate only; no revision selected.
- [zed-android-port README](https://github.com/Dylanmurzello/zed-android-port/blob/main/README.md)
  describes an alpha editor port with Vulkan, a bundled Linux userland, and a
  hardware-keyboard focus. Its documented reference CPU restrictions conflict
  with broad Android compatibility. Do not adopt the complete editor as the app shell.
- [Upstream Zed](https://github.com/zed-industries/zed) and
  [gpui-toolkit](https://github.com/pierreaubert/gpui-toolkit) are reachable.
  Maintenance, exact revisions, transitive dependencies, and Android suitability
  have not yet been audited for any candidate.

## Implementation sequence after source access

1. Read the supplied checkout's instructions and memory. Inventory backend routes,
   auth, migrations, streaming, frontend features, pipeline, CLI, and deployment.
2. Record a reproducible backend workload and baseline before optimising. Inspect
   query plans only against an authorised development database; preserve prediction
   provenance and existing authorisation.
3. Identify dependency-light contracts and establish a shared Rust client boundary.
   Keep server libraries out of mobile; route every application request through
   the existing backend. Keep Kotlin responsible for Android services.
4. Review GPUI candidate sources and licenses at immutable revisions. Build the
   smallest Android rendering/input/lifecycle proof before selecting a dependency.
   Validate accessibility, IME, teardown, rotation, and 16 KB compatibility on devices.
5. Benchmark identical native and Kotlin inputs through Toolchain, xtask packaging,
   and optimised Gradle. Measure repeated cold, warm, edit, packaging, install,
   and launch cases before choosing an implementation behind `cargo fh`.
6. Implement actual backend features in slices with offline cache, secure sessions,
   tests, desktop preview, and CI. Profile each slice; produce signed APK/AAB only
   after release prerequisites and platform requirements are verified.

## Verification status

No builds, benchmarks, installations, device tests, security audit, or production
readiness checks have run. No APK/AAB exists. No performance result is claimed.
The user subsequently supplied `D:\Github\FootballHeritage`. Read-only access
works, but this session's writable root remains `D:\Github\fh-app`. Reopen the
task in the actual checkout to implement and run builds there.

## Actual checkout: initial inspection

Read its `AGENTS.md`, `CONTEXT.md`, `shared/WORKFLOW.md`, `shared/HANDOVER.md`,
the first 130 lines of `shared/CODEBASE_INDEX.md`, backend Cargo manifest,
frontend package manifest, first 180 lines of backend startup, and existing
performance optimisation documentation. This is an initial inspection, not a
complete audit. Existing tracked modifications and numerous untracked files
must be preserved; the checkout was already dirty.

- Backend uses Actix Web, Tokio, SQLx 0.7.4, PostgreSQL, Serde, JWT, Argon2,
  reqwest/rustls, and tracing. It is a binary package, so shared client models
  need an intentionally separate dependency-light library boundary.
- Startup creates a shared database pool, auth service, AI picks client, and RAG
  service. Existing bounded password work and shared gateway clients should be
  reused. Release uses size optimisation, LTO, one codegen unit, stripping, and
  aborting panics. Compare throughput and symbol-preservation profiles before changes.
- The index records Rust 1.100.0 incompatibility with locked SQLx and a successful
  Rust 1.99.1 launcher configuration. Inspect that launcher before any build;
  this run has not independently reproduced the historical failure or fix.
- Frontend is React 19/Vite with React Query, Zustand, TypeScript checks, and
  Playwright. Its existing scripts include build, lint, tests, and k6 load tests.
- `docs/performance/OPTIMIZATIONS.md` and its linked benchmarks already document
  pool bounds, gateway reuse, bounded password jobs, monitoring, pipeline batch
  sync, and conditional frontend requests. Establish current baselines instead
  of reimplementing these optimisations.
- Searches locate HTTP client construction inside both chat handlers. Inspect
  their full ownership and request flows before proposing reuse; no measured
  bottleneck is established by the search alone.
- A targeted search of backend sources found no WebSocket/SSE implementation
  signatures. Broader route and chatbot inspection is needed before concluding
  whether streaming exists elsewhere.
- Older workflow documentation describes separate pipeline/backend databases;
  newer index entries describe private producer PostgreSQL and publication.
  Resolve current deployment and data-authority topology from code before
  claiming the requested single authoritative database requirement is satisfied.

No source in the actual checkout was changed. No existing dirty files were
discarded. Its environment files were not read.
