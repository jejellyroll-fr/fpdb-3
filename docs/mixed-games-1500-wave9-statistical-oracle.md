# Wave 9 statistical oracle

The hand-annotated fixture `tests/fixtures/draw_advantage_wave9_oracle.csv` provides independent expected outcomes. The campaign ledger includes two native fixture decisions as well as the synthetic cases. The native examples do not establish room betting rules. Tests compare counts, exclusions, matrix categories and pairwise cells.

| Metric | Expected numerator / denominator | Observed numerator / denominator | Unknown | Unsupported | Cases |
| --- | ---: | ---: | ---: | ---: | ---: |
| bet_draw_advantage | 1 / 2 | 1 / 2 | 1 | 0 | 3 |
| bet_draw_disadvantage | 2 / 3 | 2 / 3 | 0 | 0 | 3 |
| bet_equal_draw | 1 / 2 | 1 / 2 | 0 | 0 | 2 |
| bet_pat_vs_draw | 1 / 2 | 1 / 2 | 0 | 0 | 2 |
| check_raise_draw_disadvantage | 1 / 3 | 1 / 3 | 1 | 0 | 4 |
| fold_vs_pat | 1 / 3 | 1 / 3 | 2 | 0 | 5 |
| matrix | 0 / 0 | 0 / 0 | 0 | 0 | 10 |
| raise_pat_vs_draw | 1 / 3 | 1 / 3 | 1 | 1 | 5 |

Matrix rows represent one hero decision each. Pairwise cells can exceed the number of decisions. Do not combine their counts with rate denominators.

All 34 ledger rows match their annotations. Run `python -m pytest -q tests/test_wave9_statistical_oracle.py tests/test_wave9_native_draw_oracle.py tests/test_wave9_research_reconciliation.py`. The decision ledger is in `tests/fixtures/draw_advantage_wave9_decision_ledger.csv`. Regenerate it with `PYTHONPATH=. python tests/manual/export_wave9_oracle.py --output /tmp/wave9-ledger.csv`.

Native examples use stable player aliases and a synthetic hand number. The source hash identifies the repository fixture. Export fails if the native exclusion reason differs from its annotation.
