"""Independent shared-hand cohorts for post-session Reverse HUD statistics."""

import os
import sqlite3
from datetime import datetime
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.research_shared_history import (
    SharedHistoryScope,
    SharedRate,
    hero_history,
    shared_hand_page,
    shared_history,
)


@pytest.fixture
def db(monkeypatch):
    from fpdb_3_legacy import session_guard

    monkeypatch.setattr(session_guard, "fetch_since", lambda *_: lambda _: [])
    monkeypatch.setattr(session_guard, "load_current_session", lambda *_: None)
    connection = sqlite3.connect(":memory:")
    connection.executescript("""
        CREATE TABLE Sites (id INTEGER, name TEXT);
        CREATE TABLE Players (id INTEGER, siteId INTEGER, name TEXT);
        CREATE TABLE Gametypes (id INTEGER, siteId INTEGER, category TEXT, limitType TEXT,
                                bigBlind REAL, maxSeats INTEGER);
        CREATE TABLE Hands (id INTEGER, gametypeId INTEGER, startTime TEXT, tourneyId INTEGER, seats INTEGER);
        CREATE TABLE HandsPlayers (handId INTEGER, playerId INTEGER, sitout BOOLEAN,
            street0VPIChance BOOLEAN, street0VPI BOOLEAN, street0AggrChance BOOLEAN, street0Aggr BOOLEAN);
        CREATE TABLE HandsActions (handId INTEGER, playerId INTEGER, street INTEGER, position INTEGER,
                                   actionNo INTEGER, actionType TEXT);
        INSERT INTO Sites VALUES (1, 'A'), (2, 'B');
        INSERT INTO Players VALUES (1, 1, 'Hero'), (2, 1, 'Opponent'), (3, 1, 'Other'), (4, 2, 'Opponent');
        INSERT INTO Gametypes VALUES (1, 1, 'holdem', 'nl', 1, 6), (2, 2, 'holdem', 'nl', 1, 6),
                                     (3, 1, 'omahahi', 'pl', 1, 6);
        INSERT INTO Hands VALUES
          (1,1,'2026-01-01 10:00:00',NULL,6), (2,1,'2026-01-02 10:00:00',NULL,6),
          (3,1,'2026-01-03 10:00:00',NULL,6), (4,1,'2026-01-04 10:00:00',NULL,6),
          (5,1,'2026-01-06 10:00:00',NULL,6), (6,1,'2026-01-05 10:00:00',NULL,6),
          (7,1,'2026-01-02 10:00:00',NULL,6), (8,2,'2026-01-02 10:00:00',NULL,6),
          (9,1,'2026-01-05 10:00:00',NULL,6), (10,3,'2026-01-01 13:00:00',NULL,6);
        INSERT INTO HandsPlayers VALUES
          (1,1,0,1,1,1,0), (1,2,0,0,0,0,0), (1,3,0,0,0,0,0),
          (2,1,0,1,0,1,1), (2,2,0,0,0,0,0),
          (3,1,0,1,1,1,1), (3,3,0,0,0,0,0),
          (4,1,0,1,1,1,1), (4,2,1,0,0,0,0),
          (5,1,0,1,1,1,1), (5,2,0,0,0,0,0),
          (6,1,0,1,1,1,1), (6,2,0,0,0,0,0),
          (7,1,0,0,0,0,0), (7,2,0,0,0,0,0),
          (8,1,0,1,1,1,1), (8,4,0,0,0,0,0),
          (9,1,0,1,1,1,1), (9,2,0,0,0,0,0),
          (10,1,0,1,1,1,1), (10,2,0,0,0,0,0);
        INSERT INTO HandsActions VALUES (1,1,0,0,3,'raises'), (1,1,0,0,7,'calls'),
          (2,1,0,-1,5,'folds'), (7,1,0,0,2,'big blind'), (3,3,0,0,1,'folds');
    """)
    yield SimpleNamespace(backend=4, sql=SimpleNamespace(query={"placeholder": "?"}), get_cursor=connection.cursor,
                          connection=connection)
    connection.close()


def scope(**kwargs):
    return SharedHistoryScope(1, 2, 1, 9, datetime(2026, 1, 5, 10), identities_verified=True, **kwargs)


