"""Independent linear controls for the per-hand research action index."""

from copy import deepcopy

import pytest

from fpdb_3_legacy.research_action_index import PrefixView, ResearchActionIndex


def rows():
    return [
        {"actionNo": 2, "street": 0, "player": "A", "actionType": "folds"},
        {"actionNo": 5, "street": 1, "player": "B", "actionType": "discards"},
        {"actionNo": 8, "street": 1, "player": "B", "actionType": "checks"},
        {"actionNo": 11, "street": 1, "player": "C", "actionType": "bets"},
        {"actionNo": 14, "street": 1, "player": "B", "actionType": "calls"},
        {"actionNo": 18, "street": 2, "player": "C", "actionType": "stands pat"},
        {"actionNo": 21, "street": 2, "player": "B", "actionType": "folds"},
    ]


@pytest.mark.parametrize("shuffled", [False, True])
def test_every_cutoff_matches_independent_linear_scan(shuffled):
    source = rows()
    index = ResearchActionIndex(42, list(reversed(source)) if shuffled else source)
    for offset, row in enumerate(source):
        earlier = source[:offset]
        street_earlier = [r for r in earlier if r["street"] == row["street"]]
        key = (42, row["player"], row["street"], len(street_earlier), row["actionNo"])
        hand_prefix = index.before_hand(key)
        street_prefix = index.before_street(key)
        assert isinstance(hand_prefix, PrefixView) and isinstance(street_prefix, PrefixView)
        assert [e.source for e in hand_prefix] == earlier
        assert [e.source for e in street_prefix] == street_earlier
        assert [e.source for e in hand_prefix[::-1]] == earlier[::-1]
        assert all(e.source is source[source.index(e.source)] for e in hand_prefix)
    assert index.events[1].is_draw and not index.events[2].is_draw


def test_identity_requires_hand_actor_street_local_and_global_number():
    index = ResearchActionIndex(42, rows())
    for key in ((43, "B", 1, 2, 14), (42, "C", 1, 2, 14), (42, "B", 2, 2, 14),
                (42, "B", 1, 1, 14), (42, "B", 1, 2, 15)):
        assert index.cutoff(key) is None
    assert index.cutoff((42, "B", True, 3, 14)) is None


def test_forced_actions_do_not_invalidate_later_betting_cutoffs():
    source = [
        {"actionNo": 1, "street": -1, "player": "A", "actionType": "posts small blind"},
        {"actionNo": 2, "street": -1, "player": "B", "actionType": "posts big blind"},
        {"actionNo": 3, "street": 0, "player": "A", "actionType": "calls"},
    ]
    index = ResearchActionIndex(42, source)
    assert index.cutoff((42, "B", -1, 1, 2)) is not None
    assert [event.source for event in index.before_hand((42, "A", 0, 0, 3))] == source[:2]
    source[0]["street"] = -2
    assert ResearchActionIndex(42, source).cutoff((42, "A", 0, 0, 3)) is None


@pytest.mark.parametrize("bad", [None, True, 0, 11])
def test_missing_or_duplicate_identity_never_exposes_later_prefix(bad):
    source = rows()
    source[2]["_sourceActionNo"] = bad
    index = ResearchActionIndex(42, source)
    assert index.cutoff((42, "A", 0, 0, 2)) is not None
    assert index.cutoff((42, "B", 1, 3, 14)) is None


def test_current_and_future_changes_leave_prior_facts_unchanged():
    source = rows()
    key = (42, "B", 1, 3, 14)
    prior = [e.source for e in ResearchActionIndex(42, source).before_street(key)]
    changed = deepcopy(source)
    changed[4]["actionType"] = "raises"
    changed[5]["actionType"] = "folds"
    assert [e.source for e in ResearchActionIndex(42, changed).before_street(key)] == prior
    changed[3]["amount"] = 200
    assert [e.source for e in ResearchActionIndex(42, changed).before_street(key)] != prior


def test_unordered_partial_identity_cannot_prove_any_cutoff():
    source = rows()
    source[2]["_sourceActionNo"] = None
    source[0], source[1] = source[1], source[0]
    index = ResearchActionIndex(42, source)
    assert index.cutoff((42, "B", 1, 0, 5)) is None


