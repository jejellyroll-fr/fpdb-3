#!/usr/bin/env python

# Copyright 2008-2013 Steffen Schaumburg
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, version 3 of the License.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.
# In the "official" distribution you can find the license in agpl-3.0.txt.

import sys

from fpdb_3_legacy.subprocess_launch import dispatch_hud_main, dispatch_multiprocessing, dispatch_run_module

# Frozen builds have no "python -m": helper processes re-invoke this executable
# with --run-module, and multiprocessing workers with --multiprocessing-fork.
# Dispatch before pulling in the GUI stack below.
if __name__ == "__main__":
    dispatch_multiprocessing()
if __name__ == "__main__" and dispatch_run_module():
    sys.exit(0)
if __name__ == "__main__" and dispatch_hud_main():
    sys.exit(0)

# -c and --data-dir must be known before Configuration is imported (it reads
# FPDB_DATA_DIR at import time) and before the early ConfigInitializer call.
from fpdb_3_legacy.startup_paths import apply_data_dir, parse_startup_paths  # noqa: E402

STARTUP_CONFIG_FILE, _startup_data_dir = parse_startup_paths(sys.argv[1:])
apply_data_dir(_startup_data_dir)

import atexit
import codecs
import contextlib
import cProfile
import io
import logging
import os
import pstats
import queue
import sqlite3
import time
from functools import partial
from importlib import import_module
from typing import Any

import interlocks
from loggingFpdb import get_logger, setup_logging
from PySide6.QtCore import QCoreApplication, QDate, QPoint, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QCalendarWidget,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMenuBar,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy import (
    SQL,
    Card,
    Configuration,
    Database,
    Exceptions,
    GuiAutoImport,
    GuiAutoNoteRules,
    GuiAutoNotesWorkbench,
    GuiBulkImport,
    GuiDatabase,
    GuiHandViewer,
    GuiLogView,
    GuiOpponentsReport,
    GuiPrefs,
    GuiTourHandViewer,
    GuiTourneyPlayerStats,
    ModernHudPreferences,
    Options,
    version_info,
    window_frame,
)
from fpdb_3_legacy import __version__ as PACKAGE_VERSION
from fpdb_3_legacy.ConfigInitializer import ensure_config_initialized
from fpdb_3_legacy.ConfigurationManager import ConfigurationManager
from fpdb_3_legacy.Exceptions import FpdbError
from fpdb_3_legacy.GuiConfigObserver import GuiConfigObserver
from fpdb_3_legacy.hud_options_panel import HudOptionsDialog
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.L10n import set_locale_translation
from fpdb_3_legacy.main_thread_gc import install_main_thread_gc
from fpdb_3_legacy.ui_instrumentation import TabOpenProfiler, perf_level

np = import_module("numpy")

# Early configuration initialization (fix issue #22). A -c file that exists is
# used for the whole run (#934); a missing one falls back to the default file,
# as Configuration.Config already does.
ensure_config_initialized(
    STARTUP_CONFIG_FILE if STARTUP_CONFIG_FILE and os.path.isfile(STARTUP_CONFIG_FILE) else "HUD_config.xml"
)

# import GuiTourneyImport


# import GuiOddsCalc
# import GuiStove


cl_options = sys.argv[1:]
(options, argv) = Options.fpdb_options()


numpy_version = np.__version__


sqlite3_version = sqlite3.sqlite_version
sqlite_version = sqlite3.sqlite_version


PROFILE_OUTPUT_DIR = os.path.join(os.path.expanduser("~"), "fpdb_profiles")

# Profiling is opt-in through FPDB_PROFILE=1. It used to be unconditional, so
# every session -- including the packaged PyInstaller and PyOxidizer builds,
# which have no way to turn it off -- ran under cProfile. That roughly doubles
# the cost of the call-heavy Python paths (config parsing, widget building),
# and each exit dumped a stats file, which is how ~/fpdb_profiles reached a
# thousand files. Set the variable when you actually want a profile.
PROFILING_ENABLED = os.environ.get("FPDB_PROFILE", "") not in ("", "0", "false", "False")

profiler = None
if PROFILING_ENABLED:
    os.makedirs(PROFILE_OUTPUT_DIR, exist_ok=True)
    profiler = cProfile.Profile()
    profiler.enable()


# Set up initial console logging to capture early logs
setup_logging(console_only=True)
if options.log_level != "EMPTY":
    level = getattr(logging, options.log_level)
    logging.getLogger().setLevel(level)
    for handler in logging.getLogger().handlers:
        handler.setLevel(level)

# Obtain the logger
log = get_logger("fpdb")
# Note: Logger level is now controlled by Logger Dev Tool configuration
# The get_logger() function automatically applies the correct level from saved configuration


