# #680 — Local-first design (HUD reads an embedded SQLite on the playing machine, async push to the LAN server)

Trigger: the reporter's `FPDB_LATENCY_PROFILE` report shows LAN RTT > ~2-3 ms.
Measured justification (same dataset, 8 tables, after R4): PostgreSQL over a
simulated 3 ms RTT costs **322-331 ms p50 per HUD refresh round** at 8 tables
(`tools/benchmark_hud_live.py --simulate-rtt-ms 3`, 413-617 round trips per 5
rounds), while the same workload on local SQLite costs **16-43 ms p50** — an 8-20x gap that grows
linearly with RTT and table count (each statement pays one RTT).

## Current flow vs local-first

```
TODAY:  PokerStars -> auto-import --write--> DB on LAN server --ZMQ hand id--> HUD --read--> LAN DB (1 RTT/statement)
LOCAL-FIRST: auto-import --write--> local SQLite (0 RTT) --mark--> outbox --async push--> LAN server (source of truth)
             HUD --read--> local SQLite (0 RTT)
```

The HUD process needs **no change**: it already reads whatever database the
config points at. Pointing the HUD's config at the local SQLite file is the
whole client-side change. The new part is the import side and the sync worker.

## Components

1. **Local database**: an embedded SQLite file on the playing machine, schema
   identical to today's (`recreate_tables`), written by the auto-import
   process exactly as now (same Importer, same transactions, same HudCache).
2. **Outbox** (`fpdb_sync_outbox`, created by `LocalFirstSync`): one row per
   locally imported hand — `local_hand_id, server_hand_id, pushed, pushed_at`.
   Hand-history imports, PHH imports and native capture write the outbox row
   on the same SQLite connection and in the same transaction as the hand.
   A hand stored by another path is caught by **reconciliation** (#684): when the
   worker starts, then every 15 polls, every local hand stored since the outbox
   began gets an outbox row. Hands at or below a floor are left out, so hands
   stored before local-first was turned on are never pushed by surprise. The
   floor is recorded once, when a worker first opens the local file (just below
   the oldest outbox row, else the newest hand), and kept in `fpdb_sync_state`,
   so a hand committed just before a crash is still above it after a restart.
   Each worker's first pass starts at the floor; later passes start 1,000 ids
   below the newest hand they saw, for an import that commits a lower id late.
3. **`LocalFirstSync`** (`fpdb_3_legacy/local_first_sync.py`, POC shipped in
   this PR): daemon thread, polls the outbox every `poll_s`, pushes batches of
   `batch_size` hands in one server transaction. Idempotent: dedup on the
   server by the unique `(siteHandNo, gametypeId)` index on Hands, plus `heroSeat`
   in public-database mode; referentials
   deduped by their natural keys (Sites.name, Players.(name,siteId), Files.file,
   Gametypes by every column, stakes and currency included). `Hands.sessionId`
   is left NULL on the server (see the caches below). The server assigns hand ids; the mapping
   `local_hand_id -> server_hand_id` is stored in the outbox. Boolean columns
   are cast per server dialect (SQLite 0/1 -> PG boolean). Failures roll back
   the batch and retry on the next poll; the outbox persists across restarts.
4. **Referentials pushed first** (Sites, Players, Files, Gametypes, then
   TourneyTypes), only the rows a batch's hands reference, so the server's
   foreign keys hold at a cost that does not grow with the local history.

## Tables to sync (production list)

Referentials: Sites, Players, Gametypes, Files, TourneyTypes.
Facts per hand: Hands, HandsPlayers, HandsActions, HandsPots, HandsStove,
HandsShowdown, HandsCashout, Boards, BoardFeatures, HandsSituations, HandStates,
Tourneys and TourneysPlayers. New server hands receive these rows in the same
batch transaction. An already-present server hand is left unchanged, so this
does not backfill facts missing from earlier pushes. Caches (HudCache, CardsCache, PositionsCache, Sessions, SessionsCache,
TourneysCache) are **recomputed server-side** from the pushed facts, never
pushed — avoids counter-merge conflicts. `LocalFirstSync` runs the server's own
`storeHudCache` for each new hand, in the batch's transaction. The other caches
are not computed on ingest yet: on the server they stay out of date until a
cache rebuild.

## Conflict and consistency rules

* The server is the source of truth. A hand already there (same siteHandNo +
  gametypeId) is not re-inserted; the existing server id is recorded in the
  outbox (that is also how a re-imported file dedups).
* Two machines importing the same hand: both push, the server keeps the first,
  both outboxes record the same server id. No conflict.
* The HUD on the playing machine always reads its local file: it sees its own
  hands immediately (0 RTT), other machines' hands appear when their owners'
  sync pushes them (eventual consistency, seconds on a LAN).
* Reports/other tools keep reading the server database, unchanged.

Tournaments: `TourneyTypes` are deduped by every column, like `Gametypes`. A
batch pushes only the `Tourneys` (by `siteTourneyNo` + type) and
`TourneysPlayers` (by tourney + player + entry) its hands reference, with
`Tourneys.sessionId` left NULL. A row the server already has is never updated:
another machine may have imported a result this one does not know.

Not synced yet, because the outbox only carries hands:

* Results imported after a tournament's hands were pushed (rank, winnings,
  prize pool from a summary file) stay local.
