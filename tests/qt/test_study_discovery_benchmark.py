"""The scripted discovery benchmark checks each route without SQL."""

import pytest

from tools.benchmark_study_discovery import run_discovery

pytestmark = pytest.mark.qt


def test_compact_discovery_routes_share_definitions(qapp):
    result = run_discovery(repetitions=1, width=705)
    assert result["metadata"]["catalogue_size"] == 43
    assert result["metadata"]["width"] == 705
    assert len(result["results"]) == 7
    for series in result["results"].values():
        assert series["wrong_turns"]["max"] == 0
        assert series["preview_ms"]["n"] == 1
