"""Reconcile the repository's Stars Stud8 awards without guessing stored splits."""

import re
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest
from test_financial_crossroom_backends_1447 import check_cache, check_report, fetch_all
from test_financial_native_hud_backends_1447 import _config
from test_fpdb3_parser_regressions import PokerStars, parse
from test_wave10_backend_parity import _open_scratch_database

from fpdb_3_legacy.analytics_query import Query, run_query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.pot_settlement_evidence import Payment, PotComponents, PotSlice, reconcile_hand, reconcile_ledger
from fpdb_3_legacy.stud8_showdown_outcomes import stud8_hand_showdown, stud8_showdown
from tests.helpers.analytics_golden import build_config
from tests.helpers.declared_history import add_declared_fixture

ROOT = Path(__file__).resolve().parents[1] / "regression-test-files/cash/Stars/Stud"
HOSE = "7-StudHL-USD-0.04-0.08-200801.HOSE.two.hands.txt"
MIXED = "7-StudHL-USD-0.04-0.08-200911.txt"

# Source summary ranks identify the winning high and qualifying low.
# Amounts are cents, with antes kept separate from live contributions.
CASES = (
    (HOSE, "14556795556", {7: 2000, 8: 2000}, {7: 25, 8: 25}, {7: 3950}, 100, {7, 8}, {7}, set(), "scoop_no_low"),
    (HOSE, "14556814648", {7: 3200, 8: 3200}, {7: 25, 8: 25}, {7: 3175, 8: 3175}, 100, {7, 8}, {8}, {7}, "split"),
    (
        MIXED,
        "35874576282",
        {1: 18, 2: 2, 3: 18, 4: 0, 5: 2, 6: 0, 7: 10, 8: 18},
        dict.fromkeys(range(1, 9), 1),
        {1: 37, 3: 36},
        3,
        {1, 3, 8},
        {1},
        {3},
        "split",
    ),
)


# These independent source summaries establish the high and qualifying low ranks.
SOURCE_RANKS = {
    "14556795556": {7: "with HI: a straight, Five to Nine", 8: "mucked ["},
    "14556814648": {
        7: "with HI: a pair of Fours; LO: 7,4,3,2,A",
        8: "with HI: a pair of Aces; LO: 8,5,3,2,A",
    },
    "35874576282": {
        1: "with HI: two pair, Queens and Sixes",
        3: "with HI: a pair of Sevens; LO: 8,7,5,4,2",
        8: "with HI: a pair of Aces",
    },
}


def source_hand(filename, hand_id):
    parts = re.split(r"(?=PokerStars (?:Game|Hand) #)", (ROOT / filename).read_text(encoding="utf-8-sig"))
    return next(part for part in parts if part.startswith("PokerStars") and f"#{hand_id}:" in part)


def source_awards(source):
    seats = {m[2]: int(m[1]) for m in re.finditer(r"^Seat (\d+): (.+?) \(", source, re.MULTILINE)}
    awards = {}
    for name, amount in re.findall(r"^(.+?) collected \$([\d.]+) from pot\s*$", source, re.MULTILINE):
        seat = seats[name]
        awards[seat] = awards.get(seat, 0) + int(Decimal(amount) * 100)
    return awards


def source_contributions(source):
    """Read the recorded posts and street targets independently of Hand."""
    seats = {m[2]: int(m[1]) for m in re.finditer(r"^Seat (\d+): (.+?) \(", source, re.MULTILINE)}
    live = dict.fromkeys(seats.values(), 0)
    antes = dict.fromkeys(seats.values(), 0)
    street = dict.fromkeys(seats.values(), 0)
    for line in source.split("*** SUMMARY ***", 1)[0].splitlines():
        if re.fullmatch(r"\*\*\* \w+ STREET \*\*\*", line):
            street = dict.fromkeys(seats.values(), 0)
            continue
        name, separator, action = line.partition(": ")
        if not separator or name not in seats:
            continue
        seat = seats[name]
        if match := re.fullmatch(r"posts the ante \$([\d.]+)", action):
            antes[seat] += int(Decimal(match[1]) * 100)
        elif match := re.fullmatch(r"(?:brings in for|bets|calls) \$([\d.]+)", action):
            amount = int(Decimal(match[1]) * 100)
            live[seat] += amount
            street[seat] += amount
        elif match := re.fullmatch(r"raises \$[\d.]+ to \$([\d.]+)", action):
            target = int(Decimal(match[1]) * 100)
            assert target >= street[seat]
            live[seat] += target - street[seat]
            street[seat] = target
    return live, antes


