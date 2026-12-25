"""Independent, manually counted synthetic decision populations for #1500."""

import csv
import hashlib
import inspect
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.draw_advantage import summarize_heads_up_draw_decisions
from fpdb_3_legacy.draw_advantage_matrix import DecisionComparison, classify_multiway, summarize_decisions
from fpdb_3_legacy.draw_response_advantage import DrawBettingAction, summarize_draw_raise_responses
from tools.wave10_corpus_inventory import canonical_source_bytes

LEDGER = Path(__file__).resolve().parents[1] / "docs/wave10-decision-ledger.csv"

# Action numbers independently transcribed from the two source sequences.
NATIVE_ACTIONS = {
    "kingsclub-37581342": (20, 21, 22, 23, 27, 28, 29, 30, 31, 34, 35, 36),
    "merge-33997611-33": (9, 10, 13, 14, 15, 18, 19, 20),
}


def _ledger_indices_match(rows, fixture_id):
    return tuple(int(row["action_index"]) for row in rows) == NATIVE_ACTIONS[fixture_id]


def _context(own, other, *, variant="a5_3draw", facing=False, can_raise=True, **changes):
    fields = dict(
        hand_id=101,
        database_hand_id=501,
        player_id="Hero",
        variant=variant,
        draw_number=2,
        action_no=12,
        cards_drawn=own,
        opponent_cards_drawn=(("B", other),),
        opponent_draw_rounds=(("B", 2),),
        active_opponents=("B",),
        opponents_able_to_respond=("B",),
        can_check=not facing,
        can_bet=not facing,
        can_raise=can_raise,
        can_call=True,
        can_fold=True,
        to_call=1 if facing else 0,
        facing_action="bets" if facing else None,
        facing_player="B" if facing else None,
        prior_actions=(DrawBettingAction(7, "Hero", "checks"), DrawBettingAction(8, "B", "bets")),
        rule_version="synthetic-wave10-v1",
    )
    return SimpleNamespace(**(fields | changes))


@pytest.mark.parametrize("variant", ["a5_3draw", "27_3draw"])
def test_opening_populations_are_hand_counted(variant):
    # Four advantageous choices, two disadvantageous, two equal.
    # D3 against D4 is advantageous despite the common display bucket.
    rows = [
        (_context(1, 2, variant=variant), "bets"),
        (_context(3, 4, variant=variant), "checks"),
        (_context(0, 3, variant=variant), "bets"),
        (_context(0, 1, variant=variant), "checks"),
        (_context(3, 2, variant=variant), "bets"),
        (_context(2, 1, variant=variant), "checks"),
        (_context(2, 2, variant=variant), "bets"),
        (_context(0, 0, variant=variant), "checks"),
    ]
    actual = summarize_heads_up_draw_decisions(rows)[variant]
    for metric, numerator, denominator in (
        ("bet_draw_advantage", 2, 4),
        ("bet_draw_disadvantage", 1, 2),
        ("bet_equal_draw", 1, 2),
        ("bet_pat_vs_draw", 1, 2),
    ):
        assert actual[metric]["numerator"] == numerator
        assert actual[metric]["denominator"] == denominator


@pytest.mark.parametrize("variant", ["a5_3draw", "27_3draw"])
def test_observed_fold_and_legal_responses_have_distinct_denominators(variant):
    # The 20 recorded raises remain observed non-folds when rights are unknown.
    observed = [
        (_context(1, 0, variant=variant, facing=True, can_raise=None), action)
        for action, count in (("folds", 40), ("calls", 40), ("raises", 20))
        for _ in range(count)
    ]
    assert summarize_heads_up_draw_decisions(observed)[variant]["fold_vs_pat"] == {
        "numerator": 40,
        "denominator": 100,
        "unknown": 0,
        "unsupported": 0,
    }
    # One raise, one call, one fold with a proven raise opportunity.
    # The fourth action lacks rights and must not enter the denominator.
    for own, other, metric in (
        (0, 2, "raise_pat_vs_draw"),
        (3, 1, "check_raise_draw_disadvantage"),
    ):
        rows = [(_context(own, other, variant=variant, facing=True), action) for action in ("raises", "calls", "folds")]
        rows.append((_context(own, other, variant=variant, facing=True, can_raise=None), "raises"))
        counts = summarize_draw_raise_responses(rows)[variant]["synthetic-wave10-v1"][metric]
        assert (counts["numerator"], counts["denominator"], counts["unknown"]) == (1, 3, 1)


