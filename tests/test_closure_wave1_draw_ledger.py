"""Independent synthetic and pinned native decision-key controls (#1564)."""

import csv
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.research_draw_advantage import _decision_ledger_rows, _matrix_generation_row


def _context(hand, player, action_no, count, opponents, *, can_raise=True, reason="legal"):
    return SimpleNamespace(
        hand_id=90000 + hand,
        database_hand_id=hand,
        player_id=player,
        variant="27_3draw",
        street=1,
        street_action_index=action_no,
        action_no=action_no,
        position=0,
        draw_number=1,
        cards_drawn=count,
        active_opponents=tuple(opponents),
        opponent_cards_drawn=tuple(opponents.items()),
        opponent_draw_rounds=tuple((name, 1) for name in opponents),
        facing_player=next(iter(opponents)) if len(opponents) == 1 else None,
        facing_action="bets",
        to_call=1,
        can_bet=False,
        can_check=False,
        can_call=True,
        can_fold=True,
        can_raise=can_raise,
        rule_version=None if can_raise is None else "synthetic-fixed-limit-v1",
        rule_provenance=None if can_raise is None else "synthetic-fixed-limit-v1",
        eligibility_reason=reason,
    )


def test_d06_keys_pairwise_unknown_and_actor_order():
    # These are independently tabulated actor counts and directed outcomes.
    expected = {
        ("PAT", "D1"): "hero_fewer",
        ("PAT", "D2"): "hero_fewer",
        ("D1", "PAT"): "hero_more",
        ("D1", "D2"): "hero_fewer",
        ("D2", "PAT"): "hero_more",
        ("D2", "D1"): "hero_more",
    }
    actors = ("PAT", "D1", "D2")
    counts = {"PAT": 0, "D1": 1, "D2": 2}
    keys = {(81, "PAT", 1, 2, 2, 1), (81, "D1", 1, 3, 3, 1), (81, "D2", 1, 4, 4, 1)}
    for order in (actors, actors[::-1]):
        decisions = [
            (
                _context(
                    81,
                    actor,
                    actors.index(actor) + 2,
                    counts[actor],
                    {other: counts[other] for other in order if other != actor},
                ),
                "checks",
            )
            for actor in order
        ]
        matrix = _matrix_generation_row(decisions, "27_3draw", "synthetic-fixed-limit-v1", 1, None)
        assert matrix["decision_count"] == 3
        assert matrix["pairwise_cell_count"] == 6
        assert matrix["multiway_counts"] == {
            "strictly_fewer_than_all": 1,
            "mixed_better_and_worse": 1,
            "strictly_more_than_all": 1,
        }
        assert {tuple(c["decision_id"]) for c in matrix["pairwise_cells"]} == keys
        assert {(c["player_id"], c["opponent_id"]): c["outcome"] for c in matrix["pairwise_cells"]} == expected
        assert all(c["site_hand_id"] == 90081 for c in matrix["pairwise_cells"])

    missing = _context(81, "D1", 3, 1, {"PAT": 0, "D2": None})
    matrix = _matrix_generation_row([(missing, "checks")], "27_3draw", "synthetic-fixed-limit-v1", 1, None)
    assert matrix["decision_count"] == 1
    assert matrix["multiway_counts"] == {"unknown": 1}
    assert {(c["opponent_id"], c["outcome"]) for c in matrix["pairwise_cells"]} == {
        ("PAT", "hero_more"),
        ("D2", "unknown"),
    }


def _cohort():
    # The independent labels are fixed before any response is assigned.
    labels = ["legal"] * 70 + ["cap"] * 15 + ["no_reopening"] * 10 + ["missing_policy"] * 5
    cases = []
    for i, label in enumerate(labels):
        right = True if label == "legal" else None if label == "missing_policy" else False
        context = _context(1000 + i, "Hero", 20, 0, {"V": 1}, can_raise=right, reason=label)
        action = "raises" if i < 21 else "calls"
        cases.append((context, action))
    return cases


