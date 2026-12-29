"""Check native tournament contributions independently of aggregate chip balance."""

from decimal import Decimal
from pathlib import Path

import pytest
from test_fpdb3_parser_regressions import PokerStars, parse

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.native_settlement_evidence import compare_seat_contributions
from fpdb_3_legacy.native_stars_tournament import (
    capture_stars_tournament_chips,
    compare_stars_tournament_chips,
)

ROOT = Path(__file__).resolve().parents[1] / "regression-test-files/tour/Stars/Flop"

# Whole chips, read from the native posts, calls and raises, less uncalled
# returns. Antes are included once. Seat numbers retain the native gaps.
CASES = (
    ("NLHE-4max-MTT-USD-2-201305.shootout.txt", {1: 0, 2: 10, 3: 10, 4: 0}),
    (
        "NLHE-9max-SC-MTT-201512.txt",
        {1: 100, 2: 100, 4: 4780, 5: 1300, 6: 100, 7: 16080, 8: 100, 9: 16080},
    ),
)


@pytest.mark.parametrize("filename,expected", CASES)
def test_native_tournament_contributions_by_seat(tmp_path, importer, fresh_db, legacy_config, filename, expected):
    source = (ROOT / filename).read_text(encoding="utf-8-sig").split("\n\n")[0]
    evidence = capture_stars_tournament_chips(source)
    hand = parse(PokerStars, source)
    check = compare_seat_contributions(hand, expected, source="PokerStars tournament chips", scale=1)
    assert (check.status, check.residual, check.differences) == ("balanced", 0, ())
    assert compare_stars_tournament_chips(hand, evidence).status == "totals_balanced"

    path = tmp_path / filename
    path.write_text(source, encoding="utf-8")
    importer.addImportFile(str(path), "PokerStars")
    assert importer.runImport()[0] == 1
    duplicate = tmp_path / ("duplicate-" + filename)
    duplicate.write_text(source, encoding="utf-8")
    importer.addImportFile(str(duplicate), "PokerStars")
    assert importer.runImport()[:2] == (0, 1)
    [(hid,)] = fresh_db.connection.execute("SELECT id FROM Hands").fetchall()
    seats = dict(evidence.seats)
    awards = {seat: 0 for seat in expected}
    for name, amount, _ in evidence.awards:
        seat = next(seat for seat, player in seats.items() if player == name)
        awards[seat] += amount
    expected_profit = {seat: (awards[seat] - amount) * 100 for seat, amount in expected.items()}

    def check_stored():
        rows = fresh_db.connection.execute(
            "SELECT seatNo, totalProfit FROM HandsPlayers WHERE handId=?", (hid,)
        ).fetchall()
        assert dict(rows) == expected_profit
        restored = hand_factory(hid, legacy_config, fresh_db)
        restored.assembleHand()
        assert compare_stars_tournament_chips(restored, evidence).status == "totals_balanced"

    check_stored()
    fresh_db.rebuild_cache(None, None, "HudCache")
    check_stored()

    # Moving one chip between seats preserves the pot but must fail attribution.
    first, second = [name for _, name, *_ in hand.players if hand.pot.committed.get(name, 0) > 0][:2]
    hand.pot.committed[first] -= Decimal(1)
    hand.pot.committed[second] += Decimal(1)
    conflict = compare_seat_contributions(hand, expected, source="PokerStars tournament chips", scale=1)
    assert (conflict.reason, conflict.residual, len(conflict.differences)) == ("seat_mismatch", 0, 2)
