# Hand Review certification comparison

Baseline: `control`; candidate: `control_repeat`.

Budget scope: `cash_cached_page`, `cash_full_load` (median ≤ 10%, p95 ≤ 20%). Other workloads are reported without that budget.

## Hard gates

- zero_paint_statements: PASS
- no_private_leaks: PASS
- bounded_metadata: PASS
- equivalent_ids_match: PASS
- latency_budget: FAIL

## Equivalent workloads

| Workload | Filter | Page size | Median delta % | p95 delta % | IDs | Budget |
| --- | --- | ---: | ---: | ---: | --- | --- |
| cash_full_load | all | 100 | 6.42 | 14.04 | match | PASS |
| cash_full_load | all | 1000 | -9.52 | -27.26 | match | PASS |
| cash_full_load | all | 500 | 2.24 | -0.62 | match | PASS |
| cash_full_load | all | 100 | 5.49 | 8.66 | match | PASS |
| cash_full_load | all | 1000 | -1.61 | -5.24 | match | PASS |
| cash_full_load | all | 500 | 6.36 | 4.83 | match | PASS |
| cash_full_load | combined | 100 | 2.34 | 2.63 | match | PASS |
| cash_full_load | favorites | 100 | 7.10 | 17.62 | match | PASS |
| cash_full_load | reviewed | 100 | 11.36 | 15.35 | match | FAIL |
| cash_full_load | tag_all | 100 | 9.31 | 15.73 | match | PASS |
| cash_full_load | tag_any | 100 | 8.77 | 12.21 | match | PASS |
| cash_full_load | to_review | 100 | 13.30 | 25.02 | match | FAIL |
| cash_population_metadata | all | 100 | 77.50 | 66.96 | match | n/a |
| cash_population_metadata | all | 100 | 71.02 | 59.19 | match | n/a |
| cash_population_metadata | all | 100 | 60.68 | 64.72 | match | n/a |
| cash_population_metadata | all | 1000 | 17.09 | 29.39 | match | n/a |
| cash_population_metadata | all | 1000 | 9.81 | 19.07 | match | n/a |
| cash_population_metadata | all | 1000 | 33.68 | 37.35 | match | n/a |
| cash_population_metadata | all | 500 | 47.03 | 71.88 | match | n/a |
| cash_population_metadata | all | 500 | 1.60 | -18.23 | match | n/a |
| cash_population_metadata | all | 500 | 18.51 | 26.98 | match | n/a |
| cash_population_metadata | combined | 100 | -4.32 | 8.75 | match | n/a |
| cash_population_metadata | combined | 1000 | -3.66 | -11.85 | match | n/a |
| cash_population_metadata | combined | 500 | -17.15 | -14.27 | match | n/a |
| cash_population_metadata | favorites | 100 | 7.36 | 15.33 | match | n/a |
| cash_population_metadata | favorites | 1000 | 8.37 | 12.08 | match | n/a |
| cash_population_metadata | favorites | 500 | 9.64 | 41.20 | match | n/a |
| cash_population_metadata | reviewed | 100 | 39.13 | 189.17 | match | n/a |
| cash_population_metadata | reviewed | 1000 | 0.67 | 27.72 | match | n/a |
| cash_population_metadata | reviewed | 500 | 4.55 | 28.69 | match | n/a |
| cash_population_metadata | tag_all | 100 | -3.86 | -17.95 | match | n/a |
| cash_population_metadata | tag_all | 1000 | -3.75 | 15.67 | match | n/a |
| cash_population_metadata | tag_all | 500 | -0.08 | 2.42 | match | n/a |
| cash_population_metadata | tag_any | 100 | 3.81 | 1.24 | match | n/a |
| cash_population_metadata | tag_any | 1000 | -1.51 | -3.79 | match | n/a |
| cash_population_metadata | tag_any | 500 | -1.20 | -15.91 | match | n/a |
| cash_population_metadata | to_review | 100 | -0.32 | 11.43 | match | n/a |
| cash_population_metadata | to_review | 1000 | 12.27 | 6.16 | match | n/a |
| cash_population_metadata | to_review | 500 | 2.33 | 12.42 | match | n/a |
| tournament_capped_reload | all | 100 | 2.68 | 13.54 | match | n/a |
| tournament_capped_reload | all | 100 | 0.17 | 18.85 | match | n/a |
| tournament_capped_reload | all | 1000 | 11.74 | 20.51 | match | n/a |
| tournament_capped_reload | all | 500 | 11.86 | 9.45 | match | n/a |
| tournament_capped_reload | combined | 100 | 4.35 | 5.63 | match | n/a |
| tournament_capped_reload | favorites | 100 | 5.43 | 5.38 | match | n/a |
| tournament_capped_reload | reviewed | 100 | 5.37 | -3.12 | match | n/a |
| tournament_capped_reload | tag_all | 100 | 2.66 | -2.30 | match | n/a |
| tournament_capped_reload | tag_any | 100 | 6.00 | 11.35 | match | n/a |
| tournament_capped_reload | to_review | 100 | -0.10 | 1.11 | match | n/a |
| tournament_population_metadata | all | 100 | 6.78 | 2.37 | match | n/a |
| tournament_population_metadata | all | 100 | 1.15 | -0.78 | match | n/a |
| tournament_population_metadata | all | 100 | 0.63 | 13.58 | match | n/a |
| tournament_population_metadata | all | 1000 | -0.94 | 1.15 | match | n/a |
| tournament_population_metadata | all | 1000 | 6.65 | 27.21 | match | n/a |
| tournament_population_metadata | all | 1000 | 6.70 | 3.89 | match | n/a |
| tournament_population_metadata | all | 500 | 4.91 | 17.97 | match | n/a |
| tournament_population_metadata | all | 500 | 4.07 | 1.21 | match | n/a |
| tournament_population_metadata | all | 500 | 4.39 | 4.18 | match | n/a |
| tournament_population_metadata | combined | 100 | 12.31 | 22.06 | match | n/a |
| tournament_population_metadata | combined | 1000 | -0.52 | -22.29 | match | n/a |
| tournament_population_metadata | combined | 500 | 2.14 | 4.60 | match | n/a |
| tournament_population_metadata | favorites | 100 | 3.91 | 7.23 | match | n/a |
| tournament_population_metadata | favorites | 1000 | 11.50 | 30.38 | match | n/a |
| tournament_population_metadata | favorites | 500 | 2.16 | 1.11 | match | n/a |
| tournament_population_metadata | reviewed | 100 | 3.88 | 22.30 | match | n/a |
| tournament_population_metadata | reviewed | 1000 | 4.17 | 2.89 | match | n/a |
| tournament_population_metadata | reviewed | 500 | 7.19 | 23.15 | match | n/a |
| tournament_population_metadata | tag_all | 100 | 5.13 | 37.98 | match | n/a |
| tournament_population_metadata | tag_all | 1000 | 4.50 | 5.82 | match | n/a |
| tournament_population_metadata | tag_all | 500 | 6.27 | 35.46 | match | n/a |
| tournament_population_metadata | tag_any | 100 | 1.19 | 5.03 | match | n/a |
| tournament_population_metadata | tag_any | 1000 | 6.47 | 24.55 | match | n/a |
| tournament_population_metadata | tag_any | 500 | 4.87 | 18.62 | match | n/a |
| tournament_population_metadata | to_review | 100 | 3.75 | 0.76 | match | n/a |
| tournament_population_metadata | to_review | 1000 | 7.12 | 7.95 | match | n/a |
| tournament_population_metadata | to_review | 500 | 2.77 | -2.95 | match | n/a |

