# Study Explorer native acceptance (#1731)

The Study native acceptance workflow runs the assembled host and state tests on
Qt's Windows, Cocoa and XCB backends. It runs on relevant pull requests and can
also be started manually. Each platform uploads its own results, including JUnit
reports, a summary and geometry manifests. Screenshots of the synthetic host are
captured at Qt scale 1 for the 1024×768 and 1920×1080 requests.

To reproduce on a desktop, use a fresh output directory and select the native
backend for that desktop.

```sh
python tools/study_native_matrix.py --platform cocoa --output /tmp/study-native-run
```

Use `windows` on Windows or `xcb` on an X11 desktop. On Linux CI, Xvfb provides
the X11 display. The default Qt scale factors are 1, 1.25, 1.5 and 2. A subset can
be selected with `--scales 1 1.25`.

The manifests record the requested and actual client sizes, available screen
geometry, device pixel ratio, Qt version, theme, language and source revision.
Tests that require an exact client size are skipped when the native window
manager cannot allocate it. The summary records each case, its status and any
reported geometry mismatch. Missing, skipped or failed required cases leave
coverage incomplete and cause the command to fail. The required cases include
every size, language and theme combination, the workflow variants and the
state and negative controls.

Qt scale factors on native backends do not certify operating-system display
scaling. Real Windows display scaling and Snap layouts, and equivalent desktop
scaling checks on macOS and Linux, still require separate evidence on those
systems. Xvfb does not supply a desktop window manager for Snap checks.
