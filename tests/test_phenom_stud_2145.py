"""Synthetic Phenom Stud histories. No native hand data is included."""

import io
from decimal import Decimal

import pytest

from fpdb_3_legacy.GuiReplayer import TableState, best_hand
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError
from fpdb_3_legacy.PhenomToFpdb import Phenom

STUD = """Phenom Poker Hand #000000000123: 7 Card Stud Hi/Lo Limit ($1.00/$2.00 USD) - 2026/01/01 12:00:00 ET
Table 'Synthetic' 2-max Seat #1 is the button
Seat 1: Alpha ($20.00 in chips)
Seat 2: Bravo ($20.00 in chips)
Alpha: posts the ante $0.25
Bravo: posts the ante $0.25
*** 3RD STREET ***
Dealt to Alpha [Ah Ad] [2c]
Dealt to Bravo [X X] [3d]
Alpha: brings in for $0.50
Bravo: completes to $1.00
Alpha: calls $0.50
*** 4TH STREET ***
Dealt to Alpha [Ah Ad] [2c 4c]
Dealt to Bravo [X X] [3d 4d]
Alpha: bets $1.00
Bravo: calls $1.00
*** 5TH STREET ***
Dealt to Alpha [Ah Ad] [2c 4c 5c]
Dealt to Bravo [X X] [3d 4d 5d]
Alpha: bets $2.00
Bravo: calls $2.00
*** 6TH STREET ***
Dealt to Alpha [Ah Ad] [2c 4c 5c 6c]
Dealt to Bravo [X X] [3d 4d 5d 6d]
Alpha: checks
Bravo: checks
*** 7TH STREET ***
Dealt to Alpha [7c]
Dealt to Bravo [X]
Alpha: checks
Bravo: checks
*** SHOW DOWN ***
Alpha: shows [Ah Ad 2c 4c 5c 6c 7c]
Bravo: shows [Ks Kd 3d 4d 5d 6d 8h]
Alpha collected $8.00 from pot
*** SUMMARY ***
Total pot $8.50 | Rake $0.50
"""


def parser(config):
    return Phenom(config=config, in_path="synthetic.txt", autostart=False)


@pytest.mark.parametrize(
    "game,category",
    [
        ("7 Card Stud", "studhi"),
        ("7 Card Stud Hi/Lo", "studhilo"),
        ("Razz", "razz"),
        ("2-7 Razz", "27_razz"),
    ],
)
def test_stud_variants_preserve_decision_time_cards(legacy_config, game, category):
    hand = parser(legacy_config).processHand(STUD.replace("7 Card Stud Hi/Lo", game))
    assert hand.gametype["category"] == category
    assert hand.actions["THIRD"][0][:2] == ("Alpha", "bringin")
    assert [a[1] for a in hand.actions["THIRD"]] == ["bringin", "completes", "calls"]
    assert hand.holecards["THIRD"]["Bravo"] == [["3d"], ["0x", "0x"]]
    assert hand.phenomStudShows["Bravo"][:2] == ["Ks", "Kd"]
    assert hand.totalpot == Decimal("8.50")
    assert hand.rake == Decimal("0.50")
    out = io.StringIO()
    hand.writeHand(out)
    assert "Bravo: shows [Ks Kd 3d 4d 5d 6d 8h]" in out.getvalue()


def test_stud_partial_and_conflicting_evidence(legacy_config):
    p = parser(legacy_config)
    with pytest.raises(FpdbHandPartial):
        p.processHand(STUD.replace("Alpha collected $8.00 from pot\n", ""))
    with pytest.raises(FpdbHandPartial):
        p.processHand(STUD.replace("Rake $0.50", "Rake $0.51"))
    with pytest.raises(FpdbHandPartial):
        p.processHand(STUD.replace("[3d 4d 5d]", "[3d 4d 9d]").replace("[X X] [3d 4d 5d]", "[X X] [3d 4d 9d]"))
    with pytest.raises(FpdbParseError):
        p.determineGameType(STUD.replace("7 Card Stud Hi/Lo", "Super 2-7 Razz"))


