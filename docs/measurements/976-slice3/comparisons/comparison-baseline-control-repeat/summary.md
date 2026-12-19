# Hand Review certification comparison

Baseline: `baseline`; candidate: `control_repeat`.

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
| cash_full_load | all | 100 | 11.93 | 20.39 | match | FAIL |
| cash_full_load | all | 1000 | 8.77 | 15.91 | match | PASS |
| cash_full_load | all | 500 | 0.11 | 9.14 | match | PASS |
| cash_full_load | all | 100 | 5.56 | 10.10 | match | PASS |
| cash_full_load | all | 1000 | 11.63 | 7.23 | match | FAIL |
| cash_full_load | all | 500 | -2.69 | 2.02 | match | PASS |
| cash_full_load | combined | 100 | 213.28 | 163.41 | match | FAIL |
| cash_full_load | favorites | 100 | 17.91 | 19.13 | match | FAIL |
| cash_full_load | reviewed | 100 | 43.28 | 44.48 | match | FAIL |
| cash_full_load | tag_all | 100 | 27.59 | 33.09 | match | FAIL |
| cash_full_load | tag_any | 100 | 14.00 | 6.32 | match | FAIL |
| cash_full_load | to_review | 100 | 47.14 | 33.17 | match | FAIL |
| cash_population_metadata | all | 100 | 72.65 | 69.22 | match | n/a |
| cash_population_metadata | all | 100 | 94.10 | 107.29 | match | n/a |
| cash_population_metadata | all | 100 | 85.13 | 93.61 | match | n/a |
| cash_population_metadata | all | 1000 | 42.55 | 35.62 | match | n/a |
| cash_population_metadata | all | 1000 | 25.01 | 36.06 | match | n/a |
| cash_population_metadata | all | 1000 | 41.99 | 54.54 | match | n/a |
| cash_population_metadata | all | 500 | 68.38 | 82.93 | match | n/a |
| cash_population_metadata | all | 500 | 17.65 | 13.61 | match | n/a |
| cash_population_metadata | all | 500 | 48.05 | 63.36 | match | n/a |
| cash_population_metadata | combined | 100 | 522.07 | 346.66 | match | n/a |
| cash_population_metadata | combined | 1000 | 444.21 | 463.73 | match | n/a |
| cash_population_metadata | combined | 500 | 478.07 | 507.43 | match | n/a |
| cash_population_metadata | favorites | 100 | 13.80 | 106.41 | match | n/a |
| cash_population_metadata | favorites | 1000 | 47.29 | 64.53 | match | n/a |
| cash_population_metadata | favorites | 500 | 20.21 | 73.28 | match | n/a |
| cash_population_metadata | reviewed | 100 | 127.10 | 190.61 | match | n/a |
| cash_population_metadata | reviewed | 1000 | 158.13 | 280.72 | match | n/a |
| cash_population_metadata | reviewed | 500 | 112.87 | 111.42 | match | n/a |
| cash_population_metadata | tag_all | 100 | 19.07 | 8.23 | match | n/a |
| cash_population_metadata | tag_all | 1000 | 106.64 | 110.67 | match | n/a |
| cash_population_metadata | tag_all | 500 | 68.48 | 125.89 | match | n/a |
| cash_population_metadata | tag_any | 100 | 16.75 | 5.72 | match | n/a |
| cash_population_metadata | tag_any | 1000 | 33.57 | 48.76 | match | n/a |
| cash_population_metadata | tag_any | 500 | 18.52 | 21.06 | match | n/a |
| cash_population_metadata | to_review | 100 | 100.95 | 116.34 | match | n/a |
| cash_population_metadata | to_review | 1000 | 225.01 | 230.72 | match | n/a |
| cash_population_metadata | to_review | 500 | 138.17 | 158.56 | match | n/a |
| tournament_capped_reload | all | 100 | 12.19 | -20.30 | match | n/a |
| tournament_capped_reload | all | 100 | 17.69 | 32.97 | match | n/a |
| tournament_capped_reload | all | 1000 | 11.62 | 7.32 | match | n/a |
| tournament_capped_reload | all | 500 | 14.08 | 19.15 | match | n/a |
| tournament_population_metadata | all | 100 | 0.14 | 62.72 | match | n/a |
| tournament_population_metadata | all | 100 | 0.63 | 1.01 | match | n/a |
| tournament_population_metadata | all | 100 | -0.72 | 6.67 | match | n/a |
| tournament_population_metadata | all | 1000 | 9.85 | 12.68 | match | n/a |
| tournament_population_metadata | all | 1000 | 24.41 | 47.58 | match | n/a |
| tournament_population_metadata | all | 1000 | 19.39 | 19.41 | match | n/a |
| tournament_population_metadata | all | 500 | 11.53 | 17.93 | match | n/a |
| tournament_population_metadata | all | 500 | 4.08 | 1.57 | match | n/a |
| tournament_population_metadata | all | 500 | -4.74 | -18.16 | match | n/a |

