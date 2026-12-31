"""Synthetic Pacific all-in ante settlements and contradictory evidence."""

import os
import tempfile
from contextlib import ExitStack, contextmanager
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial
from fpdb_3_legacy.PacificPokerToFpdb import PacificPoker


def history(*, big=12800, small=2900, awards=None, returned=None):
    if awards is None:
        awards = [("Short", 2 * min(big, small))]
    lines = "\n".join(f"{player} collected [ {amount} ]" for player, amount in awards)
    if returned is not None:
        player, amount = returned
        lines += f"\nUncalled ante [ {amount} ] returned to {player}"
    big_cards, small_cards = ("Js, Qd", "2h, 3d") if awards[0][0] == "Big" else ("2h, 3d", "Js, Qd")
    return f"""***** 888poker Hand History for Game 123456789 *****
0/0 Blinds No Limit Hold'em - *** 31 12 2026-12:00:00
Tournament #987654321 Free 2 Max (Real Money)
Seat 1 is the button
Seat 1: Big ( {big} in chips )
Seat 2: Short ( {small} in chips )
Big posts ante [ {big} ]
Short posts ante [ {small} ]
** Dealing down cards **
Dealt to Big [ {big_cards} ]
** Dealing flop ** [ 6c, 7d, 8h ]
** Dealing turn ** [ 9s ]
** Dealing river ** [ Tc ]
Big shows [ {big_cards} ]
Short shows [ {small_cards} ]
{lines}
"""


def parse(text, config):
    parser = PacificPoker(config=config, in_path="synthetic.txt", autostart=False)
    parser.setFileType("", "utf8")
    parser.whole_file = text
    return parser.processHand(text)


@pytest.mark.parametrize("awards,returned", [
    ([("Short", 5800)], None),
    ([("Short", 5800), ("Big", 9900)], ("Big", 9900)),
    ([("Short", 5800), ("Big", 9900)], None),
])
def test_unmatched_ante_is_returned_once(awards, returned, legacy_config):
    hand = parse(history(awards=awards, returned=returned), legacy_config)
    hand.totalPot()
    assert getattr(hand, "pacific_raw_ante_awards") == tuple((p, Decimal(n)) for p, n in awards)
    assert getattr(hand, "pacific_ante_return") == ("Big", Decimal(9900))
    assert hand.pot.returned == {"Big": Decimal(9900)}
    assert hand.pot.common == {"Big": Decimal(2900), "Short": Decimal(2900)}
    assert hand.stacks == {"Big": Decimal(9900), "Short": Decimal(0)}
    assert hand.totalpot == 5800 and hand.rake == 0
    assert dict(hand.collectees) == {"Short": Decimal(5800)}
    hand.assembleHand()
    assert hand.handsplayers["Big"]["totalProfit"] == -290000
    assert hand.handsplayers["Short"]["totalProfit"] == 290000


def test_same_seat_can_win_the_pot_and_receive_a_refund(legacy_config):
    hand = parse(history(awards=[("Big", 15700)], returned=("Big", 9900)), legacy_config)
    assert dict(hand.collectees) == {"Big": Decimal(5800)}
    assert hand.stacks["Big"] == 9900
    assert hand.totalpot == 5800
    hand.assembleHand()
    assert hand.handsplayers["Big"]["totalProfit"] == 290000
    assert hand.handsplayers["Short"]["totalProfit"] == -290000


def test_euro_refund_and_player_named_uncalled(legacy_config):
    source = history(awards=[("Short", 5800)], returned=("Big", 9900))
    source = source.replace("Big", "Uncalled").replace("[ 9900 ] returned", "[ €9900 ] returned")
    hand = parse(source, legacy_config)
    assert hand.pot.returned == {"Uncalled": Decimal(9900)}
    assert dict(hand.collectees) == {"Short": Decimal(5800)}


def test_equal_antes_remain_unchanged(legacy_config):
    hand = parse(history(big=2900), legacy_config)
    assert hand.totalpot == 5800
    assert hand.pot.common == {"Big": Decimal(2900), "Short": Decimal(2900)}
    assert not hasattr(hand, "pacific_ante_return")


def test_high_low_quartering_is_a_valid_contested_award(legacy_config):
    from types import SimpleNamespace

    parser = PacificPoker(config=legacy_config, in_path="synthetic.txt", autostart=False)
    refunds = []
    hand = SimpleNamespace(gametype={"type": "tour", "category": "omahahilo"}, sb=0, bb=0,
                           pot=SimpleNamespace(antes={"Big": Decimal(15700), "Short": Decimal(5800)}, returned={}),
                           stacks={"Big": 0, "Short": 0}, actions={}, actionStreets=[], handText="",
                           addUncalledAnte=lambda player, amount: refunds.append((player, amount)))
    awards = [("Big", Decimal(4350)), ("Short", Decimal(7250))]
    assert parser._settle_allin_antes(hand, awards) == awards
    assert refunds == [("Big", Decimal(9900))]
    assert hand.pot.returned == {"Big": Decimal(9900)}


@pytest.mark.parametrize("awards,returned", [
    ([("Short", 5800)], ("Big", 9000)),
    ([("Short", 6800)], None),
    ([("Short", 15700)], None),
    ([("Short", 5800)], ("Short", 9900)),
    ([("Big", 10000), ("Short", 5700)], None),
])
def test_contradictory_evidence_is_refused(awards, returned, legacy_config):
    with pytest.raises(FpdbHandPartial, match="Pacific"):
        parse(history(awards=awards, returned=returned), legacy_config)


