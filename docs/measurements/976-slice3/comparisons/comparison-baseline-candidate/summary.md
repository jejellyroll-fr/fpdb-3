# Hand Review certification comparison

Baseline: `baseline`; candidate: `candidate`.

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
| cash_cached_page | all | 100 | -11.67 | -22.97 | match | PASS |
| cash_cached_page | all | 100 | -10.81 | -19.33 | match | PASS |
| cash_cached_page | all | 100 | -10.47 | -7.56 | match | PASS |
| cash_cached_page | all | 1000 | 10.09 | -5.94 | match | FAIL |
| cash_cached_page | all | 1000 | 7.13 | 6.82 | match | PASS |
| cash_cached_page | all | 1000 | 0.98 | 8.74 | match | PASS |
| cash_cached_page | all | 500 | 1.16 | -0.88 | match | PASS |
| cash_cached_page | all | 500 | 3.45 | -0.56 | match | PASS |
| cash_cached_page | all | 500 | -3.56 | -24.72 | match | PASS |
| cash_full_load | all | 100 | 1.09 | 2.68 | match | PASS |
| cash_full_load | all | 1000 | -2.50 | -4.31 | match | PASS |
| cash_full_load | all | 500 | -11.82 | -3.15 | match | PASS |
| cash_full_load | all | 100 | -5.19 | 3.23 | match | PASS |
| cash_full_load | all | 1000 | -2.42 | -8.92 | match | PASS |
| cash_full_load | all | 500 | -14.65 | -11.12 | match | PASS |
| cash_full_load | combined | 100 | 173.00 | 131.89 | match | FAIL |
| cash_full_load | favorites | 100 | 5.80 | -6.63 | match | PASS |
| cash_full_load | reviewed | 100 | 34.28 | 35.44 | match | FAIL |
| cash_full_load | tag_all | 100 | 12.03 | 10.71 | match | FAIL |
| cash_full_load | tag_any | 100 | 6.66 | 0.03 | match | PASS |
| cash_full_load | to_review | 100 | 23.87 | 4.38 | match | FAIL |
| cash_population_metadata | all | 100 | -26.30 | -19.37 | match | n/a |
| cash_population_metadata | all | 100 | 15.53 | 16.78 | match | n/a |
| cash_population_metadata | all | 100 | 9.37 | 20.95 | match | n/a |
| cash_population_metadata | all | 1000 | -17.27 | -19.59 | match | n/a |
| cash_population_metadata | all | 1000 | -7.31 | -11.32 | match | n/a |
| cash_population_metadata | all | 1000 | -15.52 | -13.05 | match | n/a |
| cash_population_metadata | all | 500 | -9.98 | -15.84 | match | n/a |
| cash_population_metadata | all | 500 | -22.56 | -22.75 | match | n/a |
| cash_population_metadata | all | 500 | -10.88 | -8.84 | match | n/a |
| cash_population_metadata | combined | 100 | 367.63 | 242.23 | match | n/a |
| cash_population_metadata | combined | 1000 | 511.62 | 498.06 | match | n/a |
| cash_population_metadata | combined | 500 | 489.02 | 507.42 | match | n/a |
| cash_population_metadata | favorites | 100 | -19.19 | 31.49 | match | n/a |
| cash_population_metadata | favorites | 1000 | 7.66 | 14.08 | match | n/a |
| cash_population_metadata | favorites | 500 | -19.21 | -16.55 | match | n/a |
| cash_population_metadata | reviewed | 100 | 28.64 | -9.96 | match | n/a |
| cash_population_metadata | reviewed | 1000 | 93.73 | 102.98 | match | n/a |
| cash_population_metadata | reviewed | 500 | 61.56 | 20.67 | match | n/a |
| cash_population_metadata | tag_all | 100 | 8.21 | 29.37 | match | n/a |
| cash_population_metadata | tag_all | 1000 | 81.05 | 53.32 | match | n/a |
| cash_population_metadata | tag_all | 500 | 67.82 | 92.96 | match | n/a |
| cash_population_metadata | tag_any | 100 | -7.66 | -13.47 | match | n/a |
| cash_population_metadata | tag_any | 1000 | 15.72 | 33.17 | match | n/a |
| cash_population_metadata | tag_any | 500 | -0.21 | 20.87 | match | n/a |
| cash_population_metadata | to_review | 100 | 42.21 | 46.83 | match | n/a |
| cash_population_metadata | to_review | 1000 | 104.11 | 140.30 | match | n/a |
| cash_population_metadata | to_review | 500 | 84.14 | 70.55 | match | n/a |
| edit_favorite | all | 1 | 160.91 | 676.78 | match | n/a |
| tournament_capped_reload | all | 100 | 19.60 | -22.94 | match | n/a |
| tournament_capped_reload | all | 100 | 14.79 | 5.08 | match | n/a |
| tournament_capped_reload | all | 1000 | 16.96 | 2.50 | match | n/a |
| tournament_capped_reload | all | 500 | 15.82 | 20.77 | match | n/a |
| tournament_population_metadata | all | 100 | -13.31 | 68.48 | match | n/a |
| tournament_population_metadata | all | 100 | -7.33 | -7.76 | match | n/a |
| tournament_population_metadata | all | 100 | -10.22 | -15.67 | match | n/a |
| tournament_population_metadata | all | 1000 | 0.61 | 5.30 | match | n/a |
| tournament_population_metadata | all | 1000 | 7.52 | 29.10 | match | n/a |
| tournament_population_metadata | all | 1000 | 4.74 | 4.98 | match | n/a |
| tournament_population_metadata | all | 500 | -4.65 | -19.19 | match | n/a |
| tournament_population_metadata | all | 500 | -7.28 | -10.66 | match | n/a |
| tournament_population_metadata | all | 500 | -16.51 | -29.86 | match | n/a |

