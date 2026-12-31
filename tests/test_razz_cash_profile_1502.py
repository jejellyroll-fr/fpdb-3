"""Production Razz sizing and conservative legality controls."""

from copy import copy, deepcopy
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.razz_room_rules import razz_cash_rules
from fpdb_3_legacy.research_razz_public import razz_public_decisions
from fpdb_3_legacy.research_razz_report import run_razz_research
from tests.helpers.declared_history import NATIVE_POKERSTARS

SOURCE = Path(__file__).parent / "fixtures/hands/pokerstars/stud/razz.txt"


def test_cash_profile_uses_native_bring_in_and_leaves_cap_unknown(legacy_config):
    (hand,) = PokerStars(config=legacy_config, in_path=str(SOURCE), autostart=True).getProcessedHands()
    rules = razz_cash_rules(hand)
    assert rules is not None
    assert [rules[i].bet_size for i in range(5)] == [Decimal(".04"), Decimal(".04")] + [Decimal(".08")] * 3
    assert rules[0].stud_bring_in == Decimal(".02")
    assert all(r.max_full_bets is None and r.all_in_full_bet_fraction is None for r in rules.values())
    rows = razz_public_decisions(hand, rules_by_street=rules)
    observed = {(r.player, r.street, r.metric): (r.eligible, r.occurred) for r in rows}
    assert observed["Player1", 0, "razz_low_door_complete"] == (True, True)
    assert observed["Player1", 1, "razz_bet_vs_brick_4th"] == (True, True)
    assert observed["Player2", 1, "razz_call_brick_4th"] == (True, True)
    assert observed["Player2", 1, "razz_raise_brick_4th"] == (None, False)


@pytest.mark.parametrize("change", [
    {"type": "tour"}, {"category": "studhilo"}, {"limitType": "pl"}, {"mix": "horse"},
    {"homeGame": True}, {"bb": "NaN"}, {"sb": "0.03"},
])
def test_profile_refuses_other_scopes(legacy_config, change):
    (hand,) = PokerStars(config=legacy_config, in_path=str(SOURCE), autostart=True).getProcessedHands()
    other = copy(hand)
    other.gametype = hand.gametype | change
    assert razz_cash_rules(other) is None
    other.gametype = hand.gametype
    other.sitename = "Winamax"
    assert razz_cash_rules(other) is None


def test_short_or_ambiguous_bring_in_is_not_a_rule(legacy_config):
    (hand,) = PokerStars(config=legacy_config, in_path=str(SOURCE), autostart=True).getProcessedHands()
    other = copy(hand)
    other.actions = deepcopy(hand.actions)
    post = other.actions["THIRD"][0]
    other.actions["THIRD"][0] = (*post[:-1], True)
    assert razz_cash_rules(other) is None
    other.actions["THIRD"][0] = post
    other.actions["THIRD"].append(post)
    assert razz_cash_rules(other) is None


def test_default_research_uses_cash_profile_after_import(importer, fresh_db, legacy_config):
    from fpdb_3_legacy.Hand import hand_factory

    importer.addImportFile(str(SOURCE), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == 1
    default = run_razz_research(fresh_db, {})
    explicit = run_razz_research(fresh_db, {}, load_hand=lambda hid: hand_factory(hid, legacy_config, fresh_db),
                                 rules_for_hand=razz_cash_rules)
    assert default == explicit
    assert any(r.metric == "razz_low_door_complete" and r.eligible and r.occurred for r in default.ledger)
    assert any(r.metric == "razz_raise_brick_4th" and r.eligible is None for r in default.ledger)
