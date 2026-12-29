"""Exercise installation on disposable local archives (#1473)."""

import io
import os
import tarfile
import zipfile
from pathlib import Path

import pytest

from fpdb_3_legacy.tiramisu import archive_install as installer
from fpdb_3_legacy.tiramisu.archive_plan import plan_archive


def make_archive(path, entries):
    if path.name.endswith(".zip"):
        with zipfile.ZipFile(path, "w") as archive:
            for name, content in entries.items():
                archive.writestr(name, content)
    else:
        with tarfile.open(path, "w:gz") as archive:
            for name, content in entries.items():
                item = tarfile.TarInfo(name)
                item.size = len(content)
                item.mode = 0o755 if name.endswith("fpdb.exe") else 0o644
                archive.addfile(item, io.BytesIO(content))
    return path


SOURCE = {
    "wrapper/source/pyproject.toml": b"[project]",
    "wrapper/source/fpdb_3_legacy/fpdb.pyw": b"raise RuntimeError('never run')",
    "wrapper/source/docs/guide.txt": b"guide",
}


@pytest.mark.parametrize("suffix", [".zip", ".tar.gz"])
def test_installs_only_reviewed_root_without_running_code(tmp_path, monkeypatch, suffix):
    archive = make_archive(tmp_path / ("download" + suffix), SOURCE)
    before = archive.read_bytes()
    plan = plan_archive(archive)
    monkeypatch.setattr(installer.installs, "run_git", lambda *_args: pytest.fail("Git was run"))
    dest = tmp_path / "installed"
    assert installer.install_archive(archive, dest, expected=plan) == dest
    assert (dest / "fpdb_3_legacy/fpdb.pyw").read_bytes() == SOURCE["wrapper/source/fpdb_3_legacy/fpdb.pyw"]
    assert (dest / "docs/guide.txt").read_bytes() == b"guide"
    assert archive.read_bytes() == before
    assert not list(tmp_path.glob(".fpdb-stage-*"))


def test_ambiguous_roots_require_explicit_selection(tmp_path):
    entries = {**SOURCE, "release/fpdb.exe": b"binary", "release/_internal/gfx/table": b"asset"}
    archive = make_archive(tmp_path / "two.zip", entries)
    plan = plan_archive(archive)
    with pytest.raises(installer.ArchiveInstallError, match="unambiguous"):
        installer.install_archive(archive, tmp_path / "out", expected=plan)
    with pytest.raises(installer.ArchiveInstallError, match="selected root"):
        installer.install_archive(archive, tmp_path / "out", expected=plan, root="../other")
    dest = installer.install_archive(archive, tmp_path / "out", expected=plan, root="release")
    assert (dest / "_internal/gfx/table").read_bytes() == b"asset"
    assert not (dest / "pyproject.toml").exists()


def test_changed_archive_and_existing_destination_are_preserved(tmp_path):
    archive = make_archive(tmp_path / "download.zip", SOURCE)
    plan = plan_archive(archive)
    dest = tmp_path / "existing"
    dest.mkdir()
    (dest / "keep").write_text("unchanged")
    with pytest.raises(installer.ArchiveInstallError):
        installer.install_archive(archive, dest, expected=plan)
    assert (dest / "keep").read_text() == "unchanged"
    make_archive(archive, {**SOURCE, "wrapper/source/docs/guide.txt": b"other"})
    with pytest.raises(installer.ArchiveInstallError, match="changed"):
        installer.install_archive(archive, tmp_path / "new", expected=plan)
    assert not (tmp_path / "new").exists()


@pytest.mark.parametrize("failure", ["cancel", "write"])
def test_failure_cleans_owned_staging_and_destination(tmp_path, monkeypatch, failure):
    archive = make_archive(tmp_path / "download.zip", SOURCE)
    plan = plan_archive(archive)
    dest = tmp_path / "new"
    copy = installer._copy_bytes

    def fail_during_stage(source, target, expected, cancelled):
        if Path(target.name).name == "guide.txt":
            if failure == "cancel":
                raise installer.ArchiveInstallCancelled("Installation cancelled")
            raise OSError("disk full")
        return copy(source, target, expected, cancelled)

    monkeypatch.setattr(installer, "_copy_bytes", fail_during_stage)
    with pytest.raises(installer.ArchiveInstallError):
        installer.install_archive(archive, dest, expected=plan)
    assert not dest.exists()
    assert not list(tmp_path.glob(".fpdb-stage-*"))
    assert archive.exists()


def test_destination_created_after_review_is_never_replaced(tmp_path, monkeypatch):
    archive = make_archive(tmp_path / "download.zip", SOURCE)
    plan = plan_archive(archive)
    destination = tmp_path / "out"
    publish = installer._publish
    identities = []

    def occupied(source, target, cancelled):
        target.mkdir()
        identities.append(target.stat())
        publish(source, target, cancelled)

    monkeypatch.setattr(installer, "_publish", occupied)
    with pytest.raises(installer.ArchiveInstallError):
        installer.install_archive(archive, destination, expected=plan)
    assert os.path.samestat(destination.stat(), identities[0])
    assert list(destination.iterdir()) == []
    assert not list(tmp_path.glob(".fpdb-stage-*"))


def test_cancel_before_extraction_and_enforce_limits_again(tmp_path):
    archive = make_archive(tmp_path / "download.zip", SOURCE)
    plan = plan_archive(archive)
    with pytest.raises(installer.ArchiveInstallCancelled):
        installer.install_archive(archive, tmp_path / "out", expected=plan, cancelled=lambda: True)
    with pytest.raises(installer.ArchiveInstallError):
        installer.install_archive(archive, tmp_path / "out", expected=plan, max_bytes=1)
    assert sorted(os.listdir(tmp_path)) == ["download.zip"]


def test_rejects_git_metadata_and_traversal(tmp_path):
    archive = make_archive(tmp_path / "bad.zip", {**SOURCE, "wrapper/source/.git/config": b"bad"})
    with pytest.raises(ValueError):
        plan_archive(archive)
    make_archive(archive, {**SOURCE, "wrapper/source/../../escape": b"bad"})
    with pytest.raises(ValueError):
        plan_archive(archive)
    assert not (tmp_path / "escape").exists()
