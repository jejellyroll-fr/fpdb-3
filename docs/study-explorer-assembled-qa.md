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

The tests have also been run on macOS with Qt's native Cocoa platform.
The window manager may allocate a smaller client area than requested, in
which case the exact-size navigation case is skipped. The optional
`FPDB_STUDY_QA_CAPTURE` directory records private screenshots and geometry
for light and dark themes in English and French. Set
`FPDB_STUDY_QA_REVISION` to the tested commit when capturing.

The French capture shows translated controls alongside English study titles,
descriptions and panel names. Review whether the study content should also be
localized. Native operating-system scaling, Windows Snap and Linux window
management remain unverified. Qt scale-factor overrides can exercise additional
rendering densities but do not certify system display scaling. On the test
Mac, overrides of 125%, 150% and 200% reduced the available logical
desktop below the requested 1024×768 client size. The theme cases therefore
skipped at those overrides. At 200%, a diagnostic capture of the constrained
785×396 client showed the detail pane without a visible Open study button.
This smaller geometry needs a separate layout investigation. The full
application shell and Guided return state still need acceptance runs.

Keep screenshots and profiles private. Record the tested SHA, OS, Qt, style,
locale, font, DPR, actual client geometry and any skips in the final
certification report.
