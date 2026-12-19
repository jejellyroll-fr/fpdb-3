# Hand Review certification comparison

Baseline: `parent`; candidate: `candidate`.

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
| cash_full_load | all | 100 | -23.85 | -24.64 | match | PASS |
| cash_full_load | all | 1000 | -21.00 | -24.86 | match | PASS |
| cash_full_load | all | 500 | -29.91 | -30.81 | match | PASS |
| cash_full_load | all | 100 | -35.13 | -19.95 | match | PASS |
| cash_full_load | all | 1000 | -24.12 | -35.45 | match | PASS |
| cash_full_load | all | 500 | -27.86 | -26.32 | match | PASS |
| cash_full_load | combined | 100 | 87.49 | 68.17 | match | FAIL |
| cash_full_load | favorites | 100 | -35.02 | -34.84 | match | PASS |
| cash_full_load | reviewed | 100 | -20.20 | -28.99 | match | PASS |
| cash_full_load | tag_all | 100 | -16.60 | -14.25 | match | PASS |
| cash_full_load | tag_any | 100 | -25.41 | -30.12 | match | PASS |
| cash_full_load | to_review | 100 | -25.47 | -30.82 | match | PASS |
| cash_population_metadata | all | 100 | -28.48 | -21.02 | match | n/a |
| cash_population_metadata | all | 100 | -22.75 | -27.24 | match | n/a |
| cash_population_metadata | all | 100 | -22.71 | -30.53 | match | n/a |
| cash_population_metadata | all | 1000 | -25.58 | -34.10 | match | n/a |
| cash_population_metadata | all | 1000 | -22.42 | -28.99 | match | n/a |
| cash_population_metadata | all | 1000 | -27.23 | -34.02 | match | n/a |
| cash_population_metadata | all | 500 | -27.94 | -38.15 | match | n/a |
| cash_population_metadata | all | 500 | -21.62 | -30.82 | match | n/a |
| cash_population_metadata | all | 500 | -24.62 | -30.32 | match | n/a |
| cash_population_metadata | combined | 100 | 357.96 | 181.35 | match | n/a |
| cash_population_metadata | combined | 1000 | 349.32 | 399.44 | match | n/a |
| cash_population_metadata | combined | 500 | 346.37 | 395.88 | match | n/a |
| cash_population_metadata | favorites | 100 | -20.17 | 11.06 | match | n/a |
| cash_population_metadata | favorites | 1000 | -5.57 | -19.32 | match | n/a |
| cash_population_metadata | favorites | 500 | -10.42 | -18.97 | match | n/a |
| cash_population_metadata | reviewed | 100 | 37.55 | 29.18 | match | n/a |
| cash_population_metadata | reviewed | 1000 | 114.99 | 135.25 | match | n/a |
| cash_population_metadata | reviewed | 500 | 61.62 | 33.59 | match | n/a |
| cash_population_metadata | tag_all | 100 | -17.34 | -27.60 | match | n/a |
| cash_population_metadata | tag_all | 1000 | 80.14 | 102.57 | match | n/a |
| cash_population_metadata | tag_all | 500 | 30.41 | 46.92 | match | n/a |
| cash_population_metadata | tag_any | 100 | -23.47 | -32.06 | match | n/a |
| cash_population_metadata | tag_any | 1000 | -9.91 | -0.86 | match | n/a |
| cash_population_metadata | tag_any | 500 | -16.71 | -24.17 | match | n/a |
| cash_population_metadata | to_review | 100 | 40.29 | 18.96 | match | n/a |
| cash_population_metadata | to_review | 1000 | 102.61 | 90.05 | match | n/a |
| cash_population_metadata | to_review | 500 | 64.90 | 42.59 | match | n/a |
| tournament_capped_reload | all | 100 | 10.04 | 33.13 | match | n/a |
| tournament_capped_reload | all | 100 | -7.87 | 18.97 | match | n/a |
| tournament_capped_reload | all | 1000 | -8.03 | -11.20 | match | n/a |
| tournament_capped_reload | all | 500 | -8.99 | -5.52 | match | n/a |
| tournament_population_metadata | all | 100 | -11.08 | 23.44 | match | n/a |
| tournament_population_metadata | all | 100 | -14.19 | -31.52 | match | n/a |
| tournament_population_metadata | all | 100 | -9.28 | -26.66 | match | n/a |
| tournament_population_metadata | all | 1000 | 11.21 | -1.62 | match | n/a |
| tournament_population_metadata | all | 1000 | -5.59 | -15.88 | match | n/a |
| tournament_population_metadata | all | 1000 | -3.00 | -12.15 | match | n/a |
| tournament_population_metadata | all | 500 | -17.02 | -26.08 | match | n/a |
| tournament_population_metadata | all | 500 | 2.22 | -16.79 | match | n/a |
| tournament_population_metadata | all | 500 | 6.61 | -8.79 | match | n/a |

## Workloads without an equivalent baseline

Missing cells are genuinely unavailable, not zero.

| Workload | Filter | Page size | Status | Baseline p50/p95 ms | Candidate p50/p95 ms |
| --- | --- | ---: | --- | ---: | ---: |
| cash_cached_page | all | 100 | candidate_only | — | 35.27 / 39.75 |
| cash_cached_page | all | 100 | candidate_only | — | 35.35 / 38.26 |
| cash_cached_page | all | 100 | candidate_only | — | 36.18 / 38.28 |
| cash_cached_page | all | 1000 | candidate_only | — | 269.99 / 304.94 |
| cash_cached_page | all | 1000 | candidate_only | — | 289.13 / 357.99 |
| cash_cached_page | all | 1000 | candidate_only | — | 307.60 / 378.44 |
| cash_cached_page | all | 500 | candidate_only | — | 144.85 / 158.60 |
| cash_cached_page | all | 500 | candidate_only | — | 139.67 / 154.40 |
| cash_cached_page | all | 500 | candidate_only | — | 138.24 / 144.91 |
| column_hidden | all | 100 | candidate_only | — | 38.43 / 39.10 |
| column_visible | all | 100 | candidate_only | — | 38.01 / 39.09 |
| edit_delete | all | 1 | candidate_only | — | 15.95 / 18.28 |
| edit_favorite | all | 1 | candidate_only | — | 0.83 / 1.73 |
| edit_note | all | 1 | candidate_only | — | 0.92 / 1.38 |
| edit_rename | all | 1 | candidate_only | — | 0.55 / 1.25 |
| edit_review | all | 1 | candidate_only | — | 0.91 / 1.48 |
| edit_tag | all | 1 | candidate_only | — | 0.90 / 1.56 |
| export_csv_hidden | all | 100 | candidate_only | — | 2.12 / 2.32 |
| export_csv_visible | all | 100 | candidate_only | — | 2.21 / 2.43 |
| export_tsv_hidden | all | 100 | candidate_only | — | 2.15 / 2.22 |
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
