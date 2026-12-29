"""TheCrawler Dark and Light, and the colours a theme file may set (#950).

fpdb ships two themes after thecrawler1's colour system (thecrawler1/fpdb-3,
branch ``personal``, ``docs/COLOR_SYSTEM.md`` and ``color_tokens.py``). A
theme file may now set the money, graph, surface and secondary text colours
fpdb otherwise derives or fixes; a theme without them looks as it always did.
"""

# pylint: disable=protected-access,redefined-outer-name  # pytest fixtures and ThemeManager internals

from __future__ import annotations

import os
from pathlib import Path

import pytest

from fpdb_3_legacy import Configuration
from fpdb_3_legacy import ThemeManager as theme_module
from fpdb_3_legacy.ThemeManager import BUNDLED_THEMES_DIR, THEME_COLOR_ROLES, ThemeManager

# The Qt tests below restyle the whole application, once per theme.
pytestmark = pytest.mark.usefixtures("collected_widgets")

THECRAWLER = ("thecrawler_dark.xml", "thecrawler_light.xml")
EXPLICIT_ROLES = THECRAWLER + ("graphite.xml", "graphite_felt.xml", "graphite_ledger.xml")

#: The issue's dark palette, from the fork's COLOR_SYSTEM.md.
DARK_ROLES = {
    "base": "#1a1f24",
    "panel": "#23282d",
    "muted_text": "#a2a8af",
    "accent_text": "#83caa4",
    "graph_up": "#89d0aa",
    "graph_down": "#f8a4a3",
    "graph_showdown": "#8cc4f4",
    "graph_ev": "#e3be80",
}

PLAIN_THEME = """<resources>
  <color name="primaryColor">#61afef</color>
  <color name="primaryLightColor">#82bfff</color>
  <color name="secondaryColor">#282c34</color>
  <color name="secondaryLightColor">#353b45</color>
  <color name="secondaryDarkColor">#21252b</color>
  <color name="primaryTextColor">#abb2bf</color>
  <color name="secondaryTextColor">#abb2bf</color>
</resources>
"""


@pytest.fixture
def fresh_manager(tmp_path, monkeypatch):
    """A new ThemeManager whose user themes live in ``tmp_path``, not in the home directory."""
    monkeypatch.setattr(theme_module, "CUSTOM_THEMES_DIR", tmp_path / "themes")
    (tmp_path / "themes").mkdir()
    monkeypatch.setattr(ThemeManager, "_instance", None)
    monkeypatch.setattr(ThemeManager, "AVAILABLE_QT_THEMES", None)
    return ThemeManager()


def _theme(colors: dict[str, str]) -> str:
    rows = "".join(f'  <color name="{name}">{value}</color>\n' for name, value in colors.items())
    return PLAIN_THEME.replace("</resources>", rows + "</resources>")


# --------------------------------------------------------------------------- #
# Reading a theme's own colours                                                #
# --------------------------------------------------------------------------- #
def test_the_dark_theme_carries_the_issue_palette() -> None:
    roles = ThemeManager.theme_role_colors(BUNDLED_THEMES_DIR / "thecrawler_dark.xml")

    assert {name: roles[name] for name in DARK_ROLES} == DARK_ROLES


@pytest.mark.parametrize("theme", THECRAWLER)
def test_both_themes_set_every_role(theme) -> None:
    assert set(ThemeManager.theme_role_colors(BUNDLED_THEMES_DIR / theme)) == set(THEME_COLOR_ROLES)


def test_a_plain_theme_sets_no_role(tmp_path) -> None:
    path = tmp_path / "plain.xml"
    path.write_text(PLAIN_THEME, encoding="utf-8")

    assert not ThemeManager.theme_role_colors(path)


def test_only_known_roles_and_hex_colours_are_taken(tmp_path) -> None:
    path = tmp_path / "mixed.xml"
    path.write_text(
        _theme({"graph_up": "#ABCDEF", "graph_down": "red", "graph_ev": "#fff", "window": "#000000"}),
        encoding="utf-8",
    )

    assert ThemeManager.theme_role_colors(path) == {"graph_up": "#abcdef"}