def source_evidence(case):
    filename, hand_id, live, antes, awards, rake, eligible, high, low, kind = case
    source = source_hand(filename, hand_id)
    assert source_contributions(source) == (live, antes)
    assert source_awards(source) == awards
    declared = re.search(r"^Total pot \$([\d.]+) \| Rake \$([\d.]+)", source, re.MULTILINE)
    assert declared
    gross = sum(live.values()) + sum(antes.values())
    assert (int(Decimal(declared[1]) * 100), int(Decimal(declared[2]) * 100)) == (gross, rake)
    assert sum(awards.values()) + rake == gross
    assert all(f"Seat {seat}:" in source for seat in eligible)
    summary = source.split("*** SUMMARY ***", 1)[1]
    for seat, rank in SOURCE_RANKS[hand_id].items():
        line = next(line for line in summary.splitlines() if line.startswith(f"Seat {seat}:"))
        assert rank in line
    for seat in high:
        assert re.search(rf"^Seat {seat}: .+ with HI:", source, re.MULTILINE)
    for seat in low:
        assert re.search(rf"^Seat {seat}: .+; LO:", source, re.MULTILINE)

    parsed = parse(PokerStars, source)
    check = reconcile_hand(parsed, scale=100, charges=rake, declared=gross, convention="gross", source="PokerStars")
    assert check.status == "totals_balanced"
    payments = tuple(Payment(seat, amount) for seat, amount in awards.items())
    components = tuple(Payment(seat, amount, "hi" if seat in high else "low") for seat, amount in awards.items())
    pot = PotSlice(
        0,
        0,
        gross - rake,
        frozenset(eligible),
        components,
        PotComponents(frozenset(high), frozenset(low), bool(low)),
        "source_summary",
    )
    contributions = tuple(Payment(seat, amount + antes[seat]) for seat, amount in live.items())
    report = stud8_showdown(contributions, (), payments, pots=(pot,), charges=rake)
    assert report.settlement.status == "balanced"
    first = next(iter(awards))
    other = next(seat for seat in sorted(eligible) if seat != first)
    shifted = tuple(Payment(seat, amount - int(seat == first)) for seat, amount in awards.items())
    shifted += (Payment(other, 1),)
    mismatch = reconcile_ledger(contributions, (), shifted, pots=(pot,), charges=rake)
    assert (mismatch.status, mismatch.reason) == ("conflicting", "seat_award_mismatch")
    if kind == "scoop_no_low":
        assert report.seats[7].scoop_no_low
        assert not report.seats[8].scoop
    else:
        assert report.seats[next(iter(high))].high_only
        assert report.seats[next(iter(low))].low_only

    return source, parsed, gross, pot, report


