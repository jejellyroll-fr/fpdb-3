#!/usr/bin/env python3
"""Invent HORSE, HOSE and 8-Game cash sessions for the demo.

``make_demo_extras`` deals the flop games and the tournaments. The rotating
mixed games -- the ones whose whole point is that the game changes under the
player -- also need seven-card stud, razz, stud hi/lo and triple draw, which
are different engines altogether: they have no board, no button and no blinds
(stud), or no board and several draws (triple draw).

What is dealt, in PokerStars hand-history dialect:

* ``HORSE``: Hold'em, Omaha Hi/Lo, Razz, Stud, Stud Hi/Lo -- all fixed limit;
* ``HOSE``: the same without Razz;
* ``8-Game``: 2-7 Triple Draw, Hold'em, Omaha Hi/Lo, Razz, Stud, Stud Hi/Lo,
  then No-Limit Hold'em and Pot-Limit Omaha.

The flop games reuse the engine of ``make_demo_extras`` (fixed limit is one more
betting rule there). Stud and draw are dealt here, by two small engines that
share one fixed-limit betting round: a small bet on the early streets, a big
bet on the late ones, four bets at most. Stacks are deep, so nobody is all-in
and no pot has a side pot -- the same simplification as everywhere else in the
demo generators.

Everything draws from a generator of its own, derived from the seed, so adding
this corpus never moves a card of any other.
"""

from __future__ import annotations

import random
import sys
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import combinations
from pathlib import Path
from typing import Final

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from tools.make_demo_db import (  # noqa: E402  # pylint: disable=wrong-import-position
    HERO,
    HERO_STYLE,
    RANK_VALUE,
    describe,
    hand_rank,
    new_deck,
)
from tools.make_demo_extras import (  # noqa: E402  # pylint: disable=wrong-import-position
    GAME_WORDS,
    MTT_PAID,
    ExtrasReport,
    Hand,
    Rules,
    Seat,
    Tournament,
    TourneySpec,
    _opponents,
    _slug,
    _when,
    _write_tournaments,
    cash_fmt,
    ordinal,
    render_stars,
)

MIXED_HAND_ID: Final = 270_000_000_000
STUD_TOURNEY_HAND_ID: Final = 280_000_000_000
STUD_TOURNEY_ID: Final = 3_970_000_000
SPAN_DAYS: Final = 120
HANDS_PER_GAME: Final = 6
BET_CAP: Final = 4
TABLE_SIZE: Final = 6
STAKES: Final = (10, 20)
"""Small bet and big bet, in cents."""

# The rotations. A game is (kind, name): ``kind`` picks the engine, ``name`` the words in the header.
HORSE: Final = ("holdem", "omaha8", "razz", "stud", "studhl")
HOSE: Final = ("holdem", "omaha8", "stud", "studhl")
EIGHT_GAME: Final = ("draw27", "holdem", "omaha8", "razz", "stud", "studhl", "nlh", "plo")
ROTATIONS: Final = {"HORSE": HORSE, "HOSE": HOSE, "8-Game": EIGHT_GAME}

GAME_TEXT: Final = {
    "razz": "Razz Limit",
    "stud": "7 Card Stud Limit",
    "studhl": "7 Card Stud Hi/Lo Limit",
    "draw27": "Triple Draw 2-7 Lowball Limit",
    "holdem": GAME_WORDS[("holdem", "fl")],
    "omaha8": GAME_WORDS[("omaha8", "fl")],
    "nlh": GAME_WORDS[("holdem", "nl")],
    "plo": GAME_WORDS[("omaha", "pl")],
}
RANK_NAMES: Final = {
    14: "Aces", 13: "Kings", 12: "Queens", 11: "Jacks", 10: "Tens", 9: "Nines",
    8: "Eights", 7: "Sevens", 6: "Sixes", 5: "Fives", 4: "Fours", 3: "Threes", 2: "Twos",
}  # fmt: skip
VALUE_LETTERS: Final = {14: "A", 13: "K", 12: "Q", 11: "J", 10: "T"}
STREET_NAMES: Final = {3: "3rd Street", 4: "4th Street", 5: "5th Street", 6: "6th Street", 7: "the River"}
SUIT_ORDER: Final = {"c": 0, "d": 1, "h": 2, "s": 3}
ORDINALS: Final = {1: "1st", 2: "2nd", 3: "3rd"}


# --------------------------------------------------------------------------
# evaluation
# --------------------------------------------------------------------------


def _value(card: str, *, ace_low: bool) -> int:
    value = RANK_VALUE[card[0]]
    return 1 if ace_low and value == 14 else value


def value_text(values: list[int] | tuple[int, ...]) -> str:
    """``7,5,4,3,A`` -- a low hand, highest card first, with the ace written as an ace."""
    return ",".join("A" if value in {1, 14} else VALUE_LETTERS.get(value, str(value)) for value in values)


def _by_frequency(counts: Counter[int]) -> Callable[[int], tuple[int, int]]:
    """Sort key: the rank that occurs most often first, then the higher rank."""

    def key(value: int) -> tuple[int, int]:
        return counts[value], value

    return key


