"""Process isolation, private staging and safe publication of a batch (#1626).

Everything is synthetic. The worker process is real; its engine and packager
are doubles (``tests/helpers/hh_isolation_double.py``).
"""

# An assertion names the empty value it expects.
# pylint: disable=use-implicit-booleaness-not-comparison,too-many-lines

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import runpy
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import zipfile
from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from fpdb_3_legacy import anonymize_hh
from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.hh_batch import client, protocol, staging, worker
from fpdb_3_legacy.hh_batch.contracts import (
    BatchError,
    BatchOptions,
    BatchReport,
    FileResult,
    FileState,
    Finding,
    HandEntry,
    InputStatus,
    PreviewResult,
    Profile,
    Selection,
    Severity,
    SourceItem,
)
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.helpers.hh_isolation_double import ALIASES, MARKER
from tests.helpers.hh_synthetic import HOLDEM_HAND, STUD_HI_HAND

REPO = Path(__file__).resolve().parent.parent
POSIX_USER = hasattr(os, "getuid") and os.getuid() != 0
UNRELATED = {"Alice": "Xavier", "Bob": "Yvonne", "Charlie": "Zoran", "David": "Wanda", "Emma": "Ulrich"}


@pytest.fixture(autouse=True)
def private_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Staging and HOME of this test only; no job survives it."""
    temp, home = tmp_path / "systemp", tmp_path / "home"
    temp.mkdir()
    home.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    monkeypatch.setenv("TMPDIR", str(temp))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("HH_DOUBLE", raising=False)
    monkeypatch.delenv("HH_DOUBLE_PACKAGE", raising=False)
    yield tmp_path
    client.close_all()


@pytest.fixture
def double(monkeypatch: pytest.MonkeyPatch):
    """Start workers through the scripted engine; returns a behaviour setter."""
    monkeypatch.setattr(
        client,
        "_worker_command",
        lambda: [sys.executable, "-m", "tests.helpers.hh_isolation_double"],
    )

    def behave(mode: str) -> None:
        monkeypatch.setenv("HH_DOUBLE", mode)

    return behave


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _sources(tmp_path: Path) -> list[Path]:
    return [
        _write(tmp_path / "in" / "one" / "hh.txt", STUD_HI_HAND),
        _write(tmp_path / "in" / "two" / "hh.txt", HOLDEM_HAND),
    ]


def _snapshot(paths: list[Path]) -> list[bytes]:
    return [path.read_bytes() for path in paths]


def _jobs() -> list[str]:
    return sorted(path.name for path in staging.staging_root().glob("job-*"))


def _files(folder: Path) -> list[Path]:
    return [path for path in folder.rglob("*") if path.is_file()]


def _partials(folder: Path) -> list[Path]:
    return list(folder.rglob(f"{staging.PARTIAL_PREFIX}*"))


def _until(condition, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def _preview(tmp_path: Path, **options) -> tuple[PreviewResult, list[Path]]:
    """A reviewed preview built in process, as ``commit`` receives one."""
    sources = _sources(tmp_path)
    stage = tmp_path / "stage"
    (stage / "out").mkdir(parents=True)
    items, results, digests = [], [], {}
    for ordinal, path in enumerate(sources):
        data = path.read_bytes()
        items.append(
            SourceItem(ordinal, path, InputStatus.SUPPORTED, sha256=hashlib.sha256(data).hexdigest(), size=len(data))
        )
        output = f"output {ordinal}\n".encode()
        (stage / "out" / f"hands_{ordinal}.txt").write_bytes(output)
        digests[ordinal] = hashlib.sha256(output).hexdigest()
        results.append(FileResult(ordinal, FileState.VALIDATED, f"hands_{ordinal}.txt", hands=1))
    preview = PreviewResult(
        report=BatchReport(options.get("profile", Profile.CONTRIBUTOR), tuple(results)),
        items=tuple(items),
        staging_dir=stage,
        mapping={"names": dict(ALIASES), "hand": {"880000000001": "1"}},
        options=BatchOptions(**options),
        output_sha256=digests,
    )
    return preview, sources


def _rename_output(preview: PreviewResult, ordinal: int, name: str) -> PreviewResult:
    files = tuple(replace(f, output_name=name) if f.ordinal == ordinal else f for f in preview.report.files)
    return replace(preview, report=replace(preview.report, files=files))


def _refused(preview: PreviewResult, destination: Path, code: str) -> None:
    with pytest.raises(BatchError) as caught:
        staging.commit(preview, destination)
    assert caught.value.code == code


# -- serialisation -----------------------------------------------------------


def test_every_field_survives_the_process_boundary(tmp_path: Path) -> None:
    finding = Finding("privacy.unknown_line", Severity.WARNING, 1, 2, {"count": 3})
    preview = PreviewResult(
        report=BatchReport(
            Profile.DEVELOPER_FIXTURE,
            (FileResult(1, FileState.REJECTED, "a.txt", 4, (finding,), "PokerStars", "summary", ("razz",)),),
            (finding,),
            {"chat": 2},
            ("buy_in",),
            cancelled=True,
        ),
        items=(SourceItem(1, tmp_path / "bad\udcff.txt", InputStatus.DUPLICATE, "inventory.duplicate", "r", "s", 9),),
        staging_dir=tmp_path,
        mapping={"names": {"Alice": "p1"}, "table": {}},
        options=BatchOptions(Profile.DEVELOPER_FIXTURE, "Alice", tmp_path / "m.json", timedelta(days=-3), "PokerStars"),
        hero="Alice",
        time_shift=timedelta(seconds=1.5),
        output_sha256={1: "abc"},
        hands=(HandEntry(1, 0, "studhi"),),
    )

    wire = json.dumps(worker.preview_to_json(preview))

    assert worker.preview_from_json(json.loads(wire), tmp_path) == preview


def test_a_result_cannot_name_a_file_outside_its_folder(tmp_path: Path) -> None:
    preview, _ = _preview(tmp_path)
    data = worker.preview_to_json(_rename_output(preview, 0, "../escape.txt"))

    with pytest.raises(BatchError, match="save.unsafe_name"):
        worker.preview_from_json(data, tmp_path)


# -- job directories ---------------------------------------------------------


def test_job_directories_are_private_distinct_and_removed() -> None:
    first, second = staging.create_job(), staging.create_job()
    assert first.path != second.path
    if os.name == "posix":
        assert stat.S_IMODE(first.path.stat().st_mode) == 0o700
        assert stat.S_IMODE(staging.staging_root().stat().st_mode) == 0o700
    assert staging.sweep_stale() == 0  # both are held

    first.release()
    second.release()
    second.release()

    assert _jobs() == []


def test_what_a_killed_process_left_behind_is_swept(tmp_path: Path) -> None:
    keep = _write(tmp_path / "keep" / "file.txt", "mine")
    script = (
        "import sys, time\n"
        "from pathlib import Path\n"
        "from fpdb_3_legacy.hh_batch import staging\n"
        "job = staging.create_job()\n"
        "(job.stage / 'private.txt').write_text('private')\n"
        "partial = staging.make_partial_dir(job.stage, Path(sys.argv[1]) / 'out')\n"
        "(partial / 'half.txt').write_text('half')\n"
        "staging.journal(job.stage, Path(sys.argv[2]))\n"  # not one of ours: must be left alone
        "print(job.path, flush=True)\n"
        "time.sleep(600)\n"
    )
    owner = subprocess.Popen(  # pylint: disable=consider-using-with  # nosemgrep
        [sys.executable, "-c", script, str(tmp_path), str(keep)], cwd=REPO, stdout=subprocess.PIPE, text=True
    )
    try:
        assert owner.stdout is not None
        job_dir = Path(owner.stdout.readline().strip())
        assert staging.sweep_stale() == 0
        assert job_dir.is_dir()
    finally:
        owner.kill()
        owner.wait()

    job = staging.create_job()  # a later run sweeps before anything else

    assert not job_dir.exists()
    assert not staging.lock_path(job_dir).exists()
    assert _partials(tmp_path) == []
    assert keep.read_text(encoding="utf-8") == "mine"
    job.release()


# -- publication -------------------------------------------------------------


def test_a_reviewed_batch_is_published_and_nothing_else(tmp_path: Path) -> None:
    preview, sources = _preview(tmp_path)
    (preview.staging_dir / "out" / "unreviewed.txt").write_text("x")
    originals = _snapshot(sources)
    destination = tmp_path / "saved"

    assert staging.commit(preview, destination) == preview.report

    assert sorted(path.name for path in destination.iterdir()) == ["hands_0.txt", "hands_1.txt"]
    assert (destination / "hands_1.txt").read_bytes() == b"output 1\n"
    assert _snapshot(sources) == originals
    assert _partials(tmp_path) == []
    assert not list(tmp_path.glob("*.json"))  # the mapping stayed in memory


@pytest.mark.parametrize("kind", ["empty folder", "folder", "file", "dangling link", "original"])
def test_nothing_existing_is_ever_replaced(tmp_path: Path, kind: str) -> None:
    preview, sources = _preview(tmp_path)
    destination = tmp_path / "saved"
    if kind == "empty folder":
        destination.mkdir()
    elif kind == "folder":
        _write(destination / "hands_0.txt", "older output")
    elif kind == "file":
        _write(destination, "older")
    elif kind == "dangling link":
        destination.symlink_to(tmp_path / "nowhere")
    else:
        destination = sources[0]
    originals = _snapshot(sources)

    _refused(preview, destination, "save.destination_exists")

    assert _snapshot(sources) == originals
    assert _partials(tmp_path) == []
    if kind == "folder":
        assert (destination / "hands_0.txt").read_text(encoding="utf-8") == "older output"
    if kind == "empty folder":
        assert list(destination.iterdir()) == []


def test_a_folder_appearing_during_the_save_is_not_replaced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    preview, _ = _preview(tmp_path)
    destination = tmp_path / "saved"
    check = staging.check_sources

    def appear(reviewed):
        destination.mkdir()
        check(reviewed)

    monkeypatch.setattr(staging, "check_sources", appear)

    _refused(preview, destination, "save.destination_exists")

    assert list(destination.iterdir()) == []
    assert _partials(tmp_path) == []


@pytest.mark.parametrize("how", ["direct", "through a link", "other case"])
def test_the_output_stays_out_of_the_selected_folders(tmp_path: Path, how: str) -> None:
    preview, sources = _preview(tmp_path)
    staging.record_inputs(preview.staging_dir, [tmp_path / "in"])
    destination = tmp_path / "in" / "saved"
    if how == "through a link":
        (tmp_path / "shortcut").symlink_to(tmp_path / "in" / "one", target_is_directory=True)
        destination = tmp_path / "shortcut" / "saved"
    elif how == "other case":
        if not (tmp_path / "IN").exists():
            pytest.skip("case-sensitive filesystem")
        destination = tmp_path / "IN" / "saved"

    _refused(preview, destination, "save.destination_inside_input")

    assert sorted(_files(tmp_path / "in")) == sorted(sources)


def test_a_single_selected_file_allows_an_output_beside_it(tmp_path: Path) -> None:
    preview, sources = _preview(tmp_path)
    staging.record_inputs(preview.staging_dir, sources)

    staging.commit(preview, sources[0].parent / "saved")


def test_without_a_record_the_source_folders_are_protected(tmp_path: Path) -> None:
    preview, sources = _preview(tmp_path)

    _refused(preview, sources[0].parent / "saved", "save.destination_inside_input")


def _files_changed(preview: PreviewResult, **changes) -> PreviewResult:
    files = (preview.report.files[0], replace(preview.report.files[1], **changes))
    return replace(preview, report=replace(preview.report, files=files))


def _edit(path: Path, data: bytes) -> None:
    path.write_bytes(data)


def _link_output(preview: PreviewResult, sources: list[Path]) -> None:
    staged = preview.staging_dir / "out" / "hands_1.txt"
    staged.unlink()
    staged.symlink_to(sources[1])


# What happens between the review and the save. A change either edits the disk
# (and returns None) or returns the altered preview.
CHANGES = {
    "source edited": ("save.source_changed", lambda p, s: _edit(s[1], b"edited")),
    "source removed": ("save.source_changed", lambda p, s: s[1].unlink()),
    "source never fingerprinted": (
        "save.source_changed",
        lambda p, s: replace(p, items=(p.items[0], replace(p.items[1], sha256=""))),
    ),
    "output edited": ("save.staging_changed", lambda p, s: _edit(p.staging_dir / "out" / "hands_1.txt", b"Alice")),
    "output not fingerprinted": (
        "save.staging_changed",
        lambda p, s: replace(p, output_sha256={0: p.output_sha256[0]}),
    ),
    "output missing": ("save.staging_invalid", lambda p, s: (p.staging_dir / "out" / "hands_1.txt").unlink()),
    "output is a link": ("save.staging_invalid", _link_output),
    "supported file without result": (
        "save.incomplete_batch",
        lambda p, s: replace(p, report=replace(p.report, files=p.report.files[:1])),
    ),
    "rejected file": ("save.not_ready", lambda p, s: _files_changed(p, state=FileState.REJECTED)),
    "cancelled": ("save.not_ready", lambda p, s: replace(p, report=replace(p.report, cancelled=True))),
    "same names but case": ("save.name_collision", lambda p, s: _files_changed(p, output_name="HANDS_0.TXT")),
    "output name with a folder": ("save.unsafe_name", lambda p, s: _files_changed(p, output_name="../hands_1.txt")),
    "reserved output name": ("save.unsafe_name", lambda p, s: _files_changed(p, output_name="CON.txt")),
}


@pytest.mark.parametrize("change", CHANGES)
def test_only_exactly_what_was_reviewed_is_published(tmp_path: Path, change: str) -> None:
    preview, sources = _preview(tmp_path)
    code, apply = CHANGES[change]
    preview = apply(preview, sources) or preview

    _refused(preview, tmp_path / "saved", code)

    assert not (tmp_path / "saved").exists()
    assert _partials(tmp_path) == []


def _fail_second_write(monkeypatch: pytest.MonkeyPatch) -> None:
    write, calls = staging.write_private, []

    def failing(path: Path, data: bytes) -> None:
        calls.append(path)
        if len(calls) == 2:
            raise OSError(28, "disk full")
        write(path, data)

    monkeypatch.setattr(staging, "write_private", failing)


def test_a_write_failure_on_the_second_file_leaves_no_partial_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mapping = tmp_path / "maps" / "map.json"
    preview, sources = _preview(tmp_path, mapping_path=mapping)
    originals = _snapshot(sources)
    with monkeypatch.context() as broken:
        _fail_second_write(broken)
        _refused(preview, tmp_path / "saved", "save.write_failed")

    assert not (tmp_path / "saved").exists()
    assert not mapping.exists()
    assert _partials(tmp_path) == []
    assert _snapshot(sources) == originals

    staging.commit(preview, tmp_path / "saved")  # the retry succeeds
    assert len(_files(tmp_path / "saved")) == 2


@pytest.mark.skipif(not POSIX_USER, reason="needs POSIX permissions")
def test_a_read_only_destination_is_reported(tmp_path: Path) -> None:
    preview, _ = _preview(tmp_path)
    locked = tmp_path / "locked"
    locked.mkdir(mode=0o500)
    try:
        _refused(preview, locked / "saved", "save.permission_denied")
    finally:
        locked.chmod(0o700)
    assert list(locked.iterdir()) == []


def test_a_missing_parent_is_reported(tmp_path: Path) -> None:
    preview, _ = _preview(tmp_path)

    _refused(preview, tmp_path / "absent" / "saved", "save.destination_unavailable")


# -- private mapping ---------------------------------------------------------


def test_the_mapping_is_versioned_private_and_only_extended(tmp_path: Path) -> None:
    mapping = tmp_path / "maps" / "map.json"
    preview, _ = _preview(tmp_path, mapping_path=mapping)
    preview = replace(preview, mapping={**preview.mapping, "time_shift": {"s": "-3024000"}})

    staging.commit(preview, tmp_path / "first")
    second = replace(preview, mapping={"names": {"Frank": "p9"}})
    staging.commit(second, tmp_path / "second")

    data = json.loads(mapping.read_text(encoding="utf-8"))
    assert data["format"] == "fpdb-hh-batch-map/1"
    assert data["names"] == {**ALIASES, "Frank": "p9"}
    assert data["hand"] == {"880000000001": "1"}
    assert data["time_shift"] == {"s": "-3024000"}  # kept for the next run
    assert staging.load_mapping(mapping, Profile.CONTRIBUTOR)["names"] == data["names"]
    if os.name == "posix":
        assert stat.S_IMODE(mapping.stat().st_mode) == 0o600
    assert _partials(tmp_path) == []


@pytest.mark.parametrize(
    ("content", "code"),
    [
        ("not json", "save.mapping_unrelated"),
        ('{"names": {"Alice": "p1"}}', "save.mapping_unrelated"),  # no marker: a developer file
        ('{"format": "fpdb-hh-batch-map/2", "names": {}}', "save.mapping_unrelated"),
        ('{"settings": true}', "save.mapping_unrelated"),
        ('{"format": "fpdb-hh-batch-map/1", "names": {"Alice": "p7"}}', "save.mapping_conflict"),
        ('{"format": "fpdb-hh-batch-map/1", "names": {"Frank": "P1"}}', "save.mapping_conflict"),
    ],
)
def test_a_foreign_or_contradicting_mapping_is_left_alone(tmp_path: Path, content: str, code: str) -> None:
    mapping = _write(tmp_path / "map.json", content)
    preview, _ = _preview(tmp_path, mapping_path=mapping)

    _refused(preview, tmp_path / "saved", code)

    assert mapping.read_text(encoding="utf-8") == content
    assert not (tmp_path / "saved").exists()


def test_the_developer_fixture_keeps_the_cli_mapping_file(tmp_path: Path) -> None:
    mapping = tmp_path / "map.json"
    anonymize_hh.Mapping(names={"Frank": "alice"}).save(mapping)
    preview, _ = _preview(tmp_path, profile=Profile.DEVELOPER_FIXTURE, mapping_path=mapping)
    preview = replace(preview, mapping={"names": {"Charlie": "Hero"}, "tokens": {}})

    staging.commit(preview, tmp_path / "saved")

    loaded = anonymize_hh.Mapping.load(mapping)
    assert loaded.names == {"Frank": "alice", "Charlie": "Hero"}
    assert "format" not in json.loads(mapping.read_text(encoding="utf-8"))


@pytest.mark.parametrize("fails_at", ["writing", "renaming"])
def test_a_mapping_that_cannot_be_kept_withdraws_the_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fails_at: str
) -> None:
    old = '{"format": "fpdb-hh-batch-map/1", "names": {"Frank": "p9"}}'
    mapping = _write(tmp_path / "maps" / "map.json", old)
    preview, _ = _preview(tmp_path, mapping_path=mapping)

    def fail(*args, **kwargs):
        raise OSError(28, "disk full")

    if fails_at == "writing":
        write = staging.write_private
        monkeypatch.setattr(
            staging, "write_private", lambda path, data: fail() if "map-" in path.name else write(path, data)
        )
    else:
        publish = staging._publish_directory
        monkeypatch.setattr(
            staging, "_publish_directory", lambda source, target: fail() if source.name == "map-private.json"
            else publish(source, target),
        )

    _refused(preview, tmp_path / "saved", "save.mapping_failed")

    assert not (tmp_path / "saved").exists()
    assert mapping.read_text(encoding="utf-8") == old
    assert _partials(tmp_path) == []


@pytest.mark.parametrize(
    ("where", "code"),
    [
        ("in the destination", "save.mapping_unsafe"),
        ("in the repository", "save.mapping_unsafe"),
        ("in the selection", "save.mapping_inside_input"),
        ("on a source", "save.mapping_inside_input"),
        ("a link", "save.mapping_unsafe"),
    ],
)
def test_the_mapping_is_never_written_where_it_would_travel_or_destroy(tmp_path: Path, where: str, code: str) -> None:
    destination = tmp_path / "saved"
    link = tmp_path / "link.json"
    link.symlink_to(tmp_path / "target.json")
    path = {
        "in the destination": tmp_path / "SAVED" / "map.json",
        "in the repository": REPO / "hh-map-must-not-exist.json",
        "in the selection": tmp_path / "in" / "map.json",
        "on a source": tmp_path / "in" / "one" / "hh.txt",
        "a link": link,
    }[where]
    preview, sources = _preview(tmp_path, mapping_path=path)
    staging.record_inputs(preview.staging_dir, [tmp_path / "in"])
    originals = _snapshot(sources)

    _refused(preview, destination, code)

    assert not destination.exists()
    assert not (tmp_path / "target.json").exists()
    assert not (REPO / "hh-map-must-not-exist.json").exists()
    assert _snapshot(sources) == originals


# -- the worker process ------------------------------------------------------


def test_the_whole_job_life(tmp_path: Path, double) -> None:
    double("ok")
    sources = _sources(tmp_path)
    originals = _snapshot(sources)

    job = client.BatchJob.start_preview(sources, BatchOptions(hero="Charlie"))
    preview = job.result(60)

    assert job.done()
    assert [(p.stage, p.done, p.total) for p in job.poll()][-1] == ("transform", 2, 2)
    assert job.poll() == []
    assert preview.report.ready
    assert preview.options.hero == "Charlie"
    job_dir = preview.staging_dir.parent
    assert not (job_dir / worker.RESULT).exists()  # the private mapping: read, then gone
    if os.name == "posix":
        private = [preview.staging_dir / "out", job_dir, *_files(job_dir)]
        assert {stat.S_IMODE(path.stat().st_mode) & 0o077 for path in private} == {0}

    assert job.save(tmp_path / "saved") == preview.report
    # Saving leaves the staging usable for the package.
    package = client.BatchJob.start_package(preview, [Selection(0), Selection(1, (0,), "S01")], tmp_path / "hands.zip")
    result = package.result(60)

    assert result.path == tmp_path.resolve() / "hands.zip"
    assert result.offer_text == "2 selection(s)"
    assert zipfile.ZipFile(result.path).namelist() == list(result.entries)  # pylint: disable=consider-using-with
    assert _partials(tmp_path) == []
    assert _snapshot(sources) == originals
    package.close()
    job.close()
    job.close()
    assert _jobs() == []
    with pytest.raises(BatchError, match="worker.closed"):
        job.save(tmp_path / "again")
    assert _files(tmp_path / "home") == []


def test_an_existing_archive_is_refused_before_any_work(tmp_path: Path, double) -> None:
    double("ok")
    with client.BatchJob.start_preview(_sources(tmp_path), BatchOptions()) as job:
        preview = job.result(60)
        existing = _write(tmp_path / "hands.zip", "older")

        with pytest.raises(BatchError, match="save.destination_exists"):
            client.BatchJob.start_package(preview, [], existing)

        assert existing.read_text(encoding="utf-8") == "older"


def test_a_source_edited_after_the_preview_is_not_packaged(tmp_path: Path, double) -> None:
    double("ok")
    sources = _sources(tmp_path)
    with client.BatchJob.start_preview(sources, BatchOptions()) as job:
        preview = job.result(60)
        sources[0].write_text("changed", encoding="utf-8")
        with client.BatchJob.start_package(preview, [], tmp_path / "hands.zip") as package:
            with pytest.raises(BatchError, match="save.source_changed"):
                package.result(60)
        with pytest.raises(BatchError, match="save.source_changed"):
            job.save(tmp_path / "saved")
    assert not (tmp_path / "hands.zip").exists()
    assert not (tmp_path / "saved").exists()


@pytest.mark.parametrize(
    ("mode", "code", "params"),
    [
        ("error", "privacy.unknown_line", {"file_ordinal": 0}),
        ("boom", "worker.internal", {"error": "ValueError"}),
        ("exit", "worker.internal", {"error": "SystemExit"}),
        ("late", "worker.internal", {"error": "ValueError"}),
        ("crash", "worker.crashed", {"exit": 9}),
    ],
)
def test_failures_come_back_as_codes_only_and_clean_up(
    tmp_path: Path, double, mode: str, code: str, params: dict
) -> None:
    double(mode)
    sources = _sources(tmp_path)
    job = client.BatchJob.start_preview(sources, BatchOptions())
    _until(job.done)

    with pytest.raises(BatchError) as caught:
        job.result()

    assert (caught.value.code, caught.value.params) == (code, params)
    assert caught.value.__context__ is None
    assert _jobs() == []

    double("ok")  # restart: an independent job
    with client.BatchJob.start_preview(sources, BatchOptions()) as retry:
        assert retry.result(60).report.ready


@pytest.mark.parametrize("mode", ["block", "hang"])
def test_cancel_stops_the_worker_and_removes_everything(
    tmp_path: Path, double, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    monkeypatch.setattr(client, "CANCEL_GRACE_SECONDS", 0.5)
    double(mode)
    job = client.BatchJob.start_preview(_sources(tmp_path), BatchOptions())
    _until(lambda: job.poll() != [])

    started = time.monotonic()
    job.cancel()
    assert time.monotonic() - started < 0.4  # never blocks the caller
    _until(job.done)

    with pytest.raises(BatchError, match="worker.cancelled"):
        job.result()
    assert _jobs() == []


def test_closing_a_running_job_stops_it(tmp_path: Path, double, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client, "CANCEL_GRACE_SECONDS", 0.2)
    double("hang")
    job = client.BatchJob.start_preview(_sources(tmp_path), BatchOptions())
    _until(lambda: job.poll() != [])
    process = job._process
    monkeypatch.setattr(client, "CANCEL_GRACE_SECONDS", 60)

    started = time.monotonic()
    client.close_all()  # what runs when the application exits
    assert time.monotonic() - started < 10  # killed at once, not after the grace period

    assert process.poll() is not None
    assert _jobs() == []


def test_a_cancelled_package_leaves_nothing_at_its_destination(
    tmp_path: Path, double, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client, "CANCEL_GRACE_SECONDS", 0.2)
    monkeypatch.setenv("HH_DOUBLE_PACKAGE", "hang")
    double("ok")
    with client.BatchJob.start_preview(_sources(tmp_path), BatchOptions()) as job:
        preview = job.result(60)
        package = client.BatchJob.start_package(preview, [], tmp_path / "hands.zip")
        _until(lambda: package.poll() != [])
        package.cancel()
        _until(package.done)

        assert not (tmp_path / "hands.zip").exists()
        assert _partials(tmp_path) == []
        job.save(tmp_path / "saved")  # the preview is untouched


def test_the_worker_leaves_when_its_owner_is_killed(tmp_path: Path) -> None:
    sources = _sources(tmp_path)
    script = (
        "import sys, time\n"
        "from fpdb_3_legacy.hh_batch import client\n"
        "from fpdb_3_legacy.hh_batch.contracts import BatchOptions\n"
        "client._worker_command = lambda: [sys.executable, '-m', 'tests.helpers.hh_isolation_double']\n"
        "job = client.BatchJob.start_preview(sys.argv[1:], BatchOptions())\n"
        "while not job.poll(): time.sleep(0.01)\n"
        "print(job._session.job.path, job._process.pid, flush=True)\n"
        "time.sleep(600)\n"
    )
    owner = subprocess.Popen(  # pylint: disable=consider-using-with  # nosemgrep
        [sys.executable, "-c", script, *map(str, sources)],
        cwd=REPO,
        env={**os.environ, "HH_DOUBLE": "hang"},
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert owner.stdout is not None
        job_dir = Path(owner.stdout.readline().split()[0])
        assert job_dir.is_dir()
    finally:
        owner.kill()
        owner.wait()

    # No sweep from here: the orphaned worker removes its own job and exits.
    deadline = time.monotonic() + 30
    while job_dir.exists() or staging.lock_path(job_dir).exists():
        # The orphan may remove a directory while rglob is enumerating it,
        # particularly on Windows. The cleanup deadline still governs success.
        try:
            left = [path.relative_to(job_dir).as_posix() for path in job_dir.rglob("*")]
        except FileNotFoundError:
            left = []
        assert time.monotonic() < deadline, f"job still there: {job_dir.exists()}, holding {left}"
        time.sleep(0.01)


def test_an_orphaned_worker_steps_out_of_its_job_before_removing_it(monkeypatch) -> None:
    # Exercise the POSIX cleanup path on every OS. Windows reaping has separate tests.
    monkeypatch.setattr(worker, "sys", types.SimpleNamespace(platform="linux"))
    # Windows refuses to remove a process's current directory; POSIX does not.
    job = staging.create_job()
    job.release()
    job.path.mkdir()
    staging.lock_path(job.path).touch()
    monkeypatch.chdir(job.path)
    seen: list[Path] = []
    left = threading.Event()

    with monkeypatch.context() as patched:
        patched.setattr(worker.staging, "discard", lambda _job_dir: seen.append(Path.cwd()))
        patched.setattr(worker.os, "_exit", lambda _code: left.set())
        worker._watch_owner(job.path)
        assert left.wait(10)

    assert seen == [job.path.parent.resolve()]
    staging.discard(job.path)


def test_orphan_cleanup_waits_for_active_work_and_requests_cancellation(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "sys", types.SimpleNamespace(platform="linux"))
    job = tmp_path / "job-0123456789abcdef"
    job.mkdir()
    staging.lock_path(job).touch()
    abandoned, cleaned, exited = threading.Event(), threading.Event(), threading.Event()
    monkeypatch.setattr(worker.staging, "abandoned", lambda _path: True)
    monkeypatch.setattr(worker, "_leave", lambda _path: cleaned.set())
    monkeypatch.setattr(worker.os, "_exit", lambda _code: exited.set())
    with worker._PUBLICATION_LOCK:
        worker._watch_owner(job, abandoned)
        assert abandoned.wait(5)
        assert not cleaned.is_set()
        assert worker._cancellation(None, "job", abandoned)()
    assert exited.wait(5)
    assert cleaned.is_set()


def test_an_orphaned_worker_that_cannot_answer_takes_its_job_along(monkeypatch) -> None:
    monkeypatch.setattr(worker, "sys", types.SimpleNamespace(platform="linux"))
    # The broken pipe reaches the worker before its watchdog looks again.
    job = staging.create_job()
    job.release()
    job.path.mkdir()
    (job.path / "result.json").write_text("{}", encoding="utf-8")
    staging.lock_path(job.path).touch()
    monkeypatch.chdir(job.path)
    read_end, write_end = os.pipe()
    os.close(read_end)

    try:
        with pytest.raises(OSError, match=""):
            worker._deliver(write_end, b"done\n", job.path)
    finally:
        os.close(write_end)

    assert not job.path.exists()
    assert not staging.lock_path(job.path).exists()


def test_a_worker_whose_owner_lives_keeps_its_job_when_the_answer_fails(monkeypatch) -> None:
    monkeypatch.setattr(worker, "_ORPHAN_WAIT", 0.1)
    job = staging.create_job()
    read_end, write_end = os.pipe()
    os.close(read_end)

    try:
        with pytest.raises(OSError, match=""):
            worker._deliver(write_end, b"done\n", job.path)
        assert job.path.is_dir()
    finally:
        os.close(write_end)
        job.release()


def test_a_partial_copy_that_cannot_be_removed_stays_noted(tmp_path: Path, monkeypatch) -> None:
    job = staging.create_job()
    partial = tmp_path / f"{staging.PARTIAL_PREFIX}partial-held"
    partial.mkdir()
    staging.journal(job.stage, partial)
    (job.stage / "private.txt").write_text("private", encoding="utf-8")
    # As on Windows while another process holds a file open.
    def held(_path):
        raise PermissionError

    with monkeypatch.context() as patched:
        patched.setattr(staging, "_remove", held)
        with pytest.raises(BatchError, match="worker.cleanup_failed"):
            job.release()

    assert (job.stage / "private.txt").exists()
    assert staging.lock_path(job.path).exists()
    staging.sweep_stale()
    assert not partial.exists()
    assert not job.path.exists()


def _run_worker_directly(job: staging.Job, request: dict, argv: list[str], mode: str) -> subprocess.CompletedProcess:
    line = protocol.encode(job.path.name, "request", job_dir=str(job.path), **request)
    return subprocess.run(  # nosemgrep
        argv, input=line, cwd=REPO, env={**os.environ, "HH_DOUBLE": mode}, capture_output=True, timeout=120, check=False
    )


def _messages(done: subprocess.CompletedProcess, job: staging.Job) -> list[dict]:
    return [protocol.decode(line, job.path.name) for line in done.stdout.splitlines()]


def test_nothing_a_converter_says_leaves_the_worker(tmp_path: Path) -> None:
    unreadable = _write(tmp_path / "in" / "bad.txt", f"PokerStars Hand #880000000009: {MARKER} broken\n\n")
    # Control: the converter does write that line to stderr when nothing stops it.
    control = subprocess.run(  # nosemgrep
        [
            sys.executable,
            "-c",
            "import sys, tempfile\n"
            "from pathlib import Path\n"
            "from fpdb_3_legacy import anonymize_hh\n"
            "from fpdb_3_legacy.PokerStarsToFpdb import PokerStars\n"
            "config = anonymize_hh._temp_config(Path(tempfile.mkdtemp()))\n"
            "PokerStars(config=config, in_path=sys.argv[1], autostart=True)\n",
            str(unreadable),
        ],
        cwd=REPO,
        env={**os.environ, "FPDB_DATA_DIR": str(tmp_path / "control")},
        capture_output=True,
        timeout=120,
        check=False,
    )
    assert MARKER.encode() in control.stderr + control.stdout

    job = staging.create_job()
    request = {
        "kind": "preview",
        "paths": [str(unreadable)],
        "options": worker.options_to_json(BatchOptions()),
    }
    argv = [sys.executable, "-m", "tests.helpers.hh_isolation_double"]
    done = _run_worker_directly(job, request, argv, "leak-then-succeed")

    assert (done.returncode, done.stderr) == (0, b"")
    assert MARKER.encode() not in done.stdout  # print() and fd 1 went nowhere
    assert _messages(done, job)[-1]["type"] == "completed"
    # The only place the marker may be is the staged copy of that input.
    leaked = [path for path in _files(job.path) if MARKER.encode() in path.read_bytes()]
    assert [path.name for path in leaked] == ["hands_0.txt"]
    job.release()


# -- identities stay with their own parse ------------------------------------


def _config(folder: Path):
    folder.mkdir()
    return anonymize_hh._temp_config(folder)


def _unrelated_hand(tmp_path: Path) -> Path:
    text = HOLDEM_HAND.replace("880000000002", "770000000002")
    for name, other in UNRELATED.items():
        text = text.replace(name, other)
    return _write(tmp_path / "unrelated" / "import.txt", text)


def _import(config, path: Path) -> set[str]:
    hands = PokerStars(config=config, in_path=str(path), autostart=True).getProcessedHands()
    return {player[1] for hand in hands for player in hand.players}


def test_an_overlapping_parse_in_one_process_no_longer_leaks(tmp_path: Path) -> None:
    """Since #1647 and #1649 each parse observes its own seats; the worker stays (#1625)."""
    config = _config(tmp_path / "config")
    source = _sources(tmp_path)[0]
    unrelated = _unrelated_hand(tmp_path)

    def overlapping(**kwargs):
        _import(config, unrelated)  # what another thread of the GUI would be doing
        return PokerStars(**kwargs)

    parsed = anonymize_hh._parse(overlapping, config, source)

    assert set(parsed.seated) == set(ALIASES)


