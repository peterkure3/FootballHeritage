# Football Heritage Android foundation

Start each agent run by reading [../MEMORY.md](../MEMORY.md). Current progress
and evidence: [continuation report](../docs/mobile/CONTINUATION_20261208.md).

This independent Cargo workspace contains `fh-core`, the shared HTTP client for
the Android application and a future desktop preview. It does not import the
backend binary, SQLx, PostgreSQL drivers, Python, or GPUI. Backend and mobile
lockfiles, dependency graphs, compiler selection and build directories are separate.

Implemented against the existing Actix handlers:

| Method | Backend path | Behavior |
|---|---|---|
| POST | `/api/v1/auth/login` | Decode existing `token` + `user` response |
| POST | `/api/v1/auth/logout` | Report success only after confirmed backend response |
| GET | `/api/v1/me/features` | Guest or authenticated flags; unknown flags deny |
| GET | `/api/v1/sports` | Decode the runtime sports and league catalogue |

Every request goes to a fixed path on one configured backend HTTPS origin.
The client shares its connection pool, applies 10-second connect / 30-second total
timeouts and a 2 MiB response bound, and follows no redirects or retries.
The development constructor permits HTTP only to literal loopback addresses.
HTTP 202, 401, 403, 429 and 503 are returned to the caller as distinct status
errors. A 202 is pending work, never completed feature data.

`SessionToken` redacts Debug, zeroes its owned string on drop, and cannot be
serialized. `with_secret` is the intended secure-storage bridge boundary.
Transient HTTP/library copies are not guaranteed to be zeroed. The platform host
must implement Keystore-backed persistence and clear credentials and feature
state on 401. Never persist authorization policy or use it to bypass server checks.
Logout failure requires a pending revocation action; erasing a local token cannot
confirm remote logout. Registration, token renewal and storage are not implemented.
The current backend refresh handler returns a placeholder message without a token.

## Local checks

Run these sequentially from the repository root in PowerShell:

```powershell
.\mobile\check.ps1 -Action test
.\mobile\check.ps1 -Action fmt
.\mobile\check.ps1 -Action clippy
.\mobile\check.ps1 -Action check -Target aarch64-linux-android
.\mobile\check.ps1 -Action check -Target x86_64-linux-android
.\mobile\check.ps1 -Action probe -Target aarch64-linux-android
```

The launcher uses the installed Rustup `stable` toolchain explicitly. The verified
local baseline is Rust 1.98.1; this alias is not an immutable compiler pin. Pass
`-Toolchain 1.98.1` if installed under that exact name. It selects matching rustc,
rustdoc and tools on PATH, restores the previous environment, and uses offline,
locked dependencies. It never installs missing components. For a fresh machine,
provision Rust 1.98.1, rustfmt, Clippy and the two Android targets, then download
the locked dependencies before running offline checks.

Android commands use NDK `28.2.13676358`, API 26 Clang, and 16 KiB ELF segment
alignment. Override `-AndroidSdk` / `-NdkVersion` for another installation. API 26
is the native minimum; the future application must separately target API 36 or
the policy in force at submission. These commands do not package an APK/AAB.

## Physical-device transport smoke

Authorize USB debugging and build the ARM64 probe first. Select `--device SERIAL`
if multiple devices are attached. From the repository root:

```powershell
py -3 scripts/verify-android-core.py --adb "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe" --binary mobile/target/aarch64-linux-android/debug/examples/backend_probe --output build/verification/android-20261208/device-core.json
```

The harness serves synthetic fixtures on PC loopback, creates one temporary ADB
reverse rule, uploads a uniquely named executable to `/data/local/tmp`, verifies
requests and decoded output, then removes both. It does not access application
accounts or databases. This is native client verification, not a live API, TLS,
GUI, lifecycle, accessibility, APK packaging, or 16 KiB device test.

The GPUI candidate is recorded at an immutable review revision in
[the source review](../docs/mobile/GPUI_REVIEW_20261208.md). It has not been added
as a dependency; rendering and host selection remain behind that proof gate.

## Android APK continuation

The next run added an isolated GPUI workspace and Kotlin/JNI Android host.
See [android/README.md](android/README.md) for the current APK build and device
commands; the earlier foundation report above remains historical evidence.
The preview uses the existing live HTTPS backend for guest feature policy and
the sports catalogue. Full platform feature parity is still in progress.
