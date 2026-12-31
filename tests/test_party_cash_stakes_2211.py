"""Synthetic PartyPoker cash levels sharing a $10,000 table header."""

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PartyPokerToFpdb import PartyPoker
from fpdb_3_legacy.ring_stats.controller import RingStatsController
from fpdb_3_legacy.ring_stats.dashboard_metrics import bb_per_100
from tests.helpers.analytics_golden import build_config
from tests.helpers.disposable_repair_sql import open_disposable_server
from tests.test_atomic_hand_admission_2166 import counts

ROOT = Path(__file__).resolve().parents[1]


def history(sb=50, bb=100, number=123456789):
    return f"""***** Hand History for Game {number} *****
$10000 USD PL Omaha - Thu Dec 31 12:00:00 ET 2026
Table Synthetic (Real Money) Seat 1 is the button
Seat 1: Button (10000)
Seat 2: Small (10000)
Seat 3: Big (10000)
Small posts small blind {sb}.
Big posts big blind {bb}.
** Dealing down cards **
Dealt to Button [ Ah, Ad, Kc, Qd ]
Button calls {bb}.
Small calls {bb - sb}.
Big checks.
** Dealing Flop ** [ 6c, 7d, 8h ]
Small checks.
Big checks.
Button checks.
** Dealing Turn ** [ 9s ]
Small checks.
Big checks.
Button checks.
** Dealing River ** [ Tc ]
Small checks.
Big checks.
Button checks.
Button wins {3 * bb}.
Total pot {3 * bb} | Rake 0
"""


def reader(config):
    return PartyPoker(config=config, in_path="synthetic.txt", autostart=False)


def parse(source, config):
    converter = reader(config)
    converter.setFileType("", "utf8")
    converter.whole_file = source
    return converter.processHand(source)


@pytest.mark.parametrize("sb,bb,kind", [(50, 100, "regular"), (25, 50, "deep")])
def test_explicit_cash_blinds_distinguish_same_buyin(legacy_config, sb, bb, kind):
    source = history(sb, bb)
    info = reader(legacy_config).determineGameType(source)
    assert (Decimal(info["sb"]), Decimal(info["bb"]), info["buyinType"]) == (sb, bb, kind)
    assert (info["type"], info["category"], info["limitType"], info["currency"]) == ("ring", "omahahi", "pl", "USD")
    hand = parse(source, legacy_config)
    hand.totalPot()
    assert hand.pot.committed == {"Small": Decimal(bb), "Big": Decimal(bb), "Button": Decimal(bb)}
    assert hand.totalpot == 3 * bb


@pytest.mark.parametrize("change", [
    lambda s: s.replace("Small posts small blind 25.\n", ""),
    lambda s: s.replace("Big posts big blind 50.\n", ""),
    lambda s: s.replace("Big posts big blind 50.", "Big posts big blind 90."),
    lambda s: s.replace("Big (10000)", "Big (50)"),
    lambda s: s.replace("Big posts big blind 50.", "Big posts big blind + dead 150."),
    lambda s: s.replace("Big posts big blind 50.", "Big posts straddle 200."),
    lambda s: s.replace("Big posts big blind 50.", "Big posts big blind 50.\nBig posts big blind 100."),
])
def test_incomplete_or_conflicting_posts_do_not_redefine_the_header(legacy_config, change):
    info = reader(legacy_config).determineGameType(change(history(25, 50)))
    assert (Decimal(info["sb"]), Decimal(info["bb"]), info["buyinType"]) == (25, 50, "deep")


def test_dead_and_straddle_amounts_do_not_override_live_blinds(legacy_config):
    source = history(50, 100).replace("** Dealing down cards **", "Button posts big blind + dead 300.\n"
                                     "Button posts straddle 400.\n** Dealing down cards **")
    info = reader(legacy_config).determineGameType(source)
    assert (Decimal(info["sb"]), Decimal(info["bb"])) == (50, 100)


