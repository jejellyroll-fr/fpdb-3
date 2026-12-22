"""Safe partial Research API for draw decisions backed by imported action rows.

The query engine selects the same hand population as the Research browser.
Each selected hand is reconstructed through the existing hand factory, then
the canonical Fixed Limit timeline, DecisionContext and Draw Advantage
classifier are run in Python. This keeps legal-action rules out of SQL.

This module is a callable service API; no Research Browser tab or widget calls
it yet. Call :func:`run_draw_advantage_research` with the same filter mapping
accepted by ``analytics_query``; it returns a typed report or a JSON-ready
``as_dict()`` payload. The current GUI does not expose these rows yet.

Rooms and historical rule versions are not inferred from ``Gametypes``: that
table stores bet sizes but not the raise cap policy. Callers must provide an
explicit, versioned :class:`DrawRuleProfile` for a hand before legal opening
opportunities can enter a denominator. Without one, the report preserves the
observations as UNKNOWN and returns no frequency.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Final

from .analytics_query import Query, run_hand_ids
from .draw_advantage import DrawRateEstimate, estimate_draw_rate, summarize_heads_up_draw_decisions

RESEARCH_SCHEMA: Final = "fpdb-3.research.draw-advantage"
RESEARCH_SCHEMA_VERSION: Final = 1
DRAW_METRICS: Final = (
    "bet_draw_advantage",
    "bet_draw_disadvantage",
    "bet_equal_draw",
    "bet_pat_vs_draw",
    "fold_vs_pat",
)
DRAW_GAME_CATEGORIES: Final = (
    "27_1draw", "a5_1draw", "fivedraw", "27_3draw", "a5_3draw",
    "badugi", "badacey", "badeucey",
)


@dataclass(frozen=True)
class DrawRuleProfile:
    """Explicit room/variant limit rules for one stored hand.

    ``bet_sizes_by_street`` uses the zero-based street index accepted by
    ``fixed_limit_timeline``. A missing street size leaves that street's
    betting rights unknown. ``version`` identifies the external rule source
    and must be retained beside the result for auditability.
    """

    version: str
    bet_sizes_by_street: Mapping[int, Decimal]
    max_full_bets: int

    def __post_init__(self) -> None:
        if not self.version.strip():
            raise ValueError("a draw rule profile needs a non-empty version")
        if (
            isinstance(self.max_full_bets, bool)
            or not isinstance(self.max_full_bets, int)
            or self.max_full_bets < 1
        ):
            raise ValueError("max_full_bets must be a positive integer")
        normalized = {int(street): Decimal(str(size)) for street, size in self.bet_sizes_by_street.items()}
        if any(street < 0 or size <= 0 for street, size in normalized.items()):
            raise ValueError("rule-profile streets must be non-negative and bet sizes positive")
        object.__setattr__(self, "bet_sizes_by_street", normalized)


@dataclass(frozen=True)
class DrawResearchRate:
    """A Research-friendly rate with unknown and unsupported coverage intact."""

    variant: str
    metric: str
    state: str
    rate: float | None
    numerator: int
    denominator: int
    unknown: int
    unsupported: int

    @classmethod
    def from_counts(cls, variant: str, metric: str, counts: Mapping[str, int], min_sample: int) -> DrawResearchRate:
        estimate: DrawRateEstimate = estimate_draw_rate(counts, min_sample=min_sample)
        return cls(
            variant=variant,
            metric=metric,
            state=estimate.state,
            rate=estimate.rate,
            numerator=estimate.numerator,
            denominator=estimate.denominator,
            unknown=estimate.unknown,
            unsupported=estimate.unsupported,
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "variant": self.variant,
            "metric": self.metric,
            "state": self.state,
            "rate": self.rate,
            "numerator": self.numerator,
            "denominator": self.denominator,
            "unknown": self.unknown,
            "unsupported": self.unsupported,
        }


@dataclass(frozen=True)
class DrawAdvantageResearchReport:
    """Versioned per-variant Research result and its source coverage."""

    filters: Mapping[str, Any]
    min_sample: int
    rates: tuple[DrawResearchRate, ...]
    coverage: Mapping[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema": RESEARCH_SCHEMA,
            "schema_version": RESEARCH_SCHEMA_VERSION,
            "filters": dict(self.filters),
            "min_sample": self.min_sample,
            "rates": [rate.as_dict() for rate in self.rates],
            "coverage": dict(self.coverage),
            "limitations": [
                "Rates use only heads-up draw decisions with known counts and known legal opening rights.",
                "Missing room/cap rule profiles remain UNKNOWN and never produce 0%.",
            ],
        }


def _default_hand_loader(db: Any) -> Callable[[int], Any]:
    from .Hand import hand_factory

    config = getattr(db, "config", None)

    def load(hand_id: int) -> Any:
        return hand_factory(hand_id, config, db)

    return load


def _hand_decisions(
    hand: Any,
    profile: DrawRuleProfile | None,
) -> tuple[list[tuple[Any, str]], bool]:
    """Rebuild one hand's draw decisions using the canonical Python producers."""
    from .fixed_limit_eligibility import fixed_limit_timeline
    from .player_situations import decision_contexts

    stats = getattr(hand, "stats", None)
    if stats is None:
        return [], False
    # ``hand_factory`` can restore an absent bounty as the string "None";
    # derived situations require only a numeric zero for that unrelated field.
    # Normalize the in-memory replayer row before asking it for action/player
    # statistics, leaving the persisted source untouched.
    for player in getattr(hand, "players", ()):
        if len(player) > 4 and (player[4] is None or str(player[4]).lower() == "none"):
            player[4] = "0"
    stats.getStats(hand)
    players = stats.getHandsPlayers()
    actions = stats.getHandsActions()
    if not players or not actions:
        return [], False

    legal: dict[tuple[int, int], Any] | None = None
    if profile is not None:
        starting_stacks = {str(player[1]): Decimal(str(player[2])) for player in hand.players}
        legal = fixed_limit_timeline(
            hand.actions,
            hand.actionStreets,
            starting_stacks,
            profile.bet_sizes_by_street,
            profile.max_full_bets,
        )

    contexts = decision_contexts(hand, players, actions, legal)
    action_by_no = {int(row["actionNo"]): str(row.get("actionType") or "") for row in actions.values()}
    draw_decisions = [
        (context, action_by_no[context.action_no])
        for context in contexts
        if context.draw_number is not None and context.action_no in action_by_no
    ]
    return draw_decisions, True