* A tourney re-typed locally by a later summary gets a second `Tourneys` row on
  the server if more of its hands are pushed afterwards.

Hands stored outside `Importer` (the HTTP capture, the SwC live capture) are
queued by the reconciliation pass that follows, as long as a sync worker runs
for that local file (an Auto Import or Bulk Import in local-first mode).

## Metrics to watch (extend latency_profile if needed)

`sync_outbox_pending` (gauge), `sync_push_batch` (duration p50/p95/p99),
`sync_push_errors` (counter), `sync_outbox_reconciled` (counter: hands queued
without a mark), plus the existing `hud_queue_wait` should collapse
to ~0 on the playing machine.

## Risks / costs

* Local SQLite grows on the playing machine: prune synced hands periodically
  (keep the outbox row, drop the fact rows older than N days) or keep all —
  SQLite handles millions of rows fine locally.
* If the server is unreachable, the outbox grows and the local DB keeps
  serving the HUD — that is the point; push resumes when the LAN is back.
* Multi-machine play on the *same* tables needs the server as arbiter (as
  above); single-machine play (the reported case) is trivially consistent.

## Status in this PR (wired, off by default)

* `fpdb_3_legacy/local_first_sync.py` + `tests/test_local_first_sync.py`:
  push from local SQLite to a server SQLite file and to a **live PostgreSQL
  18.3** (integration-marked), covering referentials, FK-safe insert order,
  boolean casts, dedup/idempotence and the id mapping. Tournament hands are also
  pushed to live PostgreSQL and MariaDB.
* **Config switch**: `local_first="1"` + `local_path="..."` on the `<database>`
  node (shipped in HUD_config.xml.example, default `0`). When on,
  `get_db_parameters()` returns the local SQLite params (HUD and importer read
  it, 0 RTT) and `get_server_db_parameters()` returns the server params used by
  the push.
* **Outbox hook**: `Importer._mark_outbox()` registers `database.hids` after
  every successfully imported file, in the import process. A PHH file commits
  hand by hand, so each of its hands is registered right after its commit.
* **Lifecycle**: one sync thread per local database in a process, started by
  the first `Importer` and stopped when the last one closes. Two processes
  importing into the same local file each run their own.
* **Metrics** (in the `FPDB_LATENCY_PROFILE` report): `sync_outbox_pending`
  (gauge), `sync_push_batch` (p50/p95/p99), `sync_push_errors` (counter); plus
  `hud_queue_wait`, which should collapse on the playing machine.

Activation rule: turn `local_first="1"` on only when the reporter's latency
report shows LAN RTT > ~2-3 ms (see the simulated-RTT numbers above).
