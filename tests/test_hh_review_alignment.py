"""Private source review follows output lines across deletions and page boundaries."""

import os

import pytest

from fpdb_3_legacy.hh_batch import review_alignment


def test_deleted_lines_are_aligned_across_pages(tmp_path):
    source = "😀 first\nprivate chat\nsecond\nlast\ntrailing chat\n"
    output = "A\nB\nC\n"
    assert review_alignment.publish(tmp_path, 1, source, output, (1, 4))
    assert review_alignment.page(tmp_path, 1, 0, 4, "A\nB\n") == (
        "A\n\nB\n",
        "😀 first\nprivate chat\nsecond\n",
        [2],
    )
    assert review_alignment.page(tmp_path, 1, 4, 6, "C\n") == ("C\n\n", "last\ntrailing chat\n", [2])
    assert review_alignment.page(tmp_path, 1, 0, 6, output)[0] == "A\n\nB\nC\n\n"
    if os.name == "posix":
        assert all(path.stat().st_mode & 0o077 == 0 for path in tmp_path.iterdir())
    with pytest.raises(ValueError, match="boundary"):
        review_alignment.page(tmp_path, 1, 1, 4, "B\n")


def test_invalid_or_existing_index_is_never_overwritten(tmp_path):
    assert not review_alignment.publish(tmp_path, 1, "one\ntwo", "one\n", ())
    existing = tmp_path / "1.idx"
    existing.write_bytes(b"existing")
    assert not review_alignment.publish(tmp_path, 1, "one", "one\n", ())
    assert existing.read_bytes() == b"existing"
    assert not (tmp_path / "1.txt").exists()


def test_selected_hand_excludes_chat_before_its_header(tmp_path):
    source = "first hand\nold chat\nsecond header\nlocal chat\naction\n"
    masked = "first\nheader\naction\n"
    assert review_alignment.publish(tmp_path, 1, source, masked, (1, 3))
    start = len(b"first\n")
    assert review_alignment.page(tmp_path, 1, start, len(masked.encode()), "header\naction\n", hand_start=True) == (
        "header\n\naction\n",
        "second header\nlocal chat\naction\n",
        [7],
    )
