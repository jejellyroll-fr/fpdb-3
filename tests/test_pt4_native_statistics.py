"""Versioned PT4 statistical component resolution contracts."""

from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.pt4_adapter import live_extract
from fpdb_3_legacy.pt4_adapter.native_statistics import (
    PT4_4191_DEFINITION_SHA256,
    ResolutionStatus,
    _normalize_signature,
    _resolve_native_metric_definitions,
    resolve_native_metric,
)
from fpdb_3_legacy.pt4_import import DecodedStat


def _cash_definitions() -> list[DecodedStat]:
    return [
        DecodedStat(
            path=Path("StatDefinitions.pt4"),
            category="Cash Player",
            label="PFR",
            value_expr="(cnt_pfr / cnt_pfr_opp) * 100",
            columns={
                "cnt_pfr": "sum(if[cash_hand_player_statistics.cnt_p_raise > 0, 1, 0])",
                "cnt_pfr_opp": (
                    "sum(if[ lookup_actions_p.action LIKE '__%' OR (lookup_actions_p.action LIKE '_' AND "
                    "(cash_hand_player_statistics.amt_before > (cash_limit.amt_bb + "
                    "cash_hand_player_statistics.amt_ante)) AND "
                    "(cash_hand_player_statistics.amt_p_raise_facing < "
                    "(cash_hand_player_statistics.amt_before - (cash_hand_player_statistics.amt_blind + "
                    "cash_hand_player_statistics.amt_ante))) AND "
                    "(cash_hand_player_statistics.flg_p_open_opp OR "
                    "cash_hand_player_statistics.cnt_p_face_limpers > 0 OR "
                    "cash_hand_player_statistics.flg_p_3bet_opp OR "
                    "cash_hand_player_statistics.flg_p_4bet_opp) ), 1, 0])"
                ),
            },
        ),
        DecodedStat(
            path=Path("StatDefinitions.pt4"),
            category="Cash Player",
            label="VPIP",
            value_expr="(cnt_vpip / (cnt_hands - cnt_walks - cnt_p_no_action)) * 100",
            columns={
                "cnt_vpip": "sum(if[cash_hand_player_statistics.flg_vpip, 1, 0])",
                "cnt_hands": "sum(if[cash_hand_player_statistics.id_hand > 0, 1, 0])",
                "cnt_walks": ("sum(if[lookup_actions_p.action = '' AND cash_hand_summary.cnt_players_f < 2, 1, 0])"),
                "cnt_p_no_action": (
                    "sum(if[lookup_actions_p.action = '' AND cash_hand_summary.cnt_players_f >= 2, 1, 0])"
                ),
            },
        ),
    ]


def test_resolver_returns_derived_components_and_reviewed_leaf_columns() -> None:
    result = _resolve_native_metric_definitions(
        "pfr",
        definitions=_cash_definitions(),
        pt4_version="4.19.1",
        definition_sha256=PT4_4191_DEFINITION_SHA256,
        category="Cash Player",
    )

    assert result.status is ResolutionStatus.SUPPORTED
    assert result.metric is not None
    assert result.metric.formula == "(cnt_pfr / cnt_pfr_opp) * 100"
    assert result.metric.component_names == ("cnt_pfr", "cnt_pfr_opp")
    assert result.physical_inputs == (
        "cash_hand_player_statistics.amt_ante",
        "cash_hand_player_statistics.amt_before",
        "cash_hand_player_statistics.amt_blind",
        "cash_hand_player_statistics.amt_p_raise_facing",
        "cash_hand_player_statistics.cnt_p_face_limpers",
        "cash_hand_player_statistics.cnt_p_raise",
        "cash_hand_player_statistics.flg_p_3bet_opp",
        "cash_hand_player_statistics.flg_p_4bet_opp",
        "cash_hand_player_statistics.flg_p_open_opp",
        "cash_limit.amt_bb",
        "lookup_actions_p.action",
    )
    opportunity = next(component for component in result.components if component.name == "cnt_pfr_opp")
    assert opportunity.source_kind == "derived"
    assert opportunity.evaluator_key == "pfr_opportunity"


def test_resolver_exposes_vpip_walk_exclusion_dependencies() -> None:
    result = _resolve_native_metric_definitions(
        "vpip",
        definitions=_cash_definitions(),
        pt4_version="4.19.1",
        definition_sha256=PT4_4191_DEFINITION_SHA256,
        category="Cash Player",
    )

    assert result.status is ResolutionStatus.SUPPORTED
    assert result.metric is not None
    assert result.metric.component_names == ("cnt_vpip", "cnt_hands", "cnt_walks", "cnt_p_no_action")
    assert result.physical_inputs == (
        "cash_hand_player_statistics.flg_vpip",
        "cash_hand_player_statistics.id_hand",
        "cash_hand_summary.cnt_players_f",
        "lookup_actions_p.action",
    )


