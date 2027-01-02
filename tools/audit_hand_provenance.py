#!/usr/bin/env python3
"""Audit an explicitly supplied SQLite snapshot without opening it for writing."""

import argparse
import errno
import hashlib
import json
import os
import sqlite3
import stat
import sys
from pathlib import Path

MAX_EVIDENCE_LINE_BYTES = 65536
_CHECK_SNAPSHOT_CONTENT = True
_CHECK_EVIDENCE_CONTENT = os.name == "nt"


class AuditError(Exception):
    """A safe, path-free diagnostic."""


def _snapshot_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as snapshot:
        for chunk in iter(lambda: snapshot.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.digest()


def _snapshot_state(path):
    for suffix in ("-wal", "-journal"):
        sidecar = Path(str(path) + suffix)
        if sidecar.exists() and sidecar.stat().st_size:
            raise AuditError("Snapshot has a nonempty journal or WAL")
    before = path.stat()
    content = _snapshot_digest(path) if _CHECK_SNAPSHOT_CONTENT else None
    after = path.stat()
    def identity(stat):
        return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns

    if identity(before) != identity(after):
        raise AuditError("Snapshot changed during the audit")
    return identity(after), content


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
    if db.execute("SELECT id FROM Hands WHERE id=?", (hand_id,)).fetchone() is None:
        return None
    room = identifier = None
    if can_compare_room:
        row = db.execute(
            "SELECT s.name FROM Hands h LEFT JOIN Gametypes g ON g.id=h.gametypeId "
            "LEFT JOIN Sites s ON s.id=g.siteId WHERE h.id=?", (hand_id,)
        ).fetchone()
        room = row[0] if row else None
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


def _stored_room_claim(raw):
    record = json.loads(raw, object_pairs_hook=_unique_evidence_keys, parse_constant=_invalid_json_constant)
    if not isinstance(record, dict):
        raise ValueError
    version = record.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version != 1:
        raise ValueError
    room, reason = record.get("room"), record.get("reason")
    if "room" not in record or (room is not None and not isinstance(room, str)):
        raise ValueError
    if reason not in ("declared", "explicit_header", "format_compatibility", "conflicting_evidence",
                      "missing_evidence", "unsupported_room", "conversion_requires_storage", "unverified_declaration"):
        raise ValueError
    for key in ("network", "id_namespace", "format_version", "producer"):
        if key not in record or (record[key] is not None and not isinstance(record[key], str)):
            raise ValueError
    if not isinstance(record.get("text_format"), str) or record.get("kind") not in ("native", "converted", "unknown"):
        raise ValueError
    evidence = record.get("evidence")
    if not isinstance(evidence, list) or not all(isinstance(item, str) for item in evidence):
        raise ValueError
    identifier = record.get("source_hand_id")
    if identifier is not None and (not isinstance(identifier, str) or not identifier
                                   or len(identifier.encode("utf-8")) > 512 or "\0" in identifier):
        raise ValueError
    return room, reason


def _stored_provenance(db, tables):
    """Compare recorded room claims with the stored site without exposing either."""
    counts = {
        "coverage": "unavailable", "confidence": "declaration-based candidates", "missing": 0, "invalid": 0,
        "unverifiable": 0, "compared": 0, "room_mismatch_candidates": 0,
    }
    if not _available(tables, {"hands": "sourceprovenance gametypeid", "gametypes": "id siteid", "sites": "id name"}):
        return counts
    counts["coverage"] = "available"
    # Bound the amount of untrusted JSON read from each row. A too-large
    # record remains distinguishable from a missing record.
    encoding = db.execute("PRAGMA encoding").fetchone()[0]
    rows = db.execute(
        "SELECT typeof(h.sourceProvenance), length(CAST(h.sourceProvenance AS BLOB)), "
        "CASE WHEN typeof(h.sourceProvenance)='text' AND length(CAST(h.sourceProvenance AS BLOB))<=65536 "
        "THEN CAST(h.sourceProvenance AS BLOB) END, s.name "
        "FROM Hands h LEFT JOIN Gametypes g ON g.id=h.gametypeId LEFT JOIN Sites s ON s.id=g.siteId"
    )
    for storage, size, raw, site in rows:
        if size is None:
            counts["missing"] += 1
            continue
        try:
            if storage != "text" or raw is None:
                raise ValueError
            decoded = raw.decode(encoding)
            if len(decoded) > 16384:
                raise ValueError
            room, reason = _stored_room_claim(decoded)
        except (ValueError, TypeError, RecursionError, UnicodeError):
            counts["invalid"] += 1
            continue
        room_key, site_key = _room_key(room), _room_key(site)
        if reason not in ("declared", "explicit_header") or not room_key or not site_key:
            counts["unverifiable"] += 1
            continue
        counts["compared"] += 1
        if room_key != site_key:
            counts["room_mismatch_candidates"] += 1
    return counts


def _open_evidence(path):
    if sys.platform != "win32":
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
        return os.fdopen(os.open(path, flags), "rb")

    # Deny concurrent writers while allowing replacement to be detected by
    # the final pathname identity check.
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL
    handle = create(str(path), 0x80000000, 0x00000001 | 0x00000004, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise AuditError("Evidence cannot be opened safely")
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    except OSError:
        close(handle)
        raise AuditError("Evidence cannot be opened safely") from None
    return os.fdopen(fd, "rb")


def _evidence_identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _evidence_unchanged(evidence, path, before, digest):
    try:
        def unchanged_metadata():
            descriptor, named = os.fstat(evidence.fileno()), path.stat()
            return before == _evidence_identity(descriptor) and (descriptor.st_dev, descriptor.st_ino) == (named.st_dev, named.st_ino)

        if not unchanged_metadata():
            return False
        if digest is None:
            return True
        # Windows ctime can be creation time. Compare the bytes read
        # against a second pass even when timestamps were restored.
        evidence.seek(0)
        current = hashlib.sha256()
        for chunk in iter(lambda: evidence.read(1024 * 1024), b""):
            current.update(chunk)
        return (current.digest() == digest.digest()
                and unchanged_metadata())
    except OSError:
        return False


def _evidence_lines(evidence_path):
    path = Path(evidence_path)
    if not path.is_file():
        raise AuditError("Evidence must be a regular file")
    # A regular file can be replaced by a FIFO after is_file(). Do not block
    # opening it, and verify the opened descriptor before reading.
    with _open_evidence(path) as evidence:
        initial = os.fstat(evidence.fileno())
        if not stat.S_ISREG(initial.st_mode):
            raise AuditError("Evidence must be a regular file")
        before = _evidence_identity(initial)
        digest = hashlib.sha256() if _CHECK_EVIDENCE_CONTENT else None
        for raw in iter(lambda: evidence.readline(MAX_EVIDENCE_LINE_BYTES + 1), b""):
            if digest is not None:
                digest.update(raw)
            if len(raw) > MAX_EVIDENCE_LINE_BYTES:
                raise AuditError("Invalid or repeated evidence record")
            try:
                line = raw.decode("utf-8")
            except UnicodeError:
                raise AuditError("Invalid or repeated evidence record") from None
            if line.strip():
                yield line
        if not _evidence_unchanged(evidence, path, before, digest):
            raise AuditError("Evidence changed during the audit")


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
        stored = _lookup_evidence(db, hand_id, can_compare_room, can_compare_id)
        if stored is None:
            result["unverifiable"] += 1
            counts["unverifiable"] += 1
            continue
        actual_room, actual_id = stored
        room_key, actual_room_key = _room_key(room), _room_key(actual_room)
        comparable_room = room_key is not None and actual_room_key is not None
        comparable_id = expected is not None and actual_id is not None
        if comparable_room or comparable_id:
            result["matched"] += 1
            counts["matched"] += 1
        else:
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
        independent = _evidence(db, tables, evidence)
    finally:
        db.close()
    if _snapshot_state(path) != before:
        raise AuditError("Snapshot changed during the audit")
    return {
        "report_version": 1,
        "engine": "sqlite",
        "schema_version": version,
        "checks": checks,
        "stored_provenance": stored_provenance,
        "independent_evidence": independent,
        "limitations": [
            "Repeated IDs across rooms and multiple hero seats can be legitimate.",
            "Player and tournament site mismatches are candidates for review.",
            "ID mismatches may reflect representation or truncation and require independent originals.",
            "Unstored hands and missing originals cannot be recovered from SQL.",
            "Explicit room conflicts rely on the supplied evidence being independently verified.",
            "Stored provenance room mismatches are candidates; aliases and declarations require independent review.",
        ],
    }


def summarize(report):
    lines = [f"Engine: {report['engine']}; schema version: {report['schema_version']}"]
    for name, check in report["checks"].items():
        lines.append(f"{name}: {check['count']} ({check['confidence']}, {check['coverage']})")
    stored = report["stored_provenance"]
    lines.append(f"Stored provenance: {stored['compared']} ({stored['confidence']}, {stored['coverage']})")
    lines.append("Stored provenance counts: " + json.dumps(stored, sort_keys=True))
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
