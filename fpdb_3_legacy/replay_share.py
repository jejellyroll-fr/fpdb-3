"""Allowlisted export view for replay sharing (#1111, parent epic #1108).

Sharing a replay means handing a stranger a rendering of a hand. The risk is
not only what the renderer draws: it is everything that reaches the encoder --
a raw :class:`Hand` carries the room's history text, the table name, the hand
number, the timestamp, notes, tags, HUD numbers and every hidden card, and any
of them can leak into a preview, a file, its metadata or its suggested name.

This module builds the export as an **allowlist**, not a blocklist:

* :func:`build_export_view` reads a hand field by field and keeps only what is
  public by construction -- the game and its stakes, the seats with their
  stacks and positions, the board, the actions, the pot and its winners. Player
  names, site, table, hand identifiers, timestamps, notes, tags, HUD numbers,
  player history and hidden cards are never read into the view, so no option
  can leak them: there is no toggle for what is never collected.
* Players are keyed **internally by their stable seat number**, never by name,
  so two players whose names look alike (a real "Hero", a real "Villain 1")
  cannot collide. The ``Hero`` / ``Villain N`` aliases are display labels
  assigned deterministically in ascending seat order.
* The view is frozen plain data (strings, decimals, tuples). The encoders --
  :func:`render_export`, :func:`export_view_to_json`, :func:`export_metadata`,
  :func:`suggested_filename` -- accept **only** that view and refuse anything
  else, so a raw hand, history or database object never reaches an encoder.
* Visibility rules the export cannot vouch for **fail closed**:
  :func:`build_export_view` raises :class:`ExportRefused` with every reason
  rather than guessing -- an unsupported game base, a multi-board or run-it-
  twice hand, a hole-card structure whose visibility cannot be established, an
  unknown action word, an action by an unseated player, a cash-out or splash
  hand, and a draw showdown whose final holdings are not modeled. Mucked cards
  are never treated as public, and stud up cards follow the canonical
  down-slot model of :mod:`fpdb_3_legacy.replay_down_cards` (#1013): the
  face-up cards of a street are the last ones recorded in deal order, so a
  parser that files a down card in the open slot (iPoker does, for every
  non-hero) cannot leak it, and seven-card stud's SEVENTH -- dealt face down,
  unlike five-card stud's FIFTH -- contributes nothing even when a parser
  marks a card visible there.
* Nothing local is mutated: the hand and the desktop preferences are only
  read, and the view is independent of any setting.

The vocabulary (game names, positions, street names, blind verbs, money
formatting) is reused from :mod:`fpdb_3_legacy.hand_share` (#400) and the stud
card-visibility model from :mod:`fpdb_3_legacy.replay_down_cards` (#1013); the
options mirror #400's privacy-minded defaults. Where this module is
deliberately stricter than #400 -- mucked cards, down cards filed in a
parser's open slot, draw showdowns -- the difference is documented above and
tested in ``tests/test_replay_share.py``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Final, TypeGuard

from fpdb_3_legacy.hand_share import (
    _BLIND_VERBS,
    _EARLY_POSITIONS,
    _LATE_POSITIONS,
    _LIMIT_NAMES,
    _STREET_NAMES,
    big_blind,
    game_name,
)
from fpdb_3_legacy.replay_down_cards import FIVE_CARD_DOWN_SLOTS, SEVEN_CARD_DOWN_SLOTS, down_card_slots

#: Bumped whenever the view's fields change meaning, so a consumer can refuse
#: a view it was not written for.
EXPORT_VIEW_VERSION: Final = 1

#: The formats :func:`render_export` produces.
FORMATS: Final = ("text", "markdown", "bbcode")

#: A reveal of the hero's own cards (their own information, opt-out).
REVEAL_HOLE: Final = "hole"
#: A stud up card, public by the game's rules.
REVEAL_UPCARD: Final = "upcard"
#: Cards tabled at a showdown, public with the results.
REVEAL_SHOWDOWN: Final = "showdown"

#: Game bases whose card-visibility rules this export models.
SUPPORTED_BASES: Final = ("hold", "stud", "draw")

#: Action words the parsers can record (``Hand.add*``, ``action_events``). A
#: word outside this set is refused rather than rendered: the export fails
#: closed on vocabulary it cannot vouch for.
KNOWN_ACTIONS: Final = frozenset(
    {
        "ante",
        "small blind",
        "secondsb",
        "big blind",
        "both",
        "small & big blinds",
        "straddle",
        "button blind",
        "bringin",
        "folds",
        "checks",
        "calls",
        "bets",
        "raises",
        "completes",
        "stands pat",
        "discards",
        "cashout",
    },
)

#: Actions left out of the view entirely: a cash-out is the room's insurance
#: payout, not part of the shared spot.
SKIPPED_ACTIONS: Final = frozenset({"cashout"})

#: Markers for cards a history does not record; they are never rendered.
UNKNOWN_CARDS: Final = frozenset({"0x", "??"})

_STREET_TITLES: Final = {**_STREET_NAMES, "BLINDSANTES": "Blinds and antes"}
_NUMBERED_STREET: Final = re.compile(r"^(FLOP|TURN|RIVER)\d+$")
_EXTENSION: Final = re.compile(r"^[A-Za-z0-9]+$")
_SLUG_NON_ALNUM: Final = re.compile(r"[^a-z0-9]+")
_MONEY_WORDS: Final = frozenset({"calls", "bets", "bringin", "raises", "completes", "discards", *_BLIND_VERBS})


class ExportRefused(ValueError):
    """The export was refused: fail closed, with every reason listed."""

    def __init__(self, reasons: list[str]) -> None:
        super().__init__("; ".join(reasons))
        self.reasons: tuple[str, ...] = tuple(reasons)


@dataclass(frozen=True)
class ExportOptions:
    """What the sharer chooses to reveal. Everything else stays out, always.

    The defaults mirror #400's privacy-minded ones. Names, identifiers, table,
    time, notes, tags, HUD numbers, player history and hidden cards have no
    toggle at all: they are never collected into the view.
    """

    hero_cards: bool = True
    results: bool = True

    def __post_init__(self) -> None:
        for name, value in (("hero_cards", self.hero_cards), ("results", self.results)):
            if not isinstance(value, bool):
                msg = f"{name} must be a bool, not {value!r}"
                raise ValueError(msg)


@dataclass(frozen=True)
class ExportSeat:
    """One seat as the export shows it: stable id, display alias, public facts."""

    seat: int
    alias: str
    position: str | None
    stack: Decimal | None


@dataclass(frozen=True)
class ExportAction:
    """One action, attributed to a seat. ``cards`` only ever holds the hero's
    own recorded discards, when ``hero_cards`` is on."""

    seat: int
    word: str
    amount: Decimal | None
    all_in: bool
    cards: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExportReveal:
    """Cards shown on a street, by kind: hole, upcard or showdown."""

    seat: int
    kind: str
    cards: tuple[str, ...]


@dataclass(frozen=True)
class ExportStreet:
    """One street: its new board cards, the pot at its start, actions, reveals."""

    street: str
    board: tuple[str, ...]
    pot: Decimal | None
    actions: tuple[ExportAction, ...]
    reveals: tuple[ExportReveal, ...]


@dataclass(frozen=True)
class PublicHandView:  # pylint: disable=too-many-instance-attributes  # one allowlisted record per field
    """The allowlisted public view of a hand. Frozen plain data, nothing else.

    Every field is public by construction; there is no field that could hold a
    name, an identifier, a table, a time, a note, a tag, a HUD number, a player
    history or a hidden card.
    """

    version: int
    title: str
    category: str
    limit: str
    table_size: int | None
    tournament: bool
    chips: bool
    symbol: str
    seats: tuple[ExportSeat, ...]
    streets: tuple[ExportStreet, ...]
    showdown: tuple[ExportReveal, ...]
    returned: tuple[tuple[int, Decimal], ...]
    winnings: tuple[tuple[int, Decimal], ...]
    total_pot: Decimal | None


# -- fail-closed checks ---------------------------------------------------------


def _seated_players(hand: Any) -> list[Any]:
    sitout = getattr(hand, "sitout", None) or set()
    return [player for player in getattr(hand, "players", None) or [] if str(player[1]) not in sitout]


def _action_names(hand: Any) -> set[str]:
    return {
        str(action[0])
        for actions in (getattr(hand, "actions", None) or {}).values()
        for action in actions or []
        if len(action) > 0
    }


def _collection_names(hand: Any) -> set[str]:
    names = {str(name) for name in (getattr(hand, "collectees", None) or {})}
    names |= {str(row[0]) for row in getattr(hand, "collected", None) or [] if len(row) > 0}
    names |= {str(name) for name in getattr(getattr(hand, "pot", None), "returned", None) or {}}
    return names


def _seat_problems(hand: Any) -> list[str]:
    problems: list[str] = []
    seated = _seated_players(hand)
    if not seated:
        return ["the hand has no seated players"]
    seats: list[int] = []
    names: list[str] = []
    for player in seated:
        names.append(str(player[1]))
        try:
            seats.append(int(player[0]))
        except (TypeError, ValueError):
            problems.append(f"seat {player[0]!r} is not a stable integer identifier")
    if len(set(seats)) != len(seats):
        problems.append("seat numbers are not unique")
    if len(set(names)) != len(names):
        problems.append("player names are not unique")
    known = set(names)
    for label, referenced in (
        ("an action", _action_names(hand)),
        ("a collection", _collection_names(hand)),
        ("a showdown", {str(name) for name in getattr(hand, "shown", None) or set()}),
    ):
        unknown = sorted(set(referenced) - known)
        if unknown:
            problems.append(f"{label} names an unseated player: {', '.join(unknown)}")
    return problems


def _street_problems(hand: Any) -> list[str]:
    problems: list[str] = []
    streets = list(getattr(hand, "allStreets", None) or getattr(hand, "actionStreets", None) or [])
    if not streets:
        problems.append("the hand has no streets")
    for street in streets:
        if _NUMBERED_STREET.match(str(street)):
            problems.append(f"multi-board street {street!r}: its visibility is not modeled")
            break
    if getattr(hand, "runItTimes", 0):
        problems.append("run-it-twice boards are not modeled")
    return problems


def _is_card_pair(held: Any) -> TypeGuard[tuple[Any, Any]]:
    """Whether a hole-card entry is a (visible, down) pair of card lists."""
    if not isinstance(held, (list, tuple)) or len(held) != 2:
        return False
    return all(isinstance(side, (list, tuple)) and all(isinstance(card, str) for card in side) for side in held)


def _known_hole_cards(hand: Any, name: str) -> bool:
    holecards = getattr(hand, "holecards", None) or {}
    for players in holecards.values():
        held = players.get(name) if isinstance(players, Mapping) else None
        if _is_card_pair(held) and any(str(card) not in UNKNOWN_CARDS for side in held for card in side):
            return True
    return False


def _holecard_problems(hand: Any, base: Any, options: ExportOptions) -> list[str]:
    problems: list[str] = []
    for street, players in (getattr(hand, "holecards", None) or {}).items():
        if not isinstance(players, Mapping):
            problems.append(f"hole cards on {street!r} are not a per-player mapping")
            continue
        for name, held in players.items():
            if not _is_card_pair(held):
                problems.append(f"the hole cards of {name!r} on {street!r} have no establishable visibility")
    if base == "draw" and options.results:
        # A draw history records discards and draws, not a final holding; the
        # tabled cards of a showdown cannot be derived without guessing.
        hero = str(getattr(hand, "hero", "") or "")
        for name in sorted({str(n) for n in getattr(hand, "shown", None) or set()} - {hero}):
            if _known_hole_cards(hand, name):
                problems.append("draw showdown holdings are not modeled")
                break
    return problems


def _amount_problem(raw: Any, word: str) -> str | None:
    try:
        if word in ("raises", "completes"):
            Decimal(str(raw[2]))
            Decimal(str(raw[3]))
            Decimal(str(raw[4]))
        elif word in _MONEY_WORDS:
            Decimal(str(raw[2]))
        else:
            return None
    except (IndexError, InvalidOperation, TypeError, ValueError):
        return f"action {word!r} by {raw[0]!r} has no readable amount"
    return None


def _action_problems(hand: Any) -> list[str]:
    problems: list[str] = []
    for street, actions in (getattr(hand, "actions", None) or {}).items():
        for raw in actions or []:
            if len(raw) < 2:
                problems.append(f"an action on {street!r} has no word")
                continue
            word = str(raw[1])
            if word not in KNOWN_ACTIONS:
                problems.append(f"unsupported action word {word!r} on {street!r}")
                continue
            problem = _amount_problem(raw, word)
            if problem:
                problems.append(problem)
    return problems


def _visibility_problems(hand: Any, options: ExportOptions) -> list[str]:
    """Every reason the export cannot vouch for this hand's visibility."""
    gametype = getattr(hand, "gametype", None)
    if not isinstance(gametype, Mapping):
        return ["the hand has no game mapping"]
    problems: list[str] = []
    base = gametype.get("base")
    if base not in SUPPORTED_BASES:
        problems.append(f"unsupported game base {base!r}: its card visibility rules are not modeled")
    for key in ("category", "limitType"):
        if not isinstance(gametype.get(key), str) or not gametype.get(key):
            problems.append(f"the game mapping has no public {key}")
    problems += _seat_problems(hand)
    problems += _street_problems(hand)
    problems += _holecard_problems(hand, base, options)
    problems += _action_problems(hand)
    if getattr(hand, "cashOutAmounts", None):
        problems.append("cash-out hands are not modeled")
    if getattr(hand, "splashWinnings", None):
        problems.append("splash-pot winnings are not modeled")
    return problems


