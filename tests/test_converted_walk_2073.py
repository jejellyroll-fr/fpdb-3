"""Compare converted blind walks with an explicit uncalled return."""

import re
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.helpers.analytics_golden import build_config


def walk(converted: bool) -> str:
    # Synthetic source. Only the small blind can match 0.10 of the big blind.
    refund = "" if converted else "Uncalled bet ($0.10) returned to Big Blind\n"
    award = "0.30" if converted else "0.20"
    return f"""PokerStars Hand #908172636: Hold'em No Limit ($0.10/$0.20 USD) - 2022/09/21 18:00:00 ET
Table 'Walk Test' 3-max Seat #3 is the button
Seat 1: Small Blind ($20 in chips)
Seat 2: Big Blind ($20 in chips)
Seat 3: Dealer ($20 in chips)
Small Blind: posts small blind $0.10
Big Blind: posts big blind $0.20
*** HOLE CARDS ***
Dealer: folds
Small Blind: folds
{refund}Big Blind collected ${award} from pot
*** SUMMARY ***
Total pot ${award} | Rake $0.00
Seat 1: Small Blind (small blind) folded before Flop
Seat 2: Big Blind (big blind) won (${award})
Seat 3: Dealer (button) folded before Flop
"""


@pytest.mark.parametrize("converted", [False, True], ids=["explicit-return", "converted"])
def test_walk_money_survives_import_and_reload(tmp_path, converted):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    source = walk(converted)
    parsed = PokerStars(config=config, in_path="hand.txt", autostart=False).processHand(source)
    assert (parsed.totalpot, parsed.rake, parsed.collectees) == (
        Decimal("0.20"),
        Decimal(0),
        {"Big Blind": Decimal("0.20")},
    )
    assert parsed.pot.committed["Big Blind"] == Decimal("0.10")
    assert parsed.pot.committed["Small Blind"] == Decimal("0.10")
    path = tmp_path / "hand.txt"
    path.write_text(source, encoding="utf-8")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    for expected in ((1, 0), (0, 1)):
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(path), "PokerStars")
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()
    db = Database(config)
    try:
        [(hid,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        restored = hand_factory(hid, config, db)
        assert restored is not None
        restored.assembleHand()
        assert (restored.totalpot, restored.rake, restored.collectees) == (
            Decimal("0.20"),
            Decimal(0),
            {"Big Blind": Decimal("0.20")},
        )
        rows = db.connection.execute(
            "SELECT p.name, hp.totalProfit FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId WHERE hp.handId=?",
            (hid,),
        ).fetchall()
        assert dict(rows) == {"Small Blind": -10, "Big Blind": 10, "Dealer": 0}
    finally:
        db.close_connection()


def test_contradictory_converted_summary_is_rejected(tmp_path):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    source = walk(True).replace("Total pot $0.30", "Total pot $9.00")
    with pytest.raises(FpdbHandPartial):
        PokerStars(config=config, in_path="hand.txt", autostart=False).processHand(source)


def test_converted_walk_rejects_contradictory_seat_award(tmp_path):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    source = walk(True).replace("won ($0.30)", "won ($0.29)")
    with pytest.raises(FpdbHandPartial):
        PokerStars(config=config, in_path="hand.txt", autostart=False).processHand(source)


def test_converted_walk_rejects_misattributed_blind_contributions(tmp_path):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    parser = PokerStars(config=config, in_path="hand.txt", autostart=False)
    hand = parser.processHand(walk(True))
    hand.pot.returned.clear()
    hand.totalpot = Decimal("0.30")
    hand.pot.committed["Small Blind"] = Decimal("0.05")
    hand.pot.committed["Big Blind"] = Decimal("0.25")
    with pytest.raises(FpdbHandPartial):
        parser._reconcile_converted_blind_walk(hand)


@pytest.mark.parametrize(
    "collection",
    ["Big Blind collected $0.29", "Small Blind collected $0.30"],
    ids=["one-cent-short", "folded-recipient"],
)
def test_contradictory_walk_does_not_consume_hand_id(tmp_path, collection):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    healthy = walk(True)
    invalid = healthy.replace("Big Blind collected $0.30", collection)
    path = tmp_path / "hand.txt"
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    for source, expected in ((invalid, (0, 0)), (healthy, (1, 0)), (healthy, (0, 1))):
        path.write_text(source, encoding="utf-8")
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(path), "PokerStars")
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()
        if source == invalid:
            db = Database(config)
            try:
                counts = db.connection.execute(
                    "SELECT (SELECT COUNT(*) FROM Hands), (SELECT COUNT(*) FROM HandsPlayers), "
                    "(SELECT COUNT(*) FROM HandsActions)"
                ).fetchone()
                assert counts == (0, 0, 0)
            finally:
                db.close_connection()
    db = Database(config)
    try:
        [(hid,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        restored = hand_factory(hid, config, db)
        assert restored is not None
        restored.assembleHand()
        assert restored.totalpot == Decimal("0.20")
        assert restored.pot.returned == {"Big Blind": Decimal("0.10")}
        rows = db.connection.execute(
            "SELECT p.name, hp.totalProfit FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId WHERE hp.handId=?",
            (hid,),
        ).fetchall()
        assert dict(rows) == {"Small Blind": -10, "Big Blind": 10, "Dealer": 0}
    finally:
        db.close_connection()


@pytest.mark.parametrize("missing_fold", ["Small Blind", "Dealer"])
def test_converted_walk_requires_each_other_player_to_fold(tmp_path, missing_fold):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    source = walk(True).replace(f"{missing_fold}: folds\n", "")
    with pytest.raises(FpdbHandPartial):
        PokerStars(config=config, in_path="hand.txt", autostart=False).processHand(source)


def test_walk_with_a_second_big_blind_keeps_the_matched_post(tmp_path):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    source = walk(True).replace("*** HOLE CARDS ***", "Dealer: posts big blind $0.20\n*** HOLE CARDS ***")
    source = source.replace("$0.30", "$0.50")
    hand = PokerStars(config=config, in_path="hand.txt", autostart=False).processHand(source)
    assert not hand.pot.returned
    assert sum(hand.pot.committed.values()) == hand.totalpot == Decimal("0.50")
    assert hand.collectees == {"Big Blind": Decimal("0.50")}
    assert hand.rake == 0


@pytest.mark.parametrize("net_summary", [False, True])
def test_fractional_converted_walk_accepts_gross_or_net_summary(tmp_path, net_summary):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    source = walk(True).replace("$0.10", "$0.01").replace("$0.20", "$0.02").replace("$0.30", "$0.03")
    if net_summary:
        source = source.replace("Total pot $0.03", "Total pot $0.02")
    hand = PokerStars(config=config, in_path="hand.txt", autostart=False).processHand(source)
    assert hand.pot.returned == {"Big Blind": Decimal("0.01")}
    assert sum(hand.pot.committed.values()) == hand.totalpot == Decimal("0.02")
    assert hand.collectees == {"Big Blind": Decimal("0.02")}
    assert hand.rake == 0


@pytest.mark.parametrize(
    "filename,small,big",
    [
        ("NLHE-6max-EUR-0.05-0.10-201906.RIO.walk.txt", "0.05", "0.10"),
        ("NLHE-6max-USD-3.00-6.00-201310.old.converted.walk.txt", "3", "6"),
    ],
)
def test_native_converted_walk_pot_excludes_unmatched_blind(tmp_path, filename, small, big):
    path = Path(__file__).resolve().parents[1] / "regression-test-files/cash/Stars/Flop" / filename
    source = path.read_bytes().decode("cp1252")

    def amount(pattern):
        match = re.search(pattern + r"\s+[$€]([\d.]+)", source, re.IGNORECASE)
        assert match is not None
        return Decimal(match.group(1))

    small, big = Decimal(small), Decimal(big)
    assert amount("posts small blind") == small
    assert amount("posts big blind") == big
    gross = amount("Total pot")
    assert gross == small + big
    assert amount("collected") == gross
    assert amount("Rake") == 0
    assert "uncalled bet" not in source.lower()

    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    (hand,) = PokerStars(config=config, in_path=str(path), autostart=True).getProcessedHands()
    contested = 2 * small
    assert gross - contested == big - small
    assert sum(hand.pot.committed.values(), Decimal(0)) == contested
    assert list(hand.collectees.values()) == [contested]
    assert hand.totalpot == contested
    assert hand.rake == 0
