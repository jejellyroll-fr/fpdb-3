"""The archive journey requires a review, consent and separate registration."""

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from threading import Event

import pytest
from PySide6.QtCore import QFile
from PySide6.QtWidgets import QMessageBox

from fpdb_3_legacy.tiramisu import archive_dialog, installs, settings, window

pytestmark = pytest.mark.qt


@pytest.mark.skipif(
    sys.platform not in ("darwin", "linux") or os.environ.get("FPDB_TEST_NATIVE_TRASH") != "1",
    reason="Opt in to moving a synthetic file through the system trash",
)
def test_native_trash_can_recover_reviewed_archive(tmp_path, monkeypatch):
    if sys.platform == "linux" and os.environ.get("FPDB_TRASH_CHILD") != "1":
        # Qt can cache the data location. Set it before importing Qt in a
        # fresh process, and keep both home and trash on the test filesystem.
        home, data_home = tmp_path / "home", tmp_path / "xdg-data"
        home.mkdir()
        data_home.mkdir()
        env = dict(os.environ, HOME=str(home), XDG_DATA_HOME=str(data_home), FPDB_TRASH_CHILD="1")
        result = subprocess.run(
            ["python", "-m", "pytest", "-q", "-o", "addopts=",
             f"{__file__}::test_native_trash_can_recover_reviewed_archive"],
            executable=sys.executable, env=env, capture_output=True, text=True, timeout=120, check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return
    if sys.platform == "linux":
        from PySide6.QtCore import QStandardPaths

        data_home = Path(os.environ["XDG_DATA_HOME"])
        assert Path(QStandardPaths.writableLocation(QStandardPaths.GenericDataLocation)) == data_home
        assert tmp_path.stat().st_dev == data_home.stat().st_dev
    archive = source_archive(tmp_path / f"{tmp_path.name}-synthetic.zip")
    original = archive.read_bytes()
    plan = archive_dialog.plan_archive(archive)
    trashed = []

    class ObservedTrash:
        @staticmethod
        def moveToTrash(path):  # pylint: disable=invalid-name
            item = QFile(path)
            moved = item.moveToTrash()
            if moved:
                trashed.append(Path(item.fileName()))
            return moved

    monkeypatch.setattr(archive_dialog, "QFile", ObservedTrash)
    try:
        archive_dialog._trash_reviewed_archive(archive, plan.sha256, plan.identity, lambda: False)
        assert not archive.exists() and len(trashed) == 1
        assert trashed[0].read_bytes() == original
        if sys.platform == "linux":
            assert trashed[0].is_relative_to(data_home)
        assert not list(tmp_path.glob(".fpdb-trash-*"))
    finally:
        # Restore only the synthetic file moved by this test.
        if trashed and trashed[0].is_file() and trashed[0].read_bytes() == original and not archive.exists():
            shutil.move(str(trashed[0]), archive)
    assert archive.read_bytes() == original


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
            Path(path).rename(tmp_path / "fake-trash.zip")
            return True

    monkeypatch.setattr(archive_dialog, "QFile", Trash)
    dialog._trash()
    qtbot.waitUntil(lambda: dialog._trashed)
    assert len(moved) == 1 and Path(moved[0]).name == archive.name
    assert not archive.exists() and (tmp_path / "fake-trash.zip").exists()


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
            return False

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


def test_replacement_at_claim_is_restored_without_trashing(tmp_path, monkeypatch):
    archive = source_archive(tmp_path / "source.zip")
    plan = archive_dialog.plan_archive(archive)
    replacement = tmp_path / "replacement.zip"
    replacement.write_bytes(b"other file")
    publish = archive_dialog.archive_install._publish

    def replace_before_claim(source, destination, cancelled):
        if source == archive:
            archive.rename(tmp_path / "original.zip")
            replacement.rename(archive)
        publish(source, destination, cancelled)

    monkeypatch.setattr(archive_dialog.archive_install, "_publish", replace_before_claim)
    monkeypatch.setattr(archive_dialog, "QFile", None)
    with pytest.raises(ValueError, match="changed"):
        archive_dialog._trash_reviewed_archive(archive, plan.sha256, plan.identity, lambda: False)
    assert archive.read_bytes() == b"other file"
    assert (tmp_path / "original.zip").exists()
    assert not list(tmp_path.glob(".fpdb-trash-*"))


def test_recovery_keeps_both_files_if_original_path_is_taken(tmp_path, monkeypatch):
    archive = source_archive(tmp_path / "source.zip")
    plan = archive_dialog.plan_archive(archive)
    publish = archive_dialog.archive_install._publish

    def occupy_after_claim(source, destination, cancelled):
        publish(source, destination, cancelled)
        if source == archive:
            archive.write_bytes(b"new file")

    class UnavailableTrash:
        @staticmethod
        def moveToTrash(_path):  # pylint: disable=invalid-name
            return False

    monkeypatch.setattr(archive_dialog.archive_install, "_publish", occupy_after_claim)
    monkeypatch.setattr(archive_dialog, "QFile", UnavailableTrash)
    with pytest.raises(OSError, match="kept at"):
        archive_dialog._trash_reviewed_archive(archive, plan.sha256, plan.identity, lambda: False)
    assert archive.read_bytes() == b"new file"
    (staged,) = tmp_path.glob(".fpdb-trash-*/source.zip")
    assert staged.read_bytes() != b"new file"


def test_cancellation_after_claim_restores_archive(tmp_path, monkeypatch):
    archive = source_archive(tmp_path / "source.zip")
    original = archive.read_bytes()
    plan = archive_dialog.plan_archive(archive)
    checks = iter((False, True))
    monkeypatch.setattr(archive_dialog, "QFile", None)
    with pytest.raises(ValueError, match="cancelled"):
        archive_dialog._trash_reviewed_archive(archive, plan.sha256, plan.identity, lambda: next(checks))
    assert archive.read_bytes() == original
    assert not list(tmp_path.glob(".fpdb-trash-*"))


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


def test_failed_trash_can_be_retried_after_verified_restore(tmp_path, monkeypatch):
    from dataclasses import replace

    archive = source_archive(tmp_path / "source.zip")
    original = archive.read_bytes()
    plan = archive_dialog.plan_archive(archive)

    class UnavailableTrash:
        @staticmethod
        def moveToTrash(_path):  # pylint: disable=invalid-name
            return False

    monkeypatch.setattr(archive_dialog, "QFile", UnavailableTrash)
    for _ in range(2):
        result = archive_dialog._trash_with_retry(archive, plan, lambda: False)
        assert isinstance(result.error, OSError)
        plan = replace(plan, identity=result.identity)
        assert archive.read_bytes() == original
    assert not list(tmp_path.glob(".fpdb-trash-*"))


def test_restored_identity_never_accepts_a_replacement(tmp_path):
    archive = source_archive(tmp_path / "source.zip")
    plan = archive_dialog.plan_archive(archive)
    archive.rename(tmp_path / "original.zip")
    archive.write_bytes(b"replacement")
    assert archive_dialog._restored_identity(archive, plan.sha256, plan.identity) is None
