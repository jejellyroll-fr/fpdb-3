"""Verify cash-out settlement through a real, disposable SQLite import."""

from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer

ROOT = Path(__file__).resolve().parents[1]
HEADER = """<?xml version="1.0" encoding="utf-8"?>
<session sessioncode="100">
 <general><mode>real</mode><gametype>Holdem NL</gametype>
  <tablename>Example</tablename><tablecurrency>EUR</tablecurrency>
  <smallblind>€0.01</smallblind><bigblind>€0.02</bigblind>
  <gamecount>1</gamecount><startdate>2025-12-09 21:00:00</startdate>
  <currency>EUR</currency><nickname>Alpha</nickname><tablesize>6</tablesize>
 </general>
"""
GAME = """<game gamecode="101">
 <general><startdate>2025-12-09 21:01:00</startdate><players>
  <player seat="1" name="Alpha" chips="€1" dealer="1" bet="€0.02" win="€0.02" cashout="1" cashout_fee="€0.01"/>
  <player seat="2" name="Beta" chips="€1" dealer="0" bet="€0.02" win="€0.03" REND/>
 </players></general>
 <round no="0">
  <action no="1" player="Alpha" sum="€0.01" type="1"/>
  <action no="2" player="Beta" sum="€0.02" type="2"/>
 </round>
 <round no="1">
  <cards player="Alpha" type="Pocket">SA HK</cards>
  <cards player="Beta" type="Pocket">D2 C2</cards>
  <action no="3" player="Alpha" sum="€0.01" type="3"/>
  <action no="4" player="Beta" sum="€0" type="4"/>
 </round>
 <round no="2"><cards type="Flop">S3 H4 D5</cards></round>
 <round no="3"><cards type="Turn">C6</cards></round>
 <round no="4"><cards type="River">D7</cards></round>
</game></session>"""


@pytest.mark.parametrize("both_cashout", [False, True], ids=["mixed", "both"])
def test_cashout_statistics_persist_without_inventing_pot_awards(tmp_path, both_cashout):
    tree = ET.parse(ROOT / "HUD_config.xml.example")
    for parent in list(tree.getroot().iter()):
        for database in parent.findall("database"):
            parent.remove(database)
    ET.SubElement(
        next(tree.getroot().iter("supported_databases")),
        "database",
        db_server="sqlite",
        db_name="probe.db3",
        db_path=str(tmp_path),
        default="True",
    )
    for site in tree.getroot().iter("site"):
        site.set("enabled", "True" if site.get("site_name") == "iPoker" else "False")
        if site.get("site_name") == "iPoker":
            site.set("screen_name", "Alpha")
            site.set("HH_path", str(tmp_path))
    config_path = tmp_path / "config.xml"
    tree.write(config_path, encoding="utf-8", xml_declaration=True)
    extra = 'cashout="1" rakeamount="€0.01"' if both_cashout else 'rakeamount="€0.01"'
    (tmp_path / "session.xml").write_text(HEADER + GAME.replace("REND", extra), encoding="utf-8")

    config = Config(file=str(config_path))
    db = Database(config)
    try:
        db.recreate_tables()
        importer = Importer(None, {"threads": 1}, config, sql=db.sql)
        importer.database = db
        importer.setCallHud(False)
        importer.setMode("bulk")
        assert importer.addBulkImportImportFileOrDir(str(tmp_path / "session.xml"), site="iPoker")
        importer.runImport()
        db.connection.commit()
        cursor = db.connection.cursor()
        cursor.execute("SELECT finalPot FROM Hands")
        assert cursor.fetchall() == [(4,)]
        cursor.execute(
            "SELECT p.name, hp.winnings, hp.rake, hp.committed, hp.totalProfit FROM HandsPlayers hp "
            "JOIN Players p ON p.id=hp.playerId ORDER BY p.name"
        )
        rows = cursor.fetchall()
        assert [(name, winnings, committed, profit) for name, winnings, _, committed, profit in rows] == [
            ("Alpha", 2, 2, 0),
            ("Beta", 3, 2, 1),
        ]
        assert all(rake >= 0 for _, _, rake, _, _ in rows)
        assert sum(rake for _, _, rake, _, _ in rows) == 1
        cursor.execute(
            "SELECT p.name, hc.amount, hc.fee FROM HandsCashout hc JOIN Players p ON p.id=hc.playerId ORDER BY p.name"
        )
        cashouts = cursor.fetchall()
        assert cashouts == (
            [("Alpha", Decimal("0.02"), Decimal("0.01")), ("Beta", Decimal("0.03"), None)]
            if both_cashout
            else [("Alpha", Decimal("0.02"), Decimal("0.01"))]
        )
        # Winnings include the insurance payment in this model. Subtracting
        # it leaves only the explicit contested award, if one was reported.
        insurance_cents = {name: int(amount * 100) for name, amount, _ in cashouts}
        assert {name: winnings - insurance_cents.get(name, 0) for name, winnings, *_ in rows} == {
            "Alpha": 0,
            "Beta": 0 if both_cashout else 3,
        }
    finally:
        db.disconnect()
