"""The invented hands the replayer is certified on, and what each one is there to show (#1116).

One hand per game family and table size, all with invented players, plus a mixed-game
tournament long enough to fill the Tournament Viewer. They are written as PokerStars
histories and go through the real importer (:mod:`tools.replayer_certification.hand_text`).
"""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from tools.replayer_certification.hand_text import RANKS, SUITS, HandText, Table

NAMES = ("alice", "bob", "carol", "dave", "erin", "frank", "grace", "heidi", "ivan", "judy")
LONG_NAMES = (
    "alice",
    "TheLongestNickname42",
    "bob",
    "carol",
    "dave_the_grinder_88",
    "erin",
    "frank",
    "grace",
    "heidi",
)
NINE_MAX_TOURNAMENT = 900000009
MIXED_TOURNAMENT = 900000001

#: The steps a scenario is rendered at.
BUSY = "busy"  # the most amounts in front of the players at once
LAST_ACTION = "last-action"
END = "end"
STEPS = (BUSY, LAST_ACTION, END)


def _stacks(names: tuple[str, ...], units: int) -> dict[str, int]:
    return dict.fromkeys(names, units)


# -- board games -------------------------------------------------------------------------------------------------


def holdem_2max() -> str:
    hand = HandText(Table(7001, "Hold'em No Limit", (50, 100), 2, 1), _stacks(NAMES[:2], 10000))
    hand.blinds("alice", "bob")
    hand.deal("Ah Kh")
    hand.raise_to("alice", 300)
    hand.call("bob")
    hand.flop_game_street("FLOP", "2h Th 9c")
    hand.check("bob")
    hand.bet("alice", 400)
    hand.call("bob")
    hand.flop_game_street("TURN", "Qd")
    hand.check("bob", "alice")
    hand.flop_game_street("RIVER", "Jh")
    hand.bet("bob", 900)
    hand.raise_to("alice", 2700)
    hand.call("bob")
    hand.showdown([("alice", "Ah Kh", "a flush, Ace high"), ("bob", "Qs Js", "two pair, Queens and Jacks")])
    return hand.collect(["alice"])


def holdem_6max() -> str:
    hand = HandText(Table(7002, "Hold'em No Limit", (50, 100), 6, 4), _stacks(NAMES[:6], 10000))
    hand.blinds("erin", "frank")
    hand.deal("Ah Kd")
    hand.raise_to("alice", 300)
    hand.fold("bob")
    hand.call("carol")
    hand.fold("dave", "erin")
    hand.call("frank")
    hand.flop_game_street("FLOP", "2c Ac 9d")
    hand.check("frank")
    hand.bet("alice", 650)
    hand.call("carol")
    hand.fold("frank")
    hand.flop_game_street("TURN", "Qs")
    hand.check("alice")
    hand.bet("carol", 1400)
    hand.call("alice")
    hand.flop_game_street("RIVER", "3h")
    hand.check("alice", "carol")
    hand.showdown([("alice", "Ah Kd", "a pair of Aces"), ("carol", "Qh Js", "a pair of Queens")])
    return hand.collect(["alice"])


def holdem_9max_tournament() -> str:
    """Long names, seven-figure stacks and antes: what crowds a seat panel and the header."""
    stacks = (1245000, 2350500, 410000, 98500, 1875250, 640000, 305750, 1120000, 75000)
    hand = HandText(
        Table(7003, "Hold'em No Limit", (10000, 20000), 9, 1, tournament=NINE_MAX_TOURNAMENT, level="XXIV"),
        dict(zip(LONG_NAMES, stacks, strict=True)),
    )
    hand.antes(2500)
    hand.blinds("TheLongestNickname42", "bob")
    hand.deal("As Ad")
    hand.fold("carol")
    hand.raise_to("dave_the_grinder_88", 45000)
    hand.fold("erin")
    hand.call("frank")
    hand.fold("grace", "heidi")
    hand.call("alice")
    hand.fold("TheLongestNickname42")
    hand.call("bob")
    hand.flop_game_street("FLOP", "Ah 7d 7c")
    hand.check("bob")
    hand.bet("dave_the_grinder_88", 115000)
    hand.fold("frank")
    hand.raise_to("alice", 300000)
    hand.fold("bob")
    hand.raise_to("dave_the_grinder_88", 1827750)
    hand.call("alice")
    hand.uncalled()
    hand.flop_game_street("TURN", "2s")
    hand.flop_game_street("RIVER", "Kc")
    hand.showdown(
        [
            ("dave_the_grinder_88", "Kd Kh", "a full house, Kings full of Sevens"),
            ("alice", "As Ad", "a full house, Aces full of Sevens"),
        ]
    )
    return hand.collect(["alice"])


