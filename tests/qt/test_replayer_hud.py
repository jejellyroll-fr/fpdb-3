"""The HUD of the tables on the replayed one (#986): the same windows, the same numbers.

Run on a 41 hand Omaha session, so the last hand has a history and the first has
none, and on a throwaway database and configuration.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QLabel

from fpdb_3_legacy import GuiReplayer as replayer_module
from fpdb_3_legacy import Hud as hud_module
from fpdb_3_legacy.Aux_Classic_Hud import ClassicHud, ClassicStatWindow
from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.hud_situation import PanelRule
from fpdb_3_legacy.replay_context import SEAT_FOLDED

pytestmark = pytest.mark.qt

SESSION = Path(__file__).resolve().parents[2] / (
    "regression-test-files/cash/GGPoker/Flop/PLO-6max-USD-0.50-1.00-202004.txt"
)
TIMEOUT_MS = 10000
GRID = "plo_pro_html"


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    """Where the HUD keeps the positions of the tables: a directory of the test's own."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    return tmp_path


@pytest.fixture
def config(legacy_config, home, monkeypatch):  # pylint: disable=unused-argument  # home is where it would write
    """The shipped configuration, where writing anything is an error."""

    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("the replayer's HUD wrote the configuration")

    for name in ("save", "save_layout_set"):
        monkeypatch.setattr(legacy_config, name, refuse)
    return legacy_config


@pytest.fixture(scope="module")
def imported(tmp_path_factory) -> Path:
    """The session imported once, in a database each test copies."""
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer
    from tests.helpers.analytics_golden import build_config

    folder = tmp_path_factory.mktemp("replayer_hud")
    config = build_config(folder)
    db = Database(config)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    importer.addImportFile(str(SESSION), "GGPoker")
    assert importer.runImport()[0] == 41
    db.commit()
    db.disconnect()
    return folder / "golden.sqlite3"


@pytest.fixture
def replayer(qtbot, config, imported, monkeypatch) -> GuiReplayer:
    """A replayer on the last hand of the session, the HUD off."""
    from fpdb_3_legacy.Database import Database

    shutil.copy(imported, config.get_db_parameters()["db-databaseName"])
    monkeypatch.setattr(GuiReplayer, "_hud_guard_reason", lambda _self: "")
    db = Database(config)
    cursor = db.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY startTime, id")
    hands = [row[0] for row in cursor.fetchall()]
    window = GuiReplayer(config, db.sql, MagicMock(), hands, db=db)
    window.resize(1800, 1080)
    qtbot.addWidget(window)
    window.show()
    window.play_hand(len(hands) - 1)
    yield window
    window.close()
    db.disconnect()


def switch_on(qtbot, replayer: GuiReplayer, profile: str = GRID) -> ClassicHud:
    """Switch the HUD on, and wait for its windows."""
    replayer.dynamic_hud_box.setChecked(True)
    replayer.hud_profile_combo.setCurrentText(profile)
    qtbot.waitUntil(
        lambda: replayer.hud_layer is not None and replayer.hud_layer.windows is not None, timeout=TIMEOUT_MS
    )
    return replayer.hud_layer.windows


def shown(windows: ClassicHud) -> dict[str, list[Any]]:
    """The windows on the table, by player."""
    return {windows._player_of(seat): group for seat, group in windows.windows_by_seat().items()}


def texts(window: Any) -> list[str]:
    """Everything a window says, in the order it was built."""
    return [label.text() for label in window.findChildren(QLabel)]


def test_the_hud_is_off_until_it_is_asked_for(replayer) -> None:
    assert not replayer.dynamic_hud_box.isChecked()
    assert not replayer.hud_profile_combo.isEnabled()
    assert not replayer.hud_status_label.isVisible()
    assert (replayer.hud_service, replayer.hud_layer) == (None, None)
    for index in range(replayer.stateSlider.maximum() + 1):
        replayer.stateSlider.setValue(index)
        replayer.grab()


