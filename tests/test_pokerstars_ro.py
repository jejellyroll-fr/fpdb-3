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
    SITE_POKERSTARS_ES,
    SITE_POKERSTARS_FR,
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
    assert MIGRATIONS[-1][1] == CONFIG_VERSION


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
    assert all(hhcs[name] == converter for name, converter in {
        "PokerStars": "PokerStarsToFpdb", "ChipZen": "ChipZenToFpdb", "Phenom": "PhenomToFpdb",
    }.items())
    template_hhcs = {n.getAttribute("site"): n.getAttribute("converter") for n in template.getElementsByTagName("hhc")}
    assert all(template_hhcs.get(name) == converter for name, converter in hhcs.items())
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


# ---------------------------------------------------------------------------
# The reporter's setup: the client's PokerStars.RO folder set as the HH path of
# an enabled PokerStars.COM site, the Romanian room left off (#990)
# ---------------------------------------------------------------------------

SNG_TITLE = "$0.50 NL Hold'em [Turbo] - 200/400 ante 25 - Tournament 4053509860 Table 1"
SITE_IDS = {"PokerStars": None, "PokerStars.COM": 32, RO: 153}


def _room(*, enabled: bool, hh_path: str = "", screen_name: str = "Hero") -> SimpleNamespace:
    return SimpleNamespace(
        enabled=enabled,
        screen_name=screen_name if enabled else "",
        HH_path=hh_path,
        TS_path="",
        network="PokerStars",
    )


class _HudConfig:
    def __init__(self, sites: dict[str, SimpleNamespace]) -> None:
        self.supported_sites = sites

    def get_supported_sites(self) -> list[str]:
        return [name for name, site in self.supported_sites.items() if site.enabled]


class _Database:
    """Sites and players as the HUD reads them: one hero, named Hero."""

    def __init__(self, players: dict[str, int] | None = None) -> None:
        self.players = players or {"Hero": 7}

    def get_site_id(self, site: str) -> list[list[int]]:
        site_id = SITE_IDS.get(site)
        return [[site_id]] if site_id else []

    def get_player_id(self, _config: object, _site: str, name: str) -> int | None:
        return self.players.get(name)


def _client_folder(tmp_path: Path) -> Path:
    return tmp_path / "AppData" / "Local" / "PokerStars.RO" / "HandHistory" / "Hero"


def _reporter_config(tmp_path: Path, *, com_enabled: bool = True, ro_enabled: bool = False) -> _HudConfig:
    return _HudConfig(
        {
            "PokerStars": _room(enabled=False),
            "PokerStars.COM": _room(enabled=com_enabled, hh_path=str(_client_folder(tmp_path))),
            RO: _room(enabled=ro_enabled),
        },
    )


def _hud_view(config: _HudConfig, db_site: str, database: _Database | None = None) -> tuple[str, dict, dict]:
    """What the HUD process makes of a hand stored under ``db_site``: its site and the hero it looks for."""
    from fpdb_3_legacy.hud_main_huds import HudMainHudsMixin
    from fpdb_3_legacy.hud_read_service import HudReadService

    gui = HudMainHudsMixin.__new__(HudMainHudsMixin)
    gui.config = config
    gui.db_connection = database or _Database()
    gui._initialize_hero_data()

    worker = HudReadService.__new__(HudReadService)
    worker.config = config
    worker.database = database or _Database()
    worker._hero_cache = None
    _rows, _players, worker_hero, _ids = worker._hero_data()

    return gui._resolve_hud_config_site(db_site, config.get_supported_sites()), gui.hero, worker_hero


def test_the_client_folder_configured_for_an_enabled_com_site_files_under_com(tmp_path: Path) -> None:
    config = _reporter_config(tmp_path)

    filed = _parser(config).detectPokerStarsSkin(HAND, str(_client_folder(tmp_path) / "HH.txt"))

    assert filed == COM


def test_the_hud_of_the_reporters_setup_finds_its_site_and_hero(tmp_path: Path) -> None:
    # Filed under PokerStars.RO, the hand reached a HUD with no enabled site
    # and no hero for site 153: "HUD creation skipped ... site_enabled=False".
    config = _reporter_config(tmp_path)
    db_site, _site_id = _parser(config).detectPokerStarsSkin(HAND, str(_client_folder(tmp_path) / "HH.txt"))

    hud_site, gui_hero, worker_hero = _hud_view(config, db_site)

    assert hud_site == "PokerStars.COM"
    assert hud_site in config.get_supported_sites()
    assert gui_hero[SITE_POKERSTARS_COM] == worker_hero[SITE_POKERSTARS_COM] == "Hero"


def test_the_client_folder_stays_romanian_once_the_room_is_enabled(tmp_path: Path) -> None:
    config = _reporter_config(tmp_path, ro_enabled=True)

    assert _parser(config).detectPokerStarsSkin(HAND, str(_client_folder(tmp_path) / "HH.txt")) == (RO, 153)


def test_a_disabled_site_does_not_claim_the_client_folder(tmp_path: Path) -> None:
    config = _reporter_config(tmp_path, com_enabled=False)

    assert _parser(config).detectPokerStarsSkin(HAND, str(_client_folder(tmp_path) / "HH.txt")) == (RO, 153)


