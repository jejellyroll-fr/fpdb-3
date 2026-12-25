"""Inspect the installed PT4 cash preflop fold-to-3bet definition.

The projection is deliberately a leaf evaluator, not a live extraction or a
claim that FPDB and PT4 use the same statistical opportunity definition.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from typing import Any

from fpdb_3_legacy.pt4_adapter.native_statistics import PT4_4191_DEFINITION_SHA256
from fpdb_3_legacy.pt4_import import read_stat_definitions_from_bytes

FORMULA = "(cnt_p_3bet_def_action_fold / cnt_p_3bet_def_opp) * 100"
COMPONENTS = {
    "cnt_p_3bet_def_action_fold": "sum(if[cash_hand_player_statistics.enum_p_3bet_action='F', 1, 0])",
    "cnt_p_3bet_def_opp": "sum(if[cash_hand_player_statistics.flg_p_3bet_def_opp, 1, 0])",
}


@dataclass(frozen=True)
class FoldProjection:
    """Native indicator values, retaining source nulls and inconsistencies."""

    events: int
    opportunities: int
    action_missing: bool
    opportunity_missing: bool
    event_without_opportunity: bool


def resolve_definition(payload: bytes) -> dict[str, Any]:
    """Accept only the reviewed stock resource and its exact preflop definition."""
    if sha256(payload).hexdigest() != PT4_4191_DEFINITION_SHA256:
        raise ValueError("unsupported PT4 definition resource")
    definitions = [
        stat
        for stat in read_stat_definitions_from_bytes(payload, "StatDefinitions.pt4")
        if stat.category == "Cash Player" and stat.label == "Fold to PF 3Bet"
    ]
    if len(definitions) != 1:
        raise ValueError("missing or ambiguous PT4 preflop definition")
    stat = definitions[0]
    if stat.value_expr != FORMULA or stat.columns != COMPONENTS:
        raise ValueError("unsupported PT4 preflop definition components")
    return {
        "category": stat.category,
        "label": stat.label,
        "formula": stat.value_expr,
        "components": dict(stat.columns),
    }


def project_leaves(action: str | None, opportunity: bool | None) -> FoldProjection:
    """Evaluate the two native conditional counts for one cash player-hand.

    SQL conditional sums count only TRUE. Missing leaves are separately
    reported and must not be interpreted as verified negative observations.
    """
    if action is not None and (not isinstance(action, str) or len(action) != 1):
        raise ValueError("expected a single-character native action or null")
    if opportunity is not None and not isinstance(opportunity, bool):
        raise ValueError("expected a native boolean opportunity or null")
    event = int(action == "F")
    chance = int(opportunity is True)
    return FoldProjection(event, chance, action is None, opportunity is None, bool(event and not chance))


def inspect_catalog_columns(columns: list[dict[str, Any]]) -> bool:
    """Check the v10 catalog inventory for the exact required physical leaves."""
    expected = {
        "id_hand": "integer",
        "id_player": "integer",
        "enum_p_3bet_action": "character",
        "flg_p_3bet_def_opp": "boolean",
    }
    found: dict[str, str] = {}
    for row in columns:
        if row.get("table") != "cash_hand_player_statistics" or row.get("name") not in expected:
            continue
        name = row["name"]
        if name in found:
            return False
        found[name] = row.get("data_type")
    return found == expected
