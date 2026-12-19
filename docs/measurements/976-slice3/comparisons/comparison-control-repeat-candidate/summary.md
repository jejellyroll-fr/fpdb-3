# Hand Review certification comparison

Baseline: `control_repeat`; candidate: `candidate`.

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
| cash_full_load | all | 100 | -9.69 | -14.71 | match | PASS |
| cash_full_load | all | 1000 | -10.36 | -17.45 | match | PASS |
| cash_full_load | all | 500 | -11.92 | -11.26 | match | PASS |
| cash_full_load | all | 100 | -10.18 | -6.24 | match | PASS |
| cash_full_load | all | 1000 | -12.58 | -15.06 | match | PASS |
| cash_full_load | all | 500 | -12.29 | -12.88 | match | PASS |
| cash_full_load | combined | 100 | -12.86 | -11.97 | match | PASS |
| cash_full_load | favorites | 100 | -10.28 | -21.63 | match | PASS |
| cash_full_load | reviewed | 100 | -6.28 | -6.26 | match | PASS |
| cash_full_load | tag_all | 100 | -12.19 | -16.82 | match | PASS |
| cash_full_load | tag_any | 100 | -6.44 | -5.91 | match | PASS |
| cash_full_load | to_review | 100 | -15.81 | -21.62 | match | PASS |
| cash_population_metadata | all | 100 | -57.31 | -52.35 | match | n/a |
| cash_population_metadata | all | 100 | -40.48 | -43.66 | match | n/a |
| cash_population_metadata | all | 100 | -40.92 | -37.53 | match | n/a |
| cash_population_metadata | all | 1000 | -41.97 | -40.71 | match | n/a |
| cash_population_metadata | all | 1000 | -25.86 | -34.82 | match | n/a |
| cash_population_metadata | all | 1000 | -40.51 | -43.74 | match | n/a |
| cash_population_metadata | all | 500 | -46.54 | -53.99 | match | n/a |
| cash_population_metadata | all | 500 | -34.18 | -32.00 | match | n/a |
| cash_population_metadata | all | 500 | -39.80 | -44.20 | match | n/a |
| cash_population_metadata | combined | 100 | -24.83 | -23.38 | match | n/a |
| cash_population_metadata | combined | 1000 | 12.39 | 6.09 | match | n/a |
| cash_population_metadata | combined | 500 | 1.90 | -0.00 | match | n/a |
| cash_population_metadata | favorites | 100 | -28.99 | -36.30 | match | n/a |
| cash_population_metadata | favorites | 1000 | -26.90 | -30.66 | match | n/a |
| cash_population_metadata | favorites | 500 | -32.79 | -51.84 | match | n/a |
| cash_population_metadata | reviewed | 100 | -43.36 | -69.02 | match | n/a |
| cash_population_metadata | reviewed | 1000 | -24.95 | -46.69 | match | n/a |
| cash_population_metadata | reviewed | 500 | -24.11 | -42.92 | match | n/a |
| cash_population_metadata | tag_all | 100 | -9.12 | 19.54 | match | n/a |
| cash_population_metadata | tag_all | 1000 | -12.39 | -27.22 | match | n/a |
| cash_population_metadata | tag_all | 500 | -0.39 | -14.58 | match | n/a |
| cash_population_metadata | tag_any | 100 | -20.91 | -18.15 | match | n/a |
| cash_population_metadata | tag_any | 1000 | -13.37 | -10.48 | match | n/a |
| cash_population_metadata | tag_any | 500 | -15.80 | -0.16 | match | n/a |
| cash_population_metadata | to_review | 100 | -29.23 | -32.13 | match | n/a |
| cash_population_metadata | to_review | 1000 | -37.20 | -27.34 | match | n/a |
| cash_population_metadata | to_review | 500 | -22.68 | -34.04 | match | n/a |
| tournament_capped_reload | all | 100 | 6.60 | -3.31 | match | n/a |
| tournament_capped_reload | all | 100 | -2.47 | -20.98 | match | n/a |
| tournament_capped_reload | all | 1000 | 4.79 | -4.49 | match | n/a |
| tournament_capped_reload | all | 500 | 1.53 | 1.36 | match | n/a |
| tournament_capped_reload | combined | 100 | 7.55 | 2.33 | match | n/a |
| tournament_capped_reload | favorites | 100 | -13.48 | -10.19 | match | n/a |
| tournament_capped_reload | reviewed | 100 | -6.11 | 0.58 | match | n/a |
| tournament_capped_reload | tag_all | 100 | -1.84 | 1.80 | match | n/a |
| tournament_capped_reload | tag_any | 100 | -6.97 | -10.38 | match | n/a |
| tournament_capped_reload | to_review | 100 | -1.70 | -3.12 | match | n/a |
| tournament_population_metadata | all | 100 | -13.44 | 3.54 | match | n/a |
| tournament_population_metadata | all | 100 | -7.91 | -8.68 | match | n/a |
| tournament_population_metadata | all | 100 | -9.57 | -20.94 | match | n/a |
| tournament_population_metadata | all | 1000 | -8.42 | -6.55 | match | n/a |
| tournament_population_metadata | all | 1000 | -13.57 | -12.52 | match | n/a |
| tournament_population_metadata | all | 1000 | -12.27 | -12.09 | match | n/a |
| tournament_population_metadata | all | 500 | -14.51 | -31.48 | match | n/a |
| tournament_population_metadata | all | 500 | -10.91 | -12.04 | match | n/a |
| tournament_population_metadata | all | 500 | -12.35 | -14.31 | match | n/a |
| tournament_population_metadata | combined | 100 | -12.79 | -12.90 | match | n/a |
| tournament_population_metadata | combined | 1000 | -9.20 | -13.60 | match | n/a |
| tournament_population_metadata | combined | 500 | -8.84 | -12.63 | match | n/a |
| tournament_population_metadata | favorites | 100 | -10.26 | -9.31 | match | n/a |
| tournament_population_metadata | favorites | 1000 | -11.77 | -24.73 | match | n/a |
| tournament_population_metadata | favorites | 500 | -8.11 | -8.41 | match | n/a |
| tournament_population_metadata | reviewed | 100 | -8.57 | -20.28 | match | n/a |
| tournament_population_metadata | reviewed | 1000 | -10.35 | -10.29 | match | n/a |
| tournament_population_metadata | reviewed | 500 | -11.60 | -22.92 | match | n/a |
| tournament_population_metadata | tag_all | 100 | -8.78 | -29.00 | match | n/a |
| tournament_population_metadata | tag_all | 1000 | -11.36 | -11.47 | match | n/a |
| tournament_population_metadata | tag_all | 500 | -12.83 | -30.88 | match | n/a |
| tournament_population_metadata | tag_any | 100 | -7.22 | -2.73 | match | n/a |
| tournament_population_metadata | tag_any | 1000 | -10.82 | -25.46 | match | n/a |
| tournament_population_metadata | tag_any | 500 | -9.68 | -8.35 | match | n/a |
| tournament_population_metadata | to_review | 100 | -11.08 | -7.34 | match | n/a |
| tournament_population_metadata | to_review | 1000 | -10.66 | -9.32 | match | n/a |
| tournament_population_metadata | to_review | 500 | -10.42 | -1.26 | match | n/a |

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
