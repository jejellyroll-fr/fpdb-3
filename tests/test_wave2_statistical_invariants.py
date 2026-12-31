"""Wave 2 decision comparisons and independent persisted fixture checks."""

import re
from dataclasses import replace

import pytest

from tests.helpers.financial_corpus_sources import declare_native_stars_fixture
from tests.test_corpus_action_oracle import FIXTURE, FIXTURE_REL, ROOT, _raw_rfi_decisions
from tests.test_corpus_stats import _raw_unopened_call_decisions
from tools.corpus import fetch
from tools.corpus import run as runner
from tools.corpus.decision_invariants import (
    DecisionFinding,
    DecisionId,
    DecisionLabel,
    Eligibility,
    compare_decisions,
    partition_decisions,
)


def _decision(seat, action=10, room="room-a"):
    return DecisionId(room, "fixture-hand", "NLHE", seat, "preflop", action, "three_bet", "v1")


def _labels():
    # Labelled pre-action cases. Seat 2 can raise over seat 1; seat 3 can
    # only call. Both are in the same position bucket in the mutation test.
    return [
        DecisionLabel(_decision(2), Eligibility.ELIGIBLE, "raise_right", False, 1, 7),
        DecisionLabel(_decision(3), Eligibility.EXCLUDED, "call_only", False, 1, 7),
        DecisionLabel(_decision(4), Eligibility.UNKNOWN, "missing_stack", None, 1, 7),
        DecisionLabel(_decision(5), Eligibility.UNSUPPORTED, "unsupported_structure", None),
    ]


def test_compensated_opportunity_swap_reports_both_decisions():
    expected = _labels()
    observed = [
        replace(expected[0], eligibility=Eligibility.EXCLUDED, reason="call_only"),
        replace(expected[1], eligibility=Eligibility.ELIGIBLE, reason="raise_right"),
        *expected[2:],
    ]
    assert sum(x.eligibility == Eligibility.ELIGIBLE for x in expected) == 1
    assert sum(x.eligibility == Eligibility.ELIGIBLE for x in observed) == 1
    assert set(compare_decisions(expected, observed, done_requires_eligible=True)) == {
        DecisionFinding(_decision(seat), reason)
        for seat in (2, 3)
        for reason in ("eligibility_mismatch", "reason_mismatch")
    }


def test_same_price_wrong_facing_actor_and_action_are_detected():
    expected = _labels()
    observed = [replace(expected[0], facing_actor=6, facing_action=8), *expected[1:]]
    assert compare_decisions(expected, observed, done_requires_eligible=True) == [
        DecisionFinding(_decision(2), "facing_actor_mismatch"),
        DecisionFinding(_decision(2), "facing_action_mismatch"),
    ]


def test_missing_duplicate_and_cross_room_decisions_are_distinct():
    expected = _labels()
    other_room = replace(expected[0], decision=_decision(2, room="room-b"))
    observed = [expected[1], expected[1], *expected[2:], other_room]
    assert set(compare_decisions(expected, observed, done_requires_eligible=True)) == {
        DecisionFinding(_decision(2), "missing_decision"),
        DecisionFinding(_decision(3), "duplicate_observed"),
        DecisionFinding(_decision(2, room="room-b"), "unexpected_decision"),
    }


def test_unknown_is_not_zero_and_subset_only_applies_to_matching_definitions():
    expected = _labels()
    observed = [*expected[:2], replace(expected[2], done=False), expected[3]]
    findings = compare_decisions(expected, observed, done_requires_eligible=True)
    assert set(findings) == {
        DecisionFinding(_decision(4), "unavailable_done_observed"),
        DecisionFinding(_decision(4), "done_mismatch"),
    }
    observed_fold = [replace(expected[1], done=True)]
    assert compare_decisions(observed_fold, observed_fold, done_requires_eligible=False) == []
    assert DecisionFinding(_decision(3), "done_without_eligibility_observed") in compare_decisions(
        observed_fold, observed_fold, done_requires_eligible=True
    )


def test_two_turns_and_duplicate_join_remain_distinct():
    first = _labels()[0]
    second = replace(first, decision=_decision(2, action=22), facing_actor=3, facing_action=19)
    assert compare_decisions([first, second], [first, second], done_requires_eligible=True) == []
    assert compare_decisions([first, second], [first, first], done_requires_eligible=True) == [
        DecisionFinding(first.decision, "duplicate_observed"),
        DecisionFinding(second.decision, "missing_decision"),
    ]


