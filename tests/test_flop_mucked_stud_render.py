"""Verify Flop_Mucked can render a full 7-card stud hand.

This is the pre-check before switching stud games from the legacy Stud_mucked
grid to the per-seat Flop_Mucked overlay used by hold'em/omaha. Flop_Mucked was
written for 2-4 hole cards, so we confirm it lays out all seven stud cards
side by side without truncation or error, for both unscaled and scaled decks.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QRect
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication, QLabel

from fpdb_3_legacy import Card, loggingFpdb
from fpdb_3_legacy.hud_diagnostics import hand_trace_key
from fpdb_3_legacy.hud_read_service import HudReadService
from fpdb_3_legacy.Mucked import Flop_Mucked, _board_trace_state, _window_visibility

pytestmark = pytest.mark.qt

CARD_W, CARD_H = 30, 42


def _fake_card_images() -> dict:
    images: dict = {0: QPixmap(CARD_W, CARD_H)}
    for suit in ("s", "h", "d", "c"):
        images[suit] = {rank: QPixmap(CARD_W, CARD_H) for rank in range(2, 15)}
    return images


def _make_flop_mucked(cards_by_seat: dict, scale: float, images: dict) -> Flop_Mucked:
    # Bypass __init__ (needs a live deck/HUD) and inject only what
    # update_contents touches.
    fm = Flop_Mucked.__new__(Flop_Mucked)
    fm.card_images = images
    fm.card_width = CARD_W
    fm.card_height = CARD_H
    fm.card_scale = scale
    fm.displayed = False
    fm.m_windows = {}
    fm.hud = SimpleNamespace(
        cards=cards_by_seat,
        layout=SimpleNamespace(hh_seats={s: s for s in cards_by_seat}),
        stat_dict={},
    )
    # Neutralise positioning/tooltip side effects.
    fm._move_next_to_hud = lambda *a, **k: None
    fm.get_id_from_seat = lambda i: None
    return fm


def _fake_container() -> SimpleNamespace:
    return SimpleNamespace(
        seen_cards=QLabel(),
        adjustSize=lambda: None,
        show=lambda: None,
        hide=lambda: None,
        isVisible=lambda: True,
        frameGeometry=lambda: QRect(0, 0, CARD_W * 5, CARD_H),
    )


def test_flop_mucked_renders_seven_stud_cards_unscaled(qapp) -> None:
    images = _fake_card_images()
    seat = 2
    hand = tuple(Card.encodeCard(c) for c in ("7h", "4s", "Jc", "As", "2d", "9h", "Kc"))
    fm = _make_flop_mucked({seat: hand}, scale=1.0, images=images)
    container = _fake_container()

    fm.update_contents(container, seat)

    pm = container.seen_cards.pixmap()
    assert not pm.isNull(), "no pixmap rendered for a 7-card stud hand"
    # All seven cards laid side by side, none dropped or clipped.
    assert pm.width() == CARD_W * 7
    assert pm.height() == CARD_H
    assert fm.displayed is True


def test_flop_mucked_renders_seven_stud_cards_scaled(qapp) -> None:
    images = _fake_card_images()
    seat = 5
    hand = tuple(Card.encodeCard(c) for c in ("Ts", "Td", "2c", "3c", "4c", "5c", "6c"))
    fm = _make_flop_mucked({seat: hand}, scale=0.7, images=images)
    container = _fake_container()

    fm.update_contents(container, seat)

    pm = container.seen_cards.pixmap()
    assert not pm.isNull()
    # Scratch is allocated at card_width * n_cards regardless of scale.
    assert pm.width() == CARD_W * 7
    assert pm.height() == CARD_H


def test_flop_mucked_folder_shows_only_exposed_upcards(qapp) -> None:
    images = _fake_card_images()
    seat = 1
    # Folded on an early street: only the door/upcards are known (rest 0).
    hand = (0, 0, Card.encodeCard("7s"), Card.encodeCard("2h"), 0, 0, 0)
    fm = _make_flop_mucked({seat: hand}, scale=1.0, images=images)
    container = _fake_container()

    fm.update_contents(container, seat)

    pm = container.seen_cards.pixmap()
    assert not pm.isNull()
    # visible_cards() drops the zeros -> two exposed cards only.
    assert pm.width() == CARD_W * 2


def test_flop_mucked_no_cards_renders_nothing(qapp) -> None:
    images = _fake_card_images()
    seat = 3
    fm = _make_flop_mucked({seat: (0, 0, 0, 0, 0, 0, 0)}, scale=1.0, images=images)
    container = _fake_container()

    fm.update_contents(container, seat)

    assert container.seen_cards.pixmap().isNull()
    assert fm.displayed is False


def test_muck_trace_records_board_paint_and_window_state_without_card_values(
    qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert qapp is QApplication.instance()
    target = tmp_path / "hud-trace.log"
    handler = logging.FileHandler(target, encoding="utf-8")
    trace_logger = loggingFpdb._hud_trace_log
    old_handlers, old_level = trace_logger.handlers[:], trace_logger.level
    monkeypatch.setattr(trace_logger, "handlers", [handler])
    trace_logger.setLevel(logging.INFO)
    try:
        board = tuple(Card.encodeCard(card) for card in ("Qh", "Jh", "Th", "2c", "3d"))
        fm = _make_flop_mucked({"common": board}, scale=1.0, images=_fake_card_images())
        fm.hud.common_boards = [(1, *board)]
        fm._trace_hand_key = hand_trace_key("private-hand-id-123")
        fm.update_contents(_fake_container(), "common")
        handler.flush()
    finally:
        handler.close()
        trace_logger.handlers = old_handlers
        trace_logger.setLevel(old_level)

    trace = target.read_text(encoding="utf-8")
    assert "stage=board_paint decision=paint runs=1 visible_cards=(5,)" in trace
    assert "stage=board_window shown=1 qt_visible=True screen_intersects=" in trace
    assert "private-hand-id-123" not in trace
    assert all(re.search(rf"(?<!\w){card}(?!\w)", trace) is None for card in ("Qh", "Jh", "Th", "2c", "3d"))


def test_interleaved_hands_keep_board_events_correlated_and_redacted(
    qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The production hand-switch path keeps paint and hide traces correlated."""
    assert qapp is QApplication.instance()
    target = tmp_path / "hud-interleaved.log"
    handler = logging.FileHandler(target, encoding="utf-8")
    trace_logger = loggingFpdb._hud_trace_log
    old_handlers, old_level = trace_logger.handlers[:], trace_logger.level
    monkeypatch.setattr(trace_logger, "handlers", [handler])
    trace_logger.setLevel(logging.INFO)
    try:
        board_a = tuple(Card.encodeCard(card) for card in ("Qh", "Jh", "Th", "2c", "3d"))
        board_b = tuple(Card.encodeCard(card) for card in ("4s", "5s", "6s", "7s", "8s"))
        first = _make_flop_mucked(
            {1: board_a, 2: board_b, "common": board_a}, scale=1.0, images=_fake_card_images()
        )
        first.params = {"timeout": 0}
        first.hud.common_boards = [(1, *board_a)]
        first.m_windows = {"common": _fake_container()}
        first.resize_windows = lambda: None

        first.update_gui("raw-hand-sentinel-first")
        first.hud.common_boards = [(1, *board_b)]
        first.update_gui("raw-hand-sentinel-second")
        first.hud.common_boards = [(1, *board_a)]
        first.update_gui("raw-hand-sentinel-first")
        handler.flush()
    finally:
        handler.close()
        trace_logger.handlers = old_handlers
        trace_logger.setLevel(old_level)

    trace = target.read_text(encoding="utf-8")
    first_key = hand_trace_key("raw-hand-sentinel-first")
    second_key = hand_trace_key("raw-hand-sentinel-second")
    assert first_key in trace and second_key in trace and first_key != second_key
    assert re.findall(r"hand_key=(\S+) stage=board_paint", trace) == [first_key, second_key, first_key]
    assert re.findall(r"hand_key=(\S+) stage=board_window", trace) == [first_key, second_key, first_key]
    assert re.findall(r"hand_key=(\S+) stage=hide reason=next_update", trace) == [first_key, second_key]
    assert "raw-hand-sentinel" not in trace
    assert all(
        re.search(rf"(?<!\w){card}(?!\w)", trace) is None
        for card in ("Qh", "Jh", "Th", "2c", "3d", "4s", "5s", "6s", "7s", "8s")
    )


