"""Synthetic tests for offline Fold evidence classification."""

import pytest

from tools.pt4_wave20_fold_evidence import direction, replay, summarize


def row(target="a", actions=(), **kw):
    return {
        "token": "synthetic",
        "target": target,
        "complete": True,
        "position": "BTN",
        "native_event": 1,
        "fpdb_event": 0,
        "native_opportunity": 1,
        "fpdb_opportunity": 0,
        "actions": [{"actor": actor, "action": action} for actor, action in actions],
        **kw,
    }


@pytest.mark.parametrize(
    "target,actions,role,response,intervening",
    [
        ("a", [("a", "RAISE"), ("b", "RAISE"), ("a", "FOLD")], "OPENER", "FOLD", False),
        ("c", [("a", "RAISE"), ("c", "CALL"), ("b", "RAISE"), ("c", "CALL")], "PRIOR_CALLER", "CALL", False),
        ("c", [("a", "RAISE"), ("b", "RAISE"), ("c", "FOLD")], "UNINVESTED", "FOLD", False),
        ("a", [("a", "RAISE"), ("b", "RAISE"), ("c", "RAISE"), ("a", "FOLD")], "OPENER", "FOLD", True),
        ("b", [("a", "RAISE"), ("b", "RAISE"), ("a", "FOLD")], "UNINVESTED", "TARGET_IS_3BETTOR", False),
        ("c", [("a", "RAISE"), ("b", "RAISE")], "UNINVESTED", "NO_RECORDED_RESPONSE", False),
    ],
)
def test_recorded_roles(target, actions, role, response, intervening):
    result = replay(row(target, actions))
    assert (result["role"], result["response"], result["intervening_raise"]) == (role, response, intervening)
    assert result["native_attribution"] == "UNVERIFIED"
    assert result["legal_raise_right"] == "UNKNOWN"


def test_incomplete_is_unknown():
    result = replay(row(actions=[("a", "RAISE"), ("b", "RAISE")], complete=False))
    assert result["role"] == "UNKNOWN"
    assert result["intervening_raise"] is None


def test_null_is_not_false():
    assert direction(None, 0) == "UNKNOWN"
    assert direction(0, 0) == "NEITHER"
    assert direction(1, 1) == "BOTH"
    assert direction(0, 1) == "FPDB_ONLY"


def test_summary_independent_metrics_and_unique_tokens():
    rows = [
        row(actions=[("a", "RAISE"), ("b", "RAISE"), ("a", "FOLD")]),
        row(token="second", native_event=None, fpdb_event=0, native_opportunity=0, fpdb_opportunity=0, complete=False),
    ]
    counts, details = summarize(rows)
    assert counts["rows"] == 2
    assert counts["event:PT4_ONLY"] == 1
    assert counts["event:UNKNOWN"] == 1
    assert counts["opportunity:NEITHER"] == 1
    assert counts["opportunity:role:OPENER"] == 1
    assert len(details) == 2
    with pytest.raises(ValueError):
        summarize([rows[0], rows[0]])


@pytest.mark.parametrize(
    "change",
    [
        {"native_event": False},
        {"fpdb_opportunity": 2},
        {"complete": 1},
        {"actions": [{"actor": "a", "action": "UNKNOWN"}]},
        {"target": ""},
    ],
)
def test_invalid_input_rejected(change):
    with pytest.raises(ValueError):
        replay(row(**change))


def test_limp_before_open_is_not_a_cold_caller():
    result = replay(row("a", [("a", "CALL"), ("b", "RAISE"), ("c", "CALL"), ("d", "RAISE"), ("a", "FOLD")]))
    assert result["role"] == "PRIOR_VOLUNTARY"


def test_summary_separates_blinds():
    counts, _ = summarize([row(token="one", position="SB"), row(token="two", position="BB")])
    assert counts["position:SB:event:PT4_ONLY"] == 1
    assert counts["position:BB:event:PT4_ONLY"] == 1