def _resolve_version() -> str:
    """Return the version to display, preferring what the checkout can tell us.

    A git checkout gets ``git describe``, whose commits-since-tag and ``-dirty``
    markers make a bug report actionable. A packaged build has no repository --
    PyOxidizer sets ``sys.frozen`` -- so it reports the version the package
    declares. Every fallback lands on ``PACKAGE_VERSION`` rather than a literal:
    a hardcoded one silently went stale and made the shipped 3.3.0 binaries
    report the beta-era version instead.
    """
    if getattr(sys, "frozen", False):
        return PACKAGE_VERSION

    import subprocess
    from pathlib import Path as _Path

    try:
        # --always falls back to an abbreviated commit hash when the repo has no
        # tags, instead of git failing; stderr is silenced so its "No tags can
        # describe" message does not leak to the console. cwd anchors git to this
        # source tree, so launching fpdb from inside an unrelated repository does
        # not report that repository's version.
        described = subprocess.run(
            ["git", "describe", "--tags", "--always", "--dirty"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            check=True,
            cwd=_Path(__file__).resolve().parent,
        ).stdout.strip()
    except Exception:
        return PACKAGE_VERSION

    return described or PACKAGE_VERSION


VERSION = _resolve_version()

#: Which build this is, from what the version string already proves (#1146).
#: ``identify_build`` reads the ``git describe`` output rather than asking git
#: again: the title is drawn while the window is being built.
BUILD = version_info.identify_build(VERSION, frozen=bool(getattr(sys, "frozen", False)))

#: The one title both the window and the drawn title bar show. Computed here so
#: they cannot drift apart, and so a screenshot names its build.
WINDOW_TITLE = version_info.window_title(_("Free Poker DB 3"), BUILD)


class fpdb(QMainWindow):
    central_layout: QVBoxLayout
    central_widget: QWidget
    navigation_host: Any
    _layout_chooser: Any
    visible: bool
    config: Any
    db: Any
    nb: QTabWidget
    nb_tab_names: list[str]
    threads: list[Any]
    closeq: queue.Queue[Any]
    quitting: bool
    custom_title_bar: Any
    display_config_created_dialogue: bool
    # def launch_ppt(self):
    #     path = os.getcwd()
    #     if os.name == "nt":
    #         pathcomp = f"{path}\pyfpdb\ppt\p2.jar"
    #     else:
    #         pathcomp = f"{path}/ppt/p2.jar"
    #     subprocess.call(["java", "-jar", pathcomp])

    def add_and_display_tab(self, new_page, new_tab_name, allow_multiple: bool = True) -> None:
        """Adds a tab, creates the button, displays it and appends all the relevant arrays."""
        t0 = time.perf_counter()
        if not new_tab_name or not isinstance(new_tab_name, str):
            raise ValueError(f"Invalid tab name: {new_tab_name!r}")

        if not allow_multiple and new_tab_name in self.nb_tab_names:
            self.display_tab(new_tab_name)
            # WARNING only when it was slow, like the other [PERF] diagnostics.
            # The root logger is pinned to WARNING
            # (loggingFpdb.DIAGNOSTIC_LEVEL_CAP), so a line logged at INFO never
            # reached a single user log -- but logging every switch there, and a
            # switch is usually under a millisecond, buried the warnings a reader
            # is looking for instead.
            switch_ms = (time.perf_counter() - t0) * 1000
            log.log(
                perf_level(switch_ms),
                "[PERF] switched to existing tab '%s' in %.0f ms",
                new_tab_name,
                switch_ms,
            )
            if new_page is not None:
                with contextlib.suppress(ValueError):
                    self.threads.remove(new_page)
                shutdown = getattr(new_page, "shutdown_workers", None)
                if callable(shutdown):
                    shutdown()
                new_page.deleteLater()
            return

        final_tab_name = new_tab_name
        if allow_multiple and new_tab_name in self.nb_tab_names:
            count = 2
            while f"{new_tab_name} ({count})" in self.nb_tab_names:
                count += 1
            final_tab_name = f"{new_tab_name} ({count})"

        self.nb_tab_names.append(final_tab_name)
        if new_page not in self.threads:
            self.threads.append(new_page)

        index = self.nb.addTab(new_page, final_tab_name)
        self.nb.setCurrentIndex(index)
        # No timing line here: it duplicated the profiler's "add_tab" phase and
        # was logged at INFO, below the log file's floor.

    def open_tab(self, name, build, *, allow_multiple: bool = True, module: str | None = None):
        """Build a page, show it as a tab, and time the whole thing.

        Every tab goes through here so that all of them are measured, not the
        three that happened to carry a hand-written profiler block.

        ``module`` is the module a lazily imported page comes from. It is
        imported here, inside its own "import" phase, and handed to ``build``
        -- which is why ``build`` takes an argument for those tabs and none for
        the tabs whose module is already imported at startup. Importing inside
        ``build`` instead would fold the two costs into one figure, and telling
        them apart is the open question of #249: on a PyOxidizer bundle the
        first use of a tab resolves its module out of the embedded blob (over a
        translocated read-only mount, when the .app was left in Downloads),
        while construction is the widget, its filters and its DB connection.
        The second open of the same tab reads ``import=0ms``, the module being
        in ``sys.modules`` by then, so two lines for one tab answer "is the
        wait the import?" on their own.

        Returns the page, or None when ``build`` declined to produce one, or
        when a single-instance tab was already open and was simply shown.
        """
        if not allow_multiple and name in self.nb_tab_names:
            # Already open: switching costs nothing, and there is nothing to
            # measure. Building the page anyway would hand a widget to
            # add_and_display_tab that it discards, leaving the paint watcher
            # attached to something never shown -- so no paint would arrive and
            # the backstop would log a misleading "not-painted total=10000ms"
            # ten seconds later, with the stall monitor running throughout.
            self.add_and_display_tab(None, name, allow_multiple=False)
            return None

        profiler = TabOpenProfiler(name)
        profiler.watch_ui_stalls()

        imported = None
        if module is not None:
            with profiler.phase("import"):
                imported = import_module(module)

        with profiler.phase("construct"):
            page = build() if imported is None else build(imported)

        if page is None:
            profiler.result()  # stops the stall monitor started above
            return None

        profiler.watch_first_paint(page)
        with profiler.phase("add_tab"):
            # add_and_display_tab appends to self.threads itself.
            self.add_and_display_tab(page, name, allow_multiple=allow_multiple)

        # Deferred to the first paint: reporting here would measure everything
        # except the interval the user actually waits through (issue #249).
        profiler.report_when_painted(log)
        return page

    def display_tab(self, new_tab_name) -> None:
        """Displays the indicated tab."""
        tab_no = -1
        for i, name in enumerate(self.nb_tab_names):
            if new_tab_name == name:
                tab_no = i
                break

        if tab_no < 0 or tab_no >= self.nb.count():
            msg = f"invalid tab_no {tab_no!s}"
            raise FpdbError(msg)
        self.nb.setCurrentIndex(tab_no)

    def dia_about(self, widget, data=None) -> None:
        """Show the legal notice, and point at the tab that has the details.

        The box keeps the licence text it always carried, but the version and
        environment facts a bug report needs now live in the Version tab
        (issue #226) rather than being squeezed into a modal that cannot be
        copied from.
        """
        QMessageBox.about(
            self,
            f"FPDB {VERSION!s}",
            f"FPDB {VERSION} ({version_info.detect_packaging()})\n\n"
            "Copyright 2008-2023. See contributors.txt for details.\n"
            "You are free to change, and distribute original or changed versions "
            "of fpdb within the rules set out by the license.\n"
            f"{version_info.REPOSITORY_URL}\n\n"
            f"Your config file is: {self.config.file}\n\n"
            "See Help > Version for the full version and environment report.",
        )

    def dia_advanced_preferences(self, widget, data=None) -> None:
        # force reload of prefs from xml file - needed because HUD could
        # have changed file contents
        self.load_profile()
        if GuiPrefs.GuiPrefs(self.config, self).exec():
            # save updated config
            # Detect changes before saving
            config_manager = ConfigurationManager()
            if config_manager.initialized:
                pending_changes = config_manager.check_pending_changes(self.config)
                config_manager._pending_changes = pending_changes

            # Reload only when the write persisted: a failed save keeps the
            # edits in memory for a retry, and reloading the unchanged file
            # would discard them (#752).
            if self.save_config():
                self.reload_config()

    def dia_auto_note_rules(self, widget, data=None) -> None:
        """Open the automatic-note rule configuration dialog."""
        self.load_profile()
        if GuiAutoNoteRules.exec_auto_note_rules_dialog(self.config, self):
            self.reload_config()

    def dia_database_config(self, widget, data=None, *, reload_config=True) -> None:
        """Open the database configuration panel (add/edit/select/create databases).

        ``reload_config`` re-reads the config from XML first so the panel reflects
        on-disk changes. Startup recovery passes False: it already holds a valid
        (just-loaded) config, and reloading would re-attempt the failing/slow
        connection before the settings can even be shown.
        """
        if reload_config:
            self.load_profile()
        dialog = QDialog(self)
        dialog.setWindowTitle("Databases")
        dialog.resize(720, 420)
        layout = QVBoxLayout(dialog)
        layout.addWidget(GuiDatabase.GuiDatabase(self.config, dialog))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        buttons.accepted.connect(dialog.accept)
        layout.addWidget(buttons)

        # The panel edits and saves the config in place, including possibly
        # switching the default database. The running session, however, is still
        # connected through self.db/self.sql to the database it started with, so
        # keep the in-memory selection pinned to that active database — otherwise
        # tabs opened later this session would build Database(self.config) against
        # a different backend (wrong SQL dialect) despite the restart warning.
        active_db = getattr(self.config, "db_selected", None)
        dialog.exec()
        if active_db in getattr(self.config, "supported_databases", {}):
            self.config.db_selected = active_db

    def dia_database_stats(self, widget, data=None) -> None:
        self.warning_box(
            string=f"Number of Hands: {self.db.getHandCount()}\nNumber of Tourneys: {self.db.getTourneyCount()}\nNumber of TourneyTypes: {self.db.getTourneyTypeCount()}",
            diatitle=_("Database Statistics"),
        )

    # end def dia_database_stats

    def dia_database_health(self, widget=None, data=None) -> None:
        """Open read-only SQLite checks and diagnostics export (#969)."""
        path = self._sqlite_database_path()
        if path is None:
            self.info_box(_("Database health"), _("Health checks are currently available for SQLite databases."))
            return
        from fpdb_3_legacy.database_health_dialog import DatabaseHealthDialog

        DatabaseHealthDialog(path, self).exec()

    @staticmethod
    def get_text(widget: QWidget):
        """Return text of widget, depending on widget type."""
        return widget.currentText() if isinstance(widget, QComboBox) else widget.text()

    def dia_hud_preferences(self, widget, data=None) -> None:
        """Open modern HUD preferences dialog."""
        # force reload of prefs from xml file - needed because HUD could
        # have changed file contents
        self.load_profile()

        dia = ModernHudPreferences.ModernHudPreferences(self.config, self)
        if dia.exec():
            # Detect changes before saving
            config_manager = ConfigurationManager()
            if config_manager.initialized:
                pending_changes = config_manager.check_pending_changes(self.config)
                config_manager._pending_changes = pending_changes

            # No second save here: save_changes already persisted the dialog's
            # DOM, and writing again from a config that reload_config is about
            # to replace would risk rewriting a stale DOM (#741).
            self.reload_config()

    def dia_hud_options(self, widget, data=None) -> None:
        """Edit the options new HUD tables start with; the HUD reads them from the saved file."""
        # The HUD process may have changed the file since it was last read.
        self.load_profile()

        dia = HudOptionsDialog(self.config.get_hud_ui_parameters(), self)
        if dia.exec():
            self.config.set_hud_ui_parameters(dia.option_values())
            self.save_config()
        dia.deleteLater()

    def dia_cards_table(self, widget=None, data=None) -> None:
        """Configure → Cards and table: the decks of each screen and the Replayer's felt (#1820).

        No ``load_profile`` here: it would swap ``self.config`` for a new object and
        leave the open tabs on the old one. The dialog reads the file again in place
        when another process wrote it, and the open views follow the saved change.
        """
        from fpdb_3_legacy.cards_table_dialog import open_cards_table

        change = open_cards_table(self.config, self)
        if change is not None:
            self.statusBar().showMessage(_("Cards and table settings saved"), 3000)

    def _appearance_changed(self, change) -> None:
        """Keep this window's configuration on the saved card and table settings (#1820)."""
        from fpdb_3_legacy.appearance_settings import follow_change

        follow_change(self.config, change)

    def dia_import_pt4hud(self, widget, data=None) -> None:
        """Import a PokerTracker 4 .pt4hud layout into the HUD config.

        Adds a stat-set (mapped stats) and, if the layout has range charts, a
        RangeChartPopup pointing at an exported JSON sidecar; then saves config.
        """
        from PySide6.QtWidgets import QFileDialog, QMessageBox

        path, _filter = QFileDialog.getOpenFileName(
            self,
            "Import PT4 HUD layout",
            "",
            "PT4 HUD layout (*.pt4hud);;All files (*)",
        )
        if not path:
            return
        self.load_profile()
        try:
            from fpdb_3_legacy import pt4hud

            summary = pt4hud.import_to_config(path, self.config)
            if self.save_config():
                self.reload_config()
        except Exception as e:
            log.exception("Failed to import .pt4hud")
            QMessageBox.critical(self, "Import failed", f"Could not import {path}:\n{e}")
            return

        from fpdb_3_legacy.pt4hud_dialogs import show_import_summary

        show_import_summary(self, summary)

    def dia_stat_packs(self, widget=None, data=None) -> None:
        """Manage user-installed declarative stat packs (#403)."""
        from fpdb_3_legacy.stat_packs_dialog import open_stat_packs

        open_stat_packs(self, db=self.db)

    def dia_get_packs(self, widget=None, data=None) -> None:
        """Tools ▸ Get packs: install HUDs and stat packs from the pack gallery (#449)."""
        from fpdb_3_legacy.pack_gallery_dialog import open_pack_gallery

        open_pack_gallery(self.config, self)

    def dia_share_pack(self, widget=None, data=None) -> None:
        """Tools ▸ Share a HUD or pack: write one ready to submit to the pack gallery (#449)."""
        from fpdb_3_legacy.pack_share_dialog import open_share_pack

        open_share_pack(self.config, self)

    def dia_live_capture(self, widget=None, data=None) -> None:
        """Tools ▸ Live capture: turn on, or off, a capture that reaches into a client (#451)."""
        from fpdb_3_legacy.live_capture_dialog import open_live_capture

        open_live_capture(self.config, self)

    def dia_convert_pt4hud(self, widget=None, data=None) -> None:
        """Configure ▸ Convert PT4 HUD to .fpdbhud: a layout as a package, untranslated stats listed (#614)."""
        from fpdb_3_legacy.pt4hud_dialogs import convert_to_package

        convert_to_package(self)

    def dia_import_pt4stat(self, widget, data=None) -> None:
        """Import PokerTracker 4 .pt4stat custom-statistic definitions.

        Each file is decoded and translated into a declarative stat descriptor
        (stat_registry.py); supported stats are merged into the bundled
        ``stats.d/pt4_imported.toml`` so the HUD, grid and graph pick them up.
        Unsupported stats (those referencing PT4 columns FPDB does not store)
        are reported with the reason rather than silently dropped.
        """
        from PySide6.QtWidgets import QFileDialog, QMessageBox

        paths, _filter = QFileDialog.getOpenFileNames(
            self,
            "Import PT4 stats",
            "",
            "PT4 stat (*.pt4stat);;All files (*)",
        )
        if not paths:
            return
        try:
            from fpdb_3_legacy import pt4_import
            from fpdb_3_legacy.stat_registry import default_stats_dir, reload_default_registry

            dest = default_stats_dir() / "pt4_imported.toml"
            report = pt4_import.import_files(paths, dest)
            reload_default_registry()
        except Exception as e:
            log.exception("Failed to import .pt4stat")
            QMessageBox.critical(self, "Import failed", f"Could not import PT4 stats:\n{e}")
            return

        lines = [f"Imported {len(report.imported)} stat(s): {', '.join(report.imported) or '—'}"]
        if report.imported:
            lines.append(f"→ {dest}")
            lines.append("\nThey appear in Tournament graphs/stats; reopen the tab to see them.")
        if report.skipped:
            lines.append(f"\nSkipped {len(report.skipped)} stat(s) (unsupported / need data FPDB does not store):")
            for fname, warns in report.skipped.items():
                lines.append(f"• {fname}: {'; '.join(warns)[:200]}")
        QMessageBox.information(self, _("PT4 stats import"), "\n".join(lines))

    def dia_manage_hud_sites(self, widget, data=None) -> None:
        """Dialog to manage HUD sites - enable/disable sites."""
        dia = QDialog(self)
        dia.setWindowTitle(_("Manage HUD Sites"))
        dia.resize(800, 600)
        dia.setLayout(QVBoxLayout())

        # Header
        header_label = QLabel(_("Enable or disable sites for HUD display"))
        header_label.setProperty("class", "h2")
        dia.layout().addWidget(header_label)

        # Search box
        search_layout = QHBoxLayout()
        search_label = QLabel(_("Search:"))
        self.site_search = QLineEdit()
        self.site_search.setPlaceholderText("Type to filter sites...")
        search_layout.addWidget(search_label)
        search_layout.addWidget(self.site_search)
        dia.layout().addLayout(search_layout)

        # Create scrollable area for sites
        scroll_area = QScrollArea()
        scroll_widget = QWidget()
        scroll_layout = QVBoxLayout(scroll_widget)
        scroll_area.setWidget(scroll_widget)
        scroll_area.setWidgetResizable(True)
        dia.layout().addWidget(scroll_area)

        # Load current configuration
        self.load_profile()

        # Get all sites from site_ids
        site_checkboxes = {}
        site_widgets = []

        for site_name, site_id in self.config.site_ids.items():
            # Create a widget for each site
            site_widget = QWidget()
            site_layout = QHBoxLayout(site_widget)
            site_layout.setContentsMargins(5, 5, 5, 5)

            # Checkbox
            checkbox = QCheckBox()
            # Check if site is enabled in supported_sites
            try:
                checkbox.setChecked(self.config.supported_sites[site_name].enabled)
            except KeyError:
                checkbox.setChecked(False)

            site_layout.addWidget(checkbox)

            # Site name
            name_label = QLabel(site_name)
            name_label.setMinimumWidth(300)
            site_layout.addWidget(name_label)

            # Site ID
            id_label = QLabel(f"ID: {site_id}")
            id_label.setProperty("class", "badge")
            site_layout.addWidget(id_label)

            site_layout.addStretch()

            scroll_layout.addWidget(site_widget)
            site_checkboxes[site_name] = checkbox
            site_widgets.append((site_widget, site_name))

        # Connect search functionality
        def filter_sites() -> None:
            search_text = self.site_search.text().lower()
            for widget, name in site_widgets:
                widget.setVisible(search_text in name.lower())

        self.site_search.textChanged.connect(filter_sites)

        # Statistics label
        self.stats_label = QLabel()
        self.update_site_stats(site_checkboxes)
        dia.layout().addWidget(self.stats_label)

        # Connect checkboxes to update stats
        for checkbox in site_checkboxes.values():
            checkbox.stateChanged.connect(lambda: self.update_site_stats(site_checkboxes))

        # Buttons
        button_layout = QHBoxLayout()

        select_all_btn = QPushButton(_("Select All"))
        select_all_btn.clicked.connect(lambda: self.set_all_sites(site_checkboxes, True))
        button_layout.addWidget(select_all_btn)

        deselect_all_btn = QPushButton(_("Deselect All"))
        deselect_all_btn.clicked.connect(lambda: self.set_all_sites(site_checkboxes, False))
        button_layout.addWidget(deselect_all_btn)

        button_layout.addStretch()

        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        button_layout.addWidget(btns)

        dia.layout().addLayout(button_layout)

        btns.accepted.connect(dia.accept)
        btns.rejected.connect(dia.reject)

        # Show dialog and save if accepted
        if dia.exec():
            # Save the enabled/disabled state for each site
            for site_name, checkbox in site_checkboxes.items():
                enabled = checkbox.isChecked()
                enabled_str = "True" if enabled else "False"

                # Check if site exists in supported_sites
                if site_name in self.config.supported_sites:
                    # Use the edit_site method to properly update the XML
                    current_site = self.config.supported_sites[site_name]
                    self.config.edit_site(
                        site_name,
                        enabled_str,
                        current_site.screen_name,
                        current_site.HH_path,
                        current_site.TS_path,
                    )
                else:
                    # Create a new site entry if it doesn't exist
                    # First, check if there's a site node in the XML
                    site_node = self.config.get_site_node(site_name)
                    if site_node is None:
                        # Create a new site node
                        sites_nodes = self.config.doc.getElementsByTagName("supported_sites")
                        if sites_nodes:
                            sites_node = sites_nodes[0]
                        else:
                            # Create supported_sites node if it doesn't exist
                            root = self.config.doc.getElementsByTagName("FreePokerToolsConfig")[0]
                            sites_node = self.config.doc.createElement("supported_sites")
                            root.appendChild(sites_node)

                        new_site = self.config.doc.createElement("site")
                        new_site.setAttribute("site_name", site_name)
                        new_site.setAttribute("enabled", enabled_str)
                        new_site.setAttribute("screen_name", "YOUR SCREEN NAME HERE")
                        new_site.setAttribute("HH_path", "")
                        new_site.setAttribute("TS_path", "")
                        new_site.setAttribute("aux_enabled", "True")
                        sites_node.appendChild(new_site)
                    else:
                        # Site node exists but not in supported_sites dict, just update enabled
                        site_node.setAttribute("enabled", enabled_str)

            # Save configuration
            # Detect changes before saving
            config_manager = ConfigurationManager()
            if config_manager.initialized:
                pending_changes = config_manager.check_pending_changes(self.config)
                config_manager._pending_changes = pending_changes

            if self.save_config():
                self.reload_config()

    def update_site_stats(self, checkboxes) -> None:
        """Update the statistics label."""
        total = len(checkboxes)
        enabled = sum(1 for cb in checkboxes.values() if cb.isChecked())
        self.stats_label.setText(f"Enabled sites: {enabled} / {total}")
        # Use a class for styling instead of hard-coded CSS
        self.stats_label.setProperty("class", "info-box")

    def set_all_sites(self, checkboxes, state) -> None:
        """Set all site checkboxes to the given state."""
        for checkbox in checkboxes.values():
            checkbox.setChecked(state)

    def dia_import_filters(self, checkState) -> None:
        from PySide6.QtWidgets import QGridLayout, QGroupBox

        GAME_NAMES = {
            "holdem": "Hold'em",
            "2_holdem": "2-Card Hold'em",
            "6_holdem": "6-Plus Hold'em",
            "omahahi": "Omaha Hi",
            "fusion": "Fusion",
            "omahahilo": "Omaha Hi/Lo",
            "irish": "Irish",
            "5_omahahi": "5-Card Omaha Hi",
            "6_omahahi": "6-Card Omaha Hi",
            "5_omaha8": "5-Card Omaha Hi/Lo",
            "6_omaha8": "6-Card Omaha Hi/Lo",
            "cour_hi": "Courchevel Hi",
            "cour_hilo": "Courchevel Hi/Lo",
            "aof_omaha": "AoF Omaha",
            "5_studhi": "5-Card Stud",
            "razz": "Razz",
            "studhi": "7-Card Stud",
            "studhilo": "7-Card Stud Hi/Lo",
            "27_3draw": "2-7 Triple Draw",
            "fivedraw": "5-Card Draw",
            "badugi": "Badugi",
            "27_1draw": "2-7 Single Draw",
            "a5_3draw": "A-5 Triple Draw",
            "a5_1draw": "A-5 Single Draw",
            "27_razz": "2-7 Razz",
            "badacey": "Badacey",
            "badeucey": "Badeucey",
            "drawmaha": "Drawmaha",
            "drawmadugi": "Dramadugi",
            "drawmaha_high": "Drawmaha",
            "drawmaha_captain": "Captain",
        }

        GROUPS = {
            "Hold'em": ["holdem", "2_holdem", "6_holdem"],
            "Omaha": [
                "omahahi",
                "omahahilo",
                "5_omahahi",
                "6_omahahi",
                "5_omaha8",
                "6_omaha8",
                "cour_hi",
                "cour_hilo",
                "aof_omaha",
                "fusion",
                "irish",
            ],
            "Stud": ["5_studhi", "razz", "studhi", "studhilo", "27_razz"],
            "Draw && Others": [
                "27_3draw",
                "fivedraw",
                "badugi",
                "27_1draw",
                "a5_3draw",
                "a5_1draw",
                "badacey",
                "badeucey",
                "drawmaha",
                "drawmadugi",
                "drawmaha_high",
                "drawmaha_captain",
            ],
        }

        # Dynamically append any other games found in Card.games to prevent missed game types
        grouped_games_set = set()
        for g_list in GROUPS.values():
            grouped_games_set.update(g_list)
        other_games = [g for g in Card.games if g not in grouped_games_set]
        if other_games:
            GROUPS["Other"] = other_games

        from fpdb_3_legacy.ThemeManager import ThemeManager

        palette = ThemeManager().get_legacy_palette()
        border_color = palette.get("border", "#483d65")

        dia = QDialog(self)
        dia.setWindowTitle(_("Skip these games when importing"))
        dia.resize(750, 580)

        main_layout = QVBoxLayout()
        main_layout.setContentsMargins(18, 18, 18, 18)
        main_layout.setSpacing(12)
        dia.setLayout(main_layout)

        dia.setStyleSheet(f"""
            QScrollArea {{
                background-color: transparent;
                border: 1px solid {border_color};
                border-radius: 6px;
            }}
            QScrollArea > QWidget > QWidget {{
                background-color: transparent;
            }}
            QGroupBox {{
                margin-top: 16px;
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                left: 12px;
                padding: 0 4px;
            }}
        """)

        # Top Bar: Search & Selectors
        top_layout = QHBoxLayout()
        search_input = QLineEdit()
        search_input.setPlaceholderText("Search / filter games...")
        search_input.setClearButtonEnabled(True)
        top_layout.addWidget(search_input)

        select_all_btn = QPushButton(_("Select All"))
        select_none_btn = QPushButton(_("Clear All"))
        top_layout.addWidget(select_all_btn)
        top_layout.addWidget(select_none_btn)
        dia.layout().addLayout(top_layout)

        # Scroll Area for checkboxes
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_widget = QWidget()
        scroll_layout = QVBoxLayout(scroll_widget)
        scroll_layout.setSpacing(15)
        scroll_area.setWidget(scroll_widget)
        dia.layout().addWidget(scroll_area)

        checkboxes = {}
        group_widgets = []

        filter_str = self.config.get_import_parameters().get("importFilters", "")
        if isinstance(filter_str, str):
            filters = set(f.strip() for f in filter_str.split(",") if f.strip())
        else:
            filters = set(filter_str)

        # Build categorized Group Boxes
        for group_name, game_keys in GROUPS.items():
            if not game_keys:
                continue

            group_box = QGroupBox(group_name)
            group_grid = QGridLayout(group_box)
            group_grid.setContentsMargins(15, 20, 15, 15)
            group_grid.setHorizontalSpacing(25)
            group_grid.setVerticalSpacing(12)

            col_count = 3
            group_cbs = {}
            for idx, game in enumerate(game_keys):
                if game not in Card.games:
                    continue
                display_name = GAME_NAMES.get(game, game.replace("_", " ").title())
                cb = QCheckBox(display_name)
                cb.setToolTip(f"Internal key: {game}")
                if game in filters:
                    cb.setChecked(True)

                row = idx // col_count
                col = idx % col_count
                group_grid.addWidget(cb, row, col)
                checkboxes[game] = cb
                group_cbs[game] = cb

            if group_cbs:
                scroll_layout.addWidget(group_box)
                group_widgets.append((group_box, group_cbs))

        # Add vertical stretch at the end of the scroll layout to push content to top
        scroll_layout.addStretch()

        # Bottom Bar: Stats & Dialog Buttons
        bottom_layout = QHBoxLayout()
        stats_label = QLabel()
        stats_label.setStyleSheet("font-weight: bold;")
        bottom_layout.addWidget(stats_label)
        bottom_layout.addStretch()

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bottom_layout.addWidget(btns)
        dia.layout().addLayout(bottom_layout)

        btns.accepted.connect(dia.accept)
        btns.rejected.connect(dia.reject)

        # Helper to update stats
        def update_stats():
            total = len(checkboxes)
            selected = sum(1 for cb in checkboxes.values() if cb.isChecked())
            stats_label.setText(f"Skipping {selected} of {total} game types when importing")

        for cb in checkboxes.values():
            cb.stateChanged.connect(update_stats)

        update_stats()

        # Helper to toggle check states for visible boxes
        def set_visible_checked(state):
            for cb in checkboxes.values():
                if cb.isVisible():
                    cb.setChecked(state)

        select_all_btn.clicked.connect(lambda: set_visible_checked(True))
        select_none_btn.clicked.connect(lambda: set_visible_checked(False))

        # Filtering handler
        def filter_games():
            query = search_input.text().lower().strip()
            for group_box, group_cbs in group_widgets:
                any_visible = False
                for game, cb in group_cbs.items():
                    display_name = cb.text().lower()
                    match = (query in game.lower()) or (query in display_name)
                    cb.setVisible(match)
                    if match:
                        any_visible = True
                group_box.setVisible(any_visible)

        search_input.textChanged.connect(filter_games)

        if dia.exec():
            filterGames = []
            for game, cb in list(checkboxes.items()):
                if cb.isChecked():
                    filterGames.append(game)
            self.config.editImportFilters(",".join(filterGames))
            self.save_config()

    def dia_dump_db(self, widget, data=None) -> None:
        filename = "database-dump.sql"
        result = self.db.dumpDatabase()

        with open(filename, "w") as dumpFile:
            dumpFile.write(result)

    # end def dia_database_stats

    def dia_recreate_tables(self, widget, data=None) -> None:
        """Dialogue that asks user to confirm that he wants to delete and recreate the tables."""
        if self.obtain_global_lock("fpdb.dia_recreate_tables"):  # returns true if successful
            try:
                dia_confirm = QMessageBox(
                    QMessageBox.Warning,
                    "Wipe DB",
                    "Confirm deleting and recreating tables",
                    QMessageBox.Yes | QMessageBox.No,
                    self,
                )
                diastring = (
                    f"Please confirm that you want to (re-)create the tables. If there already are tables in"
                    f" the database <b>{self.db.database}</b> on <b>{self.db.host}</b>"
                    f" they will be <b>deleted</b> and you will have to re-import your histories.\nThis may take a while."
                )

                dia_confirm.setInformativeText(diastring)
                response = dia_confirm.exec()

                if response == QMessageBox.Yes:
                    self.db.recreate_tables()
                    # find any guibulkimport/guiautoimport windows and clear cache:
                    for t in self.threads:
                        if isinstance(t, GuiBulkImport.GuiBulkImport | GuiAutoImport.GuiAutoImport):
                            t.importer.database.resetCache()
                else:
                    log.info("User cancelled recreating tables")
            finally:
                self.release_global_lock()
        else:
            self.warning_box(
                "Cannot open Database Maintenance window because other"
                " windows have been opened. Re-start fpdb to use this option.",
            )

    def dia_recreate_hudcache(self, widget, data=None) -> None:
        if self.obtain_global_lock("dia_recreate_hudcache"):
            try:
                self.dia_confirm = QDialog()
                self.dia_confirm.setWindowTitle(_("Confirm recreating HUD cache"))
                self.dia_confirm.setLayout(QVBoxLayout())
                self.dia_confirm.layout().addWidget(QLabel(_("Please confirm that you want to re-create the HUD cache.")))

                hb1 = QHBoxLayout()
                self.h_start_date = QDateEdit(QDate.fromString(self.db.get_hero_hudcache_start(), "yyyy-MM-dd"))
                lbl = QLabel(" Hero's cache starts: ")
                btn = QPushButton(_("Cal"))
                btn.clicked.connect(partial(self.__calendar_dialog, entry=self.h_start_date))

                hb1.addWidget(lbl)
                hb1.addStretch()
                hb1.addWidget(self.h_start_date)
                hb1.addWidget(btn)
                self.dia_confirm.layout().addLayout(hb1)

                hb2 = QHBoxLayout()
                self.start_date = QDateEdit(QDate.fromString(self.db.get_hero_hudcache_start(), "yyyy-MM-dd"))
                lbl = QLabel(" Villains' cache starts: ")
                btn = QPushButton(_("Cal"))
                btn.clicked.connect(partial(self.__calendar_dialog, entry=self.start_date))

                hb2.addWidget(lbl)
                hb2.addStretch()
                hb2.addWidget(self.start_date)
                hb2.addWidget(btn)
                self.dia_confirm.layout().addLayout(hb2)

                btns = QDialogButtonBox(QDialogButtonBox.Yes | QDialogButtonBox.No)
                self.dia_confirm.layout().addWidget(btns)
                btns.accepted.connect(self.dia_confirm.accept)
                btns.rejected.connect(self.dia_confirm.reject)

                response = self.dia_confirm.exec()
                if response:
                    log.info("Rebuilding HUD Cache ...")

                    self.db.rebuild_cache(
                        self.h_start_date.date().toString("yyyy-MM-dd"),
                        self.start_date.date().toString("yyyy-MM-dd"),
                    )
                else:
                    log.info("User cancelled rebuilding hud cache")
            finally:
                self.release_global_lock()
        else:
            self.warning_box(
                "Cannot open Database Maintenance window because other windows have been opened. "
                "Re-start fpdb to use this option.",
            )

    def help_research_omaha(self, widget, data=None) -> None:
        """Open the Omaha reading of the Research Browser (#353).

        The quick start teaches the browser with Hold'em examples, and the one
        view that cannot work on a four-card game is the one it leads with. An
        Omaha player deserves an entry of their own rather than a guide that
        keeps saying "not for you".
        """
        from fpdb_3_legacy import help_links

        if not help_links.open_help("research-omaha"):
            self.info_box(
                "Research Browser for Omaha",
                f"The guide is published at {help_links.DOCS_URL}/research-omaha.md",
            )

    def help_fair_play(self, widget, data=None) -> None:
        """Open what fpdb does during play, and what rooms say about it (#450)."""
        from fpdb_3_legacy import help_links

        if not help_links.open_help("fair-play"):
            self.info_box(
                _("What fpdb does while you play"),
                _("The guide is published at {url}").format(url=f"{help_links.DOCS_URL}/fair-play.md"),
            )

    def dia_rebuild_analytics(self, widget, data=None) -> None:
        """Re-derive the analytics rows this database is missing (#351).

        A database imported before the analytics layers existed holds hands and
        actions but none of the rows derived from them, so every Research
        Browser question answers "0 decisions" and the context-aware HUD panels
        have nothing to read. The rebuild has existed since #305 and nothing
        called it: only the demo-workspace tool did, which is no help to a user
        with their own history.
        """
        from fpdb_3_legacy.analytics_lifecycle import rebuildable_subsystems, subsystems_ahead_of_code
        from fpdb_3_legacy.analytics_rebuild import rebuild_subsystems

        if not self.obtain_global_lock("dia_rebuild_analytics"):
            self.warning_box(
                "Cannot open Database Maintenance window because"
                " other windows have been opened. Re-start fpdb to use this option.",
            )
            return
        try:
            # Deliberately not stale_subsystems(): that list includes rows a
            # *newer* fpdb wrote, which this version cannot read as current but
            # must not overwrite with its own older rules either.
            stale = list(rebuildable_subsystems(self.db))
            ahead = list(subsystems_ahead_of_code(self.db))
            if ahead:
                self.warning_box(
                    "These analytics rows were written by a newer version of fpdb and are left "
                    f"untouched, because re-deriving them here would replace them with older "
                    f"rules:\n\n    {', '.join(ahead)}\n\n"
                    "Upgrade fpdb to read them.",
                    "Rebuild Analytics Data",
                )
            if not stale:
                self.info_box("Rebuild Analytics Data", "There is nothing for this version to rebuild.")
                return
            confirm = QMessageBox(
                QMessageBox.Warning,
                "Rebuild Analytics Data",
                "Confirm rebuilding the analytics data",
                QMessageBox.Yes | QMessageBox.No,
                self,
            )
            confirm.setInformativeText(
                f"These subsystems were derived by older rules, or never derived at all:\n\n"
                f"    {', '.join(stale)}\n\n"
                "Re-deriving them reads the hands already stored -- no hand history files are "
                "needed and no hand ids change. It can take a while on a large database.",
            )
            if confirm.exec() != QMessageBox.Yes:
                log.info("User cancelled rebuilding analytics data")
                return
            log.info("Rebuilding analytics data: %s", stale)
            result = rebuild_subsystems(self.db, self.config, stale)
            log.info("Analytics rebuild finished: %s", result)
            summary = f"{result.rebuilt} of {result.scanned} hands re-derived."
            if result.failed:
                # Named rather than buried in the log: a rebuild that silently
                # derived nothing is what left the Research Browser empty in the
                # first place.
                summary += f"\n\n{result.failed} hand(s) failed. First: {result.failures[0]}"
            self.info_box("Rebuild Analytics Data", summary)
        finally:
            self.release_global_lock()

    def dia_rebuild_indexes(self, widget, data=None) -> None:
        if self.obtain_global_lock("dia_rebuild_indexes"):
            try:
                self.dia_confirm = QMessageBox(
                    QMessageBox.Warning,
                    "Rebuild DB",
                    "Confirm rebuilding database indexes",
                    QMessageBox.Yes | QMessageBox.No,
                    self,
                )
                diastring = "Please confirm that you want to rebuild the database indexes."
                self.dia_confirm.setInformativeText(diastring)

                response = self.dia_confirm.exec()
                if response == QMessageBox.Yes:
                    log.info(" Rebuilding Indexes ... ")
                    self.db.rebuild_indexes()

                    log.info(" Cleaning Database ... ")
                    self.db.vacuumDB()

                    log.info(" Analyzing Database ... ")
                    self.db.analyzeDB()
                else:
                    log.info("User cancelled rebuilding db indexes")
            finally:
                self.release_global_lock()
        else:
            self.warning_box(
                "Cannot open Database Maintenance window because"
                " other windows have been opened. Re-start fpdb to use this option.",
            )

    def dia_repair_hand_raises(self, widget, data=None) -> None:
        """Recompute the per-street raise counts that older imports shifted (#968)."""
        if not self.obtain_global_lock("dia_repair_hand_raises"):
            self.warning_box(
                _(
                    "Cannot open Database Maintenance window because other windows have been opened."
                    " Re-start fpdb to use this option.",
                ),
            )
            return
        try:
            title = _("Repair Raise Counts")
            wrong = self.db.count_wrong_hand_raises()
            if not wrong:
                self.info_box(title, _("Every hand already holds the right raise counts."))
                return
            confirm = QMessageBox(
                QMessageBox.Warning,
                title,
                _("Confirm repairing the raise counts"),
                QMessageBox.Yes | QMessageBox.No,
                self,
            )
            confirm.setInformativeText(
                _(
                    "{count} hand(s) hold wrong bet and raise counts per street. They are recomputed"
                    " from the actions of each player already stored: no hand history files are needed."
                    " It can take a while on a large database.",
                ).format(count=wrong),
            )
            if confirm.exec() != QMessageBox.Yes:
                log.info("User cancelled repairing the raise counts")
                return
            repaired = self.db.repair_hand_raises()
            log.info("Repaired the raise counts of %s hand(s)", repaired)
            self.info_box(title, _("{count} hand(s) repaired.").format(count=repaired))
        finally:
            self.release_global_lock()

    def dia_repair_walk_chances(self, widget, data=None) -> None:
        """Clear the VPIP and aggression opportunities that older imports gave to a walk (#968)."""
        if not self.obtain_global_lock("dia_repair_walk_chances"):
            self.warning_box(
                _(
                    "Cannot open Database Maintenance window because other windows have been opened."
                    " Re-start fpdb to use this option.",
                ),
            )
            return
        try:
            title = _("Repair Walk Opportunities")
            wrong = self.db.count_wrong_walk_chances()
            if not wrong:
                self.info_box(title, _("No player holds a VPIP or aggression opportunity they never had."))
                return
            confirm = QMessageBox(
                QMessageBox.Warning,
                title,
                _("Confirm repairing the walk opportunities"),
                QMessageBox.Yes | QMessageBox.No,
                self,
            )
            confirm.setInformativeText(
                _(
                    "{count} player row(s) hold a VPIP or aggression opportunity they never had: the big blind"
                    " of a hand everyone folded to, a player sitting out, or one all-in from posting a blind or an"
                    " ante. They are corrected from the data already stored, then the statistics caches are"
                    " rebuilt: no hand history files are needed."
                    " It can take a while on a large database.",
                ).format(count=wrong),
            )
            if confirm.exec() != QMessageBox.Yes:
                log.info("User cancelled repairing the walk opportunities")
                return
            repaired = self.db.repair_walk_chances()
            log.info("Repaired the walk opportunities of %s player row(s)", repaired)
            self.info_box(title, _("{count} player row(s) repaired.").format(count=repaired))
        finally:
            self.release_global_lock()

    def dia_repair_blind_chances(self, widget, data=None) -> None:
        """Give back the VPIP opportunities that older imports took from a folded blind (#1440)."""
        if not self.obtain_global_lock("dia_repair_blind_chances"):
            self.warning_box(
                _(
                    "Cannot open Database Maintenance window because other windows have been opened."
                    " Re-start fpdb to use this option.",
                ),
            )
            return
        try:
            title = _("Repair Blind Opportunities")
            missing = self.db.count_missing_blind_chances()
            if not missing:
                self.info_box(title, _("No folded blind is missing its VPIP opportunity."))
                return
            confirm = QMessageBox(
                QMessageBox.Warning,
                title,
                _("Confirm repairing the blind opportunities"),
                QMessageBox.Yes | QMessageBox.No,
                self,
            )
            confirm.setInformativeText(
                _(
                    "{count} player row(s) are missing a VPIP opportunity: a blind who folded was not counted, so"
                    " the small blind's VPIP reads 100% and everyone's is too high. They are corrected from the data"
                    " already stored, then the statistics caches are rebuilt: no hand history files are needed."
                    " It can take a while on a large database.",
                ).format(count=missing),
            )
            if confirm.exec() != QMessageBox.Yes:
                log.info("User cancelled repairing the blind opportunities")
                return
            repaired = self.db.repair_blind_chances()
            log.info("Repaired the blind opportunities of %s player row(s)", repaired)
            self.info_box(title, _("{count} player row(s) repaired.").format(count=repaired))
        finally:
            self.release_global_lock()

    def dia_logs(self, widget, data=None) -> None:
        """Opens the log viewer window."""
        # remove members from self.threads if close messages received
        self.process_close_messages()

        viewer = None
        for _i, t in enumerate(self.threads):
            if str(t.__class__) == "GuiLogView.GuiLogView":
                viewer = t
                break

        if viewer is None:
            # print "creating new log viewer"
            new_thread = GuiLogView.GuiLogView(self.config, self.window, self.closeq)
            self.threads.append(new_thread)
        else:
            # print "showing existing log viewer"
            viewer.get_dialog().present()

        # if lock_set:
        #    self.release_global_lock()

    def dia_site_preferences_seat(self, widget, data=None) -> None:
        """Open modern seat preferences dialog."""
        from fpdb_3_legacy.ModernSeatPreferences import ModernSeatPreferencesDialog

        # Create and display modern dialog
        dia = ModernSeatPreferencesDialog(self.config, self)

        # Dialog handles saving and reloading itself
        dia.exec()

    def dia_session_guard(self, widget=None, data=None) -> None:
        """Open the Session Guard (#395): limits for the session being played."""
        from fpdb_3_legacy.session_guard_dialog import (
            SessionGuardAlert,
            SessionGuardDialog,
            SessionGuardIndicator,
            SessionGuardMonitor,
        )

        if getattr(self, "session_guard", None) is None:
            # One monitor for the window's lifetime: it keeps running with the dialog closed,
            # and reads through the window's current connection and configuration so a
            # configuration reload is followed.
            self.session_guard = SessionGuardMonitor(lambda: self.db, lambda: self.config, self)
            self.session_guard_alert = SessionGuardAlert(self.session_guard, self)
            self.session_guard.alerts.connect(lambda _fired: self.session_guard_alert.show_pending())
            self.session_guard_indicator = SessionGuardIndicator(self.session_guard, self.dia_session_guard, self)
            self.statusBar().addPermanentWidget(self.session_guard_indicator)
        dialog = getattr(self, "session_guard_dialog", None)
        if dialog is None:
            # No configuration pinned: the dialog reads the window's current one, which a
            # reload replaces while the modeless dialog stays open.
            dialog = SessionGuardDialog(self.session_guard, parent=self)
            # Kept so the modeless dialog is not garbage-collected while open.
            self.session_guard_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _capture_missing(self) -> bool:
        """Say so, and answer True, when this install carries no capture package (#451)."""
        from fpdb_3_legacy import live_capture_consent

        if live_capture_consent.capture_installed():
            return False
        self.info_box(_("Live capture"), str(live_capture_consent.CaptureNotInstalled()))
        return True

    def launch_swc_capture(self, widget=None, data=None) -> None:
        """Launch the SwC Poker Console & Replayer."""
        if self._capture_missing():
            return
        from fpdb_3_legacy.capture.swc_poker_console import SwCPokerConsoleDialog

        try:
            dialog = SwCPokerConsoleDialog(self.config, self)
            dialog.show()
            # Keep a reference to prevent garbage collection of the modeless dialog
            self._swc_console = dialog
            self.logger.info("Opened SwC Poker Console & Replayer successfully.")
        except Exception as e:
            self.logger.error(f"Failed to open SwC Poker Console & Replayer: {e}")

    def show_first_run_setup(self) -> None:
        """Resume the setup guide on the active configuration."""
        from fpdb_3_legacy.first_run_setup import SetupGuide, start_configured_import
        from fpdb_3_legacy.ThemeManager import ThemeManager

        guide = SetupGuide(self.config, ThemeManager(), self)
        accepted = bool(guide.exec())
        thread = start_configured_import(self) if accepted and guide.wants_import() else None
        if options.autoimport:
            if thread is not None:
                thread.finished.connect(lambda: QTimer.singleShot(0, lambda: self.tab_auto_import(None)))
            elif accepted or guide.deferred:
                self.tab_auto_import(None)
        if options.initialRun and not options.hidden:
            self.choose_navigation_layout()

    def dia_site_preferences(self, widget, data=None) -> None:
        """Open modern site preferences dialog."""
        from fpdb_3_legacy.ModernSitePreferences import ModernSitePreferencesDialog

        # No need to reload profile, use existing config
        # self.load_profile()  # Commented to avoid re-reading XML

        # Create and display modern dialog
        dia = ModernSitePreferencesDialog(self.config, self)

        if dia.exec():
            # Get changes
            changes = dia.get_changes()

            # Apply changes
            for site_name, values in changes.items():
                if site_name in self.config.supported_sites:
                    self.config.edit_site(
                        site_name,
                        str(values["enabled"]),
                        values["screen_name"],
                        values["hh_path"],
                        values["ts_path"],
                    )
                    # Persist hero aliases (nickname changes / extra accounts).
                    # set_hero_aliases keeps screen_name as the primary alias, so
                    # it must run after edit_site to take precedence.
                    hero_aliases = values.get("hero_aliases")
                    if hero_aliases is not None:
                        self.config.set_hero_aliases(site_name, hero_aliases)

            # Apply data source hero aliases (Data Sources tab, #423).
            if hasattr(dia, "get_data_source_changes"):
                for source_name, source_aliases in dia.get_data_source_changes().items():
                    self.config.set_data_source_hero_aliases(source_name, source_aliases)

            # Apply multiroom hero profile changes (Hero Profiles tab).
            if hasattr(dia, "get_profile_changes"):
                working, deleted = dia.get_profile_changes()
                for profile_name in deleted:
                    self.config.delete_hero_profile(profile_name)
                for profile_name, profile_data in working.items():
                    self.config.save_hero_profile(
                        profile_name,
                        profile_data["links"],
                        default=profile_data["default"],
                    )

            # Detect changes before saving
            config_manager = ConfigurationManager()
            if config_manager.initialized:
                pending_changes = config_manager.check_pending_changes(self.config)
                config_manager._pending_changes = pending_changes

            if self.save_config():
                self.reload_config()

    # The following methods are now managed by ModernSitePreferences
    # but are kept for compatibility with other part of code

    def autoenableSite(self, text, checkbox) -> None:
        # autoactivate site if something gets typed in the screename field
        checkbox.setChecked(True)

    def reload_hud_displays(self) -> None:
        """Tell the user that HUD displays pick up config changes on their own.

        The HUD subprocesses poll HUD_config.xml (fingerprint check with the
        tables) and rebuild the affected tables themselves, so there is no
        per-thread entry point to call here; reload_hud_config() never existed
        on GuiAutoImport and only logged an AttributeError (#741).
        """
        log.info("HUD displays reload HUD_config.xml changes on their own file poll.")
        self.statusBar().showMessage("HUD displays pick up config changes automatically", 3000)

    def save_config(self) -> bool:
        """Persist self.config, telling the user when the write failed.

        A failed write must not pass silently: the in-memory edits would then
        look saved while the file keeps the old content, and a later save from
        a stale DOM would wipe them (#741).
        """
        try:
            self.config.save()
            return True
        except OSError as e:
            log.exception("Could not save %s", self.config.file)
            self.warning_box(f"Could not save the configuration to {self.config.file}:\n{e}")
            return False

    def reload_config(self) -> None:
        """Reloads the configuration with dynamic reload support."""
        if len(self.nb_tab_names) == 1:
            # Try dynamic reloading via ConfigurationManager
            config_manager = ConfigurationManager()

            # Initialize ConfigurationManager if not already done
            if not config_manager.initialized:
                config_manager.initialize(self.config.file)

            success, message, restart_changes = config_manager.reload_config()

            if success and not restart_changes:
                # Dynamic reload successful without changes requiring restart
                # IMPORTANT: Update self.config to point to the config of ConfigurationManager
                self.config = config_manager.get_config()

                # Also update references in existing tabs
                for thread in self.threads:
                    if hasattr(thread, "config"):
                        thread.config = self.config

                if "No changes detected" in message:
                    self.info_box("Configuration", message)
                else:
                    self.info_box("Configuration updated", message)
                log.info(f"Configuration reloaded: {message}")
            elif success and restart_changes:
                # Some changes require restart
                changes_text = "\n".join([f"- {c.path}: {c.old_value} → {c.new_value}" for c in restart_changes[:5]])
                if len(restart_changes) > 5:
                    changes_text += f"\n... and {len(restart_changes) - 5} other changes"

                self.warning_box(
                    f"{message}\n\n"
                    "The following changes require a restart:\n"
                    f"{changes_text}\n\n"
                    "Fpdb must be restarted now.\n\nClick OK to close Fpdb.",
                )
                sys.exit()
            else:
                # Reload failed
                self.warning_box(
                    f"Error while reloading configuration:\n{message}\n\n"
                    "Fpdb must be restarted now.\n\nClick OK to close Fpdb.",
                )
                sys.exit()
        else:
            self.warning_box(
                "The updated preferences have not been loaded because windows are open. Restart fpdb to load them.",
            )

    def process_close_messages(self) -> None:
        # check for close messages
        try:
            while True:
                name = self.closeq.get(False)
                for i, t in enumerate(self.threads):
                    if str(t.__class__) == str(name):
                        # thread has ended so remove from list:
                        del self.threads[i]
                        break
        except queue.Empty:
            # no close messages on queue, do nothing
            pass

    def __calendar_dialog(self, *_args: object, entry: QDateEdit) -> None:
        """Let the user pick a date for ``entry`` from a calendar.

        ``*_args`` because PySide6 connects a partial to the argument-less
        clicked() overload: a required positional here raises a TypeError that Qt
        swallows, and the button does nothing.
        """
        d = QDialog(self.dia_confirm)
        d.setWindowTitle(_("Pick a date"))

        vb = QVBoxLayout()
        d.setLayout(vb)
        cal = QCalendarWidget()
        # A new calendar selects today, which Done would turn into the cache's start.
        cal.setSelectedDate(entry.date())
        vb.addWidget(cal)

        btn = QPushButton(_("Done"))
        btn.clicked.connect(partial(self.__get_date, calendar=cal, entry=entry, win=d))

        vb.addWidget(btn)

        d.exec()

    def __get_date(self, *_args: object, calendar: QCalendarWidget, entry: QDateEdit, win: QDialog) -> None:
        """Copy the date selected in ``calendar`` to ``entry`` and close the dialog."""
        entry.setDate(calendar.selectedDate())
        win.accept()

    def _apply_window_title(self) -> None:
        """Name the running build, in the window and in the drawn title bar (#1146).

        One method for both, because they disagreeing is how a screenshot stops
        matching the Help > Version tab: the window title is what the task bar and
        a window manager show, and the label is what the frameless bar shows on
        Linux. The tooltip carries what the compact title rests on.
        """
        self.setWindowTitle(WINDOW_TITLE)
        self.setToolTip(BUILD.detail)
        title_bar = getattr(self, "custom_title_bar", None)
        if title_bar is not None:
            title_bar.title.setText(WINDOW_TITLE)
            title_bar.title.setToolTip(BUILD.detail)

    def _add_title_and_menu_bars(self) -> None:
        """Stack the replacement title bar and the menu bar on the central layout.

        On Windows the frame is the native one (#1378), so there is no title bar to
        draw and the menu bar is the window's own, right under the native title. On
        macOS the menu bar is the native one. On Linux the window is
        frameless, so the title bar must be the topmost row: it carries the
        window buttons and the drag handler. ``QLayout.setMenuBar`` reserves a
        strip above the layout's contents and used to put the menu bar over the
        title bar (#823), so the menu bar is added as an ordinary second row.

        That row is a menu bar of our own, not ``QMainWindow.menuBar()``: once
        the window's menu bar is moved into another layout, ``menuBar()`` no
        longer finds it and creates a fresh one at the top of the window, which
        is the bar ``createMenuBar`` would then fill. ``menuBar`` is overridden
        below to return this one.
        """
        self.custom_title_bar = None
        if sys.platform != "win32":
            self.custom_title_bar = CustomTitleBar(self)
            self.central_layout.addWidget(self.custom_title_bar)
        if window_frame.draws_own_title_bar(sys.platform):
            self.menu_bar = QMenuBar(self.central_widget)
            self.central_layout.addWidget(self.menu_bar)
        else:
            self.setMenuBar(self.menuBar())

    def menuBar(self) -> QMenuBar:
        """The menu bar in the central layout on Linux, the window's otherwise."""
        menu_bar = getattr(self, "menu_bar", None)
        return menu_bar if menu_bar is not None else super().menuBar()

    def createMenuBar(self) -> None:
        """Build the menu bar from the declarative layout in ``menu_layout``."""
        from fpdb_3_legacy import menu_layout

        _t = menu_layout.translate
        mb = self.menuBar()
        for old_action in self.findChildren(QAction):
            if old_action.objectName() == "navigationPaletteAction":
                old_action.setShortcut("")
        mb.clear()
        palette_action = None
        for menu_spec in menu_layout.menu_layout():
            menu = mb.addMenu(_t(menu_spec.title))
            for item in menu_spec.items:
                if item.handler == menu_layout.THEMES_SUBMENU:
                    self._build_themes_submenu(menu, _t(item.label))
                    continue
                if item.handler == menu_layout.LANGUAGE_SUBMENU:
                    self._build_language_submenu(menu, _t(item.label))
                    continue
                if item.handler == menu_layout.TEXT_SIZE_SUBMENU:
                    self._build_text_size_submenu(menu, _t(item.label))
                    continue
                if item.handler == menu_layout.FILTER_DENSITY_SUBMENU:
                    self._build_filter_density_submenu(menu, _t(item.label))
                    continue
                if item.separator_before:
                    menu.addSeparator()
                action = self.makeAction(
                    _t(item.label),
                    getattr(self, item.handler),
                    item.shortcut,
                    _t(item.tip) if item.tip else None,
                    checkable=item.checkable,
                )
                if item.handler == "open_navigation_palette":
                    palette_action = action
                    action.setObjectName("navigationPaletteAction")
                if item.handler == "toggle_auto_backup":
                    self.auto_backup_action = action
                    self._sync_auto_backup_action()
                if item.handler == "show_logger_dev_tool":
                    self.logger_dev_tool_action = action
                menu.addAction(action)
        if palette_action is not None:
            from fpdb_3_legacy.navigation_palette import assign_palette_shortcut

            assign_palette_shortcut(palette_action, self.findChildren(QAction))

    def _build_themes_submenu(self, parent_menu, title) -> None:
        """Create the Themes submenu under ``parent_menu`` and fill it."""
        self._themes_menu = parent_menu.addMenu(title)
        self._populate_themes_menu()

    def _populate_themes_menu(self) -> None:
        """(Re)fill the Themes submenu from the available Qt themes."""
        from fpdb_3_legacy.menu_layout import translate as _t

        menu = getattr(self, "_themes_menu", None)
        if menu is None:
            return
        menu.clear()
        try:
            from fpdb_3_legacy.ThemeManager import ThemeManager

            themes = ThemeManager().get_available_qt_themes()
        except ImportError:
            themes = [
                "dark_purple.xml",
                "dark_teal.xml",
                "dark_blue.xml",
                "dark_cyan.xml",
                "dark_pink.xml",
                "dark_red.xml",
                "light_purple.xml",
                "light_teal.xml",
                "light_blue.xml",
                "light_cyan.xml",
                "light_pink.xml",
                "light_red.xml",
            ]
        for theme in themes:
            action = QAction(theme, self)
            action.triggered.connect(partial(self.change_theme, theme))
            menu.addAction(action)
        menu.addSeparator()
        menu.addAction(
            self.makeAction(_t("Create Custom Theme..."), self.show_theme_creator, tip=_t("Create a new custom theme")),
        )

    def _build_text_size_submenu(self, parent_menu, title) -> None:
        """View > Text size: the application text, not the HUD's (#946)."""
        from fpdb_3_legacy import menu_layout
        from fpdb_3_legacy.config_gui import TEXT_SCALES
        from fpdb_3_legacy.ThemeManager import ThemeManager

        menu = parent_menu.addMenu(title)
        group = QActionGroup(menu)
        group.setExclusive(True)
        chosen = ThemeManager().get_text_scale()
        for scale in TEXT_SCALES:
            action = QAction(menu_layout.text_size_label(scale), self, checkable=True)
            action.setChecked(scale == chosen)
            action.triggered.connect(partial(self._on_select_text_size, scale))
            group.addAction(action)
            menu.addAction(action)
        self._text_size_menu = menu

    def _build_filter_density_submenu(self, parent_menu, title) -> None:
        """View > Filter density: how much room the filter sidebars take (#951)."""
        from fpdb_3_legacy import menu_layout
        from fpdb_3_legacy.filter_density import DENSITIES
        from fpdb_3_legacy.ThemeManager import ThemeManager

        menu = parent_menu.addMenu(title)
        group = QActionGroup(menu)
        group.setExclusive(True)
        chosen = ThemeManager().get_filter_density()
        for density in DENSITIES:
            action = QAction(menu_layout.density_label(density), self, checkable=True)
            action.setChecked(density == chosen)
            action.triggered.connect(partial(self._on_select_filter_density, density))
            group.addAction(action)
            menu.addAction(action)

    def _on_select_filter_density(self, density, checked=False) -> None:
        """Re-space every open filter sidebar now and keep the choice."""
        from fpdb_3_legacy.ThemeManager import ThemeManager

        if not ThemeManager().set_filter_density(density):
            QMessageBox.warning(self, _("Filter density"), _("Could not save the filter density."))

    def _on_select_text_size(self, scale, checked=False) -> None:
        """Rescale the application text now and keep it for the next start."""
        from fpdb_3_legacy.ThemeManager import ThemeManager

        if not ThemeManager().set_text_scale(scale):
            QMessageBox.warning(self, _("Text size"), _("Could not save the text size."))
            return
        self.update_title_bar_theme()

    def _build_language_submenu(self, parent_menu, title) -> None:
        """Create the Language submenu: System default + every installed locale."""
        from pathlib import Path

        from PySide6.QtCore import QLocale

        from fpdb_3_legacy import menu_layout
        from fpdb_3_legacy.Configuration import GRAPHICS_PATH
        from fpdb_3_legacy.i18n_compile import available_locales, completion

        menu = parent_menu.addMenu(title)
        locale_dir = Path(GRAPHICS_PATH).parent / "locale"
        try:
            available = available_locales(locale_dir)
        except Exception:  # noqa: BLE001 - a missing locale dir must not break the menu
            available = []
        current = self.config.general.get("ui_language", "system") if getattr(self, "config", None) else "system"

        for code, checked in menu_layout.language_options(available, current):
            if code == menu_layout.SYSTEM_LANGUAGE:
                label = menu_layout.translate("System default")
            elif code == menu_layout.SOURCE_LANGUAGE:
                label = "English"
            else:
                try:
                    done = completion(locale_dir / f"fpdb-{code}.po")
                except OSError:
                    done = None
                name = QLocale(code).nativeLanguageName().capitalize() or code
                label = menu_layout.language_label(name, done)
            action = QAction(label, self, checkable=True)
            action.setChecked(checked)
            action.triggered.connect(partial(self._on_select_language, code))
            menu.addAction(action)

    def _on_select_language(self, code) -> None:
        """Persist the chosen UI language and tell the user a restart is needed."""
        from fpdb_3_legacy.menu_layout import translate as _t

        try:
            self.config.set_general(lang=code)
            self.config.save()
            self.config.general["ui_language"] = code
        except Exception as exc:  # noqa: BLE001 - report a failed save to the user
            log.exception("Could not save UI language %r", code)
            QMessageBox.warning(self, _t("Language"), f"{_t('Could not save the language setting:')}\n{exc}")
            return
        QMessageBox.information(
            self,
            _t("Language"),
            _t("The language change will take effect the next time you start fpdb."),
        )

    def makeAction(self, name, callback, shortcut=None, tip=None, checkable=False):
        action = QAction(name, self)
        if shortcut:
            action.setShortcut(shortcut)
        if tip:
            action.setToolTip(tip)
        if checkable:
            action.setCheckable(True)
            action.toggled.connect(callback)
        else:
            action.triggered.connect(callback)
        return action

    def show_hand_history_batch(self, widget=None, data=None) -> None:
        """Open the isolated hand-history anonymizer (#1630)."""
        from fpdb_3_legacy.hh_batch_dialog import open_hand_history_batch

        dialog = getattr(self, "hand_history_batch", None)
        try:
            if dialog is not None and dialog.isVisible():
                dialog.raise_()
                dialog.activateWindow()
                return
        except RuntimeError:
            pass  # The previous window was deleted.
        self.hand_history_batch = open_hand_history_batch(self)

    def show_parser_debugger(self, widget=None, data=None) -> None:
        """Open the Parser Debugger (#903): what a converter reads from a hand history."""
        from fpdb_3_legacy.parser_debugger_dialog import show_parser_debugger

        dialog = getattr(self, "parser_debugger", None)
        try:
            if dialog is not None and dialog.isVisible():
                dialog.raise_()
                dialog.activateWindow()
                return
        except RuntimeError:  # the window was closed and deleted
            pass
        # Kept so the modeless window is not garbage-collected while open.
        self.parser_debugger = show_parser_debugger(self.config, self)

    def show_logger_dev_tool(self) -> None:
        """Open the advanced logger development tool."""
        try:
            from loggingFpdb import show_logger_dev_tool

            show_logger_dev_tool(self)
            self.statusBar().showMessage("Logger Dev Tool open")
        except Exception as e:
            log.exception(f"Error opening Logger Dev Tool: {e}")
            self.statusBar().showMessage(f"Error: {e}")

    def show_theme_creator(self) -> None:
        """Open the custom theme creator dialog."""
        try:
            from fpdb_3_legacy.ThemeCreatorDialog import show_theme_creator

            result = show_theme_creator(self)
            if result:  # Dialog was accepted (theme created)
                # Refresh the themes menu to include the new theme
                self.refresh_themes_menu()
                self.statusBar().showMessage("Custom theme created successfully")
            else:
                self.statusBar().showMessage("Theme creation cancelled")
        except Exception as e:
            log.exception(f"Error opening Theme Creator: {e}")
            self.statusBar().showMessage(f"Error: {e}")

    def refresh_themes_menu(self) -> None:
        """Refresh the themes submenu to include new custom themes."""
        try:
            self._populate_themes_menu()
        except Exception as e:
            log.exception(f"Error refreshing themes menu: {e}")

    def load_profile(self, create_db=False) -> None:
        """Loads profile from the provided path name.
        Sets:
        - self.settings
        - self.config
        - self.db.
        """
        # Load the configuration
        self.config = Configuration.Config(file=options.config, dbname=options.dbname)
        if self.config.file_error:
            self.warning_box(
                f"There is an error in your config file {self.config.file}:\n{self.config.file_error!s}",
                diatitle="CONFIG FILE ERROR",
            )
            sys.exit()

        # Now reconfigure logging with the log directory from the configuration.
        # Only when it actually changed: setup_logging() tears down the root
        # handlers and reopens the rotating log file, and load_profile() runs on
        # nearly every dialog the menus open.
        if self.config.dir_log != getattr(self, "_configured_log_dir", None):
            try:
                setup_logging(log_dir=self.config.dir_log)
            except OSError as e:
                # setup_logging attaches the console handler first, so logging still works.
                log.error(f"Cannot write logs in {self.config.dir_log}, logging to the console only: {e}")
            self._configured_log_dir = self.config.dir_log
            if options.log_level != "EMPTY":
                level = getattr(logging, options.log_level)
                logging.getLogger().setLevel(level)
                for handler in logging.getLogger().handlers:
                    handler.setLevel(level)

        log.info(f"Logfile is {os.path.join(self.config.dir_log, 'fpdb-log.txt')}")
        log.info(f"load profiles {self.config.example_copy}")
        log.info(f"{self.display_config_created_dialogue}")
        log.info(f"{self.config.wrongConfigVersion}")

        # First-run guidance is scheduled after the window is ready.
        self.display_config_created_dialogue = False
        if self.config.wrongConfigVersion or self.config.config_reference_errors:
            warning = QMessageBox(self)
            warning.setIcon(QMessageBox.Warning)
            warning.setWindowTitle(_("Configuration needs attention"))
            warning.setText(
                f"Configuration: {self.config.file}\n"
                f"Version {self.config.general['version']}; expected {Configuration.CONFIG_VERSION}."
            )
            warning.setInformativeText(
                "Upgrade adds missing HUD definitions and repairs known renamed references, "
                "while preserving existing profiles, layouts, sites, screen names and favourite seats. "
                "A separate backup is saved before writing. Unknown versions or unresolved references "
                "require manual review."
            )
            warning.setDetailedText("\n".join(self.config.config_reference_errors))
            warning.setStandardButtons(QMessageBox.Close)
            upgrade = None
            from fpdb_3_legacy.config_migrations import MIGRATIONS

            if any(old == self.config.general["version"] for old, _new, _step in MIGRATIONS):
                upgrade = warning.addButton(_("Back up and upgrade"), QMessageBox.AcceptRole)
            warning.exec()
            if upgrade is not None and warning.clickedButton() is upgrade:
                try:
                    backup = self.config.upgrade_config()
                    self.config = Configuration.Config(file=self.config.file, dbname=options.dbname)
                    self.info_box("Configuration upgraded", [f"Backup saved to {backup}"])
                except (OSError, ValueError) as exc:
                    self.warning_box(f"Configuration upgrade failed: {exc}")

        # Set up application settings
        self.settings = {}
        self.settings["global_lock"] = self.lock
        if os.sep == "/":
            self.settings["os"] = "linuxmac"
        else:
            self.settings["os"] = "windows"

        self.settings.update({"cl_options": cl_options})
        self.settings.update(self.config.get_db_parameters())
        self.settings.update(self.config.get_import_parameters())
        # Default-path resolution may inspect fallback locations when a saved
        # room path is stale. Keep profile loading passive; import entry points
        # resolve paths only when the user actually opens/starts that workflow.

        # Set up SQL and connect to the database
        self.sql = SQL.Sql(db_server=self.settings["db-server"])
        err_msg = None

        # Reuse the live connection when the reloaded config still names the
        # same database: the menus call load_profile() on nearly every dialog,
        # and reconnecting each time cost a round trip on the GUI thread and
        # dropped the database read caches for no gain.
        reused_connection = self.db is not None and self.db.rebind_config(self.config)
        if reused_connection:
            self.db.sql = self.sql
            self._db_connect_error = None
            log.debug("Configuration reloaded; keeping the existing database connection")
        else:
            # Disconnect from the database if already connected
            if self.db is not None and self.db.is_connected():
                self.db.disconnect()

            try:
                self.db = Database.Database(self.config, sql=self.sql)
                if self.db.get_backend_name() == "SQLite":
                    # Inform SQLite users where the database file is located
                    log.info(f"Connected to SQLite: {self.db.db_path}")
            except Exceptions.FpdbMySQLAccessDenied:
                err_msg = "MySQL Server reports: Access denied. Are your permissions set correctly?"
            except Exceptions.FpdbMySQLNoDatabase:
                err_msg = (
                    "MySQL client reports: 2002 or 2003 error."
                    " Unable to connect - Please check that the MySQL service has been started."
                )
            except Exceptions.FpdbPostgresqlAccessDenied:
                err_msg = "PostgreSQL Server reports: Access denied. Are your permissions set correctly?"
            except Exceptions.FpdbPostgresqlNoDatabase:
                err_msg = (
                    "PostgreSQL client reports: Unable to connect - "
                    "Please check that the PostgreSQL service has been started."
                )
            except Exceptions.FpdbError as e:
                # Any other connection failure (e.g. host cannot be resolved). Catch
                # it here so a bad database config does not crash fpdb at startup.
                err_msg = str(e)
            self._db_connect_error = err_msg
            if err_msg is not None:
                self.db = None
                # During startup recovery (_ensure_database_or_prompt) a single
                # recovery dialog is shown instead of this warning; warn directly
                # otherwise (e.g. reloads triggered from the menus).
                if not getattr(self, "_suppress_db_warning", False):
                    self.warning_box(err_msg)
            if self.db is not None and not self.db.is_connected():
                self.db = None

        # Check for database version issues
        if self.db is not None and self.db.wrongDbVersion:
            diaDbVersionWarning = QMessageBox(
                QMessageBox.Warning,
                "Strong Warning - Invalid database version",
                "An invalid DB version or missing tables have been detected.",
                QMessageBox.Ok,
                self,
            )
            diaDbVersionWarning.setInformativeText(
                "Recreating tables deletes ALL imported hands and statistics; you will need to reimport "
                "your original histories. No automatic schema upgrade is available for this database. "
                "Back up your database and keep your hand histories before recreating tables. "
                "You can export a diagnostic text dump first; it is not a restorable database backup.",
            )
            export = diaDbVersionWarning.addButton("Export text dump…", QMessageBox.ActionRole)
            diaDbVersionWarning.exec()
            if diaDbVersionWarning.clickedButton() is export:
                from PySide6.QtWidgets import QFileDialog

                path, _filter = QFileDialog.getSaveFileName(self, "Export database", "database-dump.txt")
                if path:
                    try:
                        result = self.db.dumpDatabase()
                        with open(path, "w", encoding="utf-8") as stream:
                            stream.write(result)
                    except Exception as exc:
                        self.warning_box(f"Database export failed. Keep the original database: {exc}")

        # Update the status bar with the database connection status
        if self.db is not None and self.db.is_connected():
            self.statusBar().showMessage(
                f"Status: Connected to {self.db.get_backend_name()}"
                f" database named {self.db.database} on host {self.db.host}",
            )
            # Rollback to make sure any locks are cleared
            self.db.rollback()

        # Validate the configuration if the database version is up-to-date
        if hasattr(self.db, "wrongDbVersion") and not self.db.wrongDbVersion:
            self.validate_config()

    def _ensure_database_or_prompt(self) -> None:
        """If the startup database connection failed, let the user fix it or quit.

        Instead of crashing (or silently running with no database), offer to open
        the Databases settings so the connection or the selected database can be
        corrected, then retry — looping until fpdb connects or the user quits.
        """
        while self.db is None:
            detail = getattr(self, "_db_connect_error", None) or "The database could not be opened."
            choice = QMessageBox.critical(
                self,
                "Database connection failed",
                f"fpdb could not connect to the configured database:\n\n{detail}\n\n"
                "Open the database settings to fix the connection or select a "
                "different database, then fpdb will retry.",
                QMessageBox.StandardButton.Open | QMessageBox.StandardButton.Close,
                QMessageBox.StandardButton.Open,
            )
            if choice != QMessageBox.StandardButton.Open:
                log.error("Startup aborted: no usable database connection.")
                sys.exit(1)
            # Open the panel with the already-loaded config: reloading here would
            # re-attempt the failing/slow connection before showing the settings.
            self.dia_database_config(None, None, reload_config=False)
            self.load_profile(create_db=True)

    def obtain_global_lock(self, source):
        ret = self.lock.acquire(source=source)  # will return false if lock is already held
        if ret:
            log.info(f"Global lock taken by {source}")
            self.lockTakenBy = source
        else:
            log.info(f"Failed to get global lock, it is currently held by {source}")
        return ret
        # need to release it later:
        # self.lock.release()

    def cleanup(self) -> None:
        """Perform cleanup tasks (db disconnect, etc.) on application exit."""
        if self.quitting:
            return

        log.info("Performing application cleanup...")
        self.quitting = True

        if self.db is not None:
            if self.db.backend == self.db.MYSQL_INNODB:
                try:
                    import _mysql_exceptions

                    if self.db is not None and self.db.is_connected():
                        self.db.disconnect()
                except _mysql_exceptions.OperationalError:  # oh, damn, we're already disconnected
                    pass
            elif self.db is not None and self.db.is_connected():
                self.db.disconnect()
        else:
            pass
        # self.statusIcon.set_visible(False)

    def quit(self, widget=None, data=None) -> None:
        """Quit the application."""
        if self.check_unsaved_config():
            QCoreApplication.quit()

    def closeEvent(self, event) -> None:
        """Handle window close event."""
        if self.check_unsaved_config():
            event.accept()
        else:
            event.ignore()

    def check_unsaved_config(self) -> bool:
        """Check for unsaved configuration changes.

        Returns:
            bool: True if it's safe to proceed (no changes, saved, or discarded).
                  False if the user cancelled.

        """
        # Create a local ConfigurationManager instance to check for changes
        config_manager = ConfigurationManager()

        # If not initialized, try to initialize it
        if not config_manager.initialized and hasattr(self, "config") and self.config.file:
            config_manager.initialize(self.config.file)
            # If we just initialized it, we might need to capture state,
            # but usually it captures state on initialize.
            # However, if we want to check for changes against *current* in-memory config vs saved,
            # we rely on check_pending_changes which compares current config object with last saved state.
            # If ConfigManager wasn't initialized until now, it might not have the "original" state correctly
            # captured if the config object has already been modified.
            # But normally ConfigManager is initialized early in __init__ or load_profile.

        if config_manager.initialized:
            pending_changes = config_manager.check_pending_changes(self.config)

            if pending_changes:
                # Changes detected, prompt user
                msg_box = QMessageBox(self)
                msg_box.setWindowTitle(_("Unsaved Changes"))
                msg_box.setText(_("You have unsaved configuration changes."))
                msg_box.setInformativeText("Do you want to save your changes before quitting?")
                msg_box.setStandardButtons(QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
                msg_box.setDefaultButton(QMessageBox.Save)

                ret = msg_box.exec()

                if ret == QMessageBox.Save:
                    # Save changes
                    log.info("User chose to save pending changes on exit")
                    self.config.save()
                    return True
                if ret == QMessageBox.Discard:
                    # Discard changes (do nothing, just quit)
                    log.info("User chose to discard pending changes on exit")
                    return True
                if ret == QMessageBox.Cancel:
                    # Cancel quit
                    log.info("User cancelled exit due to pending changes")
                    return False

        return True

    def release_global_lock(self) -> None:
        self.lock.release()
        self.lockTakenBy = None
        log.info("Global lock released.")

    def refresh_after_import(self, *, data_changed: bool = True) -> None:
        """Rebuild open filters and invalidate the loaded tabs after an import.

        Each stats tab builds its Filters panel once from the database state at
        creation time, so newly imported games/limits/currencies/tournament types
        stay invisible until the tab is reopened. Called by the import widgets
        when an import finishes. A tab with ``mark_stale`` -- the Hand Viewer,
        and the graph, session and tournament-stats tabs (#943) -- is marked
        stale: the visible one refreshes immediately, a background one the next
        time its tab is activated.
        """
        for thread in self.threads:
            filters = getattr(thread, "filters", None)
            if filters is not None and hasattr(filters, "rebuild"):
                try:
                    filters.rebuild()
                except Exception:
                    log.exception(
                        "Failed to refresh filters for %s",
                        thread.__class__.__name__,
                    )
            if data_changed and hasattr(thread, "mark_stale"):
                thread.mark_stale()
                if self.nb.currentWidget() is thread:
                    thread.refresh_if_stale()

    def _tab_activated(self, index: int) -> None:
        """Load a tab that becomes visible stale: never loaded yet (#943), or after an import."""
        self._sync_navigation(index)
        if index < 0:
            return
        tab = self.nb.widget(index)
        refresh = getattr(tab, "refresh_if_stale", None)
        if callable(refresh):
            refresh()

    def _sync_navigation(self, index: int) -> None:
        host = getattr(self, "navigation_host", None)
        if host is None:
            return
        from fpdb_3_legacy.nav_sidebar import entry_for_tab

        name = self.nb.tabText(index) if index >= 0 else ""
        host.sidebar.set_current(entry_for_tab(name))

    def open_navigation_palette(self, _checked=False) -> None:
        from fpdb_3_legacy.navigation_palette import show_navigation_palette

        show_navigation_palette(self)

    def _open_navigation_entry(self, entry, *, allow_autostart=True) -> None:
        """Reuse an open screen so its filters and selection remain intact."""
        from fpdb_3_legacy.i18n import gettext

        for index in range(self.nb.count()):
            if self.nb.tabText(index) in (entry.tab, gettext(entry.tab)):
                self.nb.setCurrentIndex(index)
                return
        handler = getattr(self, entry.handler, None)
        if callable(handler):
            if entry.handler == "tab_auto_import":
                handler(None, None, allow_autostart=allow_autostart)
            else:
                handler(None, None)

    def _navigation_menus(self) -> None:
        """Expose the same native menus from the sidebar."""
        menu = QMenu(self)
        for action in self.menuBar().actions():
            menu.addAction(action)
        button = self.navigation_host.sidebar.menu_button
        menu.exec(button.mapToGlobal(button.rect().bottomLeft()))
        menu.deleteLater()

    def choose_navigation_layout(self, _checked=False) -> None:
        """Offer a non-modal layout choice without rebuilding any open report."""
        from fpdb_3_legacy.nav_sidebar import LayoutChooser

        if getattr(self, "_layout_chooser", None) is not None:
            self._layout_chooser.raise_()
            return
        dialog = LayoutChooser(self.config.get_navigation_layout(), self)
        self._layout_chooser = dialog

        def accepted():
            choice = dialog.layout_choice()
            if choice != self.config.get_navigation_layout():
                self.config.set_navigation_layout(choice)
                self.navigation_host.set_modern(choice == "sidebar")
                from fpdb_3_legacy.quick_filter_bar import QuickFilterBar

                for bar in self.nb.findChildren(QuickFilterBar):
                    bar.set_modern(choice == "sidebar")
                self._sync_navigation(self.nb.currentIndex())

        def finished(_result):
            self._layout_chooser = None
            dialog.deleteLater()

        dialog.accepted.connect(accepted)
        dialog.finished.connect(finished)
        dialog.show()

    def tab_auto_import(self, widget, data=None, *, allow_autostart=True) -> None:
        """Opens the auto import tab."""
        autostart = options.autoimport and allow_autostart
        if allow_autostart:
            options.autoimport = False  # The command-line request is one-shot.
        new_aimp_thread = self.open_tab(
            "HUD",
            lambda: GuiAutoImport.GuiAutoImport(self.settings, self.config, self.sql, self),
            allow_multiple=False,
        )
        if autostart:
            if new_aimp_thread is None:
                new_aimp_thread = self.nb.widget(self.nb_tab_names.index("HUD"))
            # Use the same signal as a manual start. Setting the desired state
            # also leaves an already running importer alone.
            new_aimp_thread.startButton.setChecked(True)

    def tab_bulk_import(self, widget, data=None) -> None:
        """Opens a tab for bulk importing."""
        # Bulk Import still gets its detected/custom default, but resolving it
        # here avoids probing protected folders during ordinary application
        # startup and profile refreshes.
        self.settings.update(self.config.get_default_paths())
        self.open_tab(
            "Bulk Import",
            lambda: GuiBulkImport.GuiBulkImport(self.settings, self.config, self.sql, self),
        )

    def dia_tracker_migration(self, widget=None, data=None) -> None:
        """Import ▸ From Another Tracker: bring PT4 / HM3 hands over (#612)."""
        from fpdb_3_legacy.GuiTrackerMigration import GuiTrackerMigration

        self.load_profile()
        wizard = GuiTrackerMigration(self.settings, self.config, self.sql, self)
        wizard.exec()

    def dia_tracker_notes(self, widget=None, data=None) -> None:
        """Import ▸ PokerTracker 4 Notes: add PT4 player notes to fpdb's (#618)."""
        from fpdb_3_legacy.tracker_notes_dialog import GuiTrackerNotes

        GuiTrackerNotes(self.config, self.sql, self).exec()

    def tab_auto_notes_workbench(self, widget, data=None) -> None:
        """Open the automatic notes workbench tab."""
        self.open_tab("Auto Notes", lambda: GuiAutoNotesWorkbench.GuiAutoNotesWorkbench(self.config, self))

    # def tab_tourney_import(self, widget, data=None):
    #     """opens a tab for bulk importing tournament summaries"""
    #     new_import_thread = GuiTourneyImport.GuiTourneyImport(self.settings, self.config, self.sql, self.window)
    #     self.threads.append(new_import_thread)
    #     bulk_tab = new_import_thread.get_vbox()
    #     self.add_and_display_tab(bulk_tab, "Tournament Results Import")

    # end def tab_import_imap_summaries

    def tab_ring_player_stats(self, widget, data=None) -> None:
        # Imported lazily by open_tab, which times it separately: the package
        # pulls in the whole ring-stats view tree, and most sessions never open
        # this tab. The cost used to be described as a Matplotlib font scan,
        # which stopped being true with the move to PyQtGraph (#228) and sent a
        # later performance analysis (#249) after a cost that no longer exists.
        self.open_tab(
            "Ring Player Stats",
            lambda module: module.GuiRingPlayerStats(self.config, self.sql, self),
            module="fpdb_3_legacy.GuiRingPlayerStats",
        )

    def tab_research_browser(self, widget, data=None) -> None:
        # Lazily imported like the other tabs: the browser pulls the analytics
        # engine and its view tree, and most sessions never open this tab.
        self.open_tab(
            "Research Browser",
            lambda module: module.GuiResearchBrowser(self.config, self.sql, self),
            module="fpdb_3_legacy.GuiResearchBrowser",
        )

    def tab_study_explorer(self, widget, data=None) -> None:
        """Open the spot-first Study Explorer (#360)."""

        def build_explorer(module):
            explorer = module.GuiStudyExplorer(self.config, self.sql, self, db=self.db)
            explorer.study_opened.connect(
                lambda selection: self._open_study_dashboard(selection, explorer.opened_panel_id()),
            )
            explorer.differences_requested.connect(self._open_study_differences)
            explorer.longitudinal_requested.connect(self._open_longitudinal_study)
            return explorer

        self.open_tab(
            "Study Explorer",
            build_explorer,
            module="fpdb_3_legacy.GuiStudyExplorer",
        )

    def _open_study_dashboard(self, selection, panel_id=None) -> None:
        """Open the synchronized dashboard for a Study Explorer selection (#361)."""
        self.open_tab(
            f"Study · {selection.study.title}",
            lambda module: module.GuiStudyDashboard(
                self.config,
                self.sql,
                self,
                selection=selection,
                initial_panel_id=panel_id,
            ),
            module="fpdb_3_legacy.GuiStudyDashboard",
        )

    def _open_longitudinal_study(self) -> None:
        """Open the longitudinal study panel (#1062, UI tranche)."""
        self.open_tab(
            "Longitudinal Study",
            lambda module: module.GuiLongitudinalStudy(self.config, self.sql, self),
            module="fpdb_3_legacy.GuiLongitudinalStudy",
        )

    def _open_study_differences(self) -> None:
        """Open the curated Hero-versus-Field discovery page (#365)."""

        def build_differences(module):
            differences = module.GuiStudyDifferences(self.config, self.sql, self)
            differences.study_requested.connect(self._open_difference_study)
            return differences

        self.open_tab(
            "Biggest Differences vs Field",
            build_differences,
            module="fpdb_3_legacy.GuiStudyDifferences",
        )

    def _open_difference_study(self, detail) -> None:
        """Open the study and preserve the clicked difference context (#365)."""

        def build_dashboard(module):
            from fpdb_3_legacy.research_study_dashboard import StudyDashboardModel

            model = StudyDashboardModel(detail.selection)
            model.set_active_panel(detail.panel_id)
            for name, value in detail.cross_filters.items():
                try:
                    model.add_cross_filter(name, value)
                except ValueError:
                    # A dimension can be descriptive without being a legal
                    # query filter; the study itself remains a valid target.
                    continue
            model.set_focus_filters(detail.focus_filters)
            return module.GuiStudyDashboard(self.config, self.sql, self, model=model)

        self.open_tab(
            f"Study · {detail.row.spot}",
            build_dashboard,
            module="fpdb_3_legacy.GuiStudyDashboard",
        )

    def tab_opponents_report(self, widget, data=None) -> None:
        self.open_tab("Opponents Report", lambda: GuiOpponentsReport.GuiOpponentsReport(self.config, self.sql, self))

    def tab_tourney_player_stats(self, widget, data=None) -> None:
        self.open_tab(
            "Tourney Stats",
            lambda: GuiTourneyPlayerStats.GuiTourneyPlayerStats(self.config, self.db, self.sql, self),
        )

    def tab_tourney_viewer_stats(self, widget, data=None) -> None:
        self.open_tab(
            _("Tourney Viewer"),
            lambda: GuiTourHandViewer.TourHandViewer(self.config, self.sql, self),
        )

    # def tab_positional_stats(self, widget, data=None):
    #     new_ps_thread = GuiPositionalStats.GuiPositionalStats(self.config, self.sql)
    #     self.threads.append(new_ps_thread)
    #     ps_tab = new_ps_thread.get_vbox()
    #     self.add_and_display_tab(ps_tab, "Positional Stats")

    def tab_session_stats(self, widget, data=None) -> None:
        def build(module):
            colors = self.get_theme_colors()
            return module.GuiSessionViewer(self.config, self.sql, self, self, colors=colors)

        self.open_tab("Session Stats", build, module="fpdb_3_legacy.GuiSessionViewer")

    def tab_results_viewer(self, widget, data=None) -> None:
        """Opens the Results calendar (#827)."""

        def build(module):
            colors = self.get_theme_colors()
            return module.ResultsCalendar(self.config, self.sql, self, colors=colors)

        self.open_tab("Results Calendar", build, module="fpdb_3_legacy.results_calendar")

    def tab_hand_viewer(self, widget, data=None) -> None:
        self.open_tab("Hand Viewer", lambda: GuiHandViewer.GuiHandViewer(self.config, self.sql, self))

    def tab_version_info(self, widget=None, data=None) -> None:
        """Displays the Version / About tab (issue #226).

        Imported lazily like the other tabs so startup does not pay for a view
        most sessions never open. ``allow_multiple=False``: the tab is a static
        snapshot of the running build, so a second copy would only duplicate the
        first.
        """

        def build(module):
            return module.GuiVersionInfo(
                config=self.config,
                db=getattr(self, "db", None),
                version=VERSION,
                parent=self,
            )

        self.open_tab("Version", build, allow_multiple=False, module="fpdb_3_legacy.GuiVersionInfo")

    def _update_checker(self):
        """The window's one update checker (#445), created on first use."""
        checker = getattr(self, "_update_checker_instance", None)
        if checker is None:
            from fpdb_3_legacy.update_notice import UpdateChecker

            checker = UpdateChecker(self)
            checker.finished.connect(self._on_update_check_finished)
            self._update_checker_instance = checker
        return checker

    def _start_update_check(self, *, manual: bool) -> None:
        # The declared version, not git describe: a checkout's "3.9.1-12-gabc" is no release number.
        self._update_checker().start(
            PACKAGE_VERSION,
            version_info.detect_packaging(),
            include_prereleases=self.config.get_update_prereleases(),
            manual=manual,
        )

    def _startup_update_check(self) -> None:
        """Look for a newer release once a day, after asking the first time (#445)."""
        from pathlib import Path

        from fpdb_3_legacy import update_check

        try:
            enabled = self.config.get_check_for_updates()
            if enabled is None:
                if not self.visible:
                    return  # nobody to ask; the next visible start will
                from fpdb_3_legacy.update_notice import ask_to_check_for_updates

                enabled = ask_to_check_for_updates(self)
                self.config.set_check_for_updates(enabled)
            if not enabled:
                return
            state_file = Path(self.config.file).parent / "update_check.json"
            if not update_check.check_due(state_file):
                return
            update_check.record_check(state_file)
            self._start_update_check(manual=False)
        except Exception:
            # Never let the update check get in the way of starting fpdb.
            log.exception("Update check could not start")

    def check_for_updates(self, widget=None, data=None) -> None:
        """Help > Check for updates: ask GitHub now, whatever the setting (#445)."""
        self.statusBar().showMessage(_("Checking for updates…"), 3000)
        self._start_update_check(manual=True)

    def _on_update_check_finished(self, reached: bool, release, manual: bool) -> None:
        from fpdb_3_legacy.update_notice import present_result

        present_result(self, reached, release, manual, PACKAGE_VERSION)

    def _sqlite_database_path(self) -> str | None:
        """The file of the connected SQLite database; None for another backend or no database."""
        if self.db is None or self.db.get_backend_name() != "SQLite":
            return None
        path = self.db.db_path
        return path if path and path != ":memory:" else None

    def _backup_runner(self):
        """The window's one backup runner (#969), created on first use."""
        runner = getattr(self, "_backup_runner_instance", None)
        if runner is None:
            from fpdb_3_legacy.backup_runner import BackupRunner

            runner = BackupRunner(self)
            runner.finished.connect(self._on_backup_finished)
            self._backup_runner_instance = runner
        return runner

    def _start_backup(self, db_path: str, *, manual: bool) -> bool:
        from fpdb_3_legacy.auto_backup import backup_folder

        folder = backup_folder(db_path, self.config.get_backup_dir())
        return self._backup_runner().start(db_path, folder, self.config.get_backup_keep(), manual=manual)

    def _schedule_auto_backup(self) -> None:
        """Look for a due backup shortly after startup, then every hour fpdb stays open."""
        from PySide6.QtCore import QTimer

        QTimer.singleShot(60_000, self._auto_backup_tick)
        self._auto_backup_timer = QTimer(self)
        self._auto_backup_timer.timeout.connect(self._auto_backup_tick)
        self._auto_backup_timer.start(3_600_000)

    def _auto_backup_tick(self) -> None:
        try:
            path = self._sqlite_database_path()
            if path is not None and not self.db.wrongDbVersion and self.config.get_auto_backup():
                self._start_backup(path, manual=False)
        except Exception:
            # A backup that cannot start must not disturb the session; the log says why.
            log.exception("Automatic database backup could not start")

    def back_up_database(self, widget=None, data=None) -> None:
        """Database > Back Up Database Now (#969)."""
        path = self._sqlite_database_path()
        if path is None:
            self.info_box(_("Database backup"), _("This backup is for SQLite databases."))
            return
        if self._start_backup(path, manual=True):
            self.statusBar().showMessage(_("Backing up the database…"))
        else:
            self.info_box(_("Database backup"), _("A backup is already running."))

    def toggle_auto_backup(self, checked: bool) -> None:
        """Database > Automatic Daily Backup (#969)."""
        try:
            self.config.set_auto_backup(checked)
        except Exception as exc:  # noqa: BLE001 - report a failed save to the user
            log.exception("Could not save the automatic backup setting")
            message = _("Could not save the backup setting:")
            self.warning_box(f"{message}\n{exc}")
            self._sync_auto_backup_action()
            return
        if checked:
            self._auto_backup_tick()

    def _sync_auto_backup_action(self) -> None:
        """Make the menu tick match the configuration, without saving it again."""
        action = getattr(self, "auto_backup_action", None)
        config = getattr(self, "config", None)
        if action is None or config is None:
            return
        action.blockSignals(True)
        action.setChecked(config.get_auto_backup())
        action.blockSignals(False)

    def _on_backup_finished(self, result, error: str, manual: bool) -> None:
        if error:
            self.statusBar().showMessage(_("Database backup failed"))
            # An automatic one runs every hour until it works: say it once, then leave it to the log.
            if not manual and getattr(self, "_backup_failure_shown", False):
                return
            self._backup_failure_shown = True
            message = _("The database could not be backed up. Earlier backups are unchanged.")
            box = QMessageBox(
                QMessageBox.Warning,
                _("Database backup failed"),
                f"{message}\n\n{error}",
                QMessageBox.Ok,
                self,
            )
            box.setAttribute(Qt.WA_DeleteOnClose)
            box.setWindowModality(Qt.NonModal)  # it must not take the window away mid-session
            box.show()  # not exec(): nothing should wait on this, an import least of all
            return
        if result is None:
            return
        self._backup_failure_shown = False
        backed_up = _("Database backed up to")
        self.statusBar().showMessage(f"{backed_up} {result.path}", 10000)
        if manual:
            self.info_box(_("Database backup"), [_("Backup made and checked:"), str(result.path)])

    def tab_main_help(self, widget, data=None) -> None:
        """Displays a tab with the main fpdb help screen.

        This is the landing tab at startup, so it names the running build: it
        used to greet the user without ever saying which version had been
        launched (issue #226). The details themselves live in the Version tab.
        """
        mh_tab = QLabel(
            (
                f"""
                        Welcome to Fpdb {VERSION}!

                        Open Help > Version for the full version, packaging and environment report.

                        Before using the HUD at a table, read Help > What fpdb does while you play:
                        fpdb never recommends an action or acts in a poker client, and your room's terms prevail.

                        This program is currently in an alpha-state, so our database format is still sometimes changed.
                        You should therefore always keep your hand history files so that you can re-import
                        after an update, if necessary.

                        all configuration now happens in HUD_config.xml.

                        This program is free/libre open source software licensed partially under the AGPL3,
                        and partially under GPL2 or later.
                        The Windows installer package includes code licensed under the MIT license.
                        You can find the full license texts in agpl-3.0.txt, gpl-2.0.txt, gpl-3.0.txt
                        and mit.txt in the fpdb installation directory."""
            ),
        )
        self.open_tab(_("Help"), lambda: mh_tab)

    def get_theme_colors(self):
        """Returns a dictionary containing the theme colors used in the application.

        The dictionary contains the following keys:
        - "background": the name of the color used for the background.
        - "foreground": the name of the color used for the foreground.
        - "grid": the name of the color used for the grid.
        - "line_showdown": the name of the color used for the showdown line.
        - "line_nonshowdown": the name of the color used for the non-showdown line.
        - "line_ev": the name of the color used for the event line.
        - "line_hands": the name of the color used for the hands line.

        Returns:
            dict: A dictionary containing the theme colors.

        """
        from fpdb_3_legacy.ThemeManager import ThemeManager

        return ThemeManager().get_theme_colors()

    def tab_chip_flows(self, widget, data=None) -> None:
        """Open the read-only post-session chip-flow report."""
        self.open_tab(
            "Chip flows",
            lambda module: module.GuiChipFlows(self.config, self.sql, self),
            module="fpdb_3_legacy.GuiChipFlows",
        )

    def tabGraphViewer(self, widget, data=None) -> None:
        """Opens a graph viewer tab."""

        def build(module):
            colors = self.get_theme_colors()
            return module.GuiGraphViewer(self.sql, self.config, self, colors=colors)

        self.open_tab("Graphs", build, module="fpdb_3_legacy.GuiGraphViewer")

    def tabTourneyGraphViewer(self, widget, data=None) -> None:
        """Opens a graph viewer tab."""

        def build(module):
            colors = self.get_theme_colors()
            return module.GuiTourneyGraphViewer(self.sql, self.config, self, colors=colors)

        self.open_tab("Tourney Graphs", build, module="fpdb_3_legacy.GuiTourneyGraphViewer")

    def tabStatsInfo(self, widget, data=None) -> None:
        """Opens a statistics guide tab."""

        self.open_tab(
            "Stats Guide",
            lambda module: module.GuiStatsInfo(self.config, self),
            module="fpdb_3_legacy.GuiStatsInfo",
        )

    # def tabStove(self, widget, data=None):
    #     """opens a tab for poker stove"""
    #     thread = GuiStove.GuiStove(self.config, self)
    #     self.threads.append(thread)
    #     # tab = thread.get_vbox()
    #     self.add_and_display_tab(thread, "Stove")

    def validate_config(self) -> None:
        # check if sites in config file are in DB
        for site in self.config.supported_sites:  # get site names from config file
            try:
                self.config.get_site_id(site)  # and check against list from db
            except KeyError:
                log.warning(f"site {site} missing from db")
                dia = QMessageBox()
                dia.setIcon(QMessageBox.Warning)
                dia.setWindowTitle(_("Unknown Site"))
                dia.setText(f"Warning: Unable to find site '{site}' in database")
                dia.setInformativeText(
                    "This site is configured but not found in the database. You may need to recreate the database tables.",
                )
                dia.setStandardButtons(QMessageBox.Ok)
                dia.exec()

    def info_box(self, str1, str2):
        diapath = QMessageBox(self)
        diapath.setWindowTitle(str1)
        if isinstance(str2, (list, tuple)):
            str2 = "\n".join(str(item) for item in str2)
        diapath.setText(str(str2))
        return diapath.exec()

    def warning_box(self, string, diatitle="FPDB WARNING"):
        return QMessageBox(QMessageBox.Warning, diatitle, string).exec()

    def change_theme(self, theme, checked=False) -> None:
        try:
            from fpdb_3_legacy.ThemeManager import ThemeManager

            # Use ThemeManager to handle theme change and persistence
            theme_manager = ThemeManager()
            if theme_manager.initialized:
                # Use ThemeManager for persistent theme changes (apply_to_ui=False to avoid recursion)
                success = theme_manager.set_qt_material_theme(theme, save=True, apply_to_ui=False)
                if success:
                    # Let ThemeManager handle the application of the theme (built-in or custom)
                    theme_manager._apply_theme_to_application(theme)
                    theme_manager.apply_legacy_polish()
                else:
                    log.warning(f"ThemeManager failed to set theme {theme}")
            else:
                # Fallback to direct application if ThemeManager not initialized:
                # through ThemeManager still, which finds a shipped or custom
                # theme's file, where qt_material knows only its own (#950).
                log.warning("ThemeManager not initialized, applying theme directly without persistence")
                theme_manager._apply_theme_to_application(theme)

            self.update_title_bar_theme()
            self.repaint()
        except ImportError:
            log.warning("qt_material not available, cannot change theme")
        except Exception as e:
            log.exception(f"Error changing theme: {e}")

    def update_title_bar_theme(self) -> None:
        # Apply the stylesheet to the custom title bar, which Windows does without (#1378)
        host = getattr(self, "navigation_host", None)
        if host is not None:
            host.sidebar.refresh_theme()
        if self.custom_title_bar is not None:
            self.custom_title_bar.update_theme()

    def close_tab(self, index) -> None:
        item = self.nb.widget(index)
        self.nb.removeTab(index)
        self.nb_tab_names.pop(index)

        with contextlib.suppress(ValueError):
            self.threads.remove(item)

        if item is not None:
            # Stop any QThreads before destruction: a widget removed from a
            # QTabWidget does not receive closeEvent, so DbWorker threads (ring
            # stats) would otherwise keep running as zombies.
            shutdown = getattr(item, "shutdown_workers", None)
            if callable(shutdown):
                shutdown()
            # Only tabs that created their own connection implement this hook.
            # GuiTourneyPlayerStats shares the main window's connection.
            close_database = getattr(item, "close_owned_database", None)
            if callable(close_database):
                close_database()
            item.deleteLater()

    def __init__(self) -> None:
        super().__init__()
        window_frame.apply_frame(self)
        cards = os.path.join(Configuration.GRAPHICS_PATH, "tribal.jpg")
        if os.path.exists(cards):
            self.setWindowIcon(QIcon(cards))
        set_locale_translation()
        self.lock = interlocks.InterProcessLock(name="fpdb_global_lock")
        self.config = None
        self.db = None
        self.status_bar: Any = None
        self._layout_chooser = None
        self.quitting = False
        self.visible = False
        self.threads: list[Any] = []
        self.closeq: queue.Queue[Any] = queue.Queue(20)

        # Connect cleanup handler to application aboutToQuit signal
        app_instance = QCoreApplication.instance()
        if app_instance is not None:
            app_instance.aboutToQuit.connect(self.cleanup)
        # Register cleanup handler for other exit scenarios (abort/crash)
        atexit.register(self.cleanup)

        self.oldPos = self.pos()

        # Initialize the debug_logging_action to None; it will be set in createMenuBar
        self.debug_logging_action = None

        # Logger level is now controlled by Logger Dev Tool configuration
        # No need to override the level here as get_logger() handles this automatically

        self.display_config_created_dialogue = False
        self.display_site_preferences = False

        if options.xloc is not None or options.yloc is not None:
            if options.xloc is None:
                options.xloc = 0
            if options.yloc is None:
                options.yloc = 0
            self.move(options.xloc, options.yloc)

        self._apply_window_title()
        defx, defy = 1920, 1080
        sg = QApplication.primaryScreen().availableGeometry()
        defx = min(sg.width(), defx)
        defy = min(sg.height(), defy)
        self.resize(defx, defy)
        window_frame.open_inside_the_screen(self, placed=options.xloc is not None or options.yloc is not None)

        # Create central widget and layout
        self.central_widget = QWidget(self)
        self.central_layout = QVBoxLayout(self.central_widget)
        self.central_layout.setContentsMargins(0, 0, 0, 0)
        self.central_layout.setSpacing(0)

        self._add_title_and_menu_bars()

        self.nb: QTabWidget = QTabWidget()
        self.nb.setTabsClosable(True)
        self.nb.tabCloseRequested.connect(self.close_tab)
        self.nb.currentChanged.connect(self._tab_activated)
        from fpdb_3_legacy.nav_sidebar import NavigationHost

        self.navigation_host = NavigationHost(self.nb, self.central_widget)
        self.navigation_host.sidebar.entryRequested.connect(self._open_navigation_entry)
        self.navigation_host.sidebar.menuRequested.connect(self._navigation_menus)
        self.central_layout.addWidget(self.navigation_host)
        self.setCentralWidget(self.central_widget)

        self.createMenuBar()

        self.nb_tab_names: list[str] = []

        self.tab_main_help(None, None)

        if options.minimized:
            self.showMinimized()
        if options.hidden:
            self.hide()

        if not options.hidden:
            self.show()
            self.visible = True

        self._suppress_db_warning = True
        self.load_profile(create_db=True)
        self.navigation_host.set_modern(self.config.get_navigation_layout() == "sidebar")
        self._sync_navigation(self.nb.currentIndex())
        self._ensure_database_or_prompt()
        self._suppress_db_warning = False

        # Register GUI observer (ConfigurationManager already initialized dans load_profile)
        self._register_gui_observer()
        # A Cards and table change saved from a Replayer reaches this window's config too (#1820).
        from fpdb_3_legacy import appearance_bus

        appearance_bus.subscribe(self._appearance_changed)

        if not options.errorsToConsole:
            fileName = os.path.join(self.config.dir_log, "fpdb-errors.txt")
            try:
                errorFile = codecs.open(fileName, "w", "utf-8")
            except OSError as e:
                log.error(f"Cannot write {fileName}, error output stays on the console: {e}")
            else:
                log.info(
                    f"Note: error output is being diverted to {self.config.dir_log}. Any major error will be reported there _only_.",
                )
                sys.stderr = errorFile

        sys.stderr.write("fpdb starting ...")

        from fpdb_3_legacy.ConfigInitializer import ConfigInitializer
        from fpdb_3_legacy.first_run_setup import needs_setup, save_pending

        bootstrap = ConfigInitializer.get_config()
        new_setup = needs_setup(self.config, bootstrap)
        show_setup = not options.hidden and not options.minimized and not options.autoimport and (options.initialRun or new_setup)
        if new_setup and self.config.general.get("first_run_setup") is None:
            try:
                save_pending(self.config)
            except OSError:
                log.exception("Could not save pending first-run setup")
        if show_setup:
            QTimer.singleShot(0, self.show_first_run_setup)
        elif options.autoimport:
            self.tab_auto_import(None)

        # After the event loop starts, so the window is up before any first-run question.
        QTimer.singleShot(0, self._startup_update_check)
        # The menu was built before the configuration was read.
        self._sync_auto_backup_action()
        self._schedule_auto_backup()

    def _register_gui_observer(self) -> None:
        """Registers the GUI observer with the ConfigurationManager."""
        try:
            config_manager = ConfigurationManager()

            # Initialize ConfigurationManager if not already done
            if not config_manager.initialized:
                config_manager.initialize(self.config.file)
                # IMPORTANT: Synchronise config objects
                config_manager._config = self.config
                config_manager._capture_current_state()

            # Register GUI observer
            gui_observer = GuiConfigObserver(self)
            config_manager.register_observer(gui_observer)
            log.info("GUI observer registered with ConfigurationManager")

        except Exception as e:
            log.exception(f"Error while registering the GUI observer: {e}")


class CustomTitleBar(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("customTitleBar")
        self.setAutoFillBackground(True)
        self.main_window = parent

        self.title = QLabel(WINDOW_TITLE)
        self.title.setToolTip(BUILD.detail)
        self.title.setObjectName("customTitleBarLabel")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.btn_minimize = QPushButton("-")
        self.btn_maximize = QPushButton("+")
        self.btn_close = QPushButton("x")
        self.btn_minimize.setObjectName("titleBarButton")
        self.btn_maximize.setObjectName("titleBarButton")
        self.btn_close.setObjectName("titleBarButton")

        button_size = 20
        self.btn_minimize.setFixedSize(button_size, button_size)
        self.btn_maximize.setFixedSize(button_size, button_size)
        self.btn_close.setFixedSize(button_size, button_size)

        self.btn_minimize.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_maximize.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_close.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        self.btn_minimize.clicked.connect(parent.showMinimized)
        self.btn_maximize.clicked.connect(self.toggle_maximize_restore)
        self.btn_close.clicked.connect(parent.close)

        layout = QHBoxLayout()
        layout.addWidget(self.title)
        layout.addStretch()
        layout.addWidget(self.btn_minimize)
        layout.addWidget(self.btn_maximize)
        layout.addWidget(self.btn_close)
        self.setLayout(layout)

    def toggle_maximize_restore(self) -> None:
        # Ask the window: the system can maximize and restore it too, and a flag kept
        # here was wrong from then on, so the next click did nothing (#1378).
        if self.main_window.isMaximized():
            self.main_window.showNormal()
        else:
            self.main_window.showMaximized()

    def update_theme(self) -> None:
        app = QApplication.instance()
        if app:
            self.setStyleSheet(app.styleSheet())

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.main_window.oldPos = event.globalPos()

    def mouseMoveEvent(self, event) -> None:
        if event.buttons() == Qt.MouseButton.LeftButton:
            delta = QPoint(event.globalPos() - self.main_window.oldPos)
            self.main_window.move(self.main_window.x() + delta.x(), self.main_window.y() + delta.y())
            self.main_window.oldPos = event.globalPos()


def warn_if_app_translocated() -> bool:
    """Tell the user to install the app properly when macOS has quarantined it.

    A downloaded .app run from Downloads is started by macOS from a read-only,
    randomly named mount with a throwaway identity. Nothing works the way it
    is documented to: Accessibility and Automation grants do not stick, so the
    HUD reads no table windows, and the failure looks like a bug in fpdb
    rather than a place the app was left. There is no programmatic fix -- the
    user has to move it -- so this says so, once, at startup.

    Returns whether the warning was shown, so a test can check the decision
    without a dialog.
    """
    from fpdb_3_legacy.hud_diagnostics import bundle_path, is_app_translocated

    if sys.platform != "darwin" or not is_app_translocated():
        return False

    bundle = bundle_path() or sys.executable
    log.error("Refusing to pretend this works: fpdb is running translocated from %s", bundle)
    QMessageBox.warning(
        None,
        "Move FPDB to Applications",
        "macOS is running FPDB from a temporary, read-only copy (App Translocation), "
        "which happens when a downloaded app is launched from where it was unzipped.\n\n"
        "In this state macOS gives FPDB a throwaway identity, so the Accessibility and "
        "Automation permissions the HUD needs cannot be granted to it and table windows "
        "will not be detected.\n\n"
        "Quit FPDB, move FPDB.app into /Applications, and launch it from there.",
    )
    return True


if __name__ == "__main__":
    import time

    from fpdb_3_legacy.hud_diagnostics import MAIN_CRASH_LOG_NAME, ROLE_MAIN, enable_crash_log, log_process_identity

    # One banner per launch, before anything can fail: which build ran, from
    # where, as which process. The HUD child inherits this session id, so both
    # processes of one launch can be told apart from a previous run's.
    log_process_identity(log, ROLE_MAIN)

    # qt_material import moved to ThemeManager

    # IMPORTANT: Initialize configuration BEFORE creating the application
    # This ensures all required files (HUD_config.xml, directories) exist
    # before any component tries to use them - fixes issue #22
    try:
        from fpdb_3_legacy.ConfigInitializer import ConfigInitializer

        config = ConfigInitializer.initialize()
        if config:
            log.info("Configuration initialized successfully")
    except Exception as e:
        log.exception(f"Failed to initialize configuration: {e}")
        sys.exit(1)

    # Before QApplication, so a crash while Qt starts is recorded too.
    crash_log = enable_crash_log(config.dir_log, MAIN_CRASH_LOG_NAME)
    if crash_log is None:
        log.warning(f"Cannot write a crash log in {config.dir_log}: a crash will leave no lasting trace.")
    else:
        log.info(f"Crashes and uncaught exceptions will be recorded in {crash_log}.")

    try:
        app = QApplication([])
        # Before any worker thread starts: see main_thread_gc (#707).
        install_main_thread_gc(app)

        warn_if_app_translocated()

        # Initialize ThemeManager and apply saved theme
        from fpdb_3_legacy.ThemeManager import ThemeManager

        theme_manager = ThemeManager()
        theme_manager.initialize(config=config)
        saved_theme = theme_manager.get_qt_material_theme()
        # The application text size (#946), before the theme scales its stylesheet.
        theme_manager.apply_text_scale()

        # Apply theme using ThemeManager to handle both built-in and custom themes
        theme_manager._apply_theme_to_application(saved_theme)
        me = fpdb()

        # Register main window with theme manager for future theme changes
        theme_manager._main_window = me

        app.exec()
    finally:
        if profiler is not None:
            profiler.disable()
            s = io.StringIO()
            ps = pstats.Stats(profiler, stream=s).sort_stats("cumulative")
            ps.print_stats()

            # Use timestamp or process ID for unique filenames
            timestamp = time.strftime("%Y%m%d-%H%M%S")
            results_file = os.path.join(PROFILE_OUTPUT_DIR, f"fpdb_profile_results_{timestamp}.txt")
            profile_file = os.path.join(PROFILE_OUTPUT_DIR, f"fpdb_profile_{timestamp}.prof")

            with open(results_file, "w") as f:
                f.write(s.getvalue())

            profiler.dump_stats(profile_file)
            log.info(f"Profile written to {profile_file}")
