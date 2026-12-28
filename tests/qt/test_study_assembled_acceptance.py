"""Study Explorer acceptance in a tabbed desktop host (#1731).

Run again after the navigation and header PRs are integrated. The offscreen
matrix measures logical client geometry, not native window-manager scaling.
"""

from __future__ import annotations

import ast
import contextlib
import logging
import time
from importlib import import_module

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMainWindow, QPushButton, QTabWidget

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.GuiStudyDashboard import GuiStudyDashboard
from fpdb_3_legacy.GuiStudyExplorer import STACK_BELOW_WINDOW_WIDTH, SWITCH_BELOW_HEIGHT, GuiStudyExplorer
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.ui_instrumentation import TabOpenProfiler, perf_level
from tests.helpers import analytics_golden as golden
from tests.helpers import mtt_golden as mtt
from tests.helpers import plo_golden as plo
from tests.helpers import plo_river_golden as river
from tests.test_fpdb_lazy_default_paths import _fpdb_method, _load_method

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

SIZES = [(2048, 1152), (1920, 1080), (1440, 900), (1366, 768), (1024, 768), (960, 1040), (768, 900), (705, 920)]


@pytest.fixture(scope="module")
def study_config(tmp_path_factory):
    directory = tmp_path_factory.mktemp("study-assembled")
    config = golden.build_config(directory)
    db = Database(config)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    paths = [
        *golden.golden_files(),
        *mtt.mtt_files(),
        *plo.plo_files(),
        *plo.five_card_files(directory / "five-card"),
        *river.river_files(),
    ]
    for path in paths:
        importer.addImportFile(str(path), "PokerStars")
    importer.runImport()
    yield config
    db.close_worker_pool()
    db.connection.close()


class StudyHost(QMainWindow):
    """Run the actual desktop tab methods with a disposable tab container."""

    def __init__(self, config):
        super().__init__()
        self.config, self.sql = config, None
        self.nb = QTabWidget(self)
        self.setCentralWidget(self.nb)
        self.nb_tab_names = []
        self.threads = []


_namespace = {
    "contextlib": contextlib,
    "time": time,
    "log": logging.getLogger(__name__),
    "perf_level": perf_level,
    "TabOpenProfiler": TabOpenProfiler,
    "import_module": import_module,
    "FpdbError": RuntimeError,
}
for _name in (
    "add_and_display_tab",
    "open_tab",
    "display_tab",
    "tab_study_explorer",
    "_open_study_dashboard",
    "_open_study_differences",
    "_open_longitudinal_study",
):
    _method = _load_method(_name, _namespace)
    _args = _fpdb_method(_name).args
    _method.__kwdefaults__ = {
        arg.arg: ast.literal_eval(value)
        for arg, value in zip(_args.kwonlyargs, _args.kw_defaults, strict=True)
        if value is not None
    }
    setattr(StudyHost, _name, _method)


def _open_host(qtbot, tmp_path, monkeypatch, config, width, height):
    import fpdb_3_legacy.research_study_explorer as explorer_module

    monkeypatch.setattr(explorer_module, "CONFIG_PATH", str(tmp_path))
    host = StudyHost(config)
    qtbot.addWidget(host)
    host.resize(width, height)
    host.show()
    qtbot.wait(30)
    host.tab_study_explorer(None)
    return host


