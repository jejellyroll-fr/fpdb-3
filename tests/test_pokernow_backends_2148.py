"""Reload scoped synthetic PokerNow sessions and replay on disposable SQL stores."""

import csv
import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.pokernow_csv import read_pokernow_csv
from fpdb_3_legacy.PokerNowToFpdb import PokerNow
from fpdb_3_legacy.replay_render import build_replay_model
from tests.helpers.analytics_golden import build_config
from tests.test_pokernow_import_2148 import ENTRIES, config_for, import_file, write_csv

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]


@pytest.mark.parametrize("backend", ENGINES)
def test_pokernow_sessions_survive_reconnect_and_replay(tmp_path, backend):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-pokernow-", dir="/tmp"))
            params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        db = Database(config)
        try:
            db.recreate_tables()
            paths = [tmp_path / f"poker_now_log_pgl-session{n}.csv" for n in (1, 2)]
            for path in paths:
                write_csv(path)
            # Incremental imports, followed by a reversed duplicate of each source.
            for path, reverse, expected in (
                (paths[0], False, (1, 0)), (paths[1], False, (1, 0)),
                (paths[1], True, (0, 1)), (paths[0], True, (0, 1)),
            ):
                write_csv(path, reverse=reverse)
                importer = Importer(None, {"testData": False, "threads": 1}, config)
                importer.database.disconnect()
                importer.database = db
                importer.setCallHud(False)
                try:
                    assert importer.addImportFile(str(path), "auto")
                    result = importer.runImport()
                    assert result[:2] == expected
                    assert result[2:5] == (0, 0, 0)
                finally:
                    importer.database = None
                    importer.close()
        finally:
            db.disconnect()
        fresh = Database(config)
        stack.callback(fresh.disconnect)
        cursor = fresh.get_cursor()
        try:
            cursor.execute("SELECT id,siteHandNo FROM Hands ORDER BY id")
            rows = cursor.fetchall()
            assert len(rows) == 2 and rows[0][1] != rows[1][1]
            for hand_id, _ in rows:
                hand = hand_factory(hand_id, config, fresh)
                assert hand.sitename == "PokerNow" and hand.gametype["currency"] == "play"
                hand.calculate_net_collected()
                seats = {player[0]: player[1] for player in hand.players}
                assert hand.net_collected == {seats[1]: -1, seats[2]: 1}
                model = build_replay_model(hand, info="")
                assert [(step.actor, step.action) for step in model.steps if step.kind == "action"] == [
                    (seats[1], "small blind"), (seats[2], "big blind"), (seats[1], "folds"),
                ]
        finally:
            cursor.close()


@pytest.mark.parametrize(
    ("events", "expected"),
    [
        (['"Alpha @ a" folds', 'Uncalled bet of 1 returned to "Beta @ b"',
          '"Beta @ b" collected 2 from pot'], (-1, 1)),
        (['"Alpha @ a" raises to 10 and go all in', '"Beta @ b" raises to 20 and go all in',
          'Uncalled bet of 10 returned to "Beta @ b"', "Flop: [J♥, 6♣, 7♣]",
          "Turn: J♥, 6♣, 7♣ [10♦]", "River: J♥, 6♣, 7♣, 10♦ [A♠]",
          '"Alpha @ a" collected 20 from pot'], (10, -10)),
        (['"Gamma @ c" raises to 10 and go all in', '"Alpha @ a" calls 5 and go all in',
          '"Beta @ b" calls 10 and go all in', "Flop: [J♥, 6♣, 7♣]",
          "Turn: J♥, 6♣, 7♣ [10♦]", "River: J♥, 6♣, 7♣, 10♦ [A♠]",
          '"Beta @ b" collected 10 from pot', '"Alpha @ a" collected 7.5 from pot',
          '"Gamma @ c" collected 7.5 from pot'], (2.5, 0, -2.5)),
    ],
)
def test_pokernow_ledgers_survive_sql_reload(tmp_path, events, expected):
    config = config_for(tmp_path)
    db = Database(config)
    try:
        db.recreate_tables()
        path = tmp_path / "poker_now_log_pgl-scenario.csv"
        opening = list(ENTRIES[:4])
        if len(expected) == 3:
            opening[1] = 'Player stacks: #1 "Alpha @ a" (5) | #2 "Beta @ b" (10) | #3 "Gamma @ c" (10)'
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\r\n")
            writer.writerow(["entry", "at", "order"])
            writer.writerows(
                (entry, "2026-01-15T21:00:00Z", i)
                for i, entry in enumerate([*opening, *events, ENTRIES[-1]])
            )
        assert import_file(config, db, path)[:5] == (1, 0, 0, 0, 0)
        cursor = db.get_cursor()
        try:
            cursor.execute("SELECT id FROM Hands")
            hand = hand_factory(cursor.fetchone()[0], config, db)
            hand.calculate_net_collected()
            seats = {player[0]: player[1] for player in hand.players}
            assert hand.net_collected == {seats[i]: value for i, value in enumerate(expected, 1)}
            assert build_replay_model(hand, info="").states
        finally:
            cursor.close()
    finally:
        db.disconnect()


def test_pokernow_bad_boundaries_and_missing_time_do_not_change_next_hand(tmp_path):
    config = config_for(tmp_path)
    path = tmp_path / "poker_now_log_pgl-boundaries.csv"
    start = ENTRIES[0]
    valid = [start.replace("#1", "#3").replace("hand1", "hand3"), *ENTRIES[1:-1],
             ENTRIES[-1].replace("#1", "#3")]
    unsupported = [start.replace("hand1", "other").replace("No Limit Texas Hold'em", "Pot Limit Omaha"),
                   ENTRIES[1], ENTRIES[-1]]
    entries = [start, ENTRIES[1], start, ENTRIES[1], "-- ending hand #99 --",
               *unsupported, *valid, *valid]
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["entry", "at", "order"])
        writer.writerows((entry, "2026-01-15T21:00:00Z", i) for i, entry in enumerate(entries))
    with path.open(encoding="utf-8", newline="") as stream:
        parsed = read_pokernow_csv(stream)
    assert [hand.number for hand in parsed.hands] == [3]
    assert (parsed.incomplete, parsed.duplicates, parsed.unsupported) == (2, 1, 1)
    db = Database(config)
    try:
        db.recreate_tables()
        result = import_file(config, db, path)
        # A duplicate block within the file is skipped before SQL admission.
        assert result[:5] == (1, 0, 2, 1, 1)
        cursor = db.get_cursor()
        try:
            cursor.execute("SELECT id FROM Hands")
            hand = hand_factory(cursor.fetchone()[0], config, db)
            hand.calculate_net_collected()
            seats = {player[0]: player[1] for player in hand.players}
            assert hand.net_collected == {seats[1]: -1, seats[2]: 1}
        finally:
            cursor.close()
        undated = tmp_path / "poker_now_log_pgl-undated.csv"
        with undated.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["entry"])
            writer.writerows((entry,) for entry in reversed(ENTRIES))
        assert import_file(config, db, undated)[0] == 0
        assert not PokerNow.re_identify.search("entry,value\nordinary,1\n")
    finally:
        db.disconnect()
