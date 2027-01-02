#!/usr/bin/env python3
"""Audit an explicitly supplied SQLite snapshot without opening it for writing."""

import argparse
import errno
import json
import sqlite3
import sys
from pathlib import Path

if __package__ in (None, ""):
    # Support invoking this tool directly from any working directory.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fpdb_3_legacy.hand_provenance import MAX_PROVENANCE_BYTES, decode_hand_provenance

MAX_EVIDENCE_LINE_BYTES = 65536
SQLITE_HEADER = b"SQLite format 3\x00"
_AMBIGUOUS = object()


class AuditError(Exception):
    """A safe, path-free diagnostic."""


def _file_state(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _snapshot_state(path):
    for suffix in ("-wal", "-journal", "-shm"):
        sidecar = Path(str(path) + suffix)
        if sidecar.is_symlink():
            raise AuditError("Snapshot has a SQLite sidecar")
        if not sidecar.exists():
            continue
        if suffix in ("-wal", "-journal") and sidecar.stat().st_size:
            raise AuditError("Snapshot has a nonempty journal or WAL")
        raise AuditError("Snapshot has a SQLite sidecar")
    return _file_state(path)


def _columns(db):
    tables = {}
    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'"):
        tables[name.casefold()] = {
            row[0].casefold() for row in db.execute("SELECT name FROM pragma_table_info(?)", (name,))
        }
    return tables


def _available(tables, required):
    return all(set(columns.split()) <= tables.get(table, set()) for table, columns in required.items())


def _checks(db, tables):
    checks = {}

    def count(name, required, sql, confidence):
        if not _available(tables, required):
            checks[name] = {"coverage": "unavailable", "confidence": confidence, "count": None}
            return
        # SQL is supplied exclusively by the fixed queries below.
        # nosemgrep
        checks[name] = {"coverage": "complete", "confidence": confidence, "count": db.execute(sql).fetchone()[0]}

    count("hands", {"hands": "id"}, "SELECT COUNT(*) FROM Hands", "coverage")
    count(
        "missing_hand_game",
        {"hands": "gametypeid", "gametypes": "id"},
        "SELECT COUNT(*) FROM Hands h LEFT JOIN Gametypes g ON g.id=h.gametypeId "
        "WHERE h.gametypeId IS NOT NULL AND g.id IS NULL",
        "relationship_conflict",
    )
    count(
        "missing_game_site",
        {"gametypes": "siteid", "sites": "id"},
        "SELECT COUNT(*) FROM Gametypes g LEFT JOIN Sites s ON s.id=g.siteId "
        "WHERE g.siteId IS NOT NULL AND s.id IS NULL",
        "relationship_conflict",
    )
    count(
        "missing_hand_player_handid",
        {"handsplayers": "handid", "hands": "id"},
        "SELECT COUNT(*) FROM HandsPlayers hp LEFT JOIN Hands h ON h.id=hp.handId "
        "WHERE hp.handId IS NOT NULL AND h.id IS NULL",
        "relationship_conflict",
    )
    count(
        "missing_hand_player_playerid",
        {"handsplayers": "playerid", "players": "id"},
        "SELECT COUNT(*) FROM HandsPlayers hp LEFT JOIN Players p ON p.id=hp.playerId "
        "WHERE hp.playerId IS NOT NULL AND p.id IS NULL",
        "relationship_conflict",
    )
    count(
        "player_site_mismatch",
        {"handsplayers": "handid playerid", "hands": "id gametypeid", "gametypes": "id siteid", "players": "id siteid"},
        "SELECT COUNT(*) FROM HandsPlayers hp JOIN Hands h ON h.id=hp.handId "
        "JOIN Gametypes g ON g.id=h.gametypeId JOIN Players p ON p.id=hp.playerId "
        "WHERE p.siteId IS NOT NULL AND g.siteId IS NOT NULL AND p.siteId<>g.siteId",
        "candidate",
    )
    count(
        "cross_site_id_groups",
        {"hands": "sitehandno gametypeid", "gametypes": "id siteid"},
        "SELECT COUNT(*) FROM (SELECT h.siteHandNo FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId "
        "WHERE h.siteHandNo IS NOT NULL GROUP BY h.siteHandNo HAVING COUNT(DISTINCT g.siteId)>1)",
        "candidate",
    )
    count(
        "same_site_id_groups",
        {"hands": "sitehandno gametypeid", "gametypes": "id siteid"},
        "SELECT COUNT(*) FROM (SELECT h.siteHandNo,g.siteId FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId "
        "WHERE h.siteHandNo IS NOT NULL GROUP BY h.siteHandNo,g.siteId HAVING COUNT(*)>1)",
        "descriptive",
    )
    count(
        "same_site_id_and_seat_groups",
        {"hands": "sitehandno gametypeid heroseat", "gametypes": "id siteid"},
        "SELECT COUNT(*) FROM (SELECT h.siteHandNo,g.siteId,h.heroSeat FROM Hands h "
        "JOIN Gametypes g ON g.id=h.gametypeId WHERE h.siteHandNo IS NOT NULL "
        "GROUP BY h.siteHandNo,g.siteId,h.heroSeat HAVING COUNT(*)>1)",
        "candidate",
    )
    count(
        "missing_player_site",
        {"players": "siteid", "sites": "id"},
        "SELECT COUNT(*) FROM Players p LEFT JOIN Sites s ON s.id=p.siteId WHERE p.siteId IS NOT NULL AND s.id IS NULL",
        "relationship_conflict",
    )
    count(
        "missing_tourney_type",
        {"tourneys": "tourneytypeid", "tourneytypes": "id"},
        "SELECT COUNT(*) FROM Tourneys t LEFT JOIN TourneyTypes tt ON tt.id=t.tourneyTypeId "
        "WHERE t.tourneyTypeId IS NOT NULL AND tt.id IS NULL",
        "relationship_conflict",
    )
    count(
        "hand_tourney_site_mismatch",
        {
            "hands": "tourneyid gametypeid",
            "gametypes": "id siteid",
            "tourneys": "id tourneytypeid",
            "tourneytypes": "id siteid",
        },
        "SELECT COUNT(*) FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId "
        "JOIN Tourneys t ON t.id=h.tourneyId JOIN TourneyTypes tt ON tt.id=t.tourneyTypeId "
        "WHERE g.siteId IS NOT NULL AND tt.siteId IS NOT NULL AND g.siteId<>tt.siteId",
        "candidate",
    )
    count(
        "missing_hand_tourney",
        {"hands": "tourneyid", "tourneys": "id"},
        "SELECT COUNT(*) FROM Hands h LEFT JOIN Tourneys t ON t.id=h.tourneyId "
        "WHERE h.tourneyId IS NOT NULL AND t.id IS NULL",
        "relationship_conflict",
    )
    # These are fixed schema names. Older databases may lack some tables.
    for table in ("HandsActions", "HandsSituations", "HandsStove", "HandStates",
                  "HandsCashout", "HandsShowdown"):
        count(
            "missing_hand_" + table.casefold(),
            {table.casefold(): "handid", "hands": "id"},
            f"SELECT COUNT(*) FROM {table} c LEFT JOIN Hands h ON h.id=c.handId "
            "WHERE c.handId IS NOT NULL AND h.id IS NULL",  # nosec B608
            "relationship_conflict",
        )
    count(
        "missing_tourney_player_tourney",
        {"tourneysplayers": "tourneyid", "tourneys": "id"},
        "SELECT COUNT(*) FROM TourneysPlayers tp LEFT JOIN Tourneys t ON t.id=tp.tourneyId "
        "WHERE tp.tourneyId IS NOT NULL AND t.id IS NULL",
        "relationship_conflict",
    )
    count(
        "missing_tourney_player_player",
        {"tourneysplayers": "playerid", "players": "id"},
        "SELECT COUNT(*) FROM TourneysPlayers tp LEFT JOIN Players p ON p.id=tp.playerId "
        "WHERE tp.playerId IS NOT NULL AND p.id IS NULL",
        "relationship_conflict",
    )
    count(
        "action_without_hand_player",
        {"handsactions": "handid playerid", "handsplayers": "handid playerid", "hands": "id", "players": "id"},
        "SELECT COUNT(*) FROM HandsActions a JOIN Hands h ON h.id=a.handId JOIN Players p ON p.id=a.playerId "
        "WHERE NOT EXISTS (SELECT 1 FROM HandsPlayers hp WHERE hp.handId=a.handId AND hp.playerId=a.playerId)",
        "candidate",
    )
    return checks


def _unique_evidence_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _invalid_json_constant(value):
    raise ValueError


def _evidence_record(line, seen):
    try:
        item = json.loads(line, object_pairs_hook=_unique_evidence_keys, parse_constant=_invalid_json_constant)
        hand_id = item["hand_id"]
        if not isinstance(hand_id, int) or isinstance(hand_id, bool) or not -(2**63) <= hand_id < 2**63 or hand_id in seen:
            raise ValueError
        room = item.get("room")
        confidence = item.get("confidence", "candidate")
        expected = item.get("expected_legacy_id")
        if confidence not in ("explicit", "candidate") or (room is not None and not isinstance(room, str)):
            raise ValueError
        if room is not None and not room.strip():
            raise ValueError
        if expected is not None and (not isinstance(expected, (str, int)) or isinstance(expected, bool)):
            raise ValueError
        seen.add(hand_id)
        return hand_id, room, confidence, expected
    except (ValueError, KeyError, TypeError, RecursionError):
        raise AuditError("Invalid or repeated evidence record") from None


def _lookup_evidence(db, hand_id, can_compare_room, can_compare_id):
    hands = db.execute("SELECT id FROM Hands WHERE id=? LIMIT 2", (hand_id,)).fetchall()
    if not hands:
        return None
    if len(hands) != 1:
        return _AMBIGUOUS
    room = identifier = None
    if can_compare_room:
        rows = db.execute(
            "SELECT s.name FROM Hands h LEFT JOIN Gametypes g ON g.id=h.gametypeId "
            "LEFT JOIN Sites s ON s.id=g.siteId WHERE h.id=? LIMIT 2", (hand_id,)
        ).fetchall()
        if len(rows) != 1:
            return _AMBIGUOUS
        room = rows[0][0]
    if can_compare_id:
        row = db.execute("SELECT siteHandNo FROM Hands WHERE id=?", (hand_id,)).fetchone()
        identifier = row[0] if row else None
    return room, identifier


def _room_key(value):
    # Match the case-insensitive room identifiers used by provenance resolution.
    # Keep distinct skins and generic format names separate.
    if not isinstance(value, str):
        return None
    return value.strip().casefold() or None


def _evidence_lines(evidence_path):
    path = Path(evidence_path)
    if not path.is_file():
        raise AuditError("Evidence must be a regular file")
    with path.open("rb") as evidence:
        for raw in iter(lambda: evidence.readline(MAX_EVIDENCE_LINE_BYTES + 1), b""):
            if len(raw) > MAX_EVIDENCE_LINE_BYTES:
                raise AuditError("Invalid or repeated evidence record")
            try:
                line = raw.decode("utf-8")
            except UnicodeError:
                raise AuditError("Invalid or repeated evidence record") from None
            if line.strip():
                yield line


def _evidence(db, tables, evidence_path):
    def counters():
        return {"matched": 0, "unverifiable": 0, "room_conflicts": 0, "id_mismatches": 0}

    result = {
        "coverage": "not_supplied",
        "matched": 0,
        "unverifiable": 0,
        "explicit_room_conflicts": 0,
        "room_candidates": 0,
        "possible_id_mismatches": 0,
        "id_mismatch_candidates": 0,
        "by_confidence": {"explicit": counters(), "candidate": counters()},
        "coverage_details": {
            "records": 0, "missing_hand_ids": 0, "ambiguous_lookups": 0,
            "without_comparable_fields": 0, "comparable_hand_ids": 0,
        },
    }
    if evidence_path is None:
        return result
    result["coverage"] = "supplied"
    if not _available(tables, {"hands": "id"}):
        result["coverage"] = "unavailable"
        return result
    can_compare_id = _available(tables, {"hands": "sitehandno"})
    can_compare_room = _available(
        tables, {"hands": "gametypeid", "gametypes": "id siteid", "sites": "id name"}
    )
    seen = set()
    for line in _evidence_lines(evidence_path):
        hand_id, room, confidence, expected = _evidence_record(line, seen)
        counts = result["by_confidence"][confidence]
        coverage = result["coverage_details"]
        coverage["records"] += 1
        stored = _lookup_evidence(db, hand_id, can_compare_room, can_compare_id)
        if stored is None or stored is _AMBIGUOUS:
            coverage["missing_hand_ids" if stored is None else "ambiguous_lookups"] += 1
            result["unverifiable"] += 1
            counts["unverifiable"] += 1
            continue
        actual_room, actual_id = stored
        room_key, actual_room_key = _room_key(room), _room_key(actual_room)
        comparable_room = room_key is not None and actual_room_key is not None
        comparable_id = expected is not None and actual_id is not None
        if comparable_room or comparable_id:
            coverage["comparable_hand_ids"] += 1
            result["matched"] += 1
            counts["matched"] += 1
        else:
            coverage["without_comparable_fields"] += 1
            result["unverifiable"] += 1
            counts["unverifiable"] += 1
        if comparable_room and room_key != actual_room_key:
            counts["room_conflicts"] += 1
            key = "explicit_room_conflicts" if confidence == "explicit" else "room_candidates"
            result[key] += 1
        if comparable_id and str(expected) != str(actual_id):
            counts["id_mismatches"] += 1
            key = "possible_id_mismatches" if confidence == "explicit" else "id_mismatch_candidates"
            result[key] += 1
    return result


def _evidence_snapshot(evidence):
    if evidence is None:
        return None, None
    path = Path(evidence).resolve(strict=True)
    if not path.is_file():
        raise AuditError("Evidence must be a regular file")
    return path, _file_state(path)


def _stored_provenance(db, tables):
    """Count stored evidence states without exporting records or identifiers."""
    counts = dict.fromkeys(("historical_unknown", "resolved", "unresolved", "invalid"), 0)
    if not _available(tables, {"hands": "sourceprovenance sourceresolved"}):
        return {"coverage": "unavailable", "counts": None}
    # Do not materialize oversized records from a damaged database.
    query = (
        "SELECT CASE WHEN length(CAST(sourceProvenance AS BLOB)) > ? THEN '' "
        "ELSE sourceProvenance END, sourceResolved FROM Hands"
    )
    for payload, flag in db.execute(query, (MAX_PROVENANCE_BYTES,)):
        if payload is None and flag is None:
            counts["historical_unknown"] += 1
            continue
        try:
            decision = decode_hand_provenance(payload)
            if type(flag) is not int or flag not in (0, 1) or bool(flag) != decision.resolved:
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError):
            counts["invalid"] += 1
        else:
            counts["resolved" if decision.resolved else "unresolved"] += 1
    return {"coverage": "complete", "counts": counts}