def test_the_client_folder_configured_for_no_enabled_site_stays_romanian(tmp_path: Path) -> None:
    config = _HudConfig({"PokerStars.COM": _room(enabled=True, hh_path=str(tmp_path / "elsewhere"))})

    assert _parser(config).detectPokerStarsSkin(HAND, str(_client_folder(tmp_path) / "HH.txt")) == (RO, 153)


@pytest.mark.parametrize(
    ("folder", "room"),
    [
        ("PokerStars.FR", ("PokerStars.FR", SITE_POKERSTARS_FR)),
        ("PokerStars.ES", ("PokerStars.ES", SITE_POKERSTARS_ES)),
    ],
)
def test_another_regional_folder_keeps_its_room_under_an_enabled_com_site(
    tmp_path: Path,
    folder: str,
    room: tuple[str, int],
) -> None:
    # Only the Romanian folder gives way: the other regional rooms have filed
    # their folder's hands all along, and moving the new ones would split a
    # player's history between two sites.
    client = tmp_path / "AppData" / "Local" / folder / "HandHistory" / "Hero"
    config = _HudConfig({"PokerStars.COM": _room(enabled=True, hh_path=str(client))})

    assert _parser(config).detectPokerStarsSkin(HAND, str(client / "HH.txt")) == room


def test_the_room_configured_for_its_own_folder_keeps_it(tmp_path: Path) -> None:
    # Both rooms point at the client's folder: the one configured as the room
    # of that folder is asked first, as for every room filed by its folder.
    folder = str(_client_folder(tmp_path))
    config = _HudConfig(
        {"PokerStars.COM": _room(enabled=True, hh_path=folder), RO: _room(enabled=True, hh_path=folder)},
    )

    assert _parser(config).detectPokerStarsSkin(HAND, str(_client_folder(tmp_path) / "HH.txt")) == (RO, 153)


def test_an_enabled_regional_site_keeps_its_own_screen_name_before_the_generic_one() -> None:
    # PokerStars.COM written before a generic PokerStars site still holding a
    # placeholder: the generic site's list of regional rooms used to overwrite
    # COM's hero, and every HUD bailed out with "hero not among players".
    config = _HudConfig(
        {
            "PokerStars.COM": _room(enabled=True, screen_name="Hero"),
            "PokerStars": _room(enabled=True, screen_name="YOUR SCREEN NAME HERE"),
        },
    )

    _hud_site, gui_hero, worker_hero = _hud_view(config, "PokerStars.COM")

    assert gui_hero[SITE_POKERSTARS_COM] == worker_hero[SITE_POKERSTARS_COM] == "Hero"
    assert gui_hero[SITE_POKERSTARS_RO] == worker_hero[SITE_POKERSTARS_RO] == "YOUR SCREEN NAME HERE"


def _title_config(sites: dict[str, SimpleNamespace], hhcs: dict[str, SimpleNamespace]) -> SimpleNamespace:
    config = SimpleNamespace(hhcs=hhcs, supported_sites=sites)
    config.get_site_hhc = lambda site: ConfigSitesMixin.get_site_hhc(config, site)
    return config


@pytest.mark.parametrize("site", ["PokerStars.COM", RO, "PokerStars"])
def test_the_reporters_sng_window_is_found_through_the_pokerstars_converter(site: str) -> None:
    # The title is the one in the report's screenshot. The window search is a
    # regular expression, matched with re.search as the Windows detector does.
    import re

    from fpdb_3_legacy.HandHistoryConverter import getTableNoRe, getTableTitleRe

    config = _title_config(
        {"PokerStars": SimpleNamespace(network="PokerStars"), site: _room(enabled=True)},
        {"PokerStars": SimpleNamespace(converter="PokerStarsToFpdb")},
    )

    search = getTableTitleRe(config, site, "tour", tournament=4053509860, table_number=1, tourney_name=None)

    assert search == "4053509860 (Table|Tisch|Tavolo) 1"
    assert re.search(search, SNG_TITLE, re.IGNORECASE)
    assert re.search(getTableNoRe(config, site, tournament=4053509860), SNG_TITLE).group(1) == "1"


def test_a_tournament_window_without_a_converter_is_searched_by_its_ids() -> None:
    # With no converter the search used to be the game type itself, "tour":
    # it matched any tournament window, another table's or another room's.
    import re

    from fpdb_3_legacy.HandHistoryConverter import getTableTitleRe

    config = _title_config({"Other.COM": SimpleNamespace(network="Unknown")}, {})

    search = getTableTitleRe(config, "Other.COM", "tour", tournament=4053509860, table_number=1, tourney_name=None)

    assert re.search(search, SNG_TITLE, re.IGNORECASE)
    for other in (
        SNG_TITLE.replace("Table 1", "Table 2"),
        SNG_TITLE.replace("Table 1", "Table 10"),
        SNG_TITLE.replace("4053509860", "4053509861"),
    ):
        assert not re.search(search, other, re.IGNORECASE), other


def test_the_generic_tournament_expression_compiles() -> None:
    # It read ".+\\Table", an invalid escape: every room that has no expression
    # of its own (Bovada, Boss, Microgaming, ...) never found a tournament window.
    import re

    from fpdb_3_legacy.HandHistoryConverter import HandHistoryConverter

    search = HandHistoryConverter.getTableTitleRe("tour", tournament=4053509860, table_number=1)

    assert re.compile(search).search(SNG_TITLE)
    assert not re.search(search, SNG_TITLE.replace("Table 1", "Table 12"))
