"""Guard the destructive FX report certification with a dedicated database marker."""

import os

import pytest

NAME = "fpdb_fx_2059_ci"
TOKEN = "fx2059-report-certification"


def require_fx_database(backend):
    if os.environ.get("FPDB_2059_SQL_CERT") != "1":
        pytest.skip("requires a dedicated FX certification database")
    if backend not in os.environ.get("FPDB_TEST_DATABASES", "").split(","):
        pytest.fail("both SQL backends must be explicitly requested for FX certification")
    prefix = "FPDB_POSTGRES" if backend == "postgresql" else "FPDB_MYSQL"
    settings = {key: os.environ.get(f"{prefix}_{key}", "") for key in ("HOST", "PORT", "DB", "USER", "PASSWORD")}
    if (settings["HOST"] != "127.0.0.1" or settings["DB"] != NAME or not settings["PORT"].isdigit()
            or not settings["USER"] or not settings["PASSWORD"]):
        pytest.fail("FX certification requires explicit loopback settings and its dedicated database")
    if backend == "postgresql":
        import psycopg

        connection = psycopg.connect(host=settings["HOST"], port=int(settings["PORT"]), dbname=NAME,
                                       user=settings["USER"], password=settings["PASSWORD"])
    else:
        import pymysql

        connection = pymysql.connect(host=settings["HOST"], port=int(settings["PORT"]), database=NAME,
                                     user=settings["USER"], password=settings["PASSWORD"])
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database()" if backend == "postgresql" else "SELECT DATABASE()")
            actual = cursor.fetchone()[0]
            cursor.execute("SELECT token FROM fx2059_disposable_guard")
            tokens = [row[0] for row in cursor.fetchall()]
            cursor.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
                if backend == "postgresql"
                else "SELECT table_name FROM information_schema.tables WHERE table_schema = DATABASE()"
            )
            tables = {row[0] for row in cursor.fetchall()}
    finally:
        connection.close()
    if actual != NAME or tokens != [TOKEN] or tables != {"fx2059_disposable_guard"}:
        pytest.fail("FX certification database identity or marker does not match")
    return settings


def fx_config(tmp_path, backend):
    from fpdb_3_legacy.Database import Database
    from tests.helpers.native_wave2_sql import _config

    settings = require_fx_database(backend)
    config = _config(tmp_path, "sqlite", False)
    params = config.get_db_parameters()
    params.update({
        "db-server": backend,
        "db-backend": Database.PGSQL if backend == "postgresql" else Database.MYSQL_INNODB,
        "db-host": settings["HOST"], "db-port": int(settings["PORT"]),
        "db-databaseName": NAME, "db-name": NAME, "db-path": "",
        "db-user": settings["USER"], "db-password": settings["PASSWORD"],
    })
    return config