def test_two_batches_and_an_unrelated_import_do_not_contaminate_each_other(
    tmp_path: Path, double, monkeypatch: pytest.MonkeyPatch
) -> None:
    double("parse")
    original = Hand.addPlayer
    config = _config(tmp_path / "config")
    before = (tmp_path / "config" / "HUD_config.xml").read_bytes()
    database = config.dir_database
    other_batch = _write(
        tmp_path / "other" / "hh.txt", _unrelated_hand(tmp_path).read_text().replace("Xavier", "Victor")
    )
    jobs, barriers = [], []
    for label, source in (("a", _sources(tmp_path)[0]), ("b", other_batch)):
        barrier = tmp_path / f"barrier-{label}"
        barrier.mkdir()
        monkeypatch.setenv("HH_BARRIER", str(barrier))
        jobs.append(client.BatchJob.start_preview([source], BatchOptions()))
        barriers.append(barrier)
    _until(lambda: all((barrier / "collecting").exists() for barrier in barriers))

    # Both workers are collecting seats right now, neither with a replaced method.
    assert [json.loads((barrier / "collecting").read_text()) for barrier in barriers] == [True, True]
    assert Hand.addPlayer is original
    assert _import(config, _unrelated_hand(tmp_path)) == set(UNRELATED.values())
    for barrier in barriers:
        (barrier / "go").touch()
    previews = [job.result(60) for job in jobs]

    seated = [set(json.loads((barrier / "seated").read_text())) for barrier in barriers]
    assert seated == [set(ALIASES), {"Victor", "Yvonne", "Zoran", "Wanda", "Ulrich"}]
    assert previews[0].staging_dir != previews[1].staging_dir
    assert [item.path for preview in previews for item in preview.items] == [
        tmp_path / "in" / "one" / "hh.txt",
        other_batch,
    ]
    assert Hand.addPlayer is original
    assert (tmp_path / "config" / "HUD_config.xml").read_bytes() == before
    assert config.dir_database == database