def test_board_trace_distinguishes_absent_and_empty_boards() -> None:
    absent = SimpleNamespace(cards={}, common_boards=[], common_board_present=False)
    empty = SimpleNamespace(cards={"common": ()}, common_boards=[], common_board_present=True)

    assert _board_trace_state(absent) == ("absent", ())
    assert _board_trace_state(empty) == ("empty", (0,))


def test_window_trace_reports_hidden_shown_and_repositioned_state(qapp) -> None:
    window = QLabel()
    window.resize(20, 20)

    assert _window_visibility(window)[0] is False
    window.show()
    qapp.processEvents()
    assert _window_visibility(window) == (True, True)
    window.move(-10000, -10000)
    qapp.processEvents()
    assert _window_visibility(window) == (True, False)
    window.hide()
    qapp.processEvents()
    assert _window_visibility(window) == (False, False)
    window.deleteLater()
    qapp.processEvents()


def test_timeout_trace_uses_the_hand_key_that_started_the_timer(monkeypatch) -> None:
    import fpdb_3_legacy.Mucked as mucked_module

    fm = Flop_Mucked.__new__(Flop_Mucked)
    fm._trace_hand_key = "current-hand-key"
    fm._trace_timer_keys = {17: "timer-hand-key"}
    fm.timer_on = True
    killed = []
    hidden = []
    events = []
    fm.hide = lambda: hidden.append(True)
    monkeypatch.setattr(mucked_module.QObject, "killTimer", lambda _self, timer_id: killed.append(timer_id))
    monkeypatch.setattr(mucked_module, "hud_trace_enabled", lambda: True)
    monkeypatch.setattr(mucked_module, "hud_trace", lambda message, *args: events.append(message % args))

    fm.timerEvent(SimpleNamespace(timerId=lambda: 17))

    assert killed == [17]
    assert hidden == [True]
    assert any("hand_key=timer-hand-key" in event and "reason=timeout" in event for event in events)


