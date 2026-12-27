#!/usr/bin/env python
from __future__ import annotations

from fpdb_3_legacy.i18n import gettext as _

"""ModernSitePreferences.py.

Modern and responsive interface for site settings in fpdb.
"""

import os
from functools import partial
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QPainter
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy import DetectInstalledSites
from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("modern_site_preferences")


class ModernSiteCard(QFrame):
    """Modern widget to display a site's settings."""

    def __init__(self, site_name, site_config, site_id=None, parent=None) -> None:
        super().__init__(parent)
        self.site_name = site_name
        self.site_config = site_config
        self.site_id = site_id
        self.parent_dialog = parent

        self.setFrameStyle(QFrame.Shape.NoFrame)
        # Minimal style, will be applied later if needed
        self._style_applied = False

        self.setup_ui()

    def apply_styles(self) -> None:
        """Apply styles (called only when visible)."""
        if not self._style_applied:
            self.setStyleSheet(
                """
                ModernSiteCard {
                    border: 1px solid rgba(128, 128, 128, 0.3);
                    border-radius: 8px;
                    background-color: rgba(255, 255, 255, 0.05);
                    padding: 15px;
                    margin: 5px;
                }
                ModernSiteCard:hover {
                    border: 1px solid rgba(128, 128, 128, 0.5);
                    background-color: rgba(255, 255, 255, 0.08);
                }
            """,
            )
            self._style_applied = True

    def showEvent(self, event) -> None:
        """Called when the widget becomes visible."""
        super().showEvent(event)
        self.apply_styles()

    def setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # Header with site name and toggle
        header_layout = QHBoxLayout()

        # Icon and site name
        site_label = QLabel(f"<b>{self.site_name}</b>")
        site_label.setProperty("class", "h3")
        header_layout.addWidget(site_label)

        # Site ID badge
        if self.site_id:
            id_badge = QLabel(f"ID: {self.site_id}")
            id_badge.setProperty("class", "badge")
            header_layout.addWidget(id_badge)

        header_layout.addStretch()

        # Toggle switch to enable/disable
        self.enable_toggle = ModernToggleSwitch()
        self.enable_toggle.setChecked(getattr(self.site_config, "enabled", False))
        self.enable_toggle.toggled.connect(self.on_toggle_changed)
        header_layout.addWidget(self.enable_toggle)

        layout.addLayout(header_layout)

        # Main content (hidden if disabled)
        self.content_widget = QWidget()
        content_layout = QVBoxLayout(self.content_widget)
        content_layout.setContentsMargins(0, 0, 0, 0)

        # Screen name
        name_layout = QHBoxLayout()
        name_icon = QLabel(_("👤"))
        name_icon.setProperty("emoji", "true")
        name_layout.addWidget(name_icon)

        name_label = QLabel(_("Screen Name:"))
        name_label.setMinimumWidth(120)
        name_layout.addWidget(name_label)

        self.screen_name_input = QLineEdit()
        self.screen_name_input.setText(getattr(self.site_config, "screen_name", ""))
        self.screen_name_input.setPlaceholderText(_("Enter your username"))
        # Let qt_material handle the style
        self.screen_name_input.setProperty("class", "outlined")
        name_layout.addWidget(self.screen_name_input)

        content_layout.addLayout(name_layout)

        # Additional hero aliases (nickname changes / extra accounts on this room).
        alias_layout = QHBoxLayout()
        alias_icon = QLabel(_("🎭"))
        alias_icon.setProperty("emoji", "true")
        alias_layout.addWidget(alias_icon)

        alias_label = QLabel(_("Other Aliases:"))
        alias_label.setMinimumWidth(120)
        alias_layout.addWidget(alias_label)

        self.aliases_input = QLineEdit()
        # All aliases except the primary screen_name, comma separated.
        extra_aliases = [a for a in getattr(self.site_config, "hero_aliases", []) if a != getattr(self.site_config, "screen_name", "")]
        self.aliases_input.setText(", ".join(extra_aliases))
        self.aliases_input.setPlaceholderText(_("Old nicknames / extra accounts, comma separated"))
        self.aliases_input.setProperty("class", "outlined")
        alias_layout.addWidget(self.aliases_input)

        content_layout.addLayout(alias_layout)

        # Hand History Path
        hh_layout = QHBoxLayout()
        hh_icon = QLabel(_("📁"))
        hh_icon.setProperty("emoji", "true")
        hh_layout.addWidget(hh_icon)

        hh_label = QLabel(_("Hand History:"))
        hh_label.setMinimumWidth(120)
        hh_layout.addWidget(hh_label)

        self.hh_path_input = QLineEdit()
        self.hh_path_input.setText(getattr(self.site_config, "HH_path", ""))
        self.hh_path_input.setPlaceholderText(_("Path to hand history files"))
        # Let qt_material handle the style
        self.hh_path_input.setProperty("class", "outlined")
        hh_layout.addWidget(self.hh_path_input)

        self.hh_browse_btn = QPushButton(_("Browse"))
        # Style that adapts automatically to the theme
        self.hh_browse_btn.setStyleSheet("")  # Let qt_material handle the style
        self.hh_browse_btn.clicked.connect(partial(self.browse_clicked, self.hh_path_input))
        hh_layout.addWidget(self.hh_browse_btn)

        content_layout.addLayout(hh_layout)

        # Tournament Summary Path
        ts_layout = QHBoxLayout()
        ts_icon = QLabel(_("🏆"))
        ts_icon.setProperty("emoji", "true")
        ts_layout.addWidget(ts_icon)

        ts_label = QLabel(_("Tournament:"))
        ts_label.setMinimumWidth(120)
        ts_layout.addWidget(ts_label)

        self.ts_path_input = QLineEdit()
        self.ts_path_input.setText(getattr(self.site_config, "TS_path", ""))
        self.ts_path_input.setPlaceholderText(_("Path to tournament summaries"))
        # Let qt_material handle the style
        self.ts_path_input.setProperty("class", "outlined")
        ts_layout.addWidget(self.ts_path_input)

        self.ts_browse_btn = QPushButton(_("Browse"))
        # Style that adapts automatically to the theme
        self.ts_browse_btn.setStyleSheet("")  # Let qt_material manage the style
        self.ts_browse_btn.clicked.connect(partial(self.browse_clicked, self.ts_path_input))
        ts_layout.addWidget(self.ts_browse_btn)

        content_layout.addLayout(ts_layout)

        # Detect button (if supported)
        if self.is_site_detectable():
            detect_layout = QHBoxLayout()
            detect_layout.addStretch()

            self.detect_btn = QPushButton(_("🔍 Auto-Detect Paths"))
            # Use the primary style from qt_material
            self.detect_btn.setProperty("class", "primary")
            self.detect_btn.setStyleSheet("")  # Let qt_material manage the style
            self.detect_btn.clicked.connect(self.detect_clicked)
            detect_layout.addWidget(self.detect_btn)

            detect_layout.addStretch()
            content_layout.addLayout(detect_layout)

        layout.addWidget(self.content_widget)

        # Update content visibility
        self.update_content_visibility()

    def on_toggle_changed(self, checked) -> None:
        """Handle toggle state change."""
        self.update_content_visibility()
        # Auto-enable if typing in the screen name field
        if checked and self.screen_name_input.text() == "YOUR SCREEN NAME HERE":
            self.screen_name_input.clear()
            self.screen_name_input.setFocus()

        # Update the set of enabled sites in the parent dialog
        if hasattr(self.parent_dialog, "enabled_sites"):
            if checked:
                self.parent_dialog.enabled_sites.add(self.site_name)
            else:
                self.parent_dialog.enabled_sites.discard(self.site_name)
                # If the site is disabled and visible, hide it and update
                if self.site_name in self.parent_dialog.visible_cards:
                    self.parent_dialog.filter_sites()

    def update_content_visibility(self) -> None:
        """Show/hide content based on toggle state."""
        self.content_widget.setVisible(self.enable_toggle.isChecked())

    def browse_clicked(self, path_input) -> None:
        """Open folder selection dialog."""
        current_path = path_input.text()
        new_path = QFileDialog.getExistingDirectory(
            self,
            f"Select {self.site_name} folder",
            current_path if current_path else os.path.expanduser("~"),
        )
        if new_path:
            path_input.setText(new_path)
            # Auto-enable the site if a path is selected
            if not self.enable_toggle.isChecked():
                self.enable_toggle.setChecked(True)

    def is_site_detectable(self):
        """Check if the site is detectable.

        Answering this only needs the static list of networks that have a
        detector. Building a DetectInstalledSites to read that list re-parsed
        the whole configuration and swept the filesystem for all networks --
        roughly 1700 stat() calls -- once per site card, so opening this dialog
        did that work a dozen times over and threw every result away.
        """
        network_name = self.get_network_for_skin(self.site_name)
        return DetectInstalledSites.is_network_detectable(network_name)

    def get_network_for_skin(self, site_name):
        """Map a skin to its parent network for detection."""
        # Use the existing logic from fpdb.pyw
        if site_name.startswith("PokerStars"):
            return "PokerStars"
        if site_name == "PMU Poker":
            # PMU Poker standard (iPoker)
            return "iPoker"  # PMU Poker is on iPoker network
        if site_name == "PMU Poker (PartyPoker)":
            # PMU Poker on PartyPoker network (old version)
            return "PartyGaming"  # PMU Poker PartyPoker version uses PartyGaming detector
        if site_name in [
            "FDJ Poker",
            "Poker770",
            "NetBet Poker",
            "En ligne",
            "Bwin.fr Poker",
            "PartyPoker.fr",
            "Bet365.fr Poker",
            "ChampionPoker",
        ]:
            return "iPoker"
        if site_name in ["Americas Cardroom", "ACR Poker", "WinningPoker"]:
            return "ACR"
        if site_name in ["PartyPoker", "Party Poker", "Bwin Poker"]:
            return "PartyGaming"
        return site_name

    def detect_clicked(self) -> None:
        """Automatically detect paths."""
        detection_site = self.get_network_for_skin(self.site_name)
        # Scope the sweep to the network this card is about: the default "All"
        # probes every supported network, and "Detect all sites" calls this once
        # per card, which made detection quadratic in the number of sites shown.
        # The names typed in this card come first: macOS lets fpdb check a
        # hero folder inside another app's container but not list it.
        detector = DetectInstalledSites.DetectInstalledSites(
            sitename=detection_site, hero_names=self.typed_hero_names()
        )

        if detection_site == "PokerStars":
            all_variants = detector.get_all_pokerstars_variants()
            if all_variants:
                matching_variant = None
                for variant in all_variants:
                    variant_name = variant.get("variant", "PokerStars")
                    if variant_name.replace(".", "") == self.site_name.replace(".", ""):
                        matching_variant = variant
                        break

                if matching_variant:
                    self.apply_detection_results(matching_variant)
                    self.show_detection_success()
                    return
                if all_variants:
                    # Use the first found
                    self.apply_detection_results(all_variants[0])
                    self.show_detection_info(all_variants)
                    return

        elif detection_site == "iPoker":
            # Special handling for iPoker skins
            all_ipoker_skins = detector.get_all_ipoker_skins()
            if all_ipoker_skins:
                # Look for the specific skin we want
                matching_skin = None
                for skin_data in all_ipoker_skins:
                    skin_name = skin_data.get("skin", "")
                    if skin_name == self.site_name:
                        matching_skin = skin_data
                        break

                if matching_skin:
                    self.apply_detection_results(matching_skin)
                    if matching_skin.get("listing_denied"):
                        self.show_folder_access_needed(matching_skin["hhpath"])
                    else:
                        self.show_detection_success()
                    return
            protected_folder = detector.get_protected_ipoker_skins().get(self.site_name)
            if protected_folder:
                # This room is installed: another skin's paths would be wrong here.
                self.show_folder_access_needed(protected_folder)
                return
            if all_ipoker_skins:
                # No exact match, use the first detected iPoker skin
                self.apply_detection_results(all_ipoker_skins[0])
                self.show_detection_info_ipoker(all_ipoker_skins)
                return

        elif detection_site == "PartyGaming":
            # Special handling for PartyGaming skins (including PMU Poker PartyPoker)
            all_party_skins = detector.get_all_partypoker_skins()
            if all_party_skins:
                # Look for the specific skin we want
                matching_skin = None
                for skin_data in all_party_skins:
                    skin_name = skin_data.get("skin", "")
                    if skin_name == self.site_name or (
                        self.site_name == "PMU Poker (PartyPoker)" and skin_name == "PMU Poker (PartyPoker)"
                    ):
                        matching_skin = skin_data
                        break

                if matching_skin:
                    self.apply_detection_results(matching_skin)
                    self.show_detection_success()
                    return
                if all_party_skins:
                    # No exact match, use the first detected PartyGaming skin
                    self.apply_detection_results(all_party_skins[0])
                    self.show_detection_info_party(all_party_skins)
                    return

        # General case
        if detection_site in detector.sitestatusdict and detector.sitestatusdict[detection_site]["detected"]:
            self.apply_detection_results(detector.sitestatusdict[detection_site])
            self.show_detection_success()
        else:
            self.show_detection_failure()

    def apply_detection_results(self, detection_data) -> None:
        """Apply detection results."""
        # A folder that names no hero leaves the name the user typed: emptying
        # it saved the room with no hero, so no stat knew who they were (#854).
        if detection_data.get("heroname"):
            self.screen_name_input.setText(detection_data["heroname"])
        self.hh_path_input.setText(detection_data["hhpath"])

        # For tournament path: use tspath if provided, otherwise use hhpath
        # Many sites (like PokerStars, Winamax) use the same folder for both
        tspath = detection_data.get("tspath", "")
        if tspath:
            self.ts_path_input.setText(tspath)
        else:
            # If no separate tournament path, use the same as hand history path
            self.ts_path_input.setText(detection_data["hhpath"])

        # Auto-enable the site
        if not self.enable_toggle.isChecked():
            self.enable_toggle.setChecked(True)

    def show_detection_success(self) -> None:
        """Show a success message."""
        QToolTip.showText(
            self.detect_btn.mapToGlobal(self.detect_btn.rect().center()),
            "✅ Paths detected successfully!",
            self.detect_btn,
            self.detect_btn.rect(),
            2000,
        )

    def show_detection_info(self, variants) -> None:
        """Show information about detected variants."""
        variants_names = [v.get("variant", "PokerStars") for v in variants]
        QMessageBox.information(
            self,
            "PokerStars Detection",
            f"Detected variants: {', '.join(variants_names)}\nApplied configuration from the first variant found.",
        )

    def show_detection_failure(self) -> None:
        """Show a failure message."""
        QToolTip.showText(
            self.detect_btn.mapToGlobal(self.detect_btn.rect().center()),
            "❌ No installation detected",
            self.detect_btn,
            self.detect_btn.rect(),
            2000,
        )

    def show_detection_success_with_network(self, network) -> None:
        """Show a success message with network info."""
        QToolTip.showText(
            self.detect_btn.mapToGlobal(self.detect_btn.rect().center()),
            f"✅ Paths detected successfully!\nNetwork: {network}",
            self.detect_btn,
            self.detect_btn.rect(),
            3000,
        )

    def show_wrong_network_detected(self, found_network, expected_network) -> None:
        """Show a message when wrong network version is detected."""
        QMessageBox.warning(
            self,
            "Wrong Network Version",
            f"PMU Poker was detected on the {found_network} network,\n"
            f"but this configuration is for the {expected_network} network.\n\n"
            f"Please use the correct PMU Poker configuration for your installation.",
        )

    def show_detection_info_ipoker(self, skins) -> None:
        """Show information about detected iPoker skins."""
        skin_names = [s.get("skin", "Unknown") for s in skins]
        QMessageBox.information(
            self,
            "iPoker Detection",
            f"Detected iPoker skins: {', '.join(skin_names)}\nApplied configuration from the first skin found.",
        )

    def show_folder_access_needed(self, folder: str) -> None:
        """Explain that macOS keeps fpdb out of the client's folder."""
        QMessageBox.warning(
            self,
            _("Folder access needed"),
            _(
                "macOS does not let fpdb read this folder:\n%s\n\n"
                "Allow the app that launches fpdb (your terminal, or fpdb itself) in System Settings > "
                "Privacy & Security > Full Disk Access, then restart fpdb. Until then, its hands cannot be imported."
            )
            % folder,
        )

    def typed_hero_names(self) -> list[str]:
        """Screen name and aliases typed in this card, saved or not."""
        names = [self.screen_name_input.text(), *self.aliases_input.text().split(",")]
        return [name.strip() for name in names if name.strip()]

    def show_detection_info_party(self, skins) -> None:
        """Show information about detected PartyGaming skins."""
        skin_names = [s.get("skin", "Unknown") for s in skins]
        QMessageBox.information(
            self,
            "PartyGaming Detection",
            f"Detected PartyGaming skins: {', '.join(skin_names)}\nApplied configuration from the first skin found.",
        )

    def get_values(self):
        """Get current values."""
        primary = self.screen_name_input.text().strip()
        extra = [a.strip() for a in self.aliases_input.text().split(",") if a.strip()]
        # Primary first, then extra aliases, deduplicated.
        hero_aliases = []
        for alias in [primary, *extra]:
            if alias and alias not in hero_aliases:
                hero_aliases.append(alias)
        return {
            "enabled": self.enable_toggle.isChecked(),
            "screen_name": primary,
            "hero_aliases": hero_aliases,
            "hh_path": self.hh_path_input.text(),
            "ts_path": self.ts_path_input.text(),
        }


