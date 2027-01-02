"""PokerStars public bring-in rules, with synthetic ante and seat evidence."""

from types import SimpleNamespace

import pytest

from fpdb_3_legacy.research_stud_first_in import stud_first_in_for_hand
from fpdb_3_legacy.stud_cfi import audit_stud_bring_in, stud_bring_in_policy


@pytest.mark.parametrize(
    ("variant", "doors", "poster"),
    [
        ("studhi", {"A": "2h", "B": "2c", "C": "As"}, "B"),
        ("studhilo", {"A": "2h", "B": "2c", "C": "As"}, "B"),
        ("razz", {"A": "Ks", "B": "Kc", "C": "Ah"}, "A"),
    ],
)
def test_stars_rules_require_ante_evidence(variant, doors, poster):
    policy = stud_bring_in_policy("PokerStars.COM", variant)
    assert policy and policy.provenance.startswith("https://www.pokerstars.com/")
    assert audit_stud_bring_in(doors, poster, policy).reason == "ante_status_unknown"
    result = audit_stud_bring_in(doors, poster, policy, ante_all_in={poster: False})
    assert result.matches is True
    assert stud_bring_in_policy("PokerStars.FR", variant) is None


def test_ante_all_in_moves_clockwise_and_requires_seat_evidence():
    policy = stud_bring_in_policy("PokerStars.COM", "studhi")
    doors = {"A": "2c", "B": "7h", "C": "Ks"}
    antes = {"A": True, "B": True, "C": False}
    assert audit_stud_bring_in(doors, "C", policy, ante_all_in=antes).reason == "seat_order_unknown"
    order = ("B", "C", "A")
    result = audit_stud_bring_in(doors, "C", policy, ante_all_in=antes, clockwise_order=order)
    assert result.expected == "C" and result.matches is True
    assert audit_stud_bring_in(doors, "C", policy, ante_all_in={"A": True},
                               clockwise_order=order).reason == "ante_status_unknown"
    assert audit_stud_bring_in(doors, "C", policy, ante_all_in=dict.fromkeys(doors, True),
                               clockwise_order=order).reason == "no_eligible_poster"


def test_ledger_uses_only_public_doors_and_explicit_ante_status():
    hand = SimpleNamespace(
        handid="synthetic", gametype={"category": "studhi", "limitType": "fl"},
        actionStreets=["BLINDSANTES", "THIRD"], actions={"THIRD": [("B", "bringin", 1)]},
        players=[[1, "A", 10], [2, "B", 10], [3, "C", 10]],
        holecards={"THIRD": {"A": (["2c"], ["As"]), "B": (["7h"], []), "C": (["Ks"], [])}},
    )
    policy = stud_bring_in_policy("PokerStars.COM", "studhi")
    kwargs = {"bring_in_policy": policy, "ante_all_in": {"A": True, "B": False},
              "clockwise_order": ("A", "B", "C")}
    assert stud_first_in_for_hand(hand, **kwargs).bring_in_audit.matches is True
    hand.holecards["THIRD"]["A"] = (["2c"], ["Kh"])
    assert stud_first_in_for_hand(hand, **kwargs).bring_in_audit.matches is True
