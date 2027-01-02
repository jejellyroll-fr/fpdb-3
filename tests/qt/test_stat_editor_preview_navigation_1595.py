"""Exercise translated compact preview navigation with synthetic decisions."""

import builtins
import gettext
import os
from io import BytesIO
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy.i18n_compile import generate_mo, parse_po
from fpdb_3_legacy.stat_editor_dialog import StatEditorDialog
from tests.helpers.qt_application_state import application_state, switch_theme_like_the_app

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.mark.parametrize("theme", ["dark_teal.xml", "light_blue.xml"])
def test_compact_preview_pages_and_keyboard(qtbot, tmp_path, monkeypatch, theme):
    root = Path(__file__).resolve().parents[2]
    catalog = gettext.GNUTranslations(BytesIO(generate_mo(parse_po(root / "locale/fpdb-fr_FR.po"))))
    monkeypatch.setattr(builtins, "_", catalog.gettext, raising=False)
    with application_state():
        switch_theme_like_the_app(theme)
        dialog = StatEditorDialog(db=object(), packs_dir=tmp_path)
        qtbot.addWidget(dialog)
        dialog.resize(540, 440)
        dialog.show()
        dialog.section_selector.setCurrentIndex(dialog.tabs.count() - 1)
        dialog._preview_revision = dialog._revision
        states = ["numerator"] * 31 + ["eligible"] * 219 + ["excluded"] * 17 + ["unknown", "unsupported"]
        reasons = {
            "numerator": "legal_four_bet_opportunity", "eligible": "legal_four_bet_opportunity",
            "excluded": "no_responsive_opponent", "unknown": "unknown_raise_rights",
            "unsupported": "unsupported_betting_structure",
        }
        result = {
            "candidates": 269, "eligible": 250, "numerator": 31, "excluded": 17,
            "unknown": 1, "unsupported": 1, "hands": 135, "rate": 0.124,
            "decisions": [((i // 2, "Aster", i), state, reasons[state]) for i, state in enumerate(states)],
        }
        dialog.preview_finished(result)
        qtbot.wait(150)
        assert dialog.width() <= 560
        assert "12.4%" in dialog.status.text()
        assert dialog.results.rowCount() == 100
        assert dialog.results.item(0, 3).text() == catalog.gettext("Numerator")
        assert dialog.results.item(0, 4).text() == catalog.gettext("Legal 4-bet opportunity")
        assert not dialog.results.isColumnHidden(4)
        header = dialog.results.horizontalHeader()
        for column in range(5):
            title = dialog.results.horizontalHeaderItem(column).text()
            assert dialog.results.columnWidth(column) >= header.fontMetrics().horizontalAdvance(title) + 20
        assert dialog.results.item(0, 4).toolTip() == dialog.results.item(0, 4).text()
        assert not dialog.previous_page.isEnabled() and dialog.next_page.isEnabled()
        # Paging remains in the dialog even when the preview content scrolls.
        for button in (dialog.previous_page, dialog.next_page):
            assert button.isVisible()
            assert button.visibleRegion().boundingRect() == button.rect()
            assert dialog.rect().contains(button.rect().translated(button.mapTo(dialog, button.rect().topLeft())))
        if output := os.environ.get("FPDB_STAT_EDITOR_CAPTURE_DIR"):
            assert dialog.grab().save(str(Path(output) / f"preview-{theme}.png"))
        dialog.next_page.setFocus()
        qtbot.keyClick(dialog.next_page, Qt.Key.Key_Space)
        assert dialog.page_index == 1 and dialog.results.rowCount() == 100
        qtbot.keyClick(dialog.next_page, Qt.Key.Key_Space)
        assert dialog.page_index == 2 and dialog.results.rowCount() == 69
        assert dialog.results.item(68, 3).text() == catalog.gettext("Unsupported")
        assert not dialog.next_page.isEnabled()
        dialog.previous_page.setFocus()
        qtbot.keyClick(dialog.previous_page, Qt.Key.Key_Space)
        assert dialog.page_index == 1
        dialog.minimum.setValue(dialog.minimum.value() + 1)
        assert dialog.results.rowCount() == 0 and not dialog.previous_page.isEnabled()
        dialog.close()
