"""Synthetic native 2-7 Razz ranking, persistence and display evidence."""

import io
import os
import tempfile
from contextlib import ExitStack
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy import derived_stats_allin
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.GuiReplayer import TableState
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.KingsClubToFpdb import KingsClub
from fpdb_3_legacy.lowball_value import evaluate_lowball_evidence
from fpdb_3_legacy.replay_render import _board_runs, _razz27_showdown, build_replay_model, frame_from_state
from tools.wave9_database_parity import _server


def _history(revealed):
    show = "Beta shows [3d 4s 7d 5h 2s 9c Jd]\n" if revealed else ""
    return f"""#900001581: Limit 2-7 Razz - 10/20
2026-01-01 12:00:00
Table 'Synthetic' Seat 1 is the button
Seat 1: Alpha (1000)
Seat 2: Beta (1000)
Alpha: posts ante 5
Beta: posts ante 5
*** 3RD STREET ***
Dealt to Alpha: [As 2d 3c]
Dealt to Beta: [X X 7d]
Alpha completes 10
Beta calls 10
*** 4TH STREET ***
Dealt to Alpha: [4h]
Dealt to Beta: [5h]
Beta bets 10
Alpha calls 10
*** 5TH STREET ***
Dealt to Alpha: [5s]
Dealt to Beta: [2s]
Beta bets 20
Alpha calls 20
*** 6TH STREET ***
Dealt to Alpha: [Qd]
Dealt to Beta: [9c]
Alpha checks
Beta checks
*** 7TH STREET ***
Dealt to Alpha: [Kh]
Dealt to Beta: [X]
Alpha checks
Beta checks
Alpha shows [As 2d 3c 4h 5s Qd Kh]
{show}*** SUMMARY ***
Beta wins pot (90) from pot
Rake 0
"""


def _engines():
    names = list(filter(None, os.environ.get("FPDB_RAZZ27_ENGINES", "").split(",")))
    if len(set(names)) != len(names) or any(n not in {"postgresql", "mariadb", "mysql"} for n in names):
        raise pytest.UsageError("FPDB_RAZZ27_ENGINES requires unique SQL backend names")
    return names


def _snapshot(db):
    cursor = db.get_cursor()
    try:
        def rows(sql):
            cursor.execute(sql)
            return sorted(tuple(row) for row in cursor.fetchall())

        stove = rows("""SELECT p.name, s.streetId, s.boardId, s.hiLo, s.rankId, s.value, s.cards
                        FROM HandsStove s JOIN Players p ON p.id = s.playerId""")
        money = rows("""SELECT p.name, hp.totalProfit, hp.rake, hp.handString
                        FROM HandsPlayers hp JOIN Players p ON p.id = hp.playerId""")
        pots = rows("""SELECT p.name, s.potId, s.boardId, s.hiLo, s.pot, s.collected, s.rake
                       FROM HandsPots s JOIN Players p ON p.id = s.playerId""")
        return stove, money, pots, rows("SELECT finalPot FROM Hands")
    finally:
        cursor.close()


def _check_replay(loaded, revealed, beta):
    output = io.StringIO()
    loaded.writeHand(output)
    assert "2-7 Razz" in output.getvalue()
    model = build_replay_model(loaded, info="", hero_name=loaded.hero)
    early = frame_from_state(loaded, model.states[0])
    assert all(not p.winning_cards and not p.combination for p in early.players)
    final = frame_from_state(loaded, model.states[-1])
    players = {p.name: p for p in final.players}
    assert players["Beta"].is_winner
    assert players["Alpha"].stack == players["Beta"].stack == 955
    assert not players["Alpha"].winning_cards
    if revealed:
        assert players["Beta"].winning_cards == frozenset(beta.result.cards)
        assert players["Beta"].combination == "2-7 low · 7-5-4-3-2"
        state = model.states[-1]
        alpha = state.players["Alpha"]
        was_folded, alpha.folded = alpha.folded, True
        try:
            winner = next(p for p in frame_from_state(loaded, state).players if p.name == "Beta")
            assert not winner.winning_cards and not winner.combination
        finally:
            alpha.folded = was_folded
    else:
        assert not players["Beta"].winning_cards and not players["Beta"].combination


def _check_evidence(revealed):
    alpha = evaluate_lowball_evidence("As 2d 3c 4h 5s Qd Kh".split(), "27", variant="27_razz",
                                     cutoff=4, component_id="low", source="known_cards")
    beta = evaluate_lowball_evidence(None, "27", variant="27_razz", cutoff=4,
                                    component_id="low", source="known_cards")
    assert alpha.status == "known" and alpha.result.key == (0, 12, 5, 4, 3, 2)
    # Beta's final best five uses the five, deuce, three, four and seven.
    if revealed:
        beta = evaluate_lowball_evidence("7d 3d 4s 5h 2s 9c Jd".split(), "27", variant="27_razz",
                                        cutoff=4, component_id="low", source="known_cards")
        assert beta.status == "known" and beta.result.key == (0, 7, 5, 4, 3, 2)
        assert beta.result.key < alpha.result.key
    else:
        assert beta.status == "missing" and beta.result is None
    return alpha, beta


