"""Game lines must not render unparsed stakes as "None/None" (#1294).

``Hand.sb``/``Hand.bb`` default to ``None`` and many parsers never fill them;
``writeGameLine()`` composed the stakes parenthetical unconditionally via
``getStakesAsString()`` (``f"{self.sym}{self.sb}/{self.sym}{self.bb}"``), so
"Copy hand history" (which calls ``writeHand()`` with no error handling)
exported lines like::

    Tournament #657149000, 550 Hold'em No Limit - Level None (None/None) - ...
    PokerStars Game #2604291510:  7 Card Stud Limit ($None/$None) - ...

Measured on the parser corpus (development @ ef39edcde): 292 hands render an
unparsed-stakes parenthetical -- 286 tournament hands (18 files) and 6 cash
hands (3 files, all Bovada Stud, a distinct sub-cause tracked separately).

The fix is rendering-only and confined to ``writeGameLine()``: two new
helpers, ``_stakes_game_line_segment()`` (leading space + parenthetical) and
``_stakes_game_line_comma_segment()`` (comma token inside a mixed game's
parenthetical), mirror the #1287/#1292 helper pattern. When BOTH ``sb`` and
``bb`` are ``None`` the parenthetical is dropped from the game line entirely;
real stakes render exactly as before, byte-identical. ``getStakesAsString()``
itself is deliberately NOT changed -- the GUI hand viewers call it directly
(GuiHandViewer, GuiTourHandViewer) and are out of scope here. No parser and
no DB feed changes: ``sb``/``bb`` are stored from the gametype dict
(Database.py), which this fix does not touch.

Byte identity is the constraint: every hand with real stakes must export
byte-identically (pinned below and proven corpus-wide by the per-hand sweep:
ok->ok byte-identical except the game line of stakes-None hands, where only
the stakes parenthetical is removed; ok->crash forbidden).

Note (post-#1299): parser-side sb/bb derivation from blind-post actions
subsequently shrank the unparsed population -- of the 292 hands measured
above, 257 tournament hands with both blind posts on file AND agreeing with
the gametype stakes gained derived stakes; the remaining 35 (5 one-post
tournament hands + 9 short-all-in conflict hands + 21 stud hands) still
render without a parenthetical and are pinned below.

Out of scope here: the GUI hand viewers' stakes display (they call
``getStakesAsString()`` directly), the Bovada Stud sub-cause (stud games
carry antes/bring-in; ``StudHand`` snapshots ``sb``/``bb`` from the gametype
before the parser fills it -- tracked in the follow-up issue linked from
#1294), the ``Decimal(str(self.bb))`` blind-posting site (Hand.py:1368-1375,
also tracked there), and hands with exactly one of ``sb``/``bb`` ``None``
(no corpus hand has one; the conservative old rendering is kept).
"""

from __future__ import annotations

import io
import re
from typing import Any

import pytest

from fpdb_3_legacy.Hand import Hand
from tests.test_live_parser_regression import CASES

CASE_MAP = {key: (parser_class, path) for key, parser_class, path in CASES}

# The trailing wall-clock timestamp of a game line, normalized away in
# exact-line comparisons: some parsers (GGPoker files whose name carries no
# session-start stamp) deliberately interpret hand times in the MACHINE's
# local zone (GGPokerToFpdb.hand_time_to_utc), so the rendered hour differs
# between environments -- the ggpoker/mtt_ante_in_header.txt pin rendered one
# hour apart on the CI runners vs the development machine and failed both
# test legs on #1292 before this masking was added there. The game-line
# content before the timestamp stays pinned exactly; only the
# machine-dependent wall-clock segment is masked, the same approach as the
# iPoker ctime hands.
GAME_LINE_TS_RE = re.compile(r" \d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2} ET$")


def normalize_game_line(line: str) -> str:
    """Mask the machine-dependent trailing timestamp of a game line."""
    return GAME_LINE_TS_RE.sub(" <TIMESTAMP>", line)


