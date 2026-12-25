"""Compare native Stud action order with the imported street ledger."""

import re
import shutil
from pathlib import Path

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.EverleafToFpdb import Everleaf

ROOT = Path(__file__).resolve().parents[1]
STUD = ROOT / "regression-test-files/cash/Everleaf/Stud"
STREETS = ("THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH")
MARKERS = {
    "** dealing down cards **": "THIRD",
    "**** dealing 4th street ****": "FOURTH",
    "** dealing 4th street **": "FOURTH",
    "**** dealing 5th street ****": "FIFTH",
    "** dealing 5th street **": "FIFTH",
    "**** dealing 6th street ****": "SIXTH",
    "** dealing 6th street **": "SIXTH",
    "**** dealing river ****": "SEVENTH",
    "** dealing river **": "SEVENTH",
}
ACTION = re.compile(r"^(.+?):? (posts bring-in|completes|bets|calls|raises|checks|folds)\b")


def source_actions(text):
    """Read the explicit native action lines in their original order."""
    actions = {street: [] for street in STREETS}
    street = None
    for line in text.splitlines():
        marker = MARKERS.get(line.strip().lower())
        if marker:
            street = marker
            continue
        match = ACTION.match(line)
        if street and match:
            name, verb = match.groups()
            actions[street].append((name.rstrip(":"), "bringin" if verb == "posts bring-in" else verb))
    return actions


@pytest.mark.parametrize(
    "filename,expected_hands",
    [
        ("7-Stud-USD-0.05-0.10.201107.txt", 19),
        ("7-Stud-EUR-0.05-0.10.201108-new-format.txt", 6),
    ],
)
def test_native_stud_action_order(filename, expected_hands, tmp_path):
    config_path = tmp_path / "HUD_config.xml"
    shutil.copy(ROOT / "HUD_config.xml.example", config_path)
    hands = Everleaf(Config(file=str(config_path)), str(STUD / filename), autostart=True).getProcessedHands()
    assert len(hands) == expected_hands
    for hand in hands:
        expected = source_actions(hand.handText)
        actual = {street: [(action[0], action[1]) for action in hand.actions.get(street, [])] for street in STREETS}
        assert actual == expected, hand.handid
