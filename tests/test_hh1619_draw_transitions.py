"""Independent Draw transition controls for #1504 and M18."""

from dataclasses import replace

import pytest

from fpdb_3_legacy.draw_transitions import (
    DrawTransitionEvent,
    classify_draw_transitions,
    summarize_draw_transitions,
)
from fpdb_3_legacy.research_draw_advantage import _transition_breakdown
from tests.helpers.declared_history import NATIVE_POKERSTARS


def event(no, street, player, action, count=None, price=None, all_in=False):
    return DrawTransitionEvent(no, street, player, action, count, price, all_in)


def transitions(events, positions=None):
    return classify_draw_transitions("27_3draw", events, positions or {})


def test_m18_only_real_raise_exposes_pat_to_raise():
    base = [
        event(1, 1, "A", "stands pat"),
        event(2, 1, "B", "discards", 1),
        event(3, 1, "A", "checks", price=0),
        event(4, 1, "B", "bets", price=0),
        event(5, 1, "A", "calls", price=2),
        event(6, 2, "A", "discards", 4),
        event(7, 2, "B", "stands pat"),
    ]
    ordinary = transitions(base)
    pat = next(row for row in ordinary if row.player_id == "A" and row.kind == "break_pat")
    assert (pat.outcome, pat.next_count, pat.pressure_exposures) == ("break", 4, ())
    summary = summarize_draw_transitions(ordinary)
    assert next(row for row in summary if row["metric"] == "break_pat_vs_raise")["denominator"] == 0

    raised = base[:3] + [
        event(4, 1, "A", "bets", price=0),
        event(5, 1, "B", "raises", price=2),
        event(6, 1, "C", "calls", price=4),
        event(7, 1, "A", "calls", price=4),
        event(8, 2, "A", "discards", 4),
    ]
    pat = next(row for row in transitions(raised) if row.player_id == "A" and row.kind == "break_pat")
    assert [(p.kind, p.aggressor, p.response_action_no, p.intervening) for p in pat.pressure_exposures] == [
        ("raise", "B", 7, True)
    ]
    row = next(row for row in summarize_draw_transitions(transitions(raised)) if row["metric"] == "break_pat_vs_raise")
    assert (row["numerator"], row["denominator"], row["exposures"]) == (1, 1, 1)


def test_check_raise_and_fold_are_distinct_from_observed_break():
    events = [
        event(1, 2, "A", "stands pat"),
        event(2, 2, "B", "stands pat"),
        event(3, 2, "C", "discards", 2),
        event(4, 2, "B", "checks", price=0),
        event(5, 2, "A", "bets", price=0),
        event(6, 2, "C", "calls", price=2),
        event(7, 2, "B", "raises", price=2),
        event(8, 2, "A", "folds", price=4),
        event(9, 3, "B", "stands pat"),
        event(10, 3, "C", "discards", 1),
    ]
    pat = next(row for row in transitions(events) if row.player_id == "A" and row.kind == "break_pat")
    assert pat.outcome == "fold"
    assert [(p.kind, p.aggressor) for p in pat.pressure_exposures] == [("check_raise", "B")]
    row = next(
        row
        for row in summarize_draw_transitions(transitions(events))
        if row["metric"] == "break_pat_vs_raise" and row["draw_number"] == 2
    )
    assert (row["numerator"], row["denominator"], row["folds"], row["exposures"]) == (0, 0, 1, 1)


def test_missing_terminal_and_duplicate_draws_never_become_breaks():
    events = [
        event(1, 1, "A", "stands pat"),
        event(2, 2, "A", "discards", 1),
        event(3, 2, "A", "discards", 2),
        event(4, 2, "B", "stands pat"),
        event(5, 3, "B", "stands pat"),
        event(6, 3, "C", "stands pat"),
    ]
    rows = transitions(events)
    assert next(r for r in rows if r.player_id == "A").outcome == "unknown"
    assert next(r for r in rows if r.player_id == "B" and r.draw_number == 2).outcome == "pat"
    assert all(r.outcome == "terminal" for r in rows if r.draw_number == 3)
    with pytest.raises(ValueError, match="action"):
        transitions([events[0], replace(events[1], action_no=1)])


