# Tournament navigation on native Qt

Tested development `032c7e3d2468d05c5b2b40cef3e4f64aa74d180e` with the
synthetic mixed tournament and cash/tournament navigation tests.

The macOS Cocoa run passed 8 tests and skipped 2 sizes. The primary screen
reported 1512 × 859 available logical pixels at DPR 2. The requested
960 × 1040 and 1440 × 900 windows exceed the available height once window
chrome is accounted for. The test records the requested size and screen
geometry in its skip reason. The other four sizes were checked at their
requested dimensions, including replay selection and chip-graph position.

The offscreen mixed-tournament test passed all 7 cases, including all six
requested sizes. Windows Snap and its scaling remain unverified.

```sh
QT_QPA_PLATFORM=cocoa python -m pytest -q -rs \
  tests/qt/test_tourney_navigation_journey_1757.py \
  tests/qt/test_cash_navigation_journey_1757.py \
  tests/qt/test_tournament_replay_sync.py
QT_QPA_PLATFORM=offscreen python -m pytest -q tests/qt/test_tournament_replay_sync.py
```
