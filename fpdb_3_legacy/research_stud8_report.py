"""Database-backed Stud8 Research with source-action identity checks."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from .analytics_query import Query, run_decision_ids
from .draw_decision_reference import prepared_draw_stats
from .fixed_limit_eligibility import FixedLimitRules
from .research_draw_advantage import (
    _DecisionIdentityError,
    _default_hand_loader,
    _LoadedHands,
    _selected_database_hand_id,
    _verify_persisted_actions,
)
from .research_stud8_outcomes import Stud8DecisionOutcome, Stud8OutcomeEvidence, join_stud8_outcomes
from .research_stud8_public import (
    Stud8LowSegment,
    Stud8PublicDecision,
    stud8_low_segment,
    stud8_research_decisions,
    summarize_stud8_low_segments,
)
from .research_stud_first_in import StudRate, _rate

RateKey = tuple[str, int, int | None, int | None]


@dataclass(frozen=True)
class Stud8ResearchReport:
    filters: Mapping[str, Any]
    candidate_hands: int
    unavailable_hands: int
    selected_actions: int
    ledger: tuple[Stud8PublicDecision, ...]
    rates: Mapping[RateKey, StudRate]
    exclusions: Mapping[str, int] = field(default_factory=dict)
    low_segments: Mapping[Stud8LowSegment, StudRate] = field(default_factory=dict)

    def low_segment_decisions(self, segment: Stud8LowSegment) -> tuple[Stud8PublicDecision, ...]:
        """Return matching source decisions, including unresolved and excluded rows."""
        return tuple(row for row in self.ledger if stud8_low_segment(row) == segment)

    def decision_outcomes(self, evidence: Mapping[int, Stud8OutcomeEvidence]) -> tuple[Stud8DecisionOutcome, ...]:
        """Attach separately reconciled results to the already frozen ledger."""
        return join_stud8_outcomes(self.ledger, evidence)


def run_stud8_research(
    db: Any, filters: Mapping[str, Any], *, load_hand: Callable[[int], Any] | None = None,
    rules_for_hand: Callable[[Any], Mapping[int, FixedLimitRules] | None] | None = None,
) -> Stud8ResearchReport:
    """Select Stud8 actions, reconcile persisted identities and retain unknown rights."""
    effective = dict(filters)
    games = effective.get("game")
    if games is not None and "studhilo" not in ([games] if isinstance(games, str) else games):
        return Stud8ResearchReport(dict(filters), 0, 0, 0, (), {})
    effective["game"] = ["studhilo"]
    selected: dict[int, set[tuple[str, int]]] = {}
    for hand_id, player, action_no in run_decision_ids(db, Query(metric="opportunities", filters=effective)):
        selected.setdefault(hand_id, set()).add((player, action_no))
    ids = tuple(sorted(selected))
    hands = _LoadedHands(ids, load_hand or _default_hand_loader(db, ids))
    ledger, unavailable, exclusions = _selected_stud8_ledger(hands, selected, rules_for_hand)
    groups: dict[RateKey, list[tuple[bool | None, bool]]] = {}
    for row in ledger:
        key = (row.metric, row.street, row.door_rank, row.opener_rank)
        groups.setdefault(key, []).append((row.eligible, row.occurred))
    return Stud8ResearchReport(
        dict(filters), len(ids), unavailable, sum(map(len, selected.values())), tuple(ledger),
        {key: _rate(choices) for key, choices in groups.items()}, dict(exclusions),
        summarize_stud8_low_segments(ledger),
    )


def _selected_stud8_ledger(
    hands: Mapping[int, Any], selected: Mapping[int, set[tuple[str, int]]],
    rules_for_hand: Callable[[Any], Mapping[int, FixedLimitRules] | None] | None,
) -> tuple[list[Stud8PublicDecision], int, Counter[str]]:
    ledger = []
    exclusions: Counter[str] = Counter()
    unavailable = 0
    for hand_id in sorted(selected):
        hand = hands[hand_id]
        if hand is None:
            unavailable += 1
            exclusions["hand_unavailable"] += 1
            continue
        try:
            _selected_database_hand_id(hand, hand_id, required=True)
            stats = prepared_draw_stats(hand)
            if stats is None:
                raise _DecisionIdentityError("missing_persisted_action_identity")
            invalid = _verify_persisted_actions(
                hand, stats.getHandsActions(), required=True, allow_street_index_mismatch=True
            )
            rules = rules_for_hand(hand) if rules_for_hand else None
            rows = stud8_research_decisions(hand, rules_by_street=rules) or ()
        except _DecisionIdentityError:
            unavailable += 1
            exclusions["decision_identity_unreconciled"] += 1
            continue
        except (AttributeError, KeyError, TypeError, ValueError, ArithmeticError):
            unavailable += 1
            exclusions["reconstruction_failed"] += 1
            continue
        for row in rows:
            if (row.player, row.action_no) not in selected[hand_id]:
                continue
            if row.action_no in invalid:
                exclusions["street_action_index_mismatch"] += 1
                continue
            ledger.append(replace(row, database_hand_id=hand_id, site=getattr(hand, "sitename", None)))
    return ledger, unavailable, exclusions
