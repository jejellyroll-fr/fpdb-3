# Study Explorer assembled acceptance

Run the offscreen desktop-host tests with

```sh
QT_QPA_PLATFORM=offscreen python -m pytest -q -m qt tests/qt/test_study_assembled_acceptance.py
```

The host runs the desktop tab-opening methods from `fpdb.pyw` in a Qt
main window with a tab widget. It uses disposable SQLite data imported from
the Hold’em, tournament and Omaha synthetic corpora. The test does not launch
the full application shell.

The matrix covers the eight requested logical sizes, search and category
selection, favorites, keyboard opening, a source-hand replay, return to the
same tab, and resize round trips at the explorer's layout thresholds. Separate
cases open MTT, four- and five-card Omaha, and the 15-panel river study.

## Coverage limits

The initial run used macOS, Qt 6.12.1 and the offscreen platform. Logical
window sizes do not establish native 100/125/150/200% scaling. Native
Windows Snap, Linux and macOS window-manager behavior, theme changes and
English/French visual review remain pending. The full application shell,
Guided return state, clipping and contrast need additional acceptance runs
after the navigation, header and source-hand PRs are integrated.

Keep screenshots and profiles private. Record the tested SHA, OS, Qt, style,
locale, font, DPR, actual client geometry and any skips in the final
certification report.