def holdem_10max() -> str:
    """Ten seats and eight bets at once."""
    hand = HandText(Table(7004, "Hold'em No Limit", (50, 100), 10, 8), _stacks(NAMES, 10000))
    hand.blinds("ivan", "judy")
    hand.deal("Jc Jd")
    hand.call("alice", "bob")
    hand.raise_to("carol", 500)
    hand.call("dave", "erin")
    hand.fold("frank")
    hand.call("grace", "heidi", "ivan")
    hand.fold("judy")
    hand.call("alice", "bob")
    hand.flop_game_street("FLOP", "Js 8h 4d")
    hand.check("ivan")
    hand.bet("alice", 2000)
    hand.fold("bob")
    hand.call("carol", "dave")
    hand.fold("erin", "grace")
    hand.call("heidi")
    hand.fold("ivan")
    hand.flop_game_street("TURN", "8c")
    hand.bet("alice", 7500)
    hand.call("carol")
    hand.fold("dave", "heidi")
    hand.flop_game_street("RIVER", "2s")
    hand.showdown(
        [("alice", "Jc Jd", "a full house, Jacks full of Eights"), ("carol", "Qc Qh", "two pair, Queens and Eights")]
    )
    return hand.collect(["alice"])


def plo_side_pots_10max() -> str:
    """Ten PLO seats, two players all-in for less: the main pot and two side pots."""
    stacks = (40000, 6000, 15000, 40000, 20000, 20000, 20000, 20000, 20000, 20000)
    hand = HandText(Table(7005, "Omaha Pot Limit", (100, 200), 10, 8), dict(zip(NAMES, stacks, strict=True)))
    hand.blinds("ivan", "judy")
    hand.deal("Ah Kh Qs Js")
    hand.raise_to("alice", 700)
    hand.raise_to("bob", 2400)
    hand.raise_to("carol", 7500)
    hand.call("dave")
    hand.fold("erin", "frank", "grace", "heidi", "ivan", "judy")
    hand.call("alice", "bob")
    hand.flop_game_street("FLOP", "Tc 9h 2h")
    hand.bet("alice", 10000)
    hand.call("carol", "dave")
    hand.flop_game_street("TURN", "5d")
    hand.bet("alice", 5000)
    hand.call("dave")
    hand.flop_game_street("RIVER", "3c")
    hand.check("alice", "dave")
    hand.showdown(
        [
            ("alice", "Ah Kh Qs Js", "high card Ace"),
            ("dave", "Ad Qd 8s 7s", "high card Ace - lower kicker"),
            ("carol", "9s 9d Kc 6c", "three of a kind, Nines"),
            ("bob", "Ts Td 4c 4s", "three of a kind, Tens"),
        ]
    )
    return hand.collect(["bob"], ["carol"], ["alice"])


def plo5_6max() -> str:
    """Five cards each: the widest hands a board game deals here."""
    hand = HandText(Table(7006, "5 Card Omaha Pot Limit", (100, 200), 6, 6), _stacks(NAMES[:6], 20000))
    hand.blinds("alice", "bob")
    hand.deal("Ad Kd Qc Jc Tc")
    hand.call("carol")
    hand.raise_to("dave", 900)
    hand.call("erin")
    hand.fold("frank")
    hand.call("alice", "bob", "carol")
    hand.flop_game_street("FLOP", "9c 8c 2d")
    hand.check("alice", "bob", "carol")
    hand.bet("dave", 3000)
    hand.fold("erin")
    hand.call("alice", "bob")
    hand.fold("carol")
    hand.flop_game_street("TURN", "4h")
    hand.check("alice", "bob", "dave")
    hand.flop_game_street("RIVER", "7c")
    hand.bet("alice", 6000)
    hand.fold("bob")
    hand.call("dave")
    hand.showdown(
        [
            ("alice", "Ad Kd Qc Jc Tc", "a straight flush, Seven to Jack"),
            ("dave", "As Ah 9h 9d 3s", "three of a kind, Nines"),
        ]
    )
    return hand.collect(["alice"])


