"""Independent, synthetic event evidence for OFC chronology validation."""

from dataclasses import replace

import pytest

from fpdb_3_legacy.ofc_event_stream import OFCEvent, observed_ofc_rounds, verify_ofc_events


def evidence(variant="pineapple"):
    deck = [rank + suit for suit in "cdhs" for rank in "23456789TJQKA"]
    hands = {"alice": deck[:17], "bob": deck[17:34]}
    if variant == "classic":
        hands = {"alice": deck[:13], "bob": deck[13:26]}
    events = []
    final = {}
    offsets = {name: 0 for name in hands}
    placed = {name: [] for name in hands}

    def add(kind, turn, player=None, cards=(), slots=()):
        i = len(events)
        events.append(OFCEvent(i, turn, kind, player, f"source:{i}", tuple(cards), tuple(slots)))

    turns = 9 if variant == "classic" else 5
    for turn in range(turns):
        for name, deck_cards in hands.items():
            n = 5 if turn == 0 else 1 if variant == "classic" else 3
            cards = deck_cards[offsets[name] : offsets[name] + n]
            offsets[name] += n
            add("deal", turn, name, cards)
            keep = cards if turn == 0 or variant == "classic" else cards[:2]
            slots = []
            for card in keep:
                i = len(placed[name])
                row, slot = ("top", i) if i < 3 else ("middle", i - 3) if i < 8 else ("bottom", i - 8)
                slots.append((row, slot, card))
                placed[name].append(card)
            add("place", turn, name, slots=slots)
            if turn and variant != "classic":
                add("discard", turn, name, cards[2:])
            add("commit", turn, name)
    add("settlement", turns)
    for name, cards in placed.items():
        final[name] = {"top": cards[:3], "middle": cards[3:8], "bottom": cards[8:13]}
    return events, final


@pytest.mark.parametrize("variant", ["pineapple", "classic", "pineapple_27"])
def test_complete_evidence_reconciles_with_independent_final_rows(variant):
    events, final = evidence(variant)
    verdict = verify_ofc_events(events, final, variant=variant)
    assert verdict.complete
    assert verdict.last_verified_event == len(events) - 1
    assert not verdict.errors


def test_missing_snapshot_and_commit_do_not_create_decisions():
    events, final = evidence()
    del events[2]
    verdict = verify_ofc_events(events, final, variant="pineapple")
    assert not verdict.complete
    assert verdict.last_verified_event < 2
    assert verdict.errors


def test_unobserved_discard_cannot_be_inferred_from_deal():
    events, final = evidence()
    i = next(i for i, event in enumerate(events) if event.kind == "discard")
    events[i] = replace(events[i], cards=())
    verdict = verify_ofc_events(events, final, variant="pineapple")
    assert not verdict.complete
    assert verdict.errors


@pytest.mark.parametrize("visibility", ["public", "reveal"])
def test_discard_cannot_be_published_by_a_visibility_label(visibility):
    events, final = evidence()
    index = next(i for i, event in enumerate(events) if event.kind == "discard")
    events[index] = replace(events[index], visibility=visibility)
    verdict = verify_ofc_events(events, final, variant="pineapple")
    assert not verdict.complete
    assert verdict.last_verified_event == index - 1


@pytest.mark.parametrize("visibility", ["public", "reveal"])
def test_deal_cannot_be_published_by_a_visibility_label(visibility):
    events, final = evidence()
    events[0] = replace(events[0], visibility=visibility)
    verdict = verify_ofc_events(events, final, variant="pineapple")
    assert not verdict.complete
    assert verdict.last_verified_event is None


def test_duplicate_commit_is_not_applied_twice():
    events, final = evidence()
    events.insert(3, replace(events[2], index=3))
    events = [replace(event, index=i) for i, event in enumerate(events)]
    assert not verify_ofc_events(events, final, variant="pineapple").complete


def test_repeated_snapshot_identity_is_deduplicated():
    events, final = evidence()
    events.insert(2, events[1])
    assert verify_ofc_events(events, final, variant="pineapple").complete


def test_final_oracle_mismatch_and_fantasy_are_refused():
    events, final = evidence()
    final["alice"]["top"][0], final["alice"]["top"][1] = final["alice"]["top"][1], final["alice"]["top"][0]
    assert not verify_ofc_events(events, final, variant="pineapple").complete
    assert not verify_ofc_events(events, final, variant="fantasy_land").complete


def test_late_join_and_unproven_commit_are_not_complete():
    events, final = evidence()
    events = [replace(event, index=i) for i, event in enumerate(events[6:])]
    assert not verify_ofc_events(events, final, variant="pineapple").complete
    events, final = evidence()
    events[1] = replace(events[1], slots=())
    assert not verify_ofc_events(events, final, variant="pineapple").complete


def test_projection_only_contains_committed_prefix():
    events, final = evidence()
    events[5] = replace(events[5], confidence="inferred")
    rounds, verdict = observed_ofc_rounds(events, final, variant="pineapple")
    assert not verdict.complete
    assert len(rounds) == 1
    assert rounds[0]["player"] == "alice"
    assert rounds[0]["event_index"] == 2
    assert rounds[0]["placed_slots"]["top"][0]["card"] == "2c"


def test_a_later_turn_cannot_start_before_all_initial_turns():
    events, final = evidence()
    events = events[:3] + events[6:10] + events[3:6] + events[10:]
    events = [replace(event, index=i) for i, event in enumerate(events)]
    verdict = verify_ofc_events(events, final, variant="pineapple")
    assert not verdict.complete
    assert verdict.last_verified_event == 2


def test_complete_round_projection_preserves_discard_and_source():
    events, final = evidence()
    rounds, verdict = observed_ofc_rounds(events, final, variant="pineapple")
    assert verdict.complete
    assert len(rounds) == 10
    assert rounds[2]["round"] == 2
    assert rounds[2]["discard_verified"]
    assert len(rounds[2]["discarded"]) == 1
    assert rounds[2]["source"]


def test_invalid_discard_stops_at_its_own_event():
    events, final = evidence()
    i = next(i for i, event in enumerate(events) if event.kind == "discard")
    events[i] = replace(events[i], cards=("Ac",))
    verdict = verify_ofc_events(events, final, variant="pineapple")
    assert not verdict.complete
    assert verdict.last_verified_event == i - 1
    assert verdict.errors == ("invalid discard",)


def test_round_projection_keeps_private_placement_private():
    events, final = evidence()
    events[1] = replace(events[1], visibility="private")
    rounds, verdict = observed_ofc_rounds(events, final, variant="pineapple")
    assert verdict.complete
    assert rounds[0]["private_placement"] is True


def test_complete_event_projection_reveals_only_at_settlement():
    from decimal import Decimal

    from fpdb_3_legacy.http_capture_ofc import OFCHand, OFCPlayerState
    from fpdb_3_legacy.ofc_replay_projection import build_ofc_event_states

    events, final = evidence()
    hand = OFCHand(
        "test",
        1,
        None,
        None,
        {},
        [
            OFCPlayerState("alice", 0, Decimal(0), points=Decimal(5)),
            OFCPlayerState("bob", 1, Decimal(0), points=Decimal(-5)),
        ],
        [],
        {},
        {},
    )
    states, verdict = build_ofc_event_states(hand, events, final, variant="pineapple", viewer="bob")
    assert verdict.complete
    assert all(not state.scores for state in states[:-1])
    assert states[-1].phase == "result"
    assert states[-1].scores == {"alice": Decimal(5), "bob": Decimal(-5)}
    assert states[-1].visible_rows == final
