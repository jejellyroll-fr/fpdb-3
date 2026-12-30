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
