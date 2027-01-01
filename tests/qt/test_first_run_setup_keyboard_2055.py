"""Keyboard and setup flows without reading installed poker clients."""

from pathlib import Path
from shutil import copyfile
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit, QPushButton, QTreeWidget, QTreeWidgetItem, QWizard

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.first_run_setup import RoomChoice, SetupGuide, start_configured_import

EXAMPLE = Path(__file__).resolve().parents[2] / "HUD_config.xml.example"


pytestmark = pytest.mark.qt


def test_setup_validates_then_saves_and_offers_explicit_import(qtbot, tmp_path):
    profile = tmp_path / "custom.xml"
    copyfile(EXAMPLE, profile)
    config = Config(file=str(profile))
    folder = tmp_path / "hands"
    folder.mkdir()
    guide = SetupGuide(config, detector=lambda _config: [RoomChoice("Winamax", "", str(folder))])
    qtbot.addWidget(guide)
    guide.show()
    qtbot.waitUntil(lambda: guide.currentId() == 0)
    qtbot.keyClick(guide.button(QWizard.WizardButton.NextButton), Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: "Winamax" in guide.rooms_page.rows)
    guide.next()
    assert guide.currentId() == 1
    guide.rooms_page.rows["Winamax"].name.setText("TestHero")
    guide.next()
    assert guide.currentId() == 2
    assert not guide.wants_import()
    guide.import_now.setChecked(True)
    assert guide.wants_import()
    guide.accept()
    assert Config(file=str(profile)).supported_sites["Winamax"].screen_name == "TestHero"


def test_cancel_leaves_profile_unchanged_and_defer_is_resumable(qtbot, tmp_path):
    profile = tmp_path / "custom.xml"
    copyfile(EXAMPLE, profile)
    before = profile.read_bytes()
    config = Config(file=str(profile))
    guide = SetupGuide(config, detector=lambda _config: [])
    qtbot.addWidget(guide)
    guide.show()
    guide.reject()
    assert profile.read_bytes() == before
    resumed = SetupGuide(config, detector=lambda _config: [])
    qtbot.addWidget(resumed)
    resumed.show()
    qtbot.mouseClick(resumed.button(QWizard.WizardButton.CustomButton1), Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: resumed.deferred)
    assert resumed.deferred
    assert Config(file=str(profile)).general["first_run_setup"] == "deferred"


def test_bulk_import_selects_only_unique_existing_folders(qtbot, tmp_path):
    tree = QTreeWidget()
    qtbot.addWidget(tree)
    folder = tmp_path / "hands"
    folder.mkdir()
    for path in [folder, folder, tmp_path / "missing"]:
        QTreeWidgetItem(tree, ["Winamax", str(path)])
    custom = QLineEdit()
    button = QPushButton()
    qtbot.addWidget(custom)
    qtbot.addWidget(button)
    calls = []
    tab = SimpleNamespace(import_tree=tree, importDir=custom, load_button=button)

    def load():
        calls.append([item.text(1) for item in tree.selectedItems()])
        button.setEnabled(False)

    tab.load_clicked = load
    window = SimpleNamespace(tab_bulk_import=lambda _: None, nb=SimpleNamespace(currentWidget=lambda: tab))
    start_configured_import(window)
    assert calls == [[str(folder)]]
