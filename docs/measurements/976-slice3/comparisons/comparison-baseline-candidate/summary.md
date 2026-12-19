# Hand Review certification comparison

Baseline: `baseline`; candidate: `candidate`.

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
| cash_cached_page | all | 100 | -29.09 | -32.32 | match | PASS |
| cash_cached_page | all | 100 | -32.28 | -32.67 | match | PASS |
| cash_cached_page | all | 100 | -27.34 | -29.47 | match | PASS |
| cash_cached_page | all | 1000 | -14.13 | -15.83 | match | PASS |
| cash_cached_page | all | 1000 | -2.73 | 7.39 | match | PASS |
| cash_cached_page | all | 1000 | 5.07 | 8.48 | match | PASS |
| cash_cached_page | all | 500 | -12.47 | -15.76 | match | PASS |
| cash_cached_page | all | 500 | -16.16 | -22.43 | match | PASS |
| cash_cached_page | all | 500 | -14.37 | -26.02 | match | PASS |
| cash_full_load | all | 100 | -15.65 | -17.48 | match | PASS |
| cash_full_load | all | 1000 | -19.44 | -19.21 | match | PASS |
| cash_full_load | all | 500 | -25.90 | -26.18 | match | PASS |
| cash_full_load | all | 100 | -28.26 | -24.65 | match | PASS |
| cash_full_load | all | 1000 | -27.30 | -37.27 | match | PASS |
| cash_full_load | all | 500 | -28.03 | -21.37 | match | PASS |
| cash_full_load | combined | 100 | 109.31 | 73.34 | match | FAIL |
| cash_full_load | favorites | 100 | -22.43 | -19.36 | match | PASS |
| cash_full_load | reviewed | 100 | -11.50 | -20.17 | match | PASS |
| cash_full_load | tag_all | 100 | -9.02 | -17.86 | match | PASS |
| cash_full_load | tag_any | 100 | -13.97 | -22.69 | match | PASS |
| cash_full_load | to_review | 100 | -13.11 | -13.52 | match | PASS |
| cash_population_metadata | all | 100 | -36.93 | -29.75 | match | n/a |
| cash_population_metadata | all | 100 | -27.37 | -38.76 | match | n/a |
| cash_population_metadata | all | 100 | -28.74 | -37.21 | match | n/a |
| cash_population_metadata | all | 1000 | -30.63 | -48.15 | match | n/a |
| cash_population_metadata | all | 1000 | -34.03 | -43.53 | match | n/a |
| cash_population_metadata | all | 1000 | -34.65 | -41.83 | match | n/a |
| cash_population_metadata | all | 500 | -27.77 | -41.05 | match | n/a |
| cash_population_metadata | all | 500 | -34.00 | -42.07 | match | n/a |
| cash_population_metadata | all | 500 | -30.26 | -40.53 | match | n/a |
| cash_population_metadata | combined | 100 | 265.49 | 150.40 | match | n/a |
| cash_population_metadata | combined | 1000 | 263.87 | 264.44 | match | n/a |
| cash_population_metadata | combined | 500 | 298.28 | 293.12 | match | n/a |
| cash_population_metadata | favorites | 100 | -31.83 | -7.62 | match | n/a |
| cash_population_metadata | favorites | 1000 | -16.91 | -24.57 | match | n/a |
| cash_population_metadata | favorites | 500 | -33.48 | -39.44 | match | n/a |
| cash_population_metadata | reviewed | 100 | -2.24 | -42.96 | match | n/a |
| cash_population_metadata | reviewed | 1000 | 55.62 | 56.99 | match | n/a |
| cash_population_metadata | reviewed | 500 | 22.81 | -17.35 | match | n/a |
| cash_population_metadata | tag_all | 100 | -24.62 | -37.33 | match | n/a |
| cash_population_metadata | tag_all | 1000 | 33.89 | 13.27 | match | n/a |
| cash_population_metadata | tag_all | 500 | 8.26 | 26.34 | match | n/a |
| cash_population_metadata | tag_any | 100 | -32.82 | -43.83 | match | n/a |
| cash_population_metadata | tag_any | 1000 | -14.94 | -9.10 | match | n/a |
| cash_population_metadata | tag_any | 500 | -23.91 | -28.72 | match | n/a |
| cash_population_metadata | to_review | 100 | 3.12 | -8.91 | match | n/a |
| cash_population_metadata | to_review | 1000 | 53.68 | 50.69 | match | n/a |
| cash_population_metadata | to_review | 500 | 30.10 | 8.82 | match | n/a |
| edit_favorite | all | 1 | 8.35 | -44.61 | match | n/a |
| tournament_capped_reload | all | 100 | 9.03 | 26.49 | match | n/a |
| tournament_capped_reload | all | 100 | -2.21 | 27.56 | match | n/a |
| tournament_capped_reload | all | 1000 | -20.60 | -22.62 | match | n/a |
| tournament_capped_reload | all | 500 | -28.98 | -25.31 | match | n/a |
| tournament_population_metadata | all | 100 | -19.15 | 8.55 | match | n/a |
| tournament_population_metadata | all | 100 | -12.57 | -20.95 | match | n/a |
| tournament_population_metadata | all | 100 | -20.40 | -40.31 | match | n/a |
| tournament_population_metadata | all | 1000 | -4.26 | -29.60 | match | n/a |
| tournament_population_metadata | all | 1000 | -8.66 | -23.06 | match | n/a |
| tournament_population_metadata | all | 1000 | -12.09 | -20.63 | match | n/a |
| tournament_population_metadata | all | 500 | -14.76 | -25.95 | match | n/a |
| tournament_population_metadata | all | 500 | -0.85 | -20.13 | match | n/a |
| tournament_population_metadata | all | 500 | -6.60 | -23.49 | match | n/a |

