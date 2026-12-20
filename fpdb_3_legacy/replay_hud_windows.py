"""The HUD of the poker tables, on the replayer's table.

This is the live HUD, not a drawing of it: :class:`ReplayHud` is a
:class:`~fpdb_3_legacy.Hud.Hud`, its seats are the classic HUD's windows with the
profile's own blocks, colours, fonts, tooltips and popups, and every number comes
out of :mod:`fpdb_3_legacy.Stats`. What a table gives a HUD, the replayer gives
it here, and nothing else changes:

* the table is the replayer's canvas, so the windows are children of it -- they
  move, resize and close with the replayer and never float over anything else;
* the seats are where the replayer draws the players, so each one's windows are
  placed beside it (:mod:`fpdb_3_legacy.replay_hud_layout`) instead of where the
  player arranged them over a poker client;
* the statistics are those of the moment the hand was dealt
  (:mod:`fpdb_3_legacy.replay_hud_stats`), handed over ready to draw;
* nothing is written: dragging a window moves it for as long as the replayer is
  open, and leaves the layout of the tables alone.

The live classes know nothing of this. Everything particular to a replay is in
the subclasses below.
"""

from __future__ import annotations

from collections.abc import Hashable, Mapping, Sequence
from types import SimpleNamespace
from typing import Any

from PySide6.QtCore import QPoint, QRectF, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QGraphicsOpacityEffect, QLabel, QWidget

from fpdb_3_legacy.Aux_Base import is_drag_active, set_drag_active
from fpdb_3_legacy.Aux_Classic_Hud import ClassicHud, ClassicStatWindow
from fpdb_3_legacy.Aux_Hud import SimpleHUD
from fpdb_3_legacy.Hud import Hud, importName
from fpdb_3_legacy.hud_situation import HudSituationResolver, PanelSelection
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.replay_context import ReplayContext
from fpdb_3_legacy.replay_hud_layout import HudBlock, HudRect, layout_obstacles, place_blocks, placement_slots
from fpdb_3_legacy.replay_hud_panels import panel_resolver, panel_selection
from fpdb_3_legacy.replay_hud_reader import ReplayHudAnswer

log = get_logger("replay_hud")

#: How far the HUD's text shrinks with a small table: any further and it cannot be read.
MIN_TEXT_SCALE = 0.75
#: The HUD window parameters every shipped configuration defines.
_CLASSIC_HUD = "ClassicHud"


def scaled_text(size: int, scale: float) -> int:
    """A point size at the scale the table is drawn at, for as long as it can be read."""
    return max(1, round(size * max(MIN_TEXT_SCALE, min(1.0, scale))))


class _ReplayedHand:
    """The replayed hand as a statistic may see it: as it was dealt, and no further.

    At a table the statistics that read a hand (stacks, M-ratio, who covers whom,
    bounties) read the last one played, and say how it left each player. Here
    that would tell the end of the hand being replayed, so they are given what
    the hand began with: the seats as they sat down, and blinds and antes that
    went back to whoever posted them. The blinds stay because the M-ratio is
    counted in them.
    """

    #: ``starthands`` reads the hand's whole history file; this tells it not to.
    hides_later_hands = True

    def __init__(self, hand: Any) -> None:
        self._hand = hand
        posted = (getattr(hand, "bets", None) or {}).get("BLINDSANTES") or {}
        self.bets: dict[str, dict[str, Any]] = {"BLINDSANTES": posted}
        self.collectees = {name: sum(amounts) for name, amounts in posted.items()}
        self.pot = SimpleNamespace(returned={}, stp=0)
        self.splashWinnings: dict[str, Any] = {}  # pylint: disable=invalid-name  # the hand's own name
        self.endBounty: dict[str, Any] = {}  # pylint: disable=invalid-name  # the hand's own name

    def __getattr__(self, name: str) -> Any:
        return getattr(self._hand, name)


