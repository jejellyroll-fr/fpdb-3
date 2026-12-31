"""Research draw projection from native and persisted hand action rows."""

from __future__ import annotations

import logging
import shutil
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

import fpdb_3_legacy.research_draw_advantage as research_draw_module
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.player_situations import DrawObservation
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.research_draw_advantage import (
    DRAW_METRICS,
    DrawRuleProfile,
    _context_with_source_draw_evidence,
    _decision_ledger_rows,
    _hand_decisions,
    _matrix_generation_row,
    _opponent_evidence,
    _variant_validated_context,
    analyze_draw_advantage_hands,
    run_draw_advantage_research,
)
from tests.helpers.declared_history import add_declared_fixture

FIXTURE = Path(__file__).parent / "fixtures/hands/pokerstars/draw/5card_draw.txt"
STARS_TRIPLE_DRAW = FIXTURE.parent / "triple_draw.txt"


def _profile(_hand):
    # Explicit test evidence only; production callers must supply a versioned
    # rule source before betting rights can enter a denominator.
    return DrawRuleProfile("native-fixture-cap-v1", {0: Decimal("1"), 1: Decimal("1")}, 4)


def _rate(report, metric):
    return next(rate for rate in report.rates if rate.metric == metric and rate.variant == "fivedraw")


def test_native_fixture_without_cap_profile_keeps_unknown_not_zero(legacy_config) -> None:
    hand = PokerStars(config=legacy_config, in_path=str(FIXTURE), autostart=True).getProcessedHands()[0]

    report = analyze_draw_advantage_hands({1: hand})

    advantage = _rate(report, "bet_draw_advantage")
    disadvantage = _rate(report, "bet_draw_disadvantage")
    assert advantage.state == disadvantage.state == "unknown"
    assert advantage.rate is disadvantage.rate is None
    assert advantage.denominator == disadvantage.denominator == 0
    assert advantage.unknown == disadvantage.unknown == 2
    assert report.coverage["hands_without_rule_profile"] == 1


def test_native_fixture_uses_explicit_profile_and_keeps_conditional_ledger(legacy_config) -> None:
    hand = PokerStars(config=legacy_config, in_path=str(FIXTURE), autostart=True).getProcessedHands()[0]

    report = analyze_draw_advantage_hands({1: hand}, rule_profile_for_hand=_profile)

    assert _rate(report, "bet_draw_advantage").as_dict() == {
        "variant": "fivedraw",
        "rule_version": "native-fixture-cap-v1",
        "draw_number": 1,
        "metric": "bet_draw_advantage",
        "state": "ok",
        "rate": 1.0,
        "numerator": 1,
        "denominator": 1,
        "unknown": 0,
        # A pre-draw betting decision in the same hand has no draw-comparison
        # scope and remains unsupported; the post-draw PAT decision is 1/1.
        "unsupported": 1,
    }
    assert (_rate(report, "bet_draw_disadvantage").numerator, _rate(report, "bet_draw_disadvantage").denominator) == (0, 1)
    assert report.coverage["rule_versions"] == ["native-fixture-cap-v1"]
    native_decisions, _had_rows, _invalid = _hand_decisions(hand, _profile(hand))
    assert any(
        action.player_id == context.player_id
        for context, _action_type in native_decisions
        for action in context.prior_actions
    )
    by_position = {row["position"]: row for row in report.draw_matrix}
    assert set(by_position) == {-2, -1}
    assert by_position[-1]["decision_count"] == 1
    assert by_position[-1]["multiway_counts"] == {"strictly_fewer_than_all": 1}
    assert by_position[-2]["decision_count"] == 2
    assert by_position[-2]["multiway_counts"] == {"strictly_more_than_all": 2}
    cells = [cell for row in report.draw_matrix for cell in row["pairwise_cells"]]
    assert sorted(cell["outcome"] for cell in cells) == ["hero_fewer", "hero_more", "hero_more"]
    assert len({tuple(cell["decision_id"]) for cell in cells}) == 3
    assert {cell["position"] for cell in cells} == {-2, -1}
    assert len({cell["opponent_id"] for cell in cells}) == 2
    for rate in report.rates:
        ledger = [
            row for row in report.decision_ledger
            if (row["variant"], row["rule_version"], row["draw_number"], row["metric"])
            == (rate.variant, rate.rule_version, rate.draw_number, rate.metric)
        ]
        assert sum(row["state"] == "eligible" for row in ledger) == rate.denominator
        assert sum(row["state"] == "unknown" for row in ledger) == rate.unknown
        assert sum(row["state"] == "unsupported" for row in ledger) == rate.unsupported
        assert sum(row["numerator"] is True for row in ledger) == rate.numerator
        assert len({tuple(row["decision_id"]) for row in ledger}) <= len(ledger)

    opening = next(
        row for row in report.decision_ledger
        if row["player_id"] == "Player1" and row["action_type"] == "bets"
        and row["metric"] == "bet_draw_advantage"
    )
    assert opening["facing_player"] is None
    assert opening["opponent_id"] == "Player2"
    assert opening["opponent_count"] == 3
    assert opening["opponent_draw_number"] == 1
    assert opening["active_opponents"] == ["Player2"]


