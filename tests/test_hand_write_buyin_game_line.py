"""Tournament game lines must not render unparsed buy-ins as "None"/"0" (#1283).

``Hand.buyin`` defaults to ``None`` and several tournament parsers never fill
it in; ``writeGameLine()`` interpolated the raw value into the game line, so
"Copy hand history" (which calls ``writeHand()`` with no error handling)
exported lines like::

    Tournament #25313424, None Hold'em No Limit - Level 1 (100/200)
    Tournament #71487580, 0 Hold'em No Limit - Level 1 (20/40)

Measured on the parser corpus: 1424 of 4556 tournament hands (31%) rendered
a bogus buy-in token -- 271 with buyin ``None`` (renders "None") and 1153
with buyin ``0`` and no fee (true freerolls, renders "0").

The fix is rendering-only, in ``Hand._buyin_game_line_segment()``:

- buyin ``None`` (never parsed): the buy-in segment is omitted entirely;
- buyin ``0`` with no fee: renders ``Freeroll`` -- the label the GUI/filter
  layer already uses for a zero buy-in (#951), so export and filters agree;
- any real parsed buy-in: rendered exactly as before (raw value, e.g.
  ``20000`` for a $200 buy-in) -- byte-identical output.

``hand.buyin`` itself is NOT changed: the database import feed
(``TourneyTypes.buyin``/``fee``) and the GUI filter layer already distinguish
"Unknown buy-in" from "Freeroll" (#951), so parsers and stored values stay
untouched. Byte identity is the constraint: every hand with a real parsed
buy-in and every cash-game hand must export byte-identically (pinned below
and proven corpus-wide by the per-hand sweep: ok->ok byte-identical except
the game line of tournament hands with buyin None/0, ok->crash forbidden).

Out of scope here: ``Hand.__str__`` still interpolates the raw buyin in its
("BUYIN", ...) debug tuple -- same observation class, separate surface.
"""

from __future__ import annotations

import io
from typing import Any

import pytest

from fpdb_3_legacy.Hand import Hand
from tests.test_live_parser_regression import CASES

CASE_MAP = {key: (parser_class, path) for key, parser_class, path in CASES}

# buyin=None (never parsed) -- rendered "None" before the fix.
GGPOKER_ANTE = "ggpoker/mtt_ante_in_header.txt"
GGPOKER_PN = "regression-tour/GGPoker/Flop/PLO-NLO-6max-MTT-USD-8.40-202104.KO.txt"
# buyin=0, fee=0 (true freerolls) -- rendered "0" before the fix.
PARTY_FREEROLL = "regression/PartyPoker/Flop/NLHE-10max-Freeroll-201207.name.starts.with.number.txt"
WINAMAX_FREEROLL = "regression-tour/Winamax/Flop/20110305_Freeroll 150%80(5142226)_real_holdem_no-limit.txt"
# Real parsed buy-ins -- must stay byte-identical (raw-value convention).
REAL_BUYIN_LINES = {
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
}
# Cash game -- the non-tournament branch must not move either.
WINAMAX_CASH_LINE = "PokerStars Game #1440422540:  Hold'em No Limit (€2/€4) - 2020/05/15 09:26:42 ET"


def parse_case(key: str, legacy_config: Any) -> list[Any]:
    parser_class, path = CASE_MAP[key]
    return list(parser_class(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands())


def export(hand: Any) -> str:
    buf = io.StringIO()
    hand.writeHand(buf)
    return buf.getvalue()


@pytest.mark.parametrize("key", [GGPOKER_ANTE, GGPOKER_PN])
def test_unparsed_buyin_is_not_rendered_as_none(key: str, legacy_config: Any) -> None:
    """A tournament hand whose buy-in was never parsed must not print "None"."""
    hands = parse_case(key, legacy_config)
    assert hands
    for hand in hands:
        assert hand.tourNo is not None
        assert hand.buyin is None
        line = export(hand).splitlines()[0]
        assert "None" not in line
        assert f"Tournament #{hand.tourNo}, " in line


def test_unparsed_buyin_omits_the_segment_ggpoker_ante(legacy_config: Any) -> None:
    """The GGPoker ante-in-header hand renders its game type right after the tour number."""
    (hand,) = parse_case(GGPOKER_ANTE, legacy_config)
    line = export(hand).splitlines()[0]
    assert "Tournament #25313424, Hold'em No Limit - Level 1 (100/200)" in line


def test_unparsed_buyin_omits_the_segment_ggpoker_pn(legacy_config: Any) -> None:
    """The hybrid-limit ('pn') branch omits the segment too."""
    (hand,) = parse_case(GGPOKER_PN, legacy_config)
    line = export(hand).splitlines()[0]
    assert "Tournament #25942319, Omaha Pot Limit Pre-Flop, No Limit Post-Flop - Level 18" in line


@pytest.mark.parametrize("key", [PARTY_FREEROLL, WINAMAX_FREEROLL])
def test_freeroll_renders_the_freeroll_label(key: str, legacy_config: Any) -> None:
    """A zero buy-in with no fee is a freeroll, not a "0" token."""
    hands = parse_case(key, legacy_config)
    assert hands
    for hand in hands:
        assert hand.tourNo is not None
        assert hand.buyin == 0
        line = export(hand).splitlines()[0]
        assert "Freeroll Hold'em No Limit" in line
        assert ", 0 Hold'em" not in line


@pytest.mark.parametrize("key", sorted(REAL_BUYIN_LINES))
def test_real_buyin_game_lines_stay_byte_identical(key: str, legacy_config: Any) -> None:
    """Hands with a real parsed buy-in must render exactly as before the fix."""
    (hand,) = parse_case(key, legacy_config)[:1]
    assert hand.tourNo is not None
    assert hand.buyin not in (None, 0)
    assert export(hand).splitlines()[0] == REAL_BUYIN_LINES[key]


def test_cash_game_line_stays_byte_identical(legacy_config: Any) -> None:
    """The non-tournament branch is untouched."""
    (hand,) = parse_case("winamax/nlhe_cash.txt", legacy_config)
    assert hand.tourNo is None
    assert export(hand).splitlines()[0] == WINAMAX_CASH_LINE


def make_hand(buyin: Any, fee: Any) -> Any:
    """A bare Hand carrying only what _buyin_game_line_segment() reads."""
    hand = Hand.__new__(Hand)
    hand.buyin = buyin
    hand.fee = fee
    return hand


@pytest.mark.parametrize(
    ("buyin", "fee", "expected"),
    [
        pytest.param(None, None, "", id="unparsed"),
        pytest.param(0, 0, "Freeroll ", id="freeroll-zero-fee"),
        pytest.param(0, None, "Freeroll ", id="freeroll-no-fee"),
        pytest.param(500, 50, "500 ", id="real-buyin"),
        pytest.param(20000, 1500, "20000 ", id="real-buyin-cents"),
    ],
)
def test_buyin_game_line_segment(buyin: Any, fee: Any, expected: str) -> None:
    """Unit pin for the rendering rule (AttributeError before the fix)."""
    assert make_hand(buyin, fee)._buyin_game_line_segment() == expected
