"""A manual preview must bind the bytes actually parsed, including after restart."""

import os

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.import_source_revision import file_stamp, read_preview_source
from tests.test_atomic_hand_admission_2166 import counts
from tests.test_stars_room_boundaries_2163 import history


def rewrite_same_stamp(path, data):
    stat = path.stat()
    assert len(data) == stat.st_size
    path.write_bytes(data)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))


def test_preview_stamp_includes_content(tmp_path):
    path = tmp_path / "history.txt"
    path.write_bytes(b"first")
    stamp, data = read_preview_source(path)
    assert data == b"first" and file_stamp(path) == stamp
    rewrite_same_stamp(path, b"other")
    assert file_stamp(path)[:-1] == stamp[:-1]
    assert file_stamp(path) != stamp


def test_changed_after_queue_is_rejected_before_business_writes(tmp_path, importer, fresh_db):
    path = tmp_path / "history.txt"
    original = history("PokerStars", 1001).encode()
    path.write_bytes(original)
    stamp = file_stamp(path)
    declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    assert importer.addImportFile(str(path), source_declaration=declaration, expected_source_digest=stamp[-1])
    before = counts(fresh_db)
    failed_dir = tmp_path / "failed"
    failed_dir.mkdir()
    importer.settings.update(movefailedfiles=True, moveFailedFilesDir=str(failed_dir))
    rewrite_same_stamp(path, original.replace(b"Aster", b"Other"))
    result = importer.runImport()
    assert result[:3] == (0, 0, 0) and result[4] == 1
    assert path.read_bytes() == original.replace(b"Aster", b"Other")
    assert not list(failed_dir.iterdir())
    assert counts(fresh_db) == before


def test_unchanged_preview_imports_and_reimports(tmp_path, importer, fresh_db):
    path = tmp_path / "history.txt"
    path.write_text(history("PokerStars", 1001), encoding="utf-8")
    stamp = file_stamp(path)
    declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    assert importer.addImportFile(str(path), source_declaration=declaration, expected_source_digest=stamp[-1])
    assert importer.runImport()[:3] == (1, 0, 0)
    before = counts(fresh_db)
    importer.clearFileList()
    assert importer.addImportFile(str(path), source_declaration=declaration, expected_source_digest=stamp[-1])
    assert importer.runImport()[:3] == (0, 1, 0)
    assert counts(fresh_db) == before
