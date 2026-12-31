"""Exercise the explicit Phenom backfill on disposable databases."""

import os
import tempfile
from dataclasses import replace
from pathlib import Path

import pytest

from fpdb_3_legacy.external_identity_migration import PhenomBackfillBatch, backfill_phenom_cash_batch
from fpdb_3_legacy.external_identity_store import ExternalIdentity, ExternalIdentityStore, schema_statements
from tests.test_external_identity_store_1613 import ENGINES, connection_for


def seed(connection, backend):
    cursor = connection.cursor()
    cursor.execute("CREATE TABLE Sites (id INTEGER PRIMARY KEY, name VARCHAR(64))")
    cursor.execute("CREATE TABLE Gametypes (id INTEGER PRIMARY KEY, siteId INTEGER, type VARCHAR(16),"
                   " category VARCHAR(32), limitType VARCHAR(8), base VARCHAR(16))")
    if backend in ("mysql", "mariadb"):
        cursor.execute("CREATE TABLE Hands (id BIGINT UNSIGNED PRIMARY KEY, siteHandNo VARCHAR(64), heroSeat INTEGER, gametypeId INTEGER)")
        cursor.execute("CREATE TABLE Tourneys (id INT UNSIGNED PRIMARY KEY)")
    else:
        cursor.execute("CREATE TABLE Hands (id BIGINT PRIMARY KEY, siteHandNo VARCHAR(64), heroSeat INTEGER, gametypeId INTEGER)")
        cursor.execute("CREATE TABLE Tourneys (id INTEGER PRIMARY KEY)")
    for sql in schema_statements(backend):
        cursor.execute(sql)
    cursor.execute("INSERT INTO Sites VALUES (1, 'Phenom'), (2, 'Other')")
    cursor.execute("INSERT INTO Gametypes VALUES (1, 1, 'ring', '27_3draw', 'fl', 'draw'),"
                   " (2, 2, 'ring', '27_3draw', 'fl', 'draw'), (3, 1, 'tour', '27_3draw', 'fl', 'draw'),"
                   " (4, 1, 'ring', 'a5_3draw', 'fl', 'draw'), (5, 1, 'ring', '27_3draw', 'fl', 'hold')")
    cursor.execute("INSERT INTO Hands VALUES (1, '171', 2, 1), (2, '172', 3, 1),"
                   " (3, '173', 4, 2), (4, '174', 5, 3), (5, '175', 6, 4), (6, 'invalid', 2, 1), (7, '176', 2, 5)")
    connection.commit()
    cursor.close()


@pytest.mark.parametrize("backend", ENGINES)
def test_backfill_is_bounded_resumable_and_scoped(backend):
    # Unix socket paths have a short OS limit, especially on macOS.
    with tempfile.TemporaryDirectory(prefix="fpdb-id-", dir="/tmp" if os.name == "posix" else None) as temporary, \
            connection_for(backend, Path(temporary)) as (connection, _):
        seed(connection, backend)
        store = ExternalIdentityStore(connection, backend)
        args = dict(site_id=1, limit=1, public_db=True)
        first = backfill_phenom_cash_batch(store, after_id=0, **args)
        assert first == PhenomBackfillBatch(1, 1, False)
        connection.commit()  # The caller persists this checkpoint in the same transaction.
        second = backfill_phenom_cash_batch(store, after_id=first.last_hand_id, **args)
        assert second == PhenomBackfillBatch(2, 1, False)
        connection.rollback()  # Simulate interruption before the next checkpoint.
        identity = ExternalIdentity("hand", 1, "phenom-hex12", "0000000000ac", hero_seat=3, derived=True)
        assert store.lookup(identity) is None
        assert backfill_phenom_cash_batch(store, after_id=1, **args) == second
        connection.commit()
        assert store.lookup(identity) == 2
        assert store.lookup(ExternalIdentity("hand", 1, "phenom-hex12", "0000000000ab", hero_seat=2)) == 1
        # Invalid legacy values abort the next batch without changing prior mappings.
        with pytest.raises(ValueError, match="legacy hand ID"):
            backfill_phenom_cash_batch(store, after_id=2, **args)
        connection.rollback()
        assert store.lookup(identity) == 2
        # Replaying a committed batch is idempotent.
        assert backfill_phenom_cash_batch(store, after_id=0, **args) == first
        connection.commit()
        with pytest.raises(ValueError, match="exact Phenom site"):
            backfill_phenom_cash_batch(store, site_id=2, after_id=0, limit=1, public_db=False)


