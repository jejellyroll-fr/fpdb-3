"""Checks for benchmark summaries and population validation."""

import pytest

from tools.benchmark_study_explorer import summarize, valid_observation


def observation():
    return {
        "identities": {"hero": {"count": 2}, "field": {"count": 3}},
        "samples": {"hero": {"opportunities": 2, "actions": 0}, "field": {"opportunities": 3, "actions": 2}},
        "search_sql_selects": 0,
        "stale_results": 0,
    }


def test_summary_uses_nearest_rank_only_for_twenty_or_more_observations():
    assert summarize([1, 2, 3]) == {"n": 3, "median": 2, "max": 3, "p95_nearest_rank": None}
    assert summarize(list(range(1, 21)))["p95_nearest_rank"] == 19


@pytest.mark.parametrize("defect", ["population", "actions", "search", "stale"])
def test_invalid_observations_are_not_comparable(defect):
    result = observation()
    assert valid_observation(result)
    if defect == "population":
        result["samples"]["hero"]["opportunities"] = 1
    elif defect == "actions":
        result["samples"]["hero"]["actions"] = 3
    elif defect == "search":
        result["search_sql_selects"] = 1
    else:
        result["stale_results"] = 1
    assert not valid_observation(result)