def assert_storage(tmp_path, case, evidence):
    filename, _hand_id, live, antes, awards, rake, _eligible, high, _low, _kind = case
    source, parsed, gross, pot, report = evidence
    path = tmp_path / "hand.txt"
    path.write_text(source, encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    for expected in ((1, 0), (0, 1)):
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            # Simulate the caller's native-room declaration for analytics.
            # The generic archived header alone does not establish a skin.
            add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()

    db = Database(config)
    try:
        [(db_id,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        expected_rows = {
            seat: (amount, awards.get(seat, 0), awards.get(seat, 0) - amount - antes[seat])
            for seat, amount in live.items()
        }

        def stored_rows():
            return {
                int(seat): (committed, winnings, profit)
                for seat, committed, winnings, profit in db.connection.execute(
                    "SELECT seatNo, committed, winnings, totalProfit FROM HandsPlayers WHERE handId=?", (db_id,)
                ).fetchall()
            }

        assert stored_rows() == expected_rows
        restored = hand_factory(db_id, config, db)
        assert restored is not None
        restored.assembleHand()
        assert {int(row[0]): row[1] for row in restored.players} == {int(row[0]): row[1] for row in parsed.players}
        assert {int(row["seatNo"]): row["totalProfit"] for row in restored.handsplayers.values()} == {
            seat: row[2] for seat, row in expected_rows.items()
        }
        assert (
            reconcile_hand(
                restored, scale=100, charges=rake, declared=gross, convention="gross", source="PokerStars"
            ).status
            == "totals_balanced"
        )
        if filename == HOSE:
            restored_report = stud8_hand_showdown(restored, scale=100, charges=rake, pots=(pot,))
            assert restored_report.settlement.status == "balanced"
            assert restored_report.seats[next(iter(high))] == report.seats[next(iter(high))]
        expected_profit = {row[1]: expected_rows[int(row[0])][2] for row in restored.players}
        db.rebuild_cache(None, None, "HudCache")
        assert stored_rows() == expected_rows
        cached = dict(
            db.connection.execute(
                "SELECT p.name, SUM(hc.totalProfit) FROM HudCache hc JOIN Players p ON p.id=hc.playerId GROUP BY p.name"
            ).fetchall()
        )
        assert cached == expected_profit
        assert {
            row.group["player"]: row.value
            for row in run_query(db, Query(metric="total_profit", group_by=("player",))).rows
        } == expected_profit
    finally:
        db.close_connection()


@pytest.mark.parametrize("case", CASES, ids=[case[1] for case in CASES])
def test_native_stud8_awards_and_seat_money(tmp_path, case):
    assert_storage(tmp_path, case, source_evidence(case))


@pytest.mark.parametrize("backend", ["postgresql", "mysql"])
def test_native_stud8_server_storage(tmp_path, backend):
    config = _config(tmp_path, backend, "WinningPoker")
    params = config.get_db_parameters()
    params.update({"db-databaseName": "fpdb_financial_stars_stud_ci", "db-name": "fpdb_financial_stars_stud_ci"})
    db = _open_scratch_database(config)
    profits = Counter()
    try:
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        importer.database.disconnect()
        importer.database = db
        importer.setCallHud(False)
        try:
            for case in CASES:
                _filename, hand_id, live, antes, awards, _rake, *_ = case
                source, *_ = source_evidence(case)
                for attempt, expected in enumerate(((1, 0), (0, 1))):
                    path = tmp_path / f"{hand_id}-{attempt}.txt"
                    path.write_text(source, encoding="utf-8")
                    add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")
                    assert importer.runImport()[:2] == expected
                rows = fetch_all(db, "SELECT id, siteHandNo FROM Hands")
                db_id = next(row[0] for row in rows if str(row[1]) == hand_id)
                cursor = db.get_cursor()
                try:
                    cursor.execute(
                        "SELECT seatNo, committed, winnings, totalProfit FROM HandsPlayers WHERE handId=%s", (db_id,)
                    )
                    stored = {int(s): (c, w, p) for s, c, w, p in cursor.fetchall()}
                finally:
                    cursor.close()
                expected_rows = {s: (c, awards.get(s, 0), awards.get(s, 0) - c - antes[s]) for s, c in live.items()}
                assert stored == expected_rows
                restored = hand_factory(db_id, config, db)
                assert restored is not None
                restored.assembleHand()
                for seat, name, *_ in restored.players:
                    profits[name] += expected_rows[int(seat)][2]
        finally:
            importer.database = None
            importer.close()
        check_report(db, dict(profits))
        check_cache(db, dict(profits))
        db.rebuild_cache(None, None, "HudCache")
        check_report(db, dict(profits))
        check_cache(db, dict(profits))
    finally:
        db.close_connection()
