# Hand Review certification comparison

Baseline: `baseline`; candidate: `control`.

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
| cash_cached_page | all | 100 | -12.07 | -12.96 | match | PASS |
| cash_cached_page | all | 100 | -8.40 | -19.29 | match | PASS |
| cash_cached_page | all | 100 | -10.64 | -18.87 | match | PASS |
| cash_cached_page | all | 1000 | 7.11 | -1.01 | match | PASS |
| cash_cached_page | all | 1000 | 7.56 | 5.81 | match | PASS |
| cash_cached_page | all | 1000 | -5.45 | -4.37 | match | PASS |
| cash_cached_page | all | 500 | 9.23 | 0.06 | match | PASS |
| cash_cached_page | all | 500 | 6.23 | 13.63 | match | PASS |
| cash_cached_page | all | 500 | 3.91 | -19.00 | match | PASS |
| cash_full_load | all | 100 | 5.19 | 5.56 | match | PASS |
| cash_full_load | all | 1000 | 20.21 | 59.35 | match | FAIL |
| cash_full_load | all | 500 | -2.09 | 9.82 | match | PASS |
| cash_full_load | all | 100 | 0.07 | 1.33 | match | PASS |
| cash_full_load | all | 1000 | 13.45 | 13.16 | match | FAIL |
| cash_full_load | all | 500 | -8.51 | -2.68 | match | PASS |
| cash_full_load | combined | 100 | 206.12 | 156.65 | match | FAIL |
| cash_full_load | favorites | 100 | 10.10 | 1.29 | match | FAIL |
| cash_full_load | reviewed | 100 | 28.66 | 25.26 | match | FAIL |
| cash_full_load | tag_all | 100 | 16.72 | 15.00 | match | FAIL |
| cash_full_load | tag_any | 100 | 4.81 | -5.25 | match | PASS |
| cash_full_load | to_review | 100 | 29.87 | 6.52 | match | FAIL |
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
| edit_favorite | all | 1 | 52.35 | -53.54 | match | n/a |
| tournament_capped_reload | all | 100 | 9.27 | -29.80 | match | n/a |
| tournament_capped_reload | all | 100 | 17.49 | 11.88 | match | n/a |
| tournament_capped_reload | all | 1000 | -0.10 | -10.95 | match | n/a |
| tournament_capped_reload | all | 500 | 1.98 | 8.86 | match | n/a |
| tournament_population_metadata | all | 100 | -6.21 | 58.95 | match | n/a |
| tournament_population_metadata | all | 100 | -0.52 | 1.80 | match | n/a |
| tournament_population_metadata | all | 100 | -1.33 | -6.09 | match | n/a |
| tournament_population_metadata | all | 1000 | 10.90 | 11.40 | match | n/a |
| tournament_population_metadata | all | 1000 | 16.65 | 16.02 | match | n/a |
| tournament_population_metadata | all | 1000 | 11.90 | 14.94 | match | n/a |
| tournament_population_metadata | all | 500 | 6.31 | -0.03 | match | n/a |
| tournament_population_metadata | all | 500 | 0.01 | 0.35 | match | n/a |
| tournament_population_metadata | all | 500 | -8.75 | -21.44 | match | n/a |

## Workloads without an equivalent baseline

Missing cells are genuinely unavailable, not zero.

| Workload | Filter | Page size | Status | Baseline p50/p95 ms | Candidate p50/p95 ms |
| --- | --- | ---: | --- | ---: | ---: |
| column_hidden | all | 100 | candidate_only | — | 59.82 / 67.09 |
| column_legacy | all | 100 | baseline_only | 90.74 / 118.51 | — |
| column_visible | all | 100 | candidate_only | — | 57.11 / 63.49 |
| edit_delete | all | 1 | candidate_only | — | 1.16 / 3.03 |
| edit_note | all | 1 | candidate_only | — | 1.75 / 2.10 |
| edit_rename | all | 1 | candidate_only | — | 1.13 / 2.78 |
| edit_review | all | 1 | candidate_only | — | 1.74 / 2.89 |
| edit_tag | all | 1 | candidate_only | — | 1.81 / 2.71 |
| export_csv_hidden | all | 100 | candidate_only | — | 3.84 / 4.27 |
| export_csv_legacy | all | 100 | baseline_only | 4.51 / 19.18 | — |
| export_csv_visible | all | 100 | candidate_only | — | 3.46 / 4.30 |
| export_tsv_hidden | all | 100 | candidate_only | — | 3.85 / 4.23 |
| export_tsv_legacy | all | 100 | baseline_only | 4.49 / 5.58 | — |
| export_tsv_visible | all | 100 | candidate_only | — | 3.23 / 4.14 |
| tournament_capped_reload | combined | 100 | candidate_only | — | 28.75 / 44.29 |
| tournament_capped_reload | favorites | 100 | candidate_only | — | 161.15 / 195.40 |
| tournament_capped_reload | reviewed | 100 | candidate_only | — | 159.81 / 195.39 |
| tournament_capped_reload | tag_all | 100 | candidate_only | — | 169.99 / 214.76 |
| tournament_capped_reload | tag_any | 100 | candidate_only | — | 161.46 / 193.34 |
| tournament_capped_reload | to_review | 100 | candidate_only | — | 158.32 / 198.12 |
| tournament_population_metadata | combined | 100 | candidate_only | — | 27.37 / 44.79 |
| tournament_population_metadata | combined | 1000 | candidate_only | — | 29.31 / 41.84 |
| tournament_population_metadata | combined | 500 | candidate_only | — | 28.84 / 30.49 |
| tournament_population_metadata | favorites | 100 | candidate_only | — | 17.22 / 19.13 |
| tournament_population_metadata | favorites | 1000 | candidate_only | — | 23.89 / 24.55 |
| tournament_population_metadata | favorites | 500 | candidate_only | — | 20.61 / 22.36 |
| tournament_population_metadata | reviewed | 100 | candidate_only | — | 16.44 / 17.89 |
| tournament_population_metadata | reviewed | 1000 | candidate_only | — | 32.27 / 37.90 |
| tournament_population_metadata | reviewed | 500 | candidate_only | — | 23.13 / 23.81 |
| tournament_population_metadata | tag_all | 100 | candidate_only | — | 22.67 / 24.40 |
| tournament_population_metadata | tag_all | 1000 | candidate_only | — | 31.18 / 33.61 |
| tournament_population_metadata | tag_all | 500 | candidate_only | — | 31.01 / 34.50 |
| tournament_population_metadata | tag_any | 100 | candidate_only | — | 26.55 / 28.12 |
| tournament_population_metadata | tag_any | 1000 | candidate_only | — | 40.46 / 44.67 |
| tournament_population_metadata | tag_any | 500 | candidate_only | — | 36.51 / 39.43 |
| tournament_population_metadata | to_review | 100 | candidate_only | — | 16.97 / 18.64 |
| tournament_population_metadata | to_review | 1000 | candidate_only | — | 31.65 / 35.13 |
| tournament_population_metadata | to_review | 500 | candidate_only | — | 23.96 / 27.12 |
