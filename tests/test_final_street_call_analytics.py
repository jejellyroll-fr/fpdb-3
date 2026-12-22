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
    actual = {row.group["player"]: (row.opportunities, row.actions) for row in result.rows}

    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT P.name, COUNT(DISTINCT A.handId), "
        "COUNT(DISTINCT CASE WHEN HP.wonAtSD THEN A.handId END) "
        "FROM HandsActions A "
        "JOIN Hands H ON H.id=A.handId "
        "JOIN Gametypes G ON G.id=H.gametypeId "
        "JOIN Players P ON P.id=A.playerId "
        "JOIN HandsPlayers HP ON HP.handId=A.handId AND HP.playerId=A.playerId "
        "WHERE G.base='stud' AND G.category IN ('studhi','studhilo','razz') "
        "AND A.street=4 AND A.actionType='calls' AND HP.sawShowdown=1 GROUP BY P.name",
    )
    expected = {name: (opportunities, wins) for name, opportunities, wins in cursor.fetchall()}
    assert actual == expected
    assert all(opportunities >= wins for opportunities, wins in actual.values())
