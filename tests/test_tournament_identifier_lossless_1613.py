"""Reject unrepresentable tournament IDs before creating database roots."""

from pathlib import Path

import pytest

from tests.helpers.declared_history import NATIVE_POKERSTARS

FIXTURE = Path(__file__).parent / "fixtures/hands/pokerstars/holdem/tournament_pko.txt"


@pytest.mark.parametrize("token", [
    "12123456789012345678",
    "99123456789012345678",
    "9223372036854775808",
    "000123456789",
])
def test_unrepresentable_tournament_id_leaves_no_rows(importer, fresh_db, tmp_path, token):
    source = tmp_path / "tournament.txt"
    source.write_text(FIXTURE.read_text(encoding="utf-8").replace("3333333333", token), encoding="utf-8")
    importer.addImportFile(str(source), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == 0
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT COUNT(*) FROM Tourneys")
        assert cursor.fetchone()[0] == 0
        cursor.execute("SELECT COUNT(*) FROM Hands")
        assert cursor.fetchone()[0] == 0
    finally:
        cursor.close()


def test_signed_bigint_boundary_round_trips(importer, fresh_db, tmp_path):
    token = "9223372036854775807"
    source = tmp_path / "tournament.txt"
    source.write_text(FIXTURE.read_text(encoding="utf-8").replace("3333333333", token), encoding="utf-8")
    importer.addImportFile(str(source), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT siteTourneyNo FROM Tourneys")
        assert cursor.fetchone()[0] == int(token)
    finally:
        cursor.close()
