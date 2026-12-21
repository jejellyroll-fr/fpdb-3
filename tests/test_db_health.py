"""Diagnosing and recovering a damaged SQLite database, on files that are really damaged (#969).

The fixtures overwrite real pages of a real file, so the errors are SQLite's own and not
a mock's: an index, a derived cache table, a persistent table and the Settings table are
each broken in turn. Whatever is damaged, the original file must come out byte for byte as
it went in, and a recovery may only be called complete when the rows are all there.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import threading
from pathlib import Path

import pytest

from fpdb_3_legacy import db_health
from fpdb_3_legacy.db_health import DiagnosisCancelled, RecoveryError, classify, diagnose, recover, wal_reset_status

PAGE = 4096
HANDS = 500
CACHE_ROWS = 2000


def build(path: Path) -> dict[str, int]:
    """A database shaped like fpdb's: Settings, a persistent table, a derived cache and their indexes."""
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA journal_mode=DELETE")
    connection.execute("CREATE TABLE Settings (version INTEGER)")
    connection.execute("INSERT INTO Settings VALUES (224)")
    connection.execute("CREATE TABLE Hands (id INTEGER PRIMARY KEY AUTOINCREMENT, body TEXT)")
    connection.execute("CREATE TABLE HudCache (id INTEGER PRIMARY KEY, gametypeId INT, playerId INT)")
    connection.execute("CREATE INDEX HudCache_player ON HudCache (gametypeId, playerId)")
    connection.execute("CREATE INDEX Hands_body ON Hands (body)")
    connection.executemany("INSERT INTO Hands (body) VALUES (?)", [(f"hand {n} " + "x" * 200,) for n in range(HANDS)])
    connection.executemany(
        "INSERT INTO HudCache (gametypeId, playerId) VALUES (?, ?)", [(n % 7, n) for n in range(CACHE_ROWS)]
    )
    connection.commit()
    roots = dict(connection.execute("SELECT name, rootpage FROM sqlite_master WHERE type IN ('table', 'index')"))
    connection.close()
    return roots


def damage(path: Path, page: int) -> None:
    with path.open("r+b") as handle:
        handle.seek(PAGE * (page - 1))
        handle.write(b"\xff" * PAGE)


