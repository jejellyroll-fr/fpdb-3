"""Hand.writeHand() exports every game category and renders a draw hybrid's board (#1255).

Two defects are pinned here:

1. ``Hand.getGameTypeAsString()`` named only 16 of the 29 categories
   ``Card.games`` defines. ``writeHand()`` writes its game line through that
   mapping, so it raised ``KeyError`` for the other 13 categories -- which
   crashed "Copy hand history" in the hand viewers for those games. The name
   table is now module-level and pinned against ``Card.games`` below so it
   cannot drift out of step again.
2. ``DrawHand.writeHand()`` never rendered the board a board hybrid deals on
   its draw rounds. Drawmaha and the other ``Card.BOARD_DRAW_CATEGORIES``
   deal a flop, a turn and a river on their draw rounds (#1157 stores those
   cards in ``hand.board``); the export now heads each such round with the
   board street it deals, the way a flop game writes it.

Every other game's export must stay byte-identical: the sixteen names the
table already had are pinned verbatim, and every draw game that deals no
board keeps its generic ``*** FIRST/SECOND/THIRD DRAW ***`` markers and gains
no board line.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest

from fpdb_3_legacy import Card
from fpdb_3_legacy import Hand as hand_module
from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.KingsClubToFpdb import KingsClub

REGRESSION_CASH = Path(__file__).resolve().parents[1] / "regression-test-files" / "cash"
KINGS_CLUB_DRAW = REGRESSION_CASH / "KingsClub" / "Draw"

DRAWMAHA_SHOWDOWN = KINGS_CLUB_DRAW / "2-7 Drawmaha-FL-USD-60-120-202108.showdown.txt"
DRAWMAHA_FOUR_HANDED = KINGS_CLUB_DRAW / "2-7 Drawmaha-FL-USD-60-120-202108.txt"
A5_SINGLE = KINGS_CLUB_DRAW / "A5-1-Draw-Limit-USD-50-100-202102.txt"
A5_TRIPLE = KINGS_CLUB_DRAW / "A5-3-Draw-Limit-USD-44-88-202010.txt"
BADACEY = KINGS_CLUB_DRAW / "Badacey-Limit-USD-22-44-202101.txt"
BADEUCEY = KINGS_CLUB_DRAW / "Badeucey-Limit-USD-22-44-202101.txt"
TRIPLE_DRAW = KINGS_CLUB_DRAW / "2-7 Triple Draw Lowball-FL-USD-40-80-202101.txt"
BADUGI = KINGS_CLUB_DRAW / "Badugi-Limit-USD-30-60-202010.txt"
SINGLE_DRAW = KINGS_CLUB_DRAW / "NL-2-7-SD-USD-25-50-202108.1.RIT.txt"

# The board each Drawmaha fixture prints, as (flop, turn, river).
DEALT = {
    DRAWMAHA_SHOWDOWN: (["3c", "5c", "7s"], ["Kc"], ["Jd"]),
    DRAWMAHA_FOUR_HANDED: (["6h", "Qd", "2h"], ["3d"], ["Ah"]),
}

# The five draw categories whose export raised KeyError before #1255, with the
# game-line name each must now carry.
PREVIOUSLY_CRASHING_DRAW = [
    pytest.param(DRAWMAHA_SHOWDOWN, "2-7 Drawmaha Limit", id="drawmaha-showdown"),
    pytest.param(DRAWMAHA_FOUR_HANDED, "2-7 Drawmaha Limit", id="drawmaha-four-handed"),
    pytest.param(A5_SINGLE, "A-5 Single Draw Limit", id="a5_1draw"),
    pytest.param(A5_TRIPLE, "A-5 Triple Draw Limit", id="a5_3draw"),
    pytest.param(BADACEY, "Badacey Limit", id="badacey"),
    pytest.param(BADEUCEY, "Badeucey Limit", id="badeucey"),
]

# Draw games that deal no board: their export must keep the generic draw
# markers and gain no board line.
PLAIN_DRAW_FIXTURES = [
    pytest.param(TRIPLE_DRAW, id="27_3draw"),
    pytest.param(BADUGI, id="badugi"),
    pytest.param(SINGLE_DRAW, id="27_1draw"),
    pytest.param(A5_SINGLE, id="a5_1draw"),
    pytest.param(A5_TRIPLE, id="a5_3draw"),
    pytest.param(BADACEY, id="badacey"),
    pytest.param(BADEUCEY, id="badeucey"),
]

DRAW_MARKERS = {
    "DRAWONE": "*** FIRST DRAW ***",
    "DRAWTWO": "*** SECOND DRAW ***",
    "DRAWTHREE": "*** THIRD DRAW ***",
}
BOARD_HEADERS = ("*** FLOP ***", "*** TURN ***", "*** RIVER ***")
LIMIT_TYPES = ("nl", "pl", "fl", "cn", "cp")

# The sixteen category names and five limit names the game line already used
# before #1255. They are pinned verbatim: every hand that used to export must
# still export the same game line, byte for byte.
LEGACY_CATEGORY_NAMES = {
    "holdem": "Hold'em",
    "omahahi": "Omaha",
    "5_omahahi": "5 Card Omaha",
    "6_omahahi": "6 Card Omaha",
    "fusion": "Fusion",
    "omahahilo": "Omaha Hi/Lo",
    "razz": "Razz",
    "studhi": "7 Card Stud",
    "studhilo": "7 Card Stud Hi/Lo",
    "fivedraw": "5 Card Draw",
    "27_1draw": "Single Draw 2-7 Lowball",
    "27_3draw": "Triple Draw 2-7 Lowball",
    "5_studhi": "5 Card Stud",
    "badugi": "Badugi",
    "aof_omaha": "All-in or Fold Omaha",
    "aof_holdem": "All-in or Fold Hold'em",
}
LEGACY_LIMIT_NAMES = {
    "nl": "No Limit",
    "pl": "Pot Limit",
    "fl": "Limit",
    "cn": "Cap No Limit",
    "cp": "Cap Pot Limit",
}


def parse(path: Path, legacy_config: Any) -> list[Any]:
    """Every hand of one KingsClub file, as the importer sees it."""
    return KingsClub(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()


def export(hand: Any) -> str:
    buf = io.StringIO()
    hand.writeHand(buf)
    return buf.getvalue()


def test_the_name_table_covers_exactly_the_categories_card_defines() -> None:
    """The drift pin: a category added to Card.games without a name fails here."""
    assert set(hand_module.GAME_CATEGORY_NAMES) == set(Card.games)


@pytest.mark.parametrize("category", sorted(Card.games))
def test_get_game_type_as_string_never_raises_for_any_category(category: str) -> None:
    """Every category Card.games defines must produce a game line, for every limit type."""
    hand = Hand.__new__(Hand)
    for limit_type in LIMIT_TYPES:
        hand.gametype = {"category": category, "limitType": limit_type}
        game_line = hand.getGameTypeAsString()
        assert isinstance(game_line, str) and game_line


def test_the_pre_existing_names_are_unchanged() -> None:
    """The game line of every hand that used to export must not move."""
    for category, name in LEGACY_CATEGORY_NAMES.items():
        assert hand_module.GAME_CATEGORY_NAMES[category] == name
    # Subset, not equality: #1268 legitimately extends LIMIT_TYPE_NAMES with
    # the other values parser_contract.LIMIT_TYPES allows ('hp', 'al'); what
    # must not move is the rendering of the names that already existed.
    # Coverage of the full canonical set is pinned in
    # tests/test_hand_write_name_tables.py against parser_contract.LIMIT_TYPES.
    for limit_type, name in LEGACY_LIMIT_NAMES.items():
        assert hand_module.LIMIT_TYPE_NAMES[limit_type] == name


@pytest.mark.parametrize("path, game_line_name", PREVIOUSLY_CRASHING_DRAW)
def test_write_hand_exports_the_previously_crashing_draw_categories(
    path: Path, game_line_name: str, legacy_config: Any
) -> None:
    """These fixtures raised KeyError in writeHand() before #1255."""
    for hand in parse(path, legacy_config):
        text = export(hand)
        assert game_line_name in text.splitlines()[0]


