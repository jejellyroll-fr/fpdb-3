"""Persisted Draw action indices must have integer identity semantics."""

from types import SimpleNamespace

import pytest

from fpdb_3_legacy.research_draw_advantage import _DecisionIdentityError, _verify_persisted_actions


def _identity(global_index=1, street_index=0):
    return (global_index, street_index, 1, "A", 10, 2, 1, None, None, False)


def _row(global_index=1, street_index=0):
    return {
        "actionNo": global_index,
        "streetActionNo": street_index,
        "street": 1,
        "player": "A",
        "actionId": 2,
        "amount": 1,
        "raiseTo": None,
        "numDiscarded": None,
        "allIn": False,
    }


@pytest.mark.parametrize("bad", [False, True, 0.0, 1.0, "0", None, -1])
@pytest.mark.parametrize("side", ["stored", "rebuilt", "both"])
def test_invalid_street_index_is_never_accepted_as_equal(bad, side):
    stored = bad if side in {"stored", "both"} else 0
    rebuilt = bad if side in {"rebuilt", "both"} else 0
    hand = SimpleNamespace(_persisted_action_identities=(_identity(street_index=stored),))
    rows = {1: _row(street_index=rebuilt)}
    with pytest.raises(_DecisionIdentityError, match="action_sequence_mismatch"):
        _verify_persisted_actions(hand, rows, required=True, allow_street_index_mismatch=True)
    with pytest.raises(_DecisionIdentityError, match="action_sequence_mismatch"):
        _verify_persisted_actions(hand, rows, required=True)


@pytest.mark.parametrize("bad", [False, True, 1.0, "1", None, 0, -1])
@pytest.mark.parametrize("side", ["stored", "rebuilt", "both"])
def test_invalid_global_index_rejects_the_stream(bad, side):
    stored = bad if side in {"stored", "both"} else 1
    rebuilt = bad if side in {"rebuilt", "both"} else 1
    hand = SimpleNamespace(_persisted_action_identities=(_identity(global_index=stored),))
    with pytest.raises(_DecisionIdentityError, match="action_sequence_mismatch"):
        _verify_persisted_actions(
            hand, {1: _row(global_index=rebuilt)}, required=True, allow_street_index_mismatch=True
        )


def test_duplicate_global_index_rejects_even_identical_streams():
    hand = SimpleNamespace(_persisted_action_identities=(_identity(), _identity()))
    with pytest.raises(_DecisionIdentityError, match="action_sequence_mismatch"):
        _verify_persisted_actions(hand, {1: _row(), 2: _row()}, required=True, allow_street_index_mismatch=True)


def test_valid_zero_street_index_and_isolated_drift():
    hand = SimpleNamespace(_persisted_action_identities=(_identity(), _identity(2, 1)))
    rows = {1: _row(), 2: _row(2, 1)}
    assert _verify_persisted_actions(hand, rows, required=True) == set()
    rows[2]["streetActionNo"] = 9
    assert _verify_persisted_actions(hand, rows, required=True, allow_street_index_mismatch=True) == {2}
    rows[2]["amount"] = 2
    with pytest.raises(_DecisionIdentityError, match="action_sequence_mismatch"):
        _verify_persisted_actions(hand, rows, required=True, allow_street_index_mismatch=True)


@pytest.mark.parametrize("field", ["actionNo", "streetActionNo"])
def test_missing_index_is_rejected_before_sort(field):
    hand = SimpleNamespace(_persisted_action_identities=(_identity(), _identity(2, 1)))
    rows = {1: _row(), 2: _row(2, 1)}
    del rows[2][field]
    with pytest.raises(_DecisionIdentityError, match="action_sequence_mismatch"):
        _verify_persisted_actions(hand, rows, required=True, allow_street_index_mismatch=True)


def test_decimal_and_nullable_business_fields_are_preserved():
    from decimal import Decimal

    identity = list(_identity())
    identity[6] = Decimal("1.25")
    row = _row()
    row["amount"] = Decimal("1.25")
    hand = SimpleNamespace(_persisted_action_identities=(tuple(identity),))
    assert _verify_persisted_actions(hand, {1: row}, required=True) == set()
