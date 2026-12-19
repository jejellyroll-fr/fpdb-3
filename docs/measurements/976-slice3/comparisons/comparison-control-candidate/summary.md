# Hand Review certification comparison

Baseline: `control`; candidate: `candidate`.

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
| cash_cached_page | all | 100 | -32.04 | -37.11 | match | PASS |
| cash_cached_page | all | 100 | -32.50 | -38.65 | match | PASS |
| cash_cached_page | all | 100 | -32.38 | -43.69 | match | PASS |
| cash_cached_page | all | 1000 | -21.01 | -19.82 | match | PASS |
| cash_cached_page | all | 1000 | -11.94 | -9.25 | match | PASS |
| cash_cached_page | all | 1000 | -11.67 | -9.25 | match | PASS |
| cash_cached_page | all | 500 | -21.26 | -31.37 | match | PASS |
| cash_cached_page | all | 500 | -24.55 | -26.00 | match | PASS |
| cash_cached_page | all | 500 | -24.45 | -34.90 | match | PASS |
| cash_full_load | all | 100 | -20.30 | -18.89 | match | PASS |
| cash_full_load | all | 1000 | -25.22 | -22.86 | match | PASS |
| cash_full_load | all | 500 | -28.26 | -21.52 | match | PASS |
| cash_full_load | all | 100 | -28.87 | -26.27 | match | PASS |
| cash_full_load | all | 1000 | -26.40 | -38.24 | match | PASS |
| cash_full_load | all | 500 | -29.55 | -21.20 | match | PASS |
| cash_full_load | combined | 100 | -15.47 | -15.09 | match | PASS |
| cash_full_load | favorites | 100 | -30.02 | -25.37 | match | PASS |
| cash_full_load | reviewed | 100 | -22.64 | -25.56 | match | PASS |
| cash_full_load | tag_all | 100 | -25.50 | -22.34 | match | PASS |
| cash_full_load | tag_any | 100 | -21.40 | -22.74 | match | PASS |
| cash_full_load | to_review | 100 | -25.99 | -18.51 | match | PASS |
| cash_population_metadata | all | 100 | -35.16 | -30.69 | match | n/a |
| cash_population_metadata | all | 100 | -36.00 | -52.97 | match | n/a |
| cash_population_metadata | all | 100 | -38.15 | -46.58 | match | n/a |
| cash_population_metadata | all | 1000 | -43.02 | -50.53 | match | n/a |
| cash_population_metadata | all | 1000 | -42.05 | -50.58 | match | n/a |
| cash_population_metadata | all | 1000 | -38.47 | -48.30 | match | n/a |
| cash_population_metadata | all | 500 | -36.92 | -44.61 | match | n/a |
| cash_population_metadata | all | 500 | -43.00 | -58.31 | match | n/a |
| cash_population_metadata | all | 500 | -44.18 | -53.78 | match | n/a |
| cash_population_metadata | combined | 100 | -43.78 | -39.04 | match | n/a |
| cash_population_metadata | combined | 1000 | -35.58 | -43.01 | match | n/a |
| cash_population_metadata | combined | 500 | -42.92 | -44.52 | match | n/a |
| cash_population_metadata | favorites | 100 | -35.68 | -48.38 | match | n/a |
| cash_population_metadata | favorites | 1000 | -38.86 | -48.61 | match | n/a |
| cash_population_metadata | favorites | 500 | -39.33 | -50.65 | match | n/a |
| cash_population_metadata | reviewed | 100 | -40.11 | -43.24 | match | n/a |
| cash_population_metadata | reviewed | 1000 | -39.31 | -47.33 | match | n/a |
| cash_population_metadata | reviewed | 500 | -39.68 | -49.69 | match | n/a |
| cash_population_metadata | tag_all | 100 | -39.14 | -52.49 | match | n/a |
| cash_population_metadata | tag_all | 1000 | -37.64 | -37.80 | match | n/a |
| cash_population_metadata | tag_all | 500 | -35.79 | -42.72 | match | n/a |
| cash_population_metadata | tag_any | 100 | -40.27 | -46.21 | match | n/a |
| cash_population_metadata | tag_any | 1000 | -37.28 | -41.21 | match | n/a |
| cash_population_metadata | tag_any | 500 | -36.57 | -50.49 | match | n/a |
| cash_population_metadata | to_review | 100 | -48.85 | -53.08 | match | n/a |
| cash_population_metadata | to_review | 1000 | -46.92 | -51.63 | match | n/a |
| cash_population_metadata | to_review | 500 | -44.10 | -52.69 | match | n/a |
| column_hidden | all | 100 | -26.64 | -35.00 | match | n/a |
| column_visible | all | 100 | -24.29 | -28.73 | match | n/a |
| edit_delete | all | 1 | -12.16 | -15.50 | match | n/a |
| edit_favorite | all | 1 | -39.78 | -22.29 | match | n/a |
| edit_note | all | 1 | -40.41 | -37.83 | match | n/a |
| edit_rename | all | 1 | -46.46 | -20.28 | match | n/a |
| edit_review | all | 1 | -41.53 | -25.14 | match | n/a |
| edit_tag | all | 1 | -44.27 | -38.52 | match | n/a |
| export_csv_hidden | all | 100 | -44.43 | -45.96 | match | n/a |
| export_csv_visible | all | 100 | -14.96 | -47.58 | match | n/a |
| export_tsv_hidden | all | 100 | -32.42 | -47.30 | match | n/a |
| export_tsv_visible | all | 100 | -37.65 | -46.76 | match | n/a |
| tournament_capped_reload | all | 100 | 5.10 | 34.09 | match | n/a |
| tournament_capped_reload | all | 100 | 9.29 | 17.37 | match | n/a |
| tournament_capped_reload | all | 1000 | -0.51 | -8.79 | match | n/a |
| tournament_capped_reload | all | 500 | -19.26 | -13.97 | match | n/a |
| tournament_capped_reload | combined | 100 | -23.07 | -22.76 | match | n/a |
| tournament_capped_reload | favorites | 100 | -0.78 | -5.30 | match | n/a |
| tournament_capped_reload | reviewed | 100 | -35.53 | -28.67 | match | n/a |
| tournament_capped_reload | tag_all | 100 | -19.86 | -12.12 | match | n/a |
| tournament_capped_reload | tag_any | 100 | -34.85 | -21.01 | match | n/a |
| tournament_capped_reload | to_review | 100 | -1.68 | -11.54 | match | n/a |
| tournament_population_metadata | all | 100 | -15.72 | -6.60 | match | n/a |
| tournament_population_metadata | all | 100 | -10.03 | -21.41 | match | n/a |
| tournament_population_metadata | all | 100 | -11.94 | -26.80 | match | n/a |
| tournament_population_metadata | all | 1000 | -19.41 | -26.18 | match | n/a |
| tournament_population_metadata | all | 1000 | -6.46 | -29.56 | match | n/a |
| tournament_population_metadata | all | 1000 | -9.35 | -18.00 | match | n/a |
| tournament_population_metadata | all | 500 | -6.55 | -28.70 | match | n/a |
| tournament_population_metadata | all | 500 | -8.81 | -19.95 | match | n/a |
| tournament_population_metadata | all | 500 | -12.25 | -25.73 | match | n/a |
| tournament_population_metadata | combined | 100 | 3.80 | -5.06 | match | n/a |
| tournament_population_metadata | combined | 1000 | 0.81 | 3.94 | match | n/a |
| tournament_population_metadata | combined | 500 | 3.84 | 3.86 | match | n/a |
| tournament_population_metadata | favorites | 100 | -14.19 | -36.50 | match | n/a |
| tournament_population_metadata | favorites | 1000 | -17.71 | -35.47 | match | n/a |
| tournament_population_metadata | favorites | 500 | -8.38 | -18.64 | match | n/a |
| tournament_population_metadata | reviewed | 100 | -18.81 | -37.06 | match | n/a |
| tournament_population_metadata | reviewed | 1000 | -16.72 | -21.58 | match | n/a |
| tournament_population_metadata | reviewed | 500 | -12.60 | -22.39 | match | n/a |
| tournament_population_metadata | tag_all | 100 | 0.64 | 1.68 | match | n/a |
| tournament_population_metadata | tag_all | 1000 | 4.69 | 5.75 | match | n/a |
| tournament_population_metadata | tag_all | 500 | 3.25 | 21.48 | match | n/a |
| tournament_population_metadata | tag_any | 100 | -5.75 | -36.31 | match | n/a |
| tournament_population_metadata | tag_any | 1000 | -0.22 | -10.79 | match | n/a |
| tournament_population_metadata | tag_any | 500 | 1.24 | -1.74 | match | n/a |
| tournament_population_metadata | to_review | 100 | -15.73 | -36.58 | match | n/a |
| tournament_population_metadata | to_review | 1000 | -11.99 | -18.80 | match | n/a |
| tournament_population_metadata | to_review | 500 | -14.48 | -23.38 | match | n/a |

## Workloads without an equivalent baseline

Missing cells are genuinely unavailable, not zero.

| Workload | Filter | Page size | Status | Baseline p50/p95 ms | Candidate p50/p95 ms |
| --- | --- | ---: | --- | ---: | ---: |
