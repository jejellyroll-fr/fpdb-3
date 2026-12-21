# Qt visual test diagnostics (#1412)

The report matrix and research-label contrast audit can write an opt-in JSON
summary for local investigation or PR evidence. No environment variable means
no report is written. Reports stay on the machine unless a developer attaches
one to a PR.

## Run the two visual campaigns

From the repository root, sync the locked test dependencies once, then use the
same commands with a local destination. The `-m qt` override selects the Qt
tests because `pytest.ini` excludes them by default.

```bash
rtk uv sync --frozen --extra test --extra macos
FPDB_QT_DIAGNOSTICS=/tmp/fpdb-report-matrix.json rtk .venv/bin/python -m pytest -m qt -q tests/qt/test_report_matrix.py
FPDB_QT_DIAGNOSTICS=/tmp/fpdb-label-contrast.json rtk .venv/bin/python -m pytest -m qt -q tests/qt/test_research_label_contrast.py
```

The command records revision, Python and package versions, OS, QPA backend,
active Qt style and proxy base, application font and selected palette roles,
screen geometry/DPI/device scale, Qt scaling environment, configured theme and
filter density when exposed by Qt, and explicit theme/density variants exercised
by each campaign, plus test order, counts, and grouped failures. The two campaign
files can be compared directly as JSON.

## Report format and privacy

Each failure includes its test ID, phase (`call`, `setup`, `teardown`, or
`collection`), exception class, normalized signature, and source location.
Groups use phase, exception class, source location, and a digest of the already
sanitized structured visual details. This separates different geometry or
contrast findings without serializing assertion text or raw detail values into
the signature. Parametrized cases receive stable per-test case numbers; their
input values, including text after embedded brackets, are omitted. Setup and
teardown reports are included in observed test order.

The report does not serialize tracebacks, widget text, player data, or SQL
values. Arbitrary strings and paths in visual details are redacted. Invocation
arguments are allowlisted to the documented Qt marker, verbosity flags and
repository-relative test modules.

The matrix records the pane's documented gap and expected invariants beside
measured raw spacing, effective gap, bar, results and geometry values. The
contrast audit records required ratio and painted
pixel count beside measured ratio, foreground/background colors, and pixel
count. Widget identifiers are class names with an enumeration index.

## Controlled mismatch

`tests/test_qt_visual_diagnostics.py::test_diagnostics_compare_locked_style_with_a_failing_proxy`
compares the Fusion `PM_DefaultFrameWidth` with a `QProxyStyle` that forces the
metric to zero. It records both the locked value and the simulated failure in
the same expected/actual format used by the report geometry checks. The test
passes by design; it validates the report path without introducing a failing
suite run. The same tests check stable JSON, signature grouping, and separation
of teardown errors.

## Comparative evidence

The original 66-failure output referenced by the issue was not available in
the checkout. A fresh macOS 27.0.1 arm64 run with Python 3.12.14, Qt 6.11.1,
and the native `macos` style produced 64 failures and 20 passes in the report
matrix; 2 contrast failures and 4 passes in the label audit. The matrix group
reports results 10 px below the bar where the pane documents -1 px. The
contrast failures are both the existing “no glyph pixel differs from the
ground” findings under dark teal and light blue. These match the previously
observed #1418 failure signatures; the contrast campaign itself ran without
diagnostic-instrumentation exceptions after the detail fields were corrected.

Capture a run on a passing locked-style baseline with the commands above and
attach both JSON files when comparing it to the controlled proxy test. The
original baseline output was unavailable, so no passing baseline is claimed
here. The repository test output remains the source of pass/fail status; the
JSON adds comparable environment and geometry/color evidence.
