"""Final-street Stud call win frequency is attributed per player-hand."""

from pathlib import Path

from fpdb_3_legacy import analytics_definitions
from tests.helpers.declared_history import add_declared_fixture

FIXTURE = Path(__file__).parent / "fixtures" / "hands" / "pokerstars" / "stud" / "7stud.txt"
RAZZ_FIXTURE = Path(__file__).parent / "fixtures" / "hands" / "pokerstars" / "stud" / "razz.txt"


def test_stud7_final_street_call_win_frequency_matches_distinct_hand_pairs(importer, fresh_db) -> None:
    add_declared_fixture(importer, FIXTURE, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored

    definition = analytics_definitions.load_default_registry().resolve(
        "stud7_final_street_call_win_frequency_v1",
    )
    result = analytics_definitions.run_definition(fresh_db, definition)
    actual = {
        (row.group["site"], row.group["game"], row.group["player"]): (row.opportunities, row.actions)
        for row in result.rows
    }
    # Independent reading of fixture #3234567890: Player3 calls on RIVER,
    # then mucks after Player1 bets; Player1 wins. Player2 folded on fifth.
    # The final-call population therefore contains exactly one known losing
    # call and no winning final-street call.
    assert actual[("PokerStars.COM", "studhi", "Player3")] == (1, 0)
    assert ("PokerStars.COM", "studhi", "Player1") not in actual
    assert ("PokerStars.COM", "studhi", "Player2") not in actual

    coverage_definition = analytics_definitions.load_default_registry().resolve(
        "stud7_final_street_call_showdown_coverage_v1",
    )
    coverage = analytics_definitions.run_definition(fresh_db, coverage_definition)
    coverage_by_player = {
        (row.group["site"], row.group["game"], row.group["player"]): (row.opportunities, row.actions)
        for row in coverage.rows
    }
    assert coverage_by_player[("PokerStars.COM", "studhi", "Player3")] == (1, 1)

    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT S.name, G.category, P.name, COUNT(DISTINCT A.handId), "
        "COUNT(DISTINCT CASE WHEN HP.wonAtSD THEN A.handId END) "
        "FROM HandsActions A "
        "JOIN Hands H ON H.id=A.handId "
        "JOIN Gametypes G ON G.id=H.gametypeId "
        "JOIN Players P ON P.id=A.playerId JOIN Sites S ON S.id=G.siteId "
        "JOIN HandsPlayers HP ON HP.handId=A.handId AND HP.playerId=A.playerId "
        "WHERE G.base='stud' AND G.category IN ('studhi','studhilo','razz') "
        "AND A.street=4 AND A.actionType='calls' AND HP.sawShowdown=1 GROUP BY S.name,G.category,P.name",
    )
    expected = {
        (site, game, name): (opportunities, wins)
        for site, game, name, opportunities, wins in cursor.fetchall()
    }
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
    add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored

    definition = analytics_definitions.load_default_registry().resolve(
        "stud7_final_street_call_win_frequency_v1",
    )
    result = analytics_definitions.run_definition(fresh_db, definition)
    actual = {
        (row.group["site"], row.group["game"], row.group["player"]): (row.opportunities, row.actions)
        for row in result.rows
    }
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT A.street,A.actionType,G.base,G.category,HP.sawShowdown,HP.wonAtSD,P.name "
        "FROM HandsActions A JOIN Hands H ON H.id=A.handId JOIN Gametypes G ON G.id=H.gametypeId "
        "JOIN HandsPlayers HP ON HP.handId=A.handId AND HP.playerId=A.playerId "
        "JOIN Players P ON P.id=A.playerId ORDER BY A.actionNo",
    )
    # Player1 calls on seventh and collects; Player3's original river call is
    # absent in this synthetic positive control.
    assert actual[("PokerStars.COM", "studhi", "Player1")] == (1, 1)
    assert ("PokerStars.COM", "studhi", "Player3") not in actual


def test_sixth_street_only_call_is_not_a_final_street_call(importer, fresh_db, tmp_path) -> None:
    raw = FIXTURE.read_text(encoding="utf-8").replace("3234567890", "3234567892")
    raw = raw.replace(
        "Player3: checks\nPlayer1: bets $2.00\nPlayer3: calls $2.00\n*** SHOW DOWN ***",
        "Player3: folds\n*** SHOW DOWN ***",
        1,
    )
    path = tmp_path / "stud-sixth-only-call.txt"
    path.write_text(raw, encoding="utf-8")
    add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored

    definition = analytics_definitions.load_default_registry().resolve(
        "stud7_final_street_call_win_frequency_v1",
    )
    result = analytics_definitions.run_definition(fresh_db, definition)
    assert result.rows == []


def test_sixth_street_call_with_known_showdown_is_not_final_call(importer, fresh_db, tmp_path) -> None:
    raw = FIXTURE.read_text(encoding="utf-8").replace("3234567890", "3234567899")
    raw = raw.replace(
        "Player3: checks\nPlayer1: bets $2.00\nPlayer3: calls $2.00\n*** SHOW DOWN ***",
        "Player3: checks\nPlayer1: checks\n*** SHOW DOWN ***",
        1,
    )
    path = tmp_path / "sixth-call-showdown-no-final-call.txt"
    path.write_text(raw, encoding="utf-8")
    add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored

    # Control the independent outcome-coverage field so this test isolates
    # the street boundary instead of depending on how the fixture shows cards.
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "UPDATE HandsPlayers SET sawShowdown=1 WHERE handId=(SELECT id FROM Hands "
        "WHERE handid='3234567899') AND playerId=(SELECT id FROM Players WHERE name='Player3')"
    )
    definition = analytics_definitions.load_default_registry().resolve(
        "stud7_final_street_call_win_frequency_v1",
    )
    assert analytics_definitions.run_definition(fresh_db, definition).rows == []


def test_same_player_name_stays_split_by_variant(importer, fresh_db, tmp_path) -> None:
    stud = FIXTURE.read_text(encoding="utf-8").replace("3234567890", "3234567893")
    razz = RAZZ_FIXTURE.read_text(encoding="utf-8").replace("35874566077", "35874566078")
    razz = razz.replace(
        "Player1: bets $0.08\nPlayer2: folds\nUncalled bet ($0.08) returned to Player1\nPlayer1 collected $0.50 from pot",
        "Player1: bets $0.08\nPlayer2: calls $0.08",
        1,
    )
    stud_path = tmp_path / "studhi.txt"
    razz_path = tmp_path / "razz.txt"
    stud_path.write_text(stud, encoding="utf-8")
    razz_path.write_text(razz, encoding="utf-8")
    add_declared_fixture(importer, stud_path, "PokerStars", "PokerStars.COM")
    add_declared_fixture(importer, razz_path, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored

    definition = analytics_definitions.load_default_registry().resolve(
        "stud7_final_street_call_showdown_coverage_v1",
    )
    result = analytics_definitions.run_definition(fresh_db, definition)
    groups = {
        (row.group["site"], row.group["game"], row.group["player"]): (row.opportunities, row.actions)
        for row in result.rows
    }
    assert groups[("PokerStars.COM", "studhi", "Player3")] == (1, 1)
    assert groups[("PokerStars.COM", "razz", "Player2")][0] == 1
