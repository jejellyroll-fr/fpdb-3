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
