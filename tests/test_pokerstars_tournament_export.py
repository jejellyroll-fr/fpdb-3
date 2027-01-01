"""Checked tournament exports from multiple room formats."""

from pathlib import Path

import pytest

from fpdb_3_legacy.CoinPokerToFpdb import CoinPoker
from fpdb_3_legacy.pokerstars_export import ExportError, export_file, export_hand
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "regression-test-files/tour"


@pytest.mark.parametrize(("room", "filename"), [
    ("GGPoker", "NLHE-8max-MTT-USD-1050-202104.extra.space.txt"),
    ("Winamax", "NLHE-10max-FREE-201207.Ticket.only.txt"),
    ("iPoker", "NLHE-EUR-MTT-30-201302.slight.format.change.txt"),
    ("PartyPoker", "LHE-Freeroll-MTT-201207.txt"),
])
def test_tournament_file_export(room, filename, tmp_path, legacy_config):
    destination = tmp_path / "stars.txt"
    manifest = export_file(FIXTURES / room / "Flop" / filename, destination, legacy_config, room)
    restored = PokerStars(legacy_config, in_path=str(destination), autostart=True).getProcessedHands()
    assert len(restored) == len(manifest["hands"]) > 0
    assert all(hand.gametype["type"] == "tour" and hand.tourNo for hand in restored)
    assert manifest["source_room"] == room


def synthetic_tournament(config):
    source = """CoinPoker Hand #92003001: Tournament #123456, ₮5+₮0.50 Synthetic Hold'em No Limit (5/10 ante 1 play) - 2026/01/01 12:00:00 UTC
Table 'Synthetic Table' 2-max Seat #1 is the button
Seat 1: Alpha (100 in chips)
Seat 2: Beta (100 in chips)
Alpha: posts the ante 1
Beta: posts the ante 1
Alpha: posts small blind 5
Beta: posts big blind 10
*** HOLE CARDS ***
Dealt to Alpha [As Kc]
Alpha: calls 5
Beta: checks
*** FLOP *** [2c 3d 4h]
Alpha: checks
Beta: checks
*** TURN *** [2c 3d 4h] [5s]
Alpha: checks
Beta: checks
*** RIVER *** [2c 3d 4h 5s] [9c]
Alpha: checks
Beta: checks
Alpha collected 22 from pot
*** SUMMARY ***
Total pot 22 | Rake 0
Board [2c 3d 4h 5s 9c]
"""
    return CoinPoker(config, in_path="synthetic.txt", autostart=False).processHand(source)


@pytest.mark.parametrize("kind", ["cash", "knockout", "unknown", "free"])
def test_tournament_metadata_roundtrip(legacy_config, kind):
    hand = synthetic_tournament(legacy_config)
    if kind == "knockout":
        hand.isKO, hand.koBounty = True, 200
    elif kind == "unknown":
        hand.buyin = hand.fee = hand.buyinCurrency = None
    elif kind == "free":
        hand.buyin = hand.fee = 0
        hand.buyinCurrency = "FREE"
    text = export_hand(hand, legacy_config)
    restored = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False).processHand(text)
    assert restored.tablename == hand.tablename
    assert restored.tourNo == hand.tourNo
    assert restored.koBounty == hand.koBounty
    assert restored.isKO == hand.isKO
    assert restored.totalpot == hand.totalpot
    if kind == "knockout":
        assert "$3+$2+$0.5" in text.splitlines()[0]
        assert (restored.buyin, restored.fee) == (500, 50)


@pytest.mark.parametrize("field,value", [("isProgressive", True), ("buyinCurrency", "FPP"), ("tourNo", "opaque-id")])
def test_refuses_unrepresentable_tournament(legacy_config, field, value):
    hand = synthetic_tournament(legacy_config)
    setattr(hand, field, value)
    with pytest.raises(ExportError, match="Only complete"):
        export_hand(hand, legacy_config)


def test_refuses_auto_balanced_tournament_with_inconsistent_contributions(legacy_config):
    hand = synthetic_tournament(legacy_config)
    hand.pot.committed["Alpha"] += 1
    with pytest.raises(ExportError, match="contributions do not match"):
        export_hand(hand, legacy_config)


@pytest.mark.parametrize("field,value", [
    ("koCounts", {"Alpha": 1}), ("koWinnings", {"Alpha": 100}),
    ("tourneyRanks", {"Alpha": 2}), ("tourneyWinnings", {"Alpha": 100}),
    ("tourneyWinningsCurrency", {"Alpha": "USD"}),
])
def test_refuses_unrepresentable_awards(legacy_config, field, value):
    hand = synthetic_tournament(legacy_config)
    setattr(hand, field, value)
    with pytest.raises(ExportError, match="Only complete"):
        export_hand(hand, legacy_config)
