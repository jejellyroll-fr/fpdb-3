"""Study Explorer acceptance in a tabbed desktop host (#1731).

Run again after the navigation and header PRs are integrated. The offscreen
matrix measures logical client geometry, not native window-manager scaling.
"""

from __future__ import annotations

import ast
import contextlib
import gettext
import io
import json
import logging
import os
import platform
import time
from importlib import import_module
from pathlib import Path

import pytest
from PySide6.QtCore import QLocale, Qt, qVersion
from PySide6.QtWidgets import QApplication, QMainWindow, QStyle, QStyleOptionButton, QTabWidget

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.GuiStudyDashboard import GuiStudyDashboard
from fpdb_3_legacy.GuiStudyExplorer import GuiStudyExplorer
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.ui_instrumentation import TabOpenProfiler, perf_level
from tests.helpers import analytics_golden as golden
from tests.helpers import mtt_golden as mtt
from tests.helpers import plo_golden as plo
from tests.helpers import plo_river_golden as river
from tests.test_fpdb_lazy_default_paths import _fpdb_method, _load_method

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

SIZES = [(2048, 1152), (1920, 1080), (1440, 900), (1366, 768), (1024, 768), (960, 1040), (768, 900), (705, 920)]


@pytest.fixture(autouse=True)
def require_requested_platform(qapp):
    if expected := os.environ.get("FPDB_STUDY_QA_EXPECT_PLATFORM"):
        assert qapp.platformName() == expected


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
    golden.queue_files(importer, paths)
    importer.runImport()
    config._study_test_database = db
    yield config
    db.close_worker_pool()
    db.connection.close()


class StudyHost(QMainWindow):
    """Run the actual desktop tab methods with a disposable tab container."""

    def __init__(self, config):
        super().__init__()
        self.config, self.sql = config, None
        self.db = config._study_test_database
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


def _require_client_size(host, width, height):
    if QApplication.platformName() != "offscreen" and (host.width(), host.height()) != (width, height):
        pytest.skip(f"Window manager allocated {host.width()}x{host.height()} for {width}x{height}")
    assert (host.width(), host.height()) == (width, height)


def _assert_primary_action(explorer, host):
    button = explorer.open_button
    assert button.isVisibleTo(host) and not button.visibleRegion().isEmpty(), "primary action is hidden"
    option = QStyleOptionButton()
    button.initStyleOption(option)
    contents = button.style().subElementRect(QStyle.SubElement.SE_PushButtonContents, option, button)
    text_size = button.fontMetrics().size(Qt.TextFlag.TextShowMnemonic, button.text())
    text_rect = QStyle.alignedRect(button.layoutDirection(), Qt.AlignmentFlag.AlignCenter, text_size, contents)
    assert contents.contains(text_rect) and button.visibleRegion().contains(text_rect), "primary action text is clipped"
    assert button.accessibleName() or button.text(), "primary action has no accessible label"


def _assert_selected_study(explorer, study_id):
    item = explorer.study_list.currentItem()
    assert item is not None and item.isSelected() and item.data(256) == study_id, "study selection was lost"
    assert explorer._selected is not None and explorer._selected.id == study_id, "study selection was lost"


def _preserve_application_theme(_app):
    from tests.helpers.qt_application_state import application_state

    return application_state()


def _open_selected_study(explorer, host, study_id):
    _assert_primary_action(explorer, host)
    _assert_selected_study(explorer, study_id)
    explorer.open_button.click()


def _assert_theme_sheet(app, expected):
    assert app.styleSheet() == expected, "application theme is stale"


def _view_background(view):
    image = view.viewport().grab().toImage()
    return image.pixelColor(image.width() - 3, image.height() - 3)


def _assert_view_background(view, expected):
    assert _view_background(view) == expected, "study view theme is stale"