def razz_key(cards: list[str]) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """The best A-5 low in ``cards``; smaller beats larger. Pairs are what make a low bad."""
    best: tuple[tuple[int, ...], tuple[int, ...]] | None = None
    for five in combinations(cards, 5):
        values = [_value(card, ace_low=True) for card in five]
        counts = Counter(values)
        shape = tuple(sorted(counts.values(), reverse=True))
        ordered = tuple(sorted(values, key=_by_frequency(counts), reverse=True))
        if best is None or (shape, ordered) < best:
            best = (shape, ordered)
    if best is None:
        raise ValueError("no five cards to rank")
    return best


def razz_text(cards: list[str]) -> str:
    """The wording after a razz showdown: ``Lo: 7,5,4,3,A``, or the pair that spoils it."""
    shape, ordered = razz_key(cards)
    if shape == (1, 1, 1, 1, 1):
        return f"Lo: {value_text(ordered)}"
    if shape == (2, 1, 1, 1):
        return f"Lo: a pair of {RANK_NAMES[14 if ordered[0] == 1 else ordered[0]]}"
    return "Lo: " + ("two pair" if shape == (2, 2, 1) else "three of a kind")


def stud_low(cards: list[str]) -> tuple[int, ...] | None:
    """The best eight-or-better low among the five-card hands of ``cards``, or None."""
    best: tuple[int, ...] | None = None
    for five in combinations(cards, 5):
        values = sorted((_value(card, ace_low=True) for card in five), reverse=True)
        if len(set(values)) == 5 and values[0] <= 8 and (best is None or tuple(values) < best):
            best = tuple(values)
    return best


def lowball_key(cards: list[str]) -> tuple[int, ...]:
    """A 2-7 lowball hand; smaller beats larger. The ace is high and straights and flushes hurt."""
    values = sorted((RANK_VALUE[card[0]] for card in cards), reverse=True)
    counts = Counter(values)
    flush = len({card[1] for card in cards}) == 1
    straight = len(counts) == 5 and values[0] - values[4] == 4
    shape = tuple(sorted(counts.values(), reverse=True))
    category = {(1, 1, 1, 1, 1): 0, (2, 1, 1, 1): 1, (2, 2, 1): 2, (3, 1, 1): 3, (3, 2): 6, (4, 1): 7}[shape]
    if straight:
        category = max(category, 4)
    if flush:
        category = max(category, 5) + (3 if straight else 0)
    ordered = sorted(values, key=lambda value: (counts[value], value), reverse=True)
    return (category, *ordered)


def lowball_text(cards: list[str]) -> str:
    key = lowball_key(cards)
    if key[0] == 0:
        return f"Lo: {value_text(key[1:])}"
    return f"Lo: {describe(cards)}"


# --------------------------------------------------------------------------
# the shared fixed-limit table
# --------------------------------------------------------------------------


