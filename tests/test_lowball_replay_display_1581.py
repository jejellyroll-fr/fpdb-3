"""Show calculated stud lows only from complete, publicly revealed cards."""

from types import SimpleNamespace

import pytest

from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.lowball_value import stud_lowball_showdown

CARDS = "As 2d 3c 4h 5s 7c Kd".split()


@pytest.mark.parametrize(("variant", "category"), [("27_razz", "NoPair"), ("razz", "NoPair")])
def test_complete_stud_evidence_keeps_rule_and_cutoff(variant, category):
    result = stud_lowball_showdown(CARDS, variant)
    assert result.result.category == category
    assert result.rule == ("27" if variant == "27_razz" else "a5")
    assert (result.cutoff, result.source, result.component_id) == (7, "known_cards", "low")
    assert stud_lowball_showdown(CARDS[:6], variant) is None
    assert stud_lowball_showdown([*CARDS[:6], "0x"], variant) is None
    assert stud_lowball_showdown([*CARDS[:6], CARDS[0]], variant) is None
    assert stud_lowball_showdown(CARDS, "studhilo") is None


def test_showdown_preserves_room_text_and_does_not_expose_mucks():
    hand = SimpleNamespace(gametype={"category": "27_razz"}, showdownStrings={"Shown": "Room description"},
                           collectees={"Shown": 10}, shown={"Shown", "Muck", "Partial"}, mucked={"Muck"})
    frame = SimpleNamespace(players=[SimpleNamespace(name=name, holecards=cards, action="calls") for name, cards in
                                     (("Shown", CARDS), ("Muck", CARDS), ("Partial", CARDS[:6]), ("Hidden", CARDS))])
    viewer = SimpleNamespace(replay_model=SimpleNamespace(hand=hand), _frame_from_state=lambda state: frame)
    entries = GuiReplayer._showdown_result_items(viewer, [SimpleNamespace(ended=True)])
    assert len(entries) == 1
    text = entries[0][1]
    assert "Shown" in text and "Room description" in text and "2-7 low" in text
    assert "Calculated low" in text
    assert all(name not in text for name in ("Muck", "Partial", "Hidden"))
