"""A rejected validation parse must not alter live importer error history."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.hh_batch import engine
from fpdb_3_legacy.ImprovedErrorHandler import get_improved_error_handler
from tests.helpers.hh_synthetic import HOLDEM_HAND


def test_rejected_converter_does_not_retain_private_errors(tmp_path, caplog):
    source = tmp_path / "SYNTH_PRIVATE_FILENAME.txt"
    source.write_text(HOLDEM_HAND.replace("*** HOLE CARDS ***\n", "", 1), encoding="utf-8")
    shared = get_improved_error_handler()
    before = deepcopy(shared.error_history)
    run = SimpleNamespace(checkpoint=lambda: None)
    with pytest.raises(engine._Unreadable):
        engine._convert(run, engine._config(tmp_path / "config"), "PokerStars", source)
    assert shared.error_history == before
    assert source.name not in caplog.text
