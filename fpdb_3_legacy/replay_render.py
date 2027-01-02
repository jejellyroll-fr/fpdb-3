"""Headless, deterministic offscreen frame rendering for the replayer (#1115).

Builds on the shared scene painter from #1112 (``fpdb_3_legacy.replay_scene``):
given a parsed hand, an explicitly selected frame index and a :class:`RenderOptions`
bundle, :func:`render_frame_image` prepares the frame, layout and scene options
*without any visible replayer* -- it never shows, grabs or advances a window or its
controls -- and paints the frame into a fresh caller-owned :class:`QImage`.

Determinism comes from preparing every input up front: the logical size, the device
pixel ratio, the colours, and crucially the fold/discard *animation phase* are taken
as explicit values rather than read from a live clock, so equal inputs under pinned
fonts and Qt settings render byte-identical images.

The pure preparation logic (building the replay model and the per-frame
:class:`ReplayFrame`) lives here as module-level functions so the desktop widget and
this offscreen path share one source of truth; ``GuiReplayer`` delegates to them.

Qt GUI resources (card pixmaps, the target image) are created on the calling thread,
which must be the GUI thread -- :class:`Deck` enforces this itself.
"""

from __future__ import annotations

import builtins
import copy
import gettext as gettext_module
import os
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QFont, QFontMetrics, QImage, QPainter

from fpdb_3_legacy import Card, Deck
from fpdb_3_legacy.action_events import WPN_SITENAME
from fpdb_3_legacy.GuiReplayer import (
    CARD_HEIGHT,
    CARD_WIDTH,
    FELT_INSET_X,
    FELT_INSET_Y,
    RUN_COLORS,
    GuiReplayer,
    ReplayFrame,
    ReplayModel,
    ReplayPlayer,
    TableState,
    _is_real_card,
    best_hand,
    best_hand_cards,
    build_replay_layout,
    format_replay_amount,
    hand_category_name,
    order_players_clockwise,
    replay_street_groups,
    stud_hilo_winners,
)
from fpdb_3_legacy.hand_share import game_name
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import get_format_locale, set_format_locale
from fpdb_3_legacy.lowball_value import evaluate_lowball
from fpdb_3_legacy.ranking_profiles import RULE_IDS, select_hand_profile
from fpdb_3_legacy.replay_context import DRAW_ACTIONS, STEP_ACTION, STEP_END, STEP_PHASE, ReplayStep
from fpdb_3_legacy.replay_draw_exchanges import (
    DRAW_ROUNDS,
    exchange_for_action,
    exchange_support,
    unrecorded_exchange,
)
from fpdb_3_legacy.replay_labels import step_heading
from fpdb_3_legacy.replay_scene import ReplayScenePainter, SceneOptions
from fpdb_3_legacy.replay_skin_renderer import ReplaySkinRenderer, load_skin_renderer
from fpdb_3_legacy.replayer_money import table_money

# Run-it-twice/three street names. Aliased to the widget's canonical set so the
# grouping in replay_street_groups and the is-run-it check here can never drift apart.
RUN_IT_STREETS = GuiReplayer._RUN_IT_STREETS


# ---------------------------------------------------------------------------
# Pure preparation, shared with the desktop widget (single source of truth).
# ---------------------------------------------------------------------------


def normalized_cards(cards: list[str]) -> list[str]:
    """Map the unknown-card sentinels to a single token."""
    return ["0" if card in {"0x", "0", None} else card for card in cards]


def special_pot_suffix(hand: Any, blind: Decimal | None = None) -> str:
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


_GAME_NAMES = {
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
    "ari": "Ari",
    "drawmadugi": "Dramadugi",
    "drawmaha_high": "Drawmaha",
    "drawmaha_captain": "Captain",
    "a5_1draw": "A-5 Single Draw",
    "27_razz": "2-7 Razz",
    "fivedraw": "5 Card Draw",
    "holdem": "Hold'em",
    "6_holdem": "6+ Hold'em",
    "omahahi": "Omaha",
    "razz": "Razz",
    "studhi": "7 Card Stud",
    "studhilo": "7 Card Stud Hi/Lo",
    "sstudhilo": "Super Stud Hi-Lo",
    "5_omahahi": "5 Card Omaha",
    "5_omaha8": "5 Card Omaha Hi/Lo",
    "cour_hi": "Courchevel",
    "cour_hilo": "Courchevel Hi/Lo",
    "2_holdem": "Double Hold'em",
    "irish": "Irish",
    "6_omahahi": "6 Card Omaha",
}

