"""Measure the help reader's actual Qt painting on synthetic guides (#1291).

Set FPDB_HELP_QA_CAPTURE_DIR to save the narrow and wide screenshots and
measurements outside the repository. No personal configuration is loaded.
"""

import json
import os
from collections import Counter
from pathlib import Path

import pytest
from PySide6.QtGui import QColor, QImage, QPainter, QTextCursor, QTextFormat
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy import color_contrast, text_scale
from fpdb_3_legacy.help_reader import HelpReader
from fpdb_3_legacy.ThemeManager import ThemeManager
from tests.helpers.qt_application_state import application_state, switch_theme_like_the_app

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

THEMES = ("light_blue.xml", "dark_teal.xml")
SCALES = (1.0, 1.5, 2.0)
TEXT_SAMPLES = ("TableToken", "InlineToken", "CodeToken", "LinkToken")


@pytest.fixture
def guide(tmp_path: Path) -> Path:
    (tmp_path / "diagram.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="240" height="70">'
        '<rect x="20" y="20" width="160" height="12" fill="#202020"/>'
        '<circle cx="200" cy="26" r="10" fill="#202020"/></svg>',
        encoding="utf-8",
    )
    raster = QImage(240, 70, QImage.Format.Format_ARGB32)
    raster.fill(QColor(0, 0, 0, 0))
    painter = QPainter(raster)
    painter.fillRect(20, 20, 160, 12, QColor("#f5f5f5"))
    painter.end()
    assert raster.save(str(tmp_path / "diagram.png"))
    page = tmp_path / "guide.md"
    page.write_text(
        "# Synthetic guide\n\n"
        "| Column |\n| --- |\n| TableToken |\n\n"
        "Inline `InlineToken` text.\n\n"
        "```\nCodeToken\n```\n\n"
        "[LinkToken](https://example.invalid/guide)\n\n"
        "![Dark vector diagram](diagram.svg)\n\n"
        "![Light raster diagram](diagram.png)\n",
        encoding="utf-8",
    )
    return page


@pytest.fixture
def themed_reader(qtbot, guide, theme, scale):
    previous_scale = text_scale.current()
    manager = ThemeManager()
    with application_state():
        try:
            switch_theme_like_the_app(theme)
            # The global preference stops at 1.5×. The reader's own zoom
            # provides the supported 200% view for the 2× case.
            assert manager.set_text_scale(scale if scale <= 1.5 else 1.0, save=False)
            reader = HelpReader(guide.parent)
            qtbot.addWidget(reader)
            reader.resize(1100, 760)
            reader.show()
            assert reader.show_document(guide, title="Synthetic contrast")
            if scale == 2.0:
                for _step in range(4):
                    reader.zoom_in()
                assert reader.browser.reading_zoom == 200
            QApplication.processEvents()
            yield reader
        finally:
            manager.set_text_scale(previous_scale, save=False)


def _hex(pixel) -> str:
    return f"#{pixel.red():02x}{pixel.green():02x}{pixel.blue():02x}"


def _painted_pair(browser, token: str) -> tuple[str, str, float]:
    """Find solid glyph and ground pixels inside the rendered token.

    The most frequent colour is the ground. Among colours occurring at least
    three times, the furthest from that ground is the solid ink. This ignores
    single antialiased edge pixels and does not rely on declared CSS colours.
    """
    found = browser.document().find(token)
    assert not found.isNull(), token
    start = found.selectionStart()
    end = found.selectionEnd()
    cursor = QTextCursor(browser.document())
    cursor.setPosition(start)
    browser.setTextCursor(cursor)
    browser.ensureCursorVisible()
    QApplication.processEvents()
    first = browser.cursorRect(cursor)
    cursor.setPosition(end)
    last = browser.cursorRect(cursor)
    assert first.y() == last.y(), f"{token} wrapped in the measurement viewport"
    image = browser.viewport().grab().toImage()
    left, right = max(0, first.x()), min(image.width(), last.x())
    top, bottom = max(0, first.y()), min(image.height(), first.bottom() + 1)
    counts = Counter(_hex(image.pixelColor(x, y)) for y in range(top, bottom) for x in range(left, right))
    assert counts, f"{token} was outside the viewport"
    ground = counts.most_common(1)[0][0]
    candidates = [color for color, count in counts.items() if count >= 3 and color != ground]
    assert candidates, f"No solid ink measured for {token}: {counts.most_common(5)}"
    ink = max(candidates, key=lambda color: color_contrast.contrast_ratio(color, ground))
    return ink, ground, color_contrast.contrast_ratio(ink, ground)


def _diagram_position(browser, description: str) -> int:
    block = browser.document().begin()
    position = None
    while block.isValid():
        iterator = block.begin()
        while not iterator.atEnd():
            fragment = iterator.fragment()
            fmt = fragment.charFormat()
            if fmt.isImageFormat() and fmt.property(QTextFormat.Property.ImageAltText) == description:
                position = fragment.position()
            iterator += 1
        block = block.next()
    assert position is not None, description
    return position


