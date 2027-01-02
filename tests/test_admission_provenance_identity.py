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


def test_different_raw_source_ids_conflict(legacy_config):
    from dataclasses import replace

    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    first, second = [parser.processHand(history("PokerStars", 1001)) for _ in range(2)]
    for hand, token in ((first, "1001"), (second, "01001")):
        hand.source_provenance = replace(
            resolve_provenance(text_format="PokerStars", header_room="PokerStars", declaration=declaration("one")),
            source_hand_id=token,
        )
    assert classify_hands([first, second], []) == ([first], 0, 1)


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
    source = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    assert importer.addImportFile(str(path), source_declaration=source)
    assert importer.runImport()[0] == 1
    before = counts(fresh_db)
    reopened = Database(legacy_config)
    try:
        retry = Importer(None, {"testData": False, "threads": 1}, legacy_config, sql=None)
        retry.database = reopened
        assert retry.addImportFile(str(path), source_declaration=source)
        assert retry.runImport()[:3] == (0, 1, 0)
    finally:
        reopened.disconnect()
    assert counts(fresh_db) == before


def test_provenance_and_actions_on_disposable_engines(tmp_path):
    import os
    import tempfile
    from contextlib import ExitStack
    from pathlib import Path

    import pytest

    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer
    from tests.helpers.analytics_golden import build_config
    from tests.test_board_admission_2166 import _flop
    from tools.wave9_database_parity import _server

    def run(config, path, source):
        connection = Database(config)
        importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
        importer.database.disconnect()
        importer.database = connection
        try:
            assert importer.addImportFile(str(path), source_declaration=source)
            return importer.runImport()[:3]
        finally:
            importer.close()

    # Server engines are explicitly opt-in and always start with a new data directory.
    engines = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]
    if any(engine not in ("sqlite", "postgresql", "mariadb", "mysql") for engine in engines):
        pytest.fail("Unsupported disposable engine")
    root = Path(__file__).resolve().parents[1]
    for engine in engines:
        with ExitStack() as stack:
            profile = tmp_path / engine
            profile.mkdir()
            config = build_config(profile, config_file=root / "HUD_config.xml.example")
            if engine != "sqlite":
                directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-admission-", dir="/tmp"))
                params = stack.enter_context(_server(engine, Path(directory), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
                config.get_db_parameters().update(params)
            database = Database(config)
            try:
                database.recreate_tables()
                first = profile / "first.txt"
                first.write_text(_flop("As Kd 2c"), encoding="utf-8")
                changed = profile / "changed.txt"
                changed.write_text(
                    first.read_text(encoding="utf-8").replace("Aster: bets $0.10", "Aster: bets $0.20")
                    .replace("Uncalled bet ($0.10) returned to Aster", "Uncalled bet ($0.20) returned to Aster"),
                    encoding="utf-8",
                )

                assert run(config, first, declaration("one")) == (1, 0, 0)
                before = counts(database)
                assert run(config, first, declaration("one")) == (0, 1, 0)
                assert run(config, first, declaration("two")) == (0, 0, 1)
                assert run(config, changed, declaration("one")) == (0, 0, 1)
                assert counts(database) == before
            finally:
                database.disconnect()
