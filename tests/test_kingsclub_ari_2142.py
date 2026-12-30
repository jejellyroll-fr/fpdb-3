"""Synthetic KingsClub Ari evidence, independent of private histories."""

import sqlite3
from decimal import Decimal

import pytest

from fpdb_3_legacy import Card
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.GuiReplayer import TableState
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError
from fpdb_3_legacy.KingsClubToFpdb import AriSettlementPartial, KingsClub


def test_ari_has_its_own_category():
    parser = KingsClub(config=Config(), in_path="synthetic.txt", autostart=False)
    header = "#90002142: Limit Ari - 200/400\n2026-01-01 12:00:00\n"
    assert parser.re_identify.search(header)
    assert parser.determineGameType(header)["category"] == "ari"
    assert parser.determineGameType(header.replace("Ari", "Badugi"))["category"] == "badugi"
    with pytest.raises(FpdbParseError):
        parser.determineGameType(header.replace("Ari", "AriX"))


ARI = """#90002142: Limit Ari - 200/400
2026-01-01 12:00:00
Table 'Synthetic' Seat 1 is the button
Seat 1: Alpha (2000)
Seat 2: Bravo (288.37)
Seat 3: Charlie (2000)
Seat 4: Delta (2000)
Alpha: posts the small blind 20
Delta: posts the big blind 40
Dealt to Alpha: [2c 3c 4c 5c 6c]
*** 1ST FLOP CARD *** [As]
Alpha calls 40
Bravo calls 40
Charlie calls 40
Delta checks
Alpha draws 1
Bravo draws 2
Charlie draws 2
Delta draws 1
Alpha bets 200
Bravo raises to 248.37
Charlie calls 248.37
Delta calls 248.37
Alpha calls 248.37
Alpha stands pat
Bravo draws 1
Charlie draws 2
Delta draws 1
Alpha checks
Charlie checks
Delta checks
Alpha stands pat
Bravo draws 1
Charlie draws 2
Delta draws 1
Alpha checks
Charlie checks
Delta checks
*** SUMMARY ***
Alpha wins pot (1150)
Rake 3.48
"""


