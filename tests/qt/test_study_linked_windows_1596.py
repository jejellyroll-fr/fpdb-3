"""Exercise linked Study windows with synthetic NLHE and PLO4 populations."""

import os
import time
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy.GuiStudyDashboard import GuiStudyDashboard
from fpdb_3_legacy.mixed_game_studies import study_explorer_registry
from fpdb_3_legacy.research_study_dashboard import COMPARISON_HERO_VS_FIELD, StudyDashboardModel
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel
from tests.helpers.qt_application_state import application_state, switch_theme_like_the_app
from tests.test_linked_study_populations_1596 import seed_study

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def capture(window, game, theme, stage):
    if output := os.environ.get("FPDB_STUDY_CAPTURE_DIR"):
        assert window.grab().save(str(Path(output) / f"study-{game}-{theme}-{stage}.png"))


def assert_panel_fits(window):
    status, table = window._pages[window.model.state.active_panel]
    viewport = window.panel_stack.parentWidget()
    assert window.panel_stack.width() <= viewport.width()
    assert status.width() <= viewport.width()
    assert status.height() >= status.heightForWidth(status.width())
    assert table.horizontalScrollBar().maximum() > 0


@pytest.mark.parametrize("theme", ["dark_teal.xml", "light_blue.xml"])
@pytest.mark.parametrize("game,study_id", [("holdem", "preflop_rfi"), ("omahahi", "plo_preflop_rfi")])
def test_linked_windows_half_screen(qtbot, tmp_path, importer, fresh_db, theme, game, study_id):
    seed_study(importer, tmp_path, game)
    windows = []
    with application_state():
        switch_theme_like_the_app(theme)
        try:
            for size in ((640, 700), (1050, 750)):
                explorer = StudyExplorerModel(study_explorer_registry(), state_path=tmp_path / "history.json")
                model = StudyDashboardModel(explorer.open_study(study_id, remember=False))
                model.set_comparison(COMPARISON_HERO_VS_FIELD)
                window = GuiStudyDashboard(db=fresh_db, model=model)
                qtbot.addWidget(window)
                windows.append(window)
                window.resize(*size)
                window.show()
                fingerprint = model.fingerprint("overview")
                qtbot.waitUntil(lambda w=window, f=fingerprint: f in w._results, timeout=15000)
            compact, wide = windows
            assert compact.width() <= 680
            qtbot.wait(150)
            assert_panel_fits(compact)
            capture(compact, game, theme, "compact-before")
            capture(wide, game, theme, "wide-before")
            print(f"Study {game} {theme} window sizes: {compact.size().toTuple()}, {wide.size().toTuple()}")
            original = wide.model.fingerprint("overview")
            started = time.perf_counter()
            compact.add_cross_filter("sizing_bucket", "125-150", "Sizing")
            filtered = compact.model.fingerprint("overview")
            qtbot.waitUntil(lambda: filtered in compact._results, timeout=15000)
            elapsed_ms = (time.perf_counter() - started) * 1000
            qtbot.wait(150)
            assert_panel_fits(compact)
            capture(compact, game, theme, "compact-filtered")
            assert wide.model.fingerprint("overview") == original
            assert compact.model.panel_query("hands").filters["sizing_bucket"] == "125-150"
            compact.panel_list.setFocus()
            qtbot.keyClick(compact.panel_list, Qt.Key.Key_Down)
            assert compact.model.state.active_panel == compact.model.panel_ids()[1]
            compact.remove_cross_filter("sizing_bucket")
            assert "sizing_bucket" not in compact.model.panel_query("hands").filters
            compact.panel_list.setCurrentRow(0)
            restored = compact.model.fingerprint("overview")
            qtbot.waitUntil(lambda: restored in compact._results, timeout=15000)
            qtbot.wait(150)
            assert_panel_fits(compact)
            capture(compact, game, theme, "compact-restored")
            print(f"Study {game} {theme} filtered redraw: {elapsed_ms:.1f} ms")
        finally:
            for window in windows:
                window.shutdown_workers()
                window.close()