def test_the_gui_side_imports_no_converter() -> None:
    script = (
        "import sys\n"
        "import fpdb_3_legacy.hh_batch.client\n"
        "banned = ('anonymize_hh', 'Configuration', 'HandHistoryConverter', 'Hand', 'parser_registry')\n"
        "print([name for name in banned if f'fpdb_3_legacy.{name}' in sys.modules])\n"
        "print('PySide6.QtCore' in sys.modules)\n"
    )
    done = subprocess.run(  # nosemgrep
        [sys.executable, "-c", script], cwd=REPO, capture_output=True, text=True, check=True
    )

    assert done.stdout.split() == ["[]", "False"]  # nor Qt: the CLI must not need it


# -- packaged builds ---------------------------------------------------------


def _unready_package_request(tmp_path: Path) -> dict:
    """A request the worker answers without the engine or the packager."""
    preview, _ = _preview(tmp_path)
    preview = replace(preview, report=replace(preview.report, cancelled=True))
    return {
        "kind": "package",
        "preview": worker.preview_to_json(preview),
        "staging_dir": str(preview.staging_dir),
        "selections": [],
        "archive": str(tmp_path / "x.zip"),
        "descriptors": None,
    }


def test_the_real_worker_command_runs_the_worker(tmp_path: Path) -> None:
    preview, _ = _preview(tmp_path)
    preview = replace(preview, report=replace(preview.report, cancelled=True))

    with client.BatchJob.start_package(preview, [], tmp_path / "x.zip") as job:
        with pytest.raises(BatchError, match="save.not_ready"):
            job.result(60)


