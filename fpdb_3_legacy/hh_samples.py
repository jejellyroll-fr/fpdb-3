"""Small, invented, offline PokerStars examples for the learning preview (#1683).

These hands are constructed for the application. No source history is used.
"""

from __future__ import annotations

from dataclasses import dataclass

from fpdb_3_legacy.i18n import N_


@dataclass(frozen=True)
class Sample:
    label: str
    text: str


def _header(number: int, game: str) -> str:
    return (
        f"PokerStars Hand #{880000000000 + number}: Tournament #9900000001, $10+$1 USD "
        f"{game} - Level I (20/40) - 2024/01/15 12:00:00 ET\n"
        "Table '9900000001 3' 8-max"
    )


_SEATS = "Seat 1: Alice (1500 in chips)\nSeat 2: Bob (1500 in chips)\nSeat 3: Charlie (1500 in chips)\n"

_STUD = (
    "\nSeat 1: Alice (1500 in chips)\nSeat 2: Bob (1500 in chips)\nSeat 3: Charlie (1500 in chips)\n"
    "Alice: posts the ante 5\nBob: posts the ante 5\nCharlie: posts the ante 5\n"
    "*** 3rd STREET ***\nDealt to Alice [Qd]\nDealt to Bob [Jh]\nDealt to Charlie [5c 9s Kh]\n"
    "Charlie: brings in for 10\nAlice: folds\nBob: folds\nUncalled bet (10) returned to Charlie\n"
    "Charlie collected 15 from pot\nCharlie: doesn't show hand\n"
    "*** SUMMARY ***\nTotal pot 15 | Rake 0\n"
    "Seat 1: Alice folded on the 3rd Street (didn't bet)\n"
    "Seat 2: Bob folded on the 3rd Street (didn't bet)\nSeat 3: Charlie collected (15)\n"
)

_HOLDEM = (
    " Seat #1 is the button\n" + _SEATS + "Bob: posts small blind 10\nCharlie: posts big blind 20\n"
    "*** HOLE CARDS ***\nDealt to Charlie [As Kd]\nAlice: folds\nBob: calls 10\nCharlie: checks\n"
    "*** FLOP *** [2c 7d Th]\nBob: checks\nCharlie: bets 20\nBob: folds\n"
    "Uncalled bet (20) returned to Charlie\nCharlie collected 40 from pot\nCharlie: doesn't show hand\n"
    "*** SUMMARY ***\nTotal pot 40 | Rake 0\nBoard [2c 7d Th]\n"
    "Seat 1: Alice (button) folded before Flop (didn't bet)\n"
    "Seat 2: Bob (small blind) folded on the Flop\nSeat 3: Charlie (big blind) collected (40)\n"
)

_DRAW = (
    " Seat #1 is the button\n" + _SEATS + "Bob: posts small blind 10\nCharlie: posts big blind 20\n"
    "*** DEALING HANDS ***\nDealt to Charlie [2c 3d 4h 5s 9c]\n"
    "Alice: calls 20\nBob: calls 10\nCharlie: checks\n"
    "*** FIRST DRAW ***\nAlice: stands pat\nBob: discards 1 card\nCharlie: discards 1 card\n"
    "Dealt to Charlie [2c 3d 4h 5s] [7c]\nAlice: checks\nBob: checks\nCharlie: checks\n"
    "*** SECOND DRAW ***\nAlice: stands pat\nBob: discards 2 cards\nCharlie: stands pat\n"
    "Alice: checks\nBob: checks\nCharlie: checks\n"
    "*** THIRD DRAW ***\nAlice: stands pat\nBob: stands pat\nCharlie: stands pat\n"
    "Alice: folds\nBob: folds\nCharlie: bets 20\nUncalled bet (20) returned to Charlie\n"
    "Charlie collected 60 from pot\nCharlie: doesn't show hand\n"
    "*** SUMMARY ***\nTotal pot 60 | Rake 0\n"
    "Seat 1: Alice (button) folded on the 3rd Draw\n"
    "Seat 2: Bob (small blind) folded on the 3rd Draw\nSeat 3: Charlie (big blind) collected (60)\n"
)

HORSE = (
    _header(1, "HORSE (Razz Limit)")
    + _STUD
    + "\n\n"
    + _header(2, "HORSE (7 Card Stud Limit)")
    + _STUD
    + "\n\n"
    + _header(3, "HORSE (Hold'em Limit)")
    + _HOLDEM
)
EIGHT_GAME = (
    _header(4, "8-Game (Triple Draw 2-7 Lowball Limit)")
    + _DRAW
    + "\n\n"
    + _header(5, "8-Game (Hold'em Limit)")
    + _HOLDEM
)
AMBIGUOUS = _header(6, "HORSE (7 Card Stud Limit)") + _STUD.replace("Dealt to Alice [Qd]", "Dealt to Alice [Qd 2s 3h]")

SAMPLES = (
    Sample(N_("HORSE — Razz, Stud and Hold’em"), HORSE),
    Sample(N_("8-Game — Triple Draw"), EIGHT_GAME),
    Sample(N_("Ambiguous private deal — blocked"), AMBIGUOUS),
)
