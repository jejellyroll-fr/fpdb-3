"""The text size applied to a running application: once, and never compounded (#946)."""

# pylint: disable=redefined-outer-name  # pytest fixtures

from __future__ import annotations

import re
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QScrollArea, QWidget

from fpdb_3_legacy import text_scale
from fpdb_3_legacy.ThemeManager import ThemeManager

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows, pytest.mark.usefixtures("collected_widgets")]


def _font_sizes(css: str) -> list[str]:
    return sorted(set(re.findall(r"font-size\s*:\s*(\d+(?:\.\d+)?(?:px|pt))", css)))


@pytest.fixture(scope="module")
def theme_once(qapp):
    """A real qt_material theme, applied once for the module: every application
    stylesheet change repolishes all the widgets the earlier tests left alive."""
    import qt_material

    manager = ThemeManager()
    # Widgets earlier tests scheduled for deletion would be repolished at each step.
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qt_material.apply_stylesheet(qapp, theme="dark_purple.xml")
    manager.apply_legacy_polish()
    yield manager
    text_scale.apply(1.0)
    qapp.setStyleSheet("")
    for name in ("fpdb_applied_stylesheet", "fpdb_unscaled_base_stylesheet"):
        qapp.setProperty(name, None)


@pytest.fixture
def themed(theme_once):
    """The themed application at 100 %, after each test too."""
    if text_scale.current() != 1.0:
        theme_once.set_text_scale(1.0, save=False)
    yield theme_once
    if text_scale.current() != 1.0:
        theme_once.set_text_scale(1.0, save=False)


@pytest.fixture
def at_100():
    """Widget-level tests: the factor alone, no theme repolish."""
    text_scale.apply(1.0)
    yield
    text_scale.apply(1.0)


def test_the_size_is_applied_once_whatever_reapplies_it(themed, qapp) -> None:
    """The same size again, a theme refresh, and another theme: scaled once each time."""
    import qt_material

    at_100 = _font_sizes(qapp.styleSheet())
    base_font = qapp.font().pointSizeF()

    themed.set_text_scale(1.25, save=False)
    once = _font_sizes(qapp.styleSheet())
    themed.set_text_scale(1.25, save=False)
    themed.apply_legacy_polish()  # a theme refresh

    assert _font_sizes(qapp.styleSheet()) == once != at_100
    assert "13px" in at_100 and "16px" in once  # qt_material's own size, scaled once
    assert qapp.font().pointSizeF() == pytest.approx(base_font * 1.25)

    qt_material.apply_stylesheet(qapp, theme="light_blue.xml")  # View > Themes
    themed.apply_legacy_polish()
    assert _font_sizes(qapp.styleSheet()) == once


def test_back_to_100_percent_restores_every_size(themed, qapp, qtbot) -> None:
    at_100 = _font_sizes(qapp.styleSheet())
    label = QLabel("<span style='font-size:11px'>x</span>")
    label.setStyleSheet("QLabel { font-size: 11px; }")
    qtbot.addWidget(label)
    label.show()

    themed.set_text_scale(1.5, save=False)
    assert label.styleSheet() == "QLabel { font-size: 16px; }"
    assert label.text() == "<span style='font-size:16px'>x</span>"

    themed.set_text_scale(1.0, save=False)
    assert _font_sizes(qapp.styleSheet()) == at_100
    assert label.styleSheet() == "QLabel { font-size: 11px; }"
    assert label.text() == "<span style='font-size:11px'>x</span>"


@pytest.mark.usefixtures("at_100")
def test_a_widget_opened_later_and_a_restyle_are_scaled_once(qtbot) -> None:
    text_scale.apply(1.25)

    later = QLabel("later")
    later.setStyleSheet("font-size: 10pt;")
    qtbot.addWidget(later)
    later.show()
    assert later.styleSheet() == "font-size: 12.5pt;"

    later.setStyleSheet("font-size: 20px;")  # the code restyles it
    assert later.styleSheet() == "font-size: 25px;"


@pytest.mark.usefixtures("at_100")
def test_hud_previews_keep_the_hud_size(qtbot) -> None:
    preview = QWidget()
    text_scale.keep_text_size(preview)
    inside = QLabel("VPIP", preview)
    inside.setStyleSheet("font-size: 9pt;")
    qtbot.addWidget(preview)
    preview.show()

    text_scale.apply(1.5)

    assert inside.styleSheet() == "font-size: 9pt;"


