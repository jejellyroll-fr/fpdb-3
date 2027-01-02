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
import itertools
import os
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from functools import partial
from math import cos, hypot, pi, sin
from typing import Any
from uuid import uuid4

import defusedxml.ElementTree
from PySide6.QtCore import QEvent, QMargins, QPointF, QRectF, QSize, QSizeF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QKeySequence,
    QLinearGradient,
    QPaintDevice,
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
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpacerItem,
    QSplitter,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy import (
    SQL,
    Card,
    Configuration,
    Database,
    Deck,
    Hand,
    appearance_bus,
    appearance_settings,
    color_contrast,
    deck_preferences,
    replay_skin_preferences,
)
from fpdb_3_legacy.action_events import cap_limit_cents, pot_seed_cents
from fpdb_3_legacy.draw_decision_reference import DrawDecisionReference, verified_draw_frame
from fpdb_3_legacy.equity import EquityUnavailableError, calculate_equity, fusion_pockets
from fpdb_3_legacy.hand_review_dialog import HandReviewDialog
from fpdb_3_legacy.hand_review_pane import HandReviewPane, repository_for
from fpdb_3_legacy.hand_share import big_blind, game_name, supports_bb_amounts
from fpdb_3_legacy.hand_share_dialog import HandShareDialog
from fpdb_3_legacy.http_capture_ofc import OFCHand, build_ofc_hand, load_ofc_hand
from fpdb_3_legacy.hud_day import as_utc, parse_time
from fpdb_3_legacy.hud_profiles import HudContext
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import format_currency, format_number, format_utc_datetime
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.plo4_scenario_dialog import review_scenario
from fpdb_3_legacy.replay_chip_series import ChipSeries
from fpdb_3_legacy.replay_context import (
    ReplayContext,
    ReplayContexts,
    ReplayStep,
    stored_table_size,
)
from fpdb_3_legacy.replay_down_cards import DOWN_CARD_DROP, DOWN_CARD_TINT, down_card_slots
from fpdb_3_legacy.replay_felt import FeltContour
from fpdb_3_legacy.replay_history import ACTION, PHASE, phase_heading, replay_history_entries
from fpdb_3_legacy.replay_history_dialog import ReplayHistoryDialog
from fpdb_3_legacy.replay_hud_reader import HUD_ERROR, ReplayHudService, live_session_reason
from fpdb_3_legacy.replay_hud_stats import ReplayHudQuestion
from fpdb_3_legacy.replay_hud_windows import ReplayHudLayer
from fpdb_3_legacy.replay_inspector import (
    INSPECTOR_COLLAPSED_WIDTH,
    INSPECTOR_MIN_WIDTH,
    ReplayInspector,
    TimelineRow,
)
from fpdb_3_legacy.replay_labels import (
    action_label,
    collected_text,
    named_line,
    seat_result,
    step_heading,
    street_label,
    with_all_in,
)
from fpdb_3_legacy.replay_range_dialog import ReplayRangeDialog
from fpdb_3_legacy.replay_research_handoff import HandoffRefused, ReplayOrigin, ResearchHandoff, handoff_for_frame
from fpdb_3_legacy.replay_skin_renderer import ReplaySkinRenderer, load_skin_renderer
from fpdb_3_legacy.replay_tourney_header import TourneyHeader, load_tourney_header
from fpdb_3_legacy.replay_weighted_equity import ReplayRangeRequest, replay_range_request
from fpdb_3_legacy.replayer_chip_painter import (
    ChipFrame,
)
from fpdb_3_legacy.replayer_decision import HeroDecision, action_decision, hero_decision
from fpdb_3_legacy.replayer_money import table_money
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
REPLAYER_COMPACT_WIDTH = 1000
#: Below this width auto-play, the speeds, History, Share and Cards and table go to the
#: Options menu (#1820). Wider than the inspector's fold: with a hand list, the full
#: transport row needs about 1050 px in French.
REPLAYER_COMPACT_CONTROLS_WIDTH = 1100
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

#: The playable felt contour is the table rectangle inset by the frame rail (#1110).
FELT_INSET_X = 26
FELT_INSET_Y = 24
#: When a skin supplies the felt, its artwork fills the whole table rectangle and the
#: seat ring is placed on that contour at this fraction of the inscribed radius, pulled
#: slightly inside the artwork so cards and panels rest on it rather than on its edge.
SKIN_RING_FRACTION = 0.92
#: The built-in seat ring, as fractions of the table's width and height (#1110).
BUILTIN_RING_X = 0.56
BUILTIN_RING_Y = 0.62
#: How many steps a skin's ring may take from its contour to the built-in ring.
SKIN_RING_STEPS = 10
#: The clear space kept between two seats on a skin, before scaling.
SEAT_GAP = 4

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
    for street in ("FLOPET", "FLOP", "TURN", "RIVER"):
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


def best_hand(holecards: list[str], board: list[str], base: str, category: str, *, ranking_rule=None):
    """Return (rank_tuple, frozenset_of_cards) for the best high hand, or
    (None, frozenset()) when it cannot be resolved.

    Respects the game rules: Omaha-style games must use exactly two hole cards
    and three board cards; flop games (hold'em) use any five of hole+board;
    stud/draw use the best five hole cards.
    """
    hole = [c for c in holecards if _is_real_card(c)]
    board = [c for c in board if _is_real_card(c)]
    cat = (category or "").lower()
    if cat == "6_holdem":
        # A standard Hold'em ranking can reverse Short Deck winners. Require
        # an explicitly selected rule before highlighting a calculated hand.
        from fpdb_3_legacy.short_deck_reference import rank_hand

        if ranking_rule is None or len(hole) != 2 or not 3 <= len(board) <= 5:
            return (None, frozenset())
        short_pool = hole + board
        try:
            rank_hand(short_pool, ranking_rule)  # Validate the complete set of cards.
            return max(((rank_hand(five, ranking_rule), frozenset(five))
                        for five in itertools.combinations(short_pool, 5)), key=lambda item: item[0])
        except ValueError:
            return (None, frozenset())
    if cat in ("27_razz", "razz"):
        # Lowball needs its own ranking rules.
        return (None, frozenset())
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


def best_hand_cards(holecards: list[str], board: list[str], base: str, category: str, *, ranking_rule=None) -> frozenset:
    """Return only the cards forming the best high hand (see ``best_hand``)."""
    return best_hand(holecards, board, base, category, ranking_rule=ranking_rule)[1]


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


def hand_category_name(rank, *, ranking_rule=None) -> str:
    """Human-readable name for a rank tuple returned by ``best_hand``."""
    if not rank:
        return ""
    if ranking_rule in {"shortdeck_straight_over_trips_v1", "shortdeck_trips_over_straight_v1"}:
        names = {5: "Full House", 6: "Flush"}
        if ranking_rule == "shortdeck_trips_over_straight_v1":
            names.update({3: "Straight", 4: "Three of a Kind"})
        return names.get(rank[0], _CATEGORY_NAMES.get(rank[0], ""))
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
class ReplayLayout:  # pylint: disable=too-many-instance-attributes  # one table's full geometry record
    table_rect: QRectF
    board_rect: QRectF
    pot_rect: QRectF
    timeline_rect: QRectF
    card_width: int
    card_height: int
    card_spacing: float
    seats: dict[str, SeatLayout] = field(default_factory=dict)
    #: The playable felt contour's bounding box and shape ("ellipse" or "stadium"),
    #: explicit so seat and chip geometry can be aligned to the visible felt (#1110).
    felt_rect: QRectF = field(default_factory=QRectF)
    felt_shape: str = "ellipse"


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
    # Draw games: the seat marker of the player's exchange in the current round
    # ("PAT", "D2", "D0", "D?") and its status, while that round lasts (#1617).
    draw_badge: str | None = None
    draw_status: str | None = None
    # Draw games: the hole-card slots filled by the cards just drawn, on the frame
    # of the draw itself; they arrive from the deck while the discard animates.
    replaced_slots: tuple[int, ...] = ()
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


def full_hand_count(category: str) -> int:
    """How many cards a player holds once every street is dealt: seven in stud, not the first three."""
    return visible_hole_card_count(category, None, final_frame=True)


def card_pixmap(view: Any, card_index: int, drawn_width: float) -> QPixmap:
    """The picture of a card drawn ``drawn_width`` wide, without its decoration when that is small (#1192)."""
    deck = getattr(view, "deck_inst", None)
    if deck is None or not card_index or drawn_width >= CARD_WIDTH:
        return view.cardImages[card_index]
    suit, rank = divmod(card_index - 1, 13)
    return deck.card("hdcs"[suit], rank + 2, drawn_width=drawn_width)


def action_colors(action: str | None, highlighted: bool = False) -> tuple[QColor, QColor, QColor]:
    """Return panel, border and accent colors for a player/action state."""
    normalized = (action or "").lower()
    if normalized == "folds":
        return QColor("#2a2226"), QColor("#ff6f79"), QColor("#ff6f79")
    if normalized in {"bets", "raises", "completes"}:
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


