#!/usr/bin/env python3
"""Compare an explicitly selected read-only snapshot with reviewed iPoker evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
from collections import Counter
from contextlib import closing, contextmanager
from decimal import Decimal
from pathlib import Path
from urllib.parse import unquote, urlsplit

FIELDS = ("rank", "buyin", "fee", "entry_currency", "prize", "prize_currency")
CURRENCIES = {"USD", "EUR", "GBP", "CAD", "AUD", "SEK", "NOK", "DKK"}


def fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def open_snapshot(path: Path) -> sqlite3.Connection:
    """Open a standalone, explicitly supplied snapshot without SQLite sidecars."""
    path = path.resolve(strict=True)
    if any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
        raise ValueError("Provide a closed standalone snapshot without SQLite sidecars")
    connection = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    connection.execute("PRAGMA query_only=ON")
    connection.row_factory = sqlite3.Row
    return connection


@contextmanager
def open_server_snapshot(backend: str, dsn: str):
    """Use a caller-selected server in a read-only, repeatable transaction."""
    if not dsn:
        raise ValueError("An explicit server DSN is required")
    if backend == "postgresql":
        import psycopg

        connection = psycopg.connect(dsn, autocommit=False)
    elif backend == "mysql":
        import pymysql

        url = urlsplit(dsn)
        if url.scheme not in ("mysql", "mariadb") or not url.hostname or not url.path[1:] or url.query or url.fragment:
            raise ValueError("Expected a mysql or mariadb URL with an explicit database")
        connection = pymysql.connect(host=url.hostname, port=url.port or 3306, user=unquote(url.username or ""),
                                     password=unquote(url.password or ""), database=unquote(url.path[1:]),
                                     charset="utf8mb4", autocommit=False)
    else:
        raise ValueError("Unsupported server backend")
    try:
        with closing(connection.cursor()) as cursor:
            if backend == "postgresql":
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            else:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                cursor.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
        yield connection
    finally:
        try:
            connection.rollback()
        finally:
            connection.close()


def identity(item: dict) -> tuple:
    return (item["site"], str(item["tournament"]), item["player"], item.get("entry_id"))


def validate(item: dict) -> None:
    if not all(isinstance(item.get(key), str) and item[key] for key in ("site", "player")):
        raise ValueError("Missing site or player")
    if not str(item.get("tournament", "")).isdigit() or int(item["tournament"]) <= 0:
        raise ValueError("Invalid native tournament number")
    if "entry_id" not in item:
        raise ValueError("Specify entry_id, including null when unavailable")
    for key in ("entry_id", "rank", "buyin", "fee", "prize", "total_cost", "total_awards",
                "entry_count", "extra_cost", "other_awards"):
        value = item.get(key)
        if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
            raise ValueError(f"{key} must be a nonnegative integer or null")
    for key in ("entry_currency", "prize_currency", "roi_currency"):
        if item.get(key) is not None and not isinstance(item[key], str):
            raise ValueError(f"Invalid {key}")


def lookup(connection, key: tuple, placeholder: str = "?") -> list[dict]:
    site, tournament, player, entry = key
    sql = (
        'SELECT tp.rank,tt.buyin,tt.fee,tt.currency AS entry_currency,'
        'tp.winnings AS prize,tp.winningsCurrency AS prize_currency,tp.entryId AS stored_entry,'
        '(SELECT COUNT(*) FROM Tourneys other WHERE other.tourneyTypeId=tt.id) AS shared_tournaments '
        'FROM TourneysPlayers tp JOIN Players p ON p.id=tp.playerId '
        'JOIN Tourneys t ON t.id=tp.tourneyId JOIN TourneyTypes tt ON tt.id=t.tourneyTypeId '
        'JOIN Sites s ON s.id=tt.siteId '
        'WHERE s.name=? AND p.siteId=tt.siteId AND t.siteTourneyNo=? AND p.name=?'
    )
    values = (site, int(tournament), player)
    if entry is not None:
        sql += ' AND tp.entryId=?'
        values += (entry,)
    with closing(connection.cursor()) as cursor:
        cursor.execute(sql.replace("?", placeholder), values)
        columns = [column[0] for column in cursor.description]
        return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]


def financials(item: dict, stored: dict) -> dict:
    """Only compute ROI from explicitly complete, compatible evidence."""
    currency = item.get("roi_currency")
    cost, awards = item.get("total_cost"), item.get("total_awards")
    reason = None
    if item.get("costs_complete") is not True or item.get("awards_complete") is not True:
        reason = "incomplete_costs_or_awards"
    elif currency not in CURRENCIES or currency != item.get("entry_currency") or currency != item.get("prize_currency"):
        reason = "incompatible_currency"
    elif stored.get("entry_currency") != currency or stored.get("prize_currency") != currency:
        reason = "stored_currency_mismatch"
    elif cost is None or awards is None or cost <= 0:
        reason = "missing_or_nonpositive_cost"
    else:
        costs_known = all(item.get(key) is not None for key in ("entry_count", "buyin", "fee", "extra_cost"))
        awards_known = all(item.get(key) is not None for key in ("prize", "other_awards"))
        costs_wrong = costs_known and (
            item["entry_count"] <= 0 or item["entry_count"] * (item["buyin"] + item["fee"]) + item["extra_cost"] != cost
        )
        awards_wrong = awards_known and item["prize"] + item["other_awards"] != awards
        if costs_wrong or awards_wrong:
            reason = "inconsistent_components"
    stored_profit = stored_roi = stored_cost = None
    if not reason:
        # A type only describes the base entry. Rebuys, add-ons and other
        # awards require separately verified components before comparing ROI.
        components = [item.get("entry_count"), item.get("extra_cost"), item.get("other_awards"),
                      stored.get("buyin"), stored.get("fee"), stored.get("prize")]
        if all(value is not None for value in components) and components[0] > 0:
            entries, extra, other, buyin, fee, prize = components
            stored_cost = entries * (buyin + fee) + extra
            if stored_cost > 0:
                stored_profit = prize + other - stored_cost
                stored_roi = str(Decimal(stored_profit) / Decimal(stored_cost))
    return {"currency": currency, "expected_profit": None if reason else awards - cost,
            "expected_roi": None if reason else str(Decimal(awards - cost) / Decimal(cost)),
            "expected_cost": None if reason else cost, "stored_cost": stored_cost,
            "stored_profit": stored_profit, "stored_roi": stored_roi,
            "profit_delta": awards - cost - stored_profit if stored_profit is not None else None,
            "excluded_reason": reason}


def assess(connection, key: tuple, items: list[dict], placeholder: str = "?") -> dict:
    # Repeated session headers contribute one observation, never repeated prizes.
    unique = {json.dumps({**item, "entry_id": key[3]}, sort_keys=True) for item in items}
    public_key = {"site": key[0], "tournament": key[1],
                  "player_ref": hashlib.sha256(key[2].encode()).hexdigest()[:16], "entry_id": key[3]}
    finding = {"identity": public_key, "evidence_records": len(items)}
    if len(unique) != 1:
        return {**finding, "outcome": "unresolved", "reason": "conflicting_evidence"}
    rows = lookup(connection, key, placeholder)
    if len(rows) != 1:
        return {**finding, "outcome": "unresolved", "reason": "missing_match" if not rows else "ambiguous_match"}
    expected, stored = items[0], rows[0]
    if key[3] is None and stored["stored_entry"] not in (None, 1):
        return {**finding, "outcome": "unresolved", "reason": "unverified_entry"}
    # Missing evidence remains unknown, even when the stored value is zero.
    unknown = [field for field in FIELDS if expected.get(field) is None or stored.get(field) is None]
    changes = {field: {"stored": stored[field], "expected": expected[field]}
               for field in FIELDS if field not in unknown and stored[field] != expected[field]}
    for field in ("buyin", "fee", "prize"):
        unit = "prize_currency" if field == "prize" else "entry_currency"
        if field in changes:
            changes[field]["delta_minor"] = (
                expected[field] - stored[field]
                if stored.get(unit) == expected.get(unit) and stored.get(unit) in CURRENCIES else None
            )
    outcome = "different" if changes else "unresolved" if unknown else "unchanged"
    return {**finding, "outcome": outcome, "differences": changes, "unknown_fields": unknown,
            "entry_match": "unique_unnumbered" if any(item["entry_id"] is None for item in items) else "explicit",
            "shared_tournaments": stored["shared_tournaments"], "financials": financials(expected, stored)}


def audit(connection, evidence: list[dict], placeholder: str = "?") -> dict:
    groups: dict[tuple, list[dict]] = {}
    for item in evidence:
        validate(item)
        key = identity(item)
        if key[3] is None:
            rows = lookup(connection, key, placeholder)
            if len(rows) == 1 and rows[0]["stored_entry"] == 1:
                key = (*key[:3], 1)
        groups.setdefault(key, []).append(item)
    findings = [assess(connection, key, items, placeholder) for key, items in groups.items()]
    counts = Counter(item["outcome"] for item in findings)
    totals: dict[str, dict] = {}
    for finding in findings:
        finance = finding.get("financials") or {}
        if finance.get("profit_delta") is None:
            continue
        currency = finance["currency"]
        total = totals.setdefault(currency, {"entries": 0, "profit_delta": 0, "stored_profit": 0,
                                             "expected_profit": 0, "stored_cost": 0, "expected_cost": 0})
        total["entries"] += 1
        for field in ("profit_delta", "stored_profit", "expected_profit", "stored_cost", "expected_cost"):
            total[field] += finance[field]
    for total in totals.values():
        for prefix in ("stored", "expected"):
            total[prefix + "_roi"] = str(Decimal(total[prefix + "_profit"]) / Decimal(total[prefix + "_cost"]))
    return {"counts": {name: counts[name] for name in ("different", "unchanged", "unresolved")},
            "comparable_profit_deltas": totals, "findings": findings}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--snapshot", type=Path)
    source.add_argument("--server", choices=("postgresql", "mysql"), help="DSN in FPDB_1661_AUDIT_DSN")
    parser.add_argument("--evidence", type=Path, required=True, help="Reviewed JSON evidence array")
    args = parser.parse_args()
    before = fingerprint(args.snapshot) if args.snapshot else None
    evidence = json.loads(args.evidence.read_text(encoding="utf8"))
    if not isinstance(evidence, list):
        raise ValueError("Evidence must be a JSON array")
    if args.snapshot:
        with closing(open_snapshot(args.snapshot)) as connection:
            report = audit(connection, evidence)
    else:
        with open_server_snapshot(args.server, os.environ.get("FPDB_1661_AUDIT_DSN", "")) as connection:
            report = audit(connection, evidence, "%s")
    if args.snapshot and fingerprint(args.snapshot) != before:
        raise RuntimeError("Snapshot changed during audit")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
