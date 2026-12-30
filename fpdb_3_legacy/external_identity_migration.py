"""Explicit, resumable migrations for proven legacy external identifiers."""

from dataclasses import dataclass

from fpdb_3_legacy.external_identity_store import ExternalIdentityStore, LegacyPhenomHand, backfill_phenom_hands


@dataclass(frozen=True)
class PhenomBackfillBatch:
    last_hand_id: int
    count: int
    done: bool


def backfill_phenom_cash_batch(
    store: ExternalIdentityStore, *, site_id: int, after_id: int, limit: int, public_db: bool
) -> PhenomBackfillBatch:
    """Bind proven 2-7 cash rows. Commit this batch and its checkpoint together.

    This is an explicit migration operation. The caller must establish that the
    selected legacy rows came from the fixed-width Phenom parser, back up the
    database and roll back on any error. No transaction is committed here.
    """
    if type(site_id) is not int or site_id <= 0 or type(after_id) is not int or after_id < 0:
        raise ValueError("Invalid migration identity or checkpoint")
    if type(limit) is not int or not 1 <= limit <= 1000 or type(public_db) is not bool:
        raise ValueError("Invalid migration batch options")
    cursor = store.connection.cursor()
    placeholder = store.placeholder
    try:
        cursor.execute(f"SELECT name FROM Sites WHERE id={placeholder}", (site_id,))
        if cursor.fetchone() != ("Phenom",):
            raise ValueError("Migration requires the exact Phenom site")
        cursor.execute(
            "SELECT H.id, H.siteHandNo, H.heroSeat FROM Hands H "
            "JOIN Gametypes G ON G.id=H.gametypeId "
            f"WHERE G.siteId={placeholder} AND H.id>{placeholder} "
            "AND G.type='ring' AND G.category='27_3draw' AND G.limitType='fl' "
            f"ORDER BY H.id LIMIT {placeholder}",
            (site_id, after_id, limit + 1),
        )
        rows = cursor.fetchall()
    finally:
        cursor.close()
    batch = rows[:limit]
    if public_db and any(type(seat) is not int or not 0 <= seat <= 32767 for _, _, seat in batch):
        raise ValueError("Public database hand lacks a valid hero seat")
    hands = [LegacyPhenomHand(int(hand_id), number, seat if public_db else None) for hand_id, number, seat in batch]
    backfill_phenom_hands(store, site_id, hands)
    return PhenomBackfillBatch(int(batch[-1][0]) if batch else after_id, len(batch), len(rows) <= limit)
