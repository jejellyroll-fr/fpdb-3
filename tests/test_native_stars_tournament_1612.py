"""Compare tournament chip evidence without including entry costs or prizes."""

from pathlib import Path

import pytest
from test_fpdb3_parser_regressions import PokerStars, parse

from fpdb_3_legacy.native_stars_tournament import (
    capture_stars_tournament_chips,
    compare_stars_stored_pots,
    compare_stars_tournament_chips,
    restore_stars_tournament_pot_rows,
    stars_tournament_pot_awards,
)

ROOT = Path(__file__).resolve().parents[1] / "regression-test-files/tour/Stars/Flop"


@pytest.mark.parametrize(
    ("filename", "gross", "returned", "paid", "lines"),
    [
        ("NLHE-4max-MTT-USD-2-201305.shootout.txt", 30, 10, 20, 1),
        ("NLHE-9max-SC-MTT-201512.txt", 38640, 0, 38640, 2),
    ],
)
def test_native_chip_summary_and_awards(filename, gross, returned, paid, lines):
    text = (ROOT / filename).read_text(encoding="utf-8-sig").split("\n\n")[0]
    evidence = capture_stars_tournament_chips(text)
    assert (evidence.status, evidence.total, evidence.rake, len(evidence.awards)) == ("captured", paid, 0, lines)
    hand = parse(PokerStars, text)
    result = compare_stars_tournament_chips(hand, evidence)
    assert result.status == "totals_balanced"
    assert result.ledger is not None
    amounts = result.ledger.amounts
    assert (amounts.gross, amounts.returned, amounts.paid, amounts.residual) == (gross, returned, paid, 0)
    # A shift between seats preserves the grand total but must still fail.
    name, _, _ = evidence.awards[0]
    other = next(n for _, n in evidence.seats if n != name)
    hand.collected = [(name, str(paid - 1)), (other, "1")]
    result = compare_stars_tournament_chips(hand, evidence)
    assert result.reason == "seat_award_mismatch"
    assert len(result.differences) == 2


def test_rebuy_and_entry_fee_do_not_enter_hand_ledger():
    text = (ROOT / "NLHE-9max-SC-MTT-201512.txt").read_text(encoding="utf-8-sig").split("\n\n")[0]
    evidence = capture_stars_tournament_chips(text)
    changed = text.replace("250 SC Hold'em", "999 SC Hold'em").replace(
        "receives 3000 chips for 250", "receives 9000 chips for 999"
    )
    assert capture_stars_tournament_chips(changed) == evidence
    assert [(amount, pot) for _, amount, pot in evidence.awards] == [(22600, "side pot"), (16040, "main pot")]


def test_missing_conflicting_and_duplicate_source_evidence():
    text = (ROOT / "NLHE-4max-MTT-USD-2-201305.shootout.txt").read_text(encoding="utf-8-sig")
    assert capture_stars_tournament_chips("").status == "unsupported"
    assert capture_stars_tournament_chips(text + "\n" + text).status == "unsupported"
    assert (
        capture_stars_tournament_chips(text.replace("Total pot 20", "Total pot 21")).reason == "native_awards_mismatch"
    )
    assert (
        capture_stars_tournament_chips(text.replace("returned to Player2", "returned to Unknown")).reason
        == "unresolved_payment"
    )
    assert (
        capture_stars_tournament_chips(text.replace("Uncalled bet (10)", "Uncalled bet (10.5)")).reason
        == "unrecognized_return_line"
    )
    hand = parse(PokerStars, text)
    evidence = capture_stars_tournament_chips(text)
    hand.pot.returned["Player2"] += 1
    assert compare_stars_tournament_chips(hand, evidence).reason == "seat_return_mismatch"


