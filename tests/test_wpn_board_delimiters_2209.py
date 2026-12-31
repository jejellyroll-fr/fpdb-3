"""Synthetic WPN board delimiter and settlement admission regression."""

import os
import tempfile
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

import pytest
from test_fpdb3_parser_regressions import ProbeConfig, Winning, parse

from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial


def history():
    return """Hand #90002209 - Holdem(No Limit) - $0.05/$0.10 - 2026/12/31 12:00:00 UTC
Synthetic 6-max Seat #1 is the button
Seat 1: Alpha ($10)
Seat 2: Beta ($10)
Alpha posts the small blind $0.05
Beta posts the big blind $0.10
*** HOLE CARDS ***
Alpha calls $0.05
Beta checks
*** FLOP *** [2c 3d 4h]
Beta checks
Alpha bets $0.05
Beta calls $0.05
*** TURN *** [2c 3d 4h] [5s]
Beta checks
Alpha checks
*** RIVER *** [2c 3d 4h 5s] [2d]
Beta checks
Alpha checks
*** SHOW DOWN ***
Alpha shows [Ah Ad]
Beta mucks hand
*** SUMMARY ***
Total pot $0.30 | Rake $0.01
Board [2c 3d 4h 5s 2d]
Seat 1: Alpha (button) showed [Ah Ad] and won $0.29
Seat 2: Beta (big blind) did not show and lost
"""


def damaged():
    import re

    return re.sub(r"(\*\*\* (?:FLOP|TURN|RIVER) \*\*\* )\[", r"\1\t", history()).replace("] [", "] \t")


def test_control_preserves_board_money_and_award():
    source = history().replace("*** HOLE CARDS ***", "*** HOLE CARDS ***\n\t")
    hand = parse(Winning, source)
    assert hand.board["FLOP"] == ["2c", "3d", "4h"]
    assert hand.board["TURN"] == ["5s"]
    assert hand.board["RIVER"] == ["2d"]
    assert dict(hand.collectees) == {"Alpha": Decimal(".29")}
    assert (hand.totalpot, hand.rake) == (Decimal(".30"), Decimal(".01"))


@pytest.mark.parametrize("source", [
    damaged(),
    history().replace("[2c 3d 4h]", "[2c 3d 4h", 1),
    history().replace("[5s]", "\t5s]", 1),
    history().replace("[2d]", "[2d", 1).replace("won $0.29", "won $0.28"),
    history().replace("*** RIVER *** [2c 3d 4h 5s] [2d]", "*** RIVER ***"),
])
def test_damaged_board_refused_without_player_data(source):
    with pytest.raises(FpdbHandPartial, match="Malformed WPN community card delimiters") as exc:
        parse(Winning, source)
    assert "Alpha" not in str(exc.value)


def test_next_hand_recovers_after_refusal():
    reader = Winning(ProbeConfig(), in_path="HH20160510 G9000123.txt", autostart=False, sitename="WinningPoker")
    reader.setFileType("", "utf8")
    reader.whole_file = damaged() + "\n\n" + history()
    with pytest.raises(FpdbHandPartial):
        reader.processHand(damaged())
    assert reader.processHand(history()).collectees["Alpha"] == Decimal(".29")


@pytest.mark.parametrize("filename,award", [
    ("7Stud-8max-USD-0.04-0.08-201907.CASHID-TN-Gorham GAMETYPE.txt", ".36"),
    ("7StudHL-8max-USD-0.10-0.20-202607.five.card.showdown.CASHID-TN-Braselton GAMETYPE.txt", ".74"),
])
def test_existing_net_pot_stud_summaries(filename, award):
    source = (Path(__file__).resolve().parents[1] / "regression-test-files/cash/Winning/Stud" / filename).read_text().split("\n\nHand #", 1)[0]
    hand = parse(Winning, source)
    assert sum(hand.collectees.values(), Decimal(0)) == Decimal(award)


def test_contradictory_award_is_refused():
    with pytest.raises(FpdbHandPartial, match="awards conflict"):
        parse(Winning, history().replace("won $0.29", "won $0.28"))


