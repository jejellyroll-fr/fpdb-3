"""Certify native tournament imports against disposable, real SQL engines.

Server tests use disposable GitHub-hosted CI services or an explicitly
requested loopback ``fpdb_cert`` database. They replace tables. Never point
them at an application database.
"""

from __future__ import annotations

import os
import re
from contextlib import closing, nullcontext
from pathlib import Path

import defusedxml.ElementTree as ET
import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from tools.make_demo_db import write_config

ROOT = Path(__file__).resolve().parents[2]
CASES = (
    ("Flop/NLHE-USD-MTT-5r-201112.Sample.xml", "Hero", 8, 11392, "USD", 500, 50, 287),
    ("Stud/7-StudHi-USD-STT-5-201103.txt", "Player11", 5, 1640, "USD", 500, 50, 117),
    ("Flop/NLHE-EUR-SNG-0.50.iPoker.it.txt", "Player3", 1, 80, "EUR", 50, 0, 1),
)


def _server_settings(backend):
    prefix = "FPDB_POSTGRES" if backend == "postgresql" else "FPDB_MYSQL"
    requested = backend in os.environ.get("FPDB_TEST_DATABASES", "").split(",")
    hosted_ci = (os.environ.get("GITHUB_ACTIONS") == "true"
                 and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
                 and os.environ.get("GITHUB_JOB") == "database-integration")
    if hosted_ci:
        # The CI database job runs disposable, loopback service containers.
        host = os.environ.get(f"{prefix}_HOST", "127.0.0.1")
        database = os.environ.get(f"{prefix}_DB", "fpdb")
        user = os.environ.get(f"{prefix}_USER", "fpdb")
        password = os.environ.get(f"{prefix}_PASSWORD", "fpdb")
        port = os.environ.get(f"{prefix}_PORT", "5432" if backend == "postgresql" else "3306")
        valid = host == "127.0.0.1" and database == user == password == "fpdb"
    else:
        host = os.environ.get(f"{prefix}_HOST")
        database = os.environ.get(f"{prefix}_DB")
        user = os.environ.get(f"{prefix}_USER")
        password = os.environ.get(f"{prefix}_PASSWORD")
        port = os.environ.get(f"{prefix}_PORT")
        valid = (os.environ.get("FPDB_WAVE2_SQL_CERT") == "1"
                 and host == "127.0.0.1" and database == "fpdb_cert"
                 and bool(user and password and port))
    if hosted_ci and (not requested or not valid):
        pytest.fail(f"invalid disposable {backend} CI service configuration")
    if not requested or not valid:
        pytest.skip(f"requires an explicitly requested disposable loopback {backend} database")
    return host, database, user, password, int(port)


def _config(tmp_path, backend, cached):
    config = Config(file=str(write_config(tmp_path, ROOT / "HUD_config.xml.example")))
    params = config.get_db_parameters()
    if backend == "sqlite":
        params.update({"db-server": "sqlite", "db-backend": Database.SQLITE,
                       "db-databaseName": str(tmp_path / "cert.sqlite3"), "db-path": ""})
    else:
        host, database, user, password, port = _server_settings(backend)
        params.update({"db-server": backend,
                       "db-backend": Database.PGSQL if backend == "postgresql" else Database.MYSQL_INNODB,
                       "db-host": host, "db-port": port,
                       "db-databaseName": database, "db-name": database, "db-path": "",
                       "db-user": user, "db-password": password})
    config.get_db_parameters = lambda: params
    settings = config.get_import_parameters()
    settings.update({"cacheSessions": cached, "callFpdbHud": False})
    config.get_import_parameters = lambda: settings
    return config


def _import(config, path, expected_conflicts=0, source_declaration=None):
    importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
    importer.setCallHud(False)
    importer.set_progress_callbacks(lambda _total: None, lambda _path, _count: None, lambda: None)
    importer.addImportFile(str(path), "auto", source_declaration=source_declaration)
    try:
        result = importer.runImport()
        assert result[2:5] == (expected_conflicts, 0, 0), result
        conflicts = [issue for issue in importer.import_issues if issue.startswith("[CONFLICT]")]
        assert conflicts == (
            [f"[CONFLICT] {expected_conflicts} hand identities require review"] if expected_conflicts else []
        )
        return result[0], result[1]
    finally:
        importer.close()