def _raise_rows(cases):
    rows = _decision_ledger_rows(cases, "27_3draw", "synthetic-fixed-limit-v1", 1)
    selected = [r for r in rows if r["metric"] == "raise_pat_vs_draw"]
    keys = [tuple(r["decision_id"]) for r in selected]
    expected_keys = [(c.database_hand_id, c.player_id, c.street, c.street_action_index, c.action_no) for c, _ in cases]
    assert len(selected) == len(cases), "raw raise row count"
    assert all(n == 1 for n in Counter(keys).values()), "duplicate raw raise decision key"
    assert Counter(keys) == Counter(expected_keys), "raw raise decision keys"
    sources = {key: c.rule_provenance for key, (c, _) in zip(expected_keys, cases, strict=True)}
    for key, row in zip(keys, selected, strict=True):
        assert row["rule_provenance"] == sources[key], "raw raise rule provenance"
        assert row["rule_version"] == "synthetic-fixed-limit-v1", "raw raise profile version"
    return {key: (r["state"], r["numerator"], r["eligibility_reason"]) for key, r in zip(keys, selected, strict=True)}


def _expected_rows():
    expected = {}
    for i in range(100):
        label = "legal" if i < 70 else "cap" if i < 85 else "no_reopening" if i < 95 else "missing_policy"
        state = "eligible" if i < 70 else "unknown" if i >= 95 else "unsupported"
        expected[(1000 + i, "Hero", 1, 20, 20)] = (state, i < 21, label)
    return expected


def test_fixed_limit_100_keys_transformations_and_equal_total_swap():
    cases = _cohort()
    expected = _expected_rows()
    assert _raise_rows(cases) == expected
    assert sum(v[1] for v in expected.values()) == 21
    assert sum(v[0] == "eligible" for v in expected.values()) == 70

    cases[21] = (cases[21][0], "raises")
    expected[(1021, "Hero", 1, 20, 20)] = ("eligible", True, "legal")
    assert _raise_rows(cases) == expected  # 22/70

    cases[95][0].can_raise = True
    cases[95][0].rule_version = "synthetic-fixed-limit-v1"
    cases[95][0].rule_provenance = "synthetic-fixed-limit-v1"
    cases[95][0].eligibility_reason = "legal"
    expected[(1095, "Hero", 1, 20, 20)] = ("eligible", False, "legal")
    cases[21] = (cases[21][0], "calls")
    expected[(1021, "Hero", 1, 20, 20)] = ("eligible", False, "legal")
    assert _raise_rows(cases) == expected  # 21/71

    # Swap the decision-time rights of two calls. Totals remain identical.
    cases[22][0].can_raise, cases[70][0].can_raise = False, True
    cases[22][0].eligibility_reason, cases[70][0].eligibility_reason = "cap", "legal"
    actual = _raise_rows(cases)
    assert sorted(actual.values()) == sorted(expected.values())
    with pytest.raises(AssertionError):
        assert actual == expected


@pytest.mark.parametrize(
    ("case", "own", "opponents", "rounds", "expected_category", "expected_cells"),
    [
        ("M07", 1, {"A": 0, "B": None}, (("A", 1), ("B", 1)), "unknown", {("A", "hero_more"), ("B", "unknown")}),
        ("M09", 3, {"A": 4}, (("A", 1),), "strictly_fewer_than_all", {("A", "hero_fewer")}),
        ("M10", 1, {"A": 2}, (("A", 0),), "unknown", {("A", "unknown")}),
    ],
)
def test_named_matrix_controls_keep_exact_actor_round_and_counts(
    case, own, opponents, rounds, expected_category, expected_cells
):
    for order in (opponents, dict(reversed(list(opponents.items())))):
        context = _context(81, case, 7, own, order)
        context.opponent_draw_rounds = rounds
        matrix = _matrix_generation_row([(context, "checks")], "27_3draw", "synthetic-fixed-limit-v1", 1, None)
        assert matrix["decision_count"] == 1
        assert matrix["multiway_counts"] == {expected_category: 1}
        assert {(c["opponent_id"], c["outcome"]) for c in matrix["pairwise_cells"]} == expected_cells
        assert {tuple(c["decision_id"]) for c in matrix["pairwise_cells"]} == {(81, case, 1, 7, 7, 1)}


