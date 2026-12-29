"""Run native HUD certification on isolated PostgreSQL and MySQL schemas."""

import os

import pytest
from test_financial_native_decisions_1447 import IPOKER_ACTIONS, WPN, WPN_ACTIONS
from test_financial_native_hud_1447 import check_stored_hud
from test_ipoker_run_it_twice import RIT_FILE
from test_wave10_backend_parity import _open_scratch_database

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config


def _config(tmp_path, backend, room):
    if os.environ.get("FPDB_FINANCIAL_HUD_CERT") != "1":
        pytest.skip("requires explicitly provisioned financial HUD scratch databases")
    if backend not in os.environ.get("FPDB_TEST_DATABASES", "").split(","):
        pytest.skip(f"{backend} was not requested")
    prefix = "FPDB_POSTGRES" if backend == "postgresql" else "FPDB_MYSQL"
    host = os.environ.get(f"{prefix}_HOST")
    port = os.environ.get(f"{prefix}_PORT")
    user = os.environ.get(f"{prefix}_USER")
    password = os.environ.get(f"{prefix}_PASSWORD")
    if host != "127.0.0.1" or not all((port, user, password)):
        pytest.fail(f"invalid loopback {backend} financial HUD configuration")
    database = "fpdb_financial_wpn_ci" if room == "WinningPoker" else "fpdb_financial_ipoker_ci"
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    params = config.get_db_parameters()
    params.update(
        {
            "db-server": backend,
            "db-backend": Database.PGSQL if backend == "postgresql" else Database.MYSQL_INNODB,
            "db-host": host,
            "db-port": int(port),
            "db-databaseName": database,
            "db-name": database,
            "db-path": "",
            "db-user": user,
            "db-password": password,
        }
    )
    config.get_db_parameters = lambda: params
    settings = config.get_import_parameters()
    settings["callFpdbHud"] = True
    config.get_import_parameters = lambda: settings
    return config


@pytest.mark.parametrize("backend", ["postgresql", "mysql"])
@pytest.mark.parametrize("room", ["WinningPoker", "iPoker"])
def test_native_hud_on_empty_server_schema(tmp_path, backend, room):
    config = _config(tmp_path, backend, room)
    database = _open_scratch_database(config)
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    importer.database.disconnect()
    importer.database = database
    importer.setCallHud(False)
    try:
        if room == "WinningPoker":
            source, filename, actions = WPN.read_text(encoding="utf-8"), "HH20161002 G741631166.txt", WPN_ACTIONS
        else:
            source, filename, actions = RIT_FILE, "session.xml", IPOKER_ACTIONS
        path = tmp_path / filename
        path.write_text(source, encoding="utf-8")
        assert importer.addImportFile(str(path), room)
        assert importer.runImport()[0] == 1
        duplicate = tmp_path / ("duplicate-" + filename)
        duplicate.write_text(source, encoding="utf-8")
        assert importer.addImportFile(str(duplicate), room)
        assert importer.runImport()[:2] == (0, 1)
        check_stored_hud(database, room, actions)
    finally:
        importer.database = None
        importer.close()
        database.close_connection()
