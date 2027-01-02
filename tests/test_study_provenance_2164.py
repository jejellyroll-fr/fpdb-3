"""Study queries and drill-downs must use the same source eligibility."""

import os
import sqlite3
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.analytics_query import (
    Query,
    compile_query,
    for_database,
    run_decision_ids,
    run_hand_ids,
    run_query,
)
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from tests.test_stars_room_boundaries_2163 import history


@pytest.fixture(params=["sqlite", *filter(None, os.environ.get("FPDB_STUDY_2164_ENGINES", "").split(","))])
def study_db(request, legacy_config):
    from contextlib import ExitStack

    from fpdb_3_legacy.Database import Database
    from tools.wave9_database_parity import _server

    with ExitStack() as stack:
        if request.param != "sqlite":
            directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-study-", dir="/tmp"))
            params = stack.enter_context(_server(request.param, Path(directory), None))
            db_params = legacy_config.get_db_parameters()
            db_params.update(params)
            legacy_config.get_db_parameters = lambda: db_params
        db = Database(legacy_config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        yield db


def test_study_excludes_provisional_but_keeps_historical_unknown(study_db, legacy_config, tmp_path):
    from fpdb_3_legacy.analytics_cache import cached_query
    from fpdb_3_legacy.analytics_query import _placeholder
    from fpdb_3_legacy.Importer import Importer

    fresh_db = study_db
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = fresh_db
    source = tmp_path / "synthetic.txt"
    source.write_text("\n".join(history("PokerStars", n) for n in (1001, 1002, 1003)))
    assert importer.addImportFile(
        str(source), source_declaration=SourceDeclaration("PokerStars.FR", SourceKind.NATIVE)
    )
    assert importer.runImport()[0] == 3
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY siteHandNo")
    first, provisional, historical = [row[0] for row in cursor.fetchall()]
    mark = _placeholder(fresh_db)
    provisional_sql = (
        "UPDATE Hands SET sourceResolved = FALSE WHERE id = ?"
        if mark == "?" else "UPDATE Hands SET sourceResolved = FALSE WHERE id = %s"
    )
    historical_sql = (
        "UPDATE Hands SET sourceResolved = NULL, sourceProvenance = NULL WHERE id = ?"
        if mark == "?" else "UPDATE Hands SET sourceResolved = NULL, sourceProvenance = NULL WHERE id = %s"
    )
    cursor.execute(provisional_sql, (provisional,))
    cursor.execute(historical_sql, (historical,))
    fresh_db.commit()
    query = Query(metric="opportunities")
    assert run_hand_ids(fresh_db, query) == [first, historical]
    assert {row[0] for row in run_decision_ids(fresh_db, query)} == {first, historical}
    result = run_query(fresh_db, query)
    assert cached_query(fresh_db, query).total_opportunities == result.total_opportunities
    count_sql = (
        "SELECT COUNT(*) FROM HandsActions WHERE handId IN (?, ?)"
        if mark == "?" else "SELECT COUNT(*) FROM HandsActions WHERE handId IN (%s, %s)"
    )
    cursor.execute(count_sql, (first, historical))
    assert result.total_opportunities == cursor.fetchone()[0]
    money = run_query(fresh_db, Query(metric="total_profit", group_by=("player",)))
    money_sql = (
        "SELECT P.name, SUM(HP.totalProfit) FROM HandsPlayers HP JOIN Players P ON P.id = HP.playerId "
        "WHERE HP.handId IN (?, ?) GROUP BY P.name"
        if mark == "?" else
        "SELECT P.name, SUM(HP.totalProfit) FROM HandsPlayers HP JOIN Players P ON P.id = HP.playerId "
        "WHERE HP.handId IN (%s, %s) GROUP BY P.name"
    )
    cursor.execute(money_sql, (first, historical))
    assert {row.group["player"]: row.value for row in money.rows} == dict(cursor.fetchall())
    # CardsCache is keyed by sessions, so build them for this fixture first.
    fresh_db.cacheSessions = True
    fresh_db.rebuild_hand_caches()
    cursor.execute("SELECT COALESCE(SUM(n), 0) FROM HudCache")
    assert cursor.fetchone()[0] == 4
    cursor.execute("SELECT COALESCE(SUM(n), 0) FROM CardsCache")
    assert cursor.fetchone()[0] == 4
    assert run_hand_ids(fresh_db, query) == [first, historical]
    assert run_query(fresh_db, query).total_opportunities == result.total_opportunities
    cursor.close()
    importer.database = None
    importer.close()


def test_compiled_query_runs_on_unmigrated_database():
    db = SimpleNamespace()
    compiled = for_database(db, compile_query(Query(metric="opportunities"), "?", "sqlite"))
    connection = sqlite3.connect(":memory:")
    try:
        connection.executescript(
            "CREATE TABLE Hands (id INTEGER); CREATE TABLE HandsActions (handId INTEGER);"
            "INSERT INTO Hands VALUES (1); INSERT INTO HandsActions VALUES (1);"
        )
        assert connection.execute(compiled.sql, compiled.params).fetchone()[0] == 1
    finally:
        connection.close()


def test_mixed_explicit_rooms_never_enter_study_or_rebuilt_hud(study_db, legacy_config, tmp_path):
    from fpdb_3_legacy.hand_provenance import load_hand_provenance
    from fpdb_3_legacy.Importer import Importer

    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    try:
        explicit = tmp_path / "explicit.txt"
        explicit.write_text("\n".join(history(room, number) for room, number in (
            ("MPLPoker", 1001), ("SupremaPoker", 1002), ("PokerBros", 1003),
        )), encoding="utf-8")
        assert importer.addImportFile(str(explicit))
        assert importer.runImport()[0] == 3
        native = tmp_path / "native.txt"
        native.write_text(history("PokerStars", 1004), encoding="utf-8")
        assert importer.addImportFile(
            str(native), source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
        )
        assert importer.runImport()[0] == 1
        cursor = study_db.get_cursor()
        try:
            cursor.execute(
                "SELECT h.id, s.name, h.sourceResolved FROM Hands h "
                "JOIN Gametypes g ON g.id=h.gametypeId JOIN Sites s ON s.id=g.siteId ORDER BY h.siteHandNo"
            )
            rows = cursor.fetchall()
            assert [(owner, bool(resolved)) for _, owner, resolved in rows] == [
                ("MPLPoker", False), ("SupremaPoker", False), ("PokerBros", False), ("PokerStars.COM", True)
            ]
            assert [load_hand_provenance(study_db, row[0]).resolved for row in rows] == [False, False, False, True]
            query = Query(metric="opportunities")
            assert run_hand_ids(study_db, query) == [rows[-1][0]]
            before = run_query(study_db, query).total_opportunities
            study_db.rebuild_hand_caches()
            cursor.execute("SELECT COALESCE(SUM(n), 0) FROM HudCache")
            assert cursor.fetchone()[0] == 2
            assert run_hand_ids(study_db, query) == [rows[-1][0]]
            assert run_query(study_db, query).total_opportunities == before
        finally:
            cursor.close()
    finally:
        importer.database = None
        importer.close()


def test_equal_hand_numbers_and_aliases_remain_room_scoped(study_db, legacy_config, tmp_path):
    """Study filters, money and rebuilt HUD must retain each room's identity."""
    from fpdb_3_legacy.Importer import Importer

    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    try:
        for index, (site, opponent) in enumerate((("PokerStars.FR", "Beryl"), ("PokerStars.COM", "Cedar"))):
            path = tmp_path / f"room-{index}.txt"
            path.write_text(history("PokerStars", 1001).replace("Beryl", opponent), encoding="utf-8")
            assert importer.addImportFile(str(path), source_declaration=SourceDeclaration(site, SourceKind.NATIVE))
            assert importer.runImport()[0] == 1
        cursor = study_db.get_cursor()
        try:
            cursor.execute(
                "SELECT h.id, s.name FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId "
                "JOIN Sites s ON s.id=g.siteId ORDER BY s.name"
            )
            hands = dict((site, hand_id) for hand_id, site in cursor.fetchall())
            assert set(hands) == {"PokerStars.COM", "PokerStars.FR"}
            fr, com = hands["PokerStars.FR"], hands["PokerStars.COM"]
            assert fr != com
            assert run_hand_ids(study_db, Query("opportunities", {"site": "PokerStars.FR"})) == [fr]
            assert run_hand_ids(study_db, Query("opportunities", {"identity": [("PokerStars.FR", "Cedar")]})) == []
            selected = Query("opportunities", {"identity": [("PokerStars.FR", "Aster"), ("PokerStars.COM", "Cedar")]})
            assert set(run_hand_ids(study_db, selected)) == {fr, com}
            assert {(hand_id, player) for hand_id, player, _ in run_decision_ids(study_db, selected)} == {
                (fr, "Aster"), (com, "Cedar")
            }
            money = run_query(study_db, Query("total_profit", group_by=("site", "player")))
            assert {(row.group["site"], row.group["player"]): row.value for row in money.rows} == {
                ("PokerStars.FR", "Aster"): -5, ("PokerStars.FR", "Beryl"): 5,
                ("PokerStars.COM", "Aster"): -5, ("PokerStars.COM", "Cedar"): 5,
            }
            cache_query = (
                "SELECT s.name, p.name, SUM(hc.n) FROM HudCache hc JOIN Gametypes g ON g.id=hc.gametypeId "
                "JOIN Sites s ON s.id=g.siteId JOIN Players p ON p.id=hc.playerId GROUP BY s.name, p.name"
            )
            cursor.execute(cache_query)
            before = {(site, player): n for site, player, n in cursor.fetchall()}
            study_db.rebuild_hand_caches()
            cursor.execute(cache_query)
            assert {(site, player): n for site, player, n in cursor.fetchall()} == before == {
                ("PokerStars.FR", "Aster"): 1, ("PokerStars.FR", "Beryl"): 1,
                ("PokerStars.COM", "Aster"): 1, ("PokerStars.COM", "Cedar"): 1,
            }
        finally:
            cursor.close()
    finally:
        importer.database = None
        importer.close()


def test_declared_conversion_and_unresolved_room_have_distinct_consumers(study_db, legacy_config, tmp_path):
    from fpdb_3_legacy.hand_provenance import load_hand_provenance
    from fpdb_3_legacy.Importer import Importer

    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    try:
        cases = (
            ("PokerStars", 1101, SourceDeclaration("PokerBros", SourceKind.CONVERTED,
             producer="Synthetic converter", id_namespace="PokerBros original hand IDs", preserves_source_ids=True)),
            ("PokerBros", 1102, None),
            ("PokerStars", 1103, SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)),
        )
        for header, number, declaration in cases:
            path = tmp_path / f"synthetic-{number}.txt"
            path.write_text(history(header, number), encoding="utf-8")
            assert importer.addImportFile(str(path), source_declaration=declaration)
            assert importer.runImport()[0] == 1

        cursor = study_db.get_cursor()
        try:
            cursor.execute("SELECT id, sourceResolved FROM Hands ORDER BY siteHandNo")
            (converted, resolved), (unknown, unresolved), (native, native_resolved) = cursor.fetchall()
            assert resolved and not unresolved and native_resolved
            assert load_hand_provenance(study_db, converted).kind == SourceKind.CONVERTED
            assert not load_hand_provenance(study_db, unknown).resolved
            query = Query("opportunities", {"site": "PokerBros"})
            assert run_hand_ids(study_db, query) == [converted]
            assert {row[0] for row in run_decision_ids(study_db, query)} == {converted}
            assert set(run_hand_ids(study_db, Query("opportunities"))) == {converted, native}
            money = run_query(study_db, Query("total_profit", group_by=("site", "player")))
            assert {(row.group["site"], row.group["player"]): row.value for row in money.rows} == {
                (site, player): value for site in ("PokerBros", "PokerStars.COM")
                for player, value in (("Aster", -5), ("Beryl", 5))
            }
            cache_sql = ("SELECT s.name, SUM(hc.n) FROM HudCache hc JOIN Gametypes g ON g.id=hc.gametypeId "
                         "JOIN Sites s ON s.id=g.siteId GROUP BY s.name")
            for rebuild in (False, True):
                if rebuild:
                    study_db.rebuild_hand_caches()
                cursor.execute(cache_sql)
                assert dict(cursor.fetchall()) == {"PokerBros": 2, "PokerStars.COM": 2}
                assert run_hand_ids(study_db, query) == [converted]
        finally:
            cursor.close()
    finally:
        importer.database = None
        importer.close()
