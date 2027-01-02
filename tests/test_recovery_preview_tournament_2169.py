"""A tournament preview must not insert business rows into the snapshot."""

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


def test_tournament_preview_never_inserts_business_rows(tmp_path, fresh_db, legacy_config):
    assert fresh_db is not None
    text = history("PokerStars", 1201).replace(
        "Hold'em No Limit ($0.05/$0.10 USD) -",
        "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -",
    )
    source = tmp_path / "synthetic.txt"
    source.write_text(text, encoding="utf-8")
    record = capture_record(source, "stars-com", 0, len(source.read_bytes()), "utf-8",
                            "PokerStars", "stars-r0", "parse_error", "rejected")
    snapshot = tmp_path / "closed.sqlite"
    _copy(legacy_config, snapshot)
    before = hashlib.sha256(snapshot.read_bytes()).digest()
    with closing(sqlite3.connect(snapshot)) as db:
        original = tuple(db.iterdump())
        assert db.execute("SELECT COUNT(*) FROM Tourneys").fetchone() == (0,)
    declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE, id_namespace="stars-com")
    parser = stars_recovery_parser(legacy_config, declaration)
    assert parser(source.read_bytes(), "utf-8").status == "accepted"
    with recovery_snapshot(snapshot, legacy_config, namespace="stars-com", room="PokerStars.COM") as lookup:
        for _ in range(2):
            result = preview_recovery(record, parser, lookup, parser_name="PokerStars", parser_version="stars-r1")
            assert result.status == "recoverable"
            assert result.new.tournament == "987654321"
    assert hashlib.sha256(snapshot.read_bytes()).digest() == before
    with closing(sqlite3.connect(snapshot)) as db:
        assert tuple(db.iterdump()) == original
    assert not list(tmp_path.glob("closed.sqlite-*"))
