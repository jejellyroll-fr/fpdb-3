# Hand Review certification comparison

Baseline: `baseline`; candidate: `control`.

Budget scope: `cash_cached_page`, `cash_full_load` (median ≤ 10%, p95 ≤ 20%). Other workloads are reported without that budget.

## Hard gates

- zero_paint_statements: PASS
- no_private_leaks: PASS
- bounded_metadata: PASS
- equivalent_ids_match: PASS
- rendered_rows_match: PASS
- latency_budget: FAIL

## Equivalent workloads

| Workload | Filter | Page size | Median delta % | p95 delta % | IDs | Budget |
| --- | --- | ---: | ---: | ---: | --- | --- |
| cash_cached_page | all | 100 | 4.34 | 7.63 | match | PASS |
| cash_cached_page | all | 100 | 0.33 | 9.74 | match | PASS |
| cash_cached_page | all | 100 | 7.46 | 25.25 | match | FAIL |
| cash_cached_page | all | 1000 | 8.71 | 4.98 | match | PASS |
| cash_cached_page | all | 1000 | 10.46 | 18.33 | match | FAIL |
| cash_cached_page | all | 1000 | 18.95 | 19.55 | match | FAIL |
| cash_cached_page | all | 500 | 11.16 | 22.76 | match | FAIL |
| cash_cached_page | all | 500 | 11.11 | 4.83 | match | FAIL |
| cash_cached_page | all | 500 | 13.34 | 13.64 | match | FAIL |
| cash_full_load | all | 100 | 5.83 | 1.74 | match | PASS |
| cash_full_load | all | 1000 | 7.72 | 4.73 | match | PASS |
| cash_full_load | all | 500 | 3.28 | -5.94 | match | PASS |
| cash_full_load | all | 100 | 0.86 | 2.19 | match | PASS |
| cash_full_load | all | 1000 | -1.22 | 1.56 | match | PASS |
| cash_full_load | all | 500 | 2.16 | -0.21 | match | PASS |
| cash_full_load | combined | 100 | 147.63 | 104.16 | match | FAIL |
| cash_full_load | favorites | 100 | 10.85 | 8.05 | match | FAIL |
| cash_full_load | reviewed | 100 | 14.40 | 7.24 | match | FAIL |
| cash_full_load | tag_all | 100 | 22.11 | 5.77 | match | FAIL |
| cash_full_load | tag_any | 100 | 9.45 | 0.06 | match | PASS |
| cash_full_load | to_review | 100 | 17.39 | 6.13 | match | FAIL |
| cash_population_metadata | all | 100 | -2.73 | 1.36 | match | n/a |
| cash_population_metadata | all | 100 | 13.49 | 30.22 | match | n/a |
| cash_population_metadata | all | 100 | 15.21 | 17.54 | match | n/a |
| cash_population_metadata | all | 1000 | 21.75 | 4.82 | match | n/a |
| cash_population_metadata | all | 1000 | 13.85 | 14.27 | match | n/a |
| cash_population_metadata | all | 1000 | 6.21 | 12.52 | match | n/a |
| cash_population_metadata | all | 500 | 14.52 | 6.43 | match | n/a |
| cash_population_metadata | all | 500 | 15.80 | 38.93 | match | n/a |
| cash_population_metadata | all | 500 | 24.92 | 28.65 | match | n/a |
| cash_population_metadata | combined | 100 | 550.14 | 310.74 | match | n/a |
| cash_population_metadata | combined | 1000 | 464.88 | 539.52 | match | n/a |
| cash_population_metadata | combined | 500 | 597.74 | 608.55 | match | n/a |
| cash_population_metadata | favorites | 100 | 6.00 | 78.97 | match | n/a |
| cash_population_metadata | favorites | 1000 | 35.91 | 46.79 | match | n/a |
| cash_population_metadata | favorites | 500 | 9.63 | 22.72 | match | n/a |
| cash_population_metadata | reviewed | 100 | 63.24 | 0.49 | match | n/a |
| cash_population_metadata | reviewed | 1000 | 156.42 | 198.09 | match | n/a |
| cash_population_metadata | reviewed | 500 | 103.61 | 64.28 | match | n/a |
| cash_population_metadata | tag_all | 100 | 23.86 | 31.90 | match | n/a |
| cash_population_metadata | tag_all | 1000 | 114.70 | 82.12 | match | n/a |
| cash_population_metadata | tag_all | 500 | 68.62 | 120.56 | match | n/a |
| cash_population_metadata | tag_any | 100 | 12.47 | 4.42 | match | n/a |
| cash_population_metadata | tag_any | 1000 | 35.61 | 54.62 | match | n/a |
| cash_population_metadata | tag_any | 500 | 19.96 | 43.97 | match | n/a |
| cash_population_metadata | to_review | 100 | 101.60 | 94.15 | match | n/a |
| cash_population_metadata | to_review | 1000 | 189.50 | 211.52 | match | n/a |
| cash_population_metadata | to_review | 500 | 132.75 | 130.00 | match | n/a |
| edit_favorite | all | 1 | 79.92 | -28.71 | match | n/a |
| tournament_capped_reload | all | 100 | 3.74 | -5.67 | match | n/a |
| tournament_capped_reload | all | 100 | -10.52 | 8.68 | match | n/a |
| tournament_capped_reload | all | 1000 | -20.19 | -15.17 | match | n/a |
| tournament_capped_reload | all | 500 | -12.04 | -13.18 | match | n/a |
| tournament_population_metadata | all | 100 | -4.07 | 16.22 | match | n/a |
| tournament_population_metadata | all | 100 | -2.83 | 0.58 | match | n/a |
| tournament_population_metadata | all | 100 | -9.61 | -18.45 | match | n/a |
| tournament_population_metadata | all | 1000 | 18.81 | -4.63 | match | n/a |
| tournament_population_metadata | all | 1000 | -2.36 | 9.23 | match | n/a |
| tournament_population_metadata | all | 1000 | -3.03 | -3.21 | match | n/a |
| tournament_population_metadata | all | 500 | -8.79 | 3.86 | match | n/a |
| tournament_population_metadata | all | 500 | 8.73 | -0.23 | match | n/a |
| tournament_population_metadata | all | 500 | 6.43 | 3.02 | match | n/a |