_LIMIT_NAMES = {
    "fl": "Fixed Limit",
    "nl": "No Limit",
    "pl": "Pot Limit",
    "cn": "Cap No Limit",
    "cp": "Cap Pot Limit",
}


def format_hand_info(hand: Any, blind: Decimal | None = None) -> str:
    """The one-line hand description shown in the replayer header."""
    category = _GAME_NAMES.get(hand.gametype.get("category"), str(hand.gametype.get("category", "unknown")))
    limit = _LIMIT_NAMES.get(hand.gametype.get("limitType"), str(hand.gametype.get("limitType", "unknown")))
    info = (
        f"{limit} {category} {hand.gametype['bb']}{hand.gametype['currency']} "
        f"hand n° {hand.handid} played on {hand.sitename}"
    )
    return info + special_pot_suffix(hand, blind)


def build_replay_model(
    hand: Any,
    *,
    info: str,
    hero_name: str | None = None,
    run_it_streets: frozenset[str] = RUN_IT_STREETS,
    open_streets: tuple[str, ...] = (),
) -> ReplayModel:
    """Build the ordered replay states and steps for *hand* (no widget needed).

    ``open_streets`` names phase markers to open even when the model would
    otherwise stop before them -- a street that is dealt but not yet bet on
    (stud up cards, a board street with no recorded action). The anonymous
    spot export (#1117) uses it for the cutoff street, so the rendered
    decision frame shows that street's opening exactly like the desktop
    frame the player selected. Empty by default: the desktop timeline is
    byte-for-byte unchanged.
    """
    states = []
    steps: list[ReplayStep] = []
    applied = 0
    seen_streets: list[str] = []
    state = TableState(hand, hero_name=hero_name)
    # Index of the last street worth showing: one that carries actions OR has
    # board cards dealt. Keep showing up to this street even if an intermediate
    # (or trailing) street has no betting -- e.g. an unbet DEAL before a draw, or
    # a turn/river that were dealt to showdown with no further action (checks not
    # recorded). Otherwise the replay stops at the flop and never reveals the
    # turn/river even though the showdown is evaluated on the full board.
    board = getattr(hand, "board", {}) or {}
    last_shown_idx = -1
    street_groups = replay_street_groups(hand)
    models_exchanges = exchange_support(hand) is None
    # Hand.select retains the SQL identities even when its reconstructed action
    # tuple cannot recover the source's all-in flag from the remaining stack.
    wpn_markers = (
        {
            row[0]: (row[2], row[3])
            for row in getattr(hand, "_persisted_action_identities", ())
            if row[5] == 6 and row[6] == 0 and row[9] is True
        }
        if getattr(hand, "sitename", None) == WPN_SITENAME
        else {}
    )
    for idx, group in enumerate(street_groups):
        if any(hand.actions.get(street) or board.get(street) for street in group) or any(
            street in open_streets for street in group
        ):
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
        is_run_it = any(item in run_it_streets for item in group)
        # .get() guards a DB-reconstructed hand that lists a street in
        # allStreets without an actions entry.
        street_actions = [(item, action) for item in group for action in hand.actions.get(item, [])]
        # An all-in does not establish that an unrecorded draw occurred. Pure
        # draw games have no board runout to reveal after the last source event.
        if (
            hand.gametype.get("base") == "draw"
            and not getattr(hand, "drawBoardStreets", None)
            and idx > last_shown_idx
            and not street_actions
        ):
            break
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
        # The exchange of a modelled Draw round (#1617): shown from its own step
        # through the betting that follows, and cleared when the next round opens.
        exchange_round = models_exchanges and street in DRAW_ROUNDS
        exchanged: set[str] = _open_exchange_round(state) if exchange_round else set()
        states.append(state)
        steps.append(ReplayStep(STEP_PHASE, idx, state.street, applied))
        for action_street, action in street_actions:
            previous = state
            state = copy.deepcopy(state)
            _apply_replay_action(state, hand, action, action_street, applied + 1, wpn_markers)
            states.append(state)
            applied += 1
            if exchange_round:
                exchange_round = _record_exchange(hand, action_street, action, applied, previous, state, exchanged)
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
        if exchange_round:
            # A round of exchanges only (everyone all-in): it closes on its last step.
            _close_exchange(hand, street, state, state, exchanged)

    state = copy.deepcopy(state)
    state.endHand(hand.collectees, hand.pot.returned)
    states.append(state)
    steps.append(ReplayStep(STEP_END, len(street_groups), state.street, applied))
    return ReplayModel(
        hand=hand,
        info=info,
        states=states,
        seen_streets=set(seen_streets),
        steps=steps,
    )


