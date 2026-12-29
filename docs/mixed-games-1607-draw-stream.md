# Draw Research incremental reports

`open_draw_research` builds an aggregate report and a temporary, private
SQLite spool of detail rows. The caller owns the snapshot through a context
manager. The browser uses the same snapshot for rates, pairwise pages and
decision drill-downs. The existing `run_draw_advantage_research` API remains
available for callers that explicitly need the complete report.

```python
from fpdb_3_legacy.research_draw_stream import open_draw_research

with open_draw_research(db, {"game": ["27_3draw"]}, batch_size=128) as study:
    rates = study.summary.rates
    page = study.page("decisions", 127, selection={"metric": "fold_vs_pat"})
    while page.next_cursor is not None:
        page = study.page("decisions", 127, page.next_cursor,
                          selection={"metric": "fold_vs_pat"})
    # Export all matching rows, regardless of the current page.
    with open("draw.jsonl", "w", encoding="utf-8") as output:
        study.export_jsonl("decisions", output)
```

The selection is paged by database hand key. All selected actions for a hand
are kept together and the complete hand is reconstructed once. Only selected
decisions enter the counts. Integer counts are merged before rates and sample
thresholds are calculated. Pairwise cells retain separate identities from
decision-level comparisons.

The snapshot contains the rows observed during construction. It remains
readable after a source reimport or cache rebuild. Cursors include the snapshot
identity, content revision, detail kind and selection. They cannot be reused
for another snapshot or filter. During construction, SQLite uses a read savepoint and server workers use a
repeatable-read, read-only transaction. Selection and hand reconstruction read
the same database snapshot. The transaction ends before the spool is exposed.
A custom server loader must use an explicitly supplied worker connection;
passing one with a direct server database is refused.

The spool grows with the number of detail rows and is removed on context exit,
including cancellation and errors. The summary retains aggregate groups.
Application memory depends on batch size, the largest hand, aggregate groups
and requested page size. Calling `materialize()` explicitly loads the full
report. `instrumentation` reports buffered hands, selected decisions in the
largest hand, detail rows in the largest hand, spool bytes and process lifetime
peak RSS where the platform exposes it. RSS is not a per-study allocation
measurement. Large-scale timing and memory characterization belongs to #1608.

The tests compare complete reports, filtered populations, page sizes 1, 2 and
127, reimport/rebuild behavior, cursor rejection, cancellation, retained hand
objects and full JSONL export. The opt-in SQL parity suite exercises SQLite,
PostgreSQL and MySQL using disposable databases.

The opt-in `tests/test_draw_snapshot_sql.py` checks concurrent committed
updates and transaction release on the guarded PostgreSQL and MySQL backends.
The SQLite test covers a write during hand reconstruction.

The guarded `test_draw_research_disposable_sql_parity` also compares the
streamed and direct reports after import on each enabled backend. The
concurrent-read tests and this parity test passed locally on PostgreSQL 16
and MariaDB 13, with disposable loopback databases. Oracle MySQL remains
subject to its separate CI run.