# -- the builder ----------------------------------------------------------------


class _Builder:  # pylint: disable=too-many-instance-attributes  # one builder record per allowlisted field
    """Reads a hand field by field and keeps only the allowlisted public facts."""

    def __init__(self, hand: Any, options: ExportOptions) -> None:
        self.hand = hand
        self.options = options
        self.gametype = hand.gametype
        self.base = str(self.gametype.get("base"))
        self.seated = sorted(_seated_players(hand), key=lambda player: int(player[0]))
        self.seat_of = {str(player[1]): int(player[0]) for player in self.seated}
        self.hero = str(getattr(hand, "hero", "") or "")
        self.hero_seat = self.seat_of.get(self.hero)
        self.aliases = self._aliases()
        self.positions = self._positions()
        self.chips = self._plays_for_chips()
        self.table_size = self._table_size()
        self._hero_revealed: set[str] = set()

    def _aliases(self) -> dict[int, str]:
        """Display aliases, deterministic in ascending seat order.

        Numbered by seat, not by action order, so a seat keeps its alias
        however the hand plays and whatever the button position is.
        """
        aliases: dict[int, str] = {}
        villain = 0
        for player in self.seated:
            seat = int(player[0])
            if seat == self.hero_seat:
                aliases[seat] = "Hero"
            else:
                villain += 1
                aliases[seat] = f"Villain {villain}"
        return aliases

    def _action_order(self) -> list[int]:
        seats = [int(player[0]) for player in self.seated]
        button = getattr(self.hand, "buttonpos", 0)
        if self.base == "stud" or not button:
            return seats
        after = [seat for seat in seats if seat > int(button)]
        return after + [seat for seat in seats if seat <= int(button)]

    def _positions(self) -> dict[int, str]:
        """Position labels, ported from #400's renderer, keyed by seat."""
        if self.base == "stud" or not getattr(self.hand, "buttonpos", 0):
            return {}
        order = self._action_order()
        if not order or order[-1] != int(self.hand.buttonpos):
            return {}
        count = len(order)
        if count < 2:
            return {}
        if count == 2:
            # Heads-up the button posts the small blind and acts first preflop.
            return {order[-1]: "BTN", order[0]: "BB"}
        middle_count = count - 3
        late = list(_LATE_POSITIONS[len(_LATE_POSITIONS) - min(middle_count, len(_LATE_POSITIONS)) :])
        early_count = middle_count - len(late)
        early = [*_EARLY_POSITIONS, *(f"MP{i}" for i in range(1, early_count))][:early_count]
        labels = ["SB", "BB", *early, *late, "BTN"]
        return dict(zip(order, labels, strict=True))

    def _plays_for_chips(self) -> bool:
        return (
            self.gametype.get("type") == "tour"
            or self.gametype.get("currency") in ("play", "T$")
            or not getattr(self.hand, "sym", "")
        )

    def _table_size(self) -> int | None:
        # A hand rebuilt from the database carries a placeholder table size and
        # no history text; only a parsed hand states its size (the #400 rule).
        maxseats = getattr(self.hand, "maxseats", None)
        if maxseats and getattr(self.hand, "handText", None):
            try:
                return int(maxseats)
            except (TypeError, ValueError):
                return None
        return None

    def money(self, amount: Any) -> str:
        value = Decimal(str(amount))
        if self.chips:
            if value == value.to_integral_value():
                return f"{int(value):,}"
            return f"{value:,.2f}"
        return f"{getattr(self.hand, 'sym', '')}{value:,.2f}"

    def stakes(self) -> str:
        # Fixed-limit games are sold by their bet sizes, not their blinds (the
        # #400 rule); the big blind actually posted decides, as big_blind reads it.
        if self.gametype.get("limitType") == "fl":
            small = big_blind(self.hand) if self.base != "stud" else Decimal(str(self.hand.bb))
            return f"{self.money(small)}/{self.money(small * 2)}"
        return f"{self.money(self.hand.sb)}/{self.money(self.hand.bb)}"

    def _title(self) -> str:
        limit = _LIMIT_NAMES.get(str(self.gametype.get("limitType", "")), "")
        name = f"{limit} {game_name(str(self.gametype.get('category', '')))}".strip()
        if self.table_size:
            name += f" {self.table_size}-max"
        if self.gametype.get("type") == "tour":
            name += " tournament"
        return f"{name} - {self.stakes()}"

    def build(self) -> PublicHandView:
        return PublicHandView(
            version=EXPORT_VIEW_VERSION,
            title=self._title(),
            category=str(self.gametype.get("category", "")),
            limit=str(self.gametype.get("limitType", "")),
            table_size=self.table_size,
            tournament=self.gametype.get("type") == "tour",
            chips=self.chips,
            symbol=str(getattr(self.hand, "sym", "") or ""),
            seats=self._seats(),
            streets=self._streets(),
            showdown=self._showdown(),
            returned=self._returned(),
            winnings=self._winnings(),
            total_pot=self._total_pot(),
        )

    def _seats(self) -> tuple[ExportSeat, ...]:
        seats = []
        for player in self.seated:
            seat = int(player[0])
            stack = player[2] if len(player) > 2 else None
            seats.append(
                ExportSeat(
                    seat=seat,
                    alias=self.aliases[seat],
                    position=self.positions.get(seat),
                    stack=Decimal(str(stack)) if stack is not None else None,
                ),
            )
        return tuple(seats)

    @staticmethod
    def _known(cards: Any) -> tuple[str, ...]:
        return tuple(str(card) for card in cards or [] if str(card) and str(card) not in UNKNOWN_CARDS)

    def _board(self, street: str) -> tuple[str, ...]:
        cards = (getattr(self.hand, "board", None) or {}).get(street, []) or []
        return self._known(cards)

    @staticmethod
    def _paid(raw: Any) -> Decimal:
        """The chips an action put in the pot, as #400's renderer counts them."""
        word = str(raw[1])
        if word in ("raises", "completes"):
            return Decimal(str(raw[2])) + Decimal(str(raw[4]))
        if word in ("calls", "bets", "bringin", "ante") or word in _BLIND_VERBS:
            return Decimal(str(raw[2]))
        return Decimal(0)

    @staticmethod
    def _pot_at(running: Decimal, total: Any) -> Decimal:
        # An uncalled bet only goes back once nobody can put in more money, so
        # the running total is capped at the final pot (#400 rule).
        if total is None:
            return running
        return min(running, Decimal(str(total)))

    def _amount(self, raw: Any, word: str) -> Decimal | None:
        if word in ("raises", "completes"):
            return Decimal(str(raw[3])) if len(raw) > 3 else None
        if word in _MONEY_WORDS:
            return Decimal(str(raw[2])) if len(raw) > 2 else None
        return None

    def _action(self, raw: Any) -> ExportAction:
        name = str(raw[0])
        word = str(raw[1])
        all_in = len(raw) >= 4 and word not in ("discards", "stands pat") and raw[-1] is True
        cards: tuple[str, ...] = ()
        if word == "discards" and name == self.hero and self.options.hero_cards and len(raw) > 3 and raw[3]:
            recorded = raw[3]
            cards = self._known(recorded.split() if isinstance(recorded, str) else recorded)
        return ExportAction(
            seat=self.seat_of[name],
            word=word,
            amount=self._amount(raw, word),
            all_in=all_in,
            cards=cards,
        )

    def _streets(self) -> tuple[ExportStreet, ...]:
        hand = self.hand
        streets = []
        running = Decimal(str(getattr(getattr(hand, "pot", None), "stp", 0) or 0))
        total = getattr(hand, "totalpot", None)
        all_streets = list(getattr(hand, "allStreets", None) or getattr(hand, "actionStreets", None) or [])
        for index, street in enumerate(all_streets):
            pot = None if index == 0 else self._pot_at(running, total)
            actions = []
            for raw in hand.actions.get(street, []) or []:
                if str(raw[1]) in SKIPPED_ACTIONS:
                    continue
                actions.append(self._action(raw))
                running += self._paid(raw)
            streets.append(
                ExportStreet(
                    street=str(street),
                    board=self._board(str(street)),
                    pot=pot,
                    actions=tuple(actions),
                    reveals=self._street_reveals(str(street)),
                ),
            )
        return tuple(streets)

    def _face_up_cards(self, street: str) -> int:
        """Face-up cards a stud street deals, from the canonical down slots (#1013).

        ``replay_down_cards.down_card_slots`` is the replayer's own model of
        which of a stud player's cards are dealt face down: slot 0 only in
        five-card stud, slots 0, 1 and 6 in seven-card stud. Five-card stud
        therefore deals one face-up card on every hole street -- FIFTH
        included (``StudHand.addShownCards`` files that final card in the open
        slot) -- while seven-card stud deals one on THIRD..SIXTH and none on
        the SEVENTH, which is dealt face down.
        """
        slots = down_card_slots(self.base, str(self.gametype.get("category", "")))
        if slots == FIVE_CARD_DOWN_SLOTS:
            return 1 if street in ("SECOND", "THIRD", "FOURTH", "FIFTH") else 0
        if slots == SEVEN_CARD_DOWN_SLOTS:
            return 1 if street in ("THIRD", "FOURTH", "FIFTH", "SIXTH") else 0
        return 0

    def _street_reveals(self, street: str) -> tuple[ExportReveal, ...]:
        hole_streets = list(getattr(self.hand, "holeStreets", None) or [])
        if street not in hole_streets:
            return ()
        reveals = []
        for player in self.seated:
            name = str(player[1])
            seat = int(player[0])
            held = (getattr(self.hand, "holecards", None) or {}).get(street, {}).get(name)
            if not held:
                continue
            visible, down = held[0], held[1]
            if seat == self.hero_seat:
                if self.options.hero_cards:
                    cards = self._hero_new_cards(visible, down)
                    if cards:
                        reveals.append(ExportReveal(seat=seat, kind=REVEAL_HOLE, cards=cards))
            elif self.base == "stud":
                up = self._known(visible)
                count = self._face_up_cards(street)
                if up and count:
                    # Deal order records a street's down cards first, so the
                    # face-up cards are the last ones recorded: a parser that
                    # files a down card in the open slot beside the up card
                    # (iPoker does this for every non-hero) cannot leak it,
                    # and a street dealt entirely face down contributes
                    # nothing even when a parser marks a card visible there.
                    reveals.append(ExportReveal(seat=seat, kind=REVEAL_UPCARD, cards=up[-count:]))
        return tuple(reveals)

    def _hero_new_cards(self, visible: Any, down: Any) -> tuple[str, ...]:
        """The hero's own cards on this street, minus the ones already shown."""
        cards = []
        for card in (*self._known(down), *self._known(visible)):
            if card not in self._hero_revealed:
                self._hero_revealed.add(card)
                cards.append(card)
        return tuple(cards)

    def _all_known_cards(self, name: str) -> tuple[str, ...]:
        """Every card the hand records for *name*, deduplicated, in deal order."""
        seen: set[str] = set()
        cards: list[str] = []
        holecards = getattr(self.hand, "holecards", None) or {}
        for street in list(getattr(self.hand, "holeStreets", None) or []):
            held = holecards.get(street, {}).get(name)
            if not held:
                continue
            for card in (*self._known(held[1]), *self._known(held[0])):
                if card not in seen:
                    seen.add(card)
                    cards.append(card)
        return tuple(cards)

    def _showdown(self) -> tuple[ExportReveal, ...]:
        # Only tabled (shown) cards are public; mucked cards never are. The
        # hero's own cards come from the hero_cards toggle alone.
        if not self.options.results:
            return ()
        shown = {str(name) for name in getattr(self.hand, "shown", None) or set()}
        reveals = []
        for player in self.seated:
            name = str(player[1])
            seat = int(player[0])
            if name not in shown or seat == self.hero_seat:
                continue
            cards = self._all_known_cards(name)
            if cards:
                reveals.append(ExportReveal(seat=seat, kind=REVEAL_SHOWDOWN, cards=cards))
        return tuple(reveals)

    def _returned(self) -> tuple[tuple[int, Decimal], ...]:
        if not self.options.results:
            return ()
        returned = getattr(getattr(self.hand, "pot", None), "returned", None) or {}
        rows = [
            (self.seat_of[str(name)], Decimal(str(amount)))
            for name, amount in returned.items()
            if Decimal(str(amount)) > 0
        ]
        return tuple(sorted(rows, key=lambda row: row[0]))

    def _winnings(self) -> tuple[tuple[int, Decimal], ...]:
        """What each seat won from the pot, keyed by the stable seat id."""
        if not self.options.results:
            return ()
        totals: dict[str, Decimal] = {}
        collectees = getattr(self.hand, "collectees", None) or {}
        if collectees:
            for name, amount in collectees.items():
                totals[str(name)] = Decimal(str(amount))
        else:
            for name, amount in getattr(self.hand, "collected", None) or []:
                totals[str(name)] = totals.get(str(name), Decimal(0)) + Decimal(str(amount))
        rows = [(self.seat_of[name], amount) for name, amount in totals.items() if amount > 0]
        return tuple(sorted(rows, key=lambda row: row[0]))

    def _total_pot(self) -> Decimal | None:
        total = getattr(self.hand, "totalpot", None)
        if not self.options.results or total is None:
            return None
        return Decimal(str(total))


