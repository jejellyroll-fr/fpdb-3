"""Synthetic KingsClub Stud Hi-Lo direct completions and street evidence."""

from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.KingsClubToFpdb import KingsClub
from tests.helpers.analytics_golden import build_config
from tests.helpers.disposable_repair_sql import open_disposable_server
from tests.test_atomic_hand_admission_2166 import counts

ROOT = Path(__file__).resolve().parents[1]


def history():
    return """#90002214: Limit Seven Card Stud Hi-Lo - 10/20
2026-01-01 12:00:00
Table 'Synthetic' Seat 1 is the button
Seat 1: Alpha (1000)
Seat 2: Beta (1000)
Seat 3: Charlie (1000)
Alpha: posts ante 5
Beta: posts ante 5
Charlie: posts ante 5
Dealt to Alpha: [As 2d 3h]
Dealt to Beta: [X X 7d]
Dealt to Charlie: [X X Kh]
*** 3RD STREET ***
Alpha completes 10
Beta calls 10
Charlie folds
*** 4TH STREET ***
Dealt to Alpha: [4c]
Dealt to Beta: [8s]
Alpha bets 10
Beta calls 10
*** 5TH STREET ***
Dealt to Alpha: [5c]
Dealt to Beta: [9s]
Alpha bets 10
Beta calls 10
*** 6TH STREET ***
Dealt to Alpha: [6c]
Dealt to Beta: [Ts]
Alpha checks
Beta checks
*** 7TH STREET ***
Dealt to Alpha: [7c]
Dealt to Beta: [X]
Alpha checks
Beta checks
Alpha shows [As 2d 3h 4c 5c 6c 7c]
*** SUMMARY ***
Alpha wins pot (38) from pot (low)
Beta wins pot (37) from pot (high)
Rake 0
"""


def parse(config, source):
    return KingsClub(config=config, in_path="synthetic.txt", autostart=False).processHand(source)


def test_direct_completion_preserves_streets_and_cards(legacy_config):
    hand = parse(legacy_config, history())
    assert hand.gametype["category"] == "studhilo"
    assert hand.hero == "Alpha"
    assert hand.holecards["THIRD"]["Alpha"] == [["3h"], ["As", "2d"]]
    assert hand.holecards["THIRD"]["Beta"] == [["7d"], ["0x", "0x"]]
    assert hand.holecards["FOURTH"]["Alpha"][0] == ["4c"]
    assert hand.holecards["FIFTH"]["Alpha"][0] == ["5c"]
    assert hand.holecards["SIXTH"]["Alpha"][0] == ["6c"]
    assert hand.holecards["SEVENTH"]["Alpha"][1] == ["7c"]
    assert hand.holecards["SEVENTH"]["Beta"][1] == ["0x"]
    assert [a[:2] for a in hand.actions["THIRD"]] == [
        ("Alpha", "completes"), ("Beta", "calls"), ("Charlie", "folds"),
    ]
    assert not any(a[1] == "bringin" for a in hand.actions["THIRD"])
    assert all([a[0] for a in hand.actions[s]] == ["Alpha", "Beta"] for s in ("FOURTH", "FIFTH", "SIXTH", "SEVENTH"))
    assert hand.totalpot == Decimal(75)
    assert dict(hand.collectees) == {"Alpha": Decimal(38), "Beta": Decimal(37)}


def test_unmarked_later_streets_and_normal_bringin(legacy_config):
    marked = parse(legacy_config, history())
    unmarked = history()
    for n in (4, 5, 6, 7):
        unmarked = unmarked.replace(f"*** {n}TH STREET ***\n", "")
    hand = parse(legacy_config, unmarked)
    assert hand.actions == marked.actions
    assert hand.holecards == marked.holecards
    normal = history().replace("*** 3RD STREET ***\nAlpha completes 10\nBeta calls 10",
                               "Alpha brings in for 5\n*** 3RD STREET ***\nBeta completes 10\nAlpha calls 5")
    hand = parse(legacy_config, normal)
    assert [a[:2] for a in hand.actions["THIRD"]] == [
        ("Alpha", "bringin"), ("Beta", "completes"), ("Alpha", "calls"), ("Charlie", "folds"),
    ]
    assert hand.totalpot == 75


def test_shifted_markers_follow_the_dealt_cards(legacy_config):
    shifted = history().replace("*** 3RD STREET ***\n", "")
    for old, new in ((4, 3), (5, 4), (6, 5), (7, 6)):
        shifted = shifted.replace(f"*** {old}TH STREET ***", f"*** {new}{'RD' if new == 3 else 'TH'} STREET ***")
    hand = parse(legacy_config, shifted)
    control = parse(legacy_config, history())
    assert hand.actions == control.actions
    assert hand.holecards == control.holecards


def test_fold_and_all_in_do_not_invent_later_actions(legacy_config):
    fold = history().split("*** 4TH STREET ***")[0].replace("Beta calls 10", "Beta folds")
    fold += "Uncalled bet (10) returned to Alpha\n*** SUMMARY ***\nAlpha wins pot (15)\nRake 0\n"
    hand = parse(legacy_config, fold)
    assert [a[1] for a in hand.actions["THIRD"]] == ["completes", "folds", "folds"]
    assert all(not hand.actions[s] for s in ("FOURTH", "FIFTH", "SIXTH", "SEVENTH"))
    assert hand.totalpot == 15
    all_in = history().replace("Alpha (1000)", "Alpha (15)").replace("Beta (1000)", "Beta (15)")
    all_in = all_in.replace("Alpha completes 10", "Alpha completes 10, and is all-in")
    all_in = all_in.replace("Beta calls 10\nCharlie folds", "Beta calls 10, and is all-in\nCharlie folds", 1)
    all_in = all_in.replace("Alpha bets 10\nBeta calls 10\n", "").replace("Alpha checks\nBeta checks\n", "")
    all_in = all_in.replace("(38)", "(18)").replace("(37)", "(17)")
    hand = parse(legacy_config, all_in)
    assert hand.totalpot == 35
    assert all(not hand.actions[s] for s in ("FOURTH", "FIFTH", "SIXTH", "SEVENTH"))
    assert hand.actions["THIRD"][0][-1] and hand.actions["THIRD"][1][-1]


