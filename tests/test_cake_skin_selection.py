"""Room attribution for the Cake network.

Every Cake skin (Everygame, Juicy Stakes, RedStar, Doyles Room, Sun Poker, ...)
shares ``CakeToFpdb`` and its ``site_id = 17``, so ``IdentifySite`` keys them
all on 17 and only the last ``<hhc>`` of the config survives. In the shipped
configuration that survivor is "Sun Poker": every Cake hand was filed under
Sun Poker (site 114), and the Parser Debugger reported a Cake hand as Sun Poker.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from fpdb_3_legacy.IdentifySite import IdentifySite

ROOT = Path(__file__).resolve().parents[1]
SHIPPED_CONFIG = ROOT / "HUD_config.xml"
FREEROLL = ROOT / "regression-test-files" / "tour" / "Cake" / "Flop" / "NLHE-10max-FREE-MTT-201912.txt"


def _config_site(name: str, hh_path: str, *, enabled: bool = False, converter: str = "CakeToFpdb") -> SimpleNamespace:
    return SimpleNamespace(
        site_name=name, network="Cake", HH_path=hh_path, TS_path="", enabled=enabled, converter=converter
    )


def _selector(*sites: SimpleNamespace) -> IdentifySite:
    idsite = object.__new__(IdentifySite)
    idsite.config = SimpleNamespace(
        supported_sites={s.site_name: s for s in sites},
        hhcs={s.site_name: SimpleNamespace(converter=s.converter) for s in sites},
    )
    return idsite


class TestSkinSelection:
    def test_unplaced_file_goes_to_the_network_room_not_the_last_hhc(self, tmp_path: Path) -> None:
        idsite = _selector(
            _config_site("Cake", str(tmp_path / "cake")), _config_site("Sun Poker", str(tmp_path / "sun"))
        )
        survivor = SimpleNamespace(name="Sun Poker")

        chosen = idsite._select_cake_skin_site(str(tmp_path / "elsewhere" / "hand.txt"), survivor)

        assert chosen.name == "Cake"

    def test_file_in_a_skin_folder_is_filed_under_that_skin(self, tmp_path: Path) -> None:
        sun_dir = tmp_path / "SunPoker" / "HandHistory"
        idsite = _selector(_config_site("Cake", str(tmp_path / "cake")), _config_site("Sun Poker", str(sun_dir)))

        chosen = idsite._select_cake_skin_site(str(sun_dir / "hand.txt"), SimpleNamespace(name="Cake"))

        assert chosen.name == "Sun Poker"

    def test_unplaced_file_goes_to_the_enabled_skin(self, tmp_path: Path) -> None:
        idsite = _selector(
            _config_site("Cake", str(tmp_path / "cake")),
            _config_site("Everygame Poker", str(tmp_path / "everygame"), enabled=True),
        )

        chosen = idsite._select_cake_skin_site(
            str(tmp_path / "elsewhere" / "hand.txt"), SimpleNamespace(name="Sun Poker")
        )

        assert chosen.name == "Everygame Poker"

    def test_an_enabled_room_with_another_converter_never_gets_a_cake_file(self, tmp_path: Path) -> None:
        """BetOnline is declared on the Cake network but has its own converter."""
        idsite = _selector(
            _config_site("Cake", str(tmp_path / "cake")),
            _config_site("BetOnline Poker", str(tmp_path / "betonline"), enabled=True, converter="BetOnlineToFpdb"),
        )

        chosen = idsite._select_cake_skin_site(
            str(tmp_path / "elsewhere" / "hand.txt"), SimpleNamespace(name="Sun Poker")
        )

        assert chosen.name == "Cake"

    def test_without_a_cake_room_the_survivor_is_kept(self, tmp_path: Path) -> None:
        idsite = _selector(_config_site("Sun Poker", str(tmp_path / "sun")))

        chosen = idsite._select_cake_skin_site(
            str(tmp_path / "elsewhere" / "hand.txt"), SimpleNamespace(name="Sun Poker")
        )

        assert chosen.name == "Sun Poker"


def test_shipped_config_files_a_cake_hand_under_cake() -> None:
    """End to end through the shipped configuration and a real Cake hand."""
    from fpdb_3_legacy.Configuration import Config

    config = Config(file=str(SHIPPED_CONFIG))
    idsite = IdentifySite(config)

    # The collision itself is unchanged: every Cake skin keys on site_id 17.
    assert idsite.sitelist[17].name == "Sun Poker"

    path = str(FREEROLL)
    idsite.processFile(path)

    assert idsite.filelist[path].site.name == "Cake"
    assert config.get_site_id("Cake") == 17
