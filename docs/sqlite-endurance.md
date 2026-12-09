# SQLite multi-table endurance (#969)

`tools/sqlite_endurance.py` replays a multi-table session against a SQLite database with the
application's connection settings (WAL, `synchronous=NORMAL`, `busy_timeout` 60 s) and measures what the
**database layer** does. High hand volume is a stress factor, not a demonstrated cause of corruption, and the
tool is built to test named hypotheses rather than to produce a number.

```bash
python tools/sqlite_endurance.py --tables 24 --hands-per-hour 80 --speedup 60 --duration 60 \
    --prefill-hands 1000000 --burst-every 10 --json run.json
```

## What it models, and what it does not

| Modelled | Not modelled |
| --- | --- |
| one importer connection writing hands, players and a cache upsert in one transaction per batch | parsing, derived statistics, all-in equity, Qt and the HUD's drawing |
| HUD reader threads, each on its own connection (`--hud-connections separate`) or all through the importer's connection under a lock (`shared`) | a second writer or checkpointer: the **WAL-reset race needs two** of them, so this tool cannot reproduce it |
| Poisson arrivals per table, sped up by `--speedup`, with synchronized bursts (`--burst-every`) | power loss and operating-system crashes (they need a fault-injection VFS or a VM) |
| a database that already holds `--prefill-hands` hands, so indexes and the file have their size | real hand diversity: players, gametypes and rows are random and uniform |
| a periodic backup under load (`--backup-every`, needs `db_backup`) | network and synchronized filesystems, unless `--workdir` is put on one |

After every run, with nothing writing, it checks what must hold at any speed: each submitted hand is stored
exactly once, the HandsPlayers and cache totals add up, and `integrity_check` is `ok`. Failing one is an error
(exit 1). The latency goals are the issue's **provisional targets** (import p95 <= 0.5 s, HUD refresh p95 <= 1 s,
no steadily growing backlog), reported as `within_goal` flags: missing one is a finding, not a failure.

## Hypotheses and how each is tested

1. **HUD and importer contending for one database.** Run the same load with `--hud-connections separate` (what the
   application does) and `shared`. The application's own note (`Database.py`) is that sharing one connection across
   threads interleaves execute/fetch pairs and deadlocks the GUI, so `shared` here is the *locked* variant: it measures
   the cost of contention, not the unsafe form.
2. **A database in a synchronized folder (iCloud, Dropbox, OneDrive, Google Drive).** Run once local and once with
   `--workdir` inside such a folder, and compare the correctness checks first, the latencies second. The report records
   the location kind (`db_health.path_category`) so the two reports are not confused. **Not run here.**
3. **Size of the database.** Vary `--prefill-hands` (100k, 1M, 5M, 10M). Larger files slow the HUD's history reads;
   whether they matter for corruption is what the correctness checks are for.
4. **Backups under load.** `--backup-every N` runs `db_backup.backup_database` (verified online backups, #992) while the
   run goes on; a failed or slow backup is reported. **Not run here**, because it needs #992.
5. **The WAL-reset bug and abrupt power loss.** Out of reach of a single-process, single-writer run; see the runtime
   policy in `sqlite-backup-and-recovery.md` and the fault-injection tests.

## Measurements (one machine, synthetic data)

Apple M5, 16 GB, local SSD, Python 3.13.13, SQLite 3.54.1, 30 s of arrivals per row, two HUD threads, a burst of one hand
per table every 10 s, seed 1. `speedup 60` makes 24 tables x 80 hands/hour arrive at 32 hands/s, about 60 times the real
rate of 0.53 hands/s, so these are heavy for the database layer. Every run: no hand lost or duplicated, `integrity_check`
ok, no errors.

| Tables | Stored hands | HUD connections | Arrivals | Import p95 | HUD end-to-end p95 | HUD p99 | Backlog max | Txn lock wait p99 |
| ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 6 | 100 000 | separate | 8 /s | 2.7 ms | 8.7 ms | 19.6 ms | 0 | 0.2 ms |
| 24 | 100 000 | separate | 32 /s | 5.9 ms | 19.6 ms | 35.3 ms | 0 | 0.1 ms |
| 24 | 1 000 000 | separate | 32 /s | 4.9 ms | 152.8 ms | 245.7 ms | 17 | 0.5 ms |
| 24 | 100 000 | shared (locked) | 32 /s | 5.1 ms | 16.5 ms | 32.6 ms | 0 | 1.4 ms |
| 48 | 100 000 | separate | 64 /s | 8.0 ms | 24.9 ms | 59.8 ms | 1 | 0.2 ms |

## What these numbers do and do not say

- In this model the database layer is not the limit: at 60 times the real arrival rate it stays two orders of magnitude
  under the provisional goals and the backlog does not grow. The HUD's history read is the part that grows with the size of
  the database (about 8x between 100k and 1M stored hands). Parsing, equity and Qt are outside the model and the measured
  application latency (`docs/680-hud-live-latency.md`) is where those costs are.
- Nothing here shows that volume corrupts a database, which matches the issue: a corruption is not explained by load
  in a single-writer run. The two most plausible remaining causes are not covered by this tool: the WAL-reset race (two
  writers or checkpointers; fixed in SQLite 3.51.3 and later) and storage that does not honour WAL (network or synchronized
  folders; hypothesis 2).
- **Not measured:** 5M, 10M and 50M stored hands; the issue's target of 24 tables at 80 hands/hour on a 10M-hand
  database; PostgreSQL local and LAN; a synchronized folder; backups under load; Windows and Linux. These are targets,
  not capabilities, until someone runs them. A run of the real target on a 10M-hand file takes a long prefill:
  `--prefill-hands 10000000` writes about 60 million rows first.