class _ReplayConfig:
    """The user's configuration, answering for the replayer where it asks about a table.

    The room's layout says where the HUD goes over *that room's* window, so it is
    replaced by one slot per seat of the hand; a room that has none, or that is
    not configured at all, is replayed all the same. The profile is the one
    selected in the replayer. Everything else is the configuration itself.
    """

    def __init__(self, config: Any, *, profile: str, hero: str, seats: Sequence[int], size: tuple[int, int]) -> None:
        self._config = config
        self._profile = profile
        self._hero = hero
        places = len(seats)
        layout = SimpleNamespace(
            max=places,
            width=max(1, size[0]),
            height=max(1, size[1]),
            location=[None, *[(0, 0)] * places],
            hh_seats=[None, *seats],
            common=(0, 0),
        )
        self._layout_set = SimpleNamespace(name="replayer", layout={places: layout})

    def __getattr__(self, name: str) -> Any:
        return getattr(self._config, name)

    def get_layout(self, _site: str, _game_type: str) -> Any:
        """One slot per seat of the replayed hand."""
        return self._layout_set

    def get_site_parameters(self, _site: str) -> dict[str, Any]:
        """Where the table menu goes and which seat is the hero's: not asked of a room here."""
        return {"hud_menu_xshift": 0, "hud_menu_yshift": 0, "fav_seat": {}}

    def get_supported_games_parameters(self, name: str, game_type: str, context: Any = None) -> dict[str, Any]:
        """This game's parameters, with the profile selected in the replayer."""
        params = self._config.get_supported_games_parameters(name, game_type, context) or {"aux": ""}
        return {**params, "game_stat_set": self._config.stat_sets[self._profile]}

    def is_hero_name(self, _site: str, name: str) -> bool:
        """Whether a player is the one the replayer draws at the bottom."""
        return bool(self._hero) and name == self._hero


class _CanvasTable:
    """The replayer's canvas, as the table a HUD sits on."""

    def __init__(self, canvas: QWidget, site: str) -> None:
        self._canvas = canvas
        self.site = site
        self.key = self.title = "replayer"
        self.number = None
        # The windows are children of the canvas: its corner is their origin.
        self.x = self.y = 0

    @property
    def width(self) -> int:
        """The canvas's width."""
        return max(1, self._canvas.width())

    @property
    def height(self) -> int:
        """The canvas's height."""
        return max(1, self._canvas.height())

    def topify(self, _window: Any) -> None:
        """A child widget is already above what its parent paints."""


class _NoTableMenu:
    """The table menu a replay does not have: there is no table to restart or save."""

    def pos(self) -> QPoint:
        """Where the menu would be."""
        return QPoint(0, 0)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *_args, **_kwargs: None


