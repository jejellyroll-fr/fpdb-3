import os
from dataclasses import replace

import pytest

from fpdb_3_legacy.import_recovery_journal import RecoveryJournal, capture_record, verify_record


def capture(source, **overrides):
    args = dict(namespace="PokerStars", offset=4, length=4, encoding="utf-8",
                parser="StarsToFpdb", parser_version="2.1", reason="parse_error", prior_status="rejected")
    args.update(overrides)
    return capture_record(source, **args)


def test_opt_in_profile_retention_restart_and_clear(tmp_path):
    source = tmp_path / "source.txt"
    source.write_bytes(b"head0001tail")
    profile, other = tmp_path / "profile", tmp_path / "other"
    profile.mkdir()
    other.mkdir()
    record = capture(source)
    disabled = RecoveryJournal(profile)
    assert not disabled.records()
    with pytest.raises(PermissionError):
        disabled.add(record)
    assert not list(profile.iterdir())
    journal = RecoveryJournal(profile, enabled=True, limit=2)
    for reason in ("first", "second", "third"):
        journal.add(replace(record, reason=reason))
    reopened = RecoveryJournal(profile, enabled=True)
    assert [r.reason for r in reopened.records()] == ["third", "second"]
    assert all(r.namespace == "PokerStars" and r.parser_version == "2.1" for r in reopened.records())
    assert not RecoveryJournal(other, enabled=True).records()
    assert not list(other.iterdir())
    if os.name != "nt":
        assert journal.path.stat().st_mode & 0o077 == 0
    reopened.clear()
    assert not journal.records()
    assert source.read_bytes() == b"head0001tail"


def test_exact_bytes_relocation_rewrite_and_missing(tmp_path):
    source = tmp_path / "source.txt"
    source.write_bytes(b"head0001tail")
    record = capture(source)
    moved = tmp_path / "moved.txt"
    assert verify_record(record) == ("unchanged", source, b"0001")
    source.rename(moved)
    assert verify_record(record) == ("missing", None, None)
    assert verify_record(record, [moved]) == ("relocated", moved, b"0001")
    moved.write_bytes(b"head0002tail")
    assert verify_record(record, [moved]) == ("modified", None, None)
    moved.write_bytes(b"head0001FAIL")
    assert verify_record(record, [moved]) == ("modified", None, None)


def test_record_boundary_is_verified_even_when_source_is_unchanged(tmp_path):
    source = tmp_path / "source.txt"
    source.write_bytes(b"head0001tail")
    record = capture(source)
    shifted = replace(record, offset=record.offset + 1)
    assert verify_record(shifted) == ("modified", None, None)


def test_byte_offsets_and_namespaces_are_preserved(tmp_path):
    source = tmp_path / "utf16.txt"
    source.write_bytes("é00123fin".encode("utf-16-le"))
    record = capture(source, namespace="Winamax", offset=2, length=10, encoding="utf-16-le")
    assert record.namespace == "Winamax"
    assert verify_record(record)[2].decode(record.encoding) == "00123"
    assert record.record_digest != record.source_digest


@pytest.mark.parametrize(("encoding", "codec"), [
    ("utf-16", "utf-16-be"), ("utf-16", "utf-16-le"),
    ("utf-32", "utf-32-be"), ("utf-32", "utf-32-le"),
])
def test_bom_resolves_byte_order_for_noninitial_records(tmp_path, encoding, codec):
    source = tmp_path / "source.txt"
    prefix = "\ufefffirst".encode(codec)
    data = "Øhand".encode(codec)
    source.write_bytes(prefix + data)
    record = capture(source, offset=len(prefix), length=len(data), encoding=encoding)
    assert record.encoding == codec
    assert verify_record(record)[2].decode(record.encoding) == "Øhand"


@pytest.mark.parametrize("changes", [
    {"offset": -1}, {"length": 0}, {"length": 100}, {"namespace": ""},
    {"parser_version": "private path/name"}, {"prior_status": "accepted"}, {"reason": "raw history here"},
])
def test_invalid_metadata_is_refused(tmp_path, changes):
    source = tmp_path / "source.txt"
    source.write_bytes(b"head0001tail")
    with pytest.raises(ValueError):
        capture(source, **changes)


def test_journal_does_not_follow_symlink(tmp_path):
    profile = tmp_path / "profile"
    profile.mkdir()
    target = tmp_path / "unrelated"
    target.write_bytes(b"untouched")
    journal = RecoveryJournal(profile, enabled=True)
    try:
        journal.path.symlink_to(target)
    except OSError:
        pytest.skip("symlinks unavailable")
    with pytest.raises(ValueError):
        journal.clear()
    assert target.read_bytes() == b"untouched"
