"""Additional strict contract witnesses for Wave 21."""

from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.statistical_decisions import fold_to_3bet_after_open_for_hand as project
from tests.test_wave21_1704_counter_audit import example7, sample, source


def hand05():
    return sample(source("99000000005"))


def source_seat(hand, name):
    if not hasattr(hand, "_source_seats"):
        hand._source_seats = tuple((seat, player, stack, False) for seat, player, stack, *_ in hand.players)
    verified = getattr(hand, "_verified_source_seats", None)
    if verified is not None:
        return verified[name]
    return next(seat[0] for seat in hand._source_seats if seat[1] == name)


def assert_fold(result, expected_key=(99000000005, "Btn", 0, 4, 7)):
    ((key, decision),) = result
    assert key == expected_key
    assert (decision.event, decision.opportunity, decision.can_raise) == (True, True, False)
    assert decision.exclusion_reason is None
    return decision


@pytest.mark.parametrize("mapping", [False, True])
def test_valid_fold_and_missing_evidence(mapping):
    hand, players, rows, rights = hand05()
    actions = {r["actionNo"]: r for r in reversed(rows)} if mapping else rows
    decision = assert_fold(project(hand, players, actions, rights))
    assert decision.legality is not None
    assert decision.legality.player_id == "Btn"
    rights.pop(list(rights)[-1])
    ((key, unknown),) = project(hand, players, actions, rights)
    assert key == (99000000005, "Btn", 0, 4, 7)
    assert (unknown.event, unknown.opportunity, unknown.can_raise) == (None, None, None)
    assert unknown.exclusion_reason == "LEGALITY_UNKNOWN"


def test_same_price_swapped_players_rejected():
    hand, players, rows, rights = example7()
    first, second = list(rights)[-2:]
    assert rights[first].to_call == rights[second].to_call == Decimal("0.20")
    assert rights[first].can_raise is True and rights[second].can_raise is False
    ((key, valid),) = project(hand, players, rows, rights)
    assert key == first
    assert (valid.event, valid.opportunity, valid.can_raise) == (True, True, True)
    rights[first], rights[second] = rights[second], rights[first]
    with pytest.raises(ValueError, match="legal player differs"):
        project(hand, players, rows, rights)


def test_same_actor_previous_decision_rejected():
    hand, players, rows, rights = hand05()
    first, last = [k for k in rights if k[1] == "Btn"]
    rights[last] = rights[first]
    reason = (
        "legal source_id source_action differs"
        if getattr(rights[first], "source_id", None)
        else "legal to_call differs"
    )
    with pytest.raises(ValueError, match=reason):
        project(hand, players, rows, rights)


@pytest.mark.parametrize(
    "field,value",
    [("hand_id", 1), ("player_id", "Small"), ("street", 1), ("street_action_index", 3), ("action_no", 6)],
)
def test_context_value_identity_rejected(field, value):
    from fpdb_3_legacy.player_situations import decision_contexts

    hand, players, rows, rights = hand05()
    key = list(rights)[-1]
    contexts = decision_contexts(hand, players, rows, rights)
    legal = next(context for context in contexts if context.decision_key == key)
    rights[key] = replace(legal, **{field: value})
    with pytest.raises(ValueError, match=f"legal {field} differs"):
        project(hand, players, rows, rights)


def test_context_value_with_cents_is_supported():
    from fpdb_3_legacy.player_situations import decision_contexts

    hand, players, rows, rights = hand05()
    key = list(rights)[-1]
    rights[key] = next(
        context for context in decision_contexts(hand, players, rows, rights) if context.decision_key == key
    )
    assert_fold(project(hand, players, rows, rights))


@pytest.mark.parametrize(
    "field,value",
    [("room", "other"), ("hand", "1"), ("variant", "PLO4"), ("seat", True), ("street", "flop"), ("source_action", 4)],
)
def test_nested_source_identity_rejected(field, value):
    hand, players, rows, rights = hand05()
    key = list(rights)[-1]
    source_id = SimpleNamespace(
        room=hand.sitename,
        hand=str(hand.handid),
        variant="NLHE",
        seat=source_seat(hand, "Btn"),
        street="preflop",
        source_action=7,
    )
    legal = SimpleNamespace(
        can_fold=True, can_call=True, can_raise=False, rule_provenance="fixture", source_id=source_id
    )
    rights[key] = legal
    assert_fold(project(hand, players, rows, rights))
    setattr(source_id, field, value)
    with pytest.raises(ValueError, match=f"legal source_id {field} differs"):
        project(hand, players, rows, rights)


