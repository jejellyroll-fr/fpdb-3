"""Isolation and redaction of anonymization parsing error histories."""

import gc
import threading
import weakref
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict

from fpdb_3_legacy.ImprovedErrorHandler import (
    ErrorSeverity,
    ImprovedErrorHandler,
    ScopedParseErrorHandler,
    get_improved_error_handler,
)

PATH = "SYNTH_PRIVATE_FILENAME"
TEXT = "SYNTH_PRIVATE_HAND_TEXT"
MESSAGE = "SYNTH_PRIVATE_EXCEPTION"


def test_scoped_handler_preserves_classification_and_retry_without_retaining_secrets(caplog):
    normal = ImprovedErrorHandler()
    scoped = ScopedParseErrorHandler()
    for ordinal, message in enumerate((MESSAGE, "timeout " + MESSAGE, "invalid format " + MESSAGE), 1):
        control = normal.record_error(PATH, "partial", message, TEXT)
        private = scoped.record_error(PATH, "partial", message, TEXT)
        assert private.severity == control.severity
        assert private.ordinal == ordinal
        assert scoped.should_reset_file_position(PATH, private) == normal.should_reset_file_position(PATH, control)
        assert scoped.should_retry_import(PATH, private) == normal.should_retry_import(PATH, control)
        assert scoped.get_error_statistics(PATH) == normal.get_error_statistics(PATH)
        assert all(secret not in repr(asdict(private)) for secret in (PATH, TEXT, MESSAGE))
    assert set(scoped.error_history) == {"source"}
    assert all(secret not in caplog.text for secret in (PATH, TEXT, MESSAGE))


def test_concurrent_scopes_do_not_change_live_import_retry_decisions():
    live = ImprovedErrorHandler()
    control = ImprovedErrorHandler()
    for handler in (live, control):
        for _ in range(handler.temporary_error_threshold - 1):
            handler.record_error(PATH, "error", "incomplete", TEXT)
    barrier = threading.Barrier(3, timeout=5)

    def run_scope(message):
        private = ScopedParseErrorHandler()
        barrier.wait()
        errors = [private.record_error(PATH, "error", message, TEXT) for _ in range(8)]
        barrier.wait()
        return private, errors

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(run_scope, "timeout " + MESSAGE)
        second = pool.submit(run_scope, "invalid format " + MESSAGE)
        barrier.wait()
        expected = control.record_error(PATH, "error", "incomplete", TEXT)
        actual = live.record_error(PATH, "error", "incomplete", TEXT)
        barrier.wait()
        a, a_errors = first.result(timeout=5)
        b, b_errors = second.result(timeout=5)
    assert a is not b
    assert all(error.severity is ErrorSeverity.TEMPORARY for error in a_errors)
    assert all(error.severity is ErrorSeverity.PERMANENT for error in b_errors)
    assert live.get_error_statistics(PATH) == control.get_error_statistics(PATH)
    assert live.should_reset_file_position(PATH, actual) == control.should_reset_file_position(PATH, expected)
    assert not live.should_reset_file_position(PATH, actual)
    a.cleanup_file_history(PATH)
    assert b.get_error_statistics(PATH)["permanent"] == 8
    assert live.get_error_statistics(PATH)["recoverable"] == live.temporary_error_threshold


def test_failed_scope_can_be_released_and_retry_is_fresh():
    shared = get_improved_error_handler()
    before = dict(shared.error_history)
    scope = ScopedParseErrorHandler()
    scope.record_error(PATH, "error", MESSAGE, TEXT)
    ref = weakref.ref(scope)
    del scope
    gc.collect()
    assert ref() is None
    assert shared.error_history == before
    fresh = ScopedParseErrorHandler()
    assert fresh.get_error_statistics(PATH) == {"temporary": 0, "recoverable": 0, "permanent": 0}
    assert fresh.record_error(PATH, "error", MESSAGE, TEXT).ordinal == 1


def test_private_handler_marks_diagnostics_as_redacted():
    assert ScopedParseErrorHandler().redact_diagnostics is True


def test_private_logging_is_context_local_and_restored(caplog):
    import logging

    import pytest

    from fpdb_3_legacy.loggingFpdb import get_logger
    from fpdb_3_legacy.parse_logging import private_parse_logging

    logger = get_logger("wave2_scope_test")
    barrier = threading.Barrier(2, timeout=5)

    def private():
        with pytest.raises(RuntimeError), private_parse_logging():
            barrier.wait()
            logger.error("SYNTH_PRIVATE_LOG")
            with private_parse_logging():
                logger.warning("SYNTH_PRIVATE_NESTED")
            barrier.wait()
            raise RuntimeError

    with caplog.at_level(logging.DEBUG), ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(private)
        barrier.wait()
        logger.error("SYNTH_PUBLIC_CONTROL")
        barrier.wait()
        future.result(timeout=5)
        logger.error("SYNTH_PUBLIC_RESTORED")
    assert "SYNTH_PRIVATE" not in caplog.text
    assert "SYNTH_PUBLIC_CONTROL" in caplog.text
    assert "SYNTH_PUBLIC_RESTORED" in caplog.text
