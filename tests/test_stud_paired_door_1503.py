"""Synthetic fourth-street Stud High decisions and independent size rights."""

from dataclasses import replace
from decimal import Decimal

import pytest

from fpdb_3_legacy.fixed_limit_eligibility import fixed_limit_timeline
from fpdb_3_legacy.player_situations import decision_contexts
from fpdb_3_legacy.stud_paired_door import paired_door_observations, summarize_paired_door
from tests.test_stud_high_wave1 import FOURTH, THIRD, _hand


def observations(hand, permission):
    hand.totalPot()
    hand.stats.getStats(hand)
    legal = fixed_limit_timeline(
        hand.actions, hand.actionStreets, {p[1]: Decimal(p[2]) for p in hand.players},
        {0: Decimal(5), 1: Decimal(5), 2: Decimal(10), 3: Decimal(10), 4: Decimal(10)}, 4,
    )
    contexts = decision_contexts(hand, legal_decisions=legal)
    rights = {c.decision_key: permission for c in contexts}
    return contexts, hand.stats.getHandsActions(), rights


def project(contexts, actions, rights):
    return paired_door_observations(contexts, actions, small_bet_cents=500, big_bet_cents=1000,
                                    double_allowed=rights)


@pytest.mark.parametrize(("action", "choice"), [("p1 cc", "check"), ("p1 cbr 5", "small"), ("p1 cbr 10", "big")])
def test_same_population_check_small_big(action, choice):
    tail = ["p2 cbr 5", "p1 f"] if choice == "check" else ["p2 f"]
    contexts, actions, rights = observations(_hand(THIRD + FOURTH + [action, *tail]), True)
    rows = project(contexts, actions, rights)
    opening = next(r for r in rows if r.metric == "stud_pair_door_bet")
    sizing = next(r for r in rows if r.metric == "stud_double_bet_4th")
    assert opening.eligible is True and opening.event == (choice != "check")
    assert sizing.eligible is True and sizing.choice == choice and sizing.event == (choice == "big")


@pytest.mark.parametrize(("permission", "eligible"), [(True, True), (False, False), (None, None)])
def test_unknown_or_disallowed_size_does_not_remove_opening(permission, eligible):
    contexts, actions, rights = observations(_hand(THIRD + FOURTH + ["p1 cbr 5", "p2 f"]), permission)
    rows = project(contexts, actions, rights)
    assert [(r.metric, r.eligible, r.event) for r in rows[:2]] == [
        ("stud_pair_door_bet", True, True), ("stud_double_bet_4th", eligible, False if eligible else None),
    ]
    assert rows[-1].metric == "stud_fold_vs_pair" and rows[-1].event is True


def test_other_seat_pair_later_pair_and_short_stack():
    unpaired = THIRD + ["d dh p1 Qd", "d dh p2 9d", "p1 cc", "p2 cbr 5", "p1 f"]
    contexts, actions, rights = observations(_hand(unpaired), True)
    rows = project(contexts, actions, rights)
    assert [(r.key[1], r.metric) for r in rows] == [
        ("p2", "stud_pair_door_bet"), ("p2", "stud_double_bet_4th"), ("p1", "stud_fold_vs_pair"),
    ]
    short = _hand(THIRD + FOURTH + ["p1 cbr 3", "p2 f"], stacks=(9, 100))
    contexts, actions, rights = observations(short, True)
    rows = project(contexts, actions, rights)
    assert rows[0].eligible is True and rows[0].event is True
    assert rows[1].eligible is False
    changed = [replace(c, variant="razz") for c in contexts]
    assert not project(changed, actions, rights)


def test_missing_door_and_mismatched_action_stay_unknown_or_excluded():
    contexts, actions, rights = observations(_hand(THIRD + FOURTH + ["p1 cbr 5", "p2 f"]), True)
    fourth = next(c for c in contexts if c.street == 1 and c.player_id == "p1")
    missing = replace(fourth, exposed_upcards=None)
    rows = project([missing], actions, rights)
    assert rows[0].eligible is None and rows[0].event is None
    wrong = dict(actions)
    wrong[fourth.action_no] = dict(actions[fourth.action_no], player="other")
    assert not project([fourth], wrong, rights)
    with pytest.raises(ValueError, match="duplicate"):
        project([fourth, fourth], actions, rights)


def test_summary_keeps_size_choices_and_unknown_rights_separate():
    rows = []
    for hand_id, action, permission in [(1, "p1 cc", True), (2, "p1 cbr 5", True),
                                         (3, "p1 cbr 10", True), (4, "p1 cbr 5", None)]:
        tail = ["p2 cbr 5", "p1 f"] if action == "p1 cc" else ["p2 f"]
        contexts, actions, rights = observations(_hand(THIRD + FOURTH + [action, *tail]), permission)
        contexts = [replace(c, hand_id=hand_id) for c in contexts]
        rights = {c.decision_key: permission for c in contexts}
        rows.extend(project(contexts, actions, rights))
    rates = summarize_paired_door(rows)
    assert (rates["stud_pair_door_bet"].events, rates["stud_pair_door_bet"].opportunities) == (3, 4)
    size = rates["stud_double_bet_4th"]
    assert (size.events, size.opportunities, size.unknown) == (1, 3, 1)
    assert size.choices == {"check": 1, "small": 1, "big": 1}
    with pytest.raises(ValueError, match="duplicate"):
        summarize_paired_door([rows[0], rows[0]])
