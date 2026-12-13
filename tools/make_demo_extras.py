#!/usr/bin/env python3
# pylint: disable=too-many-lines
"""Invent the demo hands ``make_demo_db`` deliberately leaves out.

``make_demo_db`` deals Hold'em 6-max cash, one stake. A demo that wants to show
the tournament reports, the lottery sit-and-go screens or the Omaha and mixed
game views needs more than that, and real hands are not an option (they carry
real screen names). This module invents them, in the same spirit: a fixed
roster of fictional players, a seeded generator, nothing copied from anywhere.

What it deals, and in which hand-history dialect:

* **PokerStars sit-and-gos and multi-table tournaments** (chips, antes, rising
  blinds, bust-out places) with a tournament summary file for each;
* **Winamax Expresso**, the 3-max lottery sit-and-go whose prize pool is a
  multiple of the buy-in, with the Winamax summary that carries the multiplier;
* **PokerStars Omaha, Omaha Hi/Lo and mixed-game cash** (``Mixed NLH/PLO`` and
  ``Mixed Omaha H/L``).

Every corpus draws from a random generator of its own, derived from the one
seed, and numbers its hands from its own range. Adding a corpus therefore never
moves a card in another: the Hold'em cash files stay byte-identical, and so do
the numbers the Research views measure on them.

What the engine is, and is not
------------------------------
It is deliberately small. Players play by their roster :class:`Style` (how
often they enter a pot, raise, c-bet or fold to one), and the pot arithmetic is
exact, but two simplifications keep side pots out of the picture:

* all-ins happen only **preflop, as push-or-fold**, and only ever heads-up: one
  player shoves, at most one player calls, everybody else folds. That is also
  how short stacks really play, and it is where tournament players bust;
* deeper than that, bets are capped so that nobody can be put all-in, which is
  why a pot never has more than two players with an unequal stake.

So there is no multiway all-in and no side pot; a spot that would need one is
folded out instead. Stud and draw games are not dealt.
"""

from __future__ import annotations

import argparse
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

from tools.make_demo_db import (  # noqa: E402 - the repo has to be importable first  # pylint: disable=wrong-import-position
    DEMO_ANCHOR,
    HERO,
    HERO_STYLE,
    RANK_VALUE,
    ROSTER,
    Style,
    describe,
    hand_rank,
    money,
    new_deck,
)

# Hand-id ranges, one per corpus, far from the cash corpus' 240_000_000_000.
STARS_TOURNEY_HAND_ID: Final = 250_000_000_000
STARS_TOURNEY_ID: Final = 3_900_000_000
OMAHA_HAND_ID: Final = 260_000_000_000
EXPRESSO_TOURNEY_ID: Final = 1_096_000_000

SPAN_DAYS: Final = 120
MIXED_TOURNEY_HAND_ID: Final = 255_000_000_000
MIXED_TOURNEY_ID: Final = 3_950_000_000
MIX_HANDS_PER_GAME: Final = 8
ORDINALS: Final = {1: "1st", 2: "2nd", 3: "3rd"}

# Opponents beyond the twelve in the roster, so a nine-handed table has enough
# distinct people and a multi-table field can seat replacements.
FIELD_NAMES: Final = (
    "AlderaminAl",
    "BetaBettina",
    "CapellaCarl",
    "DenebDiane",
    "EtaEmil",
    "FomalhautFay",
    "GacruxGus",
    "HamalHolly",
    "IzarIvan",
    "JabbahJudy",
    "KausKevin",
    "LesathLena",
    "MirachMax",
    "NunkiNora",
    "OllieOrion",
    "PolluxPaula",
)


def ordinal(number: int) -> str:
    """``1st``, ``2nd``, ``3rd``, ``4th`` ... as the client writes a finishing place."""
    return ORDINALS.get(number, f"{number}th")


# --------------------------------------------------------------------------
# cards: Omaha needs exactly two hole cards and three from the board
# --------------------------------------------------------------------------


def best_omaha(hole: list[str], board: list[str]) -> tuple[tuple[int, ...], list[str]]:
    """The best five-card high hand using exactly two hole cards and three board cards."""
    best: tuple[int, ...] | None = None
    best_cards: list[str] = []
    for pair in combinations(hole, 2):
        for trio in combinations(board, 3):
            cards = [*pair, *trio]
            rank = hand_rank(cards)
            if best is None or rank > best:
                best, best_cards = rank, cards
    if best is None:
        raise ValueError("no hand to rank")
    return best, best_cards


def omaha_low(hole: list[str], board: list[str]) -> tuple[int, ...] | None:
    """The best eight-or-better low (smaller is better), or None if there is none."""

    def value(card: str) -> int:
        return 1 if card[0] == "A" else RANK_VALUE[card[0]]

    best: tuple[int, ...] | None = None
    for pair in combinations(hole, 2):
        for trio in combinations(board, 3):
            values = sorted((value(card) for card in (*pair, *trio)), reverse=True)
            if len(set(values)) == 5 and values[0] <= 8 and (best is None or tuple(values) < best):
                best = tuple(values)
    return best


def low_text(low: tuple[int, ...]) -> str:
    """``7,5,4,2,A``: a low hand, highest card first, the ace written as an ace."""
    return ",".join("A" if value == 1 else str(value) for value in low)


def preflop_strength(game: str, cards: list[str]) -> float:
    """A rough 0..1 percentile of a starting hand; enough to make good hands play more."""
    values = sorted((RANK_VALUE[card[0]] for card in cards), reverse=True)
    suits = Counter(card[1] for card in cards)
    if game == "holdem":
        score = (values[0] + values[1]) / 28
        score += 0.25 if values[0] == values[1] else 0.0
        score += 0.06 if len(suits) == 1 else 0.0
        score += 0.05 if values[0] - values[1] <= 1 else 0.0
        return min(1.0, score)
    counts = Counter(values)
    pairs = sum(1 for count in counts.values() if count >= 2)
    score = sum(values) / 62
    score += 0.12 * pairs
    score += 0.10 * sum(1 for count in suits.values() if count == 2)
    score += 0.06 * sum(1 for low, high in zip(values[1:], values[:-1], strict=False) if high - low <= 1)
    score += 0.08 if values[0] == 14 else 0.0
    return min(1.0, score)


# --------------------------------------------------------------------------
# the hand
# --------------------------------------------------------------------------


@dataclass(eq=False)
class Seat:  # pylint: disable=too-many-instance-attributes
    """One player at the table for one hand. Identity, not value, like make_demo_db.Player."""

    style: Style
    seat: int
    stack: int
    cards: list[str] = field(default_factory=list)
    street_bet: int = 0
    committed: int = 0
    folded: bool = False
    all_in: bool = False
    last_street: int = 0
    """0 preflop, 1 flop, 2 turn, 3 river: where the summary says a fold happened."""
    raised_preflop: bool = False
    result: int = 0
    """Chips won back from the pot, for the summary."""

    @property
    def name(self) -> str:
        return self.style.name


@dataclass(frozen=True)
class Rules:  # pylint: disable=too-many-instance-attributes
    """What is being played, in the smallest unit of the currency (cents or chips)."""

    game: str
    """``holdem``, ``omaha`` or ``omaha8``."""
    limit: str
    """``nl`` or ``pl``."""
    small_blind: int
    big_blind: int
    ante: int = 0
    tourney: bool = False
    winamax: bool = False
    """Winamax never returns an uncalled bet when the hand is folded out: the winner collects it."""
    rake_rate: float = 0.0
    rake_cap: int = 0