@pytest.mark.parametrize("mutation", ["buyin_only", "largest_post"])
def test_stake_oracle_rejects_bad_inference(legacy_config, monkeypatch, mutation):
    source = history(50, 100).replace("** Dealing down cards **", "Button posts straddle 400.\n** Dealing down cards **")
    if mutation == "buyin_only":
        monkeypatch.setattr(PartyPoker, "_cash_blind_evidence", lambda *_: None)
    else:
        monkeypatch.setattr(PartyPoker, "_cash_blind_evidence", lambda *_: (Decimal(200), Decimal(400)))
    info = reader(legacy_config).determineGameType(source)
    with pytest.raises(AssertionError):
        assert (Decimal(info["sb"]), Decimal(info["bb"])) == (50, 100)


def _certify(tmp_path, config, db):
    path = tmp_path / "party.txt"

    def run(source):
        path.write_text(source, encoding="utf-8")
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            assert importer.addImportFile(str(path), "PartyPoker")
            return importer.runImport()
        finally:
            importer.close()

    standard, deep = history(50, 100, 123456789), history(25, 50, 123456790)
    assert run(standard)[0] == 1
    assert run(deep)[0] == 1
    db.rollback()
    before = counts(db)
    db.rollback()

    def check(connection):
        cursor = connection.get_cursor()
        cursor.execute("SELECT g.smallBlind, g.bigBlind, g.limitType, g.category, g.currency, g.buyinType, "
                       "hp.seatNo, p.name, hp.totalProfit FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId "
                       "JOIN HandsPlayers hp ON hp.handId=h.id JOIN Players p ON p.id=hp.playerId "
                       "ORDER BY g.bigBlind DESC, hp.seatNo")
        rows = [tuple(row) for row in cursor.fetchall()]
        connection.rollback()
        assert rows == [
            (5000, 10000, "pl", "omahahi", "USD", "regular", 1, "Button", 20000),
            (5000, 10000, "pl", "omahahi", "USD", "regular", 2, "Small", -10000),
            (5000, 10000, "pl", "omahahi", "USD", "regular", 3, "Big", -10000),
            (2500, 5000, "pl", "omahahi", "USD", "deep", 1, "Button", 10000),
            (2500, 5000, "pl", "omahahi", "USD", "deep", 2, "Small", -5000),
            (2500, 5000, "pl", "omahahi", "USD", "deep", 3, "Big", -5000),
        ]
        cursor.execute("SELECT id, siteId FROM Players WHERE name='Button'")
        [(player, site)] = cursor.fetchall()
        controller = RingStatsController(connection, config, connection.sql, async_mode=False)
        for blind, expected_net in ((10000, 200), (5000, 100)):
            widget = SimpleNamespace(get_limits_where_clause=lambda _limits, b=blind: f"and gt.bigBlind = {b}")
            sql = controller._get_refined_sql("playerDetailedStats", False, widget, [player], [site], [], {},
                                              ["limits"], ("2000-01-01", "2100-01-01"), ["omahahi"], ["USD"], 0)
            cursor.execute(sql)
            columns = [col[0].lower() for col in cursor.description]
            result = cursor.fetchall()
            assert len(result) == 1
            assert float(result[0][columns.index("net")]) == expected_net
            assert bb_per_100(result, columns) == 200
        connection.rollback()

    check(db)
    fresh = Database(config)
    try:
        check(fresh)
    finally:
        fresh.disconnect()
    assert run(standard)[:2] == (0, 1)
    assert run(deep)[:2] == (0, 1)
    conflict = run(history(25, 50, 123456789))
    assert conflict[0] == 0 and conflict[2] == 1
    assert counts(db) == before
    db.rollback()
    check(db)


def test_sqlite_import_stakes_and_retry(tmp_path):
    config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    db = Database(config)
    try:
        db.recreate_tables()
        _certify(tmp_path, config, db)
    finally:
        db.disconnect()


@pytest.mark.parametrize("backend", ["postgresql", "mysql84", "mariadb"])
def test_server_import_stakes_and_retry(tmp_path, backend):
    config, db = open_disposable_server(tmp_path, backend, ROOT)
    try:
        db.recreate_tables()
        _certify(tmp_path, config, db)
    finally:
        try:
            db.drop_tables()
        finally:
            db.disconnect()
