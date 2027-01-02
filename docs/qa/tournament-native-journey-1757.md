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

## Linux ARM64 with X11

The cash, tournament and keyboard-palette journeys passed on Debian Trixie
ARM64 using Qt's XCB backend, Xvfb and Openbox. Both virtual screen sizes,
1280 × 720 and 1024 × 768, passed all seven tests with networking disabled.
The test for forwarding a tournament preview now mocks the filtered replay
population and checks that the selected hand also updates the chip series.

Run on a Linux test installation with the project dependencies, pytest-qt,
Xvfb and Openbox available.

```sh
for screen in 1280x720x24 1024x768x24; do
Xvfb :99 -screen 0 "$screen" -ac &
xvfb_pid=$!
export DISPLAY=:99 QT_QPA_PLATFORM=xcb FPDB_HUD_NOTIFY=0
sleep 2
openbox &
openbox_pid=$!
sleep 1
python -m pytest -q -o addopts= -p no:cacheprovider \
  tests/qt/test_cash_navigation_journey_1757.py \
  tests/qt/test_tourney_navigation_journey_1757.py \
  tests/qt/test_navigation_palette_1757.py
kill "$openbox_pid" "$xvfb_pid"
wait "$openbox_pid" "$xvfb_pid" 2>/dev/null || true
done
```

The virtual screens exercise X11 focus and navigation. Physical scaling,
Windows Snap and screen readers remain unverified.
