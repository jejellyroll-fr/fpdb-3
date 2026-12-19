"""Game-line name tables cover every value a parser can emit (#1268).

``writeHand()`` builds its game line through name tables, and raised
``KeyError`` when a parser produced a value the table did not cover, crashing
"Copy hand history":

- ``Hand.MS`` (mixed-game display names) had no entry for the values
  ``WinamaxToFpdb.mixes`` can emit -- non-mixed Winamax hands carry
  ``mixed='none'`` (the converter's default for "not mixed", see
  ``HandHistoryConverter``) and crashed on ``MS['none']`` (25 corpus hands);
  ``'10game'`` was missing too (latent: no corpus file exercises it).
- ``LIMIT_TYPE_NAMES`` (#1255) covered only nl/pl/fl/cn/cp, while the
  canonical registry ``parser_contract.LIMIT_TYPES`` also allows ``'hp'``
  (Merge half-pot limit -- one crashing corpus hand) and ``'al'`` (Winning
  All-in or Fold -- latent).

The fixes: the tables gain the missing entries, the Winamax parser treats
``'none'`` as not-mixed, and the tables are pinned against the values the
parsers can emit so they cannot drift again. Byte identity is the constraint:
only hands that crashed before may change output (per-hand corpus sweep,
fixed ``PYTHONHASHSEED``: ok->ok byte-identical, ok->crash forbidden,
crash->ok only at the game-line sites). The data-guard crashes are #1267.
"""

from __future__ import annotations

import io
from typing import Any

import pytest

from fpdb_3_legacy import parser_contract
from fpdb_3_legacy.Hand import LIMIT_TYPE_NAMES, Hand
from fpdb_3_legacy.WinamaxToFpdb import Winamax
from tests.test_live_parser_regression import CASES

CASE_MAP = {key: (parser_class, path) for key, parser_class, path in CASES}

WINAMAX_CASH = "winamax/nlhe_cash.txt"
WINAMAX_TOUR = "regression-tour/Winamax/Flop/20110305_Freeroll 150%80(5142226)_real_holdem_no-limit.txt"
MERGE_HPL = "regression/Merge/Draw/Badugi-HPL-USD-0.50-0.50-201104.Sample.txt"
GGPOKER_PN = "regression-tour/GGPoker/Flop/PLO-NLO-6max-MTT-USD-8.40-202104.KO.txt"
STARS_PN = "regression-tour/Stars/Flop/PLNL-USD-STT-200-201209.txt"


def parse_case(key: str, legacy_config: Any) -> list[Any]:
    parser_class, path = CASE_MAP[key]
    return list(parser_class(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands())


def export(hand: Any) -> str:
    buf = io.StringIO()
    hand.writeHand(buf)
    return buf.getvalue()


def test_limit_type_names_cover_the_canonical_registry() -> None:
    """Drift pin: every limit type parser_contract allows must have a name."""
    assert parser_contract.LIMIT_TYPES <= set(LIMIT_TYPE_NAMES)


def test_ms_covers_every_mixed_value_winamax_can_emit() -> None:
    """Drift pin: every mixed-game value the Winamax parser maps must be named."""
    assert set(Winamax.mixes.values()) <= set(Hand.MS)


@pytest.mark.parametrize(
    "key",
    [
        pytest.param(WINAMAX_CASH, id="winamax-cash"),
        pytest.param(WINAMAX_TOUR, id="winamax-tournament"),
        pytest.param("regression/Winamax/Flop/NLHE-5max-EUR-2.00-4.00-202005.action.error.txt", id="winamax-nlhe-5max"),
        pytest.param(
            "regression/Winamax/Draw/Triple Draw 2-7-FL-6max-play-0.50-1.00-201610.export.txt", id="winamax-draw"
        ),
        pytest.param(GGPOKER_PN, id="ggpoker-pn"),
        pytest.param(STARS_PN, id="stars-pn"),
        pytest.param(MERGE_HPL, id="merge-badugi-hpl"),
    ],
)
def test_previously_crashing_game_line_hands_export(key: str, legacy_config: Any) -> None:
    """These hands raised KeyError in the game line before #1268.

    The 'pn' and 'hp' hands also rely on #1267's data guards for their full
    export; those guards are merged on development, so on this branch (based
    on post-#1271 development) they export end to end.
    """
    hands = parse_case(key, legacy_config)
    assert hands
    for hand in hands:
        text = export(hand)
        assert text.startswith("PokerStars Game #")


def test_winamax_non_mixed_hand_takes_the_non_mixed_game_line(legacy_config: Any) -> None:
    """A non-mixed Winamax hand must not print a mixed-game name (or 'none')."""
    (hand,) = parse_case(WINAMAX_CASH, legacy_config)[:1]
    assert hand.mixed is None
    first_line = export(hand).splitlines()[0]
    assert "none" not in first_line.lower()
    assert "HORSE" not in first_line and "8-Game" not in first_line and "10-Game" not in first_line


def test_merge_half_pot_limit_game_line_names_its_limit(legacy_config: Any) -> None:
    """The Badugi-HPL hand's game line names its half-pot limit."""
    (hand,) = parse_case(MERGE_HPL, legacy_config)
    assert hand.gametype["limitType"] == "hp"
    line = hand.writeGameLine()
    assert line.startswith("PokerStars Game #")
    assert "Half Pot Limit" in line


@pytest.mark.parametrize("key", [GGPOKER_PN, STARS_PN])
def test_pn_game_line_names_the_hybrid_limit(key: str, legacy_config: Any) -> None:
    """The 'pn' (pot-limit pre-flop / no-limit post-flop) hands name the hybrid limit."""
    (hand,) = parse_case(key, legacy_config)[:1]
    assert hand.gametype["limitType"] == "pn"
    line = hand.writeGameLine()
    assert "Pot Limit Pre-Flop, No Limit Post-Flop" in line


def test_mixed_game_line_uses_the_ms_name() -> None:
    """A hand that IS mixed still renders its MS display name."""
    import datetime

    hand = Hand.__new__(Hand)
    hand.handid = "1"
    hand.tourNo = None
    hand.mixed = "8game"
    hand.gametype = {"category": "holdem", "limitType": "nl"}
    hand.sb = 1
    hand.bb = 2
    hand.sym = "$"
    hand.startTime = datetime.datetime(2024, 1, 1, 12, 0, 0)
    line = hand.writeGameLine()
    assert "8-Game" in line
