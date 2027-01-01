"""Verify final-draw all-in values use the correct lowball rules."""

from decimal import Decimal
from types import SimpleNamespace

import pytest

from fpdb_3_legacy import derived_stats_allin
from fpdb_3_legacy.Card import games
from fpdb_3_legacy.DerivedStats import DerivedStats


@pytest.mark.parametrize(
    ("category", "winner"),
    [("27_3draw", "Seven"), ("27_1draw", "Seven"), ("a5_3draw", "Wheel"), ("a5_1draw", "Wheel")],
)
@pytest.mark.parametrize("reverse", [False, True])
def test_final_draw_equity_uses_variant_rule(category, winner, reverse, monkeypatch):
    assert derived_stats_allin.pokereval is not None
    _, game, _, _, last, ranges = games[category]
    cards = {
        "Wheel": "As 2d 3c 4h 5s".split(),
        "Seven": "2c 3d 4s 6h 7c".split(),
    }
    players = list(reversed(cards)) if reverse else list(cards)
    stats = DerivedStats()
    stats.handsplayers = {name: {"sawShowdown": True, "allInEVCalculated": False} for name in players}
    hand = SimpleNamespace(
        pot=SimpleNamespace(committed=dict.fromkeys(players, Decimal("10")), common={}),
        join_holecards=lambda name, **_: cards[name] * (len(ranges)),
        handid=1581,
    )
    monkeypatch.setattr(stats, "_net_pot_layers", lambda *_: [(Decimal("20"), players)])
    stats.getAllInEVDraw(hand, game, players, {last: {"allin": True}}, last, ranges)
    assert {name: stats.handsplayers[name]["allInEV"] for name in players} == {
        name: 1000 if name == winner else -1000 for name in players
    }
    assert all(stats.handsplayers[name]["allInEVCalculated"] for name in players)


def test_unknown_final_draw_or_earlier_all_in_leaves_equity_unset():
    stats = DerivedStats()
    stats.handsplayers = {name: {"sawShowdown": True, "allInEVCalculated": False} for name in ("A", "B")}
    hand = SimpleNamespace(join_holecards=lambda name, **_: ["As", "2d", "3c", "4h", "0x"])
    ranges = games["27_1draw"][-1]
    stats.getAllInEVDraw(hand, "lowball27", ["A", "B"], {"DRAWONE": {"allin": True}}, "DRAWONE", ranges)
    stats.getAllInEVDraw(hand, "lowball27", ["A", "B"], {"DEAL": {"allin": True}}, "DRAWONE", ranges)
    assert not any(row["allInEVCalculated"] for row in stats.handsplayers.values())
