"""Regression coverage for Draw pressure order and SQLite batching.

Synthetic SQLite only. Real SQL selector, batch loader, decision and transition
code. Normalized actions and eight minimal read templates replace the importer,
Hand.select and DerivedStats. The ordering test changes only dict insertion order.
No production database, room rules, samples or server configuration are needed.
"""

import sqlite3
import sys
from contextlib import closing
from itertools import permutations
from types import SimpleNamespace as NS

import pytest

from fpdb_3_legacy import research_draw_advantage as research
from fpdb_3_legacy import research_hand_batch
from fpdb_3_legacy.hand_read import execute_hand_read
from fpdb_3_legacy.research_draw_batch import BatchHandLoader

WORDS = {"checks": 11, "calls": 6, "bets": 8, "discards": 12, "stands pat": 9}
EVENTS = (
    (1, "A", "stands pat", 0),
    (1, "B", "discards", 1),
    (1, "A", "checks", None),
    (1, "B", "bets", None),
    (1, "A", "calls", None),
    (2, "A", "stands pat", 0),
    (2, "B", "discards", 2),
    (2, "A", "bets", None),
    (2, "B", "calls", None),
    (3, "A", "discards", 1),
    (3, "B", "stands pat", 0),
    (3, "A", "checks", None),
    (3, "B", "checks", None),
)
READS = {
    "get_gameinfo_from_hid": "SELECT h.id FROM Hands h WHERE h.id=? LIMIT 1",
    "singleHand": "SELECT h.id FROM Hands h WHERE id=?",
    "handActions": """SELECT a.actionNo,a.streetActionNo,a.street,p.name,a.playerId,
        a.actionId,a.amount,a.raiseTo,a.numDiscarded,a.allIn
        FROM Hands h JOIN HandsActions a ON h.id=a.handId JOIN Players p ON a.playerId=p.id
        WHERE h.id=? ORDER BY h.id,a.actionNo""",
    **{
        key: f"SELECT {alias}.actionNo FROM HandsActions {alias} WHERE {alias}.handId=? /* {key} */"
        for key, alias in [
            ("playerHand", "hp"),
            ("get_hands_showdown", "hs"),
            ("get_hands_cashout", "hc"),
            ("get_hands_splash", "hp"),
        ]
    },
}
ORDER = tuple(range(1, 14))


