"""iPoker exports masked pocket cards without a showdown."""

from __future__ import annotations

from pathlib import Path

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Hand import HoldemOmahaHand
from fpdb_3_legacy.iPokerToFpdb import iPoker

FIXTURE = Path(__file__).parent / "fixtures" / "ipoker" / "NLHE-USD-10-1-201901.card.catcher.txt"
HERO = "P793-132146TM"


def _parse(content: str, hero: str | None = None) -> HoldemOmahaHand:
    config = Config()
    parser = iPoker(config, in_path=str(FIXTURE), autostart=False)
    parser.whole_file = content
    if hero is not None:
        parser.hero = hero

    gametype = parser.determineGameType(content)
    hands = parser.allHandsAsList()
    assert len(hands) == 1
    return HoldemOmahaHand(config, parser, parser.sitename, gametype, hands[0])


def test_masked_pockets_in_a_folded_hand_are_not_shown() -> None:
    hand = _parse(FIXTURE.read_text(encoding="utf-8"))

    assert len(hand.players) == 7
    assert hand.shown == set()


def test_real_hero_cards_are_dealt_but_not_shown_before_a_showdown() -> None:
    content = FIXTURE.read_text(encoding="utf-8").replace(
        f'<cards type="Pocket" player="{HERO}">X X</cards>',
        f'<cards type="Pocket" player="{HERO}">SA HK</cards>',
    )
    hand = _parse(content, hero=HERO)

    assert HERO in hand.dealt
    assert hand.shown == set()