class ReplayStatWindow(ClassicStatWindow):
    """One window of the HUD, inside the canvas instead of over the screen."""

    def __init__(self, aw: Any = None, seat: int | str | None = None) -> None:
        super().__init__(aw, seat)
        # A top-level window paints its stylesheet background by itself; a child does not.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        #: Hidden by a middle click, until the next hand.
        self.dismissed = False

    def create(self, *_args: Any) -> None:  # type: ignore[override]
        """Nothing to do: only a window of its own needs a native handle."""

    def destroy(self, *_args: Any) -> None:  # type: ignore[override]
        """Leave the canvas at once; Qt frees the widget when it can."""
        if self.lastPos is not None:
            # The hand changed under a drag: its release will never come here.
            set_drag_active(False)
        for popup in self.findChildren(QWidget):
            if popup.isWindow():
                popup.close()
        self.hide()
        self.setParent(None)

    def setWindowOpacity(self, level: float) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt API
        """The profile's opacity, which Qt only gives to windows of their own."""
        if level >= 1.0:
            self.setGraphicsEffect(None)  # type: ignore[arg-type]
            return
        effect = QGraphicsOpacityEffect(self)
        effect.setOpacity(level)
        self.setGraphicsEffect(effect)

    def frameGeometry(self) -> Any:  # noqa: N802  # pylint: disable=invalid-name  # Qt API
        """Where the window is on the screen, which is what a popup is placed beside."""
        geometry = super().frameGeometry()
        parent = self.parentWidget()
        return geometry if parent is None else geometry.translated(parent.mapToGlobal(QPoint(0, 0)))

    def create_contents(self, seat: int) -> None:
        """Build the profile's blocks, keeping their fonts inside the replayer.

        A stylesheet wins over ``setFont``, and the replayer's own sets one text
        size for every widget in it. The HUD's fonts are said again as rules of
        this window, which is nearer. They are read before the window joins the
        canvas, while they are still the profile's.
        """
        super().create_contents(seat)
        rules: dict[str, str] = {}
        for label in self.findChildren(QLabel):
            font = label.font()
            name = f"{font.family()}-{font.pointSize()}"
            label.setProperty("hudFont", name)
            rules[name] = f'QLabel[hudFont="{name}"]{{font-family:"{font.family()}";font-size:{font.pointSize()}pt;}}'
        self.setStyleSheet(self.styleSheet() + "".join(rules.values()))
        if self.parentWidget() is not self.aw.canvas:
            self.setParent(self.aw.canvas, Qt.WindowType.Widget)

    def update_contents(self, seat: int | str) -> None:
        """Refresh the blocks, unless the user put this window away."""
        if not self.dismissed:
            super().update_contents(seat)

    def _position_and_show_block(self, seat: int) -> None:
        """Show the window; :meth:`ReplayStatHud.move_windows` says where."""
        opacity = float(self.aw.params["opacity"])
        if getattr(self, "_last_opacity", None) != opacity:
            self._last_opacity = opacity  # pylint: disable=attribute-defined-outside-init
            self.setWindowOpacity(opacity)
        self.show()

    def button_press_middle(self, event: Any) -> None:
        """Put the window away, for this hand."""
        self.dismissed = True
        super().button_press_middle(event)


def _panels(table_layout: Any) -> dict[str, Any]:
    """Where each player's panel is."""
    return {name: seat.panel_rect for name, seat in table_layout.seats.items()}


