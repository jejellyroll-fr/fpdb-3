# PT4 differential audit pipeline

`tools/pt4_audit_pipeline.py` orchestrates safe local audit stages and delegates all counter comparison to the existing PR #1479 comparator (`tools/pt4_differential_audit.py`). The CLI does not implement a second comparator or connect to a user database.

## Offline snapshot run

The supported one-command mode consumes a pre-existing, sanitized PT4 snapshot, a sanitized FPDB row snapshot, and an approved HMAC-to-anonymous-key bridge:

```bash
uv run python tools/pt4_audit_pipeline.py run \
  --pt4-snapshot /secure/path/pt4-snapshot-hmac.csv \
  --fpdb-snapshot /secure/path/fpdb-snapshot.csv \
  --bridge /secure/path/approved-hmac-bridge.csv \
  --output-dir /secure/path/audit-output \
  --metrics three_bet \
  --format json
```

This mode is labelled `offline_snapshot`, records SHA-256 digests, rejects duplicate or unknown identity keys as join findings, and never opens PT4. The `pipeline-provenance.json` output explicitly says that extraction and FPDB import were not run. It cannot describe an old snapshot as a live extraction.

Optionally include a fresh standard-import check in a brand-new disposable SQLite directory:

```bash
uv run python tools/pt4_audit_pipeline.py run \
  --pt4-snapshot /secure/path/pt4-snapshot-hmac.csv \
  --fpdb-snapshot /secure/path/fpdb-snapshot.csv \
  --bridge /secure/path/approved-hmac-bridge.csv \
  --output-dir /secure/path/audit-output \
  --metrics three_bet \
  --import-source /secure/path/immutable-history-corpus \
  --disposable-import-dir /secure/path/private/run-001
```

The import folder must not already exist. The importer runs only against the new local SQLite file. The report compares importer return counters with persisted `Hands`, `HandsPlayers`, and `Files` counts and marks `return_vs_persisted_mismatch` separately. The comparison still uses the supplied pre-existing FPDB snapshot; the provenance names that boundary. This optional check is not a claim that the comparison counters came from the newly imported database.

## Guarded live PT4 run

The live `run --live` mode prompts for the PT4 password with non-echoing `getpass` in a local terminal. It keeps the secret in memory only, checks both read-only transaction gates before application queries, extracts a bounded keyset population and histories, imports them into a new disposable SQLite database, exports persisted counters, rebuilds HudCache, and checks that the HandsPlayers counters remain unchanged. Live mode rejects all pre-existing snapshots and external import paths.

```bash
uv run python tools/pt4_audit_pipeline.py doctor
uv run python tools/pt4_audit_pipeline.py run --live \
  --output-dir "$HOME/Documents/fpdb-audits/live-run-001" \
  --limit 1182 --sites PokerStars,Winamax,iPoker \
  --metrics vpip,pfr,3bet,4bet_plus
```

The output directory must be new. Run `doctor` first to check imports without printing a traceback or local path. For a live request, no-TTY failure occurs before output is created. Do not pass passwords in shell arguments, environment variables, or files.

PT4 generic 4Bet+ counters are exported but explicitly marked uncompared because a compatible row-level mapping has not been certified. PFR is always reported as unsupported in live mode: PT4 derives `cnt_pfr_opp` from an expression instead of storing it, and the action and limit joins that expression needs have not been reviewed. VPIP exports its event flag only, without PT4's opportunity denominator. The extraction manifest, the comparison and the provenance record both limits under `native_metric_status`, and a run that has one ends as `READY_WITH_DOCUMENTED_LIMITATIONS`, never `completed`. The CLI must not imply complete parity when requested metrics are unsupported.

## Stages

- `discover`: inventories a history directory and writes a path-free manifest containing per-file content digests. Treat this manifest as private because per-file digests can correlate source histories.
- `definitions`: copies an already sanitized installed-definitions CSV and records its digest. It does not decode proprietary PT4 resources itself.
- `extract`: validates/copies a pre-existing sanitized snapshot. It never queries PT4.
- `import`: imports source files in original, reversed, or seeded-shuffled order into a fresh disposable SQLite directory and verifies persisted row counts and foreign keys.
- `reconcile`: maps a PT4 HMAC snapshot to opaque anonymous keys through a one-to-one approved bridge. Unknown HMACs remain unmatched; duplicate keys fail closed.
- `compare`: delegates to the existing PR #1479 comparator.
- `investigate`: aggregates a supplied independent action-oracle ledger into coarse reason/action counts without emitting keys.
- `regression`: compares keyset digests and selected counter columns across two or more sanitized snapshots.
- `run`: performs an offline snapshot comparison or the guarded live extraction, fresh import/export and comparison pipeline.
- `doctor`: probes project and optional live-extraction imports and reports exact missing module names with safe remediation. Unexpected import failures expose only the exception type.

Per-file manifests, bridges, raw histories, PT4 IDs, names, credentials, and database files must remain in restricted local paths. Share only aggregate summaries, anonymous comparison outputs, and pipeline provenance.