def _stored_room_comparison(db, tables):
    """Compare resolved declarations with the stored game site at hand grain."""
    required = {"hands": "gametypeid sourceprovenance sourceresolved",
                "gametypes": "id siteid", "sites": "id name"}
    if not _available(tables, required):
        return {"coverage": "unavailable", "counts": None}
    counts = dict.fromkeys(("consistent", "mismatch_candidate", "unverifiable", "ambiguous"), 0)
    # Group the lookup tables first so duplicate IDs cannot multiply hands.
    query = """
        SELECT CASE WHEN length(CAST(h.sourceProvenance AS BLOB)) > ? THEN ''
                    ELSE h.sourceProvenance END, g.n, s.n, s.name
        FROM Hands h
        LEFT JOIN (SELECT id, COUNT(*) n, MIN(siteId) siteId FROM Gametypes GROUP BY id) g ON g.id=h.gametypeId
        LEFT JOIN (SELECT id, COUNT(*) n, MIN(name) name FROM Sites GROUP BY id) s ON s.id=g.siteId
        WHERE h.sourceResolved=1
    """
    for payload, games, sites, name in db.execute(query, (MAX_PROVENANCE_BYTES,)):
        try:
            decision = decode_hand_provenance(payload)
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if not decision.resolved:
            continue
        if (games or 0) > 1 or (sites or 0) > 1:
            counts["ambiguous"] += 1
        elif not _room_key(name):
            counts["unverifiable"] += 1
        elif _room_key(decision.room) != _room_key(name):
            counts["mismatch_candidate"] += 1
        else:
            counts["consistent"] += 1
    return {"coverage": "complete", "counts": counts}


