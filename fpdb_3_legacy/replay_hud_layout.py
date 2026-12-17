"""Where the dynamic replay HUD's blocks go (#986).

The panel's geometry, kept apart from what it says: a rectangle in the canvas's
own logical pixels, the size a block needs, the space a seat offers, and the
placement that turns those into positions -- beside the seat first, then around
it, then in its one-line form, then in the inspector.

Nothing here draws or reads: :mod:`fpdb_3_legacy.replay_hud_model` builds the
view, :class:`fpdb_3_legacy.GuiReplayer.GuiReplayer` hands it the layout of the
frame on screen and paints what comes back.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

# -- geometry ----------------------------------------------------------------

#: The space left between a block and the seat or block it sits against.
HUD_BLOCK_GAP: Final = 6.0
#: The space a block keeps from the canvas edges.
HUD_CANVAS_MARGIN: Final = 6.0
#: Above this share of seats that fit nowhere, the panel moves to the inspector
#: whole rather than showing a handful of blocks and a list of the others.
HUD_INSPECTOR_FRACTION: Final = 0.5


@dataclass(frozen=True)
class HudRect:
    """A rectangle in the canvas's own logical pixels."""

    x: float
    y: float
    width: float
    height: float

    @property
    def right(self) -> float:
        """The right edge, exclusive."""
        return self.x + self.width

    @property
    def bottom(self) -> float:
        """The bottom edge, exclusive."""
        return self.y + self.height

    @property
    def center_x(self) -> float:
        """The horizontal middle."""
        return self.x + self.width / 2

    @property
    def center_y(self) -> float:
        """The vertical middle."""
        return self.y + self.height / 2

    def intersects(self, other: HudRect) -> bool:
        """Whether two rectangles share a pixel."""
        return self.x < other.right and other.x < self.right and self.y < other.bottom and other.y < self.bottom

    def inflated(self, pad: float) -> HudRect:
        """The same rectangle grown by ``pad`` on every side."""
        return HudRect(self.x - pad, self.y - pad, self.width + pad * 2, self.height + pad * 2)

    def as_dict(self) -> dict[str, float]:
        """The rectangle as data, for a test or a log line."""
        return {
            "x": round(self.x, 1),
            "y": round(self.y, 1),
            "width": round(self.width, 1),
            "height": round(self.height, 1),
        }


@dataclass(frozen=True)
class BlockSize:
    """How much room one block needs, measured from its text by the painter."""

    width: float
    height: float
    #: The height of the one-line form: its title and its sample, nothing else.
    compact_height: float


@dataclass(frozen=True)
class SeatSlot:
    """Where a seat already draws: the geometry a block must not cover."""

    player: str
    panel: HudRect
    cards: HudRect
    #: True when the seat sits in the lower half of the table, so its block
    #: prefers the room below it; the reverse above.
    below_table_centre: bool = False
    #: True when the seat sits on the right of the table.
    right_of_table_centre: bool = False

    @property
    def obstacles(self) -> tuple[HudRect, HudRect]:
        """The two rectangles this seat already occupies."""
        return (self.panel, self.cards)

    @property
    def top(self) -> float:
        """The highest edge of the seat, cards included."""
        return min(self.panel.y, self.cards.y)

    @property
    def bottom(self) -> float:
        """The lowest edge of the seat, cards included."""
        return max(self.panel.bottom, self.cards.bottom)


@dataclass(frozen=True)
class PlacedBlock:
    """One block, where it goes and in which form."""

    player: str
    rect: HudRect
    compact: bool
    #: Which of the seat's candidate places it took (:func:`_candidates` order):
    #: what the next frame tries first, so a block keeps its side of the seat.
    anchor: int = 0

    def as_dict(self) -> dict[str, Any]:
        """The placement as data."""
        return {"player": self.player, "compact": self.compact, "anchor": self.anchor, **self.rect.as_dict()}


@dataclass(frozen=True)
class Placement:
    """Where every block of one frame goes, and what could not be placed.

    ``in_inspector`` names the seats whose block had no room; ``inspector_only``
    says the panel is in the inspector and nowhere else, which is what a crowded
    nine-max table gets instead of a mosaic of half-covered blocks.
    """

    blocks: tuple[PlacedBlock, ...] = ()
    in_inspector: tuple[str, ...] = ()
    inspector_only: bool = False

    @property
    def compact_count(self) -> int:
        """How many blocks had to fall back to their one-line form."""
        return sum(1 for block in self.blocks if block.compact)

    def block_for(self, player: str) -> PlacedBlock | None:
        """The block of one seat, if it is on the table."""
        return next((block for block in self.blocks if block.player == player), None)


