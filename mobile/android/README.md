# Football Heritage Android preview

The app uses a Kotlin Activity, a JNI bridge and a GPUI-rendered sports catalogue.
It opens against the existing public HTTPS backend, reads guest feature policy,
then loads `/api/v1/sports` through `fh-core`. There are no direct database or
Python connections. Search uses Android's native EditText for IME, selection and
accessibility, with filtered results rendered in GPUI. Connect changes the backend
origin; only that nonsecret origin is stored in private preferences.

The current build covers guest catalogue browsing, search and the platform proof.
It does not yet provide login, predictions, bets, wallet operations, offline data,
or Keystore-backed sessions. The interaction-check control is for the preview.
This is a debug-signed ARM64 build, not a store release.

## Build

From `D:\Github\FootballHeritage`:

```powershell
py -3 mobile/build-apk.py
```

Output: `mobile/android/build/football-heritage-preview.apk`.
Build evidence: `mobile/android/build/build-report.json`.
The signing key, intermediate files, logs and APK are ignored by Git. The script
creates a local debug key, never asks for or uses a production signing key.

Required installed tools are JDK 21, Kotlin compiler 2.4.10, Android SDK platform
36/build-tools 36.0.0, NDK 28.2.13676358, and Rust with the ARM64 Android target.
The verified Rustup stable alias currently resolves to 1.98.1; use
`--toolchain 1.98.1` if that exact toolchain is separately installed. `--sdk` and
`--kotlin` override installation paths. Kotlin compiles to JVM 1.8 bytecode.

Google R8/D8 9.6.0 is downloaded only if absent and checked against the pinned
SHA-256 `2d3ae300fc213fd5dd5623883a808194c9e02bf6fa72208cb331a1058a1779cf`.
The SDK's older D8 cannot process Kotlin 2.4 metadata. Rust dependencies must be
fetched before an offline build:

```powershell
rustup run stable cargo fetch --locked --manifest-path mobile/gpui-proof/Cargo.toml
```

The builder invokes Kotlin, D8, aapt2, Cargo, zipalign and apksigner directly.
It does not require Gradle or a Kotlin Toolchain installer. This is a working
packaging path, not a benchmark proving one tool faster than another.
`--skip-native` only repackages an already built native library; use the default
command after Rust edits to avoid shipping stale code.

The manifest targets API 36 with minimum API 26. The native library and packaged
ZIP entries are checked for 16 KiB alignment. Runtime compatibility still needs
separate API 26 and 16 KiB device/emulator tests; alignment alone is insufficient.

## Device verification

With one authorized device attached:

```powershell
py -3 scripts/verify-android-apk.py --adb "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe" --apk mobile/android/build/football-heritage-preview.apk --output build/verification/android-apk-20261208/device-final
```

The harness installs the app and serves synthetic fixtures through a temporary
ADB reverse rule. It tests the Kotlin/JNI/Rust catalogue flow, native accessible
controls, input, background/foreground and rotation, and saves screenshots and
the app's logs. It restores rotation settings and removes its temporary files and
reverse rule. It leaves the APK installed. Synthetic fixture results do not prove
the live backend or TLS path; those need a separate normal app launch.

The upstream platform is pinned at
`5f6afdb570ac2d14f239c8b1e81e483392e9afdd`, with mobile default features disabled
and the compatible GPUI 0.3.12 family locked. The framework still has experimental
ownership and accessibility boundaries; see the source review and APK report.

## Reference design interface (0.2.0 preview)

The default interface follows the supplied Football Heritage design: stadium
onboarding, Scores, Predictions, Best Picks, Chat, More, match and prediction
details, standings and team views. More → Developer tools retains the original
GPUI catalogue/counter test screen, search, connection controls and a clickable
backend preview link (`/health` on the selected backend).

Developer tools → Explore reference design enables explicitly labelled sample
fixtures and picks. Use live backend data switches back. Sample data is never
presented as current backend results. Live predictions require a published
prediction; missing picks, standings and detailed team data show empty states.
Login and chat use the existing backend contracts. Sessions are memory-only and
end when the app process exits; encrypted persistent sessions remain future work.

`py -3 scripts/verify-android-design.py` accepts the same `--adb`, `--apk` and
`--output` arguments as the device harness and captures all eleven design routes.
See `docs/mobile/ANDROID_UI_20261208.md` for final evidence and known limits.

Assets: stadium photograph reused from existing project assets; team crests
from ESPN's public team image CDN; Roboto regular/bold from Google Fonts'
Roboto repository, with its Apache 2.0 license in `gpui-proof/assets`.
