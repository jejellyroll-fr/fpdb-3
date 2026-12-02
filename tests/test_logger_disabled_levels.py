"""A disabled log call costs nothing beyond the level check (#940).

FpdbLogger walks the Python stack in _get_stacklevel() so that records name the
real caller. It used to do that for every call, even one whose level is disabled
and whose record the logging module then drops; an import makes a few hundred
debug calls per hand. A disabled call now returns before that walk, and before
any argument is formatted. An enabled call still names its caller.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator

import pytest

from fpdb_3_legacy.loggingFpdb import FpdbLogger

NAME = "fpdb.tests.logger_disabled_levels"


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


class _Expensive:
    """An argument that counts how often it is turned into text."""

    def __init__(self) -> None:
        self.formatted = 0

    def __str__(self) -> str:
        self.formatted += 1
        return "expensive"


@pytest.fixture
def wrapped() -> Iterator[tuple[FpdbLogger, _Capture]]:
    logger = logging.getLogger(NAME)
    handler = _Capture()
    old_level, old_propagate = logger.level, logger.propagate
    logger.addHandler(handler)
    logger.propagate = False
    logger.setLevel(logging.WARNING)
    try:
        yield FpdbLogger(NAME), handler
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)
        logger.propagate = old_propagate


@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("debug", ()),
        ("info", ()),
        ("log", (logging.DEBUG,)),
        ("log", (logging.INFO,)),
    ],
)
def test_a_disabled_call_neither_walks_the_stack_nor_formats(wrapped, monkeypatch, method, args) -> None:
    log, handler = wrapped
    walks = []
    monkeypatch.setattr(log, "_get_stacklevel", lambda: walks.append(1) or 1)
    argument = _Expensive()

    getattr(log, method)(*args, "value %s", argument)

    assert walks == []
    assert argument.formatted == 0
    assert handler.records == []


def test_logging_disable_also_short_circuits(wrapped, monkeypatch) -> None:
    log, handler = wrapped
    walks = []
    monkeypatch.setattr(log, "_get_stacklevel", lambda: walks.append(1) or 1)
    logging.disable(logging.CRITICAL)
    try:
        log.warning("dropped %s", _Expensive())
        log.error("dropped too")
    finally:
        logging.disable(logging.NOTSET)

    assert walks == []
    assert handler.records == []


def _caller_of_warning(log: FpdbLogger) -> int:
    log.warning("from the caller %s", 1)
    return _caller_of_warning.__code__.co_firstlineno + 1


def test_an_enabled_call_still_names_its_caller(wrapped) -> None:
    log, handler = wrapped

    line = _caller_of_warning(log)

    [record] = handler.records
    assert record.getMessage() == "from the caller 1"
    assert record.funcName == "_caller_of_warning"
    assert record.lineno == line


def info(log: FpdbLogger) -> int:
    """A caller whose own name is one of the wrapper's methods."""
    log.error("from a function named info")
    return info.__code__.co_firstlineno + 2


def test_a_caller_named_like_a_wrapper_method_is_still_the_caller(wrapped) -> None:
    log, handler = wrapped

    line = info(log)

    [record] = handler.records
    assert record.funcName == "info"
    assert record.lineno == line


def test_a_level_enabled_later_is_honoured(wrapped) -> None:
    """The check reads the logger's level at call time, not when the wrapper was built."""
    log, handler = wrapped
    log.debug("not yet")
    log.setLevel(logging.DEBUG)
    log.debug("now %s", "yes")

    assert [record.getMessage() for record in handler.records] == ["now yes"]


def test_is_enabled_for_mirrors_the_logger(wrapped) -> None:
    log, _handler = wrapped

    assert log.isEnabledFor(logging.ERROR)
    assert not log.isEnabledFor(logging.INFO)
