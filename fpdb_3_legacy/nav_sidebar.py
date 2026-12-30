"""The screens of fpdb, listed down the left side of the main window.

Adapted from vroomster's navigation in PR #2, revision e8be6220.

The nine menus named everything fpdb can do and left the player to find the six screens
they open every day among them. Those screens are here, in one column that is always on
show, with the one being read marked. Everything else is still in the menus, which open
from the button at the bottom.

The list is data, like ``menu_layout``: an entry names the method of the main window that
opens its screen and the tab that screen opens as.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.i18n import N_
from fpdb_3_legacy.i18n import gettext as _

__all__ = ["NAVIGATION", "NavEntry", "NavGroup", "NavSidebar", "base_tab_name", "entry_for_tab"]

WIDTH = 200


@dataclass(frozen=True)
class NavEntry:
    """One screen: its label, the main window's method that opens it, and its tab's name."""

    label: str
    handler: str
    tab: str


@dataclass(frozen=True)
class NavGroup:
    title: str
    entries: tuple[NavEntry, ...]


NAVIGATION: tuple[NavGroup, ...] = (
    NavGroup(
        N_("Cash"),
        (
            NavEntry(N_("Player stats"), "tab_ring_player_stats", "Ring Player Stats"),
            NavEntry(N_("Graphs"), "tabGraphViewer", "Graphs"),
            NavEntry(N_("Chip flows"), "tab_chip_flows", "Chip flows"),
            NavEntry(N_("Hands"), "tab_hand_viewer", "Hand Viewer"),
            NavEntry(N_("Sessions"), "tab_session_stats", "Session Stats"),
            NavEntry(N_("Calendar"), "tab_results_viewer", "Results Calendar"),
            NavEntry(N_("Opponents"), "tab_opponents_report", "Opponents Report"),
        ),
    ),
    NavGroup(
        N_("Study"),
        (
            NavEntry(N_("Study explorer"), "tab_study_explorer", "Study Explorer"),
            NavEntry(N_("Research"), "tab_research_browser", "Research Browser"),
        ),
    ),
    NavGroup(
        N_("Tournaments"),
        (
            NavEntry(N_("Results"), "tab_tourney_player_stats", "Tourney Stats"),
            NavEntry(N_("Graphs"), "tabTourneyGraphViewer", "Tourney Graphs"),
            NavEntry(N_("Hands"), "tab_tourney_viewer_stats", "Tourney Viewer"),
        ),
    ),
    NavGroup(
        N_("Import"),
        (
            NavEntry(N_("Bulk import"), "tab_bulk_import", "Bulk Import"),
            NavEntry(N_("Auto import and HUD"), "tab_auto_import", "HUD"),
        ),
    ),
)


#: The groups whose screens only show what is stored.
REPORT_GROUPS = ("Cash", "Tournaments")


def base_tab_name(tab: str) -> str:
    """The name a tab was opened under: ``Graphs (2)`` is a second ``Graphs``."""
    return re.sub(r" \(\d+\)$", "", tab)


def entry_for_tab(tab: str) -> NavEntry | None:
    """The entry whose screen ``tab`` is, or None for a screen the sidebar does not list."""
    wanted = base_tab_name(tab)
    for group in NAVIGATION:
        for entry in group.entries:
            if wanted in (entry.tab, _(entry.tab)):
                return entry
    return None


def report_for_tab(tab: str) -> NavEntry | None:
    """The entry of a report opened from the sidebar, which can be closed and opened again.

    None for a second copy of a report, which holds hands of its own, for the study
    screens, which hold unsaved work, and for the import screens, which may be running.
    """
    entry = entry_for_tab(tab)
    if entry is None or tab != base_tab_name(tab):
        return None
    reports = (group for group in NAVIGATION if group.title in REPORT_GROUPS)
    return entry if any(entry in group.entries for group in reports) else None


class NavSidebar(QFrame):
    """The column of screens. It asks for one; the main window opens or shows it."""

    entryRequested = Signal(object)  # noqa: N815  # a NavEntry
    menuRequested = Signal()  # noqa: N815

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("navSidebar")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self._buttons: dict[NavEntry, QPushButton] = {}

        column = QWidget()
        column.setObjectName("navColumn")
        layout = QVBoxLayout(column)
        layout.setContentsMargins(12, 20, 12, 12)
        layout.setSpacing(2)
        name = QLabel("FPDB")
        name.setObjectName("navTitle")
        layout.addWidget(name)
        for group in NAVIGATION:
            heading = QLabel(_(group.title))
            heading.setObjectName("navHeading")
            layout.addWidget(heading)
            for entry in group.entries:
                layout.addWidget(self._entry_button(entry, _(group.title)))
        layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setObjectName("navScroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(column)

        self.menu_button = self._button(_("Settings and more"), "navEntry", self.menuRequested.emit)
        self.menu_button.setToolTip(_("Every menu: preferences, database, tools, look and help"))
        foot = QWidget()
        foot.setObjectName("navFoot")
        foot_layout = QVBoxLayout(foot)
        foot_layout.setContentsMargins(12, 8, 12, 12)
        foot_layout.addWidget(self.menu_button)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(scroll, 1)
        outer.addWidget(foot)
        self.refresh_theme()
        # Wide enough for its longest entry in any language and at any text size.
        self.setFixedWidth(max(WIDTH, column.sizeHint().width() + scroll.verticalScrollBar().sizeHint().width()))

    def refresh_theme(self, _colors=None, _theme_colors=None) -> None:
        """Use the active theme's roles for this sidebar only."""
        from fpdb_3_legacy.ThemeManager import ThemeManager

        colors = ThemeManager().get_legacy_palette()
        self.setStyleSheet(
            f"""
            QFrame#navSidebar, QWidget#navColumn, QWidget#navFoot, QScrollArea#navScroll {{
                background: {colors["sidebar"]}; color: {colors["text"]};
            }}
            QLabel#navTitle {{ color: {colors["text"]}; font-weight: bold; }}
            QLabel#navHeading {{ color: {colors["muted_text"]}; font-weight: bold; padding-top: 12px; }}
            QPushButton#navEntry {{
                text-align: left; color: {colors["text"]}; background: transparent;
                border: 1px solid transparent; padding: 5px 8px;
            }}
            QPushButton#navEntry:hover {{ background: {colors["button_hover"]}; }}
            QPushButton#navEntry[current="true"] {{
                background: {colors["selection_soft"]}; color: {colors["text"]};
                border-left: 3px solid {colors["accent_indicator"]};
            }}
            QPushButton#navEntry:focus {{ border: 1px solid {colors["accent_indicator"]}; }}
            """
        )

    def _button(self, text: str, name: str, callback: Callable[[], object]) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName(name)
        button.setFlat(True)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(lambda _checked=False: callback())
        return button

    def _entry_button(self, entry: NavEntry, group: str) -> QPushButton:
        button = self._button(_(entry.label), "navEntry", lambda: self.entryRequested.emit(entry))
        button.setProperty("current", False)
        button.setAccessibleName(f"{group}: {_(entry.label)}")  # two groups have a Graphs and a Hands
        self._buttons[entry] = button
        return button

    def button(self, entry: NavEntry) -> QPushButton:
        return self._buttons[entry]

    def set_current(self, entry: NavEntry | None) -> None:
        """Mark the screen on show; none when it is one the sidebar does not list."""
        for candidate, button in self._buttons.items():
            current = candidate == entry
            if button.property("current") != current:
                button.setProperty("current", current)
                button.style().unpolish(button)
                button.style().polish(button)