def run_it_twice_6max() -> str:
    """Two boards, a different winner on each."""
    hand = HandText(Table(7007, "Omaha Pot Limit", (100, 200), 6, 6), _stacks(NAMES[:6], 10000))
    hand.blinds("alice", "bob")
    hand.deal("As Ks Qh Jh")
    hand.fold("carol", "dave", "erin", "frank")
    hand.raise_to("alice", 600)
    hand.raise_to("bob", 1800)
    hand.raise_to("alice", 5400)
    hand.raise_to("bob", 10000)
    hand.call("alice")
    hand.run_twice("2s 7s 3s 4d 5h", "9h 2d Kc 6h 3c")
    hand.showdown([("alice", "As Ks Qh Jh", "a flush, Ace high"), ("bob", "9c 9d 8c 8d", "three of a kind, Nines")])
    return hand.collect(["alice", "bob"])


# -- stud and draw -----------------------------------------------------------------------------------------------


def stud8_8max(table: Table | None = None, stacks: dict[str, int] | None = None) -> HandText:
    """Eight seats of seven cards, a high half and a low half."""
    hand = HandText(
        table or Table(7008, "7 Card Stud Hi/Lo Limit", (100, 200), 8, 1), stacks or _stacks(NAMES[:8], 5000)
    )
    small, big = hand.table.stakes
    hand.antes(small // 10)
    ups = dict(zip(NAMES[:8], ("Ah 2h 3d", "Kd", "8s", "Jc", "9d", "Ts", "2c", "Qh"), strict=True))
    hand.stud_street("3rd STREET", {name: ups[name] for name in hand.stacks})
    last = list(hand.stacks)[-1]
    if last == "heidi":
        hand.bring_in("grace", small // 2)
        hand.fold("heidi")
    else:  # fewer seats: the lowest card up is the hero's
        hand.bring_in("alice", small // 2)
    if last == "heidi":
        hand.raise_to("alice", small)
        hand.call("bob")
        hand.fold("carol", "dave", "erin", "frank")
        hand.call("grace")
    else:
        hand.raise_to("bob", small)
        hand.fold(*[name for name in hand.stacks if name not in {"alice", "bob"}])
        hand.call("alice")
    third = last == "heidi"
    hand.stud_street("4th STREET", {"alice": "4c", "bob": "Kc"} | ({"grace": "5h"} if third else {}))
    hand.bet("bob", small)
    hand.call(*(["grace", "alice"] if third else ["alice"]))
    hand.stud_street("5th STREET", {"alice": "Ks", "bob": "7d"} | ({"grace": "6s"} if third else {}))
    hand.bet("bob", big)
    hand.call(*(["grace", "alice"] if third else ["alice"]))
    hand.stud_street("6th STREET", {"alice": "5s", "bob": "7h"} | ({"grace": "Tc"} if third else {}))
    hand.bet("bob", big)
    if third:
        hand.fold("grace")
    hand.raise_to("alice", 2 * big)
    hand.call("bob")
    hand.stud_street("RIVER", {"alice": "9c"})
    hand.check("bob")
    hand.bet("alice", big)
    hand.call("bob")
    hand.showdown(
        [
            ("alice", "Ah 2h 3d 4c Ks 5s 9c", "HI: a straight, Ace to Five; LO: 5,4,3,2,A"),
            ("bob", "Kh 7s Kd Kc 7d 7h 2d", "HI: a full house, Kings full of Sevens"),
        ]
    )
    return hand


def razz_8max(table: Table | None = None, stacks: dict[str, int] | None = None) -> HandText:
    """Eight seats; the hero's seven-six beats another seven-six."""
    hand = HandText(table or Table(7009, "Razz Limit", (100, 200), 8, 1), stacks or _stacks(NAMES[:8], 5000))
    small, big = hand.table.stakes
    hand.antes(small // 10)
    ups = dict(zip(NAMES[:8], ("Ac 2d 4s", "Kh", "7c", "Qc", "5d", "Js", "8h", "Td"), strict=True))
    hand.stud_street("3rd STREET", {name: ups[name] for name in hand.stacks})
    hand.bring_in("bob", small // 2)
    hand.raise_to("carol", small)
    hand.fold("dave")
    hand.call("erin")
    hand.fold(*[name for name in ("frank", "grace", "heidi") if name in hand.stacks])
    hand.call("alice")
    hand.fold("bob")
    hand.stud_street("4th STREET", {"alice": "6h", "carol": "3s", "erin": "Jd"})
    hand.bet("alice", small)
    hand.call("carol")
    hand.fold("erin")
    hand.stud_street("5th STREET", {"alice": "8c", "carol": "9s"})
    hand.bet("alice", big)
    hand.call("carol")
    hand.stud_street("6th STREET", {"alice": "Qd", "carol": "2s"})
    hand.bet("carol", big)
    hand.call("alice")
    hand.stud_street("RIVER", {"alice": "7h"})
    hand.check("carol")
    hand.bet("alice", big)
    hand.call("carol")
    hand.showdown(
        [
            ("alice", "Ac 2d 4s 6h 8c Qd 7h", "Lo: 7,6,4,2,A"),
            ("carol", "5h 6c 7c 3s 9s 2s Kd", "Lo: 7,6,5,3,2"),
        ]
    )
    return hand


def triple_draw_6max() -> str:
    """Three draws: the hero throws one card, then one more, then stands pat."""
    hand = HandText(Table(7010, "Triple Draw 2-7 Lowball Limit", (100, 200), 6, 6), _stacks(NAMES[:6], 5000))
    hand.blinds("alice", "bob", (50, 100))
    hand.deal("2c 3d 4s 7h Kd", "*** DEALING HANDS ***")
    hand.fold("carol")
    hand.raise_to("dave", 200)
    hand.call("erin")
    hand.fold("frank")
    hand.call("alice")
    hand.fold("bob")
    hand.draw_street("FIRST DRAW")
    hand.discard("alice", 1, "Kd", "2c 3d 4s 7h", "9s")
    hand.discard("dave", 2)
    hand.discard("erin", 1)
    hand.check("alice")
    hand.bet("dave", 100)
    hand.call("erin", "alice")
    hand.draw_street("SECOND DRAW")
    hand.discard("alice", 1, "9s", "2c 3d 4s 7h", "5c")
    hand.discard("dave", 0)
    hand.discard("erin", 1)
    hand.bet("alice", 200)
    hand.raise_to("dave", 400)
    hand.fold("erin")
    hand.call("alice")
    hand.draw_street("THIRD DRAW")
    hand.discard("alice", 0, kept="2c 3d 4s 7h 5c")
    hand.discard("dave", 0)
    hand.bet("alice", 200)
    hand.call("dave")
    hand.showdown([("alice", "2c 3d 4s 7h 5c", "Lo: 7,5,4,3,2"), ("dave", "8d 6c 4h 3h 2s", "Lo: 8,6,4,3,2")])
    return hand.collect(["alice"])


# -- the mixed tournament ----------------------------------------------------------------------------------------

MIXED_GAMES = (
    "Hold'em Limit",
    "Omaha Hi/Lo Limit",
    "Razz Limit",
    "7 Card Stud Limit",
    "7 Card Stud Hi/Lo Limit",
)
HANDS_PER_GAME = 4
MIXED_PLAYERS = NAMES[:6]


def mixed_tournament() -> list[str]:
    """Twenty hands of HORSE, four per game: Razz gives way to Stud, then Stud to Stud Hi/Lo.

    The stacks carry over from hand to hand. The last Razz hand and the first Stud Hi/Lo one
    are played out; the others end on a fold, so none needs its winner worked out.
    """
    rng = random.Random(1116)  # nosec B311  # cards of an invented hand, not a secret  # nosemgrep
    started = datetime(2024, 3, 2, 21, 0, 0)  # noqa: DTZ001  # the history's own local time
    stacks = _stacks(MIXED_PLAYERS, 30000)
    histories = []
    for index in range(HANDS_PER_GAME * len(MIXED_GAMES)):
        game = MIXED_GAMES[index // HANDS_PER_GAME]
        when = (started + timedelta(minutes=2 * index)).strftime("%Y/%m/%d %H:%M:%S")
        table = Table(
            8001 + index,
            game,
            (400, 800),
            8,
            index % len(MIXED_PLAYERS) + 1,
            when=when,
            tournament=MIXED_TOURNAMENT,
            level="IV",
            mixed="HORSE",
        )
        if index == 3 * HANDS_PER_GAME - 1:
            hand = razz_8max(table, stacks)
            history = hand.collect(["alice"])
        elif index == 4 * HANDS_PER_GAME:
            hand = stud8_8max(table, stacks)
            history = hand.collect(["alice", "bob"])
        else:
            hand = HandText(table, stacks)
            play = _short_board_hand if index < 2 * HANDS_PER_GAME else _short_stud_hand
            history = play(hand, rng, hero_wins=index % 3 != 1)
        stacks = hand.stacks
        histories.append(history)
    return histories


def _deck(rng: random.Random) -> list[str]:
    deck = [rank + suit for rank in RANKS for suit in SUITS]
    rng.shuffle(deck)
    return deck


def _short_board_hand(hand: HandText, rng: random.Random, *, hero_wins: bool) -> str:
    """A limit hand of the hero against one caller, over on the turn."""
    small, big = hand.table.stakes
    names = list(hand.stacks)
    order = names[hand.table.button :] + names[: hand.table.button]
    rival = next(name for name in order if name not in {"alice", order[0], order[1]})
    deck = _deck(rng)
    count = 4 if hand.table.game.startswith("Omaha") else 2
    hand.blinds(order[0], order[1], (small // 2, small))
    hand.deal(" ".join(deck[:count]))
    for name in order[2:] + order[:2]:
        if name not in {"alice", rival}:
            hand.fold(name)
        elif hand.street_bets.get(name, 0) < hand.to_call:
            hand.call(name)
        else:
            hand.check(name)
    hand.flop_game_street("FLOP", " ".join(deck[count : count + 3]))
    hand.bet("alice", small)
    hand.call(rival)
    hand.flop_game_street("TURN", deck[count + 3])
    winner, loser = ("alice", rival) if hero_wins else (rival, "alice")
    hand.bet(winner, big)
    hand.fold(loser)
    hand.uncalled()
    return hand.collect([winner])


def _short_stud_hand(hand: HandText, rng: random.Random, *, hero_wins: bool) -> str:
    """A stud hand of the hero against one caller, over on fifth street."""
    small, big = hand.table.stakes
    names = list(hand.stacks)
    deck = _deck(rng)
    ups = dict(zip(names, deck[:6], strict=True))
    razz = hand.table.game.startswith("Razz")
    order = sorted(names, key=lambda name: RANKS.index(ups[name][0]) * 4 + SUITS.index(ups[name][1]))
    opener = order[-1 if razz else 0]
    rival = next(name for name in names if name not in {"alice", opener})
    hand.antes(small // 10)
    hand.stud_street(
        "3rd STREET", {name: f"{deck[6]} {deck[7]} {up}" if name == "alice" else up for name, up in ups.items()}
    )
    hand.bring_in(opener, small // 2)
    start = names.index(opener)
    for name in names[start + 1 :] + names[:start]:
        if name not in {"alice", rival}:
            hand.fold(name)
        elif hand.to_call < small:
            hand.raise_to(name, small)
        else:
            hand.call(name)
    if opener == "alice":
        hand.call("alice")
    else:
        hand.fold(opener)
    hand.stud_street("4th STREET", {"alice": deck[8], rival: deck[9]})
    hand.bet("alice", small)
    hand.call(rival)
    hand.stud_street("5th STREET", {"alice": deck[10], rival: deck[11]})
    winner, loser = ("alice", rival) if hero_wins else (rival, "alice")
    hand.bet(winner, big)
    hand.fold(loser)
    hand.uncalled()
    return hand.collect([winner])


# -- what no importer here reads from a PokerStars history -------------------------------------------------------


def double_board_bomb_pot() -> Any:
    """Two boards dealt together. PokerStars histories have no such hand: it is given to the model as parsed."""
    from fpdb_3_legacy.replay_skin_preview import SyntheticHand

    streets = ["BLINDSANTES", "PREFLOP", "FLOP1", "FLOP2", "TURN1", "TURN2", "RIVER1", "RIVER2"]
    names = NAMES[:6]
    return SyntheticHand(
        allStreets=streets,
        actionStreets=streets,
        handid="7011",
        sitename="Synthetic",
        hero="alice",
        dealt=4,
        bombPot=3000,
        gametype={
            "type": "ring",
            "base": "hold",
            "category": "omahahi",
            "limitType": "pl",
            "sb": "1.00",
            "bb": "2.00",
            "currency": "USD",
        },
        maxseats=6,
        buttonpos=6,
        players=[(seat, name, "200.00", None, None) for seat, name in enumerate(names, 1)],
        cards={"alice": ["Ah", "Kh", "Qs", "Js"]},
        pot=SimpleNamespace(returned={}, stp=0, pots=[]),
        collectees={"alice": Decimal("130.00")},
        board={
            "FLOP1": ["Tc", "9h", "2h"],
            "FLOP2": ["Ks", "Kd", "4c"],
            "TURN1": ["8d"],
            "TURN2": ["7s"],
            "RIVER1": ["3c"],
            "RIVER2": ["5d"],
        },
        actions={
            "BLINDSANTES": [(name, "ante", Decimal("5.00")) for name in names],
            "PREFLOP": [],
            "FLOP1": [
                ("alice", "bets", Decimal("25.00")),
                ("bob", "calls", Decimal("25.00")),
                ("carol", "calls", Decimal("25.00")),
                ("dave", "folds"),
                ("erin", "calls", Decimal("25.00")),
                ("frank", "folds"),
            ],
            "FLOP2": [],
            "TURN1": [],
            "TURN2": [],
            "RIVER1": [],
            "RIVER2": [],
        },
    )


# -- the list ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Scenario:
    """One hand to look at: where it comes from, and what must be right on it."""

    #: The number of the stored hand, or a function for a hand given to the model as parsed.
    hand: int | Callable[[], Any]
    shows: str
    seats: int
    boards: int = 1
    pots_at_end: int = 1
    steps: tuple[str, ...] = STEPS
    tournament: bool = False


SCENARIOS: dict[str, Scenario] = {
    "holdem-2max": Scenario(7001, "heads-up, a raise on the river", 2),
    "holdem-6max": Scenario(7002, "six seats, two folded hands", 6),
    "holdem-9max-tournament": Scenario(7003, "long names and stacks, antes, the header", 9, tournament=True),
    "holdem-10max": Scenario(7004, "ten seats, eight bets at once", 10),
    "plo-side-pots-10max": Scenario(7005, "ten seats, four cards each, two side pots", 10, pots_at_end=3),
    "plo5-6max": Scenario(7006, "five cards each", 6),
    "run-it-twice-6max": Scenario(7007, "two runs, two winners", 6, boards=2),
    "double-board-6max": Scenario(double_board_bomb_pot, "a bomb pot on two boards", 6, boards=2),
    "stud8-8max": Scenario(7008, "eight seats, seven cards, a high and a low half", 8, boards=0),
    "razz-8max": Scenario(7009, "eight seats, the down cards apart from the up cards", 8, boards=0),
    "triple-draw-6max": Scenario(7010, "three draws, the hero's discards", 6, boards=0),
    "mixed-razz": Scenario(8012, "HORSE tournament: the last Razz hand", 6, boards=0, tournament=True),
    "mixed-stud": Scenario(8013, "the next hand: Stud Hi", 6, boards=0, tournament=True),
    "mixed-stud8": Scenario(8017, "four hands later: Stud Hi/Lo", 6, boards=0, tournament=True),
}


def histories() -> dict[str, str]:
    """Every history to import, by file name."""
    cash = [
        holdem_2max(),
        holdem_6max(),
        holdem_10max(),
        plo_side_pots_10max(),
        plo5_6max(),
        run_it_twice_6max(),
        stud8_8max().collect(["bob", "alice"]),
        razz_8max().collect(["alice"]),
        triple_draw_6max(),
    ]
    return {
        "certified-cash.txt": "\n\n".join(cash),
        "certified-9max-tournament.txt": holdem_9max_tournament(),
        "certified-mixed-tournament.txt": "\n\n".join(mixed_tournament()),
    }
