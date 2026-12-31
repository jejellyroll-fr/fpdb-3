# Room provenance verification

Baseline `c62d1c0ca` with the synthetic tests in
`tests/test_provenance_matrix_2169.py`. The fixtures are generated locally from
synthetic hands. Room, resolution and eligibility expectations are fixed in the
test matrix. No native customer histories or public example text are included.

## Results

SQLite passed 43 tests across the matrix, room boundaries, admission and
provenance storage suites. The matrix checks stored ownership, player namespace,
HUD notification and cache eligibility, report population, restart, split files,
permutations and rejected declarations. Synthetic PokerNow and Chico declarations
are refused until lossless converted identity storage is available. Leading-zero,
oversized and UUID identifiers are refused by the legacy schema.

PostgreSQL and MariaDB admission tests were run separately in #2240. The full
provenance matrix has not been run on those engines. MySQL 8.4 remains untested.
Financial oracles and native corpus qualification remain separate work.

Run the SQLite suites with

```sh
QT_QPA_PLATFORM=offscreen python -m pytest -o addopts= -q \
  tests/test_provenance_matrix_2169.py \
  tests/test_stars_room_boundaries_2163.py \
  tests/test_atomic_hand_admission_2166.py \
  tests/test_provenance_storage_2164.py
```

## Mutation checks

Each mutation was applied individually in an isolated worktree, tested in a new
Python process and reverted. All ten produced an assertion failure. No mutant
survived or was classified as equivalent in this set.

| Mutation | Detecting test | Observed failure |
| --- | --- | --- |
| Retain previous site on a failed hand | `test_failed_hand_resets_previous_room_identity` | Previous room remained selected |
| Assign PokerBros to COM | `test_parser_order_and_currency_do_not_change_explicit_room` | Wrong room |
| Select room from EUR currency | `test_parser_order_and_currency_do_not_change_explicit_room` | Wrong room |
| Drop the declaration | `test_stored_identity_and_live_eligibility` | Declared room not preserved |
| Treat unknown provenance as eligible | `test_stored_identity_and_live_eligibility` | Unexpected HUD notification |
| Accept a leading-zero ID as numeric | `test_unrepresentable_identifiers_are_never_truncated` | Hand stored |
| Key by numeric ID alone | `test_room_and_public_hero_seat_are_part_of_identity` | Independent hands merged |
| Key by format alone | `test_room_and_public_hero_seat_are_part_of_identity` | Independent hands merged |
| Prepare tournament rows before admission | `test_duplicate_and_conflict_do_not_create_business_rows` | Extra game and tournament rows |
| Carry declaration into the next file | `test_declared_mixed_file_permutations_and_retry` | Undeclared hand became eligible |