def test_every_player_has_the_window_a_table_would_show(qtbot, replayer, config) -> None:
    windows = switch_on(qtbot, replayer)
    in_replay = shown(windows)
    players = {row["screen_name"] for row in replayer.db.get_seat_players(replayer.shared_hand_id).values()}
    assert set(in_replay) == players

    # The HUD of a poker table, given the same statistics and the same profile.
    table = SimpleNamespace(
        site="GGPoker", key="t", title="t", number=None, x=0, y=0, width=800, height=560, topify=lambda _window: None
    )
    owner = SimpleNamespace(hud_params=config.get_hud_ui_parameters(), hud_dict={})
    stat_dict = windows.hud.stat_dict
    config.supported_games["omahahi"].aux = "PLO4Hud"  # the statistics alone: no mucked cards to draw
    live = hud_module.Hud(owner, table, 6, "omahahi", "ring", config)
    live.create(replayer.shared_hand_id, config, stat_dict, prepared=True)
    # By name: the HUD loads the class under its bare module name where it can.
    (classic,) = [aux for aux in live.aux_windows if type(aux).__name__ == "ClassicHud"]
    try:
        classic.create()
        classic.update_gui(replayer.shared_hand_id)
        compared = 0
        for seat in range(1, 7):
            player_id = classic.get_id_from_seat(seat)
            window = classic.m_windows[seat]
            (replayed,) = in_replay[stat_dict[player_id]["screen_name"]]
            assert isinstance(replayed, ClassicStatWindow)
            assert texts(replayed) == texts(window)
            qtbot.waitUntil(lambda one=replayed, other=window: one.size() == other.size(), timeout=TIMEOUT_MS)
            compared += len(texts(window))
        assert compared >= 6 * 20
    finally:
        live.kill()


def test_the_windows_are_in_the_table_and_clear_of_it(qtbot, replayer) -> None:
    windows = switch_on(qtbot, replayer)
    for width, height in ((1800, 1080), (1440, 900)):
        replayer.resize(width, height)
        qtbot.waitUntil(lambda: replayer.hud_layer.windows is not None)
        replayer.grab()
        layout = replayer._hud_table_layout()
        rects = replayer.hud_layer.occupied()
        assert len(rects) == 6
        drawn = [
            layout.board_rect,
            *(rect for seat in layout.seats.values() for rect in (seat.panel_rect, seat.cards_rect)),
        ]
        for rect in rects:
            assert replayer.canvas.rect().contains(rect.toAlignedRect())
            assert not any(rect.intersects(other) for other in drawn)
            assert not any(rect.intersects(pill.rect) for pill in replayer.chips.pills)
    assert all(window.parentWidget() is replayer.canvas for group in shown(windows).values() for window in group)


def test_the_text_shrinks_with_the_table_and_grows_back(qtbot, replayer) -> None:
    full = switch_on(qtbot, replayer).font_size

    replayer.resize(1000, 700)
    replayer.grab()
    assert replayer.hud_layer.windows.font_size < full
    assert len(replayer.hud_layer.occupied()) == 6

    replayer.resize(1800, 1080)
    replayer.grab()
    assert replayer.hud_layer.windows.font_size == full


def _apply_skin(replayer, value) -> None:
    """What Configure → Cards and table does for the felt (#1820): save it, then tell the open views."""
    from fpdb_3_legacy import appearance_settings, replay_skin_preferences

    replayer.conf.set_replayer_skin(value)
    replayer.appearance_changed(
        appearance_settings.AppearanceChange(
            general={replay_skin_preferences.SKIN_ATTR: value},
            hud_ui={},
            screens=(appearance_settings.TABLE,),
            source=replayer.conf,
        )
    )


def test_the_windows_follow_the_seats_of_another_table_skin(qtbot, replayer, monkeypatch, tmp_path) -> None:
    """A skin's felt has seats of its own: the windows stayed beside the old ones until a resize (#1114)."""
    monkeypatch.delenv("FPDB_REPLAY_SKIN", raising=False)
    monkeypatch.setattr(replayer.conf, "save", lambda *_args, **_kwargs: None)
    (tmp_path / "table_felt.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 620"><rect width="1200" height="620" rx="310"/></svg>',
        encoding="utf-8",
    )
    (tmp_path / "skin.json").write_text('{"felt_shape": "stadium"}', encoding="utf-8")
    switch_on(qtbot, replayer)
    replayer.grab()
    builtin = replayer.hud_layer.occupied()

    _apply_skin(replayer, str(tmp_path))
    skinned = replayer.hud_layer.occupied()
    replayer.canvas_resized()

    assert skinned != builtin
    assert skinned == replayer.hud_layer.occupied(), "a resize has nothing left to move"

    _apply_skin(replayer, None)
    assert replayer.hud_layer.occupied() == builtin


