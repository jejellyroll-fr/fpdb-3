"""ChipZen's JSONL converter participates in the normal site/import setup."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import defusedxml.minidom
import pytest

from fpdb_3_legacy.config_migrations import upgrade_document
from fpdb_3_legacy.config_sites import ConfigSitesMixin
from fpdb_3_legacy.Configuration import CONFIG_VERSION, Config
from fpdb_3_legacy.IdentifySite import IdentifySite

ROOT = Path(__file__).resolve().parents[1]
SITE = "ChipZen"
SITE_ID = 141


@pytest.fixture
def database(tmp_path: Path) -> Any:
    from fpdb_3_legacy.Database import Database
    from tests.helpers import analytics_golden as golden

    db = Database(golden.build_config(tmp_path))
    db.recreate_tables()
    yield db
    db.disconnect()


def test_new_and_existing_databases_have_the_chipzen_site(database: Any) -> None:
    cursor = database.get_cursor()
    cursor.execute("SELECT id, name, code FROM Sites WHERE id = ?", (SITE_ID,))
    assert cursor.fetchall() == [(SITE_ID, SITE, "CZ")]

    cursor.execute("DELETE FROM Sites WHERE id = ?", (SITE_ID,))
    database.commit()
    database.ensure_sites_rows()

    cursor.execute("SELECT id, name, code FROM Sites WHERE id = ?", (SITE_ID,))
    assert cursor.fetchall() == [(SITE_ID, SITE, "CZ")]


def test_configuration_template_registers_chipzen_and_finds_its_site_id(tmp_path: Path) -> None:
    config_path = tmp_path / "HUD_config.xml"
    shutil.copyfile(ROOT / "HUD_config.xml.example", config_path)
    config = Config(file=str(config_path))

    assert config.get_site_id(SITE) == SITE_ID
    assert config.hhcs[SITE].converter == "ChipZenToFpdb"


def test_old_configuration_upgrade_adds_chipzen_without_replacing_custom_entries() -> None:
    template = defusedxml.minidom.parse(str(ROOT / "HUD_config.xml.example"))
    old = defusedxml.minidom.parse(str(ROOT / "HUD_config.xml.example"))
    old.getElementsByTagName("general")[0].setAttribute("version", "105")
    for section_name, tag, attr in (
        ("supported_sites", "site", "site_name"),
        ("hhcs", "hhc", "site"),
    ):
        section = old.getElementsByTagName(section_name)[0]
        for node in list(section.getElementsByTagName(tag)):
            if node.getAttribute(attr) == SITE:
                section.removeChild(node)

    upgraded = upgrade_document(old, template, CONFIG_VERSION)
    sites = [node for node in upgraded.getElementsByTagName("site") if node.getAttribute("site_name") == SITE]
    converters = [node for node in upgraded.getElementsByTagName("hhc") if node.getAttribute("site") == SITE]

    assert len(sites) == 1
    assert len(converters) == 1
    assert converters[0].getAttribute("converter") == "ChipZenToFpdb"


def test_normalized_chipzen_file_is_identified_by_its_schema_marker(tmp_path: Path) -> None:
    config_path = tmp_path / "HUD_config.xml"
    shutil.copyfile(ROOT / "HUD_config.xml.example", config_path)
    identifier = IdentifySite(Config(file=str(config_path)))
    hand_path = tmp_path / "sample.chipzen.jsonl"
    hand_path.write_text('{"schema":"fpdb-chipzen-hand/v1"}\n', encoding="utf-8")

    identifier.processFile(str(hand_path))
    found = identifier.get_fobj(str(hand_path))

    assert found
    assert found.site.name == SITE
    assert found.site.filter_name == "ChipZen"
    assert found.ftype == "hh"


def test_configuration_site_id_fallback_works_without_a_database() -> None:
    holder = ConfigSitesMixin.__new__(ConfigSitesMixin)
    holder.site_ids = {}

    assert holder.get_site_id(SITE) == SITE_ID