def test_internal_hand_key_swap_is_detected_with_unchanged_site_ids_and_totals():
    cases = [(_context(81, "Hero", 20, 0, {"V": 1}), "calls"), (_context(82, "Hero", 20, 0, {"V": 1}), "calls")]
    rows = [
        r
        for r in _decision_ledger_rows(cases, "27_3draw", "synthetic-fixed-limit-v1", 1)
        if r["metric"] == "raise_pat_vs_draw"
    ]
    expected = [(90081, (81, "Hero", 1, 20, 20), "eligible"), (90082, (82, "Hero", 1, 20, 20), "eligible")]
    observed = [(r["site_hand_id"], tuple(r["decision_id"]), r["state"]) for r in rows]
    assert observed == expected
    swapped = [
        (site, (other[1][0], *key[1:]), state)
        for (site, key, state), other in zip(observed, observed[::-1], strict=True)
    ]
    assert sorted(s for _, _, s in swapped) == sorted(s for _, _, s in observed)
    assert [site for site, _, _ in swapped] == [site for site, _, _ in observed]
    with pytest.raises(AssertionError):
        assert swapped == expected


@pytest.mark.parametrize(
    ("fixture_id", "parser_name", "relative_path", "source_id", "stored_id"),
    [
        (
            "kingsclub-37581342",
            "KingsClub",
            "regression-test-files/cash/KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt",
            "37581342",
            37581342,
        ),
        (
            "merge-33997611-33",
            "Merge",
            "regression-test-files/cash/Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt",
            "33997611-33",
            3399761133,
        ),
    ],
)
def test_native_grid_reconciles_scoped_keys_before_metric_totals(
    fixture_id, parser_name, relative_path, source_id, stored_id
):
    from fpdb_3_legacy import Configuration
    from fpdb_3_legacy.KingsClubToFpdb import KingsClub
    from fpdb_3_legacy.MergeToFpdb import Merge
    from fpdb_3_legacy.research_draw_advantage import DRAW_METRICS, analyze_draw_advantage_hands

    root = Path(__file__).resolve().parents[1]
    with (root / "docs/wave10-decision-ledger.csv").open(newline="", encoding="utf-8") as source:
        expected = [r for r in csv.DictReader(source) if r["fixture_id"] == fixture_id]
    # The source spelling and its pinned storage ID are separate contracts.
    # Merge's parser stores the concatenated numeric components.
    assert {r["external_hand_id"] for r in expected} == {source_id}
    parser = {"KingsClub": KingsClub, "Merge": Merge}[parser_name]
    config = Configuration.Config(file=str(root / "HUD_config.xml.example"))
    (hand,) = parser(config=config, in_path=str(root / relative_path), autostart=True).getProcessedHands()
    report = analyze_draw_advantage_hands({81: hand})
    actual = {
        (
            str(r["site_hand_id"]),
            r["database_hand_id"],
            r["player_id"],
            r["draw_number"],
            r["action_no"],
            r["metric"],
        ): r
        for r in report.decision_ledger
    }
    # Independently pinned first global action of each draw street in the
    # source fixtures. The local index counts preceding events on that street.
    street_starts = {
        "kingsclub-37581342": {1: 17, 2: 24, 3: 32},
        "merge-33997611-33": {1: 7, 2: 11, 3: 16},
    }[fixture_id]
    expected_keys = {
        (str(stored_id), 81, r["player"], int(r["round"]), int(r["action_index"]), metric)
        for r in expected
        for metric in DRAW_METRICS
    }
    assert len(expected_keys) == len(expected) * len(DRAW_METRICS)
    assert len(actual) == len(report.decision_ledger)
    assert set(actual) == expected_keys
    assert [
        (r["player_id"], r["draw_number"], r["action_no"])
        for r in report.decision_ledger
        if r["metric"] == DRAW_METRICS[0]
    ] == [(r["player"], int(r["round"]), int(r["action_index"])) for r in expected]
    for r in expected:
        for metric in DRAW_METRICS:
            key = (str(stored_id), 81, r["player"], int(r["round"]), int(r["action_index"]), metric)
            row = actual[key]
            street = int(r["round"])
            action = int(r["action_index"])
            assert tuple(row["decision_id"]) == (
                81, r["player"], street, action - street_starts[street], action
            )
            assert (row["state"], int(row["numerator"])) == (r[metric + "_state"], int(r[metric + "_numerator"]))
