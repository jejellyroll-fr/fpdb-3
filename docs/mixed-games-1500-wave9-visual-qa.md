# Wave 9 — Independent visual QA

## Result

GO WITH DOCUMENTED LIMITATIONS for Research and Replayer on macOS Qt offscreen. The same anonymized repository hand history was imported into a fresh temporary SQLite database for each run. No personal configuration or PT4 database was used.

The current development reference was `468d6683b`. The Wave 8 reference was `b783b9287` and the cumulative validation revision was `08327700c`. Both were exercised in English and French. Intermediate candidates were also checked before and after batching was integrated. No GUI source changed between these candidate revisions.

## Evidence

The campaign retained local captures and JSON manifests outside the repository. The published script regenerates them in the chosen output directory. The captures use anonymized player names and synthetic hand numbers. They are intentionally outside Git.

| Check | Result | Observed evidence |
| --- | --- | --- |
| Research worker and rates | PASS | Real asynchronous worker completed. 17 imported hands, 21 rate rows. Observed zero was rendered as 0.0%. |
| Decision ledger | PASS | 69 rows in the selected rate. Sorting and a real Qt double-click opened the selected hand. |
| Draw matrix | PASS | 410 pairwise rows. Sorting and a real Qt double-click opened the selected hand. |
| Multiway summary | PASS | 18 summary rows. Pairwise rows and hero decision counts are separately presented. |
| Source identity | PASS | The ledger opened database ID 17 and site hand number 990000000017. The matrix opened a different hand, ID 16 and site hand number 990000000016. Each double-click created a new Replayer with matching stored players. Replayer screenshots and manifest record the result. |
| Player filter | PASS | Entering P18 and rerunning reduced 17 hands to 10. |
| Boundary rendering | PASS | Explicitly constructed presentation cases produced 0.0% for observed zero and no numeric rate for UNKNOWN, UNSUPPORTED, BELOW_SAMPLE and NO_DATA. These cases are UI fixtures, not additional imported hands. |
| Empty result | PASS | Empty state rendered and the matrix tab was hidden. |
| EN / FR | PASS | English and compiled French translations were inspected at 1280×720 and 900×600, with the ledger at 1040×420. The Replayer was also inspected in both languages. |

Qt does not expose a page control for this matrix in the tested UI. The narrow view uses horizontal scrolling. The rule-version label is truncated at narrow widths in both the reference and candidate, with the complete value available in the summary tooltip or by scrolling the matrix. Canonical statistic and state identifiers remain in English in the French interface, as on the reference. Windows and Linux native rendering were not visually certified here.

## Reproduction

From the candidate or reference worktree, use the repository `tests/manual/wave9_visual_capture.py` and isolated virtual environment.

```sh
QT_QPA_PLATFORM=offscreen PYTHONPATH=. "$CAMPAIGN/venv/bin/python" \
  tests/manual/wave9_visual_capture.py --language en --out "$CAMPAIGN/visual-qa/candidate-en"
QT_QPA_PLATFORM=offscreen PYTHONPATH=. "$CAMPAIGN/venv/bin/python" \
  tests/manual/wave9_visual_capture.py --language fr --out "$CAMPAIGN/visual-qa/candidate-fr"
```

Set `CAMPAIGN` to the isolated campaign directory. The script imports the repository's 2-7 triple-draw fixture after replacing player names, table name and hand numbers. It uses the actual widgets, worker, SQL reconstruction and Qt mouse events. The output contains captures and a manifest with dimensions, selected hand IDs and boundary values. The script also asserts that the Replayer hand and player identities match the selected source.

The visual capture compares the asynchronous worker result with the independently calculated report before using the worker-rendered view. Boundary states and rates are checked against explicit expected values.
