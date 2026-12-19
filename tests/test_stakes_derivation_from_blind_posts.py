"""Parser-side sb/bb derivation from blind-post actions (#1299, Action 1).

Some converters (PokerTracker, iPoker) parse small/big blind posts into the
hand's actions but never copy the amounts into ``hand.sb``/``hand.bb``, so the
exported game line carries no stakes parenthetical (post-#1301 rendering)
even though the amounts are on file. Measured on the parser corpus: 271
stakes-None hands have blind posts present (266 with both posts, 5 with only
a big-blind post), all in the 16 tournament files below; 21 stud hands have
no blind posts at all (placeholder gametype, tracked in #1311).

The fix: ``HandHistoryConverter._derive_stakes_from_blind_posts`` derives
``hand.sb``/``hand.bb`` from the hand's own blind-post actions, opted into by
the PokerTracker and iPoker converters via a ``processHand`` override that
runs after the hand is fully parsed. Rules (all pinned below):

- derive only when BOTH posts are present -- never invent a missing value
  (the 5 one-post hands keep the honest no-parenthetical rendering);
- only fill attributes that are None -- existing values are never
  overwritten, so hands that parsed with stakes keep byte-identical output;
- derive from the posts, not from gametype (measured: gametype sb mismatches
  the actual small-blind post in 3 of 40 sampled PokerTracker hands).

Expected effect: exactly the 266 both-posts hands gain a stakes parenthetical
built from their own posts; every other hand stays byte-identical (proven by
the corpus digest sweep). Note the GUI hand viewers read ``hand.sb``/``hand.bb``
directly, so their Stakes field also shows the derived values for these hands
-- same data source, honest improvement, flagged in the PR body.
"""

from __future__ import annotations

import io
import re
from decimal import Decimal
from typing import Any

import pytest

from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.HandHistoryConverter import HandHistoryConverter
from tests.test_live_parser_regression import CASES

CASE_MAP = {key: (parser_class, path) for key, parser_class, path in CASES}

# The 16 files containing stakes-None hands with both blind posts present.
# fixed_P = hands with both posts whose sb/bb are set and equal the posts
# (pre-existing matches + newly derived); both_posts_none = hands with both
# posts still None (must be 0 after the fix; measured on base).
FILE_EXPECTATIONS = {
    "regression-tour/PokerTracker/Flop/NLHE-10max-MTT-USD-5.00-202104.iPoker.txt": (1, 1),
    "regression-tour/PokerTracker/Flop/NLHE-EUR-200-MTT-201901.iPoker.txt": (1, 1),
    "regression-tour/PokerTracker/Flop/NLHE-MTT-EUR-22.25-22.25-202104.KO.iPoker.txt": (1, 1),
    "regression-tour/PokerTracker/Flop/NLHE-USD-SNG-2-201106.iPoker.txt": (235, 235),
    "regression-tour/PokerTracker/Flop/NLHE-USD-SNG-2-201111.Merge.txt": (17, 17),
    "regression-tour/PokerTracker/Flop/PLO-USD-5-201202.Merge.all.in.blind.txt": (1, 1),
    "regression-tour/iPoker/Flop/NLHE-10max-MTT-10-1-201901.Bovada.converted.txt": (1, 1),
    "regression-tour/iPoker/Flop/NLHE-2max-USD-SNG-2000-201210.txt": (9, 1),
    "regression-tour/iPoker/Flop/NLHE-3max-USD-SNG-1.00.Twister.txt": (4, 1),
    "regression-tour/iPoker/Flop/NLHE-EUR-MTT-30-201302.slight.format.change.txt": (1, 1),
    "regression-tour/iPoker/Flop/NLHE-EUR-SNG-0.50.iPoker.it.txt": (1, 1),
    "regression-tour/iPoker/Flop/NLHE-GBP-MTT-5-201403.FPPbuyin.txt": (1, 1),
    "regression-tour/iPoker/Flop/NLHE-USD-10-1-201901.card.catcher.txt": (1, 1),
    "regression-tour/iPoker/Flop/NLHE-USD-MTT-5r-201112.Sample.xml": (8, 1),
    "regression-tour/iPoker/Flop/NLHE-USD-MTT-Freeroll-201107.txt": (5, 1),
    "regression-tour/iPoker/Flop/NLHE-USD-SNG-100-5-201610.new.tourno.format.xml": (1, 1),
}
# file -> (expected fixed_P count, both_posts_none measured on base)

