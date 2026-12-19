"""Wiring test for #1187 phase 2: the HUD builds its deck through the resolver.

``HudMain._build_deck`` resolves the deck through ``deck_preferences`` —
per-screen override, then the opt-in shared choice, then the ``hud_ui`` node,
which is exactly what the HUD read directly before. On the unpatched base the
method does not exist and the HUD ignored any override, so these tests fail
there (red-on-base proof).
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from fpdb_3_legacy import (
    HUD_main,  # pylint: disable=no-name-in-module  # the .pyw loads lazily through the package __getattr__
)
from fpdb_3_legacy import config_xml as cx
from fpdb_3_legacy.Configuration import Config

pytestmark = pytest.mark.qt

REPO = Path(__file__).resolve().parents[2]


def _config_with(tmp_path: Path, general_attrs: dict[str, str], hud_ui_attrs: dict[str, str]) -> Config:
    """A real Config on a copied HUD_config.xml with the given attributes set."""
    shutil.copyfile(REPO / "HUD_config.xml", tmp_path / "HUD_config.xml")
    config = Config(file=str(tmp_path / "HUD_config.xml"))
    for node in cx.find_all(config.doc, "general"):
        for name, value in general_attrs.items():
            cx.set_attr(node, name, value)
    for node in cx.find_all(config.doc, "hud_ui"):
        for name, value in hud_ui_attrs.items():
            cx.set_attr(node, name, value)
    config.save()
    return Config(file=str(tmp_path / "HUD_config.xml"))


class _LightHud(HUD_main.HudMain):
    """A HudMain with only what _build_deck touches (deliberately no HudMain.__init__)."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.hud_params = config.get_hud_ui_parameters()


class TestHudDeckWiring:
    def test_no_override_keeps_the_hud_ui_choice(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        config = _config_with(tmp_path, {}, {"deck_type": "goodall", "card_back": "back03"})
        deck = _LightHud(config)._build_deck()
        assert deck.deck_type == "goodall"
        assert deck.card_back == "back03"

    def test_a_per_screen_override_wins_over_the_hud_ui_node(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        config = _config_with(
            tmp_path,
            {"hud_deck_type": "white", "hud_card_back": "back04"},
            {"deck_type": "goodall", "card_back": "back03"},
        )
        deck = _LightHud(config)._build_deck()
        assert deck.deck_type == "white"
        assert deck.card_back == "back04"

    def test_the_override_is_per_aspect(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        config = _config_with(
            tmp_path,
            {"hud_deck_type": "white"},
            {"deck_type": "goodall", "card_back": "back03"},
        )
        deck = _LightHud(config)._build_deck()
        assert deck.deck_type == "white"  # the override
        assert deck.card_back == "back03"  # still the hud_ui node
