"""Regression tests for reading zoom and diagram inspection (#1290).

Use only a temporary synthetic guide and locally generated images.
"""

from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QImage, QTextCursor, QTextFormat
from PySide6.QtTest import QTest

from fpdb_3_legacy.help_reader import HelpReader

pytestmark = pytest.mark.qt


@pytest.fixture
def zoom_reader(qtbot, tmp_path: Path):
    svg = tmp_path / "diagram.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="320">'
        '<rect width="640" height="320" fill="#204060"/>'
        '<circle cx="320" cy="160" r="80" fill="#ffffff"/></svg>',
        encoding="utf-8",
    )
    image = QImage(640, 320, QImage.Format.Format_RGB32)
    image.fill(QColor("#407020"))
    assert image.save(str(tmp_path / "diagram.png"))
    guide = tmp_path / "guide.md"
    guide.write_text(
        "# Synthetic guide\n\n"
        + "\n\n".join(f"Section {i}: " + "Reading position and diagram context. " * 8 for i in range(60))
        + "\n\n![Flow of the sample action](diagram.svg)\n\n"
        + "![Alternate sample flow](diagram.png)\n\n"
        + "\n\n".join(f"End section {i}: " + "Additional details. " * 8 for i in range(15)),
        encoding="utf-8",
    )
    window = HelpReader(tmp_path)
    qtbot.addWidget(window)
    window.resize(760, 520)
    window.show()
    assert window.show_document(guide, title="Synthetic")
    qtbot.wait(50)
    return window


def _top_block(browser) -> int:
    return browser.cursorForPosition(QPoint(2, 2)).blockNumber()


def _images(browser):
    """Return image positions and formats from the actual rendered document."""
    block = browser.document().begin()
    while block.isValid():
        it = block.begin()
        while not it.atEnd():
            fragment = it.fragment()
            if fragment.isValid() and fragment.charFormat().isImageFormat():
                yield fragment.position(), fragment.charFormat().toImageFormat()
            it += 1
        block = block.next()


def _image_point(browser, position: int, image_format) -> QPoint:
    cursor = QTextCursor(browser.document())
    cursor.setPosition(position)
    browser.setTextCursor(cursor)
    browser.ensureCursorVisible()
    rect = browser.cursorRect(cursor)
    return QPoint(rect.x() + max(1, int(image_format.width() / 2)), rect.y() + max(1, int(image_format.height() / 2)))


def test_zoom_buttons_bounds_reset_and_real_layout(zoom_reader, qtbot) -> None:
    reader = zoom_reader
    browser = reader.browser
    assert browser.reading_zoom == 100
    initial_height = browser.document().size().height()
    QTest.mouseClick(reader.zoom_in_button, Qt.MouseButton.LeftButton)
    qtbot.wait(30)
    assert browser.reading_zoom == 125
    assert browser.document().size().height() > initial_height
    for _ in range(10):
        reader.zoom_in()
    assert browser.reading_zoom == 200
    assert not reader.zoom_in_button.isEnabled()
    for _ in range(10):
        reader.zoom_out()
    assert browser.reading_zoom == 75
    assert not reader.zoom_out_button.isEnabled()
    QTest.mouseClick(reader.zoom_reset_button, Qt.MouseButton.LeftButton)
    qtbot.wait(30)
    assert browser.reading_zoom == 100
    assert browser.document().size().height() == pytest.approx(initial_height, abs=2)


def test_zoom_and_reset_preserve_reading_section(zoom_reader, qtbot) -> None:
    reader = zoom_reader
    browser = reader.browser
    scrollbar = browser.verticalScrollBar()
    assert scrollbar.maximum() > 0
    scrollbar.setValue(scrollbar.maximum() // 2)
    qtbot.wait(30)
    original = _top_block(browser)
    assert original > 5
    for action in (reader.zoom_in, reader.zoom_in, reader.zoom_out, reader.reset_zoom):
        action()
        qtbot.wait(30)
        assert abs(_top_block(browser) - original) <= 1
    assert browser.reading_zoom == 100


def test_svg_and_png_have_descriptions_and_open_without_resizing_window(zoom_reader, qtbot) -> None:
    reader = zoom_reader
    browser = reader.browser
    images = list(_images(browser))
    assert len(images) == 2
    assert [fmt.property(QTextFormat.Property.ImageAltText) for _, fmt in images] == [
        "Flow of the sample action",
        "Alternate sample flow",
    ]
    original_size = reader.size()
    for position, fmt in images:
        point = _image_point(browser, position, fmt)
        qtbot.wait(20)
        QTest.mouseDClick(browser.viewport(), Qt.MouseButton.LeftButton, pos=point)
        qtbot.wait(20)
        viewer = browser.diagram_viewer
        assert viewer is not None and viewer.isVisible()
        assert reader.size() == original_size
        assert viewer.description == fmt.property(QTextFormat.Property.ImageAltText)
        assert viewer.image_label.pixmap().size().width() == 640
        viewer.zoom_in_button.click()
        assert viewer.zoom_percent == 125
        assert viewer.image_label.pixmap().size().width() == 800
        assert viewer.image_label.pixmap().size().height() == 400
        viewer.zoom_reset_button.click()
        assert viewer.zoom_percent == 100
        assert viewer.image_label.pixmap().size().width() == 640
        viewer.close()
        qtbot.wait(20)
