"""Synthetic #1450 recovery paths. Historical import requires an explicit old source tree.

No PT4 access. All databases are disposable SQLite files under pytest's temp directory.
"""

import hashlib
import inspect
import multiprocessing
import os
import runpy
import sqlite3
import sys
from pathlib import Path

import pytest

from tests.helpers.declared_history import NATIVE_POKERSTARS

ROOT = Path(__file__).resolve().parents[1]
HANDS = ("99000000145", "99000000147", "99000000146")
BASELINE_HASHES = {
    "derived_stats_preflop.py": "936aed4aaa84bd17d8a9c4cd8a2d28b85adfb8f8d410a4416bbdfda518e200f3",
    "PokerStarsToFpdb.py": "f23ff08bf627ff4afa22b2a0f32201ec6bd06fe89ae215f91a7195143a95319b",
    "Importer.py": "e571f88e25a1915e95e1d218e0089224b5535439a87cf87fc0ccae24aa4e7f9b",
}


def source_text(hand):
    # Reuse the exact synthetic #1450 histories and their side-pot control.
    fixtures = runpy.run_path(str(ROOT / "tests/test_issue_1450_five_bet_level.py"))
    return {
        "99000000145": lambda: fixtures["opener_five_bet"](False),
        "99000000147": lambda: fixtures["opener_five_bet"](True),
        "99000000146": fixtures["side_pot_history"],
    }[hand]()


def open_db(directory):
    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Database import Database

    directory.mkdir(parents=True, exist_ok=True)
    config = Config(file=str(ROOT / "HUD_config.xml.example"))
    params = config.get_db_parameters()
    params.update(
        {
            "db-host": "localhost",
            "db-server": "sqlite",
            "db-port": 5432,
            "db-user": "test",
            "db-password": "test",
            "db-backend": 4,
            "db-databaseName": str(directory / "test.sqlite3"),
            "db-path": "",
        }
    )
    config.get_db_parameters = lambda: params
    options = config.get_import_parameters()
    options["cacheSessions"] = True  # PositionsCache requires session periods.
    config.get_import_parameters = lambda: options
    return Database(config), config


def import_hands(db, config, directory, order=HANDS):
    from fpdb_3_legacy.Importer import Importer

    directory.mkdir(parents=True, exist_ok=True)
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    try:
        for i, name in enumerate(order):
            path = directory / f"input-{i}.txt"
            path.write_text(source_text(name), encoding="utf-8")
            # The pinned historical importer predates source declarations.
            options = {"source_declaration": NATIVE_POKERSTARS} if (
                "source_declaration" in inspect.signature(importer.addImportFile).parameters
            ) else {}
            assert importer.addImportFile(str(path), "PokerStars", **options)
        return importer.runImport()
    finally:
        importer.database = None
        importer.close()


def new_import(directory, order=HANDS):
    db, config = open_db(directory)
    try:
        db.recreate_tables()
        result = import_hands(db, config, directory / "inputs", order)
        assert result[0] == len(order)
    finally:
        db.disconnect()


def historical_import(root, destination):
    # Spawned process only. The parent must retain its current FPDB modules.
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(root))
    os.chdir(root)
    import fpdb_3_legacy

    if not Path(fpdb_3_legacy.__file__).resolve().is_relative_to(Path(root).resolve()):
        raise RuntimeError("Historical FPDB source was not selected")
    new_import(Path(destination))


def run_historical(root, destination):
    process = multiprocessing.get_context("spawn").Process(target=historical_import, args=(root, str(destination)))
    process.start()
    process.join(timeout=120)
    if process.is_alive():
        process.terminate()
        process.join()
        pytest.fail("Historical import timed out")
    assert process.exitcode == 0


def copy_db(source, destination):
    destination.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(source / "test.sqlite3") as src, sqlite3.connect(destination / "test.sqlite3") as dst:
        src.backup(dst)


