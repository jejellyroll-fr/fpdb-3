#!/usr/bin/env python
from __future__ import annotations

# Copyright 2010-2011 Maxime Grandchamp
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, version 3 of the License.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.
# In the "official" distribution you can find the license in agpl-3.0.txt.
# Note that this now contains the replayer only! The list of hands has been moved to GuiHandViewer by zarturo.
import copy
import itertools
import os
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from functools import partial
from math import cos, hypot, pi, sin
from typing import Any

import defusedxml.ElementTree
from PySide6.QtCore import QEvent, QMargins, QPointF, QRectF, QSize, QSizeF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpacerItem,
    QSplitter,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy import SQL, Card, Configuration, Database, Deck, Hand, color_contrast, hud_presentation
from fpdb_3_legacy.action_events import cap_limit_cents, pot_seed_cents
from fpdb_3_legacy.equity import EquityUnavailableError, calculate_equity, fusion_pockets
from fpdb_3_legacy.hand_review_dialog import HandReviewDialog
from fpdb_3_legacy.hand_review_pane import HandReviewPane, repository_for
from fpdb_3_legacy.hand_share import big_blind, game_name, supports_bb_amounts
from fpdb_3_legacy.hand_share_dialog import HandShareDialog
from fpdb_3_legacy.http_capture_ofc import OFCHand, build_ofc_hand, load_ofc_hand
from fpdb_3_legacy.hud_point_in_time import spec_for_hand
from fpdb_3_legacy.hud_situation import HudSituationResolver
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import format_currency, format_number, format_utc_datetime
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.replay_chip_series import ChipSeries
from fpdb_3_legacy.replay_context import (
    STEP_ACTION,
    STEP_END,
    STEP_PHASE,
    ReplayContext,
    ReplayContexts,
    ReplayStep,
    stored_table_size,
)
from fpdb_3_legacy.replay_down_cards import DOWN_CARD_DROP, DOWN_CARD_TINT, down_card_slots
from fpdb_3_legacy.replay_history import ACTION, PHASE, replay_history_entries
from fpdb_3_legacy.replay_history_dialog import ReplayHistoryDialog
from fpdb_3_legacy.replay_hud_model import (
    HUD_NO_CUTOFF,
    HUD_OFF,
    HUD_REFUSED,
    BlockSize,
    HudProfile,
    HudRect,
    HudSeat,
    PlacedBlock,
    Placement,
    ReplayHudView,
    SeatReadout,
    build_hud_view,
    is_table_rule,
    layout_obstacles,
    place_blocks,
    placement_slots,
    resolve_profile,
    street_context,
)
from fpdb_3_legacy.replay_hud_reader import ReplayHudService, live_session_reason
from fpdb_3_legacy.replay_inspector import (
    INSPECTOR_COLLAPSED_WIDTH,
    INSPECTOR_MIN_WIDTH,
    ReplayInspector,
    TimelineRow,
)
from fpdb_3_legacy.replay_population import WINDOW_ALL, ReplayPopulationSpec
from fpdb_3_legacy.replay_skin_renderer import ReplaySkinRenderer, load_skin_renderer
from fpdb_3_legacy.replay_stat_inventory import AVAILABLE
from fpdb_3_legacy.replay_tourney_header import TourneyHeader, load_tourney_header
from fpdb_3_legacy.replayer_chip_painter import (
    ChipFrame,
    MoneyPill,
    centred,
    chip_geometry,
    draw_stacks,
    group_size,
    place_along,
    place_group,
    place_marker,
    place_row,
    row_rects,
)
from fpdb_3_legacy.replayer_chips import chip_stacks, composition_text, replay_quantum
from fpdb_3_legacy.replayer_decision import HeroDecision, action_decision, hero_decision
from fpdb_3_legacy.replayer_money import MAIN, POT, RETURNED, SIDE, WON, Pot, SeatMoney, TableMoney, table_money
from fpdb_3_legacy.replayer_panel import (
    CallFigures,
    DecisionPanel,
    PanelSection,
    actor_section,
    bet_section,
    bounty_section,
    cash_allin_section,
    icm_section,
    spr_section,
)

# import L10n
# _ = L10n.get_translation()


log = get_logger("gui_replayer")

CARD_HEIGHT = 90
CARD_WIDTH = 70
PLAYER_PANEL_WIDTH = 184
PLAYER_PANEL_HEIGHT = 50
CONTROL_RESERVED_HEIGHT = 175
INSPECTOR_DEFAULT_WIDTH = 370
CANVAS_BOTTOM_MARGIN = 12  # under the table in its own canvas: the controls are below it
HEADER_HEIGHT = 92
TIMELINE_WIDTH = 280
TIMELINE_MIN_WINDOW_WIDTH = 1500
TABLE_MARGIN = 28
CARD_SPACING_RATIO = 0.52
MAX_VISIBLE_HOLE_CARDS = 7
MIN_CARD_SCALE = 0.58
CONTROL_BUTTON_MIN_WIDTH = 118
DEALER_BUTTON_BASE_SIZE = 32

#: Button ink is aimed this far above the WCAG text floor (#1151). Measured on the
#: offscreen renderer: aiming at exactly TEXT_MIN leaves the thinnest declared pair
#: at 4.57:1 (light_blue normal button) and 4.69:1 (dark_teal active button), under
#: 0.2:1 of headroom. The pixel instrument recovers the declared ink exactly here
#: (21+ pure-ink pixels per label, so no antialiasing drop was observed), but CI also
#: renders on Linux and Windows, where font rasterisation differs and cannot be
#: measured from this session; the margin lifts the declared pair to 5.16:1/5.62:1 so
#: the rendered pair stays above the floor on any renderer. Same margin #1180 measured
#: for the starting-hands cells.
BUTTON_INK_MIN_RATIO = color_contrast.TEXT_MIN + 0.5

_RANK_VALUE = {r: i for i, r in enumerate("23456789TJQKA", start=2)}

# The first betting round of each game family: SPR there is measured against
# the blinds, antes or bring-in only, so the replayer shows it from the next
# street on (#826). The hand's own actionStreets take precedence.
_FIRST_ROUND_STREETS = frozenset({"BLINDSANTES", "PREFLOP", "DEAL", "SECOND", "THIRD"})
DECISION_LINE_COLOR = "#7dd3fc"


def format_spr(values: tuple[Decimal, ...]) -> str:
    """One SPR, or the range of the per-opponent SPRs of a multiway pot.

    A matchup already all-in (nothing behind at the start of the street) has
    no decision left and is left out; with none left the text is empty.
    """

    def short(value: Decimal) -> str:
        return format_number(value, 2).rstrip("0").rstrip(".,")

    values = tuple(value for value in values if value > 0)
    if not values:
        return ""
    low, high = short(min(values)), short(max(values))
    return low if low == high else f"{low}–{high}"


def _is_real_card(card: str) -> bool:
    return bool(card) and card not in {"0", "0x"} and len(card) == 2 and card[0] in _RANK_VALUE


def format_replay_amount(
    value: Decimal | int | float, currency: str, blind: Decimal | None = None, *, show_plus: bool = False
) -> str:
    """Format real money with its currency and tournament/play chips as numbers.

    With *blind*, the amount is counted in big blinds instead (#824): rounded to
    the hundredth, without trailing zeros, as the shared hand writes it.
    """
    if blind:
        ratio = (Decimal(str(value)) / blind).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP).normalize()
        decimals = max(0, -int(ratio.as_tuple().exponent))
        return f"{format_number(ratio, decimals, show_plus=show_plus)} BB"
    if currency in {"", "T$", "play"}:
        return format_number(value, show_plus=show_plus)
    return format_currency(value, currency, show_plus=show_plus)


def replay_hero_equity(frame, hero_name: str, game: str, *, backend=None, iterations: int = 20_000) -> Decimal | None:
    """Return hero equity for a replay frame when every live pocket is known."""
    estimate = replay_hero_estimate(frame, hero_name, game, backend=backend, iterations=iterations)
    return estimate[0] if estimate is not None else None


def replay_hero_estimate(
    frame, hero_name: str, game: str, *, backend=None, iterations: int = 20_000
) -> tuple[Decimal, bool | None] | None:
    """Hero equity for a replay frame, and whether every board was enumerated (False: simulated)."""
    active_players = [player for player in frame.players if player.action != "folds"]
    if len(active_players) < 2:
        return None
    pockets: list[list[str]] = []
    hero_index = None
    for player in active_players:
        cards = list(player.holecards or [])
        if not cards or not all(_is_real_card(card) for card in cards):
            return None
        if player.name == hero_name:
            hero_index = len(pockets)
        pockets.append(cards)
    if hero_index is None:
        return None

    board: list[str] = []
    visible_streets = set(frame.render_board or ())
    for street in ("FLOP", "TURN", "RIVER"):
        if street in visible_streets:
            board.extend(card for card in (frame.board.get(street) or []) if _is_real_card(card))
    try:
        if game == "fusion":
            # The replay players hold their final Fusion pockets from the start;
            # the engine deals the hole cards still to come (#818).
            pockets = fusion_pockets(pockets, board)
        result = calculate_equity(game, pockets, board, iterations=iterations, backend=backend)
    except (EquityUnavailableError, RuntimeError, ValueError):
        return None
    return result.players[hero_index].equity, getattr(result, "exhaustive", None)


def _rank_five(cards: list[str]) -> tuple:
    """Return a comparable strength tuple for exactly five cards (high hand)."""
    values = sorted((_RANK_VALUE[c[0]] for c in cards), reverse=True)
    suits = [c[1] for c in cards]
    counts = Counter(values)
    # (count, value) sorted so pairs/trips lead, then kickers by value.
    by_count = sorted(values, key=lambda v: (counts[v], v), reverse=True)
    is_flush = len(set(suits)) == 1
    distinct = sorted(set(values), reverse=True)
    straight_high = 0
    if {14, 5, 4, 3, 2}.issubset(set(values)):
        straight_high = 5  # wheel
    for i in range(len(distinct) - 4 + 1):
        window = distinct[i : i + 5]
        if len(window) == 5 and window[0] - window[4] == 4:
            straight_high = max(straight_high, window[0])
            break
    count_sig = sorted(counts.values(), reverse=True)
    if is_flush and straight_high:
        category = 8
    elif count_sig == [4, 1]:
        category = 7
    elif count_sig == [3, 2]:
        category = 6
    elif is_flush:
        category = 5
    elif straight_high:
        category = 4
    elif count_sig == [3, 1, 1]:
        category = 3
    elif count_sig == [2, 2, 1]:
        category = 2
    elif count_sig == [2, 1, 1, 1]:
        category = 1
    else:
        category = 0
    if category in (4, 8):
        return (category, [straight_high])
    return (category, by_count)


def best_hand(holecards: list[str], board: list[str], base: str, category: str):
    """Return (rank_tuple, frozenset_of_cards) for the best high hand, or
    (None, frozenset()) when it cannot be resolved.

    Respects the game rules: Omaha-style games must use exactly two hole cards
    and three board cards; flop games (hold'em) use any five of hole+board;
    stud/draw use the best five hole cards.
    """
    hole = [c for c in holecards if _is_real_card(c)]
    board = [c for c in board if _is_real_card(c)]
    cat = (category or "").lower()
    omaha_like = any(k in cat for k in ("omaha", "cour", "fusion", "irish"))

    best: tuple[tuple, frozenset[str]] | None = None
    if base == "hold" and omaha_like:
        if len(hole) < 2 or len(board) < 3:
            return (None, frozenset())
        for h2 in itertools.combinations(hole, 2):
            for b3 in itertools.combinations(board, 3):
                five = list(h2) + list(b3)
                rank = _rank_five(five)
                if best is None or rank > best[0]:
                    best = (rank, frozenset(five))
    elif base == "hold":
        pool: list[str] = hole + board
        if len(pool) < 5:
            return (None, frozenset())
        for five_cards in itertools.combinations(pool, 5):
            rank = _rank_five(list(five_cards))
            if best is None or rank > best[0]:
                best = (rank, frozenset(five_cards))
    else:  # stud / draw: hole cards only
        pool = hole
        if len(pool) < 5:
            return (None, frozenset(pool))
        for five_cards in itertools.combinations(pool, 5):
            rank = _rank_five(list(five_cards))
            if best is None or rank > best[0]:
                best = (rank, frozenset(five_cards))
    return best if best else (None, frozenset())


def best_hand_cards(holecards: list[str], board: list[str], base: str, category: str) -> frozenset:
    """Return only the cards forming the best high hand (see ``best_hand``)."""
    return best_hand(holecards, board, base, category)[1]


def best_low_hand(holecards: list[str]) -> tuple[tuple[int, ...] | None, frozenset[str]]:
    """Return the best qualifying five-card Ace-to-five low for Stud Hi/Lo."""
    cards = [c for c in holecards if _is_real_card(c)]
    best: tuple[tuple[int, ...], frozenset[str]] | None = None
    for combination in itertools.combinations(cards, 5):
        values = [1 if card[0] == "A" else _RANK_VALUE[card[0]] for card in combination]
        if len(set(values)) != 5 or max(values) > 8:
            continue
        rank = tuple(sorted(values, reverse=True))
        candidate = (rank, frozenset(combination))
        if best is None or rank < best[0]:
            best = candidate
    return best if best else (None, frozenset())


def stud_hilo_winners(
    players: list[ReplayPlayer],
    pots: list[tuple[Any, set[str]]] | None = None,
) -> tuple[set[str], set[str], dict[str, frozenset[str]]]:
    """Evaluate Stud Hi/Lo winners and cards used, per eligible pot."""
    contenders = [
        player
        for player in players
        if player.action != "folds" and len([c for c in player.holecards if _is_real_card(c)]) >= 5
    ]
    scopes = [contenders]
    if pots:
        pot_scopes = []
        for _amount, participants in pots:
            eligible = [player for player in contenders if player.name in participants]
            # A one-player scope is an uncontested award (for example, a
            # side pot left after the other contributors folded), not a
            # showdown comparison. Keep ``is_winner`` based on collectees,
            # but do not invent HI/LO results or highlights for that scope.
            if len(eligible) >= 2:
                pot_scopes.append(eligible)
        # When pots are available, an all-singleton list must not fall back to
        # comparing every table player as one field.
        scopes = pot_scopes
    high_winners = set()
    low_winners = set()
    used_cards: dict[str, frozenset[str]] = {}
    for scope in scopes:
        high: dict[str, tuple[tuple, frozenset[str]]] = {}
        low: dict[str, tuple[tuple[int, ...], frozenset[str]]] = {}
        for player in scope:
            high_rank, high_cards = best_hand(player.holecards, [], "stud", "studhilo")
            if high_rank is not None:
                high[player.name] = (high_rank, high_cards)
            low_rank, low_cards = best_low_hand(player.holecards)
            if low_rank is not None:
                low[player.name] = (low_rank, low_cards)
        if high:
            best_rank = max(rank for rank, _cards in high.values())
            winners = {name for name, (rank, _cards) in high.items() if rank == best_rank}
            high_winners |= winners
            for name in winners:
                used_cards[name] = used_cards.get(name, frozenset()) | high[name][1]
        if low:
            best_rank = min(rank for rank, _cards in low.values())
            winners = {name for name, (rank, _cards) in low.items() if rank == best_rank}
            low_winners |= winners
            for name in winners:
                used_cards[name] = used_cards.get(name, frozenset()) | low[name][1]
    return high_winners, low_winners, used_cards


_CATEGORY_NAMES = {
    8: "Straight Flush",
    7: "Four of a Kind",
    6: "Full House",
    5: "Flush",
    4: "Straight",
    3: "Three of a Kind",
    2: "Two Pair",
    1: "Pair",
    0: "High Card",
}


def hand_category_name(rank) -> str:
    """Human-readable name for a rank tuple returned by ``best_hand``."""
    if not rank:
        return ""
    return _CATEGORY_NAMES.get(rank[0], "")


# Distinct outline colours per run (run 1, 2, 3) for run-it-twice/three boards:
# run 1 = yellow, run 2 = violet, run 3 = blue.
RUN_COLORS = ("#ffd34d", "#c08bff", "#4dd2ff")


@dataclass(frozen=True)
class SeatAnchor:
    """Seat location normalized around the table ellipse."""

    x: float
    y: float


@dataclass
class SeatLayout:
    seat: int
    center: QPointF
    cards_rect: QRectF
    panel_rect: QRectF
    bet_rect: QRectF
    dealer_pos: QPointF


@dataclass
class ReplayLayout:
    table_rect: QRectF
    board_rect: QRectF
    pot_rect: QRectF
    timeline_rect: QRectF
    card_width: int
    card_height: int
    card_spacing: float
    seats: dict[str, SeatLayout] = field(default_factory=dict)


@dataclass
class ReplayPlayer:
    name: str
    seat: int
    stack: Decimal
    chips: Decimal
    action: str | None
    justacted: bool
    holecards: list[str]
    allin: bool = False
    # Showdown info (only populated on the final frame).
    combination: str | None = None
    winning_cards: frozenset[str] = field(default_factory=frozenset)
    is_winner: bool = False
    hi_winner: bool = False
    lo_winner: bool = False
    cashout: Decimal | None = None
    # Splash collected from the room, kept apart from `chips` because it is not
    # won from the other players and does not balance against the betting.
    splash: Decimal | None = None
    # Draw games: cards discarded on the frame the player just drew (the actual
    # cards for the hero, otherwise an empty list with discard_count set).
    discard_count: int = 0
    discard_cards: list[str] = field(default_factory=list)
    # Run-it-twice/three: hole card -> list of run outline colours (one per run
    # whose winning combination this card is part of).
    hole_run_colors: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class ReplayFrame:
    street: str | None
    board: dict[str, list[str]]
    render_board: set[str]
    pot: Decimal
    players: list[ReplayPlayer]
    pots: list[tuple[str, Decimal]] = field(default_factory=list)
    # Run-it boards: one dict per run with color/board_highlight/winner/combo.
    runs: list[dict[str, Any]] = field(default_factory=list)
    # ``double`` reveals parallel boards street-by-street; ``run`` reveals
    # sequential runouts. Both reuse the same Boards storage representation.
    board_mode: str = "single"
    # Game category (e.g. "cour_hi"); used to expose the Courchevel flopet pre-flop.
    category: str = ""
    base: str = ""


@dataclass
class ReplayModel:
    hand: Any
    info: str
    states: list[Any]
    seen_streets: set[str]
    # One step per state: what it shows and how many actions it has applied,
    # the frame mapping of the replay context contract (#984).
    steps: list[ReplayStep] = field(default_factory=list)


def replay_street_groups(hand: Any) -> list[tuple[str, ...]]:
    """Return replay phases, grouping bomb-pot boards by poker street.

    Database reconstruction represents every multiboard hand as numbered
    streets. A true RIT is sequential (run 1, then run 2), while a double-board
    bomb pot deals both flops, both turns and both rivers in parallel.
    """
    streets = list(getattr(hand, "allStreets", []) or [])
    if not getattr(hand, "bombPot", 0):
        return [(street,) for street in streets]
    numbered = {street for street in streets if street in GuiReplayer._RUN_IT_STREETS}
    if not numbered:
        return [(street,) for street in streets]
    first = min(streets.index(street) for street in numbered)
    prefix = [(street,) for street in streets[:first] if street not in numbered]
    groups = [
        tuple(f"{phase}{run}" for run in (1, 2, 3) if f"{phase}{run}" in numbered)
        for phase in ("FLOP", "TURN", "RIVER")
    ]
    suffix = [(street,) for street in streets[first:] if street not in numbered]
    return prefix + [group for group in groups if group] + suffix


def replay_button_streets(hand: Any) -> list[str]:
    """Return navigation phases matching the replay model's visible states."""
    groups = replay_street_groups(hand)[1:]
    if not getattr(hand, "bombPot", 0):
        return [group[0] for group in groups]
    return [group[0].rstrip("123") if len(group) > 1 else group[0] for group in groups]


@dataclass
class OFCReplayState:
    round_index: int
    phase: str
    rounds: list
    current_round: dict | None
    visible_rows: dict[str, dict[str, list[str]]]
    actor: str | None = None
    pending_cards: list[str] = field(default_factory=list)
    placed_cards: list[str] = field(default_factory=list)
    discarded_cards: list[str] = field(default_factory=list)
    private_pending: bool = True


def hidden_card_count(category: str, known_cards: list[str] | None = None) -> int:
    """Return the number of card backs to show for a hidden hand."""
    normalized = (category or "").lower()
    if normalized in {"holdem", "fusion", "6_holdem", "aof_holdem"}:
        return 2
    if normalized == "2_holdem":
        return 3
    if normalized in {"omahahi", "omahahilo", "irish", "aof_omaha"}:
        return 4
    if normalized in {"5_omahahi", "5_omaha8", "cour_hi", "cour_hilo"}:
        return 5
    if normalized == "6_omahahi":
        return 6
    # A game this list has never heard of still deals a known number of cards,
    # and Card.games knows it. Falling straight through to the cards already
    # revealed meant a game absent from the list drew none at all: All-in or
    # Fold Omaha came up with empty seats, board and all.
    game_def = Card.games.get(normalized)
    if game_def:
        return game_def[5][0][1]
    return max(0, len(known_cards or []))


def visible_hole_card_count(category: str, street: str | None, final_frame: bool = False) -> int:
    """Return how many player cards belong on screen at this replay street."""
    normalized = (category or "").lower()
    normalized_street = (street or "").upper()
    if normalized == "fusion":
        if final_frame:
            return 4
        if normalized_street in {"FLOP"}:
            return 3
        if normalized_street in {"TURN", "RIVER"}:
            return 4
        return 2

    # Check Card.games to see base game type
    game_def = Card.games.get(normalized)
    if game_def:
        base = game_def[0]
        if base == "stud":
            street_dict = game_def[3]
            if normalized_street in street_dict:
                idx = street_dict[normalized_street]
                rng = game_def[5][idx]
                return rng[1] - rng[0]
            else:
                if normalized == "5_studhi":
                    return 5 if final_frame else 2
                return 7 if final_frame else 3
        elif base == "draw":
            street_dict = game_def[3]
            if normalized_street in street_dict:
                idx = street_dict[normalized_street]
                rng = game_def[5][idx]
                return rng[1] - rng[0]
            else:
                if normalized == "badugi":
                    return 4
                return 5

    if final_frame:
        return hidden_card_count(normalized)
    return hidden_card_count(normalized)


def action_colors(action: str | None, highlighted: bool = False) -> tuple[QColor, QColor, QColor]:
    """Return panel, border and accent colors for a player/action state."""
    normalized = (action or "").lower()
    if normalized == "folds":
        return QColor("#2a2226"), QColor("#ff6f79"), QColor("#ff6f79")
    if normalized in {"bets", "raises"}:
        return QColor("#202735"), QColor("#d45aff"), QColor("#ffe769")
    if normalized in {"calls", "checks"}:
        return QColor("#17252a"), QColor("#58d68d"), QColor("#9ee8b6")
    if normalized == "collected":
        return QColor("#1d2b21"), QColor("#ffd84a"), QColor("#ffe769")
    if "blind" in normalized or normalized in {"ante", "both", "bringin"}:
        return QColor("#202735"), QColor("#6aa9ff"), QColor("#a9d1ff")
    if highlighted:
        return QColor("#202735"), QColor("#d45aff"), QColor("#ffe769")
    return QColor("#1c252b"), QColor("#5c6870"), QColor("#9aa5ad")


#: What a value's text is coloured: a thin sample warns, a solid one is plain, and
#: a value that is not available is muted rather than hidden.
_HUD_TONE_COLORS = {
    "low": hud_presentation.SAMPLE_LOW_COLOR,
    "mid": hud_presentation.SAMPLE_MID_COLOR,
    "high": hud_presentation.SAMPLE_HIGH_COLOR,
}


def _hud_cell_color(cell: Any) -> str:
    """One cell's text colour: its sample band when it has one, else readable or muted."""
    if cell.tone in _HUD_TONE_COLORS:
        return _HUD_TONE_COLORS[cell.tone]
    return "#e6edf3" if cell.availability == AVAILABLE else "#9aa5ad"


