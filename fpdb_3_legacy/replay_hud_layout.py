"""Where the HUD's windows go on the replayer's table.

At a poker client the HUD is laid out by hand, once, over a table the client
draws. The replayer draws its own table, with the seats wherever the window's
size puts them, so each seat's windows are placed beside the seat they describe:
clear of the cards, the names, the board, the pot and one another, at the size
the profile gives them.

Nothing here draws, reads, or knows Qt: :mod:`fpdb_3_legacy.replay_hud_windows`
hands it the sizes of the HUD's windows and moves them where it says.
"""

from __future__ import annotations

from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

#: The space left between a HUD window and what it sits against.
HUD_BLOCK_GAP: Final = 6.0
#: The space a window keeps from the canvas edges.
HUD_CANVAS_MARGIN: Final = 4.0

#: What a pixel covered costs when something has to be: text over another
#: window's text is worse than over a name, a card or the pot.
_COST_TABLE: Final = 1
_COST_HUD: Final = 2
#: How far from its seat a block may be and still be read as that player's.
_REACH: Final = 70.0
_SEARCH_STEP: Final = 8.0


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

    def overlap(self, other: HudRect) -> float:
        """The area two rectangles share, in square pixels."""
        width = min(self.right, other.right) - max(self.x, other.x)
        height = min(self.bottom, other.bottom) - max(self.y, other.y)
        return width * height if width > 0 and height > 0 else 0.0

    def intersects(self, other: HudRect) -> bool:
        """Whether two rectangles share a pixel."""
        return self.overlap(other) > 0

    def inflated(self, pad: float) -> HudRect:
        """The same rectangle grown by ``pad`` on every side."""
        return HudRect(self.x - pad, self.y - pad, self.width + pad * 2, self.height + pad * 2)

    def clamped(self, bounds: HudRect) -> HudRect:
        """The same rectangle moved inside ``bounds``; its top-left wins when it is too big."""
        return HudRect(
            max(bounds.x, min(self.x, bounds.right - self.width)),
            max(bounds.y, min(self.y, bounds.bottom - self.height)),
            self.width,
            self.height,
        )


@dataclass(frozen=True)
class SeatSlot:
    """Where a seat already draws: what its windows sit beside and must not cover."""

    player: str
    panel: HudRect
    cards: HudRect
    #: True when the seat sits in the lower half of the table, so its windows
    #: prefer the room below it; the reverse above.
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
class HudBlock:
    """One thing to place: a window, or several that keep their places in relation to each other."""

    key: Hashable
    player: str
    width: float
    height: float


def place_blocks(
    slots: Sequence[SeatSlot],
    blocks: Sequence[HudBlock],
    *,
    canvas: HudRect,
    obstacles: Iterable[HudRect] = (),
    reserved_top: float = 0.0,
    previous: Mapping[Hashable, HudRect] | None = None,
) -> dict[Hashable, HudRect]:
    """Place every block beside the seat it describes, each one exactly once.

    A seat's ``blocks`` come in their order of importance. A block takes the first of its places that is on the canvas, below
    ``reserved_top`` and clear of everything; then the nearest clear spot still
    next to its seat. When the table is too crowded for that it goes where it
    covers the least: a HUD window is never dropped, since nothing else would
    show its numbers.

    ``previous`` is where the blocks were on the same table. One whose size has
    not changed stays there, and the others go around it: a panel that appears
    at one seat never moves its neighbours.
    """
    top = max(HUD_CANVAS_MARGIN, reserved_top)
    bounds = HudRect(
        canvas.x + HUD_CANVAS_MARGIN,
        canvas.y + top,
        canvas.width - HUD_CANVAS_MARGIN * 2,
        canvas.height - top - HUD_CANVAS_MARGIN,
    )
    seats = {slot.player: slot for slot in slots}
    blocks = [block for block in blocks if block.player in seats]
    drawn = [*obstacles, *(rect for slot in slots for rect in slot.obstacles)]
    taken = [(rect.inflated(HUD_BLOCK_GAP / 2), _COST_TABLE) for rect in drawn]
    placed: dict[Hashable, HudRect] = {}

    def settle(block: HudBlock, rect: HudRect) -> None:
        placed[block.key] = rect
        taken.append((rect.inflated(HUD_BLOCK_GAP / 2), _COST_HUD))

    for block in blocks:
        before = (previous or {}).get(block.key)
        if before is not None and (before.width, before.height) == (block.width, block.height):
            settle(block, before)
    waiting = [block for block in blocks if block.key not in placed]
    while waiting:
        # Every seat's first block before anybody's second, and among those the
        # one with the fewest places left: the others can still go elsewhere.
        first = {block.player: block for block in reversed(waiting)}
        rank = min(_rank(block, blocks) for block in first.values())
        options: list[tuple[int, HudBlock, list[HudRect], list[HudRect]]] = []
        for block in waiting:
            if first[block.player] is not block or _rank(block, blocks) != rank:
                continue
            beside = [placed[other.key] for other in blocks if other.player == block.player and other.key in placed]
            places = _candidates(seats[block.player], (block.width, block.height), beside)
            free = [rect for rect in places if _is_free(rect, taken, bounds)]
            options.append((len(free), block, free, places))
        _count, block, free, places = min(options, key=lambda option: option[0])
        waiting.remove(block)
        settle(block, free[0] if free else _squeezed(block, seats[block.player], places, taken, bounds))
    return placed


