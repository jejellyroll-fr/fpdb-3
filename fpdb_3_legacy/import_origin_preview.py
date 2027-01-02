"""Read-only, bounded origin preview for offline PokerStars-format text."""

import re
from collections import Counter
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from fpdb_3_legacy.evenbet_rooms import canonical_evenbet_room
from fpdb_3_legacy.GGPokerToFpdb import GGPoker
from fpdb_3_legacy.hand_admission import classify_hands
from fpdb_3_legacy.hand_provenance import (
    SourceDeclaration,
    SourceKind,
    SourceReason,
    native_room_names,
    resolve_provenance,
)
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError
from fpdb_3_legacy.parse_logging import private_parse_logging
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.WinamaxToFpdb import Winamax

_GENERIC_HEADER = re.compile(r"^\ufeff?(?:(?P<room>[^\r\n#]{1,80}?)\s+)?(?:Hand|Game|GAME)\s#\d+:", re.MULTILINE)

MAX_PREVIEW_CHARACTERS = 8 * 1024 * 1024
MAX_PREVIEW_HANDS = 5000


class PreviewStatus(StrEnum):
    CONFIRMED = "confirmed"
    DECLARED = "declared"
    AMBIGUOUS = "ambiguous"
    CONFLICTING = "conflicting"
    UNSUPPORTED = "unsupported"
    DUPLICATE = "duplicate"


class PreviewCancelled(Exception):
    """The caller cancelled before a complete preview was available."""


@dataclass(frozen=True)
class PreviewHand:
    ordinal: int
    status: PreviewStatus
    reason: str


@dataclass(frozen=True)
class OriginPreview:
    hands: tuple[PreviewHand, ...]
    stored_duplicates_checked: bool

    @property
    def counts(self):
        counts = Counter(hand.status for hand in self.hands)
        return {status.value: counts[status] for status in PreviewStatus}


def _validate_input(text, declaration):
    if not isinstance(text, str) or len(text) > MAX_PREVIEW_CHARACTERS:
        raise ValueError("Preview text exceeds the supported limit")
    if declaration is not None and not isinstance(declaration, SourceDeclaration):
        raise TypeError("Expected a SourceDeclaration")
    if declaration is not None:
        if (
            not isinstance(declaration.kind, SourceKind)
            or not isinstance(declaration.room, str)
            or not declaration.room
        ):
            raise ValueError("Invalid source declaration")
        if declaration.kind == SourceKind.NATIVE and declaration.room not in native_room_names():
            raise ValueError("Unsupported native room")


def _split_blocks(text, declaration=None):
    """Keep every header, including incomplete and foreign hands, in order."""
    text = text.replace("\r\n", "\n").replace("\xa0", " ")
    if declaration is not None and declaration.room == "Winamax":
        patterns = (_GENERIC_HEADER, re.compile(r"^\ufeff?Winamax Poker - ", re.MULTILINE),
                    re.compile(r"^\ufeff?" + PokerStars.re_identify.pattern, re.MULTILINE))
        starts = sorted({match.start() for pattern in patterns for match in pattern.finditer(text)})
    else:
        starts = sorted({match.start() for pattern in (_GENERIC_HEADER, re.compile(
            r"^\ufeff?" + PokerStars.re_identify.pattern, re.MULTILINE)) for match in pattern.finditer(text)})
    blocks = []
    if len(starts) > 1:
        prefix = text[:starts[0]]
        if prefix.strip("\ufeff\x00 \t\r\n"):
            blocks.append(prefix)
        blocks.extend(text[start:end] for start, end in zip(starts, starts[1:] + [len(text)], strict=True))
    elif declaration is not None and declaration.room == "Winamax" and starts:
        blocks = [text[starts[0]:]]
        if text[:starts[0]].strip("\ufeff\x00 \t\r\n"):
            blocks.insert(0, text[:starts[0]])
    else:
        blocks = [block for block in re.split(PokerStars.re_split_hands, text)
                  if block.strip("\ufeff\x00 \t\r\n")]
    if len(blocks) > MAX_PREVIEW_HANDS:
        raise ValueError("Preview hand count exceeds the supported limit")
    return blocks


