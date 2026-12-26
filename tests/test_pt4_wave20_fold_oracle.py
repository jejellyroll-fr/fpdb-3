"""Independent, synthetic decision expectations for the Fold contract probes."""

import pytest

from tools.pt4_betting_oracle import POT_LIMIT_PROFILE, PROFILE, Action, reconstruct
from tools.pt4_wave20_fold_oracle import audit_fold_to_3bet

A = Action
# facing opportunity/event, after-open opportunity/event, after-call
# opportunity/event, cold-fold event. These are literal contract expectations.
OPEN_FOLD = (True, True, True, True, False, False, False)
OPEN_CONTINUE = (True, False, True, False, False, False, False)
CALLER_FOLD = (True, True, False, False, True, True, True)
CALLER_CONTINUE = (True, False, False, False, True, False, False)
OTHER_FOLD = (True, True, False, False, False, False, False)


def flags(decision):
    return (
        decision.facing_opportunity,
        decision.facing_event,
        decision.after_open_opportunity,
        decision.after_open_event,
        decision.after_call_opportunity,
        decision.after_call_event,
        decision.cold_fold_event,
    )


@pytest.mark.parametrize(
    "actions,stacks,profile,player,expected",
    [
        pytest.param(
            [A("A", "raise", 6), A("B", "raise", 14), A("A", "fold")],
            {},
            PROFILE,
            "A",
            ("OPENER", "fold", False, True, OPEN_FOLD),
            id="01-open-fold",
        ),
        pytest.param(
            [A("A", "raise", 6), A("B", "raise", 14), A("A", "call")],
            {},
            PROFILE,
            "A",
            ("OPENER", "call", False, True, OPEN_CONTINUE),
            id="02-open-call",
        ),
        pytest.param(
            [A("A", "raise", 6), A("B", "raise", 14), A("A", "raise", 30)],
            {},
            PROFILE,
            "A",
            ("OPENER", "raise", False, True, OPEN_CONTINUE),
            id="03-open-fourbet",
        ),
        pytest.param(
            [A("A", "raise", 6), A("B", "call"), A("C", "raise", 22), A("A", "fold"), A("B", "fold")],
            {},
            PROFILE,
            "B",
            ("CALLER", "fold", True, True, CALLER_FOLD),
            id="04-cold-call-fold-squeeze",
        ),
        pytest.param(
            [A("A", "raise", 6), A("B", "call"), A("C", "raise", 22), A("A", "fold"), A("B", "call")],
            {},
            PROFILE,
            "B",
            ("CALLER", "call", True, True, CALLER_CONTINUE),
            id="05-cold-call-call",
        ),
        pytest.param(
            [A("A", "raise", 6), A("B", "call"), A("C", "raise", 22), A("A", "fold"), A("B", "raise", 38)],
            {},
            PROFILE,
            "B",
            ("CALLER", "raise", True, True, CALLER_CONTINUE),
            id="06-cold-call-backraise",
        ),
        pytest.param(
            [A("A", "raise", 6), A("B", "raise", 14), A("C", "fold")],
            {},
            PROFILE,
            "C",
            ("UNINVESTED", "fold", False, True, OTHER_FOLD),
            id="07-uninvested",
        ),
        pytest.param(
            [A("SB", "blind", 1), A("BB", "blind", 2), A("A", "raise", 6), A("B", "raise", 14), A("SB", "fold")],
            {},
            PROFILE,
            "SB",
            ("UNINVESTED", "fold", False, True, OTHER_FOLD),
            id="08-small-blind",
        ),
        pytest.param(
            [A("SB", "blind", 1), A("BB", "blind", 2), A("A", "raise", 6), A("B", "raise", 14), A("BB", "fold")],
            {},
            PROFILE,
            "BB",
            ("UNINVESTED", "fold", False, True, OTHER_FOLD),
            id="09-big-blind",
        ),
        pytest.param(
            [A("A", "blind", 1), A("B", "blind", 2), A("A", "raise", 6), A("B", "raise", 14), A("A", "fold")],
            {"B": 14},
            PROFILE,
            "A",
            ("OPENER", "fold", False, False, OPEN_FOLD),
            id="10-heads-up-all-in",
        ),
        pytest.param(
            [A("A", "raise", 6), A("B", "raise", 14), A("A", "call"), A("C", "call")],
            {"B": 14},
            PROFILE,
            "A",
            ("OPENER", "call", False, True, OPEN_CONTINUE),
            id="11-multiway-all-in",
        ),
        pytest.param(
            [A("A", "raise", 6), A("B", "raise", 9), A("A", "fold")],
            {"B": 9},
            PROFILE,
            "A",
            ("OPENER", "fold", False, False, OPEN_FOLD),
            id="12-short-no-reopen",
        ),
        pytest.param(
            [A("A", "raise", 6), A("B", "raise", 9), A("C", "raise", 10), A("D", "call"), A("A", "fold")],
            {"B": 9, "C": 10},
            PROFILE,
            "A",
            None,
            id="13-cumulative-now-fourbet-level",
        ),
        pytest.param(
            [A("A", "raise", 6), A("B", "call"), A("C", "raise", 14), A("D", "raise", 30), A("A", "fold")],
            {},
            PROFILE,
            "A",
            None,
            id="14-fourbet-before-return",
        ),
        pytest.param(
            [A("A", "raise", 6), A("B", "raise", 14), A("A", "raise", 30), A("B", "fold")],
            {},
            PROFILE,
            "B",
            None,
            id="15-fold-after-fourbet",
        ),
        pytest.param(
            [
                A("A", "raise", 6),
                A("B", "call"),
                A("C", "call"),
                A("D", "raise", 22),
                A("B", "fold"),
                A("C", "fold"),
                A("A", "fold"),
            ],
            {},
            PROFILE,
            "C",
            ("CALLER", "fold", True, True, CALLER_FOLD),
            id="16-multiple-callers",
        ),
        pytest.param(
            [A("B", "blind", 1), A("G", "blind", 2), A("A", "raise", 7), A("B", "raise", 23), A("A", "fold")],
            {},
            POT_LIMIT_PROFILE,
            "A",
            ("OPENER", "fold", False, True, OPEN_FOLD),
            id="17-pot-limit",
        ),
        pytest.param(
            [A("A", "raise", 6), A("C", "call"), A("B", "raise", 14), A("A", "fold")],
            {"C": 6},
            PROFILE,
            "C",
            None,
            id="18-already-all-in",
        ),
        pytest.param(
            [
                A("B", "blind", 1),
                A("G", "blind", 2),
                A("A", "raise", 7),
                A("B", "raise", 23),
                A("G", "fold"),
                A("A", "fold"),
                A("B", "return", 16),
            ],
            {},
            POT_LIMIT_PROFILE,
            "A",
            ("OPENER", "fold", False, True, OPEN_FOLD),
            id="19-uncalled-return",
        ),
    ],
)
def test_synthetic_decision_contract(actions, stacks, profile, player, expected):
    funds = {a.player: stacks.get(a.player, 100) for a in actions}
    result = audit_fold_to_3bet(funds, actions, big_blind=2, complete=True, profile=profile)
    assert result.status == "RECONSTRUCTED"
    decisions = [d for d in result.decisions if d.player == player]
    if expected is None:
        assert decisions == []
    else:
        assert len(decisions) == 1
        role, action, squeeze, can_raise, expected_flags = expected
        d = decisions[0]
        assert (d.role, d.action, d.squeeze, d.rights.can_raise, flags(d)) == (
            role,
            action,
            squeeze,
            can_raise,
            expected_flags,
        )