def place_blocks(
    slots: Sequence[SeatSlot],
    sizes: Mapping[str, BlockSize],
    *,
    canvas: HudRect,
    obstacles: Iterable[HudRect] = (),
    gap: float = HUD_BLOCK_GAP,
    margin: float = HUD_CANVAS_MARGIN,
    reserved_top: float = 0.0,
    inspector_fraction: float = HUD_INSPECTOR_FRACTION,
    previous: Placement | None = None,
) -> Placement:
    """Lay the blocks around their seats, or say where they could not go.

    Four anchors per seat are tried in order -- beyond the seat (away from the
    table), then above it and below it -- first at full height and then in the
    one-line form. A candidate must stay inside the canvas, below
    ``reserved_top`` (the hand's own header) and clear of everything already
    drawn or placed: the felt, the board, the pot, the cards and the other
    seats, so a block never covers what it describes.

    A seat that fits nowhere is reported in :attr:`Placement.in_inspector`; when
    that happens to more than ``inspector_fraction`` of the seats, the whole
    panel goes to the inspector and ``inspector_only`` says so.

    ``previous`` is the placement of the frame before, on the same canvas: a
    block it placed keeps that anchor and form while they still fit -- the same
    rectangle when its size has not changed -- so stepping through a hand does
    not make a block whose content is unchanged jump around its seat (#986).
    Those blocks are placed first -- the ones whose size did not change before
    the ones that grew or shrank, so the actor's block yields to its unchanged
    neighbours rather than pushing them -- and a seat placed earlier in the
    greedy order cannot take a remembered place. A block whose place is now
    covered (a bet pill) falls back to the ordinary search.
    """
    bounds = HudRect(canvas.x, canvas.y, canvas.width, canvas.height)
    # The canvas edges are a membership test (``_inside``), not an obstacle: a box
    # that must not intersect the canvas would reject every placement.
    taken: list[HudRect] = [rect.inflated(gap / 2) for rect in obstacles]
    for slot in slots:
        taken.extend(rect.inflated(gap / 2) for rect in slot.obstacles)
    kept: dict[str, PlacedBlock] = {}
    remembered = [
        (slot, size, before)
        for slot in slots
        if (size := sizes.get(slot.player)) is not None
        and (before := previous.block_for(slot.player) if previous is not None else None) is not None
    ]
    remembered.sort(key=lambda item: not _same_size(item[2], item[1]))
    for slot, size, before in remembered:
        block = _remembered_fit(
            slot, size, before, taken, bounds=bounds, gap=gap, margin=margin, reserved_top=reserved_top
        )
        if block is not None:
            kept[slot.player] = block
            taken.append(block.rect.inflated(gap / 2))
    placed: list[PlacedBlock] = []
    missing: list[str] = []
    for slot in slots:
        size = sizes.get(slot.player)
        if size is None:
            continue
        block = kept.get(slot.player) or _first_fit(
            slot, size, taken, bounds=bounds, gap=gap, margin=margin, reserved_top=reserved_top
        )
        if block is None:
            missing.append(slot.player)
            continue
        placed.append(block)
        if slot.player not in kept:
            taken.append(block.rect.inflated(gap / 2))
    if missing and len(missing) / len(slots) > inspector_fraction:
        return Placement(blocks=(), in_inspector=tuple(slot.player for slot in slots), inspector_only=True)
    return Placement(blocks=tuple(placed), in_inspector=tuple(missing))


def _candidates(slot: SeatSlot, width: float, height: float, gap: float) -> list[HudRect]:
    """The places a block of that size would go for this seat, best first.

    The first anchor is beside the seat's own name plate, on the side facing the
    table: that is the room a table always leaves empty, and it keeps the block
    next to the player it describes. The next two carry on around the seat --
    below a bottom seat and above a top one, then back toward the felt -- and the
    last one is the far side, outside the table, where a narrow window has no room.
    """
    panel = slot.panel
    left = panel.center_x - width / 2
    if slot.right_of_table_centre:
        toward_centre_x, away_x = panel.x - width - gap, panel.right + gap
    else:
        toward_centre_x, away_x = panel.right + gap, panel.x - width - gap
    below = HudRect(left, slot.bottom + gap, width, height)
    above = HudRect(left, slot.top - gap - height, width, height)
    # A seat in the table's lower half carries on below itself, an upper one above:
    # the space that leaves the felt alone comes first.
    return [
        HudRect(toward_centre_x, panel.center_y - height / 2, width, height),
        *((below, above) if slot.below_table_centre else (above, below)),
        HudRect(away_x, panel.center_y - height / 2, width, height),
    ]


