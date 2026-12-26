# Experimental Fold-to-4Bet recovery preview

`tools.fold4_recovery_preview` compares evidence from two independent normal
FPDB imports of the same complete source. The demonstrated revision pair is
pinned in the module. It produces a read-only classification and a digest of
the supplied evidence. It opens no database and performs no repair.

The caller must establish the provenance of each import, the source hash,
site and player identity, completeness of the ordered preflop actions, and
the canonical action format. Include forced bets, actor, action, amounts and
all-in state. The adapter compares these facts; it cannot establish that the
caller supplied genuine imports. A missing or ambiguous identity, changed
source, unsupported action format, incomplete trace, invalid flag or untested
revision pair prevents a recalculation candidate. Duplicate identities in a
batch also prevent a candidate. The batch result records duplicate and extra identities and binds all supplied evidence in its digest.

`HEALTHY` refers only to the stored Fold-to-4Bet flags compared with the
fresh replay. A cache is verified only when a separate comparison supplies
that evidence. `CACHE_ONLY` requires matching stored flags and a separately
observed cache difference. `RECALCULABLE_ON_COPY` identifies a candidate for
further verification of the demonstrated spurious opportunity. It does not
prove the legal decision independently and does not authorize a write.

A source fingerprint is useful only when linked to the actual imported
history. Without that link, obtain complete original histories and import
them into a separate disposable database. Do not overwrite the original
database. No production repair, transaction, backup or locking guarantee is
provided by this adapter.

Run the unit tests with

```sh
python -m pytest -q tests/test_wave21_fold4_preview.py
```

## Synthetic source controls

The parser test uses the existing #1450 synthetic histories. The source
fingerprints and expected chance/done changes are listed below. The historical
ledger is checked by the separate historical-import recovery test when the
pinned parent source is available.

| Synthetic hand | SHA-256 | Expected changes |
|---|---|---|
| 99000000145 | 3e35ddbe78c4627cc8b032be056680025b9749ce3bfecd52b7b560465116d093 | BTN and SB, 1/1 to 0/0 |
| 99000000147 | 1eb8314b4d1753003a74f452399aee0298d4fe18fb517e88fa4e15df7bfffbe7 | BTN and SB, 1/1 to 0/0 |
| 99000000146 | 1a3fd2b63b64cdf606bb718246be4bc6473358add515dde739b4d3e28451de6a | Side-pot control, no change |

The test replays the source with the current parser and statistics calculator.
The historical values supplied to this adapter are the explicit ledger above.
To verify those values against persisted historical rows, run the recovery
test with the pinned baseline source as described in the recovery test
documentation when available. The adapter does not independently replay rules.