def build(conn, size):
    conn.executescript("""
        CREATE TABLE Hands(id INTEGER PRIMARY KEY,gametypeId,heroSeat);
        CREATE TABLE Gametypes(id,category);
        INSERT INTO Gametypes VALUES(1,'27_3draw');
        CREATE TABLE Players(id,name);
        INSERT INTO Players VALUES(1,'A'),(2,'B');
        CREATE TABLE HandsActions(handId,playerId,actionNo,streetActionNo,street,
                                  actionId,amount,raiseTo,numDiscarded,allIn);
        CREATE INDEX ix ON HandsActions(handId,actionNo);
    """)
    players = {"A": {"position": "S"}, "B": {"position": 0}}
    template = {}
    local = [0] * 4
    for i, (street, player, action, cards) in enumerate(EVENTS, 1):
        local[street] += 1
        template[i] = dict(
            actionNo=i,
            streetActionNo=local[street],
            street=street,
            player=player,
            actionType=action,
            actionId=WORDS[action],
            amount=10 if action in ("bets", "calls") else 0,
            raiseTo=None,
            numDiscarded=cards,
            allIn=False,
            position=players[player]["position"],
            toCall=10 if action == "calls" else 0,
        )
    ids = tuple(range(1, size + 1))
    for hid in ids:
        conn.execute("INSERT INTO Hands VALUES(?,1,1)", (hid,))
        conn.executemany(
            "INSERT INTO HandsActions VALUES(?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    hid,
                    1 if r["player"] == "A" else 2,
                    i,
                    r["streetActionNo"],
                    r["street"],
                    r["actionId"],
                    r["amount"],
                    None,
                    r["numDiscarded"],
                    0,
                )
                for i, r in template.items()
            ],
        )
    conn.commit()
    db = NS(config=None, get_cursor=conn.cursor, backend=4, sql=NS(query=dict(READS, placeholder="?")))
    order = list(ORDER)

    def factory(hid, _config, source):
        def read(key, sql):
            cur = source.get_cursor()
            execute_hand_read(cur, key, sql, (hid,))
            return cur.fetchall()

        read("get_gameinfo_from_hid", "SELECT h.id FROM Hands h WHERE h.id=? LIMIT 1")
        read("singleHand", "SELECT h.id FROM Hands h WHERE id=?")
        identities = tuple((*row[:-1], bool(row[-1])) for row in read(
            "handActions",
            "SELECT a.actionNo,a.streetActionNo,a.street,p.name,a.playerId,"
            "a.actionId,a.amount,a.raiseTo,a.numDiscarded,a.allIn "
            "FROM Hands h JOIN HandsActions a ON h.id=a.handId JOIN Players p ON a.playerId=p.id "
            "WHERE h.id=? ORDER BY h.id,a.actionNo",
        ))
        for key in ("playerHand", "get_hands_showdown", "get_hands_cashout", "get_hands_splash"):
            read(key, READS[key])
        assert read("hero_seat", "SELECT heroSeat FROM Hands WHERE id=?") == [(1,)]
        read("handProvenance", "SELECT id FROM Hands WHERE id=?")
        rows = {i: template[i].copy() for i in order}
        return NS(
            handid=90000 + hid,
            handid_selected=hid,
            sitename="PokerStars",
            _persisted_action_identities=identities,
            actionStreets=["BLINDSANTES", "DEAL", "DRAWONE", "DRAWTWO", "DRAWTHREE"],
            gametype={"base": "draw", "category": "27_3draw"},
            stats=NS(getStats=lambda _: None, getHandsActions=lambda: rows, getHandsPlayers=lambda: players),
        )

    def report(mode="individual"):
        loader = {
            "individual": lambda hid: factory(hid, None, db),
            "forced": BatchHandLoader(db, ids),
            "automatic": None,
        }[mode]
        queries = []
        conn.set_trace_callback(queries.append)
        try:
            result = research.run_draw_advantage_research(
                db, {"game": ["27_3draw"]}, load_hand=loader, rule_profile_for_hand=lambda _: None
            )
        finally:
            conn.set_trace_callback(None)
        assert result.coverage["loaded_hands"] == size
        sql = [q for q in queries if q.strip().upper().startswith("SELECT")]
        batches = mode == "forced" or (mode == "automatic" and size >= 40)
        assert len(sql) == 1 + 9 * ((size + 127) // 128 if batches else size)
        assert sum("/* batch */" in q for q in sql) == (9 * ((size + 127) // 128) if batches else 0)
        return result

    def change(delta):
        row = conn.execute(
            "UPDATE HandsActions SET streetActionNo=streetActionNo+? WHERE handId=? AND actionNo=8", (delta, size)
        )
        assert row.rowcount == 1
        conn.commit()

    return report, change, order, factory


@pytest.mark.parametrize("permutation", list(permutations((6, 7, 8, 9))))
def test_pressure_is_independent_of_mapping_order(permutation):
    with closing(sqlite3.connect(":memory:")) as conn:
        report, change, order, _ = build(conn, 1)
        clean = report()
        calls = [r for r in clean.transition_ledger if r["kind"] == "call_then_pat"]
        assert [(r["source_action_no"], r["bettor"], r["outcome"]) for r in calls] == [(9, "A", "pat")]
        assert calls[0]["draw_reference"]
        change(1000)
        expected = report()
        assert not any(r["source_action_no"] == 9 for r in expected.transition_ledger)
        order[5:9] = permutation
        actual = report()
        change(-1000)
        assert report().as_dict() == clean.as_dict()
        assert actual.coverage["unreconciled_decisions"] == [
            dict(database_hand_id=1, player_id="A", action_no=8, reason="action_sequence_mismatch")
        ]
        assert actual.decision_ledger == expected.decision_ledger
        assert actual.as_dict() == expected.as_dict(), [
            field for field in expected.as_dict() if expected.as_dict()[field] != actual.as_dict()[field]
        ]


@pytest.mark.parametrize("size", [39, 40, 127, 128, 129])
def test_sqlite_boundaries_and_last_hand(monkeypatch, size):
    # Match the minimal synthetic schema while exercising the real batch cursor.
    def synthetic_batch_sql(key, placeholder, count):
        marks = ",".join([placeholder] * count)
        if key == "handActions":
            return ("SELECT a.handId,a.actionNo,a.streetActionNo,a.street,p.name,a.playerId,"
                    "a.actionId,a.amount,a.raiseTo,a.numDiscarded,a.allIn FROM HandsActions a "
                    "JOIN Players p ON a.playerId=p.id WHERE a.handId IN (" + marks + ") "
                    "ORDER BY a.handId,a.actionNo /* batch */")
        if key == "hero_seat":
            return "SELECT id,heroSeat FROM Hands WHERE id IN (" + marks + ") /* batch */"
        return "SELECT id,id FROM Hands WHERE id IN (" + marks + ") /* batch */"

    monkeypatch.setattr(research_hand_batch, "batch_read_sql", synthetic_batch_sql)
    with closing(sqlite3.connect(":memory:")) as conn:
        report, change, _, factory = build(conn, size)
        monkeypatch.setitem(sys.modules, "fpdb_3_legacy.Hand", NS(hand_factory=factory))

        def compare():
            ref = report()
            for mode in ("forced", "automatic"):
                assert report(mode).as_dict() == ref.as_dict()
            return ref

        baseline = compare()
        assert {(r["database_hand_id"], r["action_no"]) for r in baseline.decision_ledger} == {
            (hid, n) for hid in range(1, size + 1) for n in (3, 4, 5, 8, 9, 12, 13)
        }
        change(1000)
        after = compare()
        assert after.coverage["unreconciled_decisions"] == [
            dict(database_hand_id=size, player_id="A", action_no=8, reason="action_sequence_mismatch")
        ]
        for field, key in [("decision_ledger", "action_no"), ("transition_ledger", "source_action_no")]:
            assert list(getattr(after, field)) == [
                r
                for r in getattr(baseline, field)
                if r["database_hand_id"] != size or r[key] != (8 if key == "action_no" else 9)
            ]
        change(-1000)
        assert compare().as_dict() == baseline.as_dict()
