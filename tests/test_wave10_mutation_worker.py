"""Contract tests for the spawned mutation worker and caller-supplied revision."""

import pytest

from tools.wave10_draw_mutations import MUTATIONS, ROOT, execute_mutant, validate_revision


@pytest.mark.parametrize("value", [None, "", "HEAD", "abc", "A" * 40, "g" * 40, "0" * 41])
def test_revision_rejects_invalid_values(value):
    with pytest.raises(ValueError, match="full lowercase 40-character"):
        validate_revision(value)


def test_revision_accepts_full_sha():
    assert validate_revision("a" * 40) == "a" * 40


def test_worker_baseline_mutant_and_collection_error(tmp_path):
    _, module, old, new, test = next(row for row in MUTATIONS if row[0] == "04")
    overlay = tmp_path / "fpdb_3_legacy"
    overlay.mkdir()
    source = (ROOT / "fpdb_3_legacy" / (module + ".py")).read_text()
    assert source.count(old) == 1
    target = overlay / (module + ".py")
    target.write_text(source)
    baseline = execute_mutant(overlay, module, test)
    assert baseline["status"] == "SURVIVED"
    assert baseline["passed_tests"] > 0 and baseline["skipped_tests"] == 0
    target.write_text(source.replace(old, new, 1))
    mutant = execute_mutant(overlay, module, test)
    assert mutant["status"] == "KILLED"
    assert mutant["failing_tests"]
    broken = execute_mutant(overlay, module, "tests/test_file_that_does_not_exist.py")
    assert broken["status"] == "BLOCKED"


def test_worker_timeout_is_blocked_and_reaped(tmp_path):
    import multiprocessing

    before = {child.pid for child in multiprocessing.active_children()}
    overlay = tmp_path / "fpdb_3_legacy"
    overlay.mkdir()
    result = execute_mutant(overlay, "draw_advantage", "tests/test_draw_advantage.py", timeout=0.001)
    assert result["status"] == "BLOCKED"
    assert result["reason"] == "timeout"
    assert {child.pid for child in multiprocessing.active_children()} <= before


def test_worker_evidence_is_atomic_and_bounded(tmp_path):
    import json

    from tools.wave10_mutation_worker import _write_evidence

    destination = tmp_path / "evidence.json"
    _write_evidence(destination, {"value": "x" * 1_000_001})
    assert json.loads(destination.read_text()) == {"error": "EvidenceTooLarge"}
    assert not destination.with_suffix(".tmp").exists()
