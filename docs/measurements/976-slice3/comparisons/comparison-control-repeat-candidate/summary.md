# Hand Review certification comparison

Baseline: `control_repeat`; candidate: `candidate`.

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
| cash_full_load | all | 100 | 4.01 | 7.13 | match | PASS |
| cash_full_load | all | 1000 | 6.89 | 9.53 | match | PASS |
| cash_full_load | all | 500 | 0.62 | 2.58 | match | PASS |
| cash_full_load | all | 100 | 3.04 | 2.85 | match | PASS |
| cash_full_load | all | 1000 | -2.01 | -3.02 | match | PASS |
| cash_full_load | all | 500 | 2.97 | 2.52 | match | PASS |
| cash_full_load | combined | 100 | 2.13 | 7.55 | match | PASS |
| cash_full_load | favorites | 100 | -9.25 | -13.32 | match | PASS |
| cash_full_load | reviewed | 100 | 3.65 | -9.23 | match | PASS |
| cash_full_load | tag_all | 100 | 3.30 | 4.80 | match | PASS |
| cash_full_load | tag_any | 100 | 4.55 | 3.66 | match | PASS |
| cash_full_load | to_review | 100 | -8.56 | -14.01 | match | PASS |
| cash_population_metadata | all | 100 | -63.47 | -58.49 | match | n/a |
| cash_population_metadata | all | 100 | -62.58 | -70.46 | match | n/a |
| cash_population_metadata | all | 100 | -61.51 | -67.57 | match | n/a |
| cash_population_metadata | all | 1000 | -51.34 | -61.77 | match | n/a |
| cash_population_metadata | all | 1000 | -47.23 | -58.50 | match | n/a |
| cash_population_metadata | all | 1000 | -53.97 | -62.36 | match | n/a |
| cash_population_metadata | all | 500 | -57.10 | -67.78 | match | n/a |
| cash_population_metadata | all | 500 | -43.90 | -49.01 | match | n/a |
| cash_population_metadata | all | 500 | -52.90 | -63.60 | match | n/a |
| cash_population_metadata | combined | 100 | -41.25 | -43.94 | match | n/a |
| cash_population_metadata | combined | 1000 | -33.14 | -35.35 | match | n/a |
| cash_population_metadata | combined | 500 | -31.10 | -35.28 | match | n/a |
| cash_population_metadata | favorites | 100 | -40.09 | -55.25 | match | n/a |
| cash_population_metadata | favorites | 1000 | -43.58 | -54.15 | match | n/a |
| cash_population_metadata | favorites | 500 | -44.66 | -65.05 | match | n/a |
| cash_population_metadata | reviewed | 100 | -56.96 | -80.37 | match | n/a |
| cash_population_metadata | reviewed | 1000 | -39.71 | -58.76 | match | n/a |
| cash_population_metadata | reviewed | 500 | -42.31 | -60.91 | match | n/a |
| cash_population_metadata | tag_all | 100 | -36.70 | -42.09 | match | n/a |
| cash_population_metadata | tag_all | 1000 | -35.20 | -46.23 | match | n/a |
| cash_population_metadata | tag_all | 500 | -35.74 | -44.07 | match | n/a |
| cash_population_metadata | tag_any | 100 | -42.46 | -46.87 | match | n/a |
| cash_population_metadata | tag_any | 1000 | -36.32 | -38.89 | match | n/a |
| cash_population_metadata | tag_any | 500 | -35.79 | -41.12 | match | n/a |
| cash_population_metadata | to_review | 100 | -48.68 | -57.89 | match | n/a |
| cash_population_metadata | to_review | 1000 | -52.72 | -54.44 | match | n/a |
| cash_population_metadata | to_review | 500 | -45.37 | -57.91 | match | n/a |
| tournament_capped_reload | all | 100 | 64.38 | 84.85 | match | n/a |
| tournament_capped_reload | all | 100 | 37.91 | 69.22 | match | n/a |
| tournament_capped_reload | all | 1000 | 7.60 | 13.15 | match | n/a |
| tournament_capped_reload | all | 500 | 16.70 | 15.79 | match | n/a |
| tournament_capped_reload | combined | 100 | 6.67 | 11.37 | match | n/a |
| tournament_capped_reload | favorites | 100 | 11.96 | 11.28 | match | n/a |
| tournament_capped_reload | reviewed | 100 | 10.23 | 9.74 | match | n/a |
| tournament_capped_reload | tag_all | 100 | 7.29 | 11.49 | match | n/a |
| tournament_capped_reload | tag_any | 100 | 9.90 | 15.50 | match | n/a |
| tournament_capped_reload | to_review | 100 | 12.29 | 6.19 | match | n/a |
| tournament_population_metadata | all | 100 | 11.88 | -4.21 | match | n/a |
| tournament_population_metadata | all | 100 | 12.16 | 11.64 | match | n/a |
| tournament_population_metadata | all | 100 | 12.17 | 11.02 | match | n/a |
| tournament_population_metadata | all | 1000 | 12.42 | 13.12 | match | n/a |
| tournament_population_metadata | all | 1000 | 16.86 | 15.14 | match | n/a |
| tournament_population_metadata | all | 1000 | 13.99 | 14.45 | match | n/a |
| tournament_population_metadata | all | 500 | 11.10 | 14.74 | match | n/a |
| tournament_population_metadata | all | 500 | 13.53 | 15.70 | match | n/a |
| tournament_population_metadata | all | 500 | 13.38 | 11.86 | match | n/a |
| tournament_population_metadata | combined | 100 | 12.90 | 3.32 | match | n/a |
| tournament_population_metadata | combined | 1000 | 10.00 | 15.16 | match | n/a |
| tournament_population_metadata | combined | 500 | 13.71 | 15.02 | match | n/a |
| tournament_population_metadata | favorites | 100 | 13.39 | 11.35 | match | n/a |
| tournament_population_metadata | favorites | 1000 | 11.21 | 12.98 | match | n/a |
| tournament_population_metadata | favorites | 500 | 11.71 | 9.66 | match | n/a |
| tournament_population_metadata | reviewed | 100 | 13.31 | 8.73 | match | n/a |
| tournament_population_metadata | reviewed | 1000 | 6.40 | 13.73 | match | n/a |
| tournament_population_metadata | reviewed | 500 | 13.25 | 14.06 | match | n/a |
| tournament_population_metadata | tag_all | 100 | 8.33 | 3.76 | match | n/a |
| tournament_population_metadata | tag_all | 1000 | 13.14 | 13.38 | match | n/a |
| tournament_population_metadata | tag_all | 500 | 11.96 | 28.62 | match | n/a |
| tournament_population_metadata | tag_any | 100 | 5.96 | 4.60 | match | n/a |
| tournament_population_metadata | tag_any | 1000 | 9.46 | 22.13 | match | n/a |
| tournament_population_metadata | tag_any | 500 | 9.64 | 3.62 | match | n/a |
| tournament_population_metadata | to_review | 100 | 12.48 | 9.66 | match | n/a |
| tournament_population_metadata | to_review | 1000 | 12.64 | 7.90 | match | n/a |
| tournament_population_metadata | to_review | 500 | 14.65 | 1.75 | match | n/a |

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
