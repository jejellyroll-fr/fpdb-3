from dataclasses import asdict

import pytest

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.import_origin_preview import PreviewCancelled, preview_stars_origins
from tests.test_atomic_hand_admission_2166 import counts
from tests.test_stars_room_boundaries_2163 import history

NATIVE = SourceDeclaration("PokerStars.FR", SourceKind.NATIVE)


def test_preview_is_scoped_and_contains_no_private_text(legacy_config, fresh_db):
    before = counts(fresh_db)
    text = "\n".join([history("PokerStars", 1001), history("PokerBros", 1002), history("PokerStars", 1001)])
    result = preview_stars_origins(text, legacy_config, NATIVE, lookup_stored=fresh_db.stored_hand_identities)
    assert result.counts == {
        "confirmed": 0,
        "declared": 1,
        "ambiguous": 0,
        "conflicting": 1,
        "unsupported": 0,
        "duplicate": 1,
    }
    assert result.stored_duplicates_checked
    assert "Aster" not in str(asdict(result)) and "preview.txt" not in str(asdict(result))
    assert counts(fresh_db) == before
    automatic = preview_stars_origins(history("PokerStars", 1001), legacy_config)
    assert automatic.counts["ambiguous"] == 1 and not automatic.stored_duplicates_checked


@pytest.mark.parametrize("producer", ["PokerNow", "Chico"])
def test_erased_converted_origin_remains_unsupported(legacy_config, producer):
    declaration = SourceDeclaration(producer, SourceKind.CONVERTED, producer=producer)
    preview = preview_stars_origins(history("PokerStars", 1001), legacy_config, declaration)
    assert preview.counts["unsupported"] == 1
    assert preview.hands[0].reason == "conversion_requires_storage"
    conflict = preview_stars_origins(history("PokerBros", 1001), legacy_config, declaration)
    assert conflict.counts["conflicting"] == 1


def test_preview_checks_stored_duplicates_without_writing(tmp_path, legacy_config, importer, fresh_db):
    path = tmp_path / "synthetic.txt"
    path.write_text(history("PokerStars", 1001))
    assert importer.addImportFile(str(path), source_declaration=NATIVE)
    assert importer.runImport()[0] == 1
    before = counts(fresh_db)
    preview = preview_stars_origins(
        path.read_text(), legacy_config, NATIVE, lookup_stored=fresh_db.stored_hand_identities
    )
    assert preview.counts["duplicate"] == 1
    assert counts(fresh_db) == before


def test_cancellation_and_changed_selection_leave_no_state(legacy_config, fresh_db):
    before = counts(fresh_db)
    checks = iter([False, False, True])
    with pytest.raises(PreviewCancelled):
        preview_stars_origins(
            "\n".join([history("PokerStars", 1001), history("PokerStars", 1002)]),
            legacy_config,
            NATIVE,
            cancelled=lambda: next(checks),
        )
    assert preview_stars_origins(history("PokerStars", 1001), legacy_config).counts["ambiguous"] == 1
    assert counts(fresh_db) == before


def test_unsupported_and_invalid_inputs(legacy_config):
    preview = preview_stars_origins(history("MysteryPoker", 1001), legacy_config, NATIVE)
    assert preview.counts["unsupported"] == 1
    with pytest.raises(TypeError):
        preview_stars_origins("", legacy_config, "PokerStars.FR")
    with pytest.raises(ValueError, match="Unsupported native room"):
        preview_stars_origins("", legacy_config, SourceDeclaration("PokerBros", SourceKind.NATIVE))
    with pytest.raises(ValueError):
        preview_stars_origins("x" * (8 * 1024 * 1024 + 1), legacy_config)


def test_joined_foreign_skin_and_partial_hands_keep_ordinals(legacy_config, caplog):
    first = history("PokerBros", 2001)
    second = history("POKERSTARS", 2002)
    third = history("Betfair", 2003)
    partial = history("PokerStars", 2004).split("*** SUMMARY ***")[0]
    joined = "".join(part.rstrip() + "\n" for part in (first, second, third, partial))
    result = preview_stars_origins(joined, legacy_config, NATIVE)
    assert [hand.ordinal for hand in result.hands] == [1, 2, 3, 4]
    assert result.hands[0].status == "conflicting"
    assert result.hands[-1].status == "unsupported"
    assert "Aster" not in caplog.text and "Beryl" not in caplog.text


def test_malformed_preview_does_not_log_private_text(legacy_config, caplog):
    malformed = history("PokerStars", 2005).replace("Hold'em No Limit", "PRIVATE_PERSON INVALID")
    preview_stars_origins(malformed, legacy_config, NATIVE)
    assert "PRIVATE_PERSON" not in caplog.text and "Aster" not in caplog.text
