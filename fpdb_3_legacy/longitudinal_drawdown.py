"""Chronological, hand-level drawdown for an applied longitudinal window."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from fpdb_3_legacy.research_longitudinal import HandRow


@dataclass(frozen=True)
class DrawdownPoint:
    ordinal: int
    at: datetime | None
    cumulative_bb: float | None
    drawdown_bb: float | None


@dataclass(frozen=True)
class DrawdownTrace:
    points: tuple[DrawdownPoint, ...]
    peak: DrawdownPoint | None
    trough: DrawdownPoint | None
    recovery: DrawdownPoint | None
    magnitude_bb: float | None
    missing_hands: int
    bucket_size: int


def reduce_drawdown(points: Sequence[DrawdownPoint], bucket_size: int, keep: set[int]) -> tuple[DrawdownPoint, ...]:
    """Keep the deepest excursion per bucket and breaks around missing values."""
    if bucket_size < 1:
        raise ValueError("bucket_size must be positive")
    selected = {0, *keep}
    for start in range(1, len(points), bucket_size):
        bucket = points[start:start + bucket_size]
        valid = [point for point in bucket if point.drawdown_bb is not None]
        if valid:
            selected.add(min(valid, key=lambda point: point.drawdown_bb or 0.0).ordinal)
        selected.add(bucket[-1].ordinal)
    for previous, point in zip(points, points[1:]):
        if (previous.drawdown_bb is None) != (point.drawdown_bb is None):
            selected.update((previous.ordinal, point.ordinal))
    return tuple(point for point in points if point.ordinal in selected)


def drawdown_trace(rows: Sequence[HandRow], *, bucket_size: int = 50) -> DrawdownTrace:
    """Scan all hands before reducing the display series.

    Equal peaks and equally deep troughs retain their earliest ordinal. Hands
    without a usable blind are skipped as in the report's bb scalar and shown
    as gaps. Recovery is the first later return to the selected peak.
    """
    ordered = sorted(rows, key=lambda row: (row.start_time, row.hand_id))
    origin = DrawdownPoint(0, None, 0.0, 0.0)
    points = [origin]
    peak = origin
    worst_peak = worst_trough = None
    cumulative = peak_value = worst = 0.0
    missing = 0
    for ordinal, row in enumerate(ordered, 1):
        if row.big_blind_minor <= 0:
            missing += 1
            points.append(DrawdownPoint(ordinal, row.start_time, None, None))
            continue
        cumulative += row.profit_minor / row.big_blind_minor
        drawdown = min(0.0, cumulative - peak_value)
        point = DrawdownPoint(ordinal, row.start_time, cumulative, drawdown)
        if cumulative > peak_value:
            peak_value = cumulative
            peak = DrawdownPoint(ordinal, row.start_time, cumulative, 0.0)
            point = peak
        elif drawdown < -worst:
            worst = -drawdown
            worst_peak, worst_trough = peak, point
        points.append(point)
    recovery = None
    if worst_trough is not None and worst_peak is not None and worst_peak.cumulative_bb is not None:
        recovery_level = worst_peak.cumulative_bb
        recovery = next((point for point in points[worst_trough.ordinal + 1:]
                         if point.cumulative_bb is not None and point.cumulative_bb >= recovery_level), None)
    keep = {point.ordinal for point in (worst_peak, worst_trough, recovery) if point is not None}
    magnitude = worst if len(ordered) > missing else None
    return DrawdownTrace(reduce_drawdown(points, bucket_size, keep), worst_peak, worst_trough,
                         recovery, magnitude, missing, bucket_size)
