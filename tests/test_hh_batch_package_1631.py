"""Private handoff packages contain only the selected, revalidated copies."""

import json
import os
import stat
import subprocess
import sys
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest

from fpdb_3_legacy.hh_batch.contracts import BatchError, BatchOptions, Selection
from fpdb_3_legacy.hh_batch.engine import build_preview
from fpdb_3_legacy.hh_batch.package import build_package
from tests.helpers.hh_synthetic import HAND_IDS, HORSE_TRANSCRIPT, PLAYERS, archived


@pytest.fixture
def reviewed(tmp_path):
    source = tmp_path / "private-path" / "hidden-name.txt"
    source.parent.mkdir()
    text = archived(HORSE_TRANSCRIPT).replace("*** SUMMARY ***", 'Alice said, "PRIVATE_CHAT"\n*** SUMMARY ***', 1)
    source.write_text(text, encoding="utf-8")
    preview = build_preview([source], BatchOptions(), tmp_path / "stage")
    assert preview.report.ready
    return source, preview


def test_partial_rotation_and_offer_contain_only_approved_data(reviewed, tmp_path):
    source, preview = reviewed
    target = tmp_path / "private.zip"
    result = build_package(
        preview,
        [Selection(1, (1, 2), "M02")],
        target,
        descriptors={"room": "PokerStars", "format": "tournament", "year": "2024"},
    )
    assert result.offer_text == "M02 · tournament · PokerStars · 2024"
    assert source.exists()
    with zipfile.ZipFile(target) as archive:
        assert archive.namelist() == ["history-0001.txt", "privacy-report.json"]
        contents = [archive.read(name).decode() for name in archive.namelist()]
    history, manifest = contents
    assert history.count("PokerStars Hand #") == 2
    assert "Omaha Hi/Lo" not in history
    assert not any(name in history + manifest + result.offer_text for name in PLAYERS)
    assert not any(value in history + manifest + result.offer_text for value in HAND_IDS)
    assert all(
        value not in "".join(contents) + result.offer_text for value in ("PRIVATE_CHAT", "hidden-name", str(tmp_path))
    )
    report = json.loads(manifest)
    assert report["selected_hands"] == 2 and report["files"][0]["case"] == "M02"
    assert report["handoff"] == "private-review"


def test_same_basename_selections_use_neutral_paths_and_cancel_before_publication(tmp_path, monkeypatch):
    import socket

    from fpdb_3_legacy.hh_batch import package

    def no_network(*_args, **_kwargs):
        raise AssertionError("Package creation must remain offline")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    sources = []
    for index in range(2):
        source = tmp_path / f"private-{index}" / "same-name.txt"
        source.parent.mkdir()
        text = HORSE_TRANSCRIPT
        for hand_id in HAND_IDS:
            text = text.replace(hand_id, str(int(hand_id) + 1000 * (index + 1)))
        text = archived(text).replace("*** SUMMARY ***", f'Alice said, "PRIVATE_CHAT_{index}"\n*** SUMMARY ***', 1)
        source.write_text(text, encoding="utf-8")
        sources.append((source, source.read_bytes()))
    preview = build_preview([source for source, _ in sources], BatchOptions(), tmp_path / "stage")
    assert preview.report.ready
    selections = [Selection(1, (1,), "S01"), Selection(2, (2,), "S02")]
    cancelled = False
    completed = []
    revalidate = package._revalidate

    def track_revalidation(data, selection, *args):
        result = revalidate(data, selection, *args)
        completed.append(selection.file_ordinal)
        return result

    monkeypatch.setattr(package, "_revalidate", track_revalidation)

    def progress(event):
        nonlocal cancelled
        if event.stage == "validate" and event.file_ordinal == 2:
            cancelled = True

    target = tmp_path / "private.zip"
    with pytest.raises(BatchError, match="package.cancelled"):
        build_package(preview, selections, target, progress=progress, should_cancel=lambda: cancelled)
    assert completed == [1]
    assert not target.exists()
    result = build_package(preview, selections, target, descriptors={"room": "PokerStars"})
    with zipfile.ZipFile(target) as archive:
        assert archive.namelist() == ["history-0001.txt", "history-0002.txt", "privacy-report.json"]
        first = archive.read("history-0001.txt").decode()
        second = archive.read("history-0002.txt").decode()
        content = b"".join(archive.read(name) for name in archive.namelist()).decode()
    assert "7 Card Stud" in first and "Hold'em" not in first
    assert "Hold'em" in second and "7 Card Stud" not in second
    for private in ("PRIVATE_CHAT", "same-name", "private-0", "private-1", str(tmp_path)):
        assert private not in content and private not in result.offer_text
    assert all(source.read_bytes() == original for source, original in sources)


