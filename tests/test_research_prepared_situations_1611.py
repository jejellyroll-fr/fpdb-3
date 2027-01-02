"""Draw research uses the situations prepared for the current statistics pass."""

from dataclasses import replace
from decimal import Decimal
from importlib import import_module

from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.research_draw_advantage import DrawRuleProfile, _hand_decisions


def test_prepared_situations_match_reconstruction(legacy_config, monkeypatch):
    source = """PokerStars Hand #1301: 5 Card Draw Limit ($0.50/$1.00 USD) - 2026/01/01 12:00:00 ET
Table 'Synthetic' 2-max Seat #1 is the button
Seat 1: Aster ($10.00 in chips)
Seat 2: Beryl ($10.00 in chips)
Aster: posts small blind $0.50
Beryl: posts big blind $1.00
*** DEALING HANDS ***
Dealt to Aster [As Kc Qh Jd 2c]
Aster: calls $0.50
Beryl: checks
*** DRAW ***
Aster: stands pat
Beryl: discards 3 cards
Beryl: checks
Aster: bets $1.00
Beryl: folds
Uncalled bet ($1.00) returned to Aster
Aster collected $2.00 from pot
*** SUMMARY ***
Total pot $2.00 | Rake $0.00
Seat 1: Aster collected ($2.00)
Seat 2: Beryl folded
"""
    hand = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False).processHand(source)
    derived = import_module("fpdb_3_legacy.DerivedStats")
    situations = import_module("fpdb_3_legacy.player_situations")
    original = situations.enumerate_situations
    builds = []

    def enumerate_counted(*args, **kwargs):
        builds.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(derived, "enumerate_situations", enumerate_counted)
    monkeypatch.setattr(situations, "enumerate_situations", enumerate_counted)
    profile = DrawRuleProfile("synthetic-v1", {0: Decimal("1"), 1: Decimal("1")}, 4)
    prepared = []
    current = _hand_decisions(hand, profile, situations_out=prepared)
    assert len(builds) == 1
    assert current[0] and prepared

    monkeypatch.setattr(derived.DerivedStats, "getSituations", lambda self: None)
    rebuilt = []
    previous = _hand_decisions(hand, profile, situations_out=rebuilt)
    assert len(builds) == 3
    def comparable(result):
        decisions, had_rows, counts = result
        return ([(replace(d, prior_actions=tuple(d.prior_actions) if d.prior_actions is not None else None), action)
                 for d, action in decisions], had_rows, counts)

    assert comparable(current) == comparable(previous)
    assert prepared == rebuilt
    builds.clear()
    assert comparable(_hand_decisions(hand, profile)) == comparable(current)
    assert len(builds) == 2
