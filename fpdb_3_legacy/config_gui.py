"""The <general> section and the cash / tournament stat-table column layouts."""

# Handles fpdb/fpdb-hud configuration files.
#    Copyright 2008-2012,  Ray E. Barker
#
#    This program is free software; you can redistribute it and/or modify
#    it under the terms of the GNU General Public License as published by
#    the Free Software Foundation; either version 2 of the License, or
#    (at your option) any later version.
#
#    This program is distributed in the hope that it will be useful,
#    but WITHOUT ANY WARRANTY; without even the implied warranty of
#    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
#    GNU General Public License for more details.
#
#    You should have received a copy of the GNU General Public License
#    along with this program; if not, write to the Free Software
#    Foundation, Inc., 59 Temple Place, Suite 330, Boston, MA 02111-1307 USA
########################################################################
from __future__ import annotations

import json
from typing import Any

from fpdb_3_legacy import config_xml as cx
from fpdb_3_legacy import deck_preferences, replay_skin_preferences
from fpdb_3_legacy.config_common import (
    ConfigBase,
    string_to_bool,
)
from fpdb_3_legacy.filter_density import DENSITIES, normalize_density
from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("configuration")

# The attributes of a stats-table <col>, in the order of a column's values.
_COL_ATTRIBUTES = ("col_name", "col_title", "disp_all", "disp_posn", "field_format", "field_type", "xalignment")

HAND_VIEWER_PAGE_SIZES = (25, 50, 100, 200, 500)


class _Unset:
    """Sentinel type: an argument omitted from a call, distinct from ``None``."""


_UNSET = _Unset()

#: The application text sizes offered in View > Text size (#946).
TEXT_SCALES: tuple[float, ...] = (0.9, 1.0, 1.15, 1.25, 1.5)
DEFAULT_TEXT_SCALE = 1.0