def _rank(block: HudBlock, blocks: Sequence[HudBlock]) -> int:
    """How many of its seat's blocks come before this one."""
    return [other.key for other in blocks if other.player == block.player].index(block.key)


def _squeezed(
    block: HudBlock,
    slot: SeatSlot,
    places: Sequence[HudRect],
    taken: Sequence[tuple[HudRect, int]],
    bounds: HudRect,
) -> HudRect:
    """Where a block goes when none of its places is clear: the nearest clear spot, or the least covering place."""
    near = _nearest_free(block, slot, taken, bounds)
    if near is not None:
        return near
    clamped = [rect.clamped(bounds) for rect in places]
    return min(clamped, key=lambda rect: sum(rect.overlap(other) * cost for other, cost in taken))


def _is_free(rect: HudRect, taken: Sequence[tuple[HudRect, int]], bounds: HudRect) -> bool:
    """Whether a place is wholly on the canvas and covers nothing."""
    return rect.clamped(bounds) == rect and not any(rect.intersects(other) for other, _cost in taken)


def _candidates(slot: SeatSlot, size: tuple[float, float], beside: Sequence[HudRect]) -> list[HudRect]:
    """The places a block can take around its seat, best first.

    Beside the name plate toward the middle of the table comes first -- room a
    table leaves empty, next to the player described -- then around the seat on
    the side away from the felt, then back over it, then outside the table. Each
    side is tried centred on the seat and aligned with either of its edges. A
    seat's second block goes under or over the first, ``beside``, if it can.
    """
    width, height = size
    panel, gap = slot.panel, HUD_BLOCK_GAP
    toward, away = panel.right + gap, panel.x - width - gap
    # Past the cards, when they are wider than the name plate and in the way.
    clear, clear_away = max(panel.right, slot.cards.right) + gap, min(panel.x, slot.cards.x) - width - gap
    if slot.right_of_table_centre:
        toward, away = away, toward
        clear, clear_away = clear_away, clear
    below, above = slot.bottom + gap, slot.top - gap - height
    first, second = (below, above) if slot.below_table_centre else (above, below)
    rows = (panel.center_y - height / 2, panel.y, panel.bottom - height)
    columns = (panel.center_x - width / 2, panel.x, panel.right - width)
    stacked = [
        HudRect(x, y, width, height)
        for other in beside
        for y in (other.bottom + gap, other.y - gap - height)
        for x in (other.x, other.right - width)
    ]
    return [
        *stacked,
        *(HudRect(toward, y, width, height) for y in rows),
        *(HudRect(clear, y, width, height) for y in rows),
        *(HudRect(x, first, width, height) for x in columns),
        *(HudRect(away, y, width, height) for y in rows),
        *(HudRect(clear_away, y, width, height) for y in rows),
        *(HudRect(x, second, width, height) for x in columns),
    ]


def _nearest_free(
    block: HudBlock, slot: SeatSlot, taken: Sequence[tuple[HudRect, int]], bounds: HudRect
) -> HudRect | None:
    """The clear spot closest to a seat, or ``None`` when there is none near enough to belong to it."""
    left, right = min(slot.panel.x, slot.cards.x), max(slot.panel.right, slot.cards.right)
    seat = HudRect(left, slot.top, right - left, slot.bottom - slot.top)
    best: tuple[float, HudRect] | None = None
    y = max(bounds.y, seat.y - block.height - _REACH)
    while y <= min(bounds.bottom - block.height, seat.bottom + _REACH):
        x = max(bounds.x, seat.x - block.width - _REACH)
        while x <= min(bounds.right - block.width, seat.right + _REACH):
            rect = HudRect(x, y, block.width, block.height)
            away_x = max(0.0, seat.x - rect.right, rect.x - seat.right)
            away_y = max(0.0, seat.y - rect.bottom, rect.y - seat.bottom)
            distance = away_x + away_y
            if (best is None or distance < best[0]) and _is_free(rect, taken, bounds):
                best = (distance, rect)
            x += _SEARCH_STEP
        y += _SEARCH_STEP
    return best[1] if best is not None else None


# -- the replayer's geometry, as this module's own ---------------------------


def placement_slots(layout: Any) -> tuple[SeatSlot, ...]:
    """The seats of a ``GuiReplayer.ReplayLayout``: their rectangles, and their side of the felt."""
    center = layout.table_rect.center()
    slots: list[SeatSlot] = []
    for player, seat in layout.seats.items():
        panel = as_rect(seat.panel_rect)
        slots.append(
            SeatSlot(
                player=player,
                panel=panel,
                cards=as_rect(seat.cards_rect),
                below_table_centre=panel.center_y > float(center.y()),
                right_of_table_centre=panel.center_x > float(center.x()),
            )
        )
    return tuple(slots)


def as_rect(rect: Any) -> HudRect:
    """A Qt rectangle as this module's own."""
    return HudRect(float(rect.x()), float(rect.y()), float(rect.width()), float(rect.height()))


def layout_obstacles(layout: Any) -> tuple[HudRect, ...]:
    """What the table always draws between the seats: the board and the pot.

    Not the bets: the replayer lays those out on every frame, around the windows.
    """
    rects = map(as_rect, (layout.board_rect, layout.pot_rect))
    return tuple(rect for rect in rects if rect.width > 0 and rect.height > 0)
