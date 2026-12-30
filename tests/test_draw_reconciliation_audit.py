"""FPDB-3 independent Draw reconciliation probes for #1565.

Run in a checkout with the project dependencies installed.
python -m pytest -o addopts= -q /path/to/test_draw_reconciliation_audit.py
Use -k 'not typed_index' to run just the 26 functional/contract cases.

Reference development 60620e774af69001db1375e8496460b92cc0f660
#1682 f10e3a8a13a914fc7f314ed27241602021ac6e51
#1697 7c2ea6a0ce852e70ccd38cc547ed08b73c9058fe

Uses the actual SQL selector, Research analyzer, situations and transition
classifiers. SQLite is in memory. Normalized rows stand in for the importer,
hand_factory and DerivedStats. No user database or native hand files.
Action codes are opaque test IDs. Classifiers consume actionType.
The typed_index cases are additional hardening probes for Python inputs.
"""

import sqlite3
from collections import Counter
from types import SimpleNamespace as NS

import pytest

from fpdb_3_legacy import research_draw_advantage as research

EVENTS = (
    (1, 1, "stands pat", 0), (1, 2, "discards", 1),
    (1, 1, "checks", None), (1, 2, "bets", None), (1, 1, "calls", None),
    (2, 1, "stands pat", 0), (2, 2, "discards", 2),
    (2, 1, "bets", None), (2, 2, "calls", None),
    (3, 1, "discards", 1), (3, 2, "stands pat", 0),
    (3, 1, "checks", None), (3, 2, "checks", None),
)