def test_genuine_side_pot_is_not_treated_as_an_ante_refund(legacy_config):
    source = history(big=100, small=100, awards=[("Big", 3000), ("Third", 2000)])
    source = source.replace("2 Max", "3 Max").replace("Big ( 100", "Big ( 1000")
    source = source.replace("Short ( 100", "Short ( 2000")
    source = source.replace("Big posts ante", "Seat 3: Third ( 2000 in chips )\nBig posts ante")
    source = source.replace("** Dealing down cards **", "Third posts ante [ 100 ]\n** Dealing down cards **")
    source = source.replace("** Dealing flop **", "Big bets [ 900 ]\nShort raises [ 1900 ]\nThird calls [ 1900 ]\n** Dealing flop **")
    source = source.replace("Big shows", "Third shows [ 4h, 5d ]\nBig shows")
    hand = parse(source, legacy_config)
    hand.totalPot()
    assert not hasattr(hand, "pacific_ante_return")
    assert hand.totalpot == 5000
    assert hand.pot.committed == {"Big": Decimal(900), "Short": Decimal(1900), "Third": Decimal(1900)}
    assert dict(hand.collectees) == {"Big": Decimal(3000), "Third": Decimal(2000)}
    assert sum(value for value, _ in hand.pot.pots) + sum(hand.pot.common.values()) == 5000


@pytest.mark.parametrize("mutation", ["omit", "double"])
def test_refund_oracle_kills_mutations(monkeypatch, mutation, legacy_config):
    from fpdb_3_legacy.Hand import Hand

    original = Hand.addUncalledAnte

    def mutated(self, player, amount):
        if mutation == "double":
            original(self, player, 2 * amount)

    monkeypatch.setattr(Hand, "addUncalledAnte", mutated)
    hand = parse(history(), legacy_config)
    with pytest.raises(AssertionError):
        assert hand.pot.common["Big"] == 2900
        assert hand.stacks["Big"] == 9900


@contextmanager
def disposable_database(config, backend):
    from fpdb_3_legacy.Database import Database
    from tools.wave9_database_parity import _server

    with ExitStack() as stack:
        temporary = stack.enter_context(tempfile.TemporaryDirectory(
            prefix="fpdb-pacific-", dir="/tmp" if os.name == "posix" else None))
        params = stack.enter_context(_server(backend, Path(temporary), os.environ.get("FPDB_PACIFIC_2207_MYSQL_BINARY")))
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
        assert importer.addImportFile(str(path), "PacificPoker")
        return importer.runImport()
    finally:
        importer.database = None
        importer.close()


@pytest.mark.parametrize("backend", ["sqlite", *filter(None, os.environ.get("FPDB_PACIFIC_2207_ENGINES", "").split(","))])
def test_real_import_restart_duplicate_and_conflict(legacy_config, tmp_path, backend):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Hand import hand_factory
    from tests.test_atomic_hand_admission_2166 import counts

    path = tmp_path / "pacific-synthetic.txt"
    path.write_text(history(awards=[("Short", 5800), ("Big", 9900)], returned=("Big", 9900)), encoding="utf-8")
    conflict = tmp_path / "pacific-conflict.txt"
    conflict.write_text(path.read_text().replace("Short", "Other"), encoding="utf-8")
    invalid = tmp_path / "pacific-invalid.txt"
    invalid.write_text(history(awards=[("Short", 6800)]).replace("123456789", "123456790"), encoding="utf-8")

    def profits(db):
        cursor = db.get_cursor()
        cursor.execute("SELECT P.name, HP.totalProfit FROM HandsPlayers HP JOIN Players P ON P.id=HP.playerId")
        return dict(cursor.fetchall())

    expected = {"Big": -290000, "Short": 290000}
    with disposable_database(legacy_config, backend) as db:
        assert import_file(legacy_config, db, path)[:2] == (1, 0)
        db.commit()
        before = counts(db)
        assert before["Hands"] == 1
        assert profits(db) == expected
        fresh = Database(legacy_config)
        try:
            assert profits(fresh) == expected
            cursor = fresh.get_cursor()
            cursor.execute("SELECT id, finalPot FROM Hands")
            ((hand_id, final_pot),) = cursor.fetchall()
            assert final_pot == 580000
            replay = hand_factory(hand_id, legacy_config, fresh)
            assert replay.totalpot == 5800
            assert replay.collectees["Short"] == 5800
            assert replay.pot.common == {"Big": Decimal(2900), "Short": Decimal(2900)}
            assert replay.stacks["Big"] == 9900
            assert replay.pot.returned == {"Big": Decimal(9900)}
            assert import_file(legacy_config, fresh, path)[:2] == (0, 1)
            assert counts(fresh) == before
            conflict_result = import_file(legacy_config, fresh, conflict)
            assert conflict_result[:5] == (0, 0, 1, 0, 0)
            assert counts(fresh) == before
            invalid_result = import_file(legacy_config, fresh, invalid)
            assert invalid_result[:5] == (0, 0, 1, 0, 0)
            assert counts(fresh) == before
            assert profits(fresh) == expected
        finally:
            fresh.disconnect()
