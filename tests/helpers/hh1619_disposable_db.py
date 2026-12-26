"""Guard destructive HH1619 tests with explicit, marked disposable databases."""

import os
import re

import pytest

from tests.test_database_backend_integration import _connection, _enabled_backends

DB_NAME = re.compile(r"fpdb_hh1619_[a-z0-9_]{1,48}\Z")
MARKER = "hh1619-wave2"


def require_hh1619_disposable_backend(backend: str) -> dict[str, str]:
    """Fail closed before connecting unless the campaign explicitly provisioned the DB."""
    if os.environ.get("FPDB_HH1619_DISPOSABLE") != "1" or backend not in _enabled_backends():
        pytest.skip(f"HH1619 disposable {backend} service not explicitly requested")
    prefix = {"postgresql": "FPDB_POSTGRES", "mysql": "FPDB_MYSQL"}[backend]
    settings = {key: os.environ.get(f"{prefix}_{key}", "") for key in ("HOST", "PORT", "DB", "USER", "PASSWORD")}
    if (
        settings["HOST"] != "127.0.0.1"
        or not DB_NAME.fullmatch(settings["DB"])
        or not settings["PORT"].isdigit()
        or not settings["USER"]
        or not settings["PASSWORD"]
    ):
        pytest.fail("HH1619 requires explicit loopback settings and a unique fpdb_hh1619_ database")
    try:
        with _connection(backend) as connection, connection.cursor() as cursor:
            cursor.execute("SELECT current_database()" if backend == "postgresql" else "SELECT DATABASE()")
            actual = cursor.fetchone()[0]
            cursor.execute("SELECT token FROM hh1619_disposable_guard")
            tokens = [row[0] for row in cursor.fetchall()]
    except Exception as exc:
        pytest.fail(f"HH1619 disposable database marker could not be verified ({type(exc).__name__})")
    if actual != settings["DB"] or tokens != [MARKER]:
        pytest.fail("HH1619 disposable database identity or marker does not match")
    return settings
