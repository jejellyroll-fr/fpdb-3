"""Persist a matched synthetic PLO4 finding on disposable SQL backends."""

import json
import os
import tempfile
from pathlib import Path

import pytest

from fpdb_3_legacy import hand_bookmarks as bookmarks
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.plo4_closing_prefix import extract_closing_prefix
from fpdb_3_legacy.plo4_scenario_dialog import finding_text
from fpdb_3_legacy.plo4_scenario_review import load_scenario
from tests.test_plo4_scenario_review_1692 import bundle_for

SOURCE = Path(__file__).parent / "fixtures/hands/pokerstars/review/plo4_closing_1282.txt"
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_FINDING_TEST_ENGINES", "").split(","))]


def _check_finding(db, importer, tmp_path):
    importer.addImportFile(str(SOURCE), "PokerStars")
    assert importer.runImport()[0] == 1
    cursor = db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    assert cursor.fetchone() is None
    cursor.close()
    hand = hand_factory(hand_id, db.config, db)
    hand.stats.getStats(hand)
    prefix = extract_closing_prefix(hand, hero="BTN", key=b"synthetic-fixture-key-1282")
    bundle = tmp_path / "scenario.json"
    bundle.write_text(json.dumps(bundle_for(prefix.public)), encoding="utf-8")
    review = load_scenario(bundle, prefix.public)
    finding = finding_text(review)

    repo = bookmarks.HandBookmarkRepository(db)
    repo.append_note_if_unchanged(hand_id, None, "Existing note")
    repo.set_review_status(hand_id, bookmarks.REVIEW_REVIEWED)
    tag = repo.create_tag("Study")
    repo.set_tag_ids(hand_id, (tag.id,))
    repo.append_note_if_unchanged(hand_id, "Existing note", finding)
    saved = repo.get(hand_id)
    assert saved.note == "Existing note\n\n" + finding
    assert saved.review_status == bookmarks.REVIEW_REVIEWED and saved.tags == ("Study",)
    with pytest.raises(bookmarks.BookmarkError):
        repo.append_note_if_unchanged(hand_id, "Existing note", "Stale finding")
    assert repo.get(hand_id) == saved
    loaded = hand_factory(hand_id, db.config, db)
    loaded.stats.getStats(loaded)
    assert extract_closing_prefix(loaded, hero="BTN", key=b"synthetic-fixture-key-1282") == prefix


@pytest.mark.parametrize("backend", ENGINES)
def test_finding_preserves_hand_and_annotations(tmp_path, legacy_config, backend, monkeypatch):
    from contextlib import nullcontext

    if backend == "sqlite":
        server = nullcontext(None)
    else:
        from tools.wave9_database_parity import _server

        server = tempfile.TemporaryDirectory(prefix="fpdb-finding-", dir="/tmp" if os.name == "posix" else None)
    with server as directory:
        if backend != "sqlite":
            with _server(backend, Path(directory)) as params:
                _check_on_server(backend, params, legacy_config, monkeypatch, tmp_path)
        else:
            _check_on_server(backend, None, legacy_config, monkeypatch, tmp_path)


def _check_on_server(backend, params, config, monkeypatch, tmp_path):
    if params is not None:
        db_params = config.get_db_parameters()
        db_params.update(params)
        config.get_db_parameters = lambda: db_params
        if backend == "postgresql":
            for key, value in {"HOST": params["db-host"], "PORT": str(params["db-port"]),
                               "USER": params["db-user"], "PASSWORD": params["db-password"],
                               "DATABASE": params["db-name"]}.items():
                monkeypatch.setenv(f"PG{key}", value)
    db = Database(config)
    try:
        db.recreate_tables()
        importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
        try:
            importer.setCallHud(False)
            importer.set_progress_callbacks(lambda _total: None, lambda _path, _count: None, lambda: None)
            importer.database = db
            _check_finding(db, importer, tmp_path)
        finally:
            importer.close()
    finally:
        db.disconnect()
