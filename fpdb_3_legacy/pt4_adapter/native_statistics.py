"""Reviewed PT4 native statistical component registry.

This module describes a small, version-pinned subset of PT4 4.19.1. It
validates parsed stock definitions and returns explicit leaf-input/evaluator
plans. It never evaluates or turns a PT4 SQL expression into executable SQL.
Only evaluator keys declared by :class:`EvaluatorKey` are exposed to callers.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from pathlib import Path

from fpdb_3_legacy.pt4_import import DecodedStat, read_stat_definitions_from_bytes

PT4_4191_VERSION = "4.19.1"
PT4_4191_DEFINITION_SHA256 = "1964d62d2cae046afb6902fabdac1f920c2a13a6a06e3cee5dd8407f502843cf"


class ResolutionStatus(StrEnum):
    """Fail-closed result of comparing a request to the reviewed registry."""

    SUPPORTED = "supported"
    UNSUPPORTED_METRIC = "unsupported_metric"
    UNSUPPORTED_DEFINITION_RESOURCE = "unsupported_definition_resource"
    DEFINITION_NOT_FOUND = "definition_not_found"
    AMBIGUOUS_DEFINITION = "ambiguous_definition"
    UNSUPPORTED_COMPONENT_EXPRESSION = "unsupported_component_expression"
    MISSING_DEFINITION_COMPONENT = "missing_definition_component"


class EvaluatorKey(StrEnum):
    """Names of reviewed counter evaluators; these are not dynamic expressions."""

    BOOLEAN_SUM = "boolean_sum"
    POSITIVE_HAND_ID_COUNT = "positive_hand_id_count"
    CASH_WALK_COUNT = "cash_walk_count"
    CASH_NO_ACTION_COUNT = "cash_no_action_count"
    TOURNAMENT_WALK_COUNT = "tournament_walk_count"
    POSITIVE_RAISE_COUNT = "positive_raise_count"
    PFR_OPPORTUNITY = "pfr_opportunity"


@dataclass(frozen=True)
class NativeComponentSpec:
    """One named PT4 aggregate counter and its reviewed physical leaves."""

    name: str
    native_expression: str
    physical_inputs: tuple[str, ...]
    evaluator_key: EvaluatorKey
    source_kind: str = "derived"


@dataclass(frozen=True)
class NativeMetricSpec:
    """One installed PT4 player statistic and its ordered components."""

    name: str
    category: str
    label: str
    formula: str
    component_names: tuple[str, ...]


@dataclass(frozen=True)
class ResolvedNativeMetric:
    """Validated definition plus the explicit component dependency plan."""

    status: ResolutionStatus
    metric: NativeMetricSpec | None = None
    components: tuple[NativeComponentSpec, ...] = ()

    @property
    def physical_inputs(self) -> tuple[str, ...]:
        """Sorted physical leaf names needed by the reviewed derived counters."""
        return tuple(sorted({name for component in self.components for name in component.physical_inputs}))


def _component(
    name: str, expression: str, physical_inputs: Iterable[str], evaluator_key: EvaluatorKey
) -> NativeComponentSpec:
    return NativeComponentSpec(name, expression, tuple(physical_inputs), evaluator_key)


_CASH_VPIP_COMPONENTS = (
    _component(
        "cnt_vpip",
        "sum(if[cash_hand_player_statistics.flg_vpip, 1, 0])",
        ("cash_hand_player_statistics.flg_vpip",),
        EvaluatorKey.BOOLEAN_SUM,
    ),
    _component(
        "cnt_hands",
        "sum(if[cash_hand_player_statistics.id_hand > 0, 1, 0])",
        ("cash_hand_player_statistics.id_hand",),
        EvaluatorKey.POSITIVE_HAND_ID_COUNT,
    ),
    _component(
        "cnt_walks",
        "sum(if[lookup_actions_p.action = '' AND cash_hand_summary.cnt_players_f < 2, 1, 0])",
        ("cash_hand_summary.cnt_players_f", "lookup_actions_p.action"),
        EvaluatorKey.CASH_WALK_COUNT,
    ),
    _component(
        "cnt_p_no_action",
        "sum(if[lookup_actions_p.action = '' AND cash_hand_summary.cnt_players_f >= 2, 1, 0])",
        ("cash_hand_summary.cnt_players_f", "lookup_actions_p.action"),
        EvaluatorKey.CASH_NO_ACTION_COUNT,
    ),
)

_TOURNAMENT_VPIP_COMPONENTS = (
    _component(
        "cnt_vpip",
        "sum(if[tourney_hand_player_statistics.flg_vpip, 1, 0])",
        ("tourney_hand_player_statistics.flg_vpip",),
        EvaluatorKey.BOOLEAN_SUM,
    ),
    _component(
        "cnt_hands",
        "sum(if[tourney_hand_player_statistics.id_hand > 0, 1, 0])",
        ("tourney_hand_player_statistics.id_hand",),
        EvaluatorKey.POSITIVE_HAND_ID_COUNT,
    ),
    _component(
        "cnt_walks",
        "sum(if[lookup_actions_p.action = '', 1, 0])",
        ("lookup_actions_p.action",),
        EvaluatorKey.TOURNAMENT_WALK_COUNT,
    ),
)

_CASH_PFR_COMPONENTS = (
    _component(
        "cnt_pfr",
        "sum(if[cash_hand_player_statistics.cnt_p_raise > 0, 1, 0])",
        ("cash_hand_player_statistics.cnt_p_raise",),
        EvaluatorKey.POSITIVE_RAISE_COUNT,
    ),
    _component(
        "cnt_pfr_opp",
        "sum(if[ lookup_actions_p.action LIKE '__%' OR (lookup_actions_p.action LIKE '_' AND "
        "(cash_hand_player_statistics.amt_before > (cash_limit.amt_bb + cash_hand_player_statistics.amt_ante)) "
        "AND (cash_hand_player_statistics.amt_p_raise_facing < (cash_hand_player_statistics.amt_before - "
        "(cash_hand_player_statistics.amt_blind + cash_hand_player_statistics.amt_ante))) AND "
        "(cash_hand_player_statistics.flg_p_open_opp OR cash_hand_player_statistics.cnt_p_face_limpers > 0 OR "
        "cash_hand_player_statistics.flg_p_3bet_opp OR cash_hand_player_statistics.flg_p_4bet_opp) ), 1, 0])",
        (
            "cash_hand_player_statistics.amt_ante",
            "cash_hand_player_statistics.amt_before",
            "cash_hand_player_statistics.amt_blind",
            "cash_hand_player_statistics.amt_p_raise_facing",
            "cash_limit.amt_bb",
            "cash_hand_player_statistics.cnt_p_face_limpers",
            "cash_hand_player_statistics.flg_p_3bet_opp",
            "cash_hand_player_statistics.flg_p_4bet_opp",
            "cash_hand_player_statistics.flg_p_open_opp",
            "lookup_actions_p.action",
        ),
        EvaluatorKey.PFR_OPPORTUNITY,
    ),
)

_TOURNAMENT_PFR_COMPONENTS = (
    _component(
        "cnt_pfr",
        "sum(if[tourney_hand_player_statistics.cnt_p_raise > 0, 1, 0])",
        ("tourney_hand_player_statistics.cnt_p_raise",),
        EvaluatorKey.POSITIVE_RAISE_COUNT,
    ),
    _component(
        "cnt_pfr_opp",
        "sum(if[ lookup_actions_p.action LIKE '__%' OR (lookup_actions_p.action LIKE '_' AND "
        "(tourney_hand_player_statistics.amt_before > (tourney_blinds.amt_bb + tourney_hand_player_statistics.amt_ante)) "
        "AND (tourney_hand_player_statistics.amt_p_raise_facing < (tourney_hand_player_statistics.amt_before - "
        "(tourney_hand_player_statistics.amt_blind + tourney_hand_player_statistics.amt_ante))) AND "
        "(tourney_hand_player_statistics.flg_p_open_opp OR tourney_hand_player_statistics.cnt_p_face_limpers > 0 OR "
        "tourney_hand_player_statistics.flg_p_3bet_opp OR tourney_hand_player_statistics.flg_p_4bet_opp) ), 1, 0])",
        (
            "lookup_actions_p.action",
            "tourney_hand_player_statistics.amt_ante",
            "tourney_hand_player_statistics.amt_before",
            "tourney_hand_player_statistics.amt_blind",
            "tourney_hand_player_statistics.amt_p_raise_facing",
            "tourney_hand_player_statistics.cnt_p_face_limpers",
            "tourney_blinds.amt_bb",
            "tourney_hand_player_statistics.flg_p_3bet_opp",
            "tourney_hand_player_statistics.flg_p_4bet_opp",
            "tourney_hand_player_statistics.flg_p_open_opp",
        ),
        EvaluatorKey.PFR_OPPORTUNITY,
    ),
)

_CASH_3BET_COMPONENTS = (
    _component(
        "cnt_p_3bet",
        "sum(if[cash_hand_player_statistics.flg_p_3bet, 1, 0])",
        ("cash_hand_player_statistics.flg_p_3bet",),
        EvaluatorKey.BOOLEAN_SUM,
    ),
    _component(
        "cnt_p_3bet_opp",
        "sum(if[cash_hand_player_statistics.flg_p_3bet_opp, 1, 0])",
        ("cash_hand_player_statistics.flg_p_3bet_opp",),
        EvaluatorKey.BOOLEAN_SUM,
    ),
)

_METRICS = {
    ("Cash Player", "3bet"): NativeMetricSpec(
        "3bet",
        "Cash Player",
        "3Bet Preflop",
        "(cnt_p_3bet / cnt_p_3bet_opp) * 100",
        tuple(component.name for component in _CASH_3BET_COMPONENTS),
    ),
    ("Cash Player", "vpip"): NativeMetricSpec(
        "vpip",
        "Cash Player",
        "VPIP",
        "(cnt_vpip / (cnt_hands - cnt_walks - cnt_p_no_action)) * 100",
        tuple(component.name for component in _CASH_VPIP_COMPONENTS),
    ),
    ("Tournament Player", "vpip"): NativeMetricSpec(
        "vpip",
        "Tournament Player",
        "VPIP",
        "(cnt_vpip / (cnt_hands - cnt_walks)) * 100",
        tuple(component.name for component in _TOURNAMENT_VPIP_COMPONENTS),
    ),
    ("Cash Player", "pfr"): NativeMetricSpec(
        "pfr",
        "Cash Player",
        "PFR",
        "(cnt_pfr / cnt_pfr_opp) * 100",
        tuple(component.name for component in _CASH_PFR_COMPONENTS),
    ),
    ("Tournament Player", "pfr"): NativeMetricSpec(
        "pfr",
        "Tournament Player",
        "PFR",
        "(cnt_pfr / cnt_pfr_opp) * 100",
        tuple(component.name for component in _TOURNAMENT_PFR_COMPONENTS),
    ),
}
_COMPONENTS = {
    (category, metric): {component.name: component for component in components}
    for (category, metric), components in {
        ("Cash Player", "3bet"): _CASH_3BET_COMPONENTS,
        ("Cash Player", "vpip"): _CASH_VPIP_COMPONENTS,
        ("Tournament Player", "vpip"): _TOURNAMENT_VPIP_COMPONENTS,
        ("Cash Player", "pfr"): _CASH_PFR_COMPONENTS,
        ("Tournament Player", "pfr"): _TOURNAMENT_PFR_COMPONENTS,
    }.items()
}


def _normalize_signature(expression: str) -> str:
    """Ignore whitespace outside quoted text while preserving literal contents."""
    result: list[str] = []
    quote: str | None = None
    index = 0
    while index < len(expression):
        character = expression[index]
        if quote is not None:
            result.append(character)
            if character == quote:
                if index + 1 < len(expression) and expression[index + 1] == quote:
                    result.append(expression[index + 1])
                    index += 1
                else:
                    quote = None
        elif character in "'\"`":
            quote = character
            result.append(character)
        elif not character.isspace():
            result.append(character.casefold())
        index += 1
    return "".join(result)


def _resolve_native_metric_definitions(
    metric: str,
    *,
    definitions: Iterable[DecodedStat],
    pt4_version: str | None,
    definition_sha256: str | None,
    category: str,
) -> ResolvedNativeMetric:
    """Resolve one metric only for the exact reviewed PT4 4.19.1 resource.

    The PT4 parser's strings are treated strictly as signatures. They are never
    used to construct SQL or passed to an evaluator. Physical leaf columns and
    evaluator names come from this module's reviewed registry only.
    """
    status = ResolutionStatus.UNSUPPORTED_METRIC
    spec: NativeMetricSpec | None = None
    components: tuple[NativeComponentSpec, ...] = ()
    if metric in {candidate.name for candidate in _METRICS.values()}:
        status = ResolutionStatus.UNSUPPORTED_DEFINITION_RESOURCE
        if pt4_version == PT4_4191_VERSION and definition_sha256 == PT4_4191_DEFINITION_SHA256:
            spec = _METRICS.get((category, metric))
            status = ResolutionStatus.DEFINITION_NOT_FOUND
            if spec is not None:
                candidates = [
                    item for item in definitions if item.category == spec.category and item.label == spec.label
                ]
                status = _candidate_status(candidates)
                if len(candidates) == 1:
                    status, components = _validate_installed_components(spec, candidates[0], category, metric)
    resolved_spec = spec if status is ResolutionStatus.SUPPORTED else None
    return ResolvedNativeMetric(status, resolved_spec, components)


def _candidate_status(candidates: list[DecodedStat]) -> ResolutionStatus:
    if not candidates:
        return ResolutionStatus.DEFINITION_NOT_FOUND
    return ResolutionStatus.SUPPORTED if len(candidates) == 1 else ResolutionStatus.AMBIGUOUS_DEFINITION


def _validate_installed_components(
    spec: NativeMetricSpec, stat: DecodedStat, category: str, metric: str
) -> tuple[ResolutionStatus, tuple[NativeComponentSpec, ...]]:
    if _normalize_signature(stat.value_expr) != _normalize_signature(spec.formula):
        return ResolutionStatus.UNSUPPORTED_COMPONENT_EXPRESSION, ()
    expected_components = _COMPONENTS[(category, metric)]
    resolved: list[NativeComponentSpec] = []
    for name in spec.component_names:
        expected = expected_components[name]
        observed = stat.columns.get(name)
        if observed is None:
            return ResolutionStatus.MISSING_DEFINITION_COMPONENT, ()
        if _normalize_signature(observed) != _normalize_signature(expected.native_expression):
            return ResolutionStatus.UNSUPPORTED_COMPONENT_EXPRESSION, ()
        resolved.append(expected)
    return ResolutionStatus.SUPPORTED, tuple(resolved)


def resolve_native_metric(
    metric: str,
    *,
    definition_path: str | Path,
    pt4_version: str | None,
    category: str,
) -> ResolvedNativeMetric:
    """Resolve using definitions parsed from the exact resource whose hash is checked."""
    payload = Path(definition_path).read_bytes()
    definitions = read_stat_definitions_from_bytes(payload, definition_path)
    return _resolve_native_metric_definitions(
        metric,
        definitions=definitions,
        pt4_version=pt4_version,
        definition_sha256=sha256(payload).hexdigest(),
        category=category,
    )
