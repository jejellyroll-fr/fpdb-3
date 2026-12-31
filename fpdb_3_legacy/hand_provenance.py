"""Per-hand source decisions. Text format alone cannot establish room identity."""

from dataclasses import dataclass
from enum import StrEnum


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


@dataclass(frozen=True)
class SourceDeclaration:
    room: str
    kind: SourceKind
    network: str | None = None
    producer: str | None = None
    id_namespace: str | None = None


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

    @property
    def resolved(self) -> bool:
        return self.reason == SourceReason.DECLARED and self.kind != SourceKind.UNKNOWN

    def to_record(self) -> dict:
        """Return a versioned, JSON-compatible storage contract."""
        return {
            "version": 1,
            "room": self.room,
            "network": self.network,
            "id_namespace": self.id_namespace,
            "text_format": self.text_format,
            "format_version": self.format_version,
            "producer": self.producer,
            "kind": self.kind.value,
            "reason": self.reason.value,
            "evidence": list(self.evidence),
        }

    @classmethod
    def from_record(cls, record: dict) -> "HandProvenance":
        if record.get("version") != 1:
            raise ValueError("Unsupported hand provenance version")
        return cls(
            record["room"],
            record["network"],
            record["id_namespace"],
            record["text_format"],
            record["format_version"],
            record["producer"],
            SourceKind(record["kind"]),
            SourceReason(record["reason"]),
            tuple(record["evidence"]),
        )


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
    if declaration:
        if not declaration.room or (header_room is not None and not generic_header and header_room.casefold() != declaration.room.casefold()):
            return HandProvenance(
                None, None, None, text_format, format_version, None, SourceKind.UNKNOWN, SourceReason.CONFLICT, evidence
            )
        return HandProvenance(
            declaration.room,
            declaration.network,
            declaration.id_namespace,
            text_format,
            format_version,
            declaration.producer,
            declaration.kind,
            SourceReason.DECLARED,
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
