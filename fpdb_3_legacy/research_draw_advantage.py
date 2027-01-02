"""Safe partial Research API for draw decisions backed by imported action rows.

The query engine selects the exact Research action decisions. Each selected hand
is reconstructed through the existing hand factory with its full action history,
then the canonical Fixed Limit timeline, DecisionContext and Draw Advantage
classifier are run in Python only for selected decisions. This keeps context
available without expanding the selected denominator to every player in a hand.

The Research Browser worker calls :func:`run_draw_advantage_research` with the
same filter mapping accepted by ``analytics_query`` and renders the typed
report's rate, decision-ledger, and matrix rows. Callers can also use its
JSON-ready ``as_dict()`` payload directly.

Rooms and historical rule versions are not inferred from ``Gametypes``: that
table stores bet sizes but not the raise cap policy. Callers must provide an
explicit, versioned :class:`DrawRuleProfile` for a hand before legal opening
opportunities can enter a denominator. Without one, the report preserves the
observations as UNKNOWN and returns no frequency.
"""

from __future__ import annotations

import traceback
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Final, TypeGuard

from .analytics_query import Query, run_decision_ids
from .draw_advantage import (
    FOLD_UNKNOWN_REASONS,
    DrawRateEstimate,
    _opening_evidence_unknown,
    classify_heads_up_draw_bet,
    estimate_draw_rate,
    fold_vs_pat,
    summarize_heads_up_draw_decisions,
)
from .draw_advantage_matrix import (
    DecisionComparison,
    PairOutcome,
    pairwise_matrix_cells,
    summarize_decisions,
)
from .draw_decision_reference import (
    DrawDecisionReference,
    make_draw_reference,
    persisted_identities,
    prepared_draw_stats,
    transition_inputs,
)
from .draw_evidence import EvidenceState, _future_source, _source_fact, resolve_hero_draw, resolve_opponent_draw
from .draw_multiway_opening import classify_multiway_opening
from .draw_response_advantage import (
    DrawActionIndex,
    DrawBettingAction,
    classify_check_raise_draw_disadvantage,
    classify_raise_pat_vs_draw,
    summarize_draw_raise_responses,
)
from .draw_transitions import _pressure_by_action, classify_draw_transitions, summarize_draw_transitions
from .loggingFpdb import get_logger
from .research_action_index import ResearchActionIndex

RESEARCH_SCHEMA: Final = "fpdb-3.research.draw-advantage"
RESEARCH_SCHEMA_VERSION: Final = 3
DRAW_METRICS: Final = (
    "bet_draw_advantage",
    "bet_draw_disadvantage",
    "bet_equal_draw",
    "bet_pat_vs_draw",
    "fold_vs_pat",
    "raise_pat_vs_draw",
    "check_raise_draw_disadvantage",
)
DRAW_GAME_CATEGORIES: Final = (
    "27_1draw", "a5_1draw", "fivedraw", "27_3draw", "a5_3draw",
    "badugi", "badacey", "badeucey",
)
DRAW_EXCHANGE_LIMITS: Final = {
    "27_1draw": 5,
    "a5_1draw": 5,
    "fivedraw": 5,
    "27_3draw": 5,
    "a5_3draw": 5,
    "badugi": 4,
    "badacey": 5,
    "badeucey": 5,
}
DRAW_BETTING_ACTIONS: Final = frozenset({"bets", "checks", "calls", "folds", "raises"})
_DRAW_EVIDENCE_FILTERS: Final = frozenset({"draw_number", "cards_drawn", "draw_count_known"})
log = get_logger("research_draw_advantage")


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
    max_full_bets: int | None

    def __post_init__(self) -> None:
        if not self.version.strip():
            raise ValueError("a draw rule profile needs a non-empty version")
        if self.max_full_bets is not None and (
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
class DrawRateCounts:
    """Integer evidence totals kept together on the research rate row."""

    numerator: int
    denominator: int
    unknown: int
    unsupported: int


@dataclass(frozen=True)
class DrawResearchRate:
    """A Research-friendly rate with unknown and unsupported coverage intact."""

    variant: str
    rule_version: str
    draw_number: int
    metric: str
    state: str
    rate: float | None
    counts: DrawRateCounts

    @property
    def numerator(self) -> int:
        return self.counts.numerator

    @property
    def denominator(self) -> int:
        return self.counts.denominator

    @property
    def unknown(self) -> int:
        return self.counts.unknown

    @property
    def unsupported(self) -> int:
        return self.counts.unsupported

    @classmethod
    def from_counts(
        cls, variant: str, rule_version: str, draw_number: int, metric: str,
        counts: Mapping[str, int], min_sample: int
    ) -> DrawResearchRate:
        estimate: DrawRateEstimate = estimate_draw_rate(counts, min_sample=min_sample)
        return cls(
            variant=variant,
            rule_version=rule_version,
            draw_number=draw_number,
            metric=metric,
            state=estimate.state,
            rate=estimate.rate,
            counts=DrawRateCounts(
                numerator=estimate.numerator,
                denominator=estimate.denominator,
                unknown=estimate.unknown,
                unsupported=estimate.unsupported,
            ),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "variant": self.variant,
            "rule_version": self.rule_version,
            "draw_number": self.draw_number,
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
    decision_ledger: tuple[Mapping[str, Any], ...] = ()
    draw_matrix: tuple[Mapping[str, Any], ...] = ()
    transition_ledger: tuple[Mapping[str, Any], ...] = ()
    transition_rates: tuple[Mapping[str, Any], ...] = ()
    transition_breakdown: tuple[Mapping[str, Any], ...] = ()
    transition_details: tuple[Mapping[str, Any], ...] = ()

    @property
    def transition_rate_rows(self) -> tuple[DrawResearchRate, ...]:
        """Project transition summaries for display without changing legacy rates."""
        rates, _details = _transition_research_rows([], [dict(row) for row in self.transition_rates], self.min_sample)
        return tuple(rates)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema": RESEARCH_SCHEMA,
            "schema_version": RESEARCH_SCHEMA_VERSION,
            "filters": dict(self.filters),
            "min_sample": self.min_sample,
            "rates": [rate.as_dict() for rate in self.rates],
            "coverage": dict(self.coverage),
            "decision_ledger": [dict(row) for row in self.decision_ledger],
            "draw_matrix": [dict(row) for row in self.draw_matrix],
            "transition_ledger": [dict(row) for row in self.transition_ledger],
            "transition_rates": [dict(row) for row in self.transition_rates],
            "transition_breakdown": [dict(row) for row in self.transition_breakdown],
            "transition_details": [dict(row) for row in self.transition_details],
            "limitations": [
                "Opening-bet rates require known draw counts and proven betting rights.",
                "Fold vs Pat counts observed responses to a same-round PAT opening bet, including raises with unknown rights.",
                "Raise and check-raise rates require proven legal raise rights. Missing rules remain UNKNOWN.",
                "A-5 never inherits a 2-7 room profile. Missing evidence does not produce 0%.",
                "Rates are reconstructed from persisted hand/action rows on demand; large-history throughput remains unbenchmarked.",
            ],
        }


def _default_hand_loader(db: Any, hand_ids: tuple[int, ...]) -> Callable[[int], Any]:
    from .research_draw_batch import MIN_BATCH_HANDS, BatchHandLoader

    if len(hand_ids) >= MIN_BATCH_HANDS:
        return BatchHandLoader(db, hand_ids)

    from .Hand import hand_factory

    return lambda hand_id: hand_factory(hand_id, getattr(db, "config", None), db)


class _LoadedHands(Mapping[int, Any]):
    """Load hands as the analysis consumes them, without retaining hand objects."""

    def __init__(self, hand_ids: tuple[int, ...], loader: Callable[[int], Any]):
        self.ids = hand_ids
        self.known_ids = frozenset(hand_ids)
        self.loader = loader

    def __len__(self) -> int:
        return len(self.ids)

    def __iter__(self) -> Iterator[int]:
        return iter(self.ids)

    def __getitem__(self, hand_id: int) -> Any:
        if hand_id not in self.known_ids:
            raise KeyError(hand_id)
        try:
            return self.loader(hand_id)
        except Exception as exc:  # noqa: BLE001 - unavailable source rows stay visible in coverage.
            frames = traceback.extract_tb(exc.__traceback__, limit=8)
            locations = " > ".join(f"{frame.name}:{frame.lineno}" for frame in frames)
            # Importer exceptions may contain raw source text or player names.
            log.warning(
                "Draw hand loader failed; candidate marked unavailable "
                "(exception_type=%s, traceback=%s)",
                type(exc).__name__, locations[:512],
            )
            return None


@dataclass(frozen=True)
class _VersionedDecision:
    """Add stable profile identity and a strict current-round action prefix."""

    context: Any
    rule_version: str
    prior_actions: Sequence[DrawBettingAction] | None
    position: int | None
    database_hand_id: int | None = None
    site_name: str | None = None
    source_identity: tuple[Any, ...] | None = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self.context, name)


