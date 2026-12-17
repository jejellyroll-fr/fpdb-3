"""The searchable multi-select of the filter sidebar (#951)."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy.filter_model import Selection
from fpdb_3_legacy.filter_multiselect import MultiSelect, Option

pytestmark = pytest.mark.qt

OPTIONS = [
    Option("EUR:nl:100", "€0.50/€1", "NL · EUR", (100,)),
    Option("EUR:nl:200", "€1/€2", "NL · EUR", (200,)),
    Option("USD:nl:100", "$0.50/$1", "NL · USD", (100,)),
    Option("USD:pl:200", "PLO 200", "PL · USD", (200,)),
]


@pytest.fixture
def box(qtbot) -> MultiSelect:
    widget = MultiSelect()
    qtbot.addWidget(widget)
    widget.set_options(OPTIONS)
    return widget


def test_starts_on_all(box) -> None:
    assert box.selection() == Selection.all()
    assert box.text() == "All"


def test_summary_none_one_and_many(box) -> None:
    box.set_selection(Selection.none())
    assert box.text() == "None"
    box.set_selection(Selection.subset(["USD:pl:200"]))
    assert box.text() == "PLO 200"
    box.set_selection(Selection.subset(["USD:pl:200", "EUR:nl:100"]))
    assert box.text() == "2 selected"
    assert "PLO 200" in box.toolTip() and "€0.50/€1" in box.toolTip()


def test_checking_by_hand_gives_subset_and_all(box, qtbot) -> None:
    box.set_selection(Selection.none())
    items = box._items
    with qtbot.waitSignal(box.selectionChanged):
        items["EUR:nl:100"].setCheckState(Qt.CheckState.Checked)
    assert box.selection() == Selection.subset(["EUR:nl:100"])
    for key in ("EUR:nl:200", "USD:nl:100", "USD:pl:200"):
        items[key].setCheckState(Qt.CheckState.Checked)
    assert box.selection() == Selection.all()


def test_same_looking_values_in_two_currencies_stay_distinct(box) -> None:
    box.set_selection(Selection.subset(["EUR:nl:100"]))
    assert box.selection().values == ("EUR:nl:100",)
    assert not box.selection().contains("USD:nl:100")


def test_visible_actions_do_not_touch_hidden_rows(box) -> None:
    box.set_selection(Selection.none())
    box._popup.search.setText("usd")
    box._popup.buttons["visible"].click()
    assert box.selection() == Selection.subset(["USD:nl:100", "USD:pl:200"])
    box._popup.buttons["clear_visible"].click()
    assert box.selection() == Selection.none()


def test_clear_visible_keeps_hidden_selection(box) -> None:
    box.set_selection(Selection.subset(["EUR:nl:100", "USD:pl:200"]))
    box._popup.search.setText("plo")
    box._popup.buttons["clear_visible"].click()
    assert box.selection() == Selection.subset(["EUR:nl:100"])


def test_all_actions_ignore_the_search(box) -> None:
    box._popup.search.setText("plo")
    box._popup.buttons["clear"].click()
    assert box.selection() == Selection.none()
    box._popup.buttons["all"].click()
    assert box.selection() == Selection.all()


def test_search_keeps_group_headers_with_matches_only(box) -> None:
    box._popup.search.setText("plo")
    shown = [box._proxy.index(r, 0).data() for r in range(box._proxy.rowCount())]
    assert shown == ["PL · USD", "PLO 200"]


def test_refresh_keeps_subset_and_reports_lost_values(box) -> None:
    box.set_selection(Selection.subset(["EUR:nl:100", "USD:pl:200"]))
    lost = box.set_options(
        [o for o in OPTIONS if o.id != "USD:pl:200"] + [Option("EUR:nl:500", "€2.50/€5", "NL · EUR", (500,))]
    )
    assert lost == ("USD:pl:200",)
    assert box.selection() == Selection.subset(["EUR:nl:100"])  # not widened to All


def test_refresh_lets_all_follow_new_options(box) -> None:
    box.set_options([*OPTIONS, Option("EUR:nl:500", "€2.50/€5", "NL · EUR", (500,))])
    assert box.selection() == Selection.all()
    assert all(i.checkState() == Qt.CheckState.Checked for i in box._items.values())


def test_refresh_losing_every_selected_value_is_none_not_all(box) -> None:
    box.set_selection(Selection.subset(["USD:pl:200"]))
    box.set_options(OPTIONS[:2])
    assert box.selection() == Selection.none()


def test_options_sorted_numerically_within_group(qtbot) -> None:
    widget = MultiSelect()
    qtbot.addWidget(widget)
    widget.set_options([Option("a", "x", "g", (1000,)), Option("b", "y", "g", (25,)), Option("c", "z", "g", (100,))])
    assert widget.option_ids() == ["b", "c", "a"]


def test_long_list_is_model_backed(qtbot) -> None:
    widget = MultiSelect()
    qtbot.addWidget(widget)
    widget.set_options([Option(str(i), f"T{i}") for i in range(5000)])
    assert widget._model.rowCount() == 5000
    assert len(widget._popup.findChildren(type(widget))) == 0  # no widget per value


def test_select_all_before_options_exist_keeps_all(qtbot) -> None:
    empty = MultiSelect()
    qtbot.addWidget(empty)
    empty.set_selection(Selection.none())
    empty._popup.buttons["all"].click()
    assert empty.selection() == Selection.all()
    empty.set_options(OPTIONS)
    assert empty.selection() == Selection.all()
    assert all(item.checkState() == Qt.CheckState.Checked for item in empty._items.values())


def test_clear_before_options_exist_keeps_none(qtbot) -> None:
    empty = MultiSelect()
    qtbot.addWidget(empty)
    empty._popup.buttons["clear"].click()
    empty.set_options(OPTIONS)
    assert empty.selection() == Selection.none()


def test_space_toggles_the_current_row_and_escape_closes_the_popup(box, qtbot) -> None:
    """The user guide promises both; the list is native, so check it really does."""
    from PySide6.QtTest import QTest

    box.set_selection(Selection.none())
    box.show_popup()
    qtbot.waitUntil(box._popup.isVisible)
    view = box._popup.list
    first_option = next(
        r for r in range(box._proxy.rowCount()) if not box._proxy.index(r, 0).data(Qt.ItemDataRole.UserRole + 1)
    )
    view.setCurrentIndex(box._proxy.index(first_option, 0))
    view.setFocus()
    QTest.keyClick(view, Qt.Key.Key_Space)
    assert box.selection().mode.value == "subset" and len(box.selection().values) == 1
    QTest.keyClick(box._popup, Qt.Key.Key_Escape)
    assert not box._popup.isVisible()


# What the closed control says, and what the keyboard can do with it (#1089).


def test_the_closed_button_shows_a_dropdown_arrow(qtbot) -> None:
    """A value printed on the sidebar reads as text; the arrow says a list opens."""
    built = MultiSelect()  # as the sidebar builds it, without the test touching the arrow
    plain = MultiSelect()
    for widget in (built, plain):
        qtbot.addWidget(widget)
        widget.set_options(OPTIONS)
        widget.set_selection(Selection.subset(("USD:pl:200",)))
    plain.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
    plain.setArrowType(Qt.ArrowType.NoArrow)

    assert built.arrowType() == Qt.ArrowType.DownArrow
    assert built.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonTextBesideIcon
    # The arrow takes room of its own, so the value never runs under it.
    assert built.sizeHint().width() > plain.sizeHint().width()


def test_the_accessible_line_is_the_criterion_and_its_value(box) -> None:
    box.setAccessibleName("Games")
    assert "Games: All" == box.accessibleName()

    box.set_selection(Selection.none())
    assert box.accessibleName() == "Games: None"

    box.set_selection(Selection.subset(["USD:pl:200"]))
    assert box.accessibleName() == "Games: PLO 200"

    box.set_selection(Selection.subset(["USD:pl:200", "EUR:nl:100"]))
    assert box.accessibleName() == "Games: 2 selected"
    assert "€0.50/€1" in box.accessibleDescription() and "PLO 200" in box.accessibleDescription()


def test_the_four_states_are_told_apart_by_kind_not_by_words(box) -> None:
    box.set_selection(Selection.all())
    assert (box.summary().kind, box.summary().text) == ("all", "All")
    box.set_selection(Selection.none())
    assert (box.summary().kind, box.summary().text) == ("none", "None")
    box.set_selection(Selection.subset(["EUR:nl:100"]))
    assert box.summary().kind == "one"
    box.set_selection(Selection.subset(["EUR:nl:100", "USD:pl:200"]))
    assert box.summary().kind == "many" and box.summary().many


@pytest.mark.parametrize(
    ("typed", "shown"),
    [
        ("$0.50/$1", ["$0.50/$1"]),  # a dollar sign is a dollar sign, not an anchor
        ("(", []),  # no label holds a lone bracket, and it is not a group either
        (".*", []),  # a literal dot and star match no stake
        ("€1/€2", ["€1/€2"]),
        ("1/€2", ["€1/€2"]),
    ],
)
def test_search_takes_what_is_typed_literally(box, typed: str, shown: list[str]) -> None:
    """A stake is punctuation: the search must not read it as a regular expression."""
    box._popup.search.setText(typed)

    labels = [box._proxy.index(r, 0).data() for r in range(box._proxy.rowCount())]
    assert [label for label in labels if label in {"€0.50/€1", "€1/€2", "$0.50/$1", "PLO 200"}] == shown


def test_a_stake_holding_parentheses_is_found_by_its_parenthesis(qtbot) -> None:
    widget = MultiSelect()
    qtbot.addWidget(widget)
    widget.set_options([Option("b1", "$5.50 ($5.00 + $0.50)", "USD", (550,)), Option("b2", "Freeroll", "USD", (0,))])

    widget._popup.search.setText("($5.00")

    shown = [
        widget._proxy.index(r, 0).data()
        for r in range(widget._proxy.rowCount())
        if not widget._proxy.index(r, 0).data(Qt.ItemDataRole.UserRole + 1)
    ]
    assert shown == ["$5.50 ($5.00 + $0.50)"]  # the group header stays, the other value does not


def test_escape_takes_the_search_back_before_it_closes_the_list(box, qtbot) -> None:
    from PySide6.QtTest import QTest

    box.show_popup()
    qtbot.waitUntil(box._popup.isVisible)
    box._popup.search.setText("plo")

    QTest.keyClick(box._popup.search, Qt.Key.Key_Escape)
    assert box._popup.isVisible() and not box._popup.search.text()

    QTest.keyClick(box._popup.search, Qt.Key.Key_Escape)
    assert not box._popup.isVisible()


def test_down_from_the_search_reaches_the_first_value(box, qtbot) -> None:
    from PySide6.QtTest import QTest

    box.show_popup()
    qtbot.waitUntil(box._popup.isVisible)
    box._popup.search.setFocus()

    QTest.keyClick(box._popup.search, Qt.Key.Key_Down)

    assert box._popup.list.hasFocus()
    current = box._popup.list.currentIndex()
    assert current.isValid() and not current.data(Qt.ItemDataRole.UserRole + 1)


def test_a_search_never_survives_the_list_being_reopened(box, qtbot) -> None:
    box._popup.search.setText("plo")
    box.show_popup()
    qtbot.waitUntil(box._popup.isVisible)

    assert not box._popup.search.text()
    assert box._proxy.rowCount() == box._model.rowCount()


def test_a_long_value_is_shortened_not_cut_through_a_glyph(box, qtbot) -> None:
    """A language whose words are longer, or a narrow column, shortens the value (#1088)."""
    from fpdb_3_legacy.filter_multiselect import ARROW_ROOM

    box.setAccessibleName("Games")
    box.set_selection(Selection.subset(["USD:pl:200", "EUR:nl:100"]))
    needed = box.fontMetrics().horizontalAdvance(box.summary_text()) + ARROW_ROOM
    box.show()
    box.resize(needed // 2, 24)
    qtbot.waitUntil(lambda: box.text() != box.summary_text())

    assert box.text().endswith("\u2026")
    assert box.summary_text() == "2 selected"
    assert box.toolTip() == "€0.50/€1\nPLO 200"  # the whole list, however narrow the column
    assert box.accessibleName() == "Games: 2 selected"  # and the whole of it for a screen reader


def test_the_bulk_actions_say_which_list_they_touch(box) -> None:
    buttons = box._popup.buttons

    assert buttons["visible"].toolTip() != buttons["all"].toolTip()
    assert "search" in buttons["visible"].toolTip()
    assert buttons["visible"].accessibleDescription() == buttons["visible"].toolTip()
