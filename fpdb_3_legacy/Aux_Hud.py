#    Copyright 2011-2012,  Ray E. Barker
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
"""A simple HUD display for FreePokerTools/fpdb HUD."""

from __future__ import annotations

########################################################################
#    Standard Library modules
import contextlib
import json
import logging
import os
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QCloseEvent, QFont, QMouseEvent, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

#    FreePokerTools modules
from fpdb_3_legacy import Aux_Base, Configuration, Hud, Popup, Stats, hud_hand_bookmark
from fpdb_3_legacy.config_hud_layouts import grid_spacing
from fpdb_3_legacy.hud_options_panel import COMPACT_STYLE, HudOptionsPanel, bound_combo, fit_to_content
from fpdb_3_legacy.hud_profiles import HudPositionScope

# The position vocabulary and the position-bound visibility rule live in
# ``hud_situation`` (#298), which the dynamic panel layer also needs. They are
# re-exported here because this is where callers have always imported them, and
# so the two layers cannot disagree about what "B" means.
from fpdb_3_legacy.hud_situation import (  # noqa: F401  # pylint: disable=unused-import
    block_visible,
    block_visible_for,
    is_dynamic_only,
    normalize_position,
)
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.loggingFpdb import get_logger, hud_trace

# logging has been set up in fpdb.py or HUD_main.py, use their settings:
log = get_logger("hud_main")


BlockKey = tuple[int | str, int]
WindowKey = str | BlockKey


class HUDLayoutPositionsStore:
    """On-disk store of user-dragged HUD positions, in canonical coordinates.

    Writes go through a temp file plus os.replace(), with bounded retries for
    the transient locks Windows puts on files (antivirus, search indexer,
    another process mid-read). Every failure is reported to the caller:
    set_position() returns whether the write actually landed, and a file that
    could not be parsed at load time is moved aside instead of being silently
    overwritten by the next save, which would destroy every saved position.
    """

    SAVE_RETRIES = 3
    RETRY_DELAY_S = 0.05

    def __init__(self) -> None:
        self.path = os.path.join(os.path.expanduser("~"), ".fpdb", "HUD_layout_positions.json")
        self.data: dict[str, Any] = {"version": 2, "positions": {}}
        self.load_error = False
        self.load()

    def load(self) -> bool:
        """Read the positions file. Returns False when it exists but cannot be parsed.

        On failure the store stays empty but remembers the failure: save()
        then preserves the unreadable file under a .corrupt name rather than
        replacing it with an empty store.
        """
        if not os.path.exists(self.path):
            self.load_error = False
            return True
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                msg = "positions file is not a JSON object"
                raise ValueError(msg)
            data.setdefault("positions", {})
            self.data = data
            self.load_error = False
            return True
        except Exception:
            self.load_error = True
            log.exception("Error loading HUD layout positions JSON; the file is kept untouched")
            return False

    def save(self) -> bool:
        """Write the store atomically. Returns True only when the file on disk holds the data."""
        for attempt in range(1, self.SAVE_RETRIES + 1):
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                if getattr(self, "load_error", False) and os.path.exists(self.path):
                    # Never overwrite a file we could not parse: move it aside
                    # so the positions in it stay recoverable.
                    aside = f"{self.path}.corrupt"
                    os.replace(self.path, aside)
                    log.warning("Unreadable HUD layout positions file moved to %s", aside)
                temp_path = self.path + ".tmp"
                with open(temp_path, "w", encoding="utf-8") as f:
                    json.dump(self.data, f, indent=2)
                os.replace(temp_path, self.path)
                self.load_error = False
                return True
            except (PermissionError, OSError):
                # Windows locks the file transiently (antivirus, indexer, a
                # second process reading it); retry briefly before giving up.
                if attempt == self.SAVE_RETRIES:
                    log.exception("Error saving HUD layout positions JSON after %d attempts", attempt)
                    return False
                import time  # local import: keeps the module's import block untouched

                time.sleep(self.RETRY_DELAY_S * attempt)
            except Exception:
                log.exception("Error saving HUD layout positions JSON")
                return False
        return False

    @staticmethod
    def _v1_key(site: str, layout: str, stat_set: str, max_seats: int, seat: str | int, block_id: str | int) -> str:
        return f"{site}/{layout}/{stat_set}/{max_seats}/{seat}/{block_id}"

    def get_position(
        self,
        site: str,
        layout: str,
        stat_set: str,
        max_seats: int,
        seat: str | int,
        block_id: str | int,
        *,
        game: str = "all",
        game_type: str = "all",
    ) -> tuple[int, int] | None:
        scope = HudPositionScope(site, game, game_type, max_seats, stat_set, layout)
        positions = self.data.setdefault("positions", {})
        pos = positions.get(scope.key(seat, block_id))
        if pos is None:
            # Version-1 data is an intentionally read-only fallback. The first
            # drag writes an unambiguous v2 entry without assigning this legacy
            # value to every game that happened to share a layout/profile.
            pos = positions.get(self._v1_key(site, layout, stat_set, max_seats, seat, block_id))
        if pos:
            return int(pos.get("x", 0)), int(pos.get("y", 0))
        return None

    def migrate_layout_name(
        self,
        site: str,
        old_layout: str,
        new_layout: str,
        stat_set: str,
        max_seats: int,
    ) -> int:
        """Move positions filed under an old layout name onto the current one.

        Returns how many were moved. Every conversion is made in memory and
        written once, so a HUD starting up costs one file write rather than one
        per block.

        The old entries are removed whether or not they were used, which is
        what ends the collision they came from: they were shared by every
        layout set of the site, so leaving them would keep handing the same
        arrangement to whichever layout happened to have none of its own.

        The claim is recorded rather than inferred from the entries having
        moved, because a layout set genuinely called "default" has nothing to
        move -- the old entries are already under its own name. Without the
        record, any other layout of the site could come along afterwards and
        take them from it.
        """
        scope = f"{site}/{stat_set}/{max_seats}"
        claimed = self.data.setdefault("claimed_layouts", {})
        if scope in claimed:
            return 0

        positions = self.data.setdefault("positions", {})
        prefix = f"{site}/{old_layout}/{stat_set}/{max_seats}/"
        stale = [key for key in positions if key.startswith(prefix)]
        if not stale:
            return 0

        claimed[scope] = new_layout
        moved = 0
        if old_layout != new_layout:
            for key in stale:
                target = f"{site}/{new_layout}/{stat_set}/{max_seats}/{key[len(prefix) :]}"
                if target not in positions:
                    positions[target] = positions[key]
                    moved += 1
                del positions[key]
        self.save()
        return moved

    def set_position(
        self,
        site: str,
        layout: str,
        stat_set: str,
        max_seats: int,
        seat: str | int,
        block_id: str | int,
        x: int,
        y: int,
        *,
        game: str = "all",
        game_type: str = "all",
    ) -> bool:
        """Record a position. Returns False when it could not be persisted."""
        if game == "all" and game_type == "all":
            # Compatibility seam for old callers and, more importantly, for
            # loading files produced by fpdb versions before scoped positions.
            key = self._v1_key(site, layout, stat_set, max_seats, seat, block_id)
        else:
            scope = HudPositionScope(site, game, game_type, max_seats, stat_set, layout)
            key = scope.key(seat, block_id)
            self.data["version"] = 2
        self.data.setdefault("positions", {})[key] = {"x": x, "y": y}
        return self.save()


# Block positions used to be filed under this instead of the layout set's own
# name, because the name was read off a Layout that never had one -- so every
# layout of a site shared one arrangement. An arrangement saved back then is
# moved onto the first layout that opens, once, by migrate_layout_name; see
# SimpleHUD._claim_legacy_block_positions for who gets it and why.
LEGACY_LAYOUT_NAME = "default"

_positions_store: HUDLayoutPositionsStore | None = None


def get_positions_store() -> HUDLayoutPositionsStore:
    global _positions_store
    if _positions_store is None:
        _positions_store = HUDLayoutPositionsStore()
    return _positions_store


# PT4-style item alignment names -> Qt flags.
_ALIGN = {
    "left": Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
    "center": Qt.AlignmentFlag.AlignCenter,
    "right": Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
}


def false_attr(value: Any) -> bool:
    """Return True for XML/config values that explicitly mean false."""
    return str(value).strip().lower() in ("false", "no", "0", "off")


def true_attr(value: Any) -> bool:
    """Return True for XML/config values that explicitly mean true."""
    return str(value).strip().lower() in ("true", "yes", "1", "on")


