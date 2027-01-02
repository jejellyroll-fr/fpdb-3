from types import SimpleNamespace

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.hand_provenance import (
    SourceDeclaration,
    SourceKind,
    SourceReason,
    eligible_for_statistics,
    load_hand_provenance,
    resolve_provenance,
    store_hand_provenance,
)
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_stars_room_boundaries_2163 import history


def test_import_and_reload_provenance(tmp_path, importer, fresh_db, legacy_config):
    path = tmp_path / "synthetic.txt"
    path.write_text(history("PokerStars", 1001))
    assert importer.addImportFile(str(path))
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT id, sourceResolved FROM Hands")
        hand_id, resolved = cursor.fetchone()
    finally:
        cursor.close()
    assert not resolved
    decision = load_hand_provenance(fresh_db, hand_id)
    assert decision.reason == SourceReason.COMPATIBILITY
    assert hand_factory(hand_id, legacy_config, fresh_db).source_provenance == decision

    declared = resolve_provenance(
        text_format="PokerStars",
        header_room="PokerStars",
        declaration=SourceDeclaration("PokerStars.FR", SourceKind.NATIVE, id_namespace="stars-fr"),
    )
    with fresh_db.transaction():
        store_hand_provenance(fresh_db, [SimpleNamespace(dbid_hands=hand_id, source_provenance=declared)])
    assert hand_factory(hand_id, legacy_config, fresh_db).source_provenance == declared
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT sourceResolved FROM Hands")
        assert cursor.fetchone()[0]
    finally:
        cursor.close()


def test_existing_rows_remain_unknown_after_migration(tmp_path, importer, fresh_db):
    path = tmp_path / "synthetic.txt"
    path.write_text(history("PokerStars", 1001))
    assert importer.addImportFile(str(path))
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT id FROM Hands")
        hand_id = cursor.fetchone()[0]
        cursor.execute("ALTER TABLE Hands DROP COLUMN sourceProvenance")
        cursor.execute("ALTER TABLE Hands DROP COLUMN sourceResolved")
    finally:
        cursor.close()
    fresh_db.__dict__.pop("_hand_provenance_columns", None)
    assert load_hand_provenance(fresh_db, hand_id) is None
    fresh_db.ensure_hands_columns()
    fresh_db.ensure_hands_columns()
    fresh_db.__dict__.pop("_hand_provenance_columns", None)
    assert load_hand_provenance(fresh_db, hand_id) is None
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT sourceProvenance, sourceResolved FROM Hands")
        assert cursor.fetchone() == (None, None)
    finally:
        cursor.close()


def test_provisional_hands_do_not_feed_caches_or_live_hud(tmp_path, importer, fresh_db, monkeypatch):
    import importlib

    module = importlib.import_module("fpdb_3_legacy.Importer")
    sent = []

    class Sender:
        def send_hand_id(self, hand_id, *args):
            sent.append(hand_id)

    monkeypatch.setattr(module, "ZMQSender", Sender)
    importer.callHud = True
    original = PokerStars.processHand

    def parse(self, text):
        hand = original(self, text)
        hand.callHud = True
        hand.cacheSessions = True
        if "#1001" in text:
            hand.source_provenance = resolve_provenance(
                text_format="PokerStars", header_room="PokerStars",
                declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE),
            )
        else:
            from dataclasses import replace
            hand.source_provenance = replace(hand.source_provenance, reason=SourceReason.EXPLICIT)
        return hand

    monkeypatch.setattr(PokerStars, "processHand", parse)
    path = tmp_path / "mixed.txt"
    path.write_text("\n".join([history("PokerStars", 1001), history("PokerStars", 1002)]))
    assert importer.addImportFile(str(path))
    assert importer.runImport()[0] == 2
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT id, sourceResolved FROM Hands ORDER BY id")
        rows = cursor.fetchall()
        assert [bool(row[1]) for row in rows] == [True, False]
        assert sent == [rows[0][0]]
        cursor.execute("SELECT SUM(n) FROM HudCache")
        assert cursor.fetchone()[0] == 2
        cursor.execute("SELECT SUM(n) FROM CardsCache")
        assert cursor.fetchone()[0] == 2
        from fpdb_3_legacy.sql_queries_cash_profit import period_results_queries

        query = period_results_queries()["periodResultsHands"]
        for token, value in {
            "<player_test>": "(SELECT id FROM Players)",
            "<startdate_test>": "2000-01-01",
            "<enddate_test>": "2099-12-31",
            "<limit_test>": "", "<game_test>": "", "<currency_test>": "", "<seats_test>": "",
        }.items():
            query = query.replace(token, value)
        cursor.execute(query)
        assert {row[0] for row in cursor.fetchall()} == {rows[0][0]}
        fresh_db.rebuild_hand_caches()
        cursor.execute("SELECT SUM(n) FROM HudCache")
        assert cursor.fetchone()[0] == 2
        _assert_report_filters(cursor, rows[0][0])
    finally:
        cursor.close()


