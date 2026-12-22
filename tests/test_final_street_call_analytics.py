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
    # Independent reading of fixture #3234567890: Player3 calls on RIVER,
    # then mucks after Player1 bets; Player1 wins. Player2 folded on fifth.
    # The final-call population therefore contains exactly one known losing
    # call and no winning final-street call.
    assert actual["Player3"] == (1, 0)
    assert "Player1" not in actual
    assert "Player2" not in actual

    coverage_definition = analytics_definitions.load_default_registry().resolve(
        "stud7_final_street_call_showdown_coverage_v1",
    )
    coverage = analytics_definitions.run_definition(fresh_db, coverage_definition)
    coverage_by_player = {row.group["player"]: (row.opportunities, row.actions) for row in coverage.rows}
    assert coverage_by_player["Player3"] == (1, 1)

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


def test_stud7_final_street_call_positive_share_is_a_win(importer, fresh_db, tmp_path) -> None:
    # Turn the native fixture's river bet/call into a bet by the eventual
    # winner followed by Player3's call. Keep the original showdown result.
    text = FIXTURE.read_text(encoding="utf-8")
    text = text.replace("3234567890", "3234567891")
    before_river, river_and_after = text.split("*** RIVER ***", 1)
    river_and_after = river_and_after.replace(
        "Player3: checks\nPlayer1: bets $2.00\nPlayer3: calls $2.00",
        "Player3: bets $2.00\nPlayer1: calls $2.00",
        1,
    )
    text = before_river + "*** RIVER ***" + river_and_after
    path = tmp_path / "stud7-positive-final-call.txt"
    path.write_text(text, encoding="utf-8")
    importer.addImportFile(str(path), "PokerStars")
    stored, *_ = importer.runImport()
    assert stored

    definition = analytics_definitions.load_default_registry().resolve(
        "stud7_final_street_call_win_frequency_v1",
    )
    result = analytics_definitions.run_definition(fresh_db, definition)
    actual = {row.group["player"]: (row.opportunities, row.actions) for row in result.rows}
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT A.street,A.actionType,G.base,G.category,HP.sawShowdown,HP.wonAtSD,P.name "
        "FROM HandsActions A JOIN Hands H ON H.id=A.handId JOIN Gametypes G ON G.id=H.gametypeId "
        "JOIN HandsPlayers HP ON HP.handId=A.handId AND HP.playerId=A.playerId "
        "JOIN Players P ON P.id=A.playerId ORDER BY A.actionNo",
    )
    print(cursor.fetchall())
    print(actual)
    # Player1 calls on seventh and collects; Player3's original river call is
    # absent in this synthetic positive control.
    assert actual["Player1"] == (1, 1)
    assert "Player3" not in actual
