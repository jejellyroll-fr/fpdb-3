"""The launcher's window: what it says before a click, what it refuses, what a click starts (#1358-#1360)."""

from __future__ import annotations

import shutil
import sys
import time
from pathlib import Path
from threading import Event, current_thread, main_thread

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from fpdb_3_legacy.tiramisu import launch, profiles, settings, updates, window
from fpdb_3_legacy.tiramisu.settings import DEVELOPMENT, RELEASE
from tests.helpers.tiramisu_copies import make_environment, make_packaged, make_source

pytestmark = [
    pytest.mark.qt,
    pytest.mark.skipif(sys.platform == "win32", reason="the stand-in interpreter is a symbolic link"),
]


@pytest.fixture(autouse=True)
def alone(tmp_path: Path, monkeypatch) -> None:
    """Nothing of this computer is read or written: no copy beside the launcher, no saved settings."""
    (tmp_path / "home").mkdir()
    (tmp_path / "empty").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv(profiles.HOME_ENV, str(tmp_path / "launcher"))
    monkeypatch.delenv("FPDB_DATA_DIR", raising=False)
    monkeypatch.setattr(window, "nearby_folders", lambda: [tmp_path / "empty", tmp_path / "empty"])


class _Process:
    """A started fpdb that runs until told otherwise."""

    def __init__(self) -> None:
        self.code: int | None = None
        self.pid = 999999999

    def poll(self) -> int | None:
        return self.code


@pytest.fixture
def starter(monkeypatch) -> launch.Starter:
    """A starter that starts nothing, and keeps what it was asked."""
    made = launch.Starter(clock=lambda: 100.0)
    monkeypatch.setattr(made, "_spawn", lambda plan: _Process())
    return made


@pytest.fixture
def open_window(qtbot, starter):
    def make(**folders: Path) -> window.LauncherWindow:
        chosen = settings.Settings(folders={slot: str(folder) for slot, folder in folders.items()})
        made = window.LauncherWindow(chosen, starter)
        qtbot.addWidget(made)
        made.show()
        qtbot.waitUntil(made.check_button.isEnabled)
        return made

    return make


def _end(instance: launch.Instance, code: int) -> None:
    instance.process.code = code  # type: ignore[attr-defined]


def test_a_first_start_with_nothing(open_window) -> None:
    made = open_window()

    for panel in made.panels.values():
        assert panel.build_label.text() == "Not chosen yet"
        assert not panel.open_button.isEnabled()
    assert not made.both_button.isEnabled()
    assert "Copy A" in made.both_label.text()
    assert [panel.open_button.text() for panel in made.panels.values()] == ["Open Copy A", "Open Copy B"]


@pytest.mark.parametrize("chosen", [[RELEASE, DEVELOPMENT], [RELEASE], [DEVELOPMENT], []])
def test_the_data_chosen_last_time_comes_back(qtbot, starter: launch.Starter, chosen: list[str]) -> None:
    """Losing one choice would open that copy on the user's own data."""
    settings.save(settings.Settings(test_profiles=list(chosen)))

    made = window.LauncherWindow(None, starter)
    qtbot.addWidget(made)

    assert [slot for slot in (RELEASE, DEVELOPMENT) if made.panels[slot].wants_profile()] == chosen
    assert settings.load().test_profiles == chosen


def test_what_lies_beside_the_launcher_is_offered_but_not_saved(open_window, tmp_path: Path) -> None:
    make_packaged(tmp_path / "empty" / "build", describe="v3.12.0")
    make_source(tmp_path / "empty" / "source")

    made = open_window()

    assert made.panels[RELEASE].build_label.text() == "3.12.0"
    assert "commit unknown" in made.panels[DEVELOPMENT].build_label.text()
    assert made.settings.folders == {}
    assert {copy.kind for copy in made.settings.installations.values()} == {
        window.installs.PACKAGED,
        window.installs.SOURCE,
    }
    assert made.settings.selections == {}


def test_every_nearby_copy_is_saved_without_changing_the_two_selections(open_window, tmp_path: Path) -> None:
    for number in range(5):
        make_source(tmp_path / "empty" / f"source-{number}")
    make_packaged(tmp_path / "empty" / "release", describe="v3.12.0")

    made = open_window()
    restored = settings.load()

    assert len(made.settings.installations) == 6
    assert len(restored.installations) == 6
    assert sum(copy.kind == window.installs.SOURCE for copy in restored.installations.values()) == 5
    assert sum(copy.kind == window.installs.PACKAGED for copy in restored.installations.values()) == 1
    assert made.settings.selections == restored.selections == {}


