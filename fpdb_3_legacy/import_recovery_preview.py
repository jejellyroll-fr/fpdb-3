"""Read-only, source-verified import recovery decisions.

The caller supplies a parser and a read-only identity lookup. No apply or
publication operation is exposed here.
"""

from collections.abc import Callable
from dataclasses import dataclass

from fpdb_3_legacy.import_recovery_journal import RecoveryRecord, verify_record
from fpdb_3_legacy.recovery_parser_versions import newer_parser_version


@dataclass(frozen=True)
class HandState:  # pylint: disable=too-many-instance-attributes
    """Immutable hand facts used for read-only comparisons."""
    namespace: str
    external_id: str
    hero_seat: int
    room: str
    tournament: str | None
    seats: tuple
    actions: tuple
    returns: tuple
    winnings: tuple
    rake: str
    units: str
    origin_verified: bool = False
    board: tuple = ()


@dataclass(frozen=True)
class ParsedRecovery:
    status: str
    state: HandState | None = None


@dataclass(frozen=True)
class SavedRecovery:
    state: HandState
    revision: str


@dataclass(frozen=True)
class RecoveryPreview:
    status: str
    source_status: str
    old: HandState | None = None
    new: HandState | None = None


Parser = Callable[[bytes, str], ParsedRecovery]
Lookup = Callable[[str, str, str, int], tuple[SavedRecovery, ...]]


class UnverifiableIdentity(ValueError):
    """The stored identity cannot be established safely."""


def preview_recovery(record: RecoveryRecord, parser: Parser, lookup: Lookup, *,
                     parser_name: str, parser_version: str, candidates=(),
                     expected_revision: str | None = None) -> RecoveryPreview:
    """Verify bytes before parsing, then compare only the exact scoped identity.

    A partial record requires a separately verified prior revision. The lookup
    must return every match for the namespace, external ID and seat.
    """
    source_status, _, data = verify_record(record, candidates)
    if data is None:
        return RecoveryPreview(source_status, source_status)
    if parser_name != record.parser or not newer_parser_version(parser_name, record.parser_version, parser_version):
        return RecoveryPreview("unsupported", source_status)
    try:
        parsed = parser(data, record.encoding)
    except (UnicodeError, ValueError):
        return RecoveryPreview("rejected_again", source_status)
    if parsed.status in {"unsupported", "rejected"} or parsed.state is None:
        status = "unsupported" if parsed.status == "unsupported" else "rejected_again"
        return RecoveryPreview(status, source_status)
    state = parsed.state
    if not _valid_state(parsed, record):
        return RecoveryPreview("conflicting", source_status, new=state)
    return _compare_saved(record, parsed, lookup, source_status, expected_revision)


def _valid_state(parsed, record):
    state = parsed.state
    return (parsed.status in {"accepted", "partial"} and state.namespace == record.namespace
            and state.origin_verified is True and bool(state.room)
            and isinstance(state.external_id, str) and bool(state.external_id)
            and isinstance(state.hero_seat, int) and not isinstance(state.hero_seat, bool) and state.hero_seat > 0)


def _compare_saved(record, parsed, lookup, source_status, expected_revision):
    state = parsed.state
    try:
        matches = lookup(state.namespace, state.room, state.external_id, state.hero_seat)
    except UnverifiableIdentity:
        return RecoveryPreview("conflicting", source_status, new=state)
    saved = matches[0] if len(matches) == 1 else None
    if len(matches) > 1 or (saved and (
        saved.state.origin_verified is not True
        or (saved.state.namespace, saved.state.room, saved.state.external_id, saved.state.hero_seat) != (
            state.namespace, state.room, state.external_id, state.hero_seat
        )
    )):
        return RecoveryPreview("conflicting", source_status, new=state)
    old = saved.state if saved else None
    if record.prior_status == "partial" and (not saved or not expected_revision or saved.revision != expected_revision):
        return RecoveryPreview("conflicting", source_status, old, state)
    if saved and record.prior_status != "partial" and old != state:
        return RecoveryPreview("conflicting", source_status, old, state)
    if old == state:
        return RecoveryPreview("unchanged", source_status, old, state)
    if parsed.status == "partial":
        return RecoveryPreview("partially_improved", source_status, old, state)
    return RecoveryPreview("recoverable", source_status, old, state)