# Pop-B / opt-in-scope controls: representative hands whose game lines must
# stay byte-identical (timestamps normalized). Includes the iPoker stud
# file's pre-existing '(0/0)' rendering (instance-level '0'/'0' defaults in
# the iPoker parser -- a placeholder-class quirk related to #1311, out of
# scope here) and a Merge-parsed HORSE holdem round (Merge is not opted in).
CONTROL_LINES = {
    (
        "regression/Bovada/Stud/7-Stud-USD-2.00-4.00-201205.txt",
        "2604291510",
    ): "PokerStars Game #2604291510:  7 Card Stud Limit - <TIMESTAMP>",
    (
        "regression-tour/iPoker/Stud/7-StudHi-USD-STT-5-201103.txt",
        "4044858766",
    ): "PokerStars Game #4044858766: Tournament #699476041, 550 7 Card Stud Limit - <TIMESTAMP>",
    (
        "regression-tour/iPoker/Stud/7-StudHi-USD-STT-5-201103.txt",
        "4044858923",
    ): "PokerStars Game #4044858923: Tournament #699476041, 550 7 Card Stud Limit - (0/0) - <TIMESTAMP>",
    (
        "regression-tour/Merge/Mixed/HORSE-Tournament-Freeroll.201107.xml",
        "364872421",
    ): "PokerStars Game #364872421: Tournament #36447024, Freeroll Hold'em Limit - (10.00/20.00) - <TIMESTAMP>",
    (
        "regression-tour/Merge/Mixed/HORSE-Tournament-Freeroll.201107.xml",
        "3648705012",
    ): "PokerStars Game #3648705012: Tournament #36447024, Freeroll Razz Limit - <TIMESTAMP>",
}

# Pop-C: hand.sb/bb present but stale vs the actual posts -- must NOT be
# overwritten by the derivation (fill-None-only rule).
EVEREST_FILE = "regression-tour/Everest/LHE-play-STT-201110.new.level.txt"
EVEREST_HANDID = "7144066651"

GAME_LINE_TS_RE = re.compile(r" \d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2} ET$")


def normalize_game_line(line: str) -> str:
    """Mask the machine-dependent trailing timestamp (see #1292)."""
    return GAME_LINE_TS_RE.sub(" <TIMESTAMP>", line)