def test_call_then_pat_requires_same_actor_position_and_final_draw():
    events = [
        event(1, 2, "A", "discards", 2),
        event(2, 2, "B", "stands pat"),
        event(3, 2, "B", "bets", price=0),
        event(4, 2, "A", "calls", price=2),
        event(5, 3, "B", "discards", 1),
        event(6, 3, "A", "stands pat"),
    ]
    rows = transitions(events, {4: True})
    call = next(r for r in rows if r.kind == "call_then_pat")
    assert (
        call.player_id,
        call.source_action_no,
        call.next_action_no,
        call.previous_count,
        call.next_count,
        call.outcome,
        call.bettor,
        call.bettor_next_count,
    ) == ("A", 4, 6, 2, 0, "pat", "B", 1)
    assert next(r for r in transitions(events, {4: False}) if r.kind == "call_then_pat").outcome == "not_in_position"
    assert next(r for r in transitions(events) if r.kind == "call_then_pat").outcome == "unknown_position"
    missing = [e for e in events if e.action_no != 6]
    assert next(r for r in transitions(missing, {4: True}) if r.kind == "call_then_pat").outcome == "unknown"


def test_call_then_pat_retains_bettors_last_observed_final_action():
    events = [
        event(1, 2, "A", "discards", 1), event(2, 2, "B", "stands pat"),
        event(3, 2, "B", "bets", price=0), event(4, 2, "A", "calls", price=2),
        event(5, 3, "B", "discards", 2), event(6, 3, "A", "stands pat"),
        event(7, 3, "B", "checks", price=0), event(8, 3, "A", "bets", price=0),
        event(9, 3, "B", "calls", price=2),
    ]
    call = next(r for r in transitions(events, {4: True}) if r.kind == "call_then_pat")
    assert (call.bettor_next_count, call.evidence.bettor_final_action_no,
            call.evidence.bettor_final_action) == (2, 9, "calls")
    without_bettor_draw = [e for e in events if e.action_no != 5]
    unknown = next(r for r in transitions(without_bettor_draw, {4: True}) if r.kind == "call_then_pat")
    assert unknown.evidence.bettor_final_action is None
    no_final_action = next(r for r in transitions(events[:6], {4: True}) if r.kind == "call_then_pat")
    assert no_final_action.evidence.bettor_final_action_no is None
    ledger = [{"variant": "27_3draw", "rule_version": "test", **row.as_dict()} for row in (call, unknown)]
    groups = _transition_breakdown(ledger)
    assert {(g["bettor_final_action"], g["decisions"]) for g in groups} == {("calls", 1), (None, 1)}


def test_multiway_missing_bettor_draw_does_not_replace_callers_draw():
    events = [
        event(1, 2, "A", "discards", 2), event(2, 2, "B", "stands pat"),
        event(3, 2, "C", "discards", 1), event(4, 2, "B", "bets", price=0),
        event(5, 2, "C", "calls", price=2), event(6, 2, "A", "calls", price=2),
        event(7, 3, "B", "discards", 1), event(8, 3, "C", "stands pat"),
        event(9, 3, "A", "stands pat"), event(10, 3, "B", "checks", price=0),
    ]

    def caller(rows):
        return next(r for r in transitions(rows, {5: False, 6: True})
                    if r.kind == "call_then_pat" and r.player_id == "A")

    clean = caller(events)
    assert (clean.bettor, clean.bettor_next_count, clean.next_action_no, clean.outcome) == ("B", 1, 9, "pat")
    assert clean.evidence.bettor_final_action_no == 10
    for incomplete in ([e for e in events if e.action_no != 7],
                       [*events, event(11, 3, "B", "discards", 2)]):
        row = caller(incomplete)
        assert (row.bettor, row.bettor_next_count, row.next_action_no, row.outcome) == ("B", None, 9, "pat")
        assert row.evidence.bettor_final_action_no is None
    missing_caller = caller([e for e in events if e.action_no != 9])
    assert (missing_caller.next_action_no, missing_caller.outcome) == (None, "unknown")


