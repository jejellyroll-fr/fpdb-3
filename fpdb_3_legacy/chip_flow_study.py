"""Adapt applied Study Explorer cohorts to exact Chip Flows comparisons."""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from .chip_flows import FlowFilter, FlowReport, FlowUnit


@dataclass(frozen=True)
class StudyCohort:
    hand_ids: tuple[int, ...]
    unit: FlowUnit
    player_id: int
    filters: Mapping[str, Any]
    cap: int
    dates: tuple[str, str] = ("", "")
    truncated: bool = False

    def __post_init__(self):
        if not 1 <= self.cap <= 10000 or len(self.hand_ids) > self.cap:
            raise ValueError("Invalid study hand cap")
        if self.player_id <= 0 or len(set(self.hand_ids)) != len(self.hand_ids):
            raise ValueError("Invalid study identity or duplicate hands")
        if any(not isinstance(hand, int) or isinstance(hand, bool) or hand <= 0 for hand in self.hand_ids):
            raise ValueError("Invalid study hand ID")
        object.__setattr__(self, "filters", deepcopy(dict(self.filters)))

    def query(self) -> FlowFilter:
        return FlowFilter(limit=self.cap, hand_ids=self.hand_ids)


def study_filter(filters, *, player_id=None, hand_ids=None, cap=1000) -> FlowFilter:
    """Translate supported applied filters and reject any unsupported scope."""
    allowed = {"game", "limit", "stake_bb", "player", "hero", "tournament", "date_from", "date_to"}
    unknown = set(filters) - allowed
    if unknown:
        raise ValueError(f"Unsupported study filters: {', '.join(sorted(unknown))}")
    game = filters.get("game")
    if game is not None and not isinstance(game, str):
        raise ValueError("Multiple study games require an exact cohort")
    if (filters.get("player") or filters.get("hero") is not None) and player_id is None:
        raise ValueError("Study player must be resolved to an ID")
    stake = filters.get("stake_bb")
    blind = None
    if stake is not None:
        if len(stake) != 2 or stake[0] != stake[1] or stake[0] is None:
            raise ValueError("A stake range requires an exact cohort")
        blind = round(stake[0] * 100)
    end = filters.get("date_to") or ""
    if end.endswith(" 23:59:59"):
        end = end[:10]
    tournament = filters.get("tournament")
    return FlowFilter(date_from=filters.get("date_from") or "", date_to=end,
                      kind="all" if tournament is None else "tournament" if tournament else "cash",
                      limit=cap, variant=game, limit_type=filters.get("limit"), big_blind=blind,
                      player_id=player_id, hand_ids=hand_ids)


def cohort_from_selection(selection, hand_ids, unit, player_id, cap, *, dates=("", ""), truncated=False):
    """Adapt an available Study Explorer selection and its already resolved IDs."""
    if not selection.available:
        raise ValueError(selection.unavailable_reason)
    hand_ids = tuple(hand_ids)
    # The IDs already resolve the applied filters, which remain provenance only.
    return StudyCohort(hand_ids, unit, player_id, selection.effective_filters, cap, dates, truncated)


@dataclass(frozen=True)
class PeriodBalance:
    amount: int | None
    hand_ids: tuple[int, ...]
    zero_hands: tuple[int, ...]
    excluded: int
    cap: int
    truncated: bool


@dataclass(frozen=True)
class PeriodComparison:
    a: PeriodBalance
    b: PeriodBalance
    delta: int | None
    overlap: tuple[int, ...]
    unequal_coverage: bool


def period_balance(cohort: StudyCohort, report: FlowReport) -> PeriodBalance:
    if any(group.unit != cohort.unit for group in report.groups):
        raise ValueError("Incompatible study unit")
    group = next(iter(report.groups), None)
    requested = set(cohort.hand_ids)
    if group and any(b.hand_id not in requested for b in group.balances):
        raise ValueError("Report contains hands outside the study cohort")
    balances = [b for b in group.balances if b.player_id == cohort.player_id] if group else []
    return PeriodBalance(sum(b.amount for b in balances) if balances else None,
                         tuple(sorted(b.hand_id for b in balances)),
                         tuple(sorted(b.hand_id for b in balances if b.amount == 0)),
                         len(requested - {b.hand_id for b in balances}), cohort.cap, cohort.truncated)


def compare_periods(a: StudyCohort, report_a: FlowReport, b: StudyCohort, report_b: FlowReport) -> PeriodComparison:
    if a.unit != b.unit or a.player_id != b.player_id:
        raise ValueError("Study periods require the same unit and player identity")
    left, right = period_balance(a, report_a), period_balance(b, report_b)
    delta = right.amount - left.amount if left.amount is not None and right.amount is not None else None
    return PeriodComparison(left, right, delta, tuple(sorted(set(left.hand_ids) & set(right.hand_ids))),
                            (left.cap, len(left.hand_ids), left.excluded, left.truncated) !=
                            (right.cap, len(right.hand_ids), right.excluded, right.truncated))
