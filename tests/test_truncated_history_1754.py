"""Audit missing summaries without changing live import policy (#1754).

The controls are existing local regression fixtures. Expected amounts are
read from their explicit collections and charges, not inferred from a residual.
"""

from decimal import Decimal
from pathlib import Path

import pytest
from test_fpdb3_parser_regressions import PokerStars, ProbeConfig, Winning

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures/hands"
WPN_TOUR = ROOT / ("regression-test-files/tour/Winning/NLHE-2max-USD-2.20 HH00000000 T5732408-G0-201608.Turbo.txt")

# Gross pot, collections, and charges are independent fixture expectations.
CASES = [
    ("winning/modern_cash.txt", "WinningPoker", "1.25", "1.19", "0.06"),
    ("winning/plo8_cap_2026.txt", "WinningPoker", "63.50", "61.95", "1.55"),
    ("wpn_tournament", "WinningPoker", "3000", "3000", "0"),
    ("pokerstars/holdem/walk.txt", "PokerStars", "2", "2", "0"),
    ("pokerstars/holdem/tournament_ko.txt", "PokerStars", "3020", "3020", "0"),
    ("pokerstars/holdem/tournament_pko.txt", "PokerStars", "3000", "3000", "0"),
    ("pokerstars/holdem/side_pot_returned.txt", "PokerStars", "280", "280", "0"),
    ("pokerstars/holdem/cash_nl_6max.txt", "PokerStars", "95", "95", "0"),
]


def _source(name):
    if name == "wpn_tournament":
        # This bundled legacy export is UTF-16 and has an odd trailing byte.
        text = WPN_TOUR.read_bytes().decode("utf-16", errors="ignore")
        return text[text.index("Game started at:") :]
    return (FIXTURES / name).read_text(encoding="utf-8")


def _parse(text, room, name):
    converter = Winning if room == "WinningPoker" else PokerStars
    path = "HH20160804 T5732408-G0.txt" if name == "wpn_tournament" else "HH20160510 G9000123.txt"
    reader = converter(ProbeConfig(), in_path=path, autostart=False, sitename=room)
    reader.setFileType("", "utf8")
    reader.whole_file = text
    return reader.processHand(text)


def _without_summary(text):
    for marker in ("*** SUMMARY ***", "------ Summary ------"):
        if marker in text:
            return text.split(marker, 1)[0]
    raise AssertionError("control has no summary")


def test_legacy_walk_with_excluded_blind_is_not_quarantined(tmp_path):
    # This legacy export records both blinds in the action ledger, while
    # the declared pot excludes one. Preserve its existing import behavior.
    path = ROOT / "regression-test-files/cash/Stars/Flop/LHE-10max-USD-1.00-2.00-200508.hero.takes.a.walk.txt"
    config = build_config(tmp_path)
    parser = PokerStars(config=config, in_path=str(path), autostart=True)
    assert len(parser.getProcessedHands()) == 1


@pytest.mark.parametrize(("name", "room", "gross", "collected", "charges"), CASES)
def test_complete_control_and_missing_summary(name, room, gross, collected, charges):
    source = _source(name)
    hand = _parse(source, room, name)
    assert hand.totalpot == Decimal(gross)
    assert sum(hand.collectees.values()) == Decimal(collected)
    assert hand.rake == Decimal(charges)
    assert Decimal(gross) == Decimal(collected) + Decimal(charges)
    assert sum(hand.pot.committed.values()) + sum(hand.pot.common.values()) == Decimal(gross)
    with pytest.raises(FpdbHandPartial):
        _parse(_without_summary(source), room, name)


@pytest.mark.parametrize("name", ["winning/plo8_cap_2026.txt", "pokerstars/holdem/side_pot_returned.txt"])
def test_incomplete_or_conflicting_evidence_remains_quarantined(name):
    room = "WinningPoker" if name.startswith("winning/") else "PokerStars"
    truncated = _without_summary(_source(name))
    lines = truncated.splitlines(keepends=True)
    variants = [
        truncated.replace("30.98", "30.97") if room == "WinningPoker" else truncated.replace("$40", "$39.99"),
        "".join(line for line in lines if " collected " not in line),
        truncated[: truncated.find("*** HOLE CARDS ***")],
    ]
    if room == "PokerStars":
        refund = "Uncalled bet ($20) returned to Bob\n"
        assert refund in truncated
        variants.append(truncated.replace(refund, refund * 2))
        variants.append("\n".join(line for line in truncated.splitlines() if ": shows " not in line))
    for variant in variants:
        with pytest.raises(FpdbHandPartial):
            _parse(variant, room, name)


