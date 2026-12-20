"""Write one invented PokerStars history, with the stacks, bets and pots kept by the code (#1116).

The certification needs stud streets, draws, run-it-twice boards and side pots that the
real parser reads: a hand built by hand for the replay model would skip the importer and
could show a state no history produces. Amounts are whole units (cents in cash games,
chips in tournaments), so no figure is written by hand and the awards must add up to the
pots or the history is refused.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

RANKS = "23456789TJQKA"
SUITS = "cdhs"


class InventedHandError(ValueError):
    """The hand asked for could not have been played."""


@dataclass(frozen=True)
class Table:  # pylint: disable=too-many-instance-attributes  # one per fact of the header
    """What the history's first lines say."""

    number: int
    game: str
    stakes: tuple[int, int]
    max_seats: int
    button: int
    when: str = "2024/03/02 20:15:00"
    #: Tournament number, or 0 for a cash game.
    tournament: int = 0
    level: str = "I"
    mixed: str = ""


@dataclass
class HandText:  # pylint: disable=too-many-instance-attributes  # the state of a hand in play
    """A history being written: each call plays an action and adds its line."""

    table: Table
    #: Each player's name and stack, from seat 1.
    stacks: dict[str, int]
    hero: str = "alice"
    lines: list[str] = field(default_factory=list)
    used: set[str] = field(default_factory=set)
    committed: dict[str, int] = field(default_factory=dict)
    street_bets: dict[str, int] = field(default_factory=dict)
    folded: list[str] = field(default_factory=list)
    to_call: int = 0
    board: list[str] = field(default_factory=list)
    #: The cards each stud player was shown being dealt so far.
    stud_seen: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        table = self.table
        small, big = (self.money(value) for value in table.stakes)
        game = (
            f"{table.mixed} ({table.game})" if table.mixed else f" {table.game}" if not table.tournament else table.game
        )
        if table.tournament:
            opening = (
                f"PokerStars Hand #{table.number}: Tournament #{table.tournament}, $10+$1 USD {game}"
                f" - Level {table.level} ({small}/{big}) - {table.when} ET"
            )
            place = f"Table '{table.tournament} 1' {table.max_seats}-max Seat #{table.button} is the button"
        else:
            opening = f"PokerStars Hand #{table.number}: {game} ({small}/{big} USD) - {table.when} ET"
            place = f"Table 'Certified {table.number % 100}' {table.max_seats}-max Seat #{table.button} is the button"
        self.lines += [opening, place]
        self.lines += [
            f"Seat {seat}: {name} ({self.money(stack)} in chips)"
            for seat, (name, stack) in enumerate(self.stacks.items(), 1)
        ]
        self.committed = dict.fromkeys(self.stacks, 0)

    # -- figures ---------------------------------------------------------------------------------------------------

    def money(self, units: int) -> str:
        """Chips as they are, cents as dollars."""
        return str(units) if self.table.tournament else f"${units // 100}.{units % 100:02d}"

    def cards(self, text: str) -> list[str]:
        """The cards of ``"Ah Kd"``, each dealt once in the hand."""
        dealt = text.split()
        for card in dealt:
            if len(card) != 2 or card[0] not in RANKS or card[1] not in SUITS:
                raise InventedHandError(f"{card} is not a card")
            if card in self.used:
                raise InventedHandError(f"{card} is dealt twice")
            self.used.add(card)
        return dealt

    def _pay(self, name: str, units: int) -> str:
        """Take ``units`` from a stack; what the line adds when that was all of it."""
        if units <= 0 or units > self.stacks[name]:
            raise InventedHandError(f"{name} cannot pay {units} out of {self.stacks[name]}")
        self.stacks[name] -= units
        self.committed[name] += units
        return " and is all-in" if self.stacks[name] == 0 else ""

    # -- before the cards ------------------------------------------------------------------------------------------

    def antes(self, units: int) -> None:
        for name in self.stacks:
            self._pay(name, units)
            self.lines.append(f"{name}: posts the ante {self.money(units)}")

    def blinds(self, small: str, big: str, units: tuple[int, int] | None = None) -> None:
        """The two blinds: the stakes themselves, or ``units`` where the stakes are bet sizes (limit games)."""
        paid = units or self.table.stakes
        for name, kind, value in zip((small, big), ("small", "big"), paid, strict=True):
            self._pay(name, value)
            self.street_bets[name] = value
            self.lines.append(f"{name}: posts {kind} blind {self.money(value)}")
        self.to_call = paid[1]

    # -- cards -----------------------------------------------------------------------------------------------------

    def deal(self, text: str, marker: str = "*** HOLE CARDS ***") -> None:
        """The hero's cards, in a game whose players see no card of the others."""
        self.lines += [marker, f"Dealt to {self.hero} [{' '.join(self.cards(text))}]"]

    def flop_game_street(self, marker: str, text: str) -> None:
        """A street of the board; ``marker`` is FLOP, TURN or RIVER."""
        self._new_street()
        new = " ".join(self.cards(text))
        shown = f"[{' '.join(self.board)}] [{new}]" if self.board else f"[{new}]"
        self.lines.append(f"*** {marker} *** {shown}")
        self.board += new.split()

    def run_twice(self, first: str, second: str) -> None:
        """Both boards of a hand run twice once everybody is all-in."""
        self._new_street()
        self.lines.append("Players agree to Run It Twice")
        for run, text in (("FIRST", first), ("SECOND", second)):
            board = self.cards(text)
            if len(board) != 5:
                raise InventedHandError(f"a run is five cards, not {len(board)}")
            for street, dealt in (("FLOP", 3), ("TURN", 4), ("RIVER", 5)):
                before = f"[{' '.join(board[: dealt - 1])}] " if dealt > 3 else ""
                new = board[:3] if dealt == 3 else board[dealt - 1 : dealt]
                self.lines.append(f"*** {run} {street} *** {before}[{' '.join(new)}]")

    def stud_street(self, marker: str, dealt: dict[str, str]) -> None:
        """A stud street: each player's new cards, after the ones already seen."""
        self._new_street()
        self.lines.append(f"*** {marker} ***")
        seen = self.stud_seen
        for name, text in dealt.items():
            new = " ".join(self.cards(text))
            before = seen.get(name)
            self.lines.append(f"Dealt to {name} " + (f"[{before}] [{new}]" if before else f"[{new}]"))
            seen[name] = f"{before} {new}" if before else new

    def draw_street(self, marker: str) -> None:
        self._new_street()
        self.lines.append(f"*** {marker} ***")

    def _new_street(self) -> None:
        self.street_bets = {}
        self.to_call = 0

    # -- actions ---------------------------------------------------------------------------------------------------

    def fold(self, *names: str) -> None:
        for name in names:
            self.folded.append(name)
            self.lines.append(f"{name}: folds")

    def check(self, *names: str) -> None:
        self.lines += [f"{name}: checks" for name in names]

    def bring_in(self, name: str, units: int) -> None:
        self._pay(name, units)
        self.street_bets[name] = self.to_call = units
        self.lines.append(f"{name}: brings in for {self.money(units)}")

    def bet(self, name: str, units: int) -> None:
        all_in = self._pay(name, units)
        self.street_bets[name] = self.to_call = units
        self.lines.append(f"{name}: bets {self.money(units)}{all_in}")

    def call(self, *names: str) -> None:
        for name in names:
            units = min(self.to_call - self.street_bets.get(name, 0), self.stacks[name])
            all_in = self._pay(name, units)
            self.street_bets[name] = self.street_bets.get(name, 0) + units
            self.lines.append(f"{name}: calls {self.money(units)}{all_in}")

    def raise_to(self, name: str, total: int) -> None:
        by = total - self.to_call
        if by <= 0:
            raise InventedHandError(f"{name} raises to {total}, which is no raise")
        all_in = self._pay(name, total - self.street_bets.get(name, 0))
        self.street_bets[name] = self.to_call = total
        self.lines.append(f"{name}: raises {self.money(by)} to {self.money(total)}{all_in}")

    def discard(self, name: str, count: int, thrown: str = "", kept: str = "", drawn: str = "") -> None:
        """A draw; the hero's shows which cards went and which came."""
        if not count:
            self.lines.append(f"{name}: stands pat" + (f" on [{kept}]" if kept else ""))
            return
        cards = f"{count} card{'s' if count > 1 else ''}"
        self.lines.append(f"{name}: discards {cards}" + (f" [{thrown}]" if thrown else ""))
        if drawn:
            self.lines.append(f"Dealt to {name} [{kept}] [{' '.join(self.cards(drawn))}]")

    # -- the end ---------------------------------------------------------------------------------------------------

    def pots(self) -> list[tuple[int, list[str]]]:
        """The main pot then the side pots: each one's units and who may win it."""
        live = [name for name in self.stacks if name not in self.folded]
        levels = sorted({self.committed[name] for name in live})
        pots, below = [], 0
        for level in levels:
            units = sum(max(0, min(paid, level) - below) for paid in self.committed.values())
            pots.append((units, [name for name in live if self.committed[name] >= level]))
            below = level
        return pots

    def uncalled(self) -> None:
        """Give back what nobody matched of the biggest bet."""
        ranked = sorted(self.committed.items(), key=lambda item: -item[1])
        (name, most), (_other, second) = ranked[:2]
        if most > second:
            self.committed[name] -= most - second
            self.stacks[name] += most - second
            self.lines.append(f"Uncalled bet ({self.money(most - second)}) returned to {name}")

    def showdown(self, shown: Sequence[tuple[str, str, str]]) -> None:
        """Who shows what, as (name, cards, description); cards not dealt before are counted as dealt now."""
        self.lines.append("*** SHOW DOWN ***")
        for name, text, description in shown:
            self.cards(" ".join(card for card in text.split() if card not in self.used))
            self.lines.append(f"{name}: shows [{text}] ({description})")

    def collect(self, *winners: Sequence[str]) -> str:
        """Share each pot between its winners, main pot first, and finish the history."""
        pots = self.pots()
        if len(winners) != len(pots):
            raise InventedHandError(f"{len(pots)} pots, {len(winners)} lists of winners")
        won: dict[str, int] = {}
        for index, ((units, entitled), names) in enumerate(zip(pots, winners, strict=True)):
            if set(names) - set(entitled):
                raise InventedHandError(f"{names} cannot win pot {index}")
            pot = "pot" if len(pots) == 1 else "main pot" if not index else f"side pot-{index}"
            for rank, name in enumerate(names):
                share = units // len(names) + (1 if rank < units % len(names) else 0)
                won[name] = won.get(name, 0) + share
                self.lines.append(f"{name} collected {self.money(share)} from {pot}")
        total = sum(units for units, _entitled in pots)
        if sum(won.values()) != total or total != sum(self.committed.values()):
            raise InventedHandError("what was won is not what was paid")
        for name, units in won.items():
            self.stacks[name] += units
        self.lines += ["*** SUMMARY ***", f"Total pot {self.money(total)} | Rake {self.money(0)}"]
        if self.board:
            self.lines.append(f"Board [{' '.join(self.board)}]")
        for seat, name in enumerate(self.stacks, 1):
            if name in won:
                self.lines.append(f"Seat {seat}: {name} collected ({self.money(won[name])})")
            else:
                self.lines.append(f"Seat {seat}: {name} folded")
        return "\n".join(self.lines) + "\n"
