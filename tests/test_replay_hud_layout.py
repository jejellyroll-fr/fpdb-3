"""Where the HUD's windows go on the replayer's table."""

from __future__ import annotations

from itertools import combinations

import pytest

from fpdb_3_legacy.GuiReplayer import HEADER_HEIGHT, build_replay_layout
from fpdb_3_legacy.replay_hud_layout import HudBlock, HudRect, SeatSlot, layout_obstacles, place_blocks, placement_slots

CANVAS = HudRect(0, 0, 1402, 872)


def table(players: int, canvas: HudRect = CANVAS):
    names = [f"p{index}" for index in range(players)]
    return build_replay_layout(
        int(canvas.width), int(canvas.height), names, names[0], "omahahi", timeline=False, reserved_bottom=12
    )


def place(layout, blocks, canvas=CANVAS, previous=None):
    return place_blocks(
        placement_slots(layout),
        blocks,
        canvas=canvas,
        obstacles=layout_obstacles(layout),
        reserved_top=HEADER_HEIGHT,
        previous=previous,
    )


@pytest.mark.parametrize("players", range(2, 10))
def test_every_window_has_a_place_that_covers_nothing(players: int) -> None:
    layout = table(players)
    blocks = [HudBlock(name, name, 220, 87) for name in layout.seats]

    placed = place(layout, blocks)

    assert set(placed) == set(layout.seats)
    drawn = [*layout_obstacles(layout), *(rect for slot in placement_slots(layout) for rect in slot.obstacles)]
    for name, rect in placed.items():
        assert rect.clamped(CANVAS) == rect, f"{name} leaves the canvas"
        assert rect.y >= HEADER_HEIGHT
        assert not any(rect.intersects(other) for other in drawn), name
    assert not any(one.intersects(other) for one, other in combinations(placed.values(), 2))


def test_a_window_is_never_dropped_when_there_is_no_room() -> None:
    canvas = HudRect(0, 0, 560, 420)
    layout = table(10, canvas)
    blocks = [HudBlock((name, part), name, 200, 80) for name in layout.seats for part in range(2)]

    placed = place(layout, blocks, canvas)

    assert set(placed) == {block.key for block in blocks}
    assert all(rect.clamped(canvas) == rect for rect in placed.values())


def test_a_new_window_at_one_seat_moves_no_other() -> None:
    layout = table(6)
    cores = [HudBlock((name, 0), name, 150, 84) for name in layout.seats]
    before = place(layout, cores)

    for name in layout.seats:
        after = place(layout, [*cores, HudBlock((name, 1), name, 220, 100)], previous=before)
        assert {key: after[key] for key in before} == before


def test_a_seats_second_window_goes_against_the_first() -> None:
    layout = table(2)
    name = next(iter(layout.seats))

    placed = place(layout, [HudBlock((name, 0), name, 150, 80), HudBlock((name, 1), name, 150, 80)])

    first, second = placed[(name, 0)], placed[(name, 1)]
    assert second.x == first.x
    assert 0 < min(abs(second.y - first.bottom), abs(first.y - second.bottom)) <= 10


def test_a_hand_wider_than_the_name_plate_is_cleared() -> None:
    slot = SeatSlot("alice", panel=HudRect(600, 100, 184, 50), cards=HudRect(580, 156, 224, 90))

    rect = place_blocks([slot], [HudBlock("a", "alice", 170, 87)], canvas=CANVAS, reserved_top=90)["a"]

    assert not any(rect.intersects(other) for other in slot.obstacles)


def test_a_block_whose_player_is_not_drawn_is_left_out() -> None:
    assert place(table(2), [HudBlock("a", "nobody", 10, 10)]) == {}
