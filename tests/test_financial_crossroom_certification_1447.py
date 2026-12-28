"""Certify native money through import, reload, reports and cache rebuild."""

from decimal import Decimal
from pathlib import Path

import pytest
from test_ipoker_run_it_twice import RIT_FILE

from fpdb_3_legacy.analytics_query import Query, run_query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config

WPN = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/Winning/Flop/PLO8-6max-USD-40-80-201610.disconnected.allin.HH00000000 G0.txt"
)


def assert_native_phh_restriction(hand, room):
    from fpdb_3_legacy.phh_export import phh_export_capability

    capability = phh_export_capability(hand)
    assert not capability.supported
    assert ("rake" if room == "WinningPoker" else "four hole cards") in capability.reason


def assert_report_and_cache(db, expected):
    report = run_query(db, Query(metric="total_profit", group_by=("player",)))
    assert {row.group["player"]: row.value for row in report.rows} == expected
    cached = dict(
        db.connection.execute(
            "SELECT p.name, SUM(hc.totalProfit) FROM HudCache hc JOIN Players p ON p.id=hc.playerId GROUP BY p.name"
        ).fetchall()
    )
    assert cached == expected


@pytest.mark.parametrize("room", ["WinningPoker", "iPoker"])
def test_native_profit_survives_storage_and_rebuild(tmp_path, room):
    if room == "WinningPoker":
        source = WPN.read_text(encoding="utf-8")
        expected = {"Hero": 0, "Player0": 11850, "Player1": 11850, "Player2": -8000, "Player3": -8000, "Player4": -8000}
        totals = (48000, 47700, 300)
        filename = "HH20161002 G741631166.txt"
    else:
        source = RIT_FILE
        expected = {"opp_seat1": -700, "opp_seat3": 325, "opp_seat5": 325, "hero_seat6": -200}
        totals = (91624, 91374, 250)
        filename = "session.xml"
    path = tmp_path / filename
    path.write_text(source, encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()

    def import_once():
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(path), room)
            return importer.runImport()
        finally:
            importer.close()

    assert import_once()[0] == 1
    assert import_once()[:2] == (0, 1)
    db = Database(config)
    try:
        [(hid,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        assert (
            db.connection.execute(
                "SELECT SUM(pot), SUM(collected), SUM(rake) FROM HandsPots WHERE handId=?", (hid,)
            ).fetchone()
            == totals
        )
        for rebuilt in (False, True):
            if rebuilt:
                db.rebuild_cache(None, None, "HudCache")
            stored = dict(
                db.connection.execute(
                    "SELECT p.name, hp.totalProfit FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId WHERE hp.handId=?",
                    (hid,),
                ).fetchall()
            )
            assert stored == expected
            restored = hand_factory(hid, config, db)
            assert restored is not None
            restored.assembleHand()
            assert_native_phh_restriction(restored, room)
            assert {name: row["totalProfit"] for name, row in restored.handsplayers.items()} == expected
            from fpdb_3_legacy.GuiReplayer import GuiReplayer
            from fpdb_3_legacy.replay_context import ReplayContexts, replay_handsplayers

            replayer = GuiReplayer.__new__(GuiReplayer)
            replayer._format_hand_info = lambda _hand: ""
            model = replayer._build_replay_model(restored)
            assert ReplayContexts(restored, model.states, model.steps, replay_handsplayers(restored), None).all()
            assert_report_and_cache(db, expected)
    finally:
        db.close_connection()


# Synthetic native history with independently specified amounts and no rake.
# PHH cannot represent separately charged rake or multiple runouts.
def test_supported_native_phh_round_trip_preserves_seat_money(tmp_path):
    import tomllib

    from test_fpdb3_parser_regressions import PokerStars, parse

    from fpdb_3_legacy.phh_export import compare_native_round_trip, export_hand_to_phh, phh_export_capability
    from fpdb_3_legacy.phh_import import PHHDocument, build_hand

    source = """PokerStars Hand #9000123456: Hold'em No Limit ($0.05/$0.10 USD) - 2022/09/21 18:00:00 ET
Table 'Test Table' 2-max Seat #1 is the button
Seat 1: Alpha ($12 in chips)
Seat 2: Beta ($20 in chips)
Alpha: posts small blind $0.05
Beta: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Alpha [As Ah]
Alpha: calls $0.05
Beta: checks
*** FLOP *** [2c 4d 7h]
Beta: checks
Alpha: checks
*** TURN *** [2c 4d 7h] [9s]
Beta: checks
Alpha: checks
*** RIVER *** [2c 4d 7h 9s] [Jc]
Beta: checks
Alpha: checks
*** SHOW DOWN ***
Beta: shows [Kd Qd] (high card King)
Alpha: shows [As Ah] (a pair of Aces)
Alpha collected $0.20 from pot
*** SUMMARY ***
Total pot $0.20 | Rake $0.00
Board [2c 4d 7h 9s Jc]
Seat 1: Alpha (button) (small blind) showed [As Ah] and won ($0.20) with a pair of Aces
Seat 2: Beta (big blind) showed [Kd Qd] and lost with high card King
"""
    native = parse(PokerStars, source)
    assert phh_export_capability(native).supported
    exported = export_hand_to_phh(native)
    parsed = build_hand(PHHDocument("probe.phh", "hand", 1, tomllib.loads(exported)))
    parsed.totalPot()
    assert compare_native_round_trip(native, parsed) is None
    assert native.pot.committed == parsed.pot.committed == {"Alpha": Decimal("0.10"), "Beta": Decimal("0.10")}
    assert native.collectees == parsed.collectees == {"Alpha": Decimal("0.20")}

    path = tmp_path / "roundtrip.phh"
    path.write_text(exported, encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    for expected in [(1, 0), (0, 1)]:
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(path))
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()
    db = Database(config)
    try:
        [(hid,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        rows = db.connection.execute(
            "SELECT p.name, hp.committed, hp.winnings, hp.rake FROM HandsPlayers hp "
            "JOIN Players p ON p.id=hp.playerId WHERE hp.handId=?",
            (hid,),
        ).fetchall()
        assert {name: (committed, winnings, rake) for name, committed, winnings, rake in rows} == {
            "Alpha": (10, 20, 0),
            "Beta": (10, 0, 0),
        }
        restored = hand_factory(hid, config, db)
        assert restored is not None
        restored.assembleHand()
        assert {name: row["totalProfit"] for name, row in restored.handsplayers.items()} == {"Alpha": 10, "Beta": -10}
    finally:
        db.close_connection()


def ipoker_source_disagreements(db):
    from fpdb_3_legacy.Card import encodeCard

    # Independent expectations from the public XML fixture, in cents and source run order.
    expected_seats = {1: (0, -700), 3: (45687, 325), 5: (45687, 325), 6: (0, -200)}
    seats = {
        seat: (award, profit)
        for seat, award, profit in db.connection.execute(
            "SELECT seatNo, winnings, totalProfit FROM HandsPlayers"
        ).fetchall()
    }
    findings = set()
    for seat in expected_seats.keys() | seats.keys():
        expected = expected_seats.get(seat)
        actual = seats.get(seat)
        if expected is None or actual is None:
            findings.add(("seat_population", seat))
        else:
            if actual[0] != expected[0]:
                findings.add(("seat_award", seat))
            if actual[1] != expected[1]:
                findings.add(("seat_profit", seat))
    expected_boards = {
        board: tuple(encodeCard(card) for card in ("6s", "3h", "Tc", "Jh", river))
        for board, river in ((1, "2s"), (2, "Kh"))
    }
    boards = {
        row[0]: tuple(row[1:])
        for row in db.connection.execute(
            "SELECT boardId, boardcard1, boardcard2, boardcard3, boardcard4, boardcard5 FROM Boards"
        ).fetchall()
    }
    for board in expected_boards.keys() | boards.keys():
        if boards.get(board) != expected_boards.get(board):
            findings.add(("board_identity", board))
    return findings


@pytest.mark.parametrize(
    ("mutation", "expected"),
    [
        ("cent_transfer", {("seat_award", 3), ("seat_profit", 3), ("seat_award", 5), ("seat_profit", 5)}),
        ("missing_winner", {("seat_award", 3), ("seat_profit", 3)}),
        ("swapped_rivers", {("board_identity", 1), ("board_identity", 2)}),
    ],
)
def test_stored_ipoker_mutations_identify_source_keys(tmp_path, mutation, expected):
    from fpdb_3_legacy.Card import encodeCard

    path = tmp_path / "session.xml"
    path.write_text(RIT_FILE, encoding="utf-8")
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
        assert ipoker_source_disagreements(db) == set()
        if mutation == "cent_transfer":
            db.connection.execute(
                "UPDATE HandsPlayers SET winnings=winnings-1, totalProfit=totalProfit-1 WHERE seatNo=3"
            )
            db.connection.execute(
                "UPDATE HandsPlayers SET winnings=winnings+1, totalProfit=totalProfit+1 WHERE seatNo=5"
            )
        elif mutation == "missing_winner":
            db.connection.execute("UPDATE HandsPlayers SET winnings=0, totalProfit=totalProfit-45687 WHERE seatNo=3")
        else:
            db.connection.execute(
                "UPDATE Boards SET boardcard5=CASE boardId WHEN 1 THEN ? WHEN 2 THEN ? END",
                (encodeCard("Kh"), encodeCard("2s")),
            )
        assert ipoker_source_disagreements(db) == expected
    finally:
        db.close_connection()


def _ipoker_card_images(dpr):
    from PySide6.QtGui import QColor, QPixmap

    colors = {}
    images = {0: QPixmap(round(30 * dpr), round(42 * dpr))}
    images[0].setDevicePixelRatio(dpr)
    images[0].fill(QColor("black"))
    for suit_index, suit in enumerate("shdc"):
        images[suit] = {}
        for rank in range(2, 15):
            color = QColor(16 + rank * 10, 24 + suit_index * 52, 180)
            image = QPixmap(round(30 * dpr), round(42 * dpr))
            image.setDevicePixelRatio(dpr)
            image.fill(color)
            images[suit][rank] = image
            colors[suit, rank] = color
    return images, colors


def _import_ipoker_runs(tmp_path):
    path = tmp_path / "session.xml"
    path.write_text(RIT_FILE, encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    for expected in [(1, 0), (0, 1)]:
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(path), "iPoker")
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()

    db = Database(config)
    return db


@pytest.mark.qt
@pytest.mark.parametrize("dpr", [1.0, 2.0])
def test_ipoker_stored_runs_paint_in_source_order(tmp_path, qapp, dpr):
    from types import SimpleNamespace

    from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout

    from fpdb_3_legacy import Card, Mucked
    from fpdb_3_legacy.hud_read_service import HudReadService

    db = _import_ipoker_runs(tmp_path)
    window = QFrame()
    anchor = QLabel()
    try:
        [(hid,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        service = SimpleNamespace(database=db)
        [(category,)] = db.connection.execute(
            "SELECT g.category FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId WHERE h.id=?", (hid,)
        ).fetchall()
        boards = HudReadService._boards(service, str(hid), category)
        expected_cards = [
            tuple(Card.encodeCard(card) for card in ("6s", "3h", "Tc", "Jh", river)) for river in ("2s", "Kh")
        ]
        assert [tuple(board[1:]) for board in boards] == expected_cards
        assert db.get_board_cards_many([str(hid)])[str(hid)] == boards
        layout = QVBoxLayout(window)
        label = QLabel(window)
        layout.addWidget(label)
        window.seen_cards = label
        images, colors = _ipoker_card_images(dpr)
        anchor.resize(240, 100)
        anchor.show()
        fake = SimpleNamespace(
            hud=SimpleNamespace(cards={"common": expected_cards[0]}, common_boards=boards),
            card_images=images,
            card_scale=1.0,
            card_width=30,
            card_height=42,
            displayed=False,
            _hud_anchor_window=lambda _seat: anchor,
        )
        fake._move_next_to_hud = lambda container, seat, width=None, height=None: Mucked.Flop_Mucked._move_next_to_hud(
            fake, container, seat, width, height
        )
        Mucked.Flop_Mucked.update_contents(fake, window, "common")
        qapp.processEvents()
        assert window.isVisible() and fake.displayed
        pixmap = label.pixmap()
        assert pixmap is not None
        effective_dpr = pixmap.devicePixelRatio()
        assert (pixmap.width() / effective_dpr, pixmap.height() / effective_dpr) == (150, 88)
        image = pixmap.toImage()
        for row, cards in enumerate(expected_cards):
            for slot, card in enumerate(cards):
                rank, suit = Card.valueSuitFromCard(card)
                assert (
                    image.pixelColor(round((slot * 30 + 15) * effective_dpr), round((row * 46 + 20) * effective_dpr))
                    == colors[suit, Card.card_map[rank]]
                )
    finally:
        window.close()
        anchor.close()
        db.close_connection()