class Hand:  # pylint: disable=too-many-instance-attributes
    """Plays one hand and records what happened as events a renderer turns into text.

    Events are tuples: ``("post", seat, kind, amount, all_in)``, ``("act", seat,
    verb, added, to, all_in)``, ``("street", name, new_cards)``, ``("uncalled",
    seat, amount)``, ``("show", seat)``, ``("collect", seat, amount)``.
    """

    def __init__(self, rng: random.Random, rules: Rules, seats: list[Seat], button: int) -> None:
        self.rng = rng
        self.rules = rules
        self.seats = seats
        self.button = button
        self.events: list[tuple] = []
        self.board: list[str] = []
        self.pot = 0
        self.street = 0
        self.rake = 0
        self.raises = 0
        self.last_raise = rules.big_blind
        self.preflop_aggressor: Seat | None = None
        self.shown: list[Seat] = []
        self.aborted = False
        heads_up = len(seats) == 2
        self.sb_seat = seats[button] if heads_up else seats[(button + 1) % len(seats)]
        self.bb_seat = seats[(button + 1) % len(seats)] if heads_up else seats[(button + 2) % len(seats)]

    # -- helpers ---------------------------------------------------------

    @property
    def live(self) -> list[Seat]:
        return [seat for seat in self.seats if not seat.folded]

    def position(self, seat: Seat) -> list[str]:
        """The labels the summary attaches to a seat, in the order the client writes them."""
        labels = []
        if seat is self.sb_seat:
            labels.append("small blind")
        if seat is self.bb_seat:
            labels.append("big blind")
        if seat is self.seats[self.button]:
            labels.append("button")
        return labels

    def _order(self, *, preflop: bool) -> list[Seat]:
        """Acting order: first player after the big blind preflop, after the button postflop."""
        count = len(self.seats)
        if count == 2:
            start = self.button if preflop else (self.button + 1) % count
        else:
            start = (self.button + (3 if preflop else 1)) % count
        return [self.seats[(start + step) % count] for step in range(count)]

    def _commit(self, seat: Seat, target: int) -> int:
        """Move ``seat``'s street total up to ``target`` (at most its whole stack)."""
        added = min(target - seat.street_bet, seat.stack)
        seat.street_bet += added
        seat.stack -= added
        seat.committed += added
        self.pot += added
        if seat.stack == 0:
            seat.all_in = True
        return added

    def _high(self, seat: Seat) -> tuple[tuple[int, ...], list[str]]:
        if self.rules.game == "holdem":
            return hand_rank(seat.cards + self.board), seat.cards + self.board
        return best_omaha(seat.cards, self.board)

    def _category(self, seat: Seat) -> int:
        if not self.board:
            return 0
        return self._high(seat)[0][0]

    # -- the deal --------------------------------------------------------

    def play(self, deck: list[str]) -> None:
        deal = 2 if self.rules.game == "holdem" else 4
        self._post_forced_bets()
        for seat in self.seats:
            seat.cards = [deck.pop() for _ in range(deal)]
        alive = self._preflop()
        if alive:
            self._run_streets(deck)
        self._conclude(showdown=len(self.live) > 1 and not self.aborted)

    def _post_forced_bets(self) -> None:
        rules = self.rules
        if rules.ante:
            for seat in self.seats:
                paid = self._commit(seat, min(rules.ante, seat.stack))
                seat.street_bet = 0  # an ante is dead money, not part of the street's bet
                self.events.append(("post", seat, "ante", paid, seat.all_in))
        sb_paid = self._commit(self.sb_seat, rules.small_blind)
        self.events.append(("post", self.sb_seat, "sb", sb_paid, self.sb_seat.all_in))
        bb_paid = self._commit(self.bb_seat, rules.big_blind)
        self.events.append(("post", self.bb_seat, "bb", bb_paid, self.bb_seat.all_in))

    def _preflop(self) -> bool:
        """Play the preflop round; push-or-fold when somebody is short or all-in from posting."""
        short = any(seat.all_in for seat in self.seats) or self._pushfold_regime()
        if self.rules.tourney and self.rules.limit != "fl" and short:
            return self._push_or_fold()
        return self._betting(self.rules.big_blind, preflop=True)

    def _run_streets(self, deck: list[str]) -> None:
        for street, (label, count) in enumerate((("FLOP", 3), ("TURN", 1), ("RIVER", 1)), start=1):
            self.street = street
            new = [deck.pop() for _ in range(count)]
            self.board.extend(new)
            for seat in self.live:
                seat.last_street = street
            self.events.append(("street", label, new))
            if not self._betting(0, preflop=False):
                break

    def _pushfold_regime(self) -> bool:
        """Short enough that somebody plays push-or-fold: under eight big blinds."""
        return min(seat.stack for seat in self.seats) < 8 * self.rules.big_blind

    # -- betting ---------------------------------------------------------

    def _betting(self, current: int, *, preflop: bool) -> bool:
        """Run one betting round. Returns True when more than one player is still in."""
        if not preflop:
            for seat in self.seats:
                seat.street_bet = 0
        order = self._order(preflop=preflop)
        pending = deque(order)
        self.last_raise = self.rules.big_blind
        self.raises = 1 if preflop else 0
        while pending:
            seat = pending.popleft()
            if seat.folded or seat.all_in:
                continue
            if self._round_is_over(seat, current):
                break
            verb, target = self._decide(seat, current - seat.street_bet, current)
            if verb == "fold":
                self._fold(seat)
                if len(self.live) == 1:
                    break
            elif verb in {"check", "call"}:
                added = self._commit(seat, current)
                self.events.append(("act", seat, verb, added, seat.street_bet, seat.all_in))
            else:
                current = self._raise(seat, verb, target, current, preflop=preflop)
                after = order[order.index(seat) + 1 :] + order[: order.index(seat)]
                pending = deque(other for other in after if not other.folded and not other.all_in)
        self._return_uncalled()
        return len(self.live) > 1

    def _round_is_over(self, seat: Seat, current: int) -> bool:
        """Nobody is left to bet against: everyone else folded, or is all-in and matched."""
        others = [other for other in self.live if other is not seat]
        return not others or (all(other.all_in for other in others) and seat.street_bet >= current)

    def _raise(self, seat: Seat, verb: str, target: int, current: int, *, preflop: bool) -> int:
        """Apply a bet or raise; returns the new bet to match."""
        added = self._commit(seat, target)
        if seat.street_bet - current >= self.last_raise or verb == "bet":
            self.last_raise = max(self.last_raise, seat.street_bet - current)
        self.raises += 1
        if preflop:
            seat.raised_preflop = True
            self.preflop_aggressor = seat
        self.events.append(("act", seat, verb, added, seat.street_bet, seat.all_in))
        return seat.street_bet

    def _cap(self, seat: Seat, current: int) -> int:
        """The largest total this street bet may be: pot-limit, and never putting anyone all-in."""
        to_call = current - seat.street_bet
        pot_limit = current + self.pot + to_call
        reach = [other.stack + other.street_bet for other in self.live]
        ceiling = int(0.8 * min(reach))
        total = min(pot_limit, ceiling) if self.rules.limit == "pl" else ceiling
        return min(total, seat.stack + seat.street_bet)

    def _raise_to(self, seat: Seat, current: int, wanted: int) -> int | None:
        """Clamp a wanted raise-to into the legal, affordable range; None if no raise is possible."""
        if self.rules.limit == "fl":
            return self._limit_raise_to(seat, current)
        floor = current + max(self.last_raise, self.rules.big_blind)
        cap = self._cap(seat, current)
        if cap < floor:
            return None
        return max(floor, min(wanted, cap))

    def _limit_raise_to(self, seat: Seat, current: int) -> int | None:
        """Fixed limit: one small bet more on the first two streets, one big bet after; four bets at most."""
        if self.raises >= 4:
            return None
        size = self.rules.big_blind * (1 if self.street <= 1 else 2)
        target = current + size
        return target if target <= seat.stack + seat.street_bet else None

    def _decide(self, seat: Seat, to_call: int, current: int) -> tuple[str, int]:
        """What ``seat`` does, except that a short stack never calls all-in into a multiway pot.

        That would need a side pot, which the demo does not deal: such a player
        folds, and only a heads-up pot can put a player all-in for less.
        """
        verb, target = self._choose(seat, to_call, current)
        if verb == "call" and to_call > seat.stack and len(self.live) > 2:
            return "fold", 0
        return verb, target

    def _choose(self, seat: Seat, to_call: int, current: int) -> tuple[str, int]:
        """What ``seat`` would like to do: a verb and, for bets and raises, the street total."""
        if self.street == 0:
            return self._decide_preflop(seat, to_call, current)
        return self._decide_postflop(seat, to_call, current)

    def _decide_preflop(self, seat: Seat, to_call: int, current: int) -> tuple[str, int]:
        score = 0.65 * preflop_strength(self.rules.game, seat.cards) + 0.35 * self.rng.random()
        if to_call == 0:
            return self._preflop_option(seat, current)
        if self.raises == 1:
            return self._preflop_unopened(seat, current, score)
        return self._preflop_facing_raise(seat, to_call, current, score)

    def _preflop_option(self, seat: Seat, current: int) -> tuple[str, int]:
        """The big blind's option when nobody raised."""
        if self.rng.random() < seat.style.pfr * 0.7 and (target := self._raise_to(seat, current, current * 3)):
            return "raise", target
        return "check", current

    def _preflop_unopened(self, seat: Seat, current: int, score: float) -> tuple[str, int]:
        """Facing only the blinds (and limpers): open, limp or fold."""
        style = seat.style
        big = self.rules.big_blind
        if score >= 1 - style.pfr:
            wanted = current + int(self.rng.choice((2.2, 2.5, 3.0)) * big) + (len(self.live) - 3) * big // 2
            if target := self._raise_to(seat, current, wanted):
                return "raise", target
        if score >= 1 - style.vpip:
            return "call", current
        return "fold", 0

    def _preflop_facing_raise(self, seat: Seat, to_call: int, current: int, score: float) -> tuple[str, int]:
        style = seat.style
        if self.raises < 4 and score > 0.55 and self.rng.random() < style.three_bet * 2:
            if target := self._raise_to(seat, current, current * 3):
                return "raise", target
        if score >= 1 - style.vpip * 0.55 or (to_call <= self.rules.big_blind and score >= 1 - style.vpip):
            return "call", current
        return "fold", 0

    def _decide_postflop(self, seat: Seat, to_call: int, current: int) -> tuple[str, int]:
        category = self._category(seat)
        if to_call == 0:
            return self._postflop_unopened(seat, current, category)
        return self._postflop_facing_bet(seat, to_call, current, category)

    def _postflop_unopened(self, seat: Seat, current: int, category: int) -> tuple[str, int]:
        style = seat.style
        chance = style.aggression * (0.20 + 0.14 * category)
        if self.street == 1 and seat is self.preflop_aggressor:
            chance = max(chance, style.cbet_flop)
        if self.rng.random() < chance:
            fraction = self.rng.choices((0.33, 0.5, 0.66, 0.75, 1.0), (3, 4, 3, 2, 1))[0]
            wanted = max(self.rules.big_blind, round(fraction * self.pot))
            if target := self._raise_to(seat, current, current + wanted):
                return "bet", target
        return "check", current

    def _postflop_facing_bet(self, seat: Seat, to_call: int, current: int, category: int) -> tuple[str, int]:
        style = seat.style
        rng = self.rng
        if category == 0:
            if rng.random() < 0.1 and self.raises < 2:
                if target := self._raise_to(seat, current, current + round(0.7 * (self.pot + to_call))):
                    return "raise", target
            return ("call", current) if rng.random() < 0.12 else ("fold", 0)
        if category == 1:
            return ("fold", 0) if rng.random() < style.fold_to_cbet * 0.7 else ("call", current)
        if self.raises < 3 and rng.random() < style.raise_facing_bet * 3:
            if target := self._raise_to(seat, current, current + round(0.8 * (self.pot + to_call))):
                return "raise", target
        return "call", current

    def _push_or_fold(self) -> bool:
        """Preflop with short stacks: each player shoves or folds; at most one calls.

        Players who are already all-in from posting count as the shover, and the
        rule that keeps the pot heads-up is the same: the first caller is the
        only caller, everyone else folds. Returns True when there is a showdown.
        """
        posters = [seat for seat in self.seats if seat.all_in]
        if len(posters) >= 3:
            self.aborted = True
            return False
        shover = posters[0] if posters else None
        caller: Seat | None = posters[1] if len(posters) == 2 else None
        for seat in self._order(preflop=True):
            if seat.folded or seat.all_in:
                continue
            if caller is not None:
                self._fold(seat)
                continue
            score = 0.65 * preflop_strength(self.rules.game, seat.cards) + 0.35 * self.rng.random()
            if shover is None:
                if seat is self.bb_seat:
                    break  # nobody shoved: the big blind walks
                shover = seat if self._shove(seat, score) else None
            elif self._answer_shove(seat, score, posters, shover):
                caller = seat
        if shover is not None and caller is None:
            self._settle_unanswered(shover, posters)
        self._return_uncalled()
        return len(self.live) > 1

    def _shove(self, seat: Seat, score: float) -> bool:
        """First in with a short stack: go all-in or fold. Returns True on a shove."""
        depth = (seat.stack + seat.street_bet) / self.rules.big_blind
        if score > 1 - min(1.0, max(0.08, 1.25 - depth / 9)) * (0.6 + 0.4 * score):
            added = self._commit(seat, seat.stack + seat.street_bet)
            seat.raised_preflop = True
            self.events.append(("act", seat, "raise", added, seat.street_bet, True))
            return True
        self._fold(seat)
        return False

    def _answer_shove(self, seat: Seat, score: float, posters: list[Seat], shover: Seat) -> bool:
        """Call or fold facing the all-in. Returns True when ``seat`` is the caller."""
        if shover in posters and seat is not self.bb_seat and self.bb_seat not in posters:
            self._fold(seat)  # an all-in poster that is not the big blind: only the big blind may play on
            return False
        current = max(other.street_bet for other in self.seats)
        to_call = current - seat.street_bet
        if to_call == 0:
            return True  # the big blind who faces a short all-in poster is in for free
        depth = min(seat.stack, to_call) / self.rules.big_blind
        if score > 1 - (0.20 + 0.45 / max(1.0, depth / 2)) or depth <= 2:
            added = self._commit(seat, current)
            self.events.append(("act", seat, "call", added, seat.street_bet, seat.all_in))
            return True
        self._fold(seat)
        return False

    def _settle_unanswered(self, shover: Seat, posters: list[Seat]) -> None:
        """Nobody called: everyone left folds, except a big blind facing an all-in poster."""
        others = [seat for seat in self.live if seat is not shover]
        if len(others) == 1 and others[0] is self.bb_seat and posters:
            return
        for seat in others:
            if not seat.all_in:
                self._fold(seat)

    def _fold(self, seat: Seat) -> None:
        seat.folded = True
        self.events.append(("act", seat, "fold", 0, seat.street_bet, False))

    def _return_uncalled(self) -> None:
        """Hand back the part of the biggest bet that nobody matched."""
        bets = sorted((seat.street_bet for seat in self.seats), reverse=True)
        if len(bets) < 2 or bets[0] == bets[1]:
            return
        if self.rules.winamax and len(self.live) == 1:
            return
        top = next(seat for seat in self.seats if seat.street_bet == bets[0])
        excess = bets[0] - bets[1]
        top.street_bet -= excess
        top.stack += excess
        top.committed -= excess
        top.all_in = top.all_in and top.stack == 0
        self.pot -= excess
        # Winamax prints no "uncalled" line: the chips come back inside the owner's collected lines
        kind = "refund" if self.rules.winamax else "uncalled"
        self.events.append((kind, top, excess))

    # -- the end ---------------------------------------------------------

    def _conclude(self, *, showdown: bool) -> None:
        rules = self.rules
        if rules.rake_rate and self.board:
            self.rake = min(round(self.pot * rules.rake_rate), rules.rake_cap)
        prize = self.pot - self.rake
        live = self.live
        if showdown:
            self.shown = list(live)
            for seat in live:
                self.events.append(("show", seat))
            high = {seat: self._high(seat)[0] for seat in live}
            high_best = max(high.values())
            high_winners = [seat for seat in live if high[seat] == high_best]
            lows: dict[Seat, tuple[int, ...]] = {}
            if rules.game == "omaha8":
                maybe = {seat: omaha_low(seat.cards, self.board) for seat in live}
                lows = {seat: low for seat, low in maybe.items() if low is not None}
            if lows:
                low_best = min(lows.values())
                low_winners = [seat for seat in lows if lows[seat] == low_best]
                low_pot = prize // 2
                shares = [(high_winners, prize - low_pot), (low_winners, low_pot)]
            else:
                shares = [(high_winners, prize)]
        else:
            shares = [(live, prize)]
        for winners, amount in shares:
            each, remainder = divmod(amount, len(winners))
            for index, seat in enumerate(winners):
                won = each + (1 if index < remainder else 0)
                seat.result += won
                seat.stack += won
                self.events.append(("collect", seat, won))