def _rows(db, statement, params=()):
    with closing(db.get_cursor()) as cursor:
        cursor.execute(statement.replace("?", db.sql.query["placeholder"]), params)
        return [tuple(row) for row in cursor.fetchall()]


def _check_native_conflicting_games(raw):
    # The export contains two reused gamecodes with different action sequences.
    # Verify the source independently before expecting admission conflicts.
    games = re.findall(rb'(<game\s+gamecode="([^"]+)"[^>]*>.*?</game>)', raw, re.S)
    assert len(games) == 289
    by_id = {}
    for body, code in games:
        game = ET.fromstring(body)
        actions = tuple(
            (round_.get("no"), tuple(tuple(sorted(action.attrib.items())) for action in round_.findall(".//action")))
            for round_ in game.findall(".//round")
        )
        by_id.setdefault(code, []).append(actions)
    repeated = {code: actions for code, actions in by_id.items() if len(actions) > 1}
    assert set(repeated) == {b"3869401800", b"3869456700"}
    assert all(len(actions) == 2 and actions[0] != actions[1] for actions in repeated.values())


def _check_native_source(path, rank, prize, currency, buyin, fee, hands):
    """Independent source evidence, with explicit values rather than parser output."""
    raw = path.read_bytes()
    assert re.search(rb"<place>" + str(rank).encode() + rb"</place>", raw)
    assert re.search(rb"<currency>" + currency.encode() + rb"</currency>", raw)
    expected_prize = {11392: b"$113.92", 1640: b"$16.40", 80: "€0,80".encode()}[prize]
    assert b"<win>" + expected_prize + b"</win>" in raw
    expected_entry = {(500, 50): b"$5+$0.50", (50, 0): "€0,50".encode()}[(buyin, fee)]
    assert b"<buyin>" + expected_entry + b"</buyin>" in raw
    codes = re.findall(rb'<game\s+gamecode="([^"]+)"', raw)
    assert len(set(codes)) == hands
    table_name = re.search(rb"<tablename>([^<]*)</tablename>", raw)[1]
    return int(re.search(rb"\d{9,}", table_name)[0])


def _check_stored_tourney(config, tour_number, hero, rank, prize, currency, buyin, fee, hands, cached):
    db = Database(config)
    try:
        rows = _rows(db,
            "SELECT tp.rank, tp.winnings, tp.winningsCurrency, tt.buyin, tt.fee, tt.currency, "
            "COUNT(DISTINCT h.id) FROM TourneysPlayers tp JOIN Players p ON p.id=tp.playerId "
            "JOIN Tourneys t ON t.id=tp.tourneyId JOIN TourneyTypes tt ON tt.id=t.tourneyTypeId "
            "JOIN Hands h ON h.tourneyId=t.id WHERE p.name=? AND t.siteTourneyNo=? "
            "GROUP BY tp.id, tp.rank, tp.winnings, tp.winningsCurrency, tt.buyin, tt.fee, tt.currency",
            (hero, tour_number))
        assert rows == [(rank, prize, currency, buyin, fee, currency, hands)]
        assert _rows(db, "SELECT COUNT(*) FROM HandsPlayers hp LEFT JOIN Hands h ON h.id=hp.handId "
                         "LEFT JOIN Players p ON p.id=hp.playerId WHERE h.id IS NULL OR p.id IS NULL") == [(0,)]
        assert _rows(db, "SELECT COUNT(*) FROM Hands WHERE tourneyId IS NULL") == [(0,)]
        assert _rows(db, "SELECT COUNT(*) FROM HandsPlayers")[0][0] >= hands * 2
        cache_count = _rows(db, "SELECT COUNT(*) FROM TourneysCache")[0][0]
        assert (cache_count > 0) == cached
    finally:
        db.disconnect()


