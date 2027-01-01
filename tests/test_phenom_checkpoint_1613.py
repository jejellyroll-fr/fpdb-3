"""Verify atomic checkpoint advancement on disposable databases."""

import os
import sqlite3
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from fpdb_3_legacy import external_identity_migration as migration
from fpdb_3_legacy.external_identity_store import ExternalIdentity, ExternalIdentityStore
from tests.test_external_identity_store_1613 import ENGINES, connection_for
from tests.test_phenom_identity_migration_1613 import seed


@pytest.mark.parametrize("backend", ENGINES)
def test_checkpoint_commits_and_recovers_atomically(backend, monkeypatch):
    with tempfile.TemporaryDirectory(prefix="fpdb-cp-", dir="/tmp" if os.name == "posix" else None) as temporary, \
            connection_for(backend, Path(temporary)) as (connection, _):
        seed(connection, backend)
        store = ExternalIdentityStore(connection, backend)
        migration.install_phenom_checkpoint_table(store)
        migration.install_phenom_checkpoint_table(store)
        args = dict(site_id=1, limit=1, public_db=True)
        first = migration.advance_phenom_checkpoint(store, **args)
        assert first == migration.PhenomBackfillBatch(1, 1, False)
        identity = ExternalIdentity("hand", 1, "phenom-hex12", "0000000000ac", hero_seat=3)
        original = migration.backfill_phenom_cash_batch

        def interrupted(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError("interrupted before checkpoint")

        with monkeypatch.context() as patch:
            patch.setattr(migration, "backfill_phenom_cash_batch", interrupted)
            with pytest.raises(RuntimeError, match="interrupted"):
                migration.advance_phenom_checkpoint(store, **args)
        assert store.lookup(identity) is None
        connection.commit()
        second = migration.advance_phenom_checkpoint(store, **args)
        assert second == migration.PhenomBackfillBatch(2, 1, False)
        with pytest.raises(ValueError, match="database mode"):
            migration.advance_phenom_checkpoint(store, site_id=1, limit=1, public_db=False)
        with pytest.raises(ValueError, match="legacy hand ID"):
            migration.advance_phenom_checkpoint(store, **args)
        cursor = connection.cursor()
        cursor.execute("SELECT lastHandId FROM PhenomIdentityCheckpoints WHERE siteId=1")
        assert cursor.fetchone() == (2,)
        cursor.execute("DELETE FROM Hands WHERE id=6")
        connection.commit()
        cursor.close()
        assert migration.advance_phenom_checkpoint(store, **args) == migration.PhenomBackfillBatch(2, 0, True)
        assert store.lookup(identity) == 2
        connection.commit()
        assert migration.advance_phenom_checkpoint(store, **args) == migration.PhenomBackfillBatch(2, 0, True)


def test_checkpoint_rejects_caller_transaction_and_read_only(tmp_path):
    with connection_for("sqlite", tmp_path) as (connection, _):
        seed(connection, "sqlite")
        store = ExternalIdentityStore(connection, "sqlite")
        migration.install_phenom_checkpoint_table(store)
        connection.execute("UPDATE Hands SET heroSeat=4 WHERE id=1")
        with pytest.raises(ValueError, match="idle dedicated"):
            migration.advance_phenom_checkpoint(store, site_id=1, limit=1, public_db=True)
        with pytest.raises(ValueError, match="idle dedicated"):
            migration.install_phenom_checkpoint_table(store)
        connection.rollback()
        assert connection.execute("SELECT heroSeat FROM Hands WHERE id=1").fetchone() == (2,)
        read_only = ExternalIdentityStore(connection, "sqlite", read_only=True)
        with pytest.raises(ValueError, match="writable"):
            migration.advance_phenom_checkpoint(read_only, site_id=1, limit=1, public_db=True)
        for limit in (0, 1001, True):
            with pytest.raises(ValueError, match="batch options"):
                migration.advance_phenom_checkpoint(store, site_id=1, limit=limit, public_db=True)


def test_concurrent_sqlite_workers_advance_distinct_batches(tmp_path):
    with connection_for("sqlite", tmp_path) as (connection, _):
        seed(connection, "sqlite")
        connection.execute("DELETE FROM Hands WHERE id=6")
        connection.commit()
        migration.install_phenom_checkpoint_table(ExternalIdentityStore(connection, "sqlite"))
    barrier = Barrier(2)

    def advance():
        connection = sqlite3.connect(tmp_path / "identities.sqlite3", timeout=10)
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            store = ExternalIdentityStore(connection, "sqlite")
            barrier.wait(timeout=10)
            return migration.advance_phenom_checkpoint(store, site_id=1, limit=1, public_db=True).last_hand_id
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as workers:
        futures = [workers.submit(advance) for _ in range(2)]
        assert sorted(future.result(timeout=15) for future in futures) == [1, 2]


def test_late_lower_id_requires_full_audit(tmp_path):
    with connection_for("sqlite", tmp_path) as (connection, _):
        seed(connection, "sqlite")
        connection.execute("DELETE FROM Hands WHERE id IN (1, 6)")
        connection.commit()
        store = ExternalIdentityStore(connection, "sqlite")
        migration.install_phenom_checkpoint_table(store)
        args = dict(site_id=1, limit=10, public_db=True)
        assert migration.advance_phenom_checkpoint(store, **args).done
        connection.execute("INSERT INTO Hands VALUES (1, '171', 2, 1)")
        connection.commit()
        assert migration.advance_phenom_checkpoint(store, **args).done
        audit = migration.audit_phenom_cash_batch(store, after_id=0, **args)
        assert audit.done and audit.issues == ((1, "missing_mapping"),)


@pytest.mark.skipif(not hasattr(sqlite3, "LEGACY_TRANSACTION_CONTROL"), reason="SQLite autocommit requires Python 3.12")
def test_sqlite_autocommit_mode_commits_and_rolls_back(tmp_path, monkeypatch):
    connection = sqlite3.connect(tmp_path / "autocommit.sqlite3", autocommit=True)
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        seed(connection, "sqlite")
        store = ExternalIdentityStore(connection, "sqlite")
        migration.install_phenom_checkpoint_table(store)
        args = dict(site_id=1, limit=1, public_db=True)
        assert migration.advance_phenom_checkpoint(store, **args).last_hand_id == 1
        assert not connection.in_transaction
        original = migration.backfill_phenom_cash_batch

        def interrupted(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError("interrupted")

        with monkeypatch.context() as patch:
            patch.setattr(migration, "backfill_phenom_cash_batch", interrupted)
            with pytest.raises(RuntimeError, match="interrupted"):
                migration.advance_phenom_checkpoint(store, **args)
        assert not connection.in_transaction
        assert migration.advance_phenom_checkpoint(store, **args).last_hand_id == 2
        with sqlite3.connect(tmp_path / "autocommit.sqlite3") as reader:
            assert reader.execute("SELECT lastHandId FROM PhenomIdentityCheckpoints").fetchone() == (2,)
    finally:
        connection.close()
