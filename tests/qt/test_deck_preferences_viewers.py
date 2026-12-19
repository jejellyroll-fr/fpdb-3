"""Wiring tests for issue #1187 phase 1: the Hand Viewers build their deck
through the shared preference resolver.

Each viewer is constructed with a real Config (copied HUD_config.xml) whose
<general> carries an explicit override, and the deck actually loaded is
asserted. On the unpatched base the viewers ignore the override and load
the built-in defaults, so these tests fail there (red-on-base proof).
"""

from __future__ import annotations

import shutil
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from fpdb_3_legacy import config_xml as cx
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.GuiHandViewer import GuiHandViewer
from fpdb_3_legacy.GuiTourHandViewer import TourHandViewer

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

REPO = Path(__file__).resolve().parents[2]


def _config_with(tmp_path: Path, attrs: dict[str, str]) -> Config:
    """A real Config on a copied HUD_config.xml with <general> attributes set."""
    shutil.copyfile(REPO / "HUD_config.xml", tmp_path / "HUD_config.xml")
    config = Config(file=str(tmp_path / "HUD_config.xml"))
    for node in cx.find_all(config.doc, "general"):
        for name, value in attrs.items():
            cx.set_attr(node, name, value)
    config.save()
    return Config(file=str(tmp_path / "HUD_config.xml"))


def _build(viewer_cls, config: Config):
    with patch("fpdb_3_legacy.Database.Database", return_value=MagicMock()):
        return viewer_cls(config, MagicMock(), None)


class TestHandViewerDeckWiring:
    def test_default_config_keeps_the_builtin_deck(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        from fpdb_3_legacy import deck_preferences

        config = _config_with(tmp_path, {})
        viewer = _build(GuiHandViewer, config)
        assert viewer.deck_instance.deck_type == "simple"
        assert viewer.deck_instance.card_back == "back04"
        # the resolver agrees: no override, no share token -> built-in defaults
        assert deck_preferences.resolve_deck_choice(
            config, deck_preferences.HAND_VIEWER
        ) == deck_preferences.DeckChoice(face="simple", back="back04")

    def test_face_override_reaches_the_loaded_deck(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        config = _config_with(tmp_path, {"hand_viewer_deck_type": "goodall"})
        viewer = _build(GuiHandViewer, config)
        assert viewer.deck_instance.deck_type == "goodall"
        assert viewer.deck_instance.card_back == "back04"  # the back follows its own chain

    def test_back_override_reaches_the_loaded_deck(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        config = _config_with(tmp_path, {"hand_viewer_card_back": "back03"})
        viewer = _build(GuiHandViewer, config)
        assert viewer.deck_instance.deck_type == "simple"
        assert viewer.deck_instance.card_back == "back03"

    def test_share_token_makes_the_viewer_inherit_the_hud_ui_choice(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        config = _config_with(tmp_path, {"deck_share": "hand_viewer.all"})
        params = config.get_hud_ui_parameters()
        viewer = _build(GuiHandViewer, config)
        assert viewer.deck_instance.deck_type == params["deck_type"]
        assert viewer.deck_instance.card_back == params["card_back"]

    def test_unknown_override_falls_back_with_the_inventory(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        # #1183: a stale preference resolves to a complete known deck, never a blank card
        from fpdb_3_legacy import deck_preferences

        config = _config_with(tmp_path, {"hand_viewer_deck_type": "no_such_deck"})
        # the resolver sees the raw preference...
        assert deck_preferences.resolve_deck_choice(config, deck_preferences.HAND_VIEWER).face == "no_such_deck"
        # ...and Deck resolves it against the inventory to the default complete deck
        viewer = _build(GuiHandViewer, config)
        assert viewer.deck_instance.deck_type == "simple"
        assert viewer.deck_instance.card_back == "back04"


class TestTourHandViewerDeckWiring:
    def test_default_config_keeps_the_builtin_deck(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        from fpdb_3_legacy import deck_preferences

        config = _config_with(tmp_path, {})
        viewer = _build(TourHandViewer, config)
        assert viewer.deck_instance.deck_type == "simple"
        assert viewer.deck_instance.card_back == "back04"
        assert deck_preferences.resolve_deck_choice(
            config, deck_preferences.TOUR_HAND_VIEWER
        ) == deck_preferences.DeckChoice(face="simple", back="back04")

    def test_overrides_are_independent_from_the_hand_viewer(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        config = _config_with(tmp_path, {"hand_viewer_deck_type": "goodall", "tour_hand_viewer_card_back": "back03"})
        viewer = _build(TourHandViewer, config)
        assert viewer.deck_instance.deck_type == "simple"  # the hand viewer override does not leak
        assert viewer.deck_instance.card_back == "back03"

    def test_share_token_is_per_screen(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        config = _config_with(tmp_path, {"deck_share": "hand_viewer.all"})
        params = config.get_hud_ui_parameters()
        viewer = _build(TourHandViewer, config)
        assert viewer.deck_instance.deck_type == "simple"  # not flagged: keeps the default
        assert viewer.deck_instance.card_back == "back04"
        flagged = _config_with(tmp_path, {"deck_share": "tour_hand_viewer.all"})
        viewer = _build(TourHandViewer, flagged)
        assert viewer.deck_instance.deck_type == params["deck_type"]
        assert viewer.deck_instance.card_back == params["card_back"]


def test_viewers_reference_the_resolver_module() -> None:
    """Smoke check that both viewers are wired to deck_preferences (#1187)."""
    from fpdb_3_legacy import GuiHandViewer as hand_module
    from fpdb_3_legacy import GuiTourHandViewer as tour_module
    from fpdb_3_legacy import deck_preferences

    assert hand_module.deck_preferences is deck_preferences
    assert tour_module.deck_preferences is deck_preferences