def build_export_view(hand: Any, options: ExportOptions | None = None) -> PublicHandView:
    """The allowlisted public view of *hand*; refuses what it cannot vouch for.

    Raises :class:`ExportRefused` -- fail closed, with every reason -- when a
    visibility rule of the hand is not modeled. Neither the hand nor any local
    preference is mutated.
    """
    options = options or ExportOptions()
    problems = _visibility_problems(hand, options)
    if problems:
        raise ExportRefused(problems)
    return _Builder(hand, options).build()


# -- encoders: they take the view, never the hand --------------------------------


def _require_view(view: Any) -> PublicHandView:
    if not isinstance(view, PublicHandView):
        msg = f"encoders take a PublicHandView, not {type(view).__name__}: build it with build_export_view()"
        raise TypeError(msg)
    return view


def _money(view: PublicHandView, amount: Decimal) -> str:
    if view.chips:
        if amount == amount.to_integral_value():
            return f"{int(amount):,}"
        return f"{amount:,.2f}"
    return f"{view.symbol}{amount:,.2f}"


def _aliases(view: PublicHandView) -> dict[int, str]:
    return {seat.seat: seat.alias for seat in view.seats}


def _seat_line(view: PublicHandView, seat: ExportSeat, aliases: Mapping[int, str]) -> str:
    parts = []
    if seat.position:
        parts.append(seat.position)
    if seat.stack is not None:
        parts.append(_money(view, seat.stack))
    return f"{aliases[seat.seat]}: {' - '.join(parts)}" if parts else aliases[seat.seat]