@pytest.mark.parametrize("before,after", [
    ("Dealt to Beta: [X X 7d]", "Dealt to Beta: [X X 3h]"),
    ("Dealt to Alpha: [4c]", "Dealt to Alpha: [As 2d 3h]"),
    ("*** 5TH STREET ***", "*** 6TH STREET ***"),
    ("Dealt to Beta: [8s]\n", ""),
    ("Dealt to Alpha: [4c]", "Dealt to Alpha: [Ks Qd Jh] [4c]"),
])
def test_contradictory_deals_are_refused(legacy_config, before, after):
    with pytest.raises(FpdbHandPartial):
        parse(legacy_config, history().replace(before, after))


def test_separate_razz_control(legacy_config):
    source = history().split("*** 4TH STREET ***")[0].replace("Seven Card Stud Hi-Lo", "2-7 Razz")
    source = source.replace("*** 3RD STREET ***\nAlpha completes 10\nBeta calls 10\nCharlie folds",
                            "Alpha brings in for 5\nBeta folds\nCharlie folds")
    source += "Uncalled bet (5) returned to Alpha\n*** SUMMARY ***\nAlpha wins pot (15)\nRake 0\n"
    hand = parse(legacy_config, source)
    assert hand.gametype["category"] == "27_razz"
    assert [a[:2] for a in hand.actions["THIRD"]] == [("Alpha", "bringin"), ("Beta", "folds"), ("Charlie", "folds")]
    assert hand.totalpot == 15


@pytest.mark.parametrize("mutation", ["street_offset", "fabricated_bringin"])
def test_stud_oracle_detects_mutations(legacy_config, monkeypatch, mutation):
    from fpdb_3_legacy.Hand import StudHand

    if mutation == "street_offset":
        original = KingsClub._mark_stud_completion_streets

        def shifted(self, hand):
            original(self, hand)
            hand.streets["FOURTH"], hand.streets["FIFTH"] = hand.streets["FIFTH"], hand.streets["FOURTH"]

        monkeypatch.setattr(KingsClub, "_mark_stud_completion_streets", shifted)
    else:
        monkeypatch.setattr(StudHand, "addComplete", lambda self, street, player, amount: self.addBringIn(player, amount))
    hand = parse(legacy_config, history())
    with pytest.raises(AssertionError):
        assert hand.holecards["FOURTH"]["Alpha"][0] == ["4c"]
        assert hand.actions["THIRD"][0][1] == "completes"


def _certify(tmp_path, config, db):
    path = tmp_path / "kings.txt"

    def run(source):
        path.write_text(source, encoding="utf-8")
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            assert importer.addImportFile(str(path), "KingsClub")
            return importer.runImport()
        finally:
            importer.close()

    assert run(history())[:2] == (1, 0)
    db.rollback()
    before = counts(db)
    db.rollback()
    fresh = Database(config)
    try:
        cursor = fresh.get_cursor()
        cursor.execute("SELECT id, finalPot FROM Hands")
        [(hand_id, pot)] = cursor.fetchall()
        assert pot == 7500
        cursor.execute("SELECT p.name, hp.winnings, hp.totalProfit FROM HandsPlayers hp "
                       "JOIN Players p ON p.id=hp.playerId")
        assert {name: (won, profit) for name, won, profit in cursor.fetchall()} == {
            "Alpha": (3800, 300), "Beta": (3700, 200), "Charlie": (0, -500),
        }
        cursor.execute("SELECT a.street, p.name, a.actionType FROM HandsActions a "
                       "JOIN Players p ON p.id=a.playerId WHERE a.street=0 ORDER BY a.actionNo")
        assert [(street, name, kind) for street, name, kind in cursor.fetchall()] == [
            (0, "Alpha", "completes"), (0, "Beta", "calls"), (0, "Charlie", "folds"),
        ]
        fresh.rollback()
        restored = hand_factory(hand_id, config, fresh)
        assert restored is not None
        assert restored.holecards["THIRD"]["Alpha"] == [["3h"], ["As", "2d"]]
        assert "4c" not in sum(restored.holecards["THIRD"]["Alpha"], [])
        assert restored.holecards["FOURTH"]["Alpha"][0] == ["4c"]
    finally:
        fresh.disconnect()
    assert run(history())[:2] == (0, 1)
    db.rollback()
    assert counts(db) == before
    db.rollback()
    conflict = run(history().replace("Alpha (1000)", "Alpha (1001)"))
    assert conflict[0] == 0 and conflict[2] == 1
    db.rollback()
    assert counts(db) == before
    db.rollback()


def test_sqlite_import_reload_and_retry(tmp_path):
    config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    db = Database(config)
    try:
        db.recreate_tables()
        _certify(tmp_path, config, db)
    finally:
        db.disconnect()


@pytest.mark.parametrize("backend", ["postgresql", "mysql84", "mariadb"])
def test_server_import_reload_and_retry(tmp_path, backend):
    config, db = open_disposable_server(tmp_path, backend, ROOT)
    try:
        db.recreate_tables()
        _certify(tmp_path, config, db)
    finally:
        try:
            db.drop_tables()
        finally:
            db.disconnect()