def _assert_report_filters(cursor, resolved_id):
    from fpdb_3_legacy.SQL import Sql

    queries = Sql(db_server="sqlite").query
    session_query = queries["sessionStats"]
    for token, value in {
        "<ampersand_s>": "%s", "<player_test>": "(SELECT id FROM Players)",
        "<datestest>": "BETWEEN '2000-01-01' AND '2099-12-31'",
        "<limit_test>": "", "<game_test>": "", "<seats_test>": "", "<currency_test>": "",
    }.items():
        session_query = session_query.replace(token, value)
    cursor.execute(session_query)
    assert {row[0] for row in cursor.fetchall()} == {resolved_id}
    cursor.execute("SELECT siteId FROM Gametypes LIMIT 1")
    site_id = cursor.fetchone()[0]
    cursor.execute("SELECT name FROM Players WHERE siteId=? LIMIT 1", (site_id,))
    name = cursor.fetchone()[0]
    cursor.execute(queries["getCategoryBySiteAndPlayerRing"], (site_id, name))
    assert cursor.fetchall()
    cursor.execute("UPDATE Hands SET sourceResolved=FALSE")
    cursor.execute(queries["getCategoryBySiteAndPlayerRing"], (site_id, name))
    assert cursor.fetchall() == []
    cursor.execute(session_query)
    assert cursor.fetchall() == []
def test_malformed_provenance_is_unresolved(tmp_path, importer, fresh_db, legacy_config):
    import pytest

    from fpdb_3_legacy.hand_provenance import HandProvenance

    for record in ([], None, "invalid"):
        with pytest.raises((ValueError, AttributeError)):
            HandProvenance.from_record(record)
    path = tmp_path / "hand.txt"
    path.write_text(history("PokerStars", 1001))
    assert importer.addImportFile(str(path))
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT id FROM Hands")
        hand_id = cursor.fetchone()[0]
        cursor.execute("UPDATE Hands SET sourceProvenance = '[]'")
        invalid = load_hand_provenance(fresh_db, hand_id)
        assert invalid.reason == SourceReason.INVALID_STORED
        assert not invalid.resolved
        assert not eligible_for_statistics(SimpleNamespace(source_provenance=invalid))
        assert not eligible_for_statistics(hand_factory(hand_id, legacy_config, fresh_db))
    finally:
        cursor.close()


