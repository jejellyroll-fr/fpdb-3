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
        registry = json.load(stream)
    validate_registry(registry)
    return registry


def _date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def validate_registry(registry: Mapping[str, Any]) -> None:
    if registry.get("schema_version") != SCHEMA_VERSION or not isinstance(registry.get("rules"), list):
        raise ValueError("Unsupported ranking registry schema")
    ids = set()
    for entry in registry["rules"]:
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
        if not required <= entry.keys() or not entry["id"] or entry["id"] in ids:
            raise ValueError("Missing or duplicate ranking profile")
        ids.add(entry["id"])
        if (
            entry["rule_id"] not in RULE_IDS
            or entry["status"] not in {"documented", "verified"}
            or not entry["source"]
            or not entry["qualifier"]
            or not entry["network"]
            or not entry["variant"]
            or not entry["format"]
            or not isinstance(entry["aliases"], list)
            or not entry["aliases"]
            or not all(isinstance(alias, str) and alias.strip() for alias in entry["aliases"])
            or not isinstance(entry["native_evidence"], list)
        ):
            raise ValueError("Invalid ranking profile")
        start, end = _date(entry["valid_from"]), _date(entry["valid_until"])
        _date(entry["source_date"])
        if start and end and end < start:
            raise ValueError("Invalid ranking profile date range")
        if entry["status"] == "verified" and (
            not start
            or not end
            or not entry["native_evidence"]
            or not all(isinstance(item, str) and item.strip() for item in entry["native_evidence"])
        ):
            raise ValueError("Verified profiles require bounded dates and native evidence")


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
    if not applicable:
        return None, "outside_verified_dates"
    if len(applicable) != 1:
        return None, "ambiguous_profiles"
    for entry in matches:
        start, end = _date(entry["valid_from"]), _date(entry["valid_until"])
        if (
            entry["status"] == "documented"
            and start
            and end
            and start <= played_on <= end
            and entry["rule_id"] != applicable[0]["rule_id"]
        ):
            return None, "conflicting_sources"
    return applicable[0], None


def select_profile(
    *,
    room: str | None,
    variant: str,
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

    def unavailable(reason: str) -> ProfileSelection:
        return ProfileSelection(None, None, reason, engine)

    if operation not in OPERATIONS:
        return unavailable("unsupported_operation")
    if not room or not room.strip():
        return unavailable("unknown_room")
    if isinstance(played_on, datetime):
        played_on = played_on.date()
    if not isinstance(played_on, date):
        return unavailable("unknown_date")
    if not game_format:
        return unavailable("unknown_format")
    if registry is None:
        registry = load_registry()
    else:
        validate_registry(registry)
    entry, reason = _matching_entry(registry, room, variant, played_on, game_format)
    if reason:
        return unavailable(reason)
    if not engine or entry["rule_id"] not in supported_rules:
        return unavailable("unsupported_engine")
    return ProfileSelection(entry["rule_id"], entry["id"], None, engine)


def select_hand_profile(hand, *, operation: str, engine: str, supported_rules: Collection[str]) -> ProfileSelection:
    """Select using parser metadata only, without consulting the hand result."""
    game_type = hand.gametype
    game_format = {"ring": "cash", "tour": "tournament"}.get(game_type.get("type"))
    played_on = hand.startTime if isinstance(hand.startTime, (date, datetime)) else None
    return select_profile(
        room=hand.sitename,
        variant=game_type.get("category", ""),
        played_on=played_on,
        game_format=game_format,
        operation=operation,
        engine=engine,
        supported_rules=supported_rules,
    )
