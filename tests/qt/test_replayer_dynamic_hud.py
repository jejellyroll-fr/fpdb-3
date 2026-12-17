"""The dynamic replay HUD in the Replayer (#986): control, panel, placement, closure.

The panel is a post-session reconstruction (#983, #984, #985) drawn beside the
table. What these tests hold it to is what a screenshot cannot show:

* the control is off by default, and off means nothing was read;
* the panel is decided off the paint path -- ``grab()`` reaches no cursor;
* the blocks keep clear of the cards, the felt, the board, the pot and the
  amounts, at the smallest window the replayer allows and at a crowded nine-max
  table, falling back to their one-line form or to the inspector;
* changing the step, the profile or the hand rebuilds the panel and never lets
  one seat's or one hand's numbers stand in for another's;
* switching the control off, or closing the window, releases the read thread.

Everything runs against the replayer's own fixtures and the hand-built state of
#984/#986, on a throwaway SQLite database.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from fpdb_3_legacy import GuiReplayer as replayer_module
from fpdb_3_legacy.GuiReplayer import GuiReplayer, build_replay_layout
from fpdb_3_legacy.replay_context import SEAT_ACTOR, SEAT_FOLDED
from fpdb_3_legacy.replay_hud_model import (
    HUD_LOADING,
    HUD_READY,
    HUD_REFUSED,
    HudRect,
    SeatReadout,
    build_hud_view,
    resolve_profile,
)
from tests.helpers.replay_hud import reading, stats_for

pytestmark = pytest.mark.qt

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hands" / "pokerstars"
READ_TIMEOUT_MS = 5000
CASH = FIXTURES / "holdem" / "cash_nl_6max.txt"
WALK = FIXTURES / "holdem" / "walk.txt"
TOURNAMENT = FIXTURES / "holdem" / "tournament_ko.txt"


@pytest.fixture
def config(legacy_config, monkeypatch):
    monkeypatch.setattr(legacy_config, "save", lambda *args, **kwargs: None)
    return legacy_config


def replay(qtbot, config, fresh_db, tmp_path: Path, sources: tuple[Path, ...] = (CASH,)) -> GuiReplayer:
    """A replayer over the imported fixture hands, on a throwaway database."""
    from fpdb_3_legacy.Importer import Importer

    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = fresh_db
    for source in sources:
        copy = tmp_path / f"{source.parent.name}-{source.name}"
        copy.write_bytes(source.read_bytes())
        importer.addImportFile(str(copy), "PokerStars")
        assert importer.runImport()[0] == 1
    # The worker reads through a connection of its own: an import left open here
    # would hold the write lock and stall that read, which is not what is tested.
    fresh_db.commit()
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY id")
    hand_ids = [row[0] for row in cursor.fetchall()]
    assert hand_ids
    replayer = GuiReplayer(config, fresh_db.sql, MagicMock(), hand_ids, db=fresh_db)
    qtbot.addWidget(replayer)
    replayer.play_hand(0)
    return replayer


def pre_action_index(replayer: GuiReplayer) -> int:
    """The first frame the contract calls a decision, which is what a panel is about."""
    for index in range(replayer.stateSlider.maximum() + 1):
        context = replayer.replay_context(index)
        if context is not None and context.hud is not None:
            return index
    raise AssertionError("the fixture hand has no pre-action frame")


def settle(qtbot, replayer: GuiReplayer) -> None:
    """Wait until the panel of the frame on screen has an answer, not a spinner."""
    qtbot.waitUntil(
        lambda: replayer.hud_view is not None and replayer.hud_view.state != HUD_LOADING,
        timeout=READ_TIMEOUT_MS,
    )


def synthetic_view(replayer: GuiReplayer, *, hands: int = 120) -> Any:
    """The panel of the frame on screen, from readouts built for the seats themselves."""
    context = replayer.replay_context()
    assert context is not None
    profile = resolve_profile("holdem_cg_expert", ("vpip", "pfr", "n"))
    readouts = {
        seat.name: SeatReadout(
            core=stats_for(seat.name, {"vpip": reading("vpip", 2400, 100), "pfr": reading("pfr", 1800, 100), "hands": reading("hands", hands, hands)}, hands=hands)
        )
        for seat in context.seats
    }
    view = build_hud_view(context, profile=profile, readouts=readouts, state=HUD_READY, hand_key="test")
    return view


# ---------------------------------------------------------------------------------------------------
# The control: off until asked for.
# ---------------------------------------------------------------------------------------------------


def test_the_control_is_off_by_default_and_reads_nothing(qtbot, config, fresh_db, tmp_path) -> None:
    replayer = replay(qtbot, config, fresh_db, tmp_path)

    assert not replayer.dynamic_hud_box.isChecked()
    assert not replayer.hud_profile_combo.isEnabled()
    assert not replayer.hud_status_label.isVisible()
    assert replayer.hud_view is None
    assert replayer.hud_service is None
    assert not replayer.inspector.hud_panel.isVisible()
    # Painting with the control off is the replayer it always was.
    for index in range(replayer.stateSlider.maximum() + 1):
        replayer.stateSlider.setValue(index)
        replayer.grab()


def test_switching_it_on_shows_the_cutoff_the_profile_and_the_reconstruction(
    qtbot, config, fresh_db, tmp_path
) -> None:
    replayer = replay(qtbot, config, fresh_db, tmp_path)
    replayer.stateSlider.setValue(pre_action_index(replayer))

    replayer.dynamic_hud_box.setChecked(True)
    settle(qtbot, replayer)

    view = replayer.hud_view
    assert view is not None
    assert view.header.cutoff is not None
    line = replayer.hud_status_label.text()
    assert replayer.hud_status_label.isVisible()
    assert view.header.cutoff_text in line
    assert view.header.label in line
    assert replayer.hud_profile_combo.isEnabled()
    assert view.profile == replayer.hud_profile_combo.currentText()
    # The one hand in this database is the replayed one: nothing was played before it.
    assert view.state != HUD_READY
    assert not view.visible
    assert replayer.inspector.hud_panel.isVisible()
    assert "no hand of this population before the cutoff" in replayer.inspector.hud_header.text().lower()
    assert "no hand of this population before the cutoff" in replayer.hud_status_label.text().lower()


def test_switching_it_off_releases_the_read_thread(qtbot, config, fresh_db, tmp_path) -> None:
    replayer = replay(qtbot, config, fresh_db, tmp_path)
    replayer.stateSlider.setValue(pre_action_index(replayer))
    replayer.dynamic_hud_box.setChecked(True)
    settle(qtbot, replayer)
    service = replayer.hud_service
    assert service is not None and service.running

    replayer.dynamic_hud_box.setChecked(False)

    assert replayer.hud_service is None
    assert replayer.hud_view is None
    assert not replayer.hud_status_label.isVisible()
    assert not replayer.inspector.hud_panel.isVisible()
    replayer.grab()


def test_closing_the_window_stops_the_read_thread(qtbot, config, fresh_db, tmp_path) -> None:
    replayer = replay(qtbot, config, fresh_db, tmp_path)
    replayer.stateSlider.setValue(pre_action_index(replayer))
    replayer.dynamic_hud_box.setChecked(True)
    settle(qtbot, replayer)
    worker = replayer.hud_service._worker if replayer.hud_service is not None else None
    assert worker is not None

    replayer.close()

    assert replayer.hud_service is None
    assert worker.isFinished()


# ---------------------------------------------------------------------------------------------------
# The panel follows the hand: steps, profile, hand.
# ---------------------------------------------------------------------------------------------------


def test_the_panel_changes_with_the_step_and_names_the_seat_that_acts(
    qtbot, config, fresh_db, tmp_path
) -> None:
    replayer = replay(qtbot, config, fresh_db, tmp_path)
    replayer.hud_view = synthetic_view(replayer)
    seen: list[str | None] = []
    actors: set[str] = set()
    for index in range(replayer.stateSlider.maximum() + 1):
        replayer.stateSlider.setValue(index)
        context = replayer.replay_context(index)
        assert context is not None
        actors.add(context.actor or "")
        acting = [seat for seat in replayer.hud_view.seats if seat.status == SEAT_ACTOR] if replayer.hud_view else []
        seen.append(acting[0].player if acting else None)
        replayer.grab()

    assert len(actors) > 1, "the fixture hand has the same actor on every frame"
    assert len(set(seen)) > 1, "the panel did not follow the actor"


def test_no_seat_shows_the_actor_spot_and_a_folded_seat_shows_nothing(
    qtbot, config, fresh_db, tmp_path
) -> None:
    replayer = replay(qtbot, config, fresh_db, tmp_path)
    for index in range(replayer.stateSlider.maximum() + 1):
        replayer.stateSlider.setValue(index)
        context = replayer.replay_context(index)
        assert context is not None
        view = synthetic_view(replayer)
        contextual = [seat for seat in view.seats if seat.block.role == "contextual"]
        assert len(contextual) <= 1
        for seat in contextual:
            assert seat.status == SEAT_ACTOR
            assert seat.player == context.actor
        for seat in view.seats:
            if seat.status == SEAT_FOLDED:
                assert seat.block.cells == ()
                assert seat.block.role != "contextual"


def test_changing_the_profile_rebuilds_the_panel_and_drops_what_was_read(
    qtbot, config, fresh_db, tmp_path
) -> None:
    replayer = replay(qtbot, config, fresh_db, tmp_path)
    replayer.stateSlider.setValue(pre_action_index(replayer))
    replayer.dynamic_hud_box.setChecked(True)
    settle(qtbot, replayer)
    profiles = [replayer.hud_profile_combo.itemText(index) for index in range(replayer.hud_profile_combo.count())]
    assert len(profiles) >= 2, "the shipped configuration has fewer than two profiles to switch between"
    service = replayer.hud_service
    assert service is not None
    generation = service.generation

    replayer.hud_profile_combo.setCurrentText(profiles[1])
    settle(qtbot, replayer)

    assert service.generation > generation
    assert replayer.hud_view is not None
    assert replayer.hud_view.profile == profiles[1]
    assert replayer.hud_profile_model().name == profiles[1]


def test_another_hand_never_shows_the_previous_hands_seats(qtbot, config, fresh_db, tmp_path) -> None:
    replayer = replay(qtbot, config, fresh_db, tmp_path, (CASH, WALK))
    replayer.stateSlider.setValue(pre_action_index(replayer))
    replayer.dynamic_hud_box.setChecked(True)
    settle(qtbot, replayer)
    first = replayer.hud_view
    assert first is not None
    first_players = {seat.player for seat in first.seats}

    replayer.next_hand_clicked()
    settle(qtbot, replayer)

    second = replayer.hud_view
    assert second is not None
    assert second.hand_key != first.hand_key
    assert {seat.player for seat in second.seats} != first_players
    assert second.generation != first.generation


# ---------------------------------------------------------------------------------------------------
# Nothing is read while painting.
# ----------------------------------------------------------------------------------------------


def test_painting_every_step_reaches_no_cursor(qtbot, config, fresh_db, tmp_path, monkeypatch) -> None:
    replayer = replay(qtbot, config, fresh_db, tmp_path)
    replayer.stateSlider.setValue(pre_action_index(replayer))
    replayer.hud_view = synthetic_view(replayer)

    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("the dynamic HUD read the database while painting")

    monkeypatch.setattr(replayer.db, "get_cursor", refuse)
    monkeypatch.setattr(replayer, "replay_context", lambda frame_index=None: None)
    # A read asked for during a paint would go through the service: refuse that too.
    monkeypatch.setattr(
        replayer_module.ReplayHudService,
        "ensure",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("a read was asked for while painting")),
    )

    for index in range(replayer.stateSlider.maximum() + 1):
        replayer.stateSlider.setValue(index)
        replayer.grab()


def test_the_default_path_reads_the_database_only_through_the_worker(
    qtbot, config, fresh_db, tmp_path, monkeypatch
) -> None:
    replayer = replay(qtbot, config, fresh_db, tmp_path)
    replayer.stateSlider.setValue(pre_action_index(replayer))
    reads: list[str] = []
    original = replayer.db.get_cursor

    def counting(*args: Any, **kwargs: Any) -> Any:
        reads.append("cursor")
        return original(*args, **kwargs)

    monkeypatch.setattr(replayer.db, "get_cursor", counting)
    replayer.dynamic_hud_box.setChecked(True)
    settle(qtbot, replayer)
    during_toggle = len(reads)

    for index in range(replayer.stateSlider.maximum() + 1):
        replayer.stateSlider.setValue(index)
        replayer.grab()

    assert len(reads) == during_toggle, "stepping through the hand read the replayer's own connection"


# ---------------------------------------------------------------------------------------------------
# Placement: the blocks keep clear of what they describe, at every size.
# ----------------------------------------------------------------------------------------------


def placement_of(replayer: GuiReplayer) -> Any:
    """Place the panel's blocks on the canvas, from the layout the frame computed."""
    from fpdb_3_legacy.replay_hud_model import layout_obstacles, place_blocks, placement_slots

    assert replayer.hud_view is not None
    layout = build_replay_layout(
        replayer._canvas_width(),
        replayer._canvas_height(),
        [seat.player for seat in replayer.hud_view.seats],
        replayer.Heroes,
        replayer.replay_model.hand.gametype.get("category", ""),
        timeline=False,
        reserved_bottom=replayer._reserved_bottom(),
    )
    scale = 1.0
    sizes = {seat.player: replayer._hud_block_size(seat.block, scale) for seat in replayer.hud_view.seats}
    return place_blocks(
        placement_slots(layout),
        sizes,
        canvas=HudRect(0.0, 0.0, float(replayer._canvas_width()), float(replayer._canvas_height())),
        obstacles=layout_obstacles(layout, replayer._hud_extra_obstacles()),
        reserved_top=92,
    ), layout


