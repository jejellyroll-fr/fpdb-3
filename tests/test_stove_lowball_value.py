"""Lowball stove values must respect the capabilities of the pinned evaluator."""

from unittest.mock import MagicMock

import pytest

import fpdb_3_legacy.derived_stats_allin as allin
from fpdb_3_legacy.Card import games
from fpdb_3_legacy.DerivedStats import DerivedStats

pytestmark = pytest.mark.skipif(allin.pokereval is None, reason="requires pypoker-eval")


def _rows(monkeypatch, category, cards):
    base, _, _, streets, last, _ = games[category]
    hand = MagicMock()
    hand.gametype = {"category": category}
    hand.hero = None
    hand.players = [[1, "Player", "100"]]
    hand.playerIds = {"Player": 7}
    hand.dbid_hands = 42
    hand.join_holecards.return_value = cards * 4 if base == "draw" else cards
    stats = DerivedStats()
    stats.handsplayers["Player"] = {"sawShowdown": True, "showed": True, **{f"street{i}Seen": True for i in range(5)}}
    monkeypatch.setattr(stats, "getBoardsDict", lambda *_: {last: {"board": [[]]}})
    monkeypatch.setattr(stats, "getAllInEVDraw", lambda *_: None)
    stats.assembleHandsStove(hand)
    return [row for row in stats.handsstove if row[2] == streets[last]]


@pytest.mark.parametrize("category", ["27_3draw", "27_1draw", "27_razz"])
def test_deuce_seven_never_uses_ordinary_high_or_ace_low(monkeypatch, category):
    engine = MagicMock(wraps=allin.pokereval)
    monkeypatch.setattr(allin, "pokereval", engine)
    rows = _rows(monkeypatch, category, "As 2d 3c 4h 5s".split())
    assert rows and all(row[4:8] == ["n", 1, 0, None] for row in rows)
    engine.best.assert_not_called()


def test_qualified_low_is_not_a_value_for_unrestricted_a5(monkeypatch):
    nine = _rows(monkeypatch, "a5_3draw", "9s 2d 3c 4h 5s".split())
    wheel = _rows(monkeypatch, "a5_3draw", "As 2d 3c 4h 5s".split())
    assert nine and all(row[4:8] == ["n", 1, 0, None] for row in nine)
    assert wheel and all(row[4] == "l" and row[6] > 0 for row in wheel)