def test_missing_delimiter_mutation_is_detected(monkeypatch):
    monkeypatch.setattr(Winning, "_validate_board_delimiters", staticmethod(lambda _text: None))
    with pytest.raises(AssertionError):
        try:
            hand = parse(Winning, damaged())
        except FpdbHandPartial:
            pytest.fail("Mutation unexpectedly refused the damaged hand")
        assert hand.collectees.get("Alpha") == Decimal(".29")
        assert hand.board.get("RIVER") == ["2d"]


def test_unmatched_award_becoming_rake_mutation_is_detected(monkeypatch):
    monkeypatch.setattr(Winning, "readCollectPot", lambda self, hand: None)
    hand = parse(Winning, history())
    assert hand.rake == Decimal(".30")
    with pytest.raises(AssertionError):
        assert hand.rake == Decimal(".01")
        assert hand.collectees.get("Alpha") == Decimal(".29")


@contextmanager
def disposable_database(config, backend):
    from fpdb_3_legacy.Database import Database
    from tools.wave9_database_parity import _server

    if backend == "sqlite":
        db = Database(config)
        try:
            db.recreate_tables()
            yield db
        finally:
            db.disconnect()
        return
    with tempfile.TemporaryDirectory(prefix="fpdb-wpn-", dir="/tmp" if os.name == "posix" else None) as temporary, \
            _server(backend, Path(temporary), os.environ.get("FPDB_WPN_2209_MYSQL_BINARY")) as params:
        config.get_db_parameters().update(params)
        db = Database(config)
        try:
            db.recreate_tables()
            yield db
        finally:
            db.disconnect()


def import_file(config, db, path):
    from fpdb_3_legacy.Importer import Importer

    importer = Importer(None, {"testData": False, "threads": 1}, config)
    importer.database.disconnect()
    importer.database = db
    try:
        assert importer.addImportFile(str(path), "WinningPoker")
        return importer.runImport()
    finally:
        importer.database = None
        importer.close()


@pytest.mark.parametrize("backend", ["sqlite", *filter(None, os.environ.get("FPDB_WPN_2209_ENGINES", "").split(","))])
def test_real_import_retry_and_refusal(legacy_config, tmp_path, backend):
    from fpdb_3_legacy.analytics_query import Query, run_query
    from fpdb_3_legacy.Database import Database
    from tests.test_atomic_hand_admission_2166 import counts

    valid = tmp_path / "valid.txt"
    valid.write_text(history(), encoding="utf-8")
    conflict = tmp_path / "conflict.txt"
    conflict.write_text(history().replace("Beta", "Other"), encoding="utf-8")
    invalid = tmp_path / "invalid.txt"
    invalid.write_text(damaged().replace("90002209", "90002210"), encoding="utf-8")
    contradictory = tmp_path / "contradictory.txt"
    contradictory.write_text(
        history().replace("90002209", "90002211").replace("won $0.29", "won $0.28"), encoding="utf-8",
    )

    def values(db):
        cursor = db.get_cursor()
        cursor.execute("SELECT finalPot FROM Hands")
        pots = list(cursor.fetchall())
        cursor.execute("SELECT P.name, HP.winnings, HP.totalProfit FROM HandsPlayers HP JOIN Players P ON P.id=HP.playerId")
        return pots, {name: (won, profit) for name, won, profit in cursor.fetchall()}

    expected = ([(30,)], {"Alpha": (29, 14), "Beta": (0, -15)})
    with disposable_database(legacy_config, backend) as db:
        empty = counts(db)
        assert import_file(legacy_config, db, invalid)[0] == 0
        assert counts(db) == empty
        assert import_file(legacy_config, db, contradictory)[0] == 0
        assert counts(db) == empty
        assert import_file(legacy_config, db, valid)[:2] == (1, 0)
        db.commit()
        before = counts(db)
        assert values(db) == expected
        fresh = Database(legacy_config)
        try:
            assert values(fresh) == expected
            report = run_query(fresh, Query(metric="total_profit", group_by=("player",)))
            assert {row.group["player"]: row.value for row in report.rows} == {"Alpha": 14, "Beta": -15}
            assert import_file(legacy_config, fresh, valid)[:2] == (0, 1)
            assert counts(fresh) == before
            assert import_file(legacy_config, fresh, conflict)[0] == 0
            assert counts(fresh) == before
            assert import_file(legacy_config, fresh, invalid)[0] == 0
            assert counts(fresh) == before
            assert values(fresh) == expected
        finally:
            fresh.disconnect()