def test_tournament_chip_result_survives_storage_and_duplicate_import(tmp_path):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Hand import hand_factory
    from fpdb_3_legacy.Importer import Importer
    from tests.helpers.analytics_golden import build_config

    text = (ROOT / "NLHE-4max-MTT-USD-2-201305.shootout.txt").read_text(encoding="utf-8-sig")
    evidence = capture_stars_tournament_chips(text)
    path = tmp_path / "tournament.txt"
    path.write_text(text, encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    for expected in [(1, 0), (0, 1)]:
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
        assert {name: row["totalProfit"] for name, row in restored.handsplayers.items()} == {
            "Player0": 0,
            "Player1": -1000,
            "Player2": 1000,
            "Hero": 0,
        }
        assert compare_stars_tournament_chips(restored, evidence).status == "totals_balanced"
    finally:
        db.close_connection()


def _check_restored_rows(restored, rows, rebuilt):
    valid = restore_stars_tournament_pot_rows(restored, rows)
    assert (valid.status, valid.reason, valid.rows) == ("balanced", "stored_awards_match", rebuilt)
    duplicate = restore_stars_tournament_pot_rows(restored, rows + (rows[0],))
    assert (duplicate.status, duplicate.reason) == ("conflicting", "duplicate_row")
    shifted = list(rows[0])
    shifted[5] += 1
    mismatch = restore_stars_tournament_pot_rows(restored, (tuple(shifted), *rows[1:]))
    assert (mismatch.status, mismatch.reason) == ("conflicting", "total_mismatch")
    restored.collectees["Player5"] += 1
    mismatch = restore_stars_tournament_pot_rows(restored, rows)
    assert (mismatch.status, mismatch.reason) == ("conflicting", "total_mismatch")


def test_tournament_side_pot_awards_survive_storage(tmp_path):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Hand import hand_factory
    from fpdb_3_legacy.Importer import Importer
    from tests.helpers.analytics_golden import build_config

    text = (ROOT / "NLHE-9max-SC-MTT-201512.txt").read_text(encoding="utf-8-sig").split("\n\n")[0]
    evidence = capture_stars_tournament_chips(text)
    path = tmp_path / "sidepots.txt"
    path.write_text(text, encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    for expected in [(1, 0), (0, 1)]:
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(path), "PokerStars")
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()
    db = Database(config)
    try:
        [(hid,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        pots = db.connection.execute(
            "SELECT potId, SUM(pot), SUM(collected), SUM(rake) FROM HandsPots WHERE handId=? GROUP BY potId ORDER BY potId",
            (hid,),
        ).fetchall()
        profits = dict(
            db.connection.execute(
                "SELECT p.name, hp.totalProfit FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId WHERE hp.handId=?",
                (hid,),
            ).fetchall()
        )
        assert profits == {
            "Player0": -10000,
            "Player1": -10000,
            "Player2": -478000,
            "Player3": -130000,
            "Player4": -10000,
            "Player5": 2256000,
            "Player6": -10000,
            "Player7": -1608000,
        }
        assert pots == [(0, 1604000, 1604000, 0), (1, 2260000, 2260000, 0)]
        restored = hand_factory(hid, config, db)
        assert restored is not None
        restored.assembleHand()
        assert compare_stars_tournament_chips(restored, evidence).status == "totals_balanced"
        stored = db.connection.execute(
            "SELECT p.potId, hp.seatNo, p.collected FROM HandsPots p "
            "JOIN HandsPlayers hp ON hp.handId=p.handId AND hp.playerId=p.playerId WHERE p.handId=?",
            (hid,),
        ).fetchall()
        assert all(amount % 100 == 0 for _, _, amount in stored)
        chip_rows = [(pot, seat, amount // 100) for pot, seat, amount in stored]
        assert compare_stars_stored_pots(evidence, chip_rows).status == "balanced"
        # Rebuild from SQL without the original hand text or inferred cards.
        rows = restored._stored_stars_pots
        rebuilt = restored.handspots
        assert [(r[1], r[5], r[6], r[7]) for r in rebuilt] == pots
        _check_restored_rows(restored, rows, rebuilt)
        assert compare_stars_stored_pots(evidence, [(0, 7, 16040), (1, 7, 22600)]).status == "balanced"
        assert compare_stars_stored_pots(evidence, [(0, 7, 16041), (1, 7, 22599)]).reason == "stored_pot_award_mismatch"
    finally:
        db.close_connection()


def test_tournament_pot_awards_require_unambiguous_matching_evidence():
    text = (ROOT / "NLHE-9max-SC-MTT-201512.txt").read_text(encoding="utf-8-sig").split("\n\n")[0]
    hand = parse(PokerStars, text)
    hand.playerIds = {name: seat for seat, name, *_ in hand.players}
    assert stars_tournament_pot_awards(hand) == [(0, "Player5", 16040), (1, "Player5", 22600)]
    hand.collected = [("Player5", "38639")]
    assert stars_tournament_pot_awards(hand) == []
    hand.collected = [("Player5", "38640")]
    hand.pot.returned["Player5"] = 1
    assert stars_tournament_pot_awards(hand) == []
    hand.pot.returned.clear()
    hand.handText = text.replace("| Rake 0", "| Rake 1")
    assert stars_tournament_pot_awards(hand) == []
    hand.handText = None
    assert stars_tournament_pot_awards(hand) == []


def test_numbered_layers_legacy_headers_and_bounty_seats():
    numbered = (ROOT / "NLHE-USD-MTT-1-KO.201008.txt").read_text(encoding="utf-8-sig")
    hands = numbered.split("\n\n")
    text = next(h for h in hands if "Side pot-2 " in h and h.startswith("PokerStars"))
    evidence = capture_stars_tournament_chips(text)
    assert evidence.status == "captured", evidence
    assert {label for _, _, label in evidence.awards} == {"main pot", "side pot-1", "side pot-2"}
    assert capture_stars_tournament_chips(text.replace("PokerStars Game #", "PokerStars Hand #", 1)) == evidence

    bounty = (ROOT / "NLHE-9max-MTT-Freeroll-201909.progressive.bounty.txt").read_text(encoding="utf-8-sig")
    text = bounty.split("\n\n")[0]
    evidence = capture_stars_tournament_chips(text)
    assert evidence.status == "captured", evidence
    assert "is sitting out" in text
    assert (
        capture_stars_tournament_chips(text.replace(" in chips, $0.91 bounty)", " in chips, unknown)")).status
        == "insufficient"
    )


def test_layer_shift_and_invalid_stored_rows_are_rejected():
    text = (ROOT / "NLHE-9max-SC-MTT-201512.txt").read_text(encoding="utf-8-sig").split("\n\n")[0]
    evidence = capture_stars_tournament_chips(text)
    shifted = text.replace("collected 22600 from side pot", "collected 22599 from side pot").replace(
        "collected 16040 from main pot", "collected 16041 from main pot"
    )
    assert capture_stars_tournament_chips(shifted).reason == "native_layer_awards_mismatch"
    good = [(0, 7, 16040), (1, 7, 22600)]
    for invalid in [(None, 7, 1), (0, 7, None), (2, 7, 0), (False, 7, 1)]:
        assert compare_stars_stored_pots(evidence, good + [invalid]).reason == "invalid_stored_pot"


def test_explicit_zero_rake_awards_clear_provisional_player_rake(monkeypatch):
    from types import SimpleNamespace

    from fpdb_3_legacy import native_stars_tournament
    from fpdb_3_legacy.derived_stats_allin import DerivedStatsAllInMixin

    awards = [(0, "A", 400), (1, "B", 600), (2, "C", 800)]
    monkeypatch.setattr(native_stars_tournament, "stars_tournament_pot_awards", lambda hand: awards)
    hand = SimpleNamespace(sitename="PokerStars", gametype={"type": "tour"}, rake=0,
                           players=[(1, "A"), (2, "B"), (3, "C")],
                           playerIds={"A": 1, "B": 2, "C": 3})
    stats = SimpleNamespace(handsplayers={"A": {"rake": 20000}, "B": {"rake": 0}, "C": {"rake": -20000}},
                            handspots=[])
    DerivedStatsAllInMixin.assembleHandsPots(stats, hand)
    assert all(row["rake"] == 0 for row in stats.handsplayers.values())
    assert [row[5] for row in stats.handspots] == [40000, 60000, 80000]


def test_oversized_pot_label_is_rejected_without_aborting():
    text = (ROOT / "NLHE-9max-SC-MTT-201512.txt").read_text(encoding="utf-8-sig").split("\n\n")[0]
    oversized = text.replace("Side pot", "Side pot-" + "9" * 5000).replace(
        "from side pot", "from side pot-" + "9" * 5000
    )
    assert capture_stars_tournament_chips(oversized).reason == "invalid_numeric_field"
    hand = parse(PokerStars, text)
    hand.handText = oversized
    assert stars_tournament_pot_awards(hand) == []
