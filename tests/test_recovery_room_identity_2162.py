"""A recovery preview cannot borrow a matching ID and seat from another room."""

import hashlib
import sqlite3
from contextlib import closing

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.import_recovery_journal import capture_record
from fpdb_3_legacy.import_recovery_preview import preview_recovery
from fpdb_3_legacy.import_recovery_snapshot import recovery_snapshot
from fpdb_3_legacy.import_recovery_stars import stars_recovery_parser
from tests.test_import_recovery_snapshot_2585 import _copy
from tests.test_stars_room_boundaries_2163 import history


def test_equal_ids_and_seats_cannot_cross_rooms_in_recovery(tmp_path, importer, fresh_db, legacy_config):
    namespace = "synthetic-shared"
    rooms = ("PokerStars.FR", "PokerStars.COM")
    records = []
    declarations = []
    for room, opponent in zip(rooms, ("Beryl", "Cedar"), strict=True):
        declaration = SourceDeclaration(room, SourceKind.NATIVE, id_namespace=namespace)
        source = tmp_path / f"{opponent}.txt"
        source.write_text(history("PokerStars", 1001).replace("Beryl", opponent), encoding="utf-8")
        assert importer.addImportFile(str(source), source_declaration=declaration)
        assert importer.runImport()[0] == 1
        records.append(capture_record(source, namespace, 0, source.stat().st_size, "utf-8",
                                      "PokerStars", "stars-r0", "partial", "partial"))
        declarations.append(declaration)

    snapshot = tmp_path / "snapshot.sqlite"
    _copy(legacy_config, snapshot)
    digest = hashlib.sha256(snapshot.read_bytes()).digest()
    with closing(sqlite3.connect(legacy_config.get_db_parameters()["db-databaseName"])) as db:
        before = tuple(db.iterdump())
        for index, room in enumerate(rooms):
            with recovery_snapshot(snapshot, legacy_config, namespace=namespace, room=room) as lookup:
                (saved,) = lookup(namespace, "1001", 1)
                assert saved.state.room == room
                for _ in range(2):
                    result = preview_recovery(records[index], stars_recovery_parser(legacy_config, declarations[index]),
                                              lookup, parser_name="PokerStars", parser_version="stars-r1",
                                              expected_revision=saved.revision)
                    assert result.status == "unchanged"
                    other = 1 - index
                    conflict = preview_recovery(
                        records[other], stars_recovery_parser(legacy_config, declarations[other]), lookup,
                        parser_name="PokerStars", parser_version="stars-r1", expected_revision=saved.revision,
                    )
                    assert conflict.status == "conflicting" and conflict.old is None
        assert tuple(db.iterdump()) == before
    assert hashlib.sha256(snapshot.read_bytes()).digest() == digest