def test_private_database_uses_no_hero_seat(tmp_path):
    with connection_for("sqlite", tmp_path) as (connection, _):
        seed(connection, "sqlite")
        store = ExternalIdentityStore(connection, "sqlite")
        backfill_phenom_cash_batch(store, site_id=1, after_id=0, limit=1, public_db=False)
        connection.commit()
        assert store.lookup(ExternalIdentity("hand", 1, "phenom-hex12", "0000000000ab")) == 1
        assert store.lookup(ExternalIdentity("hand", 1, "phenom-hex12", "0000000000ab", hero_seat=2)) is None


def test_failed_batch_rolls_back_all_bindings(tmp_path):
    with connection_for("sqlite", tmp_path) as (connection, _):
        seed(connection, "sqlite")
        store = ExternalIdentityStore(connection, "sqlite")
        with pytest.raises(ValueError, match="legacy hand ID"):
            backfill_phenom_cash_batch(store, site_id=1, after_id=0, limit=1000, public_db=False)
        connection.rollback()
        assert store.lookup(ExternalIdentity("hand", 1, "phenom-hex12", "0000000000ab")) is None
        assert backfill_phenom_cash_batch(store, site_id=1, after_id=6, limit=1, public_db=False) == (
            PhenomBackfillBatch(6, 0, True)
        )


def test_backfill_real_fpdb_import_preserves_replay(importer, fresh_db, legacy_config, tmp_path):
    from fpdb_3_legacy.Hand import hand_factory
    from tests.test_phenom_converter import HISTORY

    path = tmp_path / "synthetic.txt"
    path.write_text(HISTORY, encoding="utf-8")
    importer.addImportFile(str(path), "Phenom")
    assert importer.runImport()[0] == 1
    fresh_db.commit()
    connection = fresh_db.connection
    connection.execute("PRAGMA foreign_keys=ON")
    cursor = connection.execute("SELECT id FROM Hands")
    ((hand_id,),) = cursor.fetchall()
    store = ExternalIdentityStore(connection, "sqlite")
    assert backfill_phenom_cash_batch(store, site_id=154, after_id=0, limit=10, public_db=False) == (
        PhenomBackfillBatch(hand_id, 1, True)
    )
    fresh_db.commit()
    assert store.lookup(ExternalIdentity("hand", 154, "phenom-hex12", "0000000000ab")) == hand_id
    assert hand_factory(hand_id, legacy_config, fresh_db).handid == 171
    importer.addImportFile(str(path), "Phenom")
    assert importer.runImport()[0] == 0
    fresh_db.rebuild_cache(None, None, "HudCache")
    assert store.lookup(ExternalIdentity("hand", 154, "phenom-hex12", "0000000000ab")) == hand_id


def test_public_import_backfill_keeps_hero_seats_separate(importer, fresh_db, legacy_config, tmp_path):
    from fpdb_3_legacy.Hand import hand_factory
    from tests.test_phenom_converter import HISTORY

    legacy_config.imp.publicDB = True
    fresh_db.publicDB = True
    fresh_db.recreate_tables()  # Create the public database's hero-seat unique index.
    first = tmp_path / "first.txt"
    second = tmp_path / "second.txt"
    first.write_text(HISTORY, encoding="utf-8")
    # A second perspective on the same hand, with Beryl as the dealt player.
    second.write_text(
        HISTORY.replace("Dealt to Aster [2c 4d 7h 5s Jh]", "Dealt to Beryl [2c 4d 7h 5s Jh]"), encoding="utf-8"
    )
    for path in (first, second):
        importer.addImportFile(str(path), "Phenom")
        assert importer.runImport()[0] == 1
    fresh_db.commit()
    connection = fresh_db.connection
    connection.execute("PRAGMA foreign_keys=ON")
    rows = connection.execute("SELECT id, heroSeat FROM Hands ORDER BY heroSeat").fetchall()
    assert [seat for _, seat in rows] == [2, 5]
    store = ExternalIdentityStore(connection, "sqlite")
    assert backfill_phenom_cash_batch(store, site_id=154, after_id=0, limit=10, public_db=True).count == 2
    fresh_db.commit()
    for hand_id, seat in rows:
        identity = ExternalIdentity("hand", 154, "phenom-hex12", "0000000000ab", hero_seat=seat)
        assert store.lookup(identity) == hand_id
        replay = hand_factory(hand_id, legacy_config, fresh_db)
        assert replay.handid == 171
        assert replay.hero == {2: "Aster", 5: "Beryl"}[seat]
    assert store.lookup(ExternalIdentity("hand", 154, "phenom-hex12", "0000000000ab")) is None
    for path in (first, second):
        importer.addImportFile(str(path), "Phenom")
        assert importer.runImport()[0] == 0
    fresh_db.rebuild_cache(None, None, "HudCache")
    assert backfill_phenom_cash_batch(store, site_id=154, after_id=0, limit=10, public_db=True).count == 2
    fresh_db.commit()
    for hand_id, seat in rows:
        assert store.lookup(ExternalIdentity("hand", 154, "phenom-hex12", "0000000000ab", hero_seat=seat)) == hand_id


