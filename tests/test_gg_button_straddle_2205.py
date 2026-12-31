"""Synthetic GGPoker Short Deck button straddles conserve each seat's chips."""

import os
import tempfile
from contextlib import ExitStack, contextmanager
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.GGPokerToFpdb import GGPoker


def history(*, ante="0.10", blind="0.10", steps=("0.20", "0.61"), spelling="straddle", stack="0.71"):
    final = Decimal(steps[-1])
    pot = 2 * (Decimal(ante) + final)
    posts = "\n".join(f"Button: {spelling} ${step}" for step in steps)
    return f"""Poker Hand #SD123456789: ShortDeck No Limit (${blind}/${blind}) - 2022/07/10 21:30:00
Table 'Synthetic' 6-max Seat #1 is the button
Seat 1: Button (${stack} in chips)
Seat 2: Opponent ($10 in chips)
Button: posts the ante ${ante}
Opponent: posts the ante ${ante}
Button: posts button blind ${blind}
{posts}
*** HOLE CARDS ***
Dealt to Button [6s 7d]
Opponent: calls ${final}
*** FLOP *** [8c 9h Ts]
*** TURN *** [8c 9h Ts] [Jh]
*** RIVER *** [8c 9h Ts Jh] [Qd]
*** SHOWDOWN ***
Opponent: shows [Qs Qh]
Button: shows [6s 7d]
Opponent collected ${pot:.2f} from pot
*** SUMMARY ***
Total pot ${pot:.2f} | Rake $0
Board [8c 9h Ts Jh Qd]
"""


def parse(text, config):
    reader = GGPoker(config=config, in_path="synthetic.txt", autostart=False, sitename="GGPoker")
    reader.setFileType("", "utf8")
    reader.whole_file = text
    return reader.processHand(text)


@pytest.mark.parametrize("spelling", ["straddle", "posts straddle"])
@pytest.mark.parametrize("ante,blind,steps,stack", [
    ("0.10", "0.10", ("0.20", "0.61"), "0.71"),
    ("0.02", "0.02", ("0.04",), "10.00"),
])
def test_button_straddle_is_one_live_contribution(spelling, ante, blind, steps, stack, legacy_config):
    hand = parse(history(ante=ante, blind=blind, steps=steps, spelling=spelling, stack=stack), legacy_config)
    hand.totalPot()
    final = Decimal(steps[-1])
    paid = Decimal(ante) + final
    assert hand.pot.committed["Button"] == final
    assert hand.pot.common["Button"] == Decimal(ante)
    assert hand.pot.common["Opponent"] == Decimal(ante)
    assert hand.totalpot == 2 * paid
    assert hand.rake == 0
    assert hand.collectees["Opponent"] == 2 * paid
    assert sum(hand.pot.committed.values()) + sum(hand.pot.common.values()) == hand.totalpot
    assert hand.stacks["Button"] == Decimal(stack) - paid >= 0
    assert hand.stacks["Opponent"] == Decimal("10") - paid
    assert sorted(a[1] for a in hand.actions["BLINDSANTES"] if a[0] == "Button") == ["ante", "straddle"]
    assert [a[1] for a in hand.actions["PREFLOP"] if a[0] == "Opponent"] == ["calls"]
    hand.assembleHand()
    assert hand.handsplayers["Button"]["position"] == 0
    assert not hand.handsplayers["Button"]["street0VPI"]
    assert not hand.handsplayers["Button"]["raisedFirstIn"]


def three_seat_history():
    source = history()
    return (source.replace("Seat 2: Opponent", "Seat 3: Opponent")
            .replace("Button: posts the ante", "Seat 2: Other ($10 in chips)\nButton: posts the ante")
            .replace("Opponent: posts the ante $0.10", "Other: posts the ante $0.10\nOpponent: posts the ante $0.10\nOther: posts big blind $0.10")
            .replace("Opponent: calls", "Other: folds\nOpponent: calls")
            .replace("$1.42", "$1.62"))


