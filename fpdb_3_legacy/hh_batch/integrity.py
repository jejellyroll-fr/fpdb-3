"""Independent checks for the batch pipeline (#1629)."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from typing import Any

from fpdb_3_legacy.hh_copy_validation import CopyTransforms, compare_pokerstars_copies

from .contracts import Finding, Severity, TransformContext

_HEADER = re.compile(
    r"^[ \t]*\ufeff?PokerStars (?:Hand|Game|Home Game(?: Hand)?|Zoom Hand|Rush Hand) #(\d+):?(?=\s|$)",
    re.MULTILINE | re.IGNORECASE,
)


def _transforms(context: TransformContext, hands: Sequence[Any]) -> CopyTransforms:
    tables = context.ids.tables
    tournaments = tables.get("tournament", {})
    table_ids = tables.get("table", {})
    table_names = {}
    for hand in hands:
        # PokerStars tournament tables are named "<tournament> <table>".
        parts = str(hand.tablename).split(" ")
        if len(parts) in (2, 3) and all(part.isdecimal() for part in parts):
            if all(part == str(hand.tourNo) for part in parts[:-1]):
                table_names[hand.tablename] = " ".join(
                    [tournaments.get(part, part) for part in parts[:-1]]
                    + [table_ids.get(parts[-1], parts[-1])]
                )
    return CopyTransforms(
        names=context.identities.aliases,
        hand_ids=tables.get("hand", {}),
        tournament_ids=tournaments,
        table_names=table_names,
        time_shift=context.time_shift,
    )


def verify_file(
    before: Sequence[Any],
    after: Sequence[Any],
    context: TransformContext,
    *,
    before_text: str,
    after_text: str,
    file_ordinal: int,
) -> tuple[Finding, ...]:
    """Compare parser-visible data and the native settlement of every hand."""
    if not before or not after:
        return (Finding("integrity.native_summary_unverified", Severity.BLOCKER, file_ordinal),)
    # Bind the parsed hands to the actual text, even when both parses make
    # the same omission or return the same incorrect identifier.
    source_ids = _HEADER.findall(before_text)
    output_ids = _HEADER.findall(after_text)
    parsed_source_ids = [str(hand.handid) for hand in before]
    parsed_output_ids = [str(hand.handid) for hand in after]
    expected_output_ids = [context.ids.tables.get("hand", {}).get(value, value) for value in source_ids]
    if source_ids != parsed_source_ids or output_ids != parsed_output_ids or output_ids != expected_output_ids:
        return (Finding("integrity.hand_id_mismatch", Severity.BLOCKER, file_ordinal),)
    comparison = compare_pokerstars_copies(before, after, _transforms(context, before))
    return tuple(
        Finding(
            "integrity.copy_mismatch",
            Severity.BLOCKER,
            file_ordinal,
            difference.hand_index if difference.hand_index >= 0 else None,
            {"field": difference.field},
        )
        for difference in comparison.differences
    )


def verify_batch(
    checks: Sequence[tuple[list[Any], list[Any], str, str, int]],
    context: TransformContext,
    **rules: bool,
) -> tuple[Finding, ...]:
    """Check ID consistency and repeated native hands across staged files."""
    findings = []
    for kind, table in context.ids.tables.items():
        if len(set(table.values())) != len(table):
            findings.append(Finding("integrity.conflicting_id_mapping", Severity.BLOCKER, params={"kind": kind}))
    seen: dict[str, bytes] = {}
    for _, _, source, copied, ordinal in checks:
        source_headers = list(_HEADER.finditer(source))
        copied_ids = _HEADER.findall(copied)
        expected_ids = [context.ids.tables.get("hand", {}).get(m[1], m[1]) for m in source_headers]
        if expected_ids != copied_ids:
            findings.append(Finding("integrity.hand_id_mismatch", Severity.BLOCKER, ordinal))
        for index, match in enumerate(source_headers):
            end = source_headers[index + 1].start() if index + 1 < len(source_headers) else len(source)
            block = source[match.start():end].strip()
            digest = hashlib.sha256(block.encode("utf-8")).digest()
            previous = seen.setdefault(match[1], digest)
            if previous != digest:
                findings.append(Finding("integrity.conflicting_hand_id", Severity.BLOCKER, ordinal, index))
    return tuple(findings)