class LimitTable:  # pylint: disable=too-many-instance-attributes
    """What stud and draw have in common: seats, a pot, events, and a fixed-limit betting round."""

    def __init__(self, rng: random.Random, seats: list[Seat], small_bet: int) -> None:
        self.rng = rng
        self.seats = seats
        self.small_bet = small_bet
        self.events: list[tuple] = []
        self.pot = 0
        self.rake = 0
        self.stage = 0
        """What the summary says a fold happened after: the street (stud) or the draws done (draw)."""
        self.complete_from: int | None = None
        """The bring-in amount while a completion bet is still possible."""
        self.shown: list[Seat] = []
        self.rake_rate = 0.05

    @property
    def live(self) -> list[Seat]:
        return [seat for seat in self.seats if not seat.folded]

    # -- chips -----------------------------------------------------------

    def _commit(self, seat: Seat, target: int) -> int:
        added = min(target - seat.street_bet, seat.stack)
        seat.street_bet += added
        seat.stack -= added
        seat.committed += added
        self.pot += added
        if seat.stack == 0:
            seat.all_in = True
        return added

    def _fold(self, seat: Seat) -> None:
        seat.folded = True
        seat.last_street = self.stage
        self.events.append(("act", seat, "fold", 0, seat.street_bet, False))

    def _return_uncalled(self) -> None:
        bets = sorted((seat.street_bet for seat in self.seats), reverse=True)
        if bets[0] == bets[1]:
            return
        top = next(seat for seat in self.seats if seat.street_bet == bets[0])
        excess = bets[0] - bets[1]
        top.street_bet -= excess
        top.stack += excess
        top.committed -= excess
        self.pot -= excess
        self.events.append(("uncalled", top, excess))

    # -- betting ---------------------------------------------------------

    def _strength(self, seat: Seat) -> float:
        raise NotImplementedError

    def _betting(self, order: list[Seat], current: int, size: int, bets: int) -> bool:
        """One fixed-limit round. ``order`` is who acts, in turn; returns True if more than one player is left."""
        pending = deque(order)
        while pending:
            seat = pending.popleft()
            if seat.folded or seat.all_in:
                continue
            if len(self.live) == 1 or self._nobody_to_bet_against(seat, current):
                break
            verb = self._constrain(seat, self._decide(seat, current, bets), current, size)
            if verb in {"bet", "raise"}:
                current = self._raise(seat, verb, current, size)
                bets += 1
                pending = self._reopen(order, seat, bets)
            elif verb == "fold":
                self._fold(seat)
            else:
                added = self._commit(seat, current)
                self.events.append(("act", seat, verb, added, seat.street_bet, seat.all_in))
        self._return_uncalled()
        return len(self.live) > 1

    def _nobody_to_bet_against(self, seat: Seat, current: int) -> bool:
        """Every other live player is all-in and ``seat`` has matched them: the round is over."""
        others = [other for other in self.live if other is not seat]
        return all(other.all_in for other in others) and seat.street_bet >= current

    def _reopen(self, order: list[Seat], seat: Seat, bets: int) -> deque[Seat]:
        """After a bet or raise everyone else, in turn, gets to answer it."""
        if bets >= BET_CAP:
            self.events.append(("capped",))
        index = order.index(seat)
        return deque(other for other in order[index + 1 :] + order[:index] if not other.folded)

    def _raise_target(self, current: int, size: int) -> int:
        return size if current == self.complete_from else current + size

    def _constrain(self, seat: Seat, verb: str, current: int, size: int) -> str:
        """Keep every pot free of side pots: only a heads-up pot may put a player all-in for less."""
        to_call = current - seat.street_bet
        if verb in {"bet", "raise"} and self._raise_target(current, size) - seat.street_bet > seat.stack:
            verb = "call" if to_call > 0 else "check"
        if verb == "call" and to_call > seat.stack and len(self.live) > 2:
            return "fold"
        return verb

    def _raise(self, seat: Seat, verb: str, current: int, size: int) -> int:
        target = self._raise_target(current, size)
        added = self._commit(seat, target)
        self.events.append(("act", seat, verb, added, target, seat.all_in))
        self.complete_from = None
        return target

    def _decide(self, seat: Seat, current: int, bets: int) -> str:
        """Fold, check, call, bet or raise, from the player's style and how good the hand looks."""
        style = seat.style
        to_call = current - seat.street_bet
        strength = self._strength(seat)
        can_raise = bets < BET_CAP
        if to_call == 0:
            chance = style.aggression * (0.10 + 0.75 * strength)
            if can_raise and self.rng.random() < chance:
                return "bet" if current == 0 else "raise"
            return "check"
        stay = min(0.97, style.vpip * 1.1 + 0.9 * strength - 0.18 - 0.05 * bets)
        if self.rng.random() >= stay:
            return "fold"
        if can_raise and self.rng.random() < style.raise_facing_bet * 3 * strength:
            return "bet" if current == 0 else "raise"
        return "call"

    # -- the end ---------------------------------------------------------

    def _award(self, shares: list[tuple[list[Seat], int, str]], *, rake_ok: bool, rake_cap: int) -> None:
        """Pay out ``shares`` (winners, fraction numerator in halves, label) after the rake."""
        if rake_ok:
            self.rake = min(round(self.pot * self.rake_rate), rake_cap)
        prize = self.pot - self.rake
        for winners, part, label in shares:
            amount = prize if part == 2 else (prize - prize // 2 if label == "hi" else prize // 2)
            each, remainder = divmod(amount, len(winners))
            for index, seat in enumerate(winners):
                won = each + (1 if index < remainder else 0)
                seat.result += won
                seat.stack += won
                self.events.append(("collect", seat, won))


# --------------------------------------------------------------------------
# seven-card stud, razz and stud hi/lo
# --------------------------------------------------------------------------


class StudHand(LimitTable):  # pylint: disable=too-many-instance-attributes
    """Seven-card stud, razz or stud hi/lo: antes, a bring-in, and five betting rounds."""

    def __init__(
        self,
        rng: random.Random,
        kind: str,
        seats: list[Seat],
        small_bet: int,
        *,
        ante: int | None = None,
        bring_in: int | None = None,
    ) -> None:
        super().__init__(rng, seats, small_bet)
        self.kind = kind
        self.ante = ante if ante is not None else max(1, round(small_bet * 0.2))
        self.bring_in = bring_in if bring_in is not None else small_bet // 2
        self.rake_cap = small_bet * 5

    def play(self, deck: list[str]) -> None:
        for seat in self.seats:
            paid = self._commit(seat, self.ante)
            seat.street_bet = 0  # an ante is dead money
            self.events.append(("post", seat, "ante", paid, seat.all_in))
        for seat in self.seats:
            seat.cards = [deck.pop(), deck.pop(), deck.pop()]
        self.stage = 3
        self.events.append(("stage", "3rd STREET"))
        self.events += [
            ("deal", seat, seat.cards[:3] if seat.name == HERO else seat.cards[2:3], None) for seat in self.seats
        ]
        alive = self._third_street()
        for street in (4, 5, 6, 7):
            if not alive:
                break
            self.stage = street
            self._deal_street(deck, street)
            alive = self._street(street)
        self._conclude()

    def _third_street(self) -> bool:
        door = {seat: seat.cards[2] for seat in self.seats}
        bringer = self._bring_in_seat(door)
        paid = self._commit(bringer, self.bring_in)
        self.events.append(("bring", bringer, paid, bringer.all_in))
        self.complete_from = paid
        index = self.seats.index(bringer)
        order = self.seats[index + 1 :] + self.seats[:index] + [bringer]
        return self._betting(order, paid, self.small_bet, 0)

    def _bring_in_seat(self, door: dict[Seat, str]) -> Seat:
        """Stud: the lowest door card brings it in. Razz: the highest. Clubs are lowest, spades highest."""
        if self.kind == "razz":
            return max(self.seats, key=lambda seat: (_value(door[seat], ace_low=True), SUIT_ORDER[door[seat][1]]))
        return min(self.seats, key=lambda seat: (RANK_VALUE[door[seat][0]], SUIT_ORDER[door[seat][1]]))

    def _deal_street(self, deck: list[str], street: int) -> None:
        self.events.append(("stage", "RIVER" if street == 7 else f"{street}th STREET"))
        for seat in self.live:
            before = len(seat.cards)
            seat.cards.append(deck.pop())
            if street == 7 and seat.name != HERO:
                continue  # the seventh card is dealt face down
            shown_before = seat.cards[2 : min(before, 6)] if seat.name != HERO else seat.cards[:before]
            self.events.append(("deal", seat, shown_before, seat.cards[before:]))

    def _street(self, street: int) -> bool:
        for seat in self.seats:
            seat.street_bet = 0
        self.complete_from = None
        order = self._acting_order()
        size = self.small_bet if street == 4 else self.small_bet * 2
        return self._betting(order, 0, size, 0)

    def _acting_order(self) -> list[Seat]:
        """Best showing hand first: the highest in stud, the lowest in razz."""
        live = self.live
        first = min(live, key=self._board_key)
        index = live.index(first)
        return live[index:] + live[:index]

    def _board_key(self, seat: Seat) -> tuple:
        up = seat.cards[2:6]
        counts = Counter(RANK_VALUE[card[0]] for card in up)
        if self.kind == "razz":
            values = sorted((_value(card, ace_low=True) for card in up), reverse=True)
            return (max(counts.values()), values)
        grouped = sorted(counts.items(), key=lambda item: (item[1], item[0]), reverse=True)
        return tuple((-count, -value) for value, count in grouped)

    def _strength(self, seat: Seat) -> float:
        cards = seat.cards
        high = self._high_strength(cards)
        low = self._low_strength(cards)
        if self.kind == "razz":
            return low
        return max(high, low * 0.9) if self.kind == "studhl" else high

    @staticmethod
    def _high_strength(cards: list[str]) -> float:
        counts = Counter(card[0] for card in cards)
        top = max(counts.values())
        pairs = sum(1 for count in counts.values() if count >= 2)
        category = hand_rank(cards)[0] if len(cards) >= 5 else (3 if top == 3 else 1 if top == 2 else 0)
        best = max(RANK_VALUE[card[0]] for card in cards)
        suited = max(Counter(card[1] for card in cards).values())
        return min(1.0, 0.18 + 0.16 * category + 0.05 * pairs + best / 56 + 0.04 * max(0, suited - 2))

    @staticmethod
    def _low_strength(cards: list[str]) -> float:
        values = [_value(card, ace_low=True) for card in cards]
        low_distinct = len({value for value in values if value <= 8})
        pairs = len(values) - len(set(values))
        return max(0.0, min(1.0, 0.12 + 0.17 * low_distinct - 0.12 * pairs))

    def _conclude(self) -> None:
        live = self.live
        if len(live) == 1:
            self._award([(live, 2, "hi")], rake_ok=self.stage > 3, rake_cap=self.rake_cap)
            return
        self.shown = list(live)
        shares = self._stud_shares(live)
        self._award(shares, rake_ok=True, rake_cap=self.rake_cap)

    def _stud_shares(self, live: list[Seat]) -> list[tuple[list[Seat], int, str]]:
        if self.kind == "razz":
            keys = {seat: razz_key(seat.cards) for seat in live}
            best = min(keys.values())
            return [([seat for seat in live if keys[seat] == best], 2, "lo")]
        ranks = {seat: hand_rank(seat.cards) for seat in live}
        top = max(ranks.values())
        high = [seat for seat in live if ranks[seat] == top]
        if self.kind == "stud":
            return [(high, 2, "hi")]
        lows = {seat: stud_low(seat.cards) for seat in live}
        qualified = {seat: low for seat, low in lows.items() if low is not None}
        if not qualified:
            return [(high, 2, "hi")]
        best_low = min(qualified.values())
        return [(high, 1, "hi"), ([seat for seat in qualified if qualified[seat] == best_low], 1, "lo")]

    def describe(self, seat: Seat) -> str:
        if self.kind == "razz":
            return razz_text(seat.cards)
        high = f"HI: {describe(seat.cards)}"
        if self.kind == "stud":
            return describe(seat.cards)
        low = stud_low(seat.cards)
        return f"{high}; LO: {value_text(low)}" if low else high

    @property
    def no_low(self) -> bool:
        return self.kind == "studhl" and bool(self.shown) and all(stud_low(seat.cards) is None for seat in self.shown)


# --------------------------------------------------------------------------
# triple draw 2-7
# --------------------------------------------------------------------------


class DrawHand(LimitTable):  # pylint: disable=too-many-instance-attributes
    """2-7 Triple Draw: blinds, five cards, and three draws with a betting round after each."""

    def __init__(self, rng: random.Random, seats: list[Seat], small_bet: int, button: int) -> None:
        super().__init__(rng, seats, small_bet)
        self.button = button
        # heads-up the button posts the small blind
        offset = 0 if len(seats) == 2 else 1
        self.sb_seat = seats[(button + offset) % len(seats)]
        self.bb_seat = seats[(button + offset + 1) % len(seats)]
        self.discarded: list[str] = []
        self.rake_cap = small_bet * 5

    def play(self, deck: list[str]) -> None:
        blind = self.small_bet
        paid = self._commit(self.sb_seat, blind // 2)
        self.events.append(("post", self.sb_seat, "sb", paid, self.sb_seat.all_in))
        paid = self._commit(self.bb_seat, blind)
        self.events.append(("post", self.bb_seat, "bb", paid, self.bb_seat.all_in))
        for seat in self.seats:
            seat.cards = [deck.pop() for _ in range(5)]
        self.events.append(("stage", "DEALING HANDS"))
        hero = next((seat for seat in self.seats if seat.name == HERO), None)
        if hero:
            self.events.append(("deal", hero, hero.cards[:], None))
        first = (self.button + (0 if len(self.seats) == 2 else 3)) % len(self.seats)  # heads-up: the button opens
        order = self.seats[first:] + self.seats[:first]
        alive = self._betting(order, blind, self.small_bet, 1)
        for draw in (1, 2, 3):
            if not alive:
                break
            self.stage = draw
            self._draw(deck, draw)
            size = self.small_bet if draw == 1 else self.small_bet * 2
            alive = self._after_draw(size)
        self._conclude()

    def _after_draw(self, size: int) -> bool:
        for seat in self.seats:
            seat.street_bet = 0
        start = (self.button + 1) % len(self.seats)
        order = self.seats[start:] + self.seats[:start]
        return self._betting(order, 0, size, 0)

    def _draw(self, deck: list[str], draw: int) -> None:
        self.events.append(("stage", ("FIRST", "SECOND", "THIRD")[draw - 1] + " DRAW"))
        start = (self.button + 1) % len(self.seats)
        for seat in self.seats[start:] + self.seats[:start]:
            if seat.folded:
                continue
            keep = self._keep(seat)
            thrown = [card for card in seat.cards if card not in keep]
            if not thrown:
                self.events.append(("pat", seat))
                continue
            if len(deck) < len(thrown):  # the stub is used up: the discards are shuffled back in
                self.rng.shuffle(self.discarded)
                deck.extend(self.discarded)
                self.discarded = []
            new = [deck.pop() for _ in thrown]
            self.discarded += thrown
            seat.cards = [*keep, *new]
            self.events.append(("discard", seat, thrown, keep, new))

    @staticmethod
    def _keep(seat: Seat) -> list[str]:
        """Keep the distinct low cards (nine or lower) and throw back the rest."""
        keep: list[str] = []
        seen: set[int] = set()
        for card in sorted(seat.cards, key=lambda c: RANK_VALUE[c[0]]):
            value = RANK_VALUE[card[0]]
            if value <= 9 and value not in seen:
                keep.append(card)
                seen.add(value)
        return keep

    def _strength(self, seat: Seat) -> float:
        key = lowball_key(seat.cards)
        if key[0] > 0:
            return 0.12 if key[0] == 1 else 0.05
        return max(0.0, min(1.0, (14 - key[1]) / 9))

    def _conclude(self) -> None:
        live = self.live
        if len(live) == 1:
            self._award([(live, 2, "lo")], rake_ok=self.stage > 0, rake_cap=self.rake_cap)
            return
        self.shown = list(live)
        keys = {seat: lowball_key(seat.cards) for seat in live}
        best = min(keys.values())
        winners = [seat for seat in live if keys[seat] == best]
        self._award([(winners, 2, "lo")], rake_ok=True, rake_cap=self.rake_cap)

    def describe(self, seat: Seat) -> str:
        return lowball_text(seat.cards)


# --------------------------------------------------------------------------
# rendering
# --------------------------------------------------------------------------


def _act_text(event: tuple, fmt: Callable[[int], str]) -> str:
    seat, verb, added, to, all_in = event[1:6]
    if verb in {"fold", "check"}:
        return f"{seat.name}: {verb}s"
    suffix = " and is all-in" if all_in else ""
    if verb == "raise":
        return f"{seat.name}: raises {fmt(to - _previous(event))} to {fmt(to)}{suffix}"
    return f"{seat.name}: {verb}s {fmt(added)}{suffix}"


def _previous(event: tuple) -> int:
    """What a raise is measured from: filled in by :func:`_annotate`."""
    return event[6] if len(event) > 6 else 0


def _annotate(events: list[tuple]) -> list[tuple]:
    """Attach, to each raise, the bet it raised, so the line can say ``raises X to Y``."""
    out: list[tuple] = []
    current = 0
    for event in events:
        kind = event[0]
        if kind == "stage" and event[1] != "DEALING HANDS":
            current = 0
        if kind == "post" and event[2] == "bb":
            current = event[3]
        if kind == "bring":
            current = event[2]
        if kind == "act" and event[2] in {"bet", "raise"}:
            event = (*event, current)
            current = event[4]
        out.append(event)
    return out


def _cards(cards: list[str]) -> str:
    return " ".join(cards)


def _post_text(event: tuple, fmt: Callable[[int], str]) -> list[str]:
    word = {"ante": "the ante", "sb": "small blind", "bb": "big blind"}[event[2]]
    return [f"{event[1].name}: posts {word} {fmt(event[3])}{' and is all-in' if event[4] else ''}"]


def _bring_text(event: tuple, fmt: Callable[[int], str]) -> list[str]:
    return [f"{event[1].name}: brings in for {fmt(event[2])}{' and is all-in' if event[3] else ''}"]


_EVENT_TEXT: Final[dict[str, Callable[[tuple, Callable[[int], str]], list[str]]]] = {
    "post": _post_text,
    "bring": _bring_text,
    "act": lambda event, fmt: [_act_text(event, fmt)],
    "capped": lambda _event, _fmt: ["Betting is capped"],
    "uncalled": lambda event, fmt: [f"Uncalled bet ({fmt(event[2])}) returned to {event[1].name}"],
    "stage": lambda event, _fmt: [f"*** {event[1]} ***"],
    "deal": lambda event, _fmt: [_deal_text(event)],
    "pat": lambda event, _fmt: [f"{event[1].name}: stands pat"],
    "discard": lambda event, _fmt: _discard_lines(event),
}


def _event_lines(event: tuple, fmt: Callable[[int], str]) -> list[str]:
    handler = _EVENT_TEXT.get(event[0])
    return handler(event, fmt) if handler else []


def _deal_text(event: tuple) -> str:
    _, seat, shown, new = event
    tail = f" [{_cards(new)}]" if new else ""
    return f"Dealt to {seat.name} [{_cards(shown)}]{tail}"


def _discard_lines(event: tuple) -> list[str]:
    _, seat, thrown, keep, new = event
    count = len(thrown)
    noun = "card" if count == 1 else "cards"
    if seat.name != HERO:
        return [f"{seat.name}: discards {count} {noun}"]
    return [
        f"{seat.name}: discards {count} {noun} [{_cards(thrown)}]",
        f"Dealt to {seat.name} [{_cards(keep)}] [{_cards(new)}]",
    ]


def _showdown_lines(table: LimitTable, fmt: Callable[[int], str]) -> list[str]:
    lines: list[str] = []
    if table.shown:
        lines.append("*** SHOW DOWN ***")
        lines += [f"{seat.name}: shows [{_cards(seat.cards)}] ({table.describe(seat)})" for seat in table.shown]  # type: ignore[attr-defined]
    lines += [f"{event[1].name} collected {fmt(event[2])} from pot" for event in table.events if event[0] == "collect"]
    if getattr(table, "no_low", False):
        lines.append("No low hand qualified")
    return lines


def _fold_text(table: LimitTable, seat: Seat) -> str:
    if isinstance(table, StudHand):
        where = STREET_NAMES[seat.last_street]
        dealt_only = seat.last_street == 3 and seat.committed == table.ante
        return f"folded on {where}" + (" (didn't bet)" if dealt_only else "")
    if seat.last_street == 0:
        return "folded before the Draw" + (" (didn't bet)" if seat.committed == 0 else "")
    return f"folded after the {ORDINALS[seat.last_street]} Draw"


def _summary_line(table: LimitTable, seat: Seat, fmt: Callable[[int], str], labels: list[str]) -> str:
    prefix = f"Seat {seat.seat}: {seat.name}" + "".join(f" ({word})" for word in labels)
    if seat in table.shown:
        detail = table.describe(seat)  # type: ignore[attr-defined]
        if seat.result:
            return f"{prefix} showed [{_cards(seat.cards)}] and won ({fmt(seat.result)}) with {detail}"
        return f"{prefix} showed [{_cards(seat.cards)}] and lost with {detail}"
    if seat.result:
        return f"{prefix} collected ({fmt(seat.result)})"
    return f"{prefix} {_fold_text(table, seat)}"


def render_table(
    table: LimitTable,
    header: str,
    table_line: str,
    fmt: Callable[[int], str],
    start_stacks: dict[str, int],
    labels: Callable[[Seat], list[str]],
    busts: list[tuple[str, int, str]] | None = None,
) -> str:
    """The PokerStars text of one stud or draw hand; ``busts`` are the tournament places it decided."""
    lines = [header, table_line]
    lines += [f"Seat {seat.seat}: {seat.name} ({fmt(start_stacks[seat.name])} in chips)" for seat in table.seats]
    for event in _annotate(table.events):
        lines += _event_lines(event, fmt)
    lines += _showdown_lines(table, fmt)
    for name, place, trailer in busts or []:
        lines.append(
            f"{name} wins the tournament{trailer}"
            if place == 1
            else f"{name} finished the tournament in {ordinal(place)} place{trailer}"
        )
    lines.append("*** SUMMARY ***")
    lines.append(f"Total pot {fmt(table.pot)} | Rake {fmt(table.rake)}")
    lines += [_summary_line(table, seat, fmt, labels(seat)) for seat in table.seats]
    return "\n".join(lines) + "\n"


def draw_labels(hand: DrawHand, button: Seat) -> Callable[[Seat], list[str]]:
    """The positions the summary names for a seat of a draw hand."""

    def labels(seat: Seat) -> list[str]:
        words = []
        if seat is hand.sb_seat:
            words.append("small blind")
        if seat is hand.bb_seat:
            words.append("big blind")
        if seat is button:
            words.append("button")
        return words

    return labels


# --------------------------------------------------------------------------
# sessions
# --------------------------------------------------------------------------


@dataclass
class Session:  # pylint: disable=too-many-instance-attributes
    """What one mixed-game session needs to deal its next hand."""

    rng: random.Random
    mix: str
    styles: list
    table: str
    started: datetime
    hand_id: int
    button: int = 0
    texts: list[str] = field(default_factory=list)

    def header(self, game: str, stakes: tuple[int, int], offset: int) -> str:
        when = self.started + timedelta(minutes=offset)
        fmt = cash_fmt
        return (
            f"PokerStars Hand #{self.hand_id}:  {self.mix} ({GAME_TEXT[game]}, {fmt(stakes[0])}/{fmt(stakes[1])} USD) - "
            f"{when:%Y/%m/%d %H:%M:%S} CET [{when:%Y/%m/%d %H:%M:%S} ET]"
        )

    def seats(self, stack: int) -> list[Seat]:
        return [Seat(style, index + 1, stack) for index, style in enumerate(self.styles)]

    def deal(self, game: str, offset: int) -> str:
        self.hand_id += 1
        if game in {"stud", "studhl", "razz"}:
            return self._deal_stud(game, offset)
        if game == "draw27":
            return self._deal_draw(offset)
        return self._deal_flop(game, offset)

    def _deal_stud(self, game: str, offset: int) -> str:
        seats = self.seats(STAKES[0] * 300)
        before = {seat.name: seat.stack for seat in seats}
        hand = StudHand(self.rng, game, seats, STAKES[0])
        hand.play(new_deck(self.rng))
        line = f"Table '{self.table}' 8-max"
        return render_table(hand, self.header(game, STAKES, offset), line, cash_fmt, before, lambda _seat: [])

    def _deal_draw(self, offset: int) -> str:
        button = (self.button + offset) % TABLE_SIZE
        seats = self.seats(STAKES[0] * 300)
        before = {seat.name: seat.stack for seat in seats}
        hand = DrawHand(self.rng, seats, STAKES[0], button)
        hand.play(new_deck(self.rng))
        line = f"Table '{self.table}' 6-max Seat #{seats[button].seat} is the button"

        labels = draw_labels(hand, seats[button])
        return render_table(hand, self.header("draw27", STAKES, offset), line, cash_fmt, before, labels)

    def _deal_flop(self, game: str, offset: int) -> str:
        small_bet, big_bet = STAKES
        limit_game = game in {"holdem", "omaha8"}
        rules_game = {"holdem": "holdem", "omaha8": "omaha8", "nlh": "holdem", "plo": "omaha"}[game]
        limit = "fl" if limit_game else ("nl" if game == "nlh" else "pl")
        rules = Rules(rules_game, limit, small_bet // 2, small_bet, rake_rate=0.05, rake_cap=small_bet * 5)
        seats = self.seats(small_bet * 200)
        button = (self.button + offset) % TABLE_SIZE
        hand = Hand(self.rng, rules, seats, button)
        before = {seat.name: seat.stack for seat in seats}
        hand.play(new_deck(self.rng))
        stakes = (small_bet, big_bet) if limit_game else (small_bet // 2, small_bet)
        header = self.header(game, stakes, offset)
        line = f"Table '{self.table}' 6-max Seat #{seats[button].seat} is the button"
        return render_stars(hand, header, line, cash_fmt, before, [])


def play_session(
    rng: random.Random, mix: str, hand_id: int, started: datetime, opponents: list, table: str, hands: int
) -> tuple[str, int]:
    """One session of ``hands`` hands of ``mix``: each game of the rotation for a few hands, then the next."""
    rotation = ROTATIONS[mix]
    session = Session(
        rng, mix, [HERO_STYLE, *opponents[: TABLE_SIZE - 1]], table, started, hand_id, button=rng.randrange(TABLE_SIZE)
    )
    for offset in range(hands):
        game = rotation[(offset // HANDS_PER_GAME) % len(rotation)]
        session.texts.append(session.deal(game, offset))
    return "\n".join(session.texts), session.hand_id


def generate_mixed(
    out_dir: Path,
    seed: int,
    report: ExtrasReport,
    *,
    anchor: datetime,
    sessions: int = 3,
    rounds: int = 2,
    tournaments: int = 5,
) -> None:
    """Write ``sessions`` of each of HORSE, HOSE and 8-Game into ``hands_mixed/`` and record them in ``report``."""
    directory = out_dir / "hands_mixed"
    if directory.exists():
        for child in directory.iterdir():
            child.unlink()
    directory.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed ^ 0x40E5)  # nosec B311 - a seeded generator is the point of the demo
    hand_id = MIXED_HAND_ID
    first_day = anchor - timedelta(days=SPAN_DAYS)
    jobs = [mix for _ in range(sessions) for mix in ROTATIONS]
    for index, mix in enumerate(jobs):
        started = _when(first_day, rng, index, len(jobs))
        table = rng.choice(("Gotha II", "Bilkis III", "Aurelia", "Salm IX"))
        hands = HANDS_PER_GAME * len(ROTATIONS[mix]) * rounds
        text, hand_id = play_session(rng, mix, hand_id, started, _opponents(rng, TABLE_SIZE - 1), table, hands)
        path = directory / f"HH{started:%Y%m%d}-{index:03d} {table} {_slug(mix)}.txt"
        path.write_text(text, encoding="utf-8")
        report.mixed_files.append(path)
    generate_mixed_tournaments(out_dir, seed, report, anchor=anchor, count=tournaments)


# --------------------------------------------------------------------------
# HORSE, HOSE and 8-Game tournaments
# --------------------------------------------------------------------------

FLOP_GAMES: Final = {
    "holdem": ("holdem", "fl"),
    "omaha8": ("omaha8", "fl"),
    "nlh": ("holdem", "nl"),
    "plo": ("omaha", "pl"),
}
"""The games dealt by the Hold'em/Omaha engine: ``(game, limit)`` for its rules."""

SNG_HORSE: Final = TourneySpec("SNG", 6, 6, 4.60, 0.40, 1500, 6, paid=(0.65, 0.35), mix="HORSE")
SNG_8GAME: Final = TourneySpec("SNG", 6, 6, 9.20, 0.80, 1500, 5, paid=(0.65, 0.35), mix="8-Game")
MTT_HORSE: Final = TourneySpec("MTT", 6, 90, 11.00, 1.00, 3000, 7, paid=MTT_PAID, mix="HORSE")
MTT_HOSE: Final = TourneySpec("MTT", 6, 90, 3.30, 0.30, 3000, 7, paid=MTT_PAID, mix="HOSE")
MTT_8GAME: Final = TourneySpec("MTT", 6, 90, 22.00, 2.00, 3000, 7, paid=MTT_PAID, mix="8-Game")
MIXED_TOURNAMENTS: Final = (SNG_HORSE, MTT_8GAME, SNG_8GAME, MTT_HORSE, MTT_HOSE)


class MixedTournament(Tournament):
    """A HORSE, HOSE or 8-Game tournament: the game changes with every level.

    A fixed-limit hand is played with every stack cut down to the shortest one
    at the table (the chips above it stay aside until the hand is over), so a
    player who is all-in is always all-in for exactly what the others put in:
    the demo never needs a side pot.
    """

    _words = ""

    def _kind(self, played: int) -> str:
        mix = self.spec.mix or "HORSE"
        rotation = ROTATIONS[mix]
        return rotation[(played // self.spec.hands_per_level) % len(rotation)]

    def _game(self, played: int) -> tuple[str, str]:
        return FLOP_GAMES.get(self._kind(played), ("holdem", "fl"))

    def _game_words(self, rules: Rules) -> str:  # pylint: disable=unused-argument
        return f"{self.spec.mix} ({self._words})"

    def _play_hand(
        self, seats: list[Seat], level: int, small: int, big: int, ante: int
    ) -> Callable[[dict[str, int], list[tuple[str, int, str]]], str] | None:
        kind = self._kind(self.played)
        self._words = GAME_TEXT[kind]
        if kind in FLOP_GAMES:
            return self._play_flop(seats, level, small, big, ante, kind)
        return self._play_table(seats, level, small, big, kind)

    def _play_flop(
        self, seats: list[Seat], level: int, small: int, big: int, ante: int, kind: str
    ) -> Callable[[dict[str, int], list[tuple[str, int, str]]], str] | None:
        reserve = _cut_stacks(seats) if FLOP_GAMES[kind][1] == "fl" else {}
        render = super()._play_hand(seats, level, small, big, ante)
        _restore_stacks(reserve)
        return render

    def _play_table(
        self, seats: list[Seat], level: int, small: int, big: int, kind: str
    ) -> Callable[[dict[str, int], list[tuple[str, int, str]]], str]:
        reserve = _cut_stacks(seats)
        hand: LimitTable
        if kind == "draw27":
            hand = DrawHand(self.rng, seats, big, self.button)
        else:
            hand = StudHand(self.rng, kind, seats, big, ante=max(1, big // 10), bring_in=max(1, big // 4))
        hand.rake_rate = 0.0
        hand.play(new_deck(self.rng))
        _restore_stacks(reserve)
        button = seats[self.button]
        labels = draw_labels(hand, button) if isinstance(hand, DrawHand) else (lambda _seat: [])

        def render(before: dict[str, int], busts: list[tuple[str, int, str]]) -> str:
            header = self._header(self.hand_id, self.tourney_no, Rules("holdem", "fl", small, big), level, self.when)
            line = self._table_line(seats, button=kind == "draw27")
            return render_table(hand, header, line, str, before, labels, busts)

        return render


def _cut_stacks(seats: list[Seat]) -> dict[Seat, int]:
    """Cut every stack to the shortest; returns what each player keeps aside."""
    shortest = min(seat.stack for seat in seats)
    reserve = {seat: seat.stack - shortest for seat in seats}
    for seat in seats:
        seat.stack = shortest
    return reserve


def _restore_stacks(reserve: dict[Seat, int]) -> None:
    for seat, aside in reserve.items():
        seat.stack += aside


def generate_mixed_tournaments(
    out_dir: Path, seed: int, report: ExtrasReport, *, anchor: datetime, count: int = 5
) -> None:
    """Write ``count`` HORSE, HOSE and 8-Game tournaments (hands and summaries) into ``hands_mixed/``."""
    directory = out_dir / "hands_mixed"
    directory.mkdir(parents=True, exist_ok=True)
    jobs = [MIXED_TOURNAMENTS[index % len(MIXED_TOURNAMENTS)] for index in range(count)]
    _write_tournaments(
        report,
        directory,
        random.Random(seed ^ 0x7077),  # nosec B311
        jobs,
        anchor - timedelta(days=SPAN_DAYS),
        (STUD_TOURNEY_HAND_ID, STUD_TOURNEY_ID),
        lambda index, spec, number: f"-t{index:02d} T{number} {_slug(spec.mix or '')}",
        factory=MixedTournament,
    )
