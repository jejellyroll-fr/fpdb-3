"""Sorting every loaded hand of the Hand Viewer, not only the page shown (#941)."""

from __future__ import annotations

import sqlite3
from datetime import datetime

import pytest

from fpdb_3_legacy.hand_viewer_sort import (
    SORTABLE,
    SortKeys,
    build_sort_keys,
    fetch_sort_rows,
    position_rank,
    sorted_hand_ids,
)
from fpdb_3_legacy.sql_queries_replayer import replayer_queries


def _keys(hand_id: int, **values) -> SortKeys:
    base = dict(
        date=f"2026-12-0{1 + hand_id % 5} 10:00:00",
        stakes=10,
        players=6,
        position=2,
        start_cards=0,
        won=0,
        bet=0,
        net=0,
        pot=0,
        rake=0,
        hand_id=hand_id,
        site_hand_no=hand_id * 10,
        splash=0,
    )
    base.update(values)
    return SortKeys(**base)


def test_preflop_order_is_sb_bb_then_earliest_seat_to_button() -> None:
    order = sorted(["0", "B", "3", "S", "1", "9", None], key=position_rank)

    assert order == ["S", "B", "9", "3", "1", "0", None]


def test_every_loaded_hand_is_ordered_not_one_page() -> None:
    ids = list(range(1, 251))
    keys = {hand_id: _keys(hand_id, net=(hand_id * 37) % 251 - 125) for hand_id in ids}

    ordered = sorted_hand_ids(ids, keys, "Net", descending=True)

    nets = [keys[hand_id].net for hand_id in ordered]
    assert nets == sorted(nets, reverse=True)
    assert ordered[0] == max(ids, key=lambda hand_id: keys[hand_id].net)


def test_ties_keep_hand_id_order_both_ways() -> None:
    keys = {hand_id: _keys(hand_id, pot=100) for hand_id in (5, 3, 9)}

    assert sorted_hand_ids([5, 3, 9], keys, "Total Pot", descending=False) == [3, 5, 9]
    assert sorted_hand_ids([5, 3, 9], keys, "Total Pot", descending=True) == [3, 5, 9]


def test_hands_without_a_hero_go_last_in_their_loaded_order() -> None:
    keys = {1: _keys(1, net=5), 2: _keys(2, net=-5)}

    assert sorted_hand_ids([7, 1, 6, 2], keys, "Net", descending=True) == [1, 2, 7, 6]
    assert sorted_hand_ids([7, 1, 6, 2], keys, "Net", descending=False) == [2, 1, 7, 6]


def test_dates_sort_whether_the_driver_returns_datetimes_or_text() -> None:
    keys = {
        1: _keys(1, date=datetime(2026, 12, 2, 9, 0)),
        2: _keys(2, date=datetime(2026, 12, 1, 23, 0)),
        3: _keys(3, date=datetime(2026, 12, 2, 8, 0)),
    }

    assert sorted_hand_ids([1, 2, 3], keys, "Date", descending=False) == [2, 3, 1]


def test_every_sortable_column_names_a_key() -> None:
    fields = set(SortKeys.__annotations__)

    assert set(SORTABLE.values()) <= fields


# Columns of handViewerSortRows:
# h.id, h.startTime, gt.bigBlind, h.finalPot, h.siteHandNo, h.splashPot,
# s.name, p.name, hp.position, hp.startCards, hp.winnings, hp.committed, hp.rake
def _row(hand_id, player, position="1", cards=0, winnings=0, committed=0, rake=0):
    return (
        hand_id,
        "2026-12-02 10:00:00",
        10,
        400,
        9000 + hand_id,
        0,
        "PokerStars",
        player,
        position,
        cards,
        winnings,
        committed,
        rake,
    )