@pytest.mark.parametrize("field,value", [("facing_seat", 2), ("facing_source_action", 4)])
def test_nested_facing_identity_rejected(field, value):
    hand, players, rows, rights = hand05()
    legal = SimpleNamespace(
        can_fold=True,
        can_call=True,
        can_raise=False,
        rule_provenance="fixture",
        facing_seat=source_seat(hand, "Big"),
        facing_source_action=6,
    )
    rights[list(rights)[-1]] = legal
    assert_fold(project(hand, players, rows, rights))
    setattr(legal, field, value)
    with pytest.raises(ValueError, match=f"legal {field} differs"):
        project(hand, players, rows, rights)


@pytest.mark.parametrize(
    "field,value",
    [
        ("live_price", Decimal("9")),
        ("street_commitment", Decimal("9")),
    ],
)
def test_wrong_monetary_facts_rejected(field, value):
    hand, players, rows, rights = hand05()
    key = list(rights)[-1]
    rights[key] = replace(rights[key], **{field: value})
    with pytest.raises(ValueError, match=f"legal {field} differs"):
        project(hand, players, rows, rights)


@pytest.mark.parametrize(
    "field,value",
    [
        ("actionNo", True),
        ("actionNo", None),
        ("actionNo", "7"),
        ("streetActionNo", False),
        ("streetActionNo", 1),
    ],
)
@pytest.mark.parametrize("mapping", [False, True])
def test_invalid_source_numbers_rejected(field, value, mapping):
    hand, players, rows, rights = hand05()
    actions = {r["actionNo"]: r for r in rows} if mapping else rows
    rows[-1][field] = value
    with pytest.raises(ValueError, match="actionNo|streetActionNo"):
        project(hand, players, actions, rights)


def test_source_numbers_exclude_integer_subclasses():
    class SourceInteger(int):
        @property
        def __class__(self):
            return int

    hand, players, rows, rights = hand05()
    rows[-1]["actionNo"] = SourceInteger(rows[-1]["actionNo"])
    with pytest.raises(ValueError, match="actionNo"):
        project(hand, players, rows, rights)


def test_nested_identity_rejects_spoofed_class():
    class SourceInteger(int):
        @property
        def __class__(self):
            return int

    hand, players, rows, rights = hand05()
    key = list(rights)[-1]
    source_id = SimpleNamespace(
        room=hand.sitename,
        hand=str(hand.handid),
        variant="NLHE",
        seat=source_seat(hand, "Btn"),
        street="preflop",
        source_action=SourceInteger(key[-1]),
    )
    rights[key] = SimpleNamespace(can_fold=True, rule_provenance="fixture", source_id=source_id)
    with pytest.raises(ValueError, match="legal source_id source_action differs"):
        project(hand, players, rows, rights)


def test_rights_reject_spoofed_boolean_class():
    class PretendBool:
        @property
        def __class__(self):
            return bool

    hand, players, rows, rights = hand05()
    rights[list(rights)[-1]] = SimpleNamespace(can_fold=PretendBool(), rule_provenance="fixture")
    with pytest.raises(ValueError, match="legal can_fold must be bool"):
        project(hand, players, rows, rights)


def test_provenance_requires_real_nonempty_text():
    class PretendText:
        @property
        def __class__(self):
            return str

        def strip(self):
            return "fixture"

    class Text(str):
        def strip(self, *args, **kwargs):
            return "fixture" if not self else ""

    hand, players, rows, rights = hand05()
    key = list(rights)[-1]
    legal = SimpleNamespace(can_fold=True, can_call=True, can_raise=False, rule_provenance=Text("fixture"))
    rights[key] = legal
    assert_fold(project(hand, players, rows, rights))
    for provenance in (PretendText(), Text("  ")):
        legal.rule_provenance = provenance
        with pytest.raises(ValueError, match="legal rule_provenance must be nonempty text"):
            project(hand, players, rows, rights)


def test_mapping_key_conflict_rejected():
    hand, players, rows, rights = hand05()
    actions = {r["actionNo"]: r for r in rows}
    actions[99] = actions.pop(7)
    with pytest.raises(ValueError, match="mapping key"):
        project(hand, players, actions, rights)


