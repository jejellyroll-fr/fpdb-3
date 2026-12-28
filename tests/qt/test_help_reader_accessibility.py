"""Accessible names and find feedback for the help reader (#1298)."""

from pathlib import Path

import pytest
from PySide6.QtGui import QAccessible, QAccessibleAnnouncementEvent
from PySide6.QtWidgets import QLabel, QLineEdit, QPushButton

from fpdb_3_legacy.help_reader import HelpReader

pytestmark = pytest.mark.qt


@pytest.fixture
def accessible_reader(qtbot, tmp_path: Path):
    guide = tmp_path / "guide.md"
    guide.write_text("# Guide\n\nOne needle.\n\nAnother needle.\n", encoding="utf-8")
    reader = HelpReader(tmp_path)
    qtbot.addWidget(reader)
    reader.show()
    assert reader.show_document(guide, title="Synthetic")
    qtbot.wait(20)
    return reader


def _widget(reader, cls, name):
    widget = reader.findChild(cls, name)
    assert widget is not None, name
    return widget


def _accessible_text(widget, role):
    interface = QAccessible.queryAccessibleInterface(widget)
    assert interface is not None
    return interface.text(role)


def test_history_buttons_expose_distinct_accessible_names(accessible_reader) -> None:
    for action in ("Back", "Forward", "Home"):
        button = _widget(accessible_reader, QPushButton, f"helpReader{action}Button")
        name = _accessible_text(button, QAccessible.Text.Name)
        assert action.lower() in name.lower(), (action, name)
        assert button.accessibleName() == name


def test_find_counter_announces_current_total_and_clears_stale_feedback(accessible_reader, qtbot) -> None:
    reader = accessible_reader
    reader.find_bar.open_bar()
    field = _widget(reader, QLineEdit, "helpFindField")
    counter = _widget(reader, QLabel, "helpFindCounter")

    field.setText("needle")
    qtbot.wait(10)
    first = _accessible_text(counter, QAccessible.Text.Description)
    assert counter.text() == "1 / 2"
    assert "1" in first and "2" in first

    reader.find_bar.next_match()
    qtbot.wait(10)
    second = _accessible_text(counter, QAccessible.Text.Description)
    assert counter.text() == "2 / 2"
    assert second != first and "2" in second

    reader.find_bar.previous_match()
    qtbot.wait(10)
    assert _accessible_text(counter, QAccessible.Text.Description) == first

    field.setText("absent")
    qtbot.wait(10)
    no_match = _accessible_text(counter, QAccessible.Text.Description)
    assert counter.text() == "0 / 0"
    assert "0" in no_match and no_match != first

    field.clear()
    qtbot.wait(10)
    assert counter.text() == ""
    cleared = _accessible_text(counter, QAccessible.Text.Description)
    assert cleared != no_match and cleared != first


def test_find_counter_accessibility_refreshes_after_page_change(accessible_reader, qtbot, tmp_path: Path) -> None:
    reader = accessible_reader
    reader.find_bar.open_bar()
    field = _widget(reader, QLineEdit, "helpFindField")
    counter = _widget(reader, QLabel, "helpFindCounter")
    field.setText("needle")
    qtbot.wait(10)
    first = _accessible_text(counter, QAccessible.Text.Description)
    other = tmp_path / "other.md"
    other.write_text("# Other\n\nOne needle.\n", encoding="utf-8")
    assert reader.show_document(other, title="Other")
    qtbot.wait(20)
    updated = _accessible_text(counter, QAccessible.Text.Description)
    assert counter.text() == "1 / 1"
    assert updated != first and "1" in updated


def test_find_announces_changes_politely_without_announcing_clear(accessible_reader, qtbot, monkeypatch) -> None:
    announcements = []

    def record(event):
        if isinstance(event, QAccessibleAnnouncementEvent):
            announcements.append((event.message(), event.politeness()))

    # Offscreen has no screen reader. Simulate an active accessibility bridge
    # and inspect the announcements sent to it by the reader.
    monkeypatch.setattr(QAccessible, "isActive", lambda: True)
    monkeypatch.setattr(QAccessible, "updateAccessibility", record)
    reader = accessible_reader
    reader.find_bar.open_bar()
    field = _widget(reader, QLineEdit, "helpFindField")
    field.setText("needle")
    qtbot.wait(10)
    assert announcements
    assert announcements[-1][1] == QAccessible.AnnouncementPoliteness.Polite
    first = announcements[-1][0]
    assert "1" in first and "2" in first

    reader.find_bar.next_match()
    qtbot.wait(10)
    assert announcements[-1][0] != first
    assert "2" in announcements[-1][0]
    field.setText("absent")
    qtbot.wait(10)
    assert "0" in announcements[-1][0]
    count = len(announcements)
    field.clear()
    qtbot.wait(10)
    assert len(announcements) == count
