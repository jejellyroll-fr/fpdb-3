"""The filter sidebar is a stack of labeled rows, measured on populated reports (#1088).

The sidebar used to give every criterion two bands of its own -- a heading, then a full-width
card under it -- and to stack its actions, so at 1280x800 with a 320px sidebar the period sat
below the fold and the bottom of the column was a wall of buttons, two of them painted as the
primary action. What this file measures is what the issue asks for instead:

* a criterion is one row: its name in a column on the left, its controls beside it;
* the controls of the default density are 28..32 logical pixels tall and the rows 6..8 apart;
* the criteria a reader needs and the one action that loads the report fit a 320px sidebar
  without sideways scrolling, and no name is shortened at that width;
* a sidebar too narrow for a row stacks its controls under its name rather than clipping them,
  and a shortened name still carries its whole text in its tooltip;
* the criteria that are not needed to read a report wait behind one toggle, closed;
* exactly one action is primary -- the one that runs the query -- and Reset is quiet.

The numbers are measured on widgets, so they mean the same thing on every platform, and the
screens come from :mod:`tools.report_screens`, the same assembly the report matrix and the
data tests use.
"""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QAbstractSpinBox, QComboBox, QDateEdit, QLineEdit, QScrollArea, QSpinBox, QWidget

from fpdb_3_legacy import text_scale
from fpdb_3_legacy.filter_density import metrics_for
from fpdb_3_legacy.ThemeManager import ThemeManager
from tools import report_screens as screens
from tools.report_corpus import build_corpus

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

BASE = (1280, 800)
SIDEBAR = 320

#: The band the issue asks a compact control to sit in, in logical pixels.
CONTROL_MIN, CONTROL_MAX = 28, 32
#: The band a row gap must sit in, in logical pixels.
GAP_MIN, GAP_MAX = 6, 8

#: The criteria a reader opens a report for, as the rows each screen shows (#1088).
ESSENTIAL: dict[str, tuple[str, ...]] = {
    "graph viewer": ("Preset:", "Hero:", "Sites:", "Games:", "Limits:", "Currencies:", "Date:"),
    "tournament graph viewer": ("Preset:", "Hero:", "Sites:", "Buyin:", "Currencies:", "Date:"),
    "ring player stats": ("Preset:", "Hero:", "Sites:", "Games:", "Limits:", "Currencies:", "Date:"),
}

#: The criteria those screens keep behind the toggle, closed until asked for.
FOLDED = ("Graphing Options:", "Positions:", "Number of Players:", "Grouping:", "Hole Cards:", "Tourney:")

FIELDS = (QComboBox, QDateEdit, QSpinBox, QLineEdit)


@pytest.fixture(scope="module")
def corpus(tmp_path_factory: pytest.TempPathFactory):
    return build_corpus(tmp_path_factory.mktemp("sidebar-rows"))


def _open(name: str, corpus) -> screens.Assembly:
    built = screens.assemble(name, corpus)
    built.show(*BASE)
    built.set_sidebar_width(SIDEBAR)
    for _ in range(3):
        screens.settle()
    return built


@pytest.fixture(params=sorted(ESSENTIAL))
def report(request, corpus):
    """One report, shown at the size and sidebar width the issue measures."""
    built = _open(request.param, corpus)
    try:
        yield built
    finally:
        screens.close(built)


def _scroll(built) -> QScrollArea:
    scroll = built.sidebar.findChild(QScrollArea)
    assert scroll is not None
    return scroll


def _rows(built):
    return [row for row in built.page.filters._rows if row.label.isVisible()]


def _labels(built) -> list[str]:
    return [row.label.full_text() for row in _rows(built)]


def _fields(built) -> list[QWidget]:
    """The sidebar's own fields: a spin box's inner line edit is not one of them."""
    found = [
        w
        for w in built.page.filters.findChildren(QWidget)
        if isinstance(w, FIELDS) and w.isVisible() and not isinstance(w.parentWidget(), QAbstractSpinBox)
    ]
    return [w for w in found if w.width() > 0]