# --------------------------------------------------------------------------
# rendering: PokerStars
# --------------------------------------------------------------------------

GAME_WORDS: Final = {
    ("holdem", "nl"): "Hold'em No Limit",
    ("omaha", "pl"): "Omaha Pot Limit",
    ("omaha8", "pl"): "Omaha Hi/Lo Pot Limit",
    ("holdem", "fl"): "Hold'em Limit",
    ("omaha8", "fl"): "Omaha Hi/Lo Limit",
}
MIX_WORDS: Final = GAME_WORDS


MIX_ROTATIONS: Final = {
    "Mixed NLH/PLO": (("holdem", "nl"), ("omaha", "pl")),
    "Mixed Omaha H/L": (("omaha", "pl"), ("omaha8", "pl")),
}


def describe_hand(hand: Hand, seat: Seat) -> str:
    """The wording after a shown hand: ``a flush``, or ``HI: ...; LO: 7,5,4,2,A``."""
    _rank, cards = hand._high(seat)
    text = describe(cards)
    if hand.rules.game == "omaha8":
        low = omaha_low(seat.cards, hand.board)
        return f"HI: {text}; LO: {low_text(low)}" if low else f"HI: {text}"
    return text


def _hole_cards_lines(hand: Hand) -> list[str]:
    hero = next((seat for seat in hand.seats if seat.name == HERO), None)
    lines = ["*** HOLE CARDS ***"]
    if hero:
        lines.append(f"Dealt to {hero.name} [{' '.join(hero.cards)}]")
    return lines


