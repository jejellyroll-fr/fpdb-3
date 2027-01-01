"""Drawing the replayer's chip stacks, bets, pots and dealer button on the felt (#948, #949).

A bet or a pot keeps its amount pill; its stacks are drawn beside it, on the
side toward the middle of the table first. A group is drawn only where it fits:
on the felt, clear of the amount, the board, the seats and every group already
placed. Where it does not fit, the exact amount alone stays -- never stacks
over a number.

The dealer button gets the same care (:func:`place_marker`): it keeps its usual
spot when that is clear, else the nearest clear spot on the felt, and the chips
then go around it.

The amounts themselves are placed on the felt too (#949): each bet on the line
from its owner's seat toward the middle of the table, as near the seat as is
clear (:func:`place_along`), and the pots in a row below the board
(:func:`place_row`). An amount stays nearer its owner than any other seat
(:func:`nearest_to`): where the felt has no such place left, it goes just beside
the seat (:func:`place_beside`).

Chips have a stable colour per denomination (``replayer_chips.CHIP_COLORS``),
whatever the theme, and the top chip of each stack prints its value.

After thecrawler1's fork (``replayer_chip_renderer.py``, commits 91d131a,
4a6d168, 096099b, ba75a24, 4206207, 45fb2c5, 635021c), drawn here on the current
``ReplayCanvas`` layout.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from math import ceil, cos, hypot, pi, sin
from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSizeF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen

from fpdb_3_legacy.replayer_chips import ChipStack, denomination_text

#: Chips drawn per stack at most; the tooltip gives the full count.
MAX_CHIPS_SHOWN = 4
#: Space kept between a group and anything else.
GAP = 4.0


@dataclass(frozen=True)
class ChipGeometry:
    """The size of one chip and of the steps between chips and stacks."""

    diameter: float
    face_height: float
    step: float
    stride: float


@dataclass(frozen=True)
class MoneyPill:
    """An amount drawn on the felt: a pot in the middle, or money in front of ``owner``."""

    rect: QRectF
    text: str
    amount: Decimal
    kind: str
    owner: str = ""


@dataclass
class ChipFrame:  # pylint: disable=too-many-instance-attributes  # one frame's chip state
    """The chips of one painted frame: what they avoid, and what was drawn.

    ``obstacles`` starts with every seat's cards and panel and the dealer
    button; the board, each amount and each group placed are added as they
    are placed, so nothing overlaps.
    """

    geometry: ChipGeometry
    felt: QRectF
    quantum: Decimal
    layout: Any
    obstacles: list[QRectF] = field(default_factory=list)
    #: Each stack drawn and its composition, for the tooltip.
    hits: list[tuple[QRectF, str]] = field(default_factory=list)
    #: Each group drawn: where, the amount it belongs to, and its stacks.
    groups: list[tuple[QRectF, QRectF, list[ChipStack]]] = field(default_factory=list)
    #: Each amount placed on the felt: the pots first, then the seats' money.
    pills: list[MoneyPill] = field(default_factory=list)
    #: Where the board is drawn; null before the flop.
    board: QRectF = field(default_factory=QRectF)
    #: Where the dealer button is drawn, clear of the bets; None without one.
    dealer_rect: QRectF | None = None


def chip_geometry(card_scale: float) -> ChipGeometry:
    """Chips sized with the cards, so a small replayer gets small chips."""
    diameter = max(20.0, round(26 * card_scale))
    return ChipGeometry(diameter, round(diameter * 0.55), max(2.0, round(diameter * 0.14)), diameter + 3)


def group_size(stacks: Sequence[ChipStack], geometry: ChipGeometry) -> QSizeF:
    """The room ``stacks`` take side by side."""
    if not stacks:
        return QSizeF()
    tallest = min(MAX_CHIPS_SHOWN, max(stack.count for stack in stacks))
    width = geometry.diameter + (len(stacks) - 1) * geometry.stride
    height = geometry.face_height + (tallest - 1) * geometry.step + geometry.step
    return QSizeF(width, height)


def inside_ellipse(rect: QRectF, ellipse: QRectF) -> bool:
    """Whether every corner of ``rect`` is inside ``ellipse``."""
    rx, ry = ellipse.width() / 2, ellipse.height() / 2
    if rx <= 0 or ry <= 0:
        return False
    cx, cy = ellipse.center().x(), ellipse.center().y()
    for corner in (rect.topLeft(), rect.topRight(), rect.bottomLeft(), rect.bottomRight()):
        x, y = (corner.x() - cx) / rx, (corner.y() - cy) / ry
        if x * x + y * y > 1:
            return False
    return True


def place_group(  # pylint: disable=too-many-arguments,too-many-positional-arguments  # a rectangle and its surroundings
    size: QSizeF,
    pill: QRectF,
    toward: QPointF,
    felt: QRectF,
    obstacles: Sequence[QRectF],
    clearance: float = GAP,
) -> QRectF | None:
    """Where to draw a group of ``size`` beside its amount ``pill``, or None if nowhere.

    The sides are tried toward ``toward`` (the middle of the table) first: beside
    the pill, then above or below it. A place must be on the felt, :data:`GAP`
    from its own pill, and ``clearance`` from every obstacle -- wider than the
    gap to its pill, so a group never reads as part of a neighbour's amount.
    """
    if size.isEmpty():
        return None
    width, height = size.width(), size.height()
    middle_y = pill.center().y() - height / 2
    middle_x = pill.center().x() - width / 2
    left = QRectF(pill.left() - GAP - width, middle_y, width, height)
    right = QRectF(pill.right() + GAP, middle_y, width, height)
    above = QRectF(middle_x, pill.top() - GAP - height, width, height)
    below = QRectF(middle_x, pill.bottom() + GAP, width, height)
    beside = [left, right] if toward.x() <= pill.center().x() else [right, left]
    vertical = [above, below] if toward.y() <= pill.center().y() else [below, above]
    margin = max(GAP, clearance)
    others = [other for other in obstacles if other != pill]  # its own amount is in the list too
    for candidate in (*beside, *vertical):
        near = candidate.adjusted(-GAP, -GAP, GAP, GAP)
        far = candidate.adjusted(-margin, -margin, margin, margin)
        if (
            inside_ellipse(candidate, felt)
            and not near.intersects(pill)
            and not any(far.intersects(other) for other in others)
        ):
            return candidate
    return None


def _clear_of(rect: QRectF, obstacles: Sequence[QRectF], clearance: float) -> bool:
    far = rect.adjusted(-clearance, -clearance, clearance, clearance)
    return not any(far.intersects(other) for other in obstacles)


def centred(center: QPointF, size: QSizeF) -> QRectF:
    """A rectangle of ``size`` centred on ``center``."""
    return QRectF(center.x() - size.width() / 2, center.y() - size.height() / 2, size.width(), size.height())


def place_along(  # pylint: disable=too-many-arguments  # a rectangle and its surroundings
    size: QSizeF,
    start: QPointF,
    end: QPointF,
    felt: QRectF,
    obstacles: Sequence[QRectF],
    *,
    clearance: float = GAP,
    accept: Callable[[QRectF], bool] | None = None,
) -> QRectF | None:
    """Where to draw an amount of ``size`` on the line from ``start`` (its seat) to ``end``.

    The nearest spot to ``start`` that is on the felt and ``clearance`` from
    every obstacle; then the same along lines beside it, one and two of its
    own widths away (its extent across the line), so an amount squeezed off
    its own line still sits in front of its seat. ``accept`` refuses a spot for
    a reason of the caller's. None when nothing on or beside the line is clear.
    """
    if size.isEmpty():
        return None
    for center in _points_along(start, end, size):
        rect = centred(center, size)
        if inside_ellipse(rect, felt) and _clear_of(rect, obstacles, clearance) and (accept is None or accept(rect)):
            return rect
    return None


def _gap(point: QPointF, rect: QRectF) -> float:
    """How far ``point`` is from ``rect``; 0 inside it."""
    across = max(rect.left() - point.x(), 0.0, point.x() - rect.right())
    down = max(rect.top() - point.y(), 0.0, point.y() - rect.bottom())
    return hypot(across, down)


def nearest_to(owner: QRectF, others: Sequence[QRectF]) -> Callable[[QRectF], bool]:
    """Require the amount to be nearer the owner's seat by centre and by edge."""

    def accept(rect: QRectF) -> bool:
        centre = rect.center()
        mine = (centre - owner.center()).manhattanLength()
        edge = _gap(centre, owner)
        return all(
            mine < (centre - other.center()).manhattanLength() and edge < _gap(centre, other) for other in others
        )

    return accept