## Workloads without an equivalent baseline

Missing cells are genuinely unavailable, not zero.

| Workload | Filter | Page size | Status | Baseline p50/p95 ms | Candidate p50/p95 ms |
| --- | --- | ---: | --- | ---: | ---: |
| column_hidden | all | 100 | candidate_only | — | 52.39 / 60.16 |
| column_legacy | all | 100 | baseline_only | 49.31 / 53.54 | — |
| column_visible | all | 100 | candidate_only | — | 50.21 / 54.85 |
| edit_delete | all | 1 | candidate_only | — | 18.16 / 21.63 |
| edit_note | all | 1 | candidate_only | — | 1.54 / 2.21 |
| edit_rename | all | 1 | candidate_only | — | 1.02 / 1.57 |
| edit_review | all | 1 | candidate_only | — | 1.55 / 1.98 |
| edit_tag | all | 1 | candidate_only | — | 1.61 / 2.53 |
| export_csv_hidden | all | 100 | candidate_only | — | 3.82 / 4.30 |
| export_csv_legacy | all | 100 | baseline_only | 3.07 / 4.78 | — |
| export_csv_visible | all | 100 | candidate_only | — | 2.60 / 4.63 |
| export_tsv_hidden | all | 100 | candidate_only | — | 3.19 / 4.21 |
| export_tsv_legacy | all | 100 | baseline_only | 4.27 / 4.50 | — |
| export_tsv_visible | all | 100 | candidate_only | — | 3.57 / 4.33 |
| tournament_capped_reload | combined | 100 | candidate_only | — | 39.99 / 61.74 |
| tournament_capped_reload | favorites | 100 | candidate_only | — | 171.61 / 215.68 |
| tournament_capped_reload | reviewed | 100 | candidate_only | — | 266.25 / 288.60 |
| tournament_capped_reload | tag_all | 100 | candidate_only | — | 225.86 / 267.08 |
| tournament_capped_reload | tag_any | 100 | candidate_only | — | 265.20 / 282.05 |
| tournament_capped_reload | to_review | 100 | candidate_only | — | 174.51 / 240.36 |
| tournament_population_metadata | combined | 100 | candidate_only | — | 30.10 / 51.48 |
| tournament_population_metadata | combined | 1000 | candidate_only | — | 30.25 / 32.96 |
| tournament_population_metadata | combined | 500 | candidate_only | — | 30.20 / 30.89 |
| tournament_population_metadata | favorites | 100 | candidate_only | — | 21.82 / 32.85 |
| tournament_population_metadata | favorites | 1000 | candidate_only | — | 32.65 / 42.96 |
| tournament_population_metadata | favorites | 500 | candidate_only | — | 24.40 / 29.54 |
| tournament_population_metadata | reviewed | 100 | candidate_only | — | 22.85 / 31.53 |
| tournament_population_metadata | reviewed | 1000 | candidate_only | — | 39.55 / 48.53 |
| tournament_population_metadata | reviewed | 500 | candidate_only | — | 29.60 / 34.25 |
| tournament_population_metadata | tag_all | 100 | candidate_only | — | 24.33 / 27.11 |
| tournament_population_metadata | tag_all | 1000 | candidate_only | — | 32.22 / 34.64 |
| tournament_population_metadata | tag_all | 500 | candidate_only | — | 32.55 / 35.96 |
| tournament_population_metadata | tag_any | 100 | candidate_only | — | 28.65 / 44.67 |
| tournament_population_metadata | tag_any | 1000 | candidate_only | — | 44.23 / 60.10 |
| tournament_population_metadata | tag_any | 500 | candidate_only | — | 38.00 / 41.46 |
| tournament_population_metadata | to_review | 100 | candidate_only | — | 21.73 / 31.10 |
| tournament_population_metadata | to_review | 1000 | candidate_only | — | 40.45 / 46.43 |
| tournament_population_metadata | to_review | 500 | candidate_only | — | 30.60 / 36.66 |
