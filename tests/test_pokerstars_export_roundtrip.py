"""Room histories exported in PokerStars format retain their hand data."""

from pathlib import Path

import pytest

from fpdb_3_legacy.CoinPokerToFpdb import CoinPoker
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.pokerstars_export import export_file, export_hand
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

ROOT = Path(__file__).resolve().parents[1]
COIN_FILES = sorted((ROOT / "regression-test-files/cash/CoinPoker/Flop").glob("*.txt"))


def boards(hand):
    return tuple(
        tuple(hand.board.get(f"{street}{run}") or hand.board.get(street) or ())
        for run in (1, 2)
        for street in ("FLOP", "TURN", "RIVER")
    )


def actions(hand):
    return {
        street: hand.actions.get(street) or hand.actions.get(f"{street}1") or []
        for street in ("PREFLOP", "FLOP", "TURN", "RIVER")
    }


@pytest.mark.parametrize("source", COIN_FILES, ids=lambda path: path.stem)
def test_coinpoker_export_roundtrip(source, legacy_config):
    parser = CoinPoker(legacy_config, in_path=str(source), autostart=True)
    hands = parser.getProcessedHands()
    assert hands
    for hand in hands:
        output = export_hand(hand, legacy_config)
        restored = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False).processHand(output)
        assert restored.handid == hand.handid
        assert restored.players == hand.players
        assert restored.holecards == hand.holecards
        assert boards(restored) == boards(hand)
        assert actions(restored) == actions(hand)
        assert restored.totalpot == hand.totalpot
        assert restored.rake == hand.rake
        assert restored.collectees == hand.collectees
        assert restored.cashOutAmounts == hand.cashOutAmounts
        assert restored.cashOutFees == hand.cashOutFees


def test_coinpoker_file_export_keeps_provenance(tmp_path, legacy_config):
    destination = tmp_path / "converted.txt"
    manifest = export_file(COIN_FILES[0], destination, legacy_config, "CoinPoker")
    assert manifest["source_room"] == "CoinPoker"
    assert manifest["kind"] == "converted"
    assert destination.with_name(destination.name + ".provenance.json").is_file()
    restored = PokerStars(legacy_config, in_path=str(destination), autostart=True).getProcessedHands()
    assert len(restored) == len(manifest["hands"])
