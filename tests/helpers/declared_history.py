"""Simulate a caller declaration for downstream analytics tests.

This test input does not establish the historical provenance of archived files.
"""

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind

NATIVE_POKERSTARS = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)


def add_declared_fixture(importer, path, text_format, room):
    return importer.addImportFile(str(path), text_format, source_declaration=SourceDeclaration(room, SourceKind.NATIVE))


def simulate_legacy_provenance(db):
    """Model rows stored before source provenance was recorded."""
    cursor = db.get_cursor()
    try:
        cursor.execute("UPDATE Hands SET sourceProvenance=NULL, sourceResolved=NULL")
        db.commit()
    finally:
        cursor.close()
    db.rebuild_hand_caches()