class ReplayStatHud(ClassicHud):  # pylint: disable=too-many-instance-attributes  # a HUD and its placement
    """The classic HUD, with its windows beside the seats the replayer draws."""

    def __init__(self, hud: Any, config: Any, params: Any) -> None:
        super().__init__(hud, config, params)
        self.aw_class_window = ReplayStatWindow
        self.table_mw: Any = _NoTableMenu()
        self.canvas: QWidget = hud.parent.canvas
        self.resolver: HudSituationResolver | None = panel_resolver(config, self.game_params.name)
        self.context: ReplayContext | None = None
        self.table_layout: Any = None
        self.reserved_top = 0.0
        self.placed: dict[Any, HudRect] = {}
        self._placed_on: tuple[int, int] | None = None
        self.profile_font_size = self.font_size
        self.font_size = scaled_text(self.font_size, hud.parent.scale)
        self.font = QFont(self.font)
        self.font.setPointSize(self.font_size)

    # -- who sits where ----------------------------------------------------

    def _effective_hh_seats(self) -> list[Any]:
        """One slot per seat of the hand, in their order: nobody else is at this table."""
        return list(self._config_ring())

    def _is_hero_player(self, pdata: dict[str, Any] | None) -> bool:
        """The hero of the replay, and nobody who shares a name configured elsewhere."""
        return pdata is not None and self.config.is_hero_name(self.hud.site, str(pdata.get("screen_name", "")))

    def _hero_display_seat(self) -> int | None:
        """The hero's slot, or ``None``: a hand with no hero hides nobody."""
        for seat in range(1, self.hud.max + 1):
            player_id = self.get_id_from_seat(seat)
            if player_id is not None and self._is_hero_player(self.hud.stat_dict.get(player_id)):
                return seat
        return None

    # -- what is not a table's business here -------------------------------

    def create_common(self, _x: int = 0, _y: int = 0) -> Any:
        """No table menu: it restarts, stops and saves the HUD of a live table."""
        return self.table_mw

    def _positional_refusal(self) -> str | None:
        """Nothing to refuse: a room's policy is about tables being played (#756)."""
        return None

    def dynamic_panel_selection(self, seat: int | str, player_id: Any) -> PanelSelection | None:
        """The panels this frame gives the seat, from the decision it knows exactly (#984)."""
        pdata = self.hud.stat_dict.get(player_id) or {}
        try:
            return panel_selection(self.resolver, self.context, str(pdata.get("screen_name", "")), pdata)
        except Exception:  # noqa: BLE001 - an unusual spot must not blank the seat
            log.warning("No dynamic panel could be chosen for seat %s of the replay", seat, exc_info=True)
            return None

    # -- positions: the replayer's, and only in memory ---------------------

    def _claim_legacy_block_positions(self) -> None:
        """The stored positions belong to the tables."""

    def _apply_classic_position_overrides(self) -> None:
        """The stored positions belong to the tables."""

    def _stored_position(self, seat: int | str, block_index: int) -> tuple[int, int] | None:
        """The stored positions belong to the tables."""
        return None

    def save_layout(self, *_args: Any) -> None:
        """Nothing of a replay is saved."""

    def resize_windows(self) -> None:
        """Placed by :meth:`move_windows`, once the windows have their size."""

    def update_gui(self, new_hand_id: Any) -> None:
        """Refresh every window, then lay them out at the size they now have."""
        super().update_gui(new_hand_id)
        self.move_windows()

    def configure_event_cb(self, widget: Any, i: Any) -> None:
        """Remember where a window was dropped, from its seat, until the replayer closes."""
        panel = self._panel_of(i)
        if panel is None:
            return
        size = widget.size()
        x = max(0, min(widget.x(), self.canvas.width() - size.width()))
        y = max(0, min(widget.y(), self.canvas.height() - size.height()))
        self.hud.parent.drags[self._drag_key(i, widget)] = (x - panel.x, y - panel.y)
        self.move_windows()

    def _drag_key(self, seat: Any, window: Any) -> tuple[Any, ...]:
        """What a dragged position belongs to: the chair around the table, not who sits there."""
        players = list(self.table_layout.seats) if self.table_layout is not None else []
        name = self._player_of(seat)
        chair = players.index(name) if name in players else seat
        return (self.game_params.name, len(players), chair, getattr(window, "block_index", 0))

    def _player_of(self, seat: Any) -> str:
        """The name of the player at a slot; the table's own blocks have none."""
        player_id = self.get_id_from_seat(seat)
        return str((self.hud.stat_dict.get(player_id) or {}).get("screen_name", "")) if player_id is not None else ""

    def _panel_of(self, seat: Any) -> HudRect | None:
        """The seat's name plate, or the canvas for the blocks that belong to the table."""
        if self.table_layout is None:
            return None
        if seat == "table":
            return HudRect(0, self.reserved_top, 0, 0)
        name = self._player_of(seat)
        return next((slot.panel for slot in placement_slots(self.table_layout) if slot.player == name), None)

    def windows_by_seat(self) -> dict[Any, list[Any]]:
        """The windows on show, by slot."""
        seats: dict[Any, list[Any]] = {}
        for window in self.m_windows.values():
            if isinstance(window, ReplayStatWindow) and not window.isHidden():
                seats.setdefault(window.seat, []).append(window)
        return seats

    def _arranged(self, windows: Sequence[Any]) -> tuple[dict[Any, tuple[int, int]], tuple[int, int]]:
        """Where the windows of one group go from its corner, and the size they fill together."""
        offsets = {window: self._block_offset(getattr(window, "block_index", 0)) for window in windows}
        left, top = min(x for x, _y in offsets.values()), min(y for _x, y in offsets.values())
        offsets = {window: (x - left, y - top) for window, (x, y) in offsets.items()}
        width = max(x + window.width() for window, (x, _y) in offsets.items())
        height = max(y + window.height() for window, (_x, y) in offsets.items())
        return offsets, (width, height)

    def follow(self, table_layout: Any) -> None:
        """Place the windows on another layout of the table.

        On a canvas of the same size they keep their places where they can, so that a frame
        does not move them. When the seats themselves moved, as with another table skin, the
        old places are beside nobody: they are chosen again (#1114).
        """
        if self.table_layout is None or _panels(table_layout) != _panels(self.table_layout):
            self._placed_on = None
        self.table_layout = table_layout
        self.move_windows()

    def move_windows(self) -> None:
        """Put every window on show beside its seat, or where the user dragged it."""
        if self.table_layout is None or not self.m_windows or is_drag_active():
            return
        canvas = (self.canvas.width(), self.canvas.height())
        obstacles = list(layout_obstacles(self.table_layout))
        blocks: list[HudBlock] = []
        arranged: dict[Hashable, dict[Any, tuple[int, int]]] = {}
        for seat, windows in self.windows_by_seat().items():
            free = self._place_dragged(seat, windows, obstacles)
            for group in self._groups(free):
                key = (seat, getattr(group[0], "block_index", 0))
                arranged[key], (width, height) = self._arranged(group)
                blocks.append(HudBlock(key, self._player_of(seat), width, height))
        previous = self.placed if self._placed_on == canvas else None
        self._placed_on = canvas
        self.placed = place_blocks(
            placement_slots(self.table_layout),
            blocks,
            canvas=HudRect(0, 0, *canvas),
            obstacles=obstacles,
            reserved_top=self.reserved_top,
            previous=previous,
        )
        for block in blocks:
            rect = self.placed.get(block.key)
            if rect is None:
                continue
            for window, (x, y) in arranged[block.key].items():
                window.move(int(rect.x) + x, int(rect.y) + y)
        self.canvas.update()

    def _place_dragged(self, seat: Any, windows: Sequence[Any], obstacles: list[HudRect]) -> list[Any]:
        """Put the windows the user moved where they left them, and return the others."""
        panel = self._panel_of(seat)
        if panel is None:
            return []
        free = []
        for window in windows:
            window.adjustSize()
            place = self.hud.parent.drags.get(self._drag_key(seat, window))
            if place is None and seat == "table":
                place = self._block_offset(getattr(window, "block_index", 0))
            if place is None:
                free.append(window)
                continue
            x = max(0, min(panel.x + place[0], self.canvas.width() - window.width()))
            y = max(0, min(panel.y + place[1], self.canvas.height() - window.height()))
            window.move(int(x), int(y))
            obstacles.append(HudRect(x, y, window.width(), window.height()))
        return free

    def _groups(self, windows: Sequence[Any]) -> list[list[Any]]:
        """The windows that move as one: those the profile arranges around each other.

        A block with no offset of its own is placed by itself, where there is room.
        """
        kept = [window for window in windows if any(self._block_offset(getattr(window, "block_index", 0)))]
        if not kept:
            return [[window] for window in windows]
        origin = [window for window in windows if window not in kept][:1]
        together = [*origin, *kept]
        return [together, *([window] for window in windows if window not in together)]


