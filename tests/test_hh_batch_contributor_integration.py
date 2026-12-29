"""Exercise the existing batch service with synthetic mixed-game transcripts."""

from datetime import timedelta

from fpdb_3_legacy.hh_batch.contracts import BatchOptions
from fpdb_3_legacy.hh_batch.engine import build_preview
from tests.helpers.hh_synthetic import (
    HOLDEM_HAND,
    OMAHA_HILO_HAND,
    PLAYERS,
    STUD_HI_HAND,
    archived,
)


def test_mixed_games_and_dst_shift_validate_together(tmp_path):
    razz = STUD_HI_HAND.replace("880000000001", "880000000004").replace("7 Card Stud Limit", "Razz Limit")
    stud_low = STUD_HI_HAND.replace("880000000001", "880000000005").replace("7 Card Stud Limit", "7 Card Stud Hi/Lo Limit")
    source = tmp_path / "private-source.txt"
    source.write_text(archived("\n\n\n".join((razz, STUD_HI_HAND, HOLDEM_HAND, OMAHA_HILO_HAND, stud_low))), encoding="utf-8")
    result = build_preview([source], BatchOptions(time_shift=timedelta(days=-120)), tmp_path / "stage")
    assert result.report.ready, (result.report.findings, result.report.files)
    file = result.report.files[0]
    assert file.games == ("holdem", "omahahilo", "razz", "studhi", "studhilo")
    assert file.hands == 5
    output = (tmp_path / "stage" / "out" / file.output_name).read_text(encoding="utf-8")
    assert all(name not in output for name in PLAYERS)
    assert "9900000001" not in output
    assert "88000000000" not in output
    assert source.read_text(encoding="utf-8") != output


def test_unknown_metadata_prevents_release(tmp_path):
    source = tmp_path / "private-source.txt"
    source.write_text(STUD_HI_HAND.replace("*** SUMMARY ***", "Requested by PRIVATE_MARKER\n*** SUMMARY ***"), encoding="utf-8")
    result = build_preview([source], BatchOptions(), tmp_path / "stage")
    assert not result.report.ready
    assert "PRIVATE_MARKER" not in repr(result.report)
    assert not list((tmp_path / "stage" / "out").iterdir())
