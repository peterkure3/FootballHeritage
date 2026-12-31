# Android reference interface — 8 December 2026

The native Kotlin/JNI/GPUI app now implements the supplied Football Heritage
mobile design. Its normal routes are onboarding, Scores, Predictions, Best
Picks, Chat and More, with match centre, forecast, standings and team details.
Forest headers, off-white cards, green buttons, segmented filters, crests,
probability bars, a stadium hero and five native bottom tabs replace the former
catalogue-only presentation. Native text fields and login/selection dialogs
provide Android input alongside the GPUI renderer.

More → Developer tools preserves the previous dark GPUI catalogue test screen,
search/filter controls, native and surface touch counters, Connect, and a
clickable backend preview link. Preview opens `/health` on the selected validated
HTTPS origin (HTTP is allowed only for loopback development). The default is
https://footballheritage-backend.vercel.app.

Developer tools → Explore reference design enables sample fixtures and picks.
Every sample screen is labelled `DESIGN PREVIEW · REFERENCE DATA`. Use live
backend data exits this mode. Normal launches do not silently use samples.
Fixture cards, filters, favourites, detail tabs, team links and chat prompts
respond to user input. Preview chat is explicitly marked as reference output.
Live Today filters fixture dates against the device's local calendar day;
Upcoming accepts scheduled/TIMED fixtures from today onward. Counts reflect the
selected filter, and prediction day selection uses the same rule. Missing or
invalid dates are excluded rather than incorrectly called today's fixtures.

The shared HTTP client adds existing event, football-fixture, prediction and
authenticated chat contracts. Live predictions require an actual published
record with valid probabilities and show model/time/freshness metadata. Login
uses the existing backend and keeps the token only in memory, isolated to its
origin. Logout waits for backend confirmation. No production accounts, database
rows, deployment configuration or backend source were changed for this work.

## Artifact

- `mobile/android/build/football-heritage-preview.apk`
- Version `0.2.0-preview`, code 2; ARM64 debug signed; API 26–36.
- Size: 96,629,367 bytes.
- SHA-256: `625703acedbcbe30e981648649d1a70d1d0e40682bd6ddc6e709b278b1aa1a0b`.
- Builder: `py -3 mobile/build-apk.py`; Rustup stable 1.98.1, Kotlin 2.4.10,
  pinned D8 9.6.0, NDK 28.2, pinned GPUI 0.3.12 family.
- APK signature verification and 16 KiB ZIP/ELF alignment passed.

## Evidence

Evidence root: `build/verification/android-ui-20261208/`.

- `screens-first/`: eleven initial route captures, all passed.
- `screens-final/`: final font/artwork welcome capture passed; an ADB server
  disconnect interrupted the next route. Cleanup completed.
- `screens-final-resumed/`: the other ten routes passed after ADB recovered;
  no GPUI panic or cleanup errors. A later spacing refinement equalized segment
  widths, aligned the prediction selector and colored Log out red.
- Shared fh-core: 15 contract tests plus Rustdoc passed; Clippy with warnings
  denied passed. Cargo formatting uses `rustup run stable cargo fmt` because
  PATH's standalone Cargo does not support `cargo +stable`.
- `navigation/report.json`: final APK passed fourteen route/action checks,
  including actual GPUI card taps, all five native bottom tabs, match → forecast
  → back → team, standings, prompt-to-composer, reference chat send, More →
  Developer tools, original developer controls and opening the configured
  backend's `/health` URL in the browser. Final prediction/team/More/chat and
  Developer screenshots are in `navigation/`.
- `developer-regression/report.json`: all seven original install, catalogue,
  native touch, search/IME, background/foreground, rotation and renderer/lifecycle
  checks passed against the final APK; device settings and temporary ADB files
  and reverse rules were restored/removed cleanly.

The final live capture caught an initial filter that showed all fetched fixtures
under Today. That implementation was replaced with date/status matching,
filtered counts and prediction empty states; the final rebuilt APK includes this
repair. Initial `live.png` is evidence of the issue, not a final UI acceptance
capture. Corrected captures are in `live-dates/`.
Those captures show Today with 0 matches and Upcoming with 50 scheduled future
fixtures from the public backend. The app's live catalogue reported one sport
and NBA Basketball with 10 events. No reference preview banner is present in
these live-mode captures. Navigation checks were repeated successfully after
the date-filter repair.

## Scope remaining

Live picks, complete standings/squad/stat feeds, match event timelines,
notifications and offline downloads need their backend/data slices. Current
missing data states explain availability instead of inventing results.
Keystore-backed persistent login and token refresh are unfinished. The native
controls are accessible, but complete GPUI TalkBack/IME semantics need work.
Only the authorized API 33 Samsung SM_F127G (4 KiB pages) was tested; API 26 and
16 KiB runtime compatibility remain separate gates. Release optimization,
asset/license review, production signing and an AAB remain release work.

The stadium image reuses an existing project asset. Team crests use ESPN's
public CDN. Bundled static Roboto regular/bold include their Apache 2.0 license.
No commit, staging or push was performed. Existing unrelated edits are retained.

Preservation audit: `preservation-report.json` compares 2,571 pre-existing dirty
or untracked files with the starting snapshot: 2,560 byte-identical and 11
authorized changes, with no unexpected changes. The final phone launch restores
the public HTTPS backend after all temporary fixture tests. Root `MEMORY.md`
records completion, working commands, failed approaches and the next slice.