def _check_rollback(config):
    # A failed transaction cannot leave an extra tournament type behind.
    db = Database(config)
    try:
        before = _rows(db, "SELECT COUNT(*) FROM TourneyTypes")
        with closing(db.get_cursor()) as cursor:
            cursor.execute("INSERT INTO TourneyTypes (siteId, buyin, fee, currency, category, limitType) "
                           "VALUES (2, 12345, 99, 'USD', 'holdem', 'nl')")
            with pytest.raises(Exception, match="(?i)(not null|cannot be null|null value)"):
                cursor.execute("INSERT INTO TourneyTypes (siteId, category, limitType) VALUES (NULL, 'holdem', 'nl')")
        db.rollback(force=True)
        assert _rows(db, "SELECT COUNT(*) FROM TourneyTypes") == before
    finally:
        db.disconnect()
    db = Database(config)
    try:
        assert _rows(db, "SELECT COUNT(*) FROM TourneyTypes") == before
    finally:
        db.disconnect()


def _check_entry_states(config, tmp_path):
    # Synthetic variants of a one-hand native fixture retain a separate
    # tournament and hand identifier for each entry state.
    source = (ROOT / "regression-test-files/tour/iPoker" / CASES[2][0]).read_bytes()
    game_code = re.search(rb'<game\s+gamecode="([^"]+)"', source)[1]
    for index, buyin in enumerate((b"N/A", b"0"), 1):
        raw = source.replace(b"547028881", str(547028881 + index).encode())
        raw = raw.replace(game_code, str(int(game_code) + index * 1000000000).encode())
        raw = raw.replace("<buyin>€0,50</buyin>".encode(), b"<buyin>" + buyin + b"</buyin>")
        path = tmp_path / f"entry-{index}.xml"
        path.write_bytes(raw)
        assert _import(config, path) == (1, 0)
        assert _import(config, path) == (0, 1)
    db = Database(config)
    try:
        rows = _rows(db, "SELECT t.siteTourneyNo, tt.buyin, tt.fee, tt.currency FROM Tourneys t "
                         "JOIN TourneyTypes tt ON tt.id=t.tourneyTypeId "
                         "WHERE t.siteTourneyNo IN (547028881, 547028882, 547028883) ORDER BY t.siteTourneyNo")
        assert rows == [(547028881, 50, 0, "EUR"), (547028882, None, None, "EUR"), (547028883, 0, 0, "FREE")]
    finally:
        db.disconnect()


def certify_native_tournament_sql_roundtrip(tmp_path, monkeypatch, backend, cached):
    config = _config(tmp_path, backend, cached)
    if backend == "postgresql":
        # Database may try libpq defaults for loopback. Pin every attempt.
        host, database, user, password, port = _server_settings(backend)
        for key, value in {"HOST": host, "PORT": str(port), "USER": user,
                           "PASSWORD": password, "DATABASE": database}.items():
            monkeypatch.setenv(f"PG{key}", value)
    if not cached:
        # Disable only the per-file tournament lookup cache. All writes still
        # go through the production importer and schema.
        monkeypatch.setattr(Database, "tourney_lookups_for_file", lambda _db: nullcontext())
    db = Database(config)
    try:
        db.recreate_tables()
    finally:
        db.disconnect()

    for filename, hero, rank, prize, currency, buyin, fee, hands in CASES:
        path = ROOT / "regression-test-files/tour/iPoker" / filename
        tour_number = _check_native_source(path, rank, prize, currency, buyin, fee, hands)
        if hands == 287:
            raw = path.read_bytes()
            _check_native_conflicting_games(raw)
            partial = tmp_path / "partial.xml"
            partial.write_bytes(raw.split(b"</game>", 1)[0] + b"</game></session>")
            assert _import(config, partial) == (1, 0)
        conflicts = 2 if hands == 287 else 0
        stored, duplicates = _import(config, path, expected_conflicts=conflicts)
        assert stored + duplicates == hands
        assert _import(config, path, expected_conflicts=conflicts) == (0, hands)

        # Reconnect independently after each import and check the relational
        # rows, not objects retained by the importer.
        _check_stored_tourney(config, tour_number, hero, rank, prize, currency, buyin, fee, hands, cached)
    _check_entry_states(config, tmp_path)
    _check_rollback(config)