def test_stepping_through_the_hand_reads_nothing_and_moves_nothing(qtbot, replayer, monkeypatch) -> None:
    switch_on(qtbot, replayer)
    before = replayer.hud_layer.occupied()

    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("a step of the same hand read the database")

    monkeypatch.setattr(replayer.db, "get_cursor", refuse)
    monkeypatch.setattr(replayer.hud_service, "ask", refuse)
    for index in range(replayer.stateSlider.maximum() + 1):
        replayer.stateSlider.setValue(index)
        replayer.grab()
        assert replayer.hud_layer.occupied() == before


def test_another_hand_replaces_the_windows(qtbot, replayer) -> None:
    switch_on(qtbot, replayer)
    hands_seen = {row["screen_name"]: row["n"] for row in replayer.hud_layer.hud.stat_dict.values()}

    replayer.play_hand(0)
    assert replayer.hud_layer.windows is None, "the previous hand's windows are still up"
    assert not [child for child in replayer.canvas.children() if isinstance(child, ClassicStatWindow)]
    qtbot.waitUntil(lambda: replayer.hud_layer.windows is not None, timeout=TIMEOUT_MS)

    assert max(hands_seen.values()) == 40
    assert {row["n"] for row in replayer.hud_layer.hud.stat_dict.values()} == {0}, "no hand was played before the first"
    assert len(shown(replayer.hud_layer.windows)) == len(replayer.db.get_seat_players(replayer.shared_hand_id))


def test_the_profile_chosen_stays_for_the_next_hands_of_the_game(qtbot, replayer) -> None:
    replayer.dynamic_hud_box.setChecked(True)
    assert replayer.hud_profile_name() == GRID, "the profile this game has in the configuration"

    switch_on(qtbot, replayer, "holdem_cg_expert")
    replayer.play_hand(3)
    qtbot.waitUntil(lambda: replayer.hud_layer.windows is not None, timeout=TIMEOUT_MS)

    assert replayer.hud_profile_name() == "holdem_cg_expert"
    assert replayer.hud_layer.windows.game_params.name == "holdem_cg_expert"


