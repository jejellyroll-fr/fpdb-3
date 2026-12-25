"""Observation must preserve parser output on tracked regression fixtures."""

from pathlib import Path

import pytest

from fpdb_3_legacy.anonymize_hh import _temp_config
from fpdb_3_legacy.parser_registry import get_parser_class
from tests.helpers.parser_regression import _stable, file_snapshot
from tests.test_phenom_converter import HISTORY

ROOT = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "hands"


def snapshot(parser):
    hands = parser.getProcessedHands()
    return (
        file_snapshot(hands),
        [_stable((hand.holecards, hand.stacks, hand.sitout)) for hand in hands],
        parser.numErrors,
        parser.numPartial,
        parser.numSkipped,
    )


@pytest.mark.parametrize(
    ("room", "relative"),
    [
        ("PokerStars", "pokerstars/holdem/cash_nl_6max.txt"),
        ("PokerStars", "pokerstars/holdem/omaha_hilo.txt"),
        ("PokerStars", "pokerstars/stud/7stud.txt"),
        ("PokerStars", "pokerstars/stud/razz.txt"),
        ("PokerStars", "pokerstars/draw/5card_draw.txt"),
        ("PokerStars", "pokerstars/draw/triple_draw.txt"),
        ("PokerStars", "pokerstars/draw/badugi.txt"),
        ("PokerStars", "pokerstars/mixed/horse.txt"),
        ("Winamax", "winamax/nlhe_cash.txt"),
        ("Winamax", "winamax/plo_escape_splash.txt"),
        ("Unibet", "unibet/manual_export_plo_cash_sitting_out_2026.txt"),
        ("iPoker", "ipoker/cash_modern.txt"),
        ("PartyPoker", "partypoker/stud/7stud.txt"),
        ("Winning", "winning/modern_cash.txt"),
        ("Phenom", None),
    ],
)
def test_observation_preserves_parser_results(tmp_path, room, relative):
    config = _temp_config(tmp_path)
    if relative is None:
        path = tmp_path / "synthetic.txt"
        path.write_text(HISTORY, encoding="utf-8")
    else:
        path = ROOT / relative
    converter = get_parser_class(room)
    events = []
    control = converter(config=config, in_path=str(path))
    observed = converter(
        config=config,
        in_path=str(path),
        seat_observer=lambda *event: events.append(event),
    )
    assert control.getProcessedHands()
    assert events
    assert snapshot(observed) == snapshot(control)
