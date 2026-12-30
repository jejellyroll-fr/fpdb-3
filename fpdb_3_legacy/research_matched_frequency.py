"""Post-session frequency comparison over verified preflop decision contexts.

This is an internal comparison API. A provider adapter must validate its wire
format and manifest before constructing reference rows. No strategy is inferred
from observed actions or hidden cards.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal


@dataclass(frozen=True)
class ActionDescriptor:
    kind: str
    amount: Decimal | None = None


@dataclass(frozen=True)
class DecisionContext:  # pylint: disable=too-many-instance-attributes
    """Facts that must agree before one exported decision can be matched."""

    row_ref: str
    manifest_digest: str
    hand_id: int
    action_index: int
    actor: str
    prefix_digest: str
    variant: str
    effective_stack: Decimal
    rake_profile: str
    position: str
    legal_actions: tuple[ActionDescriptor, ...]


@dataclass(frozen=True)
class ObservedDecision:
    context: DecisionContext
    action: ActionDescriptor


@dataclass(frozen=True)
class DecisionRules:
    """Independently verified legal actions and rake for a pre-action context."""

    legal_actions: tuple[ActionDescriptor, ...]
    rake_profile: str


def observed_from_export(
    document: Mapping[str, Any], manifest: Mapping[str, Any], *,
    rules_for: Callable[[Mapping[str, Any]], DecisionRules],
) -> tuple[ObservedDecision, ...]:
    """Read the pinned #1280 export with independently supplied legality facts.

    The rules callback sees only the prefix and current pre-action facts. It
    must refuse unsupported rake or sizing rather than guess legal actions.
    """
    from .research_export_manifest import content_hash  # noqa: PLC0415
    from .research_preflop_opportunities import (  # noqa: PLC0415
        validate_opportunities_document,
        verify_opportunities_manifest,
    )

    validate_opportunities_document(document)
    if not verify_opportunities_manifest(manifest, document):
        raise ValueError("opportunity manifest does not match document")
    digest = str(manifest["content_hash"])
    result = []
    seen: set[tuple[int, int]] = set()
    for decision in document["decisions"]:
        hand_id, index, review = decision["hand_id"], decision["action_index"], decision["review"]
        identity = (hand_id, index)
        if identity in seen or index < 0:
            raise ValueError("duplicate or invalid exported decision")
        seen.add(identity)
        if (review.get("fpdb_hand_id") != hand_id or review.get("game") != "PLO" or review.get("game_type") != "ring"
                or review.get("table_size") != 6 or review.get("selected_decision") != index):
            raise ValueError("unsupported or inconsistent exported decision")
        actions = review.get("actions", [])
        indices = [a["index"] for a in actions]
        if indices != sorted(set(indices)):
            raise ValueError("exported actions are duplicated or out of order")
        selected = [a for a in actions if a.get("index") == index]
        if len(selected) != 1 or not selected[0].get("is_hero") or selected[0].get("seat") != review.get("hero"):
            raise ValueError("exported action does not identify Hero")
        action = selected[0]
        prefix = [a for a in actions if a["index"] < index]
        facts = {
            "game": "PLO4", "position": action["seat"], "prefix": prefix,
            "effective_stack_bb": action["effective_stack_bb"], "pot_before_bb": action["pot_before_bb"],
            "to_call_bb": action["to_call_bb"], "stake_label": review.get("stake_label"),
        }
        rules = rules_for(facts)
        kind = str(action["action"])
        amount = Decimal(str(action["to_bb"])) if kind in {"Raise", "AllIn"} else None
        played = ActionDescriptor(kind, amount)
        if not rules.rake_profile or played not in rules.legal_actions:
            raise ValueError("missing rules or observed action outside verified legal actions")
        row_ref = content_hash({"manifest": digest, "hand": hand_id, "action": index})
        context = DecisionContext(
            row_ref, digest, hand_id, index, str(action["seat"]), content_hash(facts), "PLO4",
            Decimal(str(action["effective_stack_bb"])), rules.rake_profile, str(action["seat"]), rules.legal_actions,
        )
        result.append(ObservedDecision(context, played))
    return tuple(result)


@dataclass(frozen=True)
class FieldDecision:
    hand_id: int
    action_index: int
    public_scope: str
    is_hero: bool
    action: ActionDescriptor


@dataclass(frozen=True)
class FieldFrequency:
    count: int
    opportunities: int
    excluded_hero: int
    excluded_scope: int

    @property
    def rate(self) -> Decimal | None:
        return Decimal(self.count) / self.opportunities if self.opportunities else None


def field_frequency(rows: Iterable[FieldDecision], *, public_scope: str, target: str) -> FieldFrequency:
    """Pool observed decisions on the same public filters, excluding Hero actors.

    No hole cards or strategy estimates are required for the field.
    """
    if not public_scope or not target:
        raise ValueError("public scope and target are required")
    seen: set[tuple[int, int]] = set()
    count = opportunities = excluded_hero = excluded_scope = 0
    for row in rows:
        identity = (row.hand_id, row.action_index)
        if row.action_index < 0 or identity in seen:
            raise ValueError("invalid or duplicate field identity")
        seen.add(identity)
        if row.is_hero:
            excluded_hero += 1
        elif row.public_scope != public_scope:
            excluded_scope += 1
        else:
            opportunities += 1
            count += row.action.kind == target
    return FieldFrequency(count, opportunities, excluded_hero, excluded_scope)


@dataclass(frozen=True)
class ReferenceDecision:
    context: DecisionContext
    generation: str
    compatibility: Literal["exact", "approximate", "unmatched"]
    probabilities: tuple[tuple[ActionDescriptor, Decimal], ...] = ()
    reason: str = ""


@dataclass(frozen=True)
class ComparedDecision:
    observed: ObservedDecision
    probability: Decimal | None
    reason: str = ""


@dataclass(frozen=True)
class MatchedFrequency:
    rows: tuple[ComparedDecision, ...]
    observed_count: int
    matched_count: int
    matched_observed_count: int
    expected_count: Decimal

    @property
    def coverage(self) -> Decimal | None:
        return Decimal(self.matched_count) / len(self.rows) if self.rows else None

    @property
    def exclusions(self) -> dict[str, int]:
        return dict(Counter(row.reason for row in self.rows if row.probability is None))

    def has_sample(self, minimum: int) -> bool:
        if minimum < 0:
            raise ValueError("minimum sample must be non-negative")
        return self.matched_count >= max(1, minimum)

    @property
    def observed_rate(self) -> Decimal | None:
        return Decimal(self.observed_count) / len(self.rows) if self.rows else None

    @property
    def matched_rate(self) -> Decimal | None:
        return Decimal(self.matched_observed_count) / self.matched_count if self.matched_count else None

    @property
    def expected_rate(self) -> Decimal | None:
        return self.expected_count / self.matched_count if self.matched_count else None

    @property
    def delta(self) -> Decimal | None:
        if self.matched_rate is None or self.expected_rate is None:
            return None
        return self.matched_rate - self.expected_rate


def _probability(reference: ReferenceDecision, target: str) -> Decimal | None:
    legal = reference.context.legal_actions
    vector = dict(reference.probabilities)
    if (not legal or len(set(legal)) != len(legal)
            or len(vector) != len(reference.probabilities) or set(vector) != set(legal)):
        return None
    if any(not p.is_finite() or p < 0 or p > 1 for p in vector.values()):
        return None
    if sum(vector.values(), Decimal(0)) != 1:
        return None
    return sum((p for action, p in vector.items() if action.kind == target), Decimal(0))


def _compare_row(row: ObservedDecision, reply: ReferenceDecision | None, generation: str, target: str) -> ComparedDecision:
    if reply is None:
        return ComparedDecision(row, None, "missing_reference")
    if reply.generation != generation:
        return ComparedDecision(row, None, "stale_generation")
    if reply.context != row.context:
        return ComparedDecision(row, None, "incompatible_context")
    if reply.compatibility != "exact":
        return ComparedDecision(row, None, reply.reason or reply.compatibility)
    probability = _probability(reply, target)
    return ComparedDecision(row, probability, "" if probability is not None else "incomplete_strategy")


def _validate_observed_context(ctx: DecisionContext, manifest_digest: str) -> None:
    if not all((ctx.row_ref, ctx.actor, ctx.prefix_digest, ctx.variant, ctx.rake_profile, ctx.position)):
        raise ValueError("invalid observed identity")
    if ctx.manifest_digest != manifest_digest or ctx.action_index < 0:
        raise ValueError("invalid observed identity")
    if not ctx.effective_stack.is_finite() or ctx.effective_stack < 0:
        raise ValueError("invalid observed identity")
    if not ctx.legal_actions or len(set(ctx.legal_actions)) != len(ctx.legal_actions):
        raise ValueError("invalid observed identity")


def compare_matched_frequency(
    observed: Iterable[ObservedDecision], references: Iterable[ReferenceDecision], *,
    manifest_digest: str, generation: str, target: str,
) -> MatchedFrequency:
    """Weight each eligible decision once and compare only exact complete matches.

    Duplicate identities or foreign rows reject the response. A stale generation
    or incompatible context stays visible as an unmatched decision.
    """
    if not manifest_digest or not generation or not target:
        raise ValueError("manifest, generation and target are required")
    source: dict[str, ObservedDecision] = {}
    identities: set[tuple[int, int]] = set()
    for row in observed:
        ctx = row.context
        identity = (ctx.hand_id, ctx.action_index)
        _validate_observed_context(ctx, manifest_digest)
        if ctx.row_ref in source or identity in identities:
            raise ValueError("duplicate observed identity")
        if row.action not in ctx.legal_actions:
            raise ValueError("observed action is not legal")
        source[ctx.row_ref] = row
        identities.add(identity)
    replies: dict[str, ReferenceDecision] = {}
    for reply in references:
        key = reply.context.row_ref
        if key not in source or key in replies:
            raise ValueError("foreign or duplicate reference identity")
        replies[key] = reply

    rows = [_compare_row(row, replies.get(key), generation, target) for key, row in source.items()]
    matched = [row for row in rows if row.probability is not None]
    return MatchedFrequency(
        tuple(rows), sum(row.action.kind == target for row in source.values()), len(matched),
        sum(row.observed.action.kind == target for row in matched),
        sum((row.probability for row in matched if row.probability is not None), Decimal(0)),
    )