def test_call_then_pat_uses_last_qualifying_call_per_actor_round():
    rows = transitions(
        [
            event(1, 2, "A", "discards", 2),
            event(2, 2, "B", "stands pat"),
            event(3, 2, "C", "discards", 1),
            event(4, 2, "B", "bets", price=0),
            event(5, 2, "A", "calls", price=2),
            event(6, 2, "C", "raises", price=2),
            event(7, 2, "A", "calls", price=4),
            event(8, 3, "B", "discards", 1),
            event(9, 3, "A", "stands pat"),
        ],
        {5: True, 7: True},
    )
    calls = [r for r in rows if r.kind == "call_then_pat" and r.player_id == "A"]
    assert [(r.source_action_no, r.facing_kind, r.bettor, r.outcome) for r in calls] == [
        (7, "raise", "C", "pat")
    ]
    summary = [r for r in summarize_draw_transitions(rows) if r["metric"] == "call_then_pat"]
    assert [(r["facing_kind"], r["numerator"], r["denominator"]) for r in summary] == [("raise", 1, 1)]


def test_second_draw_pat_can_continue_to_third_draw_pat():
    rows = transitions(
        [
            event(1, 1, "A", "stands pat"),
            event(2, 1, "A", "checks", price=0),
            event(3, 2, "A", "stands pat"),
            event(4, 2, "A", "checks", price=0),
            event(5, 3, "A", "stands pat"),
        ]
    )
    assert [(r.draw_number, r.outcome, r.next_action_no) for r in rows if r.kind == "break_pat"] == [
        (1, "pat", 3), (2, "pat", 5), (3, "terminal", None)
    ]
    summary = next(r for r in summarize_draw_transitions(rows) if r["metric"] == "break_pat" and r["draw_number"] == 2)
    assert (summary["numerator"], summary["denominator"], summary["pat"]) == (0, 1, 1)