class SimpleHUD(Aux_Base.AuxSeats):
    """A simple HUD class based on the Aux_Window interface."""

    def __init__(self, hud: Any, config: Any, aux_params: Any) -> None:
        """Initializes the SimpleHUD instance for a poker table.

        This constructor sets up the HUD's configuration, layout, and stat window classes for the table.
        It prepares the stat, popup, and tip arrays based on the current game parameters.

        Args:
            hud: The HUD instance associated with the table.
            config: The configuration object for the HUD.
            aux_params: Additional parameters for HUD customization.
        """
        log.debug("=== SIMPLEHUD __INIT__ CALLED ===")
        #    Save everything you need to know about the hud as attrs.
        #    That way a subclass doesn't have to grab them.
        #    Also, the subclass can override any of these attributes
        super().__init__(hud, config, aux_params)
        self.poker_game = self.hud.poker_game
        self.site_params = self.hud.site_parameters
        self.aux_params = aux_params
        self.game_params = self.hud.supported_games_parameters["game_stat_set"]
        self.max = self.hud.max
        self.nrows = self.game_params.rows
        self.ncols = self.game_params.cols
        self.xpad = self.game_params.xpad
        self.ypad = self.game_params.ypad
        self.xshift = self.site_params["hud_menu_xshift"]
        self.yshift = self.site_params["hud_menu_yshift"]
        self.fgcolor = self.aux_params["fgcolor"]
        self.bgcolor = self.aux_params["bgcolor"]
        self.opacity = self.aux_params["opacity"]
        try:
            self.font_size = int(getattr(self.game_params, "font_size", "") or self.aux_params["font_size"])
        except (TypeError, ValueError):
            self.font_size = int(self.aux_params["font_size"])
        self.font = QFont(self.aux_params["font"], self.font_size)
        self.title_font_scale = self._hud_font_scale(getattr(self.game_params, "title_font_scale", ""), 1.0)
        self.heading_font_scale = self._hud_font_scale(getattr(self.game_params, "heading_font_scale", ""), 1.0)

        # store these class definitions for use elsewhere
        # this is needed to guarantee that the classes in _this_ module
        # are called, and that some other overriding class is not used.

        self.aw_class_window = SimpleStatWindow
        self.aw_class_stat = SimpleStat
        self.aw_class_table_mw = SimpleTableMW
        self.aw_class_label = SimpleLabel

        #    layout is handled by superclass!
        #    retrieve the contents of the stats. popup and tips elements
        #    for future use do this here so that subclasses don't have to bother

        self._build_legacy_grid_arrays()
        self._build_block_layouts()

        # Which positions the player explicitly dragged, so "Save layout"
        # pins only those to the positions store instead of freezing every
        # computed default (which would make later XML edits ineffective).
        # The profile the marks were made under is remembered too: a mark
        # from profile A must not be written under profile B's name.
        self._dragged_block_keys: set[BlockKey] = set()
        self._dragged_classic_slots: set[Any] = set()
        self._dragged_marks_profile: tuple[str, str, int, str | None] | None = None
        # The last room refusal logged, so each is said once, not on every redraw.
        self._positional_refusal_logged: str | None = None
        self._panel_refusal_logged: str | None = None

    @staticmethod
    def _hud_font_scale(value: Any, default: float) -> float:
        try:
            return min(2.0, max(0.5, float(value))) if value not in (None, "") else default
        except (TypeError, ValueError):
            return default

    def _positional_mode(self) -> str:
        """'all' (show every position panel, stacked) or 'current' (only the
        panel matching the live position). Defaults to 'current'.

        Always 'all' at a table of a room whose policy refuses a positional HUD
        (#756): every position panel shows, stacked, so what a seat displays
        does not change with the hand being played. Asked on every update, so
        no profile switch or configuration edit gets around it.
        """
        if self._positional_refusal():
            return "all"
        config_stat_set = getattr(self.config, "stat_sets", {}).get(self.game_params.name)
        for stat_set in (self.game_params, config_stat_set):
            mode = getattr(stat_set, "positional_mode", "") if stat_set is not None else ""
            if mode:
                return str(mode).strip().lower()
        return "current"

    def _room_site(self) -> tuple[str | None, str]:
        """This table's site and the network ``HUD_config.xml`` gives it."""
        from fpdb_3_legacy import hud_room_policy

        site = getattr(getattr(self, "hud", None), "site", None)
        return site, hud_room_policy.network_hint(getattr(self, "config", None), site)

    def _positional_refusal(self) -> str | None:
        """Why this table's room refuses a positional HUD, or None (#756)."""
        try:
            from fpdb_3_legacy import hud_room_policy

            site, network = self._room_site()
            refused = hud_room_policy.why_not("positional_hud", site, network)
        except Exception:  # intentional broad catch: fail closed, never break the HUD
            log.exception("HUD room policy could not be read; position panels shown stacked")
            refused = "the room policy could not be read"
        if refused and refused != getattr(self, "_positional_refusal_logged", None):
            # Said once, not on every redraw.
            log.info("Position panels shown stacked at this %s table: %s", getattr(self.hud, "site", ""), refused)
        self._positional_refusal_logged = refused
        return refused

    # -- context-aware dynamic panels (#298) --------------------------------

    def _panel_resolver(self) -> Any:
        """The panel rules this table's profile enables, or None when it has none.

        Built once per HUD and rebuilt when the stat set changes, because the
        profile is what scopes the rules. A configuration with no panel rules
        -- the shipped default -- yields None, and every caller then takes the
        static path it always did: turning dynamic panels on is what changes
        behaviour, and turning them off is indistinguishable from not having
        them, which is what the issue asks for.

        Configured rules are still None here until the user said yes after
        reading what rooms say about them, and always at a table of a room
        whose policy does not allow them (#647, #756): whatever wrote the
        rules, this is the one place every table asks.
        """
        profile = getattr(self.game_params, "name", "default")
        try:
            from fpdb_3_legacy import dynamic_panels_consent, hud_situation

            configured = self.config.get_hud_panel_rules()
            # Asked before the cache, on every update: a yes given meanwhile
            # applies, and a yes withdrawn -- the answer file deleted -- stops a
            # table that already shows panels.
            site, network = self._room_site()
            refused = (
                dynamic_panels_consent.why_not_at(
                    site,
                    dynamic_panels_consent.consent_path(getattr(self.config, "file", None)),
                    network,
                )
                if configured
                else None
            )
            if refused and refused != getattr(self, "_panel_refusal_logged", None):
                # Said once, not on every redraw.
                log.info("Dynamic HUD panels kept off at this %s table: %s", getattr(self.hud, "site", ""), refused)
            self._panel_refusal_logged = refused
            cached = getattr(self, "_panel_resolver_cache", None)
            if not configured or refused:
                resolver = None
            elif cached is not None and getattr(self, "_panel_resolver_profile", None) == profile:
                return cached
            else:
                resolver = hud_situation.HudSituationResolver(
                    configured,
                    fallback=str(getattr(self.config, "hud_panel_fallback", "") or ""),
                ).for_profile(profile)
        except Exception:  # intentional broad catch: a broken rule set must not break the HUD
            log.exception("Dynamic HUD panels could not be resolved; falling back to the static grid")
            resolver = None
        self._panel_resolver_cache = resolver
        self._panel_resolver_profile = profile
        return resolver

    def _panel_state(self) -> Any:
        """This table's panel memory, created on first use.

        Kept only while the resolver it was made for is the one in force: when
        panels are turned off or refused, the memory goes with them (#647).
        """
        resolver = self._panel_resolver()
        state = getattr(self, "_panel_state_cache", None)
        if resolver is None:
            self._panel_state_cache = None
            return None
        if state is not None and getattr(state, "resolver", None) is resolver:
            return state
        from fpdb_3_legacy import hud_situation

        state = hud_situation.PanelState(resolver, getattr(self.game_params, "name", "default"))
        self._panel_state_cache = state
        return state

    def forget_dynamic_panels(self) -> None:
        """Drop the cached panel memory, after a live-state or profile change."""
        state = getattr(self, "_panel_state_cache", None)
        if state is not None:
            state.forget()

    def dynamic_panel_selection(self, seat: int | str, player_id: Any) -> Any:
        """Which dynamic panels this seat shows right now, or None when disabled.

        None is the answer whenever dynamic panels are off, which is the normal
        case: the caller then applies the position-bound rule it has always
        applied. A seat with no live data is no different from a disabled
        profile -- the static grid stands.
        """
        state = self._panel_state()
        if state is None:
            return None
        pdata = self.hud.stat_dict.get(player_id) if self.hud.stat_dict else None
        if not isinstance(pdata, dict):
            pdata = {}
        try:
            from fpdb_3_legacy import hud_situation

            live = hud_situation.winamax_live_state_for_player(
                pdata,
                self.hud.stat_dict.values() if self.hud.stat_dict else (),
                getattr(self.hud, "live_state", None) or {},
            )
            context = hud_situation.HudSituationContext.from_stat_dict(pdata, live)
            selection, _change = state.update((seat, 0), context, samples=pdata)
            log.debug(
                "Dynamic HUD seat=%s profile=%s context={%s} panels=%s suppressed=%s",
                seat,
                getattr(self.game_params, "name", "default"),
                context.describe(),
                selection.panels,
                selection.suppressed,
            )
            return selection
        except Exception:  # intentional broad catch: a bad rule must not blank a seat
            log.exception("Dynamic panel selection failed for seat %s; using the static grid", seat)
            return None

    # -- analytics-backed cells (#335) --------------------------------------

    def analytics_session(self) -> Any:
        """The analytics cells *this profile* binds, or an empty session.

        Scoped to the active stat set, so a cell another profile declared as
        analytics is never taken over in a profile that has it as a native stat.
        A profile with no analytics-backed cell gets an empty session: every
        ``text_for`` answers ``None`` for its names, and every existing stat keeps
        the path it always took. Cached per profile, like the panel resolver, so a
        stat-set switch rebuilds it.
        """
        profile = str(getattr(self.game_params, "name", "") or "")
        cached = getattr(self, "_analytics_session_cache", None)
        if cached is not None and getattr(self, "_analytics_session_profile", None) == profile:
            return cached
        try:
            from fpdb_3_legacy import hud_analytics_stats

            session = hud_analytics_stats.AnalyticsStatSession.from_config(self.config, stat_set=profile)
        except Exception:  # intentional broad catch: analytics must not cost a HUD its stats
            log.exception("Could not read the analytics-backed HUD cells; those cells will show no data")
            session = None
        self._analytics_session_cache = session
        self._analytics_session_profile = profile
        return session

    def publish_analytics(self, values_by_player: Any) -> None:
        """Adopt the analytics values a finished read batch computed (#335).

        Called on the Qt thread with what the worker already produced, so this
        is a dict assignment and never a query.
        """
        # Built here if the first hand's labels have not refreshed yet: otherwise
        # the opening hand's values would be dropped on a session that does not
        # exist yet, and the cells would show no data for that hand.
        session = self.analytics_session()
        if session is None:
            return
        # Stored, not painted: the seats read it on their next refresh, which is
        # the same refresh that already follows every new hand.
        session.publish(values_by_player or {})

    def _show_hero_hud(self) -> bool:
        """Whether this stat-set should display hero stat windows."""
        config_stat_set = getattr(self.config, "stat_sets", {}).get(self.game_params.name)
        for stat_set in (self.game_params, config_stat_set):
            show_hero = getattr(stat_set, "show_hero_hud", "") if stat_set is not None else ""
            if false_attr(show_hero):
                return False
            if true_attr(show_hero):
                return True
        if getattr(self.game_params, "is_multiblock", False):
            return False
        return True

    def _is_hero_player(self, pdata: dict[str, Any] | None) -> bool:
        """Best-effort hero detection across config aliases and loaded hands."""
        if not pdata:
            return False

        screen_name = str(pdata.get("screen_name", "") or "")
        if not screen_name:
            return False
        screen_name_l = screen_name.lower()

        is_hero_name = getattr(self.config, "is_hero_name", None)
        site_name = getattr(self.hud, "site", "")
        if site_name and is_hero_name is not None and is_hero_name(site_name, screen_name):
            return True

        for site_cfg in getattr(self.config, "supported_sites", {}).values():
            if site_cfg.screen_name and screen_name_l == site_cfg.screen_name.lower():
                return True
            if any(alias and screen_name_l == alias.lower() for alias in getattr(site_cfg, "hero_aliases", [])):
                return True

        hand_hero = getattr(self.hud.hand_instance, "hero", None)
        return bool(hand_hero and screen_name_l == str(hand_hero).lower()) or screen_name_l == "hero"

    def _build_legacy_grid_arrays(self) -> None:
        """Build the classic grid without indexing multi-block coordinates.

        A multi-block stat-set keeps a flat union in ``game_params.stats`` for
        compatibility, but its top-level rows/cols may legitimately be zero.
        Those coordinates belong to the individual blocks and cannot be placed
        in the classic grid.  The block renderer consumes them separately in
        ``_build_block_layouts``.
        """
        self.stats = [[None] * self.ncols for _ in range(self.nrows)]
        self.popups = [[None] * self.ncols for _ in range(self.nrows)]
        self.tips = [[None] * self.ncols for _ in range(self.nrows)]

        for stat_config in self.game_params.stats.values():
            row, col = stat_config.rowcol
            if not (0 <= row < self.nrows and 0 <= col < self.ncols):
                continue
            self.stats[row][col] = stat_config.stat_name
            self.popups[row][col] = stat_config.popup
            self.tips[row][col] = stat_config.tip

    def _build_block_layouts(self) -> None:
        """Build per-block 2D stat/popup/tip arrays for multi-panel rendering.

        A classic single-grid stat-set yields one block (identical to the legacy
        self.stats arrays); a multi-panel stat-set yields one entry per panel.
        """
        self.block_layouts = []
        blocks = getattr(self.game_params, "blocks", None)
        if not blocks:  # very old config object without blocks -> single grid
            blocks = [
                type("B", (), {"label": "", "rows": self.nrows, "cols": self.ncols, "stats": self.game_params.stats})()
            ]
        for blk in blocks:
            nr, nc = blk.rows, blk.cols
            stats = [[None] * nc for _ in range(nr)]
            popups = [[None] * nc for _ in range(nr)]
            tips = [[None] * nc for _ in range(nr)]
            display_labels = [[""] * nc for _ in range(nr)]
            hudcolors = [[""] * nc for _ in range(nr)]
            hudbgcolors = [[""] * nc for _ in range(nr)]
            colorranges = [[None] * nc for _ in range(nr)]
            colspans = [[1] * nc for _ in range(nr)]
            aligns = [[""] * nc for _ in range(nr)]
            for (r, c), st in blk.stats.items():
                if 0 <= r < nr and 0 <= c < nc:
                    stats[r][c] = st.stat_name
                    popups[r][c] = st.popup
                    tips[r][c] = st.tip
                    display_labels[r][c] = getattr(st, "display_label", "")
                    hudcolors[r][c] = getattr(st, "hudcolor", "")
                    hudbgcolors[r][c] = getattr(st, "hudbgcolor", "")
                    colspans[r][c] = getattr(st, "colspan", 1) or 1
                    aligns[r][c] = getattr(st, "align", "") or ""
                    loth, hith = getattr(st, "stat_loth", ""), getattr(st, "stat_hith", "")
                    if loth and hith:
                        colorranges[r][c] = {
                            "loth": loth,
                            "hith": hith,
                            "locolor": getattr(st, "stat_locolor", ""),
                            "midcolor": getattr(st, "stat_midcolor", ""),
                            "hicolor": getattr(st, "stat_hicolor", ""),
                        }
            self.block_layouts.append(
                {
                    "label": blk.label,
                    "position": getattr(blk, "position", ""),
                    # scope/audience/id drive create() (a table block gets one window,
                    # not one per seat) and visibility; they MUST be carried through.
                    "scope": getattr(blk, "scope", "player"),
                    "audience": getattr(blk, "audience", "everyone"),
                    "id": getattr(blk, "id", ""),
                    "bgcolor": getattr(blk, "bgcolor", ""),
                    "fgcolor": getattr(blk, "fgcolor", ""),
                    "bordercolor": getattr(blk, "bordercolor", ""),
                    "title_bgcolor": getattr(blk, "title_bgcolor", ""),
                    "title_fgcolor": getattr(blk, "title_fgcolor", ""),
                    "title_font_scale": getattr(blk, "title_font_scale", 0),
                    "heading_font_scale": getattr(blk, "heading_font_scale", 0),
                    "cell_width": getattr(blk, "cell_width", 0),
                    "x": getattr(blk, "x", 0),
                    "y": getattr(blk, "y", 0),
                    "nrows": nr,
                    "ncols": nc,
                    "stats": stats,
                    "popups": popups,
                    "tips": tips,
                    "display_labels": display_labels,
                    "hudcolors": hudcolors,
                    "hudbgcolors": hudbgcolors,
                    "colorranges": colorranges,
                    "colspans": colspans,
                    "aligns": aligns,
                    "texts": list(getattr(blk, "texts", [])),
                    "hlines": list(getattr(blk, "hlines", [])),
                },
            )

    def refresh_stats_layout(self) -> None:
        """Refreshes the stats layout arrays based on the current game parameters.

        This method updates the layout parameters and repopulates the stats, popups, and tips arrays
        to reflect any changes in the stat set configuration.
        """
        # Update layout parameters from new game_params
        self.nrows = self.game_params.rows
        self.ncols = self.game_params.cols
        self.xpad = self.game_params.xpad
        self.ypad = self.game_params.ypad

        self._build_legacy_grid_arrays()
        self._build_block_layouts()

    def create_contents(self, container: Any, i: int | str) -> None:
        """Create the contents of the specified container.

        This method delegates the creation of contents to the container's create_contents method.

        Args:
            container: The container object whose contents are to be created.
            i: The index or identifier for the contents to be created.
        """
        # this is a call to whatever is in self.aw_class_window but it isn't obvious
        container.create_contents(i)

    def update_contents(self, container: Any, i: int | str) -> None:
        """Update the contents of the specified container.

        This method delegates the update of contents to the container's update_contents method.

        Args:
            container: The container object whose contents are to be updated.
            i: The index or identifier for the contents to be updated.
        """
        # this is a call to whatever is in self.aw_class_window but it isn't obvious
        container.update_contents(i)

    def create_common(self, _x: int = 0, _y: int = 0) -> Any:
        """Create the common table menu window for the HUD.

        This method instantiates and returns the main table menu window for the HUD.

        Args:
            _x: The x-coordinate for positioning (unused).
            _y: The y-coordinate for positioning (unused).

        Returns:
            Any: The created table menu window instance.
        """
        # invokes the simple_table_mw class (or similar)
        self.table_mw = self.aw_class_table_mw(self.hud, aw=self)
        return self.table_mw

    def move_windows(self) -> None:
        """Move all HUD windows to their appropriate positions.

        This method moves both the stat windows and the main table menu window to their updated locations.
        """
        if not self.m_windows:
            return  # not created yet, so no table menu either: the table moved before the first create
        if self._uses_block_windows():
            self._move_block_windows()
            self.table_mw.move_windows()
            return
        super().move_windows()
        #
        # tell our mw that an update is needed (normally on table move)
        # custom code here, because we don't use the ['common'] element
        # to control menu position
        self.table_mw.move_windows()

    def get_id_from_seat(self, seat: int | str) -> int | None:
        """Player id (native int) seated at a visual seat, or None if empty.

        Returns an int so callers can index stat_dict[player_id] directly; the
        dict is int-keyed (see Database.get_stats_from_hand).
        """
        if seat == "common" or seat == "table":
            return None
        # Convert visual seat index to physical seat number
        physical_seat = self.hud.layout.hh_seats[seat]
        # Check authoritative seat_players dictionary first
        if hasattr(self.hud, "seat_players") and self.hud.seat_players:
            player_info = self.hud.seat_players.get(physical_seat)
            if player_info:
                return player_info["player_id"]
        # Fallback to stat_dict
        if self.hud.stat_dict:
            for player_id, player_data in list(self.hud.stat_dict.items()):
                if physical_seat == player_data.get("seat"):
                    return player_id
        return None

    def _uses_block_windows(self) -> bool:
        return len(getattr(self, "block_layouts", [])) > 1

    def _block_offset(self, block_index: int) -> tuple[int, int]:
        blk = self.block_layouts[block_index]
        return int(blk.get("x", 0) or 0), int(blk.get("y", 0) or 0)

    def _block_store_id(self, block_index: int) -> str | int:
        """Stable store identity of a block: its configured ``id`` when it has
        one, else its index.

        The index is only a fallback: a profile that is edited without being
        renamed can reorder or delete its blocks, and an index-keyed position
        would then land on a different panel. Blocks without an id keep the
        historical index behaviour.
        """
        blocks = getattr(self, "block_layouts", None) or []
        if not isinstance(block_index, int) or block_index >= len(blocks):
            return block_index
        return blocks[block_index].get("id") or block_index

    def _hero_display_seat(self) -> int | None:
        fav_seat = self.hud.site_parameters["fav_seat"].get(self.hud.max, 0)
        for key in self.hud.stat_dict:
            if self._is_hero_player(self.hud.stat_dict[key]):
                for seat in range(1, self.hud.max + 1):
                    if self.get_id_from_seat(seat) == key:
                        return seat
        if fav_seat and hasattr(self, "adj"):
            for seat in range(1, self.hud.max + 1):
                if self.adj[seat] == fav_seat:
                    return seat
        return None

    def _hide_seat_for_villain_only(self, seat: int, pdata: dict[str, Any] | None) -> bool:
        if self._show_hero_hud():
            return False
        if self._is_hero_player(pdata):
            return True
        return getattr(self, "hero_display_seat", None) == seat

    def _seat_player_debug(self, seat: int | str) -> tuple[Any, str, Any]:
        if not isinstance(seat, int):
            return None, "", ""
        try:
            player_id = self.get_id_from_seat(seat)
        except (AttributeError, IndexError, KeyError, TypeError):
            log.debug("Unable to resolve HUD player data for seat %s", seat, exc_info=True)
            return None, "", ""
        pdata = self.hud.stat_dict.get(player_id, {}) if player_id is not None and self.hud.stat_dict else {}
        return player_id, str(pdata.get("screen_name", "") or ""), pdata.get("position", "")

    def _log_block_window_position(
        self,
        reason: str,
        seat: int | str,
        block_index: int,
        rel_pos: tuple[int, int],
        abs_pos: tuple[int, int],
        visible: bool | None = None,
    ) -> None:
        player_id, screen_name, player_pos = self._seat_player_debug(seat)
        block = self.block_layouts[block_index]
        msg = (
            f"HUD BOX {reason} table={getattr(self.hud.table, 'key', '')} display_seat={seat} "
            f"layout_seat={self.adj[seat] if (hasattr(self, 'adj') and isinstance(seat, int) and seat < len(self.adj)) else seat} "
            f"player_id={player_id} player={screen_name!r} hand_pos={player_pos!r} "
            f"block={block_index} label={block.get('label', '')!r} block_pos={block.get('position', '')!r} "
            f"rel={rel_pos} abs={abs_pos} visible={visible}"
        )
        # This is per-window placement telemetry, emitted for every seat and
        # every block on each redraw. Keep it available for diagnostics without
        # flooding the WARNING log or hiding actionable warnings.
        log.debug(msg)

        # Log to the dedicated trace log if active
        trace_logger = logging.getLogger("hud_trace")
        if trace_logger.handlers:
            trace_logger.info(msg)

    # -- Single coordinate model -------------------------------------------
    #
    # Block windows are stored in ONE space: "canonical" = unscaled coordinates
    # in the reference-layout space, measured from the table's top-left corner.
    # block_positions[key] and the on-disk positions store both hold canonical
    # values. The only scaling happens at display time, through the single
    # converter _canonical_to_screen(); its inverse is _screen_to_canonical().
    # Because the reference dimensions are frozen once (never the live, mutated
    # layout size), a resize A->B->A round-trips a window back to exactly A.

    def _ensure_reference(self) -> None:
        """Freeze the reference layout geometry once, from the config layout.

        Shared with Hud.resize_windows via hud.ref_layout_*, so both the resize
        path and the block windows divide by the same stable denominator. The
        locations and common are frozen too (not just the size), so seat anchors
        read back from ref_layout_locations stay in the unscaled reference space
        even after the live layout has been scaled or dragged.
        """
        hud = self.hud
        if not getattr(hud, "ref_layout_width", None):
            hud.ref_layout_width = getattr(hud.layout, "width", None) or 792
            hud.ref_layout_height = getattr(hud.layout, "height", None) or 546
        if not getattr(hud, "ref_layout_locations", None):
            location = getattr(hud.layout, "location", None)
            if location is not None:
                # list() is enough: the entries are immutable (int, int) tuples
                hud.ref_layout_locations = list(location)
        if getattr(hud, "ref_layout_common", None) is None:
            common = getattr(hud.layout, "common", None)
            if common is not None:
                hud.ref_layout_common = common

    @property
    def scale_factors(self) -> tuple[float, float]:
        self._ensure_reference()
        ref_w = self.hud.ref_layout_width or 792
        ref_h = self.hud.ref_layout_height or 546
        table_w = self.hud.table.width or ref_w
        table_h = self.hud.table.height or ref_h
        return float(table_w) / ref_w, float(table_h) / ref_h

    def _table_origin(self) -> tuple[int, int]:
        table_x = self.hud.table.x if self.hud.table.x is not None else 0
        table_y = self.hud.table.y if self.hud.table.y is not None else 0
        return max(0, table_x), max(0, table_y)

    def _canonical_to_screen(self, canon: tuple[int, int]) -> tuple[int, int]:
        """Convert a canonical block position to an absolute screen position.

        The screen clamp here is display-only and is never fed back into the
        stored canonical value.
        """
        x_scale, y_scale = self.scale_factors
        table_x, table_y = self._table_origin()
        screen_x = int(round(canon[0] * x_scale)) + table_x
        screen_y = int(round(canon[1] * y_scale)) + table_y
        return Aux_Base.clamp_to_screen(screen_x, screen_y)

    def _screen_to_canonical(self, abs_x: int, abs_y: int) -> tuple[int, int]:
        """Inverse of _canonical_to_screen, without the display-only clamp."""
        x_scale, y_scale = self.scale_factors
        table_x, table_y = self._table_origin()
        return (
            int(round((abs_x - table_x) / x_scale)),
            int(round((abs_y - table_y) / y_scale)),
        )

    def _default_canonical(self, key: BlockKey) -> tuple[int, int]:
        """Layout-default canonical position for a block that has never moved."""
        seat, block_index = key
        offset_x, offset_y = self._block_offset(block_index)
        if seat == "table":
            return (offset_x, offset_y)
        anchor_x, anchor_y = getattr(self, "_seat_anchor_ref", {}).get(seat, (0, 0))
        if self._positional_mode() == "all":
            # The imported x/y offsets assume one panel is shown at a time. When
            # showing them all, lay the player blocks out as a clean vertical
            # stack instead (a starting layout; the user can drag to fine-tune,
            # and drags persist and override this).
            return (anchor_x, anchor_y + self._stack_offset(block_index))
        if self.block_layouts[block_index].get("position") == "dynamic" and not (offset_x or offset_y):
            # Only one contextual block is visible at a time, but the static
            # core stays visible. An unpositioned dynamic block used to land
            # exactly on top of the core, making a working selection look
            # permanently static. Keep the two panels apart by default while
            # preserving explicit offsets and user-dragged positions.
            reference_height = getattr(self.hud, "ref_layout_height", None) or 546
            gap = -96 if anchor_y > reference_height * 0.55 else 96
            return (anchor_x, anchor_y + gap)
        return (anchor_x + offset_x, anchor_y + offset_y)

    def _stack_offset(self, block_index: int) -> int:
        """Cumulative height of the player blocks laid out before this one, so
        'all'-mode blocks stack vertically without overlapping. Heights are
        estimated from each block's grid row count (drag corrects any drift)."""
        row_px, title_px, pad_px = 15, 18, 5
        offset = 0
        for i in range(block_index):
            b = self.block_layouts[i]
            if b.get("scope") == "table":
                continue
            offset += int(b.get("nrows", 1) or 1) * row_px + (title_px if b.get("label") else 0) + pad_px
        return offset

    def _layout_name(self) -> str:
        """Name of the layout set this table draws with.

        It lives on the layout *set*, not on the per-size Layout that Hud
        deepcopies out of it: that one carries max, width, height, locations
        and nothing else. Reading it off the copy answered the literal
        "default" for every table, which collapsed fourteen shipped layout
        sets onto one set of stored block positions.
        """
        return getattr(getattr(self.hud, "layout_set", None), "name", "default")

    def _stat_set_signature(self) -> str | None:
        """Content signature of the active profile, for cache invalidation.

        Best-effort: a config that cannot answer just means the block-position
        cache is keyed by name only, as before.
        """
        sig_fn = getattr(getattr(self, "config", None), "stat_set_signature", None)
        if callable(sig_fn):
            try:
                return sig_fn(getattr(self.game_params, "name", "default"))
            except Exception:  # intentional broad catch: signature is best-effort
                log.debug("Could not compute the stat-set signature", exc_info=True)
                return None
        return None

    def _block_profile(self) -> tuple[str, str, int, str | None]:
        """What a remembered block position belongs to.

        Block keys are (seat, block index), which mean different things under a
        different stat set: block 2 of one profile is not block 2 of another.
        The content signature is part of the identity too, so an edit of the
        profile that keeps its name (reordered blocks, changed offsets) still
        invalidates positions remembered for the previous content.
        """
        return (
            self._layout_name(),
            getattr(self.game_params, "name", "default"),
            self.hud.max,
            self._stat_set_signature(),
        )

    def _keep_block_positions_for_this_table(self) -> None:
        """Carry this table's own block positions across a rebuild of its windows.

        The windows are rebuilt often -- twice on creation, on a seat-count
        change, on a table-local stat-set switch -- and each rebuild used to
        start from nothing and re-seed every block from the shared positions
        store. That store is keyed by site, layout, stat set and table size but
        not by table, so a second table of the same game would come back
        wearing the positions someone had just dragged on the first one.

        A classic single-window HUD does not have this problem because its
        positions come from a layout Hud deepcopies per table. This is the same
        rule: what the player moved on this table stays on this table, and the
        shared store only seeds blocks this table has no position for yet.

        The positions are dropped when the profile changes -- by name or by
        content -- since the keys no longer describe the same blocks.
        """
        profile = self._block_profile()
        if getattr(self, "_block_positions_profile", None) != profile or not hasattr(self, "block_positions"):
            self.block_positions: dict[BlockKey, tuple[int, int]] = {}
            self._block_positions_profile = profile

    def _note_dragged(self, *, block_key: BlockKey | None = None, classic_slot: Any = None) -> None:
        """Record an explicit drag under the current profile identity.

        Marks left over from a different profile (different name or different
        content) are dropped first, so a drag made under profile A is never
        persisted under profile B's name by save_layout() -- which would pin
        a computed default of B the player never customized there.
        """
        profile = self._block_profile()
        if getattr(self, "_dragged_marks_profile", None) != profile:
            self._dragged_block_keys = set()
            self._dragged_classic_slots = set()
            self._dragged_marks_profile = profile
        if block_key is not None:
            self._dragged_block_keys.add(block_key)
        if classic_slot is not None:
            self._dragged_classic_slots.add(classic_slot)

    def _canonical_for(self, key: BlockKey) -> tuple[int, int]:
        """Canonical position for a block window.

        Priority: this table's established position, then the shared persisted
        layout default, then the computed layout default. This keeps another
        table's later drag from repositioning an already-open multi-box HUD,
        while fresh tables still inherit the last saved layout.
        """
        if key in self.block_positions:
            return self.block_positions[key]

        seat, block_index = key
        stored = self._stored_position(seat, block_index)
        if stored is not None:
            return stored
        return self._default_canonical(key)

    def _stored_position(self, seat: int | str, block_index: int) -> tuple[int, int] | None:
        """A block's saved position, if one was ever saved.

        Looked up under the block's stable id when it has one, with the
        historical index-keyed entry as a read-only fallback so positions
        saved before a block gained its id still apply.
        """
        game = getattr(self.hud, "poker_game", "all")
        game_type = getattr(self.hud, "game_type", "all")
        kwargs = {
            "game": game if isinstance(game, str) else "all",
            "game_type": game_type if isinstance(game_type, str) else "all",
        }
        store = get_positions_store()
        block_id = self._block_store_id(block_index)
        args = (
            self.hud.site,
            self._layout_name(),
            getattr(self.game_params, "name", "default"),
            self.hud.max,
            seat,
            block_id,
        )
        try:
            position = store.get_position(*args, **kwargs)  # type: ignore[arg-type]
        except TypeError:
            position = store.get_position(*args)
        if position is None and block_id != block_index:
            args = (*args[:5], block_index)
            try:
                position = store.get_position(*args, **kwargs)  # type: ignore[arg-type]
            except TypeError:
                position = store.get_position(*args)
        return position

    def _claim_legacy_block_positions(self) -> None:
        """Take over the blocks saved before layouts were told apart.

        Until the layout name was read off the layout set, every layout of a
        site filed its blocks under the literal "default", so they all read and
        wrote one another's. Players who arranged their HUD have their work in
        there, and it has to reach the layout they use rather than be dropped.

        There is one such arrangement and there may be several layout sets, so
        somebody has to be given it: the first layout that opens takes it, and
        the shared entries go. Any other layout starts from its computed places
        -- which is the point, since what it had before was not its own.
        """
        layout_name = self._layout_name()
        moved = get_positions_store().migrate_layout_name(
            self.hud.site,
            LEGACY_LAYOUT_NAME,
            layout_name,
            getattr(self.game_params, "name", "default"),
            self.hud.max,
        )
        if moved:
            log.info("Moved %d saved block position(s) onto layout %s", moved, layout_name)

    def _persist_position_override(self, seat: Any, position: tuple[int, int]) -> bool:
        """Persist classic HUD drags in the same scoped v2 store as blocks.

        Returns whether the write landed on disk; False lets the base class
        fall back to writing the shared XML layout instead of losing the drag.
        """
        if self._uses_block_windows():
            return False
        shared = getattr(getattr(self.hud, "layout_set", None), "layout", {}).get(self.hud.max)
        canonical = self._to_shared_layout_space(position, shared) if shared is not None else position
        stat_set = getattr(self.game_params, "name", "default")
        game = getattr(self.hud, "poker_game", "all")
        game_type = getattr(self.hud, "game_type", "all")
        self._note_dragged(classic_slot=seat)
        persisted = get_positions_store().set_position(
            self.hud.site,
            self._layout_name(),
            stat_set,
            self.hud.max,
            seat,
            "classic",
            canonical[0],
            canonical[1],
            game=game if isinstance(game, str) else "all",
            game_type=game_type if isinstance(game_type, str) else "all",
        )
        if not persisted:
            log.warning("Classic HUD position for seat %s kept in memory but not persisted to disk", seat)
        return persisted

    def _apply_classic_position_overrides(self) -> None:
        """Overlay scoped user positions on top of the shipped XML layout.

        The overrides are written into the frozen reference as well as the
        live layout: Hud.resize_windows() rebuilds layout.location from
        ref_layout_locations, so an override present only in the live layout
        would be wiped by the next table move/resize.
        """
        store = get_positions_store()
        stat_set = getattr(self.game_params, "name", "default")
        game = getattr(self.hud, "poker_game", "all")
        game_type = getattr(self.hud, "game_type", "all")
        kwargs = {
            "game": game if isinstance(game, str) else "all",
            "game_type": game_type if isinstance(game_type, str) else "all",
        }
        ref_locations = getattr(self.hud, "ref_layout_locations", None)
        for seat in range(1, self.hud.max + 1):
            position = store.get_position(
                self.hud.site, self._layout_name(), stat_set, self.hud.max, seat, "classic", **kwargs
            )
            if position is not None:
                self.hud.layout.location[seat] = position
                if ref_locations is not None and 0 <= seat < len(ref_locations):
                    ref_locations[seat] = position
        common = store.get_position(
            self.hud.site, self._layout_name(), stat_set, self.hud.max, "common", "classic", **kwargs
        )
        if common is not None:
            self.hud.layout.common = common
            if getattr(self.hud, "ref_layout_common", None) is not None:
                self.hud.ref_layout_common = common

    def create(self) -> None:
        """Create classic one-window seats or PT4-style one-window-per-block seats."""
        if not self._uses_block_windows():
            # Freeze the reference before scaling anything, so the JSON
            # overrides below land in both the live layout and the frozen
            # reference that resize_windows() rebuilds from.
            self._ensure_reference()
            self._apply_classic_position_overrides()
            super().create()
            return

        log.debug("=== SIMPLEHUD MULTI-BLOCK CREATE() METHOD CALLED ===")
        self.adj = self.adj_seats()
        self.hero_display_seat = self._hero_display_seat()
        # Same reason as the classic path: rebinding m_windows here would
        # orphan the previous block windows on screen for good. See
        # AuxSeats._discard_previous_windows.
        self._discard_previous_windows()
        self._keep_block_positions_for_this_table()
        self._claim_legacy_block_positions()
        # Unscaled reference seat anchors, captured once. Read from the frozen
        # reference (not the live layout.location, which resize_windows
        # rescales) so canonical defaults stay stable across resizes and
        # rebuilds -- reading them off the live layout after a resize made a
        # rebuild apply the scale factor a second time.
        self._seat_anchor_ref: dict[int, tuple[int, int]] = {}
        self._ensure_reference()
        ref_locations = getattr(self.hud, "ref_layout_locations", None)
        ref_common = getattr(self.hud, "ref_layout_common", None)
        live_locations = getattr(self.hud.layout, "location", None)
        anchor_source = ref_locations if ref_locations is not None else live_locations
        if anchor_source is None:
            anchor_source = [(0, 0)] * (self.hud.max + 1)

        x, y = ref_common if ref_common is not None else getattr(self.hud.layout, "common", (0, 0))
        self.m_windows["common"] = self.create_common(x, y)
        self.hud.layout.common = self.create_scale_position(x, y)

        # Create player seat windows
        for seat in range(1, self.hud.max + 1):
            anchor = anchor_source[self.adj[seat]]
            self._seat_anchor_ref[seat] = anchor
            self.positions[seat] = self.create_scale_position(*anchor)
            for block_index, blk in enumerate(self.block_layouts):
                if blk.get("scope") == "table":
                    continue
                self._create_block_window((seat, block_index), seat)

        # Create table-scoped windows
        for block_index, blk in enumerate(self.block_layouts):
            if blk.get("scope") != "table":
                continue
            self._create_block_window(("table", block_index), "table")

        self.m_windows["common"].create()
        self.hud.table.topify(self.m_windows["common"])
        if not self.uses_timer:
            self.m_windows["common"].show()

    def _create_block_window(self, key: BlockKey, seat: int | str) -> None:
        """Create one block window and place it via the single coordinate model."""
        block_index = key[1]
        blk = self.block_layouts[block_index]
        canon = self._canonical_for(key)
        self.block_positions[key] = canon

        window = self.aw_class_window(self, seat)
        window.block_index = block_index
        window.block_key = key
        self.m_windows[key] = window

        screen_x, screen_y = self._canonical_to_screen(canon)
        window.move(screen_x, screen_y)
        window._pos_gen = getattr(self.hud, "geometry_generation", 0)
        reason = "create-table" if seat == "table" else "create"
        self._log_block_window_position(reason, seat, block_index, canon, (screen_x, screen_y))
        if "opacity" in self.params:
            window.setWindowOpacity(float(self.params["opacity"]))
        try:
            self.create_contents(window, seat)
            window.create()
            self.hud.table.topify(window)
            self.update_contents(window, seat)
        except Exception:
            # Isolate a failing block so the other windows still get built.
            log.exception(
                "HUD create: block key=%r label=%r failed; skipping it",
                key,
                blk.get("label", ""),
            )

    def _move_block_windows(self) -> None:
        table_x, table_y = self._table_origin()
        for key, window in list(self.m_windows.items()):
            if key == "common":
                common_x = self.hud.layout.common[0] + table_x
                common_y = self.hud.layout.common[1] + table_y
                clamped_x, clamped_y = Aux_Base.clamp_to_screen(common_x, common_y)
                Aux_Base.move_if_needed(window, clamped_x, clamped_y)
                continue

            if not isinstance(key, tuple):
                log.warning("Ignoring unexpected HUD window key: %r", key)
                continue

            seat, block_index = key
            canon = self._canonical_for(key)
            screen_x, screen_y = self._canonical_to_screen(canon)
            Aux_Base.move_if_needed(window, screen_x, screen_y)
            window._pos_gen = getattr(self.hud, "geometry_generation", 0)
            self._log_block_window_position("move", seat, block_index, canon, (screen_x, screen_y))

    def resize_windows(self) -> None:
        if not self._uses_block_windows():
            super().resize_windows()
            return
        if not self.m_windows:
            return  # not created yet; create() will place every block itself
        for seat in range(1, self.hud.max + 1):
            self.positions[seat] = self.hud.layout.location[self.adj[seat]]
        self.positions["common"] = self.hud.layout.common
        self.move_windows()

    def _block_label(self, key: WindowKey) -> str:
        """Human-readable name for an m_windows key, for diagnostics."""
        if key == "common":
            return "common"
        if isinstance(key, tuple):
            return self.block_layouts[key[1]].get("label", "") or f"block#{key[1]}"
        return str(key)

    def refresh_stats(self, hand_id: Any) -> None:
        """Redraw the stat windows from the statistics now on the hud.

        This is the statistics HUD, so a refresh is exactly what it draws: the
        seat windows read hud.stat_dict when they redraw and take no notice of
        which hand asked.
        """
        self.update_gui(hand_id)

    def update_gui(self, _new_hand_id: Any) -> None:
        if not self._uses_block_windows():
            super().update_gui(_new_hand_id)
            return
        windows = list(self.m_windows.items())
        expected = len(windows)
        updated = 0
        failed = 0
        for key, window in windows:
            try:
                self.update_contents(window, key if key == "common" else key[0])
                if isinstance(key, tuple):
                    seat, block_index = key
                    rel_pos = self.block_positions.get(key, self.positions.get(seat, (0, 0)))
                    if rel_pos is None:
                        rel_pos = (0, 0)
                    abs_pos = (window.pos().x(), window.pos().y())
                    self._log_block_window_position("update", seat, block_index, rel_pos, abs_pos, window.isVisible())
                updated += 1
            except Exception:
                # Isolate the failing window: name it, then carry on so one bad
                # block can't stop every other window from refreshing (which is
                # what made stats and names look frozen across the whole table).
                failed += 1
                log.exception(
                    "HUD update_gui: window key=%r label=%r failed for hand %s; skipping it",
                    key,
                    self._block_label(key),
                    _new_hand_id,
                )
        hud_trace(
            "update_gui: %d/%d windows updated (%d failed) for hand %s",
            updated,
            expected,
            failed,
            _new_hand_id,
        )

    def configure_event_cb(self, widget: Aux_Base.SeatWindow, i: int | str | tuple[int, int]) -> None:
        block_index = getattr(widget, "block_index", None)
        if block_index is None:
            if isinstance(i, (int, str)):
                super().configure_event_cb(widget, i)
            return
        seat = widget.seat
        if seat is None:
            log.warning("Ignoring block position update without a seat identifier")
            return
        new_abs_position = widget.pos()
        # Persist the canonical position derived from the actual (unclamped) drop
        # point, via the single inverse converter. Only this (seat, block) key is
        # written, so dragging one window never disturbs another seat's blocks.
        canonical_x, canonical_y = self._screen_to_canonical(new_abs_position.x(), new_abs_position.y())

        store = get_positions_store()
        layout_name = self._layout_name()
        stat_set = getattr(self.game_params, "name", "default")
        game = getattr(self.hud, "poker_game", "all")
        game_type = getattr(self.hud, "game_type", "all")
        block_id = self._block_store_id(block_index)
        args = (self.hud.site, layout_name, stat_set, self.hud.max, seat, block_id, canonical_x, canonical_y)
        kwargs = {
            "game": game if isinstance(game, str) else "all",
            "game_type": game_type if isinstance(game_type, str) else "all",
        }
        try:
            persisted = store.set_position(*args, **kwargs)  # type: ignore[arg-type]
        except TypeError:
            persisted = store.set_position(*args)
        if not persisted:
            log.warning(
                "Block position for seat %s block %r kept in memory but not persisted to disk",
                seat,
                block_id,
            )

        self._note_dragged(block_key=(seat, block_index))
        self.block_positions[(seat, block_index)] = (canonical_x, canonical_y)
        self._propagate_block_position(seat, block_index, (canonical_x, canonical_y))
        self._log_block_window_position(
            "drag-save", seat, block_index, (canonical_x, canonical_y), (new_abs_position.x(), new_abs_position.y())
        )

    def _propagate_block_position(self, seat: int | str, block_index: int, position: tuple[int, int]) -> None:
        """Mirror a block drag only to open HUDs with the exact same scope."""
        parent = getattr(self.hud, "parent", None)
        source_scope = getattr(self.hud, "position_scope", None)
        if source_scope is None:
            return  # no identity to match on; see AuxSeats._propagate_to_open_huds
        for other_hud in list(getattr(parent, "hud_dict", {}).values()):
            if other_hud is self.hud or getattr(other_hud, "position_scope", None) != source_scope:
                continue
            for aux in getattr(other_hud, "aux_windows", []):
                if not isinstance(aux, SimpleHUD) or not aux._uses_block_windows():
                    continue
                key = (seat, block_index)
                aux.block_positions[key] = position
                window = getattr(aux, "m_windows", {}).get(key)
                if window is not None:
                    x, y = aux._canonical_to_screen(position)
                    window.move(x, y)

    def save_layout(self, *_args: Any) -> None:
        """Save the current HUD layout configuration.

        Only positions the player actually dragged are pinned to the positions
        store: writing every computed default would freeze them into the JSON,
        after which edits of the XML offsets would never show up. Profile
        definitions (block x/y offsets) are deliberately NOT rewritten here --
        they belong to the profile in HUD_config.xml, and the renderer's
        block_layouts never change, so rewriting them could only resurrect
        stale values over newer XML edits.
        """
        if isinstance(getattr(self.hud, "position_scope", None), HudPositionScope):
            marks_current = getattr(self, "_dragged_marks_profile", None) == self._block_profile()
            dragged_blocks: set[Any] = getattr(self, "_dragged_block_keys", set()) if marks_current else set()
            dragged_slots: set[Any] = getattr(self, "_dragged_classic_slots", set()) if marks_current else set()
            if self._uses_block_windows():
                store = get_positions_store()
                stat_set = getattr(self.game_params, "name", "default")
                for (seat, block_index), position in self.block_positions.items():
                    if (seat, block_index) not in dragged_blocks:
                        continue  # not dragged: the XML default stays authoritative
                    persisted = store.set_position(
                        self.hud.site,
                        self._layout_name(),
                        stat_set,
                        self.hud.max,
                        seat,
                        self._block_store_id(block_index),
                        position[0],
                        position[1],
                        game=self.hud.poker_game,
                        game_type=self.hud.game_type,
                    )
                    if not persisted:
                        log.warning("Block position %s/%s not persisted to disk", seat, block_index)
            else:
                for display_seat, position in self.positions.items():
                    slot = "common" if display_seat == "common" else self.adj[int(display_seat)]
                    if slot not in dragged_slots:
                        continue  # not dragged: the XML default stays authoritative
                    if not self._persist_position_override(slot, position):
                        log.warning("Classic position for slot %s not persisted to disk", slot)
            log.info("Scoped HUD layout saved successfully")
            return

        new_locs = {self.adj[int(i)]: ((pos[0]), (pos[1])) for i, pos in list(self.positions.items()) if i != "common"}
        log.info("Saving layout for %s-max table: %s", self.hud.max, new_locs)
        self.config.save_layout_set(
            self.hud.layout_set,
            self.hud.max,
            new_locs,
            self.hud.table.width,
            self.hud.table.height,
        )
        log.info("Layout saved successfully")


