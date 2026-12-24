"""Bounded, guarded PT4 source and reference extraction for audit runs.

Raw histories and PT4 identities are written only into the caller's private
run directory. The manifest contains counts, filters, schema/fingerprint data,
and read-only gate results, but never row identifiers or names.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import plistlib
import re
import stat
from contextlib import nullcontext, suppress
from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from .connection import Pt4Config, connect_pt4
from .native_statistics import ResolutionStatus, resolve_native_metric

_EXACT_JOIN_EVIDENCE_SEAL = object()
_NATIVE_PROJECTION_EVIDENCE_SEAL = object()

SCHEMA_VERSION = 1
SUPPORTED_METRICS = {
    "vpip": ("flg_vpip",),
    # PFR's exact native opportunity counter is a derived expression. Its
    # physical leaves are resolved separately and cannot be extracted until
    # the PT4 action/limit joins have reviewed bindings.
    "pfr": (),
    "3bet": ("flg_p_3bet", "flg_p_3bet_opp"),
    "4bet": ("flg_p_4bet", "flg_p_4bet_opp"),
    "c4bet": ("flg_p_4bet", "flg_p_4bet_opp", "flg_p_3bet_def_opp"),
    "4bet_plus": ("flg_p_4bet", "flg_p_4bet_opp"),
    "squeeze": ("enum_p_squeeze_action", "flg_p_squeeze_opp"),
    "steal": ("flg_steal_att", "flg_steal_opp"),
}
_BASE_REFERENCE_COLUMNS = ("id_hand", "id_player", "position")
_HAND_COLUMNS = ("id_hand", "hand_no", "date_played")


@dataclass(frozen=True)
class NativeProjectionPlan:
    """Validated native leaf inventory, independent of any database query."""

    physical_inputs: tuple[str, ...]
    output_names: tuple[str, ...]


@dataclass(frozen=True)
class NativeProjectionRow:
    """One private player-hand projection with its natural identity retained."""

    hand_id: int
    player_id: int
    values: tuple[Any, ...]


@dataclass(frozen=True)
class NativeVpipProjectionContext:
    """Fixed relation and evidence contract for one PT4 VPIP category."""

    source_table: str
    required_joins: frozenset[str]
    allowed_leaves: frozenset[str]
    summary_join: str


@dataclass(frozen=True)
class NativeVpipCounts:
    """Integer counters reconstructed from the reviewed per-player-hand leaves."""

    player_hand_rows: int
    vpip_events: int
    hand_participations: int
    walk_exclusions: int
    no_action_exclusions: int
    walk_no_action_overlap_rows: int
    opportunities: int


@dataclass(frozen=True)
class NativePfrProjectionContext:
    """Fixed relation and evidence contract for one PT4 PFR category."""

    source_table: str
    required_joins: frozenset[str]
    allowed_leaves: frozenset[str]
    limit_join: str


@dataclass(frozen=True)
class NativeDirectCashProjectionContext:
    """Reviewed cash source flags requiring no destination joins."""

    source_table: str
    required_joins: frozenset[str]
    allowed_leaves: frozenset[str]


NativeProjectionContext = NativeVpipProjectionContext | NativePfrProjectionContext | NativeDirectCashProjectionContext


@dataclass(frozen=True)
class NativePfrCounts:
    """Exact integer PFR event and opportunity counters at player-hand grain."""

    player_hand_rows: int
    pfr_events: int
    pfr_opportunities: int
    events_without_native_opportunity: int


@dataclass(frozen=True)
class ExactCohortJoinEvidence:  # pylint: disable=too-many-instance-attributes
    """One join result bound to the exact selected cohort and transaction."""

    contract_id: str
    status: str
    scope: str
    schema_fingerprint: str
    definition_fingerprint: str
    contract_fingerprint: str
    probe_plan_fingerprint: str
    cohort_fingerprint: str
    snapshot_fingerprint: str
    transaction_read_only: bool
    default_transaction_read_only: bool
    same_transaction: bool
    row_multiplication_count: int
    unmatched_nonnull_source_rows: int
    duplicate_destination_key_count: int
    missing_required_source_identities: int
    connection_ref: Any = field(repr=False, compare=False)
    _seal: object | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class NativeProjectionEvidence:  # pylint: disable=too-many-instance-attributes
    """Immutable provenance token for one exact-cohort native projection.

    Identity sets and the connection reference remain in memory only. Prefix
    ``JoinResult`` objects deliberately cannot be converted into this token.
    A future exact-cohort validator must construct it while the validated
    read-only transaction is still open.
    """

    schema_fingerprint: str
    definition_fingerprint: str
    contract_fingerprint: str
    probe_plan_fingerprint: str
    cohort_fingerprint: str
    snapshot_fingerprint: str
    hand_ids_fingerprint: str
    player_hand_fingerprint: str
    selected_hand_ids: tuple[int, ...] = field(repr=False)
    selected_player_hand_ids: tuple[tuple[int, int], ...] = field(repr=False)
    join_evidence: tuple[ExactCohortJoinEvidence, ...] = field(repr=False)
    transaction_read_only: bool
    default_transaction_read_only: bool
    same_transaction: bool
    exact_selected_cohort: bool
    connection_ref: Any = field(repr=False, compare=False)
    _seal: object | None = field(default=None, repr=False, compare=False)


def evaluate_native_component(component: Any, row: dict[str, Any]) -> int:
    """Evaluate one resolver-approved native counter from projected leaves.

    The native expression text is deliberately ignored. Only the resolver's
    finite evaluator-key enum selects code here.
    """
    key = getattr(component.evaluator_key, "value", component.evaluator_key)
    if key == "boolean_sum":
        value = int(_native_boolean(_native_leaf_value(row, component.physical_inputs[0])))
    elif key == "positive_hand_id_count":
        hand_id = _native_number(_native_leaf_value(row, component.physical_inputs[0]), component.physical_inputs[0])
        value = int(hand_id > 0)
    elif key == "cash_walk_count":
        action = _native_action(_native_leaf_value(row, "lookup_actions_p.action"))
        if action != "":
            return 0
        players_f = _native_number(
            _native_leaf_value(row, "cash_hand_summary.cnt_players_f"), "cash_hand_summary.cnt_players_f"
        )
        value = int(players_f < 2)
    elif key == "cash_no_action_count":
        action = _native_action(_native_leaf_value(row, "lookup_actions_p.action"))
        if action != "":
            return 0
        players_f = _native_number(
            _native_leaf_value(row, "cash_hand_summary.cnt_players_f"), "cash_hand_summary.cnt_players_f"
        )
        value = int(players_f >= 2)
    elif key == "tournament_walk_count":
        value = int(_native_action(_native_leaf_value(row, "lookup_actions_p.action")) == "")
    elif key == "positive_raise_count":
        amount = _native_number(_native_leaf_value(row, component.physical_inputs[0]), component.physical_inputs[0])
        value = int(amount > 0)
    elif key == "pfr_opportunity":
        value = _evaluate_pfr_opportunity(row, component)
    else:
        raise ValueError("unsupported native component evaluator")
    return value


def _native_leaf_value(row: dict[str, Any], name: str) -> Any:
    """Resolve only the exact reviewed name in a projected row.

    A missing key raises KeyError. A present key whose value is SQL NULL
    returns None, preserving the distinction for the evaluator.
    """
    if name in row:
        return row[name]
    raise KeyError(f"missing native leaf: {name}")


def _native_action(value: Any) -> str:
    if value is None:
        raise ValueError("native action is SQL NULL; opportunity is unavailable")
    if not isinstance(value, str):
        raise TypeError("native action must be text")
    return value


def _native_number(value: Any, name: str) -> Decimal:
    """One numeric type for every leaf: PostgreSQL may mix numeric and float8, which Python refuses to add."""
    if value is None:
        raise ValueError(f"native numeric leaf is SQL NULL: {name}")
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise TypeError(f"native numeric leaf has unsupported type: {name}")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"native numeric leaf is not finite: {name}")
    if isinstance(value, Decimal) and not value.is_finite():
        raise ValueError(f"native numeric leaf is not finite: {name}")
    return Decimal(str(value))


def _native_boolean(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("native boolean numeric value is not finite")
        if isinstance(value, Decimal) and not value.is_finite():
            raise ValueError("native boolean numeric value is not finite")
        if value == 0:
            return False
        if value == 1:
            return True
    raise TypeError("native boolean leaf must be a boolean or numeric 0/1")


def _evaluate_pfr_opportunity(row: dict[str, Any], component: Any) -> int:
    action = _native_action(_native_leaf_value(row, "lookup_actions_p.action"))
    if len(action) >= 2:
        return 1
    if len(action) != 1:
        return 0
    limit_inputs = [
        name for name in component.physical_inputs if name in {"cash_limit.amt_bb", "tourney_blinds.amt_bb"}
    ]
    if len(limit_inputs) != 1:
        raise ValueError("PFR opportunity requires exactly one reviewed limit leaf")
    limit_name = limit_inputs[0]
    limit_bb = _native_number(_native_leaf_value(row, limit_name), limit_name)
    prefix = limit_name.rsplit(".", 1)[0]
    stat_prefix = "cash_hand_player_statistics" if prefix == "cash_limit" else "tourney_hand_player_statistics"
    ante_name = f"{stat_prefix}.amt_ante"
    amount_name = f"{stat_prefix}.amt_before"
    blind_name = f"{stat_prefix}.amt_blind"
    facing_name = f"{stat_prefix}.amt_p_raise_facing"
    ante = _native_number(_native_leaf_value(row, ante_name), ante_name)
    amount_before = _native_number(_native_leaf_value(row, amount_name), amount_name)
    blind = _native_number(_native_leaf_value(row, blind_name), blind_name)
    raise_facing = _native_number(_native_leaf_value(row, facing_name), facing_name)
    open_name = f"{stat_prefix}.flg_p_open_opp"
    threebet_name = f"{stat_prefix}.flg_p_3bet_opp"
    fourbet_name = f"{stat_prefix}.flg_p_4bet_opp"
    limpers_name = f"{stat_prefix}.cnt_p_face_limpers"
    can_open = _native_boolean(_native_leaf_value(row, open_name))
    can_threebet = _native_boolean(_native_leaf_value(row, threebet_name))
    can_fourbet = _native_boolean(_native_leaf_value(row, fourbet_name))
    limpers = _native_number(_native_leaf_value(row, limpers_name), limpers_name)
    can_raise = (
        amount_before > limit_bb + ante
        and raise_facing < amount_before - (blind + ante)
        and (can_open or limpers > 0 or can_threebet or can_fourbet)
    )
    return int(can_raise)


def _native_projection_plan(
    resolved: tuple[Any, ...],
) -> NativeProjectionPlan:
    """Collect resolver-approved physical leaves without constructing SQL."""
    if not resolved or any(item.status.value != "supported" for item in resolved):
        raise ValueError("native projection requires supported resolved metrics")
    leaves = tuple(sorted({leaf for item in resolved for leaf in item.physical_inputs}))
    return NativeProjectionPlan(leaves, tuple(f"native_leaf_{index}" for index in range(len(leaves))))


def _native_vpip_context(resolved: tuple[Any, ...], plan: NativeProjectionPlan) -> NativeVpipProjectionContext:
    categories = {item.metric.category for item in resolved if item.metric is not None}
    metrics = {item.metric.name for item in resolved if item.metric is not None}
    if metrics != {"vpip"} or len(categories) != 1:
        raise ValueError("native VPIP projection requires one supported player category")
    category = next(iter(categories))
    if category == "Cash Player":
        context = NativeVpipProjectionContext(
            "cash_hand_player_statistics",
            frozenset({"cash_stats_to_action_p", "cash_stats_to_cash_summary"}),
            frozenset(
                {
                    "cash_hand_player_statistics.flg_vpip",
                    "cash_hand_player_statistics.id_hand",
                    "cash_hand_summary.cnt_players_f",
                    "lookup_actions_p.action",
                }
            ),
            "LEFT JOIN public.cash_hand_summary AS hand_summary "
            "ON stats.id_hand = hand_summary.id_hand AND stats.id_limit = hand_summary.id_limit",
        )
    elif category == "Tournament Player":
        context = NativeVpipProjectionContext(
            "tourney_hand_player_statistics",
            frozenset({"tourney_stats_to_action_p", "tourney_stats_to_hand_summary"}),
            frozenset(
                {
                    "tourney_hand_player_statistics.flg_vpip",
                    "tourney_hand_player_statistics.id_hand",
                    "lookup_actions_p.action",
                }
            ),
            "LEFT JOIN public.tourney_hand_summary AS hand_summary ON stats.id_hand = hand_summary.id_hand",
        )
    else:
        raise ValueError("native VPIP projection category is unsupported")
    if not set(plan.physical_inputs).issubset(context.allowed_leaves):
        raise ValueError("native VPIP projection contains a leaf outside the reviewed mapping")
    return context


def _native_vpip_sql(plan: NativeProjectionPlan, context: NativeVpipProjectionContext) -> str:
    # The caller binds the context to the reviewed table and leaf allowlists.
    aliases = {
        f"{context.source_table}.": "stats.",
        "cash_hand_summary.": "hand_summary.",
        "tourney_hand_summary.": "hand_summary.",
        "lookup_actions_p.": "action_p.",
    }
    expressions: list[str] = []
    for leaf in plan.physical_inputs:
        expression = next(
            (f"{alias}{leaf[len(prefix) :]}" for prefix, alias in aliases.items() if leaf.startswith(prefix)), None
        )
        if expression is None:
            raise ValueError("native VPIP projection contains a leaf outside the reviewed mapping")
        expressions.append(expression)
    selected_leaves = ", ".join(f"{expression} AS native_leaf_{index}" for index, expression in enumerate(expressions))
    if selected_leaves:
        selected_leaves = ", " + selected_leaves
    return f"""SELECT stats.id_hand, stats.id_player, hand_summary.id_hand AS __summary_match,
       stats.id_action_p IS NULL AS __action_key_null,
       action_p.id_action AS __action_match{selected_leaves}