def test_cash_three_bet_requires_pinned_definition_and_both_boolean_components() -> None:
    definition = DecodedStat(
        path=Path("StatDefinitions.pt4"),
        category="Cash Player",
        label="3Bet Preflop",
        value_expr="(cnt_p_3bet / cnt_p_3bet_opp) * 100",
        columns={
            "cnt_p_3bet": "sum(if[cash_hand_player_statistics.flg_p_3bet, 1, 0])",
            "cnt_p_3bet_opp": "sum(if[cash_hand_player_statistics.flg_p_3bet_opp, 1, 0])",
        },
    )
    arguments = {"definitions": [definition], "pt4_version": "4.19.1", "category": "Cash Player"}
    resolved = _resolve_native_metric_definitions("3bet", definition_sha256=PT4_4191_DEFINITION_SHA256, **arguments)
    assert resolved.status is ResolutionStatus.SUPPORTED
    assert resolved.physical_inputs == (
        "cash_hand_player_statistics.flg_p_3bet",
        "cash_hand_player_statistics.flg_p_3bet_opp",
    )
    rejected = _resolve_native_metric_definitions("3bet", definition_sha256="0" * 64, **arguments)
    assert rejected.status is ResolutionStatus.UNSUPPORTED_DEFINITION_RESOURCE
    definition.columns["cnt_p_3bet_opp"] = "sum(if[true, 1, 0])"
    rejected = _resolve_native_metric_definitions("3bet", definition_sha256=PT4_4191_DEFINITION_SHA256, **arguments)
    assert rejected.status is ResolutionStatus.UNSUPPORTED_COMPONENT_EXPRESSION


def test_resolver_fails_closed_for_an_unregistered_definition_hash() -> None:
    result = _resolve_native_metric_definitions(
        "pfr",
        definitions=_cash_definitions(),
        pt4_version="4.19.1",
        definition_sha256="0" * 64,
        category="Cash Player",
    )

    assert result.status is ResolutionStatus.UNSUPPORTED_DEFINITION_RESOURCE
    assert result.metric is None


def test_resolver_fails_closed_for_an_unregistered_pt4_version() -> None:
    result = _resolve_native_metric_definitions(
        "pfr",
        definitions=_cash_definitions(),
        pt4_version="4.20.0",
        definition_sha256=PT4_4191_DEFINITION_SHA256,
        category="Cash Player",
    )

    assert result.status is ResolutionStatus.UNSUPPORTED_DEFINITION_RESOURCE


def test_resolver_rejects_metric_formula_or_component_drift() -> None:
    definitions = _cash_definitions()
    definitions[0].columns["cnt_pfr_opp"] = "sum(if[attacker_supplied_sql,1,0])"

    result = _resolve_native_metric_definitions(
        "pfr",
        definitions=definitions,
        pt4_version="4.19.1",
        definition_sha256=PT4_4191_DEFINITION_SHA256,
        category="Cash Player",
    )

    assert result.status is ResolutionStatus.UNSUPPORTED_COMPONENT_EXPRESSION
    assert result.metric is None


def test_signature_matching_ignores_only_case_and_whitespace() -> None:
    definitions = _cash_definitions()
    definitions[0].value_expr = "( CNT_PFR / CNT_PFR_OPP ) * 100"
    definitions[0].columns["cnt_pfr"] = "SUM( IF[ cash_hand_player_statistics.cnt_p_raise > 0, 1, 0 ] )"

    result = _resolve_native_metric_definitions(
        "pfr",
        definitions=definitions,
        pt4_version="4.19.1",
        definition_sha256=PT4_4191_DEFINITION_SHA256,
        category="Cash Player",
    )

    assert result.status is ResolutionStatus.SUPPORTED
    assert "cash_hand_player_statistics.cnt_p_raise" in result.physical_inputs


def test_resolver_distinguishes_missing_components_from_physical_schema() -> None:
    definitions = _cash_definitions()
    definitions[0].columns.pop("cnt_pfr_opp")

    result = _resolve_native_metric_definitions(
        "pfr",
        definitions=definitions,
        pt4_version="4.19.1",
        definition_sha256=PT4_4191_DEFINITION_SHA256,
        category="Cash Player",
    )

    assert result.status is ResolutionStatus.MISSING_DEFINITION_COMPONENT
    assert result.metric is None


def test_resolver_rejects_unsupported_metric_without_executing_expression() -> None:
    result = _resolve_native_metric_definitions(
        "attacker_supplied_sql",
        definitions=_cash_definitions(),
        pt4_version="4.19.1",
        definition_sha256=PT4_4191_DEFINITION_SHA256,
        category="Cash Player",
    )

    assert result.status is ResolutionStatus.UNSUPPORTED_METRIC


def test_signature_normalization_preserves_quoted_literal_whitespace() -> None:
    assert _normalize_signature("lookup_actions_p.action = ''") != _normalize_signature("lookup_actions_p.action = ' '")