@dataclass(frozen=True)
class _SeatPlacer:
    """Where the name panel and the cards of a seat go around the seat's centre."""

    card_scale: float
    panel_size: QSizeF
    cards_size: QSizeF
    usable_bottom: float
    usable_right: float

    def place(self, anchor: SeatAnchor, center: QPointF) -> tuple[QRectF, QRectF]:
        """The panel and the cards of the seat centred on *center*, inside the canvas."""
        card_scale = self.card_scale
        panel_w, panel_h = self.panel_size.width(), self.panel_size.height()
        card_w, card_h = self.cards_size.width(), self.cards_size.height()
        panel_rect = QRectF(center.x() - panel_w / 2, center.y() + int(24 * card_scale), panel_w, panel_h)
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

        panel_rect.moveTop(max(HEADER_HEIGHT + 6, min(panel_rect.y(), self.usable_bottom - panel_h - 10)))
        cards_rect.moveTop(max(HEADER_HEIGHT + 6, min(cards_rect.y(), self.usable_bottom - card_h - 16)))
        panel_rect.moveLeft(max(8, min(panel_rect.x(), self.usable_right - panel_w - 8)))
        cards_rect.moveLeft(max(8, min(cards_rect.x(), self.usable_right - card_w - 8)))
        if panel_rect.intersects(cards_rect):
            if anchor.y < -0.6:
                cards_rect.moveTop(panel_rect.bottom() + int(6 * card_scale))
            else:
                cards_rect.moveBottom(panel_rect.top() - int(6 * card_scale))
        cards_rect.moveTop(max(HEADER_HEIGHT + 6, min(cards_rect.y(), self.usable_bottom - card_h - 16)))
        cards_rect.moveLeft(panel_rect.center().x() - card_w / 2)
        cards_rect.moveLeft(max(8, min(cards_rect.x(), self.usable_right - card_w - 8)))
        panel_rect.moveLeft(cards_rect.center().x() - panel_w / 2)
        panel_rect.moveLeft(max(8, min(panel_rect.x(), self.usable_right - panel_w - 8)))
        return panel_rect, cards_rect


def seat_overlap(seats: list[tuple[QRectF, QRectF]], middle: tuple[QRectF, ...] = (), gap: float = 0.0) -> float:
    """How much the seats cover each other and the *middle* of the table, in square points.

    A seat is its name panel and its cards. The empty corner between a wide panel and
    narrower cards is not content, so one seat may use another's. With a *gap*, two
    seats closer than that count as covering each other.
    """
    total = 0.0
    margin = gap / 2
    grown = [[rect.adjusted(-margin, -margin, margin, margin) for rect in seat] for seat in seats]
    for index, seat in enumerate(grown):
        others = [rect for other in grown[index + 1 :] for rect in other]
        for rect in seat:
            for other in (*others, *middle):
                shared = rect.intersected(other)
                total += max(0.0, shared.width()) * max(0.0, shared.height())
    return total


def _seat_centers(
    anchors: list[SeatAnchor],
    table_rect: QRectF,
    contour: FeltContour | None,
    placer: _SeatPlacer,
    middle: tuple[QRectF, ...],
) -> list[QPointF]:
    """The centre of every seat: on the built-in ring, or on a skin's contour.

    The cards and the panels have a minimum size, so a full table does not always fit
    on a skin's contour without one seat hiding another. The whole ring then moves
    from the contour towards the built-in ring, by the smallest step that keeps the
    seats apart (#1110). Where no step does, the one that hides the least is kept.
    """
    middle_of_table = table_rect.center()
    builtin = [
        QPointF(
            middle_of_table.x() + anchor.x * (table_rect.width() * BUILTIN_RING_X),
            middle_of_table.y() + anchor.y * (table_rect.height() * BUILTIN_RING_Y),
        )
        for anchor in anchors
    ]
    if contour is None:
        seats = [placer.place(anchor, center) for anchor, center in zip(anchors, builtin, strict=True)]
        compact_table = (
            len(anchors) >= 8
            and table_rect.width() <= 420.01
            and placer.usable_right >= 528
            and placer.usable_bottom <= 414.01
        )
        compact_gap = 4 * placer.card_scale
        if not compact_table or not seat_overlap(seats, middle, gap=compact_gap):
            return builtin

        # The ring can crowd itself once the cards reach their smallest readable size.
        # Search nearby, clamped placements for just those compact configurations.
        centers = list(builtin)

        def score_seat(index: int, center: QPointF, candidate_centers: list[QPointF]) -> float:
            anchor = anchors[index]
            seat = placer.place(anchor, center)
            margin = compact_gap / 2
            seat = tuple(rect.adjusted(-margin, -margin, margin, margin) for rect in seat)
            other_seats = [
                rect.adjusted(-margin, -margin, margin, margin)
                for other_index, (other_anchor, other_center) in enumerate(
                    zip(anchors, candidate_centers, strict=True)
                )
                if other_index != index
                for rect in placer.place(other_anchor, other_center)
            ]
            collisions = 0
            area = 0.0
            for rect in seat:
                for other in (*other_seats, *middle):
                    shared = rect.intersected(other)
                    shared_area = max(0.0, shared.width()) * max(0.0, shared.height())
                    if shared_area:
                        collisions += 1
                        area += shared_area
            origin = builtin[index]
            movement = (center.x() - origin.x()) ** 2 + (center.y() - origin.y()) ** 2
            return collisions * 10_000 + area * 100 + movement * 10

        for _iteration in range(12):
            changed = False
            for index, center in enumerate(centers):
                best_score = score_seat(index, center, centers)
                best_center = center
                for dx in range(-96, 97, 8):
                    for dy in range(-96, 97, 8):
                        candidate_center = center + QPointF(dx, dy)
                        candidate_centers = list(centers)
                        candidate_centers[index] = candidate_center
                        candidate_score = score_seat(index, candidate_center, candidate_centers)
                        if candidate_score < best_score:
                            best_score = candidate_score
                            best_center = candidate_center
                if best_center != center:
                    centers[index] = best_center
                    changed = True
            if not changed or all(score_seat(index, center, centers) == 0 for index, center in enumerate(centers)):
                break
        return centers
    rx = table_rect.width() * 0.5 * SKIN_RING_FRACTION
    ry = table_rect.height() * 0.5 * SKIN_RING_FRACTION
    on_contour = [contour.ring_point(anchor.x, anchor.y, rx, ry) for anchor in anchors]
    best, least = on_contour, float("inf")
    for step in range(SKIN_RING_STEPS + 1):
        share = step / SKIN_RING_STEPS
        centers = [start + (end - start) * share for start, end in zip(on_contour, builtin, strict=True)]
        seats = [placer.place(anchor, center) for anchor, center in zip(anchors, centers, strict=True)]
        overlap = seat_overlap(seats, middle, SEAT_GAP * placer.card_scale)
        if overlap < least:
            best, least = centers, overlap
        if not overlap:
            break
    return best


def _rect_gap(point: QPointF, rect: QRectF) -> float:
    """The distance from a point to the nearest edge of a rectangle."""
    dx = max(rect.left() - point.x(), 0.0, point.x() - rect.right())
    dy = max(rect.top() - point.y(), 0.0, point.y() - rect.bottom())
    return hypot(dx, dy)


def _compact_bet_rects(
    preferred: dict[str, QRectF],
    bounds: QRectF,
    obstacles: tuple[QRectF, ...],
    seat_areas: dict[str, QRectF],
) -> dict[str, QRectF]:
    """Keep compact-table bet labels in open felt, clear of seats and the pot."""
    margin = 4.0
    step = 8
    options: dict[str, list[QRectF]] = {}
    for name, original in preferred.items():
        width, height = original.width(), original.height()
        candidates = []
        min_x = int(bounds.left() + margin)
        max_x = int(bounds.right() - width - margin)
        min_y = int(bounds.top() + margin)
        max_y = int(bounds.bottom() - height - margin)
        for y in range(min_y, max_y + 1, step):
            for x in range(min_x, max_x + 1, step):
                rect = QRectF(x, y, width, height)
                distance = (rect.center().x() - original.center().x()) ** 2 + (
                    rect.center().y() - original.center().y()
                ) ** 2
                owner_gap = _rect_gap(rect.center(), seat_areas[name])
                candidates.append((owner_gap, distance, rect))
        candidates.sort(key=lambda item: (item[0], item[1]))
        available = []
        for owner_gap, _distance, rect in candidates:
            padded = rect.adjusted(-margin, -margin, margin, margin)
            if any(padded.intersects(obstacle) for obstacle in obstacles):
                continue
            other_gap = min(_rect_gap(rect.center(), area) for other, area in seat_areas.items() if other != name)
            if other_gap < owner_gap:
                continue
            available.append(rect)
            if len(available) == 256:
                break
        options[name] = available

    order = sorted(preferred, key=lambda name: len(options[name]))
    result: dict[str, QRectF] = {}
    placed: list[QRectF] = []
    nodes = 0
    budget = 20_000

    def assign(index: int) -> bool:
        nonlocal nodes
        if index == len(order):
            return True
        name = order[index]
        for rect in options[name]:
            nodes += 1
            if nodes > budget:
                return False
            padded = rect.adjusted(-margin, -margin, margin, margin)
            if any(padded.intersects(other.adjusted(-margin, -margin, margin, margin)) for other in placed):
                continue
            result[name] = rect
            placed.append(rect)
            feasible = all(
                any(
                    all(
                        not candidate.adjusted(-margin, -margin, margin, margin).intersects(
                            current.adjusted(-margin, -margin, margin, margin)
                        )
                        for current in placed
                    )
                    for candidate in options[remaining]
                )
                for remaining in order[index + 1 :]
            )
            if feasible and assign(index + 1):
                return True
            placed.pop()
            del result[name]
        return False

    if assign(0):
        return result
    # No disjoint owner region was available; preserve the original seat-relative pills.
    return preferred