def _street_heading(view: PublicHandView, street: ExportStreet, previous: list[str]) -> str:
    heading = _STREET_TITLES.get(street.street, street.street.capitalize())
    groups = []
    if previous:
        groups.append(f"[{' '.join(previous)}]")
    if street.board:
        groups.append(f"[{' '.join(street.board)}]")
    if groups:
        heading += " " + " ".join(groups)
    if street.pot is not None:
        heading += f" - Pot {_money(view, street.pot)}"
    return heading


def _all_in(action: ExportAction) -> str:
    return " (all-in)" if action.all_in else ""


def _action_line(view: PublicHandView, aliases: Mapping[int, str], action: ExportAction) -> str:
    who = aliases[action.seat]
    word = action.word
    amount = action.amount if action.amount is not None else Decimal(0)
    if word in ("folds", "checks"):
        text = f"{who} {word}"
    elif word == "stands pat":
        text = f"{who} stands pat"
    elif word == "discards":
        count = int(amount)
        text = f"{who} discards {count} {'card' if count == 1 else 'cards'}"
        if action.cards:
            text += f" [{' '.join(action.cards)}]"
    elif word in ("raises", "completes"):
        verb = "raises to" if word == "raises" else "completes to"
        text = f"{who} {verb} {_money(view, amount)}{_all_in(action)}"
    elif word == "bringin":
        text = f"{who} brings in for {_money(view, amount)}{_all_in(action)}"
    elif word in ("calls", "bets"):
        text = f"{who} {word} {_money(view, amount)}{_all_in(action)}"
    else:
        verb = _BLIND_VERBS.get(word, word)
        stake = f" {_money(view, amount)}" if action.amount is not None else ""
        text = f"{who} {verb}{stake}{_all_in(action)}"
    return text


