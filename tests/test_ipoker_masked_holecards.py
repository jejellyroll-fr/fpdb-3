"""iPoker exports masked pocket cards without a showdown."""

from __future__ import annotations

from pathlib import Path

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Hand import HoldemOmahaHand
from fpdb_3_legacy.iPokerToFpdb import iPoker

FIXTURE = Path(__file__).parent / "fixtures" / "ipoker" / "NLHE-USD-10-1-201901.card.catcher.txt"
HERO = "P793-132146TM"
REVEALED_OPPONENT = "P388-883048WP"


def _parse(content: str, tmp_path: Path, hero: str | None = None) -> HoldemOmahaHand:
    config = Config()
    hand_history = tmp_path / "hand.xml"
    hand_history.write_text(content, encoding="utf-8")
    parser = iPoker(config, in_path=str(hand_history), autostart=False)
    parser.whole_file = content
    if hero is not None:
        parser.hero = hero

    gametype = parser.determineGameType(content)
    hands = parser.allHandsAsList()
    assert len(hands) == 1
    return HoldemOmahaHand(config, parser, parser.sitename, gametype, hands[0])


def test_masked_pockets_in_a_folded_hand_are_not_shown(tmp_path: Path) -> None:
    hand = _parse(FIXTURE.read_text(encoding="utf-8"), tmp_path)

    assert len(hand.players) == 7
    assert hand.shown == set()


def test_real_pocket_cards_are_still_shown(tmp_path: Path) -> None:
    content = FIXTURE.read_text(encoding="utf-8").replace(
        f'<cards type="Pocket" player="{REVEALED_OPPONENT}">X X</cards>',
        f'<cards type="Pocket" player="{REVEALED_OPPONENT}">SA HK</cards>',
    )
    hand = _parse(content, tmp_path)

    assert REVEALED_OPPONENT in hand.shown
    assert HERO not in hand.shown
