"""The application text size: its arithmetic and where it is saved (#946)."""

from __future__ import annotations

import pytest

from fpdb_3_legacy import config_xml as cx
from fpdb_3_legacy import text_scale
from fpdb_3_legacy.config_gui import TEXT_SCALES, ConfigGuiMixin, normalize_text_scale


class _Config(ConfigGuiMixin):
    """The text-size calls on an in-memory <general>, never the user's file."""

    def __init__(self) -> None:  # pylint: disable=super-init-not-called  # no file to read
        self.doc = cx.parse_string('<FreePokerToolsConfig><general version="1"/></FreePokerToolsConfig>')
        self.general = {}
        self.saves = 0

    def save(self, *_args, **_kwargs) -> None:
        self.saves += 1


def test_the_size_is_saved_in_general_and_read_back() -> None:
    config = _Config()

    config.set_text_scale(1.25)

    assert config.get_text_scale() == 1.25
    assert cx.attributes(cx.find_all(config.doc, "general")[0])["ui_text_scale"] == "1.25"
    assert config.saves == 1


def test_no_saved_size_is_the_platform_size() -> None:
    assert _Config().get_text_scale() == 1.0


@pytest.mark.parametrize("stored", ["", "abc", "3", "1.2", None])
def test_a_size_that_is_not_offered_reads_as_the_default(stored) -> None:
    config = _Config()
    config.general["ui_text_scale"] = stored

    assert config.get_text_scale() == 1.0


def test_only_the_offered_sizes_can_be_saved() -> None:
    with pytest.raises(ValueError, match="Unsupported text size"):
        _Config().set_text_scale(2.0)


def test_the_offered_sizes() -> None:
    assert TEXT_SCALES == (0.9, 1.0, 1.15, 1.25, 1.5)
    assert normalize_text_scale("1.15") == 1.15


def test_font_sizes_in_a_stylesheet_are_scaled() -> None:
    css = "QLabel { font-size: 11px; } QPushButton { font-size: 9pt; padding: 4px; }"

    assert (
        text_scale.scale_css(css, 1.25)
        == "QLabel { font-size: 14px; } QPushButton { font-size: 11.2pt; padding: 4px; }"
    )


def test_only_font_sizes_change() -> None:
    css = "QWidget { border: 2px solid #fff; min-width: 120px; line-height: 14px; }"

    assert text_scale.scale_css(css, 1.5) == css


def test_the_platform_size_changes_nothing() -> None:
    css = "font-size: 11.5px"

    assert text_scale.scale_css(css, 1.0) is css


def test_one_size_for_a_graph_label() -> None:
    assert text_scale.css_size("9pt", 1.5) == "13.5pt"
    assert text_scale.css_size("11px", 1.15) == "13px"
    assert text_scale.css_size("bold", 1.5) == "bold"
    assert text_scale.scaled_px(12, 1.25) == 15
