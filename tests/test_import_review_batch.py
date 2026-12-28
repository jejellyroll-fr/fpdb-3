import hashlib

from fpdb_3_legacy import import_review


def test_same_text_in_distinct_files_keeps_membership(tmp_path):
    batch = import_review.ImportReviewBatch()
    for name in ("first.txt", "second.txt"):
        source = tmp_path / name
        source.write_text("same", encoding="utf-8")
        batch.add(
            source,
            "iPoker",
            1,
            "partial",
            "header\n\nsame",
            import_review.source_stamp(source),
            import_review.file_digest(source),
        )
    items = batch.items()
    assert len(items) == 2
    assert items[0].source != items[1].source
    assert all(item.text == "header\n\nsame" for item in items)


def test_file_fallback_checks_content_and_relocation(tmp_path):
    source = tmp_path / "source.txt"
    source.write_bytes(b"original")
    batch = import_review.ImportReviewBatch()
    batch.add(
        source,
        "iPoker",
        None,
        "file",
        None,
        import_review.source_stamp(source),
        hashlib.sha256(b"original").hexdigest(),
    )
    item = batch.items()[0]
    moved = tmp_path / "moved"
    moved.mkdir()
    source.rename(moved / source.name)
    assert item.read_verified((moved,))[1] == b"original"
    (moved / source.name).write_bytes(b"replaced")
    assert item.read_verified((moved,)) is None


def test_bounded_capture_falls_back_and_reports_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(import_review, "MAX_RECORDS", 2)
    monkeypatch.setattr(import_review, "MAX_HAND_BYTES", 3)
    batch = import_review.ImportReviewBatch()
    for index in range(3):
        batch.add(tmp_path / "source", "site", index, "partial", "long", None, None)
    assert len(batch.items()) == 2
    assert all(item.text is None for item in batch.items())
    assert batch.omitted == 3


def test_moved_into_same_named_directory_and_full_batch(tmp_path, monkeypatch):
    source = tmp_path / "source.txt"
    source.write_bytes(b"synthetic")
    batch = import_review.ImportReviewBatch()
    batch.add(source, "site", 1, "partial", None, import_review.source_stamp(source), import_review.file_digest(source))
    directory = tmp_path / "moved"
    nested = directory / source.name
    nested.mkdir(parents=True)
    source.rename(nested / source.name)
    assert batch.items()[0].read_verified((directory,))[1] == b"synthetic"
    monkeypatch.setattr(import_review, "MAX_RECORDS", 1)
    assert not batch.accepts_entry()
    assert batch.omitted == 1
