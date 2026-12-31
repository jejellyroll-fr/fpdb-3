# PokerTracker iPoker raise verification

The synthetic export exercises a raise to €66 on the river, a €36 response,
and a €20 return. Each player contributes €100 net. The gross pot is €200,
the rake €4 and the award €196. The action retains its all-in flag with the
marker before or after the amount, and when the marker is omitted.

The reader checks explicit all-in and refund evidence against the chip flow.
Tests also cover action words in player names, a regular raise followed by
a fold, an unknown actor and contradictory evidence. The fixtures are
synthetic and do not require a live PokerTracker database.

## Verification

Source and test commit `ee28cbb4f`. The real importer ran against separate
disposable databases. Each test checks the committed pot, per-player
winnings and profit, action flags, restored cards, identical retry and
conflicting retry. Row counts remain unchanged after both retries.

| Engine | Version | Result |
| --- | --- | --- |
| SQLite | 3.55.0 | Pass |
| PostgreSQL | 16.16 | Pass |
| MySQL | 8.4.13 | Pass |
| MariaDB | 13.1.2 | Pass |

With the disposable server configuration supplied through
`FPDB_W2_SQL_CONFIG` and `FPDB_REQUIRE_REPAIR_SQL=1`,
`python -m pytest -o addopts= -q tests/test_pokertracker_raise_2217.py`
reported 15 passed. The MySQL driver emitted 24 deprecation warnings for
its existing connection arguments. Server tests are skipped without the
disposable configuration.
