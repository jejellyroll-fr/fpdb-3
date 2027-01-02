"""Reconcile independently labelled flop c-bet responses after SQL reload."""

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from tests import test_study_provenance_2164


def _hand(number, fold):
    response = (
        "Beryl: folds\nUncalled bet ($0.40) returned to Aster\nAster collected $0.60 from pot\n"
        "*** SUMMARY ***\nTotal pot $0.60 | Rake $0.00\n"
        "Board [2c 7d Jh]\nSeat 1: Aster collected ($0.60)\nSeat 2: Beryl folded on the Flop\n"
        if fold else
        "Beryl: calls $0.40\n*** TURN *** [2c 7d Jh] [Qs]\nBeryl: checks\nAster: checks\n"
        "*** RIVER *** [2c 7d Jh Qs] [9c]\nBeryl: checks\nAster: checks\n"
        "*** SHOW DOWN ***\nAster: shows [As Kc] (high card Ace)\nBeryl: mucks\n"
        "Aster collected $1.40 from pot\n*** SUMMARY ***\nTotal pot $1.40 | Rake $0.00\n"
        "Board [2c 7d Jh Qs 9c]\nSeat 1: Aster showed [As Kc] and won ($1.40)\nSeat 2: Beryl mucked\n"
    )
    return f"""PokerStars Hand #{number}: Hold'em No Limit ($0.05/$0.10 USD) - 2026/01/01 12:00:00 ET
Table 'Synthetic' 2-max Seat #1 is the button
Seat 1: Aster ($10.00 in chips)
Seat 2: Beryl ($10.00 in chips)
Aster: posts small blind $0.05
Beryl: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Aster [As Kc]
Aster: raises $0.20 to $0.30
Beryl: calls $0.20
*** FLOP *** [2c 7d Jh]
Beryl: checks
Aster: bets $0.40
{response}"""


def _assert_research_outcomes(db, first, second):
    from fpdb_3_legacy.analytics_query import Query, run_decision_ids

    filters = {"street": "flop", "situation": "facing_cbet", "player": "Beryl"}
    for response, hand_id in (("fold", first), ("call", second)):
        query = Query("fold_frequency", {**filters, "response": response})
        assert run_decision_ids(db, query) == [(hand_id, "Beryl", 7)]


def _assert_projections(db):
    from fpdb_3_legacy.analytics_query import Query, run_decision_ids, run_query
    from fpdb_3_legacy.hud_analytics_stats import AnalyticsStatBinding, AnalyticsStatProvider, PlayerScope
    from fpdb_3_legacy.stats_postflop import fold_to_cbet_flop

    cursor = db.get_cursor()
    try:
        cursor.execute("SELECT id FROM Hands ORDER BY siteHandNo")
        first, second = [row[0] for row in cursor.fetchall()]
        cursor.execute(
            "SELECT h.siteHandNo, p.name, hp.foldToStreet1CBChance, hp.foldToStreet1CBDone "
            "FROM HandsPlayers hp JOIN Hands h ON h.id=hp.handId JOIN Players p ON p.id=hp.playerId "
            "ORDER BY h.siteHandNo, p.name"
        )
        assert [(str(h), p, bool(c), bool(d)) for h, p, c, d in cursor.fetchall()] == [
            ("7003", "Aster", False, False), ("7003", "Beryl", True, True),
            ("7004", "Aster", False, False), ("7004", "Beryl", True, False),
        ]
        cursor.execute(
            "SELECT p.id, p.name, SUM(hc.foldToStreet1CBChance), SUM(hc.foldToStreet1CBDone) "
            "FROM HudCache hc JOIN Players p ON p.id=hc.playerId GROUP BY p.id, p.name ORDER BY p.name"
        )
        rows = cursor.fetchall()
        assert [(name, int(c), int(d)) for _, name, c, d in rows] == [("Aster", 0, 0), ("Beryl", 2, 1)]
        player = rows[1][0]
        query = Query("fold_frequency", {"street": "flop", "situation": "facing_cbet", "player": "Beryl"})
        ids = set(run_decision_ids(db, query))
        assert ids == {(first, "Beryl", 7), (second, "Beryl", 7)}
        _assert_research_outcomes(db, first, second)
        result = run_query(db, query).rows[0]
        assert (result.actions, result.opportunities) == (1, 2)
        hud = db.get_stats_from_hand(first, num_seats=2)
        formatted = fold_to_cbet_flop(hud, player)
        assert formatted[1] == "50.0" and formatted[4] == "(1/2)"
        value = AnalyticsStatProvider(use_aggregate_cache=False).compute(
            db, AnalyticsStatBinding("fold_to_cbet_flop", "fold_to_cbet_flop", min_sample=1),
            PlayerScope(alias="Beryl", site="PokerStars.COM"),
        )
        assert value.available and (value.numerator, value.sample) == (1, 2)
        assert value.text == "50%"
    finally:
        cursor.close()