def _action_lines(view: PublicHandView, aliases: Mapping[int, str], street: ExportStreet) -> list[str]:
    """Action lines, with a run of folds collapsed into one (#400 rule)."""
    lines: list[str] = []
    run: list[str] = []

    def flush() -> None:
        if len(run) == 1:
            lines.append(f"{run[0]} folds")
        elif run:
            lines.append(f"{', '.join(run[:-1])} and {run[-1]} fold")
        run.clear()

    for action in street.actions:
        if action.word == "folds":
            run.append(aliases[action.seat])
            continue
        flush()
        lines.append(_action_line(view, aliases, action))
    flush()
    return lines


def _summary_lines(view: PublicHandView, aliases: Mapping[int, str]) -> list[str]:
    lines = []
    for seat, amount in view.returned:
        lines.append(f"Uncalled {_money(view, amount)} returned to {aliases[seat]}")
    for reveal in view.showdown:
        lines.append(f"{aliases[reveal.seat]} shows [{' '.join(reveal.cards)}]")
    for seat, amount in view.winnings:
        lines.append(f"{aliases[seat]} wins {_money(view, amount)}")
    if view.total_pot is not None:
        lines.append(f"Total pot {_money(view, view.total_pot)}")
    return lines


def _body_lines(view: PublicHandView, aliases: Mapping[int, str]) -> list[str]:
    """The streets of the view as (blank, heading, lines) groups, in order."""
    out: list[str] = []
    previous: list[str] = []
    for street in view.streets:
        out.append("")
        out.append(_street_heading(view, street, previous))
        out.extend(f"{aliases[reveal.seat]} [{' '.join(reveal.cards)}]" for reveal in street.reveals)
        out.extend(_action_lines(view, aliases, street))
        previous.extend(street.board)
    return out