def _apply_replay_action(
    state: Any, hand: Any, action: Any, street: str, action_no: int, persisted: Mapping[int, tuple[int, str]]
) -> None:
    state.updateForAction(action)
    if _wpn_disconnected_marker(hand, action, street, action_no, persisted):
        # Keep the source's timeline step without displaying another call.
        player = state.players[action[0]]
        player.action = "all-in"
        player.allin = True
        state.allinThisStreet = True


def _wpn_disconnected_marker(
    hand: Any, action: Any, street: str, action_no: int, persisted: Mapping[int, tuple[int, str]]
) -> bool:
    """Recognize only the WPN zero-debit, explicitly flagged all-in marker."""
    if getattr(hand, "sitename", None) != WPN_SITENAME or len(action) < 3 or action[1] != "calls" or action[2] != 0:
        return False
    if action[0] in getattr(hand, "wpnDisconnectedPlayers", ()) and len(action) > 3 and action[-1] is True:
        return True
    streets = getattr(hand, "actionStreets", ())
    return street in streets and persisted.get(action_no) == (streets.index(street) - 1, action[0])


def _open_exchange_round(state: Any) -> set[str]:
    """Clear the previous round's exchanges as a Draw round opens; the players seen so far: none."""
    for player in state.players.values():
        player.drawExchange = None
    return set()


def _record_exchange(  # pylint: disable=too-many-arguments
    hand: Any, street: str, action: Any, action_no: int, previous: Any, state: Any, exchanged: set[str]
) -> bool:
    """Attach the exchange ``action`` records to its actor; False once betting has resumed."""
    if action[1] not in DRAW_ACTIONS:
        # Betting has resumed: the exchange is over for this round.
        _close_exchange(hand, street, previous, state, exchanged)
        return False
    actor = state.players[action[0]]
    actor.drawExchange = exchange_for_action(
        hand,
        street,
        action,
        action_no,
        actor.seat,
        previous.players[action[0]].holecards,
        actor.holecards,
        getattr(actor, "discardCards", ()),
    )
    exchanged.add(actor.name)
    return True


def _replaced_slots(player: Any, exchange: Any) -> tuple[int, ...]:
    """The hole-card slots the player's draw just filled, on the frame of that draw.

    Known replacements sit where the hand shows them. Otherwise the last ``count``
    slots stand for them: the cards are backs, so which slots changed cannot be
    seen and is not claimed.
    """
    if not player.justacted or not (player.action or "").startswith("discards"):
        return ()
    hole = list(player.holecards or [])
    count = getattr(exchange, "count", None)
    if count is None:
        count = getattr(player, "discardCount", 0) or 0
    count = min(int(count), len(hole))
    if count <= 0:
        return ()
    drawn = [card for card in getattr(exchange, "replacements", ()) or () if _is_real_card(card)]
    if len(drawn) == count and all(card in hole for card in drawn):
        return tuple(sorted(hole.index(card) for card in drawn))
    return tuple(range(len(hole) - count, len(hole)))


def _frame_exchange(state: Any, player: Any) -> Any:
    """The exchange marker a seat shows: it lasts the round; a fold or the result frame drops it."""
    if getattr(player, "folded", False) or getattr(state, "ended", False):
        return None
    return getattr(player, "drawExchange", None)


def _close_exchange(hand: Any, street: str, live_state: Any, state: Any, exchanged: set[str]) -> None:
    """Mark the live players of ``live_state`` with no exchange in this round as unrecorded.

    An absent exchange is never read as a pat: the frame says that nothing was
    recorded. ``state`` is the frame the round's exchange ends on.
    """
    for name, player in live_state.players.items():
        if name in exchanged or getattr(player, "folded", False):
            continue
        target = state.players[name]
        target.drawExchange = unrecorded_exchange(hand, street, name, target.seat)


def _short_deck_rule(hand, category):
    if category != "6_holdem":
        return None
    return select_hand_profile(hand, operation="ranking", engine="fpdb-short-deck-rank/1",
                               supported_rules=RULE_IDS).rule_id


