"""Compare Everest PUSH controls without changing the import policy."""

from pathlib import Path
from typing import Any

import pytest

from fpdb_3_legacy.EverestToFpdb import Everest
from fpdb_3_legacy.native_everest_push import capture_everest_push, compare_everest_push
from tests.helpers.analytics_golden import build_config

ROOT = Path(__file__).resolve().parents[1] / "regression-test-files"


@pytest.mark.parametrize(
    ("filename", "gross", "push", "awards"),
    [
        ("cash/Everest/Flop/NLHE-USD-0.50-1.00-201203.txt", {0: 750, 2: 50, 3: 100, 9: 250}, {0: 500}, {0: 650}),
        ("cash/Everest/Flop/PLO-EUR-5-10-Unknown-Sample.txt", {0: 9000, 4: 27000}, {4: 18000}, {4: 17750}),
        (
            "cash/Everest/Flop/NLHE-EUR-0.01-0.02-201104.Sample.emailed.txt",
            {0: 2, 1: 12, 2: 2, 4: 2, 5: 2},
            {1: 10},
            {1: 10},
        ),
        ("cash/Everest/Flop/LHE-USD-0.02-0.04-201204.txt", {0: 4, 2: 6}, {2: 2}, {2: 8}),
        (
            "tour/Everest/LHE-play-STT-201111.allin.blind.txt",
            {0: 18000, 3: 14500, 6: 3000, 7: 3000},
            {0: 3500},
            {3: 35000},
        ),
    ],
)
def test_native_push_and_parsed_seat_money(tmp_path, filename, gross, push, awards):
    path = ROOT / filename
    text = path.read_text(encoding="utf-8")
    evidence = capture_everest_push(text)
    assert evidence.status == "captured"
    assert evidence.charges == ((150, 100) if "PLO" in filename else (0, 0))
    assert (dict(evidence.gross), dict(evidence.push), dict(evidence.awards)) == (gross, push, awards)
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    (hand,) = Everest(config=config, in_path=str(path), autostart=True).getProcessedHands()
    assert compare_everest_push(hand, evidence).status == "balanced"
    parsed_hand: Any = hand
    push_seat = next(iter(push))
    player = next(name for seat, name, *_ in parsed_hand.players if int(seat) == push_seat)
    parsed_hand.pot.returned[player] += 1
    result = compare_everest_push(hand, evidence)
    assert result.status == "conflicting"
    assert {field for _, field, _, _ in result.differences} == {"gross", "push"}


def test_missing_or_unproven_push_is_not_balanced():
    text = (ROOT / "cash/Everest/Flop/NLHE-USD-0.50-1.00-201203.txt").read_text(encoding="utf-8")
    assert capture_everest_push(text.replace('amount="500"', 'amount="499"')).reason == "native_total_mismatch"
    assert capture_everest_push(text.replace('<PUSH position="0" amount="500"/>', "")).reason == "missing_push_or_award"
    assert capture_everest_push(text.replace('rake="0"', 'rake="1"')).reason == "native_total_mismatch"
    assert capture_everest_push(text + text).reason == "ambiguous_hand"
    assert (
        capture_everest_push(
            text.replace('<BET position="9" amount="250"/>', '<BET position="9" amount="bad"/>')
        ).reason
        == "invalid_native_xml"
    )


@pytest.mark.parametrize(
    "filename",
    [
        "cash/Everest/Flop/NLHE-USD-0.50-1.00-201203.txt",
        "cash/Everest/Flop/PLO-EUR-5-10-Unknown-Sample.txt",
        "tour/Everest/LHE-play-STT-201111.allin.blind.txt",
    ],
)
def test_push_survives_storage_and_reload(tmp_path, filename):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Hand import hand_factory
    from fpdb_3_legacy.Importer import Importer

    path = ROOT / filename
    evidence = capture_everest_push(path.read_text(encoding="utf-8"))
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    # The example configuration omits Everest from its converter registry.
    # Register it only in this disposable test configuration.
    from copy import copy

    config.hhcs["Everest"] = copy(config.hhcs["PokerStars"])
    config.hhcs["Everest"].converter = "EverestToFpdb"
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    for expected in [(1, 0), (0, 1)]:
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(path), "Everest")
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()
    db = Database(config)
    try:
        [(hid,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        restored = hand_factory(hid, config, db)
        assert restored is not None
        restored.assembleHand()
        assert compare_everest_push(restored, evidence).status == "balanced"
        query = (
            "SELECT p.name, SUM(hc.n), SUM(hc.totalProfit) FROM HudCache hc "
            "JOIN Players p ON p.id=hc.playerId GROUP BY p.name ORDER BY p.name"
        )
        expected = db.connection.execute(
            "SELECT p.name, COUNT(*), SUM(hp.totalProfit) FROM HandsPlayers hp "
            "JOIN Players p ON p.id=hp.playerId GROUP BY p.name ORDER BY p.name"
        ).fetchall()
        before = db.connection.execute(query).fetchall()
        assert before == expected
        db.rebuild_cache(None, None, "HudCache")
        after = db.connection.execute(query).fetchall()
        assert after == expected
        restored = hand_factory(hid, config, db)
        assert restored is not None
        restored.assembleHand()
        assert compare_everest_push(restored, evidence).status == "balanced"
    finally:
        db.close_connection()
