"""The replayer's action history: one entry per phase, action and the end of the hand (#825).

Each entry carries the index of the replay state it shows, so the history can
seek the replayer to any decision. Nothing here touches Qt widgets: the entries
are built from the replay states alone (``TableState`` copies, or anything with
the same attributes), which keeps them testable without a display.

The module also owns the history's colour grammar: :func:`action_style` and
:func:`action_icon` map an entry's ``action`` to the colours and glyph its line
is drawn with, so the inspector's timeline and the history window share them
and neither reads the action back out of a translated string.

After thecrawler1's fork (``personal`` branch, commit af0117a, "add indexed
action-history navigation"), re-implemented on the current replayer.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from fpdb_3_legacy.i18n import N_
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.replay_labels import (
    action_label,
    collected_text,
    exchange_cards,
    exchange_label,
    named_line,
    street_label,
    with_all_in,
)

PHASE = "phase"
ACTION = "action"
RESULT = "result"
END = "end"

_PHASE_LABELS = {
    "BLINDSANTES": N_("Blinds and antes"),
    "PREFLOP": N_("Preflop"),
    "FLOP": N_("Flop dealt"),
    "TURN": N_("Turn dealt"),
    "RIVER": N_("River dealt"),
    "DEAL": N_("Cards dealt"),
    "DRAWONE": N_("First draw"),
    "DRAWTWO": N_("Second draw"),
    "DRAWTHREE": N_("Third draw"),
    "SECOND": N_("Second street"),
    "THIRD": N_("Third street"),
    "FOURTH": N_("Fourth street"),
    "FIFTH": N_("Fifth street"),
    "SIXTH": N_("Sixth street"),
    "SEVENTH": N_("Seventh street"),
}

# What a posted amount is called; the amount shown is what left the stack.
_POSTS = {
    "small blind": N_("posts small blind"),
    "secondsb": N_("posts small blind"),
    "big blind": N_("posts big blind"),
    "both": N_("posts small & big blind"),
    "ante": N_("posts ante"),
    "bringin": N_("brings in"),
}


@dataclass(frozen=True)
class ActionStyle:
    """The two colours a history line is drawn with: its text on its own chip."""

    foreground: str
    background: str


# One colour pair per action, the same on every street, in cash games and tournaments:
# folds red, checks grey-blue, calls cyan, bets yellow, raises orange, winnings green.
# Posts (blinds, antes, bring-in), discards and phase lines use the default.
ACTION_STYLES = {
    "folds": ActionStyle("#FF7186", "#40202D"),
    "checks": ActionStyle("#A2C5D4", "#263847"),
    "calls": ActionStyle("#32D5EA", "#103946"),
    "bets": ActionStyle("#F7D54A", "#43391B"),
    "raises": ActionStyle("#FFAC57", "#45301E"),
    "collected": ActionStyle("#53DF9B", "#173B31"),
}
DEFAULT_ACTION_STYLE = ActionStyle("#B9C6D1", "#24313E")

# The glyph drawn before an action's text, so its kind is read before its words.
ACTION_ICONS = {
    "folds": "✕",
    "checks": "✓",
    "calls": "↳",
    "bets": "●",
    "raises": "⇈",
    "collected": "+",
}


def action_style(action: str | None) -> ActionStyle:
    """The colours of an action line, from the action itself, never from its translated text."""
    return ACTION_STYLES.get(action or "", DEFAULT_ACTION_STYLE)


def action_icon(action: str | None) -> str:
    """The glyph of an action line; empty for phases, posts and plain results."""
    return ACTION_ICONS.get(action or "", "")


@dataclass(frozen=True)
class ReplayHistoryEntry:
    """One line of the history and the replay state it seeks to.

    The street of an entry is the street of the state at *index*.
    """

    index: int
    kind: str
    text: str
    player: str | None = None
    action: str | None = None
    amount: Decimal | None = None
    allin: bool = False


def format_history_amount(value: Decimal | int | float, currency: str, blind: Decimal | None = None) -> str:
    """Format an amount as the replayer does: money, chips, or big blinds when *blind* is given.

    In big blinds the ratio is rounded to the hundredth, without trailing zeros
    (``3 BB``, ``2.5 BB``), as the shared hand writes it.
    """
    # Imported here so that building the entries needs no Qt at import time.
    from fpdb_3_legacy.localized_formats import format_currency, format_number

    if blind:
        ratio = (Decimal(str(value)) / Decimal(str(blind))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        ratio = ratio.normalize()
        decimals = max(0, -int(ratio.as_tuple().exponent))
        return f"{format_number(ratio, decimals)} BB"
    if currency in {"", "T$", "play"}:
        return format_number(value)
    return format_currency(value, currency)


def phase_label(street: str | None) -> str:
    """The history line for the start of *street* (``Flop dealt``, ``Flop dealt (run 2)``...)."""
    if not street:
        return _("Start of hand")
    label = _PHASE_LABELS.get(street)
    if label is not None:
        return _(label)
    base, run = street.rstrip("123"), street[len(street.rstrip("123")) :]
    if run and base in _PHASE_LABELS:
        return _("%(phase)s (run %(run)s)") % {"phase": _(_PHASE_LABELS[base]), "run": run}
    return street_label(street)


def _is_run_board(name: str, street: str, board: dict[str, Any]) -> bool:
    """Whether *name* is a numbered board (FLOP1, FLOP2...) of *street* with cards dealt."""
    return name != street and name.rstrip("123") == street and bool(board.get(name))


def _phase_cards(state: Any) -> list[list[str]]:
    """The board cards dealt by the phase *state* starts, one list per board."""
    board = getattr(state, "board", None) or {}
    street = getattr(state, "street", None) or ""
    if board.get(street):
        return [list(board[street])]
    # A double-board bomb pot deals FLOP1 and FLOP2 together under one "FLOP" phase.
    render = getattr(state, "renderBoard", None) or ()
    return [list(board[name]) for name in sorted(render) if _is_run_board(name, street, board)]


def _phase_text(state: Any) -> str:
    label = phase_label(getattr(state, "street", None))
    boards = _phase_cards(state)
    if not boards:
        return label
    return named_line(label, " | ".join(" ".join(cards) for cards in boards))


def phase_heading(state: Any) -> str:
    """The heading of the street *state* starts: its name and the board cards it deals."""
    return _phase_text(state)


def _players(state: Any) -> list[Any]:
    return list((getattr(state, "players", None) or {}).values())


def _actor(state: Any) -> Any | None:
    acted = [player for player in _players(state) if getattr(player, "justacted", False)]
    return acted[-1] if acted else None


def _stack_drop(previous: Any | None, player: Any) -> Decimal:
    """What left *player*'s stack between the previous state and this one."""
    before = (getattr(previous, "players", None) or {}).get(player.name)
    if before is None:
        return Decimal(0)
    return Decimal(before.stack) - Decimal(player.stack)