def analyze_draw_advantage_hands(
    hands: Mapping[int, Any],
    *,
    filters: Mapping[str, Any] | None = None,
    rule_profile_for_hand: Callable[[Any], DrawRuleProfile | None] | None = None,
    min_sample: int = 1,
) -> DrawAdvantageResearchReport:
    """Analyze reconstructed hand objects, retaining a row for every unknown.

    ``rule_profile_for_hand`` must return only a profile backed by a known room
    and rule version. ``None`` intentionally yields UNKNOWN legal opportunities.
    The function is useful to direct callers and is also the pure core of the
    database-backed Research adapter.
    """
    if min_sample < 0:
        raise ValueError("min_sample must be non-negative")

    decisions: list[tuple[Any, str]] = []
    excluded = Counter()
    profiled_hands = 0
    unprofiled_hands = 0
    loaded_hands = 0
    draw_hands = 0
    decision_count = 0
    rule_versions: set[str] = set()

    for hand_id, hand in hands.items():
        if hand is None:
            excluded["hand_unavailable"] += 1
            continue
        loaded_hands += 1
        gametype = getattr(hand, "gametype", {}) or {}
        if str(gametype.get("base") or "").lower() != "draw":
            excluded["not_draw_game"] += 1
            continue
        draw_hands += 1
        profile = rule_profile_for_hand(hand) if rule_profile_for_hand is not None else None
        if profile is None:
            unprofiled_hands += 1
        else:
            profiled_hands += 1
            rule_versions.add(profile.version)
        try:
            hand_decisions, had_rows = _hand_decisions(hand, profile)
        except (AttributeError, KeyError, TypeError, ValueError, ArithmeticError):
            excluded["reconstruction_failed"] += 1
            continue
        if not had_rows:
            excluded["no_action_context"] += 1
            continue
        decision_count += len(hand_decisions)
        decisions.extend(hand_decisions)

    summary = summarize_heads_up_draw_decisions(decisions)
    rates = tuple(
        DrawResearchRate.from_counts(variant, metric, summary[variant][metric], min_sample)
        for variant in sorted(summary)
        for metric in DRAW_METRICS
    )
    known = sum(rate.denominator for rate in rates if rate.metric == "bet_draw_advantage")
    unknown = sum(rate.unknown for rate in rates if rate.metric == "bet_draw_advantage")
    unsupported = sum(rate.unsupported for rate in rates if rate.metric == "bet_draw_advantage")
    return DrawAdvantageResearchReport(
        filters=dict(filters or {}),
        min_sample=max(1, min_sample),
        rates=rates,
        coverage={
            "candidate_hands": len(hands),
            "loaded_hands": loaded_hands,
            "draw_hands": draw_hands,
            "hands_with_rule_profile": profiled_hands,
            "hands_without_rule_profile": unprofiled_hands,
            "decision_contexts": decision_count,
            "opening_advantage_known": known,
            "opening_advantage_unknown": unknown,
            "opening_advantage_unsupported": unsupported,
            "rule_versions": sorted(rule_versions),
            "exclusions": dict(sorted(excluded.items())),
        },
    )


