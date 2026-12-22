"""Final-street Stud call win frequency is attributed per player-hand."""

from pathlib import Path

from fpdb_3_legacy import analytics_definitions

FIXTURE = Path(__file__).parent / "fixtures" / "hands" / "pokerstars" / "stud" / "7stud.txt"


def test_stud7_final_street_call_win_frequency_matches_distinct_hand_pairs(importer, fresh_db) -> None:
    importer.addImportFile(str(FIXTURE), "PokerStars")
    stored, *_ = importer.runImport()
    assert stored

    definition = analytics_definitions.load_default_registry().resolve(
        "stud7_final_street_call_win_frequency_v1",
    )
    result = analytics_definitions.run_definition(fresh_db, definition)
    assert len(result.rows) == 1
    row = result.rows[0]

    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT COUNT(DISTINCT A.handId), "
        "COUNT(DISTINCT CASE WHEN HP.wonAtSD THEN A.handId END) "
        "FROM HandsActions A "
        "JOIN Hands H ON H.id=A.handId "
        "JOIN Gametypes G ON G.id=H.gametypeId "
        "JOIN HandsPlayers HP ON HP.handId=A.handId AND HP.playerId=A.playerId "
        "WHERE G.base='stud' AND G.category IN ('studhi','studhilo','razz') "
        "AND A.street=4 AND A.actionType='calls' AND HP.sawShowdown=1",
    )
    expected_opportunities, expected_wins = cursor.fetchone()
    assert row.opportunities == expected_opportunities
    assert row.actions == expected_wins
    assert row.opportunities >= row.actions
