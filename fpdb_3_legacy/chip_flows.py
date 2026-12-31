"""Conservative post-session chip-flow summaries over stored hand ledgers.

The database stores net commitments after uncalled returns. It does not
generally preserve per-pot contributions or the provenance of each award.
Keep those amounts at hand grain and use a pot node when attribution is
ambiguous. No accounting data is modified.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC
from itertools import combinations
from typing import Any


@dataclass(frozen=True)
class FlowUnit:
    kind: str
    currency: str
    event_id: int | None = None


@dataclass(frozen=True)
class SeatLedger:
    player_id: int
    seat: int
    net_contribution: int
    collection: int
    # These are unknown in HandsPlayers. Never infer a refund from a net value.
    gross_contribution: int | None = None
    returned: int | None = None

    @property
    def net(self) -> int:
        return self.collection - self.net_contribution


@dataclass(frozen=True)
class HandLedger:
    hand_id: int
    unit: FlowUnit
    seats: tuple[SeatLedger, ...]
    pot_total: int | None
    charges: int | None
    unsupported: str | None = None
    # Stored aggregate ledgers have no verified board or side-pot identity.
    pot_id: int | None = None
    board_id: int | None = None


@dataclass(frozen=True)
class FlowEdge:
    source: int | None  # None denotes the pot node.
    target: int | None
    amount: int
    kind: str


@dataclass(frozen=True)
class FlowResult:
    ledger: HandLedger
    reason: str | None
    edges: tuple[FlowEdge, ...] = ()
    heads_up_net: FlowEdge | None = None


def _units(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _valid_unit(unit: FlowUnit) -> bool:
    if not unit.currency:
        return False
    if unit.kind == "cash":
        return unit.event_id is None
    return unit.kind == "tournament" and _units(unit.event_id) and unit.event_id != 0


def _seat_error(ledger: HandLedger) -> str | None:
    if not ledger.seats or len({s.player_id for s in ledger.seats}) != len(ledger.seats) or (
        len({s.seat for s in ledger.seats}) != len(ledger.seats)
    ):
        return "ambiguous_seats"
    for seat in ledger.seats:
        if not _units(seat.net_contribution) or not _units(seat.collection):
            return "invalid_amount"
        if (seat.gross_contribution is None) != (seat.returned is None):
            return "incomplete_return"
        if seat.gross_contribution is not None and (
            seat.returned is None or not _units(seat.gross_contribution) or not _units(seat.returned)
            or seat.gross_contribution - seat.returned != seat.net_contribution
        ):
            return "return_mismatch"
    return None


def _ledger_error(ledger: HandLedger) -> str | None:
    if ledger.unsupported:
        return ledger.unsupported
    if not _valid_unit(ledger.unit):
        return "unknown_unit"
    if reason := _seat_error(ledger):
        return reason
    if ledger.pot_total is None or ledger.charges is None or not _units(ledger.pot_total) or not _units(ledger.charges):
        return "missing_totals"
    contributed = sum(s.net_contribution for s in ledger.seats)
    collected = sum(s.collection for s in ledger.seats)
    if contributed != ledger.pot_total or contributed != collected + ledger.charges:
        return "not_conserved"
    if not contributed:
        return "empty_pot"
    return None


def reconcile_flow(ledger: HandLedger) -> FlowResult:
    """Reconcile integer amounts before exposing any flow."""
    if reason := _ledger_error(ledger):
        return FlowResult(ledger, reason)
    edges = tuple(
        edge for seat in sorted(ledger.seats, key=lambda s: s.seat)
        for edge in (FlowEdge(seat.player_id, None, seat.net_contribution, "contribution"),
                     FlowEdge(None, seat.player_id, seat.collection, "collection"))
        if edge.amount
    )
    changes = tuple(
        FlowEdge(s.player_id, None, -s.net, "change") if s.net < 0
        else FlowEdge(None, s.player_id, s.net, "change")
        for s in ledger.seats if s.net
    )
    edges = (*edges, *changes)
    involved = [s for s in ledger.seats if s.net_contribution or s.collection]
    winners = [s for s in involved if s.net > 0]
    losers = [s for s in involved if s.net < 0]
    direct = None
    if len(involved) == 2 and len(winners) == len(losers) == 1:
        # A net transfer is a descriptive offset. Charges remain unassigned.
        direct = FlowEdge(losers[0].player_id, winners[0].player_id, winners[0].net, "net")
    return FlowResult(ledger, None, edges, direct)


@dataclass(frozen=True)
class FlowSource:
    hand_id: int
    pot_id: int | None
    board_id: int | None
    amount: int


@dataclass(frozen=True)
class AggregateEdge:
    edge: FlowEdge
    hand_ids: tuple[int, ...]
    sources: tuple[FlowSource, ...] = ()


@dataclass(frozen=True)
class PlayerHandBalance:
    player_id: int
    hand_id: int
    amount: int


@dataclass(frozen=True)
class FlowGroup:
    unit: FlowUnit
    edges: tuple[AggregateEdge, ...]
    resolved: int
    heads_up: int
    charges: int
    balances: tuple[PlayerHandBalance, ...] = ()


@dataclass(frozen=True)
class FlowReport:
    groups: tuple[FlowGroup, ...]
    exclusions: tuple[tuple[str, int], ...]
    examined: int


def _player_balances(hand_id: int, slices: list[HandLedger]) -> list[PlayerHandBalance]:
    nets: Counter[int] = Counter()
    for ledger in slices:
        for seat in ledger.seats:
            nets[seat.player_id] += seat.net
    return [PlayerHandBalance(player, hand_id, net) for player, net in sorted(nets.items())]


def aggregate_flows(ledgers: Iterable[HandLedger]) -> FlowReport:
    """Aggregate only within a currency or tournament event, retaining hand IDs."""
    groups: dict[FlowUnit, dict[tuple[int | None, int | None, str], list[FlowSource]]] = {}
    counts: Counter[FlowUnit] = Counter()
    heads_up: Counter[FlowUnit] = Counter()
    charges: Counter[FlowUnit] = Counter()
    balances: dict[FlowUnit, list[PlayerHandBalance]] = defaultdict(list)
    exclusions: Counter[str] = Counter()
    by_hand: dict[int, list[HandLedger]] = defaultdict(list)
    for ledger in ledgers:
        by_hand[ledger.hand_id].append(ledger)
    for hand_id, slices in by_hand.items():
        keys = [(s.pot_id, s.board_id) for s in slices]
        if any((a[0] is None or b[0] is None or a[0] == b[0])
               and (a[1] is None or b[1] is None or a[1] == b[1]) for a, b in combinations(keys, 2)):
            raise ValueError("Duplicate or overlapping pot identity")
        if len({s.unit for s in slices}) != 1:
            raise ValueError("Conflicting hand units")
        results = [reconcile_flow(s) for s in slices]
        reason = next((r.reason for r in results if r.reason), None)
        if reason:
            exclusions[reason] += 1
            continue
        unit = slices[0].unit
        balances[unit].extend(_player_balances(hand_id, slices))
        counts[unit] += 1
        charges[unit] += sum(s.charges or 0 for s in slices)
        heads_up[unit] += int(any(r.heads_up_net is not None for r in results))
        group = groups.setdefault(unit, defaultdict(list))
        # Keep representations separate so they cannot be summed twice.
        for result in results:
            for edge in (*result.edges, *((result.heads_up_net,) if result.heads_up_net else ())):
                group[edge.source, edge.target, edge.kind].append(
                    FlowSource(hand_id, result.ledger.pot_id, result.ledger.board_id, edge.amount),
                )
    result_groups = []
    for unit, edges in groups.items():
        aggregated = tuple(
            AggregateEdge(FlowEdge(source, target, sum(item.amount for item in items), kind),
                          tuple(sorted({item.hand_id for item in items})), tuple(items))
            for (source, target, kind), items in sorted(edges.items(), key=lambda item: str(item[0]))
        )
        result_groups.append(FlowGroup(unit, aggregated, counts[unit], heads_up[unit], charges[unit],
                                       tuple(balances[unit])))
    return FlowReport(tuple(result_groups), tuple(sorted(exclusions.items())), len(by_hand))


@dataclass(frozen=True)
class FlowFilter:
    date_from: str = ""
    date_to: str = ""
    kind: str = "all"
    limit: int = 1000
    local_dates: bool = False
    variant: str | None = None
    limit_type: str | None = None
    big_blind: int | None = None
    player_id: int | None = None
    position: str | None = None
    hand_ids: tuple[int, ...] | None = None

    def __post_init__(self) -> None:
        from datetime import date

        if self.kind not in {"all", "cash", "tournament"} or not _units(self.limit) or not 1 <= self.limit <= 10000:
            raise ValueError("Invalid sample filter")
        for value in (self.date_from, self.date_to):
            if value and date.fromisoformat(value).isoformat() != value:
                raise ValueError("Use dates in YYYY-MM-DD format")
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("Start date must precede end date")
        if self.date_to == "9999-12-31":
            raise ValueError("End date is outside the supported range")
        if self.position is not None and (not self.player_id or not self.position):
            raise ValueError("A position requires a reference player")
        if self.player_id is not None and (not _units(self.player_id) or not self.player_id):
            raise ValueError("Invalid reference player")
        if self.big_blind is not None and (not _units(self.big_blind) or not self.big_blind):
            raise ValueError("Invalid big blind")
        if self.hand_ids is not None and (len(self.hand_ids) > 10000 or
                                           any(not _units(hand) or not hand for hand in self.hand_ids)):
            raise ValueError("Invalid hand selection")


def _stored_ledger(hand_id: int, rows: list, names: dict[int, str]) -> HandLedger:
    if not rows:
        return HandLedger(hand_id, FlowUnit("", ""), (), None, None, "missing_hand")
    first = rows[0]
    kind = {"ring": "cash", "tour": "tournament"}.get(first[1], "")
    unit = FlowUnit(kind, "chips" if kind == "tournament" else first[2], first[3] if kind == "tournament" else None)
    unsupported = "external_money" if first[5] or first[6] else None
    if any(row[14] or row[15] for row in rows):
        unsupported = "cashout"
    seats = []
    charges = 0
    for row in rows:
        if row[7] is None:
            continue
        names[row[7]] = row[8]
        if any(not isinstance(value, int) or isinstance(value, bool) for value in row[10:14]):
            unsupported = "invalid_amount"
            continue
        seats.append(SeatLedger(row[7], row[9], row[10] + row[11], row[12]))
        charges += row[13]
    return HandLedger(hand_id, unit, tuple(seats), first[4], charges, unsupported)


def _date_boundary(day: str, *, next_day: bool = False, local: bool = False, zone=None) -> str:
    """Convert a calendar boundary to the timestamp convention used by Hands."""
    from datetime import date, datetime, time, timedelta

    value = date.fromisoformat(day) + timedelta(days=int(next_day))
    if not local:
        return value.isoformat()
    midnight = datetime.combine(value, time.min)
    if zone is not None:
        midnight = midnight.replace(tzinfo=zone)
    return midnight.astimezone(UTC).replace(tzinfo=None).isoformat(sep=" ")


def load_flows(db: Any, filters: FlowFilter) -> tuple[FlowReport, dict[int, str]]:
    """Read a bounded sample using stored integer columns and portable SQL."""
    placeholder = db.sql.query["placeholder"]
    if placeholder not in {"?", "%s"}:
        raise ValueError("Unsupported SQL parameter placeholder")
    from .chip_flow_units import sample_predicates
    from .hand_provenance import statistics_eligibility_sql

    conditions, params = [statistics_eligibility_sql(db)], []
    extra, values = sample_predicates(filters, placeholder)
    if filters.date_from:
        conditions.append(f"h.startTime >= {placeholder}")
        params.append(_date_boundary(filters.date_from, local=filters.local_dates))
    if filters.date_to:
        # Convert the following local midnight independently to account for DST.
        conditions.append(f"h.startTime < {placeholder}")
        params.append(_date_boundary(filters.date_to, next_day=True, local=filters.local_dates))
    if filters.kind != "all":
        conditions.append(f"g.type = {placeholder}")
        params.append("ring" if filters.kind == "cash" else "tour")
    conditions.extend(extra)
    params.extend(values)
    cursor = db.get_cursor()
    base = "SELECT h.id, h.startTime FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId"
    order = f" ORDER BY h.startTime DESC, h.id DESC LIMIT {placeholder}"
    if filters.hand_ids is None:
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        query = " ".join((base, where, order))  # Fixed SQL fragments and validated placeholders only.
        cursor.execute(query, (*params, filters.limit))
        ids = [row[0] for row in cursor.fetchall()]
    else:
        # Keep each query below SQLite's variable limit, then apply the global
        # ordering and cap across all batches.
        requested = tuple(dict.fromkeys(filters.hand_ids))
        matches = []
        for offset in range(0, len(requested), 200):
            batch = requested[offset:offset + 200]
            clause = f"h.id IN ({','.join([placeholder] * len(batch))})"
            where = " WHERE " + " AND ".join([*conditions, clause])
            query = " ".join((base, where, order))  # Fixed SQL fragments and validated placeholders only.
            cursor.execute(query, (*params, *batch, filters.limit))
            matches.extend(cursor.fetchall())
        matches.sort(key=lambda row: (row[1] or "", row[0]), reverse=True)
        ids = [row[0] for row in matches[:filters.limit]]
    ledgers: list[HandLedger] = []
    names: dict[int, str] = {}
    for offset in range(0, len(ids), 200):
        id_batch = ids[offset:offset + 200]
        slots = ",".join([placeholder] * len(id_batch))
        cursor.execute(
            "SELECT h.id,g.type,g.currency,h.tourneyId,h.finalPot,h.splashPot,h.bombPot,"
            "p.id,p.name,hp.seatNo,hp.committed,hp.common,hp.winnings,hp.rake,hp.isCashOut,"
            "CASE WHEN EXISTS (SELECT 1 FROM HandsCashout c WHERE c.handId=h.id) THEN 1 ELSE 0 END "
            "FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId "
            "LEFT JOIN HandsPlayers hp ON hp.handId=h.id LEFT JOIN Players p ON p.id=hp.playerId "
            f"WHERE h.id IN ({slots}) ORDER BY h.id,hp.seatNo", tuple(id_batch),
        )
        rows: dict[int, list] = defaultdict(list)
        for row in cursor.fetchall():
            rows[row[0]].append(row)
        for hand_id in id_batch:
            ledgers.append(_stored_ledger(hand_id, rows.get(hand_id, []), names))
    occurrences = Counter(names.values())
    names = {player_id: f"{name} (#{player_id})" if occurrences[name] > 1 else name
             for player_id, name in names.items()}
    return aggregate_flows(ledgers), names