def assert_three_seat_money(config):
    hand = parse(three_seat_history(), config)
    hand.totalPot()
    assert dict(hand.pot.committed) == {"Button": Decimal("0.61"), "Other": Decimal("0.10"), "Opponent": Decimal("0.61")}
    assert hand.pot.common["Other"] == Decimal("0.10")
    assert hand.totalpot == Decimal("1.62")
    assert sum(hand.pot.committed.values()) + sum(hand.pot.common.values()) == hand.totalpot
    assert sum(hand.collectees.values()) + hand.rake == hand.totalpot
    assert [a[1] for a in hand.actions["PREFLOP"]] == ["folds", "calls"]


def test_other_blind_is_preserved(legacy_config):
    assert_three_seat_money(legacy_config)


@pytest.mark.parametrize("mutation", ["double_button", "drop_other"])
def test_money_oracle_kills_blind_mutations(monkeypatch, mutation, legacy_config):
    from fpdb_3_legacy.Hand import Hand

    original = Hand.addBlind

    def mutated(self, player, blindtype, amount, **kwargs):
        if mutation == "drop_other" and player == "Other" and blindtype == "big blind":
            return None
        original(self, player, blindtype, amount, **kwargs)
        if mutation == "double_button" and player == "Button" and blindtype == "straddle":
            original(self, player, "button blind", "0.10")

    monkeypatch.setattr(Hand, "addBlind", mutated)
    with pytest.raises(AssertionError):
        assert_three_seat_money(legacy_config)


@contextmanager
def disposable_database(config, backend):
    from fpdb_3_legacy.Database import Database

    if backend == "sqlite":
        db = Database(config)
        try:
            db.recreate_tables()
            yield db
        finally:
            db.disconnect()
        return
    from tools.wave9_database_parity import _server

    # Keep socket paths short and use only servers created for this test.
    with ExitStack() as stack:
        temporary = stack.enter_context(tempfile.TemporaryDirectory(
            prefix="fpdb-gg-", dir="/tmp" if os.name == "posix" else None))
        params = stack.enter_context(_server(backend, Path(temporary), os.environ.get("FPDB_GG_2205_MYSQL_BINARY")))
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
        assert importer.addImportFile(str(path), "GGPoker")
        return importer.runImport()
    finally:
        importer.database = None
        importer.close()


@pytest.mark.parametrize("backend", ["sqlite", *filter(None, os.environ.get("FPDB_GG_2205_ENGINES", "").split(","))])
def test_real_import_restart_duplicate_and_conflict(legacy_config, tmp_path, backend):
    from fpdb_3_legacy.Database import Database
    from tests.test_atomic_hand_admission_2166 import counts

    path = tmp_path / "gg-synthetic.txt"
    path.write_text(history(), encoding="utf-8")
    conflict = tmp_path / "gg-conflict.txt"
    conflict.write_text(history().replace("Opponent", "Different"), encoding="utf-8")

    def profits(db):
        cursor = db.get_cursor()
        cursor.execute("SELECT P.name, HP.totalProfit FROM HandsPlayers HP JOIN Players P ON P.id=HP.playerId")
        return dict(cursor.fetchall())

    with disposable_database(legacy_config, backend) as db:
        assert import_file(legacy_config, db, path)[:2] == (1, 0)
        db.commit()
        before = counts(db)
        assert before["Hands"] == 1
        assert profits(db) == {"Button": -71, "Opponent": 71}
        fresh = Database(legacy_config)
        try:
            assert profits(fresh) == {"Button": -71, "Opponent": 71}
            assert import_file(legacy_config, fresh, path)[:2] == (0, 1)
            assert counts(fresh) == before
            result = import_file(legacy_config, fresh, conflict)
            assert result[0] == 0 and result[2] == 1
            assert counts(fresh) == before
            assert profits(fresh) == {"Button": -71, "Opponent": 71}
        finally:
            fresh.disconnect()