def _format_text(view: PublicHandView) -> str:
    aliases = _aliases(view)
    out = [view.title, ""]
    out.extend(_seat_line(view, seat, aliases) for seat in view.seats)
    out.extend(_body_lines(view, aliases))
    summary = _summary_lines(view, aliases)
    if summary:
        out += ["", "Summary", *summary]
    return "\n".join(out) + "\n"


def _format_markdown(view: PublicHandView) -> str:
    aliases = _aliases(view)
    out = [f"**{view.title}**", ""]
    out.extend(f"- {_seat_line(view, seat, aliases)}" for seat in view.seats)
    previous: list[str] = []
    for street in view.streets:
        out += ["", f"**{_street_heading(view, street, previous)}**"]
        out.extend(f"- {aliases[reveal.seat]} [{' '.join(reveal.cards)}]" for reveal in street.reveals)
        out.extend(f"- {line}" for line in _action_lines(view, aliases, street))
        previous.extend(street.board)
    summary = _summary_lines(view, aliases)
    if summary:
        out += ["", "**Summary**"]
        out.extend(f"- {line}" for line in summary)
    return "\n".join(out) + "\n"


def _format_bbcode(view: PublicHandView) -> str:
    aliases = _aliases(view)
    out = [f"[b]{view.title}[/b]", ""]
    out.extend(_seat_line(view, seat, aliases) for seat in view.seats)
    out.extend(_body_lines(view, aliases))
    summary = _summary_lines(view, aliases)
    if summary:
        out += ["", "[b]Summary[/b]", *summary]
    return "\n".join(out) + "\n"


