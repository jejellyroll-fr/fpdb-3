"""Revalidation ignores only trailing blank separators in native summaries."""

from fpdb_3_legacy.hh_copy_validation import CopyTransforms, _stars_summary


def test_native_summary_ignores_trailing_file_separators_only():
    summary = "Total pot 20 | Rake 0\n\nSeat 1: Aster collected (20)"
    assert _stars_summary(summary, CopyTransforms()) == _stars_summary(summary + "\n\n\n", CopyTransforms())
    assert _stars_summary(summary, CopyTransforms()) != _stars_summary(summary.replace("(20)", "(21)"), CopyTransforms())
    assert _stars_summary(summary, CopyTransforms()) != _stars_summary(summary.replace("\n\n", "\n"), CopyTransforms())