def drag(qtbot, window: Any, by: QPoint) -> None:
    """Drag a window by its corner, as the user does."""
    start = QPoint(3, 3)
    qtbot.mousePress(window, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(window, start + by)
    qtbot.mouseRelease(window, Qt.MouseButton.LeftButton, pos=start)


def test_a_window_stays_where_it_is_dragged_and_nothing_is_saved(qtbot, replayer, home) -> None:
    windows = switch_on(qtbot, replayer)
    (window,) = shown(windows)["Hero"]
    others = {name: group[0].pos() for name, group in shown(windows).items() if name != "Hero"}
    before = window.pos()

    drag(qtbot, window, QPoint(60, -20))
    dropped = window.pos()
    assert dropped != before
    assert {name: group[0].pos() for name, group in shown(windows).items() if name != "Hero"} == others

    replayer.play_hand(replayer.handidx - 1)
    qtbot.waitUntil(lambda: replayer.hud_layer.windows is not None, timeout=TIMEOUT_MS)
    (window,) = shown(replayer.hud_layer.windows)["Hero"]
    assert window.pos() == dropped
    assert not (home / ".fpdb" / "HUD_layout_positions.json").exists()


def test_a_right_click_opens_the_profiles_popup_beside_the_window(qtbot, replayer, config, monkeypatch) -> None:
    from fpdb_3_legacy.Popup import Popup

    # The offscreen platform has no native macOS view for the popup to attach to.
    monkeypatch.setattr(config, "os_family", "Linux")
    windows = switch_on(qtbot, replayer)
    (window,) = shown(windows)["Hero"]
    label = next(child for child in window.findChildren(QLabel) if getattr(child, "aw_popup", None) and child.stat_dict)

    qtbot.mouseClick(window, Qt.MouseButton.RightButton, pos=label.mapTo(window, label.rect().center()))

    popups = window.findChildren(Popup)
    assert len(popups) == 1
    assert popups[0].isWindow()
    assert window.frameGeometry().topLeft() == window.mapToGlobal(QPoint(0, 0))
    replayer.dynamic_hud_box.setChecked(False)
    assert not popups[0].isVisible()


def rules(profile: str) -> list[PanelRule]:
    return [
        PanelRule(panel="plo4_identity", rule_id="always", profile=profile),
        PanelRule(
            panel="plo4_core", rule_id="acts", profile=profile, when={"position": ["CO", "SB", "BTN"]}, priority=10
        ),
    ]


def test_the_panels_follow_the_player_to_act(qtbot, replayer, config) -> None:
    profile = "plo4_6max_pro"
    # A block bound to a position nobody holds shows only when a rule names it.
    config.stat_sets[profile].blocks[1].position = "UTG+2"
    config.set_hud_panel_rules(rules(profile), fallback="plo4_identity", enabled=False)
    windows = switch_on(qtbot, replayer, profile)
    blocks = [block.get("id") for block in windows.block_layouts]
    seen = set()
    for index in range(replayer.stateSlider.maximum() + 1):
        replayer.stateSlider.setValue(index)
        context = replayer.replay_context()
        for name, group in shown(windows).items():
            ids = {blocks[window.block_index] for window in group}
            assert "plo4_identity" in ids
            acting = context.actor == name and context.hud is not None and context.hud.position in ("CO", "SB", "BTN")
            assert ("plo4_core" in ids) == acting, (index, name)
            if context.seat(name).status == SEAT_FOLDED:
                assert ids == {"plo4_identity"}
        seen.add(context.actor)
    assert len(seen) > 3


def test_a_session_in_progress_keeps_the_hud_shut(replayer, monkeypatch) -> None:
    monkeypatch.setattr(GuiReplayer, "_hud_guard_reason", lambda _self: "a session is in progress")

    replayer.dynamic_hud_box.setChecked(True)

    assert "a session is in progress" in replayer.hud_status_label.text()
    assert (replayer.hud_service, replayer.hud_layer) == (None, None)


def test_the_guard_asks_about_the_seats_that_are_the_users(qtbot, config, fresh_db, monkeypatch) -> None:
    window = GuiReplayer(config, fresh_db.sql, MagicMock(), [], db=fresh_db)
    qtbot.addWidget(window)
    asked: list[list[int]] = []
    monkeypatch.setattr(replayer_module, "live_session_reason", lambda _db, ids: asked.append(ids) or "")
    monkeypatch.setattr(config, "get_supported_sites", lambda: ["GGPoker"])
    monkeypatch.setattr(fresh_db, "get_hero_player_ids", lambda _site: [7, 9])
    assert window._hud_guard_reason() == ""
    assert asked == [[7, 9]]

    def broken(_site: str) -> Any:
        raise RuntimeError("no such table")

    monkeypatch.setattr(fresh_db, "get_hero_player_ids", broken)
    assert window._hud_guard_reason(), "a guard that cannot run keeps the HUD shut"


def test_a_hand_without_a_start_time_says_so(replayer) -> None:
    replayer.shared_hand.startTime = None

    replayer.dynamic_hud_box.setChecked(True)

    assert "start time" in replayer.hud_status_label.text()
    assert replayer.hud_service is None


def test_a_failed_read_says_why(qtbot, replayer, monkeypatch) -> None:
    from fpdb_3_legacy import replay_hud_reader

    def fail(*_args: Any) -> Any:
        raise RuntimeError("no such column")

    monkeypatch.setattr(replay_hud_reader, "stats_before_hand", fail)
    replayer.dynamic_hud_box.setChecked(True)

    qtbot.waitUntil(lambda: "no such column" in replayer.hud_status_label.text(), timeout=TIMEOUT_MS)
    asked = replayer.hud_service._generation
    qtbot.wait(300)
    assert replayer.hud_service._generation == asked, "a read that failed is not tried again and again"


@pytest.mark.parametrize("how", ["switched off", "closed"])
def test_everything_is_given_back(qtbot, replayer, how: str) -> None:
    switch_on(qtbot, replayer)
    worker = replayer.hud_service._worker

    if how == "closed":
        replayer.close()
    else:
        replayer.dynamic_hud_box.setChecked(False)

    assert worker.isFinished()
    assert replayer.hud_service is None
    assert replayer.hud_layer.windows is None
    assert not replayer.hud_status_label.text()


def test_the_controls_leave_the_keyboard_to_the_transport(replayer) -> None:
    for widget in (replayer.dynamic_hud_box, replayer.hud_profile_combo, replayer.hud_status_label):
        assert widget.focusPolicy() == Qt.FocusPolicy.NoFocus
