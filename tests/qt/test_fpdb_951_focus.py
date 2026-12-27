"""Keyboard focus remains available on the sidebar's wrapping actions (#951)."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from fpdb_3_legacy.filter_row import CollapsibleGroup, WrappingButton

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_sidebar_actions_accept_tab_focus(qtbot) -> None:
    host = QWidget()
    qtbot.addWidget(host)
    layout = QVBoxLayout(host)
    action = WrappingButton("Apply review filters")
    group = CollapsibleGroup("Advanced options")
    layout.addWidget(action)
    layout.addWidget(group)
    QWidget.setTabOrder(action, group.toggle)
    for button in (action, group.toggle):
        assert button.focusPolicy().value & Qt.FocusPolicy.TabFocus.value

    host.show()
    host.activateWindow()
    action.setFocus(Qt.FocusReason.TabFocusReason)
    qtbot.waitUntil(lambda: QApplication.focusWidget() is action)
    QTest.keyClick(action, Qt.Key.Key_Tab)
    qtbot.waitUntil(lambda: QApplication.focusWidget() is group.toggle)
    QTest.keyClick(group.toggle, Qt.Key.Key_Tab, Qt.KeyboardModifier.ShiftModifier)
    qtbot.waitUntil(lambda: QApplication.focusWidget() is action)
