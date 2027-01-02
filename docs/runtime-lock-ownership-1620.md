# Desktop global lock ownership

Audit base `f2491a0f6`. The global import/maintenance lock is separate from the
HUD singleton and database transaction locks. This inventory covers the paths
examined for #1620. It is not a certification of all CLI or headless paths.

| Operation | Lifetime and release | Compatibility / evidence |
| --- | --- | --- |
| [Desktop maintenance](../fpdb_3_legacy/fpdb.pyw) | `obtain_global_lock` precedes each maintenance dialog operation. Its `finally` releases the lock on database errors. | Competes with imports and other maintenance. `test_maintenance_lock.py` covers recreate, cache, index and repair failures. |
| [Bulk import](../fpdb_3_legacy/GuiBulkImport.py) | `load_clicked` acquires before setup and worker launch. A failed launch releases immediately. A per-import lease and queued Qt relay reject stale results. Completion and error release the lease even if a UI update fails. Closing after worker exit releases the lease while a still-running worker is adopted. | A busy lock refuses the import. `test_import_detached_lock_1620.py` covers failed launch, detached close failure, queued stale results and close after worker exit. |
| [Auto import](../fpdb_3_legacy/GuiAutoImport.py) | Start acquires a session lease. Stop polls with that lease, waits for the worker and finalizes. Closing during a pending Stop cancels the poll and adopts an overrunning worker. Headless setup is also covered by cleanup. | Competes with bulk import and maintenance. `test_gui_importer_tab_cleanup.py` covers tab shutdown; `test_import_detached_lock_1620.py` covers detached close failure. |
| [Bulk CLI](../fpdb_3_legacy/GuiBulkImport.py) | `main` acquires before optional table recreation or importer construction. A `finally` closes the importer and releases the lock, including on failure. | Refuses while another writer owns the lock. `test_bulk_cli_lock_1620.py` checks busy, success and failure paths without opening a database. |
| [Headless Auto Import](../fpdb_3_legacy/GuiAutoImport.py) | `run_headless` acquires for the loop, including setup and final cleanup. | Refuses a busy lock. `test_import_detached_lock_1620.py` checks setup failure. |
| [Detached cleanup](../fpdb_3_legacy/Importer.py) | The reaper removes the completed worker before invoking its cleanup. Cleanup releases the lock even if closing the importer fails. | `test_import_detached_lock_1620.py` checks refusal while the worker runs and a subsequent acquisition after cleanup. Reaping twice does not release the second owner's lock. |

The focused tests use disposable lock names and owner files or mocked databases. The distinct-object
lock lifecycle is covered by `test_native_posix_lock_lifecycle.py`. A full
Cross-platform shutdown checks and the wider CLI/headless inventory remain open under #1620. No PT4 campaign paths
were exercised.

`test_delayed_auto_stop_cannot_release_a_later_acquisition` drives the actual
deferred stop handler after the shared lock has been acquired for a second
session. The old lease cannot release the new owner, its owner note remains
intact, and an independent contender is refused until the new lease ends.

Repeated shutdown requests for an adopted worker retain the first cleanup.
This preserves resources already detached from the tab, including the owned
HUD pipe. The regression test
`test_repeated_auto_shutdown_keeps_first_detached_resources` exercises two
shutdown requests before worker completion and checks a single cleanup.

`test_maintenance_lock_lifecycle` exercises all seven desktop maintenance
dialogs with a real, uniquely named lock. A busy import retains its owner
note and no database method runs. Cancellation performs no writes. Confirmed
operations hold the lock during the write and release it for an independent
contender afterward. The dialogs and database writes use test doubles.

`test_maintenance_real_write_1620.py` drives the raise-count repair against a
disposable SQLite database. A second process is refused during the repair,
then acquires and releases the lock repeatedly after an injected database
failure. The repair succeeds on retry and a further run makes no changes.
This covers one real repair on the tested platform, with the dialog response
simulated. The other maintenance writes and long-running endurance remain open.
`test_cache_write_failure_releases_lock_and_retry_rebuilds` additionally runs
the desktop HUD cache maintenance handler against a disposable SQLite database
with imported synthetic hands and a separate POSIX lock contender process.
The test checks busy refusal, rollback after an actual cache insert, preserved
cache rows, and five successful retries with ownership released after each run.
The confirmation dialog is stubbed. Windows locking and other maintenance
writers remain outside this particular integration test.

`test_raise_repair_rolls_back_and_releases_owner` drives the desktop raise-count
repair against synthetic SQLite hands. A separate POSIX process checks refusal
and ownership. A failed commit rolls back the repair, a retry succeeds, and
the no-op path releases the lock. The confirmation dialog is stubbed.

`test_index_maintenance_refuses_contention_and_retries` also exercises the
desktop index rebuild, vacuum and analyze on a disposable SQLite database.
A separate POSIX process checks ownership during maintenance. An injected
failure after vacuum releases the lock, preserves hand rows and indexes, and
allows three successful retries. The confirmation dialog is stubbed. Windows
and other database backends remain unverified for this scenario.