def test_multiway_decisions_and_pairs_have_different_grains():
    # One decision per row; the first has two pair comparisons.
    rows = (
        DecisionComparison("mixed", 1, {"B": 2, "C": 0}, "a5_3draw"),
        DecisionComparison("partial", 1, {"B": 1, "C": 2}, "a5_3draw"),
        DecisionComparison("unknown", 1, {"B": 2, "C": None}, "a5_3draw"),
    )
    counts = summarize_decisions(rows)
    assert {str(key): value for key, value in counts.items()} == {
        "mixed_better_and_worse": 1,
        "partial_tie_and_fewer_than_rest": 1,
        "unknown": 1,
    }
    assert str(classify_multiway(3, {"B": 4}, "a5_3draw")) == "strictly_fewer_than_all"


def _assert_native_report(hand, expected):
    from fpdb_3_legacy.research_draw_advantage import analyze_draw_advantage_hands
    from tools.wave10_statistical_diff import METRICS

    report = analyze_draw_advantage_hands({1: hand})
    actual_metrics = {(r["action_no"], r["metric"]): r for r in report.decision_ledger}
    actual_pairs = {
        (cell["decision_id"][4], cell["opponent_id"]): cell
        for group in report.draw_matrix
        for cell in group["pairwise_cells"]
    }
    assert len(actual_metrics) == len(expected) * len(METRICS)
    expected_pair_keys = set()
    for row in expected:
        action_index = int(row["action_index"])
        for metric in METRICS:
            actual = actual_metrics[action_index, metric]
            expected_state = row[metric + "_state"]
            csv_numerator = int(row[metric + "_numerator"])
            if expected_state != "eligible":
                assert csv_numerator == 0  # legacy annotation convention
            expected_numerator = csv_numerator if expected_state == "eligible" else None
            assert (actual["state"], actual["numerator"]) == (expected_state, bool(csv_numerator))
            assert int(row[metric + "_denominator"]) == int(actual["state"] == "eligible")
            exported_numerator = row[metric + "_actual_numerator"]
            assert (
                row[metric + "_actual_state"],
                exported_numerator,
                int(row[metric + "_actual_denominator"]),
            ) == (actual["state"], expected_numerator, int(actual["state"] == "eligible"))
        own = int(row["draw_count"]) if row["draw_count"] else None
        for item in row["opponent_counts"].split("|"):
            opponent, value = item.split(":")
            other = None if value == "?" else int(value)
            key = (action_index, opponent)
            expected_pair_keys.add(key)
            outcome = (
                "unknown"
                if own is None or other is None
                else "hero_fewer"
                if own < other
                else "hero_more"
                if own > other
                else "equal"
            )
            cell = actual_pairs[key]
            assert (cell["hero_count"], cell["opponent_count"], cell["outcome"]) == (own, other, outcome)
    assert set(actual_pairs) == expected_pair_keys
    assert sum(group["decision_count"] for group in report.draw_matrix) == len(expected)
    from collections import Counter, defaultdict

    expected_multiway = defaultdict(Counter)
    for row in expected:
        own = int(row["draw_count"]) if row["draw_count"] else None
        others = [
            None if item.split(":")[1] == "?" else int(item.split(":")[1]) for item in row["opponent_counts"].split("|")
        ]
        if own is None or any(other is None for other in others):
            outcome = "unknown"
        else:
            signs = {0 if own == other else -1 if own < other else 1 for other in others}
            outcome = {
                frozenset({-1}): "strictly_fewer_than_all",
                frozenset({1}): "strictly_more_than_all",
                frozenset({0}): "equal_to_all",
                frozenset({-1, 0}): "partial_tie_and_fewer_than_rest",
                frozenset({1, 0}): "partial_tie_and_more_than_rest",
            }.get(frozenset(signs), "mixed_better_and_worse")
        expected_multiway[int(row["round"])][outcome] += 1
    actual_multiway = defaultdict(Counter)
    for group in report.draw_matrix:
        actual_multiway[group["draw_number"]].update(group["multiway_counts"])
    assert actual_multiway == expected_multiway