def test_the_size_is_saved_and_applied_from_the_config_at_the_next_start(themed, qapp, monkeypatch) -> None:
    config = MagicMock()
    config.general = {}
    monkeypatch.setattr(themed, "_config", config)  # the singleton keeps it: undone after the test

    assert themed.set_text_scale(1.15)
    config.set_text_scale.assert_called_once_with(1.15)

    # The next start: the config holds 1.15, the main window applies it before the theme.
    text_scale.apply(1.0)
    config.get_text_scale.return_value = 1.15
    themed._load_saved_themes()  # pylint: disable=protected-access
    themed.apply_text_scale()
    themed.apply_legacy_polish()
    assert text_scale.current() == 1.15
    assert "15px" in _font_sizes(qapp.styleSheet())  # 13px * 1.15


def test_an_unoffered_size_is_refused(themed) -> None:
    assert themed.set_text_scale(1.3, save=False) is False
    assert text_scale.current() == 1.0


@pytest.mark.parametrize("scale", [1.0, 1.25])
def test_the_filter_sidebar_never_scrolls_sideways(themed, qtbot, scale) -> None:
    """The sidebar's floor is what the panel needs, and at 1920 it shows every name whole.

    The floor used to be the panel's *preferred* width, which at 125 % text claimed 402 of
    a 1280px window's pixels for a sidebar the reader had asked to keep at 280. A row that
    cannot hold its name beside its controls now stacks them instead (#1088), so the floor
    is the controls' own minimum and what the reader saved is what they get.
    """
    from fpdb_3_legacy.GuiGraphViewer import GuiGraphViewer

    themed.set_text_scale(scale, save=False)
    db = MagicMock()
    db.backend = 4
    with patch("fpdb_3_legacy.Database.Database", return_value=db):
        viewer = GuiGraphViewer(MagicMock(), MagicMock(), None, themed.get_theme_colors())
    window = QMainWindow()
    window.setCentralWidget(viewer)
    qtbot.addWidget(window)
    window.resize(1920, 1080)
    window.show()
    sidebar = viewer.findChild(QScrollArea, "filterSidebar")
    qtbot.waitUntil(lambda: sidebar.minimumWidth() > viewer.filters.minimumSizeHint().width(), timeout=2000)

    assert not sidebar.horizontalScrollBar().isVisible()
    assert viewer.filters.width() >= viewer.filters.minimumSizeHint().width()
    shown = [row for row in viewer.filters._rows if row.label.isVisible()]  # the folded ones have no width yet
    assert shown and all(row.label.text_fits() for row in shown), [
        row.label.full_text() for row in shown if not row.label.text_fits()
    ]


def test_graph_axis_labels_follow_the_size(themed, qtbot, monkeypatch) -> None:
    from fpdb_3_legacy.GuiGraphViewer import GuiGraphViewer

    themed.set_text_scale(1.5, save=False)
    with patch("fpdb_3_legacy.Database.Database", return_value=MagicMock()):
        viewer = GuiGraphViewer(MagicMock(), MagicMock(), None, themed.get_theme_colors())
    qtbot.addWidget(viewer)
    viewer.filters = MagicMock()
    viewer.filters.get_selected_players.return_value = [("PokerStars", 8)]
    viewer.filters.getSites.return_value = ["PokerStars"]
    viewer.filters.getLimits.return_value = ["All"]
    viewer.filters.getGraphOps.return_value = []
    viewer.db.get_player_site_id.return_value = 2
    viewer.db.get_player_name_by_id.return_value = "alice"
    monkeypatch.setattr(
        viewer, "getRingProfitGraph", MagicMock(return_value=([0, 1, 3], [0, 1, 2], [0, 0, 1], None, None, ("USD",)))
    )

    viewer.generateGraph(None)

    def sizes() -> tuple[str, str]:
        item = viewer.plot_widget.getPlotItem()
        return item.getAxis("bottom").labelStyle["font-size"], re.search(r"font-size:([\d.]+pt)", item.titleLabel.text)[
            1
        ]

    assert sizes() == ("13.5pt", "16.5pt")

    # A graph already on screen follows every later change, from its own sizes.
    themed.set_text_scale(1.0, save=False)
    assert sizes() == ("9pt", "11pt")
    themed.set_text_scale(1.25, save=False)
    themed.set_text_scale(1.25, save=False)
    assert sizes() == ("11.2pt", "13.8pt")
    assert QApplication.font().pointSizeF() > 0


def test_a_closed_plot_widget_is_skipped_not_fatal():
    """pyqtgraph's PlotWidget.close() sets its plot item to None; a closed graph
    an earlier test left alive must not break every later resize."""

    class ClosedPlot:
        def getPlotItem(self):  # noqa: N802  # pylint: disable=invalid-name  # pyqtgraph's name
            return None

    text_scale.scale_plot(ClosedPlot())  # does not raise
