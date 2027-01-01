# Android APK — 2026-12-08

Built and installed a working ARM64 preview with a Kotlin Activity, JNI bridge,
GPUI 0.3.12-family renderer and the existing `fh-core` client. The default public
HTTPS backend is `https://footballheritage-backend.vercel.app`. Its guest feature
policy and sports catalogue load directly through the Rust API. The app renders
available sports and event counts and filters them through native Android input.

## Artifact

- APK: `mobile/android/build/football-heritage-preview.apk`
- Size: 82,702,967 bytes (about 79 MiB)
- SHA-256: `7dd7cc4a1225c5065a03c1c58560712e82f817b1a13b35041b211163caebd227`
- Package: `com.footballheritage.app`; version `0.1.0-preview`
- ARM64; minimum API 26; target API 36; debug signing only
- APK signature verification passed using v2/v3; ZIP and native LOAD segment
  alignment checks passed at 16 KiB

Full build manifest: `mobile/android/build/build-report.json`.
Build/device commands: `mobile/android/README.md`.

## Physical-device evidence

On the connected Android API 33 / 4 KiB-page phone, the final fixture harness
passed installation, Kotlin/JNI/Rust catalogue loading, an accessible native
interaction, search input, background/foreground, and rotation with Activity
recreation. The app's logs contained GPUI readiness and no renderer panic or
surface-release timeout during this final run. Rotation settings, temporary files
and the harness's ADB reverse rule were restored/removed successfully.

Evidence: `build/verification/android-apk-20261208/device-single-task/report.json`,
screenshots and `app-log.txt`. The screenshots were visually inspected: the
catalogue is rendered by GPUI, not a black SurfaceView behind native controls.

A separate normal launch against the **live HTTPS backend** succeeded on the
phone and displayed NBA Basketball with ten events. A tap on the visually
located GPUI button incremented the Rust view's counter, confirming the actual
SurfaceView touch/JNI path as well as the native-control path.
Evidence: `build/verification/android-apk-20261208/live/report.json` and
`catalogue.png`. The live counts describe that observation, not a fixed data set.

Rust formatting and Python syntax compilation passed. Pyflakes is not installed,
so no Pyflakes result is claimed. Existing shared-client tests were already
verified in the preceding run; the shared-client source was not changed here.

## Repairs established by execution

- Export the transitive NativeActivity entry symbol even though this APK uses
  a plain Kotlin Activity. The first artifact installed but failed `dlopen`
  without it; that failed artifact has been replaced.
- Link with `-z defs`. This caught the upstream direct API-29 getter reference
  before installation; an API-26 Bionic-property compatibility implementation
  now supplies it without raising the minimum SDK.
- Use the JNI 0.22 borrowed-string API and explicit JNI/NDK raw pointer ABI casts.
- Select the loaded `Roboto` font. GPUI cannot resolve the Android widget alias
  `sans-serif`; it caused a first-frame panic and the guarded teardown terminated
  that earlier failed build. The final build renders and survives lifecycle tests.
- Use a single root Activity. The standard launch mode created a second root
  during return-from-home and cleared search state; the final lifecycle check passes.
- Use pinned Google D8/R8 9.6.0 with Kotlin 2.4.10. SDK D8 8.10.9 cannot process
  Kotlin 2.4 metadata. The documented minimum 9.1.29 was not published at the
  queried Maven URL; metadata identified 9.6.0. Its official checksum and local
  SHA-256 were verified. A temporary older-language/runtime packaging experiment
  was superseded; the final APK uses Kotlin/stdlib 2.4.10 without that downgrade.
- Pass compiled resources as resources, not an unintended aapt2 overlay.

## Scope and release gates

This is the requested rendering/host APK and a usable guest catalogue preview.
Login/Keystore sessions, predictions, betting, wallets, offline data and complete
platform feature parity remain future slices. No account, financial, database,
deployment or production configuration mutation was performed.

Final preservation audit covered 2,522 pre-existing dirty files: 2,519 stayed
byte-identical, the index and mobile README retained all original bytes with
append-only additions, and only the authorized root memory was replaced.
There were no unexpected changes. Evidence:
`build/verification/android-apk-20261208/preservation.json`. No changes were staged,
committed or pushed, and the final APK hash matches the successfully tested build.

The upstream framework is still experimental. Full multistage IME testing,
TalkBack/GPUI semantic nodes, retained Activity references, stalled-renderer
stress, API 26 runtime testing, a 16 KiB environment, x86_64 UI runtime, release
optimization, transitive license review and production signing remain open.
The real Android EditText handles composition; this does not establish a complete
GPUI PlatformInputHandler implementation. The surface timeout guard terminates
on unsafe teardown rather than providing recovery.