class SimpleStatWindow(Aux_Base.SeatWindow):
    """Simple window class for stat windows."""

    def __init__(self, aw: Any | None = None, seat: Any | None = None) -> None:
        """Initializes the SimpleStatWindow for a specific seat.

        This constructor sets up the stat window, initializes the popup count, and sets the window title.

        Args:
            aw: The auxiliary HUD object providing context and configuration.
            seat: The seat number associated with this stat window.
        """
        super().__init__(aw, seat)
        self.popup_count = 0
        self.setWindowTitle(_("HUD - stats"))

    # button_release_left is inherited from Aux_Base.SeatWindow: it releases the
    # drag grab and, only if the window actually moved, calls configure_event_cb
    # (which resolves the block from widget.block_index). Overriding it here used
    # to persist on every click, filling the position store with stale offsets.

    def button_release_right(self, event: Any) -> None:  # show pop up
        """Show a popup window with detailed statistics when the right mouse button is released.

        This method displays a popup with additional stat information for the widget under the cursor,
        provided the widget contains stats and no other popup is currently active.

        Args:
            event: The mouse event triggering the popup.
        """
        widget = self.childAt(event.pos())

        if (
            widget
            and hasattr(widget, "stat_dict")
            and widget.stat_dict
            and self.popup_count == 0
            and hasattr(widget, "aw_popup")
            and widget.aw_popup
        ):
            # do not popup on empty blocks or if one is already active
            pu = Popup.popup_factory(
                seat=widget.aw_seat,
                stat_dict=widget.stat_dict,
                win=self,
                pop=self.aw.config.popup_windows[widget.aw_popup],
                hand_instance=self.aw.hud.hand_instance,
                config=self.aw.config,
                anchor_widget=widget,
            )
            pu.setStyleSheet(
                f"QWidget{{background:{self.aw.bgcolor};color:{self.aw.fgcolor};}}QToolTip{{}}",
            )

    def create_contents(self, _i: int) -> None:
        """Create and lay out the stat widgets for the stat window.

        This method initializes the grid layout and populates it with stat widgets for each row and column.
        """
        self.setStyleSheet(
            f"QWidget{{background:{self.aw.bgcolor};color:{self.aw.fgcolor};}}QToolTip{{}}",
        )
        # A seat window stacks one grid per PT4-style panel ("block"). The classic
        # single-grid layout is simply a one-block stack, so behaviour is
        # unchanged for existing configs.
        outer = QVBoxLayout()
        outer.setContentsMargins(2, 2, 2, 2)
        outer.setSpacing(3)
        self.setLayout(outer)

        all_blocks = getattr(self.aw, "block_layouts", None) or [
            {
                "label": "",
                "position": "",
                "nrows": self.aw.nrows,
                "ncols": self.aw.ncols,
                "bgcolor": "",
                "fgcolor": "",
                "bordercolor": "",
                "title_bgcolor": "",
                "title_fgcolor": "",
                "hudcolors": [[""] * self.aw.ncols for _ in range(self.aw.nrows)],
                "hudbgcolors": [[""] * self.aw.ncols for _ in range(self.aw.nrows)],
                "stats": self.aw.stats,
                "popups": self.aw.popups,
                "tips": self.aw.tips,
            },
        ]
        multi = len(all_blocks) > 1
        block_index = getattr(self, "block_index", None)
        blocks = [all_blocks[block_index]] if block_index is not None else all_blocks
        self.stat_boxes = []  # one 2D array of SimpleStat per block
        self.block_widgets = []  # (container widget, block metadata) per block, for show/hide
        for blk in blocks:
            container = QWidget()
            if multi:
                panel_bg = blk.get("bgcolor") or "rgba(0, 0, 0, 178)"
                panel_fg = blk.get("fgcolor") or self.aw.fgcolor
                border = blk.get("bordercolor") or panel_fg
                container.setStyleSheet(
                    "QWidget{"
                    f"background: {panel_bg};"
                    f"border: 1px solid {border};"
                    "}"
                    "QLabel{"
                    "border: 0;"
                    "background: transparent;"
                    f"color: {panel_fg};"
                    "padding: 0px 3px;"
                    "}"
                )
            cl = QVBoxLayout(container)
            if multi:
                cl.setContentsMargins(2, 1, 2, 2)
            else:
                cl.setContentsMargins(0, 0, 0, 0)
            cl.setSpacing(0 if multi else 1)
            if multi and blk["label"]:
                title = self.aw.aw_class_label(blk["label"])
                title.setAlignment(Qt.AlignmentFlag.AlignCenter)
                title_font = QFont(self.aw.font)
                title_scale = blk.get("title_font_scale") or getattr(self.aw, "title_font_scale", 1.0)
                title_font.setPointSize(max(6, round(self.aw.font.pointSize() * title_scale)))
                title.setFont(title_font)
                title.setToolTip(blk["label"])
                title_bg = blk.get("title_bgcolor") or blk.get("bordercolor") or panel_fg
                title_fg = blk.get("title_fgcolor") or self.aw.bgcolor
                title.setStyleSheet(
                    f"background: {title_bg};color: {title_fg};font-weight: 700;padding: 0px 3px;border: 0;"
                )
                cl.addWidget(title)
            grid = QGridLayout()
            column_gap, row_gap = grid_spacing(
                getattr(self.aw, "xpad", 0), getattr(self.aw, "ypad", 0), multi_panel=multi
            )
            grid.setHorizontalSpacing(column_gap)
            grid.setVerticalSpacing(row_gap)
            grid.setContentsMargins(1 if multi else 0, 1 if multi else 0, 1 if multi else 0, 0)
            box: list[list[SimpleStat | EmptyStat | None]] = [[None] * blk["ncols"] for _ in range(blk["nrows"])]
            btexts = blk.get("texts", [])
            # When the panel carries explicit PT4 text items (column/row headers,
            # captions) render them at their grid positions; otherwise fall back to
            # the per-stat tip-as-header mode.
            show_headers = multi and not btexts and any(tip for row in blk["tips"] for tip in row)
            header_font = QFont(self.aw.font)
            heading_scale = blk.get("heading_font_scale") or getattr(self.aw, "heading_font_scale", 1.0)
            header_font.setPointSize(max(5, round(self.aw.font.pointSize() * heading_scale)))
            for t in btexts:
                tr, tc = t["rowcol"]
                if not (0 <= tr < blk["nrows"] and 0 <= tc < blk["ncols"]):
                    continue
                tlabel = self.aw.aw_class_label(t.get("label", ""))
                tlabel.setAlignment(Qt.AlignmentFlag.AlignCenter)
                tlabel.setFont(header_font if multi else self.aw.font)
                if multi:
                    tlabel.setWordWrap(True)
                    tlabel.setToolTip(t.get("label", ""))
                t_fg = t.get("fgcolor") or ""
                t_bg = t.get("bgcolor") or ""
                tlabel.setStyleSheet(
                    "font-weight:700;padding:0px 2px;border:0;"
                    + (f"color:{t_fg};" if t_fg else "")
                    + (f"background:{t_bg};" if t_bg else ""),
                )
                grid.addWidget(tlabel, tr, tc, 1, max(1, int(t.get("colspan", 1))))
            for r in range(blk["nrows"]):
                for c in range(blk["ncols"]):
                    grid_row = r * 2 if show_headers else r
                    if show_headers:
                        full_tip = blk["tips"][r][c] or ""
                        display_labels = blk.get("display_labels") or []
                        display_label = (
                            display_labels[r][c] if r < len(display_labels) and c < len(display_labels[r]) else ""
                        )
                        label = self.aw.aw_class_label(display_label or full_tip)
                        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                        label.setFont(header_font)
                        label.setWordWrap(True)
                        label.setToolTip(full_tip)
                        label.setStyleSheet("font-weight: 700; padding: 0px 2px;")
                        grid.addWidget(label, grid_row, c)
                    stat_name = blk["stats"][r][c]
                    if stat_name:
                        cranges = blk.get("colorranges")
                        cr = cranges[r][c] if cranges else None
                        stat_widget = self.aw.aw_class_stat(
                            stat_name,
                            seat=self.seat,
                            popup=blk["popups"][r][c],
                            aw=self.aw,
                            colors=cr,
                        )
                        box[r][c] = stat_widget
                        if blk["hudcolors"][r][c] or blk["hudbgcolors"][r][c]:
                            stat_widget.set_color(fg=blk["hudcolors"][r][c], bg=blk["hudbgcolors"][r][c])
                        span = max(1, (blk.get("colspans") or [[1]])[r][c] if blk.get("colspans") else 1)
                        align = (blk.get("aligns") or [[""]])[r][c] if blk.get("aligns") else ""
                        if align:
                            stat_widget.widget.setAlignment(_ALIGN.get(align, Qt.AlignmentFlag.AlignCenter))
                        grid.addWidget(stat_widget.widget, grid_row + 1 if show_headers else grid_row, c, 1, span)
                        stat_widget.widget.setFont(self.aw.font)
                        if multi:
                            stat_widget.widget.setMinimumWidth(blk.get("cell_width") or 20)
                    elif not btexts:
                        # Keep empty placeholders only in the legacy (no-text) mode;
                        # with text items the empty cells are intentional spacing.
                        empty_stat = EmptyStat(aw=self.aw)
                        box[r][c] = empty_stat
                        grid.addWidget(empty_stat.widget, grid_row + 1 if show_headers else grid_row, c)
                        empty_stat.widget.setFont(self.aw.font)
                    else:
                        box[r][c] = EmptyStat(aw=self.aw)
            # Horizontal-line separators (PT4 "Horz Line" items).
            for h in blk.get("hlines", []):
                hr, hc = h["rowcol"]
                if not (0 <= hr < blk["nrows"]):
                    continue
                line = QFrame()
                line.setFrameShape(QFrame.Shape.HLine)
                line.setFrameShadow(QFrame.Shadow.Plain)
                color = h.get("color") or self.aw.fgcolor
                line.setStyleSheet(f"color: {color}; background: {color};")
                line.setFixedHeight(1)
                hspan = h.get("colspan") or blk["ncols"]
                hrow = hr * 2 if show_headers else hr
                grid.addWidget(line, hrow, hc, 1, max(1, hspan))
            cl.addLayout(grid)
            outer.addWidget(container)
            self.stat_boxes.append(box)
            self.block_widgets.append((container, blk))
        # Legacy alias: keep self.stat_box pointing at the first block's grid.
        self.stat_box = self.stat_boxes[0] if self.stat_boxes else []

    def update_contents(self, i: int | str) -> None:
        """Update the stat widgets for the specified seat.

        Refreshes all stat widgets and, for position-bound blocks, shows only the
        panel matching the player's position this hand (others are hidden).

        Args:
            i: The seat identifier to update.
        """
        if i == "common":
            return

        if i == "table":
            self.show()
            has_visible_block = False
            for box, (container, block) in zip(self.stat_boxes, self.block_widgets, strict=False):
                container.setVisible(True)
                has_visible_block = True
                for row in box:
                    for stat in row:
                        if stat is not None:
                            stat.update(None, self.aw.hud.stat_dict)
            if not has_visible_block:
                self.hide()
            else:
                self.adjustSize()
            return

        player_id = self.aw.get_id_from_seat(i)
        if player_id is None:
            self.hide()
            return
        pdata = self.aw.hud.stat_dict.get(player_id) if self.aw.hud.stat_dict else None
        if self.aw._hide_seat_for_villain_only(i, pdata):
            self.hide()
            return

        if not self.isVisible():  # #680: show() on a visible window still costs an expose/repaint
            self.show()

        player_pos = ""
        if pdata is not None:
            # Prefer live_position (the current hand, estimated by advancing the
            # button) over the imported last-hand position, so "current" mode
            # shows the panel for where the villain actually sits now.
            player_pos = pdata.get("live_position") or pdata.get("position", "")
        # In "all" mode every position panel is shown (stacked), because an
        # import-driven HUD only knows the *previous* hand's position and would
        # otherwise display a one-hand-stale panel. "current" filters by position.
        show_all_positions = self.aw._positional_mode() == "all"
        # Context-aware panels (#298) refine this: when the profile has panel
        # rules, a block the selection names is shown and a block it does not
        # name keeps the position rule, so the static core is untouched.
        selection = self.aw.dynamic_panel_selection(i, player_id)
        has_visible_block = False
        for box, (container, block) in zip(self.stat_boxes, self.block_widgets, strict=False):
            if selection is not None:
                visible = block_visible_for(block, selection, player_pos)
            elif show_all_positions:
                # "all" stacks the position panels -- the profile's choice, or a
                # room that refuses a positional HUD (#756) -- but a dynamic-only
                # block still waits for a selection naming it: with panels off
                # the profile keeps its static core.
                visible = not is_dynamic_only(block.get("position", ""))
            else:
                visible = block_visible(block.get("position", ""), player_pos)
            container.setVisible(visible)
            if not visible:
                continue
            has_visible_block = True
            for row in box:
                for stat in row:
                    if stat is not None:
                        stat.update(player_id, self.aw.hud.stat_dict)
        if not has_visible_block:
            self.hide()
        else:
            self.adjustSize()


