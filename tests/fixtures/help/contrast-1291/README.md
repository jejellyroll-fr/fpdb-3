# Help reader contrast captures

These are synthetic Qt captures for #1291, using the guide and transparent
diagrams created by `tests/qt/test_help_reader_contrast.py`. They contain no
player data. The filenames identify the bundled theme, text scale, and window
size. The wide window is 1100 × 760 and the narrow window is 620 × 520.

The 1× and 1.5× cases use the application text-size preference. The application
preference currently stops at 1.5×, so the 2× case uses the reader's 200% zoom
with the application at 1×. The JSON files record the measured foreground and
background colors, WCAG contrast ratios, and actual window sizes for each
case. Text is checked against 4.5:1 and diagram marks against 3:1.

Regenerate from the repository root in an environment with the project's
test dependencies installed:

```bash
QT_QPA_PLATFORM=offscreen \
FPDB_HELP_QA_CAPTURE_DIR=tests/fixtures/help/contrast-1291 \
python -m pytest -m qt tests/qt/test_help_reader_contrast.py
```

The committed captures were made on macOS with Python 3.13.13 and PySide6
6.12.1, using the English interface. Font rendering and native styles can
differ across systems. The tests measure the current Qt painting and do not
compare screenshot pixels to these files. Native themes and screen readers
still need platform-specific verification.