def test_trace_failure_does_not_break_board_paint(monkeypatch) -> None:
    import fpdb_3_legacy.Mucked as mucked_module

    board = tuple(Card.encodeCard(card) for card in ("Qh", "Jh", "Th", "2c", "3d"))
    fm = _make_flop_mucked({"common": board}, scale=1.0, images=_fake_card_images())
    fm._trace_hand_key = "safe-key"
    fm.hud.common_boards = [(1, *board)]
    container = _fake_container()
    monkeypatch.setattr(mucked_module, "hud_trace_enabled", lambda: True)
    monkeypatch.setattr(mucked_module, "hud_trace", lambda *_args: (_ for _ in ()).throw(RuntimeError("trace")))

    fm.update_contents(container, "common")

    assert container.seen_cards.pixmap() is not None


def test_disabled_trace_skips_bounded_repeated_board_events(monkeypatch) -> None:
    import fpdb_3_legacy.Mucked as mucked_module

    monkeypatch.setattr(mucked_module, "hud_trace_enabled", lambda: False)
    monkeypatch.setattr(
        mucked_module,
        "hud_trace",
        lambda *_args: (_ for _ in ()).throw(AssertionError("disabled trace wrote an event")),
    )
    board = ((1, Card.encodeCard("Qh"), Card.encodeCard("Jh"), 0, 0, 0),)

    for _ in range(10):
        mucked_module._trace_board_paint("private-hand-id-123", board)
        mucked_module._trace_single_board_paint("private-hand-id-123", 2)


def test_5_omaha8_single_board_read_reaches_muck_board_painter(qapp) -> None:
    assert qapp is QApplication.instance()
    board = tuple(Card.encodeCard(card) for card in ("Qh", "Jh", "Th", "2c", "3d"))
    database = SimpleNamespace(
        get_cards=lambda _hand: {1: (Card.encodeCard("As"),), 2: (Card.encodeCard("Kd"),)},
        get_common_cards=lambda _hand: {"common": board},
    )
    cards = HudReadService._cards(SimpleNamespace(database=database), "42", "5_omaha8")
    images = _fake_card_images()
    fm = _make_flop_mucked(cards, scale=1.0, images=images)
    fm.hud.poker_game = "5_omaha8"
    fm.hud.common_boards = []
    container = _fake_container()

    assert Card.has_board(fm.hud.poker_game)
    fm.update_contents(container, "common")

    pixmap = container.seen_cards.pixmap()
    assert pixmap is not None and not pixmap.isNull()
    assert (pixmap.width(), pixmap.height()) == (CARD_W * 5, CARD_H)
    assert fm.displayed is True
