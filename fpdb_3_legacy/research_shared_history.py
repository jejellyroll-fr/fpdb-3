"""Post-session Hero statistics on hands shared with one verified opponent (#1690)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from time import time
from typing import Any

from . import session_guard
from .analytics_query import _backend_name, _placeholder, bound_value, compile_filters

_FILTERS = frozenset({"site", "stakes", "big_blind", "seats", "max_seats", "date_from", "date_to", "position"})
_WINDOWS = (None, 100, 500, 1000)
SHARED_FILTERS = _FILTERS


def _require_post_session(db: Any, hero_id: int) -> None:
    try:
        session = session_guard.load_current_session(session_guard.fetch_since(db, [hero_id]), time())
    except Exception as exc:
        raise RuntimeError("The current session could not be checked") from exc
    if session is not None:
        raise RuntimeError("Shared history is available after the session ends")


@dataclass(frozen=True)
class SharedHistoryScope:
    hero_id: int
    opponent_id: int
    site_id: int
    current_hand_id: int
    cutoff: datetime
    identities_verified: bool = False
    last_hands: int | None = None

    def __post_init__(self) -> None:
        ids = (self.hero_id, self.opponent_id, self.site_id, self.current_hand_id)
        if any(not isinstance(value, int) or isinstance(value, bool) or value < 1 for value in ids) or self.hero_id == self.opponent_id:
            raise ValueError("Distinct, positive player and hand identities are required")
        if not self.identities_verified:
            raise ValueError("Verified room-scoped player identities are required")
        if not isinstance(self.cutoff, datetime) or self.last_hands not in _WINDOWS:
            raise ValueError("A cutoff and a supported shared-hand window are required")


@dataclass(frozen=True)
class SharedRate:
    events: int
    opportunities: int

    @property
    def rate(self) -> float | None:
        return self.events / self.opportunities if self.opportunities else None


@dataclass(frozen=True)
class SharedHistory:
    shared_hands: int
    vpip: SharedRate
    pfr: SharedRate
    vpip_unknown: int
    pfr_unknown: int


@dataclass(frozen=True)
class SharedHand:  # pylint: disable=too-many-instance-attributes
    hand_id: int
    start_time: Any
    first_action_no: int | None
    vpip_opportunity: bool | None
    vpip: bool | None
    pfr_opportunity: bool | None
    pfr: bool | None
    first_action_type: str | None = None


@dataclass(frozen=True)
class SharedSeat:
    player_id: int
    name: str


@dataclass(frozen=True)
class SharedContext:
    hand_id: int
    site_id: int
    site_name: str
    cutoff: datetime
    seats: tuple[SharedSeat, ...]


def shared_context(db: Any, hand_id: int) -> SharedContext:
    """Resolve the stored hand and room-scoped seats for explicit selection."""
    if not isinstance(hand_id, int) or isinstance(hand_id, bool) or hand_id < 1:
        raise ValueError("A positive hand ID is required")
    marker = _placeholder(db)
    cursor = db.get_cursor()
    try:
        cursor.execute(
            "SELECT H.startTime, G.siteId, S.name FROM Hands H JOIN Gametypes G ON G.id = H.gametypeId "  # nosec B608 - bound values
            f"JOIN Sites S ON S.id = G.siteId WHERE H.id = {marker} AND G.category = 'holdem' "
            "AND G.limitType = 'nl' AND H.tourneyId IS NULL", (hand_id,),
        )
        row = cursor.fetchone()
        if row is None or row[0] is None:
            raise ValueError("Choose a dated cash NLHE hand")
        cutoff, site_id, site_name = row
        if isinstance(cutoff, str):
            cutoff = datetime.fromisoformat(cutoff)
        cursor.execute(
            "SELECT P.id, P.name FROM HandsPlayers HP JOIN Players P ON P.id = HP.playerId "  # nosec B608 - bound values
            f"WHERE HP.handId = {marker} AND P.siteId = {marker} AND HP.sitout = FALSE ORDER BY HP.seatNo",
            (hand_id, site_id),
        )
        seats = tuple(SharedSeat(int(pid), str(name)) for pid, name in cursor.fetchall())
        return SharedContext(hand_id, int(site_id), str(site_name), cutoff, seats)
    finally:
        cursor.close()


def _date_end(end: Any) -> date | None:
    if isinstance(end, date) and not isinstance(end, datetime):
        return end
    if isinstance(end, str) and len(end) == 10:
        try:
            return date.fromisoformat(end)
        except ValueError:
            pass
    return None


def _shared_sql(db: Any, scope: SharedHistoryScope, filters: Mapping[str, Any], *,
                shared: bool = True) -> tuple[str, tuple[Any, ...]]:
    if set(filters) - _FILTERS:
        raise ValueError("Unsupported shared-history filters")
    marker, backend = _placeholder(db), _backend_name(db)
    public = {key: value for key, value in filters.items() if key != "position"}
    end_day = _date_end(public.get("date_to"))
    if end_day is not None:
        public.pop("date_to")
    public.update({"game": ["holdem"], "limit": ["nl"], "tournament": False})
    conditions, values, _ = compile_filters(public, marker, backend)
    conditions += [f"G.siteId = {marker}", f"heroPlayer.siteId = {marker}",
                   f"oppPlayer.siteId = {marker}", f"hp.playerId = {marker}",
                   f"H.startTime < {marker}", f"H.id <> {marker}", "hp.sitout = FALSE"]
    values.extend((scope.site_id, scope.site_id, scope.site_id, scope.hero_id,
                   bound_value(scope.cutoff), scope.current_hand_id))
    if end_day is not None:
        conditions.append(f"H.startTime < {marker}")
        values.append(bound_value(datetime.combine(end_day + timedelta(days=1), datetime.min.time())))
    if shared:
        conditions.append(
            "EXISTS (SELECT 1 FROM HandsPlayers opponent WHERE opponent.handId = H.id "  # nosec B608 - bound values
            f"AND opponent.playerId = {marker} AND opponent.sitout = FALSE)"
        )
        values.append(scope.opponent_id)
    conditions.append(
        "H.startTime < (SELECT currentHand.startTime FROM Hands currentHand "
        "JOIN Gametypes currentGame ON currentGame.id = currentHand.gametypeId "
        f"WHERE currentHand.id = {marker} AND currentGame.siteId = {marker})"  # nosec B608 - bound values
    )
    values.extend((scope.current_hand_id, scope.site_id))
    if filters.get("position") is not None:
        position, args, _ = compile_filters({"position": filters["position"]}, marker, backend)
        conditions.append("EXISTS (SELECT 1 FROM HandsActions A WHERE A.handId = H.id "
                          f"AND A.playerId = {marker} AND A.street = 0 AND " + " AND ".join(position) + ")")  # nosec B608 - compiled filters
        values.extend((scope.hero_id, *args))
    # Same-time hands have no reliable chronological ordering. The id only
    # provides a stable tie break for a last-N sample and for pagination.
    limit = ""
    if scope.last_hands is not None:
        limit = f" LIMIT {marker}"
        values.append(scope.last_hands)
    # Duplicate player rows must not multiply hands. Conflicting or missing
    # flags remain unknown rather than selecting one of the stored values.
    def agreed(column: str, alias: str) -> str:
        return (f"CASE WHEN COUNT({column}) = COUNT(*) AND COUNT(DISTINCT {column}) = 1 "  # nosec B608
                f"THEN COUNT(CASE WHEN {column} THEN 1 END) > 0 ELSE NULL END AS {alias}")

    flags = ", ".join(agreed(column, alias) for column, alias in (
        ("hp.street0VPIChance", "vChance"), ("hp.street0VPI", "vEvent"),
        ("hp.street0AggrChance", "pChance"), ("hp.street0Aggr", "pEvent"),
    ))
    sql = (
        "SELECT H.id AS handId, H.startTime AS startTime, " + flags + " "
        "FROM Hands H JOIN Gametypes G ON G.id = H.gametypeId JOIN Sites S ON S.id = G.siteId "
        "JOIN HandsPlayers hp ON hp.handId = H.id "
        "JOIN Players heroPlayer ON heroPlayer.id = hp.playerId "
        f"JOIN Players oppPlayer ON oppPlayer.id = {marker} WHERE "
        + " AND ".join(f"({condition})" for condition in conditions)
        + " GROUP BY H.id, H.startTime ORDER BY H.startTime DESC, H.id DESC" + limit
    )
    # The opponent join appears before the WHERE parameters.
    return sql, (scope.opponent_id, *values)


def shared_history(db: Any, scope: SharedHistoryScope, filters: Mapping[str, Any]) -> SharedHistory:
    """Count the existing stored VPIP/PFR flags over the intersection."""
    return _history_summary(db, scope, filters, shared=True)


def hero_history(db: Any, scope: SharedHistoryScope, filters: Mapping[str, Any]) -> SharedHistory:
    """Compare Hero's room history using the same filters and its own last-N window."""
    return _history_summary(db, scope, filters, shared=False)