@pytest.mark.parametrize("fixture_id", ["kingsclub-37581342", "merge-33997611-33"])
def test_native_decision_facts_match_independent_ledger(fixture_id):
    from fpdb_3_legacy import Configuration
    from fpdb_3_legacy.KingsClubToFpdb import KingsClub
    from fpdb_3_legacy.MergeToFpdb import Merge
    from fpdb_3_legacy.player_situations import decision_contexts

    root = Path(__file__).resolve().parents[1]
    parser, path = {
        "kingsclub-37581342": (
            KingsClub,
            root / "regression-test-files/cash/KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt",
        ),
        "merge-33997611-33": (
            Merge,
            root / "regression-test-files/cash/Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt",
        ),
    }[fixture_id]
    with LEDGER.open(newline="", encoding="utf-8") as source:
        expected = [row for row in csv.DictReader(source) if row["fixture_id"] == fixture_id]
    assert _ledger_indices_match(expected, fixture_id)
    assert {row["source_hash"] for row in expected} == {
        hashlib.sha256(canonical_source_bytes(path.read_bytes())).hexdigest()
    }
    config = Configuration.Config(file="HUD_config.xml.example")
    (hand,) = parser(config=config, in_path=str(path), autostart=True).getProcessedHands()
    hand.stats.getStats(hand)
    actions = hand.stats.getHandsActions()
    contexts = {c.action_no: c for c in decision_contexts(hand, hand.stats.getHandsPlayers(), actions)}
    by_action = {int(row["actionNo"]): row for row in actions.values()}
    _assert_native_report(hand, expected)
    for row in expected:
        context = contexts[int(row["action_index"])]
        counts = {}
        for item in row["opponent_counts"].split("|"):
            player, count = item.split(":")
            counts[player] = None if count == "?" else int(count)
        assert (context.player_id, context.draw_number, context.cards_drawn) == (
            row["player"],
            int(row["round"]),
            int(row["draw_count"]) if row["draw_count"] else None,
        )
        assert dict(context.opponent_cards_drawn) == counts
        assert (context.facing_player or "") == row["facing_player"]
        assert by_action[context.action_no]["actionType"] == row["action"]
        if row["metric"] == "fold_vs_pat":
            from fpdb_3_legacy.draw_advantage import fold_vs_pat

            result = fold_vs_pat(context, row["action"])
            assert (
                (int(result.bet), int(result.eligible))
                == (int(row["expected_numerator"]), int(row["expected_denominator"]))
                == (int(row["actual_numerator"]), int(row["actual_denominator"]))
            )


def test_zero_discard_without_pat_evidence_is_invalid():
    from fpdb_3_legacy.draw_evidence import EvidenceState, resolve_opponent_draw

    event = SimpleNamespace(
        player_id="B",
        draw_number=2,
        cards_drawn=0,
        explicit_pat=False,
        source_action_no=8,
        reported_num_discarded=0,
    )
    ctx = _context(1, 0, draw_observations=(event,))
    result = resolve_opponent_draw(ctx, "B")
    assert result.state == EvidenceState.INVALID
    assert result.count is None


@pytest.mark.skipif(
    "short_raise_events"
    not in inspect.signature(
        __import__("fpdb_3_legacy.fixed_limit_eligibility", fromlist=["FixedLimitRound"]).FixedLimitRound
    ).parameters,
    reason="requires the #1556 fixed-limit short-all-in policy",
)
def test_unknown_short_all_in_threshold_cannot_grant_raise():
    from decimal import Decimal as D

    from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRound, FixedLimitRules

    # A acted at 1. The short all-in moved the price to 1.5.
    # No room rule specifies whether this movement reopens A's action.
    state = FixedLimitRound(
        {"A": D("10"), "B": D("0"), "C": D("10")},
        {"A": D("1"), "B": D("1.5")},
        live_price=D("1.5"),
        all_in={"B"},
        last_action_price={"A": D("1")},
        short_raise_events=[(D("1"), D("1.5"))],
    )
    decision = state.decision("A", FixedLimitRules(D("1"), 4, all_in_full_bet_fraction=None, heads_up_uncapped=False))
    assert decision.action_reopened is None
    assert decision.can_raise is None


