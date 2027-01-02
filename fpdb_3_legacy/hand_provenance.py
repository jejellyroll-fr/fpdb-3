"""Per-hand source decisions. Text format alone cannot establish room identity."""

import json
from dataclasses import dataclass
from enum import StrEnum

MAX_PROVENANCE_BYTES = 16384


class SourceKind(StrEnum):
    NATIVE = "native"
    CONVERTED = "converted"
    UNKNOWN = "unknown"


class SourceReason(StrEnum):
    DECLARED = "declared"
    EXPLICIT = "explicit_header"
    COMPATIBILITY = "format_compatibility"
    CONFLICT = "conflicting_evidence"
    MISSING = "missing_evidence"
    UNSUPPORTED = "unsupported_room"
    REFUSED = "conversion_requires_storage"
    UNVERIFIED = "unverified_declaration"
    INVALID_STORED = "invalid_stored_provenance"


def summarize_provenance_counts(counts):
    """Return a path-free, versioned summary of recorded source decisions."""
    by_reason = {
        reason.value: counts[reason.value]
        for reason in SourceReason
        if isinstance(counts.get(reason.value), int)
        and not isinstance(counts[reason.value], bool)
        and counts[reason.value] > 0
    }
    return {
        "version": 1,
        "by_reason": by_reason,
        "decisions": sum(by_reason.values()),
        "unresolved": sum(count for reason, count in by_reason.items() if reason != SourceReason.DECLARED.value),
    }


class SourceCertainty(StrEnum):
    DECLARED = "declared"
    MARKED = "explicit_marker"
    PROVISIONAL = "provisional"
    CONFLICT = "conflict"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class SourceDeclaration:
    room: str
    kind: SourceKind
    network: str | None = None
    producer: str | None = None
    id_namespace: str | None = None
    preserves_source_ids: bool = False


def has_converted_identity_evidence(declaration):
    """Require an explicit assertion about original IDs before admitting a conversion."""
    namespace = declaration.id_namespace
    return (declaration.preserves_source_ids is True and isinstance(namespace, str)
            and bool(namespace.strip()) and len(namespace) <= 100 and "\0" not in namespace)


def ipoker_native_rooms(config=None) -> frozenset[str]:
    """Return known iPoker skins without inferring one from a file path."""
    from fpdb_3_legacy.iPoker.dispatcher import IPOKER_SKINS
    from fpdb_3_legacy.ipoker_rooms import skins_of

    return frozenset(skin.site_name for skin in (*IPOKER_SKINS, *skins_of(config)))


def native_room_names(config=None) -> frozenset[str]:
    """Rooms accepted by the native history preview and import controls."""
    # These converters also import this module, so resolve the lists at call time.
    from fpdb_3_legacy.BetOnlineToFpdb import BETONLINE_ROOMS
    from fpdb_3_legacy.evenbet_rooms import EVENBET_ROOMS
    from fpdb_3_legacy.offline_stars_rooms import EXPLICIT_STARS_SITES
    from fpdb_3_legacy.PokerStarsToFpdb import POKERSTARS_SKIN_IDS
    from fpdb_3_legacy.WinningToFpdb import WPN_ROOMS

    return frozenset((*POKERSTARS_SKIN_IDS, *EVENBET_ROOMS, *EXPLICIT_STARS_SITES, "Full Tilt Poker", "PartyPoker", "Unibet", "KingsClub", "Merge", "GGPoker", "Winamax", "BetRivers", "CoinPoker",
                      *BETONLINE_ROOMS, *WPN_ROOMS, *ipoker_native_rooms(config)))


