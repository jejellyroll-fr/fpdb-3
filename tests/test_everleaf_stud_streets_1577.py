"""Independent street boundaries for the two native Everleaf Stud formats."""

from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.EverleafToFpdb import Everleaf

ROOT = Path(__file__).resolve().parents[1] / "regression-test-files/cash/Everleaf/Stud"
FILES = [
    ("7-Stud-USD-0.05-0.10.201107.txt", 14),
    ("7-Stud-EUR-0.05-0.10.201108-new-format.txt", 6),
]


class HandStub:
    def __init__(self, text):
        self.handText = text  # pylint: disable=invalid-name
        self.gametype = {"base": "stud"}
        self.streets = {}

    def addStreets(self, match):  # pylint: disable=invalid-name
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


@pytest.mark.parametrize(
    ("filename", "number", "expected", "returned"),
    [
        (
            FILES[1][0],
            "295679510",
            {
                "THIRD": [("EricBlade", "bringin"), ("MOURINHO_", "completes"), ("EricBlade", "calls")],
                "FOURTH": [("MOURINHO_", "bets"), ("EricBlade", "folds")],
            },
            {"MOURINHO_": Decimal("0.05")},
        ),
        (
            FILES[1][0],
            "295679620",
            {
                "THIRD": [
                    ("MOURINHO_", "bets"),
                    ("EricBlade", "raises"),
                    ("MOURINHO_", "raises"),
                    ("EricBlade", "calls"),
                ],
                "FOURTH": [("EricBlade", "bets"), ("MOURINHO_", "calls")],
                "FIFTH": [("EricBlade", "checks"), ("MOURINHO_", "checks")],
                "SIXTH": [("EricBlade", "checks"), ("MOURINHO_", "checks")],
                "SEVENTH": [("EricBlade", "checks"), ("MOURINHO_", "checks")],
            },
            {},
        ),
        (
            FILES[0][0],
            "285997460",
            {
                "THIRD": [("Player2", "bringin"), ("Player3", "folds"), ("Player4", "calls"), ("Player1", "folds")],
                "FOURTH": [("Player4", "checks"), ("Player2", "checks")],
                "FIFTH": [("Player4", "checks"), ("Player2", "checks")],
                "SIXTH": [("Player2", "checks"), ("Player4", "bets"), ("Player2", "folds")],
            },
            {"Player4": Decimal("0.10")},
        ),
    ],
)
def test_native_early_fold_showdown_and_uncalled_bet(filename, number, expected, returned):
    hands = Everleaf(Config(), str(ROOT / filename), autostart=True).getProcessedHands()
    hand = next(hand for hand in hands if hand.handid == number)
    assert {
        street: [(action[0], action[1]) for action in hand.actions[street]]
        for street in ("THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH")
        if hand.actions[street]
    } == expected
    assert hand.pot.returned == returned