def test_build_manager_lists_all_local_copies_and_assignment_never_launches(
    qtbot, starter: launch.Starter, tmp_path: Path
) -> None:
    inventory = tmp_path / "inventory"
    inventory.mkdir()
    sources = [make_source(inventory / f"source-{number}", environment=number != 3) for number in range(4)]
    packaged = make_packaged(inventory / "release", describe="v3.12.0")
    marker = tmp_path / "discovered-code-ran"
    (sources[0] / "fpdb_3_legacy" / "__init__.py").write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('ran')\n__version__ = '3.11.1'\n",
        encoding="utf-8",
    )
    missing = tmp_path / "moved-source"
    chosen = settings.Settings(manager_roots=[str(inventory)])
    selected_source = chosen.register(sources[0], kind=window.installs.SOURCE, slot=DEVELOPMENT)
    selected_release = chosen.register(packaged, kind=window.installs.PACKAGED, slot=RELEASE)
    missing_record = chosen.register(missing, kind=window.installs.SOURCE)
    made = window.LauncherWindow(chosen, starter)
    qtbot.addWidget(made)
    made.show()
    qtbot.waitUntil(made.check_button.isEnabled)

    made._rescan_manager()
    qtbot.waitUntil(lambda: made.manager.status.text().startswith("Scan complete"))

    assert made.manager.source_list.count() == 5
    assert made.manager.packaged_list.count() == 1
    assert made.settings.selections == {DEVELOPMENT: selected_source.identifier, RELEASE: selected_release.identifier}
    assert "Broken environment" in made.manager._items[made.settings.find(sources[3]).identifier].text()
    assert "Unavailable" in made.manager._items[missing_record.identifier].text()
    assert not marker.exists(), "a discovered installation must never be imported or executed"

    source_item = made.manager._items[selected_source.identifier]
    release_item = made.manager._items[selected_release.identifier]
    source_item.listWidget().setCurrentItem(source_item)
    release_item.listWidget().setCurrentItem(release_item)
    assert made.manager.selected_identifier() == selected_release.identifier
    qtbot.mouseClick(made.manager.use_b_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(
        lambda: (
            made.panels[DEVELOPMENT].installation is not None and made.panels[DEVELOPMENT].installation.root == packaged
        )
    )

    shutil.rmtree(sources[1])
    made._rescan_manager()
    qtbot.waitUntil(lambda: made.manager.status.text().startswith("Scan complete"))
    missing_item = made.manager._items[made.settings.find(sources[1]).identifier]
    missing_item.listWidget().setCurrentItem(missing_item)
    assert "Unavailable" in missing_item.text()
    assert made.manager.relink_button.isEnabled()

    chosen_copy = made.settings.find(sources[2])
    assert chosen_copy is not None
    item = made.manager._items[chosen_copy.identifier]
    item.listWidget().setCurrentItem(item)
    qtbot.mouseClick(made.manager.use_a_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(
        lambda: made.panels[RELEASE].installation is not None and made.panels[RELEASE].installation.root == sources[2]
    )

    assert made.settings.selections[RELEASE] == chosen_copy.identifier
    assert not starter.instances, "assigning a build must never launch it"
    made.manager.toggle.click()
    assert made.settings.manager_visible
    assert settings.load().manager_visible


def test_build_manager_tells_ready_missing_and_incomplete_environments_apart(
    open_window, tmp_path: Path, qtbot
) -> None:
    inventory = tmp_path / "inventory"
    ready = [make_source(inventory / f"ready-{number}") for number in range(3)]
    bare = make_source(inventory / "bare", environment=False)
    incomplete = make_source(inventory / "incomplete", environment=False)
    make_environment(incomplete / ".venv", packages=False)
    release = make_packaged(inventory / "release", describe="v3.12.0")
    made = open_window()
    made.settings.manager_roots = [str(inventory)]

    made._rescan_manager()
    qtbot.waitUntil(lambda: made.manager.status.text().startswith("Scan complete"))

    def row(folder: Path):
        return made.manager._items[made.settings.find(folder).identifier]

    assert all("Ready" in row(folder).text() for folder in (*ready, release))
    assert all(folder.name in row(folder).text() for folder in (*ready, bare, incomplete, release)), "where each one is"
    for folder, problem in ((bare, "No Python environment"), (incomplete, "PySide6 is missing")):
        row(folder).listWidget().setCurrentItem(row(folder))
        assert "Broken environment" in row(folder).text()
        assert problem in made.manager.details.text()
        assert "Create or repair its Python environment" in made.manager.details.text()


def test_build_manager_scan_cancel_keeps_the_previous_inventory(open_window, qtbot, monkeypatch) -> None:
    made = open_window()
    entered, release = Event(), Event()

    def blocked_discover(_folders, *, cancelled=None):
        assert cancelled is not None
        entered.set()
        assert release.wait(5)
        return []

    monkeypatch.setattr(window.installs, "discover", blocked_discover)
    made._rescan_manager()
    qtbot.waitUntil(entered.is_set)
    made.manager.cancel_button.click()
    release.set()
    qtbot.waitUntil(lambda: made.manager.status.text().startswith("Scan cancelled"))

    assert not made.settings.installations


def test_manager_empty_state_duplicate_paths_and_long_inventory(qtbot, tmp_path: Path) -> None:
    made = window.BuildManager(True)
    qtbot.addWidget(made)
    made.resize(900, 600)
    made.show()
    qtbot.waitExposed(made)
    chosen = settings.Settings()

    made.set_records({}, {}, {})

    assert made.source_empty.text() == "No source installations found."
    assert made.packaged_empty.text() == "No packaged releases found."
    assert made.source_empty.isVisible()
    first = chosen.register(tmp_path / "same-copy", kind=window.installs.SOURCE)
    duplicate = chosen.register(tmp_path / "same-copy", kind=window.installs.SOURCE)
    assert first.identifier == duplicate.identifier
    for number in range(200):
        chosen.register(tmp_path / f"copy-{number:03}", kind=window.installs.SOURCE)

    started = time.perf_counter()
    made.set_records(chosen.installations, {}, chosen.selections)
    elapsed = time.perf_counter() - started
    made.source_list.setFixedHeight(100)
    QApplication.processEvents()

    assert made.source_list.count() == 201
    assert len(made._items) == 201
    assert made.source_list.verticalScrollBar().maximum() > 0
    assert elapsed < 1.0


def test_manager_filter_clears_a_hidden_active_target(qtbot, tmp_path: Path) -> None:
    chosen = settings.Settings()
    source = make_source(tmp_path / "source")
    record = chosen.register(source, kind=window.installs.SOURCE)
    made = window.BuildManager(True)
    qtbot.addWidget(made)
    made.set_records(chosen.installations, {}, chosen.selections)
    item = made._items[record.identifier]
    item.listWidget().setCurrentItem(item)
    assert made.selected_identifier() == record.identifier

    made.filter.setText("does not match")

    assert made.selected_identifier() is None
    assert not made.use_a_button.isEnabled()
    assert not made.open_button.isEnabled()
    assert made.source_empty.text() == "No installations match “does not match”."


def test_manager_explains_unavailable_and_missing_files_and_unreadable_roots(
    qtbot, tmp_path: Path, monkeypatch
) -> None:
    unavailable = tmp_path / "moved-away"
    empty = tmp_path / "empty"
    empty.mkdir(exist_ok=True)
    unreadable = tmp_path / "unreadable"
    unreadable.mkdir()
    original_access = window.installs.os.access
    monkeypatch.setattr(
        window.installs.os,
        "access",
        lambda path, mode: False if Path(path) == unreadable else original_access(path, mode),
    )
    chosen = settings.Settings()
    gone_record = chosen.register(unavailable, kind=window.installs.SOURCE)
    empty_record = chosen.register(empty, kind=window.installs.SOURCE)
    private_record = chosen.register(unreadable, kind=window.installs.SOURCE)
    inspections = {
        gone_record.identifier: window.installs.missing(unavailable),
        empty_record.identifier: window.installs.missing(empty),
        private_record.identifier: window.installs.missing(unreadable),
    }
    made = window.BuildManager(True)
    qtbot.addWidget(made)
    made.set_records(chosen.installations, inspections, chosen.selections)

    assert "Unavailable" in made._items[gone_record.identifier].text()
    assert "Choose the folder again." in inspections[gone_record.identifier].problems[0].repair
    assert "Missing files" in made._items[empty_record.identifier].text()
    made._items[empty_record.identifier].listWidget().setCurrentItem(made._items[empty_record.identifier])
    assert made.relink_button.isEnabled()
    assert "cannot be read" in inspections[private_record.identifier].problems[0].message


def test_manager_restarts_with_registered_rows_and_visibility(qtbot, tmp_path: Path, starter: launch.Starter) -> None:
    source = make_source(tmp_path / "source")
    chosen = settings.Settings(manager_visible=True)
    record = chosen.register(source, kind=window.installs.SOURCE)
    settings.save(chosen)

    first = window.LauncherWindow(settings.load(), starter)
    qtbot.addWidget(first)
    first.show()
    first.close()
    reopened = window.LauncherWindow(settings.load(), starter)
    qtbot.addWidget(reopened)
    reopened.show()

    assert reopened.settings.manager_visible
    assert reopened.manager.content.isVisible()
    assert reopened.manager.source_list.count() == 1
    assert reopened.manager._items[record.identifier].text().startswith("source · Source")


def test_a_scan_reads_nearby_and_every_added_folder_and_nowhere_else(open_window, tmp_path: Path, monkeypatch) -> None:
    nearby = tmp_path / "nearby"
    monkeypatch.setattr(window, "nearby_folders", lambda: [nearby])
    made = open_window()
    added = [tmp_path / f"added-{number}" for number in range(window._MAX_MANAGER_ROOTS)]
    made.settings.manager_roots = [str(path) for path in added]
    made.settings.register(tmp_path / "elsewhere" / "source", kind=window.installs.SOURCE)

    assert made._manager_roots() == [nearby, *added]


def test_a_copy_found_by_a_scan_can_be_chosen_at_once(open_window, tmp_path: Path, qtbot) -> None:
    first = make_source(tmp_path / "first")
    made = open_window(development=first)
    selected = made.settings.selections[DEVELOPMENT]
    found = make_source(tmp_path / "added" / "found")
    made.settings.manager_roots = [str(tmp_path / "added")]

    made._rescan_manager()
    qtbot.waitUntil(lambda: made.manager.status.text().startswith("Scan complete"))

    identifier = made.settings.find(found).identifier
    for panel in made.panels.values():
        assert panel.installation_choice.findData(identifier) >= 0
    assert made.panels[DEVELOPMENT].installation_choice.currentData() == selected
    assert made.settings.selections == {DEVELOPMENT: selected}


def test_a_scan_does_not_describe_the_folder_a_copy_left_meanwhile(open_window, tmp_path: Path) -> None:
    before = make_source(tmp_path / "before", environment=False)
    after = make_source(tmp_path / "after")
    made = open_window(development=before)
    identifier = made.settings.selections[DEVELOPMENT]
    pending = []
    made._run = lambda work, callback: pending.append((work, callback))

    made._rescan_manager()
    read = pending[0][0]()
    made._commit_manager_relink(identifier, window.installs.inspect(after), None)
    pending[0][1](read)

    assert made.settings.installations[identifier].location == str(after)
    assert made._manager_inspections[identifier].root == after
    assert "Ready" in made.manager._items[identifier].text()


def test_closing_the_launcher_cancels_the_scan(open_window, monkeypatch, qtbot) -> None:
    made = open_window()
    entered, stopped = Event(), Event()

    def patient_discover(_folders, *, cancelled=None):
        entered.set()
        deadline = time.monotonic() + 5
        while not cancelled() and time.monotonic() < deadline:
            time.sleep(0.01)
        if cancelled():
            stopped.set()
        return []

    monkeypatch.setattr(window.installs, "discover", patient_discover)
    made._rescan_manager()
    qtbot.waitUntil(entered.is_set)

    made.close()

    assert stopped.is_set()


def test_the_manager_finds_a_copy_renamed_in_place(open_window, tmp_path: Path, qtbot, monkeypatch) -> None:
    made = open_window()
    lost = tmp_path / "copies" / "fpdb-old"
    record = made.settings.register(lost, kind=window.installs.SOURCE)
    renamed = make_source(tmp_path / "copies" / "fpdb-new")
    made._refresh_manager()
    item = made.manager._items[record.identifier]
    item.listWidget().setCurrentItem(item)
    monkeypatch.setattr(window.QInputDialog, "getItem", lambda *args: (args[3][0], True))

    made._relink_manager_installation(record.identifier)

    qtbot.waitUntil(lambda: made.settings.installations[record.identifier].location == str(renamed))


def test_a_build_assigned_by_the_manager_does_not_inherit_the_normal_data(open_window, tmp_path: Path, qtbot) -> None:
    source = make_source(tmp_path / "source")
    made = open_window(release=make_packaged(tmp_path / "release", describe="v3.12.0"), development=source)
    panel = made.panels[RELEASE]
    panel.normal_data.setChecked(True)

    made._assign_manager_installation(RELEASE, made.settings.selections[RELEASE])
    assert panel.normal_data.isChecked(), "the same build keeps the data chosen for it"
    qtbot.waitUntil(lambda: panel.installation is not None)
    made._assign_manager_installation(RELEASE, made.settings.selections[DEVELOPMENT])
    qtbot.waitUntil(lambda: panel.installation is not None and panel.installation.root == source)

    assert panel.wants_profile()


def test_manager_scan_preserves_custom_python_and_marks_removed_files(starter, tmp_path: Path, qtbot) -> None:
    inventory = tmp_path / "inventory"
    inventory.mkdir()
    source = make_source(inventory / "source")
    empty = inventory / "removed-build"
    empty.mkdir()
    custom_python = make_environment(tmp_path / "chosen-python")
    chosen = settings.Settings(manager_roots=[str(inventory)])
    record = chosen.register(source, kind=window.installs.SOURCE, interpreter=custom_python)
    missing_record = chosen.register(empty, kind=window.installs.SOURCE)
    made = window.LauncherWindow(chosen, starter)
    qtbot.addWidget(made)
    made.show()
    qtbot.waitUntil(made.check_button.isEnabled)

    made._rescan_manager()
    qtbot.waitUntil(lambda: made.manager.status.text().startswith("Scan complete"))

    saved = made.settings.installations[record.identifier]
    inspected = made._manager_inspections[record.identifier]
    assert saved.interpreter == str(custom_python)
    assert inspected.interpreter == custom_python
    assert "Ready" in made.manager._items[record.identifier].text()
    assert "Missing files" in made.manager._items[missing_record.identifier].text()


def test_manager_scan_refreshes_a_registered_build_outside_the_scanned_folders(starter, tmp_path: Path, qtbot) -> None:
    """Such a build is never rediscovered, yet its row is named and grouped after its registry record."""
    updated = make_packaged(tmp_path / "elsewhere" / "updated", describe="v3.12.0")
    unidentified = make_packaged(tmp_path / "elsewhere" / "unidentified", describe="v3.11.0")
    gone = tmp_path / "elsewhere" / "gone"
    chosen = settings.Settings()
    record = chosen.register(
        updated,
        kind=window.installs.PACKAGED,
        source_metadata={"version": "3.10.0", "revision": "0123456789abcdef"},
    )
    unknown = chosen.register(unidentified)
    gone_record = chosen.register(gone, kind=window.installs.PACKAGED, source_metadata={"version": "3.9.0"})
    made = window.LauncherWindow(chosen, starter)
    qtbot.addWidget(made)

    made._rescan_manager()
    qtbot.waitUntil(lambda: made.manager.status.text().startswith("Scan complete"))

    for shown in (made.settings.installations, settings.load().installations):
        assert shown[record.identifier].source_metadata["version"] == "3.12.0"
        assert not shown[record.identifier].source_metadata["revision"], "the old build's revision must not stay"
        assert shown[unknown.identifier].kind == window.installs.PACKAGED
        assert shown[gone_record.identifier] == gone_record, "a missing build keeps what was known of it"
    row = made.manager._items[record.identifier].text()
    assert "3.12.0" in row
    assert "0123456" not in row
    assert made.manager._items[unknown.identifier].listWidget() is made.manager.packaged_list
    assert made.settings.selections == {}


def test_manager_scan_does_not_replace_a_missing_saved_python_with_another_environment(
    starter, tmp_path: Path, qtbot
) -> None:
    source = make_source(tmp_path / "source")
    make_environment(source / "venv")
    missing_python = tmp_path / "deleted-python" / "bin" / "python"
    chosen = settings.Settings(manager_roots=[str(tmp_path)])
    record = chosen.register(source, kind=window.installs.SOURCE, interpreter=missing_python)
    made = window.LauncherWindow(chosen, starter)
    qtbot.addWidget(made)
    made.show()
    qtbot.waitUntil(made.check_button.isEnabled)

    made._rescan_manager()
    qtbot.waitUntil(lambda: made.manager.status.text().startswith("Scan complete"))

    saved = made.settings.installations[record.identifier]
    inspected = made._manager_inspections[record.identifier]
    assert saved.interpreter == str(missing_python)
    assert inspected.interpreter is None
    assert any("No Python environment" in check.message for check in inspected.checks)
    assert "Broken environment" in made.manager._items[record.identifier].text()


def test_folder_check_uses_saved_python_for_discovered_registered_installation(
    starter, tmp_path: Path, qtbot, monkeypatch
) -> None:
    source = make_source(tmp_path / "source")
    make_environment(source / "venv")
    missing_python = tmp_path / "deleted-python" / "bin" / "python"
    chosen = settings.Settings()
    record = chosen.register(source, kind=window.installs.SOURCE, interpreter=missing_python)
    monkeypatch.setattr(window, "nearby_folders", lambda: [tmp_path])
    inspected_on_worker = []
    inspect_registered = window._registered_inspection

    def track_thread(copy, interpreter):
        inspected_on_worker.append(current_thread() is not main_thread())
        return inspect_registered(copy, interpreter)

    monkeypatch.setattr(window, "_registered_inspection", track_thread)
    made = window.LauncherWindow(chosen, starter)
    qtbot.addWidget(made)
    made.show()
    qtbot.waitUntil(made.check_button.isEnabled)

    made.check_folders()
    qtbot.waitUntil(lambda: record.identifier in made._manager_inspections)

    saved = made.settings.installations[record.identifier]
    inspected = made._manager_inspections[record.identifier]
    assert saved.interpreter == str(missing_python)
    assert inspected.interpreter is None
    assert any("No Python environment" in check.message for check in inspected.checks)
    assert "Broken environment" in made.manager._items[record.identifier].text()
    assert inspected_on_worker == [True]


def test_manager_scan_does_not_restore_python_changed_during_scan(starter, tmp_path: Path, qtbot, monkeypatch) -> None:
    source = make_source(tmp_path / "source")
    original_python = make_environment(tmp_path / "original-python")
    changed_python = make_environment(tmp_path / "changed-python")
    chosen = settings.Settings(manager_roots=[str(tmp_path)])
    record = chosen.register(source, kind=window.installs.SOURCE, interpreter=original_python)
    made = window.LauncherWindow(chosen, starter)
    qtbot.addWidget(made)
    entered, release = Event(), Event()

    def blocked_discover(_folders, *, cancelled=None):
        assert cancelled is not None
        entered.set()
        assert release.wait(5)
        found = window.installs.inspect(source)
        assert found is not None
        return [found]

    monkeypatch.setattr(window.installs, "discover", blocked_discover)
    made._rescan_manager()
    qtbot.waitUntil(entered.is_set)
    made.settings.register(source, kind=window.installs.SOURCE, interpreter=changed_python)
    release.set()
    qtbot.waitUntil(lambda: made.manager.status.text().startswith("Scan complete"))

    assert made.settings.installations[record.identifier].interpreter == str(changed_python)


def test_manager_keeps_distinct_case_sensitive_installations(open_window, tmp_path: Path, qtbot) -> None:
    inventory = tmp_path / "inventory"
    inventory.mkdir()
    upper = make_source(inventory / "FPDB")
    lower = inventory / "fpdb"
    if lower.exists():
        pytest.skip("the test volume is case-insensitive")
    make_source(lower)
    made = open_window()
    made.settings.manager_roots = [str(inventory)]

    made._rescan_manager()
    qtbot.waitUntil(lambda: made.manager.status.text().startswith("Scan complete"))

    roots = {Path(record.location) for record in made.settings.installations.values()}
    assert upper in roots
    assert lower in roots


def test_build_manager_enter_shows_target_without_starting_a_build(
    open_window, tmp_path: Path, starter: launch.Starter
) -> None:
    source = make_source(tmp_path / "inventory" / "source")
    made = open_window(development=source)
    identifier = made.settings.selections[DEVELOPMENT]
    made.manager.toggle.click()
    item = made.manager._items[identifier]
    item.listWidget().setCurrentItem(item)
    item.listWidget().setFocus()

    QTest.keyClick(item.listWidget(), Qt.Key.Key_Return)

    assert "Target:" in made.message.text()
    assert str(source) in made.message.text()
    assert not starter.instances


def test_selecting_an_outer_archive_folder_saves_the_inspected_install_root(open_window, tmp_path: Path) -> None:
    root = make_packaged(tmp_path / "archive" / "fpdb-3", describe="v3.12.0")

    open_window(release=root.parent)
    restored = settings.load()

    assert restored.folders[RELEASE] == str(root)
    assert restored.installations[restored.selections[RELEASE]].location == str(root)
    assert len(restored.installations) == 1


def test_selecting_an_outer_archive_folder_restores_known_python(qtbot, starter, tmp_path: Path) -> None:
    root = make_source(tmp_path / "archive" / "fpdb-3")
    custom_python = Path(sys.executable)
    registry = settings.Settings()
    record = registry.register(root, kind=window.installs.SOURCE, interpreter=custom_python)
    chosen = settings.Settings(
        folders={DEVELOPMENT: str(root.parent)},
        installations=registry.installations,
        selections={DEVELOPMENT: record.identifier},
    )
    made = window.LauncherWindow(chosen, starter)
    qtbot.addWidget(made)
    made.show()
    qtbot.waitUntil(made.check_button.isEnabled)

    restored = settings.load()
    assert restored.folders[DEVELOPMENT] == str(root)
    assert restored.installations[record.identifier].interpreter == str(custom_python)
    assert restored.interpreters[DEVELOPMENT] == str(custom_python)
    assert made.panels[DEVELOPMENT].installation is not None
    assert made.panels[DEVELOPMENT].installation.interpreter == custom_python


def test_the_data_is_named_before_the_click(open_window, tmp_path: Path) -> None:
    made = open_window(release=make_packaged(tmp_path / "build"), development=make_source(tmp_path / "source"))

    assert "~/.fpdb" in made.panels[RELEASE].data_label.text()
    assert "read and change your own" in made.panels[RELEASE].data_label.text()
    assert str(profiles.profile(DEVELOPMENT).data) in made.panels[DEVELOPMENT].data_label.text()


def test_opening_one(open_window, starter: launch.Starter, tmp_path: Path, qtbot) -> None:
    made = open_window(development=make_source(tmp_path / "source"))
    panel = made.panels[DEVELOPMENT]

    qtbot.mouseClick(panel.open_button, Qt.MouseButton.LeftButton)

    qtbot.waitUntil(lambda: starter.running(DEVELOPMENT))
    assert starter.running(DEVELOPMENT)
    assert starter.instances[DEVELOPMENT].plan.profile == profiles.profile(DEVELOPMENT)
    assert not panel.open_button.isEnabled()
    assert not panel.normal_data.isEnabled()
    _end(starter.instances[DEVELOPMENT], 3)
    made.refresh_states()
    assert "Ended with an error" in panel.state_label.text()
    assert str(starter.instances[DEVELOPMENT].plan.log) in panel.state_label.text()
    assert "test profile “development”" in panel.state_label.text()
    assert panel.open_button.isEnabled()


def test_long_texts_are_not_cut(open_window, tmp_path: Path, qtbot) -> None:
    deep = tmp_path / ("a long folder name " * 6).strip() / ("and another one " * 6).strip()
    made = open_window(release=tmp_path / "gone", development=make_source(deep, environment=False))
    made.resize(made.minimumSizeHint())
    qtbot.wait(50)

    for panel in made.panels.values():
        for label in (panel.path_label, panel.checks_label, panel.data_label):
            assert label.height() >= label.heightForWidth(label.width()), label.text()


def _in_sight(made: window.LauncherWindow, widget: QWidget) -> bool:
    """All of it is inside the part of the page that shows."""
    viewport = made.scroll.viewport()
    return viewport.rect().contains(QRect(widget.mapTo(viewport, QPoint(0, 0)), widget.size()))


def _with_both_copies(open_window, tmp_path: Path, qtbot) -> window.LauncherWindow:
    made = open_window(
        release=make_packaged(tmp_path / "release", describe="v3.12.0"), development=make_source(tmp_path / "source")
    )
    made.resize(920, 700)
    qtbot.wait(50)
    return made


def test_opening_the_manager_does_not_squeeze_the_two_copies(open_window, tmp_path: Path, qtbot) -> None:
    made = _with_both_copies(open_window, tmp_path, qtbot)
    shown = made.scroll.viewport().height()

    made.manager.toggle.click()
    qtbot.waitUntil(lambda: made.scroll.verticalScrollBar().value() > 0)

    assert (made.width(), made.height()) == (920, 700)
    assert made.scroll.viewport().height() == shown
    assert _in_sight(made, made.manager.filter)
    assert _in_sight(made, made.manager.use_a_button)
    made.scroll.verticalScrollBar().setValue(0)
    for panel in made.panels.values():
        assert panel.height() >= panel.heightForWidth(panel.width())
        assert _in_sight(made, panel.open_button)

    opened = made.scroll.verticalScrollBar().maximum()
    made.manager.toggle.click()
    # Not the exact height of before: Qt may keep a scroll bar that the page only just needs beside it.
    qtbot.waitUntil(lambda: made.scroll.verticalScrollBar().maximum() < opened - made.manager.source_list.height())


def test_the_managers_button_never_scrolls_out_of_sight(open_window, tmp_path: Path, qtbot) -> None:
    """On macOS the page is taller than the first window, and nothing there says that it scrolls."""
    made = _with_both_copies(open_window, tmp_path, qtbot)
    made.resize(920, 480)
    qtbot.wait(50)
    toggle = made.manager.toggle
    assert made.scroll.verticalScrollBar().maximum() > 0

    for _ in range(3):
        assert toggle.visibleRegion().boundingRect() == toggle.rect()
        toggle.click()
        qtbot.wait(50)


def test_a_manager_left_open_starts_with_the_two_copies_in_sight(qtbot, starter: launch.Starter, tmp_path) -> None:
    source = make_source(tmp_path / "source")
    chosen = settings.Settings(folders={RELEASE: str(source), DEVELOPMENT: str(source)}, manager_visible=True)
    made = window.LauncherWindow(chosen, starter)
    qtbot.addWidget(made)
    made.show()
    qtbot.waitUntil(made.check_button.isEnabled)
    qtbot.wait(50)

    assert all(_in_sight(made, panel.open_button) for panel in made.panels.values())


def test_the_managers_buttons_stay_in_place_when_a_copy_is_chosen(open_window, tmp_path: Path, qtbot) -> None:
    made = _with_both_copies(open_window, tmp_path, qtbot)
    made.manager.toggle.click()
    qtbot.waitUntil(lambda: made.scroll.verticalScrollBar().value() > 0)
    before = made.manager.use_a_button.mapTo(made, QPoint(0, 0))
    opened = made.scroll.verticalScrollBar().maximum()

    made.manager.source_list.setCurrentRow(0)
    # Qt lays the page out in several passes: the longer details are in place once the page has grown.
    qtbot.waitUntil(lambda: made.scroll.verticalScrollBar().maximum() > opened)

    assert made.manager.use_a_button.isEnabled()
    assert made.manager.use_a_button.mapTo(made, QPoint(0, 0)) == before


def test_the_manager_does_not_change_the_size_of_the_window(open_window, tmp_path: Path, qtbot) -> None:
    made = _with_both_copies(open_window, tmp_path, qtbot)
    made.resize(700, 700)
    made.manager.toggle.click()
    made.manager.filter.setText("nothing has this name")
    qtbot.wait(50)

    assert (made.width(), made.height()) == (700, 700)
    assert made.scroll.horizontalScrollBar().maximum() == 0


@pytest.mark.parametrize("size", [(960, 540), (683, 768), (1920, 1080)], ids=["half height", "half width", "full"])
def test_every_action_is_a_scroll_away_whatever_the_window(open_window, tmp_path: Path, qtbot, size) -> None:
    made = _with_both_copies(open_window, tmp_path, qtbot)
    made.resize(*size)
    qtbot.wait(50)
    before = made.size()
    manager = made.manager
    launches = [panel.open_button for panel in made.panels.values()]

    for shown in (launches, [*launches, manager.filter, manager.rescan_button, manager.use_a_button]):
        for widget in shown:
            made.scroll.ensureWidgetVisible(widget, 0, 0)
            assert _in_sight(made, widget)
        assert made.scroll.horizontalScrollBar().maximum() == 0
        assert manager.toggle.visibleRegion().boundingRect() == manager.toggle.rect()
        if not manager.toggle.isChecked():
            manager.toggle.click()
            qtbot.waitUntil(lambda: manager.height() >= manager.minimumSizeHint().height())

    assert made.size() == before


def test_an_empty_list_says_so_in_the_colour_of_the_other_texts(qtbot) -> None:
    made = window.BuildManager(visible=True)
    qtbot.addWidget(made)
    made.show()
    made.filter.setText("zzz")

    readable = made.details.palette().color(made.details.foregroundRole())
    for label in (made.source_empty, made.packaged_empty):
        assert "No installations match" in label.text()
        assert label.palette().color(label.foregroundRole()) == readable


def test_opening_both_uses_two_test_profiles(open_window, starter: launch.Starter, tmp_path: Path, qtbot) -> None:
    made = open_window(release=make_packaged(tmp_path / "build"), development=make_source(tmp_path / "source"))
    made.panels[DEVELOPMENT].normal_data.setChecked(True)

    qtbot.mouseClick(made.both_button, Qt.MouseButton.LeftButton)

    qtbot.waitUntil(lambda: len(starter.instances) == 2)
    assert {slot: instance.plan.profile for slot, instance in starter.instances.items()} == {
        slot: profiles.profile(slot) for slot in settings.SLOTS
    }
    assert made.panels[DEVELOPMENT].normal_data.isChecked(), "the choice for a single start is kept"
    assert not made.both_button.isEnabled()
    assert not made.reset_button.isEnabled()


def test_registered_builds_can_fill_either_slot_and_the_same_build_can_fill_both(
    open_window, starter: launch.Starter, tmp_path: Path, qtbot
) -> None:
    source = make_source(tmp_path / "source")
    packaged = make_packaged(tmp_path / "release", describe="v3.12.0")
    made = open_window(release=source, development=packaged)
    source_id = made.settings.selections[RELEASE]
    packaged_id = made.settings.selections[DEVELOPMENT]
    panel_a, panel_b = made.panels[RELEASE], made.panels[DEVELOPMENT]

    panel_a.installation_choice.setCurrentIndex(panel_a.installation_choice.findData(packaged_id))
    qtbot.waitUntil(lambda: panel_a.installation is not None and panel_a.installation.kind == window.installs.PACKAGED)
    panel_b.installation_choice.setCurrentIndex(panel_b.installation_choice.findData(source_id))
    qtbot.waitUntil(lambda: panel_b.installation is not None and panel_b.installation.kind == window.installs.SOURCE)

    assert panel_a.installation_choice.currentData() == packaged_id
    assert panel_b.installation_choice.currentData() == source_id
    assert not panel_a.python_button.isVisible()
    assert panel_b.python_button.isVisible()
    assert panel_a.runtime_label.text().startswith("Bundled application:")
    assert panel_b.runtime_label.text().startswith("Python:")

    panel_a.installation_choice.setCurrentIndex(panel_a.installation_choice.findData(source_id))
    qtbot.waitUntil(lambda: panel_a.installation is not None and panel_a.installation.kind == window.installs.SOURCE)
    assert panel_a.installation.kind == panel_b.installation.kind == window.installs.SOURCE

    panel_b.installation_choice.setCurrentIndex(panel_b.installation_choice.findData(packaged_id))
    qtbot.waitUntil(lambda: panel_b.installation is not None and panel_b.installation.kind == window.installs.PACKAGED)
    assert panel_a.installation.kind == window.installs.SOURCE
    assert panel_b.installation.kind == window.installs.PACKAGED

    panel_a.installation_choice.setCurrentIndex(panel_a.installation_choice.findData(packaged_id))
    qtbot.waitUntil(lambda: panel_a.installation is not None and panel_a.installation.kind == window.installs.PACKAGED)
    assert made.settings.selections == {RELEASE: packaged_id, DEVELOPMENT: packaged_id}

    qtbot.mouseClick(made.both_button, Qt.MouseButton.LeftButton)

    qtbot.waitUntil(lambda: len(starter.instances) == 2)
    assert [instance.plan.installation.root for instance in starter.instances.values()] == [packaged, packaged]
    assert [instance.plan.profile for instance in starter.instances.values()] == [
        profiles.profile(RELEASE),
        profiles.profile(DEVELOPMENT),
    ]
    for instance in starter.instances.values():
        _end(instance, 0)
    made.refresh_states()

    panel_a.installation_choice.setCurrentIndex(panel_a.installation_choice.findData(source_id))
    qtbot.waitUntil(lambda: panel_a.installation is not None and panel_a.installation.kind == window.installs.SOURCE)
    panel_b.installation_choice.setCurrentIndex(panel_b.installation_choice.findData(source_id))
    qtbot.waitUntil(lambda: panel_b.installation is not None and panel_b.installation.kind == window.installs.SOURCE)
    assert panel_a.python_button.isVisible()
    assert panel_b.python_button.isVisible()
    assert panel_a.runtime_label.text().startswith("Python:")

    qtbot.mouseClick(made.both_button, Qt.MouseButton.LeftButton)

    qtbot.waitUntil(
        lambda: [instance.plan.installation.root for instance in starter.instances.values()] == [source, source]
    )
    assert [instance.plan.installation.root for instance in starter.instances.values()] == [source, source]


def test_two_different_compatible_releases_can_be_compared(
    open_window, starter: launch.Starter, tmp_path: Path, qtbot
) -> None:
    first = make_packaged(tmp_path / "release-one", describe="v3.12.0")
    second = make_packaged(tmp_path / "release-two", describe="v3.13.0")
    development = make_source(tmp_path / "development")
    made = open_window(release=first, development=development)
    second_record = made.settings.register(second, kind=window.installs.PACKAGED)
    for slot, panel in made.panels.items():
        panel.show_installations(made.settings.installations, made.settings.selections.get(slot))

    panel_b = made.panels[DEVELOPMENT]
    panel_b.installation_choice.setCurrentIndex(panel_b.installation_choice.findData(second_record.identifier))
    qtbot.waitUntil(lambda: panel_b.installation is not None and panel_b.installation.root == second)
    qtbot.mouseClick(made.both_button, Qt.MouseButton.LeftButton)

    qtbot.waitUntil(lambda: len(starter.instances) == 2)
    assert [instance.plan.installation.root for instance in starter.instances.values()] == [first, second]
    assert [instance.plan.profile for instance in starter.instances.values()] == [
        profiles.profile(RELEASE),
        profiles.profile(DEVELOPMENT),
    ]


@pytest.mark.parametrize("order", [(RELEASE, DEVELOPMENT), (DEVELOPMENT, RELEASE)])
def test_a_release_and_a_source_copy_start_together_in_either_order(
    open_window, starter: launch.Starter, tmp_path: Path, qtbot, order: tuple[str, str]
) -> None:
    packaged = make_packaged(tmp_path / "release", describe="v3.12.0")
    source = make_source(tmp_path / "source")
    expected = dict(zip(order, (packaged, source), strict=True))
    made = open_window(**expected)

    qtbot.mouseClick(made.both_button, Qt.MouseButton.LeftButton)

    qtbot.waitUntil(lambda: len(starter.instances) == 2)
    assert {slot: each.plan.installation.root for slot, each in starter.instances.items()} == expected
    assert {slot: each.plan.profile for slot, each in starter.instances.items()} == {
        slot: profiles.profile(slot) for slot in expected
    }


def test_a_launch_being_checked_is_not_asked_for_twice(open_window, starter: launch.Starter, tmp_path: Path) -> None:
    """The timer refreshes the buttons every second: it must not offer what is already on its way."""
    made = open_window(
        release=make_packaged(tmp_path / "a", describe="v3.12.0"), development=make_source(tmp_path / "b")
    )
    pending = []
    made._run = lambda work, callback: pending.append((work, callback))
    open_a, open_b = (made.panels[slot].open_button for slot in (RELEASE, DEVELOPMENT))

    made.open_one(RELEASE)
    made.refresh_states()
    assert not open_a.isEnabled()
    assert open_b.isEnabled()
    assert not made.both_button.isEnabled()
    made.open_one(RELEASE)
    made.open_both()
    assert len(pending) == 1
    pending[0][1](pending[0][0]())
    assert list(starter.instances) == [RELEASE]
    _end(starter.instances[RELEASE], 0)
    made.refresh_states()

    made.open_both()
    made.refresh_states()
    assert not open_a.isEnabled()
    assert not open_b.isEnabled()
    assert not made.both_button.isEnabled()
    pending[1][1](pending[1][0]())
    assert len(starter.instances) == 2


def test_a_dropped_launch_leaves_no_button_for_a_build_not_read_yet(open_window, tmp_path: Path) -> None:
    made = open_window(development=make_source(tmp_path / "source"))
    pending = []
    made._run = lambda work, callback: pending.append((work, callback))
    made.open_one(DEVELOPMENT)
    plan = pending[0][0]()
    made._selection_generation[DEVELOPMENT] += 1
    made.panels[DEVELOPMENT].show_installation(None)

    pending[0][1](plan)

    assert not made.panels[DEVELOPMENT].open_button.isEnabled()


def test_changing_b_does_not_drop_the_launch_of_a(open_window, starter: launch.Starter, tmp_path: Path) -> None:
    made = open_window(
        release=make_packaged(tmp_path / "a", describe="v3.12.0"), development=make_source(tmp_path / "b")
    )
    other = made.settings.register(make_source(tmp_path / "c"), kind=window.installs.SOURCE)
    panel_b = made.panels[DEVELOPMENT]
    panel_b.show_installations(made.settings.installations, made.settings.selections.get(DEVELOPMENT))
    pending = []
    made._run = lambda work, callback: pending.append((work, callback))

    made.open_one(RELEASE)
    plan = pending[0][0]()
    panel_b.installation_choice.setCurrentIndex(panel_b.installation_choice.findData(other.identifier))
    pending[1][1](pending[1][0]())
    pending[0][1](plan)

    assert list(starter.instances) == [RELEASE]


def test_a_check_that_finds_another_build_drops_its_pending_launch(
    open_window, starter: launch.Starter, tmp_path: Path
) -> None:
    release = make_packaged(tmp_path / "a", describe="v3.12.0")
    made = open_window(release=release, development=make_source(tmp_path / "b"))
    pending = []
    made._run = lambda work, callback: pending.append((work, callback))

    made.open_one(RELEASE)
    plan = pending[0][0]()
    made.check_folders((DEVELOPMENT,))
    (release / "fpdb").unlink()
    pending[1][1](pending[1][0]())
    pending[0][1](plan)

    assert not starter.instances
    assert "changed while it was checked" in made.message.text()


def test_another_build_does_not_inherit_the_normal_data(open_window, tmp_path: Path, qtbot) -> None:
    source = make_source(tmp_path / "source")
    made = open_window(release=make_packaged(tmp_path / "release", describe="v3.12.0"), development=source)
    panel = made.panels[RELEASE]
    panel.normal_data.setChecked(True)

    panel.installation_choice.setCurrentIndex(panel.installation_choice.findData(made.settings.selections[DEVELOPMENT]))
    qtbot.waitUntil(lambda: panel.installation is not None and panel.installation.root == source)

    assert panel.wants_profile()
    assert RELEASE in settings.load().test_profiles
    assert "Copy A now uses its test profile" in made.message.text()


def test_a_folder_chosen_by_hand_does_not_inherit_the_normal_data(
    open_window, starter: launch.Starter, tmp_path: Path, qtbot, monkeypatch
) -> None:
    source = make_source(tmp_path / "source")
    made = open_window(release=make_packaged(tmp_path / "release", describe="v3.12.0"))
    panel = made.panels[RELEASE]
    panel.normal_data.setChecked(True)
    monkeypatch.setattr(window.QFileDialog, "getExistingDirectory", lambda *_args: str(source))

    qtbot.mouseClick(panel.choose_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: panel.installation is not None and panel.installation.root == source)

    assert panel.wants_profile()
    assert RELEASE in settings.load().test_profiles
    assert "Copy A now uses its test profile" in made.message.text()
    qtbot.mouseClick(panel.open_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: RELEASE in starter.instances)
    assert starter.instances[RELEASE].plan.profile == profiles.profile(RELEASE)


def test_the_previous_build_cannot_open_while_a_chosen_folder_is_read(open_window, tmp_path: Path) -> None:
    made = open_window(release=make_packaged(tmp_path / "release", describe="v3.12.0"))
    pending = []
    made._run = lambda work, callback: pending.append((work, callback))

    made.use_folder(RELEASE, str(make_source(tmp_path / "source")))

    assert made.panels[RELEASE].installation is None
    assert not made.panels[RELEASE].open_button.isEnabled()
    pending[0][1](pending[0][0]())
    assert made.panels[RELEASE].open_button.isEnabled()


def test_choosing_the_same_folder_again_keeps_the_data_choice(open_window, tmp_path: Path, qtbot) -> None:
    release = make_packaged(tmp_path / "release", describe="v3.12.0")
    made = open_window(release=release)
    panel = made.panels[RELEASE]
    panel.normal_data.setChecked(True)

    made.use_folder(RELEASE, str(release))
    qtbot.waitUntil(panel.open_button.isEnabled)

    assert not panel.wants_profile()


def test_a_relinked_folder_does_not_inherit_the_normal_data_on_either_side(open_window, tmp_path: Path, qtbot) -> None:
    """What is offered for a lost folder is any copy of its kind, not proof of the same build."""
    lost = tmp_path / "before" / "source"
    moved = make_source(tmp_path / "empty" / "other")
    made = open_window(release=lost, development=lost)
    for panel in made.panels.values():
        panel.normal_data.setChecked(True)

    made.use_folder(DEVELOPMENT, str(moved), relink_identifier=made.settings.selections[DEVELOPMENT])
    qtbot.waitUntil(lambda: all(panel.open_button.isEnabled() for panel in made.panels.values()))

    assert all(panel.wants_profile() for panel in made.panels.values())
    assert settings.load().test_profiles == [RELEASE, DEVELOPMENT]
    assert "Copy A now uses" in made.message.text()
    assert "Copy B now uses" in made.message.text()


def _describe(release: Path, describe: str) -> None:
    """Another build unpacked over the one in this folder."""
    provenance = release / "_internal" / "fpdb_3_legacy" / "build_provenance.py"
    provenance.write_text(f'BUILD_PROVENANCE = {{"describe": "{describe}"}}\n', encoding="utf-8")


@pytest.mark.parametrize(
    ("describe", "protected"),
    [("v3.13.0", False), ("v3.12.0-5-gabcdef1", True)],
    ids=["upgraded release", "development build"],
)
@pytest.mark.parametrize("again", ["check", "choose"])
def test_a_development_build_put_in_the_folder_of_a_release_does_not_inherit_the_normal_data(
    open_window, tmp_path: Path, qtbot, describe: str, protected: bool, again: str
) -> None:
    release = make_packaged(tmp_path / "release", describe="v3.12.0")
    made = open_window(release=release)
    panel = made.panels[RELEASE]
    panel.normal_data.setChecked(True)
    _describe(release, describe)

    if again == "check":
        made.check_folders()
    else:
        made.use_folder(RELEASE, str(release))
    qtbot.waitUntil(made.check_button.isEnabled)

    assert panel.wants_profile() is protected
    assert ("Copy A now uses its test profile" in made.message.text()) is protected


def test_a_build_swapped_just_before_opening_does_not_inherit_the_normal_data(
    open_window, starter: launch.Starter, tmp_path: Path, qtbot
) -> None:
    release = make_packaged(tmp_path / "release", describe="v3.12.0")
    made = open_window(release=release)
    panel = made.panels[RELEASE]
    panel.normal_data.setChecked(True)
    _describe(release, "v3.12.0-5-gabcdef1")

    made.open_one(RELEASE)
    qtbot.waitUntil(lambda: "changed since it was checked" in made.message.text())

    assert not starter.instances
    assert panel.wants_profile()
    assert "Copy A now uses its test profile" in made.message.text()

    panel.normal_data.setChecked(True)
    made.check_folders()
    qtbot.waitUntil(made.check_button.isEnabled)
    assert not panel.wants_profile(), "chosen for this build, and kept"


def test_a_swapped_build_leaves_the_normal_data_on_both_sides_that_use_it(
    open_window, starter: launch.Starter, tmp_path: Path, qtbot
) -> None:
    """Opening one side refreshes the record that the other one shares."""
    release = make_packaged(tmp_path / "release", describe="v3.12.0")
    made = open_window(release=release, development=release)
    for panel in made.panels.values():
        panel.normal_data.setChecked(True)
    _describe(release, "v3.12.0-5-gabcdef1")

    made.open_one(RELEASE)
    qtbot.waitUntil(lambda: "changed since it was checked" in made.message.text())

    assert settings.load().test_profiles == [RELEASE, DEVELOPMENT]
    assert "Copy B now uses its test profile" in made.message.text()

    # Copy B still shows the release: normal data chosen now is not chosen for the new build.
    panel_b = made.panels[DEVELOPMENT]
    panel_b.normal_data.setChecked(True)
    made.open_one(DEVELOPMENT)
    qtbot.waitUntil(lambda: "Copy B changed since it was checked" in made.message.text())
    assert panel_b.wants_profile()
    assert not starter.instances


def test_a_manager_scan_that_finds_a_swapped_build_leaves_the_normal_data(open_window, tmp_path: Path, qtbot) -> None:
    """The scan refreshes the record: a restart would have nothing left to compare the build with."""
    release = make_packaged(tmp_path / "release", describe="v3.12.0")
    made = open_window(release=release)
    made.panels[RELEASE].normal_data.setChecked(True)
    _describe(release, "v3.12.0-5-gabcdef1")

    made._rescan_manager()
    qtbot.waitUntil(lambda: made._manager_cancel is None)

    assert RELEASE in settings.load().test_profiles
    assert "Copy A now uses its test profile" in made.message.text()


@pytest.mark.parametrize("read", [True, False], ids=["read", "not read yet"])
def test_a_manager_relink_does_not_inherit_the_normal_data(open_window, tmp_path: Path, read: bool) -> None:
    source = make_source(tmp_path / "source")
    other = window.installs.inspect(make_source(tmp_path / "other"))
    assert other is not None
    made = open_window(development=source)
    panel = made.panels[DEVELOPMENT]
    panel.normal_data.setChecked(True)
    if not read:
        panel.show_installation(None)
    pending: list = []
    made._run = lambda work, callback: pending.append((work, callback))

    made._commit_manager_relink(made.settings.selections[DEVELOPMENT], other, other.interpreter)

    assert panel.wants_profile()
    assert panel.installation is None, "the previous build cannot open while the folder is read"
    assert not panel.open_button.isEnabled()
    pending[0][1](pending[0][0]())
    assert panel.installation is not None
    assert panel.installation.root == other.root
    assert "Copy B now uses its test profile" in made.message.text()


def test_a_manager_assignment_replaces_the_comparison_shown(open_window, tmp_path: Path) -> None:
    made, pending = _asked_window(open_window, tmp_path)
    made._compare_with_upstream()
    work, callback = pending.pop()
    callback(work())
    other = made.settings.register(make_source(tmp_path / "source"), kind=window.installs.SOURCE)

    made._assign_manager_installation(RELEASE, other.identifier)

    assert "This copy is 3.12.0" not in made.updates_label.text()


def test_another_copy_found_beside_the_launcher_does_not_inherit_the_normal_data(
    open_window, tmp_path: Path, qtbot
) -> None:
    """A side that was never chosen shows what is nearby, which can change between two checks."""
    first = make_source(tmp_path / "empty" / "a")
    second = make_source(tmp_path / "empty" / "b")
    made = open_window()
    panel = made.panels[DEVELOPMENT]
    assert panel.installation is not None
    shown = panel.installation.root
    panel.normal_data.setChecked(True)

    made.check_folders()
    qtbot.waitUntil(made.check_button.isEnabled)
    assert not panel.wants_profile(), "the same copy keeps the choice"

    shutil.rmtree(shown)
    made.check_folders()
    qtbot.waitUntil(made.check_button.isEnabled)

    assert panel.installation.root == ({first, second} - {shown}).pop()
    assert panel.wants_profile()


@pytest.mark.parametrize("slot", [RELEASE, DEVELOPMENT])
@pytest.mark.parametrize("make", [make_packaged, make_source])
def test_a_moved_build_of_unknown_kind_is_found_from_either_side(
    open_window, tmp_path: Path, monkeypatch, slot: str, make
) -> None:
    """A folder already missing when it was first registered never told the registry what it held."""
    lost = tmp_path / "before" / "build"
    made = open_window(**{slot: lost})
    assert made.settings.installations[made.settings.selections[slot]].kind == window.installs.UNKNOWN
    moved = make(tmp_path / "empty" / "build")
    pending = []
    made._run = lambda work, callback: pending.append((work, callback))
    monkeypatch.setattr(window.QInputDialog, "getItem", lambda *args: (args[3][0], True))

    made._find_moved(slot)
    pending[0][1](pending[0][0]())
    pending[1][1](pending[1][0]())

    assert made.panels[slot].installation is not None
    assert made.panels[slot].installation.root == moved
    assert made.settings.installations[made.settings.selections[slot]].kind != window.installs.UNKNOWN


def test_changing_b_does_not_change_a_running_target(
    open_window, starter: launch.Starter, tmp_path: Path, qtbot
) -> None:
    first = make_source(tmp_path / "first")
    second = make_source(tmp_path / "second")
    third = make_packaged(tmp_path / "third", describe="v3.12.0")
    made = open_window(release=first, development=second)
    made.panels[RELEASE].test_profile.setChecked(True)
    running_a = made.plan(RELEASE)
    made.open_one(RELEASE)
    qtbot.waitUntil(lambda: RELEASE in starter.instances)
    selected = made.settings.register(third, kind=window.installs.PACKAGED)
    panel_b = made.panels[DEVELOPMENT]
    panel_b.show_installations(made.settings.installations, made.settings.selections.get(DEVELOPMENT))

    panel_b.installation_choice.setCurrentIndex(panel_b.installation_choice.findData(selected.identifier))
    qtbot.waitUntil(lambda: panel_b.installation is not None and panel_b.installation.root == third)

    assert starter.instances[RELEASE].plan.installation.root == running_a.installation.root == first
    assert starter.instances[RELEASE].plan.profile == running_a.profile == profiles.profile(RELEASE)


def test_a_folder_scan_cannot_overwrite_a_newer_registered_selection(open_window, tmp_path: Path, monkeypatch) -> None:
    first = make_source(tmp_path / "first")
    second = make_source(tmp_path / "second")
    made = open_window(release=first, development=second)
    panel = made.panels[RELEASE]
    first_id = made.settings.selections[RELEASE]
    second_id = made.settings.selections[DEVELOPMENT]
    callbacks = []
    monkeypatch.setattr(made, "_run", lambda _work, callback: callbacks.append(callback))

    made.check_folders()
    panel.installation_choice.setCurrentIndex(panel.installation_choice.findData(second_id))
    old_installation = window.installs.inspect(first)
    assert old_installation is not None
    callbacks[0]({RELEASE: old_installation})

    assert made.settings.selections[RELEASE] == second_id
    assert panel.installation_choice.currentData() == second_id
    assert panel.installation is None, "the previous build cannot launch while the new selection is checked"
    assert not panel.open_button.isEnabled()
    assert len(callbacks) == 2
    assert first_id != second_id


def test_launch_rechecks_that_the_selected_build_is_still_available(open_window, tmp_path: Path, qtbot) -> None:
    packaged = make_packaged(tmp_path / "release", describe="v3.12.0")
    made = open_window(release=packaged)
    (packaged / "fpdb").unlink()

    made.open_one(RELEASE)

    qtbot.waitUntil(lambda: "no longer a usable FPDB installation" in made.message.text())
    assert not made.starter.instances
    assert "no longer a usable FPDB installation" in made.message.text()


def test_launch_refuses_a_build_that_changed_since_it_was_checked(open_window, tmp_path: Path, monkeypatch) -> None:
    original = make_source(tmp_path / "original")
    replacement = make_source(tmp_path / "replacement")
    made = open_window(development=original)
    replacement_installation = window.installs.inspect(replacement)
    assert replacement_installation is not None
    monkeypatch.setattr(window.installs, "inspect", lambda *_args: replacement_installation)

    with pytest.raises(launch.LaunchRefusedError, match="changed since it was checked") as error:
        made.plan(DEVELOPMENT)
    assert error.value.installation == replacement_installation


def test_prelaunch_result_is_discarded_after_the_selected_build_changes(open_window, tmp_path: Path) -> None:
    first = make_source(tmp_path / "first")
    second = make_packaged(tmp_path / "second", describe="v3.12.0")
    made = open_window(development=first)
    second_record = made.settings.register(second, kind=window.installs.PACKAGED)
    pending = []
    made._run = lambda work, callback: pending.append((work, callback))

    made.open_one(DEVELOPMENT)
    plan = pending[0][0]()
    panel = made.panels[DEVELOPMENT]
    panel.show_installations(made.settings.installations, made.settings.selections.get(DEVELOPMENT))
    panel.installation_choice.setCurrentIndex(panel.installation_choice.findData(second_record.identifier))
    pending[0][1](plan)

    assert not made.starter.instances
    assert "changed while it was checked" in made.message.text()


def test_prelaunch_result_is_discarded_after_the_data_choice_changes(open_window, tmp_path: Path) -> None:
    made = open_window(development=make_source(tmp_path / "source"))
    pending = []
    made._run = lambda work, callback: pending.append((work, callback))

    made.open_one(DEVELOPMENT)
    plan = pending[0][0]()
    panel = made.panels[DEVELOPMENT]
    if panel.wants_profile():
        panel.normal_data.setChecked(True)
    else:
        panel.test_profile.setChecked(True)
    pending[0][1](plan)

    assert not made.starter.instances
    assert "data choice" in made.message.text()


def test_prelaunch_result_is_discarded_after_a_folder_rescan_starts(open_window, tmp_path: Path) -> None:
    made = open_window(development=make_source(tmp_path / "source"))
    pending = []
    made._run = lambda work, callback: pending.append((work, callback))

    made.open_one(DEVELOPMENT)
    plan = pending[0][0]()
    made.check_folders()
    pending[0][1](plan)

    assert not made.starter.instances
    assert "changed while it was checked" in made.message.text()


def test_changed_build_inspection_updates_the_panel_on_the_gui_callback(
    open_window, tmp_path: Path, monkeypatch
) -> None:
    original = make_source(tmp_path / "original")
    replacement = make_source(tmp_path / "replacement")
    made = open_window(development=original)
    replacement_installation = window.installs.inspect(replacement)
    assert replacement_installation is not None
    monkeypatch.setattr(window.installs, "inspect", lambda *_args: replacement_installation)
    pending = []
    made._run = lambda work, callback: pending.append((work, callback))

    made.open_one(DEVELOPMENT)
    try:
        result = pending[0][0]()
    except Exception as error:  # mirrors the worker's result handoff
        result = error
    pending[0][1](result)

    assert made.panels[DEVELOPMENT].installation == replacement_installation
    assert "changed since it was checked" in made.message.text()


def test_relink_result_is_discarded_after_the_selected_build_changes(open_window, tmp_path: Path, monkeypatch) -> None:
    first = make_source(tmp_path / "first")
    second = make_packaged(tmp_path / "second", describe="v3.12.0")
    made = open_window(development=first)
    second_record = made.settings.register(second, kind=window.installs.PACKAGED)
    panel = made.panels[DEVELOPMENT]
    panel.show_installation(window.installs.missing(first))
    pending = []
    made._run = lambda work, callback: pending.append((work, callback))
    monkeypatch.setattr(window.QInputDialog, "getItem", lambda *_args: pytest.fail("stale result was offered"))

    made._find_moved(DEVELOPMENT)
    made.settings.select(DEVELOPMENT, second_record.identifier)
    pending[0][1](pending[0][0]())

    assert made.settings.installations[second_record.identifier].location == str(second)


def test_an_old_release_is_not_compared_and_says_why(
    open_window, starter: launch.Starter, tmp_path: Path, qtbot
) -> None:
    release = make_packaged(tmp_path / "build", data_dir=False)
    made = open_window(release=release, development=make_source(tmp_path / "source"))

    assert not made.both_button.isEnabled()
    assert "3.11.1" in made.both_label.text()
    assert "still opens alone" in made.both_label.text()
    assert "read and change your own fpdb" in made.panels[RELEASE].data_label.text()
    made.open_both()
    qtbot.waitUntil(lambda: "Neither copy was opened." in made.message.text())
    assert not starter.instances
    qtbot.mouseClick(made.panels[RELEASE].open_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: RELEASE in starter.instances)
    assert starter.instances[RELEASE].plan.profile is None


def test_a_test_profile_for_an_old_release_is_refused_in_words(
    open_window, starter: launch.Starter, tmp_path, qtbot
) -> None:
    made = open_window(release=make_packaged(tmp_path / "build", data_dir=False))
    made.panels[RELEASE].test_profile.setChecked(True)

    made.open_one(RELEASE)

    qtbot.waitUntil(lambda: "cannot keep its data in a test profile" in made.message.text())
    assert "cannot keep its data in a test profile" in made.message.text()
    assert not starter.instances


def test_a_folder_that_is_gone_can_be_found_again(open_window, tmp_path: Path, qtbot, monkeypatch) -> None:
    moved = make_source(tmp_path / "empty" / "source")
    made = open_window(development=tmp_path / "before" / "source")
    panel = made.panels[DEVELOPMENT]
    identifier = made.settings.selections[DEVELOPMENT]
    assert panel.build_label.text() == "Not found"
    assert not panel.open_button.isEnabled()
    monkeypatch.setattr(window.QInputDialog, "getItem", lambda *args: (args[3][0], True))

    qtbot.mouseClick(panel.find_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(panel.open_button.isEnabled)

    assert settings.load().folders == {DEVELOPMENT: str(moved)}
    assert settings.load().selections[DEVELOPMENT] == identifier
    assert panel.find_button.isHidden()


def test_relink_keeps_a_custom_python_outside_the_moved_install(
    qtbot, starter: launch.Starter, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv(profiles.HOME_ENV, str(tmp_path / "launcher"))
    monkeypatch.delenv("FPDB_DATA_DIR", raising=False)
    monkeypatch.setattr(window, "nearby_folders", lambda: [tmp_path / "empty", tmp_path / "empty"])
    moved = make_source(tmp_path / "empty" / "source")
    custom_python = tmp_path / "custom-python"
    custom_python.write_text("python", encoding="utf-8")
    chosen = settings.Settings()
    record = chosen.register(
        tmp_path / "before" / "source",
        kind=window.installs.SOURCE,
        interpreter=custom_python,
        slot=DEVELOPMENT,
    )
    made = window.LauncherWindow(chosen, starter)
    qtbot.addWidget(made)
    made.show()
    qtbot.waitUntil(made.check_button.isEnabled)

    made.use_folder(DEVELOPMENT, str(moved), relink_identifier=record.identifier)
    qtbot.waitUntil(made.panels[DEVELOPMENT].open_button.isEnabled)

    restored = settings.load()
    assert restored.selections[DEVELOPMENT] == record.identifier
    assert restored.installations[record.identifier].location == str(moved)
    assert restored.installations[record.identifier].interpreter == str(custom_python)
    assert restored.interpreters[DEVELOPMENT] == str(custom_python)


def test_scanning_an_unselected_copy_keeps_its_custom_python(qtbot, starter: launch.Starter, tmp_path: Path) -> None:
    original = make_source(tmp_path / "empty" / "original")
    replacement = make_source(tmp_path / "empty" / "replacement")
    custom_python = tmp_path / "custom-python"
    custom_python.write_text("python", encoding="utf-8")
    chosen = settings.Settings(folders={DEVELOPMENT: str(original)}, interpreters={DEVELOPMENT: str(custom_python)})
    made = window.LauncherWindow(chosen, starter)
    qtbot.addWidget(made)
    made.show()
    qtbot.waitUntil(made.check_button.isEnabled)
    original_id = made.settings.selections[DEVELOPMENT]

    made.use_folder(DEVELOPMENT, str(replacement))
    qtbot.waitUntil(made.panels[DEVELOPMENT].open_button.isEnabled)

    restored = settings.load()
    assert restored.selections[DEVELOPMENT] != original_id
    assert restored.installations[original_id].interpreter == str(custom_python)


def test_a_folder_check_result_from_an_older_selection_is_ignored(open_window, tmp_path: Path, monkeypatch) -> None:
    made = open_window()
    found = window.installs.inspect(make_source(tmp_path / "source"))
    assert found is not None
    callbacks = []
    monkeypatch.setattr(made, "_run", lambda _task, callback: callbacks.append(callback))
    made.check_folders()
    made.check_folders()
    previous_label = made.panels[DEVELOPMENT].build_label.text()

    callbacks[0]({DEVELOPMENT: found})

    assert not made.check_button.isEnabled()
    assert made.panels[DEVELOPMENT].build_label.text() == previous_label

    callbacks[1]({DEVELOPMENT: found})

    assert made.check_button.isEnabled()
    assert made.panels[DEVELOPMENT].build_label.text() == found.label


def test_choices_are_remembered(open_window, tmp_path: Path) -> None:
    made = open_window(release=make_packaged(tmp_path / "build"))

    made.panels[RELEASE].test_profile.setChecked(True)
    made.check_on_start.setChecked(False)

    assert settings.load().test_profiles == [RELEASE, DEVELOPMENT]
    assert not settings.load().check_on_start


def test_without_the_check_nothing_is_read_at_the_start(qtbot, starter: launch.Starter, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(window.installs, "inspect", lambda *_args: pytest.fail("a folder was read"))
    chosen = settings.Settings(folders={RELEASE: str(tmp_path / "build")}, check_on_start=False)

    made = window.LauncherWindow(chosen, starter)
    qtbot.addWidget(made)

    assert made.panels[RELEASE].path_label.text() == str(tmp_path / "build")
    assert "before opening it" in made.panels[RELEASE].checks_label.text()


def test_emptying_the_profiles_asks_first(open_window, monkeypatch, qtbot) -> None:
    own = profiles.profile(RELEASE)
    own.create()
    made = open_window()
    answers = iter([QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes])
    monkeypatch.setattr(window.QMessageBox, "question", lambda *_args: next(answers))

    qtbot.mouseClick(made.reset_button, Qt.MouseButton.LeftButton)
    assert own.root.exists()
    qtbot.mouseClick(made.reset_button, Qt.MouseButton.LeftButton)
    assert not own.root.exists()


@pytest.mark.parametrize(("key", "slot"), [(Qt.Key.Key_1, RELEASE), (Qt.Key.Key_2, DEVELOPMENT)])
def test_the_menu_numbers_still_work(open_window, starter: launch.Starter, tmp_path, qtbot, key, slot) -> None:
    made = open_window(release=make_packaged(tmp_path / "build"), development=make_source(tmp_path / "source"))
    made.activateWindow()
    made.raise_()
    QApplication.setActiveWindow(made)
    qtbot.waitUntil(made.isActiveWindow)

    QTest.keyClick(made, key)

    qtbot.waitUntil(lambda: list(starter.instances) == [slot])
    assert list(starter.instances) == [slot]


def test_closing_the_launcher_leaves_fpdb_open(open_window, starter: launch.Starter, tmp_path: Path, qtbot) -> None:
    made = open_window(development=make_source(tmp_path / "source"))
    made.open_one(DEVELOPMENT)
    qtbot.waitUntil(lambda: DEVELOPMENT in starter.instances)

    made.close()

    assert starter.instances[DEVELOPMENT].process.poll() is None


def test_relink_uses_the_registered_kind_for_a_missing_selected_build(open_window, tmp_path: Path, monkeypatch) -> None:
    source = make_source(tmp_path / "source")
    made = open_window(development=source)
    panel = made.panels[DEVELOPMENT]
    panel.show_installation(window.installs.missing(source))
    calls = []
    monkeypatch.setattr(
        window.installs,
        "relink",
        lambda lost, kind, around, *, cancelled=None: calls.append((lost, kind, around)) or [],
    )
    monkeypatch.setattr(made, "_run", lambda work, _callback: work())

    made._find_moved(DEVELOPMENT)

    assert calls[0][1] == window.installs.SOURCE
    assert calls[0][0] == str(source)


def test_manager_relink_preserves_a_valid_custom_python(open_window, tmp_path: Path, monkeypatch) -> None:
    lost = tmp_path / "old-source"
    moved = make_source(tmp_path / "moved-source")
    custom_python = make_environment(tmp_path / "external-python")
    made = open_window()
    record = made.settings.register(lost, kind=window.installs.SOURCE, interpreter=custom_python, slot=DEVELOPMENT)
    made._manager_inspections[record.identifier] = window.installs.missing(lost)
    made._refresh_manager()
    item = made.manager._items[record.identifier]
    item.listWidget().setCurrentItem(item)
    monkeypatch.setattr(window.installs, "relink", lambda *_args, **_kwargs: [window.installs.inspect(moved)])
    monkeypatch.setattr(
        window.QInputDialog, "getItem", lambda _parent, _title, _label, choices, *_args: (choices[0], True)
    )
    monkeypatch.setattr(made, "_run", lambda work, callback: callback(work()))

    made._relink_manager_installation(record.identifier)

    updated = made.settings.installations[record.identifier]
    assert updated.location == str(moved)
    assert updated.interpreter == str(custom_python)
    assert made._manager_inspections[record.identifier].interpreter == custom_python


def test_manager_relink_names_the_build_after_what_is_in_its_new_folder(
    open_window, tmp_path: Path, monkeypatch
) -> None:
    """The build is on neither side, so no later check of the two sides would correct its record."""
    moved = make_packaged(tmp_path / "elsewhere" / "moved", describe="v3.12.0")
    made = open_window()
    record = made.settings.register(
        tmp_path / "old-release",
        kind=window.installs.PACKAGED,
        source_metadata={"version": "3.10.0", "revision": "0123456789abcdef"},
    )
    made._refresh_manager()
    item = made.manager._items[record.identifier]
    item.listWidget().setCurrentItem(item)
    monkeypatch.setattr(window.installs, "relink", lambda *_args, **_kwargs: [window.installs.inspect(moved)])
    monkeypatch.setattr(
        window.QInputDialog, "getItem", lambda _parent, _title, _label, choices, *_args: (choices[0], True)
    )
    monkeypatch.setattr(made, "_run", lambda work, callback: callback(work()))

    made._relink_manager_installation(record.identifier)

    for shown in (made.settings.installations, settings.load().installations):
        assert shown[record.identifier].location == str(moved)
        assert shown[record.identifier].source_metadata["version"] == "3.12.0"
        assert not shown[record.identifier].source_metadata["revision"], "the old build's revision must not stay"
    row = made.manager._items[record.identifier].text()
    assert "3.12.0" in row
    assert "0123456" not in row


def test_manager_relink_does_not_restore_python_changed_during_inspection(
    open_window, tmp_path: Path, monkeypatch
) -> None:
    lost = tmp_path / "old-source"
    moved = make_source(tmp_path / "moved-source")
    saved_python = make_environment(tmp_path / "saved-python")
    changed_python = make_environment(tmp_path / "changed-python")
    made = open_window()
    record = made.settings.register(lost, kind=window.installs.SOURCE, interpreter=saved_python, slot=DEVELOPMENT)
    made._manager_inspections[record.identifier] = window.installs.missing(lost)
    made._refresh_manager()
    item = made.manager._items[record.identifier]
    item.listWidget().setCurrentItem(item)
    pending = []
    monkeypatch.setattr(window.installs, "relink", lambda *_args, **_kwargs: [window.installs.inspect(moved)])
    monkeypatch.setattr(
        window.QInputDialog, "getItem", lambda _parent, _title, _label, choices, *_args: (choices[0], True)
    )
    monkeypatch.setattr(made, "_run", lambda work, callback: pending.append((work, callback)))

    made._relink_manager_installation(record.identifier)
    search_work, finish_search = pending.pop(0)
    finish_search(search_work())
    inspect_work, finish_inspection = pending[0]
    monkeypatch.setattr(window.QFileDialog, "getOpenFileName", lambda *_args: (str(changed_python), ""))

    made._choose_python(DEVELOPMENT)
    finish_inspection(inspect_work())

    updated = made.settings.installations[record.identifier]
    assert updated.location == str(lost)
    assert updated.interpreter == str(changed_python)
    assert "Python changed during the relink check" in made.manager.status.text()


def test_manager_relink_refuses_to_change_a_running_copy(open_window, tmp_path: Path, monkeypatch) -> None:
    lost = tmp_path / "old-source"
    moved = make_source(tmp_path / "moved-source")
    made = open_window()
    record = made.settings.register(lost, kind=window.installs.SOURCE, slot=DEVELOPMENT)
    made._manager_inspections[record.identifier] = window.installs.missing(lost)
    made._refresh_manager()
    item = made.manager._items[record.identifier]
    item.listWidget().setCurrentItem(item)
    monkeypatch.setattr(window.installs, "relink", lambda *_args, **_kwargs: [window.installs.inspect(moved)])
    monkeypatch.setattr(
        window.QInputDialog, "getItem", lambda _parent, _title, _label, choices, *_args: (choices[0], True)
    )
    monkeypatch.setattr(made, "_run", lambda work, callback: callback(work()))
    monkeypatch.setattr(made.starter, "running", lambda slot: slot == DEVELOPMENT)

    made._relink_manager_installation(record.identifier)

    assert made.settings.installations[record.identifier].location == str(lost)
    assert "Close Copy B" in made.manager.status.text()
    assert made._manager_relink_cancel is None


def test_manager_relink_can_be_cancelled_without_changing_the_record(
    open_window, tmp_path: Path, qtbot, monkeypatch
) -> None:
    lost = tmp_path / "old-source"
    made = open_window()
    record = made.settings.register(lost, kind=window.installs.SOURCE)
    made._manager_inspections[record.identifier] = window.installs.missing(lost)
    made._refresh_manager()
    item = made.manager._items[record.identifier]
    item.listWidget().setCurrentItem(item)
    entered = Event()

    def blocked_relink(_lost, _kind, _roots, *, cancelled=None):
        entered.set()
        while cancelled is not None and not cancelled():
            time.sleep(0.01)
        return []

    monkeypatch.setattr(window.installs, "relink", blocked_relink)
    made._relink_manager_installation(record.identifier)
    qtbot.waitUntil(entered.is_set)
    made.manager.cancel_button.click()
    qtbot.waitUntil(lambda: made.manager.status.text().startswith("Relink search cancelled"))

    assert made.settings.installations[record.identifier].location == str(lost)


def test_a_folder_name_is_text_not_markup(open_window, tmp_path: Path) -> None:
    root = make_source(tmp_path / "<b>bold<b>")

    made = open_window(development=root)

    assert made.panels[DEVELOPMENT].path_label.text() == str(root)
    assert made.panels[DEVELOPMENT].path_label.textFormat() == Qt.TextFormat.PlainText


# -- new versions and the report (#1361, #1364) ---------------------------------------------------------------


def test_github_is_not_asked_unless_wanted(open_window, monkeypatch) -> None:
    monkeypatch.setattr(window.updates, "ask", lambda **_options: pytest.fail("GitHub was asked"))

    made = open_window()

    assert not made.updates_on_start.isChecked()
    assert made.updates_label.text() == ""


def test_a_click_asks_and_compares_each_copy(open_window, tmp_path: Path, qtbot, monkeypatch) -> None:
    answer = updates.Upstream(release="v3.13.0", release_at="2026-05-04T12:00:00+00:00", development="a" * 40)
    monkeypatch.setattr(window.updates, "ask", lambda **_options: answer)
    release = make_packaged(tmp_path / "build", describe="v3.12.0")
    made = open_window(release=release, development=make_source(tmp_path / "source"))

    qtbot.mouseClick(made.updates_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "Copy A:" in made.updates_label.text())

    assert "Release 3.13.0 is out. This copy is 3.12.0." in made.updates_label.text()
    assert "Copy B: development is at aaaaaaa" in made.updates_label.text()


def _asked_window(open_window, tmp_path: Path) -> tuple[window.LauncherWindow, list]:
    """A window GitHub has answered, whose slow work waits in a list to be finished in any order."""
    made = open_window(release=make_packaged(tmp_path / "release", describe="v3.12.0"))
    made.upstream = updates.Upstream(release="v3.13.0", development="a" * 40)
    made._asked = True
    pending: list = []
    made._run = lambda work, callback: pending.append((work, callback))
    return made, pending


def test_an_older_comparison_cannot_overwrite_a_newer_one(open_window, tmp_path: Path) -> None:
    made, pending = _asked_window(open_window, tmp_path)
    made._compare_with_upstream()
    made.upstream = updates.Upstream(release="v3.14.0", development="b" * 40)
    made._compare_with_upstream()
    old, new = pending

    new[1](new[0]())
    old[1](old[0]())

    assert "Release 3.14.0 is out." in made.updates_label.text()


@pytest.mark.parametrize("by_hand", [True, False], ids=["folder", "list"])
def test_a_comparison_of_the_previous_build_is_not_shown(open_window, tmp_path: Path, by_hand: bool) -> None:
    """The new folder is still being read: no newer comparison of it exists yet."""
    made, pending = _asked_window(open_window, tmp_path)
    source = make_source(tmp_path / "source")
    panel = made.panels[RELEASE]
    made._compare_with_upstream()
    if by_hand:
        made.use_folder(RELEASE, str(source))
    else:
        other = made.settings.register(source, kind=window.installs.SOURCE)
        panel.show_installations(made.settings.installations, made.settings.selections.get(RELEASE))
        panel.installation_choice.setCurrentIndex(panel.installation_choice.findData(other.identifier))

    work, callback = pending.pop(0)
    callback(work())
    assert "This copy is 3.12.0" not in made.updates_label.text()

    while pending:
        work, callback = pending.pop(0)
        callback(work())
    assert "Copy A: development is at aaaaaaa" in made.updates_label.text()


def test_a_comparison_already_shown_leaves_with_its_build(open_window, tmp_path: Path) -> None:
    made, pending = _asked_window(open_window, tmp_path)
    made._compare_with_upstream()
    work, callback = pending.pop()
    callback(work())
    assert "This copy is 3.12.0" in made.updates_label.text()

    made.use_folder(RELEASE, str(make_source(tmp_path / "source")))

    assert "This copy is 3.12.0" not in made.updates_label.text()


def test_a_build_that_changed_before_opening_is_compared_again(open_window, tmp_path: Path) -> None:
    made, pending = _asked_window(open_window, tmp_path)
    made._compare_with_upstream()
    replacement = window.installs.inspect(make_source(tmp_path / "source"))
    assert replacement is not None

    made._apply_build_change(window._BuildChangedError(RELEASE, replacement))
    for work, callback in reversed(pending):
        callback(work())

    assert "Copy A: development is at aaaaaaa" in made.updates_label.text()


def test_a_failed_question_leaves_every_start_available(open_window, tmp_path: Path, qtbot, monkeypatch) -> None:
    def fail(**_options) -> None:
        raise OSError("offline")

    monkeypatch.setattr(window.updates, "ask", fail)
    made = open_window(development=make_source(tmp_path / "source"))

    qtbot.mouseClick(made.updates_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(made.updates_button.isEnabled)

    assert made.panels[DEVELOPMENT].open_button.isEnabled()


def test_only_the_projects_pages_are_opened(open_window, qtbot, monkeypatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr(window.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    made = open_window()

    for button in (made.releases_button, made.development_button):
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)

    assert opened == [updates.RELEASES_PAGE, updates.DEVELOPMENT_PAGE]


def test_the_report_is_read_then_copied_or_saved(qtbot, tmp_path: Path, monkeypatch) -> None:
    dialog = window.ReportDialog("version: 3.12.0\n")
    qtbot.addWidget(dialog)
    saved = tmp_path / "report.txt"
    monkeypatch.setattr(window.QFileDialog, "getSaveFileName", lambda *_args: (str(saved), ""))

    qtbot.mouseClick(dialog.copy_button, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(dialog.save_button, Qt.MouseButton.LeftButton)

    assert window.QGuiApplication.clipboard().text() == "version: 3.12.0\n"
    assert saved.read_text(encoding="utf-8") == "version: 3.12.0\n"
    assert dialog.text.isReadOnly()
