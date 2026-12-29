"""Source allocations and board identity survive import and reload."""

from decimal import Decimal
from types import SimpleNamespace

import pytest
from test_ipoker_run_it_twice import RIT_FILE

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.derived_stats_allin import DerivedStatsAllInMixin
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.iPoker.base import iPoker
from tests.helpers.analytics_golden import build_config

FIRST = '<cards board="board1" type="River">S2</cards>'
SECOND = '<cards board="board2" type="River">HK</cards>'


@pytest.fixture(scope="module")
def qt_application():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def assert_board_consumers(db, hid, restored):
    boards = db.get_board_cards(hid)
    assert len(boards) == 2
    assert db.get_board_cards_many([str(hid)])[str(hid)] == boards
    from fpdb_3_legacy.GuiReplayer import GuiReplayer
    from fpdb_3_legacy.Hud import Hud
    from fpdb_3_legacy.hud_read_service import HudReadService
    from fpdb_3_legacy.replay_context import ReplayContexts, replay_handsplayers
    from fpdb_3_legacy.replay_render import RenderOptions, frame_from_state, render_frame_image

    assert Hud.get_board_cards(SimpleNamespace(db_hud_connection=db, poker_game="5_omahahi"), hid) == boards
    service = SimpleNamespace(database=db)
    assert HudReadService._boards(service, str(hid), "5_omahahi") == boards
    assert HudReadService._boards(service, str(hid), "5_omahahi", {"boards": {str(hid): boards}}) == boards
    replayer = GuiReplayer.__new__(GuiReplayer)
    replayer._format_hand_info = lambda _hand: ""
    model = replayer._build_replay_model(restored)
    assert ReplayContexts(restored, model.states, model.steps, replay_handsplayers(restored), None).all()
    frames = [frame_from_state(restored, state) for state in model.states]
    assert any(frame.board_mode == "run" for frame in frames)
    assert any(frame.board.get("RIVER1") == ["2s"] and frame.board.get("RIVER2") == ["Kh"] for frame in frames)
    rendered = render_frame_image(restored, len(model.states) - 1, RenderOptions(skin_from_env=False))
    assert not rendered.image.isNull()


