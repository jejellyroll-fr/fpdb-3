"""Descriptive PLO4 river populations after two checked-through streets.

Uses named ActionLine queries and pre-action HandsActions events. No showdown,
winnings, or private-card fields participate in selection. Results are local
research data, not a strategy or a network payload.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any, NamedTuple

from .analytics_query import Query, _backend_name, _placeholder, compile_decision_ids, for_database
from .player_situations import BOARD_STREET_INDEX
from .stack_depth_buckets import StackDepthBuckets

# Inclusive upper bounds in hundredths of a big blind, at the bet.
CASH_DEPTHS = StackDepthBuckets(
    "plo4_cash_v1", (2500, 5000, 10000, 20000),
    ("under_25", "25_to_50", "50_to_100", "100_to_200", "over_200"),
)


@dataclass(frozen=True)
class RiverBet:
    """The event immediately before and after a river bet, in integer cents."""

    pot_before: int | None
    pot_after: int | None
    sizing_bp: int | None
    effective_stack: int | None
    all_in: bool | None


def classify_bet(bet: RiverBet) -> str:
    """Classify exact pot sizing without rounding a basis-point bucket."""
    if bet.pot_before is None or bet.pot_after is None or bet.pot_before <= 0:
        return "unknown"
    amount = bet.pot_after - bet.pot_before
    if amount <= 0 or bet.sizing_bp is None or bet.sizing_bp != amount * 10000 // bet.pot_before:
        return "unknown"
    if bet.effective_stack is None or bet.effective_stack <= 0 or bet.all_in is None:
        return "unknown"
    if amount < bet.pot_before:
        return "short_all_in" if bet.all_in or amount >= bet.effective_stack else "other_size"
    if amount != bet.pot_before:
        return "over_pot"
    # Either player running out of chips prevents a meaningful heads-up raise.
    return "pot_no_raise_rights" if bet.all_in or bet.effective_stack <= amount else "pot"


class StageEvent(NamedTuple):
    hand: int
    action_no: int
    position: int
    action: str
    pot_before: int | None
    pot_after: int | None
    sizing_bp: int | None
    effective_stack: int | None
    all_in: bool | None
    to_call: int | None
    max_seats: int
    stake: int
    start_time: Any
    texture: int | None
    street_action_no: int | None
    session_id: int | None
    dealt_seats: int | None = None
    currency: str | None = None

    def bet(self) -> RiverBet:
        return RiverBet(self.pot_before, self.pot_after, self.sizing_bp, self.effective_stack, self.all_in)


def _events(
    db: Any,
    line: str,
    street: str,
    position: str,
    action: str | None = None,
    date_from: Any = None,
    date_to: Any = None,
    first: bool = False,
) -> list[StageEvent]:
    """Read candidate event keys through the existing line compiler."""
    filters: dict[str, Any] = {
        "game": "omahahi",
        "limit": "pl",
        "tournament": False,
        "street": street,
        "seat_role": position,
        "action_line": line,
    }
    if action is not None:
        filters["action_taken"] = action
    if date_from is not None:
        filters["date_from"] = date_from
    if date_to is not None:
        filters["date_to"] = date_to
    compiled = for_database(db, compile_decision_ids(Query("opportunities", filters), _placeholder(db), _backend_name(db)))
    # The subquery and parameters come from the trusted query compiler.
    cursor = db.get_cursor()
    cursor.execute(compiled.sql, compiled.params)  # nosec B608  # nosemgrep
    keys = [(int(row[0]), int(row[2])) for row in cursor.fetchall()]
    # Fetch event details with bound IDs. The compiler owns the decision query.
    sql = """SELECT A.handId, A.actionNo, A.position, A.actionType, A.potBefore,
        A.potAfter, A.sizingBp, A.effectiveStack, A.allIn, A.toCall,
        G.maxSeats, G.bigBlind, H.startTime,
        (SELECT BF.textureMask FROM BoardFeatures BF WHERE BF.handId = H.id
          AND BF.boardId = 1 AND BF.streetName = 'river' LIMIT 1), A.streetActionNo, H.sessionId,
        H.seats, G.currency
        FROM HandsActions A
        JOIN Hands H ON H.id = A.handId JOIN Gametypes G ON G.id = H.gametypeId
        WHERE H.bombPot = 0 AND H.splashPot = 0
          AND H.runItTwice IS FALSE
          AND NOT EXISTS (SELECT 1 FROM Boards B WHERE B.handId = H.id AND B.boardId > 1)
          AND (? = 1 OR (H.playersAtStreet1 = 2 AND A.playersInHand = 2))
          AND (? = 0 OR A.streetActionNo = 1)
          AND A.handId IN ("""
    placeholder = _placeholder(db)
    query = _batch_query(sql, placeholder)
    seen: set[tuple[int, int]] = set()
    events = []
    for start in range(0, len(keys), 200):
        batch = set(keys[start : start + 200])
        ids = tuple(sorted({key[0] for key in batch}))
        # The query contains only fixed SQL and placeholders; IDs are bound.
        cursor.execute(query, (int(street == "preflop"), int(first), *_pad_ids(ids)))  # nosec B608  # nosemgrep
        for row in cursor.fetchall():
            key = (int(row[0]), int(row[1]))
            if key in batch and key not in seen:
                seen.add(key)
                events.append(StageEvent(*row))
    events.sort(key=lambda event: (event.hand, event.action_no))
    return events


_ID_PARAMETERS = ", ".join("?" for _ in range(200))


def _batch_query(prefix: str, placeholder: str) -> str:
    if placeholder not in ("?", "%s"):
        raise ValueError("Unsupported database placeholder")
    return (prefix + _ID_PARAMETERS + ")").replace("?", placeholder)


def _pad_ids(ids: tuple[int, ...]) -> tuple[int | None, ...]:
    return ids + (None,) * (200 - len(ids))


def _responses(db: Any, bets: list[StageEvent]) -> dict[tuple[int, int], tuple[Any, ...]]:
    """Read the immediately following action in batches, never a later answer."""
    keys = [(b.hand, b.action_no + 1) for b in bets]
    result: dict[tuple[int, int], tuple[Any, ...]] = {}
    query = _batch_query(
        "SELECT handId, actionNo, position, actionType, toCall, street, streetActionNo, playerId "
        "FROM HandsActions WHERE handId IN (", _placeholder(db),
    )
    cursor = db.get_cursor()
    for start in range(0, len(keys), 200):
        batch = keys[start : start + 200]
        wanted = set(batch)
        ids = tuple(sorted({key[0] for key in batch}))
        cursor.execute(query, _pad_ids(ids))  # nosec B608  # nosemgrep
        for hand, no, pos, action, to_call, street, street_action_no, player in cursor.fetchall():
            key = (int(hand), int(no))
            if key not in wanted:
                continue
            # Identical duplicates carry the same evidence. Conflicts stay censored.
            response = (pos, action, to_call, street, street_action_no, player)
            if key not in result:
                result[key] = response
            elif result[key] != response:
                result[key] = (None, None, None, None, None, None)
    return result


class LocalExposure(NamedTuple):
    """Local drill-down only. Never serialize this object as aggregate evidence."""

    hand: int
    response_action: int
    player: int | None
    session: int | None
    line: str
    texture: int | None
    seats: int | None
    stake_cents: int | None
    depth: str
    month: str | None
    sizing: str
    response: str | None
    currency: str | None = None


def _month(value: Any) -> str | None:
    if value is None:
        return None
    text = value.isoformat() if hasattr(value, "isoformat") else str(value)
    if len(text) < 7 or text[4] != "-" or not text[:4].isdigit() or not text[5:7].isdigit():
        return None
    return text[:7] if 1 <= int(text[5:7]) <= 12 else None


def _exposure(e: StageEvent, label: str, kind: str, response: str | None, player: int | None) -> LocalExposure:
    depth = e.effective_stack * 100 // e.stake if e.effective_stack and e.stake and e.stake > 0 else None
    return LocalExposure(
        e.hand, e.action_no + 1, player, e.session_id, label, e.texture, e.max_seats,
        e.stake, CASH_DEPTHS.bucket_of(depth), _month(e.start_time), kind, response, e.currency,
    )


def _valid_response(e: StageEvent, response: tuple[Any, ...] | None, kind: str, position: int) -> bool:
    if response is None or e.street_action_no is None or e.effective_stack is None:
        return False
    if e.pot_before is None or e.pot_after is None:
        return False
    expected_position = -1 if position == 0 and e.dealt_seats == 2 else position
    amount = e.pot_after - e.pot_before
    return (
        response[0] == expected_position
        and response[1] in ("folds", "calls", "raises")
        and response[2] == min(amount, e.effective_stack)
        and response[3] == BOARD_STREET_INDEX["river"]
        and response[4] == e.street_action_no + 1
        and not (response[1] == "raises" and kind == "pot_no_raise_rights")
    )


def checkthrough_analysis(
    db: Any, *, date_from: Any = None, date_to: Any = None,
) -> tuple[dict[str, Any], tuple[LocalExposure, ...]]:
    """Return separate denominators and outcomes for R1 and R2.

    D01 counts the preflop call, D02 the first flop decision, D03 the first
    turn decision after flop checks, and D04 the first river decision after
    turn checks. D05 requires that river decision. D06/D07 describe BB's
    decision and check, D08 the ensuing BTN opportunity. D09 counts exact
    pot exposures including the separately marked no-raise-rights stratum.
    D10-D13 reconcile only valid immediate responses. Missing responses are
    censored and remain in D09.
    """
    kw = {"date_from": date_from, "date_to": date_to}
    pre = _events(db, "srp_btn_raised", "preflop", "BB", "calls", **kw)
    flop = _events(db, "srp_btn_open_bb_call", "flop", "BB", first=True, **kw)
    turn = _events(db, "srp_btn_flop_checkthrough", "turn", "BB", first=True, **kw)
    river = [
        e for e in _events(db, "srp_btn_checks_through", "river", "BB", first=True, **kw)
        if e.action in ("checks", "bets") and e.to_call == 0
    ]
    btn = [
        e for e in _events(db, "srp_btn_checks_through_bb_checked", "river", "BTN", **kw)
        if e.action in ("checks", "bets") and e.to_call == 0
    ]
    leads = [e for e in river if e.action == "bets"]
    bets = [e for e in btn if e.action == "bets"]
    counts = {
        "D01": len(pre),
        "D02": len(flop),
        "D03": len(turn),
        "D04": len(river),
        "D05": len(river),
        "D06": len(river),
        "D07": sum(e.action == "checks" for e in river),
        "D08": len(btn),
    }
    lines = {}
    exposures = []
    for label, candidates, expected_pos in (("R1", bets, -2), ("R2", leads, 0)):
        responses = _responses(db, candidates)
        sizing: Counter[str] = Counter()
        outcomes: Counter[str] = Counter()
        strata: Counter[str] = Counter()
        censored = 0
        for e in candidates:
            kind = classify_bet(e.bet())
            sizing[kind] += 1
            if kind not in ("pot", "pot_no_raise_rights"):
                continue
            strata[kind] += 1
            r = responses.get((e.hand, e.action_no + 1))
            if not _valid_response(e, r, kind, expected_pos):
                censored += 1
                exposures.append(_exposure(e, label, kind, None, None))
                continue
            if r is None:
                raise ValueError("Missing validated response")
            outcomes[r[1]] += 1
            exposures.append(_exposure(e, label, kind, r[1], r[5]))
        lines[label] = {
            "D09": sum(strata.values()),
            "D10": sum(outcomes.values()),
            "D11": outcomes["folds"],
            "D12": outcomes["calls"],
            "D13": outcomes["raises"],
            "sizing": dict(sorted(sizing.items())),
            "exposure_strata": dict(sorted(strata.items())),
            "censored": censored,
        }
    return {"schema": "fpdb-plo4-checkthrough/v1", "denominators": counts, "lines": lines}, tuple(exposures)


def measure_checkthrough(db: Any, *, date_from: Any = None, date_to: Any = None) -> dict[str, Any]:
    """Return descriptive denominators without local decision identifiers."""
    summary, _ = checkthrough_analysis(db, date_from=date_from, date_to=date_to)
    return summary


def _counts(items: list[LocalExposure]) -> dict[str, int | None]:
    valid = [e for e in items if e.response is not None]
    outcomes = Counter(e.response for e in valid)
    players = {e.player for e in valid}
    sessions = {e.session for e in valid}
    return {
        "decisions": len(valid), "hands": len({e.hand for e in valid}),
        "players": None if None in players else len(players),
        "sessions": None if None in sessions else len(sessions),
        "folds": outcomes["folds"], "calls": outcomes["calls"], "raises": outcomes["raises"],
        "censored": len(items) - len(valid),
    }


def grouped_summary(db: Any, *, date_from: Any = None, date_to: Any = None) -> dict[str, Any]:
    """Aggregate valid first responses by public scope and declared cash depth bands.

    Cluster counts are distinct local IDs among valid responses. If any ID is
    missing, the corresponding count remains unknown. Export requires a
    separate disclosure check, including complementary suppression.
    """
    summary, exposures = checkthrough_analysis(db, date_from=date_from, date_to=date_to)
    groups: dict[tuple, list[LocalExposure]] = {}
    for e in exposures:
        key = (e.line, e.texture, e.seats, e.stake_cents, e.depth, e.month, e.sizing, e.currency)
        groups.setdefault(key, []).append(e)
    rows = []
    for key, items in sorted(groups.items(), key=lambda pair: repr(pair[0])):
        rows.append(dict(
            zip(("line", "texture", "seats", "stake_cents", "depth", "month", "sizing", "currency"), key, strict=True),
            **_counts(items),
        ))
    return {
        "schema": "fpdb-plo4-checkthrough-groups/v1",
        "window": {"from": str(date_from) if date_from is not None else None,
                   "to": str(date_to) if date_to is not None else None},
        "groups": rows,
        "line_totals": {line: _counts([e for e in exposures if e.line == line]) for line in ("R1", "R2")},
        "denominators": summary["denominators"], "lines": summary["lines"],
    }