@pytest.mark.parametrize("field", ["can_check", "can_bet", "can_call", "can_fold", "can_raise", "can_complete"])
@pytest.mark.parametrize("value", [0, 1, "false"])
def test_non_boolean_rights_rejected(field, value):
    hand, players, rows, rights = hand05()
    legal = SimpleNamespace(can_fold=True, can_call=True, can_raise=False, rule_provenance="fixture")
    setattr(legal, field, value)
    rights[list(rights)[-1]] = legal
    with pytest.raises(ValueError, match=f"legal {field} must be bool"):
        project(hand, players, rows, rights)


@pytest.mark.parametrize("provenance", ["", "  ", 42, False])
def test_invalid_provenance_rejected(provenance):
    hand, players, rows, rights = hand05()
    rights[list(rights)[-1]] = SimpleNamespace(can_fold=True, rule_provenance=provenance)
    with pytest.raises(ValueError, match="rule_provenance"):
        project(hand, players, rows, rights)


@pytest.mark.parametrize("fold", [None, False, True])
def test_strict_fold_states_and_independent_raise(fold):
    hand, players, rows, rights = hand05()
    rights[list(rights)[-1]] = SimpleNamespace(can_fold=fold, can_call=True, can_raise=False, rule_provenance="fixture")
    ((key, decision),) = project(hand, players, rows, rights)
    assert key == (99000000005, "Btn", 0, 4, 7)
    expected = {
        None: (None, None, "LEGALITY_UNKNOWN"),
        False: (None, None, "RESPONSE_UNSUPPORTED"),
        True: (True, True, None),
    }
    assert (decision.event, decision.opportunity, decision.exclusion_reason) == expected[fold]
    assert decision.can_raise is False


def test_absent_provenance_leaves_rights_unknown():
    hand, players, rows, rights = hand05()
    rights[list(rights)[-1]] = SimpleNamespace(can_fold=True, can_call=True, can_raise=True)
    ((_, decision),) = project(hand, players, rows, rights)
    assert (decision.event, decision.opportunity, decision.can_raise) == (None, None, None)
    assert decision.exclusion_reason == "LEGALITY_UNKNOWN"


def test_minimal_valid_rights_preserve_fold():
    hand, players, rows, rights = hand05()
    rights[list(rights)[-1]] = SimpleNamespace(
        can_fold=True, can_call=True, can_raise=False, rule_provenance=" fixture "
    )
    assert_fold(project(hand, players, rows, rights))


def test_corrupt_five_bet_counter_rejected():
    from tests.test_issue_1450_five_bet_level import opener_five_bet

    hand, players, rows, rights = sample(opener_five_bet())
    result = project(hand, players, rows, rights)
    assert isinstance(result, tuple)
    assert len(result) == 0
    rows[-1]["raiserCount"] = 2
    with pytest.raises(ValueError, match="raise prefix"):
        project(hand, players, rows, rights)


def test_corrupt_prefix_counter_rejected():
    hand, players, rows, rights = hand05()
    rows[3]["raiserCount"] = 2
    with pytest.raises(ValueError, match="raiserCount differs"):
        project(hand, players, rows, rights)


@pytest.mark.parametrize("count", [0, 1, 3, 4])
def test_source_opener_not_hidden_by_bad_counter(count):
    hand, players, rows, rights = hand05()
    rows[-1]["raiserCount"] = count
    with pytest.raises(ValueError, match="raise prefix"):
        project(hand, players, rows, rights)


def test_corrupt_price_rejected():
    hand, players, rows, rights = hand05()
    rows[-1]["toCall"] = 69
    with pytest.raises(ValueError, match="toCall differs"):
        project(hand, players, rows, rights)


@pytest.mark.parametrize("mapping", [False, True])
def test_duplicate_opener_response_rejected(mapping):
    hand, players, rows, rights = hand05()
    key = list(rights)[-1]
    duplicate = dict(rows[-1], actionNo=8, streetActionNo=6)
    rows.append(duplicate)
    rights[(*key[:3], 5, 8)] = SimpleNamespace(can_fold=True, can_call=True, can_raise=False, rule_provenance="fixture")
    actions = {r["actionNo"]: r for r in rows} if mapping else rows
    with pytest.raises(ValueError, match="opener folded or all-in"):
        project(hand, players, actions, rights)


def test_all_in_opener_cannot_respond():
    hand, players, rows, rights = hand05()
    rows[3]["allIn"] = True
    with pytest.raises(ValueError, match="opener folded or all-in"):
        project(hand, players, rows, rights)


def test_zero_stack_cannot_have_a_fold_right():
    hand, players, rows, rights = hand05()
    key = list(rights)[-1]
    rights[key] = replace(rights[key], remaining_stack=Decimal(0))
    with pytest.raises(ValueError, match="positive remaining stack"):
        project(hand, players, rows, rights)


