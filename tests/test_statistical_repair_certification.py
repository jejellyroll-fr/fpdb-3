"""Negative controls for certification and the disabled production writer."""

from types import SimpleNamespace

import pytest

from fpdb_3_legacy import statistical_repair
from tests.helpers.disposable_repair_sql import validate_server, validate_version
from tests.helpers.repair_certification import Certification


@pytest.mark.parametrize("backend,version", [
    ("mysql84", "10.11.0-MariaDB"), ("mysql84", "8.0.36"),
    ("mariadb", "8.4.13"), ("postgresql", "8.4.13"), ("unknown", "PostgreSQL 16"),
])
def test_wrong_server_rejected(backend, version):
    with pytest.raises(ValueError, match="wrong server"):
        validate_version(backend, version)


@pytest.mark.parametrize("change", [
    {"host": "localhost"}, {"database": "production"}, {"database": "fpdb_w2_repair_"},
    {"port": 0}, {"port": "3306"}, {"password": ""},
])
def test_unidentified_server_rejected(change):
    server = dict(host="127.0.0.1", database="fpdb_w2_repair_test", port=3306, user="test", password="test")
    server.update(change)
    with pytest.raises(ValueError):
        validate_server(server)


def test_missing_or_skipped_collection_cannot_certify():
    plugin = Certification()
    session = SimpleNamespace(exitstatus=0)
    plugin.pytest_runtest_logreport(SimpleNamespace(nodeid="skipped", failed=False, skipped=True, when="call", passed=False))
    plugin.pytest_sessionfinish(session, 0)
    assert session.exitstatus == 1


def test_production_writer_rejects_even_with_fake_safeguards():
    with pytest.raises(RuntimeError, match="disabled"):
        statistical_repair.repair(None, None, apply=None, rebuild_caches=None, verify=None, verify_caches=None,
                                  maintenance_lock=None, backup_reference="fake", verify_backup=lambda _: True,
                                  confirmed=True)


@pytest.mark.parametrize("case", ["missing_config", "missing_entry", "invalid_json"])
def test_strict_configuration_failures(tmp_path, monkeypatch, case):
    from tests.helpers.disposable_repair_sql import _server_entry

    monkeypatch.setenv("FPDB_REQUIRE_REPAIR_SQL", "1")
    if case == "missing_config":
        monkeypatch.delenv("FPDB_W2_SQL_CONFIG", raising=False)
    else:
        path = tmp_path / "config.json"
        path.write_text("{}" if case == "missing_entry" else "{", encoding="utf-8")
        monkeypatch.setenv("FPDB_W2_SQL_CONFIG", str(path))
    with pytest.raises(pytest.fail.Exception):
        _server_entry("postgresql", "repair")


def _fake_database(failure, server, statements):
    class Cursor:
        def execute(self, statement):
            statements.append(statement)

        def fetchone(self):
            answers = {
                "SELECT version()": ("wrong" if failure == "wrong_version" else "PostgreSQL 16",),
                "SELECT current_database()": (server["database"],),
                "SELECT current_schema()": ("other" if failure == "wrong_schema" else "public",),
            }
            return answers.get(statements[-1], (1,))

    class Database:
        PGSQL = 1
        MYSQL_INNODB = 2

        def __init__(self, _config, autoconnect):
            assert autoconnect is False

        def connect(self, **_kwargs):
            if failure == "unavailable":
                raise OSError("unavailable")

        def rollback(self):
            pass

        def get_cursor(self):
            return Cursor()

        def disconnect(self):
            pass

    return Database


@pytest.mark.parametrize("failure", ["unavailable", "wrong_version", "wrong_schema", "nonempty"])
def test_server_preflight_refuses_before_writing(tmp_path, monkeypatch, failure):
    import json

    from tests.helpers import disposable_repair_sql as sql

    config_path = tmp_path / "config.json"
    server = dict(host="127.0.0.1", database="fpdb_w2_repair_test", port=12345, user="test", password="test")
    config_path.write_text(json.dumps({"postgresql": server}), encoding="utf-8")
    monkeypatch.setenv("FPDB_W2_SQL_CONFIG", str(config_path))
    monkeypatch.setenv("FPDB_REQUIRE_REPAIR_SQL", "1")
    statements = []

    monkeypatch.setattr(sql, "Database", _fake_database(failure, server, statements))
    monkeypatch.setattr(sql, "build_config", lambda *a, **k: SimpleNamespace(
        get_db_parameters=lambda: {}, get_import_parameters=lambda: {}
    ))
    with pytest.raises(pytest.fail.Exception):
        sql.open_disposable_server(tmp_path, "postgresql", tmp_path, purpose="repair")
    assert all(statement.startswith("SELECT ") for statement in statements)
    if failure == "nonempty":
        catalog_query = statements[-1]
        assert "pg_catalog.pg_class" in catalog_query
        assert "pg_catalog.pg_namespace" in catalog_query
        assert "information_schema" in catalog_query and "'public'" not in catalog_query
    if failure == "wrong_schema":
        assert statements[-1] == "SELECT current_schema()"


@pytest.mark.parametrize("purpose", ["reference", "readonly"])
def test_reference_must_not_reuse_repair_database(tmp_path, monkeypatch, purpose):
    import json

    from tests.helpers.disposable_repair_sql import _server_entry

    server = dict(host="127.0.0.1", database="fpdb_w2_repair_test", port=12345, user="test", password="test")
    server["readonly_database"] = server["database"]
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"postgresql": server}), encoding="utf-8")
    monkeypatch.setenv("FPDB_W2_SQL_CONFIG", str(path))
    with pytest.raises(pytest.fail.Exception):
        _server_entry("postgresql", purpose)


@pytest.mark.parametrize("grant", [
    "GRANT ALL PRIVILEGES ON `fpdb_w2_repair_test`.* TO `test`@`localhost`",
    r"GRANT SELECT, INSERT ON `fpdb\_w2\_repair\_test`.* TO `test`@`localhost`",
    "GRANT SELECT ON *.* TO `test`@`localhost`",
])
def test_schema_select_proof_accepts_direct_grants(grant):
    from tests.helpers.disposable_repair_sql import require_schema_select

    require_schema_select([(grant,)], "fpdb_w2_repair_test")


@pytest.mark.parametrize("grants", [
    ["GRANT SELECT ON `fpdb_w2_repair_test`.`visible` TO `test`@`localhost`"],
    ["GRANT SELECT ON `other`.* TO `test`@`localhost`"],
    ["GRANT `reader`@`%` TO `test`@`localhost`"],
    ["GRANT SELECT ON *.* TO `test`@`localhost`", "REVOKE SELECT ON `other`.* FROM `test`@`localhost`"],
])
def test_schema_select_proof_rejects_limited_or_uncertain_grants(grants):
    from tests.helpers.disposable_repair_sql import require_schema_select

    with pytest.raises(ValueError):
        require_schema_select([(grant,) for grant in grants], "fpdb_w2_repair_test")
