"""Sort every hand the Hand Viewer loaded, not just the page on screen (#941).

The Hand Viewer loads every matching hand id but rebuilds only the page it shows,
so a click on a column header used to sort that page alone: sorting by Net showed
the biggest pot of the page, and the next page went on in hand-id order. Here the
values a column sorts on are read from the database for every loaded hand, without
rebuilding any Hand, and the whole id list is sorted before the page is cut.

Everything here is Qt-free. The hero of each hand is not decided here: the caller
passes the same rule the viewer uses to build a row (``hero_for``), so a sorted
column and the values shown in it always describe the same player.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from types import SimpleNamespace
from typing import Any, NamedTuple

#: Ids bound per query: well under SQLite's 999-variable floor.
CHUNK = 500


class SortKeys(NamedTuple):
    """What each sortable column of a hand sorts on, for the hand's hero."""

    date: Any
    stakes: int
    players: int
    position: int
    start_cards: int
    won: int
    bet: int
    net: int
    pot: int
    rake: int
    hand_id: int
    site_hand_no: int
    splash: int


#: Hand Viewer column name -> the SortKeys field it sorts on. Columns that are
#: not here (flags, actions, board, made hand, game) still sort the page only.
SORTABLE: dict[str, str] = {
    "Date": "date",
    "Stakes": "stakes",
    "Players": "players",
    "Pos": "position",
    "Street0": "start_cards",
    "Won": "won",
    "Bet": "bet",
    "Net": "net",
    "Total Pot": "pot",
    "Rake": "rake",
    "HandId": "hand_id",
    "SiteHandNo": "site_hand_no",
    "Splash": "splash",
}


def position_rank(position: Any) -> int:
    """Order of play preflop: SB, BB, then the earliest seat (9) down to the button (0)."""
    code = str(position or "").strip().upper()
    if code == "S":
        return 0
    if code == "B":
        return 1
    if code.isdigit():
        return 2 + (9 - int(code))
    return 99


def fetch_sort_rows(
    cursor: Any, query: str, placeholder: str, hand_ids: Sequence[int], chunk: int = CHUNK
) -> dict[int, list[tuple]]:
    """Every seat row of ``hand_ids`` (the ``handViewerSortRows`` columns), by hand id."""
    rows: dict[int, list[tuple]] = {}
    unique = list(dict.fromkeys(hand_ids))
    for start in range(0, len(unique), chunk):
        batch = unique[start : start + chunk]
        sql = query.replace("<hand_ids>", ", ".join([placeholder] * len(batch)))
        cursor.execute(sql, batch)  # nosemgrep - one bound placeholder per id
        for row in cursor.fetchall():
            rows.setdefault(int(row[0]), []).append(tuple(row))
    return rows


def build_sort_keys(
    rows_by_hand: dict[int, list[tuple]],
    hero_for: Callable[[int, Any], str | None],
) -> dict[int, SortKeys]:
    """The sort keys of each hand whose hero ``hero_for(hand_id, hand)`` names.

    ``hand`` carries what the viewer's hero rule reads: ``sitename`` and ``players``
    as ``[seat, name]`` pairs. A hand with no hero has no keys: it sorts last.
    """
    keys: dict[int, SortKeys] = {}
    for hand_id, rows in rows_by_hand.items():
        first = rows[0]
        hand = SimpleNamespace(sitename=first[6], players=[[None, row[7]] for row in rows])
        hero = hero_for(hand_id, hand)
        mine = next((row for row in rows if row[7] == hero), None)
        if mine is None:
            continue
        # As the row shows them: Won is the collected amount, Bet what was committed
        # (uncalled bets already returned) and Net their difference. totalProfit is
        # not used: it also takes away pooled antes and adds splash payouts.
        winnings, committed = int(mine[10] or 0), int(mine[11] or 0)
        keys[hand_id] = SortKeys(
            date=first[1],
            stakes=int(first[2] or 0),
            players=len(rows),
            position=position_rank(mine[8]),
            start_cards=int(mine[9] or 0),
            won=winnings,
            bet=committed,
            net=winnings - committed,
            pot=int(first[3] or 0),
            rake=sum(int(row[12] or 0) for row in rows),
            hand_id=hand_id,
            site_hand_no=int(first[4] or 0),
            splash=int(first[5] or 0),
        )
    return keys


def sorted_hand_ids(hand_ids: Iterable[int], keys: dict[int, SortKeys], column: str, descending: bool) -> list[int]:
    """``hand_ids`` ordered by ``column``; hands without keys keep their order, last.

    Equal values keep the hand-id order, so the same click always gives the same list.
    """
    field = SORTABLE[column]
    ids = list(dict.fromkeys(hand_ids))
    known = [hand_id for hand_id in ids if hand_id in keys]
    unknown = [hand_id for hand_id in ids if hand_id not in keys]
    known.sort(key=lambda hand_id: hand_id)
    known.sort(key=lambda hand_id: _comparable(getattr(keys[hand_id], field)), reverse=descending)
    return known + unknown


def _comparable(value: Any) -> Any:
    """Dates may come back as datetimes or ISO text: compare them as text."""
    if isinstance(value, (int, float)):
        return value
    return str(value)