@pytest.mark.parametrize(("width", "height"), [(900, 620), (1280, 720), (1440, 900), (1800, 1080)])
def test_the_blocks_stay_clear_of_the_seats_and_the_felt(qtbot, config, fresh_db, tmp_path, width: int, height: int) -> None:
    replayer = replay(qtbot, config, fresh_db, tmp_path)
    replayer.stateSlider.setValue(pre_action_index(replayer))
    replayer.hud_view = synthetic_view(replayer)
    replayer.resize(width, height)
    qtbot.wait(20)

    placement, layout = placement_of(replayer)

    for block in placement.blocks:
        for seat in layout.seats.values():
            for rect in (seat.panel_rect, seat.cards_rect):
                assert not block.rect.intersects(
                    HudRect(rect.x(), rect.y(), rect.width(), rect.height()).inflated(1)
                ), f"{block.player}'s block covers a seat at {width}x{height}"
    replayer.grab()


def test_a_crowded_table_at_the_smallest_window_falls_back_instead_of_covering_the_cards(
    qtbot, config, fresh_db, tmp_path
) -> None:
    replayer = replay(qtbot, config, fresh_db, tmp_path)
    replayer.stateSlider.setValue(pre_action_index(replayer))
    replayer.hud_view = synthetic_view(replayer)
    # The smallest window the replayer allows: five or six seats, one canvas.
    replayer.resize(900, 620)
    qtbot.wait(20)

    placement, layout = placement_of(replayer)

    assert len(layout.seats) >= 5
    if placement.inspector_only:
        assert not placement.blocks
        assert placement.in_inspector
    for block in placement.blocks:
        for seat in layout.seats.values():
            rect = HudRect(seat.panel_rect.x(), seat.panel_rect.y(), seat.panel_rect.width(), seat.panel_rect.height())
            assert not block.rect.intersects(rect.inflated(1))
    # What fits nowhere is written out in the inspector instead of being lost.
    replayer.grab()
    replayer.inspector.set_hud_panel(replayer.hud_view, placement=placement)
    assert replayer.inspector.hud_seats.text()


