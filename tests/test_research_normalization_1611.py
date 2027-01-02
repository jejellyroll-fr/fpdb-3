"""The Draw Research path shares one canonical action order per statistics pass."""

from decimal import Decimal
from importlib import import_module

from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.research_draw_advantage import DrawRuleProfile, analyze_draw_advantage_hands


def test_draw_reuses_canonical_order_without_changing_report(legacy_config, monkeypatch):
    text = """PokerStars Hand #1301: 5 Card Draw Limit ($0.50/$1.00 USD) - 2026/01/01 12:00:00 ET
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
    hand = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False).processHand(text)
    derived = import_module("fpdb_3_legacy.DerivedStats")
    situations = import_module("fpdb_3_legacy.player_situations")
    original = situations._ordered_rows
    calls = []

    def ordered(actions):
        calls.append(1)
        return original(actions)

    monkeypatch.setattr(derived, "_ordered_rows", ordered)
    monkeypatch.setattr(situations, "_ordered_rows", ordered)
    profile = DrawRuleProfile("synthetic-v1", {0: Decimal("1"), 1: Decimal("1")}, 4)
    report = analyze_draw_advantage_hands({1: hand}, rule_profile_for_hand=lambda _: profile)
    assert len(calls) == 1
    assert report.decision_ledger
    # Force the compatibility fallback and compare the complete public report.
    monkeypatch.setattr(derived.DerivedStats, "getNormalizedActionRows", lambda self: None)
    baseline = analyze_draw_advantage_hands({1: hand}, rule_profile_for_hand=lambda _: profile)
    assert len(calls) == 3
    assert report.as_dict() == baseline.as_dict()
