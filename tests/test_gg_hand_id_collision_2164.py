"""A prefixed GG hand ID must survive admission and reload losslessly."""

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import HandProvenance, SourceDeclaration, SourceKind, load_hand_provenance
from fpdb_3_legacy.Importer import Importer
from tests.test_gg_button_straddle_2205 import history
from tests.test_study_provenance_2164 import study_db


@pytest.mark.parametrize("invalid", ["", 123, True, "x" * 513, "a\0b"])
def test_invalid_stored_source_id_is_rejected(invalid):
    from fpdb_3_legacy.hand_provenance import resolve_provenance

    record = resolve_provenance(text_format="GGPoker").to_record()
    record["source_hand_id"] = invalid
    with pytest.raises(ValueError, match="Invalid source hand identifier"):
        HandProvenance.from_record(record)


def test_distinct_prefixes_cannot_be_silently_merged(tmp_path, legacy_config, study_db):
    paths = [tmp_path / f"synthetic-{prefix}.txt" for prefix in ("SD", "OM")]
    for path, prefix in zip(paths, ("SD", "OM"), strict=True):
        path.write_text(history().replace("SD123456789", prefix + "123456789"), encoding="utf-8")
    declaration = SourceDeclaration("GGPoker", SourceKind.NATIVE)
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    try:
        assert importer.addImportFile(str(paths[0]), source_declaration=declaration)
        assert importer.runImport()[:3] == (1, 0, 0)
        study_db.commit()
        assert importer.addImportFile(str(paths[1]), source_declaration=declaration)
        assert importer.runImport()[:3] == (0, 0, 1)
    finally:
        importer.database = None
        importer.close()
    reopened = Database(legacy_config)
    try:
        cursor = reopened.get_cursor()
        cursor.execute("SELECT id FROM Hands")
        (hand_id,) = cursor.fetchone()
        assert cursor.fetchone() is None
        cursor.close()
        assert load_hand_provenance(reopened, hand_id).source_hand_id == "SD123456789"
        retry = Importer(None, {"testData": False, "threads": 1}, legacy_config)
        retry.database.disconnect()
        retry.database = reopened
        try:
            copy = tmp_path / "retry.txt"
            copy.write_bytes(paths[0].read_bytes())
            assert retry.addImportFile(str(copy), source_declaration=declaration)
            assert retry.runImport()[:3] == (0, 1, 0)
        finally:
            retry.database = None
            retry.close()
    finally:
        reopened.disconnect()


__all__ = ['study_db']