class SimpleStat:
    """A simple class for displaying a single stat."""

    def __init__(self, stat: str, seat: int | str, popup: str, aw: Any, colors: dict | None = None) -> None:
        """Initializes a SimpleStat instance for displaying a single statistic.

        This constructor sets up the label, associates it with the correct seat and popup,
        and stores relevant HUD context.

        Args:
            stat: The name of the statistic to display.
            seat: The seat number associated with the statistic.
            popup: The popup configuration or identifier for the stat.
            aw: The auxiliary HUD object providing context and configuration.
            colors: Optional PT4-style colour-range config (loth/hith/locolor/
                midcolor/hicolor) applied to the value at update time.
        """
        self.stat = stat
        self.lab = aw.aw_class_label(
            "---",
        )  # --- is used as initial value because longer labels don't shrink
        self.lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if seat == "table" or seat == "common":
            self.lab.aw_seat = seat
        else:
            try:
                self.lab.aw_seat = aw.hud.layout.hh_seats[seat]
            except (KeyError, IndexError, TypeError):
                self.lab.aw_seat = seat
        self.lab.aw_popup = popup
        self.lab.stat_dict = None
        self.widget = self.lab
        self.stat_dict: dict[Any, Any] | None = None
        self.aw = aw
        self.hud = aw.hud
        self.aux_params = aw.aux_params
        self.font_size = getattr(aw, "font_size", self.aux_params.get("font_size", 8))
        self.colors = colors or {}
        self._bg = ""
        # The six-tuple Stats returns, declared here rather than inferred from
        # the first branch that assigns it: the analytics path (#335) builds its
        # own five strings and a tooltip, and the narrower tuple those literals
        # imply would then reject ``do_table_stat``'s own return type.
        self.number: tuple[Any, ...] | None = None

    def update(self, player_id: int | str | None, stat_dict: dict) -> None:
        """Update the statistic display for a given player.

        This method recalculates the statistic value and updates the label text for the specified player.

        Args:
            player_id: The unique identifier of the player.
            stat_dict: A dictionary containing statistics for all players.
        """
        self._load_number(player_id, stat_dict)
        if self.number:
            self.lab.setText(str(self.number[1]))
        self._apply_color_range()

    def _load_number(self, player_id: int | str | None, stat_dict: dict) -> None:
        """Recalculate ``self.number`` for a player without touching the label."""
        self.stat_dict = stat_dict  # So the Simple_stat obj always has a fresh stat_dict
        self.lab.stat_dict = stat_dict

        # An analytics-backed cell (#335) asks its session first. ``None`` from
        # ``text_for`` means "not an analytics cell", so a native stat never
        # takes this branch; a bound cell whose batch has not landed yet shows
        # the no-data convention rather than falling through to a same-named
        # column-backed stat, which would be a different number under this name.
        session = self._analytics_session()
        if session is not None:
            text = session.text_for(self.stat, player_id)
            if text is not None:
                value = session.value_for(self.stat, player_id)
                self.number = (
                    self.stat,
                    text,
                    "",
                    "",
                    "",
                    value.tooltip() if value is not None else str(self.stat),
                )
                return

        # Two scopes, both computed in Stats (the single source of truth), never
        # with inline SQL here (this runs on the UI thread, once per label).
        #  - player scope: do_stat, indexed by player id.
        #  - table scope (player_id is None): do_table_stat, reading the value
        #    HUD_main precomputed once for this hand onto hud.table_stats.
        # Earlier revisions inlined SQL/name-shortening here; that duplicated
        # logic, broke the 6-tuple contract (ClassicStat's number[5] tooltip),
        # and hard-coded a %s placeholder that fails on SQLite.
        if player_id is None:
            self.number = Stats.do_table_stat(getattr(self.hud, "table_stats", {}), self.stat)
        else:
            self.number = Stats.do_stat(
                stat_dict,
                player_id,
                self.stat,
                self.hud.hand_instance,
            )

    def _analytics_session(self) -> Any:
        """The table's analytics session, or ``None`` when this profile has none.

        The answer is checked by *type*, not merely for truthiness: any object
        with an ``analytics_session`` attribute would otherwise be accepted, and
        a duck-typed or auto-mocked ``aw`` would then answer ``text_for`` with
        something that is not ``None`` for every stat -- silently taking every
        native stat off the path it has always taken. Only a real session is a
        session; anything else falls back to the native path.
        """
        aw = getattr(self, "aw", None)
        accessor = getattr(aw, "analytics_session", None)
        if not callable(accessor):
            return None
        try:
            from fpdb_3_legacy import hud_analytics_stats

            session = accessor()
        except Exception:  # intentional broad catch: the label must still paint
            log.exception("Could not reach the analytics session for stat %s", self.stat)
            return None
        return session if isinstance(session, hud_analytics_stats.AnalyticsStatSession) else None

    def _apply_color_range(self) -> None:
        """Colour the label by value using the PT4-style thresholds (if any).

        Mirrors Aux_Classic_Hud: value < loth -> locolor, < hith -> midcolor,
        else hicolor. Keeps the configured static background.
        """
        cr = self.colors
        if not cr or not cr.get("loth") or not cr.get("hith") or not self.number:
            return
        try:
            value = float(str(self.number[1]).replace("%", "").replace(",", ".").strip())
            loth, hith = float(cr["loth"]), float(cr["hith"])
        except (TypeError, ValueError):
            return
        if value < loth:
            fg = cr.get("locolor")
        elif value < hith:
            fg = cr.get("midcolor") or cr.get("hicolor")
        else:
            fg = cr.get("hicolor")
        if fg:
            self.set_color(fg=fg, bg=self._bg or None)

    def set_color(self, fg: str | None = None, bg: str | None = None) -> None:
        """Set the foreground and background color of the stat label.

        This method updates the label's stylesheet to apply the specified font, foreground, and background colors.

        Args:
            fg: The foreground (text) color to apply.
            bg: The background color to apply.
        """
        if bg:
            self._bg = bg
        font_size = getattr(self, "font_size", self.aux_params["font_size"])
        ss = f"QLabel{{font-family: {self.aux_params['font']};font-size: {font_size}pt;"
        if fg:
            ss += f"color: {fg};"
        if bg:
            ss += f"background: {bg};"
        self.lab.setStyleSheet(ss + "}")