def test_missing_or_inconsistent_provenance_flags_do_not_certify_hands(tmp_path, importer, fresh_db):
    import json

    from fpdb_3_legacy.hand_provenance import statistics_eligibility_sql
    from fpdb_3_legacy.SQL import Sql

    path = tmp_path / "synthetic.txt"
    path.write_text(history("PokerStars", 1001))
    assert importer.addImportFile(str(path), source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT id, sourceProvenance FROM Hands")
        hand_id, declared = cursor.fetchone()
        assert json.loads(declared)["reason"] == "declared"
        predicate = statistics_eligibility_sql(fresh_db)
        cursor.execute("SELECT siteId FROM Gametypes LIMIT 1")
        site_id = cursor.fetchone()[0]
        report_query = Sql(db_server="sqlite").query["getCategoryBySiteAndPlayerRing"]
        for record, flag, eligible, reason in (
            (None, None, True, None),
            (None, 1, False, SourceReason.INVALID_STORED),
            (None, 0, False, SourceReason.INVALID_STORED),
            (declared, None, False, SourceReason.INVALID_STORED),
            (declared, 0, False, SourceReason.INVALID_STORED),
            (declared, 1, True, SourceReason.DECLARED),
        ):
            cursor.execute("UPDATE Hands SET sourceProvenance=?, sourceResolved=? WHERE id=?", (record, flag, hand_id))
            # The predicate is generated by statistics_eligibility_sql with its fixed default alias.
            cursor.execute(f"SELECT h.id FROM Hands h WHERE {predicate}")  # nosec B608  # nosemgrep
            assert bool(cursor.fetchall()) == eligible
            cursor.execute(report_query, (site_id, "Aster"))
            assert bool(cursor.fetchall()) == eligible
            loaded = load_hand_provenance(fresh_db, hand_id)
            assert (loaded.reason if loaded else None) == reason
    finally:
        cursor.close()


def test_format_compatibility_is_not_native_proof_or_statistical_evidence():
    from fpdb_3_legacy.hand_provenance import eligible_for_statistics

    decision = resolve_provenance(text_format="PokerStars", header_room="PokerStars", compatible_room="PokerStars")
    assert not decision.resolved
    assert decision.reason == SourceReason.COMPATIBILITY
    assert not eligible_for_statistics(SimpleNamespace(source_provenance=decision))
    assert eligible_for_statistics(SimpleNamespace(source_provenance=None))


def test_compatibility_never_feeds_statistics_even_with_legacy_null_flag(tmp_path, importer, fresh_db, monkeypatch):
    import importlib

    from fpdb_3_legacy.hand_provenance import statistics_eligibility_sql

    module = importlib.import_module("fpdb_3_legacy.Importer")
    sent = []

    class Sender:
        def send_hand_id(self, hand_id, *args):
            sent.append(hand_id)

    original = PokerStars.processHand

    def parse(self, text):
        hand = original(self, text)
        hand.callHud = True
        hand.cacheSessions = True
        return hand

    monkeypatch.setattr(module, "ZMQSender", Sender)
    monkeypatch.setattr(PokerStars, "processHand", parse)
    importer.callHud = True
    path = tmp_path / "synthetic.txt"
    path.write_text(history("PokerStars", 1001))
    assert importer.addImportFile(str(path))
    assert importer.runImport()[0] == 1
    assert not sent
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT id, sourceResolved FROM Hands")
        hand_id, resolved = cursor.fetchone()
        assert resolved == 0
        predicate = statistics_eligibility_sql(fresh_db)
        assert predicate == "((h.sourceResolved = TRUE AND h.sourceProvenance IS NOT NULL) OR (h.sourceResolved IS NULL AND h.sourceProvenance IS NULL))"
        cursor.execute("SELECT h.id FROM Hands h WHERE "
                       "((h.sourceResolved = TRUE AND h.sourceProvenance IS NOT NULL) OR (h.sourceResolved IS NULL AND h.sourceProvenance IS NULL))")
        assert cursor.fetchall() == []
        cursor.execute("UPDATE Hands SET sourceResolved=NULL WHERE id=?", (hand_id,))
        cursor.execute("SELECT h.id FROM Hands h WHERE "
                       "((h.sourceResolved = TRUE AND h.sourceProvenance IS NOT NULL) OR (h.sourceResolved IS NULL AND h.sourceProvenance IS NULL))")
        assert cursor.fetchall() == []
        fresh_db.rebuild_hand_caches()
        cursor.execute("SELECT COUNT(*) FROM HudCache")
        assert cursor.fetchone() == (0,)
        cursor.execute("UPDATE Hands SET sourceProvenance=NULL WHERE id=?", (hand_id,))
        cursor.execute("SELECT h.id FROM Hands h WHERE "
                       "((h.sourceResolved = TRUE AND h.sourceProvenance IS NOT NULL) OR (h.sourceResolved IS NULL AND h.sourceProvenance IS NULL))")
        assert cursor.fetchall() == [(hand_id,)]
    finally:
        cursor.close()


def test_filename_and_equal_ids_do_not_establish_provenance(legacy_config):
    first = PokerStars(legacy_config, in_path="Full Tilt Poker.txt", autostart=False)
    second = PokerStars(legacy_config, in_path="PokerStars.txt", autostart=False)
    a = first.processHand(history("PokerStars", 1001)).source_provenance
    b = second.processHand(history("PokerStars", 1001)).source_provenance
    assert a == b and not a.resolved and a.room is None
    explicit = resolve_provenance(text_format="PokerStars", header_room="Full Tilt Poker")
    assert explicit.room == "Full Tilt Poker" and not explicit.resolved and explicit.id_namespace is None


def test_query_fallback_does_not_change_shared_sql():
    from fpdb_3_legacy.hand_provenance import adapt_queries_for_provenance

    sql = SimpleNamespace(query={
        "report": "WHERE ((h.sourceResolved = TRUE AND h.sourceProvenance IS NOT NULL) OR (h.sourceResolved IS NULL AND h.sourceProvenance IS NULL))"
    })
    db = SimpleNamespace(sql=sql, is_connected=lambda: True, _get_table_columns=lambda _table: set())
    adapt_queries_for_provenance(db)
    assert db.sql.query["report"] == "WHERE 1=1"
    assert "sourceResolved" in sql.query["report"]


def test_hud_session_query_filters_other_hands_on_all_backends():
    from fpdb_3_legacy.database_hud_stats import DatabaseHudStatsMixin
    from fpdb_3_legacy.SQL import Sql

    def check_backend(backend):
        queries = Sql(db_server=backend).query
        seen = []

        class Cursor:
            description = [("player_id",)]

            def execute(self, query, _params):
                seen.append(query)

            def fetchone(self):
                return None

        db = SimpleNamespace(
            sql=SimpleNamespace(query=queries), db_server=backend,
            _get_table_columns=lambda _table: {"sourceProvenance", "sourceResolved"},
            hand_1day_ago=0, get_cursor=Cursor,
            hero_hands_only_user_ids=lambda: (),
        )
        DatabaseHudStatsMixin.get_stats_from_hand_session(db, 1, {}, None, "A", 1, 10, "A", 1, 10)
        assert (
            "AND ((h2.sourceResolved = TRUE AND h2.sourceProvenance IS NOT NULL) OR (h2.sourceResolved IS NULL AND h2.sourceProvenance IS NULL))"
            in seen[0]
        )

    for backend in ("sqlite", "mysql", "postgresql"):
        check_backend(backend)
