"""The deterministic four-card river corpus behind the PLO river studies (#1060).

Eleven six-max $0.50/$1 Omaha hands (one of them at $1/$2 and one recorded as
no-limit, both on purpose) in which the button raises and the big blind calls,
so the river arrives in a single-raised pot heads-up. Every stack is $100 and
there is no rake, which makes the pot arithmetic exact and the sizing buckets
readable by hand.

The seats keep one role throughout, as in the other corpora: seat 3 Cara is the
button and seat 5 Erin the big blind, so the two seats the studies compare are
the same people in every hand. The recorded hero alternates between them -- the
button in the hands where the button acts and the big blind in the hands where
the big blind does -- so a study has both a hero side and a field side.

``HAND_LINES`` is the hand count: for each hand, the line it reaches and the
river decision it contributes. It is what the tests assert against, and it was
written by reading the histories, not by running the importer over them.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from tests.helpers.analytics_golden import build_config
from tests.helpers.plo_golden import five_card_text

PLO_RIVER_DIR: Final[Path] = Path(__file__).resolve().parents[1] / "fixtures" / "analytics" / "plo_river"

#: Two hands in which a raise sits *inside* the betting the shipped lines name:
#: a flop check-bet-raise-re-raise-call, and a river bet raised and re-raised
#: before the fold. They are kept apart from the eleven-hand corpus because they
#: are not a population -- they are the counter-example, and a line that matched
#: them would be reading a subsequence rather than a history (#1060 review).
PLO_RIVER_RAISED_DIR: Final[Path] = PLO_RIVER_DIR / "raised"

#: The game category every four-card hand in this corpus is stored as.
PLO_RIVER_GAME: Final[str] = "omahahi"

#: The two seats the river studies are about.
HERO_BUTTON: Final[str] = "Cara"
HERO_BIG_BLIND: Final[str] = "Erin"

#: The stake the main corpus is played at, in cents of big blind ($1.00).
MAIN_STAKE_BB: Final[int] = 100

#: What each hand contributes, read off the histories. The key is the hand
#: number suffix; ``line`` is the named action line the hand reaches (or ``""``
#: for a hand that reaches no river decision of the family), ``seat`` the seat
#: that acts on the river, and ``river`` the action it takes there.
HAND_LINES: Final[dict[int, dict[str, str]]] = {
    1: {"line": "srp_btn_two_barrels_bb_checked", "seat": "BTN", "river": "bet"},
    2: {"line": "srp_btn_two_barrels_bb_checked", "seat": "BTN", "river": "bet"},
    3: {"line": "srp_btn_two_barrels_bb_checked", "seat": "BTN", "river": "bet"},
    4: {"line": "srp_btn_two_barrels_bb_checked", "seat": "BTN", "river": "check"},
    # The big blind acts first on the river in the four hands above, and leads in
    # the seventh: check and lead are two answers to one opportunity.
    5: {"line": "srp_btn_flop_barrel_turn_checkback_bb_bet", "seat": "BTN", "river": "fold"},
    6: {"line": "srp_btn_flop_barrel_turn_checkback_bb_checked", "seat": "BTN", "river": "bet"},
    7: {"line": "srp_btn_two_barrels", "seat": "BB", "river": "bet"},
    # The turn ended the hand: no river decision, so no river cohort holds it.
    8: {"line": "", "seat": "", "river": ""},
    # The flop was checked through, so the hand is on neither barrel line.
    9: {"line": "", "seat": "", "river": ""},
    10: {"line": "srp_btn_two_barrels_bb_checked", "seat": "BTN", "river": "bet"},
    # Omaha No Limit: the same actions at the same stake, one limit away.
    11: {"line": "", "seat": "", "river": ""},
}

#: The big blind's own river decisions after two barrels, per hand: it is first
#: to act in hands 1-4, 7 and 10, and checks in five of those six.
BB_RIVER_ACTIONS: Final[dict[int, str]] = {
    1: "check",
    2: "check",
    3: "check",
    4: "check",
    7: "bet",
    10: "check",
}

#: The big blind's response once the button has bet the river: hand -> response.
BB_FACING_RIVER_BET: Final[dict[int, str]] = {1: "fold", 2: "call", 3: "raise", 10: "fold"}

#: Hand-counted populations, the numbers the acceptance criteria are about. The
#: $1/$2 hand counts: a stake is a variable a study can narrow, not a filter the
#: shipped population pins, and narrowing it is the reader's declared choice.
TWO_BARRELS_BUTTON_RIVER: Final[dict[str, int]] = {
    "opportunities": 5,
    "bet": 4,
    "check": 1,
}
TWO_BARRELS_BUTTON_SIZING: Final[dict[str, int]] = {"40-50": 1, "50-66": 2, "100-125": 1}
TWO_BARRELS_BUTTON_SIZING_PCT: Final[dict[int, int]] = {40: 1, 50: 2, 100: 1}
BIG_BLIND_RIVER_ACTIONS: Final[dict[str, int]] = {"opportunities": 6, "check": 5, "bet": 1}
BIG_BLIND_FACING_RIVER_BET: Final[dict[str, int]] = {
    "opportunities": 4,
    "fold": 2,
    "call": 1,
    "raise": 1,
}
BIG_BLIND_FACING_SIZING: Final[dict[str, int]] = {"40-50": 1, "50-66": 2, "100-125": 1}
BUTTON_RIVER_AFTER_CHECKBACK: Final[dict[str, int]] = {"opportunities": 1, "bet": 1, "check": 0}
BUTTON_FACING_RIVER_PROBE: Final[dict[str, int]] = {"opportunities": 1, "fold": 1}
BUTTON_FACING_RIVER_LEAD_AFTER_BARRELS: Final[dict[str, int]] = {"opportunities": 1, "call": 1}


def river_files() -> list[Path]:
    """Every corpus file, in the order their hand numbers run."""
    return sorted(PLO_RIVER_DIR.glob("*.txt"))


def raised_line_files() -> list[Path]:
    """The two hands where a raise interrupts the line the studies name."""
    return sorted(PLO_RIVER_RAISED_DIR.glob("*.txt"))


def five_card_files(directory: Path) -> list[Path]:
    """The same lines as real five-card histories, for the isolation tests.

    Distinct hand numbers and table names keep both variants importable into one
    database, and the betting and money are untouched, so the only difference a
    query can see is the game -- which is exactly what variant isolation means.
    """
    directory.mkdir(parents=True, exist_ok=True)
    paths = []
    for original in river_files():
        contents = original.read_text(encoding="utf-8")
        if "No Limit" in contents:
            # The no-limit hand is the limit-isolation fixture: there is no
            # five-card twin of it to import.
            continue
        path = directory / original.name.replace("_plo4_river_", "_plo5_river_")
        path.write_text(
            five_card_text(
                contents,
                hand_prefix="#340000",
                new_hand_prefix="#350000",
                table_tag="'PLO4 RIVER ",
                new_table_tag="'PLO5 RIVER ",
            ),
            encoding="utf-8",
        )
        paths.append(path)
    return paths


__all__ = [
    "BB_FACING_RIVER_BET",
    "BB_RIVER_ACTIONS",
    "BIG_BLIND_FACING_RIVER_BET",
    "BIG_BLIND_FACING_SIZING",
    "BIG_BLIND_RIVER_ACTIONS",
    "BUTTON_FACING_RIVER_LEAD_AFTER_BARRELS",
    "BUTTON_FACING_RIVER_PROBE",
    "BUTTON_RIVER_AFTER_CHECKBACK",
    "HAND_LINES",
    "HERO_BIG_BLIND",
    "HERO_BUTTON",
    "MAIN_STAKE_BB",
    "PLO_RIVER_DIR",
    "PLO_RIVER_GAME",
    "PLO_RIVER_RAISED_DIR",
    "TWO_BARRELS_BUTTON_RIVER",
    "TWO_BARRELS_BUTTON_SIZING",
    "TWO_BARRELS_BUTTON_SIZING_PCT",
    "build_config",
    "five_card_files",
    "raised_line_files",
    "river_files",
]
