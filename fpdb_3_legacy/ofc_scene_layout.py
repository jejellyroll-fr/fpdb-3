"""Responsive OFC scene geometry in Qt logical pixels.

The caller supplies the canvas size and the space reserved by shared controls.
No seat is designated as Hero. Timeline and deal tray occupy explicit regions.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite

from fpdb_3_legacy.http_capture_ofc import OFC_ROW_LIMITS

_CARD_RATIO = 90 / 70
_MARGIN = 12.0
_GAP = 8.0
_CARD_GAP = 3.0
_PAD = 8.0
_NAME_HEIGHT = 24.0


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height


@dataclass(frozen=True)
class BoardLayout:
    panel: Rect
    name: Rect
    rows: dict[str, tuple[Rect, ...]]


@dataclass(frozen=True)
class UnassignedLayout:
    panel: Rect
    label: Rect
    rows: tuple[tuple[Rect, ...], ...]
    row_labels: tuple[Rect, ...]


@dataclass(frozen=True)
class OFCSceneLayout:  # pylint: disable=too-many-instance-attributes
    viewport: Rect
    header: Rect
    table: Rect
    boards: tuple[BoardLayout, ...]
    timeline: Rect | None
    timeline_mode: str
    tray: Rect | None
    pending_cards: tuple[Rect, ...]
    card_width: float
    unassigned: UnassignedLayout | None


def _board_at(cell: Rect, card_width: float) -> BoardLayout:
    card_height = card_width * _CARD_RATIO
    width = 5 * card_width + 4 * _CARD_GAP + 2 * _PAD
    height = 3 * card_height + 2 * _CARD_GAP + _NAME_HEIGHT + 2 * _PAD
    panel = Rect(cell.x + (cell.width - width) / 2, cell.y + (cell.height - height) / 2, width, height)
    name = Rect(panel.x + _PAD, panel.y + _PAD, width - 2 * _PAD, _NAME_HEIGHT)
    rows = {}
    for row_index, (row, count) in enumerate(OFC_ROW_LIMITS.items()):
        row_width = count * card_width + (count - 1) * _CARD_GAP
        x = panel.x + (width - row_width) / 2
        y = name.bottom + row_index * (card_height + _CARD_GAP)
        rows[row] = tuple(Rect(x + i * (card_width + _CARD_GAP), y, card_width, card_height) for i in range(count))
    return BoardLayout(panel, name, rows)


def _board_grid(table: Rect, count: int, hero_index: int | None = None) -> tuple[tuple[BoardLayout, ...], float]:
    if not count:
        return (), 0.0
    # In a spectator view the middle seat anchors the three-board layout
    # without identifying that player as the hero.
    bottom_index = hero_index if hero_index is not None else (1 if count == 3 else None)
    if bottom_index is not None and count > 1:
        opponents = [i for i in range(count) if i != bottom_index]
        half_h = (table.height - _GAP) / 2
        top_w = (table.width - (len(opponents) - 1) * _GAP) / len(opponents)
        cells = {}
        for col, index in enumerate(opponents):
            cells[index] = Rect(table.x + col * (top_w + _GAP), table.y, top_w, half_h)
        cells[bottom_index] = Rect(table.x, table.y + half_h + _GAP, table.width, half_h)
        card_width = min(
            48.0,
            *((cell.width - 2 * _PAD - 4 * _CARD_GAP) / 5 for cell in cells.values()),
            *((cell.height - 2 * _PAD - _NAME_HEIGHT - 2 * _CARD_GAP) / (3 * _CARD_RATIO) for cell in cells.values()),
        )
        if card_width <= 0:
            raise ValueError("viewport too small for OFC boards")
        return tuple(_board_at(cells[i], card_width) for i in range(count)), card_width
    options = []
    for cols in range(1, count + 1):
        rows = (count + cols - 1) // cols
        cell_w = (table.width - (cols - 1) * _GAP) / cols
        cell_h = (table.height - (rows - 1) * _GAP) / rows
        card_width = min(
            48.0,
            (cell_w - 2 * _PAD - 4 * _CARD_GAP) / 5,
            (cell_h - 2 * _PAD - _NAME_HEIGHT - 2 * _CARD_GAP) / (3 * _CARD_RATIO),
        )
        options.append((card_width, -rows, cols, cell_w, cell_h))
    card_width, _, cols, cell_w, cell_h = max(options)
    if card_width <= 0:
        raise ValueError("viewport too small for OFC boards")
    boards = []
    for i in range(count):
        row, col = divmod(i, cols)
        in_row = min(cols, count - row * cols)
        row_width = in_row * cell_w + (in_row - 1) * _GAP
        x = table.x + (table.width - row_width) / 2 + col * (cell_w + _GAP)
        y = table.y + row * (cell_h + _GAP)
        boards.append(_board_at(Rect(x, y, cell_w, cell_h), card_width))
    return tuple(boards), card_width


def _tray_cards(tray: Rect, count: int) -> tuple[Rect, ...]:
    cols = min(9, count)
    rows = (count + cols - 1) // cols
    usable_h = tray.height - 24 - 2 * _PAD
    card_w = min(
        42.0,
        (tray.width - 2 * _PAD - (cols - 1) * _CARD_GAP) / cols,
        (usable_h - (rows - 1) * _CARD_GAP) / (rows * _CARD_RATIO),
    )
    if card_w <= 0:
        raise ValueError("viewport too small for OFC deal tray")
    card_h = card_w * _CARD_RATIO
    y = tray.y + 24 + _PAD + (usable_h - rows * card_h - (rows - 1) * _CARD_GAP) / 2
    cards = []
    for row in range(rows):
        n = min(cols, count - row * cols)
        width = n * card_w + (n - 1) * _CARD_GAP
        x = tray.x + (tray.width - width) / 2
        cards.extend(Rect(x + i * (card_w + _CARD_GAP), y, card_w, card_h) for i in range(n))
        y += card_h + _CARD_GAP
    return tuple(cards)


def _unassigned_rows(panel: Rect, sizes: tuple[int, ...]) -> UnassignedLayout:
    label = Rect(panel.x + _PAD, panel.y + _PAD, panel.width - 2 * _PAD, 20)
    area = Rect(
        panel.x + _PAD, label.bottom + _CARD_GAP, panel.width - 2 * _PAD, panel.bottom - label.bottom - _CARD_GAP - _PAD
    )
    options = []
    for cols in range(1, min(3, len(sizes)) + 1):
        rows = (len(sizes) + cols - 1) // cols
        cell_w = (area.width - (cols - 1) * _GAP) / cols
        cell_h = (area.height - (rows - 1) * _CARD_GAP) / rows
        card_w = min(
            36.0, (cell_w - (max(sizes) - 1) * _CARD_GAP) / max(sizes), (cell_h - min(14, cell_h * 0.28)) / _CARD_RATIO
        )
        options.append((card_w, -rows, cols, cell_w, cell_h))
    card_w, _, cols, cell_w, cell_h = max(options)
    if card_w <= 0:
        raise ValueError("viewport too small for unassigned OFC rows")
    card_h = card_w * _CARD_RATIO
    result = []
    labels = []
    for index, count in enumerate(sizes):
        row, col = divmod(index, cols)
        in_row = min(cols, len(sizes) - row * cols)
        row_width = in_row * cell_w + (in_row - 1) * _GAP
        x = area.x + (area.width - row_width) / 2 + col * (cell_w + _GAP)
        x += (cell_w - count * card_w - (count - 1) * _CARD_GAP) / 2
        cell_y = area.y + row * (cell_h + _CARD_GAP)
        label_h = min(14, cell_h * 0.28)
        labels.append(Rect(x, cell_y, count * card_w + (count - 1) * _CARD_GAP, label_h))
        y = cell_y + label_h + (cell_h - label_h - card_h) / 2
        result.append(tuple(Rect(x + i * (card_w + _CARD_GAP), y, card_w, card_h) for i in range(count)))
    return UnassignedLayout(panel, label, tuple(result), tuple(labels))


def _validate_options(width, height, player_count, reserved_bottom, pending_count, header_height, unassigned_sizes):
    if not all(isfinite(value) for value in (width, height, reserved_bottom, header_height)):
        raise ValueError("invalid viewport")
    if width <= 0 or height <= 0 or not 0 <= reserved_bottom < height:
        raise ValueError("invalid viewport")
    if (not isinstance(player_count, int) or isinstance(player_count, bool)) or not 0 <= player_count <= 3:
        raise ValueError("OFC scene supports up to three players")
    if (not isinstance(pending_count, int) or isinstance(pending_count, bool)) or not 0 <= pending_count <= 52 or header_height < 0:
        raise ValueError("invalid scene options")
    if len(unassigned_sizes) > 9 or any((not isinstance(n, int) or isinstance(n, bool)) or not 1 <= n <= 5 for n in unassigned_sizes):
        raise ValueError("invalid unassigned rows")


def layout_ofc_scene(
    width: float,
    height: float,
    player_count: int,
    *,
    reserved_bottom: float = 0,
    pending_count: int = 0,
    timeline: bool = True,
    header_height: float = 92,
    unassigned_sizes: tuple[int, ...] = (),
    hero_index: int | None = None,
) -> OFCSceneLayout:
    """Lay out boards, timeline and deal tray without overlap.

    Width and height are logical pixels. A compact timeline occupies a bottom
    strip and remains available to the caller for keyboard or list navigation.
    The input order is preserved for both observer and player views.
    """
    _validate_options(width, height, player_count, reserved_bottom, pending_count, header_height, unassigned_sizes)
    if hero_index is not None and ((not isinstance(hero_index, int) or isinstance(hero_index, bool)) or not 0 <= hero_index < player_count):
        raise ValueError("invalid OFC hero index")
    viewport = Rect(0, 0, width, height - reserved_bottom)
    header = Rect(_MARGIN, 0, width - 2 * _MARGIN, min(header_height, viewport.height * 0.2))
    x, y = _MARGIN, header.bottom + _GAP
    right, bottom = width - _MARGIN, viewport.bottom - _MARGIN
    if right <= x or bottom <= y:
        raise ValueError("viewport too small")
    timeline_rect = None
    mode = "none"
    if timeline and width >= 1120:
        side_width = min(280.0, width * 0.2)
        timeline_rect = Rect(right - side_width, y, side_width, bottom - y)
        right = timeline_rect.x - _GAP
        mode = "side"
    elif timeline:
        strip_height = min(60.0, (bottom - y) * 0.16)
        timeline_rect = Rect(x, bottom - strip_height, right - x, strip_height)
        bottom = timeline_rect.y - _GAP
        mode = "compact"
    tray = None
    cards = ()
    if pending_count:
        desired = 86.0 if pending_count <= 9 else 126.0 if pending_count <= 18 else 190.0
        tray_height = min(desired, (bottom - y) * 0.35)
        tray = Rect(x, bottom - tray_height, right - x, tray_height)
        cards = _tray_cards(tray, pending_count)
        bottom = tray.y - _GAP
    unassigned = None
    if unassigned_sizes:
        band_height = min(200.0, (bottom - y) * 0.32)
        band = Rect(x, bottom - band_height, right - x, band_height)
        unassigned = _unassigned_rows(band, unassigned_sizes)
        bottom = band.y - _GAP
    available = Rect(x, y, right - x, bottom - y)
    if available.width <= 0 or available.height <= 0:
        raise ValueError("viewport too small for OFC table")
    # Match the distributed table artwork's 1200:620 aspect ratio.
    table_w = min(available.width, available.height * 1200 / 620)
    table_h = table_w * 620 / 1200
    table = Rect(
        available.x + (available.width - table_w) / 2, available.y + (available.height - table_h) / 2, table_w, table_h
    )
    board_area = Rect(
        table.x + table.width * 0.06, table.y + table.height * 0.05, table.width * 0.88, table.height * 0.90
    )
    boards, card_width = _board_grid(board_area, player_count, hero_index)
    return OFCSceneLayout(viewport, header, table, boards, timeline_rect, mode, tray, cards, card_width, unassigned)