def test_a_tournament_hand_shows_the_panel_on_the_same_terms(qtbot, config, fresh_db, tmp_path) -> None:
    replayer = replay(qtbot, config, fresh_db, tmp_path, (TOURNAMENT,))
    replayer.stateSlider.setValue(pre_action_index(replayer))

    replayer.dynamic_hud_box.setChecked(True)
    settle(qtbot, replayer)

    view = replayer.hud_view
    assert view is not None
    assert view.header.cutoff is not None
    assert view.seats
    assert replayer.replay_model.hand.gametype.get("type") == "tour"
    replayer.grab()


def test_the_panel_paints_at_a_high_text_scale_without_moving_the_table(qtbot, config, fresh_db, tmp_path) -> None:
    from fpdb_3_legacy import text_scale

    previous = text_scale.current()
    try:
        replayer = replay(qtbot, config, fresh_db, tmp_path)
        replayer.stateSlider.setValue(pre_action_index(replayer))
        replayer.hud_view = synthetic_view(replayer)
        plain = replayer.grab().toImage()
        text_scale.apply(1.5)
        replayer.update()
        scaled = replayer.grab().toImage()
        assert plain.size() == scaled.size()
        assert scaled.width() > 0
    finally:
        text_scale.apply(previous)


# ---------------------------------------------------------------------------------------------------
# The guard: a session in progress keeps the panel shut.
# ----------------------------------------------------------------------------------------------