def test_catalog_exposes_all_seven_decision_metrics_and_partial_cap_profile() -> None:
    assert DRAW_METRICS == (
        "bet_draw_advantage",
        "bet_draw_disadvantage",
        "bet_equal_draw",
        "bet_pat_vs_draw",
        "fold_vs_pat",
        "raise_pat_vs_draw",
        "check_raise_draw_disadvantage",
    )
    profile = DrawRuleProfile("partial-cap-v1", {0: Decimal("1")}, None)
    assert profile.max_full_bets is None


def test_same_variant_is_partitioned_by_rule_generation(legacy_config) -> None:
    hand = PokerStars(config=legacy_config, in_path=str(FIXTURE), autostart=True).getProcessedHands()[0]
    second_hand = deepcopy(hand)

    def profile_for_hand(value):
        version = "fixture-cap-v1" if value is hand else "fixture-cap-v2"
        return DrawRuleProfile(version, {0: Decimal("1"), 1: Decimal("1")}, 4)

    report = analyze_draw_advantage_hands(
        {1: hand, 2: second_hand}, rule_profile_for_hand=profile_for_hand
    )

    versions = {
        rate.rule_version
        for rate in report.rates
        if rate.variant == "fivedraw" and rate.metric == "bet_draw_advantage"
    }
    assert versions == {"fixture-cap-v1", "fixture-cap-v2"}
    assert all(
        rate.denominator == 1
        for rate in report.rates
        if rate.variant == "fivedraw"
        and rate.metric == "bet_draw_advantage"
        and rate.rule_version in versions
    )


def test_variant_limit_marks_badugi_five_card_observation_unknown(legacy_config) -> None:
    hand = PokerStars(config=legacy_config, in_path=str(FIXTURE), autostart=True).getProcessedHands()[0]
    report = analyze_draw_advantage_hands({1: hand}, rule_profile_for_hand=_profile)
    source = next(row for row in report.decision_ledger if row["metric"] == "bet_draw_advantage")
    decisions, _had_rows, _invalid = _hand_decisions(hand, _profile(hand))
    context = decisions[0][0]

    badugi, invalid = _variant_validated_context(
        replace(context.context, variant="badugi", cards_drawn=5)
    )
    badacey, valid = _variant_validated_context(
        replace(context.context, variant="badacey", cards_drawn=5)
    )

    assert badugi.cards_drawn is None
    assert invalid == ("hero",)
    assert badacey.cards_drawn == 5
    assert not valid
    assert source["decision_id"][-1] == source["action_no"]


def test_opponent_evidence_keeps_multiway_and_duplicate_rows(legacy_config) -> None:
    hand = PokerStars(config=legacy_config, in_path=str(FIXTURE), autostart=True).getProcessedHands()[0]
    decisions, _had_rows, _invalid = _hand_decisions(hand, _profile(hand))
    context = decisions[0][0].context

    multiway = replace(
        context,
        active_opponents=("Player2", "Player3"),
        opponent_cards_drawn=(("Player2", 3), ("Player3", None)),
        opponent_draw_rounds=(("Player2", 1), ("Player3", None)),
    )
    multiway_evidence = _opponent_evidence(multiway)
    assert multiway_evidence["opponent_id"] is None
    assert multiway_evidence["opponent_count"] is None
    assert multiway_evidence["active_opponents"] == ["Player2", "Player3"]
    assert multiway_evidence["opponent_evidence"] == [
        {
            "opponent_id": "Player2", "active": True, "count": 3, "draw_number": 1,
            "count_evidence": [3], "round_evidence": [1], "ambiguous": False,
        },
        {
            "opponent_id": "Player3", "active": True, "count": None, "draw_number": None,
            "count_evidence": [None], "round_evidence": [None], "ambiguous": False,
        },
    ]

    duplicate = replace(
        context,
        active_opponents=("Player2",),
        opponent_cards_drawn=(("Player2", 3), ("Player2", 0)),
        opponent_draw_rounds=(("Player2", 1),),
    )
    duplicate_evidence = _opponent_evidence(duplicate)
    assert duplicate_evidence["opponent_id"] == "Player2"
    assert duplicate_evidence["opponent_count"] is None
    assert duplicate_evidence["opponent_evidence_ambiguous"] is True
    assert duplicate_evidence["opponent_evidence"][0]["count_evidence"] == [3, 0]