def _action_amount(verb: str, previous: Any | None, player: Any) -> Decimal | None:
    """The amount an action is read with, or None for one without an amount."""
    if verb == "raises":
        # A raise is read "to" the total the player has put in on this street.
        return Decimal(player.chips)
    if verb in {"calls", "bets"} or verb in _POSTS:
        # A call is the amount actually added, not the total committed.
        return _stack_drop(previous, player)
    return None


_RANKS = "23456789TJQKA"
_SUITS = "shdc"


def _known_hole_cards(player: Any) -> tuple[str, ...]:
    """The player's hole cards when the hand shows them (the hero, or a shown hand); else none."""
    cards = getattr(player, "holecards", None) or []
    return tuple(card for card in cards if len(card) == 2 and card[0] in _RANKS and card[1] in _SUITS)


def _action_text(
    verb: str, action: str, player: Any, amount: str | None, cards: tuple[str, ...] = (), *, show_discards: bool = True
) -> str:
    if cards and amount is not None and verb not in _POSTS:
        # A known hand is shown as its cards in the history, not as the bet's amount (#872);
        # posts keep their amount: the blind or ante is the point of the line.
        return named_line(player.name, f"{action_label(verb)} [{' '.join(cards)}]")
    if verb == "raises":
        return named_line(player.name, _("raises to %s") % amount)
    if amount is not None:
        post = _POSTS.get(verb)
        return named_line(player.name, f"{_(post) if post else action_label(verb)} {amount}")
    discard_cards = list(getattr(player, "discardCards", None) or []) if verb == "discards" and show_discards else []
    shown = f" [{' '.join(discard_cards)}]" if discard_cards else ""
    return named_line(player.name, f"{action_label(action)}{shown}")