def build_replay_layout(
    width: int,
    height: int,
    player_names: list[str],
    hero_name: str | None = None,
    category: str = "",
    *,
    timeline: bool = True,
    reserved_bottom: int = CONTROL_RESERVED_HEIGHT,
    felt_shape: str = "ellipse",
    skin_felt: bool = False,
) -> ReplayLayout:
    """Compute a responsive table layout independent from the old fixed pixels.

    The replayer paints the table in a canvas of its own beside the inspector
    (#872): no timeline to leave room for, and the controls are below it.

    The playable felt contour is explicit on the returned layout (#1110):
    ``felt_rect`` is the bounding box of the visible felt and ``felt_shape`` its
    shape. Without a skin the felt is the built-in ellipse inset from the frame
    and the seat ring is the long-standing one, retained unchanged. When a skin
    supplies the felt (``skin_felt``) its artwork fills the whole table rectangle
    and the ring is placed on that contour -- ellipse or stadium -- so seats follow
    the artwork that is actually visible.
    """
    usable_bottom = height - reserved_bottom
    has_timeline = timeline and width >= TIMELINE_MIN_WINDOW_WIDTH
    timeline_width = min(340, max(260, int(width * 0.16))) if has_timeline else 0
    right_reserved = timeline_width + TABLE_MARGIN * 2 if has_timeline else TABLE_MARGIN
    table_area_width = max(360, width - TABLE_MARGIN - right_reserved)
    minimum_table_area_height = 180 if height < 360 else 300
    table_area_height = max(minimum_table_area_height, usable_bottom - HEADER_HEIGHT - TABLE_MARGIN)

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
    felt_rect = table_rect.adjusted(FELT_INSET_X, FELT_INSET_Y, -FELT_INSET_X, -FELT_INSET_Y)
    contour = FeltContour(QRectF(table_rect), felt_shape) if skin_felt else None
    if contour is not None:
        # A skin's felt artwork fills the whole table rectangle (#1110).
        felt_rect = QRectF(table_rect)

    # The place of the whole hand from the first street on: the seats do not move when a
    # card is dealt, and neither a neighbour nor an amount takes the room it will need.
    num_cards = full_hand_count(category) if category else 4
    num_cards = max(2, num_cards)
    compact_panels = len(ordered_names) >= 8 and width <= 560 and height <= 426
    panel_width = max(
        100 if compact_panels else 130,
        int(PLAYER_PANEL_WIDTH * card_scale * (0.78 if compact_panels else 1.0)),
    )
    placer = _SeatPlacer(
        card_scale=card_scale,
        panel_size=QSizeF(
            panel_width,
            max(38, int(PLAYER_PANEL_HEIGHT * card_scale)),
        ),
        cards_size=QSizeF(card_width + (num_cards - 1) * card_spacing, card_height),
        usable_bottom=usable_bottom,
        usable_right=width - right_reserved,
    )
    anchors = seat_anchors(len(ordered_names))
    centers = _seat_centers(anchors, table_rect, contour, placer, (board_rect, pot_rect))

    preferred_bets = {}
    for index, name in enumerate(ordered_names):
        anchor, center = anchors[index], centers[index]
        panel_rect, cards_rect = placer.place(anchor, center)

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
        preferred_bets[name] = QRectF(bet_x - bet_w / 2, bet_y - bet_h / 2, bet_w, bet_h)
        seats[name] = SeatLayout(
            seat=index,
            center=center,
            cards_rect=cards_rect,
            panel_rect=panel_rect,
            bet_rect=preferred_bets[name],
            dealer_pos=dealer_pos,
        )

    if len(ordered_names) >= 8 and width <= 560 and height <= 440:
        bet_obstacles = [board_rect, pot_rect]
        for seat in seats.values():
            bet_obstacles.extend((seat.panel_rect, seat.cards_rect))
            dealer_size = int(DEALER_BUTTON_BASE_SIZE * card_scale)
            bet_obstacles.append(QRectF(
                seat.dealer_pos.x() - dealer_size / 2,
                seat.dealer_pos.y() - dealer_size / 2,
                dealer_size,
                dealer_size,
            ))
        bet_bounds = QRectF(8, HEADER_HEIGHT + 6, width - 16, usable_bottom - HEADER_HEIGHT - 12)
        seat_areas = {name: seat.panel_rect.united(seat.cards_rect) for name, seat in seats.items()}
        bet_rects = _compact_bet_rects(preferred_bets, bet_bounds, tuple(bet_obstacles), seat_areas)
        for name, bet_rect in bet_rects.items():
            seats[name].bet_rect = bet_rect

    return ReplayLayout(
        table_rect=table_rect,
        board_rect=board_rect,
        pot_rect=pot_rect,
        timeline_rect=timeline_rect,
        card_width=card_width,
        card_height=card_height,
        card_spacing=card_spacing,
        seats=seats,
        felt_rect=felt_rect,
        felt_shape=felt_shape if skin_felt else "ellipse",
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
        self.setMinimumSize(560, 300)

    def paintEvent(self, event) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt API
        self._replayer.paint_canvas(self)

    def resizeEvent(self, event) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt API
        """The seats move with the size of the table, and the HUD beside them."""
        super().resizeEvent(event)
        self._replayer.canvas_resized()

    def event(self, event) -> bool:  # Qt API
        """A chip stack's tooltip: what it is made of (#948)."""
        if event.type() == QEvent.Type.ToolTip:
            text = self._replayer.chip_tooltip_at(event.pos())
            if text:
                QToolTip.showText(event.globalPos(), text, self)
                return True
            if not self.toolTip():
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

    def __init__(self, config, querylist, mainwin, handlist, db=None, *, show_window: bool = True) -> None:
        QWidget.__init__(self, None)
        self.resize(1800, 1080)
        # A half-screen replay keeps its table usable by folding the inspector.
        # The folded strip, splitter and margins leave at least 560 px for the table.
        self.setMinimumSize(640, 480)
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
        # The HUD on the replayed table (#986): the read of its statistics, the
        # windows showing them, and what the hand on screen is asked about.
        self.hud_service: ReplayHudService | None = None
        self.hud_layer: ReplayHudLayer | None = None
        self.hud_question: ReplayHudQuestion | None = None
        self.hud_refusal = ""
        self._hud_profile_choices: dict[tuple[str, str], str] = {}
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

        # The preferred face and back resolve through the shared precedence
        # (#1187): per-screen override, then the opt-in shared choice, then
        # the current behaviour (the hud_ui node for the faces, the default
        # back) — so an upgrade changes nothing until the user opts in. A stale
        # face resolves to the complete deck actually loaded (#1183).
        choice = deck_preferences.resolve_deck_choice(self.conf, deck_preferences.REPLAYER)
        self._deck_inventory = Deck.scan_deck_inventory(os.path.join(self.conf.graphics_path, "cards"))
        self.deckType = Deck.resolve_deck_type(self._deck_inventory, choice.face)
        self.deckBack = choice.back

        # Cards and felt are permanent preferences, edited in Configure → Cards and
        # table (#1820): one shortcut opens its Replayer section, instead of six
        # controls competing with the review actions for the width of this row.
        self.cardsTableButton = QPushButton(_("Cards and table…"))
        self.cardsTableButton.setObjectName("replayerCardsTable")
        self.cardsTableButton.setToolTip(_with_shortcut(_("Card decks and table skin"), "C"))
        self.cardsTableButton.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.cardsTableButton.clicked.connect(self.open_cards_table)
        appearance_bus.subscribe(self.appearance_changed)

        # The hand's phases and actions, each one a click away (#825, after
        # thecrawler1's fork); also opened and closed with A.
        self.history_dialog: ReplayHistoryDialog | None = None
        self._range_dialog: ReplayRangeDialog | None = None
        self._range_dialog_key: tuple[int | None, int] | None = None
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

        # The decision on screen, asked of Research with the hands before this one (#987).
        self._window_token = uuid4().hex
        self._research_windows: list[QWidget] = []
        self.researchButton = QPushButton(_("Research this decision..."))
        self.researchButton.setObjectName("replayResearchDecision")
        self.researchButton.setToolTip(
            _("Open Research on the player to act, counting only the hands that started before this one")
        )
        self.researchButton.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.researchButton.clicked.connect(self.research_clicked)
        self.buttonBox2.addWidget(self.researchButton)

        self.scenarioButton = QPushButton(_("PLO4 scenario..."))
        self.scenarioButton.setToolTip(_("Review a local conditional-EV scenario for this hand"))
        self.scenarioButton.setEnabled(False)
        self.scenarioButton.clicked.connect(lambda: review_scenario(self))
        self.buttonBox2.addWidget(self.scenarioButton)

        # The payout structure ICM prices the hand with (#446), for a stored tournament hand.
        self.shared_tourney_id: int | None = None
        self.payoutsButton = QPushButton(_("Payouts..."))
        self.payoutsButton.setToolTip(_("Enter or apply this tournament's payout structure, for ICM"))
        self.payoutsButton.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.payoutsButton.setEnabled(False)
        self.payoutsButton.clicked.connect(self.payouts_clicked)
        self.buttonBox2.addWidget(self.payoutsButton)
        self.buttonBox2.addWidget(self.cardsTableButton)

        # The HUD of the tables on the replayed one (#986): its own windows, with
        # the statistics each player had *before* this hand was dealt. Off by
        # default, and it never writes HUD_config.xml or the HUD's positions.
        self.dynamic_hud_box = QCheckBox(_("Show Dynamic HUD"))
        self.dynamic_hud_box.setToolTip(
            _("Show your HUD on the replayed table, with the statistics each player had before this hand was dealt")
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
                "HUD profile shown on the replayed table. The panels it has in HUD Preferences > Dynamic Panels "
                "follow the hand here, even when they are off at the tables."
            )
        )
        self.hud_profile_combo.setMaximumWidth(170)
        self.hud_profile_combo.setEnabled(False)
        self.hud_profile_combo.currentTextChanged.connect(self.hud_profile_changed)
        self._populate_hud_profiles()
        self._setup_compact_options()

        # The HUD switch joins the transport row: a row of its own would take height
        # away from the table. Its profile is chosen from the Options menu (#1820),
        # where the selector's list is offered as it is when the menu opens.
        self.playbackBox.addSpacing(14)
        self.playbackBox.addWidget(self.dynamic_hud_box)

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
        self.inspector.range_requested.connect(self.weighted_range_clicked)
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
        self._inspector_auto_collapsed = False
        self.main_splitter.splitterMoved.connect(self._inspector_resized)
        self.replayBox.addWidget(self.main_splitter, 1)
        self.replayBox.addWidget(self.stateSlider, False)
        # When the HUD's numbers are from, or why there are none (#986).
        self.hud_status_label = QLabel("")
        self.hud_status_label.setObjectName("replayHudStatus")
        # A refusal can quote a player name from the hand history: plain text only.
        self.hud_status_label.setTextFormat(Qt.TextFormat.PlainText)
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
        self._fold_anim_value: int | None = None  # slider value the current anims belong to
        self._fold_timer = QTimer()
        self._fold_timer.timeout.connect(self._fold_tick)

        self.tableImage = None
        self.playerBackdrop = None

        self.cardImages: list[Any] | None = None
        self.deck_inst = Deck.Deck(
            self.conf, deck_type=self.deckType, card_back=self.deckBack, height=CARD_HEIGHT, width=CARD_WIDTH
        )
        self._apply_replayer_style()
        self._install_shortcuts()
        # The window itself holds the keyboard. Without it Qt gives it to the first icon
        # Tab reaches, and Space would favorite the hand instead of playing it (#977).
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFocus()
        if show_window:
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
        QShortcut(QKeySequence(Qt.Key.Key_C), self).activated.connect(self.open_cards_table)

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

    def _apply_deck_choice(self, face: str, back: str) -> None:
        """Rebuild the deck from an explicit face+back and repaint the table (#1187).

        The face is resolved against the inventory so ``deckType`` stays the
        deck actually loaded even when a stale preference comes back (#1183).
        Only the pictures change: the hand, the frame and playback stay.
        """
        inventory = getattr(self, "_deck_inventory", None)
        if inventory is None:
            self._deck_inventory = inventory = Deck.scan_deck_inventory(os.path.join(self.conf.graphics_path, "cards"))
        face = Deck.resolve_deck_type(inventory, face)
        self.deckType = face
        self.deckBack = back
        self.deck_inst = Deck.Deck(self.conf, deck_type=face, card_back=back, height=CARD_HEIGHT, width=CARD_WIDTH)
        self.cardImages = None
        # The table is a child widget with its own paint event: the window's
        # update() does not repaint it, so without this a switch while paused
        # leaves the old deck on the felt until the next seek (#1186).
        canvas = getattr(self, "canvas", None)
        if canvas is not None:
            canvas.update()
        self.update()

    def open_cards_table(self, _checked: bool = False) -> None:
        """Open Configure → Cards and table on this window's section (#1820).

        Playback pauses while the preferences are open, so the frame on screen
        is the one the felt preview shows, and resumes afterwards. Whatever is
        applied comes back through :meth:`appearance_changed`, like for every
        other open view.
        """
        # Import lazily because the dialog imports Deck and the pickers.
        from fpdb_3_legacy.cards_table_dialog import open_cards_table  # noqa: PLC0415

        resume = bool(getattr(self, "playing", False))
        if resume:
            self.play_clicked(False)
        try:
            open_cards_table(self.conf, self, section=deck_preferences.REPLAYER, paint_preview=self._skin_preview)
        finally:
            if resume and not self.playing:
                self.play_clicked(False)

    def appearance_changed(self, change: Any) -> None:
        """Redraw once with the cards and felt just saved; the hand and the frame stay (#1820)."""
        appearance_settings.follow_change(getattr(self, "conf", None), change)
        if change.cards_changed(deck_preferences.REPLAYER):
            choice = deck_preferences.resolve_deck_choice(self.conf, deck_preferences.REPLAYER)
            self._apply_deck_choice(choice.face, choice.back)
        if change.skin_changed:
            self._replay_skin_loaded = False
            canvas = getattr(self, "canvas", None)
            if canvas is not None:
                canvas.update()
                # A skin's felt has seats of its own: the HUD's windows follow them.
                self.canvas_resized()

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
        # The theme's muted ink is not held to read on ``panel``, where the hand panel and
        # its timeline draw it: 4.42:1 on qt_material's light themes (#1151).
        muted = color_contrast.readable_on(colors.get("muted_text", "#9aa5ad"), (panel, background))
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
        from fpdb_3_legacy.replay_render import format_hand_info

        return format_hand_info(hand, self._active_big_blind())

    @staticmethod
    def _special_pot_suffix(hand, blind: Decimal | None = None) -> str:
        """Header markers for bomb pots and splash pots (amounts stored in cents)."""
        from fpdb_3_legacy.replay_render import special_pot_suffix

        return special_pot_suffix(hand, blind)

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
        from fpdb_3_legacy.replay_render import build_replay_model

        return build_replay_model(
            hand,
            info=self._format_hand_info(hand),
            hero_name=getattr(self, "Heroes", None) or getattr(hand, "hero", None),
            run_it_streets=self._RUN_IT_STREETS,
        )

    def _frame_from_state(self, state) -> ReplayFrame:
        from fpdb_3_legacy.replay_render import frame_from_state

        return frame_from_state(self.replay_model.hand, state)

    def _compute_run_winners(self, players, board_runs, base, category) -> list:
        """For each run board, find the winner among shown players and record the
        board/hole highlight colours. Mutates each winner's hole_run_colors so
        a hole card used in N runs gets N nested outlines."""
        from fpdb_3_legacy.replay_render import compute_run_winners

        return compute_run_winners(players, board_runs, base, category)

    def _normalized_cards(self, cards: list[str]) -> list[str]:
        from fpdb_3_legacy.replay_render import normalized_cards

        return normalized_cards(cards)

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
        index = self._frame_on_screen() if self.states else 0
        current_state = self.states[index] if self.states else None
        current_street = self._button_street_name(getattr(current_state, "street", None))
        for street, button in getattr(self, "streetButtons", {}).items():
            active = self._button_street_name(street) == current_street
            button.setProperty("streetActive", active)
            button.style().unpolish(button)
            button.style().polish(button)
        self.prevButton.setEnabled(index > 0)
        self.nextButton.setEnabled(index < self.stateSlider.maximum())
        self._refresh_inspector()

    def _setup_compact_options(self) -> None:
        """Keep the essential controls in the rows and the rest in one Options menu (#1820).

        Playback, the streets, hidden cards, big blinds and the HUD switch stay
        on screen at every width. The decision options, the solver, the PLO4
        scenario, the payouts and the HUD profile are always in the menu: with
        them in the row, it scrolled sideways even on a wide screen. Below
        :data:`REPLAYER_COMPACT_WIDTH` auto-play, the speeds, History, Share and
        Cards and table join them.
        """
        self.moreOptionsButton = QToolButton(self)
        self.moreOptionsButton.setObjectName("replayerMoreOptions")
        self.moreOptionsButton.setText(_("More options…"))
        self.moreOptionsButton.setToolTip(_("Secondary replay controls and table options"))
        self.moreOptionsButton.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.moreOptionsMenu = QMenu(self.moreOptionsButton)
        self.moreOptionsButton.setMenu(self.moreOptionsMenu)
        self.moreOptionsMenu.aboutToShow.connect(self._sync_option_actions)

        self._secondary_option_widgets = [
            self.all_decisions,
            self.detailed_analysis,
            self.reviewButton,
            self.researchButton,
            self.scenarioButton,
            self.payoutsButton,
        ]
        self._compact_option_widgets = [
            self.autoPlayBox,
            self.history_button,
            self.shareButton,
            self.cardsTableButton,
            *self.speedButtons.values(),
        ]
        self._option_actions: dict[QWidget, QAction] = {}
        self._compact_actions: list[QAction] = []
        self._compact_speed_actions: dict[float, QAction] = {}
        for widget in self._secondary_option_widgets:
            self._option_actions[widget] = self._add_option_action(widget)
            widget.hide()  # never in the row: the menu is where they are
        self._compact_separator = self.moreOptionsMenu.addSeparator()
        for widget in self._compact_option_widgets:
            action = self._add_option_action(widget)
            self._option_actions[widget] = action
            self._compact_actions.append(action)
        # Built each time it opens: loading a hand changes the selector with its
        # signals blocked, and the list itself is repopulated, so a menu filled
        # once would name a profile the HUD no longer uses.
        self._hud_profile_menu = self.moreOptionsMenu.addMenu(_("HUD profile"))
        self._hud_profile_menu.aboutToShow.connect(self._fill_hud_profile_menu)
        # The selector stays the source of the profile list and of the choice,
        # parented to the window so it is never shown as a window of its own.
        self.hud_profile_combo.setParent(self)
        self.hud_profile_combo.hide()
        self.buttonBox2.addWidget(self.moreOptionsButton)
        self._compact_layout = None
        self._sync_compact_layout()

    def _add_option_action(self, widget: QWidget) -> QAction:
        """A menu action doing what ``widget`` does, and showing its state."""
        speeds_by_button = {button: speed for speed, button in self.speedButtons.items()}
        label = widget.text() if hasattr(widget, "text") else widget.toolTip()
        action = self.moreOptionsMenu.addAction(label)
        if isinstance(widget, QCheckBox):
            action.setCheckable(True)
            action.setChecked(widget.isChecked())
            widget.toggled.connect(action.setChecked)
            action.toggled.connect(widget.setChecked)
        elif widget in speeds_by_button:
            speed = speeds_by_button[widget]
            action.setCheckable(True)
            action.setChecked(speed == self.speed_multiplier)
            self._compact_speed_actions[speed] = action
            action.triggered.connect(widget.click)
            widget.clicked.connect(
                lambda _checked=False, item=widget, menu_action=action: menu_action.setChecked(
                    item is self.speedButtons[self.speed_multiplier]
                )
            )
        else:
            action.triggered.connect(widget.click)
        return action

    def _sync_option_actions(self) -> None:
        """Offer each action only when its control could be used: same enabled state."""
        for widget, action in self._option_actions.items():
            action.setEnabled(widget.isEnabled())
        # Auto-play moves from one hand to the next: offered only with a list to move through.
        self._option_actions[self.autoPlayBox].setVisible(bool(self._compact_layout) and len(self.handlist) > 1)

    def _fill_hud_profile_menu(self) -> None:
        """List the selector's profiles in the overflow menu and check the one it shows."""
        menu = self._hud_profile_menu
        menu.clear()
        combo = self.hud_profile_combo
        selected = combo.currentText()
        for profile in (combo.itemText(index) for index in range(combo.count())):
            action = menu.addAction(profile)
            action.setCheckable(True)
            action.setChecked(profile == selected)
            action.setEnabled(combo.isEnabled())
            action.triggered.connect(lambda _checked=False, name=profile: combo.setCurrentText(name))

    def _sync_compact_layout(self) -> None:
        """Move secondary controls behind the overflow button when the replay is narrow."""
        if not hasattr(self, "moreOptionsButton"):
            return
        compact = self.width() < REPLAYER_COMPACT_CONTROLS_WIDTH
        if compact == self._compact_layout:
            return
        self._compact_layout = compact
        for widget in self._compact_option_widgets:
            widget.setVisible(not compact)
        # The HUD switch stays on screen at every width (#1820); on a half screen it
        # is called HUD, as on the table, and keeps its full name for screen readers.
        if compact:
            self._dynamic_hud_full_label = self.dynamic_hud_box.text()
            self.dynamic_hud_box.setAccessibleName(self._dynamic_hud_full_label)
            self.dynamic_hud_box.setText(_("HUD"))
        elif getattr(self, "_dynamic_hud_full_label", None):
            self.dynamic_hud_box.setText(self._dynamic_hud_full_label)
        if not compact and hasattr(self, "handlist"):
            self.autoPlayBox.setVisible(len(self.handlist) > 1)
        self._compact_separator.setVisible(compact)
        for action in self._compact_actions:
            action.setVisible(compact)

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
            pixmap = card_pixmap(self, card_index, card_width)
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

    def _replay_skin(self) -> ReplaySkinRenderer | None:
        """The SVG skin of the replayer, or None for the built-in painting (#1013).

        The folder is the one of ``FPDB_REPLAY_SKIN`` when it is set, else the saved choice (#1114). It is read
        once, and again when the choice changes: a seek must not go to the disk.
        """
        if not getattr(self, "_replay_skin_loaded", False):
            self._replay_skin_loaded = True
            self._replay_skin_renderer = load_skin_renderer(
                replay_skin_preferences.resolve_skin(getattr(self, "conf", None)).folder
            )
        return getattr(self, "_replay_skin_renderer", None)

    def _skin_preview(self, skin: ReplaySkinRenderer | None) -> QImage | None:
        """The frame on screen drawn with another skin, or None when no hand is open.

        It is the canvas's own painting, with the skin swapped for the time of one
        image: a preview drawn any other way could differ from what OK gives.
        """
        if not getattr(self, "states", None) or getattr(self, "replay_mode", "hand") != "hand":
            return None
        ratio = self.canvas.devicePixelRatioF()
        image = QImage(
            round(self._canvas_width() * ratio),
            round(self._canvas_height() * ratio),
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        if image.isNull():
            return None
        image.setDevicePixelRatio(ratio)
        image.fill(QColor(getattr(self, "_replayer_background_color", "#20262b")))
        current, chips = self._replay_skin(), getattr(self, "chips", None)
        self._replay_skin_renderer = skin
        try:
            self.paint_canvas(image)
        finally:
            self._replay_skin_renderer = current
            self.chips = chips  # the hit areas of the table on screen, not of the preview
        return image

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
        lowball_text = {}
        category = hand.gametype.get("category", "").lower()
        if category in ("razz", "27_razz"):
            from fpdb_3_legacy.lowball_value import stud_lowball_showdown

            frame = self._frame_from_state(states_shown[-1])
            shown_names = set(getattr(hand, "shown", ()) or ()) - set(getattr(hand, "mucked", ()) or ())
            labels = {"NoPair": _("No pair"), "OnePair": _("One pair"), "TwoPair": _("Two pair"),
                      "Trips": _("Three of a kind"), "Straight": _("Straight"), "Flush": _("Flush"),
                      "FlHouse": _("Full house"), "Quads": _("Four of a kind"), "StFlush": _("Straight flush")}
            for player in frame.players:
                if player.name not in shown_names or player.action == "folds":
                    continue
                evidence = stud_lowball_showdown(player.holecards, category)
                if evidence is not None:
                    value = evidence.result
                    rule_label = _("2-7 low") if evidence.rule == "27" else _("A-5 low")
                    lowball_text[player.name] = f"{rule_label} · {labels[value.category]} · {' '.join(value.cards)}"
                    combinations.setdefault(player.name, "")
        if category == "studhilo":
            frame = self._frame_from_state(states_shown[-1])
            evaluated_players = {player.name: player for player in frame.players}
            for player in frame.players:
                if player.hi_winner or player.lo_winner:
                    combinations.setdefault(player.name, "")
        for name, combo in combinations.items():
            text = _("%s (wins)") % combo if combo and name in collectees else combo
            shown = evaluated_players.get(name)
            if shown is not None and (shown.hi_winner or shown.lo_winner):
                result = seat_result(shown.hi_winner, shown.lo_winner)
                text = f"{combo} ({result})" if combo else result
            if name in lowball_text:
                calculated = _("Calculated low") + f" ({lowball_text[name]})"
                text = f"{text} · {calculated}" if text else calculated
            if text:
                entries.append((last, named_line(name, text), "result"))
        for name, amount in (getattr(hand, "cashOutAmounts", {}) or {}).items():
            entries.append((last, named_line(name, _("cashout %s") % self._amount(amount)), "result"))
        # The splash is added by the room, not won from the other players,
        # so it is its own line rather than part of what was collected --
        # the collected figure balances against the bets and would stop
        # balancing if this were folded into it.
        for name, amount in (getattr(hand, "splashWinnings", {}) or {}).items():
            if amount:
                entries.append((last, named_line(name, _("splash +%s") % self._amount(amount)), "result"))
        return entries

    def _current_action_summary(self, frame: ReplayFrame) -> str:
        acted = [player for player in frame.players if player.justacted and player.action]
        if not acted:
            index = self._frame_on_screen()
            if index > 0 and index < len(self.states) and not self.states[index].ended:
                return phase_heading(self.states[index])
            return _("Start of hand")
        player = acted[-1]
        if player.action == "collected" and player.chips:
            return f"{player.name} {collected_text(self._amount(player.chips))}"
        text = f"{player.name} {action_label(player.action)}"
        if player.chips and player.action not in {"folds", "checks"}:
            text = f"{text} {self._amount(player.chips)}"
        return with_all_in(text, player.allin and player.action != "collected")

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
                tuple((street, tuple(frame.board.get(street) or [])) for street in ("FLOPET", "FLOP", "TURN", "RIVER")),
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

    def resizeEvent(self, event) -> None:  # noqa: N802  # Qt API
        super().resizeEvent(event)
        self._sync_compact_layout()
        if not hasattr(self, "inspector"):
            return
        if self.width() < REPLAYER_COMPACT_WIDTH and not self.inspector.collapsed:
            self._inspector_auto_collapsed = True
            self.inspector.set_collapsed(True)
        elif self.width() >= REPLAYER_COMPACT_WIDTH and self._inspector_auto_collapsed:
            self._inspector_auto_collapsed = False
            self.inspector.set_collapsed(False)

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
        return _("%(street)s · action %(step)s/%(total)s") % {
            "street": street_label(self._button_street_name(getattr(state, "street", None))),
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
            self._close_weighted_range()
            return
        index = self._frame_on_screen()
        if getattr(self, "_range_dialog_key", None) != (self.current_hand_id(), index):
            self._close_weighted_range()
        frame = self._frame_from_state(self.states[index])
        context = self.replay_context(index)
        hero_call = (context is not None and context.actor == self.Heroes
                     and self._capped_decision(index) is not None)
        inspector.set_range_available(hero_call)
        inspector.set_panel(self._decision_panel(frame, index), self._step_label(), detailed=self._show_detailed())
        inspector.set_timeline(self._inspector_timeline(), index)
        inspector.set_chip_cursor(self.current_hand_id())

    def _weighted_range_request(self, index: int, frame: ReplayFrame) -> ReplayRangeRequest | None:
        hand = getattr(self, "shared_hand", None)
        gametype = getattr(hand, "gametype", None) or {}
        supported = {("holdem", "nl"), ("omahahi", "pl"), ("omahahilo", "pl"), ("5_omahahi", "pl"),
                     ("5_omaha8", "pl"), ("6_omahahi", "pl"), ("6_omaha8", "pl")}
        if gametype.get("type") != "ring" or (gametype.get("category"), gametype.get("limitType")) not in supported:
            return None
        hero = next((player for player in frame.players if player.name == self.Heroes), None)
        if hero is None:
            return None
        return replay_range_request(
            self.replay_context(index), self.Heroes, hero.holecards, self._capped_decision(index), gametype, big_blind(hand)
        )

    def weighted_range_clicked(self) -> None:
        """Open a frame-scoped, read-only range analysis."""
        if not self.states:
            return
        index = self._frame_on_screen()
        request = self._weighted_range_request(index, self._frame_from_state(self.states[index]))
        if request is None:
            QMessageBox.information(
                self, _("Weighted range equity"),
                _("Weighted range analysis requires a verified No Limit Hold’em or Pot Limit Omaha cash call "
                  "on one board with eligible live opponents."),
            )
            return
        if self.playing:
            self.play_clicked(False)
        if self._range_dialog is not None:
            self._range_dialog.raise_()
            self._range_dialog.activateWindow()
            return
        dialog = ReplayRangeDialog(request, self)
        self._range_dialog, self._range_dialog_key = dialog, (self.current_hand_id(), index)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.finished.connect(lambda _result: self._range_dialog_finished(dialog))
        dialog.show()

    def _range_dialog_finished(self, dialog: ReplayRangeDialog) -> None:
        if self._range_dialog is dialog:
            self._range_dialog, self._range_dialog_key = None, None

    def _close_weighted_range(self) -> None:
        dialog = getattr(self, "_range_dialog", None)
        if dialog is not None:
            dialog.reject()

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

    # ------------------------------------------------------------------ #
    # Bets in front of their owner, pots in the middle (#949)            #
    # ------------------------------------------------------------------ #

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
        self._clear_replay_animations(index)
        self.frame_index = index
        # The inspector and the HUD's panels explain the frame on screen, not the
        # one the slider still holds.
        self._sync_replayer_controls()
        self._refresh_history()
        self._hud_step()
        self.canvas.update()
        self.update()

    def paint_canvas(self, widget: QPaintDevice) -> None:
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
        layout = self._canvas_layout(frame)
        is_final_frame = self._is_final_frame(index)
        money = table_money(state)

        # The whole hand scene is drawn by the shared scene painter (#1112); it reads
        # only the prepared options, never the slider, geometry, db, equity or a timer.
        from fpdb_3_legacy.replay_scene import ReplayScenePainter

        scene = ReplayScenePainter(self._scene_options(layout, index, frame, is_final_frame))
        scene.paint(painter, layout, frame, money)
        self.chips = scene.chips  # keep the widget's public chip state for tooltips and tests

    def _scene_options(self, layout: ReplayLayout, index: int, frame: ReplayFrame, is_final_frame: bool):
        """Prepare everything the scene painter draws, read here -- outside the painter (#1112).

        The window geometry, skin, colours, card and dealer images, the hand's game
        type, the big-blind toggle, the fold/discard animation clocks, the HUD's
        occupied rectangles and the header text are all gathered from the widget's own
        state (including the database-backed tournament header) and handed to the
        painter as plain values, so the painter never queries any of them.
        """
        from fpdb_3_legacy.replay_scene import SceneOptions

        hand = getattr(self.replay_model, "hand", None)
        gametype = getattr(hand, "gametype", None) or {}
        inner = layout.table_rect.adjusted(FELT_INSET_X, FELT_INSET_Y, -FELT_INSET_X, -FELT_INSET_Y)
        hud_layer = getattr(self, "hud_layer", None)
        return SceneOptions(
            card_images=getattr(self, "cardImages", None),
            card_width=getattr(self, "cardwidth", CARD_WIDTH),
            card_height=getattr(self, "cardheight", CARD_HEIGHT),
            render_card_width=layout.card_width,
            render_card_height=layout.card_height,
            render_card_spacing=layout.card_spacing,
            dealer_image=getattr(self, "dealer", None),
            skin=self._replay_skin(),
            background_color=getattr(self, "_replayer_background_color", "#20262b"),
            text_color=getattr(self, "_replayer_text_color", "#eef3f7"),
            canvas_width=self._canvas_width(),
            canvas_height=self._canvas_height(),
            canvas_rect=self._canvas_rect(),
            reserved_bottom=self._reserved_bottom(),
            felt_rect=inner,
            frame_index=index,
            frame_count=len(self.states or ()),
            is_final_frame=is_final_frame,
            header_lines=self._header_lines(index),
            gametype=gametype,
            button_seat=getattr(hand, "buttonpos", 0),
            felt_game_label=self._felt_game_label(),
            heroes=self.Heroes,
            show_cards_checked=bool(getattr(self, "showCards", None) and self.showCards.isChecked()),
            currency_code=getattr(self, "currency_code", ""),
            big_blind=self._active_big_blind(),
            fold_progress={p.name: self._fold_progress(p.name) for p in frame.players},
            discard_progress={p.name: self._discard_progress(p.name) for p in frame.players},
            hud_obstacles=list(hud_layer.occupied()) if hud_layer is not None else [],
            is_tournament=self._is_tournament(),
        )

    def _header_lines(self, index: int) -> list:
        """The header's draw commands, prepared outside the painter (#1112).

        The text needs the slider position, the hand list and the database-backed
        tournament header, so it is computed here and handed over as plain draw
        commands rather than read by the painter.
        """
        width = self._canvas_width() - 56
        text_color = getattr(self, "_replayer_text_color", "#eef3f7")
        title_font = QFont("Helvetica", 14, QFont.Weight.Bold)
        while title_font.pointSize() > 9 and QFontMetrics(title_font).horizontalAdvance(self.info) > width:
            title_font.setPointSize(title_font.pointSize() - 1)
        title = QFontMetrics(title_font).elidedText(self.info, Qt.TextElideMode.ElideRight, width)
        lines = [(title, QRectF(28, 18, width, 28), title_font, text_color)]
        state = self.states[index] if self.states else None
        details = [self.info]
        if state is not None:
            details.extend(f"{player.name}: {self._amount(player.stack)}" for player in state.players.values())
        full_details = "\n".join(details)
        self.canvas.setToolTip(full_details)
        self.canvas.setAccessibleDescription(full_details)
        step = step_heading(self._button_street_name(getattr(state, "street", None)), index, len(self.states))
        sub_font = QFont("Helvetica", 10, QFont.Weight.DemiBold)
        lines.append(
            (
                f"{self._header_prefix()}{step}",
                QRectF(28, 48, width, 24),
                sub_font,
                "#9aa5ad",
            )
        )
        header = getattr(self, "tourney_header", None)
        if header is not None and header.figures:
            # Drawn with the previous line's font and pen, as the original painter did.
            lines.append((header.figures, QRectF(28, 70, width, 20), sub_font, "#9aa5ad"))
        return lines

    def _canvas_layout(self, frame: ReplayFrame) -> ReplayLayout:
        """Where the table and the seats of a frame go on the canvas, its players in drawing order.

        When a skin supplies the felt, its declared contour shape is passed through so
        the seat ring follows the artwork that is actually visible (#1110); without one
        the built-in geometry is retained.
        """
        skin = self._replay_skin()
        width = self._canvas_width()
        height = self._canvas_height()
        player_names = tuple(player.name for player in frame.players)
        category = self.replay_model.hand.gametype.get("category", "")
        reserved_bottom = self._reserved_bottom()
        felt_shape = skin.felt_shape if skin is not None else "ellipse"
        skin_felt = bool(skin is not None and skin.draws_table_felt)
        cache_key = (width, height, player_names, self.Heroes, category, reserved_bottom, felt_shape, skin_felt)
        if getattr(self, "_canvas_layout_cache_key", None) == cache_key:
            return self._canvas_layout_cache

        layout = build_replay_layout(
            width,
            height,
            list(player_names),
            self.Heroes,
            category,
            timeline=False,
            reserved_bottom=reserved_bottom,
            felt_shape=felt_shape,
            skin_felt=skin_felt,
        )
        self._canvas_layout_cache_key = cache_key
        self._canvas_layout_cache: ReplayLayout = layout
        return layout

    def play_hand(self, handidx, *, preview_position=None) -> None:  # noqa: F811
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
        # hand fails to load (#984); neither may its HUD (#986).
        self.replay_contexts = None
        self._hud_forget()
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
        self.scenarioButton.setEnabled(False)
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
        self._clear_replay_animations(0)
        self.shareButton.setEnabled(self.shared_hand is not None)
        self.reviewButton.setEnabled(self.shared_hand is not None)
        self.scenarioButton.setEnabled(
            not is_ofc and self.shared_hand is not None and self.shared_hand_id is not None
            and self.shared_hand.gametype.get("category") == "omahahi"
            and self.shared_hand.gametype.get("type") == "ring"
            and self.shared_hand.gametype.get("limitType") == "pl"
        )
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
                label = street_label(street)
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
            self._hud_load()
        # Both views use the same replay builder. Only transfer the position
        # when their timelines agree, so a different reconstruction cannot
        # silently show a different action or board.
        if preview_position is not None:
            index, steps = preview_position
            if 0 <= index < len(self.states) and steps == self.replay_model.steps:
                self.history_seek(index)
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
            # #1118: the displayed step and its replay model are passed so the dialog exports the
            # decision this frame waits for, not some guessed spot.
            HandShareDialog(
                self.shared_hand,
                self,
                hero=self.shared_hero,
                model=getattr(self, "replay_model", None),
                frame_index=self._frame_on_screen() if getattr(self, "states", None) else None,
            ).exec()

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
        self.playPauseButton.setText(_("Play"))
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
        for speed, action in getattr(self, "_compact_speed_actions", {}).items():
            action.setChecked(speed == multiplier)
        self._restart_play_timer()

    def prev_hand_clicked(self, _checked: bool = False) -> None:
        self.play_hand(self.handidx - 1)

    def next_hand_clicked(self, _checked: bool = False) -> None:
        self.play_hand(self.handidx + 1)

    def _sync_hand_controls(self) -> None:
        """The hand list controls, shown only when there is more than one hand to move through."""
        several = len(self.handlist) > 1
        for widget in (self.prevHandButton, self.nextHandButton):
            widget.setVisible(several)
        self.autoPlayBox.setVisible(several and not self._compact_layout)
        self.prevHandButton.setEnabled(self.handidx > 0)
        self.nextHandButton.setEnabled(self.handidx < len(self.handlist) - 1)

    def closeEvent(self, event) -> None:  # noqa: N802
        # A closed replayer must not keep loading hands in the background, nor a
        # HUD read in flight on a connection of its own (#986).
        if self.playing:
            self.play_clicked(False)
        if not self.review_pane.settle():
            event.ignore()
            return
        self._close_weighted_range()
        self._hud_release()
        # Its Research windows are its own: closed first, so their workers stop
        # before Qt deletes them with this window.
        for window in list(self._research_windows):
            window.close()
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
    # The HUD on the replayed table (#986)                                #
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

    def _hud_game(self) -> tuple[str, str]:
        """The game of the hand on screen, as the HUD configuration names it."""
        gametype = getattr(self.shared_hand, "gametype", None) or {}
        return str(gametype.get("category", "")), str(gametype.get("type", "ring"))

    def _hud_default_profile(self) -> str:
        """The profile to open a hand with: the user's last choice for this game, or the HUD's own.

        The HUD's own is asked for as a table would, with the size of the table
        and its stakes, so the profile rules of Preferences apply here too.
        """
        game = self._hud_game()
        if game in self._hud_profile_choices:
            return self._hud_profile_choices[game]
        try:
            info = self.db.get_table_info(self.shared_hand_id)
            context = HudContext(
                site=str(info.site_name),
                game=game[0],
                game_type=game[1],
                limit_type=str(info.limit_type),
                max_seats=int(info.max_seats or 0),
                players=int(info.num_seats or 0),
                speed="fast" if info.fast else "normal",
            )
            params = self.conf.get_supported_games_parameters(*game, context) or {}
        except Exception:  # noqa: BLE001 - the selector then keeps the profile it shows
            log.warning("Could not read this game's HUD profile", exc_info=True)
            return ""
        return str(getattr(params.get("game_stat_set"), "name", "") or "")

    def _hud_ask(self) -> ReplayHudQuestion | None:
        """What to read for the hand on screen, or ``None`` when it has no start time.

        A hand with no start time has no "before": anchoring it on now would
        count the hands played after it (#985).
        """
        start = parse_time(getattr(self.shared_hand, "startTime", None))
        if start is None or self.shared_hand_id is None:
            return None
        players = self.db.get_seat_players(self.shared_hand_id)
        hero = next((row["player_id"] for row in players.values() if row["screen_name"] == self.Heroes), -1)
        return ReplayHudQuestion(
            hand_id=self.shared_hand_id,
            cutoff=as_utc(start),
            hero_id=int(hero),
            num_seats=len(players),
            hud_params=self.conf.get_hud_ui_parameters(),
        )

    def dynamic_hud_toggled(self, checked: bool) -> None:
        """Switching the HUD on reads this hand; switching it off releases everything it held."""
        self.hud_profile_combo.setEnabled(checked and self.hud_profile_combo.count() > 0)
        if checked:
            self._hud_load()
        else:
            self._hud_release()

    def hud_profile_changed(self, name: str) -> None:
        """Show another profile, and keep it for the next hands of this game."""
        if not self.dynamic_hud_box.isChecked() or self.shared_hand is None:
            return
        self._hud_profile_choices[self._hud_game()] = name
        self._hud_sync()

    def _hud_guard_reason(self) -> str:
        """Why the HUD stays shut, or ``""`` when nothing is in play.

        The replayer is a post-session screen (``docs/fair-play.md``); statistics
        shown beside a session still running would sit next to play. What "a
        session in progress" is has already been decided (#395), so the Session
        Guard's own rule is asked here rather than a second one written -- and a
        check that cannot run keeps the HUD shut.
        """
        ids: list[int] = []
        getter = getattr(self.db, "get_hero_player_ids", None)
        sites = getattr(self.conf, "get_supported_sites", None)
        if not (callable(getter) and callable(sites)):
            # No way to name the seats that are the user's own: the guard has
            # nothing to look a session up by, and a HUD that cannot be checked
            # stays shut.
            return _("this database cannot say which seats are yours, so the HUD stays shut")
        try:
            for site in sites():
                ids.extend(int(player_id) for player_id in getter(site) or [])
        except Exception:  # noqa: BLE001 - a guard that cannot run keeps the HUD shut
            log.warning("Could not read the hero ids for the replay HUD guard", exc_info=True)
            return _("the seats that are yours could not be read, so the HUD stays shut")
        return live_session_reason(self.db, ids)

    def _hud_load(self) -> None:
        """Put the HUD on the hand now on screen, if it is switched on.

        A HUD that is off costs a hand no read at all. Whether a session is in
        progress is asked here, once per hand and not once per step: it is a
        database read too.
        """
        if not self.dynamic_hud_box.isChecked() or self.shared_hand is None:
            return
        self.hud_refusal = self._hud_guard_reason()
        self.hud_question = None if self.hud_refusal else self._hud_ask()
        default = self._hud_default_profile()
        if self.hud_profile_combo.findText(default) >= 0:
            self.hud_profile_combo.blockSignals(True)
            self.hud_profile_combo.setCurrentText(default)
            self.hud_profile_combo.blockSignals(False)
        self._hud_sync()

    def _hud_forget(self) -> None:
        """Take the HUD of the hand being left off the table, and drop what it was still reading."""
        self.hud_question = None
        self.hud_refusal = ""
        if self.hud_service is not None:
            self.hud_service.leave()
        if self.hud_layer is not None:
            self.hud_layer.clear()
        self._hud_status("")

    def _hud_release(self) -> None:
        """Stop reading and give everything back: the HUD is switched off, or the window closed."""
        self._hud_forget()
        service, self.hud_service = self.hud_service, None
        if service is not None:
            service.stop()

    def _hud_status(self, text: str) -> None:
        """Show, or clear, the line about the HUD under the table."""
        self.hud_status_label.setText(text)
        self.hud_status_label.setVisible(bool(text))

    def _hud_sync(self) -> None:
        """Ask for the HUD of this hand and profile, and show what there is of it.

        Called when the hand or the profile changes. A step changes neither
        (:meth:`_hud_step`), and ``paintEvent`` never comes here.
        """
        if self.hud_layer is not None:
            self.hud_layer.clear()
        profile = self.hud_profile_name()
        if self.hud_refusal:
            self._hud_status(_("HUD closed: {reason}").format(reason=self.hud_refusal))
            return
        if not profile:
            self._hud_status(_("This configuration has no HUD profile to read"))
            return
        question = self.hud_question
        if question is None:
            self._hud_status(_("No HUD: this hand has no start time, so the hands played before it are unknown"))
            return
        service = self.hud_service
        if service is None:
            service = self.hud_service = ReplayHudService(self.conf, parent=self)
            service.changed.connect(self._hud_show)
        service.ask(question, profile=profile, site=str(getattr(self.shared_hand, "sitename", "")))
        self._hud_show()

    def _hud_show(self) -> None:
        """Put the answer on the table, or say that it is being read, or why there is none."""
        service, question = self.hud_service, self.hud_question
        if service is None or question is None:
            return
        answer = service.answer
        if answer is None:
            self._hud_status(
                _("The HUD's statistics could not be read: {reason}").format(reason=service.error)
                if service.state == HUD_ERROR
                else _("Reading the hands played before this one...")
            )
            return
        self._hud_status(
            _("HUD statistics as they were before this hand, {cutoff}").format(
                cutoff=format_utc_datetime(question.cutoff)
            )
        )
        if self.hud_layer is None:
            self.hud_layer = ReplayHudLayer(self.canvas, self.conf)
        layout = self._hud_table_layout()
        self.hud_layer.show(
            answer,
            hand=self.shared_hand,
            hero=self.Heroes,
            profile=answer.profile,
            hud_params=question.hud_params,
            context=self.replay_context(),
            table_layout=layout,
            scale=layout.card_width / CARD_WIDTH,
            reserved_top=HEADER_HEIGHT,
        )

    def _hud_table_layout(self) -> ReplayLayout:
        """The table as the canvas draws it now, with the cards as wide as they are dealt.

        The layout keeps room for the usual number of cards; a five or six card
        hand is drawn wider than that, over what would be put beside it.
        """
        frame = self._frame_from_state(self.states[self._frame_on_screen()])
        frame.players = order_players_clockwise(frame.players, self.Heroes)
        layout = self._canvas_layout(frame)
        dealt = max((len(player.holecards) for player in frame.players), default=0)
        width = layout.card_width + layout.card_spacing * max(0, dealt - 1)
        seats = {}
        for name, seat in layout.seats.items():
            extra = max(0.0, width - seat.cards_rect.width()) / 2
            seats[name] = replace(seat, cards_rect=seat.cards_rect.adjusted(-extra, 0, extra, 0))
        return replace(layout, seats=seats)

    def _hud_step(self) -> None:
        """Another frame of the same hand: the profile's dynamic panels follow it."""
        if self.hud_layer is not None:
            self.hud_layer.step(self.replay_context())

    def canvas_resized(self) -> None:
        """The seats moved with the canvas: the HUD's windows go with them."""
        if self.hud_layer is not None and self.hud_layer.hud is not None:
            layout = self._hud_table_layout()
            self.hud_layer.arrange(layout, layout.card_width / CARD_WIDTH)

    def slider_changed(self, value) -> None:  # noqa: F811
        # The playback path is one way into the selection: the slider drives the
        # frame the canvas paints, before anything reads it (#1109).
        self.frame_index = value
        if getattr(self, "states", None):
            self._sync_replayer_controls()
            self._maybe_start_fold_animation(value)
            self._refresh_history()
            self._hud_step()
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
        index = self._frame_on_screen()
        if rebuild or blind != dialog.blind:
            dialog.set_entries(self._history_entries(), index, blind)
        else:
            dialog.sync(index)

    def seek_draw_decision(self, reference: DrawDecisionReference) -> bool:
        """Seek only after the loaded hand and its persisted source agree."""
        index = verified_draw_frame(reference, self.shared_hand, self.replay_contexts)
        if index is None:
            return False
        self._pause_playback()
        self._seek_slider(index)
        context = self.replay_context()
        return (
            self._frame_on_screen() == index and self.stateSlider.value() == index
            and not self.playing and context is not None and context.frame_index == index
        )

    def seek_before_action(self, action_no: int, actor: str) -> bool:
        """Show the verified frame immediately before one stored action."""
        from .replay_context import PHASE_PRE_ACTION, STEP_ACTION

        contexts = getattr(self, "replay_contexts", None)
        if (
            isinstance(action_no, bool) or not isinstance(action_no, int) or action_no <= 0
            or not isinstance(actor, str) or not actor or contexts is None or not contexts.consistent
        ):
            return False
        for index, step in enumerate(contexts.steps):
            if step.kind != STEP_ACTION or step.actions_applied != action_no or index == 0:
                continue
            context = contexts.at(index - 1)
            next_action = context.next_action if context is not None else None
            if (context is None or context.phase != PHASE_PRE_ACTION or next_action is None
                    or next_action.action_no != action_no or next_action.actor != actor):
                return False
            self._pause_playback()
            self._seek_slider(index - 1)
            return True
        return False

    # ------------------------------------------------------------------ #
    # The decision on screen, in Research (#987)                          #
    # ------------------------------------------------------------------ #

    def research_handoff(self) -> ResearchHandoff:
        """The frame on screen as a Research question, or :class:`HandoffRefused`.

        Post-session only, like the HUD: the Session Guard is asked first, and a
        hand with no start time has no "before" to bound the question with.
        """
        reason = self._hud_guard_reason()
        if reason:
            raise HandoffRefused(reason)
        question = self._hud_ask() if self.shared_hand is not None else None
        if question is None:
            raise HandoffRefused(_("this hand has no start time, so the hands played before it are unknown"))
        context = self.replay_context()
        actor = context.actor if context is not None else None
        seated = self.db.get_seat_players(self.shared_hand_id) or {}
        player_id = next((row["player_id"] for row in seated.values() if row["screen_name"] == actor), None)
        return handoff_for_frame(
            hand=self.shared_hand,
            question=question,
            context=context,
            window=self._window_token,
            hero=self.Heroes,
            player_id=player_id,
            day_start=float(getattr(self.db, "day_start", 0.0) or 0.0),
        )

    def research_clicked(self, _checked: bool = False) -> QWidget | None:
        """Open a Research window of this replayer's own on the decision on screen."""
        try:
            handoff = self.research_handoff()
        except HandoffRefused as exc:
            self._hud_status(_("Research is not available here: {reason}").format(reason=exc))
            return None
        self._pause_playback()
        from fpdb_3_legacy.GuiResearchBrowser import GuiResearchBrowser

        browser = GuiResearchBrowser(self.conf, self.sql, self.main_window, db=self.db, parent=self)
        browser.setWindowFlag(Qt.WindowType.Window, True)
        browser.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        browser.setWindowTitle(
            _("Research · {player} before hand {hand}").format(player=handoff.player, hand=handoff.origin.site_hand_no)
        )
        browser.replay_return_requested.connect(self.return_to_decision)
        self._research_windows.append(browser)
        browser.destroyed.connect(partial(self._forget_research_window, browser))
        browser.bind_to_replay(handoff)
        browser.resize(1280, 800)
        browser.show()
        return browser

    def _forget_research_window(self, browser: QWidget, *_args: Any) -> None:
        if browser in self._research_windows:
            self._research_windows.remove(browser)

    def return_to_decision(self, origin: ReplayOrigin) -> bool:
        """Show again the frame a Research window was opened from.

        Only this replayer's own origins are answered. A replayer that has moved
        to another hand of its list loads the hand again first; the frame is then
        found by the action it waits for, never by its index alone.
        """
        if not isinstance(origin, ReplayOrigin) or origin.window != self._window_token:
            return False
        if self.current_hand_id() != origin.hand_id:
            index = next(
                (i for i, entry in enumerate(self.handlist) if str(entry) == str(origin.hand_id)),
                None,
            )
            if index is None:
                self._hud_status(_("The replayed hand is no longer in this replayer's list"))
                return False
            self.play_hand(index)
        found = self.current_hand_id() == origin.hand_id and self.seek_before_action(origin.action_no, origin.actor)
        if not found:
            self._hud_status(_("The decision could not be found again in this hand"))
        self.show()
        self.raise_()
        self.activateWindow()
        return found

    def history_seek(self, index: int) -> None:
        """Show the state an entry of the history points at."""
        if self.playing:
            self.play_clicked(False)
        self._seek_slider(max(0, min(self.stateSlider.maximum(), index)))

    def _seek_slider(self, index: int, *, animate: bool = False) -> None:
        """Move the slider and the displayed frame, including after an indexed selection."""
        self.stateSlider.setValue(index)
        if self._frame_on_screen() != index:
            self.slider_changed(index)
        if not animate:
            self._clear_replay_animations(index)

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

    def _clear_replay_animations(self, frame_index: int) -> None:
        """Discard animation state belonging to a different frame or hand."""
        self._fold_anim.clear()
        self._discard_anim.clear()
        self._fold_timer.stop()
        self._fold_anim_value = frame_index

    def _maybe_start_fold_animation(self, value) -> None:
        """Trigger fold (muck) and draw (discard) animations for this frame."""
        if getattr(self, "replay_mode", "hand") == "ofc":
            return
        if value == self._fold_anim_value:
            return
        forward_step = self._fold_anim_value is not None and value == self._fold_anim_value + 1
        self._clear_replay_animations(value)
        # A jump or reverse step already represents the requested frame. Do not
        # replay the transition or leave an earlier animation on the table.
        if not forward_step:
            return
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
            self.playPauseButton.setText(_("Pause"))
            self._restart_play_timer()
        else:
            self.playPauseButton.setText(_("Play"))
            self.playTimer.stop()

    def keyPressEvent(self, event) -> None:  # noqa: F811
        if event.key() == Qt.Key.Key_A and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            self.history_clicked()
            return
        if event.key() == Qt.Key.Key_C and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            self.open_cards_table()
            return
        action = self._key_actions().get(event.key())
        if action is not None:
            action()
        else:
            QWidget.keyPressEvent(self, event)

    def start_clicked(self, checkState) -> None:
        self._seek_slider(0)

    def end_clicked(self, checkState) -> None:
        self._seek_slider(self.stateSlider.maximum())

    def prev_clicked(self, checkState) -> None:
        self._seek_slider(max(0, self._frame_on_screen() - 1))

    def next_clicked(self, checkState) -> None:
        self._seek_slider(min(self.stateSlider.maximum(), self._frame_on_screen() + 1), animate=True)

    def street_clicked(self, checkState, street) -> None:
        if getattr(self, "replay_mode", "hand") == "ofc" and str(street).startswith("ROUND"):
            try:
                self.stateSlider.setValue(max(0, min(self.stateSlider.maximum(), int(str(street)[5:]) - 1)))
            except ValueError:
                pass
            return
        for i, state in enumerate(self.states):
            if self._button_street_name(state.street) == self._button_street_name(street):
                self._seek_slider(i)
                break


def _room_money(hand) -> Decimal:
    """The room-funded pot seed in displayed units (``Hand.pot.stp``), 0 without one."""
    return max(Decimal(0), Decimal(pot_seed_cents(hand)) / 100)


def _table_cap(hand) -> Decimal:
    """The per-hand cap of a cap table in displayed units, 0 on any other table."""
    return max(Decimal(0), Decimal(cap_limit_cents(hand)) / 100)


class TableState:
    def __init__(self, hand, *, hero_name=None) -> None:
        # Showdown cards can occupy the last action street after a DB reload.
        # That street cannot establish when a count-only draw was observed.
        self.last_action_street = next(
            (street for street in reversed(hand.actionStreets) if hand.actions.get(street)), None
        )
        self.draw_showdown_streets = getattr(hand, "drawShowdownStreet", {})
        self.hole_streets = hand.holeStreets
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

            self.players[items[1]] = Player(hand, items[1], items[2], int(items[0]), hero_name=hero_name)
            log.debug(f"Items player: {self.players[items[1]]}")

    def startPhase(self, phase) -> None:
        self.street = phase
        self.newpot = self.newpot
        self.returned_now = {}
        if phase == "DEAL" and self.gamebase == "draw" and self.board.get("FLOPET"):
            self.renderBoard.add("FLOPET")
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
        elif action[1] in ("raises", "bets", "completes"):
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
                # Some rooms record the new holding without listing discarded
                # cards. Reveal the hero's recorded holding when the draw is
                # applied, while keeping opponents' showdown cards private.
                cards = player.streetcards.get(self.street, [])
                showdown_street = self.draw_showdown_streets.get(player.name)
                street_index = self.hole_streets.index(self.street) + 1 if self.street in self.hole_streets else 0
                known_at_draw = (
                    showdown_street != street_index if showdown_street is not None else self.street != self.last_action_street
                )
                if player.is_hero and known_at_draw and cards and "0x" not in cards:
                    player.holecards = cards
        elif action[1] == "stands pat":
            # A pat replaces nothing: no count or cards left from an earlier draw.
            player.discardCount = 0
            player.discardCards = []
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
                # has no per-street draw cards (e.g. the hand ended before a draw),
                # or stores none it knows: a hero who stood pat on the last draw
                # keeps the hand already shown instead of five unknown cards (#1617).
                final_cards = player.streetcards.get(self.street) or []
                if any(_is_real_card(card) for card in final_cards):
                    player.holecards = final_cards
            elif self.gamebase == "stud":
                player.holecards = player.showdown_holecards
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
    def __init__(self, hand, name, stack, seat, *, hero_name=None) -> None:
        self.stack = Decimal(stack)
        self.startStack = Decimal(stack)
        self.chips = Decimal(0)
        self.antes = Decimal(0)
        # Uncalled bets handed back so far (#949).
        self.returned = Decimal(0)
        self.seat = seat
        self.name = name
        self.is_hero = name == (hero_name or getattr(hand, "hero", None))
        self.action: str | None = None
        self.justacted = False
        self.allin = False
        self.folded = False
        self.discardCount = 0
        self.discardCards: list[str] = []
        # The exchange of the current Draw round, once shown (#1617).
        self.drawExchange = None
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
            # A showdown can populate the stored down cards of an opponent.
            # Keep those cards for the end frame, and expose only the up cards
            # while stepping through the hand.
            self.showdown_holecards = list(self.holecards)
            if hand.gametype["category"] == "sstudhilo":
                self.showdown_holecards = list(hand.superStudShows.get(name, self.showdown_holecards))
            private_slots = down_card_slots("stud", hand.gametype["category"])
            opening_count = 2 if hand.gametype["category"] == "5_studhi" else 3
            for i, street in enumerate(hand.actionStreets[1:]):
                self.streetcards[street] = self.holecards[: i + opening_count]
                if name != (hero_name or getattr(hand, "hero", None)):
                    self.streetcards[street] = [
                        "0x" if index in private_slots else card for index, card in enumerate(self.streetcards[street])
                    ]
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