class ReplayHud(Hud):
    """The HUD of one replayed hand."""

    def _build_aux_windows(self, config: Any) -> None:
        """The statistics HUD this game is configured with, and nothing else.

        A mucked-cards window replays the showdown: the replayer is doing it.
        """
        self.aux_windows = [ReplayStatHud(self, config, self._stat_window_parameters(config))]

    def _stat_window_parameters(self, config: Any) -> dict[str, Any]:
        """The colours, font and opacity this game's HUD windows are configured with."""
        for name in [*str(self.supported_games_parameters.get("aux") or "").split(","), _CLASSIC_HUD]:
            params = config.get_aux_parameters(name.strip()) if name.strip() else None
            if params is None:
                continue
            window_class = importName(params["module"], params["class"])
            if isinstance(window_class, type) and issubclass(window_class, SimpleHUD):
                return params
        return {
            "fgcolor": "#FFFFFF",
            "bgcolor": "#000000",
            "opacity": "0.8",
            "font": "Arial",
            "font_size": "8",
        }

    def save_layout(self) -> None:
        """Nothing of a replay is saved."""

    def _update_live_state_from_import(self, hand: int | str) -> None:
        """The frame says what is known; the finished hand knows how it ends."""


class ReplayHudLayer:
    """The replayer's handle on its HUD: one hand shown, stepped through, and taken down."""

    def __init__(self, canvas: QWidget, config: Any) -> None:
        self.canvas = canvas
        self.config = config
        self.hud: ReplayHud | None = None
        # What a HUD asks of the process that owns it. No other HUD is open here.
        self._owner = SimpleNamespace(canvas=canvas, hud_params={}, hud_dict={}, drags={}, scale=1.0)
        self._shown: dict[str, Any] = {}

    @property
    def windows(self) -> ReplayStatHud | None:
        """The HUD's seat windows, when a hand is shown."""
        return self.hud.aux_windows[0] if self.hud is not None and self.hud.aux_windows else None

    def show(  # pylint: disable=too-many-arguments  # one hand needs its whole setting
        self,
        answer: ReplayHudAnswer,
        *,
        hand: Any,
        hero: str,
        profile: str,
        hud_params: Mapping[str, Any],
        context: ReplayContext | None,
        table_layout: Any,
        scale: float = 1.0,
        reserved_top: float = 0.0,
    ) -> None:
        """Build the HUD of one hand over the table as it is drawn now, at ``scale`` of its size."""
        self.clear()
        self._shown = {
            "answer": answer,
            "hand": hand,
            "hero": hero,
            "profile": profile,
            "hud_params": hud_params,
            "reserved_top": reserved_top,
        }
        self._owner.scale = scale
        gametype = getattr(hand, "gametype", None) or {}
        stat_dict = answer.stat_dict
        seats = sorted({int(row["seat"]) for row in stat_dict.values()})
        if not seats:
            return
        config = _ReplayConfig(
            self.config, profile=profile, hero=hero, seats=seats, size=(self.canvas.width(), self.canvas.height())
        )
        hud = ReplayHud(
            self._owner,
            _CanvasTable(self.canvas, str(getattr(hand, "sitename", ""))),
            len(seats),
            str(gametype.get("category", "")),
            str(gametype.get("type", "ring")),
            config,
            hud_params=dict(hud_params),
        )
        hud.table_name = "replayer"
        hud.table_stats = answer.table_stats
        hud.create(answer.hand_id, config, stat_dict, prepared=True, hand_instance=_ReplayedHand(hand))
        self.hud = hud
        windows = self.windows
        if windows is None:
            return
        windows.publish_analytics(answer.analytics)
        windows.context = context
        windows.table_layout = table_layout
        windows.reserved_top = reserved_top
        windows.create()
        windows.update_gui(answer.hand_id)

    def step(self, context: ReplayContext | None) -> None:
        """Another frame of the same hand: only a profile with dynamic panels changes."""
        windows = self.windows
        if windows is None or windows.context is context:
            return
        windows.context = context
        if windows.resolver is not None:
            windows.update_gui(None)

    def occupied(self) -> list[QRectF]:
        """The room the windows on show take on the canvas."""
        windows = self.windows
        if windows is None:
            return []
        return [QRectF(window.geometry()) for group in windows.windows_by_seat().values() for window in group]

    def arrange(self, table_layout: Any, scale: float = 1.0) -> None:
        """The table is drawn elsewhere or at another size: follow it."""
        windows = self.windows
        if windows is None:
            return
        if scaled_text(windows.profile_font_size, scale) != windows.font_size:
            self.show(**self._shown, context=windows.context, table_layout=table_layout, scale=scale)
            return
        windows.follow(table_layout)

    def clear(self) -> None:
        """Take the HUD down."""
        self._shown = {}
        hud, self.hud = self.hud, None
        if hud is not None:
            hud.kill()


__all__ = ["ReplayHud", "ReplayHudLayer", "ReplayStatHud", "ReplayStatWindow"]