# sb and bb both None. The tournament files also have level None (that token
# is #1288/#1292's scope, not this fix's), so their pins assert only on the
# stakes parenthetical. The Bovada Stud files are plain cash games whose
# entire game line is pinned exactly.
IPOKER_5R = "regression-tour/iPoker/Flop/NLHE-USD-MTT-5r-201112.Sample.xml"
POKERTRACKER_IPOKER = "regression-tour/PokerTracker/Flop/NLHE-USD-SNG-2-201106.iPoker.txt"
BOVADA_STUD = "regression/Bovada/Stud/7-Stud-USD-2.00-4.00-201205.txt"
BOVADA_STUD_HL = "regression/Bovada/Stud/7-StudHL-USD-0.25-0.50-201209.txt"
BOVADA_STUD_HL_RING = "regression/Bovada/Stud/7-StudHL-USD-RING-$5-$10,$1.25Ante-201404.txt"

# Exact game lines of the six cash hands with unparsed stakes (plain-cash
# branch; unaffected by #1292, so these pins are rebase-stable).
BOVADA_STUD_LINES = {
    "regression/Bovada/Stud/7-Stud-USD-2.00-4.00-201205.txt": [
        "PokerStars Game #2604291510:  7 Card Stud Limit - 2012/05/07 07:40:07 ET",
        "PokerStars Game #2604291577:  7 Card Stud Limit - 2012/05/07 07:40:46 ET",
        "PokerStars Game #2604291699:  7 Card Stud Limit - 2012/05/07 07:41:46 ET",
        "PokerStars Game #2604291787:  7 Card Stud Limit - 2012/05/07 07:42:26 ET",
    ],
    "regression/Bovada/Stud/7-StudHL-USD-0.25-0.50-201209.txt": [
        "PokerStars Game #2633952287:  7 Card Stud Hi/Lo Limit - 2012/09/19 17:11:08 ET",
    ],
    "regression/Bovada/Stud/7-StudHL-USD-RING-$5-$10,$1.25Ante-201404.txt": [
        "PokerStars Game #2844383701:  7 Card Stud Hi/Lo Limit - 2014/04/06 23:50:19 ET",
    ],
}

# Real stakes -- exact full game lines, byte-identical before/after. These
# also pin the composition with #1287's buy-in segments and (post-rebase)
# #1292's level segment.
REAL_STAKES_LINES = {
    "regression-tour/Stars/Flop/PLNL-USD-STT-200-201209.txt": (
        "PokerStars Game #86183965766: Tournament #2012090038, 20000 Hold'em Pot Limit Pre-Flop, "
        "No Limit Post-Flop - Level I (10/20) - 2012/09/14 21:05:13 ET"
    ),
    "pokerstars/draw/badugi.txt": (
        "PokerStars Game #52591619991: Tournament #330855877, 100 Badugi Limit - Level VII "
        "(300.00/600.00) - 2010/11/12 20:47:10 ET"
    ),
    "pokerstars/holdem/courchevel.txt": (
        "PokerStars Game #170983530791: Tournament #1918472490, 682 Courchevel Hi/Lo Pot Limit - "
        "Level I (15/30) - 2017/05/27 15:14:16 ET"
    ),
    "pokerstars/holdem/tournament_ko.txt": (
        "PokerStars Game #2234567890: Tournament #12345678, 1100 Hold'em No Limit - Level I (10/20) - "
        "2023/10/27 17:00:00 ET"
    ),
    "regression/PartyPoker/Flop/NLHE-10max-Freeroll-201207.name.starts.with.number.txt": (
        "PokerStars Game #11960068174: Tournament #71487580, Freeroll Hold'em No Limit - Level 1 (20/40) - "
        "2012/07/27 19:00:33 ET"
    ),
    "ggpoker/mtt_ante_in_header.txt": (
        "PokerStars Game #599808286: Tournament #25313424, Hold'em No Limit - Level 1 (100/200) - "
        "2026/11/04 12:22:01 ET"
    ),
    # plain cash branch
    "winamax/nlhe_cash.txt": "PokerStars Game #1440422540:  Hold'em No Limit (€2/€4) - 2020/05/15 09:26:42 ET",
    # mixed cash branch (comma segment)
    "regression/Winamax/Stud/7-Stud-6max-EUR-25-50-201611._8games_.txt": (
        "PokerStars Game #9250793470:  8-Game (7 Card Stud Limit, €12.50/€25.00) - 2016/11/12 22:46:27 ET"
    ),
}