def _diagram_pair(browser, description: str) -> tuple[str, str, float]:
    """Measure synthetic marks against their actual painted ground."""
    cursor = QTextCursor(browser.document())
    position = _diagram_position(browser, description)
    cursor.setPosition(position)
    browser.setTextCursor(cursor)
    browser.ensureCursorVisible()
    QApplication.processEvents()
    rect = browser.cursorRect(cursor)
    image = browser.viewport().grab().toImage()
    left, top = rect.x(), rect.y()
    counts = Counter(
        _hex(image.pixelColor(x, y))
        for y in range(max(0, top + 5), min(image.height(), top + 65))
        for x in range(max(0, left + 5), min(image.width(), left + 235))
    )
    assert counts, "Diagram was outside the viewport"
    ground = counts.most_common(1)[0][0]
    candidates = [color for color, count in counts.items() if count >= 3 and color != ground]
    assert candidates, f"No diagram marks measured: {counts.most_common(5)}"
    ink = max(candidates, key=lambda color: color_contrast.contrast_ratio(color, ground))
    return ink, ground, color_contrast.contrast_ratio(ink, ground)


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("scale", SCALES)
def test_reader_painted_contrast(themed_reader, theme, scale) -> None:
    browser = themed_reader.browser
    output = os.environ.get("FPDB_HELP_QA_CAPTURE_DIR")
    target = Path(output) if output else None
    prefix = f"{theme.removesuffix('.xml')}-{scale:g}"
    all_measures = {}
    sizes = {}
    for label, width, height in (("wide", 1100, 760), ("narrow", 620, 520)):
        themed_reader.resize(width, height)
        QApplication.processEvents()
        sizes[label] = [themed_reader.width(), themed_reader.height()]
        measures = {token: _painted_pair(browser, token) for token in TEXT_SAMPLES}
        measures["Vector diagram"] = _diagram_pair(browser, "Dark vector diagram")
        measures["Raster diagram"] = _diagram_pair(browser, "Light raster diagram")
        all_measures[label] = measures
        if target:
            target.mkdir(parents=True, exist_ok=True)
            browser.scroll_to_start()
            QApplication.processEvents()
            assert themed_reader.grab().save(str(target / f"{prefix}-{label}.png"))
    if output:
        (target / f"{prefix}.json").write_text(
            json.dumps({"measurements": all_measures, "windowSizes": sizes}, indent=2), encoding="utf-8"
        )
    failures = []
    for label, measures in all_measures.items():
        for token, (ink, ground, ratio) in measures.items():
            minimum = color_contrast.GRAPHIC_MIN if token.endswith("diagram") else color_contrast.TEXT_MIN
            if ratio < minimum:
                failures.append(f"{label}: {token} {ink} on {ground} is {ratio:.2f}:1")
    assert not failures, f"{theme} at {scale:g}×: {'; '.join(failures)}"


@pytest.mark.parametrize("theme", ["light_blue.xml"])
@pytest.mark.parametrize("scale", [1.0])
def test_open_reader_repaints_when_theme_changes(themed_reader, qtbot) -> None:
    browser = themed_reader.browser
    browser.set_reading_zoom(150)
    original_text = browser.toPlainText()
    before = _painted_pair(browser, "LinkToken")
    switch_theme_like_the_app("dark_teal.xml")
    qtbot.wait(60)
    dark = _painted_pair(browser, "LinkToken")
    assert dark[:2] != before[:2]
    assert dark[2] >= color_contrast.TEXT_MIN
    assert _diagram_pair(browser, "Dark vector diagram")[2] >= color_contrast.GRAPHIC_MIN
    assert browser.reading_zoom == 150
    assert browser.toPlainText() == original_text

    switch_theme_like_the_app("light_blue.xml")
    qtbot.wait(60)
    restored = _painted_pair(browser, "LinkToken")
    assert restored[:2] == before[:2]
    assert restored[2] >= color_contrast.TEXT_MIN


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("scale", [1.0])
def test_mixed_ink_diagram_remains_readable_inline_and_in_viewer(themed_reader, guide) -> None:
    from PySide6.QtCore import QPoint

    mixed = guide.parent / "mixed.svg"
    mixed.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="240" height="70">'
        '<rect x="20" y="20" width="80" height="12" fill="#202020"/>'
        '<rect x="140" y="20" width="80" height="12" fill="#f5f5f5"/></svg>',
        encoding="utf-8",
    )
    guide.write_text("# Mixed diagram\n\n![Mixed ink](mixed.svg)\n", encoding="utf-8")
    assert themed_reader.show_document(guide, title="Mixed diagram")
    browser = themed_reader.browser
    cursor = QTextCursor(browser.document())
    cursor.setPosition(_diagram_position(browser, "Mixed ink"))
    browser.setTextCursor(cursor)
    browser.ensureCursorVisible()
    QApplication.processEvents()
    rect = browser.cursorRect(cursor)
    viewport = browser.viewport().grab().toImage()

    def assert_readable(image, x, y):
        ground = _hex(image.pixelColor(x + 5, y + 5))
        for offset in (60, 180):
            ink = _hex(image.pixelColor(x + offset, y + 26))
            assert color_contrast.contrast_ratio(ink, ground) >= color_contrast.GRAPHIC_MIN, (
                f"Mixed diagram: {ink} on {ground}"
            )

    assert_readable(viewport, rect.x(), rect.y())
    assert browser.open_diagram_at(QPoint(rect.x() + 60, rect.y() + 26))
    viewer = browser.diagram_viewer
    assert viewer is not None
    assert_readable(viewer.image_label.pixmap().toImage(), 0, 0)
    viewer.zoom_in()
    assert viewer.zoom_percent == 125
    image = viewer.image_label.pixmap().toImage()
    ground = _hex(image.pixelColor(5, 5))
    for x in (75, 225):
        ink = _hex(image.pixelColor(x, 32))
        assert color_contrast.contrast_ratio(ink, ground) >= color_contrast.GRAPHIC_MIN