FROM public.{context.source_table} AS stats
{context.summary_join}
LEFT JOIN public.lookup_actions AS action_p ON stats.id_action_p = action_p.id_action
WHERE stats.id_hand = ANY(%s)
ORDER BY stats.id_hand, stats.id_player"""  # nosec B608


def _native_vpip_rows(projected: list[tuple[Any, ...]], plan: NativeProjectionPlan) -> list[NativeProjectionRow]:
    if not projected:
        raise RuntimeError("native PT4 projection returned no source rows for selected hands")
    expected_width = 5 + len(plan.physical_inputs)
    if any(len(row) != expected_width for row in projected):
        raise RuntimeError("native PT4 projection returned an invalid row shape")
    identities: set[tuple[int, int]] = set()
    rows: list[NativeProjectionRow] = []
    for row in projected:
        hand_id, player_id, summary_match, action_key_null, action_match, *values = row
        if (
            not isinstance(hand_id, int)
            or isinstance(hand_id, bool)
            or not isinstance(player_id, int)
            or isinstance(player_id, bool)
        ):
            raise RuntimeError("native PT4 projection returned an invalid player-hand identity")
        identity = (hand_id, player_id)
        if identity in identities:
            raise RuntimeError("native PT4 projection join multiplied a player-hand identity")
        identities.add(identity)
        if summary_match is None:
            raise RuntimeError("native PT4 projection found an unmatched required hand-summary identity")
        if action_key_null or action_match is None:
            raise RuntimeError("native PT4 projection found a null or unmatched action key")
        rows.append(NativeProjectionRow(hand_id, player_id, tuple(values)))
    return rows


def _native_pfr_context(resolved: tuple[Any, ...], plan: NativeProjectionPlan) -> NativePfrProjectionContext:
    categories = {item.metric.category for item in resolved if item.metric is not None}
    metrics = {item.metric.name for item in resolved if item.metric is not None}
    if metrics != {"pfr"} or len(categories) != 1:
        raise ValueError("native PFR projection requires one supported player category")
    category = next(iter(categories))
    if category == "Cash Player":
        source = "cash_hand_player_statistics"
        required = frozenset({"cash_stats_to_action_p", "cash_stats_to_cash_limit"})
        limit_join = "LEFT JOIN public.cash_limit AS limit_row ON stats.id_limit = limit_row.id_limit"
        allowed = frozenset(
            {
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
            }
        )
    elif category == "Tournament Player":
        source = "tourney_hand_player_statistics"
        required = frozenset(
            {
                "tourney_stats_to_action_p",
                "tourney_stats_to_hand_summary",
                "tourney_hand_summary_to_blinds",
            }
        )
        limit_join = (
            "LEFT JOIN public.tourney_hand_summary AS hand_summary "
            "ON stats.id_hand = hand_summary.id_hand "
            "LEFT JOIN public.tourney_blinds AS blind_row "
            "ON hand_summary.id_blinds = blind_row.id_blinds"
        )
        allowed = frozenset(
            {
                "tourney_hand_player_statistics.amt_ante",
                "tourney_hand_player_statistics.amt_before",
                "tourney_hand_player_statistics.amt_blind",
                "tourney_hand_player_statistics.amt_p_raise_facing",
                "tourney_hand_player_statistics.cnt_p_face_limpers",
                "tourney_hand_player_statistics.cnt_p_raise",
                "tourney_hand_player_statistics.flg_p_3bet_opp",
                "tourney_hand_player_statistics.flg_p_4bet_opp",
                "tourney_hand_player_statistics.flg_p_open_opp",
                "tourney_blinds.amt_bb",
                "lookup_actions_p.action",
            }
        )
    else:
        raise ValueError("native PFR projection category is unsupported")
    if not set(plan.physical_inputs).issubset(allowed):
        raise ValueError("native PFR projection contains a leaf outside the reviewed mapping")
    return NativePfrProjectionContext(source, required, allowed, limit_join)


def _native_pfr_sql(plan: NativeProjectionPlan, context: NativePfrProjectionContext) -> str:
    # The caller binds the context to the reviewed table and leaf allowlists.
    aliases = {
        f"{context.source_table}.": "stats.",
        "cash_limit.": "limit_row.",
        "tourney_blinds.": "blind_row.",
        "lookup_actions_p.": "action_p.",
    }
    expressions: list[str] = []
    for leaf in plan.physical_inputs:
        expression = next(
            (f"{alias}{leaf[len(prefix) :]}" for prefix, alias in aliases.items() if leaf.startswith(prefix)), None
        )
        if expression is None:
            raise ValueError("native PFR projection contains a leaf outside the reviewed mapping")
        expressions.append(expression)
    selected = ", ".join(f"{expression} AS native_leaf_{index}" for index, expression in enumerate(expressions))
    selected = f", {selected}" if selected else ""
    if context.source_table == "cash_hand_player_statistics":
        markers = (
            "stats.id_action_p IS NULL AS __action_key_null, action_p.id_action AS __action_match, "
            "limit_row.id_limit AS __limit_match, stats.id_gametype AS __source_gametype, "
            "limit_row.id_gametype AS __target_gametype"
        )
    else:
        markers = (
            "stats.id_action_p IS NULL AS __action_key_null, action_p.id_action AS __action_match, "
            "hand_summary.id_hand AS __summary_match, blind_row.id_blinds AS __blind_match, "
            "stats.id_blinds AS __source_blinds, hand_summary.id_blinds AS __summary_blinds, "
            "stats.id_gametype AS __source_gametype, blind_row.id_gametype AS __target_gametype"
        )
    return f"""SELECT stats.id_hand, stats.id_player, {markers}{selected}