## Workloads without an equivalent baseline

Missing cells are genuinely unavailable, not zero.

| Workload | Filter | Page size | Status | Baseline p50/p95 ms | Candidate p50/p95 ms |
| --- | --- | ---: | --- | ---: | ---: |
| column_hidden | all | 100 | candidate_only | — | 62.64 / 115.33 |
| column_legacy | all | 100 | baseline_only | 90.74 / 118.51 | — |
| column_visible | all | 100 | candidate_only | — | 56.83 / 66.89 |
| edit_delete | all | 1 | candidate_only | — | 1.12 / 3.27 |
| edit_note | all | 1 | candidate_only | — | 3.23 / 7.21 |
| edit_rename | all | 1 | candidate_only | — | 1.22 / 2.03 |
| edit_review | all | 1 | candidate_only | — | 3.11 / 9.33 |
| edit_tag | all | 1 | candidate_only | — | 1.88 / 2.55 |
| export_csv_hidden | all | 100 | candidate_only | — | 3.10 / 5.15 |
| export_csv_legacy | all | 100 | baseline_only | 4.51 / 19.18 | — |
| export_csv_visible | all | 100 | candidate_only | — | 3.89 / 5.09 |
| export_tsv_hidden | all | 100 | candidate_only | — | 3.94 / 4.63 |
| export_tsv_legacy | all | 100 | baseline_only | 4.49 / 5.58 | — |
| export_tsv_visible | all | 100 | candidate_only | — | 3.83 / 4.91 |
| tournament_capped_reload | combined | 100 | candidate_only | — | 32.27 / 47.87 |
| tournament_capped_reload | favorites | 100 | candidate_only | — | 147.00 / 184.92 |
| tournament_capped_reload | reviewed | 100 | candidate_only | — | 158.10 / 190.38 |
| tournament_capped_reload | tag_all | 100 | candidate_only | — | 171.30 / 213.59 |
| tournament_capped_reload | tag_any | 100 | candidate_only | — | 159.22 / 192.93 |
| tournament_capped_reload | to_review | 100 | candidate_only | — | 155.48 / 194.07 |
| tournament_population_metadata | combined | 100 | candidate_only | — | 26.81 / 47.62 |
| tournament_population_metadata | combined | 1000 | candidate_only | — | 26.48 / 28.09 |
| tournament_population_metadata | combined | 500 | candidate_only | — | 26.86 / 27.87 |
| tournament_population_metadata | favorites | 100 | candidate_only | — | 16.06 / 18.60 |
| tournament_population_metadata | favorites | 1000 | candidate_only | — | 23.50 / 24.09 |
| tournament_population_metadata | favorites | 500 | candidate_only | — | 19.35 / 20.71 |
| tournament_population_metadata | reviewed | 100 | candidate_only | — | 15.62 / 17.44 |
| tournament_population_metadata | reviewed | 1000 | candidate_only | — | 30.13 / 34.99 |
| tournament_population_metadata | reviewed | 500 | candidate_only | — | 21.92 / 22.60 |
| tournament_population_metadata | tag_all | 100 | candidate_only | — | 21.74 / 23.91 |
| tournament_population_metadata | tag_all | 1000 | candidate_only | — | 28.88 / 31.48 |
| tournament_population_metadata | tag_all | 500 | candidate_only | — | 28.73 / 32.30 |
| tournament_population_metadata | tag_any | 100 | candidate_only | — | 24.93 / 28.73 |
| tournament_population_metadata | tag_any | 1000 | candidate_only | — | 38.41 / 41.47 |
| tournament_population_metadata | tag_any | 500 | candidate_only | — | 34.58 / 42.86 |
| tournament_population_metadata | to_review | 100 | candidate_only | — | 15.66 / 17.40 |
| tournament_population_metadata | to_review | 1000 | candidate_only | — | 30.29 / 34.39 |
| tournament_population_metadata | to_review | 500 | candidate_only | — | 22.06 / 25.99 |