## Workloads without an equivalent baseline

Missing cells are genuinely unavailable, not zero.

| Workload | Filter | Page size | Status | Baseline p50/p95 ms | Candidate p50/p95 ms |
| --- | --- | ---: | --- | ---: | ---: |
| cash_cached_page | all | 100 | baseline_only | 59.26 / 77.72 | — |
| cash_cached_page | all | 100 | baseline_only | 60.38 / 67.66 | — |
| cash_cached_page | all | 100 | baseline_only | 58.85 / 66.40 | — |
| cash_cached_page | all | 1000 | baseline_only | 447.90 / 569.30 | — |
| cash_cached_page | all | 1000 | baseline_only | 467.45 / 612.06 | — |
| cash_cached_page | all | 1000 | baseline_only | 429.37 / 499.27 | — |
| cash_cached_page | all | 500 | baseline_only | 243.83 / 264.25 | — |
| cash_cached_page | all | 500 | baseline_only | 263.77 / 362.63 | — |
| cash_cached_page | all | 500 | baseline_only | 246.83 / 282.58 | — |
| column_hidden | all | 100 | baseline_only | 59.82 / 67.09 | — |
| column_visible | all | 100 | baseline_only | 57.11 / 63.49 | — |
| edit_delete | all | 1 | baseline_only | 1.16 / 3.03 | — |
| edit_favorite | all | 1 | baseline_only | 1.58 / 2.22 | — |
| edit_note | all | 1 | baseline_only | 1.75 / 2.10 | — |
| edit_rename | all | 1 | baseline_only | 1.13 / 2.78 | — |
| edit_review | all | 1 | baseline_only | 1.74 / 2.89 | — |
| edit_tag | all | 1 | baseline_only | 1.81 / 2.71 | — |
| export_csv_hidden | all | 100 | baseline_only | 3.84 / 4.27 | — |
| export_csv_visible | all | 100 | baseline_only | 3.46 / 4.30 | — |
| export_tsv_hidden | all | 100 | baseline_only | 3.85 / 4.23 | — |
| export_tsv_visible | all | 100 | baseline_only | 3.23 / 4.14 | — |
