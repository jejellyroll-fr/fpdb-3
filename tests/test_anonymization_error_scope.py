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
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars


# The test doubles must retain the converter API's camelCase method names.
class _DirectParsePokerStars(PokerStars):
    def parseHeader(self, handText, whole_file):  # noqa: N802  # pylint: disable=invalid-name
        """Provide the converter hook for these direct parsing test doubles."""
        return self.determineGameType(handText or whole_file)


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


def test_private_handler_is_installed_before_autostart():

    handler = ScopedParseErrorHandler()

    class Probe(PokerStars):
        def parseHeader(self, *_args):  # noqa: N802  # pylint: disable=invalid-name
            raise NotImplementedError

        def start(self):
            assert self.error_handler is handler

    Probe(config=_private_config(), error_handler=handler)


def _private_config():
    class Config:
        def get_import_parameters(self):
            return {
                "saveActions": True,
                "callFpdbHud": False,
                "cacheSessions": False,
                "publicDB": False,
                "importFilters": [],
                "handCount": 0,
                "fastFold": False,
            }

        def get_site_id(self, _site):
            return 32

    return Config()


def test_private_real_parse_does_not_log_source(tmp_path, caplog):
    import logging


    source = tmp_path / "SYNTH_PRIVATE_PATH.txt"
    source.write_text(
        """PokerStars Hand #100001:  Hold\x27em No Limit ($0.05/$0.10 USD) - 2026/01/01 12:00:00 ET
Table \x27Synthetic\x27 6-max Seat #1 is the button
Seat 1: SYNTH_PRIVATE_ALPHA ($10 in chips)
Seat 2: SYNTH_PRIVATE_BETA ($10 in chips)
SYNTH_PRIVATE_BETA: posts small blind $0.05
SYNTH_PRIVATE_ALPHA: posts big blind $0.10
*** HOLE CARDS ***
SYNTH_PRIVATE_BETA: folds
Uncalled bet ($0.05) returned to SYNTH_PRIVATE_ALPHA
SYNTH_PRIVATE_ALPHA collected $0.10 from pot
*** SUMMARY ***
Total pot $0.10 | Rake $0
Seat 1: SYNTH_PRIVATE_ALPHA collected ($0.10)
Seat 2: SYNTH_PRIVATE_BETA folded before Flop
""",
        encoding="utf-8",
    )
    with caplog.at_level(logging.DEBUG):
        parser = PokerStars(config=_private_config(), in_path=str(source), error_handler=ScopedParseErrorHandler())
    assert len(parser.getProcessedHands()) == 1
    assert "SYNTH_PRIVATE" not in caplog.text
    assert "SYNTH_PRIVATE" not in repr(parser.parsing_issues)


def test_private_failed_parse_does_not_log_source(tmp_path, caplog):
    import logging

    from fpdb_3_legacy.Exceptions import FpdbParseError

    class Broken(PokerStars):
        def parseHeader(self, *_args, **_kwargs):  # noqa: N802  # pylint: disable=invalid-name
            raise AssertionError("Unexpected header parsing in this test")

        def sanityCheck(self):  # noqa: N802  # pylint: disable=invalid-name
            return True

        def allHandsAsList(self):  # noqa: N802  # pylint: disable=invalid-name
            return ["SYNTH_PRIVATE_TEXT"]

        def isSummary(self, _text):  # noqa: N802  # pylint: disable=invalid-name
            return False

        def processHand(self, _text):  # noqa: N802  # pylint: disable=invalid-name
            raise FpdbParseError("SYNTH_PRIVATE_EXCEPTION")

    with caplog.at_level(logging.DEBUG):
        parser = Broken(
            config=_private_config(),
            in_path=str(tmp_path / "SYNTH_PRIVATE_PATH"),
            error_handler=ScopedParseErrorHandler(),
        )
    assert parser.numErrors == 1
    assert parser.parsing_issues == ["[ERROR] Hand 1"]
    assert "SYNTH_PRIVATE" not in caplog.text


def test_private_completeness_warning_redacts_hand_identifier(monkeypatch):
    from types import SimpleNamespace

    from fpdb_3_legacy import HandHistoryConverter as module

    parser = PokerStars(config=_private_config(), autostart=False, error_handler=ScopedParseErrorHandler())
    monkeypatch.setattr(module.parser_contract, "completeness_issues", lambda _hand: ["synthetic"])
    parser._warn_if_hand_missing_expected_data(SimpleNamespace(handid="SYNTH_PRIVATE_ID"))
    assert parser.parsing_issues == ["[WARNING] Incomplete parsed hand"]


