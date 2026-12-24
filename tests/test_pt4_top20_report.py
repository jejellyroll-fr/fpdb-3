from __future__ import annotations

import json

import pytest

from tools.pt4_differential_audit import CounterComparison, DifferentialRow
from tools.pt4_top20_report import build_top20_report, render_top20_dashboard


def _row(hand: str, player: str, metric: str = "vpip", event=(1, 1), opportunity=(1, 1)) -> DifferentialRow:
    return DifferentialRow(
        hand,
        player,
        metric,
        CounterComparison(*event, "VERIFIED_MATCH"),
        CounterComparison(*opportunity, "VERIFIED_MATCH"),
        "EXACT_EQUIVALENCE",
        "VERIFIED_MATCH",
        "NO_RAW_COUNTER_DISCREPANCY",
        False,
    )


def test_ranking_and_positions_are_deterministic_and_anonymous() -> None:
    cohort = [(f"hand-{i}", f"private-{i:02d}") for i in range(21)] + [("extra", "private-20")]
    rows = [_row(*identity) for identity in cohort]
    positions = {identity: "SB" for identity in cohort}
    keys = {player: ("site", int(player[-2:])) for _hand, player in cohort}
    report = build_top20_report(cohort, rows, positions, ("vpip",), rank_keys=keys)
    assert report == build_top20_report(
        list(reversed(cohort)), list(reversed(rows)), positions, ("vpip",), rank_keys=keys
    )
    assert report["selected_player_count"] == 20
    assert report["players"][0]["player_hands"] == 2
    assert report["players"][0]["positions"]["SB"]["vpip"]["pt4_numerator"] == 2
    assert "private-" not in json.dumps(report)
    assert "hand-" not in json.dumps(report)


def test_missing_metric_and_position_do_not_become_zero() -> None:
    cohort = [("h1", "p"), ("h2", "p")]
    report = build_top20_report(cohort, [_row("h1", "p")], {cohort[0]: "BB"}, ("vpip",))
    overall = report["players"][0]["overall"]["vpip"]
    assert overall["pt4_numerator"] is None
    assert overall["compared_player_hands"] == 1
    assert "UNMAPPED" in report["players"][0]["positions"]
    assert overall["decision_classes"]["MISSING_SOURCE_DATA"] == 1


def test_equal_totals_do_not_hide_different_player_hand_opportunities() -> None:
    rows = [
        _row("h1", "p", event=(0, 0), opportunity=(1, 0)),
        _row("h2", "p", event=(0, 0), opportunity=(0, 1)),
    ]
    report = build_top20_report([("h1", "p"), ("h2", "p")], rows, {}, ("vpip",))
    summary = report["players"][0]["overall"]["vpip"]
    assert summary["pt4_denominator"] == summary["fpdb_denominator"] == 1
    assert summary["opportunity_status"] == "UNRESOLVED"
    assert summary["verdict"] != "VERIFIED_MATCH"
    assert summary["discrepancy_class"] == "PLAYER_HAND_COUNTER_MISMATCH"
    assert len(report["decision_differences"]) == 2


def test_decision_evidence_is_allowlisted_and_missing_fields_are_explicit() -> None:
    identity = ("private-hand", "private-player")
    row = _row(*identity, event=(1, 0))
    report = build_top20_report(
        [identity],
        [row],
        {},
        ("vpip",),
        decision_evidence={
            (identity, "vpip"): {"action_sequence_index": 3, "eligibility": False, "action_faced": "raise"}
        },
    )
    context = report["decision_differences"][0]["action_context"]
    assert context["action_sequence_index"] == 3
    assert context["eligibility"] is False
    assert context["chips_behind"] == "UNAVAILABLE"
    assert "private-hand" not in json.dumps(report)
    with pytest.raises(ValueError):
        build_top20_report(
            [identity], [row], {}, ("vpip",), decision_evidence={(identity, "vpip"): {"action_faced": "private name"}}
        )


def test_fraction_and_rounded_agreement_are_separate() -> None:
    row = _row("h", "p", event=(1, 1), opportunity=(10001, 10002))
    result = build_top20_report([("h", "p")], [row], {}, ("vpip",))["players"][0]["overall"]["vpip"]
    assert result["exact_fraction_agreement"] is False
    assert result["rounded_only_agreement"] is True
    assert result["opportunity_status"] == "UNRESOLVED"


def test_duplicate_or_foreign_identities_are_rejected() -> None:
    with pytest.raises(ValueError):
        build_top20_report([("h", "p"), ("h", "p")], [], {})
    with pytest.raises(ValueError):
        build_top20_report([("h", "p")], [_row("h", "p"), _row("h", "p")], {})
    with pytest.raises(ValueError):
        build_top20_report([("h", "p")], [_row("other", "p")], {})


def test_ties_use_stable_private_site_keys() -> None:
    cohort = [("h1", "random-a"), ("h2", "random-b")]
    keys = {"random-a": ("site", 2), "random-b": ("site", 1)}
    rows = [_row(*cohort[0]), _row(*cohort[1], event=(0, 0))]
    report = build_top20_report(cohort, rows, {}, ("vpip",), rank_keys=keys)
    assert report["players"][0]["overall"]["vpip"]["pt4_numerator"] == 0
    with pytest.raises(ValueError):
        build_top20_report(cohort, [], {}, rank_keys={"random-a": ("site", 1), "random-b": ("site", 1)})


def test_dashboard_is_local_and_shows_position_and_counter_evidence() -> None:
    report = build_top20_report(
        [("private-hand", "private-player")],
        [_row("private-hand", "private-player")],
        {("private-hand", "private-player"): "BB"},
        ("vpip",),
    )
    html = render_top20_dashboard(report)
    assert "private-hand" not in html and "private-player" not in html
    assert 'data-position="BB"' in html
    assert "PT4 events/opportunities" in html and "Exact fraction" in html
    assert "src=" not in html and "https://" not in html