def test_observed_raise_does_not_prove_raise_eligibility():
    # A recorded raise is evidence of the action only, even when its
    # individual legal right is unknown.
    ctx = _context(0, 2, facing=True, can_raise=None)
    counts = summarize_draw_raise_responses(((ctx, "raises"),))[ctx.variant][ctx.rule_version]["raise_pat_vs_draw"]
    assert counts == {"numerator": 0, "denominator": 0, "unknown": 1, "unsupported": 0}


@pytest.mark.parametrize(
    ("opponents", "expected"),
    [
        ({"B": 2, "C": 4}, "strictly_fewer_than_all"),
        ({"B": 0, "C": 1}, "strictly_more_than_all"),
        ({"B": 2, "C": 2}, "equal_to_all"),
        ({"B": 2, "C": 4}, "partial_tie_and_fewer_than_rest"),
        ({"B": 2, "C": 0}, "partial_tie_and_more_than_rest"),
        ({"B": 0, "C": 4}, "mixed_better_and_worse"),
        ({"B": 4, "C": None}, "unknown"),
        ({}, "no_opponents"),
    ],
)
def test_exact_multiway_categories(opponents, expected):
    own = 2
    if expected == "strictly_fewer_than_all":
        own = 1
    assert str(classify_multiway(own, opponents, "a5_3draw")) == expected


def test_future_information_cannot_change_opening_population():
    initial = _context(1, 2)
    future = _context(1, 2, future_cards=("As",), showdown="loss", final_result=-100)
    for context in (initial, future):
        counts = summarize_heads_up_draw_decisions(((context, "bets"),))["a5_3draw"]["bet_draw_advantage"]
        assert counts == {"numerator": 1, "denominator": 1, "unknown": 0, "unsupported": 0}


def test_explicitly_impossible_raise_is_not_an_observed_fold_response():
    ctx = _context(1, 0, facing=True, can_raise=False)
    counts = summarize_heads_up_draw_decisions(((ctx, "raises"),))["a5_3draw"]["fold_vs_pat"]
    assert counts == {"numerator": 0, "denominator": 0, "unknown": 1, "unsupported": 0}


@pytest.mark.parametrize(
    ("code", "events", "status"),
    [
        (1, [{"phase": "call", "assertion": True, "exception": "AssertionError"}], "KILLED"),
        (1, [{"phase": "call", "assertion": False, "exception": "ValueError"}], "BLOCKED"),
        (1, [{"phase": "setup", "assertion": False, "exception": "RuntimeError"}], "BLOCKED"),
        (2, [{"phase": "collection", "assertion": False, "exception": "collection error"}], "BLOCKED"),
        (1, None, "BLOCKED"),
        (0, [], "SURVIVED"),
    ],
)
def test_mutation_failure_requires_test_assertion(code, events, status):
    from tools.wave10_draw_mutations import classify_execution

    assert classify_execution(code, events)[0] == status


@pytest.mark.parametrize("fixture_id", NATIVE_ACTIONS)
def test_native_ledger_rejects_missing_or_duplicate_actions(fixture_id):
    rows = [{"action_index": str(index)} for index in NATIVE_ACTIONS[fixture_id]]
    assert _ledger_indices_match(rows, fixture_id)
    assert not _ledger_indices_match(rows[:-1], fixture_id)
    assert not _ledger_indices_match(rows + rows[-1:], fixture_id)


def test_pinned_phenom_source_level_fold_control():
    from fpdb_3_legacy.player_situations import decision_contexts

    # Project the indexed outcomes onto a normalized action stream. This is
    # not a native Phenom import. The walker establishes the actual bettor.
    # 313c5cee418a is the format example indexed by #1500. Source:
    # https://github.com/PokeitCo/fpdb-chaz/blob/79780ff2ebebc0ab2c1aa30c31f74c0b82e311ca/pyfpdb/regression-test-files/cash/Phenom/Draw/3-Draw-Limit-6max-USD-50-100-202605.hero.draws.txt
    controls = (
        ("313c5cee418a", 2, "folds"),
        ("c15455c3c076", 2, "folds"),
        ("d787f40c8798", 3, "calls"),
    )
    decisions = []
    for _source, source_round, action in controls:
        hand, players, actions = _kings_synthetic_actions()
        # This is a synthetic 2-7 projection onto a local action stream.
        hand.gametype["category"] = "27_3draw"
        action_index = 29 if source_round == 2 else 36
        actor, bettor = ("Hero", "Player3") if source_round == 2 else ("Player3", "Hero")
        if source_round == 2:
            players = {name: value for name, value in players.items() if name != "Player2"}
            actions = [row for row in actions if row["player"] != "Player2"]
        actions = [row for row in actions if row["actionNo"] <= action_index]
        for row in actions:
            if row["actionNo"] == action_index:
                row.update(actionType=action, facingActionType="bets")
        context = next(c for c in decision_contexts(hand, players, actions) if c.action_no == action_index)
        assert (context.player_id, context.draw_number, context.facing_player, context.facing_action) == (
            actor,
            source_round,
            bettor,
            "bets",
        )
        assert dict(context.opponent_cards_drawn) == {bettor: 0}
        decisions.append((context, action))
    assert summarize_heads_up_draw_decisions(decisions)["27_3draw"]["fold_vs_pat"] == {
        "numerator": 2,
        "denominator": 3,
        "unknown": 0,
        "unsupported": 0,
    }