def audit_snapshot(database, evidence=None):
    try:
        path = Path(database).resolve(strict=True)
    except RuntimeError:
        raise AuditError("Snapshot path contains a symlink loop") from None
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise AuditError("Snapshot path contains a symlink loop") from None
        raise
    if not path.is_file():
        raise AuditError("An explicit SQLite snapshot file is required")
    before = _snapshot_state(path)
    # SQLite accepts an empty file as a new database. An audit needs an
    # existing snapshot, so do not report an empty file as a successful audit.
    with path.open("rb") as snapshot:
        if snapshot.read(len(SQLITE_HEADER)) != SQLITE_HEADER:
            raise AuditError("An existing SQLite snapshot is required")
    evidence_path, evidence_before = _evidence_snapshot(evidence)
    uri = path.as_uri() + "?mode=ro&immutable=1"
    db = sqlite3.connect(uri, uri=True)
    try:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        tables = _columns(db)
        version = None
        if _available(tables, {"settings": "version"}):
            row = db.execute("SELECT version FROM Settings LIMIT 1").fetchone()
            if row and isinstance(row[0], int):
                version = row[0]
        checks = _checks(db, tables)
        stored_provenance = _stored_provenance(db, tables)
        stored_room_comparison = _stored_room_comparison(db, tables)
        independent = _evidence(db, tables, evidence_path)
    finally:
        db.close()
    if _snapshot_state(path) != before:
        raise AuditError("Snapshot changed during the audit")
    if evidence_path is not None and _file_state(evidence_path) != evidence_before:
        raise AuditError("Evidence changed during the audit")
    return {
        "report_version": 3,
        "engine": "sqlite",
        "schema_version": version,
        "checks": checks,
        "stored_provenance": stored_provenance,
        "stored_room_comparison": stored_room_comparison,
        "independent_evidence": independent,
        "limitations": [
            "Repeated IDs across rooms and multiple hero seats can be legitimate.",
            "Player and tournament site mismatches are candidates for review.",
            "ID mismatches may reflect representation or truncation and require independent originals.",
            "Unstored hands and missing originals cannot be recovered from SQL.",
            "Explicit room conflicts rely on the supplied evidence being independently verified.",
            "Matched evidence counts comparable records, including conflicts. Ambiguous lookups remain unverifiable.",
            "Stored provenance validation checks record structure and the resolved flag, not independent origin proof.",
            "A declared room differing from the stored site is a candidate; aliases require independent review.",
        ],
    }


def summarize(report):
    lines = [f"Engine: {report['engine']}; schema version: {report['schema_version']}"]
    for name, check in report["checks"].items():
        lines.append(f"{name}: {check['count']} ({check['confidence']}, {check['coverage']})")
    lines.append("Stored provenance: " + json.dumps(report["stored_provenance"], sort_keys=True))
    lines.append("Stored room comparison: " + json.dumps(report["stored_room_comparison"], sort_keys=True))
    lines.append("Independent evidence: " + json.dumps(report["independent_evidence"], sort_keys=True))
    lines.extend(report["limitations"])
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, help="Explicit closed SQLite snapshot")
    parser.add_argument("--evidence", help="Optional independently verified JSONL evidence")
    parser.add_argument("--format", choices=("json", "text"), default="text")
    args = parser.parse_args(argv)
    try:
        report = audit_snapshot(args.database, args.evidence)
    except AuditError as exc:
        print(f"Audit failed safely. {exc}.", file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error, UnicodeError, ValueError, OverflowError, RuntimeError):
        print("Audit failed safely. Verify the explicit snapshot and evidence inputs.", file=sys.stderr)
        return 1
    print(json.dumps(report, sort_keys=True) if args.format == "json" else summarize(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