def place_beside(  # pylint: disable=too-many-arguments  # a rectangle and its surroundings
    size: QSizeF,
    parts: Sequence[QRectF],
    toward: QPointF,
    bounds: QRectF,
    obstacles: Sequence[QRectF],
    *,
    clearance: float = GAP,
    accept: Callable[[QRectF], bool] | None = None,
) -> QRectF | None:
    """Where to draw an amount of ``size`` against a seat's own ``parts`` (its cards, its panel).

    On any side of either, the spot nearest ``toward`` (the middle of the table) first.
    It may leave the felt, never ``bounds``. None when no side is clear.
    """
    if size.isEmpty():
        return None
    # One more pixel than the clearance asked for: the spot itself must pass it.
    across, down = size.width() / 2 + clearance + 1, size.height() / 2 + clearance + 1
    centers = []
    for part in parts:
        middle = part.center()
        centers += [
            QPointF(part.left() - across, middle.y()),
            QPointF(part.right() + across, middle.y()),
            QPointF(middle.x(), part.top() - down),
            QPointF(middle.x(), part.bottom() + down),
        ]
    for center in sorted(centers, key=lambda point: hypot(point.x() - toward.x(), point.y() - toward.y())):
        rect = centred(center, size)
        if bounds.contains(rect) and _clear_of(rect, obstacles, clearance) and (accept is None or accept(rect)):
            return rect
    return None