def rows(directory, query, params=()):
    queries = {
        "facts": """SELECT h.siteHandNo, p.name, h.seats, h.maxPosition,
        h.startTime, h.heroSeat, p.siteId, p.hero, g.siteId, g.currency, g.type,
        g.base, g.category, g.limitType, g.hiLo, g.smallBlind, g.bigBlind, g.ante,
        hp.seatNo, hp.position, hp.street0AggrChance, hp.street0Aggr,
        hp.street0_FoldTo3BChance, hp.street0_FoldTo3BDone,
        hp.street0_FoldTo4BChance, hp.street0_FoldTo4BDone,
        hp.street0_4BChance, hp.street0_4BDone
        FROM HandsPlayers hp JOIN Hands h ON h.id=hp.handId
        JOIN Players p ON p.id=hp.playerId JOIN Gametypes g ON g.id=h.gametypeId
        ORDER BY h.siteHandNo, p.name""",
        "stored": "SELECT * FROM HandsPlayers ORDER BY handId, playerId",
        "actor": """SELECT hp.position, hp.street0_FoldTo4BChance, hp.street0_FoldTo4BDone
        FROM HandsPlayers hp JOIN Hands h ON h.id=hp.handId JOIN Players p ON p.id=hp.playerId
        WHERE h.siteHandNo=? AND p.name=?""",
        "HudCache": """SELECT p.name, SUM(c.street0_FoldTo4BChance), SUM(c.street0_FoldTo4BDone)
        FROM HudCache c JOIN Players p ON p.id=c.playerId GROUP BY p.name ORDER BY p.name""",
        "PositionsCache": """SELECT p.name, SUM(c.street0_FoldTo4BChance), SUM(c.street0_FoldTo4BDone)
        FROM PositionsCache c JOIN Players p ON p.id=c.playerId GROUP BY p.name ORDER BY p.name""",
    }
    with sqlite3.connect(directory / "test.sqlite3") as conn:
        return conn.execute(queries[query], params).fetchall()


def facts(directory):
    # Stable identities and metadata, independent of insertion order and generated IDs.
    return rows(directory, "facts")


def stored_players(directory):
    # Within one database/copy, compare every persisted HandsPlayers column.
    return rows(directory, "stored")


def normalized_players(directory):
    with sqlite3.connect(directory / "test.sqlite3") as conn:
        hands = dict(conn.execute("SELECT id, siteHandNo FROM Hands"))
        players = dict(conn.execute("SELECT id, name FROM Players"))
        cursor = conn.execute("SELECT * FROM HandsPlayers")
        columns = [column[0] for column in cursor.description]
        result = {}
        for values in cursor:
            row = dict(zip(columns, values, strict=True))
            key = (hands[row.pop("handId")], players[row.pop("playerId")])
            row.pop("id")
            if key in result:
                raise ValueError("Duplicate player-hand identity")
            result[key] = row
        return result


def stored_fold_totals(directory):
    with sqlite3.connect(directory / "test.sqlite3") as conn:
        return conn.execute("""SELECT p.name, SUM(hp.street0_FoldTo4BChance), SUM(hp.street0_FoldTo4BDone)
            FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId
            GROUP BY p.name ORDER BY p.name""").fetchall()


def actor_flags(directory, hand, actor):
    return rows(directory, "actor", (hand, actor))[0]


def cache_flags(directory, table):
    if table not in ("HudCache", "PositionsCache"):
        raise ValueError("Unsupported cache")
    return rows(directory, table)


def cache(directory, table):
    queries = {
        "HudCache": ("PRAGMA table_info(HudCache)", "SELECT * FROM HudCache"),
        "PositionsCache": ("PRAGMA table_info(PositionsCache)", "SELECT * FROM PositionsCache"),
    }
    pragma, select = queries[table]
    with sqlite3.connect(directory / "test.sqlite3") as conn:
        columns = [r[1] for r in conn.execute(pragma)]
        # Compare all stored cache columns except generated IDs and normalize player IDs.
        names = dict(conn.execute("SELECT id, name FROM Players"))
        records = []
        for row in conn.execute(select):
            record = dict(zip(columns, row, strict=True))
            record.pop("id", None)
            record["playerId"] = names[record["playerId"]]
            records.append(tuple(record.items()))
        return sorted(records, key=repr)


