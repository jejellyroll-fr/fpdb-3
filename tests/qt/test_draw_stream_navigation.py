"""The Draw browser pages the same immutable snapshot used for its rates."""

import pytest

from fpdb_3_legacy.GuiResearchBrowser import GuiResearchBrowser, _DrawDecisionLedgerDialog
from fpdb_3_legacy.research_draw_stream import DrawResearchHandle
from tests.test_draw_stream_1607 import draw_store  # noqa: F401 - shared fixture

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_paged_draw_browser(qtbot, monkeypatch, request):
    _draw_store = request.getfixturevalue("draw_store")
    browser = GuiResearchBrowser(None, None, None, db=_draw_store)
    qtbot.addWidget(browser)
    handle = DrawResearchHandle(_draw_store, {}, batch_size=2)
    browser._draw_handle = handle
    snapshot = handle.snapshot
    original_page = snapshot.page

    def small_page(kind, size=127, cursor=None, **kwargs):
        return original_page(kind, 2, cursor, **kwargs)

    monkeypatch.setattr(snapshot, "page", small_page)
    browser._render_draw_advantage(snapshot.summary)
    assert browser.draw_matrix_table.rowCount() == 2
    assert browser.draw_pair_next.isEnabled()
    browser.draw_pair_next.click()
    assert browser.draw_pair_first.isEnabled()
    browser.draw_pair_first.click()
    assert not browser.draw_pair_first.isEnabled()
    rate = next(rate for rate in snapshot.summary.rates if rate.denominator > 0)
    browser._open_draw_decision_detail(rate)
    dialog = browser.findChild(_DrawDecisionLedgerDialog)
    assert dialog is not None and dialog.table.rowCount() > 0
    if dialog.next_page.isEnabled():
        dialog.next_page.click()
        assert dialog.first_page.isEnabled()
    handle.close()
    dialog.first_page.click()
    assert not dialog.first_page.isEnabled()
    dialog.close()
    browser.shutdown_workers()