def test_a_frozen_launcher_without_streams_runs_the_worker(tmp_path: Path) -> None:
    job = staging.create_job()
    script = (
        "import sys\n"
        "sys.stdout = sys.stderr = None\n"  # a windowed build
        "from fpdb_3_legacy.subprocess_launch import dispatch_run_module\n"
        "dispatch_run_module(['fpdb', '--run-module', sys.argv[1]])\n"
    )
    argv = [sys.executable, "-c", script, worker.MODULE]

    done = _run_worker_directly(job, _unready_package_request(tmp_path), argv, "ok")

    assert done.returncode == 0
    assert _messages(done, job)[-1]["code"] == "save.not_ready"
    job.release()


def test_a_frozen_build_starts_the_worker_through_run_module(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)

    assert client._worker_command() == [sys.executable, "--run-module", worker.MODULE]


@pytest.mark.parametrize("platform", ["is_win", "is_darwin", "is_linux"])
def test_pyinstaller_is_told_about_the_worker(monkeypatch: pytest.MonkeyPatch, platform: str) -> None:
    compat = types.SimpleNamespace(is_win=False, is_darwin=False, is_linux=False)
    setattr(compat, platform, True)
    package = types.ModuleType("PyInstaller")
    package.compat = compat
    monkeypatch.setitem(sys.modules, "PyInstaller", package)

    hook = runpy.run_path(str(REPO / "tools" / "pyinstaller_hooks" / "hook-fpdb_3_legacy.subprocess_launch.py"))

    stages = "worker engine inventory identity policies policy_pokerstars integrity package"
    assert {f"fpdb_3_legacy.hh_batch.{name}" for name in stages.split()} <= set(hook["hiddenimports"])
    assert "fpdb_3_legacy.PokerStarsToFpdb" in hook["hiddenimports"]
    assert importlib.util.find_spec(worker.MODULE) is not None
    for name in ("client", "qt_job"):
        module = f"fpdb_3_legacy.hh_batch.{name}"
        assert module in hook["hiddenimports"]
        assert importlib.util.find_spec(module) is not None


