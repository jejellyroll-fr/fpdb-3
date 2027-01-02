"""Synthetic, independent checks for the OFC capture boundary."""

import runpy
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.ofc_capture_adapter import adapt_ofc_capture, ofc_capabilities


def native_capture(stack=None):
    return {
        "site": "SealsWithClubs",
        "hand_id": 41,
        "table_id": 7,
        "game": {"base": "ofc", "category": "ofc", "ofc_variant": "pineapple", "label": "opaque"},
        "metadata": {"adapter": "swc_native"},
        "players": [{"name": name, "seat_idx": None, "starting_stack": stack} for name in ("alice", "bob")],
        "steps": [{"street": "SETTLEMENT", "placed": {}}],
        "showdown": {},
        "ofc_result": {"kind": "hand", "scores": {"alice": 5, "bob": -5}},
        "ofc_total": {"kind": "total", "scores": {"alice": 11, "bob": -11}},
        "ofc_payouts": [],
        "ofc_showdown_rows": [],
    }


@pytest.mark.parametrize("stack", [None, 100])
def test_native_scores_and_unknowns_are_preserved(stack):
    source = native_capture(stack)
    original = deepcopy(source)
    hand = adapt_ofc_capture(source)
    assert source == original
    assert hand.variant["pineapple"] is True
    assert [p.points for p in hand.players] == [Decimal(5), Decimal(-5)]
    assert [p.starting_stack for p in hand.players] == [stack, stack]
    assert [p.seat_idx for p in hand.players] == [None, None]
    assert hand.result["total_scores"] == {"alice": 11, "bob": -11}
    assert ofc_capabilities(hand) == {
        "settlement": True,
        "attributed_boards": False,
        "partial_timeline": False,
        "verified_timeline": False,
    }


def test_summary_with_no_roster_retains_scores_and_zero():
    summary = {
        "hand_id": 41,
        "table_id": 7,
        "variant": "unresolved",
        "result": {"kind": "hand", "scores": {"alice": 0}},
        "total": None,
        "fantasy_land": [],
        "payouts": [],
        "game_start": None,
        "game_complete": None,
        "showdown_rows": [],
    }
    hand = adapt_ofc_capture(summary)
    assert hand.players == []
    assert hand.result["points_settled"] == {"alice": 0}
    assert ofc_capabilities(hand)["settlement"]
    assert not ofc_capabilities(hand)["attributed_boards"]


def test_missing_scores_are_not_zero_and_invalid_sources_are_rejected():
    source = native_capture()
    source["ofc_result"] = None
    hand = adapt_ofc_capture(source)
    assert hand.players[0].points is None
    assert hand.result["points_settled"] == {}
    assert not ofc_capabilities(hand)["settlement"]
    with pytest.raises(ValueError, match="OFC"):
        adapt_ofc_capture({"hand_id": 41, "result": {"scores": {}}})


def test_http_fixture_preserves_source_and_observed_boards():
    fixture = runpy.run_path(str(Path(__file__).parent / "test_http_capture_models.py"))
    source = fixture["_normalized_complete_ofc_hand"]()
    before = deepcopy(source)
    hand = adapt_ofc_capture(source)
    assert source == before
    assert [p.points for p in hand.players] == [Decimal(5), Decimal(-5)]
    cards = [c for p in hand.players for row in (p.top, p.middle, p.bottom) for c in row]
    assert len(cards) == len(set(cards)) == 26
    assert hand.players[1].bottom == ["7d", "7h", "7s", "8c", "8d"]
    assert ofc_capabilities(hand)["attributed_boards"]
    assert not ofc_capabilities(hand)["verified_timeline"]


def test_http_row_errors_invalidate_capture():
    fixture = runpy.run_path(str(Path(__file__).parent / "test_http_capture_models.py"))
    source = fixture["_normalized_complete_ofc_hand"]()
    source["ofc_showdown_rows"] = [{"player": "alice", "row": "top", "cards": ["Ac", "Ac", "Ah"], "source": "observed"}]
    hand = adapt_ofc_capture(source)
    assert hand.validation["errors"]
    assert hand.validation["valid"] is False


def test_conflicting_variant_evidence_is_not_silently_resolved():
    source = native_capture()
    source["game"]["ofc_variant"] = "classic"
    source["game"]["label"] = "Pineapple OFC"
    hand = adapt_ofc_capture(source)
    assert hand.variant["conflict"]
    assert hand.variant["pineapple"] is None


def test_generic_native_category_does_not_establish_classic_rules():
    source = native_capture()
    del source["game"]["ofc_variant"]
    hand = adapt_ofc_capture(source)
    assert hand.variant["pineapple"] is None


def test_native_canonical_events_are_verified_without_inventing_missing_steps():
    import runpy
    from dataclasses import asdict

    from fpdb_3_legacy.ofc_replay_projection import ofc_replay_mode, project_saved_ofc_events

    evidence = runpy.run_path(str(Path(__file__).parent / "test_ofc_event_stream.py"))["evidence"]
    events, final = evidence()
    source = {
        "site": "SwC",
        "hand_id": "42",
        "game": {"base": "ofc", "ofc_variant": "pineapple"},
        "metadata": {"adapter": "swc_native"},
        "players": [{"name": name} for name in final],
        "ofc_showdown_rows": [
            {"player": name, "row": row, "cards": cards, "source": "observed"}
            for name, rows in final.items()
            for row, cards in rows.items()
        ],
        "ofc_events": [asdict(event) for event in events],
        "ofc_rule_profile": "standard_demo_v1",
    }
    hand = adapt_ofc_capture(source)
    assert ofc_capabilities(hand)["verified_timeline"]
    assert ofc_replay_mode(hand) == "verified_chronology"
    source["ofc_events"] = source["ofc_events"][:3]
    partial = adapt_ofc_capture(source)
    assert not ofc_capabilities(partial)["verified_timeline"]
    assert ofc_replay_mode(partial) == "partial_chronology"
    assert project_saved_ofc_events(partial) is None
    assert [s.phase for s in project_saved_ofc_events(partial, allow_partial=True)] == ["deal", "place", "commit"]


def test_unknown_values_survive_sql_storage():
    import sqlite3

    from fpdb_3_legacy.http_capture_ofc import import_ofc_hand, load_ofc_hand

    hand = adapt_ofc_capture(native_capture())
    hand.players[0].starting_stack = None
    hand.players[0].points = None
    hand.players[0].collected = None
    with sqlite3.connect(":memory:") as db:
        import_ofc_hand(db, hand)
        assert db.execute("SELECT startStack, points, collected FROM HttpOFCPlayers ORDER BY id LIMIT 1").fetchone() == (
            None, None, None
        )
        loaded = load_ofc_hand(db, hand.hand_id)
        assert loaded.players[0].starting_stack is None
        assert loaded.players[0].points is None
        assert loaded.players[0].collected is None
