"""Regression tests for the explicit, shape-aware replayer felt contour (#1110).

The playable felt contour is carried on the layout (:class:`FeltContour`) so seat
and chip geometry can be aligned to the felt that is actually visible. The
built-in table keeps its long-standing elliptical ring; a skin that supplies the
felt declares its artwork's shape and the ring follows it. These tests pin the
contour, its containment, the shape-aware ring, and the retained built-in
geometry. On the pre-#1110 base they fail: the layout carried no contour, the
ring ignored the artwork shape, and skins declared no shape.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from PySide6.QtCore import QPointF, QRectF

from fpdb_3_legacy.GuiReplayer import (
    FELT_INSET_X,
    FELT_INSET_Y,
    SKIN_RING_FRACTION,
    build_replay_layout,
    seat_anchors,
    seat_overlap,
)
from fpdb_3_legacy.replay_felt import ELLIPSE, STADIUM, FeltContour
from fpdb_3_legacy.replay_skin_renderer import ReplaySkin

_STADIUM_FELT_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 620">'
    '<rect x="0" y="0" width="1200" height="620" rx="310" ry="310" fill="#1f6f3a"/></svg>'
)


def _contour(width: float = 200.0, height: float = 100.0, shape: str = ELLIPSE) -> FeltContour:
    return FeltContour(QRectF(0, 0, width, height), shape)


def test_unknown_shape_is_rejected() -> None:
    with pytest.raises(ValueError):
        FeltContour(QRectF(0, 0, 10, 10), "hexagon")


def test_ellipse_containment() -> None:
    contour = _contour(shape=ELLIPSE)
    assert contour.contains_point(QPointF(100, 50))  # centre
    assert contour.contains_point(QPointF(100, 0))  # top midpoint, on the boundary
    assert not contour.contains_point(QPointF(0, 0))  # corner is outside an ellipse
    assert not contour.contains_point(QPointF(200, 100))
    assert not contour.contains_point(QPointF(100, 51 + 50))  # just past the bottom


def test_stadium_containment_differs_from_ellipse() -> None:
    ellipse = _contour(shape=ELLIPSE)
    stadium = _contour(shape=STADIUM)
    # The stadium's flat top edge reaches the bounding box where the ellipse has
    # already curved away, so a point just under the top edge and off-centre lies
    # inside the stadium but outside the ellipse. (For this wide rectangle the
    # stadium strictly contains the inscribed ellipse.)
    shoulder = QPointF(140, 2)
    assert stadium.contains_point(shoulder)
    assert not ellipse.contains_point(shoulder)
    # Both contain the centre and reject the bounding-box corner.
    assert stadium.contains_point(QPointF(100, 50))
    assert ellipse.contains_point(QPointF(100, 50))
    assert not stadium.contains_point(QPointF(1, 1))
    assert not ellipse.contains_point(QPointF(1, 1))


def test_contains_rect_requires_every_corner() -> None:
    contour = _contour(shape=ELLIPSE)
    assert contour.contains_rect(QRectF(90, 45, 20, 10))
    assert not contour.contains_rect(QRectF(0, 0, 200, 100))


def test_ellipse_ring_point_is_the_classic_formula() -> None:
    contour = _contour(width=400, height=200, shape=ELLIPSE)
    point = contour.ring_point(0.0, 1.0, 120.0, 80.0)
    assert point.x() == pytest.approx(200.0)
    assert point.y() == pytest.approx(100.0 + 80.0)


def test_stadium_ring_point_follows_the_boundary() -> None:
    contour = _contour(width=400, height=200, shape=STADIUM)
    # A side anchor reaches the rounded end; a diagonal anchor meets the straight
    # top edge sooner than the ellipse ring would, so it sits nearer the centre.
    side = contour.ring_point(1.0, 0.0, 200.0, 100.0)
    diagonal = contour.ring_point(math.cos(math.pi / 4), -math.sin(math.pi / 4), 200.0, 100.0)
    assert contour.contains_point(side)
    assert contour.contains_point(diagonal)
    ellipse_diagonal = _contour(width=400, height=200, shape=ELLIPSE).ring_point(
        math.cos(math.pi / 4), -math.sin(math.pi / 4), 200.0, 100.0
    )
    assert (diagonal - ellipse_diagonal).manhattanLength() > 1.0


def test_builtin_layout_carries_the_inset_ellipse_contour() -> None:
    layout = build_replay_layout(1280, 800, [f"p{i}" for i in range(6)], hero_name="p0")
    expected = layout.table_rect.adjusted(FELT_INSET_X, FELT_INSET_Y, -FELT_INSET_X, -FELT_INSET_Y)
    assert layout.felt_shape == ELLIPSE
    assert layout.felt_rect == expected


def test_builtin_ring_is_retained_unchanged() -> None:
    """The no-skin ring keeps the long-standing 0.56/0.62 multipliers (#1110)."""
    layout = build_replay_layout(1280, 800, [f"p{i}" for i in range(6)], hero_name="p0")
    table = layout.table_rect
    anchors = seat_anchors(6)
    for index, name in enumerate([f"p{i}" for i in range(6)]):
        anchor = anchors[index]
        seat = layout.seats[name]
        assert seat.center.x() == pytest.approx(table.center().x() + anchor.x * table.width() * 0.56)
        assert seat.center.y() == pytest.approx(table.center().y() + anchor.y * table.height() * 0.62)


def test_skin_felt_fills_the_table_rect() -> None:
    layout = build_replay_layout(1280, 800, [f"p{i}" for i in range(6)], hero_name="p0", skin_felt=True)
    assert layout.felt_rect == layout.table_rect


def test_stadium_skin_seats_follow_the_stadium() -> None:
    players = [f"p{i}" for i in range(6)]
    stadium = build_replay_layout(1280, 800, players, hero_name="p0", felt_shape=STADIUM, skin_felt=True)
    ellipse = build_replay_layout(1280, 800, players, hero_name="p0", felt_shape=ELLIPSE, skin_felt=True)
    assert stadium.felt_shape == STADIUM
    contour = FeltContour(stadium.felt_rect, stadium.felt_shape)
    for seat in stadium.seats.values():
        assert contour.contains_point(seat.center)
    # The shape is honoured: the two rings place at least one seat differently.
    assert any((stadium.seats[name].center - ellipse.seats[name].center).manhattanLength() > 0.5 for name in players)


def test_stadium_layout_keeps_seats_non_overlapping_with_their_own_cards() -> None:
    layout = build_replay_layout(
        1600, 900, [f"p{i}" for i in range(6)], hero_name="p0", felt_shape=STADIUM, skin_felt=True
    )
    control_top = 900 - 175
    for seat in layout.seats.values():
        assert not seat.panel_rect.intersects(seat.cards_rect)
        assert seat.panel_rect.bottom() <= control_top
        assert seat.cards_rect.bottom() <= control_top


#: The window sizes and seat counts measured in #1244, the smallest supported window among them.
DENSE_CASES = [
    (1600, 900, 2),
    (1600, 900, 6),
    (1600, 900, 9),
    (1600, 900, 10),
    (1366, 768, 9),
    (1280, 800, 6),
    (1024, 640, 10),
]


def _seats(layout) -> list[tuple[QRectF, QRectF]]:
    return [(seat.panel_rect, seat.cards_rect) for seat in layout.seats.values()]


def _skin_layout(width: int, height: int, seats: int, shape: str = STADIUM, category: str = "holdem"):
    names = [f"p{i}" for i in range(seats)]
    return build_replay_layout(
        width, height, names, hero_name="p0", category=category, felt_shape=shape, skin_felt=True
    )


@pytest.mark.parametrize("category", ["holdem", "omahahi"])
@pytest.mark.parametrize("shape", [STADIUM, ELLIPSE])
@pytest.mark.parametrize(("width", "height", "seats"), DENSE_CASES)
def test_no_seat_hides_another_on_a_skin(width: int, height: int, seats: int, shape: str, category: str) -> None:
    """A full table on the contour alone hid names, stacks and cards: the ring opens until it does not (#1110)."""
    layout = _skin_layout(width, height, seats, shape, category)

    assert seat_overlap(_seats(layout), (layout.board_rect, layout.pot_rect)) == 0


def _full_hands(layout, cards: int) -> list[tuple[QRectF, QRectF]]:
    """Every seat's panel, and its cards as they are drawn once *cards* have been dealt."""
    width = layout.card_width + (cards - 1) * layout.card_spacing
    return [
        (panel, QRectF(rect.center().x() - width / 2, rect.y(), width, rect.height())) for panel, rect in _seats(layout)
    ]


@pytest.mark.parametrize(
    ("category", "cards"), [("studhi", 7), ("studhilo", 7), ("razz", 7), ("5_studhi", 5), ("fusion", 4)]
)
@pytest.mark.parametrize(("shape", "skin"), [(ELLIPSE, False), (ELLIPSE, True), (STADIUM, True)])
@pytest.mark.parametrize(("width", "height", "seats"), [(1600, 900, 8), (1280, 800, 8), (1070, 900, 8), (1280, 800, 6)])
def test_a_hand_that_grows_has_its_place_from_the_start(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    width: int, height: int, seats: int, shape: str, skin: bool, category: str, cards: int
) -> None:
    """Stud deals three cards, then four more: only three had a place, and the next seat hid the rest (#1110)."""
    names = [f"p{i}" for i in range(seats)]
    layout = build_replay_layout(
        width, height, names, "p0", category, timeline=False, reserved_bottom=0, felt_shape=shape, skin_felt=skin
    )
    hands = _full_hands(layout, cards)

    assert seat_overlap(hands, (layout.board_rect, layout.pot_rect)) == 0
    for (_panel, hand), (_same, reserved) in zip(hands, _seats(layout), strict=True):
        assert 0 <= hand.left() and hand.right() <= width
        assert reserved.width() == pytest.approx(hand.width())


def test_seats_that_fit_stay_on_the_contour() -> None:
    layout = _skin_layout(1600, 900, 6)
    contour = FeltContour(layout.felt_rect, layout.felt_shape)
    rx = layout.felt_rect.width() / 2 * SKIN_RING_FRACTION
    ry = layout.felt_rect.height() / 2 * SKIN_RING_FRACTION

    for anchor, seat in zip(seat_anchors(6), layout.seats.values(), strict=True):
        assert seat.center == contour.ring_point(anchor.x, anchor.y, rx, ry)


def test_a_crowded_ring_opens_no_further_than_it_must() -> None:
    """Ten seats leave the contour, and stop before the built-in ring."""
    layout = _skin_layout(1600, 900, 10)
    builtin = build_replay_layout(1600, 900, [f"p{i}" for i in range(10)], hero_name="p0", category="holdem")

    contour = FeltContour(layout.felt_rect, layout.felt_shape)
    contained = sum(contour.contains_rect(seat.cards_rect) for seat in layout.seats.values())
    on_builtin_ring = sum(contour.contains_rect(seat.cards_rect) for seat in builtin.seats.values())
    assert contained > on_builtin_ring


@pytest.mark.parametrize("shape", [STADIUM, ELLIPSE])
@pytest.mark.parametrize("seats", [8, 9, 10])
def test_too_small_a_window_is_no_worse_than_the_builtin_table(seats: int, shape: str) -> None:
    """Where nothing fits, the arrangement that hides the least is kept; the built-in ring is one of them."""
    names = [f"p{i}" for i in range(seats)]
    skin = _skin_layout(500, 480, seats, shape)
    builtin = build_replay_layout(500, 480, names, hero_name="p0", category="holdem")
    middle = (builtin.board_rect, builtin.pot_rect)

    assert seat_overlap(_seats(skin), middle, 2) <= seat_overlap(_seats(builtin), middle, 2) + 1


def test_the_empty_corner_beside_the_cards_is_not_content() -> None:
    first = (QRectF(0, 40, 100, 20), QRectF(30, 0, 40, 38))
    second = (QRectF(110, 40, 100, 20), QRectF(75, 0, 40, 38))

    assert first[0].united(first[1]).intersects(second[0].united(second[1]))
    assert seat_overlap([first, second]) == 0
    assert seat_overlap([first, (QRectF(90, 40, 100, 20), second[1])]) == pytest.approx(200)


def _write_skin(folder: Path, felt_shape: str | None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "table_felt.svg").write_text(_STADIUM_FELT_SVG, encoding="utf-8")
    if felt_shape is not None:
        (folder / "skin.json").write_text(json.dumps({"felt_shape": felt_shape}), encoding="utf-8")
    return folder


def test_skin_declares_its_felt_shape(tmp_path: Path) -> None:
    skin = ReplaySkin.from_directory(_write_skin(tmp_path / "stadium", STADIUM))
    assert skin.felt_shape == STADIUM


def test_skin_without_metadata_defaults_to_ellipse(tmp_path: Path) -> None:
    skin = ReplaySkin.from_directory(_write_skin(tmp_path / "plain", None))
    assert skin.felt_shape == ELLIPSE


def test_skin_with_invalid_shape_falls_back_to_ellipse(tmp_path: Path) -> None:
    skin = ReplaySkin.from_directory(_write_skin(tmp_path / "bad", "hexagon"))
    assert skin.felt_shape == ELLIPSE
