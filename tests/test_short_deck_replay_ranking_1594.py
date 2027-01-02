"""Short Deck replay ranks only under an explicitly verified room rule."""

from copy import deepcopy
from datetime import date
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.GuiReplayer import best_hand, hand_category_name
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, resolve_provenance
from fpdb_3_legacy.ranking_profiles import load_registry
from fpdb_3_legacy.replay_render import _short_deck_rule, compute_run_winners, format_hand_info

STRAIGHT = "shortdeck_straight_over_trips_v1"
TRIPS = "shortdeck_trips_over_straight_v1"
BOARD = "6c 7d 8h Kc Kd".split()


def players():
    return [SimpleNamespace(name=name, holecards=cards.split(), action="calls", hole_run_colors={})
            for name, cards in (("Trips", "Kh Qs"), ("Straight", "9s Th"))]


@pytest.mark.parametrize(("rule", "winner", "label"), [(STRAIGHT, "Straight", "Straight"),
                                                       (TRIPS, "Trips", "Three of a Kind")])
def test_replay_uses_selected_rule_for_winner_and_label(rule, winner, label):
    result, = compute_run_winners(players(), [BOARD], "hold", "6_holdem", ranking_rule=rule)
    assert (result["winner"], result["combo"]) == (winner, label)
    rank, cards = best_hand("Kh Qs".split(), BOARD, "hold", "6_holdem", ranking_rule=rule)
    assert len(cards) == 5
    assert hand_category_name(rank, ranking_rule=rule) == "Three of a Kind"


def test_unknown_rule_or_incomplete_cards_never_invent_winner():
    assert compute_run_winners(players(), [BOARD], "hold", "6_holdem")[0]["winner"] is None
    incomplete = players()
    incomplete[1].holecards = ["0x", "0x"]
    assert compute_run_winners(incomplete, [BOARD], "hold", "6_holdem", ranking_rule=STRAIGHT)[0]["winner"] is None
    duplicate = players()
    duplicate[1].holecards = ["Kh", "Th"]
    assert compute_run_winners(duplicate, [BOARD], "hold", "6_holdem", ranking_rule=STRAIGHT)[0]["winner"] is None
    assert best_hand(["2c", "As"], BOARD, "hold", "6_holdem", ranking_rule=STRAIGHT)[0] is None


def test_tied_short_deck_run_displays_all_winners():
    tied = players()
    tied[0].holecards = "6d 7h".split()
    tied[1].holecards = "8d 9h".split()
    result, = compute_run_winners(tied, ["Ac Kc Qc Jc Tc".split()], "hold", "6_holdem", ranking_rule=STRAIGHT)
    assert result["winner"] == "Trips, Straight"
    assert result["combo"] == "Straight Flush"
    assert len(result["board_highlight"]) == 5
    assert all(not p.hole_run_colors for p in tied)


def test_replay_selects_by_room_and_date_without_payout(monkeypatch):
    registry = load_registry()
    assert _short_deck_rule(SimpleNamespace(sitename="PokerStars.COM", startTime=date(2021, 1, 1),
                                           gametype={"type": "ring", "category": "6_holdem"}), "6_holdem") is None
    entry = deepcopy(registry["rules"][0])
    entry.update(id="synthetic", network="test", aliases=["Synthetic"], status="verified",
                 valid_from="2020-01-01", valid_until="2022-12-31", native_evidence=["synthetic"])
    registry["rules"] = [entry]
    monkeypatch.setattr("fpdb_3_legacy.ranking_profiles.load_registry", lambda: registry)
    hand = SimpleNamespace(sitename="Synthetic", startTime=date(2021, 1, 1), handid=1,
                           source_provenance=resolve_provenance(
                               text_format="PokerStars", declaration=SourceDeclaration("Synthetic", SourceKind.NATIVE)
                           ),
                           gametype={"type": "ring", "category": "6_holdem", "limitType": "nl",
                                     "bb": "1", "currency": "USD"})
    assert _short_deck_rule(hand, "6_holdem") == STRAIGHT
    assert "6+ Hold'em" in format_hand_info(hand)
    hand.startTime = date(2023, 1, 1)
    assert _short_deck_rule(hand, "6_holdem") is None