def parse_case(key: str, legacy_config: Any) -> list[Any]:
    parser_class, path = CASE_MAP[key]
    return list(parser_class(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands())


def export(hand: Any) -> str:
    buf = io.StringIO()
    hand.writeHand(buf)
    return buf.getvalue()


def blind_posts(hand: Any) -> dict[str, Any]:
    """The hand's small/big blind post amounts (player-attributed only)."""
    posts = {}
    for action in hand.actions.get("BLINDSANTES", []):
        player, blindtype, amount = action[0], action[1], action[2]
        if player is not None and blindtype in ("small blind", "big blind"):
            posts[blindtype] = amount
    return posts


@pytest.mark.parametrize("key", sorted(FILE_EXPECTATIONS))
def test_no_both_posts_hand_remains_without_stakes(key: str, legacy_config: Any) -> None:
    """After the fix, every both-posts hand in these files has sb/bb set.

    Red on base: the derivable hands (second element of FILE_EXPECTATIONS)
    are None there.
    """
    expected_fixed_p, derivable_on_base = FILE_EXPECTATIONS[key]
    assert derivable_on_base > 0  # the file really contains derivable hands
    hands = parse_case(key, legacy_config)
    remaining = [h.handid for h in hands if h.sb is None and h.bb is None and len(blind_posts(h)) == 2]
    assert remaining == []


@pytest.mark.parametrize("key", sorted(FILE_EXPECTATIONS))
def test_derived_hands_match_their_blind_posts(key: str, legacy_config: Any) -> None:
    """The count of hands whose sb/bb are set and equal their posts is exact.

    fixed_P = pre-existing matches + newly derived; on base the count is
    lower by exactly the derivable population, so this is red on base.
    """
    expected_fixed_p, _ = FILE_EXPECTATIONS[key]
    hands = parse_case(key, legacy_config)
    count = 0
    for h in hands:
        posts = blind_posts(h)
        if len(posts) == 2 and h.sb is not None and h.bb is not None:
            if str(h.sb) == str(posts["small blind"]) and str(h.bb) == str(posts["big blind"]):
                count += 1
    assert count == expected_fixed_p


@pytest.mark.parametrize("key", sorted(FILE_EXPECTATIONS))
def test_derived_hands_render_the_stakes_parenthetical(key: str, legacy_config: Any) -> None:
    """Every derived hand's game line carries the parenthetical from its posts."""
    hands = parse_case(key, legacy_config)
    checked = 0
    for h in hands:
        posts = blind_posts(h)
        if len(posts) == 2 and h.sb is not None and h.bb is not None:
            if str(h.sb) == str(posts["small blind"]) and str(h.bb) == str(posts["big blind"]):
                line = export(h).splitlines()[0]
                parenthetical = f"({h.sym}{h.sb}/{h.sym}{h.bb})"
                assert parenthetical in line, f"{h.handid}: {line}"
                checked += 1
    assert checked == FILE_EXPECTATIONS[key][0]


@pytest.mark.parametrize(("key", "handid"), sorted(CONTROL_LINES))
def test_control_hands_stay_byte_identical(key: str, handid: str, legacy_config: Any) -> None:
    """Pop-B stud hands, the pre-existing iPoker '(0/0)' quirk, and Merge-parsed
    HORSE rounds must render exactly as before the fix."""
    hands = parse_case(key, legacy_config)
    (hand,) = [h for h in hands if h.handid == handid]
    assert normalize_game_line(export(hand).splitlines()[0]) == CONTROL_LINES[(key, handid)]


def test_one_post_hands_are_not_derived(legacy_config: Any) -> None:
    """The 5 hands with only a big-blind post keep None/None (no invented sb)."""
    key = "regression-tour/PokerTracker/Flop/NLHE-USD-SNG-2-201106.iPoker.txt"
    hands = parse_case(key, legacy_config)
    one_post = [h for h in hands if h.sb is None and h.bb is None and len(blind_posts(h)) == 1]
    assert len(one_post) == 5
    for h in one_post:
        line = export(h).splitlines()[0]
        assert "(None" not in line and "None/" not in line and "/None" not in line


def test_everest_stale_attributes_are_not_overwritten(legacy_config: Any) -> None:
    """Pop-C: present-but-stale sb/bb must survive (fill-None-only rule)."""
    hands = parse_case(EVEREST_FILE, legacy_config)
    (hand,) = [h for h in hands if h.handid == EVEREST_HANDID]
    assert str(hand.sb) == "5" and str(hand.bb) == "10"
    line = normalize_game_line(export(hand).splitlines()[0])
    assert " - (5/10) - " in line


def test_real_stakes_hands_stay_byte_identical(legacy_config: Any) -> None:
    """Control pin: hands that parsed with stakes render exactly as before."""
    expected = {
        "betclic/sko_tournament_2026.txt": "PokerStars Game #58793581296890426: Tournament #58791768883227456, 100 Hold'em No Limit - (600/1200) - <TIMESTAMP>",
        "regression-tour/Stars/Flop/PLNL-USD-STT-200-201209.txt": "PokerStars Game #86183965766: Tournament #2012090038, 20000 Hold'em Pot Limit Pre-Flop, No Limit Post-Flop - Level I (10/20) - <TIMESTAMP>",
        "winamax/nlhe_cash.txt": "PokerStars Game #1440422540:  Hold'em No Limit (€2/€4) - <TIMESTAMP>",
    }
    for key, expected_line in expected.items():
        (hand,) = parse_case(key, legacy_config)[:1]
        assert normalize_game_line(export(hand).splitlines()[0]) == expected_line


def make_synthetic_hand(actions: list[tuple], sb: Any = None, bb: Any = None) -> Any:
    """A bare Hand for helper unit tests."""
    hand = Hand.__new__(Hand)
    hand.sb = sb
    hand.bb = bb
    hand.actions = {"BLINDSANTES": actions}
    return hand


def derive(hand: Any) -> None:
    """Call the shared helper unbound (its body never touches self)."""
    HandHistoryConverter._derive_stakes_from_blind_posts(None, hand)


def test_helper_derives_when_both_posts_present() -> None:
    hand = make_synthetic_hand([("alice", "small blind", Decimal("0.50")), ("bob", "big blind", Decimal("1"))])
    derive(hand)
    assert hand.sb == Decimal("0.50") and hand.bb == Decimal("1")


def test_helper_skips_when_either_post_missing() -> None:
    hand = make_synthetic_hand([("bob", "big blind", Decimal("1"))])
    derive(hand)
    assert hand.sb is None and hand.bb is None


def test_helper_never_overwrites_existing_values() -> None:
    hand = make_synthetic_hand(
        [("alice", "small blind", Decimal("0.50")), ("bob", "big blind", Decimal("1"))],
        sb="5",
        bb="10",
    )
    derive(hand)
    assert hand.sb == "5" and hand.bb == "10"


def test_helper_ignores_playerless_and_non_blind_actions() -> None:
    hand = make_synthetic_hand(
        [
            (None, "small blind", Decimal("0.50")),  # missing small blind: ignored
            ("bob", "big blind", Decimal("1")),
            ("alice", "ante", Decimal("0.10")),
            ("carol", "straddle", Decimal("2")),
        ]
    )
    derive(hand)
    assert hand.sb is None and hand.bb is None  # sb post playerless -> not both posts


def test_helper_fills_only_the_none_attribute_when_posts_complete() -> None:
    hand = make_synthetic_hand(
        [("alice", "small blind", Decimal("0.50")), ("bob", "big blind", Decimal("1"))],
        sb=None,
        bb="2",
    )
    derive(hand)
    assert hand.sb == Decimal("0.50") and hand.bb == "2"