def test_zero_raise_target_rejected():
    hand, players, rows, rights = hand05()
    rows[5]["raiseTo"] = 0
    with pytest.raises(ValueError, match="raiseTo must be a positive"):
        project(hand, players, rows, rights)


def test_live_price_checked_against_blind_rows():
    hand, players, rows, rights = hand05()
    key = list(rights)[-1]
    rights[key] = replace(rights[key], live_price=Decimal("9"))
    with pytest.raises(ValueError, match="legal live_price differs"):
        project(hand, players, rows, rights)


def test_missing_blind_in_global_sequence_rejected():
    hand, players, rows, rights = hand05()
    del rows[1]
    with pytest.raises(ValueError):
        project(hand, players, rows, rights)


def test_unproven_live_price_rejected_without_blinds():
    from fpdb_3_legacy.statistical_decisions import _fold_prefix

    _, _, rows, _ = hand05()
    with pytest.raises(ValueError, match="blind|price"):
        _fold_prefix(rows[2:], len(rows) - 2)


def test_inconsistent_blind_price_rejected():
    hand, players, rows, rights = hand05()
    rows[1]["amount"] = 11
    with pytest.raises(ValueError, match="toCall|price"):
        project(hand, players, rows, rights)


def test_nominal_blind_must_match_even_if_to_call_was_altered():
    hand, players, rows, rights = hand05()
    rows[1]["amount"] = 11
    rows[2]["toCall"] = rows[3]["toCall"] = 11
    rows[5]["toCall"] = 19
    with pytest.raises(ValueError, match="nominal source price"):
        project(hand, players, rows, rights)


@pytest.mark.parametrize("value", ["missing", None, 42, False, []])
def test_forced_source_action_requires_text_type(value):
    from fpdb_3_legacy.player_situations import enumerate_situations
    from fpdb_3_legacy.statistical_decisions import _validate_blind_amounts

    hand, players, rows, _ = hand05()
    situation = enumerate_situations(hand, players, rows)[-1]
    _validate_blind_amounts(situation, rows[:2])  # valid blind rows remain accepted
    if value == "missing":
        del rows[0]["actionType"]
    else:
        rows[0]["actionType"] = value
    with pytest.raises(ValueError, match="forced source action requires a type"):
        _validate_blind_amounts(situation, rows[:2])


@pytest.mark.parametrize("missing", ["small blind", "big blind"])
def test_missing_blind_even_after_renumbering_rejected(missing):
    from fpdb_3_legacy.statistical_decisions import _fold_prefix

    _, _, rows, _ = hand05()
    rows = [row for row in rows if row["actionType"] != missing]
    with pytest.raises(ValueError, match="blind|price"):
        _fold_prefix(rows, len(rows) - 1)


def test_missing_raise_target_rejected():
    hand, players, rows, rights = hand05()
    del rows[5]["raiseTo"]
    with pytest.raises(ValueError, match="raiseTo"):
        project(hand, players, rows, rights)


def test_non_increasing_raise_target_rejected():
    hand, players, rows, rights = hand05()
    rows[5]["raiseTo"] = rows[3]["raiseTo"]
    with pytest.raises(ValueError, match="does not increase"):
        project(hand, players, rows, rights)


def test_inconsistent_pre_action_call_price_rejected():
    hand, players, rows, rights = hand05()
    rows[3]["toCall"] += 1
    with pytest.raises(ValueError, match="toCall|price"):
        project(hand, players, rows, rights)


def test_later_action_does_not_change_earlier_decision():
    hand, players, rows, rights = example7()
    key = list(rights)[-2]
    ((before_key, before),) = project(
        hand, players, rows[:-1], {k: v for k, v in rights.items() if k != list(rights)[-1]}
    )
    assert before_key == key
    assert (before.event, before.opportunity, before.can_raise) == (True, True, True)
    rows[-1]["raiserCount"] = 99
    ((actual, after),) = project(hand, players, rows, rights)
    assert actual == key
    assert (after.event, after.opportunity, after.can_raise) == (before.event, before.opportunity, before.can_raise)


def test_call_is_opportunity_without_fold():
    hand, players, rows, rights = hand05()
    rows[-1]["actionType"] = "calls"
    ((key, decision),) = project(hand, players, rows, rights)
    assert key == (99000000005, "Btn", 0, 4, 7)
    assert (decision.event, decision.opportunity, decision.can_raise) == (False, True, False)
    assert decision.exclusion_reason is None