def test_source_draw_duplicates_remain_ambiguous_in_research_ledger(legacy_config) -> None:
    hand = PokerStars(config=legacy_config, in_path=str(FIXTURE), autostart=True).getProcessedHands()[0]
    decisions, _had_rows, _invalid = _hand_decisions(hand, _profile(hand))
    base = decisions[0][0].context
    duplicate = replace(
        base,
        player_id="Player1",
        active_opponents=("Player2",),
        opponents_able_to_respond=("Player2",),
        draw_number=1,
        cards_drawn=0,
        to_call=1,
        facing_action="bets",
        facing_player="Player2",
        can_fold=True,
        opponent_cards_drawn=(("Player2", None),),
        opponent_draw_rounds=(("Player2", 1),),
        draw_observations=(
            DrawObservation("Player2", 1, 3, False, 4, 3),
            DrawObservation("Player2", 1, 2, False, 5, 2),
        ),
    )

    prepared = _context_with_source_draw_evidence(duplicate)
    assert prepared.opponent_cards_drawn == (("Player2", 3), ("Player2", 2))
    rows = _decision_ledger_rows([(prepared, "folds")], "fivedraw", "fixture-v1", 1)
    fold = next(row for row in rows if row["metric"] == "fold_vs_pat")
    assert fold["state"] == "unknown", (fold.get("reason"), fold)
    assert fold["reason"] == "bettor_draw_ambiguous", fold


def test_matrix_duplicate_opponent_counts_are_unknown_not_overwritten(legacy_config) -> None:
    hand = PokerStars(config=legacy_config, in_path=str(FIXTURE), autostart=True).getProcessedHands()[0]
    decisions, _had_rows, _invalid = _hand_decisions(hand, _profile(hand))
    versioned, _action_type = decisions[0]
    duplicated_context = replace(
        versioned.context,
        active_opponents=("Player2",),
        opponent_cards_drawn=(("Player2", 3), ("Player2", 0)),
        opponent_draw_rounds=(("Player2", 1),),
    )
    duplicate_decision = replace(versioned, context=duplicated_context)

    matrix = _matrix_generation_row(
        [(duplicate_decision, "bets")], "fivedraw", "native-fixture-cap-v1", 1, -1
    )

    assert matrix["pairwise_cell_count"] == 1
    assert matrix["pairwise_cells"][0]["opponent_id"] == "Player2"
    assert matrix["pairwise_cells"][0]["opponent_count"] is None
    assert matrix["pairwise_cells"][0]["outcome"] == "unknown"
    assert matrix["multiway_counts"] == {"unknown": 1}


def test_missing_native_draw_event_is_counted_unknown(tmp_path, legacy_config) -> None:
    incomplete = tmp_path / "missing_draw_event.txt"
    incomplete.write_text(FIXTURE.read_text().replace("Player2: discards 3 cards\n", ""))
    hand = PokerStars(config=legacy_config, in_path=str(incomplete), autostart=True).getProcessedHands()[0]

    report = analyze_draw_advantage_hands({1: hand}, rule_profile_for_hand=_profile)

    assert _rate(report, "bet_draw_advantage").denominator == 0
    assert _rate(report, "bet_draw_advantage").unknown == 2
    assert _rate(report, "bet_draw_advantage").rate is None


