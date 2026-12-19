# Hand Review certification comparison

Baseline: `baseline`; candidate: `control_repeat`.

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
| cash_full_load | all | 100 | -18.90 | -22.97 | match | PASS |
| cash_full_load | all | 1000 | -24.64 | -26.24 | match | PASS |
| cash_full_load | all | 500 | -26.36 | -28.04 | match | PASS |
| cash_full_load | all | 100 | -30.38 | -26.74 | match | PASS |
| cash_full_load | all | 1000 | -25.81 | -35.32 | match | PASS |
| cash_full_load | all | 500 | -30.11 | -23.30 | match | PASS |
| cash_full_load | combined | 100 | 104.94 | 61.18 | match | FAIL |
| cash_full_load | favorites | 100 | -14.52 | -6.96 | match | PASS |
| cash_full_load | reviewed | 100 | -14.61 | -12.05 | match | PASS |
| cash_full_load | tag_all | 100 | -11.93 | -21.62 | match | PASS |
| cash_full_load | tag_any | 100 | -17.72 | -25.42 | match | PASS |
| cash_full_load | to_review | 100 | -4.97 | 0.57 | match | PASS |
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
| tournament_capped_reload | all | 100 | -33.67 | -31.57 | match | n/a |
| tournament_capped_reload | all | 100 | -29.09 | -24.62 | match | n/a |
| tournament_capped_reload | all | 1000 | -26.21 | -31.62 | match | n/a |
| tournament_capped_reload | all | 500 | -39.14 | -35.49 | match | n/a |
| tournament_population_metadata | all | 100 | -27.73 | 13.32 | match | n/a |
| tournament_population_metadata | all | 100 | -22.05 | -29.19 | match | n/a |
| tournament_population_metadata | all | 100 | -29.04 | -46.23 | match | n/a |
| tournament_population_metadata | all | 1000 | -14.83 | -37.76 | match | n/a |
| tournament_population_metadata | all | 1000 | -21.84 | -33.18 | match | n/a |
| tournament_population_metadata | all | 1000 | -22.88 | -30.65 | match | n/a |
| tournament_population_metadata | all | 500 | -23.28 | -35.46 | match | n/a |
| tournament_population_metadata | all | 500 | -12.67 | -30.97 | match | n/a |
| tournament_population_metadata | all | 500 | -17.63 | -31.60 | match | n/a |

## Workloads without an equivalent baseline

Missing cells are genuinely unavailable, not zero.

| Workload | Filter | Page size | Status | Baseline p50/p95 ms | Candidate p50/p95 ms |
| --- | --- | ---: | --- | ---: | ---: |
| cash_cached_page | all | 100 | baseline_only | 49.74 / 58.72 | — |
| cash_cached_page | all | 100 | baseline_only | 52.21 / 56.83 | — |
| cash_cached_page | all | 100 | baseline_only | 49.80 / 54.28 | — |
| cash_cached_page | all | 1000 | baseline_only | 314.42 / 362.28 | — |
| cash_cached_page | all | 1000 | baseline_only | 297.24 / 333.36 | — |
| cash_cached_page | all | 1000 | baseline_only | 292.77 / 348.84 | — |
| cash_cached_page | all | 500 | baseline_only | 165.49 / 188.26 | — |
| cash_cached_page | all | 500 | baseline_only | 166.59 / 199.06 | — |
| cash_cached_page | all | 500 | baseline_only | 161.44 / 195.87 | — |
| column_legacy | all | 100 | baseline_only | 49.31 / 53.54 | — |
| edit_favorite | all | 1 | baseline_only | 0.77 / 3.12 | — |
| export_csv_legacy | all | 100 | baseline_only | 3.07 / 4.78 | — |
| export_tsv_legacy | all | 100 | baseline_only | 4.27 / 4.50 | — |
| tournament_capped_reload | combined | 100 | candidate_only | — | 28.84 / 42.82 |
| tournament_capped_reload | favorites | 100 | candidate_only | — | 152.08 / 183.54 |
| tournament_capped_reload | reviewed | 100 | candidate_only | — | 155.71 / 187.59 |
| tournament_capped_reload | tag_all | 100 | candidate_only | — | 168.69 / 210.51 |
| tournament_capped_reload | tag_any | 100 | candidate_only | — | 157.20 / 192.88 |
| tournament_capped_reload | to_review | 100 | candidate_only | — | 152.80 / 200.23 |
| tournament_population_metadata | combined | 100 | candidate_only | — | 27.67 / 47.30 |
| tournament_population_metadata | combined | 1000 | candidate_only | — | 27.72 / 29.74 |
| tournament_population_metadata | combined | 500 | candidate_only | — | 27.58 / 27.89 |
| tournament_population_metadata | favorites | 100 | candidate_only | — | 16.51 / 18.73 |
| tournament_population_metadata | favorites | 1000 | candidate_only | — | 24.16 / 24.54 |
| tournament_population_metadata | favorites | 500 | candidate_only | — | 20.02 / 21.91 |
| tournament_population_metadata | reviewed | 100 | candidate_only | — | 16.37 / 18.25 |
| tournament_population_metadata | reviewed | 1000 | candidate_only | — | 30.96 / 33.46 |
| tournament_population_metadata | reviewed | 500 | candidate_only | — | 22.84 / 23.30 |
| tournament_population_metadata | tag_all | 100 | candidate_only | — | 22.61 / 26.57 |
| tournament_population_metadata | tag_all | 1000 | candidate_only | — | 29.81 / 32.31 |
| tournament_population_metadata | tag_all | 500 | candidate_only | — | 30.02 / 33.96 |
| tournament_population_metadata | tag_any | 100 | candidate_only | — | 25.49 / 27.20 |
| tournament_population_metadata | tag_any | 1000 | candidate_only | — | 40.32 / 43.90 |
| tournament_population_metadata | tag_any | 500 | candidate_only | — | 35.09 / 39.31 |
| tournament_population_metadata | to_review | 100 | candidate_only | — | 16.28 / 17.99 |
| tournament_population_metadata | to_review | 1000 | candidate_only | — | 31.61 / 34.94 |
| tournament_population_metadata | to_review | 500 | candidate_only | — | 22.83 / 27.61 |
