"""Local archive plans never extract or run downloaded code (#1473)."""

import gzip
import io
import stat
import tarfile
import zipfile

import pytest

from fpdb_3_legacy.tiramisu.archive_plan import ArchivePlanError, archive_digest, compressed_limit, plan_archive


@pytest.mark.parametrize("kind", ["zip", "tar.gz"])
def test_plan_finds_nested_and_ambiguous_roots_without_extracting(tmp_path, kind):
    entries = {
        "wrapper/source/pyproject.toml": b"source",
        "wrapper/source/fpdb_3_legacy/fpdb.pyw": b"never execute",
        "release/fpdb.exe": b"binary",
        "release/_internal/gfx/table.png": b"image",
    }
    archive = tmp_path / f"download.{kind}"
    if kind == "zip":
        with zipfile.ZipFile(archive, "w") as out:
            for name, data in entries.items():
                out.writestr(name, data)
    else:
        with tarfile.open(archive, "w:gz") as out:
            for name, data in entries.items():
                item = tarfile.TarInfo(name)
                item.size = len(data)
                out.addfile(item, io.BytesIO(data))
    plan = plan_archive(archive)
    assert plan.roots == ("release", "wrapper/source")
    assert plan.entry_count == 4
    assert plan.expanded_bytes == sum(map(len, entries.values()))
    assert list(tmp_path.iterdir()) == [archive]


@pytest.mark.parametrize("names", [
    ["../escape"], ["/absolute"], ["C:/drive"], ["dir\\escape"],
    ["dir/CON.txt"], ["dir/file."], ["dir/file", "DIR/file"],
    ["e\u0301", "é"], ["file", "file/child"],
])
def test_rejects_nonportable_or_conflicting_paths(tmp_path, names):
    archive = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(archive, "w") as out:
        for name in names:
            # ZipFile normalizes backslashes on Windows before writing names.
            out.writestr(name.replace("\\", "/"), b"x")
    if names == ["dir\\escape"]:
        archive.write_bytes(archive.read_bytes().replace(b"dir/escape", b"dir\\escape"))
    with pytest.raises(ArchivePlanError):
        plan_archive(archive)


@pytest.mark.parametrize("kind", ["zip", "tar.gz"])
def test_rejects_links_and_limits(tmp_path, kind):
    archive = tmp_path / f"download.{kind}"
    if kind == "zip":
        with zipfile.ZipFile(archive, "w") as out:
            link = zipfile.ZipInfo("link")
            link.create_system = 3
            link.external_attr = (stat.S_IFLNK | 0o777) << 16
            out.writestr(link, "target")
    else:
        with tarfile.open(archive, "w:gz") as out:
            link = tarfile.TarInfo("link")
            link.type = tarfile.SYMTYPE
            link.linkname = "target"
            out.addfile(link)
    with pytest.raises(ArchivePlanError, match="Links"):
        plan_archive(archive)
    with zipfile.ZipFile(tmp_path / "large.zip", "w") as out:
        out.writestr("a", b"123")
        out.writestr("b", b"4")
    with pytest.raises(ArchivePlanError, match="size"):
        plan_archive(tmp_path / "large.zip", max_bytes=3)
    with pytest.raises(ArchivePlanError, match="entry"):
        plan_archive(tmp_path / "large.zip", max_entries=1)


def test_malformed_and_empty_archives(tmp_path):
    archive = tmp_path / "broken.zip"
    archive.write_bytes(b"not a zip")
    with pytest.raises(ArchivePlanError, match="malformed"):
        plan_archive(archive)
    with zipfile.ZipFile(archive, "w"):
        pass
    assert not plan_archive(archive).roots


def test_tar_extension_is_bounded_before_parsing(tmp_path):
    archive = tmp_path / "metadata.tar.gz"
    with tarfile.open(archive, "w:gz") as out:
        item = tarfile.TarInfo("file")
        item.pax_headers = {"comment": "x" * 100_000}
        out.addfile(item)
    with pytest.raises(ArchivePlanError, match="metadata"):
        plan_archive(archive, max_entries=1, max_bytes=0)


def test_zip_directory_is_checked_before_zipfile_construction(tmp_path, monkeypatch):
    archive = tmp_path / "many.zip"
    with zipfile.ZipFile(archive, "w") as out:
        for i in range(5):
            out.writestr(str(i), b"")
    def forbidden(*args, **kwargs):
        pytest.fail("ZipFile constructed before the directory limit was checked")
    monkeypatch.setattr(zipfile, "ZipFile", forbidden)
    with pytest.raises(ArchivePlanError, match="metadata|entry"):
        plan_archive(archive, max_entries=1)


def test_truncated_tar_header_is_not_a_successful_plan(tmp_path):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as out:
        item = tarfile.TarInfo("file")
        item.size = 1
        out.addfile(item, io.BytesIO(b"x"))
    archive = tmp_path / "truncated.tar.gz"
    archive.write_bytes(gzip.compress(data.getvalue()[:1024] + b"bad header"))
    with pytest.raises(ArchivePlanError, match="truncated|Malformed"):
        plan_archive(archive)


@pytest.mark.parametrize("name", ["a/file?", "a/file*", "a/COM¹.txt", "a/LPT²"])
def test_windows_invalid_names_are_rejected(tmp_path, name):
    archive = tmp_path / "bad.zip"
    with zipfile.ZipFile(archive, "w") as out:
        out.writestr(name, b"")
    with pytest.raises(ArchivePlanError):
        plan_archive(archive)


def test_case_insensitive_roots_and_implicit_directories(tmp_path):
    archive = tmp_path / "build.zip"
    with zipfile.ZipFile(archive, "w") as out:
        out.writestr("build/FPDB.EXE", b"")
        out.writestr("build/_INTERNAL/GFX/empty/", b"")
        out.writestr("Bad.app/fpdb", b"")
        out.writestr("Bad.app/gfx/", b"")
        out.writestr("Good.app/Contents/MacOS/FPDB", b"")
        out.writestr("Good.app/Contents/Resources/gfx/empty/", b"")
    assert plan_archive(archive).roots == ("Good.app", "build")


def test_review_rejects_oversized_input_before_hashing(tmp_path, monkeypatch):
    archive = tmp_path / "oversized.zip"
    with archive.open("wb") as stream:
        stream.truncate(compressed_limit(1, 0) + 1)

    def forbidden(*args, **kwargs):
        pytest.fail("Oversized archive was hashed")

    monkeypatch.setattr("fpdb_3_legacy.tiramisu.archive_plan.archive_digest", forbidden)
    with pytest.raises(ArchivePlanError, match="compressed size"):
        plan_archive(archive, max_entries=1, max_bytes=0)


def test_digest_bounds_a_stream_that_grows_after_stat():
    stream = io.BytesIO(b"12345")
    with pytest.raises(ArchivePlanError, match="compressed size"):
        archive_digest(stream, max_bytes=3)
    assert stream.tell() == 4
    assert archive_digest(io.BytesIO(b"123"), max_bytes=3) == archive_digest(io.BytesIO(b"123"))
