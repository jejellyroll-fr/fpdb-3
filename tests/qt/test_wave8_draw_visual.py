"""Exercise the Draw Research view and replay after changing a filter."""

from __future__ import annotations

import os
import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy import i18n_compile

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

ROOT = Path(__file__).resolve().parents[2]


def _import_synthetic_draw(tmp_path, importer):
    source = ROOT / "regression-test-files/cash/Stars/Draw/3-Draw-Limit-USD-0.10-0.20-200911.txt"
    text = source.read_text(encoding="utf-8")
    names = sorted(set(re.findall(r"(?m)^Seat \d+: (.*?) \(", text)), key=len, reverse=True)
    for index, name in enumerate(names, 1):
        text = re.sub(rf"(?<![\w]){re.escape(name)}(?![\w])", f"TestPlayer{index}", text)
    text = re.sub(r"(?m)^Table '[^']+'", "Table 'Synthetic W8'", text)
    ids = iter(range(990000000001, 990000000100))
    text = re.sub(r"(PokerStars Game #)\d+", lambda match: f"{match[1]}{next(ids)}", text)
    fixture = tmp_path / "synthetic-draw.txt"
    fixture.write_text(text, encoding="utf-8")
    importer.addImportFile(str(fixture), "PokerStars")
    importer.runImport()


def _open_sorted_replay(browser, fresh_db, qtbot):
    from fpdb_3_legacy.GuiResearchBrowser import _DRAW_SOURCE_ROLE

    table = browser.draw_matrix_table
    assert table.rowCount() > 0
    browser.draw_result_tabs.setCurrentIndex(1)
    browser.draw_matrix_detail_tabs.setCurrentIndex(0)
    browser.conf = fresh_db.config
    browser.sql = fresh_db.sql
    browser.main_window = MagicMock()
    table.setSortingEnabled(True)
    table.sortItems(6, Qt.SortOrder.DescendingOrder)
    cell = table.item(0, 6)
    table.scrollToItem(cell)
    qtbot.wait(100)
    expected_id = cell.data(_DRAW_SOURCE_ROLE)["database_hand_id"]
    assert table.isVisible()
    assert table.viewport().rect().contains(table.visualItemRect(cell).center())
    qtbot.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=table.visualItemRect(cell).center())
    qtbot.mouseDClick(table.viewport(), Qt.MouseButton.LeftButton, pos=table.visualItemRect(cell).center())
    qtbot.waitUntil(lambda: hasattr(browser, "replayers"), timeout=3000)
    replay = browser.replayers[-1]
    assert replay.shared_hand is not None
    assert replay.shared_hand_id == expected_id
    replay.close()


def _capture_views(browser, output, language, qtbot):
    from fpdb_3_legacy.GuiResearchBrowser import _DrawDecisionLedgerDialog

    output.mkdir(parents=True, exist_ok=True)
    qtbot.wait(100)
    size = f"{browser.width()}x{browser.height()}"
    assert browser.grab().save(str(output / f"rates-{language}-{size}.png"))
    report = browser._last_result
    rate = next(rate for rate in report.rates if rate.denominator > 0)
    rows = [
        row for row in report.decision_ledger
        if row.get("variant") == rate.variant and row.get("rule_version") == rate.rule_version
        and row.get("draw_number") == rate.draw_number and row.get("metric") == rate.metric
    ]
    dialog = _DrawDecisionLedgerDialog(browser, rate, rows[:8])
    dialog.show()
    qtbot.wait(100)
    assert dialog.grab().save(str(output / f"ledger-{language}.png"))
    dialog.close()
    browser.draw_result_tabs.setCurrentIndex(1)
    qtbot.wait(100)
    assert browser.grab().save(str(output / f"matrix-{language}-{size}.png"))
    browser.draw_matrix_detail_tabs.setCurrentIndex(1)
    qtbot.wait(100)
    assert browser.grab().save(str(output / f"summary-{language}-{size}.png"))
    browser.draw_result_tabs.setCurrentIndex(0)


@pytest.mark.parametrize("language", ["en", "fr_FR"])
@pytest.mark.parametrize("draw_theme", ["dark_teal.xml", "light_blue.xml"])
@pytest.mark.parametrize("draw_width", [640, 1280])
def test_draw_filter_and_replay_at_small_window(
    qtbot, monkeypatch, tmp_path, fresh_db, importer, language, draw_theme, draw_width
):
    from tests.helpers.qt_application_state import application_state, switch_theme_like_the_app

    with application_state():
        switch_theme_like_the_app(draw_theme)
        _exercise_draw_view(qtbot, monkeypatch, tmp_path, fresh_db, importer, language, draw_theme, draw_width)


