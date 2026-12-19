"""Tournament game lines must not render unparsed levels as "None" (#1288).

``Hand.level`` defaults to ``None`` and many tournament parsers never fill it
in; ``writeGameLine()`` interpolated the raw value into the game line, so
"Copy hand history" (which calls ``writeHand()`` with no error handling)
exported lines like::

    Tournament #58791768883227456, 100 Hold'em No Limit - Level None (600/1200)

Measured on the parser corpus (development @ 12073b110, post-#1287): 3083 of
4556 tournament hands (68%) render ``Level None``, across 187 files -- 1962 of
them with a real parsed buy-in, so this is not a subset of #1283.

The fix is rendering-only, in ``Hand._level_game_line_segment()``, mirroring
#1287's buy-in helper: an unparsed level (``None``) drops ONLY the level
token -- the stakes parenthetical is kept (`` - (600/1200) - ``), so no
information is lost -- while a real parsed level renders exactly as before
(`` - Level I (10/20) - ``), byte-identical. No established "unknown level"
label exists in the codebase (the only unknown-value vocabulary is #951's
buy-in one), so the token is omitted rather than replaced.

``hand.level`` itself is NOT changed and no parser is touched: the field has
exactly three usage sites (the two ``writeGameLine`` tournament branches and
the ``Hand.__str__`` debug tuple) and is not stored in the database or read
by the filters, so the rendering fix has zero feed impact. Byte identity is
the constraint: every hand with a real parsed level and every cash-game hand
must export byte-identically (pinned below and proven corpus-wide by the
per-hand sweep: ok->ok byte-identical except the game line of tournament
hands with level None, ok->crash forbidden).

Out of scope here: ``Hand.__str__`` still interpolates the raw level in its
("LEVEL", ...) debug tuple, and 286 tournament hands render unparsed STAKES
as ``(None/None)`` in the parenthetical this fix deliberately keeps -- same
observation class, separate field, tracked separately.
"""

from __future__ import annotations

import io
import re
from typing import Any

import pytest

from fpdb_3_legacy.Hand import Hand
from tests.test_live_parser_regression import CASES

CASE_MAP = {key: (parser_class, path) for key, parser_class, path in CASES}

# The trailing wall-clock timestamp of a game line. It is normalized away in
# exact-line comparisons because some parsers (GGPoker files whose name carries
# no session-start stamp) deliberately interpret hand times in the MACHINE's
# local zone (GGPokerToFpdb.hand_time_to_utc), so the rendered hour differs
# between environments -- it rendered one hour apart on the CI runners vs the
# development machine for ggpoker/mtt_ante_in_header.txt. The game-line content
# before the timestamp stays pinned exactly; only the machine-dependent
# wall-clock segment is masked, the same approach as the iPoker ctime hands.
GAME_LINE_TS_RE = re.compile(r" \d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2} ET$")


def normalize_game_line(line: str) -> str:
    """Mask the machine-dependent trailing timestamp of a game line."""
    return GAME_LINE_TS_RE.sub(" <TIMESTAMP>", line)


# level=None tournament fixtures (standard branch). The first two keep fully
# parsed stakes; the iPoker/PokerTracker files also have unparsed stakes
# (separate quirk, out of scope here), so their pins assert only the level
# token is gone.
BETCLIC = "betclic/sko_tournament_2026.txt"
BOVADA_NO_BUYIN = "regression-tour/Bovada/Flop/NLHE-9max-Freeroll-201207.disconnect.timeout.txt"
IPOKER_5R = "regression-tour/iPoker/Flop/NLHE-USD-MTT-5r-201112.Sample.xml"
POKERTRACKER_IPOKER = "regression-tour/PokerTracker/Flop/NLHE-USD-SNG-2-201106.iPoker.txt"

# Real parsed levels -- exact full game lines, byte-identical before/after.
# These also pin the composition with #1287's buy-in segments.
REAL_LEVEL_LINES = {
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
    "pokerstars/holdem/tournament_pko.txt": (
        "PokerStars Game #222222222222: Tournament #3333333333, 2000 Hold'em No Limit - Level I (10/20) - "
        "2023/10/27 16:00:00 ET"
    ),
    "pokerstars/review/nl_9handed_antes_mtt.txt": (
        "PokerStars Game #2810000005: Tournament #3100000001, 1000 Hold'em No Limit - Level V (50/100) - "
        "2026/09/02 00:20:00 ET"
    ),
    # string levels composed with #1287's Freeroll / omitted-buyin segments
    "regression/PartyPoker/Flop/NLHE-10max-Freeroll-201207.name.starts.with.number.txt": (
        "PokerStars Game #11960068174: Tournament #71487580, Freeroll Hold'em No Limit - Level 1 (20/40) - "
        "2012/07/27 19:00:33 ET"
    ),
    "regression-tour/Winamax/Flop/20110305_Freeroll 150%80(5142226)_real_holdem_no-limit.txt": (
        "PokerStars Game #220856924986411: Tournament #5142226, Freeroll Hold'em No Limit - Level 0 (10/20) - "
        "2011/03/05 18:30:16 ET"
    ),
    "ggpoker/mtt_ante_in_header.txt": (
        "PokerStars Game #599808286: Tournament #25313424, Hold'em No Limit - Level 1 (100/200) - "
        "2026/11/04 12:22:01 ET"
    ),
}
# Cash game -- the non-tournament branches must not move either.
WINAMAX_CASH_LINE = "PokerStars Game #1440422540:  Hold'em No Limit (€2/€4) - 2020/05/15 09:26:42 ET"