@pytest.mark.parametrize("name,room", [(case[0], case[1]) for case in CASES])
def test_rejected_then_complete_copy_stores_one_payout(tmp_path, name, room):
    source = _source(name)
    if name == "wpn_tournament":
        # The legacy sample separates every line with a blank line. The file
        # importer uses blank lines as hand separators.
        source = "\n".join(line for line in source.splitlines() if line.strip()) + "\n"
    control_dir, retry_dir = tmp_path / "control", tmp_path / "retry"
    control_dir.mkdir()
    retry_dir.mkdir()

    def run(directory, first_truncated, missing_action=False):
        config = build_config(directory, config_file="HUD_config.xml.example")
        db = Database(config)
        db.recreate_tables()
        db.close_connection()
        path = directory / ("HH20160804 T5732408-G0.txt" if name == "wpn_tournament" else "history.txt")
        rejected = source.replace("Bob: calls $79\n", "") if missing_action else _without_summary(source)
        if missing_action:
            assert rejected != source
        attempts = [(rejected, 0), (source, 1), (source, 0)] if first_truncated else [(source, 1)]
        for text, expected in attempts:
            path.write_text(text, encoding="utf-8")
            importer = Importer(None, {"testData": False, "threads": 1}, config)
            try:
                importer.setCallHud(False)
                importer.addImportFile(str(path), room)
                result = importer.runImport()
                assert result[0] == expected
                if first_truncated and text == source and expected == 0:
                    assert result[1] == 1
            finally:
                importer.close()
        db = Database(config)
        try:
            return (
                db.connection.execute("SELECT siteHandNo, finalPot FROM Hands ORDER BY siteHandNo").fetchall(),
                db.connection.execute(
                    "SELECT p.name, h.potId, h.boardId, h.hiLo, h.pot, h.collected, h.rake FROM HandsPots h JOIN Players p ON p.id=h.playerId ORDER BY p.name, h.potId, h.boardId, h.hiLo"
                ).fetchall(),
                db.connection.execute(
                    "SELECT p.name, h.committed, h.common, h.winnings, h.rake, h.totalProfit FROM HandsPlayers h JOIN Players p ON p.id=h.playerId ORDER BY p.name"
                ).fetchall(),
                db.connection.execute(
                    "SELECT p.name, h.street, h.actionNo, h.actionId, h.amount, h.raiseTo, h.amountCalled, h.allIn FROM HandsActions h JOIN Players p ON p.id=h.playerId ORDER BY h.actionNo"
                ).fetchall(),
            )
        finally:
            db.close_connection()

    control = run(control_dir, False)
    assert len(control[0]) == 1
    assert control[2] and control[3]
    assert control == run(retry_dir, True)
    if name == "pokerstars/holdem/side_pot_returned.txt":
        missing_dir = tmp_path / "missing-action"
        missing_dir.mkdir()
        assert control == run(missing_dir, True, missing_action=True)


def test_disconnect_without_seat_summary_is_not_inferred():
    from test_wpn_disconnect_1747 import SOURCE

    source = SOURCE.read_text(encoding="utf-8")
    hand = _parse(source, "WinningPoker", "disconnect")
    assert hand.pot.committed["Player0"] == Decimal("80")
    with pytest.raises(FpdbHandPartial):
        _parse(_without_summary(source), "WinningPoker", "disconnect")


def test_ambiguous_bounty_without_summary_is_not_inferred():
    source = _without_summary(_source("pokerstars/holdem/tournament_pko.txt"))
    evidence = "Hero wins $5 for eliminating Villain and their own bounty increases by $5 to $15"
    assert evidence in source
    for replacement in ("", evidence.replace("by $5", "by $4")):
        with pytest.raises(FpdbHandPartial):
            _parse(source.replace(evidence, replacement), "PokerStars", "pko")


def test_missing_real_action_is_rejected_even_with_summary():
    source = _source("pokerstars/holdem/side_pot_returned.txt")
    action = "Bob: calls $79\n"
    assert source.count(action) == 1
    _parse(source, "PokerStars", "control")
    for candidate in (source.replace(action, ""), _without_summary(source),
                      _without_summary(source.replace(action, ""))):
        with pytest.raises(FpdbHandPartial):
            _parse(candidate, "PokerStars", "missing action")


def test_numbered_side_pots_reject_missing_contribution():
    path = ROOT / "regression-test-files/cash/Stars/Flop/PLO-FR-USD-0.01-0.02-201006.sidepots.txt"
    text = path.read_text(encoding="utf-8").split("PokerStars Game #60920749213:", 1)[1]
    source = "PokerStars Game #60920749213:" + text.split("\n\n", 1)[0]
    assert "Side pot-1 " in source
    assert _parse(source, "PokerStars", "numbered").totalpot == Decimal("2.54")
    action = "Player0: calls $0.60\n"
    assert source.count(action) == 1
    with pytest.raises(FpdbHandPartial):
        _parse(source.replace(action, ""), "PokerStars", "missing numbered side-pot contribution")
