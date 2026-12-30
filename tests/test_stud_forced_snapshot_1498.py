"""Stud decision snapshots retain nominal prices and actual stack payments."""

from decimal import Decimal as D

import pytest

from fpdb_3_legacy import Configuration
from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules, fixed_limit_timeline
from fpdb_3_legacy.player_situations import decision_contexts
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_mixed_intake_synthetic import _rotation


@pytest.mark.parametrize("short_bring_in", [True, False])
def test_stud_forced_post_and_partial_completion_snapshot(short_bring_in):
    source = _rotation()[0]
    if short_bring_in:
        # Six antes of 10 leave Alice 25 for a nominal bring-in of 50.
        source = source.replace("alice (30000 in chips)", "alice (35 in chips)")
        source = source.replace("alice: brings in for 50", "alice: brings in for 25")
        source = source.replace("alice: calls 50\n", "")
    else:
        # Bob has 75 after the ante, enough to exceed the bring-in but
        # insufficient to complete to the full bet of 100.
        source = source.replace("bob (30000 in chips)", "bob (85 in chips)")
        source = source.replace("bob: raises 50 to 100", "bob: raises 25 to 75 and is all-in")
        source = source.replace("alice: calls 50", "alice: calls 25")
    source = source.split("*** 4th STREET ***")[0]
    if short_bring_in:
        source += "Uncalled bet (75) returned to bob\nbob collected 110 from pot\n"
        total = 110
    else:
        source += "bob collected 210 from pot\n"
        total = 210
    source += f"*** SUMMARY ***\nTotal pot {total} | Rake 0\n"
    config = Configuration.Config(file="HUD_config.xml.example")
    hand = PokerStars(config=config, in_path="synthetic", autostart=False).processHand(source)
    hand.stats.getStats(hand)
    rules = {
        i: FixedLimitRules(D(100), 4, stud_bring_in=D(50), rule_provenance="synthetic-stud")
        for i in range(len(hand.actionStreets) - 1)
    }
    stacks = {name: D(stack) for _seat, name, stack, *_ in hand.players}
    timeline = fixed_limit_timeline(
        hand.actions, hand.actionStreets, stacks, {i: D(100) for i in rules}, 4, rules_by_street=rules
    )
    contexts = decision_contexts(hand, legal_decisions=timeline)
    assert all(c.legal_to_call is None and c.legal_call_amount is None for c in decision_contexts(hand))
    assert all(c.player_id != "alice" or c.action_no != 7 for c in contexts)
    bob = next(c for c in contexts if c.player_id == "bob")
    assert bob.action_no == 8
    assert (bob.legal_to_call, bob.legal_call_amount, bob.live_price) == (D(50), D(50), D(50))
    assert bob.fixed_limit_facts["forced_dead"] == "60"
    assert bob.fixed_limit_facts["forced_live"] == ("25" if short_bring_in else "50")
    assert bob.can_complete is short_bring_in
    if short_bring_in:
        assert bob.remaining_stack == D(29990)
        assert "alice" not in bob.opponents_able_to_respond
    else:
        carol = next(c for c in contexts if c.player_id == "carol")
        assert bob.remaining_stack == D(75)
        assert (carol.legal_to_call, carol.legal_call_amount, carol.live_price) == (D(75), D(75), D(75))
        assert carol.can_complete is True
        assert "bob" not in carol.opponents_able_to_respond