@pytest.mark.parametrize("backend", ENGINES)
def test_backfill_rejects_conflicting_owner_without_overwriting(backend):
    from fpdb_3_legacy.external_identity_store import ExternalIdentityConflict

    with tempfile.TemporaryDirectory(prefix="fpdb-id-", dir="/tmp" if os.name == "posix" else None) as temporary, \
            connection_for(backend, Path(temporary)) as (connection, _):
        seed(connection, backend)
        store = ExternalIdentityStore(connection, backend)
        identity = ExternalIdentity("hand", 1, "phenom-hex12", "0000000000ab", hero_seat=2)
        store.bind(identity, 2)
        connection.commit()
        with pytest.raises(ExternalIdentityConflict):
            backfill_phenom_cash_batch(store, site_id=1, after_id=0, limit=1, public_db=True)
        connection.rollback()
        assert store.lookup(replace(identity, token="0000000000AB")) == 2
        assert store.for_owner("hand", 2) == (identity,)


@pytest.mark.parametrize("backend", ENGINES)
def test_backfill_accepts_maximum_and_rejects_opaque_ids(backend):
    with tempfile.TemporaryDirectory(prefix="fpdb-id-", dir="/tmp" if os.name == "posix" else None) as temporary, \
            connection_for(backend, Path(temporary)) as (connection, _):
        seed(connection, backend)
        cursor = connection.cursor()
        placeholder = "?" if backend == "sqlite" else "%s"
        cursor.execute("UPDATE Hands SET siteHandNo=? WHERE id=1".replace("?", placeholder), (str(2**48 - 1),))
        cursor.execute("UPDATE Hands SET siteHandNo=? WHERE id=2".replace("?", placeholder),
                       ("12345678-1234-1234-1234-123456789abc",))
        connection.commit()
        store = ExternalIdentityStore(connection, backend)
        assert backfill_phenom_cash_batch(store, site_id=1, after_id=0, limit=1, public_db=True).last_hand_id == 1
        connection.commit()
        assert store.lookup(ExternalIdentity("hand", 1, "phenom-hex12", "ffffffffffff", hero_seat=2)) == 1
        with pytest.raises(ValueError, match="legacy hand ID"):
            backfill_phenom_cash_batch(store, site_id=1, after_id=1, limit=1, public_db=True)
        connection.rollback()
        cursor.close()


@pytest.mark.parametrize("backend", ENGINES[1:])
def test_real_import_and_backfill_on_server(tmp_path, legacy_config, backend):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Hand import hand_factory
    from fpdb_3_legacy.Importer import Importer
    from tests.test_phenom_converter import HISTORY
    from tools.wave9_database_parity import _server

    with tempfile.TemporaryDirectory(prefix="fpdb-id-", dir="/tmp" if os.name == "posix" else None) as temporary, \
            _server(backend, Path(temporary), os.environ.get("FPDB_EXTERNAL_ID_MYSQL_BINARY")) as params:
        legacy_config.get_db_parameters().update(params)
        db = Database(legacy_config)
        importer = None
        try:
            db.recreate_tables()
            importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=legacy_config, sql=None)
            importer.database.disconnect()
            importer.database = db
            path = tmp_path / "synthetic.txt"
            path.write_text(HISTORY, encoding="utf-8")
            importer.addImportFile(str(path), "Phenom")
            assert importer.runImport()[0] == 1
            db.commit()
            cursor = db.get_cursor()
            cursor.execute("SELECT id FROM Hands")
            ((hand_id,),) = cursor.fetchall()
            cursor.execute("SELECT COUNT(*) FROM HandExternalIds")
            assert cursor.fetchone()[0] == 0
            store = ExternalIdentityStore(db.connection, backend)
            assert backfill_phenom_cash_batch(store, site_id=154, after_id=0, limit=10, public_db=False).count == 1
            db.commit()
            assert store.lookup(ExternalIdentity("hand", 154, "phenom-hex12", "0000000000ab")) == hand_id
            cursor.execute("SELECT COUNT(*) FROM HandExternalIds")
            assert cursor.fetchone()[0] == 1
            assert hand_factory(hand_id, legacy_config, db).handid == 171
            importer.addImportFile(str(path), "Phenom")
            assert importer.runImport()[0] == 0
            db.rebuild_cache(None, None, "HudCache")
            assert store.lookup(ExternalIdentity("hand", 154, "phenom-hex12", "0000000000ab")) == hand_id
        finally:
            if importer is not None:
                importer.database = None
                importer.close()
            db.disconnect()
