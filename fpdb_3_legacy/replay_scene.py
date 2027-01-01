"""Scene painter for the replayer: draws a prepared frame to a caller-owned QPainter (#1112).

The hand-replay drawing is extracted from ``GuiReplayer.paint_canvas`` so the same
scene can be rendered to the desktop canvas or to an offscreen image (#1115) from one
code path. The painter receives a caller-owned :class:`QPainter`, an explicit layout, a
prepared frame, the prepared money and a :class:`SceneOptions` bundle; it reads no
slider, window geometry, database, equity or timer state -- the widget prepares all of
that outside and hands it over as plain values and assets.

The replay dataclasses and drawing constants live in ``GuiReplayer``; they are imported
here for annotations and constant values only. ``GuiReplayer`` imports this module
lazily inside ``paint_canvas``, so there is no import cycle in either import order.
The Open Face Chinese path stays in ``GuiReplayer`` and is untouched.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from math import ceil

from PySide6.QtCore import QPointF, QRectF, QSizeF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QLinearGradient, QPainter, QPen

from fpdb_3_legacy import Card, Deck
from fpdb_3_legacy.color_contrast import readable_on
from fpdb_3_legacy.GuiReplayer import (
    CARD_HEIGHT,
    CARD_SPACING_RATIO,
    CARD_WIDTH,
    DEALER_BUTTON_BASE_SIZE,
    FELT_INSET_X,
    FELT_INSET_Y,
    HEADER_HEIGHT,
    MIN_CARD_SCALE,
    RUN_COLORS,
    TABLE_MARGIN,
    ReplayFrame,
    ReplayLayout,
    ReplayPlayer,
    SeatLayout,
    action_colors,
    format_replay_amount,
    visible_hole_card_count,
)
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.replay_down_cards import DOWN_CARD_DROP, DOWN_CARD_TINT, down_card_slots
from fpdb_3_legacy.replay_labels import action_label, collected_text, seat_result
from fpdb_3_legacy.replay_skin_renderer import ReplaySkinRenderer
from fpdb_3_legacy.replayer_chip_painter import (
    ChipFrame,
    MoneyPill,
    chip_geometry,
    draw_stacks,
    group_size,
    nearest_to,
    place_along,
    place_beside,
    place_group,
    place_in_bounds,
    place_marker,
    place_nearest_on_felt,
    place_row,
    row_rects,
)
from fpdb_3_legacy.replayer_chips import chip_stacks, composition_text, replay_quantum
from fpdb_3_legacy.replayer_money import MAIN, POT, RETURNED, SIDE, WON, Pot, SeatMoney, TableMoney

#: The skin's tournament header around its text (#1353): the margin kept to the canvas
#: edges, the padding around the lines, and the steps its width grows by.
HEADER_ART_MARGIN = 4
HEADER_ART_PAD_X = 20
HEADER_ART_PAD_Y = 8
HEADER_ART_WIDTH_STEP = 40
#: The smallest size a seat's name and stack are written in, before the name is shortened.
SEAT_LINE_MIN_POINT_SIZE = 7
#: The share of a draw animation spent on the discards before the new cards leave the deck (#1617).
DRAW_ARRIVAL_START = 0.35


@dataclass
class SceneOptions:  # pylint: disable=too-many-instance-attributes  # one frame's full prepared draw state
    """Everything the scene painter draws, prepared outside it as plain values/assets.

    The widget fills this in from its own state -- window geometry, skin, colours,
    card and dealer images, the hand's game type, the big-blind toggle, the fold and
    discard animation clocks, the HUD's occupied rectangles and the prepared header
    text -- before painting. The painter itself never queries the window, the slider,
    the database, an equity engine or a timer.
    """

    # assets
    card_images: list | None = None
    card_width: int = CARD_WIDTH
    card_height: int = CARD_HEIGHT
    render_card_width: int = CARD_WIDTH
    render_card_height: int = CARD_HEIGHT
    render_card_spacing: float = CARD_WIDTH * CARD_SPACING_RATIO
    dealer_image: QImage | None = None
    skin: ReplaySkinRenderer | None = None
    # colours
    background_color: str = "#20262b"
    text_color: str = "#eef3f7"
    # prepared geometry (read outside, handed over as plain values)
    canvas_width: int = 0
    canvas_height: int = 0
    canvas_rect: QRectF = field(default_factory=QRectF)
    reserved_bottom: int = 0
    felt_rect: QRectF = field(default_factory=QRectF)
    # prepared frame/selection
    frame_index: int = 0
    frame_count: int = 0
    is_final_frame: bool = False
    # prepared header text (database/slider read outside)
    header_lines: list = field(default_factory=list)  # (text, QRectF, QFont, QColor)
    # hand metadata (read outside from the parsed hand)
    gametype: dict = field(default_factory=dict)
    button_seat: int = 0
    felt_game_label: str = ""
    heroes: str | None = None
    show_cards_checked: bool = False
    #: Whether the hero's own cards are drawn face up. False hides them behind
    #: backs like any other player's down cards -- the anonymous export's
    #: hero_cards=False option (#1117). Default True: the desktop always shows
    #: the hero their own cards.
    hero_cards_visible: bool = True
    # formatting
    currency_code: str = ""
    big_blind: Decimal | None = None
    # animation progress (timer read outside)
    fold_progress: dict = field(default_factory=dict)
    discard_progress: dict = field(default_factory=dict)
    # desktop HUD, a separate optional pass (#1112): its occupied rectangles only
    hud_obstacles: list = field(default_factory=list)
    is_tournament: bool = False


class ReplayScenePainter:
    """Draws one prepared hand-replay frame to a caller-owned painter (#1112).

    The painter owns the frame's chip layout (:attr:`chips`), built in :meth:`prepare`
    and painted in :meth:`paint`. It holds no widget, database, slider or timer
    reference -- only the prepared :class:`SceneOptions` and the frame being drawn.
    """

    def __init__(self, options: SceneOptions) -> None:
        self.options = options
        self.chips: ChipFrame | None = None

    # -- orchestration ---------------------------------------------------------------------------

    def paint(self, painter: QPainter, layout: ReplayLayout, frame: ReplayFrame, money: TableMoney) -> None:
        """Paint the whole scene in the original layer and placement order.

        The order matches the original ``paint_canvas`` exactly: the chip layout is
        built first, then table, header and board are drawn (the board fixes
        ``chips.board``), then the amounts are placed around it, then the seats and
        finally the money. Keeping this order is what preserves chip placement.
        """
        options = self.options
        self._start_chip_layout(frame, layout, options.is_final_frame)
        self._draw_table(painter, layout)
        self._draw_header(painter)
        self._draw_board(painter, frame, layout)
        self._place_dealer(frame, layout)
        self._place_money(money, frame, layout)
        for player in frame.players:
            seat = layout.seats.get(player.name)
            if seat is not None:
                self._draw_player(painter, player, seat, layout, frame.street, options.is_final_frame)
        self._draw_money(painter, layout)

    # -- table backdrop -------------------------------------------------------------------------

    def _draw_table(self, painter: QPainter, layout: ReplayLayout) -> None:
        options = self.options
        skin = options.skin
        painter.fillRect(options.canvas_rect, QColor(options.background_color))
        if skin is not None:
            skin.draw_background(painter, QRectF(options.canvas_rect))
        # Each layer comes from the skin when it has it, and from the built-in painting otherwise (#1013).
        skin_frame = skin is not None and skin.draws_table_frame
        skin_felt = skin is not None and skin.draws_table_felt
        inner = options.felt_rect
        if not skin_frame:
            self._draw_builtin_table_frame(painter, layout)
        if skin is not None and skin_felt:
            skin.draw_table_felt(painter, layout.table_rect)
        else:
            self._draw_builtin_table_felt(painter, inner)
        if skin is not None and skin_frame:
            skin.draw_table_frame(painter, layout.table_rect)
        self._draw_felt_game_label(painter, inner)

    def _draw_builtin_table_frame(self, painter: QPainter, layout: ReplayLayout) -> None:
        outer = QLinearGradient(layout.table_rect.topLeft(), layout.table_rect.bottomRight())
        outer.setColorAt(0, QColor("#565e66"))
        outer.setColorAt(0.5, QColor("#161a1f"))
        outer.setColorAt(1, QColor("#7b858c"))
        painter.setPen(QPen(QColor("#0e1115"), 4))
        painter.setBrush(outer)
        painter.drawEllipse(layout.table_rect)

    def _draw_builtin_table_felt(self, painter: QPainter, inner: QRectF) -> None:
        felt = QLinearGradient(inner.topLeft(), inner.bottomRight())
        felt.setColorAt(0, QColor("#273137"))
        felt.setColorAt(0.55, QColor("#11171b"))
        felt.setColorAt(1, QColor("#343c42"))
        painter.setPen(QPen(QColor("#747d84"), 1))
        painter.setBrush(felt)
        painter.drawEllipse(inner)

        logo_rect = QRectF(
            inner.center().x() - inner.width() * 0.2,
            inner.top() + inner.height() * 0.17,
            inner.width() * 0.4,
            inner.height() * 0.16,
        )
        painter.save()
        painter.setOpacity(0.2)
        painter.setPen(QColor("#05090c"))
        logo_font = QFont("Helvetica", max(20, int(inner.width() * 0.055)), QFont.Weight.Black)
        logo_font.setItalic(True)
        logo_font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 108)
        painter.setFont(logo_font)
        painter.drawText(logo_rect.adjusted(3, 3, 3, 3), Qt.AlignmentFlag.AlignCenter, "FPDB")
        painter.setPen(QColor("#dce7ee"))
        painter.drawText(logo_rect, Qt.AlignmentFlag.AlignCenter, "FPDB")

        poker_rect = logo_rect.translated(0, logo_rect.height() * 0.58)
        poker_font = QFont("Helvetica", max(8, int(inner.width() * 0.017)), QFont.Weight.Bold)
        poker_font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 150)
        painter.setFont(poker_font)
        painter.setPen(QColor("#6aa9ff"))
        painter.drawText(poker_rect, Qt.AlignmentFlag.AlignCenter, "POKER")
        painter.restore()

    def _draw_felt_game_label(self, painter: QPainter, inner: QRectF) -> None:
        label = self.options.felt_game_label
        if label:
            # Below the board and the pot: in a mixed game, which one this hand is.
            painter.save()
            painter.setOpacity(0.55)
            painter.setPen(QColor("#7ee787"))
            painter.setFont(QFont("Helvetica", max(11, int(inner.width() * 0.022)), QFont.Weight.Bold))
            label_rect = QRectF(inner.left(), inner.top() + inner.height() * 0.64, inner.width(), inner.height() * 0.1)
            painter.drawText(label_rect, Qt.AlignmentFlag.AlignCenter, label)
            painter.restore()

    # -- header ---------------------------------------------------------------------------------

    def _header_area(self) -> QRectF:
        """Where the skin's tournament header goes: around the prepared text, above the seats (#1353).

        The height is the header lines' own, kept above :data:`HEADER_HEIGHT` where the
        seats start. The width fits the widest line and changes by steps, so a street
        name one letter longer does not resize the artwork at every action.
        """
        lines = [line for line in self.options.header_lines if line[0]]
        if not lines:
            return QRectF()
        left = min(rect.left() for _text, rect, _font, _color in lines)
        top = min(rect.top() for _text, rect, _font, _color in lines)
        right = max(rect.left() + QFontMetrics(font).horizontalAdvance(text) for text, rect, font, _color in lines)
        bottom = max(rect.bottom() for _text, rect, _font, _color in lines)
        canvas = self.options.canvas_rect
        area = QRectF(
            max(canvas.left() + HEADER_ART_MARGIN, left - HEADER_ART_PAD_X),
            max(canvas.top() + HEADER_ART_MARGIN, top - HEADER_ART_PAD_Y),
            0,
            0,
        )
        width = ceil((right + HEADER_ART_PAD_X - area.left()) / HEADER_ART_WIDTH_STEP) * HEADER_ART_WIDTH_STEP
        area.setWidth(max(0.0, min(width, canvas.right() - HEADER_ART_MARGIN - area.left())))
        area.setHeight(max(0.0, min(bottom + HEADER_ART_PAD_Y, HEADER_HEIGHT) - area.top()))
        return area

    def _draw_header(self, painter: QPainter) -> None:
        """Draw the prepared header lines; their text is computed outside the painter.

        In a tournament, a skin with a ``tournament_header`` layer is painted once behind
        them (#1353). The text stays live, and keeps its colour unless the artwork makes it
        unreadable: a dark skin under a light theme's dark ink, or the reverse. In a cash
        game, or without that layer, the artwork is the skin's background.
        """
        skin = self.options.skin
        under: list[tuple[str, QRectF]] = []
        if skin is not None:
            if skin.draws_background:
                under.append(("background", QRectF(self.options.canvas_rect)))
            area = self._header_area()
            if self.options.is_tournament and skin.draws_header and skin.draw_header(painter, area):
                under.append(("tournament_header", area))
        for text, rect, font, color in self.options.header_lines:
            if skin is not None and under:
                # Each line on what is behind it: a header may have a light band and a dark one.
                # Only what shows counts: a long title is cut by its rectangle and by the canvas.
                written = QRectF(rect.topLeft(), QSizeF(QFontMetrics(font).horizontalAdvance(text), rect.height()))
                written = written.intersected(QRectF(rect)).intersected(QRectF(self.options.canvas_rect))
                color = readable_on(QColor(color).name(), skin.ground(under, written, self.options.background_color))
            painter.setPen(QColor(color))
            painter.setFont(font)
            painter.drawText(rect, Qt.AlignmentFlag.AlignLeft, text)

    # -- board ----------------------------------------------------------------------------------

    def _draw_board(self, painter: QPainter, frame: ReplayFrame, layout: ReplayLayout) -> None:
        # Gather the board as one or more runs (run-it-twice/three stacks).
        runs = []
        single = []
        for street in ("FLOPET", "FLOP", "TURN", "RIVER"):
            if street in frame.render_board and frame.board.get(street):
                single.extend(frame.board[street])
        if frame.base == "stud" and "SEVENTH" in frame.render_board and frame.board.get("SEVENTH"):
            single.extend(frame.board["SEVENTH"])
        if single:
            runs.append(single)
        for r in (1, 2, 3):
            rc = []
            for street in (f"FLOP{r}", f"TURN{r}", f"RIVER{r}"):
                if street in frame.render_board and frame.board.get(street):
                    rc.extend(frame.board[street])
            if rc:
                runs.append(rc)
        # Courchevel: the first flop card (the "flopet") is dealt face-up during
        # pre-flop, before any board street is rendered. Show it on its own only
        # while no street/run board is on screen yet; once the flop (or a run
        # board) appears, the flopet is already part of that board.
        if not runs and (frame.category or "").lower().startswith("cour") and frame.board.get("FLOP"):
            runs.append(list(frame.board["FLOP"][:1]))
        board_cards = [c for run in runs for c in run]

        board_highlight: frozenset[str] = frozenset()
        for fplayer in frame.players:
            if fplayer.is_winner and fplayer.winning_cards:
                board_highlight |= fplayer.winning_cards

        board_area = QRectF()
        if len(runs) <= 1:
            self._draw_cards(
                painter,
                board_cards,
                layout.board_rect,
                overlap=False,
                highlight=board_highlight or None,
            )
            if board_cards:
                card_width = self.options.render_card_width
                strip_width = card_width + (card_width + 4) * (len(board_cards) - 1)
                board_area = QRectF(
                    layout.board_rect.center().x() - strip_width / 2,
                    layout.board_rect.y() - layout.card_height * 0.2,
                    strip_width,
                    layout.card_height * 1.2,
                )
        else:
            # Run-it-twice/three: always stack each run on its own row (even
            # during the run-out, before the winner is known); apply per-run
            # colour/highlight/label once the model has resolved them.
            card_h = self.options.render_card_height
            card_w = self.options.render_card_width
            row_gap = int(card_h * 0.18)
            row_h = card_h + row_gap
            top = layout.board_rect.center().y() - (row_h * len(runs) - row_gap) / 2
            for i, run in enumerate(runs):
                rect = QRectF(layout.board_rect.x(), top + i * row_h, layout.board_rect.width(), card_h)
                info = frame.runs[i] if i < len(frame.runs) else {}
                run_color = info.get("color", RUN_COLORS[i % len(RUN_COLORS)])
                self._draw_cards(
                    painter,
                    run,
                    rect,
                    overlap=False,
                    highlight=info.get("board_highlight") or None,
                    highlight_color=run_color,
                    lift_highlight=False,
                )
                # A double-board bomb pot is simultaneous, not a second runout.
                n_cards = sum(1 for c in run if c not in ("0", "0x", None)) or len(run)
                strip_w = card_w + (card_w + 4) * (n_cards - 1)
                label_kind = "Board" if frame.board_mode == "double" else "Run"
                parts = [f"{label_kind} {i + 1}"]
                if info.get("winner"):
                    parts.append(info["winner"])
                    if info.get("combo"):
                        parts.append(info["combo"])
                label = "\n".join(parts)
                lbl_w = 200
                lbl_right = rect.center().x() - strip_w / 2 - 8
                lbl_rect = QRectF(lbl_right - lbl_w, rect.y() - row_gap, lbl_w, card_h + row_gap)
                drawn_width = card_w + (card_w + 4) * (len(run) - 1)
                strip = QRectF(rect.center().x() - drawn_width / 2, rect.y(), drawn_width, card_h)
                board_area = board_area.united(strip.united(lbl_rect))
                painter.setPen(QColor(run_color) if info.get("winner") else QColor("#9aa5ad"))
                painter.setFont(QFont("Helvetica", max(9, int(card_h * 0.2)), QFont.Weight.Bold))
                painter.drawText(
                    lbl_rect,
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    label,
                )

        # The pots are placed with the bets, once the board is known (#949).
        chips = self.chips
        if chips is not None and not board_area.isNull():
            chips.obstacles.append(board_area)
            chips.board = board_area

    # -- cards ----------------------------------------------------------------------------------

    def _normalized_cards(self, cards: list[str]) -> list[str]:
        return ["0" if card in {"0x", "0", None} else card for card in cards]

    def _visible_cards(self, player: ReplayPlayer, street: str | None, is_final_frame: bool) -> list[str]:
        options = self.options
        gametype = options.gametype
        category = gametype.get("category", "")
        base = gametype.get("base", "")
        is_hero = player.name == options.heroes
        hero_cards_shown = is_hero and options.hero_cards_visible
        show_all_known = not options.show_cards_checked or hero_cards_shown or is_final_frame
        visible_count = visible_hole_card_count(category, street, is_final_frame)
        actual_cards = self._normalized_cards(player.holecards[:visible_count])
        if hero_cards_shown:
            # The hero's own cards are always known, so a trailing unknown card
            # means the history is missing it (e.g. a stud 7th-street down card
            # absent from an anonymized/converted hand). Drop it instead of drawing
            # a misleading face-down back among the hero's revealed cards.
            while actual_cards and actual_cards[-1] in {"0", "0x", ""}:
                actual_cards.pop()
        if show_all_known:
            return actual_cards
        if base == "stud":
            result = []
            for idx, card in enumerate(actual_cards):
                is_closed = (idx == 0) if category == "5_studhi" else (idx in (0, 1, 6))
                if is_closed:
                    result.append("0")
                else:
                    result.append(card)
            return result
        return ["0"] * visible_count

    def _down_card_slots(self) -> frozenset[int]:
        """The face-down positions among a stud player's cards; none for the other games."""
        gametype = self.options.gametype
        return down_card_slots(gametype.get("base"), gametype.get("category"))

    def _draw_cards(
        self,
        painter: QPainter,
        cards: list[str],
        rect: QRectF,
        overlap: bool = True,
        highlight: frozenset | set | None = None,
        dim_others: bool = False,
        lift_up: bool = True,
        highlight_color: str = "#ffd34d",
        lift_highlight: bool = True,
        down_indices: frozenset[int] = frozenset(),
        hidden_indices: frozenset[int] = frozenset(),
    ) -> None:
        if not cards:
            return
        options = self.options
        card_width = options.render_card_width
        card_height = options.render_card_height
        spacing = options.render_card_spacing if overlap else card_width + 4
        total_width = card_width + spacing * (len(cards) - 1)
        x = rect.center().x() - total_width / 2
        y = rect.y()
        highlight = highlight or frozenset()
        # Offset winning cards away from the player's panel so they never slide
        # behind it (panel is above the cards for top seats, below for bottom).
        lift = int(card_height * 0.18) * (-1 if lift_up else 1) if lift_highlight else 0
        down_drop = int(card_height * DOWN_CARD_DROP)
        card_images = options.card_images
        if card_images is None:
            return
        for index, card in enumerate(cards):
            if index in hidden_indices:
                # A slot whose card is still on its way from the deck (#1617).
                x += spacing
                continue
            is_win = card in highlight and card not in {"0", "0x", None}
            is_down = index in down_indices
            card_token = f"T{card[-1]}" if isinstance(card, str) and len(card) == 3 and card.startswith("10") else card
            card_index = Card.encodeCard(card_token)
            pixmap = card_images[card_index]
            card_y = y + lift if is_win else (y + down_drop if is_down else y)
            card_rect = QRectF(x, card_y, card_width, card_height)
            if highlight and not is_win and dim_others:
                # Fade the cards that are not part of the winning combination.
                painter.save()
                painter.setOpacity(0.45)
                painter.drawPixmap(Deck.aspect_fit_rect(pixmap.width(), pixmap.height(), card_rect).toRect(), pixmap)
                painter.restore()
            else:
                painter.drawPixmap(Deck.aspect_fit_rect(pixmap.width(), pixmap.height(), card_rect).toRect(), pixmap)
            if is_down and card not in {"0", "0x", None}:
                # A face-down card the viewer can see: tint it so it reads as one.
                painter.save()
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(*DOWN_CARD_TINT))
                painter.drawRoundedRect(card_rect.adjusted(1, 1, -1, -1), 4, 4)
                painter.restore()
            if is_win:
                pen = QPen(QColor(highlight_color), max(2, int(card_width * 0.06)))
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(card_rect.adjusted(1, 1, -1, -1), 4, 4)
            x += spacing

    def _draw_cards_multi_outline(self, painter, cards, rect, card_colors, lift_up=True) -> None:
        """Draw hole cards where each card may carry several nested outlines, one
        per run whose winning combination it belongs to (run-it-twice/three)."""
        if not cards:
            return
        options = self.options
        card_width = options.render_card_width
        card_height = options.render_card_height
        spacing = options.render_card_spacing
        total_width = card_width + spacing * (len(cards) - 1)
        x = rect.center().x() - total_width / 2
        y = rect.y()
        lift = int(card_height * 0.18) * (-1 if lift_up else 1)
        any_highlight = any(card_colors.get(c) for c in cards)
        pen_w = max(2, int(card_width * 0.06))
        card_images = options.card_images
        if card_images is None:
            return
        for card in cards:
            colors = card_colors.get(card, []) if card not in {"0", "0x", None} else []
            card_y = y + lift if colors else y
            card_rect = QRectF(x, card_y, card_width, card_height)
            pixmap = card_images[Card.encodeCard(card)]
            if any_highlight and not colors:
                painter.save()
                painter.setOpacity(0.45)
                painter.drawPixmap(Deck.aspect_fit_rect(pixmap.width(), pixmap.height(), card_rect).toRect(), pixmap)
                painter.restore()
            else:
                painter.drawPixmap(Deck.aspect_fit_rect(pixmap.width(), pixmap.height(), card_rect).toRect(), pixmap)
            # Nested outlines: one ring per run, inset progressively.
            for depth, color in enumerate(colors):
                inset = 1 + depth * (pen_w + 1)
                painter.setPen(QPen(QColor(color), pen_w))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(card_rect.adjusted(inset, inset, -inset, -inset), 4, 4)
            x += spacing

    def _draw_folded_cards(self, painter, cards, seat, layout, progress) -> None:
        """Draw a folded player's cards as mucked: slide toward the table
        centre, rotate slightly and fade. progress 0..1 drives the animation
        (1.0 = at rest, fully mucked)."""
        if not cards:
            return
        # Smoothstep easing for a natural toss.
        e = progress * progress * (3 - 2 * progress)
        center = layout.table_rect.center()
        cx = seat.cards_rect.center().x()
        cy = seat.cards_rect.center().y()
        offset_x = (center.x() - cx) * 0.20 * e
        offset_y = (center.y() - cy) * 0.20 * e
        painter.save()
        painter.setOpacity(max(0.12, 1.0 - 0.85 * e))
        painter.translate(offset_x, offset_y)
        painter.translate(cx, cy)
        painter.rotate(14 * e)
        painter.translate(-cx, -cy)
        self._draw_cards(painter, cards, seat.cards_rect, overlap=True)
        painter.restore()

    def _draw_discarded_cards(self, painter, cards, count, seat, layout, progress) -> None:
        """Animate a draw player's discarded cards flying off toward the muck.

        Uses the actual cards when known (hero), otherwise ``count`` card backs.
        progress 0..1 drives the toss (fades out as it completes)."""
        n = len(cards) if cards else int(count or 0)
        if n <= 0:
            return
        options = self.options
        draw_cards = list(cards) if cards else ["0"] * n
        card_w = options.render_card_width
        card_h = options.render_card_height
        e = progress * progress * (3 - 2 * progress)  # smoothstep
        center = layout.table_rect.center()
        cx = seat.cards_rect.center().x()
        cy = seat.cards_rect.center().y()
        # Slide toward the centre with a slight upward arc, fading out.
        offset_x = (center.x() - cx) * 0.45 * e
        offset_y = (center.y() - cy) * 0.45 * e - int(card_h * 0.25 * (e - e * e) * 4)
        painter.save()
        painter.setOpacity(max(0.0, 1.0 - e))
        painter.translate(offset_x, offset_y)
        spacing = card_w * 0.5
        total = card_w + spacing * (n - 1)
        x = cx - total / 2
        y = seat.cards_rect.y() - int(card_h * 0.12)
        painter.translate(cx, cy)
        painter.rotate(10 * e)
        painter.translate(-cx, -cy)
        card_images = options.card_images
        if card_images is None:
            painter.restore()
            return
        for c in draw_cards:
            pixmap = card_images[Card.encodeCard(c)]
            card_rect = QRectF(x, y, card_w, card_h)
            painter.drawPixmap(Deck.aspect_fit_rect(pixmap.width(), pixmap.height(), card_rect).toRect(), pixmap)
            x += spacing
        painter.restore()

    def _card_slot_rect(self, count: int, index: int, rect: QRectF) -> QRectF:
        """Where slot ``index`` of ``count`` overlapping hole cards is drawn in ``rect``."""
        options = self.options
        card_w = options.render_card_width
        spacing = options.render_card_spacing
        total = card_w + spacing * (count - 1)
        return QRectF(rect.center().x() - total / 2 + spacing * index, rect.y(), card_w, options.render_card_height)

    @staticmethod
    def arrival_progress(progress: float) -> float:
        """How far the drawn cards have travelled when the draw animation is at ``progress``.

        The discards leave first; the new cards start at :data:`DRAW_ARRIVAL_START`
        and land at 1, eased, so start, middle and end frames are fixed by the
        progress alone.
        """
        t = max(0.0, min(1.0, (progress - DRAW_ARRIVAL_START) / (1.0 - DRAW_ARRIVAL_START)))
        return t * t * (3 - 2 * t)

    def _draw_arriving_cards(self, painter, cards, slots, seat, layout, progress) -> None:
        """The cards just drawn travel from the deck at the table's centre to their slots (#1617).

        Unknown cards are backs; only what the frame shows is drawn face up.
        """
        e = self.arrival_progress(progress)
        card_images = self.options.card_images
        if e <= 0.0 or card_images is None:
            return
        center = layout.table_rect.center()
        painter.save()
        painter.setOpacity(0.35 + 0.65 * e)
        for index in slots:
            if index >= len(cards):
                continue
            target = self._card_slot_rect(len(cards), index, seat.cards_rect)
            start_x = center.x() - target.width() / 2
            start_y = center.y() - target.height() / 2
            rect = QRectF(
                start_x + (target.x() - start_x) * e,
                start_y + (target.y() - start_y) * e,
                target.width(),
                target.height(),
            )
            pixmap = card_images[Card.encodeCard(cards[index])]
            painter.drawPixmap(Deck.aspect_fit_rect(pixmap.width(), pixmap.height(), rect).toRect(), pixmap)
        painter.restore()

    # -- seats ----------------------------------------------------------------------------------

    def _combo_badge(self, player: ReplayPlayer, seat: SeatLayout, card_scale: float):
        """The showdown badge of a seat as ``(rect, text, font)``, or None without one."""
        if not (player.combination or player.hi_winner or player.lo_winner):
            return None
        options = self.options
        combo_font = QFont("Helvetica", max(9, int(10 * card_scale)), QFont.Weight.Bold)
        metrics = QFontMetrics(combo_font)
        combo_text = player.combination or ""
        if player.hi_winner or player.lo_winner:
            result = seat_result(player.hi_winner, player.lo_winner)
            combo_text = f"{combo_text} · {result}" if combo_text else result
        pad_x, pad_y = 10, 5
        pill_w = metrics.horizontalAdvance(combo_text) + pad_x * 2
        pill_h = metrics.height() + pad_y * 2
        # Place the badge beyond the panel (away from the cards) so it never
        # overlaps them; if that would fall off-screen, place it on the other
        # side of the cards (toward the table centre) instead. Winning cards
        # are offset toward the centre, so the inner placement must clear
        # that offset too.
        card_h = options.render_card_height
        lift = int(card_h * 0.18) + 4
        cards_above_panel = seat.cards_rect.center().y() < seat.panel_rect.center().y()
        usable_bottom = options.canvas_height - options.reserved_bottom
        if cards_above_panel:
            outer_top = seat.panel_rect.bottom() + 6
            inner_top = seat.cards_rect.top() - lift - pill_h - 6
        else:
            outer_top = seat.panel_rect.top() - pill_h - 6
            inner_top = seat.cards_rect.bottom() + lift + 6
        top = outer_top
        if top < HEADER_HEIGHT + 2 or top + pill_h > usable_bottom:
            top = inner_top
        top = max(HEADER_HEIGHT + 2, min(top, usable_bottom - pill_h))
        return QRectF(seat.panel_rect.center().x() - pill_w / 2, top, pill_w, pill_h), combo_text, combo_font

    @staticmethod
    def exchange_badge_rect(seat: SeatLayout, text: str, font: QFont) -> QRectF:
        """Where a seat's Draw exchange marker goes: on the panel's top-right corner."""
        metrics = QFontMetrics(font)
        pill_w = metrics.horizontalAdvance(text) + 12
        pill_h = metrics.height() + 4
        panel = seat.panel_rect
        return QRectF(panel.right() - pill_w + 4, panel.top() - pill_h / 2, pill_w, pill_h)

    def _draw_exchange_badge(
        self, painter: QPainter, player: ReplayPlayer, seat: SeatLayout, card_scale: float
    ) -> None:
        """The seat's exchange this round (#1617): PAT, D<n>, or a dashed marker when uncertain.

        A recorded zero, an unreadable count and an unrecorded exchange are drawn
        dashed: the source does not state that the player stood pat.
        """
        text = player.draw_badge or ""
        font = QFont("Helvetica", max(7, int(8 * card_scale)), QFont.Weight.Bold)
        rect = self.exchange_badge_rect(seat, text, font)
        certain = player.draw_status in {"pat", "draw"}
        pen = QPen(QColor("#8fd3ff") if certain else QColor("#c4cdd4"), 1.2)
        if not certain:
            pen.setStyle(Qt.PenStyle.DashLine)
        painter.save()
        painter.setPen(pen)
        painter.setBrush(QColor(12, 30, 44, 235) if certain else QColor(24, 28, 32, 235))
        painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        painter.setPen(QColor("#e6f5ff") if certain else QColor("#c4cdd4"))
        painter.setFont(font)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()

    def seat_line(self, player: ReplayPlayer, width: float, font: QFont) -> str:
        """The name and the stack of a seat in ``width``: a long name is shortened, the stack never is.

        The two are centred in the panel, so a line too long loses both its ends, and a
        stack without its last figures is another number. The font is first made smaller,
        down to :data:`SEAT_LINE_MIN_POINT_SIZE`, and ``font`` is left at the size the line
        needs, to be drawn with; the end of the name goes only when that is not enough.
        Where no letter of the name fits, the stack is written alone.
        """
        stack = self._amount(player.stack)
        metrics = QFontMetrics(font)
        while (
            font.pointSize() > SEAT_LINE_MIN_POINT_SIZE and metrics.horizontalAdvance(f"{player.name}  {stack}") > width
        ):
            font.setPointSize(font.pointSize() - 1)
            metrics = QFontMetrics(font)
        room = int(width - metrics.horizontalAdvance(f"  {stack}"))
        name = metrics.elidedText(player.name, Qt.TextElideMode.ElideRight, max(0, room))
        return stack if name in {"", "…"} else f"{name}  {stack}"

    def _draw_player(
        self,
        painter: QPainter,
        player: ReplayPlayer,
        seat: SeatLayout,
        layout: ReplayLayout,
        street: str | None,
        is_final_frame: bool,
    ) -> None:
        options = self.options
        table_area_height = max(300, options.canvas_height - options.reserved_bottom - HEADER_HEIGHT - TABLE_MARGIN)
        card_scale = max(MIN_CARD_SCALE, min(1.0, layout.table_rect.width() / 880, table_area_height / 520))

        name_font_size = max(8, int(10 * card_scale))
        action_font_size = max(7, int(9 * card_scale))

        panel_color, border, accent = action_colors(player.action, player.justacted)
        text = QColor("#f5f8fa") if player.action != "folds" else accent

        cards = self._visible_cards(player, street, is_final_frame)
        panel_above_cards = seat.panel_rect.center().y() < seat.cards_rect.center().y()
        draw_progress = options.discard_progress.get(player.name)
        arriving = (
            frozenset(player.replaced_slots)
            if player.replaced_slots and draw_progress is not None and draw_progress < 1.0
            else frozenset()
        )
        if player.action == "folds":
            # Folded: muck the cards (slide toward the centre, rotate and fade).
            self._draw_folded_cards(painter, cards, seat, layout, options.fold_progress.get(player.name, 1.0))
        elif is_final_frame and player.hole_run_colors:
            # Run-it: each hole card gets one outline per run it wins (nested).
            self._draw_cards_multi_outline(
                painter,
                cards,
                seat.cards_rect,
                player.hole_run_colors,
                lift_up=not panel_above_cards,
            )
        else:
            highlight = player.winning_cards if (is_final_frame and player.is_winner) else None
            self._draw_cards(
                painter,
                cards,
                seat.cards_rect,
                overlap=True,
                highlight=highlight,
                dim_others=bool(highlight),
                lift_up=not panel_above_cards,
                down_indices=self._down_card_slots(),
                hidden_indices=arriving,
            )
            if arriving:
                self._draw_arriving_cards(painter, cards, sorted(arriving), seat, layout, draw_progress)

        # Draw-game discard: animate the discarded cards flying off to the muck.
        if player.discard_count:
            dprog = options.discard_progress.get(player.name)
            if dprog is not None:
                self._draw_discarded_cards(painter, player.discard_cards, player.discard_count, seat, layout, dprog)

        if player.justacted:
            focus_offset = int(5 * card_scale)
            focus_rect = seat.panel_rect.adjusted(-focus_offset, -focus_offset, focus_offset, focus_offset)
            painter.setPen(QPen(QColor(border.red(), border.green(), border.blue(), 90), int(7 * card_scale)))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(focus_rect, 9, 9)

        skin = options.skin
        if (
            skin is None
            or not skin.draws_player_frame
            or not skin.draw_player_frame(
                painter,
                seat.panel_rect,
                active=player.justacted,
                # The artwork replaces the border that tells a fold from a raise: its lines take that colour.
                # The player who just acted keeps the skin's own: the halo around the panel has the colour.
                tint=border if player.action and not player.justacted else None,
            )
        ):
            painter.setPen(QPen(border, 2.2 if player.justacted else 1.4))
            painter.setBrush(panel_color)
            painter.drawRoundedRect(seat.panel_rect, 6, 6)

        painter.setPen(text)
        name_font = QFont("Helvetica", name_font_size, QFont.Weight.Bold)
        name_rect = QRectF(
            seat.panel_rect.x() + 6,
            seat.panel_rect.y() + 2,
            seat.panel_rect.width() - 12,
            seat.panel_rect.height() * 0.48,
        )
        name_text = self.seat_line(player, name_rect.width(), name_font)
        painter.setFont(name_font)
        painter.drawText(name_rect, Qt.AlignmentFlag.AlignCenter, name_text)

        # The word is translated here only: the code compares and colours ``player.action``.
        action_text = action_label(player.action)
        if player.justacted and player.action == "collected" and player.chips:
            action_text = collected_text(self._amount(player.chips))
        elif player.allin and player.action not in (None, "collected", "folds"):
            action_text = _("%s all-in") % action_text
        if is_final_frame and player.cashout is not None:
            action_text = _("cashout %s") % self._amount(player.cashout)
        if is_final_frame and player.splash:
            # Appended rather than substituted: the seat has to show both, or
            # the amount read off the box no longer matches what the player
            # actually took off the table.
            splash_text = _("+%s splash") % self._amount(player.splash)
            action_text = f"{action_text}  {splash_text}".strip()
        painter.setPen(accent if player.justacted else QColor("#9aa5ad"))
        painter.setFont(QFont("Helvetica", action_font_size, QFont.Weight.DemiBold))
        action_rect = QRectF(
            seat.panel_rect.x() + 6,
            seat.panel_rect.y() + seat.panel_rect.height() * 0.48,
            seat.panel_rect.width() - 12,
            seat.panel_rect.height() * 0.48,
        )
        painter.drawText(action_rect, Qt.AlignmentFlag.AlignCenter, action_text)

        if player.draw_badge:
            self._draw_exchange_badge(painter, player, seat, card_scale)

        badge = self._combo_badge(player, seat, card_scale) if is_final_frame else None
        if badge is not None:
            combo_rect, combo_text, combo_font = badge
            pill_h = combo_rect.height()
            is_win = player.is_winner
            painter.setPen(QPen(QColor("#ffd34d") if is_win else QColor(120, 130, 138), 1.4))
            painter.setBrush(QColor(18, 26, 16, 235) if is_win else QColor(10, 14, 18, 230))
            painter.drawRoundedRect(combo_rect, pill_h / 2, pill_h / 2)
            painter.setPen(QColor("#ffd34d") if is_win else QColor("#c4cdd4"))
            painter.setFont(combo_font)
            painter.drawText(combo_rect, Qt.AlignmentFlag.AlignCenter, combo_text)

        dealer_image = options.dealer_image
        if options.button_seat == player.seat and dealer_image is not None and not dealer_image.isNull():
            dealer_size = max(24, int(DEALER_BUTTON_BASE_SIZE * card_scale))
            dealer_rect = QRectF(
                seat.dealer_pos.x() - dealer_size / 2,
                seat.dealer_pos.y() - dealer_size / 2,
                dealer_size,
                dealer_size,
            )
            if self.chips is not None and self.chips.dealer_rect is not None:
                dealer_rect = self.chips.dealer_rect  # placed clear of the bets (#948)
            painter.drawImage(
                dealer_rect.toRect(),
                dealer_image.scaled(dealer_size, dealer_size, Qt.AspectRatioMode.KeepAspectRatio),
            )

    # -- chips and money -------------------------------------------------------------------------

    def _start_chip_layout(self, frame: ReplayFrame, layout: ReplayLayout, is_final_frame: bool = False) -> None:
        """What the frame's chip groups must stay clear of, before the frame is drawn."""
        options = self.options
        table_area_height = max(300, options.canvas_height - options.reserved_bottom - HEADER_HEIGHT - TABLE_MARGIN)
        card_scale = max(MIN_CARD_SCALE, min(1.0, layout.table_rect.width() / 880, table_area_height / 520))
        chips = ChipFrame(
            geometry=chip_geometry(card_scale),
            felt=layout.table_rect.adjusted(FELT_INSET_X, FELT_INSET_Y, -FELT_INSET_X, -FELT_INSET_Y),
            quantum=replay_quantum(options.is_tournament),
            layout=layout,
        )
        # The desktop HUD is a separate optional pass: only its occupied rectangles
        # arrive here, prepared outside, so the painter never touches the HUD itself.
        chips.obstacles.extend(options.hud_obstacles)
        for player in frame.players:
            seat = layout.seats.get(player.name)
            if seat is None:
                continue
            lift = layout.card_height * 0.2  # winning cards are drawn lifted
            chips.obstacles.append(seat.cards_rect.adjusted(0, -lift, 0, lift))
            chips.obstacles.append(seat.panel_rect)
            # The "Won" amounts must not cover the combination and HI/LO badges.
            badge = self._combo_badge(player, seat, card_scale) if is_final_frame else None
            if badge is not None:
                chips.obstacles.append(badge[0])
        self.chips = chips

    def _place_dealer(self, frame: ReplayFrame, layout: ReplayLayout) -> None:
        """Place the button after the actual board rows have been reserved."""
        chips = self.chips
        if chips is None:
            return
        options = self.options
        button_seat = next(
            (layout.seats.get(player.name) for player in frame.players if player.seat == options.button_seat), None
        )
        dealer_image = options.dealer_image
        if button_seat is not None and dealer_image is not None and not dealer_image.isNull():
            table_area_height = max(300, options.canvas_height - options.reserved_bottom - HEADER_HEIGHT - TABLE_MARGIN)
            card_scale = max(MIN_CARD_SCALE, min(1.0, layout.table_rect.width() / 880, table_area_height / 520))
            dealer_size = max(24, int(DEALER_BUTTON_BASE_SIZE * card_scale))
            centre_pot = QRectF(layout.table_rect.center().x() - 88, layout.table_rect.center().y() - 14, 176, 28)
            chips.dealer_rect = place_marker(
                dealer_size,
                button_seat.dealer_pos,
                chips.felt,
                [*chips.obstacles, layout.board_rect, layout.pot_rect, centre_pot],
                clearance=chips.geometry.diameter * 0.3,
                seat_panel=button_seat.panel_rect,
                bounds=QRectF(
                    0, HEADER_HEIGHT, options.canvas_width,
                    options.canvas_height - options.reserved_bottom - HEADER_HEIGHT,
                ),
            )
            chips.obstacles.append(chips.dealer_rect)

    def _money_font(self, layout: ReplayLayout) -> QFont:
        options = self.options
        table_area_height = max(300, options.canvas_height - options.reserved_bottom - HEADER_HEIGHT - TABLE_MARGIN)
        card_scale = max(MIN_CARD_SCALE, min(1.0, layout.table_rect.width() / 880, table_area_height / 520))
        return QFont("Helvetica", max(8, int(10 * card_scale)), QFont.Weight.Bold)

    def _amount(self, value: Decimal | int | float, *, show_plus: bool = False) -> str:
        """An amount of the hand being replayed, in big blinds when they are shown."""
        return format_replay_amount(
            value, self.options.currency_code, blind=self.options.big_blind, show_plus=show_plus
        )

    def _pot_text(self, pot: Pot) -> str:
        if pot.kind == MAIN:
            return _("Main: %s") % self._amount(pot.amount)
        if pot.kind == SIDE:
            return _("Side %(number)d: %(amount)s") % {"number": pot.number, "amount": self._amount(pot.amount)}
        return _("Pot: %s") % self._amount(pot.amount)

    def _seat_money_text(self, money: SeatMoney) -> str:
        if money.kind == WON:
            return _("Won %s") % self._amount(money.amount)
        if money.kind == RETURNED:
            return _("Returned %s") % self._amount(money.amount)
        return self._amount(money.amount)

    def _place_money(self, money: TableMoney, frame: ReplayFrame, layout: ReplayLayout) -> None:
        """Place every amount of the frame: the settled pots below the board, then each seat's money.

        A seat's money goes on the line from the seat toward the middle of the
        table, as near the seat as is clear of the cards, the seats, the dealer
        button, the board, the pots and the other amounts, and nearer that seat
        than any other. Two boards can leave the felt no such place: it then goes
        against the seat's own cards or panel. Where that is taken too, it goes
        anywhere clear near the line, else it keeps the layout's own spot: the
        amount is always shown.
        """
        chips = self.chips
        if chips is None:
            return
        metrics = QFontMetrics(self._money_font(layout))
        any_seat = next(iter(layout.seats.values()), None)
        height = max(metrics.height() + 6, any_seat.bet_rect.height() if any_seat else 0)
        min_width = any_seat.bet_rect.width() if any_seat else 0
        clearance = chips.geometry.diameter * 0.3

        def size_of(text: str) -> QSizeF:
            return QSizeF(max(min_width, metrics.horizontalAdvance(text) + 20), height)

        if money.pots:
            texts = [self._pot_text(pot) for pot in money.pots]
            sizes = [size_of(text) for text in texts]
            centre = layout.table_rect.center()
            if not chips.board.isNull():
                centre = QPointF(centre.x(), chips.board.bottom() + 18 + height / 2)
            rects = place_row(sizes, centre, chips.felt, chips.obstacles, clearance=clearance)
            if rects is None:
                bounds = QRectF(
                    0, HEADER_HEIGHT, self.options.canvas_width,
                    self.options.canvas_height - self.options.reserved_bottom - HEADER_HEIGHT,
                )
                rects = []
                occupied = list(chips.obstacles)
                for size in sizes:
                    rect = place_in_bounds(size, centre, bounds, occupied)
                    if rect is None:
                        rect = row_rects([size], centre, 1, 8)[0]
                    rects.append(rect)
                    occupied.append(rect)
            for pot, text, rect in zip(money.pots, texts, rects, strict=True):
                chips.pills.append(MoneyPill(rect, text, pot.amount, pot.kind))
                chips.obstacles.append(rect)

        middle = layout.table_rect.center()
        options = self.options
        bounds = QRectF(
            0, HEADER_HEIGHT, options.canvas_width, options.canvas_height - options.reserved_bottom - HEADER_HEIGHT
        )
        bodies = {name: seat.cards_rect.united(seat.panel_rect) for name, seat in layout.seats.items()}
        for player in frame.players:
            seat = layout.seats.get(player.name)
            if seat is None:
                continue
            for item in money.in_front_of(player.name):
                text = self._seat_money_text(item)
                size = size_of(text)
                body = bodies[player.name]
                start = body.center()
                own = nearest_to(body, [other for name, other in bodies.items() if name != player.name])
                rect = (
                    place_along(size, start, middle, chips.felt, chips.obstacles, clearance=clearance, accept=own)
                    or place_beside(
                        size,
                        (seat.cards_rect, seat.panel_rect),
                        middle,
                        bounds,
                        chips.obstacles,
                        clearance=clearance,
                        accept=own,
                    )
                    or place_beside(
                        size,
                        (seat.bet_rect,),
                        middle,
                        bounds,
                        chips.obstacles,
                        clearance=clearance,
                        accept=own,
                    )
                    or place_nearest_on_felt(
                        size,
                        body.center(),
                        chips.felt,
                        chips.obstacles,
                        clearance=clearance,
                        accept=own,
                    )
                )
                if rect is None:
                    continue
                chips.pills.append(MoneyPill(rect, text, item.amount, item.kind, player.name))
                chips.obstacles.append(rect)

    def _draw_chips_beside(self, painter: QPainter, amount, pill: QRectF) -> None:
        """The chips of ``amount`` beside its pill, where they fit; else the amount alone.

        The chips keep their own value in big blinds too (#824): only the pill's
        text follows the toggle.
        """
        chips = self.chips
        if chips is None:
            return
        try:
            stacks = chip_stacks(amount if isinstance(amount, Decimal) else Decimal(str(amount)), chips.quantum)
        except (TypeError, ValueError, ArithmeticError):
            return
        place = place_group(
            group_size(stacks, chips.geometry),
            pill,
            chips.layout.table_rect.center(),
            chips.felt,
            chips.obstacles,
            clearance=chips.geometry.diameter * 0.6,
        )
        if place is None:
            return
        tooltip = composition_text(stacks)
        for rect in draw_stacks(painter, stacks, place, chips.geometry):
            chips.hits.append((rect, tooltip))
        chips.groups.append((place, pill, stacks))
        chips.obstacles.append(place)

    def _draw_money(self, painter: QPainter, layout: ReplayLayout) -> None:
        """Draw every amount placed, then its chips beside it: the seats' first, the pots' last."""
        chips = self.chips
        if chips is None:
            return
        painter.save()
        painter.setFont(self._money_font(layout))
        for pill in chips.pills:
            winnings = pill.kind == WON
            painter.setPen(QPen(QColor("#ffd34d"), 1.4) if winnings else Qt.PenStyle.NoPen)
            painter.setBrush(QColor(18, 26, 16, 235) if winnings else QColor(8, 12, 15, 205))
            painter.drawRoundedRect(pill.rect, 8, 8)
            painter.setPen(QColor("#c4cdd4") if pill.kind == RETURNED else QColor("#ffe769"))
            painter.drawText(pill.rect, Qt.AlignmentFlag.AlignCenter, pill.text)
        painter.restore()
        for pill in sorted(chips.pills, key=lambda pill: pill.kind in (POT, MAIN, SIDE)):
            self._draw_chips_beside(painter, pill.amount, pill.rect)
