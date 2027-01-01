"""Exercise the real muck overlay and hand-scoped timeouts (#1395)."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimerEvent
from PySide6.QtGui import QColor, QPixmap

from fpdb_3_legacy import Card, Mucked

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_previous_hand_timeout_cannot_hide_new_board(qapp, qtbot):
    images = {0: QPixmap(30, 42)}
    images[0].fill(QColor("black"))
    for suit in "shdc":
        images[suit] = {}
        for rank in range(2, 15):
            image = QPixmap(30, 42)
            image.fill(QColor(rank * 15, "shdc".index(suit) * 60, 120))
            images[suit][rank] = image

    def cards(text):
        return tuple(Card.encodeCard(card) for card in text.split())

    hud = SimpleNamespace(
        parent=SimpleNamespace(
            deck=SimpleNamespace(get_all_card_images=lambda: images),
            hud_params={"card_ht": 42, "card_wd": 30},
        ),
        table=SimpleNamespace(x=20, y=20, width=400, height=300, topify=lambda _window: None),
        layout=SimpleNamespace(
            width=400, height=300, hh_seats=[None, 1, 2], location=[None, (40, 80), (180, 80)], common=(80, 130)
        ),
        max=2,
        stat_dict={},
        site_parameters={},
        aux_windows=[],
        poker_game="5_omaha8",
        cards={1: cards("As Ks Qh Jh Tc"), 2: cards("Ad Kd Qd Jd Td"), "common": cards("2c 3c 4c 5c 6c")},
    )
    overlay = Mucked.Flop_Mucked(hud, SimpleNamespace(), {"scale": 100, "timeout": 0.05})
    try:
        overlay.create()
        overlay.update_gui(1)
        common = overlay.m_windows["common"]
        assert common.isVisible()
        old_timer = next(iter(overlay._trace_timer_keys))
        overlay.params["timeout"] = 60
        hud.cards["common"] = cards("7d 8d 9d Td Jd")
        overlay.update_gui(2)
        new_timer = next(iter(overlay._trace_timer_keys))
        assert new_timer != old_timer
        assert len(overlay._trace_timer_keys) == 1
        assert common.isVisible()
        assert common.seen_cards.pixmap().width() == 150
        overlay.timerEvent(QTimerEvent(old_timer))
        qtbot.wait(100)
        assert common.isVisible()
        overlay.timerEvent(QTimerEvent(new_timer))
        assert not common.isVisible()

        overlay.update_gui(3)
        hud.cards = {1: cards("As Ks Qh Jh Tc"), "common": cards("2c 3c 4c 5c 6c")}
        overlay.update_gui(4)
        assert not common.isVisible()
        assert not overlay._trace_timer_keys
        overlay.timerEvent(QTimerEvent(999999))
        del overlay._trace_timer_keys  # A partially initialized overlay can be destroyed.
        overlay.destroy()
        assert not overlay.m_windows
    finally:
        overlay.destroy()
        qapp.processEvents()
