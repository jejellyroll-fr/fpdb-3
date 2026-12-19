# Hand Review certification comparison

Baseline: `control`; candidate: `candidate`.

Budget scope: `cash_cached_page`, `cash_full_load` (median ≤ 10%, p95 ≤ 20%). Other workloads are reported without that budget.

## Hard gates

- zero_paint_statements: PASS
- no_private_leaks: PASS
- bounded_metadata: PASS
- equivalent_ids_match: PASS
- latency_budget: PASS

## Equivalent workloads

| Workload | Filter | Page size | Median delta % | p95 delta % | IDs | Budget |
| --- | --- | ---: | ---: | ---: | --- | --- |
| cash_cached_page | all | 100 | 0.45 | -11.51 | match | PASS |
| cash_cached_page | all | 100 | -2.63 | -0.05 | match | PASS |
| cash_cached_page | all | 100 | 0.19 | 13.93 | match | PASS |
| cash_cached_page | all | 1000 | 2.78 | -4.98 | match | PASS |
| cash_cached_page | all | 1000 | -0.41 | 0.96 | match | PASS |
| cash_cached_page | all | 1000 | 6.80 | 13.71 | match | PASS |
| cash_cached_page | all | 500 | -7.39 | -0.94 | match | PASS |
| cash_cached_page | all | 500 | -2.62 | -12.49 | match | PASS |
| cash_cached_page | all | 500 | -7.19 | -7.06 | match | PASS |
| cash_full_load | all | 100 | -3.90 | -2.73 | match | PASS |
| cash_full_load | all | 1000 | -18.89 | -39.95 | match | PASS |
| cash_full_load | all | 500 | -9.94 | -11.81 | match | PASS |
| cash_full_load | all | 100 | -5.25 | 1.88 | match | PASS |
| cash_full_load | all | 1000 | -13.99 | -19.51 | match | PASS |
| cash_full_load | all | 500 | -6.71 | -8.67 | match | PASS |
| cash_full_load | combined | 100 | -10.82 | -9.65 | match | PASS |
| cash_full_load | favorites | 100 | -3.91 | -7.82 | match | PASS |
| cash_full_load | reviewed | 100 | 4.37 | 8.13 | match | PASS |
| cash_full_load | tag_all | 100 | -4.02 | -3.73 | match | PASS |
| cash_full_load | tag_any | 100 | 1.76 | 5.58 | match | PASS |
| cash_full_load | to_review | 100 | -4.62 | -2.02 | match | PASS |
| cash_population_metadata | all | 100 | -24.23 | -20.45 | match | n/a |
| cash_population_metadata | all | 100 | 1.79 | -10.32 | match | n/a |
| cash_population_metadata | all | 100 | -5.08 | 2.90 | match | n/a |
| cash_population_metadata | all | 1000 | -32.05 | -23.28 | match | n/a |
| cash_population_metadata | all | 1000 | -18.59 | -22.39 | match | n/a |
| cash_population_metadata | all | 1000 | -20.47 | -22.72 | match | n/a |
| cash_population_metadata | all | 500 | -21.39 | -20.93 | match | n/a |
| cash_population_metadata | all | 500 | -33.13 | -44.40 | match | n/a |
| cash_population_metadata | all | 500 | -28.66 | -29.14 | match | n/a |
| cash_population_metadata | combined | 100 | -28.07 | -16.68 | match | n/a |
| cash_population_metadata | combined | 1000 | 8.27 | -6.48 | match | n/a |
| cash_population_metadata | combined | 500 | -15.58 | -14.27 | match | n/a |
| cash_population_metadata | favorites | 100 | -23.76 | -26.53 | match | n/a |
| cash_population_metadata | favorites | 1000 | -20.78 | -22.29 | match | n/a |
| cash_population_metadata | favorites | 500 | -26.31 | -32.00 | match | n/a |
| cash_population_metadata | reviewed | 100 | -21.19 | -10.40 | match | n/a |
| cash_population_metadata | reviewed | 1000 | -24.45 | -31.91 | match | n/a |
| cash_population_metadata | reviewed | 500 | -20.65 | -26.55 | match | n/a |
| cash_population_metadata | tag_all | 100 | -12.63 | -1.91 | match | n/a |
| cash_population_metadata | tag_all | 1000 | -15.67 | -15.81 | match | n/a |
| cash_population_metadata | tag_all | 500 | -0.47 | -12.51 | match | n/a |
| cash_population_metadata | tag_any | 100 | -17.89 | -17.13 | match | n/a |
| cash_population_metadata | tag_any | 1000 | -14.67 | -13.88 | match | n/a |
| cash_population_metadata | tag_any | 500 | -16.82 | -16.04 | match | n/a |
| cash_population_metadata | to_review | 100 | -29.46 | -24.37 | match | n/a |
| cash_population_metadata | to_review | 1000 | -29.50 | -22.86 | match | n/a |
| cash_population_metadata | to_review | 500 | -20.88 | -25.85 | match | n/a |
| column_hidden | all | 100 | 4.71 | 71.91 | match | n/a |
| column_visible | all | 100 | -0.49 | 5.36 | match | n/a |
| edit_delete | all | 1 | -3.53 | 7.95 | match | n/a |
| edit_favorite | all | 1 | 71.25 | 1571.86 | match | n/a |
| edit_note | all | 1 | 84.51 | 243.36 | match | n/a |
| edit_rename | all | 1 | 7.27 | -27.11 | match | n/a |
| edit_review | all | 1 | 78.68 | 223.07 | match | n/a |
| edit_tag | all | 1 | 3.53 | -5.77 | match | n/a |
| export_csv_hidden | all | 100 | -19.27 | 20.61 | match | n/a |
| export_csv_visible | all | 100 | 12.33 | 18.32 | match | n/a |
| export_tsv_hidden | all | 100 | 2.37 | 9.48 | match | n/a |
| export_tsv_visible | all | 100 | 18.48 | 18.63 | match | n/a |
| tournament_capped_reload | all | 100 | 9.45 | 9.78 | match | n/a |
| tournament_capped_reload | all | 100 | -2.30 | -6.08 | match | n/a |
| tournament_capped_reload | all | 1000 | 17.09 | 15.10 | match | n/a |
| tournament_capped_reload | all | 500 | 13.57 | 10.94 | match | n/a |
| tournament_capped_reload | combined | 100 | 12.23 | 8.09 | match | n/a |
| tournament_capped_reload | favorites | 100 | -8.78 | -5.36 | match | n/a |
| tournament_capped_reload | reviewed | 100 | -1.07 | -2.56 | match | n/a |
| tournament_capped_reload | tag_all | 100 | 0.77 | -0.54 | match | n/a |
| tournament_capped_reload | tag_any | 100 | -1.39 | -0.21 | match | n/a |
| tournament_capped_reload | to_review | 100 | -1.80 | -2.04 | match | n/a |
| tournament_population_metadata | all | 100 | -7.57 | 6.00 | match | n/a |
| tournament_population_metadata | all | 100 | -6.85 | -9.39 | match | n/a |
| tournament_population_metadata | all | 100 | -9.01 | -10.20 | match | n/a |
| tournament_population_metadata | all | 1000 | -9.28 | -5.48 | match | n/a |
| tournament_population_metadata | all | 1000 | -7.83 | 11.28 | match | n/a |
| tournament_population_metadata | all | 1000 | -6.39 | -8.67 | match | n/a |
| tournament_population_metadata | all | 500 | -10.31 | -19.17 | match | n/a |
| tournament_population_metadata | all | 500 | -7.29 | -10.97 | match | n/a |
| tournament_population_metadata | all | 500 | -8.50 | -10.72 | match | n/a |
| tournament_population_metadata | combined | 100 | -2.06 | 6.32 | match | n/a |
| tournament_population_metadata | combined | 1000 | -9.67 | -32.86 | match | n/a |
| tournament_population_metadata | combined | 500 | -6.89 | -8.60 | match | n/a |
| tournament_population_metadata | favorites | 100 | -6.75 | -2.75 | match | n/a |
| tournament_population_metadata | favorites | 1000 | -1.62 | -1.87 | match | n/a |
| tournament_population_metadata | favorites | 500 | -6.12 | -7.39 | match | n/a |
| tournament_population_metadata | reviewed | 100 | -5.03 | -2.50 | match | n/a |
| tournament_population_metadata | reviewed | 1000 | -6.61 | -7.69 | match | n/a |
| tournament_population_metadata | reviewed | 500 | -5.24 | -5.07 | match | n/a |
| tournament_population_metadata | tag_all | 100 | -4.10 | -2.03 | match | n/a |
| tournament_population_metadata | tag_all | 1000 | -7.37 | -6.32 | match | n/a |
| tournament_population_metadata | tag_all | 500 | -7.37 | -6.37 | match | n/a |
| tournament_population_metadata | tag_any | 100 | -6.12 | 2.17 | match | n/a |
| tournament_population_metadata | tag_any | 1000 | -5.05 | -7.16 | match | n/a |
| tournament_population_metadata | tag_any | 500 | -5.29 | 8.71 | match | n/a |
| tournament_population_metadata | to_review | 100 | -7.75 | -6.64 | match | n/a |
| tournament_population_metadata | to_review | 1000 | -4.30 | -2.11 | match | n/a |
| tournament_population_metadata | to_review | 500 | -7.94 | -4.17 | match | n/a |

## Workloads without an equivalent baseline

Missing cells are genuinely unavailable, not zero.

| Workload | Filter | Page size | Status | Baseline p50/p95 ms | Candidate p50/p95 ms |
| --- | --- | ---: | --- | ---: | ---: |