@pytest.mark.parametrize(
    "selection,code",
    [
        (Selection(1, (1, 3), "M02"), "package.window_not_consecutive"),
        (Selection(1, (1,), "M02"), "package.window_not_consecutive"),
        (Selection(1, (1, 1)), "package.unknown_hand"),
        (Selection(1, (99,)), "package.unknown_hand"),
        (Selection(2), "package.unknown_file"),
        (Selection(1, (), "S01"), "package.empty_selection"),
    ],
)
def test_invalid_selections_leave_no_archive(reviewed, tmp_path, selection, code):
    _, preview = reviewed
    target = tmp_path / "never.zip"
    with pytest.raises(BatchError, match=code):
        build_package(preview, [selection], target)
    assert not target.exists()


def test_source_and_staged_changes_are_rejected(reviewed, tmp_path):
    source, preview = reviewed
    source.write_text("changed", encoding="utf-8")
    target = tmp_path / "never.zip"
    with pytest.raises(BatchError, match="save.source_changed"):
        build_package(preview, [Selection(1)], target)
    assert not target.exists()


def test_changed_staged_copy_and_private_descriptors_are_rejected(reviewed, tmp_path):
    _, preview = reviewed
    target = tmp_path / "never.zip"
    with pytest.raises(BatchError, match="package.descriptor_rejected"):
        build_package(preview, [Selection(1, (1,), "S01")], target, descriptors={"room": "PRIVATE_NAME"})
    staged = preview.staging_dir / "out" / preview.report.files[0].output_name
    staged.write_text("changed", encoding="utf-8")
    with pytest.raises(BatchError, match="save.staging_changed"):
        build_package(preview, [Selection(1)], target)
    assert not target.exists()


def test_interrupted_write_removes_only_new_archive(reviewed, tmp_path, monkeypatch):
    _, preview = reviewed
    target = tmp_path / "private.zip"
    import fpdb_3_legacy.hh_batch.package as package

    def fail(*_args):
        raise OSError("private failure")

    monkeypatch.setattr(package, "_write_entry", fail)
    with pytest.raises(BatchError, match="package.write_failed"):
        build_package(preview, [Selection(1)], target)
    assert not target.exists()
    target.write_bytes(b"existing")
    with pytest.raises(BatchError):
        build_package(preview, [Selection(1)], target)
    assert target.read_bytes() == b"existing"


def test_cancelled_package_is_not_written(reviewed, tmp_path):
    _, preview = reviewed
    target = tmp_path / "never.zip"
    with pytest.raises(BatchError, match="package.cancelled"):
        build_package(preview, [Selection(1)], target, should_cancel=lambda: True)
    assert not target.exists()


