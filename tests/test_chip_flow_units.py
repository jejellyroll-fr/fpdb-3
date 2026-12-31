"""Big-blind values use each hand's verified denominator."""

import sqlite3
from fractions import Fraction
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.chip_flow_units import normalized_amount, sample_predicates
from fpdb_3_legacy.chip_flows import FlowFilter, load_flows


def test_mixed_blinds_are_normalized_per_hand():
    assert normalized_amount([(1, 100), (2, -100)], {1: 50, 2: 100}) == Fraction(1)
    assert normalized_amount([(1, 100), (2, -100)], {1: 50}) is None
    assert normalized_amount([(1, 100)], {1: 0}) is None


def test_filters_require_reference_player_and_keep_full_ledger():
    with pytest.raises(ValueError):
        FlowFilter(position="B")
    clauses, params = sample_predicates(FlowFilter(variant="holdem", limit_type="nl",
                                                   player_id=12, position="B"), "?")
    assert "g.category = ?" in clauses
    assert "g.limitType = ?" in clauses
    assert any("EXISTS" in clause and "hp.position" in clause for clause in clauses)
    assert params == ("holdem", "nl", 12, "B")


def test_filters_precede_limit_and_provisional_hands_are_excluded():
    connection = sqlite3.connect(":memory:")
    connection.executescript("""
        CREATE TABLE Hands(id, startTime, gametypeId, tourneyId, finalPot, splashPot, bombPot, sourceResolved);
        CREATE TABLE Gametypes(id, type, currency, category, limitType, bigBlind);
        CREATE TABLE HandsPlayers(handId, playerId, seatNo, position, committed, common, winnings, rake, isCashOut);
        CREATE TABLE Players(id, name);
        CREATE TABLE HandsCashout(handId);
        INSERT INTO Gametypes VALUES(1,'ring','EUR','holdem','nl',50),(2,'ring','EUR','omahahi','pl',100);
        INSERT INTO Players VALUES(12,'A'),(13,'B');
        INSERT INTO Hands VALUES(1,'2026-01-01',1,NULL,200,0,0,NULL),(2,'2026-01-02',1,NULL,200,0,0,0),
                                (3,'2026-01-03',2,NULL,200,0,0,1);
        ALTER TABLE Hands ADD COLUMN sourceProvenance TEXT;
        INSERT INTO HandsPlayers VALUES(1,12,1,'B',100,0,0,0,0),(1,13,2,'S',100,0,195,5,0),
                                       (2,12,1,'B',100,0,0,0,0),(2,13,2,'S',100,0,195,5,0),
                                       (3,12,1,'S',100,0,0,0,0),(3,13,2,'B',100,0,195,5,0);
    """)
    db = SimpleNamespace(sql=SimpleNamespace(query={"placeholder": "?"}), get_cursor=connection.cursor,
                         _get_table_columns=lambda _table: ["sourceProvenance", "sourceResolved"])
    report, _ = load_flows(db, FlowFilter(limit=1, variant="holdem", player_id=12, position="B"))
    assert report.examined == 1
    assert {h for edge in report.groups[0].edges for h in edge.hand_ids} == {1}
    connection.close()


def test_legacy_big_blind_actions_are_verified_by_id():
    from fpdb_3_legacy.chip_flow_units import load_blinds

    connection = sqlite3.connect(":memory:")
    connection.executescript("""
        CREATE TABLE Hands(id, gametypeId);
        CREATE TABLE Gametypes(id, bigBlind, base);
        CREATE TABLE HandsActions(handId, actionId, actionType, amount);
        INSERT INTO Gametypes VALUES(1,50,'hold'),(2,100,'hold');
        INSERT INTO Hands VALUES(1,1),(2,1),(3,2),(4,1);
        INSERT INTO HandsActions VALUES(1,4,NULL,50),(2,4,'big blind',50),
            (2,4,NULL,50),(3,4,NULL,50),(4,3,'small blind',50);
    """)
    db = SimpleNamespace(sql=SimpleNamespace(query={"placeholder": "?"}), get_cursor=connection.cursor)
    try:
        assert load_blinds(db, [1, 2, 3, 4]) == {1: 50}
    finally:
        connection.close()