@pytest.fixture
def case():
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
        CREATE TABLE HandsActions(handId,playerId,actionNo,streetActionNo,street,
                                  actionId,amount,raiseTo,numDiscarded,allIn);
        CREATE TABLE Hands(id,gametypeId);
        INSERT INTO Hands VALUES(42,1);
        CREATE TABLE Gametypes(id,category);
        INSERT INTO Gametypes VALUES(1,'27_3draw');
        CREATE TABLE Players(id,name);
        INSERT INTO Players VALUES(1,'A'),(2,'B');
    """)
    db = NS(get_cursor=conn.cursor, backend=4, sql=NS(query={"placeholder": "?"}))
    rows = {}
    players = {"A": {"position": "S"}, "B": {"position": 0}}
    idx = Counter()
    codes = {"checks": 4, "calls": 6, "bets": 5, "discards": 14, "stands pat": 15}
    for number, (street, seat, word, count) in enumerate(EVENTS, 1):
        actor = "AB"[seat - 1]
        amount = 10 if word in ("bets", "calls") else 0
        rows[number] = dict(
            actionNo=number, streetActionNo=idx[street], street=street, player=actor,
            actionType=word, actionId=codes[word], amount=amount, raiseTo=None,
            numDiscarded=count, allIn=False, position=players[actor]["position"],
            toCall=10 if word == "calls" else 0,
        )
        conn.execute(
            "INSERT INTO HandsActions VALUES(42,?,?,?,?,?,?,?,?,?)",
            (seat, number, idx[street], street, codes[word], amount, None, count, 0),
        )
        idx[street] += 1
    conn.commit()

    def load(hand_id=42):
        source = tuple(conn.execute(
            "SELECT actionNo,streetActionNo,street,name,playerId,actionId,amount,"
            "raiseTo,numDiscarded,allIn FROM HandsActions JOIN Players ON playerId=id "
            "WHERE handId=? ORDER BY actionNo", (hand_id,),
        ))
        return NS(
            handid=101, handid_selected=hand_id, _persisted_action_identities=source,
            actionStreets=["BLINDSANTES", "DEAL", "DRAWONE", "DRAWTWO", "DRAWTHREE"],
            gametype={"base": "draw", "category": "27_3draw"},
            stats=NS(getStats=lambda _: None, getHandsActions=lambda: rows, getHandsPlayers=lambda: players),
        )

    def run(**filters):
        return research.run_draw_advantage_research(
            db, {"game": ["27_3draw"], **filters}, load_hand=load, rule_profile_for_hand=lambda _: None,
        )

    def edit(number, delta=10):
        cur = conn.execute(
            "UPDATE HandsActions SET streetActionNo=streetActionNo+? WHERE actionNo=?",
            (delta, number),
        )
        assert cur.rowcount == 1
        conn.commit()

    try:
        yield NS(run=run, edit=edit, load=load, rows=rows)
    finally:
        conn.close()


def rejected(report):
    return [
        (r["database_hand_id"], r["player_id"], r["action_no"])
        for r in report.coverage.get("unreconciled_decisions", [])
    ]


@pytest.mark.parametrize("number", range(1, 14))
def test_exact_sql_selection(case, number):
    before = case.run()
    assert {row["action_no"] for row in before.decision_ledger} == {3, 4, 5, 8, 9, 12, 13}
    assert {row["source_action_no"] for row in before.transition_ledger} == {1, 6, 9, 11}
    assert before.coverage["selected_action_ids"] == 13
    case.edit(number)
    try:
        changed = case.run()
        assert changed.decision_ledger == tuple(
            row for row in before.decision_ledger if row["action_no"] != number
        )
        # A corrupt draw can also invalidate an earlier transition that uses it.
        dependent_sources = {
            1: {1}, 6: {1, 6}, 7: {9}, 8: {9}, 9: {9}, 10: {6, 9}, 11: {9, 11},
        }.get(number, set())
        dependent_sources |= {row["source_action_no"] for row in before.transition_ledger
                              if row["bettor_final_action_no"] == number}
        assert changed.transition_ledger == tuple(
            row for row in before.transition_ledger if row["source_action_no"] not in dependent_sources
        )
        assert changed.transition_details == tuple(
            row for row in before.transition_details if row["decision_id"][3] not in dependent_sources
        )
        if number == 9:
            assert any(row["metric"] == "call_then_pat" for row in before.transition_rates)
            assert all(row["metric"] != "call_then_pat" for row in changed.transition_rates)
            assert not changed.transition_breakdown
        filtered = case.run(draw_number=[99, 99])
        assert not filtered.decision_ledger and not filtered.transition_ledger
        for report in (changed, filtered):
            assert rejected(report) == [(42, case.rows[number]["player"], number)]
            assert report.coverage["unreconciled_selected_actions"] == 1
    finally:
        case.edit(number, -10)
        assert case.run().as_dict() == before.as_dict()


@pytest.mark.parametrize("field", [
    "amount", "street", "actionId", "playerId", "allIn", "numDiscarded", "raiseTo", "actionNo", "missing",
])
def test_local_mismatch_plus_another_discrepancy(case, field):
    case.edit(9)
    hand = case.load()
    changed = [list(row) for row in hand._persisted_action_identities]
    if field == "missing":
        changed.pop()
    else:
        pos = {"amount": 6, "street": 2, "actionId": 5, "playerId": 4, "allIn": 9,
               "numDiscarded": 8, "raiseTo": 7, "actionNo": 0}[field]
        changed[2][pos] = 99
    hand._persisted_action_identities = tuple(map(tuple, changed))
    selected = {(row["player"], i) for i, row in case.rows.items()}
    result = research.analyze_draw_advantage_hands({42: hand}, selected_decisions={42: selected})
    assert not result.decision_ledger and not result.transition_ledger and not result.draw_matrix
    assert set(rejected(result)) == {(42, player, action) for player, action in selected}


def test_multiple_indices(case):
    case.edit(3)
    case.edit(9)
    assert sorted(rejected(case.run())) == [(42, "A", 3), (42, "B", 9)]


def test_wrong_actor(case):
    case.edit(9)
    result = research.analyze_draw_advantage_hands(
        {42: case.load()}, selected_decisions={42: {("A", 9), ("B", 4)}},
    )
    assert {row["action_no"] for row in result.decision_ledger} == {4}
    assert not rejected(result) and not result.transition_ledger


def test_strict_default(case):
    case.edit(9)
    with pytest.raises(research._DecisionIdentityError):
        research._verify_persisted_actions(case.load(), case.rows, required=True)


def test_no_recipient_for_invalid_indices(case):
    case.edit(9)
    with pytest.raises(research._DecisionIdentityError):
        research._hand_decisions(case.load(), None, 42, require_persisted_identity=True)


@pytest.mark.parametrize("field,number", [("actionNo", 1), ("streetActionNo", 2)])
@pytest.mark.parametrize("convert", [bool, float])
def test_typed_index(case, field, number, convert):
    """Equal numeric values must not mask a malformed index in strict mode."""
    rows = case.rows
    value = rows[number][field]
    assert isinstance(value, int) and not isinstance(value, bool) and value == 1
    altered = {**rows, number: {**rows[number], field: convert(1)}}
    with pytest.raises(research._DecisionIdentityError):
        research._verify_persisted_actions(case.load(), altered, required=True)