def compute_run_winners(players: list[ReplayPlayer], board_runs: list[list[str]], base: str, category: str,
                        *, ranking_rule=None) -> list:
    """For each run board, find the winner among shown players and record the
    board/hole highlight colours. Mutates each winner's hole_run_colors so
    a hole card used in N runs gets N nested outlines."""
    contesting = [
        p for p in players if p.action != "folds" and (category == "6_holdem"
        or any(c not in ("0", "0x", None) for c in (p.holecards or [])))
    ]
    runs_info = []
    for i, run in enumerate(board_runs):
        color = RUN_COLORS[i % len(RUN_COLORS)]
        info: dict[str, Any] = {"color": color, "board_highlight": frozenset(), "winner": None, "combo": ""}
        real_cards = sum(1 for c in run if c not in ("0", "0x", None))
        if contesting and real_cards >= 5:
            best_rank: tuple | None = None
            winner: ReplayPlayer | None = None
            winner_cards: frozenset[str] | None = None
            ranked = [(p, rank, cards) for p in contesting
                      for rank, cards in [best_hand(normalized_cards(list(p.holecards or [])), run, base, category,
                                                    ranking_rule=ranking_rule)]]
            # A missing or invalid Short Deck hand cannot establish a winner.
            if category == "6_holdem":
                known = [c for p in contesting for c in normalized_cards(list(p.holecards or [])) if _is_real_card(c)]
                if any(rank is None for _p, rank, _cards in ranked) or len(set(known + run)) != len(known + run):
                    ranked = []
            for p, rank, cards in ranked:
                if rank is not None and (best_rank is None or rank > best_rank):
                    best_rank, winner, winner_cards = rank, p, cards
            if winner is not None:
                if category == "6_holdem":
                    tied = [(p, cards) for p, rank, cards in ranked if rank == best_rank]
                    info["winner"] = ", ".join(p.name for p, _cards in tied)
                    info["combo"] = hand_category_name(best_rank, ranking_rule=ranking_rule)
                    info["board_highlight"] = frozenset(c for _p, cards in tied for c in cards if c in run)
                    for p, cards in tied:
                        for card in cards & frozenset(normalized_cards(list(p.holecards or []))):
                            p.hole_run_colors.setdefault(card, []).append(color)
                    runs_info.append(info)
                    continue
                info["winner"] = winner.name
                info["combo"] = hand_category_name(best_rank, ranking_rule=ranking_rule)
                # Outline only the board cards that form the winning
                # combination (e.g. the 3 board cards of an Omaha hand),
                # in the run's colour.
                info["board_highlight"] = frozenset(c for c in (winner_cards or frozenset()) if c in run)
                # The hole cards the winner uses, for nested outlines.
                hole_used = frozenset(winner_cards or frozenset()) & frozenset(
                    normalized_cards(list(winner.holecards or []))
                )
                for card in hole_used:
                    winner.hole_run_colors.setdefault(card, []).append(color)
        runs_info.append(info)
    return runs_info


def _razz27_showdown(cards, combination, is_winner):
    """Select a winner's five cards only when all seven are known."""
    low = evaluate_lowball(cards, "27") if is_winner and len(cards) == 7 else None
    if low is None:
        return combination, frozenset()
    label = combination or _("2-7 low") + " · " + "-".join(card[0] for card in low.cards)
    return label, frozenset(low.cards)


def _board_runs(board):
    """Keep run-it boards separate, or use the ordinary board."""
    runs = []
    for r in (1, 2, 3):
        cards = []
        for street in (f"FLOP{r}", f"TURN{r}", f"RIVER{r}"):
            cards.extend(normalized_cards(board.get(street) or []))
        if cards:
            runs.append(cards)
    if not runs:
        cards = []
        for street in ("FLOPET", "FLOP", "TURN", "RIVER"):
            cards.extend(normalized_cards(board.get(street) or []))
        runs = [cards]
    return runs