def _history_summary(db: Any, scope: SharedHistoryScope, filters: Mapping[str, Any], *,
                     shared: bool) -> SharedHistory:
    sql, params = _shared_sql(db, scope, filters, shared=shared)
    _require_post_session(db, scope.hero_id)
    cursor = db.get_cursor()
    try:
        cursor.execute(  # nosemgrep - compiled SQL and bound values
            "SELECT COUNT(*), "
            "SUM(CASE WHEN vChance AND vEvent IS NOT NULL THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN vChance AND vEvent THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN pChance AND pEvent IS NOT NULL THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN pChance AND pEvent THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN vChance IS NULL OR (vChance AND vEvent IS NULL) "
            "OR (NOT vChance AND vEvent) THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN pChance IS NULL OR (pChance AND pEvent IS NULL) "
            "OR (NOT pChance AND pEvent) THEN 1 ELSE 0 END) "
            f"FROM ({sql}) shared", params,  # nosec B608 - compiled filters and bound values
        )
        hands, v_opp, v, p_opp, p, v_unknown, p_unknown = (int(value or 0) for value in cursor.fetchone())
        return SharedHistory(hands, SharedRate(v, v_opp), SharedRate(p, p_opp), v_unknown, p_unknown)
    finally:
        cursor.close()


