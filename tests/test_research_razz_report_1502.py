"""Razz Research selection over persisted hand histories."""

import shutil
from decimal import Decimal
from pathlib import Path

from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.razz_room_rules import razz_cash_rules
from fpdb_3_legacy.research_browser import RAZZ_PUBLIC_METRIC, preset_to_query, validate_preset
from fpdb_3_legacy.research_razz_report import _selected_razz_ledger, run_razz_research
from tests.helpers.declared_history import NATIVE_POKERSTARS

FIXTURE = Path(__file__).parent / "fixtures/hands/pokerstars/stud/razz.txt"


def test_research_selects_actions_and_preserves_unknown_rights(importer, fresh_db, legacy_config, tmp_path):
    destination = tmp_path / "razz.txt"
    shutil.copy(FIXTURE, destination)
    importer.addImportFile(str(destination), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] >= 1
    def load(hand_id):
        return hand_factory(hand_id, legacy_config, fresh_db)
    def rules(_hand):
        return {
            i: FixedLimitRules(Decimal(size), 4, rule_provenance="synthetic control", stud_bring_in=Decimal(".02"))
            for i, size in enumerate((".04", ".04", ".08"))
        }
    unknown = run_razz_research(fresh_db, {"player": ["Player1"]}, load_hand=load, rules_for_hand=lambda _: None)
    known = run_razz_research(fresh_db, {"player": ["Player1"]}, load_hand=load, rules_for_hand=rules)
    assert unknown.candidate_hands > 0
    assert unknown.ledger and all(row.player == "Player1" for row in unknown.ledger)
    assert all(rate.value is None for rate in unknown.rates.values())
    assert any(rate.denominator for rate in known.rates.values())
    assert all(row.database_hand_id and row.site for row in known.ledger)
    empty = run_razz_research(fresh_db, {"player": ["missing"]}, load_hand=load)
    assert empty.ledger == () and empty.candidate_hands == 0
    default = run_razz_research(fresh_db, {"player": ["Player1"]})
    resolved = run_razz_research(fresh_db, {"player": ["Player1"]}, load_hand=load, rules_for_hand=razz_cash_rules)
    assert default.ledger == resolved.ledger
    assert any(rate.denominator for rate in default.rates.values())

    def corrupted(hand_id):
        hand = load(hand_id)
        source = list(hand._persisted_action_identities)
        first = list(source[0])
        first[5] = -999
        source[0] = tuple(first)
        hand._persisted_action_identities = source
        return hand

    invalid = run_razz_research(fresh_db, {"player": ["Player1"]}, load_hand=corrupted)
    assert not invalid.ledger
    assert invalid.exclusions["decision_identity_unreconciled"] == invalid.candidate_hands

    def wrong_hand(hand_id):
        hand = load(hand_id)
        hand.handid_selected = -1
        return hand

    wrong = run_razz_research(fresh_db, {"player": ["Player1"]}, load_hand=wrong_hand)
    assert not wrong.ledger and wrong.exclusions["decision_identity_unreconciled"] == wrong.candidate_hands

    def invalid_rules(_hand):
        raise ValueError("invalid test policy")

    failed = run_razz_research(fresh_db, {"player": ["Player1"]}, load_hand=load, rules_for_hand=invalid_rules)
    assert not failed.ledger and failed.exclusions["reconstruction_failed"] == failed.candidate_hands

    _check_identity_controls(known, load, rules, fresh_db)


def _check_identity_controls(known, load, rules, fresh_db):
    sample = known.ledger[0]
    original_id = sample.database_hand_id
    valid = load(original_id)
    broken = load(original_id)
    broken.handid_selected = -1
    selection = {(sample.player, sample.action_no)}
    rows, unavailable, exclusions = _selected_razz_ledger(
        {original_id: valid, original_id + 1: broken},
        {original_id: selection, original_id + 1: selection}, rules,
    )
    assert rows and all(row.database_hand_id == original_id for row in rows) and unavailable == 1
    assert exclusions["decision_identity_unreconciled"] == 1

    def wrong_street_index(hand_id):
        hand = load(hand_id)
        if hand_id == original_id:
            source = list(hand._persisted_action_identities)
            for index, row in enumerate(source):
                if row[0] == sample.action_no:
                    changed = list(row)
                    changed[1] += 1
                    source[index] = tuple(changed)
                    break
            hand._persisted_action_identities = source
        return hand

    mismatch = run_razz_research(fresh_db, {"player": ["Player1"]}, load_hand=wrong_street_index)
    assert mismatch.exclusions["street_action_index_mismatch"] >= 1
    assert not any(row.database_hand_id == original_id and row.action_no == sample.action_no for row in mismatch.ledger)


def test_razz_preset_uses_adapter():
    preset = validate_preset({"metric": RAZZ_PUBLIC_METRIC, "filters": {"player": ["Player1"]}})
    assert preset["metric"] == RAZZ_PUBLIC_METRIC
    import pytest
    with pytest.raises(ValueError, match="Razz Research adapter"):
        preset_to_query(preset)
    with pytest.raises(ValueError, match="group_by"):
        validate_preset({"metric": RAZZ_PUBLIC_METRIC, "group_by": ["player"]})