def frame_from_state(hand: Any, state: Any) -> ReplayFrame:
    """Build the drawable frame for one replay *state* of *hand* (no widget)."""
    is_showdown = getattr(state, "ended", False)
    showdown_strings = getattr(hand, "showdownStrings", {}) or {}
    winning_hands = getattr(hand, "winningHand", {}) or {}
    collectees = getattr(hand, "collectees", {}) or {}
    cashouts = getattr(hand, "cashOutAmounts", {}) or {}
    splashes = getattr(hand, "splashWinnings", {}) or {}
    base = hand.gametype.get("base", "")
    category = hand.gametype.get("category", "")
    ranking_rule = _short_deck_rule(hand, category) if is_showdown else None
    # Build the board as separate runs (run-it-twice/three keeps each board
    # apart so hands are evaluated against the correct run, never mixed).
    board = state.board or {}
    # Run-it boards first (FLOP1/2/3). The plain FLOP/TURN/RIVER are only a
    # copy of run 1 for RIT hands, so use them only when there are no runs
    # (normal hands). This keeps board_runs aligned with what _draw_board
    # shows, so per-run winner/combination data is not shifted.
    board_runs = _board_runs(board)
    players = []
    for player in state.players.values():
        exchange = _frame_exchange(state, player)
        visible_hole = list(player.holecards or [])
        if is_showdown and getattr(hand, "phenomStudShows", None):
            shown = hand.phenomStudShows.get(player.name, [])
            visible_hole = [c if c != "0x" else (visible_hole[i] if i < len(visible_hole) else c)
                            for i, c in enumerate(shown)] + visible_hole[len(shown):]
        combination = None
        winning_cards: frozenset[str] = frozenset()
        is_winner = False
        if is_showdown:
            combination = showdown_strings.get(player.name)
            is_winner = player.name in collectees
            explicit = winning_hands.get(player.name)
            hole = normalized_cards(visible_hole)
            # PokerStars Stud Hi/Lo showdown rows may persist all seven
            # exposed cards as the winning hand. Recompute the exact
            # five-card high/low result below instead of highlighting all
            # seven cards from that ambiguous payload.
            if category == "27_razz":
                # Room awards identify the winner. A fold does not establish a showdown.
                contested = any(p.name != player.name and not p.folded for p in state.players.values())
                combination, winning_cards = _razz27_showdown(visible_hole, combination, is_winner and contested)
            elif explicit and category.lower() not in ("studhilo", "sstudhilo"):
                winning_cards = frozenset(normalized_cards(explicit))
            elif (
                is_winner and category.lower() not in ("studhilo", "sstudhilo", "razz", "27_razz")
                and (getattr(hand, "sitename", "") != "Phenom" or base != "stud"
                     or sum(_is_real_card(card) for card in visible_hole) == 7)
            ):
                # Best hand per run (Omaha = 2 hole + 3 board), unioned so
                # the highlight reflects every run the winner contests.
                for run in board_runs:
                    winning_cards |= best_hand_cards(hole, run, base, category, ranking_rule=ranking_rule)
                if not winning_cards and category != "6_holdem":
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
                holecards=visible_hole,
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
                draw_badge=exchange.badge if exchange is not None else None,
                draw_status=exchange.status if exchange is not None else None,
                replaced_slots=_replaced_slots(player, exchange),
            )
        )
    complete_phenom_stud = getattr(hand, "sitename", "") != "Phenom" or all(
        len([card for card in player.holecards if card != "0x" and _is_real_card(card)]) == 7
        for player in players
        if player.action != "folds"
    )
    if is_showdown and category.lower() in ("studhilo", "sstudhilo") and complete_phenom_stud:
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
        runs_info = compute_run_winners(players, board_runs, base, category, ranking_rule=ranking_rule)
    return ReplayFrame(
        street=state.street,
        board=state.board,
        render_board=set(state.renderBoard),
        pot=state.newpot,
        players=players,
        pots=state.computePots(),
        runs=runs_info,
        board_mode=(
            "double"
            if getattr(hand, "bombPot", 0) and len(board_runs) > 1
            else "run"
            if len(board_runs) > 1
            else "single"
        ),
        category=category,
        base=base,
    )


# ---------------------------------------------------------------------------
# Offscreen render API (#1115).
# ---------------------------------------------------------------------------


class RenderError(Exception):
    """A frame could not be rendered (bad index, size out of bounds, allocation failed)."""


class RenderCancelled(RenderError):
    """The caller cancelled the render via the ``cancel`` callback."""


@dataclass
class RenderOptions:  # pylint: disable=too-many-instance-attributes  # every render input is an explicit field
    """Everything :func:`render_frame_image` needs, as explicit values.

    The animation phase is given explicitly (``fold_progress``/``discard_progress``)
    rather than read from a live clock, which is what makes repeated renders of equal
    inputs byte-identical. Colours are explicit so a render does not depend on global
    theme state; ``theme`` selects a bundled preset when the colours are left default.
    """

    logical_width: int = 1280
    logical_height: int = 800
    dpr: float = 1.0
    theme: str = "dark_teal.xml"
    locale: str = "en"
    deck_type: str = "simple"
    graphics_path: str = ""
    show_cards: bool = True
    hero_name: str | None = None
    big_blind: Decimal | None = None
    fold_progress: Mapping[str, float] = field(default_factory=dict)
    discard_progress: Mapping[str, float | None] = field(default_factory=dict)
    reserved_bottom: int = 0
    background_color: str = ""
    text_color: str = ""
    skin: ReplaySkinRenderer | None = None
    max_pixels: int = 16_777_216  # bound the target image (4096x4096)
    #: An explicit first header line. When None, the hand-derived description
    #: is used. Anonymous exports (#1117) pass their own public line so no
    #: identifier can ride into the pixels.
    header_info: str | None = None
    #: When False, the ``FPDB_REPLAY_SKIN`` environment lookup is skipped and
    #: the built-in theme is used. Exports pin this so no ambient skin --
    #: potentially private artwork -- can reach a shared image.
    skin_from_env: bool = True
    #: Whether the hero's own cards are drawn face up. Exports pass their
    #: hero_cards option through so a PNG shared with hero cards disabled
    #: hides them behind backs, exactly like the text export (#1117).
    hero_cards_visible: bool = True