def _street_text(hand: Hand, label: str, *, joined: bool) -> str:
    """``*** FLOP *** [a b c]``; the turn and river show the new card in its own brackets."""
    board = hand.board[: {"FLOP": 3, "TURN": 4, "RIVER": 5}[label]]
    if label == "FLOP":
        return f"*** FLOP *** [{' '.join(board)}]"
    glue = "" if joined else " "
    return f"*** {label} *** [{' '.join(board[:-1])}]{glue}[{board[-1]}]"


def _stars_act(hand: Hand, event: tuple, fmt: Callable[[int], str]) -> str:
    _, seat, verb, added, to, all_in = event
    if verb in {"fold", "check"}:
        return f"{seat.name}: {verb}s"
    suffix = " and is all-in" if all_in else ""
    if verb in {"call", "bet"}:
        return f"{seat.name}: {verb}s {fmt(added)}{suffix}"
    return f"{seat.name}: raises {fmt(raise_by(hand, event))} to {fmt(to)}{suffix}"


def _stars_action_lines(hand: Hand, fmt: Callable[[int], str]) -> list[str]:
    """Blinds, hole cards, and every action and street, in the order they happened."""
    lines: list[str] = []
    dealt = False
    for event in hand.events:
        kind = event[0]
        if kind in {"act", "street"} and not dealt:
            lines += _hole_cards_lines(hand)
            dealt = True
        if kind == "post":
            _, seat, what, amount, all_in = event
            word = {"ante": "the ante", "sb": "small blind", "bb": "big blind"}[what]
            lines.append(f"{seat.name}: posts {word} {fmt(amount)}{' and is all-in' if all_in else ''}")
        elif kind == "act":
            lines.append(_stars_act(hand, event, fmt))
        elif kind == "street":
            lines.append(_street_text(hand, event[1], joined=False))
        elif kind == "uncalled":
            lines.append(f"Uncalled bet ({fmt(event[2])}) returned to {event[1].name}")
    if not dealt:
        lines += _hole_cards_lines(hand)
    return lines


def render_stars(
    hand: Hand,
    header: str,
    table_line: str,
    fmt: Callable[[int], str],
    start_stacks: dict[str, int],
    busts: list[tuple[str, int, str]],
) -> str:
    """The PokerStars text of one hand.

    ``busts`` lists the players who left the tournament in this hand as
    ``(name, place, trailer)``; the trailer is what follows the place on the
    line, empty or `` and received $x.``.
    """
    lines = [header, table_line]
    lines += [f"Seat {seat.seat}: {seat.name} ({fmt(start_stacks[seat.name])} in chips)" for seat in hand.seats]
    lines += _stars_action_lines(hand, fmt)
    if hand.shown:
        lines.append("*** SHOW DOWN ***")
        lines += [f"{seat.name}: shows [{' '.join(seat.cards)}] ({describe_hand(hand, seat)})" for seat in hand.shown]
    lines += [f"{event[1].name} collected {fmt(event[2])} from pot" for event in hand.events if event[0] == "collect"]
    for name, place, trailer in busts:
        if place == 1:
            lines.append(f"{name} wins the tournament{trailer}")
        else:
            lines.append(f"{name} finished the tournament in {ordinal(place)} place{trailer}")
    lines.append("*** SUMMARY ***")
    lines.append(f"Total pot {fmt(hand.pot)} | Rake {fmt(hand.rake)}")
    if hand.board:
        lines.append(f"Board [{' '.join(hand.board)}]")
    lines += [summary_line(hand, seat, fmt) for seat in hand.seats]
    return "\n".join(lines) + "\n"


def raise_by(hand: Hand, event: tuple) -> int:
    """The size of a raise: how far above the previous bet it went."""
    _, _seat, _verb, _added, to, _all_in = event
    index = hand.events.index(event)
    previous = 0
    for earlier in reversed(hand.events[:index]):
        if earlier[0] == "street":
            break
        if earlier[0] == "act" and earlier[2] in {"bet", "raise"}:
            previous = earlier[4]
            break
        if earlier[0] == "post" and earlier[2] == "bb" and previous == 0:
            previous = hand.rules.big_blind
    if previous == 0 and hand.street == 0:
        previous = hand.rules.big_blind
    return max(to - previous, 0)


def summary_line(hand: Hand, seat: Seat, fmt: Callable[[int], str]) -> str:
    labels = hand.position(seat)
    prefix = f"Seat {seat.seat}: {seat.name}"
    if labels:
        prefix += " (" + ") (".join(labels) + ")"
    if seat in hand.shown:
        cards = " ".join(seat.cards)
        detail = describe_hand(hand, seat)
        if seat.result:
            return f"{prefix} showed [{cards}] and won ({fmt(seat.result)}) with {detail}"
        return f"{prefix} showed [{cards}] and lost with {detail}"
    if seat.result:
        return f"{prefix} collected ({fmt(seat.result)})"
    if seat.folded:
        where = ("before Flop", "on the Flop", "on the Turn", "on the River")[seat.last_street]
        suffix = " (didn't bet)" if seat.last_street == 0 and seat.committed == 0 else ""
        return f"{prefix} folded {where}{suffix}"
    return f"{prefix} mucked [{' '.join(seat.cards)}]"


