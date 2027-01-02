"""Exercise the selected decision and explicit save on a real offscreen Replayer."""

import json
import os
import tempfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy import plo4_scenario_dialog as dialog
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.hand_bookmarks import REVIEW_REVIEWED
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.plo4_closing_prefix import extract_closing_prefix
from fpdb_3_legacy.plo4_scenario_review import canonical_digest
from tests.helpers import analytics_golden as golden
from tests.test_plo4_closing_prefix_1282 import FIXTURES, KEY
from tests.test_plo4_scenario_native_1692 import evaluate_bundle
from tests.test_plo4_scenario_review_1692 import bundle_for
from tools.wave9_database_parity import _server

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def _engines(value):
    names = [name.strip() for name in value.split(",") if name.strip()]
    if any(name not in {"postgresql", "mariadb", "mysql"} for name in names) or len(set(names)) != len(names):
        raise pytest.UsageError("FPDB_1692_TEST_ENGINES must contain unique postgresql, mariadb or mysql names")
    return names


@pytest.fixture(params=["sqlite", *_engines(os.environ.get("FPDB_1692_TEST_ENGINES", ""))])
def review_database(request, tmp_path):
    config = golden.build_config(tmp_path, config_file=Path(__file__).resolve().parents[2] / "HUD_config.xml.example")
    with ExitStack() as stack:
        if request.param != "sqlite":
            if os.name != "posix" or (hasattr(os, "geteuid") and os.geteuid() == 0):
                pytest.skip("Disposable SQL servers require a non-root POSIX account")
            directory = stack.enter_context(tempfile.TemporaryDirectory(
                prefix="fpdb-1692-", dir="/tmp" if os.name == "posix" else None,
            ))
            params = stack.enter_context(_server(request.param, Path(directory), os.environ.get("FPDB_1692_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        database = Database(config)
        stack.callback(database.disconnect)
        database.recreate_tables()
        importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
        importer.database = database
        stack.callback(importer.close)
        yield config, database, importer


def test_real_replayer_saves_only_after_confirmation(qtbot, review_database, tmp_path, monkeypatch):
    legacy_config, fresh_db, importer = review_database
    source = FIXTURES / "review/plo4_closing_1282.txt"
    importer.addImportFile(str(source), "PokerStars")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    hand_id = cursor.fetchone()[0]
    cursor.close()
    replay = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), [hand_id], db=fresh_db)
    qtbot.addWidget(replay)
    replay.play_hand(0)
    assert replay.scenarioButton.isEnabled()
    repo = replay.review_pane.repo
    repo.mark(hand_id)
    repo.set_note_and_status(hand_id, "Existing note", REVIEW_REVIEWED)
    repo.set_tags(hand_id, ["Study"])
    public = extract_closing_prefix(replay.shared_hand, hero=replay.Heroes, key=KEY).public
    bundle, key = tmp_path / "bundle.json", tmp_path / "key"
    bundle.write_text(json.dumps(bundle_for(public)))
    key.write_bytes(KEY)
    paths = iter((str(bundle), str(key)))
    monkeypatch.setattr(dialog.QFileDialog, "getOpenFileName", lambda *_a: (next(paths), ""))
    monkeypatch.setattr(dialog.QMessageBox, "exec", lambda _self: dialog.QMessageBox.StandardButton.No)
    dialog.review_scenario(replay)
    assert repo.get(hand_id).note == "Existing note"
    paths = iter((str(bundle), str(key)))
    monkeypatch.setattr(dialog.QMessageBox, "exec", lambda _self: dialog.QMessageBox.StandardButton.Yes)
    dialog.review_scenario(replay)
    bookmark = replay.review_pane.repo.get(hand_id)
    assert bookmark is not None
    assert "conditional model scenario" in bookmark.note
    assert bookmark.note.startswith("Existing note\n\n")
    assert bookmark.review_status == REVIEW_REVIEWED
    assert bookmark.tags == ("Study",)
    assert replay.replay_context().next_action.actor == replay.Heroes
    assert replay.replay_context().next_action.street == "FLOP"


def test_review_backend_names_are_validated():
    assert _engines(" postgresql, mysql ") == ["postgresql", "mysql"]
    for invalid in ("myql", "mysql,mysql"):
        with pytest.raises(pytest.UsageError):
            _engines(invalid)


def test_synthetic_scenarios_preview_both_signs_and_refuse_changed_bundle(  # noqa: PLR0915
    qtbot, review_database, tmp_path, monkeypatch,
):
    config, database, importer = review_database
    importer.addImportFile(str(FIXTURES / "review/plo4_closing_1282.txt"), "PokerStars")
    assert importer.runImport()[0] == 1
    cursor = database.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    cursor.close()
    replay = GuiReplayer(config, database.sql, MagicMock(), [hand_id], db=database)
    qtbot.addWidget(replay)
    replay.show()
    replay.play_hand(0)
    repo = replay.review_pane.repo
    repo.mark(hand_id)
    repo.set_note_and_status(hand_id, "Existing note", REVIEW_REVIEWED)
    repo.set_tags(hand_id, ["Study"])
    public = extract_closing_prefix(replay.shared_hand, hero=replay.Heroes, key=KEY).public
    bundle, key = tmp_path / "bundle.json", tmp_path / "key"
    key.write_bytes(KEY)
    warnings, previews = [], []
    monkeypatch.setattr(dialog.QMessageBox, "warning", lambda *_args: warnings.append(True))

    for sign in (1, -1):
        document = bundle_for(public)
        if sign < 0:
            document["model"]["revision"] = "synthetic/negative"
            document["model"]["joint_deals"][0]["live"][1] = "KcKdAdTd"
            digest = canonical_digest(document["model"])
            document["trace"]["model_sha256"] = digest
            document["trace"]["model_revision"] = "synthetic/negative"
            document["result"]["model_sha256"] = digest
            document["result"]["local_result"].update(actor_equity=0.1, call_ev_bb=-7.22)
        bundle.write_text(json.dumps(document))
        paths = iter((str(bundle), str(key)))
        monkeypatch.setattr(dialog.QFileDialog, "getOpenFileName", lambda *_a, paths=paths: (next(paths), ""))

        def respond(sign=sign):
            box = QApplication.activeModalWidget()
            if not isinstance(box, dialog.QMessageBox):
                warnings.append(True)
                return
            previews.append(box.text())
            if sign < 0:
                document = json.loads(bundle.read_text())
                document["trace"]["status"] = "abstained"
                bundle.write_text(json.dumps(document))
            box.button(dialog.QMessageBox.StandardButton.Yes if sign < 0 else dialog.QMessageBox.StandardButton.No).click()

        watchdog = QTimer()
        watchdog.setSingleShot(True)
        watchdog.timeout.connect(lambda: QApplication.activeModalWidget().reject() if QApplication.activeModalWidget() else None)
        watchdog.start(10000)
        QTimer.singleShot(0, respond)
        try:
            dialog.review_scenario(replay)
        finally:
            watchdog.stop()
        assert repo.get(hand_id).note == "Existing note"
    assert len(previews) == 2
    assert "Incremental call vs fold: +" in previews[0]
    assert "Incremental call vs fold: -" in previews[1]
    assert warnings == [True]
    assert repo.get(hand_id).review_status == REVIEW_REVIEWED
    assert repo.get(hand_id).tags == ("Study",)


def test_native_scenarios_preview_opposite_values_before_saving(  # noqa: PLR0915 - complete review lifecycle
    qtbot, review_database, tmp_path, monkeypatch,
):
    root = os.environ.get("FPDB_1692_POKER_EVAL_ROOT")
    binary = os.environ.get("FPDB_1692_POKER_EVAL_BINARY")
    if not root or not binary:
        pytest.skip("Set the local poker-eval checkout and evaluator binary paths")
    config, database, importer = review_database
    importer.addImportFile(str(FIXTURES / "review/plo4_closing_1282.txt"), "PokerStars")
    assert importer.runImport()[0] == 1
    cursor = database.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    cursor.close()
    replay = GuiReplayer(config, database.sql, MagicMock(), [hand_id], db=database)
    qtbot.addWidget(replay)
    replay.show()
    replay.play_hand(0)
    repo = replay.review_pane.repo
    repo.mark(hand_id)
    repo.set_note_and_status(hand_id, "Existing note", REVIEW_REVIEWED)
    repo.set_tags(hand_id, ["Study"])
    public = extract_closing_prefix(replay.shared_hand, hero=replay.Heroes, key=KEY).public
    key = tmp_path / "key"
    key.write_bytes(KEY)
    warnings = []
    monkeypatch.setattr(dialog.QMessageBox, "warning", lambda *_args: warnings.append(True))
    previews = []
    for index, (opponent, answer) in enumerate((("2d3d4s5s", False), ("KcKdAdTd", True))):
        folder = tmp_path / str(index)
        folder.mkdir()
        bundle = evaluate_bundle(public, opponent, folder, root, binary)
        paths = iter((str(bundle), str(key)))
        monkeypatch.setattr(dialog.QFileDialog, "getOpenFileName", lambda *_args, paths=paths: (next(paths), ""))

        def respond(answer=answer, folder=folder):
            box = QApplication.activeModalWidget()
            if not isinstance(box, dialog.QMessageBox):
                warnings.append(True)
                return
            previews.append(box.text())
            box.grab().save(str(folder / "preview.png"))
            box.button(dialog.QMessageBox.StandardButton.Yes if answer else dialog.QMessageBox.StandardButton.No).click()

        watchdog = QTimer()
        watchdog.setSingleShot(True)
        watchdog.timeout.connect(lambda: QApplication.activeModalWidget().reject() if QApplication.activeModalWidget() else None)
        watchdog.start(10000)
        QTimer.singleShot(0, respond)
        try:
            dialog.review_scenario(replay)
        finally:
            watchdog.stop()
        assert not warnings
        assert len(previews) == index + 1
        assert ("Incremental call vs fold: +" if index == 0 else "Incremental call vs fold: -") in previews[-1]
        model = json.loads(bundle.read_text())["model"]
        digest = canonical_digest(model)
        assert model["revision"] in previews[-1] and digest in previews[-1]
        bookmark = repo.get(hand_id)
        assert bookmark.review_status == REVIEW_REVIEWED and bookmark.tags == ("Study",)
        if index == 0:
            assert bookmark.note == "Existing note"
        else:
            assert bookmark.note.startswith("Existing note\n\n") and "conditional model scenario" in bookmark.note
            assert model["revision"] in bookmark.note and digest in bookmark.note

    bundle_data = json.loads(bundle.read_text())
    bundle_data["trace"]["status"] = "abstained"
    bundle.write_text(json.dumps(bundle_data))
    paths = iter((str(bundle), str(key)))
    monkeypatch.setattr(dialog.QFileDialog, "getOpenFileName", lambda *_args, paths=paths: (next(paths), ""))
    before = repo.get(hand_id).note
    dialog.review_scenario(replay)
    assert warnings == [True] and repo.get(hand_id).note == before
    assert len(previews) == 2


def test_confirmed_finding_refuses_a_stale_note_on_another_connection(review_database):
    from fpdb_3_legacy.hand_bookmarks import BookmarkError, HandBookmarkRepository

    config, database, importer = review_database
    importer.addImportFile(str(FIXTURES / "review/plo4_closing_1282.txt"), "PokerStars")
    assert importer.runImport()[0] == 1
    cursor = database.get_cursor()
    try:
        cursor.execute("SELECT id FROM Hands")
        (hand_id,) = cursor.fetchone()
    finally:
        cursor.close()
    first = HandBookmarkRepository(database)
    first.mark(hand_id)
    first.set_note_and_status(hand_id, "Original note", REVIEW_REVIEWED)
    first.set_tags(hand_id, ["Study"])
    other_db = Database(config)
    try:
        other = HandBookmarkRepository(other_db)
        expected = other.get(hand_id).note
        first.set_note(hand_id, "Edited elsewhere")
        with pytest.raises(BookmarkError, match="changed"):
            other.append_note_if_unchanged(hand_id, expected, "Stale finding")
        saved = first.get(hand_id)
        assert saved.note == "Edited elsewhere"
        assert saved.review_status == REVIEW_REVIEWED
        assert saved.tags == ("Study",)
    finally:
        other_db.disconnect()