def leaf_page(path: Path, table: str) -> int:
    connection = sqlite3.connect(path)
    try:
        rows = connection.execute(
            "SELECT pageno FROM dbstat WHERE name = ? AND pagetype = 'leaf' ORDER BY pageno", (table,)
        ).fetchall()
    except sqlite3.OperationalError:
        pytest.skip("this SQLite has no dbstat table")
    finally:
        connection.close()
    return rows[len(rows) // 2][0]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def counts(path: Path) -> dict[str, int]:
    connection = sqlite3.connect(path)
    try:
        return {
            "Hands": connection.execute("SELECT count(*) FROM Hands").fetchone()[0],
            "HudCache": connection.execute("SELECT count(*) FROM HudCache").fetchone()[0],
        }
    finally:
        connection.close()


@pytest.fixture(scope="module")
def pristine(tmp_path_factory) -> tuple[Path, dict[str, int]]:
    directory = tmp_path_factory.mktemp("health")
    path = directory / "fpdb.db"
    return path, build(path)


@pytest.fixture
def healthy(pristine, tmp_path) -> Path:
    path, _roots = pristine
    copy = tmp_path / "fpdb.db"
    shutil.copy(path, copy)
    return copy


def damaged(pristine, tmp_path, page_of) -> Path:
    path, roots = pristine
    copy = tmp_path / "fpdb.db"
    shutil.copy(path, copy)
    damage(copy, page_of(copy, roots))
    return copy


# --- diagnosis ---------------------------------------------------------------------------


def test_a_healthy_database_has_no_damage(healthy) -> None:
    report = diagnose(healthy)

    assert report["integrity"]["ok"] is True
    assert report["integrity"]["scope"] == "none"
    assert report["hand_count"] == HANDS
    assert report["schema_version"] == 224


def test_an_integrity_scan_can_be_cancelled_without_changing_its_connection() -> None:
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE Hands (id INTEGER PRIMARY KEY, body TEXT)")
    cancelled = threading.Event()
    cancelled.set()

    with pytest.raises(DiagnosisCancelled):
        db_health.integrity_report(connection, cancelled=cancelled)

    assert connection.execute("SELECT count(*) FROM Hands").fetchone() == (0,)
    connection.close()


def test_the_report_holds_the_environment_and_no_private_path(healthy) -> None:
    report = diagnose(healthy)

    runtime = report["runtime"]
    assert runtime["sqlite_version"] == sqlite3.sqlite_version
    assert runtime["sqlite_source_id"]
    assert isinstance(runtime["sqlite_compile_options"], list)
    assert runtime["wal_reset_bug"] in {"fixed", "affected-unless-backported"}
    assert report["connection"]["page_size"] == PAGE
    assert report["files"]["db_bytes"] == healthy.stat().st_size
    assert report["database"] == "fpdb.db"
    assert str(healthy.parent) not in json.dumps(report, default=str)


def test_a_database_whose_commits_are_in_the_wal_is_diagnosed_with_them(tmp_path) -> None:
    path = tmp_path / "fpdb.db"
    connection = sqlite3.connect(path, isolation_level=None)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA wal_autocheckpoint=0")
    connection.execute("CREATE TABLE Hands (id INTEGER PRIMARY KEY, body TEXT)")
    connection.execute("CREATE TABLE Settings (version INTEGER)")
    connection.execute("INSERT INTO Hands (body) VALUES ('a'), ('b')")
    try:
        report = diagnose(path)
    finally:
        connection.close()

    assert report["hand_count"] == 2
    assert report["files"]["wal_bytes"]


def test_a_live_database_uses_a_consistent_snapshot_including_wal_commits(tmp_path) -> None:
    path = tmp_path / "fpdb.db"
    connection = sqlite3.connect(path, isolation_level=None)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA wal_autocheckpoint=0")
    connection.execute("CREATE TABLE Hands (id INTEGER PRIMARY KEY, body TEXT)")
    connection.execute("CREATE TABLE Settings (version INTEGER)")
    connection.execute("INSERT INTO Hands (body) VALUES ('a'), ('b')")
    try:
        report = diagnose(path, consistent_snapshot=True)
    finally:
        connection.close()

    assert report["copy_method"] == "sqlite-backup"
    assert report["hand_count"] == 2


def test_cancelling_a_working_copy_stops_diagnosis(healthy) -> None:
    cancelled = threading.Event()
    cancelled.set()

    with pytest.raises(DiagnosisCancelled):
        diagnose(healthy, consistent_snapshot=True, cancelled=cancelled)


def test_cancellation_after_integrity_check_does_not_return_a_completed_report(healthy, monkeypatch) -> None:
    cancelled = threading.Event()
    original_count = db_health._count

    def cancel_after_first_count(connection: sqlite3.Connection, query: str) -> int | str:
        result = original_count(connection, query)
        cancelled.set()
        return result

    monkeypatch.setattr(db_health, "_count", cancel_after_first_count)
    with pytest.raises(DiagnosisCancelled):
        diagnose(healthy, cancelled=cancelled, consistent_snapshot=True)


def test_damage_to_an_index_is_localised_to_that_index(pristine, tmp_path) -> None:
    path = damaged(pristine, tmp_path, lambda _p, roots: roots["HudCache_player"])

    report = diagnose(path)["integrity"]

    assert report["ok"] is False
    assert report["scope"] == "index-only"
    assert [d["object"] for d in report["damaged_objects"]] == ["HudCache_player"]


def test_damage_to_a_derived_table_is_called_derived(pristine, tmp_path) -> None:
    path = damaged(pristine, tmp_path, lambda _p, roots: roots["HudCache"])

    report = diagnose(path)["integrity"]

    assert report["scope"] == "derived-only"
    assert {d["object"] for d in report["damaged_objects"]} == {"HudCache"}


def test_damage_to_a_persistent_table_is_called_persistent(pristine, tmp_path) -> None:
    path = damaged(pristine, tmp_path, lambda p, _roots: leaf_page(p, "Hands"))

    assert diagnose(path)["integrity"]["scope"] == "persistent"


def test_the_classification_rules() -> None:
    table = {"kind": "table", "table": "Hands", "object": "Hands"}
    cache = {"kind": "table", "table": "HudCache", "object": "HudCache"}
    index = {"kind": "index", "table": "Hands", "object": "Hands_body"}

    assert classify([]) == "none"
    assert classify([index]) == "index-only"
    assert classify([cache, index]) == "derived-only"
    assert classify([cache, table]) == "persistent"
    assert classify([index], schema_readable=False) == "unknown"


def test_the_wal_reset_bug_versions_follow_the_sqlite_documentation() -> None:
    assert wal_reset_status((3, 51, 3)) == "fixed"
    assert wal_reset_status((3, 54, 1)) == "fixed"
    assert wal_reset_status((3, 51, 2)) == "affected-unless-backported"
    assert wal_reset_status((3, 50, 7)) == "fixed"  # the backport
    assert wal_reset_status((3, 50, 6)) == "affected-unless-backported"
    assert wal_reset_status((3, 44, 6)) == "fixed"  # the backport
    assert wal_reset_status((3, 44, 5)) == "affected-unless-backported"
    assert wal_reset_status((3, 45, 0)) == "affected-unless-backported"  # no backport for 3.45


@pytest.mark.parametrize(
    ("path", "category"),
    [
        ("/Users/someone/Library/Mobile Documents/com~apple~CloudDocs/fpdb.db", "sync-client:icloud"),
        ("C:\\Users\\someone\\Dropbox\\fpdb\\fpdb.db", "sync-client:dropbox"),
        ("/home/someone/OneDrive/fpdb.db", "sync-client:onedrive"),
        ("//server/share/fpdb.db", "network"),
        # without a drive letter Windows reads the path on the current (local) drive
        ("/home/someone/.fpdb/fpdb.db", "fixed" if db_health.os.name == "nt" else "unknown"),
    ],
)
def test_the_location_names_a_sync_client_or_a_network_share(path, category) -> None:
    assert db_health.path_category(path)["category"] == category


def test_a_drive_letter_alone_says_nothing_about_the_storage() -> None:
    location = db_health.path_category("D:\\fpdb\\fpdb.db" if db_health.os.name != "nt" else "/nonexistent/fpdb.db")
    assert location["wal_supported"] is None or location["category"] != "unknown"


# --- recovery ----------------------------------------------------------------------------


def run_recovery(path: Path, tmp_path: Path, name: str = "recovered.db") -> tuple[dict, Path]:
    before = digest(path)
    out = tmp_path / name
    report = recover(path, out)
    assert digest(path) == before, "the original must never be modified"
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".") or "fpdb-recover" in p.name], "no scratch left"
    return report, out