def normalize_text_scale(value: Any) -> float:
    """A stored or chosen text size as one of :data:`TEXT_SCALES`, else 1.0."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return DEFAULT_TEXT_SCALE
    return number if number in TEXT_SCALES else DEFAULT_TEXT_SCALE


class General(dict):
    def __init__(self) -> None:
        super().__init__()

    def add_elements(self, node) -> None:
        # day_start    - number n where 0.0 <= n < 24.0 representing start of day for user
        #                e.g. user could set to 4.0 for day to start at 4am local time
        # [ HH_bulk_path was here - now moved to import section ]
        for name, value in cx.attributes(node).items():
            log.debug(f"config.general: adding {name} = {value}")
            self[name] = value

        try:
            self["version"] = int(self["version"])
        except (KeyError, ValueError):
            self["version"] = 0
            self["ui_language"] = "system"
            self["config_difficulty"] = "expert"

    def get_defaults(self) -> None:
        self["version"] = 0
        self["ui_language"] = "system"
        self["config_difficulty"] = "expert"
        self["config_wrap_len"] = "-1"
        self["day_start"] = "5"
        # Theme settings for global theme persistence
        self["qt_material_theme"] = "dark_purple.xml"
        self["popup_theme"] = "material_dark"

    def __str__(self) -> str:
        s = ""
        for k in self:
            s = s + f"    {k} = {self[k]}\n"
        return s


class GUICashStats(list):
    """<gui_cash_stats>
        <col col_name="game" col_title="Game" disp_all="True" disp_posn="True" field_format="%s" field_type="str" xalignment="0.0" />
        ...
    </gui_cash_stats>.
    """

    DEFAULTS = [
        ["game", "Game", True, True, "%s", "str", 0.0],
        ["hand", "Hand", False, False, "%s", "str", 0.0],
        ["plposition", "Posn", False, False, "%s", "str", 1.0],
        ["pname", "Name", False, False, "%s", "str", 0.0],
        ["n", "Hds", True, True, "%1.0f", "str", 1.0],
        ["avgseats", "Seats", False, False, "%3.1f", "str", 1.0],
        ["vpip", "VPIP", True, True, "%3.1f", "str", 1.0],
        ["pfr", "PFR", True, True, "%3.1f", "str", 1.0],
        ["pf3", "PF3", True, True, "%3.1f", "str", 1.0],
        ["fl3", "Flop3B", False, False, "%3.1f", "str", 1.0],
        ["tn3", "Turn3B", False, False, "%3.1f", "str", 1.0],
        ["rv3", "Rivr3B", False, False, "%3.1f", "str", 1.0],
        ["ff3", "FFlop3B", False, False, "%3.1f", "str", 1.0],
        ["ft3", "FTurn3B", False, False, "%3.1f", "str", 1.0],
        ["fr3", "FRivr3B", False, False, "%3.1f", "str", 1.0],
        ["fl4", "Flop4B", False, False, "%3.1f", "str", 1.0],
        ["tn4", "Turn4B", False, False, "%3.1f", "str", 1.0],
        ["rv4", "Rivr4B", False, False, "%3.1f", "str", 1.0],
        ["flopen", "FOpen", False, False, "%3.1f", "str", 1.0],
        ["tnopen", "TOpen", False, False, "%3.1f", "str", 1.0],
        ["rvopen", "ROpen", False, False, "%3.1f", "str", 1.0],
        ["pf4", "PF4", True, True, "%3.1f", "str", 1.0],
        ["pff3", "PFF3", True, True, "%3.1f", "str", 1.0],
        ["pff4", "PFF4", True, True, "%3.1f", "str", 1.0],
        ["aggfac", "AggFac", True, True, "%2.2f", "str", 1.0],
        ["aggfrq", "AggFreq", True, True, "%3.1f", "str", 1.0],
        ["conbet", "ContBet", True, True, "%3.1f", "str", 1.0],
        ["rfi", "RFI", True, True, "%3.1f", "str", 1.0],
        ["raisetosteal", "RST", True, True, "%3.1f", "str", 1.0],
        ["steals", "Steals", True, True, "%3.1f", "str", 1.0],
        ["suc_steal", "SucSt", False, False, "%3.1f", "str", 1.0],
        ["foldsbtosteal", "fSB", True, True, "%3.1f", "str", 1.0],
        ["foldbbtosteal", "fBB", True, True, "%3.1f", "str", 1.0],
        ["car0", "CARpre", True, True, "%3.1f", "str", 1.0],
        ["saw_f", "Saw_F", True, True, "%3.1f", "str", 1.0],
        ["sawsd", "SawSD", True, True, "%3.1f", "str", 1.0],
        ["wmsf", "W$wsF", True, True, "%3.1f", "str", 1.0],
        ["wtsdwsf", "WtSDwsF", True, True, "%3.1f", "str", 1.0],
        ["wmsd", "W$SD", True, True, "%3.1f", "str", 1.0],
        ["flafq", "FlAFq", True, True, "%3.1f", "str", 1.0],
        ["tuafq", "TuAFq", True, True, "%3.1f", "str", 1.0],
        ["rvafq", "RvAFq", True, True, "%3.1f", "str", 1.0],
        ["pofafq", "PoFAFq", False, False, "%3.1f", "str", 1.0],
        ["net", "Net($)", True, True, "%6.2f", "cash", 1.0],
        ["evnet", "All-in EV($)", True, True, "%6.2f", "cash", 1.0],
        ["evbbper100", "EV bb/100", True, True, "%4.2f", "str", 1.0],
        ["luck", "Net − EV($)", True, True, "%6.2f", "cash", 1.0],
        ["evhands", "EV hands", True, True, "%1.0f", "str", 1.0],
        ["allinhands", "EV eligible", True, True, "%1.0f", "str", 1.0],
        ["evcoverage", "EV coverage %", True, True, "%4.1f", "str", 1.0],
        ["bbper100", "bb/100", True, True, "%4.2f", "str", 1.0],
        ["profitperhand", "Profit/Hnd", False, False, "%6.2f", "cash", 1.0],
        ["rake", "Rake($)", True, True, "%6.2f", "cash", 1.0],
        ["bb100xr", "bbxr/100", True, True, "%4.2f", "str", 1.0],
        ["profhndxr", "ProfitHndXR", False, False, "%6.2f", "cash", 1.0],
        ["variance", "Variance / hand²", False, False, "%5.2f", "str", 1.0],
        ["stddev", "Std Dev / hand", True, True, "%5.2f", "str", 1.0],
    ]

    def __init__(self) -> None:
        super().__init__()

    def add_elements(self, node) -> None:
        # is this needed?
        for child in cx.children(node):
            (
                col_name,
                col_title,
                disp_all,
                disp_posn,
                field_format,
                field_type,
                xalignment,
            ) = (
                None,
                None,
                True,
                True,
                "%s",
                "str",
                0.0,
            )

            if cx.has_attr(child, "col_name"):
                col_name = cx.attr(child, "col_name")
            if cx.has_attr(child, "col_title"):
                col_title = cx.attr(child, "col_title")
            if cx.has_attr(child, "disp_all"):
                disp_all = string_to_bool(cx.attr(child, "disp_all"))
            if cx.has_attr(child, "disp_posn"):
                disp_posn = string_to_bool(cx.attr(child, "disp_posn"))
            if cx.has_attr(child, "field_format"):
                field_format = cx.attr(child, "field_format")
            if cx.has_attr(child, "field_type"):
                field_type = cx.attr(child, "field_type")
            try:
                if cx.has_attr(child, "xalignment"):
                    xalignment = float(cx.attr(child, "xalignment"))
            except ValueError:
                log.exception("bad number in xalignment was ignored")

            self.append(
                [
                    col_name,
                    col_title,
                    disp_all,
                    disp_posn,
                    field_format,
                    field_type,
                    xalignment,
                ],
            )

    def get_defaults(self) -> None:
        """A list of defaults to be called, should there be no entry in config."""
        # SQL column name, display title, display all, display positional, format, type, alignment
        for col in self.DEFAULTS:
            self.append(col[:])

    def add_missing_defaults(self) -> None:
        """Append newer default columns without overwriting user visibility choices."""
        configured_names = {col[0] for col in self}
        for col in self.DEFAULTS:
            if col[0] not in configured_names:
                self.append(col[:])


#    def __str__(self):
#        s = ""
#        for l in self:
#            s = s + "    %s = %s\n" % (k, self[k])
#        return(s)
class GUITourStats(list):
    """<gui_tour_stats>
        <col col_name="game" col_title="Game" disp_all="True" disp_posn="True" field_format="%s" field_type="str" xalignment="0.0" />
        ...
    </gui_tour_stats>.
    """

    def __init__(self) -> None:
        super().__init__()

    def add_elements(self, node) -> None:
        # is this needed?
        for child in cx.children(node):
            (
                col_name,
                col_title,
                disp_all,
                disp_posn,
                field_format,
                field_type,
                xalignment,
            ) = (
                None,
                None,
                True,
                True,
                "%s",
                "str",
                0.0,
            )

            if cx.has_attr(child, "col_name"):
                col_name = cx.attr(child, "col_name")
            if cx.has_attr(child, "col_title"):
                col_title = cx.attr(child, "col_title")
            if cx.has_attr(child, "disp_all"):
                disp_all = string_to_bool(cx.attr(child, "disp_all"))
            if cx.has_attr(child, "disp_posn"):
                disp_posn = string_to_bool(cx.attr(child, "disp_posn"))
            if cx.has_attr(child, "field_format"):
                field_format = cx.attr(child, "field_format")
            if cx.has_attr(child, "field_type"):
                field_type = cx.attr(child, "field_type")
            try:
                if cx.has_attr(child, "xalignment"):
                    xalignment = float(cx.attr(child, "xalignment"))
            except ValueError:
                log.exception("bad number in xalignment was ignored")

            self.append(
                [
                    col_name,
                    col_title,
                    disp_all,
                    disp_posn,
                    field_format,
                    field_type,
                    xalignment,
                ],
            )

    def get_defaults(self) -> None:
        """A list of defaults to be called, should there be no entry in config."""
        # SQL column name, display title, display all, display positional, format, type, alignment
        defaults = [
            ["game", "Game", True, True, "%s", "str", 0.0],
            ["hand", "Hand", False, False, "%s", "str", 0.0],
        ]
        for col in defaults:
            self.append(col)


class ConfigGuiMixin(ConfigBase):
    """Read and edit the general settings and the stats-table columns."""

    HAND_VIEWER_PAGE_SIZES = HAND_VIEWER_PAGE_SIZES

    def get_navigation_layout(self) -> str:
        """Existing profiles retain their tab layout until explicitly changed."""
        value = self.general.get("navigation_layout")
        return "sidebar" if value == "sidebar" else "classic"

    def set_navigation_layout(self, value: str) -> None:
        """Save the layout independently of the theme, table skin and deck."""
        if value not in {"classic", "sidebar"}:
            raise ValueError(f"Unsupported navigation layout: {value}")
        if self.get_navigation_layout() == value and "navigation_layout" in self.general:
            return
        self.general["navigation_layout"] = value
        for node in cx.find_all(self.doc, "general"):
            cx.set_attr(node, "navigation_layout", value)
        self.save()

    def get_hand_viewer_preferences(self) -> tuple[int, set[str] | None]:
        """Return the saved Hand Viewer page size and visible column keys.

        An absent or invalid value keeps the defaults used by existing users.
        """
        try:
            page_size = int(self.general.get("hand_viewer_page_size", 100))
        except (TypeError, ValueError):
            page_size = 100
        if page_size not in self.HAND_VIEWER_PAGE_SIZES:
            page_size = 100
        columns = self.general.get("hand_viewer_visible_columns")
        visible = {name for name in str(columns).split(",") if name} if columns is not None else None
        return page_size, visible

    def set_hand_viewer_preferences(self, page_size: int, visible_columns: set[str]) -> None:
        """Persist Hand Viewer controls in the user's existing <general> config."""
        if page_size not in self.HAND_VIEWER_PAGE_SIZES:
            raise ValueError(f"Unsupported Hand Viewer page size: {page_size}")
        names = ",".join(sorted(visible_columns))
        self.general["hand_viewer_page_size"] = str(page_size)
        self.general["hand_viewer_visible_columns"] = names
        for general_node in cx.find_all(self.doc, "general"):
            cx.set_attr(general_node, "hand_viewer_page_size", str(page_size))
            cx.set_attr(general_node, "hand_viewer_visible_columns", names)
        self.save()

    def get_deck_share(self) -> frozenset[str]:
        """The opt-in deck-sharing tokens from ``<general>`` (#1187).

        Tokens look like ``hand_viewer.face``, ``replayer.back`` or
        ``hand_viewer.all``; empty when the user never opted in, which
        keeps every screen on its current behaviour. The write path comes
        with the preferences picker in #1187 phase 2.
        """
        return deck_preferences.parse_share(self.general.get(deck_preferences.SHARE_ATTR))

    def get_deck_override(self, screen: str) -> tuple[str | None, str | None]:
        """The explicit per-screen deck override ``(face, back)`` from ``<general>`` (#1187).

        ``(None, None)`` when the screen has no override, so the shared
        choice and then the current behaviour apply. Raises ValueError for
        an unknown screen name.
        """
        return deck_preferences.parse_override(self.general, screen)

    def set_deck_share(self, tokens: set[str] | frozenset[str] | list[str] | tuple[str, ...]) -> None:
        """Persist the opt-in deck-sharing tokens in ``<general>`` (#1187 phase 2).

        An empty collection clears the attribute, returning every screen to
        its current behaviour. Validation of the token shapes happens at
        resolution time; this setter only stores what it is given.
        """
        names = ",".join(sorted(token.strip() for token in tokens if isinstance(token, str) and token.strip()))
        if names:
            self.general[deck_preferences.SHARE_ATTR] = names
        else:
            self.general.pop(deck_preferences.SHARE_ATTR, None)
        for general_node in cx.find_all(self.doc, "general"):
            if names:
                cx.set_attr(general_node, deck_preferences.SHARE_ATTR, names)
            else:
                cx.del_attr(general_node, deck_preferences.SHARE_ATTR)
        self.save()

    def set_deck_override(
        self, screen: str, face: str | None | _Unset = _UNSET, back: str | None | _Unset = _UNSET
    ) -> None:
        """Persist a per-screen deck override in ``<general>`` (#1187 phase 2).

        Each aspect takes a name to set, ``None`` to clear it (returning the
        screen to the shared choice and then the current behaviour), or is
        left unchanged when omitted — so writing the face never disturbs a
        configured back. Raises ValueError for an unknown screen name.
        """
        deck_preferences.parse_override(self.general, screen)  # validates the screen name
        for attr, value in ((f"{screen}_deck_type", face), (f"{screen}_card_back", back)):
            if isinstance(value, _Unset):
                continue
            if value is None:
                self.general.pop(attr, None)
            else:
                self.general[attr] = str(value)
            for general_node in cx.find_all(self.doc, "general"):
                if value is None:
                    cx.del_attr(general_node, attr)
                else:
                    cx.set_attr(general_node, attr, str(value))
        self.save()

    def get_replayer_skin(self) -> str | None:
        """The saved table skin of the replayer (#1114), or None for the built-in table."""
        return replay_skin_preferences.saved_skin(self)

    def set_replayer_skin(self, value: str | None) -> None:
        """Save the replayer's table skin in ``<general>`` (#1114); None returns to the built-in table."""
        attr = replay_skin_preferences.SKIN_ATTR
        if value:
            self.general[attr] = value
        else:
            self.general.pop(attr, None)
        for general_node in cx.find_all(self.doc, "general"):
            if value:
                cx.set_attr(general_node, attr, value)
            else:
                cx.del_attr(general_node, attr)
        self.save()

    def apply_appearance(
        self,
        general: dict[str, str | None],
        hud_ui: dict[str, str],
        *,
        save: bool = True,
    ) -> None:
        """Write several card and table settings, then save once (#1820).

        ``general`` maps ``<general>`` attributes to a value or None to remove
        it; ``hud_ui`` maps the shared deck attributes (``deck_type``,
        ``card_back``) to a value. Only the keys given are touched, so every
        other setting stays as it is. When the save fails the memory and the
        document are put back as they were and the error is raised: a later,
        unrelated save must not write a change the user was told had failed.
        ``save=False`` updates another open copy of the configuration without
        writing the file, so its own next save keeps the new values.
        """
        unknown = set(hud_ui) - {"deck_type", "card_back"}
        if unknown:
            raise ValueError(f"not a card setting of hud_ui: {sorted(unknown)}")
        if not general and not hud_ui:
            return
        snapshot = self._appearance_snapshot(general, hud_ui)
        try:
            for name, value in general.items():
                self._write_general_attr(name, value)
            if hud_ui:
                self._write_hud_ui_cards(hud_ui)
            if save:
                self.save()
        except BaseException:
            self._restore_appearance(snapshot)
            raise

    def _write_general_attr(self, name: str, value: str | None) -> None:
        if value is None:
            self.general.pop(name, None)
        else:
            self.general[name] = value
        for general_node in cx.find_all(self.doc, "general"):
            if value is None:
                cx.del_attr(general_node, name)
            else:
                cx.set_attr(general_node, name, value)

    def _write_hud_ui_cards(self, hud_ui: dict[str, str]) -> None:
        setter = getattr(self, "set_hud_ui_parameters", None)
        if callable(setter):
            setter(dict(hud_ui))  # the DOM and the in-memory ui object
            return
        for node in cx.find_all(self.doc, "hud_ui")[:1]:
            for name, value in hud_ui.items():
                cx.set_attr(node, name, value)

    def _appearance_snapshot(self, general: dict[str, str | None], hud_ui: dict[str, str]) -> dict[str, Any]:
        """What :meth:`apply_appearance` may change, to put it back after a failure."""
        missing = object()
        nodes = cx.find_all(self.doc, "hud_ui")
        hud_node = nodes[0] if nodes else None
        ui = getattr(self, "ui", None)
        return {
            "missing": missing,
            "general": {name: self.general.get(name, missing) for name in general},
            "general_nodes": [
                (node, {name: cx.attr(node, name) if cx.has_attr(node, name) else None for name in general})
                for node in cx.find_all(self.doc, "general")
            ],
            "hud_node": hud_node,
            "hud_attrs": {
                name: (cx.attr(hud_node, name) if hud_node is not None and cx.has_attr(hud_node, name) else None)
                for name in hud_ui
            },
            "ui": {name: getattr(ui, name, missing) for name in hud_ui} if ui is not None else {},
        }

    @staticmethod
    def _restore_attrs(node: Any, attrs: dict[str, str | None]) -> None:
        for name, value in attrs.items():
            if value is None:
                cx.del_attr(node, name)
            else:
                cx.set_attr(node, name, value)

    def _restore_appearance(self, snapshot: dict[str, Any]) -> None:
        missing = snapshot["missing"]
        for name, value in snapshot["general"].items():
            if value is missing:
                self.general.pop(name, None)
            else:
                self.general[name] = value
        for node, attrs in snapshot["general_nodes"]:
            self._restore_attrs(node, attrs)
        nodes = cx.find_all(self.doc, "hud_ui")
        hud_node = snapshot["hud_node"] or (nodes[0] if nodes else None)
        if hud_node is not None:
            self._restore_attrs(hud_node, snapshot["hud_attrs"])
        ui = getattr(self, "ui", None)
        for name, value in snapshot["ui"].items():
            if value is not missing:
                setattr(ui, name, value)
            elif name in getattr(ui, "__dict__", {}):
                delattr(ui, name)

    def get_filter_density(self) -> str:
        """The filter sidebar density (#951), the default when unset or unknown."""
        return normalize_density(self.general.get("filter_density"))

    def set_filter_density(self, density: str) -> None:
        """Save the filter sidebar density in ``<general filter_density>``."""
        if density not in DENSITIES:
            raise ValueError(f"Unsupported filter density: {density}")
        self.general["filter_density"] = density
        for general_node in cx.find_all(self.doc, "general"):
            cx.set_attr(general_node, "filter_density", density)
        self.save()

    def get_filter_presets(self) -> str | None:
        """The saved filter presets (#951), one JSON document, or None."""
        raw = self.general.get("filter_presets")
        return str(raw) if raw else None

    def set_filter_presets(self, document: str | None) -> None:
        """Save the filter presets in ``<general filter_presets>``; None forgets them all."""
        if document:
            self.general["filter_presets"] = document
        else:
            self.general.pop("filter_presets", None)
        for general_node in cx.find_all(self.doc, "general"):
            if document:
                cx.set_attr(general_node, "filter_presets", document)
            else:
                cx.del_attr(general_node, "filter_presets")
        self.save()

    def get_text_scale(self) -> float:
        """The application text size (#946), 1.0 when unset or not one of the offered sizes."""
        return normalize_text_scale(self.general.get("ui_text_scale"))

    def set_text_scale(self, scale: float) -> None:
        """Save the application text size in ``<general ui_text_scale>``; HUD text keeps its own."""
        if scale not in TEXT_SCALES:
            raise ValueError(f"Unsupported text size: {scale}")
        value = f"{scale:g}"
        self.general["ui_text_scale"] = value
        for general_node in cx.find_all(self.doc, "general"):
            cx.set_attr(general_node, "ui_text_scale", value)
        self.save()

    @staticmethod
    def _table_layout_attribute(name: str) -> str:
        if not name or not all(ch.isascii() and (ch.isalnum() or ch == "_") for ch in name):
            raise ValueError(f"Invalid table layout name: {name!r}")
        return f"table_layout_{name}"

    def get_table_layout(self, name: str) -> dict[str, Any] | None:
        """The saved column order and widths of table ``name`` (#944), or None.

        Stored as JSON in a ``table_layout_<name>`` attribute of ``<general>``,
        next to the Hand Viewer's visible columns. A missing or unreadable value
        is no saved layout: the table keeps its default.
        """
        raw = self.general.get(self._table_layout_attribute(name))
        if not raw:
            return None
        try:
            layout = json.loads(str(raw))
        except ValueError:
            log.warning("Ignoring an unreadable saved layout for table %s", name)
            return None
        return layout if isinstance(layout, dict) else None

    def set_table_layout(self, name: str, layout: dict[str, Any] | None) -> None:
        """Save the column layout of table ``name``; None forgets it (Reset columns)."""
        attribute = self._table_layout_attribute(name)
        if layout:
            value = json.dumps(layout, separators=(",", ":"), sort_keys=True)
            self.general[attribute] = value
        else:
            self.general.pop(attribute, None)
        for general_node in cx.find_all(self.doc, "general"):
            if layout:
                cx.set_attr(general_node, attribute, value)
            else:
                cx.del_attr(general_node, attribute)
        self.save()

    def set_general(self, lang=None) -> None:
        for general_node in cx.find_all(self.doc, "general"):
            if lang:
                cx.set_attr(general_node, "ui_language", lang)

    def set_preflop_advisor_path(self, path: str | None) -> None:
        """Remember where PreflopAdvisor is, for the solver review (#413); empty forgets it.

        An optional ``preflop_advisor`` attribute on ``<general>``: the shipped templates do
        not carry it, so files without it keep looking for PreflopAdvisor on the PATH.
        """
        value = str(path or "")
        if value:
            self.general["preflop_advisor"] = value
        else:
            self.general.pop("preflop_advisor", None)
        for general_node in cx.find_all(self.doc, "general"):
            if value:
                cx.set_attr(general_node, "preflop_advisor", value)
            else:
                cx.del_attr(general_node, "preflop_advisor")
        self.save()

    def get_replayer_amounts_in_bb(self) -> bool:
        """Whether the replayer shows amounts in big blinds (#824); off by default.

        An optional ``replayer_amounts="bb"`` attribute on ``<general>``, absent from the
        shipped templates, so the replayer keeps showing money or chips until asked.
        """
        return str(self.general.get("replayer_amounts", "")).strip().lower() == "bb"

    def set_replayer_amounts_in_bb(self, enabled: bool) -> None:
        """Remember whether the replayer shows amounts in big blinds, and save."""
        if enabled:
            self.general["replayer_amounts"] = "bb"
        else:
            self.general.pop("replayer_amounts", None)
        for general_node in cx.find_all(self.doc, "general"):
            if enabled:
                cx.set_attr(general_node, "replayer_amounts", "bb")
            else:
                cx.del_attr(general_node, "replayer_amounts")
        self.save()

    def get_check_for_updates(self) -> bool | None:
        """Whether fpdb looks for a newer release at startup (#445); None until the user has been asked.

        An optional ``check_for_updates`` attribute on ``<general>``, absent from the
        shipped templates so that the first start asks instead of deciding.
        """
        value = self.general.get("check_for_updates")
        if value is None:
            return None
        return str(value).strip().lower() in ("true", "1", "yes")

    def get_update_prereleases(self) -> bool:
        """Whether the update check also announces pre-releases (``update_prereleases``, off by default)."""
        return str(self.general.get("update_prereleases", "")).strip().lower() in ("true", "1", "yes")

    def set_check_for_updates(self, enabled: bool) -> None:
        """Record the user's answer to the update question, and save."""
        value = "True" if enabled else "False"
        self.general["check_for_updates"] = value
        for general_node in cx.find_all(self.doc, "general"):
            cx.set_attr(general_node, "check_for_updates", value)
        self.save()

    def get_auto_backup(self) -> bool:
        """Whether fpdb backs the SQLite database up once a day (#969); on unless turned off.

        ``auto_backup``, ``backup_dir`` and ``backup_keep`` are optional attributes of
        ``<general>``, absent from the shipped templates.
        """
        return str(self.general.get("auto_backup", "True")).strip().lower() in ("true", "1", "yes")

    def set_auto_backup(self, enabled: bool) -> None:
        """Turn the daily backup on or off, and save."""
        value = "True" if enabled else "False"
        self.general["auto_backup"] = value
        for general_node in cx.find_all(self.doc, "general"):
            cx.set_attr(general_node, "auto_backup", value)
        self.save()

    def get_backup_dir(self) -> str:
        """The folder backups go to (``backup_dir``); empty for ``backups`` beside the database."""
        return str(self.general.get("backup_dir", ""))

    def get_backup_keep(self) -> int:
        """How many backups stay (``backup_keep``); 3 when unset or not a number of at least 1."""
        try:
            keep = int(self.general.get("backup_keep", 3))
        except (TypeError, ValueError):
            return 3
        return keep if keep >= 1 else 3

    def get_session_guard_defaults(self) -> dict[str, str]:
        """The Session Guard limits saved as defaults (#395), as stored; empty when none."""
        for node in cx.find_all(self.doc, "session_guard"):
            return cx.attributes(node)
        return {}

    def set_session_guard_defaults(self, limits: dict[str, Any] | None) -> None:
        """Save Session Guard limits as defaults, or forget them (``None`` or empty).

        An optional ``<session_guard>`` element of the root: the shipped templates do not
        carry it, so a configuration without one simply has no defaults.
        """
        for node in cx.find_all(self.doc, "session_guard"):
            cx.remove(self.doc, node)
        if limits:
            node = cx.create_element(self.doc, "session_guard", dict(sorted(limits.items())))
            cx.append(self.doc, cx.root(self.doc), node)
        self.save()

    def get_general_params(self):
        return self.general

    def get_gui_cash_stat_params(self):
        # print(type(self.gui_cash_stats))
        return self.gui_cash_stats

    def get_gui_tour_stat_params(self):
        # print(type(self.gui_tour_stats))
        return self.gui_tour_stats

    def save_gui_cash_stats(self):
        """Saves current gui_cash_stats list to the DOM tree."""
        # Find the <gui_cash_stats> node
        gcs_nodes = cx.find_all(self.doc, "gui_cash_stats")
        if not gcs_nodes:
            # Create if not exists
            root = cx.find_all(self.doc, "FreePokerToolsConfig")[0]
            gcs_node = cx.append(self.doc, root, cx.create_element(self.doc, "gui_cash_stats"))
        else:
            gcs_node = gcs_nodes[0]

        # Remove all children
        cx.clear(self.doc, gcs_node)

        # Add new children
        for col in self.gui_cash_stats:
            # col is [col_name, col_title, disp_all, disp_posn, field_format, field_type, xalignment]
            node = cx.create_element(self.doc, "col", {name: col[i] for i, name in enumerate(_COL_ATTRIBUTES)})
            cx.append(self.doc, gcs_node, node)
