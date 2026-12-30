"""Optional, additive storage for source-led Winamax Stud evidence.

Existing databases are never migrated automatically. A missing table means
source evidence is unavailable. Provisioning is explicit for existing stores.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any

from .native_settlement_evidence import _cents
from .native_winamax_awards import AwardLine, StudFoldReconciliation, reconcile_winamax_stud_fold

_SELECT_EVIDENCE = {
    "?": "SELECT sourceDigest, payload FROM WinamaxStudEvidence WHERE handId=?",
    "%s": "SELECT sourceDigest, payload FROM WinamaxStudEvidence WHERE handId=%s",
}
_INSERT_EVIDENCE = {
    "?": "INSERT INTO WinamaxStudEvidence (handId, sourceDigest, payload) VALUES (?, ?, ?)",
    "%s": "INSERT INTO WinamaxStudEvidence (handId, sourceDigest, payload) VALUES (%s, %s, %s)",
}


def schema_statement(backend: str) -> str:
    if backend not in {"sqlite", "postgresql", "mysql"}:
        raise ValueError("unsupported evidence backend")
    key_type = {"sqlite": "INTEGER", "postgresql": "BIGINT", "mysql": "BIGINT UNSIGNED"}[backend]
    return (
        "CREATE TABLE IF NOT EXISTS WinamaxStudEvidence ("
        f"handId {key_type} PRIMARY KEY, sourceDigest CHAR(64) NOT NULL, payload TEXT NOT NULL, "
        "FOREIGN KEY (handId) REFERENCES Hands(id) ON DELETE CASCADE)"
    )


def evidence_table_available(db: Any) -> bool:
    """Check without issuing a failing query on a legacy PostgreSQL database."""
    cursor = db.get_cursor()
    backend = db.backend
    if backend == db.SQLITE:
        query = "SELECT 1 FROM sqlite_master WHERE type='table' AND name='WinamaxStudEvidence'"
    elif backend == db.PGSQL:
        query = "SELECT 1 WHERE to_regclass('winamaxstudevidence') IS NOT NULL"
    elif backend == db.MYSQL_INNODB:
        query = ("SELECT 1 FROM information_schema.tables WHERE table_schema=DATABASE() "
                 "AND table_name='WinamaxStudEvidence'")
    else:
        return False
    cursor.execute(query)
    return cursor.fetchone() is not None


@dataclass(frozen=True)
class StoredWinamaxEvidence:
    source_digest: str
    proof: StudFoldReconciliation


def store_winamax_stud_evidence(db: Any, hand_id: int, text: str) -> None:
    """Store once in the caller's transaction, after the hand row is flushed."""
    proof = reconcile_winamax_stud_fold(text)
    if proof.status == "unsupported":
        return
    # The converter may remove trailing line endings from a hand.
    canonical = text.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    payload = json.dumps(asdict(proof), sort_keys=True, separators=(",", ":"))
    placeholder = db.sql.query["placeholder"]
    cursor = db.get_cursor()
    cursor.execute(_SELECT_EVIDENCE[placeholder], (hand_id,))
    existing = cursor.fetchone()
    if existing is not None:
        if tuple(existing) != (digest, payload):
            raise ValueError("conflicting Winamax evidence for existing hand")
        return
    cursor.execute(
        _INSERT_EVIDENCE[placeholder],
        (hand_id, digest, payload),
    )


def load_winamax_stud_evidence(db: Any, hand_id: int) -> StoredWinamaxEvidence | None:
    """Return no evidence for legacy hands or databases without the optional table."""
    if not evidence_table_available(db):
        return None
    cursor = db.get_cursor()
    placeholder = db.sql.query["placeholder"]
    cursor.execute(_SELECT_EVIDENCE[placeholder], (hand_id,))
    row = cursor.fetchone()
    if row is None:
        return None
    digest, payload = row
    data = json.loads(payload)
    data["lines"] = tuple(AwardLine(**line) for line in data["lines"])
    data["seat_gross"] = tuple(tuple(row) for row in data.get("seat_gross", ()))
    return StoredWinamaxEvidence(digest, StudFoldReconciliation(**data))


def compare_stored_winamax_stud(hand: Any, stored: StoredWinamaxEvidence | None) -> str:
    """Check seat-level economics without treating native labels as allocations."""
    if stored is None:
        return "insufficient"
    proof = stored.proof
    if proof.status != "reconciled_unknown_components":
        return proof.status
    names = {name: seat for seat, name, *_ in hand.players}
    if len(names) != len(hand.players):
        return "insufficient"
    try:
        returned = Counter({names[name]: _cents(str(amount)) for name, amount in hand.pot.returned.items()})
        awards: Counter[int] = Counter()
        for name, amount in hand.collected:
            awards[names[name]] += _cents(str(amount))
        gross_by_seat = Counter(returned)
        for name in set(hand.pot.committed) | set(hand.pot.common):
            committed = Decimal(str(hand.pot.committed.get(name, 0))) + Decimal(str(hand.pot.common.get(name, 0)))
            gross_by_seat[names[name]] += _cents(str(committed))
        gross = sum(gross_by_seat.values())
        rake = _cents(str(hand.rake))
    except (KeyError, ValueError, ArithmeticError, TypeError):
        return "insufficient"
    if (gross != proof.gross or gross_by_seat != Counter(dict(proof.seat_gross))
            or returned != Counter({proof.winner_seat: proof.returned})
            or awards != Counter({proof.winner_seat: proof.net}) or rake != proof.rake):
        return "conflicting"
    return "reconciled_unknown_components"