def rebuild(directory, tables=("HudCache", "PositionsCache")):
    db, _ = open_db(directory)
    try:
        for table in tables:
            db.rebuild_cache(None, None, table)
    finally:
        db.disconnect()


def check_hud_read(directory):
    from fpdb_3_legacy.stats_preflop import f_4bet

    db, _ = open_db(directory)
    try:
        cursor = db.get_cursor()
        ids = dict(cursor.execute("SELECT name, id FROM Players").fetchall())
        gametype = cursor.execute("SELECT gametypeId FROM Hands LIMIT 1").fetchone()[0]
        stats = db.get_stats_for_players(list(ids.values()), gametype, num_seats=4)
        for name, chance, done in cache_flags(directory, "HudCache"):
            player = ids[name]
            assert (stats[player]["f4b_opp_0"], stats[player]["f4b_0"]) == (chance, done)
            if chance:
                assert f_4bet(stats, player)[0] == done / chance
        expected = {ids[name]: (chance, done) for name, chance, done in cache_flags(directory, "HudCache")}
        for (hand_id,) in cursor.execute("SELECT id FROM Hands").fetchall():
            hand_stats = db.get_stats_from_hand(hand_id, "ring", num_seats=4)
            assert {pid: (v["f4b_opp_0"], v["f4b_0"]) for pid, v in hand_stats.items()} == expected
    finally:
        db.disconnect()


def test_fresh_reimport_and_cache_recovery(tmp_path):
    # C: fresh current import, then reconnect and rebuild twice.
    c = tmp_path / "c"
    new_import(c)
    expected = facts(c)
    assert len(expected) == 12
    for hand in HANDS[:2]:
        assert actor_flags(c, hand, "Btn") == ("0", 0, 0)
        assert actor_flags(c, hand, "Small") == ("S", 0, 0)
        assert actor_flags(c, hand, "Big") == ("B", 1, 1)
        assert actor_flags(c, hand, "Co") == ("1", 0, 0)
    for actor, expected_flags in (
        ("Co", ("1", 0, 0)),
        ("Btn", ("0", 1, 1)),
        ("Small", ("S", 0, 0)),
        ("Big", ("B", 0, 0)),
    ):
        assert actor_flags(c, HANDS[2], actor) == expected_flags
    incremental = {table: cache(c, table) for table in ("HudCache", "PositionsCache")}
    rebuild(c)
    expected_cache = {table: cache(c, table) for table in ("HudCache", "PositionsCache")}
    assert all(expected_cache.values())
    assert incremental == expected_cache
    check_hud_read(c)
    rebuild(c)
    assert facts(c) == expected
    assert all(cache(c, t) == value for t, value in expected_cache.items())

    # D: new import in reverse order and duplicate imports into a populated copy.
    d = tmp_path / "d"
    new_import(d, tuple(reversed(HANDS)))
    assert facts(d) == expected
    rebuild(d)
    assert all(cache(d, t) == value for t, value in expected_cache.items())
    populated = tmp_path / "populated"
    copy_db(c, populated)
    before_duplicates = stored_players(populated)
    db, config = open_db(populated)
    try:
        result = import_hands(db, config, populated / "duplicates")
        assert result[0] == 0
        assert result[1] == len(HANDS)
    finally:
        db.disconnect()
    assert facts(populated) == expected
    assert stored_players(populated) == before_duplicates
    assert all(cache(populated, t) == value for t, value in expected_cache.items())

    # F: corrupt only one cache at a time; stored hand facts must never change.
    f = tmp_path / "f"
    copy_db(c, f)
    before_corruption = stored_players(f)
    for table in ("HudCache", "PositionsCache"):
        statements = {
            "HudCache": "UPDATE HudCache SET street0_FoldTo4BChance=777, street0_FoldTo4BDone=888",
            "PositionsCache": "UPDATE PositionsCache SET street0_FoldTo4BChance=777, street0_FoldTo4BDone=888",
        }
        with sqlite3.connect(f / "test.sqlite3") as conn:
            assert conn.execute(statements[table]).rowcount > 0
        assert cache(f, table) != expected_cache[table]
        assert facts(f) == expected
        rebuild(f, (table,))
        assert cache(f, table) == expected_cache[table]
        assert facts(f) == expected
        assert stored_players(f) == before_corruption