def test_the_essential_rows_and_the_apply_button_fit_a_320px_sidebar(report) -> None:
    """No sideways scrolling, no shortened name, and the period above the footer."""
    scroll = _scroll(report)
    panel = report.page.filters

    assert not scroll.horizontalScrollBar().isVisible(), "the sidebar scrolls sideways at 320px"
    assert scroll.horizontalScrollBar().maximum() == 0
    assert panel.width() >= panel.minimumSizeHint().width(), "the panel was given less than it needs"

    labels = _labels(report)
    assert tuple(labels) == ESSENTIAL[report.name], f"{report.name} shows {labels}"

    viewport = scroll.viewport()
    for row in _rows(report):
        bottom = row.mapTo(viewport, QPoint(0, row.height())).y()
        assert bottom <= viewport.height(), f"{row.label.full_text()!r} is below the fold at {BASE}"
        assert row.label.text_fits(), f"{row.label.full_text()!r} is shortened in a {SIDEBAR}px sidebar"

    primary = getattr(panel, f"Button{panel.apply_button}")
    bottom = primary.mapTo(report.sidebar, QPoint(0, primary.height())).y()
    assert bottom <= report.sidebar.height(), "the button that loads the report is out of view"
    assert not scroll.verticalScrollBar().isVisible(), "the essential criteria do not fit the height"


@pytest.mark.parametrize("name", ["graph viewer", "tournament graph viewer"])
def test_a_row_keeps_its_name_beside_its_controls_at_320(name, corpus) -> None:
    """The cash and tournament graph viewers are the screens the issue measures (#1088).

    Which criteria a report needs differs, and one of them -- the hero card of the player
    stats, with its minimum-hands selector -- is wider than a row of this sidebar. Stacking
    it is the layout doing what the issue allows; what must not happen on the measured
    screens is a row that has the room and stacks anyway.
    """
    built = _open(name, corpus)
    try:
        rows = _rows(built)
        assert rows
        for row in rows:
            assert not row.stacked, f"{row.label.full_text()!r} stacks at {SIDEBAR}px, where it has room"
    finally:
        screens.close(built)


def test_the_controls_are_28_to_32_tall_and_the_rows_6_to_8_apart(report) -> None:
    """The compact density's two numbers, read off the widgets rather than promised."""
    metrics = metrics_for(ThemeManager().get_filter_density())
    assert metrics.control_height == CONTROL_MIN, "the default density is no longer the compact one"

    for field in _fields(report):
        assert CONTROL_MIN <= field.height() <= CONTROL_MAX, (
            f"{field.metaObject().className()} {field.objectName()!r} is {field.height()}px tall, "
            f"not the {CONTROL_MIN}..{CONTROL_MAX} the compact density asks for"
        )

    rows = _rows(report)
    assert len(rows) >= 3, "too few rows to measure a gap"
    for above, below in zip(rows, rows[1:], strict=False):
        top = above.mapTo(above.parentWidget(), QPoint(0, 0)).y()
        next_top = below.mapTo(below.parentWidget(), QPoint(0, 0)).y()
        gap = next_top - (top + above.height())
        assert GAP_MIN <= gap <= GAP_MAX, (
            f"{above.label.full_text()!r} and {below.label.full_text()!r} are {gap}px apart"
        )


def test_the_criteria_that_are_not_needed_wait_behind_one_toggle(report) -> None:
    """The graph and advanced options are folded, closed, and open on demand."""
    filters = report.page.filters
    group = filters._more
    if group is None:
        return  # this report has nothing to fold

    assert not group.open
    assert not group.body.isVisible()
    shown = _labels(report)
    for title in FOLDED:
        assert title not in shown, f"{title!r} is in the everyday rows instead of behind the toggle"

    group.set_open(True)
    screens.settle()
    assert group.body.isVisible()
    assert group.toggle.arrowType().name == "DownArrow"

    filters.rebuild()  # the controls are recreated after an import; the reader's choice is kept
    screens.settle()
    assert filters._more is not None
    assert filters._more.open, "a rebuild closed the group the reader had opened"