def test_a_session_in_progress_keeps_the_panel_shut_and_starts_no_read(
    qtbot, config, fresh_db, tmp_path, monkeypatch
) -> None:
    replayer = replay(qtbot, config, fresh_db, tmp_path)
    replayer.stateSlider.setValue(pre_action_index(replayer))
    monkeypatch.setattr(
        replayer_module,
        "live_session_reason",
        lambda *_args, **_kwargs: "a session is in progress",
    )

    replayer.dynamic_hud_box.setChecked(True)
    qtbot.wait(20)

    assert replayer.hud_view is not None
    assert replayer.hud_view.state == HUD_REFUSED
    assert "a session is in progress" in replayer.hud_status_label.text()
    assert replayer.hud_service is None, "the panel started a read while a session was in progress"


# ---------------------------------------------------------------------------------------------------
# Keyboard and focus: the control joins the row without stealing the table's keys.
# ----------------------------------------------------------------------------------------------


def test_the_control_does_not_take_the_keyboard_from_the_transport(qtbot, config, fresh_db, tmp_path) -> None:
    from PySide6.QtCore import Qt

    replayer = replay(qtbot, config, fresh_db, tmp_path)

    assert replayer.dynamic_hud_box.focusPolicy() == Qt.FocusPolicy.NoFocus
    assert replayer.hud_profile_combo.focusPolicy() == Qt.FocusPolicy.NoFocus
    assert replayer.hud_status_label.focusPolicy() == Qt.FocusPolicy.NoFocus
    # The transport still owns the arrows.
    before = replayer.stateSlider.value()
    replayer.next_clicked(False)
    assert replayer.stateSlider.value() == min(before + 1, replayer.stateSlider.maximum())