def test_nothing_is_written_for_a_healthy_database(healthy, tmp_path) -> None:
    report, out = run_recovery(healthy, tmp_path)

    assert report["status"] == "nothing-to-recover"
    assert not out.exists()


def test_a_damaged_index_is_recovered_completely(pristine, tmp_path) -> None:
    path = damaged(pristine, tmp_path, lambda _p, roots: roots["HudCache_player"])

    report, out = run_recovery(path, tmp_path)

    assert report["status"] == "complete"
    assert report["new_database_integrity"] == "ok"
    assert counts(out) == {"Hands": HANDS, "HudCache": CACHE_ROWS} or report["needs_cache_rebuild"]
    assert counts(out)["Hands"] == HANDS
    assert diagnose(out)["integrity"]["scope"] == "none"


def test_a_damaged_derived_table_is_recovered_with_empty_caches(pristine, tmp_path) -> None:
    path = damaged(pristine, tmp_path, lambda _p, roots: roots["HudCache"])

    report, out = run_recovery(path, tmp_path)

    assert report["status"] == "complete"
    assert report["needs_cache_rebuild"] is True
    assert report["empty_cache_tables"] == ["HudCache"]
    assert counts(out) == {"Hands": HANDS, "HudCache": 0}
    connection = sqlite3.connect(out)
    try:
        assert connection.execute("SELECT version FROM Settings").fetchone()[0] == 224
        assert connection.execute("SELECT max(id), min(id) FROM Hands").fetchone() == (HANDS, 1), "every id is kept"
        names = {r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
        assert {"HudCache_player", "Hands_body"} <= names
        connection.execute("INSERT INTO Hands (body) VALUES ('next')")
        assert connection.execute("SELECT max(id) FROM Hands").fetchone()[0] == HANDS + 1, "AUTOINCREMENT carried over"
    finally:
        connection.close()


def test_a_damaged_persistent_table_is_never_called_complete(pristine, tmp_path) -> None:
    path = damaged(pristine, tmp_path, lambda p, _roots: leaf_page(p, "Hands"))

    report, out = run_recovery(path, tmp_path)

    assert report["status"] == "partial"
    assert report["scope"] == "persistent"
    assert "PARTIAL" in report["caveat"]
    assert report["new_database_integrity"] == "ok", "an integrity_check of ok must not be taken for success"
    survivors = counts(out)["Hands"]
    assert 0 < survivors < HANDS, "the rows that could be read are kept, the others are reported"
    assert report["unreadable_rowids"] >= HANDS - survivors


def test_an_unreadable_settings_table_is_reported_not_hidden(pristine, tmp_path) -> None:
    path = damaged(pristine, tmp_path, lambda _p, roots: roots["Settings"])

    report, out = run_recovery(path, tmp_path)

    assert report["status"] == "partial"
    assert "Settings" in report["unreadable_tables"]
    assert counts(out)["Hands"] == HANDS


def test_recovery_is_repeatable(pristine, tmp_path) -> None:
    path = damaged(pristine, tmp_path, lambda _p, roots: roots["HudCache"])

    first, first_out = run_recovery(path, tmp_path, "first.db")
    second, second_out = run_recovery(path, tmp_path, "second.db")

    assert first["status"] == second["status"] == "complete"
    assert counts(first_out) == counts(second_out)


def test_a_file_named_like_the_old_scratch_name_is_left_alone(pristine, tmp_path) -> None:
    path = damaged(pristine, tmp_path, lambda _p, roots: roots["HudCache"])
    bystander = tmp_path / ".out.db.partial"
    bystander.write_bytes(b"somebody else's file")

    recover(path, tmp_path / "out.db")

    assert bystander.read_bytes() == b"somebody else's file"


def test_recovery_never_overwrites_an_existing_file(pristine, tmp_path) -> None:
    path = damaged(pristine, tmp_path, lambda _p, roots: roots["HudCache"])
    existing = tmp_path / "precious.db"
    existing.write_bytes(b"do not touch")

    with pytest.raises(RecoveryError, match="already exists"):
        recover(path, existing)
    with pytest.raises(RecoveryError, match="may not be"):
        recover(path, path)

    assert existing.read_bytes() == b"do not touch"


def test_a_file_that_is_not_a_database_fails_cleanly(tmp_path) -> None:
    junk = tmp_path / "junk.db"
    junk.write_bytes(b"not a database" * 500)

    report, out = run_recovery(junk, tmp_path)

    assert report["status"] == "failed"
    assert not out.exists()
    assert report["original_modified"] is False


def test_the_command_line_diagnoses_and_recovers(pristine, tmp_path, capsys) -> None:
    path = damaged(pristine, tmp_path, lambda _p, roots: roots["HudCache"])
    report_file = tmp_path / "report.json"
    out = tmp_path / "recovered.db"

    assert db_health.main(["diagnose", str(path), "--json", str(report_file)]) == 2
    assert json.loads(report_file.read_text())["integrity"]["scope"] == "derived-only"
    assert db_health.main(["recover", str(path), str(out)]) == 0
    assert not out.exists(), "without --yes only the diagnosis is shown"
    assert db_health.main(["recover", str(path), str(out), "--yes"]) == 0
    assert out.exists()
    assert json.loads(Path(str(out) + ".report.json").read_text())["status"] == "complete"
    capsys.readouterr()
    assert db_health.main(["diagnose", str(tmp_path / "missing.db")]) == 1


def test_a_damaged_cache_of_the_real_fpdb_schema_is_recovered(tmp_path) -> None:
    """The real schema: dozens of tables and indexes, AUTOINCREMENT ids, Settings and the default sites."""
    from fpdb_3_legacy.Database import Database
    from tests.helpers import analytics_golden as golden

    database = Database(golden.build_config(tmp_path))
    database.recreate_tables()
    database.connection.commit()
    path = Path(database.db_path)
    database.connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    database.connection.close()
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA journal_mode=DELETE")
    connection.commit()
    sites = connection.execute("SELECT count(*) FROM Sites").fetchone()[0]
    root = connection.execute("SELECT rootpage FROM sqlite_master WHERE name = 'HudCache'").fetchone()[0]
    page_size = connection.execute("PRAGMA page_size").fetchone()[0]
    connection.close()
    with path.open("r+b") as handle:
        handle.seek(page_size * (root - 1))
        handle.write(b"\xff" * page_size)
    out = tmp_path / "recovered.db"

    report = recover(path, out)

    assert report["scope"] == "derived-only"
    assert report["status"] == "complete"
    assert "HudCache" in report["empty_cache_tables"]
    recovered = sqlite3.connect(out)
    try:
        assert recovered.execute("SELECT count(*) FROM Sites").fetchone()[0] == sites
        assert recovered.execute("SELECT version FROM Settings").fetchone()[0] > 0
        assert recovered.execute("SELECT count(*) FROM HudCache").fetchone()[0] == 0
    finally:
        recovered.close()
