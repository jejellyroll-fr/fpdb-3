"""Portable, fail-closed selection of evidence-backed hand ranking rules.

The registry is shared data. Selection never inspects cards or payouts and does
not infer an effective date from a source publication date.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from fpdb_3_legacy.hand_provenance import HandProvenance

REGISTRY_PATH = Path(__file__).with_name("ranking_profiles.d") / "registry.json"
SCHEMA_VERSION = 1
RULE_IDS = frozenset({"shortdeck_straight_over_trips_v1", "shortdeck_trips_over_straight_v1"})
OPERATIONS = frozenset({"ranking", "equity"})


@dataclass(frozen=True)
class ProfileSelection:
    """A rule is usable only when both the evidence and engine permit it."""

    rule_id: str | None
    profile_id: str | None
    reason: str | None
    engine: str

    @property
    def available(self) -> bool:
        return self.rule_id is not None


def normalize_name(value: str) -> str:
    """Normalize spelling only. Network and skin equivalence requires an alias."""
    return " ".join(value.casefold().split())


def load_registry(path: Path = REGISTRY_PATH) -> dict[str, Any]:
    """Load and validate the portable versioned registry."""
    with path.open(encoding="utf-8") as stream:
        registry = json.load(stream, object_pairs_hook=_unique_keys, parse_constant=_invalid_constant)
    validate_registry(registry)
    return registry


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate ranking registry key")
        result[key] = value
    return result


def _invalid_constant(_value):
    raise ValueError("Invalid ranking registry JSON constant")


def _date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _supports_rule(engine: str, rules: Collection[str], rule_id: str) -> bool:
    # A string is a collection too, but substring membership cannot establish
    # an engine capability. Require an explicit collection of rule IDs.
    return (
        isinstance(engine, str) and bool(engine.strip())
        and isinstance(rules, Collection) and not isinstance(rules, (str, bytes, Mapping))
        and rule_id in rules
    )


def validate_registry(registry: Mapping[str, Any]) -> None:
    if not isinstance(registry, Mapping):
        raise ValueError("Unsupported ranking registry schema")
    schema = registry.get("schema_version")
    valid_schema = isinstance(schema, int) and not isinstance(schema, bool) and schema == SCHEMA_VERSION
    if not valid_schema or not isinstance(registry.get("rules"), list):
        raise ValueError("Unsupported ranking registry schema")
    ids: set[str] = set()
    for entry in registry["rules"]:
        _validate_entry(entry, ids)


def _validate_entry(entry, ids):
    required = {
        "id",
        "network",
        "aliases",
        "variant",
        "format",
        "valid_from",
        "valid_until",
        "rule_id",
        "status",
        "source",
        "source_date",
        "qualifier",
        "native_evidence",
    }
    if not isinstance(entry, Mapping) or not required <= entry.keys():
        raise ValueError("Missing or duplicate ranking profile")
    text_fields = ("id", "network", "variant", "format", "rule_id", "status", "source", "qualifier")
    if not all(isinstance(entry[field], str) and entry[field].strip() for field in text_fields):
        raise ValueError("Invalid ranking profile")
    if entry["id"] in ids:
        raise ValueError("Missing or duplicate ranking profile")
    ids.add(entry["id"])
    aliases = entry["aliases"]
    valid_aliases = isinstance(aliases, list) and bool(aliases) and all(
        isinstance(alias, str) and alias.strip() for alias in aliases
    )
    valid_rule = entry["rule_id"] in RULE_IDS and entry["status"] in {"documented", "verified"}
    evidence = entry["native_evidence"]
    if not (valid_aliases and valid_rule and isinstance(evidence, list)
            and all(isinstance(item, str) and item.strip() for item in evidence)):
        raise ValueError("Invalid ranking profile")
    start, end = _validate_dates(entry)
    if entry["status"] == "verified" and (not start or not end or not evidence):
        raise ValueError("Verified profiles require bounded dates and native evidence")


def _validate_dates(entry):
    for field in ("valid_from", "valid_until", "source_date"):
        value = entry[field]
        if value is not None:
            try:
                valid_date = isinstance(value, str) and date.fromisoformat(value).isoformat() == value
            except ValueError:
                valid_date = False
            if not valid_date:
                raise ValueError("Invalid ranking profile date")
    start, end = _date(entry["valid_from"]), _date(entry["valid_until"])
    _date(entry["source_date"])
    if start and end and end < start:
        raise ValueError("Invalid ranking profile date range")
    return start, end


def _matching_entry(registry, room, variant, played_on, game_format):
    matches = [
        entry
        for entry in registry["rules"]
        if normalize_name(room) in {normalize_name(entry["network"]), *(normalize_name(a) for a in entry["aliases"])}
        and normalize_name(variant) == normalize_name(entry["variant"])
        and normalize_name(game_format) == normalize_name(entry["format"])
    ]
    if not matches:
        return None, "no_profile"
    verified = [entry for entry in matches if entry["status"] == "verified"]
    if not verified:
        return None, "unverified_profile"
    applicable = [entry for entry in verified if _date(entry["valid_from"]) <= played_on <= _date(entry["valid_until"])]
    if len(applicable) != 1:
        return None, "ambiguous_profiles" if applicable else "outside_verified_dates"
    for entry in matches:
        start, end = _date(entry["valid_from"]), _date(entry["valid_until"])
        if (
            entry["status"] == "documented"
            and entry["rule_id"] != applicable[0]["rule_id"]
            # An unknown endpoint cannot rule out a conflicting source.
            and (start is None or start <= played_on)
            and (end is None or played_on <= end)
        ):
            return None, "conflicting_sources"
    return applicable[0], None


def select_profile(
    *,
    room: str | None,
    variant: str | None,
    played_on: date | datetime | None,
    game_format: str | None,
    operation: str,
    engine: str,
    supported_rules: Collection[str],
    registry: Mapping[str, Any] | None = None,
) -> ProfileSelection:
    """Select a verified rule for an explicitly capable engine.

    Date endpoints are inclusive. Unknown dates, ambiguous matches and absent
    engine capabilities are deliberately unavailable.
    """

    reason = None
    entry = None
    if operation not in OPERATIONS:
        reason = "unsupported_operation"
    elif not isinstance(room, str) or not room.strip():
        reason = "unknown_room"
    elif not isinstance(played_on, date):
        reason = "unknown_date"
    elif not isinstance(variant, str) or not variant.strip():
        reason = "unknown_variant"
    elif not isinstance(game_format, str) or not game_format.strip():
        reason = "unknown_format"
    else:
        if isinstance(played_on, datetime):
            played_on = played_on.date()
        if registry is None:
            registry = load_registry()
        else:
            validate_registry(registry)
        entry, reason = _matching_entry(registry, room, variant, played_on, game_format)
        if not reason and (entry is None or not _supports_rule(engine, supported_rules, entry["rule_id"])):
            reason = "unsupported_engine"
    if reason or entry is None:
        return ProfileSelection(None, None, reason or "no_profile", engine)
    return ProfileSelection(entry["rule_id"], entry["id"], None, engine)


def select_hand_profile(hand, *, operation: str, engine: str, supported_rules: Collection[str]) -> ProfileSelection:
    """Select using parser metadata only, without consulting the hand result."""
    game_type = getattr(hand, "gametype", None)
    if not isinstance(game_type, Mapping):
        game_type = {}
    kind = game_type.get("type")
    game_format = {"ring": "cash", "tour": "tournament"}.get(kind) if isinstance(kind, str) else None
    played_on = getattr(hand, "startTime", None)
    selection = select_profile(
        room=getattr(hand, "sitename", None),
        variant=game_type.get("category"),
        played_on=played_on,
        game_format=game_format,
        operation=operation,
        engine=engine,
        supported_rules=supported_rules,
    )
    if selection.available:
        source = getattr(hand, "source_provenance", None)
        room = getattr(hand, "sitename", None)
        if (not isinstance(source, HandProvenance) or not source.resolved
                or not isinstance(room, str) or normalize_name(source.room) != normalize_name(room)):
            return ProfileSelection(None, None, "unverified_room", engine)
    return selection
