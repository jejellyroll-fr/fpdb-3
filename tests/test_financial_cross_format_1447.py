"""Cross-format financial storage controls from independent source amounts.

The amounts below are cents. Seats retain native numbering. Source charges
are asserted only where the room explicitly declares them.
"""

import re
from decimal import Decimal

import pytest
from test_financial_diagnostic_1612 import WINAMAX, WPN
from test_ipoker_run_it_twice import RIT_FILE
from test_phenom_converter import HISTORY

from fpdb_3_legacy.analytics_query import Query, run_query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config

# Synthetic source for the #1612 gross/net control. Both players commit 300
# before the final unmatched 200 bet. Tournament prizes are absent.
PHENOM_800 = """Phenom Poker Hand #0000000000ad: 2-7 Triple Draw Limit ($50/$100 USD) - 2026/05/10 12:00:00 ET
Table 'Example' 6-max Seat #2 is the button
Seat 2: Aster ($1000.00 in chips)
Seat 5: Beryl ($1000.00 in chips)
Aster: posts small blind $50.00
Beryl: posts big blind $100.00
*** DEALING HANDS ***
Dealt to Aster [2c 4d 7h 5s Jh]
Aster: raises $100.00 to $200.00
Beryl: calls $100.00
*** FIRST DRAW ***
Beryl: stands pat
Aster: stands pat
Beryl: checks
Aster: bets $100.00
Beryl: calls $100.00
*** SECOND DRAW ***
Beryl: stands pat
Aster: stands pat
Beryl: checks
Aster: checks
*** THIRD DRAW ***
Beryl: stands pat
Aster: stands pat
Beryl: checks
Aster: bets $200.00
Beryl: folds
Aster collected $597.75 from pot
*** SUMMARY ***
Total pot $800.00 | Rake $2.25
"""


def reversed_ipoker_source():
    def reverse_players(match):
        players = re.findall(r"<player [^>]+/>", match[0])
        assert len(players) == 4
        return match[0].replace("\n    ".join(players), "\n    ".join(reversed(players)))

    source = re.sub(r"<players>.*?</players>", reverse_players, RIT_FILE, count=1, flags=re.S)
    rivers = '<cards board="board1" type="River">S2</cards>\n   <cards board="board2" type="River">HK</cards>'
    assert rivers in source
    return source.replace(rivers, "\n   ".join(reversed(rivers.split("\n   "))))


# SQL committed excludes common money and uncalled returns. Profit includes
# common money. The Phenom history is synthetic and the other inputs are
# existing repository regression sources.
CASES = (
    (
        "Phenom",
        "control.txt",
        PHENOM_800,
        80000,
        {2: 20000},
        {},
        225,
        {2: (30000, 59775, 29775), 5: (30000, 0, -30000)},
    ),
    (
        "Phenom",
        "hand.txt",
        HISTORY,
        1200,
        {2: 200},
        {},
        10,
        {2: (500, 990, 490), 5: (500, 0, -500)},
    ),
    (
        "WinningPoker",
        "HH20161002 G741631166.txt",
        WPN.read_text(encoding="utf-8"),
        48000,
        {},
        {},
        300,
        {
            1: (0, 0, 0),
            2: (8000, 19850, 11850),
            3: (12000, 23850, 11850),
            4: (8000, 0, -8000),
            5: (8000, 0, -8000),
            6: (12000, 4000, -8000),
        },
    ),
    (
        "iPoker",
        "session.xml",
        RIT_FILE,
        107912,
        {5: 16288},
        {},
        None,
        {1: (700, 0, -700), 3: (45362, 45687, 325), 5: (45362, 45687, 325), 6: (200, 0, -200)},
    ),
    (
        "iPoker",
        "session.xml",
        reversed_ipoker_source(),
        107912,
        {5: 16288},
        {},
        None,
        {1: (700, 0, -700), 3: (45362, 45687, 325), 5: (45362, 45687, 325), 6: (200, 0, -200)},
    ),
    (
        "Winamax",
        "winamax.txt",
        WINAMAX.read_text(encoding="utf-8").split("\n\n")[0] + "\n",
        5600,
        {5: 2800},
        {2: 200},
        0,
        {1: (0, 0, 0), 2: (0, 0, -200), 3: (1200, 0, -1200), 4: (200, 0, -200), 5: (1200, 2800, 1600)},
    ),
)


def cents(value):
    scaled = Decimal(str(value)) * 100
    assert scaled == scaled.to_integral_value()
    return int(scaled)


def check_profit_mutation(db, hid, seats):
    """An offsetting seat mutation remains visible after cache rebuild."""

    def profits():
        return dict(
            db.connection.execute("SELECT seatNo, totalProfit FROM HandsPlayers WHERE handId=?", (hid,)).fetchall()
        )

    first, second = seats[:2]
    names = dict(
        db.connection.execute(
            "SELECT hp.seatNo, p.name FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId WHERE hp.handId=?", (hid,)
        ).fetchall()
    )
    update = "UPDATE HandsPlayers SET totalProfit=totalProfit+? WHERE handId=? AND seatNo=?"
    before = profits()
    db.connection.execute(update, (1, hid, first))
    db.connection.execute(update, (-1, hid, second))
    try:
        db.rebuild_cache(None, None, "HudCache")
        changed = profits()
        assert sum(changed.values()) == sum(before.values())
        assert {s for s in before if changed[s] != before[s]} == {first, second}
        check_report_and_cache(db, names, {seat: (0, 0, profit) for seat, profit in changed.items()})
    finally:
        db.connection.execute(update, (-1, hid, first))
        db.connection.execute(update, (1, hid, second))
        db.rebuild_cache(None, None, "HudCache")