FROM public.{context.source_table} AS stats
LEFT JOIN public.lookup_actions AS action_p ON stats.id_action_p = action_p.id_action
{context.limit_join}
WHERE stats.id_hand = ANY(%s)
ORDER BY stats.id_hand, stats.id_player"""  # nosec B608


def _native_pfr_cash_values(rest: list[Any]) -> tuple[Any, ...]:
    limit_match, source_gametype, target_gametype, *values = rest
    if limit_match is None:
        raise RuntimeError("native PFR projection found an unmatched required cash limit")
    if source_gametype is None or target_gametype is None or source_gametype != target_gametype:
        raise RuntimeError("native PFR projection found inconsistent cash game type context")
    return tuple(values)


def _native_pfr_tournament_values(rest: list[Any]) -> tuple[Any, ...]:
    summary_match, blind_match, source_blinds, summary_blinds, source_gametype, target_gametype, *values = rest
    if summary_match is None or blind_match is None:
        raise RuntimeError("native PFR projection found an unmatched required tournament blind context")
    if source_blinds is None or summary_blinds is None or source_blinds != summary_blinds:
        raise RuntimeError("native PFR projection found inconsistent tournament hand blind identifiers")
    if source_gametype is None or target_gametype is None or source_gametype != target_gametype:
        raise RuntimeError("native PFR projection found inconsistent tournament game type context")
    return tuple(values)


def _native_pfr_row_values(
    record: tuple[Any, ...], plan: NativeProjectionPlan, context: NativePfrProjectionContext
) -> tuple[int, int, tuple[Any, ...]]:
    hand_id, player_id, action_key_null, action_match, *rest = record
    if (
        not isinstance(hand_id, int)
        or isinstance(hand_id, bool)
        or not isinstance(player_id, int)
        or isinstance(player_id, bool)
    ):
        raise RuntimeError("native PFR projection returned an invalid player-hand identity")
    if action_key_null or action_match is None:
        raise RuntimeError("native PFR projection found a null or unmatched action key")
    values = (
        _native_pfr_cash_values(rest)
        if context.source_table == "cash_hand_player_statistics"
        else _native_pfr_tournament_values(rest)
    )
    if len(values) != len(plan.physical_inputs):
        raise RuntimeError("native PFR projection returned an invalid native-leaf count")
    return hand_id, player_id, values


def _native_pfr_rows(
    projected: list[tuple[Any, ...]], plan: NativeProjectionPlan, context: NativePfrProjectionContext
) -> list[NativeProjectionRow]:
    if not projected:
        raise RuntimeError("native PFR projection returned no source rows for selected hands")
    marker_count = 5 if context.source_table == "cash_hand_player_statistics" else 8
    expected_width = 2 + marker_count + len(plan.physical_inputs)
    if any(len(row) != expected_width for row in projected):
        raise RuntimeError("native PFR projection returned an invalid row shape")
    seen: set[tuple[int, int]] = set()
    rows: list[NativeProjectionRow] = []
    for record in projected:
        hand_id, player_id, values = _native_pfr_row_values(record, plan, context)
        identity = (hand_id, player_id)
        if identity in seen:
            raise RuntimeError("native PFR projection join multiplied a player-hand identity")
        seen.add(identity)
        rows.append(NativeProjectionRow(hand_id, player_id, values))
    return rows


def aggregate_native_pfr_components(
    resolved: tuple[Any, ...], plan: NativeProjectionPlan, rows: list[NativeProjectionRow]
) -> NativePfrCounts:
    """Aggregate exact event/opportunity indicators without converting 0/0 to zero rate."""
    if not rows:
        raise ValueError("native PFR aggregation requires projected player-hand rows")
    if any(item.metric is None or item.metric.name != "pfr" for item in resolved):
        raise ValueError("native PFR aggregation requires a resolved PFR metric")
    seen: set[tuple[int, int]] = set()
    events = 0
    opportunities = 0
    events_without_opportunity = 0
    for row in rows:
        identity = (row.hand_id, row.player_id)
        if identity in seen:
            raise ValueError("native PFR aggregation received duplicate player-hand identities")
        seen.add(identity)
        components = evaluate_native_projection_row(resolved, plan, row)
        if set(components) != {"cnt_pfr", "cnt_pfr_opp"}:
            raise ValueError("native PFR projection returned an incomplete component set")
        event = components["cnt_pfr"]
        opportunity = components["cnt_pfr_opp"]
        if event not in (0, 1) or opportunity not in (0, 1):
            raise ValueError("native PFR component is not a player-hand indicator")
        events += event
        opportunities += opportunity
        events_without_opportunity += int(event == 1 and opportunity == 0)
    return NativePfrCounts(len(rows), events, opportunities, events_without_opportunity)


def _native_projection_metric_kind(resolved: tuple[Any, ...]) -> str:
    metric_names = {item.metric.name for item in resolved if item.metric is not None}
    if metric_names == {"vpip"}:
        return "vpip"
    if metric_names == {"pfr"}:
        return "pfr"
    if metric_names == {"3bet"}:
        return "3bet"
    if metric_names and metric_names.issubset({"vpip", "pfr", "3bet"}):
        raise RuntimeError("native PT4 projection unavailable until action and limit join bindings are reviewed")
    raise ValueError("native projection supports one resolved cash metric per request")


def _native_3bet_context(resolved: tuple[Any, ...], plan: NativeProjectionPlan) -> NativeDirectCashProjectionContext:
    """Cash 3bet is a pair of reviewed source flags; it requires no joins."""
    if len(resolved) != 1 or resolved[0].metric is None:
        raise ValueError("native 3bet projection requires one resolved cash metric")
    metric = resolved[0].metric
    leaves = frozenset({"cash_hand_player_statistics.flg_p_3bet", "cash_hand_player_statistics.flg_p_3bet_opp"})
    if metric.name != "3bet" or metric.category != "Cash Player" or set(plan.physical_inputs) != leaves:
        raise ValueError("native 3bet projection contains an unsupported category or leaf")
    return NativeDirectCashProjectionContext("cash_hand_player_statistics", frozenset(), leaves)


def _native_3bet_rows(cursor: Any, plan: NativeProjectionPlan, hand_ids: tuple[int, ...]) -> list[NativeProjectionRow]:
    cursor.execute(
        "SELECT stats.id_hand, stats.id_player, stats.flg_p_3bet, stats.flg_p_3bet_opp "
        "FROM public.cash_hand_player_statistics AS stats WHERE stats.id_hand = ANY(%s) "
        "ORDER BY stats.id_hand, stats.id_player",
        (list(hand_ids),),
    )
    records = cursor.fetchall()
    if not records or len(plan.physical_inputs) != 2 or any(len(record) != 4 for record in records):
        raise RuntimeError("native 3bet projection returned an invalid source shape")
    identities: set[tuple[int, int]] = set()
    rows = []
    for hand_id, player_id, event, opportunity in records:
        # Reject boolean and custom integer subclasses as invalid source keys.
        if type(hand_id) is not int or type(player_id) is not int or (hand_id, player_id) in identities:  # pylint: disable=unidiomatic-typecheck
            raise RuntimeError("native 3bet projection contains invalid or duplicate identities")
        identities.add((hand_id, player_id))
        rows.append(NativeProjectionRow(hand_id, player_id, (event, opportunity)))
    return rows


def _native_projection_context(
    kind: str,
    resolved: tuple[Any, ...],
    plan: NativeProjectionPlan,
) -> NativeProjectionContext:
    if kind == "vpip":
        return _native_vpip_context(resolved, plan)
    if kind == "3bet":
        return _native_3bet_context(resolved, plan)
    return _native_pfr_context(resolved, plan)


def _projection_fingerprint(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value)).hexdigest()


def _hand_ids_fingerprint(hand_ids: tuple[int, ...]) -> str:
    return _projection_fingerprint(sorted(hand_ids))


def _player_hand_fingerprint(player_hand_ids: tuple[tuple[int, int], ...]) -> str:
    return _projection_fingerprint(sorted(player_hand_ids))


def _cohort_fingerprint(hand_ids: tuple[int, ...], player_hand_ids: tuple[tuple[int, int], ...]) -> str:
    return _projection_fingerprint(
        {"hand_ids": sorted(hand_ids), "player_hand_ids": sorted(player_hand_ids), "scope": "exact_selected_cohort"}
    )


def _projection_context_fingerprint(context: NativeProjectionContext) -> str:
    if isinstance(context, NativeVpipProjectionContext):
        join_sql = context.summary_join
    elif isinstance(context, NativePfrProjectionContext):
        join_sql = context.limit_join
    else:
        join_sql = ""
    return _projection_fingerprint(
        {
            "source_table": context.source_table,
            "required_joins": sorted(context.required_joins),
            "allowed_leaves": sorted(context.allowed_leaves),
            "join_sql": join_sql,
        }
    )


def _projection_probe_plan_fingerprint(
    context: NativeProjectionContext,
    plan: NativeProjectionPlan,
    hand_ids_fingerprint: str,
    cohort_fingerprint: str,
) -> str:
    return _projection_fingerprint(
        {
            "context_fingerprint": _projection_context_fingerprint(context),
            "hand_ids_fingerprint": hand_ids_fingerprint,
            "cohort_fingerprint": cohort_fingerprint,
            "physical_inputs": plan.physical_inputs,
        }
    )


def _projection_schema_fingerprint(
    connection: Any, plan: NativeProjectionPlan, context: NativeProjectionContext
) -> str:
    relation_aliases = {"lookup_actions_p": "lookup_actions"}
    tables = {context.source_table}
    for leaf in plan.physical_inputs:
        relation = leaf.split(".", maxsplit=1)[0]
        tables.add(relation_aliases.get(relation, relation))
    summary_relations = {
        "cash_stats_to_cash_summary": "cash_hand_summary",
        "tourney_stats_to_hand_summary": "tourney_hand_summary",
    }
    tables.update(summary_relations[name] for name in context.required_joins if name in summary_relations)
    schema = {table: sorted(_columns(connection, table)) for table in sorted(tables)}
    return _projection_fingerprint(schema)


def _definition_resource_fingerprint() -> str:
    fingerprint, _ = _installed_pt4_definitions()
    if not fingerprint:
        raise RuntimeError("native projection evidence lacks installed PT4 definition provenance")
    return fingerprint


def _snapshot_fingerprint(connection: Any) -> str:
    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_read_only")
        transaction_read_only = cursor.fetchone()
        cursor.execute("SHOW default_transaction_read_only")
        default_transaction_read_only = cursor.fetchone()
        cursor.execute("SHOW transaction_isolation")
        isolation = cursor.fetchone()
        cursor.execute("SELECT pg_backend_pid(), txid_current_snapshot()::text")
        row = cursor.fetchone()
    info = getattr(connection, "info", None)
    transaction_status = getattr(info, "transaction_status", None)
    try:
        is_active = (
            transaction_status is not None and int(transaction_status) == 2
        )  # psycopg.pq.TransactionStatus.INTRANS
    except (TypeError, ValueError):
        is_active = False
    if not is_active:
        raise RuntimeError("native projection evidence requires an active PostgreSQL transaction")
    if not transaction_read_only or str(transaction_read_only[0]).lower() != "on":
        raise RuntimeError("native projection evidence requires transaction_read_only=on")
    if not default_transaction_read_only or str(default_transaction_read_only[0]).lower() != "on":
        raise RuntimeError("native projection evidence requires default_transaction_read_only=on")
    if not isolation or str(isolation[0]).lower() != "repeatable read":
        raise RuntimeError("native projection evidence requires REPEATABLE READ isolation")
    if not row or len(row) != 2 or row[0] is None or row[1] is None:
        raise RuntimeError("native projection evidence cannot verify the active PostgreSQL snapshot")
    return _projection_fingerprint({"backend_pid": int(row[0]), "snapshot": str(row[1])})


def _validate_native_projection_evidence(
    evidence: Any,
    *,
    connection: Any,
    hand_ids: tuple[int, ...],
    plan: NativeProjectionPlan,
    context: NativeProjectionContext,
) -> NativeProjectionEvidence:
    _validate_projection_evidence_header(evidence, connection)
    result_by_contract = _validated_exact_join_results(evidence, connection, context.required_joins)
    selected_ids, selected_pairs = _validated_evidence_cohort(evidence, hand_ids)
    _validate_projection_evidence_fingerprints(
        evidence, connection, plan, context, result_by_contract, selected_ids, selected_pairs
    )
    return evidence


def _validate_projection_evidence_header(evidence: Any, connection: Any) -> None:
    if not isinstance(evidence, NativeProjectionEvidence):
        raise RuntimeError("native projection requires typed exact-cohort evidence; prefix JoinResult is rejected")
    if evidence._seal is not _NATIVE_PROJECTION_EVIDENCE_SEAL:
        raise RuntimeError("native projection evidence was not issued by the exact-cohort gate")
    if evidence.connection_ref is not connection or not evidence.same_transaction:
        raise RuntimeError("native projection evidence does not belong to this active transaction")
    if not evidence.transaction_read_only or not evidence.default_transaction_read_only:
        raise RuntimeError("native projection evidence was not collected in a read-only transaction")
    if not evidence.exact_selected_cohort:
        raise RuntimeError("native projection evidence is not bound to an exact selected cohort")


def _validated_exact_join_results(
    evidence: NativeProjectionEvidence, connection: Any, required_contracts: frozenset[str]
) -> dict[str, ExactCohortJoinEvidence]:
    result_by_contract = {item.contract_id: item for item in evidence.join_evidence}
    if len(result_by_contract) != len(evidence.join_evidence):
        raise RuntimeError("native projection evidence contains duplicate join contracts")
    if not required_contracts.issubset(result_by_contract):
        raise RuntimeError("native projection evidence lacks a required verified join contract")
    for contract_id in required_contracts:
        result = result_by_contract[contract_id]
        if result._seal is not _EXACT_JOIN_EVIDENCE_SEAL:
            raise RuntimeError("native projection requires validator-issued exact-cohort join evidence")
        if result.status != "VERIFIED_EMPIRICAL" or result.scope != "EXACT_SELECTED_COHORT":
            raise RuntimeError("native projection requires exact-cohort empirical join evidence")
        if result.connection_ref is not connection or not result.same_transaction:
            raise RuntimeError("native projection join evidence came from a different transaction")
        if not result.transaction_read_only or not result.default_transaction_read_only:
            raise RuntimeError("native projection join evidence was not read-only")
        if (
            result.row_multiplication_count
            or result.unmatched_nonnull_source_rows
            or result.duplicate_destination_key_count
            or result.missing_required_source_identities
        ):
            raise RuntimeError("native projection evidence contains join cardinality findings")
    return result_by_contract


def _validated_evidence_cohort(
    evidence: NativeProjectionEvidence, hand_ids: tuple[int, ...]
) -> tuple[tuple[int, ...], tuple[tuple[int, int], ...]]:
    selected_ids = tuple(sorted(evidence.selected_hand_ids))
    selected_pairs = tuple(sorted(evidence.selected_player_hand_ids))
    selected_id_set = set(selected_ids)
    if not selected_ids or len(selected_ids) != len(set(selected_ids)) or selected_ids != tuple(sorted(hand_ids)):
        raise RuntimeError("native projection evidence is bound to a different hand selection")
    if not selected_pairs or len(selected_pairs) != len(set(selected_pairs)):
        raise RuntimeError("native projection evidence has an invalid player-hand identity set")
    if any(hand_id not in selected_id_set or player_id <= 0 for hand_id, player_id in selected_pairs):
        raise RuntimeError("native projection evidence contains an identity outside the selected cohort")

    expected_hand_fp = _hand_ids_fingerprint(selected_ids)
    expected_player_hand_fp = _player_hand_fingerprint(selected_pairs)
    expected_cohort_fp = _cohort_fingerprint(selected_ids, selected_pairs)
    if (
        evidence.hand_ids_fingerprint != expected_hand_fp
        or evidence.player_hand_fingerprint != expected_player_hand_fp
        or evidence.cohort_fingerprint != expected_cohort_fp
    ):
        raise RuntimeError("native projection evidence cohort fingerprint is inconsistent")
    return selected_ids, selected_pairs


def _validate_projection_evidence_fingerprints(
    evidence: NativeProjectionEvidence,
    connection: Any,
    plan: NativeProjectionPlan,
    context: NativeProjectionContext,
    result_by_contract: dict[str, ExactCohortJoinEvidence],
    selected_ids: tuple[int, ...],
    selected_pairs: tuple[tuple[int, int], ...],
) -> None:
    expected_hand_fp = _hand_ids_fingerprint(selected_ids)
    expected_cohort_fp = _cohort_fingerprint(selected_ids, selected_pairs)
    for contract_id in context.required_joins:
        result = result_by_contract[contract_id]
        if not all(
            (
                result.schema_fingerprint == evidence.schema_fingerprint,
                result.definition_fingerprint == evidence.definition_fingerprint,
                result.contract_fingerprint == evidence.contract_fingerprint,
                result.probe_plan_fingerprint == evidence.probe_plan_fingerprint,
                result.cohort_fingerprint == evidence.cohort_fingerprint,
                result.snapshot_fingerprint == evidence.snapshot_fingerprint,
            )
        ):
            raise RuntimeError("native projection join evidence provenance does not match the cohort token")
    if evidence.schema_fingerprint != _projection_schema_fingerprint(connection, plan, context):
        raise RuntimeError("native projection evidence schema fingerprint does not match the live schema")
    if evidence.definition_fingerprint != _definition_resource_fingerprint():
        raise RuntimeError("native projection evidence definition fingerprint does not match installed PT4")
    if evidence.contract_fingerprint != _projection_context_fingerprint(context):
        raise RuntimeError("native projection evidence contract fingerprint does not match the reviewed mapping")
    expected_plan_fp = _projection_probe_plan_fingerprint(context, plan, expected_hand_fp, expected_cohort_fp)
    if evidence.probe_plan_fingerprint != expected_plan_fp:
        raise RuntimeError("native projection evidence probe plan fingerprint does not match the request")
    if evidence.snapshot_fingerprint != _snapshot_fingerprint(connection):
        raise RuntimeError("native projection evidence snapshot does not match this transaction")


def fetch_native_projection_rows(
    resolved: tuple[Any, ...],
    hand_ids: tuple[int, ...],
    connection: Any | None = None,
    evidence: NativeProjectionEvidence | tuple[Any, ...] | None = None,
) -> tuple[NativeProjectionPlan, list[NativeProjectionRow]]:
    """Fetch reviewed native leaves after read-only and exact-cohort evidence gates.

    PT4 joins are fixed to reviewed cash/tournament mappings and require
    empirical evidence bound to this exact cohort and transaction snapshot.
    Identity is retained internally to detect row multiplication. SQL NULL
    action/numeric inputs remain unavailable and are never substituted with
    false or zero.
    """
    _validate_native_projection_selection(hand_ids)
    plan = _native_projection_plan(resolved)
    kind = _native_projection_metric_kind(resolved)
    context = _native_projection_context(kind, resolved, plan)
    if connection is None:
        raise RuntimeError("native projection requires an active evidence-bound connection")
    validated_evidence = _validate_native_projection_evidence(
        evidence, connection=connection, hand_ids=hand_ids, plan=plan, context=context
    )
    transaction_read_only, default_transaction_read_only = _gate(connection)
    if transaction_read_only.lower() != "on" or default_transaction_read_only.lower() != "on":
        raise RuntimeError("native PT4 projection rejected because a read-only gate is disabled")
    with connection.cursor() as cursor:
        if kind == "vpip":
            if not isinstance(context, NativeVpipProjectionContext):
                raise RuntimeError("native VPIP projection context is invalid")
            # The context and leaves were checked against the fixed reviewed mapping.
            cursor.execute(_native_vpip_sql(plan, context), (list(hand_ids),))  # nosec B608  # nosemgrep
            rows = _native_vpip_rows(cursor.fetchall(), plan)
        elif kind == "pfr":
            if not isinstance(context, NativePfrProjectionContext):
                raise RuntimeError("native PFR projection context is invalid")
            # Hand IDs are bound as values and never interpolated into SQL.
            cursor.execute(_native_pfr_sql(plan, context), (list(hand_ids),))  # nosec B608  # nosemgrep
            rows = _native_pfr_rows(cursor.fetchall(), plan, context)
        else:
            if not isinstance(context, NativeDirectCashProjectionContext):
                raise RuntimeError("native direct cash projection context is invalid")
            rows = _native_3bet_rows(cursor, plan, hand_ids)
    observed_player_hands = tuple(sorted((row.hand_id, row.player_id) for row in rows))
    if observed_player_hands != tuple(sorted(validated_evidence.selected_player_hand_ids)):
        raise RuntimeError("native projection rows do not match the evidence-bound player-hand cohort")
    return plan, rows


def _validate_native_projection_selection(hand_ids: tuple[int, ...]) -> None:
    if not hand_ids:
        raise ValueError("native projection requires selected hand ids")
    # Exact integers exclude booleans and custom integer subclasses.
    if len(hand_ids) > 100_000 or any(type(item) is not int or item <= 0 for item in hand_ids):  # pylint: disable=unidiomatic-typecheck
        raise ValueError("native projection hand selection is invalid or exceeds the supported bound")
    if len(hand_ids) != len(set(hand_ids)):
        raise ValueError("native projection hand selection contains duplicates")


def evaluate_native_projection_row(
    resolved: tuple[Any, ...], plan: NativeProjectionPlan, values: tuple[Any, ...] | NativeProjectionRow
) -> dict[str, int]:
    """Turn one projected leaf tuple into resolver-named native counters."""
    if isinstance(values, NativeProjectionRow):
        values = values.values
    if len(values) != len(plan.physical_inputs):
        raise ValueError("native projection row does not match its leaf plan")
    leaves = dict(zip(plan.physical_inputs, values, strict=True))
    components: dict[str, int] = {}
    for metric in resolved:
        for component in metric.components:
            components[component.name] = evaluate_native_component(component, leaves)
    return components


def aggregate_native_vpip_components(
    resolved: tuple[Any, ...], plan: NativeProjectionPlan, rows: list[NativeProjectionRow]
) -> NativeVpipCounts:
    """Sum versioned VPIP components at player-hand grain before rate calculation."""
    if not rows:
        raise ValueError("native VPIP aggregation requires projected player-hand rows")
    category, expected_names = _native_vpip_aggregation_contract(resolved)
    seen: set[tuple[int, int]] = set()
    totals = {name: 0 for name in expected_names}
    overlap_rows = 0
    for row in rows:
        identity = (row.hand_id, row.player_id)
        if identity in seen:
            raise ValueError("native VPIP aggregation received duplicate player-hand identities")
        seen.add(identity)
        contributions = evaluate_native_projection_row(resolved, plan, row)
        overlap_rows += _accumulate_vpip_contributions(category, expected_names, totals, contributions)

    opportunities = totals["cnt_hands"] - totals["cnt_walks"]
    if category == "Cash Player":
        opportunities -= totals["cnt_p_no_action"]
    if opportunities < 0 or totals["cnt_vpip"] > totals["cnt_hands"]:
        raise ValueError("native VPIP counters violate player-hand bounds")
    return NativeVpipCounts(
        player_hand_rows=len(rows),
        vpip_events=totals["cnt_vpip"],
        hand_participations=totals["cnt_hands"],
        walk_exclusions=totals["cnt_walks"],
        no_action_exclusions=totals.get("cnt_p_no_action", 0),
        walk_no_action_overlap_rows=overlap_rows,
        opportunities=opportunities,
    )


def _native_vpip_aggregation_contract(resolved: tuple[Any, ...]) -> tuple[str, set[str]]:
    categories = {item.metric.category for item in resolved if item.metric is not None}
    if len(categories) != 1 or any(item.metric is None or item.metric.name != "vpip" for item in resolved):
        raise ValueError("native VPIP aggregation requires one resolved player category")
    category = next(iter(categories))
    expected_names = {"cnt_vpip", "cnt_hands", "cnt_walks"}
    if category == "Cash Player":
        expected_names.add("cnt_p_no_action")
    elif category != "Tournament Player":
        raise ValueError("native VPIP aggregation category is unsupported")
    return category, expected_names


def _accumulate_vpip_contributions(
    category: str, expected_names: set[str], totals: dict[str, int], contributions: dict[str, int]
) -> int:
    if set(contributions) != expected_names:
        raise ValueError("native VPIP projection returned an incomplete component set")
    overlap = int(category == "Cash Player" and contributions["cnt_walks"] and contributions["cnt_p_no_action"])
    for name in expected_names:
        value = contributions[name]
        if value not in (0, 1):
            raise ValueError("native VPIP component is not a player-hand indicator")
        totals[name] += value
    return overlap


def _cash_player_hand_counters(
    metric: str, resolved: tuple[Any, ...], plan: NativeProjectionPlan, rows: list[NativeProjectionRow]
) -> dict[tuple[int, int], NativeCashPlayerHandCounters]:
    """Convert verified cash leaves to integer counters without losing identity."""
    if metric not in {"vpip", "pfr", "3bet"} or len(resolved) != 1:
        raise ValueError("unsupported native cash player projection")
    spec = resolved[0].metric
    if spec is None or spec.name != metric or spec.category != "Cash Player":
        raise ValueError("native player projection requires a resolved cash metric")
    if not rows:
        raise ValueError("native player projection requires player-hand rows")
    counters: dict[tuple[int, int], NativeCashPlayerHandCounters] = {}
    expected = {
        "vpip": {"cnt_vpip", "cnt_hands", "cnt_walks", "cnt_p_no_action"},
        "pfr": {"cnt_pfr", "cnt_pfr_opp"},
        "3bet": {"cnt_p_3bet", "cnt_p_3bet_opp"},
    }[metric]
    for row in rows:
        identity = (row.hand_id, row.player_id)
        if identity in counters:
            raise ValueError("native player projection contains duplicate player-hand identities")
        components = evaluate_native_projection_row(resolved, plan, row)
        if set(components) != expected or any(value not in (0, 1) for value in components.values()):
            raise ValueError("native player projection has invalid component indicators")
        if metric == "vpip":
            events = components["cnt_vpip"]
            opportunities = components["cnt_hands"] - components["cnt_walks"] - components["cnt_p_no_action"]
            if events > components["cnt_hands"] or opportunities not in (0, 1):
                raise ValueError("native VPIP player-hand counters violate bounds")
        elif metric == "pfr":
            events, opportunities = components["cnt_pfr"], components["cnt_pfr_opp"]
        else:
            events, opportunities = components["cnt_p_3bet"], components["cnt_p_3bet_opp"]
        counters[identity] = NativeCashPlayerHandCounters(events, opportunities, tuple(sorted(components.items())))
    return counters


@dataclass(frozen=True)
class LiveExtractRequest:  # pylint: disable=too-many-instance-attributes
    """Validated selection parameters for one bounded extraction."""

    limit: int
    sites: tuple[str, ...] = ("PokerStars", "Winamax", "iPoker")
    variant: str | None = None
    stakes: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    seed: int = 0
    metrics: tuple[str, ...] = ("vpip", "pfr", "3bet", "4bet_plus")
    kinds: tuple[str, ...] = ("cash",)
    manifest: str | None = None
    resume: bool = False

    def validate(self) -> None:
        if self.limit < 1 or self.limit > 100_000:
            raise ValueError("limit must be between 1 and 100000")
        if not self.sites or any(not site.strip() for site in self.sites):
            raise ValueError("at least one non-empty site is required")
        unknown = set(self.metrics) - set(SUPPORTED_METRICS)
        if unknown:
            raise ValueError("unsupported metrics: " + ", ".join(sorted(unknown)))
        if self.kinds != ("cash",):
            raise ValueError("live audit extraction currently supports cash histories only")
        if self.variant or self.stakes:
            raise ValueError("variant/stakes filters are not yet verified against the installed PT4 schema")
        _validate_dates(self.date_from, self.date_to)
        if self.resume:
            raise ValueError("resume is not supported until a signed, immutable manifest is supplied")


@dataclass(frozen=True)
class LiveExtractResult:  # pylint: disable=too-many-instance-attributes
    """Private file locations plus sanitized provenance returned to the CLI."""

    schema_version: int
    source_mode: str
    manifest_path: str
    histories_path: str
    reference_rows_path: str
    selected_hand_count: int
    pt4_player_row_count: int
    pt4_version: str | None
    schema_fingerprint: str
    source_fingerprint: str
    history_fingerprint: str
    reference_fingerprint: str
    definition_fingerprint: str | None
    request_fingerprint: str
    transaction_read_only: str
    default_transaction_read_only: str
    unsupported_rooms: tuple[str, ...] = ()
    missing_fields: tuple[str, ...] = ()
    unsupported_metrics: tuple[str, ...] = ()
    native_metric_status: dict[str, str] = field(default_factory=dict)
    native_projection_counts: dict[str, dict[str, int]] = field(default_factory=dict)
    native_player_projection: NativeCashPlayerProjectionResult | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class NativeCashAggregateResult:
    """Native cash counters without retaining history or identity-bearing rows."""

    selected_hand_count: int
    selected_player_hand_count: int
    transaction_read_only: str
    default_transaction_read_only: str
    native_metric_status: dict[str, str]
    native_projection_counts: dict[str, dict[str, int]]


@dataclass(frozen=True)
class NativeCashPlayerHandCounters:
    """Native integer event and opportunity counters for one player-hand."""

    events: int
    opportunities: int
    components: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class NativeCashPlayerProjectionResult:
    """Private in-memory projection. Identity keys must never be serialized or logged."""

    selected_hand_count: int
    selected_player_hand_count: int
    transaction_read_only: str
    default_transaction_read_only: str
    native_metric_status: dict[str, str]
    projection_complete: bool
    player_hand_counters: dict[str, dict[tuple[int, int], NativeCashPlayerHandCounters]] = field(repr=False)


@dataclass
class _NativeCashPlayerProjectionCapture:
    identities: tuple[tuple[int, int], ...] = field(default=(), repr=False)
    counters: dict[str, dict[tuple[int, int], NativeCashPlayerHandCounters]] = field(default_factory=dict, repr=False)


class NativeCashAggregateError(RuntimeError):
    """Safe stage-only failure for aggregate extraction callers."""

    ALLOWED_STAGES = frozenset({"CONNECT", "READ_ONLY_TRANSACTION", "SCHEMA_PREFLIGHT", "COHORT_AND_NATIVE_PROJECTION"})

    def __init__(self, stage: str, sqlstate: str | None = None):
        self.stage = stage if stage in self.ALLOWED_STAGES else "UNKNOWN"
        self.sqlstate = sqlstate if sqlstate and re.fullmatch(r"[0-9A-Z]{5}", sqlstate) else None
        super().__init__("native cash aggregate extraction failed")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _validate_dates(date_from: str | None, date_to: str | None) -> None:
    for value in (date_from, date_to):
        if value is not None:
            try:
                date.fromisoformat(value)
            except ValueError as exc:
                raise ValueError("date filters must use YYYY-MM-DD") from exc
    if date_from and date_to and date_from > date_to:
        raise ValueError("date_from must not be after date_to")


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _columns(conn: Any, table: str) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = %s ORDER BY ordinal_position",
            (table,),
        )
        return {str(row[0]) for row in cur.fetchall()}


def _quote_identifier(identifier: str) -> str:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", identifier):
        raise ValueError("unsupported SQL identifier")
    return f'"{identifier}"'


def _gate(conn: Any) -> tuple[str, str]:
    with conn.cursor() as cur:
        cur.execute("SHOW transaction_read_only;")
        tx = cur.fetchone()
        cur.execute("SHOW default_transaction_read_only;")
        default = cur.fetchone()
    tx_value = str(tx[0]).lower() if tx else "missing"
    default_value = str(default[0]).lower() if default else "missing"
    if tx_value != "on" or default_value != "on":
        raise RuntimeError("PT4 read-only gate failed; live extraction aborted")
    return tx_value, default_value


def _write_rows(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="raise")
        writer.writeheader()
        writer.writerows(rows)


def _history_text(value: Any) -> str:
    if isinstance(value, memoryview):
        value = value.tobytes()
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, str):
        return value
    return ""


def _installed_pt4_definitions() -> tuple[str | None, str | None]:
    """Fingerprint installed stock definitions without copying them into artifacts."""
    bundles = (
        Path("/Applications/PokerTracker 4.app"),
        Path.home() / "Applications" / "PokerTracker 4.app",
    )
    for bundle in bundles:
        definitions = bundle / "Contents/Resources/Data/Stats/StatDefinitions.pt4"
        if not definitions.is_file():
            continue
        definition_fp = _sha256(definitions.read_bytes())
        version: str | None = None
        plist = bundle / "Contents/Info.plist"
        try:
            with plist.open("rb") as handle:
                info = plistlib.load(handle)
            version = str(info.get("CFBundleVersion")) if info.get("CFBundleVersion") else None
        except (OSError, ValueError, plistlib.InvalidFileException):
            version = None
        return definition_fp, version
    return None, None


def _installed_definition_path() -> Path | None:
    for bundle in (Path("/Applications/PokerTracker 4.app"), Path.home() / "Applications" / "PokerTracker 4.app"):
        candidate = bundle / "Contents/Resources/Data/Stats/StatDefinitions.pt4"
        if candidate.is_file():
            return candidate
    return None


def _resolve_cash_projection_metrics(metrics: tuple[str, ...]) -> dict[str, Any]:
    """Resolve only the reviewed cash native registry entries."""
    path = _installed_definition_path()
    definition_fp, version = _installed_pt4_definitions()
    if path is None or not definition_fp or not version:
        return {}
    resolved: dict[str, Any] = {}
    for metric in ("vpip", "pfr", "3bet"):
        if metric in metrics:
            candidate = resolve_native_metric(metric, definition_path=path, pt4_version=version, category="Cash Player")
            if candidate.status is ResolutionStatus.SUPPORTED:
                resolved[metric] = candidate
    return resolved


_EXACT_CASH_JOIN_SQL = {
    "cash_stats_to_action_p": (
        "LEFT JOIN public.lookup_actions AS target ON source.id_action_p = target.id_action",
        "source.id_action_p",
        "target.id_action",
        "lookup_actions",
        "id_action",
        "id_action_p AS id_action",
    ),
    "cash_stats_to_cash_summary": (
        "LEFT JOIN public.cash_hand_summary AS target "
        "ON source.id_hand = target.id_hand AND source.id_limit = target.id_limit",
        "source.id_hand",
        "target.id_hand",
        "cash_hand_summary",
        "id_hand, id_limit",
        "id_hand, id_limit",
    ),
    "cash_stats_to_cash_limit": (
        "LEFT JOIN public.cash_limit AS target ON source.id_limit = target.id_limit",
        "source.id_limit",
        "target.id_limit",
        "cash_limit",
        "id_limit",
        "id_limit",
    ),
}


def _exact_cash_join_evidence(
    connection: Any,
    *,
    hand_ids: tuple[int, ...],
    player_hand_ids: tuple[tuple[int, int], ...],
    plan: NativeProjectionPlan,
    context: NativeProjectionContext,
    schema_fingerprint: str,
    definition_fingerprint: str,
    snapshot_fingerprint: str,
) -> NativeProjectionEvidence:
    """Measure every required cash edge over the complete selected hand set."""
    hand_fp = _hand_ids_fingerprint(hand_ids)
    pair_fp = _player_hand_fingerprint(player_hand_ids)
    cohort_fp = _cohort_fingerprint(hand_ids, player_hand_ids)
    contract_fp = _projection_context_fingerprint(context)
    probe_fp = _projection_probe_plan_fingerprint(context, plan, hand_fp, cohort_fp)
    joins: list[ExactCohortJoinEvidence] = []
    for contract_id in sorted(context.required_joins):
        try:
            join_sql, source_key, target_key, target_table, target_columns, source_columns = _EXACT_CASH_JOIN_SQL[
                contract_id
            ]
        except KeyError as exc:
            raise RuntimeError("native projection has an unreviewed exact join contract") from exc
        duplicate_join = " AND ".join(
            f"duplicate_target.{column.strip()} = source_keys.{column.strip()}" for column in target_columns.split(",")
        )
        duplicate_target_keys = ", ".join(f"duplicate_target.{column.strip()}" for column in target_columns.split(","))
        # All SQL identifiers come from the fixed _EXACT_CASH_JOIN_SQL registry.
        query = (
            f"SELECT count(*), count(DISTINCT (source.id_hand, source.id_player)), "
            f"count(*) FILTER (WHERE {source_key} IS NOT NULL AND {target_key} IS NULL), "
            f"count(*) FILTER (WHERE {source_key} IS NULL), "
            "count(*) - count(DISTINCT (source.id_hand, source.id_player)), "
            f"(SELECT count(*) FROM (SELECT {duplicate_target_keys} FROM public.{target_table} AS duplicate_target "
            "JOIN (SELECT DISTINCT "
            f"{source_columns} FROM public.cash_hand_player_statistics WHERE id_hand = ANY(%s)) AS source_keys ON "
            f"{duplicate_join} GROUP BY {duplicate_target_keys} HAVING count(*) > 1) AS duplicate_groups) "
            "FROM public.cash_hand_player_statistics AS source "
            f"{join_sql} WHERE source.id_hand = ANY(%s)"  # nosec B608
        )
        with connection.cursor() as cursor:
            cursor.execute(query, (list(hand_ids), list(hand_ids)))
            row = cursor.fetchone()
        if row is None or len(row) != 6:
            raise RuntimeError("exact-cohort join probe returned an invalid aggregate shape")
        source_rows, source_identities, unmatched, null_source, multiplication, duplicate_targets = (
            int(value) for value in row
        )
        if source_rows != len(player_hand_ids) or source_identities != len(player_hand_ids):
            raise RuntimeError("exact-cohort join source identities do not match selected player-hand rows")
        if (
            unmatched
            or multiplication
            or duplicate_targets
            or (null_source and contract_id != "cash_stats_to_action_p")
        ):
            raise RuntimeError("exact-cohort join probe found unmatched or multiplied rows")
        joins.append(
            ExactCohortJoinEvidence(
                contract_id=contract_id,
                status="VERIFIED_EMPIRICAL",
                scope="EXACT_SELECTED_COHORT",
                schema_fingerprint=schema_fingerprint,
                definition_fingerprint=definition_fingerprint,
                contract_fingerprint=contract_fp,
                probe_plan_fingerprint=probe_fp,
                cohort_fingerprint=cohort_fp,
                snapshot_fingerprint=snapshot_fingerprint,
                transaction_read_only=True,
                default_transaction_read_only=True,
                same_transaction=True,
                row_multiplication_count=multiplication,
                unmatched_nonnull_source_rows=unmatched,
                duplicate_destination_key_count=duplicate_targets,
                missing_required_source_identities=0,
                connection_ref=connection,
                _seal=_EXACT_JOIN_EVIDENCE_SEAL,
            )
        )
    return NativeProjectionEvidence(
        schema_fingerprint=schema_fingerprint,
        definition_fingerprint=definition_fingerprint,
        contract_fingerprint=contract_fp,
        probe_plan_fingerprint=probe_fp,
        cohort_fingerprint=cohort_fp,
        snapshot_fingerprint=snapshot_fingerprint,
        hand_ids_fingerprint=hand_fp,
        player_hand_fingerprint=pair_fp,
        selected_hand_ids=hand_ids,
        selected_player_hand_ids=player_hand_ids,
        join_evidence=tuple(joins),
        transaction_read_only=True,
        default_transaction_read_only=True,
        same_transaction=True,
        exact_selected_cohort=True,
        connection_ref=connection,
        _seal=_NATIVE_PROJECTION_EVIDENCE_SEAL,
    )


def _select_hand_ids(cur: Any, request: LiveExtractRequest, supported_sites: tuple[str, ...]) -> list[int]:
    """Select one reproducible, bounded cohort with a single ordered scan."""
    selection_sql = (
        "SELECT h.id_hand, md5(h.id_hand::text || %s) AS sample_key FROM cash_hand_summary h "
        "JOIN cash_hand_histories x ON x.id_hand = h.id_hand "
        "JOIN lookup_sites site ON site.id_site = h.id_site "
        "WHERE site.site_name = ANY(%s) "
        "AND (%s::date IS NULL OR h.date_played >= %s::date) "
        "AND (%s::date IS NULL OR h.date_played < (%s::date + INTERVAL '1 day')) "
        "ORDER BY sample_key, h.id_hand LIMIT %s"
    )
    seed = str(request.seed)
    cur.execute(
        selection_sql,
        (
            seed,
            list(supported_sites),
            request.date_from,
            request.date_from,
            request.date_to,
            request.date_to,
            request.limit,
        ),
    )
    return [int(row[0]) for row in cur.fetchall()]


def _fetch_population(  # noqa: C901, PLR0912, PLR0915
    conn: Any,
    request: LiveExtractRequest,
    reference_columns: tuple[str, ...],
    *,
    transaction_open: bool = False,
    include_raw_rows: bool = True,
    player_capture: _NativeCashPlayerProjectionCapture | None = None,
) -> tuple[list[int], list[tuple], list[tuple], tuple[str, ...], dict[str, str], dict[str, dict[str, int]]]:
    """Select one deterministic history cohort and its reference rows in one snapshot."""
    history_sql = (
        "SELECT h.id_hand, site.site_name, h.hand_no, x.history "
        "FROM cash_hand_summary h JOIN cash_hand_histories x ON x.id_hand = h.id_hand "
        "JOIN lookup_sites site ON site.id_site = h.id_site "
        "WHERE h.id_hand = ANY(%s) ORDER BY h.id_hand"
    )
    quoted_stats = ", ".join(
        ["s." + _quote_identifier(column) for column in reference_columns[: len(_BASE_REFERENCE_COLUMNS)]]
        + ["p." + _quote_identifier("player_name")]
        + ["s." + _quote_identifier(column) for column in reference_columns[len(_BASE_REFERENCE_COLUMNS) :]]
    )
    native_status: dict[str, str] = {}
    native_counts: dict[str, dict[str, int]] = {}
    # Metric names come only from SUPPORTED_METRICS and every identifier is strictly quoted above.
    stats_sql = (  # nosec B608  # nosemgrep
        "SELECT " + quoted_stats + " FROM cash_hand_player_statistics s JOIN player p ON p.id_player = s.id_player "  # nosec B608  # nosemgrep
        "WHERE s.id_hand = ANY(%s) ORDER BY s.id_hand, s.id_player"
    )
    with nullcontext() if transaction_open else conn.transaction():
        with conn.cursor() as cur:
            if not transaction_open:
                cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                cur.execute("SET LOCAL statement_timeout = '30s'")
            native_metrics = _resolve_cash_projection_metrics(tuple(request.metrics))
            # Missing optional 3-bet leaves must not abort other metrics or histories.
            if "3bet" in native_metrics and not {"flg_p_3bet", "flg_p_3bet_opp"}.issubset(
                _columns(conn, "cash_hand_player_statistics")
            ):
                native_metrics.pop("3bet")
            expected = {
                "cash_hand_summary": set(_HAND_COLUMNS) | {"id_site"},
                "lookup_sites": {"id_site", "site_name"},
                "cash_hand_player_statistics": set(reference_columns),
            }
            if include_raw_rows:
                expected["cash_hand_histories"] = {"id_hand", "history"}
                expected["player"] = {"id_player", "player_name"}
            if set(native_metrics) & {"vpip", "pfr"}:
                expected["cash_hand_summary"].update({"id_limit", "cnt_players_f"})
                expected["cash_hand_player_statistics"].update({"id_limit", "id_action_p"})
            if "3bet" in native_metrics:
                expected["cash_hand_player_statistics"].update({"flg_p_3bet", "flg_p_3bet_opp"})
            for table, columns in expected.items():
                if not columns.issubset(_columns(conn, table)):
                    raise RuntimeError("PT4 schema changed or lacks required fields inside the extraction snapshot")
            cur.execute("SELECT DISTINCT site_name FROM lookup_sites ORDER BY site_name")
            known_sites = {str(row[0]) for row in cur.fetchall()}
            unsupported_sites = tuple(sorted(set(request.sites) - known_sites))
            supported_sites = tuple(site for site in request.sites if site in known_sites)
            if not supported_sites:
                raise RuntimeError("no requested room names exist in the PT4 lookup table")
            selected = _select_hand_ids(cur, request, supported_sites)
            if len(selected) != len(set(selected)):
                raise RuntimeError("PT4 selection returned duplicate hand keys")
            if not selected:
                raise RuntimeError("PT4 selection returned no supported histories")
            if include_raw_rows:
                cur.execute(history_sql, (selected,))
                history_data = cur.fetchall()
                cur.execute(stats_sql, (selected,))  # nosec B608  # nosemgrep
                reference_data = cur.fetchall()
                exact_pairs = tuple(sorted((int(row[0]), int(row[1])) for row in reference_data))
            else:
                history_data = []
                reference_data = []
                cur.execute(
                    "SELECT id_hand, id_player FROM cash_hand_player_statistics "
                    "WHERE id_hand = ANY(%s) ORDER BY id_hand, id_player",
                    (selected,),
                )
                exact_pairs = tuple(sorted((int(row[0]), int(row[1])) for row in cur.fetchall()))
            if len(exact_pairs) != len(set(exact_pairs)) or not exact_pairs:
                raise RuntimeError("PT4 reference extraction has duplicate player-hand keys or invalid identities")
            if player_capture is not None:
                player_capture.identities = exact_pairs
            if include_raw_rows:
                cur.execute(
                    "SELECT id_hand, id_player FROM cash_hand_player_statistics "
                    "WHERE id_hand = ANY(%s) ORDER BY id_hand, id_player",
                    (selected,),
                )
                raw_pairs = tuple(sorted((int(row[0]), int(row[1])) for row in cur.fetchall()))
                if raw_pairs != exact_pairs:
                    raise RuntimeError(
                        "selected player-hand identities do not exactly match the source statistics cohort"
                    )
            for metric, resolved_metric in native_metrics.items():
                try:
                    with conn.transaction():
                        plan = _native_projection_plan((resolved_metric,))
                        context = _native_projection_context(metric, (resolved_metric,), plan)
                        schema_fp = _projection_schema_fingerprint(conn, plan, context)
                        definition_fp = _definition_resource_fingerprint()
                        snapshot_fp = _snapshot_fingerprint(conn)
                        evidence = _exact_cash_join_evidence(
                            conn,
                            hand_ids=tuple(sorted(selected)),
                            player_hand_ids=exact_pairs,
                            plan=plan,
                            context=context,
                            schema_fingerprint=schema_fp,
                            definition_fingerprint=definition_fp,
                            snapshot_fingerprint=snapshot_fp,
                        )
                        projection_plan, projected = fetch_native_projection_rows(
                            (resolved_metric,), tuple(sorted(selected)), conn, evidence
                        )
                        if metric == "vpip":
                            native_counts[metric] = asdict(
                                aggregate_native_vpip_components((resolved_metric,), projection_plan, projected)
                            )
                        elif metric == "pfr":
                            native_counts[metric] = asdict(
                                aggregate_native_pfr_components((resolved_metric,), projection_plan, projected)
                            )
                        elif metric == "3bet":
                            threebet_rows = _cash_player_hand_counters(
                                metric, (resolved_metric,), projection_plan, projected
                            )
                            native_counts[metric] = {
                                "player_hand_rows": len(threebet_rows),
                                "threebet_events": sum(row.events for row in threebet_rows.values()),
                                "threebet_opportunities": sum(row.opportunities for row in threebet_rows.values()),
                            }
                        if player_capture is not None:
                            metric_counters = _cash_player_hand_counters(
                                metric, (resolved_metric,), projection_plan, projected
                            )
                            if tuple(sorted(metric_counters)) != exact_pairs:
                                raise RuntimeError("native player counters do not match the selected cohort")
                    if player_capture is not None:
                        player_capture.counters[metric] = metric_counters
                    native_status[metric] = "EXACT_COHORT_PROJECTED_CASH_ONLY"
                except Exception:
                    native_counts.pop(metric, None)
                    if player_capture is not None:
                        player_capture.counters.pop(metric, None)
                    native_status[metric] = "UNAVAILABLE_EXACT_COHORT_PROJECTION_FAILED"
    return selected, history_data, reference_data, unsupported_sites, native_status, native_counts


def _write_bundle_files(
    root: Path, history_rows: list[dict[str, Any]], reference_rows: list[dict[str, Any]], ref_names: list[str]
) -> tuple[Path, Path, bytes, bytes]:
    history_path = root / "pt4-histories.csv"
    reference_path = root / "pt4-reference.csv"
    _write_rows(history_path, list(history_rows[0]), history_rows)
    _write_rows(reference_path, ref_names, reference_rows)
    return history_path, reference_path, history_path.read_bytes(), reference_path.read_bytes()


def extract_native_cash_aggregates(config: Pt4Config, request: LiveExtractRequest) -> NativeCashAggregateResult:
    """Project exact-cohort cash VPIP/PFR without reading or writing raw histories."""
    return _extract_native_cash_aggregates(config, request)


def extract_native_cash_player_projections(
    config: Pt4Config, request: LiveExtractRequest
) -> NativeCashPlayerProjectionResult:
    """Return verified cash counters keyed by (hand_id, player_id), in memory only.

    A partial metric projection exposes no identity-bearing counters. Callers must
    check ``projection_complete`` before using the private mapping.
    """
    capture = _NativeCashPlayerProjectionCapture()
    result = _extract_native_cash_aggregates(config, request, player_capture=capture)
    return _native_cash_player_projection_result(
        capture,
        metrics=request.metrics,
        selected_hand_count=result.selected_hand_count,
        transaction_read_only=result.transaction_read_only,
        default_transaction_read_only=result.default_transaction_read_only,
        native_metric_status=result.native_metric_status,
    )


def _native_cash_player_projection_result(
    capture: _NativeCashPlayerProjectionCapture,
    *,
    metrics: tuple[str, ...],
    selected_hand_count: int,
    transaction_read_only: str,
    default_transaction_read_only: str,
    native_metric_status: dict[str, str],
) -> NativeCashPlayerProjectionResult:
    expected_metrics = set(metrics)
    complete = (
        bool(capture.identities)
        and bool(expected_metrics)
        and set(capture.counters) == expected_metrics
        and all(tuple(sorted(counters)) == capture.identities for counters in capture.counters.values())
    )
    return NativeCashPlayerProjectionResult(
        selected_hand_count=selected_hand_count,
        selected_player_hand_count=len(capture.identities),
        transaction_read_only=transaction_read_only,
        default_transaction_read_only=default_transaction_read_only,
        native_metric_status={metric: native_metric_status[metric] for metric in expected_metrics},
        projection_complete=complete,
        player_hand_counters=capture.counters if complete else {},
    )


def _extract_native_cash_aggregates(
    config: Pt4Config,
    request: LiveExtractRequest,
    *,
    player_capture: _NativeCashPlayerProjectionCapture | None = None,
) -> NativeCashAggregateResult:
    request.validate()
    if not request.metrics or any(metric not in {"vpip", "pfr", "3bet"} for metric in request.metrics):
        raise ValueError("native cash aggregate extraction only supports VPIP, PFR and 3bet")
    conn = None
    stage = "CONNECT"
    try:
        conn = connect_pt4(config)
        stage = "READ_ONLY_TRANSACTION"
        with conn.transaction():
            with conn.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                cursor.execute("SET LOCAL statement_timeout = '30s'")
            tx_gate, default_gate = _gate(conn)
            if tx_gate.lower() != "on" or default_gate.lower() != "on":
                raise RuntimeError("native cash aggregate extraction requires read-only gates")
            stage = "SCHEMA_PREFLIGHT"
            _, unsupported_metrics, _, _, reference_columns = _preflight_live_schema(conn, request.metrics)
            stage = "COHORT_AND_NATIVE_PROJECTION"
            selected, _, _, _, native_status, native_counts = _fetch_population(
                conn,
                request,
                reference_columns,
                transaction_open=True,
                include_raw_rows=False,
                **({"player_capture": player_capture} if player_capture is not None else {}),
            )
        if unsupported_metrics:
            for metric in unsupported_metrics:
                native_status.setdefault(metric, "UNAVAILABLE_UNSUPPORTED_OR_AMBIGUOUS_INSTALLED_DEFINITION")
        player_hand_count = max((counts.get("player_hand_rows", 0) for counts in native_counts.values()), default=0)
        for metric in request.metrics:
            native_status.setdefault(metric, "UNAVAILABLE_UNSUPPORTED_OR_AMBIGUOUS_INSTALLED_DEFINITION")
        return NativeCashAggregateResult(
            selected_hand_count=len(selected),
            selected_player_hand_count=player_hand_count,
            transaction_read_only=tx_gate,
            default_transaction_read_only=default_gate,
            native_metric_status=native_status,
            native_projection_counts=native_counts,
        )
    except NativeCashAggregateError:
        raise
    except Exception as exc:
        sqlstate = getattr(exc, "sqlstate", None)
        raise NativeCashAggregateError(stage, sqlstate if isinstance(sqlstate, str) else None) from None
    finally:
        if conn is not None:
            # Closing a failed connection must preserve the sanitized failure.
            with suppress(Exception):
                conn.close()


def _metric_projection(
    metrics: tuple[str, ...], available_columns: set[str]
) -> tuple[list[str], list[str], list[str], dict[str, str]]:
    projection: list[str] = []
    unsupported: list[str] = []
    optional_missing: list[str] = []
    native_status: dict[str, str] = {}
    for metric in metrics:
        columns = SUPPORTED_METRICS[metric]
        if metric == "pfr":
            unsupported.append(metric)
            native_status[metric] = "unavailable_unverified_action_and_limit_joins"
            continue
        missing = [column for column in columns if column not in available_columns]
        if missing:
            unsupported.append(metric)
            optional_missing.extend(missing)
        else:
            projection.extend(columns)
            if metric == "vpip":
                native_status[metric] = "event_numerator_only_denominator_unavailable_unverified_action_join"
    return list(dict.fromkeys(projection)), unsupported, list(dict.fromkeys(optional_missing)), native_status


def _preflight_live_schema(
    conn: Any, metrics: tuple[str, ...]
) -> tuple[dict[str, set[str]], list[str], list[str], dict[str, str], tuple[str, ...]]:
    """Read and validate the extraction schema within the active snapshot."""
    observed = {
        "cash_hand_summary": _columns(conn, "cash_hand_summary"),
        "cash_hand_histories": _columns(conn, "cash_hand_histories"),
        "lookup_sites": _columns(conn, "lookup_sites"),
        "cash_hand_player_statistics": _columns(conn, "cash_hand_player_statistics"),
        "player": _columns(conn, "player"),
    }
    stat_columns, unsupported, optional_missing, native_status = _metric_projection(
        metrics, observed["cash_hand_player_statistics"]
    )
    reference_columns = (*_BASE_REFERENCE_COLUMNS, *stat_columns)
    required = {
        "cash_hand_summary": set(_HAND_COLUMNS) | {"id_site"},
        "cash_hand_histories": {"id_hand", "history"},
        "lookup_sites": {"id_site", "site_name"},
        "cash_hand_player_statistics": set(reference_columns),
        "player": {"id_player", "player_name"},
    }
    missing = tuple(
        f"{table}.{column}" for table, names in required.items() for column in sorted(names - observed[table])
    )
    if missing:
        raise RuntimeError("PT4 schema does not support requested fields: " + ", ".join(missing))
    return observed, unsupported, optional_missing, native_status, reference_columns


def extract_live_bundle(  # noqa: C901, PLR0915
    config: Pt4Config,
    request: LiveExtractRequest,
    output_dir: str | os.PathLike[str],
    *,
    include_native_player_projections: bool = False,
) -> LiveExtractResult:
    """Extract one bounded cash population and its PT4 rows under one read-only snapshot.

    `output_dir` is required to be a private run directory. The only history and
    identity-bearing outputs are `pt4-histories.csv` and `pt4-reference.csv`;
    callers must not publish these files. Opt-in native player counters remain
    in memory on the result and share the histories' and reference rows' snapshot.
    """
    request.validate()
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True, mode=stat.S_IRWXU)
    os.chmod(root, stat.S_IRWXU)
    if any(root.iterdir()):
        raise FileExistsError("live extraction output directory must be empty")

    metrics = tuple(dict.fromkeys(request.metrics))
    player_metrics = tuple(metric for metric in metrics if metric in {"vpip", "pfr", "3bet"})
    if include_native_player_projections and not player_metrics:
        raise ValueError("native player projections require requested VPIP, PFR or 3bet")
    player_capture = _NativeCashPlayerProjectionCapture() if include_native_player_projections else None
    conn = connect_pt4(config)
    try:
        request_payload = asdict(request)
        request_fp = _sha256(_canonical_json(request_payload))
        with conn.transaction():
            with conn.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                cursor.execute("SET LOCAL statement_timeout = '30s'")
            tx_gate, default_gate = _gate(conn)
            observed, unsupported_metrics, optional_missing_fields, native_metric_status, reference_columns = (
                _preflight_live_schema(conn, metrics)
            )
            stat_columns = [column for column in reference_columns[len(_BASE_REFERENCE_COLUMNS) :]]
            (
                selected,
                history_data,
                reference_data,
                unsupported_rooms,
                projected_native_status,
                native_projection_counts,
            ) = _fetch_population(
                conn,
                request,
                reference_columns,
                transaction_open=True,
                player_capture=player_capture,
            )
        for metric, status in projected_native_status.items():
            if status == "EXACT_COHORT_PROJECTED_CASH_ONLY" and metric in unsupported_metrics:
                unsupported_metrics.remove(metric)
        native_metric_status.update(projected_native_status)
        for metric in ("vpip", "pfr", "3bet"):
            if metric in metrics and metric not in native_metric_status:
                native_metric_status[metric] = "UNAVAILABLE_UNSUPPORTED_OR_AMBIGUOUS_INSTALLED_DEFINITION"
            elif (
                metric == "vpip"
                and metric in metrics
                and metric not in projected_native_status
                and native_metric_status.get(metric)
                != "event_numerator_only_denominator_unavailable_unverified_action_join"
            ):
                native_metric_status[metric] = "UNAVAILABLE_UNSUPPORTED_OR_AMBIGUOUS_INSTALLED_DEFINITION"
            elif metric in ("pfr", "3bet") and metric in metrics and metric not in projected_native_status:
                native_metric_status[metric] = "UNAVAILABLE_UNSUPPORTED_OR_AMBIGUOUS_INSTALLED_DEFINITION"
        player_projection = None
        if player_capture is not None:
            player_projection = _native_cash_player_projection_result(
                player_capture,
                metrics=player_metrics,
                selected_hand_count=len(selected),
                transaction_read_only=tx_gate,
                default_transaction_read_only=default_gate,
                native_metric_status={
                    metric: projected_native_status.get(
                        metric, "UNAVAILABLE_UNSUPPORTED_OR_AMBIGUOUS_INSTALLED_DEFINITION"
                    )
                    for metric in player_metrics
                },
            )
        history_ids = [int(row[0]) for row in history_data]
        if history_ids != sorted(selected) or len(history_ids) != len(set(history_ids)):
            raise RuntimeError("PT4 history extraction does not match the selected hand population")
        reference_ids = [int(row[0]) for row in reference_data]
        if set(reference_ids) != set(selected) or len(reference_ids) != len(
            set((row[0], row[1]) for row in reference_data)
        ):
            raise RuntimeError("PT4 reference extraction is incomplete or has duplicate player-hand keys")

        history_rows = [
            {"pt4_hand_id": row[0], "site": row[1], "hand_no": row[2], "history": _history_text(row[3])}
            for row in history_data
        ]
        ref_names = ["pt4_hand_id", "pt4_player_id", "position", "player_name", *stat_columns]
        reference_rows = [dict(zip(ref_names, row, strict=True)) for row in reference_data]
        history_path, reference_path, history_bytes, reference_bytes = _write_bundle_files(
            root, history_rows, reference_rows, ref_names
        )
        ids_fp = _sha256(_canonical_json(sorted(selected)))
        schema_doc = {table: sorted(cols) for table, cols in observed.items()}
        schema_fp = _sha256(_canonical_json(schema_doc))
        source_fp = _sha256(_canonical_json({"schema": schema_fp, "hand_ids": ids_fp, "request": request_fp}))
        history_fp = _sha256(history_bytes)
        reference_fp = _sha256(reference_bytes)
        definition_fp, pt4_version = _installed_pt4_definitions()
        metadata = {
            "schema_version": SCHEMA_VERSION,
            "source_mode": "live_pt4",
            "request": request_payload,
            "selected_hand_count": len(selected),
            "pt4_player_row_count": len(reference_rows),
            "pt4_version": pt4_version,
            "schema_fingerprint": schema_fp,
            "source_fingerprint": source_fp,
            "history_fingerprint": history_fp,
            "reference_fingerprint": reference_fp,
            "definition_fingerprint": definition_fp,
            "transaction_read_only": tx_gate,
            "default_transaction_read_only": default_gate,
            "unsupported_rooms": list(unsupported_rooms),
            "missing_fields": [],
            "optional_missing_fields": optional_missing_fields,
            "unsupported_metrics": unsupported_metrics,
            "native_metric_status": native_metric_status,
            "native_projection_counts": native_projection_counts,
            "top20_status": "NOT_RUN",
            "tournament_native_projection_status": "UNAVAILABLE",
            "history_file": history_path.name,
            "reference_file": reference_path.name,
        }
        manifest_path = root / "live-extraction-manifest.json"
        manifest_path.write_text(json.dumps(metadata, indent=2, sort_keys=True), encoding="utf-8")
        return LiveExtractResult(
            schema_version=SCHEMA_VERSION,
            source_mode="live_pt4",
            manifest_path=str(manifest_path),
            histories_path=str(history_path),
            reference_rows_path=str(reference_path),
            selected_hand_count=len(selected),
            pt4_player_row_count=len(reference_rows),
            pt4_version=pt4_version,
            schema_fingerprint=schema_fp,
            source_fingerprint=source_fp,
            history_fingerprint=history_fp,
            reference_fingerprint=reference_fp,
            definition_fingerprint=definition_fp,
            request_fingerprint=request_fp,
            transaction_read_only=tx_gate,
            default_transaction_read_only=default_gate,
            unsupported_rooms=unsupported_rooms,
            missing_fields=(),
            unsupported_metrics=tuple(unsupported_metrics),
            native_metric_status=native_metric_status,
            native_projection_counts=native_projection_counts,
            native_player_projection=player_projection,
        )
    finally:
        conn.close()