def test_an_unreadable_theme_sets_nothing(tmp_path) -> None:
    broken = tmp_path / "broken.xml"
    broken.write_text("<resources><color", encoding="utf-8")

    assert not ThemeManager.theme_role_colors(broken)
    assert not ThemeManager.theme_role_colors(tmp_path / "missing.xml")


# --------------------------------------------------------------------------- #
# Finding and listing themes                                                   #
# --------------------------------------------------------------------------- #
def test_the_shipped_themes_are_offered(fresh_manager) -> None:
    themes = fresh_manager._detect_available_themes()

    assert set(THECRAWLER) <= set(themes)
    assert "dark_purple.xml" in themes
    assert len(themes) == len(set(themes))


def test_a_users_theme_of_the_same_name_wins(fresh_manager) -> None:
    own = theme_module.CUSTOM_THEMES_DIR / "thecrawler_dark.xml"
    own.write_text(PLAIN_THEME, encoding="utf-8")

    assert fresh_manager.theme_file("thecrawler_dark.xml") == own
    assert not fresh_manager.is_bundled_theme("thecrawler_dark.xml")
    assert fresh_manager._detect_available_themes().count("thecrawler_dark.xml") == 1


def test_theme_files_are_found_where_they_live(fresh_manager) -> None:
    assert fresh_manager.theme_file("thecrawler_light.xml") == BUNDLED_THEMES_DIR / "thecrawler_light.xml"
    stock = fresh_manager.theme_file("dark_teal.xml")
    assert stock is not None and stock.parent.name == "themes" and stock.parent.parent.name == "qt_material"
    assert fresh_manager.theme_file("no_such_theme.xml") is None
    absolute = BUNDLED_THEMES_DIR / "thecrawler_dark.xml"
    assert fresh_manager.theme_file(str(absolute)) == absolute


@pytest.mark.parametrize(
    ("theme", "popup"), [("thecrawler_dark.xml", "material_dark"), ("thecrawler_light.xml", "material_light")]
)
def test_the_popups_follow_the_theme(fresh_manager, theme, popup) -> None:
    assert fresh_manager.set_qt_material_theme(theme, save=False, apply_to_ui=False)

    assert fresh_manager.get_popup_theme() == popup


def test_the_choice_survives_a_restart(tmp_path, monkeypatch) -> None:
    """Saved to the configuration file, and read back by a new manager."""
    monkeypatch.setattr(theme_module, "CUSTOM_THEMES_DIR", tmp_path / "themes")
    config_file = tmp_path / "HUD_config.xml"
    config_file.write_text(
        '<?xml version="1.0" ?><FreePokerToolsConfig>'
        '<general version="83" config_wrap_len="-1" day_start="5" ui_language="en_US" config_difficulty="expert"/>'
        '<database db_name="test_fpdb" db_server="sqlite" db_type="sqlite" db_selected="True"/>'
        "</FreePokerToolsConfig>",
        encoding="utf-8",
    )
    for theme in THECRAWLER:
        monkeypatch.setattr(ThemeManager, "_instance", None)
        monkeypatch.setattr(ThemeManager, "AVAILABLE_QT_THEMES", None)
        manager = ThemeManager()
        manager.initialize(config=Configuration.Config(file=str(config_file)))
        assert manager.set_qt_material_theme(theme, apply_to_ui=False)

        monkeypatch.setattr(ThemeManager, "_instance", None)
        monkeypatch.setattr(ThemeManager, "AVAILABLE_QT_THEMES", None)
        restarted = ThemeManager()
        restarted.initialize(config=Configuration.Config(file=str(config_file)))
        assert restarted.get_qt_material_theme() == theme


# --------------------------------------------------------------------------- #
# Applied for real                                                             #
# --------------------------------------------------------------------------- #
def _apply(theme: str) -> dict[str, str]:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    import qt_material

    path = BUNDLED_THEMES_DIR / theme
    qt_material.apply_stylesheet(app, theme=str(path) if path.is_file() else theme)
    return ThemeManager().get_legacy_palette()