def test_mixed_inventory_includes_ftp_mix():
    from tools.wave10_corpus_inventory import fixture_paths

    path = "regression-test-files/cash/FTP/Mix/10Game-6max-USD-2.50-5.201104.Sample.txt"
    assert path in fixture_paths(path.encode("utf-8") + b"\0")


def test_unknown_mutation_selection_is_rejected():
    from tools.wave10_draw_mutations import run

    with pytest.raises(ValueError, match="known mutation IDs"):
        run(["999"])
    with pytest.raises(ValueError, match="known mutation IDs"):
        run([])


def test_native_rate_metadata_cannot_pass_with_wrong_state_rate_or_version():
    from tools.wave10_statistical_diff import rate_matches

    counts = (0, 0, 2, 1)
    fields = dict(
        numerator=0, denominator=0, unknown=2, unsupported=1, state="unknown", rate=None, rule_version="UNKNOWN"
    )
    assert rate_matches(SimpleNamespace(**fields), counts)
    for change in ({"state": "ok"}, {"rate": 0.0}, {"rule_version": "invented"}):
        assert not rate_matches(SimpleNamespace(**(fields | change)), counts)


def _kings_synthetic_actions():
    from fpdb_3_legacy import Configuration
    from fpdb_3_legacy.KingsClubToFpdb import KingsClub

    path = (
        Path(__file__).resolve().parents[1]
        / "regression-test-files/cash/KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt"
    )
    (hand,) = KingsClub(
        config=Configuration.Config(file="HUD_config.xml.example"), in_path=str(path), autostart=True
    ).getProcessedHands()
    hand.stats.getStats(hand)
    return hand, hand.stats.getHandsPlayers(), [dict(row) for row in hand.stats.getHandsActions().values()]


@pytest.mark.parametrize("corruption", ["round", "external_hand_id"])
def test_standalone_diff_rejects_corrupted_native_metadata(tmp_path, monkeypatch, corruption):
    from fpdb_3_legacy.research_draw_advantage import analyze_draw_advantage_hands
    from tools import wave10_statistical_diff as diff

    hand, _, _ = _kings_synthetic_actions()
    report = analyze_draw_advantage_hands({1: hand})
    with LEDGER.open(newline="") as source:
        reader = csv.DictReader(source)
        fields, rows = reader.fieldnames, list(reader)
    for row in rows:
        if row["fixture_id"] == "kingsclub-37581342" and row["action_index"] in {"20", "27"}:
            if corruption == "round":
                row["round"] = "2" if row["action_index"] == "20" else "1"
            else:
                row["external_hand_id"] = "99999999"
    changed = tmp_path / "ledger.csv"
    with changed.open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    monkeypatch.setattr(diff, "LEDGER", changed)
    with pytest.raises(ValueError, match="metadata"):
        diff.reconcile_decisions("KingsClub", report)