def test_historical_cache_rebuild_does_not_repair_stored_flags(tmp_path):
    # A and B require a separately supplied checkout/archive of the pinned old revision.
    old_root = os.environ.get("FPDB_W21_BASELINE_ROOT")
    if not old_root:
        pytest.skip("Set FPDB_W21_BASELINE_ROOT to the 3b7ad2 source archive for historical A/B")
    for filename, digest in BASELINE_HASHES.items():
        assert hashlib.sha256((Path(old_root) / "fpdb_3_legacy" / filename).read_bytes()).hexdigest() == digest
    a = tmp_path / "a"
    run_historical(old_root, a)
    original = facts(a)
    assert len(original) == 12
    original_players = stored_players(a)
    # A remains untouched. B rebuilds caches only under the current version.
    b = tmp_path / "b"
    copy_db(a, b)
    rebuild(b)
    assert facts(a) == original == facts(b)
    assert stored_players(a) == original_players == stored_players(b)
    for hand in HANDS:
        for actor in ("Co", "Btn", "Small", "Big"):
            assert actor_flags(b, hand, actor) == actor_flags(a, hand, actor)
    for hand in HANDS[:2]:
        assert actor_flags(a, hand, "Co") == ("1", 0, 0)
        assert actor_flags(a, hand, "Btn") == ("0", 1, 1)
        assert actor_flags(a, hand, "Small") == ("S", 1, 1)
        assert actor_flags(a, hand, "Big") == ("B", 1, 1)
    for actor, expected in (("Co", ("1", 0, 0)), ("Btn", ("0", 1, 1)), ("Small", ("S", 0, 0)), ("Big", ("B", 0, 0))):
        assert actor_flags(a, HANDS[2], actor) == expected
    c = tmp_path / "c"
    new_import(c)
    rebuild(c)
    assert [row[:24] + row[26:] for row in facts(a)] == [row[:24] + row[26:] for row in facts(c)]
    old_rows, new_rows = normalized_players(a), normalized_players(c)
    assert old_rows.keys() == new_rows.keys()
    differences = {}
    for key, old_row in old_rows.items():
        changed = {
            field: (value, new_rows[key][field]) for field, value in old_row.items() if value != new_rows[key][field]
        }
        if changed:
            differences[key] = changed
    expected_changes = {
        (int(hand), actor): {"street0_FoldTo4BChance": (1, 0), "street0_FoldTo4BDone": (1, 0)}
        for hand in HANDS[:2]
        for actor in ("Btn", "Small")
    }
    assert differences == expected_changes
    for table in ("HudCache", "PositionsCache"):
        assert cache_flags(b, table) != cache_flags(c, table)
        assert cache_flags(b, table) == stored_fold_totals(b)
        assert cache_flags(c, table) == stored_fold_totals(c)
        assert dict((name, (chance, done)) for name, chance, done in cache_flags(c, table)) == {
            "Big": (2, 2),
            "Btn": (1, 1),
            "Co": (0, 0),
            "Small": (0, 0),
        }
    assert facts(a) == original

    # Independent negative control. Cache rebuilding must not rewrite a stored flag.
    damaged = tmp_path / "stored-flag-control"
    copy_db(a, damaged)
    with sqlite3.connect(damaged / "test.sqlite3") as conn:
        conn.execute("""UPDATE HandsPlayers SET street0_4BChance=1-COALESCE(street0_4BChance,0)
            WHERE handId=(SELECT id FROM Hands WHERE siteHandNo='99000000145')
            AND playerId=(SELECT id FROM Players WHERE name='Btn')""")
    damaged_facts = facts(damaged)
    assert stored_players(damaged) != original_players
    rebuild(damaged)
    assert facts(damaged) == damaged_facts
    assert stored_players(damaged) != original_players