class ModernToggleSwitch(QCheckBox):
    """Modern toggle switch, iOS/Android style."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(50, 25)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def hitButton(self, pos) -> bool:  # pylint: disable=invalid-name
        # The painted switch fills the widget, including the moving handle.
        return self.rect().contains(pos)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Colors based on the theme palette
        palette = self.palette()
        if self.isChecked():
            bg_color = palette.highlight().color()
            handle_color = palette.highlightedText().color()
        else:
            bg_color = palette.mid().color()
            handle_color = palette.base().color()

        # Draw the background
        painter.setBrush(QBrush(bg_color))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(0, 0, self.width(), self.height(), self.height() / 2, self.height() / 2)

        # Handle position
        handle_x = self.width() - self.height() + 2 if self.isChecked() else 2

        # Draw the handle
        painter.setBrush(QBrush(handle_color))
        painter.drawEllipse(handle_x, 2, self.height() - 4, self.height() - 4)


class ModernSitePreferencesDialog(QDialog):
    """Modern dialog for site preferences."""

    def __init__(self, config, parent=None) -> None:
        super().__init__(parent)
        self.config = config
        self.site_cards: dict[str, ModernSiteCard] = {}
        self.site_data: dict[str, Any] = {}  # Store data without creating widgets
        self.visible_cards: set[str] = set()  # Keep track of visible cards
        self.enabled_sites: set[str] = set()  # Initialize the set of enabled sites
        # Built here, not with the Sites tab: filter_sites reads it from the
        # first load on. A room arrives off (one a config upgrade adds included)
        # and only rooms that are on are listed: without it nothing here could
        # turn one on.
        self.show_disabled_cb = QCheckBox(_("Show disabled sites"))

        self._init_profiles_state()

        self.setWindowTitle(_("Site Preferences"))
        self.setMinimumSize(900, 600)
        self.resize(1000, 700)

        # Minimal style - let qt_material handle most styles
        self.setStyleSheet(
            """
            QScrollArea {
                border: none;
                background-color: transparent;
            }
            QScrollBar:vertical {
                border: none;
                width: 12px;
                background: transparent;
            }
            QScrollBar::handle:vertical {
                background: rgba(128, 128, 128, 0.3);
                border-radius: 6px;
                min-height: 20px;
            }
            QScrollBar::handle:vertical:hover {
                background: rgba(128, 128, 128, 0.5);
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                border: none;
                background: none;
            }
        """,
        )

        self.setup_ui()
        self.load_sites()

    def setup_ui(self) -> None:
        main_layout = QVBoxLayout(self)
        main_layout.setSpacing(20)
        main_layout.setContentsMargins(20, 20, 20, 20)

        # Header
        header_layout = QVBoxLayout()

        title = QLabel(_("Site Preferences"))
        title.setProperty("class", "h1")
        header_layout.addWidget(title)

        subtitle = QLabel(_("Configure your poker sites and usernames"))
        subtitle.setProperty("class", "subtitle")
        header_layout.addWidget(subtitle)

        main_layout.addLayout(header_layout)

        # Tabs: Sites + Hero Profiles
        self.tabs = QTabWidget()
        self.tabs.addTab(self.setup_sites_tab(), _("Sites"))
        self.tabs.addTab(self.setup_profiles_tab(), _("Hero Profiles"))
        self.tabs.addTab(self.setup_data_sources_tab(), _("Data Sources"))
        main_layout.addWidget(self.tabs)

        # Action buttons
        button_layout = QHBoxLayout()

        # Auto-detect button
        detect_all_btn = QPushButton(_("🔍 Auto-Detect All Visible Sites"))
        detect_all_btn.clicked.connect(self.detect_all_sites)
        detect_all_btn.setProperty("class", "primary")
        button_layout.addWidget(detect_all_btn)

        button_layout.addStretch()

        # Save/Cancel buttons
        save_btn = QPushButton(_("Save Changes"))
        save_btn.clicked.connect(self.accept)
        save_btn.setProperty("class", "primary")

        cancel_btn = QPushButton(_("Cancel"))
        cancel_btn.clicked.connect(self.reject)

        button_layout.addWidget(cancel_btn)
        button_layout.addWidget(save_btn)

        main_layout.addLayout(button_layout)

    def setup_sites_tab(self) -> QWidget:
        """Build the 'Sites' tab: search bar + scrollable list of site cards."""
        tab = QWidget()
        tab_layout = QVBoxLayout(tab)
        tab_layout.setContentsMargins(0, 0, 0, 0)

        # Search bar
        filter_layout = QHBoxLayout()
        search_icon = QLabel(_("🔍"))
        search_icon.setProperty("emoji", "true")
        filter_layout.addWidget(search_icon)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(_("Search sites..."))
        self.search_input.setProperty("class", "search")
        self.search_input.textChanged.connect(self.filter_sites)
        filter_layout.addWidget(self.search_input)

        filter_layout.addSpacing(20)
        self.show_disabled_cb.toggled.connect(self.filter_sites)
        filter_layout.addWidget(self.show_disabled_cb)
        filter_layout.addStretch()
        tab_layout.addLayout(filter_layout)

        # Scrollable area for sites
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.sites_container = QWidget()
        self.sites_layout = QVBoxLayout(self.sites_container)
        self.sites_layout.setSpacing(10)

        scroll_area.setWidget(self.sites_container)
        tab_layout.addWidget(scroll_area)
        return tab

    # ------------------------------------------------------------------ #
    # Data Sources tab (the hero of a source that is not a room, #423)    #
    # ------------------------------------------------------------------ #

    def setup_data_sources_tab(self) -> QWidget:
        """Build the 'Data Sources' tab: the hero aliases of each data source (PHH)."""
        tab = QWidget()
        layout = QVBoxLayout(tab)

        intro = QLabel(
            _(
                "A data source such as PHH is not a poker room: it has no screen name. "
                "Name the players that are you in its hands, and the reports read them as "
                "one hero, as a room's aliases are."
            )
        )
        intro.setWordWrap(True)
        intro.setProperty("class", "caption")
        layout.addWidget(intro)

        # One name per line, not comma separated as a room's aliases are: a PHH player's
        # name is any string, "Smith, John" included, and is matched exactly.
        self.data_source_inputs: dict[str, QPlainTextEdit] = {}
        getter = getattr(self.config, "get_data_source_hero_aliases", None)
        for name in self._data_source_names():
            layout.addWidget(QLabel(_("%s hero aliases:") % name))
            aliases_input = QPlainTextEdit()
            aliases_input.setPlainText("\n".join(getter(name) if callable(getter) else []))
            aliases_input.setPlaceholderText(_("Your names in these hands, one per line"))
            aliases_input.setMaximumHeight(120)
            layout.addWidget(aliases_input)
            self.data_source_inputs[name] = aliases_input

        layout.addStretch()
        return tab

    def get_data_source_changes(self) -> dict[str, list[str]]:
        """Return ``{source: [alias, ...]}`` to persist on save, deduplicated and in order."""
        changes: dict[str, list[str]] = {}
        for name, aliases_input in self.data_source_inputs.items():
            aliases: list[str] = []
            for alias in (line.strip() for line in aliases_input.toPlainText().splitlines()):
                if alias and alias not in aliases:
                    aliases.append(alias)
            changes[name] = aliases
        return changes

    # ------------------------------------------------------------------ #
    # Hero Profiles tab (multiroom hero identities)                       #
    # ------------------------------------------------------------------ #

    def _init_profiles_state(self) -> None:
        """Load a working copy of hero profiles from config (committed on save)."""
        self._profiles_working: dict[str, dict[str, Any]] = {}
        getter = getattr(self.config, "get_hero_profiles", None)
        profiles = getter() if callable(getter) else {}
        for name, hp in profiles.items():
            self._profiles_working[name] = {"default": bool(hp.default), "links": list(hp.links)}
        self._profiles_deleted: set[str] = set()
        self._current_profile: str | None = None
        self._loading_profile = False

    def _all_site_names(self) -> list[str]:
        """The sites a profile link can name: every room, then the data sources (PHH, #423)."""
        getter = getattr(self.config, "get_supported_sites", None)
        if callable(getter):
            try:
                names = list(getter(all=True))
            except TypeError:
                names = list(getter())
        else:
            names = list(getattr(self.config, "supported_sites", {}).keys())
        names.extend(source for source in self._data_source_names() if source not in names)
        return names

    def _data_source_names(self) -> list[str]:
        getter = getattr(self.config, "get_data_source_names", None)
        return list(getter()) if callable(getter) else []

    def setup_profiles_tab(self) -> QWidget:
        """Build the 'Hero Profiles' tab: profile list + link editor."""
        tab = QWidget()
        outer = QVBoxLayout(tab)

        intro = QLabel(
            "Group several (site, alias) pairs into one hero identity to aggregate "
            "your stats across rooms.",
        )
        intro.setWordWrap(True)
        intro.setProperty("class", "caption")
        outer.addWidget(intro)

        body = QHBoxLayout()
        outer.addLayout(body)

        # Left: profile list + New/Delete.
        left = QVBoxLayout()
        self.profile_list = QListWidget()
        self.profile_list.setMaximumWidth(220)
        self.profile_list.currentRowChanged.connect(self._on_profile_selected)
        left.addWidget(self.profile_list)

        list_btns = QHBoxLayout()
        new_btn = QPushButton(_("New"))
        new_btn.clicked.connect(self.add_profile)
        del_btn = QPushButton(_("Delete"))
        del_btn.clicked.connect(self.delete_profile)
        list_btns.addWidget(new_btn)
        list_btns.addWidget(del_btn)
        left.addLayout(list_btns)
        body.addLayout(left)

        # Right: editor for the selected profile.
        right = QVBoxLayout()

        name_row = QHBoxLayout()
        name_row.addWidget(QLabel(_("Name:")))
        self.profile_name_input = QLineEdit()
        self.profile_name_input.setPlaceholderText(_("Profile name"))
        name_row.addWidget(self.profile_name_input)
        self.profile_default_cb = QCheckBox(_("Default profile"))
        name_row.addWidget(self.profile_default_cb)
        right.addLayout(name_row)

        self.links_table = QTableWidget(0, 2)
        self.links_table.setHorizontalHeaderLabels(["Site", "Alias"])
        self.links_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.links_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        right.addWidget(self.links_table)

        link_btns = QHBoxLayout()
        add_link_btn = QPushButton(_("Add link"))
        add_link_btn.clicked.connect(lambda: self.add_link_row())
        rm_link_btn = QPushButton(_("Remove link"))
        rm_link_btn.clicked.connect(self.remove_link_row)
        link_btns.addWidget(add_link_btn)
        link_btns.addWidget(rm_link_btn)
        link_btns.addStretch()
        right.addLayout(link_btns)
        body.addLayout(right)

        self._refresh_profile_list()
        return tab

    def add_link_row(self, site: str | None = None, alias: str = "") -> None:
        """Append a (site, alias) row to the editor table."""
        row = self.links_table.rowCount()
        self.links_table.insertRow(row)
        combo = QComboBox()
        combo.addItems(self._all_site_names())
        if site and combo.findText(site) >= 0:
            combo.setCurrentText(site)
        self.links_table.setCellWidget(row, 0, combo)
        self.links_table.setItem(row, 1, QTableWidgetItem(alias))

    def remove_link_row(self) -> None:
        """Remove the currently selected link row."""
        row = self.links_table.currentRow()
        if row >= 0:
            self.links_table.removeRow(row)

    def _read_links_table(self) -> list[tuple[str, str]]:
        links = []
        seen = set()
        for row in range(self.links_table.rowCount()):
            combo = self.links_table.cellWidget(row, 0)
            item = self.links_table.item(row, 1)
            site = combo.currentText() if combo else ""
            alias = item.text().strip() if item and item.text() else ""
            if site and alias and (site, alias) not in seen:
                seen.add((site, alias))
                links.append((site, alias))
        return links

    def _clear_editor(self) -> None:
        self._loading_profile = True
        self.profile_name_input.setText("")
        self.profile_default_cb.setChecked(False)
        self.links_table.setRowCount(0)
        self._loading_profile = False

    def _load_profile_into_editor(self, name: str) -> None:
        data = self._profiles_working.get(name, {"default": False, "links": []})
        self._loading_profile = True
        self.profile_name_input.setText(name)
        self.profile_default_cb.setChecked(bool(data["default"]))
        self.links_table.setRowCount(0)
        self._loading_profile = False
        for site, alias in data["links"]:
            self.add_link_row(site, alias)
        self._current_profile = name

    def _commit_current_profile(self) -> None:
        """Read the editor back into the working dict (handles rename + default)."""
        if self._loading_profile or self._current_profile is None:
            return
        old_name = self._current_profile
        new_name = self.profile_name_input.text().strip()
        if not new_name:
            return
        default = self.profile_default_cb.isChecked()
        links = self._read_links_table()

        if new_name != old_name:
            self._profiles_working.pop(old_name, None)
            if old_name in {*self._original_profile_names()}:
                self._profiles_deleted.add(old_name)
            self._profiles_deleted.discard(new_name)

        self._profiles_working[new_name] = {"default": default, "links": links}
        if default:  # enforce a single default
            for other, data in self._profiles_working.items():
                if other != new_name:
                    data["default"] = False
        self._current_profile = new_name

    def _original_profile_names(self):
        getter = getattr(self.config, "get_hero_profiles", None)
        return set(getter().keys()) if callable(getter) else set()

    def _refresh_profile_list(self, select: str | None = None) -> None:
        self._loading_profile = True
        self.profile_list.clear()
        names = list(self._profiles_working.keys())
        self.profile_list.addItems(names)
        self._loading_profile = False
        if select and select in names:
            self.profile_list.setCurrentRow(names.index(select))
        elif names:
            self.profile_list.setCurrentRow(0)
        else:
            self._current_profile = None
            self._clear_editor()

    def _on_profile_selected(self, row: int) -> None:
        if self._loading_profile:
            return
        self._commit_current_profile()
        item = self.profile_list.item(row) if row >= 0 else None
        if item is None:
            self._current_profile = None
            self._clear_editor()
            return
        self._load_profile_into_editor(item.text())

    def add_profile(self, name: str | None = None) -> None:
        """Create a new empty profile. ``name`` is prompted when not provided."""
        if name is None:
            name, ok = QInputDialog.getText(self, "New Hero Profile", "Profile name:")
            if not ok or not name.strip():
                return
            name = name.strip()
        self._commit_current_profile()
        if name in self._profiles_working:
            QMessageBox.warning(self, "Hero Profiles", f"A profile named '{name}' already exists.")
            return
        self._profiles_working[name] = {"default": False, "links": []}
        self._profiles_deleted.discard(name)
        self._refresh_profile_list(select=name)

    def delete_profile(self) -> None:
        """Delete the selected profile."""
        item = self.profile_list.currentItem()
        if item is None:
            return
        name = item.text()
        self._profiles_working.pop(name, None)
        if name in self._original_profile_names():
            self._profiles_deleted.add(name)
        self._current_profile = None
        self._refresh_profile_list()

    def get_profile_changes(self):
        """Return ``(working_profiles, deleted_names)`` to persist on save.

        ``working_profiles`` maps ``name -> {"default": bool, "links": [(site, alias)]}``.
        """
        self._commit_current_profile()
        return self._profiles_working, self._profiles_deleted

    def load_sites(self) -> None:
        """Load site data (without creating widgets)."""
        # Clear existing sites
        for card in self.site_cards.values():
            card.deleteLater()
        self.site_cards.clear()
        self.site_data.clear()
        self.visible_cards.clear()

        # Load only sites that exist in the configuration
        # and pre-calculate which sites are enabled for optimization
        self.enabled_sites = set()

        # Use supported_sites directly because site_ids may be empty
        # if the database is not connected
        for site_name, site_config in self.config.supported_sites.items():
            self.site_data[site_name] = {
                "config": site_config,
                "id": (self.config.site_ids.get(site_name) if self.config.site_ids else None),
            }
            if getattr(site_config, "enabled", False):
                self.enabled_sites.add(site_name)

        # Add a spacer at the end
        self.sites_layout.addStretch()

        # Apply the initial filter (will only create cards for enabled sites)
        self.filter_sites()

    def filter_sites(self) -> None:
        """Filter sites: the enabled ones, or every room when disabled ones are shown."""
        search_text = self.search_input.text().lower()

        # Cards are built lazily, so only the rooms listed cost a widget.
        candidates = set(self.site_data) if self.show_disabled_cb.isChecked() else self.enabled_sites
        if search_text:
            sites_to_show = {site for site in candidates if search_text in site.lower()}
        else:
            sites_to_show = set(candidates)

        # Hide cards that should no longer be visible
        for site_name in list(self.visible_cards):
            if site_name not in sites_to_show:
                if site_name in self.site_cards:
                    self.site_cards[site_name].hide()
                self.visible_cards.remove(site_name)

        # Create and show new cards as needed
        for site_name in sorted(sites_to_show):
            if site_name not in self.visible_cards:
                if site_name not in self.site_cards:
                    # Create the card only if it doesn't exist
                    data = self.site_data[site_name]
                    card = ModernSiteCard(site_name, data["config"], data["id"], self)
                    # Insert in alphabetical order. Hidden cards stay in the
                    # layout, so count every card built, not just the visible ones.
                    index = sum(1 for name in self.site_cards if name < site_name)
                    self.sites_layout.insertWidget(index, card)
                    self.site_cards[site_name] = card
                else:
                    # Show the existing card again
                    self.site_cards[site_name].show()
                self.visible_cards.add(site_name)

    def detect_all_sites(self) -> None:
        """Detect all possible sites."""
        detected_count = 0
        # Only rooms that are on: listing the disabled ones must not sweep for them all.
        for site_name in self.visible_cards & self.enabled_sites:
            if site_name in self.site_cards:
                card = self.site_cards[site_name]
                if card.is_site_detectable():
                    card.detect_clicked()
                    detected_count += 1

        if detected_count > 0:
            QMessageBox.information(
                self,
                "Detection Complete",
                f"Attempted detection for {detected_count} sites.\nCheck individual sites for results.",
            )
        else:
            QMessageBox.information(
                self,
                "No Detectable Sites",
                "No detectable sites found in the current view.",
            )

    def is_site_configured(self, card):
        """Check if a site is configured."""
        try:
            values = card.get_values()
            return (
                values["screen_name"]
                and values["screen_name"] != "YOUR SCREEN NAME HERE"
                and values["hh_path"]
                and len(values["hh_path"].strip()) > 0
            )
        except (AttributeError, KeyError, TypeError):
            return False

    def get_changes(self):
        """Get all changes made."""
        changes = {}
        for site_name, card in self.site_cards.items():
            changes[site_name] = card.get_values()
        return changes