## Workloads without an equivalent baseline

Missing cells are genuinely unavailable, not zero.

| Workload | Filter | Page size | Status | Baseline p50/p95 ms | Candidate p50/p95 ms |
| --- | --- | ---: | --- | ---: | ---: |
| column_hidden | all | 100 | candidate_only | — | 38.43 / 39.10 |
| column_legacy | all | 100 | baseline_only | 49.31 / 53.54 | — |
| column_visible | all | 100 | candidate_only | — | 38.01 / 39.09 |
| edit_delete | all | 1 | candidate_only | — | 15.95 / 18.28 |
| edit_note | all | 1 | candidate_only | — | 0.92 / 1.38 |
| edit_rename | all | 1 | candidate_only | — | 0.55 / 1.25 |
| edit_review | all | 1 | candidate_only | — | 0.91 / 1.48 |
| edit_tag | all | 1 | candidate_only | — | 0.90 / 1.56 |
| export_csv_hidden | all | 100 | candidate_only | — | 2.12 / 2.32 |
| export_csv_legacy | all | 100 | baseline_only | 3.07 / 4.78 | — |
| export_csv_visible | all | 100 | candidate_only | — | 2.21 / 2.43 |
| export_tsv_hidden | all | 100 | candidate_only | — | 2.15 / 2.22 |
| export_tsv_legacy | all | 100 | baseline_only | 4.27 / 4.50 | — |
| export_tsv_visible | all | 100 | candidate_only | — | 2.23 / 2.30 |
| tournament_capped_reload | combined | 100 | candidate_only | — | 30.77 / 47.68 |
| tournament_capped_reload | favorites | 100 | candidate_only | — | 170.27 / 204.24 |
| tournament_capped_reload | reviewed | 100 | candidate_only | — | 171.64 / 205.86 |
| tournament_capped_reload | tag_all | 100 | candidate_only | — | 180.99 / 234.71 |
| tournament_capped_reload | tag_any | 100 | candidate_only | — | 172.77 / 222.78 |
| tournament_capped_reload | to_review | 100 | candidate_only | — | 171.57 / 212.62 |
| tournament_population_metadata | combined | 100 | candidate_only | — | 31.24 / 48.87 |
| tournament_population_metadata | combined | 1000 | candidate_only | — | 30.50 / 34.25 |
| tournament_population_metadata | combined | 500 | candidate_only | — | 31.36 / 32.08 |
| tournament_population_metadata | favorites | 100 | candidate_only | — | 18.72 / 20.86 |
| tournament_population_metadata | favorites | 1000 | candidate_only | — | 26.87 / 27.73 |
| tournament_population_metadata | favorites | 500 | candidate_only | — | 22.36 / 24.03 |
| tournament_population_metadata | reviewed | 100 | candidate_only | — | 18.55 / 19.84 |
| tournament_population_metadata | reviewed | 1000 | candidate_only | — | 32.94 / 38.06 |
| tournament_population_metadata | reviewed | 500 | candidate_only | — | 25.87 / 26.58 |
| tournament_population_metadata | tag_all | 100 | candidate_only | — | 24.49 / 27.57 |
| tournament_population_metadata | tag_all | 1000 | candidate_only | — | 33.73 / 36.63 |
| tournament_population_metadata | tag_all | 500 | candidate_only | — | 33.61 / 43.68 |
| tournament_population_metadata | tag_any | 100 | candidate_only | — | 27.01 / 28.45 |
| tournament_population_metadata | tag_any | 1000 | candidate_only | — | 44.13 / 53.62 |
| tournament_population_metadata | tag_any | 500 | candidate_only | — | 38.47 / 40.74 |
| tournament_population_metadata | to_review | 100 | candidate_only | — | 18.31 / 19.73 |
| tournament_population_metadata | to_review | 1000 | candidate_only | — | 35.60 / 37.70 |
| tournament_population_metadata | to_review | 500 | candidate_only | — | 26.17 / 28.09 |
