"""Declarative menu layout for the main fpdb window.

The menu bar is described here as data (a tuple of ``Menu`` each holding
``MenuItem``s) instead of being built imperatively. This keeps the structure in
one place — easy to reorganise, unit-test and translate — while the main window
turns it into real Qt menus in ``createMenuBar``.

Labels and tips are wrapped in :func:`N_`, a gettext *no-op* marker, so a string
extractor (xgettext/pybabel with ``--keyword=N_``) can collect them. The actual
translation is applied at build time via :func:`translate`, which defers to the
process-wide gettext domain (installed by ``L10n``); until that domain is bound
it returns the text unchanged, so this module is safe to use before i18n is set
up.
"""

from __future__ import annotations

from dataclasses import dataclass

from fpdb_3_legacy.i18n import N_
from fpdb_3_legacy.i18n import gettext as translate

__all__ = [
    "LANGUAGE_SUBMENU",
    "TEXT_SIZE_SUBMENU",
    "THEMES_SUBMENU",
    "Menu",
    "MenuItem",
    "N_",
    "menu_layout",
    "density_label",
    "text_size_label",
    "translate",
]


@dataclass(frozen=True)
class MenuItem:
    """A single menu action bound to a method on the main window."""

    label: str
    handler: str  # name of the method on the main window to call
    shortcut: str | None = None
    tip: str | None = None
    separator_before: bool = False
    checkable: bool = False  # the handler then receives the new checked state


@dataclass(frozen=True)
class Menu:
    """A top-level menu and the items it contains."""

    title: str
    items: tuple[MenuItem, ...]


# Sentinels used as an item's handler to mark where a dynamically-built submenu
# should be inserted (their content is resolved at runtime by the main window).
THEMES_SUBMENU = "__themes_submenu__"
LANGUAGE_SUBMENU = "__language_submenu__"
TEXT_SIZE_SUBMENU = "__text_size_submenu__"
FILTER_DENSITY_SUBMENU = "__filter_density_submenu__"

# Special language code meaning "follow the operating-system language".
SYSTEM_LANGUAGE = "system"
# Source language of the UI strings: selecting it disables translation.
SOURCE_LANGUAGE = "en"


def text_size_label(scale: float) -> str:
    """The View > Text size entry for ``scale``: ``"115 %"``."""
    return f"{round(scale * 100)} %"


def density_label(density: str) -> str:
    """The View > Filter density entry: Compact, Standard or Comfortable."""
    return {
        "compact": translate(N_("Compact")),
        "standard": translate(N_("Standard")),
        "comfortable": translate(N_("Comfortable")),
    }.get(density, density)


def language_options(available: list[str], current: str | None) -> list[tuple[str, bool]]:
    """Ordered ``(code, is_current)`` entries for the Language menu.

    ``system`` (follow the OS) comes first, then ``en`` (the untranslated source
    strings — there is no ``en`` catalog), then each installed locale code.
    ``current`` is the configured ``ui_language`` ("system" when unset).
    """
    active = current or SYSTEM_LANGUAGE
    options = [(SYSTEM_LANGUAGE, active == SYSTEM_LANGUAGE), (SOURCE_LANGUAGE, active == SOURCE_LANGUAGE)]
    options.extend((code, code == active) for code in available if code != SOURCE_LANGUAGE)
    return options


def language_label(name: str, completion: tuple[int, int] | None) -> str:
    """A language's menu label, with how much of the interface it translates (#444).

    ``completion`` is ``(translated, total)``; None (English, System default)
    leaves the name alone.
    """
    if not completion or not completion[1]:
        return name
    translated, total = completion
    return f"{name} ({translated * 100 // total} %)"


