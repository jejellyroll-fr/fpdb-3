"""Compare a recorded self-award with independently evidenced uncalled excess."""

import tomllib
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import Hand, hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PartyPokerToFpdb import PartyPoker
from fpdb_3_legacy.phh_export import compare_native_round_trip, export_hand_to_phh, phh_export_capability
from fpdb_3_legacy.phh_import import PHHDocument, build_hand
from fpdb_3_legacy.pot_settlement_evidence import reconcile_hand
from tests.helpers.analytics_golden import build_config

SOURCE = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/PartyPoker/Flop/NLHE-USD-0.02-0.04-20100804.smallBlindIsForcedAllIn.txt"
)


def parse_self_money(tmp_path):
    source = SOURCE.read_text(encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    parser = PartyPoker(config=config, in_path=str(SOURCE), autostart=False)
    return source, config, parser.processHand(source)


def test_recorded_self_award_and_uncalled_excess(tmp_path):
    source, _, native = parse_self_money(tmp_path)
    # The short blind is all-in and nobody calls the remaining big blind.
    # These amounts come from the posted blinds and the two source award lines.
    assert "Player5 posts small blind [$0.01 USD]" in source
    assert "Hero posts big blind [$0.04 USD]" in source
    assert "Hero wins $0.03 USD from the side pot 1" in source
    assert "Player5 wins $0.02 USD from the main pot" in source
    assert "Hero wins $0.03 USD from the side pot 1" in native.handText
    assert native.collectees == {"Player5": Decimal("0.02")}
    assert native.pot.returned == {"Hero": Decimal("0.03")}
    assert native.pot.committed["Hero"] == native.pot.committed["Player5"] == Decimal("0.01")
    assert native.rake == 0

    # Construct the original room-labelled ledger independently from the source.
    raw_hand = cast(
        Hand,
        SimpleNamespace(
            players=[(4, "Hero"), (3, "Player5")],
            pot=SimpleNamespace(
                committed={"Hero": Decimal("0.04"), "Player5": Decimal("0.01")},
                common={},
                returned={},
                stp=Decimal(0),
            ),
            collected=[("Hero", Decimal("0.03")), ("Player5", Decimal("0.02"))],
        ),
    )
    raw = reconcile_hand(raw_hand, scale=100, charges=0, declared=5, convention="gross", source="PartyPoker")
    clean = reconcile_hand(native, scale=100, charges=0, declared=5, convention="gross", source="PartyPoker")
    assert (raw.amounts.gross, raw.amounts.returned, raw.amounts.paid, raw.amounts.residual) == (5, 0, 5, 0)
    assert (clean.amounts.gross, clean.amounts.returned, clean.amounts.paid, clean.amounts.residual) == (5, 3, 2, 0)
    assert raw.status == clean.status == "totals_balanced"
    raw_net = {"Hero": Decimal("0.03") - Decimal("0.04"), "Player5": Decimal("0.02") - Decimal("0.01")}
    normalized_net = {name: native.collectees.get(name, 0) - native.pot.committed[name] for name in ("Hero", "Player5")}
    assert raw_net == normalized_net == {"Hero": Decimal("-0.01"), "Player5": Decimal("0.01")}
    raw_hand.collected.append(("Hero", Decimal("0.03")))
    duplicated = reconcile_hand(raw_hand, scale=100, charges=0, declared=5, convention="gross", source="PartyPoker")
    assert (duplicated.status, duplicated.amounts.residual) == ("conflicting", -3)

    assert phh_export_capability(native).supported
    exported = export_hand_to_phh(native)
    restored = build_hand(PHHDocument("self-money.phh", "hand", 1, tomllib.loads(exported)))
    restored.totalPot()
    assert compare_native_round_trip(native, restored) is None


@pytest.mark.parametrize(
    "change",
    ["side_label", "main_label", "award", "common", "returned", "voluntary", "stack", "blind_flag"],
)
def test_short_blind_return_requires_independent_evidence(tmp_path, monkeypatch, change):
    source = SOURCE.read_text(encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    parser = PartyPoker(config=config, in_path=str(SOURCE), autostart=False)
    with monkeypatch.context() as patch:
        patch.setattr(PartyPoker, "_short_blind_return", lambda *_args: None)
        hand = parser.processHand(source)
    assert parser._short_blind_return(hand, list(parser.re_CollectPot.finditer(hand.handText))) == (
        "Hero",
        Decimal("0.03"),
    )

    if change == "side_label":
        hand.handText = hand.handText.replace("from the side pot 1", "from the pot")
    elif change == "main_label":
        hand.handText = hand.handText.replace("from the main pot", "from the pot")
    elif change == "award":
        hand.handText = hand.handText.replace("wins $0.03", "wins $0.02")
    elif change == "common":
        hand.pot.common["Hero"] = Decimal("0.01")
    elif change == "returned":
        hand.pot.returned["Hero"] = Decimal("0.01")
    elif change == "voluntary":
        hand.actions["PREFLOP"].append(("Hero", "calls", Decimal("0.01"), False))
    elif change == "stack":
        hand.stacks["Player5"] = Decimal("0.01")
    else:
        hand.actions["BLINDSANTES"] = [
            (*action[:-1], False) if action[0] == "Player5" else action for action in hand.actions["BLINDSANTES"]
        ]
    assert parser._short_blind_return(hand, list(parser.re_CollectPot.finditer(hand.handText))) is None


def test_self_money_survives_storage_and_replay(tmp_path):
    _, config, native = parse_self_money(tmp_path)
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    for expected in [(1, 0), (0, 1)]:
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(SOURCE), "PartyPoker")
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()
    db = Database(config)
    try:
        [(hid,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        for rebuilt in (False, True):
            if rebuilt:
                db.rebuild_cache(None, None, "HudCache")
            rows = db.connection.execute(
                "SELECT p.name, hp.totalProfit FROM HandsPlayers hp "
                "JOIN Players p ON p.id=hp.playerId WHERE hp.handId=? AND hp.totalProfit<>0",
                (hid,),
            ).fetchall()
            assert dict(rows) == {"Hero": -1, "Player5": 1}
            ledger = db.connection.execute(
                "SELECT p.name, hp.committed, hp.winnings, hp.rake FROM HandsPlayers hp "
                "JOIN Players p ON p.id=hp.playerId WHERE hp.handId=? AND hp.committed<>0 ORDER BY p.name",
                (hid,),
            ).fetchall()
            assert ledger == [("Hero", 1, 0, 0), ("Player5", 1, 2, 0)]
            assert db.connection.execute("SELECT COUNT(*) FROM HandsPots WHERE handId=?", (hid,)).fetchone() == (0,)
            restored = hand_factory(hid, config, db)
            assert restored is not None
            restored.assembleHand()
            assert restored.collectees == native.collectees
            assert restored.pot.returned == {"Hero": Decimal("0.03")}
            from fpdb_3_legacy.GuiReplayer import GuiReplayer
            from fpdb_3_legacy.replay_context import ReplayContexts, replay_handsplayers

            replayer = GuiReplayer.__new__(GuiReplayer)
            replayer._format_hand_info = lambda _hand: ""
            model = replayer._build_replay_model(restored)
            assert any(
                state.returned_now == {"Hero": Decimal("0.03")} and state.pot == Decimal("0.02")
                for state in model.states
            )
            assert ReplayContexts(restored, model.states, model.steps, replay_handsplayers(restored), None).all()
    finally:
        db.close_connection()
