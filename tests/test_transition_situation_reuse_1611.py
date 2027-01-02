"""Transition validation reuses prepared situations for the same hand."""

from fpdb_3_legacy import player_situations
from fpdb_3_legacy.draw_decision_reference import prepared_draw_stats, transition_inputs
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars


def test_transition_reuses_only_matching_prepared_inputs(legacy_config, monkeypatch):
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
    stats = prepared_draw_stats(hand)
    players, actions = stats.getHandsPlayers(), stats.getHandsActions()
    original = player_situations._ordered_rows
    calls = []

    def ordered(rows):
        calls.append(1)
        return original(rows)

    monkeypatch.setattr(player_situations, "_ordered_rows", ordered)
    current = transition_inputs(hand, players, actions)
    assert calls == []
    baseline = transition_inputs(hand, players, dict(actions))
    assert calls == [1]
    assert current == baseline
