"""Exact analytical populations and HUD values with case-sensitive hand aliases."""

import os
import sqlite3
import tempfile
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy import analytics_query as analytics
from fpdb_3_legacy.hand_provenance import statistics_eligibility_predicate, statistics_eligibility_sql
from fpdb_3_legacy.hud_analytics_stats import STATE_OK, AnalyticsStatBinding, AnalyticsStatProvider, PlayerScope
from tests.test_stars_room_boundaries_2163 import history


@pytest.fixture(params=["sqlite", *filter(None, os.environ.get("FPDB_ALIAS_TEST_ENGINES", "").split(","))])
def alias_db(request, legacy_config):
    from fpdb_3_legacy.Database import Database
    from tools.wave9_database_parity import _server

    with ExitStack() as stack:
        if request.param != "sqlite":
            directory = stack.enter_context(
                tempfile.TemporaryDirectory(prefix="fpdb-alias-", dir="/tmp" if os.name == "posix" else None)
            )
            legacy_config.get_db_parameters().update(stack.enter_context(_server(request.param, Path(directory), None)))
        db = Database(legacy_config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        yield db


def test_predicate_aliases_and_legacy_schema():
    assert statistics_eligibility_predicate("h") == statistics_eligibility_sql(
        SimpleNamespace(_hand_provenance_columns=True), "h"
    )
    assert "h2.sourceResolved" in statistics_eligibility_predicate("h2")
    with pytest.raises(ValueError):
        statistics_eligibility_predicate("h; SELECT 1")
    db = SimpleNamespace(_hand_provenance_columns=False)
    queries = (
        analytics.compile_query(analytics.Query("opportunities"), "?", "sqlite"),
        analytics.compile_hand_ids(analytics.Query("opportunities"), "?", "sqlite"),
        analytics.compile_decision_ids(analytics.Query("opportunities"), "?", "sqlite"),
        analytics.compile_query(analytics.Query("total_profit"), "?", "sqlite"),
    )
    with sqlite3.connect(":memory:") as conn:
        conn.executescript(
            "CREATE TABLE Hands(id INTEGER); INSERT INTO Hands VALUES(1);"
            "CREATE TABLE HandsActions(handId INTEGER, playerId INTEGER, actionNo INTEGER);"
            "INSERT INTO HandsActions VALUES(1,1,1);"
            "CREATE TABLE Players(id INTEGER, name TEXT); INSERT INTO Players VALUES(1,'A');"
            "CREATE TABLE HandsPlayers(handId INTEGER, playerId INTEGER, totalProfit INTEGER);"
            "INSERT INTO HandsPlayers VALUES(1,1,17);"
        )
        for compiled in queries:
            legacy = analytics.for_database(db, compiled)
            assert "sourceResolved" not in legacy.sql
            conn.execute(legacy.sql, legacy.params).fetchall()
            if legacy.player_sql:
                assert "sourceResolved" not in legacy.player_sql
                assert conn.execute(legacy.player_sql, legacy.player_params).fetchone()[0] == 17


def _import_population(db, legacy_config, tmp_path):
    from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
    from fpdb_3_legacy.Importer import Importer

    imp = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    imp.database.disconnect()
    imp.database = db
    try:
        source = tmp_path / "synthetic.txt"
        source.write_text("\n".join(history("PokerStars", n) for n in range(1001, 1006)), encoding="utf-8")
        assert imp.addImportFile(str(source), source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
        assert imp.runImport()[0] == 5
    finally:
        imp.database = None
        imp.close()


def _assert_population(db, cursor):
    provisional = _provisional_update(db)
    clear = ("UPDATE Hands SET sourceResolved=NULL, sourceProvenance=NULL WHERE id=?" if db.backend == 4
             else "UPDATE Hands SET sourceResolved=NULL, sourceProvenance=NULL WHERE id=%s")
    cursor.execute("SELECT id FROM Hands ORDER BY siteHandNo")
    ids = [row[0] for row in cursor.fetchall()]
    cursor.execute(provisional, (ids[3],))
    cursor.execute(clear, (ids[4],))
    db.commit()
    eligible = [*ids[:3], ids[4]]
    cursor.execute(
        "SELECT a.handId, p.name, a.actionNo FROM HandsActions a JOIN Players p ON p.id=a.playerId "
        "ORDER BY a.handId, p.name, a.actionNo"
    )
    decisions = [tuple(row) for row in cursor.fetchall() if row[0] in eligible]
    query = analytics.Query("opportunities")
    assert analytics.run_hand_ids(db, query) == eligible
    assert sorted(analytics.run_decision_ids(db, query)) == sorted(decisions)
    assert analytics.run_query(db, query).total_opportunities == len(decisions)
    cursor.execute(
        "SELECT a.handId FROM HandsActions a JOIN HandsSituations s "
        "ON s.handId=a.handId AND s.actionNo=a.actionNo WHERE s.response='fold'"
    )
    fold_hands = [row[0] for row in cursor.fetchall() if row[0] in eligible]
    frequency = analytics.run_query(db, analytics.Query("fold_frequency"))
    assert frequency.total_opportunities == len(decisions)
    assert frequency.total_actions == len(fold_hands) > 0
    assert analytics.run_hand_ids(db, analytics.Query("fold_frequency"), include_numerator=True) == sorted(set(fold_hands))
    cursor.execute(
        "SELECT hp.handId, p.name, hp.totalProfit FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId"
    )
    expected_profit = {}
    for hand_id, name, profit in cursor.fetchall():
        if hand_id in eligible:
            expected_profit[name] = expected_profit.get(name, 0) + (profit or 0)
    money = analytics.run_query(db, analytics.Query("total_profit", group_by=("player",)))
    assert {row.group["player"]: row.value for row in money.rows} == expected_profit
    predicate = "(h2.sourceResolved = TRUE OR (h2.sourceResolved IS NULL AND h2.sourceProvenance IS NULL))"
    assert statistics_eligibility_sql(db, "h2") == predicate
    cursor.execute("SELECT h2.id FROM Hands h2 WHERE "
                   "(h2.sourceResolved = TRUE OR (h2.sourceResolved IS NULL AND h2.sourceProvenance IS NULL)) ORDER BY h2.id")
    assert [row[0] for row in cursor.fetchall()] == sorted(eligible)
    return ids, eligible, decisions


def _provisional_update(db):
    if db.backend == 4:
        return "UPDATE Hands SET sourceResolved=FALSE, sourceProvenance='provisional' WHERE id=?"
    return "UPDATE Hands SET sourceResolved=FALSE, sourceProvenance='provisional' WHERE id=%s"


def test_exact_population_hud_and_mutations(alias_db, legacy_config, tmp_path, monkeypatch):
    from fpdb_3_legacy.analytics_definitions import DefinitionRegistry, parse_definition

    db = alias_db
    cursor = db.get_cursor()
    if db.backend == 2:
        cursor.execute("SELECT VERSION(), @@lower_case_table_names")
        version, lower_case_table_names = cursor.fetchone()
        assert lower_case_table_names == 0
        print("SQL version", version, "lower_case_table_names", lower_case_table_names)
    else:
        cursor.execute("SELECT version()" if db.backend == 3 else "SELECT sqlite_version()")
        print("SQL version", cursor.fetchone()[0])
    _import_population(db, legacy_config, tmp_path)
    ids, eligible, decisions = _assert_population(db, cursor)
    query = analytics.Query("opportunities")

    registry = DefinitionRegistry()
    registry.add(parse_definition({"name": "alias_opportunities", "metric": "opportunities", "format": "count"}))
    provider = AnalyticsStatProvider(registry, use_aggregate_cache=False)
    binding = AnalyticsStatBinding("alias_opportunities", "alias_opportunities")
    scope = PlayerScope(site="PokerStars.COM", alias="Aster")
    expected_sample = sum(name == "Aster" for _, name, _ in decisions)
    cold = provider.compute(db, binding, scope)
    assert (cold.state, cold.sample, cold.raw) == (STATE_OK, expected_sample, float(expected_sample))
    assert provider.compute(db, binding, scope) == cold
    assert provider.counters.queries == 1 and provider.counters.cache_hits == 1

    # Mutate only the predicate. Case folds on PostgreSQL and SQLite, while
    # Linux MySQL/MariaDB reject the undeclared lowercase alias.
    with monkeypatch.context() as patch:
        patch.setattr(analytics, "_HAND_ELIGIBILITY", statistics_eligibility_predicate("h"))
        if db.backend == 2:
            with pytest.raises(Exception, match="Unknown column"):
                analytics.run_hand_ids(db, query)
        else:
            assert analytics.run_hand_ids(db, query) == eligible
    # Removing eligibility exposes the provisional hand on every engine.
    with monkeypatch.context() as patch:
        patch.setattr(analytics, "_HAND_ELIGIBILITY", "1=1")
        assert analytics.run_hand_ids(db, query) == ids
    assert analytics.run_hand_ids(db, query) == eligible

    cursor.execute(_provisional_update(db), (ids[0],))
    db.commit()
    assert provider.compute(db, binding, scope) == cold
    assert provider.invalidate("synthetic provenance change") == 1
    refreshed = provider.compute(db, binding, scope)
    removed = sum(hand == ids[0] and name == "Aster" for hand, name, _ in decisions)
    assert removed > 0
    assert (refreshed.state, refreshed.sample, refreshed.raw) == (
        STATE_OK, expected_sample - removed, float(expected_sample - removed)
    )
    assert provider.counters.queries == 2
    cursor.close()
