# Android continuation — 2026-12-08

Read `D:\Github\fh-app\MEMORY.md` and all four referenced reports before
working in this checkout. Imported those historical reports and their inventory
script here without altering the inspection workspace. Their statements that no
application code exists describe that earlier inspection; current code is under
`mobile/`. Root `MEMORY.md` and the AGENTS routing now establish read-first and
end-of-run recording for subsequent sessions.

## Delivered

An independent, locked Cargo workspace with a reusable shared client for login,
logout, effective features and the runtime sports catalogue. Its own README
documents the contract, session responsibilities, commands and limitations.
No backend, pipeline or React source was changed. No database or hosted-service
operation was performed. The existing private producer/application database
ownership remains intact; consolidation is an unresolved product architecture
decision, not a prerequisite for an HTTP-only mobile client.

The inventory script regenerated 52 backend and 52 pipeline gateway routes with
matching policies and ten source fingerprints. This is static evidence, not
runtime availability or response-schema parity for the complete platform.

The GPUI candidate now has an exact source-review revision and concrete host,
input, surface teardown and callback-ownership findings. See
`GPUI_REVIEW_20261208.md`; rendering has not been built or selected.

## Verification and limits

Baseline tools: Rustup stable resolves to rustc 1.98.1; standalone PATH tools are
1.100.0. Backend retains its existing 1.99.1 launcher. Mobile uses explicit rustc,
rustdoc and tool PATH selection; compiler installation and global defaults were
not changed. NDK 28.2.13676358 and Android API 36 were already installed.

The native ARM64 `backend_probe` built and ran on an authorized physical phone
with Android API 33 and 4 KiB pages. Against the harness's synthetic local server,
it requested `/api/v1/me/features` then `/api/v1/sports`, decoding one enabled flag
out of two, one sport and two events. The temporary executable and ADB reverse
rule were removed successfully. Machine evidence:
`build/verification/android-20261208/device-core.json`.

`llvm-readelf -lW` showed all four executable LOAD segments aligned to `0x4000`.
This checks the probe ELF only; no APK alignment or 16 KiB device run occurred.
The phone test did not exercise production TLS, accounts, a live backend, JNI,
rendering, offline persistence, or secure storage. No APK/AAB exists.

Final checks passed: 11 HTTP contract tests plus the Rustdoc target, rustfmt,
Clippy with warnings denied, ARM64 native probe build, x86_64 Android compilation
check, and Python harness syntax compilation. The normal dependency tree excludes
SQLx, Actix, PostgreSQL and GPUI. Final rebuilt probe execution and cleanup passed.

Preservation verification matched all 2,479 original dirty-file fingerprints.
For `shared/CODEBASE_INDEX.md`, the original 105,463-byte prefix matches exactly;
only the new Android entry was appended. Other pre-existing dirty files remained
byte-identical. Evidence: `build/verification/android-20261208/preservation.json`.
No changes were staged, committed or pushed.

The full test command initially passed all ten integration tests but failed
Rustdoc because it selected standalone 1.100.0 against 1.98.1 artifacts. Selecting
RUSTDOC and tool PATH explicitly fixed that failure without cleaning artifacts.
Initial Android checking could not find NDK Clang; explicit target CC/AR/linker
and NDK PATH selection fixed it. Do not repeat either unconfigured command.
Fallow remains unavailable from the earlier run; no fresh Fallow result is claimed.

Capturing the launcher through a `2>&1 | Tee-Object` pipeline failed because
Windows PowerShell treated Cargo's normal stderr progress as terminating errors
under the launcher's strict error mode. Direct launcher calls completed normally.
The first index-prefix audit excluded an original newline at the append boundary;
checking the exact byte-prefix hash corrected the audit without editing the file.

## Next implementation slice

1. Review `mobile/README.md` and this run's final verification record. Do not redo
   the imported discovery or the completed client contracts.
2. Make an isolated GPUI rendering proof from the reviewed revision, inspect and
   lock the whole compatible 0.3.12 family, and select a compatible mobile compiler.
   Resolve the source-review concerns before choosing the platform layer.
3. Inspect the Kotlin installer as text, establish immutable tooling inputs, then
   compare Kotlin Toolchain, xtask packaging and optimized Gradle on identical inputs.
   No performance winner is established.
4. Implement the Kotlin/JNI lifecycle and secure-storage host, then connect the
   shared client to the first real feature screen. Remaining API/feature inventory,
   gateway 202 workflow, offline read-only snapshots, device accessibility, release
   packaging, backend baselines and device profiling are still open.
