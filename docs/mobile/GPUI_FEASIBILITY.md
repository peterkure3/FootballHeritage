# GPUI feasibility: source-screening findings

Checked 2026-12-08. No candidate has been selected or compiled. Moving `main`
sources below identify risks; they are not reproducible dependency pins.

| Candidate | Observed evidence | Next gate |
|---|---|---|
| Zed GPUI | GPUI package declares Apache-2.0 and desktop-oriented defaults | Inspect Android platform implementation and shared trait compatibility |
| gpui-mobile | Dedicated Android/mobile layer; namespaced GPUI dependencies | Small proof with defaults disabled; inspect IME host and renderer |
| gpui-toolkit | Android platform crate inside a broad toolkit workspace | Isolate platform crate and evaluate dependency/toolchain closure |
| zed-android-port | Alpha full-editor port, reference CPU restrictions | Reference platform work only; avoid bundling editor/userland |

## Compatibility findings

[gpui-mobile manifest](https://github.com/itsbalamurali/gpui-mobile/blob/main/Cargo.toml)
declares `gpui-pre` and `gpui-pre-wgpu` exactly 0.3.12, JNI 0.22, NDK 0.9,
and android-activity 0.6 NativeActivity integration. Defaults include `webview`
and many unrelated services. Any proof must disable defaults and inspect actual
compiled features. Its Android renderer intentionally avoids desktop font-kit.
Do not combine its namespaced types with arbitrary upstream GPUI versions.

[gpui-toolkit workspace](https://github.com/pierreaubert/gpui-toolkit/blob/main/Cargo.toml)
declares edition 2024/Rust 1.100 and GPUI dependencies from its separate
`sotf-3rdparties` fork without immutable revisions in those declarations. That
requires mobile toolchain isolation from the backend's existing 1.99.1 launcher.
Its [Android manifest](https://github.com/pierreaubert/gpui-toolkit/blob/main/crates/gpui-android/Cargo.toml)
declares AccessKit and documents JNI raw-type version differences. Declaring an
accessibility dependency does not prove working Android accessibility.

[Upstream GPUI manifest](https://github.com/zed-industries/zed/blob/main/crates/gpui/Cargo.toml)
declares Apache-2.0 for the GPUI package, separately from the editor's licensing.
Review each selected crate and transitive notices rather than equating the editor
license with every reusable framework component.

## Required proof before selection

Pin the entire compatible GPUI family to immutable sources. Review Android host
ownership and panic/exception boundaries. Demonstrate rendering, touch/momentum,
composition/deletion/selection through IME, rotation, density/insets, back,
foreground/background, accessibility semantics/focus, and clean teardown. Test
ARM64 and intended emulator ABI, with API 26 compatibility separately from target
SDK compliance. No row is passed based on a README or screenshot.

The [current Google Play target policy](https://support.google.com/googleplay/android-developer/answer/11926878)
requires API 36 or higher for new phone/tablet apps and updates from August 31,
2026. Recheck at release. Google's [native page-size guidance](https://developer.android.com/guide/practices/page-sizes)
requires inspecting ELF alignment, APK alignment, and testing a 16 KB environment.
Validate every packaged native dependency, not only the application's Rust library.

## Unverified

Maintenance cadence, immutable revisions, full license closure, Android source
correctness, binary size, startup, renderer performance, APK/AAB packaging, and
physical-device behaviour all remain unverified. API access for a candidate commit
lookup failed through the web tool; do not invent a commit hash.
