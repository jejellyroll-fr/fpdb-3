"""Reject contradictory PokerStars side-pot evidence before SQL persistence."""
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config

SOURCE = Path(__file__).parent / "fixtures/hands/pokerstars/holdem/side_pot_returned.txt"


def _variants(source):
    refund = "Uncalled bet ($20) returned to Bob\n"
    def without_summary(text):
        return text.split("*** SUMMARY ***", 1)[0]

    changes = {
        "carol_call": source.replace("Carol: calls $78\n", ""),
        "bob_call": source.replace("Bob: calls $79\n", ""),
        "refund_twice": source.replace(refund, refund * 2),
        "winner_missing": "\n".join(line for line in source.split("\n") if " collected " not in line and "and won (" not in line),
        "carol_without_rake": source.replace("Carol: calls $78\n", "").replace(" | Rake $0", ""),
        "bob_without_rake": source.replace("Bob: calls $79\n", "").replace(" | Rake $0", ""),
    }
    result = dict(changes)
    result.update({name + "_without_summary": without_summary(text) for name, text in changes.items()})
    result.update({
        "win_plus_cent": source.replace("won ($280)", "won ($280.01)"),
        "win_minus_cent": source.replace("won ($280)", "won ($279.99)"),
        "pot_plus_cent": source.replace("Total pot $280", "Total pot $280.01"),
        "rake_plus_cent": source.replace("Rake $0", "Rake $0.01"),
        "wrong_side_winner": source.replace("Carol collected $40", "Alice collected $40"),
        "wrong_side_amount": source.replace("collected $40 from side pot", "collected $41 from side pot"),
        "wrong_currency": source.replace("Side pot $40", "Side pot €40"),
        "wrong_payout_currency": source.replace("won ($280)", "won (€280)"),
        "swapped_declared_pots": source.replace("Main pot $240. Side pot $40.", "Main pot $40. Side pot $240."),
    })
    return result


VARIANTS = _variants(SOURCE.read_text(encoding="utf-8"))


def _database(directory):
    config = build_config(directory, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    return config


def _import(config, directory, source):
    path = directory / "history.txt"
    path.write_text(source, encoding="utf-8")
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.setCallHud(False)
        importer.addImportFile(str(path), "PokerStars")
        return importer.runImport()[:2]
    finally:
        importer.close()


def _rows(config):
    db = Database(config)
    try:
        cursor = db.connection
        return (
            cursor.execute("SELECT siteHandNo, finalPot FROM Hands ORDER BY siteHandNo").fetchall(),
            cursor.execute("SELECT p.name, h.committed, h.common, h.winnings, h.rake, h.totalProfit FROM HandsPlayers h JOIN Players p ON p.id=h.playerId ORDER BY p.name").fetchall(),
            cursor.execute("SELECT p.name, h.potId, h.boardId, h.hiLo, h.pot, h.collected, h.rake FROM HandsPots h JOIN Players p ON p.id=h.playerId ORDER BY p.name, h.potId").fetchall(),
            cursor.execute("SELECT p.name, h.street, h.actionNo, h.actionId, h.amount, h.raiseTo, h.amountCalled, h.allIn FROM HandsActions h JOIN Players p ON p.id=h.playerId ORDER BY h.actionNo").fetchall(),
        )
    finally:
        db.close_connection()


@pytest.mark.parametrize("name", sorted(VARIANTS))
def test_rejected_then_healthy_copy_has_one_payment(tmp_path, name):
    source = SOURCE.read_text(encoding="utf-8")
    assert VARIANTS[name] != source
    config = _database(tmp_path)
    assert _import(config, tmp_path, VARIANTS[name])[0:2] == (0, 0)
    assert _rows(config) == ([], [], [], [])
    assert _import(config, tmp_path, source)[0:2] == (1, 0)
    rows = _rows(config)
    assert rows[0] == [(949000000001, 28000)]
    assert rows[1] == [
        ("Alice", 8000, 0, 0, 0, -8000),
        ("Bob", 10000, 0, 0, 0, -10000),
        ("Carol", 10000, 0, 28000, 0, 18000),
    ]
    assert len(rows[3]) == 7
    assert _import(config, tmp_path, source)[0:2] == (0, 1)
    assert _rows(config) == rows


def test_missing_rake_with_balanced_evidence(tmp_path):
    source = SOURCE.read_text(encoding="utf-8").replace(" | Rake $0", "")
    config = _database(tmp_path)
    assert _import(config, tmp_path, source)[0:2] == (1, 0)
    hands, seats, _, actions = _rows(config)
    assert hands == [(949000000001, 28000)]
    assert sum(row[1] + row[2] for row in seats) == sum(row[3] + row[4] for row in seats) == 28000
    assert len(actions) == 7


def test_rake_cannot_transfer_main_pot_money_to_side_pot(tmp_path):
    source = SOURCE.read_text(encoding="utf-8")
    healthy = (
        source.replace("Rake $0", "Rake $1")
        .replace("Carol collected $240 from main pot", "Carol collected $239 from main pot")
        .replace("won ($280)", "won ($279)")
    )
    invalid = (
        healthy.replace("Carol collected $40 from side pot", "Bob collected $239 from side pot")
        .replace("Carol collected $239 from main pot", "Carol collected $40 from main pot")
        .replace("showed [Kh Kd] and lost with a pair of Kings", "showed [Kh Kd] and won ($239) with a pair of Kings")
        .replace("won ($279)", "won ($40)")
    )
    config = _database(tmp_path)
    assert _import(config, tmp_path, invalid) == (0, 0)
    assert _rows(config) == ([], [], [], [])
    assert _import(config, tmp_path, healthy) == (1, 0)
    assert len(_rows(config)[0]) == 1


def test_valid_invalid_valid_then_corrected(tmp_path):
    source = SOURCE.read_text(encoding="utf-8")
    first = source.replace("949000000001", "949000000011")
    middle = source.replace("949000000001", "949000000012")
    last = source.replace("949000000001", "949000000013")
    invalid = middle.replace("Total pot $280", "Total pot $280.01")
    config = _database(tmp_path)
    assert _import(config, tmp_path, first + "\n" + invalid + "\n" + last)[0:2] == (2, 0)
    assert len(_rows(config)[0]) == 2
    assert _import(config, tmp_path, middle)[0:2] == (1, 0)
    rows = _rows(config)
    assert len(rows[0]) == 3
    assert len(rows[1]) == 9
    assert len(rows[3]) == 21
    assert _import(config, tmp_path, middle)[0:2] == (0, 1)
    assert _rows(config) == rows
