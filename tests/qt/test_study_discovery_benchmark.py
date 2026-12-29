"""The scripted discovery benchmark checks each route without SQL."""

import pytest

from tools.benchmark_study_discovery import Journey, run_discovery

pytestmark = pytest.mark.qt


@pytest.mark.usefixtures("qapp")
def test_compact_discovery_routes_share_definitions():
    result = run_discovery(repetitions=1, width=705)
    assert result["metadata"]["catalogue_size"] == 43
    assert result["metadata"]["width"] == 705
    assert len(result["results"]) == 7
    for series in result["results"].values():
        assert series["wrong_turns"]["max"] == 0
        assert series["stale_updates"]["max"] == 0
        assert series["sqlite_connections"]["max"] == 0
        assert series["preview_ms"]["n"] == 1


def test_journey_rejects_a_failed_route():
    journey = Journey()
    with pytest.raises(ValueError, match="expected state"):
        journey.step(lambda: None, lambda: False)
    assert journey.steps == journey.wrong_turns == 1
