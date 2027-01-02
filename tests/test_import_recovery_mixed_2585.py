"""Exercise a mixed recovery review against a real, disposable SQLite import."""

import hashlib
import sqlite3
from contextlib import closing

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.import_recovery_journal import RecoveryJournal, capture_record
from fpdb_3_legacy.import_recovery_preview import preview_recovery
from fpdb_3_legacy.import_recovery_snapshot import recovery_snapshot
from fpdb_3_legacy.import_recovery_stars import stars_recovery_parser
from tests.test_import_recovery_snapshot_2585 import _copy
from tests.test_stars_room_boundaries_2163 import history


def test_mixed_batch_reopens_and_never_writes_business_rows(tmp_path, importer, fresh_db, legacy_config):
    samples = [history("PokerStars", number).encode() for number in range(1101, 1105)]
    declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE, id_namespace="stars-com")
    accepted = tmp_path / "accepted.txt"
    accepted.write_bytes(b"\n".join((samples[0], samples[1], samples[3])))
    assert importer.addImportFile(str(accepted), source_declaration=declaration)
    assert importer.runImport()[0] == 3

    source = tmp_path / "mixed.txt"
    source.write_bytes(b"".join(samples))
    profile = tmp_path / "profile"
    profile.mkdir()
    journal = RecoveryJournal(profile, enabled=True)
    for index, status in ((2, "rejected"), (3, "partial")):
        journal.add(capture_record(source, "stars-com", sum(map(len, samples[:index])), len(samples[index]),
                                   "utf-8", "PokerStars", "stars-r0", status, status))

    before_edit = tmp_path / "before-edit.sqlite"
    _copy(legacy_config, before_edit)
    with recovery_snapshot(before_edit, legacy_config, namespace="stars-com", room="PokerStars.COM") as lookup:
        (saved,) = lookup("stars-com", "PokerStars.COM", "1104", 1)

    cursor = fresh_db.get_cursor()
    cursor.execute("UPDATE HandsPlayers SET totalProfit=totalProfit+1 WHERE seatNo=1 AND handId IN "
                   "(SELECT id FROM Hands WHERE siteHandNo=1104)")
    assert cursor.rowcount == 1
    fresh_db.commit()
    snapshot = tmp_path / "after-edit.sqlite"
    _copy(legacy_config, snapshot)
    snapshot_hash = hashlib.sha256(snapshot.read_bytes()).digest()
    with closing(sqlite3.connect(legacy_config.get_db_parameters()["db-databaseName"])) as db:
        business_before = tuple(db.iterdump())

    records = RecoveryJournal(profile, enabled=True).records()
    assert len(records) == 2
    parser = stars_recovery_parser(legacy_config, declaration)
    with recovery_snapshot(snapshot, legacy_config, namespace="stars-com", room="PokerStars.COM") as lookup:
        for _ in range(2):
            results = [preview_recovery(record, parser, lookup, parser_name="PokerStars", parser_version="stars-r1",
                                        expected_revision=saved.revision) for record in records]
            assert [result.status for result in results] == ["conflicting", "recoverable"]
        assert lookup("stars-com", "PokerStars.COM", "1101", 1) and lookup("stars-com", "PokerStars.COM", "1102", 1)

    assert hashlib.sha256(snapshot.read_bytes()).digest() == snapshot_hash
    with closing(sqlite3.connect(legacy_config.get_db_parameters()["db-databaseName"])) as db:
        assert tuple(db.iterdump()) == business_before