def run_draw_advantage_research(
    db: Any,
    filters: Mapping[str, Any],
    *,
    rule_profile_for_hand: Callable[[Any], DrawRuleProfile | None] | None = None,
    load_hand: Callable[[int], Any] | None = None,
    min_sample: int = 1,
) -> DrawAdvantageResearchReport:
    """Run the Research analysis over hands selected by Analytics filters.

    Candidate hands come from the shared query compiler; each hand is then
    reconstructed from persisted ``HandsActions``/``HandsPlayers`` through
    ``hand_factory`` and passed to the existing Python rule and context models.
    No decision or legal-right SQL is added here.
    """
    effective_filters = dict(filters)
    if "game" not in effective_filters:
        effective_filters["game"] = DRAW_GAME_CATEGORIES
    candidate_ids = run_hand_ids(db, Query(metric="opportunities", filters=effective_filters))
    loader = load_hand or _default_hand_loader(db)
    hands: dict[int, Any] = {}
    unavailable = 0
    for hand_id in candidate_ids:
        try:
            hand = loader(hand_id)
        except Exception:  # noqa: BLE001 - unavailable source rows stay visible in coverage.
            hand = None
        if hand is None:
            unavailable += 1
        hands[hand_id] = hand
    report = analyze_draw_advantage_hands(
        hands,
        filters=effective_filters,
        rule_profile_for_hand=rule_profile_for_hand,
        min_sample=min_sample,
    )
    if not unavailable:
        return report
    coverage = dict(report.coverage)
    exclusions = Counter(coverage.get("exclusions", {}))
    exclusions["hand_unavailable"] += unavailable
    coverage["exclusions"] = dict(sorted(exclusions.items()))
    return DrawAdvantageResearchReport(
        filters=report.filters,
        min_sample=report.min_sample,
        rates=report.rates,
        coverage=coverage,
    )


__all__ = [
    "DRAW_METRICS",
    "DRAW_GAME_CATEGORIES",
    "RESEARCH_SCHEMA",
    "RESEARCH_SCHEMA_VERSION",
    "DrawAdvantageResearchReport",
    "DrawResearchRate",
    "DrawRuleProfile",
    "analyze_draw_advantage_hands",
    "run_draw_advantage_research",
]
