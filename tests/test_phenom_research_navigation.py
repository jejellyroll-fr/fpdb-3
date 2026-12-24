"""Synthetic Phenom persistence, navigation and timing checks on disposable databases."""

import os
import shutil
from time import perf_counter

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.research_draw_advantage import run_draw_advantage_research
from tests.test_phenom_converter import HISTORY, make_legacy_config


@pytest.fixture
def legacy_config(tmp_path):
    return make_legacy_config(tmp_path)


@pytest.fixture(params=("sqlite", "postgresql", "mysql"))
def phenom_database(request, legacy_config):
    """Server tests require explicit opt-in and permission to create temporary databases."""
    backend = request.param
    enabled = os.environ.get("FPDB_TEST_PHENOM_TEMP_DATABASES", "").split(",")
    if backend != "sqlite" and backend not in enabled:
        pytest.skip(f"temporary {backend} server not requested")

    params = legacy_config.get_db_parameters()
    admin = None
    name = "fpdb_wave10_phenom_navigation"
    created = False
    try:
        if backend == "postgresql":
            import psycopg

            admin = psycopg.connect(
                host="127.0.0.1",
                port=int(os.environ["FPDB_PHENOM_POSTGRES_PORT"]),
                user=os.environ["FPDB_PHENOM_POSTGRES_USER"],
                password=os.environ.get("FPDB_PHENOM_POSTGRES_PASSWORD", ""),
                dbname="postgres",
                autocommit=True,
            )
            with admin.cursor() as cursor:
                cursor.execute("CREATE DATABASE fpdb_wave10_phenom_navigation")
            created = True
            params.update(
                {
                    "db-server": backend,
                    "db-backend": Database.PGSQL,
                    "db-host": "127.0.0.1",
                    "db-port": int(os.environ["FPDB_PHENOM_POSTGRES_PORT"]),
                    "db-user": os.environ["FPDB_PHENOM_POSTGRES_USER"],
                    "db-password": os.environ.get("FPDB_PHENOM_POSTGRES_PASSWORD", ""),
                    "db-databaseName": name,
                    "db-path": "",
                }
            )
        elif backend == "mysql":
            import pymysql

            admin = pymysql.connect(
                host="127.0.0.1",
                port=int(os.environ["FPDB_PHENOM_MYSQL_PORT"]),
                user=os.environ["FPDB_PHENOM_MYSQL_USER"],
                password=os.environ.get("FPDB_PHENOM_MYSQL_PASSWORD", ""),
                autocommit=True,
            )
            with admin.cursor() as cursor:
                cursor.execute("CREATE DATABASE fpdb_wave10_phenom_navigation")
            created = True
            params.update(
                {
                    "db-server": backend,
                    "db-backend": Database.MYSQL_INNODB,
                    "db-host": "127.0.0.1",
                    "db-port": int(os.environ["FPDB_PHENOM_MYSQL_PORT"]),
                    "db-user": os.environ["FPDB_PHENOM_MYSQL_USER"],
                    "db-password": os.environ.get("FPDB_PHENOM_MYSQL_PASSWORD", ""),
                    "db-databaseName": name,
                    "db-path": "",
                }
            )
        db = Database(legacy_config)
        try:
            db.recreate_tables()
            yield backend, legacy_config, db
        finally:
            db.disconnect()
    finally:
        if admin is not None:
            try:
                if created:
                    with admin.cursor() as cursor:
                        cursor.execute("DROP DATABASE fpdb_wave10_phenom_navigation")
            finally:
                admin.close()


@pytest.mark.integration
def test_synthetic_import_rebuild_and_filtered_replay(phenom_database, tmp_path):
    from tests.test_replay_context import contexts_of

    backend, config, db = phenom_database
    source = tmp_path / "synthetic-navigation.txt"
    source.write_text(HISTORY, encoding="utf-8")
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database.disconnect()
    importer.database = db
    try:
        importer.addImportFile(str(source), "Phenom")
        start = perf_counter()
        assert importer.runImport()[0] == 1
        elapsed = perf_counter() - start
        print(f"synthetic Phenom import backend={backend} hands=1 seconds={elapsed:.6f}")
        duplicate = tmp_path / "synthetic-duplicate.txt"
        shutil.copyfile(source, duplicate)
        importer.addImportFile(str(duplicate), "Phenom")
        assert importer.runImport()[0] == 0
    finally:
        importer.database = None
        importer.close()

    cursor = db.get_cursor()
    cursor.execute("SELECT id, siteHandNo FROM Hands ORDER BY id")
    ((hand_id, site_id),) = cursor.fetchall()
    assert site_id == 171

    def load_hand(selected):
        return hand_factory(selected, config, db)

    def report():
        return run_draw_advantage_research(db, {"player": "Aster"}, load_hand=load_hand)

    before = report()
    db.rebuild_cache(None, None, "HudCache")
    after = report()
    assert after.decision_ledger == before.decision_ledger
    assert after.draw_matrix == before.draw_matrix
    assert after.rates == before.rates
    rows = sorted(
        (row for row in after.decision_ledger if row["metric"] == "fold_vs_pat"),
        key=lambda row: (row["action_no"], row["player_id"]),
        reverse=True,
    )
    assert [(r["action_no"], r["state"], r["numerator"]) for r in rows] == [
        (18, "unsupported", False),
        (13, "unsupported", False),
        (8, "unsupported", False),
    ]
    assert rows and all(row["player_id"] == "Aster" and row["database_hand_id"] == hand_id for row in rows)
    contexts = contexts_of(load_hand(hand_id))
    assert contexts.consistent, contexts.hand_diagnostics
    for row in rows:
        matches = [
            frame
            for frame in contexts.all()
            if frame.next_action is not None
            and frame.next_action.action_no == row["action_no"]
            and frame.phase == "pre_action"
        ]
        assert len(matches) == 1
        frame = contexts.at(matches[0].frame_index)
        assert frame.db_hand_id == row["database_hand_id"]
        assert frame.next_action.actor == row["player_id"]
