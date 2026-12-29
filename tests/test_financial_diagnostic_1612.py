from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from defusedxml import ElementTree as ET
from test_fpdb3_parser_regressions import PokerStars, Winning, parse
from test_ipoker_run_it_twice import RIT_FILE
from test_phenom_converter import HISTORY, make_legacy_config
from test_winamax_blind_accounting_1591 import Config as WinamaxConfig

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.EverestToFpdb import Everest
from fpdb_3_legacy.financial_diagnostic import diagnose_financial_hand, parse_with_financial_diagnostic
from fpdb_3_legacy.Hand import Hand, hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.iPoker.base import iPoker
from fpdb_3_legacy.native_money_evidence import capture_ipoker_money
from fpdb_3_legacy.PhenomToFpdb import Phenom
from fpdb_3_legacy.pot_settlement_evidence import reconcile_hand
from fpdb_3_legacy.WinamaxToFpdb import Winamax
from tests.helpers.analytics_golden import build_config

WPN = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/Winning/Flop/PLO8-6max-USD-40-80-201610.disconnected.allin.HH00000000 G0.txt"
)
WINAMAX = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/Winamax/Flop/PLO-5max-EUR-2.00-4.00-201412.sb.oop.txt"
)


def stored_boards(db, hand_id):
    rows = db.connection.execute(
        "SELECT p.name, hp.boardId, SUM(hp.collected) FROM HandsPots hp "
        "JOIN Players p ON p.id=hp.playerId WHERE hp.handId=? "
        "GROUP BY p.name, hp.boardId ORDER BY p.name, hp.boardId",
        (hand_id,),
    ).fetchall()
    result = {}
    for name, board, amount in rows:
        assert board in (1, 2)
        result.setdefault(name, [Decimal(0), Decimal(0)])[board - 1] = Decimal(amount) / 100
    return result


def assert_rebuilt_diagnostic(db, config, hid, room, source, parsed, expected):
    db.rebuild_cache(None, None, "HudCache")
    restored = hand_factory(hid, config, db)
    assert restored is not None
    restored.assembleHand()
    boards = stored_boards(db, hid) if room == "iPoker" else None
    assert diagnose_financial_hand(room, source, parsed, stored=restored, stored_board_awards=boards) == expected


def assert_boundary(boundary, room):
    assert boundary.stored is None
    assert boundary.declaration.source is not None
    assert boundary.parsed.source_ledger is not None
    if room == "WinningPoker":
        assert (boundary.declaration.contributions, boundary.declaration.declared_awards) == (48000, 47700)
        assert (boundary.declaration.rake, boundary.declaration.jackpot) == (276, 24)
        assert boundary.parsed.source_ledger.amounts.residual == 0
    else:
        assert boundary.declaration.charges is None
        assert boundary.parsed.source_ledger.amounts.residual is None