@pytest.mark.parametrize(
    "path",
    [pytest.param(DRAWMAHA_SHOWDOWN, id="showdown"), pytest.param(DRAWMAHA_FOUR_HANDED, id="four-handed")],
)
def test_drawmaha_export_heads_each_draw_round_with_the_board_it_deals(path: Path, legacy_config: Any) -> None:
    (hand,) = parse(path, legacy_config)
    flop, turn, river = DEALT[path]

    text = export(hand)

    assert "2-7 Drawmaha Limit" in text.splitlines()[0]
    expected_headers = [
        f"*** FLOP *** [{' '.join(flop)}]",
        f"*** TURN *** [{' '.join(flop)}] [{' '.join(turn)}]",
        f"*** RIVER *** [{' '.join([*flop, *turn])}] [{' '.join(river)}]",
    ]
    positions = [text.index(header) for header in expected_headers]
    assert positions == sorted(positions)
    # The draw rounds themselves are untouched: the discards and the betting
    # actions stay on their own streets, under the board header of the round.
    assert ": discards" in text
    assert "*** SHOW DOWN ***" in text or "*** SUMMARY ***" in text


@pytest.mark.parametrize("path", PLAIN_DRAW_FIXTURES)
def test_plain_draw_games_keep_their_generic_markers_and_gain_no_board(path: Path, legacy_config: Any) -> None:
    """A draw game that deals no board exports exactly the markers it always did."""
    for hand in parse(path, legacy_config):
        text = export(hand)
        for header in BOARD_HEADERS:
            assert header not in text
        for street, marker in DRAW_MARKERS.items():
            if street in hand.actions:
                assert marker in text
