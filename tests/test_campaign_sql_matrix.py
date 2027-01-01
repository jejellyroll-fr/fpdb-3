"""Opt-in real-engine checks for the campaign's five additional scenarios.

FPDB_CERT_ENGINES selects disposable servers started by wave9_database_parity.
Each test checks the connection used by the application before exercising it.
"""

import os
import re
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from tests import test_study_provenance_2164 as study
from tests import test_wpn_play_currency_2208 as wpn

ENGINES = tuple(filter(None, os.environ.get("FPDB_CERT_ENGINES", "").split(",")))
if set(ENGINES) - {"sqlite", "postgresql", "mariadb", "mysql"}:
    raise ValueError("Unsupported FPDB_CERT_ENGINES")


@pytest.fixture(params=ENGINES or ("sqlite",))
def certified_db(request, legacy_config):
    from fpdb_3_legacy.Database import Database
    from tools.wave9_database_parity import _server

    engine = request.param
    with ExitStack() as stack:
        directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-cert-", dir="/tmp"))
        parameters = stack.enter_context(_server(engine, Path(directory), None))
        legacy_config.get_db_parameters().update(parameters)
        db = Database(legacy_config)
        stack.callback(db.disconnect)
        cursor = db.get_cursor()
        try:
            if engine == "sqlite":
                cursor.execute("SELECT sqlite_version()")
                version = cursor.fetchone()[0]
                assert db.backend == 4 and version
            elif engine == "postgresql":
                cursor.execute("SHOW server_version")
                version = cursor.fetchone()[0]
                assert db.backend == 3 and version
            else:
                cursor.execute("SELECT VERSION(), @@lower_case_table_names")
                version, case_mode = cursor.fetchone()
                assert db.backend == 2 and case_mode == 0
                assert ("MariaDB" in version) == (engine == "mariadb")
                if engine == "mysql":
                    assert version.startswith("8.4.")
            print(f"FPDB_CERT_ENGINE={engine} VERSION={version}")
        finally:
            cursor.close()
        db.recreate_tables()
        yield db


def test_study_provisional_and_history(certified_db, legacy_config, tmp_path):
    study.test_study_excludes_provisional_but_keeps_historical_unknown(certified_db, legacy_config, tmp_path)


def test_study_mixed_rooms(certified_db, legacy_config, tmp_path):
    study.test_mixed_explicit_rooms_never_enter_study_or_rebuilt_hud(certified_db, legacy_config, tmp_path)


def test_study_room_scoped_identity(certified_db, legacy_config, tmp_path):
    study.test_equal_hand_numbers_and_aliases_remain_room_scoped(certified_db, legacy_config, tmp_path)


def test_player_hand_projection(certified_db, legacy_config, tmp_path):
    from fpdb_3_legacy.Importer import Importer
    from fpdb_3_legacy.research_hand_batch import _BatchDatabase
    from tests.test_plo4_bounded_research_1610 import SOURCES, _populate

    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = certified_db
    try:
        ids = _populate(importer, certified_db, tmp_path, sources=SOURCES[:3], count=5)
        batch = _BatchDatabase(certified_db, (*reversed(ids), ids[0], -1))
        columns, rows = batch._read("playerHand")
        cursor = certified_db.get_cursor()
        try:
            for hand_id in (*ids, ids[0], -1):
                cursor.execute(certified_db.sql.query["playerHand"], (hand_id,))
                assert len(cursor.description) == len(columns) == 33
                assert [c[0].lower() for c in cursor.description] == [c[0].lower() for c in columns]
                expected = [tuple(row) for row in cursor.fetchall()]
                assert rows.get(hand_id, []) == expected
                assert bool(expected) == (hand_id != -1)
        finally:
            cursor.close()
    finally:
        importer.database = None
        importer.close()


def test_wpn_currency_persists(certified_db, legacy_config, tmp_path):
    from fpdb_3_legacy.Importer import Importer
    from fpdb_3_legacy.WinningToFpdb import Winning

    source = wpn.SOURCE.read_text(encoding="utf-8")
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = certified_db
    try:
        variants = [
            (source, "USD"),
            (source.replace("$", ""), "play"),
            (source.replace("$", "").replace(" | JP Fee 0.02", "")
             .replace("Total pot 1.19 | Rake 0.04", "Total pot 1.19 | Rake 0.06"), "play"),
        ]
        for index, (text, currency) in enumerate(variants):
            text = re.sub(r"(?<=#)\d+", str(90000022080 + index), text, count=1)
            path = tmp_path / f"wpn-{index}.txt"
            path.write_text(text, encoding="utf-8")
            hand = Winning(config=legacy_config, in_path=str(path), autostart=False).processHand(text)
            assert hand.gametype["currency"] == currency
            importer.addImportFile(str(path), "Winning")
            assert importer.runImport()[0] == 1
            cursor = certified_db.get_cursor()
            try:
                cursor.execute("SELECT g.currency FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId")
                assert sorted(row[0] for row in cursor.fetchall()) == sorted(
                    item[1] for item in variants[:index + 1]
                )
            finally:
                cursor.close()
        wpn.test_inconsistent_or_malformed_summaries_are_rejected(tmp_path, False)
        wpn.test_inconsistent_or_malformed_summaries_are_rejected(tmp_path, True)
        wpn.test_mixed_blind_units_are_rejected(tmp_path)
    finally:
        importer.database = None
        importer.close()
