"""Contract tests for scoped anonymizer parsing, using synthetic identities only."""

from types import SimpleNamespace

import pytest

from fpdb_3_legacy import anonymize_hh
from fpdb_3_legacy.Hand import Hand


def synthetic_converter(*, seat_observer, error_handler, **_kwargs):
    first, second = object(), object()
    seat_observer(first, 1, "synthetic_alpha", "100", None, False)
    seat_observer(first, 2, "synthetic_sitting", None, None, True)
    seat_observer(second, 2, "synthetic_alpha", "0", None, False)
    return SimpleNamespace(error_handler=error_handler, numErrors=0, numPartial=0, getProcessedHands=lambda: [])


def test_scoped_parse_preserves_unadmitted_names_and_seat_changes(tmp_path):
    original = Hand.addPlayer
    result = anonymize_hh._parse(synthetic_converter, object(), tmp_path / "synthetic.txt")
    assert result.seated == ["synthetic_alpha", "synthetic_sitting"]
    assert Hand.addPlayer is original


@pytest.mark.parametrize("second_seat,second_name", [(1, "synthetic_beta"), (2, "synthetic_alpha")])
def test_scoped_parse_rejects_conflicting_seats(tmp_path, second_seat, second_name):
    def conflicting_converter(*, seat_observer, **_kwargs):
        token = object()
        seat_observer(token, 1, "synthetic_alpha", "100", None, False)
        seat_observer(token, second_seat, second_name, "100", None, False)
        return SimpleNamespace(numErrors=0, numPartial=0, getProcessedHands=lambda: [])

    with pytest.raises(ValueError, match="conflicting seat identities"):
        anonymize_hh._parse(conflicting_converter, object(), tmp_path / "synthetic.txt")


def test_scoped_parse_creates_a_fresh_error_handler_per_invocation(tmp_path):
    handlers = []

    def recording_converter(**kwargs):
        handlers.append(kwargs["error_handler"])
        return synthetic_converter(**kwargs)

    for _ in range(2):
        anonymize_hh._parse(recording_converter, object(), tmp_path / "synthetic.txt")
    assert handlers[0] is not handlers[1]


def test_private_parse_does_not_expose_converter_exception(tmp_path):
    def failing_converter(**kwargs):
        kwargs["seat_observer"](object(), 1, "SYNTH_PRIVATE_NAME", "10", None, False)
        raise RuntimeError("SYNTH_PRIVATE_EXCEPTION")

    with pytest.raises(ValueError, match="private hand parsing failed") as error:
        anonymize_hh._parse(failing_converter, object(), tmp_path / "SYNTH_PRIVATE_PATH")
    assert "SYNTH_PRIVATE" not in str(error.value)
    assert error.value.__suppress_context__
    assert error.value.__context__ is None
    traceback = error.value.__traceback__
    while traceback and traceback.tb_frame.f_code.co_name != "_parse":
        traceback = traceback.tb_next
    assert traceback is not None
    assert not {"path", "config", "converter", "record", "seated", "identities", "evidence"}.intersection(traceback.tb_frame.f_locals)


def test_private_parse_cancellation_releases_private_state(tmp_path):
    from asyncio import CancelledError

    def cancelled_converter(**kwargs):
        kwargs["seat_observer"](object(), 1, "SYNTH_PRIVATE_NAME", "10", None, False)
        raise CancelledError("SYNTH_PRIVATE_CANCEL")

    with pytest.raises(CancelledError) as error:
        anonymize_hh._parse(cancelled_converter, object(), tmp_path / "SYNTH_PRIVATE_PATH")
    assert str(error.value) == ""
    assert error.value.__context__ is None
    traceback = error.value.__traceback__
    while traceback and traceback.tb_frame.f_code.co_name != "_parse":
        traceback = traceback.tb_next
    assert traceback is not None
    assert not {"path", "config", "converter", "record", "seated", "identities", "evidence"}.intersection(traceback.tb_frame.f_locals)


@pytest.mark.parametrize("stage", ["hands", "counts"])
@pytest.mark.parametrize("cancelled", [False, True])
def test_private_parse_redacts_result_accessor_failures(tmp_path, stage, cancelled):
    from asyncio import CancelledError

    def fail():
        if cancelled:
            raise CancelledError("SYNTH_PRIVATE_ACCESSOR")
        raise RuntimeError("SYNTH_PRIVATE_ACCESSOR")

    class BrokenResult:
        @property
        def numErrors(self):  # pylint: disable=invalid-name
            return fail() if stage == "counts" else 0

        def getProcessedHands(self):  # pylint: disable=invalid-name
            return fail() if stage == "hands" else []

    def converter(**kwargs):
        kwargs["seat_observer"](object(), 1, "SYNTH_PRIVATE_NAME", "10", None, False)
        return BrokenResult()

    expected = CancelledError if cancelled else ValueError
    with pytest.raises(expected) as error:
        anonymize_hh._parse(converter, object(), tmp_path / "SYNTH_PRIVATE_PATH")
    assert "SYNTH_PRIVATE" not in str(error.value)
    assert error.value.__context__ is None
    traceback = error.value.__traceback__
    while traceback and traceback.tb_frame.f_code.co_name != "_parse":
        traceback = traceback.tb_next
    assert traceback is not None
    assert not {"path", "config", "converter", "record", "seated", "identities", "evidence", "parser", "hands"}.intersection(traceback.tb_frame.f_locals)