def test_resolver_rejects_a_changed_quoted_literal() -> None:
    definitions = _cash_definitions()
    definitions[1].columns["cnt_walks"] = (
        "sum(if[lookup_actions_p.action = ' ' AND cash_hand_summary.cnt_players_f < 2, 1, 0])"
    )

    result = _resolve_native_metric_definitions(
        "vpip",
        definitions=definitions,
        pt4_version="4.19.1",
        definition_sha256=PT4_4191_DEFINITION_SHA256,
        category="Cash Player",
    )

    assert result.status is ResolutionStatus.UNSUPPORTED_COMPONENT_EXPRESSION
    assert result.metric is None


def test_resolved_metrics_feed_the_projection_plan_and_evaluators() -> None:
    resolved = tuple(
        _resolve_native_metric_definitions(
            metric,
            definitions=_cash_definitions(),
            pt4_version="4.19.1",
            definition_sha256=PT4_4191_DEFINITION_SHA256,
            category="Cash Player",
        )
        for metric in ("vpip", "pfr")
    )
    leaves = {
        "cash_hand_player_statistics.amt_ante": 0,
        "cash_hand_player_statistics.amt_before": 100,
        "cash_hand_player_statistics.amt_blind": 0,
        "cash_hand_player_statistics.amt_p_raise_facing": 0,
        "cash_hand_player_statistics.cnt_p_face_limpers": 0,
        "cash_hand_player_statistics.cnt_p_raise": 0,
        "cash_hand_player_statistics.flg_p_3bet_opp": False,
        "cash_hand_player_statistics.flg_p_4bet_opp": False,
        "cash_hand_player_statistics.flg_p_open_opp": True,
        "cash_hand_player_statistics.flg_vpip": True,
        "cash_hand_player_statistics.id_hand": 7,
        "cash_hand_summary.cnt_players_f": 3,
        "cash_limit.amt_bb": 2,
        "lookup_actions_p.action": "C",
    }

    plan = live_extract._native_projection_plan(resolved)

    assert set(plan.physical_inputs) == set(leaves)
    values = tuple(leaves[name] for name in plan.physical_inputs)
    assert live_extract.evaluate_native_projection_row(resolved, plan, values) == {
        "cnt_vpip": 1,
        "cnt_hands": 1,
        "cnt_walks": 0,
        "cnt_p_no_action": 0,
        "cnt_pfr": 0,
        "cnt_pfr_opp": 1,
    }
    with pytest.raises(RuntimeError, match="join bindings are reviewed"):
        live_extract.fetch_native_projection_rows(resolved, (7,))


@pytest.mark.parametrize(("stack", "expected"), [(0.9, 1), (0.8, 0)])
def test_pfr_opportunity_accepts_mixed_numeric_and_float_leaves(stack: float, expected: int) -> None:
    (resolved,) = [
        _resolve_native_metric_definitions(
            "pfr",
            definitions=_cash_definitions(),
            pt4_version="4.19.1",
            definition_sha256=PT4_4191_DEFINITION_SHA256,
            category="Cash Player",
        )
    ]
    opportunity = next(component for component in resolved.components if component.name == "cnt_pfr_opp")

    # In binary floats 0.7 + 0.1 is below 0.8, so a stack of exactly blind plus ante would look able to raise.
    leaves = {
        "cash_hand_player_statistics.amt_ante": 0.1,
        "cash_hand_player_statistics.amt_before": stack,
        "cash_hand_player_statistics.amt_blind": Decimal(0),
        "cash_hand_player_statistics.amt_p_raise_facing": 0,
        "cash_hand_player_statistics.cnt_p_face_limpers": 0,
        "cash_hand_player_statistics.flg_p_3bet_opp": False,
        "cash_hand_player_statistics.flg_p_4bet_opp": False,
        "cash_hand_player_statistics.flg_p_open_opp": True,
        "cash_limit.amt_bb": Decimal("0.7"),
        "lookup_actions_p.action": "C",
    }

    assert live_extract.evaluate_native_component(opportunity, leaves) == expected


def test_unsupported_resolution_never_reaches_a_projection_plan() -> None:
    rejected = _resolve_native_metric_definitions(
        "pfr",
        definitions=_cash_definitions(),
        pt4_version="4.20.0",
        definition_sha256=PT4_4191_DEFINITION_SHA256,
        category="Cash Player",
    )

    with pytest.raises(ValueError, match="requires supported resolved metrics"):
        live_extract._native_projection_plan((rejected,))


def test_public_resolver_hashes_the_same_resource_it_parses(tmp_path: Path) -> None:
    resource = tmp_path / "StatDefinitions.pt4"
    resource.write_bytes(b"not the reviewed PT4 resource")

    result = resolve_native_metric(
        "vpip",
        definition_path=resource,
        pt4_version="4.19.1",
        category="Cash Player",
    )

    assert result.status is ResolutionStatus.UNSUPPORTED_DEFINITION_RESOURCE
    assert result.metric is None
