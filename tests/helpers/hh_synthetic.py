"""Hand-written synthetic PokerStars tournament hands for the batch anonymizer.

No line comes from a real history: names, identifiers, dates and cards are
invented. Each hand is deliberately small, so a test can state its expected
values by hand instead of reading them back from the code under test.

Seats: 1 Alice, 2 Bob, 3 Charlie (hero), 4 David, 5 Emma.
"""

from __future__ import annotations

HERO_NAME = "Charlie"
PLAYERS = ("Alice", "Bob", "Charlie", "David", "Emma")
TOURNAMENT_ID = "9900000001"
TABLE_NUMBER = "3"
HAND_IDS = ("880000000001", "880000000002", "880000000003")
BUY_IN = "$10+$1 USD"


def _header(hand_id: str, game: str, level: str, when: str) -> str:
    return f"PokerStars Hand #{hand_id}: Tournament #{TOURNAMENT_ID}, {BUY_IN} {game} - Level {level} - {when} ET\n"


def _seats(table_line: str) -> str:
    return table_line + "".join(f"Seat {seat}: {name} (1500 in chips)\n" for seat, name in enumerate(PLAYERS, start=1))


# 3rd street: Charlie alone receives three cards. Expected: Charlie is hero,
# the four opponents stay distinct. Charlie brings in nothing; Bob (Jh is the
# lowest up card after none lower) is not relevant to the assertions below.
STUD_HI_HAND = (
    _header(HAND_IDS[0], "HORSE (7 Card Stud Limit)", "I (20/40)", "2024/01/15 12:00:00")
    + _seats(f"Table '{TOURNAMENT_ID} {TABLE_NUMBER}' 8-max\n")
    + "Alice: posts the ante 5\n"
    "Bob: posts the ante 5\n"
    "Charlie: posts the ante 5\n"
    "David: posts the ante 5\n"
    "Emma: posts the ante 5\n"
    "*** 3rd STREET ***\n"
    "Dealt to Alice [Ad]\n"
    "Dealt to Bob [Jh]\n"
    "Dealt to Charlie [5c 9s Kh]\n"
    "Dealt to David [Qd]\n"
    "Dealt to Emma [8d]\n"
    "Emma: brings in for 10\n"
    "Alice: folds\n"
    "Bob: folds\n"
    "Charlie: raises 10 to 20\n"
    "David: folds\n"
    "Emma: folds\n"
    "Uncalled bet (10) returned to Charlie\n"
    "Charlie collected 45 from pot\n"
    "Charlie: doesn't show hand\n"
    "*** SUMMARY ***\n"
    "Total pot 45 | Rake 0\n"
    "Seat 1: Alice folded on the 3rd Street (didn't bet)\n"
    "Seat 2: Bob folded on the 3rd Street (didn't bet)\n"
    "Seat 3: Charlie collected (45)\n"
    "Seat 4: David folded on the 3rd Street (didn't bet)\n"
    "Seat 5: Emma folded on the 3rd Street\n"
)

HOLDEM_HAND = (
    _header(HAND_IDS[1], "HORSE (Hold'em Limit)", "II (30/60)", "2024/01/15 12:03:00")
    + _seats(f"Table '{TOURNAMENT_ID} {TABLE_NUMBER}' 8-max Seat #1 is the button\n")
    + "Bob: posts small blind 15\n"
    "Charlie: posts big blind 30\n"
    "*** HOLE CARDS ***\n"
    "Dealt to Charlie [As Kd]\n"
    "David: folds\n"
    "Emma: folds\n"
    "Alice: folds\n"
    "Bob: calls 15\n"
    "Charlie: checks\n"
    "*** FLOP *** [2c 7d Th]\n"
    "Bob: checks\n"
    "Charlie: bets 30\n"
    "Bob: folds\n"
    "Uncalled bet (30) returned to Charlie\n"
    "Charlie collected 60 from pot\n"
    "Charlie: doesn't show hand\n"
    "*** SUMMARY ***\n"
    "Total pot 60 | Rake 0\n"
    "Board [2c 7d Th]\n"
    "Seat 1: Alice (button) folded before Flop (didn't bet)\n"
    "Seat 2: Bob (small blind) folded on the Flop\n"
    "Seat 3: Charlie (big blind) collected (60)\n"
    "Seat 4: David folded before Flop (didn't bet)\n"
    "Seat 5: Emma folded before Flop (didn't bet)\n"
)

OMAHA_HILO_HAND = (
    _header(HAND_IDS[2], "HORSE (Omaha Hi/Lo Limit)", "III (40/80)", "2024/01/15 12:07:00")
    + _seats(f"Table '{TOURNAMENT_ID} {TABLE_NUMBER}' 8-max Seat #2 is the button\n")
    + "Charlie: posts small blind 20\n"
    "David: posts big blind 40\n"
    "*** HOLE CARDS ***\n"
    "Dealt to Charlie [Ah 2h Kc Qs]\n"
    "Emma: folds\n"
    "Alice: folds\n"
    "Bob: folds\n"
    "Charlie: calls 20\n"
    "David: checks\n"
    "*** FLOP *** [3c 4d 9s]\n"
    "Charlie: bets 40\n"
    "David: folds\n"
    "Uncalled bet (40) returned to Charlie\n"
    "Charlie collected 80 from pot\n"
    "Charlie: doesn't show hand\n"
    "*** SUMMARY ***\n"
    "Total pot 80 | Rake 0\n"
    "Board [3c 4d 9s]\n"
    "Seat 1: Alice folded before Flop (didn't bet)\n"
    "Seat 2: Bob (button) folded before Flop (didn't bet)\n"
    "Seat 3: Charlie (small blind) collected (80)\n"
    "Seat 4: David (big blind) folded on the Flop\n"
    "Seat 5: Emma folded before Flop (didn't bet)\n"
)

HORSE_TRANSCRIPT = "\n\n\n".join((STUD_HI_HAND, HOLDEM_HAND, OMAHA_HILO_HAND)) + "\n\n\n"
HORSE_FILENAME = f"HH20240115 T{TOURNAMENT_ID} HORSE {BUY_IN.split()[0]}.txt"


TRANSCRIPT_TITLE = f"Transcript for Tournament #{TOURNAMENT_ID}"


def archived(hands: str) -> str:
    """The layout of a transcript sent by the room: numbered and indented."""
    blocks = [block for block in hands.split("\n\n\n") if block.strip()]
    numbered = [f"*********** # {n} **************\n" + block for n, block in enumerate(blocks, start=1)]
    return "\n".join(" " + line if line else "" for line in "\n\n\n".join(numbered).split("\n")) + "\n\n\n"
