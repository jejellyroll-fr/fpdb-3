"""Independent synthetic Super Stud evidence and runout regressions."""

import io
from decimal import Decimal

import pytest

from fpdb_3_legacy.GuiReplayer import TableState
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError
from fpdb_3_legacy.KingsClubToFpdb import KingsClub

SUPER = """#90002143: Pot Limit Super Stud Hi-Lo - 125/250
2026-01-01 12:00:00
Table 'Synthetic' Seat 1 is the button
Seat 1: Alpha (375)
Seat 2: Bravo (375)
Seat 3: Charlie (1000)
Seat 4: Delta (1000)
Seat 5: Echo (1000)
Alpha: posts ante 75
Bravo: posts ante 75
Charlie: posts ante 75
Delta: posts ante 75
Echo: posts ante 75
Dealt to Alpha: [2c 3c 4c 5c 6c]
Dealt to Bravo: [X X 7d 8d 9d]
Dealt to Charlie: [X X 2h 3h 4h]
Dealt to Delta: [X X 5h 6h 7h]
Dealt to Echo: [X X 8h 9h Th]
Alpha discards cards. Updated hand [2c 3c 4c]
Bravo discards cards. Updated hand [X X 7d]
Alpha brings in for 100
Bravo calls 100
Charlie folds
Delta folds
Echo folds
*** 4TH STREET ***
Dealt to Alpha: [Jh]
Dealt to Bravo: [Qh]
Alpha bets 100
Bravo calls 100
*** 5TH STREET ***
Dealt to Alpha: [Kh]
Dealt to Bravo: [Ah]
Alpha bets 100
Bravo calls 100
Alpha shows [2c 3c 4c Jh Kh]
Bravo shows [X X 7d Qh Ah]
*** 6TH STREET ***
Dealt to Alpha: [2d]
Dealt to Bravo: [3d]
*** 7TH STREET ***
Dealt to Alpha: [4d]
Dealt to Bravo: [X]
*** SUMMARY ***
Alpha wins pot (970)
Rake 5
"""


def parser(config):
    return KingsClub(config=config, in_path="synthetic.txt", autostart=False)


@pytest.mark.parametrize("markers", [True, False])
def test_super_stud_deal_selection_and_runout(legacy_config, markers):
    text = SUPER
    if not markers:
        for n in (4, 5, 6, 7):
            text = text.replace(f"*** {n}TH STREET ***\n", "")
    hand = parser(legacy_config).processHand(text)
    assert hand.gametype["category"] == "sstudhilo"
    assert hand.gametype["limitType"] == "pl"
    assert hand.superStudDeals["Alpha"] == ["2c", "3c", "4c", "5c", "6c"]
    assert hand.superStudSelections["Alpha"] == ["2c", "3c", "4c"]
    assert hand.superStudSelections["Bravo"] == ["0x", "0x", "7d"]
    assert hand.superStudShows["Bravo"] == ["0x", "0x", "7d", "Qh", "Ah"]
    assert hand.totalpot == Decimal("975")
    assert hand.collectees == {"Alpha": Decimal("970")}
    assert hand.rake == Decimal("5")
    assert all(not hand.actions[s] for s in ("SIXTH", "SEVENTH"))
    assert hand.holecards["SEVENTH"]["Bravo"][1] == ["0x"]
    assert hand.actions["FIFTH"][0][-1] and hand.actions["FIFTH"][1][-1]
    output = io.StringIO()
    hand.writeHand(output)
    assert "Updated hand [2c 3c 4c]" in output.getvalue()
    assert "Bravo: shows [X X 7d Qh Ah]" in output.getvalue()


def test_super_stud_controls(legacy_config):
    p = parser(legacy_config)
    assert p.determineGameType(SUPER.replace("Super Stud Hi-Lo", "Seven Card Stud Hi-Lo"))["category"] == "studhilo"
    with pytest.raises(FpdbParseError):
        p.determineGameType(SUPER.replace("Super Stud Hi-Lo", "Super Stud Hi-Lo X"))
    with pytest.raises(FpdbHandPartial):
        p.processHand(SUPER.replace("Updated hand [2c 3c 4c]", "Updated hand [2c 3c Ah]"))
    with pytest.raises(FpdbHandPartial):
        p.processHand(SUPER.replace("Rake 5", "Rake 6"))
    with pytest.raises(FpdbHandPartial):
        p.processHand(SUPER.replace("*** 6TH STREET ***\n", "*** 7TH STREET ***\n"))


def test_missing_selection_remains_unknown(legacy_config):
    hand = parser(legacy_config).processHand(SUPER.replace("Bravo discards cards. Updated hand [X X 7d]\n", ""))
    assert "Bravo" not in hand.superStudSelections
    assert hand.holecards["THIRD"]["Bravo"] == [["0x"], ["0x", "0x"]]
    assert hand.superStudDeals["Bravo"] == ["0x", "0x", "7d", "8d", "9d"]


