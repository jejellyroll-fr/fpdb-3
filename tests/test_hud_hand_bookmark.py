"""Bookmark the last completed hand of a HUD table (#973, #975)."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from fpdb_3_legacy import hud_hand_bookmark as hhb
from fpdb_3_legacy import hud_room_policy
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository
from fpdb_3_legacy.hud_hand_bookmark import BookmarkResult, HudBookmarkTarget
from fpdb_3_legacy.Importer import Importer

REPO = Path(__file__).resolve().parent.parent
CASH_FILE = REPO / "regression-test-files/cash/Stars/Flop/NLHE-6max-EUR-0.05-0.10-200911.txt"


@pytest.fixture
def config(tmp_path: Path):
    shutil.copyfile(REPO / "HUD_config.xml", tmp_path / "HUD_config.xml")
    cfg = Config(file=str(tmp_path / "HUD_config.xml"))
    params = cfg.get_db_parameters()
    params.update(
        {
            "db-server": "sqlite",
            "db-backend": 4,
            "db-databaseName": str(tmp_path / "hud_bookmarks.sqlite3"),
            "db-path": "",
        }
    )
    cfg.get_db_parameters = lambda: params
    schema = Database(cfg)
    schema.recreate_tables()
    schema.close_connection()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=cfg, sql=None)
    importer.setCallHud(False)
    importer.addImportFile(str(CASH_FILE), "auto")
    importer.runImport()
    importer.close()
    return cfg


@pytest.fixture
def db(config):
    database = Database(config)
    yield database
    database.close_connection()


def _hand_ids(db: Database) -> list[int]:
    cursor = db.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY id")
    return [int(r[0]) for r in cursor.fetchall()]


def _counts(db: Database) -> tuple[int, ...]:
    cursor = db.get_cursor()
    out = []
    for statement in (
        "SELECT COUNT(*) FROM Hands",
        "SELECT COUNT(*) FROM HudCache",
        "SELECT COUNT(*) FROM HandsPlayers",
    ):
        cursor.execute(statement)
        out.append(int(cursor.fetchone()[0]))
    return tuple(out)


def test_capture_reads_only_the_clicked_tables_hand() -> None:
    hands = {"table A": "11", "table B": "22"}
    target = hhb.capture_target(hands, "table A", "PokerStars")
    assert target == HudBookmarkTarget("table A", 11, "PokerStars")
    hands["table A"] = "33"  # the next hand arrives while the write is queued
    assert target.hand_id == 11


@pytest.mark.parametrize("value", [None, "", "abc", "0", "-4", True])
def test_capture_without_a_completed_hand_says_so(value) -> None:
    outcome = hhb.capture_target({"t": value} if value is not None else {}, "t", "PokerStars")
    assert isinstance(outcome, hhb.HudBookmarkOutcome)
    assert outcome.result is BookmarkResult.NO_HAND
    assert not outcome.succeeded


def test_a_room_can_rule_the_live_control_out(monkeypatch) -> None:
    assert hhb.unavailable_reason("PokerStars") is None
    monkeypatch.setitem(hud_room_policy.NO_LIVE_BOOKMARK, "pokerstars", "not here")
    outcome = hhb.capture_target({"t": "5"}, "t", "PokerStars.FR")
    assert isinstance(outcome, hhb.HudBookmarkOutcome)
    assert outcome.result is BookmarkResult.NOT_AVAILABLE
    assert outcome.detail == "not here"


def test_marking_the_captured_hand_is_idempotent_and_touches_nothing_else(db: Database) -> None:
    first, second = _hand_ids(db)[:2]
    before = _counts(db)

    one = hhb.mark_target(db, HudBookmarkTarget("t", first, "PokerStars"))
    again = hhb.mark_target(db, HudBookmarkTarget("t", first, "PokerStars"))

    assert one.result is BookmarkResult.MARKED and one.succeeded
    assert again.result is BookmarkResult.ALREADY_MARKED and again.succeeded
    repo = HandBookmarkRepository(db)
    assert repo.is_marked(first) and not repo.is_marked(second)
    assert _counts(db) == before


def test_a_hand_that_is_not_stored_is_never_bookmarked(db: Database) -> None:
    missing = max(_hand_ids(db)) + 1000
    outcome = hhb.mark_target(db, HudBookmarkTarget("t", missing, "PokerStars"))
    assert outcome.result is BookmarkResult.NOT_STORED
    assert not outcome.succeeded
    assert not HandBookmarkRepository(db).is_marked(missing)


def test_a_database_failure_reads_as_not_saved(db: Database, monkeypatch) -> None:
    def broken(self, hand_id, *, source="manual"):
        raise RuntimeError("disk full")

    monkeypatch.setattr(HandBookmarkRepository, "mark", broken)
    outcome = hhb.mark_target(db, HudBookmarkTarget("t", _hand_ids(db)[0], "PokerStars"))
    assert outcome.result is BookmarkResult.FAILED
    assert not outcome.succeeded


@pytest.mark.qt
def test_the_worker_marks_with_its_own_connection(config, db: Database) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication

    from fpdb_3_legacy.hud_bookmark_worker import start_bookmark

    app = QApplication.instance() or QApplication([])
    hand = _hand_ids(db)[0]
    got: list[hhb.HudBookmarkOutcome] = []
    loop = QEventLoop()

    def done(outcome) -> None:
        got.append(outcome)
        loop.quit()

    worker = start_bookmark(config, HudBookmarkTarget("t", hand, "PokerStars"), done)
    QTimer.singleShot(20000, loop.quit)
    loop.exec()
    worker.wait(5000)
    app.processEvents()

    assert [o.result for o in got] == [BookmarkResult.MARKED]
    assert HandBookmarkRepository(db).is_marked(hand)
