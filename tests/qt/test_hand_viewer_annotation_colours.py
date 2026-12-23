"""The marks of the Annotations column read on the rows they are painted on (#1151).

The cash viewer handed the drawing a dictionary of result colours it did not know, so it
fell back to dark defaults under every theme: 1.02:1 for the ``+N`` of a hovered row of
``light_blue``. And the marks were only ever fitted to three plain surfaces, when a row is
also hovered, tinted by the hand's result or selected.

Everything here reads the pixels of the table. The ink of a mark is its strongest pixel:
the strokes are thin, and the blends around them are all closer to the ground. ``+N`` is
the one mark set in a font, drawn bold here: a thin glyph may hold no solid pixel, and how
much it blends differs from one platform to the next.
"""

# pylint: disable=protected-access  # the rows are built from annotations set by hand

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QImage
from PySide6.QtWidgets import QApplication, QTableView

from fpdb_3_legacy import annotation_cell, color_contrast
from fpdb_3_legacy.annotation_cell import GAP, STAR_PX
from fpdb_3_legacy.hand_annotation_metadata import HandAnnotations
from fpdb_3_legacy.hand_annotation_model import REVIEW_REVIEWED, HandTag
from fpdb_3_legacy.tag_icons import ICON_PX
from tests.helpers.qt_application_state import application_state
from tests.qt.test_report_table_colours import _hand_viewer
from tests.qt.test_table_cell_colours import THEMES, Cell, _apply, _hover, _show
from tests.qt.test_table_columns_and_export import _hand, _Layouts
from tests.qt.test_tour_hand_viewer_annotations import _FakeFilters

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows, pytest.mark.usefixtures("collected_widgets")]

STATES = ("normal", "hover", "selected", "selected hover")
NETS = (685, -685, 0)


def _tags(*colors: str | None) -> tuple[HandTag, ...]:
    return tuple(HandTag(id=n, name=f"tag {n}", color=color, description=None) for n, color in enumerate(colors, 1))


#: What a hand carries beside its star, where that starts in the cell, and the ratio it needs.
AFTER_STAR = STAR_PX + GAP
MARKS: dict[str, tuple[dict[str, Any], int, float]] = {
    "star": ({}, 0, color_contrast.GRAPHIC_MIN),
    "tag": ({"tags": _tags(None)}, AFTER_STAR, color_contrast.GRAPHIC_MIN),
    "dark tag": ({"tags": _tags("#1b2026")}, AFTER_STAR, color_contrast.GRAPHIC_MIN),
    "pale tag": ({"tags": _tags("#f4f4f4")}, AFTER_STAR, color_contrast.GRAPHIC_MIN),
    "+N": ({"tags": _tags(*[None] * 8)}, AFTER_STAR + 3 * (ICON_PX + GAP), color_contrast.TEXT_MIN),
    "note": ({"has_note": True}, AFTER_STAR, color_contrast.GRAPHIC_MIN),
    "tick": ({"review_status": REVIEW_REVIEWED}, AFTER_STAR, color_contrast.GRAPHIC_MIN),
}


@pytest.fixture(autouse=True)
def _solid_glyphs(monkeypatch):
    def font() -> QFont:
        solid = QFont()
        solid.setPixelSize(14)
        solid.setBold(True)
        return solid

    monkeypatch.setattr(annotation_cell, "QApplication", SimpleNamespace(font=font, instance=QApplication.instance))


@pytest.fixture(params=THEMES)
def palette(request, monkeypatch):
    with application_state():
        yield _apply(request.param, monkeypatch)


def _cash(qtbot, hands: dict[int, Any], annotations: dict[int, HandAnnotations]) -> Any:
    """Filled by its own page load, which is what chose the colours of the marks."""
    page: Any = _hand_viewer(qtbot).window
    page.annotation_column.read = lambda _hand_ids: annotations
    page.importhand = hands.__getitem__
    page.all_handids = list(hands)
    assert page.render_page(0)
    return page


def _tournament(qtbot, hands: dict[int, Any], annotations: dict[int, HandAnnotations]) -> Any:
    from fpdb_3_legacy.GuiTourHandViewer import TourHandViewer

    config, layouts = MagicMock(), _Layouts()
    config.get_table_layout = layouts.get_table_layout
    config.set_table_layout = layouts.set_table_layout
    with (
        patch("fpdb_3_legacy.GuiTourHandViewer.Database.Database", return_value=MagicMock()),
        patch("fpdb_3_legacy.GuiTourHandViewer.Filters.Filters", side_effect=lambda *_a, **_k: _FakeFilters()),
    ):
        page = TourHandViewer(config, MagicMock(), None)
    qtbot.addWidget(page)
    page.filters = _FakeFilters()
    page.hands = hands
    page.annotation_column.annotations = annotations
    for hand_id, hand in hands.items():
        page.addHandRow(hand_id, hand)
    return page


VIEWERS = {"cash": _cash, "tournament": _tournament}