@pytest.mark.parametrize(("width", "height"), SIZES)
def test_study_navigation_in_tabbed_host(qtbot, tmp_path, monkeypatch, study_config, width, height):
    host = _open_host(qtbot, tmp_path, monkeypatch, study_config, width, height)
    _require_client_size(host, width, height)
    explorer = host.nb.currentWidget()
    assert isinstance(explorer, GuiStudyExplorer)
    explorer.game_combo.setCurrentIndex(explorer.game_combo.findData("holdem"))
    explorer.format_combo.setCurrentIndex(explorer.format_combo.findData(False))
    explorer.subject_combo.setCurrentIndex(explorer.subject_combo.findData(False))
    explorer.apply_filters_button.click()
    index = next(
        (
            i
            for i in range(explorer.navigation_combo.count())
            if explorer.navigation_combo.itemData(i) == ("category", "preflop")
        ),
        -1,
    )
    assert index >= 0
    explorer.navigation_combo.setCurrentIndex(index)
    assert explorer._category_id == "preflop"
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
    explorer.pane_switcher.set_active(1)
    qtbot.wait(20)
    _assert_primary_action(explorer, host)
    qtbot.keyClick(explorer.study_list, Qt.Key.Key_Space)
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
    _assert_selected_study(explorer, selected_id)
    dashboard.shutdown_workers()


