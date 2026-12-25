# GPUI Android source review — 2026-12-08

Candidate: `itsbalamurali/gpui-mobile`, revision
`5f6afdb570ac2d14f239c8b1e81e483392e9afdd`, resolved using `git ls-remote`.
Status: source review only; not selected, compiled or integrated. Downloaded
review files are in `build/verification/android-20261208/gpui-review/`.
Thirteen file SHA-256 fingerprints are recorded in `GPUI_SOURCE_REVIEW.json`.

The [immutable manifest](https://github.com/itsbalamurali/gpui-mobile/blob/5f6afdb570ac2d14f239c8b1e81e483392e9afdd/Cargo.toml)
requires `gpui-pre` and `gpui-pre-wgpu` exactly 0.3.12, with JNI 0.22 and
android-activity 0.6. The local cached GPUI family is 0.3.6 and cannot substitute.
Default features include WebView and many unrelated services; disable defaults
for any proof. Apache-2.0 is among its offered licenses and a LICENSE-APACHE file
exists at this revision. This is not a transitive license audit.

The [host implementation](https://github.com/itsbalamurali/gpui-mobile/blob/5f6afdb570ac2d14f239c8b1e81e483392e9afdd/src/android/host.rs)
adds a plain Activity/SurfaceView path alongside NativeActivity. A process-lived
render thread owns GPUI, receives queued surface/lifecycle/input commands and
retains the renderer across Activity recreation. This is a possible boundary for
a Kotlin host, which would still need to register the Activity, forward surfaces,
resume/pause, motion/key/IME events and implement its IME callback methods.

Specific concerns to resolve in an isolated rendering proof:

- `surface_destroyed` returns after a two-second timeout even if the release flag
  remains false. The comment requires release before returning. Test a stalled
  renderer and establish actual native-window ownership through the timeout;
  static inspection alone does not prove a use-after-free.
- `window.rs` converts non-Send callbacks to Send using unsafe transmute, and
  `platform.rs` does likewise for its launch callback. Verify every execution and
  drop site stays on its owning render thread, or replace these conversions in
  a reviewed patch.
- JNI host registration keeps current and previous global Activity references.
  Review final teardown and repeated recreation for retained Activity state.
- The reviewed text-input queue supports composition, commits, and deletion in
  UTF-16 units or code points. Its legacy callback fallback loses composition
  and exact forward-deletion behavior. The application needs PlatformInputHandler
  integration and actual multistage-IME/device testing.
- Targeted searches in the reviewed Android files did not establish an Android
  accessibility-node bridge or panic containment around JNI entry points.
  Neither is considered implemented based on this search alone.

No external code was executed. Do not promote these source observations to
runtime guarantees. Next proof: one rendered screen with a text field, using
one compatible pinned GPUI family and defaults disabled; exercise rotation,
background/foreground, back, surface loss, composition and accessibility before
adding application navigation. Toolchain selection and the full license closure
remain open. Keep any proof workspace separate from both backend and `fh-core`.