def test_rejects_late_selection_and_all_in_betting(legacy_config):
    p = parser(legacy_config)
    with pytest.raises(FpdbHandPartial):
        p.processHand(SUPER.replace("Alpha discards cards. Updated hand [2c 3c 4c]\n", "")
                      .replace("Alpha brings in for 100\n", "Alpha brings in for 100\nAlpha discards cards. Updated hand [2c 3c 4c]\n"))
    with pytest.raises(FpdbHandPartial):
        p.processHand(SUPER.replace("Dealt to Bravo: [3d]", "Dealt to Bravo: [3d]\nBravo checks"))


def test_unmarked_incomplete_street_is_rejected(legacy_config):
    text = SUPER
    for n in (4, 5, 6, 7):
        text = text.replace(f"*** {n}TH STREET ***\n", "")
    with pytest.raises(FpdbHandPartial):
        parser(legacy_config).processHand(text.replace("Dealt to Bravo: [3d]\n", ""))


def test_live_players_can_still_bet(legacy_config):
    text = (
        SUPER.replace("Alpha (375)", "Alpha (475)")
        .replace("Alpha brings in", "Charlie discards cards. Updated hand [X X 2h]\nAlpha brings in")
        .replace("Charlie folds", "Charlie calls 100")
        .replace("Dealt to Bravo: [Qh]", "Dealt to Bravo: [Qh]\nDealt to Charlie: [5d]")
        .replace("Bravo calls 100\n*** 5TH", "Bravo calls 100\nCharlie calls 100\n*** 5TH")
        .replace("Dealt to Bravo: [Ah]", "Dealt to Bravo: [Ah]\nDealt to Charlie: [6d]")
        .replace("Alpha shows [2c 3c 4c Jh Kh]\n", "")
        .replace("Bravo calls 100\nBravo shows", "Bravo calls 100\nCharlie calls 100\nBravo shows")
        .replace(
            "Dealt to Bravo: [3d]", "Dealt to Bravo: [3d]\nDealt to Charlie: [7d]\nAlpha bets 100\nCharlie calls 100"
        )
        .replace("Dealt to Bravo: [X]", "Dealt to Bravo: [X]\nDealt to Charlie: [X]")
        .replace("pot (970)", "pot (1470)")
    )
    hand = parser(legacy_config).processHand(text)
    assert [a[0] for a in hand.actions["SIXTH"]] == ["Alpha", "Charlie"]
    assert all(a[0] != "Bravo" for a in hand.actions["SIXTH"])
    assert hand.totalpot == Decimal("1475")


def test_super_stud_import_reload_and_replay(tmp_path, importer, fresh_db, legacy_config):
    from fpdb_3_legacy.Hand import hand_factory

    path = tmp_path / "super.txt"
    path.write_text(SUPER)
    importer.addImportFile(str(path), "KingsClub")
    assert importer.runImport()[0] == 1
    importer.addImportFile(str(path), "KingsClub")
    assert importer.runImport()[0] == 0
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    stored = hand_factory(hand_id, legacy_config, fresh_db)
    assert stored.superStudDeals["Alpha"] == ["2c", "3c", "4c", "5c", "6c"]
    assert stored.superStudSelections["Bravo"] == ["0x", "0x", "7d"]
    assert stored.superStudShows["Bravo"] == ["0x", "0x", "7d", "Qh", "Ah"]
    from fpdb_3_legacy.GuiReplayer import Player
    from fpdb_3_legacy.hand_share import _Builder

    player = Player(stored, "Bravo", "375", 2)
    assert player.showdown_holecards == stored.superStudShows["Bravo"]
    builder = _Builder.__new__(_Builder)
    builder.hand = stored
    assert builder._final_cards("Bravo") == stored.superStudShows["Bravo"]
    state = TableState(stored)
    state.startPhase("THIRD")
    assert "5c" not in stored.holecards["THIRD"]["Alpha"][0] + stored.holecards["THIRD"]["Alpha"][1]
    assert not stored.actions["SIXTH"] and not stored.actions["SEVENTH"]


def test_super_stud_uncalled_bet_is_excluded_from_settlement(legacy_config):
    start = SUPER.index("*** 5TH STREET ***")
    source = SUPER[:start] + """*** 5TH STREET ***
Dealt to Alpha: [Kh]
Dealt to Bravo: [Ah]
Alpha bets 100
Bravo folds
Uncalled bet (100) returned to Alpha
*** SUMMARY ***
Alpha wins pot (770)
Rake 5
"""
    hand = parser(legacy_config).processHand(source)
    assert hand.pot.returned == {"Alpha": Decimal("100")}
    assert hand.totalpot == Decimal("775")
