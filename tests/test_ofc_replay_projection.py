"""OFC projection tests use invented hands and inspect every exposed field."""

from decimal import Decimal

from fpdb_3_legacy.http_capture_ofc import OFCHand, OFCPlayerState
from fpdb_3_legacy.ofc_event_stream import OFCEvent
from fpdb_3_legacy.ofc_replay_projection import build_ofc_event_states, build_ofc_states, ofc_replay_mode


def hand(rounds=None, *, top=None, points=5):
    return OFCHand(
        site="test",
        hand_id=1,
        table_id=None,
        timestamp=None,
        variant={"pineapple": True},
        players=[
            OFCPlayerState("alice", 0, Decimal(0), top=top or ["2c"], points=Decimal(points), collected=Decimal(12)),
            OFCPlayerState("bob", 1, Decimal(0), top=["3c"], points=Decimal(-points)),
        ],
        rounds=rounds or [],
        result={},
        validation={},
    )


def test_deal_does_not_expose_future_placement_or_discard():
    a = hand([{"round": 1, "player": "alice", "dealt": ["2c", "4c"], "placed": {"top": ["2c"]}, "discarded": ["4c"]}])
    b = hand(
        [{"round": 1, "player": "alice", "dealt": ["2c", "4c"], "placed": {"bottom": ["4c"]}, "discarded": ["2c"]}],
        points=-5,
    )
    sa = build_ofc_states(a, viewer="alice")[0]
    sb = build_ofc_states(b, viewer="alice")[0]
    assert sa == sb
    assert not sa.current_round.get("placed")
    assert not any(r.get("placed") for r in sa.rounds)
    assert not sa.discarded_cards
    assert not sa.scores
    assert not sa.payouts


def test_spectator_does_not_see_private_deals_or_discards():
    h = hand([{"round": 1, "player": "alice", "dealt": ["2c", "4c"], "placed": {"top": ["2c"]}, "discarded": ["4c"]}])
    deal, place, result = build_ofc_states(h)
    assert deal.pending_cards == ["0", "0"]
    assert place.discarded_cards == []
    assert "4c" not in repr(place)
    assert result.scores == {"alice": Decimal(5), "bob": Decimal(-5)}


def test_session_totals_are_explicit_and_visible_only_at_settlement():
    h = hand([{"round": 1, "player": "alice", "dealt": ["2c"]}])
    h.result["total_scores"] = {"alice": "12.5", "bob": "-12.5", "invalid": "NaN"}
    deal, result = build_ofc_states(h)
    assert not deal.session_totals
    assert result.session_totals == {"alice": Decimal("12.5"), "bob": Decimal("-12.5")}


def test_partial_capture_with_only_payouts_and_totals_has_result():
    h = hand(points=0)
    for player in h.players:
        player.points = player.collected = None
        player.top = []
    h.result = {"payouts": [{"player": "alice", "amount_displayed": "12.5"}], "total_scores": {"alice": 17}}
    (result,) = build_ofc_states(h)
    assert result.phase == "result"
    assert result.scores == {}
    assert result.payouts == {"alice": Decimal("12.5")}
    assert result.session_totals == {"alice": Decimal(17)}


def test_result_only_preserves_attributed_rows_and_no_fake_deals():
    states = build_ofc_states(hand())
    assert len(states) == 1
    assert states[0].phase == "result"
    assert states[0].visible_rows["alice"]["top"] == ["2c", "--", "--"]
    assert states[0].visible_rows["bob"]["top"] == ["3c", "--", "--"]
    assert not states[0].rounds


def test_private_fantasy_rows_require_explicit_final_reveal():
    h = hand([{"round": 9, "player": "bob", "dealt": ["3c"], "placed": {"top": ["3c"]}, "fantasy_land": True}])
    h.players[1].top = []
    deal, place, result = build_ofc_states(h, viewer="alice")
    assert deal.pending_cards == ["0"]
    assert place.visible_rows["bob"]["top"] == ["--"] * 3
    assert "3c" not in repr(place)
    assert result.visible_rows["bob"]["top"][0] == "--"
    h.players[1].top = ["3c"]
    assert build_ofc_states(h, viewer="alice")[-1].visible_rows["bob"]["top"][0] == "3c"


def test_seeks_are_independent_and_input_is_unchanged():
    from copy import deepcopy

    h = hand([{"round": 17, "player": "alice", "dealt": ["2c"], "placed": {"top": ["2c"]}}])
    original = deepcopy(h)
    states = build_ofc_states(h, viewer="alice")
    assert states[0].round_index == 0
    assert states[0].turn_number == 17
    assert states[1].visible_rows["alice"]["top"][0] == "2c"
    states[-1].visible_rows["alice"]["top"][0] = "Ac"
    assert states[0].visible_rows["alice"]["top"] == ["--"] * 3
    assert h == original
    assert build_ofc_states(h, viewer="alice")[0] == states[0]


