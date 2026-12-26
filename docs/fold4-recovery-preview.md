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
batch also prevent a candidate.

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