def shared_hand_page(db: Any, scope: SharedHistoryScope, filters: Mapping[str, Any], *,
                     limit: int = 100, after: tuple[Any, int] | None = None) -> tuple[SharedHand, ...]:
    """Return exact contributing hands in stable descending order."""
    if not 1 <= limit <= 500:
        raise ValueError("Page size must be between 1 and 500")
    sql, params = _shared_sql(db, scope, filters)
    _require_post_session(db, scope.hero_id)
    marker = _placeholder(db)
    where = ""
    if after is not None:
        where = f" WHERE startTime < {marker} OR (startTime = {marker} AND handId < {marker})"
        params += (after[0], after[0], after[1])
    cursor = db.get_cursor()
    try:
        action_filter = (
            f"WHERE a.handId = shared.handId AND a.playerId = {marker} AND a.street = 0 "
            "AND lower(a.actionType) IN ('folds', 'checks', 'calls', 'raises', 'bets', 'completes') "
        )
        cursor.execute(  # nosemgrep - compiled SQL and bound values
            "SELECT shared.*, (SELECT MIN(a.actionNo) FROM HandsActions a "  # nosec B608  # nosemgrep
            f"{action_filter}), (SELECT a.actionType FROM HandsActions a "
            f"{action_filter}ORDER BY a.actionNo LIMIT 1) "
            f"FROM ({sql}) shared{where} ORDER BY startTime DESC, handId DESC LIMIT {marker}",
            (scope.hero_id, scope.hero_id, *params, limit),  # nosec B608 - compiled SQL and bound values
        )
        def flag(value: Any) -> bool | None:
            return None if value is None else bool(value)

        return tuple(SharedHand(int(hid), time, action, flag(vc), flag(ve), flag(pc), flag(pe),
                                str(kind).lower() if kind is not None else None)
                     for hid, time, vc, ve, pc, pe, action, kind in cursor.fetchall())
    finally:
        cursor.close()
