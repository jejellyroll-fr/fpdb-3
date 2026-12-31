# PokerNow CSV import

Bulk Import recognizes offline No Limit Texas Hold'em CSV exports with
`entry` and optional `at` and `order` columns. Keep the original
`poker_now_log_pgl-<session-id>.csv` filename so the importer can scope
hand and player identifiers to the source session. The Python converter also
accepts an explicit `session_key` for renamed files.

Only hands with an explicit timezone-aware start time and a balanced chip
ledger are stored. One-column logs without timestamps are diagnosed as
incomplete for import. No file modification time is used. Ambiguous IDs,
unsupported blinds, incomplete showdowns and amounts beyond hundredth-chip
precision are rejected. No network access or live HUD is required.

The database stores session-scoped pseudonyms and play-money chips. The
10-seat maximum is a storage default because CSV snapshots only show
occupied seats. Original player account IDs and chat are not stored in hand
records. A source-session ID is required to reproduce the same identities
on a repeated import.
