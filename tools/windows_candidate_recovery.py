"""Exercise a pinned frozen candidate on a disposable SQLite profile.

Only a repository fixture copied to the private work directory is read.
The writer mode is confined to a sacrificial database created by this probe.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess  # nosec B404
import sys
import time
from contextlib import closing
from pathlib import Path

EXPECTED_PROFIT = {"Hero": 0, "Player0": 11850, "Player1": 11850, "Player2": -8000, "Player3": -8000, "Player4": -8000}


def _writer(path: Path, ready: Path) -> int:
    root = Path(os.environ["FPDB_CANDIDATE_RECOVERY_ROOT"]).resolve()
    if path.resolve() != root / "restored.sqlite3" or ready.resolve() != root / "writer-ready" or not path.is_file():
        raise ValueError("writer outside disposable profile")
    with closing(sqlite3.connect(path)) as connection:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("INSERT INTO acceptance_interrupt_probe VALUES (1)")
            ready.write_text("ready", encoding="utf-8")
            time.sleep(120)
    return 0


def _interrupt(path: Path, ready: Path) -> None:
    with closing(sqlite3.connect(path)) as connection:
        with connection:
            connection.execute("CREATE TABLE acceptance_interrupt_probe (value INTEGER)")
    args = [str(path), str(ready)]
    if getattr(sys, "frozen", False):
        command = [sys.executable, "--run-module", "windows_candidate_recovery", "--writer", *args]
    else:
        command = [sys.executable, "-m", "tools.windows_candidate_recovery", "--writer", *args]
    env = {**os.environ, "FPDB_CANDIDATE_RECOVERY_ROOT": str(path.parent.resolve())}
    with subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as process:  # noqa: S603  # nosec B603  # nosemgrep
        try:
            deadline = time.monotonic() + 30
            while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            if not ready.exists():
                raise AssertionError("writer did not reach transaction")
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=15)


def _snapshot(path: Path) -> dict:
    # Compare complete rows of the relevant tables without exporting their contents.
    tables = {
        "Hands": "SELECT * FROM Hands", "HandsPlayers": "SELECT * FROM HandsPlayers",
        "HandsActions": "SELECT * FROM HandsActions", "HandsPots": "SELECT * FROM HandsPots",
        "Players": "SELECT * FROM Players", "TourneyTypes": "SELECT * FROM TourneyTypes",
        "Tourneys": "SELECT * FROM Tourneys", "TourneysPlayers": "SELECT * FROM TourneysPlayers",
        "HudCache": "SELECT * FROM HudCache", "HandBookmarks": "SELECT * FROM HandBookmarks",
        "HandTags": "SELECT * FROM HandTags", "HandBookmarkTags": "SELECT * FROM HandBookmarkTags",
        "PlayerAutoNotes": "SELECT * FROM PlayerAutoNotes",
    }
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as connection:
        if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise AssertionError("integrity check failed")
        present = {row[0].lower(): row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type=?", ("table",)
        )}
        result = {}
        for table, query in tables.items():
            actual = present.get(table.lower())
            if actual:
                rows = connection.execute(query).fetchall()
                result[table] = sorted(rows, key=repr)
        return result


def _check_interrupt(path: Path, *, restored: bool) -> None:
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as connection:
        if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise AssertionError("interrupted database integrity failed")
        present = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='acceptance_interrupt_probe'"
        ).fetchone()
        if restored and present:
            raise AssertionError("restore left the interruption table in place")
        if not restored and (not present or connection.execute(
            "SELECT COUNT(*) FROM acceptance_interrupt_probe"
        ).fetchone() != (0,)):
            raise AssertionError("interrupted transaction was not rolled back")


def _check_hand(config) -> tuple:
    from fpdb_3_legacy.analytics_query import Query, run_query
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Hand import hand_factory
    from fpdb_3_legacy.replay_render import build_replay_model

    db = Database(config)
    try:
        [(hand_id,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        totals = db.connection.execute(
            "SELECT SUM(pot), SUM(collected), SUM(rake) FROM HandsPots WHERE handId=?", (hand_id,)
        ).fetchone()
        if totals != (48000, 47700, 300):
            raise AssertionError("pot totals differ")
        report = run_query(db, Query(metric="total_profit", group_by=("player",)))
        if {row.group["player"]: row.value for row in report.rows} != EXPECTED_PROFIT:
            raise AssertionError("report differs")
        cache = dict(db.connection.execute(
            "SELECT p.name, SUM(hc.totalProfit) FROM HudCache hc JOIN Players p ON p.id=hc.playerId GROUP BY p.name"
        ).fetchall())
        if cache != EXPECTED_PROFIT:
            raise AssertionError("cache differs")
        hand = hand_factory(hand_id, config, db)
        if hand is None:
            raise AssertionError("hand reload failed")
        hand.assembleHand()
        model = build_replay_model(hand, info="")
        streets = tuple(step.action_street for step in model.steps)
        board = tuple((street, tuple(cards)) for street, cards in sorted(hand.board.items()))
        if not {"FLOP", "TURN", "RIVER"} <= set(streets):
            raise AssertionError("replay streets missing")
        if not board or not model.states:
            raise AssertionError("replay board missing")
        actions = tuple((step.action_street, step.actor, step.action) for step in model.steps
                        if step.action_street is not None)
        if not actions:
            raise AssertionError("replay actions missing")
        return totals, streets, board, actions
    finally:
        db.close_connection()


def _annotate(config) -> None:
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository

    db = Database(config)
    try:
        [(hand_id,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        bookmarks = HandBookmarkRepository(db)
        bookmarks.mark(hand_id)
        bookmarks.set_note(hand_id, "Candidate recovery probe")
        bookmarks.set_tags(hand_id, ["Recovery probe"])
    finally:
        db.close_connection()


def _import_fixture(config, local_fixture: Path) -> None:
    from fpdb_3_legacy.Importer import Importer

    for expected in ((1, 0), (0, 1)):
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            if not importer.addImportFile(str(local_fixture), "WinningPoker"):
                raise AssertionError("fixture not accepted")
            result = importer.runImport()
            if result[:2] != expected or result[2:5] != (0, 0, 0):
                raise AssertionError("import counts differ")
        finally:
            importer.close()


def _profile_config(root: Path, database: Path):
    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Database import Database

    config = Config(file=str(root / "HUD_config.xml"))
    params = config.get_db_parameters()
    params.update({"db-server": "sqlite", "db-backend": Database.SQLITE,
                   "db-databaseName": str(database), "db-path": ""})
    config.get_db_parameters = lambda: params
    return config, params


def _create_profile(root: Path, fixture: Path):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.hh_batch.inventory import config_template

    root.mkdir(parents=True, exist_ok=False)
    config_path = root / "HUD_config.xml"
    shutil.copyfile(config_template(), config_path)
    local_fixture = root / "HH20161002 G741631166.txt"
    shutil.copyfile(fixture, local_fixture)
    source_db = root / "source.sqlite3"
    config, params = _profile_config(root, source_db)
    db = Database(config)
    try:
        db.recreate_tables()
    finally:
        db.close_connection()
    return config, params, source_db, local_fixture


def _replay_digest(replay: tuple) -> str:
    return hashlib.sha256(json.dumps(replay, sort_keys=True).encode("utf-8")).hexdigest()


def _restart(root: Path, expected: tuple) -> None:
    if getattr(sys, "frozen", False):
        module_args = ["--run-module", "windows_candidate_recovery", "--reopened"]
    else:
        module_args = ["-m", "tools.windows_candidate_recovery", "--reopened"]
    env = {**os.environ, "FPDB_CANDIDATE_RECOVERY_ROOT": str(root.resolve())}
    command = [sys.executable, *module_args]
    with subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as process:  # noqa: S603  # nosec B603  # nosemgrep
        try:
            returncode = process.wait(timeout=120)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise
    if returncode:
        raise subprocess.CalledProcessError(returncode, command)
    if (root / "reopened-digest").read_text(encoding="utf-8") != _replay_digest(expected):
        raise AssertionError("restarted replay differs")


def _reopened(root: Path) -> int:
    target = root / "restored.sqlite3"
    if not target.is_file() or not (root / "HUD_config.xml").is_file():
        raise ValueError("missing disposable profile")
    config, _params = _profile_config(root, target)
    (root / "reopened-digest").write_text(_replay_digest(_check_hand(config)), encoding="utf-8")
    return 0


def exercise(root: Path, fixture: Path, progress: dict | None = None) -> dict:
    """Import, duplicate, report, replay, interrupt a clone and restore twice."""
    from fpdb_3_legacy.db_backup import backup_database, restore_backup, verify_backup

    progress = progress if progress is not None else {}
    progress["stage"] = "setup"
    config, params, source_db, local_fixture = _create_profile(root, fixture)
    progress["stage"] = "import"
    _import_fixture(config, local_fixture)
    progress["stage"] = "annotations"
    _annotate(config)
    progress["stage"] = "report_replay"
    original_replay = _check_hand(config)
    reference = _snapshot(source_db)
    if not reference.get("HandBookmarks"):
        raise AssertionError("bookmark missing")
    progress["stage"] = "backup"
    backup = backup_database(source_db, root / "backups")
    verified = verify_backup(backup.path)
    if verified.sha256 != backup.sha256:
        raise AssertionError("backup verification failed")
    target = root / "restored.sqlite3"
    restore_backup(backup.path, target)
    progress["stage"] = "interrupted_write"
    _interrupt(target, root / "writer-ready")
    _check_interrupt(target, restored=False)
    progress["stage"] = "double_restore"
    began = time.perf_counter()
    for _ in range(2):
        restore_backup(backup.path, target)
        _check_interrupt(target, restored=True)
        if _snapshot(target) != reference:
            raise AssertionError("restored database differs")
    restore_seconds = round(time.perf_counter() - began, 3)
    params["db-databaseName"] = str(target)
    progress["stage"] = "restored_replay"
    if _check_hand(config) != original_replay:
        raise AssertionError("restored replay differs")
    progress["stage"] = "restart"
    _restart(root, original_replay)
    if _snapshot(source_db) != reference or verify_backup(backup.path).sha256 != backup.sha256:
        raise AssertionError("source or backup changed")
    return {"import": "passed", "duplicate": "passed", "annotations": "passed", "report_cache": "passed", "replay": "passed",
            "interrupted_write": "passed", "double_restore": "passed", "integrity": "passed",
            "restart": "passed", "replay_actions": "passed", "restore_seconds": restore_seconds}


def main() -> int:
    if sys.argv[1:] == ["--reopened"]:
        return _reopened(Path(os.environ["FPDB_CANDIDATE_RECOVERY_ROOT"]))
    if len(sys.argv) == 4 and sys.argv[1] == "--writer":
        return _writer(Path(sys.argv[2]), Path(sys.argv[3]))
    root = Path(os.environ["FPDB_CANDIDATE_RECOVERY_ROOT"])
    fixture = Path(os.environ["FPDB_CANDIDATE_RECOVERY_FIXTURE"])
    result = Path(os.environ["FPDB_CANDIDATE_RECOVERY_RESULT"])
    progress = {}
    try:
        evidence = {"status": "passed", **exercise(root, fixture, progress)}
    except Exception as error:
        evidence = {"status": "failed", "error_type": type(error).__name__, **progress}
        cause = error.__cause__
        if cause is not None:
            evidence["cause_type"] = type(cause).__name__
            evidence["sqlite_error"] = getattr(cause, "sqlite_errorname", None)
            evidence["windows_error"] = getattr(cause, "winerror", None)
    result.write_text(json.dumps(evidence), encoding="utf-8")
    return 0 if evidence["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
