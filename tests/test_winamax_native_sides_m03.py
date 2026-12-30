"""A repeated native side cannot establish a split."""

from pathlib import Path

from fpdb_3_legacy.native_winamax_awards import capture_winamax_stud_awards


def test_duplicate_side_is_not_valid_native_split():
    source = (
        Path(__file__).resolve().parents[1]
        / "regression-test-files/cash/Winamax/Stud/7-StudHL-6max-EUR-25-50-201611._8games_.txt"
    ).read_text(encoding="utf-8")
    evidence = capture_winamax_stud_awards(source.replace("pot(LO)", "pot(HI)"))
    assert evidence.status == "conflicting"
