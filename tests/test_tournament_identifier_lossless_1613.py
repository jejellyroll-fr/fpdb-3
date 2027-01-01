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


def test_converted_chico_oversized_tournament_is_reported(legacy_config):
    from fpdb_3_legacy.parser_debug import debug_parse_file

    source = Path(__file__).resolve().parents[1] / (
        "regression-test-files/tour/Stars/Flop/PLO8-6max-USD-11-1-202105.Chico.Converted.txt"
    )
    report = debug_parse_file(source, legacy_config, trace_lines=False)
    assert len(report.hands) == 1
    assert report.hands[0].error == "Tournament identifier cannot be stored losslessly"