def test_incomplete_or_invalid_source_is_unknown():
    actions = [A("A", "raise", 6), A("B", "raise", 14), A("A", "fold")]
    for source, complete in [(actions, False), ([A("A", "raise", 3)], True)]:
        audit = audit_fold_to_3bet({"A": 100, "B": 100}, source, big_blind=2, complete=complete)
        assert audit.status == "UNKNOWN"
        assert audit.decisions == ()
        assert audit.reason


def test_independent_betting_rights_short_cumulative_and_pot_cap():
    short = reconstruct({"A": 100, "B": 9}, [A("A", "raise", 6), A("B", "raise", 9), A("A", "fold")], big_blind=2)[-1]
    assert (short.call_price, short.reopened, short.can_raise) == (3, False, False)
    cumulative = reconstruct(
        {"A": 100, "B": 9, "C": 10, "D": 100},
        [A("A", "raise", 6), A("B", "raise", 9), A("C", "raise", 10), A("D", "call"), A("A", "fold")],
        big_blind=2,
    )[-1]
    assert (cumulative.call_price, cumulative.reopened, cumulative.can_full_raise) == (4, True, True)
    pot = reconstruct(
        {"A": 100, "B": 100, "G": 100},
        [A("B", "blind", 1), A("G", "blind", 2), A("A", "raise", 7), A("B", "raise", 23)],
        big_blind=2,
        profile=POT_LIMIT_PROFILE,
    )[-1]
    assert (pot.call_price, pot.pot_after_call, pot.max_raise_to) == (6, 16, 23)


def test_prior_limp_is_not_a_cold_call():
    actions = [A("A", "call"), A("B", "raise", 6), A("A", "call"), A("C", "raise", 14), A("A", "fold")]
    d = audit_fold_to_3bet({"A": 100, "B": 100, "C": 100}, actions, big_blind=2, complete=True).decisions[0]
    assert (d.role, d.squeeze, flags(d)) == ("PRIOR_VOLUNTARY", False, OTHER_FOLD)
