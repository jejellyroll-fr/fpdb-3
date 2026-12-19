"""The contextual stat glossary links of the reader, the HUD editor and the reports (#1137).

The resolver itself is Qt-free and tested in ``tests/test_stat_glossary.py``;
these cases hold the Qt half: the reader scrolls to the stat's section when a
link names one, the HUD Preferences catalogue opens the selected stat's page
(or says why it cannot), and a report column whose key the glossary documents
offers "What is this stat?" in its header menu while a column that is not a
stat offers nothing.
"""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QMenu, QMessageBox, QTableView

from fpdb_3_legacy import help_links, help_reader, stat_glossary
from fpdb_3_legacy.table_columns import ColumnLayout

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.fixture(autouse=True)
def _forget_the_shared_reader():
    """The module keeps one reader for the application; no test may inherit it."""
    yield
    help_reader.close_help()


# --------------------------------------------------------------------------- #
# The reader scrolls to the stat's section                                     #
# --------------------------------------------------------------------------- #
def test_the_reader_opens_the_glossary_at_the_stats_section(qtbot) -> None:
    window = help_reader.HelpReader()
    qtbot.addWidget(window)
    anchor = stat_glossary.lookup("vpip").anchor
    assert anchor
    assert window.show_topic(stat_glossary.GLOSSARY_TOPIC, anchor=anchor)
    assert window._current_anchor == anchor  # noqa: SLF001 - the section on screen
    location = window._history[window._history_index]  # noqa: SLF001 - the recorded stop
    assert location.fragment == anchor
    assert location.topic_id == stat_glossary.GLOSSARY_TOPIC


def test_the_shared_reader_entry_point_carries_the_anchor(qtbot) -> None:
    anchor = stat_glossary.lookup("W$wsF").anchor
    assert help_reader.show_help(stat_glossary.GLOSSARY_TOPIC, anchor=anchor)
    reader = help_reader.help_reader()
    assert reader is not None
    assert reader._current_anchor == anchor  # noqa: SLF001 - the section on screen


def test_an_anchor_the_guide_does_not_carry_is_ignored(qtbot) -> None:
    window = help_reader.HelpReader()
    qtbot.addWidget(window)
    assert window.show_topic(stat_glossary.GLOSSARY_TOPIC, anchor="no-such-section")
    assert window._current_path is not None  # noqa: SLF001 - the guide still opened


# --------------------------------------------------------------------------- #
# The HUD Preferences catalogue                                                #
# --------------------------------------------------------------------------- #
def _catalog_widget(qtbot):
    from fpdb_3_legacy.modern_hud_preferences.stat_catalog_widget import StatCatalogWidget

    view = StatCatalogWidget()
    qtbot.addWidget(view)
    return view


def test_the_catalogue_help_button_opens_the_selected_stats_page(qtbot) -> None:
    view = _catalog_widget(qtbot)
    assert view.select_key("classic:vpip")
    resolved = stat_glossary.Lookup(
        kind=stat_glossary.RESOLVED,
        identifier="classic:vpip",
        name="vpip",
        title="Voluntarily Put $ In Pot (VPIP)",
        anchor="a",
    )
    with patch.object(help_links, "open_stat_help", return_value=resolved) as opened:
        view.help_button.click()
    opened.assert_called_once_with("classic:vpip")


def test_the_catalogue_help_button_opens_the_guide_with_no_selection(qtbot) -> None:
    view = _catalog_widget(qtbot)
    with patch.object(help_links, "open_help") as opened:
        view.help_button.click()
    opened.assert_called_once_with(stat_glossary.GLOSSARY_TOPIC)


def test_the_catalogue_says_why_an_ambiguous_stat_opened_nothing(qtbot) -> None:
    view = _catalog_widget(qtbot)
    assert view.select_key("classic:vpip")
    ambiguous = stat_glossary.Lookup(kind=stat_glossary.AMBIGUOUS, identifier="v", candidates=("bbstack", "vpip"))
    shown: list[str] = []
    with (
        patch.object(help_links, "open_stat_help", return_value=ambiguous),
        patch.object(QMessageBox, "information", side_effect=lambda *args: shown.append(str(args[-1]))),
    ):
        view.help_button.click()
    assert shown and "bbstack" in shown[0] and "vpip" in shown[0]


# --------------------------------------------------------------------------- #
# The report column header menu                                                #
# --------------------------------------------------------------------------- #
def _columns(qtbot, headers: list[str]) -> ColumnLayout:
    model = QStandardItemModel(0, len(headers))
    model.setHorizontalHeaderLabels(headers)
    model.appendRow([QStandardItem(h) for h in headers])
    view = QTableView()
    view.setModel(model)
    qtbot.addWidget(view)
    view.show()

    class _Config:
        def get_table_layout(self, name):  # pylint: disable=unused-argument
            return None

        def set_table_layout(self, name, layout):  # pylint: disable=unused-argument
            return None

    return ColumnLayout(view, "test-glossary", _Config())


def test_a_documented_column_offers_what_is_this_stat(qtbot) -> None:
    columns = _columns(qtbot, ["vpip", "Hand #"])
    menu = QMenu()
    columns.add_stat_help_action(menu, "vpip")
    actions = [action.text() for action in menu.actions()]
    assert actions == ["What is this stat?"]
    with patch.object(help_links, "open_stat_help") as opened:
        menu.actions()[0].trigger()
    opened.assert_called_once_with("vpip")


def test_a_column_that_is_not_a_stat_offers_nothing(qtbot) -> None:
    columns = _columns(qtbot, ["Hand #"])
    menu = QMenu()
    columns.add_stat_help_action(menu, "Hand #")
    assert menu.actions() == []


def test_a_shared_abbreviation_offers_no_guessed_page(qtbot) -> None:
    columns = _columns(qtbot, ["v"])
    menu = QMenu()
    columns.add_stat_help_action(menu, "v")
    assert menu.actions() == []


def test_the_reader_visibly_scrolls_to_the_stats_section(qtbot) -> None:
    """The section anchor must move the view, not just the recorded state (#1137).

    A heading the renderer truncates, or a scroll attempted on a hidden widget,
    leaves the scrollbar at the top while every state variable looks right.
    """
    window = help_reader.HelpReader()
    qtbot.addWidget(window)
    window.resize(1100, 750)
    window.show()
    anchor = stat_glossary.lookup("vpip").anchor
    assert anchor
    assert window.show_topic(stat_glossary.GLOSSARY_TOPIC, anchor=anchor)
    qtbot.wait(80)
    assert window.browser.verticalScrollBar().value() > 0
