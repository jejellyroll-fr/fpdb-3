"""Contract tests for scoped anonymizer parsing, using synthetic identities only."""

import pytest

from fpdb_3_legacy import anonymize_hh
from fpdb_3_legacy.Hand import Hand


class SyntheticConverter:
    def __init__(self, *, seat_observer, error_handler, **kwargs):
        self.error_handler = error_handler
        self.numErrors = 0
        self.numPartial = 0
        first, second = object(), object()
        seat_observer(first, 1, "synthetic_alpha", "100", None, False)
        seat_observer(first, 2, "synthetic_sitting", None, None, True)
        seat_observer(second, 2, "synthetic_alpha", "0", None, False)

    def getProcessedHands(self):
        return []


def test_scoped_parse_preserves_unadmitted_names_and_seat_changes(tmp_path):
    original = Hand.addPlayer
    result = anonymize_hh._parse(SyntheticConverter, object(), tmp_path / "synthetic.txt")
    assert result.seated == ["synthetic_alpha", "synthetic_sitting"]
    assert Hand.addPlayer is original


@pytest.mark.parametrize("second_seat,second_name", [(1, "synthetic_beta"), (2, "synthetic_alpha")])
def test_scoped_parse_rejects_conflicting_seats(tmp_path, second_seat, second_name):
    class ConflictingConverter(SyntheticConverter):
        def __init__(self, *, seat_observer, **kwargs):
            token = object()
            seat_observer(token, 1, "synthetic_alpha", "100", None, False)
            seat_observer(token, second_seat, second_name, "100", None, False)
            self.numErrors = self.numPartial = 0

    with pytest.raises(ValueError, match="conflicting seat identities"):
        anonymize_hh._parse(ConflictingConverter, object(), tmp_path / "synthetic.txt")


def test_scoped_parse_creates_a_fresh_error_handler_per_invocation(tmp_path):
    handlers = []

    class RecordingConverter(SyntheticConverter):
        def __init__(self, **kwargs):
            handlers.append(kwargs["error_handler"])
            super().__init__(**kwargs)

    for _ in range(2):
        anonymize_hh._parse(RecordingConverter, object(), tmp_path / "synthetic.txt")
    assert handlers[0] is not handlers[1]


def test_private_parse_does_not_expose_converter_exception(tmp_path):
    def failing_converter(**kwargs):
        raise RuntimeError("SYNTH_PRIVATE_EXCEPTION")

    with pytest.raises(ValueError, match="private hand parsing failed") as error:
        anonymize_hh._parse(failing_converter, object(), tmp_path / "SYNTH_PRIVATE_PATH")
    assert "SYNTH_PRIVATE" not in str(error.value)
    assert error.value.__suppress_context__
