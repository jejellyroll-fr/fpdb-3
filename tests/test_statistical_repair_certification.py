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