def place_nearest_on_felt(  # pylint: disable=too-many-arguments  # a rectangle and its surroundings
    size: QSizeF,
    preferred: QPointF,
    felt: QRectF,
    obstacles: Sequence[QRectF],
    *,
    clearance: float = GAP,
    accept: Callable[[QRectF], bool] | None = None,
) -> QRectF | None:
    """Find a bounded, obstacle-clear spot near ``preferred`` on the felt."""
    if size.isEmpty():
        return None
    step = 8
    limit = 16384
    min_x = felt.left() + size.width() / 2
    max_x = felt.right() - size.width() / 2
    min_y = felt.top() + size.height() / 2
    max_y = felt.bottom() - size.height() / 2
    if min_x > max_x or min_y > max_y:
        return None
    origin_x = min(max(round(preferred.x() / step) * step, min_x), max_x)
    origin_y = min(max(round(preferred.y() / step) * step, min_y), max_y)
    columns = ceil((max_x - min_x) / step)
    rows = ceil((max_y - min_y) / step)
    checked = 0
    for radius in range(max(columns, rows) + 1):
        ring: list[tuple[int, int]] = []
        for offset in range(-radius, radius + 1):
            ring.extend(((offset, -radius), (offset, radius)))
            if radius and abs(offset) < radius:
                ring.extend(((-radius, offset), (radius, offset)))
        for dx, dy in ring:
            checked += 1
            if checked > limit:
                return None
            center = QPointF(origin_x + dx * step, origin_y + dy * step)
            rect = centred(center, size)
            if inside_ellipse(rect, felt) and _clear_of(rect, obstacles, clearance) and (accept is None or accept(rect)):
                return rect
    return None


def _points_along(start: QPointF, end: QPointF, size: QSizeF) -> list[QPointF]:
    """Every 3 px from ``start`` to ``end``, then the same on lines one and two sizes beside it."""
    line = end - start
    length = hypot(line.x(), line.y())
    steps = max(1, ceil(length / 3))
    normal = QPointF(-line.y() / length, line.x() / length) if length else QPointF(0, 1)
    across = abs(normal.x()) * size.width() + abs(normal.y()) * size.height()
    return [
        start + line * (step / steps) + normal * (offset * across)
        for offset in (0.0, 1.0, -1.0, 2.0, -2.0)
        for step in range(steps + 1)
    ]


