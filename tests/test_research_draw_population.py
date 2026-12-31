"""Decision-level Research population tests over persisted native hand rows."""

from __future__ import annotations

import shutil
from collections import Counter
from decimal import Decimal
from pathlib import Path

from fpdb_3_legacy.analytics_query import Query, compile_decision_ids, run_query
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.research_draw_advantage import DrawRuleProfile, run_draw_advantage_research
from tests.helpers.declared_history import NATIVE_POKERSTARS

FIVEDRAW = Path(__file__).parent / "fixtures/hands/pokerstars/draw/5card_draw.txt"
TRIPLE_DRAW = (
    Path(__file__).parents[1]
    / "regression-test-files/cash/Stars/Draw/3-Draw-Limit-USD-0.10-0.20-200911.txt"
)


def _import_fixture(importer, fixture: Path, tmp_path: Path, name: str | None = None) -> Path:
    destination = tmp_path / (name or fixture.name)
    shutil.copy(fixture, destination)
    importer.addImportFile(str(destination), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    return destination


def _load(db, config, hand_id):
    return hand_factory(hand_id, config, db)


def _rate_counts(report):
    return {
        (row.variant, row.rule_version, row.draw_number, row.metric): (
            row.numerator, row.denominator, row.unknown, row.unsupported
        )
        for row in report.rates
    }


def _matrix_counts(report):
    return {
        (row["variant"], row["rule_version"], row["draw_number"], row["position"]): (
            Counter(row["multiway_counts"]), Counter(row["pairwise_cell_counts"])
        )
        for row in report.draw_matrix
    }


def test_player_filter_keeps_selected_decisions_and_full_hand_context(
    importer, fresh_db, legacy_config, tmp_path
) -> None:
    _import_fixture(importer, FIVEDRAW, tmp_path)
    assert importer.runImport()[0] == 1
    def loader(hand_id):
        return _load(fresh_db, legacy_config, hand_id)

    whole_hand = run_draw_advantage_research(fresh_db, {}, load_hand=loader)
    player_a = run_draw_advantage_research(
        fresh_db, {"player": ["Player1"]}, load_hand=loader
    )
    player_b = run_draw_advantage_research(
        fresh_db, {"player": ["Player2"]}, load_hand=loader
    )

    assert whole_hand.coverage["candidate_hands"] == 1
    assert player_a.coverage["candidate_hands"] == player_b.coverage["candidate_hands"] == 1
    assert {row["player_id"] for row in player_a.decision_ledger} == {"Player1"}
    assert {row["player_id"] for row in player_b.decision_ledger} == {"Player2"}
    all_decision_ids = {tuple(row["decision_id"]) for row in whole_hand.decision_ledger}
    a_decision_ids = {tuple(row["decision_id"]) for row in player_a.decision_ledger}
    b_decision_ids = {tuple(row["decision_id"]) for row in player_b.decision_ledger}
    assert a_decision_ids.isdisjoint(b_decision_ids)
    assert all_decision_ids == a_decision_ids | b_decision_ids

    # Player1's selected opening bet can still use Player2's draw evidence from
    # the complete hand prefix, even though Player2's own decisions are not in
    # Player1's selected denominator.
    opening = next(
        row for row in player_a.decision_ledger
        if row["action_type"] == "bets" and row["metric"] == "bet_draw_advantage"
    )
    assert opening["player_id"] == "Player1"
    assert opening["opponent_id"] == "Player2"
    assert opening["opponent_count"] == 3

    all_counts = _rate_counts(whole_hand)
    a_counts = _rate_counts(player_a)
    b_counts = _rate_counts(player_b)
    assert set(a_counts) == set(b_counts) == set(all_counts)
    for key, counts in all_counts.items():
        assert tuple(a + b for a, b in zip(a_counts[key], b_counts[key], strict=True)) == counts

    all_matrix = _matrix_counts(whole_hand)
    player_matrix = _matrix_counts(player_a)
    player_matrix.update(_matrix_counts(player_b))
    assert all_matrix == player_matrix


def test_combined_filters_select_one_decision_and_empty_population_is_empty(
    importer, fresh_db, legacy_config, tmp_path
) -> None:
    _import_fixture(importer, FIVEDRAW, tmp_path)
    assert importer.runImport()[0] == 1
    def loader(hand_id):
        return _load(fresh_db, legacy_config, hand_id)
    fixture_profile = DrawRuleProfile("population-fixture-v1", {0: Decimal("1"), 1: Decimal("1")}, 4)
    filters = {
        "player": ["Player1"],
        "site": ["PokerStars.COM"],
        "game": ["fivedraw"],
        "position": [-1],
        "action_taken": ["bets"],
    }

    selected = run_draw_advantage_research(
        fresh_db, filters, load_hand=loader, rule_profile_for_hand=lambda _hand: fixture_profile
    )
    assert selected.coverage["selected_hands"] == 1
    assert selected.coverage["selected_action_ids"] == 1
    assert {row["action_type"] for row in selected.decision_ledger} == {"bets"}
    assert {row["player_id"] for row in selected.decision_ledger} == {"Player1"}
    assert next(row for row in selected.rates if row.metric == "bet_draw_advantage").denominator == 1

    empty = run_draw_advantage_research(
        fresh_db,
        {**filters, "player": ["no such player"]},
        load_hand=loader,
        rule_profile_for_hand=lambda _hand: fixture_profile,
    )
    assert empty.coverage["selected_action_ids"] == 0
    assert empty.coverage["selected_hands"] == 0
    assert empty.rates == empty.decision_ledger == empty.draw_matrix == ()


def test_triple_draw_population_keeps_multiple_rounds_and_positions(
    importer, fresh_db, legacy_config, tmp_path
) -> None:
    _import_fixture(importer, TRIPLE_DRAW, tmp_path)
    assert importer.runImport()[0] > 1
    report = run_draw_advantage_research(
        fresh_db,
        {"site": ["PokerStars.COM"], "game": ["27_3draw"]},
        load_hand=lambda hand_id: _load(fresh_db, legacy_config, hand_id),
    )

    assert {row.draw_number for row in report.rates} == {1, 2, 3}
    assert len({row["position"] for row in report.draw_matrix}) > 1
    for row in report.draw_matrix:
        assert sum(row["multiway_counts"].values()) == row["decision_count"]
        assert row["pairwise_cell_count"] == sum(row["pairwise_cell_counts"].values())


def test_decision_id_query_uses_same_parameterized_filters() -> None:
    compiled = compile_decision_ids(
        Query(
            metric="opportunities",
            filters={"player": ["Player1"], "site": ["PokerStars.COM"], "position": [-1]},
        ),
        placeholder="?",
        backend="sqlite",
    )

    assert "A.handId AS handId" in compiled.sql
    assert "P.name AS playerName" in compiled.sql
    assert "A.actionNo AS actionNo" in compiled.sql
    assert "P.name = ?" in compiled.sql
    assert "A.position = ?" in compiled.sql
    assert "S.name = ?" in compiled.sql
    assert compiled.params == ("Player1", "PokerStars.COM", -1)


def test_scalar_draw_distribution_query_is_unchanged_by_research_selection(
    importer, fresh_db, legacy_config, tmp_path
) -> None:
    _import_fixture(importer, FIVEDRAW, tmp_path)
    assert importer.runImport()[0] == 1
    query = Query(
        metric="opportunities",
        filters={"game_base": ["draw"], "action_taken": ["discards", "stands pat"]},
        group_by=("draw_number", "cards_drawn"),
    )
    before = run_query(fresh_db, query).as_dicts()
    run_draw_advantage_research(
        fresh_db,
        {"player": ["Player1"], "position": [-1]},
        load_hand=lambda hand_id: _load(fresh_db, legacy_config, hand_id),
    )
    after = run_query(fresh_db, query).as_dicts()
    assert after == before
