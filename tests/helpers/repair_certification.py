"""Run the required repair certification cases without accepting skips.

Usage: FPDB_W2_SQL_CONFIG=/path/to/disposable.json python -m tests.helpers.repair_certification
"""

import os
import sys

import pytest

CLEAN = "tests/test_statistical_repair_clean_import.py::test_squeeze_repair_matches_clean_import_rows_and_caches"
READONLY = "tests/test_wave3_repair_stream.py::test_server_assessment_transaction_is_read_only"
PREVIEW = "tests/test_verified_preview_servers_1457.py::test_verified_preview_on_disposable_server"
REQUIRED = {f"{CLEAN}[{engine}]" for engine in ("sqlite", "postgresql", "mysql84", "mariadb")}
REQUIRED |= {f"{READONLY}[{engine}]" for engine in ("postgresql", "mysql84", "mariadb")}
REQUIRED |= {f"{PREVIEW}[{engine}]" for engine in ("postgresql", "mysql84", "mariadb")}


class Certification:
    def __init__(self):
        self.passed = set()
        self.bad = set()

    def pytest_runtest_logreport(self, report):
        if report.failed or report.skipped:
            self.bad.add(report.nodeid)
        if report.when == "call" and report.passed:
            self.passed.add(report.nodeid)

    def pytest_sessionfinish(self, session, exitstatus):
        if REQUIRED - self.passed or self.bad or exitstatus:
            session.exitstatus = 1
            print("\nCertification incomplete; missing:", sorted(REQUIRED - self.passed))
            print("Failed or skipped:", sorted(self.bad))


def main():
    os.environ["FPDB_REQUIRE_REPAIR_SQL"] = "1"
    return pytest.main(["-q", "-rs", "--tb=short", "--show-capture=no", "-p", "no:pytest-qt", CLEAN, READONLY, PREVIEW, *sys.argv[1:]], plugins=[Certification()])


if __name__ == "__main__":
    raise SystemExit(main())