@dataclass
class RenderResult:  # pylint: disable=too-many-instance-attributes  # the image plus its resource measurements
    """The rendered frame and its resource measurements."""

    image: QImage
    logical_width: int
    logical_height: int
    dpr: float
    frame_index: int
    frame_count: int
    elapsed_ms: float
    memory_bytes: int


# Bundled-theme colour presets (background, text), measured from the two shipped
# themes so a headless render needs no global theme state. Explicit colours in
# RenderOptions override these.
_THEME_COLORS: dict[str, tuple[str, str]] = {
    "dark_teal.xml": ("#20262b", "#eef3f7"),
    "dark": ("#20262b", "#eef3f7"),
    "light_blue.xml": ("#f4f4f4", "#17202a"),
    "light": ("#f4f4f4", "#17202a"),
}


def _resolve_colors(options: RenderOptions) -> tuple[str, str]:
    background = options.background_color or _THEME_COLORS.get(options.theme, _THEME_COLORS["dark_teal.xml"])[0]
    text = options.text_color or _THEME_COLORS.get(options.theme, _THEME_COLORS["dark_teal.xml"])[1]
    return background, text


def _resolve_graphics_path(graphics_path: str) -> str:
    """Resolve an empty *graphics_path* to the bundled graphics directory.

    ``RenderOptions.graphics_path`` defaults to empty; left empty, ``Deck`` searches
    ``./cards`` relative to the caller's working directory and silently renders
    unknown-card placeholders for every face. Resolve to the shipped ``gfx/`` instead
    -- the same directory ``Configuration.GRAPHICS_PATH`` points at -- so the default
    options produce real card and dealer art regardless of the caller's CWD.
    """
    if graphics_path:
        return graphics_path
    try:
        from fpdb_3_legacy.Configuration import GRAPHICS_PATH
    except ImportError:
        # Configuration is unavailable (e.g. a minimal embed); fall back to the
        # source-checkout location below rather than failing the render.
        GRAPHICS_PATH = ""
    if GRAPHICS_PATH and Path(GRAPHICS_PATH).is_dir():
        return GRAPHICS_PATH
    return str(Path(__file__).resolve().parents[1] / "gfx")


def _load_dealer_image(graphics_path: str) -> QImage:
    """Load the dealer-button image from the resolved graphics path (GUI thread).

    The desktop supplies ``gfx/dealer.png`` to the scene painter; the offscreen path
    must too, or exported frames lose the positional button marker and diverge from
    the desktop's layer placement. A missing asset yields a null ``QImage``, which
    ``ReplayScenePainter`` treats as "no button", so a absent file degrades gracefully.
    """
    path = Path(graphics_path) / "dealer.png"
    if not path.is_file():
        return QImage()
    return QImage(str(path))


def _load_card_images(graphics_path: str, deck_type: str, dpr: float) -> list:
    """Load the 53 card pixmaps headlessly at the requested DPR (GUI thread)."""
    config = type("_RenderConfig", (), {"graphics_path": graphics_path})()
    deck = Deck.Deck(config, deck_type=deck_type, width=CARD_WIDTH, height=CARD_HEIGHT, dpr=dpr)
    images: list = [None] * 53
    suits = ("s", "h", "d", "c")
    ranks = (14, 13, 12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2)
    for j in range(13):
        for i in range(4):
            index = Card.cardFromValueSuit(ranks[j], suits[i])
            images[index] = deck.card(suits[i], ranks[j])
    images[0] = deck.back()
    return images