def test_persisted_research_transition_reconnect_and_rebuild(importer, fresh_db, legacy_config, tmp_path):
    from collections.abc import Mapping
    from decimal import Decimal

    from fpdb_3_legacy.Hand import hand_factory
    from fpdb_3_legacy.research_draw_advantage import (
        DRAW_METRICS,
        DrawRuleProfile,
        analyze_draw_advantage_hands,
        run_draw_advantage_research,
    )
    from tests.test_hh1619_draw_research import SYNTHETIC_HAND

    source = SYNTHETIC_HAND.replace("5 Card Draw Limit", "Triple Draw 2-7 Lowball Limit")
    source = source.replace(
        "*** DRAW ***\nPlayer2: stands pat\nPlayer3: discards 1 card\nPlayer1: discards 2 cards\n"
        "Player2: checks\nPlayer3: checks\nPlayer1: checks",
        "*** FIRST DRAW ***\nPlayer2: stands pat\nPlayer3: discards 1 card\nPlayer1: discards 2 cards\n"
        "Player2: checks\nPlayer3: checks\nPlayer1: checks\n"
        "*** SECOND DRAW ***\nPlayer2: stands pat\nPlayer3: discards 2 cards\nPlayer1: discards 1 card\n"
        "Player2: checks\nPlayer3: bets $1.00\nPlayer1: calls $1.00\nPlayer2: calls $1.00\n"
        "*** THIRD DRAW ***\nPlayer2: stands pat\nPlayer3: discards 1 card\nPlayer1: stands pat\n"
        "Player2: checks\nPlayer3: checks\nPlayer1: checks",
    )
    path = tmp_path / "synthetic-triple.txt"
    path.write_text(source, encoding="utf-8")
    importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == 1

    def report(filters):
        return run_draw_advantage_research(
            fresh_db,
            filters,
            load_hand=lambda selected: hand_factory(selected, legacy_config, fresh_db),
            rule_profile_for_hand=lambda _: DrawRuleProfile("synthetic-v1", {i: Decimal(1) for i in range(4)}, 4),
        )

    initial = report({"game": ["27_3draw"]})

    class FreshHands(Mapping):
        def __iter__(self):
            return iter((1,))

        def __len__(self):
            return 1

        def __getitem__(self, hand_id):
            if hand_id != 1:
                raise KeyError(hand_id)
            return hand_factory(hand_id, legacy_config, fresh_db)

    lazy = analyze_draw_advantage_hands(
        FreshHands(), rule_profile_for_hand=lambda _: DrawRuleProfile(
            "synthetic-v1", {i: Decimal(1) for i in range(4)}, 4
        )
    )
    assert lazy.transition_ledger == initial.transition_ledger
    assert lazy.transition_rates == initial.transition_rates
    call = next(
        row for row in initial.transition_ledger if row["kind"] == "call_then_pat" and row["player_id"] == "Player1"
    )
    assert (call["previous_count"], call["next_count"], call["outcome"], call["bettor"]) == (1, 0, "pat", "Player3")
    assert call["next_action_no"] > call["source_action_no"]
    rate = next(r for r in initial.transition_rate_rows if r.metric == "call_then_pat_facing_bet" and r.draw_number == 2)
    assert (rate.numerator, rate.denominator) == (1, 1)
    assert all(r.metric in DRAW_METRICS for r in initial.rates)
    assert all(r["metric"] in DRAW_METRICS for r in initial.decision_ledger)
    assert all(isinstance(r["numerator"], bool) for r in initial.decision_ledger)
    detail = next(r for r in initial.transition_details if r["metric"] == rate.metric and r["player_id"] == "Player1")
    assert (detail["next_count"], detail["outcome"], detail["database_hand_id"]) == (0, "pat", 1)
    breakdown = next(row for row in initial.transition_breakdown if row["facing_kind"] == "bet" and row["denominator"])
    assert (breakdown["previous_count"], breakdown["bettor_next_count"], breakdown["numerator"]) == (1, 1, 1)
    filtered = report({"game": ["27_3draw"], "player": "Player1"})
    assert {row["player_id"] for row in filtered.transition_ledger} == {"Player1"}
    fresh_db.rebuild_cache(None, None, "HudCache")
    rebuilt = report({"game": ["27_3draw"]})
    assert rebuilt.transition_ledger == initial.transition_ledger
    assert rebuilt.transition_rates == initial.transition_rates
    assert rebuilt.transition_breakdown == initial.transition_breakdown


def test_folded_actor_and_draw_after_betting_remain_unknown():
    folded = transitions(
        [
            event(1, 0, "A", "folds"),
            event(2, 1, "A", "stands pat"),
            event(3, 2, "A", "discards", 2),
        ]
    )
    assert folded[0].outcome == "unknown"
    assert folded[0].reason == "player_already_folded"
    late = transitions(
        [
            event(1, 1, "A", "stands pat"),
            event(2, 1, "A", "checks", price=0),
            event(3, 2, "B", "bets", price=0),
            event(4, 2, "A", "discards", 2),
        ]
    )
    assert late[0].outcome == "unknown"


def test_future_round_before_call_cannot_supply_bettor_or_caller_evidence():
    malformed = [
        event(1, 2, "A", "discards", 2),
        event(2, 2, "B", "stands pat"),
        event(3, 2, "B", "bets", price=0),
        event(4, 3, "B", "discards", 1),
        event(5, 2, "A", "calls", price=2),
        event(6, 3, "A", "stands pat"),
    ]
    with pytest.raises(ValueError, match="street chronology"):
        transitions(malformed, {5: True})


def test_future_draw_before_call_is_not_a_valid_next_draw():
    malformed = [
        event(1, 2, "A", "stands pat"),
        event(2, 2, "B", "bets", price=0),
        event(3, 3, "A", "discards", 2),
        event(4, 2, "A", "calls", price=2),
    ]
    with pytest.raises(ValueError, match="street chronology"):
        transitions(malformed, {4: True})