def row_rects(sizes: Sequence[QSizeF], anchor: QPointF, rows: int, gap: float) -> list[QRectF]:
    """``sizes`` in ``rows`` centred rows around ``anchor``, left to right then top to bottom."""
    if not sizes:
        return []
    per_row = ceil(len(sizes) / rows)
    lines = [list(sizes[index : index + per_row]) for index in range(0, len(sizes), per_row)]
    heights = [max(size.height() for size in line) for line in lines]
    top = anchor.y() - (sum(heights) + gap * (len(lines) - 1)) / 2
    rects = []
    for line, height in zip(lines, heights, strict=True):
        left = anchor.x() - (sum(size.width() for size in line) + gap * (len(line) - 1)) / 2
        for size in line:
            rects.append(QRectF(left, top + (height - size.height()) / 2, size.width(), size.height()))
            left += size.width() + gap
        top += height + gap
    return rects


def place_in_bounds(
    size: QSizeF, preferred: QPointF, bounds: QRectF, obstacles: Sequence[QRectF]
) -> QRectF | None:
    """Find a visible spot when a dense table leaves no room on the felt."""
    if size.isEmpty() or size.width() > bounds.width() or size.height() > bounds.height():
        return None
    step = 8
    candidates = (
        centred(QPointF(x, y), size)
        for x in range(ceil(bounds.left() + size.width() / 2), int(bounds.right() - size.width() / 2) + 1, step)
        for y in range(ceil(bounds.top() + size.height() / 2), int(bounds.bottom() - size.height() / 2) + 1, step)
    )
    available = (rect for rect in candidates if bounds.contains(rect) and _clear_of(rect, obstacles, 0))
    def distance(rect: QRectF) -> float:
        return (rect.center() - preferred).manhattanLength()

    return min(available, key=distance, default=None)


def place_row(  # pylint: disable=too-many-arguments  # rectangles and their surroundings
    sizes: Sequence[QSizeF],
    anchor: QPointF,
    felt: QRectF,
    obstacles: Sequence[QRectF],
    *,
    gap: float = 2 * GAP,
    clearance: float = GAP,
) -> list[QRectF] | None:
    """Where to draw the pots: a row centred on ``anchor``, or None if they fit nowhere near it.

    One row when it fits on the felt, else two, three...; each moved up or down
    by up to two heights when the spot is taken.
    """
    if not sizes:
        return []
    height = max(size.height() for size in sizes)
    shifts = [0.0]
    for step in range(1, 9):
        shifts += [step * height / 4, -step * height / 4]
    for rows in range(1, len(sizes) + 1):
        for shift in shifts:
            rects = row_rects(sizes, QPointF(anchor.x(), anchor.y() + shift), rows, gap)
            if all(inside_ellipse(rect, felt) and _clear_of(rect, obstacles, clearance) for rect in rects):
                return rects
    return None


def _rings_around(preferred: QPointF, size: float) -> list[QPointF]:
    """``preferred``, then points around it in rings of half a marker, up to two markers away."""
    step = max(1.0, size / 2)
    points = [preferred]
    for ring in range(1, 5):
        points.extend(
            QPointF(preferred.x() + ring * step * cos(i * pi / 8), preferred.y() + ring * step * sin(i * pi / 8))
            for i in range(16)
        )
    return points


def _beside(panel: QRectF, gap: float, preferred: QPointF) -> list[QPointF]:
    """Left and right of ``panel`` first (nearest ``preferred`` first), then above and below."""
    middle = panel.center()
    sides = sorted(
        (QPointF(panel.left() - gap, middle.y()), QPointF(panel.right() + gap, middle.y())),
        key=lambda point: (point - preferred).manhattanLength(),
    )
    ends = sorted(
        (QPointF(middle.x(), panel.top() - gap), QPointF(middle.x(), panel.bottom() + gap)),
        key=lambda point: (point - preferred).manhattanLength(),
    )
    return [*sides, *ends]


def _bounded_marker(size: float, preferred: QPointF, bounds: QRectF, obstacles: Sequence[QRectF]) -> QRectF:
    """Keep the marker inside the canvas when no felt position is available."""
    available = place_in_bounds(QSizeF(size, size), preferred, bounds, obstacles)
    if available is not None:
        return available
    x = min(max(preferred.x(), bounds.left() + size / 2), bounds.right() - size / 2)
    y = min(max(preferred.y(), bounds.top() + size / 2), bounds.bottom() - size / 2)
    return QRectF(x - size / 2, y - size / 2, size, size)


