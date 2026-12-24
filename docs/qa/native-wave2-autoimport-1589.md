# Desktop Auto Import startup

## Root cause and reproduction

The desktop tab called `startClicked` with two arguments after `self`, producing a `TypeError` with `--autoimport`. A real offscreen Qt tab reproduces the startup path.

## Changes and regression coverage

Consume the startup request once and use the checkbox signal for both manual and automatic starts. Reuse the existing tab, restore the UI after failed startup, and dispose of stopped timers. The Qt tests cover repeated starts, stopping, busy locks, failed HUD launch and retry.

## Validation and limitations

Qt widgets, signals and timers are real. The tests substitute the import worker and HUD process. Packaged startup and platform behavior require the applicable CI jobs. No personal configuration or PT4 database is used.

## Compatibility and credits

The headless and storage-fault paths remain covered by their existing suites. The Wave 1 parser and database changes are independent of this startup path. No PT4 code changes are included.

[bagage](https://github.com/bagage) identified the historical startup call in [PokeitCo/fpdb-chaz#24](https://github.com/PokeitCo/fpdb-chaz/pull/24). EasternSun300 reported a Windows check of the historical fix. The current PySide6 lifecycle and regression tests were developed for fpdb-3.

Related issue [#1589](https://github.com/jejellyroll-fr/fpdb-3/issues/1589).
