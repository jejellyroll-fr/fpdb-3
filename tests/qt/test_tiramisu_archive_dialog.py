"""The archive journey requires a review, consent and separate registration."""

import zipfile
from threading import Event

import pytest
from PySide6.QtWidgets import QMessageBox

from fpdb_3_legacy.tiramisu import archive_dialog, installs, settings, window

pytestmark = pytest.mark.qt


def source_archive(path, two=False):
    with zipfile.ZipFile(path, "w") as archive:
        for root in (("one", "two") if two else ("one",)):
            archive.writestr(f"{root}/pyproject.toml", "[project]")
            archive.writestr(f"{root}/fpdb_3_legacy/fpdb.pyw", "raise RuntimeError('never run')")
    return path


def test_discovery_is_bounded_opt_in_and_dismissal_tracks_changes(tmp_path):
    archive = source_archive(tmp_path / "source.zip")
    (tmp_path / "partial.zip.part").write_bytes(b"partial")
    found = archive_dialog.discover_archives(tmp_path, set())
    assert [path for path, _key in found] == [archive]
    dismissed = {found[0][1]}
    assert archive_dialog.discover_archives(tmp_path, dismissed) == []
    archive.write_bytes(b"changed")
    assert len(archive_dialog.discover_archives(tmp_path, dismissed)) == 1


def test_review_install_and_explicit_registration(qtbot, tmp_path, monkeypatch):
    archive = source_archive(tmp_path / "source.zip", two=True)
    calls = []

    def register(path, kind):
        calls.append((path, kind))
        if len(calls) == 1:
            raise OSError("permission denied")

    dialog = archive_dialog.ArchiveDialog(register)
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.discovery.isChecked()
    assert not dialog.scan.isEnabled()
    assert not dialog.install.isEnabled()
    assert dialog.trash_button.isHidden()
    dialog._review(archive)
    qtbot.waitUntil(lambda: dialog.plan is not None)
    assert dialog.root.currentIndex() == -1
    assert not dialog.install.isEnabled()
    dialog.root.setCurrentText("two")
    assert "fpdb_3_legacy/" in dialog.tree.toPlainText()
    assert "fpdb.pyw" in dialog.tree.toPlainText()
    destination = tmp_path / "new"
    dialog.destination.setText(str(destination))
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.No)
    dialog._install()
    assert not destination.exists()
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    dialog._install()
    qtbot.waitUntil(lambda: dialog.installed is not None)
    assert destination.is_dir()
    assert not calls
    dialog._register()
    assert "Registration failed" in dialog.status.text()
    assert destination.is_dir()
    dialog._register()
    assert calls == [(destination, installs.SOURCE)] * 2
    assert not dialog.register_button.isEnabled()
    assert not dialog.trash_button.isHidden()

    moved = []

    class Trash:
        @staticmethod
        def moveToTrash(path):  # pylint: disable=invalid-name
            moved.append(path)
            return True, "trash"

    monkeypatch.setattr(archive_dialog, "QFile", Trash)
    dialog._trash()
    qtbot.waitUntil(lambda: dialog._trashed)
    assert moved == [str(archive)]


def test_changed_archive_is_kept_after_registration(tmp_path, monkeypatch):
    archive = source_archive(tmp_path / "source.zip")
    plan = archive_dialog.plan_archive(archive)
    archive.write_bytes(b"replacement")
    monkeypatch.setattr(archive_dialog, "QFile", None)
    with pytest.raises(ValueError, match="changed"):
        archive_dialog._trash_reviewed_archive(archive, plan.sha256, plan.identity, lambda: False)
    assert archive.read_bytes() == b"replacement"


def test_identical_replacement_is_not_trashed(tmp_path, monkeypatch):
    archive = source_archive(tmp_path / "source.zip")
    plan = archive_dialog.plan_archive(archive)
    replacement = tmp_path / "replacement.zip"
    replacement.write_bytes(archive.read_bytes())
    archive.rename(tmp_path / "original.zip")
    replacement.rename(archive)
    monkeypatch.setattr(archive_dialog, "QFile", None)
    with pytest.raises(ValueError, match="changed"):
        archive_dialog._trash_reviewed_archive(archive, plan.sha256, plan.identity, lambda: False)
    assert archive.read_bytes() == (tmp_path / "original.zip").read_bytes()


def test_trash_cancelled_or_unavailable_keeps_archive(tmp_path, monkeypatch):
    archive = source_archive(tmp_path / "source.zip")
    plan = archive_dialog.plan_archive(archive)
    original = archive.read_bytes()

    class UnavailableTrash:
        @staticmethod
        def moveToTrash(_path):  # pylint: disable=invalid-name
            return False, ""

    monkeypatch.setattr(archive_dialog, "QFile", UnavailableTrash)
    with pytest.raises(ValueError, match="cancelled"):
        archive_dialog._trash_reviewed_archive(archive, plan.sha256, plan.identity, lambda: True)
    with pytest.raises(OSError, match="unavailable"):
        archive_dialog._trash_reviewed_archive(archive, plan.sha256, plan.identity, lambda: False)
    assert archive.read_bytes() == original


def test_archive_replaced_during_cleanup_check_is_kept(tmp_path, monkeypatch):
    archive = source_archive(tmp_path / "source.zip")
    plan = archive_dialog.plan_archive(archive)
    replacement = tmp_path / "replacement.zip"
    replacement.write_bytes(archive.read_bytes())
    monkeypatch.setattr(archive_dialog, "QFile", None)

    def replace_before_trash():
        archive.rename(tmp_path / "original.zip")
        replacement.rename(archive)
        return False

    with pytest.raises(ValueError, match="changed"):
        archive_dialog._trash_reviewed_archive(archive, plan.sha256, plan.identity, replace_before_trash)
    assert archive.exists() and (tmp_path / "original.zip").exists()


def test_cancel_review_waits_for_worker(qtbot, tmp_path, monkeypatch):
    entered, finish = Event(), Event()

    def slow_review(_path):
        entered.set()
        finish.wait(timeout=5)
        raise OSError("cancelled")

    monkeypatch.setattr(archive_dialog, "plan_archive", slow_review)
    dialog = archive_dialog.ArchiveDialog(lambda *_args: None)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._review(tmp_path / "source.zip")
    qtbot.waitUntil(entered.is_set)
    dialog.reject()
    assert dialog.isVisible()
    finish.set()
    qtbot.waitUntil(lambda: not dialog.isVisible())
    assert dialog.installed is None


def test_registration_saves_only_chosen_copy_and_rolls_back_on_error(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(window, "nearby_folders", lambda: [tmp_path / "empty"])
    chosen = settings.Settings()
    made = window.LauncherWindow(chosen)
    qtbot.addWidget(made)
    path = tmp_path / "copy"
    (path / "fpdb_3_legacy").mkdir(parents=True)
    (path / "pyproject.toml").write_text("[project]")
    (path / "fpdb_3_legacy/fpdb.pyw").write_text("raise RuntimeError()")
    saved = []

    def fail(_draft):
        raise OSError("read only")

    monkeypatch.setattr(window.store, "save", fail)
    with pytest.raises(OSError):
        made._register_archive(path, installs.SOURCE)
    assert not chosen.installations
    monkeypatch.setattr(window.store, "save", saved.append)
    def skip_run(*_args):
        return None

    monkeypatch.setattr(made, "_run", skip_run)
    made._register_archive(path, installs.SOURCE)
    assert len(saved) == len(chosen.installations) == 1
    assert not chosen.selections
    assert next(iter(chosen.installations.values())).location == str(path)
