from pathlib import Path

import defusedxml.minidom
import pytest

from fpdb_3_legacy.config_migrations import upgrade_document
from fpdb_3_legacy.Configuration import CONFIG_VERSION


def test_site_is_registered_in_new_and_existing_databases(fresh_db, legacy_config):
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT name, code FROM Sites WHERE id=155")
        assert cursor.fetchall() == [("PokerMavens", "PM")]
        assert legacy_config.get_site_id("PokerMavens") == 155
        cursor.execute("DELETE FROM Sites WHERE id=155")
        fresh_db.commit()
        fresh_db.ensure_sites_rows()
        cursor.execute("SELECT name, code FROM Sites WHERE id=155")
        assert cursor.fetchall() == [("PokerMavens", "PM")]
    finally:
        cursor.close()


def test_existing_config_adds_disabled_offline_site():
    template_path = Path(__file__).resolve().parents[1] / "HUD_config.xml.example"
    template = defusedxml.minidom.parse(str(template_path))
    old = defusedxml.minidom.parse(str(template_path))
    old.getElementsByTagName("general")[0].setAttribute("version", "108")
    section = old.getElementsByTagName("supported_sites")[0]
    for node in list(section.getElementsByTagName("site")):
        if node.getAttribute("site_name") == "PokerMavens":
            section.removeChild(node)
    upgraded = upgrade_document(old, template, CONFIG_VERSION)
    sites = [node for node in upgraded.getElementsByTagName("site") if node.getAttribute("site_name") == "PokerMavens"]
    assert len(sites) == 1 and sites[0].getAttribute("enabled") == "False"


def test_existing_site_id_collision_is_reported_without_reassignment(fresh_db):
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("UPDATE Sites SET name='Custom site' WHERE id=155")
        fresh_db.commit()
        with pytest.raises(ValueError, match="already assigned"):
            fresh_db.ensure_sites_rows()
        cursor.execute("SELECT name FROM Sites WHERE id=155")
        assert cursor.fetchone() == ("Custom site",)
    finally:
        cursor.close()