def _first_fit(
    slot: SeatSlot,
    size: BlockSize,
    taken: Sequence[HudRect],
    *,
    bounds: HudRect,
    gap: float,
    margin: float,
    reserved_top: float,
) -> PlacedBlock | None:
    """The first candidate of ``slot`` that is on screen and clear of everything."""
    for compact, height in ((False, size.height), (True, size.compact_height)):
        for anchor, candidate in enumerate(_candidates(slot, size.width, height, gap)):
            if _free(candidate, taken, bounds=bounds, margin=margin, reserved_top=reserved_top):
                return PlacedBlock(slot.player, candidate, compact, anchor)
    return None


def _remembered_fit(  # pylint: disable=too-many-arguments  # one search needs its whole setting
    slot: SeatSlot,
    size: BlockSize,
    before: PlacedBlock,
    taken: Sequence[HudRect],
    *,
    bounds: HudRect,
    gap: float,
    margin: float,
    reserved_top: float,
) -> PlacedBlock | None:
    """The block at the anchor and in the form it had last frame, if that place is still free.

    A compact block stays compact for as long as it stays put: growing back
    would move it as surely as a change of anchor. The hand after starts afresh.
    """
    height = size.compact_height if before.compact else size.height
    candidates = _candidates(slot, size.width, height, gap)
    if not 0 <= before.anchor < len(candidates):
        return None
    candidate = candidates[before.anchor]
    if _free(candidate, taken, bounds=bounds, margin=margin, reserved_top=reserved_top):
        return PlacedBlock(slot.player, candidate, before.compact, before.anchor)
    return None


def _same_size(before: PlacedBlock, size: BlockSize) -> bool:
    """Whether a block measures what it measured last frame, in the form it had."""
    height = size.compact_height if before.compact else size.height
    return before.rect.width == size.width and before.rect.height == height


def _free(rect: HudRect, taken: Sequence[HudRect], *, bounds: HudRect, margin: float, reserved_top: float) -> bool:
    """Whether a candidate is on screen and covers nothing already there."""
    return _inside(rect, bounds, margin=margin, reserved_top=reserved_top) and not any(
        rect.intersects(other) for other in taken
    )


def _inside(rect: HudRect, bounds: HudRect, *, margin: float, reserved_top: float) -> bool:
    """Whether a rectangle stays inside the canvas, clear of its header and edges."""
    return (
        rect.x >= bounds.x + margin
        and rect.right <= bounds.right - margin
        and rect.y >= bounds.y + max(margin, reserved_top)
        and rect.bottom <= bounds.bottom - margin
    )




# -- the replayer's geometry, as the model's own -----------------------------


def placement_slots(layout: Any) -> tuple[SeatSlot, ...]:
    """The seats of a ``GuiReplayer.ReplayLayout`` as placement slots.

    This is the only place the model reads the replayer's layout, and it copies
    numbers rather than rules: the panel and cards rectangles the layout already
    computed (#872), and which side of the felt the seat sits on, which decides
    where its block prefers to go.
    """
    center = layout.table_rect.center()
    table_x, table_y = float(center.x()), float(center.y())
    slots: list[SeatSlot] = []
    for player, seat in layout.seats.items():
        panel = as_rect(seat.panel_rect)
        slots.append(
            SeatSlot(
                player=player,
                panel=panel,
                cards=as_rect(seat.cards_rect),
                below_table_centre=panel.center_y > table_y,
                right_of_table_centre=panel.center_x > table_x,
            )
        )
    return tuple(slots)


def as_rect(rect: Any) -> HudRect:
    """A Qt rectangle as the model's own, without the model importing Qt."""
    return HudRect(float(rect.x()), float(rect.y()), float(rect.width()), float(rect.height()))


def layout_obstacles(layout: Any, extra: Iterable[Any] = ()) -> tuple[HudRect, ...]:
    """The rectangles a block must leave alone: the board, the pot, the bets.

    The felt itself is not one: it is the background a block sits on, and its
    bounding box is far larger than the ellipse -- excluding it would push every
    block to the inspector while the seats' own corners stay empty. What must not
    be covered is what carries information: the board, the pot and the amounts.
    ``extra`` carries whatever the frame itself placed -- the board run rects,
    the money pills, the pot -- as Qt rectangles or as :class:`HudRect` already.
    An empty rectangle is dropped: it marks something the frame does not draw.
    """
    obstacles = [as_rect(layout.board_rect), as_rect(layout.pot_rect)]
    obstacles.extend(rect if isinstance(rect, HudRect) else as_rect(rect) for rect in extra)
    return tuple(rect for rect in obstacles if rect.width > 0 and rect.height > 0)
