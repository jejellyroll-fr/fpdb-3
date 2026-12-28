"""Study dashboard headers retain room for the active theme's labels."""

import pytest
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
        header = table.horizontalHeader()
        for column in range(table.columnCount()):
            assert header.sectionSize(column) >= header.sectionSizeHint(column), (
                table.horizontalHeaderItem(column).text(),
                header.sectionSize(column),
                header.sectionSizeHint(column),
            )