def test_study_layout_breakpoints_preserve_selection(qtbot, tmp_path, monkeypatch, study_config):
    host = _open_host(qtbot, tmp_path, monkeypatch, study_config, 1600, 1300)
    explorer = host.nb.currentWidget()
    explorer.search_edit.setText("First in")
    qtbot.waitUntil(lambda: explorer.study_list.count() > 0)
    selected_id = explorer.study_list.currentItem().data(256)
    unit = max(1.0, explorer.fontMetrics().height() / 16)
    width_boundary, height_boundary = int(900 * unit), int(540 * unit)
    for axis, boundary in (("width", width_boundary), ("height", height_boundary)):
        for offset in (-1, 0, 1, -1):
            target = boundary + offset
            width = host.width() + target - explorer.width() if axis == "width" else 1600
            height = host.height() + target - explorer.height() if axis == "height" else 1300
            host.resize(width, height)
            qtbot.wait(30)
            measured = explorer.width() if axis == "width" else explorer.height()
            if QApplication.platformName() != "offscreen" and measured != target:
                pytest.skip(f"Window manager allocated {axis} {measured} for breakpoint {target}")
            assert measured == target
            assert explorer.pane_switcher.is_switching() == (
                explorer.width() < width_boundary or explorer.height() < height_boundary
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
    _require_client_size(host, 1024, 768)
    explorer = host.nb.currentWidget()
    explorer.game_combo.setCurrentIndex(explorer.game_combo.findData(game))
    explorer.format_combo.setCurrentIndex(explorer.format_combo.findData(tournament))
    rows = [row for row in range(explorer.study_list.count()) if explorer.study_list.item(row).data(256) == study_id]
    assert len(rows) == 1
    explorer.study_list.setCurrentRow(rows[0])
    explorer.pane_switcher.set_active(1)
    qtbot.wait(30)
    _open_selected_study(explorer, host, study_id)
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


@pytest.mark.parametrize("theme", ["light_blue.xml", "dark_teal.xml"])
@pytest.mark.parametrize("language", ["en", "fr_FR"])
@pytest.mark.parametrize(("width", "height"), SIZES)
def test_study_theme_and_language_in_host(qtbot, tmp_path, monkeypatch, study_config, theme, language, width, height, request):
    """Exercise real theme and catalogue changes and record actual geometry when requested."""
    import builtins

    from fpdb_3_legacy.i18n_compile import generate_mo, parse_po
    from fpdb_3_legacy.ThemeManager import ThemeManager

    previous_locale = QLocale()
    QLocale.setDefault(QLocale(language))
    request.addfinalizer(lambda: QLocale.setDefault(previous_locale))
    app = QApplication.instance()
    translator = None
    if language != "en":
        catalogue = Path("locale") / f"fpdb-{language}.po"
        translator = gettext.GNUTranslations(io.BytesIO(generate_mo(parse_po(catalogue))))
    monkeypatch.setattr(builtins, "_", translator.gettext if translator else lambda text: text, raising=False)
    with _preserve_application_theme(app):
        assert ThemeManager()._apply_theme_to_application(theme)
        host = _open_host(qtbot, tmp_path, monkeypatch, study_config, width, height)
        explorer = host.nb.currentWidget()
        explorer.search_edit.setText("First in")
        qtbot.waitUntil(lambda: explorer.study_list.count() > 0)
        explorer.pane_switcher.set_active(1)
        qtbot.wait(50)
        if output := os.environ.get("FPDB_STUDY_QA_CAPTURE"):
            directory = Path(output)
            directory.mkdir(parents=True, exist_ok=True)
            name = f"{QApplication.platformName()}-{theme[:-4]}-{language}-{width}x{height}-{app.devicePixelRatio():g}"
            screen = host.screen()
            manifest = {
                "qt_scale_factor": os.environ.get("QT_SCALE_FACTOR", "1"),
                "revision": os.environ.get("FPDB_STUDY_QA_REVISION", "unrecorded"),
                "os": platform.platform(),
                "qt": qVersion(),
                "platform": app.platformName(),
                "theme": theme,
                "language": language,
                "qt_locale": QLocale().name(),
                "font": app.font().toString(),
                "dpr": host.devicePixelRatioF(),
                "requested": [width, height],
                "client": [host.width(), host.height()],
                "screen_available": [screen.availableGeometry().width(), screen.availableGeometry().height()],
            }
            if os.environ.get("FPDB_STUDY_QA_SCREENSHOTS") == "1" and (width, height) in ((1024, 768), (1920, 1080)):
                assert host.grab().save(str(directory / f"{name}.png"))
            (directory / f"{name}.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        _require_client_size(host, width, height)
        _assert_primary_action(explorer, host)


def test_study_acceptance_detects_clipping_and_lost_selection(qtbot, tmp_path, monkeypatch, study_config):
    host = _open_host(qtbot, tmp_path, monkeypatch, study_config, 1024, 768)
    _require_client_size(host, 1024, 768)
    explorer = host.nb.currentWidget()
    explorer.search_edit.setText("First in")
    qtbot.waitUntil(lambda: explorer.study_list.count() > 0)
    selected_id = explorer.study_list.currentItem().data(256)
    explorer.pane_switcher.set_active(1)
    qtbot.wait(30)
    _assert_primary_action(explorer, host)
    _assert_selected_study(explorer, selected_id)

    original_width = explorer.open_button.width()
    explorer.open_button.setFixedWidth(8)
    qtbot.wait(30)
    with pytest.raises(AssertionError, match="clipped"):
        _open_selected_study(explorer, host, selected_id)
    explorer.study_list.clearSelection()
    explorer.open_button.setFixedWidth(original_width)
    qtbot.wait(30)
    with pytest.raises(AssertionError, match="selection was lost"):
        _open_selected_study(explorer, host, selected_id)


def _tab_reaches(qtbot, start, target):
    start.setFocus(Qt.FocusReason.TabFocusReason)
    for _ in range(80):
        current = QApplication.focusWidget()
        if current is target:
            return True
        if current is None:
            return False
        qtbot.keyClick(current, Qt.Key.Key_Tab)
    return False


def test_study_keyboard_reaches_primary_action_in_host(qtbot, tmp_path, monkeypatch, study_config):
    host = _open_host(qtbot, tmp_path, monkeypatch, study_config, 1024, 768)
    _require_client_size(host, 1024, 768)
    explorer = host.nb.currentWidget()
    explorer.search_edit.setText("First in")
    qtbot.waitUntil(lambda: explorer.study_list.count() > 0)
    selected_id = explorer.study_list.currentItem().data(256)
    host.activateWindow()
    qtbot.wait(30)
    assert _tab_reaches(qtbot, explorer.search_edit, explorer.open_button), "primary action is unreachable by Tab"
    policy = explorer.open_button.focusPolicy()
    explorer.open_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    assert not _tab_reaches(qtbot, explorer.search_edit, explorer.open_button), "focus control failed to detect a missing tab stop"
    explorer.open_button.setFocusPolicy(policy)
    assert _tab_reaches(qtbot, explorer.search_edit, explorer.open_button)
    _assert_selected_study(explorer, selected_id)
    qtbot.keyClick(QApplication.focusWidget(), Qt.Key.Key_Space)
    dashboard = host.nb.currentWidget()
    assert isinstance(dashboard, GuiStudyDashboard) and dashboard.model.study.id == selected_id
    dashboard.shutdown_workers()


def test_study_acceptance_detects_stale_theme(qapp, qtbot, tmp_path, monkeypatch, study_config):
    app = qapp
    with _preserve_application_theme(app):
        from tests.helpers.qt_application_state import switch_theme_like_the_app

        switch_theme_like_the_app("light_blue.xml")
        light = app.styleSheet()
        host = _open_host(qtbot, tmp_path, monkeypatch, study_config, 1024, 768)
        _require_client_size(host, 1024, 768)
        explorer = host.nb.currentWidget()
        # Keep one identified study visible so the sample is below a row.
        # Search text also matches descriptions, which can change independently.
        qtbot.waitUntil(lambda: explorer.study_list.count() > 0)
        selected_id = explorer.study_list.item(0).data(256)
        for index in range(explorer.study_list.count()):
            item = explorer.study_list.item(index)
            item.setHidden(item.data(256) != selected_id)
        qapp.processEvents()
        light_base = _view_background(explorer.study_list)
        switch_theme_like_the_app("dark_teal.xml")
        dark = app.styleSheet()
        assert light != dark
        qapp.processEvents()
        dark_base = _view_background(explorer.study_list)
        assert dark_base != light_base
        _assert_theme_sheet(app, dark)
        _assert_view_background(explorer.study_list, dark_base)
        explorer.study_list.setStyleSheet(f"background-color: {light_base.name()};")
        qapp.processEvents()
        with pytest.raises(AssertionError, match="view theme is stale"):
            _assert_view_background(explorer.study_list, dark_base)


def test_guided_route_returns_to_same_study_in_host(qtbot, tmp_path, monkeypatch, study_config):
    host = _open_host(qtbot, tmp_path, monkeypatch, study_config, 1024, 768)
    _require_client_size(host, 1024, 768)
    explorer = host.nb.currentWidget()
    explorer.game_combo.setCurrentIndex(explorer.game_combo.findData("holdem"))
    explorer.format_combo.setCurrentIndex(explorer.format_combo.findData(False))
    explorer.guided_mode_action.trigger()
    explorer.question_combo.setCurrentIndex(explorer.question_combo.findData("cbet"))
    assert explorer.study_rows.select_id("srp_pfr_ip_flop")
    explorer.pane_switcher.set_active(1)
    qtbot.wait(30)
    _assert_primary_action(explorer, host)
    _open_selected_study(explorer, host, "srp_pfr_ip_flop")
    dashboard = host.nb.currentWidget()
    assert isinstance(dashboard, GuiStudyDashboard)
    assert dashboard.model.study.id == "srp_pfr_ip_flop"
    try:
        qtbot.waitUntil(lambda: bool(dashboard._results), timeout=15000)
        host.nb.setCurrentWidget(explorer)
        qtbot.wait(30)
        assert explorer._mode == "guided" and explorer._question_id == "cbet"
        _assert_selected_study(explorer, "srp_pfr_ip_flop")
    finally:
        dashboard.shutdown_workers()
