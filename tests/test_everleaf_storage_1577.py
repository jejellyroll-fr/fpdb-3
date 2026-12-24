"""Native Everleaf import and repeat import against a disposable SQLite database."""

import shutil
from pathlib import Path
from xml.etree.ElementTree import SubElement

import pytest
from defusedxml import ElementTree

from fpdb_3_legacy import Card
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "regression-test-files/cash/Everleaf"


@pytest.fixture
def native_import(tmp_path):
    tree = ElementTree.parse(ROOT / "HUD_config.xml.example")
    for site in tree.getroot().iter("site"):
        site.set("enabled", "True" if site.get("site_name") == "Everleaf" else "False")
        if site.get("site_name") == "Everleaf":
            site.set("HH_path", str(tmp_path))
    SubElement(tree.getroot().find("hhcs"), "hhc", site="Everleaf", converter="EverleafToFpdb")
    config_path = tmp_path / "config.xml"
    tree.write(config_path, encoding="utf-8", xml_declaration=True)
    config = Config(file=str(config_path))
    params = config.get_db_parameters()
    params.update(
        {
            "db-server": "sqlite",
            "db-backend": 4,
            "db-databaseName": str(tmp_path / "everleaf.sqlite3"),
            "db-path": "",
            "db-user": "test",
            "db-password": "test",
        }
    )
    config.get_db_parameters = lambda: params
    db = Database(config)
    db.recreate_tables()
    importer = Importer(None, {"threads": 1}, config, sql=db.sql, parent="CLI_NO_PROGRESS")
    importer.database.close_connection()
    importer.database = db
    importer.setCallHud(False)
    cursor = db.get_cursor()
    snapshots = []
    try:
        for attempt in range(2):
            folder = tmp_path / str(attempt)
            folder.mkdir()
            for name in (
                "Flop/PLO8-10max-USD-0.05-0.10-201003.HU.on.10max.txt",
                "Stud/7-Stud-EUR-0.05-0.10.201108-new-format.txt",
            ):
                target = folder / Path(name).name
                shutil.copyfile(CORPUS / name, target)
                assert importer.addImportFile(str(target), "auto")
            importer.runImport()
            cursor.execute(
                "SELECT h.siteHandNo,g.category FROM Hands h JOIN Gametypes g ON h.gametypeId=g.id "
                "ORDER BY h.siteHandNo"
            )
            games = cursor.fetchall()
            cursor.execute(
                "SELECT p.name,a.street,a.actionType,a.amount FROM HandsActions a "
                "JOIN Hands h ON h.id=a.handId JOIN Players p ON p.id=a.playerId "
                "WHERE h.siteHandNo=295679620 ORDER BY a.actionNo"
            )
            actions = cursor.fetchall()
            cursor.execute(
                "SELECT p.name,hp.winnings,hp.committed,hp.card1,hp.card2,hp.card3,hp.card7 "
                "FROM HandsPlayers hp JOIN Hands h ON h.id=hp.handId JOIN Players p ON p.id=hp.playerId "
                "WHERE h.siteHandNo=295679620 ORDER BY p.name"
            )
            players = cursor.fetchall()
            cursor.execute(
                "SELECT p.name,hp.hiLo,hp.collected FROM HandsPots hp JOIN Hands h ON h.id=hp.handId "
                "JOIN Players p ON p.id=hp.playerId WHERE h.siteHandNo=149107795 ORDER BY hp.hiLo"
            )
            awards = cursor.fetchall()
            snapshots.append((games, actions, players, awards))
    finally:
        importer.close()
        db.disconnect()

    assert snapshots[0] == snapshots[1]
    return snapshots[0]


def test_native_stud_and_split_import_twice(native_import):
    games, actions, players, awards = native_import
    assert len(games) == len({row[0] for row in games}) == 29
    assert dict(games)[295679620] == "studhi"
    assert dict(games)[149107795] == "omahahilo"
    assert actions == [
        ("MOURINHO_", -1, "ante", 1),
        ("EricBlade", -1, "ante", 1),
        ("MOURINHO_", 0, "bets", 5),
        ("EricBlade", 0, "raises", 5),
        ("MOURINHO_", 0, "raises", 5),
        ("EricBlade", 0, "calls", 5),
        ("EricBlade", 1, "bets", 5),
        ("MOURINHO_", 1, "calls", 5),
        ("EricBlade", 2, "checks", 0),
        ("MOURINHO_", 2, "checks", 0),
        ("EricBlade", 3, "checks", 0),
        ("MOURINHO_", 3, "checks", 0),
        ("EricBlade", 4, "checks", 0),
        ("MOURINHO_", 4, "checks", 0),
    ]
    assert players == [
        ("EricBlade", 0, 20, *(Card.encodeCard(c) for c in ("5c", "4d", "Ks", "Js"))),
        ("MOURINHO_", 40, 20, *(Card.encodeCard(c) for c in ("Jc", "Jh", "2d", "5d"))),
    ]
    # The current shared pot projection aggregates this player's awards.
    # Preserve the source total while #1505 tracks side attribution.
    assert sum(row[2] for row in awards if row[0] == "Hero") == 513


@pytest.mark.xfail(strict=True, reason="#1505: shared projection aggregates same-player high and low awards")
def test_native_split_award_sides_in_pots(native_import):
    assert native_import[3] == [("Hero", "h", 257), ("Hero", "l", 256)]
