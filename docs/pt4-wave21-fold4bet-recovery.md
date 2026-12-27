# Synthetic Fold-to-4-bet recovery checks

`tests/test_wave21_fold4bet_recovery.py` uses the PokerStars parser and importer
with the synthetic #1450 histories from `tests/test_issue_1450_five_bet_level.py`.
It covers the ordinary and all-in five-bet cases and a side-pot control.
All databases are disposable SQLite files. No PT4 connection is made.

The current import is checked against stored player flags, complete HUD and
position caches, the HUD read paths and `f4b_opp_0` / `f4b_0`. A reverse-order
import and a duplicate import check metadata and stored rows. Each cache is
corrupted separately and rebuilt, with every HandsPlayers column checked for
changes. Session caching is enabled because PositionsCache uses session periods.

The historical test additionally imports with an isolated source archive of
`3b7ad2cdb728082fb03daac8055affb1828f741d`. It leaves the original database
untouched, rebuilds caches on a copy, and compares with a fresh current import.
It checks hashes of the historical parser, importer and preflop statistics
module. Without `FPDB_W21_BASELINE_ROOT` this test is skipped. Supply the complete
historical source tree for the remaining dependencies. Use a private temporary
directory and a disposable Python environment with the repository dependencies.

From the current checkout, after extracting the pinned source into a private
directory named by `FPDB_W21_BASELINE_ROOT`, run

```sh
python -m pytest -q -p no:cacheprovider --basetemp "$WAVE21_PRIVATE/pytest" tests/test_wave21_fold4bet_recovery.py
```

The historical import retains the old misattribution after cache rebuilding.
The fresh import removes the false Fold-to-4-bet flags for the two five-bet
histories while preserving the legitimate side-pot control. The separate
stored-flag mutation confirms that cache rebuilding cannot repair stored flags.
This does not certify PT4 parity or run the #1442 Walk and Blind repairs.