@dataclass(frozen=True)
class HandProvenance:  # pylint: disable=too-many-instance-attributes
    room: str | None
    network: str | None
    id_namespace: str | None
    text_format: str
    format_version: str | None
    producer: str | None
    kind: SourceKind
    reason: SourceReason
    evidence: tuple[str, ...]
    source_hand_id: str | None = None

    @property
    def resolved(self) -> bool:
        return (self.reason == SourceReason.DECLARED and self.kind in (SourceKind.NATIVE, SourceKind.CONVERTED)
                and isinstance(self.room, str) and bool(self.room.strip()))

    @property
    def certainty(self) -> SourceCertainty:
        """Describe the evidence level without treating a declaration as verification."""
        return {
            SourceReason.DECLARED: SourceCertainty.DECLARED,
            SourceReason.EXPLICIT: SourceCertainty.MARKED,
            SourceReason.COMPATIBILITY: SourceCertainty.PROVISIONAL,
            SourceReason.CONFLICT: SourceCertainty.CONFLICT,
        }.get(self.reason, SourceCertainty.UNKNOWN)

    def to_record(self) -> dict:
        """Return a versioned, JSON-compatible storage contract."""
        record = {
            "version": 1,
            "room": self.room,
            "network": self.network,
            "id_namespace": self.id_namespace,
            "text_format": self.text_format,
            "format_version": self.format_version,
            "producer": self.producer,
            "kind": self.kind.value,
            "reason": self.reason.value,
            "certainty": self.certainty.value,
            "evidence": list(self.evidence),
        }
        if self.source_hand_id is not None:
            record["source_hand_id"] = self.source_hand_id
        return record

    @classmethod
    def from_record(cls, record: dict) -> "HandProvenance":
        if not isinstance(record, dict) or (not isinstance(record.get("version"), int) or isinstance(record.get("version"), bool)) or record["version"] != 1:
            raise ValueError("Unsupported hand provenance version")
        for field in ("room", "network", "id_namespace", "format_version", "producer"):
            value = record[field]
            if value is not None and (not isinstance(value, str) or not value.strip() or "\0" in value):
                raise ValueError("Invalid hand provenance field")
        if not isinstance(record["text_format"], str) or not record["text_format"].strip() or "\0" in record["text_format"]:
            raise ValueError("Invalid hand provenance format")
        evidence = record["evidence"]
        if not isinstance(evidence, list) or not all(
            isinstance(item, str) and item.strip() and "\0" not in item for item in evidence
        ):
            raise ValueError("Invalid hand provenance evidence")
        kind, reason = SourceKind(record["kind"]), SourceReason(record["reason"])
        if reason == SourceReason.DECLARED and kind != SourceKind.UNKNOWN and record["room"] is None:
            raise ValueError("Declared provenance requires a room")
        source_hand_id = record.get("source_hand_id")
        if source_hand_id is not None and (
            not isinstance(source_hand_id, str) or not source_hand_id
            or len(source_hand_id.encode("utf-8")) > 512 or "\0" in source_hand_id
        ):
            raise ValueError("Invalid source hand identifier")
        decision = cls(
            record["room"],
            record["network"],
            record["id_namespace"],
            record["text_format"],
            record["format_version"],
            record["producer"],
            kind,
            reason,
            tuple(evidence),
            source_hand_id,
        )
        if "certainty" in record and record["certainty"] != decision.certainty.value:
            raise ValueError("Invalid hand provenance certainty")
        return decision


def resolve_provenance(
    *,
    text_format: str,
    header_room: str | None = None,
    compatible_room: str | None = None,
    format_version: str | None = None,
    declaration: SourceDeclaration | None = None,
) -> HandProvenance:
    """Resolve supplied evidence without examining paths, stakes or player names.

    A generic format header can be rewritten by a converter. An explicit foreign
    header must agree with a declaration. Compatibility is never native proof.
    """
    generic_header = header_room is None or header_room.casefold() == text_format.casefold()
    evidence = tuple(
        label
        for label, present in (
            ("header", header_room is not None),
            ("declaration", declaration is not None),
            ("compatibility", compatible_room is not None and generic_header),
        )
        if present
    )
    if declaration and declaration.kind == SourceKind.CONVERTED and has_converted_identity_evidence(declaration):
        evidence += ("original_id_attestation",)
    if declaration:
        if not declaration.room or (header_room is not None and not generic_header and header_room.casefold() != declaration.room.casefold()):
            return HandProvenance(
                None, None, None, text_format, format_version, None, SourceKind.UNKNOWN, SourceReason.CONFLICT, evidence
            )
        reason = (SourceReason.REFUSED if declaration.kind == SourceKind.CONVERTED
                  and not has_converted_identity_evidence(declaration) else SourceReason.DECLARED)
        return HandProvenance(
            declaration.room,
            declaration.network,
            declaration.id_namespace,
            text_format,
            format_version,
            declaration.producer,
            declaration.kind,
            reason,
            evidence,
        )
    if not generic_header:
        return HandProvenance(
            header_room,
            None,
            None,
            text_format,
            format_version,
            None,
            SourceKind.UNKNOWN,
            SourceReason.EXPLICIT,
            evidence,
        )
    if compatible_room:
        return HandProvenance(
            None,
            None,
            None,
            text_format,
            format_version,
            None,
            SourceKind.UNKNOWN,
            SourceReason.COMPATIBILITY,
            evidence,
        )
    return HandProvenance(
        None, None, None, text_format, format_version, None, SourceKind.UNKNOWN, SourceReason.MISSING, evidence
    )


def _storage_available(db):
    cached = getattr(db, "_hand_provenance_columns", None)
    if cached is None:
        inspect = getattr(db, "_get_table_columns", None)
        if inspect is None:
            return False
        columns = {name.casefold() for name in inspect("Hands")}
        cached = {"sourceprovenance", "sourceresolved"} <= columns
        db._hand_provenance_columns = cached
    return cached