@pytest.mark.parametrize("shipped", ["beside the package", "at the root"])
def test_the_temporary_config_is_found_in_a_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, shipped: str
) -> None:
    bundle = tmp_path / "bundle"
    (bundle / "fpdb_3_legacy").mkdir(parents=True)
    folder = bundle / "fpdb_3_legacy" if shipped == "beside the package" else bundle
    shutil.copy(REPO / "HUD_config.xml.example", folder / "HUD_config.xml.example")
    marker = b"\n<!-- synthetic bundled configuration -->\n"
    with (folder / "HUD_config.xml.example").open("ab") as stream:
        stream.write(marker)
    monkeypatch.setattr(anonymize_hh, "REPO", bundle)
    monkeypatch.setattr(anonymize_hh, "__file__", str(bundle / "fpdb_3_legacy" / "anonymize_hh.pyc"))
    (tmp_path / "work").mkdir()

    anonymize_hh._temp_config(tmp_path / "work")

    assert (tmp_path / "work" / "HUD_config.xml").is_file()
    assert marker in (tmp_path / "work" / "HUD_config.xml").read_bytes()


def test_the_real_engine_runs_in_the_worker(tmp_path: Path) -> None:
    pytest.importorskip("fpdb_3_legacy.hh_batch.engine")
    sources = _sources(tmp_path)
    originals = _snapshot(sources)

    with client.BatchJob.start_preview(sources, BatchOptions()) as job:
        preview = job.result(300)
        assert preview.items
        assert _snapshot(sources) == originals
    assert _jobs() == []