@pytest.fixture(params=VIEWERS)
def viewer(request, qtbot):
    """The builder and not the window: a test chooses the theme it is filled under."""

    def build() -> Any:
        rows = [(mark, net) for mark in MARKS for net in NETS]
        hands = {hand_id: _hand(net_collected={"alice": Decimal(net)}) for hand_id, (_mark, net) in enumerate(rows)}
        annotations = {
            hand_id: HandAnnotations(hand_id=hand_id, **MARKS[mark][0]) for hand_id, (mark, _net) in enumerate(rows)
        }
        hands[len(rows)] = _hand()  # and one without annotations
        page = VIEWERS[request.param](qtbot, hands, annotations)
        assert page.model.rowCount() == len(hands)
        page.resize(1500, 900)
        _show(page, qtbot)
        column = page.colnum["Annotations"]
        page.view.setColumnHidden(column, False)
        page.view.setColumnWidth(column, 200)
        return page

    return build


def _mark(view: QTableView, column: int, mark: str, net: int, state: str) -> Cell:
    """Put a row in ``state`` and read its ground and the ink of its mark off the pixels."""
    index = view.model().index(list(MARKS).index(mark) * len(NETS) + NETS.index(net), column)
    view.selectionModel().clear()
    _hover(view, None)
    view.scrollTo(index)
    if "selected" in state:
        view.selectRow(index.row())
    if "hover" in state:
        _hover(view, view.visualRect(index).center().toPointF())
    QApplication.processEvents()

    image = view.viewport().grab().toImage().convertToFormat(QImage.Format.Format_RGB32)
    scale = image.devicePixelRatio()
    rect = view.visualRect(index).adjusted(2, 2, -2, -2)
    cell = image.copy(QRect(rect.topLeft() * scale, rect.size() * scale))
    pixels = memoryview(cell.constBits()).cast("B").cast("I")
    columns = [set(pixels[x :: cell.width()]) for x in range(cell.width())]
    (ground,) = columns[-1]
    star = next(x for x, colors in enumerate(columns) if colors != {ground})
    # Two pixels early: the star's own margin on the grid is not in what was found.
    start = star + round(max(0, MARKS[mark][1] - 2) * scale)
    stop = star + round((STAR_PX - 2) * scale) if mark == "star" else len(columns)
    plain, *inks = (QColor(pixel).name() for pixel in (ground, *set().union(*columns[start:stop])))
    return Cell(plain, max(inks, key=lambda ink: color_contrast.contrast_ratio(ink, plain)))


def _faults(page: Any) -> list[str]:
    column = page.colnum["Annotations"]
    cells = {
        f"{mark}, {net}, {state}": (_mark(page.view, column, mark, net, state), MARKS[mark][2])
        for mark in MARKS
        for net in NETS
        for state in STATES
    }
    grounds = {name.rpartition(", ")[2]: cell.ground for name, (cell, _least) in cells.items()}
    assert len(set(grounds.values())) == 3, f"plain, hovered and selected rows are not told apart: {grounds}"
    return [f"{name}: {cell}" for name, (cell, least) in cells.items() if cell.ratio < least]


@pytest.mark.usefixtures("palette")
def test_every_mark_reads_on_every_row(viewer) -> None:
    faults = _faults(viewer())
    assert not faults, "\n".join(faults)


@pytest.mark.parametrize("themes", [THEMES, THEMES[::-1]], ids=["to light", "to dark"])
def test_the_marks_follow_a_live_theme_switch(viewer, themes, monkeypatch) -> None:
    """They are pictures, drawn when the page is filled: the switch has to draw them again."""
    with application_state():
        _apply(themes[0], monkeypatch)
        page = viewer()
        column = page.colnum["Annotations"]
        rows = range(page.model.rowCount())
        before = _mark(page.view, column, "star", 0, "normal")
        said = [(page.model.item(row, column).toolTip(), page.model.item(row, 0).text()) for row in rows]

        _apply(themes[1], monkeypatch)

        faults = _faults(page)
        assert not faults, "\n".join(faults)
        assert _mark(page.view, column, "star", 0, "normal").ink != before.ink
        assert [(page.model.item(row, column).toolTip(), page.model.item(row, 0).text()) for row in rows] == said


@pytest.mark.usefixtures("palette")
def test_a_hand_edited_while_it_is_selected_keeps_a_readable_mark(viewer) -> None:
    """An edit draws the cell again, by another way than the page and the theme switch."""
    page = viewer()
    column = page.colnum["Annotations"]
    row = list(MARKS).index("star") * len(NETS)
    page.annotation_column.annotations[row] = HandAnnotations(hand_id=row, has_note=True)
    page.annotation_column.repaint_row(row, row)

    assert "Note" in page.model.item(row, column).data(Qt.ItemDataRole.AccessibleTextRole)
    for state in STATES:
        cell = _mark(page.view, column, "star", NETS[0], state)
        assert cell.ratio >= color_contrast.GRAPHIC_MIN, f"{state}: {cell}"