def seat_anchors(player_count: int) -> list[SeatAnchor]:
    """Return clockwise anchors with seat zero at the hero/bottom position."""
    if player_count <= 0:
        return []
    if player_count == 1:
        return [SeatAnchor(0.0, 1.0)]
    anchors = []
    for index in range(player_count):
        angle = pi / 2 + (2 * pi * index / player_count)
        anchors.append(SeatAnchor(cos(angle), sin(angle)))
    return anchors


def build_replay_layout(
    width: int,
    height: int,
    player_names: list[str],
    hero_name: str | None = None,
    category: str = "",
    *,
    timeline: bool = True,
    reserved_bottom: int = CONTROL_RESERVED_HEIGHT,
) -> ReplayLayout:
    """Compute a responsive table layout independent from the old fixed pixels.

    The replayer paints the table in a canvas of its own beside the inspector
    (#872): no timeline to leave room for, and the controls are below it.
    """
    usable_bottom = height - reserved_bottom
    has_timeline = timeline and width >= TIMELINE_MIN_WINDOW_WIDTH
    timeline_width = min(340, max(260, int(width * 0.16))) if has_timeline else 0
    right_reserved = timeline_width + TABLE_MARGIN * 2 if has_timeline else TABLE_MARGIN
    table_area_width = max(360, width - TABLE_MARGIN - right_reserved)
    table_area_height = max(300, usable_bottom - HEADER_HEIGHT - TABLE_MARGIN)

    table_width = min(table_area_width * 0.72, table_area_height * 1.62)
    table_width = max(420, table_width)
    table_height = table_width * 0.55
    if table_height > table_area_height:
        table_height = table_area_height
        table_width = table_height / 0.55

    table_x = TABLE_MARGIN + (table_area_width - table_width) / 2
    table_y = HEADER_HEIGHT + (table_area_height - table_height) / 2
    table_rect = QRectF(table_x, table_y, table_width, table_height)

    card_scale = max(MIN_CARD_SCALE, min(1.0, table_width / 880, table_area_height / 520))
    card_width = int(CARD_WIDTH * card_scale)
    card_height = int(CARD_HEIGHT * card_scale)
    card_spacing = card_width * CARD_SPACING_RATIO

    board_width = min(card_width * 5 + 20, table_width * 0.46)
    board_rect = QRectF(
        table_rect.center().x() - board_width / 2,
        table_rect.center().y() - card_height / 2 - table_rect.height() * 0.04,
        board_width,
        card_height,
    )
    pot_rect = QRectF(
        table_rect.center().x() - 80,
        board_rect.y() + board_rect.height() + 18,
        160,
        28,
    )
    timeline_rect = QRectF(
        width - timeline_width - 16,
        HEADER_HEIGHT,
        timeline_width,
        max(180, usable_bottom - HEADER_HEIGHT - 18),
    )
    if not has_timeline:
        timeline_rect = QRectF()

    ordered_names = list(player_names)
    if hero_name in ordered_names:
        hero_index = ordered_names.index(hero_name)
        ordered_names = ordered_names[hero_index:] + ordered_names[:hero_index]

    seats = {}
    rx = table_rect.width() * 0.56
    ry = table_rect.height() * 0.62

    panel_w = max(130, int(PLAYER_PANEL_WIDTH * card_scale))
    panel_h = max(38, int(PLAYER_PANEL_HEIGHT * card_scale))

    num_cards = hidden_card_count(category) if category else 4
    num_cards = max(2, num_cards)
    card_w = card_width + (num_cards - 1) * card_spacing
    card_h = card_height

    panel_offset_y = int(24 * card_scale)

    for index, name in enumerate(ordered_names):
        anchor = seat_anchors(len(ordered_names))[index]
        center = QPointF(
            table_rect.center().x() + anchor.x * rx,
            table_rect.center().y() + anchor.y * ry,
        )
        panel_rect = QRectF(center.x() - panel_w / 2, center.y() + panel_offset_y, panel_w, panel_h)
        cards_rect = QRectF(center.x() - card_w / 2, center.y() - card_h / 2, card_w, card_h)
        if anchor.y > 0.6:
            cards_rect.moveTop(center.y() - card_h - int(4 * card_scale))
            panel_rect.moveTop(cards_rect.bottom() + int(6 * card_scale))
        elif anchor.y < -0.6:
            panel_rect.moveTop(center.y() - panel_h - int(36 * card_scale))
            cards_rect.moveTop(panel_rect.bottom() + int(6 * card_scale))
        elif anchor.x > 0:
            panel_rect.moveLeft(center.x() - panel_w * 0.34)
            cards_rect.moveLeft(panel_rect.center().x() - card_w / 2)
            cards_rect.moveTop(panel_rect.y() - card_h - int(6 * card_scale))
        elif anchor.x < 0:
            panel_rect.moveLeft(center.x() - panel_w * 0.66)
            cards_rect.moveLeft(panel_rect.center().x() - card_w / 2)
            cards_rect.moveTop(panel_rect.y() - card_h - int(6 * card_scale))

        panel_rect.moveTop(max(HEADER_HEIGHT + 6, min(panel_rect.y(), usable_bottom - panel_h - 10)))
        cards_rect.moveTop(max(HEADER_HEIGHT + 6, min(cards_rect.y(), usable_bottom - card_h - 16)))
        panel_rect.moveLeft(max(8, min(panel_rect.x(), width - right_reserved - panel_w - 8)))
        cards_rect.moveLeft(max(8, min(cards_rect.x(), width - right_reserved - cards_rect.width() - 8)))
        if panel_rect.intersects(cards_rect):
            if anchor.y > 0.6:
                cards_rect.moveBottom(panel_rect.top() - int(6 * card_scale))
            elif anchor.y < -0.6:
                cards_rect.moveTop(panel_rect.bottom() + int(6 * card_scale))
            else:
                cards_rect.moveBottom(panel_rect.top() - int(6 * card_scale))
        cards_rect.moveTop(max(HEADER_HEIGHT + 6, min(cards_rect.y(), usable_bottom - card_h - 16)))
        cards_rect.moveLeft(panel_rect.center().x() - cards_rect.width() / 2)
        cards_rect.moveLeft(max(8, min(cards_rect.x(), width - right_reserved - cards_rect.width() - 8)))
        panel_rect.moveLeft(cards_rect.center().x() - panel_w / 2)
        panel_rect.moveLeft(max(8, min(panel_rect.x(), width - right_reserved - panel_w - 8)))

        bet_x = table_rect.center().x() + anchor.x * table_rect.width() * 0.26
        bet_y = table_rect.center().y() + anchor.y * table_rect.height() * 0.28
        if abs(anchor.y) < 0.35:
            bet_y += int(24 * card_scale) if index % 2 else int(-24 * card_scale)
        if abs(anchor.x) < 0.35:
            bet_x += int(48 * card_scale) if index % 2 else int(-48 * card_scale)
        if anchor.y > 0.6:
            bet_y = min(bet_y, cards_rect.y() - int(24 * card_scale))
        elif anchor.y < -0.6:
            bet_y = max(bet_y, cards_rect.bottom() + int(24 * card_scale))

        dealer_x = table_rect.center().x() + anchor.x * table_rect.width() * 0.38
        dealer_y = table_rect.center().y() + anchor.y * table_rect.height() * 0.38
        dealer_pos = QPointF(dealer_x, dealer_y)
        dealer_size = int(DEALER_BUTTON_BASE_SIZE * card_scale)
        dealer_rect = QRectF(
            dealer_pos.x() - dealer_size / 2,
            dealer_pos.y() - dealer_size / 2,
            dealer_size,
            dealer_size,
        )
        if dealer_rect.intersects(cards_rect.adjusted(-4, -4, 4, 4)):
            shift_x = table_rect.center().x() - dealer_pos.x()
            shift_y = table_rect.center().y() - dealer_pos.y()
            shift_length = max(1.0, hypot(shift_x, shift_y))
            shift_distance = int(42 * card_scale)
            dealer_pos = QPointF(
                dealer_pos.x() + shift_x / shift_length * shift_distance,
                dealer_pos.y() + shift_y / shift_length * shift_distance,
            )

        bet_w = int(88 * card_scale)
        bet_h = int(26 * card_scale)
        seats[name] = SeatLayout(
            seat=index,
            center=center,
            cards_rect=cards_rect,
            panel_rect=panel_rect,
            bet_rect=QRectF(bet_x - bet_w / 2, bet_y - bet_h / 2, bet_w, bet_h),
            dealer_pos=dealer_pos,
        )

    return ReplayLayout(
        table_rect=table_rect,
        board_rect=board_rect,
        pot_rect=pot_rect,
        timeline_rect=timeline_rect,
        card_width=card_width,
        card_height=card_height,
        card_spacing=card_spacing,
        seats=seats,
    )


def order_players_clockwise(players: list[ReplayPlayer], hero_name: str | None = None) -> list[ReplayPlayer]:
    """Sort players by physical seat and rotate the hero to the bottom anchor."""
    ordered = sorted(players, key=lambda player: player.seat)
    if hero_name:
        for index, player in enumerate(ordered):
            if player.name == hero_name:
                return ordered[index:] + ordered[:index]
    return ordered


def resolve_replayer_db(config, querylist, mainwin, db=None):
    """Return the database the replayer should read through.

    Opening one of its own is the last resort: a fresh Database connects and
    builds its caches on the GUI thread, which is what froze the window every
    time a hand was double-clicked in the hand viewer. The caller's connection
    is reused instead, and the replayer only ever reads through it -- it never
    disconnects what it was handed.
    """
    if db is not None:
        return db
    caller_db = getattr(mainwin, "db", None)
    if caller_db is not None:
        return caller_db
    return Database.Database(config, sql=querylist)


class ReplayCanvas(QWidget):
    """The table, painted by the replayer in a widget of its own beside the inspector (#872)."""

    def __init__(self, replayer: GuiReplayer) -> None:
        super().__init__(replayer)
        self._replayer = replayer
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(560, 420)

    def paintEvent(self, event) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt API
        self._replayer.paint_canvas(self)

    def event(self, event) -> bool:  # Qt API
        """A chip stack's tooltip: what it is made of (#948)."""
        if event.type() == QEvent.Type.ToolTip:
            text = self._replayer.chip_tooltip_at(event.pos())
            if text:
                QToolTip.showText(event.globalPos(), text, self)
            else:
                QToolTip.hideText()
                event.ignore()
            return True
        return super().event(event)


def _with_shortcut(text: str, key: str) -> str:
    """A tooltip naming its keyboard shortcut."""
    return f"{text} ({key})"


