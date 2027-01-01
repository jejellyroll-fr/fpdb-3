# Runtime import lock ownership

The shared desktop `fpdb_global_lock` serializes import and maintenance
operations. The HUD instance lock and database transaction locks are separate.
Read-only queries may run concurrently subject to the database's own rules.
The following inventory covers the paths examined in this change.

| Operation | Acquisition and lifetime | Release and refusal |
| --- | --- | --- |
| [Auto Import](../../fpdb_3_legacy/GuiAutoImport.py) | UI acquires before startup and retains the lease while a worker runs. | Busy start is refused. Stop waits for the worker or adopts its cleanup. Failed early HUD setup follows the same stop path. |
| [Bulk Import](../../fpdb_3_legacy/GuiBulkImport.py) | UI acquires before worker setup. | Busy start is refused. Launch failure releases the lease. A result relay and detached cleanup retain the original lease. |
| [Tracker migration](../../fpdb_3_legacy/GuiTrackerMigration.py) | Wizard acquires a lease before configuring and starting its worker. A result relay identifies the operation that started it. | Busy start is refused. Setup failure releases the lease. Closing is refused while the worker is running. A queued result from an earlier operation cannot release a later lease. |
| [Desktop maintenance](../../fpdb_3_legacy/fpdb.pyw) | Recreate, HUD cache, analytics, indexes and repair dialogs acquire before work. | Successful acquisitions are released by the corresponding cleanup paths. |
| [Bulk CLI](../../fpdb_3_legacy/GuiBulkImport.py) and [Auto Import CLI](../../fpdb_3_legacy/GuiAutoImport.py) | Each process acquires the named lock for its import session. | Busy starts are refused. Session cleanup releases the lock on exit. |

The focused regression suite is
`tests/test_gui_importer_tab_cleanup.py`,
`tests/qt/test_tracker_migration_wizard.py` and
`tests/test_maintenance_lock.py`. It covers early startup failures,
deferred worker cleanup, busy refusal and maintenance exclusion.
The tracker wizard tests also exercise retry, attempts to accept while
its worker is active, and a queued result delivered after a second acquisition.
The last test uses a separate contender and checks the owner note.

This inventory does not exercise production databases, PT4 campaigns or
native multi-process shutdown on every platform. Those remain separate
endurance checks under #969.
