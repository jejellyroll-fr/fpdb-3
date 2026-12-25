"""The Research results header remains inside its pane at desktop widths."""

import pytest
from PySide6.QtCore import QPoint, QRect

from tests.helpers.qt_application_state import application_state, switch_theme_like_the_app

pytestmark = pytest.mark.qt


@pytest.mark.parametrize("theme", ["dark_teal.xml", "light_blue.xml"])
def test_results_header_is_visible_in_split_pane(qtbot, fresh_db, theme):
    from fpdb_3_legacy.GuiResearchBrowser import GuiResearchBrowser

    with application_state():
        switch_theme_like_the_app(theme)
        browser = GuiResearchBrowser(None, None, None, db=fresh_db)
        qtbot.addWidget(browser)
        browser.resize(1400, 820)
        browser.show()
        browser.sample_label.setText("1695 decisions")
        browser.elapsed_label.setText("26 ms")
        browser.view_note.setText(
            "8 groups — One row per street. A row with a small denominator is a hint, "
            "not a reading: the sample column is there for exactly that."
        )
        browser.view_note.show()
        qtbot.wait(50)
        viewport = browser.results_pane.viewport()
        label = browser.elapsed_label
        bounds = QRect(label.mapTo(viewport, QPoint(0, 0)), label.size())
        assert viewport.rect().contains(bounds)
