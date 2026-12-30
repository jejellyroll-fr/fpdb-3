"""Read-only assessment of stored SwC timestamps against archived headers."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import groupby
from pathlib import Path

import pytz

from .HandHistoryConverter import FpdbParseError
from .SealsWithClubsToFpdb import SealsWithClubs
from .session_analytics import SESSION_GAP_SECONDS

_HEADER = re.compile(r"^\ufeff?SwCPoker Hand\s+#(\d+):[^\r\n]* - ([^\r\n]+)\r?$", re.MULTILINE)


@dataclass(frozen=True)
class TimeAssessment:
    status: str
    stored: datetime | None = None
    expected: datetime | None = None


def assess_time(site_hand_no: int, stored: object, raw: str | None) -> TimeAssessment:
    """Only explicit, uniquely matched headers can establish a correction."""
    try:
        stamp = stored if isinstance(stored, datetime) else datetime.fromisoformat(str(stored))
        stamp = stamp.replace(tzinfo=UTC) if stamp.tzinfo is None else stamp.astimezone(UTC)
    except (TypeError, ValueError):
        return TimeAssessment("unverifiable")
    if not raw:
        return TimeAssessment("unverifiable", stamp)
    headers = [value for number, value in _HEADER.findall(raw) if int(number) == site_hand_no]
    if len(headers) != 1:
        return TimeAssessment("unverifiable", stamp)
    value = headers[0].strip()
    try:
        expected = SealsWithClubs._parse_hand_time(value)
    except FpdbParseError:
        return TimeAssessment("unverifiable", stamp)
    if stamp == expected:
        return TimeAssessment("unaffected", stamp, expected)
    if value.endswith((" UTC", " GMT")):
        try:
            old = SealsWithClubs._parse_hand_time(value.rsplit(" ", 1)[0] + " ET")
        except FpdbParseError:
            return TimeAssessment("unverifiable", stamp)
        if stamp == old:
            return TimeAssessment("affected", stamp, expected)
    return TimeAssessment("unverifiable", stamp)


def _boundaries(times: list[tuple[int, datetime, str]]) -> set[int]:
    ordered = sorted(times, key=lambda item: (item[1], item[0]))
    return {
        current[0] for previous, current in zip(ordered, ordered[1:], strict=False)
        if current[2] != previous[2] or (current[1] - previous[1]).total_seconds() > SESSION_GAP_SECONDS
    }


def _export_headers(paths: Iterable[Path]) -> dict[int, set[str]]:
    headers: dict[int, set[str]] = defaultdict(set)
    for path in paths:
        # SwC exports may use UTF-8 or Windows-1252. The header grammar is ASCII.
        with path.open(encoding="utf-8-sig", errors="surrogateescape") as stream:
            for line in stream:
                match = _HEADER.match(line.rstrip("\r\n"))
                if match:
                    headers[int(match[1])].add(match[2].strip())
    return headers


def audit_copy(path: Path, display_zone: str = "UTC", histories: Iterable[Path] = ()) -> dict:
    """Inspect a SQLite copy. Missing archives and ambiguous evidence stay unknown."""
    zone = pytz.timezone(display_zone)
    exports = _export_headers(histories)
    uri = path.resolve().as_uri() + "?mode=ro"
    counts: Counter[str] = Counter()
    calendar_changes = 0
    players: dict[int, list[tuple[int, TimeAssessment, str]]] = defaultdict(list)
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        has_archive = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='RawHands'").fetchone()
        archive = ("LEFT JOIN RawHands r ON r.handId=h.id" if has_archive else
                   "LEFT JOIN (SELECT NULL handId,NULL rawHand) r ON r.handId=h.id")
        rows = db.execute(
            f"""SELECT h.id,h.siteHandNo,h.startTime,g.currency,r.rawHand
                FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId
                JOIN Sites s ON s.id=g.siteId
                {archive}
                WHERE s.name='SealsWithClubs' ORDER BY h.id""",
        )
        assessments = {}
        currencies = {}
        for hand_id, group in groupby(rows, key=lambda row: row[0]):
            evidence = list(group)
            _, site_no, stored, currency, _ = evidence[0]
            archived = {value.strip() for row in evidence for number, value in _HEADER.findall(row[4] or "")
                        if int(number) == site_no}
            headers = exports.get(site_no, set()) | archived
            if len(headers) != 1:
                result = TimeAssessment("unverifiable")
            else:
                value = next(iter(headers))
                raw = f"SwCPoker Hand #{site_no}: - {value}"
                result = assess_time(site_no, stored, raw)
            assessments[hand_id] = result
            currencies[hand_id] = currency or "UNKNOWN"
            counts[result.status] += 1
            if result.expected and result.stored and (
                result.expected.astimezone(zone).date() != result.stored.astimezone(zone).date()
            ):
                calendar_changes += 1
        for hand_id, player_id in db.execute(
            """SELECT hp.handId,hp.playerId FROM HandsPlayers hp
               JOIN Hands h ON h.id=hp.handId WHERE h.id IN
               (SELECT h2.id FROM Hands h2 JOIN Gametypes g ON g.id=h2.gametypeId
                JOIN Sites s ON s.id=g.siteId WHERE s.name='SealsWithClubs')""",
        ):
            players[player_id].append((hand_id, assessments[hand_id], currencies[hand_id]))
    compared = skipped = changed = 0
    for entries in players.values():
        if any(result.expected is None or result.stored is None for _, result, _ in entries):
            skipped += 1
            continue
        compared += 1
        before = _boundaries([(hid, result.stored, currency) for hid, result, currency in entries if result.stored is not None])
        after = _boundaries([(hid, result.expected, currency) for hid, result, currency in entries if result.expected is not None])
        changed += len(before ^ after)
    return {
        "hands": {key: counts[key] for key in ("affected", "unaffected", "unverifiable")},
        "display_zone": display_zone,
        "calendar_day_changes": calendar_changes,
        "session_gap_seconds": SESSION_GAP_SECONDS,
        "players_compared": compared,
        "players_skipped_incomplete_evidence": skipped,
        "changed_session_boundary_markers": changed,
        "session_scope": "per-player SwC hands with complete evidence, ordered by UTC, split at currency changes",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="SQLite database copy")
    parser.add_argument("--display-zone", default="UTC", help="IANA display timezone")
    parser.add_argument("--histories", type=Path, action="append", default=[], help="Original SwC export (repeatable)")
    args = parser.parse_args()
    print(json.dumps(audit_copy(args.database, args.display_zone, args.histories), indent=2))


if __name__ == "__main__":
    main()
