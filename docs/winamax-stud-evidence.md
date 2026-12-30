# Winamax Stud source evidence

The optional `WinamaxStudEvidence` table retains source award lines, seat
contributions, and the independently established final-fold ledger. Amounts
are integer euro cents. The source digest uses normalized line endings and
excludes trailing newlines. Player names and cards are not stored in the
evidence payload.

New databases include the table. Existing databases are left unchanged.
An operator may explicitly provision the optional table with
`schema_statement` from `fpdb_3_legacy.winamax_stud_evidence_store` using
the appropriate backend and an authorized connection. Provisioning is
idempotent. No historical hands are backfilled. Without the table or original
source, component attribution remains unavailable.

The source's HI and LO labels do not establish which component includes an
uncalled wager. A reconciled fold therefore has an unknown component
allocation and is excluded from showdown statistics. The economic award and
the return are recorded once each. The native lines remain available for
audit.

The table can be removed explicitly to roll back the storage extension.
Removing it discards only the optional evidence, so retain an authorized
backup if that evidence is needed. The hand ledger and profits are unchanged.