def _build_header(
    hand: Any,
    state: Any,
    index: int,
    frame_count: int,
    width: int,
    text_color: str,
    blind,
    info_override: str | None = None,
) -> list:
    """The header draw commands for an offscreen frame (no list/tourney chrome)."""
    info = info_override if info_override is not None else format_hand_info(hand, blind)
    title_font = QFont("Helvetica", 14, QFont.Weight.Bold)
    title_width = max(1, width - 56)
    metrics = QFontMetrics(title_font)
    if info_override is not None and metrics.horizontalAdvance(info) > title_width:
        # A shared spot can be viewed on a narrow screen. Keep the public
        # title and actor visible in the existing header area above the table.
        parts = info.split(" · ")
        split = 0
        while split < len(parts) and metrics.horizontalAdvance(" · ".join(parts[: split + 1])) <= title_width:
            split += 1
        if split:
            first = " · ".join(parts[:split])
            rest = " · ".join(parts[split:])
        else:
            words = info.split()
            split = 1
            while split < len(words) and metrics.horizontalAdvance(" ".join(words[: split + 1])) <= title_width:
                split += 1
            first = metrics.elidedText(" ".join(words[:split]), Qt.TextElideMode.ElideRight, title_width)
            rest = " ".join(words[split:]).lstrip(" ·")
        second = metrics.elidedText(rest, Qt.TextElideMode.ElideRight, title_width)
        lines = [
            (first, QRectF(28, 8, title_width, 26), title_font, text_color),
            (second, QRectF(28, 33, title_width, 26), title_font, text_color),
        ]
        step_top = 60
    else:
        lines = [(info, QRectF(28, 18, title_width, 28), title_font, text_color)]
        step_top = 48
    sub_font = QFont("Helvetica", 10, QFont.Weight.DemiBold)
    lines.append(
        (
            step_heading(getattr(state, "street", None), index, frame_count),
            QRectF(28, step_top, title_width, 24),
            sub_font,
            "#9aa5ad",
        )
    )
    return lines


def _render_frame_image_impl(
    hand: Any,
    frame_index: int,
    options: RenderOptions,
    *,
    cancel: Callable[[], bool] | None = None,
    open_streets: tuple[str, ...] = (),
) -> RenderResult:
    """Render one explicitly selected frame of *hand* into a fresh QImage.

    Runs offscreen with no visible replayer: nothing is shown, grabbed or advanced.
    The target is ``logical_size * dpr`` physical pixels; the painter is scaled by
    ``dpr`` so layer placement matches the desktop at 1x and scales cleanly at 2x.

    Raises:
        RenderError: frame index out of range, size over the pixel bound, or the
            target image allocation failed.
        RenderCancelled: ``cancel()`` returned True during the render.
    """
    started = time.perf_counter()

    def _cancelled() -> bool:
        return cancel is not None and bool(cancel())

    if _cancelled():
        raise RenderCancelled("cancelled before prepare")

    model = build_replay_model(
        hand, info=format_hand_info(hand, options.big_blind), hero_name=options.hero_name, open_streets=open_streets
    )
    frame_count = len(model.states)
    if frame_index < 0 or frame_index >= frame_count:
        raise RenderError(f"frame index {frame_index} out of range 0..{frame_count - 1}")
    if _cancelled():
        raise RenderCancelled("cancelled after model build")

    # Bound the target size before allocating anything.
    dpr = min(max(float(options.dpr), 0.5), 4.0)
    logical_width = max(1, int(options.logical_width))
    logical_height = max(1, int(options.logical_height))
    pixel_width = int(round(logical_width * dpr))
    pixel_height = int(round(logical_height * dpr))
    if pixel_width * pixel_height > options.max_pixels:
        raise RenderError(f"target {pixel_width}x{pixel_height} exceeds the {options.max_pixels}-pixel bound")

    state = model.states[frame_index]
    frame = frame_from_state(hand, state)
    frame.players = order_players_clockwise(frame.players, options.hero_name)
    is_final_frame = frame_index == frame_count - 1

    skin = options.skin
    if skin is None and options.skin_from_env and os.environ.get("FPDB_REPLAY_SKIN"):
        skin = load_skin_renderer(os.environ.get("FPDB_REPLAY_SKIN"))
    layout = build_replay_layout(
        logical_width,
        logical_height,
        [player.name for player in frame.players],
        options.hero_name,
        hand.gametype.get("category", ""),
        timeline=False,
        reserved_bottom=options.reserved_bottom,
        felt_shape=skin.felt_shape if skin is not None else "ellipse",
        skin_felt=bool(skin is not None and skin.draws_table_felt),
    )
    if _cancelled():
        raise RenderCancelled("cancelled after layout")

    background, text = _resolve_colors(options)
    graphics_path = _resolve_graphics_path(options.graphics_path)
    card_images = _load_card_images(graphics_path, options.deck_type, dpr)
    dealer_image = _load_dealer_image(graphics_path)
    inner = layout.table_rect.adjusted(FELT_INSET_X, FELT_INSET_Y, -FELT_INSET_X, -FELT_INSET_Y)
    gametype = hand.gametype or {}
    scene_options = SceneOptions(
        card_images=card_images,
        card_width=CARD_WIDTH,
        card_height=CARD_HEIGHT,
        render_card_width=layout.card_width,
        render_card_height=layout.card_height,
        render_card_spacing=layout.card_spacing,
        dealer_image=dealer_image,
        skin=skin,
        background_color=background,
        text_color=text,
        canvas_width=logical_width,
        canvas_height=logical_height,
        canvas_rect=QRectF(0, 0, logical_width, logical_height),
        reserved_bottom=options.reserved_bottom,
        felt_rect=inner,
        frame_index=frame_index,
        frame_count=frame_count,
        is_final_frame=is_final_frame,
        header_lines=_build_header(
            hand, state, frame_index, frame_count, logical_width, text, options.big_blind, options.header_info
        ),
        gametype=gametype,
        button_seat=getattr(hand, "buttonpos", 0),
        felt_game_label=game_name(gametype.get("category", "")) if gametype.get("category") else "",
        heroes=options.hero_name,
        hero_cards_visible=options.hero_cards_visible,
        show_cards_checked=options.show_cards,
        currency_code=gametype.get("currency", ""),
        big_blind=options.big_blind,
        # Explicit animation phase -- never the live clock -- for determinism.
        fold_progress=dict(options.fold_progress),
        discard_progress=dict(options.discard_progress),
        hud_obstacles=[],
        is_tournament=bool(gametype.get("type") == "tour"),
    )
    if _cancelled():
        raise RenderCancelled("cancelled before paint")

    image = QImage(pixel_width, pixel_height, QImage.Format.Format_ARGB32_Premultiplied)
    if image.isNull():
        raise RenderError(f"failed to allocate target image {pixel_width}x{pixel_height}")
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.scale(dpr, dpr)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    try:
        ReplayScenePainter(scene_options).paint(painter, layout, frame, table_money(state))
    finally:
        painter.end()

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return RenderResult(
        image=image,
        logical_width=logical_width,
        logical_height=logical_height,
        dpr=dpr,
        frame_index=frame_index,
        frame_count=frame_count,
        elapsed_ms=elapsed_ms,
        memory_bytes=image.sizeInBytes(),
    )