# -- the protocol, as the application reads it --------------------------------


def _session() -> client.Session:
    return client.Session(staging.create_job())


def _completed(session: client.Session, data: bytes) -> bytes:
    (session.job.path / worker.RESULT).write_bytes(data)
    return protocol.encode(session.job.path.name, "completed", digest=hashlib.sha256(data).hexdigest())


def _result_bytes(tmp_path: Path) -> bytes:
    preview, _ = _preview(tmp_path)
    return json.dumps(worker.preview_to_json(preview)).encode("ascii")


def test_fragmented_messages_are_reassembled(tmp_path: Path) -> None:
    session = _session()
    job = session.job.path.name
    progress = protocol.encode(job, "progress", phase="scan", done=1, total=2, file_ordinal=None)
    stream = progress + _completed(session, _result_bytes(tmp_path))

    for start in range(len(stream)):
        session.feed(stream[start : start + 1])
    session.finish(0)

    assert [(p.stage, p.done) for p in session.poll()] == [("scan", 1)]
    assert session.outcome().report.ready
    assert not (session.job.path / worker.RESULT).exists()
    session.release()


def _status(job: str, message_type: str = "progress", **changes) -> bytes:
    fields = {"phase": "scan", "done": 1, "total": 2, "file_ordinal": None, **changes}
    return protocol.encode(job, message_type, **fields)


