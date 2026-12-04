"""A table's column layout in the user's config, and its merge with a new column set (#944)."""

from __future__ import annotations

import pytest

from fpdb_3_legacy import config_xml as cx
from fpdb_3_legacy.config_gui import ConfigGuiMixin
from fpdb_3_legacy.table_columns import merged_order
from fpdb_3_legacy.table_export import raw_number


class _Config(ConfigGuiMixin):
    """The table-layout calls on an in-memory <general>, never the user's file."""

    def __init__(self) -> None:  # pylint: disable=super-init-not-called  # no file to read
        self.doc = cx.parse_string('<FreePokerToolsConfig><general version="1"/></FreePokerToolsConfig>')
        self.general = {}
        self.saves = 0

    def save(self, *_args, **_kwargs) -> None:
        self.saves += 1


def _general_attribute(config: _Config, name: str) -> str | None:
    return cx.attributes(cx.find_all(config.doc, "general")[0]).get(name)


def test_a_layout_is_saved_next_to_the_hand_viewer_preferences_and_read_back() -> None:
    config = _Config()
    layout = {"order": ["Net", "Date"], "widths": {"Net": 90}}

    config.set_table_layout("hand_viewer", layout)

    assert config.get_table_layout("hand_viewer") == layout
    assert _general_attribute(config, "table_layout_hand_viewer") is not None
    assert config.saves == 1


def test_each_table_has_its_own_layout() -> None:
    config = _Config()
    config.set_table_layout("hand_viewer", {"order": ["Net"]})
    config.set_table_layout("tourney_hand_viewer", {"order": ["Won"]})

    assert config.get_table_layout("hand_viewer") == {"order": ["Net"]}
    assert config.get_table_layout("tourney_hand_viewer") == {"order": ["Won"]}


def test_reset_forgets_the_layout() -> None:
    config = _Config()
    config.set_table_layout("hand_viewer", {"order": ["Net"]})

    config.set_table_layout("hand_viewer", None)

    assert config.get_table_layout("hand_viewer") is None
    assert _general_attribute(config, "table_layout_hand_viewer") is None


def test_an_unreadable_layout_is_no_layout() -> None:
    config = _Config()
    config.general["table_layout_hand_viewer"] = "{not json"

    assert config.get_table_layout("hand_viewer") is None


def test_a_table_name_cannot_write_another_attribute() -> None:
    with pytest.raises(ValueError, match="Invalid table layout name"):
        _Config().set_table_layout('x" day_start="4', {"order": []})


def test_the_saved_order_is_kept_and_a_new_column_goes_after_it() -> None:
    """A version that adds "Splash" must not shift the columns the user placed."""
    saved = ["Net", "Date", "Won"]
    keys = ["Date", "Won", "Net", "Splash"]  # logical order of the new version

    assert merged_order(saved, keys) == [2, 0, 1, 3]


def test_a_column_gone_from_the_table_is_dropped_from_the_order() -> None:
    assert merged_order(["Gone", "Net", "Date"], ["Date", "Net"]) == [1, 0]


def test_no_saved_order_is_the_default_order() -> None:
    assert merged_order([], ["Date", "Won", "Net"]) == [0, 1, 2]


@pytest.mark.parametrize(
    ("value", "expected"),
    [("1234.50", "1234.5"), (12, "12"), ("-0.25", "-0.25"), (0.1, "0.1"), ("1E+3", "1000"), ("n/a", None)],
)
def test_money_is_copied_as_a_plain_number(value, expected) -> None:
    assert raw_number(value) == expected