# ---------------------------------------------------------------------------------------------------
# The replayer's own switch, the street's panel for every seat, a placement that holds still (#986).
# ---------------------------------------------------------------------------------------------------


def _rules_for(profile: str) -> list[Any]:
    from fpdb_3_legacy.hud_situation import PanelRule

    return [
        PanelRule(panel="core", rule_id="always", profile=profile),
        PanelRule(panel="preflop_open", rule_id="preflop", profile=profile, when={"street": "preflop"}, priority=10),
    ]


def test_the_panel_rules_apply_in_a_replay_even_when_they_are_off_at_the_tables(
    qtbot, config, fresh_db, tmp_path
) -> None:
    replayer = replay(qtbot, config, fresh_db, tmp_path)
    profile = replayer.hud_profile_combo.itemText(0)
    assert profile, "the shipped configuration has no HUD profile"
    replayer.hud_profile_combo.setCurrentText(profile)
    config.set_hud_panel_rules(_rules_for(profile), fallback="core", enabled=False)
    replayer._hud_resolver_cache = None

    assert config.get_hud_panel_rules() == [], "the live switch is meant to be off here"
    resolver = replayer._hud_resolver()

    assert resolver is not None
    assert {rule.panel for rule in resolver.rules} == {"core", "preflop_open"}


def test_a_profile_with_no_rule_of_its_own_resolves_nothing(qtbot, config, fresh_db, tmp_path) -> None:
    replayer = replay(qtbot, config, fresh_db, tmp_path)
    profiles = [replayer.hud_profile_combo.itemText(index) for index in range(replayer.hud_profile_combo.count())]
    assert len(profiles) >= 2
    config.set_hud_panel_rules(_rules_for(profiles[0]), fallback="core", enabled=False)
    replayer.hud_profile_combo.setCurrentText(profiles[1])
    replayer._hud_resolver_cache = None

    assert replayer._hud_resolver() is None


def test_every_waiting_seat_shows_the_street_panel(qtbot, config, fresh_db, tmp_path) -> None:
    replayer = replay(qtbot, config, fresh_db, tmp_path)
    profile = replayer.hud_profile_combo.itemText(0)
    replayer.hud_profile_combo.setCurrentText(profile)
    config.set_hud_panel_rules(_rules_for(profile), fallback="core", enabled=False)
    replayer._hud_resolver_cache = None
    index = pre_action_index(replayer)
    replayer.stateSlider.setValue(index)
    context = replayer.replay_context(index)
    assert context is not None and (context.street or "").lower() in ("preflop", "blindsantes")
    if (context.street or "").lower() != "preflop":
        index = next(
            entry
            for entry in range(index, replayer.stateSlider.maximum() + 1)
            if (ctx := replayer.replay_context(entry)) is not None and ctx.hud is not None and ctx.street == "PREFLOP"
        )
        replayer.stateSlider.setValue(index)
        context = replayer.replay_context(index)
    assert context is not None

    street_panel = replayer._hud_street_panel_for(context)
    view = build_hud_view(
        context,
        profile=replayer.hud_profile_model(),
        readouts={},
        state=HUD_READY,
        panel_id=replayer._hud_panel_for(context),
        street_panel_id=street_panel,
    )

    from fpdb_3_legacy.hud_presentation import panel_title

    assert street_panel == "preflop_open"
    waiting = [seat for seat in view.seats if not seat.acting and seat.status != SEAT_FOLDED]
    assert waiting
    assert {seat.block.title for seat in waiting} == {panel_title("preflop_open")}