def _variant_validated_context(context: Any) -> tuple[Any, tuple[str, ...]]:
    """Turn impossible exact counts into UNKNOWN using the parsed variant limit."""
    max_count = DRAW_EXCHANGE_LIMITS.get(str(getattr(context, "variant", "")))
    if max_count is None:
        return context, ()
    invalid: list[str] = []
    own = getattr(context, "cards_drawn", None)
    if own is not None and (not isinstance(own, int) or isinstance(own, bool) or not 0 <= own <= max_count):
        invalid.append("hero")
        context = replace(context, cards_drawn=None)
    observations = tuple(getattr(context, "opponent_cards_drawn", ()))
    normalized = []
    for player_id, count in observations:
        if count is not None and (not isinstance(count, int) or isinstance(count, bool) or not 0 <= count <= max_count):
            invalid.append("opponent")
            count = None
        normalized.append((player_id, count))
    if tuple(normalized) != observations:
        context = replace(context, opponent_cards_drawn=tuple(normalized))
    return context, tuple(invalid)


def _unique_draw_observations(observations: tuple[Any, ...]) -> tuple[Any, ...]:
    """Collapse identical source rows without equating booleans and integers."""
    unique_observations: list[Any] = []
    for observation in observations:
        if not any(
            observation == prior
            and all(
                type(getattr(observation, field, None)) is type(getattr(prior, field, None))
                for field in ("draw_number", "cards_drawn", "explicit_pat", "reported_num_discarded", "source_action_no")
            )
            for prior in unique_observations
        ):
            unique_observations.append(observation)
    return tuple(unique_observations)


