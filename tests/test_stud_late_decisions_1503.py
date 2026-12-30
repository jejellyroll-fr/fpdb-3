"""Synthetic fifth/seventh Stud High decisions and evidence boundaries."""

import tomllib
from dataclasses import replace
from decimal import Decimal

import pytest

from fpdb_3_legacy.fixed_limit_eligibility import fixed_limit_timeline
from fpdb_3_legacy.phh_import import PHHDocument, build_hand
from fpdb_3_legacy.player_situations import decision_contexts
from fpdb_3_legacy.stud_late_decisions import stud_late_observations, summarize_stud_late
from tests.test_stud_high_wave1 import FOURTH, THIRD, _hand, _showdown_phh


def _project(actions, stacks=(100, 100)):
    return _project_hand(_hand(actions, stacks=stacks))


def _project_hand(hand):
    hand.totalPot()
    hand.stats.getStats(hand)
    legal = fixed_limit_timeline(
        hand.actions, hand.actionStreets, {p[1]: Decimal(p[2]) for p in hand.players},
        {0: Decimal(5), 1: Decimal(5), 2: Decimal(10), 3: Decimal(10), 4: Decimal(10)}, 4,
    )
    contexts = decision_contexts(hand, legal_decisions=legal)
    rows = stud_late_observations(contexts, hand.stats.getHandsActions(), big_bet_cents=1000)
    return contexts, hand.stats.getHandsActions(), rows


FIFTH = THIRD + FOURTH + ["p1 cbr 5", "p2 cc", "d dh p1 3c", "d dh p2 4h", "p1 cc", "p2 cbr 10"]


@pytest.mark.parametrize(("response", "choice"), [("p1 f", "folds"), ("p1 cc", "calls"), ("p1 cbr 20", "raises")])
def test_fifth_first_response_after_change_of_lead(response, choice):
    tail = []
    if choice == "calls":
        tail = ["d dh p1 5d", "d dh p2 6h", "p1 cbr 10", "p2 f"]
    elif choice == "raises":
        tail = ["p2 cbr 30", "p1 cc", "d dh p1 5d", "d dh p2 6h", "p1 cbr 10", "p2 f"]
    _, _, rows = _project(FIFTH + [response, *tail])
    fifth = [r for r in rows if r.metric == "stud_commit_5th"]
    assert len(fifth) == 1
    assert (fifth[0].key[1], fifth[0].board, fifth[0].bettor_board, fifth[0].eligible, fifth[0].action) == (
        "p1", "paired", "unpaired", True, choice,
    )


SEVENTH = THIRD + FOURTH + [
    "p1 cc", "p2 cc", "d dh p1 3c", "d dh p2 4h", "p1 cc", "p2 cc",
    "d dh p1 5d", "d dh p2 6h", "p1 cc", "p2 cc", "d dh p1 7c", "d dh p2 8d",
]


def test_seventh_open_response_and_legal_third_bet():
    contexts, actions, rows = _project(SEVENTH + ["p1 cbr 10", "p2 cbr 20", "p1 cbr 30", "p2 f"])
    assert [(r.key[1], r.action) for r in rows if r.metric == "stud_7th_unopened"] == [("p1", "bets")]
    assert [(r.key[1], r.action) for r in rows if r.metric == "stud_7th_response"] == [
        ("p2", "raises"), ("p1", "raises"), ("p2", "folds"),
    ]
    three = [r for r in rows if r.metric == "stud_7th_3bet"]
    assert len(three) == 1 and three[0].eligible is True and three[0].action == "raises"
    third = next(c for c in contexts if c.decision_key == three[0].key)
    for right in (False, None):
        altered = stud_late_observations([replace(third, can_raise=right)], actions, big_bet_cents=1000)
        assert next(r for r in altered if r.metric == "stud_7th_3bet").eligible is right
    counts = summarize_stud_late(rows)
    assert sum(c.opportunities for k, c in counts.items() if k[0] == "stud_7th_response") == 3