# --------------------------------------------------------------------------
# tournaments
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class TourneySpec:  # pylint: disable=too-many-instance-attributes
    """One kind of tournament the demo plays."""

    label: str
    """``SNG`` or ``MTT`` -- the file name says which."""
    max_seats: int
    players: int
    buy_in: float
    fee: float
    start_stack: int
    hands_per_level: int
    base_blind: int = 10
    paid: tuple[float, ...] = (0.5, 0.3, 0.2)
    """Share of the prize pool for each paid place."""
    start_ante_level: int = 3
    mix: str | None = None
    """``Mixed NLH/PLO`` or ``Mixed Omaha H/L`` for a mixed-game tournament; None for plain Hold'em."""


def blind_levels(base: int) -> list[tuple[int, int]]:
    """Small/big blind pairs of a standard structure: 10/20, 15/30, 20/40, 30/60 ..."""
    steps = (1, 1.5, 2, 3, 4, 5, 6, 8, 10, 12.5, 15, 20, 25, 30, 40, 50, 60, 80, 100, 150, 200)
    return [(round(base * step), round(base * step * 2)) for step in steps]


class Tournament:  # pylint: disable=too-many-instance-attributes
    """Plays a tournament from the hero's table until the hero is out."""

    def __init__(self, rng: random.Random, spec: TourneySpec, opponents: list[Style]) -> None:
        self.rng = rng
        self.spec = spec
        self.field = [HERO_STYLE, *opponents[: spec.players - 1]]
        self.levels = blind_levels(spec.base_blind)
        # the state of the tournament being played; ``_begin`` sets it for each one
        self.tourney_no = 0
        self.stacks: dict[str, int] = {}
        self.seating: dict[str, int] = {}
        self.styles: dict[str, Style] = {}
        self.alive: list[str] = []
        self.bench: list[str] = []
        self.remaining_field = spec.players
        self.order_out: list[tuple[str, int]] = []
        self.eliminated_at: dict[str, int] = {}
        self.hand_id = 0
        self.button = 0
        self.played = 0
        self.when = datetime.min

    def play(self, hand_id_start: int, tourney_no: int, started: datetime) -> tuple[list[str], str, int, TourneyResult]:
        """Return the hand texts, the summary text, the next free hand id and the result."""
        self._begin(hand_id_start, tourney_no, started)
        texts: list[str] = []
        while len(self.alive) > 1 and HERO in self.alive and self.played < 400:
            text = self._deal_hand()
            if text is None:
                break
            texts.append(text)

        # Whoever is still in is placed by chips; the hero's place is the one the hands show.
        survivors = sorted(self.alive, key=lambda name: self.stacks[name], reverse=True)
        first_place = self.remaining_field - len(survivors) + 1
        for place, name in enumerate(survivors, start=first_place):
            self.order_out.append((name, place))
        self.order_out.sort(key=lambda item: item[1])
        result = TourneyResult(tourney_no, self.spec, self.order_out, self.hand_id, started, self.eliminated_at)
        return texts, self._summary(result), self.hand_id, result

    def _begin(self, hand_id_start: int, tourney_no: int, started: datetime) -> None:
        spec = self.spec
        table_styles = self.field[: spec.max_seats]
        self.tourney_no = tourney_no
        self.stacks = {style.name: spec.start_stack for style in self.field}
        self.seating = {style.name: index + 1 for index, style in enumerate(table_styles)}
        self.styles = {style.name: style for style in self.field}
        self.alive = [style.name for style in table_styles]
        self.bench = [style.name for style in self.field[spec.max_seats :]]
        self.remaining_field = spec.players
        self.order_out = []
        self.eliminated_at = {}
        self.hand_id = hand_id_start
        self.button = self.rng.randrange(len(self.alive))
        self.played = 0
        self.when = started

    def _deal_hand(self) -> str | None:
        """Deal one hand at the hero's table; None when the engine cannot resolve it."""
        spec = self.spec
        level = min(self.played // spec.hands_per_level, len(self.levels) - 1)
        small, big = self.levels[level]
        ante = max(1, big // 8) if level >= spec.start_ante_level else 0
        everyone = sorted(
            (Seat(self.styles[name], self.seating[name], self.stacks[name]) for name in self.alive),
            key=lambda seat: seat.seat,
        )
        seats = self._select_seats(everyone)
        self.button %= len(seats)
        before = {seat.name: seat.stack for seat in seats}
        render = self._play_hand(seats, level, small, big, ante)
        if render is None:
            return None
        self.hand_id += 1
        self.played += 1
        self.when += timedelta(seconds=self.rng.randint(25, 70))
        for seat in seats:
            self.stacks[seat.name] = seat.stack
        if sum(self.stacks.values()) != spec.start_stack * len(self.field):
            raise AssertionError("chips were created or lost")
        busted = [seat for seat in seats if seat.stack == 0]
        text = render(before, self._record_busts(busted, before))
        self._reseat(busted)
        return text

    def _select_seats(self, seats: list[Seat]) -> list[Seat]:
        """Who is dealt in. Everyone, in a plain tournament."""
        return seats

    def _play_hand(
        self, seats: list[Seat], level: int, small: int, big: int, ante: int
    ) -> Callable[[dict[str, int], list[tuple[str, int, str]]], str] | None:
        """Play one hand; returns the function that renders it once the busts are known, or None."""
        game, limit = self._game(self.played)
        rules = Rules(game, limit, small, big, ante, tourney=True)
        hand = Hand(self.rng, rules, seats, self.button)
        hand.play(new_deck(self.rng))
        if hand.aborted:
            return None

        def render(before: dict[str, int], busts: list[tuple[str, int, str]]) -> str:
            return render_stars(
                hand,
                self._header(self.hand_id, self.tourney_no, rules, level, self.when),
                self._table_line(seats, button=True),
                str,
                before,
                busts,
            )

        return render

    def _table_line(self, seats: list[Seat], *, button: bool) -> str:
        line = f"Table '{self.tourney_no} 1' {self.spec.max_seats}-max"
        return f"{line} Seat #{seats[self.button].seat} is the button" if button else line

    def _game(self, played: int) -> tuple[str, str]:
        """The game of the next hand: Hold'em for a plain tournament, a rotation for a mixed one."""
        if self.spec.mix is None:
            return "holdem", "nl"
        first, second = MIX_ROTATIONS[self.spec.mix]
        return first if (played // MIX_HANDS_PER_GAME) % 2 == 0 else second

    def _record_busts(self, busted: list[Seat], before: dict[str, int]) -> list[tuple[str, int, str]]:
        """Place the players who left in this hand; the one who started with more chips places higher."""
        busts: list[tuple[str, int, str]] = []
        for seat in sorted(busted, key=lambda s: before[s.name], reverse=True):
            place = self.remaining_field
            self.remaining_field -= 1
            self.order_out.append((seat.name, place))
            self.eliminated_at[seat.name] = self.hand_id
            busts.append((seat.name, place, self._payout_trailer(place)))
        # In a multi-table event the rest of the field thins out between hands.
        if self.spec.label == "MTT" and self.remaining_field > self.spec.max_seats:
            for _ in range(self.rng.choice((0, 0, 1, 1, 2))):
                if self.remaining_field > self.spec.max_seats:
                    self.remaining_field -= 1
        return busts

    def _reseat(self, busted: list[Seat]) -> None:
        """Remove the busted players; in a multi-table event a newcomer takes each empty seat."""
        for seat in busted:
            self.alive.remove(seat.name)
            if self.bench and self.spec.label == "MTT" and self.remaining_field > len(self.alive):
                newcomer = self.bench.pop(0)
                self.alive.append(newcomer)
                self.seating[newcomer] = self.seating[seat.name]
        self.alive.sort(key=lambda name: self.seating[name])
        self.button = (self.button + 1) % max(1, len(self.alive))

    def _prize(self, place: int) -> float:
        spec = self.spec
        pool = spec.buy_in * spec.players
        if place <= len(spec.paid):
            return round(pool * spec.paid[place - 1], 2)
        return 0.0

    def _payout_trailer(self, place: int) -> str:
        prize = self._prize(place)
        if place == 1:
            return f" and receives ${prize:.2f} - congratulations!"
        return f" and received ${prize:.2f}." if prize else ""

    def _game_words(self, rules: Rules) -> str:
        """``Hold'em No Limit``, or ``Mixed NLH/PLO (Omaha Pot Limit)`` in a mixed tournament."""
        words = MIX_WORDS[(rules.game, rules.limit)]
        return f"{self.spec.mix} ({words})" if self.spec.mix else words

    def _header(self, hand_id: int, tourney_no: int, rules: Rules, level: int, when: datetime) -> str:
        spec = self.spec
        roman = ("I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII", "XIII", "XIV", "XV", "XVI")[
            min(level, 15)
        ]
        return (
            f"PokerStars Hand #{hand_id}: Tournament #{tourney_no}, ${spec.buy_in:.2f}+${spec.fee:.2f} USD "
            f"{self._game_words(rules)} - Level {roman} ({rules.small_blind}/{rules.big_blind}) - "
            f"{when:%Y/%m/%d %H:%M:%S} CET [{when:%Y/%m/%d %H:%M:%S} ET]"
        )

    def _summary(self, result: TourneyResult) -> str:
        spec = self.spec
        pool = spec.buy_in * spec.players
        hero_place = next(place for name, place in result.places if name == HERO)
        game_name = spec.mix or "No Limit Hold'em"
        lines = [
            f"PokerStars Tournament #{result.tourney_no}, {game_name}",
            f"Buy-In: ${spec.buy_in:.2f}/${spec.fee:.2f} USD",
            f"{spec.players} players",
            f"Total Prize Pool: ${pool:.2f} USD",
            f"Tournament started {result.started:%Y/%m/%d %H:%M:%S} CET [{result.started:%Y/%m/%d %H:%M:%S} ET]",
            "",
        ]
        for name, place in result.places[: min(len(result.places), 12)]:
            prize = self._prize(place)
            share = f", ${prize:.2f} ({round(100 * prize / pool)}%)" if prize else ","
            lines.append(f"  {place}: {name} (United States){share}")
        lines.append("")
        prize = self._prize(hero_place)
        if prize:
            lines.append(f"You finished in {ordinal(hero_place)} place and received ${prize:.2f}.")
        else:
            lines.append(
                f"You finished in {ordinal(hero_place)} place (eliminated at hand #{result.eliminated_at.get(HERO, result.last_hand)})."
            )
        return "\n".join(lines) + "\n"


@dataclass
class TourneyResult:
    tourney_no: int
    spec: TourneySpec
    places: list[tuple[str, int]]
    last_hand: int
    started: datetime
    eliminated_at: dict[str, int]


SNG: Final = TourneySpec("SNG", 9, 9, 4.60, 0.40, 1500, 6)
SNG_TURBO: Final = TourneySpec("SNG", 6, 6, 9.20, 0.80, 1500, 5, paid=(0.65, 0.35))
MTT_PAID: Final = (0.25, 0.15, 0.10, 0.07, 0.05, 0.04, 0.03, 0.02, 0.02)
MTT_MIXED_NLH_PLO: Final = TourneySpec("MTT", 9, 90, 5.50, 0.50, 3000, 7, paid=MTT_PAID, mix="Mixed NLH/PLO")
MTT_MIXED_OMAHA: Final = TourneySpec("MTT", 9, 90, 22.00, 2.00, 3000, 7, paid=MTT_PAID, mix="Mixed Omaha H/L")
MTT: Final = TourneySpec(
    "MTT", 9, 120, 10.00, 1.00, 3000, 7, paid=(0.25, 0.15, 0.10, 0.07, 0.05, 0.04, 0.03, 0.02, 0.02)
)


# --------------------------------------------------------------------------
# Winamax Expresso
# --------------------------------------------------------------------------

EXPRESSO_LEVELS: Final = (
    (10, 20),
    (15, 30),
    (20, 40),
    (30, 60),
    (40, 80),
    (50, 100),
    (60, 120),
    (80, 160),
    (100, 200),
    (125, 250),
    (150, 300),
    (200, 400),
    (250, 500),
    (300, 600),
    (400, 800),
    (500, 1000),
)
EXPRESSO_MULTIPLIERS: Final = ((2, 52), (3, 30), (5, 10), (10, 5), (25, 2), (100, 1))
EXPRESSO_BUY_INS: Final = (1, 2, 5, 10)
EXPRESSO_START_STACK: Final = 500
WINAMAX_RESULTS: Final = ("Holdem no limit",)


def euro(amount: float) -> str:
    return f"{amount:.2f}€"


def play_expresso(rng: random.Random, tourney_no: int, started: datetime, opponents: list[Style]) -> tuple[str, str]:
    """One Expresso: three players, winner takes the prize pool. Returns (hands, summary)."""
    buy_in = rng.choice(EXPRESSO_BUY_INS)
    multiplier = rng.choices([m for m, _ in EXPRESSO_MULTIPLIERS], [w for _, w in EXPRESSO_MULTIPLIERS])[0]
    fee = round(buy_in * 0.07, 2)
    net = round(buy_in - fee, 2)
    prize_pool = buy_in * multiplier
    styles = [HERO_STYLE, *opponents[:2]]
    stacks = {style.name: EXPRESSO_START_STACK for style in styles}
    seating = {style.name: index + 1 for index, style in enumerate(styles)}
    by_name = {style.name: style for style in styles}
    alive = [style.name for style in styles]
    button = rng.randrange(3)
    table_id = f"Expresso({EXPRESSO_TOURNEY_ID + tourney_no})#0"
    texts: list[str] = []
    places: list[tuple[str, int]] = []
    when = started
    played = 0
    while len(alive) > 1 and HERO in alive and played < 200:
        level = min(played // 4, len(EXPRESSO_LEVELS) - 1)
        small, big = EXPRESSO_LEVELS[level]
        seats = sorted((Seat(by_name[name], seating[name], stacks[name]) for name in alive), key=lambda s: s.seat)
        button %= len(seats)
        hand = Hand(rng, Rules("holdem", "nl", small, big, 0, tourney=True, winamax=True), seats, button)
        before = {seat.name: seat.stack for seat in seats}
        hand.play(new_deck(rng))
        if hand.aborted:
            break
        played += 1
        when += timedelta(seconds=rng.randint(20, 40))
        header = (
            f'Winamax Poker - Tournament "Expresso" buyIn: {euro(net)} + {euro(fee)} level: {level + 1} - '
            f"HandId: #{EXPRESSO_TOURNEY_ID + tourney_no}-{played}-{int(when.timestamp())} - "
            f"Holdem no limit ({small}/{big}) - {when:%Y/%m/%d %H:%M:%S} UTC"
        )
        table = f"Table: '{table_id}' {3}-max (real money) Seat #{seats[button].seat} is the button"
        texts.append(render_winamax(hand, header, table, before))
        for seat in seats:
            stacks[seat.name] = seat.stack
        if sum(stacks.values()) != EXPRESSO_START_STACK * 3:
            raise AssertionError("chips were created or lost")
        for seat in sorted((s for s in seats if s.stack == 0), key=lambda s: before[s.name], reverse=True):
            places.append((seat.name, len(alive)))
            alive.remove(seat.name)
        button = (button + 1) % max(1, len(alive))
    if len(alive) == 1:
        places.append((alive[0], 1))
    else:
        order = sorted(alive, key=lambda name: stacks[name], reverse=True)
        places.extend((name, index + 1) for index, name in enumerate(order))
    hero_place = next(place for name, place in places if name == HERO)

    level_text = ",".join(f"{small}-{big}:0:90:holdem-no-limit" for small, big in EXPRESSO_LEVELS)
    played_seconds = max(30, int((when - started).total_seconds()))
    lines = [
        f"Winamax Poker - Tournament summary : Expresso({EXPRESSO_TOURNEY_ID + tourney_no})",
        f"Player : {HERO}",
        f"Buy-In : {euro(net)} + {euro(fee)}",
        "Registered players : 3",
        "Mode : sng",
        "Type : sitngo",
        "Speed : turbo",
        "Flight ID : 0",
        f"Levels : Levels : [{level_text}]",
        f"Prizepool : {prize_pool:g}€",
        f"Tournament started {started:%Y/%m/%d %H:%M:%S} UTC",
        f"You played {played_seconds // 60}min {played_seconds % 60}s ",
        f"You finished in {ordinal(hero_place)} place",
    ]
    if hero_place == 1:
        lines.append(f"You won {prize_pool:g}€")
    return "\n\n".join(texts) + "\n", "\n".join(lines) + "\n"


def _winamax_action_lines(hand: Hand) -> list[str]:
    """The pre-flop header, then every action and street. ``previous`` is the bet a raise is measured from."""
    lines = ["*** PRE-FLOP *** "]
    previous = hand.rules.big_blind
    for event in hand.events:
        kind = event[0]
        if kind == "street":
            previous = 0
            lines.append(_street_text(hand, event[1], joined=True))
        elif kind == "act":
            _, seat, verb, added, to, all_in = event
            suffix = " and is all-in" if all_in and verb in {"raise", "bet"} else ""
            if verb in {"fold", "check"}:
                lines.append(f"{seat.name} {verb}s")
            elif verb == "call":
                lines.append(f"{seat.name} calls {added}")
            elif verb == "bet":
                lines.append(f"{seat.name} bets {added}{suffix}")
                previous = to
            else:
                lines.append(f"{seat.name} raises {to - previous} to {to}{suffix}")
                previous = to
    return lines


def _winamax_summary_line(hand: Hand, seat: Seat) -> str | None:
    """A seat's summary line, or None: Winamax lists only players who showed or won."""
    label = "".join(f" ({word})" for word in hand.position(seat))
    prefix = f"Seat {seat.seat}: {seat.name}{label}"
    if seat in hand.shown:
        cards = " ".join(seat.cards)
        detail = describe(seat.cards + hand.board)
        outcome = f"won {seat.result}" if seat.result else "lost"
        return f"{prefix} showed [{cards}] and {outcome} with {detail}"
    return f"{prefix} won {seat.result}" if seat.result else None


def _winamax_collect_lines(hand: Hand) -> list[str]:
    """What each player collected, with a returned bet added to its owner's last line (or alone if he lost)."""
    collected = [[event[1].name, event[2]] for event in hand.events if event[0] == "collect"]
    for event in hand.events:
        if event[0] != "refund":
            continue
        own = [entry for entry in collected if entry[0] == event[1].name]
        if own:
            own[-1][1] += event[2]
        else:
            collected.append([event[1].name, event[2]])
    return [f"{name} collected {amount} from pot" for name, amount in collected]


def render_winamax(hand: Hand, header: str, table_line: str, start_stacks: dict[str, int]) -> str:
    """The Winamax text of one hand."""
    lines = [header, table_line]
    lines += [f"Seat {seat.seat}: {seat.name} ({start_stacks[seat.name]})" for seat in hand.seats]
    lines.append("*** ANTE/BLINDS ***")
    for event in hand.events:
        if event[0] == "post" and event[2] != "ante":
            lines.append(f"{event[1].name} posts {'small' if event[2] == 'sb' else 'big'} blind {event[3]}")
    hero = next(seat for seat in hand.seats if seat.name == HERO)
    lines.append(f"Dealt to {hero.name} [{' '.join(hero.cards)}]")
    lines += _winamax_action_lines(hand)
    if hand.shown:
        lines.append("*** SHOW DOWN ***")
        lines += [
            f"{seat.name} shows [{' '.join(seat.cards)}] ({describe(seat.cards + hand.board)})" for seat in hand.shown
        ]
    lines += _winamax_collect_lines(hand)
    lines.append("*** SUMMARY ***")
    lines.append(f"Total pot {hand.pot} | No rake")
    if hand.board:
        lines.append(f"Board: [{' '.join(hand.board)}]")
    lines += [line for seat in hand.seats if (line := _winamax_summary_line(hand, seat))]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
# Omaha and mixed cash
# --------------------------------------------------------------------------

OMAHA_STAKES: Final = ((5, 10), (10, 25))
OMAHA_STACK_BIG_BLINDS: Final = 100


def cash_fmt(cents: int) -> str:
    return money(cents / 100)


def play_omaha_session(
    rng: random.Random,
    hand_id: int,
    started: datetime,
    count: int,
    mix: str | None,
    opponents: list[Style],
    table: str,
) -> tuple[str, int]:
    """One session of Omaha cash. ``mix`` is None for a plain game or the mix's title."""
    small, big = rng.choice(OMAHA_STAKES)
    styles = [HERO_STYLE, *opponents[:5]]
    button = rng.randrange(6)
    chunks: list[str] = []
    for offset in range(count):
        hand_id += 1
        if mix == "Mixed NLH/PLO":
            game, limit = ("holdem", "nl") if (offset // 8) % 2 == 0 else ("omaha", "pl")
        elif mix == "Mixed Omaha H/L":
            game, limit = ("omaha", "pl") if (offset // 8) % 2 == 0 else ("omaha8", "pl")
        else:
            game, limit = rng.choice((("omaha", "pl"), ("omaha8", "pl")))
        rules = Rules(game, limit, small, big, rake_rate=0.05, rake_cap=big * 5)
        seats = [Seat(style, index + 1, big * OMAHA_STACK_BIG_BLINDS) for index, style in enumerate(styles)]
        hand = Hand(rng, rules, seats, (button + offset) % 6)
        before = {seat.name: seat.stack for seat in seats}
        hand.play(new_deck(rng))
        when = started + timedelta(minutes=offset)
        blinds = f"{cash_fmt(small)}/{cash_fmt(big)} USD"
        if mix:
            header = (
                f"PokerStars Hand #{hand_id}:  {mix} ({(MIX_WORDS[(game, limit)])}, {blinds}) - "
                f"{when:%Y/%m/%d %H:%M:%S} CET [{when:%Y/%m/%d %H:%M:%S} ET]"
            )
        else:
            header = (
                f"PokerStars Hand #{hand_id}:  {GAME_WORDS[(game, limit)]} ({blinds}) - "
                f"{when:%Y/%m/%d %H:%M:%S} CET [{when:%Y/%m/%d %H:%M:%S} ET]"
            )
        table_line = f"Table '{table}' 6-max Seat #{seats[(button + offset) % 6].seat} is the button"
        chunks.append(render_stars(hand, header, table_line, cash_fmt, before, []))
    return "\n".join(chunks), hand_id


# --------------------------------------------------------------------------
# building the corpus
# --------------------------------------------------------------------------


@dataclass
class ExtrasReport:
    """What :func:`generate_extras` wrote, for the tests and the console."""

    stars_files: list[Path] = field(default_factory=list)
    winamax_files: list[Path] = field(default_factory=list)
    summaries: list[Path] = field(default_factory=list)
    omaha_files: list[Path] = field(default_factory=list)
    mixed_files: list[Path] = field(default_factory=list)
    """HORSE, HOSE and 8-Game sessions, dealt by ``make_demo_mixed``."""

    @property
    def hand_files(self) -> list[Path]:
        return [*self.stars_files, *self.winamax_files, *self.omaha_files, *self.mixed_files]


def _opponents(rng: random.Random, count: int) -> list[Style]:
    """``count`` opponents: the roster, then invented names with roster-like tendencies."""
    styles = list(ROSTER)
    rng.shuffle(styles)
    extras = [
        Style(name, *(rng.choice(ROSTER).__dict__[key] for key in Style.__dataclass_fields__ if key != "name"))
        for name in FIELD_NAMES
    ]
    return (styles + extras)[:count]


def generate_extras(
    out_dir: Path,
    seed: int,
    *,
    anchor: datetime | None = None,
    sng: int = 10,
    mtt: int = 4,
    expresso: int = 24,
    omaha_sessions: int = 6,
    mixed_sessions: int = 6,
    omaha_hands: int = 60,
    mixed_mtt: int = 4,
    horse_sessions: int = 3,
    horse_tournaments: int = 5,
) -> ExtrasReport:
    """Write the tournament, lottery and Omaha corpora next to the cash ``hands/``.

    Each corpus has a random generator of its own (``seed`` XOR a constant), so
    the cash files written by ``make_demo_db.generate`` are not affected.
    """
    report = ExtrasReport()
    first_day = (anchor or DEMO_ANCHOR) - timedelta(days=SPAN_DAYS)
    stars_dir = out_dir / "hands_tournaments"
    omaha_dir = out_dir / "hands_omaha"
    winamax_dir = out_dir / "hands_expresso"
    for directory in (stars_dir, omaha_dir, winamax_dir):
        if directory.exists():
            for child in directory.iterdir():
                child.unlink()
        directory.mkdir(parents=True, exist_ok=True)

    # PokerStars sit-and-gos and multi-table tournaments
    rng = random.Random(seed ^ 0x5701)  # nosec B311 - a seeded generator is the point of the demo
    jobs = [(SNG if index % 3 else SNG_TURBO) for index in range(sng)] + [MTT] * mtt
    rng.shuffle(jobs)
    _write_tournaments(
        report, stars_dir, rng, jobs, first_day, (STARS_TOURNEY_HAND_ID, STARS_TOURNEY_ID),
        lambda index, spec, number: f"-{index:03d} T{number} {spec.label}",
    )  # fmt: skip

    # Mixed-game tournaments, on a generator and a hand-id range of their own
    mixed_jobs = [(MTT_MIXED_NLH_PLO, MTT_MIXED_OMAHA)[index % 2] for index in range(mixed_mtt)]
    _write_tournaments(
        report, stars_dir, random.Random(seed ^ 0x3A3A), mixed_jobs, first_day, (MIXED_TOURNEY_HAND_ID, MIXED_TOURNEY_ID),  # nosec B311
        lambda index, spec, number: f"-m{index:02d} T{number} {_slug(spec.mix or '')}",
    )  # fmt: skip

    # Winamax Expresso, the lottery sit-and-go
    rng = random.Random(seed ^ 0xE5E5)  # nosec B311
    for index in range(expresso):
        started = _when(first_day, rng, index, expresso)
        hands_text, summary = play_expresso(rng, index + 1, started, _opponents(rng, 2))
        stem = f"Expresso_{started:%Y%m%d}_{index:03d}"
        (winamax_dir / f"{stem}.txt").write_text(hands_text, encoding="utf-8")
        (winamax_dir / f"{stem}.summary.txt").write_text(summary, encoding="utf-8")
        report.winamax_files.append(winamax_dir / f"{stem}.txt")
        report.summaries.append(winamax_dir / f"{stem}.summary.txt")

    # Omaha, Omaha Hi/Lo and the mixed games
    rng = random.Random(seed ^ 0x0A0A)  # nosec B311
    hand_id = OMAHA_HAND_ID
    sessions = (
        [None] * omaha_sessions
        + ["Mixed NLH/PLO"] * (mixed_sessions // 2)
        + ["Mixed Omaha H/L"] * (mixed_sessions - mixed_sessions // 2)
    )
    for index, mix in enumerate(sessions):
        started = _when(first_day, rng, index, len(sessions))
        table = rng.choice(("Alderamin", "Bellatrix", "Cursa", "Denebola"))
        text, hand_id = play_omaha_session(rng, hand_id, started, omaha_hands, mix, _opponents(rng, 5), table)
        path = omaha_dir / f"HH{started:%Y%m%d}-{index:03d} {table} {_slug(mix or 'Omaha')}.txt"
        path.write_text(text, encoding="utf-8")
        report.omaha_files.append(path)

    # HORSE, HOSE and 8-Game: stud, razz and draw need engines of their own
    from tools import make_demo_mixed  # noqa: PLC0415 - make_demo_mixed imports this module

    make_demo_mixed.generate_mixed(
        out_dir, seed, report, anchor=anchor or DEMO_ANCHOR, sessions=horse_sessions, tournaments=horse_tournaments
    )
    return report


def _slug(text: str) -> str:
    return text.replace(" ", "_").replace("/", "-")


def _when(first_day: datetime, rng: random.Random, index: int, total: int) -> datetime:
    """When the ``index``-th of ``total`` events starts: spread evenly over the span, evenings only."""
    return first_day + timedelta(
        days=index * SPAN_DAYS / max(1, total),
        hours=rng.randint(17, 22),
        minutes=rng.randint(0, 59),
    )


def _write_tournaments(
    report: ExtrasReport,
    directory: Path,
    rng: random.Random,
    jobs: list[TourneySpec],
    first_day: datetime,
    ids: tuple[int, int],
    suffix: Callable[[int, TourneySpec, int], str],
    factory: Callable[..., Tournament] | None = None,
) -> None:
    """Play each tournament in ``jobs`` and write its hands and its summary.

    ``ids`` is the first hand id and the base of the tournament numbers;
    ``suffix`` names the files after the date.
    """
    hand_id, number_base = ids
    for index, spec in enumerate(jobs):
        started = _when(first_day, rng, index, len(jobs))
        number = number_base + rng.randrange(10_000_000)
        tournament = (factory or Tournament)(rng, spec, _opponents(rng, spec.players - 1))
        texts, summary, hand_id, _result = tournament.play(hand_id, number, started)
        name = f"{started:%Y%m%d}{suffix(index, spec, number)}"
        hands_path = directory / f"HH{name}.txt"
        hands_path.write_text("\n".join(texts), encoding="utf-8")
        summary_path = directory / f"TS{name}.summary.txt"
        summary_path.write_text(summary, encoding="utf-8")
        report.stars_files.append(hands_path)
        report.summaries.append(summary_path)


def import_extras(config_path: Path, report: ExtrasReport) -> None:
    """Import the extra hands and their summaries into the database the config points at.

    Unlike the cash corpus these are not one directory of one site: Winamax and
    PokerStars files sit side by side, and the summaries have to be told apart
    from the hands, so each file is handed to the importer on its own and its
    site is detected from its content.
    """
    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer

    config = Config(file=str(config_path))
    database = Database(config)
    importer = Importer(None, {"testData": False, "threads": 1}, config, sql=database.sql)
    importer.database = database
    importer.setCallHud(False)
    for path in [*report.hand_files, *report.summaries]:
        if not importer.addImportFile(str(path), "auto"):
            raise RuntimeError(f"{path.name} was not recognised by any hand history converter")
    importer.runImport()
    database.connection.commit()
    database.disconnect()
    del importer


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=Path.home() / "fpdb-demo")
    parser.add_argument("--seed", type=int, default=20260808)
    args = parser.parse_args(argv)
    report = generate_extras(args.out.expanduser().resolve(), args.seed)
    print(f"{len(report.hand_files)} hand files, {len(report.summaries)} summaries in {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
