"""A matching number and hand facts cannot establish a source namespace."""

from fpdb_3_legacy.hand_admission import classify_hands
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, resolve_provenance
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_atomic_hand_admission_2166 import counts
from tests.test_stars_room_boundaries_2163 import history


def declaration(namespace):
    return SourceDeclaration("PokerStars.COM", SourceKind.NATIVE, id_namespace=namespace)


def test_batch_admission_requires_matching_source_evidence(legacy_config):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    hands = [parser.processHand(history("PokerStars", 1001)) for _ in range(3)]
    for hand, namespace in zip(hands, ("one", "one", "two"), strict=True):
        hand.source_provenance = resolve_provenance(
            text_format="PokerStars", header_room="PokerStars", declaration=declaration(namespace)
        )
    assert classify_hands(hands, []) == ([hands[0]], 1, 1)


def test_stored_namespace_and_unresolved_source_are_not_silently_merged(tmp_path, importer, fresh_db):
    def run(index, source):
        path = tmp_path / f"source-{index}.txt"
        path.write_text(history("PokerStars", 1001), encoding="utf-8")
        assert importer.addImportFile(str(path), source_declaration=source)
        return importer.runImport()[:3]

    assert run(1, declaration("one")) == (1, 0, 0)
    before = counts(fresh_db)
    assert run(2, declaration("one")) == (0, 1, 0)
    assert run(3, declaration("two")) == (0, 0, 1)
    assert run(4, None) == (0, 0, 1)
    assert counts(fresh_db) == before


def test_changed_action_amount_is_not_a_duplicate(tmp_path, importer, fresh_db):
    from tests.test_board_admission_2166 import _flop

    original = _flop("As Kd 2c")
    changed = original.replace("Aster: bets $0.10", "Aster: bets $0.20").replace(
        "Uncalled bet ($0.10) returned to Aster", "Uncalled bet ($0.20) returned to Aster"
    )
    first, second = tmp_path / "first.txt", tmp_path / "second.txt"
    first.write_text(original, encoding="utf-8")
    second.write_text(changed, encoding="utf-8")
    assert importer.addImportFile(str(first))
    assert importer.runImport()[0] == 1
    before = counts(fresh_db)
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT COUNT(*) FROM HandsActions")
        assert cursor.fetchone()[0] > 0
    finally:
        cursor.close()
    assert importer.addImportFile(str(second))
    assert importer.runImport()[:3] == (0, 0, 1)
    assert counts(fresh_db) == before


def test_unchanged_postflop_actions_survive_reload(tmp_path, importer, fresh_db, legacy_config):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer
    from tests.test_board_admission_2166 import _flop

    path = tmp_path / "postflop.txt"
    path.write_text(_flop("As Kd 2c"), encoding="utf-8")
    assert importer.addImportFile(str(path))
    assert importer.runImport()[0] == 1
    before = counts(fresh_db)
    reopened = Database(legacy_config)
    try:
        retry = Importer(None, {"testData": False, "threads": 1}, legacy_config, sql=None)
        retry.database = reopened
        assert retry.addImportFile(str(path))
        assert retry.runImport()[:3] == (0, 1, 0)
    finally:
        reopened.disconnect()
    assert counts(fresh_db) == before
