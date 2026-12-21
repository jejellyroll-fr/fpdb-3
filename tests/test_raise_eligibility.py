"""Decision-level legality for raises over short all-ins and dead action."""

from fpdb_3_legacy.raise_eligibility import classify_raise_eligibility


def test_shove_with_no_responsive_opponent_cannot_be_raised():
    prior = [
        ("Co", "folds", 0, None, False),
        ("Btn", "raises", 90, 100, True),
        ("Small", "folds", 0, None, False),
    ]
    result = classify_raise_eligibility(prior, "Big", ["Co", "Btn", "Small", "Big"])
    assert (result.can_raise, result.reason) == (False, "no_responsive_opponent")


def test_short_all_in_does_not_reopen_action_for_prior_actor():
    prior = [
        ("Btn", "raises", 20, 30, False),
        ("Small", "calls", 25, None, False),
        ("Big", "raises", 10, 40, True),
    ]
    result = classify_raise_eligibility(prior, "Btn", ["Btn", "Small", "Big"])
    assert (result.can_raise, result.reason) == (False, "action_not_reopened")


def test_unacted_deep_player_can_raise_over_all_in():
    prior = [
        ("Co", "folds", 0, None, False),
        ("Btn", "raises", 90, 100, True),
        ("Small", "folds", 0, None, False),
    ]
    result = classify_raise_eligibility(prior, "Big", ["Co", "Btn", "Small", "Big", "Deep"])
    assert result.can_raise is True
    assert result.reason == "raise_open"
