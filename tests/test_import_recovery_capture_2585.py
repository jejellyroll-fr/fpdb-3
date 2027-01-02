import pytest

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.import_recovery_capture import RecoveryCapture
from fpdb_3_legacy.import_recovery_journal import RecoveryJournal, verify_record
from fpdb_3_legacy.recovery_parser_versions import newer_parser_version, parser_version
from tests.test_stars_room_boundaries_2163 import history


@pytest.mark.parametrize(("encoding", "codec"), [("utf-8", "utf-8"), ("utf-16", "utf-16")])
def test_capture_exact_original_bytes_and_refuse_ambiguous_ranges(tmp_path, encoding, codec):
    source = tmp_path / "source.txt"
    text = "é\r\nrecord one\r\nend"
    source.write_bytes(text.encode(encoding))
    capture = RecoveryCapture(source)
    record = capture.record("record one\n", codec, namespace="stars-com", parser="PokerStars", parser_version="1")
    assert record is not None
    status, _, raw = verify_record(record)
    assert status == "unchanged" and raw.decode(record.encoding) == "record one\r\n"
    source.write_bytes((text + "\r\nrecord one\r\n").encode(encoding))
    assert capture.record("record one\n", codec, namespace="stars-com", parser="PokerStars", parser_version="1") is None
    capture = RecoveryCapture(source)
    assert capture.record("record one\n", codec, namespace="stars-com", parser="PokerStars", parser_version="1") is None


def test_importer_captures_only_opted_in_declared_failures(tmp_path, importer):
    profile = tmp_path / "profile"
    profile.mkdir()
    source = tmp_path / "source.txt"
    invalid = history("PokerStars", 1002).replace("Hold'em No Limit", "Unknown No Limit")
    source.write_text(history("PokerStars", 1001) + "\n" + invalid, encoding="utf-8")
    declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE, id_namespace="stars-com")
    importer.enable_recovery_journal(profile)
    assert importer.addImportFile(str(source), source_declaration=declaration)
    assert importer.runImport()[0] == 1
    records = RecoveryJournal(profile, enabled=True).records()
    assert len(records) == 1
    item = records[0]
    assert (item.namespace, item.parser, item.prior_status) == ("stars-com", "PokerStars", "rejected")
    assert item.parser_version == parser_version("PokerStars")
    assert b"#1002" in verify_record(item)[2]
    assert b"#1001" not in verify_record(item)[2]
    assert b"Seat 1: Aster" not in (profile / "import-recovery.sqlite").read_bytes()
    importer.disable_recovery_journal()


def test_no_capture_without_explicit_namespace(tmp_path, importer):
    profile = tmp_path / "profile"
    profile.mkdir()
    source = tmp_path / "source.txt"
    source.write_text(history("PokerStars", 1001) + "\n" +
                      history("PokerStars", 1002).replace("Hold'em No Limit", "Unknown No Limit"), encoding="utf-8")
    importer.enable_recovery_journal(profile)
    assert importer.addImportFile(str(source), source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
    assert importer.runImport()[0] == 1
    assert not list(profile.iterdir())


def test_journal_failure_does_not_interrupt_import(tmp_path, importer, monkeypatch):
    import sqlite3

    profile = tmp_path / "profile"
    profile.mkdir()
    source = tmp_path / "source.txt"
    source.write_text(history("PokerStars", 1001) + "\n" +
                      history("PokerStars", 1002).replace("Hold'em No Limit", "Unknown No Limit"), encoding="utf-8")

    def fail(*args):
        raise sqlite3.OperationalError("synthetic failure")

    monkeypatch.setattr(RecoveryJournal, "add", fail)
    importer.enable_recovery_journal(profile)
    assert importer.addImportFile(str(source), source_declaration=SourceDeclaration(
        "PokerStars.COM", SourceKind.NATIVE, id_namespace="stars-com"
    ))
    assert importer.runImport()[0] == 1
    assert source.is_file()


def test_stars_recovery_requires_a_newer_parser_revision():
    current = parser_version("PokerStars")
    assert newer_parser_version("PokerStars", "stars-r0", current)
    assert not newer_parser_version("PokerStars", current, current)
    assert not newer_parser_version("PokerStars", "stars-r999", current)
    assert not newer_parser_version("PokerStars", "3.11.1", current)
    assert not newer_parser_version("PokerStars", current, "unrecognized")
    assert not newer_parser_version("PokerStars", "1", "2")
    assert not newer_parser_version("Unregistered", "1", "2")
    assert not newer_parser_version("Unregistered", "9", "1")
    assert not newer_parser_version("PokerStars", "stars-r0", "stars-r" + "9" * 5000)
    assert not newer_parser_version("PokerStars", None, current)