@pytest.mark.parametrize("fail_verification", [False, True])
def test_replaced_archive_is_never_removed_or_accepted(reviewed, tmp_path, monkeypatch, fail_verification):
    import fpdb_3_legacy.hh_batch.package as package

    _, preview = reviewed
    target = tmp_path / "private.zip"
    replacement = tmp_path / "replacement.zip"
    verify = package._verify_archive
    contents = []

    def replace_before_verification(path, entries, cancel):
        # Even an identical archive at the same path belongs to another operation.
        contents.append(path.read_bytes())
        replacement.write_bytes(contents[0])
        replacement.replace(path)
        if fail_verification:
            raise OSError("verification failed")
        return verify(path, entries, cancel)

    monkeypatch.setattr(package, "_verify_archive", replace_before_verification)
    with pytest.raises(BatchError, match="package.write_failed|package.archive_invalid"):
        build_package(preview, [Selection(1)], target)
    assert target.read_bytes() == contents[0]
    assert not replacement.exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_direct_package_is_private_from_creation(reviewed, tmp_path, monkeypatch):
    _, preview = reviewed
    import fpdb_3_legacy.hh_batch.package as package

    target = tmp_path / "private.zip"
    write_entry = package._write_entry

    def check_permissions(archive, name, data):
        assert stat.S_IMODE(target.stat().st_mode) & 0o077 == 0
        write_entry(archive, name, data)

    monkeypatch.setattr(package, "_write_entry", check_permissions)
    build_package(preview, [Selection(1)], target)
    assert stat.S_IMODE(target.stat().st_mode) & 0o077 == 0


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_worker_publication_is_private_with_permissive_umask(reviewed, tmp_path, monkeypatch):
    # umask is process-wide. Keep the permissive setting in a fresh process.
    if os.environ.get("FPDB_TEST_UMASK_CHILD") != "1":
        env = dict(os.environ, FPDB_TEST_UMASK_CHILD="1")
        result = subprocess.run(
            ["python", "-m", "pytest", "-q", "-o", "addopts=",
             f"{__file__}::test_worker_publication_is_private_with_permissive_umask"],
            executable=sys.executable, env=env, capture_output=True, text=True, timeout=120, check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return
    from fpdb_3_legacy.hh_batch import staging
    from fpdb_3_legacy.hh_batch.client import BatchJob

    source, preview = reviewed
    original = source.read_bytes()
    target = tmp_path / "private.zip"
    publish = staging.publish_file
    checked = []

    def check_private(source_path, destination):
        assert stat.S_IMODE(source_path.stat().st_mode) & 0o077 == 0
        assert stat.S_IMODE(source_path.parent.stat().st_mode) & 0o077 == 0
        checked.append(True)
        publish(source_path, destination)

    monkeypatch.setattr(staging, "publish_file", check_private)
    previous = os.umask(0)
    try:
        with BatchJob.start_package(preview, [Selection(1, (1, 2), "M02")], target) as job:
            result = job.result(30)
    finally:
        os.umask(previous)
    assert checked == [True]
    assert stat.S_IMODE(target.stat().st_mode) & 0o077 == 0
    assert source.read_bytes() == original
    import hashlib

    assert hashlib.sha256(target.read_bytes()).hexdigest() == result.archive_sha256


def test_package_does_not_follow_existing_symlink(reviewed, tmp_path):
    _, preview = reviewed
    existing = tmp_path / "existing"
    existing.write_bytes(b"keep")
    target = tmp_path / "link.zip"
    try:
        target.symlink_to(existing)
    except OSError:
        pytest.skip("Symlinks are unavailable")
    with pytest.raises(BatchError):
        build_package(preview, [Selection(1)], target)
    assert target.is_symlink() and existing.read_bytes() == b"keep"


@pytest.mark.parametrize("mutation", ["extra", "content", "name", "comment"])
def test_archive_is_reopened_and_rejected_before_publication(reviewed, tmp_path, monkeypatch, mutation):
    import fpdb_3_legacy.hh_batch.package as package

    _, preview = reviewed
    target = tmp_path / "private.zip"
    write_entry = package._write_entry

    def altered(archive, name, data):
        if name == "history-0001.txt":
            if mutation == "extra":
                write_entry(archive, "unselected.txt", b"PRIVATE_MARKER")
            elif mutation == "content":
                data = bytes([data[0] ^ 1]) + data[1:]
            elif mutation == "name":
                name = "../private.txt"
            elif mutation == "comment":
                archive.comment = b"PRIVATE_MARKER"
        write_entry(archive, name, data)

    monkeypatch.setattr(package, "_write_entry", altered)
    with pytest.raises(BatchError, match="package.archive_invalid"):
        build_package(preview, [Selection(1, (1, 2), "M02")], target)
    assert not target.exists()


def test_archive_verification_rejects_corruption_and_cancellation(tmp_path):
    from fpdb_3_legacy.hh_batch.package import _verify_archive

    path = tmp_path / "broken.zip"
    path.write_bytes(b"not a zip")
    with pytest.raises(BatchError, match="package.archive_invalid"):
        _verify_archive(path, [("history-0001.txt", b"data")], None)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("history-0001.txt", b"data")
    with pytest.raises(BatchError, match="package.cancelled"):
        _verify_archive(path, [("history-0001.txt", b"data")], lambda: True)


def test_worker_rejects_archive_changed_after_verification(reviewed, tmp_path):
    from fpdb_3_legacy.hh_batch.client import BatchJob

    _, preview = reviewed
    target = tmp_path / "private.zip"
    with BatchJob.start_package(preview, [Selection(1, (1, 2), "M02")], target) as job:
        job._process.wait(timeout=30)
        partial = job._session._partial_archive
        assert partial is not None and partial.exists()
        partial.write_bytes(b"changed after verification")
        with pytest.raises(BatchError, match="package.archive_invalid"):
            job.result(30)
        assert not partial.parent.exists()
    assert not target.exists()
    assert not list(tmp_path.glob(".fpdb-anon-*"))


@pytest.mark.parametrize("side", ["before", "after"])
def test_archive_rejects_bytes_outside_the_zip_index(tmp_path, side):
    from fpdb_3_legacy.hh_batch import package

    path = tmp_path / "archive.zip"
    entries = [("history-0001.txt", b"reviewed")]
    with zipfile.ZipFile(path, "w") as archive:
        package._write_entry(archive, *entries[0])
    assert package._verify_archive(path, entries, None)
    original = path.read_bytes()
    marker = b"PRIVATE_MARKER"
    path.write_bytes(marker + original if side == "before" else original + marker)
    with pytest.raises(BatchError, match="package.archive_invalid"):
        package._verify_archive(path, entries, None)


def test_publication_uses_the_verified_snapshot(reviewed, tmp_path, monkeypatch):
    from fpdb_3_legacy.hh_batch import staging
    from fpdb_3_legacy.hh_batch.client import BatchJob

    _, preview = reviewed
    target = tmp_path / "private.zip"
    publish = staging.publish_file
    with BatchJob.start_package(preview, [Selection(1, (1, 2), "M02")], target) as job:
        job._process.wait(timeout=30)
        partial = job._session._partial_archive
        original = partial.read_bytes()

        def replace_worker_path(source, destination):
            partial.write_bytes(b"PRIVATE_MARKER")
            publish(source, destination)

        monkeypatch.setattr(staging, "publish_file", replace_worker_path)
        job.result(30)
        assert not partial.parent.exists()
        assert not list(tmp_path.glob(".fpdb-partial-*"))
    assert target.read_bytes() == original


def test_concurrent_packages_cannot_replace_the_winner(reviewed, tmp_path, monkeypatch):
    from fpdb_3_legacy.hh_batch import staging
    from fpdb_3_legacy.hh_batch.client import BatchJob

    source, preview = reviewed
    original = source.read_bytes()
    staged = staging.read_validated_outputs(preview)
    target = tmp_path / "private.zip"
    publish = staging._publish_directory
    barrier = threading.Barrier(2, timeout=30)

    def publish_together(verified, destination):
        if destination == target:
            barrier.wait()
        publish(verified, destination)

    def collect(job):
        try:
            return job.result(30)
        except BatchError as error:
            return error

    monkeypatch.setattr(staging, "_publish_directory", publish_together)
    with (
        BatchJob.start_package(preview, [Selection(1, (1, 2), "M02")], target) as first,
        BatchJob.start_package(preview, [Selection(1, (1, 2), "S01")], target) as second,
        ThreadPoolExecutor(max_workers=2) as executor,
    ):
        results = list(executor.map(collect, (first, second)))

    failures = [result for result in results if isinstance(result, BatchError)]
    winners = [result for result in results if not isinstance(result, BatchError)]
    assert len(failures) == len(winners) == 1, [
        result.code if isinstance(result, BatchError) else "published" for result in results
    ]
    assert failures[0].code == "save.destination_exists"
    with zipfile.ZipFile(target) as archive:
        report = json.loads(archive.read("privacy-report.json"))
        case = report["files"][0]["case"]
        assert case == ("S01" if isinstance(results[0], BatchError) else "M02")
        assert report["selected_hands"] == 2
    assert source.read_bytes() == original
    assert staging.read_validated_outputs(preview) == staged
    assert not list(tmp_path.glob(".fpdb-verified-*"))