def check_report_and_cache(db, names, expected):
    source_profits = {names[seat]: profit for seat, (_, _, profit) in expected.items()}
    report = run_query(db, Query(metric="total_profit", group_by=("player",)))
    assert {row.group["player"]: row.value for row in report.rows} == source_profits
    cached = dict(
        db.connection.execute(
            "SELECT p.name, SUM(hc.totalProfit) FROM HudCache hc JOIN Players p ON p.id=hc.playerId GROUP BY p.name"
        ).fetchall()
    )
    assert cached == source_profits


def check_replay(hand):
    from fpdb_3_legacy.GuiReplayer import GuiReplayer
    from fpdb_3_legacy.replay_context import PHASE_UNAVAILABLE, ReplayContexts, replay_handsplayers

    replayer = GuiReplayer.__new__(GuiReplayer)
    replayer._format_hand_info = lambda hand: ""
    model = replayer._build_replay_model(hand)
    contexts = ReplayContexts(hand, model.states, model.steps, replay_handsplayers(hand), None)
    assert contexts.consistent, contexts.hand_diagnostics
    frames = contexts.all()
    assert len(frames) == len(model.steps)
    assert all(frame.phase != PHASE_UNAVAILABLE for frame in frames)


@pytest.mark.parametrize("room,filename,source,gross,returns,common,charges,expected", CASES, ids=[c[0] for c in CASES])
def test_native_financial_storage_matrix(tmp_path, room, filename, source, gross, returns, common, charges, expected):
    # Source arithmetic: Phenom posts and draw bets total 12 with 2 uncalled;
    # WPN seat Bets total 480, with 477 collected and 2.76 + 0.24 fees;
    # iPoker XML bets total 1079.12 with 162.88 returned and two 456.87
    # board awards; Winamax posts include the 2 dead blind and the 40 raise
    # is matched to 12, leaving 28 returned from the declared 56 pot.
    path = tmp_path / filename
    path.write_text(source, encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    for expected_import in ((1, 0), (0, 1)):
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(path), room)
            assert importer.runImport()[:2] == expected_import
        finally:
            importer.close()

    db = Database(config)
    try:
        [(hid,)] = db.connection.execute("SELECT id FROM Hands").fetchall()

        def check():
            rows = db.connection.execute(
                "SELECT seatNo, committed, winnings, totalProfit FROM HandsPlayers WHERE handId=?", (hid,)
            ).fetchall()
            assert {seat: (bet, won, profit) for seat, bet, won, profit in rows} == expected
            assert db.connection.execute("SELECT finalPot FROM Hands WHERE id=?", (hid,)).fetchone() == (
                gross - sum(returns.values()),
            )
            restored = hand_factory(hid, config, db)
            assert restored is not None
            restored.assembleHand()
            names = {name: seat for seat, name, *_ in restored.players}
            check_report_and_cache(db, {seat: name for name, seat in names.items()}, expected)

            def by_seat(mapping):
                return {names[name]: cents(amount) for name, amount in mapping.items() if amount}

            assert by_seat(restored.pot.returned) == returns
            assert by_seat(restored.pot.common) == common
            assert by_seat(restored.pot.committed) == {s: bet for s, (bet, _, _) in expected.items() if bet}
            assert sum(by_seat(restored.pot.committed).values()) + sum(common.values()) + sum(returns.values()) == gross
            assert by_seat(restored.collectees) == {s: won for s, (_, won, _) in expected.items() if won}
            # iPoker does not declare fees here. Check the parser's derived
            # residual separately from independently documented charges.
            if charges is None:
                assert cents(restored.rake) == gross - sum(returns.values()) - sum(w for _, w, _ in expected.values())
            else:
                assert cents(restored.rake) == charges
            if room == "iPoker":
                # XML board1win and board2win are the independent allocations.
                board_rows = db.connection.execute(
                    "SELECT p.seatNo, hp.boardId, SUM(hp.collected) FROM HandsPots hp "
                    "JOIN HandsPlayers p ON p.handId=hp.handId AND p.playerId=hp.playerId "
                    "WHERE hp.handId=? GROUP BY p.seatNo, hp.boardId",
                    (hid,),
                ).fetchall()
                assert {(s, b): amount for s, b, amount in board_rows} == {(3, 1): 45687, (5, 2): 45687}

        check()
        restored = hand_factory(hid, config, db)
        assert restored is not None
        restored.assembleHand()
        check_replay(restored)
        db.rebuild_cache(None, None, "HudCache")
        check()

        check_profit_mutation(db, hid, list(expected))
        check()
    finally:
        db.close_connection()


def test_phenom_incremental_import_preserves_both_ledgers(tmp_path):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    for index, (source, expected) in enumerate(
        (
            (HISTORY, (1, 0)),
            (HISTORY.replace("0000000000ab", "0000000000ac"), (1, 0)),
            (HISTORY, (0, 1)),
        )
    ):
        path = tmp_path / f"hand-{index}.txt"
        path.write_text(source, encoding="utf-8")
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(path), "Phenom")
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()
    db = Database(config)
    try:
        rows = db.connection.execute(
            "SELECT h.siteHandNo, p.seatNo, p.committed, p.winnings, p.totalProfit "
            "FROM Hands h JOIN HandsPlayers p ON p.handId=h.id ORDER BY h.siteHandNo, p.seatNo"
        ).fetchall()
        assert rows == [
            (171, 2, 500, 990, 490),
            (171, 5, 500, 0, -500),
            (172, 2, 500, 990, 490),
            (172, 5, 500, 0, -500),
        ]
        for rebuilt in (False, True):
            if rebuilt:
                db.rebuild_cache(None, None, "HudCache")
            check_report_and_cache(db, {2: "Aster", 5: "Beryl"}, {2: (0, 0, 980), 5: (0, 0, -1000)})
    finally:
        db.close_connection()