@pytest.mark.parametrize("field,value", [("street", None), ("street", True), ("street", "1"),
                                         ("player", None), ("player", 123), ("player", " ")])
def test_invalid_event_identity_never_proves_later_cutoffs(field, value):
    source = rows()
    source[2][field] = value
    index = ResearchActionIndex(42, source)
    assert index.cutoff((42, "A", 0, 0, 2)) is not None
    assert index.cutoff((42, "C", 1, 3, 11)) is None


@pytest.mark.parametrize("key", [None, [], (42,), (42, [], 1, 0, 5), (42, "", 1, 0, 5),
                                 (True, "B", 1, 0, 5), (42, "B", 1, -1, 5)])
def test_malformed_cutoff_is_unavailable(key):
    index = ResearchActionIndex(42, rows())
    assert index.cutoff(key) is None
    assert index.before_hand(key) is None
    assert index.before_street(key) is None


def test_sliced_prefix_does_not_scan_earlier_rows():
    class IndexedOnly(tuple):
        def __iter__(self):
            raise AssertionError("A tail slice must not scan the earlier rows")

    source = IndexedOnly(range(10000))
    view = PrefixView(source, range(len(source)))[9995:9999:2]
    assert list(view) == [9995, 9997]


def test_synthetic_benchmark_checks_all_decisions():
    from tools.benchmark_research_index_synthetic import measure

    result = measure(20, 2)
    assert result["cutoffs_verified"] == 20
    assert result["runs"] == 2
    assert result["peak_index_traced_bytes"] > 0


def test_verified_draw_prefix_checks_order_once_and_rejects_future_actions():
    from types import SimpleNamespace

    from fpdb_3_legacy.draw_response_advantage import (
        DrawActionIndex,
        DrawBettingAction,
        DrawResponseResult,
        _strict_action_prefix,
    )

    actions = tuple(DrawBettingAction(n, "A", "checks") for n in (1, 3, 5))
    index = DrawActionIndex(actions)
    prefix = index.prefix(2)
    assert _strict_action_prefix(SimpleNamespace(prior_actions=prefix, action_no=5)) is prefix
    assert isinstance(_strict_action_prefix(SimpleNamespace(prior_actions=prefix, action_no=3)), DrawResponseResult)
    bad = DrawActionIndex((actions[0], actions[2], actions[1])).prefix(3)
    assert bad is None
    duplicate = DrawActionIndex((actions[0], actions[0])).prefix(2)
    assert isinstance(_strict_action_prefix(SimpleNamespace(prior_actions=duplicate, action_no=6)), DrawResponseResult)
    assert isinstance(_strict_action_prefix(SimpleNamespace(prior_actions=None, action_no=6)), DrawResponseResult)


@pytest.mark.parametrize("game", ["stud", "draw", "nlhe", "plo4"])
def test_cutoffs_preserve_prior_street_exposure_and_local_numbers(game):
    source = [
        {"street": 0, "player": "A", "actionNo": 1, "streetActionNo": 1, "actionType": "folds", "game": game},
        {"street": 0, "player": "B", "actionNo": 2, "streetActionNo": 2, "actionType": "checks", "exposed": "As"},
        {"street": 1, "player": "B", "actionNo": 3, "streetActionNo": 1, "actionType": "checks"},
        {"street": 1, "player": "C", "actionNo": 4, "streetActionNo": 2, "actionType": "bets"},
        {"street": 1, "player": "B", "actionNo": 5, "streetActionNo": 3, "actionType": "calls"},
        {"street": 1, "player": "C", "actionNo": 6, "streetActionNo": 4, "actionType": "raises"},
    ]
    index = ResearchActionIndex(42, source[::2] + source[1::2])
    key = (42, "C", 1, 3, 6)
    assert [event.source for event in index.before_hand(key)] == source[:5]
    assert [event.source for event in index.before_street(key)] == source[2:5]
    assert index.before_hand(key)[0].source["actionType"] == "folds"
    assert index.before_hand(key)[1].source["exposed"] == "As"
