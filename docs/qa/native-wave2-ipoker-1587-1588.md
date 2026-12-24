# iPoker tournament monetary integrity

## Root cause and reproduction

Grouped amounts were cleaned as decimals and invalid components could be lost. Entry and fee values could then be overwritten by a second parsing path. The summary separately parsed the hero prize as a float, dropping dollar-denominated winnings. Native USD, EUR and points fixtures reproduce these failures.

## Changes

Use a shared Decimal parser for entry components and units. Preserve separate fees, reject conflicting sources and keep points distinct from currency. Use the parsed tournament prize for the hand and summary, preserving unknown values separately from zero. A repeated hand header never adds another tournament prize.

## Regression coverage

`test_ipoker_money_integrity.py` covers grouping, currency, fees, Twister and unknown inputs. `test_ipoker_tournament_winnings.py` exercises native prizes through the summary and disposable SQLite, including reimport and restart. The 11 tournament files contain 458 parsed blocks. Two repeated source game IDs are treated as duplicates.

`test_ipoker_summary_prize_units.py` checks invalid and missing prizes, zero and explicit payout currency in standalone summaries.

The legacy summary tests now reject malformed components and preserve unknown token costs. A total differing from a single entry cannot establish a fee because it may include rebuys. The two Stud display controls assert the corrected 500-cent entry and 50-cent fee before checking the rendered line.

The server roundtrips run through the existing database integration suite on disposable hosted CI services. Local server execution requires the explicit loopback `fpdb_cert` opt-in.

## Validation and limitations

The focused iPoker suite passed 142 tests on macOS with Python 3.11. The temporary Wave 1 integration passed 145 tests. Six real SQL roundtrips passed across SQLite, PostgreSQL 16.16 and MySQL 8.4.13 with both cache modes. The tests cover native results, repeated imports, reconnects, unknown/free/paid identities and rollback. Platform certification remains subject to CI. Existing historical database rows are not rewritten.

## Compatibility and credits

Wave 1 Cash Out, PKO and tournament identity tests are included in the combined run. No PT4 code or data is changed. [Mudr0x](https://github.com/Mudr0x) raised currency handling in [PokeitCo/fpdb-chaz#32](https://github.com/PokeitCo/fpdb-chaz/pull/32). The component loss and USD summary discrepancy were independently reproduced in fpdb-3.

Related issues [#1587](https://github.com/jejellyroll-fr/fpdb-3/issues/1587) and [#1588](https://github.com/jejellyroll-fr/fpdb-3/issues/1588).