def place_marker(  # pylint: disable=too-many-arguments  # a marker and its surroundings
    size: float,
    preferred: QPointF,
    felt: QRectF,
    obstacles: Sequence[QRectF],
    *,
    clearance: float = GAP,
    seat_panel: QRectF | None = None,
    bounds: QRectF | None = None,
) -> QRectF:
    """Where to draw a round marker of ``size`` (the dealer button), near its seat.

    At ``preferred`` when that spot is on the felt and ``clearance`` from every
    obstacle; else at the nearest such spot within two markers of it, so it
    still reads as that seat's button; else just beside the seat's panel, off
    the felt but inside ``bounds``. Search the remaining felt before falling
    searching the canvas when the felt is full. Clamp to the canvas as a last resort.
    """

    def square(center: QPointF) -> QRectF:
        return QRectF(center.x() - size / 2, center.y() - size / 2, size, size)

    def clear(rect: QRectF, *, on_felt: bool) -> bool:
        return (
            (not on_felt or inside_ellipse(rect, felt))
            and (bounds is None or bounds.contains(rect))
            and _clear_of(rect, obstacles, clearance)
        )

    for center in _rings_around(preferred, size):
        if clear(square(center), on_felt=True):
            return square(center)
    if seat_panel is not None:
        for center in _beside(seat_panel, clearance + size / 2, preferred):
            if clear(square(center), on_felt=False):
                return square(center)
    fallback = place_nearest_on_felt(
        QSizeF(size, size), preferred, felt, obstacles, clearance=clearance,
        accept=bounds.contains if bounds is not None else None,
    )
    if fallback is not None:
        return fallback
    if bounds is not None and bounds.width() >= size and bounds.height() >= size:
        return _bounded_marker(size, preferred, bounds, obstacles)
    return square(preferred)


def stack_rects(stacks: Sequence[ChipStack], area: QRectF, geometry: ChipGeometry) -> list[QRectF]:
    """The rectangle each stack takes in ``area``, left to right (for tooltips)."""
    rects = []
    for column, stack in enumerate(stacks):
        shown = min(MAX_CHIPS_SHOWN, stack.count)
        height = geometry.face_height + shown * geometry.step
        rects.append(QRectF(area.left() + column * geometry.stride, area.bottom() - height, geometry.diameter, height))
    return rects


def _print_value(painter: QPainter, stack: ChipStack, face: QRectF, color: QColor) -> None:
    text = denomination_text(stack.denomination)
    font = QFont("Helvetica")
    font.setBold(True)
    size = max(6, round(face.height() * 0.62))
    font.setPixelSize(size)
    painter.setFont(font)
    while painter.fontMetrics().horizontalAdvance(text) > face.width() - 4 and size > 6:
        size -= 1
        font.setPixelSize(size)
        painter.setFont(font)
    if painter.fontMetrics().horizontalAdvance(text) > face.width() - 2:
        return  # too long for this chip even at 6 px: the tooltip has it
    painter.setPen(QColor("#17212a") if color.lightness() > 140 else QColor("#ffffff"))
    painter.drawText(face, Qt.AlignmentFlag.AlignCenter, text)


def draw_stacks(painter: QPainter, stacks: Sequence[ChipStack], area: QRectF, geometry: ChipGeometry) -> list[QRectF]:
    """Draw ``stacks`` in ``area`` and return each stack's rectangle."""
    rects = stack_rects(stacks, area, geometry)
    painter.save()
    for stack, rect in zip(stacks, rects, strict=True):
        color = QColor(stack.color)
        rim = QColor("#3f474f") if color.lightness() > 170 else QColor("#e4e7e9")
        shown = min(MAX_CHIPS_SHOWN, stack.count)
        face = QRectF()
        for number in range(shown):
            face = QRectF(
                rect.left(),
                rect.bottom() - geometry.face_height - geometry.step - number * geometry.step,
                geometry.diameter,
                geometry.face_height,
            )
            painter.setPen(QPen(color.darker(170), 1))
            painter.setBrush(color.darker(140))
            painter.drawEllipse(face.translated(0, geometry.step))  # the chip's edge
            painter.setBrush(color)
            painter.drawEllipse(face)
            painter.setPen(QPen(rim, 1.4))
            for angle in (20, 110, 200, 290):
                painter.drawArc(face.adjusted(1, 1, -1, -1), angle * 16, 30 * 16)
        _print_value(painter, stack, face, color)
    painter.restore()
    return rects
