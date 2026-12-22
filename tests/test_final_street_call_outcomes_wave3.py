"""Independent outcome edge cases for distinct final-street call rates (#1497)."""
from pathlib import Path

from fpdb_3_legacy import analytics_definitions, hud_analytics_stats

FIXTURE = Path(__file__).parent / "fixtures" / "hands" / "pokerstars" / "stud" / "7stud.txt"
WIN = "stud7_final_street_call_win_frequency_v1"
COVERAGE = "stud7_final_street_call_showdown_coverage_v1"


def _import_text(importer, tmp_path, text, hand_id, name="case.txt"):
    path = tmp_path / name
    path.write_text(text.replace("3234567890", str(hand_id)), encoding="utf-8")
    importer.addImportFile(str(path), "PokerStars")
    stored, *_ = importer.runImport()
    assert stored == 1


def _rows(db, name):
    definition = analytics_definitions.load_default_registry().resolve(name)
    result = analytics_definitions.run_definition(db, definition)
    return {
        (row.group["site"], row.group["game"], row.group["player"]): (row.opportunities, row.actions)
        for row in result.rows
    }


def test_multiple_final_call_rows_for_same_hand_count_once(importer, fresh_db, tmp_path):
    # Duplicate a real final call row with a new actionNo. This isolates the
    # grain test from parser betting legality while preserving its source row.
    _import_text(importer, tmp_path, FIXTURE.read_text(encoding="utf-8"), 3234567901, "duplicate-call.txt")
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    hand_id = cursor.fetchone()[0]
    cursor.execute("SELECT id FROM Players WHERE name='Player3'")
    player_id = cursor.fetchone()[0]
    cursor.execute(
        """INSERT INTO HandsActions (
            handId, playerId, street, actionNo, streetActionNo, actionId, amount,
            raiseTo, amountCalled, numDiscarded, cardsDiscarded, allIn, actionType,
            toCall, potBefore, potAfter, sizingBp, position, relativePosition,
            inPosition, effectiveStack, effectiveStackBB, sprBefore, isAggressor,
            facingActionType, facingAmount, facingSizingBp, raiserCount,
            callerCount, playersInHand
        )
        SELECT handId, playerId, street, actionNo + 1, streetActionNo + 1,
            actionId, amount, raiseTo, amountCalled, numDiscarded, cardsDiscarded,
            allIn, actionType, toCall, potBefore, potAfter, sizingBp, position,
            relativePosition, inPosition, effectiveStack, effectiveStackBB, sprBefore,
            isAggressor, facingActionType, facingAmount, facingSizingBp, raiserCount,
            callerCount, playersInHand
        FROM HandsActions
        WHERE handId=? AND playerId=? AND street=4
        ORDER BY actionNo DESC LIMIT 1""",
        (hand_id, player_id),
    )
    cursor.execute("SELECT COUNT(*) FROM HandsActions WHERE handId=? AND playerId=? AND street=4", (hand_id, player_id))
    assert cursor.fetchone()[0] == 3  # original call plus controlled duplicate; plus any other river event row
    rows = _rows(fresh_db, WIN)
    # Distinct hand grain means duplicating an action row cannot double count.
    assert rows[("PokerStars.COM", "studhi", "Player3")] == (1, 0)


def test_split_share_positive_won_at_showdown_counts_as_win(importer, fresh_db, tmp_path):
    _import_text(importer, tmp_path, FIXTURE.read_text(encoding="utf-8"), 3234567902, "split-outcome-control.txt")
    cursor = fresh_db.get_cursor()
    # Controlled positive share for the calling player represents a split-pot
    # collectee. This tests metric semantics, not hand evaluator split parsing.
    cursor.execute("UPDATE HandsPlayers SET wonAtSD=1 WHERE playerId=(SELECT id FROM Players WHERE name='Player3')")
    rows = _rows(fresh_db, WIN)
    assert rows[("PokerStars.COM", "studhi", "Player3")] == (1, 1)
    # Player1 won the original hand but made no final-street call.
    assert ("PokerStars.COM", "studhi", "Player1") not in rows


def test_no_showdown_outcome_is_unknown_not_a_loss(importer, fresh_db, tmp_path):
    _import_text(importer, tmp_path, FIXTURE.read_text(encoding="utf-8"), 3234567903, "unknown-outcome.txt")
    cursor = fresh_db.get_cursor()
    cursor.execute("UPDATE HandsPlayers SET sawShowdown=0 WHERE playerId=(SELECT id FROM Players WHERE name='Player3')")
    assert _rows(fresh_db, WIN) == {}
    assert _rows(fresh_db, COVERAGE)[("PokerStars.COM", "studhi", "Player3")] == (1, 0)


def test_no_final_street_call_has_empty_population(importer, fresh_db, tmp_path):
    text = FIXTURE.read_text(encoding="utf-8").replace("Player3: calls $2.00\n*** SHOW DOWN ***", "Player3: folds\n*** SHOW DOWN ***", 1)
    _import_text(importer, tmp_path, text, 3234567904, "no-final-call.txt")
    assert _rows(fresh_db, WIN) == {}
    assert _rows(fresh_db, COVERAGE) == {}


def test_non_stud_category_is_excluded_from_final_street_metric(importer, fresh_db, tmp_path):
    _import_text(importer, tmp_path, FIXTURE.read_text(encoding="utf-8"), 3234567905, "non-stud-filter-control.txt")
    cursor = fresh_db.get_cursor()
    # Catalog/report scope control: re-label the isolated test gametype as a
    # hold family to exercise the exact non-Stud applicability gate. This is
    # not a native Hold'em parser or legacy-counter parity claim.
    cursor.execute("UPDATE Gametypes SET base='hold', category='holdem'")
    assert _rows(fresh_db, WIN) == {}
    assert _rows(fresh_db, COVERAGE) == {}


def test_native_holdem_fixture_is_excluded_from_stud_call_metrics(importer, fresh_db):
    holdem_fixture = Path(__file__).parent / "fixtures" / "hands" / "pokerstars" / "holdem" / "cash_nl_6max.txt"
    importer.addImportFile(str(holdem_fixture), "PokerStars")
    stored, *_ = importer.runImport()
    assert stored
    assert _rows(fresh_db, WIN) == {}
    assert _rows(fresh_db, COVERAGE) == {}

    binding = hud_analytics_stats.AnalyticsStatBinding.from_attributes(
        {
            "_stat_name": "stud_call_win",
            "data_source": "analytics",
            "data_definition": WIN,
        }
    )
    assert binding is not None
    provider = hud_analytics_stats.AnalyticsStatProvider()
    scope = hud_analytics_stats.PlayerScope(alias="Player1", site="PokerStars")
    hud_value = provider.compute(fresh_db, binding, scope)
    report_value = provider.report_entry(fresh_db, binding, scope)
    assert hud_value.state == hud_analytics_stats.STATE_UNSUPPORTED
    assert "grouped by site, game, player" in hud_value.reason
    assert report_value["name"] == WIN