def _stock_and_shipped() -> list[str]:
    import importlib.util

    spec = importlib.util.find_spec("qt_material")
    stock = sorted(path.name for path in (Path(spec.origin).parent / "themes").glob("*.xml")) if spec else []
    shipped = sorted(path.name for path in BUNDLED_THEMES_DIR.glob("*.xml") if path.name not in EXPLICIT_ROLES)
    return stock + shipped


@pytest.mark.qt
def test_the_graphs_take_the_themes_colours() -> None:
    _apply("thecrawler_dark.xml")
    graph = ThemeManager().get_theme_colors()

    assert graph["line_up"] == "#89d0aa"
    assert graph["line_down"] == "#f8a4a3"
    assert graph["line_showdown"] == "#8cc4f4"
    assert graph["line_nonshowdown"] == "#f8a4a3"
    assert graph["line_ev"] == "#e3be80"
    assert graph["line_hands"] == "#89d0aa"


@pytest.mark.qt
@pytest.mark.parametrize("theme", EXPLICIT_ROLES)
def test_the_theme_sets_what_fpdb_would_derive(theme) -> None:
    palette = _apply(theme)
    roles = ThemeManager.theme_role_colors(BUNDLED_THEMES_DIR / theme)

    # The theme's quiet selection is used for soft rows; the strong selection
    # remains the material accent for controls.
    assert {name: palette["selection_soft" if name == "selection" else name] for name in roles} == roles


@pytest.mark.qt
@pytest.mark.parametrize("theme", _stock_and_shipped())
def test_every_other_theme_keeps_its_derived_colours(theme) -> None:
    """No role of its own: every colour is what fpdb derives, as before #950."""
    palette = _apply(theme)

    assert not ThemeManager()._active_theme_roles()
    dark = ThemeManager._is_dark(palette["window"])
    assert palette["graph_showdown"] == ("#14a8ff" if dark else "#006db4")
    assert palette["graph_ev"] == ("#f59e3d" if dark else "#a15c00")
    assert palette["graph_hands"] == ("#22c55e" if dark else "#15803d")


@pytest.mark.qt
@pytest.mark.usefixtures("fresh_manager")
def test_a_users_theme_may_set_its_own_colours() -> None:
    own = theme_module.CUSTOM_THEMES_DIR / "mine.xml"
    own.write_text(_theme({"graph_ev": "#ffaa00"}), encoding="utf-8")

    palette = _apply(str(own))

    assert palette["graph_ev"] == "#ffaa00"
    assert palette["graph_showdown"] == "#14a8ff"


@pytest.mark.qt
@pytest.mark.usefixtures("fresh_manager")
def test_a_users_graph_colour_is_made_to_show_on_the_graph() -> None:
    """A line the colour of the graph's background would not show: it is lifted to 3:1, as profit and loss to 4.5:1."""
    own = theme_module.CUSTOM_THEMES_DIR / "faint.xml"
    own.write_text(
        _theme({"graph_ev": "#21252b", "graph_showdown": "#22262c", "graph_up": "#21252b"}), encoding="utf-8"
    )

    palette = _apply(str(own))

    from fpdb_3_legacy import color_contrast

    background = palette["surface_panel"]
    for role in ("graph_ev", "graph_showdown"):
        assert color_contrast.contrast_ratio(palette[role], background) >= color_contrast.GRAPHIC_MIN
    assert color_contrast.contrast_ratio(palette["graph_up"], background) >= color_contrast.TEXT_MIN


@pytest.mark.qt
def test_switching_to_and_from_the_themes_is_idempotent() -> None:
    first_dark, first_teal, first_light = (
        _apply("thecrawler_dark.xml"),
        _apply("dark_teal.xml"),
        _apply("thecrawler_light.xml"),
    )

    assert _apply("dark_teal.xml") == first_teal
    assert _apply("thecrawler_dark.xml") == first_dark
    assert _apply("thecrawler_light.xml") == first_light
    assert _apply("thecrawler_light.xml") == first_light