def test_database_research_adapter_reconstructs_imported_action_rows(
    importer, fresh_db, legacy_config, tmp_path
) -> None:
    copy = tmp_path / FIXTURE.name
    shutil.copy(FIXTURE, copy)
    add_declared_fixture(importer, copy, "PokerStars", "PokerStars.COM")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()

    report = run_draw_advantage_research(
        fresh_db,
        {},
        load_hand=lambda selected: hand_factory(selected, legacy_config, fresh_db),
        rule_profile_for_hand=_profile,
    )

    assert report.coverage["candidate_hands"] == report.coverage["loaded_hands"] == 1
    assert report.coverage["draw_hands"] == 1
    assert report.rates, report.as_dict()
    assert _rate(report, "bet_draw_advantage").denominator == 1, report.as_dict()
    assert _rate(report, "bet_draw_advantage").numerator == 1
    assert hand_id > 0

    repeated = run_draw_advantage_research(
        fresh_db,
        {},
        load_hand=lambda selected: hand_factory(selected, legacy_config, fresh_db),
        rule_profile_for_hand=_profile,
    )
    assert repeated.rates == report.rates
    assert repeated.decision_ledger == report.decision_ledger

    # Incrementally importing a second variant adds its rows. The new
    # PokerStars 2-7 triple draw hands use the exact production profile; the
    # original five-card draw history stays explicitly UNKNOWN without a
    # profile. These generations must never pool.
    triple_copy = tmp_path / "synthetic-triple-draw.txt"
    shutil.copy(STARS_TRIPLE_DRAW, triple_copy)
    add_declared_fixture(importer, triple_copy, "PokerStars", "PokerStars.COM")
    assert importer.runImport()[0] > 0
    incremental = run_draw_advantage_research(
        fresh_db,
        {},
        load_hand=lambda selected: hand_factory(selected, legacy_config, fresh_db),
    )
    assert incremental.coverage["candidate_hands"] > report.coverage["candidate_hands"]
    assert set(incremental.coverage["rule_versions"]) == {
        "pokerstars-com-27-3draw-fixed-limit-ring-v1"
    }
    assert {rate.rule_version for rate in incremental.rates} == {
        "UNKNOWN", "pokerstars-com-27-3draw-fixed-limit-ring-v1"
    }

    # The report is rebuilt from HandsActions on each request. Reimport and a
    # derived cache rebuild must not add decisions or change this raw-history
    # analysis.
    add_declared_fixture(importer, triple_copy, "PokerStars", "PokerStars.COM")
    importer.runImport()
    fresh_db.rebuild_cache(None, None, "HudCache")
    rebuilt = run_draw_advantage_research(
        fresh_db,
        {},
        load_hand=lambda selected: hand_factory(selected, legacy_config, fresh_db),
    )
    assert rebuilt.rates == incremental.rates
    assert rebuilt.decision_ledger == incremental.decision_ledger

    unprofiled = run_draw_advantage_research(
        fresh_db,
        {},
        load_hand=lambda selected: hand_factory(selected, legacy_config, fresh_db),
    )
    assert _rate(unprofiled, "bet_draw_advantage").state == "unknown"
    assert _rate(unprofiled, "bet_draw_advantage").rate is None
    assert _rate(unprofiled, "bet_draw_advantage").denominator == 0
    assert _rate(unprofiled, "bet_draw_advantage").unknown == 2


def test_database_adapter_resolves_production_partial_profile_by_default(
    importer, fresh_db, legacy_config, tmp_path
) -> None:
    copy = tmp_path / "synthetic-triple-draw.txt"
    shutil.copy(STARS_TRIPLE_DRAW, copy)
    add_declared_fixture(importer, copy, "PokerStars", "PokerStars.COM")
    assert importer.runImport()[0] >= 1

    report = run_draw_advantage_research(
        fresh_db,
        {},
        load_hand=lambda selected: hand_factory(selected, legacy_config, fresh_db),
    )

    assert report.coverage["hands_with_rule_profile"] == report.coverage["draw_hands"]
    assert report.coverage["rule_versions"] == ["pokerstars-com-27-3draw-fixed-limit-ring-v1"]
    assert all(rate.rule_version == report.coverage["rule_versions"][0] for rate in report.rates)
    assert report.decision_ledger, report.as_dict()
    assert any(row["can_bet"] is True for row in report.decision_ledger), report.decision_ledger
    assert all(
        isinstance(row["database_hand_id"], int)
        and row["site_hand_id"] == row["hand_id"]
        for row in report.decision_ledger
    )
    assert any(
        row["database_hand_id"] != row["site_hand_id"]
        for row in report.decision_ledger
    )
    assert all(
        cell["database_hand_id"] is not None
        for matrix_row in report.draw_matrix
        for cell in matrix_row["pairwise_cells"]
    )
    assert any(
        row["facing_action"] == "bets" and row["can_raise"] is None
        for row in report.decision_ledger
    )
    assert any(
        row["rule_provenance"]
        and "pokerstars-com-27-3draw-fixed-limit-ring-v1" in row["rule_provenance"]
        for row in report.decision_ledger
    )


