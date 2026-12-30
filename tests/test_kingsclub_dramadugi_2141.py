"""Dramadugi keeps five private slots, one exchange, and source awards."""

from decimal import Decimal
from io import StringIO

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.KingsClubToFpdb import KingsClub
from tests.helpers.analytics_golden import build_config

HISTORY = """#90002141: Limit Dramadugi - 200/400
2026-01-01 12:00:00
Table 'Sample' Seat 1 is the button
Seat 1: Alpha ($1736.00)
Seat 2: Beta ($1736.00)
Alpha: posts ante 8
Beta: posts ante 8
Alpha: posts the small blind 100
Beta: posts the big blind 200
Dealt to Beta: [X X X X X]
Dealt to Alpha: [As 2d 3c 4h 5s]
Alpha raises to 400
Beta calls 400
*** FLOP *** [Kc 9d 6h]
Beta bets 400
Alpha calls 400
Alpha discards [5s] draws [Kh]
Beta discards [X X] draws [X X]
*** TURN *** [Kc 9d 6h] [Js]
Beta bets 400
Alpha calls 400
*** RIVER *** [Kc 9d 6h Js] [4c]
Beta bets 400
Alpha raises to 528
Beta calls 528
Alpha shows [As 2d 3c 4h Kh]
Beta shows [Qc Qd 7s 8h Td]
*** SUMMARY ***
Seat 1: Alpha
Seat 2: Beta
Rake 16
Alpha wins (1728) from pot
Beta wins (1728) from pot
"""


def assert_source_evidence(hand):
    assert hand.gametype["category"] == "drawmadugi"
    assert [hand.board[street] for street in ("FLOP", "TURN", "RIVER")] == [["Kc", "9d", "6h"], ["Js"], ["4c"]]
    assert hand.actions["DRAWONE"][-2:] == [
        ("Alpha", "discards", Decimal("1"), "5s"),
        ("Beta", "discards", Decimal("2"), "X X"),
    ]
    assert not any(action[1] == "discards" for street in ("DRAWTWO", "DRAWTHREE") for action in hand.actions[street])
    assert hand.holecards["DEAL"]["Beta"][1] == ["0x"] * 5
    assert hand.holecards["DRAWTHREE"] == {
        "Alpha": [[], ["As", "2d", "3c", "4h", "Kh"]],
        "Beta": [[], ["Qc", "Qd", "7s", "8h", "Td"]],
    }
    assert hand.shown == {"Alpha", "Beta"}
    assert hand.collectees == {"Alpha": Decimal("1728"), "Beta": Decimal("1728")}
    assert (hand.totalpot, hand.rake) == (Decimal("3472"), Decimal("16"))


def test_dramadugi_import_reload_and_export(tmp_path):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    path = tmp_path / "synthetic.txt"
    path.write_text(HISTORY, encoding="utf-8")
    hand = KingsClub(config=config, in_path=str(path), autostart=False).processHand(HISTORY)
    assert_source_evidence(hand)
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    for expected in ((1, 0), (0, 1)):
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(path), "KingsClub")
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()
    db = Database(config)
    try:
        [(hid,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        rows = db.connection.execute(
            "SELECT p.name, hp.totalProfit FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId WHERE hp.handId=?",
            (hid,),
        ).fetchall()
        assert dict(rows) == {"Alpha": -800, "Beta": -800}
        db.rebuild_cache(None, None, "HudCache")
        restored = hand_factory(hid, config, db)
        assert restored is not None and restored.gametype["category"] == "drawmadugi"
        assert restored.board["FLOP"] == ["Kc", "9d", "6h"]
        assert restored.holecards["DEAL"]["Beta"][1] == ["0x"] * 5
        assert restored.shown == {"Alpha", "Beta"}
        from fpdb_3_legacy.GuiReplayer import TableState

        state = TableState(restored)
        for street in restored.allStreets:
            state.startPhase(street)
        assert [card for street in ("FLOP", "TURN", "RIVER") for card in state.board[street]] == [
            "Kc",
            "9d",
            "6h",
            "Js",
            "4c",
        ]
        output = StringIO()
        restored.writeHand(output)
        text = output.getvalue()
        assert "Dramadugi" in text
        assert "Alpha: shows [As 2d 3c 4h Kh]" in text
        assert "Beta: shows [Qc Qd 7s 8h Td]" in text
        assert text.index("*** FLOP ***") < text.index("Alpha: discards") < text.index("*** TURN ***")
        assert text.count("Alpha: discards") == 1
    finally:
        db.close_connection()


def test_header_controls_and_mutated_awards(tmp_path):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    parser = KingsClub(config=config, in_path="synthetic.txt", autostart=False)
    assert parser.re_identify.search(HISTORY)
    assert parser.determineGameType(HISTORY.replace("Dramadugi", "Badugi"))["category"] == "badugi"
    with pytest.raises(FpdbParseError):
        parser.determineGameType(HISTORY.replace("Dramadugi", "DramadugiX"))
    with pytest.raises(FpdbParseError, match="five initial card slots"):
        parser.processHand(HISTORY.replace("[X X X X X]", "[X X X X]"))
    for changed in (
        HISTORY.replace("Beta wins (1728)", "Alpha wins (1728)"),
        HISTORY.replace("Beta wins (1728)", "Beta wins (1728) from pot\nBeta wins (1728)"),
        HISTORY.replace("Beta discards [X X] draws [X X]\n", ""),
    ):
        with pytest.raises(AssertionError):
            assert_source_evidence(parser.processHand(changed))


def test_unknown_discard_replaced_in_partial_holding(tmp_path):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    source = HISTORY.replace("[As 2d 3c 4h 5s]", "[As 2d 3c 4h X]").replace(
        "Alpha discards [5s] draws [Kh]", "Alpha discards [X] draws [Kh]"
    )
    hand = KingsClub(config=config, in_path="synthetic.txt", autostart=False).processHand(source)
    opened, closed = hand.holecards["DRAWONE"]["Alpha"]
    assert sorted(opened + closed) == sorted(["As", "2d", "3c", "4h", "Kh"])
