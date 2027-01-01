# Packaged review dialog · #1630

Run the probe against a disposable PyInstaller bundle with
`python -m tools.hh_dialog_frozen_smoke --bundle PATH_TO_BUNDLE`.
It copies a temporary probe into the bundle and removes it afterward. The
launcher isolates home, configuration and temporary paths and uses synthetic
history only.

On macOS ARM64, Python 3.11.16, PySide6 6.12.1 and PyInstaller 6.22.3, the
application built at `11413ceef16d8c778bef461b3fd566a83cfbfc45` passed with
`QT_QPA_PLATFORM=offscreen` and `QT_SCALE_FACTOR=2`.

The original probe opened the real dialog at 640 × 480, ran a worker preview,
opened settings and approved export with the keyboard, checked explicit source
reveal and verified that returning to preview revoked approval. The input
remained unchanged.

The revised probe checks Qt accessible names, saves the approved output,
checks that the synthetic names are masked and reports worker reason codes.
The PyInstaller CI matrix runs it on Linux and Windows at double scale.
Those builds must pass on the PR revision to establish packaged coverage.

This is an offscreen high-DPI check. Native screen-reader interaction and
physical small displays still require manual verification for [#1630](https://github.com/jejellyroll-fr/fpdb-3/issues/1630).