def parse_text(tmp_path, legacy_config, text):
    path = tmp_path / "ari.txt"
    path.write_text(text)
    return KingsClub(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()


def test_ari_draws_board_and_all_in(tmp_path, legacy_config):
    (hand,) = parse_text(tmp_path, legacy_config, ARI)
    assert hand.board["FLOPET"] == ["As"]
    assert len(hand.holecards["DEAL"]["Alpha"][1]) == 5
    for street, expected in zip(("DRAWONE", "DRAWTWO", "DRAWTHREE"), ((1, 2, 2, 1), (0, 1, 2, 1), (0, 1, 2, 1))):
        exchanges = [a for a in hand.actions[street] if a[1] in ("discards", "stands pat")]
        assert [a[0] for a in exchanges] == ["Alpha", "Bravo", "Charlie", "Delta"]
        assert tuple(int(a[2]) if a[1] == "discards" else 0 for a in exchanges) == expected
    (raise_action,) = [a for a in hand.actions["DRAWONE"] if a[0] == "Bravo" and a[1] == "raises"]
    assert raise_action[2:4] == (Decimal("48.37"), Decimal("248.37"))
    assert raise_action[-1] is True
    assert all(a[1] == "discards" for s in ("DRAWTWO", "DRAWTHREE") for a in hand.actions[s] if a[0] == "Bravo")


@pytest.mark.parametrize(
    "old,new",
    [
        ("[As]", "[Ac Ad]"),
        ("[As]", "[2c]"),
        ("Alpha stands pat\nBravo draws 1", "Bravo draws 1\nAlpha stands pat"),
        ("Bravo draws 1\nCharlie draws 2", "Charlie draws 2"),
        ("Alpha stands pat", "Alpha draws 0"),
    ],
)
def test_ari_rejects_ambiguous_evidence(tmp_path, legacy_config, old, new):
    assert not parse_text(tmp_path, legacy_config, ARI.replace(old, new, 1))


def test_ari_import_duplicate_and_board(tmp_path, importer, fresh_db):
    path = tmp_path / "ari.txt"
    path.write_text(ARI)
    importer.addImportFile(str(path), "KingsClub")
    assert importer.runImport()[0] == 1
    importer.addImportFile(str(path), "KingsClub")
    assert importer.runImport()[0] == 0
    with sqlite3.connect(fresh_db.database) as connection:
        row = connection.execute(
            "SELECT boardcard1, boardcard2, boardcard3, boardcard4, boardcard5 FROM Hands"
        ).fetchone()
    assert [Card.valueSuitFromCard(c or 0) for c in row] == ["As", "", "", "", ""]


def test_ari_reload_and_replay(tmp_path, importer, fresh_db, legacy_config):
    (parsed,) = parse_text(tmp_path, legacy_config, ARI)
    importer.addImportFile(str(tmp_path / "ari.txt"), "KingsClub")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    stored = hand_factory(hand_id, legacy_config, fresh_db)
    assert stored.board["FLOPET"] == parsed.board["FLOPET"]
    for hand in (parsed, stored):
        state = TableState(hand)
        state.startPhase("BLINDSANTES")
        assert "FLOPET" not in state.renderBoard
        state.startPhase("DEAL")
        assert "FLOPET" in state.renderBoard
        for street in ("DRAWONE", "DRAWTWO", "DRAWTHREE"):
            state.startPhase(street)
            assert [a[:3] for a in hand.actions[street] if a[1] in ("discards", "stands pat")] == [
                a[:3] for a in parsed.actions[street] if a[1] in ("discards", "stands pat")
            ]


def test_ari_incomplete_settlement_preserves_observed_ledger(legacy_config):
    parser = KingsClub(config=legacy_config, in_path="synthetic.txt", autostart=False)
    with pytest.raises(AriSettlementPartial) as error:
        parser.processHand(ARI.replace("pot (1150)", "pot (1000)"))
    evidence = error.value.evidence
    assert evidence["residual"] == Decimal("150")
    assert evidence["awards_by_seat"] == {1: Decimal("1000"), 2: 0, 3: 0, 4: 0}
    assert evidence["contributions_by_seat"] == dict.fromkeys(range(1, 5), Decimal("288.37"))
    assert evidence["rake"] == Decimal("3.48")


def test_ari_rejects_later_all_in_decision(legacy_config):
    parser = KingsClub(config=legacy_config, in_path="synthetic.txt", autostart=False)
    with pytest.raises(FpdbHandPartial):
        parser.processHand(ARI.replace("Alpha checks\nCharlie checks", "Bravo checks\nCharlie checks", 1))


def test_ari_compares_native_seat_deltas(legacy_config):
    parser = KingsClub(config=legacy_config, in_path="synthetic.txt", autostart=False)
    summary = "Seat 1: Alpha (2861.63) +861.63\nSeat 2: Bravo (0) -288.37\n"
    text = ARI.replace("*** SUMMARY ***\n", "*** SUMMARY ***\n" + summary)
    assert parser.processHand(text).board["FLOPET"] == ["As"]
    with pytest.raises(AriSettlementPartial) as error:
        parser.processHand(text.replace("+861.63", "+851.63"))
    assert error.value.evidence["reported_net_by_seat"][1] == Decimal("851.63")
    assert error.value.evidence["residual"] == 0


def test_ari_incomplete_settlement_is_not_imported(tmp_path, importer, fresh_db):
    path = tmp_path / "partial.txt"
    path.write_text(ARI.replace("pot (1150)", "pot (1000)"))
    importer.addImportFile(str(path), "KingsClub")
    assert importer.runImport()[0] == 0
    with sqlite3.connect(fresh_db.database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM Hands").fetchone()[0] == 0


def test_ari_settlement_excludes_uncalled_bets(legacy_config):
    source = ARI.replace(
        "Alpha checks\nCharlie checks\nDelta checks\n*** SUMMARY ***",
        "Alpha bets 200\nCharlie folds\nDelta folds\nUncalled bet (200) returned to Alpha\n*** SUMMARY ***",
        1,
    )
    hand = KingsClub(config=legacy_config, in_path="synthetic.txt", autostart=False).processHand(source)
    assert hand.pot.returned == {"Alpha": Decimal("200")}
    assert hand.totalpot == Decimal("1153.48")