def _check_swapped_research_responses(db):
    from fpdb_3_legacy.analytics_query import Query, _placeholder, run_query

    cursor = db.get_cursor()
    mark = _placeholder(db)
    try:
        cursor.execute("SELECT id FROM Hands ORDER BY siteHandNo")
        first, second = [row[0] for row in cursor.fetchall()]
        update = "UPDATE HandsSituations SET response=? WHERE handId=? AND actionNo=7".replace("?", mark)
        cursor.execute(update, ("call", first))
        cursor.execute(update, ("fold", second))
        query = Query("fold_frequency", {"street": "flop", "situation": "facing_cbet", "player": "Beryl"})
        result = run_query(db, query).rows[0]
        assert (result.actions, result.opportunities) == (1, 2)
        with pytest.raises(AssertionError):
            _assert_research_outcomes(db, first, second)
    finally:
        db.rollback()
        cursor.close()


def _check_swapped_responses(db):
    from fpdb_3_legacy.analytics_query import _placeholder

    cursor = db.get_cursor()
    mark = _placeholder(db)
    try:
        cursor.execute(
            "SELECT hp.handId, hp.playerId FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId "
            "JOIN Hands h ON h.id=hp.handId WHERE p.name='Beryl' ORDER BY h.siteHandNo"
        )
        (first, player), (second, _) = cursor.fetchall()
        update = "UPDATE HandsPlayers SET foldToStreet1CBDone=? WHERE handId=? AND playerId=?".replace("?", mark)
        cursor.execute(update, (False, first, player))
        cursor.execute(update, (True, second, player))
        cursor.execute(
            "SELECT SUM(CASE WHEN foldToStreet1CBDone THEN 1 ELSE 0 END) FROM HandsPlayers WHERE playerId=?".replace("?", mark),
            (player,),
        )
        assert cursor.fetchone()[0] == 1
        with pytest.raises(AssertionError):
            _assert_projections(db)
    finally:
        db.rollback()
        cursor.close()


def test_flop_cbet_response_projections(study_db, legacy_config, tmp_path):
    from fpdb_3_legacy.Importer import Importer

    source = tmp_path / "synthetic.txt"
    source.write_text("\n".join((_hand(7003, True), _hand(7004, False))), encoding="utf-8")
    declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    try:
        assert importer.addImportFile(str(source), source_declaration=declaration)
        assert importer.runImport()[0] == 2
        study_db.commit()
        _assert_projections(study_db)
        duplicate = tmp_path / "duplicate.txt"
        duplicate.write_bytes(source.read_bytes())
        assert importer.addImportFile(str(duplicate), source_declaration=declaration)
        assert importer.runImport()[:2] == (0, 2)
    finally:
        importer.database = None
        importer.close()
    restarted = Database(legacy_config)
    try:
        _assert_projections(restarted)
        restarted.rebuild_hand_caches()
        _assert_projections(restarted)
        _check_swapped_research_responses(restarted)
        _check_swapped_responses(restarted)
        _assert_projections(restarted)
    finally:
        restarted.disconnect()


study_db = test_study_provenance_2164.study_db