def _is_draw_integer(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _context_with_source_draw_evidence(context: Any) -> Any:
    """Retain source duplicate rows for the current draw decision.

    ``decision_contexts`` provides convenient one-row-per-player fields to
    older consumers. Research also needs the underlying observations so it
    can distinguish missing evidence from duplicates and keep PAT provenance
    explicit. Non-PAT zero-discard rows remain unknown.
    """
    observations = tuple(getattr(context, "draw_observations", ()) or ())
    draw_number = getattr(context, "draw_number", None)
    if draw_number is None:
        return context
    if not observations:
        if getattr(context, "draw_observations_authoritative", False) is True:
            return replace(
                context,
                cards_drawn=None,
                opponent_cards_drawn=tuple((player, None) for player in context.active_opponents),
            )
        return context

    # A repeated copy of the same source action is one observation. Distinct
    # action numbers remain ambiguous even when their counts agree. Check
    # types as well as equality because bool and int compare equal in Python.
    observations = _unique_draw_observations(tuple(row for row in observations if not _future_source(row, context)))

    def observation_count(observation: Any) -> Any:
        action_no = getattr(observation, "source_action_no", None)
        if (
            not isinstance(action_no, int)
            or isinstance(action_no, bool)
            or action_no <= 0
            or sum(getattr(row, "source_action_no", None) == action_no for row in observations) != 1
        ):
            return None
        state, _reason, count, _source = _source_fact(observation, context)
        return count if state == EvidenceState.KNOWN else None

    own_rows = [
        observation for observation in observations
        if getattr(observation, "player_id", None) == getattr(context, "player_id", None)
        and getattr(observation, "draw_number", None) == draw_number
    ]
    own_count = observation_count(own_rows[0]) if len(own_rows) == 1 else None

    opponent_rows: list[tuple[str, Any]] = []
    for player in tuple(getattr(context, "active_opponents", ()) or ()):
        matching = [
            observation for observation in observations
            if getattr(observation, "player_id", None) == player
            and getattr(observation, "draw_number", None) == draw_number
        ]
        if matching:
            opponent_rows.extend((str(player), observation_count(observation)) for observation in matching)
        else:
            opponent_rows.append((str(player), None))

    return replace(
        context,
        cards_drawn=own_count,
        opponent_cards_drawn=tuple(opponent_rows),
    )


def _profile_rules_by_street(profile: Any, bet_sizes: Mapping[int, Decimal]) -> dict[int, Any]:
    """Keep rules objects intact when a profile exposes street-specific policy."""
    rules_for_street = getattr(profile, "rules_for_street", None)
    if not callable(rules_for_street):
        return {}
    rules: dict[int, Any] = {}
    for street in bet_sizes:
        street_rules = rules_for_street(int(street))
        if street_rules is not None:
            rules[int(street)] = street_rules
    return rules


class _DecisionIdentityError(ValueError):
    """The reconstructed action stream cannot be matched to the stored one."""


def _validate_action_indices(action_no: Any, street_action_no: Any) -> None:
    """Reject malformed identities before comparison or sorting."""
    if (
        not _is_draw_integer(action_no) or action_no <= 0
        or not _is_draw_integer(street_action_no) or street_action_no < 0
    ):
        raise _DecisionIdentityError("action_sequence_mismatch")


def _verify_persisted_actions(
    hand: Any, actions: Mapping[Any, Any], *, required: bool, allow_street_index_mismatch: bool = False,
) -> set[int]:
    """Require the entire reconstructed stream to match the stored identities.

    A missing or normalized action can shift every later action number. Compare
    both sequence numbers, street, player, action and monetary evidence before
    using any reconstructed number as a persisted decision identity.
    """
    source = getattr(hand, "_persisted_action_identities", None)
    if source is None:
        if required:
            raise _DecisionIdentityError("missing_persisted_action_identity")
        return set()
    player_ids: dict[str, int] = {}
    player_names: dict[int, str] = {}
    for row in source:
        if not isinstance(row, (tuple, list)) or len(row) != 10:
            raise _DecisionIdentityError("action_sequence_mismatch")
        _validate_action_indices(row[0], row[1])
        name, player_id = row[3:5]
        if not isinstance(name, str) or not name:
            raise _DecisionIdentityError("ambiguous_persisted_player")
        if not isinstance(player_id, int) or isinstance(player_id, bool) or player_id <= 0:
            raise _DecisionIdentityError("ambiguous_persisted_player")
        if player_ids.get(name, player_id) != player_id or player_names.get(player_id, name) != name:
            raise _DecisionIdentityError("ambiguous_persisted_player")
        player_ids[name] = player_id
        player_names[player_id] = name
    for row in actions.values():
        _validate_action_indices(row.get("actionNo"), row.get("streetActionNo"))
    reconstructed = tuple(
        (
            row.get("actionNo"), row.get("streetActionNo"), row.get("street"), row.get("player"),
            player_ids.get(row.get("player")),
            row.get("actionId"), row.get("amount"), row.get("raiseTo"), row.get("numDiscarded"),
            row.get("allIn"),
        )
        for row in sorted(actions.values(), key=lambda row: row["actionNo"])
    )
    invalid = _street_index_mismatches(source, reconstructed)
    if invalid and not allow_street_index_mismatch:
        raise _DecisionIdentityError("action_sequence_mismatch")
    return invalid


def _street_index_mismatches(source: Any, reconstructed: Any) -> set[int]:
    # A street-local index alone cannot establish this decision's identity.
    # Other identities remain usable only when the complete ordered stream
    # agrees on every other field, including the global action number.
    if len(source) != len(reconstructed):
        raise _DecisionIdentityError("action_sequence_mismatch")
    invalid: set[int] = set()
    seen: set[int] = set()
    for stored, rebuilt in zip(source, reconstructed):
        if not isinstance(stored, (tuple, list)) or not isinstance(rebuilt, (tuple, list)) or len(stored) != 10 or len(rebuilt) != 10:
            raise _DecisionIdentityError("action_sequence_mismatch")
        _validate_action_indices(stored[0], stored[1])
        _validate_action_indices(rebuilt[0], rebuilt[1])
        number = stored[0]
        if number in seen:
            raise _DecisionIdentityError("action_sequence_mismatch")
        seen.add(number)
        if stored[0] != rebuilt[0] or tuple(stored[2:]) != tuple(rebuilt[2:]):
            raise _DecisionIdentityError("action_sequence_mismatch")
        if stored[1] != rebuilt[1]:
            invalid.add(number)
    return invalid


def _prepare_draw_stats(hand: Any) -> Any:
    """Initialize a freshly loaded hand before reading its derived action rows."""
    return prepared_draw_stats(hand)


def _indexed_draw_actions(contexts: Any, rows: Any) -> tuple[ResearchActionIndex, dict[int, DrawActionIndex]]:
    index = ResearchActionIndex(contexts[0].hand_id if contexts else 0, rows)
    actions = {
        street: DrawActionIndex(tuple(
            DrawBettingAction(event.action_no or 0, event.player, str(event.source.get("actionType") or "").casefold())
            for event in events
        ))
        for street, events in index.streets.items()
    }
    return index, actions


def _record_invalid_actions(invalid: set[int], output: set[int] | None) -> None:
    if output is not None:
        output.update(invalid)
    elif invalid:
        raise _DecisionIdentityError("action_sequence_mismatch")


def _missing_draw_contexts(hand: Any, actions: Mapping[Any, Any], contexts: Any) -> set[int]:
    """Find recorded draw betting decisions omitted by context reconstruction."""
    from .player_situations import DECISION_ACTIONS

    draw_streets = {
        index - 1 for index, street in enumerate(hand.actionStreets)
        if street.upper() in {"DRAWONE", "DRAWTWO", "DRAWTHREE"}
    }
    rebuilt = {(context.player_id, context.action_no) for context in contexts if context.draw_number is not None}
    return {
        int(row["actionNo"]) for row in actions.values()
        if row.get("street") in draw_streets and str(row.get("actionType") or "").casefold() in DECISION_ACTIONS
        and (row.get("player"), row["actionNo"]) not in rebuilt
    }


def _exclude_invalid_actions(
    hand_id: int, decisions: list[tuple[Any, str]], invalid: set[int],
    excluded: Counter[str], coverage: Counter[str], unreconciled: list[dict[str, Any]],
    selected: set[tuple[str, int]] | None = None, source: Any = (),
) -> list[tuple[Any, str]]:
    # Validate selected persisted identities before evidence filters can remove
    # their reconstructed contexts. Unselected actors must never be reported.
    if selected is None:
        keys = {(context.player_id, context.action_no) for context, _ in decisions}
    else:
        keys = {(row[3], row[0]) for row in source if (row[3], row[0]) in selected}
    rejected = [
        {"database_hand_id": hand_id, "player_id": player,
         "action_no": number, "reason": "action_sequence_mismatch"}
        for player, number in sorted(keys) if number in invalid
    ]
    if rejected:
        excluded["decision_identity_unreconciled"] += 1
        coverage["unreconciled_selected_actions"] += len(rejected)
        unreconciled.extend(rejected)
    return [(context, action) for context, action in decisions if context.action_no not in invalid]


def _normalized_draw_rows(hand, stats, actions):
    from .player_situations import _betting_prefix_rows, _ordered_rows

    get_rows = getattr(stats, "getNormalizedActionRows", None)
    rows = get_rows() if callable(get_rows) else None
    return rows if rows is not None else _betting_prefix_rows(hand, _ordered_rows(actions))


def _prepared_draw_situations(stats, hand, players, actions, normalized_rows):
    from .player_situations import enumerate_situations

    # The statistics pass has just built situations for these exact rows.
    get_situations = getattr(stats, "getSituations", None)
    situations = get_situations() if callable(get_situations) else None
    if situations is None:
        return enumerate_situations(hand, players, actions, normalized_rows=normalized_rows)
    return situations


def _hand_decisions(
    hand: Any,
    profile: Any | None,
    database_hand_id: int | None = None,
    *,
    require_persisted_identity: bool = False,
    invalid_actions_out: set[int] | None = None,
    situations_out: list[Any] | None = None,
) -> tuple[list[tuple[Any, str]], bool, Counter[str]]:
    """Rebuild one hand's draw decisions using the canonical Python producers."""
    from .fixed_limit_eligibility import fixed_limit_timeline
    from .player_situations import (
        _position_code,
        decision_contexts,
    )

    stats = _prepare_draw_stats(hand)
    if stats is None:
        return [], False, Counter()
    players = stats.getHandsPlayers()
    actions = stats.getHandsActions()
    invalid_actions = _verify_persisted_actions(
        hand, actions, required=require_persisted_identity, allow_street_index_mismatch=True,
    )
    _record_invalid_actions(invalid_actions, invalid_actions_out)
    if not players or not actions:
        return [], False, Counter()

    legal: dict[tuple[int, int], Any] | None = None
    if profile is not None:
        starting_stacks = {str(player[1]): Decimal(str(player[2])) for player in hand.players}
        bet_sizes = profile.bet_sizes_by_street
        if not isinstance(bet_sizes, Mapping):
            bet_sizes = dict(bet_sizes)
        rules_by_street = _profile_rules_by_street(profile, bet_sizes)
        legal = fixed_limit_timeline(
            hand.actions,
            hand.actionStreets,
            starting_stacks,
            bet_sizes,
            profile.max_full_bets,
            rules_by_street=rules_by_street or None,
        )

    normalized_rows = _normalized_draw_rows(hand, stats, actions)
    situations = _prepared_draw_situations(stats, hand, players, actions, normalized_rows)
    if situations_out is not None:
        situations_out.extend(situations)
    contexts = decision_contexts(hand, players, actions, legal, normalized_rows=normalized_rows, situations=situations)
    if require_persisted_identity:
        _record_invalid_actions(_missing_draw_contexts(hand, actions, contexts), invalid_actions_out)
    identities = persisted_identities(hand)
    action_by_no = {int(row["actionNo"]): str(row.get("actionType") or "") for row in actions.values()}
    index, street_actions = _indexed_draw_actions(contexts, normalized_rows)
    draw_decisions = []
    invalid_counts: Counter[str] = Counter()
    for context in contexts:
        if context.draw_number is None or context.action_no not in action_by_no:
            continue
        context = _context_with_source_draw_evidence(context)
        validated, invalid_roles = _variant_validated_context(context)
        for role in invalid_roles:
            invalid_counts[f"{context.variant}:{role}_count_exceeds_variant_limit"] += 1
        cutoff = index.cutoff(validated.decision_key)
        # Keep the decision in the ledger even when its prefix cannot be proved.
        # Response classifiers report the missing prefix as unknown.
        prior_actions = street_actions[cutoff.street].prefix(cutoff.street_end) if cutoff is not None else None
        version = profile.version if profile is not None else "UNKNOWN"
        player_stats = players.get(validated.player_id, {})
        position = _position_code(player_stats.get("position"))
        versioned = _VersionedDecision(
            validated,
            version,
            prior_actions,
            position,
            database_hand_id=database_hand_id,
            site_name=str(getattr(hand, "sitename", "") or "") or None,
            source_identity=identities.get(validated.action_no),
        )
        draw_decisions.append((versioned, action_by_no[validated.action_no]))
    return draw_decisions, True, invalid_counts


def _opening_metric_fact(metric: str, opening: Any) -> tuple[str, bool, str | None]:
    if metric in {"bet_draw_advantage", "bet_draw_disadvantage", "bet_equal_draw"}:
        cell = {
            "bet_draw_advantage": "advantage",
            "bet_draw_disadvantage": "disadvantage",
            "bet_equal_draw": "equal",
        }[metric]
        selected = opening.cell == cell
        out_of_scope_reason = "different_draw_comparison_cell"
    else:
        selected = opening.pat_vs_draw
        out_of_scope_reason = "not_pat_versus_draw"
    if opening.eligible and selected:
        return "eligible", opening.bet, None
    if opening.eligible:
        return "out_of_scope", False, out_of_scope_reason
    reason = opening.reason
    state = "unknown" if _opening_evidence_unknown(reason) else "unsupported"
    return state, False, reason


def _fold_metric_fact(fold: Any) -> tuple[str, bool, str | None]:
    if fold.eligible:
        return "eligible", fold.bet, None
    reason = fold.reason
    state = "unknown" if reason in FOLD_UNKNOWN_REASONS else "unsupported"
    return state, False, reason


def _ledger_metric_fact(metric: str, opening: Any, fold: Any, responses: Mapping[str, Any]) -> tuple[str, bool, str | None]:
    if metric in {
        "bet_draw_advantage", "bet_draw_disadvantage", "bet_equal_draw", "bet_pat_vs_draw"
    }:
        return _opening_metric_fact(metric, opening)
    if metric == "fold_vs_pat":
        return _fold_metric_fact(fold)
    result = responses[metric]
    if result.eligible:
        return "eligible", result.numerator, None
    reason = result.reason
    state = "unknown" if str(reason or "").startswith("unknown_") else "unsupported"
    return state, False, reason


def _opponent_evidence(context: Any) -> dict[str, Any]:
    """Expose validated counts alongside the original evidence for audit."""
    raw_active = getattr(context, "active_opponents", ()) or ()
    active_values = (raw_active,) if isinstance(raw_active, str) else tuple(raw_active)
    active = tuple(sorted(str(player) for player in active_values))
    count_rows = tuple(getattr(context, "opponent_cards_drawn", ()) or ())
    round_rows = tuple(getattr(context, "opponent_draw_rounds", ()) or ())
    source_rows = tuple(getattr(context, "draw_observations", ()) or ())
    observed = {str(player) for player, _count in count_rows} | {str(player) for player, _round in round_rows}
    identities = sorted(set(active) | observed)
    details = []
    statuses = []
    for opponent_id in identities:
        counts = [count for player, count in count_rows if str(player) == opponent_id]
        rounds = [draw_round for player, draw_round in round_rows if str(player) == opponent_id]
        evidence = resolve_opponent_draw(context, opponent_id)
        count = evidence.count
        draw_round = evidence.draw_number if count is not None else None
        statuses.append({
            "opponent_id": opponent_id,
            "state": str(evidence.state),
            "reason": evidence.reason,
            "source_action_no": evidence.source_action_no,
            "source_observations": [
                {
                    "draw_number": row.draw_number,
                    "source_action_no": row.source_action_no,
                    "explicit_pat": row.explicit_pat,
                    "cards_drawn": row.cards_drawn,
                    "reported_num_discarded": row.reported_num_discarded,
                }
                for row in source_rows if str(row.player_id) == opponent_id
            ],
        })
        details.append({
            "opponent_id": opponent_id,
            "active": opponent_id in active,
            "count": count,
            "draw_number": draw_round,
            "count_evidence": counts,
            "round_evidence": rounds,
            "ambiguous": str(evidence.state) == "ambiguous" or len(counts) > 1 or len(rounds) > 1,
        })

    sole_opponent = active[0] if len(active) == 1 else None
    sole_detail = next((detail for detail in details if detail["opponent_id"] == sole_opponent), None)
    return {
        "active_opponents": list(active),
        "opponent_id": sole_opponent,
        "opponent_count": sole_detail["count"] if sole_detail is not None else None,
        "opponent_draw_number": sole_detail["draw_number"] if sole_detail is not None else None,
        "opponent_evidence_ambiguous": any(detail["ambiguous"] for detail in details),
        "opponent_evidence": details,
        "opponent_evidence_status": statuses,
    }


def _context_reference(
    context: Any, variant: str, draw_number: int, action_type: str, *, opponent_id: str | None = None,
) -> DrawDecisionReference | None:
    return make_draw_reference(
        database_hand_id=getattr(context, "database_hand_id", None),
        site_name=getattr(context, "site_name", None),
        site_hand_id=getattr(context, "hand_id", None),
        variant=variant, player_id=getattr(context, "player_id", None), draw_number=draw_number,
        street=getattr(context, "street", None),
        street_action_index=getattr(context, "street_action_index", None),
        action_no=getattr(context, "action_no", None), action_type=action_type,
        source_identity=getattr(context, "source_identity", None), opponent_id=opponent_id,
    )


def _decision_ledger_rows(
    decisions: list[tuple[Any, str]], variant: str, rule_version: str, draw_number: int
) -> list[dict[str, Any]]:
    """Expose one auditable record per decision and metric, without opponent fanout."""
    rows: list[dict[str, Any]] = []
    for context, action_type in decisions:
        opening = classify_heads_up_draw_bet(context, action_type)
        fold = fold_vs_pat(context, action_type)
        response_results = {
            "raise_pat_vs_draw": classify_raise_pat_vs_draw(context, action_type),
            "check_raise_draw_disadvantage": classify_check_raise_draw_disadvantage(context, action_type),
        }
        opponents = _opponent_evidence(context)
        hero_evidence = resolve_hero_draw(context)
        for metric in DRAW_METRICS:
            state, numerator, reason = _ledger_metric_fact(metric, opening, fold, response_results)
            decision_key = getattr(context, "decision_key", None)
            if decision_key is None:
                decision_key = (
                    getattr(context, "hand_id", None),
                    getattr(context, "player_id", None),
                    getattr(context, "street", None),
                    getattr(context, "street_action_index", None),
                    getattr(context, "action_no", None),
                )
            database_hand_id = getattr(context, "database_hand_id", None)
            site_hand_id = getattr(context, "hand_id", None)
            if (
                isinstance(database_hand_id, int)
                and not isinstance(database_hand_id, bool)
                and isinstance(decision_key, (tuple, list))
                and decision_key
            ):
                decision_key = (database_hand_id, *tuple(decision_key)[1:])
            reference = _context_reference(context, variant, draw_number, action_type)
            rows.append({
                "draw_reference": reference.as_dict() if reference else None,
                "decision_id": list(decision_key),
                "hand_id": site_hand_id,
                "site_hand_id": site_hand_id,
                "database_hand_id": database_hand_id,
                "site_name": getattr(context, "site_name", None),
                "player_id": getattr(context, "player_id", None),
                "variant": variant,
                "rule_version": rule_version,
                "draw_number": draw_number,
                "position": getattr(context, "position", None),
                "metric": metric,
                "action_no": getattr(context, "action_no", None),
                "street": getattr(context, "street", None),
                "cards_drawn": hero_evidence.count,
                "hero_draw_state": str(hero_evidence.state),
                "hero_draw_reason": hero_evidence.reason,
                "hero_draw_source_action_no": hero_evidence.source_action_no,
                "facing_player": getattr(context, "facing_player", None),
                **opponents,
                "facing_action": getattr(context, "facing_action", None),
                "can_bet": getattr(context, "can_bet", None),
                "can_raise": getattr(context, "can_raise", None),
                "eligibility_reason": getattr(context, "eligibility_reason", None),
                "rule_provenance": getattr(context, "rule_provenance", None),
                "fixed_limit_facts": getattr(context, "fixed_limit_facts", None),
                "action_type": action_type,
                "state": state,
                "numerator": numerator,
                "reason": reason,
            })
    return rows


def _selected_database_hand_id(hand: Any, hand_id: int, *, required: bool) -> int | None:
    selected = getattr(hand, "handid_selected", None)
    valid = isinstance(selected, int) and not isinstance(selected, bool)
    if required and (not valid or selected != hand_id):
        raise _DecisionIdentityError("loaded_hand_key_mismatch")
    if valid:
        return selected
    return hand_id if isinstance(hand_id, int) and not isinstance(hand_id, bool) else None


def _unreconciled_decision_rows(
    hand_id: int, selected: Mapping[int, set[tuple[str, int]]] | None, reason: str
) -> list[dict[str, Any]]:
    return [
        {"database_hand_id": hand_id, "player_id": player, "action_no": action_no, "reason": reason}
        for player, action_no in sorted((selected or {}).get(hand_id, ()))
    ]


def _matches_draw_number(number: int, value: Any) -> bool:
    """Apply a draw-round filter to a reconstructed betting decision."""
    if value is None:
        return True
    if isinstance(value, Mapping):
        if set(value) == {"is_null"}:
            return not value["is_null"]
        low, high = value.get("min"), value.get("max")
    elif isinstance(value, (tuple, list)) and len(value) == 2:
        low, high = value
    else:
        raise ValueError("A draw number filter needs [low, high] or {min, max}")
    return (low is None or number >= Decimal(str(low))) and (high is None or number <= Decimal(str(high)))


def _matches_draw_evidence(context: Any, filters: Mapping[str, Any]) -> bool:
    """Match the actor's proven draw in the strict prefix of this betting decision."""
    if not _matches_draw_number(context.draw_number, filters.get("draw_number")):
        return False
    if "cards_drawn" not in filters and "draw_count_known" not in filters:
        return True
    evidence = resolve_hero_draw(context)
    known = evidence.count is not None
    known_filter = filters.get("draw_count_known")
    if isinstance(known_filter, Mapping) and set(known_filter) == {"is_null"}:
        if known_filter["is_null"]:
            return False
    elif known_filter is not None and known != bool(known_filter):
        return False
    return _matches_draw_count(evidence.count, filters.get("cards_drawn"))


def _matches_draw_count(count: int | None, count_filter: Any) -> bool:
    known = count is not None
    if isinstance(count_filter, Mapping) and set(count_filter) == {"is_null"}:
        return (not known) == bool(count_filter["is_null"])
    if count_filter is None:
        return True
    if isinstance(count_filter, (tuple, list)) and list(count_filter) == [None, None]:
        return True
    if isinstance(count_filter, Mapping) and count_filter.get("min") is None and count_filter.get("max") is None:
        return True
    return count is not None and _matches_draw_number(count, count_filter)


def _filter_draw_evidence(decisions: list[tuple[Any, str]], filters: Mapping[str, Any]) -> list[tuple[Any, str]]:
    if not filters:
        return decisions
    return [(context, action) for context, action in decisions if _matches_draw_evidence(context, filters)]


def _select_hand_decisions(
    decisions: list[tuple[Any, str]], selected: Mapping[int, set[tuple[str, int]]] | None, hand_id: int,
) -> list[tuple[Any, str]]:
    if selected is None:
        return decisions
    allowed = selected.get(hand_id, set())
    return [
        (context, action_type) for context, action_type in decisions
        if (context.player_id, context.action_no) in allowed
    ]


def _draw_coverage_report(
    coverage: Counter[str], rule_versions: set[str], unreconciled: list[dict[str, Any]],
) -> dict[str, Any]:
    report: dict[str, Any] = dict(coverage)
    report["rule_versions"] = sorted(rule_versions)
    if unreconciled:
        report["unreconciled_decisions"] = unreconciled
    return report


def _collect_draw_decisions(
    hands: Mapping[int, Any],
    rule_profile_for_hand: Callable[[Any], Any | None] | None,
    selected_decisions: Mapping[int, set[tuple[str, int]]] | None,
    draw_filters: Mapping[str, Any] | None = None,
    *,
    transition_data: Any | None = None,
) -> tuple[list[tuple[Any, str]], Counter[str], Counter[str], dict[str, Any]]:
    decisions: list[tuple[Any, str]] = []
    excluded: Counter[str] = Counter()
    invalid_exchange_counts: Counter[str] = Counter()
    coverage: Counter[str] = Counter()
    rule_versions: set[str] = set()
    unreconciled: list[dict[str, Any]] = []

    for hand_id, hand in hands.items():
        if hand is None:
            excluded["hand_unavailable"] += 1
            continue
        coverage["loaded_hands"] += 1
        gametype = getattr(hand, "gametype", {}) or {}
        if str(gametype.get("base") or "").lower() != "draw":
            excluded["not_draw_game"] += 1
            continue
        coverage["draw_hands"] += 1
        profile = rule_profile_for_hand(hand) if rule_profile_for_hand is not None else None
        if profile is None:
            coverage["hands_without_rule_profile"] += 1
        else:
            coverage["hands_with_rule_profile"] += 1
            rule_versions.add(profile.version)
        try:
            selected_hand_id = _selected_database_hand_id(hand, hand_id, required=selected_decisions is not None)
            invalid_actions: set[int] = set()
            situations: list[Any] = []
            hand_decisions, had_rows, invalid_counts = _hand_decisions(
                hand, profile, database_hand_id=selected_hand_id,
                require_persisted_identity=selected_decisions is not None,
                invalid_actions_out=invalid_actions,
                situations_out=situations if transition_data is not None else None,
            )
        except _DecisionIdentityError as exc:
            excluded["decision_identity_unreconciled"] += 1
            rejected = _unreconciled_decision_rows(hand_id, selected_decisions, str(exc))
            coverage["unreconciled_selected_actions"] += len(rejected)
            unreconciled.extend(rejected)
            continue
        except (AttributeError, KeyError, TypeError, ValueError, ArithmeticError):
            excluded["reconstruction_failed"] += 1
            continue
        if not had_rows:
            excluded["no_action_context"] += 1
            continue
        hand_decisions = _select_hand_decisions(hand_decisions, selected_decisions, hand_id)
        hand_decisions = _exclude_invalid_actions(
            hand_id, hand_decisions, invalid_actions, excluded, coverage, unreconciled,
            selected_decisions.get(hand_id, set()) if selected_decisions is not None else None,
            getattr(hand, "_persisted_action_identities", ()),
        )
        hand_decisions = _filter_draw_evidence(hand_decisions, draw_filters or {})
        if transition_data is not None:
            metadata = (selected_hand_id, str(gametype.get("category") or ""), profile.version if profile is not None else "UNKNOWN")
            ledger, errors = _transition_report(
                hand_id, hand, hand_decisions, metadata, selected_decisions, draw_filters or {},
                grouped=transition_data[2], invalid_actions=invalid_actions,
                situations=situations,
            )
            transition_data[0].extend(ledger)
            transition_data[1].extend(errors)
        coverage["decision_contexts"] += len(hand_decisions)
        decisions.extend(hand_decisions)
        invalid_exchange_counts.update(invalid_counts)
    return decisions, excluded, invalid_exchange_counts, _draw_coverage_report(coverage, rule_versions, unreconciled)


def _matrix_generation_row(
    decisions: list[tuple[Any, str]], variant: str, rule_version: str, draw_number: int,
    position: int | None, min_sample: int = 1,
) -> dict[str, Any]:
    comparisons: list[DecisionComparison] = []
    pairwise_counts = Counter({outcome.value: 0 for outcome in PairOutcome})
    pairwise_details: list[dict[str, Any]] = []
    opening_details: list[dict[str, Any]] = []
    opening_counts: dict[str, Counter[str]] = {}
    opening_exclusions: Counter[str] = Counter()
    for context, _action_type in decisions:
        if _action_type not in DRAW_BETTING_ACTIONS:
            continue
        evidence = _opponent_evidence(context)
        validated_counts = {row["opponent_id"]: row["count"] for row in evidence["opponent_evidence"]}
        opponent_counts = {
            opponent: validated_counts.get(opponent) for opponent in evidence["active_opponents"]
        }
        hero_count = resolve_hero_draw(context).count
        database_hand_id = getattr(context, "database_hand_id", None)
        site_hand_id = getattr(context, "hand_id", None)
        decision_id = (
            database_hand_id if isinstance(database_hand_id, int) and not isinstance(database_hand_id, bool)
            else site_hand_id,
            context.player_id,
            context.street,
            context.street_action_index,
            context.action_no,
            draw_number,
        )
        comparison = DecisionComparison(decision_id, hero_count, opponent_counts, variant=variant)
        comparisons.append(comparison)
        if len(opponent_counts) >= 2:
            opening = classify_multiway_opening(context, _action_type)
            if opening.outcome is not None:
                counts = opening_counts.setdefault(opening.outcome.value, Counter())
                counts[opening.state] += 1
                if opening.state == "eligible":
                    counts["numerator"] += int(opening.bet is True)
                    counts["denominator"] += 1
            else:
                opening_exclusions[opening.state] += 1
            reference = _context_reference(context, variant, draw_number, _action_type)
            opening_details.append({
                "draw_reference": reference.as_dict() if reference else None,
                "decision_id": list(decision_id), "player_id": context.player_id,
                "action_type": _action_type, "hero_count": hero_count,
                "opponent_counts": opponent_counts, "state": opening.state,
                "outcome": opening.outcome.value if opening.outcome else None,
                "bet": opening.bet, "reason": opening.reason,
            })
        cells = pairwise_matrix_cells(hero_count, opponent_counts, variant)
        pairwise_counts.update(cell.outcome.value for cell in cells)
        pairwise_details.extend({
            "draw_reference": reference.as_dict() if reference else None,
            "variant": variant,
            "action_type": _action_type,
            "decision_id": list(decision_id),
            "hand_id": site_hand_id,
            "site_hand_id": site_hand_id,
            "database_hand_id": database_hand_id,
            "site_name": getattr(context, "site_name", None),
            "player_id": context.player_id,
            "position": position,
            "draw_number": draw_number,
            "opponent_id": cell.opponent_id,
            "hero_count": cell.hero_count,
            "opponent_count": cell.opponent_count,
            "outcome": cell.outcome.value,
        } for cell in cells
          for reference in [_context_reference(context, variant, draw_number, _action_type,
                                               opponent_id=cell.opponent_id)])
    multiway = summarize_decisions(comparisons)
    opening_rates = {}
    for outcome, counts in sorted(opening_counts.items()):
        estimate = estimate_draw_rate({
            "numerator": counts["numerator"], "denominator": counts["denominator"],
            "unknown": counts["unknown"], "unsupported": counts["unsupported"],
        }, min_sample=min_sample)
        opening_rates[outcome] = {
            "numerator": estimate.numerator, "denominator": estimate.denominator,
            "unknown": estimate.unknown, "unsupported": estimate.unsupported,
            "state": estimate.state, "rate": estimate.rate,
        }
    return {
        "variant": variant,
        "rule_version": rule_version,
        "draw_number": draw_number,
        "position": position,
        "decision_count": len(comparisons),
        "multiway_counts": {outcome.value: count for outcome, count in multiway.items()},
        "pairwise_cell_counts": dict(pairwise_counts),
        "pairwise_cell_count": sum(pairwise_counts.values()),
        "pairwise_cells": pairwise_details,
        "multiway_opening_rates": opening_rates,
        "multiway_opening_exclusions": dict(opening_exclusions),
        "multiway_opening_decisions": opening_details,
    }


def _transition_report(
    hand_key: int, hand: Any, decisions: list[tuple[Any, str]],
    metadata: tuple[int | None, str, str], selected_decisions: Mapping[int, set[tuple[str, int]]] | None,
    draw_filters: Mapping[str, Any], *, grouped: dict[tuple[str, str], list[Any]],
    invalid_actions: set[int] | None = None,
    situations: Any = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Collect transitions while the selected hand is already loaded."""
    selected_id, variant, version = metadata
    selected = [context for context, _ in decisions if context.database_hand_id == selected_id]
    ledger: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    # _hand_decisions has already prepared this hand's stats. Reuse them for
    # the transition report instead of rebuilding all derived rows again.
    stats = getattr(hand, "stats", None)
    if stats is None:
        return ledger, errors
    players = stats.getHandsPlayers()
    actions = stats.getHandsActions()
    events, positions = transition_inputs(hand, players, actions, situations=situations)
    try:
        transitions = classify_draw_transitions(variant, events, positions)
    except ValueError as exc:
        errors.append({"database_hand_id": selected_id, "reason": str(exc)})
        return ledger, errors
    selected_rounds = {(c.player_id, c.draw_number) for c in selected}
    allowed = selected_decisions.get(hand_key, set()) if selected_decisions is not None else None
    identities = persisted_identities(hand)
    actions_by_no = {action["actionNo"]: action for action in actions.values()}
    pressures = _pressure_by_action(events) if invalid_actions else {}
    invalid_draws = {
        (event.player_id, event.street)
        for event in events
        if invalid_actions and event.action_no in invalid_actions
        and event.action_type in {"stands pat", "discards"}
    }
    for row in transitions:
        if invalid_actions and row.source_action_no in invalid_actions:
            continue
        source_selected = allowed is None or (row.player_id, row.source_action_no) in allowed
        round_selected = (row.player_id, row.draw_number) in selected_rounds
        admitted = source_selected or (row.kind == "break_pat" and round_selected)
        if not admitted:
            continue
        pressure_ids = {
            number for pressure in row.pressure_exposures
            for number in (pressure.aggression_action_no, pressure.response_action_no)
        }
        facing_pressure = pressures.get(row.source_action_no) if row.kind == "call_then_pat" else None
        if facing_pressure is not None:
            pressure_ids.add(facing_pressure.aggression_action_no)
        draw_keys = {(row.player_id, row.draw_number), (row.player_id, row.draw_number + 1)}
        if row.bettor:
            draw_keys.add((row.bettor, row.draw_number + 1))
        if invalid_actions and (
            row.next_action_no in invalid_actions or row.evidence.bettor_final_action_no in invalid_actions
            or pressure_ids & invalid_actions or draw_keys & invalid_draws
        ):
            errors.append({"database_hand_id": selected_id, "source_action_no": row.source_action_no,
                           "reason": "action_sequence_mismatch"})
            continue
        context = SimpleNamespace(
            hand_id=getattr(hand, "handid", None), player_id=row.player_id, variant=variant,
            draw_number=row.draw_number, cards_drawn=row.previous_count, action_no=row.source_action_no,
        )
        if draw_filters and not _matches_draw_evidence(context, draw_filters):
            continue
        grouped.setdefault((variant, version), []).append(row)
        source = actions_by_no.get(row.source_action_no, {})
        local_index = source.get("streetActionNo")
        reference = make_draw_reference(
            database_hand_id=selected_id, site_name=getattr(hand, "sitename", None),
            site_hand_id=getattr(hand, "handid", None), variant=variant, player_id=row.player_id,
            draw_number=row.draw_number, street=source.get("street"),
            street_action_index=local_index - 1
            if isinstance(local_index, int) and not isinstance(local_index, bool) and local_index > 0
            else None,
            action_no=row.source_action_no, action_type=source.get("actionType"),
            source_identity=identities.get(row.source_action_no), transition_kind=row.kind,
        )
        ledger.append({
            "draw_reference": reference.as_dict() if reference else None,
            "database_hand_id": _selected_database_hand_id(hand, hand_key, required=False),
            "site_hand_id": getattr(hand, "handid", None),
            "variant": variant, "rule_version": version, **row.as_dict(),
        })
    return ledger, errors


def _transition_breakdown(ledger: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Separate the caller's prior draw and the bettor's final draw and action."""
    groups: dict[tuple[Any, ...], Counter[str]] = {}
    for row in ledger:
        if row["kind"] != "call_then_pat":
            continue
        key = (
            row["variant"], row["rule_version"], row["draw_number"], row["facing_kind"],
            row["previous_count"], row["bettor_next_count"], row["bettor_final_action"],
        )
        counts = groups.setdefault(key, Counter())
        counts["decisions"] += 1
        counts["numerator"] += int(row["outcome"] == "pat")
        counts["denominator"] += int(row["outcome"] in {"pat", "break"})
        counts["unknown"] += int(row["outcome"] in {"unknown", "unknown_position"})
        counts["excluded"] += int(row["outcome"] not in {"pat", "break", "unknown", "unknown_position"})
    fields = ("variant", "rule_version", "draw_number", "facing_kind", "previous_count", "bettor_next_count",
              "bettor_final_action")
    return [
        {**dict(zip(fields, key, strict=True)), **{name: counts[name] for name in
         ("decisions", "numerator", "denominator", "unknown", "excluded")}}
        for key, counts in sorted(groups.items(), key=lambda item: tuple(str(value) for value in item[0]))
    ]


def _transition_metric_name(metric: str, facing_kind: str) -> str:
    if metric == "call_then_pat":
        return f"call_then_pat_facing_{facing_kind}"
    return metric


def _transition_research_rows(
    ledger: list[dict[str, Any]], summaries: list[dict[str, Any]], min_sample: int,
) -> tuple[list[DrawResearchRate], list[dict[str, Any]]]:
    """Project transition evidence into the existing Research rate and drill-down views.

    One PAT contributes once to each applicable metric. A call facing a bet
    and a call facing a raise are separate populations.
    """
    rates = [
        DrawResearchRate.from_counts(
            row["variant"], row["rule_version"], row["draw_number"],
            _transition_metric_name(row["metric"], row["facing_kind"]),
            {
                "numerator": row["numerator"], "denominator": row["denominator"], "unknown": row["unknown"],
                "unsupported": row["folds"] + row["terminal"] + row["excluded"],
            },
            min_sample,
        )
        for row in summaries
    ]
    details: list[dict[str, Any]] = []
    for row in ledger:
        metrics = (
            ["break_pat"] + (["break_pat_vs_raise"] if row["pressure_exposures"] else [])
            if row["kind"] == "break_pat"
            else ["call_then_pat"]
        )
        for metric in metrics:
            name = _transition_metric_name(metric, row.get("facing_kind") or "unknown")
            outcome = row["outcome"]
            eligible = outcome in {"pat", "break"}
            state = "eligible" if eligible else (
                "unknown" if outcome in {"unknown", "unknown_position"} else "unsupported"
            )
            details.append({
                "draw_reference": row.get("draw_reference"),
                "hand_id": row["site_hand_id"],
                "database_hand_id": row["database_hand_id"],
                "decision_id": [row["database_hand_id"], row["player_id"], row["draw_number"], row["source_action_no"]],
                "variant": row["variant"], "rule_version": row["rule_version"],
                "draw_number": row["draw_number"], "metric": name, "player_id": row["player_id"],
                "action_type": "stands pat" if row["kind"] == "break_pat" else "calls",
                "cards_drawn": row["previous_count"], "facing_player": row["bettor"],
                "opponent_count": row["bettor_next_count"],
                "street": row["draw_reference"]["street"] if row.get("draw_reference") else row["draw_number"],
                "state": state, "numerator": (outcome == ("pat" if metric == "call_then_pat" else "break")) if eligible else None,
                "reason": row["reason"] or (None if eligible else outcome),
                "transition_kind": row["kind"], "outcome": row["outcome"], "next_action_no": row["next_action_no"],
                "next_count": row["next_count"], "pressure_exposures": row["pressure_exposures"],
                "facing_kind": row["facing_kind"],
                "bettor_final_action": row.get("bettor_final_action"),
                "bettor_final_action_no": row.get("bettor_final_action_no"),
            })
    return rates, details


def analyze_draw_advantage_hands(
    hands: Mapping[int, Any],
    *,
    filters: Mapping[str, Any] | None = None,
    rule_profile_for_hand: Callable[[Any], Any | None] | None = None,
    selected_decisions: Mapping[int, set[tuple[str, int]]] | None = None,
    min_sample: int = 1,
) -> DrawAdvantageResearchReport:
    """Analyze reconstructed hand objects, retaining a row for every unknown.

    ``selected_decisions`` optionally narrows each reconstructed hand to exact
    `(player, actionNo)` identities. Its other action rows remain in context.
    ``rule_profile_for_hand`` must return only a profile backed by a known room
    and rule version. ``None`` intentionally yields UNKNOWN legal opportunities.
    The function is useful to direct callers and is also the pure core of the
    database-backed Research adapter.
    """
    if min_sample < 0:
        raise ValueError("min_sample must be non-negative")

    draw_filters = {key: value for key, value in (filters or {}).items() if key in _DRAW_EVIDENCE_FILTERS and value is not None}
    transition_data: Any = ([], [], {})
    decisions, excluded, invalid_exchange_counts, base_coverage = _collect_draw_decisions(
        hands, rule_profile_for_hand, selected_decisions, draw_filters, transition_data=transition_data,
    )

    versions_by_generation: dict[tuple[str, str, int], list[tuple[Any, str]]] = {}
    for decision, action_type in decisions:
        generation = (str(decision.variant), str(decision.rule_version), int(decision.draw_number))
        versions_by_generation.setdefault(generation, []).append((decision, action_type))

    rate_rows: list[DrawResearchRate] = []
    decision_ledger: list[dict[str, Any]] = []
    matrix_rows: list[dict[str, Any]] = []
    for (variant, rule_version, draw_number), generation_decisions in sorted(versions_by_generation.items()):
        opening = summarize_heads_up_draw_decisions(generation_decisions).get(variant, {})
        response = summarize_draw_raise_responses(generation_decisions).get(variant, {}).get(
            rule_version, {}
        )
        for metric in DRAW_METRICS:
            counts = opening.get(metric) or response.get(metric) or {
                "numerator": 0, "denominator": 0, "unknown": 0, "unsupported": 0
            }
            rate_rows.append(
                DrawResearchRate.from_counts(variant, rule_version, draw_number, metric, counts, min_sample)
            )
        decision_ledger.extend(
            _decision_ledger_rows(generation_decisions, variant, rule_version, draw_number)
        )
        decisions_by_position: dict[int | None, list[tuple[Any, str]]] = {}
        for context, action_type in generation_decisions:
            if action_type not in DRAW_BETTING_ACTIONS:
                continue
            decisions_by_position.setdefault(context.position, []).append((context, action_type))
        for position, position_decisions in sorted(
            decisions_by_position.items(), key=lambda item: (item[0] is not None, item[0] or 0)
        ):
            matrix_rows.append(
                _matrix_generation_row(
                    position_decisions, variant, rule_version, draw_number, position, min_sample
                )
            )
    transition_ledger, transition_errors, transition_groups = transition_data
    transition_rates = [
        {"variant": variant, "rule_version": version, **row}
        for (variant, version), rows in sorted(transition_groups.items())
        for row in summarize_draw_transitions(rows)
    ]
    _transition_rate_rows, transition_details = _transition_research_rows(
        transition_ledger, transition_rates, min_sample,
    )
    rates = tuple(rate_rows)
    known = sum(rate.denominator for rate in rates if rate.metric == "bet_draw_advantage")
    unknown = sum(rate.unknown for rate in rates if rate.metric == "bet_draw_advantage")
    unsupported = sum(rate.unsupported for rate in rates if rate.metric == "bet_draw_advantage")
    return DrawAdvantageResearchReport(
        filters=dict(filters or {}),
        min_sample=max(1, min_sample),
        rates=rates,
        coverage={
            "candidate_hands": len(hands),
            **base_coverage,
            "opening_advantage_known": known,
            "opening_advantage_unknown": unknown,
            "opening_advantage_unsupported": unsupported,
            "invalid_exchange_counts": dict(sorted(invalid_exchange_counts.items())),
            "exclusions": dict(sorted(excluded.items())),
            "transition_unreconciled_hands": transition_errors,
        },
        decision_ledger=tuple(decision_ledger),
        draw_matrix=tuple(matrix_rows),
        transition_ledger=tuple(transition_ledger),
        transition_rates=tuple(transition_rates),
        transition_breakdown=tuple(_transition_breakdown(transition_ledger)),
        transition_details=tuple(transition_details),
    )


def run_draw_advantage_research(
    db: Any,
    filters: Mapping[str, Any],
    *,
    rule_profile_for_hand: Callable[[Any], Any | None] | None = None,
    load_hand: Callable[[int], Any] | None = None,
    min_sample: int = 1,
) -> DrawAdvantageResearchReport:
    """Run the Research analysis over hands selected by Analytics filters.

    Candidate decisions come from the shared query compiler. Each selected hand
    is reconstructed with its complete persisted action history, then only the
    selected `(player, actionNo)` decisions enter the Research denominators.
    Full history remains available to each classifier for same-hand context.
    """
    effective_filters = dict(filters)
    if "game" not in effective_filters:
        effective_filters["game"] = DRAW_GAME_CATEGORIES
    # These analytics fields belong to exchange actions. Research measures
    # betting decisions, so apply them to the reconstructed strict prefix.
    action_filters = {key: value for key, value in effective_filters.items() if key not in _DRAW_EVIDENCE_FILTERS}
    selected_ids = run_decision_ids(db, Query(metric="opportunities", filters=action_filters))
    selected_decisions: dict[int, set[tuple[str, int]]] = {}
    for hand_id, player_name, action_no in selected_ids:
        selected_decisions.setdefault(hand_id, set()).add((player_name, action_no))
    candidate_ids = sorted(selected_decisions)
    loader = load_hand or _default_hand_loader(db, tuple(candidate_ids))
    effective_profile_for_hand = rule_profile_for_hand
    if effective_profile_for_hand is None:
        from .fixed_limit_profiles import resolve_fixed_limit_profile

        effective_profile_for_hand = resolve_fixed_limit_profile
    hands = _LoadedHands(tuple(candidate_ids), loader)
    report = analyze_draw_advantage_hands(
        hands,
        filters=effective_filters,
        rule_profile_for_hand=effective_profile_for_hand,
        selected_decisions=selected_decisions,
        min_sample=min_sample,
    )
    coverage = dict(report.coverage)
    coverage["selected_action_ids"] = len(selected_ids)
    coverage["selected_hands"] = len(candidate_ids)
    from .research_draw_batch import BatchHandLoader

    if isinstance(loader, BatchHandLoader) and loader.fallback_counts:
        coverage["batch_read_fallbacks"] = [
            {"operation": operation, "reason": reason, "count": count}
            for (operation, reason), count in sorted(loader.fallback_counts.items())
        ]
    return DrawAdvantageResearchReport(
        filters=report.filters,
        min_sample=report.min_sample,
        rates=report.rates,
        coverage=coverage,
        decision_ledger=report.decision_ledger,
        draw_matrix=report.draw_matrix,
        transition_ledger=report.transition_ledger,
        transition_rates=report.transition_rates,
        transition_breakdown=report.transition_breakdown,
        transition_details=report.transition_details,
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
