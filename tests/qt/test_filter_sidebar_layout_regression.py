"""Layout regression for the filter sidebar, as measurements rather than pixels (#951).

Pixel baselines differ with every platform's fonts, so they would fail on a machine that is not the one that
made them. What a redesign must not break is geometry, and geometry is the same everywhere: nothing wider than
the sidebar, no sideways scrolling, Apply and Reset fully in view, controls tall enough to hit, no two controls
overlapping. ``tools/render_filter_sidebar.py`` writes the pictures for a human to look at.
"""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QAbstractButton, QComboBox, QScrollArea, QWidget

from fpdb_3_legacy.filter_density import DENSITIES
from fpdb_3_legacy.filter_multiselect import MultiSelect
from fpdb_3_legacy.Filters import Filters
from fpdb_3_legacy.ThemeManager import ThemeManager

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

DISPLAYS = {
    "cash": {
        "Heroes": True,
        "Sites": True,
        "Games": True,
        "Limits": True,
        "Currencies": True,
        "Dates": True,
        "Button2": True,
        "Presets": True,
        "UseType": "ring",
    },
    "tournament": {
        "Heroes": True,
        "Sites": True,
        "Games": True,
        "Currencies": True,
        "TourneyBuyin": True,
        "Dates": True,
        "Button2": True,
        "Presets": True,
        "UseType": "tour",
    },
}
WIDTHS = (240, 320)
MIN_TARGET = 20  # px: below this a control is hard to hit


def _interactive(root: QWidget) -> list[QWidget]:
    found = [w for w in root.findChildren(QWidget) if isinstance(w, QAbstractButton | QComboBox | MultiSelect)]
    return [w for w in found if w.isVisibleTo(root) and w.width() > 0]


@pytest.fixture
def sidebar(qtbot, fresh_db, request):
    kind, density, width = request.param
    manager = ThemeManager()
    original = manager.get_filter_density()
    manager.set_filter_density(density, save=False)  # never the real config
    filters = Filters(fresh_db, DISPLAYS[kind])
    filters.apply_density()
    container = filters.build_sidebar()
    qtbot.addWidget(container)
    container.setFixedWidth(width)  # a control that wants more must not be able to widen the sidebar
    container.resize(width, 700)
    container.show()
    qtbot.wait(50)
    assert container.width() == width, f"the sidebar was asked for {width}px and is {container.width()}px"
    assert len(_interactive(filters)) >= 4, "the measurements below would check nothing"
    yield filters, container
    manager.set_filter_density(original, save=False)


CASES = [(k, d, w) for k in DISPLAYS for d in DENSITIES for w in WIDTHS]


@pytest.mark.parametrize("sidebar", CASES, indirect=True, ids=lambda c: "-".join(map(str, c)))
def test_the_sidebar_fits_its_width_and_keeps_apply_in_view(sidebar) -> None:
    filters, container = sidebar
    scroll = container.findChild(QScrollArea)
    assert scroll is not None
    assert not scroll.horizontalScrollBar().isVisible(), "a filter is wider than the sidebar"
    for widget in _interactive(filters):
        top_left = widget.mapTo(container, widget.rect().topLeft())
        assert top_left.x() >= 0 and top_left.x() + widget.width() <= container.width() + 1, (
            f"{widget.metaObject().className()} {widget.objectName()!r} ({widget.width()}px, parent "
            f"{widget.parentWidget().objectName() or widget.parentWidget().metaObject().className()}) "
            f"overflows the {container.width()}px sidebar"
        )
    for button in (filters.Button2, filters.reset_button):
        top_left = button.mapTo(container, button.rect().topLeft())
        assert 0 <= top_left.y() and top_left.y() + button.height() <= container.height(), "a footer button is cut off"
        assert top_left.x() >= 0 and top_left.x() + button.width() <= container.width() + 1


@pytest.mark.parametrize("sidebar", CASES, indirect=True, ids=lambda c: "-".join(map(str, c)))
def test_controls_are_tall_enough_and_do_not_overlap(sidebar) -> None:
    filters, _container = sidebar
    boxes = []
    for widget in _interactive(filters):
        assert widget.height() >= MIN_TARGET, (
            f"{widget.metaObject().className()} {widget.objectName()!r} is only {widget.height()}px tall"
        )
        origin = widget.mapTo(filters, widget.rect().topLeft())
        boxes.append((origin.x(), origin.y(), widget.width(), widget.height(), widget))
    for i, (x1, y1, w1, h1, a) in enumerate(boxes):
        for x2, y2, w2, h2, b in boxes[i + 1 :]:
            overlap_x = min(x1 + w1, x2 + w2) - max(x1, x2)
            overlap_y = min(y1 + h1, y2 + h2) - max(y1, y2)
            assert not (overlap_x > 1 and overlap_y > 1), (
                f"{a.objectName() or a.metaObject().className()} overlaps {b.objectName() or b.metaObject().className()}"
            )


def test_denser_settings_never_make_the_sidebar_taller(qtbot, fresh_db) -> None:
    """Compact <= Standard <= Comfortable, for the same content."""
    heights = {}
    original = ThemeManager().get_filter_density()
    for density in DENSITIES:
        ThemeManager().set_filter_density(density, save=False)
        filters = Filters(fresh_db, DISPLAYS["cash"])
        filters.apply_density()
        qtbot.addWidget(filters)
        filters.resize(300, 10)
        heights[density] = filters.sizeHint().height()
    ThemeManager().set_filter_density(original, save=False)
    ordered = [heights[d] for d in DENSITIES]
    assert ordered == sorted(ordered), heights