def _check_round_filter(browser, game, run_query):
    game.set_value("27_3draw")
    browser._append_filter_row(browser._spec("draw_number"))
    round_filter = browser._filter_rows[-1]
    round_filter.set_value([2, 2])
    run_query()
    assert browser._last_result.decision_ledger
    assert {row["draw_number"] for row in browser._last_result.decision_ledger} == {2}
    assert {row["variant"] for row in browser._last_result.decision_ledger} == {"27_3draw"}
    browser._remove_filter_row(round_filter)


def _check_resize(browser, qtbot):
    browser.resize(1600, 720)
    qtbot.waitUntil(lambda: not browser.pane_switcher.is_switching(), timeout=3000)
    browser.resize(640, 720)
    qtbot.waitUntil(lambda: browser.pane_switcher.is_switching(), timeout=3000)
    assert browser.width() == 640


def _exercise_draw_view(qtbot, monkeypatch, tmp_path, fresh_db, importer, language, draw_theme, draw_width):
    from fpdb_3_legacy.GuiResearchBrowser import GuiResearchBrowser

    if language == "fr_FR":
        messages = i18n_compile.parse_po(ROOT / "locale" / "fpdb-fr_FR.po")
        monkeypatch.setattr("builtins._", lambda text: messages.get(text, text), raising=False)
    else:
        monkeypatch.setattr("builtins._", lambda text: text, raising=False)

    # Import a copy with invented player and hand identities into a temporary DB.
    _import_synthetic_draw(tmp_path, importer)

    browser = GuiResearchBrowser(None, None, None, db=fresh_db)
    qtbot.addWidget(browser)
    browser.resize(draw_width, 720)
    browser.show()
    assert browser.width() == draw_width
    browser.pane_switcher.set_active(1)
    browser.set_metric("draw_advantage")
    browser.group_edit.clear()

    def run_query():
        browser.run_query()
        qtbot.waitUntil(lambda: browser._worker is None, timeout=15000)

    run_query()
    assert browser.draw_matrix_table.rowCount() > 0
    table = browser.draw_matrix_table
    header = table.horizontalHeader()
    for column in range(table.columnCount()):
        assert table.columnWidth(column) >= header.sectionSizeHint(column)
    for column in (1, 4, 6, 7, 8):
        assert table.columnWidth(column) >= table.sizeHintForColumn(column)
    for row in range(table.rowCount()):
        item = table.item(row, 6)
        assert table.columnWidth(6) >= table.fontMetrics().horizontalAdvance(item.text()) + 8
        assert table.item(row, 1).toolTip() == table.item(row, 1).text()
    summary = browser.draw_matrix_summary
    for column in range(5):
        assert summary.columnWidth(column) >= summary.horizontalHeader().sectionSizeHint(column)
        assert summary.columnWidth(column) >= summary.sizeHintForColumn(column)
    expected_header = "ID de main" if language == "fr_FR" else "Hand ID"
    assert browser.draw_matrix_table.horizontalHeaderItem(6).text() == expected_header
    capture = os.environ.get("FPDB_WAVE8_CAPTURE_DIR")
    if capture:
        output = Path(capture) / draw_theme.removesuffix(".xml")
        _capture_views(browser, output, language, qtbot)

    game = next(row for row in browser._filter_rows if row.spec.name == "game")
    _check_round_filter(browser, game, run_query)
    game.value_edit.setText("no such game")
    run_query()
    assert browser.draw_matrix_table.rowCount() == 0
    assert browser.result_table.rowCount() == 0
    if capture:
            assert browser.grab().save(str(output / f"empty-{language}-{browser.width()}x{browser.height()}.png"))

    game.value_edit.clear()
    run_query()
    _open_sorted_replay(browser, fresh_db, qtbot)
    _check_resize(browser, qtbot)


def test_matrix_hand_column_fits_long_site_numbers(qtbot, fresh_db):
    from types import SimpleNamespace

    from fpdb_3_legacy.GuiResearchBrowser import GuiResearchBrowser

    browser = GuiResearchBrowser(None, None, None, db=fresh_db)
    qtbot.addWidget(browser)
    hand_number = "9876543210123456789"
    browser._render_draw_matrix(SimpleNamespace(draw_matrix=({
        "pairwise_cells": ({"hand_id": hand_number, "database_hand_id": 81},),
    },)))
    table = browser.draw_matrix_table
    assert table.item(0, 6).text() == hand_number
    assert table.columnWidth(6) >= table.sizeHintForColumn(6)
