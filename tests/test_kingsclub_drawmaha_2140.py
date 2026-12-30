"""Synthetic KingsClub Drawmaha variants retain their source identity."""

from decimal import Decimal
from io import StringIO

import pytest

from fpdb_3_legacy import Card
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.equity import load_poker_eval
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.KingsClubToFpdb import KingsClub
from fpdb_3_legacy.lowball_value import evaluate_lowball
from tests.helpers.analytics_golden import build_config

HISTORY = """#90002140: Limit {game} - 33/66
2026-01-01 12:00:00
Table 'Sample' Seat 1 is the button
Seat 1: Alpha ($1000.00)
Seat 2: Beta ($1000.00)
Alpha: posts ante 8.25
Beta: posts ante 8.25
Alpha: posts the small blind 16.50
Beta: posts the big blind 33
Dealt to Alpha: [As 2d 3c 4h 5s]
Alpha raises to 66
Beta calls 66
*** FLOP *** [Kc 9d 7h]
Beta checks
Alpha checks
Alpha discards [2d 3c 4h] draws [Ac Ah Qs]
Beta discards [X X X X] draws [X X X X]
*** TURN *** [Kc 9d 7h] [Td]
Beta checks
Alpha bets 66
Beta calls 66
*** RIVER *** [Kc 9d 7h Td] [Jc]
Beta checks
Alpha bets 66
Beta folds
Uncalled bet (66) returned to Alpha
*** SUMMARY ***
Seat 1: Alpha
Seat 2: Beta
Rake 1.50
Alpha wins (279.00) from pot
"""


@pytest.mark.parametrize(
    ("label", "category"),
    [("Drawmaha", "drawmaha_high"), ("2-7 Drawmaha", "drawmaha"), ("Captain", "drawmaha_captain")],
)
def test_variant_identity_and_board_survive_reload(tmp_path, label, category):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    source = HISTORY.format(game=label)
    path = tmp_path / "synthetic.txt"
    path.write_text(source, encoding="utf-8")
    hand = KingsClub(config=config, in_path=str(path), autostart=False).processHand(source)
    assert hand.gametype["category"] == category
    assert hand.board["FLOP"] == ["Kc", "9d", "7h"]
    assert hand.board["TURN"] == ["Td"]
    assert hand.board["RIVER"] == ["Jc"]
    assert (hand.totalpot, hand.rake, hand.collectees) == (
        Decimal("280.50"),
        Decimal("1.50"),
        {"Alpha": Decimal("279.00")},
    )
    assert hand.pot.returned == {"Alpha": Decimal("66")}
    if category != "drawmaha":
        assert hand.actions["DRAWONE"][-2:] == [
            ("Alpha", "discards", Decimal("3"), "2d 3c 4h"),
            ("Beta", "discards", Decimal("4"), "X X X X"),
        ]
        assert hand.holecards["DRAWONE"]["Alpha"] == [["Ac", "Ah", "Qs"], ["As", "5s"]]
        assert not hand.actions["DRAWTWO"][0][1] == "discards"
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
        profits = db.connection.execute(
            "SELECT p.name, hp.totalProfit FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId WHERE hp.handId=?",
            (hid,),
        ).fetchall()
        assert dict(profits) == {"Alpha": 13875, "Beta": -14025}
        db.rebuild_cache(None, None, "HudCache")
        restored = hand_factory(hid, config, db)
        assert restored is not None
        assert restored.gametype["category"] == category
        assert [restored.board[s] for s in ("FLOP", "TURN", "RIVER")] == [["Kc", "9d", "7h"], ["Td"], ["Jc"]]
        from fpdb_3_legacy.GuiReplayer import TableState

        state = TableState(restored)
        for street in restored.allStreets:
            state.startPhase(street)
        assert [card for street in ("FLOP", "TURN", "RIVER") for card in state.board[street]] == [
            "Kc",
            "9d",
            "7h",
            "Td",
            "Jc",
        ]
        output = StringIO()
        restored.writeHand(output)
        assert label in output.getvalue()
        if category != "drawmaha":
            exported = output.getvalue()
            assert exported.index("*** FLOP ***") < exported.index("Alpha: discards") < exported.index("*** TURN ***")
            assert exported.count("Alpha: discards") == 1
            assert "Uncalled bet ($66.00) returned to Alpha" in exported
    finally:
        db.close_connection()


def test_draw_rules_do_not_conflate_high_low_and_unqualified_captain():
    rules = Card.DRAWMAHA_DRAW_RULES
    assert (rules["drawmaha_high"], rules["drawmaha"], rules["drawmaha_captain"]) == ("high", "27", None)
    first = "As 2d 3c 4h 5s".split()
    second = "Kc Qd 9h 7s 3d".split()
    engine = load_poker_eval()
    if engine is not None:
        assert engine.winners(game="5draw_std", pockets=[first, second], board=[]) == {"hi": [0]}
    assert evaluate_lowball(second, "27").key < evaluate_lowball(first, "27").key


@pytest.mark.parametrize("category", ["drawmaha", "drawmaha_high", "drawmaha_captain"])
def test_recorded_draw_count_remains_available_to_analytics(category):
    import sqlite3

    from fpdb_3_legacy.analytics_query import _DRAW_CARDS_DRAWN_CASE

    with sqlite3.connect(":memory:") as db:
        result = db.execute(
            f"SELECT {_DRAW_CARDS_DRAWN_CASE} FROM (SELECT ? AS base, ? AS category) G "
            "CROSS JOIN (SELECT ? AS actionType, ? AS numDiscarded) A",
            ("draw", category, "discards", 3),
        ).fetchone()
    assert result == (3,)
