# PokerStars tournament pot storage review

The comparison used SQLite and the repository tournament fixtures under
`regression-test-files/tour/Stars/Flop`. It selected PokerStars NLHE
tournament headers from the `*.txt` files. The same source bytes and selection
were used for both revisions.

| Revision | Commit |
| --- | --- |
| Before | `fa4cdc72160a865b5036215d924f635c2fb4b75b` |
| After | `66c5c40cd8fad1c83f3981d67d502346c30d8792` |

The source digest was
`34b4f6de5edb9c03a6860c1018fe8a9e7b6352609657cc7cc45f16d4fcd1f667`.
Of 740 selected hands, 728 had captured chip evidence and 12 had insufficient
evidence. None were classified conflicting or unsupported within this selection.

| Measurement | Before | After |
| --- | ---: | ---: |
| Accepted hands | 738 | 738 |
| Partial hands | 2 | 2 |
| Stored player rows | 5,796 | 5,796 |
| Stored pot rows | 0 | 90 |
| Hands with stored pot rows | 0 | 38 |
| Nonzero rake on new pot rows | 0 | 0 |
| Duplicate hands on second import | 738 | 738 |

The accepted hand IDs, final pot values, and every seat’s profit, winnings and
rake were unchanged. The new pot rows retain the explicit source layers.
The second import left the measured snapshots unchanged on both revisions.

The historical absence of per-pot rows is recorded by the before revision.
The new storage path requires matching source and parsed ledgers, explicit
multiple pot identities and zero rake. Other formats and historical
database-only reconstructions remain outside this comparison.

## Reproduce

Run the following from each pinned checkout, using the same Python environment.
Use the review script from this PR for both runs. It creates a disposable
database and emits the input digest, evidence counts, import counts and
snapshots as JSON. The snapshots contain fixture player names.

```sh
PYTHONPATH="$PWD" python /path/to/review_stars_tournament_storage.py > /tmp/before.json
# Run in the after checkout with the output redirected to /tmp/after.json.
```

Compare the `hands` and `players` snapshots for equality and compare `pots`
by hand, pot and player. Check `duplicate_unchanged` in both results.

## Database-only reconstruction follow-up

Starting at `d411e49697868dbda073d8b995edc9d18e09076c`, the follow-up
restores explicitly stored zero-rake, single-board multi-pot rows when their
per-player totals match the loaded awards. It never derives missing layers
from cards or aggregate winnings. Duplicate, inconsistent and unsupported rows
are rejected for reconstruction. The restored rows remain database evidence;
they do not independently certify the original hand history.

Run `python -m pytest -q tests/test_stars_pot_rebuild_1612.py` for SQLite.
The optional disposable PostgreSQL, MariaDB and MySQL tests use
`FPDB_STARS_POTS_ENGINES=postgresql,mariadb,mysql` and
`FPDB_STARS_POTS_MYSQL_BINARY=/path/to/mysqld` with `-m integration`.
The fixture verifies exact stored amounts and rejects a mutated SQL award.
