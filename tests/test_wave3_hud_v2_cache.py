"""Persisted Check-Raise V2 totals retain unknown observations across cache paths."""

import json
import os
from contextlib import contextmanager
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.DerivedStats import DerivedStats
from tests.helpers import analytics_golden as golden
from tests.test_wave2_sql_certification import _import, _open, _remove_created_tables

ROOT = Path(__file__).resolve().parents[1]


def _check_raise_hand():
    return """PokerStars Game #99000000160: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Test V2' 3-max Seat #1 is the button
Seat 1: A ($1.45 in chips)
Seat 2: Hero ($10 in chips)
Seat 3: B ($10 in chips)
Hero: posts small blind $0.05
B: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Hero [4c 8h]
A: raises $0.55 to $0.65
Hero: calls $0.60
B: calls $0.55
*** FLOP *** [2s 7d 9c]
Hero: checks
B: checks
A: bets $0.80 and is all-in
B: calls $0.80
Hero: calls $0.80
Hero collected $4.35 from pot
*** SUMMARY ***
Total pot $4.35 | Rake $0
"""


def _config(tmp_path, backend):
    config = golden.build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    settings = config.get_import_parameters()
    settings["cacheSessions"] = True
    config.get_import_parameters = lambda: settings
    if backend != "sqlite":
        filename = os.environ.get("FPDB_W3_SQL_CONFIG")
        if not filename:
            pytest.skip("dedicated Wave 3 SQL configuration not supplied")
        server = json.loads(Path(filename).read_text(encoding="utf-8"))[backend]
        if server["host"] != "127.0.0.1" or not server["database"].startswith("fpdb_w3_"):
            pytest.fail("refusing a non-campaign database")
        pg = backend == "postgresql"
        params = config.get_db_parameters()
        params.update(
            {
                "db-server": "postgresql" if pg else "mysql",
                "db-backend": Database.PGSQL if pg else Database.MYSQL_INNODB,
                "db-host": server["host"],
                "db-port": server["port"],
                "db-user": server["user"],
                "db-password": server["password"],
                "db-databaseName": server["database"],
                "db-path": "",
            }
        )
    return config


def _verify_counts(cursor, placeholder):
    queries = {
        "?": (
            "SELECT id FROM Players WHERE name = ?",
            "SELECT street1CheckRaiseChanceV2, street1CheckRaiseDoneV2 FROM HandsPlayers WHERE playerId = ?",
            "SELECT street1CheckRaiseChanceV2, street1CheckRaiseDoneV2 FROM HudCache WHERE playerId = ?",
            "SELECT street0AggrChance FROM HudCache WHERE playerId = ?",
            "SELECT street0AggrChance FROM PositionsCache WHERE playerId = ?",
        ),
        "%s": (
            "SELECT id FROM Players WHERE name = %s",
            "SELECT street1CheckRaiseChanceV2, street1CheckRaiseDoneV2 FROM HandsPlayers WHERE playerId = %s",
            "SELECT street1CheckRaiseChanceV2, street1CheckRaiseDoneV2 FROM HudCache WHERE playerId = %s",
            "SELECT street0AggrChance FROM HudCache WHERE playerId = %s",
            "SELECT street0AggrChance FROM PositionsCache WHERE playerId = %s",
        ),
    }[placeholder]
    for name in ("HeroA", "HeroB", "HeroC"):
        cursor.execute(queries[0], (name,))
        player = cursor.fetchone()[0]
        cursor.execute(queries[1], (player,))
        assert set(cursor.fetchall()) == {(1, 0), (None, None)}
        cursor.execute(queries[2], (player,))
        assert cursor.fetchone() == (None, None)
        for query in queries[3:]:
            cursor.execute(query, (player,))
            assert cursor.fetchone() == (1,)


@contextmanager
def _isolated_database(config, backend):
    created = []
    db = None
    try:
        db = _open(config, backend, created)
        yield db
    finally:
        if db is not None:
            db.disconnect()
        if backend != "sqlite":
            _remove_created_tables(config, backend, created)


@pytest.mark.parametrize("backend", ["sqlite", "postgresql", "mysql84", "mariadb"])
def test_unknown_v2_persists_through_incremental_and_rebuild(tmp_path, monkeypatch, backend):
    original = DerivedStats.getStats

    def unknown_observation(stats, hand):
        original(stats, hand)
        unknown = str(hand.handid) in {"99000000162", "99000000164", "99000000168"}
        for name in ("HeroA", "HeroB", "HeroC"):
            if name in stats.handsplayers:
                stats.handsplayers[name]["street0AggrChance"] = None if unknown else True
                if unknown:
                    stats.handsplayers[name]["street1CheckRaiseChanceV2"] = None
                    stats.handsplayers[name]["street1CheckRaiseDoneV2"] = None

    monkeypatch.setattr(DerivedStats, "getStats", unknown_observation)
    config = _config(tmp_path, backend)
    placeholder = "?" if backend == "sqlite" else "%s"
    with _isolated_database(config, backend) as db:
        # Distinct players isolate the two orders in the same disposable database.
        for name, ids in (
            ("HeroA", ["99000000160", "99000000162"]),
            ("HeroB", ["99000000164", "99000000166"]),
        ):
            for hand_id in ids:
                path = tmp_path / f"synthetic-{hand_id}.txt"
                history = _check_raise_hand().replace("99000000160", hand_id).replace("Hero", name)
                path.write_text(history, encoding="utf-8")
                assert _import(db, config, path)[0] == 1
        # Reimporting an identical hand must not change its cached contribution.
        assert _import(db, config, tmp_path / "synthetic-99000000160.txt")[1] == 1
        # A single multi-hand import exercises the buffered insert/flush path.
        calls = []
        store = db.storeHudCache

        def observe_store(*args, **kwargs):
            doinsert = args[5] if len(args) > 5 else kwargs.get("doinsert", False)
            calls.append((doinsert, any(getattr(db, "_hcbulk_v2_unknown", {}).values())))
            return store(*args, **kwargs)

        monkeypatch.setattr(db, "storeHudCache", observe_store)
        path = tmp_path / "synthetic-bulk.txt"
        path.write_text(
            "\n".join(
                _check_raise_hand().replace("99000000160", hand_id).replace("Hero", "HeroC")
                for hand_id in ("99000000168", "99000000170")
            ),
            encoding="utf-8",
        )
        assert _import(db, config, path)[0] == 2
        assert any(not flush for flush, _ in calls)
        assert any(flush and unknown for flush, unknown in calls)
        cursor = db.get_cursor()

        _verify_counts(cursor, placeholder)
        for table in ("HudCache", "PositionsCache"):
            db.rebuild_cache(None, None, table)
        _verify_counts(cursor, placeholder)
        db.reconnect()
        _verify_counts(db.get_cursor(), placeholder)