def test_all_in_actor_without_betting_decision_remains_in_transition_filter(
    importer, fresh_db, legacy_config, tmp_path
):
    from fpdb_3_legacy.Hand import hand_factory
    from fpdb_3_legacy.research_draw_advantage import run_draw_advantage_research
    from tests.test_hh1619_draw_research import SYNTHETIC_HAND

    source = SYNTHETIC_HAND.replace("5 Card Draw Limit", "Triple Draw 2-7 Lowball Limit")
    source = source.replace("Seat 1: Player1 ($100.00 in chips)", "Seat 1: Player1 ($2.00 in chips)")
    source = source.replace(
        "Player1: calls $1.00\nPlayer2: calls $0.50\nPlayer3: checks",
        "Player1: raises $1.00 to $2.00 and is all-in\nPlayer2: folds\nPlayer3: calls $1.00",
    )
    source = source.replace(
        "*** DRAW ***\nPlayer2: stands pat\nPlayer3: discards 1 card\nPlayer1: discards 2 cards\n"
        "Player2: checks\nPlayer3: checks\nPlayer1: checks",
        "*** FIRST DRAW ***\nPlayer3: discards 1 card\nPlayer1: stands pat\n"
        "*** SECOND DRAW ***\nPlayer3: stands pat\nPlayer1: discards 2 cards\n"
        "*** THIRD DRAW ***\nPlayer3: stands pat\nPlayer1: stands pat",
    )
    path = tmp_path / "synthetic-all-in.txt"
    path.write_text(source, encoding="utf-8")
    importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == 1

    def report(filters):
        return run_draw_advantage_research(
            fresh_db,
            filters,
            load_hand=lambda selected: hand_factory(selected, legacy_config, fresh_db),
            rule_profile_for_hand=lambda _: None,
        )

    all_rows = report({"game": ["27_3draw"]})
    selected = report({"game": ["27_3draw"], "player": "Player1"})
    rows = [r for r in selected.transition_ledger if r["kind"] == "break_pat" and r["draw_number"] == 1]
    assert len(rows) == 1
    assert (rows[0]["player_id"], rows[0]["outcome"], rows[0]["next_count"]) == ("Player1", "break", 2)
    assert rows[0]["all_in"]
    assert {r["player_id"] for r in selected.transition_ledger} == {"Player1"}
    assert len({(r["player_id"], r["source_action_no"], r["kind"]) for r in all_rows.transition_ledger}) == len(
        all_rows.transition_ledger
    )
    assert selected.transition_ledger == tuple(r for r in all_rows.transition_ledger if r["player_id"] == "Player1")
    filtered = report({"game": ["27_3draw"], "player": "Player1", "draw_number": [1, 1], "cards_drawn": [0, 0]})
    assert [(r["draw_number"], r["outcome"]) for r in filtered.transition_ledger if r["kind"] == "break_pat"] == [
        (1, "break")
    ]
    excluded = report({"game": ["27_3draw"], "player": "Player1", "draw_number": [1, 1], "cards_drawn": [2, 2]})
    assert not excluded.transition_ledger

    missing = source.replace("4234567891", "4234567892").replace("Player1: discards 2 cards\n", "")
    missing_path = tmp_path / "synthetic-missing.txt"
    missing_path.write_text(missing, encoding="utf-8")
    importer.addImportFile(str(missing_path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == 1
    unknown = report({"game": ["27_3draw"], "player": "Player1", "draw_number": [1, 1]})
    first = [r for r in unknown.transition_ledger if r["kind"] == "break_pat"]
    assert sorted(r["outcome"] for r in first) == ["break", "unknown"]
    rate = next(r for r in unknown.transition_rate_rows if r.metric == "break_pat" and r.draw_number == 1)
    assert (rate.numerator, rate.denominator, rate.unknown) == (1, 1, 1)


def test_late_source_pat_is_not_a_valid_transition():
    rows = transitions(
        [
            event(1, 1, "B", "bets", price=0),
            event(2, 1, "A", "calls", price=2),
            event(3, 1, "A", "stands pat"),
            event(4, 2, "A", "discards", 2),
        ]
    )
    row = next(r for r in rows if r.kind == "break_pat")
    assert (row.outcome, row.reason) == ("unknown", "source_draw_after_betting")
    summary = next(r for r in summarize_draw_transitions(rows) if r["metric"] == "break_pat")
    assert (summary["numerator"], summary["denominator"]) == (0, 0)


def test_terminal_pat_preserves_only_prior_actor_all_in_evidence():
    rows = transitions(
        [
            event(1, 0, "A", "calls", price=2, all_in=True),
            event(2, 1, "A", "stands pat"),
            event(3, 2, "A", "stands pat"),
            event(4, 3, "A", "stands pat"),
            event(5, 3, "B", "stands pat"),
        ]
    )
    terminal = {r.player_id: r for r in rows if r.outcome == "terminal"}
    assert terminal["A"].all_in is True
    assert terminal["B"].all_in is False
    summary = next(r for r in summarize_draw_transitions(rows) if r["metric"] == "break_pat" and r["draw_number"] == 3)
    assert summary["all_in"] == 1


def test_late_draw_cannot_support_call_then_pat():
    rows = transitions(
        [
            event(1, 2, "B", "bets", price=0),
            event(2, 2, "A", "stands pat"),
            event(3, 2, "A", "calls", price=2),
            event(4, 3, "A", "stands pat"),
        ],
        {3: True},
    )
    assert not [r for r in rows if r.kind == "call_then_pat"]


def test_late_counterpart_draw_does_not_invent_bettor_count():
    rows = transitions(
        [
            event(1, 2, "A", "stands pat"),
            event(2, 2, "B", "bets", price=0),
            event(3, 2, "A", "calls", price=2),
            event(4, 3, "A", "stands pat"),
            event(5, 3, "C", "bets", price=0),
            event(6, 3, "B", "discards", 2),
        ],
        {3: True},
    )
    row = next(r for r in rows if r.kind == "call_then_pat")
    assert (row.outcome, row.bettor, row.bettor_next_count) == ("pat", "B", None)


def test_folded_bettor_cannot_supply_a_later_draw_or_final_action():
    events = [
        event(1, 2, "A", "discards", 2), event(2, 2, "B", "stands pat"),
        event(3, 2, "C", "discards", 1), event(4, 2, "B", "bets", price=0),
        event(5, 2, "A", "calls", price=2), event(6, 2, "B", "folds", price=2),
        event(7, 3, "B", "discards", 1), event(8, 3, "C", "discards", 2),
        event(9, 3, "A", "stands pat"), event(10, 3, "B", "checks", price=0),
    ]
    rows = transitions(events, {5: True})
    call = next(r for r in rows if r.kind == "call_then_pat")
    assert (call.player_id, call.outcome, call.bettor) == ("A", "pat", "B")
    assert call.bettor_next_count is None
    assert call.evidence.bettor_final_action_no is None
    assert call.evidence.bettor_final_action is None
    summary = next(r for r in summarize_draw_transitions(rows) if r["metric"] == "call_then_pat")
    assert (summary["decisions"], summary["numerator"], summary["denominator"]) == (1, 1, 1)


def test_multiway_counterpart_uses_last_aggressor_and_only_its_draw():
    events = [
        event(1, 2, "A", "discards", 2), event(2, 2, "B", "stands pat"),
        event(3, 2, "C", "discards", 1), event(4, 2, "B", "bets", price=0),
        event(5, 2, "A", "calls", price=2), event(6, 2, "C", "raises", price=2),
        event(7, 2, "A", "calls", price=4), event(8, 3, "B", "discards", 1),
        event(9, 3, "C", "discards", 2), event(10, 3, "A", "stands pat"),
        event(11, 3, "B", "checks", price=0), event(12, 3, "C", "bets", price=0),
    ]
    rows = transitions(events, {5: True, 7: True})
    call = next(r for r in rows if r.kind == "call_then_pat")
    assert (call.source_action_no, call.bettor, call.bettor_next_count) == (7, "C", 2)
    assert (call.evidence.bettor_final_action_no, call.evidence.bettor_final_action) == (12, "bets")
    summary = next(r for r in summarize_draw_transitions(rows) if r["metric"] == "call_then_pat")
    assert (summary["facing_kind"], summary["decisions"], summary["denominator"]) == ("raise", 1, 1)
