"""Separate observed exchanges from explicitly evidenced draw choices.

Current normalized hand histories record exchange outcomes, not player intent.
Callers may supply source-specific, verified evidence separately. A bare stand
pat, a preselection, or a timeout elsewhere in the hand cannot establish a
voluntary choice or an automatic draw. No historical rows are backfilled.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from .draw_advantage_matrix import MAX_EXCHANGE_BY_VARIANT
from .player_situations import DrawObservation

VOLUNTARY_PAT_VERSION = "voluntary-pat-v1"
VOLUNTARY_PAT_LABELS = {
    "en": "Voluntary stand pat",
    "fr": "Rester volontairement",
}
_SINGLE_DRAW_VARIANTS = frozenset({"27_1draw", "a5_1draw", "fivedraw"})


class ChoiceKind(StrEnum):
    """What a source explicitly establishes about the completed draw."""

    MANUAL = "manual"
    AUTO_PAT = "auto_pat"
    DRAW_TIMEOUT = "draw_timeout"
    PRESELECTION = "preselection"


class ChoiceOrigin(StrEnum):
    VOLUNTARY = "voluntary"
    AUTOMATIC = "automatic"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ChoiceEvidence:
    """A source adapter’s evidence for one completed draw action.

    MANUAL means the source proves the final manual choice, not merely a
    preselection. AUTO_PAT means the source explicitly identifies an automatic
    stand pat. DRAW_TIMEOUT needs an applicable, verified TimeoutPatRule.
    """

    hand_id: int
    player_id: str
    draw_number: int
    source_action_no: int
    kind: ChoiceKind
    source_version: str
    rule_version: str | None = None


@dataclass(frozen=True)
class TimeoutPatRule:
    """Verified source/variant rule for a draw timeout yielding a stand pat."""

    variant: str
    source_version: str
    rule_version: str


@dataclass(frozen=True)
class DrawObservationScope:
    """Observations collected together from one database hand and variant."""

    hand_id: int
    variant: str
    observations: tuple[DrawObservation, ...]
    round_reached: bool | None = None


@dataclass(frozen=True)
class DrawIdentity:
    """Identity and variant of a draw decision."""

    hand_id: int
    player_id: str
    draw_number: int
    variant: str


@dataclass(frozen=True)
class DrawChoice:
    """One draw outcome and its independently established origin."""

    identity: DrawIdentity
    source_action_no: int | None
    cards_drawn: int | None
    origin: ChoiceOrigin
    reason: str | None
    source_version: str | None = None
    rule_version: str | None = None


def _observed_count(observation: DrawObservation, maximum: int) -> int | None:
    if observation.explicit_pat:
        reported = observation.reported_num_discarded
        if reported is not None and (not isinstance(reported, int) or isinstance(reported, bool) or reported != 0):
            return None
        count = observation.cards_drawn
        return 0 if isinstance(count, int) and not isinstance(count, bool) and count == 0 else None
    count = observation.cards_drawn
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= maximum:
        return None
    reported = observation.reported_num_discarded
    if not isinstance(reported, int) or isinstance(reported, bool) or reported != count:
        return None
    return count


def _timeout_origin(
    evidence: ChoiceEvidence, count: int, variant: str, rules: Iterable[TimeoutPatRule]
) -> tuple[ChoiceOrigin, str | None]:
    if count != 0:
        return ChoiceOrigin.UNKNOWN, "contradictory_origin"
    rule = TimeoutPatRule(variant, evidence.source_version, evidence.rule_version or "")
    if rule.rule_version.strip() and rule in rules:
        return ChoiceOrigin.AUTOMATIC, None
    return ChoiceOrigin.UNKNOWN, "unverified_timeout_rule"


def _origin_for_evidence(
    evidence: ChoiceEvidence, count: int, variant: str, rules: Iterable[TimeoutPatRule]
) -> tuple[ChoiceOrigin, str | None]:
    if not isinstance(evidence.source_version, str) or not evidence.source_version.strip():
        return ChoiceOrigin.UNKNOWN, "unversioned_source"
    if evidence.kind == ChoiceKind.MANUAL:
        return ChoiceOrigin.VOLUNTARY, None
    if evidence.kind == ChoiceKind.AUTO_PAT:
        if count == 0:
            return ChoiceOrigin.AUTOMATIC, None
        return ChoiceOrigin.UNKNOWN, "contradictory_origin"
    if evidence.kind == ChoiceKind.DRAW_TIMEOUT:
        return _timeout_origin(evidence, count, variant, rules)
    return ChoiceOrigin.UNKNOWN, "unconfirmed_choice"


def _matching_observation(
    observations: tuple[DrawObservation, ...], player_id: str, draw_number: int
) -> tuple[DrawObservation | None, str | None]:
    matching = [row for row in observations if row.player_id == player_id and row.draw_number == draw_number]
    if len(matching) != 1:
        return None, "missing_observation" if not matching else "duplicate_observation"
    observation = matching[0]
    if not isinstance(observation.draw_number, int) or isinstance(observation.draw_number, bool):
        return None, "invalid_observation"
    action_no = observation.source_action_no
    if isinstance(action_no, bool) or not isinstance(action_no, int) or action_no <= 0:
        return None, "invalid_observation"
    if sum(row.source_action_no == action_no for row in observations) != 1:
        return None, "conflicting_action_identity"
    return observation, None


def _matching_evidence(
    evidence: Iterable[ChoiceEvidence], hand_id: int, player_id: str, draw_number: int, action_no: int
) -> tuple[ChoiceEvidence | None, str | None]:
    sources = [
        row for row in evidence if (row.hand_id, row.player_id, row.draw_number) == (hand_id, player_id, draw_number)
    ]
    if not sources:
        return None, "unknown_origin"
    if len(sources) != 1:
        return None, "conflicting_evidence"
    source = sources[0]
    identifiers = (source.hand_id, source.draw_number, source.source_action_no)
    if any(not isinstance(value, int) or isinstance(value, bool) for value in identifiers) or source.source_action_no != action_no:
        return None, "conflicting_evidence"
    return source, None


def _scope_error(variant: str, draw_number: int, hand_id: int, observations: DrawObservationScope) -> str | None:
    if any(not isinstance(value, int) or isinstance(value, bool) or value <= 0
           for value in (hand_id, observations.hand_id)):
        return "observation_scope_mismatch"
    if variant not in MAX_EXCHANGE_BY_VARIANT:
        return "unsupported_variant"
    rounds = 1 if variant in _SINGLE_DRAW_VARIANTS else 3
    if isinstance(draw_number, bool) or not isinstance(draw_number, int) or not 1 <= draw_number <= rounds:
        return "unsupported_round"
    if (observations.hand_id, observations.variant) != (hand_id, variant):
        return "observation_scope_mismatch"
    return None


def _unknown_choice(
    identity: DrawIdentity, reason: str | None, action_no: int | None = None, count: int | None = None
) -> DrawChoice:
    return DrawChoice(identity, action_no, count, ChoiceOrigin.UNKNOWN, reason)


def _resolve_observation(
    identity: DrawIdentity,
    observations: DrawObservationScope,
    evidence: Iterable[ChoiceEvidence],
    timeout_rules: Iterable[TimeoutPatRule],
) -> DrawChoice:
    observation, error = _matching_observation(observations.observations, identity.player_id, identity.draw_number)
    if observations.round_reached is False:
        return _unknown_choice(
            identity, "round_not_reached" if error == "missing_observation" else "conflicting_round_reach"
        )
    if error == "missing_observation" and observations.round_reached is None:
        return _unknown_choice(identity, "round_reach_unknown")
    if error or observation is None:
        return _unknown_choice(identity, error)
    if observation.source_action_no is None:
        return _unknown_choice(identity, "invalid_observation")
    count = _observed_count(observation, MAX_EXCHANGE_BY_VARIANT[identity.variant])
    if count is None:
        return _unknown_choice(identity, "invalid_observation", observation.source_action_no)
    source, error = _matching_evidence(
        evidence, identity.hand_id, identity.player_id, identity.draw_number, observation.source_action_no
    )
    if error or source is None:
        return _unknown_choice(identity, error, observation.source_action_no, count)
    origin, reason = _origin_for_evidence(source, count, identity.variant, timeout_rules)
    return DrawChoice(
        identity, observation.source_action_no, count, origin, reason, source.source_version, source.rule_version
    )


def resolve_draw_choice(
    *,
    hand_id: int,
    player_id: str,
    draw_number: int,
    variant: str,
    observations: DrawObservationScope,
    evidence: Iterable[ChoiceEvidence],
    timeout_rules: Iterable[TimeoutPatRule] = (),
) -> DrawChoice:
    """Resolve intent only for a unique matching player, round and action.

    Observed counts survive unknown or contradictory intent. Conflicting
    exchange rows themselves have no observed count.
    """

    identity = DrawIdentity(hand_id, player_id, draw_number, variant)
    error = _scope_error(variant, draw_number, hand_id, observations)
    if error:
        return _unknown_choice(identity, error)
    return _resolve_observation(identity, observations, evidence, timeout_rules)


@dataclass(frozen=True)
class DrawReachCoverage:
    """Choices excluded because the draw was not reached or its reach is unknown."""

    not_reached: int
    reach_unknown: int


@dataclass(frozen=True)
class VoluntaryPatCounts:
    """Versioned voluntary-choice denominator and excluded coverage."""

    numerator: int
    denominator: int
    automatic: int
    unknown: int
    unsupported: int
    reach: DrawReachCoverage = DrawReachCoverage(0, 0)
    version: str = VOLUNTARY_PAT_VERSION

    @property
    def not_reached(self) -> int:
        return self.reach.not_reached

    @property
    def reach_unknown(self) -> int:
        return self.reach.reach_unknown

    @property
    def rate(self) -> float | None:
        return self.numerator / self.denominator if self.denominator else None


def summarize_voluntary_pat(choices: Iterable[DrawChoice]) -> VoluntaryPatCounts:
    """Count one completed choice per hand/player/round within one variant."""
    seen: set[tuple[int, str, int]] = set()
    scope: tuple[str, int] | None = None
    counts: Counter[str] = Counter()
    for choice in choices:
        identity = (choice.identity.hand_id, choice.identity.player_id, choice.identity.draw_number)
        if identity in seen:
            raise ValueError(f"duplicate draw choice: {identity}")
        seen.add(identity)
        current_scope = (choice.identity.variant, choice.identity.draw_number)
        if scope is not None and current_scope != scope:
            raise ValueError("voluntary PAT requires one variant and draw round")
        scope = current_scope
        if choice.origin == ChoiceOrigin.VOLUNTARY and choice.cards_drawn is not None:
            counts["voluntary"] += 1
            counts["pat"] += choice.cards_drawn == 0
        elif choice.origin == ChoiceOrigin.AUTOMATIC:
            counts["automatic"] += 1
        elif choice.reason in {"unsupported_variant", "unsupported_round"}:
            counts["unsupported"] += 1
        elif choice.reason == "round_not_reached":
            counts["not_reached"] += 1
        elif choice.reason == "round_reach_unknown":
            counts["reach_unknown"] += 1
        else:
            counts["unknown"] += 1
    return VoluntaryPatCounts(
        counts["pat"],
        counts["voluntary"],
        counts["automatic"],
        counts["unknown"],
        counts["unsupported"],
        DrawReachCoverage(counts["not_reached"], counts["reach_unknown"]),
    )
