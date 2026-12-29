"""Additional strict metadata contract checks."""
import pytest
from test_se14_comparability import series

from tools import benchmark_study_explorer as bench


# The worker metadata is checked even when both versions agree on a wrong value.
def test_uniformly_wrong_study_is_rejected():
    rows = series()
    for row in rows:
        row["result"]["study"] = "another_study"
    report = bench.summarize_series(rows, ["A", "B"], 2)
    assert not report["comparable"]
    assert all("study:" in error["reason"] for error in report["errors"])


def test_requested_and_rendered_panel_must_agree():
    rows = series()
    rows[0]["result"]["panel"] = "sizing"
    report = bench.summarize_series(rows, ["A", "B"], 2)
    assert not report["summary"][rows[0]["scenario"]]["comparable"]
    assert "panel:" in report["errors"][0]["reason"]


@pytest.mark.parametrize("field", ["scenario", "study", "panel", "panel_count", "viewport_measured",
                                    "search_term", "sql_selects", "dashboard_workers", "key_events",
                                    "wheel_events", "mouse_presses", "search_sql_selects", "stale_results"])
def test_missing_metadata_is_localized(field):
    rows = series()
    del rows[0]["result"][field]
    report = bench.summarize_series(rows, ["A", "B"], 2)
    assert not report["comparable"]
    error = report["errors"][0]
    assert (error["line"], error["version"], error["scenario"], error["repetition"]) == (
        1, rows[0]["version"], rows[0]["scenario"], 0)
    assert field in error["reason"]


@pytest.mark.parametrize("field", ["sql_selects", "dashboard_workers", "key_events", "wheel_events",
                                    "mouse_presses", "search_sql_selects", "stale_results", "panel_count"])
@pytest.mark.parametrize("value", [True, False, -1, 0.5, 1.0, "1", None])
def test_counters_require_natural_integers(field, value):
    rows = series()
    rows[0]["result"][field] = value
    report = bench.summarize_series(rows, ["A", "B"], 2)
    assert not report["comparable"]
    assert field in report["errors"][0]["reason"]


@pytest.mark.parametrize("value", [None, [], [1], [1, 2, 3], [0, 1], [-1, 1], [True, 1], [1.0, 1], "1440x1000"])
def test_viewport_requires_positive_integer_pair(value):
    rows = series()
    rows[0]["result"]["viewport_measured"] = value
    report = bench.summarize_series(rows, ["A", "B"], 2)
    assert not report["comparable"]
    assert "viewport_measured" in report["errors"][0]["reason"]


@pytest.mark.parametrize("size", [[800, 600], [1440, 900], [1920, 1080]])
def test_consistent_realistic_sizes_are_allowed(size):
    rows = series()
    for row in rows:
        row["result"]["viewport_measured"] = size
    assert bench.summarize_series(rows, ["A", "B"], 2)["comparable"]


@pytest.mark.parametrize("value", [True, -0.1, float("inf"), float("nan"), None, "1"])
def test_times_must_be_finite_nonnegative_numbers(value):
    rows = series()
    rows[0]["result"]["panel_ms"] = value
    report = bench.summarize_series(rows, ["A", "B"], 2)
    assert not report["comparable"]
    assert "panel_ms" in report["errors"][0]["reason"]


def test_decimal_times_are_allowed():
    rows = series()
    rows[0]["result"]["panel_ms"] = 0.125
    assert bench.summarize_series(rows, ["A", "B"], 2)["comparable"]
