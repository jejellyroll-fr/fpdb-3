"""Combine dashboard values only when their denominators are available."""

from __future__ import annotations

from typing import Any


def bb_per_100(rows: list[Any], columns: list[str]) -> float | None:
    """Normalize each eligible hand by its own blind, excluding unknown blinds."""
    if "dashboard_bb_sum" not in columns or "dashboard_bb_hands" not in columns:
        return None
    amount_index = columns.index("dashboard_bb_sum")
    count_index = columns.index("dashboard_bb_hands")
    amount = 0.0
    count = 0
    for row in rows:
        eligible = row[count_index]
        if eligible is None or eligible < 0:
            return None
        if eligible:
            if row[amount_index] is None:
                return None
            amount += float(row[amount_index])
            count += int(eligible)
    return 100 * amount / count if count else None
