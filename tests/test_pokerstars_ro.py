"""PokerStars.RO: the Romanian PokerStars client, a room of its own (#990).

A Romanian hand was filed under PokerStars.COM, the default for a history that
names no skin. Enabling a ``PokerStars.COM`` site that has no ``<hhc>`` entry and
no network then left every HUD of it without a converter. The Romanian client is
now a room of its own, ``PokerStars.RO`` (153), on PokerStars' network, so its
files go through the PokerStars converter entry the configuration already has.

Nothing in a Romanian history is known to name the skin, so a hand is filed
there only on provenance: a folder named ``PokerStars.RO``, the folder the user
configured for the room, or a hero mapped to it. Never on its currency or a
plain header.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import defusedxml.minidom
import pytest

from fpdb_3_legacy import hud_room_policy
from fpdb_3_legacy.config_migrations import MIGRATIONS, upgrade_document
from fpdb_3_legacy.config_sites import ConfigSitesMixin
from fpdb_3_legacy.Configuration import CONFIG_VERSION
from fpdb_3_legacy.database_migrations import SITES_ADDED_LATER
from fpdb_3_legacy.PokerStarsToFpdb import (
    POKERSTARS_CONFIGURED_PATH_SKINS,
    POKERSTARS_SKIN_IDS,
    SITE_POKERSTARS_COM,
    SITE_POKERSTARS_RO,
    PokerStars,
)

ROOT = Path(__file__).resolve().parents[1]
RO = "PokerStars.RO"
COM = ("PokerStars.COM", SITE_POKERSTARS_COM)
HAND = (
    "PokerStars Hand #260000000002:  Hold'em No Limit ($0.50/$1.00 USD) - 2026/12/09 15:30:00 EET"
    " [2026/12/09 08:30:00 ET]\n"
    "Table 'Esempio III' 9-max Seat #1 is the button\n"
    "Seat 1: Hero ($10 in chips)\n"
    "*** HOLE CARDS ***\n"
    "Dealt to Hero [As Kc]\n"
)


class _Config:
    def __init__(self, sites: dict[str, SimpleNamespace]) -> None:
        self.supported_sites = sites


def _parser(config: object = None, mappings: dict[str, str] | None = None) -> PokerStars:
    parser = PokerStars.__new__(PokerStars)
    parser.config = config
    parser._hero_mappings = mappings or {}
    return parser


def _site(hh_path: str = "", ts_path: str = "") -> SimpleNamespace:
    return SimpleNamespace(**{"HH_path": hh_path, "TS_path": ts_path})


# ---------------------------------------------------------------------------
# The room's identity
# ---------------------------------------------------------------------------


def test_the_room_has_its_own_site_id() -> None:
    assert POKERSTARS_SKIN_IDS[RO] == SITE_POKERSTARS_RO == 153
    assert list(POKERSTARS_SKIN_IDS.values()).count(153) == 1
    assert POKERSTARS_SKIN_IDS["PokerStars.COM"] == SITE_POKERSTARS_COM == 32


def test_the_room_is_filed_by_its_configured_folder() -> None:
    assert RO in POKERSTARS_CONFIGURED_PATH_SKINS


def test_the_sites_row_reaches_older_databases() -> None:
    assert (153, RO, "PS") in SITES_ADDED_LATER
    assert len({row[0] for row in SITES_ADDED_LATER}) == len(SITES_ADDED_LATER)


def test_the_site_id_has_a_fallback_without_a_database() -> None:
    config = SimpleNamespace(site_ids={})
    config.site_ids = None  # no database: the fallback table answers
    assert ConfigSitesMixin.get_site_id(config, RO) == 153


def test_the_room_policy_is_pokerstars() -> None:
    assert hud_room_policy.network_of(RO) == "pokerstars"
    assert hud_room_policy.capabilities_at(RO) == hud_room_policy.capabilities_at("PokerStars.COM")
    assert not hud_room_policy.capabilities_at(RO).positional_hud


# ---------------------------------------------------------------------------
# What files a hand under the room, and what does not
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "C:\\Users\\alice\\AppData\\Local\\PokerStars.RO\\HandHistory\\Hero\\HH.txt",
        "/home/alice/.wine/drive_c/users/alice/AppData/Local/PokerStars.RO/HandHistory/Hero/HH.txt",
        "D:/backup/pokerstars.ro/TournSummary/Hero/TS.txt",
    ],
)
def test_a_folder_named_pokerstars_ro_files_under_the_room(path: str) -> None:
    assert _parser().detectPokerStarsSkin(HAND, path) == (RO, 153)


@pytest.mark.parametrize(
    "path",
    [
        # A sibling folder sharing the name as a prefix, or only a part of it.
        "C:/Users/alice/AppData/Local/PokerStars.ROOM/HandHistory/HH.txt",
        "C:/Users/alice/AppData/Local/MyPokerStars.RO/HandHistory/HH.txt",
        "C:/Users/alice/AppData/Local/PokerStars.COM/HandHistory/HH.txt",
        "C:/Users/alice/Downloads/HH.txt",
    ],
)
def test_other_folders_are_not_the_room(path: str) -> None:
    assert _parser().detectPokerStarsSkin(HAND, path)[0] != RO


def test_the_configured_folder_files_under_the_room(tmp_path: Path) -> None:
    config = _Config({RO: _site(str(tmp_path / "stars" / "HandHistory"), str(tmp_path / "stars" / "TournSummary"))})
    path = tmp_path / "stars" / "HandHistory" / "Hero" / "HH.txt"

    assert _parser(config).detectPokerStarsSkin(HAND, str(path)) == (RO, 153)


def test_a_plain_hand_elsewhere_stays_pokerstars_com(tmp_path: Path) -> None:
    config = _Config({RO: _site(str(tmp_path / "stars" / "HandHistory"))})

    assert _parser(config).detectPokerStarsSkin(HAND, str(tmp_path / "Downloads" / "HH.txt")) == COM
    assert _parser(None).detectPokerStarsSkin(HAND, None) == COM


def test_a_hero_mapped_to_the_room_is_filed_there(tmp_path: Path) -> None:
    parser = _parser(None, {"hero": RO})

    assert parser.detectPokerStarsSkin(HAND, str(tmp_path / "HH.txt")) == (RO, 153)


# ---------------------------------------------------------------------------
# The configuration
# ---------------------------------------------------------------------------


def _document(xml: str):
    return defusedxml.minidom.parseString(xml)


def test_every_shipped_configuration_declares_the_room() -> None:
    for name in ("HUD_config.xml", "HUD_config.xml.example", "fpdb_3_legacy/HUD_config.xml.example"):
        doc = defusedxml.minidom.parse(str(ROOT / name))
        assert int(doc.getElementsByTagName("general")[0].getAttribute("version")) == CONFIG_VERSION, name
        (site,) = [n for n in doc.getElementsByTagName("site") if n.getAttribute("site_name") == RO]
        assert site.getAttribute("network") == "PokerStars", name
        assert site.getAttribute("enabled") == "False", name
        assert site.getAttribute("HH_path") == site.getAttribute("TS_path") == "", name
        assert {n.getAttribute("ls") for n in site.getElementsByTagName("layout_set")} == {"ps_default"}, name


def test_the_last_migration_reaches_the_current_version() -> None:
    assert MIGRATIONS[-1][1] == CONFIG_VERSION == 106


def test_v105_adds_the_room_without_a_converter_entry_of_its_own() -> None:
    template = defusedxml.minidom.parse(str(ROOT / "HUD_config.xml.example"))
    old = _document("""<FreePokerToolsConfig><general version="104"/>
      <supported_sites>
      <site site_name="PokerStars" HH_path="/my/stars" network="PokerStars"><layout_set ls="custom"/></site>
      </supported_sites>
      <layout_sets><ls name="custom"/></layout_sets>
      <hhcs><hhc site="PokerStars" converter="PokerStarsToFpdb" summaryImporter="PokerStarsSummary"/></hhcs>
      </FreePokerToolsConfig>""")

    updated = upgrade_document(old, template, CONFIG_VERSION)

    sites = {n.getAttribute("site_name"): n for n in updated.getElementsByTagName("site")}
    assert RO in sites
    assert sites[RO].getAttribute("network") == "PokerStars"
    assert sites["PokerStars"].getAttribute("HH_path") == "/my/stars"
    hhcs = {n.getAttribute("site"): n.getAttribute("converter") for n in updated.getElementsByTagName("hhc")}
    assert hhcs == {"PokerStars": "PokerStarsToFpdb", "ChipZen": "ChipZenToFpdb"}
    assert upgrade_document(updated, template, CONFIG_VERSION).toxml() == updated.toxml()


def test_v105_keeps_a_room_entry_the_user_wrote() -> None:
    template = defusedxml.minidom.parse(str(ROOT / "HUD_config.xml.example"))
    old = _document("""<FreePokerToolsConfig><general version="104"/>
      <supported_sites><site site_name="PokerStars.RO" enabled="True" HH_path="/my/ro">
      <layout_set ls="custom"/></site></supported_sites>
      <layout_sets><ls name="custom"/></layout_sets>
      <hhcs/>
      </FreePokerToolsConfig>""")

    updated = upgrade_document(old, template, CONFIG_VERSION)

    (site,) = [n for n in updated.getElementsByTagName("site") if n.getAttribute("site_name") == RO]
    assert site.getAttribute("HH_path") == "/my/ro"
    assert site.getAttribute("enabled") == "True"


def test_the_room_finds_the_pokerstars_converter_through_its_network() -> None:
    # The traceback of #990: KeyError 'PokerStars.COM' from getSiteHhc, for an
    # enabled room with neither an <hhc> of its own nor a network.
    hhc = SimpleNamespace(converter="PokerStarsToFpdb")
    config = SimpleNamespace(
        hhcs={"PokerStars": hhc},
        supported_sites={
            "PokerStars": SimpleNamespace(network="PokerStars"),
            RO: SimpleNamespace(network="PokerStars"),
        },
    )

    assert ConfigSitesMixin.get_site_hhc(config, RO) is hhc


def test_a_site_with_no_converter_still_gets_a_table_number_expression() -> None:
    # The same traceback, one level up: a missing converter must not abort the
    # creation of a tournament HUD. The generic expression matches PokerStars'
    # "Tournament <id> Table <n>" window title.
    import re

    from fpdb_3_legacy.HandHistoryConverter import getTableNoRe

    config = SimpleNamespace(hhcs={}, supported_sites={"PokerStars.COM": SimpleNamespace(network="Unknown")})

    expression = getTableNoRe(config, "PokerStars.COM", tournament="4053509860")

    title = "$0.50 NL Hold'em [Turbo] - 200/400 ante 25 - Tournament 4053509860 Table 1"
    assert re.search(expression, title).group(1) == "1"


@pytest.mark.parametrize("network", ["Unknown", "", None])
def test_a_regional_pokerstars_site_without_a_network_goes_through_pokerstars(network: str | None) -> None:
    # The configuration of #990: PokerStars.COM enabled, no <hhc>, no network.
    hhc = SimpleNamespace(converter="PokerStarsToFpdb")
    config = SimpleNamespace(
        hhcs={"PokerStars": hhc},
        supported_sites={
            "PokerStars": SimpleNamespace(network="PokerStars"),
            "PokerStars.COM": SimpleNamespace(network=network),
        },
    )

    assert ConfigSitesMixin.get_site_hhc(config, "PokerStars.COM") is hhc


def test_a_site_that_is_not_pokerstars_still_gets_no_converter() -> None:
    config = SimpleNamespace(
        hhcs={"PokerStars": SimpleNamespace(converter="PokerStarsToFpdb")},
        supported_sites={"Other.COM": SimpleNamespace(network="Unknown")},
    )

    assert ConfigSitesMixin.get_site_hhc(config, "Other.COM") is None


def test_the_hud_and_its_read_worker_resolve_the_same_pokerstars_sites() -> None:
    # The GUI side and the worker each keep a list: a room in one only leaves
    # the worker without a hero id for it, and HUD creation raises KeyError on
    # that site's id while the generic PokerStars site is the one enabled.
    from fpdb_3_legacy.hud_main_huds import HudMainHudsMixin
    from fpdb_3_legacy.hud_read_service import HudReadService

    gui = HudMainHudsMixin._get_db_site_aliases(SimpleNamespace(), "PokerStars")
    worker = HudReadService._site_aliases("PokerStars")

    assert RO in gui
    assert set(gui) == set(worker)