## Workloads without an equivalent baseline

Missing cells are genuinely unavailable, not zero.

| Workload | Filter | Page size | Status | Baseline p50/p95 ms | Candidate p50/p95 ms |
| --- | --- | ---: | --- | ---: | ---: |
| cash_cached_page | all | 100 | baseline_only | 67.39 / 89.29 | — |
| cash_cached_page | all | 100 | baseline_only | 65.91 / 83.83 | — |
| cash_cached_page | all | 100 | baseline_only | 65.85 / 81.84 | — |
| cash_cached_page | all | 1000 | baseline_only | 418.18 / 575.09 | — |
| cash_cached_page | all | 1000 | baseline_only | 434.58 / 578.47 | — |
| cash_cached_page | all | 1000 | baseline_only | 454.11 / 522.08 | — |
| cash_cached_page | all | 500 | baseline_only | 223.23 / 264.08 | — |
| cash_cached_page | all | 500 | baseline_only | 248.30 / 319.14 | — |
| cash_cached_page | all | 500 | baseline_only | 237.54 / 348.87 | — |
| column_legacy | all | 100 | baseline_only | 90.74 / 118.51 | — |
| edit_favorite | all | 1 | baseline_only | 1.03 / 4.77 | — |
| export_csv_legacy | all | 100 | baseline_only | 4.51 / 19.18 | — |
| export_tsv_legacy | all | 100 | baseline_only | 4.49 / 5.58 | — |
| tournament_capped_reload | combined | 100 | candidate_only | — | 30.00 / 46.78 |
| tournament_capped_reload | favorites | 100 | candidate_only | — | 169.91 / 205.90 |
| tournament_capped_reload | reviewed | 100 | candidate_only | — | 168.38 / 189.29 |
| tournament_capped_reload | tag_all | 100 | candidate_only | — | 174.51 / 209.81 |
| tournament_capped_reload | tag_any | 100 | candidate_only | — | 171.15 / 215.28 |
| tournament_capped_reload | to_review | 100 | candidate_only | — | 158.17 / 200.32 |
| tournament_population_metadata | combined | 100 | candidate_only | — | 30.74 / 54.68 |
| tournament_population_metadata | combined | 1000 | candidate_only | — | 29.16 / 32.52 |
| tournament_population_metadata | combined | 500 | candidate_only | — | 29.46 / 31.89 |
| tournament_population_metadata | favorites | 100 | candidate_only | — | 17.89 / 20.51 |
| tournament_population_metadata | favorites | 1000 | candidate_only | — | 26.64 / 32.01 |
| tournament_population_metadata | favorites | 500 | candidate_only | — | 21.05 / 22.61 |
| tournament_population_metadata | reviewed | 100 | candidate_only | — | 17.08 / 21.88 |
| tournament_population_metadata | reviewed | 1000 | candidate_only | — | 33.61 / 39.00 |
| tournament_population_metadata | reviewed | 500 | candidate_only | — | 24.80 / 29.32 |
| tournament_population_metadata | tag_all | 100 | candidate_only | — | 23.83 / 33.67 |
| tournament_population_metadata | tag_all | 1000 | candidate_only | — | 32.58 / 35.57 |
| tournament_population_metadata | tag_all | 500 | candidate_only | — | 32.96 / 46.73 |
| tournament_population_metadata | tag_any | 100 | candidate_only | — | 26.87 / 29.53 |
| tournament_population_metadata | tag_any | 1000 | candidate_only | — | 43.07 / 55.63 |
| tournament_population_metadata | tag_any | 500 | candidate_only | — | 38.29 / 46.77 |
| tournament_population_metadata | to_review | 100 | candidate_only | — | 17.61 / 18.78 |
| tournament_population_metadata | to_review | 1000 | candidate_only | — | 33.90 / 37.92 |
| tournament_population_metadata | to_review | 500 | candidate_only | — | 24.63 / 26.32 |
