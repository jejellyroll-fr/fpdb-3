"""Geometry contracts for logical-pixel OFC scenes."""

import pytest

from fpdb_3_legacy.ofc_scene_layout import layout_ofc_scene


def inside(inner, outer):
    return (
        inner.x >= outer.x - 1e-6
        and inner.y >= outer.y - 1e-6
        and inner.right <= outer.right + 1e-6
        and inner.bottom <= outer.bottom + 1e-6
    )


def overlaps(a, b):
    return a.x < b.right - 1e-6 and b.x < a.right - 1e-6 and a.y < b.bottom - 1e-6 and b.y < a.bottom - 1e-6


@pytest.mark.parametrize("size", [(1600, 900), (1100, 700), (760, 760), (640, 480)])
@pytest.mark.parametrize("players", [2, 3])
def test_scene_fits_without_overlap_and_keeps_all_slots(size, players):
    scene = layout_ofc_scene(*size, players, reserved_bottom=36, pending_count=5)
    assert scene.timeline_mode in {"side", "compact"}
    assert scene.timeline is not None
    assert len(scene.boards) == players
    assert len(scene.pending_cards) == 5
    assert inside(scene.timeline, scene.viewport)
    assert inside(scene.tray, scene.viewport)
    assert not overlaps(scene.timeline, scene.tray)
    for i, board in enumerate(scene.boards):
        assert inside(board.panel, scene.viewport)
        assert inside(board.name, board.panel)
        assert not overlaps(board.panel, scene.timeline)
        assert not overlaps(board.panel, scene.tray)
        assert [len(board.rows[row]) for row in ("top", "middle", "bottom")] == [3, 5, 5]
        for row in board.rows.values():
            assert all(inside(card, board.panel) for card in row)
        assert not overlaps(board.rows["middle"][0], board.rows["bottom"][0])
        assert all(not overlaps(board.panel, other.panel) for other in scene.boards[i + 1 :])


def test_half_screen_keeps_timeline_and_full_screen_uses_side():
    assert layout_ofc_scene(720, 700, 3).timeline_mode == "compact"
    assert layout_ofc_scene(1600, 900, 2).timeline_mode == "side"


@pytest.mark.parametrize("size", [(1600, 900), (1100, 700), (760, 760), (640, 480)])
@pytest.mark.parametrize("hero_index", [None, 0, 1, 2])
def test_three_players_form_a_triangle(size, hero_index):
    scene = layout_ofc_scene(*size, 3, hero_index=hero_index, pending_count=3)
    bottom_index = 1 if hero_index is None else hero_index
    bottom = scene.boards[bottom_index].panel
    left, right = sorted(
        (board.panel for i, board in enumerate(scene.boards) if i != bottom_index),
        key=lambda rect: rect.x,
    )
    assert left.y == pytest.approx(right.y)
    assert left.bottom < bottom.y and right.bottom < bottom.y
    assert left.right < right.x
    assert bottom.x + bottom.width / 2 == pytest.approx(scene.table.x + scene.table.width / 2)
    assert all(inside(board.panel, scene.table) for board in scene.boards)
    assert all(not overlaps(board.panel, scene.tray) for board in scene.boards)


def test_observer_has_no_synthetic_seat_and_tray_supports_fantasy_counts():
    scene = layout_ofc_scene(760, 760, 2, pending_count=17)
    assert len(scene.boards) == 2
    assert len(scene.pending_cards) == 17
    assert all(inside(card, scene.tray) for card in scene.pending_cards)
    assert all(not overlaps(a, b) for i, a in enumerate(scene.pending_cards) for b in scene.pending_cards[i + 1 :])


def test_timeline_can_be_disabled_and_invalid_sizes_are_rejected():
    assert layout_ofc_scene(800, 600, 0, timeline=False).timeline is None
    with pytest.raises(ValueError):
        layout_ofc_scene(0, 600, 2)
    with pytest.raises(ValueError):
        layout_ofc_scene(800, 600, 4)


@pytest.mark.parametrize("size", [(1600, 900), (640, 480)])
def test_unassigned_rows_are_separate_and_never_create_seats(size):
    scene = layout_ofc_scene(*size, 2, unassigned_sizes=(3, 5, 5, 3, 5, 5), pending_count=3)
    assert len(scene.boards) == 2
    loose = scene.unassigned
    assert inside(loose.panel, scene.viewport)
    assert inside(loose.label, loose.panel)
    assert [len(row) for row in loose.rows] == [3, 5, 5, 3, 5, 5]
    cards = [card for row in loose.rows for card in row]
    assert all(inside(card, loose.panel) for card in cards)
    assert all(not overlaps(a, b) for i, a in enumerate(cards) for b in cards[i + 1 :])
    assert all(not overlaps(loose.panel, board.panel) for board in scene.boards)
    assert not overlaps(loose.panel, scene.tray)


def test_nonfinite_sizes_and_invalid_loose_rows_are_refused():
    with pytest.raises(ValueError):
        layout_ofc_scene(float("nan"), 600, 2)
    with pytest.raises(ValueError):
        layout_ofc_scene(800, 600, 2, unassigned_sizes=(6,))