@pytest.mark.parametrize("room", ["WinningPoker", "iPoker"])
def test_diagnostic_separates_parsed_and_reopened_evidence(tmp_path, room):
    source = WPN.read_text(encoding="utf-8") if room == "WinningPoker" else RIT_FILE
    path = tmp_path / ("HH20161002 G741631166.txt" if room == "WinningPoker" else "session.xml")
    path.write_text(source, encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    if room == "WinningPoker":
        parser = Winning(config=config, in_path=str(path), autostart=False, sitename=room)
        parser.setFileType("", "utf8")
        parser.whole_file = source
    else:
        parser = iPoker(config, in_path=str(path), autostart=False)
    parsed, boundary = parse_with_financial_diagnostic(parser, room, source)
    assert_boundary(boundary, room)
    for expected in [(1, 0), (0, 1)]:
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(path), room)
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()
    db = Database(config)
    try:
        [(hid,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        stored = hand_factory(hid, config, db)
        assert stored is not None
        stored.assembleHand()
        boards = stored_boards(db, hid) if room == "iPoker" else None
        result = diagnose_financial_hand(room, source, parsed, stored=stored, stored_board_awards=boards)
        assert result.stored is not None
        assert result.parsed.ledger.status == "totals_balanced"
        assert result.parsed.native.status == ("balanced" if room == "WinningPoker" else "totals_balanced")
        assert result.stored.ledger.status == "totals_balanced"
        assert result.stored.native.status == result.parsed.native.status
        assert_rebuilt_diagnostic(db, config, hid, room, source, parsed, result)
        if room == "iPoker":
            without_boards = diagnose_financial_hand(room, source, parsed, stored=stored)
            assert without_boards.stored is not None
            assert without_boards.stored.native.reason == "missing_board_awards"
            db.connection.execute(
                "UPDATE HandsPots SET collected=collected-1 WHERE id=("
                "SELECT MIN(hp.id) FROM HandsPots hp JOIN Players p ON p.id=hp.playerId "
                "WHERE hp.handId=? AND hp.boardId=1 AND p.name=? AND hp.collected>0)",
                (hid, "opp_seat3"),
            )
            changed = diagnose_financial_hand(
                room, source, parsed, stored=stored, stored_board_awards=stored_boards(db, hid)
            )
            assert changed.stored is not None
            assert changed.parsed.native.status == "totals_balanced"
            assert changed.stored.native.status == "conflicting"
            assert [(seat, field) for seat, field, _, _ in changed.stored.native.differences] == [(3, "board1")]
        assert diagnose_financial_hand(room, source, parsed).stored is None
    finally:
        db.close_connection()


def test_native_disagreement_does_not_change_internal_ledger():
    source = WPN.read_text(encoding="utf-8")
    parsed = parse(Winning, source)
    result = diagnose_financial_hand("WinningPoker", source.replace("Collects: 198.50", "Collects: 198.51"), parsed)
    assert result.parsed.native.status == "conflicting"
    assert result.parsed.ledger.status == "totals_balanced"
    assert diagnose_financial_hand("Other", source, parsed).parsed.native.status == "unsupported"


@pytest.mark.parametrize("amount", [Decimal("0.001"), Decimal("NaN"), Decimal("Infinity")])
@pytest.mark.parametrize("field", ["contribution", "return", "award", "external", "rake"])
def test_invalid_amounts_do_not_abort_parsed_or_stored_diagnostics(amount, field):
    source = WPN.read_text(encoding="utf-8")
    valid = parse(Winning, source)
    invalid = parse(Winning, source)
    if field == "contribution":
        invalid.pot.committed[next(iter(invalid.pot.committed))] = amount
    elif field == "return":
        invalid.pot.returned[next(iter(invalid.pot.committed))] = amount
    elif field == "award":
        name, _ = invalid.collected[0]
        invalid.collected[0] = (name, amount)
    elif field == "external":
        invalid.pot.stp = amount
    else:
        invalid.rake = amount
    result = diagnose_financial_hand("WinningPoker", source, valid, stored=invalid)
    assert result.parsed.ledger.status == "totals_balanced"
    assert result.stored is not None
    assert (result.stored.ledger.status, result.stored.ledger.reason) == ("conflicting", "invalid_amount")
    assert result.stored.ledger.amounts.residual is None
    reversed_result = diagnose_financial_hand("WinningPoker", source, invalid, stored=valid)
    assert reversed_result.parsed.ledger == result.stored.ledger
    assert reversed_result.stored is not None
    assert reversed_result.stored.ledger.status == "totals_balanced"


def test_invalid_amount_in_native_summary_returns_a_conflict(tmp_path):
    parser = Phenom(config=make_legacy_config(tmp_path), in_path=str(tmp_path / "unused.txt"), autostart=False)
    hand, _ = parse_with_financial_diagnostic(parser, "Phenom", HISTORY)
    hand.collected[0] = (hand.collected[0][0], Decimal("0.001"))
    result = diagnose_financial_hand("Phenom", HISTORY, hand)
    assert result.parsed.ledger.reason == "invalid_amount"
    assert result.parsed.native.reason == "invalid_parsed_amount"
    assert result.parsed.source_ledger is not None
    assert result.parsed.source_ledger.reason == "invalid_amount"


def test_ipoker_single_board_native_rows_are_comparable(tmp_path):
    path = (
        Path(__file__).resolve().parents[1]
        / "regression-test-files/cash/iPoker/Flop/NLHE-EUR-0.25-0.50-201202.Russian.NL.txt"
    )
    source = path.read_text(encoding="utf-8-sig").split("</game>", 1)[0] + "</game></session>"
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    parser = iPoker(config, in_path=str(path), autostart=False)
    hand, result = parse_with_financial_diagnostic(parser, "iPoker", source)
    assert result.parsed.native.status == "totals_balanced", result.parsed.native
    assert all(not seat.boards for seat in capture_ipoker_money(source).seats)
    name = next(name for name, amount in hand.collectees.items() if amount)
    hand.collectees[name] += Decimal("0.01")
    changed = diagnose_financial_hand("iPoker", source, hand)
    assert changed.parsed.native.status == "conflicting"
    assert changed.parsed.native.differences[0][1] == "award"


def test_ipoker_numbered_awards_validate_all_runs(tmp_path):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    parser = iPoker(config, in_path=str(tmp_path / "session.xml"), autostart=False)
    hand = parser.processHand(RIT_FILE)
    root = ET.fromstring(RIT_FILE)
    for player in root.findall("./game/general/players/player"):
        attrs = player.attrib
        attrs["board3win"] = attrs.pop("board2win")
        attrs["board2win"] = "€0"
        if attrs["name"] == "opp_seat3":
            attrs["board1win"], attrs["board2win"] = "€200", "€256,87"
    source = ET.tostring(root, encoding="unicode")
    hand.ipokerBoardAwards = {
        "opp_seat1": [Decimal(0), Decimal(0), Decimal(0)],
        "opp_seat3": [Decimal(200), Decimal("256.87"), Decimal(0)],
        "opp_seat5": [Decimal(0), Decimal(0), Decimal("456.87")],
        "hero_seat6": [Decimal(0), Decimal(0), Decimal(0)],
    }
    assert diagnose_financial_hand("iPoker", source, hand).parsed.native.status == "totals_balanced"
    hand.ipokerBoardAwards["opp_seat5"][2] -= Decimal("0.01")
    difference = diagnose_financial_hand("iPoker", source, hand).parsed.native.differences
    assert difference == ((5, "board3", 45687, 45686),)
    assert capture_ipoker_money(source.replace('board2win="€0"', 'board4win="€0"', 1)).status == "insufficient"


def test_phenom_and_winamax_summary_conventions(tmp_path):
    parser = Phenom(config=make_legacy_config(tmp_path), in_path=str(tmp_path / "unused.txt"), autostart=False)
    parsed, result = parse_with_financial_diagnostic(parser, "Phenom", HISTORY)
    assert (result.declaration.convention, result.declaration.declared_total) == ("gross", 1200)
    assert result.parsed.native.status == "totals_balanced"
    assert result.parsed.source_ledger is not None
    assert result.parsed.source_ledger.amounts.residual == 0
    wrong = diagnose_financial_hand("Phenom", HISTORY.replace("Total pot $12.00", "Total pot $12.01"), parsed)
    assert wrong.parsed.native.reason == "declared_total_mismatch"

    source = WINAMAX.read_text(encoding="utf-8").split("\n\n")[0] + "\n"
    path = tmp_path / "winamax.txt"
    path.write_text(source, encoding="utf-8")
    (hand,) = Winamax(config=WinamaxConfig(), in_path=str(path), autostart=True).getProcessedHands()
    result = diagnose_financial_hand("Winamax", source, hand)
    assert (result.declaration.convention, result.declaration.declared_total) == ("gross_after_charges", 5600)
    assert result.parsed.native.status == "totals_balanced"


def test_phenom_gross_and_net_control_do_not_subtract_return_twice():
    # Synthetic ledger using the independently verified #1558 amounts.
    source = (
        "Phenom Poker Hand #000000000001: 2-7 Triple Draw Limit ($50/$100 USD) - synthetic\n"
        "Total pot $800.00 | Rake $2.25\n"
    )
    pot = SimpleNamespace(
        committed={"A": Decimal(300), "B": Decimal(300)},
        common={},
        returned={"A": Decimal(200)},
        stp=0,
    )
    hand = SimpleNamespace(
        players=[(1, "A"), (2, "B")], pot=pot, collected=[("A", Decimal("597.75"))], rake=Decimal("2.25")
    )
    gross = diagnose_financial_hand("Phenom", source, hand).parsed.source_ledger
    assert gross is not None
    assert (gross.amounts.gross, gross.amounts.returned, gross.amounts.paid, gross.amounts.charges) == (
        80000,
        20000,
        59775,
        225,
    )
    assert gross.amounts.residual == 0
    net = reconcile_hand(cast(Hand, hand), scale=100, charges=225, declared=60000, convention="net", source="synthetic")
    assert net.status == "totals_balanced"
    wrong = reconcile_hand(
        cast(Hand, hand), scale=100, charges=225, declared=60000, convention="gross", source="synthetic"
    )
    assert wrong.reason == "declared_total_mismatch"
    pot.returned["A"] += Decimal(200)
    duplicate = diagnose_financial_hand("Phenom", source, hand).parsed.source_ledger
    assert duplicate is not None
    assert duplicate.reason == "declared_total_mismatch"


def test_stars_tournament_diagnostic_uses_chips_and_excludes_entry_cost():
    path = (
        Path(__file__).resolve().parents[1]
        / "regression-test-files/tour/Stars/Flop/NLHE-4max-MTT-USD-2-201305.shootout.txt"
    )
    source = path.read_text(encoding="utf-8-sig").split("\n\n")[0]
    hand = parse(PokerStars, source)
    result = diagnose_financial_hand("PokerStars", source, hand)
    assert (result.declaration.scale, result.declaration.convention, result.declaration.declared_total) == (
        1,
        "net",
        20,
    )
    assert result.parsed.native.status == "totals_balanced"
    assert result.parsed.source_ledger is not None
    amounts = result.parsed.source_ledger.amounts
    assert (amounts.gross, amounts.returned, amounts.paid, amounts.residual) == (30, 10, 20, 0)
    hand.collected = [("Player1", Decimal(20))]
    changed = diagnose_financial_hand("PokerStars", source, hand)
    assert changed.parsed.native.reason == "seat_award_mismatch"
    assert len(changed.parsed.native.differences) == 2
    hand.collected = [("Player1", Decimal("0.5"))]
    invalid = diagnose_financial_hand("PokerStars", source, hand)
    assert invalid.parsed.ledger.reason == "invalid_amount"
    assert invalid.parsed.native.reason == "invalid_parsed_chips"


def test_everest_push_diagnostic_preserves_source_units_and_charges(tmp_path):
    path = (
        Path(__file__).resolve().parents[1] / "regression-test-files/cash/Everest/Flop/PLO-EUR-5-10-Unknown-Sample.txt"
    )
    source = path.read_text(encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    parser = Everest(config=config, in_path=str(path), autostart=False)
    hand, result = parse_with_financial_diagnostic(parser, "Everest", source)
    assert (result.declaration.scale, result.declaration.rake, result.declaration.tax) == (100, 150, 100)
    assert result.parsed.native.status == "balanced"
    assert result.parsed.source_ledger is not None
    assert result.parsed.source_ledger.amounts.residual == 0
    hand.pot.returned[next(iter(hand.pot.returned))] += 1
    changed = diagnose_financial_hand("Everest", source, hand)
    assert changed.parsed.native.status == "conflicting"
    assert {field for _, field, _, _ in changed.parsed.native.differences} == {"gross", "push"}