class EmptyStat:
    """A non-interactive placeholder for intentionally empty HUD grid cells."""

    def __init__(self, aw: Any) -> None:
        self.stat = None
        self.widget = aw.aw_class_label("")
        self.widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.widget.stat_dict = None
        self.widget.aw_popup = None

    def update(self, _player_id: int | str | None, _stat_dict: dict) -> None:
        return


class SimpleLabel(QLabel):
    """A simple label class."""


class SimpleTableMW(Aux_Base.SeatWindow):
    """Create a default table hud menu label."""

    #    This is a recreation of the table main window from the default HUD
    #    in the old Hud.py. This has the menu options from that hud.

    #    BTW: It might be better to do this with a different AW.

    def __init__(self, hud: Any, aw: Any) -> None:
        """Initializes the SimpleTableMW, the main table HUD menu window.

        This constructor sets up the menu label, icon, layout, and positions the menu window relative to the table.

        Args:
            hud: The HUD instance associated with the table.
            aw: The auxiliary HUD object providing context and configuration.
        """
        super().__init__(aw)
        self.hud = hud
        self.aw = aw
        self.menu_is_popped = False
        # The popup is a parentless top-level window, so Qt will not take it down
        # with this one. Hold it here to close it from destroy().
        self.popup_menu: SimpleTablePopupMenu | None = None

        # self.connect("configure_event", self.configure_event_cb, "auxmenu") base class will deal with this

        try:
            self.menu_label = hud.hud_params["label"]
        except KeyError:
            self.menu_label = "fpdb menu"

        lab = QLabel(self.menu_label)
        logo = Path(Configuration.GRAPHICS_PATH) / "tribal.jpg"
        pixmap = QPixmap(str(logo))
        pixmap = pixmap.scaled(45, 45)
        lab.setPixmap(pixmap)
        lab.setStyleSheet(f"background: {self.aw.bgcolor}; color: {self.aw.fgcolor};")

        self.setLayout(QVBoxLayout())
        layout = self.layout()
        if layout is not None:
            layout.setContentsMargins(0, 0, 0, 0)
            layout.addWidget(lab)

        table_x = max(0, self.hud.table.x) if self.hud.table.x is not None else 50
        table_y = max(0, self.hud.table.y) if self.hud.table.y is not None else 50
        pos_x = table_x + self.aw.xshift
        pos_y = table_y + self.aw.yshift
        clamped_x, clamped_y = Aux_Base.clamp_to_screen(pos_x, pos_y, 100, 100)
        self.move(clamped_x, clamped_y)

    def button_press_right(self, _event: Any) -> None:
        """Show the table popup menu when the right mouse button is pressed.

        This method displays the table popup menu if it is not already open.

        Args:
            _event: The mouse event triggering the popup menu.
        """
        if not self.menu_is_popped:
            self.menu_is_popped = True
            self.popup_menu = SimpleTablePopupMenu(self)

    def destroy(self, destroyWindow: bool = True, destroySubWindows: bool = True) -> None:
        """Take the config popup down with this menu window.

        Aux_Base.destroy() destroys/deleteLater()s the windows it manages when the
        table closes, but the popup is a parentless top-level window it knows
        nothing about. Left alone it stays on screen over a dead HUD, and the
        rebuilt HUD opens a second one on top of it, so closing the front menu
        just reveals the stale one behind.

        The two flags mirror QWidget.destroy() (both default to true in Qt) and
        are forwarded untouched; callers here invoke destroy() with no arguments.
        """
        popup, self.popup_menu = self.popup_menu, None
        if popup is not None:
            with contextlib.suppress(RuntimeError):  # popup's C++ side may already be gone
                popup.close()
        self.menu_is_popped = False
        super().destroy(destroyWindow, destroySubWindows)

    def move_windows(self) -> None:
        """Move the table menu window to its correct position relative to the table.

        This method repositions the menu window based on the table's current coordinates and configured offsets.
        """
        # force menu to the offset position from table origin (do not use common setting)
        table_x = max(0, self.hud.table.x) if self.hud.table.x is not None else 50
        table_y = max(0, self.hud.table.y) if self.hud.table.y is not None else 50
        pos_x = table_x + self.aw.xshift
        pos_y = table_y + self.aw.yshift
        clamped_x, clamped_y = Aux_Base.clamp_to_screen(pos_x, pos_y)
        Aux_Base.move_if_needed(self, clamped_x, clamped_y)


