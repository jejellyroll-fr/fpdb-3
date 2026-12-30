"""Verify the first Everest open against the native posted blind."""

from decimal import Decimal
from pathlib import Path

from defusedxml import ElementTree as ET

from fpdb_3_legacy.EverestToFpdb import Everest
from fpdb_3_legacy.phh_export import compare_native_round_trip, export_hand_to_phh
from fpdb_3_legacy.phh_import import PHHDocument, build_hand, iter_documents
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
