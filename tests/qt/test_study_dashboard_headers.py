"""Study dashboard headers retain room for the active theme's labels."""

import pytest
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QApplication, QTableWidget

from fpdb_3_legacy.GuiStudyDashboard import GuiStudyDashboard
from tests.helpers.qt_application_state import application_state, switch_theme_like_the_app

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.mark.parametrize("theme", ["light_blue.xml", "dark_teal.xml"])
def test_study_dashboard_headers_have_room_for_their_labels(qtbot, theme):
    with application_state():
        switch_theme_like_the_app(theme)
        table = QTableWidget()
        qtbot.addWidget(table)
        GuiStudyDashboard._populate_result_table(
            table,
            [{"side": "Hero", "opportunities": 36, "actions": 20, "frequency_bp": 5555, "value": 0.2, "unit": "bp"}],
            display_columns=("side", "opportunities", "actions", "frequency_bp", "value", "unit"),
        )
        table.show()
        QApplication.processEvents()
        _assert_header_labels_fit(table)


def _assert_header_labels_fit(table):
    header = table.horizontalHeader()
    font = header.font()
    font.setBold(True)
    metrics = QFontMetrics(font)
    for column in range(table.columnCount()):
        label = table.horizontalHeaderItem(column).text()
        assert header.sectionSize(column) >= metrics.horizontalAdvance(label.upper()) + 40
        assert header.sectionSize(column) >= header.sectionSizeHint(column)


@pytest.mark.parametrize("start,other", [("light_blue.xml", "dark_teal.xml"), ("dark_teal.xml", "light_blue.xml")])
def test_header_labels_fit_after_live_theme_and_font_change(qtbot, start, other):
    with application_state():
        switch_theme_like_the_app(start)
        table = QTableWidget()
        qtbot.addWidget(table)
        GuiStudyDashboard._populate_result_table(
            table, [{"opportunities": 36, "actions": 20}], display_columns=("opportunities", "actions"),
        )
        table.show()
        QApplication.processEvents()
        _assert_header_labels_fit(table)
        switch_theme_like_the_app(other)
        header = table.horizontalHeader()
        font = header.font()
        font.setPointSize(24)
        header.setFont(font)
        QApplication.processEvents()
        QApplication.processEvents()
        _assert_header_labels_fit(table)
