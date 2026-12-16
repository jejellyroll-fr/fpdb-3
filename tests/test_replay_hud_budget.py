"""What the dynamic replay HUD costs per frame (#986): the budgets, and why they are these.

The panel is rebuilt on every step, in the window's thread, and painted on top of
a table that already paints cards, chips and money. What it must never do is
reach the database there: a read is a worker's job and lands as data
(:mod:`fpdb_3_legacy.replay_hud_reader`). What is left on the frame path is
building the view model and placing its blocks, so those are the two budgets.

Wall-clock budgets are advisory and run on demand (``pytest -m perf``), like
every other ``perf`` test here: a CI runner sharing its cores measures the
machine, not the code. The measured baseline is in
``docs/replay-dynamic-hud.md``.
"""

from __future__ import annotations

import statistics
import time
from math import cos, pi, sin
from typing import Any

import pytest

from fpdb_3_legacy.replay_hud_model import (
    BlockSize,
    HudRect,
    SeatReadout,
    SeatSlot,
    build_hud_view,
    layout_obstacles,
    place_blocks,
)
from tests.helpers.replay_hud import profile as hud_profile
from tests.helpers.replay_hud import reading, stats_for

pytestmark = pytest.mark.perf

#: Nine seats is the worst table a replayer draws, so it is the case measured.
SEATS = 9
#: Builds per measurement: enough for a median that is not one scheduler hiccup.
REPEATS = 200
#: One frame of the panel: the view model from a finished read, and its placement.
VIEW_BUDGET_MS = 4.0
PLACEMENT_BUDGET_MS = 2.0
#: A seek that lands in the service's cache must not be slower than a repaint.
CACHE_HIT_BUDGET_MS = 0.5


def context_of(seats: int = SEATS) -> Any:
    """A frame as #984 hands it over: the acting seat's spot and the table around it."""

    from fpdb_3_legacy.replay_context import (
        PHASE_PRE_ACTION,
        SEAT_ACTOR,
        SEAT_FOLDED,
        SEAT_IN_HAND,
        NextAction,
        ReplayContext,
        SeatContext,
    )

    players = [f"Player{index + 1}" for index in range(seats)]
    seat_contexts = tuple(
        SeatContext(
            name=name,
            seat=index,
            position=index,
            is_hero=index == 0,
            status=SEAT_ACTOR if index == 1 else (SEAT_FOLDED if index == seats - 1 else SEAT_IN_HAND),
            stack=10_000,
            committed=100,
        )
        for index, name in enumerate(players)
    )
    from fpdb_3_legacy.hud_situation import HudSituationContext

    return ReplayContext(
        version=1,
        db_hand_id=1,
        site_hand_no="1",
        frame_index=4,
        phase=PHASE_PRE_ACTION,
        street="FLOP",
        actions_applied=3,
        last_action=None,
        next_action=NextAction(4, "FLOP", 1, 1, players[1], 1, "decision"),
        board=(("FLOP", ("Ah", "Kd", "7c")),),
        pot=900,
        seats=seat_contexts,
        history=(),
        decision=None,
        hud=HudSituationContext(street="flop", position="BB"),
        diagnostics=(),
    )


def readouts_of(seats: int = SEATS) -> dict[str, SeatReadout]:
    """What a finished read of that table holds, for every seat."""
    return {
        f"Player{index + 1}": SeatReadout(
            core=stats_for(
                f"Player{index + 1}",
                {"vpip": reading("vpip", 2400, 100), "pfr": reading("pfr", 1800, 100), "hands": reading("hands", 120, 120)},
            )
        )
        for index in range(seats)
    }


def slots_of(seats: int = SEATS, width: float = 1280.0, height: float = 720.0) -> list[SeatSlot]:
    """The seats around the felt, as ``GuiReplayer.ReplayLayout`` places them."""
    slots: list[SeatSlot] = []
    for index in range(seats):
        angle = pi / 2 + 2 * pi * index / seats
        center_x = width / 2 + cos(angle) * width * 0.3
        center_y = height / 2 + sin(angle) * height * 0.3
        slots.append(
            SeatSlot(
                player=f"Player{index + 1}",
                panel=HudRect(center_x - 92, center_y + 24, 184, 50),
                cards=HudRect(center_x - 70, center_y - 90, 140, 90),
                below_table_centre=center_y > height / 2,
                right_of_table_centre=center_x > width / 2,
            )
        )
    return slots


def measure(action: Any, repeats: int = REPEATS) -> float:
    """The median wall clock of ``action``, in milliseconds."""
    samples: list[float] = []
    for _ in range(repeats):
        started = time.perf_counter()
        action()
        samples.append((time.perf_counter() - started) * 1000.0)
    return statistics.median(samples)


def test_building_one_frame_of_nine_seats_stays_inside_its_budget() -> None:
    context = context_of()
    profiles = hud_profile(names=("vpip", "pfr", "n", "ffbet1"))
    readouts = readouts_of()

    elapsed = measure(lambda: build_hud_view(context, profile=profiles, readouts=readouts, panel_id="srp_cbet_ip"))

    assert elapsed < VIEW_BUDGET_MS, f"{elapsed:.2f} ms per frame for nine seats"


def test_placing_nine_blocks_stays_inside_its_budget() -> None:
    slots = slots_of()
    sizes = {slot.player: BlockSize(140, 82, 24) for slot in slots}
    canvas = HudRect(0, 0, 1280, 720)
    obstacles = layout_obstacles(
        type(
            "Layout",
            (),
            {
                "table_rect": type("R", (), {"x": lambda _s: 170.0, "y": lambda _s: 200.0, "width": lambda _s: 940.0, "height": lambda _s: 320.0})(),
                "board_rect": type("R", (), {"x": lambda _s: 500.0, "y": lambda _s: 320.0, "width": lambda _s: 280.0, "height": lambda _s: 70.0})(),
                "pot_rect": type("R", (), {"x": lambda _s: 580.0, "y": lambda _s: 420.0, "width": lambda _s: 120.0, "height": lambda _s: 24.0})(),
            },
        )()
    )

    elapsed = measure(lambda: place_blocks(slots, sizes, canvas=canvas, obstacles=obstacles, reserved_top=92))

    assert elapsed < PLACEMENT_BUDGET_MS, f"{elapsed:.2f} ms to place nine blocks"


def test_a_frame_asked_for_twice_is_free_on_the_read_side() -> None:
    """The service answers a repeated population from memory, without a round trip."""
    from fpdb_3_legacy.replay_hud_reader import ReplayHudService

    class Provider:
        calls = 0
        asked_for: list[Any] = []

        def stats_for_seats(self, _db: Any, specs: list[Any], *, names: Any = None) -> dict[str, Any]:
            Provider.calls += 1
            Provider.asked_for.append(names)
            return {spec.player: stats_for(spec.player, {"vpip": reading("vpip", 2400, 100)}) for spec in specs}

    service = ReplayHudService(None, db_factory=lambda _config: object(), provider_factory=Provider)
    from tests.helpers.replay_hud import spec_for

    spec = spec_for("Hero")
    service.begin("hand:1", "profile")
    held = stats_for("Hero", {"vpip": reading("vpip", 2400, 100)})
    service._store.keep("hand:1", "profile", spec.key(), held)  # the value a read already answered

    elapsed = measure(lambda: service.readout(spec), repeats=2000)

    assert service.readout(spec) is not None
    assert elapsed < CACHE_HIT_BUDGET_MS, f"{elapsed:.3f} ms for a cached population"
    service.stop()
