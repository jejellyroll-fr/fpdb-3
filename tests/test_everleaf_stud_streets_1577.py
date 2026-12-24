"""Independent street boundaries for the two native Everleaf Stud formats."""

from pathlib import Path

import pytest

from fpdb_3_legacy.EverleafToFpdb import Everleaf

ROOT = Path(__file__).resolve().parents[1] / "regression-test-files/cash/Everleaf/Stud"
FILES = [
    ("7-Stud-USD-0.05-0.10.201107.txt", 14),
    ("7-Stud-EUR-0.05-0.10.201108-new-format.txt", 6),
]


class HandStub:
    def __init__(self, text):
        self.handText = text
        self.gametype = {"base": "stud"}
        self.streets = {}

    def addStreets(self, match):
        assert match is not None, "unexpected rejected hand"
        self.streets.update(match.groupdict())


@pytest.mark.parametrize("filename,expected", FILES)
def test_native_streets_match_independent_line_ledger(filename, expected):
    raw = (ROOT / filename).read_bytes().decode("cp1252", errors="replace")
    hands = ["Everleaf Gaming Game #" + part for part in raw.split("Everleaf Gaming Game #")[1:]]
    fourth_count = 0
    markers = {
        "** Dealing down cards **": "THIRD",
        "**** dealing 4th street ****": "FOURTH",
        "** Dealing 4th Street **": "FOURTH",
        "**** dealing 5th street ****": "FIFTH",
        "** Dealing 5th Street **": "FIFTH",
        "**** dealing 6th street ****": "SIXTH",
        "** Dealing 6th Street **": "SIXTH",
        "**** dealing river ****": "SEVENTH",
        "** Dealing River **": "SEVENTH",
    }
    for raw_hand in hands:
        # Handwritten marker vocabulary provides an oracle independent of the parser.
        ledger = {"ANTES": []}
        current = "ANTES"
        for line in raw_hand.splitlines():
            if line in markers:
                current = markers[line]
                ledger[current] = []
            else:
                ledger[current].append(line)
        hand = HandStub(raw_hand)
        Everleaf.markStreets(None, hand)
        fourth_count += "FOURTH" in hand.streets
        assert set(hand.streets) == set(ledger)
        for street, lines in ledger.items():
            # Compare ordered actions and dealt-card records, including seventh street.
            assert relevant(hand.streets[street].splitlines()) == relevant(lines)
    assert fourth_count == expected


def relevant(rows):
    return [
        r
        for r in rows
        if r.startswith("Dealt to ")
        or any(
            word in r for word in (" bets", " calls", " raises", " checks", " folds", " completes", " posts bring-in")
        )
    ]


@pytest.mark.parametrize(
    "tail",
    [
        "** Dealing 5th Street **\nA checks",
        "** Dealing 4th Street **\nA checks\n** Dealing 4th Street **\nA folds",
        "** Dealing 4th Street *\nA checks",
    ],
)
def test_malformed_street_boundaries_rejected(tail):
    hand = HandStub("** Dealing down cards **\nA calls\n" + tail)
    with pytest.raises(AssertionError, match="unexpected rejected hand"):
        Everleaf.markStreets(None, hand)
