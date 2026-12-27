from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QStyleFactory

from fpdb_3_legacy.ModernSitePreferences import ModernSiteCard, ModernToggleSwitch

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.mark.parametrize("style_name", QStyleFactory.keys())
@pytest.mark.parametrize("initial", [False, True])
def test_every_horizontal_pixel_toggles_once(qtbot, style_name, initial):
    switch = ModernToggleSwitch()
    qtbot.addWidget(switch)
    style = QStyleFactory.create(style_name)
    switch.setStyle(style)
    switch.show()
    changes = []
    switch.toggled.connect(changes.append)
    for x in range(50):
        switch.setChecked(initial)
        changes.clear()
        QTest.mouseClick(switch, Qt.MouseButton.LeftButton, pos=QPoint(x, 12))
        assert switch.isChecked() is not initial, (style_name, initial, x)
        assert changes == [not initial]
    switch.setChecked(initial)
    changes.clear()
    QTest.mouseClick(switch, Qt.MouseButton.LeftButton, pos=QPoint(50, 12))
    assert switch.isChecked() is initial
    assert not changes
    switch.setFocus()
    QTest.keyClick(switch, Qt.Key.Key_Space)
    assert switch.isChecked() is not initial
    switch.setEnabled(False)
    changes.clear()
    QTest.mouseClick(switch, Qt.MouseButton.LeftButton, pos=QPoint(25, 12))
    assert not changes
    switch.setStyle(None)


def test_room_enabled_value_survives_reopening(qtbot):
    config = SimpleNamespace(enabled=False, screen_name="", hero_aliases=[], HH_path="", TS_path="")
    card = ModernSiteCard("PokerStars", config)
    qtbot.addWidget(card)
    card.enable_toggle.setChecked(True)
    config.enabled = card.get_values()["enabled"]
    reopened = ModernSiteCard("PokerStars", config)
    qtbot.addWidget(reopened)
    assert reopened.get_values()["enabled"] is True