BAD_STREAMS = {
    "not JSON": lambda job: b"Traceback\n",
    "not an object": lambda job: b"[1]\n",
    "another job": lambda job: _status("job-other"),
    "another version": lambda job: _status(job).replace(b'"v": 1', b'"v": 2'),
    "unknown type": lambda job: _status(job, "log"),
    "extra field": lambda job: _status(job, path="/private/name"),
    "text as a phase": lambda job: _status(job, phase="/private/name"),
    "text as a count": lambda job: _status(job, done="Alice"),
    "text as a reason": lambda job: protocol.encode(job, "failed", code="Alice broke", params={}),
    "path as a parameter": lambda job: protocol.encode(job, "failed", code="a.b", params={"x": "/p/x"}),
    "endless line": lambda job: b"x" * (protocol.MAX_STATUS_LINE + 1),
    "cancel from the worker": lambda job: protocol.encode(job, "cancel"),
}


@pytest.mark.parametrize("stream", BAD_STREAMS)
def test_a_malformed_message_never_enables_export(tmp_path: Path, stream: str) -> None:
    session = _session()
    session.feed(BAD_STREAMS[stream](session.job.path.name))
    session.feed(_completed(session, _result_bytes(tmp_path)))  # even a good one afterwards

    session.finish(0)

    assert session.broken
    assert (session.error.code, session.poll()) == ("worker.protocol", [])
    with pytest.raises(BatchError):
        session.save(tmp_path / "saved")
    assert _jobs() == []