def parse_case(key: str, legacy_config: Any) -> list[Any]:
    parser_class, path = CASE_MAP[key]
    return list(parser_class(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands())


def export(hand: Any) -> str:
    buf = io.StringIO()
    hand.writeHand(buf)
    return buf.getvalue()


def assert_no_stakes_parenthetical(line: str) -> None:
    """No unparsed-stakes token anywhere in the game line."""
    assert "(None" not in line
    assert "None/" not in line
    assert "/None" not in line


@pytest.mark.parametrize(
    ("key", "expected_none"),
    [
        # #1299 (sb/bb derivation from blind-post actions) derives this file's
        # last stakes-None hand (3869341870) from its own posts, so no hand
        # remains unparsed and every game line must render a parenthetical.
        (IPOKER_5R, 0),
        # The 5 one-post hands plus the 8 short-all-in conflict hands stay
        # unparsed (the both-posts-or-neither rule and the #1299 review
        # follow-up's gametype cross-check derive nothing for them); the
        # other 227 hands are derived and must render a parenthetical.
        (POKERTRACKER_IPOKER, 13),
    ],
)
def test_tournament_unparsed_stakes_parenthetical_is_dropped(key: str, expected_none: int, legacy_config: Any) -> None:
    """Tournament hands with sb/bb None must not render a stakes parenthetical.

    The expected remaining-None counts are the post-#1299 populations,
    measured on the parser corpus: hands with both blind posts on file now
    carry derived stakes, hands with only one post on file stay unparsed and
    must still render without a parenthetical.
    """
    hands = parse_case(key, legacy_config)
    assert hands
    none_count = 0
    for hand in hands:
        assert hand.tourNo is not None
        line = export(hand).splitlines()[0]
        if hand.sb is None and hand.bb is None:
            none_count += 1
            assert_no_stakes_parenthetical(line)
            assert f"Tournament #{hand.tourNo}, " in line
        else:
            assert "(" in line
    assert none_count == expected_none


@pytest.mark.parametrize("key", sorted(BOVADA_STUD_LINES))
def test_cash_unparsed_stakes_parenthetical_is_dropped(key: str, legacy_config: Any) -> None:
    """The six Bovada Stud cash hands export with no stakes parenthetical at all."""
    hands = parse_case(key, legacy_config)
    assert hands
    lines = [normalize_game_line(export(hand).splitlines()[0]) for hand in hands]
    assert lines == [normalize_game_line(expected) for expected in BOVADA_STUD_LINES[key]]
    for line in lines:
        assert_no_stakes_parenthetical(line)


@pytest.mark.parametrize("key", sorted(REAL_STAKES_LINES))
def test_real_stakes_game_lines_stay_byte_identical(key: str, legacy_config: Any) -> None:
    """Hands with real stakes must render exactly as before the fix.

    The trailing timestamp is normalized on both sides: it is machine-dependent
    for parsers that fall back to the local zone (see normalize_game_line).
    """
    (hand,) = parse_case(key, legacy_config)[:1]
    assert hand.sb is not None and hand.bb is not None
    assert normalize_game_line(export(hand).splitlines()[0]) == normalize_game_line(REAL_STAKES_LINES[key])


def make_hand(sb: Any, bb: Any, sym: str = "$") -> Any:
    """A bare Hand carrying only what the stakes helpers read."""
    hand = Hand.__new__(Hand)
    hand.sb = sb
    hand.bb = bb
    hand.sym = sym
    return hand


@pytest.mark.parametrize(
    ("sb", "bb", "sym", "expected"),
    [
        pytest.param(None, None, "$", "", id="unparsed"),
        pytest.param(None, None, "", "", id="unparsed-no-symbol"),
        pytest.param("10", "20", "$", " ($10/$20)", id="real-dollar"),
        pytest.param("2", "4", "€", " (€2/€4)", id="real-euro"),
        pytest.param("600", "1200", "", " (600/1200)", id="real-no-symbol"),
        pytest.param(None, "4", "$", " ($None/$4)", id="one-none-out-of-scope"),
    ],
)
def test_stakes_game_line_segment(sb: Any, bb: Any, sym: str, expected: str) -> None:
    """Unit pin for the parenthetical rule (AttributeError before the fix).

    The one-None case pins the deliberate scope boundary: only BOTH-None
    drops the parenthetical (#1294 scope); no corpus hand has exactly one.
    """
    assert make_hand(sb, bb, sym)._stakes_game_line_segment() == expected


@pytest.mark.parametrize(
    ("sb", "bb", "expected"),
    [
        pytest.param(None, None, "", id="unparsed"),
        pytest.param("12.50", "25.00", ", €12.50/€25.00", id="real-euro"),
    ],
)
def test_stakes_game_line_comma_segment(sb: Any, bb: Any, expected: str) -> None:
    """Unit pin for the mixed-game comma token (AttributeError before the fix)."""
    assert make_hand(sb, bb, "€")._stakes_game_line_comma_segment() == expected


def make_synthetic_hand(tour: bool, mixed: bool, sb: Any, bb: Any, level: Any = "I") -> Any:
    """A bare Hand exercising a branch no corpus fixture covers."""
    import datetime

    hand = Hand.__new__(Hand)
    hand.handid = "1"
    hand.tourNo = "T1" if tour else None
    hand.mixed = "8game" if mixed else None
    hand.gametype = {"category": "holdem", "limitType": "nl"}
    hand.buyin = None
    hand.fee = None
    hand.level = level
    hand.sb = sb
    hand.bb = bb
    hand.sym = "$"
    hand.startTime = datetime.datetime(2024, 1, 1, 12, 0, 0)
    return hand


def test_mixed_tournament_branch_drops_unparsed_stakes() -> None:
    """Mixed tournament branch (no corpus fixture): parenthetical dropped."""
    line = make_synthetic_hand(tour=True, mixed=True, sb=None, bb=None).writeGameLine()
    assert "Tournament #T1, 8-Game (Hold'em No Limit) - Level I - " in line
    assert_no_stakes_parenthetical(line)


def test_mixed_tournament_branch_keeps_real_stakes_byte_identical() -> None:
    line = make_synthetic_hand(tour=True, mixed=True, sb="1", bb="2").writeGameLine()
    assert "Tournament #T1, 8-Game (Hold'em No Limit) - Level I ($1/$2) - " in line


def test_mixed_cash_branch_drops_unparsed_stakes() -> None:
    """Mixed cash branch: the comma token is dropped, the game parenthetical stays."""
    line = make_synthetic_hand(tour=False, mixed=True, sb=None, bb=None).writeGameLine()
    assert " 8-Game (Hold'em No Limit) - " in line
    assert_no_stakes_parenthetical(line)


def test_mixed_cash_branch_keeps_real_stakes_byte_identical() -> None:
    line = make_synthetic_hand(tour=False, mixed=True, sb="1", bb="2").writeGameLine()
    assert " 8-Game (Hold'em No Limit, $1/$2) - " in line


def test_plain_cash_branch_drops_unparsed_stakes() -> None:
    line = make_synthetic_hand(tour=False, mixed=False, sb=None, bb=None).writeGameLine()
    assert " Hold'em No Limit - " in line
    assert_no_stakes_parenthetical(line)