def test_the_keys_describe_the_hero_the_viewer_would_pick() -> None:
    rows = {
        1: [
            _row(1, "alice", "B", cards=169, winnings=0, committed=40, rake=0),
            _row(1, "bob", "0", cards=12, winnings=380, committed=40, rake=20),
            _row(1, "carol", "S", cards=50, winnings=0, committed=20, rake=0),
        ],
        2: [_row(2, "dave", "1"), _row(2, "erin", "2")],
    }
    asked = []

    def hero_for(hand_id, hand):
        asked.append((hand_id, hand.sitename, [player[1] for player in hand.players]))
        return {1: "bob", 2: "nobody-here"}[hand_id]

    keys = build_sort_keys(rows, hero_for)

    assert asked[0] == (1, "PokerStars", ["alice", "bob", "carol"])
    assert set(keys) == {1}  # hand 2 has no hero at the table: no keys, sorts last
    bob = keys[1]
    assert (bob.won, bob.net, bob.bet) == (380, 340, 40)
    assert bob.position == position_rank("0")
    assert bob.start_cards == 12
    assert bob.players == 3
    assert bob.rake == 20
    assert (bob.pot, bob.site_hand_no, bob.stakes) == (400, 9001, 10)


class _RecordingCursor:
    def __init__(self, rows_by_id):
        self.rows_by_id = rows_by_id
        self.calls: list[tuple[str, list[int]]] = []
        self._result: list[tuple] = []

    def execute(self, sql, params):
        self.calls.append((sql, list(params)))
        self._result = [row for hand_id in params for row in self.rows_by_id.get(hand_id, [])]

    def fetchall(self):
        return self._result


def test_ids_are_bound_in_chunks_never_formatted_into_the_sql() -> None:
    cursor = _RecordingCursor({hand_id: [_row(hand_id, "bob")] for hand_id in range(1, 1201)})
    query = "select ... where h.id in (<hand_ids>)"

    rows = fetch_sort_rows(cursor, query, "?", [*range(1, 1201), 5], chunk=500)

    assert [len(params) for _sql, params in cursor.calls] == [500, 500, 200]
    for sql, params in cursor.calls:
        assert sql.count("?") == len(params)
        assert "1" not in sql.split("in (")[1]
    assert len(rows) == 1200


@pytest.fixture
def database():
    connection = sqlite3.connect(":memory:")
    connection.executescript(
        """
        create table Sites (id integer primary key, name text);
        create table Players (id integer primary key, name text, siteId int);
        create table Gametypes (id integer primary key, bigBlind int);
        create table Hands (id integer primary key, startTime timestamp, gametypeId int,
                            finalPot bigint, siteHandNo bigint, splashPot bigint);
        create table HandsPlayers (handId int, playerId int, position text, startCards int,
                                   winnings bigint, committed bigint, rake bigint);
        insert into Sites values (2, 'PokerStars');
        insert into Players values (1, 'alice', 2), (2, 'bob', 2);
        insert into Gametypes values (1, 10);
        insert into Hands values (11, '2026-12-02 10:00:00', 1, 300, 111, 0),
                                 (12, '2026-12-02 10:01:00', 1, 900, 112, 0);
        insert into HandsPlayers values (11, 1, 'B', 3, 300, 150, 10), (11, 2, '0', 4, 0, 150, 0),
                                        (12, 1, 'S', 5, 0, 450, 0), (12, 2, 'B', 6, 900, 450, 30);
        """
    )
    try:
        yield connection
    finally:
        connection.close()


def test_the_query_reads_every_seat_from_sqlite(database) -> None:
    query = replayer_queries()["handViewerSortRows"]

    rows = fetch_sort_rows(database.cursor(), query, "?", [12, 11])
    keys = build_sort_keys(rows, lambda _hand_id, _hand: "alice")

    assert {hand_id: len(seats) for hand_id, seats in rows.items()} == {11: 2, 12: 2}
    assert (keys[11].net, keys[12].net) == (150, -450)
    assert keys[12].rake == 30
    assert sorted_hand_ids([11, 12], keys, "Net", descending=False) == [12, 11]
