"""The shipped configuration exposes existing offline room converters."""

import sqlite3
from collections import Counter
from pathlib import Path

import defusedxml.minidom
import pytest

from fpdb_3_legacy.config_migrations import upgrade_document
from fpdb_3_legacy.Configuration import CONFIG_VERSION
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.IdentifySite import IdentifySite
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.parser_debug import debug_parse_file
from tests.test_phenom_converter import make_legacy_config

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "HUD_config.xml.example"
CASES = (
    ("Entraction", ROOT / "regression-test-files/unsupported-sites/entraction/Table_35125878.txt", 6),
    ("Microgaming", ROOT / "regression-test-files/unsupported-sites/microgaming/GameHistory.dat", 29),
)


@pytest.mark.parametrize(
    "filename", ("HUD_config.xml", "HUD_config.xml.example", "fpdb_3_legacy/HUD_config.xml.example")
)
def test_shipped_room_registrations_are_unique(filename):
    document = defusedxml.minidom.parse(str(ROOT / filename))
    for tag, key in (("site", "site_name"), ("hhc", "site")):
        counts = Counter(node.getAttribute(key) for node in document.getElementsByTagName(tag))
        assert not {name: count for name, count in counts.items() if count > 1}


@pytest.mark.parametrize(
    ("folder", "converter"),
    [
        ("Absolute", "Absolute"),
        ("Boss", "Boss"),
        ("Enet", "Enet"),
        ("Everest", "Everest"),
        ("Everleaf", "Everleaf"),
        ("FTP", "Fulltilt"),
        ("OnGame", "OnGame"),
        ("PKR", "Pkr"),
    ],
)
def test_historical_room_is_detected_and_parses(tmp_path, folder, converter):
    source = next(
        p
        for p in sorted((ROOT / "regression-test-files" / "cash" / folder).rglob("*"))
        if p.is_file() and p.suffix.lower() in (".txt", ".xml", ".dat")
    )
    config = make_legacy_config(tmp_path)
    identifier = IdentifySite(config)
    identifier.processFile(str(source))
    assert identifier.get_fobj(str(source)).site.filter_name == converter
    assert debug_parse_file(source, config, trace_lines=False).counts()["ok"] > 0


@pytest.mark.parametrize(("room", "source", "count"), CASES)
def test_offline_room_detects_and_imports(tmp_path, room, source, count):
    config = make_legacy_config(tmp_path)
    assert not config.supported_sites[room].enabled
    identifier = IdentifySite(config)
    identifier.processFile(str(source))
    assert identifier.get_fobj(str(source)).site.filter_name == room
    report = debug_parse_file(source, config, trace_lines=False)
    assert report.counts()["ok"] == count
    assert report.verdict == "ok"

    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.setMode("bulk")
        assert importer.addImportFile(str(source), "auto")
        assert importer.runImport()[:5] == (count, 0, 0, 0, 0)
    finally:
        importer.close()
    with sqlite3.connect(tmp_path / "test.sqlite3") as connection:
        assert connection.execute("SELECT COUNT(*) FROM Hands").fetchone() == (count,)


def test_upgrade_adds_missing_rooms_and_preserves_existing_settings():
    template = defusedxml.minidom.parse(str(TEMPLATE))
    old = defusedxml.minidom.parseString(template.toxml())
    old.getElementsByTagName("general")[0].setAttribute("version", "109")
    for tag, key in (("site", "site_name"), ("hhc", "site")):
        for node in list(old.getElementsByTagName(tag)):
            if node.getAttribute(key) == "Microgaming" or (tag == "hhc" and node.getAttribute(key) == "Entraction"):
                node.parentNode.removeChild(node)
    entraction = next(n for n in old.getElementsByTagName("site") if n.getAttribute("site_name") == "Entraction")
    entraction.setAttribute("HH_path", "custom-path")
    upgraded = upgrade_document(old, template, CONFIG_VERSION)
    sites = {n.getAttribute("site_name"): n for n in upgraded.getElementsByTagName("site")}
    hhcs = {n.getAttribute("site"): n.getAttribute("converter") for n in upgraded.getElementsByTagName("hhc")}
    assert sites["Entraction"].getAttribute("HH_path") == "custom-path"
    assert sites["Microgaming"].getAttribute("enabled") == "False"
    assert hhcs["Entraction"] == "EntractionToFpdb"
    assert hhcs["Microgaming"] == "MicrogamingToFpdb"
    assert upgrade_document(upgraded, template, CONFIG_VERSION).toxml() == upgraded.toxml()