def test_direct_private_process_hand_scopes_override_and_restores_logging(caplog):
    import logging

    import pytest

    from fpdb_3_legacy.loggingFpdb import get_logger
    from fpdb_3_legacy.parse_logging import private_parse_logging_active, scoped_private_hand_parse

    logger = get_logger("wave2_direct_test")

    class Instrumented(_DirectParsePokerStars):
        @scoped_private_hand_parse
        def processHand(self, handText):  # noqa: N802  # pylint: disable=invalid-name
            logger.warning("SYNTH_PRIVATE_BEFORE")
            try:
                return super().processHand(handText)
            finally:
                logger.warning("SYNTH_PRIVATE_AFTER")

    parser = Instrumented(config=_private_config(), autostart=False, error_handler=ScopedParseErrorHandler())
    with caplog.at_level(logging.DEBUG):
        hand = parser.processHand(SYNTHETIC_HAND)
        with pytest.raises(Exception):  # noqa: B017 - malformed input can be rejected at different stages
            parser.processHand("SYNTH_PRIVATE_INVALID")
        logger.warning("SYNTH_PUBLIC_RESTORED")
    assert hand is not None
    assert "SYNTH_PRIVATE" not in caplog.text
    assert "SYNTH_PUBLIC_RESTORED" in caplog.text
    assert not private_parse_logging_active()


def test_direct_standard_process_hand_keeps_logging(caplog):
    import logging

    from fpdb_3_legacy.loggingFpdb import get_logger
    from fpdb_3_legacy.parse_logging import scoped_private_hand_parse

    logger = get_logger("wave2_direct_control")

    class Instrumented(_DirectParsePokerStars):
        @scoped_private_hand_parse
        def processHand(self, handText):  # noqa: N802  # pylint: disable=invalid-name
            logger.warning("SYNTH_PUBLIC_CONTROL")
            return super().processHand(handText)

    parser = Instrumented(config=_private_config(), autostart=False)
    with caplog.at_level(logging.DEBUG):
        assert parser.processHand(SYNTHETIC_HAND) is not None
    assert "SYNTH_PUBLIC_CONTROL" in caplog.text


def test_direct_base_parse_redacts_error_preview(caplog):
    import logging

    import pytest

    from fpdb_3_legacy.Exceptions import FpdbParseError

    class UnknownGame(_DirectParsePokerStars):
        def isPartial(self, _text):  # noqa: N802  # pylint: disable=invalid-name
            return False

        def determineGameType(self, _text):  # noqa: N802  # pylint: disable=invalid-name
            return None

    private = UnknownGame(config=_private_config(), autostart=False, error_handler=ScopedParseErrorHandler())
    normal = UnknownGame(config=_private_config(), autostart=False)
    with caplog.at_level(logging.DEBUG, logger="hand_history_converter"):
        with pytest.raises(FpdbParseError):
            private.processHand("SYNTH_PRIVATE_PREVIEW")
        assert "SYNTH_PRIVATE_PREVIEW" not in caplog.text
        with pytest.raises(FpdbParseError):
            normal.processHand("SYNTH_PUBLIC_PREVIEW")
        assert "SYNTH_PUBLIC_PREVIEW" in caplog.text


SYNTHETIC_HAND = """PokerStars Hand #100001:  Hold\x27em No Limit ($0.05/$0.10 USD) - 2026/01/01 12:00:00 ET
Table \x27Synthetic\x27 6-max Seat #1 is the button
Seat 1: SYNTH_PRIVATE_ALPHA ($10 in chips)
Seat 2: SYNTH_PRIVATE_BETA ($10 in chips)
SYNTH_PRIVATE_BETA: posts small blind $0.05
SYNTH_PRIVATE_ALPHA: posts big blind $0.10
*** HOLE CARDS ***
SYNTH_PRIVATE_BETA: folds
Uncalled bet ($0.05) returned to SYNTH_PRIVATE_ALPHA
SYNTH_PRIVATE_ALPHA collected $0.10 from pot
*** SUMMARY ***
Total pot $0.10 | Rake $0
Seat 1: SYNTH_PRIVATE_ALPHA collected ($0.10)
Seat 2: SYNTH_PRIVATE_BETA folded before Flop
"""