def _open_db(stack, config, engine, tmp_path):
    db_params = config.get_db_parameters()
    config.get_db_parameters = lambda: db_params
    if engine == "sqlite":
        config.get_db_parameters().update({"db-backend": Database.SQLITE, "db-server": "sqlite",
                                           "db-databaseName": str(tmp_path / "razz.db")})
    else:
        directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-razz27-", dir="/tmp"))  # pylint: disable=consider-using-with
        config.get_db_parameters().update(stack.enter_context(
            _server(engine, Path(directory), os.environ.get("FPDB_RAZZ27_MYSQL_BINARY"))
        ))
    db = Database(config)
    stack.callback(db.disconnect)
    db.recreate_tables()
    return db


def _check_reopened(db, config, revealed, beta, before):
    db.disconnect()
    reopened = Database(config)
    try:
        assert _snapshot(reopened) == before
        cursor = reopened.get_cursor()
        try:
            cursor.execute("SELECT id FROM Hands")
            ((hand_id,),) = cursor.fetchall()
            loaded = hand_factory(hand_id, config, reopened)
            loaded.stats.getStats(loaded)
            loaded.prepInsert(reopened)
            loaded.assembleHand()
            _check_replay(loaded, revealed, beta)
        finally:
            cursor.close()
    finally:
        reopened.disconnect()


def test_replay_preserves_room_label_and_rejects_invalid_cards():
    cards = "7d 3d 4s 5h 2s 9c Jd".split()
    label, used = _razz27_showdown(cards, "Room description", True)
    assert label == "Room description" and used == frozenset("7d 3d 4s 5h 2s".split())
    for invalid in (cards[:-1], [*cards[:-1], "7d"], [*cards[:-1], "0x"]):
        assert _razz27_showdown(invalid, None, True) == (None, frozenset())
    assert _razz27_showdown(cards, None, False) == (None, frozenset())


def test_board_runs_remain_separate():
    assert _board_runs({}) == [[]]
    assert _board_runs({"FLOP": ["2c", "3d", "4h"], "TURN": ["5s"]}) == [["2c", "3d", "4h", "5s"]]
    assert _board_runs({"FLOP1": ["2c", "3d", "4h"], "TURN1": ["5s"], "TURN2": ["6s"]}) == [
        ["2c", "3d", "4h", "5s"], ["6s"],
    ]


def test_replay_completion_debits_only_the_increment_and_call():
    config = Config(file="HUD_config.xml.example")
    hand = KingsClub(config=config, in_path="synthetic", autostart=False).processHand(_history(True))
    state = TableState(hand)
    state.updateForAction(("Alpha", "bringin", Decimal(5), False))
    state.updateForAction(("Beta", "completes", Decimal(5), Decimal(10), Decimal(5), False))
    state.updateForAction(("Alpha", "calls", Decimal(5), False))
    assert state.bet == 10
    assert [(p.stack, p.chips) for p in state.players.values()] == [(990, 10), (990, 10)]


@pytest.mark.parametrize("engine", ["sqlite", *_engines()])
@pytest.mark.parametrize("revealed", [True, False])
@pytest.mark.parametrize("evaluator_enabled", [True, False])
def test_native_razz27_evidence_survives_reload(tmp_path, monkeypatch, engine, revealed, evaluator_enabled):
    source = tmp_path / "synthetic.txt"
    source.write_text(_history(revealed), encoding="utf-8")
    config = Config(file="HUD_config.xml.example")
    parsed = KingsClub(config=config, in_path=str(source), autostart=False).processHand(source.read_text())
    assert parsed.gametype["category"] == "27_razz"
    alpha, beta = _check_evidence(revealed)
    with ExitStack() as stack:
        db = _open_db(stack, config, engine, tmp_path)
        importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
        importer.database.disconnect()
        importer.database = db
        importer.setCallHud(False)
        stack.callback(importer.close)
        if not evaluator_enabled:
            monkeypatch.setattr(derived_stats_allin, "pokereval", None)
        assert importer.addImportFile(str(source), "KingsClub")
        assert importer.runImport()[:2] == (1, 0)
        before = _snapshot(db)
        monkeypatch.setattr(derived_stats_allin, "pokereval", None)
        importer.clearFileList()
        assert importer.addImportFile(str(source), "KingsClub")
        assert importer.runImport()[:2] == (0, 1)
        assert _snapshot(db) == before
        _check_reopened(db, config, revealed, beta, before)
    stove, money, pots, hand_money = before
    assert hand_money == [(9000,)]
    assert [(name, profit) for name, profit, _rake, _string in money] == [("Alpha", -4500), ("Beta", 4500)]
    assert pots == []  # One pot with no separate side-pot layers.
    terminal = {row[0]: row for row in stove if row[1] == 4}
    assert terminal["Alpha"][3] == "l" and terminal["Alpha"][5] == alpha.result.value
    assert terminal["Alpha"][6] == "Q5432"
    if revealed:
        assert terminal["Beta"][3] == "l" and terminal["Beta"][5] == beta.result.value
        assert terminal["Beta"][6] == "75432"
    else:
        assert "Beta" not in terminal or terminal["Beta"][5] == 0
