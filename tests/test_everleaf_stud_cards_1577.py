"""Visibility of native Everleaf Stud deals, independently read from the text."""

import re
from pathlib import Path

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.EverleafToFpdb import Everleaf

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / "regression-test-files/cash/Everleaf/Stud/7-Stud-EUR-0.05-0.10.201108-new-format.txt"


def test_native_stud_deals_keep_door_and_private_seventh():
    raw = FILE.read_bytes().decode("cp1252")
    native = raw.split("Everleaf Gaming Game #")[1:]
    hands = Everleaf(Config(), str(FILE), autostart=True).getProcessedHands()
    assert len(hands) == len(native) == 6
    markers = {
        "** Dealing down cards **": "THIRD",
        "** Dealing 4th Street **": "FOURTH",
        "** Dealing 5th Street **": "FIFTH",
        "** Dealing 6th Street **": "SIXTH",
        "** Dealing River **": "SEVENTH",
    }
    for hand, text in zip(hands, native, strict=True):
        street = None
        for line in text.splitlines():
            if line in markers:
                street = markers[line]
            match = re.fullmatch(r"Dealt to (.+?) \[ (.*?) \]\.", line)
            if not match:
                continue
            player, raw_cards = match.groups()
            cards = raw_cards.split(", ")
            opened, closed = hand.holecards[street].get(player, (None, None))
            assert opened is not None
            if street == "SEVENTH":
                assert opened == []
                assert closed == cards
            elif street == "THIRD" and len(cards) == 3:
                assert opened == cards[2:]
                assert closed == cards[:2]
            else:
                assert opened == cards
                if street == "THIRD" and player == hand.hero:
                    assert not closed


def test_future_private_card_never_enters_earlier_street():
    hand = Everleaf(Config(), str(FILE), autostart=True).getProcessedHands()[1]
    assert hand.hero == "EricBlade"
    assert hand.holecards["THIRD"]["EricBlade"] == [["Ks"], ["5c", "4d"]]
    assert hand.holecards["SEVENTH"]["EricBlade"] == [[], ["Js"]]
    for street in ("THIRD", "FOURTH", "FIFTH", "SIXTH"):
        assert "Js" not in sum(hand.holecards[street]["EricBlade"], [])
