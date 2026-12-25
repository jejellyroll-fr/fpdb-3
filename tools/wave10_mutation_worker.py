"""Spawned pytest worker for isolated Wave 10 mutation overlays.

The worker imports the overlay before application code and returns only
structured test evidence to a private, atomic result file.
"""

import importlib
import json
import os
import pathlib
import sys
from contextlib import redirect_stderr, redirect_stdout


def make_evidence():
    import pytest

    class Evidence:
        def __init__(self):
            self.events = []
            self.passed = 0
            self.skipped = 0

        @pytest.hookimpl(hookwrapper=True)
        def pytest_runtest_makereport(self, item, call):
            outcome = yield
            report = outcome.get_result()
            if call.when == "call" and report.passed:
                self.passed += 1
            if report.skipped:
                self.skipped += 1
            if report.failed:
                exc = call.excinfo
                is_test_assertion = False
                if exc is not None and exc.type is AssertionError and call.when == "call":
                    path = pathlib.Path(str(exc.traceback[-1].path)).resolve()
                    is_test_assertion = path.is_relative_to(pathlib.Path("tests").resolve())
                self.events.append(
                    {
                        "phase": call.when,
                        "assertion": is_test_assertion,
                        "exception": exc.type.__name__ if exc is not None else "unknown",
                        "node": item.nodeid,
                    }
                )

        def pytest_collectreport(self, report):
            if report.failed:
                self.events.append({"phase": "collection", "assertion": False, "exception": "collection error"})

    return Evidence()


def _write_evidence(destination, evidence):
    payload = json.dumps(evidence).encode("utf-8")
    if len(payload) > 1_000_000:
        payload = b'{"error":"EvidenceTooLarge"}'
    path = pathlib.Path(destination)
    temporary = path.with_suffix(".tmp")
    with temporary.open("xb") as stream:
        stream.write(payload)
    os.replace(temporary, path)


def run_pytest(destination, root, overlay, module, test):
    try:
        os.chdir(root)
        sys.dont_write_bytecode = True
        sys.path.insert(0, root)
        import fpdb_3_legacy

        fpdb_3_legacy.__path__.insert(0, overlay)
        loaded = importlib.import_module("fpdb_3_legacy." + module)
        if not pathlib.Path(loaded.__file__).resolve().is_relative_to(pathlib.Path(overlay).resolve()):
            raise RuntimeError("Mutation overlay was not loaded")
        import pytest

        evidence = make_evidence()
        with open(os.devnull, "w", encoding="utf-8") as sink, redirect_stdout(sink), redirect_stderr(sink):
            code = pytest.main(
                ["-q", "--tb=short", "--disable-warnings", "-p", "no:cacheprovider", test], plugins=[evidence]
            )
        result = {"code": int(code), "events": evidence.events, "passed": evidence.passed, "skipped": evidence.skipped}
    except BaseException as exc:
        result = {"error": type(exc).__name__}
    _write_evidence(destination, result)