class SimpleTablePopupMenu(QWidget):
    """A simple table popup menu."""

    def __init__(self, parentwin: Any) -> None:
        """Initializes the SimpleTablePopupMenu for HUD configuration.

        This constructor sets up the popup menu window, positions it relative to the table, and initializes the UI.

        Args:
            parentwin: The parent window instance that owns this popup menu.
        """
        # WindowStaysOnTopHint is required so the config menu appears ABOVE the
        # always-on-top HUD seat windows; without it the menu is created visible
        # but rendered behind them and the user never sees it.
        super().__init__(
            None,
            Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint,
        )
        # Without this every menu opened stays alive once closed: the slots
        # connected in build_button() and friends keep a reference to it.
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.parentwin = parentwin
        self._drag_offset: QPoint | None = None
        # The "Mark last hand" button and its status line, set up by _create_bookmark_row.
        self.bookmark_button = QPushButton()
        self.bookmark_feedback = QLabel("")
        self.recent_button = QPushButton()
        self.recent_menu = QMenu(self.recent_button)
        table_x = max(0, self.parentwin.hud.table.x) if self.parentwin.hud.table.x is not None else 50
        table_y = max(0, self.parentwin.hud.table.y) if self.parentwin.hud.table.y is not None else 50
        self.move(table_x + self.parentwin.aw.xshift, table_y + self.parentwin.aw.yshift)
        self.setWindowTitle(_("{label} - HUD configuration").format(label=self.parentwin.menu_label))
        self._setup_ui()
        self._fit_on_screen()
        self.show()
        self.raise_()

    def _setup_ui(self) -> None:
        """Lay out the actions, the stat set and layout choices, then the stat range options."""
        self.setStyleSheet(COMPACT_STYLE)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)
        layout.addLayout(self._create_actions_row())
        layout.addLayout(self._create_bookmark_row())
        layout.addLayout(self._create_stat_set_row())
        self.options_panel = HudOptionsPanel(self.parentwin.hud.hud_params, self)
        self.options_panel.layout_changed.connect(self._fit_on_screen)
        layout.addWidget(self.options_panel)

    def _create_actions_row(self) -> QHBoxLayout:
        """Create the row with the drag handle and the actions on this table's HUD."""
        row = QHBoxLayout()
        row.setSpacing(4)
        grip = QLabel("≡")
        grip.setCursor(Qt.CursorShape.SizeAllCursor)
        grip.setToolTip(_("Drag to move this menu"))
        row.addWidget(grip)
        row.addWidget(self.build_button(_("Restart"), "kill", _("Restart the HUD on this table")))
        row.addWidget(self.build_button(_("Save layout"), "save", _("Save where this HUD's windows are")))
        row.addWidget(self.build_button(_("Stop"), "blacklist", _("Stop the HUD on this table")))
        row.addWidget(self.build_button(_("Close"), "close", _("Close this menu")))
        return row

    def _create_bookmark_row(self) -> QHBoxLayout:
        """The "Mark last hand" action and the line that says what became of it (#975)."""
        row = QHBoxLayout()
        row.setSpacing(4)
        self.bookmark_button.setText(_("Mark last hand"))
        self.bookmark_button.setObjectName("hud_mark_last_hand")
        reason = hud_hand_bookmark.unavailable_reason(self._site_name())
        if reason is None:
            self.bookmark_button.setToolTip(
                _("Bookmark the last completed hand of this table, to find it again in the Hand Viewer"),
            )
            self.bookmark_button.clicked.connect(self.mark_last_hand)
        else:
            self.bookmark_button.setEnabled(False)
            self.bookmark_button.setToolTip(reason)
        self.recent_button.setText(_("Recent..."))
        self.recent_button.setObjectName("hud_mark_recent")
        self.recent_menu.aboutToShow.connect(self._fill_recent_menu)
        self.recent_button.setMenu(self.recent_menu)
        if reason is None:
            self.recent_button.setToolTip(_("Choose one of this table's recent hands to bookmark"))
        else:
            self.recent_button.setEnabled(False)
            self.recent_button.setToolTip(reason)
        self.bookmark_feedback.setObjectName("hud_mark_feedback")
        self.bookmark_feedback.setWordWrap(True)
        row.addWidget(self.bookmark_button)
        row.addWidget(self.recent_button)
        row.addWidget(self.bookmark_feedback, 1)
        return row

    def _site_name(self) -> str:
        table = self.parentwin.hud.table
        return str(getattr(table, "site", "") or "")

    def mark_last_hand(self, *_args: object) -> None:
        """Freeze the table's last applied hand now, then write it off the Qt thread."""
        hud = self.parentwin.hud
        captured = hud_hand_bookmark.capture_target(
            getattr(hud.parent, "_last_processed_hands", {}),
            hud.table.key,
            self._site_name(),
        )
        if isinstance(captured, hud_hand_bookmark.HudBookmarkOutcome):
            self._show_bookmark_outcome(captured)
            return
        self._start_bookmark(captured)

    def _start_bookmark(self, target: hud_hand_bookmark.HudBookmarkTarget) -> None:
        from fpdb_3_legacy.hud_bookmark_worker import start_bookmark

        self.bookmark_button.setEnabled(False)  # one write at a time; a second click cannot double-submit
        self.recent_button.setEnabled(False)
        self.bookmark_feedback.setText(_("Saving..."))
        start_bookmark(self.parentwin.hud.config, target, self._on_bookmark_outcome)

    def _fill_recent_menu(self) -> None:
        """List this table's own recent hands; each entry is bound to its own hand."""
        self.recent_menu.clear()
        hud = self.parentwin.hud
        recent = getattr(hud.parent, "_recent_hands", None)
        entries = recent.entries(hud.table.key) if recent is not None else ()
        if not entries:
            self.recent_menu.addAction(_("No recent hand for this table")).setEnabled(False)
            return
        for entry in entries:
            when = datetime.fromtimestamp(entry.applied_at).strftime("%H:%M:%S")
            action = self.recent_menu.addAction(_("{time} - hand {hand_id}").format(time=when, hand_id=entry.hand_id))
            action.triggered.connect(partial(self._start_bookmark, entry.target(self._site_name())))

    def _on_bookmark_outcome(self, outcome: hud_hand_bookmark.HudBookmarkOutcome) -> None:
        # The menu may have been closed (and deleted) while the write ran.
        with contextlib.suppress(RuntimeError):
            self.bookmark_button.setEnabled(True)
            self.recent_button.setEnabled(hud_hand_bookmark.unavailable_reason(self._site_name()) is None)
            self._show_bookmark_outcome(outcome)

    def _show_bookmark_outcome(self, outcome: hud_hand_bookmark.HudBookmarkOutcome) -> None:
        """Say what happened; success is shown only for a committed bookmark."""
        result = hud_hand_bookmark.BookmarkResult
        if outcome.result is result.MARKED:
            text = _("Hand {hand_id} bookmarked").format(hand_id=outcome.hand_id)
        elif outcome.result is result.ALREADY_MARKED:
            text = _("Hand {hand_id} was already bookmarked").format(hand_id=outcome.hand_id)
        elif outcome.result is result.NO_HAND:
            text = _("No completed hand to bookmark yet")
        elif outcome.result is result.NOT_AVAILABLE:
            text = outcome.detail
        elif outcome.result is result.NOT_STORED:
            text = _("That hand is not in the database (yet); nothing was bookmarked")
        else:
            text = _("Could not bookmark the hand; nothing was saved")
        self.bookmark_feedback.setText(text)

    def _create_stat_set_row(self) -> QHBoxLayout:
        """Create the row choosing this table's stat set and forced layout."""
        row = QHBoxLayout()
        row.setSpacing(4)
        row.addWidget(QLabel(_("Stat set")))
        stat_sets_dict = self._create_stat_sets_dict()
        if len(stat_sets_dict) > 1:
            self.stat_set_combo = self.build_stat_set_combo(stat_sets_dict)
            row.addWidget(self.stat_set_combo, 1)
        else:
            row.addWidget(QLabel(self._get_current_stat_set()), 1)
        force_layout = [(_("Force layout..."), None)]
        force_layout += [(f"{seats}-max", seats) for seats in sorted(self.parentwin.hud.layout_set.layout)]
        row.addWidget(bound_combo(self.parentwin.hud.hud_params, "new_max_seats", force_layout))
        return row

    def _fit_on_screen(self) -> None:
        """Take the size the content needs and keep all of it on screen."""
        fit_to_content(self)
        self.move(*Aux_Base.clamp_to_screen(self.x(), self.y(), self.width(), self.height()))

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        """Start moving the menu: the window has no title bar to drag it by."""
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.pos()
            Aux_Base.set_drag_active(True)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        """Follow the mouse, staying on screen."""
        if self._drag_offset is not None:
            target = event.globalPosition().toPoint() - self._drag_offset
            self.move(*Aux_Base.clamp_to_screen(target.x(), target.y(), self.width(), self.height()))
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        """Stop moving the menu."""
        self._end_drag()
        super().mouseReleaseEvent(event)

    def _end_drag(self) -> None:
        if self._drag_offset is not None:
            self._drag_offset = None
            Aux_Base.set_drag_active(False)

    def _create_stat_sets_dict(self) -> dict:
        """Create the dictionary for the stat set combo box.

        This method returns a dictionary mapping available stat sets to their display labels and values.

        Returns:
            dict: The dictionary for the stat set combo box.
        """
        stat_sets = self.parentwin.hud.config.get_stat_sets()
        return {i: (stat_set_name, stat_set_name) for i, stat_set_name in enumerate(stat_sets)}

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt override
        """Let the parent window open a new menu, however this one was closed.

        This is the only path a window-manager close (Alt+F4) goes through, so the
        state is reset here rather than in delete_event().

        Args:
            event: The close event being delivered.
        """
        self._end_drag()
        # The parent window may already be gone (table closed while the menu was
        # open), so close the menu either way.
        with contextlib.suppress(RuntimeError):
            self.parentwin.menu_is_popped = False
            self.parentwin.popup_menu = None
        super().closeEvent(event)

    def delete_event(self) -> None:
        """Close the popup menu; closeEvent() resets the parent and Qt deletes it.

        A kill or blacklist action may already have closed the menu through the
        parent's destroy(), hence the suppress.
        """
        with contextlib.suppress(RuntimeError):
            self.close()

    def callback(self, *_args: object, data: str | None = None) -> None:
        """Handle button callbacks for popup menu actions.

        This method processes actions such as killing the HUD, blacklisting, saving the layout, and closing the popup.

        Args:
            *_args: Whatever the signal passes. PySide6 connects a partial to the
                argument-less clicked() overload, so a required positional here
                raises a TypeError that Qt swallows and the button does nothing.
            data: The action keyword indicating which operation to perform.
        """
        if data == "kill":
            self.parentwin.hud.parent.kill_hud("kill", self.parentwin.hud.table.key)
        if data == "blacklist":
            self.parentwin.hud.parent.blacklist_hud(
                "kill",
                self.parentwin.hud.table.key,
            )
        if data == "save":
            # This calls the save_layout method of the Hud object. The Hud object
            # then calls the save_layout method in each installed AW.
            self.parentwin.hud.save_layout()
        self.delete_event()

    def build_button(self, labeltext: str, cbkeyword: str, tooltip: str) -> QPushButton:
        """Build a QPushButton with a connected callback for the popup menu.

        This method creates a button with the specified label and connects it
        to the callback using the provided keyword.

        Args:
            labeltext: The text to display on the button.
            cbkeyword: The keyword to pass to the callback when the button is clicked.
            tooltip: What the button does, since its label is kept short.

        Returns:
            QPushButton: The created button instance.
        """
        button = QPushButton(labeltext)
        button.setToolTip(tooltip)
        button.clicked.connect(partial(self.callback, data=cbkeyword))
        return button

    def build_stat_set_combo(self, stat_sets_dict: dict) -> QComboBox:
        """Build a QComboBox for selecting the stat set in the popup menu.

        This method creates a combo box with available stat sets, sets the current value,
        and connects it to update the stat set.

        Args:
            stat_sets_dict: The dictionary of available stat sets.

        Returns:
            QComboBox: The created combo box instance for stat set selection.
        """
        combo = QComboBox()
        for pos in stat_sets_dict:
            combo.addItem(stat_sets_dict[pos][0])
            # Get current stat set name
            current_stat_set = self._get_current_stat_set()
            if stat_sets_dict[pos][1] == current_stat_set:
                combo.setCurrentIndex(pos)
        combo.currentIndexChanged.connect(
            partial(self.change_stat_set, stat_sets_dict=stat_sets_dict),
        )
        return combo

    def _get_current_stat_set(self) -> str:
        """Get the name of the currently active stat set.

        This method retrieves the stat set name from the current game parameters.

        Returns:
            str: The name of the current stat set.
        """
        # The stat set is available in the game parameters
        return self.parentwin.aw.game_params.name

    def change_stat_set(self, sel: int, stat_sets_dict: dict) -> None:
        """Change the active stat set for this table and refresh the display.

        The table menu is deliberately local: changing one table must not
        rewrite the global ``<game_stat_set>`` mapping used by every table of
        the same game.  HUD_main retains the override across a restart of this
        HUD for the remainder of the capture session.

        Args:
            sel: The index of the selected stat set in the combo box.
            stat_sets_dict: The dictionary of available stat sets.
        """
        new_stat_set = stat_sets_dict[sel][1]

        try:
            new_game_params = self._update_stat_set_in_config(new_stat_set)
        except (KeyError, ValueError) as exc:
            log.error("Cannot switch this HUD to stat set %r: %s", new_stat_set, exc)
            self.delete_event()
            return

        # Close the popup menu
        self.delete_event()

        try:
            # One rebuild path for the table menu and the config poll alike:
            # it recomputes the position scope, resets the layout geometry
            # from the shared layout set, and recreates the aux windows.
            Hud.rebuild_with_stat_set(self.parentwin.hud, new_game_params)
            log.info("HUD rebuilt with new stat set: %s", new_stat_set)
        except Exception as e:  # intentional broad catch: switch fallback must leave no duplicate windows.
            log.info("Rebuilding HUD failed, restarting to apply stat set '%s': %s", new_stat_set, e)
            self.parentwin.hud.parent.kill_hud("kill", self.parentwin.hud.table.key)

    def _update_stat_set_in_config(self, new_stat_set: str) -> Any:
        """Select a stat set on this table without changing global defaults.

        The historical implementation changed ``supported_games`` and
        ``HUD_config.xml``.  Since that object is shared by every open HUD, one
        table selection contaminated all tables of the same game.  Keep a local
        copy of the supported-game parameters instead and register a
        session-only table override with HUD_main.

        Args:
            new_stat_set: The name of the stat set to apply to this table.

        Returns:
            The selected ``Stat_sets`` configuration object.

        Raises:
            KeyError: If the selected stat set does not exist.
        """
        hud = self.parentwin.hud
        stat_set = hud.config.stat_sets.get(new_stat_set)
        if stat_set is None:
            raise KeyError(f"unknown stat set: {new_stat_set}")

        hud.supported_games_parameters = dict(hud.supported_games_parameters)
        hud.supported_games_parameters["game_stat_set"] = stat_set
        hud.position_scope = HudPositionScope.from_hud(hud)
        # #741: remember the content now on the felt, the same way HUD
        # creation and a rebuild do, so HUD_main can tell a later edit of this
        # profile in the file from a layout-only write.
        hud.applied_stat_set_signature = (new_stat_set, hud.config.stat_set_signature(new_stat_set))

        overrides = getattr(hud.parent, "_table_stat_set_overrides", None)
        if isinstance(overrides, dict):
            hud.parent.set_table_stat_set_override(
                hud.table.key,
                hud.poker_game,
                hud.game_type,
                new_stat_set,
            )
        return stat_set

    def _update_xml_stat_set(self, poker_game: str, game_type: str, new_stat_set: str) -> None:
        """Update the stat set attribute in the XML configuration for a specific game and game type.

        This method locates the relevant game and game_stat_set nodes in the XML document and updates
        the stat_set attribute to the new value.

        Args:
            poker_game: The name of the poker game to update.
            game_type: The type of the game to update.
            new_stat_set: The new stat set name to assign in the XML.
        """
        # Find the game node in the XML document
        game_nodes = self.parentwin.hud.config.doc.getElementsByTagName("game")
        for game_node in game_nodes:
            if game_node.getAttribute("game_name") == poker_game:
                # Find the game_stat_set node for this game type
                game_stat_set_nodes = game_node.getElementsByTagName("game_stat_set")
                for gss_node in game_stat_set_nodes:
                    if gss_node.getAttribute("game_type") == game_type:
                        # Update the stat_set attribute
                        gss_node.setAttribute("stat_set", new_stat_set)
                        break
                break