def test_candidate_partition_preserves_primary_reasons_and_rejects_duplicate_join():
    labels = _labels()
    assert partition_decisions(labels) == {
        Eligibility.ELIGIBLE: {"raise_right": 1},
        Eligibility.EXCLUDED: {"call_only": 1},
        Eligibility.UNKNOWN: {"missing_stack": 1},
        Eligibility.UNSUPPORTED: {"unsupported_structure": 1},
    }
    with pytest.raises(ValueError, match="duplicate decision"):
        partition_decisions([*labels, labels[0]])


def test_real_parser_hand_player_projection_matches_independent_rfi_and_limp(monkeypatch):
    declare_native_stars_fixture(monkeypatch, ROOT)
    # These are hand/player projections, not source-action identities. The
    # existing raw oracles independently derive these two distinct definitions.
    expected = {}
    for segment in FIXTURE.read_text(encoding="utf-8").split("PokerStars Game #")[1:]:
        hand = segment.split(":", 1)[0]
        body = "PokerStars Game #" + segment
        rfi = _raw_rfi_decisions(body)
        eligible, limper = _raw_unopened_call_decisions(body)
        seats = {
            name: int(seat) for seat, name in re.findall(r"^Seat (\d+): (.+?) \(\$[0-9.]+ in chips\)$", body, re.M)
        }
        for name, seat in seats.items():
            chance, done = rfi[name]
            expected[(hand, name)] = (chance, done, int(seat in eligible), int(seat == limper), int(seat == limper))

    captured = []
    original = runner._stats_battery

    def capture(db, scrub):
        result = original(db, scrub)
        cursor = db.get_cursor()
        try:
            expected_cache = cursor.execute(
                """SELECT playerId, sum(street0OpenLimpChance), sum(street0OpenLimp),
                          sum(cnt_gp_open_opp), sum(cnt_gp_limp)
                   FROM HandsPlayers GROUP BY playerId ORDER BY playerId"""
            ).fetchall()
            cache_query = """SELECT playerId, sum(street0OpenLimpChance), sum(street0OpenLimp),
                                    sum(cnt_gp_open_opp), sum(cnt_gp_limp)
                             FROM HudCache GROUP BY playerId ORDER BY playerId"""
            assert cursor.execute(cache_query).fetchall() == expected_cache
            db.rebuild_cache(None, None, "HudCache")
            assert cursor.execute(cache_query).fetchall() == expected_cache
        finally:
            cursor.close()
        cursor = db.get_cursor()
        try:
            cursor.execute(
                "SELECT h.siteHandNo, p.name, hp.raiseFirstInChance, hp.raisedFirstIn, "
                "hp.street0OpenLimpChance, hp.street0OpenLimp, hp.cnt_gp_limp "
                "FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId "
                "JOIN Players p ON p.id = hp.playerId"
            )
            rows = cursor.fetchall()
            actual = {(str(hand), str(name)): tuple(values) for hand, name, *values in rows}
            assert len(actual) == len(rows)
            captured.append(actual)
        finally:
            cursor.close()
        return result

    monkeypatch.setattr(runner, "_stats_battery", capture)
    report = runner.run(
        [runner.Selection("fpdb-native-fixtures", FIXTURE_REL)],
        registry=fetch.load_registry(),
        repository=ROOT,
        stats=True,
    )
    assert len(report["cases"]) == 78
    assert len(expected) == 417
    assert len(captured) == 1
    assert captured[0] == expected
    assert tuple(sum(row[i] for row in expected.values()) for i in (0, 2, 3, 4)) == (236, 230, 32, 32)


def test_malformed_reasons_are_reported_without_crashing():
    key = DecisionId("room", "hand", "NLHE", 1, "preflop", 1, "rfi", "1")
    label = DecisionLabel(key, Eligibility.ELIGIBLE, "valid", False)
    for reason in (None, 42, ""):
        broken = replace(label, reason=reason)
        assert any(f.reason == "invalid_classification_observed"
                   for f in compare_decisions([label], [broken], done_requires_eligible=True))
        with pytest.raises(ValueError, match="invalid classification"):
            partition_decisions([broken])


@pytest.mark.parametrize("state", [Eligibility.ELIGIBLE, Eligibility.EXCLUDED])
def test_resolved_decisions_require_a_known_event(state):
    label = replace(_labels()[0], eligibility=state, done=None)
    findings = compare_decisions([label], [label], done_requires_eligible=True)
    assert set(findings) == {
        DecisionFinding(label.decision, "missing_done_expected"),
        DecisionFinding(label.decision, "missing_done_observed"),
    }
    with pytest.raises(ValueError, match="missing or invalid event"):
        partition_decisions([label])