def test_intervening_call_keeps_actual_bettor_and_nonpat_fold_excluded():
    from dataclasses import replace

    from fpdb_3_legacy.player_situations import decision_contexts

    hand, players, actions = _kings_synthetic_actions()
    # Synthetic projection of a bet, an intervening call, and a fold.
    actions = [row for row in actions if row["actionNo"] <= 30]
    for row in actions:
        if row["actionNo"] == 29:
            row.update(player="Player2", actionType="calls")
        elif row["actionNo"] == 30:
            row.update(player="Hero", actionType="folds", toCall=8800, facingActionType="bets")
    context = next(c for c in decision_contexts(hand, players, actions) if c.action_no == 30)
    assert (context.player_id, context.facing_player, context.facing_action) == ("Hero", "Player3", "bets")
    assert set(context.active_opponents) == {"Player2", "Player3"}
    assert not summarize_heads_up_draw_decisions(((context, "folds"),))["a5_3draw"]["fold_vs_pat"]["denominator"]

    # A separate heads-up projection represents the #1500 exclusion when
    # the true bettor drew. The observed fold alone cannot create a PAT.
    hand, _, actions = _kings_synthetic_actions()
    context = next(c for c in decision_contexts(hand, hand.stats.getHandsPlayers(), actions) if c.action_no == 36)
    observations = tuple(
        replace(row, cards_drawn=1, explicit_pat=False, reported_num_discarded=1)
        if row.player_id == "Hero" and row.draw_number == 3
        else row
        for row in context.draw_observations
    )
    context = replace(
        context,
        draw_observations=observations,
        opponent_cards_drawn=(("Hero", 1),),
        opponent_draw_rounds=(("Hero", 3),),
    )
    counts = summarize_heads_up_draw_decisions(((context, "folds"),))["a5_3draw"]["fold_vs_pat"]
    assert (counts["numerator"], counts["denominator"], counts["unsupported"]) == (0, 0, 1)


def test_pinned_multiway_raise_controls_keep_unknown_rights():
    from fpdb_3_legacy.draw_response_advantage import (
        classify_check_raise_draw_disadvantage,
        classify_raise_pat_vs_draw,
    )

    # Synthetic projections of the #1500 source-level examples, not native
    # Phenom imports. The extra caller cannot supply a missing raise right.
    # 531689921580 R2: Player16 is pat, Player56 bets D1 and
    # Player44 calls. The caller's draw is left unknown.
    pat = _context(
        0,
        1,
        variant="27_3draw",
        facing=True,
        can_raise=None,
        player_id="Player16",
        facing_player="Player56",
        active_opponents=("Player56", "Player44"),
        opponent_cards_drawn=(("Player56", 1), ("Player44", None)),
        opponent_draw_rounds=(("Player56", 2), ("Player44", 2)),
        prior_actions=(DrawBettingAction(8, "Player56", "bets"), DrawBettingAction(9, "Player44", "calls")),
    )
    result = classify_raise_pat_vs_draw(pat, "raises")
    assert not result.eligible and result.reason == "unknown_raise_eligibility"
    assert str(classify_multiway(0, {"Player56": 1, "Player44": None}, "27_3draw")) == "unknown"
    # ebac37187c93 R1: Player14 checks D3 against D2/D2, then
    # faces Player56's bet after Player16 calls.
    check = _context(
        3,
        2,
        variant="27_3draw",
        draw_number=1,
        facing=True,
        can_raise=None,
        player_id="Player14",
        facing_player="Player56",
        active_opponents=("Player56", "Player16"),
        opponent_cards_drawn=(("Player56", 2), ("Player16", 2)),
        opponent_draw_rounds=(("Player56", 1), ("Player16", 1)),
        prior_actions=(
            DrawBettingAction(7, "Player14", "checks"),
            DrawBettingAction(8, "Player56", "bets"),
            DrawBettingAction(9, "Player16", "calls"),
        ),
    )
    result = classify_check_raise_draw_disadvantage(check, "raises")
    assert not result.eligible and result.reason == "unknown_raise_eligibility"
    assert str(classify_multiway(3, {"Player56": 2, "Player16": 2}, "27_3draw")) == "strictly_more_than_all"


@pytest.mark.parametrize(
    ("site", "external_id"),
    [
        ("Merge", "3399-7611-33"),
        ("Merge", "3399761133"),
        ("Merge", " 33997611-33"),
        ("Merge", "33997611-33 "),
        ("KingsClub", "3758-1342"),
        ("KingsClub", "037581342"),
    ],
)
def test_native_hand_id_rejects_noncanonical_spellings(site, external_id):
    from tools.wave10_statistical_diff import native_site_hand_id

    with pytest.raises(ValueError, match="native decision metadata ID"):
        native_site_hand_id(site, external_id)
