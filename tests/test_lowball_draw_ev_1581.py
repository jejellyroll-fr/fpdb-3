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
def test_final_draw_equity_uses_variant_rule(category, winner, reverse):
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
        totalpot=Decimal("20"),
        rake=Decimal("0"),
    )
    assert stats._net_pot_layers(hand, players, stats._bets(hand)) == [(Decimal("20"), players)]
    stats.getAllInEVDraw(hand, game, players, {last: {"allin": True}}, last, ranges)
    assert {name: stats.handsplayers[name]["allInEV"] for name in players} == {
        name: 1000 if name == winner else -1000 for name in players
    }
    assert all(stats.handsplayers[name]["allInEVCalculated"] for name in players)



@pytest.mark.parametrize("early", [False, True])
def test_unknown_or_early_all_in_leaves_equity_unset(early):
    stats = DerivedStats()
    stats.handsplayers = {name: {"sawShowdown": True, "allInEVCalculated": False} for name in ("A", "B")}
    cards = {"A": "As 2d 3c 4h 5s".split(), "B": "Kc Kd 3h 4s 6s".split()}
    if not early:
        cards["A"][-1] = "0x"
    hand = SimpleNamespace(join_holecards=lambda name, **_: cards[name])
    street = "DEAL" if early else "DRAWONE"
    stats.getAllInEVDraw(hand, "lowball27", ["A", "B"], {street: {"allin": True}}, "DRAWONE", [(0, 5)])
    assert all(not row["allInEVCalculated"] and "allInEV" not in row for row in stats.handsplayers.values())


def test_explicit_evaluator_rules_and_controls():
    engine = derived_stats_allin.pokereval
    assert engine is not None
    rules = engine.ranking_capabilities()["rules"]
    for rule in ("low_27", "a5", "low_8", "high", "razz", "badugi"):
        assert rules[rule]["operations"]["rank"]
    wheel = "As 2d 3c 4h 5s".split()
    pair = "Kc Kd 3h 4s 6s".split()
    nine = "9s 8d 6c 3h 2s".split()
    assert engine.rank("low_27", wheel)["value"] < engine.rank("low_27", pair)["value"]
    assert engine.rank("a5", nine)["status"] == "evaluated"
    assert engine.rank("low_8", nine)["status"] == "unqualified"
    assert engine.rank("low_8", wheel)["status"] == "evaluated"
    assert engine.rank("low_8", "As 2d Kh Qc".split(), "3c 4h 5s".split())["status"] == "evaluated"
    assert engine.rank("high", "As Ks Qs Js Ts".split())["value"] > engine.rank("high", pair)["value"]
    assert engine.rank("razz", wheel)["value"] == engine.rank("a5", wheel)["value"]
    assert engine.rank("badugi", "As 2d 3c 4h".split())["status"] == "evaluated"

@pytest.mark.parametrize("reverse", [False, True])
def test_deuce_seven_ace_high_beats_pair_in_both_seats(reverse):
    engine = derived_stats_allin.pokereval
    assert engine is not None
    cards = ["As 2d 3c 4h 5s".split(), "Kc Kd 3h 4s 6s".split()]
    if reverse:
        cards.reverse()
    ranks = [engine.rank("low_27", hand)["value"] for hand in cards]
    assert ranks.index(min(ranks)) == int(reverse)