@private_parse_logging()
def _inspect_block(block, ordinal, config, declaration):
    generic_header = _GENERIC_HEADER.match(block.lstrip())
    gg_declared = declaration is not None and declaration.room == "GGPoker"
    evenbet_declared = declaration is not None and canonical_evenbet_room(declaration.room)
    winamax_declared = declaration is not None and declaration.room == "Winamax"
    if generic_header and not (gg_declared or evenbet_declared or winamax_declared) and not PokerStars.re_identify.match(block.lstrip("\ufeff")):
        room = generic_header.group("room")
        status = PreviewStatus.AMBIGUOUS if not room or room == "Poker" else PreviewStatus.UNSUPPORTED
        return None, PreviewHand(ordinal, status, SourceReason.MISSING.value)
    converted = declaration is not None and declaration.kind == SourceKind.CONVERTED
    parser_class = Winamax if winamax_declared else GGPoker if gg_declared else PokerStars
    parser = parser_class(
        config, in_path="preview.txt", autostart=False, source_declaration=None if converted else declaration
    )
    try:
        hand = parser.processHand(block)
    except (FpdbParseError, FpdbHandPartial, ValueError, TypeError, IndexError, KeyError, ArithmeticError):
        reason = next(iter(parser.provenance_counts), SourceReason.MISSING.value)
        status = PreviewStatus.CONFLICTING if reason == SourceReason.CONFLICT else PreviewStatus.UNSUPPORTED
        if reason == SourceReason.UNVERIFIED:
            status = PreviewStatus.AMBIGUOUS
        return None, PreviewHand(ordinal, status, reason)

    decision = hand.source_provenance
    if converted:
        header = decision.room if decision and decision.reason == SourceReason.EXPLICIT else "PokerStars"
        proposed = resolve_provenance(text_format="PokerStars", header_room=header, declaration=declaration)
        status = PreviewStatus.CONFLICTING if proposed.reason == SourceReason.CONFLICT else PreviewStatus.UNSUPPORTED
        reason = SourceReason.CONFLICT if status == PreviewStatus.CONFLICTING else SourceReason.REFUSED
        return None, PreviewHand(ordinal, status, reason.value)
    if decision is None or not decision.resolved:
        return None, PreviewHand(
            ordinal, PreviewStatus.AMBIGUOUS, decision.reason.value if decision else "missing_evidence"
        )
    return hand, None


def preview_stars_origins(text, config, declaration=None, *, lookup_stored=None, cancelled=lambda: False):
    """Preview text without writing data or retaining a selection.

    ``lookup_stored`` may provide a read-only snapshot of legacy identities for
    the parsed, declared hands. Without it, duplicates are checked in the
    selection only. Converted sources remain unsupported until lossless storage
    is available. The result contains no hand text, names or paths.
    """
    _validate_input(text, declaration)
    if cancelled():
        raise PreviewCancelled
    blocks = _split_blocks(text, declaration)

    results = {}
    candidates: list[Any] = []
    ordinals = {}
    for ordinal, block in enumerate(blocks, 1):
        if cancelled():
            raise PreviewCancelled
        hand, result = _inspect_block(block, ordinal, config, declaration)
        if result is not None:
            results[ordinal] = result
        else:
            candidates.append(hand)
            ordinals[id(hand)] = ordinal

    if cancelled():
        raise PreviewCancelled
    stored = lookup_stored(tuple(candidates)) if lookup_stored is not None and candidates else ()
    duplicates: list[Any] = []
    accepted, _, _ = classify_hands(candidates, stored, duplicates)
    accepted_ids, duplicate_ids = {id(hand) for hand in accepted}, {id(hand) for hand in duplicates}
    for hand in candidates:
        ordinal = ordinals[id(hand)]
        if id(hand) in accepted_ids:
            status, reason = PreviewStatus.DECLARED, SourceReason.DECLARED.value
        elif id(hand) in duplicate_ids:
            status, reason = PreviewStatus.DUPLICATE, "matching_identity"
        else:
            status, reason = PreviewStatus.CONFLICTING, "conflicting_identity"
        results[ordinal] = PreviewHand(ordinal, status, reason)
    if cancelled():
        raise PreviewCancelled
    return OriginPreview(tuple(results[i] for i in sorted(results)), lookup_stored is not None)
