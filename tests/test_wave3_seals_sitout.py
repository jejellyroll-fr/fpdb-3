"""Explicit Seals With Clubs sit-outs cannot respond to a bet."""

from pathlib import Path

from fpdb_3_legacy.raise_eligibility import hand_decision_timeline
from fpdb_3_legacy.SealsWithClubsToFpdb import SealsWithClubs
from tests.test_raise_eligibility import _Config


def test_public_seals_sitting_out_seat_is_preserved_as_inactive(monkeypatch):
    path = (
        Path(__file__).resolve().parents[1] / "regression-test-files/cash/SealsWithClubs/Flop/"
        "NLHE-6max-mBTC-0.50-1.00-201310.sitting.out.txt"
    )
    parser = SealsWithClubs(config=_Config())
    parser.obs, parser.index = path.read_text(encoding="utf-8"), 0
    monkeypatch.setattr(parser, "readFile", lambda: True)
    hand = parser.processHand(parser.allHandsAsList()[0])
    assert next(seat[3] for seat in hand._source_seats if seat[1] == "Player2") is True
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is not None
    assert all("Player2" not in decision.responders for decision in timeline.decisions.values())


def test_modern_seals_seat_line_captures_sitout_suffix():
    line = "Seat 3: Ghost (100 in chips) - sitting out"
    match = SealsWithClubs.re_PlayerInfo.search(line)
    assert match is not None
    assert match.group("SITOUT") is not None
    active = SealsWithClubs.re_PlayerInfo.search("Seat 2: Active (100 in chips)")
    assert active is not None
    assert active.group("SITOUT") is None
