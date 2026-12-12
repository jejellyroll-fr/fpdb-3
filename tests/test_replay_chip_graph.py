"""The replayer's chip graphs: the small one in the inspector and the full window (#1013)."""

import os

import pytest
from PySide6.QtCore import Qt

pytestmark = pytest.mark.qt
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from fpdb_3_legacy.replay_chip_graph import ChipGraphWindow, MiniChipGraph, supports_window_opacity
from fpdb_3_legacy.replay_chip_series import ChipSeries
from fpdb_3_legacy.replay_inspector import ReplayInspector


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _series(count: int = 3) -> ChipSeries:
    numbers = tuple(range(1, count + 1))
    return ChipSeries(
        hero="alice",
        hand_ids=tuple(100 + n for n in numbers),
        hand_numbers=numbers,
        hero_stacks=tuple(1000.0 + n for n in numbers),
        avg_stacks=tuple(1500.0 for _ in numbers),
        max_stacks=tuple(2500.0 for _ in numbers),
    )


def test_mini_graph_is_hidden_without_a_progression(app) -> None:
    graph = MiniChipGraph()
    graph.set_series(None)
    assert graph.isHidden()
    graph.set_series(_series(1))
    assert graph.isHidden()


def test_mini_graph_shows_curves_and_places_the_cursor(app) -> None:
    graph = MiniChipGraph()
    graph.set_series(_series(), active_hand_id=102)
    assert not graph.isHidden()
    assert graph.hand_cursor.value() == 2
    graph.set_active_hand(103)
    assert graph.hand_cursor.value() == 3
    graph.set_active_hand(999)  # a hand the hero did not play: the cursor stays
    assert graph.hand_cursor.value() == 3


def test_inspector_gives_the_series_to_its_graph_and_relays_the_click(app) -> None:
    inspector = ReplayInspector()
    clicks: list[bool] = []
    inspector.chip_graph_clicked.connect(lambda: clicks.append(True))
    inspector.set_chip_series(_series(), 101)
    assert not inspector.chip_graph.isHidden()
    inspector.chip_graph.clicked.emit()
    assert clicks == [True]
    inspector.set_chip_series(None)
    assert inspector.chip_graph.isHidden()


def test_full_graph_asks_for_the_hand_under_a_click_position(app) -> None:
    window = ChipGraphWindow(_series())
    asked: list[int] = []
    window.hand_requested.connect(asked.append)
    window.set_active_hand(102)
    assert window.hand_cursor.value() == 2
    window.hand_requested.emit(window.series.hand_id_at(2.9) or 0)
    assert asked == [103]
    window.close()


@pytest.mark.parametrize(
    ("platform", "supported"),
    [("cocoa", True), ("windows", True), ("xcb", True), ("wayland", False), ("wayland-egl", False)],
)
def test_opacity_is_offered_except_on_wayland(platform: str, supported: bool) -> None:
    assert supports_window_opacity(platform) is supported


def test_pinning_keeps_the_window_where_it_is(app) -> None:
    window = ChipGraphWindow(_series())
    window.move(120, 90)
    window.resize(800, 500)
    before = window.geometry()
    window.set_pinned(True)
    assert window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    assert window.geometry() == before
    window.set_pinned(False)
    assert not window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    window.close()


def test_locking_the_size_then_unlocking_it(app) -> None:
    window = ChipGraphWindow(_series())
    window.resize(800, 500)
    window.set_size_locked(True)
    assert window.minimumSize() == window.maximumSize() == window.size()
    window.set_size_locked(False)
    assert window.maximumSize().width() > 800
    assert window.minimumSize().width() == 520
    window.close()


def test_opacity_follows_the_slider_and_never_goes_unreadable(app) -> None:
    window = ChipGraphWindow(_series())
    window.set_opacity_percent(60)
    assert window.windowOpacity() == pytest.approx(0.6, abs=0.01)
    assert window.opacity_label.text() == "60%"
    window.set_opacity_percent(5)
    assert window.windowOpacity() == pytest.approx(0.35, abs=0.01)
    window.close()
