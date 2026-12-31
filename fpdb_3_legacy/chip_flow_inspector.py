"""Hand evidence and optional, bounded metadata for Chip Flows."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from .Card import valueSuitFromCard
from .chip_flows import AggregateEdge, FlowSource
from .parser_contract import hole_card_count

_METADATA_QUERY = (
    'SELECT h.id,h.startTime,g.category,s.name,p.name,hp.card1,hp.card2,hp.card3,hp.card4,hp.card5,hp.card6,hp.card7 FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId JOIN Sites s ON s.id=g.siteId JOIN HandsPlayers hp ON hp.handId=h.id JOIN Players p ON p.id=hp.playerId WHERE h.id IN ('
    '?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'
    '?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'
    '?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'
    '?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'
    '?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'
    '?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'
    '?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'
    '?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'
    '?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'
    '?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)'
)

@dataclass(frozen=True)
class InspectedHand:
    hand_id: int
    amount: int
    sources: tuple[FlowSource, ...]
    date: str = ""
    cards: str = ""


def permitted_cards(category: str, cards: tuple) -> str:
    """Only display a complete, known holding for a supported variant."""
    count = hole_card_count(category)
    if not count or len(cards) < count:
        return ""
    values = cards[:count]
    if any(not isinstance(c, int) or isinstance(c, bool) or not 1 <= c <= 52 for c in values):
        return ""
    if len(set(values)) != count:
        return ""
    return " ".join(valueSuitFromCard(c) for c in values)


def _local_date(value) -> str:
    """Format stored UTC timestamps locally, omitting the missing-time sentinel."""
    if value is None:
        return ""
    try:
        stamp = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=UTC)
        if stamp.timestamp() == 0:
            return ""
        return stamp.astimezone().isoformat(sep=" ", timespec="seconds")
    except (ValueError, OverflowError, OSError):
        return ""


def balance_summary(rows):
    """Summarize the distinct hands currently displayed after netting their slices."""
    gains = sum(max(row.amount, 0) for row in rows)
    losses = sum(max(-row.amount, 0) for row in rows)
    return gains - losses, gains, losses, len(rows)


def inspect_hands(item: AggregateEdge, *, balance: bool, dates=None, cards=None,
                  order: str = "amount") -> tuple[InspectedHand, ...]:
    sources: dict[int, list[FlowSource]] = defaultdict(list)
    for source in item.sources:
        sources[source.hand_id].append(source)
    dates, cards = dates or {}, cards or {}
    rows = [InspectedHand(hand, sum(s.amount if balance else abs(s.amount) for s in slices),
                          tuple(slices), dates.get(hand, ""), cards.get(hand, ""))
            for hand, slices in sources.items()]
    if order == "date":
        def date_key(row):
            try:
                stamp = datetime.fromisoformat(row.date)
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=UTC)
                return True, stamp.timestamp(), row.hand_id
            except (ValueError, OverflowError, OSError):
                return False, 0, row.hand_id

        return tuple(sorted(rows, key=date_key, reverse=True))
    return tuple(sorted(rows, key=lambda row: (-abs(row.amount), row.hand_id)))


def load_metadata(db: Any, hand_ids: list[int], config: Any) -> tuple[dict, dict]:
    """Read dates and configured heroes' known cards in bounded batches."""
    dates: dict[int, str] = {}
    cards: dict[int, set[str]] = {}
    placeholder = db.sql.query["placeholder"]
    cursor = db.get_cursor()
    ids = list(dict.fromkeys(hand_ids))
    try:
        for offset in range(0, len(ids), 200):
            batch = ids[offset:offset + 200]
            query = _METADATA_QUERY.replace("?", placeholder)
            cursor.execute(query, (*batch, *([None] * (200 - len(batch)))))
            for hand, date, category, site, name, *values in cursor.fetchall():
                if local_date := _local_date(date):
                    dates[hand] = local_date
                if name in config.get_hero_aliases(site):
                    holding = permitted_cards(category, tuple(values))
                    if holding:
                        holdings = cards.setdefault(hand, set())
                        holdings.add(f"{name}: {holding}")
    finally:
        cursor.close()
    return dates, {hand: " · ".join(sorted(holdings)) for hand, holdings in cards.items()}