def parse_case(key: str, legacy_config: Any) -> list[Any]:
    parser_class, path = CASE_MAP[key]
    return list(parser_class(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands())


def export(hand: Any) -> str:
    buf = io.StringIO()
    hand.writeHand(buf)
    return buf.getvalue()


@pytest.mark.parametrize("key", [BETCLIC, BOVADA_NO_BUYIN, IPOKER_5R, POKERTRACKER_IPOKER])
def test_unparsed_level_token_is_dropped(key: str, legacy_config: Any) -> None:
    """A tournament hand whose level was never parsed must not print "Level None"."""
    hands = parse_case(key, legacy_config)
    assert hands
    for hand in hands:
        assert hand.tourNo is not None
        assert hand.level is None
        line = export(hand).splitlines()[0]
        assert "Level" not in line
        assert f"Tournament #{hand.tourNo}, " in line


def test_unparsed_level_keeps_the_stakes_parenthetical(legacy_config: Any) -> None:
    """Only the level token is dropped; the stakes stay (betclic, real buy-in)."""
    hands = parse_case(BETCLIC, legacy_config)
    assert hands
    for hand in hands:
        line = export(hand).splitlines()[0]
        assert f"Tournament #{hand.tourNo}, 100 Hold'em No Limit - (" in line
        assert "Level" not in line


def test_unparsed_level_and_buyin_compose(legacy_config: Any) -> None:
    """With #1287, a hand missing both renders neither token (Bovada)."""
    (hand,) = parse_case(BOVADA_NO_BUYIN, legacy_config)
    line = export(hand).splitlines()[0]
    assert "Tournament #1930685, Hold'em No Limit - (100/200)" in line
    assert "None" not in line


@pytest.mark.parametrize("key", sorted(REAL_LEVEL_LINES))
def test_real_level_game_lines_stay_byte_identical(key: str, legacy_config: Any) -> None:
    """Hands with a real parsed level must render exactly as before the fix.

    The trailing timestamp is normalized on both sides: it is machine-dependent
    for parsers that fall back to the local zone (see normalize_game_line).
    """
    (hand,) = parse_case(key, legacy_config)[:1]
    assert hand.tourNo is not None
    assert hand.level is not None
    assert normalize_game_line(export(hand).splitlines()[0]) == normalize_game_line(REAL_LEVEL_LINES[key])


def test_cash_game_line_stays_byte_identical(legacy_config: Any) -> None:
    """The non-tournament branches are untouched (timestamp normalized, see above)."""
    (hand,) = parse_case("winamax/nlhe_cash.txt", legacy_config)
    assert hand.tourNo is None
    assert normalize_game_line(export(hand).splitlines()[0]) == normalize_game_line(WINAMAX_CASH_LINE)


def make_hand(level: Any) -> Any:
    """A bare Hand carrying only what _level_game_line_segment() reads."""
    hand = Hand.__new__(Hand)
    hand.level = level
    return hand


@pytest.mark.parametrize(
    ("level", "expected"),
    [
        pytest.param(None, "", id="unparsed"),
        pytest.param("I", "Level I ", id="roman"),
        pytest.param("VII", "Level VII ", id="roman-7"),
        pytest.param(1, "Level 1 ", id="int"),
        pytest.param("0", "Level 0 ", id="string-zero"),
    ],
)
def test_level_game_line_segment(level: Any, expected: str) -> None:
    """Unit pin for the rendering rule (AttributeError before the fix)."""
    assert make_hand(level)._level_game_line_segment() == expected


def make_mixed_tournament_hand(level: Any) -> Any:
    """A bare Hand exercising the mixed-tournament branch (no corpus fixture does)."""
    import datetime

    hand = Hand.__new__(Hand)
    hand.handid = "1"
    hand.tourNo = "T1"
    hand.mixed = "8game"
    hand.gametype = {"category": "holdem", "limitType": "nl"}
    hand.buyin = None
    hand.fee = None
    hand.level = level
    hand.sb = 1
    hand.bb = 2
    hand.sym = "$"
    hand.startTime = datetime.datetime(2024, 1, 1, 12, 0, 0)
    return hand


def test_mixed_tournament_branch_drops_unparsed_level() -> None:
    """The mixed branch (:2130) drops the level token and keeps the stakes."""
    line = make_mixed_tournament_hand(None).writeGameLine()
    assert "Tournament #T1, 8-Game (Hold'em No Limit) - ($1/$2) - " in line
    assert "Level" not in line


def test_mixed_tournament_branch_keeps_real_level_byte_identical() -> None:
    """The mixed branch renders a real level exactly as before."""
    line = make_mixed_tournament_hand("III").writeGameLine()
    assert "Tournament #T1, 8-Game (Hold'em No Limit) - Level III ($1/$2) - " in line
