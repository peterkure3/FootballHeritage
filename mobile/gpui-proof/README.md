# Isolated Android GPUI host

This workspace builds `libfh_gpui.so` for the Kotlin host in `../android`.
It deliberately does not join the shared-client workspace or the backend.
Use `py -3 mobile/build-apk.py` from the repository root for the configured build.

All GPUI entities live on the platform's render thread. JNI transfers native
window references, lifecycle/input messages and owned strings. View updates use
the render-thread dispatcher and a thread-local entity handle, never a Send cast
of application entities. JNI entry points use `EnvUnowned::with_env` to contain
Rust unwinding at the Java boundary. Android's EditText owns text composition.

Integration repairs established during the proof:

- The transitive android-activity glue requires an `android_main` symbol even
  when the APK uses a plain Activity. A fail-closed unused entry is supplied.
- The pinned source directly references the API-29
  `android_get_device_api_level`. The host supplies an API-26-compatible getter
  through Bionic's stable SDK system property, keeping the minimum SDK at 26.
- Final native linking uses `-z defs` so unresolved symbols fail the build.
- JNI 0.22 and NDK 0.9 use different Rust names for the same JNI C pointer ABI;
  the native-window call explicitly casts those raw pointers.
- GPUI must use a loaded Android font family (`Roboto`), not the Android widget
  alias `sans-serif`, which is unavailable to this text renderer.
- If upstream surface release reaches its two-second timeout, this experimental
  host terminates rather than allowing a potentially live surface to be reused.

The last safeguard is containment, not a complete upstream lifecycle repair.
Upstream retains Activity global references and converts some non-Send callbacks
to Send internally. Full stalled-renderer stress, memory-retention review and an
Android accessibility-node bridge remain release gates. Native accessible controls
and a SurfaceView summary do not establish full GPUI accessibility conformance.