def menu_layout() -> tuple[Menu, ...]:
    """Return the menu bar grouped by user intent (File / Import / analysis / DB…)."""
    return (
        Menu(
            N_("File"),
            (
                MenuItem(N_("Preferences"), "dia_advanced_preferences", tip=N_("Edit your preferences")),
                MenuItem(
                    N_("Databases…"),
                    "dia_database_config",
                    tip=N_("Add, edit, test and select the database (SQLite / PostgreSQL / MySQL)"),
                ),
                MenuItem(N_("Quit"), "quit", "Ctrl+Q", N_("Quit the program"), separator_before=True),
            ),
        ),
        Menu(
            N_("Configure"),
            (
                MenuItem(N_("Site Settings"), "dia_site_preferences"),
                MenuItem(N_("Seat Settings"), "dia_site_preferences_seat"),
                MenuItem(N_("HUD Preferences"), "dia_hud_preferences"),
                MenuItem(
                    N_("HUD Options"),
                    "dia_hud_options",
                    tip=N_("Choose the blinds, seats and period that new HUD tables start with"),
                ),
                MenuItem(N_("Manage HUD Sites"), "dia_manage_hud_sites"),
                MenuItem(
                    N_("Cards and table…"),
                    "dia_cards_table",
                    tip=N_("Choose the card decks of each screen and the Replayer's table skin"),
                    separator_before=True,
                ),
                MenuItem(
                    N_("Auto Note Rules"),
                    "dia_auto_note_rules",
                    tip=N_("Edit automatic player-note rules"),
                    separator_before=True,
                ),
                MenuItem(N_("Import filters"), "dia_import_filters"),
                MenuItem(
                    N_("Import PT4 HUD (.pt4hud)"),
                    "dia_import_pt4hud",
                    tip=N_("Import a PokerTracker 4 HUD layout (stats + range charts)"),
                    separator_before=True,
                ),
                MenuItem(
                    N_("Convert PT4 HUD to .fpdbhud…"),
                    "dia_convert_pt4hud",
                    tip=N_("Save a PokerTracker 4 HUD layout as a package you can share or re-import"),
                ),
                MenuItem(
                    N_("Import PT4 Stats (.pt4stat)"),
                    "dia_import_pt4stat",
                    tip=N_("Import PokerTracker 4 custom statistics as declarative stat descriptors"),
                ),
                MenuItem(
                    N_("Stat Packs"),
                    "dia_stat_packs",
                    tip=N_("Import, enable, disable, uninstall and export declarative stat packs"),
                    separator_before=True,
                ),
            ),
        ),
        Menu(
            N_("Import"),
            (
                MenuItem(N_("Bulk Import"), "tab_bulk_import", "Ctrl+B"),
                MenuItem(N_("HUD and Auto Import"), "tab_auto_import", "Ctrl+A"),
                MenuItem(
                    N_("From Another Tracker…"),
                    "dia_tracker_migration",
                    tip=N_("Bring your hands over from PokerTracker 4 or Holdem Manager 3"),
                ),
                MenuItem(
                    N_("PokerTracker 4 Notes…"),
                    "dia_tracker_notes",
                    tip=N_("Add PokerTracker 4 player notes and tags to fpdb's notes, never overwriting one"),
                ),
            ),
        ),
        Menu(
            N_("Cash"),
            (
                MenuItem(N_("Graphs"), "tabGraphViewer", "Ctrl+G"),
                MenuItem(N_("Chip flows"), "tab_chip_flows"),
                MenuItem(N_("Ring Player Stats"), "tab_ring_player_stats", "Ctrl+P"),
                MenuItem(N_("Opponents Report"), "tab_opponents_report", "Ctrl+O"),
                MenuItem(N_("Study Explorer"), "tab_study_explorer"),
                MenuItem(N_("Research Browser"), "tab_research_browser"),
                MenuItem(N_("Hand Viewer"), "tab_hand_viewer"),
                MenuItem(N_("Session Stats"), "tab_session_stats", "Ctrl+S"),
                MenuItem(
                    N_("Results Calendar"),
                    "tab_results_viewer",
                    tip=N_("Cash results per day, week and month, with their profit curves"),
                ),
            ),
        ),
        Menu(
            N_("Tournament"),
            (
                MenuItem(N_("Tourney Graphs"), "tabTourneyGraphViewer"),
                MenuItem(N_("Tourney Stats"), "tab_tourney_player_stats", "Ctrl+T"),
                MenuItem(N_("Tourney Hand Viewer"), "tab_tourney_viewer_stats"),
            ),
        ),
        Menu(
            N_("Database"),
            (
                MenuItem(N_("Statistics"), "dia_database_stats", tip=N_("View database statistics")),
                MenuItem(
                    N_("Check Database Health…"),
                    "dia_database_health",
                    tip=N_("Run a read-only SQLite integrity check and export a diagnostics report"),
                ),
                MenuItem(N_("Create or Recreate Tables"), "dia_recreate_tables"),
                MenuItem(N_("Rebuild HUD Cache"), "dia_recreate_hudcache"),
                MenuItem(N_("Rebuild DB Indexes"), "dia_rebuild_indexes"),
                MenuItem(
                    N_("Repair Raise Counts"),
                    "dia_repair_hand_raises",
                    tip=N_("Recompute the bets and raises per street stored with each hand"),
                ),
                MenuItem(
                    N_("Repair Walk Opportunities"),
                    "dia_repair_walk_chances",
                    tip=N_("Remove the VPIP and aggression opportunities of players who were never asked to act"),
                ),
                MenuItem(
                    N_("Repair Blind Opportunities"),
                    "dia_repair_blind_chances",
                    tip=N_("Count the blinds a player folded in their VPIP, for hands imported by older versions"),
                ),
                MenuItem(
                    N_("Rebuild Analytics Data"),
                    "dia_rebuild_analytics",
                    tip=N_("Re-derive the situations and hand states the Research Browser and HUD read"),
                ),
                MenuItem(
                    N_("Dump Database to Textfile"),
                    "dia_dump_db",
                    tip=N_("Export the whole database to a text file (slow)"),
                    separator_before=True,
                ),
                MenuItem(
                    N_("Back Up Database Now"),
                    "back_up_database",
                    tip=N_("Make a checked copy of the SQLite database while fpdb keeps running"),
                    separator_before=True,
                ),
                MenuItem(
                    N_("Automatic Daily Backup"),
                    "toggle_auto_backup",
                    tip=N_("Back the SQLite database up once a day while fpdb is open"),
                    checkable=True,
                ),
            ),
        ),
        Menu(
            N_("Tools"),
            (
                MenuItem(N_("Auto Notes Workbench"), "tab_auto_notes_workbench"),
                MenuItem(
                    N_("Get packs"),
                    "dia_get_packs",
                    tip=N_("Install HUDs and stat packs shared by other players"),
                ),
                MenuItem(
                    N_("Share a HUD or pack"),
                    "dia_share_pack",
                    tip=N_("Write a HUD profile or a stat pack ready to submit to the pack gallery"),
                ),
                MenuItem(
                    N_("Session Guard"),
                    "dia_session_guard",
                    tip=N_("Alerts for the session being played: loss, win, duration, hands, drawdown"),
                ),
                MenuItem(N_("Launch SwC HTTP Capture"), "launch_swc_capture"),
                MenuItem(
                    N_("Live capture…"),
                    "dia_live_capture",
                    tip=N_("Turn on or off the captures that read hands from a poker client itself"),
                ),
                MenuItem(
                    N_("Anonymize Hand Histories…"),
                    "show_hand_history_batch",
                    tip=N_("Review and save masked copies of hand histories"),
                ),
                MenuItem(
                    N_("Parser Debugger…"),
                    "show_parser_debugger",
                    tip=N_("Everything a converter reads from a hand history, and where it fails"),
                    separator_before=True,
                ),
                MenuItem(
                    N_("Logger Dev Tool"),
                    "show_logger_dev_tool",
                    tip=N_("Advanced logger manager"),
                ),
            ),
        ),
        Menu(
            N_("View"),
            (
                MenuItem(N_("Themes"), THEMES_SUBMENU),
                MenuItem(N_("Navigation layout…"), "choose_navigation_layout"),
                MenuItem(N_("Find a screen…"), "open_navigation_palette"),
                MenuItem(N_("Text size"), TEXT_SIZE_SUBMENU),
                MenuItem(N_("Filter density"), FILTER_DENSITY_SUBMENU),
                MenuItem(N_("Language"), LANGUAGE_SUBMENU),
            ),
        ),
        Menu(
            N_("Help"),
            (
                MenuItem(N_("Help Tab"), "tab_main_help"),
                MenuItem(N_("Set up FPDB"), "show_first_run_setup"),
                MenuItem(
                    N_("Version"),
                    "tab_version_info",
                    tip=N_("Version, packaging and runtime environment details"),
                ),
                MenuItem(
                    N_("Check for updates"),
                    "check_for_updates",
                    tip=N_("Ask GitHub whether a newer fpdb release is out"),
                ),
                MenuItem(N_("Stats Guide"), "tabStatsInfo"),
                MenuItem(
                    N_("What fpdb does while you play"),
                    "help_fair_play",
                    tip=N_("What runs during play, what only runs afterwards, and where rooms draw the line"),
                ),
                MenuItem(
                    N_("Research Browser for Omaha"),
                    "help_research_omaha",
                    tip=N_("What every filter is for in a four-card game, and the two that are not"),
                ),
                MenuItem(N_("Log Messages"), "dia_logs", tip=N_("Log and debug messages")),
                MenuItem(N_("About"), "dia_about", tip=N_("About the program"), separator_before=True),
            ),
        ),
    )
