"""Checks for the sanitized Windows multi-table acceptance result."""

from tools import windows_candidate_endurance as candidate


def test_endurance_runs_real_load_and_verifies_backups():
    config = candidate.endurance.Config(tables=6, duration=1, speedup=300, prefill_hands=200,
                                        burst_every=0.25, backup_every=0.3)
    result = candidate.run_endurance(config)
    assert result["status"] == "passed"
    assert result["submitted_hands"] > 0 and result["backup_count"] > 0
    assert result["checks"]["integrity_check"] == "ok"
    assert result["checks"]["cache_consistent"]


def test_endurance_requires_a_successful_backup():
    config = candidate.endurance.Config(tables=3, duration=0.1, prefill_hands=20, burst_every=0.03)
    assert candidate.run_endurance(config)["status"] == "failed"
