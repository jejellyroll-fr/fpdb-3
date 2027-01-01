#!/usr/bin/env python3
"""Preview GGPoker re-entry discrepancies on an explicitly supplied SQLite copy."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

from tools.audit_ipoker_results_1661 import CURRENCIES, fingerprint, open_snapshot


def _validate(item: dict) -> tuple[str, str]:
    if not isinstance(item, dict) or not isinstance(item.get("player"), str) or not item["player"]:
        raise ValueError("A player is required")
    tournament = str(item.get("tournament", ""))
    if not tournament.isascii() or not tournament.isdigit() or int(tournament) <= 0:
        raise ValueError("A positive tournament ID is required")
    for field in ("paid_entries", "buyin", "fee", "prize", "rank"):
        value = item.get(field)
        if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
            raise ValueError("Amounts and entry counts must be nonnegative integers or null")
    if item.get("paid_entries") == 0:
        raise ValueError("Paid entries must be positive")
    if item.get("rank") == 0:
        raise ValueError("Rank must be positive or null")
    for field in ("currency", "prize_currency"):
        if item.get(field) is not None and not isinstance(item[field], str):
            raise ValueError("Invalid currency")
    if item.get("standard_entries_only") is not None and not isinstance(item["standard_entries_only"], bool):
        raise ValueError("Invalid cost evidence")
    return str(int(tournament)), item["player"]


def _stored(connection: sqlite3.Connection, tournament: str, player: str) -> list[dict]:
    rows = connection.execute(
        "SELECT t.id AS tournament_id, tp.entryId, tp.rank, tt.buyin, tt.fee, "
        "tt.currency, tt.knockout, tt.koBounty, tp.koCount, tp.koWinnings, "
        "tp.winnings, tp.winningsCurrency AS prize_currency "
        "FROM TourneysPlayers tp JOIN Players p ON p.id=tp.playerId "
        "JOIN Tourneys t ON t.id=tp.tourneyId JOIN TourneyTypes tt ON tt.id=t.tourneyTypeId "
        "JOIN Sites s ON s.id=tt.siteId "
        "WHERE s.name='GGPoker' AND p.siteId=tt.siteId AND t.siteTourneyNo=? AND p.name=? "
        "ORDER BY tp.entryId, tp.id",
        (tournament, player),
    ).fetchall()
    return [dict(row) for row in rows]


def _profit(entries, buyin, fee, prize, currency, prize_currency, standard):
    if (standard is not True or currency not in CURRENCIES or currency != prize_currency
            or any(value is None for value in (entries, buyin, fee, prize))):
        return None
    cost = entries * (buyin + fee)
    return {"currency": currency, "cost": cost, "prize": prize, "profit": prize - cost}


def _assess(connection, key, evidence):
    tournament, player = key
    identity = {"tournament": tournament, "player_ref": hashlib.sha256(player.encode()).hexdigest()[:16]}
    base = {"identity": identity, "evidence_records": len(evidence)}
    canonical = [{**item, "tournament": tournament} for item in evidence]
    if len({json.dumps(item, sort_keys=True) for item in canonical}) != 1:
        return {**base, "outcome": "unresolved", "reason": "conflicting_evidence"}
    expected = canonical[0]
    rows = _stored(connection, tournament, player)
    if not rows:
        return {**base, "outcome": "unresolved", "reason": "missing_match"}
    ids = [row["entryId"] for row in rows]
    if len({row["tournament_id"] for row in rows}) != 1 or len(set(ids)) != len(ids) or (
        None in ids and len(ids) != 1
    ) or any(entry is not None and (not isinstance(entry, int) or isinstance(entry, bool) or entry != index)
             for index, entry in enumerate(ids, 1)):
        return {**base, "outcome": "unresolved", "reason": "ambiguous_match"}
    # A legacy unnumbered row is one stored row, not evidence of one actual entry.
    count = len(rows)
    currencies = {(row["currency"], row["prize_currency"]) for row in rows}
    amounts = {(row["buyin"], row["fee"]) for row in rows}
    prize = (sum(row["winnings"] for row in rows)
             if len(currencies) == 1 and next(iter(currencies))[1] is not None
             and all(row["winnings"] is not None for row in rows) else None)
    currency, prize_currency = next(iter(currencies)) if len(currencies) == 1 else (None, None)
    buyin, fee = next(iter(amounts)) if len(amounts) == 1 else (None, None)
    ranks = [row["rank"] for row in rows if row["rank"] is not None and row["rank"] > 0]
    stored = {"paid_entries": count, "buyin": buyin, "fee": fee, "currency": currency,
              "rank": min(ranks) if ranks else None,
              "prize": prize, "prize_currency": prize_currency}
    fields = tuple(stored)
    unknown = [field for field in fields if expected.get(field) is None or stored[field] is None]
    differences = {field: {"stored": stored[field], "expected": expected[field]}
                   for field in fields if field not in unknown and stored[field] != expected[field]}
    standard = expected.get("standard_entries_only") is True and not any(
        row["knockout"] or row["koBounty"] or row["koCount"] or row["koWinnings"] for row in rows
    )
    before = _profit(count, buyin, fee, prize, currency, prize_currency, standard)
    after = _profit(expected.get("paid_entries"), expected.get("buyin"), expected.get("fee"),
                    expected.get("prize"), expected.get("currency"), expected.get("prize_currency"),
                    standard)
    delta = (after["profit"] - before["profit"] if before and after and before["currency"] == after["currency"]
             else None)
    return {**base, "outcome": "different" if differences else "unresolved" if unknown else "unchanged",
            "differences": differences, "unknown_fields": unknown, "stored_financials": before,
            "expected_financials": after, "profit_delta_minor": delta}


def audit(connection: sqlite3.Connection, evidence: list[dict]) -> dict:
    if not isinstance(evidence, list):
        raise ValueError("Evidence must be an array")
    groups = defaultdict(list)
    for item in evidence:
        groups[_validate(item)].append(item)
    findings = [_assess(connection, key, items) for key, items in groups.items()]
    counts = Counter(row["outcome"] for row in findings)
    deltas = Counter()
    for row in findings:
        if row.get("profit_delta_minor") is not None:
            deltas[row["expected_financials"]["currency"]] += row["profit_delta_minor"]
    return {"counts": {key: counts[key] for key in ("different", "unchanged", "unresolved")},
            "profit_delta_minor_by_currency": dict(deltas), "findings": findings}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True, help="Closed standalone SQLite copy")
    parser.add_argument("--evidence", type=Path, required=True, help="Reviewed JSON evidence array")
    args = parser.parse_args()
    before = fingerprint(args.snapshot)
    evidence = json.loads(args.evidence.read_text(encoding="utf-8"))
    with closing(open_snapshot(args.snapshot)) as connection:
        report = audit(connection, evidence)
    if fingerprint(args.snapshot) != before:
        raise RuntimeError("Snapshot changed during audit")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
