# Hand Review certification comparison

Baseline: `parent`; candidate: `candidate`.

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
| cash_full_load | all | 100 | -4.30 | 0.65 | match | PASS |
| cash_full_load | all | 1000 | -2.07 | -3.58 | match | PASS |
| cash_full_load | all | 500 | 3.29 | 3.06 | match | PASS |
| cash_full_load | all | 100 | -3.38 | 6.80 | match | PASS |
| cash_full_load | all | 1000 | -2.45 | -10.83 | match | PASS |
| cash_full_load | all | 500 | 2.05 | 0.23 | match | PASS |
| cash_full_load | combined | 100 | 98.24 | 100.47 | match | FAIL |
| cash_full_load | favorites | 100 | 5.77 | -3.33 | match | PASS |
| cash_full_load | reviewed | 100 | 34.82 | 37.23 | match | FAIL |
| cash_full_load | tag_all | 100 | 9.70 | -7.00 | match | PASS |
| cash_full_load | tag_any | 100 | 7.52 | 3.66 | match | PASS |
| cash_full_load | to_review | 100 | 24.35 | 22.83 | match | FAIL |
| cash_population_metadata | all | 100 | -16.42 | -9.35 | match | n/a |
| cash_population_metadata | all | 100 | 22.86 | 38.74 | match | n/a |
| cash_population_metadata | all | 100 | 18.61 | 33.82 | match | n/a |
| cash_population_metadata | all | 1000 | -11.25 | 2.20 | match | n/a |
| cash_population_metadata | all | 1000 | 8.99 | 11.52 | match | n/a |
| cash_population_metadata | all | 1000 | -5.94 | -1.38 | match | n/a |
| cash_population_metadata | all | 500 | -10.19 | -11.70 | match | n/a |
| cash_population_metadata | all | 500 | -8.04 | -7.74 | match | n/a |
| cash_population_metadata | all | 500 | -3.67 | 6.82 | match | n/a |
| cash_population_metadata | combined | 100 | 485.95 | 284.53 | match | n/a |
| cash_population_metadata | combined | 1000 | 655.24 | 719.61 | match | n/a |
| cash_population_metadata | combined | 500 | 560.14 | 666.19 | match | n/a |
| cash_population_metadata | favorites | 100 | -5.37 | 58.07 | match | n/a |
| cash_population_metadata | favorites | 1000 | 22.35 | 22.02 | match | n/a |
| cash_population_metadata | favorites | 500 | 8.80 | 11.65 | match | n/a |
| cash_population_metadata | reviewed | 100 | 81.01 | 103.90 | match | n/a |
| cash_population_metadata | reviewed | 1000 | 167.63 | 204.16 | match | n/a |
| cash_population_metadata | reviewed | 500 | 112.60 | 95.04 | match | n/a |
| cash_population_metadata | tag_all | 100 | 18.66 | 49.47 | match | n/a |
| cash_population_metadata | tag_all | 1000 | 143.58 | 174.20 | match | n/a |
| cash_population_metadata | tag_all | 500 | 102.15 | 124.40 | match | n/a |
| cash_population_metadata | tag_any | 100 | 5.20 | 4.67 | match | n/a |
| cash_population_metadata | tag_any | 1000 | 22.57 | 45.23 | match | n/a |
| cash_population_metadata | tag_any | 500 | 9.22 | 28.59 | match | n/a |
| cash_population_metadata | to_review | 100 | 93.48 | 91.76 | match | n/a |
| cash_population_metadata | to_review | 1000 | 169.09 | 203.07 | match | n/a |
| cash_population_metadata | to_review | 500 | 133.39 | 123.48 | match | n/a |
| tournament_capped_reload | all | 100 | 27.13 | 12.40 | match | n/a |
| tournament_capped_reload | all | 100 | 18.28 | 3.82 | match | n/a |
| tournament_capped_reload | all | 1000 | 19.16 | 18.29 | match | n/a |
| tournament_capped_reload | all | 500 | 19.35 | 21.86 | match | n/a |
| tournament_population_metadata | all | 100 | -1.21 | 92.12 | match | n/a |
| tournament_population_metadata | all | 100 | -1.96 | -1.96 | match | n/a |
| tournament_population_metadata | all | 100 | -0.47 | -9.19 | match | n/a |
| tournament_population_metadata | all | 1000 | 6.46 | 9.97 | match | n/a |
| tournament_population_metadata | all | 1000 | 8.65 | 28.89 | match | n/a |
| tournament_population_metadata | all | 1000 | 5.15 | 4.42 | match | n/a |
| tournament_population_metadata | all | 500 | 2.64 | -1.03 | match | n/a |
| tournament_population_metadata | all | 500 | 3.73 | 3.70 | match | n/a |
| tournament_population_metadata | all | 500 | 2.16 | -1.06 | match | n/a |

## Workloads without an equivalent baseline

Missing cells are genuinely unavailable, not zero.

| Workload | Filter | Page size | Status | Baseline p50/p95 ms | Candidate p50/p95 ms |
| --- | --- | ---: | --- | ---: | ---: |
| cash_cached_page | all | 100 | candidate_only | — | 59.52 / 68.77 |
| cash_cached_page | all | 100 | candidate_only | — | 58.79 / 67.63 |
| cash_cached_page | all | 100 | candidate_only | — | 58.96 / 75.65 |
| cash_cached_page | all | 1000 | candidate_only | — | 460.36 / 540.95 |
| cash_cached_page | all | 1000 | candidate_only | — | 465.55 / 617.93 |
| cash_cached_page | all | 1000 | candidate_only | — | 458.58 / 567.71 |
| cash_cached_page | all | 500 | candidate_only | — | 225.81 / 261.76 |
| cash_cached_page | all | 500 | candidate_only | — | 256.86 / 317.36 |
| cash_cached_page | all | 500 | candidate_only | — | 229.07 / 262.63 |
| column_hidden | all | 100 | candidate_only | — | 62.64 / 115.33 |
| column_visible | all | 100 | candidate_only | — | 56.83 / 66.89 |
| edit_delete | all | 1 | candidate_only | — | 1.12 / 3.27 |
| edit_favorite | all | 1 | candidate_only | — | 2.70 / 37.07 |
| edit_note | all | 1 | candidate_only | — | 3.23 / 7.21 |
| edit_rename | all | 1 | candidate_only | — | 1.22 / 2.03 |
| edit_review | all | 1 | candidate_only | — | 3.11 / 9.33 |
| edit_tag | all | 1 | candidate_only | — | 1.88 / 2.55 |
| export_csv_hidden | all | 100 | candidate_only | — | 3.10 / 5.15 |
| export_csv_visible | all | 100 | candidate_only | — | 3.89 / 5.09 |
| export_tsv_hidden | all | 100 | candidate_only | — | 3.94 / 4.63 |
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
