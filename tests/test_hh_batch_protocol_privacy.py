"""Adversarial status frames and context-local logging for batch parsing."""

import logging
import threading

import pytest

from fpdb_3_legacy.hh_batch import engine, protocol
from fpdb_3_legacy.loggingFpdb import FpdbLogger
from fpdb_3_legacy.parse_logging import private_parse_logging_active

SYNTHETIC_MARKER = "SYNTHETIC_PLAYER_MARKER"


@pytest.mark.parametrize(
    ("kind", "fields"),
    [
        ("progress", {"phase": "secret_player", "done": 0, "total": 1, "file_ordinal": None}),
        ("failed", {"code": "private.secret", "params": {}}),
        ("failed", {"code": "worker.internal", "params": {"error": SYNTHETIC_MARKER}}),
        ("failed", {"code": "worker.internal", "params": {SYNTHETIC_MARKER: 3}}),
        ("failed", {"code": "worker.internal", "params": {"file_ordinal": 1}}),
        ("progress", {"phase": "scan", "done": -1, "total": 1, "file_ordinal": None}),
    ],
)
def test_status_rejects_private_or_unexpected_fields(kind, fields):
    with pytest.raises(protocol.ProtocolError):
        protocol.decode(protocol.encode("job", kind, **fields), "job")


def test_status_sanitizes_unknown_values_without_exposing_them():
    assert protocol.safe_phase("secret_player") == "working"
    assert not protocol.is_code("private.secret")
    assert protocol.safe_params({"error": SYNTHETIC_MARKER, SYNTHETIC_MARKER: 3, "file_ordinal": 2}) == {
        "file_ordinal": 2
    }
    assert protocol.safe_params({"error": "ValueError"}) == {"error": "ValueError"}
    assert protocol.decode(
        protocol.encode("job", "failed", code="save.source_changed", params={"file_ordinal": 2}), "job"
    )["params"] == {"file_ordinal": 2}


def test_status_rejects_duplicate_fields_and_boolean_version():
    for frame in (
        b'{"v":1,"job":"job","type":"cancel","type":"cancel"}',
        b'{"v":true,"job":"job","type":"cancel"}',
    ):
        with pytest.raises(protocol.ProtocolError):
            protocol.decode(frame, "job")


def test_private_engine_logging_does_not_change_live_import_logging(caplog):
    private_started = threading.Event()
    live_finished = threading.Event()
    logger = FpdbLogger("hh_batch_privacy_test")
    original_disable = logging.root.manager.disable
    states = []

    def private_parse():
        with engine._silenced_logs():
            states.append(private_parse_logging_active())
            logger.warning(SYNTHETIC_MARKER)
            private_started.set()
            assert live_finished.wait(5)

    with caplog.at_level(logging.WARNING, logger="hh_batch_privacy_test"):
        thread = threading.Thread(target=private_parse)
        thread.start()
        try:
            assert private_started.wait(5)
            assert not private_parse_logging_active()
            assert logging.root.manager.disable == original_disable
            logger.warning("synthetic live import")
        finally:
            live_finished.set()
            thread.join(5)
    assert not thread.is_alive()
    assert states == [True]
    assert "synthetic live import" in caplog.text
    assert SYNTHETIC_MARKER not in caplog.text
    assert logging.root.manager.disable == original_disable
