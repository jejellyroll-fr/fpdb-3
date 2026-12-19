"""Bovada fixed-limit stakes derivation (#1315).

The corpus round-trip stage measured file-wide refusals in Bovada old formats
whose native hands are internally consistent: the parser derived gametype
sb/bb from the wrong lim_blinds row, and the exporter maps those values
straight into PHH small_bet/big_bet (phh_export.py:415-418), so the importer
refused legal native amounts.

Root cause chain, measured:

- re_stakes (BovadaToFpdb.py:256) requires spaces around the dashes, so
  "LHE-USD-8-16-…" filenames never match and mg["BB"] stays None for these
  cash hands;
- _extractBlindsFromContent then fills bb from the POSTED big-blind line;
- _adjustFixedLimitBlinds looks up lim_blinds[bb], but the table is keyed by
  BIG BET ("16.00" -> ("4.00", "8.00") are the blinds of an 8/16 game), so a
  posted $8 big blind selects the 4/8 row and gametype becomes sb=2.00/bb=4.00
  — half the true $4/$8;
- when filename stakes DO match (spaces present), mg["BB"] is already a bet
  level and the existing key is correct, so the fix must distinguish the source.

These tests are the red proof: on the unfixed code the gametype assertion and
every round-trip assertion below fail; with the fix they pass.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from fpdb_3_legacy import phh_export, phh_import
from fpdb_3_legacy.BovadaToFpdb import Bovada
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Exceptions import FpdbParseError

OLD_FILE = Path("regression-test-files/cash/Bovada/Flop/LHE-USD-8-16-201204.old.format.txt")

# Hands measured on the unfixed code: all refused at base, all match with the fix.
# bet-size refusals, blind-vs-small_bet refusals, pot-conservation refusals.
ROUND_TRIP_HANDS = (
    "2596817243",  # #263  bet size: 'p2 cbr 16' goes to 12.0
    "2596818978",  # #279  bet size: 'p2 cbr 16' goes to 12.0
    "2596780364",  # #23   big blind 8 is not the fixed-limit small bet 4.0
    "2596780411",  # #24   big blind 8 is not the fixed-limit small bet 4.0
    "2596792245",  # #99   12 is collected from a pot of 8
    "2596809226",  # #209  12 is collected from a pot of 8
)


def _hand(path: Path, handid: str):
    parser = Bovada(config=Config(), in_path=str(path), autostart=True)
    for hand in parser.getProcessedHands():
        if hand.handid == handid:
            return hand
    raise AssertionError(f"hand {handid} not found in {path}")


def _adjust(info: dict, mg: dict, hand_text: str) -> dict:
    parser = Bovada(config=Config(), in_path=str(OLD_FILE), autostart=False)
    parser._adjustFixedLimitBlinds(info, mg, hand_text)
    return info


BLIND_LINES = "Small Blind : Ante/Small Blind $4\nBig Blind : Big blind/Bring in $8\n"


def test_content_extracted_posted_blind_keys_the_table_by_big_bet() -> None:
    """A bb read from the posted-blind lines is a blind, so the lim_blinds key is 2x it.

    Posted blinds $4/$8 belong to an 8/16 game: lim_blinds["16.00"] = ("4.00", "8.00").
    The unfixed code looks up lim_blinds["8.00"] and returns the 4/8 row instead.
    """
    info = {"limitType": "fl", "type": "ring", "sb": None, "bb": None}
    _adjust(info, {}, BLIND_LINES)

    assert info["sb"] == "4.00"
    assert info["bb"] == "8.00"


def test_filename_stakes_are_already_bet_levels_and_key_the_table_directly() -> None:
    """A bb from the filename/header stakes is a bet level; the existing key is right.

    Pins the non-regression half of the source distinction: mg["BB"] set means the
    lookup key is the value itself, not twice it.
    """
    info = {"limitType": "fl", "type": "ring", "sb": "8", "bb": "16"}
    _adjust(info, {"SB": "8", "BB": "16"}, "")

    assert info["sb"] == "4.00"
    assert info["bb"] == "8.00"


def test_unknown_big_bet_still_raises() -> None:
    """A posted big blind with no lim_blinds row for twice its value still refuses."""
    info = {"limitType": "fl", "type": "ring", "sb": None, "bb": None}
    with pytest.raises(FpdbParseError):
        _adjust(info, {}, "Big Blind : Big blind/Bring in $7\n")


def test_the_derived_gametype_matches_the_native_blinds() -> None:
    """Hand 2596817243 posts blinds $4/$8; the gametype must say 4.00/8.00, not 2.00/4.00."""
    hand = _hand(OLD_FILE, "2596817243")

    assert hand.gametype["sb"] == "4.00"
    assert hand.gametype["bb"] == "8.00"


@pytest.mark.parametrize("handid", ROUND_TRIP_HANDS)
def test_the_refused_hands_round_trip_to_match(handid: str, tmp_path: Path) -> None:
    """Each hand the unfixed code refuses must export, re-import and compare equal.

    Red proof for #1315: on the unfixed code the export or the re-import refuses
    every one of these hands (bet-size, blind-vs-small_bet and pot-conservation
    messages); with the stakes derivation fixed they all compare equal.
    """
    hand = _hand(OLD_FILE, handid)

    exported = phh_export.export_hand_to_phh(hand)
    document_path = tmp_path / f"{handid}.phh"
    document_path.write_text(exported, encoding="utf-8")
    items = list(phh_import.iter_documents(document_path))
    document = next((item for item in items if isinstance(item, phh_import.PHHDocument)), None)
    assert document is not None, f"re-import refused hand {handid}: {items}"

    rebuilt = phh_import.build_hand(document)
    assert phh_export.compare_native_round_trip(hand, rebuilt) is None
