"""First-run room setup, using the existing room detectors and bulk importer.

The flow is informed by vroomster/fpdb-3 PR #7 by Varun Bandi.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
    QWizard,
    QWizardPage,
)

from fpdb_3_legacy import config_xml as cx
from fpdb_3_legacy.config_write_lock import config_write_lock
from fpdb_3_legacy.DetectInstalledSites import DetectInstalledSites
from fpdb_3_legacy.disabled_sites import is_site_disabled, is_site_import_only
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("first_run_setup")
PLACEHOLDERS = frozenset({"", "YOUR SCREEN NAME HERE", "YOUR_SCREEN_NAME"})


@dataclass(frozen=True)
class RoomChoice:
    site: str
    name: str
    folder: str
    summaries: str = ""
    enabled: bool = True


def needs_setup(config, bootstrap=None) -> bool:
    """Resume new profiles and leave existing profiles alone."""
    state = config.general.get("first_run_setup")
    if state is not None:
        return state == "pending"
    if config.example_copy:
        return True
    return bool(
        bootstrap is not None
        and bootstrap.example_copy
        and os.path.realpath(config.file) == os.path.realpath(bootstrap.file)
    )


def save_pending(config):
    """Remember an interrupted first run without changing any room settings."""
    with config_write_lock(config.file):
        database = config.db_selected
        if config.reload() is False:
            raise OSError("Could not reload the configuration")
        original_general = config.general.copy()
        for node in cx.find_all(config.doc, "general"):
            cx.set_attr(node, "first_run_setup", "pending")
        config.general["first_run_setup"] = "pending"
        try:
            config.save()
        except Exception:
            config.reload()
            config.general.clear()
            config.general.update(original_general)
            raise
        finally:
            if database in config.supported_databases:
                config.db_selected = database


def is_template_site(site) -> bool:
    return (
        site.screen_name.strip() in PLACEHOLDERS
        or "YOUR_OS_USER" in (site.HH_path or "")
        or "YOUR_SCREEN_NAME" in (site.HH_path or "")
    )


def is_configured(site) -> bool:
    name = site.screen_name.strip()
    return not is_template_site(site) and (site.enabled or name != "Hero")


def available_rooms(config) -> list[str]:
    return sorted(
        (
            name
            for name in config.supported_sites
            if not is_site_disabled(name) and config.get_site_hhc(name) is not None
        ),
        key=str.casefold,
    )


def find_rooms(config) -> list[RoomChoice]:
    """Return detected rooms without opening a different configuration file."""
    detector = DetectInstalledSites(config=config)
    supported = set(available_rooms(config))
    found = {}
    for results, key, fallback in (
        (detector.get_all_pokerstars_variants(), "variant", "PokerStars"),
        (detector.get_all_ipoker_skins(), "skin", "iPoker"),
        (detector.get_all_partypoker_skins(), "skin", "PartyPoker"),
    ):
        for result in results:
            site = result.get(key, fallback)
            if site not in supported:
                site = fallback
            if site in supported and result.get("hhpath"):
                found[site] = RoomChoice(
                    site, result.get("heroname") or "", result["hhpath"], result.get("tspath") or ""
                )
    for site in detector.supported_sites:
        info = detector.get_site_info(site)
        if site == "ACR" and info:
            skin = info.get("skin", "")
            site = skin if skin in supported else {
                "Americas Cardroom": "WinningPoker",
                "ACR Poker": "WinningPoker",
            }.get(skin, skin or "WinningPoker")
        if site in supported and info and info.get("detected") and info.get("hhpath"):
            found.setdefault(
                site, RoomChoice(site, info.get("heroname") or "", info["hhpath"], info.get("tspath") or "")
            )
    return list(found.values())


def folder_key(folder: str) -> str:
    return os.path.normcase(os.path.realpath(os.path.expanduser(folder)))


def validate_rooms(rooms: list[RoomChoice]) -> str | None:
    seen = set()
    for room in rooms:
        if not room.enabled:
            continue
        if room.name.strip() in PLACEHOLDERS:
            return _("Enter a screen name for {room}.").format(room=room.site)
        if not room.folder.strip():
            return _("Choose a hand history folder for {room}.").format(room=room.site)
        folder = Path(room.folder).expanduser()
        try:
            with os.scandir(folder):
                pass
        except OSError:
            return _("The hand history folder for {room} cannot be read.").format(room=room.site)
        key = folder_key(room.folder)
        if key in seen:
            return _("Each room needs a different hand history folder.")
        seen.add(key)
    return None


def _disable_template_rooms(config, rooms):
    if any(is_configured(site) for site in config.supported_sites.values()) or not any(room.enabled for room in rooms):
        return
    selected = {room.site for room in rooms}
    for site in config.supported_sites.values():
        if site.enabled and is_template_site(site) and site.site_name not in selected:
            cx.set_attr(config.get_site_node(site.site_name), "enabled", "False")


def _save_room(config, room):
    node = config.get_site_node(room.site)
    cx.set_attr(node, "enabled", str(room.enabled))
    if not room.enabled:
        return
    cx.set_attr(node, "screen_name", room.name.strip())
    cx.set_attr(node, "HH_path", os.path.expanduser(room.folder.strip()))
    if room.summaries:
        cx.set_attr(node, "TS_path", room.summaries)
    if is_site_import_only(room.site):
        cx.set_attr(node, "aux_enabled", "False")


def _save_general(config, state, theme, popup_theme):
    settings = {"first_run_setup": state}
    if theme and popup_theme:
        settings.update({"qt_material_theme": theme, "popup_theme": popup_theme})
    for node in cx.find_all(config.doc, "general"):
        for key, value in settings.items():
            cx.set_attr(node, key, value)
    config.general.update(settings)


def save_setup(
    config, rooms: list[RoomChoice], state: str, theme: str | None = None, popup_theme: str | None = None
) -> None:
    """Save only selected room fields and the setup state in one config write."""
    with config_write_lock(config.file):
        _save_setup_locked(config, rooms, state, theme, popup_theme)


def _save_setup_locked(config, rooms, state, theme, popup_theme):
    if state not in {"done", "deferred"}:
        raise ValueError("Invalid setup state")
    database = config.db_selected
    if config.reload() is False:
        raise OSError("Could not reload the configuration")
    if database in config.supported_databases:
        config.db_selected = database
    problem = validate_rooms(rooms)
    if problem:
        raise ValueError(problem)
    if not {room.site for room in rooms} <= set(available_rooms(config)):
        raise ValueError("Unsupported room")
    original_general = config.general.copy()
    try:
        _disable_template_rooms(config, rooms)
        for room in rooms:
            _save_room(config, room)
        _save_general(config, state, theme, popup_theme)
        config.save()
    except Exception:
        config.general.clear()
        config.general.update(original_general)
        raise
    finally:
        if config.reload() is False:
            raise OSError("Could not reload the configuration")
        if database in config.supported_databases:
            config.db_selected = database


class RoomRow(QWidget):
    def __init__(self, room: RoomChoice):
        super().__init__()
        self.original = room
        self.enabled = QCheckBox(room.site)
        self.enabled.setChecked(room.enabled)
        self.name = QLineEdit(room.name if room.name not in PLACEHOLDERS else "")
        self.name.setAccessibleName(_("Screen name on {room}").format(room=room.site))
        self.folder = QLineEdit(room.folder if "YOUR SCREEN NAME HERE" not in room.folder else "")
        self.folder.setAccessibleName(_("Hand history folder for {room}").format(room=room.site))
        browse = QPushButton(_("Browse…"))
        browse.clicked.connect(self.browse)
        path_row = QHBoxLayout()
        path_row.addWidget(self.folder, 1)
        path_row.addWidget(browse)
        layout = QFormLayout(self)
        layout.addRow(self.enabled)
        layout.addRow(_("Screen name"), self.name)
        layout.addRow(_("Hand history folder"), path_row)
        self.enabled.toggled.connect(self.name.setEnabled)
        self.enabled.toggled.connect(self.folder.setEnabled)
        self.enabled.toggled.connect(browse.setEnabled)
        self.name.setEnabled(room.enabled)
        self.folder.setEnabled(room.enabled)
        browse.setEnabled(room.enabled)

    def browse(self):
        folder = QFileDialog.getExistingDirectory(self, _("Hand history folder"), self.folder.text())
        if folder:
            self.folder.setText(folder)

    def choice(self) -> RoomChoice:
        return RoomChoice(
            self.original.site,
            self.name.text().strip(),
            self.folder.text().strip(),
            self.original.summaries,
            self.enabled.isChecked(),
        )


class RoomsPage(QWizardPage):  # pylint: disable=too-many-instance-attributes
    def __init__(self, config, detector=find_rooms):
        super().__init__()
        self.config = config
        self.detector = detector
        self.rows: dict[str, RoomRow] = {}
        self.searched = False
        self.setTitle(_("Where do you play?"))
        self.setSubTitle(_("Choose your rooms and the folders where they save hand histories."))
        layout = QVBoxLayout(self)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        self.holder = QWidget()
        self.rows_layout = QVBoxLayout(self.holder)
        self.rows_layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.holder)
        layout.addWidget(scroll, 1)
        controls = QHBoxLayout()
        self.available = QComboBox()
        self.available.setAccessibleName(_("Poker room to add"))
        self.available.addItems(available_rooms(config))
        add = QPushButton(_("Add room"))
        add.clicked.connect(self.add_selected)
        controls.addWidget(self.available, 1)
        controls.addWidget(add)
        layout.addLayout(controls)
        self.problem = QLabel()
        self.problem.setWordWrap(True)
        layout.addWidget(self.problem)
        for site in config.supported_sites.values():
            if is_configured(site) and site.site_name in available_rooms(config):
                self.add_room(RoomChoice(site.site_name, site.screen_name, site.HH_path, site.TS_path, site.enabled))

    def initializePage(self):  # pylint: disable=invalid-name  # noqa: N802 - Qt override
        if not self.searched:
            self.searched = True
            QTimer.singleShot(0, self.detect)

    def detect(self):
        try:
            found = self.detector(self.config)
        except (OSError, ValueError):
            log.exception("Room detection failed")
            found = []
        for room in found:
            if room.site not in self.rows:
                self.add_room(room)
        self.notice.setText(
            _("Check the detected rooms and screen names.") if found else _("No rooms found. You can add one below.")
        )

    def add_room(self, room):
        if room.site in self.rows:
            return
        row = RoomRow(room)
        self.rows[room.site] = row
        self.rows_layout.insertWidget(self.rows_layout.count() - 1, row)
        index = self.available.findText(room.site)
        if index >= 0:
            self.available.removeItem(index)

    def add_selected(self):
        if site := self.available.currentText():
            self.add_room(RoomChoice(site, "", ""))

    def choices(self):
        return [row.choice() for row in self.rows.values()]

    def validatePage(self):  # pylint: disable=invalid-name  # noqa: N802 - Qt override
        problem = validate_rooms(self.choices())
        self.problem.setText(problem or "")
        return problem is None


class SetupGuide(QWizard):
    def __init__(self, config, theme_manager=None, parent=None, detector=find_rooms):
        super().__init__(parent)
        self.config = config
        self.theme_manager = theme_manager
        self.setWindowTitle(_("Set up FPDB"))
        self.resize(760, 520)
        look = QWizardPage()
        look.setTitle(_("Welcome to FPDB"))
        look.setSubTitle(_("Choose an appearance, or keep your current theme."))
        layout = QVBoxLayout(look)
        self.theme = QComboBox()
        self.theme.addItem(_("Keep current appearance"), None)
        if theme_manager:
            for theme in sorted(theme_manager.AVAILABLE_QT_THEMES or []):
                self.theme.addItem(theme, theme)
        layout.addWidget(self.theme)
        layout.addStretch()
        self.addPage(look)
        self.rooms_page = RoomsPage(config, detector)
        self.addPage(self.rooms_page)
        start = QWizardPage()
        start.setTitle(_("Ready to import"))
        start.setSubTitle(_("Choose whether to import your existing hands now."))
        layout = QVBoxLayout(start)
        self.import_now = QCheckBox(_("Import the configured folders after setup"))
        self.import_now.setChecked(False)
        layout.addWidget(self.import_now)
        layout.addWidget(QLabel(_("You can also import later from Bulk Import.")))
        layout.addStretch()
        self.addPage(start)
        self.setOption(QWizard.WizardOption.HaveCustomButton1, True)
        self.setButtonText(QWizard.WizardButton.CustomButton1, _("Set up later"))
        self.customButtonClicked.connect(self.defer)
        self.deferred = False

    def defer(self, button):
        if button not in (QWizard.WizardButton.CustomButton1, QWizard.WizardButton.CustomButton1.value):
            return
        rooms = self.rooms_page.choices()
        if validate_rooms(rooms):
            rooms = []
        try:
            save_setup(self.config, rooms, "deferred")
        except (OSError, ValueError):
            log.exception("Could not save deferred setup")
            QMessageBox.warning(self, _("Set up FPDB"), _("Could not save the configuration. Please try again."))
            return
        self.deferred = True
        self.reject()

    def accept(self):
        if not self.rooms_page.validatePage():
            self.show_rooms()
            return
        try:
            theme = self.theme.currentData()
            popup = self.theme_manager.QT_TO_POPUP_MAPPING.get(theme, "material_dark") if theme else None
            save_setup(self.config, self.rooms_page.choices(), "done", theme, popup)
            if theme:
                self.theme_manager.set_qt_material_theme(theme, save=False, apply_to_ui=False)
                self.theme_manager._apply_theme_to_application(theme)
                self.theme_manager.apply_legacy_polish()
        except (OSError, ValueError):
            log.exception("Could not save setup")
            QMessageBox.warning(self, _("Set up FPDB"), _("Could not save the configuration. Please try again."))
            return
        super().accept()

    def show_rooms(self):
        while self.currentId() > 1:
            self.back()
        if self.currentId() == 0:
            self.next()

    def wants_import(self):
        return self.import_now.isChecked() and any(room.enabled for room in self.rooms_page.choices())


def start_configured_import(window):
    """Select the configured folders in the existing bulk importer and start it."""
    window.tab_bulk_import(None)
    tab = window.nb.currentWidget()
    if not hasattr(tab, "import_tree"):
        return None
    tab.importDir.clear()
    tree = tab.import_tree
    tree.clearSelection()
    root = tree.invisibleRootItem()
    seen = set()
    for index in range(root.childCount()):
        item = root.child(index)
        path = item.text(1)
        key = folder_key(path) if path else ""
        if key and key not in seen and Path(path).expanduser().is_dir():
            item.setSelected(True)
            seen.add(key)
    if not seen:
        return None
    tab.load_clicked()
    return getattr(tab, "import_thread", None) if not tab.load_button.isEnabled() else None
