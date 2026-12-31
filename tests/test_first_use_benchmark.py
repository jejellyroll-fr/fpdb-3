"""Independent boundary and evidence checks for first-use scoring."""

import pytest

from tools.first_use_benchmark import report, score_attempt


def attempt(**changes):
    row = {
        "version": 1,
        "attempt_id": "trial-1",
        "os": "Windows",
        "build": "synthetic",
        "route": "hud",
        "status": "complete",
        "launch_start_seconds": 100,
        "seconds": {"install": 100, "launch": 114, "import": 179, "hud": 310},
        "external_wait_seconds": 11,
        "identity": {"hero": True, "hands": True, "table": True},
        "layouts": {"eligible": 20, "resolved": 19},
    }
    return {**row, **changes}


def test_targets_use_strict_boundaries_and_launch_duration():
    row = attempt(
        seconds={"install": 120, "launch": 135, "import": 180, "hud": 311},
        launch_start_seconds=120,
        external_wait_seconds=11,
    )
    scored = score_attempt(row)
    assert [scored[s]["state"] for s in ("install", "launch", "import", "hud")] == ["missed"] * 4
    assert scored["launch"]["seconds"] == 15
    assert scored["layouts"]["state"] == "met"
    assert score_attempt(attempt())["hud"]["state"] == "met"


def test_missing_interrupted_and_wrong_identity_do_not_pass():
    row = attempt(status="interrupted", seconds={"install": 100}, external_wait_seconds=0)
    assert score_attempt(row)["hud"]["state"] == "unverified"
    assert score_attempt(attempt(identity={"hero": False, "hands": True, "table": True}))["hud"]["state"] == "failed"
    assert score_attempt(attempt(identity={"hero": True, "hands": True, "table": False}))["hud"]["state"] == "failed"
    assert score_attempt(attempt(layouts={"eligible": 0, "resolved": 0}))["layouts"]["state"] == "unverified"
    assert score_attempt(attempt(launch_start_seconds=None))["launch"]["state"] == "unverified"


def test_replay_checks_its_own_identity():
    row = attempt(
        route="replay",
        seconds={"import": 100, "replay": 200},
        external_wait_seconds=0,
        identity={"hero": True, "hands": True, "replay": False},
    )
    assert score_attempt(row)["replay"]["state"] == "failed"


def test_duplicate_and_invalid_evidence_rejected():
    with pytest.raises(ValueError, match="Duplicate"):
        report([attempt(), attempt()])
    with pytest.raises(ValueError, match="decreasing"):
        score_attempt(attempt(seconds={"install": 100, "launch": 90}))
    with pytest.raises(ValueError, match="layout"):
        score_attempt(attempt(layouts={"eligible": 0, "resolved": 1}))
    with pytest.raises(ValueError, match="layout"):
        score_attempt(attempt(layouts={"eligible": True, "resolved": 0}))
    with pytest.raises(ValueError, match="version"):
        score_attempt(attempt(version=True))
    with pytest.raises(ValueError, match="wait"):
        score_attempt(attempt(external_wait_seconds=400))


def test_grouping_keeps_builds_and_routes_separate():
    rows = [attempt(), attempt(attempt_id="trial-2", build="candidate")]
    groups = report(rows)
    assert len({g["build"] for g in groups}) == 2
    hud = next(g for g in groups if g["build"] == "candidate" and g["milestone"] == "hud")
    assert hud["states"]["met"] == 1
    assert hud["median_seconds"] == 310
