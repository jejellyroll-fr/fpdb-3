"""Repeated Study row measurements reuse wrapping without hiding text changes."""

import pytest
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QStyleOptionViewItem

from fpdb_3_legacy import GuiStudyExplorerList as rows

pytestmark = pytest.mark.qt


@pytest.fixture(autouse=True)
def clear_row_measurement_cache():
    rows._wrapped_line_count.cache_clear()
    yield
    rows._wrapped_line_count.cache_clear()


def test_repeated_row_measurement_reuses_wrapping(qtbot, monkeypatch):
    view = QListWidget()
    qtbot.addWidget(view)
    item = QListWidgetItem("Unique layout cache regression title with several words")
    item.setData(rows._CONTEXT, "Unique layout cache regression context")
    view.addItem(item)
    delegate = rows._StudyRowDelegate(view)
    option = QStyleOptionViewItem()
    option.font = QFont()
    index = view.model().index(0, 0)
    calls = []
    original = rows._wrapped_lines

    def counted(*args):
        calls.append(args[0])
        return original(*args)

    monkeypatch.setattr(rows, "_wrapped_lines", counted)
    first = delegate.sizeHint(option, index)
    measured = len(calls)
    assert measured == 2
    assert delegate.sizeHint(option, index) == first
    assert len(calls) == measured

    item.setText("A different title with more words to wrap across the row")
    delegate.sizeHint(option, index)
    assert len(calls) > measured


@pytest.mark.usefixtures("qapp")
def test_row_measurement_cache_separates_font_and_width(monkeypatch):
    normal = QFont()
    bold = QFont(normal)
    bold.setBold(True)
    calls = []
    original = rows._wrapped_lines

    def counted(*args):
        calls.append(args)
        return original(*args)

    monkeypatch.setattr(rows, "_wrapped_lines", counted)
    text = "A title that wraps differently as the available width changes"
    for font, width in ((normal, 40), (normal, 80), (bold, 80)):
        assert rows._wrapped_line_count(text, font, width, 16) == len(original(text, font, width))
    assert len(calls) == 3
    rows._wrapped_line_count(text, QFont(bold), 80, 16)
    assert len(calls) == 3