@pytest.mark.parametrize("loader_mode", ["none", "raise"])
def test_unavailable_loader_candidate_is_counted_once_and_logged_safely(
    monkeypatch, caplog, loader_mode
) -> None:
    hand_id = 987654321
    monkeypatch.setattr(research_draw_module, "run_decision_ids", lambda *_args: [(hand_id, "PlayerSecret", 4)])

    def loader(_hand_id):
        if loader_mode == "raise":
            raise RuntimeError(f"private hand history for {hand_id} PlayerSecret")

    caplog.set_level(logging.WARNING, logger="research_draw_advantage")
    report = run_draw_advantage_research(object(), {}, load_hand=loader)
    assert report.coverage["exclusions"]["hand_unavailable"] == 1
    assert report.coverage["selected_hands"] == 1
    if loader_mode == "raise":
        assert "RuntimeError" in caplog.text
        assert "traceback=" in caplog.text
        assert "PlayerSecret" not in caplog.text
        assert str(hand_id) not in caplog.text
        assert "private hand history" not in caplog.text


def test_persisted_synthetic_raise_checkraise_and_fold_metrics_are_positive(
    importer, fresh_db, legacy_config, tmp_path
) -> None:
    scenarios = {
        "raise_pat": (
            "Player1: stands pat\n"
            "Player2: discards 3 cards\n"
            "Player2: bets $1.00\n"
            "Player1: raises $1.00 to $2.00\n"
            "Player2: calls $1.00"
        ),
        "check_raise_disadvantage": (
            "Player1: discards 3 cards\n"
            "Player2: stands pat\n"
            "Player1: checks\n"
            "Player2: bets $1.00\n"
            "Player1: raises $1.00 to $2.00\n"
            "Player2: calls $1.00"
        ),
        "fold_vs_pat": (
            "Player1: stands pat\n"
            "Player2: discards 3 cards\n"
            "Player2: checks\n"
            "Player1: bets $1.00\n"
            "Player2: folds"
        ),
    }
    source = FIXTURE.read_text()
    prefix, after_draw = source.split("*** DRAW ***\n", maxsplit=1)
    _old_draw, tail = after_draw.split("*** SHOW DOWN ***", maxsplit=1)
    profile = DrawRuleProfile(
        "wave6-synthetic-fivedraw-cap-v1", {0: Decimal("1"), 1: Decimal("1")}, 4
    )

    for index, actions in enumerate(scenarios.values(), start=1):
        content = prefix.replace("4234567890", str(4234567890 + index))
        content += "*** DRAW ***\n" + actions + "\n*** SHOW DOWN ***" + tail
        path = tmp_path / f"synthetic_{index}.txt"
        path.write_text(content)
        add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")
    assert importer.runImport()[0] == len(scenarios)

    report = run_draw_advantage_research(
        fresh_db,
        {},
        load_hand=lambda selected: hand_factory(selected, legacy_config, fresh_db),
        rule_profile_for_hand=lambda _hand: profile,
    )

    expected = {
        "raise_pat_vs_draw": (1, 1, "Player1", "Player2", 3),
        # The folds-vs-pat fixture also contains a legal check-raise
        # opportunity, so this is one raise in two eligible decisions.
        "check_raise_draw_disadvantage": (1, 2, "Player1", "Player2", 0),
        # The raise-pat fixture also contains a legal non-fold response to a
        # pat opening bettor, so the Fold-vs-Pat denominator is two.
        "fold_vs_pat": (1, 2, "Player2", "Player1", 0),
    }
    for metric, (numerator, denominator, hero, opponent, opponent_count) in expected.items():
        rate = _rate(report, metric)
        assert (rate.numerator, rate.denominator) == (numerator, denominator), (
            rate.as_dict(),
            [row for row in report.decision_ledger if row["metric"] == metric],
        )
        assert rate.rule_version == profile.version
        assert any(
            row["metric"] == metric
            and row["player_id"] == hero
            and row["numerator"] is True
            and row["state"] == "eligible"
            and row["opponent_id"] == opponent
            and row["opponent_count"] == opponent_count
            for row in report.decision_ledger
        )