def _install_locale(locale: str):
    """Install *locale*'s ``fpdb`` catalog as the builtin ``_``; return the previous one.

    ``i18n.gettext`` (used by the scene painter) reads ``builtins._`` at call time, so
    installing the catalog here makes the render's translatable strings use *locale*.
    A missing catalog falls back to the identity translation (deterministic).
    """
    localedir = Path(__file__).resolve().parents[1] / "locale"
    try:
        catalog = gettext_module.translation("fpdb", localedir=str(localedir), languages=[locale], fallback=True)
    except Exception:  # noqa: BLE001 - a bad catalog must not break the render
        catalog = gettext_module.NullTranslations()
    previous = getattr(builtins, "_", None)
    setattr(builtins, "_", catalog.gettext)  # gettext builtin convention
    return previous


def _restore_locale(previous) -> None:
    """Restore the builtin ``_`` that was current before :func:`_install_locale`."""
    if previous is None:
        try:
            delattr(builtins, "_")
        except AttributeError:
            pass
    else:
        setattr(builtins, "_", previous)


def render_frame_image(
    hand: Any,
    frame_index: int,
    options: RenderOptions,
    *,
    cancel: Callable[[], bool] | None = None,
    open_streets: tuple[str, ...] = (),
) -> RenderResult:
    """Render one explicitly selected frame of *hand* into a fresh QImage (#1115).

    Offscreen and deterministic: no visible replayer, no grabbed window, no advanced
    controls. ``options.locale`` selects both the gettext catalog used for the frame's
    translatable strings and the numeric-format locale used for stack/bet/pot amounts;
    each is installed for the duration of the call and the previous value is restored
    afterwards (including on failure). The format locale matters because
    ``format_replay_amount`` reads the process-global locale in ``localized_formats``,
    not gettext -- without scoping it the ambient desktop locale would leak into the
    pixels and identical inputs would render differently after ``set_format_locale``
    changes. Because this swaps process-wide state (the gettext builtin and the format
    locale), call it on the GUI thread and not concurrently with other rendering.

    ``open_streets`` opens the named phase markers even when the model would stop
    before them (see :func:`build_replay_model`); the anonymous spot export (#1117)
    uses it for the cutoff street.
    """
    previous_locale = None
    previous_format: str | None = None
    locale_installed = bool(options.locale)
    if locale_installed:
        previous_locale = _install_locale(options.locale)
        previous_format = get_format_locale()
        set_format_locale(options.locale)
    try:
        return _render_frame_image_impl(hand, frame_index, options, cancel=cancel, open_streets=open_streets)
    finally:
        if locale_installed:
            _restore_locale(previous_locale)
            if previous_format is not None:
                set_format_locale(previous_format)