def test_a_sidebar_too_narrow_for_a_row_stacks_it_instead_of_clipping_it(qtbot, corpus) -> None:
    """At 200px the names go above their controls, and every name stays reachable."""
    from fpdb_3_legacy.Filters import Filters
    from tests.qt.test_filter_sidebar_layout_regression import DISPLAYS

    panel = Filters(corpus.db, DISPLAYS["cash"])
    container = panel.build_sidebar()
    qtbot.addWidget(container)
    # A sidebar only as wide as the panel needs, and a little: the width at which the
    # widest criterion has just stopped fitting beside its name (#1088).
    narrow = panel.minimumSizeHint().width() + 20
    container.setFixedWidth(narrow)  # a control that wants more must not widen the sidebar
    container.resize(narrow, 700)
    container.show()
    for _ in range(3):
        screens.settle()

    assert container.width() == narrow, f"the sidebar was asked for {narrow}px and is {container.width()}px"
    scroll = container.findChild(QScrollArea)
    assert scroll is not None
    assert not scroll.horizontalScrollBar().isVisible(), "a row is wider than the narrow sidebar"

    rows = [row for row in panel._rows if row.label.isVisible()]
    assert rows
    stacked = 0
    for row in rows:
        origin = row.label.mapTo(container, QPoint(0, 0))
        content = row.content.mapTo(container, QPoint(0, 0))
        assert origin.x() >= 0 and origin.x() + row.label.width() <= container.width() + 1
        assert content.x() + row.content.width() <= container.width() + 1
        # A row without the room for both puts its name above its controls, and a name the
        # column cannot hold is shortened with its whole text kept, never cut mid-glyph.
        needs = row.inline_width()
        if needs > row.width():
            assert row.stacked, f"{row.label.full_text()!r} needs {needs}px of a {row.width()}px row and did not stack"
            stacked += 1
        assert row.label.text_fits() or row.label.toolTip() == row.label.full_text()
    assert stacked, "no row of a 200px sidebar had to stack, so this proves nothing"


def test_enlarged_text_keeps_every_name_reachable(corpus) -> None:
    """At 125 % the sidebar grows or scrolls; it never hides a name behind a cut glyph."""
    app = screens.application()
    original = text_scale.current()
    try:
        text_scale.apply(1.25, app)
        built = _open("graph viewer", corpus)
        try:
            scroll = _scroll(built)
            panel = built.page.filters
            assert scroll.horizontalScrollBarPolicy().name == "ScrollBarAsNeeded", (
                "a disabled scroll bar hides what does not fit"
            )
            assert panel.width() >= panel.minimumSizeHint().width()
            assert not scroll.horizontalScrollBar().isVisible()
            rows = _rows(built)
            assert rows
            for row in rows:
                assert row.label.text_fits() or row.label.toolTip() == row.label.full_text(), (
                    f"{row.label.full_text()!r} was cut at 125 % text"
                )
                assert row.label.width() >= 1
        finally:
            screens.close(built)
    finally:
        text_scale.apply(original, app)


def test_one_action_is_primary_and_reset_is_the_quiet_one(report) -> None:
    """The button that runs the query is the only primary one; the others are secondary."""
    filters = report.page.filters
    primary = getattr(filters, f"Button{filters.apply_button}")
    assert primary.objectName() == "filterPrimary", f"{primary.text()!r} carries the query but is not primary"
    assert primary.height() >= CONTROL_MIN

    for index in (1, 2):
        button = getattr(filters, f"Button{index}", None)
        if button is not None and button is not primary:
            assert button.objectName() == "filterSecondary", f"{button.text()!r} is painted as a primary action"
    assert filters.reset_button.objectName() == "filterReset"
    assert filters.reset_button.height() <= primary.height(), "Reset is taller than the action it sits beside"


def test_focus_and_the_checked_state_do_not_lean_on_colour_alone() -> None:
    """A focused control grows a ring, and a ticked box keeps its tick (#1088).

    The chosen value of a multi-select or a check box must be readable in a screenshot
    printed in grey: the box draws a tick glyph, and keyboard focus repaints the two pixels
    of border every control already carries faintly, so an edge appears where there was
    none. A control whose only cue was a colour change would fail this.
    """
    css = ThemeManager().build_filter_stylesheet()
    for selector in (
        "#filterSidebar QPushButton#filterPrimary:focus",
        "#filterSidebar QPushButton#filterReset:focus",
        "#filterSidebar QToolButton:focus",
        "QCheckBox:focus, QRadioButton:focus",
        "QComboBox:focus, QDateEdit:focus, QSpinBox:focus, QLineEdit:focus",
    ):
        assert selector in css, f"{selector} has no focus rule"
    assert "QCheckBox::indicator:checked" in css and "polyline" in css, "a checked box is only a colour"