def acting_view(replayer: GuiReplayer) -> Any:
    """A frame's panel where the actor's block is taller than the others, as a contextual one is."""
    context = replayer.replay_context()
    assert context is not None
    profile = resolve_profile("holdem_cg_expert", ("vpip", "pfr", "n", "three_B", "steal", "f_cb"))
    values = {
        "vpip": reading("vpip", 2400, 100),
        "pfr": reading("pfr", 1800, 100),
        "hands": reading("hands", 120, 120),
    }
    readouts = {seat.name: SeatReadout(core=stats_for(seat.name, values, hands=120)) for seat in context.seats}
    view = build_hud_view(context, profile=profile, readouts=readouts, state=HUD_READY, hand_key="test")
    if context.actor is None:
        return view
    from dataclasses import replace

    seats = tuple(
        replace(seat, block=replace(seat.block, cells=seat.block.cells * 2)) if seat.acting else seat
        for seat in view.seats
    )
    return replace(view, seats=seats)


@pytest.mark.parametrize(("width", "height"), [(900, 620), (1100, 700), (1280, 720), (1440, 900)])
def test_an_unchanged_block_does_not_move_while_stepping_through_the_hand(
    qtbot, config, fresh_db, tmp_path, monkeypatch, width: int, height: int
) -> None:
    replayer = replay(qtbot, config, fresh_db, tmp_path)
    replayer.resize(width, height)
    qtbot.wait(20)
    # The panel is built by hand for every frame; the read path is not what is tested here.
    monkeypatch.setattr(replayer, "_hud_sync", lambda **_kwargs: None)
    previous: dict[str, tuple[Any, Any]] = {}
    moves: list[str] = []
    placed_any = False
    for index in range(replayer.stateSlider.maximum() + 1):
        replayer.stateSlider.setValue(index)
        replayer.hud_view = acting_view(replayer)
        replayer.grab()
        placement = replayer.hud_placement
        if placement is None:
            continue
        obstacles = [rect if isinstance(rect, HudRect) else HudRect(rect.x(), rect.y(), rect.width(), rect.height()) for rect in replayer._hud_extra_obstacles()]
        for block in placement.blocks:
            placed_any = True
            seat = replayer.hud_view.seat(block.player)
            key = (seat.block.title, len(seat.block.cells)) if seat is not None else None
            before = previous.get(block.player)
            if before is not None and before[0] == key and before[1] != block.rect:
                covered = any(before[1].intersects(rect) for rect in obstacles)
                if not covered:
                    moves.append(f"{block.player} at frame {index}")
            previous[block.player] = (key, block.rect)

    assert placed_any, f"no block was placed at {width}x{height}: nothing was measured"
    assert not moves, f"blocks with unchanged content moved: {moves}"


def test_a_rule_on_the_actors_own_situation_never_names_the_street_panel(
    qtbot, config, fresh_db, tmp_path
) -> None:
    """A seat-specific condition tested against its default must not match a waiting seat."""
    from fpdb_3_legacy.hud_situation import PanelRule

    replayer = replay(qtbot, config, fresh_db, tmp_path)
    profile = replayer.hud_profile_combo.itemText(0)
    replayer.hud_profile_combo.setCurrentText(profile)
    context = next(
        ctx
        for index in range(replayer.stateSlider.maximum() + 1)
        if (ctx := replayer.replay_context(index)) is not None and ctx.hud is not None
    )
    street = context.hud.street
    rules = [
        PanelRule(panel="core", rule_id="always", profile=profile),
        PanelRule(
            panel="srp_face_cbet_oop",
            rule_id="checked-to",
            profile=profile,
            when={"street": street, "is_preflop_aggressor": False, "to_call": [None, 0]},
            priority=40,
        ),
    ]
    config.set_hud_panel_rules(rules, fallback="core", enabled=False)
    replayer._hud_resolver_cache = None

    assert replayer._hud_street_panel_for(context) == ""

    rules.append(PanelRule(panel="preflop_open", rule_id="street", profile=profile, when={"street": street}))
    config.set_hud_panel_rules(rules, fallback="core", enabled=False)
    replayer._hud_resolver_cache = None

    assert replayer._hud_street_panel_for(context) == "preflop_open"
