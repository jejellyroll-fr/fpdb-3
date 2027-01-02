"""Check that only committed evidence reaches the replay projection."""

from dataclasses import replace

from fpdb_3_legacy.ofc_event_stream import OFCEvent, observed_ofc_rounds, verify_ofc_events


def prefix():
    cards = ("Ac", "Kd", "Qh", "Js", "Tc")
    slots = (("top", 0, "Ac"), ("top", 1, "Kd"), ("top", 2, "Qh"), ("middle", 0, "Js"), ("bottom", 0, "Tc"))
    events = [
        OFCEvent(0, 0, "deal", "a", "deal-0", cards=cards),
        OFCEvent(1, 0, "place", "a", "place-0", slots=slots),
        OFCEvent(2, 0, "commit", "a", "commit-0"),
        OFCEvent(3, 0, "deal", "b", "deal-1", cards=("2c", "3d", "4h", "5s", "6c")),
        OFCEvent(4, 0, "place", "b", "place-1", slots=(("top", 0, "2c"),)),
    ]
    return events, {"a": {}, "b": {}}


def test_uncommitted_actions_are_not_projected_and_duplicate_commit_is_not_replayed():
    events, final = prefix()
    rounds, verdict = observed_ofc_rounds(events, final, variant="pineapple")
    assert not verdict.complete
    assert verdict.last_verified_event == 4
    assert [(r["player"], r["event_index"]) for r in rounds] == [("a", 2)]
    assert rounds[0]["placed_slots"]["top"][0] == {"index": 0, "card": "Ac"}
    events.append(replace(events[2], index=5))
    rounds, verdict = observed_ofc_rounds(events, final, variant="pineapple")
    assert not verdict.complete and verdict.last_verified_event == 4
    assert len(rounds) == 1


def test_commit_marker_without_slots_and_inferred_evidence_are_rejected():
    events, final = prefix()
    invalid = [events[0], replace(events[2], index=1)]
    assert not verify_ofc_events(invalid, final, variant="pineapple").complete
    assert observed_ofc_rounds(invalid, final, variant="pineapple")[0] == []
    events[1] = replace(events[1], confidence="inferred")
    rounds, verdict = observed_ofc_rounds(events, final, variant="pineapple")
    assert verdict.last_verified_event == 0
    assert rounds == []


def test_conflicting_index_and_out_of_bounds_slots_stop_the_prefix():
    events, final = prefix()
    conflict = replace(events[1], source="different")
    rounds, verdict = observed_ofc_rounds([events[0], events[1], conflict, *events[2:]], final, variant="pineapple")
    assert verdict.last_verified_event == 1
    assert rounds == []
    events[1] = replace(events[1], slots=(("top", 3, "Ac"),))
    rounds, verdict = observed_ofc_rounds(events, final, variant="pineapple")
    assert verdict.last_verified_event == 0
    assert rounds == []


def test_private_cards_cannot_be_published_as_deals_or_discards():
    events, final = prefix()
    for visibility in ("public", "reveal"):
        altered = [replace(events[0], visibility=visibility), *events[1:]]
        assert verify_ofc_events(altered, final, variant="pineapple").last_verified_event is None
    events.extend(
        [
            OFCEvent(
                5,
                0,
                "place",
                "b",
                "place-2",
                slots=(("top", 1, "3d"), ("top", 2, "4h"), ("middle", 0, "5s"), ("bottom", 0, "6c")),
            ),
            OFCEvent(6, 0, "commit", "b", "commit-1"),
            OFCEvent(7, 1, "deal", "a", "deal-2", cards=("7c", "8c", "9c")),
            OFCEvent(8, 1, "discard", "a", "discard-0", cards=("7c",)),
        ]
    )
    assert verify_ofc_events(events, final, variant="pineapple").last_verified_event == 8
    for visibility in ("public", "reveal"):
        altered = [*events[:-1], replace(events[-1], visibility=visibility)]
        assert verify_ofc_events(altered, final, variant="pineapple").last_verified_event == 7