class _RowScrollArea(QScrollArea):
    """A control row that scrolls sideways rather than squeezing its controls (#1176).

    QScrollArea's own minimum size hint is a fixed floor (88 px with these fonts,
    whatever the policies), which would tax every row even when nothing scrolls and
    shrink the table above it. The floor a row actually needs is its content's
    height, plus the horizontal bar's height while the row is wider than the window
    gives it -- so a bar that appears never eats into the row and clips the bottom
    of the controls.

    Whether the bar is needed is read from the parent's width, which a resize
    updates *before* the layout pass runs, and not from the scroll bar's range,
    which only settles *during* the pass: a range-read height would lag one pass
    behind, so the table would jump by the bar's height one event after the window
    was resized, and flows that never process events again would keep a phantom
    height forever. The bar's height is counted only once the row has been shown,
    so the construction-time pass -- whose viewport still has its default tiny
    size -- cannot reserve a bar for a row that turns out to fit.
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._shown = False

    def showEvent(self, event) -> None:  # Qt API
        super().showEvent(event)
        self._shown = True
        self.updateGeometry()

    def eventFilter(self, watched, event) -> bool:  # Qt API
        # The content's hint settles only once the style and fonts are resolved,
        # after the first layout pass, and the events that carry that change never
        # reach the scroll area's own filter: without this the row would keep the
        # height of its construction-time hint until the window is next resized.
        if event.type() in (
            QEvent.Type.LayoutRequest,
            QEvent.Type.FontChange,
            QEvent.Type.StyleChange,
            QEvent.Type.PaletteChange,
        ):
            self.updateGeometry()
        return super().eventFilter(watched, event)

    def _bar_needed(self) -> bool:
        content = self.widget()
        parent = self.parentWidget()
        if not self._shown or content is None or parent is None:
            return False
        layout = parent.layout()
        margins = layout.contentsMargins() if layout is not None else QMargins()
        available = parent.width() - margins.left() - margins.right()
        return content.sizeHint().width() > available

    def minimumSizeHint(self) -> QSize:  # Qt API
        content = self.widget()
        if content is None:
            return super().minimumSizeHint()
        extra = self.horizontalScrollBar().sizeHint().height() if self._bar_needed() else 0
        return QSize(1, content.sizeHint().height() + extra)

    def sizeHint(self) -> QSize:  # Qt API
        hint = super().sizeHint()
        if self._bar_needed():
            hint.setHeight(hint.height() + self.horizontalScrollBar().sizeHint().height())
        return hint


class GuiReplayer(QWidget):
    """A Replayer to replay hands."""

    # The database id of the hand now on screen, for the list it was opened from.
    hand_changed = Signal(int)
    # The small chip graph was clicked: the owner of the tournament's hands opens the full one (#1013).
    chip_graph_requested = Signal()
    # The favorite, tags, note or review status of a hand were saved from the review pane: its id (#977).
    annotations_changed = Signal(int)

    ACTION_DELAY_MS = 700  # between two actions at 1x
    SHOWDOWN_DELAY_MS = 1800  # on a finished hand before auto-play loads the next one
    SPEEDS = (0.5, 1.0, 2.0, 4.0)  # keys 1 to 4

    def __init__(self, config, querylist, mainwin, handlist, db=None) -> None:
        QWidget.__init__(self, None)
        self.resize(1800, 1080)
        self.setMinimumSize(900, 620)
        self.conf = config
        self.main_window = mainwin
        self.sql = querylist
        self.newpot = Decimal()
        self.db = resolve_replayer_db(self.conf, self.sql, mainwin, db)
        self.states: list[Any] = []  # List with all table states.
        # Which of those states the canvas shows (#1109). The playback slider
        # drives it, and a caller can select a frame by index without moving it.
        self.frame_index = 0
        self.handlist = handlist
        self._tourney_headers: dict[int, TourneyHeader | None] = {}
        self.tourney_header: TourneyHeader | None = None
        self.handidx = 0
        self.Heroes = ""
        self.info = ""  # header line of the hand being replayed
        self.chips: ChipFrame | None = None  # the chip stacks of the frame on screen (#948)
        # The dynamic replay HUD (#986): what it reads, what it shows, and where
        # its blocks went. All of it is built off the paint path.
        self.hud_service: ReplayHudService | None = None
        self.hud_view: ReplayHudView | None = None
        self.hud_placement: Placement | None = None
        self.hud_profile: HudProfile | None = None
        self._hud_profile_cache: HudProfile | None = None
        self._hud_resolver_cache: tuple[str, HudSituationResolver | None] | None = None
        self.hud_params: dict[str, Any] = {}
        self.hud_players: dict[Any, Any] = {}
        self.hud_refusal = ""
        self.hud_guard_checked = False
        self.hud_hand_key = ""
        self.setWindowTitle(_("FPDB Hand Replayer"))

        self.replayBox = QVBoxLayout()
        self.replayBox.setContentsMargins(10, 4, 10, 10)
        self.replayBox.setSpacing(4)
        self.setLayout(self.replayBox)

        # Buttons
        self.prevButton = QPushButton(_("Prev"))
        self.prevButton.setToolTip(_with_shortcut(_("Previous action"), "←"))
        self.prevButton.clicked.connect(self.prev_clicked)
        self.prevButton.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.startButton = QPushButton(_("Start"))
        self.startButton.setToolTip(_with_shortcut(_("Start of the hand"), "Home"))
        self.startButton.clicked.connect(self.start_clicked)
        self.startButton.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.endButton = QPushButton(_("End"))
        self.endButton.setToolTip(_with_shortcut(_("End of the hand"), "End"))
        self.endButton.clicked.connect(self.end_clicked)
        self.endButton.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.playPauseButton = QPushButton(_("Play"))
        self.playPauseButton.setToolTip(_with_shortcut(_("Play or pause"), _("Space")))
        self.playPauseButton.clicked.connect(self.play_clicked)
        self.playPauseButton.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.nextButton = QPushButton(_("Next"))
        self.nextButton.setToolTip(_with_shortcut(_("Next action"), "→"))
        self.nextButton.clicked.connect(self.next_clicked)
        self.nextButton.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        # Moving through the hand list, and playing it from one hand to the next.
        self.prevHandButton = QPushButton(_("|< Hand"))
        self.prevHandButton.setToolTip(_with_shortcut(_("Previous hand"), "↓"))
        self.prevHandButton.clicked.connect(self.prev_hand_clicked)
        self.prevHandButton.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.nextHandButton = QPushButton(_("Hand >|"))
        self.nextHandButton.setToolTip(_with_shortcut(_("Next hand"), "↑"))
        self.nextHandButton.clicked.connect(self.next_hand_clicked)
        self.nextHandButton.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.autoPlayBox = QCheckBox(_("Auto-play hands"))
        self.autoPlayBox.setToolTip(_("While playing, go on to the next hand once this one is over"))
        self.autoPlayBox.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.autoPlayBox.setChecked(True)

        self.speed_multiplier = 1.0
        self._showdown_held = False  # the finished hand has had its pause on screen
        self.speedButtons: dict[float, QPushButton] = {}
        for key, speed in enumerate(self.SPEEDS, start=1):
            button = QPushButton(f"{speed:g}x")
            button.setToolTip(_with_shortcut(_("Playback speed"), str(key)))
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setProperty("streetActive", speed == self.speed_multiplier)
            button.setProperty("speedPreset", True)
            button.clicked.connect(lambda _checked=False, s=speed: self.set_speed(s))
            self.speedButtons[speed] = button

        # Narrower than the other buttons, so the whole row fits the smallest window.
        for button in (
            self.prevHandButton,
            self.startButton,
            self.prevButton,
            self.playPauseButton,
            self.nextButton,
            self.endButton,
            self.nextHandButton,
        ):
            button.setProperty("transport", True)

        # Control layouts
        self.playbackBox = QHBoxLayout()
        self.playbackBox.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.playbackBox.setSpacing(6)
        self.playbackBox.addWidget(self.prevHandButton)
        self.playbackBox.addWidget(self.startButton)
        self.playbackBox.addWidget(self.prevButton)
        self.playbackBox.addWidget(self.playPauseButton)
        self.playbackBox.addWidget(self.nextButton)
        self.playbackBox.addWidget(self.endButton)
        self.playbackBox.addWidget(self.nextHandButton)
        self.playbackBox.addSpacing(6)
        self.playbackBox.addWidget(self.autoPlayBox)
        self.playbackBox.addSpacing(6)
        for button in self.speedButtons.values():
            self.playbackBox.addWidget(button)

        # The streets, centred, and the review icons at the end of the row (#977).
        self.buttonBox = QHBoxLayout()
        self.buttonBox.setSpacing(6)

        self.buttonBox2 = QHBoxLayout()
        self.buttonBox2.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.buttonBox2.setSpacing(12)

        self.showCards = QCheckBox(_("Hide Cards"))
        self.showCards.setChecked(True)
        self.showCards.toggled.connect(self._hidden_cards_changed)
        self.buttonBox2.addWidget(self.showCards)

        # Amounts in big blinds rather than money or chips (#824, after thecrawler1's
        # fork); remembered between sessions, and only offered for a hand that has one.
        self.replay_blind: Decimal | None = None
        self.bb_amounts_box = QCheckBox(_("Big blinds"))
        self.bb_amounts_box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.bb_amounts_box.setChecked(self._remembered_bb_amounts())
        self.bb_amounts_box.setEnabled(False)
        self.bb_amounts_box.setToolTip(_("Show stacks, bets and pots in big blinds"))
        self.bb_amounts_box.toggled.connect(self.bb_amounts_toggled)
        self.buttonBox2.addWidget(self.bb_amounts_box)

        # Decision metrics (#826): the hero's by default, every player's on demand.
        self.all_decisions = QCheckBox(_("Odds for all players"))
        self.all_decisions.setToolTip(
            _("Show SPR, bet sizing, pot odds, MDF and fold equity for every player, not only the hero")
        )
        self.all_decisions.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.all_decisions.toggled.connect(self._decision_options_changed)
        self.buttonBox2.addWidget(self.all_decisions)

        # The decision panel's pot breakdown, models and assumptions (#872).
        self.detailed_analysis = QCheckBox(_("Detailed analysis"))
        self.detailed_analysis.setToolTip(
            _("Also show the pot odds ratio, the pot breakdown, MDF and fold equity, and each figure's assumptions")
        )
        self.detailed_analysis.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.detailed_analysis.toggled.connect(self._decision_options_changed)
        self.buttonBox2.addWidget(self.detailed_analysis)

        self.deckLabel = QLabel(_("Deck:"))
        self.deckLabel.setStyleSheet("font-weight: 600; color: #9aa5ad; margin-left: 10px;")
        self.buttonBox2.addWidget(self.deckLabel)

        self.deckType = getattr(getattr(self.conf, "ui", None), "deck_type", "simple") or "simple"
        self.deckTypeCombo = QComboBox()
        self.deckTypeCombo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.deckTypeCombo.setToolTip(_("Card deck"))
        self._populate_deck_selector()
        self.deckTypeCombo.currentTextChanged.connect(self._deck_type_changed)
        self.deckTypeCombo.setMaximumWidth(140)
        self.buttonBox2.addWidget(self.deckTypeCombo)

        self.deckPreview = QLabel()
        self.deckPreview.setObjectName("deckPreviewLabel")
        self.deckPreview.setFixedSize(72, 38)
        self.deckPreview.setToolTip(_("Current card deck preview"))
        self.buttonBox2.addWidget(self.deckPreview)

        # The hand's phases and actions, each one a click away (#825, after
        # thecrawler1's fork); also opened and closed with A.
        self.history_dialog: ReplayHistoryDialog | None = None
        self.history_button = QPushButton(_("History..."))
        self.history_button.setToolTip(_("List the hand's actions and jump to one of them (A)"))
        self.history_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.history_button.setEnabled(False)
        self.history_button.clicked.connect(self.history_clicked)
        self.buttonBox2.addWidget(self.history_button)

        # The hand being replayed, for sharing; an OFC replay has none.
        self.shared_hand: Any = None
        self.shared_hero: str | None = None
        self.shareButton = QPushButton(_("Share..."))
        self.shareButton.setToolTip(_("Copy or save this hand as text, Markdown or forum code"))
        self.shareButton.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.shareButton.setEnabled(False)
        self.shareButton.clicked.connect(self.share_clicked)
        self.buttonBox2.addWidget(self.shareButton)

        # Solver review of the hand's preflop in PreflopAdvisor (#328); the
        # database id is kept because the loaded hand does not carry it.
        self.shared_hand_id: int | None = None
        self.reviewButton = QPushButton(_("Solver review..."))
        self.reviewButton.setToolTip(_("Send this hand's preflop decisions to PreflopAdvisor"))
        self.reviewButton.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.reviewButton.setEnabled(False)
        self.reviewButton.clicked.connect(self.review_clicked)
        self.buttonBox2.addWidget(self.reviewButton)

        # The payout structure ICM prices the hand with (#446), for a stored tournament hand.
        self.shared_tourney_id: int | None = None
        self.payoutsButton = QPushButton(_("Payouts..."))
        self.payoutsButton.setToolTip(_("Enter or apply this tournament's payout structure, for ICM"))
        self.payoutsButton.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.payoutsButton.setEnabled(False)
        self.payoutsButton.clicked.connect(self.payouts_clicked)
        self.buttonBox2.addWidget(self.payoutsButton)

        # The dynamic replay HUD (#986): each seat's tendencies *before* this hand
        # was dealt. Off by default, and it has nothing to do with the live HUD:
        # it reads the profiles this HUD already has and the stored history, and
        # it never starts a HUD window or touches HUD_config.xml.
        self.dynamic_hud_box = QCheckBox(_("Show Dynamic HUD"))
        self.dynamic_hud_box.setToolTip(
            _(
                "Show, next to every seat, the statistics that player had before this hand was dealt, "
                "with the cutoff and the sample they were counted over"
            )
        )
        self.dynamic_hud_box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.dynamic_hud_box.setChecked(False)
        self.dynamic_hud_box.toggled.connect(self.dynamic_hud_toggled)

        # The profiles are the HUD's own stat sets, so the selector offers what
        # Preferences and the HUD editor already offer, in the same names (#758).
        self.hud_profile_combo = QComboBox()
        self.hud_profile_combo.setObjectName("replayHudProfile")
        self.hud_profile_combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # The panels each street shows are the rules of this profile in
        # Preferences > Dynamic Panels, read whatever the live switch there says:
        # the box above is this panel's only switch (#986).
        self.hud_profile_combo.setToolTip(
            _(
                "HUD profile the dynamic panel reads. Its panels are the rules this profile has in "
                "HUD Preferences > Dynamic Panels, shown here even when they are off at the tables."
            )
        )
        self.hud_profile_combo.setMaximumWidth(170)
        self.hud_profile_combo.setEnabled(False)
        self.hud_profile_combo.currentTextChanged.connect(self.hud_profile_changed)
        self._populate_hud_profiles()

        # The two HUD controls join the transport row: the options row below the
        # table is already as wide as the window at its default size, so a control
        # added there clipped the deck selector and the last buttons, and a row of
        # their own would take height away from the table.
        self.playbackBox.addSpacing(14)
        self.playbackBox.addWidget(self.dynamic_hud_box)
        self.playbackBox.addSpacing(4)
        self.playbackBox.addWidget(self.hud_profile_combo)

        self.stateSlider = QSlider(Qt.Orientation.Horizontal)
        self.stateSlider.valueChanged.connect(self.slider_changed)
        self.stateSlider.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        # The table and, beside it, the inspector: the decision and the actions so far (#872).
        # The table is never covered; the inspector can be resized or folded to a strip.
        self.canvas = ReplayCanvas(self)
        self.inspector = ReplayInspector()
        self.inspector.seek_requested.connect(self.inspector_seek)
        self.inspector.detailed_toggled.connect(self.detailed_analysis.setChecked)
        self.inspector.collapsed_changed.connect(self.inspector_collapsed)
        self.inspector.action_requested.connect(self.inspector_action)
        self.inspector.chip_graph_clicked.connect(self.chip_graph_requested)
        self.chip_series: ChipSeries | None = None
        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.setObjectName("replayerSplitter")
        self.main_splitter.setChildrenCollapsible(False)
        self.main_splitter.setHandleWidth(8)
        self.main_splitter.addWidget(self.canvas)
        self.main_splitter.addWidget(self.inspector)
        self.main_splitter.setStretchFactor(0, 1)
        self.main_splitter.setStretchFactor(1, 0)
        self.main_splitter.setSizes([900, INSPECTOR_DEFAULT_WIDTH])
        self._inspector_open_width = INSPECTOR_DEFAULT_WIDTH
        self.main_splitter.splitterMoved.connect(self._inspector_resized)
        self.replayBox.addWidget(self.main_splitter, 1)
        self.replayBox.addWidget(self.stateSlider, False)
        # What the dynamic panel is (#986): its cutoff, its population, its profile
        # and the sample, in one place a reader and a screen reader both get. The
        # canvas only draws the blocks; this line is the contract they rest on.
        self.hud_status_label = QLabel("")
        self.hud_status_label.setObjectName("replayHudStatus")
        self.hud_status_label.setWordWrap(True)
        self.hud_status_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hud_status_label.setVisible(False)
        self.replayBox.addWidget(self.hud_status_label, False)
        # Favorite, tags, note and review status of the stored hand (#977): four icons in
        # the street row, the one row with room to spare, so the table loses no height.
        self.review_pane = HandReviewPane(repository_for(self.db))
        self.review_pane.annotations_changed.connect(self.annotations_changed)
        self.review_pane.annotations_changed.connect(self._balance_street_row)
        self.review_pane.busy_changed.connect(self._review_dialog_busy)
        self.review_pane.stay_paused.connect(self._keep_playback_paused)
        self._resume_after_review = False
        self._street_balance = QSpacerItem(0, 0)
        self.buttonBox.addStretch()
        self.buttonBox.addWidget(self.review_pane)
        self.replayBox.addWidget(self._scrollable_row(self.playbackBox, "replayerPlaybackScroll"))
        self.replayBox.addLayout(self.buttonBox)
        self.replayBox.addWidget(self._scrollable_row(self.buttonBox2, "replayerOptionsScroll"))

        self.playing = False

        # Fold animation state: {player_name: start_monotonic_time}
        self._fold_anim: dict[str, Any] = {}
        self._discard_anim: dict[str, Any] = {}  # player_name -> start time, for draw discard toss
        self._fold_anim_value = None  # slider value the current anims belong to
        self._fold_timer = QTimer()
        self._fold_timer.timeout.connect(self._fold_tick)

        self.tableImage = None
        self.playerBackdrop = None

        self.cardImages: list[Any] | None = None
        self.deck_inst = Deck.Deck(self.conf, deck_type=self.deckType, height=CARD_HEIGHT, width=CARD_WIDTH)
        self._apply_replayer_style()
        self._update_deck_preview()
        self._install_shortcuts()
        # The window itself holds the keyboard. Without it Qt gives it to the first icon
        # Tab reaches, and Space would favorite the hand instead of playing it (#977).
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFocus()
        self.show()

    def _key_actions(self) -> dict:
        """What each key does, for the window's shortcuts and for ``keyPressEvent``."""
        actions = {
            Qt.Key.Key_Left: lambda: self.prev_clicked(False),
            Qt.Key.Key_Right: lambda: self.next_clicked(False),
            Qt.Key.Key_Space: lambda: self.play_clicked(False),
            Qt.Key.Key_Home: lambda: self.start_clicked(False),
            Qt.Key.Key_End: lambda: self.end_clicked(False),
            Qt.Key.Key_Up: self.next_hand_clicked,
            Qt.Key.Key_Down: self.prev_hand_clicked,
        }
        number_keys = (Qt.Key.Key_1, Qt.Key.Key_2, Qt.Key.Key_3, Qt.Key.Key_4)
        for key, speed in zip(number_keys, self.SPEEDS, strict=True):
            actions[key] = partial(self.set_speed, speed)
        return actions

    def _install_shortcuts(self) -> None:
        """Make the keys work wherever the focus is in the window, not only on its background."""
        for key, action in self._key_actions().items():
            QShortcut(QKeySequence(key), self).activated.connect(action)
        QShortcut(QKeySequence(Qt.Key.Key_A), self).activated.connect(self.history_clicked)

    def _remembered_bb_amounts(self) -> bool:
        getter = getattr(self.conf, "get_replayer_amounts_in_bb", None)
        try:
            # Only a real "yes" turns it on: a configuration without the setting stays in money.
            return callable(getter) and getter() is True
        except (AttributeError, TypeError, ValueError):
            return False

    def _active_big_blind(self) -> Decimal | None:
        """The big blind amounts are counted in, or None to show money or chips."""
        if getattr(self, "replay_mode", "hand") != "hand":
            return None
        toggle = getattr(self, "bb_amounts_box", None)
        if toggle is None or not toggle.isChecked():
            return None
        return getattr(self, "replay_blind", None)

    def _amount(self, value: Decimal | int | float, *, show_plus: bool = False) -> str:
        """An amount of the hand being replayed, in big blinds when they are shown."""
        return format_replay_amount(value, self.currency_code, blind=self._active_big_blind(), show_plus=show_plus)

    def _sync_bb_amounts_toggle(self) -> None:
        available = self.replay_blind is not None
        self.bb_amounts_box.setEnabled(available)
        if available:
            self.bb_amounts_box.setToolTip(_("Show stacks, bets and pots in big blinds"))
        else:
            self.bb_amounts_box.setToolTip(_("This hand has no big blind to count amounts in"))

    def bb_amounts_toggled(self, checked: bool) -> None:
        setter = getattr(self.conf, "set_replayer_amounts_in_bb", None)
        if callable(setter):
            try:
                setter(checked)
            except OSError as exc:
                # Only the preference could not be written; the replay itself is unaffected.
                log.warning("Could not save the replayer's big-blind setting: %s", exc)
        if getattr(self, "replay_mode", None) == "hand" and self.shared_hand is not None:
            self.info = self._format_hand_info(self.shared_hand)
        self._refresh_inspector()
        self.update()

    def _scrollable_row(self, row: QHBoxLayout, name: str) -> QScrollArea:
        """A control row that scrolls sideways instead of clipping its labels (#1176).

        The rows are centred QHBoxLayouts, so when the window is narrower than a row
        Qt shrinks every control below the width its text needs: at the 900 px minimum
        five buttons were narrower than their own size hint in English ('Odds for all
        players' had 71 px for a hint of 149) and eight in French, and the rightmost
        control overflowed the window by 14-16 px. Shortening the labels would only
        move the problem to the next locale, and a window minimum computed from the
        rows' size hints is not reliable at construction time (unpolished hints asked
        for 1493 px). So each row keeps the width its controls need and the view
        scrolls sideways when the window is narrower -- the rule the Hand Viewer's
        rows already follow (#976), and the one #1176 names.

        The mechanism is the content's horizontal size policy, ``Minimum``: it makes
        the content's size hint its floor, and the scroll area resizes the content
        but never below that floor, so a control keeps the width its text needs and
        the bar appears only when the row does not fit. The row's own size hints (see
        ``_RowScrollArea``) are the content's height plus the bar's while it is shown,
        so the rows cost the table nothing when nothing scrolls.
        """
        content = QWidget()
        # The row nested in replayBox paid no margins of its own; wrapped in a
        # widget it would gain the default 9 px on every side and tax the table.
        row.setContentsMargins(0, 0, 0, 0)
        content.setLayout(row)
        content.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        area = _RowScrollArea()
        area.setObjectName(name)
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Maximum)
        area.setWidget(content)
        # The content's hint settles after the fonts are polished, and the width the
        # row gets changes whether the bar is needed: tell the layout either way, so
        # it re-queries the hints above instead of redistributing cached ones.
        content.installEventFilter(area)
        area.horizontalScrollBar().rangeChanged.connect(area.updateGeometry)
        return area

    def event(self, event) -> bool:  # Qt API
        # Re-query the rows' hints for the width a resize brings, before
        # QWidget.event redistributes the layout with the cached ones: the pass a
        # resize triggers does not re-query hints on its own, so without this the
        # rows would keep the height of the previous width until some later pass
        # happened to invalidate the layout (#1176). Only a width change can alter
        # whether a row needs its bar, so height-only resizes pay nothing.
        if event.type() == QEvent.Type.Resize and event.size().width() != event.oldSize().width():
            layout = self.layout()
            if layout is not None:
                layout.invalidate()
                layout.activate()
        return super().event(event)

    def _ensure_replayer_assets(self) -> None:
        self.cardwidth = CARD_WIDTH
        self.cardheight = CARD_HEIGHT
        if getattr(self, "dealer", None) is None:
            self.dealer = QImage(os.path.join(self.conf.graphics_path, "dealer.png"))
        if self.cardImages is None:
            self.cardImages = [None] * 53
            suits = ("s", "h", "d", "c")
            ranks = (14, 13, 12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2)
            for j in range(13):
                for i in range(4):
                    index = Card.cardFromValueSuit(ranks[j], suits[i])
                    self.cardImages[index] = self.deck_inst.card(suits[i], ranks[j])
            self.cardImages[0] = self.deck_inst.back()

    def _available_deck_types(self) -> list[str]:
        # One inventory scan, shared with the loader (Deck): only complete,
        # valid sets are selectable (#1183).
        self._deck_inventory = Deck.scan_deck_inventory(os.path.join(self.conf.graphics_path, "cards"))
        return Deck.available_deck_types(self._deck_inventory)

    def _populate_deck_selector(self) -> None:
        decks = self._available_deck_types()
        self.deckTypeCombo.addItems(decks)
        # A stale preference resolves to the complete deck actually loaded;
        # the selector shows that real choice, not the broken request (#1183).
        self.deckType = Deck.resolve_deck_type(self._deck_inventory, self.deckType)
        if self.deckType in decks:
            self.deckTypeCombo.setCurrentText(self.deckType)

    def _deck_type_changed(self, deck_type: str) -> None:
        if not deck_type or deck_type == getattr(self, "deckType", None):
            return
        self.deckType = deck_type
        self.deck_inst = Deck.Deck(self.conf, deck_type=self.deckType, height=CARD_HEIGHT, width=CARD_WIDTH)
        self.cardImages = None
        self._update_deck_preview()
        self.update()

    def _update_deck_preview(self) -> None:
        if not hasattr(self, "deckPreview"):
            return
        preview = self.deck_inst.card("s", 14).scaled(
            28,
            36,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        back = self.deck_inst.back().scaled(
            28,
            36,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        canvas = QPixmap(70, 34)
        canvas.fill(QColor(getattr(self, "_replayer_panel_color", "#242b31")))
        painter = QPainter(canvas)
        painter.drawPixmap(6, 2, preview)
        painter.drawPixmap(34, 2, back)
        painter.end()
        self.deckPreview.setPixmap(canvas)

    def _apply_replayer_style(self) -> None:
        try:
            from fpdb_3_legacy.ThemeManager import ThemeManager

            colors = ThemeManager().get_legacy_palette()
        except Exception:
            log.exception("Unable to load theme colors for replayer")
            colors = {}

        dark = self._is_dark_color(colors.get("window", "#20262b"))
        background = colors.get("sidebar", "#20262b") if dark else colors.get("surface", "#f4f4f4")
        panel = colors.get("sidebar_panel", "#242b31") if dark else colors.get("panel", "#ffffff")
        panel_hover = colors.get("panel_alt", "#2f3740")
        input_bg = colors.get("input", panel)
        border = "#46505a" if dark else colors.get("border", "#c7cfd8")
        text = "#eef3f7" if dark else colors.get("text", "#17202a")
        muted = colors.get("muted_text", "#9aa5ad")
        accent = colors.get("accent", "#5fa8ff")
        accent_hover = colors.get("accent_hover", accent)
        active_bg = colors.get("accent_soft", "#24364a")
        disabled_bg = colors.get("surface_panel", "#22282e")
        disabled_text = colors.get("muted_text", "#68727b")
        slider_groove = colors.get("surface", "#11161a")
        self._replayer_background_color = background
        self._replayer_panel_color = panel
        #: The ink for text painted straight onto the canvas ground. The ground
        #: follows the theme (#1175), so the ink must too: a literal near-white
        #: measured 1.03:1 on the light theme's surface.
        self._replayer_text_color = text
        #: The button inks, each chosen to read on the ground its own state paints
        #: (#1151): the normal button on ``panel``, the active (streetActive) button
        #: on ``accent_soft``. A bare palette role failed there -- accent_hover on
        #: panel measured 2.21:1 on light_blue, text on accent_soft 2.08:1 on
        #: dark_teal. Exposed so the contrast test can pin them against their grounds.
        button_ink = color_contrast.readable_on(accent_hover, panel, min_ratio=BUTTON_INK_MIN_RATIO)
        active_ink = color_contrast.readable_on(text, active_bg, min_ratio=BUTTON_INK_MIN_RATIO)
        self._replayer_button_ink = button_ink
        self._replayer_button_ground = panel
        self._replayer_button_active_ink = active_ink
        self._replayer_button_active_ground = active_bg
        self.setStyleSheet(
            f"""
            QWidget {{
                background: {background};
                color: {text};
                font-size: 13px;
            }}
            QPushButton {{
                min-height: 24px;
                min-width: 78px;
                border: 1px solid {accent};
                border-radius: 4px;
                color: {button_ink};
                background: {panel};
                font-weight: 700;
                font-size: 12px;
                padding: 4px 8px;
            }}
            QPushButton[transport="true"] {{
                min-width: 48px;
                padding: 4px 6px;
            }}
            QPushButton[speedPreset="true"] {{
                min-width: 26px;
                padding: 4px 5px;
            }}
            QPushButton:hover {{
                background: {panel_hover};
                border-color: {accent_hover};
            }}
            QPushButton:disabled {{
                color: {disabled_text};
                border-color: {border};
                background: {disabled_bg};
            }}
            QPushButton[streetActive="true"] {{
                background: {active_bg};
                color: {active_ink};
                border-color: {accent_hover};
            }}
            QCheckBox {{
                spacing: 8px;
                font-weight: 600;
                color: {text};
            }}
            QComboBox {{
                min-height: 30px;
                max-width: 260px;
                border: 1px solid {border};
                border-radius: 5px;
                padding: 4px 8px;
                color: {text};
                background: {input_bg};
                font-weight: 600;
            }}
            /* The profile selector sits in the transport row, so it stays inside
               the height the buttons give that row instead of the taller height
               of a form field: a taller one would shrink the table below it. */
            QComboBox#replayHudProfile {{
                min-height: 18px;
                padding: 1px 6px;
                font-size: 12px;
            }}
            QSlider::groove:horizontal {{
                height: 5px;
                background: {slider_groove};
                border-radius: 2px;
            }}
            QSlider::handle:horizontal {{
                background: {accent};
                width: 18px;
                margin: -7px 0;
                border-radius: 9px;
            }}
            QSlider::sub-page:horizontal {{
                background: {accent};
                border-radius: 2px;
            }}
            """,
        )
        self.deckLabel.setStyleSheet(f"font-weight: 600; color: {muted}; margin-left: 10px;")
        inspector = getattr(self, "inspector", None)
        if inspector is not None:
            inspector.apply_theme(
                {
                    "panel": panel,
                    "border": border,
                    "text": text,
                    "muted": muted,
                    "accent": accent,
                    "accent_soft": active_bg,
                    "tile": background,
                    "row": panel_hover if dark else background,
                    "dark": "1" if dark else "0",
                }
            )
        self._update_deck_preview()
        self.update()

    @staticmethod
    def _is_dark_color(color: str) -> bool:
        qcolor = QColor(color)
        return not qcolor.isValid() or qcolor.lightness() < 128

    def refresh_theme(self, colors=None, theme_colors=None) -> None:
        self._apply_replayer_style()

    def _resolve_hero(self, sitename) -> str:
        if getattr(self, "_hero_site_cache", None) is None:
            self._hero_site_cache = {}
            path = os.path.join(Configuration.Config().config_path, "HUD_config.xml")
            try:
                root = defusedxml.ElementTree.parse(path).getroot()
                for site_node in root.iter("site"):
                    site_name = site_node.get("site_name", "")
                    self._hero_site_cache[site_name] = site_node.get("screen_name", "")
            except Exception as exc:
                log.warning("Unable to read HUD screen names for replayer: %s", exc)
        return self._hero_site_cache.get(str(sitename), "")

    def _format_hand_info(self, hand) -> str:
        game_names = {
            "omahahilo": "Omaha Hi/Lo",
            "fusion": "Fusion",
            "27_1draw": "Single Draw 2-7 Lowball",
            "27_3draw": "Triple Draw 2-7 Lowball",
            "a5_3draw": "Triple Draw A-5 Lowball",
            "5_studhi": "5 Card Stud",
            "badugi": "Badugi",
            "badacey": "Badacey",
            "badeucey": "Badeucey",
            "drawmaha": "2-7 Drawmaha",
            "a5_1draw": "A-5 Single Draw",
            "27_razz": "2-7 Razz",
            "fivedraw": "5 Card Draw",
            "holdem": "Hold'em",
            "6_holdem": "Hold'em",
            "omahahi": "Omaha",
            "razz": "Razz",
            "studhi": "7 Card Stud",
            "studhilo": "7 Card Stud Hi/Lo",
            "5_omahahi": "5 Card Omaha",
            "5_omaha8": "5 Card Omaha Hi/Lo",
            "cour_hi": "Courchevel",
            "cour_hilo": "Courchevel Hi/Lo",
            "2_holdem": "Double Hold'em",
            "irish": "Irish",
            "6_omahahi": "6 Card Omaha",
        }
        limit_names = {
            "fl": "Fixed Limit",
            "nl": "No Limit",
            "pl": "Pot Limit",
            "cn": "Cap No Limit",
            "cp": "Cap Pot Limit",
        }
        category = game_names.get(hand.gametype.get("category"), str(hand.gametype.get("category", "unknown")))
        limit = limit_names.get(hand.gametype.get("limitType"), str(hand.gametype.get("limitType", "unknown")))
        info = (
            f"{limit} {category} {hand.gametype['bb']}{hand.gametype['currency']} "
            f"hand n° {hand.handid} played on {hand.sitename}"
        )
        return info + self._special_pot_suffix(hand, self._active_big_blind())

    @staticmethod
    def _special_pot_suffix(hand, blind: Decimal | None = None) -> str:
        """Header markers for bomb pots and splash pots (amounts stored in cents)."""
        currency = hand.gametype.get("currency", "")
        markers = []
        if getattr(hand, "bombPot", 0):
            markers.append("Bomb pot")
        splash = getattr(hand, "splashPot", 0)
        if splash:
            amount = Decimal(splash) / 100
            shown = format_replay_amount(amount, currency, blind=blind) if blind else f"{amount:.2f}{currency}"
            markers.append(f"Splash pot: {shown}")
        return ("  ·  " + "  ·  ".join(markers)) if markers else ""

    _RUN_IT_STREETS = frozenset(f"{s}{n}" for s in ("FLOP", "TURN", "RIVER") for n in (1, 2, 3))

    def _is_ofc_replay_entry(self, entry) -> bool:
        if isinstance(entry, OFCHand):
            return True
        if isinstance(entry, dict):
            return entry.get("ofc_variant") is not None or (entry.get("game") or {}).get("base") == "ofc"
        return isinstance(entry, str) and entry.startswith("ofc:")

    def _load_ofc_replay_entry(self, entry) -> OFCHand:
        if isinstance(entry, OFCHand):
            return entry
        if isinstance(entry, dict):
            return build_ofc_hand(entry)
        if isinstance(entry, str) and entry.startswith("ofc:"):
            return load_ofc_hand(self.db, entry.split(":", 1)[1])
        raise ValueError(f"unsupported OFC replay entry: {entry!r}")

    def _format_ofc_info(self, ofc_hand: OFCHand) -> str:
        variant = str(ofc_hand.variant.get("variant", "ofc")).upper()
        return f"{variant} hand n° {ofc_hand.hand_id} played on {ofc_hand.site}"

    def _build_ofc_replay_model(self, ofc_hand: OFCHand) -> ReplayModel:
        states = []
        row_limits = {"top": 3, "middle": 5, "bottom": 5}
        visible_rows = {
            player.name: {row: ["--"] * limit for row, limit in row_limits.items()} for player in ofc_hand.players
        }
        if ofc_hand.rounds:
            for index in range(len(ofc_hand.rounds)):
                current_round = ofc_hand.rounds[index]
                actor = str(current_round.get("player") or "")
                actor_rows = visible_rows.setdefault(
                    actor,
                    {row: ["--"] * limit for row, limit in row_limits.items()},
                )
                has_actor_board = any(card and card != "--" for cards in actor_rows.values() for card in cards)
                round_placed_cards = [card for cards in (current_round.get("placed") or {}).values() for card in cards]
                captured_pending = list(current_round.get("dealt") or current_round.get("active") or [])
                pending_cards = captured_pending
                private_pending = True
                if captured_pending and len(captured_pending) == 5 and not has_actor_board:
                    private_pending = False
                elif not captured_pending and len(round_placed_cards) == 5 and not has_actor_board:
                    pending_cards = list(round_placed_cards)
                    private_pending = False
                elif (
                    not captured_pending
                    and len(round_placed_cards) == 2
                    and has_actor_board
                    and ofc_hand.variant.get("pineapple")
                ):
                    pending_cards = ["0", "0", "0"]
                    private_pending = True
                discarded_cards = list(current_round.get("discarded") or [])
                if pending_cards:
                    states.append(
                        OFCReplayState(
                            round_index=index,
                            phase="deal",
                            rounds=ofc_hand.rounds[: index + 1],
                            current_round=current_round,
                            visible_rows={
                                player: {row: list(cards) for row, cards in rows.items()}
                                for player, rows in visible_rows.items()
                            },
                            actor=actor,
                            pending_cards=pending_cards,
                            discarded_cards=discarded_cards,
                            private_pending=private_pending,
                        )
                    )
                player_rows = visible_rows.setdefault(
                    actor,
                    {row: ["--"] * limit for row, limit in row_limits.items()},
                )
                placed_cards = []
                placed_slots = current_round.get("placed_slots") or {}
                if placed_slots:
                    for row, slots in placed_slots.items():
                        row_cards = player_rows.setdefault(row, ["--"] * row_limits.get(row, 5))
                        for slot in slots:
                            slot_index = int(slot.get("index", 0))
                            card = slot.get("card")
                            if card and 0 <= slot_index < len(row_cards):
                                row_cards[slot_index] = card
                                placed_cards.append(card)
                    for row, cards in (current_round.get("layout") or {}).items():
                        limit = row_limits.get(row, len(cards))
                        player_rows[row] = (list(cards) + ["--"] * limit)[:limit]
                else:
                    for row, cards in (current_round.get("placed") or {}).items():
                        row_cards = player_rows.setdefault(row, ["--"] * row_limits.get(row, 5))
                        for card in cards:
                            if not card or card in row_cards:
                                continue
                            try:
                                slot_index = row_cards.index("--")
                            except ValueError:
                                continue
                            row_cards[slot_index] = card
                            placed_cards.append(card)
                states.append(
                    OFCReplayState(
                        round_index=index,
                        phase="place",
                        rounds=ofc_hand.rounds[: index + 1],
                        current_round=current_round,
                        visible_rows={
                            player: {row: list(cards) for row, cards in rows.items()}
                            for player, rows in visible_rows.items()
                        },
                        actor=actor,
                        placed_cards=placed_cards,
                        discarded_cards=discarded_cards,
                    )
                )
            states.append(
                OFCReplayState(
                    round_index=len(ofc_hand.rounds),
                    phase="result",
                    rounds=list(ofc_hand.rounds),
                    current_round=None,
                    visible_rows={
                        player: {row: list(cards) for row, cards in rows.items()}
                        for player, rows in visible_rows.items()
                    },
                )
            )
        else:
            states.append(
                OFCReplayState(round_index=0, phase="result", rounds=[], current_round=None, visible_rows=visible_rows)
            )
        return ReplayModel(
            hand=ofc_hand,
            info=self._format_ofc_info(ofc_hand),
            states=states,
            seen_streets={f"ROUND{index + 1}" for index in range(len(states))},
        )

    def _ofc_state_label(self, state: OFCReplayState) -> str:
        if state.phase == "deal":
            if not state.private_pending:
                return f"Initial {state.round_index + 1}"
            return f"Deal {state.round_index + 1}"
        if state.phase == "place":
            return f"Place {state.round_index + 1}"
        return "Result"

    def _draw_ofc_header(self, painter: QPainter) -> None:
        painter.setPen(QColor(getattr(self, "_replayer_text_color", "#eef3f7")))
        painter.setFont(QFont("Helvetica", 14, QFont.Weight.Bold))
        painter.drawText(QRectF(28, 18, self._canvas_width() - 56, 28), Qt.AlignmentFlag.AlignLeft, self.info)
        state = self.states[self.stateSlider.value()] if self.states else None
        label = self._ofc_state_label(state) if state else "Result"
        actor = f"  ·  {state.actor}" if state and state.actor else ""
        painter.setFont(QFont("Helvetica", 10, QFont.Weight.DemiBold))
        painter.setPen(QColor("#9aa5ad"))
        painter.drawText(
            QRectF(28, 48, self._canvas_width() - 56, 24),
            Qt.AlignmentFlag.AlignLeft,
            f"{label}{actor}  ·  step {self.stateSlider.value() + 1}/{max(1, len(self.states))}",
        )

    def _ofc_table_rect(self) -> QRectF:
        right_margin = TIMELINE_WIDTH + 68 if self._canvas_width() >= TIMELINE_MIN_WINDOW_WIDTH else 28
        return QRectF(
            28,
            HEADER_HEIGHT,
            max(620, self._canvas_width() - right_margin - 28),
            max(360, self._canvas_height() - HEADER_HEIGHT - self._reserved_bottom() - 18),
        )

    def _draw_ofc_table(self, painter: QPainter, table_rect: QRectF) -> None:
        painter.fillRect(self._canvas_rect(), QColor(getattr(self, "_replayer_background_color", "#20262b")))
        rail = QLinearGradient(table_rect.topLeft(), table_rect.bottomRight())
        rail.setColorAt(0, QColor("#57636c"))
        rail.setColorAt(0.45, QColor("#11161a"))
        rail.setColorAt(1, QColor("#7c8790"))
        painter.setPen(QPen(QColor("#0c1013"), 5))
        painter.setBrush(rail)
        painter.drawEllipse(table_rect)

        felt_rect = table_rect.adjusted(30, 26, -30, -26)
        felt = QLinearGradient(felt_rect.topLeft(), felt_rect.bottomRight())
        felt.setColorAt(0, QColor("#263338"))
        felt.setColorAt(0.55, QColor("#11191d"))
        felt.setColorAt(1, QColor("#324047"))
        painter.setPen(QPen(QColor("#72808a"), 1))
        painter.setBrush(felt)
        painter.drawEllipse(felt_rect)

        painter.save()
        painter.setOpacity(0.18)
        painter.setPen(QColor("#dce7ee"))
        logo_font = QFont("Helvetica", max(22, int(felt_rect.width() * 0.055)), QFont.Weight.Black)
        logo_font.setItalic(True)
        painter.setFont(logo_font)
        painter.drawText(felt_rect, Qt.AlignmentFlag.AlignCenter, "OFC")
        painter.restore()

    def _ofc_board_center(self, table_rect: QRectF, index: int, player_count: int) -> QPointF:
        if player_count == 1:
            return table_rect.center()
        angle = -pi / 2 + (2 * pi * index / player_count)
        return QPointF(
            table_rect.center().x() + cos(angle) * table_rect.width() * 0.21,
            table_rect.center().y() + sin(angle) * table_rect.height() * 0.20,
        )

    def _ofc_seat_center(self, table_rect: QRectF, index: int, player_count: int) -> QPointF:
        if player_count == 1:
            angle = pi / 2
        else:
            angle = -pi / 2 + (2 * pi * index / player_count)
        return QPointF(
            table_rect.center().x() + cos(angle) * table_rect.width() * 0.43,
            table_rect.center().y() + sin(angle) * table_rect.height() * 0.43,
        )

    def _draw_ofc_seat(self, painter: QPainter, player, center: QPointF, active: bool) -> None:
        panel = QRectF(center.x() - 92, center.y() - 29, 184, 58)
        painter.setPen(QPen(QColor("#78b7ff") if active else QColor("#40505b"), 2 if active else 1))
        painter.setBrush(QColor("#1b252b"))
        painter.drawRoundedRect(panel, 8, 8)

        painter.setPen(QColor("#eef3f7"))
        painter.setFont(QFont("Helvetica", 10, QFont.Weight.Bold))
        painter.drawText(panel.adjusted(10, 7, -10, -28), Qt.AlignmentFlag.AlignLeft, player.name)
        painter.setFont(QFont("Helvetica", 8, QFont.Weight.DemiBold))
        painter.setPen(QColor("#9aa5ad"))
        painter.drawText(
            panel.adjusted(10, 26, -10, -6),
            Qt.AlignmentFlag.AlignLeft,
            f"Seat {format_number(player.seat_idx, 0)}  ·  {format_number(player.points, 0)} pts  ·  "
            f"{format_replay_amount(player.collected, self.currency_code)}",
        )

    def _draw_ofc_board(
        self, painter: QPainter, center: QPointF, rows: dict[str, list[str]], highlight: set[str]
    ) -> None:
        row_defs = [("top", "Top", 3), ("middle", "Middle", 5), ("bottom", "Bottom", 5)]
        card_w = max(28, min(46, int(self._ofc_table_rect().width() / 30), int(self._ofc_table_rect().height() / 8)))
        card_h = int(card_w * CARD_HEIGHT / CARD_WIDTH)
        gap = 4
        board_w = 5 * card_w + 4 * gap + 56
        board_h = 3 * card_h + 28
        board = QRectF(center.x() - board_w / 2, center.y() - board_h / 2, board_w, board_h)

        painter.setPen(QPen(QColor("#3e4d57"), 1))
        painter.setBrush(QColor(24, 32, 37, 190))
        painter.drawRoundedRect(board, 10, 10)

        self.render_card_width = card_w
        self.render_card_height = card_h
        self.render_card_spacing: float = float(card_w + gap)
        for row_index, (row_key, label, limit) in enumerate(row_defs):
            y = board.y() + 10 + row_index * (card_h + 4)
            painter.setFont(QFont("Helvetica", 8, QFont.Weight.Bold))
            painter.setPen(QColor("#9aa5ad"))
            painter.drawText(QRectF(board.x() + 9, y, 42, card_h), Qt.AlignmentFlag.AlignVCenter, label)

            row_width = limit * card_w + (limit - 1) * gap
            x = board.x() + 52 + (5 * card_w + 4 * gap - row_width) / 2
            for slot in range(limit):
                slot_rect = QRectF(x + slot * (card_w + gap), y, card_w, card_h)
                painter.setPen(QPen(QColor("#46545e"), 1))
                painter.setBrush(QColor(13, 19, 22, 130))
                painter.drawRoundedRect(slot_rect, 4, 4)

            cards = list(rows.get(row_key, []))
            for slot, card in enumerate(cards[:limit]):
                if not card or card == "--":
                    continue
                slot_rect = QRectF(x + slot * (card_w + gap), y, card_w, card_h)
                self._draw_cards(
                    painter,
                    [card],
                    slot_rect,
                    overlap=False,
                    highlight=highlight,
                    lift_highlight=False,
                )

    def _draw_ofc_pending_cards(self, painter: QPainter, table_rect: QRectF, state: OFCReplayState) -> None:
        if state.phase != "deal" or not state.pending_cards:
            return
        max_cards_per_row = 8
        card_w = max(28, min(48, int(table_rect.width() / 32)))
        card_h = int(card_w * CARD_HEIGHT / CARD_WIDTH)
        gap = 5
        rows = [
            state.pending_cards[index : index + max_cards_per_row]
            for index in range(0, len(state.pending_cards), max_cards_per_row)
        ]
        tray_w = max(len(row) for row in rows) * card_w + (max(len(row) for row in rows) - 1) * gap + 28
        tray_h = len(rows) * card_h + (len(rows) - 1) * gap + 46
        tray = QRectF(table_rect.center().x() - tray_w / 2, table_rect.center().y() - tray_h / 2, tray_w, tray_h)

        painter.setPen(QPen(QColor("#78b7ff"), 2))
        painter.setBrush(QColor(20, 29, 34, 225))
        painter.drawRoundedRect(tray, 10, 10)
        painter.setFont(QFont("Helvetica", 10, QFont.Weight.Bold))
        painter.setPen(QColor("#eef3f7"))
        painter.drawText(
            tray.adjusted(14, 8, -14, -tray.height() + 32), Qt.AlignmentFlag.AlignLeft, f"{state.actor} receives"
        )

        self.render_card_width = card_w
        self.render_card_height = card_h
        self.render_card_spacing = card_w + gap
        for row_index, cards in enumerate(rows):
            row_w = len(cards) * card_w + max(0, len(cards) - 1) * gap
            x = tray.center().x() - row_w / 2
            y = tray.y() + 34 + row_index * (card_h + gap)
            self._draw_cards(
                painter,
                ["0"] * len(cards) if state.private_pending else cards,
                QRectF(x, y, row_w, card_h),
                overlap=False,
                highlight=set() if state.private_pending else set(cards),
                lift_highlight=False,
            )

    def _draw_ofc_result_summary(
        self, painter: QPainter, table_rect: QRectF, ofc_hand: OFCHand, state: OFCReplayState
    ) -> None:
        if state.phase != "result":
            return
        panel = QRectF(table_rect.center().x() - 180, table_rect.center().y() - 62, 360, 124)
        painter.setPen(QPen(QColor("#d5b85b"), 2))
        painter.setBrush(QColor(18, 25, 29, 230))
        painter.drawRoundedRect(panel, 10, 10)

        painter.setFont(QFont("Helvetica", 12, QFont.Weight.Bold))
        painter.setPen(QColor("#eef3f7"))
        painter.drawText(panel.adjusted(14, 10, -14, -88), Qt.AlignmentFlag.AlignCenter, "Final result")
        painter.setFont(QFont("Helvetica", 9, QFont.Weight.DemiBold))
        y = panel.y() + 42
        for player in sorted(ofc_hand.players, key=lambda item: item.points, reverse=True):
            line = f"{player.name}: {format_number(player.points, 0)} pts"
            if player.collected:
                line += f" · collected {format_replay_amount(player.collected, self.currency_code)}"
            painter.setPen(
                QColor("#9ee6a7")
                if player.points > 0
                else QColor("#f0a0a0")
                if player.points < 0
                else QColor("#c4cdd4")
            )
            painter.drawText(QRectF(panel.x() + 18, y, panel.width() - 36, 20), Qt.AlignmentFlag.AlignLeft, line)
            y += 21

    def _draw_ofc_scene(self, painter: QPainter, ofc_hand: OFCHand, state: OFCReplayState) -> None:
        table_rect = self._ofc_table_rect()
        self._draw_ofc_table(painter, table_rect)

        current = state.current_round or {}
        current_player = state.actor or current.get("player")
        highlight_cards = set(state.pending_cards) if state.phase == "deal" else set(state.placed_cards)
        highlight_by_player = {current_player: highlight_cards} if current_player else {}
        player_count = max(1, len(ofc_hand.players))

        for index, player in enumerate(ofc_hand.players):
            active = player.name == current_player
            self._draw_ofc_board(
                painter,
                self._ofc_board_center(table_rect, index, player_count),
                state.visible_rows.get(player.name, {}),
                highlight_by_player.get(player.name, set()),
            )
            self._draw_ofc_seat(painter, player, self._ofc_seat_center(table_rect, index, player_count), active)
        self._draw_ofc_pending_cards(painter, table_rect, state)
        self._draw_ofc_result_summary(painter, table_rect, ofc_hand, state)

    def _draw_ofc_timeline(self, painter: QPainter, state: OFCReplayState) -> None:
        width = 280
        rect = QRectF(
            self._canvas_width() - width - 28,
            HEADER_HEIGHT,
            width,
            self._canvas_height() - HEADER_HEIGHT - self._reserved_bottom() - 18,
        )
        if rect.x() < 680:
            return
        painter.setPen(QPen(QColor("#46505a"), 1))
        painter.setBrush(QColor("#171d22"))
        painter.drawRoundedRect(rect, 7, 7)
        painter.setFont(QFont("Helvetica", 12, QFont.Weight.Bold))
        painter.setPen(QColor("#eef3f7"))
        painter.drawText(rect.adjusted(14, 12, -14, -12), Qt.AlignmentFlag.AlignTop, "OFC rounds")
        painter.setFont(QFont("Helvetica", 9, QFont.Weight.Medium))
        y = rect.y() + 44
        row_h = 44
        max_rows = max(3, int((rect.height() - 54) // row_h))
        for round_info in state.rounds[-max_rows:]:
            placed = round_info.get("placed") or {}
            parts = [f"{row}: {' '.join(cards)}" for row, cards in placed.items()]
            entry = f"{round_info.get('round')}. {round_info.get('player')}\n" + ("; ".join(parts) or "no placement")
            entry_rect = QRectF(rect.x() + 10, y, rect.width() - 20, row_h - 5)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#20272d"))
            painter.drawRoundedRect(entry_rect, 4, 4)
            painter.setPen(QColor("#c4cdd4"))
            painter.drawText(
                entry_rect.adjusted(8, 2, -8, -2), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, entry
            )
            y += row_h

    def _paint_ofc_replay(self, painter: QPainter) -> None:
        ofc_hand = self.replay_model.hand
        state = self.states[self.stateSlider.value()]
        self._draw_ofc_scene(painter, ofc_hand, state)
        self._draw_ofc_header(painter)
        self._draw_ofc_timeline(painter, state)

    def _build_replay_model(self, hand) -> ReplayModel:
        states = []
        steps: list[ReplayStep] = []
        applied = 0
        seen_streets: list[str] = []
        state = TableState(hand)
        # Index of the last street worth showing: one that carries actions OR has
        # board cards dealt. Keep showing up to this street even if an intermediate
        # (or trailing) street has no betting — e.g. an unbet DEAL before a draw, or
        # a turn/river that were dealt to showdown with no further action (checks not
        # recorded). Otherwise the replay stops at the flop and never reveals the
        # turn/river even though the showdown is evaluated on the full board.
        board = getattr(hand, "board", {}) or {}
        last_shown_idx = -1
        street_groups = replay_street_groups(hand)
        for idx, group in enumerate(street_groups):
            if any(hand.actions.get(street) or board.get(street) for street in group):
                last_shown_idx = idx
        for idx, group in enumerate(street_groups):
            street = group[0]
            if state.called > 0:
                for player in list(state.players.values()):
                    if player.stack == 0:
                        state.allin = True
                        break
            # Run-it streets (FLOP1/TURN1/.../RIVER3) carry no betting but must
            # always be shown, even when the all-in could not be inferred from
            # the reconstructed stacks.
            is_run_it = any(item in self._RUN_IT_STREETS for item in group)
            # .get() guards a DB-reconstructed hand that lists a street in
            # allStreets without an actions entry.
            street_actions = [(item, action) for item in group for action in hand.actions.get(item, [])]
            # Stop only once we are past the last street worth showing (and not
            # all-in / run-it), not at the first empty intermediate street.
            if not street_actions and not state.allin and not is_run_it and idx > last_shown_idx:
                break
            seen_streets.extend(group)
            state = copy.deepcopy(state)
            state.startPhase(street)
            for parallel_street in group[1:]:
                state.renderBoard.add(parallel_street)
            if getattr(hand, "bombPot", 0) and is_run_it:
                state.street = street.rstrip("123")
                seen_streets.append(state.street)
            states.append(state)
            steps.append(ReplayStep(STEP_PHASE, idx, state.street, applied))
            for action_street, action in street_actions:
                state = copy.deepcopy(state)
                state.updateForAction(action)
                states.append(state)
                applied += 1
                steps.append(
                    ReplayStep(
                        STEP_ACTION,
                        idx,
                        state.street,
                        applied,
                        action_street=action_street,
                        actor=str(action[0]),
                        action=str(action[1]),
                    ),
                )

        state = copy.deepcopy(state)
        state.endHand(hand.collectees, hand.pot.returned)
        states.append(state)
        steps.append(ReplayStep(STEP_END, len(street_groups), state.street, applied))
        return ReplayModel(
            hand=hand,
            info=self._format_hand_info(hand),
            states=states,
            seen_streets=set(seen_streets),
            steps=steps,
        )

    def _frame_from_state(self, state) -> ReplayFrame:
        hand = self.replay_model.hand
        is_showdown = getattr(state, "ended", False)
        showdown_strings = getattr(hand, "showdownStrings", {}) or {}
        winning_hands = getattr(hand, "winningHand", {}) or {}
        collectees = getattr(hand, "collectees", {}) or {}
        cashouts = getattr(hand, "cashOutAmounts", {}) or {}
        splashes = getattr(hand, "splashWinnings", {}) or {}
        base = hand.gametype.get("base", "")
        category = hand.gametype.get("category", "")
        # Build the board as separate runs (run-it-twice/three keeps each board
        # apart so hands are evaluated against the correct run, never mixed).
        board = state.board or {}
        # Run-it boards first (FLOP1/2/3). The plain FLOP/TURN/RIVER are only a
        # copy of run 1 for RIT hands, so use them only when there are no runs
        # (normal hands). This keeps board_runs aligned with what _draw_board
        # shows, so per-run winner/combination data is not shifted.
        board_runs = []
        for r in (1, 2, 3):
            rc = []
            for street in (f"FLOP{r}", f"TURN{r}", f"RIVER{r}"):
                rc.extend(self._normalized_cards(board.get(street) or []))
            if rc:
                board_runs.append(rc)
        if not board_runs:
            single = []
            for street in ("FLOP", "TURN", "RIVER"):
                single.extend(self._normalized_cards(board.get(street) or []))
            board_runs = [single] if single else [[]]
        players = []
        for player in state.players.values():
            combination = None
            winning_cards: frozenset[str] = frozenset()
            is_winner = False
            if is_showdown:
                combination = showdown_strings.get(player.name)
                is_winner = player.name in collectees
                explicit = winning_hands.get(player.name)
                hole = self._normalized_cards(list(player.holecards or []))
                # PokerStars Stud Hi/Lo showdown rows may persist all seven
                # exposed cards as the winning hand. Recompute the exact
                # five-card high/low result below instead of highlighting all
                # seven cards from that ambiguous payload.
                if explicit and category.lower() != "studhilo":
                    winning_cards = frozenset(self._normalized_cards(explicit))
                elif is_winner and category.lower() != "studhilo":
                    # Best hand per run (Omaha = 2 hole + 3 board), unioned so
                    # the highlight reflects every run the winner contests.
                    for run in board_runs:
                        winning_cards |= best_hand_cards(hole, run, base, category)
                    if not winning_cards:
                        winning_cards = frozenset(c for c in hole if c != "0")
            players.append(
                ReplayPlayer(
                    name=player.name,
                    seat=player.seat,
                    stack=player.stack,
                    chips=player.chips,
                    action=player.action,
                    justacted=player.justacted,
                    allin=player.allin,
                    holecards=list(player.holecards or []),
                    combination=combination,
                    winning_cards=winning_cards,
                    is_winner=is_winner,
                    cashout=cashouts.get(player.name) if is_showdown else None,
                    splash=splashes.get(player.name) if is_showdown else None,
                    discard_count=(
                        getattr(player, "discardCount", 0)
                        if player.justacted and (player.action or "").startswith("discards")
                        else 0
                    ),
                    discard_cards=(
                        list(getattr(player, "discardCards", []))
                        if player.justacted and (player.action or "").startswith("discards")
                        else []
                    ),
                )
            )
        if is_showdown and category.lower() == "studhilo":
            hi_winners, lo_winners, used_cards = stud_hilo_winners(
                players,
                getattr(hand.pot, "pots", None) if hasattr(hand, "pot") else None,
            )
            for player in players:
                player.hi_winner = player.name in hi_winners
                player.lo_winner = player.name in lo_winners
                # A low-only winner must not retain their losing high hand.
                # The evaluator already unions both halves for a scoop.
                player.winning_cards = used_cards.get(player.name, frozenset())
        runs_info = []
        if is_showdown and len(board_runs) > 1:
            runs_info = self._compute_run_winners(players, board_runs, base, category)
        return ReplayFrame(
            street=state.street,
            board=state.board,
            render_board=set(state.renderBoard),
            pot=state.newpot,
            players=players,
            pots=state.computePots(),
            runs=runs_info,
            board_mode="double"
            if getattr(hand, "bombPot", 0) and len(board_runs) > 1
            else "run"
            if len(board_runs) > 1
            else "single",
            category=category,
            base=base,
        )

    def _compute_run_winners(self, players, board_runs, base, category) -> list:
        """For each run board, find the winner among shown players and record the
        board/hole highlight colours. Mutates each winner's hole_run_colors so
        a hole card used in N runs gets N nested outlines."""
        contesting = [
            p for p in players if p.action != "folds" and any(c not in ("0", "0x", None) for c in (p.holecards or []))
        ]
        runs_info = []
        for i, run in enumerate(board_runs):
            color = RUN_COLORS[i % len(RUN_COLORS)]
            info: dict[str, Any] = {"color": color, "board_highlight": frozenset(), "winner": None, "combo": ""}
            real_cards = sum(1 for c in run if c not in ("0", "0x", None))
            if contesting and real_cards >= 5:
                best_rank = winner = winner_cards = None
                for p in contesting:
                    rank, cards = best_hand(self._normalized_cards(list(p.holecards or [])), run, base, category)
                    if rank is not None and (best_rank is None or rank > best_rank):
                        best_rank, winner, winner_cards = rank, p, cards
                if winner is not None:
                    info["winner"] = winner.name
                    info["combo"] = hand_category_name(best_rank)
                    # Outline only the board cards that form the winning
                    # combination (e.g. the 3 board cards of an Omaha hand),
                    # in the run's colour.
                    info["board_highlight"] = frozenset(c for c in (winner_cards or frozenset()) if c in run)
                    # The hole cards the winner uses, for nested outlines.
                    hole_used = frozenset(winner_cards or frozenset()) & frozenset(
                        self._normalized_cards(list(winner.holecards or []))
                    )
                    for card in hole_used:
                        winner.hole_run_colors.setdefault(card, []).append(color)
            runs_info.append(info)
        return runs_info

    def _normalized_cards(self, cards: list[str]) -> list[str]:
        return ["0" if card in {"0x", "0", None} else card for card in cards]

    def _visible_cards(self, player: ReplayPlayer, street: str | None, is_final_frame: bool) -> list[str]:
        hand = self.replay_model.hand
        category = hand.gametype.get("category", "")
        base = hand.gametype.get("base", "")
        is_hero = player.name == self.Heroes
        show_all_known = not self.showCards.isChecked() or is_hero or is_final_frame
        visible_count = visible_hole_card_count(category, street, is_final_frame)
        actual_cards = self._normalized_cards(player.holecards[:visible_count])
        if is_hero:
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

    def _button_street_name(self, street: str | None) -> str:
        if street in ("BLINDSANTES", "PREFLOP", "DEAL"):
            return "PREFLOP"
        return street or ""

    def _sync_replayer_controls(self) -> None:
        if getattr(self, "replay_mode", "hand") == "ofc":
            current_round = f"ROUND{self.stateSlider.value() + 1}"
            for round_name, button in getattr(self, "streetButtons", {}).items():
                active = round_name == current_round
                button.setProperty("streetActive", active)
                button.style().unpolish(button)
                button.style().polish(button)
            self.prevButton.setEnabled(self.stateSlider.value() > 0)
            self.nextButton.setEnabled(self.stateSlider.value() < self.stateSlider.maximum())
            return
        current_state = self.states[self.stateSlider.value()] if self.states else None
        current_street = self._button_street_name(getattr(current_state, "street", None))
        for street, button in getattr(self, "streetButtons", {}).items():
            active = self._button_street_name(street) == current_street
            button.setProperty("streetActive", active)
            button.style().unpolish(button)
            button.style().polish(button)
        self.prevButton.setEnabled(self.stateSlider.value() > 0)
        self.nextButton.setEnabled(self.stateSlider.value() < self.stateSlider.maximum())
        self._refresh_inspector()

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
    ) -> None:
        if not cards:
            return
        card_width = getattr(self, "render_card_width", self.cardwidth)
        card_height = getattr(self, "render_card_height", self.cardheight)
        spacing = getattr(self, "render_card_spacing", card_width * CARD_SPACING_RATIO) if overlap else card_width + 4
        total_width = card_width + spacing * (len(cards) - 1)
        x = rect.center().x() - total_width / 2
        y = rect.y()
        highlight = highlight or frozenset()
        # Offset winning cards away from the player's panel so they never slide
        # behind it (panel is above the cards for top seats, below for bottom).
        lift = int(card_height * 0.18) * (-1 if lift_up else 1) if lift_highlight else 0
        down_drop = int(card_height * DOWN_CARD_DROP)
        for index, card in enumerate(cards):
            is_win = card in highlight and card not in {"0", "0x", None}
            is_down = index in down_indices
            card_token = f"T{card[-1]}" if isinstance(card, str) and len(card) == 3 and card.startswith("10") else card
            card_index = Card.encodeCard(card_token)
            assert self.cardImages is not None
            pixmap = self.cardImages[card_index]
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

    def _down_card_slots(self) -> frozenset[int]:
        """The face-down positions among a stud player's cards; none for the other games."""
        hand = getattr(getattr(self, "replay_model", None), "hand", None)
        gametype = getattr(hand, "gametype", None) or {}
        return down_card_slots(gametype.get("base"), gametype.get("category"))

    def _draw_cards_multi_outline(self, painter, cards, rect, card_colors, lift_up=True) -> None:
        """Draw hole cards where each card may carry several nested outlines, one
        per run whose winning combination it belongs to (run-it-twice/three)."""
        if not cards:
            return
        card_width = getattr(self, "render_card_width", self.cardwidth)
        card_height = getattr(self, "render_card_height", self.cardheight)
        spacing = getattr(self, "render_card_spacing", card_width * CARD_SPACING_RATIO)
        total_width = card_width + spacing * (len(cards) - 1)
        x = rect.center().x() - total_width / 2
        y = rect.y()
        lift = int(card_height * 0.18) * (-1 if lift_up else 1)
        any_highlight = any(card_colors.get(c) for c in cards)
        pen_w = max(2, int(card_width * 0.06))
        for card in cards:
            colors = card_colors.get(card, []) if card not in {"0", "0x", None} else []
            card_y = y + lift if colors else y
            card_rect = QRectF(x, card_y, card_width, card_height)
            assert self.cardImages is not None
            pixmap = self.cardImages[Card.encodeCard(card)]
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
        draw_cards = list(cards) if cards else ["0"] * n
        card_w = getattr(self, "render_card_width", self.cardwidth)
        card_h = getattr(self, "render_card_height", self.cardheight)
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
        for c in draw_cards:
            assert self.cardImages is not None
            pixmap = self.cardImages[Card.encodeCard(c)]
            card_rect = QRectF(x, y, card_w, card_h)
            painter.drawPixmap(Deck.aspect_fit_rect(pixmap.width(), pixmap.height(), card_rect).toRect(), pixmap)
            x += spacing
        painter.restore()

    def _replay_skin(self) -> ReplaySkinRenderer | None:
        """The SVG skin of the replayer, or None for the built-in painting (#1013).

        Prototype: the skin folder comes from the ``FPDB_REPLAY_SKIN`` environment variable. It is read once.
        """
        if not getattr(self, "_replay_skin_loaded", False):
            self._replay_skin_loaded = True
            self._replay_skin_renderer = load_skin_renderer(os.environ.get("FPDB_REPLAY_SKIN"))
        return getattr(self, "_replay_skin_renderer", None)

    def _draw_table(self, painter: QPainter, layout: ReplayLayout) -> None:
        skin = self._replay_skin()
        painter.fillRect(self._canvas_rect(), QColor(getattr(self, "_replayer_background_color", "#20262b")))
        if skin is not None:
            skin.draw_background(painter, QRectF(self._canvas_rect()))
        # Each layer comes from the skin when it has it, and from the built-in painting otherwise (#1013).
        skin_frame = skin is not None and skin.draws_table_frame
        skin_felt = skin is not None and skin.draws_table_felt
        inner = layout.table_rect.adjusted(26, 24, -26, -24)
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
        label = self._felt_game_label()
        if label:
            # Below the board and the pot: in a mixed game, which one this hand is.
            painter.save()
            painter.setOpacity(0.55)
            painter.setPen(QColor("#7ee787"))
            painter.setFont(QFont("Helvetica", max(11, int(inner.width() * 0.022)), QFont.Weight.Bold))
            label_rect = QRectF(inner.left(), inner.top() + inner.height() * 0.64, inner.width(), inner.height() * 0.1)
            painter.drawText(label_rect, Qt.AlignmentFlag.AlignCenter, label)
            painter.restore()

    def _felt_game_label(self) -> str:
        """The game of the hand on screen, or "" when there is none to name (OFC)."""
        hand = getattr(getattr(self, "replay_model", None), "hand", None)
        gametype = getattr(hand, "gametype", None)
        if not isinstance(gametype, dict) or not gametype.get("category"):
            return ""
        name = game_name(gametype["category"])
        # In HORSE and 8-Game, limit hold'em and no limit hold'em are different games.
        if gametype["category"] == "holdem" and gametype.get("limitType") == "fl":
            return _("Limit %(game)s") % {"game": name}
        return name

    def _draw_header(self, painter: QPainter) -> None:
        painter.setPen(QColor(getattr(self, "_replayer_text_color", "#eef3f7")))
        painter.setFont(QFont("Helvetica", 14, QFont.Weight.Bold))
        painter.drawText(QRectF(28, 18, self._canvas_width() - 56, 28), Qt.AlignmentFlag.AlignLeft, self.info)
        state = self.states[self._frame_on_screen()] if self.states else None
        street = self._button_street_name(getattr(state, "street", None)) or "START"
        painter.setFont(QFont("Helvetica", 10, QFont.Weight.DemiBold))
        painter.setPen(QColor("#9aa5ad"))
        painter.drawText(
            QRectF(28, 48, self._canvas_width() - 56, 24),
            Qt.AlignmentFlag.AlignLeft,
            f"{self._header_prefix()}{street}  ·  action {self._frame_on_screen() + 1}/{max(1, len(self.states))}",
        )
        header = getattr(self, "tourney_header", None)
        if header is not None and header.figures:
            painter.drawText(QRectF(28, 70, self._canvas_width() - 56, 20), Qt.AlignmentFlag.AlignLeft, header.figures)

    def _tourney_header(self, tourney_id: int | None) -> TourneyHeader | None:
        """The mix, the figures and the span of a tournament, read once per tournament (#1013)."""
        if tourney_id is None:
            return None
        cache = self._tourney_headers
        if tourney_id not in cache:
            try:
                cache[tourney_id] = load_tourney_header(self.db, tourney_id)
            except Exception:  # noqa: BLE001 - the header is a convenience: the replay goes on without it.
                log.exception("Could not read the header of tournament %s", tourney_id)
                cache[tourney_id] = None
        return cache[tourney_id]

    def _header_prefix(self) -> str:
        """The hand's place in the list and when it was played, in local time."""
        parts = []
        header = getattr(self, "tourney_header", None)
        if header is not None and header.mixed_label:
            parts.append(header.mixed_label)
        total = len(getattr(self, "handlist", []))
        if total > 1:
            parts.append(_("Hand %(position)d/%(total)d") % {"position": self.handidx + 1, "total": total})
        hand = getattr(getattr(self, "replay_model", None), "hand", None)
        start_time = getattr(hand, "startTime", None)
        if isinstance(start_time, datetime):
            parts.append(format_utc_datetime(start_time))
            clock = header.clock(start_time) if header is not None else ""
            if clock:
                parts.append(clock)
        return "".join(f"{part}  ·  " for part in parts)

    def _draw_board(self, painter: QPainter, frame: ReplayFrame, layout: ReplayLayout) -> None:
        # Gather the board as one or more runs (run-it-twice/three stacks).
        runs = []
        single = []
        for street in ("FLOP", "TURN", "RIVER"):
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
                board_area = layout.board_rect.adjusted(0, -layout.card_height * 0.2, 0, 0)
        else:
            # Run-it-twice/three: always stack each run on its own row (even
            # during the run-out, before the winner is known); apply per-run
            # colour/highlight/label once the model has resolved them.
            card_h = getattr(self, "render_card_height", self.cardheight)
            card_w = getattr(self, "render_card_width", self.cardwidth)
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
                board_area = board_area.united(rect.united(lbl_rect))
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

    def _combo_badge(self, player: ReplayPlayer, seat: SeatLayout, card_scale: float):
        """The showdown badge of a seat as ``(rect, text, font)``, or None without one."""
        if not (player.combination or player.hi_winner or player.lo_winner):
            return None
        combo_font = QFont("Helvetica", max(9, int(10 * card_scale)), QFont.Weight.Bold)
        metrics = QFontMetrics(combo_font)
        combo_text = player.combination or ""
        if player.hi_winner or player.lo_winner:
            result = " / ".join(
                part for part, won in (("HI winner", player.hi_winner), ("LO winner", player.lo_winner)) if won
            )
            combo_text = f"{combo_text} · {result}" if combo_text else result
        pad_x, pad_y = 10, 5
        pill_w = metrics.horizontalAdvance(combo_text) + pad_x * 2
        pill_h = metrics.height() + pad_y * 2
        # Place the badge beyond the panel (away from the cards) so it never
        # overlaps them; if that would fall off-screen, place it on the other
        # side of the cards (toward the table centre) instead. Winning cards
        # are offset toward the centre, so the inner placement must clear
        # that offset too.
        card_h = getattr(self, "render_card_height", self.cardheight)
        lift = int(card_h * 0.18) + 4
        cards_above_panel = seat.cards_rect.center().y() < seat.panel_rect.center().y()
        usable_bottom = self._canvas_height() - self._reserved_bottom()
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

    def _draw_player(
        self,
        painter: QPainter,
        player: ReplayPlayer,
        seat: SeatLayout,
        layout: ReplayLayout,
        street: str | None,
        is_final_frame: bool,
    ) -> None:
        table_area_height = max(300, self._canvas_height() - self._reserved_bottom() - HEADER_HEIGHT - TABLE_MARGIN)
        card_scale = max(MIN_CARD_SCALE, min(1.0, layout.table_rect.width() / 880, table_area_height / 520))

        name_font_size = max(8, int(10 * card_scale))
        action_font_size = max(7, int(9 * card_scale))

        panel_color, border, accent = action_colors(player.action, player.justacted)
        text = QColor("#f5f8fa") if player.action != "folds" else accent

        cards = self._visible_cards(player, street, is_final_frame)
        panel_above_cards = seat.panel_rect.center().y() < seat.cards_rect.center().y()
        if player.action == "folds":
            # Folded: muck the cards (slide toward the centre, rotate and fade).
            self._draw_folded_cards(painter, cards, seat, layout, self._fold_progress(player.name))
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
            )

        # Draw-game discard: animate the discarded cards flying off to the muck.
        if player.discard_count:
            dprog = self._discard_progress(player.name)
            if dprog is not None:
                self._draw_discarded_cards(painter, player.discard_cards, player.discard_count, seat, layout, dprog)

        if player.justacted:
            focus_offset = int(5 * card_scale)
            focus_rect = seat.panel_rect.adjusted(-focus_offset, -focus_offset, focus_offset, focus_offset)
            painter.setPen(QPen(QColor(border.red(), border.green(), border.blue(), 90), int(7 * card_scale)))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(focus_rect, 9, 9)

        skin = self._replay_skin()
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
        painter.setFont(QFont("Helvetica", name_font_size, QFont.Weight.Bold))
        stack_text = f"{player.name}  {self._amount(player.stack)}"
        name_rect = QRectF(
            seat.panel_rect.x() + 6,
            seat.panel_rect.y() + 2,
            seat.panel_rect.width() - 12,
            seat.panel_rect.height() * 0.48,
        )
        painter.drawText(name_rect, Qt.AlignmentFlag.AlignCenter, stack_text)

        action_text = player.action or ""
        if player.justacted and player.action == "collected" and player.chips:
            action_text = f"collected {self._amount(player.chips)}"
        elif player.allin and player.action not in (None, "collected", "folds"):
            action_text = f"{action_text} all-in".strip()
        if is_final_frame and player.cashout is not None:
            action_text = f"cashout {self._amount(player.cashout)}"
        if is_final_frame and player.splash:
            # Appended rather than substituted: the seat has to show both, or
            # the amount read off the box no longer matches what the player
            # actually took off the table.
            splash_text = f"+{self._amount(player.splash)} splash"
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

        badge = GuiReplayer._combo_badge(self, player, seat, card_scale) if is_final_frame else None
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

        if getattr(self.replay_model.hand, "buttonpos", 0) == player.seat and not self.dealer.isNull():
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
                self.dealer.scaled(dealer_size, dealer_size, Qt.AspectRatioMode.KeepAspectRatio),
            )

    def _timeline_entries(self, max_entries: int = 10) -> list[str]:
        """The last lines of the timeline: each action so far, then the showdown at the end."""
        return [text for _index, text, _verb in GuiReplayer._timeline_items(self)][-max_entries:]

    def _timeline_items(self) -> list[tuple[int, str, str]]:
        """Each action up to the step shown, then the showdown: (step, text, verb or "result")."""
        entries: list[tuple[int, str, str]] = []
        states_shown = self.states[: self.stateSlider.value() + 1]
        for index, state in enumerate(states_shown):
            for player in state.players.values():
                if player.justacted and player.action:
                    allin_suffix = " (all-in)" if player.allin and player.action != "collected" else ""
                    if player.action == "collected" and player.chips:
                        text = f"{player.name}: collected {self._amount(player.chips)}"
                    elif player.chips and player.action not in {"folds", "checks"}:
                        amount = self._amount(player.chips)
                        text = f"{player.name}: {player.action} {amount}{allin_suffix}"
                    else:
                        text = f"{player.name}: {player.action}{allin_suffix}"
                    entries.append((index, text, str(player.action).split(" ", 1)[0]))
        entries.extend(self._showdown_result_items(states_shown))
        return entries

    def _showdown_result_items(self, states_shown) -> list[tuple[int, str, str]]:
        """At the showdown frame: each revealed combination, any cashout and splash, as result lines."""
        entries: list[tuple[int, str, str]] = []
        if not states_shown or not getattr(states_shown[-1], "ended", False):
            return entries
        last = len(states_shown) - 1
        hand = self.replay_model.hand
        showdown_strings = getattr(hand, "showdownStrings", {}) or {}
        collectees = getattr(hand, "collectees", {}) or {}
        combinations = dict(showdown_strings)
        evaluated_players = {}
        if hand.gametype.get("category", "").lower() == "studhilo":
            frame = self._frame_from_state(states_shown[-1])
            evaluated_players = {player.name: player for player in frame.players}
            for player in frame.players:
                if player.hi_winner or player.lo_winner:
                    combinations.setdefault(player.name, "")
        for name, combo in combinations.items():
            suffix = " (wins)" if name in collectees else ""
            shown = evaluated_players.get(name)
            if shown is not None and (shown.hi_winner or shown.lo_winner):
                result = " / ".join(
                    part for part, won in (("HI winner", shown.hi_winner), ("LO winner", shown.lo_winner)) if won
                )
                if combo:
                    suffix = f" ({result})"
                else:
                    combo, suffix = result, ""
            if combo:
                entries.append((last, f"{name}: {combo}{suffix}", "result"))
        for name, amount in (getattr(hand, "cashOutAmounts", {}) or {}).items():
            entries.append((last, f"{name}: cashout {self._amount(amount)}", "result"))
        # The splash is added by the room, not won from the other players,
        # so it is its own line rather than part of what was collected --
        # the collected figure balances against the bets and would stop
        # balancing if this were folded into it.
        for name, amount in (getattr(hand, "splashWinnings", {}) or {}).items():
            if amount:
                entries.append((last, f"{name}: splash +{self._amount(amount)}", "result"))
        return entries

    def _current_action_summary(self, frame: ReplayFrame) -> str:
        acted = [player for player in frame.players if player.justacted and player.action]
        if not acted:
            return "Start of hand"
        player = acted[-1]
        allin_suffix = " (all-in)" if player.allin and player.action != "collected" else ""
        if player.action == "collected" and player.chips:
            return f"{player.name} collected {self._amount(player.chips)}"
        if player.chips and player.action not in {"folds", "checks"}:
            amount = self._amount(player.chips)
            return f"{player.name} {player.action} {amount}{allin_suffix}"
        return f"{player.name} {player.action}{allin_suffix}"

    def _next_actor_name(self, current_index: int) -> str | None:
        if not getattr(self, "states", None):
            return None
        for state in self.states[current_index + 1 :]:
            for player in state.players.values():
                if player.justacted and player.action:
                    return player.name
        return None

    def _hero_decision_metrics(self, frame: ReplayFrame, current_index: int) -> dict[str, Any]:
        hero = next((player for player in frame.players if player.name == self.Heroes), None)
        if hero is None:
            return {}

        max_chips = max((player.chips for player in frame.players if player.action != "folds"), default=Decimal(0))
        call_amount = max(Decimal(0), max_chips - hero.chips)
        facing_call = call_amount > 0 and frame.pot > 0
        pot_odds_pct = None
        pot_odds_ratio = None
        pot_before_call = final_pot = None
        if facing_call:
            pot_after_call = frame.pot + call_amount
            if pot_after_call > 0:
                pot_odds_pct = (call_amount / pot_after_call) * Decimal(100)
                pot_odds_ratio = frame.pot / call_amount
                pot_before_call, final_pot = frame.pot, pot_after_call
        decision = self._capped_decision(current_index)
        if decision is not None and decision.pot_odds_pct:
            call_amount, pot_odds_pct = decision.call_amount, decision.pot_odds_pct
            pot_odds_ratio = (Decimal(100) - decision.pot_odds_pct) / decision.pot_odds_pct
            pot_before_call, final_pot = decision.pot_before_call, decision.final_pot
            facing_call = True

        hand = getattr(getattr(self, "replay_model", None), "hand", None)
        category = hand.gametype.get("category", "") if hand else ""
        game_info = Card.games.get(category)
        game = (game_info[1] if game_info else None) or category or (hand.gametype.get("base", "") if hand else "")
        if category == "fusion":
            # Card.games evaluates a Fusion showdown as Omaha; equity needs the
            # engine's own Fusion game, which deals the hole cards still to come.
            game = "fusion"
        if game_info and game_info[0] == "draw" and frame.street != game_info[4]:
            # A draw hand shown before the last draw is not the one it will play:
            # its equity depends on draws poker-eval does not play (#831).
            game = None
        estimate = None
        if game:
            cache: dict[Any, tuple[Decimal, bool | None] | None] = getattr(self, "_equity_cache", None) or {}
            self._equity_cache = cache
            key = (
                game,
                tuple((player.name, tuple(player.holecards), player.action) for player in frame.players),
                tuple(sorted(frame.render_board)),
                tuple((street, tuple(frame.board.get(street) or [])) for street in ("FLOP", "TURN", "RIVER")),
            )
            if key not in cache:
                cache[key] = replay_hero_estimate(frame, self.Heroes, game)
            estimate = cache[key]

        # One equity for the hand, whatever the hero does next: the same figure
        # was shown as "Call Eq" and "Push Eq", as if two actions were priced (#872).
        hand_equity_pct = estimate[0] * Decimal(100) if estimate is not None else None
        equity_diff_pts = (
            hand_equity_pct - pot_odds_pct if (hand_equity_pct is not None and pot_odds_pct is not None) else None
        )

        return {
            "hero": hero,
            "call_amount": call_amount,
            "facing_call": facing_call,
            "pot_odds_pct": pot_odds_pct,
            "pot_odds_ratio": pot_odds_ratio,
            "pot_before_call": pot_before_call,
            "final_pot": final_pot,
            "hand_equity_pct": hand_equity_pct,
            "equity_exhaustive": estimate[1] if estimate is not None else None,
            "equity_diff_pts": equity_diff_pts,
            "is_hero_turn": self._next_actor_name(current_index) == self.Heroes,
        }

    def _replay_decision(self, current_index: int, name: str) -> HeroDecision | None:
        """The decision metrics of `name` at a replay step, or None without replay states."""
        states = getattr(self, "states", None)
        if not states or not 0 <= current_index < len(states) or getattr(self, "replay_mode", "hand") == "ofc":
            return None
        return hero_decision(states, current_index, name)

    def _capped_decision(self, current_index: int) -> HeroDecision | None:
        """The hero's call from the replay states, or None.

        The call is capped at the hero's stack and, all-in, the pot at what that
        call can win, side money excluded (#826).
        """
        decision = self._replay_decision(current_index, self.Heroes)
        if decision is None or decision.mode != "call" or not decision.pot_odds_pct:
            return None
        return decision

    def _capped_hero_call(self, current_index: int) -> tuple[Decimal, Decimal, Decimal] | None:
        """The hero's call from the replay states: (amount, pot odds %, ratio), or None."""
        decision = self._capped_decision(current_index)
        if decision is None or decision.pot_odds_pct is None:
            return None
        odds = decision.pot_odds_pct
        return decision.call_amount, odds, (Decimal(100) - odds) / odds

    def _show_all_decisions(self) -> bool:
        checkbox = getattr(self, "all_decisions", None)
        return bool(checkbox is not None and checkbox.isChecked())

    def _shows_spr(self, street: str | None) -> bool:
        """SPR from the second betting round on: before, the pot is only blinds and antes."""
        if not street:
            return False
        hand = getattr(getattr(self, "replay_model", None), "hand", None)
        action_streets = list(getattr(hand, "actionStreets", None) or [])
        first_round = set(action_streets[:2]) if len(action_streets) >= 2 else _FIRST_ROUND_STREETS
        return street not in first_round

    def _show_detailed(self) -> bool:
        checkbox = getattr(self, "detailed_analysis", None)
        return bool(checkbox is not None and checkbox.isChecked())

    def _is_tournament(self) -> bool:
        hand = getattr(getattr(self, "replay_model", None), "hand", None)
        return bool(hand is not None and hand.gametype.get("type") == "tour")

    def _decision_sections(self, frame: ReplayFrame, current_index: int) -> list[PanelSection]:
        """The bet just made and the decision of who acts next, at a replay step (#826, #872).

        The hero's by default: the bet the hero just made, then the hero's next
        decision with the hand's equity. With "Odds for all players" checked,
        the same for whoever bets or acts next.
        """
        states = getattr(self, "states", None)
        if not states or not 0 <= current_index < len(states) or getattr(self, "replay_mode", "hand") == "ofc":
            return []
        if getattr(states[current_index], "ended", False):
            return []
        sections = [self._bet_section(current_index), self._actor_section(frame, current_index)]
        return [section for section in sections if section is not None]

    def _bet_section(self, current_index: int) -> PanelSection | None:
        """The bet or raise just made: its size, and what it asks of a lone opponent."""
        state = self.states[current_index]
        bettor = next(
            (
                name
                for name, player in state.players.items()
                if player.justacted and player.action in {"bets", "raises"}
            ),
            None,
        )
        if not bettor or not (self._show_all_decisions() or bettor == self.Heroes):
            return None
        bet = hero_decision(self.states, current_index, bettor)
        if bet.mode != "bet" or bet.bet_pct is None:
            return None
        return bet_section(
            bettor,
            bet.action,
            bet_pct=bet.bet_pct,
            mdf_pct=bet.mdf_pct,
            fold_equity_pct=bet.fold_equity_pct,
            multiway=len(bet.effective) > 1,
        )

    def _actor_section(self, frame: ReplayFrame, current_index: int) -> PanelSection | None:
        """The player about to act: the call they face, the hero's hand equity, the street's SPR."""
        hero = self.Heroes
        shows_spr = self._shows_spr(self.states[current_index].street)
        actor, decision = action_decision(self.states, current_index, hero)
        if not actor or not (self._show_all_decisions() or actor == hero):
            # Someone else acts: the hero's street SPR stays in view while live.
            hero_spr = hero_decision(self.states, current_index, hero).spr
            spr = format_spr(hero_spr) if shows_spr else ""
            return spr_section(hero, spr, spr_values=hero_spr)
        spr = format_spr(decision.spr) if shows_spr else ""
        tournament = self._is_tournament()
        metrics = self._hero_decision_metrics(frame, current_index) if actor == hero else {}
        equity_pct = metrics.get("hand_equity_pct")
        exhaustive = metrics.get("equity_exhaustive")
        if decision.mode != "call":
            return actor_section(
                actor,
                amount=self._amount,
                equity_pct=equity_pct,
                equity_exhaustive=exhaustive,
                spr=spr,
                spr_values=decision.spr,
            )
        opponents = len(decision.effective)
        if metrics.get("facing_call"):
            # The hero's call as the summary always priced it, capped when all-in.
            call = CallFigures(
                call_amount=metrics["call_amount"],
                pot_odds_pct=metrics["pot_odds_pct"],
                pot_before_call=metrics.get("pot_before_call"),
                final_pot=metrics.get("final_pot"),
                facing_pct=decision.bet_pct,
                equity_pct=equity_pct,
                equity_exhaustive=exhaustive,
                opponents=opponents,
            )
        else:
            call = CallFigures(
                call_amount=decision.call_amount,
                pot_odds_pct=decision.pot_odds_pct,
                pot_before_call=decision.pot_before_call,
                final_pot=decision.final_pot,
                facing_pct=decision.bet_pct,
                equity_pct=equity_pct,
                equity_exhaustive=exhaustive,
                opponents=opponents,
            )
        return actor_section(
            actor, amount=self._amount, call=call, spr=spr, spr_values=decision.spr, tournament=tournament
        )

    def _hand_tourney_id(self, hand) -> int | None:
        """The stored tournament of the hand, whose payouts the dialog edits; None otherwise."""
        if self.shared_hand_id is None or hand.gametype.get("type") != "tour":
            return None
        try:
            from fpdb_3_legacy.tourney_payouts import tourney_for_hand

            return tourney_for_hand(self.db, self.shared_hand_id)
        except Exception:  # noqa: BLE001 - a lookup failure only leaves the button off.
            log.exception("Could not find the tournament of hand %s", self.shared_hand_id)
            return None

    def payouts_clicked(self) -> None:
        if self.shared_tourney_id is None:
            return
        from fpdb_3_legacy.tourney_payouts_dialog import TourneyPayoutsDialog

        self._pause_playback()
        dialog = TourneyPayoutsDialog(self.db, self.shared_tourney_id, self)
        dialog.exec()
        self.payouts_changed(dialog.changed)

    def payouts_changed(self, changed: bool) -> None:
        """Price the hand again with the structure just stored or cleared."""
        if changed and self.shared_hand is not None:
            self.hand_icm = self._price_hand_icm(self.shared_hand)
            self._refresh_inspector()
            self.update()

    def _price_hand_icm(self, hand):
        """The hand's all-in in prize equity (#446), or None; never in the way of the replay."""
        try:
            from fpdb_3_legacy.hand_icm import icm_for_replay

            return icm_for_replay(getattr(self, "db", None), hand, self.shared_hand_id)
        except Exception:  # intentional broad catch: a pricing failure must not stop the replay
            log.exception("ICM pricing failed for hand %s", self.shared_hand_id)
            return None

    def _price_hand_bounty(self, hand):
        """The hand's all-in with the bounty it can win (#447), or None; never in the way of the replay."""
        try:
            from fpdb_3_legacy.hand_bounty import bounty_for_replay

            return bounty_for_replay(getattr(self, "db", None), hand, self.shared_hand_id)
        except Exception:  # intentional broad catch: a pricing failure must not stop the replay
            log.exception("Bounty pricing failed for hand %s", self.shared_hand_id)
            return None

    def _price_cash_allin(self, hand) -> tuple[Any, str]:
        """A cash hand's all-in priced in chips -- the multiway case ICM leaves to tournaments (#872)."""
        if hand.gametype.get("type") == "tour":
            return None, "not a tournament hand"
        try:
            from fpdb_3_legacy.hand_icm import allin_confrontation

            return allin_confrontation(hand)
        except Exception:  # intentional broad catch: a pricing failure must not stop the replay
            log.exception("Cash all-in pricing failed for hand %s", self.shared_hand_id)
            return None, "pricing failed"

    def _decision_options_changed(self, _checked: bool = False) -> None:
        """ "Odds for all players" or "Detailed analysis" changed: show the decision again."""
        self._refresh_inspector()
        self.update()

    def _hidden_cards_changed(self, _checked: bool = False) -> None:
        """The history hides or shows the villains' cards with the table."""
        self._refresh_inspector()
        self._refresh_history(rebuild=True)
        self.update()

    def inspector_collapsed(self, collapsed: bool) -> None:
        """Give the table the room the inspector frees, or take back the width it had.

        The splitter keeps a child's share when only its width limits change, which left the
        folded strip where the panel's left edge was, mid-window, with an empty band beside it.
        """
        total = sum(self.main_splitter.sizes())
        width = INSPECTOR_COLLAPSED_WIDTH if collapsed else self._inspector_open_width
        self.main_splitter.setSizes([max(total - width, 0), width])

    def _inspector_resized(self, *_args) -> None:
        # The width the user dragged the open inspector to, given back when it opens again.
        if not self.inspector.collapsed:
            self._inspector_open_width = max(self.main_splitter.sizes()[1], INSPECTOR_MIN_WIDTH)

    def inspector_action(self, action: str) -> None:
        """A step the inspector offers: entering the payouts ICM waits on."""
        if action == "payouts":
            self.payouts_clicked()

    def inspector_seek(self, index: int) -> None:
        """Go to the step of an action clicked in the inspector's history."""
        if getattr(self, "states", None) and 0 <= index < len(self.states):
            self.stateSlider.setValue(index)

    def _step_label(self) -> str:
        """The step the inspector names: the frame on screen, not the slider's."""
        index = self._frame_on_screen()
        state = self.states[index] if self.states else None
        street = self._button_street_name(getattr(state, "street", None)) or "START"
        return _("%(street)s · action %(step)s/%(total)s") % {
            "street": street.capitalize(),
            "step": index + 1,
            "total": max(1, len(self.states)),
        }

    def set_chip_series(self, series: ChipSeries | None) -> None:
        """Give the replayer the chip curves of the tournament it plays (None: not a tournament)."""
        self.chip_series = series
        inspector = getattr(self, "inspector", None)
        if inspector is not None:
            inspector.set_chip_series(series, self.current_hand_id())

    def current_hand_id(self) -> int | None:
        """The id of the hand on screen, when the list holds hand ids."""
        if not 0 <= self.handidx < len(self.handlist):
            return None
        try:
            return int(self.handlist[self.handidx])
        except (TypeError, ValueError):
            return None

    def _refresh_inspector(self) -> None:
        """Show the step's decision and the actions so far in the inspector (#872).

        It describes the frame on screen, so it reads the selection and not the
        playback slider: a frame chosen by index (#1109) is the one the panel
        beside the table must explain.
        """
        inspector = getattr(self, "inspector", None)
        if inspector is None:
            return
        hand_replay = getattr(self, "replay_mode", "hand") == "hand" and bool(getattr(self, "states", None))
        # An OFC replay has no betting decision to inspect: its own timeline is painted.
        inspector.setVisible(hand_replay)
        if not hand_replay:
            return
        index = self._frame_on_screen()
        frame = self._frame_from_state(self.states[index])
        inspector.set_panel(self._decision_panel(frame, index), self._step_label(), detailed=self._show_detailed())
        inspector.set_timeline(self._inspector_timeline(), index)
        inspector.set_chip_cursor(self.current_hand_id())

    def _inspector_timeline(self) -> list[TimelineRow]:
        """The history entries up to the step shown, as timeline rows (#825, #872).

        The entries carry the action verb, so each line is coloured and given its
        glyph from the action itself, never parsed back out of its text.
        """
        current = self._frame_on_screen()
        rows: list[TimelineRow] = []
        for entry in self._history_entries():
            if entry.index > current:
                break
            if entry.kind == PHASE:
                rows.append(TimelineRow(entry.index, "street", entry.text))
            elif entry.kind == ACTION:
                rows.append(TimelineRow(entry.index, "action", entry.text, entry.action or ""))
            else:  # the end of the hand, and what each winner collected
                rows.append(TimelineRow(entry.index, "result", entry.text, entry.action or ""))
        for index, text, _verb in self._showdown_result_items(self.states[: current + 1]):
            rows.append(TimelineRow(index, "result", text))
        return rows

    def _hero_in_all_in(self, frame: ReplayFrame) -> bool:
        """Whether the money is in with the hero still in the hand: ICM and bounty are priced then."""
        if not any(player.allin for player in frame.players if player.action != "folds"):
            return False
        hero = next((player for player in frame.players if player.name == self.Heroes), None)
        return hero is not None and hero.action != "folds"

    def _bounty_section(self, frame: ReplayFrame) -> PanelSection | None:
        """The bounty a knockout all-in can win (#447), once the hero is in it."""
        if not self._hero_in_all_in(frame):
            return None
        return bounty_section(getattr(self, "hand_bounty", None), self.Heroes)

    def _icm_section(self, frame: ReplayFrame) -> PanelSection | None:
        """The all-in in prize equity (#446), once the hero is in it."""
        if not self._hero_in_all_in(frame):
            return None
        return icm_section(getattr(self, "hand_icm", None), self.Heroes)

    def _cash_allin_section(self, frame: ReplayFrame) -> PanelSection | None:
        """The all-in of a cash hand in chips, once the hero is in it: the cash twin of the ICM section."""
        if self._is_tournament() or not self._hero_in_all_in(frame):
            return None
        return cash_allin_section(
            getattr(self, "cash_allin", None),
            self.Heroes,
            lambda value: self._amount(value, show_plus=True),
            reason=getattr(self, "cash_allin_reason", ""),
        )

    def _decision_panel(self, frame: ReplayFrame, current_index: int) -> DecisionPanel:
        """The summary under the action: the decision, then the all-in priced, then the bounty (#872)."""
        sections = self._decision_sections(frame, current_index)
        # Last: the cash all-in in chips, prize equity (#446), then the bounty a knockout
        # all-in can win (#447), each in its own section and units: never added together.
        for extra in (self._cash_allin_section(frame), self._icm_section(frame), self._bounty_section(frame)):
            if extra is not None:
                sections.append(extra)
        hint = "" if sections else _("Use the arrows or space to review the decisions")
        return DecisionPanel(self._current_action_summary(frame), tuple(sections), hint)

    def _canvas_width(self) -> int:
        canvas = getattr(self, "canvas", None)
        return canvas.width() if canvas is not None else self.width()

    def _canvas_height(self) -> int:
        canvas = getattr(self, "canvas", None)
        return canvas.height() if canvas is not None else self.height()

    def _canvas_rect(self):
        canvas = getattr(self, "canvas", None)
        return canvas.rect() if canvas is not None else self.rect()

    def _reserved_bottom(self) -> int:
        """The room the controls take under the table: none once the table has a canvas of its own."""
        return CANVAS_BOTTOM_MARGIN if getattr(self, "canvas", None) is not None else CONTROL_RESERVED_HEIGHT

    # ------------------------------------------------------------------ #
    # Chip stacks beside the bets and the pot (#948)                     #
    # ------------------------------------------------------------------ #
    def _start_chip_layout(self, frame: ReplayFrame, layout: ReplayLayout, is_final_frame: bool = False) -> None:
        """What the frame's chip groups must stay clear of, before the frame is drawn."""
        table_area_height = max(300, self._canvas_height() - self._reserved_bottom() - HEADER_HEIGHT - TABLE_MARGIN)
        card_scale = max(MIN_CARD_SCALE, min(1.0, layout.table_rect.width() / 880, table_area_height / 520))
        chips = ChipFrame(
            geometry=chip_geometry(card_scale),
            felt=layout.table_rect.adjusted(26, 24, -26, -24),
            quantum=replay_quantum(self._is_tournament()),
            layout=layout,
        )
        button_seat = None
        for player in frame.players:
            seat = layout.seats.get(player.name)
            if seat is None:
                continue
            lift = layout.card_height * 0.2  # winning cards are drawn lifted
            chips.obstacles.append(seat.cards_rect.adjusted(0, -lift, 0, lift))
            chips.obstacles.append(seat.panel_rect)
            # The "Won" amounts must not cover the combination and HI/LO badges.
            badge = GuiReplayer._combo_badge(self, player, seat, card_scale) if is_final_frame else None
            if badge is not None:
                chips.obstacles.append(badge[0])
            if getattr(self.replay_model.hand, "buttonpos", 0) == player.seat:
                button_seat = seat
        # The dealer button clear of every card and seat, and of the board and
        # the pots' place: the amounts, placed next, then go around it (#949).
        if button_seat is not None and not self.dealer.isNull():
            dealer_size = max(24, int(DEALER_BUTTON_BASE_SIZE * card_scale))
            centre_pot = QRectF(layout.table_rect.center().x() - 88, layout.table_rect.center().y() - 14, 176, 28)
            chips.dealer_rect = place_marker(
                dealer_size,
                button_seat.dealer_pos,
                chips.felt,
                [*chips.obstacles, layout.board_rect, layout.pot_rect, centre_pot],
                clearance=chips.geometry.diameter * 0.3,
                seat_panel=button_seat.panel_rect,
                bounds=QRectF(0, HEADER_HEIGHT, self._canvas_width(), self._canvas_height() - self._reserved_bottom()),
            )
            chips.obstacles.append(chips.dealer_rect)
        self.chips = chips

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

    # ------------------------------------------------------------------ #
    # Bets in front of their owner, pots in the middle (#949)            #
    # ------------------------------------------------------------------ #
    def _money_font(self, layout: ReplayLayout) -> QFont:
        table_area_height = max(300, self._canvas_height() - self._reserved_bottom() - HEADER_HEIGHT - TABLE_MARGIN)
        card_scale = max(MIN_CARD_SCALE, min(1.0, layout.table_rect.width() / 880, table_area_height / 520))
        return QFont("Helvetica", max(8, int(10 * card_scale)), QFont.Weight.Bold)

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
        button, the board, the pots and the other amounts. Where nothing is
        clear it keeps the layout's own spot: the amount is always shown.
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
                rects = row_rects(sizes, centre, 1, 8)
            for pot, text, rect in zip(money.pots, texts, rects, strict=True):
                chips.pills.append(MoneyPill(rect, text, pot.amount, pot.kind))
                chips.obstacles.append(rect)

        middle = layout.table_rect.center()
        for player in frame.players:
            seat = layout.seats.get(player.name)
            if seat is None:
                continue
            for item in money.in_front_of(player.name):
                text = self._seat_money_text(item)
                size = size_of(text)
                start = seat.cards_rect.united(seat.panel_rect).center()
                rect = place_along(size, start, middle, chips.felt, chips.obstacles, clearance=clearance)
                if rect is None:
                    rect = centred(seat.bet_rect.center(), size)
                chips.pills.append(MoneyPill(rect, text, item.amount, item.kind, player.name))
                chips.obstacles.append(rect)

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

    def chip_tooltip_at(self, position) -> str:
        """The composition of the chip stack under ``position`` in the canvas, or ``""``."""
        if self.chips is not None:
            for rect, text in self.chips.hits:
                if rect.contains(QPointF(position)):
                    return text
        return ""

    def _frame_count(self) -> int:
        """How many replay frames the hand on screen has."""
        return len(getattr(self, "states", None) or ())

    def _frame_on_screen(self) -> int:
        """The index the canvas paints: the selection, held inside the hand's frames.

        A selection can only ever be in range (:meth:`select_frame` refuses the
        others), so the clamp is what a hand swapped under a stale index needs,
        not a guard against a caller.
        """
        return max(0, min(self.frame_index, self._frame_count() - 1))

    def _is_final_frame(self, index: int) -> bool:
        """Whether *index* is the hand's last frame, the one that shows the end of the hand.

        Isolated from the widget so a direct selection detects the end of the
        hand exactly as the slider at its maximum does, which is what the chip
        placement keys off (#1109).
        """
        return index >= self._frame_count() - 1

    def select_frame(self, index: int) -> None:
        """Show the replay frame at *index* without moving the playback slider (#1109).

        This is the indexed way into :attr:`ReplayModel.states`: it reads the
        step mapping of the frame it selects, so the frame painted is the one the
        slider reaches at that value, the last one included, and the inspector
        beside the table explains that frame. It moves nothing else -- the slider
        keeps its value and a thumb being dragged stays where it is, autoplay
        keeps running or paused as it was, the hand on screen and any note being
        written in the annotation pane are left alone.

        An invalid index is refused rather than clamped: a ``TypeError`` for a
        value that is not an integer (``bool`` included, since ``True`` is not a
        frame) and an ``IndexError`` for a negative index or one past the last
        frame. On an Open Face Chinese replay this is a documented no-op: the OFC
        path keeps selecting its round through the slider, and the index is still
        checked first, so a bad one is never swallowed.
        """
        if isinstance(index, bool) or not isinstance(index, int):
            raise TypeError(f"a replay frame index must be an integer, not {type(index).__name__}")
        count = self._frame_count()
        if not 0 <= index < count:
            raise IndexError(f"replay frame {index} is out of range for a hand of {count} frame(s)")
        if getattr(self, "replay_mode", "hand") != "hand":
            return
        self.frame_index = index
        # The panel and the canvas of the frame selected, built off the paint
        # path as a step change would (#986), so the inspector beside the table
        # explains the frame on screen and not the one the slider still holds.
        self._refresh_inspector()
        self._hud_sync()
        self.canvas.update()
        self.update()

    def paint_canvas(self, widget: QWidget) -> None:
        """Paint the table in the canvas: header, felt, board, seats (#872: no overlay over them)."""
        if not getattr(self, "states", None):
            return
        if not getattr(self, "replay_model", None):
            return
        self._ensure_replayer_assets()

        painter = QPainter(widget)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if getattr(self, "replay_mode", "hand") == "ofc":
            self._paint_ofc_replay(painter)
            return
        index = self._frame_on_screen()
        state = self.states[index]
        frame = self._frame_from_state(state)
        frame.players = order_players_clockwise(frame.players, self.Heroes)
        player_names = [player.name for player in frame.players]
        category = self.replay_model.hand.gametype.get("category", "")
        layout = build_replay_layout(
            self._canvas_width(),
            self._canvas_height(),
            player_names,
            self.Heroes,
            category,
            timeline=False,
            reserved_bottom=self._reserved_bottom(),
        )
        self.render_card_width = layout.card_width
        self.render_card_height = layout.card_height
        self.render_card_spacing = layout.card_spacing
        is_final_frame = self._is_final_frame(index)
        self._start_chip_layout(frame, layout, is_final_frame)

        self._draw_table(painter, layout)
        self._draw_header(painter)
        self._draw_board(painter, frame, layout)
        self._place_money(table_money(state), frame, layout)
        for player in frame.players:
            seat = layout.seats.get(player.name)
            if seat is not None:
                self._draw_player(painter, player, seat, layout, frame.street, is_final_frame)
        self._draw_money(painter, layout)
        self._draw_dynamic_hud(painter, layout)

    def play_hand(self, handidx) -> None:  # noqa: F811
        if handidx < 0 or handidx >= len(self.handlist):
            return
        # An unsaved note belongs to the hand on screen: save it or let the user
        # decide before leaving; a failed save keeps this hand (#977). Always,
        # not only for another index: the same index can be reloaded (a second
        # double-click) or hold another hand after the list was replaced, and
        # either reload resets the pane and drops the draft.
        # Autoplay is held while the question is open, and stays paused when the
        # user declines: otherwise the next tick would ask again, every time.
        resume = bool(getattr(self, "playing", False)) and bool(getattr(self.review_pane, "dirty", False))
        if resume:
            self._pause_playback()
        if not self.review_pane.settle():
            return
        if resume:
            self.play_clicked(True)
        self._apply_replayer_style()
        previous = self.handidx
        self.handidx = handidx
        entry = self.handlist[handidx]
        # Forget the previous hand first, so a hand that fails to load can
        # never be shared under the one shown before it.
        self.shared_hand = None
        self.shared_hero = None
        self.shared_hand_id = None
        # The previous hand's frame contexts never outlive it, even when this
        # hand fails to load (#984); neither may its dynamic HUD panel (#986).
        self.replay_contexts = None
        self._hud_reset_hand(entry, None)
        self.hand_icm = None
        self.hand_bounty = None
        self.cash_allin = None
        self.cash_allin_reason = ""
        self.shared_tourney_id = None
        self.tourney_header = None
        self.replay_blind = None
        self._sync_bb_amounts_toggle()
        self.shareButton.setEnabled(False)
        self.reviewButton.setEnabled(False)
        self.payoutsButton.setEnabled(False)
        is_ofc = self._is_ofc_replay_entry(entry)
        self.replay_mode = "ofc" if is_ofc else "hand"
        if is_ofc:
            ofc_hand = self._load_ofc_replay_entry(entry)
            self.currency = ""
            self.currency_code = "play"
            self.Heroes = ""
            self.replay_model = self._build_ofc_replay_model(ofc_hand)
        else:
            hand = Hand.hand_factory(entry, self.conf, self.db)
            if hand is None:
                log.error("Could not load hand ID %s for replayer", entry)
                self._drop_unloadable_hand(handidx, previous)
                return
            self.shared_hand = hand
            self.shared_hand_id = int(entry) if str(entry).isdigit() else None
            self.currency = hand.sym
            self.currency_code = str(hand.gametype.get("currency", "USD"))
            self.replay_blind = big_blind(hand) if supports_bb_amounts(hand) else None
            self.Heroes = hand.hero or self._resolve_hero(hand.sitename)
            self.replay_model = self._build_replay_model(hand)
            # Built lazily: a frame's context is derived the first time it is asked for.
            self.replay_contexts = ReplayContexts(
                hand,
                self.replay_model.states,
                self.replay_model.steps,
                table_size=self._stored_table_size(entry),
            )
            self.hand_icm = self._price_hand_icm(hand)
            self.hand_bounty = self._price_hand_bounty(hand)
            self.cash_allin, self.cash_allin_reason = self._price_cash_allin(hand)
            self.shared_tourney_id = self._hand_tourney_id(hand)
            self.tourney_header = self._tourney_header(self.shared_tourney_id)
            # Legacy hands without a hero seat: share them from the same point
            # of view the replayer shows, without writing it into the hand.
            if not hand.hero and self.Heroes in {player[1] for player in hand.players}:
                self.shared_hero = self.Heroes
        self.info = self.replay_model.info
        self.states = self.replay_model.states
        self.shareButton.setEnabled(self.shared_hand is not None)
        self.reviewButton.setEnabled(self.shared_hand is not None)
        self.payoutsButton.setEnabled(self.shared_tourney_id is not None)
        self._sync_bb_amounts_toggle()

        for idx in reversed(list(range(self.buttonBox.count()))):
            item = self.buttonBox.takeAt(idx)
            widget = item.widget()
            if widget is not None and widget is not self.review_pane:
                widget.setParent(None)

        self.streetButtons = {}
        self._street_balance = QSpacerItem(0, 0)
        self.buttonBox.addItem(self._street_balance)
        self.buttonBox.addStretch()
        if is_ofc:
            button_names = [f"ROUND{index + 1}" for index in range(len(self.states))]
        else:
            button_names = replay_button_streets(hand)
        for street in button_names:
            if is_ofc:
                try:
                    label = self._ofc_state_label(self.states[int(street.replace("ROUND", "")) - 1])
                except (ValueError, IndexError):
                    label = street.replace("ROUND", "Step ")
            else:
                label = street.capitalize()
            btn = QPushButton(label)
            btn.clicked.connect(lambda checked=False, s=street: self.street_clicked(checked, s))
            btn.setEnabled(street in self.replay_model.seen_streets)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setProperty("streetActive", False)
            self.streetButtons[street] = btn
            self.buttonBox.addWidget(btn)
        self.buttonBox.addStretch()
        self.buttonBox.addWidget(self.review_pane)

        self.stateSlider.setMaximum(max(0, len(self.states) - 1))
        self.stateSlider.setValue(0)
        # The selection follows the hand, not the value the slider happened to
        # hold: setValue(0) emits nothing when it is already 0, as on a reload (#1109).
        self.frame_index = 0
        self._sync_replayer_controls()
        self.history_button.setEnabled(not is_ofc)
        if is_ofc:
            if self.history_dialog is not None:
                self.history_dialog.close()
        else:
            self._refresh_history(rebuild=True)
        self._sync_hand_controls()
        # Playback carries on across a change of hand, from a full step.
        self._restart_play_timer()
        self.update()
        self.review_pane.set_hand(
            self.shared_hand_id,
            ""
            if self.shared_hand_id is not None
            else _("This replay is not a stored hand, so it cannot be annotated."),
        )
        self._balance_street_row()
        if not is_ofc:
            # The dynamic panel is bound to the hand now on screen, with the seats
            # and the profile its own game is configured with.
            self._hud_reset_hand(entry, self.shared_hand)
            self._hud_sync()
        if self.shared_hand_id is not None:
            self.hand_changed.emit(self.shared_hand_id)

    def _balance_street_row(self, *_args: object) -> None:
        """Keep the streets centred: as much room before them as the review icons take after.

        The room is given up first when the window is too narrow for both.
        """
        # A layout puts its spacing beside a widget and none beside a spacer.
        width = self.review_pane.sizeHint().width() + self.buttonBox.spacing()
        self._street_balance.changeSize(width, 0, QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Minimum)
        self.buttonBox.invalidate()

    def _drop_unloadable_hand(self, handidx: int, previous: int) -> None:
        """Pause on the hand still shown, and take the one that cannot be loaded out of the list."""
        self._pause_playback()
        # A new list: the one given belongs to the viewer that opened the replayer.
        self.handlist = [*self.handlist[:handidx], *self.handlist[handidx + 1 :]]
        if previous > handidx:
            previous -= 1
        self.handidx = max(0, min(previous, len(self.handlist) - 1))
        self._sync_hand_controls()
        self.update()

    def _review_dialog_busy(self, busy: bool) -> None:
        """Hold autoplay while a review dialog is open, so it answers for the hand that opened it."""
        if busy:
            self._resume_after_review = bool(self.playing)
            self._pause_playback()
        elif self._resume_after_review:
            self._resume_after_review = False
            if not self.playing:
                self.play_clicked(True)

    def _keep_playback_paused(self) -> None:
        """A kept draft: do not resume when the review dialog's hold ends."""
        self._resume_after_review = False

    def _pause_playback(self) -> None:
        """Stop playing, so no hand is loaded behind the user's back."""
        if self.playing:
            self.play_clicked(False)

    def share_clicked(self) -> None:
        if self.shared_hand is not None:
            self._pause_playback()
            HandShareDialog(self.shared_hand, self, hero=self.shared_hero).exec()

    def preflop_actions_shown(self) -> int:
        """How many of the hand's preflop actions the displayed state has played.

        Past preflop that is all of them, so a review opened on the river still
        points at the hero's last preflop decision.
        """
        hand = self.shared_hand
        total = len((hand.actions.get("PREFLOP") if hand is not None else None) or [])
        if not self.states:
            return 0
        current = self._frame_on_screen()
        start = next((index for index, state in enumerate(self.states) if state.street == "PREFLOP"), None)
        if start is None or current < start:
            return 0
        if self.states[current].street == "PREFLOP" and not getattr(self.states[current], "ended", False):
            return min(current - start, total)
        return total

    def review_clicked(self) -> None:
        if self.shared_hand is not None:
            self._pause_playback()
            HandReviewDialog(
                self.shared_hand,
                self,
                hero=self.shared_hero,
                fpdb_hand_id=self.shared_hand_id,
                applied_preflop=self.preflop_actions_shown(),
                config=self.conf,
            ).exec()

    def increment_state(self) -> None:  # noqa: F811
        """One tick of playback: the next action, or the next hand once this one has been shown."""
        if self.stateSlider.value() < self.stateSlider.maximum():
            if self.playing:
                if self._showdown_held:
                    # Scrubbed back during the pause: leave its slower pace.
                    self._restart_play_timer()
                self.stateSlider.setValue(self.stateSlider.value() + 1)
            return
        if self.playing and self.autoPlayBox.isChecked() and self.handidx < len(self.handlist) - 1:
            if self._showdown_held:
                self.play_hand(self.handidx + 1)
            else:
                self._showdown_held = True
                self.playTimer.start(self._delay_ms(self.SHOWDOWN_DELAY_MS))
            return
        self.playing = False
        self.playPauseButton.setText("Play")
        if getattr(self, "playTimer", None):
            self.playTimer.stop()

    def _delay_ms(self, delay: int) -> int:
        return int(delay / self.speed_multiplier)

    def _restart_play_timer(self) -> None:
        """Give the step now shown its full delay."""
        self._showdown_held = False
        timer = getattr(self, "playTimer", None)
        if self.playing and timer is not None:
            timer.start(self._delay_ms(self.ACTION_DELAY_MS))

    def set_speed(self, multiplier: float) -> None:
        self.speed_multiplier = multiplier
        for speed, button in self.speedButtons.items():
            button.setProperty("streetActive", speed == multiplier)
            button.style().unpolish(button)
            button.style().polish(button)
        self._restart_play_timer()

    def prev_hand_clicked(self, _checked: bool = False) -> None:
        self.play_hand(self.handidx - 1)

    def next_hand_clicked(self, _checked: bool = False) -> None:
        self.play_hand(self.handidx + 1)

    def _sync_hand_controls(self) -> None:
        """The hand list controls, shown only when there is more than one hand to move through."""
        several = len(self.handlist) > 1
        for widget in (self.prevHandButton, self.nextHandButton, self.autoPlayBox):
            widget.setVisible(several)
        self.prevHandButton.setEnabled(self.handidx > 0)
        self.nextHandButton.setEnabled(self.handidx < len(self.handlist) - 1)

    def closeEvent(self, event) -> None:  # noqa: N802
        # A closed replayer must not keep loading hands in the background, nor a
        # dynamic HUD read in flight on a connection of its own (#986).
        if self.playing:
            self.play_clicked(False)
        service, self.hud_service = self.hud_service, None
        if service is not None:
            service.stop()
        self._hud_clear()
        if not self.review_pane.settle():
            event.ignore()
            return
        super().closeEvent(event)

    _FOLD_DURATION = 0.45  # seconds

    def _stored_table_size(self, entry) -> int | None:
        """The table size stored for the hand, which ``Hand.select`` does not restore (#984)."""
        if not str(entry).isdigit():
            return None
        try:
            return stored_table_size(self.db, int(entry))
        except Exception:  # noqa: BLE001 - a missing size leaves the context's table size unknown
            log.warning("Could not read the table size of hand %s", entry, exc_info=True)
            return None

    def replay_context(self, frame_index: int | None = None) -> ReplayContext | None:
        """What a frame knows before its next action (#984): the dynamic replay HUD's input.

        ``frame_index`` defaults to the frame on screen. ``None`` for an Open
        Face Chinese replay, a hand that failed to load, or no hand at all.
        """
        contexts = getattr(self, "replay_contexts", None)
        if contexts is None:
            return None
        if frame_index is None:
            frame_index = self._frame_on_screen()
        return contexts.at(frame_index)

    # ------------------------------------------------------------------ #
    # The dynamic replay HUD (#986)                                       #
    # ------------------------------------------------------------------ #

    def _populate_hud_profiles(self) -> None:
        """Offer the HUD's own profiles under the names the HUD already uses.

        The list is ``Config.get_stat_sets`` -- the stat sets the HUD, its editor
        and Preferences all edit -- so a profile the user made there appears here
        with the same name, and there is no second profile list to drift from it
        (#758). A selection survives a repopulation.
        """
        getter = getattr(self.conf, "get_stat_sets", None)
        names: list[str] = []
        if callable(getter):
            try:
                names = [str(name) for name in getter()]
            except Exception:  # noqa: BLE001 - a broken configuration must not stop the replayer
                log.warning("Could not list the HUD profiles for the replayer", exc_info=True)
        current = self.hud_profile_combo.currentText()
        self.hud_profile_combo.blockSignals(True)
        self.hud_profile_combo.clear()
        self.hud_profile_combo.addItems(names)
        if current in names:
            self.hud_profile_combo.setCurrentText(current)
        self.hud_profile_combo.blockSignals(False)
        self.hud_profile_combo.setEnabled(bool(names) and self.dynamic_hud_box.isChecked())
        if not names:
            self.hud_profile_combo.setToolTip(_("This configuration has no HUD profile to read"))

    def hud_profile_name(self) -> str:
        """The selected profile's name, or ``""`` when the configuration has none."""
        return self.hud_profile_combo.currentText().strip()

    def hud_profile_model(self) -> HudProfile:
        """The selected profile as the panel reads it, rebuilt when the selection moves."""
        name = self.hud_profile_name()
        cached = getattr(self, "_hud_profile_cache", None)
        if cached is not None and cached.name == name:
            return cached
        profile = resolve_profile(name, self._hud_stat_names(name))
        self._hud_profile_cache = profile
        return profile

    def _hud_stat_names(self, name: str) -> list[str]:
        """The ``_stat_name`` of one stat set's cells, in the profile's own grid order."""
        sets = getattr(self.conf, "stat_sets", None)
        stat_set = sets.get(name) if isinstance(sets, dict) else None
        stats = getattr(stat_set, "stats", None)
        if not isinstance(stats, dict):
            return []
        return [str(stat.stat_name) for _position, stat in sorted(stats.items()) if getattr(stat, "stat_name", "")]

    def _hud_parameters(self, hand: Any) -> dict[str, Any]:
        """The HUD parameters a population is taken on, from the configuration (#985).

        The table-size band and the blind band belong to ``hud_ui``, as they do
        for the live aggregate; the game's own stat set is kept as well, so the
        selector can default to the profile the HUD would have picked for this
        hand. A hand with no game information still gets the shipped defaults.
        """
        params: dict[str, Any] = {}
        get_ui = getattr(self.conf, "get_hud_ui_parameters", None)
        if callable(get_ui):
            try:
                params.update(get_ui() or {})
            except Exception:  # noqa: BLE001 - the shipped defaults still make a population
                log.warning("Could not read the HUD parameters for the replayer", exc_info=True)
        get_game = getattr(self.conf, "get_supported_games_parameters", None)
        gametype = getattr(hand, "gametype", None) or {}
        if callable(get_game) and gametype:
            try:
                params.update(get_game(str(gametype.get("category", "")), str(gametype.get("type", "ring"))) or {})
            except Exception:  # noqa: BLE001 - likewise
                log.warning("Could not read this game's HUD parameters", exc_info=True)
        return params

    def dynamic_hud_toggled(self, checked: bool) -> None:
        """Switching the panel on reads; switching it off releases everything it held."""
        self.hud_profile_combo.setEnabled(checked and self.hud_profile_combo.count() > 0)
        if not checked:
            service, self.hud_service = self.hud_service, None
            if service is not None:
                service.stop()
            self._hud_clear()
            return
        # The load path binds the hand only while the panel is on, so that a panel
        # left off costs no read at all: switching it on is where that read
        # happens, and where the guard is asked -- once per hand, not once per
        # step, because whether a session is in progress is a database read too.
        entry = self.handlist[self.handidx] if 0 <= self.handidx < len(self.handlist) else ""
        self._hud_reset_hand(entry, self.shared_hand)
        self._hud_sync()

    def hud_profile_changed(self, _name: str) -> None:
        """A different profile is a different population: nothing read stays current."""
        self._hud_profile_cache = None
        self._hud_resolver_cache = None
        service = self.hud_service
        if service is not None:
            service.invalidate("the replay HUD profile changed")
        self._hud_sync()

    def _hud_service_of(self) -> ReplayHudService:
        """The read service, created on first use and kept for the window's life."""
        service = self.hud_service
        if service is None:
            service = ReplayHudService(self.conf, parent=self)
            service.changed.connect(self._hud_readouts_changed)
            self.hud_service = service
        return service

    def _hud_seat_players(self, entry: Any) -> dict[Any, Any]:
        """The stored player id of every seat of this hand, read once per hand.

        A population is one person's hands (#985), and one person is a
        ``Players`` row: the seat number alone would mix two players who sat in
        the same chair on different days.
        """
        getter = getattr(self.db, "get_seat_players", None)
        if not callable(getter) or not str(entry).isdigit():
            return {}
        try:
            return getter(int(entry)) or {}
        except Exception:  # noqa: BLE001 - a population without identities is reported, not guessed
            log.warning("Could not read the players of hand %s", entry, exc_info=True)
            return {}

    def _hud_reset_hand(self, entry: Any, hand: Any) -> None:
        """Forget the previous hand's panel, its seats and its profile binding.

        Called on every load, before the new hand can fail: nothing a previous
        hand showed may be read as this one's -- neither its contexts (#984) nor
        its panel.
        """
        self.hud_view = None
        self.hud_placement = None
        self.hud_refusal = ""
        self.hud_guard_checked = False
        self.hud_players = {}
        self.hud_params = {}
        self._hud_profile_cache = None
        self._hud_resolver_cache = None
        self.hud_hand_key = f"hand:{entry}"
        service = self.hud_service
        if service is not None:
            service.invalidate("another hand was loaded")
        if not self.dynamic_hud_box.isChecked() or hand is None:
            self._hud_clear()
            return
        self.hud_players = self._hud_seat_players(entry)
        self.hud_params = self._hud_parameters(hand)
        default = self._hud_default_profile()
        if default:
            self.hud_profile_combo.blockSignals(True)
            self.hud_profile_combo.setCurrentText(default)
            self.hud_profile_combo.blockSignals(False)
            self._hud_profile_cache = None

    def _hud_default_profile(self) -> str:
        """The profile the game is configured with, when the selector knows it."""
        stat_set = self.hud_params.get("game_stat_set")
        name = str(getattr(stat_set, "name", "") or "")
        available = {self.hud_profile_combo.itemText(index) for index in range(self.hud_profile_combo.count())}
        return name if name in available else ""

    def _hud_resolver(self) -> HudSituationResolver | None:
        """The panel rules this profile names, as the live HUD reads them (#298).

        The replay is a post-session screen with a switch of its own -- the
        "Show Dynamic HUD" box -- so the live switch ("Show the panels that fit
        the hand"), the consent (#647) and the room policy (#756) that gate
        *live* panels are deliberately not consulted here (#986): nothing of
        this panel reaches a table or changes the HUD's own configuration. What
        is shared is the rule list and the resolver, so the spot a frame shows
        is named the way the HUD names it, and there is one rule set to edit.
        """
        name = self.hud_profile_name()
        cached = getattr(self, "_hud_resolver_cache", None)
        if cached is not None and cached[0] == name:
            return cached[1]
        configured: list[Any] = []
        fallback = ""
        try:
            replay_getter = getattr(self.conf, "get_replay_panel_rules", None)
            if callable(replay_getter):
                rules, fallback = replay_getter()
                configured = list(rules or [])
            else:
                live_getter = getattr(self.conf, "get_hud_panel_rules", None)
                configured = list(live_getter() or []) if callable(live_getter) else []
                fallback = str(getattr(self.conf, "hud_panel_fallback", "") or "")
        except Exception:  # noqa: BLE001 - a broken rule set leaves the plain street label
            log.warning("Could not read the HUD panel rules for the replayer", exc_info=True)
            configured = []
        resolver = None
        if configured:
            resolver = HudSituationResolver(configured, fallback=str(fallback or ""), enabled=True).for_profile(name)
            if not resolver.rules:
                resolver = None
        self._hud_resolver_cache = (name, resolver)
        return resolver

    def _hud_panel_for(self, context: ReplayContext) -> str:
        """Which panel the profile's rules name for this frame, from its immutable context."""
        resolver = self._hud_resolver()
        if resolver is None or context.hud is None:
            return ""
        try:
            selection = resolver.resolve(context.hud)
        except Exception:  # noqa: BLE001 - one unusual spot must not blank the whole panel
            log.warning("The HUD panel rules could not be resolved for this frame", exc_info=True)
            return ""
        return selection.panels[0] if selection.panels else ""

    def _hud_street_panel_for(self, context: ReplayContext) -> str:
        """The panel the rules name for the street as the whole table sees it (#986).

        Resolved from :func:`street_context` -- the street, the pot, how many are
        in -- so every waiting seat shows the same panel and none borrows the
        actor's spot. Only rules that test table fields alone are asked
        (:func:`is_table_rule`): a rule on a seat's own position, facing action
        or aggressor flag would otherwise match on that field's default. A rule
        that states nothing (the profile's "always" panel) or the fallback is not
        a street panel: the seats then show the street's name instead, which is
        what a reader needs to know.
        """
        resolver = self._hud_resolver()
        table = street_context(context)
        if resolver is None or table is None:
            return ""
        try:
            table_rules = HudSituationResolver(
                [rule for rule in resolver.rules if is_table_rule(rule)], fallback=resolver.fallback, enabled=True
            )
            rule = table_rules.resolving_rule(table)
        except Exception:  # noqa: BLE001 - one unusual spot must not blank the whole panel
            log.warning("The HUD panel rules could not be resolved for this street", exc_info=True)
            return ""
        if rule is None or not rule.when:
            return ""
        return rule.panel_for(table)

    def _hud_specs(self, context: ReplayContext) -> tuple[list[ReplayPopulationSpec], list[ReplayPopulationSpec]]:
        """The populations this frame needs: every seat's core, and the actor's spot.

        One spec per seat, anchored on the replayed hand's own start time (#985);
        the acting seat gets a second one, narrowed to the decision in front of it
        by the frame's immutable context (#984). Nothing else is asked for, so a
        frame costs the reads it shows and no more.
        """
        hand = self.shared_hand
        profile = self.hud_profile_model()
        core: list[ReplayPopulationSpec] = []
        contextual: list[ReplayPopulationSpec] = []
        if hand is None:
            return core, contextual
        for seat in context.seats:
            row = self.hud_players.get(seat.seat) or {}
            player_id = row.get("player_id") if isinstance(row, dict) else None
            try:
                spec = spec_for_hand(
                    hand,
                    player=seat.name,
                    player_id=int(player_id) if player_id is not None else None,
                    hud_params=self.hud_params,
                    window=WINDOW_ALL,
                )
            except ValueError:
                log.info("The replay HUD cannot anchor hand %s: it has no start time", self.hud_hand_key)
                return core, contextual
            core.append(spec)
            spot = context.hud_for(seat.name)
            if spot is not None and profile.contextual:
                contextual.append(spec.with_context(**spot.filters()))
        return core, contextual

    def _hud_guard_reason(self) -> str:
        """Why the panel stays shut, or ``""`` when nothing is in play.

        The replayer is a post-session screen (``docs/fair-play.md``); a panel
        that reconstructs history beside a session still running would sit next
        to play. What "a session in progress" is has already been decided (#395),
        so the Session Guard's own rule is asked here rather than a second one
        written -- and a check that cannot run keeps the panel shut.
        """
        ids: list[int] = []
        getter = getattr(self.db, "get_hero_player_ids", None)
        sites = getattr(self.conf, "get_supported_sites", None)
        if not (callable(getter) and callable(sites)):
            # No way to name the seats that are the user's own: the guard has
            # nothing to look a session up by, and a panel that cannot be checked
            # stays shut.
            return _("this database cannot say which seats are yours, so the panel stays shut")
        try:
            for site in sites():
                ids.extend(int(player_id) for player_id in getter(site) or [])
        except Exception:  # noqa: BLE001 - a guard that cannot run keeps the panel shut
            log.warning("Could not read the hero ids for the replay HUD guard", exc_info=True)
            return _("the seats that are yours could not be read, so the panel stays shut")
        return live_session_reason(self.db, ids)

    def _hud_clear(self) -> None:
        """Forget the panel, on screen and in the inspector: off, or no frame to show."""
        self.hud_view = None
        self.hud_placement = None
        self._hud_status("")
        inspector = getattr(self, "inspector", None)
        if inspector is not None:
            inspector.set_hud_panel(None)
        self.update()

    def _hud_status(self, text: str) -> None:
        """Show, or clear, the line that says what the panel is."""
        label = getattr(self, "hud_status_label", None)
        if label is None:
            return
        label.setText(text)
        label.setToolTip(text)
        label.setVisible(bool(text))

    def _hud_sync(self, *, request: bool = True) -> None:
        """Rebuild the panel of the frame on screen; the only place a read is asked for.

        This runs on a step change, a hand load, a profile change and the control,
        never from ``paintEvent``: the canvas paints what this left in
        :attr:`hud_view`, and asks the database nothing (#986).
        """
        if not self.dynamic_hud_box.isChecked() or getattr(self, "replay_mode", "hand") != "hand":
            self._hud_clear()
            return
        context = self.replay_context()
        profile = self.hud_profile_model()
        if context is None or self.shared_hand is None:
            self._hud_clear()
            return
        if not self.hud_guard_checked:
            self.hud_refusal = self._hud_guard_reason()
            self.hud_guard_checked = True
        if self.hud_refusal:
            self._hud_show(
                build_hud_view(
                    context,
                    profile=profile,
                    readouts={},
                    state=HUD_REFUSED,
                    reason=self.hud_refusal,
                    hand_key=self.hud_hand_key,
                    currency=self.currency_code,
                )
            )
            return
        service = self._hud_service_of()
        service.begin(self.hud_hand_key, profile.name)
        core_specs, contextual_specs = self._hud_specs(context)
        if not core_specs:
            # No start time means no cutoff, and a population anchored on "now"
            # would be a different question (#985): the panel says so instead.
            self._hud_show(
                build_hud_view(
                    context,
                    profile=profile,
                    readouts={},
                    state=HUD_NO_CUTOFF,
                    reason=_("this hand has no start time to anchor the cutoff on"),
                    hand_key=self.hud_hand_key,
                    currency=self.currency_code,
                )
            )
            return
        if request:
            service.ensure(core_specs, tuple(stat.name for stat in profile.core))
            if contextual_specs:
                service.ensure(contextual_specs, tuple(stat.name for stat in profile.contextual))
        readouts: dict[str, SeatReadout] = {}
        for spec in core_specs:
            readouts[spec.player] = SeatReadout(core=service.readout(spec))
        for spec in contextual_specs:
            current = readouts.get(spec.player) or SeatReadout()
            readouts[spec.player] = SeatReadout(core=current.core, contextual=service.readout(spec))
        self._hud_show(
            build_hud_view(
                context,
                profile=profile,
                spec=core_specs[0] if core_specs else None,
                readouts=readouts,
                state=service.state,
                reason=service.error,
                generation=service.generation,
                hand_key=self.hud_hand_key,
                currency=self.currency_code,
                panel_id=self._hud_panel_for(context),
                street_panel_id=self._hud_street_panel_for(context),
            )
        )

    def _hud_show(self, view: ReplayHudView) -> None:
        """Keep one frame's panel, and say on screen what its numbers are."""
        self.hud_view = view
        inspector = getattr(self, "inspector", None)
        if inspector is not None:
            inspector.set_hud_panel(view, placement=getattr(self, "hud_placement", None))
        self._hud_status(view.status_line() if view.state != HUD_OFF else "")
        self.update()

    def _hud_readouts_changed(self) -> None:
        """A read landed or failed: rebuild the panel of the frame still on screen."""
        self._hud_sync(request=False)

    def _hud_extra_obstacles(self) -> list[Any]:
        """What the frame already drew that a block must not cover: the amounts."""
        chips = self.chips
        if chips is None:
            return []
        return [pill.rect for pill in chips.pills]

    def _hud_block_size(self, block: Any, scale: float) -> BlockSize:
        """How much room one block's text needs, measured once per frame."""
        title_metrics = QFontMetrics(QFont("Helvetica", max(7, int(8 * scale)), QFont.Weight.Bold))
        value_metrics = QFontMetrics(QFont("Helvetica", max(7, int(8 * scale)), QFont.Weight.DemiBold))
        drawn = block.rows(compact=False)
        width = title_metrics.horizontalAdvance(block.title) + 16
        for cell in drawn:
            width = max(width, value_metrics.horizontalAdvance(f"{cell.label} {cell.text}") + 16)
        width = max(int(96 * scale), min(width, int(240 * scale)))
        row_height = value_metrics.height() + 2
        # The compact form still draws the block's own compact cells -- the sample
        # line -- below the title, so its height has to hold them: a title-only
        # height painted the sample outside the block's background.
        compact_rows = len(block.rows(compact=True))
        return BlockSize(
            width=width,
            height=title_metrics.height() + 6 + row_height * max(1, len(drawn)),
            compact_height=title_metrics.height() + 6 + row_height * compact_rows,
        )

    def _draw_dynamic_hud(self, painter: QPainter, layout: ReplayLayout) -> None:
        """Paint the blocks where the placement put them; nothing is read here.

        The view was built off this path (:meth:`_hud_sync`) and only its geometry
        is decided now, from the layout the frame already computed (#872): blocks
        keep clear of the felt, the board, the pot, the amounts, the cards and the
        seats, fall back to their one-line form, then to the inspector.

        The placement of the frame before is passed on, so a block keeps its
        anchor while it still fits (#986); it is forgotten with the hand
        (:meth:`_hud_reset_hand`) and whenever the canvas changes size, since the
        seats themselves move then.
        """
        view = self.hud_view
        if view is None or not view.visible:
            self.hud_placement = None
            return
        canvas_size = (self._canvas_width(), self._canvas_height())
        previous = self.hud_placement if getattr(self, "_hud_placement_canvas", None) == canvas_size else None
        self._hud_placement_canvas = canvas_size
        scale = max(MIN_CARD_SCALE, min(1.0, layout.table_rect.width() / 880, self._canvas_height() / 520))
        sizes = {seat.player: self._hud_block_size(seat.block, scale) for seat in view.seats if seat.block.drawn}
        placement = place_blocks(
            placement_slots(layout),
            sizes,
            canvas=HudRect(0.0, 0.0, float(canvas_size[0]), float(canvas_size[1])),
            obstacles=layout_obstacles(layout, self._hud_extra_obstacles()),
            reserved_top=HEADER_HEIGHT,
            previous=previous,
        )
        if placement != self.hud_placement:
            # Where the blocks went is also what the inspector has to list for the
            # seats that fit nowhere, so it is told once per change, not per paint.
            self.hud_placement = placement
            inspector = getattr(self, "inspector", None)
            if inspector is not None:
                inspector.set_hud_panel(view, placement=placement)
        for placed in placement.blocks:
            seat = view.seat(placed.player)
            if seat is not None and seat.block.drawn:
                self._paint_hud_block(painter, placed, seat, scale)

    def _paint_hud_block(self, painter: QPainter, placed: PlacedBlock, seat: HudSeat, scale: float) -> None:
        """One block: its title bar in the panel's colour, then one line per value."""
        block = seat.block
        rect = QRectF(placed.rect.x, placed.rect.y, placed.rect.width, placed.rect.height)
        title_font = QFont("Helvetica", max(7, int(8 * scale)), QFont.Weight.Bold)
        value_font = QFont("Helvetica", max(7, int(8 * scale)), QFont.Weight.DemiBold)
        title_height = QFontMetrics(title_font).height() + 6
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor(block.title_background).lighter(160), 1.0))
        painter.setBrush(QColor(hud_presentation.ROLE_BACKGROUNDS[block.role]))
        painter.drawRoundedRect(rect, 6, 6)
        title_rect = QRectF(rect.x(), rect.y(), rect.width(), title_height)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(block.title_background))
        painter.drawRoundedRect(title_rect, 6, 6)
        painter.setPen(QColor(hud_presentation.PANEL_TITLE_FG))
        painter.setFont(title_font)
        painter.drawText(
            title_rect.adjusted(6, 0, -6, 0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            block.title,
        )
        painter.setFont(value_font)
        row_height = QFontMetrics(value_font).height() + 2
        top = title_rect.bottom() + 1
        for cell in block.rows(compact=placed.compact):
            row_rect = QRectF(rect.x() + 6, top, rect.width() - 12, row_height)
            painter.setPen(QColor(_hud_cell_color(cell)))
            painter.drawText(row_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, cell.label)
            painter.drawText(row_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, cell.text)
            top += row_height
        painter.restore()

    def slider_changed(self, value) -> None:  # noqa: F811
        # The playback path is one way into the selection: the slider drives the
        # frame the canvas paints, before anything reads it (#1109).
        self.frame_index = value
        if getattr(self, "states", None):
            self._sync_replayer_controls()
            self._maybe_start_fold_animation(value)
            self._refresh_history()
            # The frame's own context is immutable (#984): the panel is resolved
            # from it here, never from the painter.
            self._hud_sync()
        self.update()

    def _history_blind(self) -> Decimal | None:
        """The big blind the history counts amounts in, once the replayer can show them (#824)."""
        active_big_blind = getattr(self, "_active_big_blind", lambda: None)
        return active_big_blind()

    def _history_entries(self) -> list:
        if getattr(self, "replay_mode", "hand") != "hand" or not getattr(self, "states", None):
            return []
        return replay_history_entries(
            self.states, self.currency_code, blind=self._history_blind(), shows_cards=self._history_shows_cards
        )

    def _history_shows_cards(self, name: str) -> bool:
        """Whether the history may show *name*'s cards: the hero's always, the others' unless the table hides them."""
        toggle = getattr(self, "showCards", None)
        return name == self.Heroes or toggle is None or not toggle.isChecked()

    def _refresh_history(self, rebuild: bool = False) -> None:
        """Keep an open history on the state shown, rebuilt for a new hand or amount unit."""
        dialog = getattr(self, "history_dialog", None)
        if dialog is None or not dialog.isVisible():
            return
        blind = self._history_blind()
        if rebuild or blind != dialog.blind:
            dialog.set_entries(self._history_entries(), self.stateSlider.value(), blind)
        else:
            dialog.sync(self.stateSlider.value())

    def history_seek(self, index: int) -> None:
        """Show the state an entry of the history points at."""
        if self.playing:
            self.play_clicked(False)
        self.stateSlider.setValue(max(0, min(self.stateSlider.maximum(), index)))

    def history_clicked(self, _checked: bool = False) -> None:
        """Open the action history, or close it when it is already open."""
        if getattr(self, "replay_mode", "hand") != "hand" or not getattr(self, "states", None):
            return
        if self.history_dialog is not None and self.history_dialog.isVisible():
            self.history_dialog.close()
            return
        if self.history_dialog is None:
            self.history_dialog = ReplayHistoryDialog(self, self.history_seek, self.keyPressEvent)
            # Amounts follow the big-blind toggle where the replayer has one (#824).
            toggle = getattr(self, "bbAmounts", None)
            if toggle is not None and hasattr(toggle, "toggled"):
                toggle.toggled.connect(lambda _checked: self._refresh_history())
        self.history_dialog.show()
        self._refresh_history(rebuild=True)
        self.history_dialog.raise_()
        self.history_dialog.activateWindow()

    def _maybe_start_fold_animation(self, value) -> None:
        """Trigger fold (muck) and draw (discard) animations for this frame."""
        if getattr(self, "replay_mode", "hand") == "ofc":
            return
        if value == self._fold_anim_value:
            return
        self._fold_anim_value = value
        states = getattr(self, "states", None)
        if not states or value < 0 or value >= len(states):
            return
        state = states[value]
        now = time.monotonic()
        started = False
        for p in state.players.values():
            if not getattr(p, "justacted", False):
                continue
            action = getattr(p, "action", None) or ""
            if action == "folds":
                self._fold_anim[p.name] = now
                started = True
            elif action.startswith("discards") and getattr(p, "discardCount", 0):
                self._discard_anim[p.name] = now
                started = True
        if started and not self._fold_timer.isActive():
            self._fold_timer.start(16)

    def _fold_tick(self) -> None:
        now = time.monotonic()
        self._fold_anim = {n: t for n, t in self._fold_anim.items() if now - t < self._FOLD_DURATION}
        self._discard_anim = {n: t for n, t in self._discard_anim.items() if now - t < self._FOLD_DURATION}
        self.update()
        if not self._fold_anim and not self._discard_anim:
            self._fold_timer.stop()

    def _fold_progress(self, name: str) -> float:
        t0 = self._fold_anim.get(name)
        if t0 is None:
            return 1.0
        return max(0.0, min(1.0, (time.monotonic() - t0) / self._FOLD_DURATION))

    def _discard_progress(self, name: str):
        t0 = self._discard_anim.get(name)
        if t0 is None:
            return None
        return max(0.0, min(1.0, (time.monotonic() - t0) / self._FOLD_DURATION))

    def play_clicked(self, checkState) -> None:  # noqa: F811
        self.playing = not self.playing
        if not getattr(self, "playTimer", None):
            self.playTimer = QTimer()
            self.playTimer.timeout.connect(self.increment_state)
        if self.playing:
            self.playPauseButton.setText("Pause")
            self._restart_play_timer()
        else:
            self.playPauseButton.setText("Play")
            self.playTimer.stop()

    def keyPressEvent(self, event) -> None:  # noqa: F811
        if event.key() == Qt.Key.Key_A and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            self.history_clicked()
            return
        action = self._key_actions().get(event.key())
        if action is not None:
            action()
        else:
            QWidget.keyPressEvent(self, event)

    def start_clicked(self, checkState) -> None:
        self.stateSlider.setValue(0)

    def end_clicked(self, checkState) -> None:
        self.stateSlider.setValue(self.stateSlider.maximum())

    def prev_clicked(self, checkState) -> None:
        self.stateSlider.setValue(max(0, self.stateSlider.value() - 1))

    def next_clicked(self, checkState) -> None:
        self.stateSlider.setValue(min(self.stateSlider.maximum(), self.stateSlider.value() + 1))

    def street_clicked(self, checkState, street) -> None:
        if getattr(self, "replay_mode", "hand") == "ofc" and str(street).startswith("ROUND"):
            try:
                self.stateSlider.setValue(max(0, min(self.stateSlider.maximum(), int(str(street)[5:]) - 1)))
            except ValueError:
                pass
            return
        for i, state in enumerate(self.states):
            if self._button_street_name(state.street) == self._button_street_name(street):
                self.stateSlider.setValue(i)
                break


def _room_money(hand) -> Decimal:
    """The room-funded pot seed in displayed units (``Hand.pot.stp``), 0 without one."""
    return max(Decimal(0), Decimal(pot_seed_cents(hand)) / 100)


def _table_cap(hand) -> Decimal:
    """The per-hand cap of a cap table in displayed units, 0 on any other table."""
    return max(Decimal(0), Decimal(cap_limit_cents(hand)) / 100)


class TableState:
    def __init__(self, hand) -> None:
        self.pot = Decimal(0)
        self.street: str | None = None
        self.board = hand.board
        self.renderBoard: set[str] = set()
        # A board hybrid (Drawmaha) deals a flop, turn or river on each draw
        # round, so the round that deals one reveals that board street (#1157).
        self.drawBoardStreets: dict[str, str] = getattr(hand, "drawBoardStreets", None) or {}
        self.bet = Decimal(0)
        self.called = Decimal(0)
        self.gametype = hand.gametype["category"]
        self.gamebase = hand.gametype["base"]
        self.allin = False
        self.allinThisStreet = False
        self.ended = False
        self.newpot = Decimal()
        # Uncalled bets handed back on this frame, by player: drawn in front of
        # them for that one frame (#949).
        self.returned_now: dict[str, Decimal] = {}
        # Money the room puts in the pot (Winamax Escape/heads-up splash,
        # BetRivers STP via Hand.addSTP): in the pot, in nobody's stack.
        # The decision arithmetic counts it, as the room pays it out (#843).
        self.room_money = _room_money(hand)
        # The most one player may put into the hand on a cap table, 0 elsewhere:
        # chips behind above it cannot be bet, so effective stacks stop there.
        self.cap = _table_cap(hand)

        self.players = {}
        # print ('hand.players', hand.players)
        # print (type(hand.players))
        # print (type(self.players))
        # for name, chips, seat in hand.players[-1]:
        #     self.players.append(Player(name, chips, seat))
        #     #  self.players[name] = Player(hand, name, chips, seat)
        for items in hand.players:
            # print (items)
            # print ('type', (type(items)))
            # print (items[0])
            # print (items[1])
            # print (items[2])
            # print (items[3])

            self.players[items[1]] = Player(hand, items[1], items[2], int(items[0]))
            log.debug(f"Items player: {self.players[items[1]]}")

    def startPhase(self, phase) -> None:
        self.street = phase
        self.newpot = self.newpot
        self.returned_now = {}
        if phase in ("BLINDSANTES", "PREFLOP", "DEAL"):
            return

        self.renderBoard.add(phase)
        board_street = self.drawBoardStreets.get(phase)
        if board_street and self.board.get(board_street):
            self.renderBoard.add(board_street)

        for player in list(self.players.values()):
            player.justacted = False
            if player.chips > self.called:
                # A bet nobody could match in full, after an all-in for less.
                excess = player.chips - self.called
                player.stack += excess
                player.returned += excess
                self.returned_now[player.name] = excess
                player.chips = self.called
            self.pot += player.chips

            player.chips = Decimal(0)
            if phase in ("THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH"):
                player.holecards = player.streetcards[self.street]
        self.bet = Decimal(0)
        self.called = Decimal(0)
        self.allinThisStreet = False

    def updateForAction(self, action) -> None:
        self.returned_now = {}
        for player in list(self.players.values()):
            player.justacted = False

        player = self.players[action[0]]
        player.action = action[1]
        player.justacted = True
        if action[1] == "folds" or action[1] == "checks":
            if action[1] == "folds":
                player.folded = True
        elif action[1] == "raises" or action[1] == "bets":
            if self.allinThisStreet:
                self.called = Decimal(self.bet)
            else:
                self.called = Decimal(0)
            diff = self.bet - player.chips
            self.bet += action[2]
            player.chips += action[2] + diff
            player.stack -= action[2] + diff
            self.newpot += action[2] + diff
        elif action[1] == "big blind":
            self.bet = action[2]
            player.chips += action[2]
            player.stack -= action[2]
            self.newpot += action[2]
        elif action[1] == "calls" or action[1] == "small blind" or action[1] == "secondsb":
            player.chips += action[2]
            player.stack -= action[2]
            self.called = max(self.called, player.chips)
            self.newpot += action[2]
        elif action[1] == "both":
            player.chips += action[2]
            player.stack -= action[2]
            self.newpot += action[2]
        elif action[1] == "ante":
            self.pot += action[2]
            player.stack -= action[2]
            # Dead money the player always contests: pot odds keep it whole (#826).
            player.antes += action[2]
            self.newpot += action[2]
        elif action[1] == "discards":
            player.action = (player.action or "") + " " + str(action[2])
            try:
                player.discardCount = int(action[2])
            except (TypeError, ValueError):
                player.discardCount = 0
            if len(action) > 3 and action[3]:
                cards = action[3]
                player.discardCards = cards.split() if isinstance(cards, str) else list(cards)
                # Must be hero as we have discard information.  Update holecards now.
                player.holecards = player.streetcards[self.street]
            else:
                player.discardCards = []
        elif action[1] == "stands pat":
            pass
        elif action[1] == "bringin":
            self.bet = action[2]
            player.chips += action[2]
            player.stack -= action[2]
            self.newpot += action[2]
        else:
            log.warning(f"unhandled action: {action!s}")

        if player.stack == 0 and action[1] not in ("folds", "checks", "discards", "stands pat"):
            self.allinThisStreet = True
            player.allin = True

    def computePots(self) -> list[tuple[str, Decimal]]:
        """Split the money committed so far into main/side pots.

        Returns a list of (label, amount) tuples. A genuine split into
        "Main pot" and "Side pot N" is only produced when a still-contending
        player is all-in for less than another player's contribution: an
        all-in player caps the pot they can win, so chips committed beyond
        that cap form a side pot they cannot contest. Players who are merely
        behind in the current betting round (still live, with chips left) do
        NOT create a side pot -- they are presumed able to match the bet, so
        an uneven, mid-street betting state stays a single pot. Each player's
        contribution is the chips that have left their stack; folded players'
        money stays in the pot as dead money but they are not eligible to win.
        A layer with a single contributor is an uncalled bet and is excluded
        (it is returned to the bettor).
        """
        if self.ended:
            # Money has been pushed to the winner(s); the central pot is empty.
            return [("Pot", Decimal(0))]

        contributions = {}
        for name, p in self.players.items():
            committed = p.startStack - p.stack
            if committed > 0:
                contributions[name] = committed

        total = sum(contributions.values())
        if not contributions:
            return [("Pot", self.newpot)]

        folded = {name for name, p in self.players.items() if p.folded}

        # Only a non-folded all-in player caps a pot; a live player who is
        # simply behind in the betting round does not. Without any such cap
        # the whole thing is one pot.
        cap_levels = sorted(
            {
                contributions[name]
                for name, p in self.players.items()
                if p.allin and not p.folded and name in contributions
            },
        )
        if not cap_levels:
            return [("Pot", Decimal(total))]

        # Pot boundaries are the all-in caps, plus the overall top so that any
        # chips committed above the highest cap (e.g. a live player betting
        # beyond an all-in) land in their own layer.
        boundaries = list(cap_levels)
        top = max(contributions.values())
        if boundaries[-1] < top:
            boundaries.append(top)

        layers: list[list[Any]] = []
        prev = Decimal(0)
        for level in boundaries:
            contributors = [c for c in contributions.values() if c > prev]
            amount = sum(min(c, level) - prev for c in contributors)
            eligible = frozenset(n for n, c in contributions.items() if c > prev and n not in folded)
            prev = level
            if len(contributors) <= 1:
                # Only one player committed into this layer: uncalled bet, returned.
                continue
            if amount > 0:
                layers.append([amount, eligible])

        # Merge adjacent layers that share the same set of eligible winners.
        merged: list[list[Any]] = []
        for amount, eligible in layers:
            if merged and merged[-1][1] == eligible:
                merged[-1][0] += amount
            else:
                merged.append([amount, eligible])

        if not merged:
            return [("Pot", Decimal(total))]
        if len(merged) == 1:
            # Single contended pot (uncalled bets, if any, were excluded above).
            return [("Pot", merged[0][0])]

        result: list[tuple[str, Decimal]] = [("Main pot", Decimal(merged[0][0]))]
        for index, (amount, _eligible) in enumerate(merged[1:], start=1):
            result.append((f"Side pot {index}", amount))
        return result

    def endHand(self, collectees, returned) -> None:
        self.pot = Decimal(0)
        self.ended = True
        self.returned_now = {}
        for player in list(self.players.values()):
            player.justacted = False
            player.chips = Decimal(0)
            if self.gamebase == "draw":
                # Fall back to the player's current holecards if the final street
                # has no per-street draw cards (e.g. the hand ended before a draw).
                player.holecards = player.streetcards.get(self.street, player.holecards)
        for name, amount in list(collectees.items()):
            player = self.players[name]
            player.chips += amount
            player.action = "collected"
            player.justacted = True
        for name, amount in list(returned.items()):
            # Only what a new street has not handed back already: the history
            # lists the whole uncalled bet, and it went back to the stack once.
            player = self.players[name]
            still_out = amount - player.returned
            if still_out > 0:
                player.stack += still_out
                player.returned += still_out
                self.returned_now[name] = still_out


class Player:
    def __init__(self, hand, name, stack, seat) -> None:
        self.stack = Decimal(stack)
        self.startStack = Decimal(stack)
        self.chips = Decimal(0)
        self.antes = Decimal(0)
        # Uncalled bets handed back so far (#949).
        self.returned = Decimal(0)
        self.seat = seat
        self.name = name
        self.action: str | None = None
        self.justacted = False
        self.allin = False
        self.folded = False
        self.discardCount = 0
        self.discardCards: list[str] = []
        self.holecards = hand.join_holecards(name, asList=True)
        if (
            hand.gametype["base"] == "stud"
            and name in getattr(hand, "sharedCard7Players", set())
            and hand.sharedCard7
            and self.holecards
            and self.holecards[-1] == hand.sharedCard7
        ):
            self.holecards = self.holecards[:-1]
        self.streetcards = {}
        if hand.gametype["base"] == "draw":
            for street in hand.actionStreets[1:]:
                self.streetcards[street] = hand.join_holecards(
                    name,
                    asList=True,
                    street=street,
                )
            self.holecards = self.streetcards[hand.actionStreets[1]]
        elif hand.gametype["base"] == "stud":
            for i, street in enumerate(hand.actionStreets[1:]):
                self.streetcards[street] = self.holecards[: i + 3]
            self.holecards = self.streetcards[hand.actionStreets[1]]
        log.debug(f"Seat: {seat}")
        self.x = 0.5 * cos(2 * self.seat * pi / hand.maxseats)
        self.y = 0.8 * sin(2 * self.seat * pi / hand.maxseats)


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]

    # Launch the replayer GUI like the original
    config = Configuration.Config()
    sql = SQL.Sql(db_server=config.get_db_parameters()["db-server"])

    from PySide6.QtWidgets import QApplication

    app = QApplication([])
    handlist = [10, 39, 40]
    replayer = GuiReplayer(config, sql, None, handlist)
    replayer.play_hand(0)

    app.exec()
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