@pytest.mark.parametrize(
    ("ending", "code"),
    [
        ("clean exit, nothing said", "worker.protocol"),
        ("stream cut inside the message", "worker.protocol"),
        ("message after completion", "worker.protocol"),
        ("completed, then a failing exit", "worker.crashed"),
        ("completed, then a signal", "worker.crashed"),
        ("result altered", "worker.bad_result"),
    ],
)
def test_completion_needs_the_message_and_a_clean_exit(tmp_path: Path, ending: str, code: str) -> None:
    session = _session()
    final = _completed(session, _result_bytes(tmp_path))
    exit_code, crashed = 0, False
    if ending == "clean exit, nothing said":
        final = b""
    elif ending == "stream cut inside the message":
        final = final[:-5]
    elif ending == "message after completion":
        final += _status(session.job.path.name)
    elif ending == "completed, then a failing exit":
        exit_code = 1
    elif ending == "completed, then a signal":
        exit_code, crashed = 9, True
    else:
        (session.job.path / worker.RESULT).write_bytes(b"{}")

    session.feed(final)
    session.finish(exit_code, crashed=crashed)

    assert session.error.code == code
    assert _jobs() == []


def test_nothing_private_is_on_the_command_line(tmp_path: Path) -> None:
    session = client.Session.preview(_sources(tmp_path), BatchOptions(hero="Charlie"))

    assert client._worker_command() == [sys.executable, "-u", "-m", worker.MODULE]
    assert b"Charlie" in session.request  # it goes down stdin instead
    assert session.environment()["FPDB_DATA_DIR"] == str(session.job.data)
    assert os.environ.get("FPDB_DATA_DIR") != str(session.job.data)
    session.release()
