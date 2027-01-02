"""Ambiguous stored evidence must never establish a duplicate or resolved origin."""

import json

import pytest

from fpdb_3_legacy.hand_admission import _source_identity
from fpdb_3_legacy.hand_provenance import (
    MAX_PROVENANCE_BYTES,
    SourceDeclaration,
    SourceKind,
    SourceReason,
    decode_hand_provenance,
    load_hand_provenance,
    resolve_provenance,
)
from tests.test_stars_room_boundaries_2163 import history


def declared_record():
    decision = resolve_provenance(
        text_format="PokerStars", header_room="PokerStars",
        declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE),
    )
    return json.dumps(decision.to_record())


def duplicate_room(record):
    # JSON escape decoding makes the first key identical to the second.
    return record.replace('"room":', '"r\\u006fom": "Other room", "room":', 1)


def test_strict_decoder_rejects_ambiguous_and_oversized_records():
    record = declared_record()
    assert decode_hand_provenance(record).resolved
    assert _source_identity(record) == _source_identity(decode_hand_provenance(record))
    for invalid in (duplicate_room(record), record + " " * MAX_PROVENANCE_BYTES,
                    record.replace('"version": 1', '"version": NaN')):
        with pytest.raises(ValueError):
            decode_hand_provenance(invalid)
        assert _source_identity(invalid) == ("invalid_provenance",)


def test_duplicate_room_is_invalid_after_reload(tmp_path, importer, fresh_db):
    path = tmp_path / "synthetic.txt"
    path.write_text(history("PokerStars", 1001))
    assert importer.addImportFile(str(path))
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT id FROM Hands")
        hand_id = cursor.fetchone()[0]
        cursor.execute("UPDATE Hands SET sourceProvenance=?, sourceResolved=TRUE WHERE id=?",
                       (duplicate_room(declared_record()), hand_id))
        decision = load_hand_provenance(fresh_db, hand_id)
        assert decision.reason == SourceReason.INVALID_STORED
        assert not decision.resolved
    finally:
        cursor.close()