def decode_hand_provenance(payload):
    """Decode stored evidence without accepting ambiguous JSON object keys."""
    if (not isinstance(payload, str) or len(payload) > MAX_PROVENANCE_BYTES
            or len(payload.encode("utf-8")) > MAX_PROVENANCE_BYTES):
        raise ValueError("Invalid hand provenance size")

    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate hand provenance field")
            result[key] = value
        return result

    def invalid_constant(_value):
        raise ValueError("Invalid hand provenance constant")

    try:
        record = json.loads(payload, object_pairs_hook=unique_keys, parse_constant=invalid_constant)
        return HandProvenance.from_record(record)
    except RecursionError as exc:
        raise ValueError("Invalid hand provenance nesting") from exc


def store_hand_provenance(db, hands):
    """Persist decisions in the same transaction as their owning hands."""
    rows = []
    for hand in hands:
        decision = getattr(hand, "source_provenance", None)
        if decision is None:
            continue
        values = decision.to_record()
        HandProvenance.from_record(values)
        record = json.dumps(values, ensure_ascii=True, separators=(",", ":"), sort_keys=True)
        if len(record) > MAX_PROVENANCE_BYTES:
            raise ValueError("Hand provenance exceeds the storage limit")
        rows.append((record, decision.resolved, hand.dbid_hands))
    if not rows:
        return
    if not _storage_available(db):
        raise RuntimeError("Hand provenance storage is unavailable")
    cursor = db.get_cursor()
    try:
        query = "UPDATE Hands SET sourceProvenance=%s, sourceResolved=%s WHERE id=%s"
        if db.sql.query["placeholder"] == "?":
            query = "UPDATE Hands SET sourceProvenance=?, sourceResolved=? WHERE id=?"
        cursor.executemany(query, rows)
    finally:
        cursor.close()


def eligible_for_statistics(hand):
    """Keep unknown historical adapters compatible and exclude unresolved decisions."""
    decision = getattr(hand, "source_provenance", None)
    return decision is None or decision.resolved


def statistics_eligibility_predicate(alias):
    """Build the same predicate using the exact alias declared by the caller."""
    if alias not in ("h", "h2", "H"):
        raise ValueError("Unsupported hand alias")
    return (
        f"(({alias}.sourceResolved = TRUE AND {alias}.sourceProvenance IS NOT NULL) OR "
        f"({alias}.sourceResolved IS NULL AND {alias}.sourceProvenance IS NULL))"
    )


STATISTICS_ELIGIBILITY_H = statistics_eligibility_predicate("h")


def statistics_eligibility_sql(db, alias="h"):
    """SQL predicate for caches and reports, including pre-migration databases."""
    if not _storage_available(db):
        return "1=1"
    return statistics_eligibility_predicate(alias)


def _invalid_stored_provenance():
    return HandProvenance(None, None, None, "unknown", None, None, SourceKind.UNKNOWN, SourceReason.INVALID_STORED, ())


def load_hand_provenance(db, hand_id):
    """Keep absent historical evidence distinct from an invalid stored record."""
    if not _storage_available(db):
        return None
    cursor = db.get_cursor()
    try:
        query = "SELECT sourceProvenance, sourceResolved FROM Hands WHERE id=%s"
        if db.sql.query["placeholder"] == "?":
            query = "SELECT sourceProvenance, sourceResolved FROM Hands WHERE id=?"
        cursor.execute(query, (hand_id,))
        row = cursor.fetchone()
    finally:
        cursor.close()
    if not row:
        return None
    if row[0] is None:
        return None if row[1] is None else _invalid_stored_provenance()
    try:
        decision = decode_hand_provenance(row[0])
        if row[1] not in (0, 1) or bool(row[1]) != decision.resolved:
            return _invalid_stored_provenance()
        return decision
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return _invalid_stored_provenance()

def adapt_queries_for_provenance(db):
    """Keep reports usable when an older database could not be migrated."""
    if not db.is_connected() or _storage_available(db):
        return
    import re
    from copy import copy

    pattern = re.compile(re.escape(STATISTICS_ELIGIBILITY_H), re.IGNORECASE)
    db._provenance_original_sql = db.sql
    db.sql = copy(db.sql)
    db.sql.query = {
        key: pattern.sub("1=1", value) if isinstance(value, str) else value
        for key, value in db.sql.query.items()
    }


def refresh_provenance_storage(db):
    """Recheck the schema after recreating tables on an existing connection."""
    db._hand_provenance_columns = None
    original = getattr(db, "_provenance_original_sql", None)
    if original is not None:
        db.sql = original
        del db._provenance_original_sql
    adapt_queries_for_provenance(db)
