# Winamax preflop HUD controls

The #1447 controls in `tests/test_winamax_native_hud_1447.py` compare
source-labelled player opportunities and outcomes with ordered stored actions,
single and grouped HUD reads, and formatted values. Both cases are repeated
following duplicate import, HUD-cache rebuild and reconnect. A mutation moves
the RFI opportunity and success to the wrong seat while preserving the total.

| Source | Independent observations |
| --- | --- |
| `tests/fixtures/hands/winamax/nlhe_cash.txt` (synthetic) | Button folds, small blind folds, big blind collects the walk. The big blind has no voluntary decision. |
| `regression-test-files/cash/Winamax/Flop/NLHE-5max-play-0.10-0.20-201208.txt` | Button opens, small blind three-bets, big blind folds, button calls. No squeeze occurs. |

The fixture hashes are pinned in the test. The scope covers NLHE preflop
VPIP, PFR, RFI, steal, three-bet, four-bet, squeeze and both limp metrics.
It does not certify other Winamax formats or historical databases.

Run `python -m pytest -q tests/test_winamax_native_hud_1447.py` for SQLite.
For disposable local servers set `FPDB_WINAMAX_HUD_ENGINES` to a comma-separated
subset of `postgresql,mariadb,mysql`. Set `FPDB_WINAMAX_MYSQL_BINARY` to the
MySQL 8.4 `mysqld` path when needed. The test starts and stops its own servers.

Disposable server initialization requires POSIX. Windows runs the SQLite controls and skips the server cases. The three-bet mutation also checks persisted decision IDs and facing-actor attribution at unchanged amounts.