class NavigationHost(QWidget):
    """Keep the existing tab widget alive when switching navigation layouts."""

    def __init__(self, tabs: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sidebar = NavSidebar(self)
        self.toggle = QToolButton(self)
        self.toggle.setCheckable(True)
        self.toggle.setAccessibleName(_("Show navigation"))
        self.toggle.setToolTip(_("Show or hide navigation"))
        self.toggle.clicked.connect(self._toggle_clicked)
        self._manual: bool | None = None
        self._modern = False
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(self.sidebar)
        row.addWidget(tabs, 1)
        self.set_modern(False)

    def set_modern(self, modern: bool) -> None:
        self._modern = modern
        self.toggle.setVisible(modern)
        self._update_visibility()

    def _toggle_clicked(self, checked: bool) -> None:
        self._manual = checked
        self._update_visibility()

    def _update_visibility(self) -> None:
        expanded = self._manual if self._manual is not None else self.width() >= 1100
        self.sidebar.setVisible(self._modern and expanded)
        self.toggle.setChecked(expanded)
        self.toggle.setArrowType(Qt.ArrowType.LeftArrow if expanded else Qt.ArrowType.RightArrow)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._update_visibility()


class LayoutChooser(QDialog):
    """Choose navigation without changing any setting until the dialog is accepted."""

    def __init__(self, current: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(_("Navigation layout"))
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(_("Choose how to navigate between screens.")))
        self.classic = QRadioButton(_("Classic tabs"))
        self.sidebar = QRadioButton(_("Sidebar"))
        layout.addWidget(self.classic)
        classic_preview = QLabel(_("Menus  ·  Statistics  |  Hands  |  Calendar"))
        classic_preview.setWordWrap(True)
        layout.addWidget(classic_preview)
        layout.addWidget(self.sidebar)
        sidebar_preview = QLabel(_("Cash   ·   Study   ·   Tournaments   ·   Import"))
        sidebar_preview.setWordWrap(True)
        layout.addWidget(sidebar_preview)
        (self.sidebar if current == "sidebar" else self.classic).setChecked(True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def layout_choice(self) -> str:
        return "sidebar" if self.sidebar.isChecked() else "classic"