_FORMATTERS: Final = {
    "text": _format_text,
    "markdown": _format_markdown,
    "bbcode": _format_bbcode,
}


def render_export(view: PublicHandView, format: str = "text") -> str:  # pylint: disable=redefined-builtin  # the #400 option vocabulary names this field "format"
    """Render the view for a forum reader; a raw hand never reaches an encoder."""
    view = _require_view(view)
    if format not in FORMATS:
        msg = f"Unknown format {format!r}; expected one of {', '.join(FORMATS)}"
        raise ValueError(msg)
    return _FORMATTERS[format](view)


def _decimal_text(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def export_view_to_json(view: PublicHandView) -> str:
    """Serialize the view for a file; only allowlisted fields are written."""
    view = _require_view(view)
    payload = {
        "version": view.version,
        "title": view.title,
        "game": {
            "category": view.category,
            "limit": view.limit,
            "table_size": view.table_size,
            "tournament": view.tournament,
            "chips": view.chips,
            "symbol": view.symbol,
        },
        "seats": [
            {"seat": seat.seat, "alias": seat.alias, "position": seat.position, "stack": _decimal_text(seat.stack)}
            for seat in view.seats
        ],
        "streets": [
            {
                "street": street.street,
                "board": list(street.board),
                "pot": _decimal_text(street.pot),
                "actions": [
                    {
                        "seat": action.seat,
                        "word": action.word,
                        "amount": _decimal_text(action.amount),
                        "all_in": action.all_in,
                        "cards": list(action.cards),
                    }
                    for action in street.actions
                ],
                "reveals": [
                    {"seat": reveal.seat, "kind": reveal.kind, "cards": list(reveal.cards)} for reveal in street.reveals
                ],
            }
            for street in view.streets
        ],
        "showdown": [
            {"seat": reveal.seat, "kind": reveal.kind, "cards": list(reveal.cards)} for reveal in view.showdown
        ],
        "returned": [[seat, _decimal_text(amount)] for seat, amount in view.returned],
        "winnings": [[seat, _decimal_text(amount)] for seat, amount in view.winnings],
        "total_pot": _decimal_text(view.total_pot),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def export_metadata(view: PublicHandView) -> dict[str, str]:
    """The allowlisted metadata of an export file: no name, id, table or time."""
    view = _require_view(view)
    return {
        "exporter": "fpdb-3 replay-share",
        "export-view-version": str(view.version),
        "game": view.category,
        "limit": view.limit,
        "table-size": "" if view.table_size is None else str(view.table_size),
        "kind": "tournament" if view.tournament else "ring",
    }


def _slug(text: str) -> str:
    return _SLUG_NON_ALNUM.sub("-", text.lower()).strip("-")


def suggested_filename(view: PublicHandView, extension: str) -> str:
    """A deterministic file name built only from public game facts.

    No player name, identifier, table or time can reach it: the slug comes
    from the game's category, limit, table size and kind alone.
    """
    view = _require_view(view)
    ext = extension.lstrip(".")
    if not _EXTENSION.fullmatch(ext):
        msg = f"Invalid file extension {extension!r}"
        raise ValueError(msg)
    parts = ["replay", view.limit, view.category]
    if view.table_size:
        parts.append(f"{view.table_size}max")
    if view.tournament:
        parts.append("tournament")
    slug = "-".join(part for part in (_slug(part) for part in parts) if part)
    return f"{slug}.{ext}"
