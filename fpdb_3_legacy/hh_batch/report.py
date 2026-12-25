"""The local privacy report of a batch (#1631).

Markdown built from the shareable fields only: a :class:`BatchReport` and the
selection made by local ordinal. No file name, no player, no identifier and no
text of any hand can reach it, because none of them is given to it, and the few
free-looking strings it does receive are held to the shape of a code.

The report stays on the user's machine. It is not the offer posted on #1619:
see :func:`fpdb_3_legacy.hh_batch.package.offer_text` for that.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from fpdb_3_legacy.hh_batch.contracts import BatchReport, FileState, Finding, Profile, Selection
from fpdb_3_legacy.hh_batch.package import CASE_CODES, HANDLING

_CODE = re.compile(r"[a-z][a-z_]*\.[a-z0-9_]+")
_GAME = re.compile(r"[0-9]{0,2}_?[a-z0-9_]{1,20}")
_CATEGORY = re.compile(r"[a-z][a-z0-9_. -]{0,39}")

_FORMATS = {
    Profile.CONTRIBUTOR: "PokerStars English tournament text histories, contributor profile",
    Profile.DEVELOPER_FIXTURE: "Developer fixture profile: room identifiers are retained; not for handoff",
}

#: What no automatic check of this tool can answer.
NOT_CHECKED = (
    "Whether you are allowed to share these hands, and for what use (#386).",
    "Whether another sample or session already contains the same hands.",
    "Whether the room, an opponent or a tracker database can recognise a hand.",
    "Table rules that the text does not state, such as betting caps.",
)

#: What stays identifying however well names and identifiers are masked.
RESIDUAL_RISKS = (
    "Stacks, bets, cards and the order of actions are kept: anyone who played a hand can recognise it.",
    "The game, stakes or buy-in, levels, table size and seat positions can narrow down a tournament.",
    "Dates and times, even shifted, keep the pace and the spacing of the hands.",
    "A rare situation can be matched against a room's records or another player's database.",
    "Consistent replacement names still show who played with whom inside this batch.",
)


def _category(value: str) -> str:
    """A masked or retained category, if it looks like one and not like data."""
    return value if isinstance(value, str) and _CATEGORY.fullmatch(value) else "other"


def _finding_line(finding: Finding) -> str:
    code = finding.code if _CODE.fullmatch(finding.code) else "unrecognised_code"
    where = []
    if finding.file_ordinal is not None:
        where.append(f"file {int(finding.file_ordinal)}")
    if finding.hand_ordinal is not None:
        where.append(f"hand {int(finding.hand_ordinal)}")
    return f"- {finding.severity.value}: `{code}`" + (f" ({', '.join(where)})" if where else "")


def _selection_lines(selections: Sequence[Selection]) -> list[str]:
    if not selections:
        return ["- No package selection yet."]
    lines = []
    for selection in selections:
        if selection.hand_ordinals is None:
            what = "whole file"
        else:
            numbers = sorted({int(number) for number in selection.hand_ordinals})
            what = f"{len(numbers)} hand(s): {', '.join(map(str, numbers))}"
        code = f" [{selection.code}]" if selection.code in CASE_CODES else ""
        lines.append(f"- File {int(selection.file_ordinal)}: {what}{code}")
    return lines


def privacy_report(report: BatchReport, selections: Sequence[Selection] = ()) -> str:
    """The report of one batch and of what was selected from it, as Markdown."""
    states = dict.fromkeys(FileState, 0)
    for result in report.files:
        states[result.state] += 1
    hands = sum(result.hands for result in report.files if result.state is FileState.VALIDATED)
    findings = [*report.findings, *(finding for result in report.files for finding in result.findings)]
    masked = sorted((_category(key), int(count)) for key, count in report.masked.items())
    retained = sorted({_category(value) for value in report.retained})
    games = sorted({game for result in report.files for game in result.games if _GAME.fullmatch(game)})
    if report.cancelled:
        status = "Cancelled: the batch is incomplete."
    elif report.ready:
        status = "Ready: the automatic checks found nothing blocking."
    else:
        status = "Not ready: at least one file or check blocks the batch."

    lines = [
        "# Privacy report",
        "",
        f"**{HANDLING}**",
        "",
        status,
        "",
        "## Format",
        "",
        f"- {_FORMATS[report.profile]}",
        f"- Games: {', '.join(games) if games else 'none reported'}",
        "",
        "## Counts",
        "",
        f"- Files validated: {states[FileState.VALIDATED]}",
        f"- Files rejected: {states[FileState.REJECTED]}",
        f"- Files skipped: {states[FileState.SKIPPED]}",
        f"- Hands in validated files: {hands}",
        "",
        "## Selection (local ordinals)",
        "",
        *_selection_lines(selections),
        "",
        "## Masked fields",
        "",
        *([f"- {name}: {count}" for name, count in masked] or ["- None reported."]),
        "",
        "## Retained on purpose",
        "",
        *([f"- {name}" for name in retained] or ["- None reported."]),
        "",
        "## Unresolved checks",
        "",
        *([_finding_line(finding) for finding in findings] or ["- No finding was raised."]),
        "",
        "Not checked automatically:",
        "",
        *[f"- {text}" for text in NOT_CHECKED],
        "",
        "## Remaining re-identification risks",
        "",
        *[f"- {text}" for text in RESIDUAL_RISKS],
        "",
        "## Sharing",
        "",
        "This report is local and nothing was sent. A package is for a private handoff only.",
        "Publishing an extract and using it in CI each need a separate approval.",
        "Keep the originals and the list of replacements private.",
        "",
    ]
    return "\n".join(lines)
