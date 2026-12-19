# Hand Review certification comparison

Baseline: `control`; candidate: `control_repeat`.

Budget scope: `cash_cached_page`, `cash_full_load` (median ≤ 10%, p95 ≤ 20%). Other workloads are reported without that budget.

## Hard gates

- zero_paint_statements: PASS
- no_private_leaks: PASS
- bounded_metadata: PASS
- equivalent_ids_match: PASS
- rendered_rows_match: PASS
- latency_budget: PASS

## Equivalent workloads

| Workload | Filter | Page size | Median delta % | p95 delta % | IDs | Budget |
| --- | --- | ---: | ---: | ---: | --- | --- |
| cash_full_load | all | 100 | -23.37 | -24.28 | match | PASS |
| cash_full_load | all | 1000 | -30.04 | -29.57 | match | PASS |
| cash_full_load | all | 500 | -28.70 | -23.49 | match | PASS |
| cash_full_load | all | 100 | -30.97 | -28.31 | match | PASS |
| cash_full_load | all | 1000 | -24.90 | -36.32 | match | PASS |
| cash_full_load | all | 500 | -31.59 | -23.14 | match | PASS |
| cash_full_load | combined | 100 | -17.24 | -21.05 | match | PASS |
| cash_full_load | favorites | 100 | -22.89 | -13.90 | match | PASS |
| cash_full_load | reviewed | 100 | -25.36 | -17.99 | match | PASS |
| cash_full_load | tag_all | 100 | -27.88 | -25.90 | match | PASS |
| cash_full_load | tag_any | 100 | -24.82 | -25.47 | match | PASS |
| cash_full_load | to_review | 100 | -19.05 | -5.24 | match | PASS |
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
| tournament_capped_reload | all | 100 | -36.06 | -27.46 | match | n/a |
| tournament_capped_reload | all | 100 | -20.75 | -30.64 | match | n/a |
| tournament_capped_reload | all | 1000 | -7.54 | -19.39 | match | n/a |
| tournament_capped_reload | all | 500 | -30.81 | -25.70 | match | n/a |
| tournament_capped_reload | combined | 100 | -27.88 | -30.65 | match | n/a |
| tournament_capped_reload | favorites | 100 | -11.38 | -14.90 | match | n/a |
| tournament_capped_reload | reviewed | 100 | -41.52 | -35.00 | match | n/a |
| tournament_capped_reload | tag_all | 100 | -25.31 | -21.18 | match | n/a |
| tournament_capped_reload | tag_any | 100 | -40.72 | -31.62 | match | n/a |
| tournament_capped_reload | to_review | 100 | -12.44 | -16.70 | match | n/a |
| tournament_population_metadata | all | 100 | -24.66 | -2.50 | match | n/a |
| tournament_population_metadata | all | 100 | -19.78 | -29.60 | match | n/a |
| tournament_population_metadata | all | 100 | -21.49 | -34.07 | match | n/a |
| tournament_population_metadata | all | 1000 | -28.32 | -34.75 | match | n/a |
| tournament_population_metadata | all | 1000 | -19.95 | -38.82 | match | n/a |
| tournament_population_metadata | all | 1000 | -20.47 | -28.35 | match | n/a |
| tournament_population_metadata | all | 500 | -15.88 | -37.86 | match | n/a |
| tournament_population_metadata | all | 500 | -19.68 | -30.81 | match | n/a |
| tournament_population_metadata | all | 500 | -22.60 | -33.61 | match | n/a |
| tournament_population_metadata | combined | 100 | -8.06 | -8.11 | match | n/a |
| tournament_population_metadata | combined | 1000 | -8.36 | -9.75 | match | n/a |
| tournament_population_metadata | combined | 500 | -8.68 | -9.71 | match | n/a |
| tournament_population_metadata | favorites | 100 | -24.32 | -42.97 | match | n/a |
| tournament_population_metadata | favorites | 1000 | -26.01 | -42.88 | match | n/a |
| tournament_population_metadata | favorites | 500 | -17.98 | -25.81 | match | n/a |
| tournament_population_metadata | reviewed | 100 | -28.35 | -42.12 | match | n/a |
| tournament_population_metadata | reviewed | 1000 | -21.73 | -31.05 | match | n/a |
| tournament_population_metadata | reviewed | 500 | -22.83 | -31.96 | match | n/a |
| tournament_population_metadata | tag_all | 100 | -7.10 | -2.00 | match | n/a |
| tournament_population_metadata | tag_all | 1000 | -7.47 | -6.73 | match | n/a |
| tournament_population_metadata | tag_all | 500 | -7.78 | -5.55 | match | n/a |
| tournament_population_metadata | tag_any | 100 | -11.06 | -39.11 | match | n/a |
| tournament_population_metadata | tag_any | 1000 | -8.84 | -26.95 | match | n/a |
| tournament_population_metadata | tag_any | 500 | -7.66 | -5.17 | match | n/a |
| tournament_population_metadata | to_review | 100 | -25.08 | -42.16 | match | n/a |
| tournament_population_metadata | to_review | 1000 | -21.87 | -24.75 | match | n/a |
| tournament_population_metadata | to_review | 500 | -25.41 | -24.69 | match | n/a |

## Workloads without an equivalent baseline

Missing cells are genuinely unavailable, not zero.

| Workload | Filter | Page size | Status | Baseline p50/p95 ms | Candidate p50/p95 ms |
| --- | --- | ---: | --- | ---: | ---: |
| cash_cached_page | all | 100 | baseline_only | 51.90 / 63.20 | — |
| cash_cached_page | all | 100 | baseline_only | 52.38 / 62.36 | — |
| cash_cached_page | all | 100 | baseline_only | 53.51 / 67.99 | — |
| cash_cached_page | all | 1000 | baseline_only | 341.81 / 380.33 | — |
| cash_cached_page | all | 1000 | baseline_only | 328.32 / 394.47 | — |
| cash_cached_page | all | 1000 | baseline_only | 348.25 / 417.03 | — |
| cash_cached_page | all | 500 | baseline_only | 183.96 / 231.10 | — |
| cash_cached_page | all | 500 | baseline_only | 185.10 / 208.67 | — |
| cash_cached_page | all | 500 | baseline_only | 182.99 / 222.58 | — |
| column_hidden | all | 100 | baseline_only | 52.39 / 60.16 | — |
| column_visible | all | 100 | baseline_only | 50.21 / 54.85 | — |
| edit_delete | all | 1 | baseline_only | 18.16 / 21.63 | — |
| edit_favorite | all | 1 | baseline_only | 1.38 / 2.23 | — |
| edit_note | all | 1 | baseline_only | 1.54 / 2.21 | — |
| edit_rename | all | 1 | baseline_only | 1.02 / 1.57 | — |
| edit_review | all | 1 | baseline_only | 1.55 / 1.98 | — |
| edit_tag | all | 1 | baseline_only | 1.61 / 2.53 | — |
| export_csv_hidden | all | 100 | baseline_only | 3.82 / 4.30 | — |
| export_csv_visible | all | 100 | baseline_only | 2.60 / 4.63 | — |
| export_tsv_hidden | all | 100 | baseline_only | 3.19 / 4.21 | — |
| export_tsv_visible | all | 100 | baseline_only | 3.57 / 4.33 | — |