@pytest.mark.parametrize("reverse", [False, True])
def test_native_run_identity_and_settlement(tmp_path, reverse, qt_application):
    assert qt_application is not None
    source = RIT_FILE
    if reverse:
        source = source.replace(FIRST, "TEMP").replace(SECOND, FIRST).replace("TEMP", SECOND)
    path = tmp_path / "session.xml"
    path.write_text(source, encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    parser = iPoker(config, in_path=str(path), autostart=False)
    hand = parser.processHand(parser.allHandsAsList()[0])
    assert hand.runItTimes == 2
    assert hand.board["FLOP"] == ["6s", "3h", "Tc"]
    assert hand.board["TURN"] == ["Jh"]
    assert (hand.board["RIVER1"], hand.board["RIVER2"]) == (["2s"], ["Kh"])
    assert (hand.totalpot, hand.rake) == (Decimal("916.24"), Decimal("2.50"))
    assert hand.collectees["opp_seat3"] == hand.collectees["opp_seat5"] == Decimal("456.87")

    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.addImportFile(str(path), "iPoker")
        assert importer.runImport()[0] == 1
    finally:
        importer.close()
    db = Database(config)
    try:
        [(hid,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        pots = db.connection.execute(
            "SELECT boardId, SUM(collected), SUM(rake) FROM HandsPots WHERE handId=? GROUP BY boardId ORDER BY boardId",
            (hid,),
        ).fetchall()
        assert pots == [(1, 45687, 125), (2, 45687, 125)]
        restored = hand_factory(hid, config, db)
        assert restored.runItTimes == 2
        assert (restored.board["RIVER1"], restored.board["RIVER2"]) == (["2s"], ["Kh"])
        assert_board_consumers(db, hid, restored)
    finally:
        db.close_connection()


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (SECOND, '<cards board="board1" type="River">HK</cards>'),
        (SECOND, '<cards board="board3" type="River">HK</cards>'),
        (SECOND, '<cards board="board2" type="River">S6</cards>'),
        (SECOND, '<cards board="board2" type="River">S2</cards>'),
        (SECOND, '<cards board="board2" type="Turn">HK</cards>'),
        (SECOND, '<cards board="board2">HK</cards>'),
        ('board2win="€456,87"', 'board2win="€456,86"'),
    ],
)
def test_invalid_native_board_evidence_is_rejected(tmp_path, before, after):
    source = RIT_FILE.replace(before, after)
    path = tmp_path / "session.xml"
    path.write_text(source, encoding="utf-8")
    parser = iPoker(build_config(tmp_path, config_file="HUD_config.xml.example"), in_path=str(path), autostart=False)
    with pytest.raises(FpdbParseError):
        parser.processHand(parser.allHandsAsList()[0])


@pytest.mark.parametrize("shared_eligibility", [True, False])
def test_native_board_awards_preserve_odd_cents_and_require_shared_eligibility(shared_eligibility):
    stats = DerivedStatsAllInMixin.__new__(DerivedStatsAllInMixin)
    stats.handsplayers = {name: {"sawShowdown": True, "rake": 0} for name in ("A", "B")}
    stats.handspots = []
    hand = SimpleNamespace(
        runItTimes=2,
        ipokerBoardAwards={"A": [Decimal(".50"), Decimal(0)], "B": [Decimal(0), Decimal(".49")]},
        totalcollected=Decimal(".99"),
        pot=SimpleNamespace(pots=[(Decimal("1.01"), {"A", "B"})], common={}, stp=Decimal(0)),
        playerIds={"A": 1, "B": 2},
        rake=Decimal(0),
    )
    if not shared_eligibility:
        hand.pot.pots = [(Decimal(".51"), {"A", "B"}), (Decimal(".50"), {"A"})]
    assert stats._apply_native_board_awards(hand, 100) is shared_eligibility
    if shared_eligibility:
        assert [row[2:] for row in stats.handspots] == [[1, "h", 1, 51, 50, 1], [2, "h", 2, 50, 49, 1]]
        assert hand.rake == Decimal(".02")
    else:
        assert not stats.handspots
        assert hand.rake == 0


def test_native_side_pots_use_shown_cards_and_reported_awards():
    stats = DerivedStatsAllInMixin.__new__(DerivedStatsAllInMixin)
    stats.handsplayers = {name: {"sawShowdown": True, "rake": 0} for name in ("A", "B", "C")}
    stats.handspots = []
    pockets = {
        "A": ["Js", "9h", "Td", "3d", "8c"],
        "B": ["7s", "Ah", "8d", "Ac", "6h"],
        "C": ["4c", "4d", "5c", "5d", "9c"],
    }
    hand = SimpleNamespace(
        handid="side-pot",
        gametype={"base": "hold", "category": "5_omahahi"},
        communityStreets=["FLOP", "TURN", "RIVER"],
        board={"FLOP": ["6s", "3h", "Tc"], "TURN": ["Jh"], "RIVER1": ["2s"], "RIVER2": ["Kh"]},
        runItTimes=2,
        ipokerBoardAwards={"A": [Decimal("19.80"), Decimal(0)],
                           "B": [Decimal(0), Decimal("49.50")],
                           "C": [Decimal("29.70"), Decimal(0)]},
        totalcollected=Decimal("99.00"),
        pot=SimpleNamespace(pots=[(Decimal(60), {"A", "B", "C"}), (Decimal(40), {"A", "B"})],
                            common={}, stp=Decimal(0)),
        playerIds={"A": 1, "B": 2, "C": 3},
        join_holecards=lambda name, **_: pockets[name],
        rake=Decimal(0),
    )
    assert stats._apply_native_board_awards(hand, 100)
    assert sorted(row[1:] for row in stats.handspots) == [
        [0, 1, "h", 3, 3000, 2970, 30],
        [0, 2, "h", 2, 3000, 2970, 30],
        [1, 1, "h", 1, 2000, 1980, 20],
        [1, 2, "h", 2, 2000, 1980, 20],
    ]
    assert hand.rake == Decimal("1.00")


def test_unresolved_side_pot_does_not_write_partial_settlement():
    stats = DerivedStatsAllInMixin.__new__(DerivedStatsAllInMixin)
    stats.handsplayers = {name: {"sawShowdown": True, "rake": 0} for name in ("A", "B")}
    stats.handspots = []
    hand = SimpleNamespace(
        runItTimes=2,
        ipokerBoardAwards={"A": [Decimal("0.50"), Decimal(0)], "B": [Decimal(0), Decimal("0.49")]},
        totalcollected=Decimal("0.99"),
        pot=SimpleNamespace(pots=[(Decimal("0.51"), {"A", "B"}), (Decimal("0.50"), {"A"})],
                            common={}, stp=Decimal(0)),
        playerIds={"A": 1, "B": 2}, rake=Decimal(0),
    )
    assert not stats._apply_native_board_awards(hand, 100)
    assert not stats.handspots
    assert hand.rake == 0


def test_native_split_awards_preserve_odd_chip(monkeypatch):
    stats = DerivedStatsAllInMixin.__new__(DerivedStatsAllInMixin)
    stats.handsplayers = {
        "A": {"sawShowdown": True, "rake": 0, "position": 1},
        "B": {"sawShowdown": True, "rake": 0, "position": 2},
    }
    stats.handspots = []
    monkeypatch.setattr(stats, "getBoardsList", lambda _: [[], []])
    monkeypatch.setattr(stats, "_native_board_winners", lambda _, candidates, _board: candidates)
    hand = SimpleNamespace(
        gametype={}, runItTimes=2,
        ipokerBoardAwards={"A": [Decimal(".25"), Decimal(".24")], "B": [Decimal(".25"), Decimal(".25")]},
        totalcollected=Decimal(".99"),
        pot=SimpleNamespace(pots=[(Decimal("1.01"), {"A", "B"})], common={}, stp=Decimal(0)),
        playerIds={"A": 1, "B": 2}, rake=Decimal(0),
    )
    assert stats._apply_native_board_awards(hand, 100)
    assert sorted(row[1:] for row in stats.handspots) == [
        [0, 1, "h", 1, 25, 25, 0],
        [0, 1, "h", 2, 26, 25, 1],
        [0, 2, "h", 1, 25, 24, 1],
        [0, 2, "h", 2, 25, 25, 0],
    ]
    assert hand.rake == Decimal(".02")


def test_missing_shown_winner_is_not_counted_as_rake(tmp_path):
    import re

    source = re.sub(r' board[12]win="[^"]*"', "", RIT_FILE)
    source = source.replace('name="opp_seat3" win="€456,87"', 'name="opp_seat3" win="€0"')
    assert 'name="opp_seat3" win="€0"' in source
    path = tmp_path / "session.xml"
    path.write_text(source, encoding="utf-8")
    parser = iPoker(build_config(tmp_path, config_file="HUD_config.xml.example"), in_path=str(path), autostart=False)
    with pytest.raises(FpdbParseError, match="missing award for a shown winner"):
        parser.processHand(parser.allHandsAsList()[0])


def test_partial_board_awards_are_rejected(tmp_path):
    source = RIT_FILE.replace('board1win="€456,87" ', "")
    path = tmp_path / "session.xml"
    path.write_text(source, encoding="utf-8")
    parser = iPoker(build_config(tmp_path, config_file="HUD_config.xml.example"), in_path=str(path), autostart=False)
    with pytest.raises(FpdbParseError, match="incomplete board awards"):
        parser.processHand(parser.allHandsAsList()[0])


def test_side_pot_run_awards_survive_import_and_reload(tmp_path):
    source = RIT_FILE.replace('chips="€121,08"', 'chips="€7"')
    source = source.replace(
        'name="opp_seat1" win="€0"',
        'name="opp_seat1" win="€11,47"',
    ).replace('board1win="€0" dealer="0" chips="€7"', 'board1win="€11,47" dealer="0" chips="€7"')
    source = source.replace('board1win="€456,87"', 'board1win="€445,40"').replace(
        'name="opp_seat3" win="€456,87"', 'name="opp_seat3" win="€445,40"'
    )
    source = source.replace(
        '   <cards player="opp_seat3" type="Pocket">',
        '   <cards player="opp_seat1" type="Pocket">C4 D4 C5 D5 C9</cards>\n'
        '   <cards player="opp_seat3" type="Pocket">',
    ).replace('   <action sum="€0" player="opp_seat1" no="9" type="0"/>\n', "")
    path = tmp_path / "session.xml"
    path.write_text(source, encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.addImportFile(str(path), "iPoker")
        assert importer.runImport()[0] == 1
    finally:
        importer.close()
    db = Database(config)
    try:
        [(hid,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        rows = db.connection.execute(
            "SELECT potId, boardId, SUM(collected), SUM(rake) FROM HandsPots "
            "WHERE handId=? GROUP BY potId, boardId ORDER BY potId, boardId", (hid,)
        ).fetchall()
        assert rows == [
            (0, 1, 398, 2), (0, 2, 398, 2),
            (1, 1, 749, 1), (1, 2, 747, 3),
            (2, 1, 44540, 122), (2, 2, 44542, 120),
        ]
        restored = hand_factory(hid, config, db)
        assert restored.runItTimes == 2
        assert restored.board["RIVER2"] == ["Kh"]
        db.rebuild_cache(None, None, "HudCache")
        assert db.connection.execute("SELECT SUM(rake) FROM HandsPots WHERE handId=?", (hid,)).fetchone() == (250,)
    finally:
        db.close_connection()

def test_blinds_only_partial_export_has_no_invented_award():
    from fpdb_3_legacy.iPoker.accounting import validate_reported_settlement

    hand = SimpleNamespace(
        handid="partial", cashedOut=False, totalcollected=Decimal(0),
        pot=SimpleNamespace(committed={"A": Decimal(1)}, common={}, stp=Decimal(0)),
        actions={"BLINDSANTES": [("A", "big blind", Decimal(1), False)], "PREFLOP": []},
        board={"FLOP": [], "TURN": [], "RIVER": []},
        communityStreets=("FLOP", "TURN", "RIVER"),
    )
    validate_reported_settlement(hand)
    assert hand.totalcollected == 0
    hand.actions["PREFLOP"].append(("B", "fold", 0, False))
    with pytest.raises(FpdbParseError, match="missing pot awards"):
        validate_reported_settlement(hand)
