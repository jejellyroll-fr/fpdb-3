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
