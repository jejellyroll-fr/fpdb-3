"""Read PreflopAdvisor v2 frequency references against a verified FPDB export."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from fpdb_3_legacy.research_matched_frequency import (
    ActionDescriptor,
    DecisionContext,
    DecisionRules,
    ObservedDecision,
    ReferenceDecision,
    _probability,
    observed_from_export,
)


@dataclass(frozen=True)
class AdvisorRake:
    """Independently established rake for the selected cash game."""

    percent: Decimal
    cap: Decimal
    cap_unit: str
    profile: str


MAX_REFERENCE_BYTES = 64 * 1024 * 1024
_EXCLUSIONS = frozenset({
    "not_exact", "generation_unverified", "legal_actions_unavailable", "rake_unverified",
    "action_sizing_unavailable", "frequency_precision_incompatible", "chosen_action_unavailable", "no_node",
})


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate reference JSON key")
        result[key] = value
    return result


def _invalid_constant(_value: str) -> None:
    raise ValueError("non-finite reference JSON number")


def read_advisor_response(path: str | Path) -> Mapping[str, Any]:
    """Read a bounded local response without accepting duplicate JSON keys."""
    with Path(path).open("rb") as stream:
        data = stream.read(MAX_REFERENCE_BYTES + 1)
    if len(data) > MAX_REFERENCE_BYTES:
        raise ValueError("advisor response exceeds the size limit")
    response = json.loads(data, parse_float=Decimal, parse_constant=_invalid_constant, object_pairs_hook=_unique_object)
    if not isinstance(response, dict):
        raise ValueError("invalid advisor response")
    return response


def _decimal(value: Any) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ValueError("invalid numeric reference value")
    try:
        result = Decimal(str(value))
    except InvalidOperation as error:
        raise ValueError("invalid numeric reference value") from error
    if not result.is_finite() or result < 0:
        raise ValueError("invalid numeric reference value")
    return result


def _prefix_matches(prefix: Any, review: Mapping[str, Any], index: int) -> bool:
    """Compare provider raise labels with the independently recorded raise-to size."""
    actions = [a for a in review["actions"] if a["index"] < index]
    if not isinstance(prefix, list) or len(prefix) != len(actions):
        return False
    for pair, action in zip(prefix, actions, strict=True):
        if not isinstance(pair, list) or len(pair) != 2 or pair[0] != action["seat"]:
            return False
        label = pair[1]
        if action["action"] == "Raise":
            match = re.fullmatch(r"Raise([0-9]+(?:\.[0-9]+)?)", label) if isinstance(label, str) else None
            if not match or _decimal(match.group(1)) != _decimal(action.get("to_bb")):
                return False
        elif action["action"] not in {"Fold", "Call", "Check"} or label != action["action"]:
            return False
    return True


def _uniform_stacks_and_blinds(source: Mapping[str, Any], review: Mapping[str, Any]) -> bool:
    """The scalar reference describes a six-seat, equal-stack, half-blind game."""
    blinds, players = review.get("blinds"), review.get("players")
    if not isinstance(blinds, Mapping) or not isinstance(players, list):
        return False
    if _decimal(blinds.get("sb_bb")) != Decimal("0.5"):
        return False
    if _decimal(source.get("sb_bb", "0.5")) != Decimal("0.5"):
        return False
    seats = source.get("seats")
    if not isinstance(seats, list) or not all(isinstance(player, Mapping) for player in players):
        return False
    if [player.get("position") for player in players] != seats:
        return False
    stack = _decimal(source.get("stack_bb"))
    return all(_decimal(player.get("stack_bb")) == stack for player in players)


def _source_matches(source: Any, review: Mapping[str, Any], ctx: DecisionContext, rake: AdvisorRake) -> bool:
    if not isinstance(source, Mapping) or not isinstance(source.get("rake"), Mapping):
        return False
    actual_rake = source["rake"]
    return (
        source.get("game") == "PLO"
        and source.get("seats") == ["UTG", "MP", "CO", "BU", "SB", "BB"]
        and source.get("actor") == ctx.actor
        and _prefix_matches(source.get("prefix"), review, ctx.action_index)
        and _uniform_stacks_and_blinds(source, review)
        and _decimal(source.get("stack_bb")) == _decimal(review.get("effective_stack_bb"))
        and _decimal(source.get("ante_bb")) == _decimal(review.get("ante_bb"))
        and _decimal(actual_rake.get("percent")) == rake.percent
        and _decimal(actual_rake.get("cap")) == rake.cap
        and actual_rake.get("cap_unit") == rake.cap_unit
        and actual_rake.get("profile") == rake.profile == ctx.rake_profile
    )


def _strategy(row: Mapping[str, Any], observed: ObservedDecision) -> tuple[tuple[ActionDescriptor, Decimal], ...]:
    if not all(isinstance(row.get(key), list) and all(isinstance(item, Mapping) for item in row[key])
               for key in ("action_descriptors", "actions")):
        raise ValueError("invalid strategy actions")
    descriptors: dict[str, ActionDescriptor] = {}
    for item in row["action_descriptors"]:
        label, kind, amount = item.get("action"), item.get("kind"), item.get("to_bb")
        if (not isinstance(label, str) or not label or label in descriptors or not isinstance(kind, str)
                or kind not in {"Fold", "Check", "Call", "Raise"}):
            raise ValueError("ambiguous action descriptor")
        if (kind == "Raise") != (amount is not None):
            raise ValueError("ambiguous action sizing")
        descriptor = ActionDescriptor(kind, _decimal(amount) if amount is not None else None)
        if kind == "Raise" and descriptor.amount == 0:
            raise ValueError("invalid raise sizing")
        descriptors[label] = descriptor
    if len(set(descriptors.values())) != len(descriptors) or set(descriptors.values()) != set(observed.context.legal_actions):
        raise ValueError("incompatible legal actions")
    chosen = row.get("chosen_action")
    if not isinstance(chosen, str) or descriptors.get(chosen) != observed.action:
        raise ValueError("incompatible observed action")
    probabilities = []
    for item in row["actions"]:
        if not isinstance(item.get("action"), str) or item["action"] not in descriptors:
            raise ValueError("unknown strategy action")
        probabilities.append((descriptors[item["action"]], _decimal(item.get("probability"))))
    return tuple(probabilities)


def _response_rows(response: Mapping[str, Any], digest: str) -> list[Mapping[str, Any]]:
    if (response.get("schema") != "preflopadvisor.fpdb-frequency-reference"
            or response.get("schema_version") != 2
            or response.get("source_manifest_digest") != digest
            or response.get("weighting") != "one-per-exact-frequency-eligible-observed-decision"):
        raise ValueError("incompatible advisor response or manifest")
    rows = response.get("rows")
    if not isinstance(rows, list) or not all(isinstance(row, Mapping) for row in rows):
        raise ValueError("invalid advisor rows")
    return rows


def _read_reference(
    row: Mapping[str, Any], item: ObservedDecision, review: Mapping[str, Any],
    rake_for: Callable[[DecisionContext], AdvisorRake], generation: str, context_id: str,
) -> ReferenceDecision:
    ctx = item.context
    action_index = row.get("action_index")
    if not isinstance(action_index, int) or isinstance(action_index, bool) or action_index != ctx.action_index:
        raise ValueError("incompatible action index")
    if row.get("generation") not in (None, generation) or row.get("context_id") not in (None, context_id):
        raise ValueError("stale advisor generation or context")
    compatibility = row.get("compatibility")
    if not isinstance(compatibility, str) or compatibility not in {"exact", "approximate", "unmatched"}:
        raise ValueError("invalid compatibility")
    if not isinstance(row.get("frequency_eligible"), bool) or not isinstance(row.get("ev_eligible"), bool):
        raise ValueError("invalid eligibility")
    if row["ev_eligible"] and not row["frequency_eligible"]:
        raise ValueError("inconsistent EV eligibility")
    if not row["frequency_eligible"]:
        reason = row.get("exclusion_reason")
        return ReferenceDecision(ctx, generation, "unmatched",
                                 reason="advisor_" + reason if isinstance(reason, str) and reason in _EXCLUSIONS
                                 else "advisor_ineligible")
    if compatibility != "exact" or row.get("generation") != generation or row.get("context_id") != context_id:
        raise ValueError("unverified eligible reference")
    if not _source_matches(row.get("source_context"), review, ctx, rake_for(ctx)):
        return ReferenceDecision(ctx, generation, "unmatched", reason="incompatible_context")
    reference = ReferenceDecision(ctx, generation, "exact", _strategy(row, item))
    if _probability(reference, "Raise") is None:
        return ReferenceDecision(ctx, generation, "unmatched", reason="incomplete_strategy")
    return reference


def references_from_advisor(
    document: Mapping[str, Any], manifest: Mapping[str, Any], response: Mapping[str, Any], *,
    rules_for: Callable[[Mapping[str, Any]], DecisionRules],
    rake_for: Callable[[DecisionContext], AdvisorRake],
    generation: str, context_id: str,
) -> tuple[tuple[ObservedDecision, ...], tuple[ReferenceDecision, ...]]:
    """Validate a local v2 response against independently established pre-action facts.

    The caller pins the intended publication and context before reading the
    response. Unsupported rows remain unmatched. A foreign or inconsistent
    response is refused as a whole.
    """
    if not generation or not context_id:
        raise ValueError("a pinned generation and context are required")
    observed = observed_from_export(document, manifest, rules_for=rules_for)
    rows = _response_rows(response, manifest["content_hash"])
    expected = {item.context.row_ref: item for item in observed}
    reviews = {(d["hand_id"], d["action_index"]): d["review"] for d in document["decisions"]}
    counts = {"submitted": len(rows), "exact": 0, "approximate": 0, "unmatched": 0,
              "frequency_eligible": 0, "ev_eligible": 0}
    seen: set[str] = set()
    references = []
    for row in rows:
        ref = row.get("row_reference")
        if not isinstance(ref, str) or ref not in expected or ref in seen:
            raise ValueError("duplicate or foreign reference identity")
        seen.add(ref)
        item = expected[ref]
        ctx = item.context
        references.append(_read_reference(row, item, reviews[(ctx.hand_id, ctx.action_index)],
                                          rake_for, generation, context_id))
        counts[row["compatibility"]] += 1
        counts["frequency_eligible"] += row["frequency_eligible"]
        counts["ev_eligible"] += row["ev_eligible"]
    if seen != set(expected) or response.get("counts") != counts:
        raise ValueError("inconsistent advisor counts or missing rows")
    return observed, tuple(references)
