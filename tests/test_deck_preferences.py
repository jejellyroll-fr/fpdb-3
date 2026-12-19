"""Tests for issue #1187 phase 1: deck preference precedence (read path).

The resolver in fpdb_3_legacy/deck_preferences.py picks the raw face/back
names for a screen through three levels — per-screen override, opt-in
shared choice (the hud_ui node), current behaviour — independently for
the face and the back. These tests pin the whole matrix, the robustness
of the parsing, the public Config getters, and the restart round-trip of
the read path. Validity/fallback stays with Deck (#1183) and is out of
scope here.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from fpdb_3_legacy import Deck, deck_preferences
from fpdb_3_legacy import config_xml as cx
from fpdb_3_legacy.Configuration import Config

REPO = Path(__file__).resolve().parents[1]


def _real_config(tmp_path: Path, general_attrs: dict[str, str]) -> Config:
    """A real Config on a copied HUD_config.xml with <general> attributes set."""
    shutil.copyfile(REPO / "HUD_config.xml", tmp_path / "HUD_config.xml")
    config = Config(file=str(tmp_path / "HUD_config.xml"))
    for node in cx.find_all(config.doc, "general"):
        for name, value in general_attrs.items():
            cx.set_attr(node, name, value)
    config.save()
    return Config(file=str(tmp_path / "HUD_config.xml"))


def _config(general: dict[str, Any] | None = None, hud_ui: dict[str, Any] | None = None) -> SimpleNamespace:
    """A duck-typed config: a general mapping plus a hud_ui parameter getter."""
    return SimpleNamespace(
        general=general or {},
        get_hud_ui_parameters=lambda: dict(hud_ui or {}),
    )


class TestDefaultsMatchDeck:
    def test_builtin_defaults_mirror_deck_constants(self) -> None:
        # deck_preferences stays Qt-free, so the constants live in both
        # places; this test pins that they never drift apart.
        assert deck_preferences.DEFAULT_FACE == Deck.DEFAULT_DECK_TYPE
        assert deck_preferences.DEFAULT_BACK == Deck.DEFAULT_CARD_BACK


class TestCurrentBehaviourIsPreserved:
    """Level 3: with no override and no sharing token, nothing changes."""

    def test_viewers_keep_the_builtin_defaults(self) -> None:
        config = _config(hud_ui={"deck_type": "colour", "card_back": "back07"})
        for screen in (deck_preferences.HAND_VIEWER, deck_preferences.TOUR_HAND_VIEWER):
            choice = deck_preferences.resolve_deck_choice(config, screen)
            assert choice == deck_preferences.DeckChoice(face="simple", back="back04")

    def test_replayer_faces_follow_hud_ui_but_back_keeps_the_default(self) -> None:
        config = _config(hud_ui={"deck_type": "colour", "card_back": "back07"})
        choice = deck_preferences.resolve_deck_choice(config, deck_preferences.REPLAYER)
        assert choice.face == "colour"  # existing behaviour: faces read the shared node
        assert choice.back == "back04"  # the back is not shared today

    def test_hud_reads_the_hud_ui_node_for_both_aspects(self) -> None:
        config = _config(hud_ui={"deck_type": "colour", "card_back": "back07"})
        choice = deck_preferences.resolve_deck_choice(config, deck_preferences.HUD)
        assert choice == deck_preferences.DeckChoice(face="colour", back="back07")

    def test_missing_hud_ui_falls_back_to_the_builtin_defaults(self) -> None:
        config = _config(hud_ui={})
        assert deck_preferences.resolve_deck_choice(config, deck_preferences.HUD) == deck_preferences.DeckChoice(
            face="simple", back="back04"
        )
        assert deck_preferences.resolve_deck_choice(config, deck_preferences.REPLAYER).face == "simple"

    def test_mock_like_configs_resolve_to_defaults_instead_of_crashing(self) -> None:
        # Viewers are constructed with MagicMock configs in existing tests;
        # the resolver must degrade to defaults, not raise.
        from unittest.mock import MagicMock

        choice = deck_preferences.resolve_deck_choice(MagicMock(), deck_preferences.HAND_VIEWER)
        assert choice == deck_preferences.DeckChoice(face="simple", back="back04")


class TestOverrideWins:
    def test_face_override_beats_shared_and_default(self) -> None:
        config = _config(
            general={"hand_viewer_deck_type": "goodall"},
            hud_ui={"deck_type": "colour", "card_back": "back07"},
        )
        choice = deck_preferences.resolve_deck_choice(config, deck_preferences.HAND_VIEWER)
        assert choice.face == "goodall"
        assert choice.back == "back04"  # the back follows its own chain, untouched

    def test_back_override_is_independent_from_the_face(self) -> None:
        config = _config(general={"hand_viewer_card_back": "back07"})
        choice = deck_preferences.resolve_deck_choice(config, deck_preferences.HAND_VIEWER)
        assert choice == deck_preferences.DeckChoice(face="simple", back="back07")

    def test_override_beats_an_active_share_token(self) -> None:
        config = _config(
            general={"hand_viewer_deck_type": "goodall", "deck_share": "hand_viewer.all"},
            hud_ui={"deck_type": "colour", "card_back": "back07"},
        )
        choice = deck_preferences.resolve_deck_choice(config, deck_preferences.HAND_VIEWER)
        assert choice.face == "goodall"  # level 1 beats level 2
        assert choice.back == "back07"  # the share token still applies to the back

    def test_override_applies_per_screen_only(self) -> None:
        config = _config(general={"hand_viewer_deck_type": "goodall"})
        assert deck_preferences.resolve_deck_choice(config, deck_preferences.HAND_VIEWER).face == "goodall"
        assert deck_preferences.resolve_deck_choice(config, deck_preferences.TOUR_HAND_VIEWER).face == "simple"
        assert deck_preferences.resolve_deck_choice(config, deck_preferences.REPLAYER).face == "simple"

    def test_hud_override_beats_the_hud_ui_node(self) -> None:
        config = _config(
            general={"hud_deck_type": "goodall", "hud_card_back": "back07"},
            hud_ui={"deck_type": "colour", "card_back": "back04"},
        )
        choice = deck_preferences.resolve_deck_choice(config, deck_preferences.HUD)
        assert choice == deck_preferences.DeckChoice(face="goodall", back="back07")


class TestOptInSharing:
    def test_viewers_inherit_the_shared_choice_only_when_flagged(self) -> None:
        hud_ui = {"deck_type": "colour", "card_back": "back07"}
        plain = _config(hud_ui=hud_ui)
        assert deck_preferences.resolve_deck_choice(plain, deck_preferences.HAND_VIEWER).face == "simple"
        shared = _config(general={"deck_share": "hand_viewer.all"}, hud_ui=hud_ui)
        choice = deck_preferences.resolve_deck_choice(shared, deck_preferences.HAND_VIEWER)
        assert choice == deck_preferences.DeckChoice(face="colour", back="back07")

    def test_share_tokens_are_per_screen_and_per_aspect(self) -> None:
        hud_ui = {"deck_type": "colour", "card_back": "back07"}
        faces_only = _config(general={"deck_share": "hand_viewer.face"}, hud_ui=hud_ui)
        choice = deck_preferences.resolve_deck_choice(faces_only, deck_preferences.HAND_VIEWER)
        assert choice == deck_preferences.DeckChoice(face="colour", back="back04")
        other_screen = _config(general={"deck_share": "tour_hand_viewer.all"}, hud_ui=hud_ui)
        assert deck_preferences.resolve_deck_choice(other_screen, deck_preferences.HAND_VIEWER).face == "simple"

    def test_replayer_back_can_opt_into_the_shared_back(self) -> None:
        hud_ui = {"deck_type": "colour", "card_back": "back07"}
        config = _config(general={"deck_share": "replayer.back"}, hud_ui=hud_ui)
        choice = deck_preferences.resolve_deck_choice(config, deck_preferences.REPLAYER)
        assert choice == deck_preferences.DeckChoice(face="colour", back="back07")

    def test_share_with_no_shared_value_keeps_the_current_behaviour(self) -> None:
        config = _config(general={"deck_share": "hand_viewer.all"}, hud_ui={})
        choice = deck_preferences.resolve_deck_choice(config, deck_preferences.HAND_VIEWER)
        assert choice == deck_preferences.DeckChoice(face="simple", back="back04")


class TestParsingRobustness:
    def test_garbage_values_are_treated_as_absent(self) -> None:
        config = _config(
            general={"hand_viewer_deck_type": "   ", "hand_viewer_card_back": 42, "deck_share": 17},
            hud_ui={"deck_type": None, "card_back": ""},
        )
        choice = deck_preferences.resolve_deck_choice(config, deck_preferences.HAND_VIEWER)
        assert choice == deck_preferences.DeckChoice(face="simple", back="back04")

    def test_share_tokens_tolerate_whitespace_and_empty_entries(self) -> None:
        assert deck_preferences.parse_share(" hand_viewer.all , ,replayer.back ") == frozenset(
            {"hand_viewer.all", "replayer.back"}
        )
        assert deck_preferences.parse_share(None) == frozenset()
        assert deck_preferences.parse_share(42) == frozenset()

    def test_unknown_screen_raises(self) -> None:
        with pytest.raises(ValueError):
            deck_preferences.resolve_deck_choice(_config(), "nonexistent")
        with pytest.raises(ValueError):
            deck_preferences.parse_override({}, "nonexistent")

    def test_deck_kwargs_carries_the_resolved_choice_and_size(self) -> None:
        config = _config(general={"hand_viewer_deck_type": "goodall"})
        kwargs = deck_preferences.deck_kwargs(config, deck_preferences.HAND_VIEWER, 30, 42)
        assert kwargs == {"deck_type": "goodall", "card_back": "back04", "width": 30, "height": 42}


class TestPublicConfigGetters:
    def test_getters_read_the_general_attributes(self, tmp_path: Path) -> None:
        config = _real_config(
            tmp_path, {"deck_share": "hand_viewer.all, replayer.back", "hand_viewer_deck_type": "goodall"}
        )
        assert config.get_deck_share() == frozenset({"hand_viewer.all", "replayer.back"})
        assert config.get_deck_override(deck_preferences.HAND_VIEWER) == ("goodall", None)
        assert config.get_deck_override(deck_preferences.REPLAYER) == (None, None)

    def test_getters_default_to_empty(self, tmp_path: Path) -> None:
        config = _real_config(tmp_path, {})
        assert config.get_deck_share() == frozenset()
        assert config.get_deck_override(deck_preferences.HAND_VIEWER) == (None, None)

    def test_get_override_rejects_an_unknown_screen(self, tmp_path: Path) -> None:
        config = _real_config(tmp_path, {})
        with pytest.raises(ValueError):
            config.get_deck_override("nonexistent")

    def test_read_path_survives_a_restart(self, tmp_path: Path) -> None:
        """Write the attributes, reload the file, resolve: same choice (#1187)."""
        config = _real_config(
            tmp_path,
            {
                "hand_viewer_deck_type": "goodall",
                "hand_viewer_card_back": "back07",
                "deck_share": "tour_hand_viewer.all",
            },
        )
        params = config.get_hud_ui_parameters()
        choice = deck_preferences.resolve_deck_choice(config, deck_preferences.HAND_VIEWER)
        assert choice == deck_preferences.DeckChoice(face="goodall", back="back07")
        tour = deck_preferences.resolve_deck_choice(config, deck_preferences.TOUR_HAND_VIEWER)
        assert tour.face == params["deck_type"]  # inherited the shared face from the reloaded file
        assert tour.back == params["card_back"]  # and the shared back


def _set_hud_ui(config: Config, **attrs: str) -> None:
    """Set attributes on the ``hud_ui`` node of a real Config and save."""
    for node in cx.find_all(config.doc, "hud_ui"):
        for name, value in attrs.items():
            cx.set_attr(node, name, value)
    config.save()


class TestPhase2Setters:
    """The write path added in #1187 phase 2: pickers persist through Config.

    Each setter writes the ``<general>`` attributes, saves, and the
    reloaded file must resolve to the same choice through the public
    getters and the resolver.
    """

    def test_set_deck_share_round_trip(self, tmp_path: Path) -> None:
        config = _real_config(tmp_path, {})
        config.set_deck_share({"hand_viewer.all", "replayer.back"})
        reloaded = Config(file=str(tmp_path / "HUD_config.xml"))
        assert reloaded.get_deck_share() == frozenset({"hand_viewer.all", "replayer.back"})

    def test_set_deck_share_empty_clears_the_attribute(self, tmp_path: Path) -> None:
        config = _real_config(tmp_path, {"deck_share": "hand_viewer.all"})
        config.set_deck_share(set())
        reloaded = Config(file=str(tmp_path / "HUD_config.xml"))
        assert reloaded.get_deck_share() == frozenset()
        for node in cx.find_all(reloaded.doc, "general"):
            assert not cx.has_attr(node, "deck_share")

    def test_set_deck_override_round_trip(self, tmp_path: Path) -> None:
        config = _real_config(tmp_path, {})
        config.set_deck_override(deck_preferences.HAND_VIEWER, face="goodall", back="back04")
        reloaded = Config(file=str(tmp_path / "HUD_config.xml"))
        assert reloaded.get_deck_override(deck_preferences.HAND_VIEWER) == ("goodall", "back04")
        assert reloaded.get_deck_override(deck_preferences.REPLAYER) == (None, None)
        choice = deck_preferences.resolve_deck_choice(reloaded, deck_preferences.HAND_VIEWER)
        assert choice == deck_preferences.DeckChoice(face="goodall", back="back04")

    def test_set_deck_override_none_clears_one_aspect_only(self, tmp_path: Path) -> None:
        config = _real_config(tmp_path, {})
        config.set_deck_override(deck_preferences.REPLAYER, face="goodall", back="back04")
        config.set_deck_override(deck_preferences.REPLAYER, face=None, back="back04")
        reloaded = Config(file=str(tmp_path / "HUD_config.xml"))
        assert reloaded.get_deck_override(deck_preferences.REPLAYER) == (None, "back04")

    def test_set_deck_override_omitted_aspect_is_left_unchanged(self, tmp_path: Path) -> None:
        """Writing the face alone never disturbs a configured back (#1187)."""
        config = _real_config(tmp_path, {})
        config.set_deck_override(deck_preferences.HAND_VIEWER, face="goodall", back="back03")
        config.set_deck_override(deck_preferences.HAND_VIEWER, face="white")
        reloaded = Config(file=str(tmp_path / "HUD_config.xml"))
        assert reloaded.get_deck_override(deck_preferences.HAND_VIEWER) == ("white", "back03")

    def test_set_deck_override_rejects_an_unknown_screen(self, tmp_path: Path) -> None:
        config = _real_config(tmp_path, {})
        with pytest.raises(ValueError):
            config.set_deck_override("nonexistent", face="goodall")

    def test_share_setter_drives_the_resolver_after_reload(self, tmp_path: Path) -> None:
        """A screen opted in via the setter inherits the hud_ui node; others don't."""
        config = _real_config(tmp_path, {})
        _set_hud_ui(config, deck_type="goodall", card_back="back03")
        config = Config(file=str(tmp_path / "HUD_config.xml"))
        config.set_deck_share({"hand_viewer.all"})
        reloaded = Config(file=str(tmp_path / "HUD_config.xml"))
        choice = deck_preferences.resolve_deck_choice(reloaded, deck_preferences.HAND_VIEWER)
        assert (choice.face, choice.back) == ("goodall", "back03")
        other = deck_preferences.resolve_deck_choice(reloaded, deck_preferences.TOUR_HAND_VIEWER)
        assert (other.face, other.back) == (deck_preferences.DEFAULT_FACE, deck_preferences.DEFAULT_BACK)

    def test_override_beats_share_after_reload(self, tmp_path: Path) -> None:
        """Level 1 wins over level 2 on the reloaded file, per aspect."""
        config = _real_config(tmp_path, {})
        _set_hud_ui(config, deck_type="goodall", card_back="back03")
        config = Config(file=str(tmp_path / "HUD_config.xml"))
        config.set_deck_share({"hand_viewer.all"})
        config.set_deck_override(deck_preferences.HAND_VIEWER, face="white")
        reloaded = Config(file=str(tmp_path / "HUD_config.xml"))
        choice = deck_preferences.resolve_deck_choice(reloaded, deck_preferences.HAND_VIEWER)
        assert choice.face == "white"  # the override
        assert choice.back == "back03"  # still inherited through the share token