@pytest.mark.parametrize(("width", "height"), SIZES)
def test_study_navigation_in_tabbed_host(qtbot, tmp_path, monkeypatch, study_config, width, height):
    host = _open_host(qtbot, tmp_path, monkeypatch, study_config, width, height)
    assert (host.width(), host.height()) == (width, height)
    explorer = host.nb.currentWidget()
    assert isinstance(explorer, GuiStudyExplorer)
    explorer.game_combo.setCurrentIndex(explorer.game_combo.findData("holdem"))
    explorer.format_combo.setCurrentIndex(explorer.format_combo.findData(False))
    explorer.subject_combo.setCurrentIndex(explorer.subject_combo.findData(False))
    preflop = next(
        button
        for button in explorer.category_box.findChildren(QPushButton)
        if button.text().split("\n")[0] == "Preflop"
    )
    preflop.click()
    assert explorer._category_id is not None
    explorer.search_edit.setText("no such study 73492")
    assert explorer.study_list.count() == 0
    assert not explorer.open_button.isEnabled()
    explorer.search_edit.setText("First in")
    qtbot.waitUntil(lambda: explorer.study_list.count() > 0)
    row = next(
        row for row in range(explorer.study_list.count()) if explorer.study_list.item(row).data(256) == "preflop_rfi"
    )
    explorer.study_list.setCurrentRow(row)
    selected_id = explorer.study_list.currentItem().data(256)
    explorer.pane_switcher.set_active(2)
    qtbot.wait(20)
    for action in (explorer.favorite_button, explorer.open_button):
        assert action.isVisibleTo(host) and not action.visibleRegion().isEmpty(), action.text()
        assert action.accessibleName() or action.text()
    explorer.favorite_button.click()
    assert explorer.model.is_favorite(selected_id)
    explorer.open_button.setFocus()
    qtbot.keyClick(explorer.open_button, Qt.Key.Key_Space)
    dashboard = host.nb.currentWidget()
    assert isinstance(dashboard, GuiStudyDashboard)
    assert dashboard.model.study.id == selected_id
    qtbot.waitUntil(lambda: bool(dashboard._results), timeout=15000)
    source = dashboard.source_hands
    qtbot.waitUntil(lambda: source.page is not None, timeout=15000)
    assert source.table.rowCount() > 0, source.note_label.text()
    hand_id = source.table.item(0, 0).data(256)
    assert isinstance(hand_id, int) and hand_id > 0
    with qtbot.waitSignal(source.hand_activated, timeout=1000) as signal:
        source.table.itemDoubleClicked.emit(source.table.item(0, 0))
    assert signal.args == [hand_id]
    assert len(dashboard._replayers) == 1, source.note_label.text()
    dashboard._replayers[0].close()
    host.nb.setCurrentWidget(explorer)
    host.resize(max(600, width - 1), max(600, height - 1))
    qtbot.wait(20)
    host.resize(width, height)
    qtbot.wait(20)
    assert explorer.search_edit.text() == "First in"
    assert explorer.study_list.currentItem().data(256) == selected_id
    dashboard.shutdown_workers()


def test_study_layout_breakpoints_preserve_selection(qtbot, tmp_path, monkeypatch, study_config):
    host = _open_host(qtbot, tmp_path, monkeypatch, study_config, 1600, 1300)
    explorer = host.nb.currentWidget()
    explorer.search_edit.setText("First in")
    qtbot.waitUntil(lambda: explorer.study_list.count() > 0)
    selected_id = explorer.study_list.currentItem().data(256)
    for axis, boundary in (("width", STACK_BELOW_WINDOW_WIDTH), ("height", SWITCH_BELOW_HEIGHT)):
        for offset in (-1, 0, 1, -1):
            target = boundary + offset
            width = host.width() + target - explorer.width() if axis == "width" else 1600
            height = host.height() + target - explorer.height() if axis == "height" else 1300
            host.resize(width, height)
            qtbot.wait(30)
            assert (explorer.width() if axis == "width" else explorer.height()) == target
            assert explorer.pane_switcher.is_switching() == (
                explorer.width() < STACK_BELOW_WINDOW_WIDTH or explorer.height() < SWITCH_BELOW_HEIGHT
            )
            assert explorer.study_list.currentItem().data(256) == selected_id
            assert explorer.search_edit.text() == "First in"


@pytest.mark.parametrize(
    ("game", "tournament", "study_id", "panels"),
    [
        ("holdem", True, "mtt_shove_spots", None),
        ("omahahi", False, "plo_srp_pfr_ip_flop", None),
        ("5_omahahi", False, "plo_srp_pfr_ip_flop", None),
        ("omahahi", False, "plo_river_srp_bb_facing_barrel", 15),
    ],
)
def test_study_variants_in_tabbed_host(qtbot, tmp_path, monkeypatch, study_config, game, tournament, study_id, panels):
    host = _open_host(qtbot, tmp_path, monkeypatch, study_config, 1024, 768)
    explorer = host.nb.currentWidget()
    explorer.game_combo.setCurrentIndex(explorer.game_combo.findData(game))
    explorer.format_combo.setCurrentIndex(explorer.format_combo.findData(tournament))
    rows = [row for row in range(explorer.study_list.count()) if explorer.study_list.item(row).data(256) == study_id]
    assert len(rows) == 1
    explorer.study_list.setCurrentRow(rows[0])
    explorer.pane_switcher.set_active(2)
    explorer.open_button.click()
    dashboard = host.nb.currentWidget()
    assert isinstance(dashboard, GuiStudyDashboard)
    assert dashboard.model.study.id == study_id
    assert dashboard.model.base_filters["game"] == game
    assert dashboard.model.base_filters["tournament"] is tournament
    if panels:
        assert dashboard.panel_list.count() == panels
    qtbot.waitUntil(lambda: bool(dashboard._results), timeout=15000)
    host.nb.setCurrentWidget(explorer)
    assert explorer.study_list.currentItem().data(256) == study_id
    dashboard.close()