def test_intersection_counts_and_exact_pages(db):
    result = shared_history(db, scope(), {})
    assert result.shared_hands == 3
    assert result.vpip == SharedRate(1, 2) and result.pfr == SharedRate(1, 2)
    first = shared_hand_page(db, scope(), {}, limit=2)
    assert [row.hand_id for row in first] == [7, 2]
    second = shared_hand_page(db, scope(), {}, limit=2, after=(first[-1].start_time, first[-1].hand_id))
    assert [row.hand_id for row in second] == [1]
    assert not first[0].vpip_opportunity and second[0].vpip
    assert first[0].first_action_no is None and first[1].first_action_no == 5
    assert second[0].first_action_no == 3
    assert shared_history(db, scope(), {"position": ["BU"]}).shared_hands == 2
    assert shared_history(db, scope(), {"site": ["B"]}).vpip.rate is None
    hero = hero_history(db, scope(), {})
    assert hero.shared_hands == 5
    assert hero.vpip == SharedRate(3, 4)
    assert hero_history(db, scope(), {"position": ["BU"]}).shared_hands >= 2


def test_future_current_and_late_imports(db):
    before = shared_history(db, scope(), {})
    db.connection.execute("UPDATE HandsPlayers SET street0VPI = 0 WHERE handId IN (5,6,9)")
    assert shared_history(db, scope(), {}) == before
    db.connection.execute("INSERT INTO Hands VALUES (99,1,'2026-01-01 11:00:00',NULL,6)")
    db.connection.executemany("INSERT INTO HandsPlayers VALUES (?,?,?,?,?,?,?)",
                             [(99,1,0,1,1,1,1), (99,2,0,0,0,0,0)])
    assert shared_history(db, scope(), {}).vpip == SharedRate(2, 3)


def test_missing_flags_are_unknown_and_current_hand_bounds_the_cutoff(db):
    db.connection.execute("UPDATE HandsPlayers SET street0VPI = NULL WHERE handId = 1 AND playerId = 1")
    request = SharedHistoryScope(1, 2, 1, 9, datetime(2030, 1, 1), identities_verified=True)
    result = shared_history(db, request, {})
    assert result.shared_hands == 3 and result.vpip == SharedRate(0, 1) and result.vpip_unknown == 1
    assert shared_hand_page(db, request, {})[-1].vpip is None
    db.connection.execute("UPDATE Hands SET gametypeId = 2 WHERE id = 9")
    assert shared_history(db, request, {}).shared_hands == 0


def test_active_or_uncheckable_session_is_refused(db, monkeypatch):
    from fpdb_3_legacy import session_guard

    monkeypatch.setattr(session_guard, "load_current_session", lambda *_: object())
    with pytest.raises(RuntimeError, match="after the session"):
        shared_history(db, scope(), {})
    with pytest.raises(RuntimeError, match="after the session"):
        shared_hand_page(db, scope(), {})

    def failed(*_):
        raise OSError("synthetic failure")

    monkeypatch.setattr(session_guard, "load_current_session", failed)
    with pytest.raises(RuntimeError, match="could not be checked"):
        shared_history(db, scope(), {})


def test_last_shared_hands_and_invalid_inputs(db):
    db.connection.executemany("INSERT INTO Hands VALUES (?,1,'2026-01-03 10:00:00',NULL,6)",
                             [(i,) for i in range(100, 205)])
    db.connection.executemany("INSERT INTO HandsPlayers VALUES (?,?,?,?,?,?,?)",
                             [(i, p, 0, 1, 1, 1, 0) for i in range(100, 205) for p in (1, 2)])
    result = shared_history(db, scope(last_hands=100), {})
    assert result.shared_hands == 100 and result.vpip == SharedRate(100, 100)
    assert [row.hand_id for row in shared_hand_page(db, scope(last_hands=100), {}, limit=2)] == [204, 203]
    with pytest.raises(ValueError, match="Verified"):
        SharedHistoryScope(1, 2, 1, 9, datetime(2026, 1, 5))
    with pytest.raises(ValueError, match="Unsupported"):
        shared_history(db, scope(), {"hand_id": [1]})
    with pytest.raises(ValueError, match="Page size"):
        shared_hand_page(db, scope(), {}, limit=501)


