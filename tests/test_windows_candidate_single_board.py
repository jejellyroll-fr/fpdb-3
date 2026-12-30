"""Source controls for the Windows candidate single-board probe."""

from pathlib import Path

import pytest

from tools.windows_candidate_single_board import exercise

FIXTURE = Path(__file__).resolve().parents[1] / "regression-test-files/cash/Stars/Flop/PLO5-Hi-Lo-USD-0.10-0.25-issue137.txt"


@pytest.mark.qt
def test_candidate_single_board_probe(tmp_path):
    assert exercise(tmp_path / "profile", FIXTURE) == {"status": "passed", "cards": 5, "paint": "offscreen"}


def test_candidate_rejects_changed_fixture(tmp_path):
    changed = tmp_path / "changed.txt"
    changed.write_bytes(FIXTURE.read_bytes() + b"\n")
    with pytest.raises(AssertionError, match="checksum"):
        exercise(tmp_path / "profile", changed)
    assert not (tmp_path / "profile").exists()
