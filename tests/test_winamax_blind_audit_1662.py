"""Contracts for the isolated Winamax differential audit."""

from tools.audit_winamax_blinds_1662 import (
    audit_complete,
    compare,
    comparison_counts,
    expected_posts,
    player_summary,
    reorder,
    replay_matches,
)


def test_unresolved_revision_comparison_fails_the_audit():
    cases = [{
        "cohort": "native",
        "revisions_comparison": {"outcome": "unresolved"},
        "parser_only_comparison": {"outcome": "unchanged"},
    }]
    assert not audit_complete(cases)
    assert comparison_counts(cases, "revisions_comparison")["native"]["unresolved"] == 1
    assert comparison_counts(cases, "parser_only_comparison")["native"]["unresolved"] == 0


def test_source_posts_are_counted_per_seat_including_zero_companions():
    text = (
        "Seat 1: A (20€)\nSeat 2: B (20€)\n"
        "*** ANTE/BLINDS ***\nA posts small blind 3€ out of position\n"
        "A posts big blind 0€ out of position\nB posts big blind 2€\nDealt to A [As Ks]\n"
    )
    assert expected_posts(text) == {"1": 300, "2": 200}
    assert expected_posts(reorder(text)) == expected_posts(text)
    assert replay_matches(expected_posts(text), {"outcome": "imported", "replay_forced": {"1": "3", "2": "2"}})
    assert not replay_matches(expected_posts(text), {"outcome": "imported", "replay_forced": {"1": "5"}})
    assert replay_matches(expected_posts(text), {"outcome": "worker_failed"}) is None


def test_comparison_refuses_unverified_seats_and_preserves_zero_denominators():
    base = {"outcome": "imported", "site": 15, "native_id": 123, "category": "omahahi",
            "players": {"1": {"identity": "a", "metrics": {"street0VPIChance": 0, "totalProfit": 0}}},
            "actions": [], "replay_forced": {}}
    changed = {**base, "players": {"1": {"identity": "b", "metrics": {}}}}
    assert compare(base, changed) == {"outcome": "unresolved", "reason": "seat_identity_mismatch"}
    changed["players"]["1"] = {"identity": "a", "metrics": {"street0VPIChance": 1, "totalProfit": -100}}
    result = compare(base, changed)
    assert result["outcome"] == "different"
    assert result["seat_differences"]["1"] == {"street0VPIChance": [0, 1], "totalProfit": [0, -100]}


def test_summary_keeps_missing_and_zero_opportunities_distinct():
    result = {"outcome": "imported", "players": {
        "2": {"metrics": {"position": "B", "totalProfit": -200, "street0VPIChance": 0, "street0VPI": 0}}
    }}
    summary = player_summary(result, 400)["2"]
    assert summary["profit_bb"] == "-0.5"
    assert summary["rates"]["vpip"] == {"opportunities": 0, "actions": 0, "fraction": None}
    assert summary["rates"]["pfr"] == {"opportunities": None, "actions": None, "fraction": None}