def _check_imported(importer, database, tmp_path):
    import re
    from pathlib import Path

    source = (Path(__file__).parent / "fixtures/hands/pokerstars/review/nl_3bet_6max.txt").read_text()
    path = tmp_path / "shared.txt"
    path.write_text("\n\n".join(re.sub(r"(?<=#)\d+", str(98_600_000_000 + i), source, count=1)
                                .replace("20:05:00", f"20:0{5 + i}:00")
                                for i in range(3)), encoding="utf-8")
    importer.addImportFile(str(path), "PokerStars")
    assert importer.runImport()[0] == 3
    cursor = database.get_cursor()
    marker = database.sql.query["placeholder"]
    cursor.execute(  # nosemgrep - placeholders only, names are bound
        f"SELECT id, siteId FROM Players WHERE name IN ({marker}, {marker}) ORDER BY name", ("Hero", "Player1")
    )
    (hero, site), (opponent, opponent_site) = cursor.fetchall()
    assert site == opponent_site
    cursor.execute("SELECT id FROM Hands ORDER BY id")
    ids = [row[0] for row in cursor.fetchall()]
    # Give the synthetic records distinct stored start times for the cutoff.
    cursor.executemany(f"UPDATE Hands SET startTime = {marker} WHERE id = {marker}",  # nosec B608 - bound values
                       [(f"2026-09-02 00:0{i}:00", hid) for i, hid in enumerate(ids)])
    database.connection.commit()
    request = SharedHistoryScope(hero, opponent, site, ids[-1], datetime(2027, 1, 1), identities_verified=True)
    result = shared_history(database, request, {})
    assert result.shared_hands == 2
    cursor.execute("SELECT street0VPIChance, street0VPI, street0AggrChance, street0Aggr "
                   f"FROM HandsPlayers WHERE playerId = {marker} AND handId IN ({marker}, {marker})", (hero, *ids[:2]))
    flags = cursor.fetchall()
    assert result.vpip == SharedRate(sum(bool(v) for vc, v, _, _ in flags if vc), sum(bool(r[0]) for r in flags))
    assert result.pfr == SharedRate(sum(bool(p) for _, _, pc, p in flags if pc), sum(bool(r[2]) for r in flags))
    assert [row.hand_id for row in shared_hand_page(database, request, {})] == list(reversed(ids[:2]))
    return result


def test_real_import_uses_persisted_hud_flags(importer, fresh_db, tmp_path):
    _check_imported(importer, fresh_db, tmp_path)


@pytest.mark.parametrize("backend", ["postgresql", "mysql"])
def test_shared_history_on_disposable_server(backend, tmp_path, monkeypatch):
    if backend not in os.environ.get("FPDB_SHARED_TEST_DATABASES", "").split(","):
        pytest.skip(f"dedicated {backend} database not requested")
    prefix = "POSTGRES" if backend == "postgresql" else "MYSQL"
    name = os.environ.get(f"FPDB_SHARED_{prefix}_DB", "")
    if not name.startswith("fpdb_wave10_1690_"):
        pytest.fail("a dedicated fpdb_wave10_1690_ database is required")
    for field in ("DB", "PORT", "USER", "PASSWORD"):
        value = os.environ.get(f"FPDB_SHARED_{prefix}_{field}")
        if value is None:
            pytest.fail(f"missing FPDB_SHARED_{prefix}_{field}")
        monkeypatch.setenv(f"FPDB_{prefix}_{field}", value)
    monkeypatch.setenv("FPDB_TEST_DATABASES", backend)
    monkeypatch.setenv(f"FPDB_{prefix}_HOST", "127.0.0.1")
    from fpdb_3_legacy.Importer import Importer
    from tests.test_wave10_backend_parity import _config, _open_scratch_database

    config = _config(tmp_path, backend)
    database = _open_scratch_database(config)
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database.disconnect()
    importer.database = database
    try:
        result = _check_imported(importer, database, tmp_path)
        assert result.vpip == SharedRate(2, 2) and result.pfr == SharedRate(2, 2)
    finally:
        importer.close()
        database.disconnect()


def test_duplicate_hero_rows_are_counted_once_and_conflicts_are_unknown(db):
    db.connection.execute("INSERT INTO HandsPlayers VALUES (1,1,0,1,1,1,0)")
    assert shared_history(db, scope(), {}).shared_hands == 3
    db.connection.execute("INSERT INTO HandsPlayers VALUES (1,1,0,1,0,1,0)")
    result = shared_history(db, scope(), {})
    assert result.shared_hands == 3 and result.vpip_unknown == 1
    assert shared_hand_page(db, scope(), {})[-1].vpip is None


def test_date_only_end_includes_the_whole_day(db):
    assert shared_history(db, scope(), {"date_to": "2026-01-02"}).shared_hands == 3
    assert shared_history(db, scope(), {"date_to": "2026-01-01"}).shared_hands == 1