def test_seventh_checks_and_missing_or_other_variant_evidence():
    contexts, actions, rows = _project(SEVENTH + ["p1 cc", "p2 cbr 10", "p1 f"])
    assert [(r.key[1], r.action) for r in rows if r.metric == "stud_7th_unopened"] == [
        ("p1", "checks"), ("p2", "bets"),
    ]
    last = next(c for c in contexts if c.street == 4 and c.player_id == "p1" and c.to_call)
    changed = replace(last, exposed_upcards=None, can_call=None, can_fold=None)
    projected = stud_late_observations([changed], actions, big_bet_cents=1000)
    assert projected[0].board == "unknown" and projected[0].eligible is None
    assert not stud_late_observations([replace(last, variant="studhilo"), replace(last, variant="razz")],
                                      actions, big_bet_cents=1000)
    with pytest.raises(ValueError, match="duplicate"):
        stud_late_observations([last, last], actions, big_bet_cents=1000)
    with pytest.raises(ValueError, match="duplicate"):
        summarize_stud_late([rows[0], rows[0]])


@pytest.mark.parametrize("shared", [False, True])
@pytest.mark.parametrize("early_all_in", [False, True])
def test_shared_seventh_and_early_all_in(shared, early_all_in):
    data = tomllib.loads(_showdown_phh(shared=shared, early_all_in=early_all_in))
    hand = build_hand(PHHDocument("synthetic.phh", "stud-high", 1, data))
    _, _, rows = _project_hand(hand)
    seventh = [r for r in rows if r.metric.startswith("stud_7th")]
    assert bool(seventh) is not early_all_in
    if seventh:
        assert all(r.board in {"paired", "unpaired"} for r in seventh)


def test_missing_seventh_and_five_card_variant_do_not_create_decisions():
    contexts, actions, _ = _project(FIFTH + ["p1 f"])
    assert all(not r.metric.startswith("stud_7th") for r in
               stud_late_observations(contexts, actions, big_bet_cents=1000))
    contexts, actions, _ = _project(SEVENTH + ["p1 cbr 10", "p2 f"])
    assert not stud_late_observations([replace(c, variant="5_studhi") for c in contexts], actions, big_bet_cents=1000)


def test_legacy_ffreq2_matches_simple_heads_up_responses():
    for response, tail in [("p1 f", []), ("p1 cc", ["d dh p1 5d", "d dh p2 6h", "p1 cbr 10", "p2 f"])]:
        hand = _hand(FIFTH + [response, *tail])
        _, _, rows = _project_hand(hand)
        fifth = next(r for r in rows if r.metric == "stud_commit_5th")
        legacy = hand.stats.getHandsPlayers()["p1"]
        assert fifth.eligible is True
        if response == "p1 f":
            assert legacy["otherRaisedStreet2"] and legacy["foldToOtherRaisedStreet2"]
            assert fifth.action == "folds"
        else:
            assert legacy["otherRaisedStreet2"] and not legacy["foldToOtherRaisedStreet2"]
            assert fifth.action == "calls"


def test_third_bet_uses_wager_order_independently_of_cap_units():
    contexts, actions, rows = _project(SEVENTH + ["p1 cbr 10", "p2 cbr 20", "p1 cbr 30", "p2 f"])
    third = next(r for r in rows if r.metric == "stud_7th_3bet")
    context = next(c for c in contexts if c.decision_key == third.key)
    projected = stud_late_observations([replace(context, full_bets_used=1)], actions, big_bet_cents=1000)
    assert any(r.metric == "stud_7th_3bet" and r.eligible is True for r in projected)
    without_opening = {n: row for n, row in actions.items()
                       if not (row.get("street") == 4 and row.get("actionType") == "bets")}
    projected = stud_late_observations([context], without_opening, big_bet_cents=1000)
    assert not any(r.metric == "stud_7th_3bet" for r in projected)
