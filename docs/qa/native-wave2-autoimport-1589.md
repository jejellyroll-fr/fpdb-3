# Desktop Auto Import startup

## Root cause and reproduction

The desktop tab called `startClicked` with two arguments after `self`, producing a `TypeError` with `--autoimport`. A real offscreen Qt tab reproduces the startup path.

## Changes and regression coverage

Consume the startup request once and use the checkbox signal for both manual and automatic starts. Reuse the existing tab, restore the UI after failed startup, and dispose of stopped timers. The Qt tests cover repeated starts, stopping, busy locks, failed HUD launch and retry.

## Validation and limitations

Qt widgets, signals and timers are real. The tests substitute the import worker and HUD process. A macOS source launch with `--autoimport`, an isolated data directory, isolated lock paths and a separate HUD port started one HUD, which bound its port and reported its database worker ready. This offscreen smoke test does not certify packaged startup. Platform and packaging checks require the applicable CI jobs. No personal configuration or PT4 database is used.

Startup forwards command-line arguments without losing their boundaries. Unexpected HUD launch and summary I/O errors are logged and release the owned resources so a manual retry can proceed.

A Qt contention test uses a real POSIX lock and verifies that a failed start preserves the other owner's note and that manual retry succeeds after release. Headless HUD configuration paths are also passed as separate arguments.

## Compatibility and credits

The headless and storage-fault paths remain covered by their existing suites. The Wave 1 parser and database changes are independent of this startup path. No PT4 code changes are included.

[bagage](https://github.com/bagage) identified the historical startup call in [PokeitCo/fpdb-chaz#24](https://github.com/PokeitCo/fpdb-chaz/pull/24). EasternSun300 reported a Windows check of the historical fix. The current PySide6 lifecycle and regression tests were developed for fpdb-3.

Related issue [#1589](https://github.com/jejellyroll-fr/fpdb-3/issues/1589).