def test_stud_mixed_case_street_markers_match_uppercase(legacy_config):
    mixed = STUD
    for ordinal in ("3rd", "4th", "5th", "6th", "7th"):
        mixed = mixed.replace(f"*** {ordinal.upper()} STREET ***", f"*** {ordinal} STREET ***")
    expected = parser(legacy_config).processHand(STUD)
    actual = parser(legacy_config).processHand(mixed)
    assert actual.actions == expected.actions
    assert actual.holecards == expected.holecards
    assert actual.collectees == expected.collectees
    assert actual.totalpot == expected.totalpot
    with pytest.raises(FpdbHandPartial, match="streets out of order"):
        parser(legacy_config).processHand(mixed.replace("*** 4th STREET ***", "*** 5th STREET ***", 1))


@pytest.mark.parametrize("category", ["27_razz", "razz"])
def test_razz_does_not_use_high_hand_ranking(category):
    assert best_hand(["Ah", "Ad", "2c", "4c", "5c", "6c", "7c"], [], "stud", category) == (None, frozenset())


def test_stud_sql_reload_and_duplicate(tmp_path, importer, fresh_db, legacy_config):
    path = tmp_path / "stud.txt"
    path.write_text(STUD)
    importer.addImportFile(str(path), "Phenom")
    assert importer.runImport()[0] == 1
    importer.addImportFile(str(path), "Phenom")
    assert importer.runImport()[0] == 0
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    hand = hand_factory(hand_id, legacy_config, fresh_db)
    assert hand.holecards["THIRD"]["Bravo"] == [["3d"], ["0x", "0x"]]
    assert hand.phenomStudShows["Bravo"] == ["Ks", "Kd", "3d", "4d", "5d", "6d", "8h"]
    state = TableState(hand)
    state.startPhase("THIRD")
    assert "Ks" not in state.players["Bravo"].holecards
    state.startPhase("FOURTH")
    assert "Ks" not in state.players["Bravo"].holecards


def test_stud_split_uses_showdown_evidence_for_pots(tmp_path, importer, fresh_db, monkeypatch):
    from fpdb_3_legacy import derived_stats_allin

    class SplitEvaluator:
        def winners(self, game, pockets, board):
            assert board == []
            assert game == "7stud8"
            assert all(len(pocket) == 7 and "0x" not in pocket for pocket in pockets)
            high = next(i for i, pocket in enumerate(pockets) if "Ah" in pocket)
            low = next(i for i, pocket in enumerate(pockets) if "Ks" in pocket)
            return {"hi": [high], "low": [low]}

    monkeypatch.setattr(derived_stats_allin, "pokereval", SplitEvaluator())
    monkeypatch.setattr(derived_stats_allin.DerivedStatsAllInMixin, "assembleHandsStove", lambda self, hand: None)
    path = tmp_path / "split.txt"
    path.write_text(STUD.replace("Alpha collected $8.00 from pot", "Alpha collected $4.00 from pot\nBravo collected $4.00 from pot"))
    importer.addImportFile(str(path), "Phenom")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT SUM(pot), SUM(collected), SUM(rake), COUNT(*) FROM HandsPots")
    assert cursor.fetchone() == (850, 800, 50, 2)


def test_incomplete_showdown_does_not_invent_cards():
    from fpdb_3_legacy.phenom_stud import showdown_cards

    class Incomplete:
        phenomStudShows = {"Bravo": ["Ks", "0x", "3d"]}

        def join_holecards(self, name, **options):
            assert name == "Bravo" and options == {"asList": True}
            return ["0x", "0x", "3d", "4d", "5d", "6d", "8h"]

    assert showdown_cards(Incomplete(), "Bravo") is None
