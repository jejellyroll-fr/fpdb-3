"""HH imports and their local-first outbox rows share a transaction (#684)."""

import sqlite3
from contextlib import closing

import pytest

from fpdb_3_legacy.local_first_sync import LocalFirstSync
from tests.test_stars_room_boundaries_2163 import history


@pytest.mark.parametrize("fail", [False, True])
def test_import_and_outbox_commit_or_roll_back_together(fail, tmp_path, importer, fresh_db, monkeypatch):
    sync = LocalFirstSync(fresh_db, lambda: None, local_db_path=fresh_db.db_path)
    importer._local_first_sync = sync
    enqueue = sync.mark_in_transaction
    seen = []

    def checked_enqueue(db, ids):
        enqueue(db, ids)
        with closing(sqlite3.connect(db.db_path)) as observer:
            hands = observer.execute("SELECT COUNT(*) FROM Hands").fetchone()[0]
            pending = observer.execute("SELECT COUNT(*) FROM fpdb_sync_outbox").fetchone()[0]
        seen.append((hands, pending, len(ids)))
        if fail:
            raise OSError("simulated outbox write failure")

    monkeypatch.setattr(sync, "mark_in_transaction", checked_enqueue)
    source = tmp_path / "synthetic.txt"
    source.write_text("\n".join(history("PokerStars", n) for n in range(3101, 3104)), encoding="utf-8")
    try:
        assert importer.addImportFile(str(source))
        try:
            importer.runImport()
        except OSError:
            if not fail:
                raise
        assert seen == [(0, 0, 3)]
        with closing(sqlite3.connect(fresh_db.db_path)) as observer:
            hands = observer.execute("SELECT id FROM Hands ORDER BY id").fetchall()
            pending = observer.execute("SELECT local_hand_id FROM fpdb_sync_outbox ORDER BY local_hand_id").fetchall()
        assert hands == pending
        assert len(hands) == (0 if fail else 3)
    finally:
        importer._local_first_sync = None
        sync.stop()


@pytest.mark.parametrize("fail", [False, True])
def test_phh_hand_and_outbox_commit_or_roll_back_together(fail, tmp_path, fresh_db, legacy_config):
    from fpdb_3_legacy.phh_import import import_file

    source = tmp_path / "synthetic.phh"
    source.write_text(
        """variant = "NT"
antes = [0, 0]
blinds_or_straddles = [1, 2]
min_bet = 2
starting_stacks = [100, 100]
actions = ["d dh p1 AsKs", "d dh p2 QhQd", "p2 cc", "p1 cc",
           "d db Kc3d4h", "p1 cc", "p2 cc", "d db 9s", "p1 cc", "p2 cc",
           "d db Jc", "p1 cc", "p2 cc", "p1 sm -", "p2 sm"]
winnings = [4, 0]
""",
        encoding="utf-8",
    )
    sync = LocalFirstSync(fresh_db, lambda: None, local_db_path=fresh_db.db_path)

    def enqueue(db, ids):
        sync.mark_in_transaction(db, ids)
        if fail:
            raise OSError("outbox unavailable")

    try:
        result = import_file(fresh_db, legacy_config, source, before_hand_commit=enqueue)
        assert result.imported == (0 if fail else 1)
        with closing(sqlite3.connect(fresh_db.db_path)) as observer:
            hands = observer.execute("SELECT id FROM Hands ORDER BY id").fetchall()
            pending = observer.execute("SELECT local_hand_id FROM fpdb_sync_outbox ORDER BY local_hand_id").fetchall()
        assert hands == pending
        assert len(hands) == result.imported
    finally:
        sync.stop()
