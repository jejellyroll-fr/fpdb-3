"""Explicit, resumable migrations for proven legacy external identifiers."""

from dataclasses import dataclass

from fpdb_3_legacy.external_identity_store import (
    ExternalIdentity, ExternalIdentityConflict, ExternalIdentityStore, LegacyPhenomHand, backfill_phenom_hands,
)
from fpdb_3_legacy.phenom_hand_id import phenom_hand_id_from_legacy


@dataclass(frozen=True)
class PhenomBackfillBatch:
    last_hand_id: int
    count: int
    done: bool


@dataclass(frozen=True)
class PhenomIdentityAudit:
    last_hand_id: int
    checked: int
    derived: int
    observed: int
    issues: tuple[tuple[int, str], ...]
    done: bool


_SITE_QUERY = {
    "?": "SELECT name FROM Sites WHERE id=?",
    "%s": "SELECT name FROM Sites WHERE id=%s",
}
_HAND_QUERY = {
    "?": ("SELECT H.id, H.siteHandNo, H.heroSeat FROM Hands H JOIN Gametypes G ON G.id=H.gametypeId "
          "WHERE G.siteId=? AND H.id>? AND G.base='draw' AND G.type='ring' "
          "AND G.category='27_3draw' AND G.limitType='fl' ORDER BY H.id LIMIT ?"),
    "%s": ("SELECT H.id, H.siteHandNo, H.heroSeat FROM Hands H JOIN Gametypes G ON G.id=H.gametypeId "
           "WHERE G.siteId=%s AND H.id>%s AND G.base='draw' AND G.type='ring' "
           "AND G.category='27_3draw' AND G.limitType='fl' ORDER BY H.id LIMIT %s"),
}


def _integer(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _read_phenom_cash_batch(store, site_id, after_id, limit, public_db):
    if not _integer(site_id) or site_id <= 0 or not _integer(after_id) or after_id < 0:
        raise ValueError("Invalid migration identity or checkpoint")
    if not _integer(limit) or not 1 <= limit <= 1000 or not isinstance(public_db, bool):
        raise ValueError("Invalid migration batch options")
    cursor = store.connection.cursor()
    try:
        cursor.execute(_SITE_QUERY[store.placeholder], (site_id,))
        if cursor.fetchone() != ("Phenom",):
            raise ValueError("Migration requires the exact Phenom site")
        cursor.execute(_HAND_QUERY[store.placeholder], (site_id, after_id, limit + 1))
        rows = cursor.fetchall()
    finally:
        cursor.close()
    return rows[:limit], len(rows) <= limit


def backfill_phenom_cash_batch(
    store: ExternalIdentityStore, *, site_id: int, after_id: int, limit: int, public_db: bool
) -> PhenomBackfillBatch:
    """Bind proven 2-7 cash rows. The caller owns the transaction and checkpoint.

    The caller must establish the provenance of the selected legacy rows,
    back up the database and roll back on any error.
    """
    batch, done = _read_phenom_cash_batch(store, site_id, after_id, limit, public_db)
    if public_db and any(not _integer(seat) or not 0 <= seat <= 32767 for _, _, seat in batch):
        raise ValueError("Public database hand lacks a valid hero seat")
    hands = [LegacyPhenomHand(int(hand_id), number, seat if public_db else None) for hand_id, number, seat in batch]
    backfill_phenom_hands(store, site_id, hands)
    return PhenomBackfillBatch(int(batch[-1][0]) if batch else after_id, len(batch), done)


def audit_phenom_cash_batch(
    store: ExternalIdentityStore, *, site_id: int, after_id: int, limit: int, public_db: bool
) -> PhenomIdentityAudit:
    """Read-only verification of the same proven rows selected for backfill.

    Report internal IDs and reason codes only. Existing observed mappings are
    valid when they resolve to the same owner and source key.
    """
    batch, done = _read_phenom_cash_batch(store, site_id, after_id, limit, public_db)
    derived = observed = 0
    issues = []
    for hand_id, number, seat in batch:
        if public_db and (not _integer(seat) or not 0 <= seat <= 32767):
            issues.append((int(hand_id), "invalid_hero_seat"))
            continue
        try:
            token = phenom_hand_id_from_legacy(number)
        except ValueError:
            issues.append((int(hand_id), "invalid_legacy_id"))
            continue
        identity = ExternalIdentity("hand", site_id, "phenom-hex12", token, hero_seat=seat if public_db else None)
        try:
            owner = store.lookup(identity)
        except ExternalIdentityConflict:
            issues.append((int(hand_id), "source_conflict"))
            continue
        if owner is None:
            issues.append((int(hand_id), "missing_mapping"))
        elif owner != hand_id:
            issues.append((int(hand_id), "wrong_owner"))
        else:
            matches = [item for item in store.for_owner("hand", owner) if item.key() == identity.key()]
            if len(matches) != 1:
                issues.append((int(hand_id), "invalid_mapping"))
            elif matches[0].derived:
                derived += 1
            else:
                observed += 1
    return PhenomIdentityAudit(int(batch[-1][0]) if batch else after_id, len(batch), derived, observed, tuple(issues), done)