def _action_entry(
    index: int,
    previous: Any | None,
    player: Any,
    money: Callable[[Decimal], str],
    shows_cards: Callable[[str], bool] | None = None,
) -> ReplayHistoryEntry:
    action = str(player.action or "")
    if action == "all-in":
        return ReplayHistoryEntry(
            index=index, kind=ACTION, text=with_all_in(player.name, True), player=player.name, action=action, allin=True
        )
    verb = action.split(" ", 1)[0] if action.startswith("discards") else action
    became_allin = bool(getattr(player, "allin", False)) and verb not in {"folds", "checks", "discards", "stands pat"}
    amount = _action_amount(verb, previous, player)
    # Cards the table hides ("Hide Cards") stay hidden here too: no villain hand ahead of its showdown.
    visible = shows_cards is None or shows_cards(player.name)
    cards = _known_hole_cards(player) if visible else ()
    exchange = getattr(player, "drawExchange", None)
    if verb in {"discards", "stands pat"} and exchange is not None:
        # The exchange says what the source establishes (#1617): a recorded zero
        # is not a pat. Its cards follow the table's card visibility.
        shown = exchange_cards(exchange) if visible else ""
        text = named_line(player.name, f"{exchange_label(exchange)} {shown}".strip())
    else:
        text = _action_text(
            verb, action, player, None if amount is None else money(amount), cards, show_discards=visible
        )
    return ReplayHistoryEntry(
        index=index,
        kind=ACTION,
        text=with_all_in(text, became_allin),
        player=player.name,
        action=verb,
        amount=amount,
        allin=became_allin,
    )


def _end_entries(index: int, state: Any, money: Callable[[Decimal], str]) -> list[ReplayHistoryEntry]:
    """``Hand complete``, then what each winner collected, all seeking to the last state."""
    entries = [ReplayHistoryEntry(index=index, kind=END, text=_("Hand complete"))]
    for player in _players(state):
        if getattr(player, "justacted", False) and player.action == "collected" and player.chips:
            amount = Decimal(player.chips)
            entries.append(
                ReplayHistoryEntry(
                    index=index,
                    kind=RESULT,
                    text=named_line(player.name, collected_text(money(amount))),
                    player=player.name,
                    action="collected",
                    amount=amount,
                )
            )
    return entries


def _state_entries(
    index: int,
    state: Any,
    previous: Any | None,
    money: Callable[[Decimal], str],
    shows_cards: Callable[[str], bool] | None = None,
) -> list[ReplayHistoryEntry]:
    """The entries one replay state gives: the end of the hand, a new street, or an action."""
    if getattr(state, "ended", False):
        return _end_entries(index, state, money)
    if previous is None or getattr(state, "street", None) != getattr(previous, "street", None):
        return [ReplayHistoryEntry(index=index, kind=PHASE, text=_phase_text(state))]
    player = _actor(state)
    if player is None or not player.action:
        return []
    return [
        *_unrecorded_exchange_entries(index, state, previous),
        _action_entry(index, previous, player, money, shows_cards),
    ]


def _unrecorded_exchange_entries(index: int, state: Any, previous: Any | None) -> list[ReplayHistoryEntry]:
    """A line for each live player whose exchange this round was not recorded (#1617).

    It appears where the round's exchange ends, before the betting resumes.
    """
    entries = []
    for player in _players(state):
        exchange = getattr(player, "drawExchange", None)
        if getattr(exchange, "status", None) != "unrecorded":
            continue
        before = (getattr(previous, "players", None) or {}).get(player.name) if previous is not None else None
        if before is not None and getattr(before, "drawExchange", None) == exchange:
            continue
        entries.append(
            ReplayHistoryEntry(
                index=index,
                kind=ACTION,
                text=named_line(player.name, exchange_label(exchange)),
                player=player.name,
                action="unrecorded draw",
            )
        )
    return entries


def replay_history_entries(
    states: Sequence[Any],
    currency: str,
    blind: Decimal | None = None,
    shows_cards: Callable[[str], bool] | None = None,
) -> list[ReplayHistoryEntry]:
    """The hand's history, in order, each entry pointing at the replay state to seek.

    A phase (``Flop dealt``, ``Third street``, ``First draw``) is the state that
    starts a street; every other state is one player's action. The last state
    of a finished hand gives ``Hand complete`` followed by what each winner
    collected, all seeking to that state. Amounts are in *currency*, or in big
    blinds when *blind* is given. With *shows_cards*, a player's known cards
    appear only when it accepts the player's name, as the table hides them.
    """

    def money(value: Decimal) -> str:
        return format_history_amount(value, currency, blind)

    entries: list[ReplayHistoryEntry] = []
    for index, state in enumerate(states):
        entries.extend(_state_entries(index, state, states[index - 1] if index else None, money, shows_cards))
    return entries


def history_row_for_index(entries: Sequence[Any], index: int) -> int | None:
    """The row to highlight while the replayer shows state *index*.

    That is the entry of the latest state shown so far; when several entries
    share it (``Hand complete`` and the winners), the first of them. Any sequence
    of rows with an ``index`` works, the history entries or the inspector's.
    """
    best: int | None = None
    for row, entry in enumerate(entries):
        if entry.index > index:
            break
        if best is None or entry.index != entries[best].index:
            best = row
    return best