def test_unknown_rows_and_invalid_slots_are_never_invented():
    h = hand(
        [
            {
                "round": 2,
                "player": "alice",
                "placed_slots": {
                    "top": [{"index": 9, "card": "Ac"}, {"index": 0, "card": "2c"}],
                    "other": [{"index": 0, "card": "Kd"}],
                },
            }
        ]
    )
    place = build_ofc_states(h)[0]
    assert place.visible_rows["alice"]["top"] == ["2c", "--", "--"]
    assert "Ac" not in repr(place)
    assert "Kd" not in repr(place)


def test_order_and_unverified_discard_are_preserved_as_unknown():
    h = hand(
        [{"round": 1, "player": "alice", "dealt": ["2c", "4c", "3c"], "placed": {"top": ["2c"]}, "discarded": ["4c"]}]
    )
    deal, place, _ = build_ofc_states(h, viewer="alice")
    assert deal.pending_cards == ["2c", "4c", "3c"]
    assert place.discarded_cards == []
    h.rounds[0]["discard_verified"] = True
    assert build_ofc_states(h, viewer="alice")[1].discarded_cards == ["4c"]


def test_modes_require_explicit_chronology_proof():
    h = hand()
    assert ofc_replay_mode(h) == "verified_rows"
    for player in h.players:
        player.top = []
    assert ofc_replay_mode(h) == "scores_only"
    h.rounds = [{"round": 1, "player": "alice", "dealt": ["2c"]}]
    assert ofc_replay_mode(h) == "partial_chronology"
    h.validation["verified_timeline"] = True
    assert ofc_replay_mode(h) == "partial_chronology"


def test_timeline_does_not_share_mutable_cards_between_frames():
    h = hand(
        [
            {"round": 1, "player": "alice", "placed": {"top": ["2c"]}},
            {"round": 2, "player": "bob", "dealt": ["3c"], "placed": {"top": ["3c"]}},
        ]
    )
    first, deal, place, result = build_ofc_states(h)
    deal.rounds[0]["placed"]["top"][0] = "Ac"
    assert first.rounds[0]["placed"]["top"] == ["2c"]
    assert place.rounds[0]["placed"]["top"] == ["2c"]
    assert result.rounds[0]["placed"]["top"] == ["2c"]


def test_explicit_events_have_separate_frames_and_private_discards_are_filtered():
    cards = ("2c", "3c", "4c", "5c", "6c")
    events = [
        OFCEvent(0, 0, "deal", "alice", "s0", cards=cards),
        OFCEvent(
            1,
            0,
            "place",
            "alice",
            "s1",
            slots=(("top", 0, "2c"), ("top", 1, "3c"), ("top", 2, "4c"), ("middle", 0, "5c"), ("middle", 1, "6c")),
            visibility="public",
        ),
        OFCEvent(2, 0, "commit", "alice", "s2"),
    ]
    final = {"alice": {"top": [], "middle": [], "bottom": []}, "bob": {}}
    states, verdict = build_ofc_event_states(hand(), events, final, variant="pineapple", viewer="bob")
    assert not verdict.complete
    assert [s.phase for s in states] == ["deal", "place", "commit"]
    assert [s.source_event_index for s in states] == [0, 1, 2]
    assert states[0].pending_cards == ["0"] * 5
    assert not states[0].current_round.get("placed")
    assert states[1].visible_rows["alice"]["top"] == ["2c", "3c", "4c"]
    assert not states[2].scores


def test_explicit_private_discard_is_visible_only_to_owner():
    events = []

    def add(kind, turn, player, cards=(), slots=(), visibility="private"):
        i = len(events)
        events.append(OFCEvent(i, turn, kind, player, f"s{i}", cards, slots, visibility))

    for player, cards in (("alice", ("2c", "3c", "4c", "5c", "6c")), ("bob", ("2d", "3d", "4d", "5d", "6d"))):
        add("deal", 0, player, cards)
        slots = tuple(("top" if i < 3 else "middle", i if i < 3 else i - 3, card) for i, card in enumerate(cards))
        add("place", 0, player, slots=slots, visibility="public")
        add("commit", 0, player)
    add("deal", 1, "alice", ("7c", "8c", "9c"))
    add("place", 1, "alice", slots=(("middle", 2, "7c"), ("middle", 3, "8c")), visibility="public")
    add("discard", 1, "alice", ("9c",))
    final = {"alice": {}, "bob": {}}
    owner, _ = build_ofc_event_states(hand(), events, final, variant="pineapple", viewer="alice")
    opponent, _ = build_ofc_event_states(hand(), events, final, variant="pineapple", viewer="bob")
    assert owner[-1].discarded_cards == ["9c"]
    assert opponent[-1].discarded_cards == []
    assert "9c" not in repr(opponent[-1])


def test_event_oracle_must_match_hand_players():
    import pytest

    with pytest.raises(ValueError, match="players do not match"):
        build_ofc_event_states(hand(), [], {"alice": {}, "carol": {}}, variant="pineapple")
