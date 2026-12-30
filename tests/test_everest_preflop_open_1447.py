"""Verify the first Everest open against the native posted blind."""

from decimal import Decimal
from pathlib import Path

import pytest
from defusedxml import ElementTree as ET

from fpdb_3_legacy.EverestToFpdb import Everest
from fpdb_3_legacy.phh_export import compare_native_round_trip, export_hand_to_phh
from fpdb_3_legacy.phh_import import PHHDocument, PHHImportError, build_hand, iter_documents
from tests.helpers.analytics_golden import build_config

SOURCE = Path(__file__).resolve().parents[1] / "regression-test-files/cash/Everest/Flop/NLHE-USD-0.50-1.00-201203.txt"


def test_first_open_is_a_raise_over_the_native_big_blind(tmp_path):
    root = ET.fromstring("<root>" + SOURCE.read_text(encoding="utf-8") + "</root>")
    native = root.find(".//HAND")
    assert native is not None
    blind = max(Decimal(row.attrib["amount"]) / 100 for row in native.findall("BLIND"))
    opening = native.find("BET")
    assert opening is not None
    raise_to = Decimal(opening.attrib["amount"]) / 100
    assert (blind, raise_to) == (Decimal("1"), Decimal("2.50"))

    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    (hand,) = Everest(config=config, in_path=str(SOURCE), autostart=True).getProcessedHands()
    player = next(row[1] for row in hand.players if int(row[0]) == int(opening.attrib["position"]))
    action = next(row for row in hand.actions["PREFLOP"] if row[0] == player and row[1] != "folds")
    assert action[1:5] == ("raises", raise_to - blind, raise_to, blind)
    hand.stats.getStats(hand)
    assert hand.stats.handsplayers[player]["street0Raises"] == 1
    assert hand.stats.handsplayers[player]["street0Bets"] == 0

    target = tmp_path / "roundtrip.phh"
    target.write_text(export_hand_to_phh(hand), encoding="utf-8")
    rebuilt = build_hand(next(item for item in iter_documents(target) if isinstance(item, PHHDocument)))
    assert compare_native_round_trip(hand, rebuilt) is None
    index = next(i for i, row in enumerate(rebuilt.actions["PREFLOP"]) if row[0] == player and row[1] == "raises")
    row = rebuilt.actions["PREFLOP"][index]
    rebuilt.actions["PREFLOP"][index] = (row[0], row[1], row[2] + 1, *row[3:])
    assert compare_native_round_trip(hand, rebuilt) is not None


def test_preflop_blind_can_raise_after_a_limp(tmp_path):
    source = SOURCE.parent / "LHE-USD-0.02-0.04-201204.txt"
    root = ET.fromstring("<root>" + source.read_text(encoding="utf-8") + "</root>")
    native = root.find(".//HAND")
    assert native is not None
    blind = native.find("BLIND")
    bets = native.findall("BET")[:3]
    assert blind is not None
    assert [int(row.attrib["amount"]) for row in bets] == [2, 2, 2]
    assert bets[1].attrib["position"] == blind.attrib["position"]

    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    (hand,) = Everest(config=config, in_path=str(source), autostart=True).getProcessedHands()
    actions = [row for row in hand.actions["PREFLOP"] if row[1] != "folds"]
    assert [row[1] for row in actions] == ["calls", "raises", "calls"]
    assert actions[0][2] == Decimal("0.02")
    assert actions[1][2:5] == (Decimal("0.02"), Decimal("0.04"), Decimal(0))
    assert actions[2][2] == Decimal("0.02")

    # This source has a single out-of-position blind that PHH cannot encode.
    with pytest.raises(PHHImportError, match="blind posted out of position"):
        export_hand_to_phh(hand)


@pytest.mark.parametrize("filename", [SOURCE.name, "LHE-USD-0.02-0.04-201204.txt"])
def test_preflop_classification_preserves_native_money_on_reload(tmp_path, filename):
    from copy import copy

    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Hand import hand_factory
    from fpdb_3_legacy.Importer import Importer
    from fpdb_3_legacy.native_everest_push import capture_everest_push, compare_everest_push

    source = SOURCE.parent / filename
    evidence = capture_everest_push(source.read_text(encoding="utf-8"))
    assert evidence.status == "captured"
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    config.hhcs["Everest"] = copy(config.hhcs["PokerStars"])
    config.hhcs["Everest"].converter = "EverestToFpdb"
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    for expected in [(1, 0), (0, 1)]:
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(source), "Everest")
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()
    db = Database(config)
    try:
        [(hand_id,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        for rebuild in (False, True):
            if rebuild:
                db.rebuild_cache(None, None, "HudCache")
            hand = hand_factory(hand_id, config, db)
            assert hand is not None
            hand.assembleHand()
            assert compare_everest_push(hand, evidence).status == "balanced"
    finally:
        db.close_connection()
